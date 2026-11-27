# Phase 0 — notas de release

**Versión:** `v0.1.0-phase0`
**Fecha:** 27 de noviembre de 2026
**Estado:** release local; publicación pendiente de la revisión legal
(`docs/REVISION_LEGAL.md`).

Este repositorio no contiene código, binarios ni datos del juego.

---

## Qué es esta release

Cierre documental y técnico de Phase 0: un experimento de recompilación
estática x86-64 → C99 → ARM64/Vulkan. La release recoge el traductor, el
runtime de invitado, la demo nativa, las herramientas de análisis, el paquete
de stubs y la documentación medida del estado final.

**No es una versión jugable.** No hay primer frame del juego, no hay draw calls
y el invitado se detiene a los 398.596 ops en una entrada nula de tabla
(`[0xaad45e0] = 0`).

## Contenido

| Área | Qué incluye |
|---|---|
| `tools/recomp/` | Traductor x86-64 → C99, runtime, harnesses, build y cosecha |
| `tools/analysis/` | PE, imports, RTTI, ISA, shaders, texturas y tests |
| `tools/stubs_pack/` | Generador declarativo de stubs con tests propios |
| `app/` | NativeActivity ARM64, backend Vulkan y cadena de post |
| `vkcap/` | Sonda/captura Vulkan |
| `vendor/gpu/` | Modelo de ley de GPU (constantes de VIctory, GPL-3.0) |
| `docs/` | Estado, diseño, handoff, notas históricas y revisión legal |

## Cifras de cierre

| Métrica | Valor |
|---|---|
| Funciones traducidas | 28.341 (26.504 cuerpos únicos) |
| Cobertura `.pdata` | 18.775 entradas (6,27 %) |
| Cobertura ISA | 280.557 / 280.575 (99,99 %) |
| Imports resueltos | 130 / 587 (22,1 %) |
| Draw calls | 0 |
| Shaders DXBC extraídos | 26.504 |
| Nombres únicos de shader | 8.145 |
| Convertidos a SPIR-V | 7.751 (95,2 %) |
| Contenedores mesh | 9.282 |
| Programas XCL | 24.064 (no comparable) |
| Último run | 398.596 ops, `halt=1`, `fault=0` |

La fuente autoritativa y la reconciliación de denominadores están en
`docs/ESTADO.md`.

## Verificación

| Suite | Resultado |
|---|---|
| `test_cascade.py` | ALL |
| `test_taa.py` | 11/11 |
| `test_post.py` | 63/63 |
| `test_layout.py` | 39/39 |
| `test_bindings.py` | 76/76 |
| `test_spirv_v11.py` | SKIP rc=0 |
| `test_asm.py` | SKIP rc=0 |
| `compileall` | rc=0 |
| `stubs_pack` | 16 tests, 11 vectores, 0 fallos |

El preflight completo y los criterios de aceptación están en
`docs/VERIFICACION_RELEASE.md`; el procedimiento operativo, en
`docs/PUBLICACION.md`.

## Artefactos

| Artefacto | Contenido |
|---|---|
| `gta6-phase0-public.bundle` | Historia completa del commit raíz |
| `gta6-phase0-public.zip` | Árbol de trabajo del commit, prefijo `gta6-phase0/` |
| `SHA256SUMS.txt` | SHA-256 del bundle y del ZIP |

Los artefactos se regeneran desde el commit etiquetado; sus hashes se publican
junto a la release y no se copian aquí para no quedar obsoletos.

## Limitaciones conocidas

- El invitado se detiene en `[0xaad45e0] = 0`; falta el writer de la entrada 0
  de la tabla. El primer paso es instrumentar el halt para registrar el RVA.
- 457 imports no resueltos; 120–150 en el camino de arranque según la
  hipótesis vigente.
- El backend Vulkan no recibe draws: 13 interfaces COM, 263 métodos y 526
  stubs `px_*` sin implementación real.
- No hay validación en hardware: el teléfono objetivo está desconectado y
  ninguna build ARM se ha ejecutado en un dispositivo.
- La integración de `stubs_pack` con `runtime.h` sigue pendiente; los tests
  actuales usan el mock.
- El inventario de funciones no está completo: `.pdata` no incluye todas las
  funciones reales.

## Licencia

Código propio bajo `GPL-3.0-or-later`. El port de FSR 1 conserva MIT y las
constantes de VIctory son GPL-3.0. Atribuciones completas en `NOTICE`.

## Aviso legal

No se ha obtenido un dictamen legal. La publicación de metadatos de
investigación se evalúa como riesgo bajo pero no nulo. Esta release no declara
el repositorio "público" ni "limpio" legalmente; el gate sigue `[PENDIENTE]`
hasta que un revisor complete y firme `docs/REVISION_LEGAL.md`.
