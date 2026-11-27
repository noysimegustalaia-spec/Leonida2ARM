/* bridge_test.c - self-test for the native call bridge in runtime.h.
 *
 * The real guest reaches a COM method with `mov rax,[obj]` / `call [rax+8*n]`.
 * Recompiled code turns that into xr_indirect(c, <qword shifted out of the
 * vtable>).  This test builds the same structures by hand and checks that the
 * slot resolves to a C function with the Windows x64 argument mapping intact.
 */
#include "runtime.h"

#define TEST_MEM (230u * 1024u * 1024u)
static uint8_t g_mem[TEST_MEM];
static cpu_t   g_cpu;

/* The recompiler emits one of these tables per translation unit. */
const xr_dispatch_entry xr_dispatch_table[] = { { 0u, 0 } };
const unsigned xr_dispatch_count = 0;

/* Bridge storage normally provided by the host runtime. */
xr_native_fn xr_native_slots[XR_NATIVE_MAX];
uint64_t     xr_synth_next = XR_SYNTH_BASE;

/* ---- observed state of the last native call ---------------------------- */
static uint64_t got_this, got_a, got_b, got_c, got_ret;
static uint32_t got_calls;

static void slot_query_interface(cpu_t *c) {
    got_calls++;
    got_this = c->r[1];
    got_a = c->r[2];
    got_b = c->r[8];
    got_c = c->r[9];
    got_ret = c->r[0];
    c->r[0] = 0xDEADBEEFULL;      /* S_OK */
}

static void slot_add(cpu_t *c) {
    got_calls++;
    c->r[0] = c->r[2] + c->r[8];
}

/* Read a qword the way generated code does: little endian from guest memory. */
static uint64_t peek64(cpu_t *c, uint64_t a) {
    uint64_t v = 0;
    for (int i = 0; i < 8; i++) v |= (uint64_t)c->mem[a + i] << (8 * i);
    return v;
}

__attribute__((export_name("bridge_test")))
uint32_t bridge_test(void) {
    uint32_t fail = 0;
    cpu_t *c = &g_cpu;

    for (uint32_t i = 0; i < sizeof(g_cpu); i++) ((uint8_t *)&g_cpu)[i] = 0;
    c->mem = g_mem;
    c->mem_size = TEST_MEM;
    xr_synth_next = XR_SYNTH_BASE;

    /* 1. slot binding returns a stable, aligned, non-zero address */
    uint64_t s0 = xr_native_bind(0, slot_query_interface);
    uint64_t s1 = xr_native_bind(1, slot_add);
    if (!s0 || !s1) fail |= 1u << 0;
    if (s0 != XR_NATIVE_BASE) fail |= 1u << 1;
    if (s1 != XR_NATIVE_BASE + XR_NATIVE_STRIDE) fail |= 1u << 1;

    /* 2. a vtable written into guest memory holds those addresses */
    const unsigned vt[2] = { 0, 1 };
    uint64_t vtable = xr_vtable(c, vt, 2);
    if (!vtable) fail |= 1u << 2;
    if (peek64(c, vtable) != s0 || peek64(c, vtable + 8) != s1) fail |= 1u << 3;

    /* 3. `call [vtable+0]` with a COM-looking argument set reaches slot 0 */
    c->r[1] = 0x1122334455667788ULL;   /* this */
    c->r[2] = 7;                       /* riid */
    c->r[8] = 9;                       /* ppv */
    c->r[9] = 11;
    c->r[0] = 0;
    got_calls = 0;
    if (!xr_indirect(c, peek64(c, vtable))) fail |= 1u << 4;
    if (got_calls != 1) fail |= 1u << 5;
    if (got_this != 0x1122334455667788ULL || got_a != 7 || got_b != 9 || got_c != 11)
        fail |= 1u << 6;
    if (c->r[0] != 0xDEADBEEFULL) fail |= 1u << 7;
    if (c->halt) fail |= 1u << 8;

    /* 4. `call [vtable+8]` reaches slot 1 and gets the integer arguments */
    c->r[2] = 100;
    c->r[8] = 23;
    c->r[0] = 0;
    got_calls = 0;
    if (!xr_indirect(c, peek64(c, vtable + 8))) fail |= 1u << 9;
    if (got_calls != 1 || c->r[0] != 123) fail |= 1u << 10;

    /* 5. an unbound slot is not silently dispatched */
    uint64_t s9 = xr_native_slot(9);
    c->halt = 0;
    if (xr_indirect(c, s9)) fail |= 1u << 11;
    if (!c->halt) fail |= 1u << 12;    /* unresolved call must halt loudly */

    /* 6. image-base form of a slot address normalises to the same slot */
    c->halt = 0;
    got_calls = 0;
    if (!xr_indirect(c, XR_IMAGE_BASE + s1)) fail |= 1u << 13;
    if (got_calls != 1) fail |= 1u << 14;

    /* 7. synth allocator: 16-byte aligned, zeroed, monotonic, in range */
    uint64_t a1 = xr_synth_alloc(c, 24);
    uint64_t a2 = xr_synth_alloc(c, 8);
    if (!a1 || !a2) fail |= 1u << 15;
    if ((a1 & 15) || (a2 & 15)) fail |= 1u << 16;
    if (a2 <= a1) fail |= 1u << 17;
    if (a1 < XR_SYNTH_BASE || a2 + 8 > XR_SYNTH_END) fail |= 1u << 18;
    for (uint32_t i = 0; i < 24; i++) if (c->mem[a1 + i]) { fail |= 1u << 19; break; }
    /* the allocator must not collide with the synthetic TEB */
    if (XR_SYNTH_END > TEST_MEM - 0x100000ULL) fail |= 1u << 20;

    return fail;
}

__attribute__((export_name("bridge_slot")))
uint32_t bridge_slot(uint32_t i) { return (uint32_t)xr_native_slot(i); }

__attribute__((export_name("bridge_mem_ptr")))
uint32_t bridge_mem_ptr(void) { return (uint32_t)(uintptr_t)g_mem; }

__attribute__((export_name("bridge_synth_next")))
uint32_t bridge_synth_next(void) { return (uint32_t)xr_synth_next; }
