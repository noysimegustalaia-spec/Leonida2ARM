/* selftest.c - semantic self-tests for the x86-64 -> C runtime.
 *
 * No libc. Built for wasm32 and run in Node, so the same checks can later be
 * reused on aarch64. Every expected value below is hand-computed x86
 * semantics, not "whatever the implementation returns".
 */
#include "runtime.h"

static uint8_t membuf[4096];

/* One-entry dispatch table so xr_indirect itself can be tested. */
static void dispatch_target(cpu_t *c) { c->r[0] = 0x1234; }
const unsigned xr_dispatch_count = 1;
const xr_dispatch_entry xr_dispatch_table[] = { { 0x1000u, dispatch_target } };

static int checks;
static int failures;
static const char *fail_names[64];
static int fail_count;

static void note(int ok, const char *name) {
    checks++;
    if (!ok) {
        failures++;
        if (fail_count < 64) fail_names[fail_count++] = name;
    }
}

#define CHECK(cond, name) note((cond) ? 1 : 0, name)

__attribute__((export_name("fail_ptr")))
const char *fail_ptr(int i) { return (i >= 0 && i < fail_count) ? fail_names[i] : (const char *)0; }

__attribute__((export_name("fail_len")))
int fail_len(int i) {
    if (i < 0 || i >= fail_count) return 0;
    int n = 0;
    while (fail_names[i][n]) n++;
    return n;
}

__attribute__((export_name("get_checks")))
int get_checks(void) { return checks; }

__attribute__((export_name("get_failures")))
int get_failures(void) { return failures; }

/* ------------------------------------------------------------------ */

static void t_scalar(void) {
    cpu_t c;
    for (unsigned i = 0; i < sizeof(c); i++) ((uint8_t *)&c)[i] = 0;

    /* 32-bit writes zero-extend, 8/16-bit writes preserve the upper bits. */
    c.r[0] = 0xffffffffffffffffULL;
    xr_set(&c, 0, 4, 0x1);
    CHECK(c.r[0] == 1, "32-bit write zero-extends");
    xr_set(&c, 0, 1, 0x1ff);
    CHECK(c.r[0] == 0xff, "8-bit write masks to 8 bits");
    xr_set(&c, 0, 2, 0x1ffff);
    CHECK(c.r[0] == 0xffff, "16-bit write masks to 16 bits");
    CHECK(xr_get(&c, 0, 1) == 0xff, "8-bit read");
    CHECK(xr_get(&c, 0, 4) == 0xffff, "32-bit read of 16-bit value");

    CHECK(xr_sext(0x80, 1) == -128, "sext 0x80 as int8");
    CHECK(xr_sext(0x7f, 1) == 127, "sext 0x7f as int8");
    CHECK(xr_sext(0xffff, 2) == -1, "sext 0xffff as int16");
    CHECK(xr_mask(4) == 0xffffffffULL, "mask 4 bytes");
    CHECK(xr_mask(8) == ~0ULL, "mask 8 bytes");

    /* PF is set when the low byte has an even number of 1 bits. */
    CHECK(xr_parity(0x00) == 1, "PF even (0x00)");
    CHECK(xr_parity(0x01) == 0, "PF odd (0x01)");
    CHECK(xr_parity(0x03) == 1, "PF even (0x03)");
    CHECK(xr_parity(0x07) == 0, "PF odd (0x07)");
    CHECK(xr_parity(0xff) == 1, "PF even (0xff)");
}

static void t_flags(void) {
    cpu_t c;
    for (unsigned i = 0; i < sizeof(c); i++) ((uint8_t *)&c)[i] = 0;

    /* 0x7f + 1 = 0x80: signed overflow, no unsigned carry, half carry. */
    xr_fadd(&c, 0x7f, 0x01, 1, 0x80);
    CHECK(c.of == 1, "add 0x7f+1 sets OF");
    CHECK(c.cf == 0, "add 0x7f+1 clears CF");
    CHECK(c.sf == 1, "add 0x7f+1 sets SF");
    CHECK(c.zf == 0, "add 0x7f+1 clears ZF");
    CHECK(c.af == 1, "add 0x7f+1 sets AF");
    CHECK(c.pf == 0, "add 0x7f+1 clears PF");

    /* 0x0f + 1 = 0x10: half carry only. */
    xr_fadd(&c, 0x0f, 0x01, 1, 0x10);
    CHECK(c.af == 1 && c.cf == 0 && c.of == 0, "add 0x0f+1 sets AF only");

    /* 0xffffffff + 1 = 0 (32-bit): wrap. */
    xr_fadd(&c, 0xffffffffULL, 1, 4, 0);
    CHECK(c.cf == 1, "add 32-bit wrap sets CF");
    CHECK(c.zf == 1, "add 32-bit wrap sets ZF");
    CHECK(c.sf == 0, "add 32-bit wrap clears SF");
    CHECK(c.of == 0, "add 32-bit wrap clears OF");
    CHECK(c.pf == 1, "add 32-bit wrap sets PF");

    /* 0x00 - 1 = 0xff: borrow. */
    xr_fsub(&c, 0x00, 0x01, 1, 0xff);
    CHECK(c.cf == 1, "sub 0-1 sets CF");
    CHECK(c.of == 0, "sub 0-1 clears OF");
    CHECK(c.sf == 1, "sub 0-1 sets SF");
    CHECK(c.af == 1, "sub 0-1 sets AF");
    CHECK(c.pf == 1, "sub 0-1 sets PF (0xff even)");

    /* 0x80 - 1 = 0x7f: signed overflow. */
    xr_fsub(&c, 0x80, 0x01, 1, 0x7f);
    CHECK(c.of == 1, "sub 0x80-1 sets OF");
    CHECK(c.sf == 0, "sub 0x80-1 clears SF");

    /* Logic ops clear CF/OF/AF. */
    xr_flogic(&c, 0, 4);
    CHECK(c.cf == 0 && c.of == 0 && c.af == 0 && c.zf == 1 && c.sf == 0, "test 0 sets ZF");
    xr_flogic(&c, 0x80000000ULL, 4);
    CHECK(c.sf == 1 && c.zf == 0, "logic result SF");

    /* inc/dec preserve CF. */
    c.cf = 1;
    uint64_t r = xr_inc(&c, 0xff, 1);
    CHECK(r == 0x00, "inc 0xff wraps");
    CHECK(c.cf == 1, "inc preserves CF");
    CHECK(c.zf == 1 && c.of == 0, "inc 0xff flags");

    c.cf = 0;
    r = xr_dec(&c, 0x00, 1);
    CHECK(r == 0xff, "dec 0 wraps");
    CHECK(c.cf == 0, "dec preserves CF");
    CHECK(c.sf == 1 && c.zf == 0, "dec 0 flags");

    /* imul: CF/OF set when the full product does not fit the destination. */
    r = xr_imul(&c, 0x10, 0x10, 1);
    CHECK(r == 0x00, "imul 8-bit low byte");
    CHECK(c.cf == 1 && c.of == 1, "imul 8-bit overflow flags");
    r = xr_imul(&c, 0x0f, 0x02, 1);
    CHECK(r == 0x1e, "imul 8-bit fits");
    CHECK(c.cf == 0 && c.of == 0, "imul 8-bit no overflow");
}

static void t_shifts(void) {
    cpu_t c;
    for (unsigned i = 0; i < sizeof(c); i++) ((uint8_t *)&c)[i] = 0;

    uint64_t r = xr_shl(&c, 0x80, 1, 1);
    CHECK(r == 0x00, "shl 0x80 by 1 wraps");
    CHECK(c.cf == 1, "shl 0x80 by 1 sets CF");
    CHECK(c.of == 1, "shl 0x80 by 1 sets OF");
    CHECK(c.zf == 1, "shl 0x80 by 1 sets ZF");

    r = xr_shr(&c, 0x80000000ULL, 1, 4);
    CHECK(r == 0x40000000ULL, "shr 32-bit");
    CHECK(c.cf == 0, "shr 32-bit clears CF");
    CHECK(c.of == 1, "shr 32-bit by 1 sets OF from sign");

    r = xr_sar(&c, 0x80, 1, 1);
    CHECK(r == 0xc0, "sar 0x80 by 1");
    CHECK(c.sf == 1, "sar 0x80 by 1 sets SF");

    r = xr_sar(&c, 0x7f, 1, 1);
    CHECK(r == 0x3f, "sar 0x7f by 1");

    /* count is masked to 5 bits for 32-bit operands. */
    r = xr_shl(&c, 1, 33, 4);
    CHECK(r == 2, "shl count masked to 5 bits");
}

static void t_vec_common(void) {
    cpu_t c;
    for (unsigned i = 0; i < sizeof(c); i++) ((uint8_t *)&c)[i] = 0;
    c.mem = membuf;
    c.mem_size = sizeof(membuf);
    for (unsigned i = 0; i < sizeof(membuf); i++) membuf[i] = 0;

    vec256 a, b, d;
    xr_vzero(&a); xr_vzero(&b); xr_vzero(&d);

    /* 8 lanes of 1.0f and 2.0f. */
    for (int i = 0; i < 8; i++) {
        xr_u32f f; f.f = 1.0f; xr_vput32(&a, i, f.u);
        f.f = 2.0f; xr_vput32(&b, i, f.u);
    }

    xr_vaddps(&d, &a, &b, 8);
    for (int i = 0; i < 8; i++) {
        xr_u32f f; f.u = xr_vget32(&d, i);
        CHECK(f.f == 3.0f, "vaddps 1+2=3 all 8 lanes");
    }
    xr_vsubps(&d, &b, &a, 8);
    { xr_u32f f; f.u = xr_vget32(&d, 7); CHECK(f.f == 1.0f, "vsubps lane 7"); }
    xr_vmulps(&d, &a, &b, 8);
    { xr_u32f f; f.u = xr_vget32(&d, 3); CHECK(f.f == 2.0f, "vmulps lane 3"); }

    /* div: 4.0 / 2.0 */
    for (int i = 0; i < 8; i++) {
        xr_u32f f; f.f = 4.0f; xr_vput32(&a, i, f.u);
    }
    xr_vdivps(&d, &a, &b, 8);
    { xr_u32f f; f.u = xr_vget32(&d, 0); CHECK(f.f == 2.0f, "vdivps 4/2=2"); }

    /* min/max: a = 4.0, b = 2.0 */
    xr_vminps(&d, &a, &b, 8);
    { xr_u32f f; f.u = xr_vget32(&d, 2); CHECK(f.f == 2.0f, "vminps"); }
    xr_vmaxps(&d, &a, &b, 8);
    { xr_u32f f; f.u = xr_vget32(&d, 2); CHECK(f.f == 4.0f, "vmaxps"); }

    /* bitwise */
    xr_vzero(&a); xr_vzero(&b);
    xr_vput32(&a, 0, 0xf0f0f0f0u); xr_vput32(&b, 0, 0x0ff00ff0u);
    xr_vandps(&d, &a, &b, 8);
    CHECK(xr_vget32(&d, 0) == 0x00f000f0u, "vandps");
    xr_vorps(&d, &a, &b, 8);
    CHECK(xr_vget32(&d, 0) == 0xfff0fff0u, "vorps");
    xr_vxorps(&d, &a, &b, 8);
    CHECK(xr_vget32(&d, 0) == 0xff00ff00u, "vxorps");

    /* scalar add keeps the other lanes from a. */
    xr_vzero(&a); xr_vzero(&b);
    { xr_u32f f; f.f = 1.5f; xr_vput32(&a, 0, f.u); f.f = 9.0f; xr_vput32(&a, 1, f.u); }
    { xr_u32f f; f.f = 2.5f; xr_vput32(&b, 0, f.u); f.f = 9.0f; xr_vput32(&b, 1, f.u); }
    xr_vaddss(&d, &a, &b);
    { xr_u32f f; f.u = xr_vget32(&d, 0); CHECK(f.f == 4.0f, "vaddss low lane"); }
    { xr_u32f f; f.u = xr_vget32(&d, 1); CHECK(f.f == 9.0f, "vaddss preserves lane 1"); }

    /* shuffle 0x1b = 3,2,1,0 */
    xr_vzero(&a); xr_vzero(&b);
    for (int i = 0; i < 4; i++) { xr_vput32(&a, i, (uint32_t)i); xr_vput32(&b, i, (uint32_t)(4 + i)); }
    xr_vshufps(&d, &a, &b, 0x1b, 4);
    CHECK(xr_vget32(&d, 0) == 3, "vshufps 0x1b lane0 = a3");
    CHECK(xr_vget32(&d, 1) == 2, "vshufps 0x1b lane1 = a2");
    CHECK(xr_vget32(&d, 2) == 5, "vshufps 0x1b lane2 = b1");
    CHECK(xr_vget32(&d, 3) == 4, "vshufps 0x1b lane3 = b0");

    /* blend imm 0b1010 */
    xr_vzero(&a); xr_vzero(&b);
    for (int i = 0; i < 4; i++) { xr_vput32(&a, i, 0xaa00u + (uint32_t)i); xr_vput32(&b, i, 0xbb00u + (uint32_t)i); }
    xr_vblendps(&d, &a, &b, 0x0a, 4);
    CHECK(xr_vget32(&d, 0) == 0xaa00u, "vblendps lane0 from a");
    CHECK(xr_vget32(&d, 1) == 0xbb01u, "vblendps lane1 from b");
    CHECK(xr_vget32(&d, 3) == 0xbb03u, "vblendps lane3 from b");

    /* blendv by sign bit */
    vec256 m; xr_vzero(&m);
    xr_vput32(&m, 0, 0x80000000u);
    xr_vblendvps(&d, &a, &b, &m, 4);
    CHECK(xr_vget32(&d, 0) == 0xbb00u, "vblendvps mask set -> b");
    CHECK(xr_vget32(&d, 1) == 0xaa01u, "vblendvps mask clear -> a");

    /* compare lt: a=[1,2,3,4] b=[2,1,4,3] -> [T,F,T,F] */
    xr_vzero(&a); xr_vzero(&b);
    for (int i = 0; i < 4; i++) {
        xr_u32f f; f.f = (float)(i + 1); xr_vput32(&a, i, f.u);
    }
    { xr_u32f f; f.f = 2.0f; xr_vput32(&b, 0, f.u); f.f = 1.0f; xr_vput32(&b, 1, f.u);
      f.f = 4.0f; xr_vput32(&b, 2, f.u); f.f = 3.0f; xr_vput32(&b, 3, f.u); }
    xr_vcmpps(&d, &a, &b, 1, 4);
    CHECK(xr_vget32(&d, 0) == 0xffffffffu, "vcmpps lt true");
    CHECK(xr_vget32(&d, 1) == 0u, "vcmpps lt false");
    CHECK(xr_vget32(&d, 2) == 0xffffffffu, "vcmpps lt true 2");
    CHECK(xr_vget32(&d, 3) == 0u, "vcmpps lt false 2");

    /* ucomiss with NaN sets ZF=PF=CF=1. */
    xr_vzero(&a); xr_vzero(&b);
    xr_vput32(&a, 0, 0x7fc00000u); /* qNaN */
    xr_vucomiss(&c, &a, &b);
    CHECK(c.zf == 1 && c.pf == 1 && c.cf == 1, "ucomiss NaN sets ZF/PF/CF");
    CHECK(c.of == 0 && c.sf == 0 && c.af == 0, "ucomiss NaN clears OF/SF/AF");

    /* haddps: a=[1,2,3,4] b=[10,20,30,40] -> [3,7,30,70] */
    xr_vzero(&a); xr_vzero(&b);
    { xr_u32f f; for (int i = 0; i < 4; i++) { f.f = (float)(i + 1); xr_vput32(&a, i, f.u); } }
    { xr_u32f f; f.f = 10.0f; xr_vput32(&b, 0, f.u); f.f = 20.0f; xr_vput32(&b, 1, f.u);
      f.f = 30.0f; xr_vput32(&b, 2, f.u); f.f = 40.0f; xr_vput32(&b, 3, f.u); }
    xr_vhaddps(&d, &a, &b, 4);
    { xr_u32f f; f.u = xr_vget32(&d, 0); CHECK(f.f == 3.0f, "vhaddps lane0"); }
    { xr_u32f f; f.u = xr_vget32(&d, 1); CHECK(f.f == 7.0f, "vhaddps lane1"); }
    { xr_u32f f; f.u = xr_vget32(&d, 2); CHECK(f.f == 30.0f, "vhaddps lane2"); }
    { xr_u32f f; f.u = xr_vget32(&d, 3); CHECK(f.f == 70.0f, "vhaddps lane3"); }

    /* packssdw 128-bit: a[0..3] then b[0..3] into 8 words. */
    xr_vzero(&a); xr_vzero(&b);
    xr_vput32(&a, 0, 40000u);
    xr_vput32(&a, 1, (uint32_t)-40000);
    xr_vput32(&a, 2, 1u);
    xr_vput32(&a, 3, (uint32_t)-1);
    xr_vput32(&b, 0, 2u);
    xr_vput32(&b, 1, (uint32_t)-2);
    xr_vput32(&b, 2, 32767u);
    xr_vput32(&b, 3, (uint32_t)-32768);
    xr_vpackssdw(&d, &a, &b, 4);
    CHECK(xr_vget32(&d, 0) == 0x80007fffu, "vpackssdw d0 = a0,a1");
    CHECK(xr_vget32(&d, 1) == 0xffff0001u, "vpackssdw d1 = a2,a3");
    CHECK(xr_vget32(&d, 2) == 0xfffe0002u, "vpackssdw d2 = b0,b1");
    CHECK(xr_vget32(&d, 3) == 0x80007fffu, "vpackssdw d3 = b2,b3");

    /* broadcast lane 0. */
    xr_vzero(&a);
    xr_vput32(&a, 0, 0x12345678u);
    xr_vput32(&a, 1, 0xdeadbeefu);
    xr_vbroadcastss(&d, &a, 8);
    for (int i = 0; i < 8; i++) CHECK(xr_vget32(&d, i) == 0x12345678u, "vbroadcastss all lanes");
}

static void t_vec_mem(void) {
    cpu_t c;
    for (unsigned i = 0; i < sizeof(c); i++) ((uint8_t *)&c)[i] = 0;
    c.mem = membuf;
    c.mem_size = sizeof(membuf);
    for (unsigned i = 0; i < sizeof(membuf); i++) membuf[i] = (uint8_t)(i * 7 + 3);

    vec256 a, d;
    xr_vzero(&a);
    xr_vload(&c, &a, 32, 32);
    CHECK(c.fault == 0, "vload in range no fault");
    CHECK(a.b[0] == membuf[32] && a.b[31] == membuf[63], "vload bytes");

    for (int i = 0; i < 32; i++) a.b[i] = (uint8_t)(0xa0 + i);
    xr_vstore(&c, &a, 100, 32);
    CHECK(c.fault == 0, "vstore in range no fault");
    CHECK(membuf[100] == 0xa0 && membuf[131] == 0xbf, "vstore bytes");

    /* OOB must set fault and not write. */
    c.fault = 0;
    xr_vload(&c, &a, sizeof(membuf) - 8, 32);
    CHECK(c.fault == 1, "vload OOB sets fault");
    c.fault = 0;
    uint8_t before = membuf[sizeof(membuf) - 1];
    xr_vstore(&c, &a, sizeof(membuf) - 8, 32);
    CHECK(c.fault == 1, "vstore OOB sets fault");
    CHECK(membuf[sizeof(membuf) - 1] == before, "vstore OOB writes nothing");

    /* 16-bit lane helpers. */
    xr_vzero(&a);
    xr_vput64(&a, 0, 0x1122334455667788ULL);
    CHECK(xr_vget64(&a, 0) == 0x1122334455667788ULL, "vput64/vget64 roundtrip");
    CHECK(xr_vget32(&a, 0) == 0x55667788u, "vget64 low word order");
    CHECK(xr_vget32(&a, 1) == 0x11223344u, "vget64 high word order");

    /* vzeroupper only clears the upper 128 bits. */
    for (int i = 0; i < 32; i++) c.v[3].b[i] = 0xff;
    xr_vzeroupper(&c);
    CHECK(c.v[3].b[0] == 0xff && c.v[3].b[15] == 0xff, "vzeroupper keeps low 128");
    CHECK(c.v[3].b[16] == 0 && c.v[3].b[31] == 0, "vzeroupper clears high 128");
}

static void t_fma(void) {
    vec256 a, b, d;
    xr_vzero(&a); xr_vzero(&b); xr_vzero(&d);
    for (int i = 0; i < 8; i++) {
        xr_u32f f;
        f.f = 2.0f; xr_vput32(&a, i, f.u);
        f.f = 3.0f; xr_vput32(&b, i, f.u);
        f.f = 1.0f; xr_vput32(&d, i, f.u);
    }
    xr_vfma(&d, &a, &b, 8, 231); /* d = a*b + d */
    for (int i = 0; i < 8; i++) {
        xr_u32f f; f.u = xr_vget32(&d, i);
        CHECK(f.f == 7.0f, "vfma 231 2*3+1=7");
    }

    for (int i = 0; i < 8; i++) {
        xr_u32f f; f.f = 1.0f; xr_vput32(&d, i, f.u);
    }
    xr_vfms(&d, &a, &b, 8, 231); /* d = a*b - d */
    { xr_u32f f; f.u = xr_vget32(&d, 0); CHECK(f.f == 5.0f, "vfms 231 2*3-1=5"); }

    /* order 132: d = d*b + a -> 1*3 + 2 = 5 */
    for (int i = 0; i < 8; i++) {
        xr_u32f f; f.f = 1.0f; xr_vput32(&d, i, f.u);
    }
    xr_vfma(&d, &a, &b, 8, 132);
    { xr_u32f f; f.u = xr_vget32(&d, 0); CHECK(f.f == 5.0f, "vfma 132 1*3+2=5"); }

    /* order 213: d = a*d + b -> 2*1 + 3 = 5 */
    for (int i = 0; i < 8; i++) {
        xr_u32f f; f.f = 1.0f; xr_vput32(&d, i, f.u);
    }
    xr_vfma(&d, &a, &b, 8, 213);
    { xr_u32f f; f.u = xr_vget32(&d, 0); CHECK(f.f == 5.0f, "vfma 213 2*1+3=5"); }
}

static void t_indirect(void) {
    cpu_t c;
    for (unsigned i = 0; i < sizeof(c); i++) ((uint8_t *)&c)[i] = 0;
    c.mem = membuf;
    c.mem_size = sizeof(membuf);

    CHECK(xr_indirect(&c, 0x1000) == 1, "indirect dispatch hit");
    CHECK(c.r[0] == 0x1234, "indirect dispatch ran target");
    c.r[0] = 0;
    CHECK(xr_indirect(&c, 0x140001000ULL) == 1, "indirect dispatch rebases image address");
    CHECK(c.r[0] == 0x1234, "indirect dispatch ran target after rebase");
    c.halt = 0;
    CHECK(xr_indirect(&c, 0x9999) == 0, "indirect dispatch miss returns 0");
    CHECK(c.halt == 1 && c.rip == 0x9999, "indirect dispatch miss halts with rva");
}

static void t_trap(void) {
    cpu_t c;
    for (unsigned i = 0; i < sizeof(c); i++) ((uint8_t *)&c)[i] = 0;
    c.mem = membuf;
    c.mem_size = sizeof(membuf);

    xr_wr(&c, 10, 0, 8);
    CHECK(xr_rd(&c, 10, 8) == 0, "xr_rd in range returns 0 after zeroing");
    xr_wr(&c, 10, 0x1122334455667788ULL, 8);
    CHECK(xr_rd(&c, 10, 8) == 0x1122334455667788ULL, "xr_wr/xr_rd roundtrip");
    CHECK(xr_rd(&c, 10, 2) == 0x7788, "xr_rd little endian low 16");
    CHECK(xr_rd(&c, 11, 1) == 0x77, "xr_rd byte order");

    c.fault = 0;
    CHECK(xr_rd(&c, sizeof(membuf) - 4, 8) == 0, "xr_rd OOB returns 0");
    CHECK(c.fault == 1, "xr_rd OOB sets fault");

    xr_missing(&c, 0x1234);
    CHECK(c.halt == 1, "xr_missing halts");
    CHECK(c.rip == 0x1234, "xr_missing records rva");
}

__attribute__((export_name("run_tests")))
int run_tests(void) {
    checks = 0;
    failures = 0;
    fail_count = 0;
    t_scalar();
    t_flags();
    t_shifts();
    t_vec_common();
    t_vec_mem();
    t_fma();
    t_indirect();
    t_trap();
    return failures;
}
