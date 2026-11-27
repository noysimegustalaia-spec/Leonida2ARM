# 01 — ABI, runtime and memory model

Everything in this document is a hard contract. Code that respects it links
against the rest of the project with no glue.

## 1. The guest CPU state

The translated code is a set of C functions with one parameter:

```c
typedef struct { uint8_t b[32]; } vec256;

typedef struct cpu_s {
    uint64_t r[16];      /* rax rcx rdx rbx rsp rbp rsi rdi r8 r9 r10 r11 r12 r13 r14 r15 */
    vec256   v[16];       /* ymm0..ymm15; xmm = low 16 bytes */
    uint64_t rip;         /* RVA of the instruction being executed */
    uint8_t  cf, pf, af, zf, sf, of;
    uint8_t  fault;       /* a guest load/store went out of the arena */
    uint8_t  halt;        /* execution must stop */
    uint8_t *mem;         /* arena base; guest addresses are indexes into it */
    uint64_t mem_size;
    uint64_t teb;         /* RVA used as the gs:/fs: base */
    uint64_t shadow[4096]; uint32_t shadow_n;   /* diagnostic call chain */
    uint64_t iring_t[128]; uint64_t iring_rax[128]; uint32_t iring_n;
    uint64_t halt_target;
} cpu_t;
```

Rules:

* Never assume an offset. Use the struct, or `offsetof` if you must.
* `r[4]` (rsp) is a real guest stack pointer. Native C code must not use the
  guest stack; it has its own.
* A guest function may read or write any `r[]` or `v[]`. The caller treats the
  callee as clobbering all of them except that the ABI-defined return lands in
  `r[0]` / `v[0]`.
* `v[i].b[16..31]` is the upper half of the YMM register. x86 semantics require
  that a 128-bit write zeroes the upper half. The lifter is responsible for
  emitting that; a helper that writes 16 bytes must not be assumed to clear
  bytes 16..31 unless it says so.

## 2. Guest memory

Guest addresses are RVAs into `c->mem[0 .. c->mem_size)`. The arena is a single
512 MiB `.bss` array, so pages are committed lazily by the OS.

| Range | Use |
|---|---|
| `0x00000000 .. SizeOfImage` | flattened image (code + read-only data + data) |
| `0x0C100000 .. 0x0C200000` | native slot addresses, 16-byte stride |
| `0x0C200000 .. 0x0D500000` | synthetic heap: host-side structs and guest cells |
| `0x0D800000 .. 0x1F000000` | guest heap (`VirtualAlloc` family) |
| `mem_size - 0x100000` | synthetic TEB |
| `mem_size - 0x1010` | guest stack top |

Accessors:

```c
uint64_t xr_rd(cpu_t *c, uint64_t addr, int n);   /* n in {1,2,4,8} */
void     xr_wr(cpu_t *c, uint64_t addr, uint64_t v, int n);
```

An out-of-range access sets `c->fault = 1` and returns 0 (the write is dropped).
No exceptions, no longjmp. Callers check `c->fault` at the outermost loop.

Bump allocator for guest-visible host structs:

```c
uint64_t xr_synth_alloc(cpu_t *c, uint64_t n);    /* 16-aligned, zeroed */
uint64_t xr_vtable(cpu_t *c, const unsigned *slot_index, unsigned n);
```

`xr_vtable` writes `n` 8-byte entries, each the pseudo-address of a bound native
slot, and returns the guest address of the table.

## 3. Calling convention as emulated (Windows x64)

| Item | Register |
|---|---|
| integer arg 0 | `r[1]` (rcx) |
| integer arg 1 | `r[2]` (rdx) |
| integer arg 2 | `r[8]` (r8) |
| integer arg 3 | `r[9]` (r9) |
| integer arg 4+ | `[r[4] + 0x28 + 8*(n-4)]` |
| float/double arg 0..3 | low bytes of `v[0..3]` |
| integer return | `r[0]` (rax) |
| float/double return | low bytes of `v[0]` |
| `this` | first integer argument |

`0x28` = 8 bytes of return address plus the 32-byte shadow space. The guest
stack is cleaned by the caller; a native routine must leave `r[4]` exactly as it
found it.

A return value larger than 8 bytes is written through a hidden pointer passed in
`rcx`, and every later argument shifts one register — including `this`.

Varargs: `al` holds the number of vector registers used. It arrives in `r[0]`.

## 4. Native slot bridge

Guest code reaches host code through `call qword ptr [obj + 8*n]`. The pointer
it loads is not translated code and not a C function pointer: it is a
**pseudo-address** in `[0x0C100000, 0x0C200000)`.

```c
#define XR_NATIVE_BASE   0x0C100000ULL
#define XR_NATIVE_STRIDE 16ULL
#define XR_NATIVE_MAX    65536u
typedef void (*xr_native_fn)(cpu_t *c);
extern xr_native_fn xr_native_slots[XR_NATIVE_MAX];

uint64_t xr_native_slot(unsigned i);                 /* address for slot i   */
uint64_t xr_native_bind(unsigned i, xr_native_fn f); /* bind, return address */
int      xr_native_call(cpu_t *c, uint64_t target);  /* 1 if it ran fn(c)    */
```

`xr_indirect()` is what the lifter calls for an indirect `call`/`jmp`. It follows
`jmp rax`, `jmp [rax]`, `jmp [rip+d]` and `jmp rel32` veneers, then tries
`xr_native_call`, then the translated-function dispatch table, and only halts if
all three fail. A host routine reached this way is an ordinary
`void f(cpu_t *c)` that reads its arguments from `c->r[]` / `c->v[]` and writes
its result back.

**The bridge is pointer-free on the guest side.** Never store a C function
pointer in guest memory: clang may sign or relocate it, and the guest may hand it
back. Always store `xr_native_slot(i)`.

## 5. IAT shims

Every imported function has a slot in the guest IAT. The lifter rewrites
`call qword ptr [rip+X]` into a direct call to

```c
void imp_<iat_rva>(cpu_t *c);
```

The shim reads arguments with the same Windows x64 convention and must:

1. write the result to `c->r[0]` (or `c->v[0]`);
2. leave `c->r[4]` unchanged;
3. never `longjmp`, never abort;
4. return a documented failure value instead of inventing success.

Available helpers inside the shim translation unit:

```c
static inline uint64_t A(cpu_t *c, int i);    /* integer arg i  */
static inline void     RAX(cpu_t *c, uint64_t v);
static inline float    F32(cpu_t *c, int i);
static inline double   F64(cpu_t *c, int i);
static inline void     R32(cpu_t *c, float f);
static inline void     R64(cpu_t *c, double d);
```

## 6. Flags and arithmetic

`cf pf af zf sf of` are 0/1 bytes. The lifter emits explicit assignments after
every flag-setting instruction; there is no lazy flag evaluation.

* `lock` prefixes are dropped: the port is single-threaded by contract.
* `cpuid` reports SSE2 only.
* `int 0x29` sets `halt = 1`.
* `hlt` sets `halt = 1`.

## 7. Vector helpers

`runtime.h` carries the instruction semantics as `static inline` functions
prefixed `xr_`, one per operation, written against portable C with
`__builtin_*` where the operation must not be reassociated (notably
`__builtin_fmaf` / `__builtin_fma` for fused multiply-add).

Two rules that are easy to get wrong and expensive to debug:

1. **Aliasing.** A helper may be called with the destination overlapping a
   source. Load every source operand into locals before the first store.
2. **Upper-half zeroing.** A 128-bit write zeroes `b[16..31]`. The *emitter*
   applies it (`zero_upper`) after the helper returns; a helper does not have to
   and must not assume it owns the whole 32 bytes.

## 8. Determinism

The same input bytes must produce the same output bytes. No timestamps, no
pointer values in output, no iteration over hash order, no `rand()` without an
explicit seed held by the caller.
