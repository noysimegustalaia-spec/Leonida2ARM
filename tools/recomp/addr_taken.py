#!/usr/bin/env python3
"""
addr_taken.py - which functions have their address stored in static data?

Indirect calls (vtables, callback tables, dispatch arrays) are the wall that
stops the direct call graph at 117 functions. This tool measures the candidate
set: 8-byte aligned pointers in data sections that point at a .pdata function
start (or anywhere in .text).

Static only. The binary is never executed.
"""
import json
import struct
import sys

EXE = sys.argv[1] if len(sys.argv) > 1 else r"game.exe"
OUT = sys.argv[2] if len(sys.argv) > 2 else r"build\recomp\addr_taken.json"

d = open(EXE, "rb").read()
e = struct.unpack_from("<I", d, 0x3C)[0]
coff = e + 4
opt = coff + 20
nsec = struct.unpack_from("<H", d, coff + 2)[0]
optsz = struct.unpack_from("<H", d, coff + 16)[0]
sec = opt + optsz
image_base = struct.unpack_from("<Q", d, opt + 24)[0]
size_image = struct.unpack_from("<I", d, opt + 56)[0]
ndirs = struct.unpack_from("<I", d, opt + 108)[0]
dirs = [struct.unpack_from("<II", d, opt + 112 + i * 8) for i in range(ndirs)]
sections = []
for i in range(nsec):
    o = sec + i * 40
    name = d[o:o + 8].rstrip(b"\0").decode("latin-1")
    vs, va, rs, rp = struct.unpack_from("<IIII", d, o + 8)
    sections.append((name, va, vs, rp, rs))

pdata_rva, pdata_size = dirs[3]


def rva2off(rva):
    for name, va, vs, rp, rs in sections:
        if va <= rva < va + max(vs, rs):
            return rp + rva - va
    return None


funcs = []
po = rva2off(pdata_rva)
for i in range(pdata_size // 12):
    b, en, u = struct.unpack_from("<III", d, po + i * 12)
    if b:
        funcs.append((b, en))
funcs.sort()
starts = [f[0] for f in funcs]
N = len(funcs)
print("functions:", N, "image base: 0x%x" % image_base)

text = next(s for s in sections if s[0] == ".text")
text_lo, text_hi = text[1], text[1] + text[2]
print("text: 0x%x..0x%x" % (text_lo, text_hi))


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


from collections import Counter
hit_start = Counter()   # function start -> count
hit_inside = Counter()  # pointer into .text but not a start
by_section = Counter()
total_ptrs = 0
scanned = 0

for name, va, vs, rp, rs in sections:
    if name in (".text", ".pdata", ".reloc"):
        continue
    n = min(vs, rs)
    if n < 8 or rp == 0:
        continue
    scanned += n
    base = rp
    for off in range(0, n - 7, 8):
        v = struct.unpack_from("<Q", d, base + off)[0]
        if v < image_base or v >= image_base + text_hi:
            continue
        total_ptrs += 1
        rva = v - image_base
        if rva < text_lo or rva >= text_hi:
            continue
        fi = func_index(rva)
        if fi >= 0 and starts[fi] == rva:
            hit_start[starts[fi]] += 1
            by_section[name] += 1
        elif fi >= 0:
            hit_inside[starts[fi]] += 1

print("data bytes scanned:", scanned)
print("8-byte pointers into image text:", total_ptrs)
print("pointers to function starts:", sum(hit_start.values()),
      "unique functions:", len(hit_start))
print("pointers inside a function (not start):", sum(hit_inside.values()),
      "unique functions:", len(hit_inside))
print("by section:", dict(by_section))

hot = json.load(open(r"build\recomp\hot_rank.json"))
rank_of = {r["rva"]: i + 1 for i, r in enumerate(hot)}
print("\n%-4s %-10s %-8s %-8s" % ("#", "rva", "start", "inside"))
for r in hot[:20]:
    rva = r["rva"]
    print("%-4d 0x%08x %-8d %-8d" % (rank_of[rva], rva,
          hit_start.get(rva, 0), hit_inside.get(rva, 0)))

print("\ntop 30 by static address references:")
for rva, c in hit_start.most_common(30):
    print("  0x%08x  refs=%-5d rank=%s" % (rva, c, rank_of.get(rva, "-")))

json.dump({
    "image_base": image_base,
    "text_lo": text_lo,
    "text_hi": text_hi,
    "functions": N,
    "data_bytes_scanned": scanned,
    "pointers_into_text": total_ptrs,
    "pointers_to_starts": sum(hit_start.values()),
    "unique_start_targets": len(hit_start),
    "pointers_inside_function": sum(hit_inside.values()),
    "unique_inside_targets": len(hit_inside),
    "by_section": dict(by_section),
    "top": [{"rva": rva, "refs": c, "rank": rank_of.get(rva)} for rva, c in hit_start.most_common(200)],
    "hot20": [{"rank": rank_of[r["rva"]], "rva": r["rva"],
               "start_refs": hit_start.get(r["rva"], 0),
               "inside_refs": hit_inside.get(r["rva"], 0)} for r in hot[:20]],
}, open(OUT, "w"), indent=1)
print("\nwrote", OUT)
