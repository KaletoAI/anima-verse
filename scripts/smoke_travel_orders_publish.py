#!/usr/bin/env python3
"""Every journey publishes its travel order (plan E6 Task 2, decisions 2-5, 8,
8a and 13).

Usage: ./.venv/bin/python scripts/smoke_travel_orders_publish.py

Runs on the private fixture of smoke_walk_orders.py (which runs the one of
smoke_prop_action_runs.py: temporary storage and instance, ``paths.init(<tmp>)``
before every world import, no server, no model call). The motion clock is the
fixture's hand-set ``F.MOTION``. The walk-orders world (the location "Navhaus"
at (100, 0), x 94..106, z -7..4) stays; the travel world of this smoke lies
beside it, 60 m south, so the plan's line L runs at z = -60 (Z0) instead of
z = 0 — every number below is the plan's with z shifted by -60:

    loc-a  centre (0, -60),   square 10 m  -> x -5..5,   z -65..-55
    loc-b  centre (95, -60),  square 10 m  -> x 90..100, z -65..-55 (the target)
    loc-c  centre (-100, -60), square 10 m -> a third place (teleports, new targets)
    L      [[0, -60, 0], [100, -60, 100]], started_at_s 100, 1 m per second

so on L "inside loc-b" is exactly x >= 90 (the footprint test is inclusive),
and at tau seconds after the start the pure point is (tau, -60). A traveller
written by hand stands on the "ticker point" (25, -60) — the last point the
ticker wrote — while the clock says tau = 30.

The standoff step is ``travel_engine._DOOR_STANDOFF_M`` = 0.5 m at 84e54a1b7
(Task 1's commit, the base of this task). A refused or cancelled journey whose
point lies in loc-b steps back from it along its walked route in 0.5 m steps
until a point no longer derives loc-b: from x = 90.5, k = 1 gives 90.0 (still
inside, inclusive), k = 2 gives 89.5 (outside) -> (89.5, -60); from the goal
(100, -60) the first outside point is 100 - 21 * 0.5 = 89.5 as well.

Before-proofs: the cases marked "base" fail on 84e54a1b7 (the code before this
task) with the value named there; they were run with this very file against a
checkout of that commit (task report).

[P1]  ``start_journey`` from loc-a (0, -60) to loc-b at motion 100: exactly one
      live ``travel`` order for the traveller, its id = ``journey["order_id"]``,
      issued 100 (before the departure delay; no exit clip here), the journey
      stores ``cross_motion_s`` = None (no opening: the route aims at the rim
      point nearest to the start, (90, -60) on loc-b's west edge, so only its
      end point touches the footprint) and ``order_start.room_id`` = the stored
      room; ``order_seq`` + 1.
[P2]  Its arrival through the ticker (motion = start + t_cum[-1] + 0.5):
      revision 2, status ended, eta = flip = now; ORDER_TAIL_S (10 s) later
      out of the index.
[P3]  ``cancel_journey(reason="input")`` at tau 30 on L (ticker point (25, -60)):
      a cancel order with stand (30, -60), stored position (30, -60) (base:
      (25, -60)), the travel order no longer live. With at=(3, 4), snap: stand
      (3, 4), snap true. A door refusal (an enter block on loc-b, arrival at
      tau 100.5): the cancel stands on the standoff (89.5, -60), where the
      branch writes the figure.
[P6]  tau 90.5: the pure point (90.5, -60) lies in loc-b, so the cancel stands
      on (89.5, -60), the location is not loc-b and no write ever named loc-b
      (no entry cascade). A route entirely inside loc-b ([[91, -60, 0],
      [99, -60, 8]], refused): stand = the pure point (99, -60), location "".
      ``_shift_location_occupants``: loc-a moved by +10 m in z with a traveller
      of tau 3 stored at (3, -60) in it: stand = the shifted point (3, -50).
[V1]  A non-participant at tau 50: window [[45, -60, 45], [80, -60, 80]]
      (back 5 s, ahead 30 s), no waypoints, no cross_motion_s, eta = flip =
      deadline = 100 + 80 = 180, no target room or level.
[V2]  The traveller itself and its party follower: the whole route and the
      real eta 200; a non-follower: the window.
[V3]  ctx = (observer, fogged, visible ids, in_sight, veil) built by hand: a
      traveller at tau 3 (inside loc-a) whose row the observer's fog rejects
      (loc-a not visible): no order; the same observer with loc-a visible,
      standing somewhere else: the order.
[V5]  The worldmap of a watcher in loc-c (show_all): the traveller's row (in
      the open, another place than the watcher's) carries the travel order
      with its window — _order_seen would say False there, _row_passed True —
      and the profile loads of that row are the same with and without the
      order in the index.
[P4]  (a) a teleport ``save_character_current_location(name, loc-c)`` at tau 30:
      travel no longer live, a cancel with snap true and stand = the written
      position. (b) ``set_movement_target(name, loc-c)``: a cancel with stand
      (30, -60), stored (30, -60). (c) a stored journey without owner and
      without waypoints under a live travel order: get_journey leaves it
      stored, one tick drops the order (one warning), no position written, no
      cancel; the same journey WITH an owner: only retired (tail), no
      position, no cancel. (d) ``dropped`` of a journey without order_id at tau
      30: nothing published, stored (30, -60).
[P4e] Foreign writers: (a) ``apply_place_on_map`` to loc-c, (c) the pool's
      ``_end_journey``, (d) deleting the character: right after
      ``cancel_journey`` ``index_get(name) is None``, no cancel order, no write
      at (30, -60); (c) keeps (25, -60). (a) counts every position write of the
      figure (``set_character_pos`` and the raw ``_write_character_pos``):
      exactly one, the teleport's on loc-c's centre (-100, -60), and exactly
      one location change, loc-a -> loc-c (a stand write at (30, -60) would
      first derive "" from loc-a: a second change). (b) the slot move-in of npc_spawn
      passes write_pos=False, quiet=True, drop_now=True (checked on its call,
      like the other three). Before-proof with retire (no drop_now): the entry
      is still in the index.
[P8]  A live travel alone: _live_count() 0, heartbeat writes nothing, its
      publish leaves motion_alive_s alone; with a live walk: 1.
[P5]  A replaced journey (tau 30, ticker (25, -60)): the new journey's first
      waypoint is (30, -60) (base: (25, -60)), the old order ended without a
      cancel, exactly one live travel order with the new id. [P5c] stored
      loc-a, the pure point at tau 30 outside it: ``_start_point`` is asked with
      current_id "" (base: "loc-a").
[P5b] ``issue_walk`` at tau 30 to (30, -40) in the open: walk.start (30, -60)
      (base: (25, -60)), stored (30, -60), the travel order retired without a
      cancel, the walk live. To a point in loc-c: no_route, the journey and its
      order live on, (25, -60). A pair approach whose stayer travels: stayer
      stored on (30, -60), journey ended, no cancel, the pair order filed, the
      stayer's access (30, -60); a travelling walker: stored (30, -60) at once.
      A room change in the start location (a journey out of Navhaus r-a at
      (97, -1) westwards, tau 2: pure (95, -1), still in Navhaus): the stand
      point of the setter (104, 2), room r-up, journey ended, no cancel (with
      write_pos=True in that branch: (95, -1)). pure_pos and the stored point
      agree to 2 decimals (tau 30.123 -> (30.12, -60)). Stored loc-a, the
      pure point out in the open: a walk into the open is ok (base: no_route),
      start room "" level 0; at tau 3 (still in loc-a) start_of keeps the
      stored room.
[P7b] A journey published while the tick runs (after its query) stays live.
[P7c] A stored journey "ord-y" revision 1 issued 30 s ago, the index empty:
      one tick publishes "ord-y" revision 2 and stores order_revision 2, the
      position unchanged (the route starts in 5 s: it stands on its first
      point); issued 1.0 s ago (< RECONCILE_GRACE_S 2.0): nothing; under a
      live walk: nothing, one warning ([P7]); without order_id (issued =
      started 135 - exit 10 = 125, 5 s ago): back-filled and published.
[P7]  A live travel order whose journey was removed by a raw write: one tick
      drops it at once, one warning; a live order of another kind over a
      stored journey: one warning over three beats.
[M1]  The boot with a journey of before E6 (the keys start_journey stored at
      84e54a1b7: target, waypoints, started_at_s, speed_m_s, gait, entry_edge,
      journey_id): order_id, issued_motion_s, cross_motion_s and order_start
      (room "", level 0) back-filled, the order published, started_at_s
      unchanged; a game-clock journey is not published.
[M2]  The boot with order_id: the same id, revision + 1.
[M3]  A journey whose eta lay in the downtime: published, one tick later
      arrived, revision ended.
[M4]  _lift_and_publish of a journey replaced since its read: "gone", no
      back-fill on the new journey.
[M5]  A journey under a live free pair approach (what pair_orders.boot leaves):
      the boot publishes no travel order, the approach stays, the journey ends
      (e6_migration), the position unchanged, one warning; the same through the
      tick's net: nothing published.
[W1]  A party joiner with a live walk AND a journey of its own (the index
      holds one order per name, so the walk is the live one): both end
      through _cancel_joiner_journey, the walk with its cancel order.
[PR]  One parties read per worldmap request for the travel participants
      (plan E7 Task 7, review M4). The lens is an avatar A that takes part in
      no journey (without a lens ``visible()`` never reaches
      ``travel_participants``); N travellers (npc + ``give``, each a live
      travel order, no party). ``build_worldmap_payload(A, show_all=True)``
      reads ``party_engine._all_parties`` (counted by ``patch``) exactly
      THREE times, with N = 3 and with N = 6 alike — the sources, one by one:
        1. ``follower_slots()`` — the rows' ``follow`` field, one query;
        2. ``travel_pace_factor`` of the avatar's own row (A) through
           ``party_followers(A)`` -> ``get_party_of`` — one query;
        3. the one memo fill ``followers_by_leader()`` the first
           ``travel_participants`` of the request makes
           (``memo[("followers_all",)]``) — every later traveller reads the
           memo.
      Before-proof against 7e89e6a42 (the plan's base): its
      ``travel_participants`` (loaded from that commit as a throwaway module
      and put in place of today's) asks ``party_followers(name)`` once per
      traveller, so the same payload reads 2 + N: 5 and 8. When that module
      does not load against today's tree, a line "--" and no before-proof.
"""
import ast
import asyncio
import logging
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smoke_walk_orders as WO                                          # noqa: E402

F, MO, T, IE = WO.F, WO.MO, WO.T, WO.IE
from app.core import paths                                               # noqa: E402
paths.init(F.ROOT / "world")    # the fixture's private world, named here once more
from app.core import keyed_lock as KL                                    # noqa: E402
from app.core import room_stand                                          # noqa: E402
from app.core import travel_orders as TO                                 # noqa: E402
from app.models import character as C                                    # noqa: E402

REPO = Path(__file__).resolve().parents[1]
Z0 = -60.0
L = [[0.0, Z0, 0.0], [100.0, Z0, 100.0]]
FAILS: list = []
PUB: list = []                 # (kind, names, order_id, status) of every publication
WARN: list = []                # travel_orders warnings
_REAL_PUBLISH = MO.publish


def _recording_publish(order, **kw):
    PUB.append((order.get("kind"), list(kw.get("names") or []), order.get("order_id"),
                order.get("status")))
    return _REAL_PUBLISH(order, **kw)


MO.publish = _recording_publish


class _Warnings(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.WARNING:
            WARN.append(record.getMessage())


logging.getLogger("app.core.travel_orders").addHandler(_Warnings())


def check(label, actual, expected):
    ok = actual == expected
    print(("  ok   " if ok else "  FAIL ") + f"{label}: {actual!r}" + ("" if ok else f"  expected {expected!r}"))
    if not ok:
        FAILS.append(label)


def section(fn):
    print(f"[{fn.__name__}]")
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 — a section that breaks is a failure, the next one runs
        import traceback
        traceback.print_exc()
        FAILS.append(f"{fn.__name__}: {type(exc).__name__}: {exc}")
    return fn


def place(name, x, z, w=10.0):
    loc = F.W.add_location(name, "travel orders fixture")
    h = w / 2.0
    loc.update(pos_x=x, pos_z=z, map3d={"plan_width_m": w, "boundary": [[-h, -h], [h, -h], [h, h], [-h, h]]})
    F.W.upsert_location(loc, sync_world=True)
    return loc["id"]


W: dict = {}


def world():
    F.MOTION[0] = 100.0
    MO.boot()
    W["nav"] = WO.nav_world()
    W["a"] = place("loc-a", 0.0, Z0)
    W["b"] = place("loc-b", 95.0, Z0)
    W["c"] = place("loc-c", -100.0, Z0)
    F.places.invalidate()
    PUB.clear()
    WARN.clear()
    TO._WARNED.clear()


def npc(x, z):
    name = WO.npc((x, z))
    C.set_known_locations(name, [W["a"], W["b"], W["c"], W["nav"]])
    return name


def give(name, route=None, *, started=100.0, target=None, order=True, ticker=(25.0, Z0), **extra):
    """A journey written by hand (the ticker's input), lifted to its order
    like the boot does when ``order``."""
    journey = {"target": target or W["b"], "waypoints": [list(p) for p in (L if route is None else route)],
               "started_at_s": started, "speed_m_s": 1.0, "gait": "walk", "entry_edge": None,
               "journey_id": f"j-{name}", **extra}
    with KL.keyed_lock("character_profile", name):
        prof = C.get_character_profile(name)
        prof["journey"] = journey
        prof["movement_target"] = journey["target"]
        assert C.save_character_profile(name, prof)
    if order:
        assert TO._lift_and_publish(name, journey["journey_id"]) == "published"
    if ticker is not None:
        C._write_character_pos(name, *ticker)
    return journey


def pos(name):
    p = C.get_character_pos(name)
    return (p["x"], p["z"])


def stand_of(order):
    s = order["actors"][0]["stand"]
    return (s["x"], s["z"])


def kinds_for(name):
    return [k for k, names, _oid, _st in PUB if name in names]


@section
def P1_P2():
    world()
    name = npc(0.0, Z0)
    room = C.get_character_current_room(name)
    seq0 = MO.current_seq()
    journey, reason = T.start_journey(name, W["b"])
    check("P1 started", reason, "")
    order = MO.index_get(name)
    check("P1 one live travel order", (order or {}).get("kind"), "travel")
    check("P1 its id is the journey's", order["order_id"], journey["order_id"])
    check("P1 issued at 100", (journey["issued_motion_s"], order["issued_motion_s"]), (100.0, 100.0))
    check("P1 cross_motion_s stored (end point only -> None)", ("cross_motion_s" in journey, journey["cross_motion_s"]),
          (True, None))
    check("P1 order_start room = the stored room", journey["order_start"]["room_id"], room)
    check("P1 order_seq + 1", MO.current_seq(), seq0 + 1)
    check("P1 the travel order is not counted live", MO._live_count(), 0)
    end = journey["started_at_s"] + journey["waypoints"][-1][2] + 0.5
    F.MOTION[0] = end
    T.advance_all_journeys()
    order = MO.index_get(name)
    check("P2 arrived", C.get_character_current_location(name), W["b"])
    check("P2 revision ended", (order["revision"], order["status"]), (2, "ended"))
    check("P2 eta = flip = now", (order["eta_motion_s"], order["flip_motion_s"]), (round(end, 3), round(end, 3)))
    F.MOTION[0] = end + MO.ORDER_TAIL_S + 0.01
    check("P2 out of the index after the tail", MO.index_get(name), None)


@section
def P3():
    world()
    name = npc(0.0, Z0)
    give(name)
    F.MOTION[0] = 130.0
    PUB.clear()
    T.cancel_journey(name, reason="input")
    order = MO.index_get(name)
    check("P3 a cancel order", (order["kind"], kinds_for(name)), ("cancel", ["cancel"]))
    check("P3 stand = the pure point", stand_of(order), (30.0, Z0))
    check("P3 stored = the pure point (base: (25, -60))", pos(name), (30.0, Z0))
    check("P3 travel no longer live", TO._live_travel(name), None)
    other = npc(0.0, Z0)
    give(other)
    T.cancel_journey(other, reason="input", at=(3.0, 4.0), snap=True)
    order = MO.index_get(other)
    check("P3 at=(3, 4): stand and snap", (stand_of(order), order["snap"]), ((3.0, 4.0), True))
    from app.models.rules import add_rule, delete_rule
    rule = add_rule({"name": "closed", "type": "block", "action": "enter",
                     "target": {"scope": "location", "location_id": W["b"]},
                     "condition": "always", "message": "Closed."})
    try:
        door = npc(0.0, Z0)
        give(door)
        F.MOTION[0] = 200.5
        T.advance_all_journeys()
        order = MO.index_get(door)
        check("P3 door refusal: the cancel stands on the standoff", (order["kind"], stand_of(order)),
              ("cancel", (89.5, Z0)))
        check("P3 door refusal: written there", pos(door), (89.5, Z0))
        inner = npc(91.0, Z0)
        give(inner, [[91.0, Z0, 0.0], [99.0, Z0, 8.0]], ticker=None)
        F.MOTION[0] = 108.5
        T.advance_all_journeys()
        order = MO.index_get(inner)
        check("P6 route inside the target: stand = the pure point, no location",
              (stand_of(order), C.get_character_current_location(inner)), ((99.0, Z0), ""))
    finally:
        delete_rule(rule["id"])


@section
def P6():
    world()
    name = npc(0.0, Z0)
    give(name)
    F.MOTION[0] = 190.5
    entered = []
    real = C.save_character_current_location

    def spy(who, location, *a, **kw):
        if location == W["b"]:
            entered.append(who)
        return real(who, location, *a, **kw)
    with patch.object(C, "save_character_current_location", spy):
        T.cancel_journey(name, reason="input")
    check("P6 stand = the standoff (89.5, -60)", stand_of(MO.index_get(name)), (89.5, Z0))
    check("P6 stored there, not in loc-b", (pos(name), C.get_character_current_location(name) != W["b"]),
          ((89.5, Z0), True))
    check("P6 no write named loc-b", entered, [])
    shifted = npc(3.0, Z0)
    give(shifted, ticker=(3.0, Z0))
    F.MOTION[0] = 103.0
    F.W.update_location_position(W["a"], 0.0, Z0 + 10.0)
    order = MO.index_get(shifted)
    check("P6 shift: the cancel stands on the shifted point", (order["kind"], stand_of(order)),
          ("cancel", (3.0, Z0 + 10.0)))
    check("P6 shift: stored there", pos(shifted), (3.0, Z0 + 10.0))


def _ctx(observer, visible_ids):
    return (observer, True, set(visible_ids), lambda p: True, lambda loc, p: False)


@section
def V1_V3():
    world()
    traveller = npc(0.0, Z0)
    follower = npc(0.0, Z0)
    stranger = npc(0.0, Z0)
    from app.core.party_engine import add_to_party
    add_to_party(traveller, follower)
    give(traveller)
    F.MOTION[0] = 150.0
    ids = {W["a"], W["b"], W["c"], W["nav"]}
    order = MO.index_get(traveller)
    view = MO.for_observer(stranger, order, _ctx(stranger, ids))
    check("V1 window", view["travel"]["window"], [[45.0, Z0, 45.0], [80.0, Z0, 80.0]])
    check("V1 no waypoints, no cross", ("waypoints" in view["travel"], "cross_motion_s" in view["travel"]),
          (False, False))
    check("V1 eta = flip = deadline = 180",
          (view["eta_motion_s"], view["flip_motion_s"], view["deadline_motion_s"]), (180.0, 180.0, 180.0))
    check("V1 no target room or level", sorted(view["target"]), ["location_id"])
    own = MO.for_observer(traveller, order, _ctx(traveller, ids))
    check("V2 the traveller: whole route, eta 200",
          (own["travel"]["waypoints"], own["eta_motion_s"]), (L, 200.0))
    led = MO.for_observer(follower, order, _ctx(follower, ids))
    check("V2 the follower: whole route", led["travel"].get("waypoints"), L)
    check("V2 a non-follower: the window", "window" in view["travel"], True)
    near = npc(3.0, Z0)
    give(near, ticker=(3.0, Z0))
    F.MOTION[0] = 103.0
    order = MO.index_get(near)
    check("V3 row rejected by the fog: no order",
          MO.for_observer(stranger, order, _ctx(stranger, ids - {W["a"]})), None)
    check("V3 the row seen from another place: the order",
          (MO.for_observer(stranger, order, _ctx(stranger, ids)) or {}).get("kind"), "travel")


@section
def V5():
    world()
    from app.core.worldmap_payload import build_worldmap_payload
    watcher = npc(-100.0, Z0)
    traveller = npc(0.0, Z0)
    give(traveller)
    F.MOTION[0] = 130.0
    real = C.get_character_profile
    loads = []

    def counting(n, *a, **kw):
        if n == traveller:
            loads.append(n)
        return real(n, *a, **kw)

    def row_of():
        with patch.object(C, "get_character_profile", counting):
            payload = build_worldmap_payload(avatar_name=watcher, show_all=True)
        return next(r for r in payload["characters"] if r.get("name") == traveller)
    row = row_of()
    with_order = len(loads)
    check("V5 the row in another place carries the travel order",
          ((row.get("order") or {}).get("kind"), "window" in (row.get("order") or {}).get("travel", {})),
          ("travel", True))
    loads.clear()
    MO.drop(MO.index_get(traveller)["order_id"])
    row = row_of()
    check("V5 profile loads of the row unchanged by the order", len(loads), with_order)


@section
def P4():
    world()
    a = npc(0.0, Z0)
    give(a)
    F.MOTION[0] = 130.0
    C.save_character_current_location(a, W["c"])
    order = MO.index_get(a)
    check("P4a teleport: travel gone, a snapping cancel on the written point",
          (TO._live_travel(a), order["kind"], order["snap"], stand_of(order)),
          (None, "cancel", True, pos(a)))
    b = npc(0.0, Z0)
    give(b)
    C.set_movement_target(b, W["c"])
    check("P4b set_movement_target: cancel at (30, -60), stored there",
          (stand_of(MO.index_get(b)), pos(b)), ((30.0, Z0), (30.0, Z0)))
    for owned in (False, True):
        c = npc(0.0, Z0)
        extra = {"execution_kind": "party_intent", "execution_ref": "trip-x"} if owned else {}
        give(c, [], order=False, order_id=f"ord-c{owned}", **extra)
        geo = {"target": W["b"], "waypoints": L, "started_at_s": 100.0, "speed_m_s": 1.0,
               "order_id": f"ord-c{owned}"}
        MO.index_put(TO.order_of(c, geo, height_cm=170), [c])
        PUB.clear()
        WARN.clear()
        before = pos(c)
        if not owned:
            check("P4c get_journey leaves it stored", (T.get_journey(c), isinstance(
                C.get_character_profile(c).get("journey"), dict)), (None, True))
            T.advance_all_journeys()
            check("P4c the tick drops the order at once, one warning",
                  (MO.index_get(c), len([w for w in WARN if c in w])), (None, 1))
        else:
            T.get_journey(c)
            entry = MO._INDEX.get(c)
            check("P4c with owner: only retired (a tail)", (entry[0]["kind"], entry[1] is not None),
                  ("travel", True))
        check(f"P4c no position, no cancel (owner={owned})", (pos(c), kinds_for(c)), (before, []))
    d = npc(0.0, Z0)
    journey = give(d, order=False)
    seq = MO.current_seq()
    TO.dropped(d, journey)
    check("P4d no order: nothing published, stored on the pure point", (MO.current_seq(), pos(d)),
          (seq, (30.0, Z0)))


def _after_cancel(name):
    """Records index_get(name) right after every cancel_journey of name."""
    seen = []
    real = T.cancel_journey

    def spy(who, *a, **kw):
        out = real(who, *a, **kw)
        if who == name:
            seen.append(MO.index_get(name))
        return out
    return seen, patch.object(T, "cancel_journey", spy)


@section
def P4e():
    world()
    writes = []
    real_set = C.set_character_pos

    def spy_set(who, x, z, *a, **kw):
        writes.append((who, round(float(x), 2), round(float(z), 2)))
        return real_set(who, x, z, *a, **kw)
    from app.core import character_ops, npc_pool, state_events
    moves = []
    real_state = state_events.publish

    def spy_state(kind, who, *a, **kw):
        if kind == "location_changed":
            moves.append((who, kw.get("from_id"), kw.get("to_id")))
        return real_state(kind, who, *a, **kw)
    a = npc(0.0, Z0)
    give(a)
    F.MOTION[0] = 130.0
    PUB.clear()
    seen, spy = _after_cancel(a)
    raw_writes = []
    real_raw = C._write_character_pos

    def spy_raw(who, x, z, *a, **kw):
        raw_writes.append((who, round(float(x), 2), round(float(z), 2)))
        return real_raw(who, x, z, *a, **kw)
    with spy, patch.object(C, "set_character_pos", spy_set), \
            patch.object(C, "_write_character_pos", spy_raw), \
            patch.object(state_events, "publish", spy_state):
        asyncio.run(character_ops.apply_place_on_map(a, {"location_id": W["c"]}))
    check("P4e(a) teleport: out of the index right after cancel_journey", seen[:1], [None])
    check("P4e(a) exactly one leave: loc-a -> loc-c (no cascade from a stand write)",
          [m for m in moves if m[0] == a], [(a, W["a"], W["c"])])
    check("P4e(a) exactly one position write: the teleport's, on loc-c's centre",
          [w for w in writes + raw_writes if w[0] == a], [(a, -100.0, Z0)])
    check("P4e(a) no cancel, no write at (30, -60), placed in loc-c",
          ("cancel" in kinds_for(a), (a, 30.0, Z0) in writes, C.get_character_current_location(a)),
          (False, False, W["c"]))
    c = npc(0.0, Z0)
    give(c)
    PUB.clear()
    seen, spy = _after_cancel(c)
    with spy:
        npc_pool._end_journey(c)
    check("P4e(c) pool: dropped at once, no cancel, (25, -60) stays",
          (seen, kinds_for(c), pos(c)), ([None], [], (25.0, Z0)))
    d = npc(0.0, Z0)
    give(d)
    PUB.clear()
    seen, spy = _after_cancel(d)
    with spy:
        C.delete_character(d)
    check("P4e(d) delete: dropped at once, no cancel", (seen[:1], kinds_for(d)), ([None], []))
    # (b) and every one of the four: the call itself (review R3 W2 / R4 #2).
    wanted = {"app/core/character_ops.py": "apply_place_on_map", "app/core/npc_spawn.py": "_fill_bound_slot",
              "app/core/npc_pool.py": "_end_journey", "app/models/character.py": "_detach_journey"}
    for path, fn in wanted.items():
        tree = ast.parse((REPO / path).read_text())
        func = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and n.name == fn)
        calls = [n for n in ast.walk(func) if isinstance(n, ast.Call)
                 and getattr(n.func, "id", getattr(n.func, "attr", "")) == "cancel_journey"]
        kws = [{k.arg: getattr(k.value, "value", None) for k in call.keywords} for call in calls]
        check(f"P4e {fn}: write_pos=False, quiet=True, drop_now=True", kws,
              [{"write_pos": False, "quiet": True, "drop_now": True}])
    e = npc(0.0, Z0)
    give(e)
    T.cancel_journey(e, write_pos=False, quiet=True)
    check("P4e before-proof: retire alone keeps the entry in the index",
          (MO.index_get(e) or {}).get("kind"), "travel")


@section
def P8():
    world()
    name = npc(0.0, Z0)
    MO._write_alive(55.0)
    MO._last_alive[0] = None
    give(name)
    check("P8 a live travel alone: not counted", MO._live_count(), 0)
    check("P8 its publish left motion_alive_s alone", MO.read_alive(), 55.0)
    F.MOTION[0] = 130.0
    MO.heartbeat()
    check("P8 heartbeat writes nothing", MO.read_alive(), 55.0)
    walker = npc(-100.0, Z0 + 20.0)
    MO.index_put({"order_id": "ord-w", "kind": "walk", "status": "approaching"}, [walker])
    check("P8 with a live walk: 1", MO._live_count(), 1)


@section
def P5():
    world()
    name = npc(0.0, Z0)
    old = give(name)
    old_id = MO.index_get(name)["order_id"]
    F.MOTION[0] = 130.0
    PUB.clear()
    journey, reason = T.start_journey(name, W["c"])
    check("P5 replaced", reason, "")
    check("P5 first waypoint = the pure point (base: (25, -60))", tuple(journey["waypoints"][0][:2]), (30.0, Z0))
    order = MO.index_get(name)
    check("P5 one live travel order, the new id", (order["kind"], order["order_id"] == journey["order_id"],
                                                   order["order_id"] != old_id), ("travel", True, True))
    check("P5 no cancel for the old one", kinds_for(name), ["travel"])
    check("P5 old journey id differs", journey["journey_id"] != old["journey_id"], True)
    asked = []
    real = T._start_point

    def spy(who, current_loc, current_id):
        asked.append(current_id)
        return real(who, current_loc, current_id)
    other = npc(3.0, Z0)
    check("P5c stored in loc-a", C.get_character_current_location(other), W["a"])
    give(other, ticker=(3.0, Z0))
    with patch.object(T, "_start_point", spy):
        T.start_journey(other, W["c"])
    check("P5c _start_point asked with current_id '' (base: loc-a)", asked, [""])


@section
def P5b():
    world()
    with patch.object(T, "_bake_route", WO.straight_route):
        name = npc(0.0, Z0)
        give(name)
        F.MOTION[0] = 130.0
        PUB.clear()
        order, reason = MO.issue_walk(name, 30.0, -40.0)
        start = order["actors"][0]["start"] if order else {}
        check("P5b walk ok from the pure point (base: (25, -60))", (reason, (start.get("x"), start.get("z"))),
              ("ok", (30.0, Z0)))
        check("P5b stored there, the journey gone, no cancel, the walk live",
              (pos(name), T.get_journey(name), kinds_for(name), MO.index_get(name)["kind"]),
              ((30.0, Z0), None, ["walk"], "walk"))
        stay = npc(0.0, Z0)
        give(stay)
        order, reason = MO.issue_walk(stay, -100.0, Z0)
        check("P5b a walk into loc-c: no_route, the journey lives on",
              (reason, (MO.index_get(stay) or {}).get("kind"), pos(stay)), ("no_route", "travel", (25.0, Z0)))
        out = npc(3.0, Z0)
        give(out, ticker=(3.0, Z0))
        order, reason = MO.issue_walk(out, 30.0, -40.0)
        start = order["actors"][0]["start"] if order else {}
        check("P5b stored loc-a, pure point outside: ok, room '' level 0 (base: no_route)",
              (reason, start.get("room_id"), start.get("level")), ("ok", "", 0))
        inside = npc(3.0, Z0)
        room = C.get_character_current_room(inside)
        give(inside, ticker=(3.0, Z0))
        F.MOTION[0] = 103.0
        here = MO.start_of(inside)
        check("P5b pure point still in loc-a: the stored room", (here["location_id"], here["room_id"]),
              (W["a"], room))
        F.MOTION[0] = 130.123
        exact = npc(0.0, Z0)
        give(exact)
        check("P5b pure_pos rounds to 2 decimals", TO.pure_pos(exact), (30.12, Z0))
        T.cancel_journey(exact, reason="input")
        check("P5b ... and the stored point is the same", pos(exact), (30.12, Z0))
        F.MOTION[0] = 130.0
        (F.ROOT / "clips").mkdir(parents=True, exist_ok=True)
        WO.Walks.walk_hug(None)
        for travelling in ("stayer", "walker"):
            inviter, invitee = npc(30.0, Z0 + 6.0), npc(30.0, Z0 + 6.0)
            mover = inviter if travelling == "stayer" else invitee
            give(mover)
            invite_id = IE.create_invite(inviter, invitee, "walk-hug")
            assert IE._set_invite_status(invite_id, "answering", expected_status="pending")
            from app.core import pair_orders
            PUB.clear()
            approach, why = pair_orders.issue_approach(IE.get_invite(invite_id))
            check(f"P5b pair, travelling {travelling}: ok", why, "ok")
            check(f"P5b pair, travelling {travelling}: stored (30, -60) at once, journey ended, no cancel",
                  (pos(mover), T.get_journey(mover), "cancel" in kinds_for(mover)), ((30.0, Z0), None, False))
            check(f"P5b pair, travelling {travelling}: no travel order left",
                  (MO.index_get(mover) or {}).get("kind"), "pair")
            if travelling == "stayer":
                access = next(a for a in approach["actors"] if a["name"] == mover)["access"]
                check("P5b the stayer's access is (30, -60)", (access["x"], access["z"]), (30.0, Z0))
            IE.cancel_invite(invite_id)
    # A room change in the start location (Navhaus r-a, westwards, tau 2).
    for forced in (False, True):
        F.MOTION[0] = 100.0
        mover = WO.npc((97.0, -1.0), W["nav"], "r-a")
        C.set_known_locations(mover, [W["a"], W["nav"]])
        give(mover, [[97.0, -1.0, 0.0], [0.0, -1.0, 97.0]], target=W["a"], ticker=(97.0, -1.0))
        F.MOTION[0] = 102.0
        PUB.clear()
        real = T.cancel_journey

        def forcing(*a, **kw):
            if forced:
                kw["write_pos"] = True
            return real(*a, **kw)
        from app.core.movement_authority import move_character
        with patch.object(room_stand, "free_stand_point", WO.pin_up_stand), \
                patch.object(T, "cancel_journey", forcing):
            result = move_character(mover, W["nav"], "r-up", timed=True)
        if not forced:
            check("P5b room change in the start location: the setter's stand point, r-up, journey ended",
                  (result["status"], pos(mover), C.get_character_current_room(mover), T.get_journey(mover)),
                  ("arrived", (104.0, 2.0), "r-up", None))
            check("P5b room change: no cancel, the walk live", (kinds_for(mover), MO.index_get(mover)["kind"]),
                  (["walk"], "walk"))
        else:
            check("P5b room change before-proof, write_pos=True: the old start (95, -1)", pos(mover),
                  (95.0, -1.0))


@section
def P7():
    world()
    first = npc(0.0, Z0)
    give(first)
    second = npc(0.0, Z0)
    real = C.list_active_journeys

    def late(*a, **kw):
        rows = real(*a, **kw)
        if not T.get_journey(second):
            give(second, ticker=None)
        return rows
    F.MOTION[0] = 130.0
    with patch.object(C, "list_active_journeys", late):
        T.advance_all_journeys()
    check("P7b a journey published during the tick stays live", (MO.index_get(second) or {}).get("kind"),
          "travel")
    gone = npc(0.0, Z0)
    give(gone)
    with KL.keyed_lock("character_profile", gone):
        prof = C.get_character_profile(gone)
        prof.pop("journey", None)
        prof["movement_target"] = ""
        C.save_character_profile(gone, prof)
    WARN.clear()
    T.advance_all_journeys()
    check("P7 journey removed raw: dropped at once, one warning",
          (MO.index_get(gone), len([w for w in WARN if gone in w])), (None, 1))
    under = npc(0.0, Z0)
    give(under, order=False)
    MO.index_put({"order_id": "ord-walk", "kind": "walk", "status": "approaching", "actors": [{"name": under}]},
                 [under])
    WARN.clear()
    for beat in range(3):
        F.MOTION[0] = 131.0 + beat
        T.advance_all_journeys()
    check("P7 another kind over a journey: one warning over three beats",
          len([w for w in WARN if under in w]), 1)
    check("P7c ... and nothing overwritten", MO.index_get(under)["kind"], "walk")


@section
def P7c():
    world()
    F.MOTION[0] = 130.0
    name = npc(0.0, Z0)
    give(name, started=135.0, order=False, ticker=(0.0, Z0), order_id="ord-y", order_revision=1,
         issued_motion_s=100.0, order_start={"room_id": "", "level": 0, "y": 0.0}, cross_motion_s=None)
    T.advance_all_journeys()
    order = MO.index_get(name)
    check("P7c published again: ord-y revision 2", (order["order_id"], order["revision"]), ("ord-y", 2))
    check("P7c order_revision 2 stored, position unchanged",
          (C.get_character_profile(name)["journey"]["order_revision"], pos(name)), (2, (0.0, Z0)))
    fresh = npc(0.0, Z0)
    give(fresh, started=135.0, order=False, ticker=(0.0, Z0), order_id="ord-z", order_revision=1,
         issued_motion_s=129.0)
    T.advance_all_journeys()
    check("P7c inside the grace: nothing", MO.index_get(fresh), None)
    old = npc(0.0, Z0)
    # Before E6 the issue second is started_at_s - exit_s = 135 - 10 = 125,
    # 5 s ago (past the grace); the route still waits for its start.
    give(old, started=135.0, order=False, ticker=(0.0, Z0), exit_s=10.0)
    T.advance_all_journeys()
    stored = C.get_character_profile(old)["journey"]
    check("P7c without order_id: back-filled and published",
          ((MO.index_get(old) or {}).get("order_id"), bool(stored.get("order_id"))), (stored.get("order_id"), True))


@section
def M1_M4():
    world()
    pre = npc(0.0, Z0)
    give(pre, order=False, ticker=(0.0, Z0))
    clock = npc(0.0, Z0)
    with KL.keyed_lock("character_profile", clock):
        prof = C.get_character_profile(clock)
        prof["journey"] = {"target": W["b"], "waypoints": L, "started_at_game": "Y0001-D001T12:00:00",
                           "journey_id": "j-clock"}
        prof["movement_target"] = W["b"]
        C.save_character_profile(clock, prof)
    again = npc(0.0, Z0)
    give(again)
    first_id = MO.index_get(again)["order_id"]
    F.MOTION[0] = 100.0
    MO.boot()
    stored = C.get_character_profile(pre)["journey"]
    check("M1 back-filled", (bool(stored.get("order_id")), stored.get("issued_motion_s"),
                             stored.get("order_start", {}).get("room_id"), stored.get("order_start", {}).get("level"),
                             "cross_motion_s" in stored), (True, 100.0, "", 0, True))
    check("M1 published, started_at_s unchanged",
          ((MO.index_get(pre) or {}).get("order_id") == stored.get("order_id"), stored["started_at_s"]),
          (True, 100.0))
    check("M1 a game-clock journey is not published", MO.index_get(clock), None)
    order = MO.index_get(again)
    check("M2 the same id, revision 2", (order["order_id"], order["revision"]), (first_id, 2))
    late = npc(0.0, Z0)
    give(late, started=-500.0, order=False)
    F.MOTION[0] = 100.0
    MO.boot()
    check("M3 published after the downtime", (MO.index_get(late) or {}).get("kind"), "travel")
    T.advance_all_journeys()
    order = MO.index_get(late)
    check("M3 arrived on the first beat", (C.get_character_current_location(late), order["status"]),
          (W["b"], "ended"))
    swap = npc(0.0, Z0)
    give(swap, order=False)
    with KL.keyed_lock("character_profile", swap):
        prof = C.get_character_profile(swap)
        prof["journey"] = dict(prof["journey"], journey_id="j-new")
        C.save_character_profile(swap, prof)
    check("M4 replaced since the read: gone", TO._lift_and_publish(swap, f"j-{swap}"), "gone")
    check("M4 no back-fill on the new journey", "order_id" in C.get_character_profile(swap)["journey"], False)


@section
def M5():
    world()
    stayer = npc(0.0, Z0)
    give(stayer, order=False)
    approach = {"order_id": "ord-pair", "kind": "pair", "status": "approaching", "target": {},
                "actors": [{"name": stayer, "sequence": []}]}
    MO.index_put(approach, [stayer])
    before = pos(stayer)
    WARN.clear()
    PUB.clear()
    TO.boot()
    check("M5 boot: no travel order, the approach stays", (kinds_for(stayer), MO.index_get(stayer)["order_id"]),
          ([], "ord-pair"))
    check("M5 journey ended, position unchanged, one warning",
          (T.get_journey(stayer), pos(stayer), len([w for w in WARN if stayer in w])), (None, before, 1))
    other = npc(0.0, Z0)
    give(other, order=False)
    MO.index_put(dict(approach, actors=[{"name": other, "sequence": []}]), [other])
    PUB.clear()
    F.MOTION[0] = 130.0
    T.advance_all_journeys()
    check("M5 the tick's net: nothing published", [k for k in kinds_for(other) if k == "travel"], [])


@section
def W1():
    world()
    from app.core import party_engine
    with patch.object(T, "_bake_route", WO.straight_route):
        name = npc(-100.0, Z0 + 20.0)
        order, reason = MO.issue_walk(name, -100.0, Z0 + 25.0)
        assert reason == "ok", reason
        # The index holds one order per name: the walk is the live one, the
        # journey (written after it) has none of its own.
        give(name, order=False, ticker=None)
    PUB.clear()
    party_engine._cancel_joiner_journey(name)
    check("W1 walk and journey both end (the walk's cancel order)",
          (kinds_for(name), T.get_journey(name), MO._index_walk(name), TO._live_travel(name)),
          (["cancel"], None, None, None))


BASE_REV = "7e89e6a42"


def _head_motion_orders():
    """``app/core/motion_orders.py`` of BASE_REV as a throwaway module, or None
    (read-only: ``git show`` into a temp directory, never into the tree)."""
    import importlib.util
    import subprocess
    import tempfile
    try:
        out = subprocess.run(["git", "show", f"{BASE_REV}:app/core/motion_orders.py"],
                             cwd=str(REPO), capture_output=True, text=True, timeout=60)
        if out.returncode != 0 or not out.stdout:
            print(f"  --  {BASE_REV}:app/core/motion_orders.py unavailable — no before-proof")
            return None
        path = Path(tempfile.mkdtemp(prefix="mo-head-")) / "mo_head.py"
        path.write_text(out.stdout, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("mo_head", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception as e:  # noqa: BLE001 — no before-proof then
        print(f"  --  {BASE_REV}:app/core/motion_orders.py does not load ({e!r})")
        return None


@section
def PR():
    world()
    from app.core import party_engine
    from app.core.worldmap_payload import build_worldmap_payload
    lens = npc(-100.0, Z0)
    travellers = [npc(0.0, Z0) for _ in range(3)]
    for name in travellers:
        give(name)
    F.MOTION[0] = 130.0
    real = party_engine._all_parties
    reads = []

    def counting():
        reads.append(1)
        return real()

    def payload_reads():
        reads.clear()
        with patch.object(party_engine, "_all_parties", counting):
            build_worldmap_payload(avatar_name=lens, show_all=True)
        return len(reads)

    def live():
        return sum(1 for n in travellers if TO._live_travel(n))

    head = _head_motion_orders()
    check("PR 3 travellers live", live(), 3)
    check("PR 3 travellers: parties read 3 times", payload_reads(), 3)
    if head is not None:
        with patch.object(MO, "travel_participants", head.travel_participants):
            check(f"PR before-proof {BASE_REV}, 3 travellers: 2 + 3", payload_reads(), 5)
    more = [npc(0.0, Z0) for _ in range(3)]
    for name in more:
        give(name)
    travellers.extend(more)
    check("PR 6 travellers live", live(), 6)
    check("PR 6 travellers: parties read 3 times", payload_reads(), 3)
    if head is not None:
        with patch.object(MO, "travel_participants", head.travel_participants):
            check(f"PR before-proof {BASE_REV}, 6 travellers: 2 + 6", payload_reads(), 8)


print(f"\n{'OK' if not FAILS else 'FAILED'}: {len(FAILS)} failed")
for f in FAILS:
    print("  -", f)
sys.exit(1 if FAILS else 0)
