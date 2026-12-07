"""Smoke: belt sit-pose thigh-fold face mask (``POSE_FOLD_JOINTS``, ``non_fold_faces``, ``AROUND_VERSION = 3`` in
``app/core/accessory_build.py`` and ``pose_faces`` in ``app/core/accessory_pendant.py``).

Usage: ../anima-verse/.venv/bin/python scripts/smoke_accessory_belt_sit.py   (no server, no world; synthetic geometry)

Expected values, derived by hand:

[1] Version & table contract:
    - ``AROUND_VERSION == 3``; ``geometry_inputs(normalize({"kind": "belt"}))["around"] == 3`` (while ``necklace``
      carries no ``"around"`` key).
    - ``POSE_FOLD_JOINTS == {"belt": {"sit": ("leftupleg", "rightupleg")}}``: every pose key is in
      ``accessory_pendant.TEST_POSES``, ``"rest"`` is never masked, and every joint name is a normalised
      ``BASE_JOINT_KEYS`` entry.

[2] ``non_fold_faces`` directly on 6 vertices with ``joint_names = ["mixamorig:Hips", "mixamorig:Spine",
    "mixamorig:LeftUpLeg", "RightUpLeg"]`` (exercising ``rig_contract.norm_bone_name`` on both ``mixamorig:`` and bare
    names) and argmax joints [hips (0.7/0.3), spine (0.6/0.3), leftupleg (0.8/0.2), rightupleg (0.49/0.51),
    leftupleg (0.9/0.1), hips (0.51/0.49)]:
    - f0 [0, 1, 5]: 0 fold corners -> kept (0 <= 1)
    - f1 [0, 1, 2]: 1 fold corner (leftupleg) -> kept (1 <= 1, at most one corner)
    - f2 [0, 5, 3]: 1 fold corner (rightupleg, 51/49 boundary on v5) -> kept (1 <= 1)
    - f3 [0, 2, 4]: 2 fold corners (both leftupleg) -> excluded (2 > 1)
    - f4 [0, 2, 3]: 2 fold corners (leftupleg + rightupleg) -> excluded (2 > 1)
    - f5 [2, 3, 4]: 3 fold corners -> excluded (3 > 1)
    - With ``fold_joints=()`` -> all 6 faces returned unchanged.

[3] Full synthetic rig through ``make_around``, ``_poses`` and ``accessory_pendant.pose_check``:
    - Torso: closed 64-sided vertical prism around (0, y, 0), circumradius R = 0.10 m (apothem 0.10 · cos(pi/64) =
      0.099880 m), y in [0.88, 1.24], weighted 1.0 on Hips (0, 0.93, 0); Spine at (0, 1.07, 0), Spine1 at (0, 1.20, 0)
      -> default 4 cm belt sits at centre y = 0.93 + 0.5 · 0.14 = 1.00 m (rows y = 0.98..1.02 m), inner radius ~0.102 m
      (2.0 mm off the skin), every belt vertex nearest the torso rings -> 100 % Hips weight.
    - Thigh: closed 32-sided vertical prism around (0.05, y, 0.05), circumradius r = 0.09 m (apothem 0.089567 m),
      y in [0.75, 0.955] (2.5 cm below the belt's lower edge at rest), bone segment LeftUpLeg (0.05, 0.94, 0.05) ->
      LeftLeg (0.05, 0.76, 0.05) strictly inside the prism so ``outer_wall_faces`` keeps 100 % of both prisms' faces.
    - In ``sit``, ``TEST_POSES["sit"]`` turns LeftUpLeg −90° about +X through (0.05, 0.94, 0.05). Under LBS with weight
      w on LeftUpLeg and (1 − w) on Hips, the belt's lower front-left point (0.05, 0.98, 0.090) — (dy, dz) =
      (+0.040, +0.040) from LeftUpLeg — is the posed image of rest offset
      ((1 − w)·0.040 − w·0.040, w·0.040 + (1 − w)·0.040) / ((1 − w)² + w²):
      * w = 0.80 (80 % LeftUpLeg, 20 % Hips): rest (y, z) = (0.9047, 0.1088), 40.3 mm below the thigh top cap and
        30.8 mm inside its front wall (scaled by sqrt(0.68) = 0.8246 -> > 20 mm deep inside the posed thigh in sit).
        Unmasked ``pose_check`` reports ``sit`` inside_share > 0 and gap_min_mm below −INSIDE_M (−0.5 mm; the fixture measures −4.95 mm); ``make_around`` for ``"belt"``
        excludes the LeftUpLeg-dominated faces in ``sit`` -> ``sit`` inside_share == 0.0, gap_min_mm == rest gap_min_mm
        (~2.0 mm), accepted.
      * w = 0.51 (51 % LeftUpLeg, 49 % Hips — thigh-dominated boundary): rest (y, z) = (0.9384, 0.1300), 16.6 mm below
        the top cap and 9.6 mm inside the front wall (scaled by sqrt(0.5002) = 0.7072 -> ~6.8 mm inside in sit) ->
        accepted for ``"belt"`` (sit inside_share == 0.0).
      * w = 0.49 (49 % LeftUpLeg, 51 % Hips — hip-dominated boundary on the identical mesh): rest (y, z) =
        (0.9416, 0.1300), 13.4 mm below the top cap and 9.6 mm inside the front wall (~6.8 mm inside in sit), strongest
        joint is Hips -> faces stay in ``Fo`` -> ``make_around`` refuses with
        ``"The belt does not fit this body (part of it lies inside in the sit pose)"``.
    - Rest still checks all faces: shifting the built belt 6 cm down (y = 0.92..0.96, inside the 80 % LeftUpLeg thigh
      at rest) gives ``rest`` inside_share > 0.0 in ``_poses(..., "belt")`` and ``around_plausible`` refuses naming
      ``rest``.
    - Bracelet and anklet pose checks are unchanged (no mask): ``_poses(..., "bracelet")`` and ``_poses(..., "anklet")``
      equal unmasked ``pose_check`` across all four poses, and ``make_around`` builds both a bracelet and an anklet
      with all four poses clear.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402
from app.core import (  # noqa: E402
    accessory_band as ab,
    accessory_build as build,
    accessory_pendant as ap,
    accessory_spec as spec,
    glb_mesh,
)
from app.core.garment_shell import top4_weights  # noqa: E402
from app.core.rig_contract import BASE_JOINT_KEYS, norm_bone_name  # noqa: E402

FAIL = []


def check(name, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{name}: {got!r}" + ("" if ok else f" (expected {want!r})"))
    if not ok:
        FAIL.append(name)


# [1] Version & table contract
check("[1] AROUND_VERSION", build.AROUND_VERSION, 3)
check("[1] belt geometry_inputs around", build.geometry_inputs(spec.normalize({"kind": "belt"}))["around"], 3)
check("[1] necklace has no around version", "around" in build.geometry_inputs(spec.normalize({"kind": "necklace"})),
      False)
check("[1] POSE_FOLD_JOINTS", build.POSE_FOLD_JOINTS, {"belt": {"sit": ("leftupleg", "rightupleg")}})
check("[1] poses known and rest unmasked",
      all(p in ap.TEST_POSES and p != "rest" for poses in build.POSE_FOLD_JOINTS.values() for p in poses), True)
check("[1] fold joints are base joints",
      all(j in BASE_JOINT_KEYS for poses in build.POSE_FOLD_JOINTS.values() for js in poses.values() for j in js), True)

# [2] non_fold_faces direct corner-count test
JNAMES_6 = ["mixamorig:Hips", "mixamorig:Spine", "mixamorig:LeftUpLeg", "RightUpLeg"]
DENSE_6 = np.array([
    [0.70, 0.00, 0.30, 0.00],  # v0 -> hips
    [0.10, 0.60, 0.30, 0.00],  # v1 -> spine
    [0.20, 0.00, 0.80, 0.00],  # v2 -> leftupleg (fold)
    [0.49, 0.00, 0.00, 0.51],  # v3 -> rightupleg (fold, 49/51 boundary)
    [0.00, 0.00, 0.90, 0.10],  # v4 -> leftupleg (fold)
    [0.51, 0.00, 0.49, 0.00],  # v5 -> hips (51/49 boundary)
])
FO_6 = np.array([
    [0, 1, 5],  # 0 fold corners -> kept
    [0, 1, 2],  # 1 fold corner (leftupleg) -> kept
    [0, 5, 3],  # 1 fold corner (rightupleg) -> kept
    [0, 2, 4],  # 2 fold corners (leftupleg, leftupleg) -> excluded
    [0, 2, 3],  # 2 fold corners (leftupleg, rightupleg) -> excluded
    [2, 3, 4],  # 3 fold corners -> excluded
], np.int64)
kept_6 = build.non_fold_faces(FO_6, DENSE_6, JNAMES_6, ("leftupleg", "rightupleg"))
check("[2] non_fold_faces keeps <= 1 fold corner", kept_6.tolist(), [[0, 1, 5], [0, 1, 2], [0, 5, 3]])
check("[2] non_fold_faces empty fold list keeps all",
      build.non_fold_faces(FO_6, DENSE_6, JNAMES_6, ()).tolist(), FO_6.tolist())


# [3] Synthetic rigged body through make_around, _poses and pose_check
BELT_NAMES = ["mixamorig:Hips", "mixamorig:Spine", "mixamorig:Spine1", "mixamorig:LeftUpLeg", "mixamorig:LeftLeg"]
BELT_PARENTS = {
    "mixamorig:Spine": "mixamorig:Hips",
    "mixamorig:Spine1": "mixamorig:Spine",
    "mixamorig:LeftUpLeg": "mixamorig:Hips",
    "mixamorig:LeftLeg": "mixamorig:LeftUpLeg",
}
BELT_BONES = {
    "hips": np.array([0.0, 0.93, 0.0]),
    "spine": np.array([0.0, 1.07, 0.0]),
    "spine1": np.array([0.0, 1.20, 0.0]),
    "leftupleg": np.array([0.05, 0.94, 0.05]),
    "leftleg": np.array([0.05, 0.76, 0.05]),
}


def closed_prism(cx, cz, r, ys, k):
    ang = 2 * np.pi * (np.arange(k) + 0.5) / k
    ring = np.c_[cx + r * np.cos(ang), np.zeros(k), cz + r * np.sin(ang)]
    P = np.vstack([ring + [0.0, y, 0.0] for y in ys] + [[[cx, ys[0], cz], [cx, ys[-1], cz]]])
    cb, ct = len(ys) * k, len(ys) * k + 1
    F = []
    for b in range(len(ys) - 1):
        lo, hi = b * k, (b + 1) * k
        for i in range(k):
            j = (i + 1) % k
            F += [(lo + i, hi + i, lo + j), (lo + j, hi + i, hi + j)]
    top = (len(ys) - 1) * k
    for i in range(k):
        j = (i + 1) % k
        F += [(cb, i, j), (ct, top + j, top + i)]
    return P, ab.orient_outward(P, np.asarray(F, np.int64))


def belt_body(upleg_weight: float):
    Pt, Ft = closed_prism(0.0, 0.0, 0.10, [0.88, 0.96, 0.97, 0.98, 0.99, 1.00, 1.01, 1.02, 1.03, 1.24], 64)
    Pl, Fl = closed_prism(0.05, 0.05, 0.09, [0.75, 0.85, 0.90, 0.93, 0.955], 32)
    P = np.vstack([Pt, Pl])
    F = np.vstack([Ft, Fl + len(Pt)])
    J = np.zeros((len(P), 4), np.int64)
    W = np.zeros((len(P), 4), np.float64)
    W[:len(Pt), 0] = 1.0  # Hips on torso
    J[len(Pt):, 0] = 0    # Hips
    J[len(Pt):, 1] = 3    # LeftUpLeg
    W[len(Pt):, 0] = 1.0 - upleg_weight
    W[len(Pt):, 1] = upleg_weight
    return glb_mesh.BodyMesh(positions=P, faces=F, uvs=np.zeros((len(P), 2)),
                             joints=J, weights=W, joint_names=list(BELT_NAMES), joint_positions=dict(BELT_BONES))


def limb_tube_body():
    names = ["mixamorig:Hips", "mixamorig:LeftForeArm", "mixamorig:LeftHand", "mixamorig:LeftLeg", "mixamorig:LeftFoot"]
    parents = {
        "mixamorig:LeftForeArm": "mixamorig:Hips",
        "mixamorig:LeftHand": "mixamorig:LeftForeArm",
        "mixamorig:LeftLeg": "mixamorig:Hips",
        "mixamorig:LeftFoot": "mixamorig:LeftLeg",
    }
    bones = {
        "hips": np.array([0.0, 0.93, 0.0]),
        "leftforearm": np.array([0.40, 1.40, 0.0]),
        "lefthand": np.array([0.65, 1.40, 0.0]),
        "leftleg": np.array([0.10, 0.50, 0.0]),
        "leftfoot": np.array([0.10, 0.10, 0.0]),
    }
    # Wrist cuff around x = 0.625 (y = 1.40, r = 0.03) + ankle cuff around y = 0.135 (x = 0.10, r = 0.04)
    ang = 2 * np.pi * (np.arange(32) + 0.5) / 32
    ring = np.c_[np.zeros(32), 1.40 + 0.03 * np.cos(ang), 0.03 * np.sin(ang)]
    Pw = np.vstack([ring + [0.58, 0.0, 0.0], ring + [0.66, 0.0, 0.0], [[0.58, 1.40, 0.0], [0.66, 1.40, 0.0]]])
    Fw = []
    for i in range(32):
        j = (i + 1) % 32
        Fw += [(i, 32 + i, j), (j, 32 + i, 32 + j), (64, i, j), (65, 32 + j, 32 + i)]
    Fw = ab.orient_outward(Pw, np.asarray(Fw, np.int64))
    Pa, Fa = closed_prism(0.10, 0.0, 0.04, [0.09, 0.135, 0.18], 32)
    P = np.vstack([Pw, Pa])
    F = np.vstack([Fw, Fa + len(Pw)])
    J = np.zeros((len(P), 4), np.int64)
    J[:len(Pw), 0] = 1  # LeftForeArm
    J[len(Pw):, 0] = 3  # LeftLeg
    W = np.zeros((len(P), 4), np.float64)
    W[:, 0] = 1.0
    return (glb_mesh.BodyMesh(positions=P, faces=F, uvs=np.zeros((len(P), 2)),
                              joints=J, weights=W, joint_names=names, joint_positions=bones),
            parents)


real_body_arrays = glb_mesh.body_arrays
real_parents = glb_mesh.skin_joint_parents
ACTIVE = {"body": None, "parents": BELT_PARENTS}

try:
    glb_mesh.body_arrays = lambda _b: ACTIVE["body"]
    glb_mesh.skin_joint_parents = lambda _b: dict(ACTIVE["parents"])
    belt_spec = spec.normalize({"kind": "belt"})

    # [3a] 80 % LeftUpLeg thigh swings into the belt in sit -> unmasked sit is inside, belt build passes
    ACTIVE["body"] = belt_body(0.80)
    body80, dense80, Pw80, Fw80, first80, Fo80 = build._body_context(b"stub")
    check("[3a] outer_wall_faces keeps both prisms", len(Fo80), len(Fw80))
    made80 = build.make_around(b"stub", belt_spec)
    poses80 = made80["metrics"]["poses"]
    check("[3a] belt on 80% LeftUpLeg thigh: all poses clear",
          {p: m["inside_share"] for p, m in poses80.items()},
          {"rest": 0.0, "walk": 0.0, "sit": 0.0, "run": 0.0})
    check("[3a] belt sit gap_min_mm matches rest (~2.0 mm)",
          (poses80["sit"]["gap_min_mm"] == poses80["rest"]["gap_min_mm"], poses80["sit"]["gap_min_mm"] >= 1.95),
          (True, True))

    Jb, Wb, used = top4_weights(dense80)
    Jb = used[Jb]
    heads80 = {norm_bone_name(k): v for k, v in body80.joint_positions.items()}
    unmasked80 = ap.pose_check(Pw80, Fo80, Jb[first80], Wb[first80], made80["V"], made80["J"], made80["W"],
                               list(body80.joint_names), dict(BELT_PARENTS), heads80, kq=build.POSE_KQ)
    check("[3a] unmasked sit had thigh intrusion",
          (unmasked80["sit"]["inside_share"] > 0.0, unmasked80["sit"]["gap_min_mm"] < -ap.INSIDE_M * 1000), (True, True))
    check("[3a] non-sit poses identical to unmasked",
          {p: poses80[p] for p in ("rest", "walk", "run")},
          {p: unmasked80[p] for p in ("rest", "walk", "run")})

    # [3b] 51 % LeftUpLeg / 49 % Hips (thigh-dominated boundary) -> accepted for belt
    ACTIVE["body"] = belt_body(0.51)
    made51 = build.make_around(b"stub", belt_spec)
    check("[3b] 51% LeftUpLeg accepted (sit inside_share 0)", made51["metrics"]["poses"]["sit"]["inside_share"], 0.0)

    # [3c] 49 % LeftUpLeg / 51 % Hips (torso/hip-dominated on the same geometry) -> still refused in sit
    ACTIVE["body"] = belt_body(0.49)
    try:
        build.make_around(b"stub", belt_spec)
        err49 = "no error"
    except ValueError as e:
        err49 = str(e)
    check("[3c] 49% LeftUpLeg / 51% Hips refused in sit",
          err49, "The belt does not fit this body (part of it lies inside in the sit pose)")

    # [3d] Belt already inside the 80 % LeftUpLeg thigh at rest -> rest uses full Fo -> refused
    ACTIVE["body"] = belt_body(0.80)
    V_in_thigh = made80["V"] - np.array([0.0, 0.06, 0.0])
    poses_rest_in = build._poses(b"stub", body80, dense80, Pw80, Fo80, first80,
                                 V_in_thigh, made80["J"], made80["W"], "belt")
    check("[3d] rest still checks thigh faces", poses_rest_in["rest"]["inside_share"] > 0.0, True)
    try:
        build.around_plausible("belt", {**made80["metrics"], "poses": poses_rest_in})
        err_rest = "no error"
    except ValueError as e:
        err_rest = str(e)
    check("[3d] belt inside thigh at rest refused", "rest" in err_rest and "lies inside" in err_rest, True)

    # [3e] Bracelet and anklet pose checks are unchanged (no mask)
    check("[3e] bracelet _poses unmasked",
          build._poses(b"stub", body80, dense80, Pw80, Fo80, first80, made80["V"], made80["J"], made80["W"],
                       "bracelet"),
          unmasked80)
    check("[3e] anklet _poses unmasked",
          build._poses(b"stub", body80, dense80, Pw80, Fo80, first80, made80["V"], made80["J"], made80["W"],
                       "anklet"),
          unmasked80)
    limb_body, limb_parents = limb_tube_body()
    ACTIVE["body"], ACTIVE["parents"] = limb_body, limb_parents
    br = build.make_around(b"stub", spec.normalize({"kind": "bracelet", "side": "left"}))
    ak = build.make_around(b"stub", spec.normalize({"kind": "anklet", "side": "left"}))
    check("[3e] bracelet & anklet builds pass all poses",
          ({p: m["inside_share"] for p, m in br["metrics"]["poses"].items()},
           {p: m["inside_share"] for p, m in ak["metrics"]["poses"].items()}),
          ({"rest": 0.0, "walk": 0.0, "sit": 0.0, "run": 0.0},
           {"rest": 0.0, "walk": 0.0, "sit": 0.0, "run": 0.0}))
finally:
    glb_mesh.body_arrays = real_body_arrays
    glb_mesh.skin_joint_parents = real_parents

print()
print(f"{len(FAIL)} check(s) failed: {FAIL}" if FAIL else "all checks passed")
sys.exit(1 if FAIL else 0)
