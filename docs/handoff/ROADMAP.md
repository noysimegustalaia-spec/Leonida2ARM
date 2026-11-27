# 03 — Roadmap: what unblocks the picture

The order below is not "most interesting first", it is "fewest new unknowns per
draw call". Each stage has a measurable acceptance test, and none of them needs a
phone until stage 6.

## Where the port stands

| Metric | Value |
|---|---|
| Functions with a `.pdata` entry | 299,257 |
| Functions translated | 26,269 of 26,270 requested |
| Translation failures | 1 (`0x4e99360`, `vbroadcastss`, `KeyError: 's'`) |
| IAT slots | 587 |
| IAT shims implemented | 103 |
| D3D12 interfaces mapped | 13 |
| Generated COM slot thunks | 263 |
| Host-side COM object model | done, 251 self-checks |
| D3D12→Vulkan enum tables | done, ~70 vectors |
| Virtual-call sites in the image | 4,200 |
| **Draw calls that reach a GPU** | **0** |

The CPU side is a working, growing emulator that has walked the TLS
initialisers, the registry probes and the memory configuration. The GPU side is
a set of tables and a stub generator with **no bridge between them**. That
bridge is stages 1–4.

## Stage 1 — `proxy.c`: guest objects become host objects

Status: **missing**. Blocks: everything.

Deliverable: `proxy.c` implementing `px_init`, `px_new`, `px_dispatch`,
`px_iface_id`, the cell↔object map, the call recorder and the ~40 critical
method handlers. See `04_CONTRACTS.md` §2 and `PASTE-07_proxy.md`.

Acceptance:

* `px_new` twice returns two distinct cells, each with a valid vtable.
* `call [cell+8*slot]` reaches the thunk for that interface/slot (tested by
  calling the pseudo-address directly from C).
* `AddRef`/`Release` track counts; `Release` at 0 marks the object dead and a
  later `px_new` may reuse the entry.
* `QueryInterface` for a known IID returns the same cell with refs+1; unknown
  IID returns `0x80004002` (`E_NOINTERFACE`) and does not touch refs.
* Every dispatched call appends exactly one `px_call` record with the arguments
  as they were at entry.
* Unimplemented slots return `S_OK` and are traced **once** per (iface, slot).

## Stage 2 — `barriers.c`: resource states become Vulkan barriers

Status: **missing**. Blocks: any correct frame.

Deliverable: `barriers.c` with `barriers_translate` and `barriers_merge`.
See `04_CONTRACTS.md` §3.

Acceptance: a 40-vector table covering single states, combined states
(`PIXEL_SHADER_RESOURCE|NON_PIXEL_SHADER_RESOURCE`), `COMMON` promotion,
`PRESENT`, `COPY_DEST`→`COPY_SOURCE` and the split-barrier begin/end pair.

## Stage 3 — `rootsig.c`: root signature blobs become binding layouts

Status: **missing**. Blocks: binding any shader resource.

Deliverable: `rootsig.c` parsing a serialized `D3D12_ROOT_SIGNATURE_DESC` into a
flat parameter array, with every count validated against the remaining bytes.
See `04_CONTRACTS.md` §4.

Acceptance: synthetic blobs for 1.0 and 1.1, a descriptor table with three
ranges, an unbounded range (`0xFFFFFFFF`), a static sampler, and four corrupted
blobs (truncated, count overflow, bad type, bad range type) that must be
rejected without reading out of bounds.

## Stage 4 — `cmdbuf.c`: commands become a deterministic byte stream

Status: **missing**. Blocks: testability of the backend.

Deliverable: `cmdbuf.c`, a 32-byte-record encoder with a golden-bytes harness.
See `04_CONTRACTS.md` §5.

Why this exists: it lets the whole graphics path be tested on the PC with **no
Vulkan driver**, comparing bytes. A `vkCmd*` backend becomes a mechanical
translation of a stream that is already proven correct.

Acceptance: golden hex for a 12-command frame, byte-identical on repeat runs and
on both compilers.

## Stage 5 — the Vulkan backend

Status: **not started**. Turns `cmdbuf` records into `vkCmd*`, owns the device,
swapchain, descriptor pools and pipeline cache.

This is the first stage that needs a real driver, but it can be developed against
a mock: the recorder writes the stream, and a logger backend prints it.

## Stage 6 — on device

First real target: one clear + one triangle from a synthetic stream, then the
first real `DrawInstanced` from the guest. Everything after that is
shader/pipeline coverage.

## Parallel tracks (no dependency on the above)

| Track | Work | Value |
|---|---|---|
| IAT shims | 484 stubs left; ~40 are on the boot path | each one removes a wall |
| Lifter coverage | 273,000 functions still untranslated | each seed widens the closure |
| Mesh shaders | 9,282 shaders use the mesh stage; the target GPU has no `VK_EXT_mesh_shader` | needed for those pipelines only |
| Format gating | 4 `UNVERIFIED` formats in `state_tables.c` | prevents silent corruption |

## What is explicitly *not* planned

* Running the original x86-64 code under an interpreter. The point is a native
  ARM64 binary.
* Reimplementing the game from scratch. The game logic is the translated code;
  only platform services are reimplemented.
* Translating DXIL by hand. Shaders go through the existing DXBC→SPIR-V path
  (95.2 % already convert).
* Video, cinematics, menus, audio. Not on the critical path to a drawn frame.
