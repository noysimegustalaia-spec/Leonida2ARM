#!/usr/bin/env python3
"""repack.py - rebuild phase0.apk from base.apk with the freshly built .so.

Drops the bundled Khronos validation layer (27 MB, several ms/frame) so the
demo runs at the pacer target. Keeps resources.arsc and the native library
stored uncompressed, as the platform expects.
"""
import os
import sys
import zipfile

ROOT = r"."
BASE = os.path.join(ROOT, "dist", "base.apk")
SO = os.path.join(ROOT, "app", "build", "libphase0.so")
OUT = os.path.join(ROOT, "dist", "phase0-demo-unsigned.apk")
DROP = "libVkLayer_khronos_validation.so"

src = zipfile.ZipFile(BASE)
with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for info in src.infolist():
        if info.filename.endswith(DROP):
            continue
        data = src.read(info.filename)
        if info.filename.endswith("libphase0.so"):
            data = open(SO, "rb").read()
        # resources.arsc and native libs must stay uncompressed
        stored = info.filename.endswith(".arsc") or info.filename.endswith(".so")
        zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
        zi.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
        zi.external_attr = info.external_attr
        z.writestr(zi, data)

print("wrote", OUT, os.path.getsize(OUT), "bytes")
with zipfile.ZipFile(OUT) as z:
    for i in z.infolist():
        print("  %-52s %10d  method=%d" % (i.filename, i.file_size, i.compress_type))
