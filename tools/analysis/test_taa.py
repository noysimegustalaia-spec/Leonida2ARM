#!/usr/bin/env python3
"""
test_taa.py - offline verification of the TAA reprojection correction.

No device needed. The point of this file is to prove, numerically, that

    uvPrev = uv - vel*0.5 + (J_prev - J_cur) * texel

is the exact history lookup, and that the version without the jitter-delta
term (what the app shipped before) has a systematic sub-pixel error.

It reads the real Halton table out of renderer.cpp, so the test cannot drift
from the build.
"""

import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "app" / "src" / "renderer.cpp"
TAA = ROOT / "app" / "shaders" / "taa.comp"
VERT = ROOT / "app" / "shaders" / "gbuffer.vert"
HDR = ROOT / "app" / "src" / "renderer.h"

FAIL = 0
CHECKS = 0


def check(name, ok, detail=""):
    global FAIL, CHECKS
    CHECKS += 1
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (("  " + detail) if detail else ""))
    if not ok:
        FAIL += 1


def read(p):
    return p.read_text(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- constants --
def parse_halton(text, name):
    m = re.search(name + r"\s*\[16\]\s*=\s*\{(.*?)\};", text, re.S)
    if not m:
        raise SystemExit("could not find " + name)
    body = m.group(1).replace("f", "")
    vals = []
    for tok in body.replace("\n", " ").split(","):
        tok = tok.strip()
        if not tok:
            continue
        if "/" in tok:
            a, b = tok.split("/")
            vals.append(float(a) / float(b))
        else:
            vals.append(float(tok))
    if len(vals) != 16:
        raise SystemExit("{} has {} entries, expected 16".format(name, len(vals)))
    return vals


src = read(SRC)
taa = read(TAA)
vert = read(VERT)
hdr = read(HDR)

H2 = parse_halton(src, "kHalton2")
H3 = parse_halton(src, "kHalton3")

RW, RH = 1067, 480

print("TAA reprojection verification")
print("  render res {}x{}, Halton(2,3) read from renderer.cpp".format(RW, RH))

# ------------------------------------------------------- structural checks --
print("\nstruct / shader consistency")

# 1. FrameUbo is still 160 B and prevJitter took the old pad slot.
m = re.search(r"struct FrameUbo\s*\{(.*?)\};", src, re.S)
ubo_body = m.group(1) if m else ""
offs = 0
ubo = {}
for decl in re.finditer(r"float\s+(\w+)\[(\d+)\];", ubo_body):
    name, n = decl.group(1), int(decl.group(2))
    ubo[name] = (offs, n)
    offs += 4 * n
check("FrameUbo has prevJitter at 152", ubo.get("prevJitter") == (152, 2),
      "found {}".format(ubo.get("prevJitter")))
check("FrameUbo is 160 B", offs == 160, "computed {} B".format(offs))

# 2. gbuffer.vert declares the same block, in the same order.
blk = re.search(r"uniform FrameUBO\s*\{(.*?)\}\s*ubo;", vert, re.S)
decls = re.findall(r"(mat4|vec4|vec2)\s+(\w+)\s*;", blk.group(1) if blk else "")
expect = [("mat4", "viewProj"), ("mat4", "prevViewProj"),
          ("vec4", "camPos"), ("vec2", "jitterNDC"), ("vec2", "prevJitter")]
check("gbuffer.vert FrameUBO order matches", decls == expect, str(decls))

# 3. taa.comp push constant is 8 floats, last member is the jitter delta.
pc = re.search(r"layout\(push_constant\)\s*uniform Push\s*\{(.*?)\}\s*pc;", taa, re.S)
pcd = re.findall(r"(vec2|float)\s+(\w+)\s*;", pc.group(1) if pc else "")
want = [("vec2", "texel"), ("float", "blend"), ("float", "depthRejectRel"),
        ("float", "znear"), ("float", "zfar"), ("vec2", "jitterDeltaPx")]
check("taa.comp push constants match", pcd == want, str(pcd))
check("taa.comp applies the delta",
      "pc.jitterDeltaPx * pc.texel" in taa,
      "expression present" if "pc.jitterDeltaPx * pc.texel" in taa else "MISSING")

# 4. renderer.cpp converts the delta to pixels with the *0.5*res factor.
check("renderer.cpp scales jitter to pixels",
      re.search(r"jitDelta\[0\]\s*=\s*0\.5f\s*\*\s*\(f\.prevJitter\[0\]\s*-\s*f\.jitter\[0\]\)\s*\*\s*\(float\)rw", src) is not None)

# ---------------------------------------------------------- numeric checks --
print("\nnumeric checks")

texel = (1.0 / RW, 1.0 / RH)


def jitter_px(i):
    """The exact pixel-space jitter the app computes."""
    return (0.5 * (2.0 * H2[i] - 1.0), 0.5 * (2.0 * H3[i] - 1.0))


def ndc_to_uv(n):
    return (n[0] * 0.5 + 0.5, n[1] * 0.5 + 0.5)


# An arbitrary world point projected by two arbitrary camera matrices.
# We do not need a real projection: the identity only has to be linear in
# NDC, so any pair of NDC positions exercises the same algebra.
worst_new = 0.0
worst_old = 0.0
min_old = 1e9

for i in range(16):
    jc = jitter_px(i)
    jp = jitter_px((i + 15) % 16)

    ndc_cur = (0.3213, -0.1187)
    ndc_prev = (0.3011, -0.1042)          # moved a little

    vel = (ndc_cur[0] - ndc_prev[0], ndc_cur[1] - ndc_prev[1])

    # The fragment being shaded sits at the JITTERED position.
    uv = (ndc_to_uv(ndc_cur)[0] + jc[0] * texel[0],
          ndc_to_uv(ndc_cur)[1] + jc[1] * texel[1])

    # Where the same world point was rasterised last frame.
    expected = (ndc_to_uv(ndc_prev)[0] + jp[0] * texel[0],
                ndc_to_uv(ndc_prev)[1] + jp[1] * texel[1])

    new = (uv[0] - vel[0] * 0.5 + (jp[0] - jc[0]) * texel[0],
           uv[1] - vel[1] * 0.5 + (jp[1] - jc[1]) * texel[1])
    old = (uv[0] - vel[0] * 0.5,
           uv[1] - vel[1] * 0.5)

    e_new = max(abs(new[0] - expected[0]), abs(new[1] - expected[1])) * RW
    e_old = max(abs(old[0] - expected[0]), abs(old[1] - expected[1])) * RW
    worst_new = max(worst_new, e_new)
    worst_old = max(worst_old, e_old)
    min_old = min(min_old, e_old)

check("corrected lookup is exact (< 1e-3 px)", worst_new < 1e-3,
      "worst {:.2e} px".format(worst_new))
check("uncorrected lookup is always wrong", min_old > 0.05,
      "worst {:.3f} px, best {:.3f} px".format(worst_old, min_old))

# Static camera: velocity is exactly zero, so the whole error is the jitter
# delta. This is the case that decides whether a still image is sharp.
worst_static = 0.0
for i in range(16):
    jc = jitter_px(i)
    jp = jitter_px((i + 15) % 16)
    uv = (0.5 + jc[0] * texel[0], 0.5 + jc[1] * texel[1])
    expected = (0.5 + jp[0] * texel[0], 0.5 + jp[1] * texel[1])
    new = (uv[0] + (jp[0] - jc[0]) * texel[0], uv[1] + (jp[1] - jc[1]) * texel[1])
    worst_static = max(worst_static, abs(new[0] - expected[0]) * RW)
check("static camera: history lookup is exact", worst_static < 1e-3,
      "worst {:.2e} px".format(worst_static))

# The uncorrected static-camera error is the number that produces blur.
rms = 0.0
for i in range(16):
    jc = jitter_px(i)
    jp = jitter_px((i + 15) % 16)
    d = ((jp[0] - jc[0]) ** 2 + (jp[1] - jc[1]) ** 2) * 0.5
    rms += d
rms = math.sqrt(rms / 16.0)
check("uncorrected static error is sub-pixel but real", 0.2 < rms < 1.0,
      "RMS {:.3f} px (this is the permanent softness the fix removes)".format(rms))

# --------------------------------------------------------------- blur model --
# A step edge sampled with a sub-pixel offset. Uncorrected accumulation is a
# 16-tap average over the jitter sequence (the history never realigns), which
# widens the edge. Corrected accumulation re-aligns and reproduces the sharp
# frame. We model the 10-90 % rise width in pixels.
def edge_width(samples, x0):
    lo = hi = None
    for k in range(1, len(samples)):
        a, b = samples[k - 1], samples[k]
        if lo is None and a < 0.1 <= b:
            lo = (k - 1) + (0.1 - a) / (b - a)
        if hi is None and a < 0.9 <= b:
            hi = (k - 1) + (0.9 - a) / (b - a)
    return (hi - lo) if (lo is not None and hi is not None) else float("nan")


def render_edge(offsets, edge=32.5):
    n = 64
    out = []
    for x in range(n):
        acc = 0.0
        for o in offsets:
            acc += 1.0 if (x + 0.5 - o) >= edge else 0.0
        out.append(acc / len(offsets))
    return out


sharp = render_edge([0.0])
blurred = render_edge([o for o in (jitter_px(i)[0] for i in range(16))])
w_sharp = edge_width(sharp, 32.0)
w_blur = edge_width(blurred, 32.0)
check("jitter average widens a step edge", w_blur > w_sharp + 0.3,
      "{:.2f} px sharp -> {:.2f} px blurred".format(w_sharp, w_blur))

print("")
print("{}/{} checks passed".format(CHECKS - FAIL, CHECKS))
sys.exit(1 if FAIL else 0)
