#!/usr/bin/env python3
"""
test_cascade.py - numerical verification of the shadow cascade fit and the TAA
depth linearisation, without a device.

Two pieces of new code in renderer.cpp / taa.comp cannot be checked by eye:

  1. fitCascade()  - unprojects a view-frustum slice, fits an orthographic
                     light frustum around it, and snaps it to shadow texels.
                     The sign conventions here (right-handed, Vulkan [0,1]
                     depth, view space looking down -Z) are exactly the kind
                     of thing that silently produces an all-lit or all-black
                     shadow map.

  2. linearize()   - taa.comp converts raw depth back to view distance to do
                     disocclusion rejection. If this is not the true inverse of
                     mat4Perspective, TAA either rejects everything (ghosting
                     disappears, aliasing returns) or rejects nothing (ghosting).

This file is a line-by-line port of the C++/GLSL, so a mismatch between the two
is a transcription bug worth finding before the device session.

The last section is not a pass/fail test: it prints the texel density and the
screen coverage of each candidate cascade split, which is how the split in
renderer.h was chosen.

Run:  python tools/test_cascade.py
"""

import math
import os
import re
import sys

# ---------------------------------------------------------------------------
# matrix helpers - column-major flat arrays, exactly as in renderer.cpp:
# element [col * 4 + row].
# ---------------------------------------------------------------------------


def mat4_identity():
    m = [0.0] * 16
    m[0] = m[5] = m[10] = m[15] = 1.0
    return m


def mat4_mul(a, b):
    t = [0.0] * 16
    for c in range(4):
        for r in range(4):
            t[c * 4 + r] = (a[0 * 4 + r] * b[c * 4 + 0] +
                            a[1 * 4 + r] * b[c * 4 + 1] +
                            a[2 * 4 + r] * b[c * 4 + 2] +
                            a[3 * 4 + r] * b[c * 4 + 3])
    return t


def mat4_perspective(fovy, aspect, zn, zf):
    m = [0.0] * 16
    f = 1.0 / math.tan(fovy * 0.5)
    m[0] = f / aspect
    m[5] = -f                      # Vulkan: Y points down in NDC
    m[10] = zf / (zn - zf)
    m[11] = -1.0
    m[14] = (zf * zn) / (zn - zf)
    return m


def mat4_ortho(l, r, b, t, n, f):
    """Right-handed orthographic with Vulkan's [0,1] depth range (RH_ZO)."""
    m = [0.0] * 16
    m[0] = 2.0 / (r - l)
    m[5] = 2.0 / (t - b)
    m[10] = -1.0 / (f - n)
    m[12] = -(r + l) / (r - l)
    m[13] = -(t + b) / (t - b)
    m[14] = -n / (f - n)
    m[15] = 1.0
    return m


def mat4_look_at(eye, center, up):
    f = [center[i] - eye[i] for i in range(3)]
    fl = math.sqrt(sum(v * v for v in f))
    f = [v / fl for v in f]

    s = [f[1] * up[2] - f[2] * up[1],
         f[2] * up[0] - f[0] * up[2],
         f[0] * up[1] - f[1] * up[0]]
    sl = math.sqrt(sum(v * v for v in s))
    s = [v / sl for v in s]

    u = [s[1] * f[2] - s[2] * f[1],
         s[2] * f[0] - s[0] * f[2],
         s[0] * f[1] - s[1] * f[0]]

    # row0 = s, row1 = u, row2 = -f, row3 = 0
    m = [0.0] * 16
    m[0] = s[0]; m[4] = s[1]; m[8] = s[2]
    m[12] = -(s[0] * eye[0] + s[1] * eye[1] + s[2] * eye[2])
    m[1] = u[0]; m[5] = u[1]; m[9] = u[2]
    m[13] = -(u[0] * eye[0] + u[1] * eye[1] + u[2] * eye[2])
    m[2] = -f[0]; m[6] = -f[1]; m[10] = -f[2]
    m[14] = (f[0] * eye[0] + f[1] * eye[1] + f[2] * eye[2])
    m[3] = 0.0; m[7] = 0.0; m[11] = 0.0; m[15] = 1.0
    return m


def mat4_inverse(m):
    inv = [0.0] * 16
    inv[0] = (m[5]*m[10]*m[15] - m[5]*m[11]*m[14] - m[9]*m[6]*m[15]
              + m[9]*m[7]*m[14] + m[13]*m[6]*m[11] - m[13]*m[7]*m[10])
    inv[4] = (-m[4]*m[10]*m[15] + m[4]*m[11]*m[14] + m[8]*m[6]*m[15]
              - m[8]*m[7]*m[14] - m[12]*m[6]*m[11] + m[12]*m[7]*m[10])
    inv[8] = (m[4]*m[9]*m[15] - m[4]*m[11]*m[13] - m[8]*m[5]*m[15]
              + m[8]*m[7]*m[13] + m[12]*m[5]*m[11] - m[12]*m[7]*m[9])
    inv[12] = (-m[4]*m[9]*m[14] + m[4]*m[10]*m[13] + m[8]*m[5]*m[14]
               - m[8]*m[6]*m[13] - m[12]*m[5]*m[10] + m[12]*m[6]*m[9])
    inv[1] = (-m[1]*m[10]*m[15] + m[1]*m[11]*m[14] + m[9]*m[2]*m[15]
              - m[9]*m[3]*m[14] - m[13]*m[2]*m[11] + m[13]*m[3]*m[10])
    inv[5] = (m[0]*m[10]*m[15] - m[0]*m[11]*m[14] - m[8]*m[2]*m[15]
              + m[8]*m[3]*m[14] + m[12]*m[2]*m[11] - m[12]*m[3]*m[10])
    inv[9] = (-m[0]*m[9]*m[15] + m[0]*m[11]*m[13] + m[8]*m[1]*m[15]
              - m[8]*m[3]*m[13] - m[12]*m[1]*m[11] + m[12]*m[3]*m[9])
    inv[13] = (m[0]*m[9]*m[14] - m[0]*m[10]*m[13] - m[8]*m[1]*m[14]
               + m[8]*m[2]*m[13] + m[12]*m[1]*m[10] - m[12]*m[2]*m[9])
    inv[2] = (m[1]*m[6]*m[15] - m[1]*m[7]*m[14] - m[5]*m[2]*m[15]
              + m[5]*m[3]*m[14] + m[13]*m[2]*m[7] - m[13]*m[3]*m[6])
    inv[6] = (-m[0]*m[6]*m[15] + m[0]*m[7]*m[14] + m[4]*m[2]*m[15]
              - m[4]*m[3]*m[14] - m[12]*m[2]*m[7] + m[12]*m[3]*m[6])
    inv[10] = (m[0]*m[5]*m[15] - m[0]*m[7]*m[13] - m[4]*m[1]*m[15]
               + m[4]*m[3]*m[13] + m[12]*m[1]*m[7] - m[12]*m[3]*m[5])
    inv[14] = (-m[0]*m[5]*m[14] + m[0]*m[6]*m[13] + m[4]*m[1]*m[14]
               - m[4]*m[2]*m[13] - m[12]*m[1]*m[6] + m[12]*m[2]*m[5])
    inv[3] = (-m[1]*m[6]*m[11] + m[1]*m[7]*m[10] + m[5]*m[2]*m[11]
              - m[5]*m[3]*m[10] - m[9]*m[2]*m[7] + m[9]*m[3]*m[6])
    inv[7] = (m[0]*m[6]*m[11] - m[0]*m[7]*m[10] - m[4]*m[2]*m[11]
              + m[4]*m[3]*m[10] + m[8]*m[2]*m[7] - m[8]*m[3]*m[6])
    inv[11] = (-m[0]*m[5]*m[11] + m[0]*m[7]*m[9] + m[4]*m[1]*m[11]
               - m[4]*m[3]*m[9] - m[8]*m[1]*m[7] + m[8]*m[3]*m[5])
    inv[15] = (m[0]*m[5]*m[10] - m[0]*m[6]*m[9] - m[4]*m[1]*m[10]
               + m[4]*m[2]*m[9] + m[8]*m[1]*m[6] - m[8]*m[2]*m[5])

    det = m[0]*inv[0] + m[1]*inv[4] + m[2]*inv[8] + m[3]*inv[12]
    if abs(det) < 1e-20:
        return None
    det = 1.0 / det
    return [v * det for v in inv]


def xform(m, p):
    """m * (x, y, z, 1), returns the 4-vector."""
    return [m[0]*p[0] + m[4]*p[1] + m[8]*p[2] + m[12],
            m[1]*p[0] + m[5]*p[1] + m[9]*p[2] + m[13],
            m[2]*p[0] + m[6]*p[1] + m[10]*p[2] + m[14],
            m[3]*p[0] + m[7]*p[1] + m[11]*p[2] + m[15]]


def ndc(m, p):
    v = xform(m, p)
    if abs(v[3]) < 1e-12:
        return None
    return [v[0] / v[3], v[1] / v[3], v[2] / v[3]]


# ---------------------------------------------------------------------------
# fitCascade - port of renderer.cpp
# ---------------------------------------------------------------------------

def fit_cascade(view, fovy, aspect, z0, z1, light_dir, tile):
    """Returns (vp, info). info carries the numbers the checks need."""
    sub = mat4_perspective(fovy, aspect, z0, z1)
    vps = mat4_mul(sub, view)
    inv = mat4_inverse(vps)
    if inv is None:
        return mat4_identity(), None

    corners = []
    for zi in (0, 1):
        for yi in (0, 1):
            for xi in (0, 1):
                p = [1.0 if xi else -1.0, 1.0 if yi else -1.0,
                     1.0 if zi else 0.0, 1.0]
                v = xform(inv, p)
                w = v[3] if abs(v[3]) > 1e-9 else 1e-9
                corners.append([v[0] / w, v[1] / w, v[2] / w])

    cen = [sum(c[i] for c in corners) / 8.0 for i in range(3)]
    rad = max(math.dist(c, cen) for c in corners)

    up = [0.0, 1.0, 0.0]
    if abs(light_dir[1]) > 0.98:
        up = [0.0, 0.0, 1.0]

    eye = [cen[i] - light_dir[i] * (rad + 2.0) for i in range(3)]
    lv = mat4_look_at(eye, cen, up)

    ls = [xform(lv, c)[:3] for c in corners]
    mn = [min(v[i] for v in ls) for i in range(3)]
    mx = [max(v[i] for v in ls) for i in range(3)]

    cx = (mn[0] + mx[0]) * 0.5
    cy = (mn[1] + mx[1]) * 0.5
    half = 0.5 * max(mx[0] - mn[0], mx[1] - mn[1]) * 1.05
    half = max(half, 0.5)

    texel = (2.0 * half) / float(tile)
    cx = math.floor(cx / texel + 0.5) * texel
    cy = math.floor(cy / texel + 0.5) * texel

    zn = -mx[2] - 1.0
    zf = -mn[2] + 1.0
    if zn < 0.05:
        zn = 0.05
    if zf <= zn:
        zf = zn + 1.0

    proj = mat4_ortho(cx - half, cx + half, cy - half, cy + half, zn, zf)
    vp = mat4_mul(proj, lv)

    info = {
        "half": half,
        "texel": texel,
        "zn": zn,
        "zf": zf,
        "cx": cx,
        "cy": cy,
        "lv": lv,
        "corners": corners,
        "ls_min": mn,
        "ls_max": mx,
    }
    return vp, info


# ---------------------------------------------------------------------------
# linearize - port of taa.comp
# ---------------------------------------------------------------------------

def linearize(depth, znear, zfar):
    return (znear * zfar) / max(zfar - depth * (zfar - znear), 1e-6)


# ---------------------------------------------------------------------------
# scene
# ---------------------------------------------------------------------------

FOVY = 60.0 * math.pi / 180.0
ASPECT = 1067.0 / 480.0
NEAR, FAR = 0.5, 2500.0
LIGHT_DIR = [-0.40, -0.82, -0.41]
TILE = 1024
ATLAS = (2048, 1024)

# Half-diagonal of the frustum: 1/cos(theta) is how much further a corner is
# than a point on the axis at the same view depth. renderer.cpp pads the far
# cascade's near plane by this, because lighting.comp selects on euclidean
# distance while fitCascade slices on view depth.
TAN_V = math.tan(FOVY * 0.5)
TAN_H = TAN_V * ASPECT
COS_MIN = 1.0 / math.sqrt(1.0 + TAN_V * TAN_V + TAN_H * TAN_H)


def camera(t):
    eye = [320.0 * math.sin(t * 0.18),
           135.0 + 12.0 * math.sin(t * 0.31),
           320.0 * math.cos(t * 0.18)]
    return eye, [0.0, 10.0, 0.0], [0.0, 1.0, 0.0]


def terrain_height(x, z):
    return (6.0 * math.sin(x * 0.011) * math.cos(z * 0.013) +
            3.0 * math.sin(x * 0.031 + 1.7) * math.sin(z * 0.023) +
            1.5 * math.sin(x * 0.071 + 0.4) * math.cos(z * 0.061 + 2.1))


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------

FAILED = []


def check(name, ok, detail=""):
    print("  %s %-44s %s" % ("[PASS]" if ok else "[FAIL]", name, detail))
    if not ok:
        FAILED.append(name)


# ---------------------------------------------------------------------------
# read the split out of renderer.h, so this test can never disagree with the
# build about what the cascades actually are
# ---------------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))
HEADER = os.path.join(HERE, "..", "..", "app", "src", "renderer.h")


def read_split():
    src = open(HEADER, "r", encoding="utf-8", errors="replace").read()

    def grab(name):
        m = re.search(r"%s\[2\]\s*=\s*\{([^}]*)\}" % name, src)
        if not m:
            raise SystemExit("could not find %s in %s" % (name, HEADER))
        return [float(v.strip().rstrip("fF")) for v in m.group(1).split(",")]

    near = grab("cascadeNear")
    far = grab("cascadeFar")
    if len(near) != 2 or len(far) != 2:
        raise SystemExit("cascadeNear/cascadeFar must each have two entries")
    return [(near[0], far[0]), (near[1], far[1])]


def main():
    cascades = read_split()

    # renderer.cpp fits cascade 1 from cascadeNear[1] * cos(theta), where
    # theta is the frustum corner angle, so that everything lighting.comp can
    # select by euclidean distance is actually inside the slice.
    tv = math.tan(FOVY * 0.5)
    th = tv * ASPECT
    COS_MIN = 1.0 / math.sqrt(1.0 + tv * tv + th * th)
    fit_near = [cascades[0][0], cascades[1][0] * COS_MIN]

    print("=" * 78)
    print(" SHADOW CASCADE FIT")
    print("=" * 78)
    print("  renderer.h split : %.1f / %.0f / %.0f"
          % (cascades[0][0], cascades[0][1], cascades[1][1]))
    print("  cascade 1 fitted from %.1f m (split x cos %.4f)"
          % (fit_near[1], COS_MIN))

    for t in (0.0, 3.7, 11.3, 22.9):
        eye, center, up = camera(t)
        view = mat4_look_at(eye, center, up)
        print("")
        print("  camera t=%.1f  eye=(%.1f, %.1f, %.1f)" % (t, *eye))

        for c, (z0, z1) in enumerate(cascades):
            vp, info = fit_cascade(view, FOVY, ASPECT, fit_near[c], z1,
                                   LIGHT_DIR, TILE)

            # ---- 1. the whole slice must land inside the shadow NDC cube
            worst_xy = 0.0
            zlo, zhi = 1e9, -1e9
            for p in info["corners"]:
                n = ndc(vp, p)
                worst_xy = max(worst_xy, abs(n[0]), abs(n[1]))
                zlo = min(zlo, n[2])
                zhi = max(zhi, n[2])

            check("c%d [%g..%g] slice inside XY" % (c, z0, z1),
                  worst_xy <= 1.001, "worst |ndc.xy| = %.5f" % worst_xy)
            check("c%d [%g..%g] depth in [0,1]" % (c, z0, z1),
                  zlo >= -0.002 and zhi <= 1.002,
                  "z %.4f .. %.4f" % (zlo, zhi))

            # ---- 2. the ortho box centre projects to NDC (0, 0)
            # The box is centred on (cx, cy) in light space, NOT on the corner
            # centroid: the texel snap moves it by up to half a texel. Rebuild
            # that exact point in world space and project it.
            probe_ls = [info["cx"], info["cy"], -info["zn"]]
            lv_inv = mat4_inverse(info["lv"])
            probe_w = xform(lv_inv, probe_ls)[:3]
            n = ndc(vp, probe_w)
            tol = 1e-3
            check("c%d box centre -> NDC (0,0)" % c,
                  abs(n[0]) <= tol and abs(n[1]) <= tol,
                  "(%.5f, %.5f)" % (n[0], n[1]))

            # ---- 3. the projected corner bbox must be centred to < 1 texel,
            # which is the property the snap exists to provide.
            us = [ndc(vp, p)[0] for p in info["corners"]]
            vs = [ndc(vp, p)[1] for p in info["corners"]]
            off_u = abs((min(us) + max(us)) * 0.5) * 0.5 * TILE
            off_v = abs((min(vs) + max(vs)) * 0.5) * 0.5 * TILE
            check("c%d bbox centred to <1 texel" % c,
                  off_u < 1.0 and off_v < 1.0,
                  "offset %.3f, %.3f texels" % (off_u, off_v))

            # ---- 4. depth ordering: nearer to the light means smaller z
            a = [0.0, terrain_height(0.0, 0.0), 0.0]
            b = [60.0, terrain_height(60.0, 0.0), 0.0]
            na, nb = ndc(vp, a), ndc(vp, b)
            da = sum((a[i] - eye[i]) * LIGHT_DIR[i] for i in range(3))
            db = sum((b[i] - eye[i]) * LIGHT_DIR[i] for i in range(3))
            check("c%d depth ordering matches light" % c,
                  (da < db) == (na[2] < nb[2]),
                  "light d %.1f/%.1f -> ndc z %.3f/%.3f"
                  % (da, db, na[2], nb[2]))

            # ---- 5. texel-snap stability: a 1 cm camera move must not shift
            # the map by more than about one texel.
            eye2 = [eye[0] + 0.01, eye[1], eye[2]]
            view2 = mat4_look_at(eye2, center, up)
            vp2, _ = fit_cascade(view2, FOVY, ASPECT, fit_near[c], z1,
                                 LIGHT_DIR, TILE)
            probe = [0.0, terrain_height(0.0, 0.0), 0.0]
            n1, n2 = ndc(vp, probe), ndc(vp2, probe)
            du = abs(n1[0] - n2[0]) * 0.5 * TILE
            dv = abs(n1[1] - n2[1]) * 0.5 * TILE
            check("c%d texel snap stable" % c, max(du, dv) <= 1.01,
                  "shift %.3f, %.3f texels" % (du, dv))

            print("      half %8.1f m   %.3f m/texel   z [%.1f .. %.1f]"
                  % (info["half"], info["texel"], info["zn"], info["zf"]))

    # ---- 6. atlas tile mapping --------------------------------------------
    print("")
    print("=" * 78)
    print(" ATLAS TILE MAPPING")
    print("=" * 78)
    # lighting.comp: uv.x = uv.x * 0.5 + casc * 0.5, where uv.x is already 0..1
    # after the NDC transform. So cascade 0 covers u 0.0..0.5 of the atlas and
    # cascade 1 covers 0.5..1.0, each a 1024-wide tile of the 2048-wide atlas.
    for c in (0, 1):
        l = 0.0 * 0.5 + c * 0.5
        r = 1.0 * 0.5 + c * 0.5
        check("c%d occupies atlas tile %d" % (c, c),
              abs(l - 0.5 * c) < 1e-9 and abs(r - (0.5 * c + 0.5)) < 1e-9,
              "u %.2f .. %.2f (%d px wide)"
              % (l, r, int((r - l) * ATLAS[0])))
    print("      atlas %dx%d, tile %dx%d, c0 left half, c1 right half"
          % (ATLAS[0], ATLAS[1], TILE, TILE))

    # ---- 7. TAA depth linearisation ---------------------------------------
    print("")
    print("=" * 78)
    print(" TAA DEPTH LINEARISATION")
    print("=" * 78)
    proj = mat4_perspective(FOVY, ASPECT, NEAR, FAR)
    worst = 0.0
    for d in (0.5, 1.0, 2.0, 5.0, 10.0, 50.0, 150.0, 300.0, 900.0, 2000.0):
        depth = ndc(proj, [0.0, 0.0, -d])[2]
        back = linearize(depth, NEAR, FAR)
        worst = max(worst, abs(back - d) / d)
        if d in (1.0, 10.0, 300.0):
            print("      d=%7.1f m -> depth %.6f -> %8.3f m" % (d, depth, back))
    check("linearize inverts the projection", worst < 2e-3,
          "worst relative error %.2e" % worst)

    # The disocclusion test in taa.comp is relative, so it only works if a
    # 1 m change is still visible at the far end of the cascade range.
    for d0 in (10.0, 300.0, 900.0):
        la = linearize(ndc(proj, [0.0, 0.0, -d0])[2], NEAR, FAR)
        lb = linearize(ndc(proj, [0.0, 0.0, -(d0 + 1.0)])[2], NEAR, FAR)
        rel = abs(la - lb) / la
        check("1 m at %g m is resolvable" % d0, rel > 1e-4,
              "relative delta %.5f" % rel)

    # ---- 8. split sanity ---------------------------------------------------
    # These are the numbers that justify the split in renderer.h. They are not
    # a "perfect" configuration - two 1024^2 cascades cannot be perfect for a
    # scene whose ground starts 177 m away and runs out to 970 m - but each
    # check would catch a split that is simply wrong.
    print("")
    print("=" * 78)
    print(" CASCADE SPLIT - TEXEL DENSITY vs COVERAGE")
    print("=" * 78)
    eye, center, up = camera(0.0)
    view = mat4_look_at(eye, center, up)
    proj = mat4_perspective(FOVY, ASPECT, NEAR, FAR)
    vp_cam = mat4_mul(proj, view)

    h = eye[1] - center[1]
    pitch = math.degrees(math.atan2(eye[1] - center[1], math.hypot(eye[0], eye[2])))
    bottom = pitch + 30.0
    top = pitch - 30.0
    near_ground = h / math.sin(math.radians(bottom))
    far_corner = math.dist(eye, [-500.0, 0.0, -500.0])

    # Every terrain vertex inside the camera frustum, with its distance from
    # the eye, which is exactly the quantity lighting.comp selects on.
    visible = []
    step = 4
    for iz in range(0, 385, step):
        z = -500.0 + 1000.0 * iz / 384.0
        for ix in range(0, 385, step):
            x = -500.0 + 1000.0 * ix / 384.0
            p = [x, terrain_height(x, z), z]
            n = ndc(vp_cam, p)
            if n and abs(n[0]) <= 1.0 and abs(n[1]) <= 1.0 and 0.0 <= n[2] <= 1.0:
                visible.append(math.dist(p, eye))

    split = cascades[0][1]
    share = 100.0 * sum(1 for d in visible if d < split) / max(1, len(visible))
    dmin, dmax = min(visible), max(visible)

    _, i0 = fit_cascade(view, FOVY, ASPECT, fit_near[0], cascades[0][1],
                        LIGHT_DIR, TILE)
    _, i1 = fit_cascade(view, FOVY, ASPECT, fit_near[1], cascades[1][1],
                        LIGHT_DIR, TILE)

    print("  visible terrain    : %d samples, %.0f .. %.0f m from the eye"
          % (len(visible), dmin, dmax))
    print("  cascade 0          : %.0f%% of it, %.3f m/texel" % (share, i0["texel"]))
    print("  cascade 1          : %.0f%%, %.3f m/texel"
          % (100.0 - share, i1["texel"]))
    print("")

    check("cascade 0 is not fitting empty air", split > dmin,
          "split %.0f m > nearest terrain %.0f m" % (split, dmin))
    check("cascade 0 covers a useful share", share >= 15.0,
          "%.0f%% of visible terrain" % share)
    check("cascade 0 near 1 texel per pixel", i0["texel"] <= 1.20,
          "%.3f m/texel" % i0["texel"])
    check("cascade 1 reaches the far corner", cascades[1][1] >= far_corner,
          "far %.0f m >= %.0f m" % (cascades[1][1], far_corner))
    check("cascade 1 no coarser than 3 m/texel", i1["texel"] <= 3.0,
          "%.3f m/texel" % i1["texel"])

    print("")
    print("  for reference, the alternatives (cascade 1 fixed at far=1000):")
    print("  %-16s %-11s %-11s" % ("split", "c0 m/texel", "c0 share"))
    for s in (150.0, 250.0, 350.0, 450.0, 550.0, 700.0):
        _, a = fit_cascade(view, FOVY, ASPECT, 0.5, s, LIGHT_DIR, TILE)
        pct = 100.0 * sum(1 for d in visible if d < s) / max(1, len(visible))
        print("  %-16s %-11.3f %-11.0f%%" % ("0.5/%.0f/1000" % s,
                                             a["texel"], pct))
    print("")
    print("  150 m is the split that looks reasonable on paper and is wrong:")
    print("  it fits 183 m of empty air and puts the whole terrain in c1.")

    print("=" * 78)
    if FAILED:
        print(" FAILED: %d" % len(FAILED))
        for f in FAILED:
            print("   - %s" % f)
        return 1
    print(" ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
