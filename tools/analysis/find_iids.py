"""find_iids.py - which D3D12/DXGI interfaces does the game reference?

The Windows x64 build reaches COM through vtables, so the only static handle on
interface versions is the 16-byte IID it passes to QueryInterface.  This script
extracts every IID from Microsoft's DirectX-Headers (MIT) and scans the PE for
its on-disk byte order.

usage: python tools/find_iids.py <exe> [headers-dir] [-o report.json]
"""
import json
import re
import sys
import uuid
from pathlib import Path

MIDL = re.compile(
    rb'MIDL_INTERFACE\(\s*"([0-9a-fA-F-]{36})"\s*\)\s*\r?\n\s*([A-Za-z_][A-Za-z0-9_]*)'
)
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                     r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def collect(headers: Path, pattern: str):
    """Return {name: (guid_str, header_file)} for every MIDL_INTERFACE match."""
    out = {}
    for f in sorted(headers.rglob(pattern)):
        data = f.read_bytes()
        for guid, name in MIDL.findall(data):
            g = guid.decode().lower()
            out.setdefault(name.decode(), (g, f.name))
    return out


def guid_bytes(g: str) -> bytes:
    u = uuid.UUID(g)
    b = bytearray(u.bytes_le)
    assert len(b) == 16
    return bytes(b)


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    exe = Path(sys.argv[1])
    headers = Path(sys.argv[2]) if len(sys.argv) > 2 and not sys.argv[2].startswith("-") \
        else Path(__file__).resolve().parents[2] / "third_party" / "directx-headers" / "include" / "directx"
    out_path = None
    if "-o" in sys.argv:
        out_path = Path(sys.argv[sys.argv.index("-o") + 1])

    ifaces = {}
    for pat in ("d3d12*.h", "dxgi*.h", "d3dcommon.h"):
        ifaces.update(collect(headers, pat))
    ifaces = {k: v for k, v in ifaces.items()
              if UUID_RE.match(v[0])}
    print(f"{len(ifaces)} interfaces parsed from {headers}")

    img = exe.read_bytes()
    print(f"scanning {exe.name}: {len(img):,} bytes")

    hits = []
    for name, (g, hdr) in sorted(ifaces.items()):
        pat = guid_bytes(g)
        at = img.find(pat)
        if at < 0:
            continue
        offsets = []
        while at >= 0:
            offsets.append(at)
            at = img.find(pat, at + 1)
        hits.append({"name": name, "iid": g, "header": hdr,
                     "file_offsets": offsets, "count": len(offsets)})

    hits.sort(key=lambda h: (-h["count"], h["name"]))
    print(f"\n{len(hits)} interfaces present in the image:")
    for h in hits:
        print("  %-42s %-38s x%-3d %s" % (
            h["name"], h["iid"], h["count"],
            " ".join("0x%x" % o for o in h["file_offsets"][:4])))

    if out_path:
        out_path.write_text(json.dumps({"exe": str(exe), "size": len(img),
                                        "interfaces_parsed": len(ifaces),
                                        "hits": hits}, indent=1), encoding="utf-8")
        print(f"\nwrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
