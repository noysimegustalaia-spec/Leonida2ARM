#!/usr/bin/env python3
"""map_pack.py - SixNG GLB -> Phase 0 native mesh + ASTC texture array.

Input : one .glb exported by SixNG (map drawable, static geometry) whose
        textures are PNG files next to it (glTF image URIs).
Output: <name>.p0m  native mesh (materials + draw ranges + 32 B vertices)
        <name>.p0a  ASTC 6x6 texture array, 512 px cap, optional mip chain
        <name>.json metadata (bbox, counts, layers, source)

The renderer never parses glTF or PNG: this is an offline step.

Formats
-------
P0M2 header (64 B):
  0  4s  magic          16 u16 version        18 u16 headerSize
  20 u32 vertexCount    24 u32 indexCount     28 u32 materialCount
  32 u32 drawCount      36 f32 bboxMin[3]     48 f32 bboxMax[3]
  60 u32 flags          64 materials...
Material (32 B): f32 albedo[4], f32 params[4] (metal, rough, emissive, -),
                 u32 albedoTexLayer, u32 normalTexLayer, u32 flags, u32 pad
Draw (16 B):     u32 firstIndex, u32 indexCount, u32 materialIndex, u32 pad
Vertex (32 B):   f32 px,py,pz, nx,ny,nz, u,v
Index:           u32

P0A2 header (32 B):
  0 4s magic, 4 u16 version, 6 u16 headerSize, 8 u16 width, 10 u16 height,
  12 u8 blockW, 13 u8 blockH, 14 u16 layerCount, 16 u32 mipCount,
  20 u32 layerBytes, 24 u32 flags, 28 u32 reserved
Layers are layer-major, each layer holds mip 0..n-1 concatenated. All layers
are the same size (padded to the cap), so mip sizes are identical.
"""
import argparse
import json
import math
import os
import struct
import sys
import tempfile

from PIL import Image

try:
    _BOX = Image.Resampling.BOX
except AttributeError:  # Pillow < 9.1
    _BOX = Image.BOX

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from astc_batch import encode, cap_image  # noqa: E402

P0M_MAGIC = b"P0M2"
P0A_MAGIC = b"P0A2"
P0M_HEADER = 64
P0A_HEADER = 32
NO_LAYER = 0xFFFFFFFF


# ---------------------------------------------------------------- glb ----
def read_glb(path):
    d = open(path, "rb").read()
    if len(d) < 20 or d[:4] != b"glTF":
        raise SystemExit("not a GLB: " + path)
    version, total = struct.unpack_from("<II", d, 4)
    if version != 2:
        raise SystemExit("unsupported glTF version %d" % version)
    off = 12
    js = None
    bin_chunk = b""
    while off + 8 <= min(total, len(d)):
        clen, ctype = struct.unpack_from("<II", d, off)
        body = d[off + 8:off + 8 + clen]
        if ctype == 0x4E4F534A:
            js = json.loads(body.decode("utf-8"))
        elif ctype == 0x004E4942:
            bin_chunk = body
        off += 8 + clen
    if js is None:
        raise SystemExit("GLB without JSON chunk")
    return js, bin_chunk


COMP = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2),
        5125: ("I", 4), 5126: ("f", 4)}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def accessor(js, binary, idx):
    a = js["accessors"][idx]
    n = NCOMP[a["type"]]
    fmt, size = COMP[a["componentType"]]
    count = a["count"]
    if "bufferView" not in a:
        return [tuple([0] * n) for _ in range(count)]
    bv = js["bufferViews"][a["bufferView"]]
    base = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = bv.get("byteStride", n * size)
    out = []
    for i in range(count):
        off = base + i * stride
        out.append(struct.unpack_from("<" + fmt * n, binary, off))
    if a.get("normalized"):
        maxv = {"B": 255.0, "H": 65535.0, "b": 127.0, "h": 32767.0}[fmt]
        out = [tuple(max(-1.0, v / maxv) for v in t) for t in out]
    return out


# --------------------------------------------------------------- math ----
def mat_identity():
    return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def mat_mul(a, b):
    # column-major, like glTF
    r = [0.0] * 16
    for c in range(4):
        for row in range(4):
            r[c * 4 + row] = sum(a[k * 4 + row] * b[c * 4 + k] for k in range(4))
    return r


def node_matrix(nd):
    if "matrix" in nd:
        m = nd["matrix"]
        return [float(x) for x in m]
    t = nd.get("translation", [0, 0, 0])
    q = nd.get("rotation", [0, 0, 0, 1])
    s = nd.get("scale", [1, 1, 1])
    x, y, z, w = q
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz, wx, wy, wz = x * y, x * z, y * z, w * x, w * y, w * z
    r = [
        1 - 2 * (yy + zz), 2 * (xy + wz), 2 * (xz - wy), 0,
        2 * (xy - wz), 1 - 2 * (xx + zz), 2 * (yz + wx), 0,
        2 * (xz + wy), 2 * (yz - wx), 1 - 2 * (xx + yy), 0,
        0, 0, 0, 1,
    ]
    for c in range(3):
        for row in range(3):
            r[c * 4 + row] *= s[c]
    r[12], r[13], r[14] = float(t[0]), float(t[1]), float(t[2])
    return r


def xform(m, p):
    x, y, z = p
    return (m[0] * x + m[4] * y + m[8] * z + m[12],
            m[1] * x + m[5] * y + m[9] * z + m[13],
            m[2] * x + m[6] * y + m[10] * z + m[14])


def xform_dir(m, p):
    x, y, z = p
    return (m[0] * x + m[4] * y + m[8] * z,
            m[1] * x + m[5] * y + m[9] * z,
            m[2] * x + m[6] * y + m[10] * z)


def norm(v):
    l = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if l < 1e-12:
        return (0.0, 1.0, 0.0)
    return (v[0] / l, v[1] / l, v[2] / l)


# ------------------------------------------------------------- texture ----
def source_image(js, binary, tex_index, glb_dir):
    tex = js["textures"][tex_index]
    src = tex.get("source")
    if src is None:
        return None
    img = js["images"][src]
    if "uri" in img:
        uri = img["uri"]
        if uri.startswith("data:"):
            raise SystemExit("embedded data URI not supported")
        return os.path.normpath(os.path.join(glb_dir, uri))
    if "bufferView" in img:
        bv = js["bufferViews"][img["bufferView"]]
        off = bv.get("byteOffset", 0)
        blob = binary[off:off + bv["byteLength"]]
        fd, tmp = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        open(tmp, "wb").write(blob)
        return tmp
    return None


def encode_layer(img_path, cap, block, quality, mips):
    im = Image.open(img_path)
    im.load()
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
    im = cap_image(im, cap)
    # Every array layer is cap x cap. A smaller image sits at the top-left and
    # the material's uvScale keeps it from bleeding into the padding.
    w, h = im.size
    canvas = Image.new("RGBA", (cap, cap), (255, 255, 255, 255))
    canvas.paste(im.convert("RGBA"), (0, 0))
    cur = canvas
    payloads = []
    for _level in range(mips):
        fd, tmp = tempfile.mkstemp(suffix=".astc")
        os.close(fd)
        _w, _h, _n, _dt, payload = encode(cur, block, quality, "-cl", tmp, 1)
        os.unlink(tmp)
        payloads.append(payload)
        if cur.width <= 1 and cur.height <= 1:
            break
        cur = cur.resize((max(1, cur.width // 2), max(1, cur.height // 2)), _BOX)
    return cap, payloads, (w / float(cap), h / float(cap))


# ---------------------------------------------------------------- main ----
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("glb")
    ap.add_argument("-o", "--out", required=True,
                    help="output base path without extension")
    ap.add_argument("--cap", type=int, default=512)
    ap.add_argument("--block", type=int, default=6)
    ap.add_argument("--quality", default="medium")
    ap.add_argument("--mips", type=int, default=4)
    ap.add_argument("--no-normal", action="store_true",
                    help="ignore normal maps (v1 renderer uses geometric normals)")
    args = ap.parse_args()

    js, binary = read_glb(args.glb)
    glb_dir = os.path.dirname(os.path.abspath(args.glb))

    # textures -> layer, encoded once per unique source image
    layer_of_image = {}
    layers = []          # payload lists
    layer_uv = []        # (sx, sy)
    side = None

    def layer_for(tex_index):
        nonlocal side
        if tex_index is None:
            return NO_LAYER
        img_path = source_image(js, binary, tex_index, glb_dir)
        if not img_path or not os.path.isfile(img_path):
            return NO_LAYER
        if img_path in layer_of_image:
            return layer_of_image[img_path]
        s, payloads, uv = encode_layer(img_path, args.cap, args.block,
                                       args.quality, args.mips)
        if side is None:
            side = s
        elif s != side:
            raise SystemExit("layer size mismatch: %s has %d, expected %d"
                             % (img_path, s, side))
        idx = 1 + len(layers)          # layer 0 is reserved white
        layer_of_image[img_path] = idx
        layers.append(payloads)
        layer_uv.append(uv)
        print("  tex %-48s layer %2d  %dx%d" %
              (os.path.basename(img_path), idx, s, s))
        return idx

    # layer 0: 1x1 white upscaled to the cap, no mips beyond 1
    white = Image.new("RGBA", (args.cap, args.cap), (255, 255, 255, 255))
    fd, tmp = tempfile.mkstemp(suffix=".astc")
    os.close(fd)
    _w, _h, _n, _dt, wp = encode(white, args.block, "fast", "-cl", tmp, 1)
    os.unlink(tmp)

    # materials
    materials = []
    gltf_mats = js.get("materials", [])
    for m in gltf_mats:
        pbr = m.get("pbrMetallicRoughness", {})
        fac = pbr.get("baseColorFactor", [1, 1, 1, 1])
        metal = float(pbr.get("metallicFactor", 0.0))
        rough = float(pbr.get("roughnessFactor", 0.8))
        emis = m.get("emissiveFactor", [0, 0, 0])
        emis_s = max(float(x) for x in emis) if emis else 0.0
        alb = pbr.get("baseColorTexture", {}).get("index")
        nrm = m.get("normalTexture", {}).get("index")
        la = layer_for(alb)
        ln = NO_LAYER if args.no_normal else layer_for(nrm)
        uv = layer_uv[la - 1] if la != NO_LAYER else (1.0, 1.0)
        materials.append({
            "name": m.get("name", "mat%d" % len(materials)),
            "albedo": [float(x) for x in fac],
            "params": [metal, rough, emis_s, 0.0],
            "albedoLayer": la,
            "normalLayer": ln,
            "uvScale": [uv[0], uv[1]],
        })

    # geometry: walk nodes, bake world transform, merge by material
    verts = []           # (px,py,pz,nx,ny,nz,u,v)
    inds = []
    draws = []
    by_mat = {}          # material index -> index list

    def add_prim(nd, world, mesh_idx):
        mesh = js["meshes"][mesh_idx]
        for prim in mesh.get("primitives", []):
            if prim.get("mode", 4) != 4:
                continue
            attrs = prim["attributes"]
            pos = accessor(js, binary, attrs["POSITION"])
            nor = accessor(js, binary, attrs["NORMAL"]) if "NORMAL" in attrs else None
            uv = accessor(js, binary, attrs["TEXCOORD_0"]) if "TEXCOORD_0" in attrs else None
            idx = accessor(js, binary, prim["indices"]) if "indices" in prim else None
            if idx is None:
                idx = [(i,) for i in range(len(pos))]
            mi = prim.get("material", 0)
            while len(materials) <= mi:
                materials.append({"name": "mat%d" % len(materials),
                                  "albedo": [1, 1, 1, 1],
                                  "params": [0.0, 0.8, 0.0, 0.0],
                                  "albedoLayer": NO_LAYER,
                                  "normalLayer": NO_LAYER,
                                  "uvScale": [1.0, 1.0]})
            base = len(verts)
            for i, p in enumerate(pos):
                wp = xform(world, p)
                n = xform_dir(world, nor[i]) if nor else (0.0, 1.0, 0.0)
                n = norm(n)
                t = uv[i] if uv else (0.0, 0.0)
                verts.append((wp[0], wp[1], wp[2], n[0], n[1], n[2], t[0], t[1]))
            tri = [int(v[0]) + base for v in idx]
            by_mat.setdefault(mi, []).extend(tri)

    def walk(ni, parent):
        nd = js["nodes"][ni]
        world = mat_mul(parent, node_matrix(nd))
        if "mesh" in nd:
            add_prim(nd, world, nd["mesh"])
        for c in nd.get("children", []):
            walk(c, world)

    scene = js.get("scene", 0)
    for root in js["scenes"][scene].get("nodes", []):
        walk(root, mat_identity())

    # One contiguous index range per material: better cache behaviour and a
    # single draw per material instead of one per primitive.
    for mi in sorted(by_mat):
        tri = by_mat[mi]
        if not tri:
            continue
        draws.append({"firstIndex": len(inds), "indexCount": len(tri),
                      "materialIndex": mi})
        inds.extend(tri)

    if not verts or not inds:
        raise SystemExit("no triangle geometry in " + args.glb)

    # bbox
    mn = [1e30] * 3
    mx = [-1e30] * 3
    for v in verts:
        for k in range(3):
            mn[k] = min(mn[k], v[k])
            mx[k] = max(mx[k], v[k])

    # write P0A
    mip_count = max(len(p) for p in layers) if layers else 1
    # every layer must carry the same number of mips for a valid Vulkan image
    for p in layers:
        while len(p) < mip_count:
            p.append(p[-1])
    layer_bytes = sum(len(p[k]) for k in range(mip_count))
    p0a = args.out + ".p0a"
    with open(p0a, "wb") as f:
        h = bytearray(P0A_HEADER)
        struct.pack_into("<4sHHHHBBHIIII", h, 0, P0A_MAGIC, 1, P0A_HEADER,
                         args.cap, args.cap, args.block, args.block,
                         1 + len(layers), mip_count, layer_bytes, 0, 0)
        f.write(h)
        f.write(wp)
        for p in layers:
            for k in range(mip_count):
                f.write(p[min(k, len(p) - 1)])

    # write P0M
    p0m = args.out + ".p0m"
    with open(p0m, "wb") as f:
        h = bytearray(P0M_HEADER)
        struct.pack_into("<4sHHIIII", h, 0, P0M_MAGIC, 1, P0M_HEADER,
                         len(verts), len(inds), len(materials), len(draws))
        struct.pack_into("<6f", h, 36, mn[0], mn[1], mn[2], mx[0], mx[1], mx[2])
        struct.pack_into("<I", h, 60, 0)
        f.write(h)
        for m in materials:
            alb = m["albedo"]
            uv = m["uvScale"]
            # 64 B, same layout as the GLSL Material block:
            #   vec4 albedoAO, vec4 params, vec4 uvScaleOffset, 4 x uint
            f.write(struct.pack("<12fIIII",
                                alb[0], alb[1], alb[2], 1.0,
                                m["params"][0], m["params"][1], m["params"][2], 0.04,
                                uv[0], uv[1], 0.0, 0.0,
                                m["albedoLayer"], m["normalLayer"],
                                1 if m["normalLayer"] != NO_LAYER else 0, 0))
        for d in draws:
            f.write(struct.pack("<IIII", d["firstIndex"], d["indexCount"],
                                d["materialIndex"], 0))
        for v in verts:
            f.write(struct.pack("<8f", *v))
        for i in inds:
            f.write(struct.pack("<I", i))

    meta = {
        "source": os.path.abspath(args.glb),
        "vertices": len(verts),
        "indices": len(inds),
        "triangles": len(inds) // 3,
        "materials": len(materials),
        "draws": len(draws),
        "layers": 1 + len(layers),
        "mips": mip_count,
        "bbox": [mn, mx],
        "p0m_bytes": os.path.getsize(p0m),
        "p0a_bytes": os.path.getsize(p0a),
        "material_list": materials,
    }
    with open(args.out + ".json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print("wrote %s (%.1f MB) and %s (%.1f MB): %d verts, %d tris, %d mats, %d draws"
          % (p0m, os.path.getsize(p0m) / 1e6, p0a, os.path.getsize(p0a) / 1e6,
             len(verts), len(inds) // 3, len(materials), len(draws)))
    print("bbox min %s max %s" % (mn, mx))


if __name__ == "__main__":
    main()
