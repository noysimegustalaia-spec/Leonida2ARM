# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Phase 0 contributors
#
# grow_harvest.ps1 - iterative harvest loop.
#
#   run the guest with XR_HARVEST=1 -> harvest_to_seeds.py -> merge seeds and
#   forced RVAs -> re-translate with recomp.py -> build_win.ps1 -> repeat.
#
# Prerequisites (see README section 8):
#   build\entry_test2\ok.json          baseline translation of the entry point
#   build\recomp\extra.json            seed list
#   build\recomp\harvest_force.txt     forced RVAs (may be empty)
#   build\recomp2\imports.json         import census
#   build\win\gamecore.exe             native harness build
#   GTA6_GAME_EXE                      path to your own copy of the game exe
#
# All paths are resolved relative to the repository root; no personal paths.

param([int]$MaxIters = 6, [int]$WatchdogSec = 90, [switch]$SkipRun)

$ErrorActionPreference = "Continue"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path

$exe = $env:GTA6_GAME_EXE
if ([string]::IsNullOrWhiteSpace($exe) -or -not (Test-Path -LiteralPath $exe)) {
    throw "GTA6_GAME_EXE no apunta a un ejecutable existente. Define la variable de entorno con una copia legal del juego."
}
$exe = (Resolve-Path -LiteralPath $exe).Path

$mainOk    = Join-Path $root "build\entry_test2\ok.json"
$seedFile  = Join-Path $root "build\recomp\extra.json"
$forceFile = Join-Path $root "build\recomp\harvest_force.txt"
$hbin      = Join-Path $root "build\tmp\harvest.bin"
$imports   = Join-Path $root "build\recomp2\imports.json"
$tmp       = Join-Path $root "build\tmp"

$required = @(
    $mainOk,
    $seedFile,
    $imports,
    (Join-Path $root "tools\recomp\recomp.py"),
    (Join-Path $root "tools\recomp\harvest_to_seeds.py"),
    (Join-Path $root "tools\recomp\build_win.ps1")
)
if (-not $SkipRun) {
    $required += (Join-Path $root "build\run\gamecore.exe")
    $required += (Join-Path $root "build\win\gamecore.exe")
}
foreach ($p in $required) {
    if (-not (Test-Path -LiteralPath $p)) {
        throw "Falta $p. Genera el cierre, el censo de imports y la traduccion base antes de crecer la cosecha (README, seccion 8)."
    }
}
New-Item -ItemType Directory -Force -Path $tmp | Out-Null

$env:RECOMP_ENGINE = "capstone"
$env:RECOMP_HAVE = $mainOk
Remove-Item Env:RECOMP_DISASM,Env:RECOMP_NO_DISPATCH -ErrorAction SilentlyContinue

function Get-Rvas([string]$path) {
    $out = New-Object 'System.Collections.Generic.List[UInt64]'
    foreach ($x in (Get-Content $path -Raw | ConvertFrom-Json)) {
        if ($x -is [string]) { $out.Add([Convert]::ToUInt64($x, 16)) }
        else { $out.Add([UInt64]$x) }
    }
    return ,$out
}

function Read-Force([string]$path) {
    $m = @{}
    if (Test-Path $path) {
        foreach ($line in Get-Content $path) {
            if ($line -match '^(0x[0-9a-fA-F]+):(0x[0-9a-fA-F]+)$') {
                $r = [Convert]::ToUInt64($matches[1], 16)
                $l = [Convert]::ToUInt64($matches[2], 16)
                if (-not $m.ContainsKey($r) -or $m[$r] -lt $l) { $m[$r] = $l }
            }
        }
    }
    return $m
}

$force = Read-Force $forceFile
"grow_harvest: seeds=$((Get-Rvas $seedFile).Count) forced=$($force.Count) skiprun=$SkipRun"

for ($it = 0; $it -lt $MaxIters; $it++) {
    if (-not $SkipRun) {
        Remove-Item $hbin -Force -ErrorAction SilentlyContinue
        $env:XR_HARVEST = "1"
        $env:XR_HARVEST_OUT = $hbin
        $env:XR_HARVEST_CONSEC = "64"
        $env:XR_HARVEST_TOTAL = "0"
        $env:XR_WATCHDOG_SEC = "$WatchdogSec"
        $sw = [Diagnostics.Stopwatch]::StartNew()
        Push-Location (Join-Path $root "build\run")
        & (Join-Path $root "build\win\gamecore.exe") *> (Join-Path $tmp "gh_run.log")
        $rc = $LASTEXITCODE
        Pop-Location
        $sw.Stop()
        $line = (Get-Content (Join-Path $tmp "gh_run.log") | Where-Object { $_ -match '^rc ' } | Select-Object -First 1)
        $hl = (Get-Content (Join-Path $tmp "gh_run.log") | Where-Object { $_ -match '^harvest:' } | Select-Object -First 1)
        "iter $it : exit=$rc {0:N1}s  $line" -f $sw.Elapsed.TotalSeconds
        "         $hl"
    } else {
        "iter $it : skiprun, bin=$hbin"
    }
    if (-not (Test-Path $hbin)) { "no harvest file"; break }

    python (Join-Path $root "tools\recomp\harvest_to_seeds.py") --bin $hbin `
        --out-seeds (Join-Path $tmp "gh_seeds.json") `
        --out-force (Join-Path $tmp "gh_force.txt") `
        --report (Join-Path $tmp "gh_report.json")
    if ($LASTEXITCODE -ne 0) { "convert failed"; break }

    $vals = Get-Rvas $seedFile
    $newSeeds = New-Object 'System.Collections.Generic.List[UInt64]'
    foreach ($x in (Get-Content (Join-Path $tmp "gh_seeds.json") -Raw | ConvertFrom-Json)) {
        $v = [Convert]::ToUInt64($x, 16)
        if (-not $vals.Contains($v)) { $vals.Add($v); $newSeeds.Add($v) }
    }
    $newForce = New-Object 'System.Collections.Generic.List[UInt64]'
    foreach ($line in (Get-Content (Join-Path $tmp "gh_force.txt") -ErrorAction SilentlyContinue)) {
        if ($line -match '^(0x[0-9a-fA-F]+):(0x[0-9a-fA-F]+)$') {
            $r = [Convert]::ToUInt64($matches[1], 16)
            $l = [Convert]::ToUInt64($matches[2], 16)
            if (-not $force.ContainsKey($r)) { $force[$r] = $l; $newForce.Add($r) }
            elseif ($force[$r] -lt $l) { $force[$r] = $l }
        }
    }
    if ($newSeeds.Count -eq 0 -and $newForce.Count -eq 0) {
        "no new seeds/forced; stop"
        break
    }
    "  new seeds=$($newSeeds.Count) forced=$($newForce.Count) (total seeds=$($vals.Count) forced=$($force.Count))"

    $vals | Sort-Object -Unique | ForEach-Object { "0x{0:x}" -f $_ } | ConvertTo-Json | Set-Content -Encoding ASCII $seedFile
    $force.GetEnumerator() | Sort-Object Key | ForEach-Object { "0x{0:x}:0x{1:x}" -f $_.Key, $_.Value } | Set-Content -Encoding ASCII $forceFile
    $known = New-Object 'System.Collections.Generic.List[UInt64]'
    foreach ($v in (Get-Rvas $mainOk)) { $known.Add($v) }
    foreach ($v in $vals) { $known.Add($v) }
    $known | Sort-Object -Unique | ConvertTo-Json -Compress | Set-Content -Encoding ASCII (Join-Path $root "build\recomp\known_union2.json")
    $env:RECOMP_KNOWN = Join-Path $root "build\recomp\known_union2.json"

    $forceArgs = @()
    foreach ($kv in ($force.GetEnumerator() | Sort-Object Key)) {
        $forceArgs += '--force-rva'
        $forceArgs += ("0x{0:x}:0x{1:x}" -f $kv.Key, $kv.Value)
    }
    $t0 = Get-Date
    python -u (Join-Path $root "tools\recomp\recomp.py") $exe (Join-Path $root "build\recomp\extra") `
        --rva-file $seedFile --imports $imports `
        --max-size 8192 --cache (Join-Path $root "build\recomp2\scan_cache_cap.json") @forceArgs *> (Join-Path $tmp "gh_regen.log")
    if ($LASTEXITCODE -ne 0) { "regen failed"; Get-Content (Join-Path $tmp "gh_regen.log") -Tail 15; break }
    Get-Content (Join-Path $tmp "gh_regen.log") -Tail 4 | ForEach-Object { "  $_" }

    $missing = @()
    $extraC = Join-Path $root "build\recomp\extra\recomp.c"
    foreach ($v in $newSeeds) {
        if (-not (Select-String -Path $extraC -Pattern ([regex]::Escape("void f_{0:x}(cpu_t" -f $v)) -Quiet)) { $missing += $v }
    }
    foreach ($v in $newForce) {
        if (-not (Select-String -Path $extraC -Pattern ([regex]::Escape("void f_{0:x}(cpu_t" -f $v)) -Quiet)) { $missing += $v }
    }
    if ($missing.Count) {
        "NOT TRANSLATED: " + (($missing | ForEach-Object { "0x{0:x}" -f $_ }) -join ' ')
        break
    }
    "  regen {0:N1}s" -f ((Get-Date) - $t0).TotalSeconds

    powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "tools\recomp\build_win.ps1") *> (Join-Path $tmp "gh_build.log")
    if ($LASTEXITCODE -ne 0) { "build failed"; Get-Content (Join-Path $tmp "gh_build.log") -Tail 20; break }
    "  build ok, total {0:N1}s" -f ((Get-Date) - $t0).TotalSeconds
    $SkipRun = $false
}
"grow_harvest: done"
