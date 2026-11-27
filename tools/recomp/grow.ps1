# grow.ps1 - automated "halt -> seed -> translate -> rebuild -> run" loop.
#
# The translated image stops the moment it indirect-calls (or jumps to) code
# that is not in the translated set. Each halt names that exact RVA, so the
# loop feeds it back as a new closure seed, retranslates only what is missing
# into the incremental translation unit (recomp_extra.o) and runs again.
#
# Everything is static translation; the game image is never executed natively.
param(
    [int]$MaxIters = 40,
    [int]$RunTimeoutSec = 120,
    [string]$Entry = "56a1ec8"
)
$ErrorActionPreference = "Continue"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$exe = if ($env:GTA6_GAME_EXE) { $env:GTA6_GAME_EXE } else { "game.exe" }
$seedFile = "$root\build\recomp\seeds.txt"
$logDir   = "$root\build\recomp\runs"
New-Item -ItemType Directory -Force $logDir | Out-Null

# ---- seed list (persisted) ------------------------------------------------
$seeds = @()
if (Test-Path $seedFile) {
    $seeds = @(Get-Content $seedFile | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' })
} else {
    $seeds = @('14713b0','2212f60','1f6e890','1f75bc0','256f760','28c8ea0','32583e0',
               '2063230','206b180','2098c30','20a1d20','20ac8a0','20cf840','20f38e0','169c630')
}

function Save-Seeds {
    $script:seeds | Set-Content -Encoding ASCII $seedFile
}

function Get-Rvas([string]$path) {
    $out = New-Object 'System.Collections.Generic.HashSet[UInt64]'
    if (-not (Test-Path $path)) { return $out }
    foreach ($x in (Get-Content $path -Raw | ConvertFrom-Json)) {
        if ($x -is [string]) { [void]$out.Add([Convert]::ToUInt64($x, 16)) }
        else { [void]$out.Add([UInt64]$x) }
    }
    return $out
}

$env:RECOMP_ENGINE = "capstone"
$env:RECOMP_HAVE = "$root\build\entry_test\ok.json"
Remove-Item Env:RECOMP_NO_DISPATCH -ErrorAction SilentlyContinue

$mainOk = Get-Rvas "$root\build\entry_test\ok.json"
Write-Output "main translation: $($mainOk.Count) functions, $($seeds.Count) seeds"

for ($it = 0; $it -lt $MaxIters; $it++) {
    # ---- closure over seeds ----------------------------------------------
    $a = @("$root\tools\recomp\closure.py", $exe, "--entry", $Entry,
           "-o", "$root\build\recomp\closure_full.json")
    foreach ($s in $seeds) { $a += "--seed"; $a += $s }
    python -X utf8 @a 2>&1 | Select-Object -Last 3 | ForEach-Object { Write-Output "  $_" }

    $closure = Get-Rvas "$root\build\recomp\closure_full.json"
    $extraOk = Get-Rvas "$root\build\recomp\extra\ok.json"
    $want = New-Object 'System.Collections.Generic.HashSet[UInt64]'
    foreach ($r in $closure) { if (-not $mainOk.Contains($r)) { [void]$want.Add($r) } }
    Write-Output "iter $it : closure $($closure.Count), already-extra $($extraOk.Count), want $($want.Count)"

    if ($want.Count -gt 0) {
        # everything that will exist after this translation
        $known = New-Object 'System.Collections.Generic.HashSet[UInt64]'
        foreach ($r in $mainOk) { [void]$known.Add($r) }
        foreach ($r in $want) { [void]$known.Add($r) }
        $knownArr = @($known) | Sort-Object
        $knownArr | ConvertTo-Json -Compress | Set-Content -Encoding ASCII "$root\build\recomp\known_union.json"
        @($want) | ForEach-Object { "0x{0:x}" -f $_ } | ConvertTo-Json | Set-Content -Encoding ASCII "$root\build\recomp\extra.json"

        $env:RECOMP_KNOWN = "$root\build\recomp\known_union.json"
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $t = python -X utf8 "$root\tools\recomp\recomp.py" $exe "$root\build\recomp\extra" `
            --rva-file "$root\build\recomp\extra.json" --imports "$root\build\recomp2\imports.json" `
            --max-size 8192 --cache "$root\build\recomp2\scan_cache_cap.json" 2>&1
        $sw.Stop()
        $t | Select-String -Pattern 'translated:|rva-file:|failures:' | ForEach-Object { Write-Output "  $_" }
        if ($LASTEXITCODE -ne 0) { Write-Output "translation failed"; $t | Select-Object -Last 15; break }

        # ---- rebuild (harness + extra only, main object is stable) --------
        $clang = if ($env:ANDROID_NDK) { Join-Path $env:ANDROID_NDK "toolchains\llvm\prebuilt\windows-x86_64\bin\clang.exe" } else { "clang" }
        $gcc = Join-Path $sys "bin\gcc.exe"
        $out   = "$root\build\win"
        $common = @("--target=x86_64-w64-windows-gnu", "--sysroot=$sys",
                    "-O0", "-fno-strict-aliasing", "-fno-builtin", "-w",
                    "-I", "$root\tools\recomp", "-I", "$root\build\imports")
        & $clang @common "-c" "$root\tools\recomp\harness_android.c" "-o" "$out\harness_android.o" 2> "$out\cc_harness.log"
        if ($LASTEXITCODE -ne 0) { Get-Content "$out\cc_harness.log" -Tail 20; break }
        & $clang @common "-DXR_STRONG_EXTRA=1" "-Dxr_dispatch_table=xr_dispatch_table_b" "-Dxr_dispatch_count=xr_dispatch_count_b" `
            "-c" "$root\build\recomp\extra\recomp.c" "-o" "$out\recomp_extra.o" 2> "$out\cc_recomp_extra.log"
        if ($LASTEXITCODE -ne 0) { Get-Content "$out\cc_recomp_extra.log" -Tail 25; break }
        & $gcc "-o" "$out\gamecore.exe" "$out\harness_android.o" "$out\recomp.o" "$out\recomp_extra.o" `
            "$out\imports.o" "$out\nolibc.o" "-lole32" "-luuid" "-lwinmm" "-lws2_32" 2> "$out\link.log"
        if ($LASTEXITCODE -ne 0) { Get-Content "$out\link.log" -Tail 25; break }
    }

    # ---- run -------------------------------------------------------------
    $runLog = "$logDir\run_{0:d2}.log" -f $it
    $p = Start-Process -FilePath "$root\build\win\gamecore.exe" `
        -ArgumentList @("$root\build\run\image.bin", "$root\build\run\tls.bin", $Entry) `
        -RedirectStandardOutput "$runLog.out" -RedirectStandardError "$runLog" -WindowStyle Hidden -PassThru
    if (-not $p.WaitForExit($RunTimeoutSec * 1000)) {
        $p.Kill(); Write-Output "iter $it : TIMEOUT after $RunTimeoutSec s (possible infinite loop)"; break
    }
    $txt = (Get-Content $runLog -ErrorAction SilentlyContinue) -join "`n"
    $txt | Set-Content -Encoding UTF8 $runLog
    $line = ($txt -split "`n" | Where-Object { $_ -match '^rc ' } | Select-Object -First 1)
    Write-Output "iter $it : $line"
    if (-not $line) { Write-Output "iter $it : no rc line"; Get-Content $runLog -Tail 12; break }

    if ($line -match 'fault=1') { Write-Output "FAULT - stopping"; break }
    if ($line -notmatch 'halt=1') { Write-Output "halt cleared (rc=0) - stopping"; break }
    if ($line -notmatch 'target=0x([0-9a-fA-F]+)') { Write-Output "no target - stopping"; break }
    $tgt = [Convert]::ToUInt64($matches[1], 16)
    if ($tgt -ge 0x140000000) { $tgt -= 0x140000000 }
    if ($tgt -eq 0) { Write-Output "target 0 - stopping"; break }

    $knownNow = Get-Rvas "$root\build\recomp\extra\ok.json"
    if ($mainOk.Contains($tgt) -or $knownNow.Contains($tgt)) {
        Write-Output ("STUCK at 0x{0:x}: function is already translated but execution still halts there" -f $tgt)
        Get-Content $runLog -Tail 14
        break
    }
    if ($want.Contains($tgt)) {
        Write-Output ("STUCK at 0x{0:x}: it was requested for translation but produced no body (unsupported instruction / too large)" -f $tgt)
        Get-Content $runLog -Tail 14
        break
    }
    if ($seeds -contains ('{0:x}' -f $tgt)) {
        Write-Output ("STUCK at 0x{0:x}: already a seed and still unreachable" -f $tgt)
        break
    }
    $seeds += ('{0:x}' -f $tgt)
    Save-Seeds
    Write-Output ("  new seed 0x{0:x}" -f $tgt)
}

Write-Output "grow: done"
