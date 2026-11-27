#!/usr/bin/env python3
"""
recomp.py - static x86-64 -> C recompiler for game.exe.

Read-only: the binary is never executed. The generated C is compiled for
aarch64 (NDK) and for wasm32 (host tests).

Scope (v1): integer core + SSE/AVX moves + basic AVX arithmetic + direct calls.
Functions using lock/TLS or instructions outside the set are skipped and
counted.

Usage:
  python recomp.py <exe> <outdir> [--limit N] [--min-size N] [--max-size N]
                   [--leaf-only] [--stats]
"""
import argparse
import bisect
import json
import os
import re
import struct
import subprocess
import sys
import traceback
from collections import Counter

OBJDUMP = os.environ.get("LLVM_OBJDUMP", "llvm-objdump")
IMAGE_BASE_DEFAULT = 0x140000000

# --------------------------------------------------------------------------
# PE
# --------------------------------------------------------------------------
class PE:
    def __init__(self, path):
        self.path = path
        self.d = open(path, "rb").read()
        d = self.d
        e = struct.unpack_from("<I", d, 0x3C)[0]
        coff = e + 4
        opt = coff + 20
        self.nsec = struct.unpack_from("<H", d, coff + 2)[0]
        optsz = struct.unpack_from("<H", d, coff + 16)[0]
        self.sec = opt + optsz
        self.image_base = struct.unpack_from("<Q", d, opt + 24)[0]
        ndirs = struct.unpack_from("<I", d, opt + 108)[0]
        self.dirs = [struct.unpack_from("<II", d, opt + 112 + i * 8) for i in range(ndirs)]
        self.sections = []
        for i in range(self.nsec):
            o = self.sec + i * 40
            name = d[o:o + 8].rstrip(b"\0").decode("latin-1")
            vs, va, rs, rp = struct.unpack_from("<IIII", d, o + 8)
            self.sections.append((name, va, vs, rp, rs))
        self.funcs = []
        pdata_rva, pdata_size = self.dirs[3]
        po = self.rva2off(pdata_rva)
        for i in range(pdata_size // 12):
            b, en, u = struct.unpack_from("<III", d, po + i * 12)
            if b:
                self.funcs.append((b, en, u))
        self.funcs.sort()
        self.starts = [f[0] for f in self.funcs]

    def rva2off(self, rva):
        for name, va, vs, rp, rs in self.sections:
            if va <= rva < va + max(vs, rs):
                return rp + rva - va
        return None

    def func_index(self, rva):
        lo, hi = 0, len(self.starts) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if self.starts[mid] <= rva:
                lo = mid + 1
            else:
                hi = mid - 1
        if hi >= 0 and self.funcs[hi][0] <= rva < self.funcs[hi][1]:
            return hi
        return -1

    def import_thunks(self, imports):
        """rva of a `jmp qword ptr [rip+iat]` thunk -> IAT slot rva.

        MSVC emits these thunks for imported functions; they are not in .pdata,
        so a direct call to one looks like a call to a missing function.
        """
        out = {}
        for name, va, vs, rp, rs in self.sections:
            if name != ".text":
                continue
            blob = self.d[rp:rp + rs]
            i = 0
            while True:
                j = blob.find(b"\xff\x25", i)
                if j < 0 or j + 6 > len(blob):
                    break
                i = j + 2
                disp = struct.unpack_from("<i", blob, j + 2)[0]
                tgt = va + j + 6 + disp
                if tgt in imports:
                    out[va + j] = tgt
        return out


# --------------------------------------------------------------------------
# ISA sets
# --------------------------------------------------------------------------
WL = set("""
mov movabs movzx movsx movsxd lea add sub and or xor cmp test inc dec neg not
shl sal shr sar rol ror imul push pop jmp je jne jz jnz jl jle jg jge jb jbe ja jae
js jns jo jno jp jnp ret nop endbr64 setz setnz sete setne setl setle setg
setge setb setbe seta setae sets setns seto setno setp setnp
cmove cmovne cmovz cmovnz cmovl cmovle cmovg cmovge cmovb cmovbe cmova cmovae
cmovs cmovns cmovp cmovnp cmovo cmovno
cdqe cwde cbw cdq cqo xchg bswap bt bts btr btc
andn bextr blsr blsi tzcnt lzcnt popcnt div idiv shlx shrx sarx bzhi mulx
sbb adc cmpxchg xadd cpuid xgetbv
rorx shld shrd movbe mul cmpxchg16b bsr cwd
prefetcht0 prefetcht1 prefetcht2 prefetchnta prefetchw clwb
mfence sfence lfence monitorx mwaitx hlt
stosb stosw stosd stosq movsb movsw movsq
pause int3 leave
""".split())
# capstone folds the prefix into the mnemonic, so the rep forms are admitted
# by their composite spelling rather than by the bare one.
WL |= {"rep stosq", "rep stosw", "rep movsb", "rep movsw", "rep movsd", "rep movsq"}

VEC_MOVES = set("""
vmovaps vmovups vmovapd vmovupd vmovdqa vmovdqu vmovss vmovsd vmovd vmovq
vmovntps
vzeroupper vbroadcastss vldmxcsr vstmxcsr
movaps movups movapd movupd movdqa movdqu movd movq movss movsd
""".split())

VEC_ARITH = set("""
vaddps vsubps vmulps vdivps vandps vorps vxorps vminps vmaxps
vaddss vsubss vmulss vdivss vaddsd vsubsd vmulsd vdivsd
vfmadd132ps vfmadd213ps vfmadd231ps vfmsub132ps vfmsub213ps vfmsub231ps
vfnmadd132ps vfnmadd213ps vfnmadd231ps vfnmsub132ps vfnmsub213ps vfnmsub231ps
vfmadd132ss vfmadd213ss vfmadd231ss vfmsub132ss vfmsub213ss vfmsub231ss
vfnmadd132ss vfnmadd213ss vfnmadd231ss vfnmsub132ss vfnmsub213ss vfnmsub231ss
vshufps vblendps vblendvps vcmpltps vcmpleps vcmpgtps vcmpgeps vcmpeqps vcmpneqps
vcmpeqss vcmpltss vcmpless vcmpneqss vcmpnltss vcmpnless
vucomiss vucomisd vhaddps vpackssdw vpxor vpand vpor
vmaxss vminss vrsqrtps vrcpps vrsqrtss vrcpss
vcvtsi2ss vcvttss2si vcvtsi2sd vcvttsd2si vcvtdq2ps vcvttps2dq
vpmovmskb vmovmskps vpbroadcastb vpbroadcastd vpbroadcastq vpsignb vshufpd vinsertps
vpcmpeqb vpcmpeqd vpsrad vpslld vpsllvd vpsllq vpunpckhwd vpunpcklwd vmovlps vmovhps
vpmovsxbq vpmovzxwd vpcmpgtq vpcmpgtd vextracti128 vextractf128 vpshufd vpermq vpmaskmovd
vpaddb vpaddw vpaddd vpaddq vpsubb vpsubw vpsubd vpsubq
vandnps vandnpd vandn vtestps vtestpd vptest vmovshdup vmovsldup vmovddup
vunpcklps vunpckhps vunpcklpd vunpckhpd vpunpcklqdq vpunpckhqdq vmovlhps
vroundps vroundpd vroundss vroundsd vpextrb vpextrw vpextrd vpextrq vextractps
vpinsrb vpinsrw vpinsrd vpinsrq vcvtph2ps vcvtps2ph vpshufb vpshufhw vpshuflw
vpblendd vinserti128 vinsertf128 vxorpd vorpd vandpd vpcmpeqq vpcmpgtq
vpsllw vpsraw vpsrlw vpsrld vpsrlq vpsraq vpermilps vmovmskpd
vcmplt_oqps vcmple_oqps vcmpeq_oqps vcmpneq_oqps vcmpnltps vcmpnleps
vcmpgt_oqps vcmpge_oqps
vpunpckldq vpunpckhdq vpacksswb vpackuswb vpackusdw
vpbroadcastw vbroadcastsd vbroadcastf128 vbroadcasti128
vhsubps vpmaskmovq vmaskmovps vmaskmovpd vmovlpd vmovhpd vphaddd vhaddpd
vpcmpeqw vpminub vpmaxub vpminsw vpmaxsw vpminud vpmaxud vpminsd vpmaxsd
vpminuw vpmaxuw vpminuq vpmaxuq vpminsq vpmaxsq
vpsadbw vpsrldq vpslldq vpermd vpermps vpermpd
vblendpd vblendvpd vpblendw vpblendvb vperm2f128 vpermilpd
vpsrlvd vpsravd vpsllvq vpsrlvq vpsravq
vpmulld vpmullw vpmuludq vpmaddwd
vaddpd vsubpd vmulpd vdivpd vminpd vmaxpd vsqrtpd
vminsd vmaxsd vsqrtsd vcmpltsd vcmplesd vcmpeqsd vcmpneqsd
vcmpnltsd vcmpnlesd
vcmpeq_uqps vcmpeq_uqss vcmpneq_oqps vcmpneq_oqss vcmplt_oqps
vcmpordps vcmpordss vcmpunordps vcmpunordss vcmpltpd vcmplepd
vcmpnltpd vcmpeqpd vcmpneqpd vcmpnltss vcmpless
vcvtpd2ps vcvtps2pd vcvtdq2pd vcvtpd2dq vcvttpd2dq vcvtps2dq
vsqrtss vcvtss2sd vcvtsd2ss
vpmovzxbd vpmovsxbd vpmovsxwd vpmovzxdq vpmovsxdq
vpmovzxbw vpmovsxbw vpmovzxwq vpmovsxwq
vpunpcklbw vpunpckhbw vpsubusw vpmuldq vpabsd vpabsw vpcmpgtb vpcmpgtw vphsubd
vfmadd132sd vfmadd213sd vfmadd231sd vfmsub132sd vfmsub213sd vfmsub231sd
vfnmadd132sd vfnmadd213sd vfnmadd231sd vfnmsub132sd vfnmsub213sd vfnmsub231sd
vfmadd132pd vfmadd213pd vfmadd231pd vfmsub132pd vfmsub213pd vfmsub231pd
vfnmadd132pd vfnmadd213pd vfnmadd231pd vfnmsub132pd vfnmsub213pd vfnmsub231pd
vpandn vsqrtps vperm2i128 vpmovzxbq vpalignr
vaddsubps vaddsubpd vhsubpd vphminposuw comiss comisd
vfmaddsub132ps vfmaddsub213ps vfmaddsub231ps
vfmaddsub132pd vfmaddsub213pd vfmaddsub231pd
vfmsubadd132ps vfmsubadd213ps vfmsubadd231ps
vfmsubadd132pd vfmsubadd213pd vfmsubadd231pd
""".split())

# Legacy SSE (non-VEX) two-operand forms whose destination is also the first
# source.  emit_vec_arith rewrites them to the three-operand VEX shape.
LEGACY2 = set("""
addps subps mulps divps andps orps xorps andnps minps maxps sqrtps rsqrtps rcpps
addpd subpd mulpd divpd andpd orpd xorpd andnpd minpd maxpd sqrtpd
paddb paddw paddd paddq psubb psubw psubd psubq pand por pxor pandn
pcmpeqb pcmpeqd pcmpeqq pcmpgtd pcmpgtq punpcklwd punpckhwd punpckldq punpckhdq
punpcklqdq punpckhqdq packssdw packsswb psllw pslld psllq psrlw psrld psrlq
psraw psrad pshufb pshufhw pshuflw pshufd movshdup movsldup movddup
packuswb packusdw psadbw pslldq psrldq phaddd haddpd hsubps pcmpeqw
pminub pmaxub pminsw pmaxsw pminud pmaxud pminsd pmaxsd pminuw pmaxuw
pmulld pmullw pmuludq pmaddwd pblendw blendpd
sqrtss sqrtsd cvtss2sd cvtsd2ss cvtps2pd cvtpd2ps cvtdq2pd cvtpd2dq
cvttps2dq cvtps2dq
punpcklbw punpckhbw psubusw pmuldq pcmpgtb pcmpgtw phsubd
addsubps addsubpd hsubpd phminposuw palignr
""".split())

# AVX compare predicates, keyed by the mnemonic body between "vcmp" and the
# width suffix.  The table was confirmed against hardware: 0/16 EQ, 8/24
# EQ-or-unordered, 1/17 LT, 2/18 LE, 3/19 UNORD, 4/20 NEQ, 5/21 NLT, 6/22 NLE,
# 7/23 ORD, 9/25 NGE, 10/26 NGT, 11/27 FALSE, 12/28 NEQ-and-ordered, 13/29 GE,
# 14/30 GT, 15/31 TRUE.  11/27 and 15/31 are distinct only in their signalling
# behaviour, which x86 masks, so each pair shares one entry.
VCMP_IMM = {
    "eq": 0, "lt": 1, "le": 2, "unord": 3, "neq": 4, "nlt": 5, "nle": 6,
    "ord": 7, "eq_uq": 8, "nge_us": 9, "ngt_us": 10, "false": 11,
    "neq_oq": 12, "ge_os": 13, "gt_os": 14, "true": 15, "eq_os": 16,
    "lt_oq": 17, "le_oq": 18, "unord_s": 19, "neq_us": 20, "nlt_uq": 21,
    "nle_uq": 22, "ord_s": 23, "eq_us": 24, "nge_uq": 25, "ngt_uq": 26,
    "false_os": 27, "neq_os": 28, "ge_oq": 29, "gt_oq": 30, "true_us": 31,
}

SUPPORTED = WL | VEC_MOVES | VEC_ARITH | LEGACY2 | {"call", "int", "int3", "ud2"}

# --------------------------------------------------------------------------
# Operands
# --------------------------------------------------------------------------
SIZE = {"byte": 1, "word": 2, "dword": 4, "qword": 8,
        "xmmword": 16, "ymmword": 32, "zmmword": 64}

REGS = {}
for i, n in enumerate(["rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi"]):
    REGS[n] = (i, 8)
for i, n in enumerate(["eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi"]):
    REGS[n] = (i, 4)
for i, n in enumerate(["ax", "cx", "dx", "bx", "sp", "bp", "si", "di"]):
    REGS[n] = (i, 2)
for i, n in enumerate(["al", "cl", "dl", "bl", "spl", "bpl", "sil", "dil"]):
    REGS[n] = (i, 1)
for i in range(8, 16):
    REGS["r%d" % i] = (i, 8)
    REGS["r%dd" % i] = (i, 4)
    REGS["r%dw" % i] = (i, 2)
    REGS["r%db" % i] = (i, 1)

VREGS = {}
for i in range(16):
    VREGS["xmm%d" % i] = (i, 16)
    VREGS["ymm%d" % i] = (i, 32)

# High-byte registers: AH/CH/DH/BH are bits 8..15 of RAX/RCX/RDX/RBX.
HREGS = {"ah": 0, "ch": 1, "dh": 2, "bh": 3}


class Op:
    __slots__ = ("kind", "size", "reg", "imm", "base", "index", "scale", "disp", "rip", "rip_target", "seg", "high")

    def __init__(self, kind, size=0, reg=-1, imm=0, base=-1, index=-1, scale=1,
                 disp=0, rip=False, rip_target=0, seg="", high=0):
        self.kind = kind
        self.size = size
        self.reg = reg
        self.imm = imm
        self.base = base
        self.index = index
        self.scale = scale
        self.disp = disp
        self.rip = rip
        self.rip_target = rip_target
        self.seg = seg
        self.high = high


def parse_imm(s):
    s = s.strip()
    if s.startswith("-"):
        return -int(s[1:], 0)
    return int(s, 0)


def parse_mem(s, size, comment, insn_rva, insn_len):
    seg = ""
    mseg = re.match(r"(cs|ds|es|ss|fs|gs):(.*)", s)
    if mseg:
        seg = mseg.group(1) + ":"
        s = mseg.group(2).strip()
    m = re.match(r"\[(.*)\]", s)
    if not m:
        raise ValueError("bad mem: %r" % s)
    inner = m.group(1).replace(" ", "")
    base = index = -1
    scale = 1
    disp = 0
    rip = False
    for t in re.findall(r"[+-]?[^+-]+", inner):
        sign = 1
        if t[0] in "+-":
            if t[0] == "-":
                sign = -1
            t = t[1:]
        if not t:
            continue
        if "*" in t:
            a, b = t.split("*", 1)
            # objdump prints SIB-only operands either as "rax*4" or "4*rax"
            if a in REGS:
                index = REGS[a][0]
                scale = int(b, 0)
            elif b in REGS:
                index = REGS[b][0]
                scale = int(a, 0)
            else:
                raise ValueError("bad index: %r" % t)
        elif t in REGS:
            base = REGS[t][0]
        elif t == "rip":
            rip = True
        else:
            disp += sign * int(t, 0)
    target = 0
    if rip:
        cm = re.search(r"#\s*(0x[0-9a-fA-F]+)", comment)
        if cm:
            target = int(cm.group(1), 16) - IMAGE_BASE_DEFAULT
        else:
            target = insn_rva + insn_len + disp
    return Op("mem", size, base=base, index=index, scale=scale, disp=disp,
              rip=rip, rip_target=target, seg=seg)


def parse_operand(s, size_hint, comment, insn_rva, insn_len):
    s = s.strip()
    if not s:
        return None
    s = re.sub(r"\s*<[^>]*>", "", s)
    m = re.match(r"(byte|word|dword|qword|xmmword|ymmword|zmmword)\s+ptr\s+(.*)", s)
    if m:
        size = SIZE[m.group(1)]
        s = m.group(2).strip()
    else:
        size = size_hint
    if s.startswith("[") or re.match(r"(cs|ds|es|ss|fs|gs):", s):
        return parse_mem(s, size, comment, insn_rva, insn_len)
    if s in REGS:
        idx, sz = REGS[s]
        return Op("reg", sz, reg=idx)
    if s in HREGS:
        return Op("reg", 1, reg=HREGS[s], high=1)
    if s in VREGS:
        idx, sz = VREGS[s]
        return Op("vreg", sz, reg=idx)
    return Op("imm", size or 0, imm=parse_imm(s))


class Insn:
    __slots__ = ("rva", "size", "mn", "ops", "text", "comment")

    def __init__(self, rva, size, mn, ops, text, comment):
        self.rva = rva
        self.size = size
        self.mn = mn
        self.ops = ops
        self.text = text
        self.comment = comment


# --------------------------------------------------------------------------
# Disassembly streaming
# --------------------------------------------------------------------------
INST_RE = re.compile(r"^\s*([0-9a-f]+):\s+([a-zA-Z0-9_.]+)\s*(.*)$")

# objdump prints instruction prefixes as separate whitespace-delimited tokens
# (`lock dec word ptr [rax]`, `rep stos qword ptr es:[rdi],rax`).  The emitter
# and SUPPORTED use the capstone convention, where the prefix is folded into
# the mnemonic (`dec`, `rep stosq`).  Normalising here keeps both engines and
# both scan caches on the same key space; without it `lock` becomes its own
# mnemonic and every function that uses it is rejected by the ISA filter.
_PREFIXES = {"lock", "rep", "repe", "repz", "repne", "repnz", "bnd", "notrack",
             "xacquire", "xrelease", "data16", "addr32",
             "cs", "ds", "es", "ss", "fs", "gs"}
_STR_MN = {"stos", "movs", "lods", "scas", "cmps"}
_STR_SUF = {"byte": "b", "word": "w", "dword": "d", "qword": "q"}


def norm_insn(mn, ops):
    """Fold objdump prefix tokens and add the size suffix to string ops."""
    rep = ""
    guard = 0
    while mn in _PREFIXES and ops and guard < 4:
        guard += 1
        if mn in ("rep", "repe", "repz"):
            rep = "rep"
        elif mn in ("repne", "repnz"):
            rep = "repne"
        k = 0
        n = len(ops)
        while k < n and not ops[k].isspace():
            k += 1
        mn = ops[:k].lower()
        ops = ops[k:].strip()
    if mn in _STR_MN:
        low = ops.lower()
        for kw, suf in _STR_SUF.items():
            if low.startswith(kw + " ptr"):
                mn += suf
                break
        # The address/size operands are implicit (rdi/rsi/rcx); capstone omits
        # them and the emitter keys off the bare mnemonic, so drop them here.
        ops = ""
        if rep and mn.startswith(("stos", "movs")):
            mn = rep + " " + mn
    return mn, ops



def iter_disasm(pe):
    # A pre-rendered disassembly (RECOMP_DISASM) is shared by every chunk, so
    # the 120 MB executable is disassembled once instead of once per chunk.
    cached = os.environ.get("RECOMP_DISASM")
    proc = None
    if cached and os.path.isfile(cached):
        stream = open(cached, "r", encoding="latin-1")
    else:
        proc = subprocess.Popen(
            [OBJDUMP, "-d", "--no-show-raw-insn", "--x86-asm-syntax=intel", pe.path],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            encoding="latin-1", bufsize=1 << 20)
        stream = proc.stdout
    pend_rva = None
    pend = ""
    for line in stream:
        i = line.find(":")
        if i < 0:
            continue
        try:
            va = int(line[:i].strip(), 16)
        except ValueError:
            continue
        rest = line[i + 1:].strip()
        if not rest:
            continue
        j = 0
        n = len(rest)
        while j < n and not rest[j].isspace():
            j += 1
        mn = rest[:j].lower()
        ops = rest[j:].strip()
        comment = ""
        k = ops.find("#")
        if k >= 0:
            ops, comment = ops[:k].strip(), ops[k + 1:].strip()
        if mn in _PREFIXES and not ops:
            # llvm-objdump prints a standalone prefix line and the prefixed
            # instruction on the next line.  Keep the prefix's address so the
            # instruction size still covers the prefix byte.
            if pend_rva is None:
                pend_rva = va
            pend = (pend + " " + mn).strip() if pend else mn
            continue
        if pend:
            # Merge raw tokens and normalise once, so `rep` still sees the
            # bare `stos` before norm_insn appends the size suffix.
            raw = pend + " " + mn + (" " + ops if ops else "")
            va = pend_rva
            pend_rva = None
            pend = ""
            parts = raw.split(None, 1)
            mn, ops = norm_insn(parts[0], parts[1] if len(parts) > 1 else "")
        else:
            mn, ops = norm_insn(mn, ops)
        yield va - pe.image_base, mn, ops, comment
    if proc is not None:
        proc.wait()
    else:
        stream.close()


# --------------------------------------------------------------------------
# Capstone engine: disassemble only each function's .pdata range.
# This replaces the 1.5 GB llvm-objdump text dump and gives exact instruction
# sizes, which the RIP-relative operand parser needs.
# --------------------------------------------------------------------------
_CAPSTONE = None


def capstone_md():
    global _CAPSTONE
    if _CAPSTONE is None:
        import capstone
        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        md.syntax = capstone.CS_OPT_SYNTAX_INTEL
        _CAPSTONE = md
    return _CAPSTONE


def code_slice(pe, rva, size):
    for _name, va, vs, rp, rs in pe.sections:
        if va <= rva < va + max(vs, rs):
            off = rp + rva - va
            end = min(off + size, rp + rs)
            return pe.d[off:end]
    return b""


def iter_func(pe, fi):
    """Yield (rva, mnemonic, operands, size) for one .pdata function range."""
    b, en, _u = pe.funcs[fi]
    return iter_func_range(pe, b, en)


def iter_func_range(pe, b, en):
    if en <= b:
        return
    code = code_slice(pe, b, en - b)
    md = capstone_md()
    addr = pe.image_base + b
    pos = 0
    while pos < len(code):
        got = False
        for ins in md.disasm(code[pos:], addr + pos):
            got = True
            yield (ins.address - pe.image_base, ins.mnemonic, ins.op_str,
                   ins.size)
            pos = ins.address - addr + ins.size
        if not got:
            pos += 1  # invalid byte: linear sweep continues after it


def direct_call_targets(pe, fi):
    """RVAs of direct `call imm` sites inside one function."""
    out = set()
    for _rva, mn, ops, _sz in iter_func(pe, fi):
        if mn != "call":
            continue
        s = ops.strip()
        if not s or s.startswith(("qword", "dword", "rax", "rcx", "rdx", "r8")):
            continue
        try:
            v = parse_imm(s)
        except ValueError:
            continue
        out.add((v - IMAGE_BASE_DEFAULT) & 0xffffffffffffffff)
    return out


def pass1_capstone(pe, cache=None):
    if cache and os.path.exists(cache):
        try:
            d = json.load(open(cache, encoding="utf-8"))
            if (d.get("engine") == "capstone"
                    and d.get("v") == 2
                    and d.get("exe_size") == os.path.getsize(pe.path)
                    and d.get("exe_mtime") == int(os.path.getmtime(pe.path))):
                print("scan cache hit:", cache)
                return d["masks"], {k: int(v) for k, v in d["mn_id"].items()}, d["flags"], d["seen"]
        except Exception as e:
            print("scan cache ignored:", e)
    masks = [0] * len(pe.funcs)
    mn_id = {}
    flags = [0] * len(pe.funcs)
    seen = [False] * len(pe.funcs)
    for fi in range(len(pe.funcs)):
        m = 0
        for _rva, mn, ops, _sz in iter_func(pe, fi):
            if mn.startswith("lock "):
                # Single-threaded runtime: the atomic prefix is a no-op, but
                # the underlying mnemonic (cmpxchg/xadd/add/dec) must be
                # translated. The scan mask uses the stripped name.
                mn = mn[5:]
            i = mn_id.get(mn)
            if i is None:
                i = len(mn_id)
                mn_id[mn] = i
            m |= 1 << i
            seen[fi] = True
            if "fs:" in ops or "gs:" in ops:
                flags[fi] |= 2
        masks[fi] = m
        if (fi & 0x3fff) == 0:
            print("  scan %d/%d" % (fi, len(pe.funcs)), flush=True)
    if cache:
        try:
            json.dump({"engine": "capstone",
                       "v": 2,
                       "exe_size": os.path.getsize(pe.path),
                       "exe_mtime": int(os.path.getmtime(pe.path)),
                       "masks": masks, "mn_id": mn_id,
                       "flags": flags, "seen": seen},
                      open(cache, "w", encoding="utf-8"))
            print("scan cache written:", cache)
        except Exception as e:
            print("scan cache write failed:", e)
    return masks, mn_id, flags, seen


def pass2_capstone(pe, selected):
    out = {}
    for fi in selected:
        try:
            insns = []
            for rva, mn, ops, size in iter_func(pe, fi):
                insns.append(Insn(rva, size, mn.lower(), ops, ops, ""))
            for ins in insns:
                parts = split_ops(ins.text)
                ins.ops = [parse_operand(p, None, ins.comment, ins.rva, ins.size)
                           for p in parts]
        except Exception as e:
            # One undecodable operand must not kill the whole chunk. The
            # function is left out and counted as a failure later.
            print("  parse error at 0x%x: %s" % (pe.funcs[fi][0], e))
            continue
        out[fi] = insns
    return out


def pass1(pe, cache=None):
    if cache and os.path.exists(cache):
        try:
            d = json.load(open(cache, encoding="utf-8"))
            if d.get("exe_size") == os.path.getsize(pe.path) and d.get("exe_mtime") == int(os.path.getmtime(pe.path)):
                print("scan cache hit:", cache)
                return d["masks"], {k: int(v) for k, v in d["mn_id"].items()}, d["flags"], d["seen"]
        except Exception as e:
            print("scan cache ignored:", e)
    masks = [0] * len(pe.funcs)
    mn_id = {}
    flags = [0] * len(pe.funcs)  # bit0 lock, bit1 tls
    seen = [False] * len(pe.funcs)
    fi = 0
    nf = len(pe.funcs)
    for rva, mn, ops, _c in iter_disasm(pe):
        while fi < nf and rva >= pe.funcs[fi][1]:
            fi += 1
        if fi >= nf:
            break
        if rva < pe.funcs[fi][0]:
            continue
        i = mn_id.get(mn)
        if i is None:
            i = len(mn_id)
            mn_id[mn] = i
        masks[fi] |= 1 << i
        seen[fi] = True
        if mn in ("lock", "cmpxchg", "xadd"):
            flags[fi] |= 1
        if "fs:" in ops or "gs:" in ops:
            flags[fi] |= 2
    if cache:
        try:
            json.dump({"exe_size": os.path.getsize(pe.path),
                       "exe_mtime": int(os.path.getmtime(pe.path)),
                       "masks": masks, "mn_id": mn_id,
                       "flags": flags, "seen": seen},
                      open(cache, "w", encoding="utf-8"))
            print("scan cache written:", cache)
        except Exception as e:
            print("scan cache write failed:", e)
    return masks, mn_id, flags, seen


def pass2(pe, selected):
    """Return dict fi -> list[Insn] for selected function indices."""
    out = {fi: [] for fi in selected}
    cur = -1
    pending = []  # instructions of current function
    cur_fi = -1
    fi = 0
    nf = len(pe.funcs)

    def flush():
        nonlocal pending, cur_fi
        if cur_fi in out and pending:
            # fill sizes
            for k in range(len(pending) - 1):
                pending[k].size = pending[k + 1].rva - pending[k].rva
            b, en, _u = pe.funcs[cur_fi]
            pending[-1].size = en - pending[-1].rva
            out[cur_fi] = pending
        pending = []
        cur_fi = -1

    for rva, mn, ops, comment in iter_disasm(pe):
        while fi < nf and rva >= pe.funcs[fi][1]:
            fi += 1
        if fi >= nf:
            break
        if rva < pe.funcs[fi][0]:
            continue
        if fi != cur_fi:
            flush()
            cur_fi = fi
        if fi not in out:
            continue
        # split operands later; keep raw text for now
        pending.append(Insn(rva, 0, mn, ops, ops, comment))
    flush()
    # parse operands with known sizes
    for fi, insns in out.items():
        for ins in insns:
            parts = split_ops(ins.text)
            parsed = []
            for p in parts:
                try:
                    parsed.append(parse_operand(p, None, ins.comment, ins.rva, ins.size))
                except ValueError as e:
                    raise ValueError("%s (insn %s %r at 0x%x)" % (e, ins.mn, ins.text, ins.rva))
            ins.ops = parsed
    return out


def split_ops(s):
    if not s:
        return []
    return [p.strip() for p in s.split(",")]


# --------------------------------------------------------------------------
# Emission
# --------------------------------------------------------------------------
CC = {
    "e": "c->zf", "z": "c->zf", "ne": "!c->zf", "nz": "!c->zf",
    "l": "c->sf != c->of", "le": "c->zf || (c->sf != c->of)",
    "g": "!c->zf && (c->sf == c->of)", "ge": "c->sf == c->of",
    "b": "c->cf", "c": "c->cf", "be": "c->cf || c->zf", "na": "c->cf || c->zf",
    "a": "!c->cf && !c->zf", "ae": "!c->cf", "nb": "!c->cf", "nc": "!c->cf",
    "s": "c->sf", "ns": "!c->sf", "o": "c->of", "no": "!c->of",
    "p": "c->pf", "np": "!c->pf", "pe": "c->pf", "po": "!c->pf",
}


class Unsupported(Exception):
    pass


_WRITE_MN = set("""mov movabs movzx movsx movsxd lea add sub and or xor adc sbb
    inc dec neg not shl sal shr sar rol ror imul mul mulx div idiv xchg
    cmpxchg xadd bswap pop setz setnz sete setne setl setle setg setge setb
    setbe seta setae sets setns seto setno setp setnp
    andn bextr blsr blsi bzhi shlx shrx sarx rorx lzcnt tzcnt popcnt
    cdqe cwde cbw cdq cqo cwd bts btr btc""".split())


def insn_writes(ins, reg):
    """Conservative: may this instruction write architectural register reg?

    Only used to bound a backward constant search, so a false negative just
    loses a jump-table case; it can never mis-dispatch.
    """
    mn = ins.mn
    if mn in ("cpuid", "xgetbv"):
        return reg in (0, 1, 2, 3)
    if mn in ("mul", "div", "idiv"):
        return reg in (0, 2)
    if mn in ("cdq", "cqo", "cwd"):
        return reg == 2
    if mn in ("stosb", "stosw", "stosd", "stosq"):
        return reg == 7
    if mn in ("movsb", "movsw", "movsq"):
        return reg in (6, 7)
    if mn in ("push", "pop", "call", "ret", "leave"):
        if reg == 4:
            return True
    if mn.startswith("set") or mn.startswith("cmov"):
        o = ins.ops[0] if ins.ops else None
        return o is not None and o.kind == "reg" and o.reg == reg
    if mn in _WRITE_MN:
        o = ins.ops[0] if ins.ops else None
        return o is not None and o.kind == "reg" and o.reg == reg
    return False


class Emitter:
    def __init__(self, fi, insns, pe, selected_rvas, imports=None, thunks=None):
        self.fi = fi
        self.insns = insns
        self.pe = pe
        self.selected = selected_rvas
        self.imports = imports or {}
        self.thunks = thunks or {}
        self.lines = []
        self.tmp = 0
        self.direct_labels = set()
        self.insn_rvas = {ins.rva for ins in insns}
        for ins in insns:
            if ins.mn.startswith("j") and ins.mn != "jmp":
                if ins.ops and ins.ops[0].kind == "imm":
                    t = (ins.ops[0].imm - IMAGE_BASE_DEFAULT) & 0xffffffffffffffff
                    if t in self.insn_rvas:
                        self.direct_labels.add(t)
            elif ins.mn == "jmp":
                if ins.ops and ins.ops[0].kind == "imm":
                    t = (ins.ops[0].imm - IMAGE_BASE_DEFAULT) & 0xffffffffffffffff
                    if t in self.insn_rvas:
                        self.direct_labels.add(t)
        self.labels = set(self.direct_labels)
        if not hasattr(pe, "start_set"):
            pe.start_set = set(pe.starts)
        self.jt = {}
        self._find_jump_tables()
        for cases in self.jt.values():
            for t in cases:
                if t in self.insn_rvas:
                    self.labels.add(t)

    # ---- jump tables -----------------------------------------------------
    # MSVC compiles a dense switch to
    #     movsxd rD, dword ptr [rB + rI*4]
    #     add    rD, rB
    #     jmp    rD
    # with 32-bit offsets relative to rB. The generic indirect dispatcher
    # cannot enter the middle of a function, so the table is resolved here
    # into a switch over the function's own labels. Each emitted case names
    # the exact address it jumps to, so an over-wide table can only add a
    # case that is still the right destination for that value; an
    # under-resolved table falls back to xr_indirect exactly as before.
    def _bases_for(self, reg):
        """Every constant address loaded into reg anywhere in this function.

        Proving which load reaches the dispatch would need full data flow.
        Unioning the candidate tables is sound instead: a case is emitted as
        `case X: goto L_X`, so a spurious table can only add a case that is
        still the correct destination for that exact value, and a missing
        table falls back to xr_indirect.
        """
        cache = getattr(self, "_base_cache", None)
        if cache is None:
            cache = self._base_cache = {}
        if reg in cache:
            return cache[reg]
        out, seen = [], set()
        for ins in self.insns:
            mn = ins.mn
            v = None
            if mn == "lea" and len(ins.ops) == 2:
                d, s = ins.ops
                if d is not None and s is not None and d.kind == "reg" \
                        and d.reg == reg and s.kind == "mem" and s.rip \
                        and s.base < 0 and s.index < 0:
                    v = s.rip_target
            elif mn in ("mov", "movabs") and len(ins.ops) == 2:
                d, s = ins.ops
                if d is not None and s is not None and d.kind == "reg" \
                        and d.reg == reg and s.kind == "imm":
                    v = s.imm & ((1 << (8 * (d.size or 8))) - 1)
            if v is not None and v not in seen:
                seen.add(v)
                out.append(v)
        cache[reg] = out
        return out

    def _read_jump_table(self, base, disp):
        off = self.pe.rva2off((base + disp) & 0xffffffffffffffff)
        if off is None:
            return None
        d = self.pe.d
        out = []
        seen = set()
        for k in range(2048):
            o = off + k * 4
            if o + 4 > len(d):
                break
            tgt = (base + struct.unpack_from("<i", d, o)[0]) & 0xffffffffffffffff
            if tgt in self.insn_rvas or tgt in self.pe.start_set:
                if tgt not in seen:
                    seen.add(tgt)
                    out.append(tgt)
            else:
                break
        return out

    def _find_jump_tables(self):
        ins = self.insns
        n = len(ins)
        skip = ("nop", "endbr64", "pause")
        for i in range(n - 2):
            a = ins[i]
            if a.mn != "movsxd" or len(a.ops) != 2:
                continue
            dst, mem = a.ops
            if dst is None or mem is None or dst.kind != "reg" or mem.kind != "mem":
                continue
            if mem.index < 0 or mem.scale != 4 or mem.base < 0 or mem.seg:
                continue
            j = i + 1
            while j < n and ins[j].mn in skip:
                j += 1
            if j + 1 >= n:
                continue
            b = ins[j]
            if b.mn != "add" or len(b.ops) != 2:
                continue
            if b.ops[0] is None or b.ops[1] is None:
                continue
            if b.ops[0].kind != "reg" or b.ops[0].reg != dst.reg:
                continue
            if b.ops[1].kind != "reg" or b.ops[1].reg != mem.base:
                continue
            k = j + 1
            while k < n and ins[k].mn in skip:
                k += 1
            if k >= n:
                continue
            c = ins[k]
            if c.mn != "jmp" or len(c.ops) != 1 or c.ops[0] is None:
                continue
            if c.ops[0].kind != "reg" or c.ops[0].reg != dst.reg:
                continue
            cases = []
            seen = set()
            for base in self._bases_for(mem.base):
                for tg in self._read_jump_table(base, mem.disp) or ():
                    if tg not in seen:
                        seen.add(tg)
                        cases.append(tg)
            if cases:
                self.jt[c.rva] = cases

    def emit(self, s):
        self.lines.append("    " + s)

    def newtmp(self, typ="uint64_t"):
        self.tmp += 1
        return "t%d" % self.tmp, typ

    def ea(self, op):
        if op.kind != "mem":
            raise Unsupported("ea on non-mem")
        parts = []
        if op.seg in ("gs:", "fs:"):
            # Windows x64 keeps the TEB behind gs:. The harness lays a
            # synthetic TEB in the image pad; offsets inside it are the
            # real ones (gs:[0x58] = ThreadLocalStoragePointer).
            parts.append("c->teb")
        if op.base >= 0:
            parts.append("c->r[%d]" % op.base)
        if op.index >= 0:
            parts.append("c->r[%d]*%d" % (op.index, op.scale))
        if op.rip:
            parts.append("0x%xULL" % op.rip_target)
        elif op.disp:
            parts.append("0x%xULL" % (op.disp & 0xffffffffffffffff))
        return " + ".join(parts) if parts else "0"

    def rd(self, op):
        if op.kind == "reg":
            if op.high:
                return "((xr_get(c, %d, 2) >> 8) & 0xff)" % op.reg
            return "xr_get(c, %d, %d)" % (op.reg, op.size)
        if op.kind == "mem":
            return "xr_rd(c, %s, %d)" % (self.ea(op), op.size)
        if op.kind == "imm":
            return "0x%xULL" % (op.imm & 0xffffffffffffffff)
        raise Unsupported("rd %s" % op.kind)

    def wr(self, op, val):
        if op.kind == "reg":
            if op.high:
                self.emit("xr_set(c, %d, 2, (xr_get(c, %d, 2) & 0xffULL) | (((%s) & 0xffULL) << 8));"
                          % (op.reg, op.reg, val))
            else:
                self.emit("xr_set(c, %d, %d, %s);" % (op.reg, op.size, val))
        elif op.kind == "mem":
            self.emit("xr_wr(c, %s, %s, %d);" % (self.ea(op), val, op.size))
        else:
            raise Unsupported("wr %s" % op.kind)

    def vec_src(self, op, width):
        if op.kind == "vreg":
            return "&c->v[%d]" % op.reg
        if op.kind == "mem":
            t, _ = self.newtmp("vec256")
            self.emit("vec256 %s;" % t)
            self.emit("xr_vload(c, &%s, %s, %d);" % (t, self.ea(op), width))
            return "&%s" % t
        raise Unsupported("vec src %s" % op.kind)

    def vec_dst(self, op, width):
        if op.kind == "vreg":
            return "&c->v[%d]" % op.reg, None
        if op.kind == "mem":
            t, _ = self.newtmp("vec256")
            self.emit("vec256 %s;" % t)
            ea = self.ea(op)
            return "&%s" % t, "xr_vstore(c, &%s, %s, %d);" % (t, ea, width)
        raise Unsupported("vec dst %s" % op.kind)

    def zero_upper(self, op, width):
        if op.kind == "vreg" and width == 16:
            self.emit("xr_vzero_upper(&c->v[%d]);" % op.reg)

    def width_of(self, ops):
        for op in ops:
            if op is None:
                continue
            if op.kind == "vreg":
                return op.size
            if op.kind == "mem" and op.size in (16, 32):
                return op.size
        return 16

    def emit_insn(self, ins):
        mn = ins.mn
        ops = ins.ops
        if mn.startswith("lock "):
            mn = mn[5:]
            ins.mn = mn
        if mn in ("nop", "endbr64", "pause", "int3"):
            return
        if mn == "ret":
            self.emit("xr_shadow_pop(c);")
            self.emit("return;")
            return
        if mn == "leave":
            self.emit("c->r[4] = c->r[5];")
            self.emit("c->r[5] = xr_rd(c, c->r[4], 8);")
            self.emit("c->r[4] += 8;")
            return
        if mn in ("mov", "movabs"):
            self.emit_mov(ins)
            return
        if mn in ("movzx", "movsx", "movsxd"):
            self.emit_movx(ins)
            return
        if mn == "lea":
            self.emit("xr_set(c, %d, %d, %s);" % (ops[0].reg, ops[0].size, self.ea(ops[1])))
            return
        if mn in ("add", "sub", "and", "or", "xor", "cmp", "test", "sbb", "adc"):
            self.emit_alu(ins)
            return
        if mn == "cmpxchg":
            self.emit_cmpxchg(ins)
            return
        if mn == "xadd":
            self.emit_xadd(ins)
            return
        if mn == "cpuid":
            self.emit("xr_cpuid(c);")
            return
        if mn == "xgetbv":
            self.emit("xr_xgetbv(c);")
            return
        if mn == "mulx":
            dst_hi, dst_lo, src = ins.ops
            self.emit("xr_mulx(c, %d, %d, %s);" % (dst_hi.reg, dst_lo.reg, self.rd(src)))
            return
        if mn in ("inc", "dec", "neg", "not"):
            self.emit_unary(ins)
            return
        if mn in ("shl", "sal", "shr", "sar", "rol", "ror"):
            self.emit_shift(ins)
            return
        if mn in ("cdq", "cqo"):
            if mn == "cdq":
                self.emit("c->r[2] = (uint32_t)((int32_t)c->r[0] >> 31);")
            else:
                self.emit("c->r[2] = (uint64_t)((int64_t)c->r[0] >> 63);")
            return
        if mn == "imul":
            self.emit_imul(ins)
            return
        if mn in ("andn", "bextr", "blsr", "blsi", "tzcnt", "lzcnt", "popcnt",
                  "shlx", "shrx", "sarx", "bzhi"):
            self.emit_bmi(ins)
            return
        if mn in ("div", "idiv"):
            self.emit_div(ins)
            return
        if mn == "push":
            self.emit("c->r[4] -= 8;")
            self.emit("xr_wr(c, c->r[4], %s, 8);" % self.rd(ops[0]))
            return
        if mn == "pop":
            self.emit("xr_set(c, %d, %d, xr_rd(c, c->r[4], 8));" % (ops[0].reg, ops[0].size))
            self.emit("c->r[4] += 8;")
            return
        if mn == "call":
            self.emit_call(ins)
            return
        if mn == "rorx":
            dst, src, cnt = ins.ops
            self.emit("xr_set(c, %d, %d, xr_rorx(%s, (unsigned)%s, %d));" % (
                dst.reg, dst.size, self.rd(src), self.rd(cnt), dst.size))
            return
        if mn in ("shld", "shrd"):
            dst, src, cnt = ins.ops
            sz = dst.size if dst.kind != "imm" else src.size
            t, _ = self.newtmp()
            fn = "xr_shld" if mn == "shld" else "xr_shrd"
            self.emit("uint64_t %s = %s(%s, %s, (unsigned)%s, %d);" % (
                t, fn, self.rd(dst), self.rd(src), self.rd(cnt), sz))
            if dst.kind == "reg":
                self.emit("xr_set(c, %d, %d, %s);" % (dst.reg, dst.size, t))
            else:
                self.emit("xr_wr(c, %s, %s, %d);" % (self.ea(dst), t, sz))
            return
        if mn == "movbe":
            dst, src = ins.ops
            sz = dst.size if dst.kind == "mem" else src.size
            if dst.kind == "mem":
                v = self.rd(src)
            else:
                v = self.rd(src)
            self.emit("xr_set(c, %d, %d, xr_bswap_sz(%s, %d));" % (
                dst.reg, dst.size, v, sz) if dst.kind == "reg" else
                "xr_wr(c, %s, xr_bswap_sz(%s, %d), %d);" % (self.ea(dst), v, sz, sz))
            return
        if mn == "mul":
            self.emit("xr_mul_u(c, %s, %d);" % (self.rd(ins.ops[0]), ins.ops[0].size))
            return
        if mn == "cmpxchg16b":
            self.emit("xr_cmpxchg16b(c, %s);" % self.ea(ins.ops[0]))
            return
        if mn == "bsr":
            dst, src = ins.ops
            sz = src.size if src.kind != "vreg" else 4
            self.emit("xr_bsr(c, %d, %d, %s, %d);" % (dst.reg, dst.size, self.rd(src), sz))
            return
        if mn in ("prefetcht0", "prefetcht1", "prefetcht2", "prefetchnta",
                  "prefetchw", "clwb", "mfence", "sfence", "lfence",
                  "monitorx", "mwaitx"):
            return
        if mn == "hlt":
            # Privileged halt: the guest never legitimately executes it, so it
            # terminates the run instead of being silently skipped.
            self.emit("c->halt = 1;")
            return
        if mn.split(" ")[-1] in ("stosb", "stosw", "stosd", "stosq",
                                 "movsb", "movsw", "movsd", "movsq") and (
                mn.split(" ")[-1].startswith("stos") or not ins.ops):
            base = mn.split(" ")[-1]
            rep = 1 if mn.startswith("rep") else 0
            sz = {"b": 1, "w": 2, "d": 4, "s": 4, "q": 8}[base[-1]]
            fn = "xr_stos" if base.startswith("stos") else "xr_movs"
            self.emit("%s(c, %d, %d);" % (fn, sz, rep))
            return
        if mn in ("int", "int3", "ud2"):
            # __fastfail / trap / padding inside a function. The normal path
            # never reaches it; if it does, stop instead of decoding further.
            self.emit("c->halt = 1;")
            self.emit("return;")
            return
        if mn == "jmp":
            self.emit_jmp(ins)
            return
        if mn.startswith("j") and len(mn) > 1:
            self.emit_jcc(ins)
            return
        if mn.startswith("set"):
            self.emit_setcc(ins)
            return
        if mn.startswith("cmov"):
            self.emit_cmov(ins)
            return
        if mn in ("cdqe", "cwde", "cbw", "cwd"):
            self.emit_cvt(ins)
            return
        if mn == "xchg":
            self.emit_xchg(ins)
            return
        if mn == "bswap":
            self.emit_bswap(ins)
            return
        if mn in ("bt", "bts", "btr", "btc"):
            self.emit_bt(ins)
            return
        if mn in VEC_MOVES:
            self.emit_vec_move(ins)
            return
        if mn in VEC_ARITH or mn in LEGACY2:
            self.emit_vec_arith(ins)
            return
        raise Unsupported(mn)

    # ---- integer -------------------------------------------------------
    def emit_mov(self, ins):
        dst, src = ins.ops
        if dst.kind == "mem" and src.kind == "imm":
            self.emit("xr_wr(c, %s, %s, %d);" % (self.ea(dst), self.rd(src), dst.size))
        elif dst.kind == "mem":
            self.emit("xr_wr(c, %s, %s, %d);" % (self.ea(dst), self.rd(src), dst.size))
        else:
            self.emit("xr_set(c, %d, %d, %s);" % (dst.reg, dst.size, self.rd(src)))

    def emit_movx(self, ins):
        dst, src = ins.ops
        ssz = src.size or 4
        if ins.mn == "movsxd":
            val = "(uint64_t)(int64_t)(int32_t)%s" % self.rd(src)
        elif ins.mn == "movzx":
            val = "(uint64_t)(uint%d_t)%s" % (ssz * 8, self.rd(src))
        else:
            val = "(uint64_t)(int64_t)(int%d_t)%s" % (ssz * 8, self.rd(src))
        self.emit("xr_set(c, %d, %d, %s);" % (dst.reg, dst.size, val))

    def emit_alu(self, ins):
        dst, src = ins.ops
        sz = dst.size if dst.kind != "imm" else src.size
        if dst.kind == "reg" and src.kind == "imm":
            a = "xr_get(c, %d, %d)" % (dst.reg, sz)
        else:
            a = self.rd(dst)
        b = self.rd(src)
        t, _ = self.newtmp()
        if ins.mn in ("cmp", "test"):
            self.emit("uint64_t %s = %s;" % (t, a))
            if ins.mn == "cmp":
                self.emit("xr_fsub(c, %s, %s, %d, (%s - %s));" % (t, b, sz, t, b))
            else:
                self.emit("xr_flogic(c, %s & %s, %d);" % (t, b, sz))
            return
        if ins.mn == "sbb":
            self.emit("uint64_t %s = %s;" % (t, a))
            self.emit("uint64_t %s_b = %s;" % (t, b))
            self.emit("uint64_t %s_c = c->cf;" % t)
            self.emit("uint64_t %s_r = (%s - %s_b - %s_c) & xr_mask(%d);" % (t, t, t, t, sz))
            self.emit("xr_fsbb(c, %s, %s_b, %d, %s_r);" % (t, t, sz, t))
            self.wr(dst, "%s_r" % t)
            return
        if ins.mn == "adc":
            self.emit("uint64_t %s = %s;" % (t, a))
            self.emit("uint64_t %s_b = %s;" % (t, b))
            self.emit("uint64_t %s_c = c->cf;" % t)
            self.emit("uint64_t %s_r = (%s + %s_b + %s_c) & xr_mask(%d);" % (t, t, t, t, sz))
            self.emit("xr_fadc(c, %s, %s_b, %d, %s_r);" % (t, t, sz, t))
            self.wr(dst, "%s_r" % t)
            return
        op = {"add": "+", "sub": "-", "and": "&", "or": "|", "xor": "^"}[ins.mn]
        self.emit("uint64_t %s = %s;" % (t, a))
        self.emit("uint64_t %s_r = (%s %s %s) & xr_mask(%d);" % (t, t, op, b, sz))
        if ins.mn == "add":
            self.emit("xr_fadd(c, %s, %s, %d, %s_r);" % (t, b, sz, t))
        elif ins.mn == "sub":
            self.emit("xr_fsub(c, %s, %s, %d, %s_r);" % (t, b, sz, t))
        else:
            self.emit("xr_flogic(c, %s_r, %d);" % (t, sz))
        self.wr(dst, "%s_r" % t)

    def emit_unary(self, ins):
        dst = ins.ops[0]
        sz = dst.size
        a = self.rd(dst)
        t, _ = self.newtmp()
        self.emit("uint64_t %s = %s;" % (t, a))
        if ins.mn == "inc":
            self.wr(dst, "xr_inc(c, %s, %d)" % (t, sz))
        elif ins.mn == "dec":
            self.wr(dst, "xr_dec(c, %s, %d)" % (t, sz))
        elif ins.mn == "neg":
            self.emit("xr_fsub(c, 0, %s, %d, (0 - %s) & xr_mask(%d));" % (t, sz, t, sz))
            self.wr(dst, "(0 - %s) & xr_mask(%d)" % (t, sz))
        else:  # not
            self.wr(dst, "(~%s) & xr_mask(%d)" % (t, sz))

    def emit_shift(self, ins):
        if len(ins.ops) == 2:
            dst, src = ins.ops
            cnt = self.rd(src)
        else:
            # D1 /4../7: shift by one, objdump prints "shr eax" with no count
            dst = ins.ops[0]
            cnt = "1"
        sz = dst.size
        a = self.rd(dst)
        t, _ = self.newtmp()
        self.emit("uint64_t %s = %s;" % (t, a))
        fn = {"shl": "xr_shl", "sal": "xr_shl", "shr": "xr_shr", "sar": "xr_sar",
              "rol": "xr_rol", "ror": "xr_ror"}[ins.mn]
        self.wr(dst, "%s(c, %s, (unsigned)(%s), %d)" % (fn, t, cnt, sz))

    def emit_imul(self, ins):
        if len(ins.ops) == 1:
            op = ins.ops[0]
            self.emit("xr_imul1(c, %s, %d);" % (self.rd(op), op.size))
        elif len(ins.ops) == 2:
            dst, src = ins.ops
            sz = dst.size
            self.emit("xr_set(c, %d, %d, xr_imul(c, %s, %s, %d));" % (
                dst.reg, sz, self.rd(dst), self.rd(src), sz))
        elif len(ins.ops) == 3:
            dst, src, imm = ins.ops
            sz = dst.size
            self.emit("xr_set(c, %d, %d, xr_imul(c, %s, %s, %d));" % (
                dst.reg, sz, self.rd(src), self.rd(imm), sz))
        else:
            raise Unsupported("imul arity")

    def emit_bmi(self, ins):
        mn = ins.mn
        if mn == "andn":
            dst, a, b = ins.ops
            sz = dst.size
            self.emit("xr_set(c, %d, %d, xr_andn(c, %s, %s, %d));" % (
                dst.reg, sz, self.rd(a), self.rd(b), sz))
        elif mn == "bextr":
            dst, src, ctrl = ins.ops
            sz = dst.size
            self.emit("xr_set(c, %d, %d, xr_bextr(c, %s, %s, %d));" % (
                dst.reg, sz, self.rd(src), self.rd(ctrl), sz))
        elif mn in ("blsr", "blsi", "tzcnt", "lzcnt", "popcnt"):
            dst, src = ins.ops
            sz = dst.size
            fn = {"blsr": "xr_blsr", "blsi": "xr_blsi", "tzcnt": "xr_tzcnt",
                  "lzcnt": "xr_lzcnt", "popcnt": "xr_popcnt"}[mn]
            self.emit("xr_set(c, %d, %d, %s(c, %s, %d));" % (
                dst.reg, sz, fn, self.rd(src), sz))
        elif mn in ("shlx", "shrx", "sarx"):
            dst, src, cnt = ins.ops
            sz = dst.size
            fn = {"shlx": "xr_shlx", "shrx": "xr_shrx", "sarx": "xr_sarx"}[mn]
            self.emit("xr_set(c, %d, %d, %s(%s, %s, %d));" % (
                dst.reg, sz, fn, self.rd(src), self.rd(cnt), sz))
        elif mn == "bzhi":
            dst, src, cnt = ins.ops
            sz = dst.size
            self.emit("xr_set(c, %d, %d, xr_bzhi(%s, %s, %d));" % (
                dst.reg, sz, self.rd(src), self.rd(cnt), sz))
        else:
            raise Unsupported("bmi " + mn)

    def emit_div(self, ins):
        op = ins.ops[0]
        sz = op.size
        if sz not in (1, 2, 4, 8):
            raise Unsupported("div size %d" % sz)
        self.emit("xr_div(c, %s, %d, %d);" % (
            self.rd(op), sz, 1 if ins.mn == "idiv" else 0))

    def emit_call(self, ins):
        op = ins.ops[0]
        ret = ins.rva + ins.size
        # A call through the import table reads a Windows pointer that no
        # loader has filled here. The IAT census maps that slot RVA to a native
        # shim, so the call becomes a direct C call and the emulated stack is
        # left untouched (the shim returns like a normal call would).
        if op.kind == "mem" and op.rip:
            if op.rip_target in self.imports:
                self.emit("c->rip = 0x%xULL;" % ins.rva)
                self.emit("xr_shadow_push(c, 0x%xULL);" % ret)
                self.emit("imp_%x(c);" % op.rip_target)
                self.emit("if (c->halt) return;")
                self.emit("xr_shadow_pop(c);")
                return
        if op.kind != "imm":
            t, _ = self.newtmp()
            self.emit("uint64_t %s = %s;" % (t, self.rd(op)))
            self.emit("c->r[4] -= 8;")
            self.emit("xr_wr(c, c->r[4], 0x%xULL, 8);" % ret)
            self.emit("xr_shadow_push(c, 0x%xULL);" % ret)
            self.emit("if (!xr_indirect(c, %s)) return;" % t)
            self.emit("if (c->halt) return;")
            self.emit("c->r[4] += 8;")
            return
        target = (op.imm - IMAGE_BASE_DEFAULT) & 0xffffffffffffffff
        if target in self.thunks:
            self.emit("c->rip = 0x%xULL;" % ins.rva)
            self.emit("xr_shadow_push(c, 0x%xULL);" % ret)
            self.emit("imp_%x(c);" % self.thunks[target])
            self.emit("if (c->halt) return;")
            self.emit("xr_shadow_pop(c);")
            return
        self.emit("c->r[4] -= 8;")
        self.emit("xr_wr(c, c->r[4], 0x%xULL, 8);" % ret)
        self.emit("xr_shadow_push(c, 0x%xULL);" % ret)
        if target in self.selected:
            self.emit("f_%x(c);" % target)
            self.emit("if (c->halt) return;")
        else:
            # Unknown at translation time, but another translation unit may
            # provide it (incremental TU). Resolve through the dispatch tables
            # and keep the continuation code reachable.
            self.emit("if (!xr_indirect(c, 0x%xULL)) return;" % target)
        self.emit("c->r[4] += 8;")

    def emit_jmp(self, ins):
        op = ins.ops[0]
        if ins.rva in self.jt:
            t, _ = self.newtmp()
            self.emit("uint64_t %s = %s;" % (t, self.rd(op)))
            self.emit("switch (%s) {" % t)
            for tg in self.jt[ins.rva]:
                if tg in self.labels:
                    self.emit("case 0x%xULL: goto L_%x;" % (tg, tg))
                elif tg in self.selected:
                    self.emit("case 0x%xULL: f_%x(c); return;" % (tg, tg))
                else:
                    self.emit("case 0x%xULL: if (!xr_indirect(c, 0x%xULL)) return; return;"
                              % (tg, tg))
            self.emit("default: xr_indirect(c, %s); return;" % t)
            self.emit("}")
            self.emit("return;")
            return
        if op.kind == "mem" and op.rip and op.rip_target in self.imports:
            self.emit("c->rip = 0x%xULL;" % ins.rva)
            self.emit("xr_shadow_push(c, 0x%xULL);" % ins.rva)
            self.emit("imp_%x(c);" % op.rip_target)
            self.emit("if (c->halt) return;")
            self.emit("xr_shadow_pop(c);")
            self.emit("return;")
            return
        if op.kind != "imm":
            t, _ = self.newtmp()
            self.emit("uint64_t %s = %s;" % (t, self.rd(op)))
            self.emit("xr_indirect(c, %s);" % t)
            self.emit("return;")
            return
        target = (op.imm - IMAGE_BASE_DEFAULT) & 0xffffffffffffffff
        if target in self.thunks:
            self.emit("c->rip = 0x%xULL;" % ins.rva)
            self.emit("xr_shadow_push(c, 0x%xULL);" % ins.rva)
            self.emit("imp_%x(c);" % self.thunks[target])
            self.emit("if (c->halt) return;")
            self.emit("xr_shadow_pop(c);")
            self.emit("return;")
            return
        if target in self.labels:
            self.emit("goto L_%x;" % target)
        elif target in self.selected:
            self.emit("f_%x(c);" % target)
            self.emit("return;")
        else:
            self.emit("if (!xr_indirect(c, 0x%xULL)) return;" % target)
            self.emit("return;")

    def emit_jcc(self, ins):
        mn = ins.mn[1:]
        cond = CC.get(mn)
        if cond is None:
            raise Unsupported("cc %s" % mn)
        op = ins.ops[0]
        if op.kind != "imm":
            raise Unsupported("indirect jcc")
        target = (op.imm - IMAGE_BASE_DEFAULT) & 0xffffffffffffffff
        if target in self.labels:
            self.emit("if (%s) goto L_%x;" % (cond, target))
        elif target in self.selected:
            self.emit("if (%s) { f_%x(c); return; }" % (cond, target))
        else:
            self.emit("if (%s) { xr_indirect(c, 0x%xULL); return; }" % (cond, target))

    def emit_setcc(self, ins):
        mn = ins.mn[3:]
        cond = CC.get(mn)
        if cond is None:
            raise Unsupported("setcc %s" % mn)
        dst = ins.ops[0]
        self.emit("xr_set(c, %d, 1, (%s) ? 1 : 0);" % (dst.reg, cond))

    def emit_cmov(self, ins):
        mn = ins.mn[4:]
        cond = CC.get(mn)
        if cond is None:
            raise Unsupported("cmov %s" % mn)
        dst, src = ins.ops
        self.emit("if (%s) xr_set(c, %d, %d, %s);" % (cond, dst.reg, dst.size, self.rd(src)))

    def emit_cvt(self, ins):
        if ins.mn == "cdqe":
            self.emit("c->r[0] = (uint64_t)(int64_t)(int32_t)c->r[0];")
        elif ins.mn == "cwde":
            self.emit("c->r[0] = (uint32_t)(int32_t)(int16_t)c->r[0];")
        elif ins.mn == "cwd":
            # AX sign-extended into DX:AX.
            self.emit("xr_set(c, 2, 2, (c->r[0] & 0x8000) ? 0xffff : 0);")
        else:
            self.emit("c->r[0] = (c->r[0] & ~0xffffULL) | (uint16_t)(int16_t)(int8_t)c->r[0];")

    def emit_xchg(self, ins):
        a, b = ins.ops
        if a.kind == "reg" and b.kind == "reg":
            t, _ = self.newtmp()
            self.emit("uint64_t %s = %s;" % (t, self.rd(a)))
            self.emit("xr_set(c, %d, %d, %s);" % (a.reg, a.size, self.rd(b)))
            self.emit("xr_set(c, %d, %d, %s);" % (b.reg, b.size, t))
            return
        if a.kind == "mem" and b.kind == "reg":
            mem, reg = a, b
        elif a.kind == "reg" and b.kind == "mem":
            mem, reg = b, a
        else:
            raise Unsupported("xchg mem")
        if reg.high:
            raise Unsupported("xchg high")
        sz = mem.size or reg.size
        t, _ = self.newtmp()
        self.emit("uint64_t %s = xr_rd(c, %s, %d);" % (t, self.ea(mem), sz))
        self.emit("xr_wr(c, %s, xr_get(c, %d, %d), %d);"
                  % (self.ea(mem), reg.reg, reg.size, sz))
        self.emit("xr_set(c, %d, %d, %s);" % (reg.reg, reg.size, t))

    def emit_cmpxchg(self, ins):
        dst, src = ins.ops
        sz = dst.size or src.size
        old = self.newtmp()[0]
        new = self.newtmp()[0]
        acc = self.newtmp()[0]
        res = self.newtmp()[0]
        self.emit("uint64_t %s = %s;" % (old, self.rd(dst)))
        self.emit("uint64_t %s = %s;" % (new, self.rd(src)))
        self.emit("uint64_t %s = xr_get(c, 0, %d);" % (acc, sz))
        self.emit("uint64_t %s = (%s - %s) & xr_mask(%d);" % (res, acc, old, sz))
        self.emit("xr_fsub(c, %s, %s, %d, %s);" % (acc, old, sz, res))
        # ZF from the comparison; on equality the payload is written.
        self.emit("if (c->zf) {")
        self.wr(dst, new)
        self.emit("} else { xr_set(c, 0, %d, %s); }" % (sz, old))

    def emit_xadd(self, ins):
        dst, src = ins.ops
        sz = dst.size or src.size
        old = self.newtmp()[0]
        val = self.newtmp()[0]
        total = self.newtmp()[0]
        self.emit("uint64_t %s = %s;" % (old, self.rd(dst)))
        self.emit("uint64_t %s = %s;" % (val, self.rd(src)))
        self.emit("uint64_t %s = (%s + %s) & xr_mask(%d);" % (total, old, val, sz))
        self.emit("xr_fadd(c, %s, %s, %d, %s);" % (old, val, sz, total))
        self.wr(src, old)
        self.wr(dst, total)

    def emit_bswap(self, ins):
        dst = ins.ops[0]
        if dst.size == 8:
            self.emit("xr_set(c, %d, 8, __builtin_bswap64(xr_get(c, %d, 8)));" % (dst.reg, dst.reg))
        else:
            self.emit("xr_set(c, %d, 4, __builtin_bswap32((uint32_t)xr_get(c, %d, 4)));" % (dst.reg, dst.reg))

    def emit_bt(self, ins):
        dst, src = ins.ops
        if dst.kind == "mem":
            sz = dst.size
            bits = sz * 8
            ea = self.ea(dst)
            if src.kind == "imm":
                off = (src.imm // bits) * sz
                bit = src.imm % bits
                if off:
                    ea = "(%s) + %d" % (ea, off)
                t, _ = self.newtmp()
                self.emit("uint64_t %s = xr_rd(c, %s, %d);" % (t, ea, sz))
                self.emit("c->cf = (uint8_t)((%s >> %d) & 1);" % (t, bit))
                if ins.mn == "bts":
                    self.emit("xr_wr(c, %s, %s | 0x%xULL, %d);" % (ea, t, 1 << bit, sz))
                elif ins.mn == "btr":
                    self.emit("xr_wr(c, %s, %s & ~0x%xULL, %d);" % (ea, t, 1 << bit, sz))
                elif ins.mn == "btc":
                    self.emit("xr_wr(c, %s, %s ^ 0x%xULL, %d);" % (ea, t, 1 << bit, sz))
            else:
                t, _ = self.newtmp()
                self.emit("uint64_t %s = %s;" % (t, self.rd(src)))
                self.emit("uint64_t %s_a = (%s) + ((%s >> %d) * %d);"
                          % (t, ea, t, {8: 3, 16: 4, 32: 5, 64: 6}[bits], sz))
                self.emit("uint64_t %s_v = xr_rd(c, %s_a, %d);" % (t, t, sz))
                self.emit("unsigned %s_b = (unsigned)(%s) & %d;" % (t, t, bits - 1))
                self.emit("c->cf = (uint8_t)((%s_v >> %s_b) & 1);" % (t, t))
                if ins.mn == "bts":
                    self.emit("xr_wr(c, %s_a, %s_v | (1ULL << %s_b), %d);" % (t, t, t, sz))
                elif ins.mn == "btr":
                    self.emit("xr_wr(c, %s_a, %s_v & ~(1ULL << %s_b), %d);" % (t, t, t, sz))
                elif ins.mn == "btc":
                    self.emit("xr_wr(c, %s_a, %s_v ^ (1ULL << %s_b), %d);" % (t, t, t, sz))
            return
        sz = dst.size
        bits = sz * 8
        t, _ = self.newtmp()
        self.emit("uint64_t %s = (unsigned)(%s) & %d;" % (t, self.rd(src), bits - 1))
        self.emit("c->cf = (uint8_t)((xr_get(c, %d, %d) >> %s) & 1);" % (dst.reg, sz, t))
        if ins.mn == "bts":
            self.emit("xr_set(c, %d, %d, xr_get(c, %d, %d) | (1ULL << %s));" % (dst.reg, sz, dst.reg, sz, t))
        elif ins.mn == "btr":
            self.emit("xr_set(c, %d, %d, xr_get(c, %d, %d) & ~(1ULL << %s));" % (dst.reg, sz, dst.reg, sz, t))
        elif ins.mn == "btc":
            self.emit("xr_set(c, %d, %d, xr_get(c, %d, %d) ^ (1ULL << %s));" % (dst.reg, sz, dst.reg, sz, t))

    # ---- vector --------------------------------------------------------
    def emit_vec_move(self, ins):
        mn = ins.mn
        if mn == "vzeroupper":
            self.emit("xr_vzeroupper(c);")
            return
        if mn == "vldmxcsr":
            return  # MXCSR has no meaning in the portable runtime
        if mn == "vstmxcsr":
            self.emit("xr_wr(c, %s, 0x1f80, 4);" % self.ea(ins.ops[0]))
            return
        if mn in ("vmovd", "vmovq", "movd", "movq"):
            dst, src = ins.ops
            n = 4 if mn in ("vmovd", "movd") else 8
            if dst.kind == "vreg" and src.kind == "reg":
                self.emit("xr_vzero(&c->v[%d]);" % dst.reg)
                if n == 4:
                    self.emit("xr_vput32(&c->v[%d], 0, (uint32_t)%s);" % (dst.reg, self.rd(src)))
                else:
                    self.emit("xr_vput64(&c->v[%d], 0, %s);" % (dst.reg, self.rd(src)))
            elif dst.kind == "vreg" and src.kind == "vreg":
                self.emit("xr_vzero(&c->v[%d]);" % dst.reg)
                if n == 4:
                    self.emit("xr_vput32(&c->v[%d], 0, xr_vget32(&c->v[%d], 0));" % (dst.reg, src.reg))
                else:
                    self.emit("xr_vput64(&c->v[%d], 0, xr_vget64(&c->v[%d], 0));" % (dst.reg, src.reg))
            elif dst.kind == "vreg" and src.kind == "mem":
                self.emit("xr_vzero(&c->v[%d]);" % dst.reg)
                self.emit("xr_vload(c, &c->v[%d], %s, %d);" % (dst.reg, self.ea(src), n))
            elif dst.kind == "reg" and src.kind == "vreg":
                self.emit("xr_set(c, %d, %d, (uint64_t)xr_vget%d(&c->v[%d], 0));" % (
                    dst.reg, dst.size, 32 if n == 4 else 64, src.reg))
            elif dst.kind == "mem" and src.kind == "vreg":
                self.emit("xr_vstore(c, &c->v[%d], %s, %d);" % (src.reg, self.ea(dst), n))
            elif dst.kind == "mem" and src.kind == "reg":
                self.emit("xr_wr(c, %s, %s, %d);" % (self.ea(dst), self.rd(src), n))
            else:
                raise Unsupported("vmovd form")
            return
        if mn in ("movss", "movsd"):
            # legacy form: reg-reg keeps the upper half of the destination,
            # a memory source zeroes it.
            n = 4 if mn == "movss" else 8
            dst, src = ins.ops
            if dst.kind == "vreg" and src.kind == "mem":
                self.emit("xr_vzero(&c->v[%d]);" % dst.reg)
                self.emit("xr_vload(c, &c->v[%d], %s, %d);" % (dst.reg, self.ea(src), n))
            elif dst.kind == "vreg" and src.kind == "vreg":
                self.emit("for (int i = 0; i < %d; i++) c->v[%d].b[i] = c->v[%d].b[i];" % (n, dst.reg, src.reg))
            elif dst.kind == "mem" and src.kind == "vreg":
                self.emit("xr_vstore(c, &c->v[%d], %s, %d);" % (src.reg, self.ea(dst), n))
            else:
                raise Unsupported("movss form")
            return
        if mn in ("vmovss", "vmovsd"):
            self.emit_vmov_s(ins, 4 if mn == "vmovss" else 8)
            return
        # full-width moves
        dst, src = ins.ops
        w = self.width_of([dst, src])
        if dst.kind == "vreg":
            if src.kind == "mem":
                self.emit("xr_vzero(&c->v[%d]);" % dst.reg)
                self.emit("xr_vload(c, &c->v[%d], %s, %d);" % (dst.reg, self.ea(src), w))
            elif src.kind == "vreg":
                self.emit("xr_vcopy(&c->v[%d], &c->v[%d]);" % (dst.reg, src.reg))
            else:
                raise Unsupported("vmov src")
            self.zero_upper(dst, w)
        else:
            if src.kind == "vreg":
                self.emit("xr_vstore(c, &c->v[%d], %s, %d);" % (src.reg, self.ea(dst), w))
            else:
                raise Unsupported("vmov dst")

    def emit_vmov_s(self, ins, n):
        ops = ins.ops
        if len(ops) == 2:
            dst, src = ops
            if dst.kind == "vreg":
                self.emit("xr_vzero(&c->v[%d]);" % dst.reg)
                if src.kind == "mem":
                    self.emit("xr_vload(c, &c->v[%d], %s, %d);" % (dst.reg, self.ea(src), n))
                elif src.kind == "vreg":
                    self.emit("for (int i = 0; i < %d; i++) c->v[%d].b[i] = c->v[%d].b[i];" % (n, dst.reg, src.reg))
                self.zero_upper(dst, 16)
            else:
                if src.kind != "vreg":
                    raise Unsupported("vmovs store")
                self.emit("xr_vstore(c, &c->v[%d], %s, %d);" % (src.reg, self.ea(dst), n))
        elif len(ops) == 3:
            dst, s1, s2 = ops
            if dst.kind != "vreg":
                raise Unsupported("vmovs 3op dst")
            self.emit("xr_vcopy(&c->v[%d], %s);" % (dst.reg, self.vec_src(s1, 16)))
            if s2.kind == "mem":
                t, _ = self.newtmp("vec256")
                self.emit("vec256 %s;" % t)
                self.emit("xr_vzero(&%s);" % t)
                self.emit("xr_vload(c, &%s, %s, %d);" % (t, self.ea(s2), n))
                self.emit("for (int i = 0; i < %d; i++) c->v[%d].b[i] = %s.b[i];" % (n, dst.reg, t))
            else:
                self.emit("for (int i = 0; i < %d; i++) c->v[%d].b[i] = c->v[%d].b[i];" % (n, dst.reg, s2.reg))
            self.zero_upper(dst, 16)
        else:
            raise Unsupported("vmovs arity")

    def emit_vec_arith(self, ins):
        mn = ins.mn
        ops = ins.ops
        if len(ops) == 2 and not mn.startswith("v") and mn in LEGACY2:
            ops = [ops[0], ops[0], ops[1]]
            mn = "v" + mn
        if mn in ("vucomiss", "vucomisd", "comiss", "comisd"):
            a = self.vec_src(ops[0], 16)
            b = self.vec_src(ops[1], 16)
            fn = "xr_vucomiss" if mn[-2:] == "ss" else "xr_vucomisd"
            self.emit("%s(c, %s, %s);" % (fn, a, b))
            return
        # Every vcmp* form, from one predicate table.  The older per-width
        # copies disagreed with the hardware for gt/ge (they swapped operands
        # instead of using the GT/GE predicate) and dropped the _oq/_uq
        # suffixes, which are part of the predicate, not decoration.
        if mn.startswith("vcmp") and len(mn) > 6:
            if mn.endswith("ps"):
                kind, body = "ps", mn[4:-2]
            elif mn.endswith("pd"):
                kind, body = "pd", mn[4:-2]
            elif mn.endswith("ss"):
                kind, body = "ss", mn[4:-2]
            elif mn.endswith("sd"):
                kind, body = "sd", mn[4:-2]
            else:
                raise Unsupported(mn)
            if body not in VCMP_IMM:
                raise Unsupported(mn)
            pred = VCMP_IMM[body]
            dst = ops[0]
            w = 16 if kind in ("ss", "sd") else self.width_of(ops)
            d, post = self.vec_dst(dst, w)
            if kind in ("ps", "pd"):
                fn = "xr_vcmpps" if kind == "ps" else "xr_vcmppd"
                esz = 4 if kind == "ps" else 8
                self.emit("%s(%s, %s, %s, %d, %d);" % (
                    fn, d, self.vec_src(ops[1], w), self.vec_src(ops[2], w),
                    pred, w // esz))
            else:
                fn = "xr_vcmpss" if kind == "ss" else "xr_vcmpsd"
                self.emit("%s(%s, %s, %s, %d);" % (
                    fn, d, self.vec_src(ops[1], 16), self.vec_src(ops[2], 16),
                    pred))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vmaxss", "vminss"):
            dst, a, b = ops
            d, post = self.vec_dst(dst, 16)
            fn = "xr_vmaxss" if mn == "vmaxss" else "xr_vminss"
            self.emit("%s(%s, %s, %s);" % (fn, d, self.vec_src(a, 16), self.vec_src(b, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn in ("vrsqrtss", "vrcpss"):
            dst, a, b = ops
            d, post = self.vec_dst(dst, 16)
            fn = "xr_vrsqrtss" if mn == "vrsqrtss" else "xr_vrcpss"
            self.emit("%s(%s, %s, %s);" % (fn, d, self.vec_src(a, 16), self.vec_src(b, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn.startswith(("vfmadd", "vfmsub", "vfnmadd", "vfnmsub")) \
                and "addsub" not in mn and "subadd" not in mn:
            # The ADDSUB family (vfmaddsub / vfmsubadd) alternates the sign per
            # element, so it is NOT a plain "a*b - d": it is handled below.
            stem = mn[:-2]
            order = int(stem[-3:])
            neg = stem.startswith("vfnm")
            sub = "sub" in stem
            dst, a, b = ops
            if mn.endswith("ss"):
                d, post = self.vec_dst(dst, 16)
                if neg:
                    fn = "xr_vfnms_ss" if sub else "xr_vfnma_ss"
                else:
                    fn = "xr_vfms_ss" if sub else "xr_vfma_ss"
                self.emit("%s(%s, %s, %s, %d);" % (fn, d, self.vec_src(a, 16), self.vec_src(b, 16), order))
                if post:
                    self.emit(post)
                else:
                    self.zero_upper(dst, 16)
                return
            w = self.width_of([dst, a, b])
            if mn.endswith("pd"):
                d = self.vec_src(dst, w) if dst.kind == "mem" else "&c->v[%d]" % dst.reg
                if neg:
                    fn = "xr_vfnms_pd" if sub else "xr_vfnma_pd"
                else:
                    fn = "xr_vfms_pd" if sub else "xr_vfma_pd"
                self.emit("%s(%s, %s, %s, %d, %d);" % (
                    fn, d, self.vec_src(a, w), self.vec_src(b, w), w // 8, order))
                if dst.kind == "mem":
                    self.emit("xr_vstore(c, %s, %s, %d);" % (self.ea(dst), d, w))
                else:
                    self.zero_upper(dst, w)
                return
            if mn.endswith("sd"):
                d, post = self.vec_dst(dst, 16)
                if neg:
                    fn = "xr_vfnms_sd" if sub else "xr_vfnma_sd"
                else:
                    fn = "xr_vfms_sd" if sub else "xr_vfma_sd"
                self.emit("%s(%s, %s, %s, %d);" % (
                    fn, d, self.vec_src(a, 16), self.vec_src(b, 16), order))
                if post:
                    self.emit(post)
                else:
                    self.zero_upper(dst, 16)
                return
            lanes = w // 4
            d = self.vec_src(dst, w) if dst.kind == "mem" else "&c->v[%d]" % dst.reg
            aa = self.vec_src(a, w)
            bb = self.vec_src(b, w)
            if neg:
                fn = "xr_vfnms" if sub else "xr_vfnma"
            else:
                fn = "xr_vfms" if sub else "xr_vfma"
            self.emit("%s(%s, %s, %s, %d, %d);" % (fn, d, aa, bb, lanes, order))
            if dst.kind == "mem":
                self.emit("xr_vstore(c, %s, %s, %d);" % (self.ea(dst), d, w))
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vcvtsi2ss":
            if len(ops) == 3:
                dst, a, b = ops
            else:
                dst, b = ops
                a = dst
            sz = b.size if b.kind in ("reg", "mem") else 4
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vcvtsi2ss(%s, %s, %s, %d);" % (d, self.vec_src(a, 16), self.rd(b), sz))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn in ("vcvttss2si", "cvttss2si"):
            dst, src = ops
            self.wr(dst, "xr_cvttss2si(%s, %d)" % (self.vec_src(src, 16), dst.size))
            return
        if mn in ("vrsqrtps", "vrcpps", "vsqrtps"):
            # LEGACY2 rewrites the SSE form to the three-operand shape, so a
            # unary mnemonic can arrive with 2 or 3 operands here.
            if len(ops) == 3:
                dst = ops[0]
                src = ops[2]
            else:
                dst, src = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            fn = {"vrsqrtps": "xr_vrsqrtps", "vrcpps": "xr_vrcpps",
                  "vsqrtps": "xr_vsqrtps"}[mn]
            self.emit("%s(%s, %s, %d);" % (fn, d, self.vec_src(src, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpsignb":
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpsignb(%s, %s, %s, %d);" % (d, self.vec_src(a, w), self.vec_src(b, w), w))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vcvtdq2ps", "vcvttps2dq"):
            dst, src = ops
            w = self.width_of([dst, src])
            lanes = w // 4
            d, post = self.vec_dst(dst, w)
            fn = "xr_vcvtdq2ps" if mn == "vcvtdq2ps" else "xr_vcvttps2dq"
            self.emit("%s(%s, %s, %d);" % (fn, d, self.vec_src(src, w), lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpmovmskb", "vmovmskps", "vmovmskpd"):
            dst, src = ops
            w = src.size if src.kind == "vreg" else 16
            if mn == "vpmovmskb":
                self.wr(dst, "xr_vpmovmskb(%s, %d)" % (self.vec_src(src, w), w))
            elif mn == "vmovmskpd":
                self.wr(dst, "xr_vmovmskpd(%s, %d)" % (self.vec_src(src, w), w // 8))
            else:
                self.wr(dst, "xr_vmovmskps(%s, %d)" % (self.vec_src(src, w), w // 4))
            return
        if mn in ("vpbroadcastb", "vpbroadcastd"):
            dst, src = ops
            w = self.width_of([dst])
            d, post = self.vec_dst(dst, w)
            if src.kind == "vreg":
                if mn == "vpbroadcastb":
                    val = "(uint8_t)xr_vget32(&c->v[%d], 0)" % src.reg
                else:
                    val = "xr_vget32(&c->v[%d], 0)" % src.reg
            else:
                val = self.rd(src)
            if mn == "vpbroadcastb":
                self.emit("xr_vpbroadcastb(%s, %s, %d);" % (d, val, w))
            else:
                self.emit("xr_vpbroadcastd(%s, %s, %d);" % (d, val, w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vshufpd":
            dst, a, b, imm = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vshufpd(%s, %s, %s, %d, %d);" % (d, self.vec_src(a, w), self.vec_src(b, w), imm.imm & 0xff, w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vinsertps":
            dst, a, b, imm = ops
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vinsertps(%s, %s, %s, %d);" % (d, self.vec_src(a, 16), self.vec_src(b, 16), imm.imm & 0xff))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn in ("vpcmpeqb", "vpcmpeqd"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            if mn == "vpcmpeqb":
                self.emit("xr_vpcmpeqb(%s, %s, %s, %d);" % (d, self.vec_src(a, w), self.vec_src(b, w), w))
            else:
                self.emit("xr_vpcmpeqd(%s, %s, %s, %d);" % (d, self.vec_src(a, w), self.vec_src(b, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpsrad":
            dst, a, cnt = ops
            w = self.width_of([dst, a])
            d, post = self.vec_dst(dst, w)
            if cnt.kind == "imm":
                cval = "%d" % (cnt.imm & 0xff)
            elif cnt.kind == "vreg":
                cval = "xr_vget64(&c->v[%d], 0)" % cnt.reg
            else:
                cval = "xr_rd(c, %s, 8)" % self.ea(cnt)
            self.emit("xr_vpsrad(%s, %s, %s, %d);" % (d, self.vec_src(a, w), cval, w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpunpckhwd", "vpunpcklwd"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            fn = "xr_vpunpckhwd" if mn == "vpunpckhwd" else "xr_vpunpcklwd"
            self.emit("%s(%s, %s, %s, %d);" % (fn, d, self.vec_src(a, w), self.vec_src(b, w), w))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vmovlps", "vmovhps"):
            hi = mn == "vmovhps"
            if len(ops) == 2 and ops[0].kind == "mem":
                mem, src = ops
                ea = self.ea(mem)
                if hi:
                    ea = "(%s) + 8" % ea
                self.emit("xr_vstore(c, %s, %s, 8);" % (self.vec_src(src, 16), ea))
                return
            dst, a, b = ops
            d, post = self.vec_dst(dst, 16)
            fn = "xr_vmovhps" if hi else "xr_vmovlps"
            self.emit("%s(%s, %s, %s);" % (fn, d, self.vec_src(a, 16), self.vec_src(b, 8)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn == "vshufps":
            dst, a, b, imm = ops
            w = self.width_of([dst, a, b])
            lanes = w // 4
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vshufps(%s, %s, %s, %d, %d);" % (d, self.vec_src(a, w), self.vec_src(b, w), imm.imm & 0xff, lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vblendps":
            dst, a, b, imm = ops
            w = self.width_of([dst, a, b])
            lanes = w // 4
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vblendps(%s, %s, %s, %d, %d);" % (d, self.vec_src(a, w), self.vec_src(b, w), imm.imm & 0xff, lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vblendvps":
            dst, a, b, m = ops
            w = self.width_of([dst, a, b])
            lanes = w // 4
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vblendvps(%s, %s, %s, %s, %d);" % (d, self.vec_src(a, w), self.vec_src(b, w), self.vec_src(m, w), lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vhaddps":
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            lanes = w // 4
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vhaddps(%s, %s, %s, %d);" % (d, self.vec_src(a, w), self.vec_src(b, w), lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpackssdw":
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            lanes = w // 4
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpackssdw(%s, %s, %s, %d);" % (d, self.vec_src(a, w), self.vec_src(b, w), lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vbroadcastss":
            dst, src = ops
            w = self.width_of([dst])
            lanes = w // 4
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vbroadcastss(%s, %s, %d);" % (d, self.vec_src(src, 16), lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vaddsd", "vsubsd", "vmulsd", "vdivsd"):
            dst, a, b = ops
            fn = {"vaddsd": "xr_vaddsd", "vsubsd": "xr_vsubsd",
                  "vmulsd": "xr_vmulsd", "vdivsd": "xr_vdivsd"}[mn]
            d, post = self.vec_dst(dst, 16)
            self.emit("%s(%s, %s, %s);" % (fn, d, self.vec_src(a, 16), self.vec_src(b, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn == "vcvtsi2sd":
            if len(ops) == 3:
                dst, a, b = ops
            else:
                dst, b = ops
                a = dst
            sz = b.size if b.kind in ("reg", "mem") else 4
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vcvtsi2sd(%s, %s, %s, %d);" % (d, self.vec_src(a, 16), self.rd(b), sz))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn in ("vcvttsd2si", "cvttsd2si"):
            dst, src = ops
            self.wr(dst, "xr_cvttsd2si(%s, %d)" % (self.vec_src(src, 16), dst.size))
            return
        if mn == "vpbroadcastq":
            dst, src = ops
            w = self.width_of([dst])
            lanes = w // 8
            d, post = self.vec_dst(dst, w)
            if src.kind == "vreg":
                val = "xr_vget64(&c->v[%d], 0)" % src.reg
            else:
                val = self.rd(src)
            self.emit("xr_vpbroadcastq(%s, %s, %d);" % (d, val, lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpmovsxbq":
            dst, src = ops
            w = self.width_of([dst])
            lanes = w // 8
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpmovsxbq(%s, %s, %d);" % (d, self.vec_src(src, 16), lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpmovzxwd":
            dst, src = ops
            w = self.width_of([dst])
            lanes = w // 4
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpmovzxwd(%s, %s, %d);" % (d, self.vec_src(src, 16), lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpcmpgtq", "vpcmpgtd"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            fn = "xr_vpcmpgtq" if mn == "vpcmpgtq" else "xr_vpcmpgtd"
            lanes = w // (8 if mn == "vpcmpgtq" else 4)
            d, post = self.vec_dst(dst, w)
            self.emit("%s(%s, %s, %s, %d);" % (fn, d, self.vec_src(a, w), self.vec_src(b, w), lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vextracti128", "vextractf128"):
            dst, src, imm = ops
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vextract128(%s, %s, %d);" % (d, self.vec_src(src, 32), imm.imm & 1))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn == "vpshufd":
            dst, src, imm = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpshufd(%s, %s, 0x%x, %d);" % (d, self.vec_src(src, w), imm.imm & 0xff, w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpslld", "vpsllq"):
            dst, src, cnt = ops
            w = self.width_of([dst, src])
            lanes = w // (4 if mn == "vpslld" else 8)
            d, post = self.vec_dst(dst, w)
            if cnt.kind == "vreg":
                cval = "xr_vget32(&c->v[%d], 0)" % cnt.reg
            else:
                cval = self.rd(cnt)
            if mn == "vpslld":
                self.emit("xr_vpslld(%s, %s, %s, %d);" % (d, self.vec_src(src, w), cval, lanes))
            else:
                self.emit("xr_vpsllq(%s, %s, %s, %d);" % (d, self.vec_src(src, w), cval, lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpsllvd":
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpsllvd(%s, %s, %s, %d);" % (d, self.vec_src(a, w), self.vec_src(b, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpermq":
            dst, src, imm = ops
            d, post = self.vec_dst(dst, 32)
            self.emit("xr_vpermq(%s, %s, 0x%x, 4);" % (d, self.vec_src(src, 32), imm.imm & 0xff))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 32)
            return
        if mn == "vpmaskmovd":
            if ops[0].kind == "vreg":
                dst, mask, mem = ops
                w = self.width_of([dst])
                d, post = self.vec_dst(dst, w)
                self.emit("xr_vpmaskmovd_load(%s, %s, %s, %d);"
                          % (d, self.vec_src(mask, w), self.vec_src(mem, w), w // 4))
                if post:
                    self.emit(post)
                else:
                    self.zero_upper(dst, w)
                return
            mem, mask, src = ops
            w = self.width_of([src])
            self.emit("xr_vpmaskmovd_store_mem(c, %s, %s, %s, %d);"
                      % (self.ea(mem), self.vec_src(mask, w), self.vec_src(src, w), w // 4))
            return
        # ---- greedy batch: extends, packs, unpacks, broadcasts ------------
        if mn in ("vpmovzxbd", "vpmovsxbd", "vpmovsxwd", "vpmovzxdq",
                  "vpmovsxdq", "vpmovzxbw", "vpmovsxbw", "vpmovzxwq",
                  "vpmovsxwq", "vpmovzxbq"):
            dst, src = ops
            dsz, ssz = {"vpmovzxbd": (4, 1), "vpmovsxbd": (4, 1),
                        "vpmovsxwd": (4, 2), "vpmovzxdq": (8, 4),
                        "vpmovsxdq": (8, 4), "vpmovzxbw": (2, 1),
                        "vpmovsxbw": (2, 1), "vpmovzxwq": (8, 2),
                        "vpmovsxwq": (8, 2), "vpmovzxbq": (8, 1)}[mn]
            w = self.width_of([dst])
            n = w // dsz
            d, post = self.vec_dst(dst, w)
            self.emit("xr_%s(%s, %s, %d);" % (mn, d, self.vec_src(src, n * ssz), n))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpunpckldq", "vpunpckhdq", "punpckldq", "punpckhdq"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            fn = "xr_vpunpckldq" if "ldq" in mn else "xr_vpunpckhdq"
            self.emit("%s(%s, %s, %s, %d);" % (
                fn, d, self.vec_src(a, w), self.vec_src(b, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        # byte interleave: count is in bytes, not lanes
        if mn in ("vpunpcklbw", "vpunpckhbw", "punpcklbw", "punpckhbw"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            fn = "xr_vpunpcklbw" if "lbw" in mn else "xr_vpunpckhbw"
            self.emit("%s(%s, %s, %s, %d);" % (
                fn, d, self.vec_src(a, w), self.vec_src(b, w), w))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpsubusw", "psubusw"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpsubusw(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 2))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpmuldq", "pmuldq"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpmuldq(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpabsd", "pabsd", "vpabsw", "pabsw"):
            if len(ops) == 3:
                dst, src = ops[0], ops[2]
            else:
                dst, src = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            if "d" in mn[-1:]:
                self.emit("xr_vpabsd(%s, %s, %d);" % (
                    d, self.vec_src(src, w), w // 4))
            else:
                self.emit("xr_vpabsw(%s, %s, %d);" % (
                    d, self.vec_src(src, w), w // 2))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpcmpgtb", "pcmpgtb", "vpcmpgtw", "pcmpgtw"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            if mn.endswith("b"):
                self.emit("xr_vpcmpgtb(%s, %s, %s, %d);" % (
                    d, self.vec_src(a, w), self.vec_src(b, w), w))
            else:
                self.emit("xr_vpcmpgtw(%s, %s, %s, %d);" % (
                    d, self.vec_src(a, w), self.vec_src(b, w), w // 2))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vphsubd", "phsubd"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vphsubd(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpacksswb", "packsswb", "vpackuswb", "packuswb",
                  "vpackusdw", "packusdw"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            fn = {"vpacksswb": "xr_vpacksswb", "packsswb": "xr_vpacksswb",
                  "vpackuswb": "xr_vpackuswb", "packuswb": "xr_vpackuswb",
                  "vpackusdw": "xr_vpackusdw", "packusdw": "xr_vpackusdw"}[mn]
            lanes = w // 4 if "dw" in mn else w // 2
            self.emit("%s(%s, %s, %s, %d);" % (
                fn, d, self.vec_src(a, w), self.vec_src(b, w), lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpbroadcastw", "pbroadcastw"):
            dst, src = ops
            w = self.width_of([dst])
            d, post = self.vec_dst(dst, w)
            if src.kind == "vreg":
                val = "(uint16_t)xr_vget16(&c->v[%d], 0)" % src.reg
            else:
                val = "(uint16_t)(%s)" % self.rd(src)
            self.emit("xr_vbroadcastw(%s, %s, %d);" % (d, val, w // 2))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vbroadcastsd", "vbroadcastf128", "vbroadcasti128"):
            dst, src = ops
            w = self.width_of([dst])
            d, post = self.vec_dst(dst, w)
            if mn == "vbroadcastsd":
                self.emit("xr_vbroadcastsd(%s, %s, %d);" % (
                    d, self.vec_src(src, 8), w // 8))
            else:
                self.emit("xr_vbroadcast128(%s, %s);" % (d, self.vec_src(src, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vhsubps", "hsubps"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vhsubps(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpmaskmovq", "vmaskmovps", "vmaskmovpd"):
            esz = 4 if mn == "vmaskmovps" else 8
            if ops[0].kind == "vreg":
                dst, mask, mem = ops
                w = self.width_of([dst])
                n = w // esz
                d, post = self.vec_dst(dst, w)
                fn = "xr_vpmaskmovq_load" if esz == 8 else "xr_vpmaskmovd_load"
                self.emit("%s(%s, %s, %s, %d);" % (
                    fn, d, self.vec_src(mask, w), self.vec_src(mem, w), n))
                if post:
                    self.emit(post)
                else:
                    self.zero_upper(dst, w)
                return
            mem, mask, src = ops
            w = self.width_of([src])
            fn = ("xr_vpmaskmovq_store_mem" if esz == 8
                  else "xr_vpmaskmovd_store_mem")
            self.emit("%s(c, %s, %s, %s, %d);" % (
                fn, self.ea(mem), self.vec_src(mask, w), self.vec_src(src, w),
                w // esz))
            return
        if mn in ("vpminub", "vpmaxub", "vpminsw", "vpmaxsw", "vpminud",
                  "vpmaxud", "vpminsd", "vpmaxsd", "vpminuw", "vpmaxuw",
                  "vpminuq", "vpmaxuq", "vpminsq", "vpmaxsq",
                  "pminub", "pmaxub", "pminsw", "pmaxsw", "pminud",
                  "pmaxud", "pminsd", "pmaxsd", "pminuw", "pmaxuw",
                  "pminuq", "pmaxuq", "pminsq", "pmaxsq"):
            base = mn[1:] if mn.startswith("v") else mn
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            esz = {"b": 1, "w": 2, "d": 4, "q": 8}[base[-1]]
            sgn = 1 if base[-2] == "s" else 0
            ismax = 1 if "max" in base else 0
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpminmax(%s, %s, %s, %d, %d, %d, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // esz, esz,
                ismax, sgn))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpsadbw":
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpsadbw(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpsrldq", "vpslldq"):
            dst, src, cnt = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            c = cnt.imm & 0xff
            if mn == "vpsrldq":
                self.emit("xr_vpsrldq(%s, %s, %d);" % (d, self.vec_src(src, w), c))
            else:
                self.emit("xr_vpslldq(%s, %s, %d);" % (d, self.vec_src(src, w), c))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpermd", "vpermps"):
            dst, idx, src = ops
            w = self.width_of([dst, idx, src])
            d, post = self.vec_dst(dst, w)
            fn = "xr_vpermd" if mn == "vpermd" else "xr_vpermps"
            self.emit("%s(%s, %s, %s, %d);" % (
                fn, d, self.vec_src(idx, w), self.vec_src(src, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpermpd":
            dst, src, imm = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpermpd(%s, %s, 0x%x, %d);" % (
                d, self.vec_src(src, w), imm.imm & 0xff, w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vblendpd", "blendpd"):
            if len(ops) == 4:
                dst, a, b, imm = ops
            else:
                dst, b, imm = ops
                a = dst
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vblendpd(%s, %s, %s, 0x%x, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), imm.imm & 0xff,
                w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vblendvpd":
            dst, a, b, mask = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vblendvpd(%s, %s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w),
                self.vec_src(mask, w), w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpblendw":
            if len(ops) == 4:
                dst, a, b, imm = ops
            else:
                dst, b, imm = ops
                a = dst
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpblendw(%s, %s, %s, 0x%x, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), imm.imm & 0xff,
                w // 2))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpblendvb":
            dst, a, b, mask = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpblendvb(%s, %s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w),
                self.vec_src(mask, w), w))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vperm2f128":
            dst, a, b, imm = ops
            d, post = self.vec_dst(dst, 32)
            self.emit("xr_vperm2f128(%s, %s, %s, 0x%x);" % (
                d, self.vec_src(a, 32), self.vec_src(b, 32), imm.imm & 0xff))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 32)
            return
        if mn == "vpermilpd":
            dst, src, third = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            if third.kind == "imm":
                self.emit("xr_vpermilpd(%s, %s, 0x%x, %d);" % (
                    d, self.vec_src(src, w), third.imm & 0xff, w // 8))
            else:
                self.emit("xr_vpermilpdv(%s, %s, %s, %d);" % (
                    d, self.vec_src(src, w), self.vec_src(third, w), w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpsllvd", "vpsrlvd", "vpsravd", "vpsllvq", "vpsrlvq",
                  "vpsravq"):
            dst, src, cnt = ops
            esz = 4 if mn.endswith("d") else 8
            mode = 0 if "ll" in mn else (2 if "ra" in mn else 1)
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vshiftv(%s, %s, %s, %d, %d, %d);" % (
                d, self.vec_src(src, w), self.vec_src(cnt, w), w // esz, esz,
                mode))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpmulld", "vpmullw", "vpmuludq", "vpmaddwd",
                  "pmulld", "pmullw", "pmuludq", "pmaddwd"):
            base = mn[1:] if mn.startswith("v") else mn
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            if base == "pmulld":
                self.emit("xr_vpmulld(%s, %s, %s, %d);" % (
                    d, self.vec_src(a, w), self.vec_src(b, w), w // 4))
            elif base == "pmullw":
                self.emit("xr_vpmullw(%s, %s, %s, %d);" % (
                    d, self.vec_src(a, w), self.vec_src(b, w), w // 2))
            elif base == "pmuludq":
                self.emit("xr_vpmuludq(%s, %s, %s, %d);" % (
                    d, self.vec_src(a, w), self.vec_src(b, w), w // 8))
            else:
                self.emit("xr_vpmaddwd(%s, %s, %s, %d);" % (
                    d, self.vec_src(a, w), self.vec_src(b, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        # ---- packed / scalar double arithmetic ----------------------------
        if mn in ("vaddpd", "vsubpd", "vmulpd", "vdivpd", "addpd", "subpd",
                  "mulpd", "divpd"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            fn = {"vaddpd": "xr_vaddpd", "addpd": "xr_vaddpd",
                  "vsubpd": "xr_vsubpd", "subpd": "xr_vsubpd",
                  "vmulpd": "xr_vmulpd", "mulpd": "xr_vmulpd",
                  "vdivpd": "xr_vdivpd", "divpd": "xr_vdivpd"}[mn]
            self.emit("%s(%s, %s, %s, %d);" % (
                fn, d, self.vec_src(a, w), self.vec_src(b, w), w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vminpd", "vmaxpd", "minpd", "maxpd"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vminmaxpd(%s, %s, %s, %d, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 8,
                1 if "max" in mn else 0))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vsqrtpd", "sqrtpd"):
            dst, src = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vsqrtpd(%s, %s, %d);" % (d, self.vec_src(src, w), w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vminsd", "vmaxsd", "minsd", "maxsd"):
            dst, a, b = ops
            d, post = self.vec_dst(dst, 16)
            fn = "xr_vminsd" if "min" in mn else "xr_vmaxsd"
            self.emit("%s(%s, %s, %s);" % (fn, d, self.vec_src(a, 16),
                                           self.vec_src(b, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn in ("vsqrtsd", "sqrtsd"):
            dst, a, b = ops
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vsqrtsd(%s, %s, %s);" % (
                d, self.vec_src(a, 16), self.vec_src(b, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn in ("vcvtpd2ps", "vcvtps2pd", "vcvtdq2pd", "vcvtpd2dq",
                  "vcvttpd2dq"):
            # element count is bounded by BOTH operand widths: the xmm forms
            # convert only half a vector, the ymm forms a full one
            if len(ops) == 3:
                dst, src = ops[0], ops[2]
            else:
                dst, src = ops
            w = self.width_of([dst])
            sw = self.width_of([src])
            if mn == "vcvtpd2ps":
                q = min(w // 4, sw // 8)
            elif mn in ("vcvtps2pd", "vcvtdq2pd"):
                q = min(w // 8, sw // 4)
            else:
                q = min(w // 4, sw // 8)
            d, post = self.vec_dst(dst, w)
            if mn == "vcvtpd2ps":
                self.emit("xr_vcvtpd2ps(%s, %s, %d);" % (d, self.vec_src(src, q * 8), q))
            elif mn == "vcvtps2pd":
                self.emit("xr_vcvtps2pd(%s, %s, %d);" % (d, self.vec_src(src, q * 4), q))
            elif mn == "vcvtdq2pd":
                self.emit("xr_vcvtdq2pd(%s, %s, %d);" % (d, self.vec_src(src, q * 4), q))
            else:
                self.emit("xr_vcvtpd2dq(%s, %s, %d, %d);" % (
                    d, self.vec_src(src, q * 8), q, 1 if "tt" in mn else 0))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vcvtps2dq", "vcvttps2dq", "cvttps2dq", "cvtps2dq"):
            dst, src = ops
            if len(ops) == 3:
                dst, src = ops[0], ops[2]
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            fn = "xr_vcvtps2dq" if "tt" not in mn else "xr_vcvttps2dq"
            self.emit("%s(%s, %s, %d);" % (fn, d, self.vec_src(src, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        # ---- scalar float/double conversions and sqrt ---------------------
        if mn in ("vsqrtss", "sqrtss"):
            dst, a, b = ops
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vsqrtss(%s, %s, %s);" % (
                d, self.vec_src(a, 16), self.vec_src(b, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn == "vcvtss2sd":
            dst, a, b = ops
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vcvtss2sd(%s, %s, %s);" % (
                d, self.vec_src(a, 16), self.vec_src(b, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn == "vcvtsd2ss":
            dst, a, b = ops
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vcvtsd2ss(%s, %s, %s);" % (
                d, self.vec_src(a, 16), self.vec_src(b, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn in ("vpcmpeqw", "pcmpeqw"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpcmpeqw(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 2))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vphaddd", "phaddd"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vphaddd(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vhaddpd", "haddpd"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vhaddpd(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vmovlpd", "vmovhpd"):
            # Two encodings reach here with two operands:
            #   vmovlpd m64, xmm   -> store the low  quadword
            #   vmovhpd m64, xmm   -> store the high quadword
            # (the load forms are the three-operand VEX encodings below).
            if len(ops) == 2 and ops[0].kind == "mem":
                mem, src = ops
                ea = self.ea(mem)
                if mn == "vmovlpd":
                    self.emit("xr_vstore(c, %s, %s, 8);" % (
                        self.vec_src(src, 16), ea))
                else:
                    t, _ = self.newtmp("vec256")
                    self.emit("vec256 %s;" % t)
                    self.emit("xr_vput64(&%s, 0, xr_vget64(%s, 1));" % (
                        t, self.vec_src(src, 16)))
                    self.emit("xr_vstore(c, &%s, %s, 8);" % (t, ea))
                return
            if len(ops) == 2:          # legacy load: dst keeps its high half
                dst, src = ops
                d, post = self.vec_dst(dst, 16)
                fn = "xr_vmovlpd" if mn == "vmovlpd" else "xr_vmovhpd"
                self.emit("%s(%s, %s, %s);" % (
                    fn, d, d, self.vec_src(src, 8)))
                if post:
                    self.emit(post)
                else:
                    self.zero_upper(dst, 16)
                return
            dst, a, b = ops
            d, post = self.vec_dst(dst, 16)
            fn = "xr_vmovlpd" if mn == "vmovlpd" else "xr_vmovhpd"
            self.emit("%s(%s, %s, %s);" % (
                fn, d, self.vec_src(a, 16), self.vec_src(b, 8)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        # ---- addsub / horizontal / lane shuffles ---------------------------
        if mn in ("vaddsubps", "addsubps", "vaddsubpd", "addsubpd"):
            if len(ops) == 2:
                dst, a, b = ops[0], ops[0], ops[1]
            else:
                dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            fn = "xr_vaddsubps" if mn.endswith("ps") else "xr_vaddsubpd"
            esz = 4 if mn.endswith("ps") else 8
            self.emit("%s(%s, %s, %s, %d);" % (
                fn, d, self.vec_src(a, w), self.vec_src(b, w), w // esz))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vhsubpd", "hsubpd"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vhsubpd(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vphminposuw", "phminposuw"):
            # SSE4.1 only; the result is a single index/value pair in lane 0.
            if len(ops) == 3:
                dst, src = ops[0], ops[2]
            else:
                dst, src = ops
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vphminposuw(%s, %s);" % (d, self.vec_src(src, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn in ("vpalignr", "palignr"):
            # The legacy form is still three operands (dst, src, imm) because
            # the LEGACY2 rewrite only fires for two-operand mnemonics.
            if len(ops) == 3:
                dst, a, b, imm = ops[0], ops[0], ops[1], ops[2]
            else:
                dst, a, b, imm = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpalignr(%s, %s, %s, 0x%x, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), imm.imm & 0xff, w))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vperm2i128":
            dst, a, b, imm = ops
            d, post = self.vec_dst(dst, 32)
            self.emit("xr_vperm2i128(%s, %s, %s, 0x%x);" % (
                d, self.vec_src(a, 32), self.vec_src(b, 32), imm.imm & 0xff))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 32)
            return
        # ---- FMA3 addsub (FMADDSUB / FMSUBADD) -----------------------------
        # Only these two alternate the sign per element; the plain FMA forms
        # are handled much earlier and must not see these spellings.  The
        # helper's alternate_sign is +1 for FMADDSUB (even element subtracts)
        # and -1 for FMSUBADD.
        for base, alt in (("vfmaddsub", 1), ("vfmsubadd", -1)):
            if (mn.startswith(base)
                    and mn[len(base):len(base) + 3] in ("132", "213", "231")
                    and mn[len(base) + 3:] in ("ps", "pd")):
                order = int(mn[len(base):len(base) + 3])
                sfx = mn[len(base) + 3:]
                dst, a, b = ops
                w = self.width_of([dst, a, b])
                d, post = self.vec_dst(dst, w)
                fn = "xr_vfmaddsub" if sfx == "ps" else "xr_vfmaddsubpd"
                esz = 4 if sfx == "ps" else 8
                self.emit("%s(%s, %s, %s, %d, %d, %d);" % (
                    fn, d, self.vec_src(a, w), self.vec_src(b, w),
                    w // esz, order, alt))
                if post:
                    self.emit(post)
                else:
                    self.zero_upper(dst, w)
                return
        # plain 3-operand ops
        fn = {
            "vaddps": "xr_vaddps", "vsubps": "xr_vsubps", "vmulps": "xr_vmulps",
            "vdivps": "xr_vdivps", "vandps": "xr_vandps", "vorps": "xr_vorps",
            "vxorps": "xr_vxorps", "vminps": "xr_vminps", "vmaxps": "xr_vmaxps",
            "vpxor": "xr_vxorps", "vpand": "xr_vandps", "vpor": "xr_vorps",
        }.get(mn)
        if fn:
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            lanes = w // 4
            d, post = self.vec_dst(dst, w)
            self.emit("%s(%s, %s, %s, %d);" % (fn, d, self.vec_src(a, w), self.vec_src(b, w), lanes))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        # scalar float ops
        sfn = {"vaddss": "xr_vaddss", "vsubss": "xr_vsubss",
               "vmulss": "xr_vmulss", "vdivss": "xr_vdivss"}.get(mn)
        if sfn:
            dst, a, b = ops
            w = 16
            d, post = self.vec_dst(dst, w)
            self.emit("%s(%s, %s, %s);" % (sfn, d, self.vec_src(a, 16), self.vec_src(b, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        # ---- integer lane arithmetic --------------------------------------
        if mn in ("vpaddb", "vpaddw", "vpaddd", "vpaddq",
                  "vpsubb", "vpsubw", "vpsubd", "vpsubq"):
            dst, a, b = ops
            esz = {"b": 1, "w": 2, "d": 4, "q": 8}[mn[-1]]
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            fn = "xr_vpadd" if mn[2] == "a" else "xr_vpsub"
            self.emit("%s(%s, %s, %s, %d, %d);" % (
                fn, d, self.vec_src(a, w), self.vec_src(b, w), w // esz, esz))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vandnps", "vandnpd", "vandn", "andnps", "andnpd", "vpandn"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vandnps(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vxorpd", "vorpd", "vandpd"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            fn = {"vxorpd": "xr_vxorps", "vorpd": "xr_vorps",
                  "vandpd": "xr_vandps"}[mn]
            self.emit("%s(%s, %s, %s, %d);" % (
                fn, d, self.vec_src(a, w), self.vec_src(b, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vtestps", "vtestpd"):
            a, b = ops
            w = self.width_of([a, b])
            self.emit("xr_vtestps(c, %s, %s, %d);" % (
                self.vec_src(a, w), self.vec_src(b, w), w // 4))
            return
        if mn == "vptest":
            a, b = ops
            w = self.width_of([a, b])
            self.emit("xr_vptest(c, %s, %s, %d);" % (
                self.vec_src(a, w), self.vec_src(b, w), w))
            return
        if mn in ("vmovshdup", "vmovsldup", "movshdup", "movsldup"):
            dst, src = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            fn = "xr_vshdup" if "shdup" in mn else "xr_vsldup"
            self.emit("%s(%s, %s, %d);" % (fn, d, self.vec_src(src, w), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vmovddup", "movddup"):
            dst, src = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vddup(%s, %s, %d);" % (d, self.vec_src(src, w), w))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vmovlhps":
            dst, a, b = ops
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vmovlhps(%s, %s, %s);" % (
                d, self.vec_src(a, 16), self.vec_src(b, 16)))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn in ("vunpcklps", "vunpckhps", "vunpcklpd", "vunpckhpd",
                  "vpunpcklqdq", "vpunpckhqdq"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            if mn in ("vunpcklps", "vunpckhps"):
                fn = "xr_vunpcklps" if "lps" in mn else "xr_vunpckhps"
                self.emit("%s(%s, %s, %s, %d);" % (
                    fn, d, self.vec_src(a, w), self.vec_src(b, w), w // 4))
            else:
                fn = "xr_vunpcklqdq" if mn.endswith("lqdq") else "xr_vunpckhqdq"
                self.emit("%s(%s, %s, %s, %d);" % (
                    fn, d, self.vec_src(a, w), self.vec_src(b, w), w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vroundps", "vroundpd"):
            dst, src, imm = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            if mn == "vroundps":
                self.emit("xr_vroundps(%s, %s, %d, %d);" % (
                    d, self.vec_src(src, w), imm.imm & 3, w // 4))
            else:
                self.emit("xr_vroundpd(%s, %s, %d, %d);" % (
                    d, self.vec_src(src, w), imm.imm & 3, w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vroundss":
            dst, a, b, imm = ops
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vroundss(%s, %s, %s, %d);" % (
                d, self.vec_src(a, 16), self.vec_src(b, 16), imm.imm & 3))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn == "vroundsd":
            dst, a, b, imm = ops
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vroundsd(%s, %s, %s, %d);" % (
                d, self.vec_src(a, 16), self.vec_src(b, 16), imm.imm & 3))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn in ("vpextrb", "vpextrw", "vpextrd", "vpextrq", "vextractps"):
            dst, src, imm = ops
            esz = {"vpextrb": 1, "vpextrw": 2, "vpextrd": 4, "vpextrq": 8,
                   "vextractps": 4}[mn]
            n = 16 // esz
            self.wr(dst, "xr_vpextr(%s, %d, %d)" % (
                self.vec_src(src, 32), imm.imm % n, esz))
            return
        if mn in ("vpinsrb", "vpinsrw", "vpinsrd", "vpinsrq"):
            dst, a, b, imm = ops
            esz = {"vpinsrb": 1, "vpinsrw": 2, "vpinsrd": 4, "vpinsrq": 8}[mn]
            n = 16 // esz
            d, post = self.vec_dst(dst, 16)
            self.emit("xr_vpinsr(%s, %s, %s, %d, %d);" % (
                d, self.vec_src(a, 16), self.rd(b), imm.imm % n, esz))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 16)
            return
        if mn == "vcvtph2ps":
            dst, src = ops
            w = self.width_of([dst])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vcvtph2ps(%s, %s, %d);" % (
                d, self.vec_src(src, w // 2), w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vcvtps2ph":
            dst, src, imm = ops
            sw = self.width_of([src])
            w = self.width_of([dst])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vcvtps2ph(%s, %s, %d);" % (
                d, self.vec_src(src, sw), sw // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpshufb", "pshufb"):
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpshufb(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpshufhw", "vpshuflw", "pshufhw", "pshuflw"):
            dst, src, imm = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            fn = "xr_vpshufhw" if "hw" in mn else "xr_vpshuflw"
            self.emit("%s(%s, %s, 0x%x, %d);" % (
                fn, d, self.vec_src(src, w), imm.imm & 0xff, w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpblendd":
            dst, a, b, imm = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpblendd(%s, %s, %s, 0x%x, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), imm.imm & 0xff,
                w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpermilps":
            dst, src, imm = ops
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpermilps(%s, %s, 0x%x, %d);" % (
                d, self.vec_src(src, w), imm.imm & 0xff, w // 4))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vinserti128", "vinsertf128"):
            dst, a, b, imm = ops
            d, post = self.vec_dst(dst, 32)
            self.emit("xr_vinsert128(%s, %s, %s, %d);" % (
                d, self.vec_src(a, 32), self.vec_src(b, 16), imm.imm & 1))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, 32)
            return
        if mn == "vpcmpeqq":
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpcmpeqq(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn == "vpcmpgtq":
            dst, a, b = ops
            w = self.width_of([dst, a, b])
            d, post = self.vec_dst(dst, w)
            self.emit("xr_vpcmpgtq(%s, %s, %s, %d);" % (
                d, self.vec_src(a, w), self.vec_src(b, w), w // 8))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        if mn in ("vpsllw", "vpsraw", "vpsrlw", "vpslld", "vpsrad", "vpsrld",
                  "vpsllq", "vpsraq", "vpsrlq"):
            dst, src, cnt = ops
            esz = {"w": 2, "d": 4, "q": 8}[mn[-1]]
            mode = 0 if "ll" in mn else (2 if "ra" in mn else 1)
            w = self.width_of([dst, src])
            d, post = self.vec_dst(dst, w)
            if cnt.kind == "imm":
                cval = "%d" % (cnt.imm & 0xff)
            elif cnt.kind == "vreg":
                cval = "xr_vget64(&c->v[%d], 0)" % cnt.reg
            else:
                cval = "xr_rd(c, %s, 8)" % self.ea(cnt)
            self.emit("xr_vshift(%s, %s, %s, %d, %d, %d);" % (
                d, self.vec_src(src, w), cval, w // esz, esz, mode))
            if post:
                self.emit(post)
            else:
                self.zero_upper(dst, w)
            return
        raise Unsupported(mn)

    def run(self):
        for ins in self.insns:
            if ins.rva in self.labels:
                self.lines.append("L_%x:" % ins.rva)
            self.emit_insn(ins)
        return "\n".join(self.lines)


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("exe")
    ap.add_argument("outdir")
    ap.add_argument("--limit", type=int, default=2000)
    ap.add_argument("--skip", type=int, default=0)
    ap.add_argument("--cache", default="")
    ap.add_argument("--min-size", type=int, default=0)
    ap.add_argument("--max-size", type=int, default=8192)
    ap.add_argument("--leaf-only", action="store_true")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--scan-only", action="store_true")
    ap.add_argument("--imports", default="",
                    help="pe_imports.py JSON; IAT calls become native shims")
    ap.add_argument("--rva-file", default="",
                    help="JSON list of function RVAs to translate (entry closure)")
    ap.add_argument("--force-rva", action="append", default=[],
                    metavar="RVA[:LEN]",
                    help="translate an RVA with no .pdata entry; LEN is the "
                         "byte length to decode (default 0x100)")
    args = ap.parse_args()

    want = set()
    forced_len = {}
    for spec in args.force_rva:
        a, _, b = spec.partition(":")
        try:
            rva = int(a, 16) if a.lower().startswith("0x") else int(a, 0)
            ln = ((int(b, 16) if b.lower().startswith("0x") else int(b, 0))
                  if b else 0x100)
        except ValueError:
            ap.error("--force-rva %s: expected RVA[:LEN]" % spec)
        if rva <= 0 or ln <= 0:
            ap.error("--force-rva %s: RVA and LEN must be positive" % spec)
        forced_len[rva] = ln
        want.add(rva)
    if args.rva_file:
        for x in json.load(open(args.rva_file, encoding="utf-8")):
            want.add(int(x, 16) if isinstance(x, str) else int(x))

    imports = {}
    if args.imports and os.path.isfile(args.imports):
        raw = json.load(open(args.imports, encoding="utf-8"))["imports"]
        imports = {im["iat_rva"]: (im["dll"], im["name"] or "#%d" % im["ordinal"])
                   for im in raw}
        print("imports: %d IAT slots" % len(imports))

    pe = PE(args.exe)
    thunks = pe.import_thunks(imports) if imports else {}
    if thunks:
        print("import thunks: %d" % len(thunks))
    engine = os.environ.get("RECOMP_ENGINE", "objdump")
    known = None
    known_path = os.environ.get("RECOMP_KNOWN")
    if known_path and os.path.isfile(known_path):
        known = {int(x) for x in json.load(open(known_path, encoding="utf-8"))}
        print("known functions (cross-chunk direct calls): %d" % len(known))
    # Already-translated functions living in another translation unit. Direct
    # calls to these become plain extern calls; they need a prototype here.
    have = None
    have_path = os.environ.get("RECOMP_HAVE")
    if have_path and os.path.isfile(have_path):
        have = {int(x) for x in json.load(open(have_path, encoding="utf-8"))}
        print("extern functions (already translated elsewhere): %d" % len(have))
    cache = args.cache or (None if args.no_cache else os.path.join(args.outdir, "scan_cache.json"))
    if engine == "capstone":
        masks, mn_id, flags, seen = pass1_capstone(pe, cache)
    else:
        masks, mn_id, flags, seen = pass1(pe, cache)
    id2mn = {v: k for k, v in mn_id.items()}

    # Orphan call targets: MSVC emits tiny leaf functions with no .pdata
    # entry (e.g. `and dword ptr [rip+x], 0; ret`). A direct call to one is
    # real code, so synthesize a range up to the next known function and
    # keep masks/flags/seen aligned with pe.funcs. Expand the closure until
    # no new orphan is reached (orphans can call other orphans).
    if want:
        text_start = text_end = 0
        for name, va, vs, rp, rs in pe.sections:
            if name == ".text":
                text_start = va
                text_end = va + max(vs, rs)

        # The mnemonic scan of an orphan range is the expensive part of the
        # closure (measured: add_orphan 1.87 s cumulative, iter_func_range
        # 0.69 s, 823 ranges for 2,829 functions). The set depends only on
        # (rva, end) and the disassembler, so cache the mnemonic names next to
        # the scan cache and rebuild the bit mask against this run's mn_id.
        orphan_cache_path = (os.path.join(os.path.dirname(cache), "orphan_cache.json")
                             if cache else None)
        orphan_cache = {}
        if orphan_cache_path and os.path.isfile(orphan_cache_path):
            try:
                orphan_cache = {int(k): v for k, v in
                                json.load(open(orphan_cache_path, encoding="utf-8")).items()}
            except Exception:
                orphan_cache = {}
        orphan_dirty = False

        def add_orphan(rva):
            nonlocal orphan_dirty
            force = rva in forced_len
            if have and rva in have:
                return None
            if rva in pe.starts:
                return None
            if not force and pe.func_index(rva) >= 0:
                return None
            if force:
                # Explicit --force-rva: the address may sit inside a .pdata
                # function (a shared leaf) or in a gap. The caller supplies
                # the byte length; never run past the next function start.
                idx = bisect.bisect_left(pe.starts, rva)
                end = rva + forced_len[rva]
                if idx < len(pe.starts):
                    end = min(end, pe.starts[idx])
            else:
                idx = bisect.bisect_left(pdata_starts, rva)
                end = pdata_starts[idx] if idx < len(pdata_starts) else text_end
            # An explicit orphan seed can start inside a larger orphan range
            # (for example a tiny helper in the middle of a startup stub).
            # Split the synthesized function at that seed so it becomes a real
            # call target instead of an untranslated interior address.
            j = bisect.bisect_right(orphan_seeds, rva)
            if j < len(orphan_seeds):
                end = min(end, orphan_seeds[j])
            if end <= rva:
                return None
            pe.funcs.insert(idx, (rva, end, 0))
            pe.starts.insert(idx, rva)
            masks.insert(idx, 0)
            flags.insert(idx, 1 << 30)   # synthetic: never TLS-skipped
            seen.insert(idx, True)
            cached = orphan_cache.get(rva)
            if cached and len(cached) == 2 and cached[0] == end:
                names = cached[1]
            else:
                names = []
                for _rva, mn, _ops, _sz in iter_func_range(pe, rva, end):
                    if mn.startswith("lock "):
                        mn = mn[5:]
                    names.append(mn)
                orphan_cache[rva] = [end, names]
                orphan_dirty = True
            m = 0
            for mn in names:
                i = mn_id.get(mn)
                if i is None:
                    i = len(mn_id)
                    mn_id[mn] = i
                m |= 1 << i
            masks[idx] = m
            print("orphan function: 0x%x..0x%x (%d bytes)" % (rva, end, end - rva))
            return idx

        pdata_starts = list(pe.starts)
        orphan_seeds = sorted({r for r in want
                              if text_start <= r < text_end
                              and r not in pe.starts
                              and pe.func_index(r) < 0
                              and not (have and r in have)})
        for rva in sorted(want):
            add_orphan(rva)
        frontier = set(want)
        while frontier:
            new = set()
            for rva in list(frontier):
                fi = pe.func_index(rva)
                if fi < 0 or pe.funcs[fi][0] != rva:
                    continue
                for t in direct_call_targets(pe, fi):
                    if t in pe.starts or pe.func_index(t) >= 0:
                        continue
                    if add_orphan(t) is not None:
                        new.add(t)
                        want.add(t)
            frontier = new
        id2mn = {v: k for k, v in mn_id.items()}
        if orphan_dirty and orphan_cache_path:
            try:
                json.dump({str(k): v for k, v in orphan_cache.items()},
                          open(orphan_cache_path, "w", encoding="utf-8"))
                print("orphan cache: %d ranges -> %s"
                      % (len(orphan_cache), orphan_cache_path))
            except Exception as e:
                print("orphan cache write failed: %s" % e)

    sup_mask = 0
    for mn in SUPPORTED:
        if mn in mn_id:
            sup_mask |= 1 << mn_id[mn]

    cands = []
    stats = Counter()
    for fi, (b, en, _u) in enumerate(pe.funcs):
        if not seen[fi]:
            continue
        if have and b in have:
            stats["have"] += 1
            continue
        size = en - b
        m = masks[fi]
        if size < args.min_size or size > args.max_size:
            stats["size"] += 1
            continue
        if m & ~sup_mask:
            stats["isa"] += 1
            continue
        if args.leaf_only:
            # no call in mask
            call_bit = (1 << mn_id["call"]) if "call" in mn_id else 0
            if m & call_bit:
                stats["call"] += 1
                continue
        cands.append((size, fi))

    print("functions with code: %d" % sum(1 for s in seen if s))
    print("supported candidates: %d (%.2f%%)" % (len(cands), 100.0 * len(cands) / max(1, sum(1 for s in seen if s))))
    print("skipped: %s" % dict(stats))
    print("candidate bytes: %d" % sum(s for s, _ in cands))
    if args.stats:
        return
    if args.scan_only:
        print("scan-only: cache is ready")
        return

    cands.sort()
    if args.rva_file:
        chosen = [(s, fi) for s, fi in cands
                  if pe.funcs[fi][0] in want
                  and not (have and pe.funcs[fi][0] in have)]
        print("rva-file: %d requested, %d translatable" % (len(want), len(chosen)))
    else:
        chosen = cands[args.skip:args.skip + args.limit]
    selected_fi = {fi for _s, fi in chosen}
    selected_rvas = known if known else {pe.funcs[fi][0] for fi in selected_fi}
    print("translating %d functions (%.2f%% of candidates)" % (len(chosen), 100.0 * len(chosen) / max(1, len(cands))))

    funcs = pass2_capstone(pe, selected_fi) if engine == "capstone" else pass2(pe, selected_fi)

    os.makedirs(args.outdir, exist_ok=True)
    parts = []
    parts.append('#include "runtime.h"\n')
    if imports:
        parts.append('#include "imports.h"\n')
    parts.append("/* forward declarations */")
    decl = {pe.funcs[fi][0] for fi in selected_fi}
    for fi in sorted(selected_fi, key=lambda f: pe.funcs[f][0]):
        parts.append("void f_%x(cpu_t *c);" % pe.funcs[fi][0])
    for rva in sorted((known or set()) - decl):
        parts.append("void f_%x(cpu_t *c);" % rva)
    parts.append("")
    ok = 0
    fail = Counter()
    # Pass 1: decide which functions translate, so that a direct call to a
    # failed function becomes xr_missing instead of a dangling symbol.
    ok_rvas = set()
    # The callable set pass 2 uses is have|ok_rvas, and ok_rvas is always a
    # subset of selected_rvas. Emitting pass 1 against have|selected_rvas
    # therefore produces exactly the pass-2 bodies whenever nothing fails,
    # which is the normal case (measured: 26,366 translated, 0 failed). Keep
    # the bodies and skip the second emission pass; a run with failures falls
    # back to re-emitting with the corrected set.
    if have is not None:
        pass1_callable = have | selected_rvas
    else:
        pass1_callable = known if known else selected_rvas
    bodies = {}
    for fi in sorted(selected_fi, key=lambda f: pe.funcs[f][0]):
        rva = pe.funcs[fi][0]
        if fi not in funcs:
            fail["parse"] += 1
            continue
        try:
            bodies[rva] = Emitter(fi, funcs.get(fi, []), pe, pass1_callable,
                                  imports, thunks).run()
            ok_rvas.add(rva)
        except Unsupported as e:
            fail[str(e)] += 1
        except Exception as e:
            fail["internal:%s" % type(e).__name__] += 1
            print("  internal error at 0x%x: %s: %s" % (rva, type(e).__name__, e))
            if os.environ.get("RECOMP_TRACEBACK"):
                traceback.print_exc()

    # Pass 2: emit bodies using the final callable set.
    if have is not None:
        callable_rvas = have | ok_rvas
    else:
        callable_rvas = known if known else ok_rvas
    reuse = (not fail) and callable_rvas == pass1_callable
    for fi in sorted(selected_fi, key=lambda f: pe.funcs[f][0]):
        rva = pe.funcs[fi][0]
        if rva not in ok_rvas:
            continue
        if reuse:
            body = bodies.get(rva)
        else:
            try:
                body = Emitter(fi, funcs.get(fi, []), pe, callable_rvas, imports, thunks).run()
            except Exception as e:
                fail["internal2:%s" % type(e).__name__] += 1
                print("  internal error (pass2) at 0x%x: %s" % (rva, e))
                if os.environ.get("RECOMP_TRACEBACK"):
                    traceback.print_exc()
                # Keep the symbol defined for direct callers, but make the failure
                # observable and keep it out of the dispatch table: an indirect
                # call would otherwise jump into a silent empty stub.
                parts.append("void f_%x(cpu_t *c) {" % rva)
                parts.append("    xr_missing(c, 0x%xULL);" % rva)
                parts.append("}")
                parts.append("")
                ok_rvas.discard(rva)
                continue
        parts.append("void f_%x(cpu_t *c) {" % rva)
        parts.append(body if body else "    (void)c;")
        parts.append("}")
        parts.append("")
        ok += 1
    print("translated: %d, failed: %d" % (ok, sum(fail.values())))
    if fail:
        print("failures:", dict(fail.most_common(10)))

    if not os.environ.get("RECOMP_NO_DISPATCH"):
        parts.append("const unsigned xr_dispatch_count = %d;" % len(ok_rvas))
        parts.append("const xr_dispatch_entry xr_dispatch_table[] = {")
        for rva in sorted(ok_rvas):
            parts.append("  {0x%xu, f_%x}," % (rva, rva))
        parts.append("};")

    out = os.path.join(args.outdir, "recomp.c")
    open(out, "w", encoding="utf-8").write("\n".join(parts) + "\n")
    json.dump(sorted(ok_rvas), open(os.path.join(args.outdir, "ok.json"), "w",
                                    encoding="utf-8"))
    print("wrote", out, os.path.getsize(out), "bytes")


if __name__ == "__main__":
    main()
