"""Texture size plan for the ARM64 port, computed from the real descriptors.

Reads the audit's texture-descriptors.csv (357,115 rows: width, height, format,
mips, depth, dimension) and prices every candidate transcode plan in bytes.

Why this exists
---------------
The device cannot sample BC at all (vkcap measured sampled=0 for BC1/BC3/BC4/
BC5/BC6H/BC7), so every texture has to become ASTC. That changes the storage
budget, and the budget decides whether the port fits in the phone's free space.
This tool turns "26-35 GB" hand-waving into arithmetic on the actual descriptor
set, including the mip chain and array/cube layers.

Cost model
----------
ASTC always uses 16 bytes per block:
    4x4 -> 1.000 B/px   6x6 -> 0.444 B/px   8x8 -> 0.250 B/px
A mip level costs ceil(w/B) * ceil(h/B) * 16 bytes, summed down to 1x1 because
ASTC still needs one block for the tail mips. Layers multiply (depth for 3D,
depth for cube arrays as recorded).

The cap resamples the top mip to `cap` on its longest axis and regenerates the
chain; that is what the offline transcoder would do.

Usage:
    python tools/tex_size_plan.py
    python tools/tex_size_plan.py --csv <path> --json build/tex-size.json
"""
import argparse
import collections
import csv
import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_CSV = r"texture-descriptors.csv"

BC_BYTES_PER_BLOCK = {
    "BC1": 8, "BC1_sRGB": 8,
    "BC3": 16, "BC3_sRGB": 16,
    "BC4": 8, "BC5": 16,
    "BC6H": 16, "BC7": 16, "BC7_sRGB": 16,
}
RAW_BPP = {
    "RGBA8": 4.0, "BGRA8": 4.0, "RGBA16F": 8.0, "R16_FLOAT": 2.0,
    "R16G16_FLOAT": 4.0, "R32_FLOAT": 4.0, "R8": 1.0, "R8G8": 2.0,
}


def chain(w, h, mips):
    out = []
    ww, hh = w, h
    for _ in range(max(1, mips)):
        out.append((max(1, ww), max(1, hh)))
        if ww == 1 and hh == 1:
            break
        ww, hh = max(1, ww >> 1), max(1, hh >> 1)
    return out


def astc(w, h, mips, block, layers):
    total = 0
    for mw, mh in chain(w, h, mips):
        total += ((mw + block - 1) // block) * ((mh + block - 1) // block) * 16
    return total * layers


def bc(w, h, mips, fmt, layers):
    total = 0
    for mw, mh in chain(w, h, mips):
        if fmt in BC_BYTES_PER_BLOCK:
            total += ((mw + 3) // 4) * ((mh + 3) // 4) * BC_BYTES_PER_BLOCK[fmt]
        elif fmt in RAW_BPP:
            total += int(mw * mh * RAW_BPP[fmt])
        else:
            total += ((mw + 3) // 4) * ((mh + 3) // 4) * 16  # BC7-class fallback
    return total * layers


def cap_top(w, h, cap):
    m = max(w, h)
    if m <= cap:
        return w, h
    s = cap / float(m)
    return max(1, int(round(w * s))), max(1, int(round(h * s)))


def full_mips(w, h):
    n = 1
    while w > 1 or h > 1:
        w, h = max(1, w >> 1), max(1, h >> 1)
        n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=DEFAULT_CSV)
    ap.add_argument("--json", default=os.path.join(ROOT, "build", "tex-size.json"))
    args = ap.parse_args()

    rows = []
    fmt_count = collections.Counter()
    fmt_bc = collections.Counter()
    with open(args.csv, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            w, h = int(r["width"]), int(r["height"])
            mips = max(1, int(r["mips"]))
            layers = max(1, int(r["depth"] or 1))
            fmt = r["format"]
            rows.append((w, h, mips, layers, fmt))
            fmt_count[fmt] += 1
            fmt_bc[fmt] += bc(w, h, mips, fmt, layers)

    n = len(rows)
    bc_total = sum(fmt_bc.values())
    print("descriptors: %d" % n)
    print("BC baseline: %.3f GB physical  (measured payload: 62.217 GB)" %
          (bc_total / 1e9))
    print("")
    print("%-12s %8s %10s %8s" % ("format", "count", "BC GB", "share"))
    for k, v in fmt_bc.most_common(12):
        print("%-12s %8d %10.3f %7.1f%%" % (k, fmt_count[k], v / 1e9,
                                            100.0 * v / bc_total))

    print("")
    print("%-30s %10s %10s" % ("plan", "GB", "vs BC"))
    plans = [
        ("ASTC 4x4 same res", lambda w, h, m, l, f: astc(w, h, m, 4, l)),
        ("ASTC 6x6 same res", lambda w, h, m, l, f: astc(w, h, m, 6, l)),
        ("ASTC 8x8 same res", lambda w, h, m, l, f: astc(w, h, m, 8, l)),
        ("ASTC 4x4 cap 512", lambda w, h, m, l, f: astc(*cap_top(w, h, 512), full_mips(*cap_top(w, h, 512)), 4, l)),
        ("ASTC 6x6 cap 512", lambda w, h, m, l, f: astc(*cap_top(w, h, 512), full_mips(*cap_top(w, h, 512)), 6, l)),
        ("ASTC 8x8 cap 512", lambda w, h, m, l, f: astc(*cap_top(w, h, 512), full_mips(*cap_top(w, h, 512)), 8, l)),
        ("ASTC 6x6 cap 256", lambda w, h, m, l, f: astc(*cap_top(w, h, 256), full_mips(*cap_top(w, h, 256)), 6, l)),
        ("ASTC 8x8 cap 256", lambda w, h, m, l, f: astc(*cap_top(w, h, 256), full_mips(*cap_top(w, h, 256)), 8, l)),
    ]
    results = {}
    for name, fn in plans:
        tot = sum(fn(*r) for r in rows)
        results[name] = tot
        print("%-30s %10.3f %9.1f%%" % (name, tot / 1e9, 100.0 * tot / bc_total))

    # Hybrid: 4x4 for the biggest source textures (detail), 6x6 mid, 8x8 small.
    def hybrid(w, h, m, l, f):
        nw, nh = cap_top(w, h, 512)
        nm = full_mips(nw, nh)
        src = max(w, h)
        block = 4 if src >= 1024 else (6 if src >= 256 else 8)
        return astc(nw, nh, nm, block, l)

    tot = sum(hybrid(*r) for r in rows)
    results["hybrid 4/6/8 cap 512"] = tot
    print("%-30s %10.3f %9.1f%%" % ("hybrid 4/6/8 cap 512", tot / 1e9,
                                    100.0 * tot / bc_total))

    # Byte-weighted effect of the cap: how much of the BC payload lives above it.
    for cap in (512, 1024):
        big = sum(bc(w, h, m, f, l) for w, h, m, l, f in rows if max(w, h) > cap)
        cnt = sum(1 for w, h, m, l, f in rows if max(w, h) > cap)
        print("")
        print("above %dpx: %d textures, %.3f GB of BC (%.1f%%)" %
              (cap, cnt, big / 1e9, 100.0 * big / bc_total))

    out = {
        "descriptors": n,
        "bc_bytes": bc_total,
        "formats": dict(fmt_count),
        "format_bc_bytes": dict(fmt_bc),
        "plans": results,
    }
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    print("")
    print("json: " + args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
