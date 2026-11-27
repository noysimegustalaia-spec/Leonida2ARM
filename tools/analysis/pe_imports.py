#!/usr/bin/env python3
"""pe_imports.py - census of the PE import table (no pefile needed).

Reads the import directory of a PE32+ image and emits, for every imported
symbol, the IAT slot RVA. That slot is the address a `call qword ptr [rip+X]`
reads at run time: the recompiler needs it to redirect the call to a native
shim instead of chasing a Windows pointer.

Usage:
    python tools/pe_imports.py <exe> [-o imports.json] [--summary]
"""
import argparse
import json
import struct
import sys
from collections import Counter, defaultdict


def u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


def cstr(b, o):
    e = b.index(b"\0", o)
    return b[o:e].decode("latin-1")


class PE:
    def __init__(self, path):
        self.data = open(path, "rb").read()
        d = self.data
        if d[:2] != b"MZ":
            raise SystemExit("not a PE: missing MZ")
        pe = u32(d, 0x3C)
        if d[pe:pe + 4] != b"PE\0\0":
            raise SystemExit("not a PE: missing signature")
        coff = pe + 4
        self.machine = u16(d, coff)
        self.nsec = u16(d, coff + 2)
        optsz = u16(d, coff + 16)
        opt = coff + 20
        self.magic = u16(d, opt)
        if self.magic != 0x20B:
            raise SystemExit("expected PE32+ (0x20b), got 0x%x" % self.magic)
        self.image_base = u64(d, opt + 24)
        # DataDirectory starts at optional header + 112 for PE32+.
        self.dirs = []
        for i in range(16):
            o = opt + 112 + i * 8
            self.dirs.append((u32(d, o), u32(d, o + 4)))
        self.sections = []
        so = opt + optsz
        for i in range(self.nsec):
            o = so + i * 40
            name = d[o:o + 8].rstrip(b"\0").decode("latin-1")
            vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", d, o + 8)
            self.sections.append({"name": name, "vaddr": vaddr, "vsize": vsize,
                                  "raddr": raddr, "rsize": rsize})

    def off(self, rva):
        for s in self.sections:
            if s["vaddr"] <= rva < s["vaddr"] + max(s["vsize"], s["rsize"]):
                return s["raddr"] + (rva - s["vaddr"])
        raise SystemExit("rva 0x%x outside every section" % rva)

    def imports(self):
        rva, size = self.dirs[1]
        if not rva:
            return []
        o = self.off(rva)
        out = []
        idx = 0
        while True:
            desc = o + idx * 20
            oft, tds, fwd, name_rva, ft = struct.unpack_from("<IIIII", self.data, desc)
            if not (oft or name_rva or ft):
                break
            dll = cstr(self.data, self.off(name_rva))
            thunk = oft or ft
            slot = ft
            n = 0
            while True:
                t = u64(self.data, self.off(thunk) + n * 8)
                if t == 0:
                    break
                if t & (1 << 63):
                    out.append({"dll": dll, "ordinal": t & 0xFFFF,
                                "name": None, "iat_rva": slot + n * 8})
                else:
                    out.append({"dll": dll, "ordinal": None,
                                "name": cstr(self.data, self.off(t) + 2),
                                "iat_rva": slot + n * 8})
                n += 1
            idx += 1
        return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("exe")
    ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--summary", action="store_true")
    args = ap.parse_args()

    pe = PE(args.exe)
    imps = pe.imports()
    for im in imps:
        im["iat_va"] = pe.image_base + im["iat_rva"]
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"image_base": pe.image_base,
                       "sections": pe.sections,
                       "imports": imps}, f, indent=1)

    by_dll = Counter(im["dll"] for im in imps)
    named = sum(1 for im in imps if im["name"])
    print("sections %d | imports %d (%d named, %d ordinal) | dlls %d"
          % (len(pe.sections), len(imps), named, len(imps) - named, len(by_dll)))
    for d, n in by_dll.most_common():
        print("  %-40s %5d" % (d, n))
    lo = min(im["iat_rva"] for im in imps)
    hi = max(im["iat_rva"] for im in imps) + 8
    print("iat rva range 0x%x .. 0x%x (%d bytes)" % (lo, hi, hi - lo))

    groups = defaultdict(list)
    for im in imps:
        groups[im["dll"]].append(im["name"] or "#%d" % im["ordinal"])
    for d in sorted(groups):
        print("\n[%s] %d" % (d, len(groups[d])))
        print("  " + ", ".join(groups[d][:40]) + (" ..." if len(groups[d]) > 40 else ""))


if __name__ == "__main__":
    sys.exit(main())
