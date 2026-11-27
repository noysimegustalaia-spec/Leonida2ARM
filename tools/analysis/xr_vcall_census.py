#!/usr/bin/env python3
"""xr_vcall_census.py - what COM/indirect slots the game actually calls.

The recompiler emits, for every `call qword ptr [reg+disp]`, a block ending in

    xr_indirect(c, tN);

and it sets `c->rip = <rva of the call>` immediately before the instruction's
translation. So each `xr_indirect` site in recomp.c names the exact original
instruction; decoding those bytes (and nothing else) gives the displacement the
game uses to reach a virtual method.

Reports the histogram of displacements, the top slots, and -- when given
build/d3d12/vtables.json -- which D3D12 method each hot displacement can be.

usage: python tools/xr_vcall_census.py [--top 40] [--disp 0x50] [--sites]
"""
import argparse
import collections
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RECOMP = ROOT / "build" / "entry_test" / "recomp.c"
IMAGE = ROOT / "build" / "run" / "image.bin"
SECTIONS = ROOT / "build" / "run" / "image.json"
VTABLES = ROOT / "build" / "d3d12" / "vtables.json"

RIP = re.compile(r"c->rip = 0x([0-9a-f]+)ULL;")
IND = re.compile(r"xr_indirect\(c,")
# [reg + 0x18] / [rax + rcx*8 + 0x18] / [reg] / [rip + 0x...]
MEM = re.compile(r"\[([^\]]+)\]")


def sections():
    meta = json.loads(SECTIONS.read_text(encoding="utf-8"))
    return [(s["rva"], s["vsize"], s.get("copied") or s.get("raw") or s["vsize"],
             s["name"]) for s in meta["sections"]]


def rva_to_off(rva, secs):
    for start, vsize, raw, name in secs:
        if start <= rva < start + min(vsize, raw):
            return rva - start
    if 0 <= rva < 0x1000:
        return None       # headers are not copied into image.bin
    raise ValueError("rva 0x%x outside copied sections" % rva)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--disp", default=None, help="show sites for one displacement, e.g. 0x50")
    ap.add_argument("--sites", action="store_true", help="dump every site")
    ap.add_argument("--recomp", default=str(RECOMP))
    args = ap.parse_args()

    text = Path(args.recomp).read_text(encoding="utf-8", errors="replace")
    sites = []
    pos = 0
    while True:
        m = IND.search(text, pos)
        if not m:
            break
        head = text[max(0, m.start() - 4000):m.start()]
        rips = list(RIP.finditer(head))
        if rips:
            sites.append((int(rips[-1].group(1), 16), m.start()))
        pos = m.end()
    print("%s: %d indirect sites with a known rva" % (Path(args.recomp).name, len(sites)))

    try:
        import capstone
    except ImportError:
        print("capstone not installed; cannot decode operands")
        return 2
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = False

    img = IMAGE.read_bytes()
    secs = sections()

    hist = collections.Counter()
    per_site = []
    undecoded = 0
    nonmem = 0
    for rva, _ in sites:
        off = rva_to_off(rva, secs)
        if off is None:
            undecoded += 1
            continue
        code = img[off:off + 16]
        ins = next(md.disasm(code, rva, 1), None)
        if ins is None:
            undecoded += 1
            continue
        mm = MEM.search(ins.op_str)
        if not mm:
            nonmem += 1
            per_site.append((rva, ins.mnemonic, ins.op_str, None))
            continue
        inner = mm.group(1)
        dm = re.search(r"([+-])\s*(0x[0-9a-f]+|\d+)\s*$", inner)
        disp = None
        if dm:
            disp = int(dm.group(2), 0)
            if dm.group(1) == "-":
                disp = -disp
        else:
            disp = 0
        hist[disp] += 1
        per_site.append((rva, ins.mnemonic, ins.op_str, disp))

    total = sum(hist.values())
    print("decoded %d indirect calls, %d unreadable, %d without a memory operand"
          % (total, undecoded, nonmem))

    # slot -> D3D12 method candidates
    vt = {}
    if VTABLES.exists():
        vt = json.loads(VTABLES.read_text(encoding="utf-8"))

    def candidates(disp):
        out = []
        for iface, info in vt.items():
            n = len(info["slots"])
            if disp % 16 == 0 and disp // 16 < n:
                out.append("%s::%s" % (iface, info["slots"][disp // 16]["name"]))
        return out[:4]

    print("\n%-10s %8s %6s  %s" % ("disp", "sites", "%", "candidate methods (if this is a D3D12 object)"))
    for disp, n in hist.most_common(args.top):
        cands = candidates(disp) if disp is not None and disp >= 0 else []
        print("%-10s %8d %5.1f%%  %s" %
              (("0x%x" % disp) if disp is not None else "?", n, 100.0 * n / max(total, 1),
               ", ".join(cands)))

    if args.disp is not None:
        want = int(args.disp, 0)
        rows = [r for r in per_site if r[3] == want]
        print("\n%d sites at disp 0x%x:" % (len(rows), want))
        for rva, mn, ops, _ in rows[:400]:
            print("  0x%08x  %s %s" % (rva, mn, ops))

    if args.sites:
        out = ROOT / "build" / "d3d12" / "vcall_sites.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(
            [{"rva": r, "mnemonic": m, "operands": o, "disp": d} for r, m, o, d in per_site],
            indent=0) + "\n", encoding="utf-8", newline="\n")
        print("\nwrote %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
