# PASTE-12 — `harvest.c`: collect every missing target in one run

The boot loop currently advances **one function per 6 s** because the runtime
halts at the first untranslated target. Measured: `regen+build 6s`, one new seed
per iteration. This module turns a single run into hundreds of seeds by
recording every miss and letting the guest continue.

It is a pure data structure. It never calls the guest, never allocates, never
aborts, and does not decide policy: the caller decides whether to halt.

## What to produce

1. **`harvest.h`** / **`harvest.c`** — C99, no libc allocation, no stdio.
2. **`harvest_test.c`** — standalone harness, `int main(void)`, prints
   `fnv=…` and `fails=…`.
3. **`NOTES.md`** — ≤20 lines: decisions, ambiguities, what you did not do.

## Data model

```c
typedef struct {
    uint32_t rva;      /* missing target                          */
    uint32_t caller;   /* call-site rva, 0 when unknown           */
    uint32_t hits;     /* saturating at 0xFFFFFFFF                */
    uint8_t  kind;     /* 0 direct, 1 indirect, 2 jump-table, 3 import */
    uint8_t  pad[3];
} xr_hole;             /* 16 bytes, no padding surprises          */

typedef struct {
    xr_hole *slots;        /* caller-owned, cap entries            */
    uint32_t cap;          /* power of two, >= 16                  */
    uint32_t count;        /* distinct holes stored                */
    uint32_t total;        /* every add() call, duplicates included*/
    uint32_t overflow;     /* 1 once a new hole could not be stored*/
    uint32_t max_total;    /* 0 = unlimited                        */
    uint32_t consecutive;  /* adds since the last xr_harvest_ok()  */
    uint32_t max_consecutive; /* 0 = unlimited                     */
    uint32_t stop;         /* 1 = caller must halt                 */
    uint32_t active;       /* caller-owned flag, module ignores it */
} xr_harvest;
```

The **layout of `xr_harvest` and `xr_hole` is fixed** (the caller allocates the
slot array). The serialized format below is fixed too. Internal probing order is
free.

## API

```c
void     xr_harvest_init(xr_harvest *h, xr_hole *slots, uint32_t cap,
                         uint32_t max_total);
int      xr_harvest_add(xr_harvest *h, uint32_t rva, uint32_t caller,
                        unsigned kind);   /* 1 new, 0 dup, -1 rejected */
void     xr_harvest_ok(xr_harvest *h);    /* consecutive = 0           */
int      xr_harvest_should_stop(const xr_harvest *h);
uint32_t xr_harvest_write(const xr_harvest *h, void *buf, uint32_t buflen);
```

* `cap` is rounded **down** to a power of two; `cap < 16` is rejected
  (`xr_harvest_init` sets `cap = 0`). When `cap == 0`, every `add` returns -1
  and changes nothing: no counter moves, no overflow flag.
* `max_consecutive` is not an `init` argument: the caller sets
  `h->max_consecutive` after `init` (0 = unlimited). `active` is caller-owned
  and the module never reads or writes it.
* Open addressing, linear probe, `idx = (rva * 2654435761u) & (cap - 1)`.
  `rva == 0` marks an empty slot (RVA 0 is never a function).
* `xr_harvest_add`:
  * existing rva → `hits++` (saturating), `total++`, `consecutive++`, return 0.
    **`caller` and `kind` are never overwritten: the first observation wins.**
  * new rva and room → store, `count++`, `total++`, `consecutive++`, return 1;
  * new rva and no room → `overflow = 1`, `total++`, `consecutive++`, return -1.
* After every `add`, if `max_consecutive` and `consecutive > max_consecutive`,
  set `stop = 1`.
* `xr_harvest_should_stop` returns `stop || (max_total && total >= max_total)`.
* `xr_harvest_write` serializes **sorted ascending by rva** and returns the byte
  count, or 0 when `buflen` is too small (and writes nothing).

## Serialized format (little-endian, byte by byte)

```
header, 16 bytes
  u32 magic   = 0x31485258        ("XRH1" in memory order)
  u32 count
  u32 total
  u32 flags   bit0 overflow, bit1 stop, all other bits 0

count records, 16 bytes each, ascending rva
  u32 rva
  u32 caller
  u32 hits
  u8  kind, u8 0, u8 0, u8 0
```

Size = `16 + 16 * count`. Never write host-endian structs: assemble bytes.

## Harness

`harvest_test.c` must cover, with `fails` incremented per failed check:

1. **Exact vector.** cap 64, max_total 0. Add
   `(0x1000,0x2000,kind 0)`, `(0x3000,0x2000,kind 1)`,
   `(0x1000,0x4000,kind 0)`.
   `count=2`, `total=3`, `hits` 0x1000→2 and 0x3000→1.
   `xr_harvest_write` must produce exactly these 48 bytes:
   ```
   58524831020000000300000000000000
   00100000002000000200000000000000
   00300000002000000100000001000000
   ```
   and `fnv=6799c1c570e72b4f` (FNV-1a 64, offset basis 0xcbf29ce484222325,
   prime 0x100000001b3, lowercase `%016llx`).
2. **Duplicate order independence.** Adding A,B,A,B gives the same bytes as
   A,A,B,B.
3. **Overflow.** cap 16, add 17 distinct rvas → 16 stored, `overflow=1`, the
   17th returns -1, `count=16`, `total=17`.
4. **max_total.** `max_total=5`, add 5 → `should_stop()==1` on the 5th.
5. **max_consecutive.** `max_consecutive=3`, three adds → `stop=1`;
   `xr_harvest_ok` clears `consecutive` but not `stop`.
6. **Short buffer.** `xr_harvest_write(h, buf, size-1) == 0` and `buf` unchanged.
7. **cap not a power of two.** `cap=100` behaves as 64.
8. **cap too small.** `cap=8` → `cap==0`, every add returns -1.

Print `fails=…` last, exit code `fails != 0`.

## Hard rules

* No `malloc`, no `memcpy`, no `stdio.h` in `harvest.c`. Include only
  `<stdint.h>` and `<stddef.h>`.
* Never write outside `buf`; validate `buflen` before the first byte.
* `hits`, `total` and `consecutive` saturate at `0xFFFFFFFF`; they never wrap.
* No global state: everything lives in `xr_harvest`.
* Must compile with `-ffreestanding -fno-builtin`.

## Integration (the caller does this, not you)

`xr_indirect` will call `xr_harvest_add(h, target, caller_rva, kind)` before
`xr_missing`. If `h->active` is set it zeroes `c->r[0]` and `c->v[0..3]` and
returns instead of halting. Nothing in this module depends on that.

## Definition of done

* `gcc -std=c99 -O2 -Wall -Wextra -ffreestanding -fno-builtin` → zero warnings.
* `clang --target=aarch64-linux-android21 -c` → zero warnings.
* `harvest_test` prints `fails=0` and the exact `fnv=` line above.
* `nm -g harvest.o` exports only the five `xr_harvest_*` symbols.
