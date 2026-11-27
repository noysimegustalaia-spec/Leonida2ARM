#pragma once
// ARM64 NEON math for the execution layer.
//
// Phase 0 draws one terrain mesh, so these routines are not the frame
// bottleneck yet; they exist because every per-frame matrix in the real port
// (camera, 2 shadow cascades, per-object model matrices, culling) goes through
// this shape, and because the scalar and NEON paths must be proven equal
// before anything is allowed to depend on the NEON one.
//
// The self-test runs at startup on the device and logs the max error and the
// measured speedup, so "NEON works" is a number in logcat, not a claim.
//
// Storage is column-major, matching GLSL/SPIR-V: m[col * 4 + row].
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>

#if defined(__aarch64__)
#include <arm_neon.h>
#define P0_NEON 1
#else
#define P0_NEON 0
#endif

// Hand-written AArch64 in neon_math_asm.S. Same contract as the C versions.
#if P0_NEON
extern "C" {
void phase0_mat4_mul_asm(float* out, const float* a, const float* b);
void phase0_transform_vec4_asm(float* out, const float* m, const float* p);
void phase0_mat4_mul_palette_asm(float* out, const float* a, const float* b,
                                 int n);
void phase0_prefetch_asm(const void* p, int lines, int stride);
void phase0_prefetch_l2_asm(const void* p, int lines, int stride);
void phase0_park_asm(int spins);
}
#endif

namespace p0 {

// Set once by runNeonSelfTest(). If the assembly disagrees with the scalar
// reference on this device, every caller keeps using the intrinsics instead of
// drawing with a wrong matrix.
inline bool gNeonUseAsm = true;

// ---------------------------------------------------------------- scalar --
inline void mat4MulRef(float* out, const float* a, const float* b) {
    float t[16];
    for (int c = 0; c < 4; ++c) {
        for (int r = 0; r < 4; ++r) {
            t[c * 4 + r] = a[0 * 4 + r] * b[c * 4 + 0] +
                           a[1 * 4 + r] * b[c * 4 + 1] +
                           a[2 * 4 + r] * b[c * 4 + 2] +
                           a[3 * 4 + r] * b[c * 4 + 3];
        }
    }
    std::memcpy(out, t, sizeof(t));
}

inline void transformVec4Ref(const float* m, const float* p, float* out) {
    float t[4];
    for (int r = 0; r < 4; ++r) {
        t[r] = m[0 * 4 + r] * p[0] + m[1 * 4 + r] * p[1] +
               m[2 * 4 + r] * p[2] + m[3 * 4 + r] * p[3];
    }
    std::memcpy(out, t, sizeof(t));
}

// --------------------------------------------------------------- NEON -----
#if P0_NEON

// out = a * b. One output column is a linear combination of a's four columns,
// so each column is four broadcast-FMA steps and needs no horizontal add.
inline void mat4MulNeon(float* out, const float* a, const float* b) {
    float t[16];
    const float32x4_t a0 = vld1q_f32(a + 0);
    const float32x4_t a1 = vld1q_f32(a + 4);
    const float32x4_t a2 = vld1q_f32(a + 8);
    const float32x4_t a3 = vld1q_f32(a + 12);

    for (int c = 0; c < 4; ++c) {
        const float32x4_t bc = vld1q_f32(b + c * 4);
        float32x4_t r = vmulq_laneq_f32(a0, bc, 0);
        r = vfmaq_laneq_f32(r, a1, bc, 1);
        r = vfmaq_laneq_f32(r, a2, bc, 2);
        r = vfmaq_laneq_f32(r, a3, bc, 3);
        vst1q_f32(t + c * 4, r);
    }
    // Copy through a local so out may alias a or b, same contract as the
    // scalar version.
    std::memcpy(out, t, sizeof(t));
}

inline void transformVec4Neon(const float* m, const float* p, float* out) {
    const float32x4_t c0 = vld1q_f32(m + 0);
    const float32x4_t c1 = vld1q_f32(m + 4);
    const float32x4_t c2 = vld1q_f32(m + 8);
    const float32x4_t c3 = vld1q_f32(m + 12);

    float32x4_t r = vmulq_n_f32(c3, p[3]);
    r = vmlaq_n_f32(r, c0, p[0]);
    r = vmlaq_n_f32(r, c1, p[1]);
    r = vmlaq_n_f32(r, c2, p[2]);
    vst1q_f32(out, r);
}

// ------------------------------------------------------------- assembly ---
inline void mat4MulAsm(float* out, const float* a, const float* b) {
    phase0_mat4_mul_asm(out, a, b);
}

inline void transformVec4Asm(const float* m, const float* p, float* out) {
    phase0_transform_vec4_asm(out, m, p);
}

// out[i] = a * b[i]; the shape the skinning palette and the per-object loop use.
inline void mat4MulPaletteAsm(float* out, const float* a, const float* b,
                              int n) {
    phase0_mat4_mul_palette_asm(out, a, b, n);
}

// Pull `lines` cache lines spaced `stride` bytes apart towards L1 / L2. PRFM
// cannot fault, so an over-read is harmless; that is why the streaming layer
// can call this without clamping.
inline void prefetchL1(const void* p, int lines, int stride) {
    phase0_prefetch_asm(p, lines, stride);
}

inline void prefetchL2(const void* p, int lines, int stride) {
    phase0_prefetch_l2_asm(p, lines, stride);
}

// Bounded YIELD spin for the short case of a lock. The long case must park on a
// futex; spinning there would burn the little cores the audio thread needs.
inline void park(int spins) {
    phase0_park_asm(spins);
}

#endif  // P0_NEON

// --------------------------------------------------------------- public ---
inline void mat4Mul(float* out, const float* a, const float* b) {
#if P0_NEON
    if (gNeonUseAsm) {
        mat4MulAsm(out, a, b);
    } else {
        mat4MulNeon(out, a, b);
    }
#else
    mat4MulRef(out, a, b);
#endif
}

inline void transformVec4(const float* m, const float* p, float* out) {
#if P0_NEON
    if (gNeonUseAsm) {
        transformVec4Asm(m, p, out);
    } else {
        transformVec4Neon(m, p, out);
    }
#else
    transformVec4Ref(m, p, out);
#endif
}

// Batch form: out[i] = a * b[i]. The scalar fallback is a loop so the
// comparison on device is against the same shape, not against one matrix.
inline void mat4MulPalette(float* out, const float* a, const float* b, int n) {
#if P0_NEON
    if (gNeonUseAsm) {
        mat4MulPaletteAsm(out, a, b, n);
        return;
    }
#endif
    for (int i = 0; i < n; ++i) {
        mat4MulRef(out + i * 16, a, b + i * 16);
    }
}

// Affine point transform: (x,y,z,1), returns xyz. Used for AABB corners.
inline void transformPoint3(const float* m, const float* p, float* out) {
    float in[4] = {p[0], p[1], p[2], 1.0f};
    float r[4];
    transformVec4(m, in, r);
    out[0] = r[0];
    out[1] = r[1];
    out[2] = r[2];
}

// ------------------------------------------------------------- self-test --
struct NeonSelfTest {
    bool   haveNeon = P0_NEON != 0;
    bool   pass = false;          // intrinsics agree with the scalar reference
    bool   asmPass = false;       // assembly agrees with the scalar reference
    bool   asmUsed = false;       // what the rest of the app ended up calling
    float  maxErr = 0.0f;         // intrinsics vs scalar
    float  asmErr = 0.0f;         // assembly vs scalar
    float  paletteErr = 0.0f;     // batch asm vs scalar
    double refMs = 0.0;
    double neonMs = 0.0;
    double asmMs = 0.0;
    double paletteRefMs = 0.0;
    double paletteAsmMs = 0.0;
    int    iterations = 0;
};

// Deterministic LCG so two runs on two devices compare the same inputs.
inline float neonTestNext(uint32_t& s) {
    s = s * 1664525u + 1013904223u;
    return ((float)(s >> 8) / 16777216.0f) * 2.0f - 1.0f;
}

inline NeonSelfTest runNeonSelfTest(int iters = 5000) {
    NeonSelfTest r;
    r.iterations = iters;

    uint32_t s = 0x12345678u;
    float a[16], b[16], ref[16], got[16], p[4], refP[4], gotP[4];
    for (int i = 0; i < 16; ++i) {
        a[i] = neonTestNext(s);
        b[i] = neonTestNext(s);
    }
    for (int i = 0; i < 4; ++i) p[i] = neonTestNext(s);

    mat4MulRef(ref, a, b);
    transformVec4Ref(a, p, refP);

#if P0_NEON
    mat4MulNeon(got, a, b);
    transformVec4Neon(a, p, gotP);

    float err = 0.0f;
    for (int i = 0; i < 16; ++i) err = std::fmax(err, std::fabs(ref[i] - got[i]));
    for (int i = 0; i < 4; ++i) err = std::fmax(err, std::fabs(refP[i] - gotP[i]));
    r.maxErr = err;
    // FP32 FMA vs separate mul+add: a few ULP is expected, 1e-5 is generous
    // for values in [-4, 4].
    r.pass = err < 1e-5f;

    // ---- assembly path, same inputs, same reference -----------------------
    mat4MulAsm(got, a, b);
    transformVec4Asm(a, p, gotP);

    float aerr = 0.0f;
    for (int i = 0; i < 16; ++i) aerr = std::fmax(aerr, std::fabs(ref[i] - got[i]));
    for (int i = 0; i < 4; ++i) aerr = std::fmax(aerr, std::fabs(refP[i] - gotP[i]));
    r.asmErr = aerr;
    r.asmPass = aerr < 1e-5f;
    r.asmUsed = r.asmPass;
    gNeonUseAsm = r.asmPass;

    // ---- batch path: out[i] = a * b[i] ------------------------------------
    float palB[16 * 8], palRef[16 * 8], palGot[16 * 8];
    for (int i = 0; i < 16 * 8; ++i) palB[i] = neonTestNext(s);
    // Reference by hand: the dispatcher would already take the asm path.
    for (int i = 0; i < 8; ++i) mat4MulRef(palRef + i * 16, a, palB + i * 16);
    mat4MulPaletteAsm(palGot, a, palB, 8);

    float perr = 0.0f;
    for (int i = 0; i < 16 * 8; ++i) perr = std::fmax(perr, std::fabs(palRef[i] - palGot[i]));
    r.paletteErr = perr;

    volatile float sink = 0.0f;
    auto t0 = std::chrono::steady_clock::now();
    for (int i = 0; i < iters; ++i) {
        mat4MulRef(ref, a, b);
        sink = sink + ref[0];
    }
    auto t1 = std::chrono::steady_clock::now();
    for (int i = 0; i < iters; ++i) {
        mat4MulNeon(got, a, b);
        sink = sink + got[0];
    }
    auto t2 = std::chrono::steady_clock::now();
    for (int i = 0; i < iters; ++i) {
        mat4MulAsm(got, a, b);
        sink = sink + got[0];
    }
    auto t3 = std::chrono::steady_clock::now();

    // Batch timing uses the palette shape, which is what the port calls.
    const int batch = 8;
    auto t4 = std::chrono::steady_clock::now();
    for (int i = 0; i < iters / 8; ++i) {
        for (int j = 0; j < batch; ++j) mat4MulRef(palRef + j * 16, a, palB + j * 16);
        sink = sink + palRef[0];
    }
    auto t5 = std::chrono::steady_clock::now();
    for (int i = 0; i < iters / 8; ++i) {
        mat4MulPaletteAsm(palGot, a, palB, batch);
        sink = sink + palGot[0];
    }
    auto t6 = std::chrono::steady_clock::now();

    r.refMs = std::chrono::duration<double, std::milli>(t1 - t0).count();
    r.neonMs = std::chrono::duration<double, std::milli>(t2 - t1).count();
    r.asmMs = std::chrono::duration<double, std::milli>(t3 - t2).count();
    r.paletteRefMs = std::chrono::duration<double, std::milli>(t5 - t4).count();
    r.paletteAsmMs = std::chrono::duration<double, std::milli>(t6 - t5).count();
    (void)sink;
#else
    std::memcpy(got, ref, sizeof(ref));
    std::memcpy(gotP, refP, sizeof(refP));
    r.maxErr = 0.0f;
    r.pass = false;   // this build has no NEON path
    r.asmPass = false;
    r.asmUsed = false;
    gNeonUseAsm = false;
#endif

    return r;
}

}  // namespace p0
