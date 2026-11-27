# ARQUITECTURA — problema técnico, pipeline y rendimiento

Documento trasladado desde el README de Phase 0. Conserva el contenido de las
antiguas secciones 3, 4 y 5.5. El estado autoritativo sigue en `ESTADO.md`.

## 1. El problema técnico

Un ejecutable PE x86-64 de Windows no se puede cargar en Android. Las opciones
clásicas son emular la CPU, traducir en caliente (JIT) o traducir en tiempo de
compilación (AOT). Phase 0 eligió la tercera:

1. **Inventario.** Recorrer el binario para descubrir funciones: `.pdata`,
   destinos de `call rel32`, punteros a `.text` según `.reloc` y tablas de
   salto.
2. **Cierre.** Calcular el conjunto de funciones alcanzables desde una entrada
   (`closure.py`) y la tabla de imports (`pe_imports.py`).
3. **Traducción.** Convertir cada función a C99 (`recomp.py`), con un modelo
   explícito de registros, flags, memoria y convención de llamada.
4. **Enlace.** Compilar el C con clang del NDK y enlazarlo con `runtime.h`, que
   implementa `cpu_t`, la memoria del invitado, los helpers `xr_` y el HLE de
   imports.
5. **Ejecución.** Arrancar desde una entrada concreta, medir ops, detectar
   halts y fallos, y cosechar los destinos que faltan para retraducir.

El resultado no es código nativo equivalente al original: es una **recompilación
con runtime**, donde cada instrucción x86 se convierte en operaciones C sobre el
estado del invitado. Eso permite instrumentar, medir y sustituir imports sin
tocar el binario.

## 2. Arquitectura

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│ HOST (Windows 10/11)                                                         │
│                                                                              │
│  game.exe (PE x86-64)                                                        │
│      │                                                                       │
│      ├── pe_image.py ──────► image.bin (201.773.056 B, indexada por RVA)     │
│      ├── pe_imports.py ────► imports.json (587 slots IAT)                    │
│      ├── closure.py ───────► entry_rvas.json (cierre desde 0x56a1ec8)        │
│      └── recomp.py ────────► recomp.c / recomp2.c (C99)                      │
│                                   │                                          │
│                                   ▼                                          │
│                         clang del NDK r28c                                   │
│                         (aarch64-linux-android21)                            │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │
                                    ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│ TARGET (Android ARM64)                                                       │
│                                                                              │
│  libphase0.so                                                                │
│   ├── funciones traducidas (28.341)                                          │
│   ├── runtime.h: cpu_t, memoria, helpers xr_, HLE, cosecha, watchdog         │
│   ├── harness_android.c: NativeActivity, hilo de render                     │
│   └── renderer.cpp: Vulkan 1.1, swapchain, command lists, post (TAA/blur/FSR)│
│                                                                              │
│  Invitado ──► 398.596 ops ──► halt (entrada nula 0xaad45e0)                  │
│  GPU      ──► 0 draw calls                                                   │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 2.1 Pipeline de recompilación

| Etapa | Herramienta | Entrada | Salida |
|---|---|---|---|
| Imagen del invitado | `tools/analysis/pe_image.py` | `game.exe` | `build/run/image.bin` |
| Censo de imports | `tools/analysis/pe_imports.py` | `game.exe` | `imports.json` |
| Cierre de funciones | `tools/recomp/closure.py` | `game.exe`, entry | `entry_rvas.json` |
| Traducción | `tools/recomp/recomp.py` | RVA list | C99 |
| Compilación | `build_win.ps1`, `build_split.ps1`, `build_android.ps1` | C99 | `.o` / `.so` |
| Ejecución | `run_entry.ps1`, `run_harness.js` | imagen + C | log de ops/halt |
| Cosecha | `harvest.c`, `harvest_to_seeds.py`, `grow_harvest.ps1` | log | seeds + `--force-rva` |

### 2.2 Runtime del invitado

`tools/recomp/runtime.h` define el estado `cpu_t` (`r[]`, `v[]`, flags, `rip`,
`halt`, `fault`, anillo `iring`), la memoria del invitado, los helpers `xr_` y
el despacho de imports. El runtime es **monohilo** por diseño: `lock` es un
no-op mientras el invitado no tenga hilos reales, y `CreateThread` es un stub
que no ejecuta el cuerpo.

### 2.3 Backend Vulkan

`app/` contiene una NativeActivity en C++17 con:

- instancia, device, swapchain y command lists;
- render passes y framebuffers;
- cadena de post: TAA, blur y FSR 1 (EASU/RCAS);
- 10 shaders GLSL compilados a SPIR-V en build time.

El backend **no recibe draws del invitado**: la ejecución se detiene antes. Los
13 interfaces COM, 263 métodos y 526 stubs `px_*` están sin implementación real.

### 2.4 Herramientas de análisis

| Área | Herramientas |
|---|---|
| PE y memoria | `pe_image.py`, `pe_inspect.py`, `pe_imports.py`, `iat_calls.py` |
| Funciones | `closure.py`, `callgraph.py`, `fn_summary.py`, `addr_taken.py`, `vcall_census.py` |
| Imports y stubs | `gen_imports.py`, `gen_proxy.py`, `gen_iat_table.py`, `tools/stubs_pack/` |
| RTTI y vtables | `rtti_scan.py`, `find_iids.py`, `gen_vtables.py` |
| ISA | `isa_census.py`, `isa_top.py`, `isa_audit.py`, `isa_hist.py` |
| Shaders y texturas | `shader_sample.py`, `spirv_v11.py`, `astc_*.py`, `bcpack_batch.py`, `tex_size_plan.py` |
| Tests | `test_cascade.py`, `test_taa.py`, `test_post.py`, `test_layout.py`, `test_bindings.py`, `test_spirv_v11.py`, `test_asm.py` |

## 3. Rendimiento de compilación

| Medición | Valor |
|---|---|
| `-O0`, chunk de 13,3 MB (3.296 funciones) | 10,0 s, pico 493 MB, objeto 18,9 MB |
| `-O1`, mismo chunk | 125,8 s, pico 1.156 MB, objeto 10,1 MB (−47 %) |
| `-O2`, mismo chunk | 152,9 s, pico 1.203 MB |
| TU único de 105 MB a `-O1` | inviable (>3 GB, pérdida de RAM) |
| Emisión | 16,0 ms/función (9,22 s para 542 funciones) |
| Emitir las 299.257 funciones | ~80 min de un hilo (~11 min con ~7 trabajadores) [ESTIMADO] |
