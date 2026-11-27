# build_o0.ps1 - same harness as run_entry.ps1 but -O0, for fast iteration on
# "does the guest reach main?" (the -O2 single-TU build takes >20 min of CPU).
param(
    [string]$Entry   = "56a1ec8",
    [string]$OutDir  = "build\entry_test",
    [string]$Opt     = "-O0",
    [string]$Out     = "build\run\harness_o0.wasm",
    [switch]$SkipRun
)
$ErrorActionPreference = "Continue"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$clang = if ($env:ANDROID_NDK) { Join-Path $env:ANDROID_NDK "toolchains\llvm\prebuilt\windows-x86_64\bin\clang.exe" } else { "clang" }

python -X utf8 "$root\tools\analysis\gen_imports.py" "$root\build\recomp2\imports.json" -o "$root\build\imports\imports"
if ($LASTEXITCODE -ne 0) { throw "gen_imports failed" }

$a = @("--target=wasm32", $Opt, "-nostdlib", "-ffunction-sections", "-fdata-sections",
       "-I", "$root\tools\recomp", "-I", "$root\build\imports",
       "-I", "$root\tools\recomp\wasm_include",
       "$root\tools\recomp\harness_wasm.c", "$root\$OutDir\recomp.c",
       "$root\build\imports\imports.c", "$root\tools\recomp\nolibc.c",
       "-Wl,--no-entry", "-Wl,--export-memory", "-Wl,--gc-sections",
       "-Wl,--initial-memory=251658240", "-Wl,--max-memory=536870912",
       "-o", "$root\$Out")
$sw = [Diagnostics.Stopwatch]::StartNew()
& $clang @a
$sw.Stop()
"clang $Opt finished in $([int]$sw.Elapsed.TotalSeconds) s, exit=$LASTEXITCODE"
if ($LASTEXITCODE -ne 0) { throw "wasm build failed" }
Get-Item "$root\$Out" | Select-Object Length, LastWriteTime | Format-List

if (-not $SkipRun) {
    node "$root\tools\recomp\run_harness.js" "$root\$Out" `
        "$root\build\run\image.bin" $Entry
}
