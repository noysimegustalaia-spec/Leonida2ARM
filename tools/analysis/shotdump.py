#!/usr/bin/env python3
"""
shotdump.py - inspect an adb screencap without a viewer.

    python tools/shotdump.py shot.png
    python tools/shotdump.py shot.png --json
    python tools/shotdump.py a.png --diff b.png [--json]

Besides the ASCII preview and the non-black percentage, it reports a
sharpness number: the mean absolute luma gradient. That is what makes the
TAA history-lookup correction measurable instead of a matter of opinion -
run the app once with debug.phase0.taa=1 and once with 0, screenshot both,
and compare. A sharper image has a higher gradient energy at the same
exposure; a 1-px reprojection blur costs roughly 10-20 % of it.
"""

import argparse
import json
import math
import sys
import warnings

warnings.filterwarnings("ignore", category=DeprecationWarning)

from PIL import Image


def load(path):
    return Image.open(path).convert("RGB")


def luma(im):
    return im.convert("L")


def stats(im):
    w, h = im.size
    g = luma(im)
    px = list(g.getdata())
    n = float(len(px))

    nonblack = sum(1 for v in px if v > 4) / n * 100.0
    mean = sum(px) / n

    # Mean absolute gradient, both axes. Cheap, monotone with detail, and
    # insensitive to overall brightness (unlike variance).
    gw, gh = g.size
    gp = g.load()
    acc = 0.0
    cnt = 0
    step = 1
    if gw * gh > 400000:
        step = 2
    for y in range(0, gh - step, step):
        row = y * gw
        for x in range(0, gw - step, step):
            v = px[row + x]
            acc += abs(px[row + x + step] - v) + abs(px[row + gw * step + x] - v)
            cnt += 1
    sharp = acc / max(cnt, 1)

    return {
        "width": w,
        "height": h,
        "nonblack_pct": round(nonblack, 2),
        "mean_luma": round(mean, 2),
        "sharpness": round(sharp, 4),
    }


def ascii_preview(im, cols=56, rows=21):
    sm = im.resize((cols, rows))
    chars = " .:-=+*#%@"
    out = []
    for y in range(rows):
        row = ""
        for x in range(cols):
            r, g, b = sm.getpixel((x, y))
            l = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
            row += chars[min(9, int(l * 10))]
        out.append(row)
    return out


def diff(a, b):
    if a.size != b.size:
        return {"error": "size mismatch", "a": a.size, "b": b.size}
    pa, pb = list(a.getdata()), list(b.getdata())
    n = float(len(pa))
    se = 0
    ae = 0
    changed = 0
    for (r1, g1, b1), (r2, g2, b2) in zip(pa, pb):
        d = abs(r1 - r2) + abs(g1 - g2) + abs(b1 - b2)
        ae += d
        se += (r1 - r2) ** 2 + (g1 - g2) ** 2 + (b1 - b2) ** 2
        if d > 12:
            changed += 1
    mse = se / (n * 3.0)
    psnr = (10.0 * math.log10(255.0 * 255.0 / mse)) if mse > 1e-9 else 99.0
    return {
        "mean_abs_diff": round(ae / (n * 3.0), 3),
        "psnr_db": round(psnr, 2),
        "changed_pct": round(changed / n * 100.0, 2),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--diff", metavar="OTHER")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-ascii", action="store_true")
    args = ap.parse_args()

    im = load(args.image)
    s = stats(im)

    if args.diff:
        other = load(args.diff)
        s["diff"] = diff(im, other)
        s["diff"]["against"] = args.diff

    if args.json:
        print(json.dumps(s, indent=2))
        return 0

    print("size %dx%d" % (s["width"], s["height"]))
    if not args.no_ascii:
        for row in ascii_preview(im):
            print(row)
        print("grid RGB (4x3):")
        w, h = im.size
        for j in range(3):
            y = int(h * (j + 0.5) / 3)
            cells = []
            for i in range(4):
                x = int(w * (i + 0.5) / 4)
                cells.append("%3d,%3d,%3d" % im.getpixel((x, y)))
            print("  y=%4d  %s" % (y, "  |  ".join(cells)))
    print("nonblack %.2f%%" % s["nonblack_pct"])
    print("mean_luma %.2f" % s["mean_luma"])
    print("sharpness %.4f  (mean |luma gradient|)" % s["sharpness"])
    if args.diff:
        d = s["diff"]
        if "error" in d:
            print("diff: %s" % d["error"])
        else:
            print("diff: mean_abs %.3f  psnr %.2f dB  changed %.2f%%"
                  % (d["mean_abs_diff"], d["psnr_db"], d["changed_pct"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
