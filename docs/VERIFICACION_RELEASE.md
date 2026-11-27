# VERIFICACIÓN DE LA RELEASE — preflight, publicación y ficheros

Documento trasladado desde el README de Phase 0 (antiguas secciones 7, 10 y 14).
El procedimiento operativo resumido está en `PUBLICACION.md`; este documento
conserva la lista completa de ficheros y los criterios de verificación.

## 1. Verificación desde un clon limpio

Un clon limpio en Windows debe cumplir todo lo siguiente. Los comandos se
ejecutan desde la raíz del clon.

```powershell
# 1. Estado e historia
git status --short --ignored      # vacío
git log --oneline --all           # un solo commit
git remote -v                     # vacío en el repositorio fuente
git tag                           # v0.1.0-phase0 en la release

# 2. Finales de línea
git ls-files --eol | Select-String -Pattern '\.sh$|\.ps1$'
#   run_tests.sh  -> i/lf w/lf
#   los 11 .ps1   -> i/lf w/crlf

# 3. Tests
python tools\analysis\test_cascade.py
python tools\analysis\test_taa.py
python tools\analysis\test_post.py
python tools\analysis\test_layout.py
python tools\analysis\test_bindings.py
python tools\analysis\test_spirv_v11.py
python tools\analysis\test_asm.py
python -m compileall -q tools app
wsl sh tools/stubs_pack/tests/run_tests.sh

# 4. Integridad del bundle
git bundle verify <BUNDLE>

# 5. ZIP contra el árbol versionado
@'
import subprocess, zipfile
with zipfile.ZipFile(r"<ZIP>") as z:
    packed = {n[len("gta6-phase0/"):] for n in z.namelist() if not n.endswith("/")}
tracked = set(subprocess.check_output(["git", "ls-files"], text=True).splitlines())
print("missing", sorted(tracked - packed))
print("extra", sorted(packed - tracked))
'@ | python -
```

Las dos listas del último paso deben estar vacías. Los SHA-256 vigentes del
bundle y del ZIP se publican en la página de release y en `SHA256SUMS.txt`; no
se copian aquí para que el documento no quede obsoleto al regenerar artefactos.

### 1.1 Criterios de aceptación

| # | Comprobación | Criterio |
|---|---|---|
| 1 | Árbol limpio | `git status --short --ignored` vacío |
| 2 | Un solo commit | `git log --all` muestra solo el commit final |
| 3 | Sin remoto | `git remote -v` vacío antes de publicar |
| 4 | Tag de release | `git tag` muestra solo `v0.1.0-phase0` |
| 5 | Sin binarios ni datos del juego | 0 extensiones o nombres prohibidos |
| 6 | Sin secretos | 0 coincidencias de claves o tokens |
| 7 | Sin rutas personales | 0 coincidencias |
| 8 | Sin ficheros > 1 MB | máximo por debajo del límite |
| 9 | Finales de línea | `.sh` en LF; `.ps1` en CRLF |
| 10 | Tests offline | 5 suites PASS; 2 SKIP con rc=0 |
| 11 | `stubs_pack` | `sh tests/run_tests.sh` → `EXIT_CODE=0` |
| 12 | `compileall` | rc=0 |
| 13 | Bundle | `git bundle verify` OK |
| 14 | ZIP | coincide con `git ls-files` |

## 2. Publicación

**Estado:** repositorio preparado, **no publicado**. Sin remoto y sin push; el
tag anotado `v0.1.0-phase0` existe solo en local hasta que se publique. La
publicación queda **condicionada** a la revisión legal.

### 2.1 Requisitos previos

| Requisito | Estado | Qué falta |
|---|---|---|
| Revisión legal formal | **[PENDIENTE]** | Un abogado o asesor que revise `REVISION_LEGAL.md` y firme el visto bueno. |
| Remoto y credenciales | **[PENDIENTE]** | Una URL de repositorio vacío y credenciales con permiso de push. |
| Publicación | **[BLOQUEADO]** | Depende de las dos anteriores. |

Ninguno de los tres puede resolverlo el repositorio por sí solo. El código, el
bundle y el ZIP están listos; los dos primeros son decisiones humanas.

### 2.2 Procedimiento

Solo después del gate legal:

1. Crear un repositorio vacío en el host elegido, sin README, licencia ni
   `.gitignore` iniciales.
2. `git remote add origin <REPO_URL>`.
3. `git push -u origin main`.
4. El tag anotado `v0.1.0-phase0` ya existe en local; súbelo con
   `git push origin v0.1.0-phase0`.
5. Adjuntar el bundle y el ZIP como artefactos de release, con su SHA-256.
6. Verificar desde otro equipo: clonar, repetir el preflight y comprobar que el
   commit y los hashes coinciden.

### 2.3 Rollback

- **Antes del push:** no hay nada publicado; corregir y regenerar el commit
  único.
- **Después del push:** un `git revert` no elimina los objetos ya publicados.
  Para retirar el contenido hay que cambiar el repositorio a privado o borrarlo,
  y asumir que pudo ser copiado.
- **Si falla el gate legal después de publicar:** retirar los metadatos de
  investigación (`ESTADO.md` §13.1), reescribir el commit y volver a publicar.

## 3. Estructura del repositorio

```text
gta6-phase0/
├── .gitattributes                 reglas LF/CRLF para clones portables
├── .gitignore                     binarios, datos del juego, logs y ZIPs
├── LICENSE                        GPL-3.0
├── NOTICE                         atribuciones (FSR 1 MIT, VIctory GPL-3.0)
├── README.md                      portada del repositorio
├── RELEASE_NOTES.md               notas de la release v0.1.0-phase0
├── app/                           demo nativa ARM64 + Vulkan (23)
│   ├── AndroidManifest.xml
│   ├── CMakeLists.txt
│   ├── shaders/                   10 GLSL + build_shaders.ps1 + emit_spirv_header.py
│   └── src/                       renderer, renderpass, frame, neon_math, main
├── docs/                          documentación (42)
│   ├── ESTADO.md                  fuente autoritativa del estado
│   ├── ARQUITECTURA.md            problema técnico, pipeline y rendimiento
│   ├── FAQ.md                     preguntas frecuentes
│   ├── GLOSARIO.md                glosario
│   ├── PUBLICACION.md             preflight, release y rollback
│   ├── PUESTA_EN_MARCHA.md        requisitos, tests y reproducción del halt
│   ├── REVISION_LEGAL.md          paquete de revisión legal
│   ├── VERIFICACION_RELEASE.md    este documento
│   ├── RECOMPILER.md              diseño del traductor
│   ├── SCARLETT_EXE_ANALYSIS.md   metadatos del ejecutable
│   ├── handoff/                   ABI, contratos y 16 tareas PASTE
│   └── …                          notas históricas y leyes del proyecto
├── tools/                         herramientas (92)
│   ├── analysis/                  PE, imports, RTTI, ISA, shaders, tests (38)
│   ├── recomp/                    traductor, runtime, harnesses, build (44)
│   └── stubs_pack/                generador declarativo de stubs (10)
├── vendor/gpu/                    modelo de ley de GPU (4)
└── vkcap/                         sonda/captura Vulkan (2)
```

### 3.1 Lista completa de ficheros versionados (169)

```text
.gitattributes
.gitignore
LICENSE
NOTICE
README.md
RELEASE_NOTES.md
app/AndroidManifest.xml
app/CMakeLists.txt
app/shaders/blur.comp
app/shaders/build_shaders.ps1
app/shaders/emit_spirv_header.py
app/shaders/gbuffer.frag
app/shaders/gbuffer.vert
app/shaders/lighting.comp
app/shaders/present.frag
app/shaders/present.vert
app/shaders/shadow.frag
app/shaders/shadow.vert
app/shaders/taa.comp
app/shaders/upscale.comp
app/src/frame.cpp
app/src/frame.h
app/src/main.cpp
app/src/neon_math.h
app/src/neon_math_asm.S
app/src/renderer.cpp
app/src/renderer.h
app/src/renderpass.cpp
app/src/renderpass.h
docs/ARQUITECTURA.md
docs/ESTADO.md
docs/FAQ.md
docs/GLOSARIO.md
docs/HOT_FUNCTIONS.md
docs/LEY_CORTA.md
docs/LEY_GPU_3_CAPAS.md
docs/LEY_MAESTRA_IA_RECOMPILACION_ESTATICA.md
docs/NOTES.md
docs/PORT_PLAN.md
docs/PUBLICACION.md
docs/PUESTA_EN_MARCHA.md
docs/RECOMPILER.md
docs/REVISION_LEGAL.md
docs/RUNBOOK.md
docs/SCARLETT_EXE_ANALYSIS.md
docs/STATUS.md
docs/VEREDICTO_ZIPS_MAC.md
docs/VERIFICACION_RELEASE.md
docs/handoff/ABI.md
docs/handoff/CONTRACTS.md
docs/handoff/PASTE-01.md
docs/handoff/PASTE-02.md
docs/handoff/PASTE-03.md
docs/handoff/PASTE-04.md
docs/handoff/PASTE-05.md
docs/handoff/PASTE-06.md
docs/handoff/PASTE-07_proxy.md
docs/handoff/PASTE-08_barriers.md
docs/handoff/PASTE-09_rootsig.md
docs/handoff/PASTE-10_cmdbuf.md
docs/handoff/PASTE-11_shims.md
docs/handoff/PASTE-12_harvest.md
docs/handoff/PASTE-13_parallel_emit.md
docs/handoff/PASTE-14_incremental_cache.md
docs/handoff/PASTE-15_vtable_scan.md
docs/handoff/PASTE-16_watchdog.md
docs/handoff/PIPELINE.md
docs/handoff/PROJECT_STATE.md
docs/handoff/README_FOR_MODEL.md
docs/handoff/RESPONSES.md
docs/handoff/ROADMAP.md
tools/analysis/_audit_set.py
tools/analysis/astc_batch.py
tools/analysis/astc_probe.py
tools/analysis/bcpack_batch.py
tools/analysis/cell_pack.py
tools/analysis/find_iids.py
tools/analysis/fn_summary.py
tools/analysis/gen_iat_table.py
tools/analysis/gen_imports.py
tools/analysis/gen_proxy.py
tools/analysis/gen_vtables.py
tools/analysis/iat_calls.py
tools/analysis/isa_census.py
tools/analysis/isa_top.py
tools/analysis/map_pack.py
tools/analysis/p0_probe.py
tools/analysis/pe_image.py
tools/analysis/pe_imports.py
tools/analysis/pe_inspect.py
tools/analysis/progress.py
tools/analysis/repack_demo.py
tools/analysis/rtti_scan.py
tools/analysis/scan_toggles.py
tools/analysis/scarlett_triage.py
tools/analysis/shader_sample.py
tools/analysis/shotdump.py
tools/analysis/spirv_v11.py
tools/analysis/split_tu.py
tools/analysis/test_asm.py
tools/analysis/test_bindings.py
tools/analysis/test_cascade.py
tools/analysis/test_layout.py
tools/analysis/test_post.py
tools/analysis/test_spirv_v11.py
tools/analysis/test_taa.py
tools/analysis/tex_size_plan.py
tools/analysis/vcall_census.py
tools/analysis/xr_vcall_census.py
tools/recomp/addr_taken.py
tools/recomp/annotate_hot.py
tools/recomp/annotate_hot2.py
tools/recomp/bridge_test.c
tools/recomp/build_android.ps1
tools/recomp/build_o0.ps1
tools/recomp/build_split.ps1
tools/recomp/build_win.ps1
tools/recomp/callgraph.py
tools/recomp/closure.py
tools/recomp/cluster.py
tools/recomp/cover_curve.py
tools/recomp/fingerprint.py
tools/recomp/gen_smoke.py
tools/recomp/ghidra_scripts/DecompileTop.java
tools/recomp/grow.ps1
tools/recomp/grow_harvest.ps1
tools/recomp/harness.c
tools/recomp/harness_android.c
tools/recomp/harness_wasm.c
tools/recomp/harvest.c
tools/recomp/harvest.h
tools/recomp/harvest_to_seeds.py
tools/recomp/hot_rank.py
tools/recomp/isa_audit.py
tools/recomp/isa_hist.py
tools/recomp/link_all.py
tools/recomp/name_hot.py
tools/recomp/name_hot2.py
tools/recomp/nolibc.c
tools/recomp/recomp.py
tools/recomp/run_entry.ps1
tools/recomp/run_harness.js
tools/recomp/run_selftest.js
tools/recomp/run_smoke.js
tools/recomp/runtime.h
tools/recomp/selftest.c
tools/recomp/translate_all.ps1
tools/recomp/translate_imports.ps1
tools/recomp/validate.ps1
tools/recomp/wasm_include/math.h
tools/recomp/wasm_include/stdlib.h
tools/recomp/watchdog.c
tools/recomp/watchdog.h
tools/stubs_pack/README.md
tools/stubs_pack/data/imports_sample.json
tools/stubs_pack/data/skip.txt
tools/stubs_pack/data/stubs.rules
tools/stubs_pack/gen_stubs.py
tools/stubs_pack/tests/mock_runtime.h
tools/stubs_pack/tests/run_tests.sh
tools/stubs_pack/tests/test_gen.py
tools/stubs_pack/tests/test_stubs.c
tools/stubs_pack/tests/vectors.txt
vendor/gpu/gpu_law.c
vendor/gpu/gpu_law.h
vendor/gpu/gpu_law.json
vendor/gpu/gpu_law_test.c
vkcap/CMakeLists.txt
vkcap/main.cpp
```

### 3.2 Mapa por directorio

| Ruta | Ficheros | Qué contiene |
|---|---:|---|
| raíz | 6 | `.gitattributes`, `.gitignore`, `LICENSE`, `NOTICE`, `README.md`, `RELEASE_NOTES.md` |
| `app/` | 23 | demo ARM64/Vulkan, shaders y código nativo |
| `docs/` | 42 | estado, arquitectura, FAQ, glosario, handoff, notas históricas y revisión legal |
| `tools/analysis/` | 38 | análisis de PE, imports, RTTI, ISA, shaders y tests |
| `tools/recomp/` | 44 | traductor, runtime, harnesses y scripts de build |
| `tools/stubs_pack/` | 10 | generador declarativo de stubs y tests |
| `vendor/gpu/` | 4 | modelo de ley de GPU y su test |
| `vkcap/` | 2 | sonda/captura Vulkan |

### 3.3 Ficheros generados o excluidos

No se versionan: `build/`, `*.o`, `*.exe`, `*.bin`, `*.rpf`, `*.ttpf`, `*.xvd`,
`*.spv`, `app/src/spirv_shaders.h`, `recomp*.c`, `imports.c`,
`state_tables.c`, `vtables.h`, logs y ZIPs. `.gitignore` contiene la lista
completa.
