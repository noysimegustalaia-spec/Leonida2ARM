#!/usr/bin/env python3
"""
annotate_hot2.py - subsystem attribution for the hottest functions.

Signals:
  1. imports called by the function and its direct callees
  2. strings referenced by the function, its callees and its link neighbours
  3. MSVC RTTI class names recovered from vtable references
  4. link neighbours in .pdata order (same .obj usually)

Read-only. The binary is never executed.
"""
import json
import struct
from collections import Counter

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_OP_IMM, X86_REG_RIP

EXE = r"game.exe"
HOT = r"build\recomp\hot_rank.json"
OUT = r"build\recomp\hot_named_final.json"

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


def cstr(rva, maxlen=200):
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
imp_rva, _ = dirs[1]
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
idx_of = {b: i for i, (b, _e, _u) in enumerate(funcs)}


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


# ---- global vtable -> class map -------------------------------------------
def build_vtables():
    out = {}
    # 1. type descriptors: ".?AVName@@" preceded by 16 bytes
    pat = b".?AV"
    pos = 0
    names = []
    while True:
        p = d.find(pat, pos)
        if p < 0:
            break
        pos = p + 1
        z = d.find(b"\0", p, p + 220)
        if z < 0:
            continue
        try:
            s = d[p:z].decode("ascii")
        except UnicodeDecodeError:
            continue
        names.append((p, s))
    name_rva = {}
    for p, s in names:
        off = None
        for nm, va, vs, rp, rs in sections:
            if rp <= p < rp + rs:
                off = p - rp + va
                break
        if off is not None:
            name_rva[off] = s[4:].split("@@")[0]
    # 2. locators: signature 1, type descriptor RVA at +12
    for td_rva, cls in name_rva.items():
        needle = struct.pack("<I", td_rva)
        p = 0
        while True:
            p = d.find(needle, p)
            if p < 0:
                break
            base = p - 12
            p += 1
            if base < 0:
                continue
            try:
                sig, off, cd = struct.unpack_from("<III", d, base)
            except struct.error:
                continue
            if sig != 1:
                continue
            # locator RVA
            loc_rva = None
            for nm, va, vs, rp, rs in sections:
                if rp <= base < rp + rs:
                    loc_rva = base - rp + va
                    break
            if loc_rva is None:
                continue
            loc_va = image_base + loc_rva
            # 3. vtables: pointer to locator at vtable-8
            nb = struct.pack("<Q", loc_va)
            q = 0
            while True:
                q = d.find(nb, q)
                if q < 0:
                    break
                q += 1
                vt_rva = None
                for nm, va, vs, rp, rs in sections:
                    if rp <= q < rp + rs:
                        vt_rva = q - rp + va
                        break
                if vt_rva is not None:
                    out[vt_rva + 8] = cls
    return out


vtables = build_vtables()

# ---- disassembly -----------------------------------------------------------
md = Cs(CS_ARCH_X86, CS_MODE_64)
md.detail = True

KEYWORDS = {
    "render": ["shader", "texture", "draw", "pipeline", "render", "gpu", "mesh", "material", "light", "shadow", "swapchain", "d3d", "fsr", "upscal", "deferred", "gbuffer", "cascade", "postfx", "tonemap"],
    "audio": ["audio", "sound", "opus", "mixer", "bank", "reverb", "radio", "music", "dsp", "awc", "pcm", "channel"],
    "video": ["bink", "video", "movie", "cutscene"],
    "streaming": ["rpf", "stream", "archive", "asset", "package", "decompress", "load", "file", "disk", "imap", "ipl", "meta"],
    "animation": ["anim", "skeleton", "bone", "blend", "clip", "mocap", "facial", "ik", "ragdoll", "pose"],
    "physics": ["physics", "collision", "rigid", "solver", "contact", "constraint", "buoyancy", "cloth"],
    "vehicles": ["vehicle", "wheel", "suspension", "handling", "drivetrain", "gearbox", "tyre", "tire"],
    "peds": ["ped", "agent", "crowd", "traffic", "spawn", "population", "combat", "perception", "cover"],
    "script": ["script", "bytecode", "opcode", "mission", "vm", "native", "program"],
    "jobs": ["job", "task", "worker", "thread", "fiber", "scheduler", "dispatch", "parallel"],
    "memory": ["alloc", "heap", "arena", "page", "budget", "memory", "pool", "defrag", "virtual"],
    "ui": ["hud", "menu", "widget", "font", "scaleform", "gui", "layout", "screen"],
    "network": ["net", "socket", "session", "rpc", "cloud", "matchmak", "peer", "replication"],
    "navigation": ["navmesh", "navigation", "path", "waypoint", "cover"],
}

MODULE_HINTS = [
    ("D3D12", "render"), ("d3d12", "render"), ("XboxBvhBuilder", "raytracing"),
    ("xg_xs", "render"), ("ffx", "fsr"), ("Bink", "video"), ("xmem", "memory"),
    ("chad", "audio"), ("xapu", "audio"), ("AcpHal", "audio"), ("Apu", "audio"),
    ("DStorage", "streaming"), ("XCRDAPI", "streaming"), ("GameInput", "input"),
    ("MF", "media"), ("WinHttp", "network"), ("HCHttp", "network"),
    ("BCrypt", "crypto"), ("XMem", "memory"),
]

cache = {}


def analyse(start, size):
    key = (start, size)
    if key in cache:
        return cache[key]
    o = rva2off(start)
    if o is None or size <= 0:
        cache[key] = (Counter(), [], [], set())
        return cache[key]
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
                    nm = iat.get(tgt) or import_stub(tgt)
                    if nm:
                        imports[nm] += 1
                elif ins.mnemonic.startswith("lea") or ins.mnemonic.startswith("mov"):
                    cls = vtables.get(tgt)
                    if cls and cls not in classes and len(classes) < 4:
                        classes.append(cls)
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
            elif op.type == X86_OP_IMM:
                if ins.mnemonic.startswith("call"):
                    t = op.imm
                    if 0 <= t < len(d):
                        callees.add(t)
                elif ins.mnemonic == "mov":
                    cls = vtables.get(op.imm)
                    if cls and cls not in classes and len(classes) < 4:
                        classes.append(cls)
    cache[key] = (imports, strings, classes, callees)
    return cache[key]


def keyword_hit(s):
    low = s.lower()
    out = set()
    for bucket, keys in KEYWORDS.items():
        if any(k in low for k in keys):
            out.add(bucket)
    return out


def score(imports, strings, classes):
    sc = Counter()
    for nm, cnt in imports.items():
        for key, bucket in MODULE_HINTS:
            if key in nm:
                sc[bucket] += 2 * min(cnt, 8)
    for s in strings:
        for b in keyword_hit(s):
            sc[b] += 1
    for c in classes:
        for b in keyword_hit(c):
            sc[b] += 3
    return sc


hot = json.load(open(HOT, encoding="utf-8"))
top = hot[:250]

out = []
for r in top:
    start, size = r["rva"], r["size"]
    imports, strings, classes, callees = analyse(start, size)
    all_imp = Counter(imports)
    all_str = list(strings)
    all_cls = list(classes)

    # direct callees (depth 1), cap
    for c in list(callees)[:60]:
        fi = func_index(c)
        if fi < 0:
            nm = import_stub(c)
            if nm:
                all_imp[nm] += 1
            continue
        cb, ce, _ = funcs[fi]
        if c != cb or ce - cb > 50000:
            continue
        ci, cs, cc, _ = analyse(c, ce - cb)
        all_imp.update(ci)
        for s in cs:
            if len(all_str) < 26 and s not in all_str:
                all_str.append(s)
        for x in cc:
            if len(all_cls) < 8 and x not in all_cls:
                all_cls.append(x)

    # link neighbours (+-6 functions)
    fi = func_index(start)
    if fi >= 0:
        for j in range(max(0, fi - 6), min(len(funcs), fi + 7)):
            if j == fi:
                continue
            nb, ne, _ = funcs[j]
            if ne - nb > 50000:
                continue
            ni, ns, nc, _ = analyse(nb, ne - nb)
            all_imp.update(ni)
            for s in ns:
                if len(all_str) < 40 and s not in all_str:
                    all_str.append(s)
            for x in nc:
                if len(all_cls) < 10 and x not in all_cls:
                    all_cls.append(x)

    sc = score(all_imp, all_str, all_cls)
    row = dict(r)
    row["imports"] = all_imp.most_common(14)
    row["strings"] = all_str[:20]
    row["classes"] = all_cls[:6]
    row["hints"] = sc.most_common(5)
    row["callees"] = len(callees)
    out.append(row)

json.dump(out, open(OUT, "w", encoding="utf-8"), indent=2)

print("annotated %d, cache %d, vtables %d" % (len(out), len(cache), len(vtables)))
print("%-12s %6s %6s %5s %4s  %-24s %s" % ("rva", "size", "insn", "vec", "lock", "hints", "evidence"))
for row in out[:100]:
    ev = []
    if row["imports"]:
        ev.append("IMP:" + ",".join(n.split("!")[-1] for n, _ in row["imports"][:3]))
    if row["classes"]:
        ev.append("CLS:" + ",".join(row["classes"][:2]))
    if row["strings"]:
        ev.append("STR:" + " | ".join(row["strings"][:3]))
    hint = ",".join("%s:%d" % (k, v) for k, v in row["hints"]) or "?"
    print("0x%08x %6d %6d %5d %4d  %-24s %s" % (
        row["rva"], row["size"], row["insn"], row["vec"], row["atomic"],
        hint, "  ".join(ev)[:150]))
print("wrote", OUT)
