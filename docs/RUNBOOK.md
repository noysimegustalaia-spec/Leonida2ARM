# Runbook — primera sesión con el teléfono

> Todo lo de aquí está **sin verificar** salvo lo marcado como medido: el
> teléfono no estaba conectado cuando se escribió. Los comandos están sacados
> de `tools/verify.ps1`, que sí está probado contra fixtures de log.
>
> Dispositivo: Xiaomi Mi 11 Lite 5G NE, serial `<SERIAL>`, paquete
> `com.phase0.gta6`, actividad `com.phase0.gta6/android.app.NativeActivity`.

> **Nota de publicación:** este runbook es histórico y describe la sesión con
> el teléfono y el empaquetado del APK. No se publican los orquestadores
> `tools/preflight.ps1`, `tools/verify.ps1`, `tools/package.ps1`,
> `tools/slope.ps1`, `tools/latency.ps1` ni `tools/soak.ps1`, ni las
> herramientas `tools/ttpf`, `tools/astcenc` y `tools/bcpack-rs`, porque
> dependen de binarios o licencias de terceros no verificadas. Los comandos que
> las usan quedan como referencia. Las rutas de análisis se han reajustado a
> `tools/analysis/`.

---

## 0. Antes de conectar: gate sin dispositivo

`tools/preflight.ps1` no se publica (ver nota). Los siete tests offline sí
están en `tools/analysis/` y se ejecutan directamente desde la raíz:

```powershell
cd <REPO>
python tools\analysis\test_cascade.py
python tools\analysis\test_taa.py
python tools\analysis\test_post.py
python tools\analysis\test_layout.py
python tools\analysis\test_bindings.py
python tools\analysis\test_spirv_v11.py   # requiere spirv-as/spirv-val
python tools\analysis\test_asm.py         # requiere ANDROID_NDK
```

`test_bindings.py` es el que caza el fallo que solo aparecería en el teléfono:
un binding GLSL sin `VkDescriptorSetLayoutBinding`, una storage image sin
`VK_IMAGE_USAGE_STORAGE_BIT`, un offset de vértice que ya no coincide con
`struct Vertex`, o un push-constant range más corto que el bloque del shader.

Si falla por shader obsoleto, regenera el header y reconstruye:

```powershell
powershell -ExecutionPolicy Bypass -File app\shaders\build_shaders.ps1
```

`package.ps1` (empaquetado del APK) no se publica; el orden correcto es
shaders → header → `.so` → APK, y **nunca** empaquetar después de tocar un
`.glsl` sin regenerar el header antes.

### 0b. Mediciones offline reproducibles

Estas herramientas no necesitan teléfono y sostienen las cifras del
`PORT_PLAN.md`. Conviene reejecutarlas cuando cambie el corpus.

```powershell
# Cobertura de shaders: muestrea por nombre único y mide FSSM → asm → SPIR-V → val
python tools\analysis\shader_sample.py --per-stage 20 --out build\shader-sample-100
#   ~45 s. Deja report.json con una fila por shader y el recuento por etapa.
#   --by-file muestrea por contenedor (cobertura ponderada por variantes ~N).

# Presupuesto de texturas: precio exacto de cada plan ASTC sobre 357,115 descriptores
python tools\analysis\tex_size_plan.py
#   escribe build\tex-size.json; ~20 s.

# Lector .ttpf: NO INCLUIDO. `tools/ttpf` depende de `TtpfReader.cs`, cuya
# licencia no se ha verificado, así que no se publica ni el lector ni sus
# resultados. Los presupuestos de texturas de STATUS.md son históricos.

# Probe BC→ASTC: PSNR, tamaño y tiempo sobre 12 texturas reales
python tools\analysis\astc_probe.py --cap 512 --blocks 4x4,6x6,8x8 --quality thorough
#   deja build\astc-probe\probe-thorough.csv. ~15 min. Requiere astcenc 5.7.1
#   en PATH o en ASTCENC (no incluido).

# BCPack BC1: compila el decoder Rust y recupera las no exportables
# bcpack-rs no se incluye (decoder Rust sin licencia verificada). Si aportas
# tu propia copia, compílala y apunta BCPACK_DIR a ella.
python tools\analysis\bcpack_batch.py --jobs 4
#   escribe build\bcpack-out\recovered.csv y un DDS por textura. ~7,5 min
#   para 32.527. Si el linker GNU pide libgcc_eh, ver STATUS.md §5.15.

# ASTC: lote reanudable sobre exportables + BCPack recuperadas
python tools\analysis\astc_batch.py --quality-color medium --quality-detail thorough --jobs 4
#   escribe build\astc-out\<pool>\manifest.csv y batch-summary.json.
#   Cadena completa de mips por defecto; --no-mips deja solo mip 0.
#   --jobs N codifica N texturas en paralelo (astcenc pasa a -j 1).
#   --only-recovered procesa solo el overlay; --dry-run cuenta sin escribir.
#   --recovered <csv> cambia el CSV de BCPack; --no-recovered lo ignora.
```

Todas son de solo lectura sobre `<GTA6_WORK>\`; no tocan el paquete del
juego. `shader_sample.py` copia ficheros a `build\shader-sample-100\`, así que
se puede borrar esa carpeta sin perder nada.

Si `shader_sample.py` termina con `PermissionError: [Win32 32]` en
`carve\index.json`, es un escáner de Windows sujetando el fichero; el arnés
reintenta tres veces y el fallo ocurre después de escribir todos los `.spv`, así
que el `report.json` sigue siendo válido.

---

## 1. Preparar el teléfono

> `tools/verify.ps1`, `tools/slope.ps1`, `tools/latency.ps1` y
> `tools/soak.ps1` no se publican. Los comandos que los invocan se conservan
> como referencia de la secuencia manual.

```powershell
$adb = if ($env:ADB) { $env:ADB } else { "adb" }   # ADB=ruta a adb.exe
& $adb devices                     # debe listar <SERIAL>  device
& $adb shell input keyevent KEYCODE_WAKEUP
& $adb shell wm dismiss-keyguard
& $adb shell settings put system screen_off_timeout 1800000
```

Sin la pantalla encendida la app se queda bloqueada esperando el swapchain.
La resolución solo reporta `2400x1080` cuando la rotación ha asentado; capturar
antes da una imagen de 1080×2400 del launcher.

---

## 2. Aceptación completa (una orden)

```powershell
powershell -ExecutionPolicy Bypass -File tools\verify.ps1
```

Hace: instala, activa `VK_LAYER_KHRONOS_validation`, lanza, espera
`renderer ready`, muestrea 10 s, y comprueba

| Gate | Esperado |
|---|---|
| renderer created | línea `renderer ready: 1067x480, 294912 tris` |
| swapchain 2400x1080 | `swapchain: 2400x1080 ...` |
| render res 1067x480 | idem |
| zero validation errors | 0 `E vkval` |
| no crash | 0 `FATAL EXCEPTION` |
| 30 fps held | p50 wall 31.8–34.8 ms |
| p99 tail < 40 ms | usa la línea `window` de 150 frames si existe |
| GPU inside budget | p50 gpu < 20 ms |
| screenshot not black | `nonblack > 20%` |

El gate de GPU (<20 ms) es deliberadamente estricto: mide **margen**, no solo
si el frame entra. Con la cadena completa (TAA + blur + FSR + sombras) el build
del 22 nov mide **22–25 ms** y el gate sale rojo aunque los 30 fps se sostengan
(p50 33,34, p99 35,8). La atribución está en `STATUS.md` §5.17.

Salida esperada: `RESULT: PASS` y `verify-shot.png`.

### Si falla

| Síntoma | Causa probable | Acción |
|---|---|---|
| pantalla negra, sin errores | post chain | `verify.ps1 -Props @{ "debug.phase0.post" = "0" }` |
| negro también sin post | sombras | añade `"debug.phase0.shadow" = "0"` |
| negro con todo apagado | G-buffer/lighting | revisa `vkval`; no es post |
| `renderer never reported ready` | crash en `create()` | `adb logcat -d -s phase0:V AndroidRuntime:E` |
| validación: `VUID-...-pushConstant` | push constant size | compara `.spv` con el struct C++ |
| fps < 30 | GPU o pacer | mira `gpu=` en la línea `frame` |

Bisect completo, en este orden:

```powershell
# 1. solo G-buffer + lighting + present directo
powershell -File tools\verify.ps1 -Props @{ "debug.phase0.post" = "0"; "debug.phase0.shadow" = "0" }
# 2. añade sombras
powershell -File tools\verify.ps1 -Props @{ "debug.phase0.post" = "0" }
# 3. todo, con TAA viejo (para comparar nitidez)
powershell -File tools\verify.ps1 -Props @{ "debug.phase0.taa" = "0" }
# 4. todo, con TAA corregido (por defecto)
powershell -File tools\verify.ps1
```

---

## 2.5 Qué debe verse distinto respecto al APK anterior

Este APK lleva seis cambios que pueden alterar la imagen. Si el resultado no
coincide con lo esperado, es más probable que el APK viejo siga instalado que un
fallo nuevo:

| Cambio | Qué debe verse |
|---|---|
| FSR 1 EASU | El horizonte y las crestas del terreno quedan más definidos que con Catmull-Rom, sin halo blanco ni líneas oscuras paralelas al borde. |
| RCAS sobre display | Microcontraste algo mayor; no debe quemar los bordes ni sacar ruido en las zonas planas. |
| ACES movido al upscale | El contraste y el color deben ser **los mismos** que antes: el tonemap no cambió, solo de sitio. Si cambian, es un bug. |
| RT2 `spec`/`emis` transpuesto | **Aparecen reflejos especulares** en el terreno. El brillo medio sube. Antes no había ninguno. |
| PCF anisotrópico | Los bordes de sombra se ven igual de suaves en horizontal y en vertical. |
| PCF sin clamp de tile | Desaparece una línea vertical de 1 texel con sombra rara en el borde derecho de la cascada cercana. |
| Upscale `tc3` | El borde de la imagen es más nítido y sin ringing asimétrico. |

Comprobación rápida de que el APK es el nuevo:

```powershell
adb shell pm path com.phase0.gta6
adb shell dumpsys package com.phase0.gta6 | Select-String "lastUpdateTime"
```

El `lastUpdateTime` debe ser posterior a la instalación de este APK.

Para el upscale, el A/B honesto es contra el APK anterior: guarda una captura
con el APK viejo, instala el nuevo, captura con `debug.phase0.freeze 1` y
compara con `python tools\analysis\shotdump.py viejo.png --diff nuevo.png --json`. El
`sharpness` debe subir; el `psnr_db` no tiene por qué ser alto porque el
especular también cambia la imagen.

---

## 3. Probar la corrección de TAA con números

La corrección quita un error de reproyección de 0.49 px RMS. En cámara quieta
debe notarse como nitidez, no como un cambio de brillo. Para medirlo con el
mismo píxel exacto, congela la cámara (`debug.phase0.freeze 1`):

```powershell
# captura con el comportamiento viejo, cámara congelada
powershell -File tools\verify.ps1 -Props @{ "debug.phase0.taa" = "0"; "debug.phase0.freeze" = "1" }
Move-Item verify-shot.png shot-taa0.png -Force

# captura con la corrección, misma cámara
powershell -File tools\verify.ps1 -Props @{ "debug.phase0.taa" = "1"; "debug.phase0.freeze" = "1" }
Move-Item verify-shot.png shot-taa1.png -Force

python tools\analysis\shotdump.py shot-taa0.png --diff shot-taa1.png --json
```

Qué mirar:

- `sharpness` de `shot-taa1.png` debe ser **mayor** que el de `shot-taa0.png`:
  misma escena, misma exposición, solo cambia el lookup del history.
- `diff.psnr_db` debe ser alto (> 30 dB): el cambio es submilimétrico, no un
  cambio de imagen.
- `nonblack` no debe cambiar más de ~1 punto.

Con `freeze=1` y 10 s de settle, el TAA converge (blend 0.1, ~60 frames), así
que la comparación es estable. Si `sharpness` sale igual, sospecha que el prop
no llegó: la línea `toggles:` del log debe decir `taaFix=0` o `taaFix=1`.

---

## 3b. Los tres arreglos visuales de esta sesión

No hay A/B automático contra el APK anterior (se sobrescribió), así que se
comprueban a ojo más los números de `shotdump.py`:

| Fix | Qué debe verse |
|---|---|
| RT2 spec/emissive | El terreno mira al sol con un degradado especular. Antes era 100 % mate: `f0` era 0 en todos los dieléctricos. |
| PCF isotrópico | El borde de sombra se difumina igual en horizontal y en vertical. Antes el borde horizontal medía el doble. |
| Clamp de tiles | Ninguna línea vertical de 1 texel con sombra ajena en el borde derecho de la cascada 0 (a ~450 m del ojo). |
| upscale `tc3` | El horizonte (borde casi vertical) no debe tener ringing asimétrico ni desplazamiento. |

```powershell
python tools\analysis\shotdump.py verify-shot.png --json
```

Apunta `mean` y `sharpness`: son la línea base para el próximo A/B. Si `mean`
sale **más bajo** que antes del fix de RT2, algo se rompió: el especular solo
puede sumar.

---

## 3c. A/B de FSR 1 con la cámara congelada

EASU y Catmull-Rom dan imágenes distintas a propósito. El A/B limpio es la misma
cámara y el mismo frame; solo cambia el filtro:

```powershell
# 1. congelar y capturar con FSR 1 (defecto)
powershell -File tools\verify.ps1 -Props @{ "debug.phase0.freeze" = "1"; "debug.phase0.fsr" = "1" }
Copy-Item verify-shot.png fsr1.png -Force

# 2. mismo frame, Catmull-Rom
powershell -File tools\verify.ps1 -Props @{ "debug.phase0.freeze" = "1"; "debug.phase0.fsr" = "0" }
Copy-Item verify-shot.png cr.png -Force

python tools\analysis\shotdump.py fsr1.png --diff cr.png --json
```

Qué mirar:

- `sharpness` de EASU debe ser **mayor** que la de Catmull-Rom en el horizonte.
- `psnr_db` bajo (< 30) es esperado: son filtros distintos, no una regresión.
- Si EASU saca halos blancos de 1–2 px en las crestas contra el cielo, el
  problema no es el contraste del terreno: revisar que `pc.srcSize` sea el
  tamaño de render (1067×480) y no el de salida.

`debug.phase0.freeze=1` es obligatorio: con la cámara en movimiento el TAA
cambia el frame y el A/B deja de ser comparable.

---

## 4. Motion blur

```powershell
# 180 grados (por defecto)
powershell -File tools\verify.ps1
# sin blur
powershell -File tools\verify.ps1 -Props @{ "debug.phase0.blur" = "0" }
# 360 grados, para ver el exceso
powershell -File tools\verify.ps1 -Props @{ "debug.phase0.blur" = "0.5" }
```

El valor por defecto es 0.25. Si en dispositivo se ve demasiado sutil, subir a
0.35–0.5; si se ve como un sueño, bajar a 0.15.

---

## 4b. FSR: EASU contra Catmull-Rom

El upscaler tiene dos filtros en el mismo shader. El A/B solo cambia el filtro;
RCAS queda igual en los dos (0.2 stops), así que la diferencia que se ve es
del upscale, no del sharpening.

```powershell
# FSR 1 EASU (por defecto)
powershell -File tools\verify.ps1 -Props @{ "debug.phase0.freeze" = "1" }
# Catmull-Rom, misma cámara
powershell -File tools\verify.ps1 -Props @{ "debug.phase0.fsr" = "0"; "debug.phase0.freeze" = "1" }
```

Con la cámara congelada las dos capturas son comparables píxel a píxel:

```powershell
python tools\analysis\shotdump.py easu.png --diff catmull.png --json
```

Qué mirar, en orden:

1. **`sharpness`** debe subir con EASU. Si baja, el modo no se está aplicando
   (revisa `toggles: … fsr=1` en logcat).
2. **El horizonte** es la prueba dura: EASU reconstruye el borde sin escalera;
   Catmull-Rom lo suaviza. Si EASU muestra una línea oscura o un halo blanco
   pegado al horizonte, el problema es el deringing y hay que mirar `min4`/`max4`.
3. **Zonas planas**: no deben aparecer anillos. El término `nz` de RCAS y el
   clamp de EASU existen justo para eso.

Si EASU se ve mal, `debug.phase0.fsr=0` deja el APK en el camino viejo sin
recompilar: es un switch de runtime, no un build.

---

## 5. Pendiente de geometría

```powershell
powershell -ExecutionPolicy Bypass -File tools\slope.ps1
```

Prueba `debug.phase0.grid` en 384 / 707 / 1024 y reporta ms por millón de
triángulos. Solo hay un punto medido hoy (294,912 tris, 30 fps), así que la
pendiente es desconocida. Necesaria para saber cuánto margen queda antes de que
la geometría del juego real (millones de tris) rompa el presupuesto.

---

## 6. Cadencia real

```powershell
powershell -ExecutionPolicy Bypass -File tools\latency.ps1
```

Lee SurfaceFlinger y clasifica la cadencia. En 90 Hz, 30 fps debe dar
`CADENCE OK` (3:1). Si da `UNSTABLE`, el pacer no está entregando a tiempo y
ningún número de fps medio vale nada.

---

## 7. Soak térmico

```powershell
powershell -ExecutionPolicy Bypass -File tools\soak.ps1
```

20 minutos. Compara el primer tercio con el último: fps, temperatura de batería
y MHz de cpu7 cada 10 s. Es la única forma de saber si los 30 fps se sostienen
o solo duran dos minutos.

---

## 8. Referencia de props

| Prop | Valores | Efecto |
|---|---|---|
| `debug.phase0.post` | 0/1 | 0 = salta TAA + blur + upscale, present directo del HDR |
| `debug.phase0.shadow` | 0/1/2 | 0 = sin sombras, 1 = completo, 2 = solo pase de sombra sin PCF |
| `debug.phase0.grid` | 384/707/1024/0 | densidad del terreno; 0 vuelve a 384 |
| `debug.phase0.blur` | 0..1 | obturador; 0.25 = 180°, 0.5 = 360° |
| `debug.phase0.taa` | 0/1 | 0 = lookup viejo sin delta de jitter |
| `debug.phase0.freeze` | 0/1 | 1 = cámara parada, para A/B exacto |
| `debug.phase0.fsr` | 0/1 | 1 = FSR 1 EASU (defecto), 0 = Catmull-Rom |
| `debug.phase0.mode` | entero | sonda de orientación/rampa usada en el diagnóstico de rotación |
| `debug.phase0.validation` | 0/1 | 0 = no crea la instancia con `VK_LAYER_KHRONOS_validation` (la capa sigue empaquetada) |
| `debug.phase0.pacer` | 0/1 | 0 = pacer libre de 33,33 ms; por defecto se ancla al vsync con `VK_GOOGLE_display_timing` |

Se leen **una vez** en `Renderer::create()` (salvo `validation`, que se lee al
crear la instancia). Cambiar un prop requiere `am force-stop` y relanzar;
`verify.ps1 -Props` lo hace solo. `verify.ps1 -NoValidation` pone
`debug.phase0.validation=0` y limpia `debug.vulkan.layers`.

---

## 9. Logs útiles

```powershell
& $adb logcat -d -v threadtime -s phase0:V vkval:V AndroidRuntime:E > log.txt
```

Líneas que importan:

```
phase0 : toggles: post=1 shadow=1 blur=0.250 taaFix=1 freeze=0 fsr=1
phase0 : neon: selftest PASS maxErr=1.19e-07 mat4x4 x5000: scalar 3.412 ms, neon 1.207 ms (2.83x)
phase0 : asm : selftest PASS maxErr=1.19e-07 paletteErr=2.38e-07  mat4x4 x5000: asm 1.180 ms (2.89x vs scalar)
phase0 : asm : palette x8 x5000: scalar 4.902 ms, asm 1.436 ms (3.41x)  dispatch=asm
phase0 : frame-rate hint: 30 Hz FIXED_SOURCE rc=0
phase0 : renderer ready: 1067x480, 294912 tris
phase0 : swapchain: 2400x1080 fmt=... images=4 (caps min=4 max=...)
phase0 : surface: currentTransform=0x2 supportedTransforms=...
phase0 : validation layer: ENABLED
phase0 : frame 123 img=1 gpu=8.42 ms  wall=33.34 ms (30.0 fps)
phase0 : window 150 frames: avg 33.34 ms  p50 33.33  p90 33.36  p99 33.38  max 34.10
```

Si `neon: selftest FAIL` sale con un `maxErr` grande, el problema es de
compilación (FMA o `-ffast-math`), no del teléfono: la ruta escalar y la NEON
deben coincidir a pocos ULP. Si `frame-rate hint` sale `unavailable`, el
dispositivo está por debajo de API 30 o `dlsym` no encontró el símbolo; la app
funciona igual, solo no declara la cadencia.

El `window` es el único tail real: la línea `frame` es una media de 30 frames y
esconde los hitches.

Ojo con `p99`: se calcula como `s[148]` de 150 muestras, así que **un frame malo
aislado no lo mueve**. Para "sin tirones" hay que mirar `max` también. Un hitch
de 100 ms una vez cada 5 s pasaría `p99` y se vería fatal.

---

## 10. Qué hacer después (23 de noviembre)

El binario ya está analizado en estático. Para reproducir:

```powershell
python tools\analysis\pe_inspect.py <GTA6_GAME_EXE> --rtti --json build\pe.json
python tools\analysis\rtti_scan.py <GTA6_GAME_EXE> --all
python tools\recomp\hot_rank.py            # top 500 -> build\recomp\hot_rank.json
python tools\recomp\recomp.py <GTA6_GAME_EXE> build\recomp --limit 50 --max-size 512
```

Pruebas del traductor (wasm32 + Node, sin tocar el `.exe`):

```powershell
node tools\recomp\run_selftest.js build\recomp\selftest.wasm   # 143/143
node tools\recomp\run_smoke.js   build\recomp\smoke.wasm       # 49 ran, 0 faults
```

Pendiente, por orden:

1. **Call graph desde `0x56a1ec8`** y detección de ciclos: separar load-time de per-frame.
2. **Llamadas indirectas** en el traductor (único fallo de las 50).
3. **AVX2 completo** (`vpermps`, `vpgather*`, `vpsllvd`, `vpmaddwd`).
4. **`lock` → LSE** y **TLS → `__thread`**.
5. **Vertex fetch shader**: sigue bloqueando el 35,3 % de los VS.
6. **Dispositivo**: `atomics` en `/proc/cpuinfo`, `latency.ps1`, A/B `pacer=0`, soak 20 min.

El objetivo de la sesión con Ghidra ya no es “confirmar el reparto 8→4”: eso
necesita el teléfono. Es construir el call graph y atacar los tres timeouts de
decompilación (`0x01f128f0`, `0x01f45850`, `0x032f00f0`).
