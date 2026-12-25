#!/usr/bin/env python3
"""Smoke run: move_character plans the route BEFORE it takes the party lock
and re-validates the plan exactly under it (plan "route worker", Task 4,
decision 8).

Usage:
    cd <repo> && PYTHONPATH=$PWD .venv/bin/python scripts/smoke_move_route_outside_party_lock.py

Runs against a THROWAWAY storage directory (paths.init before any world
import) and WITHOUT route_worker.enable(): every leg search runs in-process
through route_worker.route_result, which this smoke wraps with a PROBE. On
every call the probe starts a helper thread that tries
keyed_lock("party_membership", "world").acquire(timeout=0.2) (and the
same on keyed_lock("character_profile", "Demo")), releases at once on
success, records (free_party, free_profile) and joins it; only then does it
call the original. A free lock proves the search ran while the moving
thread held neither lock (an RLock owned by ANOTHER thread cannot be taken
by the helper; the moving thread's own re-entrancy does not help the helper).
The motion clock is pinned (timeutils.motion_time = 1000.0), so a journey
written in one section has not moved by the next.

The world (pattern of smoke_journey_target_room.py), derived by hand:
  three placed locations with a 10 m square footprint, no rooms, no openings:
    A at (0, 0), B at (100, 0), C at (0, 100). Flat open terrain.
  "Demo" stands in A at (0, 0), knows B and C, no journey, no party.
  "Reset Demo" = cancel any journey, location A, point (0, 0).
  From A to B without a door there is ONE leg (start -> goal), so a route
  build is exactly one route_result call; the same holds for A -> C.

Hand-derived expectations:

[P1] Plan used. move_character("Demo", B) -> status "travelling"; every probe
     entry has free_party True (the plan's search ran before move_character
     took the lock; under the lock every input is the same, so nothing is
     searched there); route_worker event plan_reused +1. The journey's
     waypoints equal _bake_route(plan.start, plan.goal, <A>, character_name=
     "Demo", start_room=plan.start_room)[0] (plan = the RoutePlan the plan
     function returned; seat None, so no seat leg) — bit-equal.
[P5] Lock order (inside [P1]): every probe entry also has free_profile True
     (the searching thread held no character_profile lock of Demo).
[P3] Running journey. Demo still has the journey A -> B of [P1] (not ended;
     no ticker runs, its location stays A) and gets the new target C: timed
     and A != C -> the journey branch; plan_journey_route answers None
     (a journey dict in the profile), plan_none +1, the search runs under
     the lock (free_party False), status "travelling" as today.
     (With target A the room branch would answer "arrived" without a search.)
[P2] Stale plan. Reset Demo; the probe moves Demo's stored point by (1, 0) m
     on its FIRST call (set_character_pos, which takes character_profile) ->
     under the lock start differs -> a new search under the lock: at least
     one entry free_party False, plan_stale +1, the journey's first waypoint
     is the moved point (1.0, 0.0).
[P7] A foreign journey between plan and lock. Reset Demo, move_character(
     "Demo", B). On its FIRST call (the plan's search, before the lock) the
     probe runs start_journey("Demo", C) in the same thread; that call
     reaches route_result itself, so the probe has a re-entry latch (inside:
     the original directly, no probe, no second action). Under the lock
     replaced is filled -> the plan is never adopted: plan_stale +1, status
     "travelling", and the new journey to B starts on the pure point that
     start_journey wrote when it replaced the journey to C: with the clock
     pinned, the C journey has not started walking (started_at_s >= now), its
     pure point is its first waypoint = Demo's point (0, 0).
[P8] Key first. ast of plan_journey_route: the first two calls in its body are
     world_generation() and heightfield.generation(). And: Reset Demo; the
     probe calls heightfield.invalidate_cache() on its first call -> under the
     lock the heightfield generation differs -> plan_stale +1, status
     "travelling".
[P9] A location write between plan and lock. Reset Demo; the probe's FIRST
     call (the plan's search, before the lock) writes location C again with
     only its description changed (upsert_location, sync_world=False). That
     write bumps world_generation() by 1 and touches nothing else the route
     reads: C is not on the leg A -> B, its footprint and position are
     unchanged, so the nav context signature (terrain + height + placement)
     and heightfield.generation() stay equal — both are asserted, so the ONLY
     input that differs under the lock is the world generation. Under the
     lock _plan_matches must therefore answer False: plan_stale +1,
     plan_reused +0, a search under the lock (at least one entry
     free_party False), status "travelling", target B. Without the
     world_generation() comparison in _plan_matches the plan would be adopted
     (plan_reused +1, no search under the lock) — this case is its guard
     (final review I2).
[P4] No writes. plan_journey_route("Demo", B) alone (Demo reset): the raw
     characters and character_state rows of Demo are byte-equal before and
     after; travel_orders.publish_start is called 0 times; the plan is a
     RoutePlan with target_id B and current_id A.
[P6] Pre-check. A leave rule pins Demo in A -> move_character("Demo", B) ->
     status "blocked" as today, 0 route_result calls, plan_none +1. Demo as
     the follower of a party led by "Lead" (also in A) -> "blocked" with
     reason "party_follower", 0 route_result calls, plan_none +1.
"""
import ast
import inspect
import os
import sys
import tempfile
import textwrap
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STORAGE = Path(tempfile.mkdtemp(prefix="move-route-lock-smoke-"))
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="move-route-lock-clips-")

from app.core import paths  # noqa: E402
paths.init(STORAGE)
from app.core import db  # noqa: E402
db.init_schema()

from app.core import heightfield, route_worker, travel_engine, travel_orders  # noqa: E402
from app.core import timeutils  # noqa: E402
from app.core.keyed_lock import keyed_lock  # noqa: E402
from app.core.movement_authority import move_character  # noqa: E402
from app.models.character import (  # noqa: E402
    get_character_current_location, get_character_profile,
    save_character_current_location, save_character_profile,
    set_character_pos, set_known_locations)
from app.models.rules import add_rule, delete_rule  # noqa: E402
from app.models.world import (  # noqa: E402
    _load_world_data, upsert_locations, add_location, get_location_by_id,
    update_location_position)

FAILURES = []
CHECKED = 0
START = 1000.0
timeutils.motion_time = lambda: START
timeutils.motion_rate = lambda: 1.0


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'OK ' if ok else 'BAD'} {label}: {actual!r}"
          + ("" if ok else f" -- expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def set_map3d(location_id, width):
    h = round(width / 2.0, 2)
    data = _load_world_data()
    for loc in data.get("locations", []):
        if loc.get("id") == location_id:
            m = dict(loc.get("map3d") or {})
            m.update(plan_width_m=width, boundary=[[-h, -h], [h, -h], [h, h], [-h, h]])
            loc["map3d"] = m
    upsert_locations(data["locations"], sync_world=True)


A = add_location(name="Smoke A", description="route lock smoke")["id"]
update_location_position(A, 0.0, 0.0)
set_map3d(A, 10.0)
B = add_location(name="Smoke B", description="route lock smoke")["id"]
update_location_position(B, 100.0, 0.0)
set_map3d(B, 10.0)
C = add_location(name="Smoke C", description="route lock smoke")["id"]
update_location_position(C, 0.0, 100.0)
set_map3d(C, 10.0)

for _name in ("Demo", "Lead"):
    save_character_profile(_name, {"current_location": ""}, create_new=True)
    save_character_current_location(_name, A)
    set_character_pos(_name, 0.0, 0.0)
    set_known_locations(_name, [A, B, C])


def reset_demo():
    travel_engine.cancel_journey("Demo")
    save_character_current_location("Demo", A)
    set_character_pos("Demo", 0.0, 0.0)


# ── the probe ───────────────────────────────────────────────────────────
_ORIG_ROUTE_RESULT = route_worker.route_result
PROBE = []          # (free_party, free_profile) per probed call
FIRST_ACTION = [None]   # callable run once on the first probed call
_LATCH = threading.local()


def _try(lock):
    got = lock.acquire(timeout=0.2)
    if got:
        lock.release()
    return got


def probe(*args, **kwargs):
    if getattr(_LATCH, "inside", False):
        return _ORIG_ROUTE_RESULT(*args, **kwargs)
    out = {}

    def helper():
        out["party"] = _try(keyed_lock("party_membership", "world"))
        out["profile"] = _try(keyed_lock("character_profile", "Demo"))

    t = threading.Thread(target=helper)
    t.start()
    t.join()
    PROBE.append((out.get("party"), out.get("profile")))
    action, FIRST_ACTION[0] = FIRST_ACTION[0], None
    _LATCH.inside = True
    try:
        if action is not None:
            action()
        return _ORIG_ROUTE_RESULT(*args, **kwargs)
    finally:
        _LATCH.inside = False


route_worker.route_result = probe

PLANS = []
_ORIG_PLAN = getattr(travel_engine, "plan_journey_route", None)
if _ORIG_PLAN is not None:
    def _plan_spy(*a, **k):
        p = _ORIG_PLAN(*a, **k)
        PLANS.append(p)
        return p
    travel_engine.plan_journey_route = _plan_spy


def ev(key):
    return route_worker.stats().get(key, 0)


def begin(action=None):
    PROBE.clear()
    PLANS.clear()
    FIRST_ACTION[0] = action


# ── [P1] + [P5] ─────────────────────────────────────────────────────────
print("[P1] the plan is used; [P5] no lock held during the search")
begin()
reused0 = ev("plan_reused")
res = move_character("Demo", B)
check("status", res.get("status"), "travelling")
check("at least one search", len(PROBE) >= 1, True)
check("every search outside party_membership", all(p for p, _ in PROBE), True)
check("[P5] every search outside Demo's profile lock", all(q for _, q in PROBE), True)
check("plan_reused +1", ev("plan_reused") - reused0, 1)
plan = PLANS[-1] if PLANS else None
check("a plan was made", plan is not None, True)
if plan is not None:
    n_before = len(PROBE)
    expected = travel_engine._bake_route(plan.start, plan.goal, get_location_by_id(A),
                                         character_name="Demo", start_room=plan.start_room)[0]
    check("seat is None", plan.seat, None)
    check("waypoints bit-equal to a fresh _bake_route", (res.get("journey") or {}).get("waypoints"),
          expected)
    del PROBE[n_before:]

# ── [P3] ────────────────────────────────────────────────────────────────
print("[P3] a running journey gets no plan")
check("journey A->B still in the profile",
      isinstance(get_character_profile("Demo").get("journey"), dict), True)
check("location still A", get_character_current_location("Demo"), A)
begin()
none0 = ev("plan_none")
res = move_character("Demo", C)
check("status", res.get("status"), "travelling")
check("plan answered None", PLANS[-1:] == [None], True)
check("plan_none +1", ev("plan_none") - none0, 1)
check("searched under the lock", any(p is False for p, _ in PROBE), True)
check("target C", (res.get("journey") or {}).get("target"), C)

# ── [P2] ────────────────────────────────────────────────────────────────
print("[P2] a moved start makes the plan stale")
reset_demo()
begin(lambda: set_character_pos("Demo", 1.0, 0.0))
stale0 = ev("plan_stale")
res = move_character("Demo", B)
check("status", res.get("status"), "travelling")
check("searched under the lock", any(p is False for p, _ in PROBE), True)
check("plan_stale +1", ev("plan_stale") - stale0, 1)
check("first waypoint = moved point",
      ((res.get("journey") or {}).get("waypoints") or [[None, None]])[0][:2], [1.0, 0.0])

# ── [P7] ────────────────────────────────────────────────────────────────
print("[P7] a foreign journey between plan and lock")
reset_demo()
FOREIGN = []
begin(lambda: FOREIGN.append(travel_engine.start_journey("Demo", C)))
stale0, reused0 = ev("plan_stale"), ev("plan_reused")
res = move_character("Demo", B)
check("foreign journey to C started", (FOREIGN[0][0] or {}).get("target") if FOREIGN else None, C)
check("status", res.get("status"), "travelling")
check("plan_stale +1", ev("plan_stale") - stale0, 1)
check("plan_reused +0", ev("plan_reused") - reused0, 0)
check("target B", (res.get("journey") or {}).get("target"), B)
check("starts on the pure point (0, 0)",
      ((res.get("journey") or {}).get("waypoints") or [[None, None]])[0][:2], [0.0, 0.0])

# ── [P8] ────────────────────────────────────────────────────────────────
print("[P8] the generations are read first")
if _ORIG_PLAN is not None:
    fn = ast.parse(textwrap.dedent(inspect.getsource(_ORIG_PLAN))).body[0]
    calls = sorted((n for n in ast.walk(fn) if isinstance(n, ast.Call)),
                   key=lambda n: (n.lineno, n.col_offset))
    names = [ast.unparse(c.func) for c in calls[:2]]
else:
    names = []
check("first two calls", names, ["world_generation", "heightfield.generation"])
reset_demo()
begin(heightfield.invalidate_cache)
stale0 = ev("plan_stale")
res = move_character("Demo", B)
check("status", res.get("status"), "travelling")
check("plan_stale +1", ev("plan_stale") - stale0, 1)

# ── [P9] ────────────────────────────────────────────────────────────────
print("[P9] a location write between plan and lock makes the plan stale")
reset_demo()
P9 = {}


def _write_c():
    from app.models.world import upsert_location, world_generation
    from app.core.nav_grid import build_nav_context
    P9["gen0"] = world_generation()
    P9["hf0"] = heightfield.generation()
    P9["sig0"] = build_nav_context().sig
    loc = dict(get_location_by_id(C))
    loc["description"] = "route lock smoke, rewritten"
    P9["ok"] = upsert_location(loc, sync_world=False)
    P9["gen1"] = world_generation()
    P9["hf1"] = heightfield.generation()
    P9["sig1"] = build_nav_context().sig


begin(_write_c)
stale0, reused0 = ev("plan_stale"), ev("plan_reused")
res = move_character("Demo", B)
check("write of C committed", P9.get("ok"), True)
check("world generation +1", P9.get("gen1", 0) - P9.get("gen0", 0), 1)
check("heightfield generation unchanged", P9.get("hf1") == P9.get("hf0"), True)
check("nav context signature unchanged", P9.get("sig1") == P9.get("sig0"), True)
check("status", res.get("status"), "travelling")
check("target B", (res.get("journey") or {}).get("target"), B)
check("plan_stale +1", ev("plan_stale") - stale0, 1)
check("plan_reused +0", ev("plan_reused") - reused0, 0)
check("searched under the lock", any(p is False for p, _ in PROBE), True)

# ── [P4] ────────────────────────────────────────────────────────────────
print("[P4] plan_journey_route writes nothing")
reset_demo()


def raw_rows():
    conn = db.get_connection()
    return (conn.execute("SELECT * FROM characters WHERE name=?", ("Demo",)).fetchall(),
            conn.execute("SELECT * FROM character_state WHERE character_name=?",
                         ("Demo",)).fetchall())


PUBLISHED = []
_orig_publish = travel_orders.publish_start
travel_orders.publish_start = lambda *a, **k: PUBLISHED.append(a)
try:
    before = raw_rows()
    p4 = _ORIG_PLAN("Demo", B) if _ORIG_PLAN is not None else None
    after = raw_rows()
finally:
    travel_orders.publish_start = _orig_publish
check("rows byte-equal", after == before, True)
check("publish_start calls", len(PUBLISHED), 0)
check("plan target/current", (getattr(p4, "target_id", None), getattr(p4, "current_id", None)), (B, A))

# ── [P6] ────────────────────────────────────────────────────────────────
print("[P6] the pre-check refuses before any search")
reset_demo()
rule = add_rule({"type": "block", "action": "leave", "name": "Pinned", "character": "Demo",
                 "target": {"scope": "location", "location_id": A}, "message": "Pinned."})
begin()
none0 = ev("plan_none")
res = move_character("Demo", B)
check("leave rule: blocked", res.get("status"), "blocked")
check("leave rule: 0 searches", len(PROBE), 0)
check("leave rule: plan_none +1", ev("plan_none") - none0, 1)
delete_rule(rule["id"])
from app.core import party_engine  # noqa: E402
check("party formed", bool(party_engine.add_to_party("Lead", "Demo")), True)
begin()
none0 = ev("plan_none")
res = move_character("Demo", B)
check("follower: blocked", (res.get("status"), res.get("reason")), ("blocked", "party_follower"))
check("follower: 0 searches", len(PROBE), 0)
check("follower: plan_none +1", ev("plan_none") - none0, 1)
party_engine.leave_party("Demo")

route_worker.route_result = _ORIG_ROUTE_RESULT
print()
if FAILURES:
    print(f"FAIL: {len(FAILURES)} of {CHECKED} checks failed: {FAILURES}")
    sys.exit(1)
print(f"PASS: {CHECKED} checks")
