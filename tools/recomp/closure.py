#!/usr/bin/env python3
"""closure.py - static call-graph closure for the recompiled startup.

Seeds: the PE entry point, the CRT initializer tables (__xi_a/__xc_a) and any
extra RVAs given on the command line. Follows direct `call`/`jmp imm` targets
that land on a .pdata function start (and synthesizes ranges for call targets
with no .pdata entry, matching recomp.py's orphan handling).

Read-only: the binary is never executed.

Usage:
  python tools/recomp/closure.py <exe> --entry 56a1ec8 -o build/recomp/closure.json
"""
import argparse
import bisect
import json
import struct
import sys

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
import recomp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("exe")
    ap.add_argument("--entry", default="56a1ec8")
    ap.add_argument("--seed", action="append", default=[],
                    help="extra RVA (hex) to seed")
    ap.add_argument("--no-crt-tables", action="store_true")
    ap.add_argument("--max", type=int, default=400000)
    ap.add_argument("-o", "--out", default="build/recomp/closure.json")
    args = ap.parse_args()

    pe = recomp.PE(args.exe)
    starts = list(pe.starts)
    text_lo = text_hi = None
    for name, va, vs, rp, rs in pe.sections:
        if name == ".text":
            text_lo, text_hi = va, va + max(vs, rs)

    def is_start(rva):
        i = bisect.bisect_left(starts, rva)
        return i < len(starts) and starts[i] == rva

    seeds = set()
    seeds.add(int(args.entry, 16))
    for s in args.seed:
        seeds.add(int(s, 16))

    # CRT initializer tables: entries are absolute VAs in the file image.
    tables = []
    if not args.no_crt_tables:
        # Locate them from the startup code itself: `lea rcx/rdx` before the
        # _initterm_e/_initterm thunk calls in __scrt_common_main.
        import capstone
        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        raw = open(args.exe, "rb").read()
        base = pe.image_base
        # Known addresses from the disassembly of 0x56a1d54; keep them explicit
        # so this tool does not depend on thunk RVAs.
        for lo, hi, label in (
                (0x67919e8, 0x6791a08, "__xi"),
                (0x678f680, 0x6791958, "__xc")):
            n = 0
            for p in range(lo, hi, 8):
                off = pe.rva2off(p)
                va = struct.unpack_from("<Q", raw, off)[0]
                if not va:
                    continue
                rva = (va - base) & 0xffffffffffffffff
                if text_lo <= rva < text_hi:
                    seeds.add(rva)
                    n += 1
            tables.append((label, n))
            print("%s table: %d function seeds" % (label, n))

    def calls_in_range(b, e):
        out = set()
        for _rva, mn, ops, _sz in recomp.iter_func_range(pe, b, e):
            if mn not in ("call", "jmp"):
                continue
            s = ops.strip()
            if not s or s.startswith(("qword", "dword")):
                continue
            try:
                v = recomp.parse_imm(s)
            except ValueError:
                continue
            out.add((v - pe.image_base) & 0xffffffffffffffff)
        return out

    known = set()
    orphans = []
    queue = sorted(seeds)
    seen = set()
    while queue:
        rva = queue.pop()
        if rva in seen:
            continue
        seen.add(rva)
        if not (text_lo <= rva < text_hi):
            continue
        i = bisect.bisect_left(starts, rva)
        if i < len(starts) and starts[i] == rva:
            known.add(rva)
            b, e = pe.funcs[i][0], pe.funcs[i][1]
        else:
            # orphan: synthesize a range to the next known start
            end = starts[i] if i < len(starts) else text_hi
            if end <= rva:
                continue
            orphans.append((rva, end))
            b, e = rva, end
        for t in calls_in_range(b, e):
            if not (text_lo <= t < text_hi):
                continue
            if t in seen:
                continue
            ti = bisect.bisect_left(starts, t)
            if ti < len(starts) and starts[ti] == t:
                queue.append(t)
                continue
            # Interior entry points are only queued when explicitly seeded;
            # following them transitively explodes the closure (every MSVC
            # folded entry pulls its whole containing range).

        if len(seen) > args.max:
            print("ABORT: closure exceeded %d functions" % args.max)
            return 2

    out = sorted(known | {o[0] for o in orphans})
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(["0x%x" % r for r in out], f, indent=0)
    print("closure: %d functions (%d orphans), %d seeds"
          % (len(out), len(orphans), len(seeds)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
