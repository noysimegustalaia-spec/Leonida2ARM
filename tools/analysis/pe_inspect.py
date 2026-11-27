#!/usr/bin/env python3
"""
pe_inspect.py - standalone PE analysis for the GTA VI GDK binary.

No dependencies: parses the PE headers by hand so it works on a bare Python
install, and so nothing can silently "helpfully" normalise the binary.

What it answers, in the order that matters for the port:
  1. Is this a normal PE or is it packed / protected?
  2. Which DLLs does it import, and is d3d12_xs.dll among them?
  3. Is there a PDB path? (a symbol server path is worth more than a week of
     reversing)
  4. How many RTTI class names are present, and do any of them name the job
     scheduler, the spinlock, or the streaming system?
  5. Is the entry point sane, are there TLS callbacks, is .text encrypted?

Usage:
    python tools/pe_inspect.py game.exe
    python tools/pe_inspect.py game.exe --rtti --json out.json
"""

import argparse
import json
import math
import struct
import sys
from collections import Counter, OrderedDict

# --------------------------------------------------------------------------
# PE structures
# --------------------------------------------------------------------------

MACHINE = {
    0x014C: "i386",
    0x8664: "x86-64",
    0xAA64: "ARM64",
    0x01C4: "ARM",
}

SUBSYSTEM = {
    0: "unknown",
    1: "native",
    2: "windows-gui",
    3: "windows-cui",
    9: "windows-ce",
    10: "efi-app",
    14: "xbox",
}

DIR_NAMES = [
    "export", "import", "resource", "exception", "certificate", "reloc",
    "debug", "architecture", "globalptr", "tls", "loadconfig", "boundimport",
    "iat", "delayimport", "clr", "reserved",
]

SUSPICIOUS_SECTIONS = {
    ".vmp0", ".vmp1", ".vmp2", "vmp0", "vmp1",
    ".themida", ".winlice", ".enigma1", ".enigma2",
    "upx0", "upx1", "upx2", ".aspack", ".adata", ".packed",
}


def entropy(buf):
    """Shannon entropy in bits per byte. > 7.2 means compressed or encrypted."""
    if not buf:
        return 0.0
    counts = Counter(buf)
    n = len(buf)
    e = 0.0
    for c in counts.values():
        p = c / n
        e -= p * math.log2(p)
    return e


class Section(object):
    def __init__(self, name, vsize, vaddr, rawsize, rawptr, chars):
        self.name = name
        self.vsize = vsize
        self.vaddr = vaddr
        self.rawsize = rawsize
        self.rawptr = rawptr
        self.chars = chars
        self.data = b""
        self.entropy = 0.0

    def contains(self, rva):
        return self.vaddr <= rva < self.vaddr + max(self.vsize, self.rawsize)


class PE(object):
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        self.sections = []
        self.dirs = []
        self.imports = OrderedDict()
        self.exports = []
        self.pdb_path = None
        self.rtti_names = []
        self.warnings = []
        self._parse()

    # ---- helpers ---------------------------------------------------------
    def u16(self, off):
        return struct.unpack_from("<H", self.data, off)[0]

    def u32(self, off):
        return struct.unpack_from("<I", self.data, off)[0]

    def u64(self, off):
        return struct.unpack_from("<Q", self.data, off)[0]

    def cstr(self, off, limit=512):
        end = self.data.find(b"\x00", off, off + limit)
        if end < 0:
            end = min(off + limit, len(self.data))
        return self.data[off:end].decode("latin-1", "replace")

    def rva_to_off(self, rva):
        for s in self.sections:
            if s.contains(rva):
                delta = rva - s.vaddr
                if delta < s.rawsize:
                    return s.rawptr + delta
        return None

    # ---- parse -----------------------------------------------------------
    def _parse(self):
        d = self.data
        if len(d) < 0x40 or d[:2] != b"MZ":
            raise ValueError("not a PE: missing MZ")
        e_lfanew = self.u32(0x3C)
        if d[e_lfanew:e_lfanew + 4] != b"PE\x00\x00":
            raise ValueError("not a PE: missing PE signature")

        coff = e_lfanew + 4
        self.machine = self.u16(coff)
        self.num_sections = self.u16(coff + 2)
        self.timestamp = self.u32(coff + 4)
        self.size_opt = self.u16(coff + 16)
        self.characteristics = self.u16(coff + 18)

        opt = coff + 20
        magic = self.u16(opt)
        self.is_pe32plus = (magic == 0x20B)
        if magic not in (0x10B, 0x20B):
            raise ValueError("unknown optional header magic 0x%x" % magic)

        self.entry_rva = self.u32(opt + 16)
        if self.is_pe32plus:
            self.image_base = self.u64(opt + 24)
            self.subsystem = self.u16(opt + 68)
            self.num_dirs = self.u32(opt + 108)
            dir_off = opt + 112
        else:
            self.image_base = self.u32(opt + 28)
            self.subsystem = self.u16(opt + 68)
            self.num_dirs = self.u32(opt + 92)
            dir_off = opt + 96

        self.dll_chars = self.u16(opt + 70)
        self.size_image = self.u32(opt + 56)
        self.checksum = self.u32(opt + 64)

        for i in range(min(self.num_dirs, 16)):
            rva = self.u32(dir_off + i * 8)
            size = self.u32(dir_off + i * 8 + 4)
            self.dirs.append((DIR_NAMES[i], rva, size))

        sec_off = opt + self.size_opt
        for i in range(self.num_sections):
            o = sec_off + i * 40
            name = d[o:o + 8].rstrip(b"\x00").decode("latin-1", "replace")
            vsize = self.u32(o + 8)
            vaddr = self.u32(o + 12)
            rawsize = self.u32(o + 16)
            rawptr = self.u32(o + 20)
            chars = self.u32(o + 36)
            s = Section(name, vsize, vaddr, rawsize, rawptr, chars)
            s.data = d[rawptr:rawptr + rawsize] if rawsize else b""
            s.entropy = entropy(s.data)
            self.sections.append(s)

        self._parse_imports()
        self._parse_exports()
        self._parse_debug()
        self._check_entry()

    def _parse_imports(self):
        rva, size = 0, 0
        for name, r, s in self.dirs:
            if name == "import":
                rva, size = r, s
                break
        if not rva:
            self.warnings.append("no import directory")
            return

        off = self.rva_to_off(rva)
        if off is None:
            return

        while True:
            desc = self.data[off:off + 20]
            if len(desc) < 20 or desc == b"\x00" * 20:
                break
            oft, tds, fwd, name_rva, ft = struct.unpack("<IIIII", desc)
            if not name_rva:
                break
            noff = self.rva_to_off(name_rva)
            dll = self.cstr(noff) if noff is not None else "?"
            funcs = []
            thunk_rva = oft or ft
            toff = self.rva_to_off(thunk_rva)
            if toff is not None:
                step = 8 if self.is_pe32plus else 4
                limit = 0
                while limit < 4096:
                    if self.is_pe32plus:
                        v = self.u64(toff + limit * step)
                        if v == 0:
                            break
                        if v & 0x8000000000000000:
                            funcs.append("ord#%d" % (v & 0xFFFF))
                        else:
                            fo = self.rva_to_off((v & 0x7FFFFFFF) + 2)
                            funcs.append(self.cstr(fo) if fo is not None else "?")
                    else:
                        v = self.u32(toff + limit * step)
                        if v == 0:
                            break
                        if v & 0x80000000:
                            funcs.append("ord#%d" % (v & 0xFFFF))
                        else:
                            fo = self.rva_to_off((v & 0x7FFFFFFF) + 2)
                            funcs.append(self.cstr(fo) if fo is not None else "?")
                    limit += 1
            self.imports[dll] = funcs
            off += 20

    def _parse_exports(self):
        rva, size = 0, 0
        for name, r, s in self.dirs:
            if name == "export":
                rva, size = r, s
                break
        if not rva:
            return
        off = self.rva_to_off(rva)
        if off is None:
            return
        try:
            n_names = self.u32(off + 24)
            names_rva = self.u32(off + 32)
            noff = self.rva_to_off(names_rva)
            for i in range(min(n_names, 512)):
                p = self.u32(noff + i * 4)
                o = self.rva_to_off(p)
                if o is not None:
                    self.exports.append(self.cstr(o))
        except Exception:
            pass

    def _parse_debug(self):
        rva, size = 0, 0
        for name, r, s in self.dirs:
            if name == "debug":
                rva, size = r, s
                break
        if not rva:
            return
        off = self.rva_to_off(rva)
        if off is None:
            return
        count = size // 28
        for i in range(min(count, 16)):
            o = off + i * 28
            if o + 28 > len(self.data):
                break
            dtype = self.u32(o + 12)
            dsize = self.u32(o + 16)
            dptr = self.u32(o + 24)
            if dtype == 2 and dptr + dsize <= len(self.data):
                blob = self.data[dptr:dptr + dsize]
                if blob[:4] == b"RSDS" and len(blob) > 24:
                    self.pdb_path = blob[24:].split(b"\x00")[0].decode(
                        "latin-1", "replace")

    def _check_entry(self):
        ep = self.entry_rva
        inside = any(s.contains(ep) for s in self.sections)
        if not inside:
            self.warnings.append("entry point 0x%x is outside every section" % ep)
        for s in self.sections:
            if s.name.lower() in SUSPICIOUS_SECTIONS:
                self.warnings.append("packer section present: %s" % s.name)
            if s.name == ".text" and s.entropy > 7.2:
                self.warnings.append(
                    ".text entropy %.2f - code is compressed or encrypted" % s.entropy)
        if len(self.imports) < 8:
            self.warnings.append(
                "only %d imported DLLs - unusually low for a AAA binary" % len(self.imports))
        if self.pdb_path is None:
            self.warnings.append("no PDB path in the debug directory (symbols stripped)")

    # ---- RTTI ------------------------------------------------------------
    def scan_rtti(self):
        """MSVC type descriptors are '.?AV<name>@@' / '.?AU<name>@@' in rdata."""
        if self.rtti_names:
            return self.rtti_names
        seen = set()
        for s in self.sections:
            if not s.data or s.name not in (".rdata", ".data", ".rodata"):
                continue
            buf = s.data
            i = 0
            while True:
                i = buf.find(b".?A", i)
                if i < 0:
                    break
                end = buf.find(b"@@", i)
                if end < 0 or end - i > 512:
                    i += 3
                    continue
                raw = buf[i:end + 2]
                try:
                    name = raw.decode("ascii")
                except UnicodeDecodeError:
                    i += 3
                    continue
                if name not in seen:
                    seen.add(name)
                    self.rtti_names.append(name)
                i = end + 2
        return self.rtti_names

    # ---- report ----------------------------------------------------------
    def report(self, show_rtti=False, max_funcs=8):
        out = []
        a = out.append
        a("=" * 72)
        a(" PE INSPECT  %s" % self.path)
        a("=" * 72)
        a("size            : %s bytes (%.1f MB)" %
          (format(len(self.data), ","), len(self.data) / 1048576.0))
        a("machine         : %s (0x%04x)" %
          (MACHINE.get(self.machine, "unknown"), self.machine))
        a("subsystem       : %s (%d)" %
          (SUBSYSTEM.get(self.subsystem, "?"), self.subsystem))
        a("image base      : 0x%x" % self.image_base)
        a("entry RVA       : 0x%x" % self.entry_rva)
        a("sections        : %d" % self.num_sections)
        a("timestamp       : 0x%08x" % self.timestamp)
        a("checksum        : 0x%08x" % self.checksum)
        a("DLL characters  : 0x%04x" % self.dll_chars)
        a("")

        a("-- sections " + "-" * 60)
        a("%-10s %10s %10s %10s %6s  %s" %
          ("name", "vaddr", "vsize", "rawsize", "ent", "flags"))
        for s in self.sections:
            flags = []
            if s.chars & 0x20000000:
                flags.append("X")
            if s.chars & 0x80000000:
                flags.append("W")
            if s.chars & 0x40000000:
                flags.append("R")
            if s.chars & 0x00000020:
                flags.append("CODE")
            a("%-10s %10x %10x %10x %6.2f  %s" %
              (s.name, s.vaddr, s.vsize, s.rawsize, s.entropy, " ".join(flags)))
        a("")

        a("-- data directories " + "-" * 52)
        for name, rva, size in self.dirs:
            if rva or size:
                a("  %-14s rva=0x%-8x size=0x%x" % (name, rva, size))
        a("")

        a("-- imports: %d DLLs " % len(self.imports) + "-" * 46)
        for dll in sorted(self.imports, key=lambda k: -len(self.imports[k])):
            funcs = self.imports[dll]
            a("  %-34s %4d" % (dll, len(funcs)))
            for f in funcs[:max_funcs]:
                a("        %s" % f)
            if len(funcs) > max_funcs:
                a("        ... +%d" % (len(funcs) - max_funcs))
        a("")

        if self.exports:
            a("-- exports: %d " % len(self.exports) + "-" * 52)
            for e in self.exports[:40]:
                a("  %s" % e)
            a("")

        a("-- debug " + "-" * 62)
        a("  PDB path: %s" % (self.pdb_path or "(none)"))
        a("")

        if show_rtti:
            names = self.scan_rtti()
            a("-- RTTI: %d type names " % len(names) + "-" * 44)
            for n in names[:200]:
                a("  %s" % n)
            if len(names) > 200:
                a("  ... +%d more" % (len(names) - 200))
            a("")

        a("-- warnings " + "-" * 59)
        if self.warnings:
            for w in self.warnings:
                a("  [!] %s" % w)
        else:
            a("  none")
        a("")
        return "\n".join(out)

    def to_json(self):
        return {
            "path": self.path,
            "size": len(self.data),
            "machine": MACHINE.get(self.machine, "unknown"),
            "subsystem": SUBSYSTEM.get(self.subsystem, "unknown"),
            "image_base": self.image_base,
            "entry_rva": self.entry_rva,
            "sections": [
                {"name": s.name, "vaddr": s.vaddr, "vsize": s.vsize,
                 "rawsize": s.rawsize, "entropy": round(s.entropy, 4),
                 "chars": s.chars}
                for s in self.sections
            ],
            "directories": [{"name": n, "rva": r, "size": s}
                            for n, r, s in self.dirs if r or s],
            "imports": {k: v for k, v in self.imports.items()},
            "exports": self.exports,
            "pdb": self.pdb_path,
            "rtti": self.rtti_names,
            "warnings": self.warnings,
        }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Standalone PE inspector")
    ap.add_argument("path")
    ap.add_argument("--rtti", action="store_true", help="scan and list RTTI names")
    ap.add_argument("--json", metavar="FILE", help="write a JSON report")
    ap.add_argument("--max-funcs", type=int, default=8)
    args = ap.parse_args(argv)

    try:
        pe = PE(args.path)
    except Exception as e:
        sys.stderr.write("error: %s\n" % e)
        return 2

    if args.rtti:
        pe.scan_rtti()

    print(pe.report(show_rtti=args.rtti, max_funcs=args.max_funcs))

    if args.json:
        with open(args.json, "w") as f:
            json.dump(pe.to_json(), f, indent=2)
        print("wrote %s" % args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
