"""Recover BCPack BC1 textures with bcpack-rs.

The TTPF reader cannot export textures whose full mip 0 lives in an Xbox
BCPack chunk. bcpack-rs decodes the BC1 codec (97.2% of the BCPack textures in
this package); this batch runs one `ttpf-export-batch` process per pool, so the
pool is parsed once instead of once per texture, and writes one DDS per
recovered texture plus a CSV that tools/astc_batch.py can consume.

It is resumable and parallel across pools. Each pool process is single-threaded.

Usage:
    python tools/bcpack_batch.py --limit 24
    python tools/bcpack_batch.py --jobs 6
    python tools/bcpack_batch.py --pool-filter ttdb_terrain
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BCPACK = os.path.join(ROOT, "tools", "bcpack-rs", "target", "release", "bcpack.exe")
MANIFEST = os.path.join(ROOT, "build", "ttpf-manifest.csv")
DEFAULT_PACKAGE = r"GTA6-package"
BC1_FORMATS = {"BC1", "BC1_sRGB"}


def pool_dirname(pool):
    return pool.replace("\\", "/").replace("/", "__").replace(".ttpf", "")


def load_rows(args):
    by_pool = defaultdict(list)
    with open(args.manifest, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["extractable"] != "0":
                continue
            if "BCPack" not in r["limitation"]:
                continue
            if r["format"] not in BC1_FORMATS:
                continue
            if args.pool_filter and args.pool_filter.lower() not in r["pool"].lower():
                continue
            by_pool[r["pool"]].append(r)
    return by_pool


def read_done(path):
    done = set()
    if not os.path.isfile(path):
        return done
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r.get("status") == "ok":
                done.add((r["pool"], int(r["index"])))
    return done


def find_dds(pool_dir, index):
    prefix = "%06d_" % index
    for name in os.listdir(pool_dir):
        if name.startswith(prefix) and name.endswith(".dds"):
            return os.path.join(pool_dir, name)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default=MANIFEST)
    ap.add_argument("--package", default=DEFAULT_PACKAGE)
    ap.add_argument("--out", default=os.path.join(ROOT, "build", "bcpack-out"))
    ap.add_argument("--jobs", type=int, default=6,
                    help="pools decoded in parallel (each is single-threaded)")
    ap.add_argument("--limit", type=int, default=0,
                    help="max textures to start (validation)")
    ap.add_argument("--pool-filter", default="")
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not os.path.isfile(BCPACK):
        print("missing " + BCPACK)
        return 2
    os.makedirs(args.out, exist_ok=True)
    csv_path = os.path.join(args.out, "recovered.csv")
    done = read_done(csv_path)
    by_pool = load_rows(args)

    plan = []
    remaining = args.limit
    for pool in sorted(by_pool):
        pool_dir = os.path.join(args.out, pool_dirname(pool))
        os.makedirs(pool_dir, exist_ok=True)
        pending = []
        for r in by_pool[pool]:
            if (pool, int(r["index"])) in done:
                continue
            existing = find_dds(pool_dir, int(r["index"]))
            if existing:
                pending.append((r, existing))
                continue
            if args.limit and remaining <= 0:
                continue
            pending.append((r, None))
            if args.limit:
                remaining -= 1
        if pending:
            plan.append((pool, pool_dir, pending))

    total = sum(len(p) for _, _, p in plan)
    print("bcpack bc1: %d candidates, %d already done, %d to decode in %d pools" % (
        sum(len(v) for v in by_pool.values()), len(done), total, len(plan)),
        flush=True)
    if args.dry_run or not plan:
        return 0

    new_csv = not os.path.isfile(csv_path)
    f = open(csv_path, "a", encoding="utf-8", newline="")
    wr = csv.writer(f)
    if new_csv:
        wr.writerow(["pool", "index", "format", "width", "height",
                     "dds_bytes", "status", "error"])
        f.flush()

    def run_pool(item):
        pool, pool_dir, pending = item
        missing = [r for r, path in pending if path is None]
        if missing:
            list_path = os.path.join(pool_dir, "_indices.txt")
            with open(list_path, "w", encoding="ascii") as lf:
                for r in missing:
                    lf.write(r["index"] + "\n")
            pool_path = os.path.join(args.package, pool)
            t0 = time.perf_counter()
            p = subprocess.run([BCPACK, "ttpf-export-batch", pool_path,
                                list_path, pool_dir],
                               capture_output=True, text=True,
                               timeout=args.timeout)
            if p.returncode != 0:
                return pool, pool_dir, pending, (p.stdout + "\n" + p.stderr).strip()[-300:], \
                       time.perf_counter() - t0
        return pool, pool_dir, pending, None, 0.0

    ok = fail = 0
    total_bytes = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futures = [ex.submit(run_pool, item) for item in plan]
        for fut in as_completed(futures):
            pool, pool_dir, pending, err, dt = fut.result()
            if err:
                print("  %s: batch failed: %s" % (pool, err), flush=True)
            for r, path in pending:
                dds = path or find_dds(pool_dir, int(r["index"]))
                if dds is None:
                    wr.writerow([pool, r["index"], r["format"], r["width"],
                                 r["height"], 0, "fail", err or "no output"])
                    fail += 1
                    continue
                n = os.path.getsize(dds)
                wr.writerow([pool, r["index"], r["format"], r["width"],
                             r["height"], n, "ok", ""])
                ok += 1
                total_bytes += n
            f.flush()
            print("  %s: ok=%d fail=%d (%.1fs)" % (
                pool_dirname(pool), ok, fail, dt), flush=True)

    summary = {
        "candidates": sum(len(v) for v in by_pool.values()),
        "decoded": ok,
        "failed": fail,
        "dds_bytes": total_bytes,
        "wall_seconds": round(time.time() - t0, 1),
        "jobs": args.jobs,
    }
    with open(os.path.join(args.out, "bcpack-summary.json"), "w",
              encoding="utf-8") as s:
        json.dump(summary, s, indent=2)
    f.close()
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
