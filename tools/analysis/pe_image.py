#!/usr/bin/env python3
"""pe_image.py - flatten a PE32+ image into a runnable memory blob.

Copies every section to its RVA inside one contiguous buffer of SizeOfImage
bytes and writes it as image.bin. This is a static loader: the .exe is read,
never executed. The harness maps the blob as the recompiled code's address
space.

Usage:
    python tools/pe_image.py <exe> -o build/run --pad-mb 8
"""
import argparse
import json
import os
import struct
import sys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("exe")
    ap.add_argument("-o", "--out", default="build/run")
    ap.add_argument("--pad-mb", type=int, default=8,
                    help="extra zeroed bytes after the image for the stack")
    args = ap.parse_args()

    d = open(args.exe, "rb").read()
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    coff = pe + 4
    nsec = struct.unpack_from("<H", d, coff + 2)[0]
    optsz = struct.unpack_from("<H", d, coff + 16)[0]
    opt = coff + 20
    base = struct.unpack_from("<Q", d, opt + 24)[0]
    entry = struct.unpack_from("<I", d, opt + 16)[0]
    size_img = struct.unpack_from("<I", d, opt + 56)[0]
    ndirs = struct.unpack_from("<I", d, opt + 108)[0]
    dirs = [struct.unpack_from("<II", d, opt + 112 + i * 8) for i in range(ndirs)]
    pad = args.pad_mb * 1024 * 1024

    mem = bytearray(size_img + pad)
    secs = []
    sec_map = []
    so = opt + optsz
    for i in range(nsec):
        o = so + i * 40
        name = d[o:o + 8].rstrip(b"\0").decode("latin-1")
        vs, va, rs, ra = struct.unpack_from("<IIII", d, o + 8)
        n = min(rs, len(d) - ra)
        if n > 0:
            mem[va:va + n] = d[ra:ra + n]
        secs.append({"name": name, "rva": va, "vsize": vs, "raw": rs, "copied": n})
        sec_map.append((va, max(vs, rs), ra))

    def rva2off(rva):
        for va, sz, ra in sec_map:
            if va <= rva < va + sz:
                return ra + rva - va
        return None

    # ---- base relocations: VA -> RVA ------------------------------------
    # The blob lives at RVA 0, so every absolute pointer must lose the image
    # base exactly as a loader rebasing to 0 would do.
    nrel = 0
    if len(dirs) > 5 and dirs[5][0]:
        rrva, rsize = dirs[5]
        pos = rrva
        end = rrva + rsize
        while pos + 8 <= end:
            page, block = struct.unpack_from("<II", mem, pos)
            if block < 8:
                break
            for off in range(pos + 8, pos + block, 2):
                ent = struct.unpack_from("<H", mem, off)[0]
                typ, ofs = ent >> 12, ent & 0xfff
                if typ == 0:
                    continue
                a = page + ofs
                if typ == 10 and a + 8 <= len(mem):      # DIR64
                    v = struct.unpack_from("<Q", mem, a)[0]
                    if v:
                        struct.pack_into("<Q", mem, a, (v - base) & 0xffffffffffffffff)
                        nrel += 1
                elif typ == 3 and a + 4 <= len(mem):     # HIGHLOW
                    v = struct.unpack_from("<I", mem, a)[0]
                    if v:
                        struct.pack_into("<I", mem, a, (v - (base & 0xffffffff)) & 0xffffffff)
                        nrel += 1
            pos += block
        print("relocations applied: %d" % nrel)

    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, "image.bin")
    with open(path, "wb") as f:
        f.write(mem)

    # ---- TLS template (data directory 9) ---------------------------------
    tls_meta = None
    if len(dirs) > 9 and dirs[9][0]:
        trva, tsz = dirs[9]
        start, end, index_va, cb_va, zero_fill, chars = struct.unpack_from(
            "<QQQQII", d, rva2off(trva))
        tstart = start - base if start else 0
        tend = end - base if end else 0
        n = max(0, min(tend, len(mem)) - tstart) if tstart else 0
        template = bytes(mem[tstart:tstart + n]) if n else b""
        with open(os.path.join(args.out, "tls.bin"), "wb") as f:
            f.write(template)
        tls_meta = {"start_rva": tstart, "size": n,
                    "index_rva": (index_va - base) if index_va else None,
                    "callbacks_rva": (cb_va - base) if cb_va else None,
                    "zero_fill": zero_fill, "characteristics": chars}
        print("TLS: template 0x%x+%d, zero fill %d, index rva %s"
              % (tstart, n, zero_fill, tls_meta["index_rva"]))

    meta = {"source": os.path.abspath(args.exe), "image_base": base,
            "entry_rva": entry, "size_of_image": size_img, "pad": pad,
            "mem_size": len(mem), "sections": secs, "tls": tls_meta}
    with open(os.path.join(args.out, "image.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)

    print("wrote %s (%.1f MB) + %d MB pad | entry 0x%x | %d sections"
          % (path, size_img / 1e6, args.pad_mb, entry, len(secs)))
    print("stack top 0x%x" % (len(mem) - 0x1000))


if __name__ == "__main__":
    sys.exit(main())
