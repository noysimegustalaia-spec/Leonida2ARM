#!/usr/bin/env python3
"""cluster.py - print strings/imports of functions in an address range."""
import struct
import sys
from collections import Counter

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_OP_IMM, X86_REG_RIP

EXE = r"game.exe"
lo = int(sys.argv[1], 16) if len(sys.argv) > 1 else 0x1ef0000
hi = int(sys.argv[2], 16) if len(sys.argv) > 2 else 0x1f50000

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


pdata_rva, pdata_size = dirs[3]
po = rva2off(pdata_rva)
funcs = []
for i in range(pdata_size // 12):
    b, en, u = struct.unpack_from("<III", d, po + i * 12)
    if b:
        funcs.append((b, en, u))
funcs.sort()

md = Cs(CS_ARCH_X86, CS_MODE_64)
md.detail = True

for b, en, _u in funcs:
    if not (lo <= b < hi):
        continue
    size = en - b
    if size < 64:
        continue
    o = rva2off(b)
    if o is None:
        continue
    strings = []
    calls = 0
    vec = 0
    for ins in md.disasm(d[o:o + size], b):
        if ins.mnemonic.startswith("call"):
            calls += 1
        if ins.mnemonic.startswith("v"):
            vec += 1
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                tgt = ins.address + ins.size + op.mem.disp
                s = cstr(tgt)
                if s and s not in strings and len(strings) < 6:
                    strings.append(s)
                elif s is None:
                    for k in range(2):
                        p = rva2off(tgt + 8 * k)
                        if p is None:
                            break
                        v = struct.unpack_from("<Q", d, p)[0]
                        if image_base <= v < image_base + len(d):
                            s2 = cstr(v - image_base)
                            if s2:
                                if s2 not in strings and len(strings) < 6:
                                    strings.append("->" + s2)
                                break
    if strings or (size > 20000 and calls > 500):
        print("0x%08x %7d B  calls=%-5d vec=%-5d  %s" % (
            b, size, calls, vec, " | ".join(strings[:4])[:200]))
