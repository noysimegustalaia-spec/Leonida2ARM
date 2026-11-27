/* nolibc.c - minimal freestanding mem* for wasm32/aarch64 test builds.
 * Clang can lower byte loops in runtime.h to memset/memcpy even with -nostdlib.
 */
#include <stddef.h>
#include <stdint.h>

void *memset(void *d, int c, size_t n) {
    uint8_t *p = (uint8_t *)d;
    for (size_t i = 0; i < n; i++) p[i] = (uint8_t)c;
    return d;
}

void *memcpy(void *d, const void *s, size_t n) {
    uint8_t *dp = (uint8_t *)d;
    const uint8_t *sp = (const uint8_t *)s;
    for (size_t i = 0; i < n; i++) dp[i] = sp[i];
    return d;
}

void *memmove(void *d, const void *s, size_t n) {
    uint8_t *dp = (uint8_t *)d;
    const uint8_t *sp = (const uint8_t *)s;
    if (dp < sp) {
        for (size_t i = 0; i < n; i++) dp[i] = sp[i];
    } else if (dp > sp) {
        for (size_t i = n; i > 0; i--) dp[i - 1] = sp[i - 1];
    }
    return d;
}

int memcmp(const void *a, const void *b, size_t n) {
    const uint8_t *x = (const uint8_t *)a, *y = (const uint8_t *)b;
    for (size_t i = 0; i < n; i++) {
        if (x[i] != y[i]) return (int)x[i] - (int)y[i];
    }
    return 0;
}

#if defined(__wasm__)
/* libc pieces the generated import shims call (atoi/strtol/rand/srand).
 * aarch64 links bionic, which already provides them. */
int atoi(const char *s) {
    while (*s == ' ' || *s == '\t' || *s == '\n') s++;
    int neg = 0;
    if (*s == '-') { neg = 1; s++; }
    else if (*s == '+') s++;
    long v = 0;
    while (*s >= '0' && *s <= '9') { v = v * 10 + (*s - '0'); s++; }
    return (int)(neg ? -v : v);
}

long strtol(const char *s, char **end, int base) {
    while (*s == ' ' || *s == '\t' || *s == '\n') s++;
    int neg = 0;
    if (*s == '-') { neg = 1; s++; }
    else if (*s == '+') s++;
    if (base == 0) {
        if (s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) { base = 16; s += 2; }
        else if (s[0] == '0') { base = 8; s++; }
        else base = 10;
    } else if (base == 16 && s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) {
        s += 2;
    }
    long v = 0;
    for (;;) {
        int d;
        char ch = *s;
        if (ch >= '0' && ch <= '9') d = ch - '0';
        else if (ch >= 'a' && ch <= 'z') d = ch - 'a' + 10;
        else if (ch >= 'A' && ch <= 'Z') d = ch - 'A' + 10;
        else break;
        if (d >= base) break;
        v = v * base + d;
        s++;
    }
    if (end) *end = (char *)s;
    return neg ? -v : v;
}

/* Deterministic LCG: the guest only uses rand() for cosmetic jitter at
 * startup, so reproducibility beats statistical quality. */
static uint32_t xr_rand_state = 0x2f6e2b1u;
void srand(unsigned seed) { xr_rand_state = seed ? seed : 0x2f6e2b1u; }
int rand(void) {
    xr_rand_state = xr_rand_state * 1103515245u + 12345u;
    return (int)((xr_rand_state >> 16) & 0x7fff);
}

/* compiler-rt pieces wasm-ld asks for once the translated code uses
 * 64x64->128 multiplies and 128/64 divides. aarch64 lowers these to single
 * instructions, so they are wasm-only. */
typedef unsigned __int128 u128;
typedef __int128 i128;

static void xr_mul64(uint64_t a, uint64_t b, uint64_t *hi, uint64_t *lo) {
    uint64_t a0 = a & 0xffffffffu, a1 = a >> 32;
    uint64_t b0 = b & 0xffffffffu, b1 = b >> 32;
    uint64_t p0 = a0 * b0, p1 = a0 * b1, p2 = a1 * b0, p3 = a1 * b1;
    uint64_t mid = (p0 >> 32) + (p1 & 0xffffffffu) + (p2 & 0xffffffffu);
    *lo = (mid << 32) | (p0 & 0xffffffffu);
    *hi = p3 + (p1 >> 32) + (p2 >> 32) + (mid >> 32);
}

i128 __multi3(i128 a, i128 b) {
    uint64_t ah = (uint64_t)((u128)a >> 64), al = (uint64_t)a;
    uint64_t bh = (uint64_t)((u128)b >> 64), bl = (uint64_t)b;
    uint64_t h0, l0, h1, l1, h2, l2;
    xr_mul64(al, bl, &h0, &l0);
    xr_mul64(al, bh, &h1, &l1);
    xr_mul64(ah, bl, &h2, &l2);
    uint64_t mid = h0 + l1 + l2;
    return (i128)(((u128)mid << 64) | l0);
}

u128 __udivti3(u128 n, u128 d) {
    u128 q = 0, r = 0;
    if (!d) return 0;
    /* constant shifts only: no variable 128-bit shift helpers needed */
    for (int i = 0; i < 128; ++i) {
        uint64_t top = (uint64_t)(n >> 127);
        n <<= 1;
        r = (r << 1) | top;
        q <<= 1;
        if (r >= d) { r -= d; q |= 1; }
    }
    return q;
}

u128 __umodti3(u128 n, u128 d) {
    u128 q = __udivti3(n, d);
    return n - q * d;
}

i128 __divti3(i128 n, i128 d) {
    int neg = (n < 0) != (d < 0);
    u128 q = __udivti3((u128)(n < 0 ? -n : n), (u128)(d < 0 ? -d : d));
    return neg ? -(i128)q : (i128)q;
}

i128 __modti3(i128 n, i128 d) {
    return n - __divti3(n, d) * d;
}

/* libm subset used by the import shim. Enough range reduction and series
 * terms for startup; aarch64 links the NDK's libm instead. */
#define XR_PI_F 3.14159265358979323846f

float sinf(float x) {
    float k = x * (0.5f / XR_PI_F);
    k = (float)(int)(k + (k >= 0.0f ? 0.5f : -0.5f));
    x -= k * (2.0f * XR_PI_F);
    float x2 = x * x;
    return x * (1.0f + x2 * (-1.0f / 6.0f + x2 * (1.0f / 120.0f +
           x2 * (-1.0f / 5040.0f + x2 * (1.0f / 362880.0f +
           x2 * (-1.0f / 39916800.0f))))));
}

float cosf(float x) { return sinf(x + 0.5f * XR_PI_F); }

float tanf(float x) {
    float c = cosf(x);
    return c == 0.0f ? 0.0f : sinf(x) / c;
}

float fmodf(float x, float y) {
    if (y == 0.0f) return 0.0f;
    float q = x / y;
    if (q < 0) q = -(float)(int)(-q);
    else q = (float)(int)q;
    return x - q * y;
}

float logf(float x) {
    union { float f; uint32_t u; } v;
    if (x <= 0.0f) return -1.0e30f;
    v.f = x;
    int e = (int)((v.u >> 23) & 0xff) - 127;
    v.u = (v.u & 0x807fffffu) | 0x3f800000u;
    float m = v.f;
    float t = (m - 1.0f) / (m + 1.0f);
    float t2 = t * t;
    float r = 2.0f * t * (1.0f + t2 * (1.0f / 3.0f + t2 * (1.0f / 5.0f +
              t2 * (1.0f / 7.0f + t2 * (1.0f / 9.0f)))));
    return r + (float)e * 0.6931471805599453f;
}

float expf(float x) {
    if (x > 88.0f) x = 88.0f;
    if (x < -88.0f) x = -88.0f;
    float k = x * 1.4426950408889634f;
    k = (float)(int)(k + (k >= 0.0f ? 0.5f : -0.5f));
    float r = x - k * 0.6931471805599453f;
    float r2 = r * r;
    float s = 1.0f + r + r2 * (0.5f + r * (1.0f / 6.0f + r * (1.0f / 24.0f +
              r * (1.0f / 120.0f + r * (1.0f / 720.0f)))));
    union { float f; uint32_t u; } v;
    v.u = (uint32_t)((int)k + 127) << 23;
    return s * v.f;
}

float powf(float x, float y) {
    if (x < 0.0f) {
        int iy = (int)y;
        float m = expf(y * logf(-x));
        return ((iy & 1) && (float)iy == y) ? -m : m;
    }
    if (x == 0.0f) return y == 0.0f ? 1.0f : 0.0f;
    return expf(y * logf(x));
}

float atanf(float x) {
    int inv = 0, neg = x < 0.0f;
    if (neg) x = -x;
    if (x > 1.0f) { x = 1.0f / x; inv = 1; }
    float x2 = x * x;
    float r = x * (1.0f + x2 * (-1.0f / 3.0f + x2 * (1.0f / 5.0f +
              x2 * (-1.0f / 7.0f + x2 * (1.0f / 9.0f)))));
    if (inv) r = 0.5f * XR_PI_F - r;
    return neg ? -r : r;
}

float atan2f(float y, float x) {
    if (x > 0.0f) return atanf(y / x);
    if (x < 0.0f) return atanf(y / x) + (y >= 0.0f ? XR_PI_F : -XR_PI_F);
    if (y > 0.0f) return 0.5f * XR_PI_F;
    if (y < 0.0f) return -0.5f * XR_PI_F;
    return 0.0f;
}
#endif
