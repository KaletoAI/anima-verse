#!/usr/bin/env python3
"""Fresh route windows on request and the admin's travel windows (plan E7 Task 5,
decisions 4 and 5).

Usage: ./.venv/bin/python scripts/smoke_travel_windows_refresh.py

Runs on the private fixture of smoke_walk_orders.py (which runs the one of
smoke_prop_action_runs.py: temporary storage and instance, ``paths.init(<tmp>)``
before every world import, no server, no model call). The motion clock is the
fixture's hand-set ``F.MOTION``. The walk-orders world is NOT built here (no
Navhaus): the only placed location is "loc-dest", centre (305, 0), a 10 m
square (x 300..310, z -5..5), the target of the journey.

The journey of R is written by hand (the pattern of
smoke_travel_orders_publish.py's ``give``) and lifted to its ``travel`` order:
route [[0, 0, 0], [300, 0, 300]] (x, z, t), started_at_s 1000, so at motion m
the traveller's route time is tau = m - 1000 and its pure point is (tau, 0).
F is R's party follower (a participant: it gets the whole route). A party forms
only inside a known location (``party_engine.same_location``), so R and F
join while both stand in loc-dest on (303, 0) and (303, 1); afterwards their
points are written raw, as the ticker does — R on (100, 0), F on (0, 1) —
and their stored location stays loc-dest. The observer A (an avatar) stands
out in the open on (100, 4) and knows loc-dest, so the fog lets R's row through
(``worldmap_payload._visible_row``) and A sees R's journey. N is an NPC on (102, 4)
beside A with a ``walk`` order published after the start.

The window a non-participant sees (``motion_orders.travel_window``, back 5 s,
ahead 30 s): at motion 1100, tau = 100, lo = 95, hi = 130, both strictly inside
the one segment (0..300) -> the interpolated points [95, 0, 95] and
[130, 0, 130] and no waypoint between; eta = flip = deadline = 1000 + 130 = 1130.

[W1]  orders_since(A, since=seq after the start) at 1100: no order (no new
      revision since).
[W2]  ... with windows=True: exactly R's order, travel.window
      [[95, 0, 95], [130, 0, 130]], no waypoints, no journey_id,
      eta_motion_s 1130.
[W3]  F (a participant) with windows=True and the same since: nothing extra
      (it has the whole route; only seq-new orders reach it).
[W4]  N's walk, published after the start, is visible to A by its seq (since
      = seq before it: listed); with since = seq after it and windows=True it
      is NOT listed again (windows adds travel views only).
[W5]  orders_since("", 0, overseer=True): R's window (the same window, eta
      1130) and, since the spectator mode (2026-12-15) widened plan E7
      decision 5, N's walk as a non-participant sees it (no actor role).
[W6]  orders_since("", 0) (no lens, no overseer): no order.
[W7]  build_worldmap_payload("", show_all=True, overseer=True): R's row carries
      order.travel.window (the same window), no waypoints, no target.room_id;
      without overseer the row carries no order.
[W8]  GET /play/orders?windows=1 over a TestClient (A's session, the pattern
      of smoke_orders_route.py) answers R's window and counts one
      ``client_exec_orders_reads windows`` (hot_path_stats); a plain
      ?since= counts one ``since``. An admin session without avatar (no lens)
      gets R's window from /play/orders?since=0 and on R's /play/worldmap row.
[W10] At motion 1297 (3 s before the end of the 300 s route): tau = 297, lo =
      292, hi = min(297 + 30, 300) = 300, so the window is [[292, 0, 292],
      [300, 0, 300]] and ends on the route end
      and eta_motion_s = 1000 + 300 = 1300 while motion_now = 1297: 1300 - 1297
      = 3 s < WINDOW_AHEAD_S - 1 = 29 s (the client does not count this window,
      decision 4). At 1100 ([W2]) 1130 - 1100 = 30 s >= 29 s (it counts).
[W9]  R's ended revision (the arrival published, status "ended"): with
      windows=True and since = the seq after it, R is NOT listed (review I3).

Before-proof: on 0fe37186391cd75ef2b99a2bbed50a6da4487925 (the base of this
task) orders_since takes neither windows nor overseer (TypeError) and
build_worldmap_payload no overseer — every section but [W1]/[W6] fails there.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smoke_walk_orders as WO                                          # noqa: E402

F, MO = WO.F, WO.MO
from app.core import paths                                               # noqa: E402
paths.init(F.ROOT / "world")    # the fixture's private world, named here once more
from app.core import hot_path_stats                                      # noqa: E402
from app.core import keyed_lock as KL                                    # noqa: E402
from app.core import travel_orders as TO                                 # noqa: E402
from app.models import character as C                                    # noqa: E402

FAILS: list = []
ROUTE = [[0.0, 0.0, 0.0], [300.0, 0.0, 300.0]]
WINDOW_1100 = [[95.0, 0.0, 95.0], [130.0, 0.0, 130.0]]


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


S: dict = {}


def npc(x, z):
    name = WO.npc((x, z))
    C.set_known_locations(name, [S["dest"]])
    return name


def ids(answer):
    return [o["order_id"] for o in answer["orders"]]


def setup():
    F.MOTION[0] = 1000.0
    MO.boot()
    for name in C.list_available_characters():
        C.delete_character(name)
    for loc in F.W.list_locations():
        F.W.delete_location(loc["id"])
    loc = F.W.add_location("loc-dest", "travel windows fixture")
    loc.update(pos_x=305.0, pos_z=0.0, map3d={"plan_width_m": 10.0,
                                              "boundary": [[-5, -5], [5, -5], [5, 5], [-5, 5]]})
    F.W.upsert_location(loc, sync_world=True)
    S["dest"] = loc["id"]
    F.places.invalidate()
    S["A"] = npc(100.0, 4.0)
    # A party forms face to face inside a known location (party_engine.same_location):
    # R and F join in loc-dest, then both stand out in the open again.
    S["R"] = npc(303.0, 0.0)
    S["F"] = npc(303.0, 1.0)
    from app.core.party_engine import add_to_party, party_followers
    assert add_to_party(S["R"], S["F"]), "party not formed"
    assert party_followers(S["R"]) == [S["F"]], party_followers(S["R"])
    C._write_character_pos(S["F"], 0.0, 1.0)
    journey = {"target": S["dest"], "waypoints": [list(p) for p in ROUTE], "started_at_s": 1000.0,
               "speed_m_s": 1.0, "gait": "walk", "entry_edge": None, "journey_id": "j-windows"}
    with KL.keyed_lock("character_profile", S["R"]):
        prof = C.get_character_profile(S["R"])
        prof["journey"] = journey
        prof["movement_target"] = S["dest"]
        assert C.save_character_profile(S["R"], prof)
    assert TO._lift_and_publish(S["R"], "j-windows") == "published"
    C._write_character_pos(S["R"], 100.0, 0.0)
    S["order_id"] = MO.index_get(S["R"])["order_id"]
    S["seq_start"] = MO.current_seq()
    F.MOTION[0] = 1100.0


setup()


@section
def W1_W3():
    A, R, Fo = S["A"], S["R"], S["F"]
    check("W1 no new revision: nothing", ids(MO.orders_since(A, S["seq_start"])), [])
    answer = MO.orders_since(A, S["seq_start"], windows=True)
    check("W2 exactly R's order", ids(answer), [S["order_id"]])
    view = answer["orders"][0]
    check("W2 the window 95..130", view["travel"]["window"], WINDOW_1100)
    check("W2 no waypoints, no journey_id", ("waypoints" in view["travel"], "journey_id" in view["travel"],
                                             "journey_id" in view), (False, False, False))
    check("W2 eta 1130", view["eta_motion_s"], 1130.0)
    check("W2 motion_now 1100", answer["motion_now"], 1100.0)
    check("W3 a participant gets nothing extra", ids(MO.orders_since(Fo, S["seq_start"], windows=True)), [])
    check("W3 ... and its full route by seq", MO.orders_since(Fo, 0)["orders"][0]["travel"].get("waypoints"), ROUTE)


@section
def W4_W6():
    A = S["A"]
    S["N"] = npc(102.0, 4.0)
    before = MO.current_seq()
    now = F.MOTION[0]
    start = dict(x=102.0, y=0.0, z=4.0, yaw=0.0, room_id="", level=0)
    walk = MO.new_order("walk", issued_s=now, eta_s=now + 5.0, flip_s=now + 5.0, deadline_s=now + 15.0,
                        actors=[MO.actor_row(S["N"], "actor", "", 170, start)],
                        target=dict(location_id="", room_id="", level=0, x=106.0, z=4.0),
                        speed_m_s=1.4, gait="walk", status="approaching")
    walk = MO.publish(walk, names=[S["N"]], locations=[""])
    check("W4 the walk is visible to A by its seq", ids(MO.orders_since(A, before)), [walk["order_id"]])
    after = MO.current_seq()
    check("W4 windows=True adds no walk", ids(MO.orders_since(A, after, windows=True)), [S["order_id"]])
    over = MO.orders_since("", 0, overseer=True)
    check("W5 the overseer: R's window, then N's walk", ids(over), [S["order_id"], walk["order_id"]])
    check("W5 ... the walk without the actor role",
          ["role" in a for a in over["orders"][1]["actors"]], [False])
    check("W5 ... the window and eta", (over["orders"][0]["travel"]["window"], over["orders"][0]["eta_motion_s"]),
          (WINDOW_1100, 1130.0))
    check("W5 ... no waypoints, no target room or level",
          ("waypoints" in over["orders"][0]["travel"], sorted(over["orders"][0]["target"])), (False, ["location_id"]))
    check("W6 no lens, no overseer: nothing", ids(MO.orders_since("", 0)), [])


@section
def W7():
    from app.core.worldmap_payload import build_worldmap_payload
    R = S["R"]

    def row(overseer):
        payload = build_worldmap_payload("", show_all=True, overseer=overseer)
        return next(r for r in payload["characters"] if r.get("name") == R)
    order = row(True).get("order") or {}
    check("W7 the overseer's row carries the window", (order.get("kind"), (order.get("travel") or {}).get("window")),
          ("travel", WINDOW_1100))
    check("W7 ... no waypoints, no target room", ("waypoints" in order.get("travel", {}),
                                                  "room_id" in order.get("target", {})), (False, False))
    check("W7 without overseer: no order", "order" in row(False), False)


def _app():
    from fastapi import FastAPI
    from app.core import auth_dependency
    instance = FastAPI()
    instance.middleware("http")(auth_dependency.auth_gate_middleware)
    instance.middleware("http")(auth_dependency.user_context_middleware)
    from app.routes.play import router as play_router
    instance.include_router(play_router)
    return instance


def _client(name, role="user"):
    from fastapi.testclient import TestClient
    from app.core import sessions, users
    uid = users.create_user("windows-" + os.urandom(6).hex(), "private-fixture-only", role=role,
                            allowed_characters=[name] if name else [])
    if name:
        users.update_user(uid, settings={"active_character": name})
    result = TestClient(_app())
    result.cookies.set(sessions.SESSION_COOKIE_NAME, sessions.create_session(uid))
    return result


@section
def W8():
    http = _client(S["A"])
    with hot_path_stats._lock:
        hot_path_stats._counts.pop("client_exec_orders_reads", None)
    answer = http.get("/play/orders", params={"since": MO.current_seq(), "windows": 1})
    check("W8 status 200", answer.status_code, 200)
    check("W8 the route answers R's window", [(o["order_id"], o["travel"]["window"]) for o in answer.json()["orders"]],
          [(S["order_id"], WINDOW_1100)])
    check("W8 counted under windows", dict(hot_path_stats._counts.get("client_exec_orders_reads", {})), {"windows": 1})
    http.get("/play/orders", params={"since": MO.current_seq()})
    check("W8 a plain read counted under since", dict(hot_path_stats._counts.get("client_exec_orders_reads", {})),
          {"windows": 1, "since": 1})
    admin = _client("", role="admin")
    from app.models.account import get_active_character
    listed = admin.get("/play/orders", params={"since": 0})
    check("W8 the admin without a lens: R's window", [(o["order_id"], o["travel"].get("window")) for o in
                                                     listed.json()["orders"] if o["kind"] == "travel"],
          [(S["order_id"], WINDOW_1100)])
    check("W8 ... and N's walk (spectator mode)", "walk" in {o["kind"] for o in listed.json()["orders"]}, True)
    rows = {r["name"]: r for r in admin.get("/play/worldmap", params={"all": 1}).json()["characters"]}
    check("W8 the admin's worldmap row of R carries the window",
          ((rows.get(S["R"], {}).get("order") or {}).get("travel") or {}).get("window"), WINDOW_1100)
    check("W8 (the admin's session had no avatar)", get_active_character() in (None, ""), True)


@section
def W10():
    F.MOTION[0] = 1297.0
    answer = MO.orders_since(S["A"], MO.current_seq(), windows=True)
    view = answer["orders"][0]
    check("W10 capped window ends on the route end", view["travel"]["window"],
          [[292.0, 0.0, 292.0], [300.0, 0.0, 300.0]])
    check("W10 eta 1300, motion_now 1297", (view["eta_motion_s"], answer["motion_now"]), (1300.0, 1297.0))
    check("W10 eta - now = 3 < 29 (not counted); at 1100 30 >= 29 (counted)",
          (view["eta_motion_s"] - answer["motion_now"] < MO.WINDOW_AHEAD_S - 1, 1130.0 - 1100.0 < MO.WINDOW_AHEAD_S - 1),
          (True, False))
    F.MOTION[0] = 1100.0


@section
def W9():
    order = MO.index_get(S["R"])
    ended = dict(order, status="ended", revision=int(order["revision"]) + 1)
    MO.publish(ended, names=[S["R"]], locations=[S["dest"]])
    seq = MO.current_seq()
    check("W9 the ended revision by its seq (before)", [(o["order_id"], o["status"]) for o in
                                                       MO.orders_since(S["A"], seq - 1)["orders"]],
          [(S["order_id"], "ended")])
    check("W9 ended: not listed with windows=True", ids(MO.orders_since(S["A"], seq, windows=True)), [])
    check("W9 ... nor for the overseer's windows", ids(MO.orders_since("", seq, windows=True, overseer=True)), [])


print(f"\n{'OK' if not FAILS else 'FAILED'}: {len(FAILS)} failed")
for f in FAILS:
    print("  -", f)
sys.exit(1 if FAILS else 0)
