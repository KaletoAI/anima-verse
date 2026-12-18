#!/usr/bin/env python3
"""Smoke run for the route worker process (plan "route worker", Tasks 2a and
2b): start, protocol, context hand-over, end, lifespan — and crash, reply
timeout, request classes, server death, queue limit, measurement, restart
storm, recycling.

Usage:
    cd <repo> && PYTHONPATH=$PWD .venv/bin/python scripts/smoke_route_worker.py

Runs against a THROWAWAY storage directory (``paths.init`` before any world
import) and starts the REAL worker processes (``route_worker.enable()``).
``spawn`` imports this file in every worker as ``__mp_main__``: the module
level therefore holds only imports, constants and functions — storage, the
world, ``enable()`` and every case run in ``main()`` under
``if __name__ == "__main__"``.

Grid rules (``nav_grid``): NAV_CELL_M = 1.0, cell i covers [i, i+1), centre
i + 0.5; the search box is the data box ∪ both endpoints grown by
BOUNDS_MARGIN_M = 10 m.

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
  dry ("exhausted"). Box x [-10010, 150] -> i cell_of(-10010) = -10010 ..
  cell_of(150) = 150 -> 10 161 columns; z [-30, 112] -> j -30 .. 112 -> 143
  rows -> 10 161 * 143 = 1 453 023 cells >= expansions (1 453 023 - 1 600
  water/island cells = 1 451 423), below the 12 000 000 limit. Checked
  in-process BEFORE the first case: failure == "exhausted" and T_slow >= 1.0 s;
  every time bound below is relative to it.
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
      pairs (the hill goal is (112, 30): from (110, 30) the 4-cell rescue
      reaches only centre 114.5 while the first cell east of the cone that is
      not too steep is 116 -> "no_endpoint"; from (112, 30) it is rescued to
      (116, 30) — derived in smoke_nav_budget [2])
      -> answers == nav_grid.route, all in-process: inprocess = 6,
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
      yield and route_worker.shutdown() after it — and after the stops of
      everything that could still ask for a route and act on the answer:
      periodic_jobs.stop(), get_agent_loop().stop() and get_task_queue().stop()
      each appear exactly once after the yield, and every shutdown() line is
      greater than all three (a shut-down worker answers "no route", which a
      still-running turn or tick would persist; final review I1).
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

Task 2b. Every case starts with _reset_for_tests() (counters, restart history),
every changed module constant is put back in a finally. A request that must
compute SLOW again gets a fresh context of its own.
[W3]  Crash. (a), (b) and (c) EACH start with _reset_for_tests(); the counts
      below are from that reset.
      (a) Between two requests: SIGKILL worker 0, next request REF -> the REF
          anchor (the dead worker is found at assignment and replaced),
          crashes +1, restarts +1, a new PID at index 0.
      (b) During a request: SLOW; a thread kills worker 0 after 0.2 s -> the
          sentinel reports the death at once, ONE retry on a fresh worker
          (CRASH_RETRIES = 1) computes SLOW to its end -> the caller gets
          None with failure "exhausted" (the in-process answer), crashes +1,
          restarts +1, total time < 15 s + T_slow (a restart is ~0.04 s to
          "modules loaded" + context shipping + cold tiles + T_slow).
      (c) Twice during a request (the replacement is killed 0.2 s after it
          appears too) -> None with failure "crashed" (no second retry),
          crashes +2, restarts +1 (the retry; the second death starts
          nothing), total time < 15 s.
      (d) A crash, then a "fallback" on the retry: SLOW on a fresh context;
          0.2 s after worker 0 is seen alive a thread wraps
          nav_grid.context_state to add an unpicklable value (the [W14]
          patch) and then kills worker 0. The retry starts a fresh worker,
          which needs the context shipped; the ship does not pickle ->
          "fallback". After a crash that must not search in-process (module
          docstring, decision 10): None with failure "crashed",
          route_worker._in_process called 0 times, crashes +1, restarts +1
          (a warm-up REF first restarts the place [W3c] left dead),
          total time < 15 s (the in-process SLOW would end "exhausted" after
          T_slow instead; final review m1).
[W4]  Reply timeout. REPLY_TIMEOUT_S = 0.2 (< 1.0 s <= T_slow), SLOW -> None
      with failure "timeout", timeouts +1, worker 0 replaced at once (a new
      live PID; restarts +1). With the value put back, REF -> the anchor.
[W5]  Classes. Two background SLOW requests (own contexts) in two threads,
      the second 0.02 s after the first, and 0.05 s later an interactive REF:
      background 1 takes worker 0; background 2 waits (BACKGROUND_SLOTS = 1)
      although worker 1 is free; the interactive REF takes worker 1 and ends
      before the first background request. Background 2 starts only after
      background 1 ended, so (timestamps from a wrapper around the threads)
      end_1 <= end_2 - 0.5 * T_slow (end_2 - end_1 is a whole SLOW, >= T_slow
      minus the warm-cache gain). Both background answers (None, "exhausted").
[W10] Queue limit. QUEUE_TIMEOUT_S = 0.2, BACKGROUND_SLOTS stays 1: two
      background SLOW requests (0.02 s apart) -> the second returns after
      ~0.2 s (< 1.0 s) with None and failure "queue_timeout",
      queue_timeouts +1; the first runs normally to (None, "exhausted").
[W11] Measurement lines. record()/count() flush on their own once 60 s have
      passed since the last flush, which is likely by now. So two fresh REF
      requests right before ONE flush(now=monotonic() + 61) (one per process:
      it moves _last_flush into the future): if the first REF's first count
      flushed on its own, the second REF's counts and record are collected
      after that flush and before ours. The returned lines hold one starting
      "hot_path route_worker n=" with "wait_ms_p50=", " ms_p95=" (with the
      leading blank — "ms_p95=" alone would match "wait_ms_p95=") and
      "rss_mb_p50=", and one starting "hot_path route_worker_events" with
      "requests=".
[W13] Restart storm. STORM_RESTARTS = 2, STORM_PAUSE_S = 5.0, STORM_WINDOW_S
      stays 60; every request REF:
      (1) kill both workers, request -> worker 0 started again (restart 1;
          0 < 2 in the window — the first starts from enable() do not count),
          the REF anchor; worker 1 stays dead (replaced only when needed);
      (2) kill worker 0, request -> worker 0 again (restart 2; 1 < 2), anchor;
      (3) kill worker 0, request -> 2 restarts in the window, no place alive
          or startable -> None with failure "unavailable", unavailable +1,
          restarts == 2, no new PID;
      (4) wait 5.2 s (> STORM_PAUSE_S = 5.0 after restart 2, which came
          before step 3), request -> the anchor on a new PID, restarts == 3.
[W15] Recycling. WORKER_RSS_MAX_MB = 1 (a Python process holds far more than
      1 MiB): REF -> the anchor, then the worker is ended (its PID gone within
      3 s); with the limit put back, the next request runs on a new PID with
      the same answer (and that worker stays);
      recycles >= 1, crashes unchanged, restarts unchanged (recycling is no
      restart and not part of the storm).
[W8]  The server dies. A child process (pattern smoke_refit_pool_lifetime [1];
      its script keeps the same layout rule: module level only imports,
      constants and functions, the rest in main()) calls paths.init(<tmp>),
      route_worker.enable(), waits for two PIDs, prints them and kills itself
      with SIGKILL — no lifespan exit. Each worker polls its parent every
      refit_pool.PARENT_POLL_S = 1.0 s, so both are gone within
      PARENT_POLL_S + 5 = 6 s.
"""

import ast
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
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

W8_CHILD = textwrap.dedent("""
    import json, os, signal, sys, time


    def main():
        sys.path.insert(0, sys.argv[1])
        from app.core import paths
        paths.init(sys.argv[2])
        from app.core import route_worker
        route_worker.enable()
        deadline = time.monotonic() + 30.0
        pids = []
        while time.monotonic() < deadline:
            pids = [p for p in route_worker.worker_pids() if p]
            if len(pids) == 2:
                break
            time.sleep(0.1)
        print(json.dumps({"workers": pids}), flush=True)
        os.kill(os.getpid(), signal.SIGKILL)


    if __name__ == "__main__":   # a spawned worker imports this file as __mp_main__
        main()
""")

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
BUDGET_PAIRS = [((2.0, 2.0), (38.0, 38.0)), ((60.0, 50.0), (112.0, 30.0)),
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


def route_worker_parent_poll():
    from app.core import refit_pool
    return float(refit_pool.PARENT_POLL_S)


def kill(pid):
    if pid:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def fresh_ctx(nav_grid):
    """A newly built context (new token): its SLOW is computed, never remembered."""
    nav_grid.invalidate_nav_cache()
    return nav_grid.build_nav_context()


def timed(box, key, fn):
    """Run fn() in the calling thread; box[key] = (result, start, end)."""
    t = time.monotonic()
    try:
        res = fn()
    except Exception as exc:  # noqa: BLE001 — reported by the checks
        res = exc
    box[key] = (res, t, time.monotonic())


def outcome(res):
    return (getattr(res, "points", "?"), getattr(res, "failure", repr(res)))


def run_w8(storage):
    """[W8] the stand-in server: the worker PIDs it named before it killed itself."""
    tmp = Path(tempfile.mkdtemp(prefix="route-worker-w8-"))
    try:
        script = tmp / "server_standin.py"
        script.write_text(W8_CHILD)
        (tmp / "storage").mkdir()
        # Files, not pipes: a worker that outlived its parent would hold a pipe open.
        out, err = tmp / "out.txt", tmp / "err.txt"
        with out.open("w") as fo, err.open("w") as fe:
            subprocess.run([sys.executable, str(script), str(ROOT), str(tmp / "storage")],
                           stdout=fo, stderr=fe, timeout=90, cwd=tmp)
        stdout, stderr = out.read_text(), err.read_text()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    line = next((ln for ln in stdout.splitlines() if ln.startswith("{")), "")
    if not line:
        print(stderr[-2000:])
        return []
    return json.loads(line)["workers"]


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
        check_true("SLOW expansions <= 1 453 023", slow_res.expansions <= 1_453_023,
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
              (2, 1, 5 * nav_grid.NAV_MAX_SECONDS, 600.0, 1, 5, 60.0, 30.0, 1500, 512, 2.0))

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
        stops = {"periodic_jobs.stop": [], "get_agent_loop().stop": [],
                 "get_task_queue().stop": []}
        for node in (ast.walk(life) if life else []):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "stop"):
                name = ast.unparse(node.func)
                if name in stops and yields and node.lineno > yields[0]:
                    stops[name].append(node.lineno)
        for name, lines in stops.items():
            check(f"one {name}() after the yield", len(lines), 1)
            check_true(f"route_worker.shutdown() after {name}()",
                       shutdowns and lines and min(shutdowns) > max(lines),
                       f"{shutdowns} {lines}")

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
        wait_for(lambda: delta(before, stats(route_worker), "ctx_ships") >= 1, 5.0)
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

        # ── Task 2b ─────────────────────────────────────────────────────
        def pid_at(i):
            return route_worker.worker_pids()[i]

        print("[W3a] crash between two requests", flush=True)
        wait_for(lambda: len(live_pids(route_worker)) == 2, 15.0)
        route_worker._reset_for_tests()
        old = pid_at(0)
        kill(old)
        wait_for(lambda: not alive(old), 5.0)
        before = stats(route_worker)
        got = try_call("REF after the kill", lambda: route_worker.route(*REF))
        after = stats(route_worker)
        new = pid_at(0)
        seen_pids.update(p for p in route_worker.worker_pids() if p)
        check("W3a: the REF anchor", got, REF_ANCHOR)
        check("W3a: crashes +1", delta(before, after, "crashes"), 1)
        check("W3a: restarts +1", delta(before, after, "restarts"), 1)
        check_true("W3a: a new live PID at index 0", new and new != old and alive(new),
                   f"{old} -> {new}")

        print("[W3b] crash during a request: one retry", flush=True)
        route_worker._reset_for_tests()
        ctx_3b = fresh_ctx(nav_grid)
        killed = []
        stop = threading.Event()

        def killer(times):
            """Kill worker 0 0.2 s after it is seen alive, ``times`` times (each
            time a NEW PID); never after the request returned (``stop``)."""
            prev = None
            for _ in range(times):
                if not wait_for(lambda: stop.is_set() or (
                        pid_at(0) and pid_at(0) != prev and alive(pid_at(0))), 10.0):
                    return
                if stop.is_set():
                    return
                prev = pid_at(0)
                time.sleep(0.2)
                if stop.is_set():
                    return
                killed.append(prev)
                kill(prev)

        before = stats(route_worker)
        kt = threading.Thread(target=killer, args=(1,), daemon=True)
        t = time.monotonic()
        kt.start()
        res = try_call("SLOW with a kill", lambda: route_worker.route_result(*SLOW, ctx_3b))
        took = time.monotonic() - t
        stop.set()
        kt.join(5.0)
        after = stats(route_worker)
        seen_pids.update(p for p in route_worker.worker_pids() if p)
        check("W3b: one worker killed", len(killed), 1)
        check("W3b: the in-process answer (None, exhausted)", outcome(res), (None, "exhausted"))
        check("W3b: crashes +1", delta(before, after, "crashes"), 1)
        check("W3b: restarts +1", delta(before, after, "restarts"), 1)
        check_true("W3b: total < 15 s + T_slow", took < 15.0 + t_slow,
                   f"{took:.2f} s (T_slow {t_slow:.2f} s)")

        print("[W3c] two crashes during a request: crashed", flush=True)
        route_worker._reset_for_tests()
        ctx_3c = fresh_ctx(nav_grid)
        killed.clear()
        stop.clear()
        before = stats(route_worker)
        kt = threading.Thread(target=killer, args=(2,), daemon=True)
        t = time.monotonic()
        kt.start()
        res = try_call("SLOW with two kills", lambda: route_worker.route_result(*SLOW, ctx_3c))
        took = time.monotonic() - t
        stop.set()
        kt.join(5.0)
        after = stats(route_worker)
        seen_pids.update(killed)
        check("W3c: two workers killed", len(killed), 2)
        check("W3c: None, crashed", outcome(res), (None, "crashed"))
        check("W3c: crashes +2", delta(before, after, "crashes"), 2)
        check("W3c: restarts +1", delta(before, after, "restarts"), 1)
        check_true("W3c: total < 15 s", took < 15.0, f"{took:.2f} s")

        print("[W3d] a fallback on the retry after a crash: crashed", flush=True)
        # [W3c]'s second death left place 0 dead: restart it first, so the
        # counts below hold only this case's crash and retry.
        try_call("warm-up REF", lambda: route_worker.route(*REF))
        route_worker._reset_for_tests()
        ctx_3d = fresh_ctx(nav_grid)
        killed.clear()
        stop.clear()
        real_state_3d = nav_grid.context_state
        in_process_calls = []
        real_in_process = route_worker._in_process

        def spy_in_process(*a, **k):
            in_process_calls.append(a)
            return real_in_process(*a, **k)

        def bad_state_3d(c):
            state = real_state_3d(c)
            state["unpicklable"] = lambda: None
            return state

        def killer_3d():
            if not wait_for(lambda: stop.is_set() or (pid_at(0) and alive(pid_at(0))), 10.0):
                return
            if stop.is_set():
                return
            victim = pid_at(0)
            time.sleep(0.2)
            if stop.is_set():
                return
            nav_grid.context_state = bad_state_3d
            killed.append(victim)
            kill(victim)

        before = stats(route_worker)
        route_worker._in_process = spy_in_process
        kt = threading.Thread(target=killer_3d, daemon=True)
        t = time.monotonic()
        try:
            kt.start()
            res = try_call("SLOW with a kill and a bad ship",
                           lambda: route_worker.route_result(*SLOW, ctx_3d))
            took = time.monotonic() - t
            stop.set()
            kt.join(5.0)
        finally:
            nav_grid.context_state = real_state_3d
            route_worker._in_process = real_in_process
        after = stats(route_worker)
        seen_pids.update(killed)
        seen_pids.update(p for p in route_worker.worker_pids() if p)
        check("W3d: one worker killed", len(killed), 1)
        check("W3d: None, crashed", outcome(res), (None, "crashed"))
        check("W3d: no in-process search", len(in_process_calls), 0)
        check("W3d: crashes +1", delta(before, after, "crashes"), 1)
        check("W3d: restarts +1", delta(before, after, "restarts"), 1)
        check_true("W3d: total < 15 s", took < 15.0, f"{took:.2f} s")

        print("[W4] reply timeout", flush=True)
        try_call("warm-up REF", lambda: route_worker.route(*REF))
        route_worker._reset_for_tests()
        ctx_4 = fresh_ctx(nav_grid)
        old = pid_at(0)
        check_true("W4: worker 0 alive before", old and alive(old), f"{old}")
        saved = route_worker.REPLY_TIMEOUT_S
        before = stats(route_worker)
        route_worker.REPLY_TIMEOUT_S = 0.2
        try:
            res = try_call("SLOW with a 0.2 s reply limit",
                           lambda: route_worker.route_result(*SLOW, ctx_4))
        finally:
            route_worker.REPLY_TIMEOUT_S = saved
        after = stats(route_worker)
        check("W4: None, timeout", outcome(res), (None, "timeout"))
        check("W4: timeouts +1", delta(before, after, "timeouts"), 1)
        check_true("W4: worker 0 replaced (a new live PID)",
                   wait_for(lambda: pid_at(0) and pid_at(0) != old and alive(pid_at(0)), 5.0),
                   f"{old} -> {pid_at(0)}")
        check_true("W4: the old worker is gone", wait_for(lambda: not alive(old), 3.0),
                   f"{old}")
        seen_pids.update(p for p in route_worker.worker_pids() if p)
        check("W4: REF with the value put back",
              try_call("REF", lambda: route_worker.route(*REF)), REF_ANCHOR)

        print("[W5] interactive before background", flush=True)
        wait_for(lambda: len(live_pids(route_worker)) == 2, 15.0)
        route_worker._reset_for_tests()
        ctx_5a = fresh_ctx(nav_grid)
        ctx_5b = fresh_ctx(nav_grid)
        box = {}
        bg1 = threading.Thread(target=timed, daemon=True, args=(box, "bg1", lambda: (
            route_worker.route_result(*SLOW, ctx_5a, priority="background"))))
        bg2 = threading.Thread(target=timed, daemon=True, args=(box, "bg2", lambda: (
            route_worker.route_result(*SLOW, ctx_5b, priority="background"))))
        bg1.start()
        time.sleep(0.02)
        bg2.start()
        time.sleep(0.05)
        timed(box, "ref", lambda: route_worker.route_result(*REF, priority="interactive"))
        bg1.join(60.0 + 3 * t_slow)
        bg2.join(60.0 + 3 * t_slow)
        if all(k in box for k in ("bg1", "bg2", "ref")):
            r1, e1 = box["bg1"][0], box["bg1"][2]
            r2, e2 = box["bg2"][0], box["bg2"][2]
            rr, er = box["ref"][0], box["ref"][2]
            check("W5: REF anchor", getattr(rr, "points", rr), REF_ANCHOR)
            check("W5: background 1 (None, exhausted)", outcome(r1), (None, "exhausted"))
            check("W5: background 2 (None, exhausted)", outcome(r2), (None, "exhausted"))
            check_true("W5: the interactive request ends before the first background one",
                       er < min(e1, e2), f"ref {er:.2f} bg {e1:.2f} {e2:.2f}")
            first, second = sorted((e1, e2))
            check_true("W5: the second background request ran after the first",
                       first <= second - 0.5 * t_slow,
                       f"ends {first:.2f} {second:.2f}, T_slow {t_slow:.2f}")
        else:
            check_true("W5: all three requests returned", False, f"{sorted(box)}")

        print("[W10] queue limit", flush=True)
        route_worker._reset_for_tests()
        ctx_10a = fresh_ctx(nav_grid)
        ctx_10b = fresh_ctx(nav_grid)
        saved = route_worker.QUEUE_TIMEOUT_S
        box = {}
        before = stats(route_worker)
        route_worker.QUEUE_TIMEOUT_S = 0.2
        try:
            bg1 = threading.Thread(target=timed, daemon=True, args=(box, "bg1", lambda: (
                route_worker.route_result(*SLOW, ctx_10a, priority="background"))))
            bg2 = threading.Thread(target=timed, daemon=True, args=(box, "bg2", lambda: (
                route_worker.route_result(*SLOW, ctx_10b, priority="background"))))
            bg1.start()
            time.sleep(0.02)
            bg2.start()
            bg2.join(5.0)
            bg1.join(60.0 + 3 * t_slow)
        finally:
            route_worker.QUEUE_TIMEOUT_S = saved
        after = stats(route_worker)
        if "bg1" in box and "bg2" in box:
            r1 = box["bg1"][0]
            r2, s2, e2 = box["bg2"]
            check("W10: the second: None, queue_timeout", outcome(r2), (None, "queue_timeout"))
            check_true("W10: ...after ~0.2 s (< 1.0 s)", e2 - s2 < 1.0, f"{e2 - s2:.2f} s")
            check("W10: the first runs normally", outcome(r1), (None, "exhausted"))
        else:
            check_true("W10: both requests returned", False, f"{sorted(box)}")
        check("W10: queue_timeouts +1", delta(before, after, "queue_timeouts"), 1)

        print("[W11] measurement lines", flush=True)
        route_worker._reset_for_tests()
        from app.core import hot_path_stats
        try_call("REF 1", lambda: route_worker.route(*REF))
        try_call("REF 2", lambda: route_worker.route(*REF))
        lines = hot_path_stats.flush(now=time.monotonic() + 61)
        measure = [ln for ln in lines if ln.startswith("hot_path route_worker n=")]
        events = [ln for ln in lines if ln.startswith("hot_path route_worker_events")]
        check("W11: one route_worker line", len(measure), 1)
        check_true("W11: wait_ms_p50=, ' ms_p95=', rss_mb_p50=",
                   measure and all(k in measure[0]
                                   for k in ("wait_ms_p50=", " ms_p95=", "rss_mb_p50=")),
                   f"{measure}")
        check_true("W11: a route_worker_events line with requests=",
                   len(events) == 1 and "requests=" in events[0], f"{events}")

        print("[W13] restart storm", flush=True)
        wait_for(lambda: len(live_pids(route_worker)) == 2, 15.0)
        saved = (route_worker.STORM_RESTARTS, route_worker.STORM_PAUSE_S)
        route_worker._reset_for_tests()
        route_worker.STORM_RESTARTS, route_worker.STORM_PAUSE_S = 2, 5.0
        try:
            both = live_pids(route_worker)
            seen_pids.update(both)
            for p in both:
                kill(p)
            wait_for(lambda: not any(alive(p) for p in both), 5.0)
            got = try_call("storm 1", lambda: route_worker.route(*REF))
            st = stats(route_worker)
            p1 = pid_at(0)
            seen_pids.update(p for p in route_worker.worker_pids() if p)
            check("W13 (1): the REF anchor", got, REF_ANCHOR)
            check("W13 (1): restarts 1", st.get("restarts", 0), 1)
            check_true("W13 (1): worker 0 new, worker 1 stays dead",
                       p1 and p1 not in both and alive(p1) and pid_at(1) is None,
                       f"{route_worker.worker_pids()}")
            kill(p1)
            wait_for(lambda: not alive(p1), 5.0)
            got = try_call("storm 2", lambda: route_worker.route(*REF))
            st = stats(route_worker)
            p2 = pid_at(0)
            seen_pids.update(p for p in route_worker.worker_pids() if p)
            check("W13 (2): the REF anchor", got, REF_ANCHOR)
            check("W13 (2): restarts 2", st.get("restarts", 0), 2)
            check_true("W13 (2): worker 0 new", p2 and p2 != p1 and alive(p2), f"{p2}")
            kill(p2)
            wait_for(lambda: not alive(p2), 5.0)
            before = stats(route_worker)
            res = try_call("storm 3", lambda: route_worker.route_result(*REF))
            st = stats(route_worker)
            check("W13 (3): None, unavailable", outcome(res), (None, "unavailable"))
            check("W13 (3): unavailable +1", delta(before, st, "unavailable"), 1)
            check("W13 (3): restarts still 2", st.get("restarts", 0), 2)
            check("W13 (3): no new PID", route_worker.worker_pids(), [None, None])
            time.sleep(5.2)
            got = try_call("storm 4", lambda: route_worker.route(*REF))
            st = stats(route_worker)
            p4 = pid_at(0)
            seen_pids.update(p for p in route_worker.worker_pids() if p)
            check("W13 (4): the REF anchor", got, REF_ANCHOR)
            check_true("W13 (4): on a new PID", p4 and p4 not in (p1, p2) and alive(p4), f"{p4}")
            check("W13 (4): restarts 3", st.get("restarts", 0), 3)
        finally:
            route_worker.STORM_RESTARTS, route_worker.STORM_PAUSE_S = saved

        print("[W15] recycling", flush=True)
        try_call("warm-up REF", lambda: route_worker.route(*REF))
        route_worker._reset_for_tests()
        saved = route_worker.WORKER_RSS_MAX_MB
        old = pid_at(0)
        before = stats(route_worker)
        route_worker.WORKER_RSS_MAX_MB = 1
        try:
            got = try_call("REF over the memory limit", lambda: route_worker.route(*REF))
            check("W15: the REF anchor", got, REF_ANCHOR)
            check_true("W15: the worker is ended after its answer",
                       wait_for(lambda: not alive(old), 3.0), f"{old}")
            # Put back before the next request, so ITS worker stays to be seen.
            route_worker.WORKER_RSS_MAX_MB = saved
            got = try_call("REF on the next worker", lambda: route_worker.route(*REF))
            new = pid_at(0)
            seen_pids.update(p for p in route_worker.worker_pids() if p)
            check("W15: the same answer", got, REF_ANCHOR)
            check_true("W15: on a new PID", new and new != old, f"{old} -> {new}")
        finally:
            route_worker.WORKER_RSS_MAX_MB = saved
        after = stats(route_worker)
        check_true("W15: recycles >= 1", delta(before, after, "recycles") >= 1,
                   f"{delta(before, after, 'recycles')}")
        check("W15: crashes unchanged", delta(before, after, "crashes"), 0)
        check("W15: restarts unchanged", delta(before, after, "restarts"), 0)

        print("[W8] the server dies: its workers follow", flush=True)
        workers = run_w8(storage)
        seen_pids.update(workers)
        check("W8: the stand-in server named two workers", len(workers), 2)
        within = route_worker_parent_poll() + 5.0
        check_true(f"W8: both gone within PARENT_POLL_S + 5 = {within:.0f} s",
                   workers and wait_for(lambda: not any(alive(p) for p in workers), within),
                   f"left {[p for p in workers if alive(p)]}")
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
