#!/usr/bin/env python3
"""
cover_curve.py - greedy instruction-set coverage curve for the Scarlett exe.

For every function (excluding lock/TLS), compute the set of mnemonics outside
the current S2 baseline. Then greedily add the most frequent missing mnemonic
and report function/byte coverage after each addition.

Read-only. The binary is never executed.
"""
import json
import re
import struct
import subprocess
import sys
from collections import Counter

EXE = sys.argv[1] if len(sys.argv) > 1 else r"game.exe"
OBJDUMP = sys.argv[2] if len(sys.argv) > 2 else r"llvm-objdump"
OUT = sys.argv[3] if len(sys.argv) > 3 else r"build\recomp\cover_curve.json"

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

BASE = WL | VEC_MOVES | VEC_ARITH

inst_re = re.compile(r"^\s*([0-9a-f]+):\s+([a-zA-Z0-9_.]+)\s*(.*)$")
mn_id = {}
masks = []
sizes = []
blocked = 0

proc = subprocess.Popen(
    [OBJDUMP, "-d", "--no-show-raw-insn", "--x86-asm-syntax=intel", EXE],
    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="latin-1", bufsize=1 << 20)

cur = -1
cur_mask = 0
cur_lock = False
cur_seg = False


def flush():
    global cur, cur_mask, cur_lock, cur_seg, blocked
    if cur < 0:
        return
    if cur_lock or cur_seg:
        blocked += 1
    else:
        masks.append(cur_mask)
        sizes.append(funcs[cur][1] - funcs[cur][0])
    cur = -1
    cur_mask = 0
    cur_lock = False
    cur_seg = False


for line in proc.stdout:
    m = inst_re.match(line)
    if not m:
        continue
    addr = int(m.group(1), 16) - image_base
    mn = m.group(2).lower()
    ops = m.group(3)
    fi = func_index(addr)
    if fi < 0:
        continue
    if fi != cur:
        flush()
        cur = fi
    i = mn_id.get(mn)
    if i is None:
        i = len(mn_id)
        mn_id[mn] = i
    cur_mask |= 1 << i
    if mn == "lock" or mn == "cmpxchg" or mn == "xadd":
        cur_lock = True
    if "fs:" in ops or "gs:" in ops:
        cur_seg = True

proc.wait()
flush()

base_mask = 0
for mn in BASE:
    if mn in mn_id:
        base_mask |= 1 << mn_id[mn]

# missing masks for all analysed functions
missing = [m & ~base_mask for m in masks]
total = len(missing)
total_bytes = sum(sizes)


def stats(ms):
    cov = sum(1 for m in ms if m == 0)
    cov_b = sum(s for m, s in zip(ms, sizes) if m == 0)
    return cov, cov_b


cov, cov_b = stats(missing)
print("analysed functions: %d (%d blocked by lock/tls)" % (total, blocked))
print("baseline S2: %d functions (%.2f%%), %d B (%.2f%%)" % (
    cov, 100.0 * cov / total, cov_b, 100.0 * cov_b / total_bytes))

curve = []
for step in range(40):
    if cov == total:
        break
    freq = Counter()
    for m in missing:
        if m:
            x = m
            while x:
                b = x & -x
                freq[b] += 1
                x ^= b
    if not freq:
        break
    bit, n = freq.most_common(1)[0]
    idx = bit.bit_length() - 1
    name = [k for k, v in mn_id.items() if v == idx][0]
    # add instruction
    for k, m in enumerate(missing):
        if m & bit:
            missing[k] = m & ~bit
    cov, cov_b = stats(missing)
    curve.append({"add": name, "functions": cov, "bytes": cov_b,
                  "pct": 100.0 * cov / total, "pct_bytes": 100.0 * cov_b / total_bytes})
    print("  +%-18s -> %6d funcs %6.2f%%   %10d B %6.2f%%" % (
        name, cov, 100.0 * cov / total, cov_b, 100.0 * cov_b / total_bytes))

json.dump({
    "total_functions": total,
    "blocked_lock_tls": blocked,
    "total_bytes": total_bytes,
    "baseline_functions": curve[0]["functions"] if curve else cov,
    "curve": curve,
}, open(OUT, "w", encoding="utf-8"), indent=2)
print("wrote", OUT)
