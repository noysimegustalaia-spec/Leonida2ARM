# L2A — recompilación estática x86-64 → ARM64

<img width="4332" height="1318" alt="Arm_logo_2025" src="https://github.com/user-attachments/assets/9b0ff335-840a-4bb5-9c15-af560f602748" />

LEONIDA2ARM es un experimento de recompilación estática: traduce un ejecutable PE
x86-64 a C99, lo compila para ARM64/Android y lo ejecuta contra un runtime
propio. El objetivo es medir el coste y los límites de esa ruta, no producir una
versión jugable. La documentación distingue lo medido de lo estimado y de lo
pendiente.

**Aviso:** Este repositorio no contiene código, binarios ni datos del juego.
Solo incluye código propio, herramientas de análisis y documentación medida.

<img width="960" height="330" alt="pipeline" src="https://github.com/user-attachments/assets/3df8bfd8-88f4-4659-81d2-4375b15c4dfb" />

## English summary

Phase 0 is a static-recompilation experiment: an x86-64 PE executable is translated to C99, built for ARM64/Android, and run against a small runtime.
This repository contains only original code, analysis tools and measured documentation; it includes no game code, binaries or data.
The guest currently stops after 398,596 operations at a null table entry, before any draw call.
The documents preserve the measurements and the exact point where the work stopped.

## Estado

<img width="960" height="300" alt="status" src="https://github.com/user-attachments/assets/e9a0bd9f-cc9d-4d30-a6e6-d1a9c3d40139" />

| Área | Resultado | Etiqueta |
|---|---|---|
| CPU | 28.341 funciones traducidas; 18.775 entradas `.pdata` = 6,27 % | [MEDIDO] |
| Imports | 130/587 resueltos (22,1 %); 457 haltean | [REPORTADO] |
| GPU | 0 draw calls; backend Vulkan inicializado | [MEDIDO] |
| Invitado | `ops=398.596`, `halt=1`, `fault=0` | [MEDIDO] |
| Tests | 5 suites offline PASS; 2 SKIP rc=0; `stubs_pack` 16/16 | [MEDIDO] |

Las cifras canónicas, sus denominadores y las etiquetas de evidencia están en
[`docs/ESTADO.md`](docs/ESTADO.md). Si hay discrepancia, manda ese documento.

## Qué se puede y qué no

**Se puede**

- Auditar el PE, extraer la imagen del invitado, los imports y el cierre de funciones.
- Traducir x86-64 a C99 y compilar el runtime con el NDK.
- Ejecutar el invitado hasta el halt y medir ops, memoria y fallos.
- Compilar la demo ARM64/Vulkan; **no se ha probado en dispositivo**.
- Ejecutar las suites offline y los tests de `stubs_pack` sin el juego.

**No se puede**

- Jugar, ver un primer frame o enviar draw calls.
- Usar el traductor con otros binarios: **no está probado**.
- Publicar el ejecutable, el paquete, assets, shaders DXBC o contenedores del juego.
- Reproducir el halt sin una copia legal del ejecutable y sus datos derivados.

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

La lista completa de ficheros y los criterios de release están en
[`docs/VERIFICACION_RELEASE.md`](docs/VERIFICACION_RELEASE.md).

## Prueba rápida sin el juego

Tres comandos, desde la raíz del repositorio:

```powershell
python -m pip install capstone
python tools\analysis\test_cascade.py
python -m compileall -q tools app
```

El primero instala Capstone, que usan las herramientas de análisis; el segundo
ejecuta las comprobaciones de cascada; el tercero compila todo el Python. No
necesitan teléfono, GPU ni el ejecutable.

## Dónde se paró
<img width="960" height="360" alt="halt_chain" src="https://github.com/user-attachments/assets/dccce65e-85c2-4103-a114-6b94b0128a5a" />

- El invitado termina en `ops=398.596`, `halt=1`, `fault=0`, en la entrada nula `[0xaad45e0]`.
- No hay primer frame y el backend Vulkan no recibe ningún draw call.
- 28.341 funciones traducidas; 18.775 entradas `.pdata` cubiertas = 6,27 %.
- 130/587 imports resueltos; 457 imports haltean.
- El siguiente paso es localizar el writer de `[0xaad45e0]` y volver a medir.

El estado completo, la causa única y los siguientes pasos están en
[`docs/ESTADO.md`](docs/ESTADO.md).

## Lecciones

- **IAT vs INT:** parchear la INT destruye la resolución de imports.
- **`VirtualAlloc` NULL:** una reserva grande debe modelarse o fallar; un `fault` silencioso no detiene al invitado.
- **`.pdata` incompleto:** hay funciones reales sin entrada; el inventario debe unir `.pdata`, `call rel32`, punteros a `.text` y tablas de salto.
- **Stubs que mienten:** un éxito falso traslada el fallo con estado corrupto.
- **Diagnóstico sin reiniciar:** hay que limpiar todo `cpu_t` antes de cada run.
- **Finales de línea:** `.gitattributes` debe fijar LF/CRLF; el árbol local no basta.
- **Cifras sin denominador:** no se mezclan ficheros, contenedores, nombres y programas.

## Licencia

El código propio se distribuye bajo **GPL-3.0**, según `NOTICE`; `LICENSE`
contiene el texto de GPLv3. Los ficheros con cabecera SPDX declaran
`GPL-3.0-or-later`. El port de FSR 1 (EASU/RCAS) es **MIT** y las constantes de
VIctory son **GPL-3.0**, según `NOTICE`. **REVISAR:** unificar «GPL-3.0» y
«or later»; no se ha verificado el `LICENSE` upstream de VIctory ni la cadena
de titularidad; queda para la revisión legal.

## Aviso legal

**Este repositorio no contiene código, binarios ni datos del juego.** Solo
incluye código propio, herramientas y documentación. Los documentos conservan
metadatos de investigación (RVA, nombres de módulos, secuencias cortas y
fragmentos breves de pseudocódigo), no volcados del binario. No se ha obtenido
un dictamen legal; la publicación de esos metadatos queda pendiente de revisión.

GTA y GTA VI son marcas de sus respectivos propietarios. Este proyecto no está
afiliado, patrocinado ni respaldado por ellos.

## Documentación

- [`docs/ESTADO.md`](docs/ESTADO.md) — estado medido y causa del halt.
- [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md) — problema, pipeline y rendimiento.
- [`docs/PUESTA_EN_MARCHA.md`](docs/PUESTA_EN_MARCHA.md) — requisitos, tests y reproducción.
- [`docs/VERIFICACION_RELEASE.md`](docs/VERIFICACION_RELEASE.md) — preflight y ficheros.
- [`docs/FAQ.md`](docs/FAQ.md) — preguntas frecuentes.
- [`docs/GLOSARIO.md`](docs/GLOSARIO.md) — términos.
- [`docs/PUBLICACION.md`](docs/PUBLICACION.md) — procedimiento de publicación.
- [`docs/REVISION_LEGAL.md`](docs/REVISION_LEGAL.md) — checklist legal.
- [`docs/RECOMPILER.md`](docs/RECOMPILER.md) — diseño del traductor.
- [`docs/handoff/README_FOR_MODEL.md`](docs/handoff/README_FOR_MODEL.md) — handoff.
- [`RELEASE_NOTES.md`](RELEASE_NOTES.md) — notas de la release.
