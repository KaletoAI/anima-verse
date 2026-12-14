"""Smoke: a bodice row under the chest band hangs from the rows above it (``garment_template_build.hang_row``).

Usage:
    ./.venv/bin/python scripts/smoke_bodice_hang.py

No server, no world DB, no Blender: the builder module is imported with stub Blender modules and only its numpy
function ``hang_row`` is called. ``hang_row`` does not exist at 4893d20f0 — there every row under the band stood on
the circle of its girth, which round a wide, flat torso stood 10-12 cm off the back (user report 2026-12-14: a bulge
on the back of nearly every shirt and jacket).

The ring has four columns at 0, 90, 180, 270 degrees (side, back = +y, side, front = -y); its perimeter is the
polygon through the four points, each edge sqrt(r_i^2 + r_j^2).

[H1] the running profile: row 1 r0 = (0.18, 0.12, 0.18, 0.14) on an empty profile -> profile = r0. Row 2
     r0 = (0.15, 0.10, 0.15, 0.11) -> the profile stays (0.18, 0.12, 0.18, 0.14): the back falls straight from 0.12,
     it does not follow the body in to 0.10.
[H2] the girth is more than the profile: profile perimeter 2 sqrt(0.18^2 + 0.12^2) + 2 sqrt(0.18^2 + 0.14^2)
     = 2 x 0.216333 + 2 x 0.228035 = 0.888736. circ 1.0 -> every column + (1.0 - 0.888736) / 2 pi = 0.017708:
     back 0.137708, front 0.157708, side 0.197708. (The old circle 1.0 / 2 pi = 0.159155 stood 59 mm off a back at
     0.10; here 37.7 mm.)
[H3] the girth is less than the profile: circ 0.80; body perimeter 2 sqrt(0.15^2 + 0.10^2) + 2 sqrt(0.15^2 + 0.11^2)
     = 2 x 0.180278 + 2 x 0.186011 = 0.732578; k = (0.80 - 0.732578) / (0.888736 - 0.732578) = 0.431755: back
     0.10 + k x 0.02 = 0.108635, side 0.15 + k x 0.03 = 0.162953 (a fitted waist stays near the body).
[H4] the girth is less than the body itself: circ 0.70 -> k 0, the row is r0 (never inside the body).
[H5] a dress's skirt blends back into the circle (``skirt_share``, SKIRT_BLEND_M 0.08, smoothstep): waist 1.00 ->
     z 1.02 0, z 1.00 0, z 0.96 (t 0.5) 0.5, z 0.94 (t 0.75) 0.75^2 (3 - 1.5) = 0.84375, z 0.90 1; a top at z 0.90 0,
     a dress without a waist 0.
"""
from __future__ import annotations

import math
import sys
import types
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FAILS = []


def check(label, got, want, tol=None):
    ok = (abs(float(got) - float(want)) <= tol) if tol is not None else got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}" + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def build_module():
    """The builder module with stub Blender modules (only its numpy functions are called)."""
    for name in ("bpy", "bmesh"):
        sys.modules.setdefault(name, types.ModuleType(name))
    mu = types.ModuleType("mathutils")
    mu.Vector = tuple
    mu.Matrix = tuple
    sys.modules.setdefault("mathutils", mu)
    bvh = types.ModuleType("mathutils.bvhtree")
    bvh.BVHTree = object
    sys.modules.setdefault("mathutils.bvhtree", bvh)
    kd = types.ModuleType("mathutils.kdtree")
    kd.KDTree = object
    sys.modules.setdefault("mathutils.kdtree", kd)
    sys.path.insert(0, str(ROOT / "app" / "blender" / "scripts"))
    import garment_template_build as gb
    return gb


def main() -> int:
    gb = build_module()
    ang = np.radians([0.0, 90.0, 180.0, 270.0])

    print("[H1] the running profile")
    hang = np.zeros(4)
    gb.hang_row(hang, np.array([0.18, 0.12, 0.18, 0.14]), ang, 10.0)
    gb.hang_row(hang, np.array([0.15, 0.10, 0.15, 0.11]), ang, 10.0)
    for i, want in enumerate((0.18, 0.12, 0.18, 0.14)):
        check(f"profile column {i}", round(float(hang[i]), 6), want, 1e-9)

    print("[H2] girth more than the profile")
    r = gb.hang_row(np.array([0.18, 0.12, 0.18, 0.14]), np.array([0.15, 0.10, 0.15, 0.11]), ang, 1.0)
    check("back", float(r[1]), 0.137708, 2e-6)
    check("front", float(r[3]), 0.157708, 2e-6)
    check("side", float(r[0]), 0.197708, 2e-6)

    print("[H3] girth less than the profile")
    r = gb.hang_row(np.array([0.18, 0.12, 0.18, 0.14]), np.array([0.15, 0.10, 0.15, 0.11]), ang, 0.80)
    check("back", float(r[1]), 0.108635, 2e-6)
    check("side", float(r[0]), 0.162953, 2e-6)

    print("[H4] girth less than the body")
    r = gb.hang_row(np.array([0.18, 0.12, 0.18, 0.14]), np.array([0.15, 0.10, 0.15, 0.11]), ang, 0.70)
    for i, want in enumerate((0.15, 0.10, 0.15, 0.11)):
        check(f"column {i} on the body", round(float(r[i]), 9), want, 1e-9)

    print("[H5] the skirt of a dress")
    check("SKIRT_BLEND_M", gb.SKIRT_BLEND_M, 0.08)
    for z, want in ((1.02, 0.0), (1.00, 0.0), (0.96, 0.5), (0.94, 0.84375), (0.90, 1.0)):
        check(f"dress at z {z}", gb.skirt_share("dress", 1.0, z), want, 1e-9)
    check("top at z 0.90", gb.skirt_share("top", 1.0, 0.90), 0.0)
    check("dress without a waist", gb.skirt_share("dress", None, 0.90), 0.0)

    print("FAIL: " + ", ".join(FAILS) if FAILS else "all checks passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
