# build_win.ps1 - build the translated image as a native Windows executable.
#
# The recompiled C is guest-architecture independent, so running it on the PC is
# the fastest way to iterate on emulation bugs while no phone is attached. It
# uses the same arena, TEB, dispatch table and IAT shims as the ARM64 build.
#
# clang is the NDK one (already present) targeting mingw-w64, with w64devkit as
# sysroot. gcc is only used for the link: clang's mingw driver works but gcc is
# more forgiving about the CRT objects.
param(
    [string]$OutDir = "build\win",
    [string]$Opt    = "-O0",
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
            "-I", "$root\build\d3d12", "-I", "$root\vendor\gpu")

$units = @(
    @{ src = "$root\tools\recomp\harness_android.c"; obj = "$out\harness_android.o"; log = "$out\cc_harness.log"; extra = @() },
    @{ src = "$root\build\imports\imports.c";        obj = "$out\imports.o";         log = "$out\cc_imports.log"; extra = @() },
    @{ src = "$root\build\claude2\task1_shims\imports_extra.c"; obj = "$out\imports_extra.o"; log = "$out\cc_imports_extra.log"; extra = @() },
    @{ src = "$root\tools\recomp\nolibc.c";          obj = "$out\nolibc.o";           log = "$out\cc_nolibc.log";  extra = @("-ffreestanding") },
    @{ src = "$root\build\d3d12\com.c";              obj = "$out\com.o";              log = "$out\cc_com.log";     extra = @() },
    @{ src = "$root\build\d3d12\proxy.c";            obj = "$out\proxy.o";            log = "$out\cc_proxy.log";   extra = @() },
    @{ src = "$root\build\d3d12\proxy_gen.c";        obj = "$out\proxy_gen.o";        log = "$out\cc_proxy_gen.log"; extra = @() },
    @{ src = "$root\vendor\gpu\gpu_law.c";            obj = "$out\gpu_law.o";          log = "$out\cc_gpu_law.log"; extra = @() },
    @{ src = "$root\build\d3d12\state_tables.c";     obj = "$out\state_tables.o";     log = "$out\cc_state_tables.log"; extra = @() },
    @{ src = "$root\tools\recomp\harvest.c";         obj = "$out\harvest.o";          log = "$out\cc_harvest.log"; extra = @() },
    @{ src = "$root\tools\recomp\watchdog.c";        obj = "$out\watchdog.o";         log = "$out\cc_watchdog.log"; extra = @() },
    @{ src = "$root\build\imports\iat_table.c";      obj = "$out\iat_table.o";        log = "$out\cc_iat_table.log"; extra = @() },
    @{ src = "$root\build\entry_test\recomp.c";      obj = "$out\recomp.o";           log = "$out\cc_recomp.log";  extra = @() },
    @{ src = "$root\build\recomp\extra\recomp.c";    obj = "$out\recomp_extra.o";     log = "$out\cc_recomp_extra.log"; extra = @("-DXR_STRONG_EXTRA=1", "-Dxr_dispatch_table=xr_dispatch_table_b", "-Dxr_dispatch_count=xr_dispatch_count_b") }
)

if (-not $LinkOnly) {
    # Per-unit header dependency: only the headers a unit actually includes can
    # make it stale.  A global "newest header" check rebuilt the 105 MB TU for
    # a change in harvest.h, which it does not include (90 s wasted per run).
    $incDirs = @("$root\tools\recomp", "$root\build\imports", "$root\build\d3d12", "$root\vendor\gpu")
    function Get-UnitDeps([string]$src) {
        $deps = New-Object 'System.Collections.Generic.List[string]'
        $seen = @{}
        $queue = New-Object 'System.Collections.Generic.Queue[string]'
        $queue.Enqueue($src)
        while ($queue.Count -gt 0) {
            $f = $queue.Dequeue()
            if ($seen.ContainsKey($f)) { continue }
            $seen[$f] = 1
            $deps.Add($f)
            foreach ($line in (Get-Content $f -TotalCount 400 -ErrorAction SilentlyContinue)) {
                if ($line -match '^\s*#\s*include\s+"([^"]+)"') {
                    $n = $matches[1]
                    foreach ($d in $incDirs) {
                        $p = Join-Path $d $n
                        if (Test-Path $p) { $queue.Enqueue($p); break }
                    }
                }
            }
        }
        return ,$deps
    }
    foreach ($u in $units) {
        $stale = $true
        if (Test-Path $u.obj) {
            $objTime = (Get-Item $u.obj).LastWriteTime
            $stale = $false
            foreach ($f in (Get-UnitDeps $u.src)) {
                if ((Get-Item $f).LastWriteTime -gt $objTime) { $stale = $true; break }
            }
        }
        if (-not $stale) { Write-Output "up to date: $($u.obj)"; continue }
        Write-Output "compiling $($u.src) ..."
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $a = $common + $u.extra + @("-c", $u.src, "-o", $u.obj)
        & $clang @a 2> $u.log
        $code = $LASTEXITCODE
        $sw.Stop()
        Write-Output ("  {0} exit={1} in {2} s" -f (Split-Path $u.obj -Leaf), $code, [int]$sw.Elapsed.TotalSeconds)
        if ($code -ne 0) { Get-Content $u.log -Tail 30; throw "compile failed: $($u.src)" }
    }
}

Write-Output "linking gamecore.exe ..."
$objs = @("$out\harness_android.o", "$out\recomp.o", "$out\recomp_extra.o", "$out\imports.o", "$out\imports_extra.o", "$out\nolibc.o",
          "$out\com.o", "$out\proxy.o", "$out\proxy_gen.o", "$out\state_tables.o",
          "$out\gpu_law.o",
          "$out\harvest.o", "$out\watchdog.o", "$out\iat_table.o")
$sw = [Diagnostics.Stopwatch]::StartNew()
& $gcc "-o" "$out\gamecore.exe" @objs "-lole32" "-luuid" "-lwinmm" "-lws2_32" 2> "$out\link.log"
Write-Output ("  exit={0} in {1} s" -f $LASTEXITCODE, [int]$sw.Elapsed.TotalSeconds)
if ($LASTEXITCODE -ne 0) { Get-Content "$out\link.log" -Tail 40; throw "link failed" }
Get-ChildItem "$out\gamecore.exe" | Select-Object Name, Length, LastWriteTime | Format-Table -AutoSize
