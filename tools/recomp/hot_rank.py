#!/usr/bin/env python3
"""
hot_rank.py - static hot-function ranking for game.exe.

NOT a runtime profile. It ranks by static proxies:
  - instruction count and size
  - loop weight (instructions inside backward-edge ranges)
  - fan-in (how many direct calls target the function)
  - fan-out (direct calls made)
  - atomic/lock sites (contention risk)
  - vector instruction density (NEON translation cost)

Read-only. The binary is never executed.
"""
import json
import re
import struct
import subprocess
import sys
from collections import Counter, defaultdict

EXE = sys.argv[1] if len(sys.argv) > 1 else r"game.exe"
OUT = sys.argv[2] if len(sys.argv) > 2 else r"build\recomp\hot_rank.json"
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


inst_re = re.compile(r"^\s*([0-9a-f]+):\s+([a-zA-Z0-9_.]+)\s*(.*)$")

n_insn = Counter()
n_mem = Counter()
n_vec = Counter()
n_atomic = Counter()
n_calls = Counter()
n_branch = Counter()
addrs = defaultdict(list)
backedges = defaultdict(list)
call_targets = Counter()

proc = subprocess.Popen(
    [OBJDUMP, "-d", "--no-show-raw-insn", "--x86-asm-syntax=intel", EXE],
    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    encoding="latin-1", bufsize=1 << 20)

for line in proc.stdout:
    m = inst_re.match(line)
    if not m:
        continue
    rva = int(m.group(1), 16) - image_base
    mn = m.group(2).lower()
    ops = m.group(3).split("#", 1)[0].strip()
    fi = func_index(rva)
    if fi < 0:
        continue
    n_insn[fi] += 1
    addrs[fi].append(rva)
    if "ptr [" in ops:
        n_mem[fi] += 1
    if mn.startswith("v") or "xmm" in ops or "ymm" in ops:
        n_vec[fi] += 1
    if mn in ("lock", "cmpxchg", "xadd"):
        n_atomic[fi] += 1
    if mn in ("call", "callq"):
        n_calls[fi] += 1
        cm = re.match(r"0x([0-9a-f]+)", ops)
        if cm:
            call_targets[int(cm.group(1), 16) - image_base] += 1
    if mn == "jmp" or (mn.startswith("j") and mn != "jmp"):
        n_branch[fi] += 1
        cm = re.match(r"0x([0-9a-f]+)", ops)
        if cm:
            tgt = int(cm.group(1), 16) - image_base
            b, en, _u = funcs[fi]
            if b <= tgt < rva:
                backedges[fi].append((tgt, rva))

proc.wait()

rows = []
for fi, (b, en, _u) in enumerate(funcs):
    if not n_insn[fi]:
        continue
    size = en - b
    # loop instructions: union of [tgt, rva] ranges, approximate by counting
    # instructions whose address falls in any range
    ranges = backedges[fi]
    loop_insns = 0
    if ranges:
        alist = addrs[fi]
        for a in alist:
            for (s, e2) in ranges:
                if s <= a <= e2:
                    loop_insns += 1
                    break
    fan_in = call_targets.get(b, 0)
    rows.append({
        "rva": b,
        "size": size,
        "insn": n_insn[fi],
        "mem": n_mem[fi],
        "vec": n_vec[fi],
        "atomic": n_atomic[fi],
        "calls": n_calls[fi],
        "fan_in": fan_in,
        "branches": n_branch[fi],
        "backedges": len(ranges),
        "loop_insns": loop_insns,
    })

# heuristic priority: loop work, centrality, atomics, translation cost
for r in rows:
    r["priority"] = (
        (r["insn"] + 4 * r["loop_insns"])
        * (1.0 + min(r["fan_in"], 64) / 8.0)
        + 60.0 * r["atomic"]
        + 6.0 * r["calls"]
        + 0.25 * r["vec"]
    )

rows.sort(key=lambda r: -r["priority"])

print("functions ranked: %d" % len(rows))
print("\n== TOP 30 by heuristic priority ==")
print("%-12s %7s %7s %7s %7s %6s %6s %6s %7s" % (
    "rva", "size", "insn", "loop", "vec", "atomic", "calls", "fan-in", "score"))
for r in rows[:30]:
    print("0x%08x %7d %7d %7d %7d %6d %6d %6d %7.0f" % (
        r["rva"], r["size"], r["insn"], r["loop_insns"], r["vec"],
        r["atomic"], r["calls"], r["fan_in"], r["priority"]))

def top(key, n=20, label=None):
    print("\n== TOP %d by %s ==" % (n, label or key))
    for r in sorted(rows, key=lambda x: -x[key])[:n]:
        print("  0x%08x  %-8s size=%-6d insn=%-5d loop=%-5d vec=%-5d atomic=%-3d calls=%-4d fan_in=%d" % (
            r["rva"], key + "=" + str(r[key]), r["size"], r["insn"], r["loop_insns"],
            r["vec"], r["atomic"], r["calls"], r["fan_in"]))

top("insn", 20, "instruction count")
top("loop_insns", 20, "loop weight")
top("fan_in", 20, "fan-in (direct callers)")
top("atomic", 20, "atomic sites")
top("vec", 20, "vector instructions")

json.dump(rows[:500], open(OUT, "w", encoding="utf-8"), indent=2)
print("\nwrote", OUT)
