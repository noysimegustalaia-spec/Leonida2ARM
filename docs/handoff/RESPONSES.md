# 05 - Responses to PASTE-07..11, and what was measured

This packet is the merge of two things:

* the contract set `00`..`04`, `PASTE-07`..`PASTE-11`, `src/`, `data/`,
  `tests/`, `samples/` (the request), and
* `responses/` - one translation unit per paste, as delivered by the external
  model, plus its own test and `NOTES.md` (the answer).

Nothing in `src/` was modified to make the responses build. They were compiled
as delivered, against the headers in `src/`.

## 1. Measured verification of `responses/`

All commands were run on the host that produced the rest of this packet, with
`gcc 16.2` (mingw-w64) and the Android NDK r28c clang, target
`aarch64-linux-android21`. `build/` was not involved: every response was
compiled from this packet's own `src/` and `responses/` trees.

| response | build (gcc, `-std=c99 -O2 -Wall -Wextra`) | run | aarch64 `-c` |
|---|---|---|---|
| `task1_shims/imports_extra.c` | 0 warnings | `checks=181 fails=0` | ok (both `imx_` and `-DXR_EXTRA_AS_IMP`) |
| `task2_proxy/proxy.c` | 0 warnings | `checks=16 fails=0` | ok |
| `task3_barriers/barriers.c` | 0 warnings | `checks=380 fails=0` | ok |
| `task4_rootsig/rootsig.c` | 0 warnings | `checks=107 fails=0` | ok |
| `task5_cmdbuf/cmdbuf.c` | 0 warnings | `checks=62 fails=0` (stream sha `a56a1180c1075ad9`) | ok |

Link surfaces used:

```
task1: gcc ... imports_extra.c imports_extra_test.c -I src
task2: gcc ... proxy.c proxy_test.c src/com.c src/proxy_gen.c -I src
task3: gcc ... barriers.c barriers_test.c
task4: gcc ... rootsig.c rootsig_test.c
task5: gcc ... cmdbuf.c cmdbuf_test.c
```

Object-level symbol check: `llvm-nm -g --defined-only` on each aarch64 object
shows no symbol that also exists in `src/com.c`, `src/proxy_gen.c` or
`src/imports.c`. `task1` is the exception by design - it exports `imx_<rva>`
unless built with `XR_EXTRA_AS_IMP`, which is what its `NOTES.md` says.

## 2. Per-response notes

### task1 - IAT shims (`imports_extra.c`)

Exports 39 shims: 37 requested names that have an exact IAT slot in
`data/imports.json`, plus `CreateEventA`/`CreateMutexA`. 17 requested names have
no exact slot and are not invented. It does **not** duplicate the three names
that already have bodies in `src/imports.c`.

Measured mismatch: its `NOTES.md` says `166 checks`; the delivered test binary
prints `181`. The count in the binary is the authoritative one - the note is
stale, the test is not.

Integration is a two-pass build and is not done yet: `src/imports.c` must be
compiled with the 39 colliding `imp_<rva>` names redirected, then this TU built
with `-DXR_EXTRA_AS_IMP`. Until that happens this file is a verified object, not
a linked part of `gamecore.exe`.

### task2 - D3D12 proxy (`proxy.c`)

Real implementation, not a stub table: it keeps a 4096-entry cell table, a
4096-entry `Map`/`Unmap` table with guest-side staging, an sret-aware argument
shifter (`px_marg(c, sret, n)` -> `px_arg(c, n + (sret ? 2 : 1))`), a bounded
call ring, and one cached vtable per interface so `px_new` does not drain the
20 MiB synth range.

It touches only `c->r[0]`/`c->v[0]` on return. `16` checks pass, of which the
sret ordering and the `Map` lifetime are the two the contract flagged as likely
bugs.

### task3 - barriers (`barriers.c`)

`barriers_translate`, `barriers_merge`, `barriers_is_buffer_state`,
`barriers_name`. All Vulkan constants are spelled numerically, so the file
compiles with no Vulkan headers. `380` checks pass.

Two behaviours it declares `UNVERIFIED` matter for correctness later:
queue-family indices are `0xFFFFFFFF` (no ownership transfer is measured), and
split begin/end pairs are matched LIFO per subresource value because
`barriers_merge` has no resource identity. Both are acceptable now and both
have to be revisited when a real command stream exists.

### task4 - root signature (`rootsig.c`)

`rootsig_parse`, `rootsig_bind_set`. One CBV/SRV/UAV/sampler ordinal space, as
`04_CONTRACTS.md` requires, and it rejects unknown descriptor-range types
instead of guessing. `107` checks pass.

### task5 - command buffer (`cmdbuf.c`)

19 opcodes, 32-byte canonical records, `cmdbuf_write`/`cmdbuf_write_n` for
byte-exact comparison. `62` checks pass and the stream over the test command
sequence hashes to `a56a1180c1075ad9`, i.e. it is reproducible.

This is the artefact PASTE-10 asked for: the backend emits bytes, not Vulkan
calls, so a differential test can prove the guest-visible command stream
without a GPU.

## 3. What is verified and what is not

Verified:

* every response compiles with zero warnings under the stated flags;
* every response compiles to an aarch64 object;
* every response passes its own test with `fails=0`;
* no symbol collides with the existing objects, except the intentional
  `imports_extra` overlap described above.

Not verified, and not claimed:

* no Android **link** was performed - only `-c`;
* `proxy.c` has never been driven by lifted guest code, only by its own test;
* `barriers.c` output has never been passed to a Vulkan driver;
* `rootsig.c` has never been fed a real serialised root signature from the
  binary - the only vectors are the ones in its test;
* `cmdbuf.c` records are not yet consumed by any backend.

## 4. What is still missing from the five pastes

Nothing. All five pastes have a delivered unit that builds and passes. The
remaining work is integration, not new code:

1. rebuild `src/imports.c` + `imports_extra.c` as the two-pass object set and
   relink;
2. call `px_init(c)` once, after the arena is ready. Every generated thunk in
   `src/proxy_gen.c` already ends in `px_dispatch`, so no stub table has to be
   replaced - the only missing link is that `px_init` is declared and never
   called;
3. wire `cmdbuf_*` to the `ID3D12GraphicsCommandList` handlers;
4. feed `rootsig_parse` from `D3D12SerializeVersionedRootSignature`;
5. call `barriers_merge` from `ResourceBarrier` and feed the result to the
   backend.

## 5. Integration status (measured, 25-nov)

| # | step | state | evidence |
|---|---|---|---|
| 1 | `imports_extra.c` linked into the build | **done** | `build\win\imports_extra.o` (1 550 646 B) + `imports_extra.o` in the link line of `build_win.ps1` and `build_android.ps1` |
| 2 | `px_init(&g_cpu)` called once | **done** | `harness_android.c`, inside `xr_run()` after `xr_setup_natives()` |
| 3 | `cmdbuf_*` wired to `ID3D12GraphicsCommandList` | pending | - |
| 4 | `rootsig_parse` wired to `D3D12SerializeVersionedRootSignature` | pending | - |
| 5 | `barriers_merge` wired to `ResourceBarrier` | pending | - |

How step 1 was linked, and why it is not `-DXR_EXTRA_AS_IMP`:

* `-DXR_EXTRA_AS_IMP` renames the 39 delivered bodies to `imp_<rva>`, which
  collides with the 39 generated `imp_<rva>` stubs in `imports.c`. `llvm-nm`
  confirms **39/39 collisions**, so the flag cannot be used as-is.
* Instead the pack is compiled **unmodified** (default `imx_<rva>` names) and
  `tools/gen_imports.py` now emits a one-line delegate for the slots listed in
  `tools/imports_extra_slots.txt`:
  `void imp_<rva>(cpu_t *c) { imx_<rva>(c); }`.
  The delivered file stays byte-identical, and the generator stays the single
  source of truth for `imports.c`.
* `imports.c` now reports **78 implemented + 37 delegated + 472 missing = 587**.

Two slots were **deliberately taken back** from the pack, by measurement:

* `0x6793528 GetModuleHandleW` and `0x6793530 GetProcAddress`.
* The pack returns NULL for module names it does not own. The CRT at
  `0x55dd354` does `GetModuleHandleW(L"kernel32.dll")` and, on NULL, takes the
  cold block `0x55dd419` -> `__report_gsfailure(7)` -> `__fastfail(7)`
  (`int 0x29`), i.e. `abort()`. Measured halt: `rip=0x55e9c15`, import
  `RtlCaptureContext`, `rbx=0x7`.
* With the previous bodies (module base = image base for any name,
  `GetProcAddress` = NULL) the guest takes the `CreateEventW` fallback at
  `0x55dd3d7` and continues to `RegOpenKeyW` / `D3D12ConfigureVirtualMemoryX` /
  `VirtualAlloc`, exactly as before the pack was linked.
* This is a real HLE requirement, not a pack bug: module handles need a table
  (`kernel32`, `kernelbase`, `ntdll`, ...) before `GetModuleHandleW` can answer
  honestly. Recorded as an open item.
