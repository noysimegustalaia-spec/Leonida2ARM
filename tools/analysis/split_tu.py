"""Split a generated recomp.c into N translation units.

The generator emits a perfectly regular file:

    #include "runtime.h"
    #include "imports.h"

    /* forward declarations */
    void f_XXXX(cpu_t *c);
    ... (one per function)

    void f_XXXX(cpu_t *c) {
    ...
    }

so the split is mechanical: every chunk keeps the whole preamble (includes +
all forward declarations) and defines only its own share of the bodies.  The
linker resolves the cross-chunk calls.  Labels live inside function scope, so
splitting never collides.

Usage:
    python tools/split_tu.py IN.c OUTDIR --parts 8
    python tools/split_tu.py IN.c OUTDIR --per-part 2000
"""
import argparse
import json
import os
import re

DEF_RE = re.compile(r"^void (f_[0-9a-f]+)\(cpu_t \*c\) \{$", re.M)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("outdir")
    ap.add_argument("--parts", type=int, default=0)
    ap.add_argument("--per-part", type=int, default=0)
    ap.add_argument("--prefix", default="tu")
    args = ap.parse_args()

    s = open(args.src, encoding="utf-8", errors="replace").read()
    defs = list(DEF_RE.finditer(s))
    if not defs:
        raise SystemExit("no function definitions found")
    preamble = s[: defs[0].start()]
    if "/* forward declarations */" not in preamble:
        raise SystemExit("unexpected preamble (no forward-declaration marker)")

    # Each body runs from its own match start to the next one.
    bodies = []
    for i, m in enumerate(defs):
        end = defs[i + 1].start() if i + 1 < len(defs) else len(s)
        bodies.append((m.group(1), s[m.start():end]))

    n = len(bodies)
    if args.per_part:
        nparts = (n + args.per_part - 1) // args.per_part
    elif args.parts:
        nparts = args.parts
    else:
        raise SystemExit("give --parts or --per-part")
    nparts = max(1, min(nparts, n))

    per = (n + nparts - 1) // nparts
    os.makedirs(args.outdir, exist_ok=True)

    manifest = {"source": os.path.abspath(args.src), "functions": n,
                "parts": nparts, "chunks": []}
    total = 0
    for k in range(nparts):
        lo, hi = k * per, min(n * 1, (k + 1) * per)
        if lo >= hi:
            continue
        name = "%s_%03d.c" % (args.prefix, k)
        path = os.path.join(args.outdir, name)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(preamble)
            for _, body in bodies[lo:hi]:
                f.write(body)
        size = os.path.getsize(path)
        total += size
        manifest["chunks"].append({"file": name, "first": lo, "count": hi - lo,
                                   "bytes": size})
        print("%-14s %5d funcs  %10d B" % (name, hi - lo, size))
    manifest["bytes_total"] = total
    with open(os.path.join(args.outdir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1)
    print("total %d functions, %d parts, %d B" % (n, nparts, total))


if __name__ == "__main__":
    main()
