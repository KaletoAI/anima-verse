#!/usr/bin/env python3
"""Smoke run for the negative memo of the route worker and the request class
of each route caller (plan "route worker", Task 3).

Usage:
    cd <repo> && PYTHONPATH=$PWD .venv/bin/python scripts/smoke_route_negative_memo.py

Runs against a THROWAWAY storage directory (``paths.init`` before any world
import) and WITHOUT ``route_worker.enable()``: every search runs in-process,
and the memo sits in front of both ways (decision 7), so it is tested here.
Searches are counted by a spy on ``nav_grid.route_detailed`` (the module
attribute; ``route_worker._in_process`` and ``nav_grid.route`` both reach the
search through it), the original is put back in a ``finally``.

The world is the island of smoke_nav_route_seams [S1], derived there by hand:
deep_water [100,140] x [-20,20] (z_order 0), a grass island [116,124] x
[-4,4] on top (z_order 1). NAV_CELL_M = 1.0, cell i covers [i, i+1), its
centre is i + 0.5; the rescue radius is 4 cells (4 m).
  (0,0) -> (120,0): the goal cell (120,0) is island grass ringed by water ->
     "exhausted" (8221 cells closed) — a deterministic failure.
  (0,0) -> (120,12): cell (120,12), rescue centres x 116.5..124.5, z 8.5..16.5
     — all water (the island ends at z 4) -> "no_endpoint" — deterministic.
  (0,0) -> (20,0): a free straight line -> a route.

[M1] travel_engine._bake_route((0,0), (120,0), None) twice: both
     (None, speed). Without a location the stops are [start, goal], ONE leg;
     the first build searches it (1 search), the second build's own leg memo
     is a fresh dict, so the call reaches route_worker and hits the negative
     memo: 1 search in total, stats memo_hits 1.
[M2] route_worker.route((0,0), (120,12)) twice: 1 search (no_endpoint is
     deterministic, the second call is a memo hit).
[M3] memo_clear(); (0,0) -> (120,0) with max_seconds=0 twice: 2 searches
     ("seconds" depends on the machine and is never remembered).
[M4] max_expansions=500 twice -> 1 search ("expansions" is deterministic for
     the same limit); max_expansions=600 -> +1 (the limit is in the key);
     the default (None, i.e. NAV_MAX_EXPANSIONS = 12 000 000) -> +1, answer
     "exhausted". The key holds the RESOLVED limit: the default request's
     entry is keyed 12 000 000, never None.
[M12] dataclasses.replace(build_nav_context(), openings=()) carries no token
     (smoke_nav_route_seams [S6]): (0,0) -> (120,0) twice -> 2 searches
     (no token, never the memo, decision 4). Then the real context: 1 search,
     again 0 (hit), memo_size() 1; invalidate_nav_cache() -> memo_size() 0,
     and the same leg searches again (+1).
[M6] NEG_MEMO_MAX = 2, memo_clear(). Three failed legs, goals (120,12),
     (120,-12), (130,12): (120,-12) -> cell (120,-12), rescue centres x
     116.5..124.5, z -15.5..-7.5 (island ends at z -4) — water; (130,12) ->
     cell (130,12), centres x 126.5..134.5, z 8.5..16.5 — water. All
     "no_endpoint" -> 3 searches; the memo holds [2nd, 3rd] (the 1st was
     evicted). The 1st again -> +1 (and evicts the 2nd: [3rd, 1st]); the 3rd
     again -> +0.
[M7] A hand-built context (the CTX pattern of smoke_nav_budget, cut down to
     its lake: grass [0,40]^2, deep_water [10,30]^2 on top, a grass island
     [14,18]^2 on top of that; no regions, no relief, world_tiles False, no
     token). (2,2) -> (16,16): the goal cell (16,16) is centred on (16.5,16.5)
     — island grass, the island cells (centres 14.5..17.5 on both axes) are
     ringed by water cells, so the search runs dry. Twice -> 2 searches.
[M10] The spy answers RouteResult(None, 0, f, "") without searching, twice
     for each f in "timeout", "crashed", "queue_timeout", "unavailable" ->
     2 calls each (none of them is a search result, none is remembered).
[M5] memo_clear(); ctx_old = build_nav_context(). (0,0) -> (120,0) -> 1
     search, None; the memo then holds exactly OLD_KEY = (ctx_old._token,
     leg_signature(ctx_old, (0,0), (120,0)), 12 000 000) — this pins the key
     layout the hand-set entries below rely on. A grass path [96,118] x
     [-2,2], z_order 2, over the water: its cell centres z -1.5..1.5 lie
     inside, x 96.5 .. 117.5 joins the shore (x < 100) to the island (x >= 116).
     save_area -> heightfield._invalidate -> invalidate_nav_cache() ->
     memo_size() 0 (the cleared memo alone would already force a new
     search). To prove that the TOKEN separates the contexts on its own, an
     entry CROSS = (ctx_old._token, leg_signature(ctx_new, (0,0), (120,0)),
     12 000 000) -> "exhausted" is set by hand: it differs from ctx_new's own
     key in the token only. build_nav_context() hands out a NEW context (new
     token) -> the same leg searches again (+1) and finds a route from (0,0)
     to (120,0). Again -> +1 (successes are never remembered).
     Counter-probe: an entry under ctx_new's OWN key -> "exhausted" is hit
     (+0, answer None), so a hand-set entry is read like a remembered one;
     it is removed again, the memo holds [CROSS].
[M9] ctx_old after the painting: the lake carves a relief (seams [S1]) and
     save_area raised the heightfield generation, so ctx_old is STALE.
     _reset_for_tests() empties the memo, then OLD_KEY -> "exhausted" is set
     by hand (memo_size() 1): exactly the key ctx_old would read if it were
     not stale (pinned in [M5]). route_worker.route((0,0), (120,0), ctx_old)
     searches (stale_ctx +1, no memo read), and the comparison
     nav_grid.route((0,0), (120,0), ctx_old) searches too: +2 (a memo hit
     would make it +1). Both answers are equal; memo_size() still 1 (a
     stale context neither reads nor writes); route_worker.route((0,0),
     (120,0)) on the new context -> a route, and memo_size() still 1.
[M8] Request classes, spy on route_worker.route_result. Two placed squares
     4 m wide, "Memo A" at (0,60) and "Memo B" at (40,60); a character in A
     at (0,60). npc_spawn._send_wanderer(name, B) -> every search with
     priority "background". start_journey(name, B) without the argument
     -> "interactive". _bake_route without the argument -> "interactive".
     Source checks (ast): the start_journey call in periodic_jobs' force
     rule and the one in npc_spawn pass route_priority="background"; the
     _bake_route call in motion_orders passes no route_priority (the
     default, interactive).
[M11] (last) One successful _bake_route((0,0), (20,0), None) right before
     hot_path_stats.flush(now=monotonic() + 61) (record() flushes on its
     own only once 60 s passed since the last flush; the route_worker
     counts inside the bake flush before the record): the returned lines
     hold one starting "hot_path route_bake n=" with "cost_ms_p50=".
"""

import ast
import dataclasses
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STORAGE = Path(tempfile.mkdtemp(prefix="route-memo-smoke-"))
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="route-memo-clips-")

from app.core import paths  # noqa: E402
paths.init(STORAGE)
from app.core import db  # noqa: E402
db.init_schema()

from app.core import nav_grid, route_worker, travel_engine  # noqa: E402
from app.models import terrain  # noqa: E402
from app.models.world import (  # noqa: E402
    _load_world_data, upsert_locations, add_location, update_location_position)

ROOT = Path(__file__).resolve().parents[1]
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


def try_call(label, fn):
    """Run ``fn``; a missing name is a FAIL, not a crash, so the RED run lists
    every missing piece."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 — reported as the failure
        check_true(f"{label} runs", False, f"{type(exc).__name__}: {exc}")
        return None


def memo_clear():
    try_call("memo_clear", lambda: route_worker.memo_clear())


def memo_size():
    return try_call("memo_size", lambda: route_worker.memo_size())


REAL_DETAILED = nav_grid.route_detailed
CALLS = []
FAKE = []   # when non-empty: the failure the spy answers instead of searching


def spy(start_xz, goal_xz, ctx=None, **kw):
    CALLS.append(((float(start_xz[0]), float(start_xz[1])),
                  (float(goal_xz[0]), float(goal_xz[1]))))
    if FAKE:
        return nav_grid.RouteResult(None, 0, FAKE[0], "")
    return REAL_DETAILED(start_xz, goal_xz, ctx, **kw)


def searches(fn):
    """How many times ``fn`` reached the search, and its result."""
    before = len(CALLS)
    result = fn()
    return len(CALLS) - before, result


def set_boundary(location_id, points):
    data = _load_world_data()
    for loc in data.get("locations", []):
        if loc.get("id") == location_id:
            map3d = dict(loc.get("map3d") or {})
            map3d["boundary"] = points
            loc["map3d"] = map3d
    upsert_locations(data["locations"], sync_world=True)


def sq(x0, z0, x1, z1):
    return [[x0, z0], [x1, z0], [x1, z1], [x0, z1]]


START, GOAL, LAKE = (0.0, 0.0), (120.0, 0.0), (120.0, 12.0)
check_true("NEG_MEMO_MAX is 512", getattr(route_worker, "NEG_MEMO_MAX", None) == 512,
           repr(getattr(route_worker, "NEG_MEMO_MAX", None)))

terrain.save_area({"kind": "deep_water", "polygon": sq(100, -20, 140, 20), "z_order": 0})
terrain.save_area({"kind": "grass", "polygon": sq(116, -4, 124, 4), "z_order": 1})
nav_grid.invalidate_nav_cache()

nav_grid.route_detailed = spy
try:
    # ── [M1] ─────────────────────────────────────────────────────────────
    print("[M1] the second route build hits the memo")
    route_worker._reset_for_tests()
    memo_clear()
    n, first = searches(lambda: travel_engine._bake_route(START, GOAL, None))
    n2, second = searches(lambda: travel_engine._bake_route(START, GOAL, None))
    check("M1: first build answers no route", first[0], None)
    check("M1: second build answers no route", second[0], None)
    check("M1: searches 1 + 0", (n, n2), (1, 0))
    check("M1: memo_hits", route_worker.stats().get("memo_hits", 0), 1)

    # ── [M2] ─────────────────────────────────────────────────────────────
    print("[M2] a goal in the lake: searched once")
    n, r = searches(lambda: [route_worker.route(START, LAKE) for _ in range(2)])
    check("M2: answers", r, [None, None])
    check("M2: searches", n, 1)

    # ── [M3] ─────────────────────────────────────────────────────────────
    print("[M3] the time budget is never remembered")
    memo_clear()
    n, r = searches(lambda: [route_worker.route_result(START, GOAL, max_seconds=0).failure
                             for _ in range(2)])
    check("M3: failures", r, ["seconds", "seconds"])
    check("M3: searches", n, 2)

    # ── [M4] ─────────────────────────────────────────────────────────────
    print("[M4] the expansion limit is in the key")
    n, r = searches(lambda: [route_worker.route_result(START, GOAL, max_expansions=500).failure
                             for _ in range(2)])
    check("M4: 500 twice: failures", r, ["expansions", "expansions"])
    check("M4: 500 twice: searches", n, 1)
    n, r = searches(lambda: route_worker.route_result(START, GOAL, max_expansions=600).failure)
    check("M4: 600: failure / searches", (r, n), ("expansions", 1))
    n, r = searches(lambda: route_worker.route_result(START, GOAL).failure)
    check("M4: default: failure / searches", (r, n), ("exhausted", 1))
    check("M4: keys hold the resolved limit", sorted(k[2] for k in route_worker._memo),
          [500, 600, nav_grid.NAV_MAX_EXPANSIONS])

    # ── [M12] ────────────────────────────────────────────────────────────
    print("[M12] a context without a token never uses the memo; invalidate clears it")
    memo_clear()
    copy = dataclasses.replace(nav_grid.build_nav_context(), openings=())
    check("M12: the copy has no token", copy._token, None)
    n, r = searches(lambda: [route_worker.route(START, GOAL, copy) for _ in range(2)])
    check("M12: copy twice: answers / searches", (r, n), ([None, None], 2))
    n, _ = searches(lambda: [route_worker.route(START, GOAL) for _ in range(2)])
    check("M12: real context twice: searches", n, 1)
    check("M12: one entry", memo_size(), 1)
    nav_grid.invalidate_nav_cache()
    check("M12: invalidate_nav_cache empties the memo", memo_size(), 0)
    n, _ = searches(lambda: route_worker.route(START, GOAL))
    check("M12: after invalidate: searches", n, 1)

    # ── [M6] ─────────────────────────────────────────────────────────────
    print("[M6] least recently used goes first")
    saved_max = getattr(route_worker, "NEG_MEMO_MAX", 512)
    route_worker.NEG_MEMO_MAX = 2
    try:
        memo_clear()
        goals = [(120.0, 12.0), (120.0, -12.0), (130.0, 12.0)]
        n, r = searches(lambda: [route_worker.route_result(START, g).failure for g in goals])
        check("M6: three lake goals: failures", r, ["no_endpoint"] * 3)
        check("M6: three lake goals: searches", n, 3)
        check("M6: two entries kept", memo_size(), 2)
        n, _ = searches(lambda: route_worker.route(START, goals[0]))
        check("M6: the first again (evicted): searches", n, 1)
        n, _ = searches(lambda: route_worker.route(START, goals[2]))
        check("M6: the third again (kept): searches", n, 0)
    finally:
        route_worker.NEG_MEMO_MAX = saved_max

    # ── [M7] ─────────────────────────────────────────────────────────────
    print("[M7] a hand-built context")
    catalog = {"grass": {"passable": True, "speed_factor": 1.0},
               "deep_water": {"passable": False, "speed_factor": 0.4}}
    areas = [{"kind": "grass", "polygon": sq(0, 0, 40, 40)},
             {"kind": "deep_water", "polygon": sq(10, 10, 30, 30)},
             {"kind": "grass", "polygon": sq(14, 14, 18, 18)}]
    hand = nav_grid.NavContext(areas=areas, catalog=catalog, regions=[],
                               data_bounds=nav_grid._data_bounds(areas, []),
                               sig=("hand", "hand"), default_kind="grass",
                               best_factor=1.0, height_field=None)
    check("M7: world_tiles False, no token", (hand.world_tiles, hand._token), (False, None))
    n, r = searches(lambda: [route_worker.route_result((2.0, 2.0), (16.0, 16.0), hand).failure
                             for _ in range(2)])
    check("M7: failures", r, ["exhausted", "exhausted"])
    check("M7: searches", n, 2)

    # ── [M10] ────────────────────────────────────────────────────────────
    print("[M10] the worker's own failures are never remembered")
    memo_clear()
    for failure in ("timeout", "crashed", "queue_timeout", "unavailable"):
        FAKE[:] = [failure]
        try:
            n, r = searches(lambda: [route_worker.route_result(START, GOAL).failure
                                     for _ in range(2)])
        finally:
            FAKE.clear()
        check(f"M10: {failure}: answers / calls", (r, n), ([failure, failure], 2))

    # ── [M5] ─────────────────────────────────────────────────────────────
    print("[M5] a new context searches again")
    memo_clear()
    ctx_old = nav_grid.build_nav_context()
    n, r = searches(lambda: route_worker.route(START, GOAL))
    check("M5: before the path: answer / searches", (r, n), (None, 1))
    check("M5: remembered", memo_size(), 1)
    OLD_KEY = (ctx_old._token, nav_grid.leg_signature(ctx_old, START, GOAL),
               nav_grid.NAV_MAX_EXPANSIONS)
    check("M5: the remembered key", list(route_worker._memo), [OLD_KEY])
    terrain.save_area({"kind": "grass", "polygon": sq(96, -2, 118, 2), "z_order": 2})
    check("M5: save_area empties the memo", memo_size(), 0)
    ctx_new = nav_grid.build_nav_context()
    check_true("M5: a new context (new token)", ctx_new._token != ctx_old._token,
               f"{ctx_old._token} -> {ctx_new._token}")
    new_sig = nav_grid.leg_signature(ctx_new, START, GOAL)
    CROSS = (ctx_old._token, new_sig, nav_grid.NAV_MAX_EXPANSIONS)
    route_worker._memo[CROSS] = "exhausted"
    n, r = searches(lambda: route_worker.route(START, GOAL))
    check("M5: old token + new leg signature: searches", n, 1)
    check_true("M5: a route from (0,0) to (120,0)",
               r is not None and r[0] == START and r[-1] == GOAL, repr(r))
    n, _ = searches(lambda: route_worker.route(START, GOAL))
    check("M5: a success is not remembered", n, 1)
    own = (ctx_new._token, new_sig, nav_grid.NAV_MAX_EXPANSIONS)
    route_worker._memo[own] = "exhausted"
    n, r = searches(lambda: route_worker.route(START, GOAL))
    check("M5: counter-probe: the own key is hit: answer / searches", (r, n), (None, 0))
    route_worker._memo.pop(own)
    check("M5: the memo holds CROSS only", list(route_worker._memo), [CROSS])

    # ── [M9] ─────────────────────────────────────────────────────────────
    print("[M9] a stale context neither reads nor writes the memo")
    route_worker._reset_for_tests()
    route_worker._memo[OLD_KEY] = "exhausted"
    size_before = memo_size()
    check("M9: ctx_old's failure is in the memo", size_before, 1)
    check_true("M9: ctx_old is stale (relief, older generation)",
               ctx_old.has_relief and ctx_old._hf_generation != ctx_new._hf_generation,
               f"{ctx_old._hf_generation} vs {ctx_new._hf_generation}")
    n, pair = searches(lambda: (route_worker.route(START, GOAL, ctx_old),
                                nav_grid.route(START, GOAL, ctx_old)))
    check("M9: two searches (no memo hit)", n, 2)
    check("M9: worker answer == in-process answer", pair[0], pair[1])
    check("M9: stale_ctx", route_worker.stats().get("stale_ctx", 0), 1)
    check("M9: memo_size unchanged", memo_size(), size_before)
    r = route_worker.route(START, GOAL)
    check_true("M9: the new context routes", r is not None and r[-1] == GOAL, repr(r))
    check("M9: nothing remembered under the new token", memo_size(), size_before)
finally:
    nav_grid.route_detailed = REAL_DETAILED
    FAKE.clear()

# ── [M8] ─────────────────────────────────────────────────────────────────
print("[M8] request classes")
from app.core import npc_spawn  # noqa: E402
from app.models.character import (  # noqa: E402
    save_character_current_location, save_character_profile, set_character_pos,
    set_known_locations)

loc_a = add_location(name="Memo A", description="route memo smoke")["id"]
loc_b = add_location(name="Memo B", description="route memo smoke")["id"]
update_location_position(loc_a, 0.0, 60.0)
update_location_position(loc_b, 40.0, 60.0)
for lid in (loc_a, loc_b):
    set_boundary(lid, sq(-2, -2, 2, 2))
NAME = "Demo"
save_character_profile(NAME, {"current_location": ""}, create_new=True)


def place_in_a():
    save_character_current_location(NAME, loc_a)
    set_character_pos(NAME, 0.0, 60.0)
    set_known_locations(NAME, [loc_a, loc_b])


REAL_RESULT = route_worker.route_result
PRIOS = []


def prio_spy(*a, **kw):
    PRIOS.append(kw.get("priority", "interactive"))
    return REAL_RESULT(*a, **kw)


route_worker.route_result = prio_spy
try:
    place_in_a()
    PRIOS.clear()
    ok = try_call("_send_wanderer", lambda: npc_spawn._send_wanderer(NAME, loc_b))
    check("M8: the wanderer walks", ok, True)
    check_true("M8: wanderer searches are all background",
               PRIOS and all(p == "background" for p in PRIOS), repr(PRIOS))
    travel_engine.cancel_journey(NAME)
    place_in_a()
    PRIOS.clear()
    journey, reason = travel_engine.start_journey(NAME, loc_b)
    check("M8: start_journey without the argument starts", (journey is not None, reason),
          (True, ""))
    check_true("M8: start_journey default is interactive",
               PRIOS and all(p == "interactive" for p in PRIOS), repr(PRIOS))
    PRIOS.clear()
    travel_engine._bake_route((0.0, 0.0), (20.0, 0.0), None)
    check("M8: _bake_route default is interactive", PRIOS, ["interactive"])
finally:
    route_worker.route_result = REAL_RESULT


def call_kwargs(path, func_name):
    """The keyword arguments (name -> source) of every call of ``func_name``
    (a bare name or an attribute) in ``path``."""
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", None)
            if name == func_name:
                found.append({k.arg: ast.unparse(k.value) for k in node.keywords})
    return found


pj_calls = call_kwargs("app/core/periodic_jobs.py", "start_journey")
check("M8: periodic_jobs has one start_journey call", len(pj_calls), 1)
check("M8: the force-rule journey is background",
      [c.get("route_priority") for c in pj_calls], ["'background'"])
ns_calls = call_kwargs("app/core/npc_spawn.py", "start_journey")
check("M8: npc_spawn's start_journey is background",
      [c.get("route_priority") for c in ns_calls], ["'background'"])
mo_calls = call_kwargs("app/core/motion_orders.py", "_bake_route")
check_true("M8: motion_orders bakes with the default class",
           mo_calls and all("route_priority" not in c for c in mo_calls), repr(mo_calls))

# ── [M11] — the last case: it moves hot_path_stats' flush into the future ─
print("[M11] the route_bake measurement")
from app.core import hot_path_stats  # noqa: E402
wps, _speed = travel_engine._bake_route((0.0, 0.0), (20.0, 0.0), None)
lines = hot_path_stats.flush(now=time.monotonic() + 61)
check_true("M11: the bake found a route", wps is not None, repr(wps))
bake_lines = [ln for ln in lines if ln.startswith("hot_path route_bake n=")]
check("M11: one route_bake line", len(bake_lines), 1)
check_true("M11: cost_ms_p50=", bake_lines and "cost_ms_p50=" in bake_lines[0], repr(bake_lines))

print()
if FAILURES:
    print(f"FAIL: {len(FAILURES)} of {CHECKED} checks failed: {FAILURES}")
    sys.exit(1)
print(f"OK: all {CHECKED} checks passed")
