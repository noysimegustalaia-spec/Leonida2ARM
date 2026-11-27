# Estado del proyecto — Phase 0

> Documento de continuidad. Si el contexto de la conversación se pierde, esto
> es la verdad. Cada número lleva etiqueta:
> **[MEDIDO]** = salido de `vkcap`, del log del dispositivo o de un test que se
> puede volver a ejecutar. **[ESTIMADO]** = cálculo de ingeniería, no medido.
> **[SIN VERIFICAR]** = escrito pero nunca ejecutado en el teléfono.

Última actualización: 2026-11-22, sesión sin dispositivo (tarde).

> **Nota de publicación:** este documento es histórico. No se publican
> `tools/ttpf/` (la licencia de `TtpfReader.cs` no se ha verificado) ni los
> orquestadores `tools/preflight.ps1`, `tools/verify.ps1`, `tools/package.ps1`,
> `tools/slope.ps1`, `tools/latency.ps1` y `tools/soak.ps1`. Las cifras de
> texturas y los comandos que los usan son resultados de la sesión original y
> no son reproducibles con este repositorio. El estado final medido está en
> `ESTADO.md`.

---

## 1. Qué es esto

Demo nativa ARM64 + Vulkan de una escena exterior, objetivo 30 fps estables en
un Xiaomi Mi 11 Lite 5G NE. **No es el juego.** Es la prueba de que:

1. el hardware aguanta el pipeline que el juego necesitaría,
2. el presupuesto de GPU alcanza con margen,
3. el cuello de botella real está en CPU, no en GPU.

El juego completo no se puede ejecutar hoy: es x86-64, no hay código fuente y
el paquete pesa 223.9 GB. Ver `PORT_PLAN.md` para la escalera realista.

---

## 2. Hardware del dispositivo [MEDIDO]

| Dato | Valor | Fuente |
|---|---|---|
| Modelo | Xiaomi Mi 11 Lite 5G NE (`lisa`, 2109119DG) | `adb` |
| Serial | `<SERIAL>` | `adb` |
| GPU | Adreno 642L, 550 MHz máx | `vkcap` |
| Vulkan | 1.1.0 | `vkcap` |
| Android | 16 / SDK 36 | `adb` |
| heap0 | 7272.8 MiB | `vkcap` |
| Almacenamiento | 225 GB, 192 GB libres | `adb` |
| Color attachments | 8 | `vkcap` |
| subgroupSize | 64 | `vkcap` |
| Ancho de banda | 14.66 GB/s copia, 14.65 GB/s fill | `vkcap-bw.txt` |

### Lo que el dispositivo **no** tiene [MEDIDO]

- **BC1/BC3/BC4/BC5/BC6H/BC7: `sampled = 0`.** Ninguna textura comprimida BC se
  puede muestrear. El pipeline ASTC es obligatorio, no opcional.
- `VK_EXT_mesh_shader`: ausente.
- `VK_KHR_dynamic_rendering`: ausente.
- `VK_EXT_memory_budget` / `VK_EXT_memory_priority`: ausentes.
- Hugepages: no hay `/sys/kernel/mm/transparent_hugepage` ni `HugePages` en
  `/proc/meminfo`. **El lever de hugepages del plan W3–4 está muerto.**

### Lo que sí tiene [MEDIDO]

- ASTC 4x4, 6x6, 6x6-sRGB, 8x8: `sampled` + `linear` + `minmax`.
- `VK_EXT_astc_decode_mode` / ASTC HDR.
- `minImageCount = 4` en el swapchain. Pedir 2 lo sube a 4 en silencio; solo
  las imágenes 1 y 3 ciclan.
- `currentTransform = 0x2` (ROTATE_90). Por eso `preTransform` **debe** ser
  `IDENTITY`: el compositor ya rotaba una imagen que venía apaisada. **No
  tocar ese camino.**

---

## 3. Pipeline actual

```
shadow.vert/frag  ──►  atlas D32 2048×1024, 2 cascadas (0.5–450, 450–1050 m)
        │
        ▼
gbuffer.vert/frag ──►  5 RT + depth D32   (1067×480)
        │              RT0 R8G8B8A8_UNORM   albedo/AO
        │              RT1 A2B10G10R10       normal
        │              RT2 R8G8B8A8_UNORM    metallic, emissiveScale, specular
        │              RT3 R16G16_SFLOAT     velocity (NDC, sin jitter)
        │              RT4 B10G11R11_UFLOAT  emissive HDR (albedo × escala)
        ▼
lighting.comp     ──►  HDR R16G16B16A16_SFLOAT, 1 dir + 4–8 locales
        │              (compute, no subpass: compute no lee input attachments)
        ▼
taa.comp          ──►  resolved + history ping-pong, render res
        │              YCoCg clamp 3×3, rechazo por profundidad lineal
        ▼
blur.comp         ──►  motion blur 8 taps, render res (512k px, no 2.59M)
        ▼
upscale.comp      ──►  FSR 1 EASU (12 taps) 1067×480 → 2400×1080
        │              + ACES + sRGB, HDR lineal → display-referred
        ▼
present.frag      ──►  FSR 1 RCAS sobre valores de display → swapchain
```

Constantes clave:

- Render interno **1067×480**, salida **2400×1080**. 720p interno no es viable:
  con 14.66 GB/s el fill de 5 RT + depth no cabe. [MEDIDO + cálculo]
- `FrameUbo` 160 B, `LightUbo` 544 B.
- 1 frame in flight, FIFO, pacer manual de 33.33 ms.
- 294,912 triángulos (terreno 384×384, 148,225 vértices).
- Push constants: gbuffer 72 B, shadow 68 B, TAA 32 B, blur 16 B, upscale 32 B,
  present 16 B.

Contrato de canales del G-buffer (fijado por `tools/test_post.py`):

| RT | Contenido |
|---|---|
| RT0 | `albedo.rgb`, `AO` |
| RT1 | `octNormal.xy`, `roughness`, `matId/3` (2 bits) |
| RT2 | `metallic`, `emissiveScale`, `specular` |
| RT3 | `velocity` (NDC, sin jitter) |
| RT4 | `albedo * emissiveScale` (HDR) |

El atlas de sombras es **2048×1024** (dos tiles de 1024²). Un texel de tile es
`(0.5/2048, 1/1024)` en UV de atlas, y los taps del PCF se limitan al tile de su
cascada porque no hay borde.

---

## 4. Resultados medidos

### Aceptación Día 1–2 [MEDIDO]

| Métrica | Valor |
|---|---|
| frames | 660 |
| p50 wall | 33.34 ms |
| p99 wall | 33.38 ms |
| fps | 30.0 |
| GPU | 8.1–9.4 ms de 33.33 (build del Día 1–2; la cadena completa mide 22–25 ms, §5.17) |

GPU con margen de sobra **en ese build**. El frame pacing es correcto porque el
pacer espera a FIFO; el problema del juego real será la CPU, no esto. Con
TAA + blur + FSR + sombras el margen baja a ~8 ms (§5.17).

### Verificaciones visuales [MEDIDO]

- Rotación 90°: corregida con `preTransform = IDENTITY`, verificada con
  patrones de cuadrante y rampa.
- Terreno: horizonte en y=341 (31.6% desde arriba), nonblack 63.58%.
- `present.vert` con triángulo completo: nonblack 50.08% → 99.99%.

### Cascadas de sombra [MEDIDO por `tools/test_cascade.py`]

| Split | m/texel c0 | % del terreno visible |
|---|---|---|
| 150 m | 0.359 | 0% |
| 250 m | 0.598 | 4% |
| 350 m | 0.837 | 14% |
| **450 m** | **1.076** | **26%** |
| 550 m | 1.315 | 41% |
| 700 m | 1.674 | 68% |

Elegido 0.5 / 450 / 1050. El terreno empieza a 177 m del ojo: un split de 150 m
encuadra 183 m de aire.

---

## 5. Lo que cambió el 22 de noviembre (sin teléfono)

### 5.1 Bug encontrado: shader obsoleto en el APK

`gbuffer.vert` tenía fecha 13:33:39 y su `.spv` 13:31:48. `package.ps1` **no**
recompila shaders, así que el APK empaquetado llevaba un vertex shader anterior
al cambio del UBO. Nadie en el PC lo detectaba. Se reconstruyó todo y se creó
`tools/preflight.ps1` para que no vuelva a pasar.

### 5.2 Corrección de TAA: delta de jitter

El G-buffer se rasteriza con jitter sub-píxel `J_cur`, pero la velocidad se
calcula con posiciones **sin** jitter. El history se rasterizó con `J_prev`.
Por tanto el mismo punto del mundo no está en `uv - vel*0.5`, sino en:

```
uvPrev = uv - vel*0.5 + (J_prev - J_cur)
```

Sin el último término hay un error sistemático de hasta 1.89 px (RMS 0.488 px).
En cámara quieta es lo peor: la velocidad es 0, el history se lee del mismo
píxel mientras el contenido se desplaza con el jitter, y el acumulador
converge a una imagen borrosa en vez de a una supermuestreada nítida.

Medido en el test: un escalón pasa de 0.80 px de ancho a 1.59 px sin la
corrección. Con la corrección el lookup es exacto a 1e-13 px.

Implementación:
- `FrameUbo.pad[2]` → `prevJitter[2]` (mismo tamaño, 160 B).
- `taa.comp` push constant: `_pad` → `jitterDeltaPx`, aplicado como
  `+ pc.jitterDeltaPx * pc.texel`.
- `renderer.cpp` calcula `jitDelta = 0.5*(J_prev - J_cur)*res` en píxeles.
- Nuevo prop `debug.phase0.taa` (1 por defecto, 0 = comportamiento viejo) para
  poder medir la diferencia con dos capturas.
- Nuevo prop `debug.phase0.freeze` (1 = cámara parada) para que el A/B compare
  el mismo píxel exacto y no dos instantes de la órbita.

### 5.3 Motion blur: obturador

`bp.scale` estaba en 1.0 con taps simétricos, es decir un obturador de 720°:
la órbita de la cámara (3.5 px/frame) se convertía en una estela de 7 px
permanente. Bajado a **0.25** (180°, estándar de cine). Nuevo prop
`debug.phase0.blur` para ajustarlo en dispositivo.

### 5.4 Herramientas nuevas

- `tools/preflight.ps1` — gate sin dispositivo: sintaxis de todos los `.ps1`,
  `py_compile` de todos los `.py`, frescura glsl→spv→header→`.so`→APK, SHA del
  `.so` dentro del APK, firma, props presentes, y los cinco tests offline.
- `tools/test_taa.py` — 11 checks de la corrección de TAA contra la tabla Halton
  real leída de `renderer.cpp`.
- `tools/test_post.py` — 54 checks del post chain: pesos de Catmull-Rom,
  reproducción exacta de una rampa, fold bilineal, ACES, sRGB, RCAS, motion
  blur, **contrato de canales del G-buffer** y **PCF del atlas de sombras**.
- `tools/test_layout.py` — 39 checks de layout CPU/GPU: `FrameUbo`,
  `LightUbo`, `MaterialGpu`, todos los push constants y tamaños de descriptor.
- `tools/test_bindings.py` — **76 checks** del contrato que solo se rompe en el
  dispositivo: cada binding GLSL contra su `VkDescriptorSetLayoutBinding`,
  capacidad del pool, `maxSets`, orden de `layouts[]`, flags de uso de cada
  imagen (storage/sampled/attachment), `writeonly` en toda storage image,
  formato `rgba16f` contra el formato real de la vista, offsets y formatos de
  los atributos de vértice contra `struct Vertex`, y tamaño de cada rango de
  push constants contra el bloque del shader. Es la clase de fallo que en el PC
  no se ve porque el C++ nunca se ejecuta.
- `tools/shotdump.py` — ahora con `--json`, `--diff` y una métrica de nitidez
  (gradiente medio de luma), para probar el fix de TAA con números.

### 5.5 Bug de verificación encontrado

`tools/verify.ps1` buscaba la línea `switches: post=`, pero la app emite
`toggles: post=`. El gate informativo de props nunca habría coincidido. Corregido.

### 5.6 Bug encontrado: upscale Catmull-Rom asimétrico

`upscale.comp` tenía `tc3 = (i + 1.5) / texSize`. Los cuatro samples de
Catmull-Rom están en los texels `i-1, i, i+1, i+2`, y la UV normalizada del
texel `j` es `(j + 0.5) / N`; por tanto el tap exterior derecho es
`(i + 2.5) / N`, no `(i + 1.5) / N`.

Con el valor viejo el shader muestreaba **el texel `i+1` dos veces** y aplicaba
el lóbulo de ringing al vecino equivocado. El kernel quedaba asimétrico y
desplazaba el resultado hasta ~0.07 texel, además de perder el detalle que el
tap exterior debía recuperar.

Corregido a `(i + 2.5) / texSize`. `test_post.py` demuestra ahora que el fold
bilineal reproduce una rampa lineal exactamente (peor error 1.07e-14) y fija
explícitamente las posiciones `tc0 = (i-0.5)` y `tc3 = (i+2.5)`.

### 5.7 Bug encontrado: PCF anisotrópico y sangrado entre tiles

El atlas de sombras es **2048×1024**: dos tiles de 1024² uno al lado del otro.
El PCF usaba un escalar `t = 1/1024` para ambos ejes, que en el atlas son
**2 texels de tile en X y 1 en Y**. El kernel suavizaba el doble en horizontal.

Corregido con `vec2 st = vec2(t * 0.5, t)`.

El mismo bloque tenía un segundo defecto: los tiles no tienen borde, así que un
tap que cruza el límite lee la profundidad de la **otra** cascada. En el borde
derecho de la cascada 0 (`uv.x = 0.5`) el tap `+x` llegaba a `0.500488`, dentro
del tile de la cascada 1. Ahora cada tap se limita a `[lo, hi]` de su cascada,
y `test_post.py` modela tanto la fuga (para que el test no sea tautológico)
como el clamp.

### 5.8 Bug encontrado: especular anulado por canales transpuestos

`gbuffer.frag` escribe RT2 como `(metallic, emissiveScale, specular)`, que es
lo que documentan el comentario del formato y `MaterialGpu::params`. Pero
`lighting.comp` leía `.y` como especular y `.z` como emisivo.

Todos los materiales salen con `specular = 1.0` y `emissive = 0.0`, así que:

- `f0 = mix(vec3(0.04 * spec), albedo, metal)` con `spec = 0.0` daba `f0 = 0`
  en todos los dieléctricos → **la escena no tenía ningún especular**.
- El término emisivo quedaba bien por casualidad (`emis = 1.0`, pero
  `gEmissive = albedo * 0.0 = 0`).

Corregido: `float spec = m.z;` y `color += e;` (RT4 ya lleva
`albedo * emissiveScale`; volver a multiplicar por `.y` lo elevaría al
cuadrado). `test_post.py` fija ahora el contrato escritor↔lector de RT2 y RT1.

**Efecto esperado en pantalla:** aparecen reflejos especulares en el terreno.
El brillo medio sube. No es una regresión: es el término que faltaba.

### 5.9 Artefactos

| Artefacto | Valor |
|---|---|
| `dist/phase0.apk` | 32,313,854 B |
| `app/build/libphase0.so` | 4,600,416 B |
| `app/src/spirv_shaders.h` | 279,926 B |
| SHA-256 del `.so` (16 hex) | `99FC501F27C23F28` |
| SHA-256 del APK | `1F62E79A16B17B30…` |
| preflight | verde, 0 warnings (238 checks offline, 6 tests) |

### 5.10 Descriptor sets: uno muerto menos

El pool asignaba **10** sets y `layouts[]` listaba `shadowLayout` dos veces. El
segundo (`sets[8]`) no se escribía ni se enlazaba nunca: solo gastaba un UBO y un
sampler del pool. Reducido a **9** sets, `maxSets = 9`, `presentSetRaw = sets[8]`.

No cambia el comportamiento; cambia el margen. `test_bindings.py` fija ahora que
el número de sets asignados, el tamaño de `layouts[]`, `sets[]`,
`descriptorSetCount` y `maxSets` sean el mismo número, y que todo set asignado
llegue a un miembro.

### 5.11 Herramientas PE validadas contra binarios reales

`tools/pe_inspect.py` y `tools/rtti_scan.py` se probaron contra DLLs del sistema,
no solo contra fixtures:

| Binario | Resultado |
|---|---|
| `C:\Windows\System32\vulkan-1.dll` | exit 0, 0 warnings, 9 secciones |
| `C:\Windows\System32\d3d12.dll --rtti` | exit 0, 10 nombres RTTI, JSON 7,879 B |
| `d3d12.dll` con `rtti_scan.py` | exit 0, buckets `memory` / `other` |

Es la antesala de `game.exe`: el parser ya digiere un PE real de
Microsoft con RTTI, no solo el formato que nosotros imaginamos.

### 5.12 FSR 1, NEON y el pase a SPIR-V 1.1

Cuatro cambios de esta sesión, todos con test o con número medido.

**FSR 1 EASU en `upscale.comp`.** Port directo de `FsrEasuTapF` / `FsrEasuSetF` /
`FsrEasuF` de `third_party/fsr1/ffx_fsr1.h` (MIT). Usa `textureGather`, así que
son 12 taps de color en 4 gathers por canal, no 12 muestras sueltas. El kernel,
la normalización de `dir`, `len2`, `lob = 0.5 + (0.21 - 0.5)·len` y el deringing
con `min4`/`max4` están copiados literalmente de la referencia. El modo se elige
por `pc.mode.x`: 1 = EASU, 0 = Catmull-Rom, y el push creció de 16 a 32 B para
llevarlo.

**ACES + sRGB movidos a `upscale.comp`.** No es cosmético: FSR 1 RCAS tiene que
correr sobre valores display-referred. Si el tonemap se quedara en `present`,
RCAS necesitaría cinco tonemaps por píxel o sharpening sobre HDR lineal, que es
otra cosa. `present.frag` conserva el camino de tonemap para cuando
`debug.phase0.post=0` (ahí recibe HDR crudo).

**FSR 1 RCAS en `present.frag`.** Port de `FsrRcasF`: luma ×2, detección de
ruido `nz`, límite de lóbulo `0.1875`, `exp2(-sharpness)` y `FSR_RCAS_DENOISE`.
Medido con una rejilla exhaustiva de 115,856,201 vecindarios en [0,1]⁵: la
salida nunca sale de [0,1], es invariante a la permutación del anillo y a la
rotación de 180°, y empuja siempre en dirección contraria a la media del anillo.
Lo que **sí** hace y antes el test negaba: supera el mínimo/máximo local del
anillo. Eso es el deringing de FSR, no un bug; el test se corrigió, no el shader.

**Capa NEON.** `app/src/neon_math.h` con `mat4MulNeon` (4 columnas × 4 FMA con
`vfmaq_laneq_f32`), `transformVec4Neon` y `transformPoint3`. `renderer.cpp` ya
no hace multiplicaciones de matriz a mano: `mat4Mul`, la desproyección de las
esquinas de la cascada y el min/max en espacio de luz pasan por ahí. En
`Renderer::create()` corre un autotest contra la versión escalar con entradas
deterministas y escribe a logcat el error máximo y el tiempo de ambas:

```
phase0 : neon: selftest PASS maxErr=… mat4x4 x5000: scalar … ms, neon … ms (…x)
```

El número de speedup solo existe en el teléfono; en el PC no hay compilador C++
nativo, así que aquí solo se compila.

**Hint de 30 Hz.** En `APP_CMD_INIT_WINDOW`, `ANativeWindow_setFrameRate(30,
FIXED_SOURCE)`. El build apunta a API 29 y el símbolo es API 30, así que el
compilador lo marca `unavailable` aunque haya guard de runtime: se resuelve con
`dlsym(RTLD_DEFAULT, …)` y se llama solo si existe. Así no se sube el mínimo de
API y el día que el teléfono esté en 90 Hz SurfaceFlinger puede elegir 30 Hz en
vez de retener un frame.

**SPIR-V 1.5 → 1.1: dos diferencias, no una.** Ver §4b del `PORT_PLAN.md`.
El traductor emite 1.5 y el Adreno acepta 1.3. La primera diferencia es la
regla de `OpEntryPoint` de 1.4+: en 1.3 la lista de interfaz solo admite
`Input`/`Output`. La segunda apareció al medir: `OpSelect` con condición
escalar y resultado vectorial es legal en 1.4+ e ilegal en 1.3
(`Expected vector sizes of Result Type and the condition to be equal`). El
traductor la emite de forma natural. `tools/spirv_v11.py` arregla las dos:
poda la interfaz y difunde la condición escalar a `OpTypeVector %bool N` con
`OpCompositeConstruct`, que es exactamente la semántica de 1.4 expresada en
1.3. `tools/test_spirv_v11.py` lo fija con **22 checks**, incluido un fixture
ensamblado ya como 1.3 que falla por el `OpSelect` y no por la versión.

**Cobertura de shaders: primera medición real.** Arnés
`tools/shader_sample.py`, muestreo estratificado por **nombre único** (no por
contenedor), 20 por etapa (13 para `gs`, que es todo lo que hay):

| Etapa | n | FSSM | desensambla | traduce | vulkan1.2 | vulkan1.1 |
|---|---:|---:|---:|---:|---:|---:|
| vs | 20 | 20 | 20 | 20 | 20 | **20** |
| ps | 20 | 20 | 20 | 20 | 20 | **20** |
| cs | 20 | 20 | 20 | 20 | 20 | **20** |
| gs | 13 | 13 | 13 | 13 | 13 | **13** |
| ms | 20 | 20 | 20 | 20 | 20 | **0** |
| **total** | **93** | **93** | **93** | **93** | **93** | **73 (78.5%)** |

Fuera de `ms`: **73/73 = 100%**. Siete shaders tenían palabras inválidas en el
desensamblado (tablas de constantes embebidas) y aun así tradujeron y
validaron. La sonda previa de 10 dio 8/10, consistente.

Los 20 fallos son `ms`: `SPV_EXT_mesh_shader extension requires SPIR-V
version 1.4 or later`. No es un problema de versión que el pase pueda bajar:
la extensión exige 1.4 y el Adreno 642L no expone `VK_EXT_mesh_shader`. Pero
**no son meshlets arbitrarios**: de los 9,282 contenedores `ms` (35.0% del
corpus), **9,234 (99.5%) son vertex shaders disfrazados** (`MS_VS_*`,
`MSNC_VS_*`, `MSR_VS_*`). Los 19 mesh shaders de la muestra tienen todos el
mismo patrón: `LocalSize 128`, `OutputVertices 128`, `OutputPrimitivesEXT 128`,
`OutputTrianglesEXT`, un `OpSetMeshOutputsEXT`, cero `OpEmitMeshTasksEXT`, un
vértice y un triángulo por lane. Eso se baja a un compute que escribe un
vertex buffer + índices y un draw indirecto, que es la técnica estándar de
emulación de mesh shaders. Coste estimado: ~48 MB/frame a 1M vértices, ~10%
de los 14.66 GB/s medidos. Es trabajo mecánico, no un bloqueo estructural.

El corpus no son 26,503 shaders distintos: son **26,503 contenedores** con
**8,145 nombres únicos**. 1,377 nombres tienen más de un fichero (`~1`..`~260`,
máximo 261 variantes). Muestrear por nombre mide cobertura lógica; muestrear
por fichero mide cobertura ponderada por permutaciones. El arnés hace la
primera por defecto y la segunda con `--by-file`.

Estado de tests: **260 checks, 7 ficheros, 0 fallos**, y `preflight.ps1` los
corre todos con 0 warnings.

### 5.13 Ensamblador AArch64 en el camino caliente

El usuario pidió ensamblador ARM, no solo intrinsics. `app/src/neon_math_asm.S`
añade cinco rutinas A64 escritas a mano, sin frame, sin registros
callee-saved, solo `x0-x3` y `v0-v19`:

| Rutina | Qué hace | Por qué en asm |
|---|---|---|
| `phase0_mat4_mul_asm` | `out = a * b` 4×4 | secuencia fija y auditable |
| `phase0_transform_vec4_asm` | `out = m * p` | ídem, 4 escalares + 3 FMLA |
| `phase0_mat4_mul_palette_asm` | `out[i] = a * b[i]`, N | paleta de huesos: `a` fuera del bucle |
| `phase0_prefetch_asm` / `_l2_asm` | `PRFM PLDL1KEEP` / `PLDL2KEEP` | hugepages muerto; el prefetch es el reemplazo |
| `phase0_park_asm` | spin con `YIELD` acotado | el caso corto del parche de scheduler |

**Lo que esto NO es: una victoria de rendimiento prometida.** El compilador ya
genera esa misma secuencia desde los intrinsics. El valor real es que (a) fija
la numerica de las matrices de cámara y cascadas contra cambios de compilador,
(b) es el suelo contra el que se mide el intrínseco en el teléfono, y (c) deja
el sitio donde va la secuencia de spin/futex cuando aterrice el parche de
scheduler. Si la medición dice que los intrinsics empatan o ganan, ganan los
intrinsics: `gNeonUseAsm` se pone a `false` y el resto de la app sigue igual.

**Seguridad del cambio.** `runNeonSelfTest()` compara las tres rutas (escalar,
intrinsics, asm) contra la referencia escalar con los mismos inputs
deterministas, y también la paleta de 8. Si el asm no coincide (`asmErr >=
1e-5`), `gNeonUseAsm` queda en `false` **antes** de que nadie dibuje con esa
matriz, y el log lo dice. No hay ruta en la que una matriz mal calculada llegue
al frame.

**Verificado offline.** El `.S` ensambla con `clang --target=aarch64-linux-android21`
y el desensamblado del `.so` final contiene las secuencias esperadas; los seis
símbolos salen como `T` en `llvm-nm`. `tools/test_asm.py` lo fija con **13
checks** (ensambla, `.global`/`.type`/`.size` completos, el header declara
exactamente lo que el `.S` exporta, todos `T`, ninguna rutina toca la pila,
ningún registro callee-saved, todas acaban en `ret`). Ese test es el que cazó
los dos fallos de hoy: la rutina exportada con otro nombre y las tres rutinas
sin declarar. Tamaño del build del 22 nov (21:40): `libphase0.so` 4.610.864 B
(`B32167897D6E79CE…`), APK 32.330.238 B (`718CD93B89C53F8C…`); el autotest se
ejecutó en dispositivo y pasa (§5.17).

### 5.14 Texturas: extracción real, ASTC medido y presupuesto

**El lector `.ttpf` funciona sobre el paquete retail.** `tools/ttpf/` compila
`TtpfReader.cs` con .NET SDK 8.0.428 y añade un CLI (`list`, `stats`, `export`,
`exportall`, `budget`, `budgetall`). Sobre los **57/57** pools:

| Métrica | Valor |
|---|---:|
| Texturas declaradas | **357.115** |
| Exportables hoy | **308.900 (86.5%)** |
| DDS exportados | **118,22 GiB** |
| No exportables | **48.215** |

Los 48.215 se reparten así: **33.507** necesitan el decoder BCPack de Xbox,
**14.030** usan un perfil de mips compacto no validado, **678** son arrays o
volúmenes ETPF no validados. Los 308.900 coinciden con los 308.895 que
documenta Leonida dentro de 5 texturas (0,0016%). El export se validó con 192
DDS reales de `textures_loose.ttpf`: 12/12 decodifican con Pillow con
dimensiones correctas, y `build/ttpf-out/preview_a.png` es arte del juego, no
ruido. El formato `A8_UNORM` (DXGI 65) que el lector rechazaba ya está en la
tabla; recupera las 48 texturas A8 que no estaban empaquetadas con BCPack.

**ASTC medido, no modelado.** `astcenc` 5.7.1 (SHA-256 verificado) y
`tools/astc_probe.py` transcodifican 12 texturas reales (BC1/BC4/BC5/BC7/
BC7_sRGB, 256→2048 px) a 512 px, con `-thorough`:

| Bloque | PSNR mediana | PSNR mínimo | Bytes por 512² | vs 4×4 |
|---|---:|---:|---:|---:|
| 4×4 | 71,58 dB | 40,88 dB | 262.144 | 100% |
| **6×6** | **53,42 dB** | **33,28 dB** | **118.336** | **45,2%** |
| 8×8 | 49,20 dB | 28,84 dB | 65.536 | 25,0% |

El peor caso 6×6 es una BC7_sRGB de personaje con 33,28 dB; la comparación
visual a 512 px no muestra artefactos evidentes. Las normales BC5/BC4 aguantan
mejor (66–77 dB y 56–58 dB) y el plan las mantiene a 4×4. Tiempo medido en este
PC: **67,6 ms de mediana por textura 512²** con `-thorough` (12 hilos), **22,7
ms** con `-medium`; `-medium` baja ~2,4 dB de media y ~6 dB en BC5, así que no
se usa para normales. El set completo son ~6–8 h de transcodificación offline,
no coste de runtime.

**Presupuesto directo desde los descriptores exportables.** `ttpf budgetall`
suma los bytes ASTC exactos, sin pasar por el modelo:

| Plan | Medido exportable | Modelo 357.115 |
|---|---:|---:|
| ASTC 6×6, tope 512 | **29,78 GB (27,73 GiB)** | 35,73 GB |
| ASTC 8×8, tope 512 | 16,39 GB (15,27 GiB) | 19,67 GB |
| ASTC 6×6, tope 256 | 9,59 GB (8,94 GiB) | 11,31 GB |
| **6×6 + normales 4×4** | **31,43 GB (29,27 GiB)** | — |
| DDS exportables | 126,94 GB (118,22 GiB) | — |

No hay contradicción: el modelo cuenta las 357.115 y el tamaño del top mip
declarado; el budget cuenta las 308.900 exportables y usa `ExportWidth/Height`,
que en muchas texturas empieza en un mip inferior. Por eso terrain baja de
~1,03 a ~0,62 GiB por pool y UI de 0,746 a 0,289 GiB. El modelo sigue siendo el
techo conservador si BCPack se recupera; el budget es lo que se puede escribir
hoy.

Con el plan híbrido medido, el total baja de 177,9 a **~173,6 GB** y el margen
sube de ~14 a **~18,4 GB**. Si se recuperan las 48.215 restantes y se llega al
modelo, se vuelve a 177,9 GB, que sigue cabiendo en los 192 GB libres.

### 5.15 BCPack: 32.527 texturas recuperadas y verificadas

El lector `.ttpf` no puede exportar las texturas cuyo mip 0 vive en un chunk
BCPack de Xbox. `tools/bcpack-rs` (Rust, decodificador clean-room de BCPack)
cubre el codec BC1, que es el **97,2%** de esas texturas. Se compiló con Rust
1.100 y host `x86_64-pc-windows-gnu`; el linker necesitó un `libgcc_eh.a`
vacío como workaround y el binario final pesa **4.985.362 B**.

**Recuperación completa, medida:**

| Métrica | Valor |
|---|---:|
| BCPack declaradas | **33.507** |
| BC1/BC1_sRGB (candidatas) | **32.557** |
| Recuperadas | **32.527 (99,91%)** |
| Fallos | **30** |
| DDS escritos | **9.173.479.296 B (9,17 GB / 8,54 GiB)** |
| Tiempo | **444,8 s con 4 jobs (73,1 tex/s)** |

Los 30 fallos están todos en `data\ttdb\ui\ttdb_ui.ttpf` y devuelven
`codec 0x1c not supported`. El manifiesto las etiqueta BC1 por su DXGI format,
pero el chunk BCPack declara otro codec; `bcpack-rs` solo implementa BC1.
**Inferencia, no medida:** 0x1c corresponde a BC7, porque SixNG lista seis
codecs BCPack y estas 30 son las únicas que no son BC1. Hasta compilar SixNG o
encontrar otro decoder, quedan como no disponibles.

**Validación de contenido.** La textura 24 de `ttdb_interiors_0_3.ttpf`
(1024×1024) decodifica a un PNG con arte real de hormigón/granito, no ruido.
El pilot de 24 texturas de interiors y 24 de terrain dio 0 fallos. Al pasar una
BC1 recuperada por el lote ASTC (1024→512, 6×6 `-thorough`) el PSNR contra el
DDS BC1 reescalado es **34,24 dB**; es más bajo que la mediana de 53,42 dB del
probe porque aquí hay doble compresión (BC1→ASTC) y comparación contra el
decode BC1, no contra el original.

**Coste ASTC de lo recuperado** (tope 512, 6×6, color):

| Concepto | Bytes |
|---|---:|
| Solo top mip | **2,776 GB (2,58 GiB)** |
| Cadena completa de mips | **3,720 GB (3,46 GiB)** |

Con esto el corpus procesable sube a **341.427 texturas (95,61%)**:

| Estado | Texturas |
|---|---:|
| Exportables por `.ttpf` | 308.900 |
| Recuperadas por BCPack | 32.527 |
| **Total procesable** | **341.427** |
| Sin procesar | **15.688** |
| — BCPack no BC1 o fallidas | 980 |
| — perfil de mips compacto | 14.030 |
| — arrays/volúmenes ETPF | 678 |

El presupuesto híbrido completo pasa de 31,43 a **35,15 GB** (31,43 + 3,72), y
el total de **~177,3 GB** con **~14,7 GB** de margen. Eso coincide con el modelo
de 35,73 GB para las 357.115 dentro de 0,6 GB: la diferencia es que el modelo
usa las dimensiones declaradas y el budget las de exportación. Si el lote se
queda en top mip, el total es **~168,4 GB** y el margen **~23,6 GB**.

**Estado del lote ASTC.** `tools/astc_batch.py` acepta `--recovered` y
`--only-recovered`; el overlay añade las 32.527 al mismo pipeline `P0AS`. El
contenedor escribe ahora la **cadena completa de mips** por defecto: cada nivel
es un box 2×2 del anterior (el mismo promedio que un generador de mips de GPU)
y se codifica con el mismo bloque; `--no-mips` deja solo el top mip. Un pilot
de 190 texturas de `textures_loose` con `-thorough` y `--jobs 4` dio **34,2 s,
5,6 tex/s, 35,59 MB de ASTC** (26,63 MB de top mip, **1,336×**). A ese ritmo
las 341.427 tardarían ~17 h con thorough; el lote real usa `-medium` en color y
su ritmo se mide en el arranque. **No hay resultado final todavía**; el
`build/astc-out/batch-summary.json` que existía era del `--dry-run` (`ok=0`) y
no debe citarse como medición.

### 5.16 Perfil relajado, cobertura real y corrección de los 30 «BC7»

**Perfil compacto relajado.** `TTPF_RELAX_COMPACT=1` salta la lista blanca
exacta del perfil compacto pero conserva las comprobaciones estructurales. El
manifiesto pasa de 308.900 a **321.095 exportables (+12.195, 0 pérdidas)**.
Los formatos que se suman son, sobre todo, BC7 (8.432), BC7_sRGB (1.678),
BC1 (1.082), BC1_sRGB (354) y BC6H (132); los cinco suman 11.678 y el resto
(517) son otros formatos.

**Cobertura.** 321.095 + 32.527 BCPack BC1 = **353.622 (99,02%)**. Quedan
**3.493**: 2.665 BCPack no BC1 o fallidas, 678 ETPF array/volume y 150
compactos.

**Presupuesto medido relajado.** El híbrido 6×6 color + 4×4 normales, con
cadena completa de mips, cuesta **32,976 GB**; las 32.527 BCPack añaden
**3,720 GB**; total ASTC **36,70 GB**. El almacenamiento estimado sube a
**~178,9 GB** con **~13,1 GB** de margen. Solo top mip: **27,38 GB** de ASTC,
**~169,6 GB** total y **~22,4 GB** de margen.

**Corrección importante: los 30 fallos no son BC7.** Los 30 fallos de
`build/bcpack-out/recovered.csv` están todos en `ttdb_ui.ttpf`, son 512×256,
tile mode 1 y el descriptor declara 2 mips. El chunk de mip 0 es **0x04 (BC1)**,
no 0x1C, y mide 65.536 B. El descriptor `mips=2` hace que `bcpack-rs` pida
81.920 B y se coma el chunk siguiente, que sí es 0x1C; de ahí el error
`codec 0x1c not supported`. La inferencia anterior («0x1C = BC7 para estas
30») era falsa.

SixNG corrige el conteo con `fix_mip_counts`: el hueco hasta la textura
siguiente es 65.536 B, que solo encaja con 1 mip BC1. Los 30 chunks de mip 0
decodifican con `bcpack decode-bc1` a 8.192 bloques / 65.536 B: **30/30 OK**,
entre 1.452 y 14.450 colores únicos por textura, y la textura 289 es un piano
de cola en una playa (131.066 de 131.072 píxeles no negros). **Medido, no
inferido.**

**BC7 real, probado.** `ttdb_ui.ttpf` tiene **718 texturas** cuyo chunk de
`vstart` es 0x1C. El descriptor 15 (512×256, tile mode 0, chunk 19, 117.980 B
comprimidos) decodifica con `bc7pack` a 8.192 bloques con **0 unfitted, 0
invalid, 364 normalized**, y el DDS BC7 resultante es una imagen limpia de dos
personajes. Es una muestra, no las 1.132 BC7 del corpus, pero valida el camino
BC7 sobre datos retail.

**Cobertura corregida.** Con los 30 BC1 decodificados a mano y el segundo lote de
BC1, el total es **354.974 (99,40%)** y quedan **2.141**: **1.283 no BC1**,
**678** ETPF array/volume, **150** compactos y **30** BC1 con el recuento de mips
inflado (el bug conocido; SixNG los recupera, `bcpack-rs` no). Los 1.283 no BC1
se descomponen en BC7 878, BC7_sRGB 254, BC5 55, BC4 40, BC6H 38, BC3_sRGB 8,
BC6H_SF16 7 y BC3 3; son el objetivo de SixNG/OpenScarlett.

El segundo lote (`--manifest build/ttpf-manifest-relaxed-all.csv`) procesó
**1.352 BC1 en 216 s**, 70.870.016 B de DDS, 0 fallos nuevos: los 30 fallos son
los mismos de siempre. `recovered.csv` queda en **33.879 ok** y 9.265.130.368 B
de DDS.

### 5.17 Corrida en dispositivo del 22 nov

Teléfono `<SERIAL>` (`lisa`, Android 16/SDK 36), 1080×2400, panel con modos
**60 y 90 Hz solamente** (`supportedRefreshRates [60.000004, 90.0]`).

**Preflight.** 260 checks, 7 ficheros, 0 fallos, 0 warnings.

**Aceptación (`verify.ps1`).** 8 de 9 gates en verde: renderer 1067×480 /
294.912 tris, swapchain 2400×1080, 0 errores y 0 warnings de validación, sin
crash, p50 wall 33,34 ms (30,0 fps), p99 35,82 ms, `nonblack` 63,45%.
**El gate de GPU falla: p50 25,16 ms, p99 26,28 ms** (el umbral del script es
20 ms). Sin validation layer: 24,98 ms. No es overhead de la capa.

**Atribución del GPU [MEDIDO].** Barrido con props, app reiniciada en cada
punto; `debug.phase0.validation=0`:

| Config | GPU p50 |
|---|---:|
| Cadena completa, 294.912 tris | 24,70 ms |
| `post=0` | 19,03 ms |
| `shadow=0` | 22,42 ms |
| `post=0 shadow=0` | 14,95 ms |
| `grid=16` (512 tris), `post=0 shadow=0` | 11,38 ms |
| `grid=16`, cadena completa | 21,54 ms |
| `grid=1024` (2.097.152 tris), `post=0 shadow=0` | 25,64 ms |
| `grid=1024`, cadena completa | 31,56 ms (26,3 fps) |

Modelo consistente: **G-buffer + lighting ≈ 6 ms**, **present/RCAS a
2400×1080 ≈ 5,4 ms** (bajar la pantalla a 1200×540 quita 4,07 ms), **post
(TAA + blur + EASU) ≈ 5,7 ms**, **sombras ≈ 2,3 ms**, **294k tris ≈ 2 ms**.
La cifra de 8,1–9,4 ms de `STATUS.md` §4 es de la aceptación del Día 1–2,
antes de TAA/blur/FSR/sombras; no describe este build. El frame sigue
entrando en 33,33 ms, pero el margen es **~8 ms**, no ~24.

**Pendiente de geometría [MEDIDO].** 294.912 tris → 24,99 ms; 999.698 →
24,22 ms (plano, dentro del ruido); 2.097.152 → 31,56 ms. Tramo
1M→2,1M: **6,69 ms/Mtri**; pendiente global 3,65 ms/Mtri. Con 2,1M tris el
wall sube a 37,99 ms y cae a **26,3 fps**. La geometría no es gratis: el
presupuesto de 30 fps se rompe entre 1M y 2M tris con la cadena actual.

**Cadencia [MEDIDO, `latency.ps1`].** 252 frames, 248 intervalos, refresco
90,00 Hz. p50 33,33 ms, p90 **44,40 ms**, p99 44,47 ms. Reparto: **60,9%** de
frames a 3 refrescos, **39,1%** a 4. Veredicto: **CADENCE UNSTABLE**. El pacer
apunta a 33,33 ms, que es exactamente 3 × 11,11 ms; cualquier jitter lo pasa
del deadline. El panel no tiene modo de 30 Hz, así que el hint no puede
conmutarlo: la solución es alinear el pacer al vsync (3 refrescos con margen,
idealmente `AChoreographer`/`VK_GOOGLE_display_timing`), no bajar el target a
32 ms a ciegas.

**Dos bugs de código encontrados y corregidos.**

1. `transformVec4Neon` en `neon_math.h` omitía el término `p[3] * c3`; el
   autotest NEON daba `maxErr=8.65e-01` y **FAIL**. El asm sí era correcto.
   Corregido: ahora `neon: selftest PASS maxErr=2.98e-08` y
   `asm: selftest PASS maxErr=2.98e-08 paletteErr=1.19e-07`, `dispatch=asm`.
   El asm mide 0,68× el escalar en 5.000 iteraciones, pero es coste de llamada
   (~36 µs para 5.000 llamadas), no throughput; no sirve como benchmark.
2. El hint de 30 Hz resolvía `ANativeWindow_setFrameRate` con
   `dlsym(RTLD_DEFAULT, ...)`; la app no enlaza `libandroid.so`, así que
   devolvía `0x0`. Corregido con `dlopen("libandroid.so")`: ahora
   `frame-rate hint: 30 Hz FIXED_SOURCE rc=0`. Aun así SurfaceFlinger no puede
   elegir 30 Hz porque el panel solo ofrece 60/90.

**Bugs de los scripts de aceptación, corregidos.** `verify.ps1`,
`latency.ps1`, `slope.ps1` y `soak.ps1` compartían tres fallos:

- `param([string[]]$Args)`: `$Args` es la variable automática de PowerShell y
  el binder la dejaba vacía; `adb` recibía cero argumentos y escupía su ayuda.
- `Invoke-Adb @("a","b")` es una array-subexpression, no splatting: llegaba un
  array anidado. Ahora la función aplana `@($Rest)`.
- El serial se extraía con `($devices[0] -split ...)[0]`; con un solo
  dispositivo `$devices` era un `String` y `[0]` devolvía el carácter `'a'`.
  Ahora `@(...)` fuerza array y el filtro es `\sdevice\b`.

Además, `latency.ps1` no encontraba la capa en Android 16 (`--list` solo
expone `RequestedLayerState{...}`); ahora la saca del dump completo
(`Layer [<id>] <paquete>/<actividad>#<id>`) y tolera que el id cambie en cada
arranque. `slope.ps1` borraba el logcat tras el settle y perdía la línea
`renderer ready` con el número de tris; ahora la lee antes de limpiar.

**Artefactos:** `build/verify-run2.log`, `build/verify-run3.log`,
`build/slope-run2.log`, `build/latency-run2.log`, `build/soak-run1.log`.

---

## 6. Lo que **no** está verificado

Estado tras la corrida del 22 nov (§5.17):

- [x] La cadena TAA → blur → upscale no da pantalla negra: `nonblack` 63,45%
      con `post=1`, `renderer ready` y 30 fps.
- [ ] FSR 1 EASU: halos/ringing en el horizonte y RCAS sin quemar bordes.
      Falta el A/B visual con `tools/shotdump.py --diff`.
- [x] Autotest NEON: **PASS**, `maxErr=2.98e-08`. El speedup no es medible a
      5.000 iteraciones (0,68–1,01×, dominado por el coste de llamada).
- [x] Autotest **asm**: **PASS**, `asmErr=2.98e-08`, `paletteErr=1.19e-07`,
      `dispatch=asm`.
- [x] Hint de 30 Hz: **`rc=0`**. SurfaceFlinger no puede elegir 30 Hz porque
      el panel solo ofrece 60 y 90; la cadencia sigue siendo 3:1/4:1
      (60,9%/39,1%), inestable.
- [ ] Sombras (2 cascadas): que se vean y no haya costuras. Falta inspección
      visual.
- [ ] Corrección de TAA: A/B con `debug.phase0.taa`.
- [ ] Especular visible (fix de RT2): falta comparar el brillo medio.
- [ ] Upscale más nítido (fix de `tc3`): falta A/B contra el APK anterior.
- [ ] Borde derecho de la cascada 0 sin la línea de 1 texel: falta inspección.
- [x] p99 real con el tail de 150 frames: **35,82–36,10 ms**.
- [x] Coste de GPU con post + sombras: **22–25 ms**, no <20 ms. El umbral de
      20 ms de `verify.ps1` es anterior a la cadena completa.
- [ ] Cadencia real en SurfaceFlinger (`tools/latency.ps1`).
- [ ] Pendiente de geometría (`tools/slope.ps1`) — solo hay un punto.
- [ ] Soak térmico de 20 min (`tools/soak.ps1`).
- [ ] Cero errores de validación con las capas Khronos.

`tools/verify.ps1` cubre los seis primeros de una pasada.

### Caveat del gate de p99

La línea `window` calcula `p99` sobre 150 frames como `s[148]`, así que **un
único frame malo de 150 no mueve el p99**: aparece solo en `max`. Si el objetivo
es "sin tirones visibles", hay que mirar también `max`; un hitch de 100 ms cada
5 s pasaría el gate de p99 y se vería fatal. El gate actual es correcto para
"el 99% de los frames cumple", no para "ningún frame se sale".

### Suposición no comprobada: formato del swapchain

`createSwapchain()` prefiere `B8G8R8A8_UNORM` / `R8G8B8A8_UNORM` porque
`present.frag` hace la codificación sRGB a mano. Si el dispositivo solo
ofreciera un formato `_SRGB`, la imagen se codificaría **dos veces** (lavada).
En este teléfono el formato elegido es UNORM (la verificación visual del Día 1–2
salió con el contraste correcto), pero el código no lo verifica ni avisa.

---

## 7. Bloqueado / fuera de alcance hoy

| Cosa | Estado |
|---|---|
| `game.exe` | ausente; esperado 23 nov. x86-64, no ARM64 |
| RPF9 | TOC opaco y cifrado; payloads en bloques independientes de 64 KiB. Sin repacker, pero la reescritura in-place que preserva tamaño es la vía de parcheo. Carve: 97,5% navmesh, 92,6% BVH |
| RPF en el PC | **sí están**, de solo lectura en `<GTA6_PACKAGE>\` (223,88 GB, 108 ficheros). No se copian al workspace |
| BVH / NavMesh | esquema sin decodificar; mapeo celda→stream sin probar |
| ASTC | `astcenc` 5.7.1 instalado y medido en 12 texturas; **transcode completo de las 308.900 no iniciado**. Faltan BCPack, mip compacto y arrays ETPF (48.215) |
| Bink2 | sin decoder ARM64. El transcode host sí funciona con el `Bink2Scarlett.dll` shipped (bit-idéntico a 720p/1080p/4K) |
| Swappy | no está en NDK r28c; requiere AAR o `libswappy.so` prebuilt |
| Compilador C++ host | no hay `cl`/`g++`/`clang++` de host; NDK clang puede targetear host pero no se usa. .NET SDK 8.0.428 sí está instalado para `tools/ttpf` |

---

## 8. Escalera realista a 30 fps

El juego es x86-64 sin fuente. La CPU **no puede** ser nativa: o se traduce o se
reimplementa. La GPU ya es nativa (SPIR-V).

| Nivel | Qué se hace | fps | Plazo | Prob. |
|---|---|---|---|---|
| 0 | código exacto traducido | 14–18 | — | — |
| 1 | parches invisibles de ejecución (scheduler, locks, afinidad, thunks NEON) | 24–30 | 2–3 meses | alta |
| 2 | + población −20/30% o sim a 20 Hz | 30–38 | +1 mes | media |
| 3 | + top-200 funciones nativas | 32–40 | 6–12 meses | media-baja |
| 4 | reimplementación del 2–15% (capa de ejecución), **nunca** la lógica | 60+ | 2–4 años | baja |

Números de partida [MEDIDO + cálculo]:

- Simulación Series S ≈ 42 core-ms/frame.
- Factor por hilo en el teléfono ≈ 2.93× (1.70 hardware × 1.72 traducción,
  ×1.30 memoria, ×1.33 térmica).
- Main thread traducido: **52.7 ms** → 19 fps de base.
- Para p99 < 33.33 el **promedio** tiene que ser ~28 ms (1.88×).
- El set de parches da 1.60× → 32.9 ms. Falta cerrar con −15% población o
  simulación a 20 Hz.

Rutas:

| Ruta | Plazo | Éxito |
|---|---|---|
| Xbox → PC (sin traducir CPU) | 3–6 meses | 60–70% |
| Xbox → Android | 12–18 meses | 20–30% |
| 30 fps estables en el teléfono | — | 15–25% |

---

## 9. Decisiones bloqueadas (no re-litigar)

1. **BC no existe en el dispositivo.** ASTC obligatorio.
2. **5 attachments de G-buffer** confirmados (`maxColorAttachments = 8`).
3. **`preTransform = IDENTITY`.** Verificado. No tocar.
4. **1 frame in flight, FIFO.**
5. **Swapchain = 4 imágenes.** Pedir 2 no sirve.
6. **`lighting.comp` es compute**, no subpass 1.
7. **Texturas a 512 px máximo** a 480p: mapeo 1:1. ASTC a misma resolución
   (102,2 GB a 6x6) es peor que 512 px (29,78 GB medidos).
8. **Almacenamiento**: ASTC híbrido 6x6 + normales 4x4 (31,43 GB), audio→Opus
   y quitar Bink2 dejan **~173,6 GB**, con **~18,4 GB de margen** sobre 192 GB.
9. **FSR 3 frame generation descartado**: añade latencia y viola la prioridad
   nº1. FSR 2.2/3.1 upscaler sí es preferible a futuro.
10. **Hugepages muerto** en este kernel. W3–4 se sustituye por prefetch
    software + working set de streaming más pequeño.
11. **La lógica del juego no se reescribe.** Solo el 2–15% de capa de ejecución.
12. **RT2 = `(metallic, emissiveScale, specular)`**, y RT4 ya lleva
    `albedo * emissiveScale`. El emisivo se suma una sola vez. Fijado por
    `tools/test_post.py`; no reordenar sin actualizar el test.
13. **Atlas de sombras 2048×1024 = dos tiles de 1024².** El PCF usa
    `st = (0.5/2048, 1/1024)` y limita cada tap al tile de su cascada.
14. **`present.frag` codifica sRGB a mano** porque el swapchain se pide UNORM.
    Si algún día se elige un formato `_SRGB`, hay que quitar `toSRGB()` o se
    codifica dos veces.
12. **RT2 = (metallic, emissiveScale, specular)** y RT1 = `(oct.xy, roughness,
    matId/3)`. El contrato escritor↔lector está fijado por
    `tools/test_post.py`; cambiar el orden de un canal es un cambio de dos
    ficheros, no de uno.
13. **El atlas de sombras no tiene borde.** Todo tap del PCF se limita al tile de
    su cascada. Añadir un borde de 1 texel obligaría a recalcular las UV de
    muestreo; no se hace.
14. **`present.frag` codifica sRGB a mano** porque el swapchain es UNORM. Si se
    cambiara a un formato `_SRGB`, habría que quitar `toSRGB()`.

---

## 10. Orden de prioridad de calidad

1. **Latencia** (129 → 58 ms)
2. **Fluidez** (cadencia 3:1 + motion blur)
3. **fps** (scheduler + spinlocks)

Cualquier cambio que mejore fps a costa de latencia se rechaza.

---

## 11. Plan de 10 semanas (bloqueado)

| Semana | Trabajo | Estado |
|---|---|---|
| W1 | scheduler 8→4 hilos + afinidad | pendiente |
| W2–3 | spinlocks → futex | pendiente |
| W3–4 | hugepages **→ reemplazado** por prefetch + working set | pendiente |
| W3–4 | 1 frame in flight | **hecho** |
| W5 | input directo en render thread | pendiente |
| W6 | late-latch de cámara | pendiente |
| W6–7 | motion blur + TAA clamp | **hecho en Phase 0** |
| W7–8 | streaming async + precarga de PSO | pendiente |
| W9–10 | batching de submission D3D12 | pendiente |


---

## 12. Ejecutable Scarlett analizado (2026-11-23)

Analisis estatico, sin ejecucion. Informe completo en `docs/SCARLETT_EXE_ANALYSIS.md`.

- `game.exe`: 120.181.760 B, SHA-256 `E95020B2…D5A08993`, build 1.0.2.1, proyecto `americas`/`sub_story`, RSG-LLVM 0.0.55 (clang 19.1.7), LLD.
- 299.257 funciones (`.pdata`), 99.875.174 B de `.text` (95,25 MiB), 587 imports, 214.788 strings, 209 nombres RTTI (codigo de juego con `/GR-`).
- Sin anti-tamper ni empaquetado: el analisis estatico es viable sin desempaquetar.
- Concurrencia: 7.305 `lock cmpxchg`, 2.756 `pause`, 113 `lock xchg`, 181 `lock inc/dec`, 4 `lock bts`. Solo 2 sitios directos de `CreateThread` (wrappers en `0x1ad0fd0` y `0x55e8858`). Numero exacto de workers: no encontrado.
- Device D3D12 en un unico punto: `0x2478440` (`D3D12XboxCreateDevice`). Memoria virtual: `0x1e1cf60`. DirectStorage: `0x1d8e4d0`. FSR: `0x28ef1d0` / `0x28ef700`.
- FSR real: **4.1.1 INT8 para Scarlett** (strings `4.1.1`, `FSR4-i8`, `FFX_EFFECT_FSR4UPSCALER`, `FFX_FSR4_XBOX_ACO`). El `FileVersion 3.1.5.0` es la version del SDK FidelityFX, no del efecto.
- Paquete real medido en disco: 109 archivos, 224.001.114.630 B (208,62 GiB), **22 RPF**. Corrige el "~115 GB" anterior.
- `shaders.rpf` = 411.695.600 B, sin DXIL/DXBC en claro. Los DXIL embebidos en el `.exe` son fragmentos de pipeline cache (`9c_Wrapped`), no la biblioteca.
- Impacto: no hace el juego ejecutable en Android/PC; no desbloquea shaders; no cambia Phase 0. Para fases posteriores: FSR4 ML no es portable a Adreno 642L; 9.282 shaders usan mesh stage (no soportado en Vulkan 1.1 de Adreno 6xx); 224 GB es el presupuesto real de almacenamiento.
---

## 13. Ranking estatico de funciones calientes (2026-11-23)

Informe completo en `docs/HOT_FUNCTIONS.md`; datos en `build/recomp/top200.csv`.

- 299.257 funciones analizadas; ranking por instrucciones, trabajo en bucles, fan-in, atomicos y densidad vectorial.
- Top 20: 980.517 B / 207.103 insns; top 50: 1.628.513 B / 349.404 insns; top 200: 3.317.330 B / 708.437 insns (2,65% del total estatico).
- El mayor bloque del top es un parser de tuning de IA (`0x1ee5670`-`0x1f45850`, ~350 KB, strings "Flee Decisions Tuning", "Animals", "Behaviour Actions", "A.I."). Es load-time, no coste por frame.
- Candidatos reales a coste por frame: `0x04e40a00` (TLS + 144 atomicos, fan-in 1.807), `0x03873b60` (582 atomicos), y los kernels vectoriales `0x00096f50`, `0x01c58950`/`0x017cbb00`, `0x0096d100`, `0x04f048e0`.
- Ghidra 12.1.4 usado sin auto-analisis: 17/20 funciones top decompiladas; 3 timeouts (`0x01f128f0`, `0x01f45850`, `0x032f00f0`).
- Limitacion: no se puede medir consumo real sin ejecutar el `.exe`; el ranking es un proxy estatico, no un perfil.

---

## 14. Recompilador x86-64 -> C -> ARM64 (2026-11-23)

Informe completo en `docs/RECOMPILER.md`.

- Traductor `tools/recomp/recomp.py`: 206.612 funciones soportadas (69,04%), 23.330.159 B candidatos; descartes por ISA 33.063, TLS 11.357, tamano 32.103, lock 16.122.
- 50 funciones reales traducidas: 49 OK, 1 fallo (indirect jmp).
- Prueba semantica wasm32 + Node: **143/143 checks** (`selftest.c`). Cubre flags, shifts, SSE/AVX, FMA, memoria, traps y despacho indirecto.
- Bug real encontrado por la prueba: `xr_vpackssdw` empaquetaba entrelazado en vez de por lane de 128 bits. Corregido en `runtime.h`.
- Smoke test de las 49 funciones: `ran=49 faults=0 halts=13`. Los halts son `xr_missing` en tail calls indirectos, comportamiento disenado.
- Dos thunks verificados contra su desensamblado exacto (`add rsp,0x20; pop rbx; ret` y `mov rbp,[rsp+0x40]`).
- Compilacion ARM64 real: `build/recomp/recomp.o`, `elf64-littleaarch64`, 12.672 B, instrucciones AArch64 verificadas con `llvm-objdump`.
- Limitacion: no hay comparacion diferencial contra el `.exe` (prohibido ejecutarlo). La validacion es contra el desensamblado y vectores sinteticos.
- Call graph directo (`callgraph.py`): 622.013 aristas; desde el entry `0x56a1ec8` solo **117 funciones** alcanzables (24.656 B, 6.538 insns, profundidad 12, 0 ciclos). El grafo se corta en la IAT (`0x19b30` -> `call/jmp [rip+...]` a `0x1467934b8/0x1467934d8`).
- Direcciones tomadas (`addr_taken.py`): 15,49 MB de datos escaneados, 529.042 punteros a `.text`, 160.672 a inicio de funcion, **53.211 funciones** con direccion tomada. Las top-20 tienen 0 referencias (salvo `0x032f00f0` con 1): no son destinos de vtable.
- Llamadas indirectas: implementado despacho por tabla ordenada + busqueda binaria (`xr_indirect`) con normalizacion de direccion absoluta a RVA; pendiente de re-traducir y validar.

---

## 15. Pipeline de texturas a 512 px (2026-11-23)

Estado: **en ejecucion**, no terminado. Los numeros de abajo son medidos, no estimados.

- Fuente real: **57 `.ttpf`**, 62.217.061.888 B (57,95 GiB), no los RPF. El TOC de los RPF sigue opaco; los `.ttpf` se leen con el formato `RDS5`/`ETPF` y no necesitan el TOC.
- Descriptores: **357.115** texturas (CSV del audit). Formatos: BC1 174.659, BC1_sRGB 82.075 (**256.734 BC1, 71,9%**), BC7 52.248, BC7_sRGB 25.226, BC5 6.895, BC4 4.656, BC3/BC3_sRGB 6.925, RGBA8 1.767, BC6H 929, resto < 1.000.
- Extraibles directamente: **308.900** (`extractable=1`). Con limitacion: 48.215; de esos, **32.557 BC1 requieren BCPack**.
- Decodificador: `tools/bcpack-rs` (Rust, MIT/Apache) lee `RDS5`, detila Gfx10 y decodifica BCPack BC1. Medido: **33.879 BC1 exportadas OK**, 60 fallos (30 unicas, "no output").
- Encoder: `astcenc 5.7.1` AVX2. Politica: color 6x6, detalle (BC4/BC5/BC6H) 4x4, cadena completa de mips, contenedor `P0AS` (cabecera 32 B, datos a 256 B).
- Tope: `--cap 512` por defecto; la mip 0 se reescala con LANCZOS y la cadena se genera con filtro BOX.
- Ritmo medido del lote: **9,6-10,5 texturas/s** con `--jobs 8 --threads 1 --quality-color medium`. A ese ritmo, las ~342.000 restantes tardan ~9-10 h. Va en segundo plano.
- Salida medida al escribir esto: **11.260 ASTC, 1.337.679.664 B**; el lote sigue en `data/ttdb/interiors`.
- Verificacion visual: una textura 512x512 6x6 se decodifico con `astcenc -dl` a PNG y muestra contenido real (no basura).
- Presupuesto aritmetico del audit para 512: **4,94 GB** de mip 0 + **6,28 GB** de mips declaradas (BCn 2D, sin arrays/volumes ni dedupe). El total real dependera de cuantas texturas sean <= 512 y de los arrays.
- Limitaciones: BC6H HDR se omite por defecto (Pillow lo recorta a 8 bits); arrays/volumes no validados; 30 texturas BC1 corruptas; texturas dentro de RPF no incluidas.

## 16. Settings de Xbox Series S / Series X (2026-11-23)

Buscado en el paquete y en el `.exe`. Lo encontrado es poco y conviene no inflarlo.

- `microsoft_gameconfig.bin` (8.192 B) declara `TargetDeviceFamily = Scarlett`, `Version 1.0.2.1`, `StoreId 9NL3WWNZLZZN`, `Publisher = Rockstar Games Inc.`.
- Dentro de `VirtualMachine`: **`XboxAnacondaTitleMemory = Advanced`** y **`XboxLockhartTitleMemory = Advanced`**. Es el perfil de reserva de memoria, no una calidad grafica. `SMTEnabled` y `PersistentLocalStorage/SizeMB` estan presentes; su valor numerico no se decodifico.
- El `.exe` contiene los nombres de plataforma `XboxSeriesX` y `XboxSeriesS` en su tabla de strings, y `SeriesS` aparece una vez. Son enums de deteccion, no presets.
- La tabla de configuracion visual (`common.rpf`, texto recuperado `common.rpf__0x640000.txt`) dice literalmente: `# Platform tunnings: See platform specific file`. **Ese fichero por plataforma no se ha recuperado**: el TOC del RPF sigue opaco. Por tanto, **no encontrado**: no hay un preset de Series S con resolucion, sombras o densidad de NPCs en lo recuperado.
- No se afirma nada sobre 1440p/30 fps de Series S: no esta en el paquete. Cualquier cifra de ese tipo seria especulacion.

## 17. Runtime NEON para el codigo traducido (2026-11-23)

- `tools/recomp/runtime.h` tiene ahora caminos **AArch64 NEON** reales para: add/sub/mul/div/min/max ps, and/or/xor, FMA/FMS (ordenes 132/213/231), shufps, blendps, blendvps, cmpps (predicados 0-7), haddps, packssdw y broadcastss.
- Semantica x86 conservada: `minps/maxps` devuelven el segundo operando cuando la comparacion es falsa (NaN incluido); `cmpps` usa las mismas mascaras de 32 bits; `packssdw` satura por lane de 128 bits; `haddps` no cruza lanes.
- El camino escalar queda intacto para wasm32/host (`#if XR_HAVE_NEON`).
- Compilado con NDK r28c clang (`aarch64-linux-android21`): **exit 0**, `build/neon_test.o` 2.984 B. Cubre todas las funciones vectoriales.
- Pendiente: prueba diferencial en dispositivo (telefono desconectado) y recompilar el set de 2.000 funciones con el runtime NEON para comparar contra el set escalar.
