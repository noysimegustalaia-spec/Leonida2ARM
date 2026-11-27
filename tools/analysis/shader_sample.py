"""Measure the RDNA2 -> SPIR-V -> Vulkan 1.1 pass rate on a stratified sample.

Two shaders proving the path works is a proof of concept. This harness answers
the question that decides whether the shader half of the port is viable:

    of N shaders spread across every stage, how many come out as SPIR-V that
    the Adreno 642L (Vulkan 1.1, SPIR-V 1.3 max) will accept?

Pipeline per shader, using Leonida's tools unchanged:

    .dxbc --fssm_unpack--> .fssm --shader_disasm--> .s --rdna2spirv--> .spv
          --spirv_v11--> .spv (1.3) --spirv-val --target-env vulkan1.1--> ok/fail

Sampling is by unique shader *name*, not by container. The audit tree has
26,503 .dxbc files but only 8,145 unique names: the rest are ~N variants of the
same program (one name has 261 files). Sampling files would let one family
dominate; sampling names measures logical coverage. One deterministic variant
per name is used (the lexicographically first file). Pass --by-file to sample
containers instead and compare the two weightings.

Two Windows details this harness handles:

  * rdna2spirv resolves the DXBC container as <parent-of-asm>/<stem>.dxbc, so
    the .dxbc must be copied into carve/ as well as src/;
  * stage_of() reads <parent-of-asm>/index.json, so the corpus index must be
    copied into carve/ too, or every shader is reported as "stage ?".

rdna2spirv's write_index() has no retry around os.replace(), and on Windows a
scanner can hold the destination open for a moment. That failure happens after
every .spv has been written, so the harness retries the invocation instead of
losing the run.

Usage:
    python tools/shader_sample.py --per-stage 20
    python tools/shader_sample.py --per-stage 5 --stages vs ps      # quick probe
    python tools/shader_sample.py --by-file --per-stage 20

Needs: Leonida's tools (--tools), LLVM_MC in the environment or on PATH, and
spirv-as/spirv-val (PATH, then the NDK shader-tools directory).
"""
import argparse
import collections
import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NDK_ROOT = os.environ.get("ANDROID_NDK", os.path.join(ROOT, "android-ndk-r28c"))
NDK_BIN = os.path.join(NDK_ROOT, "shader-tools", "windows-x86_64")
DEFAULT_TOOLS = r"leonida-tools"
DEFAULT_CORPUS = r"shader-corpus"
DEFAULT_LLVM_MC = "llvm-mc"


def find_tool(name):
    p = shutil.which(name)
    if p:
        return p
    p = os.path.join(NDK_BIN, name + ".exe")
    return p if os.path.isfile(p) else None


def run(cmd, env=None, timeout=7200):
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
    return r, time.time() - t0


def first_line(text, limit=200):
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:limit]
    return ""


def tail_lines(text, n=14):
    lines = [l for l in (text or "").splitlines() if l.strip()]
    return lines[-n:] if lines else []


def classify(msg):
    """Bucket a validator error into something countable."""
    m = (msg or "").lower()
    if not m:
        return "unknown"
    if "spv_ext_mesh_shader" in m or "mesh_shader" in m:
        return "mesh-shader"
    if "expected vector sizes" in m:
        return "select-not-rewritten"
    if "storage class" in m:
        return "entrypoint-interface"
    if "invalid spir-v binary version" in m:
        return "version-not-lowered"
    if "capability" in m:
        return "capability"
    if "not a multiple of 4" in m or "corrupt" in m:
        return "corrupt-output"
    if "unimplemented" in m or "unsupported" in m or "unknown instruction" in m:
        return "unsupported-instruction"
    if "no such file" in m:
        return "missing-input"
    return "other"


def pick(index, per_stage, stages, by_file):
    """Evenly spaced deterministic sample, stratified by stage.

    Default: one file per unique name (logical coverage). --by-file: one file
    per container (permutation-weighted).
    """
    groups = collections.defaultdict(list)
    for e in index:
        if e.get("stage") in stages:
            groups[e["stage"]].append(e)

    picked = []
    for st in stages:
        rows = sorted(groups.get(st, []), key=lambda e: e["file"])
        if not by_file:
            seen = set()
            unique = []
            for e in rows:
                if e["name"] not in seen:
                    seen.add(e["name"])
                    unique.append(e)
            rows = unique
        if not rows:
            continue
        if len(rows) <= per_stage:
            chosen = rows
        else:
            step = len(rows) / float(per_stage)
            chosen = [rows[int(i * step)] for i in range(per_stage)]
        picked.extend(chosen)
    return picked


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=DEFAULT_CORPUS)
    ap.add_argument("--tools", default=DEFAULT_TOOLS)
    ap.add_argument("--out", default=os.path.join(ROOT, "build", "shader-sample"))
    ap.add_argument("--per-stage", type=int, default=20)
    ap.add_argument("--stages", nargs="+", default=["vs", "ps", "cs", "ms", "gs"])
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--by-file", action="store_true",
                    help="sample containers instead of unique names")
    ap.add_argument("--llvm-mc", default=os.environ.get("LLVM_MC", DEFAULT_LLVM_MC))
    args = ap.parse_args()

    spirv_val = find_tool("spirv-val")
    if not spirv_val:
        print("spirv-val not found (PATH or NDK shader-tools)")
        return 2

    index_path = os.path.join(args.corpus, "index.json")
    index = json.load(open(index_path, encoding="utf-8"))
    picked = pick(index, args.per_stage, args.stages, args.by_file)
    if not picked:
        print("nothing selected")
        return 2

    # file stem is the identity everywhere: fssm_unpack, shader_disasm and
    # rdna2spirv all derive their output name from it.
    for e in picked:
        e["stem"] = e["file"][:-5]

    out = os.path.abspath(args.out)
    shutil.rmtree(out, ignore_errors=True)
    src = os.path.join(out, "src")
    asm = os.path.join(out, "asm")
    carve = os.path.join(out, "carve")
    carve_asm = os.path.join(carve, "asm")
    carve_fssm = os.path.join(carve, "fssm")
    spv = os.path.join(carve, "spv")
    v11 = os.path.join(out, "v11")
    for d in (src, asm, carve, carve_asm, carve_fssm, spv, v11):
        os.makedirs(d, exist_ok=True)

    names = {e["name"] for e in index}
    counts = collections.Counter(e["stage"] for e in picked)
    print("corpus: %d containers, %d distinct names" % (len(index), len(names)))
    print("sample: %d %s (%s)" % (
        len(picked), "containers" if args.by_file else "unique names",
        ", ".join("%s=%d" % (k, counts[k]) for k in args.stages if counts[k])))

    # ---- 1. carve the containers ------------------------------------------
    for e in picked:
        s = os.path.join(args.corpus, e["file"])
        shutil.copyfile(s, os.path.join(src, e["file"]))
        # rdna2spirv resolves <parent-of-asm>/<stem>.dxbc, i.e. carve/<stem>.dxbc
        shutil.copyfile(s, os.path.join(carve, e["file"]))
    r, dt = run([sys.executable, os.path.join(args.tools, "fssm_unpack.py"), src])
    print("[1] fssm_unpack   %.1fs  %s" % (dt, first_line(r.stdout) or first_line(r.stderr)))
    if r.returncode != 0:
        print("    " + (first_line(r.stderr) or "exit %d" % r.returncode))

    # ---- 2. disassemble ---------------------------------------------------
    env = dict(os.environ)
    env["LLVM_MC"] = args.llvm_mc
    env["PATH"] = NDK_BIN + os.pathsep + env.get("PATH", "")
    fssm_dir = os.path.join(src, "fssm")
    r, dt = run([sys.executable, os.path.join(args.tools, "shader_disasm.py"),
                 fssm_dir, "--out", asm, "--jobs", str(args.jobs)], env=env)
    print("[2] shader_disasm %.1fs  %s" % (dt, first_line(r.stdout) or first_line(r.stderr)))
    if r.returncode != 0:
        print("    " + (first_line(r.stderr) or "exit %d" % r.returncode))

    # ---- 3. translator layout --------------------------------------------
    # stage_of() reads <parent-of-asm>/index.json; without it every shader is
    # "stage ?" and nothing translates.
    shutil.copyfile(index_path, os.path.join(carve, "index.json"))
    for f in os.listdir(fssm_dir):
        if f.endswith(".fssm"):
            shutil.copyfile(os.path.join(fssm_dir, f), os.path.join(carve_fssm, f))
    for f in os.listdir(asm):
        if f.endswith(".s"):
            shutil.copyfile(os.path.join(asm, f), os.path.join(carve_asm, f))

    crash_log = []
    for attempt in range(1, 4):
        r, dt = run([sys.executable, os.path.join(args.tools, "rdna2spirv.py"),
                     carve_asm, "--out", spv], env=env)
        lines = (r.stdout or "").strip().splitlines()
        print("[3] rdna2spirv   %.1fs  %s" % (
            dt, lines[0] if lines else first_line(r.stderr) or "exit %d" % r.returncode))
        for line in lines[1:26]:
            print("    " + line)
        if r.returncode == 0:
            break
        crash_log = tail_lines(r.stderr)
        locked = ("PermissionError" in (r.stderr or "")
                  and "write_index" in (r.stderr or ""))
        if locked and attempt < 3:
            print("    write_index locked by a scanner; retrying (%d/3)" % attempt)
            time.sleep(1.0)
            continue
        if locked:
            print("    write_index still locked; outputs are on disk, continuing")
        else:
            print("    translator failed: " + (first_line(r.stderr) or "exit %d" % r.returncode))
        break

    produced = {f[:-4] for f in os.listdir(spv) if f.endswith(".spv")}
    print("    translated: %d/%d" % (len(produced), len(picked)))

    # ---- 4. down-convert to SPIR-V 1.3 ------------------------------------
    r, dt = run([sys.executable, os.path.join(ROOT, "tools", "analysis", "spirv_v11.py"),
                 spv, "-o", v11])
    print("[4] spirv_v11    %.1fs  %s" % (dt, first_line(r.stdout) or first_line(r.stderr)))
    converted = {f[:-4] for f in os.listdir(v11) if f.endswith(".spv")}
    print("    converted:  %d/%d" % (len(converted), len(produced)))

    # ---- 5. validate ------------------------------------------------------
    rows = []
    for e in picked:
        stem = e["stem"]
        row = {
            "name": e["name"],
            "file": e["file"],
            "stem": stem,
            "stage": e["stage"],
            "fssm": os.path.isfile(os.path.join(carve_fssm, stem + ".fssm")),
            "asm": os.path.isfile(os.path.join(carve_asm, stem + ".s")),
            "spv": stem in produced,
            "v12": False,
            "v11": False,
            "reason": "",
            "err": "",
        }
        if row["spv"]:
            p12 = os.path.join(spv, stem + ".spv")
            r12 = run([spirv_val, "--target-env", "vulkan1.2", p12])[0]
            row["v12"] = r12.returncode == 0
            p11 = os.path.join(v11, stem + ".spv")
            if os.path.isfile(p11):
                r11 = run([spirv_val, "--target-env", "vulkan1.1", p11])[0]
                row["v11"] = r11.returncode == 0
                if not row["v11"]:
                    row["err"] = first_line(r11.stderr)
                    row["reason"] = classify(r11.stderr)
            else:
                row["reason"] = "pass-failed"
            if not row["v12"] and not row["reason"]:
                row["err"] = first_line(r12.stderr)
                row["reason"] = classify(r12.stderr)
        elif row["asm"]:
            row["reason"] = "translate-failed"
        elif row["fssm"]:
            row["reason"] = "disasm-failed"
        else:
            row["reason"] = "no-fssm"
        rows.append(row)

    # ---- 6. report --------------------------------------------------------
    print("")
    print("%-4s %5s %5s %5s %5s %5s %6s" %
          ("st", "n", "fssm", "asm", "spv", "v1.1", "pass%"))
    for st in args.stages:
        rs = [r_ for r_ in rows if r_["stage"] == st]
        if not rs:
            continue
        c = collections.Counter()
        for r_ in rs:
            for k in ("fssm", "asm", "spv", "v11"):
                c[k] += 1 if r_[k] else 0
        print("%-4s %5d %5d %5d %5d %5d %6.1f" %
              (st, len(rs), c["fssm"], c["asm"], c["spv"], c["v11"],
               100.0 * c["v11"] / len(rs)))

    n = len(rows)
    ok11 = sum(1 for r_ in rows if r_["v11"])
    ok12 = sum(1 for r_ in rows if r_["v12"])
    print("%-4s %5d %5d %5d %5d %5d %6.1f" %
          ("ALL", n,
           sum(1 for r_ in rows if r_["fssm"]),
           sum(1 for r_ in rows if r_["asm"]),
           sum(1 for r_ in rows if r_["spv"]),
           ok11, 100.0 * ok11 / n))
    print("")
    print("raw translator output valid vulkan1.2: %d/%d" % (ok12, n))
    print("after spirv_v11 valid vulkan1.1:      %d/%d (%.1f%%)" % (ok11, n, 100.0 * ok11 / n))

    reasons = collections.Counter(r_["reason"] for r_ in rows if not r_["v11"])
    if reasons:
        print("")
        print("vulkan1.1 failures:")
        for k, v in reasons.most_common():
            print("  %-26s %d" % (k, v))
            sample = next((r_["err"] for r_ in rows
                           if not r_["v11"] and r_["reason"] == k and r_["err"]), "")
            if sample:
                print("      " + sample)

    report = {
        "mode": "file" if args.by_file else "name",
        "per_stage": args.per_stage,
        "selected": n,
        "by_stage": dict(counts),
        "translated": len(produced),
        "converted": len(converted),
        "valid_v12": ok12,
        "valid_v11": ok11,
        "reasons": dict(reasons),
        "crash_log": crash_log,
        "rows": rows,
    }
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    print("")
    print("report: " + os.path.join(out, "report.json"))
    return 0 if ok11 == n else 1


if __name__ == "__main__":
    sys.exit(main())
