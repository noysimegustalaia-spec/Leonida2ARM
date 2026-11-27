# build_shaders.ps1 - compile app/shaders/*.glsl to SPIR-V and emit
# app/src/spirv_shaders.h.
#
# Requirements:
#   - glslang (or glslangValidator) with Vulkan 1.1 support, on PATH or
#     pointed to by GLSLANG=<path to the executable>
#   - Python 3.8+ on PATH
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File app\shaders\build_shaders.ps1
#   $env:GLSLANG = "C:\path\to\glslang.exe"; .\app\shaders\build_shaders.ps1
param(
    [string]$Glslang = $env:GLSLANG,
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if (-not $Glslang) { $Glslang = "glslang" }
if (-not $OutDir) { $OutDir = Join-Path $root "app\build\spv" }
$hdr = Join-Path $root "app\src\spirv_shaders.h"

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

# Keep this list in sync with emit_spirv_header.py and renderer.cpp.
$shaders = @(
    @{ f = "gbuffer.vert";  s = "vert" },
    @{ f = "gbuffer.frag";  s = "frag" },
    @{ f = "lighting.comp"; s = "comp" },
    @{ f = "taa.comp";      s = "comp" },
    @{ f = "blur.comp";     s = "comp" },
    @{ f = "upscale.comp";  s = "comp" },
    @{ f = "present.vert";  s = "vert" },
    @{ f = "present.frag";  s = "frag" },
    @{ f = "shadow.vert";   s = "vert" },
    @{ f = "shadow.frag";   s = "frag" }
)

$fail = 0
foreach ($sh in $shaders) {
    $spv = Join-Path $OutDir ($sh.f + ".spv")
    & $Glslang -V --target-env vulkan1.1 -S $sh.s (Join-Path $PSScriptRoot $sh.f) -o $spv
    if ($LASTEXITCODE -ne 0) {
        Write-Host "FAILED: $($sh.f)" -ForegroundColor Red
        $fail = 1
    } else {
        Write-Host ("ok: {0}  {1} bytes" -f $sh.f, (Get-Item $spv).Length)
    }
}

if ($fail -ne 0) { throw "shader build FAILED" }

python -X utf8 (Join-Path $PSScriptRoot "emit_spirv_header.py") --spv-dir $OutDir --out $hdr
if ($LASTEXITCODE -ne 0) { throw "header generation failed" }

Write-Host "wrote $hdr"
