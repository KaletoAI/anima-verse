"""Smoke: choker upper-neck region joints and preview/build band-row parity
(``app/core/accessory_band.py``, ``app/core/accessory_build.py``).

Usage: ./.venv/bin/python scripts/smoke_accessory_region_joints.py   (no server, no world; synthetic geometry)

Expected values, derived by hand:

[1] ``REGION_JOINTS`` vs ``AROUND_JOINTS``:
    - ``REGION_JOINTS["choker"] == ("neck", "spine2", "head")``; ``"jaw"`` is in neither ``REGION_JOINTS["choker"]``
      nor ``AROUND_JOINTS["choker"]``.
    - Every ``AROUND_JOINTS`` set is a subset of ``BASE_JOINT_KEYS`` (``around_plausible`` runs after
      ``accessory_mesh.fold_to_base`` folds non-base extension bones onto their base-skeleton ancestors).
    - Across all 7 shared keys (``belt``, ``choker``, ``strap:thigh``, ``strap:upper_arm``, ``strap:chest``,
      ``anklet``, ``bracelet``), every base-skeleton joint in ``REGION_JOINTS[k]`` (with ``{side}`` expanded to
      ``left`` / ``right``) is in ``AROUND_JOINTS[k]``; for every non-extension key (all except ``strap:chest``),
      every expanded ``REGION_JOINTS`` entry is directly in ``AROUND_JOINTS[k]``.

[2] Synthetic neck rig — a closed 64-sided vertical prism of circumradius R = 0.05 m (apothem R · cos(pi/64) =
    0.05 · 0.9987955 = 0.0499398 m; corners at odd multiples of pi/64 so none of the 96 rays at pi·m/48 meets an
    edge), Neck at (0, 1.40, 0) -> Head at (0, 1.50, 0) (axis +Y; choker height-0 centre = 1.40 + 0.45 · 0.10 =
    1.445 m). Vertex rings at ys = [1.380, 1.448, 1.450, 1.472, 1.474, 1.520] carry one-hot weights on
    [Neck, Neck, Head, Head, Jaw, Jaw]:
    - With the old ``("neck", "spine2")``: ``dominant_faces`` keeps all side faces on 1.380..1.448, only the lower
      triangles on 1.448..1.450, and 0 faces above y = 1.450.
    - With ``REGION_JOINTS["choker"] = ("neck", "spine2", "head")``: ``dominant_faces`` keeps all side faces on
      1.380..1.472 (Neck + Head), only the lower triangles on 1.472..1.474, and 0 faces above y = 1.474 (Jaw stays
      excluded).

    [2a] ``surface_radius`` agreement at ``height_cm = 0.2``, default ``width_cm = 1.5`` (centre y = 1.447 m,
         ``band_rows`` offsets [-0.0075, -0.00375, 0.0, +0.00375, +0.0075] -> y = [1.4395, 1.44325, 1.4470, 1.45075,
         1.4545]):
         - Without ``"head"``: ``[0.0]`` (y = 1.4470, on Neck) hits all 96 rays -> accepted, shape (1, 96);
           ``band_rows`` misses all 96 rays on rows 3 and 4 (y = 1.45075, 1.4545 > 1.450, on Head) -> 2/5 = 40 % >
           ``MAX_MISSING_SHARE`` (25 %) -> raises ``"The choker was not found on this body (40% of the section is
           missing)"``.
         - With ``REGION_JOINTS["choker"]`` (``"head"`` included): ``band_rows`` hits all 5 × 96 rays -> accepted,
           shape (5, 96).

    [2b] ``preview_rings`` on Head-dominant upper neck (``height_cm = 1.5``, default ``width_cm = 1.5``):
         - Centre y = 1.445 + 0.015 = 1.460 m; the 5 ``band_rows`` lie at y = [1.4525, 1.45625, 1.4600, 1.46375,
           1.4675], all strictly inside the Head-dominant band 1.450..1.472 (0 % missing).
         - ``preview_rings`` draws its 96-point ring from the CENTRE row (index ``len(offsets) // 2 == 2``, offset
           0.0, y = 1.460), with ``radius_m = 1.5 / 200 = 0.0075`` m.
         - Every ray hits a prism facet at t in [0.05 · cos(pi/64), 0.05] = [0.0499398, 0.0500000]; ``smooth_up``
           (convex average + ``maximum(s, t)``) keeps row 2 in [0.0499398, 0.0500000]; adding ``ab.GAP_M = 0.002``
           gives [0.0519398, 0.0520000]; ``np.round(..., 5)`` shifts x and z by at most +-0.5e-5 m (+-0.71e-5 m
           radially), so all 96 radii ``hypot(x, z)`` lie in [0.05 · cos(pi/64) + 0.002 - 2e-5, 0.05 + 0.002 + 2e-5]
           and y == 1.46 everywhere.

    [2c] Preview/build refusal parity above Head skin (``height_cm = 2.5``, ``width_cm = 2.0``):
         - Centre y = 1.470 m; ``band_rows`` = [1.460, 1.465, 1.470, 1.475, 1.480].
         - Single-row ``[0.0]`` (y = 1.470, on Head skin) still hits all 96 rays (0 % missing).
         - Full ``band_rows``: rows 0..2 hit Head skin; rows 3..4 (y = 1.475, 1.480 > 1.474, on excluded Jaw skin)
           miss all 96 rays -> 2/5 = 40 % missing. Both ``preview_rings`` and ``make_around`` raise ``ValueError``
           with the identical text ``"The choker was not found on this body (40% of the section is missing)"``.

[3] Tube kinds keep ``[0.0]`` in ``preview_rings``: a left bracelet (LeftForeArm (0.40, 1.40, 0) -> LeftHand
    (0.65, 1.40, 0), centre x = 0.625) on a 1.4 cm wrist cuff (x = 0.618..0.632, narrower than the 4.0 cm default
    ``band.width_cm``) measures only ``[0.0]`` -> 1 ring of 96 points, ``radius_m = 0.00125`` (2.5 mm / 2000).
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="smoke_accessory_region_joints_")
os.environ["STORAGE_DIR"] = TMP
from app.core import paths  # noqa: E402

paths.init(TMP)
import numpy as np  # noqa: E402
import app.models.character as mc  # noqa: E402
from app.core import accessory_band as ab, accessory_build as build, accessory_spec as spec, glb_mesh  # noqa: E402
from app.core.rig_contract import BASE_JOINT_KEYS  # noqa: E402

FAIL = []


def check(name, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{name}: {got!r}" + ("" if ok else f" (expected {want!r})"))
    if not ok:
        FAIL.append(name)


def expand_sides(joints):
    out = set()
    for j in joints:
        if "{side}" in j:
            out.update(j.format(side=s) for s in ("left", "right"))
        else:
            out.add(j)
    return out


# [1] REGION_JOINTS vs AROUND_JOINTS guard
check("[1] choker region joints", ab.REGION_JOINTS["choker"], ("neck", "spine2", "head"))
check("[1] jaw excluded from choker",
      ("jaw" in ab.REGION_JOINTS["choker"], "jaw" in build.AROUND_JOINTS["choker"]), (False, False))
shared = sorted(set(ab.REGION_JOINTS) & set(build.AROUND_JOINTS))
check("[1] shared region/around keys", shared,
      ["anklet", "belt", "bracelet", "choker", "strap:chest", "strap:thigh", "strap:upper_arm"])
check("[1] AROUND_JOINTS all base joints",
      {k: sorted(v - BASE_JOINT_KEYS) for k, v in build.AROUND_JOINTS.items() if v - BASE_JOINT_KEYS}, {})
check("[1] every base REGION joint in AROUND_JOINTS",
      {k: sorted((expand_sides(ab.REGION_JOINTS[k]) & BASE_JOINT_KEYS) - build.AROUND_JOINTS[k])
       for k in shared if (expand_sides(ab.REGION_JOINTS[k]) & BASE_JOINT_KEYS) - build.AROUND_JOINTS[k]}, {})
direct_keys = [k for k in shared if k != "strap:chest"]
check("[1] non-extension kinds subset of AROUND_JOINTS",
      {k: sorted(expand_sides(ab.REGION_JOINTS[k]) - build.AROUND_JOINTS[k])
       for k in direct_keys if expand_sides(ab.REGION_JOINTS[k]) - build.AROUND_JOINTS[k]}, {})
check("[1] chest strap extras are non-base extension joints",
      bool((expand_sides(ab.REGION_JOINTS["strap:chest"]) - build.AROUND_JOINTS["strap:chest"]) & BASE_JOINT_KEYS),
      False)


# [2] / [3] Synthetic rigged prisms for surface_radius, preview_rings, and make_around
NAMES = ["mixamorig:Hips", "mixamorig:Spine", "mixamorig:Spine1", "mixamorig:Spine2",
         "mixamorig:Neck", "mixamorig:Head", "Jaw", "mixamorig:LeftForeArm", "mixamorig:LeftHand"]
PARENTS = {"mixamorig:Spine": "mixamorig:Hips", "mixamorig:Spine1": "mixamorig:Spine",
           "mixamorig:Spine2": "mixamorig:Spine1", "mixamorig:Neck": "mixamorig:Spine2",
           "mixamorig:Head": "mixamorig:Neck", "Jaw": "mixamorig:Head",
           "mixamorig:LeftForeArm": "mixamorig:Spine2", "mixamorig:LeftHand": "mixamorig:LeftForeArm"}
BONES = {"hips": np.array([0.0, 0.90, 0.0]), "spine": np.array([0.0, 1.10, 0.0]),
         "spine1": np.array([0.0, 1.20, 0.0]), "spine2": np.array([0.0, 1.30, 0.0]),
         "neck": np.array([0.0, 1.40, 0.0]), "head": np.array([0.0, 1.50, 0.0]),
         "jaw": np.array([0.0, 1.51, 0.03]), "leftforearm": np.array([0.40, 1.40, 0.0]),
         "lefthand": np.array([0.65, 1.40, 0.0])}


def neck_prism(r=0.05, k=64):
    ys = [1.380, 1.448, 1.450, 1.472, 1.474, 1.520]
    ring_joints = [4, 4, 5, 5, 6, 6]  # Neck, Neck, Head, Head, Jaw, Jaw
    ang = 2 * np.pi * (np.arange(k) + 0.5) / k
    circle = np.c_[r * np.cos(ang), np.zeros(k), r * np.sin(ang)]
    P = np.vstack([circle + [0.0, y, 0.0] for y in ys] + [[[0.0, ys[0], 0.0], [0.0, ys[-1], 0.0]]])
    cb, ct = len(ys) * k, len(ys) * k + 1
    F = []
    for band_i in range(len(ys) - 1):
        lo, hi = band_i * k, (band_i + 1) * k
        for i in range(k):
            j = (i + 1) % k
            F += [(lo + i, hi + i, lo + j), (lo + j, hi + i, hi + j)]
    top_ring = (len(ys) - 1) * k
    for i in range(k):
        j = (i + 1) % k
        F += [(cb, i, j), (ct, top_ring + j, top_ring + i)]
    F = ab.orient_outward(P, np.asarray(F, np.int64))
    J = np.zeros((len(P), 4), np.int64)
    for idx, ji in enumerate(ring_joints):
        J[idx * k:(idx + 1) * k, 0] = ji
    J[cb, 0], J[ct, 0] = 4, 6
    W = np.zeros((len(P), 4))
    W[:, 0] = 1.0
    return glb_mesh.BodyMesh(positions=P, faces=F, uvs=np.zeros((len(P), 2)),
                             joints=J, weights=W, joint_names=list(NAMES), joint_positions=dict(BONES))


def wrist_prism(r=0.03, x0=0.618, x1=0.632, k=32):
    ang = 2 * np.pi * (np.arange(k) + 0.5) / k
    ring = np.c_[np.zeros(k), 1.40 + r * np.cos(ang), r * np.sin(ang)]
    P = np.vstack([ring + [x0, 0.0, 0.0], ring + [x1, 0.0, 0.0], [[x0, 1.40, 0.0], [x1, 1.40, 0.0]]])
    cb, ct = 2 * k, 2 * k + 1
    F = []
    for i in range(k):
        j = (i + 1) % k
        F += [(i, k + i, j), (j, k + i, k + j), (cb, i, j), (ct, k + j, k + i)]
    F = ab.orient_outward(P, np.asarray(F, np.int64))
    J = np.zeros((len(P), 4), np.int64)
    J[:, 0] = 7  # LeftForeArm
    W = np.zeros((len(P), 4))
    W[:, 0] = 1.0
    return glb_mesh.BodyMesh(positions=P, faces=F, uvs=np.zeros((len(P), 2)),
                             joints=J, weights=W, joint_names=list(NAMES), joint_positions=dict(BONES))


cdir = Path(TMP) / "char"
(cdir / "model3d").mkdir(parents=True)
(cdir / "model3d" / "base1.glb").write_bytes(b"stub")

real_body_arrays = glb_mesh.body_arrays
real_parents = glb_mesh.skin_joint_parents
real_get_cdir = mc.get_character_dir
real_current_base = build._current_base

ACTIVE = {"body": neck_prism()}

try:
    glb_mesh.body_arrays = lambda _b: ACTIVE["body"]
    glb_mesh.skin_joint_parents = lambda _b: dict(PARENTS)
    mc.get_character_dir = lambda _c: cdir
    build._current_base = lambda _c, _p: ("base1", "SHA1")

    # [2a] surface_radius: [0.0] vs band_rows, without vs with "head" in REGION_JOINTS
    _body, dense, Pw, Fw, first, _Fo = build._body_context(b"stub")
    raised = spec.normalize({"kind": "choker", "band": {"height_cm": 0.2}})
    fr_r = ab.frame(raised, ACTIVE["body"].joint_positions)
    rows_r = ab.band_rows(fr_r, float(raised["band"]["width_cm"]) / 100.0)
    Fb_old = ab.dominant_faces(Fw, dense[first], ACTIVE["body"].joint_names, ("neck", "spine2"))
    Fb_new = ab.dominant_faces(Fw, dense[first], ACTIVE["body"].joint_names, ab.joints_for(raised, ""))
    s_single_old = ab.surface_radius(Pw, Fb_old, [], fr_r, [0.0], reach=ab.REACH_M["choker"], what="choker")
    check("[2a] old joints [0.0] accepts", s_single_old["t"].shape, (1, 96))
    want_miss = "The choker was not found on this body (40% of the section is missing)"
    try:
        ab.surface_radius(Pw, Fb_old, [], fr_r, rows_r, reach=ab.REACH_M["choker"], what="choker")
        old_rows_err = "no error"
    except ValueError as e:
        old_rows_err = str(e)
    check("[2a] old joints band_rows refuses", old_rows_err, want_miss)
    s_rows_new = ab.surface_radius(Pw, Fb_new, [], fr_r, rows_r, reach=ab.REACH_M["choker"], what="choker")
    check("[2a] new REGION_JOINTS band_rows accepts", s_rows_new["t"].shape, (5, 96))

    # [2b] preview_rings on Head-dominant upper neck (+1.5 cm): drawn from centre row len(offsets) // 2
    good = spec.normalize({"kind": "choker", "band": {"height_cm": 1.5}})
    prev = build.preview_rings("Puppet", good, profile={})
    ring_pts = np.asarray(prev["rings"], float)
    pts = ring_pts[0]
    rad = np.hypot(pts[:, 0], pts[:, 2])
    check("[2b] preview_rings shape & radius_m", (ring_pts.shape, prev["radius_m"], prev["landmarks"]),
          ((1, 96, 3), 0.0075, {"centre": {"centre": [0.0, 1.46, 0.0]}}))
    check("[2b] preview_rings centre-row height", bool(np.allclose(pts[:, 1], 1.46, atol=1e-5)), True)
    lo_r = 0.05 * np.cos(np.pi / 64) + ab.GAP_M - 2e-5
    hi_r = 0.05 + ab.GAP_M + 2e-5
    check("[2b] preview_rings ring radii on Head skin",
          (rad.shape, bool(np.all((rad >= lo_r) & (rad <= hi_r)))), ((96,), True))

    # [2c] Partial-band miss onto Jaw skin (+2.5 cm, width 2.0 cm): [0.0] hits, preview_rings & make_around both refuse
    bad = spec.normalize({"kind": "choker", "band": {"height_cm": 2.5, "width_cm": 2.0}})
    fr_b = ab.frame(bad, ACTIVE["body"].joint_positions)
    s_bad_single = ab.surface_radius(Pw, Fb_new, [], fr_b, [0.0], reach=ab.REACH_M["choker"], what="choker")
    check("[2c] [0.0] alone still hits at y 1.470", s_bad_single["t"].shape, (1, 96))
    try:
        build.preview_rings("Puppet", bad, profile={})
        prev_err = "no error"
    except ValueError as e:
        prev_err = str(e)
    try:
        build.make_around(b"stub", bad)
        make_err = "no error"
    except ValueError as e:
        make_err = str(e)
    check("[2c] preview_rings refuses partial-band miss", prev_err, want_miss)
    check("[2c] make_around refuses with identical text", make_err, prev_err)

    # [3] Tube kinds keep single centre row [0.0] in preview_rings
    ACTIVE["body"] = wrist_prism()
    bracelet = spec.normalize({"kind": "bracelet", "side": "left"})
    check("[3] bracelet default band.width_cm stays 4.0", bracelet["band"]["width_cm"], 4.0)
    prev_b = build.preview_rings("Puppet", bracelet, profile={})
    check("[3] bracelet preview_rings shape & radius_m",
          (np.asarray(prev_b["rings"]).shape, prev_b["radius_m"]), ((1, 96, 3), 0.00125))
finally:
    glb_mesh.body_arrays = real_body_arrays
    glb_mesh.skin_joint_parents = real_parents
    mc.get_character_dir = real_get_cdir
    build._current_base = real_current_base

print()
print(f"{len(FAIL)} check(s) failed: {FAIL}" if FAIL else "all checks passed")
sys.exit(1 if FAIL else 0)
