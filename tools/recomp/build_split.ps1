# Build gamecore.exe with the two big generated TUs split into chunks, so a
# higher optimisation level fits in RAM.  -O1 on a single 105 MB TU needed
# ~3 GB and lost the race with 7.5 GB free; 13 MB chunks peak at ~1.1 GB.
#
#   powershell -File tools\recomp\build_split.ps1 -Opt -O1 -OutDir build\win_o1
#
param(
    [string]$Opt    = "-O1",
    [string]$OutDir = "build\win_o1",
    [string]$MainDir = "build\tmp\split8",
    [string]$ExtraDir = "build\tmp\split_extra",
    [switch]$LinkOnly
)
$ErrorActionPreference = "Continue"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$clang = if ($env:ANDROID_NDK) { Join-Path $env:ANDROID_NDK "toolchains\llvm\prebuilt\windows-x86_64\bin\clang.exe" } else { "clang" }
$sys = if ($env:W64DEVKIT) { $env:W64DEVKIT } else { "w64devkit" }
$gcc = Join-Path $sys "bin\gcc.exe"
$out   = "$root\$OutDir"
New-Item -ItemType Directory -Force $out | Out-Null

$common = @("--target=x86_64-w64-windows-gnu", "--sysroot=$sys", $Opt,
            "-fno-strict-aliasing", "-fno-builtin", "-w",
            "-I", "$root\tools\recomp", "-I", "$root\build\imports",
            "-I", "$root\build\d3d12")

$units = @(
    @{ src = "$root\tools\recomp\harness_android.c"; obj = "harness_android.o"; extra = @() },
    @{ src = "$root\build\imports\imports.c";        obj = "imports.o";         extra = @() },
    @{ src = "$root\build\claude2\task1_shims\imports_extra.c"; obj = "imports_extra.o"; extra = @() },
    @{ src = "$root\tools\recomp\nolibc.c";          obj = "nolibc.o";          extra = @("-ffreestanding") },
    @{ src = "$root\build\d3d12\com.c";              obj = "com.o";             extra = @() },
    @{ src = "$root\build\d3d12\proxy.c";            obj = "proxy.o";           extra = @() },
    @{ src = "$root\build\d3d12\proxy_gen.c";        obj = "proxy_gen.o";       extra = @() },
    @{ src = "$root\build\d3d12\state_tables.c";     obj = "state_tables.o";    extra = @() },
    @{ src = "$root\tools\recomp\harvest.c";         obj = "harvest.o";         extra = @() },
    @{ src = "$root\tools\recomp\watchdog.c";        obj = "watchdog.o";        extra = @() },
    @{ src = "$root\build\imports\iat_table.c";      obj = "iat_table.o";       extra = @() }
)

# Generated chunks: the main TU is plain, the extra TU needs the second
# dispatch table so the two never collide.
$chunks = @()
foreach ($f in (Get-ChildItem "$root\$MainDir\tu_*.c" | Sort-Object Name)) {
    $chunks += @{ src = $f.FullName; obj = "main_" + $f.BaseName + ".o"; extra = @() }
}
foreach ($f in (Get-ChildItem "$root\$ExtraDir\ex_*.c" | Sort-Object Name)) {
    $chunks += @{ src = $f.FullName; obj = "extra_" + $f.BaseName + ".o";
                  extra = @("-DXR_STRONG_EXTRA=1", "-Dxr_dispatch_table=xr_dispatch_table_b", "-Dxr_dispatch_count=xr_dispatch_count_b") }
}

$objs = @()
$swAll = [Diagnostics.Stopwatch]::StartNew()
foreach ($u in ($units + $chunks)) {
    $obj = "$out\$($u.obj)"
    $log = "$out\cc_$($u.obj).log"
    $objs += $obj
    if ($LinkOnly) { continue }
    $stale = $true
    if (Test-Path $obj) {
        $ot = (Get-Item $obj).LastWriteTime
        $stale = (Get-Item $u.src).LastWriteTime -gt $ot
        if (-not $stale) {
            foreach ($h in @("$root\tools\recomp\runtime.h", "$root\tools\recomp\harvest.h",
                             "$root\tools\recomp\watchdog.h", "$root\build\imports\imports.h",
                             "$root\build\d3d12\com.h", "$root\build\d3d12\proxy.h")) {
                if ((Test-Path $h) -and (Get-Item $h).LastWriteTime -gt $ot) { $stale = $true; break }
            }
        }
    }
    if (-not $stale) { Write-Output "up to date: $($u.obj)"; continue }
    Write-Output "compiling $([IO.Path]::GetFileName($u.src)) [$Opt] ..."
    $a = $common + $u.extra + @("-c", $u.src, "-o", $obj)
    $sw = [Diagnostics.Stopwatch]::StartNew()
    & $clang @a 2> $log
    $code = $LASTEXITCODE
    Write-Output ("  {0} exit={1} in {2} s" -f $u.obj, $code, [int]$sw.Elapsed.TotalSeconds)
    if ($code -ne 0) { Get-Content $log -Tail 10; exit 1 }
}

Write-Output "linking gamecore.exe ..."
& $gcc "-o" "$out\gamecore.exe" @objs "-lole32" "-luuid" "-lwinmm" "-lws2_32" 2> "$out\link.log"
Write-Output ("  exit={0} in {1} s" -f $LASTEXITCODE, [int]$swAll.Elapsed.TotalSeconds)
if ($LASTEXITCODE -ne 0) { Get-Content "$out\link.log" -Tail 20 }
Get-ChildItem "$out\gamecore.exe" | Select-Object Name, Length, LastWriteTime | Format-Table -AutoSize
