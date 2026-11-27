#!/usr/bin/env python3
"""cell_pack.py - bake a SixNG placements cell into P0M2/P0A2.

Input : the placements JSON of one cell (sixng placements) plus one or more
        drawable dictionaries exported by SixNG (model.json + model.glb).
Output: <name>.p0m  one baked mesh in world space (all instances merged,
                    merged by material into contiguous index ranges)
        <name>.p0a  ASTC texture array shared by every material
        <name>.json metadata (counts, bbox, per-member totals)

The GLB of a drawable dictionary holds every member in local space; the
placement record carries the world transform in its `gltf` block, so a bake is
instanceMatrix * nodeWorldMatrix applied to the member's vertices.

This is the same container as map_pack.py, so the renderer only ever sees P0M2
and P0A2; glTF and PNG never reach the device.
"""
import argparse
import collections
import json
import os
import re
import struct
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "tools", "..", "tools", "recomp"))
import map_pack as mp  # noqa: E402
from astc_batch import encode  # noqa: E402
from PIL import Image  # noqa: E402

P0M_MAGIC = b"P0M2"
P0A_MAGIC = b"P0A2"
P0M_HEADER = 64
P0A_HEADER = 32
NO_LAYER = 0xFFFFFFFF

try:
    _BOX = Image.Resampling.BOX
except AttributeError:  # Pillow < 9.1
    _BOX = Image.BOX


def load_models(root):
    """source id -> {member name or None: (dir, model.json, glb js, bin)}"""
    by_id = {}
    for dirpath, _dirs, files in os.walk(root):
        if "model.json" not in files or "model.glb" not in files:
            continue
        mj = json.load(open(os.path.join(dirpath, "model.json"), encoding="utf-8"))
        sid = (mj.get("source") or {}).get("id")
        if not sid:
            continue
        by_id.setdefault(sid, []).append((dirpath, mj))
    return by_id


def member_of_mesh(mj):
    """model.json mesh name -> member name."""
    members = mj["drawable"]["members"]
    models = mj["drawable"]["models"]
    out = {}
    for me in mj["meshes"]:
        mod = models[me["model"]]
        out[me["name"]] = members[mod["member"]]
    return out


def node_worlds(js):
    """glTF node index -> world matrix (scene roots)."""
    out = {}
    scene = js.get("scene", 0)

    def walk(ni, parent):
        nd = js["nodes"][ni]
        world = mp.mat_mul(parent, mp.node_matrix(nd))
        out[ni] = world
        for c in nd.get("children", []):
            walk(c, world)

    for root in js["scenes"][scene].get("nodes", []):
        walk(root, mp.mat_identity())
    return out


def local_prims(dirpath, mj, js, binary, member):
    """Primitives of one dictionary member in the GLB's local space."""
    name2member = member_of_mesh(mj)
    want = {n for n, m in name2member.items() if m == member}
    if member is None:
        want = set(name2member)
    worlds = node_worlds(js)
    prims = []
    for ni, nd in enumerate(js["nodes"]):
        if "mesh" not in nd:
            continue
        nname = nd.get("name", "")
        base = nname.split("__")[0]
        if nname not in want and base not in want:
            continue
        world = worlds.get(ni, mp.mat_identity())
        mesh = js["meshes"][nd["mesh"]]
        for prim in mesh.get("primitives", []):
            if prim.get("mode", 4) != 4:
                continue
            attrs = prim["attributes"]
            pos = mp.accessor(js, binary, attrs["POSITION"])
            nor = mp.accessor(js, binary, attrs["NORMAL"]) if "NORMAL" in attrs else None
            uv = mp.accessor(js, binary, attrs["TEXCOORD_0"]) if "TEXCOORD_0" in attrs else None
            idx = mp.accessor(js, binary, prim["indices"]) if "indices" in prim else None
            if idx is None:
                idx = [(i,) for i in range(len(pos))]
            v = []
            for i, p in enumerate(pos):
                wp = mp.xform(world, p)
                n = mp.xform_dir(world, nor[i]) if nor else (0.0, 1.0, 0.0)
                n = mp.norm(n)
                t = uv[i] if uv else (0.0, 0.0)
                v.append((wp[0], wp[1], wp[2], n[0], n[1], n[2], t[0], t[1]))
            prims.append({"verts": v,
                          "inds": [int(a[0]) for a in idx],
                          "material": (dirpath, prim.get("material", 0)),
                          "tri": len(idx) // 3})
    return prims


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("placement", help="placements JSON of one cell")
    ap.add_argument("--models", required=True, help="root with exported model dirs")
    ap.add_argument("-o", "--out", required=True, help="output base path")
    ap.add_argument("--members", default=".*", help="regex on member name to include")
    ap.add_argument("--exclude", default=None, help="regex on member name to skip")
    ap.add_argument("--cap", type=int, default=512)
    ap.add_argument("--block", type=int, default=6)
    ap.add_argument("--quality", default="medium")
    ap.add_argument("--mips", type=int, default=1)
    ap.add_argument("--no-normal", action="store_true")
    ap.add_argument("--max-tris", type=int, default=4000000)
    ap.add_argument("--limit", type=int, default=0, help="stop after N instances")
    args = ap.parse_args()

    cell = json.load(open(args.placement, encoding="utf-8"))
    ents = cell.get("entities") or []
    if not ents:
        raise SystemExit("no entities in " + args.placement)

    models = load_models(args.models)
    inc = re.compile(args.members)
    exc = re.compile(args.exclude) if args.exclude else None

    # glTF material key -> global material index
    mat_index = {}
    materials = []
    layer_of_image = {}
    layers = []
    layer_uv = []
    glbs = {}            # model dir -> (js, binary, mj)
    prim_cache = {}      # (dir, member) -> [prims]
    member_tris = collections.Counter()
    member_count = collections.Counter()

    def glb_for(dirpath, mj):
        if dirpath not in glbs:
            js, binary = mp.read_glb(os.path.join(dirpath, "model.glb"))
            glbs[dirpath] = (js, binary, mj)
        return glbs[dirpath]

    def layer_for(dirpath, js, binary, tex_index):
        if tex_index is None:
            return NO_LAYER
        img_path = mp.source_image(js, binary, tex_index, dirpath)
        if not img_path or not os.path.isfile(img_path):
            return NO_LAYER
        img_path = os.path.abspath(img_path)
        if img_path in layer_of_image:
            return layer_of_image[img_path]
        s, payloads, uv = mp.encode_layer(img_path, args.cap, args.block,
                                          args.quality, args.mips)
        idx = 1 + len(layers)
        layer_of_image[img_path] = idx
        layers.append(payloads)
        layer_uv.append(uv)
        print("  tex %-46s layer %2d  %dx%d" %
              (os.path.basename(img_path), idx, s, s))
        return idx

    def material_for(dirpath, js, binary, mi):
        key = (dirpath, mi)
        if key in mat_index:
            return mat_index[key]
        gm = js.get("materials", [])
        m = gm[mi] if mi < len(gm) else {}
        pbr = m.get("pbrMetallicRoughness", {})
        fac = pbr.get("baseColorFactor", [1, 1, 1, 1])
        metal = float(pbr.get("metallicFactor", 0.0))
        rough = float(pbr.get("roughnessFactor", 0.8))
        emis = m.get("emissiveFactor", [0, 0, 0])
        emis_s = max(float(x) for x in emis) if emis else 0.0
        la = layer_for(dirpath, js, binary,
                       pbr.get("baseColorTexture", {}).get("index"))
        ln = NO_LAYER if args.no_normal else layer_for(
            dirpath, js, binary, m.get("normalTexture", {}).get("index"))
        uv = layer_uv[la - 1] if la != NO_LAYER else (1.0, 1.0)
        gi = len(materials)
        materials.append({
            "name": m.get("name", "mat%d" % gi),
            "albedo": [float(x) for x in fac],
            "params": [metal, rough, emis_s, 0.0],
            "albedoLayer": la,
            "normalLayer": ln,
            "uvScale": [uv[0], uv[1]],
            "source": os.path.basename(dirpath),
        })
        mat_index[key] = gi
        return gi

    verts = []
    inds = []
    by_mat = {}
    placed = 0
    total_tris = 0

    for e in ents:
        if args.limit and placed >= args.limit:
            break
        mid = e.get("model_id")
        if not mid:
            continue
        did, _, member = mid.partition("#")
        member = member or None
        label = member or "*"
        if member is not None and not inc.search(member):
            continue
        if exc is not None and exc.search(label):
            continue
        cand = models.get(did)
        if not cand:
            continue
        dirpath, mj = cand[0]
        js, binary, mj = glb_for(dirpath, mj)
        key = (dirpath, member)
        if key not in prim_cache:
            prim_cache[key] = local_prims(dirpath, mj, js, binary, member)
        prims = prim_cache[key]
        if not prims:
            continue

        inst = e.get("gltf") or {}
        m = mp.node_matrix(inst)
        for pr in prims:
            gi = material_for(pr["material"][0], js, binary, pr["material"][1])
            base = len(verts)
            for p in pr["verts"]:
                wp = mp.xform(m, p[:3])
                n = mp.norm(mp.xform_dir(m, p[3:6]))
                verts.append((wp[0], wp[1], wp[2], n[0], n[1], n[2], p[6], p[7]))
            by_mat.setdefault(gi, []).extend(i + base for i in pr["inds"])
        placed += 1
        total_tris += sum(p["tri"] for p in prims)
        member_tris[label] += sum(p["tri"] for p in prims)
        member_count[label] += 1

        if total_tris > args.max_tris:
            raise SystemExit("triangle budget exceeded at %d tris (%d instances); "
                             "narrow --members" % (total_tris, placed))

    if not verts or not by_mat:
        raise SystemExit("nothing placed: check --models ids and --members regex")

    draws = []
    for gi in sorted(by_mat):
        tri = by_mat[gi]
        if not tri:
            continue
        draws.append({"firstIndex": len(inds), "indexCount": len(tri),
                      "materialIndex": gi})
        inds.extend(tri)

    mn = [1e30] * 3
    mx = [-1e30] * 3
    for v in verts:
        for k in range(3):
            mn[k] = min(mn[k], v[k])
            mx[k] = max(mx[k], v[k])

    # white base layer
    white = Image.new("RGBA", (args.cap, args.cap), (255, 255, 255, 255))
    fd, tmp = tempfile.mkstemp(suffix=".astc")
    os.close(fd)
    _w, _h, _n, _dt, wp = encode(white, args.block, "fast", "-cl", tmp, 1)
    os.unlink(tmp)

    mip_count = max(len(p) for p in layers) if layers else 1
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
        "placement": os.path.abspath(args.placement),
        "cell": cell.get("id"),
        "instances": placed,
        "skipped_instances": len(ents) - placed,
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
        "members": {k: {"instances": member_count[k], "tris": member_tris[k],
                        "total_tris": member_count[k] * member_tris[k]}
                    for k in member_tris},
        "material_list": materials,
    }
    with open(args.out + ".json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)

    print("wrote %s (%.1f MB) and %s (%.1f MB): %d verts, %d tris, %d mats, "
          "%d draws, %d instances" %
          (p0m, os.path.getsize(p0m) / 1e6, p0a, os.path.getsize(p0a) / 1e6,
           len(verts), len(inds) // 3, len(materials), len(draws), placed))
    print("bbox min %s max %s" % ([round(x, 1) for x in mn],
                                   [round(x, 1) for x in mx]))


if __name__ == "__main__":
    main()
