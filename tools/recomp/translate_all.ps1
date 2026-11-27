# translate_all.ps1 - chunked full-binary translation (x86-64 -> C).
# Capstone engine: each function is disassembled from its .pdata range, so
# there is no 1.5 GB llvm-objdump text dump. Chunks are self-contained and
# resumable. With RECOMP_KNOWN every translated function is declared globally,
# so calls between chunks become direct f_<rva> calls instead of xr_missing.
param([switch]$Force)
$ErrorActionPreference = "Continue"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$exe = if ($env:GTA6_GAME_EXE) { $env:GTA6_GAME_EXE } else { "game.exe" }
$cache = "$root\build\recomp2\scan_cache_cap.json"
$out   = "$root\build\full-arm"
$known = "$out\ok_rvas.json"
$chunk = 20000
$total = 247582          # supported candidates, measured by the Capstone scan
$n     = [math]::Ceiling($total / $chunk)

$env:RECOMP_ENGINE = "capstone"
$env:RECOMP_NO_DISPATCH = "1"
Remove-Item Env:RECOMP_DISASM -ErrorAction SilentlyContinue
if (Test-Path $known) { $env:RECOMP_KNOWN = $known }
else { Remove-Item Env:RECOMP_KNOWN -ErrorAction SilentlyContinue }

New-Item -ItemType Directory -Force -Path $out | Out-Null
"start $(Get-Date -Format o) chunks=$n total=$total known=$(Test-Path $known) force=$Force" |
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
        --max-size 2048 --cache $cache 2>&1 | Tee-Object -Append "$out\progress.log"
    $dt = (Get-Date) - $t0
    "chunk $i done in $([int]$dt.TotalSeconds)s" | Tee-Object -Append "$out\progress.log"
}

"all done $(Get-Date -Format o)" | Tee-Object -Append "$out\progress.log"
