<div align="center">

# L2A · Leonida2ARM

### Static recompilation x86-64 → C99 → ARM64

[Español](README.md) · **English**

![License](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)
![Status](https://img.shields.io/badge/status-paused-orange)
![Target](https://img.shields.io/badge/target-aarch64--android21-informational)
![Content](https://img.shields.io/badge/game%20code-none-success)

<img width="740" height="320" alt="logo_d" src="https://github.com/user-attachments/assets/ed98b02d-6a29-47b7-916a-de35ad30ed38" /><div align="center">

</div>

> [!IMPORTANT]
> **This repository contains no game code, binaries or data.** It only includes original code, analysis tools and measured documentation.

**L2A** is a static-recompilation experiment: it translates an x86-64 PE executable to C99, builds it for ARM64/Android and runs it against a small runtime of its own. The goal is to **measure the cost and limits of that route**, not to produce a playable build. All documentation separates what was measured from what is estimated and what is pending.

> The detailed documents under `docs/` are written in Spanish. This page is the English entry point.

## In 30 seconds

| | |
|---|---|
| **What's here** | x86-64 → C99 translator, guest runtime, analysis tools, a partial Vulkan backend and a stub generator |
| **Where it stopped** | After 398,596 operations, at a null table entry (`[0xaad45e0]`) |
| **What's missing** | A first frame, draw calls, any run on a real phone |
| **Who it's for** | Anyone who wants to study the method, reuse pieces or resume the research |
| **First step to resume** | Find out who writes `[0xaad45e0]` (see [Where it stopped](#where-it-stopped)) |

## Contents

[How it works](#how-it-works) · [Status](#status) · [What you can and cannot do](#what-you-can-and-cannot-do) · [Quick test](#quick-test-no-game-needed) · [Reaching our stopping point](#reaching-our-stopping-point-you-need-your-own-executable) · [Where it stopped](#where-it-stopped) · [Next steps](#next-steps-proposed) · [Folders](#folders) · [Lessons](#lessons) · [Documentation](#documentation) · [License](#license) · [Legal notice](#legal-notice)

## How it works

<p align="center"><img src="docs/img/pipeline_en.svg" width="900" alt="Static recompilation pipeline: PE executable, analysis, translation, build with the NDK and libphase0.so"></p>

A PE x86-64 executable is analysed (guest image, imports, function closure), translated function by function to C99 and built with the NDK for `aarch64-linux-android21`. The result is linked with a custom runtime (`cpu_t`, guest memory, import HLE, target harvesting and a watchdog). Runs record the missing targets and feed them back to the translator.

## Status

<p align="center"><img src="docs/img/status_en.svg" width="900" alt="Project status: ISA 99.99%, imports 22.1%, .pdata entries 6.27%"></p>

| Area | Result | Label |
|---|---|---|
| CPU | 28,341 functions translated; 18,775 `.pdata` entries = 6.27% | [MEASURED] |
| Imports | 130/587 resolved (22.1%); 457 halt | [REPORTED] |
| GPU | 0 draw calls; Vulkan backend initialised, untested on a device | [MEASURED] |
| Guest | `ops=398,596`, `halt=1`, `fault=0` | [MEASURED] |
| Tests | 5 offline suites PASS; 2 SKIP rc=0; `stubs_pack` 16/16 | [MEASURED] |

Labels: **[MEASURED]** observed in a run · **[REPORTED]** from a report, not revalidated · **[ESTIMATED]** calculation with assumptions · **[PENDING]** not closed. Canonical figures and denominators live in [`docs/ESTADO.md`](docs/ESTADO.md) (Spanish); if anything disagrees, that document wins.

## What you can and cannot do

| ✅ You can | ❌ You cannot |
|---|---|
| Audit the PE, extract the guest image, imports and function closure | Play, see a first frame or issue draw calls |
| Translate x86-64 to C99 and build the runtime with the NDK | Use the translator on other binaries: **untested** |
| Run the guest up to the halt and measure ops, memory and faults | Publish the executable, the package, assets, DXBC shaders or game containers |
| Build the ARM64/Vulkan demo (**not tested on a device**) | Reproduce the halt without a legal copy of the executable |
| Run the offline suites and the `stubs_pack` tests without the game | |

## Quick test (no game needed)

Three commands, from the repository root:

```powershell
python -m pip install capstone
python tools\analysis\test_cascade.py
python -m compileall -q tools app
```

They install Capstone (used by the analysis tools), run the cascade checks and byte-compile all the Python. No phone, GPU or executable required.

## Reaching our stopping point (you need your own executable)

> [!WARNING]
> This recipe has **not been verified end to end from a clean clone**. If a step fails, open an *issue* with the full output.

**Requirements:** the exact game executable (120,181,760 B), Windows 10/11 with PowerShell, Python 3.10+, Node.js and the Android NDK r28c.

```powershell
$env:GTA6_GAME_EXE = "C:\path\to\game.exe"
$env:ANDROID_NDK   = "C:\path\to\android-ndk-r28c"
python -m pip install capstone
New-Item -ItemType Directory -Force build\recomp, build\recomp2 | Out-Null
```

| Step | Command | Produces |
|---|---|---|
| 1. Function closure | `python -X utf8 tools\recomp\closure.py $env:GTA6_GAME_EXE --entry 56a1ec8 -o build\recomp\entry_rvas.json` | `entry_rvas.json` |
| 2. Import census | `python -X utf8 tools\analysis\pe_imports.py $env:GTA6_GAME_EXE -o build\recomp2\imports.json` | `imports.json` (587 slots) |
| 3. Translate, build and run | `powershell -ExecutionPolicy Bypass -File tools\recomp\run_entry.ps1 -Entry 56a1ec8` | `build\run\image.bin` and the log |

**Expected result:** `ops=398,596`, `halt=1`, `fault=0`. If you see it, you have reached the same point. The next step is to find who writes `[0xaad45e0]` (see [`docs/ESTADO.md`](docs/ESTADO.md)).

**Optional:** `tools\recomp\grow_harvest.ps1 -MaxIters 6` runs the harvest loop to grow coverage. More detail in [`docs/PUESTA_EN_MARCHA.md`](docs/PUESTA_EN_MARCHA.md).

## Where it stopped

<p align="center"><img src="docs/img/halt_chain_en.svg" width="900" alt="Blocker chain: 0x1e0a422 calls getter 0x4fc99c0, which reads [0xaad45e0]=0 and causes the halt"></p>

- The guest ends at `ops=398,596`, `halt=1`, `fault=0`, on the null entry `[0xaad45e0]`.
- There is no first frame and the Vulkan backend receives no draw calls.
- 28,341 functions translated; 18,775 `.pdata` entries covered = 6.27%.
- 130/587 imports resolved; 457 imports halt.

The full state, the single root cause and the next steps are in [`docs/ESTADO.md`](docs/ESTADO.md).

## Next steps (proposed)

All are **[PROPOSED]**: none is implemented.

1. Put a write trap on `[0xaad45e0]` in the harness, or instrument the halt so it records the RVA.
2. Enable import discovery mode (typed failure, log once) to list in one run everything startup touches.
3. Integrate `stubs_pack` with `runtime.h` (the adapter for `xr_stub_trace` and `XR_STUB_SETERR` is missing).
4. Verify the sparse memory reservation (`bigmem.c`) and the `VirtualAlloc` trace.
5. Build the module table for `GetModuleHandleW` / `GetProcAddress`.
6. Measure the split `-O1` build and the guest at `-O1`.
7. With a device: capture and replay a light frame to measure the GPU ceiling.

## Folders

| Path | Contents |
|---|---|
| `app/` | ARM64/Vulkan demo, shaders and native code |
| `docs/` | state, architecture, FAQ, glossary, handoff and legal review (Spanish) |
| `tools/analysis/` | PE, imports, RTTI, ISA, shader analysis and tests |
| `tools/recomp/` | translator, runtime, harnesses and build scripts |
| `tools/stubs_pack/` | declarative stub generator and its tests |
| `vendor/gpu/` | GPU-law model and its test |
| `vkcap/` | Vulkan probe and capture |

The full file list and release criteria are in [`docs/VERIFICACION_RELEASE.md`](docs/VERIFICACION_RELEASE.md).

## Lessons

- **IAT vs INT:** patching the INT destroys import resolution.
- **`VirtualAlloc` NULL:** a large reservation must be modelled or fail loudly; a silent `fault` does not stop the guest.
- **Incomplete `.pdata`:** real functions have no entry; the inventory must combine `.pdata`, `call rel32`, pointers into `.text` and jump tables.
- **Lying stubs:** fake success moves the failure later, with corrupted state.
- **Diagnostics not reset:** the whole `cpu_t` must be cleared before every run.
- **Line endings:** `.gitattributes` must pin LF/CRLF; a clean local tree is not enough.
- **Figures without a denominator:** files, containers, names and programs are not mixed.

## Documentation

| Document | Contents |
|---|---|
| [`docs/ESTADO.md`](docs/ESTADO.md) | Measured state and cause of the halt. **Start here.** |
| [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md) | Problem, pipeline and performance |
| [`docs/PUESTA_EN_MARCHA.md`](docs/PUESTA_EN_MARCHA.md) | Requirements, tests and reproduction |
| [`docs/RECOMPILER.md`](docs/RECOMPILER.md) | Translator design |
| [`docs/FAQ.md`](docs/FAQ.md) · [`docs/GLOSARIO.md`](docs/GLOSARIO.md) | FAQ and glossary |
| [`docs/VERIFICACION_RELEASE.md`](docs/VERIFICACION_RELEASE.md) · [`docs/PUBLICACION.md`](docs/PUBLICACION.md) | Verification and publishing |
| [`docs/REVISION_LEGAL.md`](docs/REVISION_LEGAL.md) | Legal checklist (not a legal opinion) |
| [`docs/handoff/README_FOR_MODEL.md`](docs/handoff/README_FOR_MODEL.md) | Handoff to another AI or person |
| [`RELEASE_NOTES.md`](RELEASE_NOTES.md) | Release notes |

## License

The original code is distributed under **GPL-3.0** (see `LICENSE`); files with an SPDX header declare `GPL-3.0-or-later`. The FSR 1 port (EASU/RCAS) is **MIT** and the VIctory constants are **GPL-3.0**, as stated in `NOTICE`.

> [!NOTE]
> **Pending review:** reconcile "GPL-3.0" and "or later"; the upstream VIctory `LICENSE` and the chain of ownership have not been verified.

## Legal notice

**This repository contains no game code, binaries or data.** The documents keep research metadata (RVAs, module names, short instruction sequences and brief pseudocode fragments), not dumps of the binary. No legal opinion has been obtained; publishing that metadata is pending review.

GTA and GTA VI are trademarks of their respective owners. This project is not affiliated with, sponsored by or endorsed by them or by Arm Limited.

## Contributing

The project is paused. Contributions are accepted only if they are original code, contain no game data and follow the evidence labels ([MEASURED], [ESTIMATED]…).
