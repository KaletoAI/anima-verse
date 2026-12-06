#!/usr/bin/env python3
"""Smoke: OPEN footwear (A189) — sandals, slides, strap shoes: the kind in the insole analysis
(app/core/footwear_insole.py), the open fit (app/core/footwear_fit.py step 4c) and the cut that cuts nothing
(app/core/footwear_cut.py).

Usage:  ./.venv/bin/python scripts/smoke_a189_open_footwear.py

No storage, no world DB, no hub, no server: numpy on synthetic meshes only (the body solid of the strap push is
built in memory).

The fixtures. The wedge pump and the feet are those of scripts/_footwear_fixtures.py (length L = 0.26, 240 stations
x_i = i L / 239; feet: a box x in [-0.06, 0.19] (length 0.25), y in [0, 0.02], width 0.085; heel contact at x -0.04
-> d_heel 0.02; rest pitch 0). The SLIDE is built here: a flat sole slab x in [0, 0.26], z in [-0.05, 0.05], y in
[0, 0.01] (top face up, bottom face down, four sides) and a band over x in [0.12, 0.20]: two walls at z = +-0.05
from the sole top up to 0.01 + r and a roof at 0.01 + r facing up (r = the roof height above the insole).

Expected, by hand:
[O0] constants: OPEN_TOE_MAX 0.15, OPEN_HEEL_MAX 0.5, TOE_FROM_SHARE 0.85, HEEL_WALL_SHARE 0.25; OPEN_GATES of the
     insole: insole_cover min 0.80, strap_share min 0.08, insole_step max 0.035 (= TOL_SHARE); the fit's OPEN_GATES:
     strap_inside_share max 0.02, strap_push_max_mm max 50, sole_cover min 0.90, sole_sink_mm max 8;
     OPEN_ALLOW_M 0.014, OPEN_EDGE_M 0.005, STRAP_CLEAR_M 0.002, OPEN_HEIGHT_CAP 2.0. INSOLE_VERSION 14 (13: a
     low-cut shoe with toe cap and heel wall stays closed, [O2]/[O10]), FOOTWEAR_FIT_VERSION 24 (19: an open shoe turns
     the toes off their bind pitch, [O9]), CUT_VERSION 7: a closed shoe's fit and cut are what they were.
[O1] the wedge pump (roof over [0.18, 0.26]) stays CLOSED: toe zone x >= 0.85 L = 0.221 (stations 204..239) all
     under the roof -> toe_cover 1.0; heel zone x <= 0.25 L = 0.065: walls 0.03 >= AIR 0.0065 at every station ->
     heel_wall 1.0; vamp_cover 74/91 = 0.813 >= 0.6. Its gates keep vamp_cover and opening_share and carry no
     strap_share.
[O2] the low-cut wedge (roof only over [0.24, 0.26]) is CLOSED (INSOLE_VERSION 13: a low vamp alone does not make a
     shoe open when its toes and heel are enclosed): toe zone stations 204..239 = 36, roofed x >= 0.24 -> stations
     221..239 = 19 -> toe_cover 19/36 = 0.5278 >= 0.15 (not toe-open); heel_wall 1.0 >= 0.5 (not heel-open);
     vamp_cover 19/91 = 0.2088 < 0.6 -> flags (toe_open False, heel_open False, low_vamp True), kind "closed".
     Low-cut closed gates: insole_cover 1.0; opening_share 1.0 (the walls stand AIR above the insole at every station);
     insole_step = the steepest station step of h(x) / L = 0.8 x (L / 239) / L = 0.8 / 239 = 0.003347 <= 0.035 -> ok,
     no refusal; the gates carry insole_step and neither vamp_cover (kept at the top level) nor strap_share.
[O3] the solid wedge (no walls, no roof): toe_cover 0, heel_wall 0 -> open; strap_share 0 < 0.08 -> refused with
     STRAPLESS_REFUSED.
[O4] the slide (r = 0.03): toe zone without a roof -> toe_cover 0 (toe-open); heel zone without walls ->
     heel_wall 0 (heel-open); kind "open". The band's stations: x in [0.12, 0.20] -> i from ceil(0.12 / 0.26 x 239 =
     110.3) = 111 to floor(0.20 / 0.26 x 239 = 183.8) = 183 -> 73 stations -> strap_share 73/240 = 0.3042 (+- one
     station each end: 0.0084). Flat insole -> insole_step 0; insole_cover 1.0 -> gates ok. vamp_cover = the forefoot
     stations 149..239 (91) under the roof, 149..183 = 35 -> 0.3846 (+- 0.012), kept at the top level only.
[O5] a lid over part of the opening is scripts/smoke_footwear_source.py [W] (two boxes, the profile 0.03 in the pit
     and 0.13 on the lid): on the lid at both ends toe_cover = 0 and heel_wall = 0 -> kind "open" (toe_open and
     heel_open) and refused by insole_step 0.10 / 0.25 = 0.4 > 0.035 with SOLID_REFUSED — checked there, unchanged
     (a low-cut closed shoe carries the same insole_step gate and SOLID_REFUSED refusal).
[O6] the slide r = 0.03 on the feet. One scale: the foot lies on the whole insole (arc 0.26, flat), OPEN_ALLOW_M
     shorter: k = (0.25 + 0.014) / 0.26 = 1.0153846 -> length 0.264 m. The heel contact sits (d_heel 0.02 +
     OPEN_EDGE_M 0.005) / k from the insole's rear end -> the heel's back 5 mm in from it, the toes
     0.264 - 0.005 - 0.25 = 0.009 -> toe room 9 mm. Flat insole, rest pitch 0 -> extension 0, toe counter 0. The
     insole stands 0.01 k = 0.010154 above the shoe ground -> lift 0.010154 both sides, asymmetry 0. Width: the foot
     0.085 on a sole 0.10 k = 0.1015 -> needed 0.837 -> factor 1.0, and every plantar vertex over the sole ->
     sole_cover 1.0, no widening (widened 1.0). Height: the roof 0.03 k = 30.5 mm over a foot 20 + 2 mm ->
     needed 0.022 / (0.03 k) = 0.7222 -> factor 1.0. Straps: the walls stand at +-50.8 mm, the foot's
     sides at +-42.5 mm, the roof 10.5 mm over the foot -> nothing nearer than 2 mm -> push 0, inside 0. The foot's
     sole lies ON the insole -> sole_sink 0. Every gate passes. The record says shoe_kind "open"; its cut is
     {open: True} with both sides' frames; apply_cut returns the SAME primitive object and zero stats; cut_gates is
     ok with no gates. The shoe is bound on Foot / ToeBase only (two joint names per side).
[O7] the slide r = 0.012 (a band lower than the foot): needed = 0.022 / (0.012 k) = 1.8056 <= cap 2.0 -> height
     factor 1.8056 (+- 0.002): the roof (12.2 mm above the insole at k, beyond the 3 + 8 mm weighting band -> full
     weight) is raised to 0.012 k x 1.8056 = 22.0 mm above the insole = the foot's 20 mm + the 2 mm clearance
     (+- 1.5 mm: the push may add a voxel's rounding). Nothing is left inside the skin: strap_inside_share 0; gates
     pass.
[O8] the closed pump on the same feet (the control): its record has no shoe_kind, its gates no strap_* / sole_*
     keys, its cut no "open" key and apply_cut removes faces (> 0) — a closed shoe still hides the foot.
[O9] toes pointing down in the bind pose (FOOTWEAR_FIT_VERSION 19). The flat fixture feet: every foot vertex of the
     toes' underside lies at y = 0 -> toe_pitch_deg 0.0 on both feet, and [O6]'s toe counter stays 0 = -(0 + 0 + 0).
     The drooped feet: the foot box in 2-mm columns (nx 125, so the 5-mm window sees a vertex every 2 mm) and every
     ToeBase vertex (x > 0.13) turned DOWN by a = 15 deg about the ToeBase joint (0.13, 0.01): a sole point x = 0.13 +
     d (y 0) goes to (0.13 + d cos a - 0.01 sin a, 0.01 - d sin a - 0.01 cos a) — one line of slope -tan a, so the
     toes' underside points 15 deg down: toe_pitch_deg 15 (+- 0.5: the window's lowest vertex sits up to 2.5 mm off
     the window's centre, constant along the line, and the last windows are clipped at the toe tip). On the flat
     slide (extension 0, slope 0) the open fit turns the toes by -(0 + 0 + 15) = -15 deg — the record's toe counter =
     -(extension + forepart slope + toe pitch) to 1e-5 — i.e. back about the same joint onto the plane they came
     from: the sole lies on the insole again -> sole_sink_mm 0 (+- 1, the fold at the joint), the fit passes every
     gate. The round-1 counter -(extension + slope) = 0 would have left the toe tip (d = 0.06) at 0.06 sin 15 +
     0.01 (1 - cos 15) = 15.9 mm below the insole, the p95 well above the 8-mm gate (by hand; the old rule is not
     run). The closed pump on the drooped feet keeps the round-1 counter -(extension + slope) to 1e-5: a closed
     shoe's toes are what they were.
[O10] the low-cut wedge (roof_from = 0.24, [O2]) fitted on the same feet as [O8]: at every roofed station in
      [0.24, 0.26] the insole-to-roof gap 0.03 k ~ 26.6 mm >= toe_height 20 mm + clearance 2 mm, so cavity_end = 0.26
      (the last insole station, as [O8]) and the closed scale k = (0.25 + 0.005) / 0.288062 = 0.88522 equals [O8]'s
      (an open fit on the whole insole with OPEN_ALLOW_M 0.014 would scale to (0.25 + 0.014) / 0.288062 = 0.91647).
      Its record has no shoe_kind, its gates carry closed toe_front and no strap_* / sole_* open gates, its scale has
      no "open" block, its cut has no "open" key (is_open False) and apply_cut removes foot faces (> 0) — the toes end
      in the toe box like the closed pump's.
"""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import _footwear_fixtures as fx  # noqa: E402
from app.core import footwear_cut as fc  # noqa: E402
from app.core import footwear_fit as ff  # noqa: E402
from app.core import footwear_insole as fi  # noqa: E402
from app.core import glb_mesh  # noqa: E402

FAILED = []


def check(name, got, want, tol=None):
    if tol is None:
        ok = got == want
    else:
        ok = got is not None and abs(got - want) <= tol
    print(f"  {'ok  ' if ok else 'FAIL'} {name}: {got!r}" + ("" if ok else f" (expected {want!r}"
                                                             + (f" ± {tol}" if tol is not None else "") + ")"))
    if not ok:
        FAILED.append(name)


def _quad(P, F, a, b, c, d, facing):
    """One quad a-b-c-d (two triangles) wound to face ``facing``."""
    a, b, c, d = (np.asarray(v, np.float64) for v in (a, b, c, d))
    base = len(P)
    P.extend([a, b, c, d])
    flip = np.dot(np.cross(b - a, c - a), np.asarray(facing, np.float64)) < 0
    for t in ((0, 1, 2), (0, 2, 3)):
        F.append(tuple(base + i for i in ((t[0], t[2], t[1]) if flip else t)))


def _box(P, F, x0, x1, y0, y1, z0, z1):
    _quad(P, F, (x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1), (0, 1, 0))
    _quad(P, F, (x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), (0, -1, 0))
    _quad(P, F, (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (0, 0, -1))
    _quad(P, F, (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), (0, 0, 1))
    _quad(P, F, (x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0), (-1, 0, 0))
    _quad(P, F, (x1, y0, z0), (x1, y0, z1), (x1, y1, z1), (x1, y1, z0), (1, 0, 0))


def slide(r=0.03):
    """The slide of the module docstring."""
    P, F = [], []
    _box(P, F, 0.0, 0.26, 0.0, 0.01, -0.05, 0.05)
    top = 0.01 + r
    for z, facing in ((-0.05, (0, 0, -1)), (0.05, (0, 0, 1))):
        _quad(P, F, (0.12, 0.01, z), (0.20, 0.01, z), (0.20, top, z), (0.12, top, z), facing)
    _quad(P, F, (0.12, top, -0.05), (0.20, top, -0.05), (0.20, top, 0.05), (0.12, top, 0.05), (0, 1, 0))
    return np.asarray(P), np.asarray(F, np.int64)


def drooped_body_glb(alpha_deg):
    """The fixture feet (``fx.foot_body_glb``) with the foot box five times finer along x (2-mm columns) and every
    ToeBase vertex (x > 0.13) turned DOWN by ``alpha_deg`` about the ToeBase joint (0.13, 0.01) in the x-y plane:
    (dx, dy) -> (dx cos a + dy sin a, -dx sin a + dy cos a) — the toes of a generated foot pointing down in the bind
    pose (module docstring [O9])."""
    import math
    grid0, body0 = fx._grid, fx.foot_body
    a = math.radians(alpha_deg)

    def fine_grid(P, F, J, origin, u, v, nu, nv, facing, joint_of):
        if nu == 25:  # the foot box's x direction (``foot_body``: nx 25)
            return grid0(P, F, J, origin, np.asarray(u, np.float64) / 5.0, v, nu * 5, nv, facing, joint_of)
        return grid0(P, F, J, origin, u, v, nu, nv, facing, joint_of)

    def drooped(*args, **kwargs):
        P, F, J, W, names = body0(*args, **kwargs)
        P = np.array(P, np.float64)
        toe = np.isin(J[:, 0], [names.index("LeftToeBase"), names.index("RightToeBase")]) & (W[:, 0] == 1.0)
        dx, dy = P[toe, 0] - 0.13, P[toe, 1] - 0.01
        P[toe, 0] = 0.13 + dx * math.cos(a) + dy * math.sin(a)
        P[toe, 1] = 0.01 - dx * math.sin(a) + dy * math.cos(a)
        return P, F, J, W, names
    fx._grid, fx.foot_body = fine_grid, drooped
    try:
        return fx.foot_body_glb()
    finally:
        fx._grid, fx.foot_body = grid0, body0


def fit_of(P, F, insole, glb=None):
    glb = glb or fx.foot_body_glb()
    body, joints = glb_mesh.body_arrays(glb), glb_mesh.joint_bind_matrices(glb)
    shoe = glb_mesh.GarmentMesh(positions=P, normals=None, uvs=np.zeros((len(P), 2)), indices=F,
                                joints=np.zeros((len(P), 4), np.int64), weights=np.zeros((len(P), 4)), joint_names=[])
    return ff.fit_pair(insole, shoe, body, joints), glb_mesh.body_primitive_arrays(glb), joints


def main() -> int:
    print("[O0] constants")
    check("kind limits", (fi.OPEN_TOE_MAX, fi.OPEN_HEEL_MAX, fi.TOE_FROM_SHARE, fi.HEEL_WALL_SHARE),
          (0.15, 0.5, 0.85, 0.25))
    check("insole OPEN_GATES", {k: v[:2] for k, v in fi.OPEN_GATES.items()},
          {"insole_cover": ("min", 0.80), "strap_share": ("min", 0.08), "insole_step": ("max", 0.035)})
    check("fit OPEN_GATES", ff.OPEN_GATES, {"strap_inside_share": ("max", 0.02), "strap_push_max_mm": ("max", 50.0),
                                           "sole_cover": ("min", 0.90), "sole_sink_mm": ("max", 8.0)})
    check("open fit constants", (ff.OPEN_ALLOW_M, ff.OPEN_EDGE_M, ff.STRAP_CLEAR_M, ff.OPEN_HEIGHT_CAP),
          (0.014, 0.005, 0.002, 2.0))
    check("versions", (fi.INSOLE_VERSION, ff.FOOTWEAR_FIT_VERSION, fc.CUT_VERSION), (14, 24, 7))

    print("[O1] the pump stays closed")
    pump = fi.analyse_arrays(*fx.wedge())
    check("pump kind", pump["kind"], "closed")
    check("pump toe_cover", pump["open"]["toe_cover"], 1.0, 1e-6)
    check("pump heel_wall", pump["open"]["heel_wall"], 1.0, 1e-6)
    check("pump gates keys", sorted(k for k in pump["gates"] if k not in ("ok", "reasons", "refusal")),
          ["insole_cover", "opening_share", "overknee", "shaft_closed_share", "vamp_cover"])

    print("[O2] the low-cut wedge stays closed")
    sandal = fi.analyse_arrays(*fx.wedge(roof_from=0.24))
    check("low-cut kind", sandal["kind"], "closed")
    check("low-cut toe_cover 19/36", sandal["open"]["toe_cover"], 19 / 36, 1e-6)
    check("low-cut heel_wall", sandal["open"]["heel_wall"], 1.0, 1e-6)
    check("low-cut flags", (sandal["open"]["toe_open"], sandal["open"]["heel_open"], sandal["open"]["low_vamp"]),
          (False, False, True))
    check("low-cut vamp_cover 19/91 (top level)", sandal["vamp_cover"], 19 / 91, 1e-6)
    check("low-cut opening_share", sandal["gates"]["opening_share"], 1.0, 1e-6)
    check("low-cut insole_step 0.8/239", sandal["gates"]["insole_step"], 0.8 / 239, 2e-6)
    check("low-cut accepted", (sandal["gates"]["ok"], sandal["gates"]["refusal"]), (True, None))
    check("low-cut gates keys", sorted(k for k in sandal["gates"] if k not in ("ok", "reasons", "refusal")),
          ["insole_cover", "insole_step", "opening_share", "overknee", "shaft_closed_share"])
    check("low-cut gates carry no vamp_cover", "vamp_cover" in sandal["gates"], False)

    print("[O3] the solid wedge")
    solid = fi.analyse_arrays(*fx.wedge(solid=True))
    check("solid kind", solid["kind"], "open")
    check("solid strap_share", solid["gates"]["strap_share"], 0.0, 1e-9)
    check("solid refused", (solid["gates"]["ok"], solid["gates"]["refusal"]), (False, fi.STRAPLESS_REFUSED))

    print("[O4] the slide")
    Ps, Fs = slide()
    ins = fi.analyse_arrays(Ps, Fs)
    check("slide kind", ins["kind"], "open")
    check("slide toe_cover / heel_wall", (ins["open"]["toe_cover"], ins["open"]["heel_wall"]), (0.0, 0.0))
    check("slide flags", (ins["open"]["toe_open"], ins["open"]["heel_open"]), (True, True))
    check("slide strap_share 73/240", ins["gates"]["strap_share"], 73 / 240, 2 / 240 + 1e-9)
    check("slide insole_step", ins["gates"]["insole_step"], 0.0, 1e-9)
    check("slide insole_cover", ins["gates"]["insole_cover"], 1.0, 1e-9)
    check("slide vamp_cover 35/91", ins["vamp_cover"], 35 / 91, 0.012)
    check("slide accepted", (ins["gates"]["ok"], ins["gates"]["refusal"]), (True, None))
    check("slide not flipped", ins["frame"]["flipped"], False)

    print("[O6] the slide on the feet")
    res, prims, joints = fit_of(Ps, Fs, ins)
    rec = res.record
    k = (0.25 + 0.014) / 0.26
    check("fit ok", (res.ok, res.reasons), (True, []))
    check("shoe_kind", rec.get("shoe_kind"), "open")
    check("k", rec["scale"]["k_m_per_unit"], k, 1e-6)
    check("length_m", rec["scale"]["length_m"], 0.264, 1e-6)
    check("width factor / widened / height factor",
          (rec["scale"]["width_factor"], rec["scale"]["open"]["widened"], rec["scale"]["open"]["height_factor"]),
          (1.0, 1.0, 1.0))
    check("height needed", rec["scale"]["open"]["height_needed"]["left"], 0.022 / (0.03 * k), 2e-3)
    for side in ("left", "right"):
        s = rec["sides"][side]
        check(f"{side} extension deg", s["extension"]["deg"], 0.0, 1e-4)
        check(f"{side} lift", s["lift_m"], 0.01 * k, 1e-6)
        check(f"{side} toe room mm", s["toe_room_mm"], 9.0, 1e-3)
        check(f"{side} heel x (m from the insole's rear end)", rec["diagnostics"][side]["heel_x_m"], 0.025, 1e-6)
        o = s["open"]
        check(f"{side} strap push / inside", (o["strap_push_max_mm"], o["strap_inside_share"]), (0.0, 0.0))
        check(f"{side} sole_cover", o["sole_cover"], 1.0, 1e-9)
        check(f"{side} sole_sink_mm", o["sole_sink_mm"], 0.0, 1e-3)
        check(f"{side} joint names", len(res.parts[side]["foot"].joint_names), 2)
    g = rec["gates"]
    check("open gates in the record", sorted(n for n in g if n in ff.OPEN_GATES), sorted(ff.OPEN_GATES))
    check("every gate ok", all(v["ok"] for v in g.values()), True)
    cut = rec["cut"]
    check("cut open, both sides", (cut.get("open"), sorted(cut["sides"])), (True, ["left", "right"]))
    check("cut side keys", all({"frame", "foot_joint", "toe_joint"} <= set(d) for d in cut["sides"].values()), True)
    same, stats = fc.apply_cut(prims[0], cut, joints)
    check("apply_cut returns the same primitive", same is prims[0], True)
    check("apply_cut stats", (stats["removed_faces"], stats["bisected_faces"], stats["new_vertices"]), (0, 0, 0))
    cg = fc.cut_gates(prims[0], res.parts, cut, joints=joints, body_before=prims[0])
    check("cut_gates", (cg["ok"], cg["gates"], cg["marks"]), (True, {}, None))

    print("[O7] a band lower than the foot")
    Pl, Fl = slide(r=0.012)
    low = fi.analyse_arrays(Pl, Fl)
    res7, _prims, _joints = fit_of(Pl, Fl, low)
    r7 = res7.record
    check("fit ok", (res7.ok, res7.reasons), (True, []))
    check("height factor", r7["scale"]["open"]["height_factor"], 0.022 / (0.012 * k), 2e-3)
    check("strap inside", max(s["open"]["strap_inside_share"] for s in r7["sides"].values()), 0.0)
    # the roof in bind space (extension 0: the stand is the bind + nothing): its height above the foot's top 0.02
    roof_y = max(float(np.asarray(res7.parts[s]["foot"].positions)[:, 1].max()) for s in ("left", "right"))
    check("roof above the insole = the foot's sole plane y 0 (m)", roof_y, 0.022, 1.5e-3)

    print("[O8] the closed pump on the same feet")
    Pp, Fp = fx.wedge()
    res8, prims8, joints8 = fit_of(Pp, Fp, pump)
    r8 = res8.record
    check("no shoe_kind", "shoe_kind" in r8, False)
    check("no open gates", [n for n in r8["gates"] if n in ff.OPEN_GATES], [])
    check("no open scale block", "open" in r8["scale"], False)
    if res8.ok:
        check("cut not open", fc.is_open(r8["cut"]), False)
        _p, st8 = fc.apply_cut(prims8[0], r8["cut"], joints8)
        check("the closed cut removes foot faces", st8["removed_faces"] > 0, True)
    else:
        check("pump fit ok", res8.reasons, [])

    print("[O9] toes pointing down in the bind pose")
    glb_flat = fx.foot_body_glb()
    feet_flat = ff.measure_feet(glb_mesh.body_arrays(glb_flat), glb_mesh.joint_bind_matrices(glb_flat))
    check("flat toes: toe pitch 0", [round(f.toe_pitch_deg, 9) for f in feet_flat.values()], [0.0, 0.0])
    check("[O6] toe counter = -(extension + slope)", [rec["sides"][s]["toe_counter"]["deg"] for s in ("left", "right")],
          [0.0, 0.0])
    glb15 = drooped_body_glb(15.0)
    feet15 = ff.measure_feet(glb_mesh.body_arrays(glb15), glb_mesh.joint_bind_matrices(glb15))
    for side, fm in feet15.items():
        check(f"{side} toe pitch 15 deg", fm.toe_pitch_deg, 15.0, 0.5)
    res9, _p9, _j9 = fit_of(Ps, Fs, ins, glb15)
    r9 = res9.record
    check("fit ok", (res9.ok, res9.reasons), (True, []))
    for side in ("left", "right"):
        s9 = r9["sides"][side]
        check(f"{side} toe counter = -(extension + slope + toe pitch)", s9["toe_counter"]["deg"],
              -(s9["extension"]["deg"] + s9["forepart_slope_deg"] + s9["open"]["toe_pitch_deg"]), 1e-5)
        check(f"{side} sole_sink_mm (toes on the sole)", s9["open"]["sole_sink_mm"], 0.0, 1.0)
    res9c, _p9c, _j9c = fit_of(Pp, Fp, pump, glb15)
    for side in ("left", "right"):
        s9c = res9c.record["sides"][side]
        check(f"closed pump {side}: toe counter = -(extension + slope)", s9c["toe_counter"]["deg"],
              -(s9c["extension"]["deg"] + s9c["forepart_slope_deg"]), 1e-5)

    print("[O10] the low-cut wedge fitted as a closed shoe on the same feet")
    Pw, Fw = fx.wedge(roof_from=0.24)
    res10, prims10, joints10 = fit_of(Pw, Fw, sandal)
    r10 = res10.record
    check("low-cut fit ok", (res10.ok, res10.reasons), (True, []))
    check("low-cut no shoe_kind", "shoe_kind" in r10, False)
    check("low-cut no open gates", [n for n in r10["gates"] if n in ff.OPEN_GATES], [])
    check("low-cut closed toe_front gate", "toe_front" in r10["gates"], True)
    check("low-cut no open scale block", "open" in r10["scale"], False)
    check("low-cut k = closed pump k", r10["scale"]["k_m_per_unit"], r8["scale"]["k_m_per_unit"], 1e-6)
    check("low-cut cut not open", fc.is_open(r10["cut"]), False)
    _p10, st10 = fc.apply_cut(prims10[0], r10["cut"], joints10)
    check("low-cut closed cut removes foot faces", st10["removed_faces"] > 0, True)

    print("FAILED: " + ", ".join(FAILED) if FAILED else "ALL OK")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
