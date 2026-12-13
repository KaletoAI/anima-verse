#!/usr/bin/env python3
"""Smoke run for the route worker process (plan "route worker", Task 2a):
start, protocol, context hand-over, end, lifespan.

Usage:
    cd <repo> && PYTHONPATH=$PWD .venv/bin/python scripts/smoke_route_worker.py

Runs against a THROWAWAY storage directory (``paths.init`` before any world
import) and starts the REAL worker processes (``route_worker.enable()``).
``spawn`` imports this file in every worker as ``__mp_main__``: the module
level therefore holds only imports, constants and functions — storage, the
world, ``enable()`` and every case run in ``main()`` under
``if __name__ == "__main__"``.

Grid rules (``nav_grid``): NAV_CELL_M = 2.0, cell i covers [2i, 2i+2); the
search box is the data box ∪ both endpoints grown by BOUNDS_MARGIN_M = 10 m.

The world (Task 1 [S1]/[S4] plus the corridor of smoke_nav_grid [3]):
  deep_water [100,140] x [-20,20] (z 0) with a grass island [116,124] x [-4,4]
  (z 1) — the island is unreachable from the mainland (Task 1 [S1]: the
  search runs dry); path corridor [0,20] x [98,102] (z 1); height areas
  "steep" (5 m, falloff 4, [2000,2040] x [0,40]) and "seam" (4 m, falloff 2,
  [2040,2056] x [60,76]). data_bounds = (0, -20, 140, 102) — the height areas
  are not part of the data box. [W2] adds the water barrier of smoke_nav_grid
  [2], deep_water [8,12] x [-6,6]; it lies inside that box.

SLOW = (-10000, 0) -> (120, 0) on a fresh ``build_nav_context()``: the goal is
  the island, so the search closes every reachable cell of its box and runs
  dry ("exhausted"). Box x [-10010, 150] -> i cell_of(-10010) = -5005 ..
  cell_of(150) = 75 -> 5081 columns; z [-30, 112] -> j -15 .. 56 -> 72 rows
  -> 5081 * 72 = 365 832 cells >= expansions, below the 3 000 000 limit (up to
  590 rows would still fit). At ~11 us per cell (plan review r2: 12.0 s for
  1 085 832 cells) ~4.0 s. Checked in-process BEFORE the first case:
  failure == "exhausted" and T_slow >= 1.0 s; every time bound below is
  relative to it.
REF = (0,100) -> (20,100): along the corridor, untouched by the barrier ->
  the straight line [(0.0, 100.0), (20.0, 100.0)] (smoke_nav_grid [3]). Every
  case after [W2] uses REF, because (0,0)->(20,0) becomes a detour there.

[W7a] Before enable(): enabled() is False; route((0,0),(20,0)) computes
      in-process (inprocess +1) -> the straight line [(0.0,0.0),(20.0,0.0)]
      (empty strip between start and goal, smoothing collapses the chain).
[W0]  enable() -> within 15 s two live PIDs, both != our own. For EVERY worker
      worker_code_paths() == (nav_grid.__file__, route_worker.__file__) of this
      process: spawn hands the child the parent's sys.path in its preparation
      data, so the worker loads the worktree code here (not the main tree the
      venv is installed from) and the main tree's after the landing.
[W1]  Identity, before the barrier, ONE fresh ctx for all pairs; route_worker
      .route(a, b, ctx) == nav_grid.route(a, b, ctx) with the same object, plus
      anchors: (0,0)->(20,0) = [(0.0,0.0),(20.0,0.0)]; (0,0)->(120,0) = None
      (island); (0,0)->(120,12) = None (goal out in the lake, no endpoint);
      (0,100)->(20,100) = REF anchor; the hill route (1960,20)->(2060,20) of
      [S4] (non-trivial, compared only). One context, worker 0 (the smallest
      free index) -> ctx_ships = 1, inprocess = 0.
      The hand-built CTX of smoke_nav_budget (make_ctx, no token) on its six
      pairs -> answers == nav_grid.route, all in-process: inprocess = 6,
      ctx_ships unchanged. PlainLoopCtx (its subclass) with a token set by
      hand, so ONLY the "type(ctx) is not NavContext" rule can keep it off the
      worker -> == nav_grid.route, inprocess + 1.
[W12] The worker blocks sqlite3.connect: a database access would come back as
      RouteWorkerError "WorkerDatabaseAccess" and fail [W1]; every [W1] pair
      with relief (all of them: the lake bed is relief) runs through.
[W2]  Context change. invalidate_nav_cache() first (else ctx_a would be the
      [W1] context, already held by worker 0, and nothing would be shipped).
      ctx_a = build_nav_context() before the barrier: a -> straight line,
      ctx_ships + 1; a again -> same answer, ctx_ships + 0. Barrier via
      terrain.save_area -> the heightfield generation moves (the water bed is
      in the tiles); ctx_b = build_nav_context() -> new token, current
      generation. Then:
        b -> a detour (not the straight line) == nav_grid.route(..., ctx_b),
             shipped to worker 0, ctx_ships + 1;
        a -> ctx_a is stale (relief, _hf_generation != current) -> in-process,
             == nav_grid.route(..., ctx_a) right now (not the step-1 line),
             stale_ctx + 1, ctx_ships + 0;
        b -> the same shipping key as before -> no new ship, same answer.
      Sum: ctx_ships +1 +0 +1 +0 +0 = +2, stale_ctx +1.
[W6]  route((nan,0),(10,0)) raises ValueError; requests unchanged (raised
      before any counting or worker contact).
[W9]  app/server.py (ast): lifespan calls route_worker.enable() before its
      yield and route_worker.shutdown() after it.
[W14] Ship failure: nav_grid.context_state (what route_worker calls for a new
      context) is wrapped to add an unpicklable value (a lambda) to the state;
      a fresh context (invalidate_nav_cache) -> REF == nav_grid.route,
      inprocess + 1, PIDs unchanged, crashes unchanged, ctx_ships + 0. The next
      request without the patch goes to the worker again: ctx_ships + 1,
      inprocess + 0, the REF anchor.
[W7b] End. SLOW in a thread, 0.3 s (its fresh context is shipped by then:
      ctx_ships + 1), shutdown(): the running request returns
      within 3 s with None, failure "unavailable"; restarts unchanged; no live
      worker PID within STOP_GRACE_S + 1 = 3 s; enabled() False; a new REF
      request -> None with unavailable + 1 (no in-process search in a server
      that is ending). enable() -> two live PIDs within 15 s, REF -> the anchor,
      restarts still unchanged (the first start does not count).
"""

import ast
import math
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SLOW = ((-10000.0, 0.0), (120.0, 0.0))
REF = ((0.0, 100.0), (20.0, 100.0))
REF_ANCHOR = [(0.0, 100.0), (20.0, 100.0)]
STRAIGHT = [(0.0, 0.0), (20.0, 0.0)]
HILL = ((1960.0, 20.0), (2060.0, 20.0))

FAILURES = []
CHECKED = [0]


def check(label, actual, expected):
    CHECKED[0] += 1
    ok = actual == expected
    print(f"  {'ok' if ok else 'FAIL'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"), flush=True)
    if not ok:
        FAILURES.append(label)


def check_true(label, cond, detail=""):
    CHECKED[0] += 1
    ok = bool(cond)
    print(f"  {'ok' if ok else 'FAIL'} {label}" + (f": {detail}" if detail else ""),
          flush=True)
    if not ok:
        FAILURES.append(label)


def try_call(label, fn):
    """A missing name or a worker error is a FAIL, not a crash."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 — reported as the failure
        check_true(f"{label} runs", False, f"{type(exc).__name__}: {exc}")
        return "<error>"


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        state = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0]
        return state != "Z"
    except OSError:
        return False


def live_pids(rw):
    return [p for p in rw.worker_pids() if p and alive(p)]


def wait_for(cond, within):
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return bool(cond())


def stats(rw):
    try:
        return dict(rw.stats())
    except Exception as exc:  # noqa: BLE001
        check_true("stats runs", False, f"{type(exc).__name__}: {exc}")
        return {}


# ── smoke_nav_budget's hand-built context (copied: that file runs on import) ──
def sq(x0, z0, x1, z1):
    return [[x0, z0], [x1, z0], [x1, z1], [x0, z1]]


BUDGET_AREAS = [
    {"kind": "grass", "polygon": sq(0, 0, 40, 40)},
    {"kind": "deep_water", "polygon": sq(10, 10, 30, 30)},
    {"kind": "rock", "polygon": [[50, 0], [70, 0], [70, 10], [60, 10],
                                 [60, 30], [50, 30]]},
    {"kind": "rock", "polygon": [[0, 60], ["x", 60], [10, 70]]},
    {"kind": "rock", "polygon": [[0, 80], [10, 80]]},
    {"kind": "path", "polygon": sq(0, 100, 300, 104)},
    {"kind": "sand", "polygon": [[25, 25], [45, 25], [25, 45]]},
    {"kind": "grass", "polygon": sq(14, 14, 18, 18)},
]
BUDGET_DEFAULT = "meadow"
BUDGET_CATALOG = {
    "grass": {"passable": True, "speed_factor": 1.0},
    "meadow": {"passable": True, "speed_factor": 1.0},
    "sand": {"passable": True, "speed_factor": 0.85},
    "path": {"passable": True, "speed_factor": 1.2},
    "deep_water": {"passable": False, "speed_factor": 0.4},
    "rock": {"passable": False, "speed_factor": 0.0},
}
BUDGET_PAIRS = [((2.0, 2.0), (38.0, 38.0)), ((60.0, 50.0), (110.0, 30.0)),
                ((125.0, 10.0), (155.0, 45.0)), ((40.0, 70.0), (95.0, 45.0)),
                ((5.0, 102.0), (295.0, 102.0)), ((2.0, 2.0), (16.0, 16.0))]


def ref_ray(x, z, pts):
    inside = False
    n = len(pts)
    for i in range(n):
        xi, zi = pts[i]
        xj, zj = pts[i - 1]
        if (zi > z) != (zj > z):
            if x < (xj - xi) * (z - zi) / (zj - zi) + xi:
                inside = not inside
    return inside


def ref_kind(x, z):
    hit = ""
    for area in BUDGET_AREAS:
        try:
            pts = [(float(p[0]), float(p[1])) for p in area["polygon"]]
        except (TypeError, ValueError):
            continue
        if len(pts) >= 3 and ref_ray(x, z, pts):
            hit = area["kind"]
    return hit or BUDGET_DEFAULT


def budget_contexts(nav_grid):
    """(CTX, PLAIN) exactly as smoke_nav_budget's make_ctx builds them."""
    step = 4.0
    cols, rows = 46, 20
    heights = [[max(0.0, 24.0 - 1.5 * math.hypot(i * step - 100.0, j * step - 30.0))
                for i in range(cols)] for j in range(rows)]
    field = {"origin_x": 0.0, "origin_z": 0.0, "step_m": step, "rows": rows,
             "cols": cols, "heights": heights}

    def region(lid, pts, is_area, built):
        xs = [p[0] for p in pts]
        zs = [p[1] for p in pts]
        area = (max(xs) - min(xs)) * (max(zs) - min(zs))
        return nav_grid.Region(lid=lid, points=tuple(pts),
                               bounds=(min(xs), min(zs), max(xs), max(zs)),
                               area_m2=area, is_area=is_area, built_floor=built)

    regions = [
        region("house", ((80.0, 40.0), (90.0, 40.0), (90.0, 50.0), (80.0, 50.0)),
               False, True),
        region("village", ((120.0, 0.0), (140.0, 0.0), (140.0, 20.0),
                           (120.0, 20.0)), True, False),
        region("hall", ((150.0, 40.0), (160.0, 40.0), (160.0, 50.0),
                        (150.0, 50.0)), False, True),
    ]

    class PlainLoopCtx(nav_grid.NavContext):
        """The terrain lookup as a plain loop — no index."""

        def terrain_at(self, x, z):
            entry = BUDGET_CATALOG[ref_kind(x, z)]
            return bool(entry["passable"]), float(entry["speed_factor"])

    def make_ctx(cls=nav_grid.NavContext):
        return cls(areas=BUDGET_AREAS, catalog=BUDGET_CATALOG, regions=regions,
                   data_bounds=nav_grid._data_bounds(BUDGET_AREAS, regions),
                   sig=("hand", "hand"), default_kind=BUDGET_DEFAULT,
                   best_factor=1.2, height_field=field, openings=(),
                   max_step_m=0.4, max_slope_deg=40.0)

    return make_ctx(), make_ctx(PlainLoopCtx)


def delta(before, after, key):
    return after.get(key, 0) - before.get(key, 0)


def main():
    storage = Path(tempfile.mkdtemp(prefix="route-worker-smoke-"))
    clips = tempfile.mkdtemp(prefix="route-worker-clips-")
    os.environ["ANIMATION_CLIPS_DIR"] = clips
    from app.core import paths
    paths.init(storage)
    from app.core import db
    db.init_schema()

    from app.core import heightfield, nav_grid
    from app.models import heightfield as height_store
    from app.models import terrain
    try:
        from app.core import route_worker
    except ImportError as exc:
        check_true("app.core.route_worker imports", False, f"{exc}")
        print(f"\nFAILED — {len(FAILURES)} of {CHECKED[0]} checks")
        shutil.rmtree(storage, ignore_errors=True)
        shutil.rmtree(clips, ignore_errors=True)
        sys.exit(1)

    seen_pids = set()
    try:
        terrain.save_area({"kind": "deep_water",
                           "polygon": [[100, -20], [140, -20], [140, 20], [100, 20]],
                           "z_order": 0})
        terrain.save_area({"kind": "grass",
                           "polygon": [[116, -4], [124, -4], [124, 4], [116, 4]],
                           "z_order": 1})
        terrain.save_area({"kind": "path",
                           "polygon": [[0, 98], [20, 98], [20, 102], [0, 102]],
                           "z_order": 1})
        height_store.save_height_area(
            {"id": "steep", "height_m": 5.0, "falloff_m": 4.0,
             "polygon": [[2000, 0], [2040, 0], [2040, 40], [2000, 40]]})
        height_store.save_height_area(
            {"id": "seam", "height_m": 4.0, "falloff_m": 2.0,
             "polygon": [[2040, 60], [2056, 60], [2056, 76], [2040, 76]]})
        nav_grid.invalidate_nav_cache()
        world_ctx = nav_grid.build_nav_context()
        check("data_bounds", world_ctx.data_bounds, (0.0, -20.0, 140.0, 102.0))
        check("the world has relief", world_ctx.has_relief, True)

        print("[pre] SLOW in-process", flush=True)
        nav_grid.invalidate_nav_cache()
        t0 = time.monotonic()
        slow_res = nav_grid.route_detailed(*SLOW, nav_grid.build_nav_context())
        t_slow = time.monotonic() - t0
        print(f"  T_slow = {t_slow:.2f} s, expansions {slow_res.expansions}", flush=True)
        check("SLOW runs dry", (slow_res.points, slow_res.failure), (None, "exhausted"))
        check_true("SLOW expansions <= 365 832", slow_res.expansions <= 365_832,
                   f"{slow_res.expansions}")
        check_true("T_slow >= 1.0 s", t_slow >= 1.0, f"{t_slow:.2f} s")

        print("[W7a] before enable(): in-process", flush=True)
        route_worker._reset_for_tests()
        check("enabled() before enable", route_worker.enabled(), False)
        before = stats(route_worker)
        r = try_call("route before enable", lambda: route_worker.route((0, 0), (20, 0)))
        after = stats(route_worker)
        check("the straight line", r, STRAIGHT)
        check("inprocess +1", delta(before, after, "inprocess"), 1)
        check("ctx_ships +0", delta(before, after, "ctx_ships"), 0)
        check("the constants", (route_worker.ROUTE_WORKERS, route_worker.BACKGROUND_SLOTS,
                                route_worker.REPLY_TIMEOUT_S, route_worker.QUEUE_TIMEOUT_S,
                                route_worker.CRASH_RETRIES, route_worker.STORM_RESTARTS,
                                route_worker.STORM_WINDOW_S, route_worker.STORM_PAUSE_S,
                                route_worker.WORKER_RSS_MAX_MB, route_worker.NEG_MEMO_MAX,
                                route_worker.STOP_GRACE_S),
              (2, 1, 5 * nav_grid.NAV_MAX_SECONDS, 150.0, 1, 5, 60.0, 30.0, 1500, 512, 2.0))

        print("[W0] start and code path", flush=True)
        route_worker._reset_for_tests()
        route_worker.enable()
        check("enabled() after enable", route_worker.enabled(), True)
        two = wait_for(lambda: len(live_pids(route_worker)) == 2, 15.0)
        pids0 = live_pids(route_worker)
        seen_pids.update(pids0)
        check_true("two live worker PIDs within 15 s", two, f"{route_worker.worker_pids()}")
        check_true("none is our own PID", os.getpid() not in pids0, f"{pids0}")
        mine = (nav_grid.__file__, route_worker.__file__)
        check("every worker loads our files", route_worker.worker_code_paths(), [mine, mine])

        print("[W1] identity (+ [W12] no database in the worker)", flush=True)
        route_worker._reset_for_tests()
        nav_grid.invalidate_nav_cache()
        ctx = nav_grid.build_nav_context()
        anchors = {((0, 0), (20, 0)): STRAIGHT, ((0, 0), (120, 0)): None,
                   ((0, 0), (120, 12)): None, ((0, 100), (20, 100)): REF_ANCHOR,
                   HILL: "compare"}
        for (a, b), anchor in anchors.items():
            got = try_call(f"worker {a}->{b}", lambda: route_worker.route(a, b, ctx))
            want = nav_grid.route(a, b, ctx)
            check(f"{a}->{b}: worker == in-process", got, want)
            if anchor != "compare":
                check(f"{a}->{b}: anchor", got, anchor)
            else:
                check_true(f"{a}->{b}: a route exists",
                           isinstance(got, list) and len(got) >= 2, f"{got}")
        st = stats(route_worker)
        check("inprocess", st.get("inprocess", 0), 0)
        check("ctx_ships (one context, worker 0)", st.get("ctx_ships", 0), 1)
        check("worker 0 holds the context", route_worker._slots[0].key,
              (ctx._token, ctx._hf_generation))
        hand, plain = budget_contexts(nav_grid)
        before = stats(route_worker)
        for a, b in BUDGET_PAIRS:
            check(f"hand CTX {a}->{b}",
                  try_call("hand", lambda: route_worker.route(a, b, hand)),
                  nav_grid.route(a, b, hand))
        after = stats(route_worker)
        check("hand CTX: inprocess +6", delta(before, after, "inprocess"), len(BUDGET_PAIRS))
        check("hand CTX: ctx_ships +0", delta(before, after, "ctx_ships"), 0)
        plain._token = 10 ** 9
        a, b = BUDGET_PAIRS[0]
        before = stats(route_worker)
        check("PlainLoopCtx (with a token)",
              try_call("plain", lambda: route_worker.route(a, b, plain)),
              nav_grid.route(a, b, plain))
        after = stats(route_worker)
        check("PlainLoopCtx: inprocess +1", delta(before, after, "inprocess"), 1)
        check("PlainLoopCtx: ctx_ships +0", delta(before, after, "ctx_ships"), 0)

        print("[W2] context change", flush=True)
        route_worker._reset_for_tests()
        nav_grid.invalidate_nav_cache()
        ctx_a = nav_grid.build_nav_context()
        check_true("ctx_a is a new context", ctx_a is not ctx and ctx_a._token != ctx._token)
        pair = ((0, 0), (20, 0))
        s0 = stats(route_worker)
        r_a1 = try_call("a", lambda: route_worker.route(*pair, ctx_a))
        s1 = stats(route_worker)
        check("a: the straight line", r_a1, STRAIGHT)
        check("a: ctx_ships +1", delta(s0, s1, "ctx_ships"), 1)
        r_a2 = try_call("a again", lambda: route_worker.route(*pair, ctx_a))
        s2 = stats(route_worker)
        check("a again: the same", r_a2, STRAIGHT)
        check("a again: ctx_ships +0", delta(s1, s2, "ctx_ships"), 0)
        gen0 = heightfield.generation()
        terrain.save_area({"kind": "deep_water",
                           "polygon": [[8, -6], [12, -6], [12, 6], [8, 6]],
                           "z_order": 0})
        check_true("the barrier moved the heightfield generation",
                   heightfield.generation() != gen0,
                   f"{gen0} -> {heightfield.generation()}")
        ctx_b = nav_grid.build_nav_context()
        check_true("ctx_b: new token, current generation",
                   ctx_b._token not in (ctx_a._token, None)
                   and ctx_b._hf_generation == heightfield.generation())
        r_b = try_call("b", lambda: route_worker.route(*pair, ctx_b))
        s3 = stats(route_worker)
        check("b == in-process", r_b, nav_grid.route(*pair, ctx_b))
        check_true("b: a detour, not the straight line",
                   isinstance(r_b, list) and r_b != STRAIGHT and len(r_b) > 2, f"{r_b}")
        check("b: ctx_ships +1", delta(s2, s3, "ctx_ships"), 1)
        check("b went to worker 0", route_worker._slots[0].key,
              (ctx_b._token, ctx_b._hf_generation))
        r_a3 = try_call("a stale", lambda: route_worker.route(*pair, ctx_a))
        want_a3 = nav_grid.route(*pair, ctx_a)
        s4 = stats(route_worker)
        check("a stale == in-process now", r_a3, want_a3)
        check_true("a stale: not the step-1 line", r_a3 != STRAIGHT, f"{r_a3}")
        check("a stale: stale_ctx +1", delta(s3, s4, "stale_ctx"), 1)
        check("a stale: ctx_ships +0", delta(s3, s4, "ctx_ships"), 0)
        r_b2 = try_call("b again", lambda: route_worker.route(*pair, ctx_b))
        s5 = stats(route_worker)
        check("b again: as before", r_b2, r_b)
        check("b again: ctx_ships +0", delta(s4, s5, "ctx_ships"), 0)
        check("W2 sum: ctx_ships +2", delta(s0, s5, "ctx_ships"), 2)
        check("W2 sum: stale_ctx +1", delta(s0, s5, "stale_ctx"), 1)

        print("[W6] errors stay with the caller", flush=True)
        route_worker._reset_for_tests()
        before = stats(route_worker)
        try:
            route_worker.route((float("nan"), 0), (10, 0))
            raised = "nothing"
        except ValueError:
            raised = "ValueError"
        except Exception as exc:  # noqa: BLE001
            raised = type(exc).__name__
        after = stats(route_worker)
        check("NaN start raises ValueError", raised, "ValueError")
        check("requests unchanged", delta(before, after, "requests"), 0)

        print("[W9] lifespan", flush=True)
        tree = ast.parse((ROOT / "app" / "server.py").read_text())
        life = next((n for n in ast.walk(tree)
                     if isinstance(n, ast.AsyncFunctionDef) and n.name == "lifespan"), None)
        yields, enables, shutdowns = [], [], []
        for node in (ast.walk(life) if life else []):
            if isinstance(node, (ast.Yield, ast.YieldFrom)):
                yields.append(node.lineno)
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "route_worker"):
                if node.func.attr == "enable":
                    enables.append(node.lineno)
                elif node.func.attr == "shutdown":
                    shutdowns.append(node.lineno)
        check("lifespan has one yield", len(yields), 1)
        check_true("route_worker.enable() before the yield",
                   enables and yields and max(enables) < yields[0], f"{enables} {yields}")
        check_true("route_worker.shutdown() after the yield",
                   shutdowns and yields and min(shutdowns) > yields[0],
                   f"{shutdowns} {yields}")

        print("[W14] a context that does not pickle stays in-process", flush=True)
        route_worker._reset_for_tests()
        pids_before = route_worker.worker_pids()
        nav_grid.invalidate_nav_cache()
        ctx_bad = nav_grid.build_nav_context()
        real_state = nav_grid.context_state

        def bad_state(c):
            state = real_state(c)
            state["unpicklable"] = lambda: None
            return state

        before = stats(route_worker)
        nav_grid.context_state = bad_state
        try:
            got = try_call("REF with a bad state", lambda: route_worker.route(*REF, ctx_bad))
        finally:
            nav_grid.context_state = real_state
        after = stats(route_worker)
        check("REF == in-process", got, nav_grid.route(*REF, ctx_bad))
        check("REF anchor", got, REF_ANCHOR)
        check("inprocess +1", delta(before, after, "inprocess"), 1)
        check("ctx_ships +0", delta(before, after, "ctx_ships"), 0)
        check("crashes unchanged", delta(before, after, "crashes"), 0)
        check("PIDs unchanged", route_worker.worker_pids(), pids_before)
        before = stats(route_worker)
        got = try_call("REF without the patch", lambda: route_worker.route(*REF, ctx_bad))
        after = stats(route_worker)
        check("next request: the REF anchor", got, REF_ANCHOR)
        check("next request: ctx_ships +1 (to the worker)",
              delta(before, after, "ctx_ships"), 1)
        check("next request: inprocess +0", delta(before, after, "inprocess"), 0)

        print("[W7b] the end", flush=True)
        route_worker._reset_for_tests()
        nav_grid.invalidate_nav_cache()
        slow_ctx = nav_grid.build_nav_context()
        box = {}

        def run_slow():
            t = time.monotonic()
            try:
                box["res"] = route_worker.route_result(*SLOW, slow_ctx)
            except Exception as exc:  # noqa: BLE001
                box["res"] = exc
            box["t"] = time.monotonic() - t

        seen_pids.update(live_pids(route_worker))
        before = stats(route_worker)
        th = threading.Thread(target=run_slow, daemon=True)
        th.start()
        time.sleep(0.3)
        check("SLOW reached a worker before shutdown() (ctx_ships +1)",
              delta(before, stats(route_worker), "ctx_ships"), 1)
        t_stop = time.monotonic()
        route_worker.shutdown()
        th.join(max(0.0, 3.0 - (time.monotonic() - t_stop)))
        returned_in = time.monotonic() - t_stop
        res = box.get("res")
        check_true("the running request returned within 3 s of shutdown()",
                   not th.is_alive() and returned_in <= 3.0, f"{returned_in:.2f} s {box}")
        check("...with None and 'unavailable'",
              (getattr(res, "points", "?"), getattr(res, "failure", "?")),
              (None, "unavailable"))
        check_true("no live worker within STOP_GRACE_S + 1 = 3 s",
                   wait_for(lambda: not live_pids(route_worker), 3.0),
                   f"{route_worker.worker_pids()}")
        check("enabled() after shutdown", route_worker.enabled(), False)
        mid = stats(route_worker)
        res2 = route_worker.route_result(*REF)
        after = stats(route_worker)
        check("a new request while ending: None, unavailable", (res2.points, res2.failure),
              (None, "unavailable"))
        check("unavailable +1", delta(mid, after, "unavailable"), 1)
        check("inprocess +0", delta(mid, after, "inprocess"), 0)
        check("restarts unchanged", delta(before, after, "restarts"), 0)
        route_worker.enable()
        two = wait_for(lambda: len(live_pids(route_worker)) == 2, 15.0)
        seen_pids.update(live_pids(route_worker))
        check_true("enable() again: two live PIDs within 15 s", two,
                   f"{route_worker.worker_pids()}")
        check("REF after the re-enable", try_call("REF", lambda: route_worker.route(*REF)),
              REF_ANCHOR)
        after = stats(route_worker)
        check("restarts still unchanged", delta(before, after, "restarts"), 0)
    finally:
        try:
            seen_pids.update(p for p in route_worker.worker_pids() if p)
            route_worker.shutdown()
        except Exception as exc:  # noqa: BLE001
            print(f"  shutdown in finally: {exc!r}")
        for pid in seen_pids:
            if alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        shutil.rmtree(storage, ignore_errors=True)
        shutil.rmtree(clips, ignore_errors=True)

    print()
    if FAILURES:
        print(f"FAILED — {len(FAILURES)} of {CHECKED[0]} checks:")
        for f in FAILURES:
            print(f"  - {f}")
        sys.exit(1)
    print(f"OK — {CHECKED[0]} checks passed")


if __name__ == "__main__":   # a spawned worker imports this file as __mp_main__
    main()
