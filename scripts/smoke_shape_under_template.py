#!/usr/bin/env python3
"""A body shape under a template piece takes the skin of the body the piece was draped on (``shape_under_template``).

Usage:
    ./.venv/bin/python scripts/smoke_shape_under_template.py

User report 2026-12-17 (Ragna): her figure stands on a meshed body shape (an in_body piece), the dress was draped on
the plain base body and grafted unchanged, and the shape (up to 34 mm outside the base) showed through the dress at
the shoulders and hips. Throwaway storage, no world, no hub, no Blender.

Fixture (metres, z up), derived by hand:
  base body  = flat grid z = 0, x and y in [-0.2, 0.2], 1 cm spacing (normals +z);
  the piece  = flat grid z = 0.01, x in [-0.1, 0.1], y in [-0.3, 0.3] (draped 1 cm over the base);
  the shape  = the base grid lifted to z = 0.02 — it stands 20 mm outside the base, 10 mm through the piece.
A base vertex is covered when every ``body_cover`` cone ray (half angle 65 deg) meets the piece: the rim ray reaches
z = 0.01 after 0.01 * tan 65 = 0.021 m sideways, so the covered base ends near |x| = 0.1 - 0.021 = 0.079
(+- one 4 mm voxel). Expected:
  [1] x = 0 (covered): pulled the full 20 mm -> z = 0 (within 0.5 mm);
  [2] |x| = 0.15 (more than ``FADE_M`` 0.02 past the covered skin, 0.071 away): not moved, z = 0.02;
  [3] the fade: z rises monotonically from x = 0.07 to x = 0.11 and lies strictly between 0 and 0.02 at x = 0.09;
  [4] a shape INSIDE the base (z = -0.005): nothing moves (``moved`` 0);
  [5] no piece: nothing moves; ``pull_prims`` on ``glb_mesh.Prim``-like rows returns only changed primitives;
  [6] the assembly state of a template clothing piece carries ``shape_under`` = ``VERSION`` (so every template figure
      re-assembles once), and ``_build`` calls ``_shape_under_templates`` before the cover cut.
"""
import inspect
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.core import paths  # noqa: E402
paths.init(tempfile.mkdtemp(prefix="shape-under-"))
from app.core import shape_under_template as su  # noqa: E402

FAILS = []


def check(label, ok, detail=""):
    print(("OK   " if ok else "FAIL ") + label + (f"  ({detail})" if detail else ""))
    if not ok:
        FAILS.append(label)


def grid(x0, x1, y0, y1, z, step=0.01):
    xs = np.arange(x0, x1 + 1e-9, step)
    ys = np.arange(y0, y1 + 1e-9, step)
    P = np.array([(x, y, z) for y in ys for x in xs])
    nx = len(xs)
    F = []
    for j in range(len(ys) - 1):
        for i in range(nx - 1):
            a = j * nx + i
            F += [(a, a + 1, a + nx + 1), (a, a + nx + 1, a + nx)]
    return P, np.array(F, np.int64)


base, bf = grid(-0.2, 0.2, -0.2, 0.2, 0.0)
piece = grid(-0.1, 0.1, -0.3, 0.3, 0.01)
shape = base + np.array([0, 0, 0.02])

new, st = su.pulled_positions(shape, base, bf, [piece])
row = np.abs(base[:, 1]) < 1e-9


def z_at(x):
    i = np.flatnonzero(row & (np.abs(base[:, 0] - x) < 1e-6))[0]
    return float(new[i, 2])


check("[1] covered: pulled the full 20 mm", abs(z_at(0.0)) < 0.0005, f"z {z_at(0.0):.4f}, {st}")
check("[2] 0.15 m out: untouched", abs(z_at(0.15) - 0.02) < 1e-9 and abs(z_at(-0.15) - 0.02) < 1e-9,
      f"{z_at(0.15):.4f}")
zs = [z_at(x) for x in (0.07, 0.08, 0.09, 0.10, 0.11)]
check("[3] the fade rises monotonically", all(b >= a - 1e-9 for a, b in zip(zs, zs[1:])), str([round(z, 4) for z in zs]))
check("[3] mid-fade between the two", 0.0 < z_at(0.09) < 0.02, f"{z_at(0.09):.4f}")
inside, st4 = su.pulled_positions(base - np.array([0, 0, 0.005]), base, bf, [piece])
check("[4] a shape inside the base does not move", st4["moved"] == 0 and np.array_equal(inside, base - [0, 0, 0.005]))
none, st5 = su.pulled_positions(shape, base, bf, [])
check("[5] no piece: nothing moves", st5["moved"] == 0 and np.array_equal(none, shape))


@dataclass
class Prim:
    positions: np.ndarray
    faces: np.ndarray
    attributes: dict = field(default_factory=dict)


far = Prim(np.array([[5.0, 5.0, 5.0], [5.1, 5.0, 5.0], [5.0, 5.1, 5.0]]), np.array([[0, 1, 2]]))
rep, _st = su.pull_prims([Prim(shape, bf, {"NORMAL": np.tile([0.0, 0.0, 1.0], (len(shape), 1))}), far],
                         [Prim(base, bf)], [piece])
check("[5] pull_prims returns only the changed primitive", sorted(rep) == [0])
check("[5] its NORMAL keeps one row per vertex", rep[0].attributes["NORMAL"].shape == shape.shape)

from app.core import garment_assembly as ga  # noqa: E402
src_state = inspect.getsource(ga._state)
src_build = inspect.getsource(ga._build)
check("[6] the state of a template piece carries shape_under",
      'entry["shape_under"] = shape_under_template.VERSION' in src_state)
check("[6] _build pulls before the cover cut",
      0 <= src_build.find("_shape_under_templates(") < src_build.find("_hide_covered_body("))

print(f"\nResult: {len(FAILS)} failure(s)")
raise SystemExit(1 if FAILS else 0)
