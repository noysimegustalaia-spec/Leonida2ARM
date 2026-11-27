"""Offline check for the hand-written AArch64 file.

The assembly cannot run on the host, but three classes of mistake can be caught
without a phone, and one of them already happened:

  * a symbol the header declares but the .S does not export (this is exactly the
    `mul4` vs `palette` link error that cost a build);
  * the file stops assembling after an edit;
  * a routine stops being a leaf (adds a stack frame or clobbers a callee-saved
    register), which silently changes its cost and its ABI.

Checks:
  1. NDK clang assembles app/src/neon_math_asm.S for aarch64-linux-android.
  2. Every `.global phase0_*` has a matching `.type` and `.size`.
  3. The set of exported symbols equals the set declared in neon_math.h.
  4. llvm-nm reports all of them as defined text symbols.
  5. No routine writes to the stack (no `[sp,` destination) and none uses a
     callee-saved register (x19-x28, v8-v15).
  6. Every routine ends with `ret`.

Usage:
    python tools/test_asm.py
Exit code 0 when every check passes.
"""
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ASM = os.path.join(ROOT, "app", "src", "neon_math_asm.S")
HDR = os.path.join(ROOT, "app", "src", "neon_math.h")
NDK_ROOT = os.environ.get("ANDROID_NDK", os.path.join(ROOT, "android-ndk-r28c"))
BIN = os.path.join(NDK_ROOT, "toolchains", "llvm",
                   "prebuilt", "windows-x86_64", "bin")

checks = 0
fails = []


def check(cond, label, detail=""):
    global checks
    checks += 1
    if not cond:
        fails.append("%s %s" % (label, detail))
    print("  [%s] %s%s" % ("PASS" if cond else "FAIL", label,
                           ("  " + detail) if detail and not cond else ""))


def main():
    if not os.path.isfile(ASM):
        print("missing " + ASM)
        return 2
    if not os.path.isfile(HDR):
        print("missing " + HDR)
        return 2

    src = open(ASM, encoding="utf-8").read()
    hdr = open(HDR, encoding="utf-8").read()

    # ---- 1. assemble ------------------------------------------------------
    clang = os.path.join(BIN, "clang.exe")
    if not os.path.isfile(clang):
        print("SKIP: ndk clang not found; set ANDROID_NDK to the NDK root")
        return 0
    check(True, "ndk clang present", clang)
    tmp = tempfile.mkdtemp(prefix="p0asm-")
    obj = os.path.join(tmp, "neon_math_asm.o")
    r = subprocess.run([clang, "--target=aarch64-linux-android29", "-c", ASM,
                        "-o", obj], capture_output=True, text=True)
    check(r.returncode == 0, "assembles for aarch64",
          (r.stderr or "").strip().splitlines()[-1] if r.stderr.strip() else "")

    # ---- 2. global / type / size triples ----------------------------------
    globals_ = re.findall(r"^\s*\.global\s+(phase0_\w+)", src, re.M)
    types = set(re.findall(r"^\s*\.type\s+(phase0_\w+)", src, re.M))
    sizes = set(re.findall(r"^\s*\.size\s+(phase0_\w+)", src, re.M))
    check(len(globals_) > 0, "declares at least one routine", str(len(globals_)))
    check(len(globals_) == len(set(globals_)), "no duplicate .global",
          str(globals_))
    check(set(globals_) == types, "every .global has a .type",
          str(sorted(set(globals_) - types)))
    check(set(globals_) == sizes, "every .global has a .size",
          str(sorted(set(globals_) - sizes)))

    # ---- 3. header and assembly agree -------------------------------------
    m = re.search(r'extern "C"\s*\{(.*?)\n\}', hdr, re.S)
    declared = set()
    if m:
        declared = set(re.findall(r"\b(phase0_\w+)\s*\(", m.group(1)))
    check(bool(declared), "header declares the routines", str(sorted(declared)))
    check(declared == set(globals_), "header == .S exports",
          "only-in-header=%s only-in-asm=%s" % (
              sorted(declared - set(globals_)), sorted(set(globals_) - declared)))

    # ---- 4. symbols in the object ----------------------------------------
    nm = os.path.join(BIN, "llvm-nm.exe")
    if os.path.isfile(nm) and os.path.isfile(obj):
        r = subprocess.run([nm, "--defined-only", obj], capture_output=True,
                           text=True)
        defined = set(re.findall(r"\bT\s+(phase0_\w+)", r.stdout))
        check(set(globals_) <= defined, "all routines are T in the object",
              str(sorted(set(globals_) - defined)))
    else:
        check(False, "llvm-nm available", nm)

    # ---- 5. leaf-ness -----------------------------------------------------
    # A destination `[sp,` means a stack frame; x19-x28 / v8-v15 as a
    # destination or a bare source operand means the callee must save them.
    body = re.sub(r"//[^\n]*", "", src)
    stack = [ln.strip() for ln in body.splitlines()
             if re.search(r"\b(stp|str|stur)\b[^\n]*\[sp", ln)]
    check(not stack, "no routine writes to the stack", "; ".join(stack[:3]))
    callee = [ln.strip() for ln in body.splitlines()
              if re.search(r"\b(x(19|2[0-8])|w(19|2[0-8])|v(8|9|1[0-5]))\b", ln)]
    check(not callee, "no callee-saved register use", "; ".join(callee[:3]))

    # ---- 6. every routine returns ----------------------------------------
    # Split on the .size directives: each chunk must contain a `ret`.
    chunks = re.split(r"^\s*\.size\s+phase0_\w+", src, flags=re.M)[:-1]
    check(len(chunks) == len(globals_), "one chunk per routine",
          "%d chunks / %d routines" % (len(chunks), len(globals_)))
    missing = [g for g, c in zip(globals_, chunks) if not re.search(r"\bret\b", c)]
    check(not missing, "every routine has a ret", str(missing))

    print("")
    if fails:
        print("%d/%d checks passed, %d FAILED" % (checks - len(fails), checks,
                                                  len(fails)))
        for f in fails:
            print("  FAIL " + f)
        return 1
    print("%d/%d checks passed" % (checks, checks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
