# PASTE-14 — `inc_cache.py`: content-addressed incremental emit

Every regeneration re-emits every function, so the boot loop costs 6 s even when
one function changed. This module decides what must be re-emitted and stores
fragments atomically, keyed by content.

It is pure bookkeeping: it does not translate, compile, or know what a function
is. The caller supplies bytes or their hash.

## What to produce

1. **`inc_cache.py`** — module plus CLI, Python 3.8+, standard library only.
2. **`inc_cache_test.py`** — self-contained, prints `fails=…`.
3. **`NOTES.md`** — ≤20 lines.

## Key

```
key = sha256( b"xrc1\0" + version.encode("utf-8") + b"\0" +
              b"\x1f".join(f.encode("utf-8") for f in sorted(flags)) + b"\0" +
              bytes_sha256 )
```

* `version`: caller string (emitter version), UTF-8.
* `flags`: list of strings, sorted by the cache before joining, so order does not
  matter. Empty list is allowed.
* `bytes_sha256`: 32 raw bytes, or the 64-char lowercase hex decoded.
* Lowercase hex output.

Any change in version, flags or function bytes changes the key.

## Item and manifest

`items.json`:

```json
[{"rva": "0x1000", "flags": ["tls"], "bytes": "554889e5..."},
 {"rva": "0x1010", "flags": [],      "bytes_sha256": "ab…"}]
```

Exactly one of `bytes` (hex) or `bytes_sha256` per item. `rva` is a `"0x…"`
string or an integer; normalize to lowercase `0x%x` internally.

Manifest (on disk, deterministic):

```json
{"version": 1,
 "entries": {
   "0x1000": {"key": "<64 hex>", "file": "frag/0x1000.c",
              "frag_sha256": "<64 hex>", "flags": ["tls"]}
 }}
```

Serialized with `sort_keys=True`, `separators=(",", ":")`, and a trailing `\n`.
Byte-identical across runs.

## API

```python
def key_for(version: str, flags: list[str], bytes_sha256: bytes) -> str
def load_manifest(path: str) -> dict          # missing file -> empty manifest
def plan(manifest: dict, items: list[dict], frag_dir: str,
         version: str) -> dict                # {"emit": [...], "reuse": [...]}
def commit(manifest: dict, plan_result: dict, frag_dir: str,
           writer) -> dict                    # returns the new manifest
```

* `plan` returns **rva lists** (`["0x1000", …]`, ascending numeric order), split
  into `emit` and `reuse`. An entry is reused only if all four hold:
  1. the rva is in the manifest,
  2. the stored `key` equals the computed key,
  3. the fragment file exists,
  4. its sha256 equals the stored `frag_sha256`.
  Any failure means `emit`.
* `commit`:
  * calls `writer(rva, path)` for each rva in `emit`; the writer is responsible
    for producing the file,
  * hashes each emitted fragment and stores `frag_sha256`,
  * writes fragments atomically (`tmp` + `os.replace`),
  * **prunes** manifest entries whose rva is absent from `items`,
  * writes the manifest atomically and returns it.
* If `writer` raises, the manifest on disk must be unchanged and the exception
  must propagate. No partial manifest.

## CLI

```
python inc_cache.py plan   --manifest M --items I --frags D --version V --out plan.json
python inc_cache.py commit --manifest M --items I --frags D --version V --out M2
```

`plan.json`: `{"emit": ["0x…"], "reuse": ["0x…"], "counts": {"emit": N, "reuse": M}}`.
`commit` without a `--writer` uses a built-in writer that copies the item's
`bytes` into `frag/<rva>.c`; items carrying only `bytes_sha256` are rejected in
that mode with a clear error.

Exit 0 on success, 1 on usage or writer errors.

## `inc_cache_test.py`

1. 5 items, empty manifest → `emit` 5, `reuse` 0.
2. `commit`, then `plan` again → `emit` 0, `reuse` 5.
3. Change one item's `bytes` → `emit` exactly that rva.
4. Corrupt one fragment on disk (append a byte) → `emit` exactly that rva.
5. Bump `version` → `emit` 5.
6. Change `flags` order only (`["a","b"]` vs `["b","a"]`) → `emit` 0.
7. Remove one item → its entry is pruned from the manifest after `commit`.
8. Manifest bytes identical when written twice from the same state.
9. Writer raises on the 2nd item → exception propagates, on-disk manifest is
   byte-identical to before the call, no `.tmp` files left behind.
10. `bytes_sha256` and `bytes` for the same content produce the same key.

Print `fails=…` last; exit `fails != 0`.

## Hard rules

* Standard library only (`hashlib`, `json`, `os`, `tempfile`, `argparse`).
* Never leave a `.tmp` file behind, including on exception.
* Never follow a path outside `frag_dir`: `file` is always `frag/<rva>.c`, and a
  manifest entry with a different `file` value is treated as invalid (re-emit).
* All hashes lowercase hex.
* No timestamps, no host paths, no absolute paths inside the manifest.

## Definition of done

* `python inc_cache_test.py` prints `fails=0` on Windows and on Linux.
* The manifest of an unchanged project is byte-identical after 10 consecutive
  `plan`+`commit` cycles.
* `NOTES.md` states the measured time of `plan` for 10,000 items.
