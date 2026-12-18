#!/usr/bin/env python3
"""Smoke run for hard walk blockers in the 1 m nav grid and NPC motion gates
(Harte Grenzen, B3).

Usage:
    ./.venv/bin/python -m scripts.smoke_nav_blockers

Runs against a throwaway storage directory (``paths.init`` before any world-DB
import) and an empty ``ANIMATION_CLIPS_DIR``; no server, no LLM. Sections
[1]..[6] run purely on hand-built ``NavContext`` snapshots (flat world, no
relief, ``data_bounds=None``); sections [7] and [8] exercise a temporary SQLite
world DB. Every expected value below is derived BY HAND from the specification.

HAND-DERIVED EXPECTATIONS
-------------------------

Grid & clearance rules (`app/core/nav_grid.py`):
  - `NAV_CELL_M = 1.0`: cell `(i, j)` covers `[i, i+1) x [j, j+1)`, centre
    `(i + 0.5, j + 0.5)`.
  - `AGENT_RADIUS_M = 0.3` (half figure width), `BARRIER_STEP_M = 0.1`,
    `BOUNDS_MARGIN_M = 10.0`.
  - Polylines length `L = sum(dist(p_k, p_{k+1}))`.

[1] Wall as a blocker box
    Box `W`: centre `(10.15, 10.0)`, `half_w = 0.15`, `half_d = 5.0`,
    `yaw_deg = 0.0` => world span `x in [10.0, 10.3]`, `z in [5.0, 15.0]`.
    Inflated by `AGENT_RADIUS_M = 0.3`: `x in [9.7, 10.6]`, `z in [4.7, 15.3]`.
    Start `(5.5, 10.5)`, goal `(15.5, 10.5)`:
      - Without box: straight 2-point polyline `[(5.5, 10.5), (15.5, 10.5)]`,
        `L = 10.0`.
      - With box: `z = 15.3` is nearer to `10.5` (`4.8 m`) than `z = 4.7`
        (`5.8 m`), so the shortest path rounds the north inflated corners
        `(9.7, 15.3)` and `(10.6, 15.3)`:
          lower bound = `|(5.5, 10.5) -> (9.7, 15.3)| + 0.9 + |(10.6, 15.3) -> (15.5, 10.5)|`
                      = `hypot(4.2, 4.8) + 0.9 + hypot(4.9, 4.8)`
                      = `6.3781 + 0.9 + 6.8593 = 14.1374 m`.
        On the 1 m grid (`(5.5,10.5) -> (9.5,15.5) -> (10.5,15.5) -> (15.5,10.5)`
        = `6.403 + 1.0 + 7.071 = 14.474 m`): `14.13 <= L <= 16.2`, `max(z) > 15.0`,
        and no segment hits `W` inflated by `0.29 m`.

[2] Thin barrier ribbon BETWEEN cell centres
    Barrier polygon `x in [9.9, 10.1]`, `z in [5.0, 15.0]`, `inside_places = False`.
    Neighbouring cell centres `(9.5, 10.5)` (cell `(9, 10)`) and `(10.5, 10.5)`
    (cell `(10, 10)`) both sit `0.4 m > AGENT_RADIUS_M = 0.3 m` away from the
    ribbon:
      - `search.blocked((9, 10)) == False`
      - `search.blocked((10, 10)) == False`
      - `search.segment_blocked((9.5, 10.5), (10.5, 10.5)) == True`
        (crosses `[9.9, 10.1]` at `z = 10.5`).
    Route `(5.5, 10.5) -> (15.5, 10.5)` rounds the nearer end `(10, 15)`:
      lower bound = `|(5.5, 10.5) -> (10.0, 15.0)| + |(10.0, 15.0) -> (15.5, 10.5)|`
                  = `hypot(4.5, 4.5) + hypot(5.5, 4.5)`
                  = `6.3640 + 7.1063 = 13.4703 m`.
      Expected: `13.47 <= L <= 15.5`, no segment hits the barrier polygon.

[3] Alley alignment & minimum gap
    Two wall boxes at `x in [10.0, 10.3]` (`x = 10.15`, `half_w = 0.15`, `yaw = 0`):
      - `2.5 m` alley (`z in [-20, g]` and `z in [g + 2.5, 40]`): after inflating
        both ends by `0.3 m`, the free centre band is `(g + 0.3, g + 2.2)` of
        width `1.9 m >= 1.0 m`, which contains at least one half-integer `j + 0.5`
        for every alignment `g in {0.0, 0.25, 0.5, 0.75}`, and the centreline
        `(5.5, g + 1.25) -> (15.5, g + 1.25)` clears both ends by `0.95 m`
        => 2 waypoints, `L = 10.0`.
      - `0.5 m` gap (`z in [-20, g]` and `z in [g + 0.5, 40]`): inflated ends
        reach `g + 0.3` and `g + 0.2`, overlapping across `[-20.3, 40.3]`. With
        `data_bounds = None`, the search box is endpoints `+/- 10 m` (`z` well
        inside `[-20, 40]`), so `(5.5, g + 0.25) -> (15.5, g + 0.25)` finds no
        way around and closes the west half => `points is None`,
        `failure == "exhausted"`.

[4] Outer walkable world ring (`walk_bounds`)
    - Square `(0, 0)-(30, 30)`:
        * `(5.5, 5.5) -> (25.5, 25.5)` => 2 points,
          `L = hypot(20, 20) = 20 * sqrt(2) = 28.284271... m`.
        * Goal `(31.5, 10.5)` lies outside `[0, 30]^2` => `points is None`,
          `failure == "no_endpoint"`, `expansions == 0` (no rescue across the
          outer ring; even `(30.5, 10.5)`, 0.5 m outside, is `"no_endpoint"`).
        * Start `(-0.5, 5.5)` outside `[0, 30]^2` to goal `(25.5, 5.5)` inside
          IS rescued inward via `nearest_free` (within 4 cells) => route exists.
    - L-shaped ring `(0,0), (30,0), (30,10), (10,10), (10,30), (0,30)`:
      `(25.5, 5.5) -> (5.5, 25.5)` cannot cut across the exterior quadrant
      `x > 10, z > 10` and must bend around the reflex corner `(10, 10)`:
        lower bound = `2 * |(25.5, 5.5) -> (10, 10)|`
                    = `2 * hypot(15.5, 4.5) = 2 * 16.1400 = 32.2800 m`.
      Expected: `32.28 <= L <= 34.3`, and every waypoint lies inside the L.

[5] `inside_places` vs own place `R`
    Area location `R` = square `(0,0)-(20,20)` (`data_bounds = (0, 0, 20, 20)`,
    so search box reaches `[-10, 30]^2`), start `(5.5, 10.5)`, goal
    `(15.5, 10.5)` (both inside `R`, so `R` is exempt). Barrier ribbon
    `x in [9.9, 10.1]`, `z in [-5.0, 25.0]`:
      - `inside_places = False`: barrier steps back inside `R` => straight
        2-point route, `L = 10.0`.
      - `inside_places = True`: barrier blocks inside `R` too, forcing a detour
        around the nearer end `(10, 25)` (`14.5 m` north vs `15.5 m` south):
          lower bound = `2 * |(5.5, 10.5) -> (10.0, 25.0)|`
                      = `2 * hypot(4.5, 14.5) = 2 * 15.1822 = 30.3645 m`.
        Expected: `30.36 <= L <= 32.4`.
      - Blocker box `W` from [1] always blocks inside `R` as well => route
        exists, no segment hits `W` inflated by `0.29 m`, `14.13 <= L <= 16.2`.

[6] Overlay reading in `NavContext.terrain_at`
    Areas = `"sand"` square `(0,0)-(20,20)` + `"barrier"` band `x in [8, 12]`,
    `z in [0, 20]`; catalog with `"barrier"` (`meta.overlay = True`,
    `passable = False`, `speed_factor = 0.0`):
      - `ctx.terrain_at(10.5, 10.5) == (False, 0.0)`
      - `ctx._area_index.kind_at(10.5, 10.5) == "sand"`.

[7] Real context (`build_nav_context` on throwaway DB)
    1 blocking `world_prop`, 1 `"barrier"` stroke area, 4-point `walk_bounds`:
      - `build_nav_context()` carries 1 box, 1 barrier, 4 `walk_bounds` points;
      - `pickle.dumps(nav_grid.context_state(ctx))` succeeds and
        `context_from_state(...)` produces identical waypoints for the same leg;
      - `set_walk_bounds(None)` invalidates via `terrain_sig`, handing out a new
        `NavContext` instance with a distinct `_token` and `walk_bounds is None`.

[8] Server motion gates (`walk_blockers.point_blocked`, `npc_home.random_point`,
    `motion_orders._walk_length`)
    - `point_blocked`: inside box -> `"prop"`; inside barrier with
      `in_place=False` -> `"barrier"`, with `in_place=True` and
      `inside_places=False` -> `""`; outside `walk_bounds` -> `"bounds"`;
      precedence `bounds > prop > barrier`.
    - `npc_home.random_point` for a 2 m circle home wholly enclosed in a
      blocking 10 x 10 m prop box -> `None` (both in the open and inside the
      home's own location).
    - `motion_orders._walk_length` (and `issue_walk`) to an open-world point
      inside the blocking box -> `(None, [], "unpassable")` / `(None, "unpassable")`.

[9] Endpoint rescue (`nearest_free`) does not cross thin blockers
    Rule: a rescue candidate cell only counts when
    `segment_blocked(point, candidate centre, box_inflate=0)` is False (boxes
    tested PHYSICALLY, not grown by 0.3 m; barriers and ring edges are never
    grown in that test); exceptions (every candidate counts): the point lies
    outside `walk_bounds` or on its rim, or the point lies IN a hard blocker
    itself (`segment_blocked(point, point, box_inflate=0)`: inside the
    physical box, inside an applying barrier polygon, on a ring edge). The
    point's own cell, when free, passes the same side test. Among equally near candidates
    the first in scan order wins (`di`, then `dj`, each from -4 to +4), so of
    `(9, 10)` and `(11, 10)` (both at distance 1) `(9, 10)` comes first.
    Spanning barrier ribbon `x in [10.3, 10.6]`, `z in [-20.0, 40.0]`
    (`inside_places = False`, `data_bounds = None`, so search box `z` stays well
    inside `[-20, 40]`). Cell `(10, 10)` covers `[10, 11) x [10, 11)` with
    centre `(10.5, 10.5)` inside `[10.3, 10.6]` =>  `blocked((10, 10)) == True`.
    Cells `(9, 10)` (centre `9.5`, `0.8 m` from `10.3`) and `(11, 10)` (centre
    `11.5`, `0.9 m` from `10.6`) are free (`> 0.3 m`).
    Both sides fall in the SAME blocked cell `(10, 10)`:
      - East endpoint `P_E = (10.8, 10.5)` (`0.2 m` east of `10.6`, outside the
        polygon, so no exception): `(10.8, 10.5) -> (9.5, 10.5)` crosses the
        ribbon => `segment_blocked == True` rejects `(9, 10)`;
        `(10.8, 10.5) -> (11.5, 10.5)` stays east => `(11, 10)` is taken:
          * `(10.8, 10.5) -> (20.5, 10.5)` => `[(10.8, 10.5), (20.5, 10.5)]`,
            `L = 9.7`;
          * `(20.5, 10.5) -> (10.8, 10.5)` => `[(20.5, 10.5), (10.8, 10.5)]`,
            `L = 9.7`;
          * `(10.8, 10.5) -> (0.5, 10.5)` and `(0.5, 10.5) -> (10.8, 10.5)` =>
            `points is None`, `failure == "exhausted"` (the ribbon spans the
            whole search box in `z`).
        (Before the fix the scan-order winner `(9, 10)` was taken: the route
        west walked through the wall and the east-east route was exhausted.)
      - West endpoint `P_W = (10.1, 10.5)` (`0.2 m` west of `10.3`):
        `segment_blocked(P_W, (11.5, 10.5)) == True` rejects `(11, 10)`, so
        rescue picks `(9, 10)` on the west side:
          * `(10.1, 10.5) -> (0.5, 10.5)` => `[(10.1, 10.5), (0.5, 10.5)]`,
            `L = 9.6`;
          * `(0.5, 10.5) -> (10.1, 10.5)` => `[(0.5, 10.5), (10.1, 10.5)]`,
            `L = 9.6`;
          * `(10.1, 10.5) -> (20.5, 10.5)` and `(20.5, 10.5) -> (10.1, 10.5)` =>
            `points is None`, `failure == "exhausted"`.
      - Thin `0.1 m` blocker box `x in [10.3, 10.4]`, `z in [-20.0, 40.0]`
        (`x = 10.35`, `half_w = 0.05`, `half_d = 30.0`, grown `[10.0, 10.7]`;
        cell `(10, 10)` blocked, `(9, 10)` / `(11, 10)` free):
          * East `(10.8, 10.5)` lies outside the grown box (no exception) and
            `(10.8, 10.5) -> (9.5, 10.5)` hits it, so `(11, 10)` is taken:
            `(10.8, 10.5) <-> (20.5, 10.5)` => 2 points, `L = 9.7`;
            `(10.8, 10.5) <-> (0.5, 10.5)` => `(None, "exhausted")`.
          * West `(10.1, 10.5)` lies inside the grown box `[10.0, 10.7]` but
            west of the physical box `[10.3, 10.4]`: no exception, the side
            test runs against the physical box. `(10.1) -> (11.5)` crosses
            `[10.3, 10.4]` and is rejected, `(10.1) -> (9.5)` is clear, so
            `(9, 10)` is taken ON ITS OWN SIDE (not by scan-order luck):
            `(10.1, 10.5) <-> (0.5, 10.5)` exists (`L = 0.6 + 9.0 = 9.6`; the
            stretch to `(9.5, 10.5)` is not straightened away because it
            starts inside the grown box), while
            `(10.1, 10.5) <-> (20.5, 10.5)` =>  `(None, "exhausted")`.
          * East `(10.6, 10.5)`, likewise inside the grown box but east of
            the physical box (before fix round 2 this point was "inside the
            blocker" for the exception and was rescued WEST, through the
            wall): `(10.6) -> (9.5)` crosses `[10.3, 10.4]` and is rejected,
            `(11, 10)` (centre 11.5, `0.8 m` beyond the grown edge 10.7, free)
            is clear =>  `nearest_free == (11, 10)`;
            `(10.6, 10.5) -> (20.5, 10.5)` =>
            `[(10.6, 10.5), (11.5, 10.5), (20.5, 10.5)]`, `L = 0.9 + 9.0 = 9.9`
            (the first stretch starts inside the grown box, so it stays), the
            reverse direction is the same polyline reversed; `(10.6, 10.5) <->
            (0.5, 10.5)` =>  `(None, "exhausted")`.
      - Standard 0.3 m wall box `x = 10.45`, `half_w = 0.15`, `half_d = 50`
        (physical `[10.3, 10.6]`, grown `[10.0, 10.9]`), point `(10.75, 10.5)`
        (in the east margin): `(9, 10)` rejected (crosses the box), cell
        `(10, 10)` (centre 10.5) blocked, `(11, 10)` (centre 11.5 > 10.9) free
        and clear =>  `nearest_free == (11, 10)`;
        `-> (20.5, 10.5)` =>  `[(10.75, 10.5), (11.5, 10.5), (20.5, 10.5)]`,
        `L = 0.75 + 9.0 = 9.75` (both directions); `<-> (5.5, 10.5)` =>
        `(None, "exhausted")`. Point `(10.1, 10.5)` (west margin) =>
        `nearest_free == (9, 10)`.
      - Finite wall, same box with `half_d = 5` (`z in [5, 15]`): from
        `(10.75, 10.5)` to `(20.5, 10.5)` the route stays on the east side:
        `[(10.75, 10.5), (11.5, 10.5), (20.5, 10.5)]` (every point `x >= 10.6`,
        no segment hits the physical box; before the fix it stepped through
        the wall to the west and walked back around the end).
      - Own free cell crossed by a diagonal ribbon (nit of fix round 2):
        barrier band `20.15 <= x + z <= 20.55` (0.28 m wide; corners
        `(-10, 30.15)`, `(30, -9.85)`, `(30, -9.45)`, `(-10, 30.55)`; wider than
        the 0.1 m sampling step of a non-inside_places barrier along every
        tested segment). Point `(10.02, 10.02)` (`x + z = 20.04`, south-west
        of the band) lies in cell `(10, 10)` whose centre (sum 21, distance
        `(21 - 20.55) / sqrt 2 = 0.318 > 0.3`) is free, but the stretch
        point -> centre crosses the band. Distance-1 candidates: `(9, 10)` and
        `(10, 9)` (sum 20, distance `0.15 / sqrt 2 = 0.106 <= 0.3`) are
        blocked; `(11, 10)`, `(10, 11)` (sum 22) are free but across the band.
        Distance `sqrt 2`: `(9, 9)` (sum 19, distance 0.81) is free and on the
        point's side =>  `nearest_free((10, 10), (10.02, 10.02)) == (9, 9)`; without a point
        the plain rule keeps the free own cell `(10, 10)`.
      - Exceptions: a start inside the barrier polygon `(10.45, 10.5)` and a
        start inside the physical box `(10.35, 10.5)` are rescued without the
        side test, to the scan-order winner `(9, 10)` =>  `nearest_free == (9,
        10)`, and `-> (0.5, 10.5)` is
        `[(start), (9.5, 10.5), (0.5, 10.5)]` (the first stretch starts inside
        the blocker, so it is never straightened). A goal right ON the
        `walk_bounds` rim `(30.0, 5.5)` of `[0, 30]^2` is allowed
        (`rim_ok=True`); its cell `(30, 5)` (centre `30.5`) is outside and the
        rim exception rescues it to `(29, 5)` =>  last waypoint `(30.0, 5.5)`.

[10] Edge-bucketed `_BlockerIndex` on a 240-vertex diagonal fence
     120 stations `k = 0..119` from `(12, 12)` to `(108, 108)` with sinusoidal
     perpendicular wobble `0.15 * sin(0.7 * k)` and ribbon width `0.4 m`
     =>  `240` vertices (`240` edges). Start `(15.5, 95.5)`, goal `(95.5, 15.5)`
     (`data_bounds = None` => search box `[5.5, 105.5]^2`, `101 x 101` cells):
     the north-east tip `(108, 108)` seals the north-east corner of the search
     box, forcing a large A* expansion (several thousand cells, the count is
     printed) around the south-west tip `(12, 12)`:
       lower bound = `2 * |(15.5, 95.5) -> (12.0, 12.0)|`
                   = `2 * hypot(3.5, 83.5) = 2 * 83.5733 = 167.1466 m`,
       expected `167.1 <= L <= 172.0`.
     Verified against a brute-force unindexed `_Search` over all 240 edges:
       - identical waypoints (`res_fast.points == res_naive.points`) and
         identical expansions (`res_fast.expansions == res_naive.expansions`);
       - off-diagonal buckets `(15, 95)` and `(95, 15)` hold zero barrier/edge
         candidates (`has_candidates_near` is `False` far from the diagonal,
         both for the 240-vertex barrier and for a 240-vertex `walk_bounds`);
       - indexed search runtime `< 3.0 s` (target `< 1.0 s`);
       - the bucketed shape answers exactly like the plain primitives over all
         edges: `contains == point_in_polygon` and `near(0.3) ==
         (polygon_distance <= 0.3)` on a 0.25 m lattice in the band
         `|x - z| <= 3` around the fence plus a 2 m lattice over all of
         `[0, 120]^2` (ring: `contains` on 0.5 m), `segment_touches == segment_hits_polygon` for
         every 1 m lattice step (E, N, NE, SE) — 0 differences.
"""

import atexit
import math
import os
import pickle
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_nav_blockers_"))
CLIPS = Path(tempfile.mkdtemp(prefix="smoke_nav_blockers_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)

from app.core import paths  # noqa: E402

paths.init(STORAGE)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import map_layout_apply as mla  # noqa: E402
from app.core import motion_orders as mo  # noqa: E402
from app.core import nav_grid, npc_home  # noqa: E402
from app.core import props as prop_store  # noqa: E402
from app.core import walk_blockers as wb  # noqa: E402
from app.core.world_geometry import (  # noqa: E402
    _segments_intersect,
    point_in_polygon,
    polygon_distance,
    segment_hits_polygon,
)
from app.models import character as C  # noqa: E402
from app.models import terrain  # noqa: E402
from app.models import world as W  # noqa: E402
from app.models import world_props as wp  # noqa: E402

CHECKED = 0
FAILURES = []


def check(label: str, actual, expected) -> None:
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}: {actual!r}"
        + ("" if ok else f" != {expected!r}")
    )
    if not ok:
        FAILURES.append(label)


def check_true(label: str, cond: bool, detail: str = "") -> None:
    global CHECKED
    CHECKED += 1
    ok = bool(cond)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + (f" ({detail})" if detail else "")
    )
    if not ok:
        FAILURES.append(label)


def check_close(label: str, actual: float, expected: float, tol: float = 1e-3) -> None:
    global CHECKED
    CHECKED += 1
    ok = isinstance(actual, (int, float)) and abs(actual - expected) <= tol
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}: {actual!r}"
        + ("" if ok else f" != ~{expected!r} (tol={tol})")
    )
    if not ok:
        FAILURES.append(label)


def poly_len(pts) -> float:
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


GRASS_ONLY = {"grass": {"passable": True, "speed_factor": 1.0}}


def make_ctx(
    *,
    boxes=(),
    barriers=(),
    walk_bounds=None,
    regions=(),
    areas=(),
    catalog=None,
) -> nav_grid.NavContext:
    areas_list = list(areas)
    regions_list = list(regions)
    return nav_grid.NavContext(
        areas=areas_list,
        catalog=dict(GRASS_ONLY if catalog is None else catalog),
        regions=regions_list,
        data_bounds=nav_grid._data_bounds(areas_list, regions_list),
        sig=("hand", "hand"),
        default_kind="grass",
        best_factor=1.0,
        blocker_boxes=tuple(boxes),
        barriers=tuple(barriers),
        walk_bounds=tuple(walk_bounds) if walk_bounds is not None else None,
    )


# ---------------------------------------------------------------------------
# [1] Wall as a blocker box
# ---------------------------------------------------------------------------
print("[1] wall as a blocker box")
WALL_BOX = {
    "id": "wall_1",
    "src": "prop",
    "x": 10.15,
    "z": 10.0,
    "yaw_deg": 0.0,
    "half_w": 0.15,
    "half_d": 5.0,
}
r_empty = nav_grid.route((5.5, 10.5), (15.5, 10.5), make_ctx())
check("without box: 2 waypoints", r_empty, [(5.5, 10.5), (15.5, 10.5)])
check_close("without box: L == 10.0", poly_len(r_empty), 10.0, tol=1e-9)

ctx_box = make_ctx(boxes=[WALL_BOX])
r_box = nav_grid.route((5.5, 10.5), (15.5, 10.5), ctx_box)
check_true("with box: route exists", r_box is not None, repr(r_box))
if r_box:
    hits_box = [
        (a, b)
        for a, b in zip(r_box, r_box[1:])
        if wb.segment_hits_box(a[0], a[1], b[0], b[1], WALL_BOX, inflate=0.29)
    ]
    check("with box: no segment hits 0.29-inflated box", hits_box, [])
    check_true(
        "with box: rounds the nearer north end (z > 15.0)",
        max(p[1] for p in r_box) >= 15.3,
        f"max_z={max(p[1] for p in r_box):.2f}",
    )
    L1 = poly_len(r_box)
    check_true(
        "with box: 14.13 <= L <= 16.2",
        14.13 <= L1 <= 16.2,
        f"L={L1:.3f}",
    )


# ---------------------------------------------------------------------------
# [2] Thin barrier ribbon between cell centres
# ---------------------------------------------------------------------------
print("\n[2] thin barrier ribbon between cell centres")
THIN_POLY = ((9.9, 5.0), (10.1, 5.0), (10.1, 15.0), (9.9, 15.0))
THIN_BARRIER = {"id": "bar_thin", "inside_places": False, "polygon": THIN_POLY}
ctx_thin = make_ctx(barriers=[THIN_BARRIER])
s_thin = nav_grid._Search(ctx_thin, (5.5, 10.5), (15.5, 10.5))
check("cell (9, 10) centre (9.5, 10.5) not blocked", s_thin.blocked((9, 10)), False)
check("cell (10, 10) centre (10.5, 10.5) not blocked", s_thin.blocked((10, 10)), False)
check(
    "step segment (9.5, 10.5) -> (10.5, 10.5) blocked",
    s_thin.segment_blocked((9.5, 10.5), (10.5, 10.5)),
    True,
)
r_thin = nav_grid.route((5.5, 10.5), (15.5, 10.5), ctx_thin)
check_true("thin barrier: route exists", r_thin is not None, repr(r_thin))
if r_thin:
    hits_thin = [
        (a, b)
        for a, b in zip(r_thin, r_thin[1:])
        if segment_hits_polygon(a[0], a[1], b[0], b[1], THIN_POLY)
    ]
    check("thin barrier: no segment hits barrier polygon", hits_thin, [])
    check_true(
        "thin barrier: rounds the nearer north end (z >= 15.0)",
        max(p[1] for p in r_thin) >= 15.0,
        f"max_z={max(p[1] for p in r_thin):.2f}",
    )
    L2 = poly_len(r_thin)
    check_true(
        "thin barrier: 13.47 <= L <= 15.5",
        13.47 <= L2 <= 15.5,
        f"L={L2:.3f}",
    )


# ---------------------------------------------------------------------------
# [3] Alley alignment (2.5 m gap vs 0.5 m gap)
# ---------------------------------------------------------------------------
print("\n[3] alley passability across grid alignments")


def wall_span_box(bid: str, z0: float, z1: float) -> dict:
    return {
        "id": bid,
        "src": "prop",
        "x": 10.15,
        "z": 0.5 * (z0 + z1),
        "yaw_deg": 0.0,
        "half_w": 0.15,
        "half_d": 0.5 * (z1 - z0),
    }


for g in (0.0, 0.25, 0.5, 0.75):
    ctx_alley = make_ctx(
        boxes=[
            wall_span_box("south", -20.0, g),
            wall_span_box("north", g + 2.5, 40.0),
        ]
    )
    mid_z = round(g + 1.25, 2)
    r_alley = nav_grid.route((5.5, mid_z), (15.5, mid_z), ctx_alley)
    check(
        f"2.5 m alley at g={g}: straight 2-point route",
        r_alley,
        [(5.5, mid_z), (15.5, mid_z)],
    )
    if r_alley:
        check_close(f"2.5 m alley at g={g}: L == 10.0", poly_len(r_alley), 10.0, tol=1e-9)

    ctx_narrow = make_ctx(
        boxes=[
            wall_span_box("south", -20.0, g),
            wall_span_box("north", g + 0.5, 40.0),
        ]
    )
    res_narrow = nav_grid.route_detailed(
        (5.5, g + 0.25), (15.5, g + 0.25), ctx_narrow
    )
    check(
        f"0.5 m gap at g={g}: unpassable & exhausted",
        (res_narrow.points, res_narrow.failure),
        (None, "exhausted"),
    )


# ---------------------------------------------------------------------------
# [4] Walk bounds (square + L-shape)
# ---------------------------------------------------------------------------
print("\n[4] outer walkable world ring (walk_bounds)")
SQ_BOUNDS = ((0.0, 0.0), (30.0, 0.0), (30.0, 30.0), (0.0, 30.0))
ctx_sq = make_ctx(walk_bounds=SQ_BOUNDS)
r_sq = nav_grid.route((5.5, 5.5), (25.5, 25.5), ctx_sq)
check("square bounds: straight diagonal", r_sq, [(5.5, 5.5), (25.5, 25.5)])
if r_sq:
    check_close("square bounds: L == 28.284", poly_len(r_sq), math.hypot(20.0, 20.0), tol=1e-3)

res_out = nav_grid.route_detailed((5.5, 5.5), (31.5, 10.5), ctx_sq)
check(
    "goal outside walk_bounds (31.5, 10.5) -> no_endpoint, 0 expansions",
    (res_out.points, res_out.failure, res_out.expansions),
    (None, "no_endpoint", 0),
)
res_start_rescued = nav_grid.route_detailed((-0.5, 5.5), (25.5, 5.5), ctx_sq)
check_true(
    "start outside walk_bounds (-0.5, 5.5) rescues inward",
    res_start_rescued.points is not None and res_start_rescued.failure == "",
    repr(res_start_rescued),
)

L_BOUNDS = (
    (0.0, 0.0),
    (30.0, 0.0),
    (30.0, 10.0),
    (10.0, 10.0),
    (10.0, 30.0),
    (0.0, 30.0),
)
ctx_l = make_ctx(walk_bounds=L_BOUNDS)
r_l = nav_grid.route((25.5, 5.5), (5.5, 25.5), ctx_l)
check_true("L-shaped walk_bounds: route exists", r_l is not None, repr(r_l))
if r_l:
    L4 = poly_len(r_l)
    check_true(
        "L-shaped walk_bounds: 32.28 <= L <= 34.3",
        32.28 <= L4 <= 34.3,
        f"L={L4:.3f}",
    )
    outside_pts = [p for p in r_l if not point_in_polygon(p[0], p[1], L_BOUNDS)]
    check("L-shaped walk_bounds: every waypoint inside polygon", outside_pts, [])


# ---------------------------------------------------------------------------
# [5] inside_places vs own place R
# ---------------------------------------------------------------------------
print("\n[5] inside_places inside own exempt location R")
OWN_REGION = nav_grid.Region(
    lid="loc_r",
    points=((0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)),
    bounds=(0.0, 0.0, 20.0, 20.0),
    area_m2=400.0,
    is_area=True,
    built_floor=False,
)
LONG_POLY = ((9.9, -5.0), (10.1, -5.0), (10.1, 25.0), (9.9, 25.0))

ctx_ip_false = make_ctx(
    regions=[OWN_REGION],
    barriers=[{"id": "b_out", "inside_places": False, "polygon": LONG_POLY}],
)
r_ip_false = nav_grid.route((5.5, 10.5), (15.5, 10.5), ctx_ip_false)
check(
    "inside_places False: straight 2-point route inside R",
    r_ip_false,
    [(5.5, 10.5), (15.5, 10.5)],
)
if r_ip_false:
    check_close("inside_places False: L == 10.0", poly_len(r_ip_false), 10.0, tol=1e-9)

ctx_ip_true = make_ctx(
    regions=[OWN_REGION],
    barriers=[{"id": "b_in", "inside_places": True, "polygon": LONG_POLY}],
)
r_ip_true = nav_grid.route((5.5, 10.5), (15.5, 10.5), ctx_ip_true)
check_true("inside_places True: detour route exists", r_ip_true is not None, repr(r_ip_true))
if r_ip_true:
    L5 = poly_len(r_ip_true)
    check_true(
        "inside_places True: 30.36 <= L <= 32.4",
        30.36 <= L5 <= 32.4,
        f"L={L5:.3f}",
    )

ctx_box_in_r = make_ctx(regions=[OWN_REGION], boxes=[WALL_BOX])
r_box_in_r = nav_grid.route((5.5, 10.5), (15.5, 10.5), ctx_box_in_r)
check_true("box inside R: still blocks and forces detour", r_box_in_r is not None, repr(r_box_in_r))
if r_box_in_r:
    hits_r = [
        (a, b)
        for a, b in zip(r_box_in_r, r_box_in_r[1:])
        if wb.segment_hits_box(a[0], a[1], b[0], b[1], WALL_BOX, inflate=0.29)
    ]
    check("box inside R: no segment hits 0.29-inflated box", hits_r, [])
    L5b = poly_len(r_box_in_r)
    check_true("box inside R: 14.13 <= L <= 16.2", 14.13 <= L5b <= 16.2, f"L={L5b:.3f}")


# ---------------------------------------------------------------------------
# [6] Overlay reading in NavContext.terrain_at
# ---------------------------------------------------------------------------
print("\n[6] overlay reading in NavContext.terrain_at")
OVERLAY_CATALOG = {
    "grass": {"passable": True, "speed_factor": 1.0},
    "sand": {"passable": True, "speed_factor": 0.85},
    "barrier": {
        "passable": False,
        "speed_factor": 0.0,
        "meta": {"overlay": True},
    },
}
OVERLAY_AREAS = [
    {"id": "a_sand", "kind": "sand", "polygon": [[0, 0], [20, 0], [20, 20], [0, 20]]},
    {"id": "a_bar", "kind": "barrier", "polygon": [[8, 0], [12, 0], [12, 20], [8, 20]]},
]
ctx_ov = make_ctx(areas=OVERLAY_AREAS, catalog=OVERLAY_CATALOG)
check("ctx.terrain_at(10.5, 10.5) == (False, 0.0)", ctx_ov.terrain_at(10.5, 10.5), (False, 0.0))
check(
    "ctx._area_index.kind_at(10.5, 10.5) == 'sand'",
    ctx_ov._area_index.kind_at(10.5, 10.5),
    "sand",
)


# ---------------------------------------------------------------------------
# [7] Real context (build_nav_context + context_state pickle round-trip)
# ---------------------------------------------------------------------------
print("\n[7] real build_nav_context + worker state round-trip")
WALL_PROP = prop_store.create_prop(
    name="StoneWall", width_m=0.3, depth_m=10.0, height_m=2.0
)["id"]
prop_store.update_prop(WALL_PROP, {"blocks": True})
PLACED_WALL = wp.save_world_prop(
    {"prop_id": WALL_PROP, "x": 10.15, "z": 10.0, "yaw_deg": 0.0}
)

BAR_STROKE_POLY = mla.stroke_to_polygon([[20, 5], [20, 15]], 0.3)
BAR_AREA = terrain.save_area({
    "id": "ta_bar_db",
    "kind": "barrier",
    "polygon": BAR_STROKE_POLY,
    "z_order": 1,
    "meta": {
        "stroke": {"points": [[20, 5], [20, 15]], "width_m": 0.3, "style": "straight"}
    },
})
wb.set_walk_bounds([[0, 0], [30, 0], [30, 30], [0, 30]])

nav_grid.invalidate_nav_cache()
real_ctx = nav_grid.build_nav_context()
check("real_ctx has 1 blocker box", len(real_ctx.blocker_boxes), 1)
check("real_ctx has 1 barrier", len(real_ctx.barriers), 1)
check(
    "real_ctx barrier shape",
    set(real_ctx.barriers[0].keys()),
    {"id", "inside_places", "polygon"},
)
check("real_ctx has 4 walk_bounds points", len(real_ctx.walk_bounds or ()), 4)

state_bytes = pickle.dumps(nav_grid.context_state(real_ctx))
rebuilt_ctx = nav_grid.context_from_state(pickle.loads(state_bytes))
r_real = nav_grid.route((5.5, 10.5), (25.5, 10.5), real_ctx)
r_copy = nav_grid.route((5.5, 10.5), (25.5, 10.5), rebuilt_ctx)
check_true("real_ctx route detours past both blockers", r_real is not None and len(r_real) > 2, repr(r_real))
check("context_from_state produces identical waypoints", r_copy, r_real)

wb.set_walk_bounds(None)
real_ctx2 = nav_grid.build_nav_context()
check_true(
    "set_walk_bounds(None) builds a new NavContext with a fresh _token",
    real_ctx2 is not real_ctx and real_ctx2._token != real_ctx._token,
    f"tokens {real_ctx._token} -> {real_ctx2._token}",
)
check("new context has walk_bounds None", real_ctx2.walk_bounds, None)


# ---------------------------------------------------------------------------
# [8] Server motion gates (point_blocked, npc_home.random_point, _walk_length)
# ---------------------------------------------------------------------------
print("\n[8] server gates: point_blocked, npc_home.random_point, motion_orders._walk_length")
wb.set_walk_bounds([[0, 0], [30, 0], [30, 30], [0, 30]])
check(
    "point_blocked in box -> 'prop'",
    wb.point_blocked(10.15, 10.0, in_place=False),
    "prop",
)
check(
    "point_blocked in box inside place -> still 'prop'",
    wb.point_blocked(10.15, 10.0, in_place=True),
    "prop",
)
check(
    "point_blocked in barrier (in_place=False) -> 'barrier'",
    wb.point_blocked(20.0, 10.0, in_place=False),
    "barrier",
)
check(
    "point_blocked in barrier (in_place=True, inside_places=False) -> ''",
    wb.point_blocked(20.0, 10.0, in_place=True),
    "",
)
check(
    "point_blocked 0.25 m off barrier with radius=0.3 -> 'barrier'",
    wb.point_blocked(20.4, 10.0, in_place=False, radius=0.3),
    "barrier",
)
check(
    "point_blocked outside walk_bounds -> 'bounds'",
    wb.point_blocked(31.5, 10.5, in_place=False),
    "bounds",
)
check(
    "point_blocked clear ground -> ''",
    wb.point_blocked(5.0, 10.0, in_place=False, radius=0.3),
    "",
)

# 10 x 10 m blocking box at (15, 15) -> [10, 20] x [10, 20], enclosing a 2 m circle home.
BIG_PROP = prop_store.create_prop(
    name="BigBlock", width_m=10.0, depth_m=10.0, height_m=3.0
)["id"]
prop_store.update_prop(BIG_PROP, {"blocks": True})
BIG_PLACED = wp.save_world_prop(
    {"prop_id": BIG_PROP, "x": 15.0, "z": 15.0, "yaw_deg": 0.0}
)

home_open = npc_home.circle_home("", 15.0, 15.0, 2.0)
check(
    "npc_home.random_point inside 10x10 blocking box (open) -> None",
    npc_home.random_point(home_open, rng=random.Random(7)),
    None,
)

yard = W.add_location("Blocked Yard", "smoke yard")
yard.update(
    pos_x=15.0,
    pos_z=15.0,
    yaw_deg=0.0,
    map3d={"boundary": [[-4, -4], [4, -4], [4, 4], [-4, 4]]},
)
W.upsert_location(yard, sync_world=True)
home_own = npc_home.circle_home(yard["id"], 15.0, 15.0, 2.0)
check(
    "npc_home.random_point inside 10x10 blocking box (own place) -> None",
    npc_home.random_point(home_own, rng=random.Random(7)),
    None,
)
W.delete_location(yard["id"])

# motion_orders._walk_length + issue_walk for an open-world goal inside the box.
WALKER = "blocker_walker"
C.save_character_profile(
    WALKER,
    {"character_name": WALKER, "template": "npc-temporary", "current_location": ""},
    create_new=True,
)
C.set_character_pos(WALKER, 5.0, 15.0)
mo.boot()

start_dict = {
    "x": 5.0,
    "y": 0.0,
    "z": 15.0,
    "yaw": None,
    "room_id": "",
    "level": 0,
    "location_id": "",
}
check(
    "motion_orders._walk_length into open-world blocker box -> (None, [], 'unpassable')",
    mo._walk_length(WALKER, start_dict, 15.0, 15.0, "", None, "", 0.0),
    (None, [], "unpassable"),
)
check(
    "motion_orders.issue_walk into open-world blocker box -> (None, 'unpassable')",
    mo.issue_walk(WALKER, 15.0, 15.0),
    (None, "unpassable"),
)
order_ok, reason_ok = mo.issue_walk(WALKER, 5.0, 20.0)
check("motion_orders.issue_walk to clear open-world point -> 'ok'", reason_ok, "ok")


# ---------------------------------------------------------------------------
# [9] Endpoint rescue (nearest_free) must not jump across thin blockers
# ---------------------------------------------------------------------------
print("\n[9] nearest_free rescue stays on the endpoint's side of thin blockers")
SPAN_BARRIER_POLY = (
    (10.3, -20.0),
    (10.6, -20.0),
    (10.6, 40.0),
    (10.3, 40.0),
)
ctx_rescue_bar = make_ctx(
    barriers=[{"id": "bar_rescue", "inside_places": False, "polygon": SPAN_BARRIER_POLY}]
)

r_ee_fwd = nav_grid.route((10.8, 10.5), (20.5, 10.5), ctx_rescue_bar)
r_ee_rev = nav_grid.route((20.5, 10.5), (10.8, 10.5), ctx_rescue_bar)
check("barrier east->east route", r_ee_fwd, [(10.8, 10.5), (20.5, 10.5)])
check("barrier east<-east route", r_ee_rev, [(20.5, 10.5), (10.8, 10.5)])
if r_ee_fwd:
    check_close("barrier east->east L == 9.7", poly_len(r_ee_fwd), 9.7, tol=1e-9)

res_ew = nav_grid.route_detailed((10.8, 10.5), (0.5, 10.5), ctx_rescue_bar)
res_we_from_w = nav_grid.route_detailed((0.5, 10.5), (10.8, 10.5), ctx_rescue_bar)
check(
    "barrier east (10.8)->west (0.5) blocked (exhausted)",
    (res_ew.points, res_ew.failure),
    (None, "exhausted"),
)
check(
    "barrier west (0.5)->east (10.8) blocked (exhausted)",
    (res_we_from_w.points, res_we_from_w.failure),
    (None, "exhausted"),
)

r_ww_fwd = nav_grid.route((10.1, 10.5), (0.5, 10.5), ctx_rescue_bar)
r_ww_rev = nav_grid.route((0.5, 10.5), (10.1, 10.5), ctx_rescue_bar)
check("barrier west->west route", r_ww_fwd, [(10.1, 10.5), (0.5, 10.5)])
check("barrier west<-west route", r_ww_rev, [(0.5, 10.5), (10.1, 10.5)])
if r_ww_fwd:
    check_close("barrier west->west L == 9.6", poly_len(r_ww_fwd), 9.6, tol=1e-9)

res_we = nav_grid.route_detailed((10.1, 10.5), (20.5, 10.5), ctx_rescue_bar)
res_ew_to_w = nav_grid.route_detailed((20.5, 10.5), (10.1, 10.5), ctx_rescue_bar)
check(
    "barrier west (10.1)->east (20.5) blocked (exhausted)",
    (res_we.points, res_we.failure),
    (None, "exhausted"),
)
check(
    "barrier east (20.5)->west (10.1) blocked (exhausted)",
    (res_ew_to_w.points, res_ew_to_w.failure),
    (None, "exhausted"),
)

# Exception: start inside the barrier polygon itself is rescued without the
# side test, to the scan-order winner (9, 10).
s_in_bar = nav_grid._Search(ctx_rescue_bar, (10.45, 10.5), (0.5, 10.5))
check(
    "start inside barrier (10.45, 10.5): nearest_free -> (9, 10)",
    s_in_bar.nearest_free(nav_grid.cell_of(10.45, 10.5), (10.45, 10.5)),
    (9, 10),
)
check(
    "start inside barrier (10.45, 10.5) rescues out",
    nav_grid.route((10.45, 10.5), (0.5, 10.5), ctx_rescue_bar),
    [(10.45, 10.5), (9.5, 10.5), (0.5, 10.5)],
)

# Thin 0.1 m blocker box x in [10.3, 10.4], z in [-20, 40].
THIN_WALL_BOX = {
    "id": "thin_box",
    "src": "prop",
    "x": 10.35,
    "z": 10.0,
    "yaw_deg": 0.0,
    "half_w": 0.05,
    "half_d": 30.0,
}
ctx_rescue_box = make_ctx(boxes=[THIN_WALL_BOX])
check(
    "0.1 m box east->east route",
    nav_grid.route((10.8, 10.5), (20.5, 10.5), ctx_rescue_box),
    [(10.8, 10.5), (20.5, 10.5)],
)
check(
    "0.1 m box east<-east route",
    nav_grid.route((20.5, 10.5), (10.8, 10.5), ctx_rescue_box),
    [(20.5, 10.5), (10.8, 10.5)],
)
res_box_ew = nav_grid.route_detailed((10.8, 10.5), (0.5, 10.5), ctx_rescue_box)
res_box_we = nav_grid.route_detailed((0.5, 10.5), (10.8, 10.5), ctx_rescue_box)
check(
    "0.1 m box east (10.8)->west (0.5) blocked",
    (res_box_ew.points, res_box_ew.failure),
    (None, "exhausted"),
)
check(
    "0.1 m box west (0.5)->east (10.8) blocked",
    (res_box_we.points, res_box_we.failure),
    (None, "exhausted"),
)
r_box_ww_fwd = nav_grid.route((10.1, 10.5), (0.5, 10.5), ctx_rescue_box)
r_box_ww_rev = nav_grid.route((0.5, 10.5), (10.1, 10.5), ctx_rescue_box)
check_true(
    "0.1 m box west (10.1)<->(0.5) same-side routes exist",
    r_box_ww_fwd is not None and r_box_ww_rev is not None,
    f"fwd={r_box_ww_fwd!r}, rev={r_box_ww_rev!r}",
)
if r_box_ww_fwd:
    check_close("0.1 m box west->west L == 9.6", poly_len(r_box_ww_fwd), 9.6, tol=1e-9)
res_box_w_to_e = nav_grid.route_detailed((10.1, 10.5), (20.5, 10.5), ctx_rescue_box)
res_box_e_to_w = nav_grid.route_detailed((20.5, 10.5), (10.1, 10.5), ctx_rescue_box)
check(
    "0.1 m box west (10.1)->east (20.5) blocked",
    (res_box_w_to_e.points, res_box_w_to_e.failure),
    (None, "exhausted"),
)
check(
    "0.1 m box east (20.5)->west (10.1) blocked",
    (res_box_e_to_w.points, res_box_e_to_w.failure),
    (None, "exhausted"),
)
s_in_box = nav_grid._Search(ctx_rescue_box, (10.35, 10.5), (0.5, 10.5))
check(
    "start inside 0.1 m box (10.35, 10.5): nearest_free -> (9, 10)",
    s_in_box.nearest_free(nav_grid.cell_of(10.35, 10.5), (10.35, 10.5)),
    (9, 10),
)
check(
    "start inside 0.1 m box (10.35, 10.5) rescues out",
    nav_grid.route((10.35, 10.5), (0.5, 10.5), ctx_rescue_box),
    [(10.35, 10.5), (9.5, 10.5), (0.5, 10.5)],
)

# Fix round 2: a point in the 0.3 m margin of a thin box (outside the
# physical box) gets the side test against the PHYSICAL box.
s_box_e_margin = nav_grid._Search(ctx_rescue_box, (10.6, 10.5), (20.5, 10.5))
check(
    "0.1 m box east margin (10.6, 10.5): nearest_free -> (11, 10)",
    s_box_e_margin.nearest_free(nav_grid.cell_of(10.6, 10.5), (10.6, 10.5)),
    (11, 10),
)
s_box_w_margin = nav_grid._Search(ctx_rescue_box, (10.1, 10.5), (0.5, 10.5))
check(
    "0.1 m box west margin (10.1, 10.5): nearest_free -> (9, 10)",
    s_box_w_margin.nearest_free(nav_grid.cell_of(10.1, 10.5), (10.1, 10.5)),
    (9, 10),
)
check(
    "0.1 m box east margin (10.6)->(20.5) stays east",
    nav_grid.route((10.6, 10.5), (20.5, 10.5), ctx_rescue_box),
    [(10.6, 10.5), (11.5, 10.5), (20.5, 10.5)],
)
check(
    "0.1 m box east margin (20.5)->(10.6) stays east",
    nav_grid.route((20.5, 10.5), (10.6, 10.5), ctx_rescue_box),
    [(20.5, 10.5), (11.5, 10.5), (10.6, 10.5)],
)
for a_pt, b_pt in (((10.6, 10.5), (0.5, 10.5)), ((0.5, 10.5), (10.6, 10.5))):
    res_m = nav_grid.route_detailed(a_pt, b_pt, ctx_rescue_box)
    check(
        f"0.1 m box east margin {a_pt}->{b_pt} blocked",
        (res_m.points, res_m.failure),
        (None, "exhausted"),
    )

# Standard 0.3 m wall (physical [10.3, 10.6], grown [10.0, 10.9]).
STD_WALL_BOX = {
    "id": "std_wall",
    "src": "prop",
    "x": 10.45,
    "z": 10.0,
    "yaw_deg": 0.0,
    "half_w": 0.15,
    "half_d": 50.0,
}
ctx_std_wall = make_ctx(boxes=[STD_WALL_BOX])
s_std_e = nav_grid._Search(ctx_std_wall, (10.75, 10.5), (20.5, 10.5))
check(
    "0.3 m wall east margin (10.75, 10.5): nearest_free -> (11, 10)",
    s_std_e.nearest_free(nav_grid.cell_of(10.75, 10.5), (10.75, 10.5)),
    (11, 10),
)
s_std_w = nav_grid._Search(ctx_std_wall, (10.1, 10.5), (0.5, 10.5))
check(
    "0.3 m wall west margin (10.1, 10.5): nearest_free -> (9, 10)",
    s_std_w.nearest_free(nav_grid.cell_of(10.1, 10.5), (10.1, 10.5)),
    (9, 10),
)
r_std_fwd = nav_grid.route((10.75, 10.5), (20.5, 10.5), ctx_std_wall)
check(
    "0.3 m wall east margin (10.75)->(20.5)",
    r_std_fwd,
    [(10.75, 10.5), (11.5, 10.5), (20.5, 10.5)],
)
if r_std_fwd:
    check_close("0.3 m wall east->east L == 9.75", poly_len(r_std_fwd), 9.75, tol=1e-9)
check(
    "0.3 m wall east margin (20.5)->(10.75)",
    nav_grid.route((20.5, 10.5), (10.75, 10.5), ctx_std_wall),
    [(20.5, 10.5), (11.5, 10.5), (10.75, 10.5)],
)
for a_pt, b_pt in (((10.75, 10.5), (5.5, 10.5)), ((5.5, 10.5), (10.75, 10.5))):
    res_m = nav_grid.route_detailed(a_pt, b_pt, ctx_std_wall)
    check(
        f"0.3 m wall {a_pt}->{b_pt} blocked",
        (res_m.points, res_m.failure),
        (None, "exhausted"),
    )

# Finite 0.3 m wall z in [5, 15]: the same-side route stays east.
FINITE_WALL_BOX = dict(STD_WALL_BOX, id="finite_wall", half_d=5.0)
ctx_finite_wall = make_ctx(boxes=[FINITE_WALL_BOX])
r_fin = nav_grid.route((10.75, 10.5), (20.5, 10.5), ctx_finite_wall)
check(
    "finite 0.3 m wall east margin (10.75)->(20.5) stays east",
    r_fin,
    [(10.75, 10.5), (11.5, 10.5), (20.5, 10.5)],
)
if r_fin:
    check_true(
        "finite wall route: every point x >= 10.6, no segment hits the box",
        all(p[0] >= 10.6 for p in r_fin)
        and not any(
            wb.segment_hits_box(a[0], a[1], b[0], b[1], FINITE_WALL_BOX)
            for a, b in zip(r_fin, r_fin[1:])
        ),
        repr(r_fin),
    )

# Own free cell whose centre lies across a diagonal ribbon (x + z in [20.15, 20.55]).
DIAG_RIBBON_POLY = ((-10.0, 30.15), (30.0, -9.85), (30.0, -9.45), (-10.0, 30.55))
ctx_diag_rib = make_ctx(
    barriers=[{"id": "diag_rib", "inside_places": False, "polygon": DIAG_RIBBON_POLY}]
)
s_rib = nav_grid._Search(ctx_diag_rib, (10.02, 10.02), (0.5, 0.5))
check("diagonal ribbon: own cell (10, 10) is free", s_rib.blocked((10, 10)), False)
check("diagonal ribbon: (9, 10) blocked", s_rib.blocked((9, 10)), True)
check(
    "diagonal ribbon: nearest_free((10, 10), (10.02, 10.02)) -> (9, 9)",
    s_rib.nearest_free((10, 10), (10.02, 10.02)),
    (9, 9),
)
check(
    "diagonal ribbon: without point the own free cell stays",
    s_rib.nearest_free((10, 10)),
    (10, 10),
)

# Goal sitting right ON the walk_bounds rim (30.0, 5.5) is allowed and rescues inward.
r_rim_goal = nav_grid.route((5.5, 5.5), (30.0, 5.5), ctx_sq)
check_true(
    "goal on walk_bounds rim (30.0, 5.5) is allowed and routed",
    r_rim_goal is not None and r_rim_goal[-1] == (30.0, 5.5),
    repr(r_rim_goal),
)


# ---------------------------------------------------------------------------
# [10] Performance & exactness on a 240-vertex diagonal fence
# ---------------------------------------------------------------------------
print("\n[10] 240-vertex diagonal fence: edge bucketing vs naive reference")
INV_SQRT2 = 1.0 / math.sqrt(2.0)
side_a = []
side_b = []
for k in range(120):
    base = 12.0 + 96.0 * (k / 119.0)
    wobble = 0.15 * math.sin(0.7 * k)
    off_a = wobble - 0.2
    off_b = wobble + 0.2
    side_a.append((round(base - off_a * INV_SQRT2, 3), round(base + off_a * INV_SQRT2, 3)))
    side_b.append((round(base - off_b * INV_SQRT2, 3), round(base + off_b * INV_SQRT2, 3)))
DIAG_FENCE_POLY = tuple(side_a + list(reversed(side_b)))
check("diagonal fence vertex count == 240", len(DIAG_FENCE_POLY), 240)

ctx_fence = make_ctx(
    barriers=[{"id": "diag_240", "inside_places": False, "polygon": DIAG_FENCE_POLY}]
)
FENCE_START = (15.5, 95.5)
FENCE_GOAL = (95.5, 15.5)

t0_fast = time.perf_counter()
res_fast = nav_grid.route_detailed(FENCE_START, FENCE_GOAL, ctx_fence)
dt_fast = time.perf_counter() - t0_fast
print(f"  indexed 240-vertex fence search: {dt_fast:.3f} s ({res_fast.expansions} expansions)")


def naive_fence_route(start_pt, goal_pt, poly):
    """Unindexed reference route_detailed testing all 240 edges per query."""
    ctx_plain = make_ctx()
    s = nav_grid._Search(ctx_plain, start_pt, goal_pt)
    rad = nav_grid.AGENT_RADIUS_M + 1e-12

    def orig_in_bounds(cell):
        return s.min_i <= cell[0] <= s.max_i and s.min_j <= cell[1] <= s.max_j

    def naive_blocked(cell):
        hit = s._blocked.get(cell)
        if hit is None:
            if not orig_in_bounds(cell):
                hit = True
            else:
                px, pz = nav_grid.cell_centre(cell)
                hit = polygon_distance(px, pz, poly) <= rad
            s._blocked[cell] = hit
        return hit

    def naive_seg_blocked(a, b):
        if not segment_hits_polygon(a[0], a[1], b[0], b[1], poly):
            return False
        dist = math.hypot(b[0] - a[0], b[1] - a[1])
        steps = max(1, int(math.ceil(dist / nav_grid.BARRIER_STEP_M)))
        for k_step in range(steps + 1):
            t = k_step / steps
            px = a[0] + (b[0] - a[0]) * t
            pz = a[1] + (b[1] - a[1]) * t
            if point_in_polygon(px, pz, poly):
                return True
        return False

    class _AlwaysNearIndex:
        has_any = True

        @staticmethod
        def has_candidates_near(*_args):
            return True

    s.blocked = naive_blocked
    s.segment_blocked = naive_seg_blocked
    ctx_plain._blocker_index = _AlwaysNearIndex()

    s_cell = s.nearest_free(nav_grid.cell_of(*start_pt))
    g_cell = s.nearest_free(nav_grid.cell_of(*goal_pt))
    cells = nav_grid._astar(s, s_cell, g_cell)
    pts = nav_grid._dedupe([start_pt] + [nav_grid.cell_centre(c) for c in cells] + [goal_pt])
    pts = nav_grid._dedupe(nav_grid._smooth(s, pts))
    return [(round(x, 2), round(z, 2)) for x, z in pts], s.expansions


t0_naive = time.perf_counter()
naive_pts, naive_exp = naive_fence_route(FENCE_START, FENCE_GOAL, DIAG_FENCE_POLY)
dt_naive = time.perf_counter() - t0_naive
print(f"  naive 240-vertex fence search:   {dt_naive:.3f} s ({naive_exp} expansions)")

check_true("240-vertex fence route exists", res_fast.points is not None, repr(res_fast))
check("240-vertex fence waypoints == naive reference", res_fast.points, naive_pts)
check("240-vertex fence expansions == naive reference", res_fast.expansions, naive_exp)
if res_fast.points:
    Lf = poly_len(res_fast.points)
    check_true(
        "240-vertex fence 167.1 <= L <= 172.0",
        167.1 <= Lf <= 172.0,
        f"L={Lf:.3f}",
    )
check_true(
    "240-vertex fence runtime < 3.0 s (target < 1.0 s)",
    dt_fast < 3.0,
    f"dt_fast={dt_fast:.3f} s",
)
check(
    "off-diagonal bucket near (15.5, 95.5) has no barrier candidates",
    ctx_fence.blocker_index().has_candidates_near(14.5, 94.5, 16.5, 96.5),
    False,
)

# Same edge-only bucketing rule for a long diagonal walk_bounds edge:
DIAG_WB = tuple(
    [(0.0, 0.0), (120.0, 0.0)]
    + [
        (
            round(120.0 - 120.0 * (k / 198.0), 3),
            round(120.0 * (k / 198.0) + 0.1 * math.sin(0.5 * k), 3),
        )
        for k in range(1, 199)
    ]
    + [(0.0, 120.0)]
)
check("diagonal walk_bounds vertex count >= 200", len(DIAG_WB) >= 200, True)
ctx_diag_wb = make_ctx(walk_bounds=DIAG_WB)
check(
    "walk_bounds interior bucket (10, 10) far from diagonal has no edge candidates",
    ctx_diag_wb.blocker_index().has_candidates_near(9.5, 9.5, 11.5, 11.5),
    False,
)
check(
    "walk_bounds point (10, 10) inside triangle",
    ctx_diag_wb.blocker_index().outside_walk_bounds(10.0, 10.0, rim_ok=False),
    False,
)
check(
    "walk_bounds point (100, 100) outside triangle",
    ctx_diag_wb.blocker_index().outside_walk_bounds(100.0, 100.0, rim_ok=True),
    True,
)

# Exactness of the bucketed shape queries against the plain primitives over
# ALL edges: point_in_polygon, polygon_distance <= 0.3 and segment_hits_polygon,
# on a 0.25 m lattice around the fence / ring and on 1 m lattice steps.
fence_shape = ctx_fence.blocker_index()._barriers[0][1]
wb_shape = ctx_diag_wb.blocker_index()._wb_shape
diff_fence = []
diff_wb = []
for ix in range(0, 481):
    for iz in range(0, 481):
        x, z = ix * 0.25, iz * 0.25
        if abs(x - z) > 3.0 and (ix % 8 or iz % 8):
            # Outside the band only the 2 m lattice (keeps the smoke fast).
            if ix % 2 == 0 and iz % 2 == 0:
                if wb_shape.contains(x, z) != point_in_polygon(x, z, DIAG_WB):
                    diff_wb.append(("in", x, z))
            continue
        if fence_shape.contains(x, z) != point_in_polygon(x, z, DIAG_FENCE_POLY):
            diff_fence.append(("in", x, z))
        if fence_shape.near(x, z, nav_grid.AGENT_RADIUS_M + 1e-12) != (
            polygon_distance(x, z, DIAG_FENCE_POLY) <= nav_grid.AGENT_RADIUS_M + 1e-12
        ):
            diff_fence.append(("near", x, z))
        if ix % 2 == 0 and iz % 2 == 0:
            if wb_shape.contains(x, z) != point_in_polygon(x, z, DIAG_WB):
                diff_wb.append(("in", x, z))
for ix in range(0, 120):
    for iz in range(0, 120):
        ax, az = ix + 0.5, iz + 0.5
        for bx, bz in ((ax + 1.0, az), (ax, az + 1.0), (ax + 1.0, az + 1.0), (ax + 1.0, az - 1.0)):
            if fence_shape.segment_touches(ax, az, bx, bz) != segment_hits_polygon(
                ax, az, bx, bz, DIAG_FENCE_POLY
            ):
                diff_fence.append(("seg", ax, az, bx, bz))
check("fence shape == plain primitives on lattice (contains/near/segment)", diff_fence[:5], [])
check("walk_bounds shape contains == point_in_polygon on lattice", diff_wb[:5], [])

print(f"\n{CHECKED} checks, {len(FAILURES)} failed")
if FAILURES:
    for f in FAILURES:
        print(f"  - {f}")
    sys.exit(1)
print("smoke_nav_blockers: OK")
