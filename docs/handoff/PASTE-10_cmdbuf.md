# PASTE-10 — `cmdbuf.c`: deterministic command stream

One C99 translation unit and its harness. Contract: `04_CONTRACTS.md §5`.

Why this exists: the graphics path must be provable without a GPU driver. This
module turns recorded D3D12 intents into a fixed 32-byte-record byte stream that
can be compared exactly. The Vulkan backend is then a mechanical translation of a
stream that is already known-good.

## What to produce

1. **`cmdbuf.c`** — `cmdbuf_init`, `cmdbuf_push`, `cmdbuf_reset`,
   `cmdbuf_size_bytes`, `cmdbuf_write`, and constructors for each op
   (`cmdbuf_draw`, `cmdbuf_draw_indexed`, `cmdbuf_dispatch`,
   `cmdbuf_viewport`, `cmdbuf_scissor`, `cmdbuf_set_rt`, `cmdbuf_set_vb`,
   `cmdbuf_set_ib`, `cmdbuf_bind`, `cmdbuf_barrier`, `cmdbuf_push_const`,
   `cmdbuf_clear_rtv`, `cmdbuf_clear_dsv`, `cmdbuf_end`). Each constructor
   fills the fields exactly as the table in the contract says.
2. **`cmdbuf_test.c`** — builds a 12-command frame, prints
   `sha=…` (FNV-1a 64 over the encoded bytes, lowercase hex, `%016llx`) and
   `fails=…`. It also checks:
   * `cmdbuf_size_bytes == n*32`;
   * pushing exactly `cap` records succeeds and `cap+1` sets `overflow`;
   * `cmdbuf_write` on a little-endian host equals `memcpy` of the array;
   * `cmdbuf_reset` returns to 0 records and clears `overflow`;
   * packing of two `f32` into one `u64`, and of two `i32` into one `u64`, in
     both field orderings used by the table.
3. **`NOTES.md`** — ≤20 lines, including the `sha=` line so it can be compared
   against a second independent implementation.

## Hard rules

* The record is exactly 32 bytes: `{u32,u32,u64,u64,u32,u32}`. Add a
  `_Static_assert` (or a runtime check) for `sizeof(px_cmd) == 32`.
* Little-endian output regardless of host, written byte by byte.
* No floating-point arithmetic: `viewport`/`scissor` take bit patterns, and the
  constructor accepts floats and `memcpy`s them into `uint32_t` — never casts.
* NaN payloads must survive: a viewport built from a NaN bit pattern must encode
  the identical bits.

## Definition of done

Zero warnings at `-Wall -Wextra`, `fails=0`, aarch64 compile succeeds, and the
`sha=` line is reproducible across two runs.
