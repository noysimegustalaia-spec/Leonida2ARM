#!/usr/bin/env python3
"""
scarlett_triage.py - static triage for the GTA VI Xbox Scarlett executable.

Read-only. Never maps or executes the image.

Answers, in order:
  1. What toolchain produced it (Rich header, linker version, PDB).
  2. How it is protected (load config, CFG, TLS callbacks, packer markers).
  3. What subsystems are reachable by string (job scheduler, RPF, Bink, D3D12,
     FidelityFX, shader blobs, anti-tamper).
  4. Whether it can run outside an Xbox GDK runtime.

Usage:
    python tools/scarlett_triage.py <exe> [--outdir DIR]
"""

import argparse
import os
import re
import struct
import sys
from collections import Counter, OrderedDict

IMAGE_SCN_MEM_EXECUTE = 0x20000000
IMAGE_SCN_MEM_READ = 0x40000000
IMAGE_SCN_MEM_WRITE = 0x80000000

# Strings that decide the port plan. Grouped so the report reads as answers.
KEYWORDS = OrderedDict([
    ("identity", [
        "americas", "scarlett", "gta", "grand theft", "rockstar", "rage",
        "sub_story", "vice city", "leonida",
    ]),
    ("build/config", [
        "master", "release", "debug", "build", "config", "branch", "changelist",
        "p4_", "perforce", "jenkins", "teamcity", "xbox", "gdk", "xdg",
    ]),
    ("gpu", [
        "d3d12", "dxil", "dxbc", "shader", "pipeline", "swapchain", "descriptor",
        "raytracing", "raytracing", "bvh", "fidelityfx", "fsr", "ffx",
        "mesh shader", "amplification", "variable rate", "vrs",
    ]),
    ("asset/streaming", [
        "rpf", "rpf9", "rpf8", "streaming", "asset", "packfile", "archive",
        "decompress", "bcpack", "astc", "texture", "mip", "chunk",
    ]),
    ("video/audio", [
        "bink", "bink2", "opus", "xma", "xwma", "awc", "audio", "dsp",
        "apu", "acp", "mixer", "codec",
    ]),
    ("jobs/locks", [
        "job", "scheduler", "worker", "fiber", "spinlock", "critical section",
        "srwlock", "semaphore", "thread pool", "task graph", "parallel",
    ]),
    ("script/vm", [
        "script", "opcode", "bytecode", "native", "mission", "objective",
        "vm", "program",
    ]),
    ("network", [
        "xboxlive", "xbl", "achievement", "multiplayer", "matchmaking",
        "presence", "title storage", "http", "winhttp", "socket",
    ]),
    ("anti-tamper", [
        "denuvo", "arxan", "vmprotect", "themida", "easy anti-cheat", "eac",
        "battleye", "integrity", "tamper", "obfuscat", "virtualiz",
    ]),
    ("errors", [
        "assert", "fatal", "error", "failed", "invalid", "corrupt", "missing",
        "unsupported",
    ]),
])

MAX_STRINGS = 4000000


def u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


class PE:
    def __init__(self, path):
        self.path = path
        self.size = os.path.getsize(path)
        with open(path, "rb") as f:
            self.data = f.read()

        d = self.data
        if d[:2] != b"MZ":
            raise SystemExit("not a PE: no MZ")
        e_lfanew = u32(d, 0x3C)
        if d[e_lfanew:e_lfanew + 4] != b"PE\0\0":
            raise SystemExit("not a PE: no PE signature")
        self.e_lfanew = e_lfanew
        coff = e_lfanew + 4
        self.machine = u16(d, coff)
        self.nsections = u16(d, coff + 2)
        self.timestamp = u32(d, coff + 4)
        self.opt_size = u16(d, coff + 16)
        self.characteristics = u16(d, coff + 18)

        opt = coff + 20
        self.magic = u16(d, opt)
        self.entry = u32(d, opt + 16)
        self.image_base = u64(d, opt + 24)
        self.section_align = u32(d, opt + 32)
        self.file_align = u32(d, opt + 36)
        self.size_image = u32(d, opt + 56)
        self.subsystem = u16(d, opt + 68)
        self.dll_chars = u16(d, opt + 70)
        self.stack_reserve = u64(d, opt + 72)
        self.heap_reserve = u64(d, opt + 80)
        self.num_dirs = u32(d, opt + 108)
        self.dirs = []
        for i in range(self.num_dirs):
            o = opt + 112 + i * 8
            self.dirs.append((u32(d, o), u32(d, o + 4)))

        self.sections = []
        sec = opt + self.opt_size
        for i in range(self.nsections):
            o = sec + i * 40
            name = d[o:o + 8].rstrip(b"\0").decode("latin-1")
            vsize = u32(d, o + 8)
            vaddr = u32(d, o + 12)
            rawsize = u32(d, o + 16)
            rawptr = u32(d, o + 20)
            chars = u32(d, o + 36)
            self.sections.append({
                "name": name, "vsize": vsize, "vaddr": vaddr,
                "rawsize": rawsize, "rawptr": rawptr, "chars": chars,
            })

    def off(self, rva):
        for s in self.sections:
            if s["vaddr"] <= rva < s["vaddr"] + max(s["vsize"], s["rawsize"]):
                return s["rawptr"] + (rva - s["vaddr"])
        return None

    def read_rva(self, rva, n):
        o = self.off(rva)
        if o is None:
            return b""
        return self.data[o:o + n]


def rich_header(pe):
    """Decode the Rich header: DanS marker, 3 XOR keys, comp-id/use entries."""
    d = pe.data
    start = pe.e_lfanew
    window = d[:start]
    idx = window.rfind(b"Rich")
    if idx < 0:
        return None
    key = u32(d, idx + 4)
    # DanS is XORed with the same key; search backwards for it.
    dans = None
    for o in range(0, idx - 4, 4):
        if u32(d, o) ^ key == 0x536E6144:  # "DanS"
            dans = o
            break
    if dans is None:
        return None
    entries = []
    o = dans + 16
    while o + 8 <= idx:
        comp = u32(d, o) ^ key
        use = u32(d, o + 4) ^ key
        entries.append((comp, use))
        o += 8
    return {"key": key, "entries": entries}


def parse_debug(pe):
    if len(pe.dirs) <= 6:
        return []
    rva, size = pe.dirs[6]
    if not rva:
        return []
    out = []
    for i in range(size // 28):
        o = pe.off(rva + i * 28)
        if o is None:
            break
        d = pe.data
        typ = u32(d, o + 12)
        dsize = u32(d, o + 16)
        drva = u32(d, o + 20)
        ptr = u32(d, o + 24)
        if typ == 2 and drva:  # CODEVIEW
            cv = pe.read_rva(drva, dsize)
            if cv[:4] == b"RSDS":
                guid = cv[4:20].hex()
                age = u32(cv, 20)
                pdb = cv[24:].split(b"\0")[0].decode("latin-1", "replace")
                out.append(("CODEVIEW", {"guid": guid, "age": age, "pdb": pdb}))
            else:
                out.append(("CODEVIEW", {"raw": cv[:64].hex()}))
        elif typ == 16:  # REPRO
            out.append(("REPRO", {"rva": hex(drva), "size": dsize}))
        else:
            out.append((str(typ), {"rva": hex(drva), "size": dsize}))
    return out


def parse_load_config(pe):
    if len(pe.dirs) <= 10:
        return None
    rva, size = pe.dirs[10]
    if not rva or size < 0x70:
        return None
    d = pe.data
    o = pe.off(rva)
    if o is None:
        return None
    fields = {
        "size": u32(d, o),
        "timestamp": u32(d, o + 4),
        "major": u16(d, o + 8),
        "minor": u16(d, o + 10),
        "global_flags": u32(d, o + 12),
        "security_cookie_rva": u32(d, o + 88),
        "seh_handler_rva": u32(d, o + 92),
        "guard_cf_check_rva": u32(d, o + 96),
        "guard_cf_dispatch_rva": u32(d, o + 100),
        "guard_flags": u32(d, o + 104),
    }
    return fields


def parse_tls(pe):
    if len(pe.dirs) <= 9:
        return None
    rva, size = pe.dirs[9]
    if not rva:
        return None
    d = pe.data
    o = pe.off(rva)
    if o is None or o + 40 > len(d):
        return None
    callbacks_va = u64(d, o + 24)
    out = {"raw": o, "callbacks_va": hex(callbacks_va)}
    if callbacks_va:
        rva2 = callbacks_va - pe.image_base
        o2 = pe.off(rva2)
        if o2 is not None:
            cbs = []
            for i in range(16):
                va = u64(d, o2 + i * 8)
                if not va:
                    break
                cbs.append(hex(va))
            out["callbacks"] = cbs
    return out


def iter_strings(data, minlen=6):
    """Yield (offset, text, kind). ASCII and UTF-16LE."""
    # ASCII
    pat = re.compile(rb"[\x20-\x7e]{%d,}" % minlen)
    for m in pat.finditer(data):
        yield m.start(), m.group().decode("latin-1"), "a"
    # UTF-16LE printable run
    pat2 = re.compile((rb"(?:[\x20-\x7e]\x00){%d,}" % minlen))
    for m in pat2.finditer(data):
        yield m.start(), m.group().decode("utf-16le", "replace"), "w"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args(argv)

    pe = PE(args.path)
    outdir = args.outdir or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..", "build", "scarlett")
    outdir = os.path.abspath(outdir)
    os.makedirs(outdir, exist_ok=True)

    print("=" * 76)
    print(" SCARLETT TRIAGE  %s" % args.path)
    print("=" * 76)
    print("size            : %d bytes (%.1f MB)" % (pe.size, pe.size / 1048576))
    print("machine         : 0x%04x   subsystem: %d" % (pe.machine, pe.subsystem))
    print("image base      : 0x%x   entry RVA: 0x%x" % (pe.image_base, pe.entry))
    print("size of image   : 0x%x (%.1f MB virtual)" % (pe.size_image, pe.size_image / 1048576))
    print("timestamp       : 0x%08x" % pe.timestamp)
    import datetime
    print("timestamp UTC   : %s" % datetime.datetime.utcfromtimestamp(pe.timestamp))
    print("stack reserve   : 0x%x   heap reserve: 0x%x" % (pe.stack_reserve, pe.heap_reserve))
    print("dll chars       : 0x%04x" % pe.dll_chars)

    print("\n-- Rich header " + "-" * 60)
    rh = rich_header(pe)
    if rh:
        print("xor key         : 0x%08x" % rh["key"])
        # comp id high word = toolchain build; low word = product id
        tool = Counter()
        for comp, use in rh["entries"]:
            tool[comp >> 16] += use
        for build, uses in tool.most_common(10):
            print("  toolchain build %5d : %d uses" % (build, uses))
        total = sum(u for _, u in rh["entries"])
        print("  total instrumented objects: %d" % total)
    else:
        print("no Rich header (stripped or non-MSVC link)")

    print("\n-- sections " + "-" * 64)
    for s in pe.sections:
        flags = []
        if s["chars"] & IMAGE_SCN_MEM_EXECUTE:
            flags.append("X")
        if s["chars"] & IMAGE_SCN_MEM_READ:
            flags.append("R")
        if s["chars"] & IMAGE_SCN_MEM_WRITE:
            flags.append("W")
        print("  %-10s va=0x%08x vs=0x%08x raw=0x%08x %s" % (
            s["name"], s["vaddr"], s["vsize"], s["rawsize"], " ".join(flags)))

    print("\n-- debug directory " + "-" * 56)
    for typ, info in parse_debug(pe):
        print("  %s: %s" % (typ, info))

    print("\n-- load config " + "-" * 60)
    lc = parse_load_config(pe)
    if lc:
        for k, v in lc.items():
            if isinstance(v, int) and v > 0xffff:
                print("  %-20s 0x%x" % (k, v))
            else:
                print("  %-20s %s" % (k, v))
        gf = lc.get("guard_flags", 0)
        bits = []
        for bit, name in [
            (0x100, "CF_INSTRUMENTED"), (0x200, "CFW_INSTRUMENTED"),
            (0x400, "CF_FUNCTION_TABLE_PRESENT"), (0x800, "SECURITY_COOKIE_UNUSED"),
            (0x1000, "PROTECT_DELAYLOAD_IAT"), (0x2000, "DELAYLOAD_IAT_IN_ITS_OWN_SECTION"),
            (0x4000, "CF_EXPORT_SUPPRESSION_INFO_PRESENT"),
            (0x8000, "CF_ENABLE_EXPORT_SUPPRESSION"), (0x10000, "CF_LONGJUMP_TABLE_PRESENT"),
            (0x40000, "RF_INSTRUMENTED"), (0x80000, "RF_ENABLE_FLAGS"),
            (0x100000, "RF_STRICT"), (0x200000, "RETPOLINE_PRESENT"),
            (0x400000, "EH_CONTINUATION_TABLE_PRESENT"),
        ]:
            if gf & bit:
                bits.append(name)
        print("  guard flags decoded: %s" % (", ".join(bits) or "none"))
    else:
        print("  none")

    print("\n-- TLS " + "-" * 67)
    tls = parse_tls(pe)
    print("  %s" % tls if tls else "  none")

    print("\n-- entry point bytes " + "-" * 53)
    ep = pe.read_rva(pe.entry, 32)
    print("  " + ep.hex(" "))

    print("\n-- embedded markers " + "-" * 55)
    d = pe.data
    markers = {
        b"DXBC": "DXBC shader container",
        b"DXIL": "DXIL shader container",
        b"!<arch>": "static library / object archive",
        b"PK\x03\x04": "zip archive",
        b"RAD ": "RAD/Bink marker",
        b"Bink": "Bink string",
        b"bink2": "bink2 string",
        b"RSA1": "RSA signature",
        b"MSFT": "MS manifest?",
    }
    for mk, desc in markers.items():
        c = d.count(mk)
        if c:
            print("  %-12r %-34s %d" % (mk, desc, c))

    print("\n-- strings by keyword " + "-" * 51)
    hits = OrderedDict((k, []) for k in KEYWORDS)
    total = 0
    seen = set()
    with open(os.path.join(outdir, "strings.txt"), "w", encoding="utf-8") as allf:
        for off, text, kind in iter_strings(d):
            total += 1
            if total > MAX_STRINGS:
                break
            allf.write("%08x %s %s\n" % (off, kind, text))
            low = text.lower()
            for group, keys in KEYWORDS.items():
                if any(k in low for k in keys):
                    key = (off, text)
                    if key in seen:
                        continue
                    seen.add(key)
                    hits[group].append((off, text))
                    break
    print("  total strings: %d" % total)
    for group, items in hits.items():
        print("  %-18s %6d" % (group, len(items)))

    with open(os.path.join(outdir, "keyword-hits.txt"), "w", encoding="utf-8") as f:
        for group, items in hits.items():
            f.write("== %s (%d) ==\n" % (group, len(items)))
            for off, text in items[:4000]:
                f.write("%08x  %s\n" % (off, text))
            f.write("\n")

    # A few high-value greps printed inline, so the report is immediate.
    print("\n-- high-value strings " + "-" * 51)
    for group in ("identity", "build/config", "anti-tamper"):
        print("[%s]" % group)
        shown = 0
        for off, text in hits[group]:
            if len(text) < 8 or len(text) > 160:
                continue
            print("  %08x  %s" % (off, text))
            shown += 1
            if shown >= 25:
                break
        if not shown:
            print("  (none)")

    print("\nwrote %s" % os.path.join(outdir, "strings.txt"))
    print("wrote %s" % os.path.join(outdir, "keyword-hits.txt"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
