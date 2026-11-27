// Hand-written AArch64 NEON for the execution layer.
//
// Why assembly and not intrinsics: the C intrinsics in neon_math.h already
// produce good code, so this file is not here to beat the compiler at mat4
// multiplication. It is here for the three things a C++ compiler will not give
// us with a guarantee:
//
//   1. A fixed, auditable instruction sequence on the hot path (no PLT, no
//      stack frame, no spills) that we can diff against the intrinsics.
//   2. Explicit cache prefetch (PRFM). The hugepage path is dead on this
//      kernel, so software prefetch is the replacement and it must be
//      predictable, not whatever the prefetcher heuristic decides.
//   3. A place to put the futex/park spin sequence once the scheduler patch
//      lands, where instruction ordering matters.
//
// Storage is column-major, matching GLSL/SPIR-V: m[col * 4 + row]. Every
// routine is a leaf: it touches only x0-x2 and v0-v19, so it needs no frame and
// no callee-saved registers.
//
// Verified offline by assembling with the NDK clang and disassembling; verified
// on device by p0::runNeonSelfTest(), which compares every routine against the
// scalar reference and logs the max error.

    .text
    .arch armv8-a
    .p2align 2

// ---------------------------------------------------------------------------
// void phase0_mat4_mul_asm(float* out, const float* a, const float* b)
//   x0 = out, x1 = a, x2 = b        out = a * b
//
// One output column is a linear combination of a's four columns, so each
// column is one FMUL plus three FMLA and needs no horizontal add. All four
// results stay in registers until the end, so out may alias a or b exactly like
// the scalar reference does.
// ---------------------------------------------------------------------------
    .global phase0_mat4_mul_asm
    .type   phase0_mat4_mul_asm, %function
phase0_mat4_mul_asm:
    ldp     q0, q1, [x1]            // a0 = a[0..3], a1 = a[4..7]
    ldp     q2, q3, [x1, #32]       // a2 = a[8..11], a3 = a[12..15]

    ldr     q4, [x2]                // b column 0
    fmul    v16.4s, v0.4s, v4.s[0]
    fmla    v16.4s, v1.4s, v4.s[1]
    fmla    v16.4s, v2.4s, v4.s[2]
    fmla    v16.4s, v3.4s, v4.s[3]

    ldr     q5, [x2, #16]           // b column 1
    fmul    v17.4s, v0.4s, v5.s[0]
    fmla    v17.4s, v1.4s, v5.s[1]
    fmla    v17.4s, v2.4s, v5.s[2]
    fmla    v17.4s, v3.4s, v5.s[3]

    ldr     q6, [x2, #32]           // b column 2
    fmul    v18.4s, v0.4s, v6.s[0]
    fmla    v18.4s, v1.4s, v6.s[1]
    fmla    v18.4s, v2.4s, v6.s[2]
    fmla    v18.4s, v3.4s, v6.s[3]

    ldr     q7, [x2, #48]           // b column 3
    fmul    v19.4s, v0.4s, v7.s[0]
    fmla    v19.4s, v1.4s, v7.s[1]
    fmla    v19.4s, v2.4s, v7.s[2]
    fmla    v19.4s, v3.4s, v7.s[3]

    stp     q16, q17, [x0]
    stp     q18, q19, [x0, #32]
    ret
    .size   phase0_mat4_mul_asm, . - phase0_mat4_mul_asm

// ---------------------------------------------------------------------------
// void phase0_transform_vec4_asm(float* out, const float* m, const float* p)
//   x0 = out, x1 = m, x2 = p        out = m * p
//
// Four scalar loads and three FMLAs. Deliberately not using LD1R here: the
// broadcast-by-element form avoids four extra register moves.
// ---------------------------------------------------------------------------
    .global phase0_transform_vec4_asm
    .type   phase0_transform_vec4_asm, %function
phase0_transform_vec4_asm:
    ldp     q0, q1, [x1]
    ldp     q2, q3, [x1, #32]
    ldr     s4, [x2]
    ldr     s5, [x2, #4]
    ldr     s6, [x2, #8]
    ldr     s7, [x2, #12]

    fmul    v16.4s, v0.4s, v4.s[0]
    fmla    v16.4s, v1.4s, v5.s[0]
    fmla    v16.4s, v2.4s, v6.s[0]
    fmla    v16.4s, v3.4s, v7.s[0]

    str     q16, [x0]
    ret
    .size   phase0_transform_vec4_asm, . - phase0_transform_vec4_asm

// ---------------------------------------------------------------------------
// void phase0_mat4_mul_palette_asm(float* out, const float* a,
//                                  const float* b, int n)
//   x0 = out, x1 = a, x2 = b, w3 = n      out[i] = a * b[i], i < n
//
// The shape the shadow pass and the per-object loop use: one view-projection
// times a batch of model matrices, and the skinning pre-multiply (one model
// matrix times a whole bone palette). `a` is loaded once outside the loop;
// only `b` and `out` advance, so the loop body is 4 loads + 16 FMA + 2 stores.
// ---------------------------------------------------------------------------
    .global phase0_mat4_mul_palette_asm
    .type   phase0_mat4_mul_palette_asm, %function
phase0_mat4_mul_palette_asm:
    cmp     w3, #0
    b.le    2f

    ldp     q0, q1, [x1]            // a0 = a[0..3], a1 = a[4..7]
    ldp     q2, q3, [x1, #32]       // a2, a3
1:
    ldr     q4, [x2]
    fmul    v16.4s, v0.4s, v4.s[0]
    fmla    v16.4s, v1.4s, v4.s[1]
    fmla    v16.4s, v2.4s, v4.s[2]
    fmla    v16.4s, v3.4s, v4.s[3]
    str     q16, [x0]

    ldr     q4, [x2, #16]
    fmul    v16.4s, v0.4s, v4.s[0]
    fmla    v16.4s, v1.4s, v4.s[1]
    fmla    v16.4s, v2.4s, v4.s[2]
    fmla    v16.4s, v3.4s, v4.s[3]
    str     q16, [x0, #16]

    ldr     q4, [x2, #32]
    fmul    v16.4s, v0.4s, v4.s[0]
    fmla    v16.4s, v1.4s, v4.s[1]
    fmla    v16.4s, v2.4s, v4.s[2]
    fmla    v16.4s, v3.4s, v4.s[3]
    str     q16, [x0, #32]

    ldr     q4, [x2, #48]
    fmul    v16.4s, v0.4s, v4.s[0]
    fmla    v16.4s, v1.4s, v4.s[1]
    fmla    v16.4s, v2.4s, v4.s[2]
    fmla    v16.4s, v3.4s, v4.s[3]
    str     q16, [x0, #48]

    add     x0, x0, #64
    add     x2, x2, #64
    subs    w3, w3, #1
    b.ne    1b
2:
    ret
    .size   phase0_mat4_mul_palette_asm, . - phase0_mat4_mul_palette_asm

// ---------------------------------------------------------------------------
// void phase0_prefetch_asm(const void* p, int lines, int stride)
//   x0 = p, w1 = lines, w2 = stride in bytes
//
// PRFM PLDL1KEEP / PLDL2KEEP. The streaming layer walks a small set of large
// buffers; issuing the line ahead of the load is the only cache control this
// kernel gives us (hugepages are unavailable). PRFM cannot fault, so an
// over-read past the end of a mapping is harmless.
// ---------------------------------------------------------------------------
    .global phase0_prefetch_asm
    .type   phase0_prefetch_asm, %function
phase0_prefetch_asm:
    cmp     w1, #0
    b.le    2f
    sxtw    x2, w2
1:
    prfm    pldl1keep, [x0]
    add     x0, x0, x2
    subs    w1, w1, #1
    b.ne    1b
2:
    ret
    .size   phase0_prefetch_asm, . - phase0_prefetch_asm

// ---------------------------------------------------------------------------
// void phase0_prefetch_l2_asm(const void* p, int lines, int stride)
// ---------------------------------------------------------------------------
    .global phase0_prefetch_l2_asm
    .type   phase0_prefetch_l2_asm, %function
phase0_prefetch_l2_asm:
    cmp     w1, #0
    b.le    2f
    sxtw    x2, w2
1:
    prfm    pldl2keep, [x0]
    add     x0, x0, x2
    subs    w1, w1, #1
    b.ne    1b
2:
    ret
    .size   phase0_prefetch_l2_asm, . - phase0_prefetch_l2_asm

// ---------------------------------------------------------------------------
// void phase0_park_asm(int spins)
//   w0 = spins
//
// Spin-then-yield. This is the shape the scheduler patch needs: a bounded
// spin with an ISB-free body (YIELD is a hint, not a barrier) so a lock held
// for a few hundred cycles never enters the kernel. The futex path stays in
// C++ because it needs a syscall; this only covers the short case.
// ---------------------------------------------------------------------------
    .global phase0_park_asm
    .type   phase0_park_asm, %function
phase0_park_asm:
    cmp     w0, #0
    b.le    2f
1:
    yield
    subs    w0, w0, #1
    b.ne    1b
2:
    ret
    .size   phase0_park_asm, . - phase0_park_asm

    .section .note.GNU-stack,"",%progbits
