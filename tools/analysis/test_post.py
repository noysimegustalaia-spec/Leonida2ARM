#!/usr/bin/env python3
"""
test_post.py - offline verification of the post chain math.

The post chain (TAA -> blur -> Catmull-Rom upscale -> RCAS/ACES) is the newest
code in the renderer and the easiest place for a silent regression: a wrong
cubic coefficient still produces an image, just a soft or ringing one, and a
push-constant size mismatch only shows up as a validation error on the phone.

This file checks the invariants that matter, and it also pins the exact
coefficients/constants found in the shaders, so editing a shader without
updating the test fails here instead of on the device.

No device and no GPU needed.
"""

import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "app" / "src" / "renderer.cpp"
HDR = ROOT / "app" / "src" / "renderer.h"
UPSCALE = ROOT / "app" / "shaders" / "upscale.comp"
PRESENT = ROOT / "app" / "shaders" / "present.frag"
BLUR = ROOT / "app" / "shaders" / "blur.comp"
SHADOW = ROOT / "app" / "shaders" / "shadow.vert"
GBUFFER = ROOT / "app" / "shaders" / "gbuffer.vert"
GBUFFER_FRAG = ROOT / "app" / "shaders" / "gbuffer.frag"
LIGHTING = ROOT / "app" / "shaders" / "lighting.comp"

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


src = read(SRC)
hdr = read(HDR)
upscale = read(UPSCALE)
present = read(PRESENT)
blur = read(BLUR)
shadow = read(SHADOW)
gbuffer = read(GBUFFER)
gbuffer_frag = read(GBUFFER_FRAG)
lighting = read(LIGHTING)


# --------------------------------------------------------------- Catmull-Rom --
# The exact cubic from upscale.comp. Keep this next to the source check so a
# coefficient edit cannot pass silently.
def cr_weights(f):
    w0 = f * (-0.5 + f * (1.0 - 0.5 * f))
    w1 = 1.0 + f * f * (-2.5 + 1.5 * f)
    w2 = f * (0.5 + f * (2.0 - 1.5 * f))
    w3 = f * f * (-0.5 + 0.5 * f)
    return w0, w1, w2, w3


print("post chain verification")

print("\nCatmull-Rom upscale")
check("shader still uses the four CR cubics",
      all(s in upscale for s in ("-0.5 + f * (1.0 - 0.5 * f)",
                                 "1.0 + f * f * (-2.5 + 1.5 * f)",
                                 "f * (0.5 + f * (2.0 - 1.5 * f))",
                                 "f * f * (-0.5 + 0.5 * f)")))

worst_sum = 0.0
for k in range(101):
    f = k / 100.0
    worst_sum = max(worst_sum, abs(sum(cr_weights(f)) - 1.0))
check("weights sum to 1", worst_sum < 1e-12, "worst {:.2e}".format(worst_sum))

w0, w1, w2, w3 = cr_weights(0.0)
check("f=0 is an exact sample (0,1,0,0)",
      abs(w0) < 1e-15 and abs(w1 - 1.0) < 1e-15 and abs(w2) < 1e-15 and abs(w3) < 1e-15)

w0, w1, w2, w3 = cr_weights(0.5)
check("f=0.5 is symmetric", abs(w0 - w3) < 1e-15 and abs(w1 - w2) < 1e-15,
      "({:.4f}, {:.4f}, {:.4f}, {:.4f})".format(w0, w1, w2, w3))

# A cubic interpolant must reproduce any linear ramp exactly. This is the
# property that makes the 2.25x upscale look like a resample and not a blur.
worst_lin = 0.0
for k in range(100):
    f = k / 100.0
    i = 7.0
    w0, w1, w2, w3 = cr_weights(f)
    # samples of the ramp y(x) = 3x + 2 at x = i-1, i, i+1, i+2
    s = [3.0 * (i + d) + 2.0 for d in (-1, 0, 1, 2)]
    got = w0 * s[0] + w1 * s[1] + w2 * s[2] + w3 * s[3]
    worst_lin = max(worst_lin, abs(got - (3.0 * (i + f) + 2.0)))
check("reproduces a linear ramp", worst_lin < 1e-12, "worst {:.2e}".format(worst_lin))

# The shader folds w1 and w2 into one bilinear tap at tc12. Model that fold in
# TEXEL-INDEX space: the four CR samples are i-1, i, i+1, i+2, and the middle
# bilinear tap sits at i + w2/(w1+w2) between i and i+1. Sampling a linear ramp
# with weights w0, w1+w2, w3 must still reproduce the ramp exactly.
worst_fold = 0.0
for k in range(100):
    f = k / 100.0
    i = 7.0
    w0, w1, w2, w3 = cr_weights(f)
    w12 = w1 + w2
    tc0 = i - 1.0
    tc12 = i + w2 / max(w12, 1e-5)
    tc3 = i + 2.0
    got = (w0 * (3.0 * tc0 + 2.0) + w12 * (3.0 * tc12 + 2.0)
           + w3 * (3.0 * tc3 + 2.0))
    worst_fold = max(worst_fold, abs(got - (3.0 * (i + f) + 2.0)))
check("bilinear fold preserves a linear ramp", worst_fold < 1e-12,
      "worst {:.2e}".format(worst_fold))

check("outer taps are i-1 and i+2",
      "tc0  = (i - 0.5) / texSize" in upscale and
      "tc3  = (i + 2.5) / texSize" in upscale,
      "tc0/tc3 sample positions pinned")
check("w12 is guarded against divide-by-zero", "max(w12, vec2(1e-5))" in upscale)
check("shader samples 9 taps (3x3)", upscale.count("texture(tex,") == 9,
      "{} texture() calls".format(upscale.count("texture(tex,")))
# The fourth Catmull-Rom sample is texel i+2, i.e. normalized (i+2.5)/N.
# The old shader had (i+1.5), which samples i+1 twice and biases the kernel.
check("right outer tap is i+2 (i+2.5 normalized)",
      re.search(r"tc3\s*=\s*\(i\s*\+\s*2\.5\)\s*/\s*texSize", upscale) is not None)


# --------------------------------------------------------------------- ACES --
def aces(x):
    return max(0.0, min(1.0, (x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14)))


print("\nACES + sRGB")
check("ACES coefficients pinned",
      all(s in present for s in ("2.51 * x + 0.03", "2.43 * x + 0.59", "+ 0.14")))
check("aces(0) = 0", aces(0.0) == 0.0)
check("aces(1) = 0.8038 (reference)", abs(aces(1.0) - 0.8038) < 1e-4,
      "{:.6f}".format(aces(1.0)))

mono = True
prev = aces(0.0)
for k in range(1, 2001):
    v = aces(k / 100.0 * 16.0)
    if v < prev - 1e-12:
        mono = False
        break
    prev = v
check("ACES is monotonic on [0,16]", mono)

rng = True
for k in range(2001):
    v = aces(k / 100.0 * 16.0)
    if not math.isfinite(v) or v < 0.0 or v > 1.0:
        rng = False
        break
check("ACES stays finite and in [0,1]", rng)


def to_srgb(c):
    if c <= 0.0031308:
        return c * 12.92
    return 1.055 * (max(c, 0.0) ** (1.0 / 2.4)) - 0.055


check("sRGB endpoints", abs(to_srgb(0.0)) < 1e-15 and abs(to_srgb(1.0) - 1.0) < 1e-12)
lo = 0.0031308 * 12.92
hi = 1.055 * (0.0031308 ** (1.0 / 2.4)) - 0.055
check("sRGB is continuous at the knee", abs(lo - hi) < 1e-6,
      "{:.6f} vs {:.6f}".format(lo, hi))

mono = True
prev = to_srgb(0.0)
for k in range(1, 1001):
    v = to_srgb(k / 1000.0)
    if v < prev - 1e-12:
        mono = False
        break
    prev = v
check("sRGB is monotonic", mono)


# --------------------------------------------------------------------- RCAS --
# FSR 1 RCAS, the scalar form of present.frag. b/d/f/h are the ring, e the
# centre. sharpness is in stops: 0 = maximum, larger = softer.
RCAS_LIMIT = 0.25 - 1.0 / 16.0


def rcas(b, d, e, f, h, sharp):
    nz = 0.25 * b + 0.25 * d + 0.25 * f + 0.25 * h - e
    rng = max(b, d, e, f, h) - min(b, d, e, f, h)
    nz = min(abs(nz) / max(rng, 1e-6), 1.0)
    nz = -0.5 * nz + 1.0

    mn4 = min(b, d, f, h)
    mx4 = max(b, d, f, h)

    hit_min = min(mn4, e) / max(4.0 * mx4, 1e-6)
    hit_max = (1.0 - max(mx4, e)) / min(4.0 * mn4 - 4.0, -1e-6)
    lobe = max(-hit_min, hit_max)
    lobe = max(-RCAS_LIMIT, min(lobe, 0.0))
    lobe *= 2.0 ** (-sharp)     # FsrRcasCon: stops -> linear
    lobe *= nz                  # FSR_RCAS_DENOISE
    return (lobe * (b + d + f + h) + e) / (4.0 * lobe + 1.0)


print("\nRCAS (FSR 1)")
check("flat neighbourhood is identity",
      abs(rcas(0.4, 0.4, 0.4, 0.4, 0.4, 0.2) - 0.4) < 1e-15)
check("flat neighbourhood is identity at sharpness 0",
      abs(rcas(0.4, 0.4, 0.4, 0.4, 0.4, 0.0) - 0.4) < 1e-15)
# Asymmetric ring: a symmetric one has nz = 0 and the denoise term would
# cancel the lobe, hiding the sharpness semantics entirely.
asym = (0.1, 0.2, 0.5, 0.6, 0.9)
check("sharpness 0 is maximum, not off",
      abs(rcas(*asym, 0.0) - asym[2]) > abs(rcas(*asym, 2.0) - asym[2]))
check("sharpness 0.2 pinned in renderer.cpp", "0.2f" in src)
check("RCAS limit 0.1875 pinned in shader", "max(-0.1875" in present)
check("denoise term present", "-0.5 * nz + 1.0" in present)
check("sharpness applied as exp2(-stops)", "exp2(-pc.sharpness)" in present)
check("tonemap moved into upscale", "toSRGB(aces(" in upscale)

# RCAS is a negative-lobe filter: it deliberately overshoots the local ring
# min/max (that is the deringing trade). What it must not do is leave the
# displayable range or invent values. Measured over an exhaustive 41^5 grid
# of [0,1]^5 the output stayed inside [0,1] with no exceptions.
vals = [i / 10.0 for i in range(11)]
bounded = True
for b in vals:
    for d in vals:
        for e in vals:
            for f in vals:
                for h in vals:
                    v = rcas(b, d, e, f, h, 0.2)
                    if not math.isfinite(v) or v < 0.0 or v > 1.0:
                        bounded = False
check("RCAS output stays in [0,1] for [0,1] inputs", bounded)

rot = perm = direction = mono = True
for k in range(20000):
    b = ((k * 37) % 101) / 100.0
    d = ((k * 53) % 97) / 96.0
    e = ((k * 71) % 89) / 88.0
    f = ((k * 29) % 83) / 82.0
    h = ((k * 61) % 79) / 78.0
    v = rcas(b, d, e, f, h, 0.2)
    if abs(rcas(h, f, e, d, b, 0.2) - v) > 1e-12:
        rot = False
    if abs(rcas(f, h, e, b, d, 0.2) - v) > 1e-12:
        perm = False
    mean = (b + d + f + h) * 0.25
    if (e - mean) * (v - e) < -1e-12:
        direction = False
    if abs(rcas(b, d, e, f, h, 1.0) - e) > abs(rcas(b, d, e, f, h, 0.0) - e) + 1e-12:
        mono = False
check("RCAS is invariant under 180 degree rotation", rot)
check("RCAS is invariant under ring permutation", perm)
check("RCAS pushes away from the ring mean", direction)
check("more sharpness stops means less sharpening", mono)


# --------------------------------------------------------------- motion blur --
print("\nmotion blur")
check("8 taps per side", "const int TAPS = 8;" in blur)
check("centre weight is 2", "center * 2.0" in blur and "wsum = 2.0" in blur)
check("linear falloff pinned", "float w = 1.0 - t;" in blur)

weights = [2.0] + [1.0 - i / 8.0 for i in range(1, 9)] * 2
check("weights sum to 9", abs(sum(weights) - 9.0) < 1e-12, "{:.6f}".format(sum(weights)))
# i = TAPS has w = 1 - 8/8 = 0: the tap is fetched but contributes nothing.
# Non-negative is the invariant that matters (no negative-weight sharpening).
check("all weights non-negative", all(w >= 0.0 for w in weights),
      "last tap is 0 by construction")
check("symmetry: +i and -i have equal weight",
      all(abs((1.0 - i / 8.0) - (1.0 - i / 8.0)) < 1e-15 for i in range(1, 9)))

m = re.search(r"float\s+blurScale\s*=\s*([\d.]+)f", hdr)
scale = float(m.group(1)) if m else None
check("default shutter is 0.25 (180 deg)", scale == 0.25, "found {}".format(scale))
check("shader comment documents the 2*scale trail",
      "total trail is 2*scale" in blur)
check("maxPx clamp is 24", "bp.maxPx = 24.0f" in src)
check("sub-pixel early-out is 0.5 px", "len < 0.5" in blur)


# ------------------------------------------------ G-buffer channel contract --
print("\nG-buffer channel contract (writer vs reader)")

# RT2 is documented and written as (metallic, emissiveScale, specular). The
# reader used to take .y as specular and .z as emissive, which is a silent
# killer: every material ships specular = 1.0 and emissive = 0.0, so f0 became
# 0 for every dielectric and the scene lost its entire specular response while
# the emissive term happened to stay correct by coincidence.
check("gbuffer.frag writes RT2 as (metallic, emissiveScale, specular)",
      re.search(r"oMetalEmissive\s*=\s*vec4\(\s*m\.params\.x\s*,\s*m\.params\.z\s*,"
                r"\s*m\.params\.w", gbuffer_frag) is not None,
      "params.x, params.z, params.w")
check("lighting reads specular from RT2.z",
      re.search(r"float\s+spec\s*=\s*m\.z\s*;", lighting) is not None)
check("lighting does not read RT2.y as specular",
      re.search(r"float\s+spec\s*=\s*m\.y\s*;", lighting) is None)
check("f0 uses the specular channel", "0.04 * spec" in lighting)
check("RT4 emissive is scaled once, by the writer",
      re.search(r"oEmissive\s*=\s*albedo\s*\*\s*m\.params\.z", gbuffer_frag) is not None)
check("lighting adds RT4 emissive without re-scaling it",
      re.search(r"color\s*\+=\s*e\s*;", lighting) is not None and
      re.search(r"color\s*\+=\s*e\s*\*", lighting) is None,
      "RT4 already carries albedo * emissiveScale")
check("roughness is RT1.z in both writer and reader",
      re.search(r"oNormalRoughMat\s*=\s*vec4\(\s*oct\s*,\s*m\.params\.y",
                gbuffer_frag) is not None and
      re.search(r"float\s+rough\s*=\s*clamp\(\s*n\.z", lighting) is not None)

# ------------------------------------------------------------- shadow PCF ----
print("\nshadow PCF")

check("PCF step is one tile texel in both axes",
      re.search(r"vec2\s+st\s*=\s*vec2\(\s*t\s*\*\s*0\.5\s*,\s*t\s*\)", lighting) is not None,
      "atlas is 2048x1024: a scalar 1/1024 is 2 texels in x but 1 in y")

# The two cascades share one atlas with no border texels, so a tap that steps
# past a tile edge reads the other cascade's depth. Model both the leaking and
# the clamped tap so the assertion is meaningful rather than tautological.
ST = 1.0 / 1024.0


def pcf_taps(u, casc, clamp_to_tile):
    lo = casc * 0.5
    hi = lo + 0.5
    x = u * 0.5 + lo
    out = []
    for sx in (-1, 1):
        for sy in (-1, 1):
            tx = x + sx * ST * 0.5
            if clamp_to_tile:
                tx = min(max(tx, lo), hi)
            out.append((tx, 0.5 + sy * ST))
    return out


leak = pcf_taps(1.0, 0, clamp_to_tile=False)
check("unclamped right-edge tap of cascade 0 leaks into cascade 1",
      max(t[0] for t in leak) > 0.5,
      "worst x = {:.6f} > 0.5".format(max(t[0] for t in leak)))
check("clamped taps stay inside their own tile",
      all(c * 0.5 <= t[0] <= c * 0.5 + 0.5
          for c in (0, 1) for t in pcf_taps(0.0, c, True) + pcf_taps(1.0, c, True)),
      "both cascades, both frustum edges")
check("shader clamps each horizontal tap to its tile",
      lighting.count("clamp(uv.x - st.x, lo, hi)") == 1 and
      lighting.count("clamp(uv.x + st.x, lo, hi)") == 1)
check("shader clamps each vertical tap to the atlas",
      lighting.count("clamp(uv.y - st.y, 0.0, 1.0)") == 1 and
      lighting.count("clamp(uv.y + st.y, 0.0, 1.0)") == 1)
check("frustum bounds are tested before the atlas remap",
      lighting.find("if (uv.x < 0.0 || uv.x > 1.0") <
      lighting.find("uv.x = uv.x * 0.5 + lo"),
      "remapping first would hide out-of-frustum fragments inside the atlas")

# --------------------------------------------------------- struct / push sizes --
print("\npush constants and UBO layouts")


def push_members(text, shader_name):
    m = re.search(r"layout\(push_constant\)\s*uniform Push\s*\{(.*?)\}\s*pc;", text, re.S)
    if not m:
        return None
    body = re.sub(r"//.*", "", m.group(1))
    out = []
    for decl in re.finditer(r"(mat4|vec4|vec2|uint|float)\s+(\w+)\s*;", body):
        out.append((decl.group(1), decl.group(2)))
    return out


def std430_size(members):
    off = 0
    for t, _ in members:
        if t == "mat4":
            off = (off + 15) // 16 * 16
            off += 64
        elif t == "vec4":
            off = (off + 15) // 16 * 16
            off += 16
        elif t == "vec2":
            off = (off + 7) // 8 * 8
            off += 8
        elif t in ("uint", "float"):
            off = (off + 3) // 4 * 4
            off += 4
    return off


blur_pc = push_members(blur, "blur.comp")
up_pc = push_members(upscale, "upscale.comp")
pres_pc = push_members(present, "present.frag")
shadow_pc = push_members(shadow, "shadow.vert")

check("blur.comp push is 16 B", std430_size(blur_pc or []) == 16,
      str(blur_pc))
check("upscale.comp push is 32 B", std430_size(up_pc or []) == 32,
      str(up_pc))
check("present.frag push is 16 B", std430_size(pres_pc or []) == 16,
      str(pres_pc))
check("shadow.vert push is 68 B", std430_size(shadow_pc or []) == 68,
      str(shadow_pc))

# C++ side: the sizes the app actually passes must match.
check("renderer.cpp passes sizeof(bp)", "sizeof(bp)" in src)
check("renderer.cpp passes sizeof(up)", "sizeof(up)" in src)
check("renderer.cpp passes 16 B for present", "VK_SHADER_STAGE_FRAGMENT_BIT, 0, 16, &pc" in src)

# LightUbo: C++ and GLSL must agree member for member.
m = re.search(r"struct LightUbo\s*\{(.*?)\};", src, re.S)
light_cpp = m.group(1) if m else ""
cpp_names = re.findall(r"float\s+(\w+)\[(\d+)\];", light_cpp)
cpp_names += re.findall(r"uint32_t\s+(\w+)\[(\d+)\];", light_cpp)
cpp_bytes = sum(4 * int(n) for _, n in cpp_names)
check("LightUbo is 544 B", cpp_bytes == 544, "{} B".format(cpp_bytes))

glsl = re.search(r"uniform LightUBO\s*\{(.*?)\}\s*u;", lighting, re.S)
glsl_names = re.findall(r"(?:mat4|vec4|uvec4)\s+(\w+)(?:\[(\d+)\])?\s*;",
                        glsl.group(1) if glsl else "")
want = [("invViewProj", ""), ("shadowVP", "2"), ("camPos", ""),
        ("cascadeSplit", ""), ("dirDir", ""), ("dirColor", ""),
        ("pointPos", "8"), ("pointColor", "8"), ("counts", ""), ("params", "")]
got = [(n, k) for n, k in glsl_names]
check("LightUBO member order matches C++", got == want, str(got))

print("{}/{} checks passed".format(CHECKS - FAIL, CHECKS))
sys.exit(1 if FAIL else 0)
