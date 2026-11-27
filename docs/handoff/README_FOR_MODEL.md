# Read this first

This archive is the working state of a **static recompilation** project: an
x86-64 Windows game binary is lifted to portable C99 at build time, and that C is
compiled for ARM64/Android and rendered through Vulkan. The binary is never
interpreted and never executed as x86.

You are being asked to **implement five well-specified modules** and to audit one
existing one. You are not being asked to design the port, rewrite the lifter, or
propose a different approach.

## 1. Read in this order

| # | File | Why |
|---|---|---|
| 1 | `00_PROJECT_STATE.md` | measured facts, architecture, ABI, what exists and what does not |
| 2 | `01_ABI.md` | the exact contract: `cpu_t`, guest memory, calling convention, native slot bridge |
| 3 | `03_ROADMAP.md` | what unblocks a drawn frame, in dependency order |
| 4 | `04_CONTRACTS.md` | the exact C surface of the four missing modules |
| 5 | `05_RESPONSES.md` | round 1 is done: what exists in `responses/`, what was measured, what is still unverified |
| 6 | the `PASTE-*.md` matching the task you were given | your brief |
| 7 | `02_PIPELINE.md` | only if you need to build or extend the lifter |

`src/` is the real code, unmodified. `data/` is the measured data the docs refer
to. `tests/` is the existing test suite. `samples/emit_sample.c` is real output
of the lifter, so you can see the style before touching it. `responses/` is the
accepted round-1 work, one directory per paste, with its own harness and
`NOTES.md`.

## 2. What is real and what is a stub

Real, tested, in `src/`:

* `runtime.h` — CPU state, `xr_rd`/`xr_wr`, the native slot bridge, 282 `xr_`
  helpers. Compiles clean for `aarch64-linux-android21`.
* `com.c` — host-side D3D12 object model. 251 self-checks pass.
* `state_tables.c` — D3D12/DXGI enums to Vulkan enums. ~70 vectors pass.
* `imports.c` — 103 of 587 IAT shims implemented, including a 280 MiB guest heap
  and the registry probes on the boot path.
* `recomp.py` — the lifter. 26,269 functions emitted, 1 known failure.

Generated, do not edit:

* `proxy_gen.c` — `px_ifaces[]` (13), `px_thunks[]` (263), `px_methods[]` (263),
  and the per-interface vtable index arrays.

Missing (this is the work):

* `proxy.c` — guest cells, dispatch, call recording. → `PASTE-07_proxy.md`
* `barriers.c` — resource states to Vulkan barriers. → `PASTE-08_barriers.md`
* `rootsig.c` — serialized root signature parser. → `PASTE-09_rootsig.md`
* `cmdbuf.c` — deterministic 32-byte command stream. → `PASTE-10_cmdbuf.md`
* 40 more IAT shims. → `PASTE-11_shims.md`

## 3. Hard rules that apply to everything

1. **C99, self-contained.** Include only `<stdint.h>`, `<stddef.h>`,
   `<string.h>`. No `<windows.h>`, no `<d3d12.h>`, no `<vulkan.h>`, no libc
   allocation on the call path.
2. **Single-threaded by contract.** No atomics, no locks, no threads.
3. **No function pointers in guest memory.** A guest vtable holds *pseudo-
   addresses* produced by `xr_vtable` / `xr_native_slot`. Storing a real C
   pointer there breaks on aarch64 because clang may sign or relocate it.
4. **Bounds-check every guest pointer** against `[0, c->mem_size)` before
   writing, and write nothing on failure.
5. **Deterministic output.** Same input bytes, same output bytes. No timestamps,
   no pointer values, no hash-order iteration.
6. **Mark what you do not know.** Any value not established by a document or a
   measurement gets an `UNVERIFIED` comment and a defined fallback. Do not
   invent a constant to make a test pass.
7. **Never abort, never `longjmp`, never fake success** for something the caller
   will act on (file length, memory size, version).

## 4. How to deliver

For each task, produce exactly the files the `PASTE` asks for, with the names it
gives, plus a short `NOTES.md` listing every `UNVERIFIED` decision. Keep the
harness self-contained: a `main()` that builds its own inputs, prints
`checks=N fails=M`, and exits non-zero on failure. Do not send diffs against
files you were given, and do not send a replacement for any file in `src/`.

Every claim in your `NOTES.md` should be one of: *measured* (you ran it),
*documented* (a public spec says so), or *inferred* (you reasoned it out). Say
which.

## 5. What this project is **not** doing

* Not an x86 interpreter. No emulation loop at runtime.
* Not a from-scratch remake. The game logic is the lifted C.
* Not a hand translation of DXIL. Shaders go through an existing DXBC→SPIR-V
  path (7,751 of 8,145 unique shaders already convert).
* Not a video, cinematic or menu project. The only target is a correct frame.

## 6. Why there is no executable or asset in this archive

The archive is sources, headers, measured tables and test vectors only. The
translated translation unit is ~105 MB and the mapped image is ~201 MB; neither
can be read by a model and neither is needed to do the work above. Every
constant and every format the modules need is in `data/state_tables_ref.txt` or
in `src/`.
