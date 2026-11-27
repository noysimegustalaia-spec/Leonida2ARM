#!/usr/bin/env python3
"""iat_calls.py - how much of .text talks to the Windows import table.

Scans every CALL/JMP qword ptr [rip+disp] in .text and resolves the target
against the IAT census (tools/pe_imports.py). Reports, per function:
  - functions that call at least one import
  - total import call sites
  - the top imports by call sites

Uses Capstone only for CALL/JMP; everything else is skipped with skipdata so
the sweep stays linear over ~100 MB.
"""
import argparse
import collections
import json
import struct
import sys
import time

from capstone import Cs, CS_ARCH_X86, CS_MODE_64, CS_OP_MEM, CS_OP_IMM


def u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("exe")
    ap.add_argument("--imports", default=r"build\recomp2\imports.json")
    ap.add_argument("-o", "--out", default=r"build\recomp2\iat_calls.json")
    args = ap.parse_args()

    data = open(args.exe, "rb").read()
    pe = u32(data, 0x3C)
    coff = pe + 4
    nsec = struct.unpack_from("<H", data, coff + 2)[0]
    optsz = struct.unpack_from("<H", data, coff + 16)[0]
    opt = coff + 20
    image_base = u64(data, opt + 24)
    secs = []
    so = opt + optsz
    for i in range(nsec):
        o = so + i * 40
        name = data[o:o + 8].rstrip(b"\0").decode("latin-1")
        vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", data, o + 8)
        secs.append((name, vaddr, vsize, raddr, rsize))

    def sec_of(rva):
        for s in secs:
            if s[1] <= rva < s[1] + max(s[2], s[4]):
                return s
        return None

    text = next(s for s in secs if s[0] == ".text")
    tname, tvaddr, tvsize, traddr, trsize = text
    blob = data[traddr:traddr + trsize]

    # .pdata gives exact function ranges (begin/end).
    pdata = next((s for s in secs if s[0] == ".pdata"), None)
    ranges = []
    if pdata:
        _, pvaddr, pvsize, praddr, prsize = pdata
        for o in range(praddr, praddr + prsize, 12):
            begin, end, unwind = struct.unpack_from("<III", data, o)
            if begin and end > begin:
                ranges.append((begin, end))
    ranges.sort()

    imps = json.load(open(args.imports, encoding="utf-8"))["imports"]
    iat = {im["iat_rva"]: (im["dll"], im["name"] or "#%d" % im["ordinal"])
           for im in imps}

    # `call qword ptr [rip+disp32]` is FF 15 + disp32; `jmp` is FF 25. No
    # prefixes are needed for a 64-bit indirect call. Scanning the bytes and
    # accepting only targets that land exactly on an IAT slot is both faster
    # than a full Capstone sweep and free of false positives in practice.
    hits = collections.Counter()      # import -> call sites
    per_func = collections.Counter()  # function begin -> call sites
    import_functions = set()
    total = 0
    t0 = time.time()

    begins = [r[0] for r in ranges]
    import bisect

    def func_of(rva):
        i = bisect.bisect_right(begins, rva) - 1
        if i >= 0 and ranges[i][0] <= rva < ranges[i][1]:
            return ranges[i][0]
        return None

    n = len(blob)
    i = 0
    while True:
        j = blob.find(b"\xff\x15", i)
        k = blob.find(b"\xff\x25", i)
        if j < 0 and k < 0:
            break
        if j < 0:
            pos, is_jmp = k, True
        elif k < 0:
            pos, is_jmp = j, False
        elif j < k:
            pos, is_jmp = j, False
        else:
            pos, is_jmp = k, True
        i = pos + 2
        if pos + 6 > n:
            break
        disp = struct.unpack_from("<i", blob, pos + 2)[0]
        target = tvaddr + pos + 6 + disp
        if target not in iat:
            continue
        dll, name = iat[target]
        hits[(dll, name)] += 1
        total += 1
        fb = func_of(tvaddr + pos)
        if fb is not None:
            per_func[fb] += 1
            import_functions.add(fb)

    elapsed = time.time() - t0
    print("scanned %.1f MB in %.1fs | import call sites %d | functions touching "
          "the IAT %d / %d" % (len(blob) / 1e6, elapsed, total,
                               len(import_functions), len(ranges)))
    print("--- top imports ---")
    for (dll, name), n in hits.most_common(30):
        print("  %-34s %-30s %5d" % (dll, name, n))
    print("--- top functions (rva, sites) ---")
    for fb, n in per_func.most_common(15):
        print("  0x%-8x %d" % (fb, n))

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"call_sites": total,
                   "functions": len(import_functions),
                   "pdata_ranges": len(ranges),
                   "top": [{"dll": d, "name": n, "sites": c}
                           for (d, n), c in hits.most_common()],
                   "function_sites": {"0x%x" % k: v
                                      for k, v in per_func.most_common()}},
                  f, indent=1)


if __name__ == "__main__":
    sys.exit(main())
