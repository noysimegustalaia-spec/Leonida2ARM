"""Batch-transcode exported TTPF DDS textures to ASTC.

This is the production counterpart of tools/astc_probe.py. The probe measures
12 textures; this walks the real manifest and writes one ASTC container per
texture. It is resumable: a pool CSV records every completed index, and a
re-run skips those files.

Input is build/ttpf-manifest.csv (ttpfs manifest). DDS files are produced by
`ttpfs exportall` per pool, so the batch does not keep 127 GB of DDS around
longer than one pool at a time unless --keep-dds is used.

Block policy (the measured hybrid):
    BC4 / BC5 / BC6H  -> 4x4, -thorough
    everything else   -> 6x6, quality from --quality-color

sRGB DDS variants (DXGI 72/75/78/91/96/99) are patched to their linear
equivalent in the DDS header before Pillow sees them. The compressed bytes are
identical; the sRGB flag only changes the view. The ASTC encoder still gets
-cs for those textures, so the encode is sRGB-correct.

The container is deliberately small and explicit:

    offset  size  field
    0       4     "P0AS"
    4       2     version (1)
    6       2     header size (32)
    8       2     width
    10      2     height
    12      1     block_x
    13      1     block_y
    14      1     mip_count
    15      1     flags (1 = sRGB, 2 = detail/normal)
    16      4     data offset (256-byte aligned)
    20      4     data size
    24      8     reserved

The full mip chain is written by default: each level is box-filtered from the
previous one (the same 2x2 average a GPU mip generator uses) and encoded at the
same block size. Per-level sizes are implicit, so a decoder derives them from
width, height, block size and mip_count. `--no-mips` writes only mip 0 for a
smaller Phase 0 package.

Usage:
    python tools/astc_batch.py --limit 20
    python tools/astc_batch.py --pool-filter textures_loose
    python tools/astc_batch.py --quality-color medium --threads 2
"""

import argparse
import csv
import glob
import json
import math
import os
import struct
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ASTCENC = os.path.join(ROOT, "tools", "astcenc", "bin", "astcenc-avx2.exe")
DOTNET = r"dotnet"
TTPF = os.path.join(ROOT, "tools", "ttpf", "bin", "ttpf.dll")
DEFAULT_PACKAGE = r"GTA6-package"
MANIFEST = os.path.join(ROOT, "build", "ttpf-manifest.csv")

MAGIC = b"P0AS"
VERSION = 1
HEADER_SIZE = 32
DATA_ALIGN = 256

# sRGB DXGI formats and the linear format with the same block layout.
SRGB_TO_LINEAR = {72: 71, 75: 74, 78: 77, 91: 87, 96: 95, 99: 98, 29: 28}
DETAIL_FORMATS = {"BC4", "BC4_SNORM", "BC5", "BC5_SNORM",
                  "BC6H", "BC6H_SF16"}
BC_FORMATS = {71, 74, 77, 80, 83, 95, 98}
LINEAR_UNCOMPRESSED = {28: 4, 87: 4, 61: 1, 65: 1}


class Unsupported(Exception):
    pass


def read_dds_header(path):
    with open(path, "rb") as f:
        h = f.read(148)
    if len(h) < 128 or h[:4] != b"DDS ":
        raise Unsupported("not a DDS file")
    height, width = struct.unpack_from("<II", h, 12)
    mip_count = struct.unpack_from("<I", h, 28)[0] or 1
    fourcc = h[84:88]
    dxgi = None
    data_offset = 128
    if fourcc == b"DX10":
        if len(h) < 148:
            raise Unsupported("truncated DX10 header")
        dxgi = struct.unpack_from("<I", h, 128)[0]
        data_offset = 148
    return width, height, mip_count, fourcc, dxgi, data_offset


def patch_srgb_header(path, dxgi):
    """Rewrite the DXGI format in place so Pillow accepts the sRGB variant."""
    linear = SRGB_TO_LINEAR.get(dxgi)
    if linear is None:
        return dxgi
    with open(path, "r+b") as f:
        f.seek(128)
        f.write(struct.pack("<I", linear))
    return linear


def decode_dds(path):
    """Return (PIL image, dxgi, was_srgb). Only the top mip is decoded."""
    width, height, _mips, fourcc, dxgi, data_offset = read_dds_header(path)
    was_srgb = dxgi in SRGB_TO_LINEAR and dxgi not in (96,)
    if dxgi is not None:
        dxgi = patch_srgb_header(path, dxgi)

    if dxgi in BC_FORMATS or (dxgi is None and fourcc in (b"DXT1", b"DXT3", b"DXT5", b"ATI2", b"BC5U")):
        im = Image.open(path)
        im.load()
        return im, dxgi, was_srgb

    if dxgi in LINEAR_UNCOMPRESSED:
        bpp = LINEAR_UNCOMPRESSED[dxgi]
        with open(path, "rb") as f:
            f.seek(data_offset)
            raw = f.read(width * height * bpp)
        if len(raw) != width * height * bpp:
            raise Unsupported("short uncompressed payload")
        if dxgi == 28:      # RGBA8
            return Image.frombytes("RGBA", (width, height), raw), dxgi, was_srgb
        if dxgi == 87:      # BGRA8
            import numpy as np
            a = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 4)
            return Image.fromarray(a[:, :, [2, 1, 0, 3]], "RGBA"), dxgi, was_srgb
        if dxgi == 61:      # R8
            return Image.frombytes("L", (width, height), raw), dxgi, was_srgb
        if dxgi == 65:      # A8: white RGB, alpha in A
            import numpy as np
            a = np.frombuffer(raw, dtype=np.uint8).reshape(height, width)
            rgba = np.empty((height, width, 4), dtype=np.uint8)
            rgba[:, :, :3] = 255
            rgba[:, :, 3] = a
            return Image.fromarray(rgba, "RGBA"), dxgi, was_srgb

    raise Unsupported("unsupported DXGI format %s" % dxgi)


def cap_image(im, cap):
    if max(im.size) <= cap:
        return im
    scale = cap / float(max(im.size))
    size = (max(1, int(round(im.width * scale))),
            max(1, int(round(im.height * scale))))
    return im.resize(size, Image.LANCZOS)


def encode(im, block, quality, profile, out_raw, threads):
    w, h = im.size
    if im.mode == "L":
        im = im.convert("RGB")
    elif im.mode == "LA":
        im = im.convert("RGBA")
    elif im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.getbands() else "RGB")

    tga = out_raw + ".tga"
    im.save(tga)
    cmd = [ASTCENC, profile, tga, out_raw, "%dx%d" % (block, block),
           "-" + quality]
    if threads > 0:
        cmd += ["-j", str(threads)]
    t0 = time.perf_counter()
    r = subprocess.run(cmd, capture_output=True, text=True)
    dt = time.perf_counter() - t0
    if r.returncode != 0:
        raise RuntimeError((r.stdout + "\n" + r.stderr).strip()[-400:])
    expected = math.ceil(w / block) * math.ceil(h / block) * 16
    with open(out_raw, "rb") as f:
        payload = f.read()
    # astcenc writes the 16-byte ASTC file header (magic 0x5CA1AB13) before
    # the block stream. The container stores the raw blocks only.
    if len(payload) == expected + 16 and payload[:4] == b"\x13\xab\xa1\x5c":
        payload = payload[16:]
    if len(payload) != expected:
        raise RuntimeError("astc size %d != expected %d" % (len(payload), expected))
    return w, h, len(payload), dt, payload


def encode_chain(im, block, quality, profile, raw_path, threads):
    """Encode the full mip chain. Returns (w, h, total_bytes, seconds, payloads).

    Each level is a 2x2 box filter of the previous one, which is what a GPU
    mip generator does; it also avoids the ringing LANCZOS can add around hard
    alpha edges. Encoding stops at 1x1.
    """
    if im.mode == "L":
        im = im.convert("RGB")
    elif im.mode == "LA":
        im = im.convert("RGBA")
    elif im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.getbands() else "RGB")

    payloads = []
    total_s = 0.0
    level = 0
    cur = im
    while True:
        w, h, nbytes, dt, payload = encode(
            cur, block, quality, profile,
            "%s.mip%d.astc" % (raw_path, level), threads)
        payloads.append(payload)
        total_s += dt
        if w == 1 and h == 1:
            break
        nw, nh = max(1, w // 2), max(1, h // 2)
        cur = cur.resize((nw, nh), Image.BOX)
        level += 1
    return im.width, im.height, sum(len(p) for p in payloads), total_s, payloads


def write_container(path, w, h, block, flags, payloads):
    payload = b"".join(payloads)
    data_offset = DATA_ALIGN
    header = bytearray(HEADER_SIZE)
    struct.pack_into("<4sHHHHBBBBII", header, 0, MAGIC, VERSION, HEADER_SIZE,
                     w, h, block, block, len(payloads), flags, data_offset,
                     len(payload))
    with open(path, "wb") as f:
        f.write(header)
        f.write(b"\0" * (data_offset - HEADER_SIZE))
        f.write(payload)


def pool_dirname(pool):
    return pool.replace("\\", "/").replace("/", "__").replace(".ttpf", "")


def load_manifest(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    by_pool = defaultdict(list)
    all_rows = {}
    for r in rows:
        key = (r["pool"], int(r["index"]))
        all_rows[key] = r
        if r["extractable"] == "1":
            by_pool[r["pool"]].append(r)
    return by_pool, all_rows


def add_recovered(by_pool, all_rows, path):
    if not path or not os.path.isfile(path):
        return 0
    base = os.path.dirname(os.path.abspath(path))
    cache = {}

    def find(pool, index):
        if pool not in cache:
            found = {}
            pool_dir = os.path.join(base, pool_dirname(pool))
            if os.path.isdir(pool_dir):
                for name in os.listdir(pool_dir):
                    if not name.endswith(".dds"):
                        continue
                    try:
                        found[int(name.split("_", 1)[0])] = os.path.join(pool_dir,
                                                                        name)
                    except ValueError:
                        pass
            cache[pool] = found
        return cache[pool].get(index)

    added = 0
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r.get("status") != "ok":
                continue
            key = (r["pool"], int(r["index"]))
            row = all_rows.get(key)
            if row is None or row["extractable"] == "1":
                continue
            dds = r.get("dds_path") or find(r["pool"], int(r["index"]))
            if not dds or not os.path.isfile(dds):
                continue
            row = dict(row)
            row["_dds"] = dds
            by_pool[r["pool"]].append(row)
            added += 1
    return added


def read_done(csv_path):
    done = set()
    if not os.path.isfile(csv_path):
        return done
    with open(csv_path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r.get("status") == "ok":
                done.add(int(r["index"]))
    return done


def process_row(r, dds_by_index, args, out_dir, src_dir):
    """Encode one texture. Returns (row, status, bytes, top_bytes, seconds, src)."""
    idx = int(r["index"])
    fmt = r["format"]
    detail = fmt in DETAIL_FORMATS
    block = 4 if detail else 6
    quality = args.quality_detail if detail else args.quality_color
    flags = (1 if fmt.endswith("_sRGB") else 0) | (2 if detail else 0)
    src = dds_by_index.get(idx)
    base = "%06d_%s_%d" % (idx, fmt.replace("/", "_"), block)
    out_path = os.path.join(out_dir, base + ".astc")
    raw_path = os.path.join(src_dir, base + ".tmp.astc")
    row = [idx, fmt, r["export_width"] or r["width"],
           r["export_height"] or r["height"], "", "",
           block, quality, "", "", "", "", ""]
    nbytes = top = 0
    dt = 0.0
    try:
        if src is None:
            raise Unsupported("DDS not exported")
        im, dxgi, was_srgb = decode_dds(src)
        if fmt.startswith("BC6H") and not args.allow_bc6h:
            raise Unsupported("BC6H HDR skipped (Pillow clamps to 8-bit)")
        im = cap_image(im, args.cap)
        profile = "-cs" if (was_srgb or fmt.endswith("_sRGB")) else "-cl"
        if args.no_mips:
            w, h, nbytes, dt, payload = encode(
                im, block, quality, profile, raw_path + ".mip0.astc",
                args.threads)
            payloads = [payload]
        else:
            w, h, nbytes, dt, payloads = encode_chain(
                im, block, quality, profile, raw_path, args.threads)
        write_container(out_path, w, h, block, flags, payloads)
        row[4:6] = [w, h]
        row[8] = nbytes
        row[9] = "ok"
        row[11] = len(payloads)
        row[12] = len(payloads[0])
        top = len(payloads[0])
        status = "ok"
    except Unsupported as e:
        row[9] = "skip"
        row[10] = str(e)
        status = "skip"
    except Exception as e:
        row[9] = "fail"
        row[10] = str(e)[:300]
        status = "fail"
    for leftover in glob.glob(raw_path + ".*"):
        try:
            os.remove(leftover)
        except OSError:
            pass
    return row, status, nbytes, top, dt, src


def index_dds(src_dir, rows):
    found = {}
    if os.path.isdir(src_dir):
        for name in os.listdir(src_dir):
            if not name.endswith(".dds"):
                continue
            try:
                idx = int(name.split("_", 1)[0])
            except ValueError:
                continue
            found[idx] = os.path.join(src_dir, name)
    for r in rows:
        if r.get("_dds"):
            found[int(r["index"])] = r["_dds"]
    return found


def cleanup_dds(src_dir, args):
    if args.keep_dds or not os.path.isdir(src_dir):
        return
    for name in os.listdir(src_dir):
        if name.endswith(".dds"):
            try:
                os.remove(os.path.join(src_dir, name))
            except OSError:
                pass


def run_pool(pool, rows, args, totals):
    src_dir = os.path.join(args.src, pool_dirname(pool))
    out_dir = os.path.join(args.out, pool_dirname(pool))
    os.makedirs(src_dir, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    csv_path = os.path.join(out_dir, "manifest.csv")
    done = read_done(csv_path)

    pending = []
    count = 0
    for r in rows:
        idx = int(r["index"])
        if idx in done:
            totals["skipped"] += 1
            continue
        if args.limit and count >= args.limit:
            break
        count += 1
        pending.append(r)
    if not pending:
        cleanup_dds(src_dir, args)
        return

    # Export when a pending texture has no DDS on disk. This survives a killed
    # export and also handles a manifest that gained textures since the last
    # pass, without re-exporting pools whose pending DDS are all present.
    dds_by_index = index_dds(src_dir, rows)
    missing = [r for r in pending if int(r["index"]) not in dds_by_index]
    if missing and not args.skip_export:
        pool_path = os.path.join(args.package, pool)
        log_path = os.path.join(out_dir, "export.log")
        print("export %s (%d pending DDS missing)" % (pool, len(missing)),
              flush=True)
        with open(log_path, "w", encoding="utf-8") as log:
            r = subprocess.run([DOTNET, TTPF, "exportall", pool_path, src_dir],
                               stdout=log, stderr=subprocess.STDOUT, text=True)
        if r.returncode != 0:
            print("  export FAILED rc=%d (see %s)" % (r.returncode, log_path),
                  flush=True)
            return
        open(os.path.join(src_dir, ".export-complete"), "w").close()
        dds_by_index = index_dds(src_dir, rows)

    new_csv = not os.path.isfile(csv_path)
    t_pool = time.time()
    done_now = 0
    with open(csv_path, "a", encoding="utf-8", newline="") as f:
        wr = csv.writer(f)
        if new_csv:
            wr.writerow(["index", "format", "src_w", "src_h", "out_w", "out_h",
                         "block", "quality", "astc_bytes", "status", "error",
                         "mips", "top_bytes"])
            f.flush()
        with ThreadPoolExecutor(max_workers=args.jobs) as ex:
            futures = [ex.submit(process_row, r, dds_by_index, args, out_dir,
                                 src_dir) for r in pending]
            for fut in as_completed(futures):
                row, status, nbytes, top, dt, src = fut.result()
                wr.writerow(row)
                f.flush()
                if status == "ok":
                    totals["ok"] += 1
                    totals["bytes"] += nbytes
                    totals["top_bytes"] += top
                    totals["encode_s"] += dt
                elif status == "skip":
                    totals["skip"] += 1
                else:
                    totals["fail"] += 1
                if (not args.keep_dds and status == "ok" and src
                        and os.path.isfile(src)
                        and os.path.abspath(src).startswith(os.path.abspath(args.src))):
                    try:
                        os.remove(src)
                    except OSError:
                        pass
                done_now += 1
                if done_now % 50 == 0:
                    rate = done_now / max(1e-9, time.time() - t_pool)
                    print("  %s: %d/%d ok=%d skip=%d fail=%d %.1f tex/s" % (
                        pool_dirname(pool), done_now, len(pending),
                        totals["ok"], totals["skip"], totals["fail"], rate),
                        flush=True)
    cleanup_dds(src_dir, args)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default=MANIFEST)
    ap.add_argument("--package", default=DEFAULT_PACKAGE)
    ap.add_argument("--src", default=os.path.join(ROOT, "build", "astc-src"))
    ap.add_argument("--out", default=os.path.join(ROOT, "build", "astc-out"))
    ap.add_argument("--cap", type=int, default=512)
    ap.add_argument("--quality-color", default="thorough")
    ap.add_argument("--quality-detail", default="thorough")
    ap.add_argument("--threads", type=int, default=0,
                    help="astcenc threads per encode; 0 = all cores")
    ap.add_argument("--jobs", type=int, default=1,
                    help="textures encoded in parallel (astcenc runs -j 1 then)")
    ap.add_argument("--limit", type=int, default=0,
                    help="max textures per pool (validation)")
    ap.add_argument("--pool-filter", default="")
    ap.add_argument("--keep-dds", action="store_true")
    ap.add_argument("--allow-bc6h", action="store_true")
    ap.add_argument("--no-mips", action="store_true",
                    help="write only mip 0 (smaller package)")
    ap.add_argument("--recovered", default=os.path.join(
        ROOT, "build", "bcpack-out", "recovered.csv"),
        help="CSV from tools/bcpack_batch.py; adds BCPack BC1 textures")
    ap.add_argument("--no-recovered", action="store_true")
    ap.add_argument("--only-recovered", action="store_true")
    ap.add_argument("--skip-export", action="store_true")
    ap.add_argument("--relax-compact", action="store_true",
                    help="export with TTPF_RELAX_COMPACT=1 (needs the relaxed manifest)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.relax_compact:
        os.environ["TTPF_RELAX_COMPACT"] = "1"
    if args.jobs > 1 and args.threads == 0:
        args.threads = 1

    if not os.path.isfile(ASTCENC):
        print("missing " + ASTCENC)
        return 2
    by_pool, all_rows = load_manifest(args.manifest)
    recovered = 0 if args.no_recovered else add_recovered(
        by_pool, all_rows, args.recovered)
    if args.only_recovered:
        by_pool = defaultdict(list, {
            p: [r for r in rs if r.get("_dds")] for p, rs in by_pool.items()
        })
    pools = [p for p in sorted(by_pool)
             if args.pool_filter.lower() in p.lower() and by_pool[p]]
    if not pools:
        print("no pools match %r" % args.pool_filter)
        return 2

    totals = defaultdict(int)
    t0 = time.time()
    print("pools=%d textures=%d recovered=%d cap=%d color=%s detail=%s mips=%s" % (
        len(pools), sum(len(by_pool[p]) for p in pools), recovered, args.cap,
        args.quality_color, args.quality_detail,
        "top-only" if args.no_mips else "full"), flush=True)
    for pool in pools:
        if args.dry_run:
            print("would process %s (%d textures)" % (pool, len(by_pool[pool])))
            continue
        run_pool(pool, by_pool[pool], args, totals)

    summary = {
        "pools": len(pools),
        "ok": totals["ok"],
        "skip": totals["skip"],
        "fail": totals["fail"],
        "already_done": totals["skipped"],
        "recovered_bcpack": recovered,
        "astc_bytes": totals["bytes"],
        "astc_top_bytes": totals["top_bytes"],
        "mips": "top-only" if args.no_mips else "full",
        "encode_seconds": round(totals["encode_s"], 1),
        "wall_seconds": round(time.time() - t0, 1),
        "quality_color": args.quality_color,
        "quality_detail": args.quality_detail,
        "cap": args.cap,
        "relax_compact": bool(args.relax_compact),
    }
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "batch-summary.json"), "w",
              encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
