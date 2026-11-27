/* Minimal declarations for the freestanding wasm32 harness build.
 * Only symbols the linker actually references are pulled in; these headers
 * exist so imports.c can compile without a libc sysroot. */
#ifndef XR_WASM_MATH_H
#define XR_WASM_MATH_H
float atan2f(float, float);
double atan2(double, double);
float sqrtf(float);
double sqrt(double);
float sinf(float);
float cosf(float);
float tanf(float);
float powf(float, float);
float logf(float);
float expf(float);
float fmodf(float, float);
float floorf(float);
float ceilf(float);
float roundf(float);
float fabsf(float);
float fminf(float, float);
float fmaxf(float, float);
#endif
