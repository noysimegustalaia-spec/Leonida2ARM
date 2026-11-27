# translate_imports.ps1 - full re-translation with native import shims.
#
# Same chunking as translate_all.ps1, but passes --imports so every
# `call qword ptr [rip+IAT]` becomes a direct call to imp_<iat_rva>(c).
# Output goes to a new tree so the pre-shim build stays intact for diffing.
param(
    [string]$Out = "build\full-arm2",
    [string]$Imports = "build\recomp2\imports.json",
    [switch]$Force
)
$ErrorActionPreference = "Continue"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$exe = if ($env:GTA6_GAME_EXE) { $env:GTA6_GAME_EXE } else { "game.exe" }
$cache = "$root\build\recomp2\scan_cache_cap.json"
$out   = Join-Path $root $Out
$imp   = Join-Path $root $Imports
$known = "$root\build\full-arm\ok_rvas.json"
$chunk = 20000
$total = 247582
$n     = [math]::Ceiling($total / $chunk)

$env:RECOMP_ENGINE = "capstone"
$env:RECOMP_NO_DISPATCH = "1"
Remove-Item Env:RECOMP_DISASM -ErrorAction SilentlyContinue
if (Test-Path $known) { $env:RECOMP_KNOWN = $known }

New-Item -ItemType Directory -Force -Path $out | Out-Null
"start $(Get-Date -Format o) chunks=$n imports=$imp" |
    Tee-Object -Append "$out\progress.log"

for ($i = 0; $i -lt $n; $i++) {
    $d = Join-Path $out ("chunk_{0:d2}" -f $i)
    if ($Force) { Remove-Item -Recurse -Force $d -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path $d | Out-Null
    if (Test-Path (Join-Path $d "recomp.c")) {
        "chunk $i already done" | Tee-Object -Append "$out\progress.log"
        continue
    }
    $t0 = Get-Date
    "chunk $i start $(Get-Date -Format o)" | Tee-Object -Append "$out\progress.log"
    python -X utf8 "$root\tools\recomp\recomp.py" $exe $d --skip ($i * $chunk) --limit $chunk `
        --max-size 2048 --cache $cache --imports $imp 2>&1 |
        Tee-Object -Append "$out\progress.log"
    $dt = (Get-Date) - $t0
    "chunk $i done in $([int]$dt.TotalSeconds)s" | Tee-Object -Append "$out\progress.log"
}

"all done $(Get-Date -Format o)" | Tee-Object -Append "$out\progress.log"
