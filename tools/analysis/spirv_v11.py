"""Rewrite a SPIR-V 1.4/1.5 module so a Vulkan 1.1 (SPIR-V 1.3) driver accepts it.

Why this exists
---------------
Two things changed between SPIR-V 1.3 (the newest Vulkan 1.1 accepts) and the
1.5 that Leonida's RDNA2 translator emits:

  1. SPIR-V 1.4 changed OpEntryPoint: its interface list must contain *every*
     global variable the entry point references, not only Input/Output.
     Vulkan 1.1 still requires Input/Output only:

         error: OpEntryPoint interfaces must be OpVariables with Storage
         Class of Input(1) or Output(3). Found Storage Class 6 ...

  2. SPIR-V 1.4 allowed OpSelect to take a scalar Boolean condition with a
     vector result, selecting the whole vector. In 1.3 the condition must be a
     vector of Boolean with the same number of components as the result:

         error: Expected vector sizes of Result Type and the condition to be
         equal: Select
           %1797 = OpSelect %v4float %1796 %1794 %1795

Both were measured on retail shaders (2026-11-22). The second one is what makes
six of ten sampled shaders fail after a naive version downgrade; it is not a
property of the shader, only of the encoding.

What it does
------------
  1. sets the module version word to 1.3 (0x00010300);
  2. rebuilds every OpEntryPoint interface list keeping only OpVariable ids
     whose storage class is Input (1) or Output (3);
  3. for every OpSelect whose result is a vector and whose condition is a
     scalar Boolean, broadcasts the condition to an OpTypeVector of Boolean
     and uses that instead. This is exactly the SPIR-V 1.4 meaning: select the
     whole vector.

Nothing else is touched. If the module uses an instruction or capability that
SPIR-V 1.3 does not have, spirv-val will still reject it and that is the correct
outcome: this pass removes version/encoding mismatches, it does not pretend to
back-port features. Mesh shaders are the clear example: SPV_EXT_mesh_shader
requires SPIR-V 1.4, and the Adreno 642L does not expose VK_EXT_mesh_shader at
all, so no version rewrite can make them run.

Usage:
    python tools/spirv_v11.py in.spv -o out.spv
    python tools/spirv_v11.py some/dir -o some/dir_v11     (every *.spv)
"""
import argparse
import os
import struct
import sys

MAGIC = 0x07230203
SPV_VERSION_1_3 = 0x00010300

OP_TYPE_BOOL = 20
OP_TYPE_VECTOR = 23
OP_FUNCTION = 54
OP_COMPOSITE_CONSTRUCT = 80
OP_ENTRY_POINT = 15
OP_VARIABLE = 59
OP_SELECT = 169

STORAGE_INPUT = 1
STORAGE_OUTPUT = 3


def words_of(data: bytes):
    if len(data) % 4:
        raise ValueError("file size is not a multiple of 4")
    return list(struct.unpack("<%dI" % (len(data) // 4), data))


def pack(words) -> bytes:
    return struct.pack("<%dI" % len(words), *words)


def iter_instructions(words, start=5):
    """Yield (word offset, word count, opcode)."""
    i = start
    while i < len(words):
        wc = words[i] >> 16
        op = words[i] & 0xFFFF
        if wc == 0:
            raise ValueError("zero word count at word %d" % i)
        yield i, wc, op
        i += wc


def storage_classes(words):
    """result id -> storage class, from every OpVariable."""
    out = {}
    for i, wc, op in iter_instructions(words):
        if op == OP_VARIABLE and wc >= 4:
            out[words[i + 2]] = words[i + 3]
    return out


def type_table(words):
    """id -> ('bool',) or ('vector', component id, count).

    Only the two types the OpSelect rewrite needs. Everything else is ignored,
    so an unknown type simply cannot trigger a rewrite.
    """
    out = {}
    for i, wc, op in iter_instructions(words):
        if op == OP_TYPE_BOOL and wc >= 2:
            out[words[i + 1]] = ("bool",)
        elif op == OP_TYPE_VECTOR and wc >= 4:
            out[words[i + 1]] = ("vector", words[i + 2], words[i + 3])
    return out


def value_types(words, types):
    """id -> declared type id, for every instruction that has a result type.

    An instruction's result type is word 1 and its result id word 2. Requiring
    word 1 to be a known type id filters out the instructions that have no
    result type (OpStore, OpBranch, OpBranchConditional, OpSelectionMerge, ...)
    without needing the full grammar.
    """
    out = {}
    for i, wc, _op in iter_instructions(words):
        if wc >= 3 and words[i + 1] in types:
            out.setdefault(words[i + 2], words[i + 1])
    return out


def plan_select_fix(words, types, values):
    """Find scalar-condition vector selects and the ids the rewrite needs."""
    bool_type = None
    bool_vec = {}
    for tid, t in types.items():
        if t[0] == "bool" and bool_type is None:
            bool_type = tid
        elif t[0] == "vector" and types.get(t[1], ("",))[0] == "bool":
            bool_vec[t[2]] = tid

    bound = words[3]
    new_types = []          # (component count, new type id)
    fixups = {}             # word offset -> (component count, new condition id)
    for i, wc, op in iter_instructions(words):
        if op != OP_SELECT or wc < 6:
            continue
        result = types.get(words[i + 1])
        cond = types.get(values.get(words[i + 3]))
        if not result or result[0] != "vector":
            continue
        if not cond or cond[0] != "bool":
            continue
        n = result[2]
        if n not in bool_vec and all(x[0] != n for x in new_types):
            new_types.append((n, bound))
            bound += 1
        fixups[i] = (n, bound)
        bound += 1
    return bool_type, bool_vec, new_types, fixups, bound


def rewrite_entry_points(words, storage):
    """Return new words with OpEntryPoint interface lists filtered."""
    out = list(words[:5])
    removed = kept = 0
    for i, wc, op in iter_instructions(words):
        ins = words[i:i + wc]
        if op != OP_ENTRY_POINT:
            out.extend(ins)
            continue

        # OpEntryPoint: word0, execution model, entry id, name (nul-terminated,
        # padded to a word), then interface ids.
        j = 3
        while j < wc and all((ins[j] >> (8 * k)) & 0xFF for k in range(4)):
            j += 1
        j += 1  # the word that contains the NUL terminator
        head = ins[:j]
        iface = ins[j:]

        keep = [v for v in iface
                if storage.get(v) in (STORAGE_INPUT, STORAGE_OUTPUT)]
        removed += len(iface) - len(keep)
        kept += len(keep)
        ins = list(head) + keep
        ins[0] = (len(ins) << 16) | OP_ENTRY_POINT
        out.extend(ins)

    out[1] = SPV_VERSION_1_3
    return out, removed, kept


def fix_scalar_selects(words):
    """Broadcast scalar conditions of vector OpSelects, as SPIR-V 1.4 means."""
    types = type_table(words)
    values = value_types(words, types)
    bool_type, bool_vec, new_types, fixups, bound = plan_select_fix(words, types, values)
    if not fixups:
        return words, 0

    # Declare any bool-vector type the module did not already have, at the end
    # of the type section: immediately before the first OpFunction is valid.
    first_fn = len(words)
    for i, _wc, op in iter_instructions(words):
        if op == OP_FUNCTION:
            first_fn = i
            break
    decls = []
    vec_id = dict(bool_vec)
    for n, tid in new_types:
        vec_id[n] = tid
        decls.append([(4 << 16) | OP_TYPE_VECTOR, tid, bool_type, n])

    out = list(words[:5])
    for i, wc, op in iter_instructions(words):
        if i == first_fn:
            for d in decls:
                out.extend(d)
        ins = words[i:i + wc]
        if op == OP_SELECT and i in fixups:
            n, cond_id = fixups[i]
            cc = [(3 + n) << 16 | OP_COMPOSITE_CONSTRUCT, vec_id[n], cond_id]
            cc.extend([words[i + 3]] * n)
            out.extend(cc)
            sel = list(ins)
            sel[3] = cond_id
            out.extend(sel)
        else:
            out.extend(ins)

    out[1] = SPV_VERSION_1_3
    out[3] = bound
    return out, len(fixups)


def convert(path: str) -> tuple:
    with open(path, "rb") as f:
        words = words_of(f.read())
    if not words or words[0] != MAGIC:
        raise ValueError("not a SPIR-V module")
    words, selects = fix_scalar_selects(words)
    storage = storage_classes(words)
    new, removed, kept = rewrite_entry_points(words, storage)
    return pack(new), removed, kept, selects


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("-o", "--out", required=True)
    args = ap.parse_args()

    if os.path.isdir(args.src):
        os.makedirs(args.out, exist_ok=True)
        files = [os.path.join(args.src, f) for f in sorted(os.listdir(args.src))
                 if f.endswith(".spv")]
    else:
        files = [args.src]

    bad = 0
    for p in files:
        try:
            data, removed, kept, selects = convert(p)
        except Exception as e:  # noqa: BLE001
            print("%s: FAILED %s" % (os.path.basename(p), e), file=sys.stderr)
            bad += 1
            continue
        dst = (os.path.join(args.out, os.path.basename(p))
               if os.path.isdir(args.out) else args.out)
        with open(dst, "wb") as f:
            f.write(data)
        extra = (", %d scalar selects broadcast" % selects) if selects else ""
        print("%s -> %s  (%d interface vars dropped, %d kept%s, %d B)"
              % (os.path.basename(p), dst, removed, kept, extra, len(data)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
