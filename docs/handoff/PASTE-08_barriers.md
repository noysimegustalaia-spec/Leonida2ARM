# PASTE-08 — `barriers.c`: D3D12 resource states to Vulkan barriers

One C99 translation unit, no dependencies. The full contract is
`04_CONTRACTS.md §3`; the numeric constants you need are in that section and in
`data/state_tables_ref.txt`.

## What to produce

1. **`barriers.c`** — `barriers_translate`, `barriers_merge`,
   `barriers_is_buffer_state`, plus a `barriers_name(uint32_t state)` that
   returns a static string for logging (used by tests only).
2. **`barriers_test.c`** — ≥40 vectors. Required coverage:
   * each single state as a destination from `COMMON`, and back to `COMMON`;
   * `PIXEL_SHADER_RESOURCE|NON_PIXEL_SHADER_RESOURCE` as one barrier;
   * `DEPTH_WRITE → DEPTH_READ` and the reverse;
   * `COPY_DEST → COPY_SOURCE`, `RENDER_TARGET → PIXEL_SHADER_RESOURCE`;
   * `before == after` → zero barriers;
   * a split begin/end pair, and a begin with no end (must be reported);
   * `ALIASING` and `UAV` barrier types;
   * a buffer-only state (`VERTEX_AND_CONSTANT_BUFFER`, `INDEX_BUFFER`,
     `INDIRECT_ARGUMENT`) proving no image layout is emitted;
   * `barriers_merge` collapsing `RT → SRV → RT → SRV` into two barriers.
3. **`NOTES.md`** — ≤30 lines: `UNVERIFIED` decisions and anything the contract
   does not pin down.

## Hard rules

* Never return a layout for a buffer.
* `COMMON` as a source discards contents (`UNDEFINED`); as a destination it is
  `GENERAL`. Do not treat the two directions symmetrically.
* A state with an unknown bit set (any bit outside the mask given in the
  contract) must return 0 from `barriers_translate`, not a guess.
* Deterministic: the same input always yields the same struct, byte for byte.

## Definition of done

`gcc -std=c99 -O2 -Wall -Wextra barriers.c barriers_test.c` with zero warnings,
test prints `fails=0`, and `clang --target=aarch64-linux-android21 -c barriers.c`
succeeds.
