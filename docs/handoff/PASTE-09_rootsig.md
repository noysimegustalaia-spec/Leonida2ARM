# PASTE-09 — `rootsig.c`: serialized root signature parser

One C99 translation unit. Contract: `04_CONTRACTS.md §4`.

## What to produce

1. **`rootsig.c`** — `rootsig_parse` and `rootsig_bind_set`, exactly the
   signatures given. Parsing only: no Vulkan, no allocation, and `out` is
   caller-owned.
2. **`rootsig_test.c`** — builders for synthetic blobs plus the checks:
   * a minimal 1.0 blob: 1 parameter, 0 samplers, 0 flags;
   * a 1.1 blob with a descriptor table of 3 ranges, one of them unbounded
     (`0xFFFFFFFF`), and 2 static samplers;
   * `rootsig_bind_set` for a constant parameter, a CBV parameter and a table;
   * six corrupted inputs, each rejected with `out` left zeroed: truncated at
     every field boundary (loop over lengths 0..len), version 3, 65 parameters,
     17 samplers, range type 4, and a descriptor count that overflows the
     remaining bytes;
   * a canary test: the parser is given a buffer whose last byte is followed by
     `0xA5` bytes and must never read them (use a `mmap`-like guard only if your
     platform allows; otherwise copy the blob into the middle of a large
     pattern-filled buffer and verify the pattern is intact afterwards).
3. **`NOTES.md`** — ≤30 lines. State explicitly whether a trailing version word
   is expected, and how many trailing bytes a well-formed blob of each version
   leaves.

## Hard rules

* Every count is validated before it is used to size a loop.
* No read outside `[blob, blob+len)`.
* Reject, do not clamp: a blob that does not fit `RS_MAX_PARAMS` /
  `RS_MAX_RANGES` / `RS_MAX_SAMPLERS` is invalid, not truncated.
* `rootsig_parse` must be safe to call on unaligned `blob`.

## Definition of done

Zero warnings at `-Wall -Wextra`, `fails=0`, and the aarch64 compile succeeds.
