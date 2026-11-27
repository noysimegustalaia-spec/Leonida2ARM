# validate.ps1 - end-to-end validation of the x86-64 -> C -> ARM64 translator.
#
#   1. translate N real functions
#   2. build + run the runtime semantic tests (wasm32 + Node)
#   3. build + run the smoke test over the translated functions
#   4. compile the generated C to a real aarch64 object
#
# The .exe is only read, never executed.
param(
    [int]$Limit = 50,
    [int]$MaxSize = 512,
    [string]$OutDir = "build\recomp"
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$clang = if ($env:ANDROID_NDK) { Join-Path $env:ANDROID_NDK "toolchains\llvm\prebuilt\windows-x86_64\bin\clang.exe" } else { "clang" }
$objdump = if ($env:LLVM_OBJDUMP) { $env:LLVM_OBJDUMP } else { "llvm-objdump" }
$exe = if ($env:GTA6_GAME_EXE) { $env:GTA6_GAME_EXE } else { "game.exe" }
$out   = Join-Path $root $OutDir
$inc   = "$root\tools\recomp"

Write-Host "== 1. translate ==" -ForegroundColor Cyan
python "$inc\recomp.py" $exe $out --limit $Limit --max-size $MaxSize
if ($LASTEXITCODE -ne 0) { throw "translation failed" }

Write-Host "== 2. runtime selftest (wasm32) ==" -ForegroundColor Cyan
& $clang --target=wasm32 -O2 -nostdlib '-Wl,--no-entry' '-Wl,--export-memory' `
    -I $inc "$inc\selftest.c" "$inc\nolibc.c" -o "$out\selftest.wasm"
if ($LASTEXITCODE -ne 0) { throw "selftest build failed" }
node "$inc\run_selftest.js" "$out\selftest.wasm"
if ($LASTEXITCODE -ne 0) { throw "selftest failed" }

Write-Host "== 3. smoke test (wasm32) ==" -ForegroundColor Cyan
python "$inc\gen_smoke.py" "$out\recomp.c" "$out\smoke.c"
if ($LASTEXITCODE -ne 0) { throw "smoke generation failed" }
& $clang --target=wasm32 -O2 -nostdlib '-Wl,--no-entry' '-Wl,--export-memory' `
    -I $inc "$out\smoke.c" "$out\recomp.c" "$inc\nolibc.c" -o "$out\smoke.wasm"
if ($LASTEXITCODE -ne 0) { throw "smoke build failed" }
node "$inc\run_smoke.js" "$out\smoke.wasm"
if ($LASTEXITCODE -ne 0) { throw "smoke failed" }

Write-Host "== 4. aarch64 object ==" -ForegroundColor Cyan
& $clang --target=aarch64-linux-android21 -O2 -I $inc -c "$out\recomp.c" -o "$out\recomp.o"
if ($LASTEXITCODE -ne 0) { throw "aarch64 build failed" }
& $objdump -f "$out\recomp.o" | Select-Object -First 4

Write-Host "OK: translate + selftest + smoke + aarch64" -ForegroundColor Green
