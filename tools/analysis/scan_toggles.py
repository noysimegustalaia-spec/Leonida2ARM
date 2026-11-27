#!/usr/bin/env python3
"""Static keyword scan of the game executable for graphics/quality/platform
toggles and external settings. Read-only: the image is never executed."""
import re
import sys

EXE = r"game.exe"

KEYWORDS = [
    # platform / console model
    "Lockhart", "Anaconda", "Scarlett", "SeriesS", "Series X", "SeriesX",
    "XboxOneX", "XboxOne", "XboxSeries", "XBOX_SERIES", "Gen9", "Gen8",
    # quality modes
    "QualityMode", "PerformanceMode", "GraphicsMode", "RenderMode",
    "VideoMode", "Fidelity", "fidelity", "Performance", "Quality",
    "RayTracing", "RayTracingQuality", "raytrace", "Upscal", "upscal",
    "FSR", "DLSS", "TAA", "MSAA", "Resolution", "FrameRate", "framerate",
    "VSync", "vsync", "HDR", "120Hz", "60Hz", "30Hz",
    "4K", "1440p", "1080p", "900p", "720p",
    # settings / config plumbing
    "settings.xml", "settings.json", "config.xml", "config.json",
    "user.ini", "game.cfg", "profile.xml", "preferences",
    "XPersistentLocalStorage", "XGameSave", "LocalState",
    "GetCommandLine", "CommandLineToArgv", "command line",
    # likely command-line switches
    "-quality", "-perf", "-resolution", "-width", "-height",
    "-novsync", "-windowed", "-fullscreen", "-safe", "-dx12",
    # scalability words
    "Scalability", "scalability", "GraphicsQuality", "TextureQuality",
    "ShadowQuality", "ViewDistance", "LODDistance", "StreamingBudget",
    "MemoryBudget", "VRAM", "working set",
]


def ctx(data: bytes, off: int, n: int = 64) -> str:
    lo = max(0, off - n // 2)
    hi = min(len(data), off + n)
    chunk = data[lo:hi]
    return "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)


def main() -> int:
    data = open(EXE, "rb").read()
    print("exe bytes:", len(data))
    for kw in KEYWORDS:
        hits = []
        # ASCII, case-sensitive as written
        start = 0
        while True:
            i = data.find(kw.encode("ascii"), start)
            if i < 0:
                break
            hits.append(("a", i))
            start = i + 1
            if len(hits) >= 200:
                break
        # UTF-16LE
        u = kw.encode("utf-16-le")
        start = 0
        while True:
            i = data.find(u, start)
            if i < 0:
                break
            hits.append(("u", i))
            start = i + 1
            if len(hits) >= 200:
                break
        if not hits:
            continue
        print("\n=== %s : %d ===" % (kw, len(hits)))
        seen = set()
        shown = 0
        for kind, off in hits:
            c = ctx(data, off)
            key = re.sub(r"[^A-Za-z0-9]", "", c)[:40]
            if key in seen:
                continue
            seen.add(key)
            print("  %s 0x%08x  %s" % (kind, off, c))
            shown += 1
            if shown >= 6:
                break
    return 0


if __name__ == "__main__":
    sys.exit(main())
