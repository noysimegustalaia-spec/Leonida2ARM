/* runtime.h - x86-64 semantic runtime for statically recompiled code.
 *
 * The generated code operates on a cpu_t. Memory addresses are image-relative
 * (RVA) so the same code runs on host, wasm and ARM64.
 *
 * No libc dependency: byte loops only.
 */
#ifndef X86_RUNTIME_H
#define X86_RUNTIME_H

#include <stdint.h>

#if defined(__ARM_NEON) && defined(__aarch64__)
#include <arm_neon.h>
#define XR_HAVE_NEON 1
#else
#define XR_HAVE_NEON 0
#endif

typedef struct { uint8_t b[32]; } vec256;

/* Hole harvesting and the spin watchdog are separate translation units so the
 * tables live in the harness, not in every generated function. */
#include "harvest.h"
#include "watchdog.h"

/* Missing direct/indirect targets recorded per run. 4096 * 16 B = 64 KiB. */
#define XR_HARVEST_SLOTS 4096
/* Function-granularity RIP ring for the spin watchdog: 1024 * 4 B = 4 KiB. */
#define XR_WD_RING 1024

#define XR_SHADOW_MAX 4096

/* Ring of the last indirect dispatches. When the guest halts on a bad
 * indirect target the tail shows which call produced it and with what rax. */
#define XR_IRING_MAX 128

typedef struct cpu_s {
    uint64_t r[16];      /* rax rcx rdx rbx rsp rbp rsi rdi r8..r15 */
    vec256   v[16];      /* ymm0..ymm15 (xmm = low 128 bits) */
    uint64_t rip;        /* RVA of the current instruction */
    uint8_t  cf, pf, af, zf, sf, of;
    uint8_t  fault, halt;
    uint8_t *mem;
    uint64_t mem_size;
    uint64_t teb;        /* RVA of the synthetic TEB (gs:/fs: base) */
    /* Diagnostic call chain: return RVAs of active emulated calls. The real
     * stack is wiped by __fastfail's memset, so this is the only way to see
     * who called into a failing path. */
    uint64_t shadow[XR_SHADOW_MAX];
    uint32_t shadow_n;
    /* Diagnostic ring: last indirect call targets and the rax seen at each. */
    uint64_t iring_t[XR_IRING_MAX];
    uint64_t iring_rax[XR_IRING_MAX];
    uint32_t iring_n;
    uint64_t halt_target;   /* target that could not be dispatched */
    /* Work counter: one tick per emulated memory access.  It survives -O1
     * inlining (the store is a side effect), so ops/second is a comparable
     * throughput metric between builds at different optimisation levels. */
    uint64_t ops;
    /* First out-of-range access, so a fault can be attributed to an address
     * instead of only to a call chain. */
    uint64_t fault_addr;
    uint64_t fault_len;
    uint64_t fault_rip;   /* last call site seen before the first bad access */
    uint64_t fault_ret0;  /* native return address inside the faulting helper */
    uint64_t fault_ret1;  /* one frame up: usually the translated function */
    /* Sparse large-reservation window.  imports.c owns the page table and
     * installs these at startup (xr_big_init); a harness that does not link
     * imports.o leaves them NULL and keeps the flat-arena behaviour.  Fields
     * instead of weak symbols: the translated TUs never need a link-time
     * conditional to reach the window. */
    int (*big_rd)(struct cpu_s *c, uint64_t a, int n, uint64_t *out);
    int (*big_wr)(struct cpu_s *c, uint64_t a, uint64_t v, int n);
    /* Harvest: every missing target is recorded so one run yields the next
     * batch of seeds instead of one seed per run. harvest_mode=1 makes the
     * miss return to the caller instead of halting, bounded by the table's
     * max_total/max_consecutive. */
    xr_harvest harvest;
    xr_hole    harvest_slots[XR_HARVEST_SLOTS];
    uint8_t    harvest_mode;
    uint8_t    harvest_stopped;
    /* Function-granularity watchdog: armed by the harness, ticked on every
     * translated call. Catches a spin that the wall-clock thread cannot. */
    xr_watchdog wd;
    uint32_t    wd_ring[XR_WD_RING];
    uint8_t     wd_on;
    uint8_t     wd_stopped;
} cpu_t;

static inline void xr_shadow_push(cpu_t *c, uint64_t ret) {
    if (c->shadow_n < XR_SHADOW_MAX) c->shadow[c->shadow_n++] = ret;
}

static inline void xr_shadow_pop(cpu_t *c) {
    if (c->shadow_n) c->shadow_n--;
}

/* ---- indirect dispatch ------------------------------------------------- */

#define XR_IMAGE_BASE 0x140000000ULL

typedef struct { uint32_t rva; void (*fn)(cpu_t *); } xr_dispatch_entry;

extern const xr_dispatch_entry xr_dispatch_table[];
extern const unsigned xr_dispatch_count;

/* Incrementally translated functions live in a second translation unit so a
 * single 250k-function C file is never needed. That unit is compiled with
 * -Dxr_dispatch_table=xr_dispatch_table_b (and the matching count) and is
 * absent from some harness builds, hence the weak declaration. */
/* On COFF a definition that follows a weak declaration becomes a local
 * "default" symbol, so the real table never reaches the linker. The extra
 * translation unit defines them with XR_STRONG_EXTRA; every other unit keeps
 * the weak reference and binds to that definition. */
#if defined(XR_STRONG_EXTRA)
extern const xr_dispatch_entry xr_dispatch_table_b[];
extern const unsigned xr_dispatch_count_b;
#else
extern const xr_dispatch_entry xr_dispatch_table_b[] __attribute__((weak));
extern const unsigned xr_dispatch_count_b __attribute__((weak));
#endif

static inline int xr_dispatch_try(cpu_t *c, uint64_t t);


/* ---- native call bridge -------------------------------------------------
 *
 * Guest code stores native object pointers and calls their methods through
 * `call qword ptr [obj + 8*n]`. The method address is not translated code: it
 * is a slot in a synthetic range, and the slot table maps it to a C function.
 * This is how COM interfaces (D3D12 device/queue/list, GDK objects) are
 * implemented without an x86 dispatcher.
 *
 * Calling convention matches an import shim: `this` in r[1], then r[2], r[8],
 * r[9]; floating point arguments in v[0..3]; the return value goes to r[0]
 * (or v[0] for a float return).
 *
 * Layout above the image and below the stack.  The image ends at 0x0B06D000
 * and the synthetic TEB sits at mem_size - 0x100000 (0x0D600000 for a 230 MiB
 * arena), so both regions must stay below it:
 *   0x0C100000 .. 0x0C200000   native slot addresses (16-byte stride)
 *   0x0C200000 .. 0x0D500000   synthetic heap (vtables, objects, buffers)
 */
#define XR_NATIVE_BASE   0x0C100000ULL
#define XR_NATIVE_STRIDE 16ULL
#define XR_NATIVE_MAX    65536u
#define XR_SYNTH_BASE    0x0C200000ULL
#define XR_SYNTH_END     0x0D500000ULL

typedef void (*xr_native_fn)(cpu_t *c);

extern xr_native_fn xr_native_slots[XR_NATIVE_MAX];
extern uint64_t     xr_synth_next;

/* Address the guest calls for slot i. 0 is never a valid slot. */
static inline uint64_t xr_native_slot(unsigned i) {
    return i < XR_NATIVE_MAX ? XR_NATIVE_BASE + XR_NATIVE_STRIDE * (uint64_t)i : 0;
}

/* Bind slot i to fn; returns the address to store in a guest vtable. */
static inline uint64_t xr_native_bind(unsigned i, xr_native_fn fn) {
    if (i >= XR_NATIVE_MAX) return 0;
    xr_native_slots[i] = fn;
    return xr_native_slot(i);
}

/* 1 if the address is a bound native slot and was called. */
static inline int xr_native_call(cpu_t *c, uint64_t t) {
    uint64_t d = t - XR_NATIVE_BASE;
    if (t < XR_NATIVE_BASE || d >= XR_NATIVE_STRIDE * (uint64_t)XR_NATIVE_MAX) return 0;
    if (d % XR_NATIVE_STRIDE) return 0;
    xr_native_fn fn = xr_native_slots[(unsigned)(d / XR_NATIVE_STRIDE)];
    if (!fn) return 0;
    fn(c);
    return 1;
}

/* Bump allocator for guest-visible native structs. 16-byte aligned, zeroed.
 * Stores go through a volatile pointer so the compiler cannot turn the loop
 * into a libc memset call: this header must stay dependency-free on wasm. */
static inline uint64_t xr_synth_alloc(cpu_t *c, uint64_t n) {
    uint64_t a = (xr_synth_next + 15) & ~15ULL;
    if (a + n > XR_SYNTH_END || a < XR_SYNTH_BASE) { c->fault = 1; return 0; }
    volatile uint8_t *p = (volatile uint8_t *)(c->mem + a);
    for (uint64_t i = 0; i < n; i++) p[i] = 0;
    xr_synth_next = a + ((n + 15) & ~15ULL);
    return a;
}

/* Write a vtable of slot indices into guest memory; returns its address. */
static inline uint64_t xr_vtable(cpu_t *c, const unsigned *idx, unsigned n) {
    uint64_t a = xr_synth_alloc(c, (uint64_t)n * 8);
    if (!a) return 0;
    for (unsigned i = 0; i < n; i++) {
        uint64_t v = xr_native_slot(idx[i]);
        for (int b = 0; b < 8; b++) c->mem[a + 8ULL * i + (uint64_t)b] = (uint8_t)(v >> (8 * b));
    }
    return a;
}

/* Call the translated function at target (RVA or image-base address).
 * Returns 1 if dispatched, 0 if the target was not translated (halts). */
/* Forward: the thunk resolver below reads pointers from guest memory. */
static inline uint64_t xr_rd(cpu_t *c, uint64_t a, int n);

/* Follow the linker-generated jump stubs the guest calls indirectly.
 * `_initterm` calls __guard_dispatch_icall_fptr, which is `jmp rax`: the
 * real initializer is in RAX, not at the stub address. Same for IAT-style
 * `jmp [rip+disp]` thunks and direct `jmp rel32` veneers. */
static inline int xr_indirect(cpu_t *c, uint64_t target) {
    uint64_t t = target;
    uint32_t ri = c->iring_n & (XR_IRING_MAX - 1);
    c->iring_t[ri] = target;
    c->iring_rax[ri] = c->r[0];
    c->iring_n++;
    if (t >= XR_IMAGE_BASE) t -= XR_IMAGE_BASE;
    /* Try the entry before following thunks: a translated function may itself
       begin with jmp (tail-call thunk), and its body already implements it. */
    if (xr_native_call(c, t)) return 1;
    if (xr_dispatch_try(c, t)) return 1;
    for (int hop = 0; hop < 8 && t + 6 <= c->mem_size; hop++) {
        const uint8_t *p = c->mem + t;
        uint64_t next;
        if (p[0] == 0xff && p[1] == 0xe0) {                 /* jmp rax */
            next = c->r[0];
        } else if (p[0] == 0x48 && p[1] == 0xff && p[2] == 0xe0) { /* rex.w jmp rax */
            next = c->r[0];
        } else if (p[0] == 0xff && p[1] == 0x20) {          /* jmp [rax] */
            next = xr_rd(c, c->r[0], 8);
        } else if (p[0] == 0xff && p[1] == 0x25) {          /* jmp [rip+disp32] */
            int32_t d = (int32_t)((uint32_t)p[2] | ((uint32_t)p[3] << 8) |
                                  ((uint32_t)p[4] << 16) | ((uint32_t)p[5] << 24));
            next = xr_rd(c, t + 6 + (int64_t)d, 8);
        } else if (p[0] == 0xe9) {                          /* jmp rel32 */
            int32_t d = (int32_t)((uint32_t)p[1] | ((uint32_t)p[2] << 8) |
                                  ((uint32_t)p[3] << 16) | ((uint32_t)p[4] << 24));
            next = t + 5 + (int64_t)d;
        } else {
            break;
        }
        if (next >= XR_IMAGE_BASE) next -= XR_IMAGE_BASE;
        if (next == t) break;
        t = next;
        if (xr_native_call(c, t)) return 1;
        if (xr_dispatch_try(c, t)) return 1;
    }
    c->rip = target;
    /* Record the hole before deciding to halt: the seed list for the next
     * translation batch is built from these entries. kind 1 = indirect. */
    if (c->harvest.cap && t <= 0xffffffffULL) {
        uint32_t caller = c->shadow_n ? (uint32_t)c->shadow[c->shadow_n - 1] : 0;
        xr_harvest_add(&c->harvest, (uint32_t)t, caller, 1);
    }
    if (c->harvest_mode) {
        if (xr_harvest_should_stop(&c->harvest)) {
            c->harvest_stopped = 1;
            c->halt_target = t;
            c->halt = 1;
            return 0;
        }
        if (c->wd_on) {
            xr_watchdog_tick(&c->wd, (uint32_t)t);
            if (c->wd.stop) {
                c->wd_stopped = 1;
                c->halt_target = t;
                c->halt = 1;
                return 0;
            }
        }
        /* Pretend the missing function returned 0. Returning 1 without
         * touching RAX made callers continue with the target address as the
         * result and fault (measured: fault at 0x1f676a0 after 3 misses).
         * A zero return keeps NULL checks and `if (!hr)` paths alive, which
         * is what lets one run harvest a batch instead of a single hole. */
        c->r[0] = 0;
        return 1;
    }
    c->halt_target = t;
    c->halt = 1;
    return 0;
}

/* Binary search one sorted dispatch table; returns 1 when it ran the callee. */
static inline int xr_dispatch_in(const xr_dispatch_entry *tab, unsigned n,
                                 cpu_t *c, uint64_t t) {
    unsigned lo = 0, hi = n;
    while (lo < hi) {
        unsigned mid = (lo + hi) >> 1;
        if ((uint64_t)tab[mid].rva < t) lo = mid + 1;
        else hi = mid;
    }
    if (lo < n && (uint64_t)tab[lo].rva == t) {
        /* A real translated call breaks any run of consecutive misses. */
        if (c->harvest.cap) xr_harvest_ok(&c->harvest);
        if (c->wd_on) {
            xr_watchdog_tick(&c->wd, (uint32_t)t);
            if (c->wd.stop) {
                c->wd_stopped = 1;
                c->halt = 1;
                c->rip = t;
                c->halt_target = t;
                return 0;
            }
        }
        tab[lo].fn(c);
        return 1;
    }
    return 0;
}

static inline int xr_dispatch_try(cpu_t *c, uint64_t t) {
    if (t > 0xffffffffULL) return 0;
    if (xr_dispatch_in(xr_dispatch_table, xr_dispatch_count, c, t)) return 1;
    if (xr_dispatch_table_b && xr_dispatch_count_b &&
        xr_dispatch_in(xr_dispatch_table_b, xr_dispatch_count_b, c, t)) return 1;
    return 0;
}

/* ---- memory ------------------------------------------------------------ */

/* Sparse large reservations live outside the flat arena.  imports.c owns the
 * page table and installs c->big_rd/c->big_wr at startup; a harness that does
 * not link imports.o leaves them NULL and any access outside the arena stays a
 * hard fault.  A miss is always a hard fault, so a wild pointer never turns
 * into a silent read of zero. */

static inline uint64_t xr_rd(cpu_t *c, uint64_t a, int n) {
    uint64_t v = 0;
    c->ops++;
    if (a < c->mem_size && (uint64_t)n <= c->mem_size - a) {
        for (int i = 0; i < n; i++) v |= (uint64_t)c->mem[a + (uint64_t)i] << (8 * i);
        return v;
    }
    if (c->big_rd && c->big_rd(c, a, n, &v)) return v;
    if (!c->fault) {
        c->fault_addr = a;
        c->fault_len = (uint64_t)n;
        c->fault_rip = c->rip;
        c->fault_ret0 = (uint64_t)(uintptr_t)__builtin_return_address(0);
#if defined(__x86_64__) || defined(__i386__)
        c->fault_ret1 = (uint64_t)(uintptr_t)__builtin_return_address(1);
#endif
        c->halt = 1;      /* first bad access is fatal: no silent zero reads */
    }
    c->fault = 1;
    return 0;
}

static inline void xr_wr(cpu_t *c, uint64_t a, uint64_t v, int n) {
    c->ops++;
    if (a < c->mem_size && (uint64_t)n <= c->mem_size - a) {
        for (int i = 0; i < n; i++) c->mem[a + (uint64_t)i] = (uint8_t)(v >> (8 * i));
        return;
    }
    if (c->big_wr && c->big_wr(c, a, v, n)) return;
    if (!c->fault) {
        c->fault_addr = a;
        c->fault_len = (uint64_t)n;
        c->fault_rip = c->rip;
        c->fault_ret0 = (uint64_t)(uintptr_t)__builtin_return_address(0);
#if defined(__x86_64__) || defined(__i386__)
        c->fault_ret1 = (uint64_t)(uintptr_t)__builtin_return_address(1);
#endif
        c->halt = 1;      /* first bad access is fatal: no silent drops */
    }
    c->fault = 1;
}

/* ---- registers --------------------------------------------------------- */

static inline uint64_t xr_get(cpu_t *c, int i, int sz) {
    uint64_t v = c->r[i];
    if (sz == 1) return v & 0xffULL;
    if (sz == 2) return v & 0xffffULL;
    if (sz == 4) return v & 0xffffffffULL;
    return v;
}

static inline void xr_set(cpu_t *c, int i, int sz, uint64_t v) {
    if (sz == 1)      c->r[i] = (c->r[i] & ~0xffULL) | (v & 0xffULL);
    else if (sz == 2) c->r[i] = (c->r[i] & ~0xffffULL) | (v & 0xffffULL);
    else if (sz == 4) c->r[i] = v & 0xffffffffULL;   /* 32-bit writes zero-extend */
    else              c->r[i] = v;
}

/* ---- flags ------------------------------------------------------------- */

static inline int xr_parity(uint8_t v) {
    v ^= (uint8_t)(v >> 4);
    v ^= (uint8_t)(v >> 2);
    v ^= (uint8_t)(v >> 1);
    return (~v) & 1;
}

static inline uint64_t xr_mask(int sz) {
    return (sz == 8) ? ~0ULL : ((1ULL << (8 * sz)) - 1ULL);
}

static inline int64_t xr_sext(uint64_t v, int sz) {
    int bits = 8 * sz;
    return (int64_t)(v << (64 - bits)) >> (64 - bits);
}

static inline void xr_fadd(cpu_t *c, uint64_t a, uint64_t b, int sz, uint64_t r) {
    int bits = 8 * sz;
    uint64_t m = xr_mask(sz);
    a &= m; b &= m; r &= m;
    c->cf = (uint8_t)(r < a);
    c->of = (uint8_t)((((a ^ r) & (b ^ r)) >> (bits - 1)) & 1);
    c->af = (uint8_t)(((a ^ b ^ r) & 0x10) != 0);
    c->zf = (uint8_t)(r == 0);
    c->sf = (uint8_t)((r >> (bits - 1)) & 1);
    c->pf = (uint8_t)xr_parity((uint8_t)r);
}

static inline void xr_fsub(cpu_t *c, uint64_t a, uint64_t b, int sz, uint64_t r) {
    int bits = 8 * sz;
    uint64_t m = xr_mask(sz);
    a &= m; b &= m; r &= m;
    c->cf = (uint8_t)(a < b);
    c->of = (uint8_t)((((a ^ b) & (a ^ r)) >> (bits - 1)) & 1);
    c->af = (uint8_t)(((a ^ b ^ r) & 0x10) != 0);
    c->zf = (uint8_t)(r == 0);
    c->sf = (uint8_t)((r >> (bits - 1)) & 1);
    c->pf = (uint8_t)xr_parity((uint8_t)r);
}

static inline void xr_flogic(cpu_t *c, uint64_t r, int sz) {
    int bits = 8 * sz;
    uint64_t m = xr_mask(sz);
    r &= m;
    c->cf = 0; c->of = 0; c->af = 0;
    c->zf = (uint8_t)(r == 0);
    c->sf = (uint8_t)((r >> (bits - 1)) & 1);
    c->pf = (uint8_t)xr_parity((uint8_t)r);
}

static inline uint64_t xr_inc(cpu_t *c, uint64_t a, int sz) {
    uint8_t cf = c->cf;
    uint64_t r = (a + 1) & xr_mask(sz);
    xr_fadd(c, a, 1, sz, r);
    c->cf = cf;
    return r;
}

static inline uint64_t xr_dec(cpu_t *c, uint64_t a, int sz) {
    uint8_t cf = c->cf;
    uint64_t r = (a - 1) & xr_mask(sz);
    xr_fsub(c, a, 1, sz, r);
    c->cf = cf;
    return r;
}

static inline uint64_t xr_shl(cpu_t *c, uint64_t v, unsigned cnt, int sz) {
    int bits = 8 * sz;
    uint64_t m = xr_mask(sz);
    cnt &= (unsigned)(bits - 1);
    v &= m;
    if (!cnt) return v;
    uint64_t r = (v << cnt) & m;
    c->cf = (uint8_t)((v >> (bits - cnt)) & 1);
    c->of = (uint8_t)((((r >> (bits - 1)) & 1) ^ c->cf) & 1);
    c->zf = (uint8_t)(r == 0);
    c->sf = (uint8_t)((r >> (bits - 1)) & 1);
    c->pf = (uint8_t)xr_parity((uint8_t)r);
    c->af = 0;
    return r;
}

static inline uint64_t xr_shr(cpu_t *c, uint64_t v, unsigned cnt, int sz) {
    int bits = 8 * sz;
    uint64_t m = xr_mask(sz);
    cnt &= (unsigned)(bits - 1);
    v &= m;
    if (!cnt) return v;
    uint64_t r = v >> cnt;
    c->cf = (uint8_t)((v >> (cnt - 1)) & 1);
    c->of = (uint8_t)((cnt == 1) ? ((v >> (bits - 1)) & 1) : 0);
    c->zf = (uint8_t)(r == 0);
    c->sf = (uint8_t)((r >> (bits - 1)) & 1);
    c->pf = (uint8_t)xr_parity((uint8_t)r);
    c->af = 0;
    return r;
}

static inline uint64_t xr_sar(cpu_t *c, uint64_t v, unsigned cnt, int sz) {
    int bits = 8 * sz;
    uint64_t m = xr_mask(sz);
    cnt &= (unsigned)(bits - 1);
    v &= m;
    if (!cnt) return v;
    int64_t sv = xr_sext(v, sz);
    uint64_t r = (uint64_t)(sv >> cnt) & m;
    c->cf = (uint8_t)((v >> (cnt - 1)) & 1);
    c->of = 0;
    c->zf = (uint8_t)(r == 0);
    c->sf = (uint8_t)((r >> (bits - 1)) & 1);
    c->pf = (uint8_t)xr_parity((uint8_t)r);
    c->af = 0;
    return r;
}

static inline uint64_t xr_imul(cpu_t *c, uint64_t a, uint64_t b, int sz) {
    int64_t p = xr_sext(a, sz) * xr_sext(b, sz);
    uint64_t r = (uint64_t)p & xr_mask(sz);
    c->cf = c->of = (uint8_t)(p != xr_sext(r, sz));
    return r;
}

/* ---- BMI1 and integer division ---------------------------------------- */

static inline uint64_t xr_andn(cpu_t *c, uint64_t a, uint64_t b, int sz) {
    uint64_t r = (~a & b) & xr_mask(sz);
    xr_flogic(c, r, sz);
    return r;
}

static inline uint64_t xr_bextr(cpu_t *c, uint64_t src, uint64_t ctrl, int sz) {
    unsigned start = (unsigned)(ctrl & 0xff);
    unsigned len = (unsigned)((ctrl >> 8) & 0xff);
    unsigned bits = (unsigned)(sz * 8);
    uint64_t r = 0;
    if (start < bits) {
        if (len > bits - start) len = bits - start;
        if (len) {
            uint64_t m = (len >= 64) ? ~(uint64_t)0 : ((1ULL << len) - 1);
            r = (src >> start) & m;
        }
    }
    c->zf = (uint8_t)(r == 0);
    c->cf = c->of = 0;
    return r;
}

static inline uint64_t xr_blsr(cpu_t *c, uint64_t src, int sz) {
    uint64_t m = xr_mask(sz);
    src &= m;
    uint64_t r = (src & (src - 1)) & m;
    xr_flogic(c, r, sz);
    c->cf = (uint8_t)(src == 0);
    return r;
}

static inline uint64_t xr_blsi(cpu_t *c, uint64_t src, int sz) {
    uint64_t m = xr_mask(sz);
    src &= m;
    uint64_t r = (src & (0 - src)) & m;
    xr_flogic(c, r, sz);
    c->cf = (uint8_t)(src == 0);
    return r;
}

static inline uint64_t xr_tzcnt(cpu_t *c, uint64_t src, int sz) {
    uint64_t m = xr_mask(sz);
    src &= m;
    uint64_t r = src ? (uint64_t)__builtin_ctzll(src) : (uint64_t)(sz * 8);
    c->cf = (uint8_t)(src == 0);
    c->zf = (uint8_t)(r == 0);
    return r;
}

static inline uint64_t xr_lzcnt(cpu_t *c, uint64_t src, int sz) {
    uint64_t m = xr_mask(sz);
    src &= m;
    uint64_t r;
    if (sz == 8) r = src ? (uint64_t)__builtin_clzll(src) : 64;
    else r = src ? (uint64_t)__builtin_clz((uint32_t)src) : 32;
    c->cf = (uint8_t)(src == 0);
    c->zf = (uint8_t)(r == 0);
    return r;
}

static inline uint64_t xr_popcnt(cpu_t *c, uint64_t src, int sz) {
    src &= xr_mask(sz);
    uint64_t r = (uint64_t)__builtin_popcountll(src);
    c->zf = (uint8_t)(src == 0);
    c->cf = c->of = c->sf = c->pf = 0;
    return r;
}

/* x86 DIV/IDIV: RDX:RAX / operand -> RAX quotient, RDX remainder.
 * A zero divisor or the signed overflow case raises a fault. */
static inline void xr_div(cpu_t *c, uint64_t divisor, int sz, int is_signed) {
    if (sz == 8) {
        if (divisor == 0) { c->fault = 1; c->halt = 1; return; }
        if (is_signed) {
            __int128 n = ((__int128)(int64_t)c->r[2] << 64) |
                         (__int128)(unsigned __int128)c->r[0];
            int64_t d = (int64_t)divisor;
            if (n == (__int128)((int64_t)0x8000000000000000ULL) && d == -1) {
                c->fault = 1; c->halt = 1; return;
            }
            c->r[0] = (uint64_t)(n / d);
            c->r[2] = (uint64_t)(n % d);
        } else {
            unsigned __int128 n = ((unsigned __int128)c->r[2] << 64) | c->r[0];
            c->r[0] = (uint64_t)(n / divisor);
            c->r[2] = (uint64_t)(n % divisor);
        }
    } else if (sz == 4) {
        uint32_t d = (uint32_t)divisor;
        if (d == 0) { c->fault = 1; c->halt = 1; return; }
        if (is_signed) {
            int64_t n = (int64_t)(((uint64_t)(uint32_t)c->r[2] << 32) |
                                  (uint32_t)c->r[0]);
            int32_t sd = (int32_t)d;
            if (n == (int64_t)(int32_t)0x80000000 && sd == -1) {
                c->fault = 1; c->halt = 1; return;
            }
            c->r[0] = (uint32_t)(n / sd);
            c->r[2] = (uint32_t)(n % sd);
        } else {
            uint64_t n = ((uint64_t)(uint32_t)c->r[2] << 32) | (uint32_t)c->r[0];
            c->r[0] = (uint32_t)(n / d);
            c->r[2] = (uint32_t)(n % d);
        }
    } else if (sz == 2) {
        uint16_t d = (uint16_t)divisor;
        if (d == 0) { c->fault = 1; c->halt = 1; return; }
        if (is_signed) {
            int32_t n = (int32_t)(((uint32_t)(uint16_t)c->r[2] << 16) |
                                  (uint16_t)c->r[0]);
            int16_t sd = (int16_t)d;
            int32_t q = n / sd, rem = n % sd;
            if (q != (int16_t)q) { c->fault = 1; c->halt = 1; return; }
            c->r[0] = (uint16_t)q;
            c->r[2] = (uint16_t)rem;
        } else {
            uint32_t n = ((uint32_t)(uint16_t)c->r[2] << 16) | (uint16_t)c->r[0];
            uint32_t q = n / d;
            if (q > 0xffffu) { c->fault = 1; c->halt = 1; return; }
            c->r[0] = (uint16_t)q;
            c->r[2] = (uint16_t)(n % d);
        }
    } else if (sz == 1) {
        uint8_t d = (uint8_t)divisor;
        if (d == 0) { c->fault = 1; c->halt = 1; return; }
        if (is_signed) {
            int16_t n = (int16_t)(uint16_t)c->r[0];
            int8_t sd = (int8_t)d;
            int16_t q = n / sd, rem = n % sd;
            if (q != (int8_t)q) { c->fault = 1; c->halt = 1; return; }
            c->r[0] = (uint16_t)((uint8_t)q | ((uint8_t)rem << 8));
        } else {
            uint16_t n = (uint16_t)c->r[0];
            uint16_t q = n / d;
            if (q > 0xffu) { c->fault = 1; c->halt = 1; return; }
            c->r[0] = (uint16_t)((uint8_t)q | ((uint8_t)(n % d) << 8));
        }
    } else {
        c->fault = 1;
        c->halt = 1;
    }
}

/* One-operand IMUL: RDX:RAX = RAX * operand. */
static inline void xr_imul1(cpu_t *c, uint64_t v, int sz) {
    if (sz == 8) {
        __int128 p = (__int128)(int64_t)c->r[0] * (int64_t)v;
        c->r[0] = (uint64_t)p;
        c->r[2] = (uint64_t)(p >> 64);
        c->cf = c->of = (uint8_t)(p != (__int128)(int64_t)(uint64_t)p);
    } else if (sz == 4) {
        int64_t p = (int64_t)(int32_t)c->r[0] * (int32_t)v;
        c->r[0] = (uint32_t)p;
        c->r[2] = (uint32_t)(p >> 32);
        c->cf = c->of = (uint8_t)(p != (int64_t)(int32_t)p);
    } else if (sz == 2) {
        int32_t p = (int32_t)(int16_t)c->r[0] * (int16_t)v;
        c->r[0] = (c->r[0] & ~0xffffULL) | (uint16_t)p;
        c->r[2] = (c->r[2] & ~0xffffULL) | (uint16_t)(p >> 16);
        c->cf = c->of = (uint8_t)(p != (int16_t)p);
    } else {
        int16_t p = (int16_t)(int8_t)c->r[0] * (int8_t)v;
        c->r[0] = (c->r[0] & ~0xffffULL) | (uint16_t)(uint8_t)p;
        c->r[2] = (c->r[2] & ~0xffffULL) | (uint16_t)(uint8_t)(p >> 8);
        c->cf = c->of = (uint8_t)(p != (int8_t)p);
    }
}

/* ---- vector helpers ---------------------------------------------------- */

typedef union { uint32_t u; float f; } xr_u32f;
typedef union { uint64_t u; double d; } xr_u64d;

static inline uint32_t xr_vget32(const vec256 *v, int i) {
    return (uint32_t)v->b[4*i] | ((uint32_t)v->b[4*i+1] << 8) |
           ((uint32_t)v->b[4*i+2] << 16) | ((uint32_t)v->b[4*i+3] << 24);
}
static inline void xr_vput32(vec256 *v, int i, uint32_t x) {
    v->b[4*i] = (uint8_t)x; v->b[4*i+1] = (uint8_t)(x >> 8);
    v->b[4*i+2] = (uint8_t)(x >> 16); v->b[4*i+3] = (uint8_t)(x >> 24);
}
static inline uint64_t xr_vget64(const vec256 *v, int i) {
    return (uint64_t)xr_vget32(v, 2*i) | ((uint64_t)xr_vget32(v, 2*i+1) << 32);
}
static inline void xr_vput64(vec256 *v, int i, uint64_t x) {
    xr_vput32(v, 2*i, (uint32_t)x);
    xr_vput32(v, 2*i+1, (uint32_t)(x >> 32));
}

static inline void xr_vzero(vec256 *d) {
    for (int i = 0; i < 32; i++) d->b[i] = 0;
}
static inline void xr_vcopy(vec256 *d, const vec256 *s) {
    for (int i = 0; i < 32; i++) d->b[i] = s->b[i];
}
static inline void xr_vload(cpu_t *c, vec256 *d, uint64_t a, int n) {
    xr_vzero(d);
    if (a < c->mem_size && (uint64_t)n <= c->mem_size - a) {
        for (int i = 0; i < n; i++) d->b[i] = c->mem[a + (uint64_t)i];
        return;
    }
    /* Outside the arena: byte-wise through xr_rd so a sparse large
     * reservation is served page by page.  A real miss still faults and
     * reads as zero, which is what the old flat-arena path did. */
    for (int i = 0; i < n; i++)
        d->b[i] = (uint8_t)xr_rd(c, a + (uint64_t)i, 1);
}
static inline void xr_vstore(cpu_t *c, const vec256 *s, uint64_t a, int n) {
    if (a < c->mem_size && (uint64_t)n <= c->mem_size - a) {
        for (int i = 0; i < n; i++) c->mem[a + (uint64_t)i] = s->b[i];
        return;
    }
    for (int i = 0; i < n; i++)
        xr_wr(c, a + (uint64_t)i, s->b[i], 1);
}
static inline void xr_vzero_upper(vec256 *d) {
    for (int i = 16; i < 32; i++) d->b[i] = 0;
}

#if XR_HAVE_NEON
/* Real 128-bit NEON for the SSE/AVX helpers.  x86 semantics are preserved:
 * minps/maxps return the second operand when the comparison is false (so a
 * NaN in either lane selects b, like the hardware). */
#define XR_NEON_F32(name, vop) \
static inline void name(vec256 *d, const vec256 *a, const vec256 *b, int lanes) { \
    for (int i = 0; i < lanes; i += 4) \
        vst1q_f32((float *)(d->b + 4*i), vop( \
            vld1q_f32((const float *)(a->b + 4*i)), \
            vld1q_f32((const float *)(b->b + 4*i)))); \
}
XR_NEON_F32(xr_vaddps, vaddq_f32)
XR_NEON_F32(xr_vsubps, vsubq_f32)
XR_NEON_F32(xr_vmulps, vmulq_f32)
XR_NEON_F32(xr_vdivps, vdivq_f32)

static inline void xr_vminps(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int i = 0; i < lanes; i += 4) {
        float32x4_t x = vld1q_f32((const float *)(a->b + 4*i));
        float32x4_t y = vld1q_f32((const float *)(b->b + 4*i));
        vst1q_f32((float *)(d->b + 4*i), vbslq_f32(vcltq_f32(x, y), x, y));
    }
}
static inline void xr_vmaxps(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int i = 0; i < lanes; i += 4) {
        float32x4_t x = vld1q_f32((const float *)(a->b + 4*i));
        float32x4_t y = vld1q_f32((const float *)(b->b + 4*i));
        vst1q_f32((float *)(d->b + 4*i), vbslq_f32(vcgtq_f32(x, y), x, y));
    }
}

#define XR_NEON_U32(name, vop) \
static inline void name(vec256 *d, const vec256 *a, const vec256 *b, int lanes) { \
    for (int i = 0; i < lanes; i += 4) \
        vst1q_u32((uint32_t *)(d->b + 4*i), vop( \
            vld1q_u32((const uint32_t *)(a->b + 4*i)), \
            vld1q_u32((const uint32_t *)(b->b + 4*i)))); \
}
XR_NEON_U32(xr_vandps, vandq_u32)
XR_NEON_U32(xr_vorps, vorrq_u32)
XR_NEON_U32(xr_vxorps, veorq_u32)
#else
#define XR_VOP_F(name, expr) \
static inline void name(vec256 *d, const vec256 *a, const vec256 *b, int lanes) { \
    for (int i = 0; i < lanes; i++) { \
        xr_u32f x, y, z; x.u = xr_vget32(a, i); y.u = xr_vget32(b, i); \
        z.f = (expr); xr_vput32(d, i, z.u); \
    } \
}
XR_VOP_F(xr_vaddps, x.f + y.f)
XR_VOP_F(xr_vsubps, x.f - y.f)
XR_VOP_F(xr_vmulps, x.f * y.f)
XR_VOP_F(xr_vdivps, x.f / y.f)
XR_VOP_F(xr_vminps, x.f < y.f ? x.f : y.f)
XR_VOP_F(xr_vmaxps, x.f > y.f ? x.f : y.f)

#define XR_VOP_I(name, expr) \
static inline void name(vec256 *d, const vec256 *a, const vec256 *b, int lanes) { \
    for (int i = 0; i < lanes; i++) { \
        uint32_t x = xr_vget32(a, i), y = xr_vget32(b, i); \
        xr_vput32(d, i, (expr)); \
    } \
}
XR_VOP_I(xr_vandps, x & y)
XR_VOP_I(xr_vorps, x | y)
XR_VOP_I(xr_vxorps, x ^ y)
#endif

/* ---- VEX integer, mask and shuffle helpers ------------------------------
 * Lane-exact portable implementations. All of them take element counts or
 * widths in bytes so the same helper serves the 128-bit and 256-bit forms.
 * VEX semantics: a 128-bit destination zeroes bits 255:128, which the emitter
 * applies with xr_vzero_upper/xr_vzero after the call. */
static inline uint64_t xr_vld(const vec256 *v, int off, int n) {
    uint64_t r = 0;
    for (int i = 0; i < n; i++) r |= (uint64_t)v->b[off + i] << (8 * i);
    return r;
}
static inline void xr_vst(vec256 *v, int off, int n, uint64_t x) {
    for (int i = 0; i < n; i++) v->b[off + i] = (uint8_t)(x >> (8 * i));
}

static inline void xr_vpaddsub(vec256 *d, const vec256 *a, const vec256 *b,
                               int n, int esz, int sub) {
    uint64_t m = esz >= 8 ? ~(uint64_t)0 : ((UINT64_C(1) << (8 * esz)) - 1);
    for (int i = 0; i < n; i++) {
        uint64_t x = xr_vld(a, i * esz, esz), y = xr_vld(b, i * esz, esz);
        xr_vst(d, i * esz, esz, (sub ? x - y : x + y) & m);
    }
}
static inline void xr_vpadd(vec256 *d, const vec256 *a, const vec256 *b,
                            int n, int esz) { xr_vpaddsub(d, a, b, n, esz, 0); }
static inline void xr_vpsub(vec256 *d, const vec256 *a, const vec256 *b,
                            int n, int esz) { xr_vpaddsub(d, a, b, n, esz, 1); }

static inline void xr_vandnps(vec256 *d, const vec256 *a, const vec256 *b,
                              int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput32(d, i, ~xr_vget32(a, i) & xr_vget32(b, i));
}

/* duplicate the odd single of each 128-bit lane (vmovshdup) */
static inline void xr_vshdup(vec256 *d, const vec256 *a, int dwords) {
    for (int l = 0; l + 3 < dwords; l += 4) {
        uint32_t x = xr_vget32(a, l + 1), y = xr_vget32(a, l + 3);
        xr_vput32(d, l + 0, x); xr_vput32(d, l + 1, x);
        xr_vput32(d, l + 2, y); xr_vput32(d, l + 3, y);
    }
}
static inline void xr_vsldup(vec256 *d, const vec256 *a, int dwords) {
    for (int l = 0; l + 3 < dwords; l += 4) {
        uint32_t x = xr_vget32(a, l), y = xr_vget32(a, l + 2);
        xr_vput32(d, l + 0, x); xr_vput32(d, l + 1, x);
        xr_vput32(d, l + 2, y); xr_vput32(d, l + 3, y);
    }
}
/* duplicate the low double of each 128-bit lane (vmovddup) */
static inline void xr_vddup(vec256 *d, const vec256 *a, int bytes) {
    for (int l = 0; l + 15 < bytes; l += 16) {
        uint64_t x = xr_vld(a, l, 8);
        xr_vst(d, l, 8, x);
        xr_vst(d, l + 8, 8, x);
    }
}
static inline void xr_vmovlhps(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_vst(d, 0, 8, xr_vld(a, 0, 8));
    xr_vst(d, 8, 8, xr_vld(b, 0, 8));
}
static inline void xr_vunpcklps(vec256 *d, const vec256 *a, const vec256 *b,
                                int dwords) {
    for (int l = 0; l + 3 < dwords; l += 4) {
        uint32_t a0 = xr_vget32(a, l), a1 = xr_vget32(a, l + 1);
        uint32_t b0 = xr_vget32(b, l), b1 = xr_vget32(b, l + 1);
        xr_vput32(d, l + 0, a0); xr_vput32(d, l + 1, b0);
        xr_vput32(d, l + 2, a1); xr_vput32(d, l + 3, b1);
    }
}
static inline void xr_vunpckhps(vec256 *d, const vec256 *a, const vec256 *b,
                                int dwords) {
    for (int l = 0; l + 3 < dwords; l += 4) {
        uint32_t a2 = xr_vget32(a, l + 2), a3 = xr_vget32(a, l + 3);
        uint32_t b2 = xr_vget32(b, l + 2), b3 = xr_vget32(b, l + 3);
        xr_vput32(d, l + 0, a2); xr_vput32(d, l + 1, b2);
        xr_vput32(d, l + 2, a3); xr_vput32(d, l + 3, b3);
    }
}
static inline void xr_vunpcklqdq(vec256 *d, const vec256 *a, const vec256 *b,
                                 int qwords) {
    /* 128-bit lanes: [a0,b0 | a2,b2]; read both before writing so d may alias
     * either source. */
    for (int l = 0; l + 1 < qwords; l += 2) {
        uint64_t x = xr_vld(a, l * 8, 8), y = xr_vld(b, l * 8, 8);
        xr_vst(d, l * 8, 8, x);
        xr_vst(d, (l + 1) * 8, 8, y);
    }
}
static inline void xr_vunpckhqdq(vec256 *d, const vec256 *a, const vec256 *b,
                                 int qwords) {
    for (int l = 0; l + 1 < qwords; l += 2) {
        uint64_t x = xr_vld(a, (l + 1) * 8, 8), y = xr_vld(b, (l + 1) * 8, 8);
        xr_vst(d, l * 8, 8, x);
        xr_vst(d, (l + 1) * 8, 8, y);
    }
}
static inline void xr_vinsert128(vec256 *d, const vec256 *a, const vec256 *b,
                                 int hi) {
    for (int i = 0; i < 16; i++) {
        d->b[hi ? 16 + i : i] = b->b[i];
        d->b[hi ? i : 16 + i] = a->b[hi ? i : 16 + i];
    }
}

static inline void xr_vtestps(cpu_t *c, const vec256 *a, const vec256 *b,
                              int dwords) {
    uint32_t z = 0;
    for (int i = 0; i < dwords; i++) z |= xr_vget32(a, i) & xr_vget32(b, i);
    c->cf = c->zf = (uint8_t)(z == 0);
    c->of = c->sf = c->af = c->pf = 0;
}
static inline void xr_vptest(cpu_t *c, const vec256 *a, const vec256 *b,
                             int bytes) {
    int za = 1, zb = 1;
    for (int i = 0; i < bytes; i++) {
        uint8_t x = a->b[i], y = b->b[i];
        if (x & y) za = 0;
        if (y & (uint8_t)~x) zb = 0;
    }
    c->zf = (uint8_t)za;
    c->cf = (uint8_t)zb;
    c->of = c->sf = c->af = c->pf = 0;
}

static inline void xr_vpinsr(vec256 *d, const vec256 *a, uint64_t val,
                             int idx, int esz) {
    uint64_t m = esz >= 8 ? ~(uint64_t)0 : ((UINT64_C(1) << (8 * esz)) - 1);
    xr_vcopy(d, a);
    xr_vst(d, idx * esz, esz, val & m);
}
static inline void xr_vpcmpeqq(vec256 *d, const vec256 *a, const vec256 *b,
                               int qwords) {
    for (int i = 0; i < qwords; i++)
        xr_vst(d, i * 8, 8, xr_vld(a, i * 8, 8) == xr_vld(b, i * 8, 8)
                                  ? ~(uint64_t)0 : 0);
}
static inline void xr_vpblendd(vec256 *d, const vec256 *a, const vec256 *b,
                               int imm, int dwords) {
    for (int l = 0; l + 3 < dwords; l += 4) {
        for (int j = 0; j < 4; j++)
            xr_vput32(d, l + j, (imm >> j) & 1 ? xr_vget32(b, l + j)
                                              : xr_vget32(a, l + j));
    }
}
static inline void xr_vpermilps(vec256 *d, const vec256 *a, int imm,
                                int dwords) {
    for (int l = 0; l + 3 < dwords; l += 4) {
        for (int j = 0; j < 4; j++)
            xr_vput32(d, l + j, xr_vget32(a, l + ((imm >> (2 * j)) & 3)));
    }
}
static inline void xr_vpshufb(vec256 *d, const vec256 *a, const vec256 *b,
                              int bytes) {
    for (int l = 0; l + 15 < bytes; l += 16) {
        for (int j = 0; j < 16; j++) {
            uint8_t k = b->b[l + j];
            d->b[l + j] = (k & 0x80) ? 0 : a->b[l + (k & 0x0f)];
        }
    }
}
static inline void xr_vpshufhw(vec256 *d, const vec256 *a, int imm,
                               int dwords) {
    for (int l = 0; l + 7 < dwords; l += 8) {
        for (int j = 0; j < 8; j++) xr_vput32(d, l + j, xr_vget32(a, l + j));
        for (int j = 0; j < 4; j++) {
            int src = (imm >> (2 * j)) & 3;
            xr_vput32(d, l + 4 + j, xr_vget32(a, l + 4 + src));
        }
    }
}
static inline void xr_vpshuflw(vec256 *d, const vec256 *a, int imm,
                               int dwords) {
    for (int l = 0; l + 7 < dwords; l += 8) {
        for (int j = 0; j < 4; j++) {
            int src = (imm >> (2 * j)) & 3;
            xr_vput32(d, l + j, xr_vget32(a, l + src));
        }
        for (int j = 4; j < 8; j++) xr_vput32(d, l + j, xr_vget32(a, l + j));
    }
}
static inline uint64_t xr_vpextr(const vec256 *v, int idx, int esz) {
    return xr_vld(v, idx * esz, esz);
}
/* IEEE half <-> float, round to nearest even, no libm. */
static inline float xr_h2f(uint16_t h) {
    uint32_t sign = (uint32_t)(h >> 15) << 31;
    uint32_t exp = (h >> 10) & 0x1f, man = h & 0x3ff;
    uint32_t bits;
    if (exp == 0) {
        if (man == 0) { bits = sign; }
        else {
            int e = -1;
            do { man <<= 1; e++; } while (!(man & 0x400));
            bits = sign | (uint32_t)(127 - 15 - e) << 23 | (man & 0x3ff) << 13;
        }
    } else if (exp == 0x1f) {
        bits = sign | 0x7f800000u | man << 13;
    } else {
        bits = sign | (exp + (127 - 15)) << 23 | man << 13;
    }
    xr_u32f x; x.u = bits; return x.f;
}
static inline uint16_t xr_f2h(float f) {
    xr_u32f x; x.u = 0; x.f = f;
    uint32_t b = x.u, sign = (b >> 16) & 0x8000u;
    int32_t e = (int32_t)((b >> 23) & 0xff) - 127;
    uint32_t man = b & 0x7fffffu;
    if (((b >> 23) & 0xff) == 0xff)
        return (uint16_t)(sign | 0x7c00u | (man ? 0x200u : 0u));
    if (e > 15) return (uint16_t)(sign | 0x7c00u);
    if (e < -24) return (uint16_t)sign;
    if (e < -14) {
        uint32_t m = (man | 0x800000u) >> (-e - 14 + 13);
        if ((man | 0x800000u) & (1u << (-e - 14 + 12))) m++;
        return (uint16_t)(sign | m);
    }
    uint32_t m = man >> 13;
    if (man & 0x1000u) m++;
    if (m == 0x400u) { m = 0; e++; if (e > 15) return (uint16_t)(sign | 0x7c00u); }
    return (uint16_t)(sign | (uint32_t)(e + 15) << 10 | m);
}
static inline void xr_vcvtph2ps(vec256 *d, const vec256 *s, int els) {
    for (int i = 0; i < els; i++) {
        xr_u32f x; x.f = xr_h2f((uint16_t)xr_vld(s, 2 * i, 2));
        xr_vput32(d, i, x.u);
    }
}
static inline void xr_vcvtps2ph(vec256 *d, const vec256 *s, int els) {
    for (int i = 0; i < els; i++) {
        xr_u32f x; x.u = xr_vget32(s, i);
        uint16_t h = xr_f2h(x.f);
        xr_vst(d, 2 * i, 2, h);
    }
}
static inline void xr_vsqrtss(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_vcopy(d, a);
    xr_u32f x; x.u = xr_vget32(b, 0);
    x.f = __builtin_sqrtf(x.f);
    xr_vput32(d, 0, x.u);
}
static inline void xr_vcvtss2sd(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_u32f x;
    union { double d; uint64_t u; } r;
    x.u = xr_vget32(b, 0);
    r.d = (double)x.f;
    xr_vst(d, 0, 8, r.u);
    xr_vst(d, 8, 8, xr_vld(a, 8, 8));
}
static inline void xr_vcvtsd2ss(vec256 *d, const vec256 *a, const vec256 *b) {
    union { double d; uint64_t u; } in;
    xr_u32f x;
    in.u = xr_vld(b, 0, 8);
    x.f = (float)in.d;
    xr_vcopy(d, a);
    xr_vput32(d, 0, x.u);
}
static inline double xr_round_scalar(double x, int mode) {
    if (mode == 0) return __builtin_rint(x);
    if (mode == 1) return __builtin_floor(x);
    if (mode == 2) return __builtin_ceil(x);
    return __builtin_trunc(x);
}
static inline void xr_vroundps(vec256 *d, const vec256 *a, int mode,
                               int dwords) {
    for (int i = 0; i < dwords; i++) {
        xr_u32f x; x.u = xr_vget32(a, i);
        x.f = (float)xr_round_scalar((double)x.f, mode);
        xr_vput32(d, i, x.u);
    }
}
static inline void xr_vroundss(vec256 *d, const vec256 *a, const vec256 *b,
                               int mode) {
    xr_vcopy(d, a);
    xr_u32f x; x.u = xr_vget32(b, 0);
    x.f = (float)xr_round_scalar((double)x.f, mode);
    xr_vput32(d, 0, x.u);
}

static inline void xr_vaddss(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_vcopy(d, a);
    xr_u32f x, y, z; x.u = xr_vget32(a, 0); y.u = xr_vget32(b, 0);
    z.f = x.f + y.f; xr_vput32(d, 0, z.u);
}
static inline void xr_vsubss(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_vcopy(d, a);
    xr_u32f x, y, z; x.u = xr_vget32(a, 0); y.u = xr_vget32(b, 0);
    z.f = x.f - y.f; xr_vput32(d, 0, z.u);
}
static inline void xr_vmulss(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_vcopy(d, a);
    xr_u32f x, y, z; x.u = xr_vget32(a, 0); y.u = xr_vget32(b, 0);
    z.f = x.f * y.f; xr_vput32(d, 0, z.u);
}
static inline void xr_vdivss(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_vcopy(d, a);
    xr_u32f x, y, z; x.u = xr_vget32(a, 0); y.u = xr_vget32(b, 0);
    z.f = x.f / y.f; xr_vput32(d, 0, z.u);
}

/* Fused multiply-add primitives.  The whole FMA family funnels through these
 * four, so "product then addend" is rounded exactly once - the hardware does
 * a single rounding and a two-step version silently differs in the last bit
 * (see the R1/R2 cancellation vectors in build/vectest/parity.c).  They also
 * keep the operand-role decoding in one place.
 *
 * NOTE: deliberately NOT vectorised with NEON.  A NEON copy of these could not
 * be exercised by the x86 differential test, and the previous NEON copy of
 * xr_vfms had the sign of orders 132/213 wrong.  Vectorise only together with
 * a test that runs on the phone. */
static inline float xr_fma_f(float p, float q, float add) { return __builtin_fmaf(p, q, add); }
static inline float xr_fms_f(float p, float q, float sub) { return __builtin_fmaf(p, q, -sub); }
static inline float xr_fnma_f(float p, float q, float add) { return __builtin_fmaf(-p, q, add); }
static inline float xr_fnms_f(float p, float q, float sub) { return __builtin_fmaf(-p, q, -sub); }
static inline double xr_fma_d(double p, double q, double add) { return __builtin_fma(p, q, add); }
static inline double xr_fms_d(double p, double q, double sub) { return __builtin_fma(p, q, -sub); }
static inline double xr_fnma_d(double p, double q, double add) { return __builtin_fma(-p, q, add); }
static inline double xr_fnms_d(double p, double q, double sub) { return __builtin_fma(-p, q, -sub); }

/* order 132 -> d*b + a ; 213 -> a*d + b ; 231 -> a*b + d */
static inline void xr_vfma(vec256 *d, const vec256 *a, const vec256 *b, int lanes, int order) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x, y, z, o;
        x.u = xr_vget32(a, i); y.u = xr_vget32(b, i); o.u = xr_vget32(d, i);
        if (order == 132)      z.f = xr_fma_f(o.f, y.f, x.f);
        else if (order == 213) z.f = xr_fma_f(x.f, o.f, y.f);
        else                   z.f = xr_fma_f(x.f, y.f, o.f);
        xr_vput32(d, i, z.u);
    }
}

static inline void xr_vfms(vec256 *d, const vec256 *a, const vec256 *b, int lanes, int order) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x, y, z, o;
        x.u = xr_vget32(a, i); y.u = xr_vget32(b, i); o.u = xr_vget32(d, i);
        if (order == 132)      z.f = xr_fms_f(o.f, y.f, x.f);
        else if (order == 213) z.f = xr_fms_f(x.f, o.f, y.f);
        else                   z.f = xr_fms_f(x.f, y.f, o.f);
        xr_vput32(d, i, z.u);
    }
}

#if XR_HAVE_NEON
static inline void xr_vshufps(vec256 *d, const vec256 *a, const vec256 *b, int imm, int lanes) {
    int i0 = (imm >> 0) & 3, i1 = (imm >> 2) & 3;
    int i2 = (imm >> 4) & 3, i3 = (imm >> 6) & 3;
    uint8_t ia[16] = { i0*4,i0*4+1,i0*4+2,i0*4+3, i1*4,i1*4+1,i1*4+2,i1*4+3,
                       0,0,0,0,0,0,0,0 };
    uint8_t ib[16] = { 0,0,0,0,0,0,0,0,
                       i2*4,i2*4+1,i2*4+2,i2*4+3, i3*4,i3*4+1,i3*4+2,i3*4+3 };
    uint8x16_t idxA = vld1q_u8(ia), idxB = vld1q_u8(ib);
    for (int base = 0; base < lanes; base += 4) {
        uint8x16_t va = vld1q_u8(a->b + 4*base);
        uint8x16_t vb = vld1q_u8(b->b + 4*base);
        uint8x16_t ra = vqtbl1q_u8(va, idxA);
        uint8x16_t rb = vqtbl1q_u8(vb, idxB);
        vst1q_u8(d->b + 4*base, vcombine_u8(vget_low_u8(ra), vget_high_u8(rb)));
    }
}
#else
static inline void xr_vshufps(vec256 *d, const vec256 *a, const vec256 *b, int imm, int lanes) {
    for (int lane = 0; lane < lanes / 4; lane++) {
        int base = lane * 4;
        int i0 = (imm >> 0) & 3, i1 = (imm >> 2) & 3;
        int i2 = (imm >> 4) & 3, i3 = (imm >> 6) & 3;
        uint32_t w0 = xr_vget32(a, base + i0), w1 = xr_vget32(a, base + i1);
        uint32_t w2 = xr_vget32(b, base + i2), w3 = xr_vget32(b, base + i3);
        xr_vput32(d, base + 0, w0); xr_vput32(d, base + 1, w1);
        xr_vput32(d, base + 2, w2); xr_vput32(d, base + 3, w3);
    }
}
#endif

/* The one authoritative AVX/SSE compare predicate table.  EVERY compare
 * helper routes through this, so the NEON build and the portable build cannot
 * drift apart (a divergent NEON copy is invisible to the x86 differential
 * tests, and the NEON copies did in fact have only 8 of the 32 predicates).
 *
 * pred & 0xf is the classic x86 condition: 0 eq, 1 lt, 2 le, 3 unord, 4 neq,
 * 5 nlt, 6 nle, 7 ord, 8 eq-or-unord, 9 nge, 10 ngt, 11 false,
 * 12 neq-and-ord, 13 ge, 14 gt, 15 true.  Bit 4 only selects quiet vs
 * signalling exceptions, which changes MXCSR flags we do not model, so 16..31
 * are the same value tests as 0..15.
 * Confirmed lane by lane against hardware in build/vectest/cmp_pred.c. */
static inline int xr_cmp_pred_f(float x, float y, int pred) {
    int un = (x != x) || (y != y);
    switch (pred & 0xf) {
        case 0:  return x == y;
        case 1:  return x <  y;
        case 2:  return x <= y;
        case 3:  return un;
        case 4:  return !(x == y);
        case 5:  return !(x <  y);
        case 6:  return !(x <= y);
        case 7:  return !un;
        case 8:  return un || (x == y);
        case 9:  return !(x >= y);
        case 10: return !(x >  y);
        case 11: return 0;
        case 12: return !un && !(x == y);
        case 13: return x >= y;
        case 14: return x >  y;
        default: return 1;                                  /* 15 */
    }
}

static inline int xr_cmp_pred_d(double x, double y, int pred) {
    int un = (x != x) || (y != y);
    switch (pred & 0xf) {
        case 0:  return x == y;
        case 1:  return x <  y;
        case 2:  return x <= y;
        case 3:  return un;
        case 4:  return !(x == y);
        case 5:  return !(x <  y);
        case 6:  return !(x <= y);
        case 7:  return !un;
        case 8:  return un || (x == y);
        case 9:  return !(x >= y);
        case 10: return !(x >  y);
        case 11: return 0;
        case 12: return !un && !(x == y);
        case 13: return x >= y;
        case 14: return x >  y;
        default: return 1;                                  /* 15 */
    }
}

static inline void xr_vcmpps(vec256 *d, const vec256 *a, const vec256 *b, int pred, int lanes) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x, y;
        x.u = xr_vget32(a, i); y.u = xr_vget32(b, i);
        xr_vput32(d, i, xr_cmp_pred_f(x.f, y.f, pred) ? 0xffffffffu : 0u);
    }
}

#if XR_HAVE_NEON
static inline void xr_vblendps(vec256 *d, const vec256 *a, const vec256 *b, int imm, int lanes) {
    for (int i = 0; i < lanes; i += 4) {
        uint32x4_t mask = vdupq_n_u32(0);
        uint32_t m[4];
        for (int k = 0; k < 4; k++) m[k] = ((imm >> (i + k)) & 1) ? 0xffffffffu : 0u;
        mask = vld1q_u32(m);
        vst1q_u32((uint32_t *)(d->b + 4*i), vbslq_u32(
            mask,
            vld1q_u32((const uint32_t *)(b->b + 4*i)),
            vld1q_u32((const uint32_t *)(a->b + 4*i))));
    }
}

static inline void xr_vblendvps(vec256 *d, const vec256 *a, const vec256 *b, const vec256 *m, int lanes) {
    for (int i = 0; i < lanes; i += 4) {
        int32x4_t sign = vreinterpretq_s32_u32(vld1q_u32((const uint32_t *)(m->b + 4*i)));
        uint32x4_t mask = vreinterpretq_u32_s32(vshrq_n_s32(sign, 31));
        vst1q_u32((uint32_t *)(d->b + 4*i), vbslq_u32(
            mask,
            vld1q_u32((const uint32_t *)(b->b + 4*i)),
            vld1q_u32((const uint32_t *)(a->b + 4*i))));
    }
}
#else
static inline void xr_vblendps(vec256 *d, const vec256 *a, const vec256 *b, int imm, int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput32(d, i, ((imm >> i) & 1) ? xr_vget32(b, i) : xr_vget32(a, i));
}

static inline void xr_vblendvps(vec256 *d, const vec256 *a, const vec256 *b, const vec256 *m, int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput32(d, i, (xr_vget32(m, i) & 0x80000000u) ? xr_vget32(b, i) : xr_vget32(a, i));
}
#endif

static inline void xr_vucomiss(cpu_t *c, const vec256 *a, const vec256 *b) {
    xr_u32f x, y; x.u = xr_vget32(a, 0); y.u = xr_vget32(b, 0);
    if (x.f != x.f || y.f != y.f) { c->zf = c->pf = c->cf = 1; c->of = c->sf = c->af = 0; return; }
    c->zf = (uint8_t)(x.f == y.f); c->pf = 0;
    c->cf = (uint8_t)(x.f < y.f); c->of = c->sf = c->af = 0;
}

#if XR_HAVE_NEON
static inline void xr_vhaddps(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int base = 0; base < lanes; base += 4) {
        float32x4_t x = vld1q_f32((const float *)(a->b + 4*base));
        float32x4_t y = vld1q_f32((const float *)(b->b + 4*base));
        vst1q_f32((float *)(d->b + 4*base), vpaddq_f32(x, y));
    }
}
#else
static inline void xr_vhaddps(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int lane = 0; lane < lanes / 4; lane++) {
        int base = lane * 4;
        xr_u32f a0,a1,a2,a3,b0,b1,b2,b3,z;
        a0.u=xr_vget32(a,base+0); a1.u=xr_vget32(a,base+1);
        a2.u=xr_vget32(a,base+2); a3.u=xr_vget32(a,base+3);
        b0.u=xr_vget32(b,base+0); b1.u=xr_vget32(b,base+1);
        b2.u=xr_vget32(b,base+2); b3.u=xr_vget32(b,base+3);
        z.f=a0.f+a1.f; xr_vput32(d,base+0,z.u);
        z.f=a2.f+a3.f; xr_vput32(d,base+1,z.u);
        z.f=b0.f+b1.f; xr_vput32(d,base+2,z.u);
        z.f=b2.f+b3.f; xr_vput32(d,base+3,z.u);
    }
}
#endif

#if XR_HAVE_NEON
static inline void xr_vpackssdw(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    /* x86 packs per 128-bit lane: a0..a3 then b0..b3 into 8 words. */
    for (int base = 0; base < lanes; base += 4) {
        int32x4_t x = vld1q_s32((const int32_t *)(a->b + 4*base));
        int32x4_t y = vld1q_s32((const int32_t *)(b->b + 4*base));
        int16x8_t r = vcombine_s16(vqmovn_s32(x), vqmovn_s32(y));
        vst1q_s16((int16_t *)(d->b + 4*base), r);
    }
}

static inline void xr_vbroadcastss(vec256 *d, const vec256 *a, int lanes) {
    float32x4_t x = vdupq_n_f32(vgetq_lane_f32(
        vld1q_f32((const float *)a->b), 0));
    for (int i = 0; i < lanes; i += 4)
        vst1q_f32((float *)(d->b + 4*i), x);
}
#else
static inline void xr_vpackssdw(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    /* x86 packs per 128-bit lane: a0..a3 then b0..b3 into 8 words. */
    for (int base = 0; base < lanes; base += 4) {
        uint16_t w[8];
        for (int i = 0; i < 4; i++) {
            int32_t x = (int32_t)xr_vget32(a, base + i);
            int32_t y = (int32_t)xr_vget32(b, base + i);
            if (x > 32767) x = 32767;
            if (x < -32768) x = -32768;
            if (y > 32767) y = 32767;
            if (y < -32768) y = -32768;
            w[i] = (uint16_t)x;
            w[4 + i] = (uint16_t)y;
        }
        for (int i = 0; i < 4; i++)
            xr_vput32(d, base + i, (uint32_t)w[2 * i] | ((uint32_t)w[2 * i + 1] << 16));
    }
}

static inline void xr_vbroadcastss(vec256 *d, const vec256 *a, int lanes) {
    uint32_t x = xr_vget32(a, 0);
    for (int i = 0; i < lanes; i++) xr_vput32(d, i, x);
}
#endif

/* ---- Stage B: scalar float, conversion and packed integer helpers ------ */

/* Scalar float ops keep SRC1 in bits 127:32 (VEX scalar rule). */
static inline void xr_vminss(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_u32f x, y, z;
    x.u = xr_vget32(a, 0); y.u = xr_vget32(b, 0);
    z.f = (x.f < y.f) ? x.f : y.f;
    xr_vput32(d, 0, z.u);
    for (int i = 4; i < 16; i++) d->b[i] = a->b[i];
}

static inline void xr_vmaxss(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_u32f x, y, z;
    x.u = xr_vget32(a, 0); y.u = xr_vget32(b, 0);
    z.f = (x.f > y.f) ? x.f : y.f;
    xr_vput32(d, 0, z.u);
    for (int i = 4; i < 16; i++) d->b[i] = a->b[i];
}

static inline void xr_vcmpss(vec256 *d, const vec256 *a, const vec256 *b, int pred) {
    xr_u32f x, y;
    x.u = xr_vget32(a, 0); y.u = xr_vget32(b, 0);
    int r = xr_cmp_pred_f(x.f, y.f, pred);
    xr_vput32(d, 0, r ? 0xffffffffu : 0u);
    for (int i = 4; i < 16; i++) d->b[i] = a->b[i];
}

/* Scalar FMA: the upper lanes come from a (the 128-bit VEX form zeroes
 * 128..255, which the emitters handle outside the helper). */
#define XR_FMA_SS_BODY(fn)                                                     \
    xr_u32f x, y, z, o;                                                        \
    x.u = xr_vget32(a, 0); y.u = xr_vget32(b, 0); o.u = xr_vget32(d, 0);       \
    if (order == 132)      z.f = fn(o.f, y.f, x.f);                            \
    else if (order == 213) z.f = fn(x.f, o.f, y.f);                            \
    else                   z.f = fn(x.f, y.f, o.f);                            \
    xr_vput32(d, 0, z.u);                                                      \
    for (int i = 4; i < 16; i++) d->b[i] = a->b[i];

static inline void xr_vfma_ss(vec256 *d, const vec256 *a, const vec256 *b, int order) {
    XR_FMA_SS_BODY(xr_fma_f)
}
static inline void xr_vfms_ss(vec256 *d, const vec256 *a, const vec256 *b, int order) {
    XR_FMA_SS_BODY(xr_fms_f)
}
static inline void xr_vfnma_ss(vec256 *d, const vec256 *a, const vec256 *b, int order) {
    XR_FMA_SS_BODY(xr_fnma_f)
}
static inline void xr_vfnms_ss(vec256 *d, const vec256 *a, const vec256 *b, int order) {
    XR_FMA_SS_BODY(xr_fnms_f)
}
#undef XR_FMA_SS_BODY

static inline void xr_vrsqrtps(vec256 *d, const vec256 *a, int lanes) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x, z;
        x.u = xr_vget32(a, i);
        z.f = 1.0f / __builtin_sqrtf(x.f);
        xr_vput32(d, i, z.u);
    }
}

static inline void xr_vrcpps(vec256 *d, const vec256 *a, int lanes) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x, z;
        x.u = xr_vget32(a, i);
        z.f = 1.0f / x.f;
        xr_vput32(d, i, z.u);
    }
}

static inline void xr_vrsqrtss(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_u32f x, z;
    x.u = xr_vget32(b, 0);
    z.f = 1.0f / __builtin_sqrtf(x.f);
    xr_vput32(d, 0, z.u);
    for (int i = 4; i < 16; i++) d->b[i] = a->b[i];
}

static inline void xr_vrcpss(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_u32f x, z;
    x.u = xr_vget32(b, 0);
    z.f = 1.0f / x.f;
    xr_vput32(d, 0, z.u);
    for (int i = 4; i < 16; i++) d->b[i] = a->b[i];
}

static inline void xr_vcvtsi2ss(vec256 *d, const vec256 *a, uint64_t v, int sz) {
    xr_u32f z;
    z.f = (sz == 4) ? (float)(int32_t)v : (float)(int64_t)v;
    xr_vput32(d, 0, z.u);
    for (int i = 4; i < 16; i++) d->b[i] = a->b[i];
}

static inline uint64_t xr_cvttss2si(const vec256 *a, int sz) {
    xr_u32f x;
    x.u = xr_vget32(a, 0);
    if (sz == 8) {
        if (!(x.f == x.f) || x.f >= 9223372036854775808.0f ||
            x.f < -9223372036854775808.0f)
            return 0x8000000000000000ULL;
        return (uint64_t)(int64_t)x.f;
    }
    if (!(x.f == x.f) || x.f >= 2147483648.0f || x.f < -2147483648.0f)
        return 0x80000000u;
    return (uint64_t)(int64_t)(int32_t)x.f;
}

static inline void xr_vcvtdq2ps(vec256 *d, const vec256 *a, int lanes) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f z;
        z.f = (float)(int32_t)xr_vget32(a, i);
        xr_vput32(d, i, z.u);
    }
}

static inline void xr_vcvttps2dq(vec256 *d, const vec256 *a, int lanes) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x;
        x.u = xr_vget32(a, i);
        uint32_t r;
        if (!(x.f == x.f) || x.f >= 2147483648.0f || x.f < -2147483648.0f)
            r = 0x80000000u;
        else
            r = (uint32_t)(int32_t)x.f;
        xr_vput32(d, i, r);
    }
}

static inline uint32_t xr_vpmovmskb(const vec256 *a, int bytes) {
    uint32_t r = 0;
    for (int i = 0; i < bytes; i++)
        r |= (uint32_t)(a->b[i] >> 7) << i;
    return r;
}

static inline uint32_t xr_vmovmskps(const vec256 *a, int lanes) {
    uint32_t r = 0;
    for (int i = 0; i < lanes; i++)
        r |= (xr_vget32(a, i) >> 31) << i;
    return r;
}

static inline void xr_vpbroadcastb(vec256 *d, uint8_t x, int lanes) {
    for (int i = 0; i < lanes; i++) d->b[i] = x;
}

static inline void xr_vpbroadcastd(vec256 *d, uint32_t x, int lanes) {
    for (int i = 0; i < lanes; i++) xr_vput32(d, i, x);
}

static inline void xr_vpsignb(vec256 *d, const vec256 *a, const vec256 *b, int bytes) {
    for (int i = 0; i < bytes; i++) {
        int s = (int)(int8_t)b->b[i];
        int v = (int)(int8_t)a->b[i];
        int r = (s > 0) ? v : (s < 0 ? -v : 0);
        d->b[i] = (uint8_t)r;
    }
}

static inline void xr_vshufpd(vec256 *d, const vec256 *a, const vec256 *b,
                              int imm, int qwords) {
    for (int q = 0; q < qwords; q += 2) {
        uint64_t a0 = xr_vget64(a, q + 0), a1 = xr_vget64(a, q + 1);
        uint64_t b0 = xr_vget64(b, q + 0), b1 = xr_vget64(b, q + 1);
        xr_vput64(d, q + 0, (imm & 1) ? a1 : a0);
        xr_vput64(d, q + 1, (imm & 2) ? b1 : b0);
    }
}

static inline void xr_vinsertps(vec256 *d, const vec256 *a, const vec256 *b,
                                int imm) {
    int zmask = imm & 0xf;
    int cs = (imm >> 4) & 3;
    int cd = (imm >> 6) & 3;
    uint32_t val = xr_vget32(b, cs);
    for (int i = 0; i < 4; i++) {
        uint32_t r;
        if ((zmask >> i) & 1) r = 0;
        else if (i == cd) r = val;
        else r = xr_vget32(a, i);
        xr_vput32(d, i, r);
    }
    for (int i = 16; i < 32; i++) d->b[i] = a->b[i];
}

static inline void xr_vpcmpeqb(vec256 *d, const vec256 *a, const vec256 *b,
                               int bytes) {
    for (int i = 0; i < bytes; i++)
        d->b[i] = (a->b[i] == b->b[i]) ? 0xff : 0x00;
}

static inline void xr_vpcmpeqd(vec256 *d, const vec256 *a, const vec256 *b,
                               int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput32(d, i, (xr_vget32(a, i) == xr_vget32(b, i)) ? 0xffffffffu : 0u);
}

static inline void xr_vpsrad(vec256 *d, const vec256 *a, uint64_t count,
                             int lanes) {
    int sh = (count > 31) ? 31 : (int)count;
    for (int i = 0; i < lanes; i++)
        xr_vput32(d, i, (uint32_t)((int32_t)xr_vget32(a, i) >> sh));
}

static inline void xr_vpunpckhwd(vec256 *d, const vec256 *a, const vec256 *b,
                                 int bytes) {
    for (int base = 0; base < bytes; base += 16) {
        const uint16_t *aw = (const uint16_t *)(a->b + base);
        const uint16_t *bw = (const uint16_t *)(b->b + base);
        uint16_t *dw = (uint16_t *)(d->b + base);
        for (int j = 0; j < 4; j++) {
            dw[2 * j] = aw[4 + j];
            dw[2 * j + 1] = bw[4 + j];
        }
    }
}

static inline void xr_vpunpcklwd(vec256 *d, const vec256 *a, const vec256 *b,
                                 int bytes) {
    for (int base = 0; base < bytes; base += 16) {
        const uint16_t *aw = (const uint16_t *)(a->b + base);
        const uint16_t *bw = (const uint16_t *)(b->b + base);
        uint16_t *dw = (uint16_t *)(d->b + base);
        for (int j = 0; j < 4; j++) {
            dw[2 * j] = aw[j];
            dw[2 * j + 1] = bw[j];
        }
    }
}

static inline void xr_vmovlps(vec256 *d, const vec256 *a, const vec256 *b) {
    for (int i = 0; i < 8; i++) d->b[i] = b->b[i];
    for (int i = 8; i < 16; i++) d->b[i] = a->b[i];
}

static inline void xr_vmovhps(vec256 *d, const vec256 *a, const vec256 *b) {
    for (int i = 0; i < 8; i++) d->b[i] = a->b[i];
    for (int i = 8; i < 16; i++) d->b[i] = b->b[i];
}

/* ---- AVX2 / scalar-double helpers used by CRT dispatch ---------------- */

static inline void xr_vpbroadcastq(vec256 *d, uint64_t x, int lanes) {
    for (int i = 0; i < lanes; i++) xr_vput64(d, i, x);
}

static inline void xr_vpmovsxbq(vec256 *d, const vec256 *s, int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput64(d, i, (uint64_t)(int64_t)(int8_t)s->b[i]);
}

static inline void xr_vpmovzxwd(vec256 *d, const vec256 *s, int lanes) {
    for (int i = 0; i < lanes; i++) {
        uint16_t w = (uint16_t)(s->b[2*i] | ((uint16_t)s->b[2*i+1] << 8));
        xr_vput32(d, i, (uint32_t)w);
    }
}

static inline void xr_vpcmpgtq(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int i = 0; i < lanes; i++) {
        int64_t x = (int64_t)xr_vget64(a, i), y = (int64_t)xr_vget64(b, i);
        xr_vput64(d, i, x > y ? ~0ULL : 0ULL);
    }
}

static inline void xr_vextract128(vec256 *d, const vec256 *s, int hi) {
    for (int i = 0; i < 16; i++) d->b[i] = s->b[(hi ? 16 : 0) + i];
}

static inline void xr_vpshufd(vec256 *d, const vec256 *s, int imm, int lanes) {
    for (int base = 0; base + 4 <= lanes; base += 4) {
        for (int j = 0; j < 4; j++)
            xr_vput32(d, base + j, xr_vget32(s, base + ((imm >> (2 * j)) & 3)));
    }
}

static inline void xr_vpslld(vec256 *d, const vec256 *s, uint64_t cnt, int lanes) {
    unsigned n = (unsigned)(cnt & 0xff);
    for (int i = 0; i < lanes; i++)
        xr_vput32(d, i, n >= 32 ? 0u : (uint32_t)(xr_vget32(s, i) << n));
}

static inline void xr_vpsllvd(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int i = 0; i < lanes; i++) {
        unsigned n = xr_vget32(b, i) & 0xff;
        xr_vput32(d, i, n >= 32 ? 0u : (uint32_t)(xr_vget32(a, i) << n));
    }
}

static inline void xr_vpermq(vec256 *d, const vec256 *s, int imm, int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput64(d, i, xr_vget64(s, (imm >> (2 * i)) & 3));
}

static inline void xr_vpmaskmovd_load(vec256 *d, const vec256 *mask,
                                      const vec256 *s, int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput32(d, i, (xr_vget32(mask, i) & 0x80000000u) ? xr_vget32(s, i) : 0u);
}

static inline void xr_vpmaskmovd_store_mem(cpu_t *c, uint64_t a, const vec256 *mask,
                                           const vec256 *s, int lanes) {
    for (int i = 0; i < lanes; i++)
        if (xr_vget32(mask, i) & 0x80000000u)
            xr_wr(c, a + 4u * (uint32_t)i, xr_vget32(s, i), 4);
}

/* ---- batch: extends, packs, unpacks, broadcasts, masked moves ---------- */

static inline uint16_t xr_vget16(const vec256 *v, int i) {
    return (uint16_t)(v->b[2 * i] | ((uint16_t)v->b[2 * i + 1] << 8));
}
static inline void xr_vput16(vec256 *v, int i, uint16_t x) {
    v->b[2 * i] = (uint8_t)x;
    v->b[2 * i + 1] = (uint8_t)(x >> 8);
}

static inline void xr_vpunpckldq(vec256 *d, const vec256 *a, const vec256 *b,
                                 int dwords) {
    for (int l = 0; l + 3 < dwords; l += 4) {
        uint32_t a0 = xr_vget32(a, l), a1 = xr_vget32(a, l + 1);
        uint32_t b0 = xr_vget32(b, l), b1 = xr_vget32(b, l + 1);
        xr_vput32(d, l + 0, a0); xr_vput32(d, l + 1, b0);
        xr_vput32(d, l + 2, a1); xr_vput32(d, l + 3, b1);
    }
}
static inline void xr_vpunpckhdq(vec256 *d, const vec256 *a, const vec256 *b,
                                 int dwords) {
    for (int l = 0; l + 3 < dwords; l += 4) {
        uint32_t a2 = xr_vget32(a, l + 2), a3 = xr_vget32(a, l + 3);
        uint32_t b2 = xr_vget32(b, l + 2), b3 = xr_vget32(b, l + 3);
        xr_vput32(d, l + 0, a2); xr_vput32(d, l + 1, b2);
        xr_vput32(d, l + 2, a3); xr_vput32(d, l + 3, b3);
    }
}

static inline void xr_vpmovzxbd(vec256 *d, const vec256 *s, int lanes) {
    for (int i = 0; i < lanes; i++) xr_vput32(d, i, (uint32_t)s->b[i]);
}
static inline void xr_vpmovsxbd(vec256 *d, const vec256 *s, int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput32(d, i, (uint32_t)(int32_t)(int8_t)s->b[i]);
}
static inline void xr_vpmovsxwd(vec256 *d, const vec256 *s, int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput32(d, i, (uint32_t)(int32_t)(int16_t)xr_vget16(s, i));
}
static inline void xr_vpmovzxdq(vec256 *d, const vec256 *s, int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput64(d, i, (uint64_t)xr_vget32(s, i));
}
static inline void xr_vpmovsxdq(vec256 *d, const vec256 *s, int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput64(d, i, (uint64_t)(int64_t)(int32_t)xr_vget32(s, i));
}

/* packsswb/packuswb: per 128-bit lane, 8 words from a then 8 from b. */
static inline void xr_vpacksswb(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int l = 0; l + 3 < lanes; l += 4) {
        uint8_t t[16];
        for (int i = 0; i < 8; i++) {
            int32_t x = (int32_t)(int16_t)xr_vget16(a, 8 * (l / 4) + i);
            if (x > 127) x = 127;
            if (x < -128) x = -128;
            t[i] = (uint8_t)(int8_t)x;
        }
        for (int i = 0; i < 8; i++) {
            int32_t x = (int32_t)(int16_t)xr_vget16(b, 8 * (l / 4) + i);
            if (x > 127) x = 127;
            if (x < -128) x = -128;
            t[8 + i] = (uint8_t)(int8_t)x;
        }
        for (int i = 0; i < 16; i++) d->b[16 * (l / 4) + i] = t[i];
    }
}
static inline void xr_vpackuswb(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int l = 0; l + 3 < lanes; l += 4) {
        uint8_t t[16];
        for (int i = 0; i < 8; i++) {
            int32_t x = (int32_t)(int16_t)xr_vget16(a, 8 * (l / 4) + i);
            if (x < 0) x = 0;
            if (x > 255) x = 255;
            t[i] = (uint8_t)x;
        }
        for (int i = 0; i < 8; i++) {
            int32_t x = (int32_t)(int16_t)xr_vget16(b, 8 * (l / 4) + i);
            if (x < 0) x = 0;
            if (x > 255) x = 255;
            t[8 + i] = (uint8_t)x;
        }
        for (int i = 0; i < 16; i++) d->b[16 * (l / 4) + i] = t[i];
    }
}

static inline void xr_vbroadcastw(vec256 *d, uint16_t x, int words) {
    for (int i = 0; i < words; i++) xr_vput16(d, i, x);
}
static inline void xr_vbroadcast128(vec256 *d, const vec256 *s) {
    for (int i = 0; i < 16; i++) { d->b[i] = s->b[i]; d->b[16 + i] = s->b[i]; }
}

static inline void xr_vhsubps(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int base = 0; base + 3 < lanes; base += 4) {
        xr_u32f a0, a1, a2, a3, b0, b1, b2, b3, z;
        a0.u = xr_vget32(a, base + 0); a1.u = xr_vget32(a, base + 1);
        a2.u = xr_vget32(a, base + 2); a3.u = xr_vget32(a, base + 3);
        b0.u = xr_vget32(b, base + 0); b1.u = xr_vget32(b, base + 1);
        b2.u = xr_vget32(b, base + 2); b3.u = xr_vget32(b, base + 3);
        z.f = a0.f - a1.f; xr_vput32(d, base + 0, z.u);
        z.f = a2.f - a3.f; xr_vput32(d, base + 1, z.u);
        z.f = b0.f - b1.f; xr_vput32(d, base + 2, z.u);
        z.f = b2.f - b3.f; xr_vput32(d, base + 3, z.u);
    }
}

static inline void xr_vpmaskmovq_load(vec256 *d, const vec256 *mask,
                                      const vec256 *s, int qwords) {
    for (int i = 0; i < qwords; i++)
        xr_vput64(d, i, (xr_vget64(mask, i) >> 63) ? xr_vget64(s, i) : 0ULL);
}
static inline void xr_vpmaskmovq_store_mem(cpu_t *c, uint64_t a, const vec256 *mask,
                                           const vec256 *s, int qwords) {
    for (int i = 0; i < qwords; i++)
        if (xr_vget64(mask, i) >> 63)
            xr_wr(c, a + 8u * (uint32_t)i, xr_vget64(s, i), 8);
}

/* min/max on words, dwords or qwords; one helper for the whole family. */
static inline void xr_vpminmax(vec256 *d, const vec256 *a, const vec256 *b,
                               int lanes, int esz, int ismax, int sgn) {
    for (int i = 0; i < lanes; i++) {
        uint64_t x, y;
        if (esz == 1) { x = a->b[i]; y = b->b[i]; }
        else if (esz == 2) { x = xr_vget16(a, i); y = xr_vget16(b, i); }
        else if (esz == 4) { x = xr_vget32(a, i); y = xr_vget32(b, i); }
        else { x = xr_vget64(a, i); y = xr_vget64(b, i); }
        int take_x;
        if (sgn) {
            int64_t sx, sy;
            if (esz == 1) { sx = (int8_t)x; sy = (int8_t)y; }
            else if (esz == 2) { sx = (int16_t)x; sy = (int16_t)y; }
            else if (esz == 4) { sx = (int32_t)x; sy = (int32_t)y; }
            else { sx = (int64_t)x; sy = (int64_t)y; }
            take_x = ismax ? (sx > sy) : (sx < sy);
        } else {
            take_x = ismax ? (x > y) : (x < y);
        }
        uint64_t r = take_x ? x : y;
        if (esz == 1) d->b[i] = (uint8_t)r;
        else if (esz == 2) xr_vput16(d, i, (uint16_t)r);
        else if (esz == 4) xr_vput32(d, i, (uint32_t)r);
        else xr_vput64(d, i, r);
    }
}

static inline void xr_vpsadbw(vec256 *d, const vec256 *a, const vec256 *b, int qwords) {
    for (int i = 0; i < qwords; i++) {
        uint32_t s = 0;
        for (int j = 0; j < 8; j++) {
            int x = (int)a->b[8 * i + j] - (int)b->b[8 * i + j];
            s += (uint32_t)(x < 0 ? -x : x);
        }
        xr_vput64(d, i, s);
    }
}

static inline void xr_vpsrldq(vec256 *d, const vec256 *s, unsigned cnt) {
    for (int i = 0; i < 16; i++)
        d->b[i] = (cnt >= 16 || i + (int)cnt >= 16) ? 0 : s->b[i + cnt];
    for (int i = 0; i < 16; i++)
        d->b[16 + i] = (cnt >= 16 || i + (int)cnt >= 16) ? 0 : s->b[16 + i + cnt];
}

static inline void xr_vpermd(vec256 *d, const vec256 *idx, const vec256 *s, int lanes) {
    uint32_t t[8];
    for (int i = 0; i < lanes; i++)
        t[i] = xr_vget32(s, (int)(xr_vget32(idx, i) & 7u));
    for (int i = 0; i < lanes; i++) xr_vput32(d, i, t[i]);
}
static inline void xr_vpermps(vec256 *d, const vec256 *idx, const vec256 *s, int lanes) {
    xr_vpermd(d, idx, s, lanes);
}
static inline void xr_vpermpd(vec256 *d, const vec256 *s, int imm, int qwords) {
    uint64_t t[4];
    for (int i = 0; i < qwords; i++) t[i] = xr_vget64(s, (imm >> (2 * i)) & 3);
    for (int i = 0; i < qwords; i++) xr_vput64(d, i, t[i]);
}

static inline void xr_vblendpd(vec256 *d, const vec256 *a, const vec256 *b,
                               int imm, int qwords) {
    for (int i = 0; i < qwords; i++)
        xr_vput64(d, i, (imm >> i) & 1 ? xr_vget64(b, i) : xr_vget64(a, i));
}
static inline void xr_vblendvpd(vec256 *d, const vec256 *a, const vec256 *b,
                                const vec256 *mask, int qwords) {
    for (int i = 0; i < qwords; i++)
        xr_vput64(d, i, (xr_vget64(mask, i) >> 63) ? xr_vget64(b, i) : xr_vget64(a, i));
}

/* ---- scaled extends ---------------------------------------------------- */

static inline void xr_vpmovzxbw(vec256 *d, const vec256 *s, int words) {
    for (int i = 0; i < words; i++) xr_vput16(d, i, (uint16_t)s->b[i]);
}
static inline void xr_vpmovsxbw(vec256 *d, const vec256 *s, int words) {
    for (int i = 0; i < words; i++)
        xr_vput16(d, i, (uint16_t)(int16_t)(int8_t)s->b[i]);
}
static inline void xr_vpmovzxwq(vec256 *d, const vec256 *s, int qwords) {
    for (int i = 0; i < qwords; i++) xr_vput64(d, i, (uint64_t)xr_vget16(s, i));
}
static inline void xr_vpmovsxwq(vec256 *d, const vec256 *s, int qwords) {
    for (int i = 0; i < qwords; i++)
        xr_vput64(d, i, (uint64_t)(int64_t)(int16_t)xr_vget16(s, i));
}

static inline void xr_vbroadcastsd(vec256 *d, const vec256 *s, int qwords) {
    uint64_t x = xr_vget64(s, 0);
    for (int i = 0; i < qwords; i++) xr_vput64(d, i, x);
}

/* ---- integer multiply / madd ------------------------------------------- */

static inline void xr_vpmulld(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput32(d, i, xr_vget32(a, i) * xr_vget32(b, i));
}
static inline void xr_vpmullw(vec256 *d, const vec256 *a, const vec256 *b, int words) {
    for (int i = 0; i < words; i++)
        xr_vput16(d, i, (uint16_t)(xr_vget16(a, i) * xr_vget16(b, i)));
}
static inline void xr_vpmuludq(vec256 *d, const vec256 *a, const vec256 *b, int qwords) {
    /* per 128-bit lane: 32x32->64 of elements 0 and 2 */
    for (int l = 0; l < qwords; l += 2) {
        int base = (l / 2) * 4;
        xr_vput64(d, l, (uint64_t)xr_vget32(a, base) * xr_vget32(b, base));
        xr_vput64(d, l + 1, (uint64_t)xr_vget32(a, base + 2) * xr_vget32(b, base + 2));
    }
}
static inline void xr_vpmaddwd(vec256 *d, const vec256 *a, const vec256 *b, int dwords) {
    for (int i = 0; i < dwords; i++) {
        int32_t s0 = (int32_t)(int16_t)xr_vget16(a, 2 * i) *
                     (int32_t)(int16_t)xr_vget16(b, 2 * i);
        int32_t s1 = (int32_t)(int16_t)xr_vget16(a, 2 * i + 1) *
                     (int32_t)(int16_t)xr_vget16(b, 2 * i + 1);
        xr_vput32(d, i, (uint32_t)(s0 + s1));
    }
}
static inline void xr_vpackusdw(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int l = 0; l + 3 < lanes; l += 4) {
        for (int i = 0; i < 4; i++) {
            int32_t x = (int32_t)xr_vget32(a, l + i);
            if (x < 0) x = 0;
            if (x > 65535) x = 65535;
            xr_vput16(d, 2 * l + i, (uint16_t)x);
        }
        for (int i = 0; i < 4; i++) {
            int32_t x = (int32_t)xr_vget32(b, l + i);
            if (x < 0) x = 0;
            if (x > 65535) x = 65535;
            xr_vput16(d, 2 * l + 4 + i, (uint16_t)x);
        }
    }
}

/* ---- variable per-element shifts (vpsllv, vpsrlv, vpsrav) --------------- */

static inline void xr_vshiftv(vec256 *d, const vec256 *s, const vec256 *cnt,
                              int lanes, int esz, int mode) {
    int bits = 8 * esz;
    uint64_t m = (esz >= 8) ? ~(uint64_t)0 : ((UINT64_C(1) << bits) - 1);
    for (int i = 0; i < lanes; i++) {
        uint64_t x = xr_vld(s, i * esz, esz), c = xr_vld(cnt, i * esz, esz), r;
        unsigned k = (unsigned)(c & (uint64_t)(bits - 1));
        if (mode == 0) r = (x << k) & m;
        else if (mode == 1) r = x >> k;
        else r = (uint64_t)(xr_sext(x, esz) >> k) & m;
        xr_vst(d, i * esz, esz, r);
    }
}

/* ---- packed double arithmetic ------------------------------------------ */

static inline void xr_vaddpd(vec256 *d, const vec256 *a, const vec256 *b, int q) {
    for (int i = 0; i < q; i++) {
        xr_u64d x, y, z;
        x.u = xr_vget64(a, i); y.u = xr_vget64(b, i); z.d = x.d + y.d;
        xr_vput64(d, i, z.u);
    }
}
static inline void xr_vsubpd(vec256 *d, const vec256 *a, const vec256 *b, int q) {
    for (int i = 0; i < q; i++) {
        xr_u64d x, y, z;
        x.u = xr_vget64(a, i); y.u = xr_vget64(b, i); z.d = x.d - y.d;
        xr_vput64(d, i, z.u);
    }
}
static inline void xr_vmulpd(vec256 *d, const vec256 *a, const vec256 *b, int q) {
    for (int i = 0; i < q; i++) {
        xr_u64d x, y, z;
        x.u = xr_vget64(a, i); y.u = xr_vget64(b, i); z.d = x.d * y.d;
        xr_vput64(d, i, z.u);
    }
}
static inline void xr_vdivpd(vec256 *d, const vec256 *a, const vec256 *b, int q) {
    for (int i = 0; i < q; i++) {
        xr_u64d x, y, z;
        x.u = xr_vget64(a, i); y.u = xr_vget64(b, i); z.d = x.d / y.d;
        xr_vput64(d, i, z.u);
    }
}
static inline void xr_vminmaxpd(vec256 *d, const vec256 *a, const vec256 *b,
                                int q, int ismax) {
    for (int i = 0; i < q; i++) {
        xr_u64d x, y; x.u = xr_vget64(a, i); y.u = xr_vget64(b, i);
        /* x86 MIN/MAX: second operand wins when either is NaN or equal.
         * The float helpers here already use the same rule, keep it. */
        int take_x = ismax ? (x.d > y.d) : (x.d < y.d);
        xr_vput64(d, i, take_x ? x.u : y.u);
    }
}
static inline void xr_vsqrtpd(vec256 *d, const vec256 *s, int q) {
    for (int i = 0; i < q; i++) {
        xr_u64d x; x.u = xr_vget64(s, i);
        x.d = __builtin_sqrt(x.d);
        xr_vput64(d, i, x.u);
    }
}

/* scalar double, preserving the upper lanes from a */
static inline void xr_vmaxsd(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_vcopy(d, a);
    xr_u64d x, y; x.u = xr_vget64(a, 0); y.u = xr_vget64(b, 0);
    xr_vput64(d, 0, (x.d > y.d) ? x.u : y.u);
}
static inline void xr_vminsd(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_vcopy(d, a);
    xr_u64d x, y; x.u = xr_vget64(a, 0); y.u = xr_vget64(b, 0);
    xr_vput64(d, 0, (x.d < y.d) ? x.u : y.u);
}
static inline void xr_vsqrtsd(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_vcopy(d, a);
    xr_u64d x; x.u = xr_vget64(b, 0);
    x.d = __builtin_sqrt(x.d);
    xr_vput64(d, 0, x.u);
}
static inline void xr_vcmpsd(vec256 *d, const vec256 *a, const vec256 *b, int pred) {
    xr_u64d x, y; x.u = xr_vget64(a, 0); y.u = xr_vget64(b, 0);
    int r = xr_cmp_pred_d(x.d, y.d, pred);
    xr_vcopy(d, a);
    xr_vput64(d, 0, r ? ~(uint64_t)0 : 0);
}

/* ---- double <-> single conversions ------------------------------------- */

static inline void xr_vcvtpd2ps(vec256 *d, const vec256 *s, int q) {
    for (int i = 0; i < q; i++) {
        xr_u64d x; xr_u32f y;
        x.u = xr_vget64(s, i); y.f = (float)x.d;
        xr_vput32(d, i, y.u);
    }
}
static inline void xr_vcvtps2pd(vec256 *d, const vec256 *s, int q) {
    for (int i = 0; i < q; i++) {
        xr_u32f x; xr_u64d y;
        x.u = xr_vget32(s, i); y.d = (double)x.f;
        xr_vput64(d, i, y.u);
    }
}
static inline void xr_vcvtdq2pd(vec256 *d, const vec256 *s, int q) {
    for (int i = 0; i < q; i++) {
        xr_u64d y; y.d = (double)(int32_t)xr_vget32(s, i);
        xr_vput64(d, i, y.u);
    }
}
static inline void xr_vcvtpd2dq(vec256 *d, const vec256 *s, int q, int trunc) {
    for (int i = 0; i < q; i++) {
        xr_u64d x; x.u = xr_vget64(s, i);
        int32_t v = trunc ? (int32_t)__builtin_trunc(x.d)
                          : (int32_t)__builtin_rint(x.d);
        xr_vput32(d, i, (uint32_t)v);
    }
}

/* ---- lane permutes / blends on doubles --------------------------------- */

static inline void xr_vpermilpd(vec256 *d, const vec256 *s, int imm, int q) {
    for (int l = 0; l + 1 < q; l += 2) {
        uint64_t x = xr_vget64(s, l + ((imm >> l) & 1));
        uint64_t y = xr_vget64(s, l + ((imm >> (l + 1)) & 1));
        xr_vput64(d, l, x);
        xr_vput64(d, l + 1, y);
    }
}
static inline void xr_vperm2f128(vec256 *d, const vec256 *a, const vec256 *b, int imm) {
    /* sources: 0=a.lo 1=a.hi 2=b.lo 3=b.hi */
    const uint8_t *src[4] = { a->b, a->b + 16, b->b, b->b + 16 };
    int lo = imm & 3, hi = (imm >> 4) & 3;
    uint8_t t[32];
    if (imm & 8) for (int i = 0; i < 16; i++) t[i] = 0;
    else for (int i = 0; i < 16; i++) t[i] = src[lo][i];
    if (imm & 0x80) for (int i = 0; i < 16; i++) t[16 + i] = 0;
    else for (int i = 0; i < 16; i++) t[16 + i] = src[hi][i];
    for (int i = 0; i < 32; i++) d->b[i] = t[i];
}
static inline void xr_vpblendw(vec256 *d, const vec256 *a, const vec256 *b,
                               int imm, int words) {
    for (int i = 0; i < words; i++)
        xr_vput16(d, i, ((imm >> (i & 7)) & 1) ? xr_vget16(b, i) : xr_vget16(a, i));
}
static inline void xr_vpblendvb(vec256 *d, const vec256 *a, const vec256 *b,
                                const vec256 *mask, int bytes) {
    for (int i = 0; i < bytes; i++)
        d->b[i] = (mask->b[i] & 0x80) ? b->b[i] : a->b[i];
}

/* ---- FMA on doubles (packed and scalar) -------------------------------- */

/* Same fused primitives as floats; see xr_fma_f above for why these are not
 * NEON-vectorised. */
#define XR_FMA_PD_BODY(fn)                                                     \
    for (int i = 0; i < q; i++) {                                              \
        xr_u64d x, y, o, z;                                                    \
        x.u = xr_vget64(a, i); y.u = xr_vget64(b, i); o.u = xr_vget64(d, i);   \
        if (order == 132)      z.d = fn(o.d, y.d, x.d);                        \
        else if (order == 213) z.d = fn(x.d, o.d, y.d);                        \
        else                   z.d = fn(x.d, y.d, o.d);                        \
        xr_vput64(d, i, z.u);                                                  \
    }

static inline void xr_vfma_pd(vec256 *d, const vec256 *a, const vec256 *b,
                              int q, int order) {
    XR_FMA_PD_BODY(xr_fma_d)
}
static inline void xr_vfms_pd(vec256 *d, const vec256 *a, const vec256 *b,
                              int q, int order) {
    XR_FMA_PD_BODY(xr_fms_d)
}
static inline void xr_vfnma_pd(vec256 *d, const vec256 *a, const vec256 *b,
                               int q, int order) {
    XR_FMA_PD_BODY(xr_fnma_d)
}
static inline void xr_vfnms_pd(vec256 *d, const vec256 *a, const vec256 *b,
                               int q, int order) {
    XR_FMA_PD_BODY(xr_fnms_d)
}
#undef XR_FMA_PD_BODY

#define XR_FMA_SD_BODY(fn)                                                     \
    xr_u64d x, y, o, z;                                                        \
    x.u = xr_vget64(a, 0); y.u = xr_vget64(b, 0); o.u = xr_vget64(d, 0);       \
    if (order == 132)      z.d = fn(o.d, y.d, x.d);                            \
    else if (order == 213) z.d = fn(x.d, o.d, y.d);                            \
    else                   z.d = fn(x.d, y.d, o.d);                            \
    xr_vput64(d, 0, z.u);                                                      \
    for (int i = 8; i < 16; i++) d->b[i] = a->b[i];

static inline void xr_vfma_sd(vec256 *d, const vec256 *a, const vec256 *b, int order) {
    XR_FMA_SD_BODY(xr_fma_d)
}
static inline void xr_vfms_sd(vec256 *d, const vec256 *a, const vec256 *b, int order) {
    XR_FMA_SD_BODY(xr_fms_d)
}
static inline void xr_vfnma_sd(vec256 *d, const vec256 *a, const vec256 *b, int order) {
    XR_FMA_SD_BODY(xr_fnma_d)
}
static inline void xr_vfnms_sd(vec256 *d, const vec256 *a, const vec256 *b, int order) {
    XR_FMA_SD_BODY(xr_fnms_d)
}
#undef XR_FMA_SD_BODY

/* ---- misc moves / hadd for the same batch ------------------------------ */

static inline void xr_vpslldq(vec256 *d, const vec256 *s, unsigned n) {
    for (int lane = 0; lane < 2; lane++) {
        const uint8_t *p = s->b + 16 * lane;
        uint8_t *q = d->b + 16 * lane;
        for (int i = 0; i < 16; i++) q[i] = (i >= (int)n) ? p[i - n] : 0;
    }
}
static inline void xr_vmovlpd(vec256 *d, const vec256 *a, const vec256 *b) {
    uint64_t lo = xr_vget64(b, 0), hi = xr_vget64(a, 1);
    xr_vput64(d, 0, lo);
    xr_vput64(d, 1, hi);
}
static inline void xr_vmovhpd(vec256 *d, const vec256 *a, const vec256 *b) {
    uint64_t lo = xr_vget64(a, 0), hi = xr_vget64(b, 0);
    xr_vput64(d, 0, lo);
    xr_vput64(d, 1, hi);
}
static inline void xr_vpermilpdv(vec256 *d, const vec256 *s, const vec256 *c, int q) {
    uint64_t t[4];
    for (int i = 0; i < q && i < 4; i++) {
        int k = (int)(xr_vget64(c, i) & 1);
        t[i] = xr_vget64(s, i + k);
    }
    for (int i = 0; i < q && i < 4; i++) xr_vput64(d, i, t[i]);
}
static inline void xr_vphaddd(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int l = 0; l + 3 < lanes; l += 4) {
        uint32_t x0 = xr_vget32(a, l), x1 = xr_vget32(a, l + 1);
        uint32_t x2 = xr_vget32(a, l + 2), x3 = xr_vget32(a, l + 3);
        uint32_t y0 = xr_vget32(b, l), y1 = xr_vget32(b, l + 1);
        uint32_t y2 = xr_vget32(b, l + 2), y3 = xr_vget32(b, l + 3);
        xr_vput32(d, l, x0 + x1);
        xr_vput32(d, l + 1, x2 + x3);
        xr_vput32(d, l + 2, y0 + y1);
        xr_vput32(d, l + 3, y2 + y3);
    }
}
/* HADDPD: per 128-bit lane the two results are {a0+a1, b0+b1}, so a 256-bit
 * register holds {a0+a1, b0+b1, a2+a3, b2+a3... }.  Same qword/dword
 * asymmetry as HSUBPD.  Verified in build/vectest/haddpd.c:
 * a={1,2,4,8} b={16,32,64,128} -> {3, 48, 12, 192}. */
static inline void xr_vhaddpd(vec256 *d, const vec256 *a, const vec256 *b, int qwords) {
    for (int l = 0; l + 1 < qwords; l += 2) {
        xr_u64d a0, a1, b0, b1, z;
        a0.u = xr_vget64(a, l); a1.u = xr_vget64(a, l + 1);
        b0.u = xr_vget64(b, l); b1.u = xr_vget64(b, l + 1);
        z.d = a0.d + a1.d; xr_vput64(d, l, z.u);
        z.d = b0.d + b1.d; xr_vput64(d, l + 1, z.u);
    }
}
static inline void xr_vpcmpeqw(vec256 *d, const vec256 *a, const vec256 *b, int words) {
    for (int i = 0; i < words; i++)
        xr_vput16(d, i, xr_vget16(a, i) == xr_vget16(b, i) ? 0xffffu : 0u);
}
static inline void xr_vcvtps2dq(vec256 *d, const vec256 *s, int lanes) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x; x.u = xr_vget32(s, i);
        uint32_t r;
        if (!(x.f == x.f) || x.f >= 2147483648.0f || x.f < -2147483648.0f)
            r = 0x80000000u;
        else
            r = (uint32_t)(int32_t)__builtin_rint(x.f);
        xr_vput32(d, i, r);
    }
}

static inline void xr_vroundpd(vec256 *d, const vec256 *a, int mode, int qwords) {
    for (int i = 0; i < qwords; i++) {
        xr_u64d x; x.u = xr_vget64(a, i);
        x.d = xr_round_scalar(x.d, mode);
        xr_vput64(d, i, x.u);
    }
}
static inline uint32_t xr_vmovmskpd(const vec256 *a, int qwords) {
    uint32_t r = 0;
    for (int i = 0; i < qwords; i++)
        r |= (uint32_t)((xr_vget64(a, i) >> 63) & 1) << i;
    return r;
}
static inline void xr_vroundsd(vec256 *d, const vec256 *a, const vec256 *b, int mode) {
    xr_u64d x; x.u = xr_vget64(b, 0);
    x.d = xr_round_scalar(x.d, mode);
    xr_vcopy(d, a);
    xr_vput64(d, 0, x.u);
}

static inline void xr_vsqrtps(vec256 *d, const vec256 *s, int lanes) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x;
        x.u = xr_vget32(s, i);
        x.f = __builtin_sqrtf(x.f);
        xr_vput32(d, i, x.u);
    }
}

/* PMOVZXBQ: low bytes of the source widen to qwords.  With d==src the 8-byte
 * store at index 0 destroys the bytes index 1..3 read, so stage first. */
static inline void xr_vpmovzxbq(vec256 *d, const vec256 *s, int qwords) {
    vec256 t;
    for (int i = 0; i < 32; i++) t.b[i] = 0;
    for (int i = 0; i < qwords; i++) xr_vput64(&t, i, (uint64_t)s->b[i]);
    *d = t;
}

/* ---- integer helpers for the same batch -------------------------------- */

static inline uint64_t xr_rorx(uint64_t v, unsigned cnt, int sz) {
    unsigned bits = (unsigned)(sz * 8);
    unsigned n = cnt % bits;
    uint64_t m = xr_mask(sz);
    v &= m;
    if (!n) return v;
    return ((v >> n) | (v << (bits - n))) & m;
}

static inline uint64_t xr_shld(uint64_t dst, uint64_t src, unsigned cnt, int sz) {
    unsigned bits = (unsigned)(sz * 8);
    unsigned n = cnt % bits;
    uint64_t m = xr_mask(sz);
    if (!n) return dst & m;
    return ((dst << n) | (src >> (bits - n))) & m;
}
static inline uint64_t xr_shrd(uint64_t dst, uint64_t src, unsigned cnt, int sz) {
    unsigned bits = (unsigned)(sz * 8);
    unsigned n = cnt % bits;
    uint64_t m = xr_mask(sz);
    if (!n) return dst & m;
    return ((dst >> n) | (src << (bits - n))) & m;
}

static inline uint64_t xr_bswap_sz(uint64_t v, int sz) {
    if (sz == 2) return ((v & 0xffu) << 8) | ((v >> 8) & 0xffu);
    if (sz == 4) return __builtin_bswap32((uint32_t)v);
    if (sz == 8) return __builtin_bswap64(v);
    return v & 0xffu;
}

static inline void xr_mul_u(cpu_t *c, uint64_t src, int sz) {
    uint64_t m = xr_mask(sz);
    if (sz == 8) {
        unsigned __int128 p = (unsigned __int128)(c->r[0] & m) * (src & m);
        c->r[0] = (uint64_t)p;
        c->r[2] = (uint64_t)(p >> 64);
    } else {
        uint64_t p = (c->r[0] & m) * (src & m);
        c->r[0] = p & m;
        c->r[2] = (p >> (sz * 8)) & m;
    }
}

static inline void xr_cmpxchg16b(cpu_t *c, uint64_t a) {
    uint64_t lo = xr_rd(c, a, 8), hi = xr_rd(c, a + 8, 8);
    if (lo == c->r[0] && hi == c->r[2]) {
        xr_wr(c, a, c->r[3], 8);
        xr_wr(c, a + 8, c->r[1], 8);
        c->zf = 1;
    } else {
        c->r[0] = lo;
        c->r[2] = hi;
        c->zf = 0;
    }
}

/* BSR: index of the highest set bit.  ZF is set when the source is zero and
 * the destination is left undefined by the hardware; we write 0 there. */
static inline void xr_bsr(cpu_t *c, int dst, int dsz, uint64_t v, int sz) {
    uint64_t m = xr_mask(sz);
    v &= m;
    c->zf = (v == 0);
    uint64_t r = 0;
    if (v) {
        unsigned bits = (unsigned)(sz * 8);
        for (unsigned i = bits; i-- > 0;) {
            if ((v >> i) & 1) { r = i; break; }
        }
    }
    xr_set(c, dst, dsz, r);
}

/* String ops.  Only the forward direction is modelled: the runtime carries no
 * DF flag, and the string forms found so far are compiler-generated forward
 * copies/fills.  Revisit if a 'std' shows up in a translated function. */
static inline void xr_stos(cpu_t *c, int sz, int rep) {
    uint64_t v = c->r[0] & xr_mask(sz);
    do {
        xr_wr(c, c->r[7], v, sz);
        c->r[7] += (uint64_t)sz;
        if (!rep) break;
        c->r[1]--;
    } while (c->r[1] != 0);
}
static inline void xr_movs(cpu_t *c, int sz, int rep) {
    do {
        uint64_t v = xr_rd(c, c->r[6], sz);
        xr_wr(c, c->r[7], v, sz);
        c->r[6] += (uint64_t)sz;
        c->r[7] += (uint64_t)sz;
        if (!rep) break;
        c->r[1]--;
    } while (c->r[1] != 0);
}

static inline void xr_vpcmpgtd(vec256 *d, const vec256 *a, const vec256 *b, int lanes) {
    for (int i = 0; i < lanes; i++)
        xr_vput32(d, i, (int32_t)xr_vget32(a, i) > (int32_t)xr_vget32(b, i) ? ~0u : 0u);
}

static inline void xr_vpsllq(vec256 *d, const vec256 *s, uint64_t cnt, int lanes) {
    unsigned n = (unsigned)(cnt & 0xff);
    for (int i = 0; i < lanes; i++)
        xr_vput64(d, i, n >= 64 ? 0ULL : (xr_vget64(s, i) << n));
}

static inline void xr_vaddsd(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_u64d x, y, z;
    xr_vcopy(d, a);
    x.u = xr_vget64(a, 0); y.u = xr_vget64(b, 0); z.d = x.d + y.d;
    xr_vput64(d, 0, z.u);
}
static inline void xr_vsubsd(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_u64d x, y, z;
    xr_vcopy(d, a);
    x.u = xr_vget64(a, 0); y.u = xr_vget64(b, 0); z.d = x.d - y.d;
    xr_vput64(d, 0, z.u);
}
static inline void xr_vmulsd(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_u64d x, y, z;
    xr_vcopy(d, a);
    x.u = xr_vget64(a, 0); y.u = xr_vget64(b, 0); z.d = x.d * y.d;
    xr_vput64(d, 0, z.u);
}
static inline uint64_t xr_cvttsd2si(const vec256 *a, int sz) {
    xr_u64d x; x.u = xr_vget64(a, 0);
    if (sz == 4) return (uint64_t)(int64_t)(int32_t)x.d;
    return (uint64_t)(int64_t)x.d;
}

static inline void xr_vcvtsi2sd(vec256 *d, const vec256 *a, uint64_t v, int sz) {
    xr_vcopy(d, a);
    xr_u64d z;
    z.d = (sz == 8) ? (double)(int64_t)v : (double)(int32_t)(uint32_t)v;
    xr_vput64(d, 0, z.u);
}

static inline void xr_vdivsd(vec256 *d, const vec256 *a, const vec256 *b) {
    xr_u64d x, y, z;
    xr_vcopy(d, a);
    x.u = xr_vget64(a, 0); y.u = xr_vget64(b, 0);
    z.d = x.d / y.d;
    xr_vput64(d, 0, z.u);
}

static inline void xr_vucomisd(cpu_t *c, const vec256 *a, const vec256 *b) {
    xr_u64d x, y; x.u = xr_vget64(a, 0); y.u = xr_vget64(b, 0);
    if (x.d != x.d || y.d != y.d) { c->zf = c->pf = c->cf = 1; c->of = c->sf = c->af = 0; return; }
    c->zf = (uint8_t)(x.d == y.d); c->pf = 0;
    c->cf = (uint8_t)(x.d < y.d); c->of = c->sf = c->af = 0;
}

static inline void xr_cpuid(cpu_t *c) {
    /* Conservative SSE2-only CPU: selects the CRT's baseline paths, which the
     * translator already covers. Leaf 7 is not advertised (no AVX2/BMI). */
    uint32_t leaf = (uint32_t)c->r[0], a = 0, b = 0, cc = 0, d = 0;
    if (leaf == 0) {
        a = 1; b = 0x756e6547u; d = 0x49656e69u; cc = 0x6c65746eu;
    } else if (leaf == 1) {
        a = 0x000306A9u;
        d = (1u << 26) | (1u << 15) | (1u << 8) | (1u << 4) | 1u;
    } else if (leaf == 0x80000000u) {
        a = 0x80000000u;
    }
    c->r[0] = a; c->r[1] = cc; c->r[2] = d; c->r[3] = b;
}

static inline void xr_xgetbv(cpu_t *c) {
    c->r[0] = 3;  /* XCR0: x87 | SSE */
    c->r[2] = 0;
}

static inline void xr_mulx(cpu_t *c, int hi, int lo, uint64_t src) {
    unsigned __int128 p = (unsigned __int128)c->r[2] * (unsigned __int128)src;
    /* Hardware writes dst_lo first, dst_hi last: when both destinations
       alias one register, the high half survives.  Verified on real
       hardware (mulx %rax,%rax,%rax leaves the high 64 bits). */
    xr_set(c, lo, 8, (uint64_t)p);
    xr_set(c, hi, 8, (uint64_t)(p >> 64));
}

static inline void xr_fadc(cpu_t *c, uint64_t a, uint64_t b, int sz, uint64_t r) {
    int bits = 8 * sz;
    uint64_t m = xr_mask(sz);
    uint8_t cin = c->cf;
    a &= m; b &= m; r &= m;
    uint64_t be = (b + cin) & m;
    c->cf = (uint8_t)(r < a || (be < b));
    c->of = (uint8_t)((((a ^ r) & (be ^ r)) >> (bits - 1)) & 1);
    c->af = (uint8_t)(((a ^ be ^ r) & 0x10) != 0);
    c->zf = (uint8_t)(r == 0);
    c->sf = (uint8_t)((r >> (bits - 1)) & 1);
    c->pf = (uint8_t)xr_parity((uint8_t)r);
}

static inline uint64_t xr_rol(cpu_t *c, uint64_t v, unsigned cnt, int sz) {
    int bits = 8 * sz;
    uint64_t m = xr_mask(sz);
    cnt &= (unsigned)(bits - 1);
    v &= m;
    if (!cnt) return v;
    uint64_t r = ((v << cnt) | (v >> (bits - cnt))) & m;
    c->cf = (uint8_t)(r & 1);
    c->of = (uint8_t)(((r >> (bits - 1)) & 1) ^ c->cf);
    c->zf = (uint8_t)(r == 0);
    c->sf = (uint8_t)((r >> (bits - 1)) & 1);
    c->pf = (uint8_t)xr_parity((uint8_t)r);
    c->af = 0;
    return r;
}

static inline uint64_t xr_ror(cpu_t *c, uint64_t v, unsigned cnt, int sz) {
    int bits = 8 * sz;
    uint64_t m = xr_mask(sz);
    cnt &= (unsigned)(bits - 1);
    v &= m;
    if (!cnt) return v;
    uint64_t r = ((v >> cnt) | (v << (bits - cnt))) & m;
    c->cf = (uint8_t)((r >> (bits - 1)) & 1);
    c->of = (uint8_t)(((r >> (bits - 1)) & 1) ^ ((r >> (bits - 2)) & 1));
    c->zf = (uint8_t)(r == 0);
    c->sf = (uint8_t)((r >> (bits - 1)) & 1);
    c->pf = (uint8_t)xr_parity((uint8_t)r);
    c->af = 0;
    return r;
}

/* BMI2 BZHI: src with all bits from index upward cleared. */
static inline uint64_t xr_bzhi(uint64_t src, uint64_t idx, int sz) {
    unsigned n = (unsigned)(idx & 0xff);
    int bits = 8 * sz;
    if (n >= (unsigned)bits) return src & xr_mask(sz);
    return src & ((UINT64_C(1) << n) - 1);
}

/* Packed shift by an immediate or by an xmm count: mode 0 shl, 1 shr, 2 sar. */
static inline void xr_vshift(vec256 *d, const vec256 *a, uint64_t cnt, int n,
                             int esz, int mode) {
    int bits = 8 * esz;
    uint64_t m = esz >= 8 ? ~(uint64_t)0 : ((UINT64_C(1) << bits) - 1);
    unsigned k = (unsigned)(cnt & 0xff);
    for (int i = 0; i < n; i++) {
        uint64_t x = xr_vld(a, i * esz, esz) & m, r;
        if (k >= (unsigned)bits) {
            if (mode == 2) r = (uint64_t)(xr_sext(x, esz) >> (bits - 1)) & m;
            else r = 0;
        } else if (mode == 0) {
            r = (x << k) & m;
        } else if (mode == 1) {
            r = x >> k;
        } else {
            r = (uint64_t)(xr_sext(x, esz) >> k) & m;
        }
        xr_vst(d, i * esz, esz, r);
    }
}

static inline void xr_fsbb(cpu_t *c, uint64_t a, uint64_t b, int sz, uint64_t r) {
    int bits = 8 * sz;
    uint64_t m = xr_mask(sz);
    uint8_t cin = c->cf;
    a &= m; b &= m; r &= m;
    c->cf = (uint8_t)((a < b) || (cin && a == b));
    uint64_t be = (b + cin) & m;
    c->of = (uint8_t)((((a ^ be) & (a ^ r)) >> (bits - 1)) & 1);
    c->af = (uint8_t)(((a ^ be ^ r) & 0x10) != 0);
    c->zf = (uint8_t)(r == 0);
    c->sf = (uint8_t)((r >> (bits - 1)) & 1);
    c->pf = (uint8_t)xr_parity((uint8_t)r);
}

#if XR_HAVE_NEON
static inline void xr_vfnma(vec256 *d, const vec256 *a, const vec256 *b,
                            int lanes, int order) {
    for (int i = 0; i < lanes; i += 4) {
        float32x4_t x = vld1q_f32((const float *)(a->b + 4*i));
        float32x4_t y = vld1q_f32((const float *)(b->b + 4*i));
        float32x4_t o = vld1q_f32((const float *)(d->b + 4*i));
        float32x4_t r;
        if (order == 132)      r = vfmsq_f32(x, o, y);
        else if (order == 213) r = vfmsq_f32(y, x, o);
        else                   r = vfmsq_f32(o, x, y);
        vst1q_f32((float *)(d->b + 4*i), r);
    }
}

static inline void xr_vfnms(vec256 *d, const vec256 *a, const vec256 *b,
                            int lanes, int order) {
    for (int i = 0; i < lanes; i += 4) {
        float32x4_t x = vld1q_f32((const float *)(a->b + 4*i));
        float32x4_t y = vld1q_f32((const float *)(b->b + 4*i));
        float32x4_t o = vld1q_f32((const float *)(d->b + 4*i));
        float32x4_t r;
        if (order == 132)      r = vnegq_f32(vfmaq_f32(x, o, y));
        else if (order == 213) r = vnegq_f32(vfmaq_f32(y, x, o));
        else                   r = vnegq_f32(vfmaq_f32(o, x, y));
        vst1q_f32((float *)(d->b + 4*i), r);
    }
}
#else
static inline void xr_vfnma(vec256 *d, const vec256 *a, const vec256 *b,
                            int lanes, int order) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x, y, z, o;
        x.u = xr_vget32(a, i); y.u = xr_vget32(b, i); o.u = xr_vget32(d, i);
        if (order == 132)      z.f = -(o.f * y.f) + x.f;
        else if (order == 213) z.f = -(x.f * o.f) + y.f;
        else                   z.f = -(x.f * y.f) + o.f;
        xr_vput32(d, i, z.u);
    }
}

static inline void xr_vfnms(vec256 *d, const vec256 *a, const vec256 *b,
                            int lanes, int order) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x, y, z, o;
        x.u = xr_vget32(a, i); y.u = xr_vget32(b, i); o.u = xr_vget32(d, i);
        if (order == 132)      z.f = -(o.f * y.f) - x.f;
        else if (order == 213) z.f = -(x.f * o.f) - y.f;
        else                   z.f = -(x.f * y.f) - o.f;
        xr_vput32(d, i, z.u);
    }
}
#endif

/* BMI2 shifts: no flags, count masked to the operand width. */
static inline uint64_t xr_shlx(uint64_t v, uint64_t n, int sz) {
    unsigned bits = (unsigned)(sz * 8);
    return (v << (n & (bits - 1))) & xr_mask(sz);
}

static inline uint64_t xr_shrx(uint64_t v, uint64_t n, int sz) {
    unsigned bits = (unsigned)(sz * 8);
    v &= xr_mask(sz);
    return v >> (n & (bits - 1));
}

static inline uint64_t xr_sarx(uint64_t v, uint64_t n, int sz) {
    unsigned bits = (unsigned)(sz * 8);
    return (uint64_t)(xr_sext(v, sz) >> (n & (bits - 1))) & xr_mask(sz);
}

/* ---- second greedy batch: compares, horizontal ops, shuffles ----------- */

/* Packed double compare.  Result lanes are all-ones / all-zeros.  The
 * predicate encoding is the AVX one, identical to xr_vcmpps. */
static inline void xr_vcmppd(vec256 *d, const vec256 *a, const vec256 *b,
                             int pred, int qwords) {
    for (int i = 0; i < qwords; i++) {
        xr_u64d x, y;
        x.u = xr_vget64(a, i); y.u = xr_vget64(b, i);
        int r;
        switch (pred) {
            case 0: r = (x.d == y.d); break;                /* eq */
            case 1: r = (x.d <  y.d); break;                /* lt */
            case 2: r = (x.d <= y.d); break;                /* le */
            case 3: r = !(x.d == x.d && y.d == y.d); break; /* unordered */
            case 4: r = !(x.d == y.d); break;               /* neq */
            case 5: r = !(x.d <  y.d); break;               /* nlt */
            case 6: r = !(x.d <= y.d); break;               /* nle */
            default:r = (x.d == x.d && y.d == y.d); break;  /* ordered */
        }
        xr_vput64(d, i, r ? ~0ULL : 0ULL);
    }
}

static inline void xr_vpcmpgtb(vec256 *d, const vec256 *a, const vec256 *b,
                               int bytes) {
    for (int i = 0; i < bytes; i++)
        d->b[i] = (int8_t)a->b[i] > (int8_t)b->b[i] ? 0xff : 0x00;
}
static inline void xr_vpcmpgtw(vec256 *d, const vec256 *a, const vec256 *b,
                               int words) {
    for (int i = 0; i < words; i++)
        xr_vput16(d, i, (int16_t)xr_vget16(a, i) > (int16_t)xr_vget16(b, i)
                       ? 0xffffu : 0u);
}

static inline void xr_vpabsd(vec256 *d, const vec256 *a, int lanes) {
    for (int i = 0; i < lanes; i++) {
        uint32_t u = xr_vget32(a, i);
        xr_vput32(d, i, (u & 0x80000000u) ? (0u - u) : u);
    }
}
static inline void xr_vpabsw(vec256 *d, const vec256 *a, int words) {
    for (int i = 0; i < words; i++) {
        uint16_t u = xr_vget16(a, i);
        xr_vput16(d, i, (u & 0x8000u) ? (uint16_t)(0u - u) : u);
    }
}

/* PSUBUSW: unsigned saturating subtract, per 16-bit word.  x86 clamps at
 * zero; a C subtraction would wrap to 0xffff. */
static inline void xr_vpsubusw(vec256 *d, const vec256 *a, const vec256 *b,
                               int words) {
    for (int i = 0; i < words; i++) {
        uint32_t x = xr_vget16(a, i), y = xr_vget16(b, i);
        xr_vput16(d, i, x > y ? (uint16_t)(x - y) : 0u);
    }
}

/* PUNPCK*BW interleave per 128-bit lane: byte 2j comes from a, 2j+1 from b.
 * The upper lane reads its own bytes, never bytes 8..15 of lane 0.
 * The low form needs a staging vector: with d==a the store at 2j+1 would
 * clobber a[j+1] before it is read. */
static inline void xr_vpunpcklbw(vec256 *d, const vec256 *a, const vec256 *b,
                                 int bytes) {
    vec256 t;
    for (int i = 0; i < 32; i++) t.b[i] = 0;
    for (int l = 0; l < bytes; l += 16)
        for (int j = 0; j < 8; j++) {
            t.b[l + 2 * j]     = a->b[l + j];
            t.b[l + 2 * j + 1] = b->b[l + j];
        }
    *d = t;
}

static inline void xr_vpunpckhbw(vec256 *d, const vec256 *a, const vec256 *b,
                                 int bytes) {
    for (int l = 0; l < bytes; l += 16)
        for (int j = 0; j < 8; j++) {
            d->b[l + 2 * j]     = a->b[l + 8 + j];
            d->b[l + 2 * j + 1] = b->b[l + 8 + j];
        }
}

/* PMULDQ: signed even dwords multiply into full 64-bit products.  Odd dwords
 * are ignored.  0x80000000 * 0x80000000 must not be computed in 32 bits. */
static inline void xr_vpmuldq(vec256 *d, const vec256 *a, const vec256 *b,
                              int q) {
    for (int i = 0; i < q; i++) {
        uint32_t ua = xr_vget32(a, 2 * i), ub = xr_vget32(b, 2 * i);
        int64_t sa = (ua & 0x80000000u) ? -(int64_t)(~ua) - 1 : (int64_t)ua;
        int64_t sb = (ub & 0x80000000u) ? -(int64_t)(~ub) - 1 : (int64_t)ub;
        xr_vput64(d, i, (uint64_t)(sa * sb));
    }
}

/* PHSUBD: dst = { a0-a1, a2-a3, b0-b1, b2-b3 } per 128-bit lane. */
static inline void xr_vphsubd(vec256 *d, const vec256 *a, const vec256 *b,
                              int lanes) {
    for (int l = 0; l + 3 < lanes; l += 4) {
        uint32_t a0 = xr_vget32(a, l), a1 = xr_vget32(a, l + 1);
        uint32_t a2 = xr_vget32(a, l + 2), a3 = xr_vget32(a, l + 3);
        uint32_t b0 = xr_vget32(b, l), b1 = xr_vget32(b, l + 1);
        uint32_t b2 = xr_vget32(b, l + 2), b3 = xr_vget32(b, l + 3);
        xr_vput32(d, l, a0 - a1);
        xr_vput32(d, l + 1, a2 - a3);
        xr_vput32(d, l + 2, b0 - b1);
        xr_vput32(d, l + 3, b2 - b3);
    }
}

/* PHMINPOSUW: dst[15:0] = smallest of the eight unsigned words, dst[18:16]
 * = its index.  Everything else is zero.  Ties keep the first index, which
 * is what the hardware does. */
static inline void xr_vphminposuw(vec256 *d, const vec256 *a) {
    uint16_t best = 0xffff;
    int bi = 0;
    for (int i = 0; i < 8; i++) {
        uint16_t v = xr_vget16(a, i);
        if (v < best) { best = v; bi = i; }
    }
    xr_vzero(d);
    xr_vput16(d, 0, best);
    xr_vput16(d, 1, (uint16_t)bi);
}

/* ADDSUB: even elements SUBTRACT, odd elements ADD.  Verified against
 * hardware in build/vectest/parity.c: 1.0,1.0 -> {0,2,0,2,...}. */
static inline void xr_vaddsubps(vec256 *d, const vec256 *a, const vec256 *b,
                                int lanes) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x, y, z;
        x.u = xr_vget32(a, i); y.u = xr_vget32(b, i);
        z.f = (i & 1) ? x.f + y.f : x.f - y.f;
        xr_vput32(d, i, z.u);
    }
}

static inline void xr_vaddsubpd(vec256 *d, const vec256 *a, const vec256 *b,
                                int qwords) {
    for (int i = 0; i < qwords; i++) {
        xr_u64d x, y, z;
        x.u = xr_vget64(a, i); y.u = xr_vget64(b, i);
        z.d = (i & 1) ? x.d + y.d : x.d - y.d;
        xr_vput64(d, i, z.u);
    }
}

/* HSUBPD: per 128-bit lane the two results are {a0-a1, b0-b1}, so a 256-bit
 * register holds {a0-a1, b0-b1, a2-a3, b2-b3}.  Note this is NOT the dword
 * pattern used by HSUBPS ({a0-a1, a2-a3, b0-b1, b2-b3}); the qword form has
 * only two elements per lane.  Verified in build/vectest/haddpd.c. */
static inline void xr_vhsubpd(vec256 *d, const vec256 *a, const vec256 *b,
                              int qwords) {
    for (int l = 0; l + 1 < qwords; l += 2) {
        xr_u64d a0, a1, b0, b1, z;
        a0.u = xr_vget64(a, l);     a1.u = xr_vget64(a, l + 1);
        b0.u = xr_vget64(b, l);     b1.u = xr_vget64(b, l + 1);
        z.d = a0.d - a1.d; xr_vput64(d, l, z.u);
        z.d = b0.d - b1.d; xr_vput64(d, l + 1, z.u);
    }
}

/* FMADDSUB / FMSUBADD.  Hardware: for FMADDSUB the EVEN element subtracts
 * the addend and the ODD element adds it; FMSUBADD is the inversion.
 * Verified in build/vectest/parity.c: d=2,a=3,b=5, 231ps gives {13, 17}.
 *
 * The product and the addend must be combined with a SINGLE rounding, so this
 * uses __builtin_fma{f,} rather than `prod + add`.  The test R1/R2 in
 * build/vectest/parity.c separates the two: fused gives 2^-24, two steps
 * give exactly 0.
 *
 * alternate_sign = +1 for FMADDSUB, -1 for FMSUBADD.  Negating the addend is
 * exact, so a fused multiply-add of the negated addend is a fused subtract. */
static inline void xr_vfmaddsub(vec256 *d, const vec256 *a, const vec256 *b,
                                int lanes, int order, int alternate_sign) {
    for (int i = 0; i < lanes; i++) {
        xr_u32f x, y, o, z;
        x.u = xr_vget32(a, i); y.u = xr_vget32(b, i); o.u = xr_vget32(d, i);
        float pa, pb, add;
        if (order == 132)      { pa = o.f; pb = y.f; add = x.f; }
        else if (order == 213) { pa = x.f; pb = o.f; add = y.f; }
        else                   { pa = x.f; pb = y.f; add = o.f; }
        int plus = ((i & 1) ? alternate_sign : -alternate_sign) > 0;
        z.f = __builtin_fmaf(pa, pb, plus ? add : -add);
        xr_vput32(d, i, z.u);
    }
}

static inline void xr_vfmaddsubpd(vec256 *d, const vec256 *a, const vec256 *b,
                                  int qwords, int order, int alternate_sign) {
    for (int i = 0; i < qwords; i++) {
        xr_u64d x, y, o, z;
        x.u = xr_vget64(a, i); y.u = xr_vget64(b, i); o.u = xr_vget64(d, i);
        double pa, pb, add;
        if (order == 132)      { pa = o.d; pb = y.d; add = x.d; }
        else if (order == 213) { pa = x.d; pb = o.d; add = y.d; }
        else                   { pa = x.d; pb = y.d; add = o.d; }
        int plus = ((i & 1) ? alternate_sign : -alternate_sign) > 0;
        z.d = __builtin_fma(pa, pb, plus ? add : -add);
        xr_vput64(d, i, z.u);
    }
}

/* PALIGNR: per 128-bit lane, shift (a:b) right by imm bytes. */
static inline void xr_vpalignr(vec256 *d, const vec256 *a, const vec256 *b,
                               int imm, int bytes) {
    uint8_t tmp[32];
    for (int lane = 0; lane < bytes / 16; lane++) {
        for (int i = 0; i < 16; i++) {
            tmp[i] = b->b[lane * 16 + i];
            tmp[16 + i] = a->b[lane * 16 + i];
        }
        for (int i = 0; i < 16; i++)
            d->b[lane * 16 + i] = (imm + i < 32) ? tmp[imm + i] : 0;
    }
}

/* VPERM2I128: select two 128-bit lanes out of (a,b) and optionally zero
 * them.  imm bits 1:0 / 5:4 pick the low / high result lane; bits 3 / 7
 * zero it. */
static inline void xr_vperm2i128(vec256 *d, const vec256 *a, const vec256 *b,
                                 int imm) {
    /* lane index 0..1 = a's 128-bit lanes, 2..3 = b's; each lane is two
     * qwords, so the table must hold all four lanes of both sources. */
    uint64_t src[8];
    src[0] = xr_vget64(a, 0); src[1] = xr_vget64(a, 1);
    src[2] = xr_vget64(a, 2); src[3] = xr_vget64(a, 3);
    src[4] = xr_vget64(b, 0); src[5] = xr_vget64(b, 1);
    src[6] = xr_vget64(b, 2); src[7] = xr_vget64(b, 3);
    int s0 = imm & 3, s1 = (imm >> 4) & 3;
    uint64_t r0 = (imm & 8) ? 0 : src[2 * s0];
    uint64_t r1 = (imm & 8) ? 0 : src[2 * s0 + 1];
    uint64_t r2 = (imm & 0x80) ? 0 : src[2 * s1];
    uint64_t r3 = (imm & 0x80) ? 0 : src[2 * s1 + 1];
    xr_vput64(d, 0, r0); xr_vput64(d, 1, r1);
    xr_vput64(d, 2, r2); xr_vput64(d, 3, r3);
}

/* INSERTQ immediate form: replace the low `len` bits of dst with bits
 * [idx+len-1:idx] of src.  The register form (no immediates) is not
 * modelled and stays unsupported. */
static inline void xr_insertq(vec256 *d, const vec256 *s, int len, int idx) {
    uint64_t dv = xr_vget64(d, 0), sv = xr_vget64(s, 0);
    len &= 0x3f; idx &= 0x3f;
    if (len == 0) return;
    uint64_t mask = (len >= 64) ? ~0ULL : ((1ULL << len) - 1);
    uint64_t field = sv >> idx;
    dv = (dv & ~mask) | (field & mask);
    xr_vput64(d, 0, dv);
}

static inline void xr_vzeroupper(cpu_t *c) {
    for (int i = 0; i < 16; i++) xr_vzero_upper(&c->v[i]);
}

static inline void xr_missing(cpu_t *c, uint64_t rva) {
    c->rip = rva;
    c->halt_target = rva;
    /* Every miss is a seed candidate. kind 0 = direct call. */
    if (c->harvest.cap && rva <= 0xffffffffULL) {
        uint32_t caller = c->shadow_n ? (uint32_t)c->shadow[c->shadow_n - 1] : 0;
        xr_harvest_add(&c->harvest, (uint32_t)rva, caller, 0);
    }
    if (c->harvest_mode) {
        if (xr_harvest_should_stop(&c->harvest)) {
            c->harvest_stopped = 1;
            c->halt = 1;
            return;
        }
        if (c->wd_on) {
            xr_watchdog_tick(&c->wd, (uint32_t)rva);
            if (c->wd.stop) { c->wd_stopped = 1; c->halt = 1; return; }
        }
        return;   /* return to the caller and keep harvesting */
    }
    c->halt = 1;
}

#endif
