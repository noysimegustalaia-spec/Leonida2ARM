#!/usr/bin/env python3
"""
test_layout.py - pin every CPU/GPU struct layout in one place.

A stale shader or a reordered field produces a validation error at best and
garbage at worst. This test parses the C++ structs out of renderer.cpp and the
matching blocks out of the GLSL, computes the offsets on both sides, and
asserts they agree. It also checks the size passed to vkCmdPushConstants,
because that size - not the struct declaration - is what the driver sees.

The layouts are small and explicit (all 4-byte scalars or 16-byte vectors), so
a simple cumulative-offset model is exact. This is deliberately not a general
SPIR-V reflection tool: it is a pin against accidental edits.

No device needed.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "app" / "src" / "renderer.cpp"
GBUF_V = ROOT / "app" / "shaders" / "gbuffer.vert"
GBUF_F = ROOT / "app" / "shaders" / "gbuffer.frag"
LIGHT = ROOT / "app" / "shaders" / "lighting.comp"
SHADOW = ROOT / "app" / "shaders" / "shadow.vert"
TAA = ROOT / "app" / "shaders" / "taa.comp"
BLUR = ROOT / "app" / "shaders" / "blur.comp"
UP = ROOT / "app" / "shaders" / "upscale.comp"
PRESENT = ROOT / "app" / "shaders" / "present.frag"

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
gbuf_v = read(GBUF_V)
gbuf_f = read(GBUF_F)
light = read(LIGHT)
shadow = read(SHADOW)
taa = read(TAA)
blur = read(BLUR)
up = read(UP)
present = read(PRESENT)


# ---------------------------------------------------------------- C++ side --
CPP_FIELD = re.compile(r"(float|uint32_t|int32_t|uint|int)\s+(\w+)\s*(?:\[(\d+)\])?\s*;")


def cpp_fields(body):
    out = []
    off = 0
    # Declarations may be comma-separated (`uint32_t a, b, c, d;`), so split
    # the declarator list before measuring.
    for m in re.finditer(r"(float|uint32_t|int32_t|uint|int)\s+([^;]+);", body):
        t = m.group(1)
        for part in m.group(2).split(","):
            d = re.match(r"\s*(\w+)\s*(?:\[(\d+)\])?\s*$", part)
            if not d:
                continue
            name, n = d.group(1), int(d.group(2) or 1)
            size = 4 * n
            out.append((name, off, size, t, n))
            off += size
    return out, off


def cpp_struct(text, name):
    m = re.search(r"struct\s+" + re.escape(name) + r"\s*\{(.*?)\};", text, re.S)
    if not m:
        return None, None
    return cpp_fields(m.group(1))


def cpp_anon(text, var):
    # [^{}] is deliberate: `.*?` would start at the first anonymous struct in
    # the file and swallow every later one until it found `} var;`.
    m = re.search(r"struct\s*\{([^{}]*)\}\s*" + re.escape(var) + r"\s*;", text, re.S)
    if not m:
        return None, None
    return cpp_fields(m.group(1))


# --------------------------------------------------------------- GLSL side --
GLSL_FIELD = re.compile(r"(mat4|vec4|uvec4|vec3|vec2|uint|int|float)\s+(\w+)\s*(?:\[(\d+)\])?\s*;")
GLSL_SIZE = {"mat4": 64, "vec4": 16, "uvec4": 16, "vec3": 12,
             "vec2": 8, "uint": 4, "int": 4, "float": 4}
GLSL_ALIGN = {"mat4": 16, "vec4": 16, "uvec4": 16, "vec3": 16,
              "vec2": 8, "uint": 4, "int": 4, "float": 4}


def align_up(v, a):
    return (v + a - 1) // a * a


def glsl_fields(text, header):
    """header is e.g. 'FrameUBO' or 'Push'; finds the block and its instance."""
    m = re.search(r"(?:layout\([^)]*\)\s*)?uniform\s+" + re.escape(header) +
                  r"\s*\{(.*?)\}\s*\w+\s*;", text, re.S)
    if not m:
        return None, None
    body = re.sub(r"//.*", "", m.group(1))
    out = []
    off = 0
    for d in GLSL_FIELD.finditer(body):
        t, name, n = d.group(1), d.group(2), int(d.group(3) or 1)
        a = GLSL_ALIGN[t]
        off = align_up(off, a)
        stride = align_up(GLSL_SIZE[t], a)
        size = stride * n
        out.append((name, off, size, t, n))
        off += size
    return out, off


def offsets(fields):
    return [(off, size) for _, off, size, _, _ in fields]


def names(fields):
    return [n for n, _, _, _, _ in fields]


# ---------------------------------------------------------------- checks ----
print("CPU/GPU layout verification")

print("\nFrameUbo / FrameUBO")
cf, csz = cpp_struct(src, "FrameUbo")
gf, gsz = glsl_fields(gbuf_v, "FrameUBO")
check("C++ FrameUbo is 160 B", csz == 160, "{} B".format(csz))
check("GLSL FrameUBO is 160 B", gsz == 160, "{} B".format(gsz))
check("FrameUbo offsets match", cf and gf and offsets(cf) == offsets(gf),
      "cpp {} vs glsl {}".format(offsets(cf or []), offsets(gf or [])))
check("FrameUbo order matches (jitter->jitterNDC)",
      cf and gf and names(cf)[:3] == names(gf)[:3] and
      names(cf)[3] == "jitter" and names(gf)[3] == "jitterNDC" and
      names(cf)[4] == names(gf)[4] == "prevJitter",
      "{} vs {}".format(names(cf or []), names(gf or [])))

print("\nLightUbo / LightUBO")
cf, csz = cpp_struct(src, "LightUbo")
gf, gsz = glsl_fields(light, "LightUBO")
check("C++ LightUbo is 544 B", csz == 544, "{} B".format(csz))
check("GLSL LightUBO is 544 B", gsz == 544, "{} B".format(gsz))
check("LightUbo offsets match", cf and gf and offsets(cf) == offsets(gf),
      "cpp {} vs glsl {}".format(offsets(cf or []), offsets(gf or [])))
check("LightUbo names and order match", cf and gf and names(cf) == names(gf),
      "{} vs {}".format(names(cf or []), names(gf or [])))

print("\nPush constants")
cf, csz = cpp_struct(src, "PushModel")
gf, gsz = glsl_fields(gbuf_v, "Push")
check("C++ PushModel is 72 B", csz == 72, "{} B".format(csz))
check("gbuffer push is 72 B", gsz == 72, "{} B".format(gsz))
check("PushModel offsets match", cf and gf and offsets(cf) == offsets(gf))

cf, csz = cpp_anon(src, "spc")
gf, gsz = glsl_fields(shadow, "Push")
check("C++ shadow push is 68 B", csz == 68, "{} B".format(csz))
check("shadow.vert push is 68 B", gsz == 68, "{} B".format(gsz))
check("shadow push offsets match", cf and gf and offsets(cf) == offsets(gf))

cf, csz = cpp_anon(src, "tp")
gf, gsz = glsl_fields(taa, "Push")
check("C++ TAA push is 32 B", csz == 32, "{} B".format(csz))
check("taa.comp push is 32 B", gsz == 32, "{} B".format(gsz))
check("TAA push offsets match", cf and gf and offsets(cf) == offsets(gf))

cf, csz = cpp_anon(src, "bp")
gf, gsz = glsl_fields(blur, "Push")
check("C++ blur push is 16 B", csz == 16, "{} B".format(csz))
check("blur.comp push is 16 B", gsz == 16, "{} B".format(gsz))
check("blur push offsets match", cf and gf and offsets(cf) == offsets(gf))

cf, csz = cpp_anon(src, "up")
gf, gsz = glsl_fields(up, "Push")
check("C++ upscale push is 32 B", csz == 32, "{} B".format(csz))
check("upscale.comp push is 32 B", gsz == 32, "{} B".format(gsz))
check("upscale push offsets match", cf and gf and offsets(cf) == offsets(gf))

cf, csz = cpp_anon(src, "pc")
gf, gsz = glsl_fields(present, "Push")
check("C++ present push is 16 B", csz == 16, "{} B".format(csz))
check("present.frag push is 16 B", gsz == 16, "{} B".format(gsz))
check("present push offsets match", cf and gf and offsets(cf) == offsets(gf))

print("\nmaterial + shadow UBO")
cf, csz = cpp_struct(src, "MaterialGpu")
gf, gsz = glsl_fields(gbuf_f, "Material")
# Material is declared as a plain struct, not a uniform block; strip the
# trailing name if the regex did not match.
if gf is None:
    m = re.search(r"struct\s+Material\s*\{(.*?)\};", gbuf_f, re.S)
    body = re.sub(r"//.*", "", m.group(1)) if m else ""
    out = []
    off = 0
    for d in GLSL_FIELD.finditer(body):
        t, name, n = d.group(1), d.group(2), int(d.group(3) or 1)
        a = GLSL_ALIGN[t]
        off = align_up(off, a)
        stride = align_up(GLSL_SIZE[t], a)
        size = stride * n
        out.append((name, off, size, t, n))
        off += size
    gf, gsz = out, off
check("C++ MaterialGpu is 64 B", csz == 64, "{} B".format(csz))
check("GLSL Material is 64 B", gsz == 64, "{} B".format(gsz))
check("Material offsets match", cf and gf and offsets(cf) == offsets(gf))

gf, gsz = glsl_fields(shadow, "ShadowUBO")
check("ShadowUBO is 128 B (2 mat4)", gsz == 128, "{} B".format(gsz))
check("shadow UBO descriptor is 128 B", "VkDescriptorBufferInfo dbiShadow{shadowUBO, 0, 128}" in src)
check("frame UBO descriptor uses sizeof(FrameUbo)",
      "VkDescriptorBufferInfo dbiFrame{frameUBO, 0, sizeof(FrameUbo)}" in src)
check("light UBO descriptor uses sizeof(LightUbo)",
      "VkDescriptorBufferInfo dbiLight{lightUBO, 0, sizeof(LightUbo)}" in src)

print("\nvkCmdPushConstants sizes")
for pat, label in [
    (r"0,\s*sizeof\(spc\),\s*&spc", "shadow uses sizeof(spc)"),
    (r"0,\s*sizeof\(PushModel\),\s*&pc", "gbuffer uses sizeof(PushModel)"),
    (r"0,\s*sizeof\(tp\),\s*&tp", "TAA uses sizeof(tp)"),
    (r"0,\s*sizeof\(bp\),\s*&bp", "blur uses sizeof(bp)"),
    (r"0,\s*sizeof\(up\),\s*&up", "upscale uses sizeof(up)"),
    (r"VK_SHADER_STAGE_FRAGMENT_BIT,\s*0,\s*16,\s*&pc", "present passes 16 B"),
]:
    check(label, re.search(pat, src, re.S) is not None)

print("")
print("{}/{} checks passed".format(CHECKS - FAIL, CHECKS))
sys.exit(1 if FAIL else 0)
