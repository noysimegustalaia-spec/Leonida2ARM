# PASTE-16 — `watchdog.c`: survive hangs, and stop the trace storm

Measured on the current build: after one seed was added, the guest did **not**
halt — it spun for **747 s of CPU** and wrote a **2,217,952,686-byte** log
(2.2 GB in 23 minutes). The boot loop died reading it. A halt is diagnosable; a
hang is not. This module turns a hang into a reported state, and caps the trace.

Two independent parts, one translation unit each is fine, one test binary.

---

## Part A — watchdog (budget + spin detection)

### State

```c
typedef struct {
    uint32_t *ring;        /* caller-owned, ring_size entries (RIP values) */
    uint32_t  ring_size;   /* power of two, >= 64                     */
    uint32_t  ring_mask;   /* ring_size - 1                           */
    uint32_t  ring_pos;
    uint32_t  ticks;
    uint32_t  budget;      /* 0 = unlimited                           */
    uint32_t  window;      /* entries considered, <= ring_size        */
    uint32_t  check_every; /* power of two, >= 1                      */
    uint32_t  repeat_min;  /* spin if hottest count >= this           */
    uint32_t  distinct_max;/* spin if distinct RIPs <= this           */
    uint32_t  stop;        /* 1 = caller must halt                    */
    uint32_t  reason;      /* 0 none, 1 budget, 2 spin                */
    uint32_t  hot_rip;
    uint32_t  hot_count;
    uint32_t  distinct;
} xr_watchdog;
```

### API

```c
void xr_watchdog_init(xr_watchdog *w, uint32_t *ring, uint32_t ring_size,
                      uint32_t budget, uint32_t window,
                      uint32_t check_every, uint32_t repeat_min,
                      uint32_t distinct_max);
void xr_watchdog_tick(xr_watchdog *w, uint32_t rip);
uint32_t xr_watchdog_write(const xr_watchdog *w, void *buf, uint32_t buflen);
```

* `ring_size` rounded **down** to a power of two, minimum 64. `window` clamped
  to `ring_size`. `check_every` rounded **down** to a power of two, minimum 1.
* `tick`:
  1. `ring[ring_pos & ring_mask] = rip; ring_pos++; ticks++;`
  2. if `budget && ticks > budget` → `stop=1`, `reason=1`, return.
  3. if `stop` → return (no further work).
  4. if `(ticks & (check_every - 1)) != 0` → return.
  5. if `ticks < ring_size` → return (window not full yet).
  6. scan the last `window` entries: count distinct RIPs and the hottest RIP.
     Ties are broken by **lowest RIP value**.
  7. if `distinct <= distinct_max && hot_count >= repeat_min` →
     `stop=1`, `reason=2`, store `hot_rip`, `hot_count`, `distinct`.
* Cost is O(window) once every `check_every` ticks; nothing else allocates.
* `xr_watchdog_write` emits 24 bytes, little-endian, and returns 24, or 0 when
  `buflen < 24` (writing nothing):

```
u32 magic = 0x31445758   ("XWD1")
u32 ticks
u32 reason
u32 hot_rip
u32 hot_count
u32 distinct
```

When `reason == 1` (budget) the three hot fields are 0: no scan was performed.

### Exact vector

`ring_size=256, window=256, check_every=1, repeat_min=100, distinct_max=2,
budget=0`. Tick `0x1000, 0x1010` 128 times each (256 ticks). Then
`reason=2`, `ticks=256`, `hot_rip=0x1000`, `hot_count=128`, `distinct=2`, and
`xr_watchdog_write` produces exactly:

```
585744310001000002000000001000008000000002000000
```

with `fnv=12d7978d500be68c` (FNV-1a 64, basis `0xcbf29ce484222325`, prime
`0x100000001b3`, lowercase `%016llx`).

### Tests (Part A)

1. The exact vector above.
2. 3-RIP cycle, `repeat_min=100`, `distinct_max=2` → **no** spin (distinct 3);
   then set `distinct_max=3` → spin with `distinct=3`.
3. Unique RIPs, `budget=1000`, `distinct_max=2` → stop at `ticks=1001`,
   `reason=1`, hot fields 0.
4. `budget=0`, `distinct_max=2`, 1,000,000 unique ticks → never stops.
5. Ring wraparound: 1,000 ticks of a 3-cycle with `repeat_min=300`,
   `distinct_max=3` still detects, `hot_count` between 300 and 400,
   `distinct=3`.
6. `check_every=16` detects on a tick multiple of 16, never between.
7. Tie-break: two RIPs with identical counts → `hot_rip` is the lower one.
8. `ring_size=100` behaves as 64; `ring_size=32` is rejected (`ring_size=0`,
   `tick` does nothing).
9. `write` with `buflen=23` returns 0 and leaves the buffer untouched.

---

## Part B — trace limiter (stop the 2.2 GB log)

### State

```c
typedef struct { uint32_t key, used, window_start, suppressed; } xr_trace_slot;
typedef struct {
    xr_trace_slot slots[64];
    uint32_t window;        /* ticks per window, >= 1        */
    uint32_t max_msgs;      /* messages allowed per window   */
    uint32_t total_allowed;
    uint32_t total_suppressed;
} xr_trace_limiter;
```

### API

```c
void xr_trace_init(xr_trace_limiter *l, uint32_t window, uint32_t max_msgs);
int  xr_trace_allow(xr_trace_limiter *l, uint32_t key, uint32_t ticks);
uint32_t xr_trace_report(const xr_trace_limiter *l, void *buf, uint32_t buflen);
```

* Slot = `slots[(key * 2654435761u >> 26) & 63]`. A slot with a different `key`
  is reset (`used=0`, `window_start=ticks`, `suppressed=0`); eviction is
  expected and is why `total_suppressed` is authoritative.
* If `ticks - window_start >= window` → `used=0`, `window_start=ticks`.
* `used < max_msgs` → `used++`, `total_allowed++`, return 1.
* Otherwise `suppressed++`, `total_suppressed++`, return 0.
* `xr_trace_report` emits 16 bytes: `u32 magic=0x31525458 ("XTR1"), u32
  total_allowed, u32 total_suppressed, u32 slots_used`; returns 16, or 0 when
  `buflen < 16`.

### Tests (Part B)

1. Same key, `window=100`, `max_msgs=10`, 1,000 ticks → exactly 10 allowed per
   window; `total_allowed == 100`, `total_suppressed == 900`; the sequence of
   return values is 10 ones then 90 zeros, repeating.
2. 64 distinct keys in one window, chosen so their slot indices are distinct →
   `slots_used == 64`, each gets its own 10.
3. A key with a colliding hash resets the slot: allowed count restarts, and
   `total_suppressed` is still the sum of everything suppressed.
4. `window` boundary: at `ticks - window_start == window` the window resets.
5. `report` with `buflen=15` returns 0 and writes nothing.
6. Determinism: same call sequence → identical report bytes.

---

## Hard rules

* No `malloc`, no `stdio.h`, no floating point. `<stdint.h>`/`<stddef.h>` only.
* `tick` and `allow` are O(1) amortised and never write outside caller buffers.
* Saturating counters (`0xFFFFFFFF` stays there).
* No global state.
* `-ffreestanding -fno-builtin` must build.

## Integration (the caller does this, not you)

`xr_run` calls `xr_watchdog_tick(&g_wd, rip)` on every translated-function entry
and `xr_trace_allow(&g_tr, key, g_wd.ticks)` before emitting a host trace. When
`g_wd.stop` is set, the harness prints the watchdog record, the harvest record
and exits. Nothing in this module depends on that.

## Definition of done

* `gcc -std=c99 -O2 -Wall -Wextra -ffreestanding -fno-builtin` → zero warnings.
* `clang --target=aarch64-linux-android21 -c` → zero warnings.
* Test prints `fails=0`, the exact `fnv=` line for Part A, and the `slots_used`
  line for Part B.
* `nm -g` exports only the documented `xr_watchdog_*` and `xr_trace_*` symbols.
