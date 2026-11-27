# PUESTA EN MARCHA — requisitos, tests y reproducción del halt

Documento trasladado desde el README de Phase 0 (antiguas secciones 8 y 9).
Conserva los requisitos, las variables de entorno, los comandos de build y la
reproducción del halt. El estado autoritativo sigue en `ESTADO.md`.

## 1. Requisitos

- Windows 10/11 con PowerShell 5.1 o superior.
- Python 3.10+ con `capstone` (`python -m pip install capstone`). `Pillow` y
  `numpy` solo hacen falta para las herramientas de texturas.
- CMake 3.22+ y Android NDK r28c para `app/` y `vkcap/` (variable
  `ANDROID_NDK`).
- `glslang` con soporte Vulkan 1.1 (variable `GLSLANG`, o en `PATH`).
- Node.js para los harnesses wasm.
- Para los tests de `tools/stubs_pack/`: `sh` POSIX, Python 3 y `gcc` o
  `clang`. En Windows se usó WSL (`bash`, gcc 15.2.0, Python 3.14.4); si no hay
  `sh`/`gcc`, los tests no se ejecutan.
- Opcional: `llvm-objdump` (`LLVM_OBJDUMP`), Ghidra para
  `tools/recomp/ghidra_scripts/DecompileTop.java`.
- Una copia legal del ejecutable del juego para usar el recompilador
  (variable `GTA6_GAME_EXE`). **No se incluye.**

## 2. Variables de entorno

```powershell
$env:GTA6_GAME_EXE = "C:\ruta\al\game.exe"
$env:GTA6_PACKAGE  = "C:\ruta\al\paquete"   # opcional, análisis de texturas
$env:ANDROID_NDK   = "C:\ruta\android-ndk-r28c"
$env:GLSLANG       = "C:\ruta\glslang.exe"
$env:ADB           = "C:\ruta\platform-tools\adb.exe"   # opcional
```

Ningún script contiene rutas personales: toman la raíz de `$PSScriptRoot` y el
ejecutable de `GTA6_GAME_EXE`.

## 3. Clonar y probar

```powershell
git clone <REPO_URL> gta6-phase0
cd gta6-phase0
python -m pip install capstone

# 1. Shaders -> SPIR-V -> app/src/spirv_shaders.h
powershell -ExecutionPolicy Bypass -File app\shaders\build_shaders.ps1

# 2. Tests offline del renderer (no necesitan teléfono)
python tools\analysis\test_cascade.py
python tools\analysis\test_taa.py
python tools\analysis\test_post.py
python tools\analysis\test_layout.py
python tools\analysis\test_bindings.py
python tools\analysis\test_spirv_v11.py   # requiere spirv-as/spirv-val
python tools\analysis\test_asm.py         # requiere ANDROID_NDK

# 3. Tests de stubs_pack (WSL/Git Bash; requiere sh, python3 y gcc)
wsl sh tools/stubs_pack/tests/run_tests.sh
```

Los dos últimos tests de la lista imprimen `SKIP` y terminan con código 0 si
faltan `spirv-as`/`spirv-val` o `ANDROID_NDK`; los cinco primeros no necesitan
teléfono ni GPU. `stubs_pack` no necesita teléfono ni GPU, pero sí un `sh`
POSIX, Python 3 y `gcc`; si faltan, sus tests no se ejecutan.

## 4. Construir la librería nativa

No genera APK:

```powershell
cmake -S app -B app\build `
  -DCMAKE_TOOLCHAIN_FILE="$env:ANDROID_NDK\build\cmake\android.toolchain.cmake" `
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-21
cmake --build app\build
```

## 5. Construir `vkcap`

Sonda Vulkan opcional:

```powershell
cmake -S vkcap -B vkcap\build `
  -DCMAKE_TOOLCHAIN_FILE="$env:ANDROID_NDK\build\cmake\android.toolchain.cmake" `
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-21
cmake --build vkcap\build
```

## 6. Resultados esperados de los tests

| Suite | Resultado |
|---|---|
| `test_cascade.py` | `ALL CHECKS PASSED` |
| `test_taa.py` | 11/11 |
| `test_post.py` | 63/63 |
| `test_layout.py` | 39/39 |
| `test_bindings.py` | 76/76 |
| `test_spirv_v11.py` | `SKIP` rc=0 si faltan `spirv-as`/`spirv-val` |
| `test_asm.py` | `SKIP` rc=0 si falta `ANDROID_NDK` |
| `compileall` | rc=0 |
| `stubs_pack` | 16 tests, 11 vectores, 0 fallos, rc=0 |

`stubs_pack` se prueba contra su mock (`tests/mock_runtime.h`). La integración
real con `runtime.h` requiere un adaptador para `xr_stub_trace` y
`XR_STUB_SETERR`; está [PENDIENTE] y no forma parte del preflight.

## 7. Reproducir el halt

El traductor necesita el cierre de funciones y la tabla de imports del
ejecutable. Desde la raíz del repositorio:

```powershell
New-Item -ItemType Directory -Force build\recomp, build\recomp2 | Out-Null

# Cierre estático desde la entrada 0x56a1ec8 (incluye tablas XI/XC)
python -X utf8 tools\recomp\closure.py $env:GTA6_GAME_EXE `
  --entry 56a1ec8 -o build\recomp\entry_rvas.json

# Censo de imports (587 slots IAT)
python -X utf8 tools\analysis\pe_imports.py $env:GTA6_GAME_EXE `
  -o build\recomp2\imports.json

# Traduce el cierre, construye el harness wasm y ejecuta la entrada
powershell -ExecutionPolicy Bypass -File tools\recomp\run_entry.ps1 -Entry 56a1ec8
```

`run_entry.ps1` genera `build\run\image.bin` con `pe_image.py` y compila el
harness con el clang del NDK. La salida debe reproducir `ops=398.596`,
`halt=1`, `fault=0`. A partir de ahí, el objetivo es el writer de `0xaad45e0`
descrito en `ESTADO.md`.

Para el bucle de cosecha (requiere `build\entry_test2\ok.json`,
`build\recomp\extra.json`, `build\recomp2\imports.json` y
`build\win\gamecore.exe`):

```powershell
powershell -ExecutionPolicy Bypass -File tools\recomp\grow_harvest.ps1 -MaxIters 6
```

`grow_harvest.ps1` ejecuta el invitado con `XR_HARVEST=1`, convierte el
`harvest.bin` en seeds y RVAs forzadas, retraduce y reconstruye. No contiene
rutas personales: toma la raíz de `$PSScriptRoot` y el ejecutable de
`GTA6_GAME_EXE`.
