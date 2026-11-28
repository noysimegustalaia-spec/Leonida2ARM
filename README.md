<img width="740" height="320" alt="logo_d" src="https://github.com/user-attachments/assets/ed98b02d-6a29-47b7-916a-de35ad30ed38" /><div align="center">

# L2A · Leonida2ARM

### Recompilación estática x86-64 → C99 → ARM64

**Español** · [English](README.en.md)

![Licencia](https://img.shields.io/badge/licencia-GPL--3.0--or--later-blue)
![Estado](https://img.shields.io/badge/estado-pausado-orange)
![Target](https://img.shields.io/badge/target-aarch64--android21-informational)
![Contenido](https://img.shields.io/badge/c%C3%B3digo%20del%20juego-ninguno-success)

![Up<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 740 320" width="740" height="320">
<title>L2A</title>
<defs>
<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f19aa0"/><stop offset="0.55" stop-color="#fdb98a"/><stop offset="1" stop-color="#e9a6b8"/></linearGradient>
<linearGradient id="sea" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#a77fcf"/><stop offset="1" stop-color="#5f6db8"/></linearGradient>
<mask id="m" maskUnits="userSpaceOnUse" x="0" y="0" width="740" height="320">
<g fill="none" stroke="#fff" stroke-width="64" stroke-linejoin="miter">
<path d="M70 40 V250 H220"/>
<path d="M262 95 C262 40 400 40 400 108 C400 168 292 196 262 250 H420" stroke-linejoin="round"/>
<path d="M480 262 L565 100 L650 262"/>
<path d="M518 200 H612" stroke-width="44"/>
</g></mask>
</defs>
<g mask="url(#m)">
<rect width="740" height="320" fill="url(#sky)"/>
<circle cx="560" cy="150" r="70" fill="#ffd9a0" opacity="0.85"/>
<g opacity="0.95">
<rect x="40" y="110" width="46" height="150" fill="#c796c9"/><rect x="92" y="150" width="40" height="110" fill="#ffc9a0"/>
<rect x="138" y="80" width="44" height="180" fill="#d7a3c6"/><rect x="188" y="135" width="50" height="125" fill="#fdd1a5"/>
<rect x="244" y="100" width="36" height="160" fill="#b98ac9"/><rect x="286" y="150" width="48" height="110" fill="#f3b6b0"/>
<rect x="340" y="70" width="40" height="190" fill="#c796c9"/><rect x="386" y="125" width="52" height="135" fill="#ffc9a0"/>
<rect x="444" y="95" width="38" height="165" fill="#d7a3c6"/><rect x="488" y="140" width="46" height="120" fill="#fdd1a5"/>
<rect x="540" y="60" width="42" height="200" fill="#b98ac9"/><rect x="588" y="120" width="50" height="140" fill="#f3b6b0"/>
<rect x="644" y="90" width="40" height="170" fill="#c796c9"/>
</g>
<g stroke="#5f6db8" stroke-width="6" fill="none" stroke-linecap="round">
<path d="M230 260 C226 220 232 190 246 165"/><path d="M520 260 C524 225 518 195 504 170"/></g>
<g fill="#5f6db8"><ellipse cx="236" cy="160" rx="26" ry="7" transform="rotate(-25 236 160)"/><ellipse cx="256" cy="158" rx="26" ry="7" transform="rotate(25 256 158)"/><ellipse cx="246" cy="150" rx="24" ry="6"/>
<ellipse cx="496" cy="166" rx="26" ry="7" transform="rotate(-25 496 166)"/><ellipse cx="516" cy="164" rx="26" ry="7" transform="rotate(25 516 164)"/><ellipse cx="506" cy="156" rx="24" ry="6"/></g>
<path d="M0 262 C60 240 120 258 180 246 C250 232 320 262 400 248 C480 234 560 262 640 246 C690 238 720 250 740 252 V320 H0Z" fill="url(#sea)"/>
</g>
</svg>
loading logo_d.svg…]()


</div>

> [!IMPORTANT]
> **Este repositorio no contiene código, binarios ni datos del juego.** Solo incluye código propio, herramientas de análisis y documentación medida.

**L2A** es un experimento de recompilación estática: traduce un ejecutable PE x86-64 a C99, lo compila para ARM64/Android y lo ejecuta contra un runtime propio. El objetivo es **medir el coste y los límites de esa ruta**, no producir una versión jugable. Toda la documentación distingue lo medido de lo estimado y de lo pendiente.

## En 30 segundos

| | |
|---|---|
| **Qué hay** | Traductor x86-64 → C99, runtime de invitado, herramientas de análisis, backend Vulkan parcial y un generador de stubs |
| **Dónde se paró** | A las 398.596 operaciones, por una entrada nula en una tabla (`[0xaad45e0]`) |
| **Qué no hay** | Primer frame, draw calls, ejecución en un teléfono real |
| **Para quién** | Quien quiera estudiar el método, reutilizar piezas o retomar la investigación |
| **Primer paso para retomar** | Localizar quién escribe `[0xaad45e0]` (ver [Dónde se paró](#dónde-se-paró)) |

## Índice

[Cómo funciona](#cómo-funciona) · [Estado](#estado) · [Qué se puede y qué no](#qué-se-puede-y-qué-no) · [Prueba rápida](#prueba-rápida-sin-el-juego) · [Cómo llegar hasta donde llegamos](#cómo-llegar-hasta-donde-llegamos-necesitas-tu-propio-ejecutable) · [Dónde se paró](#dónde-se-paró) · [Siguientes pasos](#siguientes-pasos-propuestos) · [Carpetas](#carpetas) · [Lecciones](#lecciones) · [Documentación](#documentación) · [Licencia](#licencia) · [Aviso legal](#aviso-legal)

## Cómo funciona

<p align="center"><img src="docs/img/pipeline.svg" width="900" alt="Pipeline de recompilación estática: ejecutable PE, análisis, traducción, compilación con el NDK y libphase0.so"></p>

Un ejecutable PE x86-64 se analiza (imagen del invitado, imports, cierre de funciones), se traduce función a función a C99 y se compila con el NDK para `aarch64-linux-android21`. El resultado se enlaza con un runtime propio (`cpu_t`, memoria del invitado, HLE de imports, cosecha de destinos y watchdog). Las ejecuciones registran los destinos que faltan y los devuelven al traductor.

## Estado

<p align="center"><img src="docs/img/status.svg" width="900" alt="Estado del proyecto: ISA 99,99 %, imports 22,1 %, entradas .pdata 6,27 %"></p>

| Área | Resultado | Etiqueta |
|---|---|---|
| CPU | 28.341 funciones traducidas; 18.775 entradas `.pdata` = 6,27 % | [MEDIDO] |
| Imports | 130/587 resueltos (22,1 %); 457 haltean | [REPORTADO] |
| GPU | 0 draw calls; backend Vulkan inicializado, sin probar en dispositivo | [MEDIDO] |
| Invitado | `ops=398.596`, `halt=1`, `fault=0` | [MEDIDO] |
| Tests | 5 suites offline PASS; 2 SKIP rc=0; `stubs_pack` 16/16 | [MEDIDO] |

Etiquetas: **[MEDIDO]** observado en una ejecución · **[REPORTADO]** de un informe sin revalidar · **[ESTIMADO]** cálculo con supuestos · **[PENDIENTE]** sin cerrar. Las cifras canónicas y sus denominadores están en [`docs/ESTADO.md`](docs/ESTADO.md); si hay discrepancia, manda ese documento.

## Qué se puede y qué no

| ✅ Se puede | ❌ No se puede |
|---|---|
| Auditar el PE, extraer la imagen del invitado, los imports y el cierre de funciones | Jugar, ver un primer frame o enviar draw calls |
| Traducir x86-64 a C99 y compilar el runtime con el NDK | Usar el traductor con otros binarios: **no está probado** |
| Ejecutar el invitado hasta el halt y medir ops, memoria y fallos | Publicar el ejecutable, el paquete, assets, shaders DXBC o contenedores del juego |
| Compilar la demo ARM64/Vulkan (**no se ha probado en dispositivo**) | Reproducir el halt sin una copia legal del ejecutable |
| Ejecutar las suites offline y los tests de `stubs_pack` sin el juego | |

## Prueba rápida (sin el juego)

Tres comandos, desde la raíz del repositorio:

```powershell
python -m pip install capstone
python tools\analysis\test_cascade.py
python -m compileall -q tools app
```

Instalan Capstone (lo usan las herramientas de análisis), ejecutan las comprobaciones de cascada y compilan todo el Python. No necesitan teléfono, GPU ni el ejecutable.

## Cómo llegar hasta donde llegamos (necesitas tu propio ejecutable)

> [!WARNING]
> Esta receta **no se ha verificado de punta a punta desde un clon limpio**. Si un paso falla, abre un *issue* con la salida completa.

**Requisitos:** el ejecutable exacto del juego (120.181.760 B), Windows 10/11 con PowerShell, Python 3.10+, Node.js y el Android NDK r28c.

```powershell
$env:GTA6_GAME_EXE = "C:\ruta\al\game.exe"
$env:ANDROID_NDK   = "C:\ruta\android-ndk-r28c"
python -m pip install capstone
New-Item -ItemType Directory -Force build\recomp, build\recomp2 | Out-Null
```

| Paso | Comando | Qué genera |
|---|---|---|
| 1. Cierre de funciones | `python -X utf8 tools\recomp\closure.py $env:GTA6_GAME_EXE --entry 56a1ec8 -o build\recomp\entry_rvas.json` | `entry_rvas.json` |
| 2. Censo de imports | `python -X utf8 tools\analysis\pe_imports.py $env:GTA6_GAME_EXE -o build\recomp2\imports.json` | `imports.json` (587 slots) |
| 3. Traducir, compilar y ejecutar | `powershell -ExecutionPolicy Bypass -File tools\recomp\run_entry.ps1 -Entry 56a1ec8` | `build\run\image.bin` y el log |

**Resultado esperado:** `ops=398.596`, `halt=1`, `fault=0`. Si lo ves, has llegado al mismo punto. El siguiente paso es localizar quién escribe `[0xaad45e0]` (ver [`docs/ESTADO.md`](docs/ESTADO.md)).

**Opcional:** `tools\recomp\grow_harvest.ps1 -MaxIters 6` ejecuta el bucle de cosecha para crecer la cobertura. Más detalle en [`docs/PUESTA_EN_MARCHA.md`](docs/PUESTA_EN_MARCHA.md).

## Dónde se paró

<p align="center"><img src="docs/img/halt_chain.svg" width="900" alt="Cadena del bloqueo: 0x1e0a422 llama al getter 0x4fc99c0, que lee [0xaad45e0]=0 y provoca el halt"></p>

- El invitado termina en `ops=398.596`, `halt=1`, `fault=0`, en la entrada nula `[0xaad45e0]`.
- No hay primer frame y el backend Vulkan no recibe ningún draw call.
- 28.341 funciones traducidas; 18.775 entradas `.pdata` cubiertas = 6,27 %.
- 130/587 imports resueltos; 457 imports haltean.

El estado completo, la causa única y los siguientes pasos están en [`docs/ESTADO.md`](docs/ESTADO.md).

## Siguientes pasos (propuestos)

Todos son **[PROPUESTO]**: ninguno está implementado.

1. Poner una trampa de escritura sobre `[0xaad45e0]` en el harness, o instrumentar el halt para que registre el RVA.
2. Activar el modo descubrimiento de imports (fallo tipado, registro único) para listar de una vez lo que toca el arranque.
3. Integrar `stubs_pack` con `runtime.h` (falta el adaptador de `xr_stub_trace` y `XR_STUB_SETERR`).
4. Verificar la reserva dispersa de memoria (`bigmem.c`) y la traza de `VirtualAlloc`.
5. Construir la tabla de módulos para `GetModuleHandleW` / `GetProcAddress`.
6. Medir el build `-O1` troceado y el invitado a `-O1`.
7. Con un dispositivo: captura y reproducción de un frame ligero para medir el techo de GPU.

## Carpetas

| Ruta | Qué contiene |
|---|---|
| `app/` | demo ARM64/Vulkan, shaders y código nativo |
| `docs/` | estado, arquitectura, FAQ, glosario, handoff y revisión legal |
| `tools/analysis/` | análisis de PE, imports, RTTI, ISA, shaders y tests |
| `tools/recomp/` | traductor, runtime, harnesses y scripts de build |
| `tools/stubs_pack/` | generador declarativo de stubs y sus tests |
| `vendor/gpu/` | modelo de ley de GPU y su test |
| `vkcap/` | sonda y captura Vulkan |

La lista completa de ficheros y los criterios de release están en [`docs/VERIFICACION_RELEASE.md`](docs/VERIFICACION_RELEASE.md).

## Lecciones

- **IAT vs INT:** parchear la INT destruye la resolución de imports.
- **`VirtualAlloc` NULL:** una reserva grande debe modelarse o fallar; un `fault` silencioso no detiene al invitado.
- **`.pdata` incompleto:** hay funciones reales sin entrada; el inventario debe unir `.pdata`, `call rel32`, punteros a `.text` y tablas de salto.
- **Stubs que mienten:** un éxito falso traslada el fallo con estado corrupto.
- **Diagnóstico sin reiniciar:** hay que limpiar todo `cpu_t` antes de cada run.
- **Finales de línea:** `.gitattributes` debe fijar LF/CRLF; el árbol local no basta.
- **Cifras sin denominador:** no se mezclan ficheros, contenedores, nombres y programas.

## Documentación

| Documento | Contenido |
|---|---|
| [`docs/ESTADO.md`](docs/ESTADO.md) | Estado medido y causa del halt. **Empieza aquí.** |
| [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md) | Problema, pipeline y rendimiento |
| [`docs/PUESTA_EN_MARCHA.md`](docs/PUESTA_EN_MARCHA.md) | Requisitos, tests y reproducción |
| [`docs/RECOMPILER.md`](docs/RECOMPILER.md) | Diseño del traductor |
| [`docs/FAQ.md`](docs/FAQ.md) · [`docs/GLOSARIO.md`](docs/GLOSARIO.md) | Preguntas frecuentes y términos |
| [`docs/VERIFICACION_RELEASE.md`](docs/VERIFICACION_RELEASE.md) · [`docs/PUBLICACION.md`](docs/PUBLICACION.md) | Verificación y publicación |
| [`docs/REVISION_LEGAL.md`](docs/REVISION_LEGAL.md) | Checklist legal (no es un dictamen) |
| [`docs/handoff/README_FOR_MODEL.md`](docs/handoff/README_FOR_MODEL.md) | Traspaso a otra IA o persona |
| [`RELEASE_NOTES.md`](RELEASE_NOTES.md) | Notas de la release |

## Licencia

El código propio se distribuye bajo **GPL-3.0** (ver `LICENSE`); los ficheros con cabecera SPDX declaran `GPL-3.0-or-later`. El port de FSR 1 (EASU/RCAS) es **MIT** y las constantes de VIctory son **GPL-3.0**, según `NOTICE`.

> [!NOTE]
> **Pendiente de revisión:** unificar «GPL-3.0» y «or later»; no se ha verificado el `LICENSE` upstream de VIctory ni la cadena de titularidad.

## Aviso legal

**Este repositorio no contiene código, binarios ni datos del juego.** Los documentos conservan metadatos de investigación (RVA, nombres de módulos, secuencias cortas y fragmentos breves de pseudocódigo), no volcados del binario. No se ha obtenido un dictamen legal; la publicación de esos metadatos queda pendiente de revisión.

GTA y GTA VI son marcas de sus respectivos propietarios. Este proyecto no está afiliado, patrocinado ni respaldado por ellos ni por Arm Limited.

## Contribuir

El proyecto está pausado. Se aceptan contribuciones solo si son código propio, no incluyen datos del juego y respetan las etiquetas de evidencia ([MEDIDO], [ESTIMADO]…).
