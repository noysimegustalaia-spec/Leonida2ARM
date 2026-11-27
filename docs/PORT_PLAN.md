# Plan de port — de Xbox a Android

> Documento de decisiones. Los números **[MEDIDO]** salen de `vkcap`, del
> análisis del paquete o de tests reproducibles. Los **[ESTIMADO]** son
> cálculos de ingeniería con su cadena de supuestos escrita al lado.

---

## 1. El problema, en una frase

El juego es **x86-64 sin código fuente**; el teléfono es **ARM64**. La GPU ya
es nativa (SPIR-V/DXIL→SPIR-V); la CPU no puede serlo. Por tanto el trabajo no
es "compilar para Android": es **traducir o reimplementar la capa de
ejecución**, y demostrar que el resultado cabe en 33.33 ms.

Lo que **no** se hace: reescribir la lógica del juego, la física, la IA, el
tráfico ni la población. Eso sería otro juego y otro equipo.

---

## 2. Presupuesto medido del dispositivo

| Recurso | Valor | Consecuencia |
|---|---|---|
| Frame a 30 fps | 33.33 ms | el objetivo |
| GPU usada | 22–25 ms de 33.33 **[MEDIDO, cadena completa]** | margen ~8 ms, no 24 |
| Ancho de banda | 14.66 GB/s **[MEDIDO]** | 5 RT + depth a 1067×480 caben; 720p no |
| Memoria | 7272.8 MiB heap0 **[MEDIDO]** | G-buffer + post + atlas caben |
| BC | inexistente **[MEDIDO]** | ASTC obligatorio |
| subgroupSize | 64 **[MEDIDO]** | coincide con 81.3% de los shaders del juego |
| Almacenamiento | 192 GB libres **[MEDIDO]** | ver §6 |

Phase 0 usa 1067×480 interno porque es el punto donde el fill de 5 RT + depth
+ post cabe en 14.66 GB/s con margen. 2400×1080 interno no cabe.

---

## 2b. El chip exacto: qué se usa y qué no

Xiaomi Mi 11 Lite 5G NE (`lisa`, `2109119DG`) → **Snapdragon 778G (SM7325)**.
Todos los datos de esta tabla son **[MEDIDO]** salvo donde se indique.

| Componente | Qué es | ¿Se usa? |
|---|---|---|
| CPU | 4× Cortex-A78 + 4× Cortex-A55 | sí, pero **traducida**: el juego es x86-64 |
| GPU | Adreno 642L, 550 MHz máx | sí, **nativa** (Vulkan 1.1.128) |
| NPU | Hexagon 770 (NNAPI / QNN) | **no** para render; ver abajo |
| ISP | Spectra 570L | no en Phase 0 |
| Módem | X53 5G | irrelevante |
| RAM | LPDDR4X, 14.66 GB/s medidos | el límite real del fill rate |

**Dónde hay ensamblador de verdad.** `app/src/neon_math_asm.S` tiene cinco
rutinas A64 escritas a mano: `mat4_mul`, `transform_vec4`,
`mat4_mul_palette`, `prefetch_l1/l2` y `park`. No pretenden ganarle al
compilador —los intrinsics generan la misma secuencia— sino fijar la numérica
de las matrices de cámara y cascadas, servir de suelo medible en el teléfono y
dejar el sitio de la secuencia de spin/futex. `phase0_park_asm` es el único que
C++ no puede expresar igual: un `YIELD` acotado sin barrera. El resto del
código del juego seguirá siendo traducido; el asm es la capa de ejecución, no
una reescritura.

### Adreno 642L: lo que expone y lo que no

| Capacidad | Valor | Consecuencia |
|---|---|---|
| `apiVersion` | 1.1.128 | **SPIR-V 1.3 máximo** |
| `subgroupSize` | 64 | coincide con 81.3% del corpus |
| `maxColorAttachments` | 8 | G-buffer de 5 RT + depth cabe |
| BC1/3/4/5/6H/7 | `sampled = 0` | ASTC obligatorio, 357,115 texturas |
| `VK_EXT_mesh_shader` | ausente | 9,282 contenedores `ms` (35%); 99.5% son VS disfrazados y se bajan a compute + draw indirecto |
| `VK_KHR_dynamic_rendering` | ausente | render passes explícitos (ya es el caso) |
| `VK_EXT_memory_budget` | ausente | presupuesto de VRAM a mano |
| `VK_KHR_buffer_device_address` | **sí** | los punteros del juego son ejecutables |
| `VK_EXT_descriptor_indexing` | **sí** | `RuntimeDescriptorArray` es ejecutable |

### Por qué la NPU no se usa para render

Hexagon 770 es un acelerador de tensores. El trabajo gráfico del juego ya está
expresado como shaders de GPU y el motor no tiene un camino de inferencia. Mover
un G-buffer a la NPU exigiría reescribir el renderer, que es exactamente lo que
el nivel 4 hace y el nivel 1 no. La NPU queda para lo que sí es suyo si algún
día hace falta: upscaling por red (no hay modelo con licencia para este juego),
detección de contenido, o audio. **No es una palanca para los 30 fps.**

### Qué es nativo y qué está traducido

| Capa | Estado | Coste |
|---|---|---|
| Shaders GPU | **nativo**: DXIL/RDNA2 → SPIR-V → Adreno | cero en runtime |
| Vulkan | **nativo**: driver Qualcomm | cero |
| NEON (mat4, culling, AABB) | **nativo**: intrínsecos ARM64 | cero |
| Lógica del juego (x86-64) | **traducida** | 1.72× **[ESTIMADO]** |
| D3D12 → Vulkan | traducida (VKD3D o propio) | dentro del 1.72× |

La frase "ensamblador ARM, poca traducción" es correcta **solo para la capa de
ejecución**. El juego compilado no existe en ARM64 y no puede existir sin
código fuente; lo que se escribe en ensamblador/NEON es el 2–15% que sí es
nuestro: matrices, culling, copias, sincronización, submission.

---

## 3. La CPU: por qué 52.7 ms

Cadena de cálculo, toda con supuestos explícitos:

```
Simulación Series S                        ≈ 42 core-ms/frame   [ESTIMADO]
  × factor de hilo en el teléfono          × 2.93               [ESTIMADO]
      = 1.70 hardware (1.50 reloj × 1.14 IPC)
      × 1.72 traducción x86-64 → ARM64
  × penalización de memoria                × 1.30               [ESTIMADO]
  × degradación térmica sostenida          × 1.33               [ESTIMADO]
  --------------------------------------------------------------
  main thread traducido                    = 52.7 ms  → 19 fps  [ESTIMADO]
```

El reloj de 2.4 GHz del núcleo grande está **[MEDIDO]**; el resto es
estimación. La conclusión cualitativa es robusta: **el hilo principal es el
cuello de botella, no la GPU**.

### Cuánto hay que ganar

Para que el **p99** quede por debajo de 33.33 ms, el **promedio** tiene que
estar en ~28 ms (1.88× sobre 52.7). No basta con 30 fps de media: el "rocoso"
es un problema de p99.

El set de parches invisibles da **1.60×** → 32.9 ms → 30.4 fps de media, pero
p99 por encima. Para cerrar el resto:

- **−15% de población** (o simulación a 20 Hz), o
- **top-200 funciones nativas** (nivel 3), o
- ambas.

---

## 4. La escalera de fidelidad

| Nivel | Qué se hace | fps | Plazo | Prob. |
|---|---|---|---|---|
| 0 | código exacto traducido, sin parches | 14–18 | — | — |
| 1 | parches de ejecución invisibles | 24–30 | 2–3 meses | alta |
| 2 | + población −20/30% o sim a 20 Hz | 30–38 | +1 mes | media |
| 3 | + top-200 funciones nativas | 32–40 | 6–12 meses | media-baja |
| 4 | reimplementar el 2–15% (capa de ejecución) | 60+ | 2–4 años | baja |

El nivel 4 **no** reescribe el juego: reescribe el 2–15% que traduce llamadas,
gestión de memoria, jobs y submissions. La lógica sigue siendo la original.

### Parches del nivel 1 (los "invisibles")

| Parche | Ganancia | Riesgo |
|---|---|---|
| scheduler 8 → 4 hilos + afinidad | alto | bajo |
| spinlocks → futex | medio-alto | medio |
| 1 frame in flight | medio | **ya hecho en Phase 0** |
| NEON math thunks | medio | bajo |
| batching de submission D3D12 | medio | medio |
| streaming en núcleos little | bajo-medio | bajo |
| input directo en render thread | latencia | bajo |
| late-latch de cámara | latencia | bajo |

### Lo que **no** funciona

- **Hugepages**: el kernel no las expone **[MEDIDO]**. Sustituir por prefetch
  software + working set de streaming más pequeño.
- **JIT**: 3–11 fps (~6 típico) **[ESTIMADO]**. No llega.
- **Recompilación estática sola**: 14–18 fps **[ESTIMADO]**. No llega.
- **FSR 3 frame generation**: añade latencia, viola la prioridad nº1.

---

## 4b. FSR y el límite de Vulkan 1.1

### Lo que está integrado en Phase 0

| Etapa | Dónde | Por qué ahí |
|---|---|---|
| FSR 1 EASU | `upscale.comp` | muestrea HDR lineal y hace el upscale 1067×480 → 2400×1080 |
| ACES + sRGB | `upscale.comp`, tras EASU | deja el píxel en display-referred |
| FSR 1 RCAS | `present.frag` | RCAS **debe** correr después del tonemap |

Ese orden es el contrato de AMD: si RCAS se aplicara sobre HDR lineal habría
que tonemapear cinco taps por píxel, y el sharpening cambiaría de significado.
El fallback Catmull-Rom sigue en el mismo shader y se elige con
`debug.phase0.fsr=0`, para poder comparar A/B con la cámara congelada.

### Qué FSR se puede usar y cuál no

| Versión | Veredicto | Motivo |
|---|---|---|
| FSR 1 | **sí, integrado** | EASU/RCAS son shaders; coste ~1.1 ms a 1080p en esta GPU **[ESTIMADO]** |
| FSR 2.2 / 3.1 upscaler | **sí, preferible** a medio plazo | necesita depth + velocity, que el G-buffer ya tiene |
| FSR 3 frame generation | **no** | añade un frame de latencia |
| FSR 4 | **no** | el binario es RDNA4 + INT8 + x86-64 (`amd_fidelityfx_upscaler_xbox.dll`), no hay camino en Adreno |

FSR 2 es el siguiente paso natural, no FSR 1: ya tenemos `depth` y `velocity`
en RT3, que es todo lo que el upscaler temporal necesita. Se hará cuando el
frame tenga cámara real; con la cámara de Phase 0 no hay nada que reproyectar.

### El hallazgo que bloqueaba los shaders del juego

El traductor RDNA2 de Leonida emite **SPIR-V 1.5**. El Adreno 642L acepta
**SPIR-V 1.3** como máximo. Medido el 22 de noviembre con dos shaders retail:

```
_ShallowWaterSim_CS_DownscaleForRendering   válido vulkan1.2, rechazado vulkan1.1
_sky_scattering_CS_AerialPerspectiveVolumes válido vulkan1.2, rechazado vulkan1.1
```

El error no era de instrucciones: SPIR-V 1.4+ obliga a listar **todas** las
variables globales en `OpEntryPoint`, y 1.3 solo admite `Input`/`Output`.

```
OpEntryPoint interfaces must be OpVariables with Storage Class of
Input(1) or Output(3). Found Storage Class 6
```

`tools/spirv_v11.py` hace dos cosas, porque 1.4 cambió dos reglas y la segunda
solo apareció al medir:

1. **Poda la interfaz** de `OpEntryPoint` dejando solo `Input`/`Output` y
   reescribe la palabra de versión a 1.3.
2. **Difunde la condición de `OpSelect`.** Con condición escalar y resultado
   vectorial, 1.4+ lo permite e 1.3 no
   (`Expected vector sizes of Result Type and the condition to be equal`). El
   traductor lo emite de forma natural, así que sin este paso la muestra falla
   por una razón distinta de la versión. La condición se replica a
   `OpTypeVector %bool N` con `OpCompositeConstruct`, que es la misma semántica
   de 1.4 expresada en 1.3.

Los dos shaders retail y los 93 de la muestra pasan
`spirv-val --target-env vulkan1.1` después del pase, y las capacidades que usan
(`PhysicalStorageBufferAddresses`, `RuntimeDescriptorArray`) están expuestas por
el dispositivo. `tools/test_spirv_v11.py` fija el comportamiento con **22
checks**, incluido un fixture ensamblado ya como 1.3 que falla por el `OpSelect`
y no por la versión.

**Lo que está medido (22 nov).** `tools/shader_sample.py` muestrea por nombre
único, no por contenedor, porque el corpus tiene 26,503 ficheros pero solo
8,145 nombres: 1,377 nombres son variantes `~N` del mismo programa (máximo
261). La muestra de 93 nombres (20 por etapa, 13 de `gs` porque no hay más)
pasa entera el traductor y el validador en Vulkan 1.2:

| Etapa | n | FSSM | desensambla | traduce | vulkan1.2 | vulkan1.1 |
|---|---:|---:|---:|---:|---:|---:|
| vs | 20 | 20 | 20 | 20 | 20 | **20** |
| ps | 20 | 20 | 20 | 20 | 20 | **20** |
| cs | 20 | 20 | 20 | 20 | 20 | **20** |
| gs | 13 | 13 | 13 | 13 | 13 | **13** |
| ms | 20 | 20 | 20 | 20 | 20 | **0** |
| **total** | **93** | **93** | **93** | **93** | **93** | **73 (78.5%)** |

Fuera de `ms`, **73/73 = 100%**. Los 20 fallos son
`SPV_EXT_mesh_shader requires SPIR-V 1.4`: estructural, porque el Adreno 642L
no expone la extensión.

**El 35% de contenedores `ms` no es un 35% de problemas.** Son 9,282
contenedores (35.0%) pero 989 nombres (12.1%), y **9,234 contenedores (99.5%)
son vertex shaders disfrazados** (`MS_VS_*`, `MSNC_VS_*`, `MSR_VS_*`). En la
muestra, 19/19 declaran `LocalSize 128 1 1`, `OutputVertices 128`,
`OutputPrimitivesEXT 128`, `OutputTrianglesEXT`, un `OpSetMeshOutputsEXT` y
ningún `OpEmitMeshTasksEXT`: un vértice y un triángulo por lane. Se bajan a
compute + vertex buffer + draw indirecto (la técnica estándar de emulación de
mesh shaders) o, si la topología es estática, a un VS normal con el index
buffer horneado. No requieren reescribir la geometría.

**Lo que sigue sin medirse**: la tasa sobre los 8,145 nombres completos (la
muestra es 93), y el coste real de la bajada `ms` → compute en el Adreno. La
primera es mecánica de ejecutar; la segunda necesita el teléfono.

---

## 5. Rutas y probabilidad

| Ruta | Plazo | Éxito | Comentario |
|---|---|---|---|
| Xbox → PC (sin traducir CPU) | 3–6 meses | 60–70% | el camino corto; valida assets y shaders |
| Xbox → Android | 12–18 meses | 20–30% | el objetivo real |
| 30 fps estables en el teléfono | — | 15–25% | el listón duro |

El riesgo que decide todo es **el shim GDK → Android**: no hay precedente
público de llevar el GDK de Xbox a Android. VKD3D-Proton resuelve D3D12→Vulkan;
lo que no existe es la capa de sistema (archivos, hilos, input, audio, log).

Herramientas que ya reducen el trabajo:

- `remill` / `McSema` / `RetDec` para x86-64 → ARM64.
- `VKD3D-Proton` para D3D12 → Vulkan.
- Nuestro propio DXIL → SPIR-V (los shaders son 26,503; 8,291 mallas únicas).

---

## 5b. El ecosistema real (noviembre 2026)

El índice `Ahmet-Dedeler/awesome-gta6-reverse-engineering` confirma que el
trabajo de traducción existe y está activo. **Pero todo apunta a Windows x86-64.**
Ninguno de esos proyectos ejecuta código x86-64 en ARM64, y ninguno usa Vulkan
sobre Adreno. Eso cambia el riesgo, no lo elimina: la superficie del shim GDK ya
está cartografiada y el código es reusable; la traducción de CPU a ARM64 sigue
sin precedente.

### Lo que sí se puede reutilizar

| Proyecto | Stack / licencia | Qué aporta | ¿Se puede enlazar? |
|---|---|---|---|
| `californiaAlmonds/OpenScarlett` | C++20, **MIT** | loader PE32+, proxy COM `d3d12_xs`, swizzle `xg_xs`, aliasing `kernelx`, lifter RDNA2→SPIR-V/DXIL, GDeflate/BCPack/XMA2/Bink2, shims GDK; 67/67 tests y 6 samples de Microsoft | **sí** — es la mejor base para Android |
| `jadeowaowa/scarlett-layer` | C++, **Apache-2.0** | loader + hook DLL que reescribe imports de ejecutables GDK y los enruta a `d3d12_xs`, DirectStorage, `xmem`, `xgameruntime`; 74 checks | sí |
| `Ahmet-Dedeler/bcpack-rs` | Rust, **MIT/Apache** | decoder BCPack: 34.7/34.0 dB mediana frente a 37.9 dB de BC1 plano, 600/600 texturas; BC7 en progreso | sí |
| `paryzius/ttpf-viewer` | Rust, **MIT** | `.ttpf` BC1–BC7/BC6H, layouts exactos de tile/mip Gfx10, arrays y cubemaps | sí |
| `ivall/xcl` | Rust, **GPL-2.0** | kernelx, XGameRuntime, `d3d12_xs`, DirectStorage, XAudio2, GameInput; 24,064 shaders; las DLLs de consola (Bink2, BVH, FSR4) corren en PC; detiling 909/912 byte a byte | **no** (GPL), pero el conocimiento y el corpus sí |
| `sammwyy/xvalkyrie` | C++20, **GPL-3.0** | estado por función, 37/40 samples GDK dibujan | no (GPL) |
| `realdody/americas-recomp` | C++ | cobertura SPIR-V por etapa: pixel **99.97%**, compute 99.6%, mesh 99.5%, geometry 100%, vertex **64.7%** | referencia |
| `ItsNotRexed/Leonida` | Python/C# | los 26,503 shaders a SPIR-V; de ahí salió nuestro hallazgo de 1.5; loader con ejecutable de reemplazo | referencia |
| `holdmysocks/SixNG` | Rust, GPL-3.0 | glTF, LOD, nombres de shader/parámetro, PSO, tablas de vehículos | herramienta |
| `TrinitronClient/GTA6-Asset-Info` | docs | spec de 19 partes: RPF9, páginas, ttpf, BCPack, modelos, navmesh, BVH4, PSO, AWC | **sí** (documentación) |

### Veredicto por proyecto (22 nov)

Clasificación: **A) sirve ahora** (entra en el pipeline o lo valida hoy),
**B) sirve como referencia** (código o conocimiento que hay que portar, o
licencia que impide enlazar), **C) no aplica** (host x86-64/macOS, sin runtime
ARM64). Ningún proyecto de la lista es un runtime ARM64 Android; eso sigue sin
existir.

| Proyecto | Licencia / stack | Bloqueo que toca | Veredicto | Acción concreta |
|---|---|---|---|---|
| `holdmysocks/SixNG` | Rust, **GPL-3.0** | BCPack BC1–BC7, ETPF arrays/cubemaps, Gfx10, R16F/RGBA16, RPF9 carving, modelos/LOD/PSO | **A, herramienta offline**; no enlazable | Lote de las 1.283 no BC1 y las 1.352 BC1; validar 678 arrays; comparar layouts con `ttpfs-viewer` |
| `californiaAlmonds/OpenScarlett` | C++20, **MIT** | BCPack BC1–BC7, GDeflate, XMA2, Bink2, RDNA2→SPIR-V/DXIL, shims GDK | **B, referencia y código portable**; host Windows x64 | Aislar `bcpack.cpp` y `bink2_decoder.cpp`; probar con nuestros chunks; revisar dependencias Win32 antes de ARM64 |
| `codingkoala/bink2-decoder` | Rust, **Apache-2.0** | Bink2 vídeo + Bink Audio DCT | **A, candidato inmediato**; solo tests sintéticos | Decodificar un `.bk2` real de `movies.rpf`, comparar con librempeg, cross-compilar a ARM64 |
| `paryzius/ttpfs-viewer` | Rust, **MIT** | Layouts Gfx10 exactos, cubemaps, PNG/DDS lossless; sin entropía BCPack | **A, validador de layouts** | Validar los 678 arrays y el detiling de SixNG; no sustituye a SixNG en mips BCPack-only |
| `ttpf-studio` | Python, **MIT** | BC1–BC7 vía Pillow, unswizzling Gfx10, ETPF/headerless scan, recuperación RPF9, modelos | **A, inspección/recuperación**; sin entropía BCPack | Barrido headerless y carving RPF9; contraste de layouts |
| `rpf9-explorer` | C# Windows | BCPack BC1/3/4/5, RPF9 parcial; sin BC6H/7 ni rebuild | **C, no aplica a ARM64**; referencia menor | Ninguna para el port; quizá contraste de BC3/4/5 |
| `6stars` | Swift/Metal macOS, **sin licencia** | Mundo completo, LOD, interiores, vegetación, timecycle/clima | **C, no aplica**; referencia de diseño | Leer para Phase 1; no reutilizar código |
| `GTA6-Asset-Info` | docs, **GPL-3.0** | Spec de 19 partes: RPF9, TTPF, BCPack, modelos, mapa, materiales, colisión, navmesh, PSO, AWC/ADAT | **A, especificación** | Contraste de nuestros parsers y de los 678 arrays |
| `6to5m` | Rust, **GPL-3.0** | Mapa→FiveM, BCPack, colisión, LOD, MLO, navmesh, vehículos, armas, peds; sin runtime | **B, referencia GPL** | Formatos de mapa/colisión/LOD; no enlazar |
| `ivall/xcl` | Rust, **GPL-2.0** | kernelx, XGameRuntime, `d3d12_xs`, DirectStorage, XAudio2, GameInput; 24.064 shaders; detiling 909/912 | **B, referencia GPL** | Conocimiento de shims/detiling; no enlazar |
| `sammwyy/xvalkyrie` | C++20, **GPL-3.0** | Estado por función; 37/40 samples GDK | **B, referencia GPL** | Mapa de estado de shims |
| `jadeowaowa/scarlett-layer` | C++, **Apache-2.0** | Loader + reescritura de imports a `d3d12_xs`, DirectStorage, `xmem`, `xgameruntime`; 74 checks | **B, referencia Apache**; Windows x86-64 | Reutilizar el diseño de import rewriting si se hace shim; no es drop-in |
| `realdody/americas-recomp` | C++ | Cobertura SPIR-V: pixel 99,97%, compute 99,6%, mesh 99,5%, geometry 100%, vertex 64,7% | **B, validador** | Oráculo de `rdna2spirv.py`; el hueco de VS es el `.exe` |
| `ItsNotRexed/Leonida` | Python/C# | 26.503 shaders a SPIR-V; PE loader con ejecutable de reemplazo; no bootea | **B, referencia** | Contrastar corpus y notas del loader |
| `AnyPS5` / `GTAVI-Recomp` | recompiladores | RDNA2→SPIR-V; ≥99,6% por etapa | **B, validadores** | Contrastar nuestra salida SPIR-V |
| `bink-player-mac` | macOS | Wrapper del reproductor RAD | **C, no aplica** | Ninguna; `bk2mp4.sh`/librempeg es la referencia |
| `TomBox`, `ScarlettX`, `XValkyrie`, `TuxBox`, `PercyScarlett`, `xbox-emulator` | Windows/Linux x86-64 | Capas de shims; ninguna arranca GTA VI | **C, no aplica como drop-in**; referencia | Ninguna para ARM64 |

**Prioridad por bloqueo.**

1. **Bink2 (8,8 GB, 797 streams).** `bink2-decoder` es el candidato más barato:
   Rust puro, Apache-2.0, sin dependencias. Falta probarlo con un `.bk2` real y
   cross-compilarlo; OpenScarlett queda como contraste C++.
2. **BCPack no BC1 (1.283).** SixNG ya decodifica BC7 retail limpio; el lote
   debe cubrir BC7/BC6H/BC5/BC4/BC3 y comparar una muestra con OpenScarlett.
   Las 1.352 BC1 que no entraron en el lote son el siguiente +1.352.
3. **ETPF array/volume (678) y compactos (150).** SixNG soporta arrays,
   cubemaps y R16F; `ttpfs-viewer` valida los layouts. Es el paso que más
   acerca a 99,7%.
4. **BC6H/HDR.** SixNG y OpenScarlett decodifican; falta tonemap explícito y
   comparar contra el DDS BC6H. Afecta a 45 BCPack + 132 relajadas + 749
   exportables.
5. **Shims/GDK.** OpenScarlett y `scarlett-layer` son la mejor referencia de
   imports/COM, pero son Windows x86-64; portar esa superficie a Android es
   C++ acotado, no drop-in.
6. **RPF9.** No hay repacker nuevo en el índice; seguimos con `rpfpatch.py`
   (rewrite in-place de 64 KiB) y carving. El TOC cifrado y la clave siguen
   atados al `.exe`.
7. **Vertex fetch shader.** `americas-recomp` valida el 64,7% de los VS; el
   resto necesita el `game.exe`, que no está.

**Descartado para el `.so`:** todo GPL (SixNG, xcl, xvalkyrie, 6to5m), macOS
(6stars, bink-player-mac) y GUI Windows (rpf9-explorer). Enlazables: MIT/Apache
(OpenScarlett, scarlett-layer, ttpfs-viewer, bcpack-rs, bink2-decoder).

### Lo que esto cambia, punto por punto

1. **BCPack deja de ser un blocker duro** para BC1/3/4/5. BC6H/BC7 siguen en
   progreso, así que los mips que dependen de ellos siguen bloqueados.
2. **La extracción RPF9 ya no es nuestra**. Hay cinco extractores
   independientes (Rust, C#, Python). Lo que sigue siendo nuestro es el
   **repacker de tamaño fijo** (`rpfpatch.py`), porque nadie más lo necesita.
3. **El shim GDK ya no es "sin precedente"**. Hay shims que corren samples
   oficiales y títulos retail. Portar esa superficie a Android es trabajo de
   C++ acotado, no investigación abierta.
4. **La traducción x86-64 → ARM64 sigue siendo la única pieza sin evidencia
   externa.** Todos esos proyectos corren el código del juego *nativamente*
   porque el host también es x86-64. Ninguno mide el 1.72× que nosotros
   estimamos. Ni lo confirma ni lo refuta.
5. **Los vertex shaders tienen un agujero que solo cierra el ejecutable.**
   `americas-recomp` valida el 64.7% de los VS porque el resto necesitan el
   vertex fetch shader real, que vive en `game.exe`.
6. **El conteo de shaders no cuadra.** Nosotros medimos 26,503 en el paquete;
   `xcl` reporta 24,064 en un `shaders.rpf`. Hay que reconciliar el criterio
   (¿mallas incluidas? ¿variantes?) antes de citar un porcentaje.

### Advertencia de seguridad

El propio índice avisa: no hay GTA VI jugable en PC, el build que circula no
tiene ejecutable, y los "launchers" que aparecen son falsos o malware — uno
incluso lleva un certificado autofirmado `CN=Rockstar Games, Inc.` con su clave
privada incluida. Nuestro `<GTA6_RUNTIME>` es un loader
`--dry-run`: **no se ejecuta en este proyecto**, solo se inspecciona como PE.

### Licencias

MIT/Apache permiten enlazar en un port cerrado: OpenScarlett, scarlett-layer,
bcpack-rs, ttpfs-viewer. GPL (xcl, xvalkyrie, SixNG, AnyPS5) se puede leer y
usar como herramienta, pero **no enlazar**. Esa distinción decide qué código
entra al `.so` y qué se queda en `tools/`.

---

## 6. Almacenamiento

Hay dos números y no son intercambiables: el **modelo** sobre los 357.115
descriptores (techo si se recuperan las 48.215 texturas no exportables) y el
**budget medido** sobre las 308.900 estrictas (321.095 con el perfil relajado)
que el lector `.ttpf` exporta. El
modelo da **149,22 GB virtuales** frente a los **151,591 GB virtuales medidos**
(−1,6%), así que sirve para presupuestar. Los **62,217 GB físicos** son BCPack
comprimido (2,44:1); ASTC no tiene un BCPack equivalente, por eso el plan se
compara contra bytes ASTC reales y no contra esos 62,2 GB.

| Plan (tope 512 px) | Modelo 357.115 | Medido exportable | vs virtual |
|---|---:|---:|---:|
| ASTC 4x4, misma resolución | 227,5 GB | — | 150% |
| ASTC 6x6, misma resolución | 102,2 GB | — | 67% |
| ASTC 8x8, misma resolución | 56,9 GB | — | 38% |
| ASTC 4x4 | 65,52 GB | **65,52 GB** | 43% |
| ASTC 6x6 | 35,73 GB | **29,78 GB (27,73 GiB)** | 24% |
| ASTC 8x8 | 19,67 GB | **16,39 GB (15,27 GiB)** | 13% |
| ASTC 6x6, tope 256 px | 11,31 GB | **9,59 GB (8,94 GiB)** | 7,5% |
| **6x6 + normales 4x4 (estricto)** | - | **31,43 GB (29,27 GiB)** | 25% |
| **6x6 + normales 4x4 (relajado, 321.095)** | - | **32,976 GB (30,71 GiB)** | 26% |
| **+ 32.527 BCPack recuperadas** | - | **36,70 GB (34,18 GiB)** | 29% |
| Lo anterior, solo top mip | - | 27,38 GB | 22% |

La diferencia entre modelo y medido no es un error: el modelo cuenta las
357.115 y el tamaño del top mip declarado; el budget cuenta las 308.900
exportables y usa `ExportWidth/Height`, que en muchas texturas empieza en un
mip inferior. Por eso terrain baja de ~1,03 a ~0,62 GiB por pool y UI de 0,746
a 0,289 GiB. El modelo sigue siendo el techo conservador si BCPack se recupera.

El tope de 512 px es la palanca: 132.666 texturas (37,1%) superan 512 px y
concentran el **83,9%** de los bytes BC virtuales; solo 8.784 (2,5%) superan
1024 px y son el 19,3%. A 480p interno, 512 px es ~1:1. El plan elegido es
**6x6 para color y 4x4 para BC4/BC5/BC6H**, medido en **31,43 GB** para las
308.900 estrictas y **32,976 GB** para las 321.095 del perfil relajado.

**BCPack ya no es un agujero.** `bcpack-rs` recuperó **32.527 de 32.557**
texturas BCPack BC1 (99,91%) y escribió **9,17 GB** de DDS en 444,8 s. Los 30
fallos no eran BC7: son BC1 512×256 con un `mips=2` que sobrepasaba el hueco y
entraba en el chunk 0x1C de la textura siguiente; SixNG los recupera con
`fix_mip_counts` (detalle en `STATUS.md` §5.16). Eso sube la cobertura a
**353.622 texturas (99,02%)** y el plan híbrido a **36,70 GB** (32,976 + 3,72
de las recuperadas). Quedan 3.493 sin procesar: 2.665 BCPack no BC1 o fallidas,
678 arrays/volúmenes ETPF y 150 de mips compactos. Si se añaden los 30, la
cobertura es 353.652 (99,03%) y quedan 3.463.

| Concepto | GB |
|---|---:|
| Paquete original | 223,9 |
| Texturas BC físicas | 62,2 |
| Texturas ASTC híbridas + BCPack | 36,70 |
| Ahorro en texturas | -25,50 |
| Audio → Opus (22,69 GB referenciados) | −10,7 |
| Quitar Bink2 (797 streams) | −8,8 |
| **Total** | **178,9** |
| Libre en el teléfono | 192 |
| Margen | **~13,1** |

Si el lote se queda en **top mip** (sin cadena de mips), el coste ASTC baja a
**27,38 GB**, el total a **~169,6 GB** y el margen sube a **~22,4 GB**. Es la
palanca de espacio si el margen de 13,1 GB no basta para el resto del port.

Con 8x8/512 y el perfil estricto el total baja a ~158,6 GB (margen ~33 GB), a
costa de detalle en albedo: el peor caso medido cae a 28,84 dB. Si se recuperan
las 3.493 restantes, el coste adicional no está medido; por tamaño (BC1/BC7 de
512 px) es <1% del presupuesto, así que el margen de ~13 GB se mantiene.

La cifra anterior de "77,5 GB a misma resolución" no se reproduce con el set
completo: 4x4 da 227,5 GB y 6x6 da 102,2 GB. Queda sustituida por la tabla de
arriba, que sí está validada contra el virtual medido. La calidad 6x6 está
medida, no supuesta: PSNR mediana 53,42 dB y mínimo 33,28 dB en 12 texturas
reales con `-thorough` (detalle en `STATUS.md` §5.14).

---

## 7. Plan de 10 semanas (bloqueado)

| Semana | Trabajo | Criterio de aceptación |
|---|---|---|
| W1 | scheduler 8→4 + afinidad | p99 del hilo principal baja ≥ 15% |
| W2–3 | spinlocks → futex | sin espera activa; p99 estable |
| W3–4 | prefetch + working set (sustituye hugepages) | menos fallos de caché medidos |
| W3–4 | 1 frame in flight | **hecho en Phase 0** |
| W5 | input directo en render thread | latencia de input −1 frame |
| W6 | late-latch de cámara | latencia de cámara −1 frame |
| W6–7 | motion blur + TAA clamp | **hecho en Phase 0** |
| W7–8 | streaming async + precarga de PSO | sin hitches de textura |
| W9–10 | batching de submission D3D12 | menos submits por frame |

Prioridad de calidad: **latencia (129→58 ms) > fluidez (3:1 + blur) > fps**.
Un cambio que suba fps pero empeore latencia se rechaza.

---

## 8. El binario ya está aquí (23 nov)

Hecho sobre `game.exe`, siempre en estático y sin ejecutarlo:

| Paso | Estado | Resultado |
|---|---|---|
| `pe_inspect.py --rtti --json` | hecho | 587 imports, 10 secciones, 209 nombres RTTI |
| `rtti_scan.py` | hecho | 209 nombres; 0 vtables de clase recuperables |
| Ghidra imports/GDK | hecho | mapa GDK/D3D12 en `docs/SCARLETT_EXE_ANALYSIS.md` |
| Ghidra top-20 | hecho | 17/20 decompiladas (`build/recomp/ghidra_top.c`) |
| Ranking de funciones | hecho | `docs/HOT_FUNCTIONS.md`; top 200 en `build/recomp/top200.csv` |
| Traductor x86-64 → C → ARM64 | prototipo | 206.612 candidatas (69,04 %); 49/50 traducidas, 0 faults en wasm; `.o` ARM64 real |
| Call graph desde el entry | pendiente | separa load-time de per-frame |
| Vertex fetch shader | pendiente | bloquea el 35,3 % de los VS |
| Reparto 8→4 de W1 | pendiente | sin medir en dispositivo |

El binario es x86-64: no corre en el teléfono. Su valor es **estático**: dice
qué llamadas hay que shim-ear, dónde están los locks y qué kernels dominan el
frame. El detalle del traductor está en `docs/RECOMPILER.md`.

---

## 9. Riesgos, ordenados por impacto

1. **Traducción x86-64 → ARM64 a 1.72×.** Es la única pieza sin evidencia
   externa: ningún proyecto del ecosistema la mide porque todos corren en
   x86-64. Si empeora a 3×, el nivel 1 no llega y no hay plan B barato.
2. **Shim GDK → ARM64 Android.** Ya no es "sin precedente" en lo funcional
   (`OpenScarlett`, `xcl`, `xvalkyrie` lo tienen), pero todos son x86-64. Portar
   esa superficie a Android sigue siendo trabajo acotado y sin validar.
3. **Vertex fetch shader.** El 35.3% de los vertex shaders no valida sin él.
   Vive en `game.exe`. Sin ejecutable, ese 35% queda a ciegas.
4. **Térmica sostenida.** 1.33× es una estimación; el soak de 20 min la mide.
5. **RPF9 sin repacker.** La extracción ya la resuelven terceros; el rewrite de
   tamaño fijo (`rpfpatch.py`) sigue siendo nuestro y no está probado a escala.
6. **ASTC/BCPack.** Hay decoders clean-room (34.7 dB mediana, 600/600), pero
   BC6H/BC7 están a medias y nuestro pipeline no ha empezado. La calidad de los
   mips BCPack es el techo, no la velocidad.
7. **Memoria.** 7.2 GiB parecen suficientes, pero el juego real no es Phase 0.
8. **Licencias.** GPL (`xcl`, `xvalkyrie`, `SixNG`) no se puede enlazar en un
   port cerrado. Un atajo tentador puede contaminar el binario entero.

---

## 10. Qué demuestra Phase 0 y qué no

**Demuestra**: que el dispositivo sostiene el pipeline (5 RT, sombras en
cascada, TAA, blur, upscale) a 30 fps con GPU de sobra, y que el presupuesto
de banda ancha alcanza a 480p interno.

**No demuestra**: que la CPU traducida llegue a 30 fps. Eso depende del binario
y de los parches, y es exactamente lo que mide el plan de 10 semanas.

Tampoco demuestra que los shaders del juego corran en el Adreno: Phase 0 usa
cinco shaders escritos a mano. El camino RDNA2 → SPIR-V 1.1 está probado con
**93** shaders retail (§4b): 93/93 traducen y validan en Vulkan 1.2, 73/93 en
Vulkan 1.1, y los 20 fallos son mesh shaders que el Adreno no puede ejecutar
pero que se bajan a compute. Sigue faltando el 35.3% de vertex shaders que
necesita el vertex fetch shader del ejecutable.
