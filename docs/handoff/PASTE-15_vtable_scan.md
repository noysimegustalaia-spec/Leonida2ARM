# PASTE-15 — `ptrscan.py`: recover pointer arrays (vtables) from the image

The boot closure only follows direct calls. Measured: **4,200** `call [reg+disp]`
sites and **1,334** `call reg`; 86.7 % of the disp sites have a resolvable
vtable. Every vtable is N function seeds. Recovering them statically adds
thousands of seeds with **zero execution**.

You do not need the game. The test plants tables in a synthetic image.

## What to produce

1. **`ptrscan.py`** — scanner plus CLI, Python 3.8+, standard library only.
2. **`ptrscan_test.py`** — self-contained, prints `fails=…`.
3. **`NOTES.md`** — ≤20 lines.

## Input

The image is a flat file whose **file offset equals the RVA** (it is the mapped
image, not a PE). Ranges are half-open `start:end` in RVA space.

```
python ptrscan.py --image image.bin \
  --text 0x1000:0x5F40966 \
  --data 0x5F41000:0x67E1C0C,0x67E2000:0xABCE398 \
  [--image-base 0x140000000] [--min-run 4] [--width 8|4|both] \
  [--pdata-starts starts.json] [--out tables.json] [--seeds-out seeds.json]
```

`--width` defaults to `both`. `--pdata-starts`: optional JSON array of `"0x…"`
or integers, used only for statistics and for filtering `--seeds-out`.

## Definition of a run

* Scan each `--data` range, word by word, at **absolute 8-byte alignment**
  (`rva % 8 == 0`) for width 8, `rva % 4 == 0` for width 4.
* A word is a **valid pointer** when its value falls in `[text_start, text_end)`
  (form `rva`) or in `[image_base + text_start, image_base + text_end)`
  (form `va`). Values are little-endian.
* A **run** is a maximal sequence of consecutive aligned valid words of the same
  width and the same form. Runs shorter than `--min-run` are discarded.
* `targets` are normalized to RVA (`value - image_base` for form `va`).
* `term` is the raw value of the first word after the run that is not a valid
  pointer of that width and form, formatted lowercase `0x%x` with **no zero
  padding** (`"0x0"`, not `"0x0000000000000000"`), or the string `"eof"` when
  the range ends.
* Overlap: when two runs overlap, keep the longer; on a tie keep the lower `at`.
  A run fully contained in another is always dropped.

## Output

`tables.json`, deterministic, `sort_keys=True`, `separators=(",",":")`:

```json
{"tables":[
  {"at":"0x5f42000","width":8,"count":6,"form":"va",
   "targets":["0x1a2b0","0x1a300"],"term":"0x0"}],
 "stats":{"bytes_scanned":0,"runs":0,"tables":0,"targets":0,
          "distinct_targets":0,"pdata_hits":0,"pdata_misses":0,
          "below_min_run":0,"overlaps_dropped":0}}
```

`--seeds-out` writes a plain JSON array of distinct target RVAs, ascending,
`"0x…"` lowercase. With `--pdata-starts`, only targets present in that set are
written and the rest are counted in `pdata_misses`.

## Hard rules

* Never read outside the file. Clamp ranges to the file size and report the
  clamped ranges in `stats` as `clamped: [["0x…","0x…"], …]`.
* Never execute anything, never parse symbols, never guess from names.
* No heuristics that depend on section names; only the ranges given.
* Deterministic: same input → byte-identical output, independent of iteration
  order or platform.
* Memory: stream the file with `mmap`; do not read it whole into a list of ints.

## `ptrscan_test.py`

Build a 64 KiB synthetic image (RVA == offset), `.text` = `0x1000:0x4000`,
`.data` = `0x4000:0x10000`, `image_base` = `0x140000000`. Fill `.data` with
pseudo-random u64 from a fixed xorshift64 seed, then plant, at known addresses:

1. 8-byte table A at `0x5000`, 6 entries, **RVA form** (`0x1000 + 0x10*i`).
2. 8-byte table B at `0x6000`, 4 entries, **VA form**
   (`0x140000000 + 0x2000 + 0x8*i`).
3. 8-byte table C at `0x7000`, 10 entries: the first 5 in **RVA form**, the last
   5 in **VA form** → must be reported as **two runs of 5**, because the form
   changes at a run boundary (alternating forms would give runs of 1 and would
   be correctly discarded by `min_run`).
4. 4-byte table D at `0x8000`, 5 entries, RVA form.
5. 8-byte table E at `0x9000`, 3 entries → **must not** appear (`min_run` 4).
6. A run at `0xA000` of 5 entries where the 6th word is `0` → `term` must be
   `"0x0"` and `count` 5.
7. A run that would cross the end of `.data` → reported only for the part that
   fits, `term` = `"eof"`.

Assertions:

* exactly the expected `at`/`width`/`count`/`form` tuples, no extras;
* `targets` exactly match the planted values, normalized to RVA;
* `term` correct for cases 6 and 7;
* `stats.pdata_hits + stats.pdata_misses == stats.distinct_targets` when
  `--pdata-starts` is supplied (use table A's targets as the set);
* `--seeds-out` contains only `.pdata` targets, ascending, no duplicates;
* running twice produces byte-identical `tables.json`;
* the 4-byte pass does not report the 8-byte tables and vice versa
  (`--width 4` vs `--width 8`).

Print `fails=…` last; exit `fails != 0`.

## Definition of done

* `python ptrscan_test.py` prints `fails=0` on Windows and on Linux.
* On the real image the run finishes in **under 60 s** and prints the stats line;
  report the measured time in `NOTES.md`.
* No third-party imports.
