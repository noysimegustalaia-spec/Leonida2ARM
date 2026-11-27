#!/usr/bin/env python3
"""
callgraph.py - direct call graph of game.exe from the entry point.

Static only. The binary is never executed.

Outputs:
  - reachable functions / bytes / instructions from the PE entry point
  - strongly connected components (functions on cycles = candidates for per-frame code)
  - depth of each top-hot function and whether it is reachable
  - build/recomp/callgraph.json

Usage:
  python callgraph.py [exe] [out.json] [--entry 0x56a1ec8]
"""
import json
import re
import struct
import subprocess
import sys
from collections import Counter, defaultdict, deque

args = [a for a in sys.argv[1:] if not a.startswith("--")]
entry = 0x56A1EC8
for a in sys.argv[1:]:
    if a.startswith("--entry="):
        entry = int(a.split("=", 1)[1], 16)

EXE = args[0] if len(args) > 0 else r"game.exe"
OUT = args[1] if len(args) > 1 else r"build\recomp\callgraph.json"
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
sizes = [f[1] - f[0] for f in funcs]
N = len(funcs)
print("functions:", N)


def func_index(rva):
    lo, hi = 0, N - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if starts[mid] <= rva:
            lo = mid + 1
        else:
            hi = mid - 1
    if hi >= 0 and starts[hi] <= rva < funcs[hi][1]:
        return hi
    return -1


inst_re = re.compile(r"^\s*([0-9a-f]+):\s+([a-zA-Z0-9_.]+)\s*(.*)$")
edges = defaultdict(set)      # caller -> callees (call and tail jmp)
call_edges = defaultdict(set)
n_insn = [0] * N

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
    if mn in ("call", "callq", "jmp") and ops.startswith("0x"):
        cm = re.match(r"0x([0-9a-f]+)", ops)
        if not cm:
            continue
        tgt = int(cm.group(1), 16) - image_base
        ti = func_index(tgt)
        if ti >= 0 and ti != fi:
            edges[fi].add(ti)
            if mn != "jmp":
                call_edges[fi].add(ti)
proc.wait()
edges = {k: list(v) for k, v in edges.items()}
print("edges:", sum(len(v) for v in edges.values()))

# entry must be a function start or inside one
entry_fi = func_index(entry)
if entry_fi < 0:
    sys.exit("entry 0x%x is not inside any .pdata function" % entry)

# BFS
depth = {entry_fi: 0}
q = deque([entry_fi])
while q:
    u = q.popleft()
    for v in edges.get(u, ()):
        if v not in depth:
            depth[v] = depth[u] + 1
            q.append(v)
print("reachable:", len(depth), "(%.2f%%)" % (100.0 * len(depth) / N))
print("reachable bytes:", sum(sizes[i] for i in depth))
print("reachable insns:", sum(n_insn[i] for i in depth))
print("max depth:", max(depth.values()))

# Kosaraju, iterative
seen = bytearray(N)
order = []
for root in depth:
    if seen[root]:
        continue
    stack = [(root, 0)]
    seen[root] = 1
    while stack:
        u, idx = stack[-1]
        nbrs = edges.get(u)
        if nbrs and idx < len(nbrs):
            v = nbrs[idx]
            stack[-1] = (u, idx + 1)
            if not seen[v] and v in depth:
                seen[v] = 1
                stack.append((v, 0))
        else:
            order.append(u)
            stack.pop()

rev = defaultdict(set)
for u in depth:
    for v in edges.get(u, ()):
        if v in depth:
            rev[v].add(u)

comp = {}
sccs = []
for root in reversed(order):
    if root in comp:
        continue
    cid = len(sccs)
    members = []
    stack = [root]
    comp[root] = cid
    while stack:
        u = stack.pop()
        members.append(u)
        for v in rev.get(u, ()):
            if v not in comp:
                comp[v] = cid
                stack.append(v)
    sccs.append(members)

cyclic = []
for members in sccs:
    if len(members) > 1:
        cyclic.append(members)
    elif len(members) == 1 and members[0] in edges.get(members[0], ()):
        cyclic.append(members)

print("sccs:", len(sccs), "cyclic sccs:", len(cyclic))
print("functions on cycles:", sum(len(c) for c in cyclic))

# hot functions
hot = json.load(open(r"build\recomp\hot_rank.json"))
rank_of = {r["rva"]: i + 1 for i, r in enumerate(hot)}
print("\n%-4s %-10s %-6s %-6s %-8s %s" % ("#", "rva", "reach", "depth", "cycle", "callers(reach/total)"))
rows = []
for r in hot[:20]:
    rva = r["rva"]
    fi = func_index(rva)
    callers = [u for u in depth if fi in edges.get(u, ())]
    total_callers = sum(1 for u in range(N) if fi in edges.get(u, ()))
    on_cycle = any(fi in c for c in cyclic) if fi in comp else False
    rows.append({
        "rank": rank_of[rva], "rva": rva, "reachable": fi in depth,
        "depth": depth.get(fi), "on_cycle": on_cycle,
        "callers_reachable": len(callers), "callers_total": total_callers,
    })
    print("%-4d 0x%08x %-6s %-6s %-8s %d/%d" % (
        rank_of[rva], rva, "yes" if fi in depth else "no",
        depth.get(fi, "-"), "yes" if on_cycle else "no",
        len(callers), total_callers))

# biggest cyclic components by bytes
big = sorted(cyclic, key=lambda c: -sum(sizes[i] for i in c))[:10]
print("\ntop cyclic components:")
for c in big:
    print("  size=%4d bytes=%8d insns=%8d  first=%s" % (
        len(c), sum(sizes[i] for i in c), sum(n_insn[i] for i in c),
        ", ".join("0x%08x" % starts[i] for i in c[:4])))

json.dump({
    "entry_rva": entry,
    "entry_function": starts[entry_fi],
    "functions": N,
    "reachable": len(depth),
    "reachable_bytes": sum(sizes[i] for i in depth),
    "reachable_insns": sum(n_insn[i] for i in depth),
    "max_depth": max(depth.values()),
    "cyclic_sccs": len(cyclic),
    "functions_on_cycles": sum(len(c) for c in cyclic),
    "hot": rows,
    "top_cyclic": [
        {"size": len(c), "bytes": sum(sizes[i] for i in c),
         "insns": sum(n_insn[i] for i in c),
         "members": ["0x%08x" % starts[i] for i in c[:32]]}
        for c in big
    ],
    "depth": {"0x%08x" % starts[i]: depth[i] for i in depth},
}, open(OUT, "w"), indent=1)
print("\nwrote", OUT)
