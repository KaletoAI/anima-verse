"""Synthetic shoe meshes shared by the footwear smoke scripts; no storage imports.

The wedge pump (plan docs/superpowers/plans/2026-11-10-footwear-rigid-shoes.md, Task 5 Step 1), in the
mesher's own coordinates (Y up, x heel -> toe, z lateral), length 0.26, width 0.08:

- sole solid over the full width: top h(x) = 0.09 on [0, 0.05], linear to 0.01 at 0.15, 0.01 on
  [0.15, 0.26]; bottom at 0 (facing down); end faces at x = 0 and x = 0.26;
- zero-thickness side walls at z = +-0.04 from the ground up to h(x) + 0.03, tessellated every 0.01;
- a vamp roof (facing up) at h(x) + 0.03 over x in [roof_from, 0.26] (0.18 = the closed pump,
  0.24 = the sandal variant);
- optionally a thin vertical fin at z = 0 over the toe end rising to 0.15 (vertical, so no ray hits it and
  the topline ignores it because it sits at z = 0) that makes the TOE end the taller one for the
  provisional heel rule;
- ``shaft``: a boot variant — the side walls over x in [0, 0.10] rise to ``shaft``, tessellated every 0.01 in y
  (rows at 0, 0.01, …, ``shaft``; boots plan Task 6 — the split's band needs vertex rows at the ankle), the rest of
  the wedge keeps its single-quad walls;
- ``cap`` (boots plan Task 5, spec 2026-11-11 § 6.1): an up-facing disc of quads at y = ``shaft`` over the
  shaft's footprint x in [0, 0.10] x z in [-0.04, 0.04] on the 0.01 grid — 10 x 8 quads = 160 triangles, a
  single-view mesher's closure of the collar it could not see into;
- ``open_side`` (same task): the +z wall over x in [0, 0.10] stays at the pump's h(x) + WALL instead of rising to
  ``shaft`` — a mesher hole in the shaft: the tube has only its -z wall above the quarter;
- ``shaft_ends`` (boots P2 fix 1, Ruling 8c): a back wall at x = 0 and a front wall at x = 0.10 over z in
  [-HALF_W, HALF_W], from the pump's wall top h(x) + WALL up to ``shaft``, on the 0.01 grid — the tube closed at
  its ends; with ``open_side`` the three remaining walls are a U whose open side is the LONG one;
- ``tab`` (same): a pull tab — a closed 0.02 x 0.02 loop (four walls, 0.01 grid) over x in [0.04, 0.06] x z in
  [-0.01, 0.01] standing on the shaft's top ring from y = ``shaft`` to ``shaft`` + 0.03;
- ``rim`` (boots P3 Task 9, the P2 carry): a flat collar rim — up-facing quads at y = ``shaft`` from |z| = HALF_W out
  to HALF_W + ``rim`` along both shaft walls over x in [0, 0.10] on the 0.01 grid, 10 x 2 quads = 40 triangles: the
  top of a real mesh's wall thickness, which lies OUTSIDE the opening and is no cap;
- ``flare``: a flared shaft (boots plan Task 2, spec 2026-11-11 § 5 F5 / § 6.1) — two extra walls over x in
  [0, 0.10] that lean OUT from z = +-HALF_W at y = 0.05 to z = +-``flare`` at y = 0.16, open at the bottom (a
  vertical ray over |z| in (0.04, ``flare``) hits the leaning wall at 0.05 .. 0.16, never the ground; its face
  normal's up component is 0.02 / hypot(0.11, 0.02) = 0.18 < UP_MIN, so it is never an insole candidate);
- ``solid=True``: the closed solid wedge — the sole alone (side faces from the ground to h(x), no walls above
  it, no roof), i.e. a mesher result whose top surface would be read as the insole.

``clog`` is the closed flat clog of the cut smokes (its docstring): the one fixture shoe a rigid box foot
passes the cut gates in.

Every quad is two triangles over the 0.01 x-grid; each face is wound so its normal points outward
(up for the sole top and the roof, down for the bottom, +-z for the walls).
"""
import math

import numpy as np

LENGTH = 0.26
HALF_W = 0.04
WALL = 0.03


def h(x: float) -> float:
    """Top of the sole (the insole) at ``x``."""
    if x <= 0.05:
        return 0.09
    if x <= 0.15:
        return 0.09 - 0.8 * (x - 0.05)
    return 0.01


def wedge(roof_from: float = 0.18, *, fin: bool = False, rotate_180: bool = False, solid: bool = False,
          shaft: float = 0.0, flare: float = 0.0, cap: bool = False, open_side: bool = False,
          shaft_ends: bool = False, tab: bool = False, rim: float = 0.0, tongue: bool = False):
    """``(positions (N, 3), faces (M, 3))`` of the wedge pump (module docstring); ``shaft`` > 0 raises the
    side walls over the rear x in [0, 0.10] to that height (a boot shaft; topline there = ``shaft``); ``flare``
    > HALF_W adds the leaning flare walls over the same x; ``cap`` closes the shaft's top with an up-facing disc,
    ``open_side`` leaves the +z shaft wall at the pump's wall height, ``shaft_ends`` closes the shaft's ends with a
    back and a front wall, ``tab`` puts a pull-tab loop on its top ring, ``rim`` > 0 a flat collar rim of that
    width outside both shaft walls (module docstring). ``tongue`` (boots plan Task 9 fix 5) raises a low shoe's
    tongue above the shaft slab floor at the midline, x in [0.08, 0.12]: a flat panel at z = 0 from y 0.10 to 0.18
    (4 x 8 quads, facing +z) under a closed box z in [-0.015, 0.015] from 0.18 to 0.20 with an up-facing lid at 0.20
    (its x walls 3 x 2, z walls 4 x 2, lid 4 x 3 quads, every cell 0.01) — the live sneakers' thick tongue top over
    the open flap below it."""
    P, F = [], []

    def tri(a, b, c, facing):
        a, b, c = (np.asarray(v, np.float64) for v in (a, b, c))
        n = np.cross(b - a, c - a)
        if np.dot(n, facing) < 0:
            b, c = c, b
        base = len(P)
        P.extend([a, b, c])
        F.append((base, base + 1, base + 2))

    def quad(p00, p10, p11, p01, facing):
        tri(p00, p10, p11, facing)
        tri(p00, p11, p01, facing)

    xs = [round(0.01 * i, 10) for i in range(27)]
    up, down = (0, 1, 0), (0, -1, 0)
    wall = 0.0 if solid else WALL
    for x0, x1 in zip(xs[:-1], xs[1:]):
        h0, h1 = h(x0), h(x1)
        # sole top and bottom over the full width
        quad((x0, h0, -HALF_W), (x1, h1, -HALF_W), (x1, h1, HALF_W), (x0, h0, HALF_W), up)
        quad((x0, 0, -HALF_W), (x1, 0, -HALF_W), (x1, 0, HALF_W), (x0, 0, HALF_W), down)
        # side walls from the ground to h + WALL (to h for the solid wedge)
        t0, t1 = h0 + wall, h1 + wall
        in_shaft = bool(shaft) and x1 <= 0.10 + 1e-9
        for z, facing in ((HALF_W, (0, 0, 1)), (-HALF_W, (0, 0, -1))):
            if in_shaft and not (open_side and z > 0):
                rows = [round(0.01 * j, 10) for j in range(int(round(shaft / 0.01)) + 1)]
                if abs(rows[-1] - shaft) > 1e-9:
                    rows.append(shaft)
                for ya, yb in zip(rows[:-1], rows[1:]):
                    quad((x0, ya, z), (x1, ya, z), (x1, yb, z), (x0, yb, z), facing)
            else:
                quad((x0, 0, z), (x1, 0, z), (x1, t1, z), (x0, t0, z), facing)
        if in_shaft and cap:
            for j in range(8):
                z0, z1 = -HALF_W + 0.01 * j, -HALF_W + 0.01 * (j + 1)
                quad((x0, shaft, z0), (x1, shaft, z0), (x1, shaft, z1), (x0, shaft, z1), up)
        if in_shaft and rim > 0.0:
            for sgn in (1.0, -1.0):
                z0, z1 = sgn * HALF_W, sgn * (HALF_W + rim)
                quad((x0, shaft, z0), (x1, shaft, z0), (x1, shaft, z1), (x0, shaft, z1), up)
        if not solid and x0 >= roof_from - 1e-9:
            quad((x0, h0 + WALL, -HALF_W), (x1, h1 + WALL, -HALF_W), (x1, h1 + WALL, HALF_W),
                 (x0, h0 + WALL, HALF_W), up)
        if flare > HALF_W and x1 <= 0.10 + 1e-9:
            for sgn in (1.0, -1.0):
                quad((x0, 0.05, sgn * HALF_W), (x1, 0.05, sgn * HALF_W), (x1, 0.16, sgn * flare),
                     (x0, 0.16, sgn * flare), (0, 0, sgn))
    # end faces of the sole
    quad((0, 0, -HALF_W), (0, h(0), -HALF_W), (0, h(0), HALF_W), (0, 0, HALF_W), (-1, 0, 0))
    quad((LENGTH, 0, -HALF_W), (LENGTH, h(LENGTH), -HALF_W), (LENGTH, h(LENGTH), HALF_W), (LENGTH, 0, HALF_W),
         (1, 0, 0))
    if fin:
        quad((0.24, 0.04, 0), (LENGTH, 0.04, 0), (LENGTH, 0.15, 0), (0.24, 0.15, 0), (0, 0, 1))
    if shaft and shaft_ends:
        for x, facing in ((0.0, (-1, 0, 0)), (0.10, (1, 0, 0))):
            y_from = h(x) + WALL
            rows = [y_from] + [round(0.01 * j, 10) for j in range(int(math.floor(y_from / 0.01)) + 1,
                                                                  int(round(shaft / 0.01)) + 1)]
            if abs(rows[-1] - shaft) > 1e-9:
                rows.append(shaft)
            for ya, yb in zip(rows[:-1], rows[1:]):
                for j in range(8):
                    z0, z1 = -HALF_W + 0.01 * j, -HALF_W + 0.01 * (j + 1)
                    quad((x, ya, z0), (x, ya, z1), (x, yb, z1), (x, yb, z0), facing)
    if tongue:
        for i in range(4):
            xa, xb = 0.08 + 0.01 * i, 0.09 + 0.01 * i
            for j in range(8):
                quad((xa, 0.10 + 0.01 * j, 0.0), (xb, 0.10 + 0.01 * j, 0.0), (xb, 0.11 + 0.01 * j, 0.0),
                     (xa, 0.11 + 0.01 * j, 0.0), (0, 0, 1))
            for j in range(2):
                ya, yb = 0.18 + 0.01 * j, 0.19 + 0.01 * j
                for z, facing in ((0.015, (0, 0, 1)), (-0.015, (0, 0, -1))):
                    quad((xa, ya, z), (xb, ya, z), (xb, yb, z), (xa, yb, z), facing)
            for c in range(3):
                za, zb = -0.015 + 0.01 * c, -0.005 + 0.01 * c
                quad((xa, 0.20, za), (xb, 0.20, za), (xb, 0.20, zb), (xa, 0.20, zb), up)
        for x, facing in ((0.08, (-1, 0, 0)), (0.12, (1, 0, 0))):
            for c in range(3):
                za, zb = -0.015 + 0.01 * c, -0.005 + 0.01 * c
                for j in range(2):
                    ya, yb = 0.18 + 0.01 * j, 0.19 + 0.01 * j
                    quad((x, ya, za), (x, ya, zb), (x, yb, zb), (x, yb, za), facing)
    if shaft and tab:
        rows = [round(shaft + 0.01 * j, 10) for j in range(4)]
        for ya, yb in zip(rows[:-1], rows[1:]):
            for x0, x1 in ((0.04, 0.05), (0.05, 0.06)):
                quad((x0, ya, -0.01), (x1, ya, -0.01), (x1, yb, -0.01), (x0, yb, -0.01), (0, 0, -1))
                quad((x0, ya, 0.01), (x1, ya, 0.01), (x1, yb, 0.01), (x0, yb, 0.01), (0, 0, 1))
            for z0, z1 in ((-0.01, 0.0), (0.0, 0.01)):
                quad((0.04, ya, z0), (0.04, ya, z1), (0.04, yb, z1), (0.04, yb, z0), (-1, 0, 0))
                quad((0.06, ya, z0), (0.06, ya, z1), (0.06, yb, z1), (0.06, yb, z0), (1, 0, 0))
    positions = np.asarray(P, np.float64)
    if rotate_180:                        # 180 deg about Y: (x, y, z) -> (-x, y, -z), winding kept
        positions = positions * np.array([-1.0, 1.0, -1.0])
    return positions, np.asarray(F, np.int64)


def shoe_garment(positions, faces):
    """The wedge as an unskinned ``glb_mesh.GarmentMesh`` (what the fit gets from the prepared GLB), each
    vertex carrying its face's unit normal (the wedge's vertices are not shared)."""
    from app.core import glb_mesh
    P = np.asarray(positions, np.float64)
    F = np.asarray(faces, np.int64)
    n = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    N = np.zeros_like(P)
    N[F.ravel()] = np.repeat(n, 3, axis=0)
    return glb_mesh.GarmentMesh(positions=P, normals=N, uvs=np.zeros((len(P), 2)), indices=F,
                                joints=np.zeros((len(P), 4), np.int64), weights=np.zeros((len(P), 4)),
                                joint_names=[])


# --- the closed flat clog (Task 14 / 15) ---------------------------------------------------------------------------

def clog():
    """``(positions, faces)`` of the closed flat clog (smoke_footwear_cut.py [X7], smoke_footwear_fit_step.py), in
    the mesher's coordinates: a sole solid x in [0.01, 0.26] with its top (the insole) at 0.01, a floor plate
    from x = 0, side walls z = +-0.04 from the ground to 0.05 over x < 0.04 (the heel counter stands taller than
    the toe box: the analysis' heel rule), 0.035 behind the throat, 0.04 from x = 0.1825 on, a roof at 0.04 over
    [0.1825, 0.26], a heel-counter face at x = 0, the sole's rear end at 0.01, the toe-box front at 0.26 (walls
    tessellated every 0.0025). Closed everywhere, so the cut gates' flood fill stays outside."""
    L, HW, TOP, X0, STEP, W_LO, W_HI, ROOF = 0.26, 0.04, 0.01, 0.01, 0.1825, 0.035, 0.04, 0.04
    COUNTER, COUNTER_TO = 0.05, 0.04          # the heel counter stands taller than the toe box: the heel rule
    P, F = [], []

    def tri(a, b, c, facing):
        a, b, c = (np.asarray(v, np.float64) for v in (a, b, c))
        if np.dot(np.cross(b - a, c - a), facing) < 0:
            b, c = c, b
        base = len(P)
        P.extend([a, b, c])
        F.append((base, base + 1, base + 2))

    def quad(p00, p10, p11, p01, facing):
        tri(p00, p10, p11, facing)
        tri(p00, p11, p01, facing)

    def wall(x):
        if x < COUNTER_TO - 1e-9:
            return COUNTER
        return W_LO if x < STEP - 1e-9 else W_HI

    xs = [round(0.0025 * i, 10) for i in range(105)]
    for x0, x1 in zip(xs[:-1], xs[1:]):
        if x0 >= X0 - 1e-9:
            quad((x0, TOP, -HW), (x1, TOP, -HW), (x1, TOP, HW), (x0, TOP, HW), (0, 1, 0))
        quad((x0, 0, -HW), (x1, 0, -HW), (x1, 0, HW), (x0, 0, HW), (0, -1, 0))
        for z, facing in ((HW, (0, 0, 1)), (-HW, (0, 0, -1))):
            quad((x0, 0, z), (x1, 0, z), (x1, wall(x1), z), (x0, wall(x0), z), facing)
        if x0 >= STEP - 1e-9:
            quad((x0, ROOF, -HW), (x1, ROOF, -HW), (x1, ROOF, HW), (x0, ROOF, HW), (0, 1, 0))
    quad((0, 0, -HW), (0, COUNTER, -HW), (0, COUNTER, HW), (0, 0, HW), (-1, 0, 0))        # heel counter
    quad((X0, 0, -HW), (X0, TOP, -HW), (X0, TOP, HW), (X0, 0, HW), (-1, 0, 0))          # sole's rear end
    quad((L, 0, -HW), (L, ROOF, -HW), (L, ROOF, HW), (L, 0, HW), (1, 0, 0))              # toe box front
    return np.asarray(P, np.float64), np.asarray(F, np.int64)


def flat_boot(shaft: float = 0.16, half_w: float = 0.04, shaft_to: float = 0.10, pull_tab: float = 0.0):
    """``(positions, faces)`` of the closed flat boot (boots plan Task 6, spec 2026-11-11 § 6.2–6.4): the ``clog()``
    with ``half_w`` as its half-width whose side walls over x in [0, ``shaft_to``] (0.10) rise to ``shaft`` (rows every
    0.01 in y, so the split's band has vertex rows), a back wall at x = 0 to ``shaft`` and a front wall at x =
    ``shaft_to`` from the clog's wall height W_LO (0.035, above the box foot's top at 0.03 k) to ``shaft`` — a closed
    tube on the flat clog; in front of ``shaft_to`` the clog is unchanged (walls 0.035 / 0.04, the roof over [0.1825,
    0.26]). Unwelded like the clog (every quad its own vertices); ``garment_fit.weld`` joins them (boots plan Task 9:
    the shaft push smooths over the mesh's connectivity, an unwelded tube cracks at its corners). ``pull_tab`` > 0
    (boots plan Task 9 fix 2): a back pull tab — one flat panel at x = 0 over z in [-0.01, 0.01] from y = ``shaft`` to
    ``shaft`` + ``pull_tab``, rows every 0.01 (and its top), facing -x: the shaft's highest vertex stands above the
    closed collar, which stays the tube's rim at ``shaft``."""
    L, HW, TOP, X0, STEP, W_LO, W_HI, ROOF = 0.26, half_w, 0.01, 0.01, 0.1825, 0.035, 0.04, 0.04
    SHAFT_TO = shaft_to
    P, F = [], []

    def tri(a, b, c, facing):
        a, b, c = (np.asarray(v, np.float64) for v in (a, b, c))
        if np.dot(np.cross(b - a, c - a), facing) < 0:
            b, c = c, b
        base = len(P)
        P.extend([a, b, c])
        F.append((base, base + 1, base + 2))

    def quad(p00, p10, p11, p01, facing):
        tri(p00, p10, p11, facing)
        tri(p00, p11, p01, facing)

    def wall(x):
        return W_LO if x < STEP - 1e-9 else W_HI

    rows = [round(0.01 * j, 10) for j in range(int(round(shaft / 0.01)) + 1)]
    if abs(rows[-1] - shaft) > 1e-9:
        rows.append(shaft)
    xs = [round(0.0025 * i, 10) for i in range(105)]
    for x0, x1 in zip(xs[:-1], xs[1:]):
        if x0 >= X0 - 1e-9:
            quad((x0, TOP, -HW), (x1, TOP, -HW), (x1, TOP, HW), (x0, TOP, HW), (0, 1, 0))
        quad((x0, 0, -HW), (x1, 0, -HW), (x1, 0, HW), (x0, 0, HW), (0, -1, 0))
        for z, facing in ((HW, (0, 0, 1)), (-HW, (0, 0, -1))):
            if x1 <= SHAFT_TO + 1e-9:
                for ya, yb in zip(rows[:-1], rows[1:]):
                    quad((x0, ya, z), (x1, ya, z), (x1, yb, z), (x0, yb, z), facing)
            else:
                quad((x0, 0, z), (x1, 0, z), (x1, wall(x1), z), (x0, wall(x0), z), facing)
        if x0 >= STEP - 1e-9:
            quad((x0, ROOF, -HW), (x1, ROOF, -HW), (x1, ROOF, HW), (x0, ROOF, HW), (0, 1, 0))
    for ya, yb in zip(rows[:-1], rows[1:]):                                                   # back wall
        quad((0, ya, -HW), (0, yb, -HW), (0, yb, HW), (0, ya, HW), (-1, 0, 0))
        if yb > W_LO + 1e-9:                                                                  # front wall of the tube
            quad((SHAFT_TO, max(ya, W_LO), -HW), (SHAFT_TO, yb, -HW), (SHAFT_TO, yb, HW), (SHAFT_TO, max(ya, W_LO), HW),
                 (1, 0, 0))
    if pull_tab > 0.0:                                                                        # the back pull tab
        tab_rows = [round(shaft + 0.01 * j, 10) for j in range(int(math.floor(pull_tab / 0.01 + 1e-9)) + 1)]
        if abs(tab_rows[-1] - (shaft + pull_tab)) > 1e-9:
            tab_rows.append(shaft + pull_tab)
        for ya, yb in zip(tab_rows[:-1], tab_rows[1:]):
            quad((0, ya, -0.01), (0, yb, -0.01), (0, yb, 0.01), (0, ya, 0.01), (-1, 0, 0))
    quad((X0, 0, -HW), (X0, TOP, -HW), (X0, TOP, HW), (X0, 0, HW), (-1, 0, 0))          # sole's rear end
    quad((L, 0, -HW), (L, ROOF, -HW), (L, ROOF, HW), (L, 0, HW), (1, 0, 0))              # toe box front
    return np.asarray(P, np.float64), np.asarray(F, np.int64)


def solid_flat_boot(shaft: float = 0.20, vamp_h: float = 0.06, shaft_to: float = 0.10, half_w: float = 0.04,
                    arch_rise: float = 0.0, arch_center: float = 0.10):
    """``(positions, faces)`` of a closed outer-skin solid boot (INSOLE_VERSION 15, ``smoke_footwear_solid.py``) with
    NO hollow inside and NO inner insole surface: length 0.26, width ``2 * half_w`` (0.08), tessellated on a 0.01 grid.
    Default (``arch_rise=0.0``): flat underside at y = 0 over [0, 0.26] x [-half_w, half_w] (facing down), closed shaft
    over x in [0, ``shaft_to``] rising to ``shaft`` (0.20, closed on top by 10 x 8 quads = 160 up-facing cap triangles),
    closed forepart top at ``vamp_h`` (0.06) over [``shaft_to``, 0.26], outer side walls at z = +-half_w, back wall at
    x = 0, front shaft wall at ``shaft_to`` from ``vamp_h`` to ``shaft``, toe front wall at x = 0.26. ``arch_rise`` > 0
    raises the underside in a symmetric tent of half-span 0.05 centred at ``arch_center`` (a heeled / arch-gapped solid
    mesh that ``SOLID_FLAT_MAX_M`` must exclude)."""
    L = 0.26
    P, F = [], []

    def tri(a, b, c, facing):
        a, b, c = (np.asarray(v, np.float64) for v in (a, b, c))
        if np.dot(np.cross(b - a, c - a), facing) < 0:
            b, c = c, b
        base = len(P)
        P.extend([a, b, c])
        F.append((base, base + 1, base + 2))

    def quad(p00, p10, p11, p01, facing):
        tri(p00, p10, p11, facing)
        tri(p00, p11, p01, facing)

    def u(x: float) -> float:
        if arch_rise <= 0.0 or abs(x - arch_center) >= 0.05 - 1e-9:
            return 0.0
        return arch_rise * (1.0 - abs(x - arch_center) / 0.05)

    xs = [round(0.01 * i, 10) for i in range(27)]
    zs = [round(-half_w + (2.0 * half_w) * j / 8, 10) for j in range(9)]
    for x0, x1 in zip(xs[:-1], xs[1:]):
        u0, u1 = u(x0), u(x1)
        top = shaft if x1 <= shaft_to + 1e-9 else vamp_h
        for z0, z1 in zip(zs[:-1], zs[1:]):
            quad((x0, u0, z0), (x1, u1, z0), (x1, u1, z1), (x0, u0, z1), (0, -1, 0))
            quad((x0, top, z0), (x1, top, z0), (x1, top, z1), (x0, top, z1), (0, 1, 0))
        ny = max(1, int(round(top / 0.01)))
        for z, facing in ((half_w, (0, 0, 1)), (-half_w, (0, 0, -1))):
            for r in range(ny):
                f0, f1 = r / ny, (r + 1) / ny
                ya0, yb0 = u0 + f0 * (top - u0), u0 + f1 * (top - u0)
                ya1, yb1 = u1 + f0 * (top - u1), u1 + f1 * (top - u1)
                quad((x0, ya0, z), (x1, ya1, z), (x1, yb1, z), (x0, yb0, z), facing)
    for x, y_from, y_to, facing in ((0.0, u(0.0), shaft, (-1, 0, 0)),
                                    (L, u(L), vamp_h, (1, 0, 0))):
        ny = max(1, int(round((y_to - y_from) / 0.01)))
        for r in range(ny):
            ya = y_from + (y_to - y_from) * r / ny
            yb = y_from + (y_to - y_from) * (r + 1) / ny
            for z0, z1 in zip(zs[:-1], zs[1:]):
                quad((x, ya, z0), (x, ya, z1), (x, yb, z1), (x, yb, z0), facing)
    if abs(shaft - vamp_h) > 1e-9:
        ylo, yhi = min(shaft, vamp_h), max(shaft, vamp_h)
        step_facing = (1, 0, 0) if shaft > vamp_h else (-1, 0, 0)
        ny = max(1, int(round((yhi - ylo) / 0.01)))
        for r in range(ny):
            ya = ylo + (yhi - ylo) * r / ny
            yb = ylo + (yhi - ylo) * (r + 1) / ny
            for z0, z1 in zip(zs[:-1], zs[1:]):
                quad((shaft_to, ya, z0), (shaft_to, ya, z1), (shaft_to, yb, z1), (shaft_to, yb, z0), step_facing)
    return np.asarray(P, np.float64), np.asarray(F, np.int64)


# --- the synthetic feet (Task 9) ------------------------------------------------------------------------------------
#
# A skinned body GLB, Y up, facing +x (lateral z: right = forward x up = +z), joints with identity rotation:
# Hips (0, 0.90, 0) -> <Side>Leg (0, 0.45, zc) -> <Side>Foot (0, 0.08, zc) -> <Side>ToeBase (0.13, 0.01, zc),
# zc = -0.10 left, +0.10 right. Per side a foot box x in [-0.06, 0.19], y in [0, FOOT_H], z in zc +- width / 2,
# each face its own welded grid (x every 0.01, z in 4 columns, y one row) so every vertex normal is its face's:
# x <= 0.13 weighted 100 % Foot, x > 0.13 100 % ToeBase; plus a leg column x in [-0.03, 0.03], z in zc +- 0.03,
# y in [0.10, 0.45] weighted 100 % Leg. Joint names without a prefix ("LeftFoot").
#
# Two knobs make the heel-up male bodies of the boots plan (spec 2026-11-11 § 5, F1 / F2):
# ``heel_up`` raises the rear of the foot box (every face of it, so the box stays FOOT_H thick): the heel band
# x <= HEEL_UP_FLAT_X (-0.02) by the full ``heel_up``, then linearly down to 0 at x = HEEL_UP_TO (0.03); the
# forefoot x >= 0.03 stays on y = 0. The plateau under the heel band is what gives the heel contact one height
# (the rule reads the lowest down-facing vertex of the rear 0.045 and everything within 0.01 of it) and the
# ramp's 38.7 deg keeps the sole down-facing (normal up -0.78 < -0.4).
# ``shin_foot_weight`` gives the leg column's vertices that share of Foot weight (the rest Leg), as the
# auto-weighted male shins carry it: with it > FOOT_WEIGHT_MIN the shipped rule counted the shin as foot.
FOOT_H = 0.02
FOOT_ZC = {"Left": -0.10, "Right": 0.10}
FOOT_JOINTS = {"Hips": (0.0, 0.90, 0.0)}
for _side, _zc in FOOT_ZC.items():
    FOOT_JOINTS[f"{_side}Leg"] = (0.0, 0.45, _zc)
    FOOT_JOINTS[f"{_side}Foot"] = (0.0, 0.08, _zc)
    FOOT_JOINTS[f"{_side}ToeBase"] = (0.13, 0.01, _zc)
_FOOT_PARENT = {"Hips": None, "LeftLeg": "Hips", "LeftFoot": "LeftLeg", "LeftToeBase": "LeftFoot",
                "RightLeg": "Hips", "RightFoot": "RightLeg", "RightToeBase": "RightFoot"}


def _grid(P, F, J, origin, u, v, nu, nv, facing, joint_of):
    """A welded (nu+1) x (nv+1) grid origin + i u + j v, wound to face ``facing``."""
    origin, u, v = (np.asarray(t, np.float64) for t in (origin, u, v))
    base = len(P)
    for i in range(nu + 1):
        for j in range(nv + 1):
            p = origin + i * u + j * v
            P.append(p)
            J.append(joint_of(p))
    flip = np.dot(np.cross(u, v), facing) < 0
    for i in range(nu):
        for j in range(nv):
            a, b = base + i * (nv + 1) + j, base + (i + 1) * (nv + 1) + j
            c, d = b + 1, a + 1
            for t in ((a, b, c), (a, c, d)):
                F.append((t[0], t[2], t[1]) if flip else t)


HEEL_UP_FLAT_X = -0.02
HEEL_UP_TO = 0.03


def heel_raise(x: float, heel_up: float) -> float:
    """The ``heel_up`` raise of the foot box at ``x`` (block above): ``heel_up`` behind HEEL_UP_FLAT_X, a linear
    ramp to 0 at HEEL_UP_TO, 0 in front of it."""
    if heel_up <= 0.0 or x >= HEEL_UP_TO - 1e-9:
        return 0.0
    if x <= HEEL_UP_FLAT_X + 1e-9:
        return heel_up
    return heel_up * (HEEL_UP_TO - x) / (HEEL_UP_TO - HEEL_UP_FLAT_X)


def foot_body(ball_width: float = 0.085, heel_up: float = 0.0, shin_foot_weight: float = 0.0,
              leg_half_w: float = 0.03, leg_cell: float = 0.0, leg_bottom: float = 0.10, leg_lean_deg: float = 0.0):
    """``(positions, faces, joints (N, 2), weights (N, 2), joint names)`` of the synthetic feet (block above):
    every vertex has two joint slots, the second one unused (joint 0, weight 0) except on the leg column with a
    ``shin_foot_weight`` > 0 (Foot ``shin_foot_weight`` / Leg the rest) — the default body's GLB bytes are the
    round-1 fixture's. ``leg_half_w`` is the leg column's lateral half-width (z in zc +- it; boots plan Task 6: a
    wider shin for the shaft push-out); ``leg_cell`` > 0 tessellates the leg column's faces in cells of that size
    (0 = one quad per face, the round-1 column of 24 faces) — the voxel body field of the shaft push needs a
    surface the sampler closes, and the clothing transfer's 8 nearest body vertices should be the shin, not six
    corners. ``leg_bottom`` is the column's lowest y (0.10 = the round-1 gap above the foot box; boots plan Task 9:
    0.02 stands the column ON the foot box, so a boot's cut has an edge to bisect at the ankle band). ``leg_lean_deg``
    leans the shin FORWARD (+x) about the Foot joint's height: every leg-column vertex is sheared by x += (y − 0.08)
    tan(lean), so each horizontal section is the upright one moved forward and the sections' middles lie on a line
    leaning ``leg_lean_deg`` (boots plan Task 9 fix 3; ``foot_joints`` moves the Leg joint onto that line)."""
    names = list(_FOOT_PARENT)
    P, F, J = [], [], []
    for side, zc in FOOT_ZC.items():
        fi, ti, li = names.index(f"{side}Foot"), names.index(f"{side}ToeBase"), names.index(f"{side}Leg")
        n_box = len(P)

        def foot_joint(p, fi=fi, ti=ti):
            return (fi, 0, 1.0) if p[0] <= 0.13 + 1e-9 else (ti, 0, 1.0)

        x0, x1, z0, w = -0.06, 0.19, zc - ball_width / 2, ball_width
        nx = 25
        dx, dz = (x1 - x0) / nx, w / 4
        _grid(P, F, J, (x0, 0, z0), (dx, 0, 0), (0, 0, dz), nx, 4, (0, -1, 0), foot_joint)          # sole
        _grid(P, F, J, (x0, FOOT_H, z0), (dx, 0, 0), (0, 0, dz), nx, 4, (0, 1, 0), foot_joint)      # top
        _grid(P, F, J, (x0, 0, z0), (dx, 0, 0), (0, FOOT_H, 0), nx, 1, (0, 0, -1), foot_joint)     # sides
        _grid(P, F, J, (x0, 0, z0 + w), (dx, 0, 0), (0, FOOT_H, 0), nx, 1, (0, 0, 1), foot_joint)
        _grid(P, F, J, (x0, 0, z0), (0, 0, dz), (0, FOOT_H, 0), 4, 1, (-1, 0, 0), foot_joint)      # heel
        _grid(P, F, J, (x1, 0, z0), (0, 0, dz), (0, FOOT_H, 0), 4, 1, (1, 0, 0), foot_joint)       # toe
        if heel_up > 0.0:
            for p in P[n_box:]:
                p[1] += heel_raise(float(p[0]), heel_up)
        leg = (lambda p, fi=fi, li=li: (fi, li, float(shin_foot_weight))) if shin_foot_weight > 0.0 \
            else (lambda p, li=li: (li, 0, 1.0))                                                    # noqa: E731
        lo = np.array([-0.03, leg_bottom, zc - leg_half_w])
        ext = {0: 0.06, 1: 0.45 - leg_bottom, 2: 2.0 * leg_half_w}
        for axis_u, axis_v, n_axis in ((0, 2, 1), (0, 1, 2), (2, 1, 0)):
            for top in (False, True):
                u = np.zeros(3)
                u[axis_u] = ext[axis_u]
                v = np.zeros(3)
                v[axis_v] = ext[axis_v]
                o = lo.copy()
                if top:
                    o[n_axis] += ext[n_axis]
                facing = np.zeros(3)
                facing[n_axis] = 1.0 if top else -1.0
                nu = max(1, int(round(ext[axis_u] / leg_cell))) if leg_cell > 0 else 1
                nv = max(1, int(round(ext[axis_v] / leg_cell))) if leg_cell > 0 else 1
                n_leg = len(P)
                _grid(P, F, J, o, u / nu, v / nv, nu, nv, facing, leg)
                if leg_lean_deg:
                    for p in P[n_leg:]:
                        p[0] += (p[1] - FOOT_JOINTS[f"{side}Foot"][1]) * math.tan(math.radians(leg_lean_deg))
    ja = np.asarray([(a, b) for a, b, _ in J], np.int64)
    wa = np.asarray([(w, 1.0 - w) for _, _, w in J], np.float64)
    return np.asarray(P), np.asarray(F, np.int64), ja, wa, names


def foot_joints(leg_lean_deg: float = 0.0):
    """``FOOT_JOINTS`` with each Leg joint moved forward onto a shin leaning ``leg_lean_deg`` about the Foot joint:
    x = (0.45 − 0.08) tan(lean) (``foot_body``'s shear at the knee's height); 0 = ``FOOT_JOINTS`` itself."""
    if not leg_lean_deg:
        return FOOT_JOINTS
    out = dict(FOOT_JOINTS)
    for side in FOOT_ZC:
        x, y, z = FOOT_JOINTS[f"{side}Leg"]
        out[f"{side}Leg"] = (x + (y - FOOT_JOINTS[f"{side}Foot"][1]) * math.tan(math.radians(leg_lean_deg)), y, z)
    return out


def foot_body_glb(ball_width: float = 0.085, heel_up: float = 0.0, shin_foot_weight: float = 0.0,
                  leg_half_w: float = 0.03, leg_cell: float = 0.0, leg_bottom: float = 0.10,
                  leg_lean_deg: float = 0.0) -> bytes:
    """The synthetic feet as a skinned GLB (skin 0 = the joints above, inverse bind matrices = -translation)."""
    from app.core.glb_mesh import pack_glb
    pos, faces, jidx, wgts, names = foot_body(ball_width, heel_up, shin_foot_weight, leg_half_w, leg_cell, leg_bottom,
                                              leg_lean_deg)
    joints = foot_joints(leg_lean_deg)
    blob = bytearray()
    accessors, views = [], []

    def add(array, comp, typ, target=None):
        data = np.ascontiguousarray(array).tobytes()
        while len(blob) % 4:
            blob.append(0)
        view = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)}
        if target:
            view["target"] = target
        views.append(view)
        blob.extend(data)
        acc = {"bufferView": len(views) - 1, "componentType": comp, "count": len(array), "type": typ}
        if typ == "VEC3" and comp == 5126:
            acc["min"] = np.asarray(array).min(0).tolist()
            acc["max"] = np.asarray(array).max(0).tolist()
        accessors.append(acc)
        return len(accessors) - 1

    jnt = np.zeros((len(pos), 4), "<u2")
    jnt[:, :2] = jidx
    wgt = np.zeros((len(pos), 4), "<f4")
    wgt[:, :2] = wgts
    prim = {"attributes": {"POSITION": add(pos.astype("<f4"), 5126, "VEC3", 34962),
                           "JOINTS_0": add(jnt, 5123, "VEC4", 34962),
                           "WEIGHTS_0": add(wgt, 5126, "VEC4", 34962)},
            "indices": add(faces.reshape(-1).astype("<u4"), 5125, "SCALAR", 34963)}
    nodes = []
    for n in names:
        parent = _FOOT_PARENT[n]
        local = np.subtract(joints[n], joints[parent] if parent else (0, 0, 0))
        nodes.append({"name": n, "translation": [float(c) for c in local]})
    for i, n in enumerate(names):
        kids = [j for j, m in enumerate(names) if _FOOT_PARENT[m] == n]
        if kids:
            nodes[i]["children"] = kids
    ibm = np.stack([np.array([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [-x, -y, -z, 1]], "<f4")
                    for x, y, z in (joints[n] for n in names)]).reshape(-1, 16)
    skin = {"joints": list(range(len(names))), "inverseBindMatrices": add(ibm, 5126, "MAT4")}
    nodes.append({"name": "Body", "mesh": 0, "skin": 0})
    gltf = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, len(nodes) - 1]}],
            "nodes": nodes, "meshes": [{"name": "Body", "primitives": [prim]}], "skins": [skin],
            "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(blob) + (-len(blob) % 4)}]}
    return pack_glb(gltf, bytes(blob))
