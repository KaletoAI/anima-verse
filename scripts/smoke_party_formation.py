#!/usr/bin/env python3
"""Party followers walk in a row behind their leader (plan E6 Task 5,
decision 10) — the server half: the formation points the ticker and the
arrival write, and the worldmap row field ``follow``.

Usage: ./.venv/bin/python scripts/smoke_party_formation.py

Runs on the private fixture of smoke_walk_orders.py (temporary storage and
instance, ``paths.init(<tmp>)`` before every world import, no server, no
model call). The motion clock is the fixture's hand-set ``F.MOTION``. Like
smoke_travel_orders_publish.py the travel world lies 60 m south of the
walk-orders world, so the plan's line L runs at z = -60 (Z0) — every number
below is the plan's with z shifted by -60:

    loc-a  centre (0, -60),   square 10 m  -> x -5..5,   z -65..-55 (the start)
    loc-b  centre (95, -60),  square 10 m  -> x 90..100, z -65..-55 (the target)
    L      [[0, -60, 0], [100, -60, 100]], started_at_s 100, 1 m per second

At tau seconds after the start the leader's pure point is (tau, -60).

The formation (decision 10, ``motion_orders.formation_slot``): slot i stands
back = 1.2 * (i // 2 + 1) metres back along the leader's walked route and
side = +0.6 (even i) / -0.6 (odd i) along the left normal (-dz, dx) / |d| of
the segment that point lies on. On L the direction is +x, so the left normal
is (0, 1): slot 0 = (x - 1.2, z + 0.6), slot 1 = (x - 1.2, z - 0.6).

[P1]  The leader at tau 20 on L, (20, -60), two followers: one tick writes
      slot 0 = (18.8, -59.4) and slot 1 = (18.8, -60.6). Before-proof: at
      4ac30784b (the base of this task) the followers stood BESIDE the leader,
      perpendicular to the segment at +1.2 and -1.2 metres:
      (20, -58.8) and (20, -61.2) — the RED run of this very file against that
      commit (task report).
[P2]  A formation point in another location than the leader's: a shed of
      1 m centred on (18.8, -59.4) (x 18.3..19.3, z -59.9..-58.9) holds slot 0,
      the leader at (20, -60) is out in the open ("") — slot 0 stands on the
      leader's point (20, -60); slot 1 (18.8, -60.6) lies outside the shed and
      keeps its place.
[P3]  The worldmap row (show_all): a follower's row carries
      ``follow = {"leader": <leader>, "slot": i}`` with i its index in
      ``party_followers(leader)``; the leader's row and a character outside
      every party carry no ``follow`` key at all. When the leader's row is not
      in the payload (here: ``_visible_row`` refuses it), the followers'
      ``follow`` is null.
[P4]  = Task 2 [W1] (smoke_travel_orders_publish.py): a joiner's walk and own
      journey both end — not repeated here.
[P5]  Arrival formation: the leader arrives at the end of L, (100, -60), the
      rim of loc-b (inclusive: it derives loc-b and stays the stand point).
      The prefix is L without its end point, [(0, -60)], plus the stand point:
      slot 0 = (100 - 1.2, -60 + 0.6) = (98.8, -59.4), slot 1 = (98.8, -60.6),
      both inside loc-b (x 90..100) like the leader, then stand_up per follower
      (free spots: unchanged). A slot outside the leader's location yields:
      route [(0, -60, 0), (90.5, -60, 90.5)], the leader stands on (90.5, -60)
      just inside loc-b's west rim; slot 0 = (89.3, -59.4) and slot 1 =
      (89.3, -60.6) lie outside loc-b (x < 90) -> both on the leader's point
      (90.5, -60).
"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smoke_walk_orders as WO                                          # noqa: E402

F, MO, T = WO.F, WO.MO, WO.T
from app.core import paths                                               # noqa: E402
paths.init(F.ROOT / "world")    # the fixture's private world, named here once more
from app.core import keyed_lock as KL                                    # noqa: E402
from app.core import party_engine as P                                   # noqa: E402
from app.models import character as C                                    # noqa: E402

Z0 = -60.0
L = [[0.0, Z0, 0.0], [100.0, Z0, 100.0]]
FAILS: list = []
W: dict = {}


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
    loc = F.W.add_location(name, "party formation fixture")
    h = w / 2.0
    loc.update(pos_x=x, pos_z=z, map3d={"plan_width_m": w, "boundary": [[-h, -h], [h, -h], [h, h], [-h, h]]})
    F.W.upsert_location(loc, sync_world=True)
    return loc["id"]


def world(shed=False):
    F.MOTION[0] = 100.0
    MO.boot()
    W["a"] = place("loc-a", 0.0, Z0)
    W["b"] = place("loc-b", 95.0, Z0)
    if shed:
        W["shed"] = place("shed", 18.8, Z0 + 0.6, w=1.0)
    F.places.invalidate()


def npc(x, z):
    name = WO.npc((x, z))
    C.set_known_locations(name, [W["a"], W["b"]])
    return name


def party(n):
    """A leader and n followers, all standing in loc-a."""
    leader = npc(0.0, Z0)
    followers = []
    for k in range(n):
        f = npc(1.0 + k, Z0)
        assert P.add_to_party(leader, f), f
        followers.append(f)
    check("the party's followers in order", P.party_followers(leader), followers)
    return leader, followers


def give(name, route=None, started=100.0, target=None):
    """A journey written by hand (the ticker's input)."""
    journey = {"target": target or W["b"], "waypoints": [list(p) for p in (L if route is None else route)],
               "started_at_s": started, "speed_m_s": 1.0, "gait": "walk", "entry_edge": None,
               "journey_id": f"j-{name}"}
    with KL.keyed_lock("character_profile", name):
        prof = C.get_character_profile(name)
        prof["journey"] = journey
        prof["movement_target"] = journey["target"]
        assert C.save_character_profile(name, prof)
    return journey


def pos(name):
    p = C.get_character_pos(name)
    return (p["x"], p["z"])


@section
def P1():
    world()
    leader, (f0, f1) = party(2)
    give(leader)
    F.MOTION[0] = 120.0
    T.advance_all_journeys()
    check("P1 the leader on the pure point", pos(leader), (20.0, Z0))
    check("P1 slot 0 behind-left (base: (20, -58.8))", pos(f0), (18.8, Z0 + 0.6))
    check("P1 slot 1 behind-right (base: (20, -61.2))", pos(f1), (18.8, Z0 - 0.6))


@section
def P2():
    world(shed=True)
    leader, (f0, f1) = party(2)
    give(leader)
    F.MOTION[0] = 120.0
    T.advance_all_journeys()
    check("P2 the leader out in the open", (pos(leader), C.get_character_current_location(leader) or ""),
          ((20.0, Z0), ""))
    check("P2 slot 0 in the shed yields to the leader's point", pos(f0), (20.0, Z0))
    check("P2 slot 1 outside the shed keeps its place", pos(f1), (18.8, Z0 - 0.6))


@section
def P3():
    world()
    from app.core import world_ops
    leader, (f0, f1) = party(2)
    loner = npc(2.0, Z0 + 2.0)
    payload = world_ops.build_worldmap_payload(avatar_name=loner, show_all=True)
    rows = {r["name"]: r for r in payload["characters"]}
    check("P3 follower 0", rows[f0].get("follow", "absent"), {"leader": leader, "slot": 0})
    check("P3 follower 1", rows[f1].get("follow", "absent"), {"leader": leader, "slot": 1})
    check("P3 the leader carries no field", "follow" in rows[leader], False)
    check("P3 a character outside every party carries no field", "follow" in rows[loner], False)
    real = world_ops._visible_row

    def without_leader(name, *a, **kw):
        return False if name == leader else real(name, *a, **kw)

    with patch.object(world_ops, "_visible_row", without_leader):
        payload = world_ops.build_worldmap_payload(avatar_name=loner, show_all=True)
    rows = {r["name"]: r for r in payload["characters"]}
    check("P3 the leader's row is not in the payload", leader in rows, False)
    check("P3 without the leader's row: follow null",
          (rows[f0].get("follow", "absent"), rows[f1].get("follow", "absent")), (None, None))


@section
def P5():
    world()
    leader, (f0, f1) = party(2)
    give(leader)
    F.MOTION[0] = 200.5
    T.advance_all_journeys()
    check("P5 arrived", (C.get_character_current_location(leader), pos(leader)), (W["b"], (100.0, Z0)))
    check("P5 slot 0 at the arrival", pos(f0), (98.8, Z0 + 0.6))
    check("P5 slot 1 at the arrival", pos(f1), (98.8, Z0 - 0.6))
    check("P5 the followers arrived with the leader",
          (C.get_character_current_location(f0), C.get_character_current_location(f1)), (W["b"], W["b"]))
    world()
    leader, (f0, f1) = party(2)
    give(leader, route=[[0.0, Z0, 0.0], [90.5, Z0, 90.5]])
    F.MOTION[0] = 191.0
    T.advance_all_journeys()
    check("P5b arrived on the west rim", (C.get_character_current_location(leader), pos(leader)),
          (W["b"], (90.5, Z0)))
    check("P5b slots outside loc-b yield to the leader's point", (pos(f0), pos(f1)), ((90.5, Z0), (90.5, Z0)))


print(f"\n{'OK' if not FAILS else 'FAILED'}: {len(FAILS)} failed")
for f in FAILS:
    print("  -", f)
sys.exit(1 if FAILS else 0)
