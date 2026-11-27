# PASTE-13 — `par_emit.py`: parallel, deterministic emitter driver

The translator (`recomp.py`, 3,421 lines) is single-process: zero occurrences of
`multiprocessing` or `concurrent.futures`. Emitting the boot closure is minutes
on one core, and the pipeline re-emits everything on every change. This driver
splits the work, runs N workers, and merges the result **byte-identically** to
what a serial run would produce.

You do not need the real translator. The worker is a command; the test supplies
a fake one.

## What to produce

1. **`par_emit.py`** — driver, Python 3.8+, standard library only.
2. **`fake_worker.py`** — test fixture implementing the worker contract below.
3. **`par_emit_test.py`** — self-contained test, prints `fails=…`.
4. **`NOTES.md`** — ≤20 lines.

## Worker contract (fixed)

The driver invokes, as a subprocess with an argument list (never a shell):

```
<worker> --part-idx N --in chunk.json --out part_N.c --manifest part_N.json
```

* `chunk.json`:
  ```json
  {"index": 3, "rvas": ["0x1000", "0x1010", "0x1040"]}
  ```
  `rvas` ascending, unique, non-empty.
* `part_N.c`: **bodies only**. No `#include`, no `xr_dispatch_table`, no
  timestamps, no comments that mention the part index, no absolute paths. One
  function per rva, ascending, each starting with exactly:
  `void f_<lowercase hex without 0x>(cpu_t *c) {`
* `part_N.json`:
  ```json
  {"index": 3, "count": 3, "bytes": 1234,
   "rvas": ["0x1000","0x1010","0x1040"], "sha256": "<sha256 of part_N.c>"}
  ```
* Exit 0 means every rva in the chunk was emitted. Non-zero means the chunk
  failed; the driver decides what to do.

## Driver

```
python par_emit.py --list rvas.json --worker "<cmd>" --outdir OUT \
       [--jobs 8] [--chunk 256] [--prologue prologue.c] \
       [--retries 1] [--timeout 600] [--keep]
```

* `--list`: JSON array of `"0x…"` strings or integers. The driver sorts and
  de-duplicates, and reports how many duplicates it dropped.
* Splits the sorted list into contiguous chunks of `--chunk` (last chunk may be
  short). Chunk boundaries must not depend on `--jobs`.
* Runs up to `--jobs` workers concurrently. Threads waiting on subprocesses are
  fine; the GIL is irrelevant.
* On a failed chunk: retry `--retries` times, then **bisect** the chunk and run
  the halves, recursively down to a single rva. A single-rva chunk that still
  fails is recorded in `failed.json` and the run continues.
* Verifies every manifest: `index` matches, `rvas` equals the chunk exactly,
  `count` matches, `sha256` matches the file on disk. A mismatch is a failure of
  that chunk (same retry/bisect path).
* Merges into `OUT/recomp_par.c`:
  1. `--prologue` verbatim if given (otherwise nothing),
  2. every part in ascending index order, concatenated with no separators,
  3. the dispatch table:
     ```c
     static const uint64_t xr_dispatch_table[] = {
     0x1000, 0x1010, /* … */
     };
     const uint32_t xr_dispatch_count = 3;
     ```
     Sorted ascending, unique, one value per line, `0x%x` lowercase.
* `OUT/plan.json`: `{"rvas": N, "chunks": M, "jobs": J, "duplicates_dropped": D}`
  — always written, `N` counted **after** de-duplication.
* `OUT/failed.json`: `{"failed": ["0x…"], "count": N}` — always written, empty
  list when nothing failed.
* Exit 0 if nothing failed, 3 if `failed.json` is non-empty, 1 on usage errors.
* Determinism: the merged file must not depend on `--jobs`, `--chunk` (for the
  same rva set), worker scheduling, temp directory names, or the host OS.
* Temp files go under `OUT/.parts/`; remove them unless `--keep`.

## `fake_worker.py`

Emits, for each rva:

```c
void f_<hex>(cpu_t *c) { c->r[0] = 0x<low 32 bits>u; }
```

Environment switches used by the test:

* `FAIL_ONCE=<rva>` — the first time that rva appears, exit 1 without writing
  anything; later invocations succeed.
* `FAIL_ALWAYS=<rva>` — exit 1 whenever the chunk contains that rva.

No other behaviour.

## `par_emit_test.py`

Must run with no arguments and no network, from an empty temp directory:

1. **300 rvas**, `--jobs 1` vs `--jobs 8` → identical `recomp_par.c` sha256.
2. **`--chunk 7` vs `--chunk 64`**, same rva set → identical sha256.
3. **`FAIL_ONCE` on one rva** → retry path succeeds, output identical to case 1.
4. **`FAIL_ALWAYS` on one rva** → `failed.json` contains exactly that rva, the
   other 299 are present, exit code 3.
5. **Table correctness**: values sorted, no duplicates, `xr_dispatch_count`
   equals the number of functions in the file.
6. **No leakage**: the merged file contains no `.parts`, no temp path, no part
   index, no timestamp (regex check for `\d{4}-\d\d-\d\d`).
7. **Idempotence**: run twice into different directories → identical bytes.
8. **Duplicate input**: `["0x10","0x10","0x20"]` → two functions, and
   `plan.json` reports `duplicates_dropped: 1`.

Print `fails=…` last; exit `fails != 0`.

## Hard rules

* Standard library only (`os`, `sys`, `json`, `hashlib`, `subprocess`,
  `tempfile`, `concurrent.futures`, `argparse`).
* Always pass an argument **list** to `subprocess`; never `shell=True`.
* Never read the worker's stdout/stderr into the merged file. On failure, keep
  the last 40 lines of stderr in `OUT/worker_<idx>.log` for diagnosis.
* Windows and Linux must both work (`os.replace`, no `fork` assumptions).
* Do not invent flags beyond the ones listed; the caller depends on this CLI.

## Definition of done

* `python par_emit_test.py` prints `fails=0` on Windows and on Linux.
* The same test passes with `--jobs 1` forced internally (no hidden serial path).
* `NOTES.md` states the measured wall-clock for 300 fake functions at
  `--jobs 1` and `--jobs 8`, so the speedup is a number, not a claim.
