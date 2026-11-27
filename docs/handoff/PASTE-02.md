CONTEXT
Static recompilation of an x86-64 Windows binary I own, into portable C99 for
ARM64. It is never executed and no game data ships. This is a clean-room
implementation of public API semantics, not a copy of anyone's code.

RULES
- Output only the code blocks and the short table asked for. No prose.
- C99. No libc beyond <stdint.h>, <stddef.h>, <string.h>. No Windows headers,
  no d3d12.h, no vulkan.h: define every type yourself.
- Mark anything you are not certain of with UNVERIFIED.
- Your output is compiled, and I pin every vtable slot and error code against
  the real binary afterwards; a wrong answer is discarded silently, so a guess
  costs the whole packet.

TASK
Write `com.c` implementing the D3D12 object model in plain C, no COM macros.

Types you must define:
  typedef struct { uint32_t a; uint16_t b, c; uint8_t d[8]; } px_iid;
  typedef int32_t px_hresult;
and the HRESULT constants you need (S_OK, E_NOINTERFACE, E_POINTER,
E_INVALIDARG, E_OUTOFMEMORY, DXGI_ERROR_MORE_DATA), each marked UNVERIFIED.

Required pieces:

1. Base object:
     struct px_com { const void *vt; long refs; const px_iid *iid; void *extra; };
   with `px_addref`, `px_release` (calls a per-object destroy hook at zero and
   returns the remaining count). Single-threaded: no atomics needed, but say so.

2. `px_qi(void *self, const px_iid *iid, void **out)`: resolves against a
   per-object child table of (px_iid, vtable, object) entries, sets *out = 0
   and returns E_NOINTERFACE when absent, E_POINTER when out is 0. Must addref
   the returned interface.

3. The four `ID3D12Object` methods, over a small internal list of at most 16
   (guid, size, bytes) private-data entries:
     GetPrivateData(guid, *size, data)  -> update *size, return MORE_DATA when
        the caller buffer is too small, and set *size to the required size
     SetPrivateData(guid, size, data)
     SetPrivateDataInterface(guid, unknown)  -> addref the pointer, keep it
     SetName(name)  -> store up to 64 UTF-16 units, drop the rest

4. Creation methods on the device object, implementing **only** allocation,
   vtable install and `return S_OK`; no real work yet:
     CreateCommandQueue, CreateCommandAllocator, CreateCommandList,
     CreateRootSignature, CreateGraphicsPipelineState, CreateComputePipelineState,
     CreateDescriptorHeap, CreateBuffer, CreateTexture2D, CreateShaderResourceView,
     CreateRenderTargetView, CreateDepthStencilView, CreateSampler, CreateFence.
   Each returns E_OUTOFMEMORY when allocation fails and stores a non-null object
   in the out pointer.

5. Vtable tables in **public declaration order** for: IUnknown (3 slots),
   ID3D12Object (4), ID3D12Device, ID3D12Resource, ID3D12GraphicsCommandList.
   Give the slot index of every method you list.

OUTPUT
(1) com.c, (2) table: interface | slot | method | UNVERIFIED yes/no.
