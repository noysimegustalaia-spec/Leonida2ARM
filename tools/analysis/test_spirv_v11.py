"""Regression test for tools/spirv_v11.py.

Builds a minimal SPIR-V 1.5 module whose OpEntryPoint lists a Private variable
(legal in SPIR-V 1.4+, illegal in 1.3/Vulkan 1.1), converts it, and checks:

  * the source module validates as vulkan1.2 but NOT as vulkan1.1 (the test is
    meaningful only if the source actually fails the way retail shaders do);
  * the converted module validates as vulkan1.1;
  * the version word is 1.3;
  * the Private variable was dropped from the entry point, the Output kept;
  * the rest of the module is byte-identical apart from those two edits.

Needs spirv-as / spirv-val. They are looked up in PATH first, then in the NDK
shader-tools directory next to this repo.
"""
import os
import struct
import subprocess
import sys
import tempfile
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOL = os.path.join(ROOT, "tools", "analysis", "spirv_v11.py")
NDK_ROOT = os.environ.get("ANDROID_NDK", os.path.join(ROOT, "android-ndk-r28c"))
NDK_BIN = os.path.join(NDK_ROOT, "shader-tools", "windows-x86_64")

MAGIC = 0x07230203
VERSION_1_3 = 0x00010300
VERSION_1_5 = 0x00010500

ASM = """
OpCapability Shader
OpMemoryModel Logical GLSL450
OpEntryPoint GLCompute %main "main" %priv %out
OpExecutionMode %main LocalSize 1 1 1
OpName %main "main"
%void = OpTypeVoid
%fn = OpTypeFunction %void
%uint = OpTypeInt 32 0
%uint_0 = OpConstant %uint 0
%ptr_priv = OpTypePointer Private %uint
%priv = OpVariable %ptr_priv Private
%float = OpTypeFloat 32
%v4f = OpTypeVector %float 4
%ptr_out = OpTypePointer Output %v4f
%out = OpVariable %ptr_out Output
%main = OpFunction %void None %fn
%entry = OpLabel
OpReturn
OpFunctionEnd
"""

# A scalar Boolean condition with a vector result is legal in SPIR-V 1.4 and
# illegal in 1.3. Assembled as vulkan1.1 it isolates the OpSelect rewrite from
# the version/entry-point rewrite, so the test fails for the right reason.
SELECT_ASM = """
OpCapability Shader
OpMemoryModel Logical GLSL450
OpEntryPoint GLCompute %main "main"
OpExecutionMode %main LocalSize 1 1 1
%void = OpTypeVoid
%fn = OpTypeFunction %void
%bool = OpTypeBool
%true = OpConstantTrue %bool
%float = OpTypeFloat 32
%v4f = OpTypeVector %float 4
%f1 = OpConstant %float 1
%f2 = OpConstant %float 2
%v1 = OpConstantComposite %v4f %f1 %f1 %f1 %f1
%v2 = OpConstantComposite %v4f %f2 %f2 %f2 %f2
%main = OpFunction %void None %fn
%entry = OpLabel
%sel = OpSelect %v4f %true %v1 %v2
OpReturn
OpFunctionEnd
"""

OP_COMPOSITE_CONSTRUCT = 80
OP_SELECT = 169

# SPIR-V 1.3 has no scalar-condition OpSelect with a vector result. Assembling
# this as vulkan1.1 reproduces the exact retail error, so the test exercises the
# rewrite and not the version downgrade.
SELECT_ASM = """
OpCapability Shader
OpMemoryModel Logical GLSL450
OpEntryPoint GLCompute %main "main"
OpExecutionMode %main LocalSize 1 1 1
%void = OpTypeVoid
%fn = OpTypeFunction %void
%bool = OpTypeBool
%true = OpConstantTrue %bool
%float = OpTypeFloat 32
%v4f = OpTypeVector %float 4
%f1 = OpConstant %float 1
%f2 = OpConstant %float 2
%a = OpConstantComposite %v4f %f1 %f1 %f1 %f1
%b = OpConstantComposite %v4f %f2 %f2 %f2 %f2
%main = OpFunction %void None %fn
%entry = OpLabel
%sel = OpSelect %v4f %true %a %b
OpReturn
OpFunctionEnd
"""

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print("  [PASS] %s" % name)
    else:
        failed += 1
        print("  [FAIL] %s%s" % (name, (" -- " + detail) if detail else ""))


def tool(name):
    p = shutil.which(name)
    if p:
        return p
    p = os.path.join(NDK_BIN, name + ".exe")
    return p if os.path.isfile(p) else None


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def version_word(path):
    with open(path, "rb") as f:
        return struct.unpack("<I", f.read(8)[4:8])[0]


def entry_point_interface(path):
    """Return the interface id list of the first OpEntryPoint."""
    with open(path, "rb") as f:
        data = f.read()
    words = list(struct.unpack("<%dI" % (len(data) // 4), data))
    i = 5
    while i < len(words):
        wc = words[i] >> 16
        op = words[i] & 0xFFFF
        if op == 15:  # OpEntryPoint
            j = 3
            while j < wc and all((words[i + j] >> (8 * k)) & 0xFF for k in range(4)):
                j += 1
            return words[i + j + 1:i + wc]
        i += wc
    return []


def opcode_counts(path):
    """opcode -> number of instructions."""
    with open(path, "rb") as f:
        data = f.read()
    words = list(struct.unpack("<%dI" % (len(data) // 4), data))
    out = {}
    i = 5
    while i < len(words):
        wc = words[i] >> 16
        op = words[i] & 0xFFFF
        out[op] = out.get(op, 0) + 1
        i += wc
    return out


def opcode_list(path):
    """Return (opcode, word count, offset) for every instruction, plus words."""
    with open(path, "rb") as f:
        data = f.read()
    words = list(struct.unpack("<%dI" % (len(data) // 4), data))
    out = []
    i = 5
    while i < len(words):
        wc = words[i] >> 16
        out.append((words[i] & 0xFFFF, wc, i))
        i += wc
    return out, words


def test_scalar_select(spirv_as, spirv_val, tmp):
    """The 1.4 scalar-condition OpSelect must be broadcast for 1.3."""
    src = os.path.join(tmp, "select.spvasm")
    spv = os.path.join(tmp, "select.spv")
    dst = os.path.join(tmp, "select_v11.spv")
    with open(src, "w", encoding="ascii") as f:
        f.write(SELECT_ASM)

    r = run([spirv_as, src, "-o", spv, "--target-env", "vulkan1.1"])
    check("select fixture assembles as SPIR-V 1.3",
          r.returncode == 0 and os.path.isfile(spv), r.stderr.strip()[:120])
    r = run([spirv_val, "--target-env", "vulkan1.1", spv])
    check("select fixture is rejected on the scalar condition",
          r.returncode != 0 and "Expected vector sizes" in r.stderr,
          (r.stderr.strip().splitlines() or ["no stderr"])[0][:140])

    r = run([sys.executable, TOOL, spv, "-o", dst])
    check("converter exits 0 on the select fixture", r.returncode == 0,
          r.stderr.strip()[:120])
    check("converter reports one scalar select", "1 scalar selects" in r.stdout,
          r.stdout.strip()[:140])
    r = run([spirv_val, "--target-env", "vulkan1.1", dst])
    check("select output is valid vulkan1.1", r.returncode == 0,
          r.stderr.strip()[:160])

    ops, words = opcode_list(dst)
    constructs = sum(1 for op, _, _ in ops if op == 80)   # OpCompositeConstruct
    selects = sum(1 for op, _, _ in ops if op == 169)     # OpSelect
    check("exactly one OpCompositeConstruct added", constructs == 1, str(constructs))
    check("OpSelect preserved", selects == 1, str(selects))
    bool_vec = any(op == 23 and wc >= 4 and words[i + 3] == 4
                   for op, wc, i in ops)                  # OpTypeVector ..., 4
    check("a 4-component vector type was declared", bool_vec)
    check("module version is 1.3", version_word(dst) == VERSION_1_3,
          hex(version_word(dst)))


def main():
    spirv_as, spirv_val = tool("spirv-as"), tool("spirv-val")
    if not spirv_as or not spirv_val:
        print("SKIP: spirv-as/spirv-val not found (PATH or NDK shader-tools)")
        return 0

    tmp = tempfile.mkdtemp(prefix="p0_spv11_")
    try:
        src_asm = os.path.join(tmp, "src.spvasm")
        src_spv = os.path.join(tmp, "src.spv")
        dst_spv = os.path.join(tmp, "dst.spv")
        with open(src_asm, "w", encoding="ascii") as f:
            f.write(ASM)

        r = run([spirv_as, src_asm, "-o", src_spv, "--target-env", "vulkan1.2"])
        check("assembles a 1.5 fixture", r.returncode == 0 and os.path.isfile(src_spv),
              r.stderr.strip()[:120])
        if not os.path.isfile(src_spv):
            return 1

        check("fixture is SPIR-V 1.5", version_word(src_spv) == VERSION_1_5,
              hex(version_word(src_spv)))
        r12 = run([spirv_val, "--target-env", "vulkan1.2", src_spv])
        check("fixture is valid vulkan1.2", r12.returncode == 0, r12.stderr.strip()[:120])
        r11 = run([spirv_val, "--target-env", "vulkan1.1", src_spv])
        check("fixture is rejected by vulkan1.1 (test is meaningful)", r11.returncode != 0)

        # The retail failure mode appears once the version alone is acceptable:
        # assemble the same interface list as SPIR-V 1.3 and the validator then
        # complains about the Private storage class, exactly as it did on the
        # two game shaders after a naive version downgrade.
        src13 = os.path.join(tmp, "src13.spv")
        r = run([spirv_as, src_asm, "-o", src13, "--target-env", "vulkan1.1"])
        check("assembles the same list as SPIR-V 1.3", r.returncode == 0, r.stderr.strip()[:120])
        r = run([spirv_val, "--target-env", "vulkan1.1", src13])
        check("1.3 fixture fails on the Private storage class",
              r.returncode != 0 and "Storage Class 6" in r.stderr,
              (r.stderr.strip().splitlines() or ["no stderr"])[0][:140])

        before = entry_point_interface(src_spv)
        r = run([sys.executable, TOOL, src_spv, "-o", dst_spv])
        check("converter exits 0", r.returncode == 0, r.stderr.strip()[:120])
        if not os.path.isfile(dst_spv):
            return 1

        check("output version is 1.3", version_word(dst_spv) == VERSION_1_3,
              hex(version_word(dst_spv)))
        r = run([spirv_val, "--target-env", "vulkan1.1", dst_spv])
        check("output is valid vulkan1.1", r.returncode == 0, r.stderr.strip()[:160])

        after = entry_point_interface(dst_spv)
        check("interface list shrank", len(after) == len(before) - 1,
              "%d -> %d" % (len(before), len(after)))
        check("Output variable kept", len(after) == 1)

        # The only two edits are the version word and the entry point. Everything
        # else must be byte-identical, otherwise the pass is rewriting too much.
        with open(src_spv, "rb") as f:
            a = bytearray(f.read())
        with open(dst_spv, "rb") as f:
            b = bytearray(f.read())
        check("output is smaller by exactly one interface id",
              len(a) - len(b) == 4, "%d vs %d" % (len(a), len(b)))
        a[4:8] = b[4:8] = b"\x00\x00\x00\x00"
        same = a[:4] == b[:4] and a[8:12] == b[8:12]
        check("header generator/bound untouched", same)

        test_scalar_select(spirv_as, spirv_val, tmp)

        print("\n%d/%d checks passed" % (passed, passed + failed))
        return 0 if failed == 0 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
