#!/usr/bin/env python3
"""Followers walk behind a FREELY walking avatar leader (plan E7 Task 7,
decision 7): every accepted ``POST /play/pos`` report of a party leader goes to
``party_trail.note_report``, which keeps the leader's trail and writes the free
followers onto their formation slots.

Usage: ./.venv/bin/python scripts/smoke_party_free_leader.py

Runs on the private fixture of smoke_walk_orders.py (temporary storage and
instance, ``paths.init(<tmp>)`` before every world import, no server, no model
call). Every section builds a fresh party in a fresh location and deletes the
location again. The plan's numbers are in a square around the origin; here
that square lies 300 m south (Z2 = -300, away from every other fixture of
this world) — every number below is the plan's with z shifted by -300:

    loc  centre (0, -300), square 20 m -> x -10..10, z -310..-290, one room
         "r" with a hull over the whole square (layout x -10, y -10, w 20, d 20)

The formation (``motion_orders.formation_slot``): slot i stands back = 1.2 *
(i // 2 + 1) metres back along the leader's trail, side = +0.6 (even i) /
-0.6 (odd i) along the left normal n = (-d_z, d_x) of the segment there.
``heading`` (the report's facing (sin, cos)) is the direction for a trail
without a segment. Every point below lies in loc; the leader L is written on
the reported point before each report (as the route writes it), F0 and F1
are its followers in slot order, all in room "r".

[P1]  (0, 0) tick, (0, 3) tick, (0, 6) stop, each with heading (0, 1):
      the trail (0,0) -> (0,3) -> (0,6), d = (0, 1), n = (-1, 0); 1.2 back
      from (0, 6) is (0, 4.8), side +-0.6 along n -> F0 (-0.6, 4.8), F1
      (0.6, 4.8) +- 0.01 (the stop settles: free — distance to the leader
      sqrt(0.36 + 1.44) = 1.342 >= MATE_CLEAR_M 0.70, to each other 1.2).
      Each call returns 2; counters: reports 3, writes 6.
[P2]  A character without a party reports: 0, nothing written.
[P3]  A point closer than 0.25 m to the trail's last point is not pushed:
      (0, 0) tick then (0, 0.1) tick -> the trail keeps 1 point (and the
      second report writes nothing: 0.1 < 0.25 from the last write).
[P4]  After [P1], a jump (0, 6) -> (40, 6) (34 m > SNAP_M 10) tick without a
      heading: a NEW trail [(40, 6)] — one point —, F0 on
      ``slot_point([], (40, 6), 0, heading=None)``: no segment -> +x, n =
      (0, 1) -> (38.8, 6.6), out in the open like the leader (location "").
[P5]  ``leave_party(L)`` disbands the party and forgets L's trail: no state
      left for L; re-formed, the first report (a stop) writes nothing.
[P6]  A follower reporting through ``/play/pos`` is refused 403
      ``party_follower`` (unchanged).
[P7]  (0, 0) tick (2), then F0 sits (``place`` set): (0, 3) tick -> 1 (only
      F1), F0's pos and place unchanged; F0 gets up, a live walk order in
      the index: (0, 6) tick -> 1; the order gone, F0 asleep: (0, 9) tick ->
      1.
[P8]  After [P1] (the last write: a settle at (0, 6)): an ``action`` at
      (0, 6) -> 0, a second ``stop`` at (0, 6) -> 0, a ``tick`` at (0, 6.1)
      (0.1 m < 0.25 m) -> 0; the followers did not move.
[P9]  ``sync_topics.notify`` recorded: the three reports of [P1] give exactly
      ONE ``presence`` signal from ``party_settled`` (at the stop), to
      ``AtLocation(loc)`` and the party's avatars (L, F0, F1), no data; [P8]
      gives none.
[P10] A fresh leader's first report is a stop at (0, 0): 0, F0/F1 unchanged,
      no presence signal; the same for a first ``action`` and a first
      ``room``. A first ``stop`` counts as settled (review I2: a leader
      standing and turning sends ``stop`` after ``stop`` at one point):
      a SECOND stop at (0, 0) right after it is 0 as well.
[P11] A fresh leader's first report is a tick at (0, 0) with heading
      (0, 1): 2; the trail has no segment -> d = (0, 1), n = (-1, 0), back
      1.2 -> (0, -1.2), side +0.6 * n for slot 0, -0.6 * n for slot 1 ->
      F0 (-0.6, -1.2), F1 (0.6, -1.2) +- 0.01 (without the heading they
      would line up along -x).
[P12] (0, 0) tick, (0, 3) tick; F0 and F1 sit; (0, 6) stop -> 0 (both
      skipped, the state is "settled at (0, 6)"); a second stop at (0, 6)
      -> 0 without a second pass: ``_move_party_followers`` is called exactly
      once for the two stops.
[P13] A fresh leader's first report is a ``room`` at (0, 0) (only a stop
      counts as settled): 0; then a ``stop`` at the same point settles —
      the trail is the one point (0, 0), the heading (0, 1) gives d = (0, 1),
      n = (-1, 0), so as in [P11] F0 (-0.6, -1.2), F1 (0.6, -1.2) +- 0.01,
      the call returns 2.
"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smoke_walk_orders as WO                                          # noqa: E402

F, MO, T = WO.F, WO.MO, WO.T
from app.core import paths                                               # noqa: E402
paths.init(F.ROOT / "world")    # the fixture's private world, named here once more
from app.core import hot_path_stats as HP                                # noqa: E402
from app.core import keyed_lock as KL                                    # noqa: E402
from app.core import party_engine as P                                   # noqa: E402
from app.core import sync_topics as ST                                   # noqa: E402
from app.models import character as C                                    # noqa: E402

Z2 = -300.0
FAILS: list = []
W: dict = {}
UP = (0.0, 1.0)


def check(label, actual, expected):
    ok = actual == expected
    print(("  ok   " if ok else "  FAIL ") + f"{label}: {actual!r}" + ("" if ok else f"  expected {expected!r}"))
    if not ok:
        FAILS.append(label)


def near(label, actual, expected, eps=0.01):
    ok = all(abs(a - e) <= eps for a, e in zip(actual, expected))
    print(("  ok   " if ok else "  FAIL ") + f"{label}: {actual!r}" + ("" if ok else f"  expected {expected!r}"))
    if not ok:
        FAILS.append(label)


def section(fn):
    print(f"[{fn.__name__}]")
    try:
        from app.core import party_trail  # noqa: F401 — red before the module exists
        fn()
    except Exception as exc:  # noqa: BLE001 — a section that breaks is a failure, the next one runs
        import traceback
        traceback.print_exc()
        FAILS.append(f"{fn.__name__}: {type(exc).__name__}: {exc}")
    finally:
        if W.get("loc"):
            F.W.delete_location(W.pop("loc"))
            F.places.invalidate()
    return fn


def setup(followers=2):
    """loc with its room "r", a leader at (0, 0) and its followers."""
    F.MOTION[0] = 100.0
    MO.boot()
    loc = F.W.add_location("free-lead", "party free leader fixture", rooms=[
        {"id": "r", "name": "Room", "layout": {"x": -10, "y": -10, "w": 20, "d": 20, "level": 0}}])
    loc.update(pos_x=0.0, pos_z=Z2, map3d={"plan_width_m": 20.0,
                                           "boundary": [[-10, -10], [10, -10], [10, 10], [-10, 10]]})
    F.W.upsert_location(loc, sync_world=True)
    F.places.invalidate()
    W["loc"] = loc["id"]
    leader = WO.npc((0.0, Z2), loc["id"], "r")
    fs = [WO.npc((-6.0 + 3.0 * k, Z2 - 6.0), loc["id"], "r") for k in range(followers)]
    for f in fs:
        assert P.add_to_party(leader, f), f
    return leader, fs


def report(leader, x, z, reason, heading=UP, loc=None):
    """The route's two steps: write the leader's point, then note the report."""
    from app.core import party_trail
    C.set_character_pos(leader, x, z + Z2)
    return party_trail.note_report(leader, x, z + Z2, reason, W["loc"] if loc is None else loc,
                                   heading=heading)


def pos(name):
    p = C.get_character_pos(name)
    return (p["x"], round(p["z"] - Z2, 3))


def counters():
    return dict(HP._counts.get("client_exec_follow", {}))


def sit(name, on=True):
    with KL.keyed_lock("character_profile", name):
        prof = C.get_character_profile(name)
        if on:
            prof["place"] = {"id": "smoke-seat", "slot": 0, "room_id": "r"}
        else:
            prof.pop("place", None)
        assert C.save_character_profile(name, prof)


def p1(leader):
    return [report(leader, 0.0, 0.0, "tick"), report(leader, 0.0, 3.0, "tick"),
            report(leader, 0.0, 6.0, "stop")]


@section
def P1():
    leader, (f0, f1) = setup()
    before = counters()
    check("P1 each call writes both followers", p1(leader), [2, 2, 2])
    near("P1 F0 behind-left of (0, 6)", pos(f0), (-0.6, 4.8))
    near("P1 F1 behind-right of (0, 6)", pos(f1), (0.6, 4.8))
    after = counters()
    check("P1 counters: reports 3, writes 6",
          (after.get("reports", 0) - before.get("reports", 0), after.get("writes", 0) - before.get("writes", 0)),
          (3, 6))


@section
def P2():
    from app.core import party_trail
    leader, _ = setup(followers=0)
    other = WO.npc((5.0, Z2 + 5.0), W["loc"], "r")
    was = pos(other)
    check("P2 no party: 0", report(leader, 0.0, 0.0, "tick"), 0)
    check("P2 nothing written", pos(other), was)
    check("P2 no trail kept", leader in party_trail._trails, False)


@section
def P3():
    from app.core import party_trail
    leader, _ = setup()
    report(leader, 0.0, 0.0, "tick")
    check("P3 one trail point", len(party_trail._trails[leader]), 1)
    check("P3 0.1 m on: nothing written", report(leader, 0.0, 0.1, "tick"), 0)
    check("P3 the trail did not grow", len(party_trail._trails[leader]), 1)


@section
def P4():
    from app.core import party_trail
    leader, (f0, f1) = setup()
    p1(leader)
    check("P4 the jump writes both", report(leader, 40.0, 6.0, "tick", heading=None, loc=""), 2)
    check("P4 a new trail of one point", party_trail._trails[leader], [(40.0, 6.0 + Z2)])
    near("P4 F0 on slot_point([], (40, 6), 0)", pos(f0), (38.8, 6.6))
    near("P4 F1 on slot_point([], (40, 6), 1)", pos(f1), (38.8, 5.4))


@section
def P5():
    from app.core import party_trail
    leader, (f0, f1) = setup()
    p1(leader)
    P.leave_party(leader)
    check("P5 the trail is forgotten", (leader in party_trail._trails, leader in party_trail._last),
          (False, False))
    assert P.add_to_party(leader, f0) and P.add_to_party(leader, f1)
    was = (pos(f0), pos(f1))
    check("P5 re-formed: a first stop writes nothing", report(leader, 0.0, 8.0, "stop"), 0)
    check("P5 the followers did not move", (pos(f0), pos(f1)), was)


@section
def P6():
    from fastapi import HTTPException
    from app.routes import play
    leader, (f0, _f1) = setup()
    try:
        play._play_pos_report(f0, {"x": 1.0, "z": Z2, "reason": "tick"})
        got = "accepted"
    except HTTPException as exc:
        got = (exc.status_code, (exc.detail or {}).get("reason"))
    check("P6 a follower's own report", got, (403, "party_follower"))


@section
def P7():
    leader, (f0, f1) = setup()
    check("P7 first tick", report(leader, 0.0, 0.0, "tick"), 2)
    sit(f0)
    was = (pos(f0), C.get_character_profile(f0).get("place"))
    check("P7 F0 sits: only F1", report(leader, 0.0, 3.0, "tick"), 1)
    check("P7 F0's pos and place unchanged", (pos(f0), C.get_character_profile(f0).get("place")), was)
    sit(f0, on=False)
    MO.index_put({"order_id": "ord-smoke-walk", "kind": "walk", "status": "approaching"}, [f0])
    was = pos(f0)
    check("P7 F0 walks: only F1", report(leader, 0.0, 6.0, "tick"), 1)
    check("P7 F0 unchanged", pos(f0), was)
    with MO._INDEX_LOCK:
        MO._INDEX.pop(f0, None)
    C.set_is_sleeping(f0, True)
    was = pos(f0)
    check("P7 F0 asleep: only F1", report(leader, 0.0, 9.0, "tick"), 1)
    check("P7 F0 unchanged", pos(f0), was)


@section
def P8_P9():
    leader, (f0, f1) = setup()
    calls = []
    real = ST.notify

    def recording(topics, *, to):
        calls.append((topics, to))
        return real(topics, to=to)

    def settled():
        return [(t, to) for t, to in calls
                if t == "presence" and isinstance(to, list) and len(to) == 2
                and to[0] == ST.AtLocation(W["loc"]) and isinstance(to[1], ST.Avatars)]

    with patch.object(ST, "notify", recording):
        p1(leader)
        check("P9 one presence signal at the stop",
              [(t, to[0], sorted(to[1].names)) for t, to in settled()],
              [("presence", ST.AtLocation(W["loc"]), sorted([leader, f0, f1]))])
        calls.clear()
        was = (pos(f0), pos(f1))
        check("P8 an action at the settled point", report(leader, 0.0, 6.0, "action"), 0)
        check("P8 a second stop", report(leader, 0.0, 6.0, "stop"), 0)
        check("P8 a tick 0.1 m on", report(leader, 0.0, 6.1, "tick"), 0)
        check("P8 the followers did not move", (pos(f0), pos(f1)), was)
        check("P9 [P8] gives no presence signal", settled(), [])


@section
def P10():
    from app.core import party_trail
    leader, (f0, f1) = setup()
    calls = []
    real = ST.notify

    def recording(topics, *, to):
        calls.append((topics, to))
        return real(topics, to=to)

    was = (pos(f0), pos(f1))
    with patch.object(ST, "notify", recording):
        for reason in ("stop", "action", "room"):
            party_trail.forget(leader)
            check(f"P10 a first {reason}: 0", report(leader, 0.0, 0.0, reason), 0)
        party_trail.forget(leader)
        check("P10 a first stop: 0", report(leader, 0.0, 0.0, "stop"), 0)
        check("P10 a second stop at the same point: 0", report(leader, 0.0, 0.0, "stop"), 0)
    check("P10 the followers did not move", (pos(f0), pos(f1)), was)
    check("P10 no party_settled signal",
          [1 for t, to in calls if isinstance(to, list) and len(to) == 2
           and to[0] == ST.AtLocation(W["loc"]) and isinstance(to[1], ST.Avatars)], [])


@section
def P11():
    leader, (f0, f1) = setup()
    check("P11 a first tick writes both", report(leader, 0.0, 0.0, "tick"), 2)
    near("P11 F0 behind-left along the heading", pos(f0), (-0.6, -1.2))
    near("P11 F1 behind-right along the heading", pos(f1), (0.6, -1.2))


@section
def P12():
    leader, (f0, f1) = setup()
    report(leader, 0.0, 0.0, "tick")
    report(leader, 0.0, 3.0, "tick")
    sit(f0)
    sit(f1)
    with patch.object(T, "_move_party_followers", wraps=T._move_party_followers) as moved:
        check("P12 the stop skips both", report(leader, 0.0, 6.0, "stop"), 0)
        check("P12 a second stop", report(leader, 0.0, 6.0, "stop"), 0)
    check("P12 one pass for the two stops", moved.call_count, 1)


@section
def P13():
    leader, (f0, f1) = setup()
    check("P13 a first room: 0", report(leader, 0.0, 0.0, "room"), 0)
    check("P13 then a stop at the same point settles both", report(leader, 0.0, 0.0, "stop"), 2)
    near("P13 F0 behind-left along the heading", pos(f0), (-0.6, -1.2))
    near("P13 F1 behind-right along the heading", pos(f1), (0.6, -1.2))


print(f"\n{'OK' if not FAILS else 'FAILED'}: {len(FAILS)} failed")
for f in FAILS:
    print("  -", f)
sys.exit(1 if FAILS else 0)
