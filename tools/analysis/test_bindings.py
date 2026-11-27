#!/usr/bin/env python3
"""
test_bindings.py - offline verification of the descriptor / vertex / push contract.

Every one of these mistakes compiles cleanly and only shows up on the device:

  * a shader declares binding 7 but the C++ layout stops at 6
    -> validation error, or a garbage descriptor
  * the descriptor pool is too small for the sets actually allocated
    -> VK_ERROR_OUT_OF_POOL_MEMORY before the first frame
  * a storage image created without VK_IMAGE_USAGE_STORAGE_BIT
    -> validation error / undefined behaviour on first dispatch
  * a sampled depth image created without VK_IMAGE_USAGE_SAMPLED_BIT
    -> validation error, undefined sampling
  * a vertex attribute offset that no longer matches the C++ Vertex struct
    -> geometry renders as garbage (this already happened once, see STATUS 5.1)
  * a push-constant range smaller than the block the shader reads
    -> VUID-vkCmdPushConstants-size-00369

It parses the GLSL and the C++ and compares them, so it fails on a real edit
rather than on a hardcoded copy of the answer.

No device needed.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHADERS = ROOT / "app" / "shaders"
SRC = ROOT / "app" / "src" / "renderer.cpp"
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


src = read(SRC)
hdr = read(HDR)

SAMPLER = "COMBINED_IMAGE_SAMPLER"
UBO = "UNIFORM_BUFFER"
STORAGE = "STORAGE_IMAGE"

# ---------------------------------------------------------------- shaders --
print("shader binding declarations")

# `uniform writeonly image2D` must classify as STORAGE, so the memory
# qualifiers have to be consumed before the declaration name is captured.
BIND_RE = re.compile(
    r"layout\s*\(\s*set\s*=\s*(\d+)\s*,\s*binding\s*=\s*(\d+)\s*(?:,\s*([^)]*))?\)\s*"
    r"uniform\s+(?:(?:writeonly|readonly|coherent|volatile)\s+)*(\w+)"
)

SHADER_FILES = ["gbuffer.vert", "gbuffer.frag", "shadow.vert", "shadow.frag",
                "lighting.comp", "taa.comp", "blur.comp", "upscale.comp",
                "present.frag"]


def shader_bindings(name):
    """{binding: type} for set 0, plus the set of set indices seen."""
    text = read(SHADERS / name)
    out = {}
    sets = set()
    for m in BIND_RE.finditer(text):
        s, b, decl = int(m.group(1)), int(m.group(2)), m.group(4)
        sets.add(s)
        if decl in ("sampler2D", "sampler2DShadow"):
            t = SAMPLER
        elif decl == "image2D":
            t = STORAGE
        else:
            t = UBO
        out[b] = t
    return out, sets


PIPELINES = {
    "gbuffer": (["gbuffer.vert", "gbuffer.frag"],
                {0: UBO, 1: UBO, 2: SAMPLER}),
    "shadow": (["shadow.vert", "shadow.frag"],
               {0: UBO, 1: SAMPLER}),
    "lighting": (["lighting.comp"],
                 {0: SAMPLER, 1: SAMPLER, 2: SAMPLER, 3: SAMPLER,
                  4: SAMPLER, 5: SAMPLER, 6: UBO, 7: STORAGE}),
    "taa": (["taa.comp"],
            {0: SAMPLER, 1: SAMPLER, 2: SAMPLER, 3: SAMPLER,
             4: STORAGE, 5: STORAGE}),
    "blur": (["blur.comp"], {0: SAMPLER, 1: SAMPLER, 2: STORAGE}),
    "upscale": (["upscale.comp"], {0: SAMPLER, 1: STORAGE}),
    "present": (["present.frag"], {0: SAMPLER}),
}

for pipe, (files, want) in PIPELINES.items():
    merged = {}
    all_sets = set()
    for f in files:
        got, sets = shader_bindings(f)
        all_sets |= sets
        for b, t in got.items():
            merged[b] = "CONFLICT" if (b in merged and merged[b] != t) else t
    check(pipe + ": shader bindings match the contract", merged == want,
          "want {} got {}".format(want, merged))
    check(pipe + ": every binding is in set 0", all_sets == {0},
          "sets " + str(sorted(all_sets)))

# ------------------------------------------------------- C++ layout sizes --
print("\nC++ descriptor set layouts")

counts = [int(m.group(1)) for m in re.finditer(r"lci\.bindingCount\s*=\s*(\d+)", src)]
want_counts = [len(PIPELINES[p][1]) for p in
               ("gbuffer", "lighting", "present", "taa", "blur", "upscale", "shadow")]
check("bindingCount sequence matches the seven layouts", counts == want_counts,
      "want {} got {}".format(want_counts, counts))

# Five textual sites cover seven layouts: the makeCompute lambda is written
# once and instantiated three times (taa, blur, upscale).
n_one = len(re.findall(r"setLayoutCount\s*=\s*1", src))
check("every pipeline layout binds exactly one set",
      n_one == 5 and "setLayoutCount = 2" not in src, "{} occurrences".format(n_one))

# --------------------------------------------------------- descriptor pool --
print("\ndescriptor pool")

# How many sets of each layout are allocated. Must match the layouts[] array.
ALLOCATED = {"gbuffer": 1, "lighting": 1, "present": 2, "taa": 2,
             "blur": 1, "upscale": 1, "shadow": 1}
total_sets = sum(ALLOCATED.values())

need = {SAMPLER: 0, UBO: 0, STORAGE: 0}
for pipe, n in ALLOCATED.items():
    for t in PIPELINES[pipe][1].values():
        need[t] += n

pool = {}
for m in re.finditer(r"ps\[(\d+)\]\.type\s*=\s*VK_DESCRIPTOR_TYPE_(\w+);\s*"
                     r"ps\[\d+\]\.descriptorCount\s*=\s*(\d+)", src):
    pool[m.group(2)] = int(m.group(3))

check("pool declares all three descriptor types used",
      set(pool) == {SAMPLER, UBO, STORAGE}, str(sorted(pool)))
for t in (SAMPLER, UBO, STORAGE):
    check("pool has enough {}".format(t), pool.get(t, 0) >= need[t],
          "need {} have {}".format(need[t], pool.get(t, 0)))

m = re.search(r"dpci\.maxSets\s*=\s*(\d+)", src)
check("maxSets covers every allocated set", bool(m) and int(m.group(1)) >= total_sets,
      "need {} have {}".format(total_sets, m.group(1) if m else "not found"))

m = re.search(r"VkDescriptorSetLayout layouts\[(\d+)\]\s*=\s*\{(.*?)\};", src, re.S)
if m:
    names = [x.strip() for x in m.group(2).split(",") if x.strip()]
    check("layouts[] declares exactly the allocated sets",
          int(m.group(1)) == total_sets and len(names) == total_sets,
          "{} entries, want {}".format(len(names), total_sets))
    check("layouts[] order matches the set handles",
          names == ["gbufLayout", "lightLayout", "presentLayout",
                    "taaLayout", "taaLayout", "blurLayout", "upscaleLayout",
                    "shadowLayout", "presentLayout"], str(names))
else:
    check("layouts[] array found", False)

# Every allocated set must be handed to a member. An orphan set is harmless
# but it silently eats pool capacity, so pin the count too.
m = re.search(r"VkDescriptorSet sets\[(\d+)\]", src)
check("sets[] has room for every allocated set",
      bool(m) and int(m.group(1)) == total_sets,
      m.group(1) if m else "not found")
handles = re.findall(r"([\w\[\]]+)\s*=\s*sets\[(\d+)\]", src)
check("every allocated set is assigned to a handle",
      len(handles) == total_sets, "{} handles for {} sets".format(len(handles), total_sets))

# An allocated set that never receives a vkUpdateDescriptorSets write reads
# whatever memory the driver handed back: on Adreno that is usually zeros, so
# the symptom is a black texture, not a crash.
written = set(re.findall(r"dstSet\s*=\s*(\w+)", src))
expected_handles = {"gbufSet", "lightSet", "presentSet", "taaSet", "blurSet",
                    "upscaleSet", "shadowSet", "presentSetRaw"}
check("every set handle receives descriptor writes", written == expected_handles,
      "unwritten {} / unknown {}".format(
          sorted(expected_handles - written), sorted(written - expected_handles)))

# ------------------------------------------------------------ image usage --
print("\nimage usage flags")

# The G-buffer and post-chain images are created inside loops, so the check is
# on the shared call, which covers every image in the loop.
IMAGE_SITES = [
    ("g-buffer RTs", r"for \(int i = 0; i < 5; \+\+i\) \{.*?createImage2D\([^;]*?&gimg\[i\]",
     ["VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT", "VK_IMAGE_USAGE_SAMPLED_BIT"]),
    ("g-buffer depth", r"createImage2D\([^;]*?fmt\.depth[^;]*?&dimg",
     ["VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT", "VK_IMAGE_USAGE_SAMPLED_BIT"]),
    ("HDR target", r"createImage2D\([^;]*?VK_FORMAT_R16G16B16A16_SFLOAT[^;]*?&hdr,",
     ["VK_IMAGE_USAGE_STORAGE_BIT", "VK_IMAGE_USAGE_SAMPLED_BIT"]),
    ("post chain", r"for \(int i = 0; i < 4; \+\+i\) \{.*?createImage2D\([^;]*?imgs\[i\]",
     ["VK_IMAGE_USAGE_STORAGE_BIT", "VK_IMAGE_USAGE_SAMPLED_BIT",
      "VK_IMAGE_USAGE_TRANSFER_DST_BIT"]),
    ("shadow atlas", r"createImage2D\([^;]*?VK_FORMAT_D32_SFLOAT[^;]*?&shadowImg",
     ["VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT", "VK_IMAGE_USAGE_SAMPLED_BIT"]),
    ("upscale target", r"createImage2D\([^;]*?&upImg",
     ["VK_IMAGE_USAGE_STORAGE_BIT", "VK_IMAGE_USAGE_SAMPLED_BIT"]),
    ("white fallback", r"createImage2D\([^;]*?&whiteImg",
     ["VK_IMAGE_USAGE_SAMPLED_BIT"]),
]

for name, pat, flags in IMAGE_SITES:
    m = re.search(pat, src, re.S)
    body = m.group(0) if m else ""
    missing = [f for f in flags if f not in body]
    check(name + " has the usage flags its bindings need",
          m is not None and not missing,
          ("missing " + ", ".join(missing)) if missing else
          ("found" if m else "call site not found"))

# A storage image must be writeonly: reading and writing the same image in one
# dispatch needs a per-invocation guarantee we do not have.
for f in ("lighting.comp", "taa.comp", "blur.comp", "upscale.comp"):
    text = read(SHADERS / f)
    imgs = re.findall(r"uniform\s+(?:writeonly\s+)?image2D\s+\w+", text)
    wonly = re.findall(r"uniform\s+writeonly\s+image2D", text)
    check(f + ": every storage image is writeonly", len(imgs) == len(wonly),
          "{} image2D, {} writeonly".format(len(imgs), len(wonly)))

# Sampled depth is a DEPTH aspect view, never COLOR.
check("depth views use VK_IMAGE_ASPECT_DEPTH_BIT",
      "createView2D(dev, dimg, fmt.depth, VK_IMAGE_ASPECT_DEPTH_BIT)" in src and
      "createView2D(dev, shadowImg, VK_FORMAT_D32_SFLOAT,\n                              VK_IMAGE_ASPECT_DEPTH_BIT)" in src,
      "dview and shadowView")

# ------------------------------------------------- storage image formats --
print("\nstorage image formats")

# The format qualifier on a storage image must be compatible with the view.
STORAGE_TARGET = {
    "outHDR": ("hdr", "VK_FORMAT_R16G16B16A16_SFLOAT"),
    "outResolved": ("resolved", "VK_FORMAT_R16G16B16A16_SFLOAT"),
    "outHistory": ("hist", "VK_FORMAT_R16G16B16A16_SFLOAT"),
    "outBlur": ("blurImg", "VK_FORMAT_R16G16B16A16_SFLOAT"),
    "outDst": ("upImg", "VK_FORMAT_R16G16B16A16_SFLOAT"),
}

# resolved / hist / blurImg are created through the imgs[] pointer array.
IMGS_ALIAS = {"resolved": "imgs", "hist": "imgs", "blurImg": "imgs"}


def create_args():
    """Argument text of every createImage2D(...) call."""
    out = []
    for m in re.finditer(r"createImage2D\(", src):
        i = m.end()
        depth = 1
        while i < len(src) and depth:
            if src[i] == "(":
                depth += 1
            elif src[i] == ")":
                depth -= 1
            i += 1
        out.append(src[m.end():i - 1])
    return out


calls = create_args()
check("createImage2D call sites found", len(calls) >= 7, "{} calls".format(len(calls)))


def flags_for(var):
    var = IMGS_ALIAS.get(var, var)
    return "".join(a for a in calls if re.search(r"\b" + re.escape(var) + r"\b", a))


STORE_RE = re.compile(
    r"layout\s*\(\s*set\s*=\s*0\s*,\s*binding\s*=\s*\d+\s*,\s*(\w+)\s*\)\s*"
    r"uniform\s+writeonly\s+image2D\s+(\w+)")

for f in ("lighting.comp", "taa.comp", "blur.comp", "upscale.comp"):
    text = read(SHADERS / f)
    for m in STORE_RE.finditer(text):
        qual, var = m.group(1), m.group(2)
        check(f + ": " + var + " is rgba16f", qual == "rgba16f", qual)
        if var in STORAGE_TARGET:
            img, fmt = STORAGE_TARGET[var]
            check(f + ": " + var + " view is " + fmt, fmt in flags_for(img))

# ---------------------------------------------------------- vertex input --
print("\nvertex input")

m = re.search(r"struct Vertex\s*\{(.*?)\};", hdr, re.S)
body = re.sub(r"//.*", "", m.group(1) if m else "")
fields = []
for decl in re.finditer(r"float\s+([^;]+);", body):
    for part in decl.group(1).split(","):
        d = re.match(r"\s*(\w+)\s*$", part)
        if d:
            fields.append(d.group(1))
offs = {n: 4 * i for i, n in enumerate(fields)}
check("Vertex is 12 floats / 48 bytes",
      len(fields) == 12 and offs.get("v") == 44, "{} fields".format(len(fields)))

# `(?<![A-Za-z])` keeps svia[] from being read as via[].
ATTR_RE = re.compile(
    r"(?<![A-Za-z])via\[(\d+)\]\s*=\s*\{\s*(\d+),\s*(\d+),\s*VK_FORMAT_(\w+),\s*"
    r"offsetof\(Vertex,\s*(\w+)\)\s*\}")
attrs = {}
for m in ATTR_RE.finditer(src):
    # groups: 1 = array index, 2 = location, 3 = binding, 4 = format, 5 = field
    attrs[int(m.group(1))] = (int(m.group(3)), m.group(4), m.group(5))

FMT_SIZE = {"R32G32B32_SFLOAT": 12, "R32G32B32A32_SFLOAT": 16, "R32G32_SFLOAT": 8}
check("gbuffer has vertex attributes 0..3", sorted(attrs) == [0, 1, 2, 3], str(sorted(attrs)))

want_off = {0: 0, 1: 12, 2: 24, 3: 40}
for loc in range(4):
    binding, fmt, field = attrs.get(loc, (99, "?", "?"))
    ok = (binding == 0 and fmt in FMT_SIZE and offs.get(field) == want_off[loc] and
          offs[field] + FMT_SIZE[fmt] <= 48)
    check("attribute {} is {} @ {} on binding 0".format(loc, field, want_off[loc]), ok,
          "got {} @ {} fmt {} binding {}".format(field, offs.get(field), fmt, binding))

gv = read(SHADERS / "gbuffer.vert")
SHADER_IN = {0: ("vec3", "inPos"), 1: ("vec3", "inNormal"),
             2: ("vec4", "inTangent"), 3: ("vec2", "inUV")}
for loc, (typ, name) in SHADER_IN.items():
    check("gbuffer.vert location {} is {} {}".format(loc, typ, name),
          re.search(r"layout\(location = {}\) in {}\s+{};".format(loc, typ, name), gv) is not None)
    want_bytes = {"vec3": 12, "vec4": 16, "vec2": 8}[typ]
    check("location {} format size matches the shader type".format(loc),
          FMT_SIZE.get(attrs.get(loc, (0, "", ""))[1]) == want_bytes,
          "{} vs {}".format(FMT_SIZE.get(attrs.get(loc, (0, "", ""))[1]), want_bytes))

sh = read(SHADERS / "shadow.vert")
check("shadow.vert location 0 is vec3 inPos",
      re.search(r"layout\(location = 0\) in vec3 inPos;", sh) is not None)
check("shadow.vert location 1 is vec2 inUV",
      re.search(r"layout\(location = 1\) in vec2 inUV;", sh) is not None)

check("vertex stride is sizeof(Vertex)",
      "vib.stride = sizeof(Vertex)" in src and "svib.stride = sizeof(Vertex)" in src)

# ------------------------------------------------------- push constant ranges --
print("\npush constant ranges")

PUSH_SIZES = {"gbuffer": 72, "shadow": 68, "taa": 32, "blur": 16,
              "upscale": 32, "present": 16}

m = re.search(r"pcr\.size\s*=\s*sizeof\((\w+)\)", src)
check("gbuffer push range is sizeof(PushModel)",
      bool(m) and m.group(1) == "PushModel", m.group(1) if m else "not found")
check("gbuffer push range covers both stages",
      "pcr.stageFlags = VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT" in src)

m = re.search(r"pcrPresent\.size\s*=\s*(\d+)", src)
check("present push range is 16 B",
      bool(m) and int(m.group(1)) == PUSH_SIZES["present"], m.group(1) if m else "not found")
check("present push range is fragment-only",
      "pcrPresent.stageFlags = VK_SHADER_STAGE_FRAGMENT_BIT" in src)

m = re.search(r"spr\.size\s*=\s*(\d+)", src)
check("shadow push range is 68 B",
      bool(m) and int(m.group(1)) == PUSH_SIZES["shadow"], m.group(1) if m else "not found")

for name, pipe in (("taa", "kTaaCompSpv"), ("blur", "kBlurCompSpv"),
                   ("upscale", "kUpscaleCompSpv")):
    m = re.search(re.escape(pipe) + r"Size,\s*\w+,\s*(\d+)", src)
    check(name + " compute push range is {} B".format(PUSH_SIZES[name]),
          bool(m) and int(m.group(1)) == PUSH_SIZES[name], m.group(1) if m else "not found")

check("makeCompute declares the compute stage",
      "r.stageFlags = VK_SHADER_STAGE_COMPUTE_BIT" in src)
check("lighting has no push constants",
      "plci.pushConstantRangeCount = 0; plci.pPushConstantRanges = nullptr;" in src)

print("")
print("{}/{} checks passed".format(CHECKS - FAIL, CHECKS))
sys.exit(1 if FAIL else 0)
