#!/usr/bin/env python3
"""
isa_hist.py - one-pass instruction histogram + per-function classification
for game.exe, using llvm-objdump and .pdata.

Read-only: the binary is never executed.
"""
import re
import struct
import subprocess
import sys
from collections import Counter, defaultdict

EXE = sys.argv[1] if len(sys.argv) > 1 else r"game.exe"
OBJDUMP = sys.argv[2] if len(sys.argv) > 2 else r"llvm-objdump"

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
            return rp + rva - va
    return None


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


# ---- whitelist for the v1 translator --------------------------------------
WL = set("""
mov movabs movzx movsx movsxd lea add sub and or xor cmp test inc dec neg not
shl sal shr sar imul push pop jmp je jne jz jnz jl jle jg jge jb jbe ja jae
js jns jo jno jp jnp ret nop endbr64 setz setnz sete setne setl setle setg
setge setb setbe seta setae sets setns cmove cmovne cmovz cmovnz cmovl cmovle
cmovg cmovge cmovb cmovbe cmova cmovae cdqe cwde cbw xchg bswap bt bts btr btc
pause int3
""".split())

VEC_MOVES = set("""
vmovaps vmovups vmovapd vmovupd vmovdqa vmovdqu vmovss vmovsd vmovd vmovq
vzeroupper vbroadcastss
""".split())

VEC_ARITH = set("""
vaddps vsubps vmulps vdivps vandps vorps vxorps vminps vmaxps
vaddss vsubss vmulss vdivss
vfmadd132ps vfmadd213ps vfmadd231ps vfmsub132ps vfmsub213ps vfmsub231ps
vshufps vblendps vblendvps vcmpltps vcmpleps vcmpgtps vcmpgeps vcmpeqps vcmpneqps
vucomiss vucomisd vhaddps vpackssdw vpxor vpand vpor
""".split())

BAD_MNEMONIC = set("""
call callq div idiv mul syscall int ud2 hlt cmpxchg xadd
movs stos lods cmps scas rep repe repne
fld fst fstp fadd fsub fmul fdiv fild fist fistp fxch
addps addpd subps subpd mulps mulpd divps divpd
movaps movups movapd movupd movdqa movdqu movss movsd
xorps xorpd andps andpd orps orpd
cvtsi2ss cvtsi2sd cvtss2sd cvttss2si cvttsd2si
ucomiss ucomisd comiss comisd
pxor pand por paddd psubd pmulld
""".split())

reg_re = re.compile(r"^(?:r(1[0-5]|[8-9])[bwd]?|r(ax|cx|dx|bx|sp|bp|si|di)|e(ax|cx|dx|bx|sp|bp|si|di)|(ax|cx|dx|bx|sp|bp|si|di)|[abcd][lh]|[sd]il|[sb]pl)$")
inst_re = re.compile(r"^\s*([0-9a-f]+):\s+([a-zA-Z0-9_.]+)\s*(.*)$")

mn_count = Counter()
shape = Counter()
func_flags = {}
func_mnem = defaultdict(set)
total_inst = 0
unmapped = 0

proc = subprocess.Popen(
    [OBJDUMP, "-d", "--no-show-raw-insn", "--x86-asm-syntax=intel", EXE],
    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="latin-1", bufsize=1 << 20)

for line in proc.stdout:
    m = inst_re.match(line)
    if not m:
        continue
    addr = int(m.group(1), 16) - image_base
    mn = m.group(2).lower()
    ops = m.group(3).split("#", 1)[0].strip()
    total_inst += 1
    mn_count[mn] += 1

    if "ptr [" in ops:
        shape["mem"] += 1
    if "rip" in ops:
        shape["rip_rel"] += 1
    if "fs:" in ops or "gs:" in ops:
        shape["segment"] += 1
    if "xmm" in ops or "ymm" in ops or "zmm" in ops:
        shape["vector"] += 1
    if "[" in ops and "*" in ops:
        shape["index_scaled"] += 1

    fi = func_index(addr)
    if fi < 0:
        unmapped += 1
        continue
    fl = func_flags.get(fi)
    if fl is None:
        b, en, u = funcs[fi]
        fl = {"size": en - b, "n": 0, "bad": False, "call": False,
              "sse": False, "rip": False, "seg": False, "lock": False,
              "jmpout": False, "mn": set()}
        func_flags[fi] = fl
    fl["n"] += 1
    fl["mn"].add(mn)
    if mn in BAD_MNEMONIC or mn.startswith("v") or mn.startswith("p") and mn not in ("push", "pop", "pause"):
        fl["bad"] = True
        if mn.startswith(("mov", "add", "sub", "mul", "div", "cvt", "ucom", "com", "xor", "and", "or")):
            fl["sse"] = True
    if mn == "lock":
        fl["lock"] = True
    if mn in ("call", "callq"):
        fl["call"] = True
    if "rip" in ops:
        fl["rip"] = True
    if "fs:" in ops or "gs:" in ops:
        fl["seg"] = True
    if mn.startswith("j") and mn not in ("jmp",):
        pass

proc.wait()

print("instructions parsed: %d" % total_inst)
print("unmapped: %d" % unmapped)
print("\n== top mnemonics ==")
cum = 0
for mn, n in mn_count.most_common(70):
    cum += n
    print("  %-12s %10d  %5.2f%%  cum %5.2f%%" % (mn, n, 100.0 * n / total_inst, 100.0 * cum / total_inst))

print("\n== operand shapes ==")
for k, v in shape.most_common():
    print("  %-14s %10d  %5.2f%%" % (k, v, 100.0 * v / total_inst))

# ---- classification --------------------------------------------------------
classes = Counter()
sizes = []
cand = []
for fi, fl in func_flags.items():
    size = fl["size"]
    sizes.append(size)
    if fl["bad"]:
        cls = "needs_sse_or_special"
    elif fl["call"]:
        cls = "has_call"
    elif fl["lock"]:
        cls = "has_lock"
    elif fl["seg"]:
        cls = "uses_tls_segment"
    elif fl["rip"]:
        cls = "rip_relative"
    elif not fl["mn"].issubset(WL):
        cls = "outside_v1_isa"
    else:
        cls = "translatable_v1"
        if size <= 512:
            cand.append((fi, size, fl["n"]))
    classes[cls] += 1

print("\n== function classes (of %d with code) ==" % len(func_flags))
for k, v in classes.most_common():
    print("  %-24s %8d  %5.2f%%" % (k, v, 100.0 * v / len(func_flags)))

# ---- staged coverage (ignoring the coarse 'bad' flag) ---------------------
stages = Counter()
stage_bytes = Counter()
for fi, fl in func_flags.items():
    if fl["lock"] or fl["seg"]:
        stages["blocked_lock_tls"] += 1
        continue
    mn = fl["mn"]
    if mn <= WL:
        s = "S0_integer"
    elif mn <= WL | VEC_MOVES:
        s = "S1_moves"
    elif mn <= WL | VEC_MOVES | VEC_ARITH:
        s = "S2_arith"
    else:
        s = "S3_more"
    stages[s] += 1
    stage_bytes[s] += fl["size"]

print("\n== staged coverage (no call/lock/tls/rip) ==")
tot = sum(stages.values())
for k, v in stages.most_common():
    print("  %-24s %8d  %5.2f%%  %10d B" % (k, v, 100.0 * v / tot, stage_bytes[k]))

ALL = WL | VEC_MOVES | VEC_ARITH
out_n = Counter()
out_f = Counter()
for fi, fl in func_flags.items():
    extra = fl["mn"] - ALL
    for mn in extra:
        out_n[mn] += 1
    for mn in extra:
        out_f[mn] += 1
print("\n== mnemonics outside S2 (by function count) ==")
for mn, n in out_f.most_common(45):
    print("  %-18s %7d functions" % (mn, n))

sizes.sort()
if sizes:
    def pct(p):
        return sizes[min(len(sizes) - 1, int(len(sizes) * p))]
    print("\n== function size bytes ==")
    print("  p50=%d p75=%d p90=%d p99=%d max=%d" % (pct(.50), pct(.75), pct(.90), pct(.99), sizes[-1]))
    print("  <=128: %d  <=256: %d  <=512: %d  <=1024: %d" % (
        sum(1 for s in sizes if s <= 128), sum(1 for s in sizes if s <= 256),
        sum(1 for s in sizes if s <= 512), sum(1 for s in sizes if s <= 1024)))

cand.sort(key=lambda x: x[1])
print("\n== v1 candidates (translatable, no call/lock/tls/rip) ==")
print("  count=%d" % len(cand))
print("  total bytes=%d" % sum(c[1] for c in cand))
for fi, size, n in cand[:25]:
    b, en, u = funcs[fi]
    print("  0x%08x  %4d B  %3d inst" % (b, size, n))
