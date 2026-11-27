"""Measure real BC -> ASTC transcoding on exported game textures.

The size plan in tools/tex_size_plan.py is a descriptor model. This script is
the pixel-level cross-check: it decodes real DDS files exported by tools/ttpf,
downsizes them to the Phase 0 cap (512 px by default), and runs astcenc's test
mode for several block sizes. astcenc reports PSNR and encode time; the ASTC
byte count is exact (128 bits per block).

Input selection is fixed so two runs compare the same pixels. Every format that
matters for the port is represented: BC1, BC4, BC5, BC7, BC7_sRGB, at 256, 512,
1024 and 2048 source sizes. BC6H is deliberately absent: astcenc cannot decode
BC6H DDS and Pillow clamps it to 8-bit, so an LDR PSNR would be a lie. HDR is
measured separately once a BC6H decoder is in the tree.

Usage:
    python tools/astc_probe.py
    python tools/astc_probe.py --cap 512 --blocks 4x4,6x6,8x8 --quality thorough
"""
import argparse
import csv
import json
import math
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOOSE = os.path.join(ROOT, "build", "ttpf-out", "loose")
ASTCENC = os.path.join(ROOT, "tools", "astcenc", "bin", "astcenc-avx2.exe")
OUTDIR = os.path.join(ROOT, "build", "astc-probe")

# Index, expected format, why it is in the sample.
SAMPLE = [
    (12, "BC1", "2048 source, cap path"),
    (7, "BC1", "1024 source"),
    (0, "BC1", "512 source"),
    (10, "BC1", "512 source, second image"),
    (4, "BC7", "1024 source"),
    (1, "BC7", "256 source"),
    (5, "BC7_sRGB", "1024 source, sRGB"),
    (3, "BC7_sRGB", "512 source, sRGB"),
    (111, "BC5", "1024 source, two-channel normal"),
    (72, "BC5", "512 source, two-channel normal"),
    (8, "BC4", "512 source, single channel"),
    (2, "BC4", "256 source, single channel"),
]

PROFILE = {"BC7_sRGB": "-ts"}  # everything else is linear LDR


def find_dds(index, fmt):
    prefix = "%06d_" % index
    for name in os.listdir(LOOSE):
        if name.startswith(prefix) and name.endswith("_%s.dds" % fmt):
            return os.path.join(LOOSE, name)
    raise FileNotFoundError("no %s for index %d in %s" % (fmt, index, LOOSE))


def astc_bytes(w, h, block):
    bx, by = (int(x) for x in block.split("x"))
    return math.ceil(w / bx) * math.ceil(h / by) * 16


def prepare(src, cap):
    """Decode DDS, downsize if needed, return (png path, w, h)."""
    from PIL import Image

    im = Image.open(src)
    im.load()
    if max(im.size) > cap:
        scale = cap / float(max(im.size))
        size = (max(1, int(round(im.width * scale))),
                max(1, int(round(im.height * scale))))
        im = im.resize(size, Image.LANCZOS)
    # Keep alpha when the source has it; astcenc uses RGBA for the sRGB path.
    if im.mode not in ("RGB", "RGBA", "L", "LA"):
        im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
    base = os.path.splitext(os.path.basename(src))[0]
    out = os.path.join(OUTDIR, "%s_cap%d.png" % (base, cap))
    im.save(out)
    return out, im.width, im.height


def run_test(png, block, quality, profile, out_png):
    cmd = [ASTCENC, profile, png, out_png, block, "-" + quality]
    t0 = time.perf_counter()
    r = subprocess.run(cmd, capture_output=True, text=True)
    wall = (time.perf_counter() - t0) * 1000.0
    if r.returncode != 0:
        raise RuntimeError((r.stdout + "\n" + r.stderr).strip())
    text = r.stdout + "\n" + r.stderr
    psnr = {}
    for key in ("LDR-RGBA", "LDR-RGB", "HDR-RGB", "HDR-RGBA"):
        m = re.search(r"PSNR \(%s\):\s+([0-9.]+) dB" % re.escape(key), text)
        if m:
            psnr[key] = float(m.group(1))
    m = re.search(r"Total time:\s+([0-9.]+) s", text)
    total_ms = float(m.group(1)) * 1000.0 if m else wall
    m = re.search(r"Coding time:\s+([0-9.]+) s", text)
    coding_ms = float(m.group(1)) * 1000.0 if m else None
    m = re.search(r"Coding rate:\s+([0-9.]+) MT/s", text)
    rate = float(m.group(1)) if m else None
    return {
        "psnr_rgba": psnr.get("LDR-RGBA"),
        "psnr_rgb": psnr.get("LDR-RGB"),
        "psnr_hdr": psnr.get("HDR-RGB") or psnr.get("HDR-RGBA"),
        "total_ms": round(total_ms, 1),
        "coding_ms": round(coding_ms, 1) if coding_ms is not None else None,
        "mts": rate,
        "wall_ms": round(wall, 1),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cap", type=int, default=512)
    ap.add_argument("--blocks", default="4x4,6x6,8x8")
    ap.add_argument("--quality", default="thorough")
    args = ap.parse_args()

    if not os.path.isfile(ASTCENC):
        print("missing " + ASTCENC)
        return 2
    os.makedirs(OUTDIR, exist_ok=True)
    blocks = [b.strip() for b in args.blocks.split(",") if b.strip()]

    rows = []
    print("cap=%d quality=%s blocks=%s" % (args.cap, args.quality, ",".join(blocks)))
    print("%-6s %-9s %-10s %-6s %-6s %-9s %-9s %-9s" % (
        "index", "format", "source", "w", "h", "block", "psnr_rgb", "astc_B"))
    for index, fmt, why in SAMPLE:
        src = find_dds(index, fmt)
        png, w, h = prepare(src, args.cap)
        profile = PROFILE.get(fmt, "-tl")
        for block in blocks:
            out_png = os.path.join(OUTDIR, "dec_%06d_%s.png" % (index, block))
            m = run_test(png, block, args.quality, profile, out_png)
            row = {
                "index": index,
                "format": fmt,
                "why": why,
                "source": os.path.basename(src),
                "width": w,
                "height": h,
                "cap": args.cap,
                "block": block,
                "quality": args.quality,
                "profile": "sRGB" if profile == "-ts" else "linear",
                "astc_bytes": astc_bytes(w, h, block),
                **m,
            }
            rows.append(row)
            print("%-6d %-9s %-10s %-6d %-6d %-9s %-9.3f %-9d" % (
                index, fmt, "%dx%d" % (w, h), w, h, block,
                m["psnr_rgb"] if m["psnr_rgb"] is not None else -1,
                row["astc_bytes"]))

    json_path = os.path.join(OUTDIR, "probe.json")
    csv_path = os.path.join(OUTDIR, "probe.csv")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"cap": args.cap, "quality": args.quality, "rows": rows}, f,
                  indent=2)
    keys = list(rows[0].keys())
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=keys)
        wr.writeheader()
        wr.writerows(rows)
    print("\nwrote %s and %s (%d rows)" % (json_path, csv_path, len(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
