#!/usr/bin/env python3
"""vcall_census.py - authoritative census of indirect calls in the code we run.

Reads RUNTIME_FUNCTION entries straight out of .pdata in build/run/image.bin,
keeps the functions listed in the translated set (build/entry_test/ok.json),
disassembles exactly those bytes with capstone and classifies every indirect
transfer:

    call qword ptr [reg+disp]    -> virtual method dispatch, disp = COM slot
    call reg                     -> register indirect (function pointer)
    jmp  qword ptr [reg+disp]    -> virtual tail call / import trampoline

With build/d3d12/vtables.json it names the D3D12 method that each displacement
would select, which is how the proxy decides which slots must exist first.

usage: python tools/vcall_census.py [--top 40] [--disp 0x48] [--iface ID3D12Device11]
                                   [--json build/d3d12/vcall_census.json]
"""
import argparse
import collections
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMAGE = ROOT / "build" / "run" / "image.bin"
META = ROOT / "build" / "run" / "image.json"
OK = ROOT / "build" / "entry_test" / "ok.json"
VTABLES = ROOT / "build" / "d3d12" / "vtables.json"


def load_sections():
    meta = json.loads(META.read_text(encoding="utf-8"))
    return {s["name"]: s for s in meta["sections"]}


def rva_off(secs, rva):
    """image.bin is a flat VA image: byte N is address N. Copied sections are
    present up to their `copied` length; the rest of .data reads as zero."""
    for s in secs.values():
        raw = s.get("copied") or s.get("raw") or s["vsize"]
        if s["rva"] <= rva < s["rva"] + raw:
            return rva
    return None


def pdata_ranges(img, secs):
    p = secs[".pdata"]
    base = p["rva"]
    off = rva_off(secs, base)
    n = p["vsize"] // 12
    out = []
    for i in range(n):
        b, e, u = struct.unpack_from("<III", img, off + i * 12)
        if b and e > b:
            out.append((b, e))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--disp", default=None)
    ap.add_argument("--iface", default=None)
    ap.add_argument("--json", default="build/d3d12/vcall_census.json")
    ap.add_argument("--max-sites", type=int, default=0)
    args = ap.parse_args()

    import capstone

    secs = load_sections()
    img = IMAGE.read_bytes()
    ranges = pdata_ranges(img, secs)
    translated = {int(x) for x in json.loads(OK.read_text(encoding="utf-8"))}
    todo = [(b, e) for b, e in ranges if b in translated]
    print("pdata %d functions, %d in the translated closure (%d bytes of code)"
          % (len(ranges), len(todo), sum(e - b for b, e in todo)))

    text = secs[".text"]
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = False

    hist = collections.Counter()          # disp -> sites (call mem)
    jmps = collections.Counter()
    regs = collections.Counter()
    sites = []                            # (rva, kind, disp, iface_hint)
    seen = set()
    for b, e in todo:
        off = rva_off(secs, b)
        if off is None:
            continue
        code = img[off:off + (e - b)]
        for ins in md.disasm(code, b):
            if ins.mnemonic not in ("call", "jmp"):
                continue
            ops = ins.op_str
            if "[" not in ops:
                if ins.mnemonic == "call" and ops.startswith(("r", "e")):
                    regs[(ops, ins.bytes[0])] += 1
                    if len(sites) < 2_000_000:
                        sites.append((ins.address, ins.mnemonic, ops, None))
                continue
            inner = ops[ops.find("[") + 1:ops.rfind("]")]
            disp = 0
            neg = False
            if "+" in inner or "-" in inner:
                parts = inner.replace("-", "+-").split("+")
                for p in parts:
                    p = p.strip()
                    if p.startswith("0x") or p.isdigit():
                        v = int(p, 0)
                        disp += v
            else:
                tok = inner.strip()
                if tok.startswith("0x") or tok.isdigit():
                    disp = int(tok, 0)
            key = disp if disp >= 0 else None
            if ins.mnemonic == "call":
                hist[key] += 1
            else:
                jmps[key] += 1
            if key is not None and key not in seen:
                seen.add(key)
            sites.append((ins.address, ins.mnemonic, ops, key))
            if args.max_sites and len(sites) >= args.max_sites:
                break
        if args.max_sites and len(sites) >= args.max_sites:
            break

    total = sum(hist.values())
    print("call [mem]: %d   call reg: %d   jmp [mem]: %d"
          % (total, sum(regs.values()), sum(jmps.values())))

    vt = {}
    if VTABLES.exists():
        vt = json.loads(VTABLES.read_text(encoding="utf-8"))

    def candidates(disp):
        out = []
        if disp is None:
            return out
        for iface, info in vt.items():
            if args.iface and iface != args.iface:
                continue
            n = len(info["slots"])
            if disp % 8 == 0 and disp // 8 < n:
                out.append("%s::%s" % (iface, info["slots"][disp // 8]["name"]))
        return out

    rows = []
    print("\n%-12s %8s %6s  %s" % ("disp", "sites", "%", "D3D12 method if this object is that interface"))
    for disp, n in hist.most_common(args.top):
        cands = candidates(disp)
        rows.append({"disp": disp, "sites": n, "candidates": cands})
        print("%-12s %8d %5.1f%%  %s" %
              (("0x%x" % disp) if disp is not None else "<nonconst>", n,
               100.0 * n / max(total, 1), ", ".join(cands[:3])))

    if args.disp is not None:
        want = int(args.disp, 0)
        print("\nsites with disp 0x%x:" % want)
        for rva, kind, ops, disp in sites:
            if disp == want:
                print("  0x%08x  %s %s" % (rva, kind, ops))

    if args.iface:
        print("\nslot map for %s:" % args.iface)
        for i, s in enumerate(vt[args.iface]["slots"]):
            hits = hist.get(i * 8, 0)
            flag = "  <== called %d x" % hits if hits else ""
            print("  %3d  0x%-3x  %-34s %s%s" % (i, i * 8, s["name"], s["owner"], flag))

    if args.json:
        out = ROOT / args.json
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({
            "sites": total, "reg_indirect": sum(regs.values()), "jmp_mem": sum(jmps.values()),
            "hist": [[("0x%x" % d) if d is not None else None, n] for d, n in hist.most_common()],
            "call_reg_forms": [[k, v] for k, v in regs.most_common(20)],
            "entries": rows,
        }, indent=1) + "\n", encoding="utf-8", newline="\n")
        print("\nwrote %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
