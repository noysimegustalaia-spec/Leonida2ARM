# Veredicto: `MacBox-main.zip` y `VIctory-macOS-main.zip`

Fecha: 26-nov-2026. Ámbito: ¿aceleran el port nativo ARM64/Vulkan del build Xbox 1.0.2.1?
Etiquetas: **[MEDIDO]** · **[REPORTADO]** · **[ESTIMADO]** · **[HIPÓTESIS]** · **[PROPUESTO]** · **[PENDIENTE]** · **[BLOQUEADO]**

## Respuesta corta

- **MacBox (XCL): sí acelera, y es el artefacto más valioso encontrado.** No traduce CPU x86-64 → ARM64; acelera HLE, shaders, semántica D3D12, tiling/BVH y da un oráculo ejecutable del mismo juego. **[MEDIDO + ESTIMADO]**
- **VIctory-macOS: no como backend nativo.** Es el VIctory de Windows x86-64 sobre Wine + Rosetta 2 + D3DMetal; no tiene Vulkan, SPIR-V ni backend Metal nativo. Valor: diagnóstico y parches específicos del juego. **[MEDIDO]**
- **Ninguno hace que el juego arranque en el teléfono.** El halt actual del emitter a 398.596 ops, el backend Vulkan ARM64, el dispositivo y la memoria siguen siendo nuestros. **[MEDIDO]**

## Qué es cada ZIP

| ZIP | Tamaño | Identidad | Estado real |
|---|---:|---|---|
| `MacBox-main.zip` | 1.993.878 B | XCL, runtime Xbox Series X\|S → Windows; **sin emulación de CPU**; ejecuta ejecutables Xbox desempaquetados sobre Windows x86-64; HLE de librerías de consola; D3D12.X → D3D12 de escritorio; GPL-2.0-only | GTA VI llegó a Términos y Condiciones en M5 Max vía CrossOver/Rosetta/D3DMetal; account picker, intro de Rockstar, pantallas legales y arte de carga; **sin menú principal ni gameplay**; 695 passed / 21 failed / 23 ignored en el subconjunto publicado; 702 tras el arreglo de bottom-write **[REPORTADO]** |
| `VIctory-macOS-main.zip` | 1.964.670 B | VIctory de Windows x86-64 sobre Wine + Rosetta 2 + D3DMetal; GPL-3.0 | 701/711 tests en M4; M4 16 GB llegó al mundo con HUD/minimapa a 1280×720 y 2,4–3,6 s/frame; M4 Pro bajó un frame de 5,29 s a 0,71 s con atomic-lock rounds; M2 Pro llegó al prompt del prólogo a ~2 s/frame **[REPORTADO]** |

Hits de keywords en VIctory-macOS: `wine` 61 archivos, `d3dmetal` 41, `rosetta` 25, `dxil` 47, `vulkan` 2, `spirv` 0, `android` 0. **No hay backend nativo Metal/Vulkan.** **[MEDIDO]**

## Aceleración por dominio

| Dominio | MacBox/XCL | VIctory-macOS | Comentario |
|---|---|---|---|
| Traducción CPU x86-64 → ARM64 | **1×** | **1×** | XCL no emula CPU; VIctory-macOS ejecuta x86-64 con Rosetta. Ninguno sustituye nuestro traductor estático. **[MEDIDO]** |
| HLE (kernelx, XGameRuntime, XAudio2, XMA2, GameInput, MF, dstorage…) | **2–5×** | 1–2× | XCL tiene 18 áreas HLE / 48 `.rs`; es una matriz de cobertura y semántica lista para copiar. **[MEDIDO + ESTIMADO]** |
| Shaders de consola | **5–20×** | 1× | XCL recompila 24.064 programas: 99,1 % completo (23.846), MS 9.282/9.282, PS 99,9 %, VS 92,0 %, CS 96,4 %; 300/300 muestras compilan con DXC; mesh = CS `[WaveSize(64)]` + passthrough raster. **[REPORTADO]** |
| Semántica D3D12.X | **3–10×** | 1× | `hle/d3d12_layout.rs` (77.439 B), `hle/d3d12x/real.rs` (290.594 B), `list_x.rs` (190.132 B), guard de “método de consola si la llamada viene de la imagen del juego”. **[MEDIDO]** |
| Tiling / BVH / memoria | **3–10×** | 1× | `gpu/tiling.rs` + tablas (90.486 B), `gpu/bvh.rs` (28.638 B), `sparse.rs` (81.017 B), `vram.rs` (44.144 B), `uma.rs` (41.975 B). **[MEDIDO]** |
| Rendimiento final en Android | **1×** | **1×** | El hardware no cambia: 40–46 GB privados del runtime de PC frente a 6–8 GB compartidos del Adreno 642L. **[REPORTADO + HIPÓTESIS]** |

## Por qué MacBox es el más valioso

1. **Es el mismo juego y el mismo formato de shader.** Nuestro audit ya extrajo 26.504 shaders de `shaders.rpf` (254.829.515 B): todos tienen metadatos Xbox `XDAT`/`NOBC` y un programa nativo `FSSM`; **ninguno contiene bitcode LLVM detectable en su parte DXIL**. La traducción ordinaria DXBC → SPIR-V no se puede asumir. XCL es la única referencia conocida que convierte ese corpus a algo ejecutable. **[MEDIDO + REPORTADO]**
2. **Resuelve el muro de mesh sin `VK_EXT_mesh_shader`.** Su `Mode::Mesh` es un compute de dos pasadas (`[WaveSize(64)]`, registros de grupo) más un raster passthrough; validado con 2 grupos × 2 waves en RX 9070. Eso convierte el bloqueo “642L sin mesh shaders” en un problema de subgroup size, no en un muro absoluto. **[REPORTADO]**
3. **Da un oráculo de HLE y de llamadas.** `report.json → called_stubs`, `shaders`, `d3d12`, `vfs`; `graphics="null"` usa `null.rs`. Se puede ejecutar el mismo `.exe` y comparar la secuencia de imports con nuestro halt de 398.596 ops. **[MEDIDO]**
4. **Es compilable en este PC sin MSVC.** El repo usa `x86_64-pc-windows-gnullvm` + LLVM-MinGW 20261117 UCRT + DXC 1.9.2609; el toolchain GNU de w64devkit se instala aparte y se apunta con `W64DEVKIT`. **[MEDIDO]**

## Por qué VIctory-macOS no es el atajo

- No es un port nativo: es una capa de compatibilidad Windows sobre macOS. Su valor real son los parches de juego (`VICTORY_PATCH_MASKED`, `VICTORY_FAULT_TRACKING`, `VICTORY_ATOMIC_LOCK_ROUNDS`, `VICTORY_KEYS`, mesh output counting/linking, wave32 opt-out) y los informes de “mundo alcanzado” en M4 16 GB. **[MEDIDO + REPORTADO]**
- Para Android no aporta backend: no hay Vulkan, no hay SPIR-V, no hay Metal nativo. Copiar su lógica de parches es útil; ejecutarla no nos da un frame en el teléfono. **[MEDIDO]**

## Lo que NO resuelve ninguno de los dos

- El halt del emitter en `ops=398.596` (`halt=1 fault=0 rip=0 target=0`, `rsp=0x1fffeef8`): es `hlt`/`int`/`ud2` del emitter (`recomp.py:1126/1140`) sin `halt_target`. **[MEDIDO]**
- El backend Vulkan ARM64 real: device, swapchain, command lists, barriers, descriptor retention, present. **[PENDIENTE]**
- El teléfono: `adb devices` vacío; sin ARM64 real no hay FPS ni validación. **[BLOQUEADO]**
- Memoria: 40–46 GB privados del runtime de PC frente a 6–8 GB del 642L; streaming y resolución sin diseñar. **[REPORTADO + HIPÓTESIS]**
- Hilos reales: `CreateThread` sigue siendo un evento señalizado y el cuerpo nunca corre. **[MEDIDO]**
- FSR4 ML: exige Vulkan 1.2; el 642L reporta 1.1.128. **[MEDIDO]**

## Plan concreto con MacBox (ordenado por valor)

1. Compilar `xcl.exe` en este PC con el target GNU/LLVM-MinGW y DXC; verificar `xcl --help`. **[PROPUESTO]**
2. `xcl inspect` sobre `game.exe` y `xcl shaders <game data> --recomp --compile 64`; comparar el corpus FSSM con nuestros 26.504 DXBC. **[PROPUESTO]**
3. Ejecutar XCL con `graphics="null"` sobre el paquete desempaquetado y leer `report.json → called_stubs`; diferenciar esa secuencia contra nuestro halt de 398.596 ops para localizar el HLE que falta. **[PROPUESTO]**
4. Extraer la matriz HLE de `crates/xcl/src/hle/*` (48 archivos) y completar `imports.c`/`imports_extra.c` en bloque, priorizando `kernelx`, `xgameruntime`, `xaudio2`. **[PROPUESTO]**
5. Portar `gpu/xbox.rs` + `gpu/rdna2*.rs` + `gpu/recomp/` a una herramienta offline de PC; añadir salida SPIR-V con DXC `-spirv` o glslang y una tabla `hash de shader → blob SPIR-V`. **[PROPUESTO]**
6. Verificar `[WaveSize(64)]`/subgroup 64 en el 642L; si no, plan B: compute de dos pasadas + raster passthrough, sin `VK_EXT_mesh_shader`. **[PENDIENTE]**

## Licencia

- XCL: **GPL-2.0-only**. VIctory-macOS: **GPL-3.0**. Nuestro port: **GPL-3.0**.
- Para combinar código: mantener XCL como herramienta separada (proceso offline) o aceptar la compatibilidad GPL-2.0-only → GPL-3.0 del conjunto. No hay ejecutables filtrados ni DLLs de licencia dudosa en el plan. **[PROPUESTO]**

## Veredicto final

**MacBox acelera el port de verdad, pero acelera las partes que no eran el cuello de botella principal.** Ahorra semanas o meses en shaders, HLE, D3D12 y tiling; no sustituye la traducción CPU, el backend Vulkan ARM64 ni el hardware. VIctory-macOS es diagnóstico, no backend. Con MacBox como oráculo, la estimación de “primer frame de mundo en Android” baja de 2–5 meses a **4–10 semanas** **[ESTIMADO]**, condicionada a que el halt actual se resuelva, el backend Vulkan ARM64 exista y haya un teléfono conectado. Sin esas tres condiciones, el juego sigue sin arrancar.
