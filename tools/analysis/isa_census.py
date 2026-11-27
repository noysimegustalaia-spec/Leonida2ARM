#!/usr/bin/env python3
"""Measure which x86 mnemonics block translation of .pdata functions.

This is a census, not a translator: it decodes each declared function with
capstone and compares every mnemonic against recomp.py's SUPPORTED set. The
result is a function-level ranking, so one rare instruction in a hot function
shows up with the same weight as one rare instruction in a cold one. Use it to
decide which opcodes to implement next.
"""
import collections
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "recomp"))
import capstone  # noqa: E402
from recomp import PE, SUPPORTED  # noqa: E402

ROOT = r"."
EXE = r"game.exe"
OUT = os.path.join(ROOT, r"build\recomp\isa_census.json")


def main():
    pe = PE(EXE)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = False

    have = set()
    p = os.path.join(ROOT, r"build\entry_test\ok.json")
    p2 = os.path.join(ROOT, r"build\recomp\extra\ok.json")
    for path in (p, p2):
        if os.path.exists(path):
            for x in json.load(open(path, encoding="utf-8")):
                have.add(int(x, 16) if isinstance(x, str) else int(x))

    first_blocker = collections.Counter()   # functions whose first bad op is X
    all_bad = collections.Counter()         # every bad mnemonic occurrence
    blocked = 0
    clean = 0
    empty = 0
    samples = collections.defaultdict(list)

    for b, en, _u in pe.funcs:
        if en <= b or b in have:
            continue
        off = pe.rva2off(b)
        n = en - b
        if off is None or off < 0 or off + 4 > len(pe.d):
            empty += 1
            continue
        code = pe.d[off:off + n]
        bad_here = []
        try:
            for ins in md.disasm(code, b):
                if ins.mnemonic not in SUPPORTED:
                    bad_here.append(ins.mnemonic)
                    all_bad[ins.mnemonic] += 1
                    if len(samples[ins.mnemonic]) < 6:
                        samples[ins.mnemonic].append(hex(ins.address))
        except Exception:
            empty += 1
            continue
        if bad_here:
            blocked += 1
            first_blocker[bad_here[0]] += 1
        else:
            clean += 1

    out = {
        "functions_blocked": blocked,
        "functions_clean": clean,
        "functions_undecoded": empty,
        "first_blocker_by_function": first_blocker.most_common(120),
        "all_bad_occurrences": all_bad.most_common(120),
        "samples": {k: v for k, v in samples.items()},
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), indent=1)

    print("blocked %d, clean %d, undecoded %d" % (blocked, clean, empty))
    print("\n== primer mnemonic no soportado por funcion ==")
    for mn, c in first_blocker.most_common(45):
        print("  %-28s %6d   %s" % (mn, c, samples[mn][0] if samples[mn] else ""))
    print("\n== ocurrencias totales ==")
    for mn, c in all_bad.most_common(30):
        print("  %-28s %6d" % (mn, c))
    return 0


if __name__ == "__main__":
    sys.exit(main())
