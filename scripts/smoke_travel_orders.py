#!/usr/bin/env python3
"""Travel orders, pure parts (plan E6 Task 1, decisions 2-4, 10 and 11).

Usage: ./.venv/bin/python scripts/smoke_travel_orders.py

No server, no world, no model call: the storage is a temporary directory
(``paths.init(<tmp>)`` before any world-DB import), and the only catalog read
is the shipped pose catalog (``pose_catalog.group_of``). Motion seconds are
plain numbers.

[J]  ``travel_engine.journey_state`` against the ``journeyState`` cases of
     shared/test-vectors/travel_track.json (hand derivations in
     native/tests/Derivations/travel_track.md [J1]-[J5]): route
     W = [[0,0,0],[10,0,10],[10,10,20]], started 100: now 95 -> (0,0) seg 0;
     now 105 -> (5,0); now 115 -> (10,5) seg 1; now 125 -> (10,10) arrived,
     remaining 0; seat leg [[1,1,0],[0,0,0],[10,0,10]] at now 100 -> (0,0)
     (the zero-time leg is skipped; the point at t 0 is the LAST one with t 0).
[W]  ``motion_orders.travel_window`` against the ``travelWindow`` cases of the
     same file ([W1]-[W5] there): back 5 s, ahead 30 s of route time,
     tau = now - started, lo = max(0, tau - 5), hi = max(0, tau + 30), both
     clamped to t_cum[-1]; edges strictly inside a segment interpolated.
     W at now 108 (tau 8): [3, 38] -> [[3,0,3],[10,0,10],[10,10,20]] (the end is
     a real waypoint, no extra edge point). W at now 95 (tau -5): [0, 25] -> the
     whole route. L = [[0,0,0],[100,0,100]] at now 150: [45, 80] ->
     [[45,0,45],[80,0,80]] (the goal (100,0) is not in it).
     The file's ``merge`` cases ([M1]-[M5]) have no server side: the client's
     TravelTrack.Merge, run by native/tests/TravelTrackTests.cs.
[O]  ``travel_orders.order_of`` for the journey {target "loc-b", waypoints L,
     started_at_s 100, speed_m_s 1.0, gait "walk", journey_id "j1", order_id
     "ord-x", issued_motion_s 98, exit_clip "sit_up", exit_s 2.0, order_start
     {room_id "r1", level 0, y 0.0}}, height 170:
       kind "travel", order_id "ord-x", status "approaching", revision 1;
       issued 98; eta = flip = started + t_cum[-1] = 100 + 100 = 200;
       deadline = 200 + max(10, 0.5 * (200 - 98) = 51) = 251;
       speed 1.0, gait "walk"; one actor (role "actor", reports_arrival False,
       height 170) with start (x 0, y 0.0, z 0, room_id "r1", level 0) = the
       first waypoint; sequence ["exit", "walk", "loop"], exit nominal_s 2.0,
       loop pose_key "standing" (the rest pose); target.location_id "loc-b",
       room_id "", level 0; hint_route []; travel.started_at_s 100,
       travel.waypoints == L. The journey id never appears in the order.
     Without exit_clip: sequence ["walk", "loop"].
     A journey from before E6 (no issued_motion_s): issued = started_at_s -
     exit_s = 100 - 2 = 98; without exit_s as well: issued = started_at_s = 100.
[C]  ``travel_orders.cross_time`` on L (started 100, 1 m/s) with an injected
     footprint test:
       inside = x >= 90: 1-m samples 0, 1, ..., 99 (the last waypoint (100, 0)
       does not count); the first inside is x 90, the last outside x 89; the
       bisection between them keeps the inside end, which never leaves 90
       (every midpoint below 90 is outside) -> x 90.00, t 90, cross 190 +- 0.01.
       inside = x >= 89.5: the samples hit only at 90; the first midpoint 89.5 is
       inside, every later one below it outside -> x 89.50, cross 189.5 +- 0.01.
       inside only at the end point (x == 100): None.
[F]  ``motion_orders.formation_slot`` and ``travel_orders.slot_point`` against
     shared/test-vectors/follow_formation.json (hand derivations in
     native/tests/Derivations/follow_formation.md): i 0 -> (1.2, +0.6),
     1 -> (1.2, -0.6), 2 -> (2.4, +0.6), 3 -> (2.4, -0.6); on the prefix
     [[0,0],[10,0]] with the leader at (10,0), left normal (0, 1):
     i 0 -> (8.8, 0.6), i 3 -> (7.6, -0.6); without a prefix (heading +x) the
     same points. ``travel_orders.inward_slot_point`` (plan E7 Task 7, I2)
     against the ``inwardSlotPoint`` cases: prefix [(-10, 0)], leader (0, 0),
     d = +x, n = (0, 1): i 0 -> (1.2, 0.6), i 1 -> (1.2, -0.6).
[K]  ``new_order(kind="walk", travel=...)`` and ``kind="travel"`` without the
     block raise ValueError; so do a travel block with fewer than 2 waypoints,
     a waypoint that is not [x, z, t] and a falling t.
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix="smoke_travel_orders_")
from app.core import paths  # noqa: E402

paths.init(_TMP)

from app.core import motion_orders as mo  # noqa: E402
from app.core import travel_engine  # noqa: E402
from app.core import travel_orders  # noqa: E402

FAILS: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(("  ok   " if ok else "  FAIL ") + label + ("" if ok else f"  {detail}"))
    if not ok:
        FAILS.append(label)


def near(expect, actual, eps: float = 1e-9) -> bool:
    """The comparison of shared/test-vectors/README.md: numbers within eps,
    null only null, lists pairwise (tuples count as lists), objects by the
    expectation's keys."""
    if expect is None:
        return actual is None
    if isinstance(expect, bool):
        return actual is expect
    if isinstance(expect, (int, float)):
        return (isinstance(actual, (int, float)) and not isinstance(actual, bool)
                and math.isfinite(float(actual)) and abs(float(expect) - float(actual)) <= eps)
    if isinstance(expect, str):
        return actual == expect
    if isinstance(expect, list):
        return (isinstance(actual, (list, tuple)) and len(actual) == len(expect)
                and all(near(e, a, eps) for e, a in zip(expect, actual)))
    if isinstance(expect, dict):
        return isinstance(actual, dict) and all(k in actual and near(v, actual[k], eps)
                                                for k, v in expect.items())
    return False


def _resolve(value, fixtures):
    if isinstance(value, dict):
        if "$fixture" in value:
            return json.loads(json.dumps(fixtures[value["$fixture"]]))
        return {k: _resolve(v, fixtures) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, fixtures) for v in value]
    return value


def run_vectors(name: str, fns: dict, native_only: tuple = ()) -> None:
    with open(os.path.join(ROOT, "shared", "test-vectors", f"{name}.json"), encoding="utf-8") as fh:
        data = json.load(fh)
    fixtures = data.get("fixtures") or {}
    for case in data["cases"]:
        if case["fn"] in native_only:
            continue
        fn = fns.get(case["fn"])
        if fn is None:
            check(f"{name} {case['label']}", False, f"no function {case['fn']!r}")
            continue
        args = _resolve(case["args"], fixtures)
        try:
            got = fn(*args)
        except Exception as e:  # noqa: BLE001
            check(f"{name} {case['label']}", False, f"raised {e!r}")
            continue
        check(f"{name} {case['label']}", near(case["expect"], got, case.get("eps", 1e-9)),
              f"expected {case['expect']!r}, got {got!r}")


def _journey_state(waypoints, started, now):
    st = travel_engine.journey_state(waypoints, started, now)
    return dict(st, pos=list(st["pos"]))


L = [[0, 0, 0], [100, 0, 100]]


def section_j_w() -> None:
    print("[J] / [W] travel_track.json")
    run_vectors("travel_track", {
        "journeyState": _journey_state,
        "travelWindow": lambda block, now: mo.travel_window(block, now),
    }, native_only=("merge",))


def section_o() -> None:
    print("[O] order_of")
    journey = {"target": "loc-b", "waypoints": [list(p) for p in L], "started_at_s": 100,
               "speed_m_s": 1.0, "gait": "walk", "journey_id": "j1", "order_id": "ord-x",
               "issued_motion_s": 98, "exit_clip": "sit_up", "exit_s": 2.0,
               "order_start": {"room_id": "r1", "level": 0, "y": 0.0}}
    o = travel_orders.order_of("Ann", journey, height_cm=170)
    check("[O1] kind travel, order_id ord-x, status approaching, revision 1",
          o["kind"] == "travel" and o["order_id"] == "ord-x" and o["status"] == "approaching"
          and o["revision"] == 1, repr({k: o.get(k) for k in ("kind", "order_id", "status", "revision")}))
    check("[O2] issued 98, eta = flip = 200, deadline 251",
          near([98, 200, 200, 251], [o["issued_motion_s"], o["eta_motion_s"], o["flip_motion_s"],
                                     o["deadline_motion_s"]]),
          repr([o.get("issued_motion_s"), o.get("eta_motion_s"), o.get("flip_motion_s"),
                o.get("deadline_motion_s")]))
    check("[O3] speed 1.0, gait walk, hint_route [], awaits ''",
          o["speed_m_s"] == 1.0 and o["gait"] == "walk" and o["hint_route"] == [] and o["awaits"] == "",
          repr(o))
    actors = o["actors"]
    a = actors[0] if actors else {}
    check("[O4] one actor Ann, role actor, reports_arrival False, height 170",
          len(actors) == 1 and a.get("name") == "Ann" and a.get("role") == "actor"
          and a.get("reports_arrival") is False and a.get("height_cm") == 170, repr(actors))
    st = a.get("start") or {}
    check("[O5] start = first waypoint (0, 0), y 0.0, room r1, level 0",
          near({"x": 0, "y": 0.0, "z": 0, "level": 0}, st) and st.get("room_id") == "r1", repr(st))
    seq = a.get("sequence") or []
    check("[O6] sequence exit -> walk -> loop, exit nominal_s 2.0, loop standing",
          [s["step"] for s in seq] == ["exit", "walk", "loop"] and seq[0]["nominal_s"] == 2.0
          and seq[-1]["pose_key"] == "standing", repr(seq))
    check("[O7] target loc-b, room '', level 0",
          o["target"] == {"location_id": "loc-b", "room_id": "", "level": 0}, repr(o["target"]))
    tb = o.get("travel") or {}
    check("[O8] travel block: started 100, waypoints == L",
          tb.get("started_at_s") == 100 and near(L, tb.get("waypoints")), repr(tb))
    check("[O9] the journey id stays out of the order", "j1" not in json.dumps(o), json.dumps(o))
    again = travel_orders.order_of("Ann", journey, height_cm=170)
    check("[O10] deterministic: the same journey gives the same order", again == o)

    no_exit = {k: v for k, v in journey.items() if k not in ("exit_clip", "exit_s")}
    o2 = travel_orders.order_of("Ann", no_exit, height_cm=170)
    check("[O11] without exit_clip: walk -> loop",
          [s["step"] for s in o2["actors"][0]["sequence"]] == ["walk", "loop"],
          repr(o2["actors"][0]["sequence"]))
    pre = {k: v for k, v in journey.items() if k != "issued_motion_s"}
    o3 = travel_orders.order_of("Ann", pre, height_cm=170)
    check("[O12] before E6 (no issued_motion_s): issued = 100 - 2 = 98",
          near(98, o3["issued_motion_s"]), repr(o3["issued_motion_s"]))
    pre2 = {k: v for k, v in no_exit.items() if k != "issued_motion_s"}
    o4 = travel_orders.order_of("Ann", pre2, height_cm=170)
    check("[O13] no issued_motion_s, no exit_s: issued = started = 100",
          near(100, o4["issued_motion_s"]), repr(o4["issued_motion_s"]))


def section_c() -> None:
    print("[C] cross_time")
    journey = {"waypoints": [list(p) for p in L], "started_at_s": 100}
    c1 = travel_orders.cross_time(journey, lambda x, z: x >= 90)
    check("[C1] edge on a sample (x >= 90): 190 +- 0.01", c1 is not None and abs(c1 - 190) <= 0.01, repr(c1))
    c2 = travel_orders.cross_time(journey, lambda x, z: x >= 89.5)
    check("[C2] edge between samples (x >= 89.5): 189.5 +- 0.01",
          c2 is not None and abs(c2 - 189.5) <= 0.01, repr(c2))
    c3 = travel_orders.cross_time(journey, lambda x, z: x == 100)
    check("[C3] only the end point inside: None", c3 is None, repr(c3))


def section_f() -> None:
    print("[F] follow_formation.json")
    run_vectors("follow_formation", {
        "formationSlot": lambda i: list(mo.formation_slot(i)),
        "slotPoint": lambda prefix, pos, i, heading=None: list(
            travel_orders.slot_point(prefix, pos, i, heading=heading)),
        "inwardSlotPoint": lambda prefix, pos, i, heading=None: list(
            travel_orders.inward_slot_point(prefix, pos, i, heading=heading)),
    })


def section_k() -> None:
    print("[K] new_order travel block")
    base = dict(issued_s=98, eta_s=200, flip_s=200, deadline_s=251, actors=[], target={},
                speed_m_s=1.0, gait="walk", status="approaching")
    good = {"started_at_s": 100, "waypoints": [list(p) for p in L], "cross_motion_s": None}

    def raises(label, **kw):
        try:
            mo.new_order(**dict(base, **kw))
        except ValueError:
            check(label, True)
        else:
            check(label, False, "no ValueError")

    raises("[K1] walk with a travel block", kind="walk", travel=good)
    raises("[K2] travel without the block", kind="travel")
    raises("[K3] travel with one waypoint", kind="travel", travel=dict(good, waypoints=[[0, 0, 0]]))
    raises("[K4] travel with a waypoint of two numbers", kind="travel",
           travel=dict(good, waypoints=[[0, 0], [1, 0, 1]]))
    raises("[K5] travel with a falling t", kind="travel",
           travel=dict(good, waypoints=[[0, 0, 5], [1, 0, 1]]))
    o = mo.new_order(kind="travel", travel=good, **base)
    check("[K6] a valid travel order carries its block",
          o["kind"] == "travel" and o["travel"]["waypoints"] == L and o["travel"]["cross_motion_s"] is None,
          repr(o.get("travel")))


def main() -> int:
    section_j_w()
    section_o()
    section_c()
    section_f()
    section_k()
    print(f"{'FAIL' if FAILS else 'OK'}: {len(FAILS)} failed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
