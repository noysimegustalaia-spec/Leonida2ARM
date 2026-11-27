# PROJECT STATE — static x86-64 → C99 → ARM64/Vulkan port

## 1. What this is

A static recompilation of an x86-64 Windows game binary into portable C99, to be
built for ARM64/Android and rendered through Vulkan. The binary is never run as
x86 code: every function is lifted to C at build time, and the C is compiled by
clang for `aarch64-linux-android21`.

Nothing here contains game assets, the original executable, or any address of
it. The numbers below are measurements taken from the binary (function counts,
call-site histograms, API surface), not estimates.

## 2. Measured facts

| Fact | Value |
|---|---|
| Functions with `.pdata` entry | 299,257 |
| `.text` size | 99,875,174 B |
| Functions translated (current closure) | 26,270 |
| Emitted C translation unit | 105,366,299 B |
| Translation failures | 1 (`0x4e99360`, `vbroadcastss`, KeyError) |
| IAT slots | 587 |
| IAT slots implemented (HLE shims) | 103 |
| D3D12 COM interfaces mapped | 13 |
| Interface/slot pairs with a generated thunk | 263 (13 interfaces) |
| Virtual-call sites found | 4,200 |
| Sites in IUnknown/ID3D12Object slots 0..6 | 47.6 % |
| Sites with no resolvable vtable | 557 (13.3 %) |
| Draw calls reaching the GPU | **0** |
| Unique DXBC shaders | 8,145 |
| Translated to SPIR-V | 7,751 (95.2 %) |
| Sample of 100: translated / valid | 93/93 translated, 73 valid for Vulkan 1.1 |
| Mesh-stage shaders in the sample | 20, all rejected by the 1.1 validator |

Target device (measured earlier, currently disconnected): Adreno 642L,
Vulkan 1.1.128, Android 16 / SDK 36, 90 Hz. No `VK_EXT_mesh_shader`.
Budget used for design: 480p, 33.33 ms frame, 27 ms target, 2.1 GB/s.

## 3. Architecture

```
 shipped x86-64 code
        │  static lift (build time)
        ▼
 f_<rva>(cpu_t *c)                    26,269 C functions, 105 MB
        │  runtime.h: registers, flags, xr_rd/xr_wr, xr_indirect
        ├── direct call  → f_<rva>(c)
        ├── indirect call→ xr_indirect(c, target) → dispatch table
        └── IAT call     → imp_<iat_rva>(c) → imports.c (103 real shims)
                                   │
                                   ├── kernel32/user32 subset (registry, memory)
                                   ├── guest heap  XR_GMEM_BASE..XR_GMEM_END
                                   └── D3D12
                                        ├── com.c      host-side object model
                                        ├── proxy.c    guest cells + dispatch + record   ← MISSING
                                        ├── state_tables.c  D3D12→Vulkan enums (done)
                                        ├── barriers.c      resource states        ← MISSING
                                        ├── rootsig.c       root signature blobs   ← MISSING
                                        └── backend.c       Vulkan recorder/executor ← MISSING
```

## 4. ABI contract (this is what every packet must respect)

```c
typedef struct { uint8_t b[32]; } vec256;

typedef struct cpu_s {
    uint64_t r[16];   /* rax rcx rdx rbx rsp rbp rsi rdi r8 r9 r10 r11 r12 r13 r14 r15 */
    vec256   v[16];   /* ymm0..ymm15, xmm = low 128 bits */
    uint64_t rip;     /* RVA of the current instruction */
    uint8_t  cf, pf, af, zf, sf, of;
    uint8_t  fault, halt;
    uint8_t *mem;     /* 512 MiB synthetic address space */
    uint64_t mem_size;
    uint64_t teb;     /* RVA of synthetic TEB (gs:/fs: base) */
    uint64_t shadow[4096]; uint32_t shadow_n;   /* diagnostic call chain */
    uint64_t iring_t[128]; uint64_t iring_rax[128]; uint32_t iring_n;
    uint64_t halt_target;
} cpu_t;

uint64_t xr_rd(cpu_t *c, uint64_t addr, int n);
void     xr_wr(cpu_t *c, uint64_t addr, uint64_t v, int n);
int      xr_indirect(cpu_t *c, uint64_t target);
void    *xr_alloc(uint64_t bytes);
typedef void (*xr_native_fn)(cpu_t *c);
```

Windows x64 convention as emulated:

- integer args: `rcx, rdx, r8, r9`, then `[rsp+0x28]`, `[rsp+0x30]`, ...
  (0x28 = 8 return address + 32-byte shadow space).
- float args 0..3: low 32/64 bits of `xmm0..xmm3` = `c->v[0..3].b[0..]`.
- return: `rax` (`c->r[0]`), or `xmm0` (`c->v[0]`).
- a struct larger than 8 bytes is returned through a hidden pointer passed in
  `rcx`; every later argument shifts one register, including `this`.

D3D12 object model (`com.h`):

```c
typedef struct { uint32_t a; uint16_t b, c; uint8_t d[8]; } px_iid;
typedef int32_t px_hresult;
typedef void (*px_fn)(void);

struct px_com {
    const px_fn *vt; long refs; const px_iid *iid;
    int kind, live; void *extra; uint64_t aux;
    uint16_t name[64]; uint32_t npd; px_priv pd[16];
};

void   px_com_init(void);
px_com *px_object(int kind);      /* refs = 1, NULL on exhaustion */
px_fn  px_vtable(int kind, unsigned slot);
unsigned px_vtable_slots(int kind);
int    px_slot_is_stub(int kind, unsigned slot);
int    px_slot_sret(int kind, unsigned slot);
```

The guest never sees a `px_com*`. It sees a **16-byte cell** in the synthetic
heap: `{ const void *vt; uint64_t id; }`. `vt` points at the native slot table,
so a guest `call qword ptr [obj+8*n]` lands in the native thunk for slot `n`.
`proxy.c` owns the cell<->object mapping and the dispatch.

## 5. What exists, what is missing

| Piece | State |
|---|---|
| Lifter (`recomp.py`) | working, 26,269 emitted / 26,270 requested |
| Jump-table resolution | working (`switch` with one `case` per target) |
| Runtime + 282 `xr_` helpers | working, compiles for aarch64 |
| IAT HLE | 103 / 587 |
| Guest heap (`VirtualAlloc` family) | working, 280 MiB range allocator |
| D3D12 COM host model | working, 251 self-checks |
| D3D12→Vulkan state tables | working, 70 vectors |
| **`proxy.c` (cells + dispatch + call recording)** | **missing — 0 draws** |
| `barriers.c` (resource-state translation) | missing |
| `rootsig.c` (serialized root signature) | missing |
| `backend.c` (Vulkan recorder → real Vulkan) | missing |
| Frame/pass planner | missing |
| Mesh-stage lowering for Vulkan 1.1 | missing (9,282 shaders affected) |

## 6. Rules for anything you write for this project

1. C99. No Windows, D3D12 or Vulkan headers. Declare every type and constant.
2. No allocation on the hot path unless the interface says so; fixed arrays.
3. Single-threaded by contract. No atomics, no locks.
4. Never trust a count or an offset read from a blob: validate against the
   buffer length before using it.
5. Mark every value you are not certain of with `UNVERIFIED`.
6. Determinism: identical input bytes must produce identical output bytes. No
   timestamps, no pointer values, no iteration over hash order.
7. A failure must return an error code, never abort and never write past the
   caller's buffer.

## 7. Where each piece lives

| Piece | Path in this packet | Status |
|---|---|---|
| Lifter (x86-64 → C) | `src/recomp.py` | working |
| ISA admission audit | `tests/isa_audit.py`, `data/isa_audit_*.json` | working |
| CPU/vector runtime | `src/runtime.h` (header-only) | working, tested against AVX2 hardware |
| Runtime differential tests | `tests/diff_parity.c`, `tests/audit_runtime.c`, `tests/vcmp_emit_test.py` | `fails=0` |
| Host harness (512 MiB arena, TEB) | `src/harness_android.c`, `src/nolibc.c` | working |
| Windows iteration build | `src/build_win.ps1`, `src/grow.ps1` | working |
| IAT shims (103 of 587) | `src/imports.c`, `src/imports.h`, `src/gen_imports.py` | working subset |
| Import map (input to the lifter) | `data/imports.json` | measured |
| D3D12 object model | `src/com.c`, `src/com.h`, `tests/com_test.c` | 251 checks pass |
| COM slot tables (generated) | `src/proxy_gen.c`, `src/vtables.h`, `data/vtables.json` | measured |
| Proxy: cells, dispatch, recording | `src/proxy.h` + `responses/task2_proxy/proxy.c` | 16 checks pass |
| D3D12→Vulkan enums | `src/state_tables.c`, `src/state_tables.h`, `data/state_tables_ref.txt` | 70 vectors pass |
| Resource barriers | `responses/task3_barriers/barriers.c` | 380 checks pass |
| Root signature parser | `responses/task4_rootsig/rootsig.c` | 107 checks pass |
| Deterministic command stream | `responses/task5_cmdbuf/cmdbuf.c` | 62 checks pass |
| Extra IAT shims (39 slots) | `responses/task1_shims/imports_extra.c` | 181 checks pass, not yet linked |
| Vulkan backend / frame planner | not in this packet | **missing** |
| Translated game code | **not in this packet** (`recomp.c`, 105 MB) | generated |
| Mapped image | **not in this packet** (`image.bin`, 201 MB) | build artifact |

### Why the big artifacts are not here

`recomp.c` is 105,366,299 B of machine-generated C with 26,269 functions; the
mapped image is 201,773,056 B. No model can read either, and neither is needed
for the five tasks: every constant they encode is either in `src/` or in
`data/state_tables_ref.txt`, and `samples/emit_sample.c` shows ten real
translated functions, including the one with the resolved 34-way jump table.
Both are reproducible from the lifter plus the shipped binary, which stays with
the project owner.
