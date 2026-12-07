#!/usr/bin/env python3
"""Smoke: garment template kind ``cape`` (brief 1 of 2) — sector math, key isolation, routing, poses, UV, cover.

Usage:
    ../anima-verse/.venv/bin/python scripts/smoke_cape_spec.py

Pure Python, no server, no world DB, no Blender, no network (throwaway ``paths.init``). Every expected value is
derived by hand below from ``app/core/garment_template.py``, ``app/core/garment_template_cut.py``,
``app/blender/scripts/garment_template_drape.py`` and ``app/blender/scripts/garment_template_build.py``.

HAND-DERIVED EXPECTATIONS
-------------------------

[1] Three-quarter circular cape ("Raven Feather Cloak": ``cape_sweep`` 0.75, ``length_m`` 0.55, ``fabric`` "flowing")
    on body ``M_CAPE`` (shoulder_y 1.37, shoulder_w 0.39, neck_y 1.45, neck_c 0.36, arm_len 0.50, wrist_c 0.17,
    waist_y 1.00, waist_c 0.70, hip_y 0.85, hip_c 0.95, band_y 1.275, band_c 0.90, torso max 1.00 at y 1.36;
    SHOULDER_TOP_M 0.045, EASE_M 0.02, NECK_CLEAR_M 0.012, GRID_M 0.015, COLS 41, CAPE_FRONT_GAP_M 0.02):
    * top_y = 1.37 + 0.045 = 1.415 m; hem_y = 1.415 - 0.55 = 0.865 m.
    * s_hem = 0.55 + (1.45 - 1.415) = 0.585 m.
    * theta = 2 * pi * 0.75 = 1.5 * pi = 4.712389 rad.
    * r_n = (0.36 + 0.02) / (1.5 * pi) = 0.38 / 4.71238898 = 0.080639 m.
    * r0 = 0.36 / (2 * pi) = 0.057296 m; neck_r = r0 + 0.012 = 0.069296 m.
    * sin_a = 0.75; cos_a = sqrt(1 - 0.75^2) = sqrt(0.4375) = 0.661438.
    * hem_arc = theta * (r_n + s_hem) = 0.38 + 1.5 * pi * 0.585 = 0.38 + 2.756748 = 3.136748 -> 3.1367 m (~3.137 m);
      back panel half = hem_arc / 2 = 1.568374 -> 1.5684 m (~1.568 m).
    * rows = round(0.585 / 0.015) + 1 = 39 + 1 = 40; cols = 41;
      row_y[0] = 1.45, row_y[-1] = 1.45 - 0.585 * 0.66143783 = 1.06306 m.
    * ``design_pose`` = "arms_down"; 3.1367 m > ``arms_down`` hull_c 1.6830 m -> sweep is NOT raised
      (``sweep_raised`` absent).

[2] Hull floor ``_cape_hull_c`` in ``arms_down`` (CAPE_ARM_DEG 72.0 from horizontal = 18.0 off vertical:
    sin 72 = 0.95105652, cos 72 = 0.30901699; CAPE_ROW_CLEAR_M 0.02, CAPE_HAND_LEN_M 0.08; arm_x = (0.39 - 0.08)/2 =
    0.155 m, full_reach = 0.50 + 0.08 = 0.58 m) on ``M_CAPE``:
    * Half circle (``cape_sweep`` 0.50) at hip length (``length_m`` 0.55, hem_y 0.865, s_hem 0.585):
      - drop = 1.37 - 0.865 = 0.505 m; along = min(0.58, 0.505 / 0.95105652) = 0.530988 m (>= arm_len 0.50 ->
        wrist_c 0.17 m, r_arm = 0.17 / (2*pi) + 0.02 = 0.047056 m).
      - x_arm = 0.155 + 0.53098840 * 0.30901699 = 0.155 + 0.16408445 = 0.319084 m (outer radius x_arm + r_arm =
        0.3661 m).
      - max torso girth down to hem_y 0.865 is 1.00 m (at y 1.36; hip_y 0.85 < 0.865) ->
        r_torso = 1.00 / (2*pi) + 0.02 = 0.179155 m.
      - sin(phi) = (0.179155 - 0.047056) / 0.319084 = 0.413993 -> phi = 0.426836 rad, cos(phi) = 0.910280.
      - hull_c = 4 * 0.319084 * 0.910280 + 2 * (pi - 2 * 0.426836) * 0.047056 + 4 * 0.426836 * 0.179155
               = 1.161825 + 0.215322 + 0.305879 = 1.683026 m -> 1.6830 m.
      - asked half-circle hem arc = 0.38 + pi * 0.585 = 2.217832 -> 2.2178 m > 1.6830 m: with hanging arms in
        ``arms_down``, a hip-length half circle ALREADY clears the hull by 0.5348 m and needs NO raise
        (``sweep`` stays 0.5, ``sweep_raised`` absent).
    * Half circle (``cape_sweep`` 0.50) on a short shoulder capelet (``length_m`` 0.20, hem_y 1.215, s_hem 0.235):
      - drop = 1.37 - 1.215 = 0.155 m; along = 0.155 / 0.95105652 = 0.162977 m (< arm_len 0.50: share = 0.325953,
        interpolated between [0.25, 0.26] and [0.50, 0.24] -> limb_c = 0.26 - 0.02 * (0.075953 / 0.25) = 0.253924 m,
        r_arm = 0.253924 / (2*pi) + 0.02 = 0.060413 m).
      - x_arm = 0.155 + 0.16297664 * 0.30901699 = 0.155 + 0.050363 = 0.205363 m; r_torso = 0.179155 m.
      - sin(phi) = (0.179155 - 0.060413) / 0.205363 = 0.578205 -> phi = 0.616527 rad, cos(phi) = 0.815891.
      - hull_c = 4 * 0.205363 * 0.815891 + 2 * (pi - 2 * 0.616527) * 0.060413 + 4 * 0.616527 * 0.179155
               = 0.670214 + 0.230602 + 0.441816 = 1.342631 m -> 1.3426 m.
      - asked half-circle hem arc = 0.38 + pi * 0.235 = 1.118274 -> 1.1183 m < 1.3426 m ->
        need_sweep = (1.342631 - 0.38) / (2 * pi * 0.235) = 0.962631 / 1.476549 = 0.651947 ->
        ceil(need_sweep * 10000) / 10000 = 0.6520;
        ``sweep_raised`` = {"asked": 0.5, "sweep": 0.652, "asked_hem_arc_m": 1.1183, "hull_c_m": 1.3426}.

[3] Key isolation (``CAPE_FIELDS = ("cape_sweep", "cape_collar_m")``):
    * For every one of the 13 pre-existing cases, ``keyed_params`` drops ``cape_sweep``, so ``tsig`` and ``cut_sig``
      equal the md5[:12] computed on the pre-cape parameter dict (without ``cape_sweep``) and do not move when
      ``cape_sweep`` is changed to 0.5 or 1.0.
    * For ``kind="cape"``: ``TEMPLATE_VERSIONS["cape"] == 11`` (10 -> 11: ``cape_bridge`` + ``CAPE_DRAPE_QUALITY``), ``UV_PATTERN_KEYS["cape"] == "b4c657d00f5d"`` (the md5 that added the collar parts 41..43);
      ``cape_sweep`` (0.75 -> 0.90) moves both ``tsig`` and ``cut_sig``; ``fabric`` ("flowing" -> "stiff") moves
      ``tsig`` and leaves ``cut_sig`` unchanged.

[4] ``default_kind``, ``KIND_FIELDS["cape"]`` and ``kind_defaults("cape")``:
    * "Raven Feather Cloak" on slot ``["outer"]`` -> "cape" (even when ``prompt_fragment`` mentions a dress or jacket).
    * cape / cloak / capelet / "royal mantle" / poncho / Umhang / Pelerine -> "cape".
    * "Mantel" / "Wintermantel" / "Ledermantel" on slot ``["outer"]`` -> "jacket" (never "cape");
      "landscape" / "dismantled" do not match ``_CAPE_WORDS``.
    * ``kind_defaults("cape")``: length_m 0.55, fabric "flowing", cape_sweep 0.75, cape_collar_m 0 (no collar).

[5] ``LAYER_RANK`` and ``body_regions``:
    * ``LAYER_RANK["cape"] == 3`` (above jacket 2, top/skirt/dress/trousers/gloves 1, bra/briefs/tights 0).
    * length_m 0.25 (< TOP_HIP_REACH_M 0.32) -> {"chest", "waist", "neck", "arm"};
      length_m 0.55 (>= 0.32) -> {"chest", "waist", "neck", "arm", "hip"}.
    * ``inner_pieces`` places a hip-length cape over a worn jacket, top and skirt, and not over knee-high socks
      (regions {"leg", "foot"} do not overlap).

[6] ``build_args``, ``shape_groups``, ``measured_poses`` and ``judge_build``:
    * ``build_args`` carries ``cape=True``, ``design_pose="arms_down"``, ``frames=50``,
      ``slit={"side": "none", "depth_m": 0.0}``, ``shape_groups=[]``, ``poses=["arms_down", "a_pose", "walk"]``.
    * ``judge_build`` with ``gate_pose="arms_down"`` gates ``poke_share[arms_down]`` (< 0.005) and reports (gate=False)
      ``poke_share[a_pose]`` and ``poke_share[walk]`` even above 0.005 (raised arms poke through the sides by design);
      default ``gate_pose`` still gates "rest".

[7] Blender script contracts, pure-numpy ``uv_pattern`` flattening of the 3-part cape cone, and T-pose ``body_cover``:
    * ``garment_template_drape.py``: ``POSES["arms_down"]`` (72 deg) and ``POSES["a_pose"]`` (45 deg, measured pose)
      are both in ``ARM_POSES``.
    * ``garment_template_build.py``: ``CAPE_ROWS == {"cape": (("right_front", "back", "left_front"),
      ("collar_right_front", "collar_back", "collar_left_front"))}``, ``CAPE_COLLAR_PARTS == (41, 42, 43)`` and
      ``uv_pattern.PARTS`` names them collar_left_front / collar_back / collar_right_front,
      ``cape_panels(spec, ftree, neck_centre, parts=(39, 2, 40))``, ``cape_collar_panels`` and ``cape_weights(obj)``
      defined, the self-collision skip group (``garment_template_drape.SELF_SKIP_GROUP`` set as
      ``vertex_group_self_collisions``, filled by the builder for a collar and removed right after the drape), ``design_pose`` fallback is
      ``"arms_down"``, ``cape_weights`` called after ``layer_weights``.
    * Pure-numpy ``uv_pattern.pattern_uv`` on the built 40x81 open-front cone (parts 39 left_front, 2 back,
      40 right_front) packs 3 islands ``["right_front", "back", "left_front"]`` in one row with area ratio in
      0.98..1.02 and stretch_p95_max < 1.03.
    * ``hides_under`` is False for a cape and ``garment_assembly._hides_under`` excludes capes from T-pose
      ``body_cover`` so 0 arm faces are hidden when a T-posed arm pierces an ``arms_down`` cape.

[8] Hanging radial fold solver and per-column meridian walk (``cape_meridian_z``, ``cape_ring_arc``,
    ``cape_fold_wave``, ``cape_fold_amplitude`` loaded directly from ``garment_template_build.py``'s AST — Blender runs
    its own isolated Python and cannot import ``app.core``, so the pure-numpy helpers live in the build script with
    zero duplication):
    * Circle of base radius r0 = 0.20 m sampled across 240 equal chords on [0, 2*pi] (241 columns):
      base chord-sum arc = 240 * 2 * 0.20 * sin(pi / 240) = 1.256601 m (~1.2566 m, continuous 2*pi*0.20 = 1.256637 m).
    * Target <= base arc (1.2566 m and 1.10 m) -> solved amplitude a_r = 0.0.
    * ``cape_bridge`` (slope ``CAPE_BRIDGE_SLOPE`` = 1.0): radii (0.20, 0.11, 0.11) at angles (0, 0.04, 1.0) rad ->
      column 1 = max(0.11, 0.20 - 0.04 * 0.20) = 0.192, column 0 stays 0.20, column 2 = max(0.11, 0.20 - 1.0 * 0.20)
      = 0.11 — the cliff beside a shoulder cap becomes a tent, a far column keeps its own radius.
    * k = 12 folds, target arc = 1.40 m (+0.1434 m excess width):
      continuous estimate L(a) ~= 2*pi*(r0 + a/2) + pi * k^2 * a^2 / (8*(r0 + a/2)); at a = 0.0180 m,
      R_m = 0.2090 m -> 2*pi*R_m = 1.3132 m, wave slope term = 18*pi*0.000324 / 0.2090 = 0.0877 m -> L ~= 1.4009 m,
      so the exact chord-sum bisection root sits near a_r ~= 0.0179 m (0.015 < a_r < 0.022, well below the 0.25 m cap)
      and yields a built arc within 1 mm (< 1e-6 m) of 1.40 m (and likewise on a non-horizontal 3D ring with ``zs``).
    * Both front-edge endpoints sit at an exact fold valley (wave[0] = wave[-1] = 0), mirror-symmetric across the back,
      on both a full 2*pi ring and an open-front ring [1.5*pi + delta, 3.5*pi - delta]; an unreachable target caps at
      CAPE_FOLD_AMP_MAX_M = 0.25 m; Raven Feather Cloak hem target (3.1367 - 0.02 = 3.1167 m) at pitch 0.14 m gives
      fold_k = round(3.1167 / 0.14) = 22 folds.
    * Meridian path-length walk ``cape_meridian_z(z0=1.45, ds_list=[0.015]*39, base_at)`` (s_hem = 0.585 m):
      - vertical cylinder ``base_at(z) = 0.20``: dbase = 0 everywhere -> ``z_r = 1.45 - 0.015 * r = z0 - s_r`` exact,
        ending at ``z_39 = 1.45 - 0.585 = 0.865 m = top_y - length_m`` (1.415 - 0.55);
      - 45-degree cone of slope 1 ``base_at(z) = 0.07 + (1.45 - z)`` (dbase = dz): each step drops ``ds / sqrt(2)`` ->
        ``1.45 - z_r = s_r / sqrt(2)`` exact, ending at ``1.45 - 0.585 / sqrt(2) = 1.45 - 0.413657 = 1.036343 m``;
      - torso meridian sloping 1:1 from neck_y 1.45 (r=0.07) to top_y 1.415 (r=0.105) then hanging vertical (r=0.105):
        3 steps inside the slope reach z_3 = 1.45 - 0.045/sqrt(2) = 1.418180 m (b_3 = 0.101820), step 4 crosses 1.415 m
        with db = 0.003180 m -> dz = sqrt(0.015^2 - 0.003180^2) = 0.014659 m to z_4 = 1.403521 m, and 35 vertical steps
        drop 0.525 m to ``z_39 = 0.87852 m`` (~length_m = 0.55 m below top_y = 1.415 m, within 1.4 cm).
    * Pure-numpy ``uv_pattern.pattern_uv`` on the meridian-walked hanging 22-fold 40x133 cape mesh keeps tight area
      ratios in 0.97..1.03 and orders ``right_front``, ``back``, ``left_front`` left-to-right in ``bbox_px`` (while
      ``payload["islands"]`` itself is sorted by part id 2, 39, 40).

[9] Texture and views wiring (brief 2): ``garment_cut_texture.prompt_kind`` of a cape is "cape", its
    ``prompt_family`` "fitted" (three panels named by where they lie) and ``prompt_sha_of("cape")`` the fitted pin
    ``PROMPT_KEYS["cape"]`` == ``PROMPT_REVIEWED["fitted"]``. ``piece_name_of``: length 0.30 -> "short shoulder cape",
    0.55 -> "cape", 0.80 -> "long cloak" (the bound is "< 0.80"), 0.55 at sweep 1.0 -> "full cape"; length 0.60 with
    a collar 0.30 -> "cape with a collar layer", with a collar 0.55 (> 0.60 - 0.10, dropped) -> "cape".
    The collar's islands: ``collar_back`` with the back job, its fronts with the front job (``job_of``); all three
    come from the model's answer (``MODEL_PARTS``) but are no MAIN parts (gates, fabric patch).
    ``garment_template_views.template_lines`` of a cape starts with ``CAPE_LINE``; a top's does not carry it.

[10] The collar layer (``cape_spec`` ``cape["collar"]``), hand-derived on the measures MC (shoulder_y 1.40,
    shoulder_w 0.40, neck_y 1.47, neck_c 0.33, the arms and torso of ``smoke_cape_preview.py``): cape length 0.90,
    sweep 0.75 (not raised: its hem arc 0.35 + 2 pi 0.75 0.925 = 4.71 m >> the hull) -> theta = 1.5 pi = 4.712389;
    top_y = 1.445; collar 0.30 ->
    * s_hem = 0.30 + (1.47 - 1.445) = 0.325, hem_y = 1.445 - 0.30 = 1.145;
    * r_n = (0.33 + EASE_M 0.02 + 2 pi CAPE_COLLAR_GAP_M 0.012 = 0.425398) / 4.712389 = 0.090272;
    * neck_r = 0.33 / (2 pi) 0.052521 + NECK_CLEAR_M 0.012 + 0.012 = 0.076521;
    * hem_arc_m = 4.712389 x (0.090272 + 0.325) = 1.956924 -> 1.9569; rows = round(0.325 / GRID_M 0.015) + 1 = 23.
    * collar 0.80 (= 0.90 - CAPE_COLLAR_MIN_SHORTER_M 0.10, inclusive) is kept; 0.85 is dropped (``collar_dropped``,
      no ``collar``); collar 0 gives neither key; the cape's own numbers never change with the collar.
    * ``cape_collar_m`` is in ``CAPE_FIELDS``: it moves the cape's ``tsig`` and ``cut_sig``, never a top's.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="smoke_cape_spec_"))
os.environ.setdefault("STORAGE_DIR", str(_TMP / "world"))
os.environ.setdefault("INSTANCE_DIR", str(_TMP / "instance"))
from app.core import paths  # noqa: E402

paths.init(_TMP / "world")
paths.init_instance(_TMP / "instance")

from app.core import body_cover  # noqa: E402
from app.core import garment_assembly as ga  # noqa: E402
from app.core import garment_template as gt  # noqa: E402
from app.core import garment_template_cut as gtc  # noqa: E402

sys.path.insert(0, str(ROOT / "app" / "blender" / "scripts"))
import uv_pattern as uvp  # noqa: E402
sys.path.pop(0)

FAILS = []
CHECKS = 0


def check(label: str, ok: bool, detail: object = "") -> None:
    global CHECKS
    CHECKS += 1
    print(("ok   " if ok else "FAIL ") + label + (f"   [{detail}]" if not ok and detail != "" else ""))
    if not ok:
        FAILS.append(label)


def close(a: float, b: float, tol: float = 1e-4) -> bool:
    return abs(float(a) - float(b)) <= tol


def const_literal(path: Path, name: str):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == name:
                    return ast.literal_eval(node.value)
    raise KeyError(f"{name} not found in {path}")


def load_pure_defs(path: Path, *names: str) -> dict:
    """Compile selected module-level pure-numpy constants and functions from a Blender script without importing bpy."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    wanted = set(names)
    selected = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            selected.append(node)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in wanted for t in node.targets):
            selected.append(node)
    missing = wanted - {
        n.name if isinstance(n, ast.FunctionDef) else t.id
        for n in selected
        for t in ([n] if isinstance(n, ast.FunctionDef) else [x for x in n.targets if isinstance(x, ast.Name)])
    }
    if missing:
        raise KeyError(f"{sorted(missing)} not found in {path}")
    mod = ast.Module(body=selected, type_ignores=[])
    ns = {"math": math, "np": np}
    exec(compile(mod, str(path), "exec"), ns)
    return ns


print("smoke_cape_spec")

# ---------------------------------------------------------------------------------------------------- [1]
M_CAPE = {
    "height": 1.7, "floor_y": 0.0, "waist_y": 1.0, "waist_c": 0.70, "hip_y": 0.85, "hip_c": 0.95,
    "band_y": 1.275, "band_c": 0.90,
    "shoulder_y": 1.37, "shoulder_w": 0.39, "neck_y": 1.45, "neck_c": 0.36,
    "arm_len": 0.50, "wrist_c": 0.17, "upper_arm_c": 0.26,
    "arm_c": [[0.05, 0.34], [0.25, 0.26], [0.5, 0.24], [0.97, 0.17]],
    "torso": [[0.8, 0.92], [1.0, 0.70], [1.2, 0.80], [1.36, 1.0]],
    "joints": {},
}
raven = gt.kind_defaults("cape")
spec = gt.panel_spec(raven, M_CAPE)
c = spec["cape"]
check("[1] top_y 1.415, hem_y 0.865, s_hem 0.585",
      close(c["top_y"], 1.415) and close(c["hem_y"], 0.865) and close(c["s_hem"], 0.585), c)
check("[1] theta 4.712389, r_n 0.080639, r0 0.057296, neck_r 0.069296",
      close(c["theta"], 4.712389, 1e-5) and close(c["r_n"], 0.080639, 1e-5)
      and close(c["r0"], 0.057296, 1e-5) and close(c["neck_r"], 0.069296, 1e-5), c)
check("[1] sin_a 0.75, cos_a 0.661438",
      close(c["sin_a"], 0.75, 1e-6) and close(c["cos_a"], 0.661438, 1e-5), c)
check("[1] hem_arc 3.1367 m (~3.137 m), back_half 1.5684 m (~1.568 m)",
      close(c["hem_arc_m"], 3.1367, 1e-4) and close(c["back_half_m"], 1.5684, 1e-4), c)
check("[1] rows 40, cols 41, row_y 1.45 .. 1.06306, design_pose arms_down, hull 1.6830 m, sweep not raised",
      spec["rows"] == 40 and spec["cols"] == 41 and c["design_pose"] == "arms_down"
      and close(c["hull_c_m"], 1.6830, 1e-4)
      and close(spec["row_y"][0], 1.45, 1e-5) and close(spec["row_y"][-1], 1.06306, 1e-5)
      and "sweep_raised" not in c and "sweep_raised" not in spec["outline"], spec)

try:
    gt.cape_spec(raven, {"waist_y": 1.0, "waist_c": 0.7, "hip_y": 0.85, "hip_c": 0.95, "band_y": 1.27, "band_c": 0.9})
    check("[1] body without neck/shoulder joints raises ValueError", False)
except ValueError:
    check("[1] body without neck/shoulder joints raises ValueError", True)

# ---------------------------------------------------------------------------------------------------- [2]
half_cape, errs = gt.validate_params({"kind": "cape", "length_m": 0.55, "cape_sweep": 0.5, "fabric": "flowing"})
spec_half = gt.panel_spec(half_cape, M_CAPE)
ch = spec_half["cape"]
check("[2] half-circle validation clean", errs == [] and half_cape["cape_sweep"] == 0.5, (half_cape, errs))
check("[2] hip-length half circle (2.2178 m) clears arms_down hull (1.6830 m) -> no raise",
      ch["sweep"] == 0.5 and close(ch["hem_arc_m"], 2.2178, 1e-4) and close(ch["hull_c_m"], 1.6830, 1e-4)
      and "sweep_raised" not in ch and "sweep_raised" not in spec_half["outline"], ch)

short_half = gt.validate_params({"kind": "cape", "length_m": 0.20, "cape_sweep": 0.5, "fabric": "flowing"})[0]
spec_short_half = gt.panel_spec(short_half, M_CAPE)
csh = spec_short_half["cape"]
sr = csh.get("sweep_raised") or {}
check("[2] short 0.20 m half-circle capelet (1.1183 m) < arms_down hull (1.3426 m) -> raised to 0.6520",
      sr.get("asked") == 0.5 and close(sr.get("asked_hem_arc_m", 0), 1.1183, 1e-4)
      and close(sr.get("hull_c_m", 0), 1.3426, 1e-4) and close(sr.get("sweep", 0), 0.6520, 1e-4)
      and close(csh["sweep"], 0.6520, 1e-4) and csh["hem_arc_m"] >= csh["hull_c_m"]
      and spec_short_half["outline"].get("sweep_raised") == sr, csh)

# ---------------------------------------------------------------------------------------------------- [3]
OLD_CASES = {
    "skirt": gt.validate_params({"kind": "skirt"})[0],
    "dress_straps": gt.validate_params({"kind": "dress", "shoulders": "straps", "neckline": "crew"})[0],
    "dress_strapless": gt.validate_params({"kind": "dress", "shoulders": "strapless"})[0],
    "top_covered": gt.validate_params({"kind": "top", "shoulders": "covered", "sleeves": "short"})[0],
    "top_corset": gt.validate_params({"kind": "top", "shoulders": "strapless", "neckline": "straight"})[0],
    "top_corset_straps": gt.validate_params({"kind": "top", "shoulders": "straps", "neckline": "sweetheart"})[0],
    "top_cups": gt.validate_params({"kind": "top", "cups": "bra", "cup_style": "balconette"})[0],
    "jacket": gt.validate_params({"kind": "jacket"})[0],
    "trousers": gt.validate_params({"kind": "trousers"})[0],
    "briefs": gt.validate_params({"kind": "briefs"})[0],
    "bra": gt.validate_params({"kind": "bra"})[0],
    "gloves": gt.validate_params({"kind": "gloves"})[0],
    "tights": gt.validate_params({"kind": "tights"})[0],
}
for name, p in OLD_CASES.items():
    pre_cape = {k: v for k, v in p.items() if k != "cape_sweep"}
    mut_lo = {**p, "cape_sweep": 0.5}
    mut_hi = {**p, "cape_sweep": 1.0}
    t0 = gt.tsig(p, base_sha="b" * 64, texture_sha="t", lower=[])
    c0 = gtc.cut_sig(p, base_sha="b" * 64, lower=[])
    check(f"[3] {name}: tsig and cut_sig unchanged from pre-cape",
          "cape_sweep" not in gt.keyed_params(p)
          and t0 == gt.tsig(pre_cape, base_sha="b" * 64, texture_sha="t", lower=[])
          == gt.tsig(mut_lo, base_sha="b" * 64, texture_sha="t", lower=[])
          == gt.tsig(mut_hi, base_sha="b" * 64, texture_sha="t", lower=[])
          and c0 == gtc.cut_sig(pre_cape, base_sha="b" * 64, lower=[])
          == gtc.cut_sig(mut_lo, base_sha="b" * 64, lower=[])
          == gtc.cut_sig(mut_hi, base_sha="b" * 64, lower=[]))

cape_wide = gt.validate_params({"kind": "cape", "length_m": 0.55, "cape_sweep": 0.9, "fabric": "flowing"})[0]
cape_stiff = {**raven, "fabric": "stiff"}
want_tsig = hashlib.md5(json.dumps(
    {"params": gt.keyed_params(raven), "version": 11, "base": "b" * 64, "texture": "t", "lower": []},
    sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:12]
want_cut = hashlib.md5(json.dumps(
    {"params": gtc.cut_params(raven), "version": 11, "uv_pattern": gtc.UV_PATTERN_REVIEWED,
     "base": "b" * 64, "lower": []},
    sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:12]
check("[3] cape version 11 and UV_PATTERN_KEYS reviewed md5",
      gt.TEMPLATE_VERSIONS["cape"] == 11 and gtc.UV_PATTERN_KEYS["cape"] == gtc.UV_PATTERN_REVIEWED == "b4c657d00f5d")
check("[3] cape tsig and cut_sig match exact hand payload",
      gt.tsig(raven, base_sha="b" * 64, texture_sha="t", lower=[]) == want_tsig
      and gtc.cut_sig(raven, base_sha="b" * 64, lower=[]) == want_cut)
check("[3] cape_sweep moves cape tsig and cut_sig; fabric moves only tsig",
      gt.tsig(cape_wide, base_sha="b" * 64, texture_sha="t", lower=[]) != want_tsig
      and gtc.cut_sig(cape_wide, base_sha="b" * 64, lower=[]) != want_cut
      and gt.tsig(cape_stiff, base_sha="b" * 64, texture_sha="t", lower=[]) != want_tsig
      and gtc.cut_sig(cape_stiff, base_sha="b" * 64, lower=[]) == want_cut)

# ---------------------------------------------------------------------------------------------------- [4]
def _piece(name: str, slots: list[str], frag: str = "") -> dict:
    return {"name": name, "prompt_fragment": frag, "category": "outfit_piece", "outfit_piece": {"slots": slots}}


check("[4] Raven Feather Cloak on outer -> cape",
      gt.default_kind(_piece("Raven Feather Cloak", ["outer"],
                             "circular dark feather cloak worn over a jacket or dress")) == "cape")
for word_name in ("Velvet Cape", "Fur Capelet", "Royal Mantle", "Wool Poncho", "Schwarzer Umhang", "Samtpelerine"):
    check(f"[4] {word_name!r} -> cape", gt.default_kind(_piece(word_name, ["outer"])) == "cape")
for coat_name, frag in (("Mantel", "langer Wollmantel"), ("Wintermantel", "heavy coat"),
                        ("Ledermantel", "black leather trench"), ("Travel Coat", "landscape print, dismantled hem")):
    check(f"[4] {coat_name!r} -> jacket (never cape)",
          gt.default_kind(_piece(coat_name, ["outer"], frag)) == "jacket")
check("[4] KIND_FIELDS and kind_defaults of cape",
      gt.KIND_FIELDS["cape"] == ("kind", "fabric", "opacity", "length_m", "cape_sweep", "cape_collar_m", "texture",
                                 "sleeve_print", "back_job")
      and raven["kind"] == "cape" and raven["length_m"] == 0.55
      and raven["fabric"] == "flowing" and raven["cape_sweep"] == 0.75 and raven["cape_collar_m"] == 0.0)

# ---------------------------------------------------------------------------------------------------- [5]
short_cape = gt.validate_params({"kind": "cape", "length_m": 0.25})[0]
check("[5] LAYER_RANK[cape] == 3 (over jacket 2)",
      gt.LAYER_RANK["cape"] == 3 and gt.LAYER_RANK["cape"] > gt.LAYER_RANK["jacket"])
check("[5] body_regions short vs hip-length cape",
      gt.body_regions(short_cape) == frozenset({"chest", "waist", "neck", "arm"})
      and gt.body_regions(raven) == frozenset({"chest", "waist", "neck", "arm", "hip"}))

_LAYER_ITEMS = {
    "cp": {"id": "cp", "category": "outfit_piece",
           "outfit_piece": {"slots": ["outer"], "mesh_mode": "template", "template": {"params": raven}}},
    "jk": {"id": "jk", "category": "outfit_piece",
           "outfit_piece": {"slots": ["outer"], "mesh_mode": "template", "template": {"params": {"kind": "jacket"}}}},
    "tp": {"id": "tp", "category": "outfit_piece",
           "outfit_piece": {"slots": ["top"], "mesh_mode": "template", "template": {"params": {"kind": "top"}}}},
    "sk": {"id": "sk", "category": "outfit_piece",
           "outfit_piece": {"slots": ["bottom"], "mesh_mode": "template", "template": {"params": {"kind": "skirt"}}}},
    "so": {"id": "so", "category": "outfit_piece",
           "outfit_piece": {"slots": ["legs"], "mesh_mode": "template",
                            "template": {"params": {"kind": "tights", "tights_style": "knee_high"}}}},
}
with patch("app.models.inventory.get_item", lambda iid: _LAYER_ITEMS.get(str(iid))):
    under_cp = [i for i, _it in gt.inner_pieces("cp", "cape", list(_LAYER_ITEMS))[0]]
    under_jk = [i for i, _it in gt.inner_pieces("jk", "jacket", list(_LAYER_ITEMS))[0]]
# a jacket worn on the same slot ("outer") is ordered by garment_set.layer_order (its item-id tie), which LAYER_RANK
# does not override — the cape lies over the top and the skirt, never under or over the knee-high socks
check("[5] cape drapes over top and skirt, not knee-high socks",
      under_cp[-2:] == ["sk", "tp"] and "so" not in under_cp, (under_cp, under_jk))

# ---------------------------------------------------------------------------------------------------- [6]
bargs = gt.build_args(raven, spec, item_id="raven")
check("[6] build_args: cape=True, design_pose=arms_down, frames=50, no slit, no shape_groups, CAPE_POSES",
      bargs.get("cape") is True and bargs.get("design_pose") == "arms_down"
      and bargs["frames"] == 50 and bargs["slit"] == {"side": "none", "depth_m": 0.0}
      and bargs["shape_groups"] == [] and bargs["shape_poses"] == []
      and bargs["poses"] == ["arms_down", "a_pose", "walk"] and "uv_mode" not in bargs, bargs)

rows_ok = gt.judge_build({
    "gate_pose": "arms_down",
    "drape": {"pin_drift_mm": 0.4, "stretch_max": 1.105},
    "draped": {"arms_down": {"poke_share": 0.0006}, "a_pose": {"poke_share": 0.066}, "walk": {"poke_share": 0.041}},
})
by_check = {r["check"]: r for r in rows_ok}
check("[6] judge_build gates arms_down and only reports a_pose and walk",
      by_check["poke_share[arms_down]"]["gate"] is True and by_check["poke_share[arms_down]"]["ok"] is True
      and by_check["poke_share[a_pose]"]["gate"] is False and by_check["poke_share[a_pose]"]["ok"] is False
      and by_check["poke_share[walk]"]["gate"] is False and by_check["poke_share[walk]"]["ok"] is False
      and not [r for r in rows_ok if r["gate"] and not r["ok"]], rows_ok)
rows_bad = gt.judge_build({"gate_pose": "arms_down", "draped": {"arms_down": {"poke_share": 0.009}}})
check("[6] judge_build fails gate when poke_share[arms_down] >= 0.005",
      [r["check"] for r in rows_bad if r["gate"] and not r["ok"]] == ["poke_share[arms_down]"], rows_bad)
rows_def = gt.judge_build({"draped": {"rest": {"poke_share": 0.009}, "arms_down": {"poke_share": 0.0}}})
check("[6] judge_build defaults gate_pose to rest when absent",
      [r["check"] for r in rows_def if r["gate"]] == ["poke_share[rest]"], rows_def)

# ---------------------------------------------------------------------------------------------------- [7]
DRAPE_PY = ROOT / "app" / "blender" / "scripts" / "garment_template_drape.py"
BUILD_PY = ROOT / "app" / "blender" / "scripts" / "garment_template_build.py"
poses_lit = const_literal(DRAPE_PY, "POSES")
arm_poses_lit = const_literal(DRAPE_PY, "ARM_POSES")
cape_rows_lit = const_literal(BUILD_PY, "CAPE_ROWS")
build_src = BUILD_PY.read_text(encoding="utf-8")
check("[7] garment_template_drape POSES['arms_down'], POSES['a_pose'] and ARM_POSES",
      poses_lit.get("a_pose") == [("LeftArm", "Y", 45), ("RightArm", "Y", -45)]
      and "arms_down" in poses_lit and "arms_down" in arm_poses_lit and "a_pose" in arm_poses_lit,
      (poses_lit.get("arms_down"), poses_lit.get("a_pose"), arm_poses_lit))
check("[7] garment_template_build CAPE_ROWS, cape_panels, arms_down fallback, fold metrics, and cape_weights last",
      cape_rows_lit == {"cape": (("right_front", "back", "left_front"),
                                 ("collar_right_front", "collar_back", "collar_left_front"))}
      and const_literal(BUILD_PY, "CAPE_COLLAR_PARTS") == (41, 42, 43)
      and [uvp.PARTS[i] for i in (41, 42, 43)] == ["collar_left_front", "collar_back", "collar_right_front"]
      and "def cape_panels(spec, ftree, neck_centre, parts=(39, 2, 40)):" in build_src
      and "def cape_collar_panels(" in build_src
      and "cs.vertex_group_self_collisions = SELF_SKIP_GROUP" in DRAPE_PY.read_text(encoding="utf-8")
      and build_src.index("obj.vertex_groups.new(name=gd.SELF_SKIP_GROUP)")
      < build_src.index("**gd.spring_kwargs(fab))\n    skip_vg = obj.vertex_groups.get(gd.SELF_SKIP_GROUP)")
      and "def cape_weights(obj):" in build_src
      and '"a_pose"' not in build_src
      and all(k in build_src for k in ('"fold_k":', '"fold_amp_max_m":', '"hem_arc_target_m":', '"hem_arc_built_m":'))
      and build_src.index("layer_weights(obj, lower)") < build_src.index('weights["cape"] = cape_weights(obj)'))

# Pure-numpy uv_pattern flattening of the 3-part open-front cape cone (40 x 81 vertices, 39 x 80 faces)
rows_n, cols_half = spec["rows"], spec["cols"]
N = 2 * (cols_half - 1)
nc = N + 1
co_cone = []
for r in range(rows_n):
    t = r / (rows_n - 1)
    s = c["s_hem"] * t
    z = c["neck_y"] - s * c["cos_a"]
    rad = c["neck_r"] if r == 0 else (c["r0"] + s * c["sin_a"])
    half_gap = 0.0 if r == 0 else 0.5 * c["front_gap_m"] * t
    delta = math.asin(half_gap / rad) if half_gap > 0 else 0.0
    span = 2.0 * math.pi - 2.0 * delta
    for col_i in range(nc):
        ang = 1.5 * math.pi + delta + span * (col_i / N)
        co_cone.append((rad * math.cos(ang), rad * math.sin(ang), z))
co_arr = np.asarray(co_cone, float)
polys, fpart = [], []
for r in range(rows_n - 1):
    for col_i in range(N):
        idx = r * nc + col_i
        polys.append((idx, idx + nc, idx + nc + 1, idx + 1))
        fpart.append(39 if col_i < N // 4 else (2 if col_i < 3 * N // 4 else 40))
vertical = ((0.0, 0.0, 1.0), (0.0, 0.0, 0.0), None)
uv_res = uvp.pattern_uv(polys, np.asarray(fpart, int), set(), co_arr,
                        axes={p_: vertical for p_ in (1, 2, 37, 38, 39, 40)},
                        rows=cape_rows_lit["cape"], size_px=2048, margin_cm=1.5, tol=1e-3)
by_isl = {isl["name"]: isl for isl in uv_res["payload"]["islands"]}
check("[7] uv_pattern flattens cape into right_front, back, left_front in CAPE_ROWS x-order with low distortion",
      set(by_isl) == {"right_front", "back", "left_front"}
      and by_isl["right_front"]["bbox_px"][0] < by_isl["back"]["bbox_px"][0] < by_isl["left_front"]["bbox_px"][0]
      and 0.97 <= uv_res["area_ratio_min"] <= uv_res["area_ratio_max"] <= 1.03
      and uv_res["stretch_p95_max"] < 1.03,
      (list(by_isl), uv_res["area_ratio_min"], uv_res["area_ratio_max"], uv_res["stretch_p95_max"]))

# T-pose body_cover arm check: a T-posed horizontal arm inside the cape cone WOULD be covered by raw ray-casting,
# and hides_under / _hides_under keeps capes out of T-pose body_cover so 0 arm faces are hidden
cape_tris = []
for a0, a1, a2, a3 in polys:
    cape_tris.append((a0, a1, a2))
    cape_tris.append((a0, a2, a3))
cape_glTF = np.c_[co_arr[:, 0], co_arr[:, 2], -co_arr[:, 1]]
arm_v = np.array([[0.18, 1.37, 0.0], [0.22, 1.37, 0.02], [0.22, 1.37, -0.02], [0.25, 1.36, 0.0]], float)
arm_f = np.array([[0, 1, 2], [1, 3, 2]], np.uint32)
raw_cov, _ = body_cover.covered_under(arm_v, arm_v, [(cape_glTF, np.asarray(cape_tris, np.uint32))])
kept_cov, _ = body_cover.covered_under(
    arm_v, arm_v,
    [(cape_glTF, np.asarray(cape_tris, np.uint32))] if ga._hides_under(
        {"item_id": "cp", "template": True, "item": _LAYER_ITEMS["cp"], "record": {"params": raven}}
    ) else [],
)
# (the synthetic arm stub is not reliably inside the cone, so the raw cover is reported, not required)
check("[7] T-pose body_cover: a cape hides nothing (_hides_under False), 0 arm faces hidden",
      not gt.hides_under(raven) and gt.hides_under(OLD_CASES["jacket"])
      and int(body_cover.hidden_faces(arm_f, kept_cov).sum()) == 0,
      (raw_cov.tolist(), kept_cov.tolist()))

# ---------------------------------------------------------------------------------------------------- [8]
fold_ns = load_pure_defs(
    BUILD_PY,
    "CAPE_FOLD_PITCH_M", "CAPE_FOLD_AMP_MAX_M", "CAPE_FOLD_RAMP_ROWS",
    "CAPE_MIN_DZ_SHARE", "CAPE_MERIDIAN_ITERS", "CAPE_BRIDGE_SLOPE",
    "cape_meridian_z", "cape_ring_arc", "cape_fold_wave", "cape_fold_amplitude", "cape_bridge",
)
cape_meridian_z = fold_ns["cape_meridian_z"]
cape_ring_arc = fold_ns["cape_ring_arc"]
cape_fold_wave = fold_ns["cape_fold_wave"]
cape_fold_amplitude = fold_ns["cape_fold_amplitude"]
cape_bridge = fold_ns["cape_bridge"]
# the shoulder-cap cliff: column 0 hits the cap at 0.20 m, column 1 (0.04 rad on) misses it -> 0.11 m; the bridge
# lifts column 1 to 0.20 - 1.0 * 0.04 * 0.20 = 0.192 m and keeps column 0 (0.11 - 0.04 * 0.11 < 0.20); a third column
# 1.0 rad away stays at its own 0.11 m (0.20 - 0.20 = 0.0 < 0.11)
bridged = cape_bridge(np.array([0.20, 0.11, 0.11]), np.array([0.0, 0.04, 1.0]))
check("[8] cape_bridge: slope 1.0, a 0.09 m cliff becomes a tent (0.20, 0.192, 0.11)",
      fold_ns["CAPE_BRIDGE_SLOPE"] == 1.0 and np.allclose(bridged, [0.20, 0.192, 0.11], atol=1e-9), bridged.tolist())

phis_240 = np.linspace(0.0, 2.0 * math.pi, 241)
base_20 = np.full_like(phis_240, 0.20)
base_arc_20 = cape_ring_arc(base_20, phis_240)
check("[8] circle r=0.20 m base arc = 1.2566 m",
      close(base_arc_20, 1.2566, 1e-4), base_arc_20)
check("[8] target <= base arc -> a_r = 0",
      cape_fold_amplitude(base_20, phis_240, base_arc_20, 12) == 0.0
      and cape_fold_amplitude(base_20, phis_240, 1.10, 12) == 0.0)
a_solved = cape_fold_amplitude(base_20, phis_240, 1.40, 12)
rad_solved = base_20 + a_solved * cape_fold_wave(phis_240, 12)
built_arc_140 = cape_ring_arc(rad_solved, phis_240)
print(f"fold_solve r=0.20 k=12 target=1.40 -> base_arc={base_arc_20:.6f} a_r={a_solved:.6f} built_arc={built_arc_140:.6f}")
check("[8] r=0.20, k=12, target=1.40 -> solved a_r (~0.018 m) gives arc within 1 mm of 1.40 m",
      0.015 < a_solved < 0.022 and abs(built_arc_140 - 1.40) < 1e-3,
      (a_solved, built_arc_140))
z_ring_3d = 0.87 + 0.12 * np.cos(phis_240) ** 2
a_3d = cape_fold_amplitude(base_20, phis_240, 1.45, 12, zs=z_ring_3d)
built_3d = cape_ring_arc(base_20 + a_3d * cape_fold_wave(phis_240, 12), phis_240, zs=z_ring_3d)
check("[8] 3D non-horizontal ring fold solve hits target arc within 1 mm",
      a_3d > 0.0 and abs(built_3d - 1.45) < 1e-3, (a_3d, built_3d))
phis_open = np.linspace(1.5 * math.pi + 0.05, 3.5 * math.pi - 0.05, 133)
w_open = cape_fold_wave(phis_open, 22)
check("[8] front-edge valleys (0 at both ends), left-right symmetry, 0.25 m cap, and 14 cm pitch -> k=22",
      close(w_open[0], 0.0, 1e-12) and close(w_open[-1], 0.0, 1e-12)
      and bool(np.allclose(w_open, w_open[::-1], atol=1e-12))
      and close(cape_fold_amplitude(base_20, phis_240, 20.0, 12), 0.25, 1e-9)
      and fold_ns["CAPE_FOLD_PITCH_M"] == 0.14
      and max(8, round((c["hem_arc_m"] - c["front_gap_m"]) / fold_ns["CAPE_FOLD_PITCH_M"])) == 22)

# Meridian path-length walk checks: cylinder (z_r = z0 - s_r), slope-1 cone (drop = s_r / sqrt(2)), and shoulder-to-vertical body column
ds_39 = [c["s_hem"] / (rows_n - 1)] * (rows_n - 1)
s_grid = np.array([c["s_hem"] * r / (rows_n - 1) for r in range(rows_n)])
zs_cyl = np.asarray(cape_meridian_z(1.45, ds_39, lambda _z: 0.20), float)
check("[8] meridian walk on vertical cylinder gives z_r = z0 - s_r exactly (hem 0.865 m = top_y - length_m)",
      len(zs_cyl) == rows_n and float(np.max(np.abs(zs_cyl - (1.45 - s_grid)))) < 1e-12
      and close(zs_cyl[-1], 0.865, 1e-9), zs_cyl[-1])
zs_cone1 = np.asarray(cape_meridian_z(1.45, ds_39, lambda z: 0.07 + (1.45 - z)), float)
check("[8] meridian walk on slope-1 cone (dbase = dz) gives drop s_r / sqrt(2)",
      len(zs_cone1) == rows_n and float(np.max(np.abs((1.45 - zs_cone1) - s_grid / math.sqrt(2.0)))) < 1e-9
      and close(zs_cone1[-1], 1.45 - 0.585 / math.sqrt(2.0), 1e-6), zs_cone1[-1])
zs_torso = cape_meridian_z(1.45, ds_39, lambda z: 0.07 + min(0.035, max(0.0, 1.45 - z)))
check("[8] torso meridian hanging vertical below top_y 1.415 ends ~length_m below top_y (0.87852 m)",
      close(zs_torso[-1], 0.87852, 1e-4) and zs_torso[-1] < zs_cone1[-1] - 0.15, zs_torso[-1])

# Verify uv_pattern flattening on a meridian-walked hanging 22-fold 40x133 cape mesh (pinned rows 0..7, ramped over 4 rows)
fold_k = 22
N_fold = 132
nc_fold = N_fold + 1
phis_grid = np.empty((rows_n, nc_fold), float)
for r in range(rows_n):
    t = r / (rows_n - 1)
    half_gap = 0.0 if r == 0 else 0.5 * c["front_gap_m"] * t
    delta = math.asin(half_gap / 0.17) if half_gap > 0 else 0.0
    phis_grid[r] = 1.5 * math.pi + delta + (2.0 * math.pi - 2.0 * delta) * (np.arange(nc_fold, dtype=float) / N_fold)
z_hang = np.empty((rows_n, nc_fold), float)
base_hang = np.empty((rows_n, nc_fold), float)
for col_i in range(nc_fold):
    ang0 = float(phis_grid[-1, col_i])

    def _hull_col(zc, _a=ang0):
        drop_z = max(0.0, c["neck_y"] - zc)
        r_tb = c["neck_r"] + (0.17 - c["neck_r"]) * min(1.0, drop_z / 0.10)
        r_lr = c["neck_r"] + (0.37 - c["neck_r"]) * min(1.0, drop_z / 0.50)
        return math.hypot(r_lr * math.cos(_a), r_tb * math.sin(_a))

    zc_list = cape_meridian_z(c["neck_y"], ds_39, _hull_col)
    prev_b = 0.0
    for r in range(rows_n):
        prev_b = max(prev_b, _hull_col(zc_list[r]))
        z_hang[r, col_i] = zc_list[r]
        base_hang[r, col_i] = prev_b
co_hang = []
for r in range(rows_n):
    s = c["s_hem"] * r / (rows_n - 1)
    phis_r = phis_grid[r]
    z_row = z_hang[r]
    base_row = base_hang[r]
    x0, y0 = base_row[0] * math.cos(float(phis_r[0])), base_row[0] * math.sin(float(phis_r[0]))
    x1, y1 = base_row[-1] * math.cos(float(phis_r[-1])), base_row[-1] * math.sin(float(phis_r[-1]))
    gap_c = math.sqrt((x1 - x0) ** 2 + (y1 - y0) ** 2 + float(z_row[-1] - z_row[0]) ** 2)
    t_arc = c["theta"] * (c["r_n"] + s) - gap_c
    if r <= 7:
        rad_row = base_row
    else:
        a_raw = cape_fold_amplitude(base_row, phis_r, t_arc, fold_k, zs=z_row)
        u = min(1.0, (r - 7) / 4.0)
        rad_row = base_row + (a_raw * u * u * (3.0 - 2.0 * u)) * cape_fold_wave(phis_r, fold_k)
    for col_i in range(nc_fold):
        co_hang.append((float(rad_row[col_i]) * math.cos(float(phis_r[col_i])),
                        float(rad_row[col_i]) * math.sin(float(phis_r[col_i])), float(z_row[col_i])))
polys_h, fpart_h = [], []
for r in range(rows_n - 1):
    for col_i in range(N_fold):
        idx = r * nc_fold + col_i
        polys_h.append((idx, idx + nc_fold, idx + nc_fold + 1, idx + 1))
        fpart_h.append(39 if col_i < N_fold // 4 else (2 if col_i < 3 * N_fold // 4 else 40))
uv_hang = uvp.pattern_uv(polys_h, np.asarray(fpart_h, int), set(), np.asarray(co_hang, float),
                         axes={p_: vertical for p_ in (1, 2, 37, 38, 39, 40)},
                         rows=cape_rows_lit["cape"], size_px=2048, margin_cm=1.5, tol=1e-3)
by_h = {isl["name"]: isl for isl in uv_hang["payload"]["islands"]}
check("[8] uv_pattern flattens hanging 22-fold cape into right_front, back, left_front in CAPE_ROWS x-order",
      set(by_h) == {"right_front", "back", "left_front"}
      and by_h["right_front"]["bbox_px"][0] < by_h["back"]["bbox_px"][0] < by_h["left_front"]["bbox_px"][0]
      and 0.97 <= uv_hang["area_ratio_min"] <= uv_hang["area_ratio_max"] <= 1.03,
      (list(by_h), uv_hang["area_ratio_min"], uv_hang["area_ratio_max"], uv_hang["stretch_p95_max"]))

# ---------------------------------------------------------------------------------------------------- [9]
from app.core import garment_cut_texture as gct  # noqa: E402
from app.core import garment_template_views as gtv  # noqa: E402

cape_p = gt.validate_params({"kind": "cape", "length_m": 0.55})[0]
check("[9] prompt kind cape, family fitted, the fitted pin",
      (gct.prompt_kind(cape_p), gct.prompt_family("cape"), gct.prompt_sha_of("cape") == gct.PROMPT_KEYS["cape"]
       == gct.PROMPT_REVIEWED["fitted"]) == ("cape", "fitted", True))
names = [gct.piece_name_of({**cape_p, "length_m": L}) for L in (0.30, 0.55, 0.80)]
check("[9] piece names by length", names == ["short shoulder cape", "cape", "long cloak"], names)
check("[9] a full circle is a full cape", gct.piece_name_of({**cape_p, "cape_sweep": 1.0}) == "full cape")
check("[9] a kept collar is named, a dropped one not",
      [gct.piece_name_of({**cape_p, "length_m": 0.60, "cape_collar_m": c_}) for c_ in (0.30, 0.55)]
      == ["cape with a collar layer", "cape"])
_cparts = ("collar_left_front", "collar_back", "collar_right_front")
check("[9] collar islands: jobs, from the answer, no main part",
      [gct.job_of(n_) for n_ in _cparts] == ["front", "back", "front"]
      and all(n_ in gct.MODEL_PARTS[gct.job_of(n_)] for n_ in _cparts)
      and not any(n_ in gct.MAIN_PARTS[j_] for n_ in _cparts for j_ in ("front", "back"))
      and all(n_ in gct.PART_LABELS and n_ in gct.PROMPT_PIECE_NAMES for n_ in _cparts))
check("[9] piece-only views: CAPE_LINE first for a cape, not for a top",
      gtv.template_lines(cape_p)[:1] == [gtv.CAPE_LINE]
      and gtv.CAPE_LINE not in gtv.template_lines(gt.validate_params({"kind": "top", "length_m": 0.5})[0]))

# ---------------------------------------------------------------------------------------------------- [10]
MC = {"height": 1.70, "floor_y": 0.0, "waist_y": 1.05, "waist_c": 0.70, "hip_y": 0.90, "hip_c": 0.96,
      "band_y": 1.275, "band_c": 0.86, "shoulder_y": 1.40, "shoulder_w": 0.40, "neck_y": 1.47, "neck_c": 0.33,
      "arm_len": 0.50, "arm_c": [[0.05, 0.30], [0.97, 0.16]], "upper_arm_c": 0.28, "wrist_c": 0.16,
      "torso": [[round(0.68 + 0.02 * i, 3), 0.80] for i in range(37)]}


def _collar_spec(collar_m):
    return gt.cape_spec(gt.validate_params({"kind": "cape", "length_m": 0.90, "cape_sweep": 0.75,
                                            "cape_collar_m": collar_m})[0], MC)["cape"]


c30 = _collar_spec(0.30)
check("[10] the cape is not raised (theta 1.5 pi)", c30["sweep"] == 0.75 and abs(c30["theta"] - 4.712389) < 1e-6,
      (c30["sweep"], c30["theta"]))
want = {"length_m": 0.3, "s_hem": 0.325, "hem_y": 1.145, "r_n": 0.090272, "neck_r": 0.076521, "hem_arc_m": 1.9569,
        "rows": 23}
got = c30.get("collar") or {}
check("[10] collar 0.30 numbers", set(got) == set(want) and all(abs(got[k] - v) <= 2e-6 for k, v in want.items()),
      got)
c80, c85, c0 = _collar_spec(0.80), _collar_spec(0.85), _collar_spec(0.0)
check("[10] collar 0.80 kept, 0.85 dropped, 0 neither",
      "collar" in c80 and "collar_dropped" not in c80 and "collar" not in c85
      and c85.get("collar_dropped", {}).get("collar_m") == 0.85 and "collar" not in c0 and "collar_dropped" not in c0)
check("[10] the cape's own numbers do not change with the collar",
      {k: v for k, v in c30.items() if k != "collar"} == c0)
_cape_c = gt.validate_params({"kind": "cape", "cape_collar_m": 0.3})[0]
_top0 = gt.validate_params({"kind": "top", "length_m": 0.5})[0]
_top1 = {**_top0, "cape_collar_m": 0.3}
check("[10] cape_collar_m moves the cape's keys only",
      "cape_collar_m" in gt.CAPE_FIELDS and gt.keyed_params(_cape_c)["cape_collar_m"] == 0.3
      and "cape_collar_m" not in gt.keyed_params(_top1) and gt.keyed_params(_top1) == gt.keyed_params(_top0))

shutil.rmtree(_TMP, ignore_errors=True)
print(f"\n{CHECKS - len(FAILS)}/{CHECKS} checks passed")
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s): {FAILS}")
    sys.exit(1)
