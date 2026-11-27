#!/usr/bin/env python3
"""harvest_to_seeds.py - turn an XRH1 harvest dump into recomp seed files.

Input
  harvest.bin  magic XRH1, u32 count, u32 total, u32 overflow, then 16 bytes
               per entry: rva u32, caller u32, hits u32, kind u8, pad[3]
  image.bin    mapped image, indexed by RVA (not a PE)

Output
  seeds.json   array of "0x..." strings: only .pdata function starts
  force.txt    lines "0x<rva>:0x<len>": .text addresses with no .pdata
               entry that decode as real code (feed to --force-rva)
  report.json  every entry, its decision and the bytes that decided it

Nothing is guessed. An address is emitted only when it is a .pdata start
or when capstone decodes a complete instruction stream from it that ends
in a terminator, without int3/zero padding at the first byte. Everything
else is rejected with a reason, including addresses outside .text (an
unpatched IAT hint/name RVA lands there).
"""
import argparse
import json
import os
import struct
import sys

TERMINATORS = {"ret", "retf", "jmp", "ud2", "int3", "hlt"}
BAD_FIRST = {0x00, 0xCC}


def load_image(path):
    with open(path, "rb") as f:
        return f.read()


def load_pdata_starts(img, rva, count):
    out = set()
    n = min(count, max(0, (len(img) - rva) // 12))
    for i in range(n):
        b = struct.unpack_from("<I", img, rva + i * 12)[0]
        if b:
            out.add(b)
    return out


def read_harvest(path):
    with open(path, "rb") as f:
        d = f.read()
    if len(d) < 16 or d[:4] != b"XRH1":
        raise SystemExit("%s: not an XRH1 harvest dump" % path)
    count, total, overflow = struct.unpack_from("<III", d, 4)
    n = min(count, (len(d) - 16) // 16)
    entries = []
    for i in range(n):
        rva, caller, hits, kind = struct.unpack_from("<IIIB", d, 16 + i * 16)
        entries.append({"rva": rva, "caller": caller, "hits": hits,
                        "kind": kind})
    return entries, {"count": count, "total": total, "overflow": overflow,
                     "bytes": len(d), "decoded": n}


def load_rva_set(path):
    if not path or not os.path.isfile(path):
        return set()
    try:
        raw = json.load(open(path, encoding="utf-8"))
    except Exception:
        return set()
    out = set()
    for x in raw:
        out.add(int(x, 16) if isinstance(x, str) else int(x))
    return out


def code_len(md, img, rva, text_end, max_len):
    """Return (length, reason). length 0 means reject."""
    if rva >= len(img):
        return 0, "outside image"
    if rva < 0 or rva >= text_end:
        return 0, "outside .text"
    first = img[rva]
    if first in BAD_FIRST:
        return 0, "starts with %02x padding" % first
    code = img[rva:min(len(img), rva + max_len, text_end)]
    if len(code) < 1:
        return 0, "empty"
    pos = 0
    seen = 0
    for ins in md.disasm(code, rva):
        if ins.address != rva + pos:
            break
        if ins.mnemonic in ("int3", "ud2") and seen == 0:
            return 0, "first instruction is %s" % ins.mnemonic
        pos += ins.size
        seen += 1
        if ins.mnemonic in TERMINATORS and pos >= ins.size:
            return pos, "ok"
        if pos >= max_len:
            break
    if seen == 0:
        return 0, "does not decode"
    return 0, "no terminator within %d bytes" % max_len


def main():
    ap = argparse.ArgumentParser()
    root = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    ap.add_argument("--bin", default=os.path.join(root, "build", "tmp",
                                                  "harvest.bin"))
    ap.add_argument("--image", default=os.path.join(root, "build", "run",
                                                    "image.bin"))
    ap.add_argument("--pdata-rva", default="0xABCF000")
    ap.add_argument("--pdata-count", type=int, default=299257)
    ap.add_argument("--text-start", default="0x1000")
    ap.add_argument("--text-end", default="0x5F3F966")
    ap.add_argument("--have", default=os.path.join(root, "build", "entry_test2",
                                                   "ok.json"))
    ap.add_argument("--extra", default=os.path.join(root, "build", "recomp",
                                                    "extra.json"))
    ap.add_argument("--out-seeds", default=os.path.join(root, "build", "recomp",
                                                        "harvest_seeds.json"))
    ap.add_argument("--out-force", default=os.path.join(root, "build", "recomp",
                                                        "harvest_force.txt"))
    ap.add_argument("--report", default=os.path.join(root, "build", "tmp",
                                                     "harvest_report.json"))
    ap.add_argument("--max-len", type=int, default=0x200)
    ap.add_argument("--no-code", action="store_true",
                    help="only accept .pdata starts")
    args = ap.parse_args()

    try:
        from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    except Exception as e:
        raise SystemExit("capstone is required: %s" % e)
    md = Cs(CS_ARCH_X86, CS_MODE_64)

    img = load_image(args.image)
    pdata = load_pdata_starts(img, int(args.pdata_rva, 16), args.pdata_count)
    text_start = int(args.text_start, 16)
    text_end = int(args.text_end, 16)
    have = load_rva_set(args.have)
    extra = load_rva_set(args.extra)

    entries, hdr = read_harvest(args.bin)

    # Deduplicate by RVA: keep the largest hit count and the first caller.
    best = {}
    for e in entries:
        rva = e["rva"]
        old = best.get(rva)
        if old is None or e["hits"] > old["hits"]:
            best[rva] = dict(e)
    entries = sorted(best.values(), key=lambda e: (e["rva"], e["caller"]))

    seeds = []
    forced = []
    items = []
    for e in entries:
        rva = e["rva"]
        item = dict(e)
        item["bytes"] = img[rva:rva + 16].hex(" ") if rva < len(img) else ""
        if rva in have:
            item["decision"] = "have"
            item["reason"] = "already translated in the main TU"
        elif rva in extra:
            item["decision"] = "extra"
            item["reason"] = "already a seed"
        elif rva in pdata:
            item["decision"] = "seed"
            item["reason"] = ".pdata function start"
            seeds.append(rva)
        elif rva < text_start:
            item["decision"] = "reject"
            item["reason"] = "below .text"
        elif args.no_code:
            item["decision"] = "reject"
            item["reason"] = "no .pdata entry (--no-code)"
        else:
            ln, why = code_len(md, img, rva, text_end, args.max_len)
            if ln:
                item["decision"] = "force"
                item["reason"] = "no .pdata entry; decodes %d bytes" % ln
                item["len"] = ln
                forced.append((rva, ln))
            else:
                item["decision"] = "reject"
                item["reason"] = why
        items.append(item)

    seeds = sorted(set(seeds))
    forced = sorted(set(forced))
    os.makedirs(os.path.dirname(args.out_seeds) or ".", exist_ok=True)
    with open(args.out_seeds, "w", encoding="ascii") as f:
        json.dump(["0x%x" % r for r in seeds], f, indent=0)
    with open(args.out_force, "w", encoding="ascii") as f:
        for rva, ln in forced:
            f.write("0x%x:0x%x\n" % (rva, ln))
    report = {"harvest": hdr, "entries": len(entries),
              "seeds": len(seeds), "forced": len(forced),
              "rejected": sum(1 for i in items if i["decision"] == "reject"),
              "items": items}
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)

    print("harvest: entries=%d seeds=%d forced=%d rejected=%d"
          % (len(entries), len(seeds), len(forced), report["rejected"]))
    for i in items:
        print("  0x%-9x %-7s %s  [%s]"
              % (i["rva"], i["decision"], i["reason"], i["bytes"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
