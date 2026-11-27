# PASTE-07 — `proxy.c`: D3D12 host objects behind a guest cell

You are writing one C99 translation unit for a static recompilation project.
The zip you received contains the full contract set; read `04_CONTRACTS.md §1
and §2` first, then `01_ABI.md §3–§4`.

## What to produce

1. **`proxy.c`** — implements `px_init`, `px_new`, `px_dispatch`,
   `px_iface_id`, `px_cell_obj`, `px_cell_iface`, `px_calls`, `px_calls_reset`,
   `px_live_count`, the argument/out helpers and the handler table described in
   §2.6.
2. **`proxy_test.c`** — a self-contained `main()` with the eight checks in §2.8,
   plus a 64 MiB static arena and a `cpu_t` it fills in itself. No framework, no
   `assert.h`; count checks and print `checks=N fails=M`, exit non-zero if
   `fails` is non-zero or `checks != N` at the end.
3. **`NOTES.md`** — at most 40 lines: every value you marked `UNVERIFIED`, every
   handler you could not implement, and any place where the contract left a
   choice and you made one.

## Inputs you may rely on

`com.h`, `proxy.h`, `proxy_gen.c`, `runtime.h`, `state_tables.h`. They are in
`src/`. Do not modify them. `proxy_gen.c` is generated: it provides
`px_ifaces[]` (13 entries), `px_thunks[]` (263 entries), `px_methods[]`
(263 entries) and the three counts.

## Hard rules

* C99. Include only `<stdint.h>`, `<stddef.h>`, `<string.h>`.
* No `malloc`, no `printf` in `proxy.c` (the test may print).
* No function pointer stored in guest memory. Guest vtables hold pseudo-addresses
  from `xr_vtable` / `xr_native_slot`.
* `px_dispatch` must never write any register other than `c->r[0]`, and `c->v[0]`
  for a float return. Never touch `c->r[4]`.
* Bounds-check every guest pointer before writing: `[0, c->mem_size)`.
* Struct-return methods (`px_slot_sret`) take `this` in `r[2]` and the out
  pointer in `r[1]`. Getting this backwards is the most likely bug; test it.
* A slot that is not implemented returns `S_OK` (0), is traced at most once per
  `(iface, slot)`, and is still recorded.
* `px_init` must be idempotent.

## Two things that will not be obvious

1. `px_new` needs a guest vtable, and `xr_vtable` consumes the synth bump
   allocator. Creating and destroying thousands of objects will exhaust the
   20 MiB range. Cache **one** vtable per interface in a `static uint64_t` and
   reuse it. Document this in `NOTES.md`.
2. `Map` must return a guest address that stays valid until `Unmap` and can be
   read by the backend. Allocate it from the guest heap described in
   `01_ABI.md §2`, not from the synth range, and keep one entry per
   `(cell, subresource)`.

## Definition of done

`gcc -std=c99 -O2 -Wall -Wextra proxy.c proxy_test.c com.c proxy_gen.c` produces
zero warnings, and the test prints `fails=0`. Compiling `proxy.c` alone with
`clang --target=aarch64-linux-android21 -c` must also succeed.
