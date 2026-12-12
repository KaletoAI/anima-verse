"""Smoke: Ruling A118 / A216 — the neck-curve helpers (``app/core/accessory_curve.py``) on an analytic cylinder.

Usage: ./.venv/bin/python scripts/smoke_accessory_curve.py   (no server, no world; pure numpy/scipy)

The surface: a closed cylinder of radius R = 0.06 m (a neck), axis y, from y = 0 to y = 0.2, 256 sides, capped.
Its facets sit at the apothem R cos(π/256) = 0.06 · 0.999925 = 0.0599955 m, so every distance below holds to
±0.01 mm against the round cylinder.

Expected values, derived by hand:

[1] ``ray_hits`` from the axis point (0, 0.1, 0) along +x, +z, −x: each hits the wall at t = 0.0599955…0.06
    (outermost hit = the only one); a ray along +y from (0, 0.1, 0) hits the top cap at t = 0.1; a ray from
    (0.5, 0.1, 0) along +x hits nothing within 0.25 → NaN, face −1.
[2] An outer wall wins over an inner one: the same cylinder plus a second one of radius 0.05 inside it — the ray
    along +x from the axis returns t ≈ 0.06 (not 0.05).
[3] ``resample`` of the closed unit square (4 corners) to 8 points: perimeter 4, spacing 0.5 → the corners and
    the edge midpoints, every consecutive distance 0.5 (±1e-9).
[4] ``weld``: two triangles sharing an edge but with duplicated vertices (6 vertices) → 4 vertices, faces
    re-indexed onto them.
[5] ``settle_out`` with clearance 1.7 mm: a ring of 48 points at y = 0.1 and radius 0.05 (1 cm INSIDE) and a ring
    at radius 0.075 (13 mm off) both end at radius R + 0.0017 = 0.0617 (±0.02 mm): the push moves a point to
    exactly the clearance along (point − its closest surface point), out of the skin or back toward it.
[6] A216 review H2 — a neck under hair: the neck cylinder (R 0.06, with an inner wall at 0.055, as the generated
    bodies have) inside a hair shell, a closed cylinder of radius 0.09 from y = 0.05 to 0.2. A ray along +x from
    (0, 0.1, 0): pick ``outer`` → 0.09 (the hair, the old rule); pick ``layer`` → ≈ 0.06 (the skin: first hit 0.055,
    the last within LAYER_M 0.016 of it is 0.06; 0.09 is 0.035 farther). ``side_height`` from y 0.1 with the
    shoulders 0.05 off the axis (bound 1.3 · 0.05 = 0.065 ≥ 0.06) → 0.1 (no lift); with the shoulders 0.04 off
    (bound 0.052 < 0.06) no height qualifies → ``ValueError``.
[7] Low Neck bone on a high trapezius (``LIFT_NECK_SHARE`` = 0.75): a closed surface of revolution around y with the
    Neck bone head at y = 0 and shoulders at x = ±0.05 (``side_bound`` = 1.3 · 0.05 = 0.065 m). Below y = 0 a chest
    cylinder r = 0.1305 m (y = −0.06..0); from y = 0 to y = 0.0705 m a 45° trapezius frustum r(y) = 0.1305 − y into
    the neck cylinder r = 0.06 m (y = 0.0705..0.20). At the probe y = 0.05, r = 0.0805 (1.3 · 0.0805 = 0.10465 >
    0.065 → limit = 0.065); r(y) > 0.065 for y < 0.0655 m (at y = 0.064, r = 0.0665 > 0.065), so every 2 mm step is
    outside the bound until step 33 at y = 0.066 m (6.6 cm, first 2 mm step ≥ 0.0655 m, r = 0.0645 ≤ 0.065). With
    Head at y = 0.094 m (9.4 cm above Neck), ``lift_max`` = max(0.06, 0.75 · 0.094) = 0.0705 m → ``side_height`` and
    ``neck_curve_detail`` find 0.066 m; with Head at y = 0.071 m (0.75 · 0.071 = 0.05325 < 0.06 → ``lift_max`` =
    0.06 m) or without a Head bone ``side_height`` with the shoulder bound finds nothing within 6 cm, and
    ``neck_curve_detail`` falls back to the neck's own width bound alone (owner 2026-12-12, Torvald's thick neck):
    limit 1.3 · 0.0805 = 0.10465, r(y) = 0.1305 − y ≤ 0.10465 for y ≥ 0.02585 → the first 2 mm step 0.026 m.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import numpy as np  # noqa: E402
from app.core import accessory_curve as ac  # noqa: E402

FAIL = []


def check(name, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{name}: {got!r}" + ("" if ok else f" (expected {want!r})"))
    if not ok:
        FAIL.append(name)


def cylinder(radius, sides=256, h=0.2):
    a = 2 * np.pi * np.arange(sides) / sides
    ring = np.stack([radius * np.cos(a), np.zeros(sides), radius * np.sin(a)], 1)
    P = np.concatenate([ring, ring + [0, h, 0], [[0, 0, 0], [0, h, 0]]])
    lo, hi, cb, ct = 0, sides, 2 * sides, 2 * sides + 1
    F = []
    for i in range(sides):
        j = (i + 1) % sides
        F += [[lo + i, hi + i, lo + j], [lo + j, hi + i, hi + j], [cb, lo + i, lo + j], [ct, hi + j, hi + i]]
    return P, np.array(F, np.int64)


P, F = cylinder(0.06)
o = np.array([[0, 0.1, 0]] * 4 + [[0.5, 0.1, 0]], float)
d = np.array([[1, 0, 0], [0, 0, 1], [-1, 0, 0], [0, 1, 0], [1, 0, 0]], float)
t, f = ac.ray_hits(P, F, o, d)
check("[1] walls", bool(np.all((t[:3] >= 0.0599955 - 1e-7) & (t[:3] <= 0.06 + 1e-9))), True)
check("[1] cap", round(float(t[3]), 9), 0.1)
check("[1] miss", (bool(np.isnan(t[4])), int(f[4])), (True, -1))

P2, F2 = cylinder(0.05)
Pb = np.concatenate([P, P2])
Fb = np.concatenate([F, F2 + len(P)])
t, _ = ac.ray_hits(Pb, Fb, o[:1], d[:1])
check("[2] outer wall wins", bool(abs(float(t[0]) - 0.06) < 1e-4), True)

sq = np.array([[0, 0, 0], [1, 0, 0], [1, 0, 1], [0, 0, 1]], float)
rs = ac.resample(sq, 8)
steps = np.linalg.norm(np.roll(rs, -1, 0) - rs, axis=1)
check("[3] 8 points", rs.shape, (8, 3))
check("[3] spacing 0.5", bool(np.allclose(steps, 0.5, atol=1e-9)), True)

Pd = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], float)
Fd = np.array([[0, 1, 2], [3, 4, 5]])
Pw, Fw = ac.weld(Pd, Fd)
check("[4] welded vertices", len(Pw), 4)
check("[4] faces share the edge", len(set(Fw[0]) & set(Fw[1])), 2)

a = 2 * np.pi * np.arange(48) / 48
for r0 in (0.05, 0.075):
    ring = np.stack([r0 * np.cos(a), np.full(48, 0.1), r0 * np.sin(a)], 1)
    out = ac.settle_out(ring, P, F, 0.0017)
    rad = np.linalg.norm(out[:, [0, 2]], axis=1)
    print(f"       start {r0}: radius {rad.min():.6f} … {rad.max():.6f}")
    check(f"[5] start radius {r0} → 0.0617", bool(np.all(np.abs(rad - 0.0617) <= 2e-5)), True)

Pi, Fi = cylinder(0.055)
Ph, Fh = cylinder(0.09, h=0.15)
Ph = Ph + [0, 0.05, 0]
Pn = np.concatenate([P, Pi, Ph])
Fn = np.concatenate([F, Fi + len(P), Fh + len(P) + len(Pi)])
o1, d1 = np.array([[0, 0.1, 0]], float), np.array([[1, 0, 0]], float)
t_out, _ = ac.ray_hits(Pn, Fn, o1, d1)
t_lay, _ = ac.ray_hits(Pn, Fn, o1, d1, pick="layer")
check("[6] outer finds the hair", bool(abs(float(t_out[0]) - 0.09) < 1e-3), True)
check("[6] layer finds the skin", bool(abs(float(t_lay[0]) - 0.06) < 1e-3), True)
centre = np.array([0, 0.1, 0.0])
check("[6] side height, bound 0.065", round(ac.side_height(Pn, Fn, centre, 0.1, 0.05, max_side=0.065), 6), 0.1)
try:
    ac.side_height(Pn, Fn, centre, 0.1, 0.05, max_side=1.3 * 0.04)
    check("[6] bound 0.052 refuses", "no error", "ValueError")
except ValueError:
    check("[6] bound 0.052 refuses", "ValueError", "ValueError")
check("[6] side_bound", round(ac.side_bound({"neck": np.zeros(3), "leftshoulder": np.array([0.05, 0, 0]),
                                             "rightshoulder": np.array([-0.05, 0, 0])}), 6), 0.065)


def revolve(profile, sides=256):
    a = 2 * np.pi * np.arange(sides) / sides
    rings = [np.stack([r * np.cos(a), np.full(sides, y), r * np.sin(a)], 1) for y, r in profile]
    cb, ct = len(profile) * sides, len(profile) * sides + 1
    P = np.concatenate([*rings, [[0, profile[0][0], 0], [0, profile[-1][0], 0]]])
    F = []
    for k in range(len(profile) - 1):
        lo, hi = k * sides, (k + 1) * sides
        for i in range(sides):
            j = (i + 1) % sides
            F += [[lo + i, hi + i, lo + j], [lo + j, hi + i, hi + j]]
    top = (len(profile) - 1) * sides
    for i in range(sides):
        j = (i + 1) % sides
        F += [[cb, i, j], [ct, top + j, top + i]]
    return P, np.array(F, np.int64)


Pt, Ft = revolve([(-0.06, 0.1305), (0.0, 0.1305), (0.0705, 0.06), (0.20, 0.06)])
bones_base = {"neck": np.zeros(3), "leftshoulder": np.array([0.05, 0, 0]), "rightshoulder": np.array([-0.05, 0, 0])}
bones_94 = {**bones_base, "head": np.array([0.0, 0.094, 0.0])}
bones_71 = {**bones_base, "head": np.array([0.0, 0.071, 0.0])}
check("[7] lift_max 9.4 cm", round(ac.lift_max(bones_94), 6), 0.0705)
check("[7] lift_max 7.1 cm", round(ac.lift_max(bones_71), 6), 0.06)
check("[7] lift_max no head", round(ac.lift_max(bones_base), 6), 0.06)
check("[7] side_height 9.4 cm → 0.066",
      round(ac.side_height(Pt, Ft, np.zeros(3), 0.0, 0.0, max_side=ac.side_bound(bones_94),
                           max_lift=ac.lift_max(bones_94)), 6), 0.066)
detail_94 = ac.neck_curve_detail(Pt, Ft, bones_94, drop_m=0.04, offset_m=0.0025)
check("[7] neck_curve_detail 9.4 cm side_y", round(detail_94["landmarks"]["side_y"], 6), 0.066)
for label, b in (("7.1 cm", bones_71), ("no head", bones_base)):
    try:
        ac.side_height(Pt, Ft, np.zeros(3), 0.0, 0.0, max_side=ac.side_bound(b), max_lift=ac.lift_max(b))
        check(f"[7] {label} side_height with the shoulder bound refuses", "no error", "ValueError")
    except ValueError:
        check(f"[7] {label} side_height with the shoulder bound refuses", "ValueError", "ValueError")
    check(f"[7] {label} neck_curve_detail falls back to the neck width → side_y 0.026",
          round(ac.neck_curve_detail(Pt, Ft, b, drop_m=0.04, offset_m=0.0025)["landmarks"]["side_y"], 6), 0.026)

if FAIL:
    print(f"\n{len(FAIL)} check(s) failed: {FAIL}")
    sys.exit(1)
print("\nall checks passed")
