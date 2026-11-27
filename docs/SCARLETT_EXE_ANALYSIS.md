# GTA VI — Análisis estático de `game.exe`

**Fecha:** 2026-11-23
**Objeto:** `<GTA6_GAME_EXE>`
**Método:** análisis estático exclusivo (PE, imports, strings, `.pdata`, desensamblado con `llvm-objdump`). **El binario no se ha ejecutado ni se ejecutará.**
**Marcas:** **[medido]** = leído del binario o del disco; **[estimado]** = inferencia razonada; **[no encontrado]** = no localizado con la evidencia actual.

---

## 1. Resumen ejecutivo

El `.exe` es el **ejecutable principal real de GTA VI para Xbox Series X|S**, build `1.0.2.1` de la rama `master`, proyecto interno `americas` / `sub_story`. No es un loader, no está empaquetado y no lleva anti-tamper. Es la pieza que faltaba en la auditoría de viabilidad del 21-nov: desbloquea el análisis de código, pero **no convierte el juego en ejecutable en Android ni en PC**.

Los tres hallazgos que más cambian el plan son:

1. **El upscaler real es FSR 4.1.1 INT8 para Scarlett**, no FSR 3.1.5. El `FileVersion 3.1.5.0` del DLL es la versión del SDK FidelityFX, no la del efecto. **[medido]** por strings (`4.1.1`, `FSR4-i8`, `FFX_EFFECT_FSR4UPSCALER`, `FFX_FSR4_XBOX_ACO`) y por el nombre interno del módulo (`..._fsr4_full_720p1080p_input_sanitize_scarlett_opt2.dll`).
2. **El paquete completo pesa 224,00 GB (208,62 GiB), en 22 RPF**, no ~115 GB. El conteo anterior era parcial: faltaban `story000.rpf` (18,65 GiB) y `core_bvh4.rpf` (7,73 GiB), entre otros. **[medido]** en disco.
3. **El motor es masivamente multihilo y lock-heavy**: 7.305 `lock cmpxchg`, 2.756 `pause`, 113 `lock xchg`, 181 `lock inc/dec`, 4 `lock bts` repartidos en 299.257 funciones. **[medido]** Esto define el riesgo nº 1 de cualquier recompilación x86-64 → ARM64: el orden de memoria.

Conclusión operativa: **Phase 0 no cambia** (el demo Vulkan es autónomo y no usa el `.exe`). Lo que cambia es el mapa de blockers para Phase 1+: FSR4 ML no es portable a Adreno 642L, 9.282 shaders usan mesh stage (no soportado en Vulkan 1.1 de Adreno 6xx) y el corpus de shaders sigue encerrado en RPF9.

---

## 2. Identidad y procedencia

| Dato | Valor | Fuente |
|---|---|---|
| Tamaño | 120.181.760 B (114,61 MiB) | **[medido]** |
| SHA-256 | `E95020B2…D5A08993` (truncado) | **[medido]** |
| Timestamp PE | 2026-11-13 21:40:36 UTC | **[medido]** |
| Arquitectura | x86-64 (PE32+), subsistema Windows GUI | **[medido]** |
| Image base | `0x140000000` | **[medido]** |
| Entry point | RVA `0x56a1ec8` | **[medido]** |
| Secciones | 10, sin `.rsrc` | **[medido]** |
| `.text` | 99.875.174 B (95,25 MiB) | **[medido]** |
| `.pdata` | 299.257 entradas `RUNTIME_FUNCTION` | **[medido]** |
| IAT | 587 slots | **[medido]** |
| Strings | 214.788 | **[medido]** |
| RTTI | 209 nombres, todos Xbox Live/STL → código de juego con `/GR-` | **[medido]** |
| Compilador | `clang.19.1.7_rsg-llvm (RSG-LLVM 0.0.55 38d77e1a...)` | **[medido]** |
| Enlazador | LLD (GUID de PDB termina en `LLD PDB.`, age 1) | **[medido]** |
| PDB | `<GAME_PDB>` (ruta interna del proyecto; no se publica) | **[medido]** |
| Anti-tamper | Ninguno (sin Denuvo/Arxan/VMProtect/Themida/SecuROM/EAC/BattlEye) | **[medido]** |
| Empaquetado | Ninguno; entropía normal de secciones | **[medido]** |

El SHA-256 se publica truncado; el valor completo se conserva fuera del
repositorio y el ejecutable no se distribuye.

**Lectura:** el binario es una build de desarrollo/master de Rockstar San Diego/New England para la consola Scarlett, compilada con su fork de LLVM 19. La ausencia de Rich header y el marcador `LLD PDB.` son consecuencia de RSG-LLVM/LLD, no de manipulación. **[medido + estimado]**

---

## 3. Qué es y qué no es

**Es:**
- El executable principal del juego, con el runtime completo: arranque, device D3D12, streaming, audio, vídeo, entrada, servicios Xbox Live.
- Un binario único de 95,2 MB de código, sin módulos de juego separados. **[medido]**
- La referencia de comportamiento del motor RAGE en su variante Scarlett.

**No es:**
- Un loader ni un launcher: no hay etapa de descifrado/desempaquetado. **[medido]**
- Ejecutable en PC: depende de `gameos.xvd`, `d3d12_xs.dll`, `xmem.dll`, `AcpHal.dll`, `chad.dll`, `xapu.dll`, `xg_xs.dll`, `XCRDAPI.dll`. **[medido]**
- Ejecutable en Android: no hay backend Vulkan, ni AAudio, ni asignador Android; todo el I/O y la memoria pasan por GDK. **[medido + estimado]**

---

## 4. Qué hace: arranque y subsistemas

Sitios de llamada localizados por xref a la IAT y a los thunks (`jmp [rip+x]`), mapeados a función contenedora vía `.pdata`. **[medido]**

| Subsistema | API | Sitios | Función contenedora |
|---|---|---|---|
| Device gráfico | `D3D12XboxCreateDevice` | 1 | `0x2478440` |
| Memoria virtual GPU | `D3D12ConfigureVirtualMemoryX` | 1 | `0x1e1cf60` |
| I/O asíncrono | `DStorageGetFactory` | 1 | `0x1d8e4d0` |
| Upscaler | `ffxCreateContext` | 1 | `0x28ef1d0` |
| Upscaler | `ffxDispatch` | — | `0x28ef700` |
| Memoria | `XMemAlloc` | 3 | `0x1d6bdf0`, `0x2474500`, `0x5b52510` |
| Memoria | `XMemVirtualAlloc` | 23 | concentradas en `0x1e1cf60`, `0x1e6c110`, `0x1e86440` |
| Vídeo | `BinkOpenWithOptions` | 2 | `0x442ea70`, `0x442efe0` |
| Vídeo | `BinkDoFrameAsyncMulti` | 2 | `0x2ef0e0` |
| Hilos | `CreateThread` | 2 | `0x1ad0fd0`, `0x55e8858` |
| Topología CPU | `GetLogicalProcessorInformation` | 1 | `0x1f67680` |
| Texturas | `XGCreateTextureComputer` | 4 | — |
| Texturas | `XGSuggestSwizzleMode` | — | — |

### 4.1 Device D3D12

`0x2478440` guarda `xmm6/xmm7`, reserva `0x228` de pila, lee globales de configuración (`0x14a943910`, `0x14a9439a0`, `0x14a943956`) y llama una sola vez a `D3D12XboxCreateDevice` en `0x24785b7`. Es el **único punto de creación del device**. **[medido]**

Consecuencia: la abstracción de device está centralizada; sustituirla por Vulkan es viable sin tocar 299k funciones. El problema no es el device, es todo lo que cuelga de sus vtables COM. **[estimado]**

### 4.2 Memoria virtual

`0x1e1cf60` llama a `D3D12ConfigureVirtualMemoryX` y a `XMemVirtualAlloc` seis veces (reserva/commit). Es el camino de memoria virtual de GPU. **[medido]**

Los 23 sitios de `XMemVirtualAlloc` son un número manejable: un shim sobre `mmap`/`memfd` con reserva `PROT_NONE` + commit `PROT_READ|WRITE` puede cubrirlos. **[estimado]**

### 4.3 Topología de CPU

`0x1f67680` implementa el patrón estándar de dos llamadas a `GetLogicalProcessorInformation`:

1. Llama con buffer nulo; comprueba `ERROR_INSUFFICIENT_BUFFER` (`0x7A`).
2. Reserva el tamaño devuelto alineado a 32 B.
3. Recorre las entradas; cuando `Relationship == 0` (`RelationProcessorCore`), hace `popcnt` de `ProcessorMask`.
4. Acumula en dos globales: `0x1471be5c0` (núcleos físicos) y `0x1471be5c4` (procesadores lógicos).

**[medido]** el código; **[estimado]** la semántica exacta de los contadores.

No hay imports de `GetSystemInfo`, `GetActiveProcessorCount` ni `GetMaximumProcessorCount`: **toda la topología sale de `GetLogicalProcessorInformation`**. **[medido]**

### 4.4 Hilos

Solo **dos** sitios directos de `CreateThread`, ambos wrappers genéricos:

- `0x1ad0fd0`: crea el hilo **suspendido** (flags `4`), pila de `0x8000` (32 KB), y luego aplica prioridad/afinidad con `SetThreadGroupAffinity`. Tiene **6 llamadores directos**: `0x1ad0ef0`, `0x43adb20`, `0x43adbc0`, `0x43c38a0`, `0x5a3f4c0`, `0x5cb1740`. **[medido]**
- `0x55e8858`: inicialización con pila de `0x10000` (64 KB) y eventos; **sin llamadores directos** (se invoca por puntero). **[medido]**

El llamador `0x5a3f4c0` resultó ser un hilo **singleton**, no el pool: el `8` cercano era un falso positivo. **[medido]**

**Conteo exacto de workers del job scheduler: [no encontrado].** No está en los sitios de creación; debe calcularse a partir de los contadores de topología y propagarse por estructuras. Localizarlo requiere análisis de flujo en Ghidra sobre `0x1f67680` y sus lectores.

### 4.5 Bloqueos y concurrencia

| Patrón | Ocurrencias |
|---|---|
| `lock cmpxchg` | 7.305 |
| `pause` | 2.756 |
| `lock xchg` | 113 |
| `lock dec` | 114 |
| `lock inc` | 67 |
| `lock bts` | 4 |

**[medido]** sobre `.text`.

Funciones con más sitios atómicos (candidatas a scheduler/asignador/streaming):

| Función | Sitios | Desglose |
|---|---|---|
| `0x3873b60` | 82 | 62 cmpxchg + 20 pause |
| `0x3d15ee0` | 56 | 32 + 24 |
| `0x24de8b0` | 50 | 42 + 8 |
| `0x68f130` | 45 | 43 + 2 |
| `0x387fc40` | 40 | 31 + 9 |
| `0x124f690` | 38 | 29 + 9 |
| `0x5194b30` | 36 | 24 + 12 |
| `0x26da030` | 34 | 26 + 8 |
| `0x4e40a00` | 34 | 26 + 8 |
| `0x171fe20` | 30 | 24 + 6 |
| `0x1de0d80` | 30 | 20 + 10 |

**[medido]** los conteos; **[estimado]** la identificación de cada función.

### 4.6 FSR

El módulo cargado es `amd_fidelityfx_upscaler_xbox.dll` (786.432 B, x86-64, 5 exports: `ffxConfigure`, `ffxCreateContext`, `ffxDestroyContext`, `ffxDispatch`, `ffxQuery`). **[medido]**

Strings internos:

- `4.1.1` + `FSR4-i8` en el mismo bloque.
- `FFX_EFFECT_OPTICALFLOW`, `FFX_EFFECT_FSR4UPSCALER`, `FFX_EFFECT_MLFRAMEGENERATION`, `FFX_EFFECT_MLD`, `FFX_EFFECT_NRC`.
- `FFX_FSR4_XBOX_ACO`.
- Nombre interno: `amd_fidelityfx_upscaler_xbox_fsr4_full_720p1080p_input_sanitize_scarlett_opt2.dll`.

**[medido]** todos los strings.

Interpretación: el efecto es **FSR 4.1.1 en variante INT8 para Scarlett**, precompilado para una ruta 720p→1080p con saneado de entrada y optimización `opt2`. El `FileVersion 3.1.5.0` del PE corresponde al SDK FidelityFX, no al efecto. **[estimado, alta confianza]**

No se ha determinado si el juego activa `MLFRAMEGENERATION` en tiempo de ejecución: **[no encontrado]**.

### 4.7 Vídeo

`Bink2Scarlett.dll` (255.488 B) exporta **74 funciones**, incluidas `BinkOpenWithOptions`, `BinkDoFrameAsyncMulti`, `BinkRegisterGPUDataBuffers`, `BinkGetSubtitleByIndex`, `BinkOpenTrack`. **[medido]**

La auditoría previa ya verificó que decodifica 720p/1080p/4K **bit a bit idéntico** con solo `xmem.dll!XMemAlloc/Free` shimado. Ese blocker está cerrado para transcodificación; para reproducción en Android hace falta un decoder ARM64 (candidato: `bink2-decoder`). **[medido: auditoría; estimado: port]**

### 4.8 Shaders y RPF9

- `shaders.rpf` = 411.695.600 B (0,38 GiB). **[medido]**
- No contiene DXIL/DXBC en claro: está comprimido/empaquetado en RPF9. **[medido]**
- Los DXIL/DXBC embebidos en `.data` del `.exe` son **fragmentos de pipeline cache** (`9c_Wrapped`, `XDAT`, `NOBCPRIV`), no la biblioteca de shaders. **[medido]**
- Auditoría previa: 26.503 shaders recuperados, todos con metadatos Xbox `XDAT`/`NOBC` y programa nativo `FSSM`; **ninguno con bitcode LLVM detectable**. 9.282 usan mesh stage. **[medido: auditoría previa]**

---

## 5. Qué soluciona

1. **Cierra el blocker nº 1 de la auditoría del 21-nov** (“falta el ejecutable”). Ya hay código real que analizar: imports, call sites, topología, concurrencia.
2. **Confirma que el análisis estático es viable sin desempaquetar**: no hay anti-tamper ni cifrado de código. **[medido]**
3. **Fija la superficie de sustitución de APIs** para un port: D3D12X (device + memoria virtual), DStorage, XMem, XG (texturas/swizzle), FSR4, Bink2, audio Xbox (`AcpHal`/`chad`/`xapu`).
4. **Confirma el perfil de concurrencia** del motor, que es lo que decide la estrategia de port y el riesgo de recompilación.
5. **Confirma el toolchain** (RSG-LLVM 19.1.7, LLD): el código generado es regular, sin ofuscación, lo que favorece el lifting automático y la decompilación.
6. **Confirma que el device gráfico se crea en un único punto** (`0x2478440`), lo que reduce el trabajo de abstracción de GPU.

---

## 6. Qué no soluciona / no encontrado

- **No hace el juego ejecutable en Android ni en PC.** Sigue dependiendo de `gameos.xvd` y del runtime GDK. **[medido]**
- **No desbloquea los shaders.** El TOC de RPF9 sigue cifrado/empaquetado; sin parser/decompresor no hay DXIL→SPIR-V. **[medido: auditoría previa]**
- **No da el número exacto de workers** ni la fórmula de dimensionamiento del job scheduler. **[no encontrado]**
- **No da mapa de funciones completo.** Ghidra 12.1.4 está instalado, pero el auto-análisis de 299.257 funciones no se ha ejecutado. **[no encontrado]**
- **No hay símbolos**: solo la ruta del PDB, sin PDB. **[medido]**
- **No se ha medido** el coste real de los mesh shaders en Adreno 642L ni si FSR4 tiene una ruta no-ML en el módulo Xbox. **[no encontrado]**
- **No se ha verificado en dispositivo** que la CPU exponga `atomics` (LSE); el teléfono está desconectado. **[no encontrado]**

---

## 7. Impacto en el port ARM64 / Android

### 7.1 CPU y hilos

- 299.257 funciones y 95,2 MB de `.text`: **recompilación estática completa = esfuerzo de años**. Estimación: 200–500 funciones/día con lifting automático → 600–1.500 días-persona para una primera pasada; con 5 ingenieros, 4–10 meses solo para compilar, más depuración. **[estimado]**
- Estrategia realista: **recompilar subsistemas seleccionados** (renderer command buffer, streaming, audio, matemáticas, job system) y emular el resto, o no ejecutar código de juego en Phase 0.
- Los 7.305 `lock cmpxchg` se traducen a `CASAL`/`LDXR+STXR` en ARM64. Cortex-A78/A55 (Snapdragon 778G) soportan ARMv8.2 con LSE, así que `CASAL` está disponible y es la traducción eficiente. **[estimado: ISA del SoC; no verificado en dispositivo]**
- `pause` → `YIELD`. **[estimado]**
- **Riesgo nº 1: orden de memoria.** x86-64 es TSO; ARM64 es débil. Cada operación atómica necesita semántica acquire/release, y las cargas/almacenes normales dentro de algoritmos lock-free necesitan barreras o `LDAR/STLR`. Una traducción naïve “funciona” en un solo hilo y falla intermitentemente en 8. **[estimado, estándar]**
- El motor consulta núcleos físicos y lógicos vía `GetLogicalProcessorInformation`; en Android hay que sustituirlo por `sysconf(_SC_NPROCESSORS_ONLN)` + detección de clusters (A78/A55) para afinidad. **[estimado]**

### 7.2 GPU

- **D3D12Xbox → Vulkan**: un solo `D3D12XboxCreateDevice`, pero uso extensivo de vtables COM. La superficie es grande; el trabajo está en los command lists, root signatures, descriptors y estados, no en el device. **[estimado]**
- **Mesh shaders**: 9.282 shaders los usan. Adreno 642L es Vulkan 1.1.128 y no expone `VK_EXT_mesh_shader`. Hay que emular con compute + indirect draws o sustituir por vertex shaders. Es el **mayor blocker de renderer**, independiente de la CPU. **[medido: conteo; estimado: soporte Adreno]**
- **FSR 4.1.1 INT8 no es portable** a Adreno 642L: es un upscaler ML y el NPU no se puede usar para render. Para Phase 0 hay que quedarse con FSR 3.1 Vulkan (EASU/RCAS) o un escalado espacial propio, y **documentar la desviación visual**. **[medido: FSR4; estimado: no-portabilidad]**
- **RT**: `XboxBvhBuilder.dll` y `core_bvh4.rpf` (7,73 GiB) confirman BVH preconstruido. Adreno 642L no tiene RT por hardware; Phase 0 no lo usa. **[medido: DLL/RPF; estimado: implicación]**
- **Texturas**: `XGCreateTextureComputer`/`XGSuggestSwizzleMode` implican tiling/swizzle Xbox; hay que convertir a ASTC/lineal. La cobertura actual del pipeline es 99,40% (354.974 entradas), con 1.283 no-BC1, 678 ETPF, 150 compact y 30 BC1 pendientes. **[medido: proyecto]**

### 7.3 Memoria, I/O, audio, vídeo

- **XMem → Android**: 23 sitios de `XMemVirtualAlloc` y 3 de `XMemAlloc`. Un shim sobre `mmap`/`memfd` con reserva y commit es viable. **[estimado]**
- **DirectStorage → Android**: no hay equivalente directo. Opciones: `io_uring` (no en todos los kernels), `preadv2` + pool de hilos, o `mmap` de los RPF. **[estimado]**
- **Audio Xbox (`AcpHal`/`chad`/`xapu`) → AAudio/OpenSL ES + Opus.** Phase 0 ya usa un stream Opus. **[medido: proyecto]**
- **Bink2 → ARM64**: necesario solo si se usan las 8,23 GiB de `movies.rpf`. Phase 0 no usa vídeo. **[medido: tamaño; estimado: necesidad]**

---

## 8. Impacto en emulación / recompilación de CPU

| Opción | Viabilidad | Comentario |
|---|---|---|
| Recompilación estática completa | **No realista** | 299k funciones / 95 MB; años-persona. **[estimado]** |
| Traducción binaria dinámica (FEX/Box64) | **No para 30 fps AAA** | Overhead de decodificación y de emulación de TSO; el juego es lock-heavy. **[estimado]** |
| Híbrido: recompilar caliente + emular frío | **Realista a largo plazo** | Requiere perfilado en consola o instrumentación; no hay datos de perfil aún. **[estimado]** |
| No ejecutar código de juego (Phase 0) | **Ya hecho** | El demo Vulkan es independiente. **[medido]** |

Puntos concretos:

- **Semántica de memoria**: es el coste oculto. x86 TSO permite reordenar en hardware; ARM64 no. Cada `lock` debe volverse `LSE` con `al`; cada carga/almacén compartido necesita revisión. **[estimado]**
- **`popcnt`**: usado en topología (`0x1f67722`); ARM64 tiene `CNT`, traducción directa. **[medido/estimado]**
- **`gs:[0x58]`**: TLS de Windows; en Android se mapea a `pthread_getspecific` o a un registro reservado (`TPIDR_EL0`). Los callbacks TLS están en `0x1455dd4f4` y `0x1455e2bc`. **[medido]**
- **Excepciones**: `.pdata` da límites de función, no tipos. Sin RTTI (`/GR-`), la recuperación de vtables COM depende de patrones, no de metadatos. **[medido/estimado]**
- **Syscalls GDK**: `NtCreateThreadEx`, `XMem*`, `XCRDAPI`, `AcpHal` no existen en Android; cada una necesita shim o reemplazo. **[medido: imports]**

---

## 9. Impacto en Phase 0

**No cambia el entregable.** El demo Vulkan (1067×480 → 2400×1080, 30 fps, 5 colores + depth, 2 cascadas de sombra 1024², deferred, sin RT/SSR/GI/personajes/vehículos/física/IA, un stream Opus) es autónomo y no enlaza contra el `.exe` ni contra los RPF. **[medido: proyecto]**

Cambios de contexto que sí afectan a fases posteriores:

1. **No intentar igualar FSR4.** El juego usa FSR 4.1.1 INT8; el teléfono no puede. Usar FSR 3.1 Vulkan o escalado espacial y registrar la desviación como aceptada.
2. **Presupuesto de almacenamiento real: 224 GB**, no 115 GB. Si en alguna fase se copian assets al teléfono, el número correcto es 224 GB (208,62 GiB).
3. **Mesh shaders**: cualquier fase con geometría real del juego necesita plan de emulación. Phase 0 lo evita al no usar geometría del juego.
4. **El `.exe` no se ejecuta**: sigue siendo objeto de análisis estático. No hay launcher falso ni binario filtrado.

---

## 10. Cifras clave (todas medidas)

| Métrica | Valor |
|---|---|
| `.exe` | 120.181.760 B |
| `.text` | 99.875.174 B (95,25 MiB) |
| Funciones (`.pdata`) | 299.257 |
| Imports (IAT) | 587 |
| Strings | 214.788 |
| Nombres RTTI | 209 |
| `CreateThread` directos | 2 |
| `lock cmpxchg` | 7.305 |
| `pause` | 2.756 |
| `lock xchg` | 113 |
| `lock inc/dec` | 181 |
| `lock bts` | 4 |
| Paquete total | 224.001.114.630 B (208,62 GiB) |
| Archivos del paquete | 109 |
| Archivos RPF | 22 |
| `levels.rpf` | 76.155.065.056 B (70,92 GiB) |
| `audio.rpf` | 28.543.454.672 B (26,58 GiB) |
| `story000.rpf` | 20.022.508.672 B (18,65 GiB) |
| `movies.rpf` | 8.832.481.776 B (8,23 GiB) |
| `core_bvh4.rpf` | 8.297.921.520 B (7,73 GiB) |
| `navmeshes.rpf` | 6.707.512.496 B (6,25 GiB) |
| `packs.rpf` | 4.798.213.264 B (4,47 GiB) |
| `anim.rpf` | 4.407.626.384 B (4,10 GiB) |
| `shaders.rpf` | 411.695.600 B (0,38 GiB) |
| `data.rpf` | 481.544.304 B (0,45 GiB) |
| `textures.rpf` | 192.585.024 B (0,18 GiB) |
| `common.rpf` | 6.642.192 B |
| `script.rpf` | 4.358.960 B |

---

## 11. Siguientes pasos recomendados

1. **Ghidra dirigido** (no auto-análisis completo): leer los 6 llamadores del wrapper de hilos y los lectores de `0x1471be5c0`/`0x1471be5c4` para reconstruir el dimensionamiento del pool. Coste: horas, no días.
2. **RPF9**: ejecutar `rpf9dump`/`rpf9_carve.py` sobre `shaders.rpf` y `common.rpf` para confirmar compresión y extraer una muestra; sin TOC no hay nombres, pero sí contenido.
3. **Superficie Vulkan**: enumerar las vtables COM usadas en `0x2478440` y en los command lists; estimar el número de métodos D3D12 a reimplementar.
4. **FSR**: decidir formalmente el upscaler del port (FSR 3.1 Vulkan vs espacial propio) y registrar la desviación frente a FSR4.
5. **Documentación**: volcar estos hechos en `docs/STATUS.md`, `docs/PORT_PLAN.md` y `docs/RUNBOOK.md` (pendiente §5.18 y cifras corregidas).
6. **Teléfono**: al reconectar, verificar `atomics` en `/proc/cpuinfo`, reconstruir el build final, `latency.ps1`, A/B `pacer=0`, `verify.ps1`, soak de 20 min.

---

## 12. Limitaciones del análisis

- Todo el análisis es estático y de una sola pasada; no hay ejecución, ni depuración, ni perfilado.
- La identificación de funciones es por `.pdata` y xrefs, no por decompilación completa.
- La semántica de los contadores de topología y del pool es inferida; el número exacto de workers sigue **[no encontrado]**.
- El corpus de shaders procede de la auditoría previa, no de una extracción propia verificada en esta pasada.
- Las estimaciones de esfuerzo son órdenes de magnitud, no compromisos de cronograma.
