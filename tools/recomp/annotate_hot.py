#!/usr/bin/env python3
"""
annotate_hot.py - name the hottest functions with capstone.

For each hot function:
  - disassembles it and every direct callee (depth 1)
  - resolves IAT calls, import stubs, direct calls
  - collects referenced strings (direct and one pointer level)
  - recovers MSVC RTTI class names from vtable references
  - scores subsystem hints (render/audio/video/memory/jobs/...)

Read-only. The binary is never executed.
"""
import json
import re
import struct
from collections import Counter, defaultdict

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_OP_IMM, X86_REG_RIP

EXE = r"game.exe"
HOT = r"build\recomp\hot_rank.json"
OUT = r"build\recomp\hot_named3.json"

d = open(EXE, "rb").read()
e = struct.unpack_from("<I", d, 0x3C)[0]
coff = e + 4
opt = coff + 20
nsec = struct.unpack_from("<H", d, coff + 2)[0]
optsz = struct.unpack_from("<H", d, coff + 16)[0]
sec = opt + optsz
image_base = struct.unpack_from("<Q", d, opt + 24)[0]
ndirs = struct.unpack_from("<I", d, opt + 108)[0]
dirs = [struct.unpack_from("<II", d, opt + 112 + i * 8) for i in range(ndirs)]

sections = []
for i in range(nsec):
    o = sec + i * 40
    name = d[o:o + 8].rstrip(b"\0").decode("latin-1")
    vs, va, rs, rp = struct.unpack_from("<IIII", d, o + 8)
    sections.append((name, va, vs, rp, rs))


def rva2off(rva):
    for name, va, vs, rp, rs in sections:
        if va <= rva < va + max(vs, rs):
            off = rp + rva - va
            if 0 <= off < len(d):
                return off
    return None


def cstr(rva, maxlen=160):
    o = rva2off(rva)
    if o is None:
        return None
    z = d.find(b"\0", o, min(o + maxlen, len(d)))
    if z < 0:
        return None
    b = d[o:z]
    if len(b) < 4:
        return None
    if all(32 <= c < 127 or c in (9, 10) for c in b):
        return b.decode("latin-1")
    return None


# ---- imports ---------------------------------------------------------------
iat = {}
imp_rva, _imp_size = dirs[1]
o = rva2off(imp_rva)
k = 0
while o is not None:
    oft, ts, fc, name_rva, ft = struct.unpack_from("<IIIII", d, o + k * 20)
    if not (oft or name_rva or ft):
        break
    no = rva2off(name_rva)
    dll = d[no:d.index(b"\0", no)].decode("latin-1") if no is not None else "?"
    thunk = oft or ft
    to = rva2off(thunk)
    j = 0
    while to is not None:
        ent = struct.unpack_from("<Q", d, to + j * 8)[0]
        if ent == 0:
            break
        if not (ent >> 63):
            eo = rva2off((ent & 0x7fffffff) + 2)
            if eo is not None:
                nm = d[eo:d.index(b"\0", eo)].decode("latin-1", "replace")
                iat[ft + j * 8] = dll + "!" + nm
        j += 1
    k += 1

# ---- functions -------------------------------------------------------------
pdata_rva, pdata_size = dirs[3]
po = rva2off(pdata_rva)
funcs = []
for i in range(pdata_size // 12):
    b, en, u = struct.unpack_from("<III", d, po + i * 12)
    if b:
        funcs.append((b, en, u))
funcs.sort()
starts = [f[0] for f in funcs]


def func_index(rva):
    lo, hi = 0, len(starts) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if starts[mid] <= rva:
            lo = mid + 1
        else:
            hi = mid - 1
    if hi >= 0 and funcs[hi][0] <= rva < funcs[hi][1]:
        return hi
    return -1


def import_stub(tgt):
    o = rva2off(tgt)
    if o is None or o + 6 > len(d):
        return None
    if d[o] != 0xFF or d[o + 1] != 0x25:
        return None
    disp = struct.unpack_from("<i", d, o + 2)[0]
    return iat.get(tgt + 6 + disp)


def rtti_at_vtable(t):
    p = rva2off(t - 8)
    if p is None:
        return None
    loc_va = struct.unpack_from("<Q", d, p)[0]
    if not (image_base <= loc_va < image_base + len(d)):
        return None
    lo = rva2off(loc_va - image_base)
    if lo is None:
        return None
    try:
        sig, off, cd, td_rva = struct.unpack_from("<IIII", d, lo)
    except struct.error:
        return None
    if sig != 1 or not (0 < td_rva < len(d)):
        return None
    nm = cstr(td_rva + 16, 200)
    if nm and nm.startswith(".?A"):
        return nm[4:].split("@@")[0]
    return None


md = Cs(CS_ARCH_X86, CS_MODE_64)
md.detail = True

MODULE_HINTS = [
    ("D3D12", "render"), ("d3d12", "render"), ("XboxBvhBuilder", "raytracing"),
    ("xg_xs", "render"), ("ffx", "fsr"), ("Bink", "video"), ("xmem", "memory"),
    ("chad", "audio"), ("xapu", "audio"), ("AcpHal", "audio"), ("Apu", "audio"),
    ("DStorage", "streaming"), ("XCRDAPI", "streaming"), ("GameInput", "input"),
    ("XInput", "input"), ("MF", "media"), ("WinHttp", "network"),
    ("HCHttp", "network"), ("BCrypt", "crypto"),
]

STR_HINTS = {
    "render": ["shader", "texture", "draw", "pipeline", "render", "gpu", "mesh", "material", "light", "shadow", "swapchain", "d3d", "fsr", "upscal"],
    "audio": ["audio", "sound", "opus", "mixer", "bank", "reverb", "radio", "music", "dsp", "awc"],
    "video": ["bink", "video", "movie", "cutscene"],
    "streaming": ["rpf", "stream", "archive", "asset", "package", "decompress", "load", "file", "disk"],
    "animation": ["anim", "skeleton", "bone", "blend", "clip", "mocap", "facial", "ik"],
    "physics": ["physics", "collision", "rigid", "solver", "contact", "constraint", "navmesh"],
    "vehicles": ["vehicle", "wheel", "suspension", "handling", "engine", "car"],
    "peds": ["ped", "agent", "crowd", "traffic", "spawn", "population", "combat"],
    "script": ["script", "bytecode", "opcode", "mission", "vm", "native"],
    "jobs": ["job", "task", "worker", "thread", "fiber", "scheduler", "dispatch"],
    "memory": ["alloc", "heap", "arena", "page", "budget", "memory", "pool"],
    "ui": ["hud", "menu", "widget", "font", "scaleform", "gui", "layout"],
    "network": ["net", "socket", "session", "rpc", "cloud", "matchmak"],
}


def analyse(start, size, depth=0):
    """Return imports, strings, classes, callees for one function."""
    o = rva2off(start)
    if o is None or size <= 0:
        return Counter(), [], [], set()
    code = d[o:o + size]
    imports = Counter()
    strings = []
    classes = []
    callees = set()
    for ins in md.disasm(code, start):
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                tgt = ins.address + ins.size + op.mem.disp
                if ins.mnemonic.startswith("call") or ins.mnemonic == "jmp":
                    nm = iat.get(tgt)
                    if nm:
                        imports[nm] += 1
                    else:
                        nm = import_stub(tgt)
                        if nm:
                            imports[nm] += 1
                elif ins.mnemonic.startswith("lea"):
                    s = cstr(tgt)
                    if s and len(strings) < 10:
                        strings.append(s[:110])
                    elif s is None:
                        for k2 in range(3):
                            p = rva2off(tgt + 8 * k2)
                            if p is None:
                                break
                            v = struct.unpack_from("<Q", d, p)[0]
                            if image_base <= v < image_base + len(d):
                                s2 = cstr(v - image_base)
                                if s2:
                                    if len(strings) < 10:
                                        strings.append("->" + s2[:100])
                                    break
                        cls = rtti_at_vtable(tgt)
                        if cls and cls not in classes and len(classes) < 4:
                            classes.append(cls)
            elif op.type == X86_OP_IMM:
                if ins.mnemonic.startswith("call"):
                    t = op.imm
                    if 0 <= t < len(d):
                        callees.add(t)
                elif ins.mnemonic == "jmp" and depth > 0:
                    pass
    return imports, strings, classes, callees


def hints_for(imports, strings, classes):
    score = Counter()
    for nm, cnt in imports.items():
        for key, bucket in MODULE_HINTS:
            if key in nm:
                score[bucket] += 2 * cnt
    for s in strings:
        low = s.lower()
        for bucket, keys in STR_HINTS.items():
            if any(k in low for k in keys):
                score[bucket] += 1
    for c in classes:
        low = c.lower()
        for bucket, keys in STR_HINTS.items():
            if any(k in low for k in keys):
                score[bucket] += 2
    return score


hot = json.load(open(HOT, encoding="utf-8"))
top = hot[:250]

out = []
cache = {}
for r in top:
    start, size = r["rva"], r["size"]
    if start not in cache:
        cache[start] = analyse(start, size)
    imports, strings, classes, callees = cache[start]
    sub_imports = Counter()
    sub_strings = []
    sub_classes = []
    for c in list(callees)[:80]:
        fi = func_index(c)
        if fi < 0:
            nm = import_stub(c)
            if nm:
                sub_imports[nm] += 1
            continue
        cb, ce, _ = funcs[fi]
        if c != cb or ce - cb > 60000:
            continue
        if c not in cache:
            cache[c] = analyse(c, ce - cb, depth=1)
        ci, cs, cc, _ = cache[c]
        sub_imports.update(ci)
        for s in cs:
            if len(sub_strings) < 12 and s not in sub_strings:
                sub_strings.append(s)
        for x in cc:
            if x not in sub_classes and len(sub_classes) < 6:
                sub_classes.append(x)

    all_imports = imports + sub_imports
    score = hints_for(all_imports, strings + sub_strings, classes + sub_classes)
    row = dict(r)
    row["imports"] = all_imports.most_common(12)
    row["own_imports"] = imports.most_common(8)
    row["strings"] = strings[:8]
    row["sub_strings"] = sub_strings[:10]
    row["classes"] = (classes + sub_classes)[:5]
    row["hints"] = score.most_common(4)
    row["callees"] = len(callees)
    out.append(row)

json.dump(out, open(OUT, "w", encoding="utf-8"), indent=2)

print("annotated %d functions, cache %d" % (len(out), len(cache)))
print("%-12s %6s %6s %5s %4s  %-28s %s" % ("rva", "size", "insn", "vec", "lock", "hints", "evidence"))
for row in out[:100]:
    ev = []
    if row["imports"]:
        ev.append("IMP:" + ",".join(n.split("!")[-1] for n, _ in row["imports"][:3]))
    if row["classes"]:
        ev.append("CLS:" + ",".join(row["classes"][:2]))
    ss = row["strings"] + row["sub_strings"]
    if ss:
        ev.append("STR:" + " | ".join(ss[:3]))
    hint = ",".join("%s:%d" % (k, v) for k, v in row["hints"]) or "?"
    print("0x%08x %6d %6d %5d %4d  %-28s %s" % (
        row["rva"], row["size"], row["insn"], row["vec"], row["atomic"],
        hint, "  ".join(ev)[:150]))
print("wrote", OUT)
