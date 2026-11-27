"""fn_summary.py - read the generated recomp.c instead of decompiling again.

For one or more function RVAs it reports: size in generated C, direct callees
(with their own generated size), IAT imports by dll!name, indirect call sites,
and every immediate that lands in .rdata/.data, decoded as a string when it
looks like one.

usage:
  python tools/fn_summary.py 0x5a91c30 [more...]
  python tools/fn_summary.py 0x5a91c30 --callees 12      # rank callees by size
  python tools/fn_summary.py --grep D3D12XboxCreateDevice  # who imports it
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RECOMP = ROOT / "build" / "entry_test" / "recomp.c"
IMPORTS = ROOT / "build" / "recomp2" / "imports.json"
IMAGE = ROOT / "build" / "run" / "image.bin"
IMAGE_JSON = ROOT / "build" / "run" / "image.json"

DEF = re.compile(rb"\n(?:static )?void f_([0-9a-f]+)\(cpu_t \*c\) \{")


def load_bodies(path: Path):
    data = path.read_bytes()
    marks = [(m.start(), m.group(1).decode()) for m in DEF.finditer(data)]
    bodies = {}
    for i, (start, rva) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(data)
        bodies[rva] = data[start:end]
    return bodies


def load_imports():
    slots = json.loads(IMPORTS.read_text(encoding="utf-8"))["imports"]
    return {s["iat_rva"]: (s["dll"], s["name"] or "#%d" % (s.get("ordinal") or 0))
            for s in slots}


def sections():
    try:
        meta = json.loads(IMAGE_JSON.read_text(encoding="utf-8"))
    except Exception:
        return None
    return meta.get("sections")


def read_str(img: bytes, off: int, limit: int = 120):
    end = img.find(b"\0", off, off + limit)
    if end < 0:
        return None
    raw = img[off:end]
    if len(raw) < 4:
        return None
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not all(32 <= ord(ch) < 127 for ch in s):
        return None
    return s


def main() -> int:
    args = [a for a in sys.argv[1:]]
    if not args:
        print(__doc__)
        return 2
    follow = 0
    if "--callees" in args:
        i = args.index("--callees")
        follow = int(args[i + 1])
        del args[i:i + 2]
    grep = None
    if "--grep" in args:
        i = args.index("--grep")
        grep = args[i + 1]
        del args[i:i + 2]
    callers_of = None
    if "--callers" in args:
        i = args.index("--callers")
        callers_of = args[i + 1].lower().replace("0x", "")
        del args[i:i + 2]

    print(f"reading {RECOMP} ...")
    bodies = load_bodies(RECOMP)
    imps = load_imports()
    img = IMAGE.read_bytes() if IMAGE.exists() else b""
    secs = sections()

    if grep:
        hits = []
        for rva, body in bodies.items():
            for slot in re.findall(rb"imp_([0-9a-f]+)\(c\)", body):
                dll, name = imps.get(int(slot, 16), ("?", "?"))
                if grep.lower() in (name or "").lower() or grep.lower() in dll.lower():
                    hits.append((rva, dll, name, body.count(b"imp_" + slot)))
        hits.sort(key=lambda h: -h[3])
        print(f"{len(hits)} functions call an import matching {grep!r}:")
        for rva, dll, name, n in hits[:60]:
            print("  f_%-10s %-3d x %s!%s" % (rva, n, dll, name))
        return 0

    if callers_of:
        needle = ("f_%s(c)" % callers_of).encode()
        hits = [(rva, body.count(needle)) for rva, body in bodies.items() if needle in body]
        hits.sort(key=lambda h: -h[1])
        print(f"{len(hits)} functions call f_{callers_of}:")
        for rva, n in hits[:60]:
            print("  f_%-10s %d x" % (rva, n))
        return 0

    def summarize(rva: str, body: bytes, top: int):
        calls = re.findall(rb"\bf_([0-9a-f]+)\(c\)", body)
        uniq = sorted({c.decode() for c in calls})
        slot_re = re.findall(rb"imp_([0-9a-f]+)\(c\)", body)
        import_list = sorted({imps.get(int(s, 16), ("?", "?")) for s in slot_re})
        ind = len(re.findall(rb"xr_indirect\(c,", body))
        mis = len(re.findall(rb"xr_missing\(c,", body))
        print(f"\n=== f_{rva}: {len(body):,} B of C, {len(calls)} calls "
              f"({len(uniq)} targets), {len(slot_re)} import calls, "
              f"{ind} indirect, {mis} unresolved")
        if import_list:
            for dll, name in import_list:
                print(f"    import {dll}!{name}")
        # callees ranked by generated size
        sized = sorted(((len(bodies.get(c, b"")), c) for c in uniq), reverse=True)
        print(f"    callees (top {top} by generated size):")
        for size, c in sized[:top]:
            print(f"      f_{c:<9} {size:>10,} B")
        # immediates that point into the image's data
        imms = sorted({int(x, 16) for x in re.findall(rb"0x([0-9a-f]{6,12})ULL", body)})
        datas = [a for a in imms if a >= 0x5F41000 and a < 0xB06D000]
        if datas and img:
            print(f"    {len(datas)} immediates in .rdata/.data; strings:")
            shown = 0
            for a in datas:
                s = read_str(img, a)
                if s and shown < 12:
                    print(f"      0x{a:x} {s!r}")
                    shown += 1

    for rva in args:
        key = rva.lower().replace("0x", "")
        body = bodies.get(key)
        if body is None:
            print(f"\n=== f_{key}: not in the translated set")
            continue
        summarize(key, body, follow or 8)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
