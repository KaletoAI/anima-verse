#!/usr/bin/env python3
"""A route search that could not run is "try again later", never "no route".

Usage: ./.venv/bin/python scripts/smoke_route_unavailable.py

Runs against a THROWAWAY storage directory (no server, no route worker
process: ``route_worker.route_result`` is wrapped by a fake that answers a
chosen failure without a search, else calls the real one in-process).

The rule (plan "Wegsuche im eigenen Prozess", final review I1 second half):
``route_worker.route_result`` answers ``RouteResult(None, 0, f, "")`` with
f in ``WORKER_FAILURES`` = {unavailable, queue_timeout, crashed, timeout}
when no search ran. That says nothing about the way, so ``start_journey``
answers ``(None, "route_unavailable")`` for it and every consumer stores
nothing: no travel_failed note, no flags at the origin, no pooling, no turn
of the coin into a pool. A real search failure (``exhausted``, water) stays
``(None, "no_route")`` exactly as before.

The world (all grass unless painted): Origin A at (0, 0), Home B at
(100, 0), Isle at (0, 200) inside a deep-water square x -40..40,
z 160..240 (wider than the nav grid's rescue radius, so a real search finds
no way). Each location is the square +-5 m with a 4 m passage on all four
edges. Characters stand at (0, 0) in A and know A, B and Isle.

Expectations, derived by hand from that rule:

[U1] For each f in WORKER_FAILURES: start_journey(npc, B) with the fake
     answering f -> (None, "route_unavailable"); no journey on the profile.
     (Before the fix: (None, "no_route").)
[U2] Unchanged real no-route: fake answering "exhausted" (a search
     failure) -> (None, "no_route"); no fake, Isle -> (None, "no_route");
     no fake, B -> a journey (the fake passes through).
[U3] plan_journey_route(npc, B) with the fake answering "queue_timeout":
     a plan with unavailable == "queue_timeout", waypoints None, ctx_sig
     set. start_journey(npc, B, route_plan=plan) with the fake switched off
     adopts it (nothing changed in between) -> (None, "route_unavailable")
     and 0 route searches under the lock. (Before: no field, "no_route".)
[U4] move_character(npc, B) with "crashed" -> {"status": "blocked",
     "reason": "route_unavailable"}, no journey.
[U5] SetLocation "Home" with "unavailable": the answer says the way
     "cannot be worked out right now"; NO travel_failed record. Asked again
     with the fake off: a journey to B. (Before: travel_failed no_route and
     "no passable route".)
[U6] Force rule (go home B, set is_sleeping): with "unavailable" the tick
     applies nothing -> not sleeping, still in A, no journey, no
     forced_action entry. Next tick with the fake off: a journey to B, not
     sleeping. (Before: asleep at the origin, and never retried.)
[U7] Wanderers (pool_npc, _in_chat and the coin replaced):
     a) target B, origin A, standing in A, coin 0.9, "timeout": the retry
        cannot search -> _settle_wanderer False, pool_npc 0 calls,
        _send_wanderer answers None. (Before: pooled, True.)
     b) arrived in B (target B, origin A), coin 0.1 (turn around), with
        "unavailable": the turn-around cannot search -> False, pool_npc 0
        calls; target/origin hold the decided turn-around (A / B), so the
        next tick retries it. (Before: pooled, True.)
     c) unchanged: target Isle, standing in A, origin A, coin 0.9, no fake
        -> the retry finds no way (no_route) -> pooled, True.
[U8] A walk in the open from (0, 60) to (10, 60) (outside every outline):
     with "unavailable" -> (None, "route_unavailable"); with the fake off
     -> an order, "ok". (Before: "no_route".)
[U9] Force rule (go home B) on a party FOLLOWER u9f of leader u9l (both in
     A): with "unavailable" the tick applies nothing, the membership
     included -> u9f is still u9l's follower, no journey. (Before, at
     8e0758794: the follower had left the party first — is_party_follower
     False.) Next tick with the fake off: u9f has left
     the party AND has a journey to B.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_tmp = tempfile.TemporaryDirectory(prefix="route-unavailable-")
ROOT = Path(_tmp.name)
os.environ["STORAGE_DIR"] = str(ROOT)
os.environ["INSTANCE_DIR"] = str(ROOT)
os.environ["ANIMATION_CLIPS_DIR"] = str(ROOT / "clips")
os.environ["ANIMATION_RIG_FILE"] = str(ROOT / "rig.fbx")
from app.core import paths  # noqa: E402
paths.init(ROOT)
from app.core import config, db  # noqa: E402
(ROOT / "config.json").write_text('{"packages":{"enabled":"movement,party,sleep"}}')
config.load(ROOT / "config.json")
db.init_schema()

from app.core import route_worker, timeutils, travel_engine  # noqa: E402
from app.core.db import get_connection  # noqa: E402
from app.core.game_time import GameTime  # noqa: E402
from app.core.nav_grid import RouteResult  # noqa: E402
from app.core.timeutils import set_game_factor, set_game_time  # noqa: E402
from app.models import character as ch, rules, terrain  # noqa: E402
from app.models.world import (_load_world_data, upsert_locations,  # noqa: E402
                              add_location, update_location_position)

set_game_factor(0)
set_game_time(GameTime.parse("Y0001-D001T12:00:00"))
MOTION = [1000.0]
timeutils.motion_time = lambda: MOTION[0]
timeutils.motion_rate = lambda: 1.0

A = add_location(name="Origin", description="fixture")["id"]
B = add_location(name="Home", description="fixture")["id"]
ISLE = add_location(name="Isle", description="fixture")["id"]
for loc, x, z in [(A, 0, 0), (B, 100, 0), (ISLE, 0, 200)]:
    update_location_position(loc, x, z)
_data = _load_world_data()
for _loc in _data["locations"]:
    _loc["map3d"] = {"boundary": [[-5, -5], [-5, 5], [5, 5], [5, -5]],
                     "boundary_openings": [{"edge": i, "at": .5, "width_m": 4,
                                            "type": "passage"} for i in range(4)]}
upsert_locations(_data["locations"], sync_world=True)
terrain.save_area({"kind": "deep_water",
                   "polygon": [[-40, 160], [40, 160], [40, 240], [-40, 240]], "z_order": 0})
# Only the rules this smoke sets are live.
_DISABLED_SHARED = [{"id": r["id"], "type": "info"} for r in rules.load_rules()]
rules.save_rules(_DISABLED_SHARED)

FAIL = [None]
SEARCHES = [0]
_REAL_RESULT = route_worker.route_result


def _fake_result(start, goal, ctx=None, **kw):
    SEARCHES[0] += 1
    if FAIL[0]:
        return RouteResult(None, 0, FAIL[0], "")
    return _REAL_RESULT(start, goal, ctx, **kw)


route_worker.route_result = _fake_result

FAILURES = []
CHECKED = 0


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'ok' if ok else 'FAIL'} {label}: {actual!r}" + ("" if ok else f" (expected {expected!r})"))
    if not ok:
        FAILURES.append(label)


def npc(name, loc=A, x=0.0, z=0.0, home=""):
    ch.save_character_profile(name, {"current_location": "", "is_sleeping": False}, create_new=True)
    if loc:
        ch.save_character_current_location(name, loc)
    ch.set_character_pos(name, x, z)
    ch.set_known_locations(name, [A, B, ISLE])
    if home:
        ch.save_character_config(name, {**ch.get_character_config(name), "home_location": home})


def has_journey(name):
    return isinstance((ch.get_character_profile(name) or {}).get("journey"), dict)


def states(name, kind):
    rows = get_connection().execute(
        "SELECT state_json FROM state_history WHERE character_name=?", (name,)).fetchall()
    return [json.loads(r[0]) for r in rows if json.loads(r[0]).get("type") == kind]


print("[U1] every worker failure is route_unavailable")
for f in ("crashed", "queue_timeout", "timeout", "unavailable"):
    name = f"u1_{f}"
    npc(name)
    FAIL[0] = f
    check(f"start_journey with {f}", travel_engine.start_journey(name, B), (None, "route_unavailable"))
    check(f"no journey stored ({f})", has_journey(name), False)
check("WORKER_FAILURES", sorted(getattr(route_worker, "WORKER_FAILURES", ())),
      ["crashed", "queue_timeout", "timeout", "unavailable"])

print("[U2] a real no-route stays no_route")
npc("u2")
FAIL[0] = "exhausted"
check("search failure exhausted", travel_engine.start_journey("u2", B), (None, "no_route"))
FAIL[0] = None
check("Isle behind water", travel_engine.start_journey("u2", ISLE), (None, "no_route"))
journey, reason = travel_engine.start_journey("u2", B)
check("B without the fake starts a journey", (journey is not None, reason), (True, ""))

print("[U3] a plan carries the verdict to the lock")
npc("u3")
FAIL[0] = "queue_timeout"
plan = travel_engine.plan_journey_route("u3", B)
check("plan.unavailable", getattr(plan, "unavailable", None), "queue_timeout")
check("plan.waypoints", getattr(plan, "waypoints", "missing"), None)
check("plan.ctx_sig is set", getattr(plan, "ctx_sig", None) is not None, True)
FAIL[0] = None
SEARCHES[0] = 0
check("start_journey adopts it", travel_engine.start_journey("u3", B, route_plan=plan),
      (None, "route_unavailable"))
check("no search under the lock", SEARCHES[0], 0)

print("[U4] move_character")
from app.core.movement_authority import move_character  # noqa: E402
npc("u4")
FAIL[0] = "crashed"
check("move_character", move_character("u4", B), {"status": "blocked", "reason": "route_unavailable"})
check("no journey", has_journey("u4"), False)

print("[U5] SetLocation stores nothing")
from app.plugins.context import PluginContext  # noqa: E402
from plugins.movement.skill_set_location import SetLocationSkill  # noqa: E402
set_location = SetLocationSkill({"enabled": True}, PluginContext("movement"))
npc("u5")
FAIL[0] = "unavailable"
answer = set_location.execute(json.dumps({"input": "Home", "agent_name": "u5"}))
check("the answer asks to try again", "cannot be worked out right now" in answer, True)
check("no travel_failed record", states("u5", "travel_failed"), [])
check("no journey", has_journey("u5"), False)
FAIL[0] = None
set_location.execute(json.dumps({"input": "Home", "agent_name": "u5"}))
check("asked again: a journey to B", (travel_engine.get_journey("u5") or {}).get("target"), B)

print("[U6] force rule applies nothing at the origin")
from app.core.periodic_jobs import _sub_force_rules  # noqa: E402
npc("u6", home=B)
rules.save_rules(_DISABLED_SHARED + [{
    "id": "home", "name": "Go home", "type": "force", "condition": "always",
    "character": "u6",
    "force_action": {"go_to": "home", "set_flags": {"is_sleeping": True}}}])
FAIL[0] = "unavailable"
_sub_force_rules()
check("not asleep", bool(ch.get_character_profile("u6").get("is_sleeping")), False)
check("still in A", ch.get_character_current_location("u6"), A)
check("no journey", has_journey("u6"), False)
check("no forced_action entry", states("u6", "forced_action"), [])
FAIL[0] = None
_sub_force_rules()
check("next tick: a journey to B", (travel_engine.get_journey("u6") or {}).get("target"), B)
check("next tick: not asleep", bool(ch.get_character_profile("u6").get("is_sleeping")), False)
rules.save_rules(_DISABLED_SHARED)

print("[U7] wanderers are neither turned into pool stock nor pooled")
from app.core import npc_actions, npc_pool, npc_spawn  # noqa: E402
POOLED = []
_saved = (npc_pool.pool_npc, npc_actions._in_chat, npc_spawn.random.random)
npc_pool.pool_npc = lambda n, reason="": POOLED.append((n, reason))
npc_actions._in_chat = lambda _n: False


def wanderer(name, loc, target, origin):
    npc(name, loc=loc, x=(100.0 if loc == B else 0.0))
    with_keys = ch.get_character_profile(name)
    with_keys.update(wander_target=target, wander_origin=origin)
    ch.save_character_profile(name, with_keys)


try:
    wanderer("u7a", A, B, A)
    npc_spawn.random.random = lambda: 0.9
    FAIL[0] = "timeout"
    check("a) _send_wanderer answers None", npc_spawn._send_wanderer("u7a", B), None)
    check("a) settle", npc_spawn._settle_wanderer("u7a"), False)
    check("a) pooled", POOLED, [])
    wanderer("u7b", B, B, A)
    npc_spawn.random.random = lambda: 0.1
    FAIL[0] = "unavailable"
    check("b) settle", npc_spawn._settle_wanderer("u7b"), False)
    check("b) pooled", POOLED, [])
    _p = ch.get_character_profile("u7b")
    check("b) the turn-around stays decided", (_p.get("wander_target"), _p.get("wander_origin")), (A, B))
    wanderer("u7c", A, ISLE, A)
    npc_spawn.random.random = lambda: 0.9
    FAIL[0] = None
    check("c) real no-route still pools", npc_spawn._settle_wanderer("u7c"), True)
    check("c) pooled", POOLED, [("u7c", "wanderer arrived")])
finally:
    npc_pool.pool_npc, npc_actions._in_chat, npc_spawn.random.random = _saved

print("[U8] a walk in the open")
from app.core import motion_orders  # noqa: E402
npc("u8", loc="", x=0.0, z=60.0)
FAIL[0] = "unavailable"
check("issue_walk", motion_orders.issue_walk("u8", 10.0, 60.0), (None, "route_unavailable"))
FAIL[0] = None
_order, _why = motion_orders.issue_walk("u8", 10.0, 60.0)
check("with the fake off", (_order is not None, _why), (True, "ok"))

print("[U9] a follower leaves its party only with a journey")
from app.core import party_engine  # noqa: E402
npc("u9l")
npc("u9f", home=B)
party_engine.add_to_party("u9l", "u9f")
check("fixture: u9f follows u9l", party_engine.is_party_follower("u9f"), True)
rules.save_rules(_DISABLED_SHARED + [{
    "id": "home9", "name": "Go home", "type": "force", "condition": "always",
    "character": "u9f", "force_action": {"go_to": "home"}}])
FAIL[0] = "unavailable"
_sub_force_rules()
check("still a follower", party_engine.is_party_follower("u9f"), True)
check("no journey", has_journey("u9f"), False)
FAIL[0] = None
_sub_force_rules()
check("next tick: left the party", party_engine.is_party_follower("u9f"), False)
check("next tick: a journey to B", (travel_engine.get_journey("u9f") or {}).get("target"), B)
rules.save_rules(_DISABLED_SHARED)

route_worker.route_result = _REAL_RESULT
print()
if FAILURES:
    print(f"FAILED {len(FAILURES)}/{CHECKED}: {FAILURES}")
    sys.exit(1)
print(f"PASS: {CHECKED} checks")
