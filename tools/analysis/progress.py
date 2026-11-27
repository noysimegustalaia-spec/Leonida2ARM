#!/usr/bin/env python3
"""Measured progress dashboard for the static recompilation port."""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "recomp"))
from recomp import PE  # noqa: E402

ROOT = r"."
EXE = r"game.exe"


def load_set(path):
    with open(path, encoding="utf-8") as f:
        return set(json.load(f))


def num(x):
    return int(x, 16) if isinstance(x, str) else int(x)


def main():
    pe = PE(EXE)
    funcs = {}
    for b, en, u in pe.funcs:
        if en > b:
            funcs.setdefault(b, en - b)
    entries = len(funcs)
    covered = sum(funcs.values())
    text_size = next(vs for name, va, vs, rp, rs in pe.sections if name == ".text")

    ok_entry = load_set(os.path.join(ROOT, r"build\entry_test\ok.json"))
    ok_extra = load_set(os.path.join(ROOT, r"build\recomp\extra\ok.json"))
    closure = load_set(os.path.join(ROOT, r"build\recomp\closure_full.json"))
    known = load_set(os.path.join(ROOT, r"build\recomp\known_union.json"))
    seeds = [l.strip() for l in open(os.path.join(ROOT, r"build\recomp\seeds.txt"))
             if l.strip()]

    tr = {num(x) for x in ok_entry} | {num(x) for x in ok_extra}
    cl = {num(x) for x in closure}
    kn = {num(x) for x in known}

    def bsum(s):
        return sum(funcs.get(r, 0) for r in s)

    def hit(s):
        return sum(1 for r in s if r in funcs)

    print("== inventario ==")
    print("  .pdata entradas utiles : %d" % entries)
    print("  .pdata bytes cubiertos : %d" % covered)
    print("  .text bytes            : %d" % text_size)

    print("\n== CPU traducido ==")
    print("  emitidas (entry+extra) : %d funciones, %d bytes" % (len(tr), bsum(tr)))
    print("  sobre .pdata           : %.2f%% de funciones, %.2f%% de bytes"
          % (100.0 * hit(tr) / entries, 100.0 * bsum(tr) / covered))
    print("  sobre .text            : %.2f%% de bytes"
          % (100.0 * bsum(tr) / text_size))
    print("  known_union            : %d funciones, %d bytes (%.2f%% de .text)"
          % (len(kn), bsum(kn), 100.0 * bsum(kn) / text_size))
    print("  closure actual         : %d funciones, %d bytes (%.2f%% de .text)"
          % (len(cl), bsum(cl), 100.0 * bsum(cl) / text_size))
    print("  closure traducido      : %d de %d (%.2f%%), %d bytes (%.2f%% de .text)"
          % (hit(tr & cl), len(cl),
             100.0 * hit(tr & cl) / max(1, len(cl)),
             bsum(tr & cl), 100.0 * bsum(tr & cl) / text_size))
    print("  semillas               : %d" % len(seeds))
    faltan = sorted(cl - tr)
    print("  closure sin traducir   : %d" % len(faltan))
    for r in faltan[:10]:
        print("    0x%x  (%d bytes)" % (r, funcs.get(r, 0)))

    print("\n== HLE ==")
    src = open(os.path.join(ROOT, r"build\imports\imports.c"),
               encoding="utf-8", errors="replace").read()
    bodies = re.findall(r"void imp_[0-9a-f]+\(cpu_t \*c\) \{(.*?)\n\}", src, re.S)
    total = len(bodies)
    halting = sum(1 for b in bodies if "c->halt = 1" in b)
    trace_only = sum(1 for b in bodies
                     if "c->halt = 1" not in b and "xr_trace" in b
                     and len(b.strip().splitlines()) <= 3)
    real = total - halting - trace_only
    print("  imports con shim       : %d" % total)
    print("  stubs que haltean      : %d (%.1f%%)" % (halting, 100.0 * halting / total))
    print("  trace sin semantica    : %d (%.1f%%)"
          % (trace_only, 100.0 * trace_only / total))
    print("  con semantica real     : %d (%.1f%%)" % (real, 100.0 * real / total))

    print("\n== GPU ==")
    vt = os.path.join(ROOT, r"build\d3d12\vtables.json")
    if os.path.exists(vt):
        data = json.load(open(vt, encoding="utf-8"))
        n_if = 0
        n_m = 0
        if isinstance(data, dict):
            n_if = len(data)
            for v in data.values():
                if isinstance(v, dict):
                    n_m += len(v)
                elif isinstance(v, list):
                    n_m += len(v)
        elif isinstance(data, list):
            n_if = len(data)
            for v in data:
                if isinstance(v, dict):
                    for k in ("methods", "vtable", "entries"):
                        if k in v and isinstance(v[k], list):
                            n_m += len(v[k])
        print("  interfaces COM mapeadas: %d" % n_if)
        print("  metodos COM inventario : %d" % n_m)
    gen = os.path.join(ROOT, r"build\d3d12\proxy_gen.c")
    if os.path.exists(gen):
        g = open(gen, encoding="utf-8", errors="replace").read()
        print("  stubs proxy generados  : %d" % len(re.findall(r"\bpx_[A-Za-z0-9_]+\(", g)))
    proxy_c = os.path.join(ROOT, r"build\d3d12\proxy.c")
    print("  proxy.c implementado   : %s" % ("si" if os.path.exists(proxy_c) else "NO"))
    print("  draw calls traducidos  : 0")
    print("  shaders DXIL->SPIR-V   : 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
