"""Smoke: the drape's poses without Blender (``app/core/garment_pose.py``) and the push-out of a carried pose shape
(``garment_transfer_bundle.clear_poses``).

Usage:
    ./.venv/bin/python scripts/smoke_garment_pose.py

No server, no world DB, no Blender. Expected values, worked out by hand:

[1] ``POSES`` holds the script's steps for every pose it names, ``ARMS_DOWN`` is the script's, and a pose is in
    ``ARM_POSES`` exactly when it is in the script's (read as literals from ``garment_template_drape.py``).
[2] A toy left leg: hip head (0.1, 1, 0), knee (0.1, 0.5, 0), ankle (0.1, 0, 0); +Y up, the body faces +Z. "kneel" turns
    the thigh by -10 deg about X, then the shin by +100 deg.
      knee  = hip + Rx(-10)(0, -0.5, 0) = (0.1, 1 - 0.5 cos 10, 0.5 sin 10) = (0.1, 0.507596, 0.086824) — forward
      ankle = knee + Rx(-10 + 100 = 90)(0, -0.5, 0) = knee + (0, 0, -0.5)   = (0.1, 0.507596, -0.413176) — behind
    The root (Hips) does not move.
[3] "walk_mirror" is "walk" with the sides changed: the right ankle of the one is the left ankle of the other at -x.
[4] An arm step's axis: "sit" lowers the arm by ARMS_DOWN, +30 deg about Blender's Y = glTF -Z: the elbow 0.3 m out from a
    left shoulder at (0.2, 1.4, 0) goes to (0.2 + 0.3 cos 30, 1.4 - 0.3 sin 30, 0) = (0.459808, 1.25, 0).
[5] ``clear_poses``: a flat thigh (the plane z = 0, facing +Z, skinned to the left thigh of [2]) and in front of it, 5 mm
    away, a flat cloth skinned to the hips, which stands still. In "kneel" the thigh swings 10 deg forward about y = 1, so
    its plane is z cos 10 = (1 - y) sin 10: a cloth row at height y lies d = 0.005 cos 10 - (1 - y) sin 10 in front of it,
    at the lowest row (y = 0.86) 0.004924 - 0.024311 = -0.019387 m: 19.4 mm under the skin.
      a. with an empty shape at influence 1 every row ends at least 2 mm (``POSE_CLEAR_M``) in front of the plane, less what
         the last evening-out takes: half the difference to the mean of the neighbours. Rows are 10 mm apart, so one row's
         push differs from the next one's by 10 sin 10 = 1.74 mm: at most 0.87 mm, every row ends at least 1.1 mm in front;
      b. at influence 0.8 the shape is stored larger, so that 0.8 of it clears just the same;
      c. the farthest push is at least 21.4 (= 19.387 + 2) - 0.87 = 20.5 mm and at most 30 mm (``POSE_PUSH_MAX_M``);
      d. below ``POSE_MIN_INFLUENCE`` 0.5, and for a target of another name, nothing changes;
      e. a cloth down to y = 0.6 lies 0.004924 - 0.069459 = 64.5 mm deep there: no row travels more than 30 mm, and the
         lowest one, that would have to go 66.5 mm, stays under the skin — for the checks to refuse. The push ends
         softly. Unevened, a row pushed 30 mm could lie beside one left where it was: 30 mm apart. A vertex has six
         neighbours (two in its row, two above, two below) and rows are 25 mm apart, 25 sin 10 = 4.34 mm of push: the
         30 mm row goes to 15 + (2 x 30 + 2 x 25.66 + 0) / 12 = 24.28, the one left to 0 + 2 x 30 / 12 = 5: at most
         19.3 mm apart.
      f. new weights: a cloth 50 mm in front (0.05 cos 10 - 0.14 sin 10 = 24.9 mm clear at y = 0.86, nothing to push) was
         made on the hips and is now skinned to the thigh. In "kneel" its own weights leave it where it is at rest, so
         the new weights and the new shape together put every row back on its rest position.
"""
from __future__ import annotations

import ast
import math
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="smoke_garment_pose_"))
os.environ.setdefault("STORAGE_DIR", str(_TMP / "world"))
from app.core import paths  # noqa: E402

paths.init(str(_TMP / "world"))

from app.core import garment_pose as gp  # noqa: E402
from app.core import garment_transfer_bundle as gtb  # noqa: E402

_fails = []


def check(name, ok, detail=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok or detail is None else f"   {detail}"))
    if not ok:
        _fails.append(name)


def near(a, b, tol=1e-6):
    return bool(np.abs(np.asarray(a, float) - np.asarray(b, float)).max() <= tol)


def literal(name):
    tree = ast.parse((ROOT / "app/blender/scripts/garment_template_drape.py").read_text(encoding="utf-8"))
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == name for t in n.targets))


# [1]
theirs = literal("POSES")
check("[1] every pose has the script's steps", all(theirs.get(k) == v for k, v in gp.POSES.items()))
check("[1] ARMS_DOWN is the script's", literal("ARMS_DOWN") == gp.ARMS_DOWN)
check("[1] ARM_POSES agrees for the poses held here",
      {p for p in gp.POSES if p in literal("ARM_POSES")} == set(gp.ARM_POSES))

# [2] - [4]
NAMES = ["mixamorig:Hips", "mixamorig:LeftUpLeg", "mixamorig:LeftLeg", "mixamorig:LeftFoot", "mixamorig:RightUpLeg",
         "mixamorig:RightLeg", "mixamorig:RightFoot", "mixamorig:LeftArm", "mixamorig:LeftForeArm"]
PARENTS = ["", NAMES[0], NAMES[1], NAMES[2], NAMES[0], NAMES[4], NAMES[5], NAMES[0], NAMES[7]]
AT = [(0, 1.05, 0), (.1, 1, 0), (.1, .5, 0), (.1, 0, 0), (-.1, 1, 0), (-.1, .5, 0), (-.1, 0, 0), (.2, 1.4, 0), (.5, 1.4, 0)]
from app.core.rig_contract import norm_bone_name  # noqa: E402

HEADS = {norm_bone_name(n): np.array(p, float) for n, p in zip(NAMES, AT)}


def moved(pose, i):
    return (gp.matrices(NAMES, PARENTS, HEADS, pose)[i] @ np.r_[np.array(AT[i], float), 1.0])[:3]


check("[2] kneel: the knee comes forward", near(moved("kneel", 2), (0.1, 0.507596, 0.086824)), moved("kneel", 2))
check("[2] kneel: the ankle goes behind", near(moved("kneel", 3), (0.1, 0.507596, -0.413176)), moved("kneel", 3))
check("[2] the hips stand", near(gp.matrices(NAMES, PARENTS, HEADS, "kneel")[0], np.eye(4)))
check("[3] walk_mirror is walk mirrored", near(moved("walk", 6) * [-1, 1, 1], moved("walk_mirror", 3))
      and near(moved("walk", 3) * [-1, 1, 1], moved("walk_mirror", 6)) and not near(moved("walk", 3), moved("walk_mirror", 3)))
check("[4] sit lowers the arm", near(moved("sit", 8), (0.459808, 1.25, 0)), moved("sit", 8))


# [5]
def sheet(x0, x1, y0, y1, z, nx, ny):
    xs, ys = np.meshgrid(np.linspace(x0, x1, nx), np.linspace(y0, y1, ny))
    V = np.c_[xs.ravel(), ys.ravel(), np.full(nx * ny, float(z))]
    i = (np.arange(ny - 1)[:, None] * nx + np.arange(nx - 1)).ravel()
    return V, np.vstack([np.c_[i, i + 1, i + nx + 1], np.c_[i, i + nx + 1, i + nx]])


BV, BF = sheet(-0.3, 0.5, 0.2, 1.0, 0.0, 33, 33)
GV, GF = sheet(0.0, 0.2, 0.86, 0.98, 0.005, 9, 13)
DEEP, _f = sheet(0.0, 0.2, 0.6, 0.9, 0.005, 9, 13)
n = len(GV)
bundle = {"garment_V": GV, "inv": np.arange(n), "template_id": "toy"}
anchor = {"wall_inner": np.full(n, -1), "h": np.full(n, 0.005), "garment_F": GF}
one = np.tile([1.0, 0, 0, 0], (len(BV), 1))
body = {"joints": np.tile([1, 0, 0, 0], (len(BV), 1)), "weights": one, "names": NAMES, "parents": PARENTS}
skin = (np.zeros((n, 4), int), np.tile([1.0, 0, 0, 0], (n, 1)), ["mixamorig:Hips"])
gtb.template_faces = lambda _tid: BF
from app.core import glb_mesh  # noqa: E402


def binds(_raw):
    out = {}
    for k, p in HEADS.items():
        out[k] = np.eye(4)
        out[k][:3, 3] = p
    return out


glb_mesh.joint_bind_matrices = binds


def run(influence, name="kneel", V=GV, skin=skin, own=skin):
    return gtb.clear_poses({**bundle, "garment_V": V}, anchor, V, skin=skin, shapes=([name], np.zeros((1, n, 3))), body_glb=b"", body=body,
                           dst_V_tpl=BV, influence={"kneel": influence}, own_skin=own)


def in_front(P):
    a = math.radians(10)
    return P[:, 2] * math.cos(a) - (1.0 - P[:, 1]) * math.sin(a)


check("[5] control: the lowest row starts 19.4 mm under the skin", near(in_front(GV).min(), -0.019387), in_front(GV).min())
(_n, D), far = run({"kneel": 1.0})
check("[5a] every row at least 1.1 mm in front", in_front(GV + D[0]).min() >= 0.0011, in_front(GV + D[0]).min())
check("[5c] the farthest push 20.5 .. 30 mm", 20.5 <= far["kneel"] <= 30.0, far)
(_n, D8), _f = run({"kneel": 0.8})
check("[5b] at influence 0.8 the pose clears too", in_front(GV + 0.8 * D8[0]).min() >= 0.0011
      and in_front(GV + 0.8 * D8[0]).max() < 0.02, in_front(GV + 0.8 * D8[0]).min())
(_n, D0), f0 = run({"kneel": 0.4})
(_n, D1), f1 = run({"kneel_l": 1.0}, "kneel_l")
check("[5d] a weak or a sided shape is left alone", not D0.any() and not f0 and not D1.any() and not f1, (f0, f1))
(_n, DD), fd = run({"kneel": 1.0}, V=DEEP)
check("[5e] a row too deep is not thrown out", fd["kneel"] <= 30.0 and in_front(DEEP + DD[0]).min() < 0.0,
      (fd, in_front(DEEP + DD[0]).min()))
_way = np.linalg.norm(DD[0], axis=1).reshape(13, 9)
check("[5e] the push ends softly", 0.001 < np.abs(np.diff(_way, axis=0)).max() <= 0.0193, np.abs(np.diff(_way, axis=0)).max())
FAR = GV + [0.0, 0.0, 0.045]
thigh = (skin[0], skin[1], ["mixamorig:LeftUpLeg"])
(_n, DF), ff = run({"kneel": 1.0}, V=FAR, skin=thigh)
Mk = gp.matrices(NAMES, PARENTS, HEADS, "kneel")[1]
back = (FAR + DF[0]) @ Mk[:3, :3].T + Mk[:3, 3]
check("[5f] a cloth with new weights lands where its own weights put it", near(back, FAR) and ff["kneel"] == 0.0
      and not near(FAR @ Mk[:3, :3].T + Mk[:3, 3], FAR, 0.02), (np.abs(back - FAR).max(), ff))

print("ALL PASS" if not _fails else f"FAILED: {_fails}")
sys.exit(1 if _fails else 0)
