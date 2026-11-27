#!/usr/bin/env python3
"""p0_probe.py - validate a .p0m/.p0a pair without the renderer.

Checks the headers, the index range, the material table and the ASTC layer
sizes, then optionally decodes one mip 0 layer to PNG with astcenc -dl.
"""
import argparse
import os
import struct
import subprocess
import sys

P0M_MAGIC = b"P0M2"
P0A_MAGIC = b"P0A2"


def astc_size(w, h, bw, bh):
    return ((max(1, w) + bw - 1) // bw) * ((max(1, h) + bh - 1) // bh) * 16


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", help="path without extension")
    ap.add_argument("--layer", type=int, default=1)
    ap.add_argument("--astcenc", default="")
    ap.add_argument("--png", default="")
    args = ap.parse_args()

    p0m = args.base + ".p0m"
    p0a = args.base + ".p0a"

    m = open(p0m, "rb").read()
    magic, ver, hdr, nv, ni, nm, nd = struct.unpack_from("<4sHHIIII", m, 0)
    assert magic == P0M_MAGIC, magic
    assert hdr == 64, hdr
    bmin = struct.unpack_from("<3f", m, 36)
    bmax = struct.unpack_from("<6f", m, 36)[3:]
    off = hdr
    mats = []
    for i in range(nm):
        alb = struct.unpack_from("<4f", m, off)
        par = struct.unpack_from("<4f", m, off + 16)
        uv = struct.unpack_from("<4f", m, off + 32)
        al, nl, fl, pad = struct.unpack_from("<4I", m, off + 48)
        mats.append((alb, par, uv, al, nl, fl))
        off += 64
    draws = []
    for i in range(nd):
        fi, ic, mi, pad = struct.unpack_from("<4I", m, off)
        draws.append((fi, ic, mi))
        off += 16
    voff = off
    ioff = voff + nv * 32
    assert ioff + ni * 4 == len(m), (ioff + ni * 4, len(m))
    idx = struct.unpack_from("<%dI" % ni, m, ioff)
    assert max(idx) < nv, (max(idx), nv)
    for fi, ic, mi in draws:
        assert fi + ic <= ni, (fi, ic, ni)
        assert mi < nm, (mi, nm)
    print("P0M2 ok: %d verts, %d indices, %d materials, %d draws" % (nv, ni, nm, nd))
    print("  bbox %.3f %.3f %.3f .. %.3f %.3f %.3f" % (bmin + bmax))
    for i, (alb, par, uv, al, nl, fl) in enumerate(mats):
        print("  mat %d albedo %.3f %.3f %.3f metal %.2f rough %.2f uv %.2f %.2f "
              "albedoLayer %d normalLayer %d flags %d"
              % (i, alb[0], alb[1], alb[2], par[0], par[1], uv[0], uv[1],
                 al, nl, fl))

    a = open(p0a, "rb").read()
    (amagic, aver, ahdr, capw, caph, bw, bh, layers,
     mips, layer_bytes, _r0, _r1) = struct.unpack_from("<4sHHHHBBHIIII", a, 0)
    assert amagic == P0A_MAGIC, amagic
    assert ahdr == 32, ahdr
    print("P0A2 ok: %dx%d cap, block %dx%d, %d layers, %d mips"
          % (capw, caph, bw, bh, layers, mips))
    white = astc_size(capw, caph, bw, bh)
    per_layer = sum(astc_size(capw >> k, caph >> k, bw, bh) for k in range(mips))
    expect = ahdr + white + (layers - 1) * per_layer
    print("  white mip0 %d B, per-layer chain %d B, file %d B, expected %d B"
          % (white, per_layer, len(a), expect))
    assert expect == len(a), "layer size mismatch"
    assert layer_bytes == per_layer, (layer_bytes, per_layer)

    if args.astcenc and args.png:
        base = ahdr + white + (args.layer - 1) * per_layer
        n = astc_size(capw, caph, bw, bh)
        raw = a[base:base + n]
        tmp = args.png + ".astc"
        # P0A2 strips the 16-byte ASTC header (the loader uploads raw blocks),
        # so rebuild it here just for the decoder.
        hdr = bytearray(16)
        hdr[0:4] = (0x5CA1AB13).to_bytes(4, "little")
        hdr[4] = bw
        hdr[5] = bh
        hdr[6] = 1
        hdr[7:10] = capw.to_bytes(3, "little")
        hdr[10:13] = caph.to_bytes(3, "little")
        hdr[13] = 1
        open(tmp, "wb").write(bytes(hdr) + raw)
        cmd = [args.astcenc, "-dl", tmp, args.png]
        print("  decode layer %d: %s" % (args.layer, " ".join(cmd)))
        r = subprocess.run(cmd, capture_output=True, text=True)
        print(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr.strip())
        if r.returncode != 0:
            sys.exit(r.returncode)


if __name__ == "__main__":
    main()
