#!/usr/bin/env python3
"""HairDeck neck-card removal and refusal under head motion (Owner decision 2026-12-10, FIT hair 20).

Usage: ./.venv/bin/python scripts/smoke_hairdeck_neck_cards.py

No world, no server, no hub, no files on disk outside a throwaway storage dir (``paths.init``): every mesh (head + neck
+ torso, proxy sphere, hair cards) is built here from closed spheres and cylinders.

Synthetic rigged body (one skinned primitive, inverseBindMatrices on every joint):
  Joints:
    mixamorig:Hips   (0.00, 1.00, 0.00)
    mixamorig:Spine2 (0.00, 1.30, 0.00)
    mixamorig:Neck   (0.00, 1.42, 0.00)
    mixamorig:Head   (0.00, 1.50, 0.00)
  Closed submeshes:
    - Head UV sphere: centre (0, 1.60, 0), radius R_head = 0.100 m, Head weight = 1.0
    - Chin UV sphere: centre (0, 1.47, 0.055), radius R_chin = 0.020 m, Head weight = 1.0
        -> chin = 1.47 - 0.020 = 1.450 m
        -> crown = 1.60 + 0.100 = 1.700 m
        -> cranium threshold = 1.450 + 0.60 * (1.700 - 1.450) = 1.600 m (equator of the head sphere -> exact ICP)
        -> ear_y = 1.450 + 0.25 * (1.700 - 1.450) = 1.5125 m
    - Neck cylinder (capped): radius r_neck = 0.035 m, y = 1.34 .. 1.52 m, Neck weight = 1.0
    - Torso cylinder (capped): radius r_torso = 0.110 m, y = 1.00 .. 1.35 m, Hips (y <= 1.15) / Spine2 (y > 1.15)
        -> shoulder_top_height = 1.350 m < ear_y = 1.5125 m
  Head proxy: UV sphere of radius 0.050 m at (0, 0.40, 0); HairDeck -> body similarity S = 2.0, T = (0, 0.80, 0).

Hand derivation:
  1. Throat card: root 6 cm below and 4 cm in front of the Head joint (0, 1.50, 0), hanging straight down 3 cm:
       root = Head + (0, -0.060, +0.040) = (0.000, 1.440, +0.040), tip = (0.000, 1.410, +0.040).
     At rest (pitch = 0, yaw = 0):
       y = 1.410 .. 1.440 < chin = 1.450 m (above torso top 1.350 m); radial distance from the neck axis r_xz = 0.040 m
       = 40.0 mm > r_neck = 35.0 mm (+5.0 mm outside > CARD_CLEAR_M = 4.0 mm; distance to chin sphere centre
       sqrt(0.03^2 + 0.015^2) = 33.54 mm > 20 + 4 = 24 mm), so neither push-out nor drape moves its pinned root and
       nothing is inside the body at rest.
     Under forward pitch +theta about +x through Head = (0, 1.50, 0) (front +z moves down, below-head -y swings back):
       D_root = (0, -0.060, +0.040), polar radius rho = sqrt(0.06^2 + 0.04^2) = sqrt(0.0052) = 0.0721110 m,
       angle ahead of -y: alpha = atan2(0.04, 0.06) = 33.69007 deg.
       y(theta) = 1.50 - 0.06 cos(theta) - 0.04 sin(theta) = 1.50 - rho cos(alpha - theta)
       z(theta) = -0.06 sin(theta) + 0.04 cos(theta)       = rho sin(alpha - theta)
       - Enters the r_neck = 0.035 m neck cylinder when z(theta_enter) = 0.035:
           sin(alpha - theta_enter) = 0.035 / sqrt(0.0052) = 0.4853627 -> alpha - theta_enter = 29.03628 deg
           theta_enter = 33.69007 - 29.03628 = 4.6538 deg (~4.65 deg), at y = 1.50 - sqrt(0.0052 - 0.035^2) = 1.43695 m.
       - Crosses NECK_INSIDE_MM = 3.0 mm inside (z = 0.035 - 0.003 = 0.032 m) when:
           sin(alpha - theta_3mm) = 0.032 / sqrt(0.0052) = 0.4437602 -> alpha - theta_3mm = 26.34420 deg
           theta_3mm = 33.69007 - 26.34420 = 7.3459 deg (~7.35 deg).
       - At theta = +NECK_PITCH_DEG = +30 deg (yaw = 0):
           y(30 deg) = 1.50 - 0.06 * (sqrt(3)/2) - 0.04 * 0.5 = 1.50 - 0.0519615 - 0.0200000 = 1.42804 m < chin 1.450 m
           z(30 deg) = -0.06 * 0.5 + 0.04 * (sqrt(3)/2)       = -0.0300000 + 0.0346410 = +0.004641 m (4.64 mm)
           depth inside neck cylinder = 35.0 - 4.641 = 30.36 mm >> NECK_INSIDE_MM = 3.0 mm -> REMOVED.
       - At diagonal poses (pitch = +30 deg, yaw = +-45 deg):
           y = 1.42804 m < chin, (x, z) = (+-0.003282, +0.003282) m, r_xz = 4.641 mm (30.36 mm inside).

  2. Back-scalp card: rooted on the cranium at the back (az = 180 deg, polar 25 -> 85 deg on radius R_hair = 0.111 m
     around (0, 1.60, 0), 11 mm > CARD_CLEAR_M + LAYER_BAND_M = 10 mm outside R_head = 0.100 m, plus a draped tail
     behind the neck down to y = 1.40 m):
       root = (0, 1.60 + 0.111 cos 25 deg, -0.111 sin 25 deg) = (0, 1.70060, -0.04691) m > ear_y = 1.5125 m.
       Lowest Head-carried point sits at y >= ear_y = 1.5125 m, z <= -sqrt(0.111^2 - 0.0875^2) = -0.06830 m
       (D = (0, +0.0125, -0.06830) from Head). Under pitch = -30 deg (looking up, back of head goes down):
         y' = 1.50 + 0.0125 cos 30 deg - 0.06830 sin 30 deg = 1.47668 m > chin = 1.450 m (and |z'| = 65.4 mm >> 35 mm);
       under pitch = +30 deg: y' = 1.54498 m >> chin -> KEPT.

  3. Gate NECK_REMOVE_MAX_SHARE = 0.15:
     - 8 back/side scalp cards + 0 throat cards (0 / 8 = 0.00 <= 0.15) -> ok, neck_cards_removed = 0, neck_cards = [].
     - 9 back/side scalp cards + 1 throat card  (1 / 10 = 0.10 <= 0.15) -> ok, neck_cards_removed = 1, neck_cards = [9],
       9 cards left in the fitted hair mesh, no vertex left in front of the throat below chin.
     - 4 back/side scalp cards + 1 throat card  (1 / 5 = 0.20 > 0.15, 20 %) -> refused (ok = False),
       neck_cards_removed = 0, neck_cards = [4], reason contains
       "the hairstyle hangs through the neck when the head moves: 1 of 5 cards".
"""
import json
import math
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

FAILS = []
S = 2.0
T = np.array([0.0, 0.80, 0.0])
HEAD_JOINT = np.array([0.0, 1.50, 0.0])
R_HEAD = 0.100
R_CHIN = 0.020
R_NECK = 0.035
R_HAIR = 0.111


def check(cond, label):
    print(("OK   " if cond else "FAIL ") + label)
    if not cond:
        FAILS.append(label)


class Builder:
    def __init__(self):
        self.buf = bytearray()
        self.views = []
        self.accessors = []

    def add(self, arr, ctype, typ, target=None, minmax=False):
        self.buf.extend(b"\0" * (-len(self.buf) % 4))
        raw = arr.tobytes()
        view = {"buffer": 0, "byteOffset": len(self.buf), "byteLength": len(raw)}
        if target is not None:
            view["target"] = target
        self.views.append(view)
        self.buf.extend(raw)
        acc = {"bufferView": len(self.views) - 1, "componentType": ctype, "count": int(len(arr)), "type": typ}
        if minmax and len(arr):
            acc["min"] = arr.min(0).tolist()
            acc["max"] = arr.max(0).tolist()
        self.accessors.append(acc)
        return len(self.accessors) - 1

    def glb(self, doc):
        self.buf.extend(b"\0" * (-len(self.buf) % 4))
        doc = {**doc, "bufferViews": self.views, "accessors": self.accessors,
               "buffers": [{"byteLength": len(self.buf)}]}
        jb = json.dumps(doc, separators=(",", ":")).encode("utf-8")
        jb += b" " * (-len(jb) % 4)
        total = 12 + 8 + len(jb) + 8 + len(self.buf)
        return (struct.pack("<III", 0x46546C67, 2, total)
                + struct.pack("<II", len(jb), 0x4E4F534A) + jb
                + struct.pack("<II", len(self.buf), 0x004E4942) + bytes(self.buf))


def uv_sphere(r, centre, bands=60, segs=120):
    cx, cy, cz = (float(v) for v in centre)
    P = [[cx, cy + r, cz]]
    for i in range(1, bands):
        th = math.pi * i / bands
        sy, sr = math.cos(th), math.sin(th)
        for j in range(segs):
            ph = 2.0 * math.pi * j / segs
            P.append([cx + r * sr * math.sin(ph), cy + r * sy, cz + r * sr * math.cos(ph)])
    south = len(P)
    P.append([cx, cy - r, cz])
    F = []
    for j in range(segs):
        jn = (j + 1) % segs
        F.append([0, 1 + j, 1 + jn])
    for i in range(bands - 2):
        r0, r1 = 1 + i * segs, 1 + (i + 1) * segs
        for j in range(segs):
            jn = (j + 1) % segs
            F.append([r0 + j, r1 + j, r1 + jn])
            F.append([r0 + j, r1 + jn, r0 + jn])
    last = 1 + (bands - 2) * segs
    for j in range(segs):
        jn = (j + 1) % segs
        F.append([last + j, south, last + jn])
    return np.array(P, np.float64), np.array(F, np.int64)


def closed_cylinder(r, y0, y1, segs=64, rings=33):
    ys = np.linspace(y0, y1, rings)
    P = []
    for y in ys:
        for j in range(segs):
            ph = 2.0 * math.pi * j / segs
            P.append([r * math.sin(ph), float(y), r * math.cos(ph)])
    bot_c = len(P)
    P.append([0.0, float(y0), 0.0])
    top_c = len(P)
    P.append([0.0, float(y1), 0.0])
    F = []
    for i in range(rings - 1):
        r0, r1 = i * segs, (i + 1) * segs
        for j in range(segs):
            jn = (j + 1) % segs
            F.append([r0 + j, r0 + jn, r1 + jn])
            F.append([r0 + j, r1 + jn, r1 + j])
    top_r = (rings - 1) * segs
    for j in range(segs):
        jn = (j + 1) % segs
        F.append([bot_c, jn, j])
        F.append([top_c, top_r + j, top_r + jn])
    return np.array(P, np.float64), np.array(F, np.int64)


def synthetic_body_glb():
    Ps, Fs = uv_sphere(R_HEAD, (0.0, 1.60, 0.0), 60, 120)
    Pj, Fj = uv_sphere(R_CHIN, (0.0, 1.47, 0.055), 16, 32)
    Pn, Fn = closed_cylinder(R_NECK, 1.34, 1.52, 64, 33)
    Pt, Ft = closed_cylinder(0.110, 1.00, 1.35, 64, 41)
    n0 = len(Ps)
    n1 = n0 + len(Pj)
    n2 = n1 + len(Pn)
    P = np.vstack([Ps, Pj, Pn, Pt])
    F = np.vstack([Fs, Fj + n0, Fn + n1, Ft + n2])
    # Joint indices in skin 0: 0 Hips, 1 Spine2, 2 Neck, 3 Head.
    j_col = np.concatenate([
        np.full(len(Ps) + len(Pj), 3, np.uint16),
        np.full(len(Pn), 2, np.uint16),
        np.where(Pt[:, 1] <= 1.15, 0, 1).astype(np.uint16),
    ])
    J = np.zeros((len(P), 4), "<u2")
    J[:, 0] = j_col
    W = np.zeros((len(P), 4), "<f4")
    W[:, 0] = 1.0
    joint_ys = (1.00, 1.30, 1.42, 1.50)
    ibm = np.zeros((4, 4, 4), "<f4")
    for k, yj in enumerate(joint_ys):
        m = np.eye(4, dtype="<f4")
        m[3, 1] = -yj  # column-major translation row in memory for glTF MAT4
        ibm[k] = m
    b = Builder()
    attrs = {"POSITION": b.add(P.astype("<f4"), 5126, "VEC3", 34962, minmax=True),
             "JOINTS_0": b.add(J, 5123, "VEC4", 34962),
             "WEIGHTS_0": b.add(W, 5126, "VEC4", 34962)}
    ind = b.add(F.astype("<u4").ravel(), 5125, "SCALAR", 34963)
    ibm_acc = b.add(ibm.reshape(4, 16), 5126, "MAT4")
    nodes = [
        {"name": "Armature", "children": [1, 2]},
        {"name": "Body", "mesh": 0, "skin": 0},
        {"name": "mixamorig:Hips", "translation": [0.0, 1.00, 0.0], "children": [3]},
        {"name": "mixamorig:Spine2", "translation": [0.0, 0.30, 0.0], "children": [4]},
        {"name": "mixamorig:Neck", "translation": [0.0, 0.12, 0.0], "children": [5]},
        {"name": "mixamorig:Head", "translation": [0.0, 0.08, 0.0]},
    ]
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes,
           "meshes": [{"name": "Body", "primitives": [{"attributes": attrs, "indices": ind, "material": 0}]}],
           "skins": [{"joints": [2, 3, 4, 5], "inverseBindMatrices": ibm_acc}],
           "materials": [{"name": "Skin"}]}
    return b.glb(doc)


def add_ribbon(path, P, F, U, width=0.004):
    """Append a ribbon card along ``path`` (root first, v = 1 -> 0)."""
    path = np.asarray(path, np.float64)
    tang = np.gradient(path, axis=0)
    side = np.cross(tang, [0.0, 1.0, 0.0])
    bad = np.linalg.norm(side, axis=1) < 1e-9
    side[bad] = np.cross(tang[bad], [1.0, 0.0, 0.0])
    side /= np.linalg.norm(side, axis=1, keepdims=True)
    half = 0.5 * width
    start = len(P)
    n = len(path)
    for i, (p, s) in enumerate(zip(path, side)):
        v = 1.0 - i / max(n - 1, 1)
        P.extend([p - half * s, p + half * s])
        U.extend([[0.0, v], [1.0, v]])
    for i in range(n - 1):
        a0, a1, b0, b1 = start + 2 * i, start + 2 * i + 1, start + 2 * i + 2, start + 2 * i + 3
        F.extend([[a0, b0, b1], [a0, b1, a1]])


def scalp_card_path(az_deg, th0_deg=25.0, th1_deg=85.0, tail_y=None):
    n = 14
    th = np.radians(np.linspace(th0_deg, th1_deg, n))
    az = math.radians(az_deg)
    arc = np.stack([R_HAIR * np.sin(th) * math.sin(az),
                    1.60 + R_HAIR * np.cos(th),
                    R_HAIR * np.sin(th) * math.cos(az)], 1)
    if tail_y is None:
        return arc
    last = arc[-1]
    m = max(3, int(math.ceil((last[1] - tail_y) / 0.008)) + 1)
    tail = np.linspace(last, np.array([last[0], tail_y, last[2]]), m)[1:]
    return np.vstack([arc, tail])


def throat_card_path(x_off=0.0):
    """Card hanging straight down in front of the throat: root 6 cm below and 4 cm in front of Head (0, 1.56, 0)."""
    root = HEAD_JOINT + np.array([x_off, -0.060, 0.040])
    tip = root + np.array([0.0, -0.030, 0.0])
    return np.linspace(root, tip, 8)


def hair_glbs(paths):
    P, F, U = [], [], []
    for path in paths:
        add_ribbon(path, P, F, U)
    P = np.asarray(P, np.float64)
    F = np.asarray(F, np.int64)
    U = np.asarray(U, np.float64)
    Pl = (P - T) / S
    C = np.tile(np.array([0.22, 0.16, 0.12, 1.0], "<f4"), (len(P), 1))
    Pp, Fp = uv_sphere(R_HEAD / S, (0.0, (1.60 - T[1]) / S, 0.0), 40, 80)

    out = []
    for with_proxy in (False, True):
        b = Builder()
        attrs = {"POSITION": b.add(Pl.astype("<f4"), 5126, "VEC3", 34962, minmax=True),
                 "COLOR_0": b.add(C, 5126, "VEC4", 34962),
                 "TEXCOORD_0": b.add(U.astype("<f4"), 5126, "VEC2", 34962)}
        ind = b.add(F.astype("<u4").ravel(), 5125, "SCALAR", 34963)
        nodes = [{"name": "hair_cards", "mesh": 0}]
        meshes = [{"name": "hair_cards", "primitives": [{"attributes": attrs, "indices": ind, "material": 0}]}]
        mats = [{"name": "hair", "doubleSided": True}]
        if with_proxy:
            pa = b.add(Pp.astype("<f4"), 5126, "VEC3", 34962, minmax=True)
            pi = b.add(Fp.astype("<u4").ravel(), 5125, "SCALAR", 34963)
            nodes.append({"name": "head_proxy", "mesh": 1})
            meshes.append({"name": "head_proxy", "primitives": [{"attributes": {"POSITION": pa}, "indices": pi,
                                                                 "material": 1}]})
            mats.append({"name": "head", "doubleSided": False})
        doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}],
               "nodes": nodes, "meshes": meshes, "materials": mats}
        out.append(b.glb(doc))
    return P, F, out[0], out[1]


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        from app.core import paths
        paths.init(storage_dir=Path(tmp))

        from app.core import garment_fit as gf
        from app.core import garment_hairdeck as gh
        from app.core import hair_cards
        from app.core.glb_mesh import body_arrays

        print("[1] constants, landmarks and hand-derived pitch threshold")
        check(gh.NECK_PITCH_DEG == 30 and gh.NECK_YAW_DEG == 45 and gh.NECK_INSIDE_MM == 3.0
              and gh.NECK_REMOVE_MAX_SHARE == 0.15,
              "NECK_PITCH_DEG=30, NECK_YAW_DEG=45, NECK_INSIDE_MM=3.0, NECK_REMOVE_MAX_SHARE=0.15")
        check(gf.FIT_VERSION["hair"] >= 20, f"FIT_VERSION['hair'] == {gf.FIT_VERSION['hair']} >= 20")
        check("neck_cards_share" in gh.GATES and gh.GATES["neck_cards_share"][1] == 0.15,
              "GATES['neck_cards_share'] max 0.15")

        body_bytes = synthetic_body_glb()
        body = body_arrays(body_bytes)
        chin = gf.chin_height(body)
        ear = gf.ear_line_height(body)
        hj = gh._head_joint(body, body_bytes)
        check(abs(chin - 1.450) < 1e-6 and abs(ear - 1.5125) < 1e-6 and np.allclose(hj, HEAD_JOINT, atol=1e-6),
              f"synthetic body: chin={chin:.3f} (1.450), ear={ear:.4f} (1.5125), Head={hj.tolist()}")

        # Direct test on [back_scalp_card_with_draped_tail, throat_card]:
        # Root (0, 1.44, 0.04) enters r_neck = 0.035 at pitch 4.65 deg and crosses 3.0 mm inside at 7.35 deg; the tip
        # (0, 1.41, 0.04) has rho = sqrt(0.09^2 + 0.04^2) = 0.098489 m, alpha = atan2(0.04, 0.09) = 23.9625 deg, so it
        # enters r_neck at 23.9625 - asin(0.035 / 0.098489) = 3.14 deg and crosses 3.0 mm inside at
        # 23.9625 - asin(0.032 / 0.098489) = 4.99 deg. At pitch 2.5 deg the whole card is still outside; at 9.5 deg
        # both tip and root are > 3.0 mm inside; at 30 deg the root sits at z = 4.64 mm (30.36 mm inside).
        P_two, F_two, _, _ = hair_glbs([scalp_card_path(180.0, tail_y=1.40), throat_card_path()])
        # Owner 2026-12-12: the throat card's root (y 1.440) lies below the ear line 1.5125 — it is not rooted on the
        # scalp, its pins follow the neck (``hair_strands._follow``) and no point of it is Head-carried -> kept.
        got_real = gh.neck_cards(P_two, F_two, body, head_joint=hj, chin=chin)
        check(got_real == ([], 2), f"throat card rooted below the ear line follows the neck: ([], 2), got {got_real}")

        # The gate's own geometry is checked with the throat card counted as scalp-rooted: the ear line read 1.43 m
        # (below its root 1.44) makes every throat point Head-carried (all within PIN_BODY_ARC_M 0.04 m of the root,
        # the card is 0.03 m long) — the test set of the derivation above. The back-scalp card's extra points
        # (y 1.43..1.5125 on its tail at z -0.1106): pitch -30 -> y1 = 0.866 dy - 0.0553, z1 = -0.5 dy - 0.0958, so
        # below the chin (dy < 0.006) |z1| >= 60.8 mm > 35 mm and y >= 1.384 m > the torso top 1.35; pitch +30 needs
        # dy < -0.1216 (none); yaw keeps their 110.6 mm radius -> still kept.
        real_neck_cards = gh.neck_cards

        def low_ear_neck_cards(*a, **k):
            saved = gf.ear_line_height
            gf.ear_line_height = lambda _body: 1.43
            try:
                return real_neck_cards(*a, **k)
            finally:
                gf.ear_line_height = saved

        bad_default, n_two = low_ear_neck_cards(P_two, F_two, body, head_joint=hj, chin=chin)
        check((bad_default, n_two) == ([1], 2),
              f"ear line 1.43: neck_cards([back_scalp, throat]) == ([1], 2), got {(bad_default, n_two)}")

        # Owner 2026-12-12: a nape card wholly below the ear line (1.5125 m) is tested at its Head-carried root only
        # (points within PIN_BODY_ARC_M = 0.04 m of the root; ``hair_strands._follow`` skins only those rows to Head).
        # Card: root (0, 1.50, -0.08), straight down to (0, 1.36, -0.08). At rest it is 80 mm off the neck axis
        # (r_neck 35 mm) and sqrt(0.10^2 + 0.08^2) = 128 mm from the head sphere's centre (R 100 mm): outside.
        # Pitch -30 deg about Head (0, 1.50, 0): y1 = cos30 * Dy - sin30 * Dz... with sin(-30) = -0.5:
        #   tail point D = (0, -0.10, -0.08): z1 = -0.5 * -0.10 + 0.866 * -0.08 = -0.01928 -> r 19.3 mm, y 1.3734 m
        #     < chin 1.450 and inside the neck cylinder (y 1.34..1.52) by 15.7 mm — the old whole-card rule refused it;
        #   pinned end D = (0, -0.04, -0.08): z1 = 0.02 - 0.06928 = -0.04928 -> r 49.3 mm > 35 mm, y = 1.50 - 0.03464
        #     - 0.04 = 1.4254 m: outside (the head sphere's centre 0.182 m away). Pitch +30: y1 = -0.03464 + 0.04 >= 0
        #     -> y >= 1.5054 m > chin, not tested; yaw turns about the vertical axis through Head and keeps r.
        # -> neck_cards == ([], 1): kept.
        nape = np.linspace(HEAD_JOINT + np.array([0.0, 0.0, -0.08]), HEAD_JOINT + np.array([0.0, -0.14, -0.08]), 15)
        P_nape, F_nape, _, _ = hair_glbs([nape])
        got_nape = gh.neck_cards(P_nape, F_nape, body, head_joint=hj, chin=chin)
        check(got_nape == ([], 1), f"nape card below the ear line, tail through the neck at -30 deg, root clear: kept "
                                   f"== ([], 1), got {got_nape}")

        saved_poses = gh.NECK_POSES
        try:
            gh.NECK_POSES = ((2.5, 0.0),)
            bad_25, _ = low_ear_neck_cards(P_two, F_two, body, head_joint=hj, chin=chin)
            gh.NECK_POSES = ((9.5, 0.0),)
            bad_95, _ = low_ear_neck_cards(P_two, F_two, body, head_joint=hj, chin=chin)
        finally:
            gh.NECK_POSES = saved_poses
        check(bad_25 == [] and bad_95 == [1],
              f"pitch sweep matches hand derivation: 2.5 deg -> {bad_25} (outside), 9.5 deg -> {bad_95} (>3 mm inside)")

        print("[2] fit_hairdeck: back-scalp cards kept")
        scalp_8 = [scalp_card_path(az, tail_y=1.40 if az == 180 else None)
                   for az in (90, 115, 140, 165, 180, 195, 220, 250)]
        _, _, nohead_8, proxy_8 = hair_glbs(scalp_8)
        r_keep = gh.fit_hairdeck(nohead_8, proxy_8, body_bytes, colour_target=None,
                                 forward_m=0.0, tilt_deg=0.0, width_scale=1.0)
        check(r_keep.ok and r_keep.reasons == [], f"8 scalp cards pass: ok={r_keep.ok} reasons={r_keep.reasons}")
        check(r_keep.report["neck_cards_removed"] == 0 and r_keep.report["neck_cards"] == []
              and r_keep.metrics["neck_cards_share"] == 0.0,
              f"report: removed={r_keep.report['neck_cards_removed']}, cards={r_keep.report['neck_cards']}")

        print("[3] fit_hairdeck: throat card (6 cm below, 4 cm in front of Head) removed")
        scalp_9 = scalp_8 + [scalp_card_path(270)]
        P_10, F_10, nohead_10, proxy_10 = hair_glbs(scalp_9 + [throat_card_path()])
        # Confirm nothing on the throat card is inside the body at rest.
        throat_pts = throat_card_path()
        rest_sd = gf.body_sdf(body.positions, body.faces, vox=gf.VOX_M,
                              bounds=(throat_pts.min(0) - 0.05, throat_pts.max(0) + 0.05)).sample(throat_pts)
        check(bool((rest_sd > 0.003).all()),
              f"throat card at rest is outside the body (min sdf = {rest_sd.min() * 1000:.2f} mm ~ +5.0 mm)")

        r_real = gh.fit_hairdeck(nohead_10, proxy_10, body_bytes, colour_target=None,
                                 forward_m=0.0, tilt_deg=0.0, width_scale=1.0)
        check(r_real.ok and r_real.report["neck_cards_removed"] == 0,
              f"real ear line: the throat card follows the neck and stays: ok={r_real.ok}, "
              f"removed={r_real.report['neck_cards_removed']}")
        gh.neck_cards = low_ear_neck_cards          # [3] / [4]: the gate's removal and refusal (see [1])
        r_rem = gh.fit_hairdeck(nohead_10, proxy_10, body_bytes, colour_target=None,
                                forward_m=0.0, tilt_deg=0.0, width_scale=1.0)
        check(r_rem.ok and r_rem.reasons == [],
              f"1 of 10 cards (10 % <= 15 %) removed without gate failure: ok={r_rem.ok}, reasons={r_rem.reasons}")
        check(r_rem.report["neck_cards_removed"] == 1 and r_rem.report["neck_cards"] == [9]
              and abs(r_rem.metrics["neck_cards_share"] - 0.1) < 1e-6,
              f"report: neck_cards_removed={r_rem.report['neck_cards_removed']}, "
              f"neck_cards={r_rem.report['neck_cards']}, share={r_rem.metrics['neck_cards_share']}")
        n_hair = r_rem.report["vertices"]["hair"]
        X_hair = r_rem.garment.positions[:n_hair]
        F_hair = r_rem.garment.indices[(r_rem.garment.indices < n_hair).all(1)]
        kept_cards = hair_cards.hairdeck_cards(F_hair, n_hair, n_hair)
        in_front_throat = (X_hair[:, 1] < chin) & (X_hair[:, 2] > 0.0)
        check(int(kept_cards.max()) + 1 == 9 and not in_front_throat.any(),
              f"fitted mesh holds 9 kept cards ({int(kept_cards.max()) + 1}) and 0 throat vertices below chin")

        print("[4] fit_hairdeck: style with 20 % throat cards refused")
        scalp_4 = [scalp_card_path(az) for az in (120, 160, 200, 240)]
        _, _, nohead_5, proxy_5 = hair_glbs(scalp_4 + [throat_card_path()])
        r_ref = gh.fit_hairdeck(nohead_5, proxy_5, body_bytes, colour_target=None,
                                forward_m=0.0, tilt_deg=0.0, width_scale=1.0)
        want_msg = "the hairstyle hangs through the neck when the head moves: 1 of 5 cards"
        check(not r_ref.ok and len(r_ref.reasons) == 1 and want_msg in r_ref.reasons[0],
              f"20 % (1 of 5) refused solely for neck_cards_share: {r_ref.reasons}")
        check(r_ref.report["neck_cards_removed"] == 0 and r_ref.report["neck_cards"] == [4]
              and abs(r_ref.metrics["neck_cards_share"] - 0.2) < 1e-6,
              f"refused report: removed={r_ref.report['neck_cards_removed']}, "
              f"neck_cards={r_ref.report['neck_cards']}, share={r_ref.metrics['neck_cards_share']}")

    print("ALL OK" if not FAILS else f"FAILED ({len(FAILS)}): " + "; ".join(FAILS))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
