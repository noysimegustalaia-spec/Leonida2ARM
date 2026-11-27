# build_android.ps1 - compile the recompiled image natively for ARM64 Android.
#
# Produces:
#   build\android\gamecore          ELF64 PIE executable  (adb shell /data/local/tmp)
#   build\android\libgamecore.so    shared library        (APK / JNI)
#
# Objects are compiled once; the two links reuse them. recomp.c is a single
# 110 MB translation unit, so the first run takes minutes and ~4 GB of RAM.
param(
    [string]$Entry   = "56a1ec8",
    [string]$OutDir  = "build\android",
    [string]$Opt     = "-O0",
    [switch]$LinkOnly,
    [switch]$NoSo
)
$ErrorActionPreference = "Continue"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$clang = if ($env:ANDROID_NDK) { Join-Path $env:ANDROID_NDK "toolchains\llvm\prebuilt\windows-x86_64\bin\clang.exe" } else { "clang" }
$out   = "$root\$OutDir"
New-Item -ItemType Directory -Force $out | Out-Null

$target = "--target=aarch64-linux-android21"
$common = @($target, $Opt, "-fPIC", "-ffunction-sections", "-fdata-sections",
            "-fno-strict-aliasing", "-fno-builtin",
            "-I", "$root\tools\recomp", "-I", "$root\build\imports",
            "-I", "$root\build\d3d12", "-I", "$root\vendor\gpu")

# ---- compile -------------------------------------------------------------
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
    @{ src = "$root\build\entry_test\recomp.c";      obj = "$out\recomp.o";           log = "$out\cc_recomp.log";  extra = @() },
    @{ src = "$root\build\recomp\extra\recomp.c";    obj = "$out\recomp_extra.o";     log = "$out\cc_recomp_extra.log"; extra = @("-DXR_STRONG_EXTRA=1", "-Dxr_dispatch_table=xr_dispatch_table_b", "-Dxr_dispatch_count=xr_dispatch_count_b") }
)

if (-not $LinkOnly) {
    foreach ($u in $units) {
        $stale = $true
        if ((Test-Path $u.obj) -and ((Get-Item $u.obj).LastWriteTime -gt (Get-Item $u.src).LastWriteTime)) { $stale = $false }
        if (-not $stale) { Write-Output "up to date: $($u.obj)"; continue }
        Write-Output "compiling $($u.src) ..."
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $a = $common + $u.extra + @("-c", $u.src, "-o", $u.obj)
        & $clang @a 2> $u.log
        $code = $LASTEXITCODE
        $sw.Stop()
        $warn = (Get-Content $u.log -ErrorAction SilentlyContinue | Measure-Object).Count
        Write-Output ("  {0} exit={1} in {2} s ({3} log lines)" -f (Split-Path $u.obj -Leaf), $code, [int]$sw.Elapsed.TotalSeconds, $warn)
        if ($code -ne 0) {
            Write-Output "---- last 40 log lines ----"
            Get-Content $u.log -Tail 40
            throw "compile failed: $($u.src)"
        }
    }
}

# ---- link ----------------------------------------------------------------
$objs = @("$out\harness_android.o", "$out\recomp.o", "$out\recomp_extra.o", "$out\imports.o", "$out\imports_extra.o", "$out\nolibc.o",
          "$out\com.o", "$out\proxy.o", "$out\proxy_gen.o", "$out\state_tables.o",
          "$out\gpu_law.o",
          "$out\harvest.o", "$out\watchdog.o")

Write-Output "linking gamecore (PIE executable) ..."
$sw = [Diagnostics.Stopwatch]::StartNew()
& $clang $target "-pie" "-fPIE" $Opt "-o" "$out\gamecore" @objs "-llog" "-lm" "-ldl" 2> "$out\link_exe.log"
Write-Output ("  exit={0} in {1} s" -f $LASTEXITCODE, [int]$sw.Elapsed.TotalSeconds)
if ($LASTEXITCODE -ne 0) { Get-Content "$out\link_exe.log" -Tail 40; throw "link gamecore failed" }

if (-not $NoSo) {
    Write-Output "linking libgamecore.so ..."
    $sw = [Diagnostics.Stopwatch]::StartNew()
    & $clang $target "-shared" "-DXR_NO_MAIN" $Opt "-o" "$out\libgamecore.so" @objs "-llog" "-lm" "-ldl" 2> "$out\link_so.log"
    Write-Output ("  exit={0} in {1} s" -f $LASTEXITCODE, [int]$sw.Elapsed.TotalSeconds)
    if ($LASTEXITCODE -ne 0) { Get-Content "$out\link_so.log" -Tail 40; throw "link libgamecore.so failed" }
}

Get-ChildItem "$out\gamecore", "$out\libgamecore.so" -ErrorAction SilentlyContinue |
    Select-Object Name, Length, LastWriteTime | Format-Table -AutoSize
