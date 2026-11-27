#!/usr/bin/env python3
"""
name_hot.py - annotate the hottest functions with imports and string references.

Read-only static analysis. The binary is never executed.

Input : hot_rank.json (produced by hot_rank.py)
Output: hot_named.json + console table

For each hot function it collects:
  - imported functions called through the IAT (D3D12, Bink, FSR, DStorage, CRT...)
  - printable strings referenced by RIP-relative LEA/MOV
  - direct call targets that are themselves hot functions
"""
import json
import re
import struct
import subprocess
import sys
from collections import Counter

EXE = r"game.exe"
HOT = r"build\recomp\hot_rank.json"
OUT = r"build\recomp\hot_named.json"
OBJDUMP = r"llvm-objdump"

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
            if off < len(d):
                return off
    return None


# ---- imports ---------------------------------------------------------------
iat = {}
try:
    imp_rva, imp_size = dirs[1]
    o = rva2off(imp_rva)
    k = 0
    while True:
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
except Exception as ex:
    print("import parse error:", ex)

# ---- direct call targets ---------------------------------------------------
hot = json.load(open(HOT, encoding="utf-8"))
top = hot[:250]
wanted = {r["rva"] for r in top}
by_rva = {r["rva"]: r for r in hot}

inst_re = re.compile(r"^\s*([0-9a-f]+):\s+([a-zA-Z0-9_.]+)\s*(.*)$")
addr_re = re.compile(r"#\s*(0x[0-9a-fA-F]+)")

info = {r["rva"]: {"imports": Counter(), "strings": [], "calls": Counter()} for r in top}

proc = subprocess.Popen(
    [OBJDUMP, "-d", "--no-show-raw-insn", "--x86-asm-syntax=intel", EXE],
    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    encoding="latin-1", bufsize=1 << 20)

funcs = sorted(top, key=lambda r: r["rva"])
starts = [r["rva"] for r in funcs]
lo = 0


def which(rva):
    global lo
    while lo + 1 < len(starts) and starts[lo + 1] <= rva:
        lo += 1
    while lo > 0 and starts[lo] > rva:
        lo -= 1
    r = by_rva.get(starts[lo])
    if r and r["rva"] <= rva < r["rva"] + r["size"]:
        return starts[lo]
    return None


for line in proc.stdout:
    m = inst_re.match(line)
    if not m:
        continue
    rva = int(m.group(1), 16) - image_base
    fi = which(rva)
    if fi is None:
        continue
    mn = m.group(2).lower()
    rest = m.group(3)
    ops = rest.split("#", 1)[0]
    am = addr_re.search(rest)
    tgt = int(am.group(1), 16) - image_base if am else None
    rec = info[fi]

    if mn in ("call", "callq"):
        if "[" in ops and tgt in iat:
            rec["imports"][iat[tgt]] += 1
        elif tgt in wanted:
            rec["calls"][tgt] += 1
        elif tgt is not None:
            pass
    if mn == "lea" and tgt is not None:
        o = rva2off(tgt)
        if o is None:
            continue
        s = d[o:o + 96]
        z = s.find(b"\0")
        if z >= 4:
            txt = s[:z]
            if all(32 <= c < 127 or c in (9, 10, 13) for c in txt):
                t = txt.decode("latin-1").strip()
                if len(t) >= 4 and t not in rec["strings"]:
                    rec["strings"].append(t[:80])

proc.wait()

out = []
for r in top:
    rec = info[r["rva"]]
    row = dict(r)
    row["imports"] = rec["imports"].most_common(12)
    row["strings"] = rec["strings"][:14]
    row["hot_calls"] = rec["calls"].most_common(8)
    out.append(row)

json.dump(out, open(OUT, "w", encoding="utf-8"), indent=2)

print("IAT slots mapped:", len(iat))
print("annotated:", len(out))
print()
print("%-12s %6s %6s %6s %5s %5s  %s" % ("rva", "size", "insn", "loop", "vec", "lock", "hints"))
for row in out[:60]:
    hints = []
    if row["imports"]:
        hints.append("IMP:" + ",".join(n.split("!")[-1] for n, _ in row["imports"][:3]))
    if row["strings"]:
        hints.append("STR:" + " | ".join(row["strings"][:3]))
    print("0x%08x %6d %6d %6d %5d %5d  %s" % (
        row["rva"], row["size"], row["insn"], row["loop_insns"], row["vec"],
        row["atomic"], "  ".join(hints)[:170]))
print("wrote", OUT)
