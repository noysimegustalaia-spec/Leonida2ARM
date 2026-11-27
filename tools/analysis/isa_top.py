#!/usr/bin/env python3
"""Rank blocking mnemonics with the live SUPPORTED set and compute the greedy
unlock curve: how many .pdata functions become translatable after each new
mnemonic, in the best order.

Writes build/recomp/isa_top.json and prints the top table.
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
OUT = os.path.join(ROOT, r"build\recomp\isa_top.json")


def main():
    pe = PE(EXE)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = False

    have = set()
    for path in (os.path.join(ROOT, r"build\entry_test\ok.json"),
                 os.path.join(ROOT, r"build\recomp\extra\ok.json")):
        if os.path.exists(path):
            for x in json.load(open(path, encoding="utf-8")):
                have.add(int(x, 16) if isinstance(x, str) else int(x))

    occ = collections.Counter()
    blocked_sets = []          # frozenset of unsupported mnemonics per function
    size_of_set = []           # function byte size, parallel
    clean = 0
    undecoded = 0
    total = 0

    for b, en, _u in pe.funcs:
        if en <= b or b in have:
            continue
        total += 1
        off = pe.rva2off(b)
        n = en - b
        if off is None or off < 0 or off + 4 > len(pe.d):
            undecoded += 1
            continue
        code = pe.d[off:off + n]
        bad = set()
        try:
            for ins in md.disasm(code, b):
                mn = ins.mnemonic
                if mn.startswith("lock "):
                    mn = mn[5:]   # pass1_capstone strips it; the translator
                                  # never sees the prefix.
                if mn.startswith("rep "):
                    mn = mn[4:]
                if mn not in SUPPORTED:
                    bad.add(mn)
                    occ[mn] += 1
        except Exception:
            undecoded += 1
            continue
        if bad:
            blocked_sets.append(frozenset(bad))
            size_of_set.append(n)
        else:
            clean += 1

    blocked = len(blocked_sets)

    # Greedy: each round add the mnemonic that makes the most still-blocked
    # functions fully supported. Ties by occurrence count.
    remaining = list(range(len(blocked_sets)))
    solved = set()
    curve = []
    while len(curve) < 80:
        gain = collections.Counter()
        for i in remaining:
            need = blocked_sets[i] - solved
            if len(need) == 1:
                gain[next(iter(need))] += 1
        if not gain:
            break
        best = max(gain.items(), key=lambda kv: (kv[1], occ[kv[0]], kv[0]))
        mn, g = best
        curve.append({"mnemonic": mn, "functions": g,
                      "occurrences": occ[mn],
                      "cumulative": sum(c["functions"] for c in curve) + g})
        solved.add(mn)
        remaining = [i for i in remaining if blocked_sets[i] - solved]

    # Top list: blocked-function count if implemented alone, plus occurrences.
    alone = collections.Counter()
    for s in blocked_sets:
        if len(s) == 1:
            alone[next(iter(s))] += 1

    top = []
    for mn, c in occ.most_common(250):
        top.append({"mnemonic": mn, "occurrences": c,
                    "blocks_alone": alone.get(mn, 0),
                    "supported_now": mn in SUPPORTED})

    out = {
        "functions_considered": total,
        "functions_clean": clean,
        "functions_blocked": blocked,
        "functions_undecoded": undecoded,
        "distinct_blockers": len(occ),
        "multi_blocker_functions": blocked - sum(alone.values()),
        "top": top,
        "greedy_curve": curve,
        "greedy_total_unlocked": sum(c["functions"] for c in curve),
        "greedy_remaining": len(remaining),
    }
    json.dump(out, open(OUT, "w", encoding="utf-8"), indent=1)

    print("considered %d  clean %d  blocked %d  undecoded %d"
          % (total, clean, blocked, undecoded))
    print("distinct blockers %d   blocked by a single mnemonic %d"
          % (len(occ), sum(alone.values())))
    print()
    print("== greedy unlock curve ==")
    for c in curve[:60]:
        print("%-22s +%6d  acum %6d   (occ %d)"
              % (c["mnemonic"], c["functions"], c["cumulative"], c["occurrences"]))
    print()
    print("total unlocked by first %d mnemonics: %d / %d"
          % (len(curve), out["greedy_total_unlocked"], blocked))
    print()
    print("== top 60 by blocking function count ==")
    print("%-22s %10s %10s" % ("mnemonic", "funcs", "occ"))
    for t in top[:60]:
        print("%-22s %10d %10d" % (t["mnemonic"], t["blocks_alone"], t["occurrences"]))


if __name__ == "__main__":
    main()
