# 04 — Module contracts

Four modules are missing. Each one is specified here as an exact C99 surface so
that an implementation can be dropped into the tree without adapting anything
else.

Common rules for all four:

* C99 only. No `<windows.h>`, no `<d3d12.h>`, no `<vulkan.h>`, no libc beyond
  `<string.h>`/`<stdint.h>`/`<stddef.h>`.
* No `malloc` on the call path; fixed arrays with a documented capacity.
* Single-threaded. No atomics, no locks, no `static` mutable state that a test
  cannot reset with one documented call.
* Every read of a count/offset from a blob is bounds-checked first.
* Deterministic output. No pointers, timestamps or hash order in output.
* Any value not established by a document or a measurement is marked
  `UNVERIFIED` in a comment, and has a defined fallback.

---

## §1 Shared types

Already in the tree, reproduced so this document stands alone:

```c
typedef struct { uint32_t a; uint16_t b, c; uint8_t d[8]; } px_iid;
typedef int32_t  px_hresult;
typedef void   (*px_fn)(void);

typedef struct { uint32_t data1; uint32_t data2; uint64_t data3; } px_guid;
typedef struct {
    uint32_t kind;        /* 0 buffer, 1 texture1d, 2 texture2d, 3 texture3d */
    uint32_t misc, misc2;
    uint64_t alignment;
    uint64_t width;       /* bytes for a buffer */
    uint32_t height, depth_or_array;
    uint32_t mip_levels, sample_count, sample_quality;
    uint32_t format, dimension, layout;
    uint32_t flags;
} px_resource_desc;
```

`com.h` owns the host object; do not change it:

```c
struct px_com {
    const px_fn *vt; long refs; const px_iid *iid;
    int kind, live; void *extra; uint64_t aux;
    uint16_t name[64]; uint32_t npd; px_priv pd[16];
};

void   px_com_init(void);
px_com *px_object(int kind);          /* refs = 1, NULL when exhausted */
px_fn  px_vtable(int kind, unsigned slot);
unsigned px_vtable_slots(int kind);
int    px_slot_is_stub(int kind, unsigned slot);
int    px_slot_sret(int kind, unsigned slot);
unsigned px_slot_calls(int kind, int slot);
```

Kinds: `PX_K_QUEUE, PX_K_ALLOC, PX_K_LIST, PX_K_PSO, PX_K_ROOTSIG, PX_K_HEAP,
PX_K_RESOURCE, PX_K_FENCE, PX_K_DEVICE, PX_K_QUERYHEAP, PX_K_CMDSIG,
PX_K_STATEOBJ`.

---

## §2 `proxy.c` — guest cells, dispatch, recording

### 2.1 Data

```c
#define PX_CELL_MAX 4096

typedef struct {
    uint64_t  cell;      /* guest RVA of the 16-byte cell, 0 = free */
    px_com   *obj;
    uint16_t  iface;     /* index into px_ifaces[] */
    uint16_t  dead;
} px_ent;

typedef struct {
    uint32_t seq;
    uint16_t iface, slot;
    uint16_t sret;       /* 1 when the method returns a struct by value */
    uint32_t id;         /* cell id, 0 = cell was not recognised */
    uint64_t this_rva;   /* value of rcx at entry, before any sret shift */
    uint64_t a[4];       /* rcx, rdx, r8, r9 at entry */
    uint64_t ret;
} px_call;

const px_call *px_calls(unsigned *count);   /* oldest first, ring order */
void           px_calls_reset(void);
px_com        *px_cell_obj(cpu_t *c, uint64_t cell);
int            px_cell_iface(cpu_t *c, uint64_t cell);   /* -1 unknown */
unsigned       px_live_count(void);
```

The cell is exactly 16 bytes: `{ uint64_t vt_rva; uint64_t id; }`. `id` is the
1-based entry index. `vt_rva` is a guest address of a table of 8-byte
pseudo-addresses produced by `xr_vtable`.

### 2.2 `px_init`

1. `px_com_init()`.
2. For `i` in `[0, px_thunk_count)`, `xr_native_bind(i, px_thunks[i])`.
3. Copy `px_ifaces[f].indices[0..nslots)` through `xr_vtable` lazily in
   `px_new` (the address depends on the arena), or eagerly if the arena is
   ready. Document which.
4. Idempotent: a second call must not double-bind or leak.

### 2.3 `px_new`

```c
uint64_t px_new(cpu_t *c, int iface);
```

* `iface` out of range → return 0, no state change.
* `kind = px_kind_for_iface[iface]`:
  `0→PX_K_ALLOC, 1→PX_K_QUEUE, 2→PX_K_CMDSIG, 3→PX_K_HEAP, 4→PX_K_DEVICE,
   5→PX_K_FENCE, 6→PX_K_LIST, 7→PX_K_PSO, 8→PX_K_QUERYHEAP, 9→PX_K_RESOURCE,
   10→PX_K_ROOTSIG, 11→PX_K_STATEOBJ, 12→PX_K_STATEOBJ` (properties share the
  state object; `UNVERIFIED`, revisit when a state object is actually created).
* `px_object(kind)` NULL → return 0.
* Allocate the vtable and the cell with `xr_synth_alloc`. If either is 0, release
  the object and return 0.
* Write `vt_rva` at `cell+0` and `id` at `cell+8` with `xr_wr`.
* Return `cell`.

### 2.4 `px_dispatch`

```c
void px_dispatch(cpu_t *c, int iface, int slot);
```

1. `this_rva = c->r[1]`. Resolve `id` from `xr_rd(c, this_rva + 8, 8)`.
2. Validate: `1 <= id <= PX_CELL_MAX`, entry live, `entry.iface == iface`,
   `slot < px_ifaces[iface].nslots`. On failure trace once, set `r[0] = 0` and
   return **without** recording (a bad call is not a call).
3. **Struct return:** if `px_slot_sret(kind, slot)` is 1, the real `this` is in
   `r[2]` and the out pointer is `r[1]`. Resolve `this_rva` from `r[2]` in that
   case, and shift the logical argument view by one register.
4. Run the handler (table in §2.6). A handler returns `px_hresult` and may write
   the out parameters.
5. Append one `px_call` with the **entry** values of `r[1..3]`, `r[8]`, `ret =
   r[0]` after the handler.
6. Handlers may only write `c->r[0]`, `c->v[0]`, `c->fault`, `c->halt`. They must
   leave `c->r[4]` untouched.

### 2.5 Argument helpers

```c
uint64_t px_arg(cpu_t *c, int n);            /* 0..3 register, 4+ stack at r[4]+0x28+8*(n-4) */
double   px_arg_f64(cpu_t *c, int n);        /* v[n] */
float    px_arg_f32(cpu_t *c, int n);
int      px_out(cpu_t *c, uint64_t rva, const void *src, unsigned len);
int      px_out_u64(cpu_t *c, uint64_t rva, uint64_t v);
int      px_out_u32(cpu_t *c, uint64_t rva, uint32_t v);
uint64_t px_stage(cpu_t *c, uint64_t rva, unsigned len);  /* copy guest → synth, 0 on fault */
```

`px_stage` is how a descriptor passed by pointer survives: the record stores the
synth copy, not the guest pointer. Every `px_stage` copy is 16-byte aligned and
zero-padded to 16.

`px_out` must validate `rva` and `rva+len` against `[0, c->mem_size)` and must
not write on failure; it returns 1 on success.

### 2.6 Handlers

`IUnknown` / `ID3D12Object` exist on every interface except
`StateObjectProperties`, which lacks `GetDevice`:

| slot | method | behaviour |
|---|---|---|
| 0 | QueryInterface | known IID → same cell, refs+1, `S_OK`; else `0x80004002`, refs unchanged |
| 1 | AddRef | refs+1, return refs |
| 2 | Release | refs-1; at 0 mark dead, free the cell, return 0; else return refs |
| 3 | GetPrivateData | copy stored value if the GUID matches, else `0x80070057`; set `*size` to the needed length |
| 4 | SetPrivateData | store up to 16 bytes, `S_OK` |
| 5 | SetPrivateDataInterface | accept, store the pointer, `S_OK` |
| 6 | SetName | copy at most 63 UTF-16 units, `S_OK` |
| 7 | GetDevice | if the object has a device, return its cell; else `S_OK` with 0 |

Implemented per interface (`iface` = index into `px_ifaces`):

**Device (4)** — the creators. Each one: validate out pointers, `px_new` the
child, stage the descriptor, record the call, write the child cell to the out
pointer, `S_OK`.

`8 CreateCommandQueue`, `9 CreateCommandAllocator`,
`10 CreateGraphicsPipelineState`, `11 CreateComputePipelineState`,
`12 CreateCommandList`, `13 CheckFeatureSupport`, `14 CreateDescriptorHeap`,
`15 GetDescriptorHandleIncrementSize` (return the documented 32/… size for the
requested heap type), `16 CreateRootSignature` (stage the blob, record its
length), `17..22` the view/sampler creators (record, return `S_OK`; the CPU
handle is a synthetic descriptor index), `29 CreateCommittedResource`,
`30 CreateHeap`, `31 CreatePlacedResource`, `38 CreateFence`,
`40 GetCopyableFootprints`, `41 CreateQueryHeap`, `43 CreateCommandSignature`,
`45 GetAdapterLuid`, `54 CreateCommandList1`, `66 CreateStateObject`.

**CommandQueue (1)** — `10 ExecuteCommandLists` (record the list array),
`14 Signal`, `15 Wait`, `16 GetTimestampFrequency` (return 1000000),
`17 GetClockCalibration` (write both out pointers), `18/19 GetDesc`.

**GraphicsCommandList (6)** — `8 GetType` (return 0, DIRECT),
`9 Close`, `10 Reset`, `11 ClearState`, `12 DrawInstanced`,
`13 DrawIndexedInstanced`, `14 Dispatch`, `15 CopyBufferRegion`,
`16 CopyTextureRegion`, `17 CopyResource`, `19 ResolveSubresource`,
`20 IASetPrimitiveTopology`, `21 RSSetViewports` (count in `rdx`, pointer in
`r8`), `22 RSSetScissorRects`, `23 OMSetBlendFactor`, `24 OMSetStencilRef`,
`25 SetPipelineState`, `26 ResourceBarrier` (count in `rdx`, array in `r8`),
`28 SetDescriptorHeaps`, `30 SetGraphicsRootSignature`,
`32 SetGraphicsRootDescriptorTable`, `34 SetGraphicsRoot32BitConstant`,
`36 SetGraphicsRoot32BitConstants`, `38 SetGraphicsRootConstantBufferView`,
`40 SetGraphicsRootShaderResourceView`,
`42 SetGraphicsRootUnorderedAccessView`, `43 IASetIndexBuffer`,
`44 IASetVertexBuffers`, `46 OMSetRenderTargets`, `47 ClearDepthStencilView`,
`48 ClearRenderTargetView`, `52 BeginQuery`, `53 EndQuery`, `54 ResolveQueryData`.

**Resource (9)** — `8 Map` (allocate the resource's byte size in the guest heap
on first call, return that address, record it), `9 Unmap` (mark dirty),
`10/11 GetDesc` (write the staged `px_resource_desc`), `12 GetGPUVirtualAddress`
(return a stable synthetic VA derived from the cell id, never 0),
`15 GetHeapProperties`.

**DescriptorHeap (3)** — `8/9 GetDesc`, `10/11 GetCPUDescriptorHandleForHeapStart`,
`12/13 GetGPUDescriptorHandleForHeapStart` (return `base + id*stride` style
synthetic handles; document the encoding).

**Fence (5)** — `8 GetCompletedValue` (return a monotonic counter),
`9 SetEventOnCompletion` (record; return `S_OK`), `10 Signal` (bump the counter).

**Allocator (0)** — `8 Reset`. **PSO (7)** — `8 GetCachedBlob` (`S_OK`, size 0).

Anything not listed: trace once per `(iface, slot)` with a compact line, set
`r[0] = 0`, record with `slot` and `ret = 0`. Never crash, never abort.

### 2.7 Format size helper

`Map` needs a byte size. Provide:

```c
unsigned px_format_bytes(uint32_t dxgi_format);   /* bytes per pixel/block unit, 0 = unknown */
```

Cover only the formats named in the switch; return 0 for anything else, and make
`Map` return 0 when the size is 0 rather than returning a mis-sized buffer.

### 2.8 Acceptance harness

`proxy_test.c` with its own `main()`. It must:

1. Build a fake `cpu_t` over a 64 MiB arena and call `px_init`.
2. Create one object of every interface; assert 13 live objects, all cells
   distinct, all `vt_rva` inside `[XR_NATIVE_BASE, XR_SYNTH_END)`.
3. Call `xr_native_call` on `vt_rva + 8*1` (AddRef) three times and check refs.
4. `QueryInterface` with a known and an unknown IID.
5. Create a command list through `CreateCommandList` and check the out pointer.
6. `Map` a 4096-byte buffer twice; the second call must return the same address.
7. Emit 10 calls and check `px_calls()` returns 10 in order with the right slots.
8. Print `checks=N fails=M` and exit non-zero on any failure.

---

## §3 `barriers.c` — D3D12 resource states → Vulkan barriers

```c
typedef struct {
    uint32_t type;        /* 0 transition, 1 aliasing, 2 uav */
    uint32_t flags;       /* 0 none, 1 begin-only, 2 end-only */
    uint32_t before, after;
    uint32_t subresource;
    uint64_t resource;    /* guest cell, opaque here */
} d3d12_barrier;

typedef struct {
    uint32_t src_stage, dst_stage;    /* VkPipelineStageFlags */
    uint32_t src_access, dst_access;  /* VkAccessFlags */
    uint32_t old_layout, new_layout;  /* VkImageLayout */
    uint32_t queue_from, queue_to;    /* 0xFFFFFFFF = ignored */
    uint32_t subresource;
} vk_barrier;

int barriers_translate(const d3d12_barrier *in, vk_barrier *out);  /* 1 ok, 0 unknown */
unsigned barriers_merge(vk_barrier *list, unsigned n);             /* new count */
int barriers_is_buffer_state(uint32_t state);                      /* 1 = no layout */
```

Rules:

* Combined states are a bitset. `PIXEL_SHADER_RESOURCE|NON_PIXEL_SHADER_RESOURCE`
  must produce `SHADER_READ_ONLY_OPTIMAL` with `SHADER_READ` and both shader
  stages, not two barriers.
* `COMMON` (0) as a *source* means "layout undefined, contents may be discarded":
  `old_layout = UNDEFINED`, `src_stage = TOP_OF_PIPE`, no access bits.
* `COMMON` as a *destination* means `GENERAL` with `SHADER_READ|SHADER_WRITE` and
  `COMPUTE_SHADER|ALL_GRAPHICS`. `UNVERIFIED` for vertex-stage-only use.
* A buffer resource has no layout: both layouts are `UNDEFINED` and
  `barriers_is_buffer_state` decides.
* `DEPTH_WRITE → DEPTH_READ` must use `DEPTH_STENCIL_READ_ONLY_OPTIMAL` with
  `DEPTH_STENCIL_ATTACHMENT_READ`, stage `EARLY_FRAGMENT_TESTS|LATE_FRAGMENT_TESTS`.
* Split barriers: `flags == 1` (begin) emits a barrier with `dst = 0` and
  `dst_stage = BOTTOM_OF_PIPE`; `flags == 2` (end) uses the recorded `before`
  state. A begin without an end must be reported by `barriers_merge` (return
  count unchanged, and the caller logs it) rather than silently dropped.
* `ALIASING` maps to `0` barriers (the backend handles memory aliasing), but the
  translator must still return 1 and fill `type`-derived fields so the caller can
  log it.
* `UAV` maps to a single barrier with `src_access = SHADER_WRITE`,
  `dst_access = SHADER_READ|SHADER_WRITE`, layouts `GENERAL → GENERAL`.

Numeric constants to use (public SDK / Vulkan values; do not invent):

```
D3D12 states: COMMON 0, VERTEX_AND_CONSTANT_BUFFER 1, INDEX_BUFFER 2,
RENDER_TARGET 4, UNORDERED_ACCESS 8, DEPTH_WRITE 0x10, DEPTH_READ 0x20,
NON_PIXEL_SHADER_RESOURCE 0x40, PIXEL_SHADER_RESOURCE 0x80, STREAM_OUT 0x100,
INDIRECT_ARGUMENT 0x200, COPY_DEST 0x400, COPY_SOURCE 0x800, RESOLVE_DEST 0x1000,
RESOLVE_SOURCE 0x2000, RAYTRACING_ACCELERATION_STRUCTURE 0x400000,
SHADING_RATE_SOURCE 0x1000000, GENERIC_READ 0xAC3, ALL_SHADER_RESOURCE 0xC0
```

Acceptance: `barriers_test.c`, ≥40 vectors, including the four `before/after`
pairs that must be identity (same state both sides → 0 barriers) and a merge test
that collapses `RT → SRV → RT → SRV` into two barriers.

---

## §4 `rootsig.c` — serialized root signature → binding layout

```c
#define RS_MAX_PARAMS 64
#define RS_MAX_RANGES 16
#define RS_MAX_SAMPLERS 16

typedef struct {
    uint32_t kind;        /* 0 table, 1 constants, 2 cbv, 3 srv, 4 uav */
    uint32_t visibility;
    uint32_t reg, space, count;   /* constants: count = 32-bit values */
    uint32_t range_first, range_count;
} rs_param;

typedef struct {
    uint32_t type;        /* 0 cbv, 1 srv, 2 uav, 3 sampler */
    uint32_t count;       /* 0xFFFFFFFF = unbounded */
    uint32_t reg, space, offset;
} rs_range;

typedef struct {
    uint32_t filter, addr_u, addr_v, addr_w, max_aniso, cmp, border;
    float    min_lod, max_lod;
    uint32_t reg, space, visibility;
} rs_sampler;

typedef struct {
    uint32_t version, flags;
    uint32_t nparams, nranges, nsamplers;
    uint32_t trailing_bytes;
    rs_param   params[RS_MAX_PARAMS];
    rs_range   ranges[RS_MAX_RANGES];
    rs_sampler samplers[RS_MAX_SAMPLERS];
} rsig;

int rootsig_parse(const uint8_t *blob, unsigned len, rsig *out); /* 1 ok, 0 rejected */
int rootsig_bind_set(const rsig *rs, unsigned param, unsigned *set, unsigned *binding);
```

Serialized layout (all little-endian 32-bit words, no padding):

```
uint32 Version            1 or 2
uint32 NumParameters
uint32 NumStaticSamplers
uint32 Flags
repeat NumParameters:
    uint32 Type           0 table, 1 constants, 2 cbv, 3 srv, 4 uav
    uint32 Visibility
    table:      uint32 NumRanges; repeat: {Type, NumDescriptors, BaseShaderRegister,
                                            RegisterSpace, OffsetInDescriptors}
    constants:  uint32 ShaderRegister, RegisterSpace, Num32BitValues
    cbv/srv/uav:uint32 ShaderRegister, RegisterSpace
repeat NumStaticSamplers:
    uint32 Filter, AddressU, AddressV, AddressW, MipLODBias_bits,
           MaxAnisotropy, ComparisonFunc, BorderColor, MinLOD_bits,
           MaxLOD_bits, ShaderRegister, RegisterSpace, Visibility
```

Reject (return 0, leave `out` zeroed) on: truncated blob, `Version` not 1/2,
`NumParameters > 64`, `NumStaticSamplers > 16`, total ranges > 16, any type out of
range, any range `Type > 3`, or any read past `len`. Record leftover bytes in
`trailing_bytes` instead of failing on them.

Acceptance: `rootsig_test.c` with two synthetic valid blobs (1.0 minimal, 1.1
with a 3-range table) and four corrupted ones; plus a byte-offset check that no
input byte past `len` is ever read (run under a canary buffer).

---

## §5 `cmdbuf.c` — deterministic command stream

Fixed 32-byte records:

```c
typedef struct {
    uint32_t op;
    uint32_t a;
    uint64_t b, c;
    uint32_t d, e;
} px_cmd;   /* 32 bytes, no padding */

#define PX_OP_END              0u
#define PX_OP_BIND_PIPELINE    1u
#define PX_OP_BIND_ROOTSIG     2u
#define PX_OP_SET_RT           3u
#define PX_OP_SET_VB           4u
#define PX_OP_SET_IB           5u
#define PX_OP_VIEWPORT         6u
#define PX_OP_SCISSOR          7u
#define PX_OP_DRAW             8u
#define PX_OP_DRAW_INDEXED     9u
#define PX_OP_DISPATCH        10u
#define PX_OP_BARRIER         11u
#define PX_OP_COPY_BUFFER     12u
#define PX_OP_COPY_IMAGE      13u
#define PX_OP_CLEAR_RTV       14u
#define PX_OP_CLEAR_DSV       15u
#define PX_OP_RESOLVE         16u
#define PX_OP_PUSH_CONST      17u
#define PX_OP_SET_HEAP        18u

typedef struct { px_cmd *v; unsigned n, cap; int overflow; } px_cmdbuf;

void cmdbuf_init(px_cmdbuf *b, px_cmd *storage, unsigned cap);
int  cmdbuf_push(px_cmdbuf *b, const px_cmd *c);   /* 0 on overflow */
void cmdbuf_reset(px_cmdbuf *b);
unsigned cmdbuf_size_bytes(const px_cmdbuf *b);
void cmdbuf_write(const px_cmdbuf *b, uint8_t *dst);
```

Field assignment is fixed (so two independent implementations agree byte for
byte):

| op | a | b | c | d | e |
|---|---|---|---|---|---|
| BIND_PIPELINE | 0 | pso cell | 0 | 0 | 0 |
| BIND_ROOTSIG | 0 | rsig cell | 0 | 0 | 0 |
| SET_RT | count | rtv0 cell | rtv1 cell | dsv cell | 0 |
| SET_VB | slot | buffer cell | offset | stride | 0 |
| SET_IB | 0 | buffer cell | offset | format | 0 |
| VIEWPORT | 0 | `f32 x` in low 32 | `f32 y` low, `f32 w` high | `f32 h` low, `f32 minz` high | `f32 maxz` |
| SCISSOR | 0 | `i32 left` low, `i32 top` high | `u32 right` low, `u32 bottom` high | 0 | 0 |
| DRAW | vertex_count | instance_count | first_vertex | first_instance | 0 |
| DRAW_INDEXED | index_count | instance_count | first_index | base_vertex (i32 in low 32) | first_instance |
| DISPATCH | x | y | z | 0 | 0 |
| BARRIER | count | raw barrier bytes staged | 0 | 0 | 0 |
| CLEAR_RTV | 0 | rtv cell | `f32` colour packed 2×32 | next 2 colours | 0 |
| PUSH_CONST | root param | offset | value (≤4 bytes in low 32) | 0 | 0 |

`cmdbuf_write` produces little-endian bytes in record order, `n * 32` bytes.
Overflow sets `overflow = 1` and drops the record; the caller checks it once.

Acceptance: `cmdbuf_test.c` builds a 12-command frame and prints the hex digest;
the same input must produce the same bytes on x86-64 and aarch64. Also check
`cmdbuf_write` matches a per-record `memcpy` of the struct on a little-endian
host, and that `overflow` behaves at exactly `cap` and `cap+1`.

---

## §6 `imports_extra.c` — the next 40 IAT shims

`build/imports/imports.h` declares 587 shims; 103 are implemented and the rest
are stubs that return 0. A stub returning 0 is indistinguishable from success for
many APIs, which hides bugs.

Deliverable: `imports_extra.c` implementing the shims listed in
`PASTE-11_shims.md`, in the same style as `imports.c`, using only `A`, `RAX`,
`F32`, `F64`, `R32`, `R64` and `xr_rd`/`xr_wr`.

Rules: return the documented failure value (`NULL`, `0`, `FALSE`) when the call
cannot be honoured, and never fake success for a function whose success the guest
will act on (file size, memory size, version).
