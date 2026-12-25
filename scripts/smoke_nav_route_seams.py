#!/usr/bin/env python3
"""Smoke run for the seams an out-of-process route search needs (plan
"route worker", Task 1): ``route_detailed`` with its failure reason, the leg
signature, the context state round trip, the heightfield tile inputs that can
be handed over, the context token + heightfield generation, and the public
``refit_pool.watch_parent``.

Usage:
    cd <repo> && PYTHONPATH=$PWD .venv/bin/python scripts/smoke_nav_route_seams.py

Runs against a THROWAWAY storage directory (``paths.init`` before any world
import) — never touches a real world.

Grid rules the numbers below are derived from by hand (``nav_grid``):
NAV_CELL_M = 1.0, cell i covers [i, i+1), its centre is i + 0.5. Area edges sit
on INTEGER metres, cell centres on HALF metres, so no centre ever lies on an edge.
The search box is the data box (every area vertex + every boundary point) ∪
both endpoints, grown by BOUNDS_MARGIN_M = 10 m; a cell outside it is blocked.
The default ground of the temp world is walkable grass (smoke_nav_grid [1]).

[S1] Island. deep_water [100,140] x [-20,20] (z_order 0), a grass island
     [116,124] x [-4,4] on top (z_order 1); start (0,0), goal (120,0).
     Box = x [0-10, 150] = [-10, 150], z [-20-10, 20+10] = [-30, 30]
     -> i cell_of(-10) = -10 .. cell_of(150) = 150 (161 columns),
        j -30 .. 30 (61 rows) = 161 * 61 = 9821 cells.
     Water: centres inside (100,140) -> i 100..139 (40), inside (-20,20) ->
     j -20..19 (40) = 1600 cells. Island: centres 116.5..123.5 -> i 116..123,
     centres -3.5..3.5 -> j -4..3 = 64 cells, all INSIDE the water rectangle,
     ringed by >= 16 water cells, so unreachable from the start: blocked water
     1600 - 64 = 1536, unreachable island 64. Reachable = 9821 - 1600 = 8221
     (assumes the shore slope of the carved lake bed stays below 40 degrees, so
     ``too_steep`` seals no grass cell).
     The goal cell (120,0) is centred on (120.5, 0.5) — island grass, so both
     endpoints are free and A* closes every reachable cell before the open
     set runs dry:
       route_detailed -> RouteResult(None, 8221, "exhausted", ""), route -> None.
       max_expansions=500 -> (None, 500, "expansions", "...expansion budget 500...").
       max_seconds=0 -> (None, 64, "seconds", "...time budget 0 s...") — the
       first budget check is at NAV_YIELD_EVERY = 64 (smoke_nav_budget).
       log_give_up=False: the same result, no warning line.
[S1b] Lake. Goal (120,12): cell (120,12), centre (120.5, 12.5). The rescue
     radius of 4 cells covers centres x 116.5..124.5, z 8.5..16.5 — the island
     ends at z 4, so all of it is water -> (None, 0, "no_endpoint", "").
[S1c] Success. (0,0) -> (20,0): free straight line, smoothing collapses it
     -> points [(0.0,0.0), (20.0,0.0)], failure "". For every pair of
     [S1]-[S1c]: route(...) == route_detailed(...).points.
[S2] Leg signature (goal (120,0), cell (120,0)). (0.2,0.2) and (0.8,0.8): both
     cell (0,0); box minimum x = min(start, 100) - 10 = -9.8 resp. -9.2
     -> cell_of -10 in both -> SAME signature. (-0.2,0.2): cell (-1,0)
     -> different. (-10.5,0): cell (-11,0), box minimum -20.5 -> cell -21
     instead of -10 -> different (box). Barn: square outline 10 m around
     (60.5, 40) -> world x [55.5, 65.5], z [35, 45]. Starts (55.4, 40.1) and
     (55.6, 40.1) both lie in cell (55, 40); box minimum x = min(55.4 | 55.6,
     55.5, 100) - 10 = 45.4 | 45.5 -> cell 45 in both; the second start lies
     IN the barn -> exempt set {} vs {barn} -> DIFFERENT (rounding the ends
     to their cells is not enough).
[S3] Context round trip: context_state has no key starting with "_", it
     pickles, context_from_state(state) routes every pair of [S1]-[S2]
     exactly like the original, and keeps ``sig``.
[S4] Heights without a database. A height area as in smoke_nav_grid [13]
     ("steep", 5 m, falloff 4 m, [2000,2040] x [0,40], far from the island).
     A second area "seam" (4 m, falloff 2 m, [2040,60] x [2056,76]) straddles
     the tile seam x = 2048 (TILE_M = 256, 2048 = 8 * 256): the point
     (2048, 68) is 8 m from every edge >= falloff -> exactly 4.0 m, read on a
     tile border at a height that is not 0.
     Six heights (centre 5 m, flank, rim, outside 0 m, the tile seam z = 0,
     the seam point 4 m) are read and the tile inputs taken. Then
     get_connection / transaction are replaced by a raiser in EVERY loaded
     module that bound them (app.core.db and the readers that did
     "from app.core.db import get_connection, transaction":
     app.models.heightfield, app.models.terrain, app.core.terrain_types, ...).
     Counter-probe: invalidate_cache() WITHOUT a hand-over, then world_height
     must hit the raiser — otherwise "no call" below would prove nothing.
     Then the inputs are adopted: the same six heights EXACTLY (==), and the
     raiser never called. A route past the hill with ctx and with
     context_from_state(context_state(ctx)) after the adoption is identical.
[S5] refit_pool.watch_parent exists, refit_pool._watch_parent does not.
[S6] Token + generation. Two builds in a row are the same object with an int
     token and _hf_generation == heightfield.generation(). After
     invalidate_nav_cache the rebuild has a new token, the same sig. After
     heightfield.invalidate_cache (generation + 1 exactly) the next build is a
     NEW object (a cache hit needs the same generation), new token,
     _hf_generation = g + 1, same sig; a further build returns that same
     object again (no rebuild on every call). dataclasses.replace drops both to None,
     context_state carries neither. Routes on c4 equal routes on c1.
"""

import dataclasses
import logging
import os
import pickle
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STORAGE = Path(tempfile.mkdtemp(prefix="nav-seams-smoke-"))
CLIPS = tempfile.mkdtemp(prefix="nav-seams-clips-")
os.environ["ANIMATION_CLIPS_DIR"] = CLIPS

from app.core import paths  # noqa: E402
paths.init(STORAGE)
from app.core import db  # noqa: E402
db.init_schema()

from app.core import heightfield, nav_grid, refit_pool  # noqa: E402
from app.models import terrain  # noqa: E402
from app.models.world import (  # noqa: E402
    _load_world_data, upsert_locations, add_location,
    update_location_position)

FAILURES = []
CHECKED = 0


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'ok' if ok else 'FAIL'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def check_true(label, cond, detail=""):
    global CHECKED
    CHECKED += 1
    ok = bool(cond)
    print(f"  {'ok' if ok else 'FAIL'} {label}" + (f": {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


class _Cap(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


CAP = _Cap()
logging.getLogger(nav_grid.__name__).addHandler(CAP)


def set_boundary(location_id, points):
    data = _load_world_data()
    for loc in data.get("locations", []):
        if loc.get("id") == location_id:
            map3d = dict(loc.get("map3d") or {})
            map3d["boundary"] = points
            loc["map3d"] = map3d
    upsert_locations(data["locations"], sync_world=True)


def try_call(label, fn):
    """Run ``fn``; a missing name is a FAIL, not a crash, so the RED run lists
    every missing seam."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 — reported as the failure
        check_true(f"{label} runs", False, f"{type(exc).__name__}: {exc}")
        return None


# ── [S1] island ─────────────────────────────────────────────────────────
print("[S1] an island in a lake: the search runs dry")
terrain.save_area({"kind": "deep_water",
                   "polygon": [[100, -20], [140, -20], [140, 20], [100, 20]],
                   "z_order": 0})
terrain.save_area({"kind": "grass",
                   "polygon": [[116, -4], [124, -4], [124, 4], [116, 4]],
                   "z_order": 1})
nav_grid.invalidate_nav_cache()
ctx_s1 = nav_grid.build_nav_context()
check("the lake carves a relief", ctx_s1.has_relief, True)
check("goal cell", nav_grid.cell_of(120, 0), (120, 0))
res = try_call("route_detailed island", lambda: nav_grid.route_detailed((0, 0), (120, 0)))
if res is not None:
    check("island: RouteResult", tuple(res), (None, 8221, "exhausted", ""))
    check("island: it is a RouteResult", type(res).__name__, "RouteResult")
check("island: route is None", nav_grid.route((0, 0), (120, 0)), None)

CAP.lines.clear()
res = try_call("route_detailed budget 500", lambda: nav_grid.route_detailed(
    (0, 0), (120, 0), max_expansions=500))
if res is not None:
    check("budget 500: points/expansions/failure",
          (res.points, res.expansions, res.failure), (None, 500, "expansions"))
    check_true("budget 500: detail names the budget",
               "expansion budget 500" in res.detail, res.detail)
    check("budget 500: one warning line", len(CAP.lines), 1)
    check("budget 500: the detail IS the warning text", CAP.lines[:1], [res.detail])
CAP.lines.clear()
res = try_call("route_detailed budget 500 quiet", lambda: nav_grid.route_detailed(
    (0, 0), (120, 0), max_expansions=500, log_give_up=False))
if res is not None:
    check("quiet: same failure", (res.points, res.expansions, res.failure),
          (None, 500, "expansions"))
    check_true("quiet: same detail text", "expansion budget 500" in res.detail,
               res.detail)
    check("quiet: no warning line", CAP.lines, [])
res = try_call("route_detailed seconds 0", lambda: nav_grid.route_detailed(
    (0, 0), (120, 0), max_seconds=0))
if res is not None:
    check("time 0 s: points/expansions/failure",
          (res.points, res.expansions, res.failure), (None, 64, "seconds"))
    check_true("time 0 s: detail names it", "time budget 0 s" in res.detail,
               res.detail)

print("[S1b] a goal out in the lake: no endpoint")
res = try_call("route_detailed lake", lambda: nav_grid.route_detailed((0, 0), (120, 12)))
if res is not None:
    check("lake: RouteResult", tuple(res), (None, 0, "no_endpoint", ""))

print("[S1c] success, and route == route_detailed().points")
res = try_call("route_detailed straight", lambda: nav_grid.route_detailed((0, 0), (20, 0)))
if res is not None:
    check("straight: points", res.points, [(0.0, 0.0), (20.0, 0.0)])
    check("straight: failure", res.failure, "")
    check("straight: detail", res.detail, "")
S1_PAIRS = [((0, 0), (120, 0)), ((0, 0), (120, 12)), ((0, 0), (20, 0))]
for a, b in S1_PAIRS:
    res = try_call(f"route_detailed {a}->{b}", lambda: nav_grid.route_detailed(a, b))
    if res is not None:
        check(f"route == route_detailed().points {a}->{b}",
              nav_grid.route(a, b), res.points)
check("DETERMINISTIC_FAILURES", getattr(nav_grid, "DETERMINISTIC_FAILURES", None),
      frozenset({"no_endpoint", "exhausted", "expansions"}))
check("finite_point is public", hasattr(nav_grid, "finite_point"), True)
check("_finite_point is gone", hasattr(nav_grid, "_finite_point"), False)

# ── [S2] leg signature ──────────────────────────────────────────────────
print("[S2] the leg signature")
ctx = nav_grid.build_nav_context()


def sig(start, goal=(120.0, 0.0)):
    return try_call(f"leg_signature {start}",
                    lambda: nav_grid.leg_signature(ctx, start, goal))


s_a = sig((0.2, 0.2))
s_b = sig((0.8, 0.8))
check("(0.2,0.2): start cell, goal cell, box min i",
      s_a and (s_a[0], s_a[1], s_a[3][0]), ((0, 0), (120, 0), -10))
check("(0.2,0.2) and (0.8,0.8): the same signature", s_a is not None and s_a == s_b, True)
s_c = sig((-0.2, 0.2))
check("(-0.2,0.2): cell (-1,0)", s_c and s_c[0], (-1, 0))
check("(-0.2,0.2): a different signature", s_c is not None and s_c != s_a, True)
s_d = sig((-10.5, 0.0))
check("(-10.5,0): cell (-11,0)", s_d and s_d[0], (-11, 0))
check("(-10.5,0): box minimum cell -21", s_d and s_d[3][0], -21)
check("(-10.5,0): a different signature", s_d is not None and s_d != s_a, True)

barn = add_location(name="Seams Barn", description="nav seams smoke")
BARN_ID = barn["id"]
update_location_position(BARN_ID, 60.5, 40.0)
set_boundary(BARN_ID, [[-5, -5], [5, -5], [5, 5], [-5, 5]])
ctx = nav_grid.build_nav_context()
check("the barn is a region", [r.lid for r in ctx.regions], [BARN_ID])
s_out = sig((55.4, 40.1))
s_in = sig((55.6, 40.1))
check("barn starts: the same cell (55,40)", s_out and s_in and (s_out[0], s_in[0]),
      ((55, 40), (55, 40)))
check("barn starts: the same box, min i 45",
      s_out is not None and s_in is not None and s_out[3] == s_in[3]
      and s_out[3][0] == 45, True)
check("outside the barn: no exemption", s_out and s_out[2], frozenset())
check("inside the barn: the barn is exempt", s_in and s_in[2], frozenset({BARN_ID}))
check("barn starts: DIFFERENT signatures", s_out is not None and s_out != s_in, True)
search = nav_grid._Search(ctx, (55.6, 40.1), (120.0, 0.0))
check("_Search agrees on exemption and box", s_in and (s_in[2], s_in[3]),
      (frozenset(search.exempt), (search.min_i, search.min_j, search.max_i, search.max_j)))

# ── [S3] context round trip ─────────────────────────────────────────────
print("[S3] the context state round trip")
ALL_PAIRS = S1_PAIRS + [((0.2, 0.2), (120, 0)), ((0.8, 0.8), (120, 0)),
                        ((-0.2, 0.2), (120, 0)), ((-10.5, 0), (120, 0)),
                        ((55.4, 40.1), (120, 0)), ((55.6, 40.1), (120, 0)),
                        ((40, 40), (80, 40))]
state = try_call("context_state", lambda: nav_grid.context_state(ctx))
if state is not None:
    check("no private key", [k for k in state if k.startswith("_")], [])
    check("the public fields, all of them", sorted(state),
          sorted(f.name for f in dataclasses.fields(nav_grid.NavContext)
                 if not f.name.startswith("_")))
    state2 = pickle.loads(pickle.dumps(state))
    ctx2 = nav_grid.context_from_state(state2)
    check("the sig survives", ctx2.sig, ctx.sig)
    for a, b in ALL_PAIRS:
        check(f"route {a}->{b} on the copy", nav_grid.route(a, b, ctx2),
              nav_grid.route(a, b, ctx))

# ── [S4] heights without a database ─────────────────────────────────────
print("[S4] heights from handed-over tile inputs")
from app.models import heightfield as height_store  # noqa: E402

height_store.save_height_area(
    {"id": "steep", "height_m": 5.0, "falloff_m": 4.0,
     "polygon": [[2000, 0], [2040, 0], [2040, 40], [2000, 40]]})
height_store.save_height_area(
    {"id": "seam", "height_m": 4.0, "falloff_m": 2.0,
     "polygon": [[2040, 60], [2056, 60], [2056, 76], [2040, 76]]})
POINTS = [(2020.0, 20.0), (2002.0, 21.0), (2000.0, 20.0), (1990.0, 20.0),
          (2020.0, 0.0), (2048.0, 68.0)]
before = [heightfield.world_height(x, z) for x, z in POINTS]
check_true("the centre stands 5 m high, outside is flat",
           before[0] == 5.0 and before[3] == 0.0, f"{before}")
check("(2020, 0) lies on a tile seam",
      (heightfield.tile_key(2020.0, 0.0)[1], heightfield.tile_key(2020.0, -0.01)[1]),
      (0, -1))
check("(2048, 68) lies on a tile seam",
      (heightfield.tile_key(2048.0, 68.0)[0], heightfield.tile_key(2047.99, 68.0)[0]),
      (8, 7))
check("the seam point stands exactly 4 m high", before[5], 4.0)
hill_ctx = nav_grid.build_nav_context()
check("the hill context has relief", hill_ctx.has_relief, True)
hill_route = nav_grid.route((1960, 20), (2060, 20), hill_ctx)
check_true("a route past the hill exists", hill_route is not None, f"{hill_route}")
hill_state = try_call("context_state hill", lambda: nav_grid.context_state(hill_ctx))
data = try_call("tile_inputs", lambda: heightfield.tile_inputs())
if data is not None and hill_state is not None:
    heightfield.invalidate_cache()
    db_calls = []

    def _raiser(*_a, **_k):
        db_calls.append(1)
        raise RuntimeError("no database here")

    # The readers bound the names at import time ("from app.core.db import
    # get_connection, transaction"), so replacing them on app.core.db alone
    # never reaches them: replace every bound copy of the real functions.
    real_conn, real_tx = db.get_connection, db.transaction
    patched = []
    for mod in list(sys.modules.values()):
        for name, real in (("get_connection", real_conn), ("transaction", real_tx)):
            if getattr(mod, name, None) is real:
                setattr(mod, name, _raiser)
                patched.append((mod, name, real))
    patched_names = {m.__name__ for m, _n, _r in patched}
    check_true("the raiser sits in the readers",
               {"app.core.db", "app.models.heightfield", "app.models.terrain",
                "app.core.terrain_types"} <= patched_names,
               f"{sorted(patched_names)}")
    try:
        # Counter-probe: without a hand-over the heights come from the DB.
        heightfield.invalidate_cache()
        try:
            heightfield.world_height(*POINTS[0])
            probe = "no error"
        except RuntimeError as exc:
            probe = str(exc)
        check("counter-probe: no hand-over -> the raiser is hit",
              (probe, len(db_calls) > 0), ("no database here", True))
        db_calls.clear()
        gen_before = heightfield.generation()
        try_call("adopt_tile_inputs", lambda: heightfield.adopt_tile_inputs(data))
        check("adopt bumps the generation by one", heightfield.generation(), gen_before + 1)
        after = try_call("world_height after adopt",
                         lambda: [heightfield.world_height(x, z) for x, z in POINTS])
        check("the six heights, exactly", after, before)
        ctx_copy = nav_grid.context_from_state(pickle.loads(pickle.dumps(hill_state)))
        copy_route = try_call("route on the adopted copy",
                              lambda: nav_grid.route((1960, 20), (2060, 20), ctx_copy))
        check("the hill route on the copy", copy_route, hill_route)
        check("no database call", db_calls, [])
    finally:
        for mod, name, real in patched:
            setattr(mod, name, real)

# ── [S5] refit_pool ─────────────────────────────────────────────────────
print("[S5] refit_pool.watch_parent is public")
check("watch_parent exists", callable(getattr(refit_pool, "watch_parent", None)), True)
check("_watch_parent is gone", hasattr(refit_pool, "_watch_parent"), False)

# ── [S6] token + heightfield generation ─────────────────────────────────
print("[S6] the context token and the heightfield generation")
nav_grid.invalidate_nav_cache()
c1 = nav_grid.build_nav_context()
c2 = nav_grid.build_nav_context()
check("two builds: the same object", c1 is c2, True)
check("the token is an int", type(getattr(c1, "_token", None)).__name__, "int")
g = try_call("generation", lambda: heightfield.generation())
check("_hf_generation is the current one", getattr(c1, "_hf_generation", "missing"), g)
nav_grid.invalidate_nav_cache()
c3 = nav_grid.build_nav_context()
check("after invalidate_nav_cache: a new object", c3 is not c1, True)
check("...a new token", getattr(c3, "_token", None) is not None
      and getattr(c3, "_token", None) != getattr(c1, "_token", None), True)
check("...the same sig", c3.sig, c1.sig)
heightfield.invalidate_cache()
check("invalidate_cache bumps the generation by exactly 1",
      try_call("generation", lambda: heightfield.generation()),
      "no generation()" if g is None else g + 1)
c4 = nav_grid.build_nav_context()
check("a new generation: a new object", c4 is not c3, True)
check("...a new token", getattr(c4, "_token", None) is not None
      and getattr(c4, "_token", None) != getattr(c3, "_token", None), True)
check("...its generation", getattr(c4, "_hf_generation", "missing"),
      "no generation()" if g is None else g + 1)
check("...the same sig", c4.sig, c3.sig)
check("a further build: c4 again", nav_grid.build_nav_context() is c4, True)
c5 = dataclasses.replace(c4, openings=())
check("replace drops the token", getattr(c5, "_token", "missing"), None)
check("replace drops the generation", getattr(c5, "_hf_generation", "missing"), None)
st4 = try_call("context_state c4", lambda: nav_grid.context_state(c4))
if st4 is not None:
    check("the state carries neither", ("_token" in st4, "_hf_generation" in st4),
          (False, False))
for a, b in [((0, 0), (20, 0))] + ALL_PAIRS[3:]:
    check(f"route {a}->{b}: c4 == c1", nav_grid.route(a, b, c4),
          nav_grid.route(a, b, c1))

shutil.rmtree(STORAGE, ignore_errors=True)
shutil.rmtree(CLIPS, ignore_errors=True)

print()
if FAILURES:
    print(f"FAILED — {len(FAILURES)} of {CHECKED} checks:")
    for f in FAILURES:
        print(f"  - {f}")
    sys.exit(1)
print(f"OK — {CHECKED} checks passed")
