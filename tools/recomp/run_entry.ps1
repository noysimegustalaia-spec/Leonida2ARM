# run_entry.ps1 - rebuild the wasm harness and execute the PE entry.
# One command per iteration of the startup shim.
param(
    [string]$Entry = "56a1ec8",
    [string]$RvaFile = "build\recomp\entry_rvas.json",
    [string]$OutDir = "build\entry_test"
)
$ErrorActionPreference = "Continue"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$clang = if ($env:ANDROID_NDK) { Join-Path $env:ANDROID_NDK "toolchains\llvm\prebuilt\windows-x86_64\bin\clang.exe" } else { "clang" }
$exe = if ($env:GTA6_GAME_EXE) { $env:GTA6_GAME_EXE } else { "game.exe" }

python -X utf8 "$root\tools\analysis\gen_imports.py" "$root\build\recomp2\imports.json" -o "$root\build\imports\imports"
if ($LASTEXITCODE -ne 0) { throw "gen_imports failed" }

# Re-translate the closure only when the file is missing (it is stable).
if (-not (Test-Path "$root\$OutDir\recomp.c")) {
    Remove-Item Env:RECOMP_KNOWN -ErrorAction SilentlyContinue
    Remove-Item Env:RECOMP_NO_DISPATCH -ErrorAction SilentlyContinue
    $env:RECOMP_ENGINE = "capstone"
    python -X utf8 "$root\tools\recomp\recomp.py" $exe "$root\$OutDir" `
        --rva-file "$root\$RvaFile" --imports "$root\build\recomp2\imports.json" `
        --max-size 8192 --cache "$root\build\recomp2\scan_cache_cap.json"
    if ($LASTEXITCODE -ne 0) { throw "translation failed" }
}

if (-not (Test-Path "$root\build\run\image.bin") -or -not (Test-Path "$root\build\run\tls.bin")) {
    python -X utf8 "$root\tools\analysis\pe_image.py" $exe -o "$root\build\run" --pad-mb 16
    if ($LASTEXITCODE -ne 0) { throw "pe_image failed" }
}

$a = @("--target=wasm32", "-O2", "-nostdlib", "-ffunction-sections", "-fdata-sections",
       "-I", "$root\tools\recomp", "-I", "$root\build\imports",
       "-I", "$root\tools\recomp\wasm_include",
       "$root\tools\recomp\harness_wasm.c", "$root\$OutDir\recomp.c",
       "$root\build\imports\imports.c", "$root\tools\recomp\nolibc.c",
       "-Wl,--no-entry", "-Wl,--export-memory", "-Wl,--gc-sections",
       "-Wl,--initial-memory=251658240", "-Wl,--max-memory=536870912",
       "-o", "$root\build\run\harness.wasm")
& $clang @a
if ($LASTEXITCODE -ne 0) { throw "wasm build failed" }

node "$root\tools\recomp\run_harness.js" "$root\build\run\harness.wasm" `
    "$root\build\run\image.bin" $Entry
