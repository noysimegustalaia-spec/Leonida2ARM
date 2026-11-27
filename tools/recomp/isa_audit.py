#!/usr/bin/env python3
"""Audit admission -> emitter for named mnemonics, on real bytes.

For each requested mnemonic, find one real occurrence in .text, run the
translator on exactly that instruction and report the emitted C.  This is the
only check that proves an entry in SUPPORTED actually has a code path; the
literal-grep audit is a heuristic.

Usage:
    python tools/recomp/isa_audit.py vpabsd vphsubd ... [--all-blockers]
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import recomp  # noqa: E402


def find_first(pe, wanted, cache_path, limit_bytes=None):
    """First real occurrence of each mnemonic, using the pass1 scan masks.

    A linear sweep from the start of .text is not enough: MSVC pads between
    functions with int3 runs and data, so many mnemonics only decode when the
    sweep restarts at a function entry.  The pass1 cache already stores which
    functions contain which mnemonic, so decode only the candidates.
    """
    got = {}
    if cache_path and os.path.exists(cache_path):
        d = json.load(open(cache_path, encoding="utf-8"))
        mn_id = d["mn_id"]
        masks = d["masks"]
        # rep-prefixed spellings decode as one token; map both ways
        alias = {}
        for mn in wanted:
            i = mn_id.get(mn)
            if i is None:
                for k in ("rep " + mn, "repe " + mn, "repne " + mn):
                    if k in mn_id:
                        i = mn_id[k]
                        break
            if i is not None:
                alias[mn] = 1 << i
        left = set(alias)
        for fi, m in enumerate(masks):
            if not left:
                break
            hit = [mn for mn, bit in alias.items() if (m & bit) and mn not in got]
            if not hit:
                continue
            hit = set(hit)
            for rva, mn, ops, sz in recomp.iter_func(pe, fi):
                mn2 = mn[5:] if mn.startswith("lock ") else mn
                for pre in ("rep ", "repe ", "repne "):
                    if mn2.startswith(pre):
                        mn2 = mn2[len(pre):]
                if mn2 in hit:
                    got[mn2] = (rva, sz)
                    hit.discard(mn2)
                    left.discard(mn2)
                if not hit:
                    break
        return got, left

    md = recomp.capstone_md()
    start, size = 0, 0
    for name, va, vsize, raw_off, raw_size in pe.sections:
        if name == ".text":
            start, size = va, min(vsize, raw_size)
            break
    if limit_bytes:
        size = min(size, limit_bytes)
    data = recomp.code_slice(pe, start, size)
    left = set(wanted)
    pos = 0
    while pos < len(data) and left:
        got_any = False
        for ins in md.disasm(data[pos:], pe.image_base + start + pos):
            got_any = True
            mn = ins.mnemonic
            if mn.startswith("lock "):
                mn = mn[5:]
            if mn in left:
                left.discard(mn)
                got[mn] = (ins.address - pe.image_base, ins.size)
                if not left:
                    break
            pos = ins.address - (pe.image_base + start) + ins.size
        if not got_any:
            pos += 1
    return got, left


def translate_one(pe, rva, size):
    """Run the emitter over exactly one instruction; return C or the error."""
    insns = []
    for r, mn, ops, sz in recomp.iter_func_range(pe, rva, rva + size):
        insns.append(recomp.Insn(r, sz, mn.lower(), ops, ops, ""))
    for ins in insns:
        parts = recomp.split_ops(ins.text)
        ins.ops = [recomp.parse_operand(p, None, ins.comment, ins.rva, ins.size)
                   for p in parts]
    em = recomp.Emitter(-1, insns, pe, set())
    return em.run(), insns[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mnemonics", nargs="*")
    ap.add_argument("--all-blockers", action="store_true")
    ap.add_argument("--limit-mb", type=int, default=0)
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    exe = r"game.exe"
    exe = os.path.abspath(exe)
    pe = recomp.PE(exe)

    wanted = list(args.mnemonics)
    if args.all_blockers:
        p = os.path.join(os.path.dirname(HERE), "..", "build", "recomp",
                         "isa_top.json")
        d = json.load(open(p, encoding="utf-8"))
        wanted += [b["mnemonic"] for b in d.get("top", [])]
    # legacy two-operand spellings are rewritten to v<mn> by LEGACY2
    extra = set()
    for mn in wanted:
        if mn in recomp.LEGACY2 and not mn.startswith("v"):
            extra.add("v" + mn)
    wanted = sorted(set(wanted) | extra)

    got, missing = find_first(pe, wanted, args.limit_mb * 1024 * 1024 or None)
    rows = []
    ok = bad = 0
    for mn in wanted:
        if mn not in got:
            rows.append({"mn": mn, "status": "not-found"})
            continue
        rva, size = got[mn]
        try:
            code, ins = translate_one(pe, rva, size)
            rows.append({"mn": mn, "status": "ok", "rva": "0x%x" % rva,
                         "text": "%s %s" % (ins.mn, ins.text),
                         "c": code})
            ok += 1
        except recomp.Unsupported as e:
            rows.append({"mn": mn, "status": "unsupported", "rva": "0x%x" % rva,
                         "text": "%s %s" % (got[mn], e)})
            bad += 1
        except Exception as e:  # parse error etc.
            rows.append({"mn": mn, "status": "error", "rva": "0x%x" % rva,
                         "detail": "%s: %s" % (type(e).__name__, e)})
            bad += 1

    for r in rows:
        if r["status"] == "ok":
            print("OK   %-14s %-34s %s" % (r["mn"], r.get("text", ""),
                                           r["c"].strip().replace("\n", " | ")))
        else:
            print("%-4s %-14s %s" % (r["status"][:4].upper(), r["mn"],
                                     r.get("detail") or r.get("text") or ""))
    print("\nok=%d bad=%d not-found=%d/%d" % (ok, bad, len(missing), len(wanted)))
    if missing:
        print("missing:", " ".join(sorted(missing)))
    if args.json:
        json.dump(rows, open(args.json, "w", encoding="utf-8"), indent=1)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
