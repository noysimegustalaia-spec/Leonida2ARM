#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Phase 0 contributors
"""Generador de stubs declarativos de imports (Windows x64 shim convention).

Entrada : imports.json (lista de {rva,dll,name}) + stubs.rules
Salida  : <out>.c  <out>.h  <out>_slots.txt  <out>_report.json
Nunca inventa exito: ok0/true1/custom exigen fidelity deuda|parcial y nota.
"""
import argparse, json, sys, os

ERR_NOT_IMPL = 120  # ERROR_CALL_NOT_IMPLEMENTED
KINDS = {  # kind: (retval, lasterror, needs_debt)
    "bool0":  (0, ERR_NOT_IMPL, False),
    "ptr0":   (0, ERR_NOT_IMPL, False),
    "hr_fail": (0x80004001, 0, False),
    "nt_fail": (0xC0000002, 0, False),
    "int_m1": (0xFFFFFFFF, ERR_NOT_IMPL, False),
    "ptr_m1": (0xFFFFFFFFFFFFFFFF, ERR_NOT_IMPL, False),
    "halt":   (0, 0, False),
    "ok0":    (0, 0, True),
    "true1":  (1, 0, True),
    "custom": (None, 0, True),
}
FIDELITY = {"diagnostico", "parcial", "deuda", "ok"}


class GenError(Exception):
    pass


def parse_int(s, where):
    try:
        return int(s.strip(), 0)
    except ValueError:
        raise GenError(f"{where}: numero invalido '{s}'")


def parse_rules(text):
    rules = {}
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        f = [x.strip() for x in line.split("|")]
        f += [""] * (6 - len(f))
        key, kind, ret, err, fid, note = f[:6]
        where = f"rules:{n}"
        if not key:
            raise GenError(f"{where}: falta la clave")
        key = key.lower()
        if key in rules:
            raise GenError(f"{where}: regla duplicada '{key}'")
        if kind not in KINDS:
            raise GenError(f"{where}: kind desconocido '{kind}'")
        dret, derr, debt = KINDS[kind]
        if kind == "custom":
            if ret == "":
                raise GenError(f"{where}: custom exige retval")
            dret = parse_int(ret, where)
        elif ret != "":
            dret = parse_int(ret, where)
        if err != "":
            derr = parse_int(err, where)
        fid = fid or "diagnostico"
        if fid not in FIDELITY:
            raise GenError(f"{where}: fidelity desconocida '{fid}'")
        if debt and fid not in ("deuda", "parcial"):
            raise GenError(f"{where}: '{kind}' devuelve exito: exige fidelity deuda|parcial")
        if debt and not note:
            raise GenError(f"{where}: '{kind}' exige nota con el sintoma esperado")
        if not (0 <= dret < 1 << 64) or not (0 <= derr < 1 << 32):
            raise GenError(f"{where}: valor fuera de rango")
        rules[key] = dict(kind=kind, ret=dret, err=derr, fidelity=fid, note=note)
    return rules


def match(rules, dll, name):
    d = dll.lower()
    for k in (f"{d}!{name}".lower(), name.lower(), f"{d}!*", ):
        if k in rules:
            return rules[k], k
    return None, None


def cstr(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def generate(imports, rules, skip, all_remaining, allow_unmatched, header, prefix, rvafmt, genh="stubs_gen.h"):
    seen = set()
    entries, unmatched, skipped = [], [], []
    for imp in imports:
        for k in ("rva", "dll", "name"):
            if k not in imp:
                raise GenError(f"import sin campo '{k}': {imp}")
        rva = imp["rva"] if isinstance(imp["rva"], int) else int(imp["rva"], 0)
        if rva in seen:
            raise GenError(f"rva duplicada 0x{rva:x}")
        seen.add(rva)
        if rva in skip:
            skipped.append(rva)
            continue
        r, key = match(rules, imp["dll"], imp["name"])
        if r is None and all_remaining:
            r = dict(KINDS_default(all_remaining), note="sin regla: modo descubrimiento")
            key = "*remaining*"
        if r is None:
            unmatched.append(f"{imp['dll']}!{imp['name']}")
            continue
        entries.append(dict(rva=rva, dll=imp["dll"], name=imp["name"], rule=key, **r))
    if unmatched and not allow_unmatched:
        raise GenError("imports sin regla (usa --allow-unmatched o --all-remaining): "
                       + ", ".join(unmatched[:10]) + (" ..." if len(unmatched) > 10 else ""))
    entries.sort(key=lambda e: e["rva"])
    L = ["/* GENERADO por gen_stubs.py. No editar a mano. */",
         f'#include "{header}"', f'#include "{genh}"', "#include <stdint.h>", ""]
    for i, e in enumerate(entries):
        fn = prefix + (rvafmt % e["rva"])
        e["fn"] = fn
        L.append(f"/* {e['dll']}!{e['name']}  [{e['kind']}/{e['fidelity']}] {e['note']} */")
        L.append(f"void {fn}(cpu_t *c) {{")
        L.append(f"    xr_stub_trace(c, {i});")
        if e["kind"] == "halt":
            L.append("    c->halt = 1;")
        else:
            L.append(f"    c->r[0] = 0x{e['ret']:x}ULL;")
            if e["err"]:
                L.append(f"    XR_STUB_SETERR(c, {e['err']}u);")
        L.append("}\n")
    L.append("const xr_stub_entry xr_stub_entries[] = {")
    for e in entries:
        L.append(f"    {{0x{e['rva']:x}u, {e['fn']}, {cstr(e['dll'] + '!' + e['name'])}, "
                 f"{cstr(e['kind'])}, {cstr(e['fidelity'])}}},")
    L.append("};")
    L.append(f"const unsigned xr_stub_count = {len(entries)}u;\n")
    c_text = "\n".join(L)
    h = ["/* GENERADO */", "#ifndef XR_STUBS_GEN_H", "#define XR_STUBS_GEN_H", f'#include "{header}"',
         "typedef struct { unsigned rva; void (*fn)(cpu_t *); const char *name, *kind, *fidelity; } xr_stub_entry;",
         "extern const xr_stub_entry xr_stub_entries[];", "extern const unsigned xr_stub_count;"]
    h += [f"void {e['fn']}(cpu_t *c);" for e in entries] + ["#endif", ""]
    slots = "".join(f"{e['rva']:x} {e['fn']} {e['dll']}!{e['name']}\n" for e in entries)
    report = dict(count=len(entries), skipped=[f"0x{r:x}" for r in sorted(skipped)],
                  unmatched=unmatched,
                  debts=[dict(rva=f"0x{e['rva']:x}", name=e["name"], fidelity=e["fidelity"], note=e["note"])
                         for e in entries if e["fidelity"] in ("deuda", "parcial")],
                  by_kind={k: sum(1 for e in entries if e["kind"] == k) for k in sorted({e["kind"] for e in entries})})
    return c_text, "\n".join(h), slots, json.dumps(report, indent=2, sort_keys=True) + "\n"


def KINDS_default(kind):
    if kind not in KINDS or KINDS[kind][2]:
        raise GenError(f"--all-remaining solo admite kinds de fallo, no '{kind}'")
    ret, err, _ = KINDS[kind]
    return dict(kind=kind, ret=ret, err=err, fidelity="diagnostico")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--imports", required=True)
    ap.add_argument("--rules", required=True)
    ap.add_argument("--out", required=True, help="prefijo de salida (sin extension)")
    ap.add_argument("--skip-rvas", default="", help="fichero con RVAs ya implementados (una por linea) ")
    ap.add_argument("--all-remaining", default="", metavar="KIND")
    ap.add_argument("--allow-unmatched", action="store_true")
    ap.add_argument("--header", default="runtime.h")
    ap.add_argument("--prefix", default="imx_")
    ap.add_argument("--rva-format", default="%x", help="formato del RVA en el nombre (ej. %%x, %%08x)")
    a = ap.parse_args(argv)
    try:
        with open(a.imports, encoding="utf-8") as f:
            imports = json.load(f)
        with open(a.rules, encoding="utf-8") as f:
            rules = parse_rules(f.read())
        skip = set()
        if a.skip_rvas:
            with open(a.skip_rvas, encoding="utf-8") as f:
                skip = {int(x.split("#")[0].strip(), 0) for x in f if x.split("#")[0].strip()}
        c, h, s, r = generate(imports, rules, skip, a.all_remaining, a.allow_unmatched,
                              a.header, a.prefix, a.rva_format, os.path.basename(a.out) + ".h")
    except (GenError, OSError, json.JSONDecodeError) as e:
        print(f"gen_stubs: error: {e}", file=sys.stderr)
        return 2
    for ext, txt in ((".c", c), (".h", h), ("_slots.txt", s), ("_report.json", r)):
        with open(a.out + ext, "w", encoding="utf-8", newline="\n") as f:
            f.write(txt if txt.endswith("\n") else txt + "\n")
    print(f"gen_stubs: {json.loads(r)['count']} stubs -> {a.out}.c")
    return 0


if __name__ == "__main__":
    sys.exit(main())
