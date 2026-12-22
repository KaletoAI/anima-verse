#!/usr/bin/env python3
"""Smoke run for player enclosure checking and GET /world/enclosure (Harte Grenzen, B4).

Usage:
    ./.venv/bin/python -m scripts.smoke_enclosure

Runs predominantly against hand-built ``EnclosureWorld`` fixtures (no DB), plus
sections [11] and [12] against a throwaway storage directory (``paths.init``
before any world-DB import) and an empty ``ANIMATION_CLIPS_DIR``; no server, no
LLM. Every expected number below is derived BY HAND from the specification —
never recorded from an implementation run.

HAND-DERIVED EXPECTATIONS
-------------------------

Constants:
  ``CELL_M = 0.25`` (cell area ``c^2 = 0.0625`` m^2),
  ``FIGURE_RADIUS_M = 0.3`` (diameter ``0.6`` m).

Base fixture "Hof" (courtyard):
  Empty ``areas = []``, catalog ``{"grass": passable True}``, ``default_kind = "grass"``.
  Four 1 m thick prop boxes (``yaw_deg = 0``) enclosing ``[0, 30] x [0, 30]``:
    South: centre ``(15, -0.5)``, ``half_w = 16``, ``half_d = 0.5`` -> ``[-1, 31] x [-1, 0]``
    North: centre ``(15, 30.5)``, ``half_w = 16``, ``half_d = 0.5`` -> ``[-1, 31] x [30, 31]``
    West:  centre ``(-0.5, 15)``, ``half_w = 0.5``, ``half_d = 16`` -> ``[-1, 0] x [-1, 31]``
    East:  centre ``(30.5, 15)``, ``half_w = 0.5``, ``half_d = 16`` -> ``[30, 31] x [-1, 31]``
  Start ``(15, 15)``, search ``bounds = (-10, -10)-(40, 40)``:
    ``50 / 0.25 = 200`` cells per axis -> ``200 x 200 = 40_000`` cells,
    grid aligned to 0 with centres ``-10 + 0.125 + 0.25*k`` (``..., -0.125, 0.125, 0.375, ...``).

[1] Closed courtyard (+ 120 x 120 m default-reach courtyard):
    Inflated by ``0.3`` m, the inner wall faces move from ``0`` and ``30`` to
    ``0.3`` and ``29.7``. Free interior centres along each axis satisfy
    ``0.3 < centre < 29.7``, i.e. ``0.375, 0.625, ..., 29.625``:
      ``(29.625 - 0.375) / 0.25 + 1 = 117 + 1 = 118`` centres per axis.
    Flooded cells: ``118^2 = 13_924`` -> ``area_m2 = 13_924 * 0.0625 = 870.25``,
    ``cells == 13_924`` (reached free cells), ``box_cells == 40_000``.
    ``sealed == True``, ``leaks == []``, ``more_leaks == False``, ``truncated == False``.
    4-adjacent wall cells: ``4 * 118 = 472`` ``"prop"`` cells (``> 0``), all other kinds ``0``.
    Same derivation on a ``[0, 100]^2`` courtyard with ``bounds = None`` around
    ``start = (50, 50)`` (``DEFAULT_REACH_M = 60`` -> ``(-10, -10)-(110, 110)`` =
    ``120 x 120`` m = ``480 x 480 = 230_400`` cells):
      free centres ``0.375 .. 99.625`` -> ``398`` per axis -> ``398^2 * 0.0625 = 9900.25``,
      ``cells == 398^2 = 158_404``, ``box_cells == 230_400``.

[2] 1 m hole in South wall at ``x = 14.5 .. 15.5``:
    South wall split into ``[-1, 14.5]`` (centre ``6.75``, ``half_w = 7.75``) and
    ``[15.5, 31]`` (centre ``23.25``, ``half_w = 7.75``).
    Inflated free band: ``1.0 - 0.6 = 0.4`` m (``x in (14.8, 15.2)``), holding 2 cell
    columns (``14.875, 15.125`` -> ``0.50 + 0.60 = 1.10`` m; 1 or 2 columns in general
    give ``0.85`` or ``1.10`` m, within ``1.0 +/- 0.25``).
    ``sealed == False``, 1 leak, ``x in 15 +/- 0.25``, ``z in -0.5 +/- 0.75``,
    ``width_m in 1.0 +/- 0.25``, ``more_leaks == False``.

[3] 0.5 m hole in South wall at ``x = 14.75 .. 15.25``:
    South boxes ``[-1, 14.75]`` and ``[15.25, 31]`` inflate to ``x <= 15.05`` and
    ``x >= 14.95``, overlapping across ``[14.95, 15.05]`` (gap ``0.5 < 0.6`` m).
    ``sealed == True``, ``leaks == []``, ``area_m2 == 870.25``.

[4] Two holes — South 1 m as in [2] and East 2 m at ``z = 14 .. 16``:
    East boxes ``[-1, 14]`` (``z = 6.5, half_d = 7.5``) and ``[16, 31]``
    (``z = 23.5, half_d = 7.5``) leave inflated band ``z in (14.3, 15.7)``
    (6 rows ``14.375 .. 15.625`` -> ``1.50 + 0.60 = 2.10`` m).
    ``sealed == False``, 2 leaks sorted descending by ``width_m``:
      leaks[0]: ``width_m in 2.0 +/- 0.25``, ``x in 30.5 +/- 0.75``, ``z in 15 +/- 0.5``;
      leaks[1]: ``width_m in 1.0 +/- 0.25``, ``x in 15 +/- 0.25``, ``z in -0.5 +/- 0.75``.
    The leak list does not depend on where in the courtyard the start lies
    (the climb leaves the start niche, the constriction is searched only past
    the peak): starts ``(15, 15)``, ``(4.31, 0.72)`` (0.72 m in front of the
    South wall, near the closed corner), ``(0.5, 15)`` (0.5 m in front of the
    West wall) and ``(29.4, 29.4)`` (closed North-East corner) each give the
    same two leaks (widths ``2.1`` and ``1.1`` per the column/row counts above).
    Start right in front of the 1 m hole ``(14.9, 0.4)``: the same two leaks.
    Starts on the edge cells of the East gate ``(30.375, 14.375)`` and
    ``(30.375, 15.625)`` (first/last of the 6 free rows ``14.375 .. 15.625``,
    inside the wall slab ``x in [30, 31]`` but on the courtyard side): the
    gate's cross run contains the start, so the seal moves along the passage
    to the next candidate — the same two leaks, never a run across the yard.
    Start INSIDE the 1 m opening (wall slab ``z in [-1, 0]``): the start
    belongs to the side whose open ground the climb reaches first.
      - ``(15.1, -0.4)``: the inner face ``z = 0`` is 0.4 m away, the outer face
        ``z = -1`` 0.6 m -> courtyard side: the same two leaks, the South seal
        shifted along the passage clear of the start's 3 x 3 neighbourhood
        (``x in 15 +/- 0.25``, ``z in -0.5 +/- 0.75``, width ``1.0 +/- 0.25``).
      - ``(15.0, -0.9)``: the outer face is 0.1 m away -> the open outside:
        ``sealed == False``, ``leaks == []``, ``more_leaks == True`` (an open
        area has no constriction narrower than itself).
    Empty world (no walls), start ``(15, 15)``, 50 x 50 m box: every clearance
    equals the cap, every cross run ends at the box edge (open) ->
    ``sealed == False``, ``leaks == []``, ``more_leaks == True``,
    ``cells == box_cells == 40_000``.

[4b] Wide South openings (West, North, East walls closed; South wall split
    around an opening of width ``o`` centred at ``x = 15``):
    the inflated band ``(15 - o/2 + 0.3, 15 + o/2 - 0.3)`` holds
    these cell-centre columns:
      - ``o = 4``:  band ``(13.3, 16.7)``, centres ``13.375 .. 16.625`` = 14 ->
        ``14 * 0.25 + 0.6 = 4.1``;
      - ``o = 8``:  band ``(11.3, 18.7)``, centres ``11.375 .. 18.625`` = 30 ->
        ``7.5 + 0.6 = 8.1``;
      - ``o = 12``: band ``(9.3, 20.7)``, centres ``9.375 .. 20.625`` = 46 ->
        ``11.5 + 0.6 = 12.1`` (wider than ``2 * (CLEARANCE_CAP_M + 0.3) =
        10.6``, so the constriction is the path cell with the shortest CLOSED
        cross run, the opening itself — not a 29.5 m run across the yard).
    Each: 1 leak, ``width_m in o +/- 0.25``, ``x in 15 +/- 0.5``.

[5] Bollards in a 3.3 m South opening ``x = 13.35 .. 16.65``:
    South boxes ``[-1, 13.35]`` (``x = 6.175, half_w = 7.175``) and ``[16.65, 31]``
    (``x = 23.825, half_w = 7.175``).
    - Two ``0.3 x 0.3`` bollards (``half = 0.15``) at ``x = 14.4, 15.6`` (``z = -0.5``):
      three gaps of ``0.9`` m each (``13.35..14.25``, ``14.55..15.45``, ``15.75..16.65``) ->
      inflated bands ``(13.65, 13.95)`` [1 col], ``(14.85, 15.15)`` [2 cols],
      ``(16.05, 16.35)`` [1 col] -> ``sealed == False``, 3 leaks, each
      ``width_m in 0.9 +/- 0.25`` (and with ``max_leaks = 2``, 2 leaks with
      ``more_leaks == True``).
    - Four ``0.3 x 0.3`` bollards at ``x = 13.9, 14.6, 15.4, 16.1``:
      five gaps ``0.4, 0.4, 0.5, 0.4, 0.4`` m (all ``< 0.6`` m) -> ``sealed == True``.

[6] Barrier closes the 1 m hole from [2]:
    Add barrier polygon ``[14, 16] x [-0.65, -0.35]`` (inflates to
    ``[13.7, 16.3] x [-0.95, -0.05]``, covering ``x in (14.8, 15.2)`` at
    ``z = -0.875 .. -0.125``):
    ``sealed == True``, ``closed_by["barrier"] > 0``.

[7] Outer world ring (``walk_bounds``):
    ``boxes = []``, ``walk_bounds = [[0,0],[30,0],[30,30],[0,30]]``, ``bounds = None``:
    derived box ``(-1, -1)-(31, 31)`` (0.25-grid-aligned, ``128 x 128 = 16_384`` cells),
    same 118 free centres ``0.375 .. 29.625`` per axis -> ``sealed == True``,
    ``area_m2 == 870.25``, ``closed_by["bounds"] > 0`` (all other kinds ``0``).
    With ``use_walk_bounds = False`` and ``bounds = (-10, -10)-(40, 40)``:
    ``sealed == False``.

[8] Place hull (``places``):
    Ring ``(10, 10)-(20, 20)``, start ``(15, 15)``, ``bounds = (-10, -10)-(40, 40)``:
    - ``wall = True``, no openings: free centres ``10.375 .. 19.625`` ->
      ``(19.625 - 10.375) / 0.25 + 1 = 38`` per axis -> ``38^2 * 0.0625 = 90.25``,
      ``sealed == True``, ``closed_by["place"] > 0``.
    - ``wall = True``, 2 m opening on edge 0 ``(10,10)->(20,10)`` at ``(15, 10)``:
      ``sealed == False``, 1 leak, ``width_m in 2.0 +/- 0.25``, ``x in 15 +/- 0.5``,
      ``z in 10 +/- 0.5``.
    - ``wall = False`` (unfenced open area location): ``sealed == False``.
    - Barrier strip ``[8, 22] x [14.5, 14.8]`` across the closed ``(10,10)-(20,20)`` place:
      * ``inside_places = False``: ignored inside the place -> ``sealed == True``,
        ``area_m2 == 90.25``, ``closed_by["barrier"] == 0``.
      * ``inside_places = True``: inflated ``z`` interval is ``[14.2, 15.1]``, which
        blocks ``z <= 14.875`` while leaving ``start = (15, 15)`` (cell centre
        ``(15.125, 15.125)``, distance ``15.125 - 14.8 = 0.325 > 0.3``) and all
        19 rows ``z = 15.125 .. 19.625`` free -> ``19 * 38 = 722`` cells ->
        ``area_m2 = 722 * 0.0625 = 45.125`` (exact half of ``90.25``),
        ``closed_by["barrier"] == 38 > 0``.

[9] Terrain (uninflated):
    ``default_kind = "grass"`` (passable), surrounded by four 5 m wide ``"rock"``
    rectangles (``passable = False``) around ``[0, 30]^2``:
      ``[-5, 35] x [-5, 0]``, ``[-5, 35] x [30, 35]``,
      ``[-5, 0] x [-5, 35]``, ``[30, 35] x [-5, 35]``.
    Because impassable terrain is NOT inflated, every centre in ``(0, 30)^2`` is free:
    ``0.125, 0.375, ..., 29.875`` -> ``120`` per axis -> ``120^2 * 0.0625 = 900.0``.
    ``sealed == True``, ``area_m2 == 900.0``, ``closed_by["terrain"] > 0`` (others ``0``).

[10] Validation & limits:
    - ``bounds`` ``2000 x 2000`` m (``64_000_000 > 1_000_000`` cells) -> ``ValueError``
      mentioning ``"bounds"``.
    - Start ``(15, -0.5)`` inside South prop box -> ``ValueError`` mentioning ``"prop"``.
    - ``cell_m = 1.0`` (``> 0.5``) -> ``ValueError``; ``cell_m = 0.0`` and ``0.04``
      (``< MIN_CELL_M = 0.05``) -> ``ValueError``.

[11] Temp-DB (``load_world`` & ``check_enclosure``):
    1 blocking world prop at ``(5, 5)`` + ``set_walk_bounds([[0,0],[30,0],[30,30],[0,30]])``
    -> ``load_world()`` carries 1 box and the 4-point ``walk_bounds``;
    ``check_enclosure(15, 15)`` runs end-to-end (``sealed == True``).
    Adding a fenced placed location ``(10,10)-(20,20)`` with a 2 m ``boundary_openings``
    gate at ``edge = 0, at = 0.5`` populates ``places[0]["openings"]`` via
    ``opening_world_frames`` + ``map3d.boundary_openings["width_m"]``; an unfenced
    building (``area_model`` unset, no ``boundary_openings``) still carries
    ``wall == True`` and ``openings == []``.
    An INVALID gate entry before the valid one (``edge = 9`` on a 4-edge ring,
    ``width_m = 5``: no edge frame, so it is dropped) must not shift the
    pairing: ``openings == [{x 15, z 10, width_m 2.0, edge 0}]``.

[12] Admin route ``GET /world/enclosure``:
    - Direct call to ``_get_enclosure_route_sync(15.0, 15.0)`` returns the full key set.
    - Passing only 3 of the 4 box parameters raises ``HTTPException(400)``.
    - Route on ``world.router`` is ``GET`` and declares ``Depends(require_admin)``.

[13] Wall raster cross-check against the point references:
    A world with a rotated prop box (``yaw_deg = 30``), a barrier polygon, a
    painted impassable ground area (``rock``), a passable overlay over part of
    it (``path_ok``, overlay wins: passable) and an impassable overlay
    (``fence_ov``) over grass. Every 0.25 m cell centre of
    ``[0, 20]^2`` is classified by hand from the specification with the plain
    point functions, in rule priority order:
    ``walk_blockers.point_in_box(inflate=0.3)`` -> prop,
    ``polygon_distance <= 0.3`` -> barrier,
    ``not terrain_query.passability_at(...)[0]`` -> terrain, else free.
    The raster of ``_build_wall_grid`` must agree on every cell (0 differences).
"""

import atexit
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_enclosure_"))
CLIPS = Path(tempfile.mkdtemp(prefix="smoke_enclosure_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)

from app.core import paths  # noqa: E402

paths.init(STORAGE)

from fastapi import HTTPException  # noqa: E402
from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import enclosure  # noqa: E402
from app.core import props as prop_store  # noqa: E402
from app.core import walk_blockers as wb  # noqa: E402
from app.core.auth_dependency import require_admin  # noqa: E402
from app.core.enclosure import EnclosureWorld, check, check_enclosure, load_world  # noqa: E402
from app.models import world_props as wp  # noqa: E402
from app.models.world import delete_location, upsert_location  # noqa: E402
from app.routes import world as world_routes  # noqa: E402
from app.routes.world import _get_enclosure_route_sync  # noqa: E402

CHECKED = 0
FAILURES: List[str] = []

GRASS_CATALOG: Dict[str, Dict[str, Any]] = {
    "grass": {
        "kind": "grass",
        "name": "Grass",
        "color": "#55aa55",
        "passable": True,
        "speed_factor": 1.0,
        "meta": {},
    },
}

BOUNDS_50 = {"min_x": -10.0, "min_z": -10.0, "max_x": 40.0, "max_z": 40.0}

EXPECTED_KEYS = {
    "start",
    "box",
    "cell_m",
    "sealed",
    "area_m2",
    "cells",
    "leaks",
    "more_leaks",
    "truncated",
    "use_walk_bounds",
    "closed_by",
    "closed_by_places",
    "box_cells",
}


def expect(label: str, actual: Any, expected: Any) -> None:
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"  (got {actual!r}, expected {expected!r})")
    )
    if not ok:
        FAILURES.append(label)


def expect_in_range(label: str, actual: float, centre: float, tol: float) -> None:
    global CHECKED
    CHECKED += 1
    ok = isinstance(actual, (int, float)) and abs(float(actual) - centre) <= tol + 1e-9
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}: {actual!r} in {centre} +/- {tol}"
    )
    if not ok:
        FAILURES.append(label)


def expect_raises_value_error(label: str, needle: str, fn) -> None:
    global CHECKED
    CHECKED += 1
    try:
        res = fn()
    except ValueError as exc:
        msg = str(exc)
        ok = needle in msg.lower()
        print(
            f"  {'ok  ' if ok else 'FAIL'} {label}: ValueError({msg!r})"
            + ("" if ok else f" (missing {needle!r})")
        )
        if not ok:
            FAILURES.append(label)
        return
    print(f"  FAIL {label}: did not raise ValueError (returned {res!r})")
    FAILURES.append(label)


def make_box(
    bid: str, x: float, z: float, half_w: float, half_d: float, yaw_deg: float = 0.0
) -> Dict[str, Any]:
    return {
        "id": bid,
        "src": "prop",
        "x": x,
        "z": z,
        "yaw_deg": yaw_deg,
        "half_w": half_w,
        "half_d": half_d,
    }


WALL_SOUTH = make_box("s", 15.0, -0.5, 16.0, 0.5)
WALL_NORTH = make_box("n", 15.0, 30.5, 16.0, 0.5)
WALL_WEST = make_box("w", -0.5, 15.0, 0.5, 16.0)
WALL_EAST = make_box("e", 30.5, 15.0, 0.5, 16.0)


def yard_world(boxes: List[Dict[str, Any]], **overrides: Any) -> EnclosureWorld:
    kwargs: Dict[str, Any] = {
        "boxes": boxes,
        "barriers": [],
        "walk_bounds": None,
        "areas": [],
        "catalog": dict(GRASS_CATALOG),
        "default_kind": "grass",
        "places": [],
    }
    kwargs.update(overrides)
    return EnclosureWorld(**kwargs)


# ---------------------------------------------------------------------------
# [1] Closed courtyard (+ 120 x 120 m timing run)
# ---------------------------------------------------------------------------
print("[1] closed courtyard")
w1 = yard_world([WALL_SOUTH, WALL_NORTH, WALL_WEST, WALL_EAST])
t_case1 = time.monotonic()
r1 = check(w1, 15.0, 15.0, bounds=BOUNDS_50)
dt_case1_ms = (time.monotonic() - t_case1) * 1000.0
print(f"  info [1] runtime (50x50 m, 40k cells): {dt_case1_ms:.2f} ms")

expect("[1] return keys", set(r1.keys()), EXPECTED_KEYS)
expect("[1] sealed True", r1["sealed"], True)
expect("[1] leaks []", r1["leaks"], [])
expect("[1] area_m2 == 870.25", r1["area_m2"], 870.25)
expect("[1] cells == 13924 (reached)", r1["cells"], 13_924)
expect("[1] box_cells == 40000", r1["box_cells"], 40_000)
expect("[1] more_leaks False", r1["more_leaks"], False)
expect("[1] truncated False", r1["truncated"], False)
expect("[1] closed_by prop > 0", r1["closed_by"]["prop"] > 0, True)
expect(
    "[1] closed_by all other kinds 0",
    {k: v for k, v in r1["closed_by"].items() if k != "prop"},
    {"bounds": 0, "barrier": 0, "terrain": 0, "place": 0},
)

w120 = yard_world([
    make_box("s100", 50.0, -0.5, 51.0, 0.5),
    make_box("n100", 50.0, 100.5, 51.0, 0.5),
    make_box("w100", -0.5, 50.0, 0.5, 51.0),
    make_box("e100", 100.5, 50.0, 0.5, 51.0),
])
t_120 = time.monotonic()
r120 = check(w120, 50.0, 50.0)
dt_120_ms = (time.monotonic() - t_120) * 1000.0
print(f"  info [1] runtime (120x120 m, 230.4k cells): {dt_120_ms:.2f} ms")
expect("[1] 120x120 sealed True", r120["sealed"], True)
expect("[1] 120x120 cells == 158404 (reached)", r120["cells"], 158_404)
expect("[1] 120x120 box_cells == 230400", r120["box_cells"], 230_400)
expect("[1] 120x120 area_m2 == 9900.25", r120["area_m2"], 9900.25)


# ---------------------------------------------------------------------------
# [2] 1 m hole in South wall at x = 14.5 .. 15.5
# ---------------------------------------------------------------------------
print("\n[2] 1 m South hole")
SOUTH_1M_L = make_box("sl", 6.75, -0.5, 7.75, 0.5)
SOUTH_1M_R = make_box("sr", 23.25, -0.5, 7.75, 0.5)
w2 = yard_world([SOUTH_1M_L, SOUTH_1M_R, WALL_NORTH, WALL_WEST, WALL_EAST])
r2 = check(w2, 15.0, 15.0, bounds=BOUNDS_50)
expect("[2] sealed False", r2["sealed"], False)
expect("[2] 1 leak", len(r2["leaks"]), 1)
expect("[2] more_leaks False", r2["more_leaks"], False)
if len(r2["leaks"]) == 1:
    expect_in_range("[2] leak x", r2["leaks"][0]["x"], 15.0, 0.25)
    expect_in_range("[2] leak z", r2["leaks"][0]["z"], -0.5, 0.75)
    expect_in_range("[2] leak width_m", r2["leaks"][0]["width_m"], 1.0, 0.25)


# ---------------------------------------------------------------------------
# [3] 0.5 m hole in South wall at x = 14.75 .. 15.25
# ---------------------------------------------------------------------------
print("\n[3] 0.5 m South hole (sealed by figure radius)")
w3 = yard_world([
    make_box("sl05", 6.875, -0.5, 7.875, 0.5),
    make_box("sr05", 23.125, -0.5, 7.875, 0.5),
    WALL_NORTH,
    WALL_WEST,
    WALL_EAST,
])
r3 = check(w3, 15.0, 15.0, bounds=BOUNDS_50)
expect("[3] sealed True", r3["sealed"], True)
expect("[3] leaks []", r3["leaks"], [])
expect("[3] area_m2 == 870.25", r3["area_m2"], 870.25)


# ---------------------------------------------------------------------------
# [4] Two holes: South 1 m + East 2 m at z = 14 .. 16
# ---------------------------------------------------------------------------
print("\n[4] two holes (East 2 m, South 1 m)")
EAST_2M_LO = make_box("elo", 30.5, 6.5, 0.5, 7.5)
EAST_2M_HI = make_box("ehi", 30.5, 23.5, 0.5, 7.5)
w4 = yard_world([SOUTH_1M_L, SOUTH_1M_R, WALL_NORTH, WALL_WEST, EAST_2M_LO, EAST_2M_HI])
r4 = check(w4, 15.0, 15.0, bounds=BOUNDS_50)
expect("[4] sealed False", r4["sealed"], False)
expect("[4] 2 leaks", len(r4["leaks"]), 2)
expect("[4] more_leaks False", r4["more_leaks"], False)
if len(r4["leaks"]) == 2:
    expect(
        "[4] sorted descending by width_m",
        r4["leaks"][0]["width_m"] >= r4["leaks"][1]["width_m"],
        True,
    )
    expect_in_range("[4] leak 0 width_m", r4["leaks"][0]["width_m"], 2.0, 0.25)
    expect_in_range("[4] leak 0 x", r4["leaks"][0]["x"], 30.5, 0.75)
    expect_in_range("[4] leak 0 z", r4["leaks"][0]["z"], 15.0, 0.5)
    expect_in_range("[4] leak 1 width_m", r4["leaks"][1]["width_m"], 1.0, 0.25)
    expect_in_range("[4] leak 1 x", r4["leaks"][1]["x"], 15.0, 0.25)
    expect_in_range("[4] leak 1 z", r4["leaks"][1]["z"], -0.5, 0.75)


def leak_shape(res: Dict[str, Any]) -> List[Any]:
    return [(round(lk["width_m"], 2)) for lk in res["leaks"]]


for start in ((15.0, 15.0), (4.31, 0.72), (0.5, 15.0), (29.4, 29.4), (14.9, 0.4)):
    rs = check(w4, start[0], start[1], bounds=BOUNDS_50)
    expect(
        f"[4] start {start}: sealed False, widths [2.1, 1.1], more_leaks False",
        (rs["sealed"], leak_shape(rs), rs["more_leaks"]),
        (False, [2.1, 1.1], False),
    )
    if len(rs["leaks"]) == 2:
        expect_in_range(f"[4] start {start}: East leak z", rs["leaks"][0]["z"], 15.0, 0.5)
        expect_in_range(f"[4] start {start}: South leak x", rs["leaks"][1]["x"], 15.0, 0.25)

# A start on the cell at the edge of the East gate: the gate's cross run
# touches the start's 3 x 3, so the seal moves on along the passage (never to
# another axis of the same cell, which would be a run across the yard).
for start in ((30.375, 14.375), (30.375, 15.625)):
    rs = check(w4, start[0], start[1], bounds=BOUNDS_50)
    expect(
        f"[4] start on the East gate edge {start}: widths [2.1, 1.1]",
        (rs["sealed"], leak_shape(rs), rs["more_leaks"]),
        (False, [2.1, 1.1], False),
    )

r4_in_n = check(w4, 15.1, -0.4, bounds=BOUNDS_50)
expect(
    "[4] start in opening, courtyard side (15.1, -0.4): widths [2.1, 1.1]",
    (r4_in_n["sealed"], leak_shape(r4_in_n), r4_in_n["more_leaks"]),
    (False, [2.1, 1.1], False),
)
if len(r4_in_n["leaks"]) == 2:
    expect_in_range("[4] start in opening: South leak x", r4_in_n["leaks"][1]["x"], 15.0, 0.25)
    expect_in_range("[4] start in opening: South leak z", r4_in_n["leaks"][1]["z"], -0.5, 0.75)
r4_in_s = check(w4, 15.0, -0.9, bounds=BOUNDS_50)
expect(
    "[4] start in opening, outer side (15.0, -0.9): open area",
    (r4_in_s["sealed"], r4_in_s["leaks"], r4_in_s["more_leaks"]),
    (False, [], True),
)
r_empty = check(yard_world([]), 15.0, 15.0, bounds=BOUNDS_50)
expect(
    "[4] empty world: open area, cells == box_cells == 40000",
    (r_empty["sealed"], r_empty["leaks"], r_empty["more_leaks"],
     r_empty["cells"], r_empty["box_cells"]),
    (False, [], True, 40_000, 40_000),
)

print("\n[4b] wide South openings")
for opening in (4.0, 8.0, 12.0):
    left = 15.0 - opening / 2.0
    right = 15.0 + opening / 2.0
    w_open = yard_world([
        make_box("wl", (left - 1.0) / 2.0, -0.5, (left + 1.0) / 2.0, 0.5),
        make_box("wr", (right + 31.0) / 2.0, -0.5, (31.0 - right) / 2.0, 0.5),
        WALL_NORTH,
        WALL_WEST,
        WALL_EAST,
    ])
    r_open = check(w_open, 15.0, 15.0, bounds=BOUNDS_50)
    expect(f"[4b] {opening} m opening -> 1 leak", len(r_open["leaks"]), 1)
    if r_open["leaks"]:
        expect_in_range(f"[4b] {opening} m width_m", r_open["leaks"][0]["width_m"], opening, 0.25)
        expect_in_range(f"[4b] {opening} m x", r_open["leaks"][0]["x"], 15.0, 0.5)


# ---------------------------------------------------------------------------
# [5] Bollards in 3.3 m South opening (x = 13.35 .. 16.65)
# ---------------------------------------------------------------------------
print("\n[5] bollards")
SOUTH_33_L = make_box("s33l", 6.175, -0.5, 7.175, 0.5)
SOUTH_33_R = make_box("s33r", 23.825, -0.5, 7.175, 0.5)
w5_two = yard_world([
    SOUTH_33_L,
    SOUTH_33_R,
    WALL_NORTH,
    WALL_WEST,
    WALL_EAST,
    make_box("p1", 14.4, -0.5, 0.15, 0.15),
    make_box("p2", 15.6, -0.5, 0.15, 0.15),
])
r5_two = check(w5_two, 15.0, 15.0, bounds=BOUNDS_50)
expect("[5] 2 bollards -> sealed False", r5_two["sealed"], False)
expect("[5] 2 bollards -> 3 leaks", len(r5_two["leaks"]), 3)
expect("[5] 2 bollards -> more_leaks False", r5_two["more_leaks"], False)
for idx, lk in enumerate(r5_two["leaks"]):
    expect_in_range(f"[5] 2 bollards leak {idx} width_m", lk["width_m"], 0.9, 0.25)
r5_cap = check(w5_two, 15.0, 15.0, bounds=BOUNDS_50, max_leaks=2)
expect("[5] max_leaks=2 -> 2 leaks", len(r5_cap["leaks"]), 2)
expect("[5] max_leaks=2 -> more_leaks True", r5_cap["more_leaks"], True)

w5_four = yard_world([
    SOUTH_33_L,
    SOUTH_33_R,
    WALL_NORTH,
    WALL_WEST,
    WALL_EAST,
    make_box("q1", 13.9, -0.5, 0.15, 0.15),
    make_box("q2", 14.6, -0.5, 0.15, 0.15),
    make_box("q3", 15.4, -0.5, 0.15, 0.15),
    make_box("q4", 16.1, -0.5, 0.15, 0.15),
])
r5_four = check(w5_four, 15.0, 15.0, bounds=BOUNDS_50)
expect("[5] 4 bollards -> sealed True", r5_four["sealed"], True)
expect("[5] 4 bollards -> leaks []", r5_four["leaks"], [])


# ---------------------------------------------------------------------------
# [6] Barrier closes the 1 m South hole from [2]
# ---------------------------------------------------------------------------
print("\n[6] barrier closes hole from [2]")
w6 = yard_world(
    [SOUTH_1M_L, SOUTH_1M_R, WALL_NORTH, WALL_WEST, WALL_EAST],
    barriers=[{
        "id": "bar_patch",
        "kind": "barrier",
        "inside_places": False,
        "polygon": [
            [14.0, -0.65],
            [16.0, -0.65],
            [16.0, -0.35],
            [14.0, -0.35],
        ],
    }],
)
r6 = check(w6, 15.0, 15.0, bounds=BOUNDS_50)
expect("[6] sealed True", r6["sealed"], True)
expect("[6] leaks []", r6["leaks"], [])
expect("[6] closed_by barrier > 0", r6["closed_by"]["barrier"] > 0, True)


# ---------------------------------------------------------------------------
# [7] Outer world ring (walk_bounds)
# ---------------------------------------------------------------------------
print("\n[7] walk_bounds")
WB_SQUARE = [[0.0, 0.0], [30.0, 0.0], [30.0, 30.0], [0.0, 30.0]]
w7 = yard_world([], walk_bounds=WB_SQUARE)
r7 = check(w7, 15.0, 15.0)
expect(
    "[7] derived box == (-1,-1)-(31,31)",
    r7["box"],
    {"min_x": -1.0, "min_z": -1.0, "max_x": 31.0, "max_z": 31.0},
)
expect("[7] sealed True", r7["sealed"], True)
expect("[7] area_m2 == 870.25", r7["area_m2"], 870.25)
expect("[7] closed_by bounds > 0", r7["closed_by"]["bounds"] > 0, True)
expect(
    "[7] closed_by all other kinds 0",
    {k: v for k, v in r7["closed_by"].items() if k != "bounds"},
    {"prop": 0, "barrier": 0, "terrain": 0, "place": 0},
)

r7_off = check(w7, 15.0, 15.0, bounds=BOUNDS_50, use_walk_bounds=False)
expect("[7] use_walk_bounds=False -> sealed False", r7_off["sealed"], False)
expect("[7] use_walk_bounds echoed False", r7_off["use_walk_bounds"], False)


# ---------------------------------------------------------------------------
# [8] Location hull (places) + openings + inside_places barrier interaction
# ---------------------------------------------------------------------------
print("\n[8] place hulls & inside_places barriers")
PLACE_RING = [(10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0)]

w8_closed = yard_world(
    [],
    places=[{"id": "loc_fenced", "ring": PLACE_RING, "wall": True, "openings": []}],
)
r8_closed = check(w8_closed, 15.0, 15.0, bounds=BOUNDS_50)
expect("[8] closed place -> sealed True", r8_closed["sealed"], True)
expect("[8] closed place -> area_m2 == 90.25", r8_closed["area_m2"], 90.25)
expect("[8] closed place -> closed_by place > 0", r8_closed["closed_by"]["place"] > 0, True)
expect("[8] closed place -> named", r8_closed["closed_by_places"], ["loc_fenced"])

w8_open_gate = yard_world(
    [],
    places=[{
        "id": "loc_gated",
        "ring": PLACE_RING,
        "wall": True,
        "openings": [{"x": 15.0, "z": 10.0, "width_m": 2.0, "edge": 0}],
    }],
)
r8_gate = check(w8_open_gate, 15.0, 15.0, bounds=BOUNDS_50)
expect("[8] 2 m gate -> sealed False", r8_gate["sealed"], False)
expect("[8] 2 m gate -> 1 leak", len(r8_gate["leaks"]), 1)
if len(r8_gate["leaks"]) == 1:
    expect_in_range("[8] gate leak width_m", r8_gate["leaks"][0]["width_m"], 2.0, 0.25)
    expect_in_range("[8] gate leak x", r8_gate["leaks"][0]["x"], 15.0, 0.5)
    expect_in_range("[8] gate leak z", r8_gate["leaks"][0]["z"], 10.0, 0.5)

w8_no_wall = yard_world(
    [],
    places=[{"id": "loc_open_area", "ring": PLACE_RING, "wall": False, "openings": []}],
)
r8_no_wall = check(w8_no_wall, 15.0, 15.0, bounds=BOUNDS_50)
expect("[8] wall=False -> sealed False", r8_no_wall["sealed"], False)

CROSS_BARRIER_POLY = [[8.0, 14.5], [22.0, 14.5], [22.0, 14.8], [8.0, 14.8]]
w8_bar_out = yard_world(
    [],
    barriers=[{
        "id": "bar_out",
        "kind": "barrier",
        "inside_places": False,
        "polygon": CROSS_BARRIER_POLY,
    }],
    places=[{"id": "loc_fenced", "ring": PLACE_RING, "wall": True, "openings": []}],
)
r8_bar_out = check(w8_bar_out, 15.0, 15.0, bounds=BOUNDS_50)
expect("[8] barrier inside_places=False -> sealed True", r8_bar_out["sealed"], True)
expect("[8] barrier inside_places=False -> area_m2 unchanged 90.25", r8_bar_out["area_m2"], 90.25)
expect("[8] barrier inside_places=False -> closed_by barrier 0", r8_bar_out["closed_by"]["barrier"], 0)

w8_bar_in = yard_world(
    [],
    barriers=[{
        "id": "bar_in",
        "kind": "barrier",
        "inside_places": True,
        "polygon": CROSS_BARRIER_POLY,
    }],
    places=[{"id": "loc_fenced", "ring": PLACE_RING, "wall": True, "openings": []}],
)
r8_bar_in = check(w8_bar_in, 15.0, 15.0, bounds=BOUNDS_50)
expect("[8] barrier inside_places=True -> sealed True", r8_bar_in["sealed"], True)
expect("[8] barrier inside_places=True -> area_m2 halved to 45.125", r8_bar_in["area_m2"], 45.125)
expect("[8] barrier inside_places=True -> closed_by barrier 38", r8_bar_in["closed_by"]["barrier"], 38)


# ---------------------------------------------------------------------------
# [9] Terrain (uninflated impassable rock ring around 0..30 grass square)
# ---------------------------------------------------------------------------
print("\n[9] impassable terrain ring")
ROCK_CATALOG = {
    **GRASS_CATALOG,
    "rock": {
        "kind": "rock",
        "name": "Rock",
        "color": "#666666",
        "passable": False,
        "speed_factor": 0.0,
        "meta": {},
    },
}
w9 = yard_world(
    [],
    catalog=ROCK_CATALOG,
    areas=[
        {"id": "r_s", "kind": "rock", "polygon": [[-5.0, -5.0], [35.0, -5.0], [35.0, 0.0], [-5.0, 0.0]]},
        {"id": "r_n", "kind": "rock", "polygon": [[-5.0, 30.0], [35.0, 30.0], [35.0, 35.0], [-5.0, 35.0]]},
        {"id": "r_w", "kind": "rock", "polygon": [[-5.0, -5.0], [0.0, -5.0], [0.0, 35.0], [-5.0, 35.0]]},
        {"id": "r_e", "kind": "rock", "polygon": [[30.0, -5.0], [35.0, -5.0], [35.0, 35.0], [30.0, 35.0]]},
    ],
)
r9 = check(w9, 15.0, 15.0, bounds=BOUNDS_50)
expect("[9] sealed True", r9["sealed"], True)
expect("[9] area_m2 == 900.0 (uninflated)", r9["area_m2"], 900.0)
expect("[9] closed_by terrain > 0", r9["closed_by"]["terrain"] > 0, True)
expect(
    "[9] closed_by all other kinds 0",
    {k: v for k, v in r9["closed_by"].items() if k != "terrain"},
    {"bounds": 0, "prop": 0, "barrier": 0, "place": 0},
)


# ---------------------------------------------------------------------------
# [10] Limits and validation errors
# ---------------------------------------------------------------------------
print("\n[10] limits & ValueError checks")
expect_raises_value_error(
    "[10] 2000x2000 m bounds -> ValueError naming 'bounds'",
    "bounds",
    lambda: check(
        w1,
        15.0,
        15.0,
        bounds={"min_x": -1000.0, "min_z": -1000.0, "max_x": 1000.0, "max_z": 1000.0},
    ),
)
expect_raises_value_error(
    "[10] start inside prop box -> ValueError naming 'prop'",
    "prop",
    lambda: check(w1, 15.0, -0.5, bounds=BOUNDS_50),
)
expect_raises_value_error(
    "[10] cell_m=1.0 -> ValueError",
    "cell_m",
    lambda: check(w1, 15.0, 15.0, bounds=BOUNDS_50, cell_m=1.0),
)
expect_raises_value_error(
    "[10] cell_m=0.0 -> ValueError",
    "cell_m",
    lambda: check(w1, 15.0, 15.0, bounds=BOUNDS_50, cell_m=0.0),
)
expect_raises_value_error(
    "[10] cell_m=0.04 (< 0.05) -> ValueError",
    "cell_m",
    lambda: check(w1, 15.0, 15.0, bounds=BOUNDS_50, cell_m=0.04),
)


# ---------------------------------------------------------------------------
# [11] Temp-DB: load_world() & check_enclosure()
# ---------------------------------------------------------------------------
print("\n[11] temp DB load_world & check_enclosure")
BOULDER_ID = prop_store.create_prop(
    name="Boulder", width_m=2.0, depth_m=2.0, height_m=1.5
)["id"]
prop_store.update_prop(BOULDER_ID, {"blocks": True})
PLACED_PROP = wp.save_world_prop({"prop_id": BOULDER_ID, "x": 5.0, "z": 5.0, "yaw_deg": 0.0})
wb.set_walk_bounds([[0, 0], [30, 0], [30, 30], [0, 30]])

loaded = load_world()
expect("[11] load_world carries 1 box", len(loaded.boxes), 1)
expect("[11] load_world box id matches", loaded.boxes[0]["id"], PLACED_PROP["id"])
expect("[11] load_world carries walk_bounds", loaded.walk_bounds, WB_SQUARE)

r11 = check_enclosure(15.0, 15.0)
expect("[11] check_enclosure sealed True", r11["sealed"], True)
expect("[11] check_enclosure closed_by bounds > 0", r11["closed_by"]["bounds"] > 0, True)

upsert_location(
    {
        "id": "loc_db_yard",
        "name": "DB Yard",
        "pos_x": 15.0,
        "pos_z": 15.0,
        "yaw_deg": 0.0,
        "map3d": {
            "area_model": True,
            "boundary": [[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0]],
            "boundary_openings": [{"edge": 0, "at": 0.5, "width_m": 2.0, "type": "passage"}],
        },
    },
    sync_world=False,
)
loaded_loc = load_world()
expect("[11] load_world carries fenced location", len(loaded_loc.places), 1)
expect("[11] fenced area location has wall True", loaded_loc.places[0]["wall"], True)
expect(
    "[11] load_world opening extracted from opening_world_frames + width_m",
    loaded_loc.places[0]["openings"],
    [{"x": 15.0, "z": 10.0, "width_m": 2.0, "edge": 0}],
)
r11_loc = enclosure.check_enclosure(
    15.0, 15.0, bounds=BOUNDS_50, use_walk_bounds=False
)
expect("[11] DB fenced plot with 2 m gate -> 1 leak", len(r11_loc["leaks"]), 1)
upsert_location(
    {
        "id": "loc_db_yard",
        "name": "DB Hall",
        "pos_x": 15.0,
        "pos_z": 15.0,
        "yaw_deg": 0.0,
        "map3d": {
            "boundary": [[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0]],
        },
    },
    sync_world=False,
)
loaded_bldg = load_world()
expect(
    "[11] unfenced building has wall True and openings []",
    (loaded_bldg.places[0]["wall"], loaded_bldg.places[0]["openings"]),
    (True, []),
)
upsert_location(
    {
        "id": "loc_db_yard",
        "name": "DB Yard",
        "pos_x": 15.0,
        "pos_z": 15.0,
        "yaw_deg": 0.0,
        "map3d": {
            "area_model": True,
            "boundary": [[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0]],
            "boundary_openings": [
                {"edge": 9, "at": 0.5, "width_m": 5.0, "type": "passage"},
                {"edge": 0, "at": 0.5, "width_m": 2.0, "type": "passage"},
            ],
        },
    },
    sync_world=False,
)
loaded_bad = load_world()
expect(
    "[11] invalid gate entry before the valid one does not shift the pairing",
    loaded_bad.places[0]["openings"] if loaded_bad.places else None,
    [{"x": 15.0, "z": 10.0, "width_m": 2.0, "edge": 0}],
)
delete_location("loc_db_yard")


# ---------------------------------------------------------------------------
# [12] Admin route GET /world/enclosure
# ---------------------------------------------------------------------------
print("\n[12] GET /world/enclosure route")
r12 = _get_enclosure_route_sync(15.0, 15.0)
expect("[12] sync route return keys", set(r12.keys()), EXPECTED_KEYS)
expect("[12] sync route sealed True", r12["sealed"], True)

partial_status = None
try:
    _get_enclosure_route_sync(15.0, 15.0, min_x=-10.0, min_z=-10.0, max_x=40.0)
except HTTPException as exc:
    partial_status = exc.status_code
expect("[12] 3 of 4 box parameters -> HTTP 400", partial_status, 400)

val_err_status = None
try:
    _get_enclosure_route_sync(5.0, 5.0)
except HTTPException as exc:
    val_err_status = exc.status_code
expect("[12] ValueError mapped to HTTP 400", val_err_status, 400)

enc_route = next(
    (r for r in world_routes.router.routes if getattr(r, "path", "") == "/world/enclosure"),
    None,
)
expect("[12] /world/enclosure registered on router", enc_route is not None, True)
if enc_route is not None:
    expect("[12] method is GET", enc_route.methods, {"GET"})
    expect(
        "[12] route depends on require_admin",
        any(d.call is require_admin for d in enc_route.dependant.dependencies),
        True,
    )


# ---------------------------------------------------------------------------
# [13] Wall raster cross-check against the point references
# ---------------------------------------------------------------------------
print("\n[13] wall raster vs point references")
from app.core.terrain_query import passability_at  # noqa: E402
from app.core.world_geometry import polygon_distance  # noqa: E402

XC_CATALOG: Dict[str, Dict[str, Any]] = dict(GRASS_CATALOG)
XC_CATALOG["rock"] = {"kind": "rock", "name": "Rock", "color": "#777777",
                      "passable": False, "speed_factor": 1.0, "meta": {}}
XC_CATALOG["path_ok"] = {"kind": "path_ok", "name": "Path", "color": "#aaaa77",
                         "passable": True, "speed_factor": 1.0,
                         "meta": {"overlay": True}}
XC_CATALOG["fence_ov"] = {"kind": "fence_ov", "name": "Fence", "color": "#aa3333",
                          "passable": False, "speed_factor": 1.0,
                          "meta": {"overlay": True}}
XC_BOX = make_box("rot", 6.13, 5.37, 1.71, 0.43, yaw_deg=30.0)
XC_BARRIER = {"id": "xb", "inside_places": True,
              "polygon": [[12.07, 2.11], [17.93, 3.29], [17.61, 3.83], [11.89, 2.71]]}
XC_AREAS = [
    {"id": "a_rock", "kind": "rock",
     "polygon": [[2.03, 11.07], [9.91, 11.13], [9.87, 18.95], [2.11, 18.83]]},
    {"id": "a_path", "kind": "path_ok",
     "polygon": [[4.07, 13.93], [8.03, 14.11], [7.97, 15.87], [4.13, 15.91]]},
    {"id": "a_fence", "kind": "fence_ov",
     "polygon": [[12.13, 12.07], [18.11, 12.29], [18.07, 12.81], [12.09, 12.73]]},
]
w13 = yard_world([XC_BOX], barriers=[XC_BARRIER], areas=XC_AREAS,
                 catalog=XC_CATALOG)
xc_c = 0.25
xc_n = 80
wall13, xs13, zs13 = enclosure._build_wall_grid(w13, 0.0, 0.0, xc_c, xc_n, xc_n, True)
xc_diffs = []
xc_counts = {"prop": 0, "barrier": 0, "terrain": 0, "free": 0}
for j in range(xc_n):
    for i in range(xc_n):
        px = float(xs13[i])
        pz = float(zs13[j])
        if wb.point_in_box(XC_BOX, px, pz, inflate=0.3):
            want = enclosure._KIND_PROP
            xc_counts["prop"] += 1
        elif polygon_distance(px, pz, XC_BARRIER["polygon"]) <= 0.3:
            want = enclosure._KIND_BARRIER
            xc_counts["barrier"] += 1
        elif not passability_at(px, pz, areas=XC_AREAS, catalog=XC_CATALOG,
                                default_kind="grass")[0]:
            want = enclosure._KIND_TERRAIN
            xc_counts["terrain"] += 1
        else:
            want = enclosure._KIND_FREE
            xc_counts["free"] += 1
        if int(wall13[j, i]) != want:
            xc_diffs.append((px, pz, int(wall13[j, i]), want))
print(f"  info [13] reference counts: {xc_counts}")
expect("[13] every rule present in the fixture",
       all(v > 0 for v in xc_counts.values()), True)
expect("[13] raster == point references (0 differences)", xc_diffs[:5], [])


print(f"\n{CHECKED} checks, {len(FAILURES)} failed")
if FAILURES:
    for item in FAILURES:
        print(f"  - {item}")
    sys.exit(1)
print("smoke_enclosure: OK")
