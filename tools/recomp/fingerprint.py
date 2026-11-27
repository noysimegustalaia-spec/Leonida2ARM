#!/usr/bin/env python3
"""fingerprint.py - semantic fingerprint of the top hot functions."""
import json
import struct
from collections import Counter

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_OP_IMM, X86_REG_RIP

EXE = r"game.exe"
HOT = r"build\recomp\hot_rank.json"

d = open(EXE, "rb").read()
e = struct.unpack_from("<I", d, 0x3C)[0]
coff = e + 4
opt = coff + 20
nsec = struct.unpack_from("<H", d, coff + 2)[0]
optsz = struct.unpack_from("<H", d, coff + 16)[0]
sec = opt + optsz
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


md = Cs(CS_ARCH_X86, CS_MODE_64)
md.detail = True

hot = json.load(open(HOT, encoding="utf-8"))[:40]

SPECIAL = {
    "aesenc": "AES", "aesenclast": "AES", "aesdec": "AES", "aesimc": "AES",
    "crc32": "CRC32", "pclmulqdq": "CLMUL", "rdtsc": "TSC", "cpuid": "CPUID",
    "xgetbv": "XGETBV", "vpgatherdd": "GATHER", "vpgatherqd": "GATHER",
    "vgatherdps": "GATHER", "vpermps": "PERM", "vpermd": "PERM",
    "vrsqrtps": "RSQRT", "vrcpps": "RCP", "roundps": "ROUND", "roundss": "ROUND",
    "vcvtdq2ps": "CVT", "vcvtps2dq": "CVT", "vcvttps2dq": "CVT",
    "vfmadd132ps": "FMA", "vfmadd213ps": "FMA", "vfmadd231ps": "FMA",
    "vfmadd132ss": "FMA", "vfmadd213ss": "FMA", "vfmadd231ss": "FMA",
    "vfnmadd213ps": "FMA", "vfmsub213ps": "FMA",
    "vpshufb": "SHUF", "vshufps": "SHUF", "vshufpd": "SHUF",
    "vpmaddubsw": "DOT", "vpmaddwd": "DOT", "vpmulld": "MUL",
    "vdivps": "DIV", "vdivss": "DIV", "div": "DIV", "idiv": "DIV",
    "lock": "LOCK", "cmpxchg": "CAS", "xadd": "XADD", "pause": "PAUSE",
    "syscall": "SYSCALL", "int3": "INT3", "ud2": "UD2",
}

for r in hot:
    start, size = r["rva"], r["size"]
    o = rva2off(start)
    if o is None:
        continue
    code = d[o:o + size]
    mn = Counter()
    sp = Counter()
    first = []
    calls = 0
    jmps = 0
    n = 0
    for ins in md.disasm(code, start):
        n += 1
        mn[ins.mnemonic] += 1
        if ins.mnemonic in SPECIAL:
            sp[SPECIAL[ins.mnemonic]] += 1
        if ins.mnemonic.startswith("call"):
            calls += 1
        if ins.mnemonic.startswith("j"):
            jmps += 1
        if len(first) < 14:
            ops = []
            for op in ins.operands:
                if op.type == X86_OP_MEM:
                    ops.append("[mem]")
                elif op.type == X86_OP_IMM:
                    ops.append(hex(op.imm & 0xffffffffffffffff))
                else:
                    ops.append(ins.reg_name(op.reg) if op.reg else "?")
            first.append("%s %s" % (ins.mnemonic, ",".join(ops)))
    top_mn = ",".join("%s:%d" % (k, v) for k, v in mn.most_common(7))
    print("\n0x%08x  %d B  %d insn  calls=%d jmps=%d" % (start, size, n, calls, jmps))
    print("  mn:  " + top_mn)
    if sp:
        print("  sp:  " + ",".join("%s:%d" % (k, v) for k, v in sp.most_common()))
    print("  head: " + " | ".join(first))
