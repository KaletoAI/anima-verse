#!/usr/bin/env python3
"""Smoke run for the travel block in the worldmap payload (E3 Task 6, E6 Task 6).
Checks that route JSON is encoded in the endpoint, off the event loop.

Checks the ``travel`` block of ``worldmap_payload.build_worldmap_payload`` against
docs/schnittstellen-3d.md § A11. Since plan E6 Task 6 the block is DISPLAY
state only: ``{target_id, journey_id, eta_game, eta_hhmm, eta_label,
starts_in_s, gait}`` and NOTHING else. How the figure moves (route, paces,
times, floor) is the figure's travel ORDER (§ A11b, checked by
scripts/smoke_travel_orders.py and scripts/smoke_travel_orders_publish.py), so
the seven motion fields of the row — ``waypoints``, ``progress_m``,
``total_m``, ``floor_y``, ``speed_m_s_real``, ``pace_m_s_real``,
``paces_m_s_real`` — are gone without replacement, like every cell field of
v1 (``path``/``seg``/``frac``/``progress_cells``/``cell_seconds_real``)
before them.

MOVEMENT RUNS IN REAL TIME (user decision 2026-11-05,
plan-bewegung-echtzeit.md): a journey is timed on the MOTION clock
(``timeutils.motion_time`` — real seconds the world has run unfrozen), its
``started_at_s`` and baked ``t_cum`` are real seconds. Only the calendar
arrival (``eta_game``) is a projection at the configured factor
(``travel_engine.journey_eta``).

``starts_in_s`` joined the block with the DEPARTURE BRIDGE (transition clips,
``travel_engine.departure_bridge``): a journey whose ``started_at_s`` lies
ahead of the motion clock has not begun, and this is the real-seconds
countdown until it does. Fog does NOT withhold it — see [6].

Runs against a THROWAWAY storage directory — it never touches a real world.
The SYSTEM clock is pinned (``timeutils.utc_now`` replaced by a hand-moved
one), so the running-world numbers below are exact, not tolerances.
The journey is written onto the profile BY HAND, so no expectation below
depends on the pathfinder: this is a payload check, not a routing check
(routing is scripts/smoke_journey_v2.py).

The seed:

    location A "Alder Camp"   (0, 0)     10 m footprint  <- known to the avatar
    location B "Birch Hollow" (30, 40)   10 m footprint  <- UNKNOWN, the target

    demo_avatar  in A, known_locations = [A], journey -> B
    npc_walker   in B, journey -> B (same polyline; it is the FOG probe)
    npc_near     in A, journey -> B (VISIBLE under fog — it stands in the
                 known A, so it probes what a fogged payload tells about
                 SOMEONE ELSE's journey)
    npc_idle     in A, movement_target = B but NO journey dict

    server.timezone = Europe/Berlin  (the DISPLAY timezone of system stamps;
                                      the game clock has none, so it must not
                                      shift the arrival stamp by one minute)

The hand-built journey (identical for every traveller):

    waypoints = [[0, 0, 0.0], [30, 0, 30.0], [30, 40, 70.0]]
    speed_m_s = 1.0        started_at_s = motion now − elapsed

``stage(elapsed, frozen, factor)`` puts every traveller ``elapsed`` REAL
seconds into its walk and stands the game CALENDAR at
Y0001-D001T12:00:00 + ``elapsed`` game seconds with the given factor — the
calendar is placed independently of the walk (they no longer share a clock).

    leg 1: (0,0) -> (30,0)   = 30 m, baked at t_cum 30 s
    leg 2: (30,0) -> (30,40) = 40 m, baked at t_cum 70 s
    total                    = 70 m over 70 REAL seconds

Hand-derived expectations:

  [1] frozen world, every traveller 35 real s into its walk, calendar at
      12:00:35, factor 1
        remaining  = 70 − 35                  = 35 real s
        eta_game   = 12:00:35 + 35 × factor 1 = Y0001-D001T12:01:10
                     — canonical, and unmoved by server.timezone; frozen,
                     the projection keeps the CONFIGURED factor
        eta_hhmm   = "12:01"   (rendered server-side; no client slices a
                     stamp any more, § A11)
        eta_label  = "Spring, day 1 · 12:01 · Year 1" — the default calendar
                     (4 seasons × 30 days, year_label "Year {n}") applied to
                     day 1 of year 1
        starts_in_s = null (the journey began at the clock's own instant)
        gait       = "walk" (the seeded journey stores none)
        the seven motion fields are absent, not null

  [2] running world, 35 real s in, at factor 2.0
        eta_game = 12:00:35 + 35 × 2 = 12:01:45 — the calendar runs faster,
        so the walker arrives at a LATER calendar time; the walker itself
        did not move.

  [3] a movement target alone is NOT a journey
        npc_idle carries movement_target = B but no journey dict
          -> travel is null, movement_target_id is still B

  [4] a journey walked past its end (200 real s in, still frozen, calendar
      at 12:03:20)
        the block stays until the ticker settles the arrival ("field gone"
        is the arrival signal, § A11); remaining 0 -> eta_game = the
        calendar itself = Y0001-D001T12:03:20

  [5] fog (§ A12) holds for travellers too
        fogged view : npc_walker stands in the unknown B -> gone entirely,
                      travelling or not; the avatar sees its OWN block
        the avatar's movement_target_name stays "" (B is unknown) while
        travel.target_id names the id — exactly like movement_target_id,
        which fog never hid either
        admin view  : npc_walker is back, with the same block (eta_game
                      Y0001-D001T12:01:10)

  [6] fog does not date SOMEONE ELSE's journey
        The arrival time dates a route to a place the avatar may not know.
        So in a FOGGED payload a foreign traveller keeps its ROW and its
        ``target_id``, and the three arrival fields are null:
          fogged, npc_near (visible, travelling) -> eta_game, eta_hhmm,
                    eta_label ALL null; target_id still B; gait "walk";
                    the keys all stay (so "not told" stays distinguishable
                    from "empty")
        ``starts_in_s`` is deliberately NOT among them (§ A11): it is a
        countdown to a DEPARTURE, not route knowledge. In this fixture every
        journey has already begun, so it is null on both sides anyway.
          fogged, demo_avatar (itself)  -> (Y0001-D001T12:01:10, "12:01",
                                            "Spring, day 1 · 12:01 · Year 1")
          show_all, npc_near            -> the same three values

  [7] through the /play/worldmap route:
        started 5 real s AHEAD of the clock, +0.1 real s -> pending 4.9 ->
        starts_in_s 4.9 at factor 1 AND factor 2 (a motion second is a real
        second at every factor).
        started 0.5 s ahead, +0.3 -> starts_in_s 0.2 and the exit clip
        ("standup") still plays as activity_animation.
        Identity is 32 hex characters for the avatar and null for every
        foreign row. Both monotonic ages are nonnegative, with builder
        build_ms initially zero.
  [8] at 1 m/s, thinning 0,10,10.01,20 leaves 0,10,20 with times 0,10,20;
      15 real s in gives 15 m. Goal 10.015 replaces 10, so duration is
      10.015 s. 0 -> 0.001 collapses to the goal at t0, already arrived; the
      separate seat leg still survives. For 10000 seeded pairs 2-5 cm apart,
      one axis differs by at least 2/sqrt(2) = 1.414 cm > 1 cm: rounding
      cannot merge a pair.

Usage:  ./.venv/bin/python scripts/smoke_worldmap_travel.py
"""
import json
from datetime import datetime, timedelta, timezone
from starlette.responses import Response
import os
import math
import random
import re
from unittest.mock import patch
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STORAGE = Path(tempfile.mkdtemp(prefix="worldmap-travel-smoke-"))
CLIPS = Path(tempfile.mkdtemp(prefix="worldmap-travel-clips-"))
# Never look at the repo's real animation clips (they are user data).
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

paths.init(STORAGE)
paths.init_instance(STORAGE / "instance")

from app.core import db  # noqa: E402

db.init_schema()

from app.core import config, travel_engine, nav_grid, route_worker, timeutils  # noqa: E402

# Pin the SYSTEM clock: the motion clock and the game clock both read
# `timeutils.utc_now`, so every running-world number below is exact.
R0 = datetime(2026, 11, 5, 12, 0, 0, tzinfo=timezone.utc)
_now = [R0]
timeutils.utc_now = lambda: _now[0]
timeutils.invalidate_game_clock_cache()


def advance(seconds: float) -> None:
    """Move the pinned system clock forward by ``seconds`` real seconds."""
    _now[0] = _now[0] + timedelta(seconds=seconds)
from app.core.game_time import GameDuration, GameTime  # noqa: E402
from app.core.timeutils import set_game_factor, set_game_time  # noqa: E402
from app.core.worldmap_payload import build_worldmap_payload  # noqa: E402
from app.models.character import (  # noqa: E402
    get_character_profile, save_character_profile, set_known_locations,
    set_movement_target)
from app.models.world import (  # noqa: E402
    _load_world_data, upsert_locations, add_location, set_world_frozen,
    update_location_position)

FAILURES = []
CHECKED = 0

START = "Y0001-D001T12:00:00"
START_GT = GameTime.parse(START)
ETA = "Y0001-D001T12:01:10"
ETA_FACTOR2 = "Y0001-D001T12:01:45"
ETA_ARRIVED = "Y0001-D001T12:03:20"
ETA_LABEL = "Spring, day 1 · 12:01 · Year 1"
WAYPOINTS = [[0.0, 0.0, 0.0], [30.0, 0.0, 30.0], [30.0, 40.0, 70.0]]
SPEED = 1.0
# Exactly the fields § A11 lists — no more, no less.
FIELDS = {"target_id", "journey_id", "eta_game", "eta_hhmm", "eta_label",
          "starts_in_s", "gait"}
# The motion fields the row carried before plan E6 Task 6 — the travel order
# (§ A11b) carries the motion now.
MOTION_FIELDS = ("waypoints", "progress_m", "total_m", "floor_y",
                 "speed_m_s_real", "pace_m_s_real", "paces_m_s_real")
# The arrival, withheld from foreign travellers; the departure countdown stays.
THIN_NUMBERS = ("eta_game", "eta_hhmm", "eta_label")
# The v1 cell vocabulary, dropped without replacement.
V1_FIELDS = ("path", "seg", "frac", "progress_cells", "cell_seconds_real")


def check(label: str, actual, expected) -> None:
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'✓' if ok else '✗'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def route_json(result):
    # A finished Response (not a dict): the endpoint encoded it in its worker
    # thread, off the event loop (since task 3 of the hot-path plan through
    # play._json_fast, a plain Response with the JSON media type).
    check("JSON response encoded in the endpoint, off the event loop",
          (isinstance(result, Response), result.media_type),
          (True, "application/json"))
    return json.loads(result.body)


def place(name: str, x: float, z: float) -> str:
    """A location placed at a world-METRE point with a 10 m footprint edge."""
    loc = add_location(name=name, description=f"{name} for the travel smoke.")
    loc_id = loc["id"]
    update_location_position(loc_id, x, z)
    data = _load_world_data()
    for entry in data.get("locations", []):
        if entry.get("id") == loc_id:
            entry["map3d"] = {**(entry.get("map3d") or {}),
                              "plan_width_m": 10.0}
    upsert_locations(data["locations"], sync_world=True)
    return loc_id


def seed_character(name: str, location_id: str) -> None:
    save_character_profile(name, {"current_location": location_id},
                           create_new=True)


def give_journey(name: str, target: str, waypoints=None,
                 started_at_s: float | None = None) -> None:
    """Write journey + movement target in ONE profile save — the two live and
    die together, and a mismatch would make ``get_journey`` call it stale.
    ``started_at_s`` is a MOTION-clock stamp (default: the clock's now)."""
    from app.core.keyed_lock import keyed_lock
    if started_at_s is None:
        started_at_s = timeutils.motion_time()
    with keyed_lock("character_profile", name):
        prof = get_character_profile(name)
        prof["journey"] = {"target": target,
                           "waypoints": [list(w) for w in (waypoints or WAYPOINTS)],
                           "started_at_s": float(started_at_s), "speed_m_s": SPEED,
                           "entry_edge": "", "journey_id": "a" * 32}
        prof["movement_target"] = target
        save_character_profile(name, prof)


# Every traveller and its polyline — `stage` re-stamps them all.
TRAVELLERS = (("demo_avatar", WAYPOINTS), ("npc_walker", WAYPOINTS),
              ("npc_near", WAYPOINTS))


def stage(elapsed: float, *, frozen: bool, factor: float = 1.0) -> None:
    """Every traveller ``elapsed`` REAL seconds into its walk; the calendar at
    START + ``elapsed`` game seconds with ``factor``. Freeze FIRST: the freeze
    hook re-anchors both clocks, so what is set afterwards is what stays."""
    set_world_frozen(frozen)
    set_game_factor(factor)
    set_game_time(START_GT + GameDuration.of(seconds=elapsed))
    began = timeutils.motion_time() - elapsed
    for name, wps in TRAVELLERS:
        give_journey(name, B, wps, started_at_s=began)


def freeze_at(seconds: float) -> None:
    """Frozen world, every traveller ``seconds`` real seconds in, factor 1."""
    stage(seconds, frozen=True)


def char(payload, name: str) -> dict:
    for c in payload["characters"]:
        if c["name"] == name:
            return c
    return {}


def names(payload) -> list:
    return sorted(c["name"] for c in payload["characters"])


# The DISPLAY timezone of SYSTEM stamps is deliberately not UTC here: the
# game clock has no timezone, so this must not move the arrival stamp.
config._CONFIG.setdefault("server", {})["timezone"] = "Europe/Berlin"

A = place("Alder Camp", 0.0, 0.0)
B = place("Birch Hollow", 30.0, 40.0)

seed_character("demo_avatar", A)
seed_character("npc_walker", B)
seed_character("npc_near", A)
seed_character("npc_idle", A)
set_known_locations("demo_avatar", [A])
give_journey("demo_avatar", B)
give_journey("npc_walker", B)
give_journey("npc_near", B)
set_movement_target("npc_idle", B)


def contract_checks():
    """Hand-derived cases are listed in the module docstring."""
    print("\n[7] departure countdown, identity and payload ages")
    from app.routes.play import play_worldmap
    from app.models.account import set_active_character

    set_active_character("demo_avatar")
    freeze_at(35)
    frozen = route_json(play_worldmap(user={"role": "admin"}, show_all=1))
    check("route sync keys", sorted(frozen["sync"]), ["build_ms", "clock_age_ms"])
    check("route sync nonnegative", all(isinstance(v, (int, float)) and v >= 0
          for v in frozen["sync"].values()), True)
    check("builder has complete sync", build_worldmap_payload()["sync"]["build_ms"], 0.0)
    check("own ID is 32 hex", bool(re.fullmatch(r"[0-9a-f]{32}",
          char(frozen, "demo_avatar")["travel"]["journey_id"] or "")), True)
    check("foreign ID is null even show_all", char(frozen, "npc_near")["travel"]["journey_id"], None)

    def own_at(ahead, delta, factor=1.0, exit_clip=None):
        """The avatar's row: a journey starting ``ahead`` real s after the
        motion clock's now, read ``delta`` real s later at ``factor``."""
        set_world_frozen(False)
        set_game_factor(factor)
        give_journey("demo_avatar", B, WAYPOINTS,
                     started_at_s=timeutils.motion_time() + ahead)
        if exit_clip:
            from app.core.keyed_lock import keyed_lock
            with keyed_lock("character_profile", "demo_avatar"):
                prof = get_character_profile("demo_avatar")
                prof["journey"]["exit_clip"] = exit_clip
                save_character_profile("demo_avatar", prof)
        advance(delta)
        return char(route_json(play_worldmap(user={"role": "admin"}, show_all=1)),
                    "demo_avatar")

    for factor in (1.0, 2.0):
        pending = own_at(5, 0.1, factor)["travel"]
        check(f"factor {factor}: starts_in_s = 5 − 0.1", pending["starts_in_s"], 4.9)
    boundary = own_at(0.5, 0.3, exit_clip="standup")
    check("still pending by 0.2 real s", boundary["travel"]["starts_in_s"], 0.2)
    check("pending start keeps the departure clip", boundary["activity_animation"], "standup")

    print("\n[8] thinning precedes costs and retains the goal")
    def bake(points):
        with patch.object(nav_grid, "build_nav_context", return_value=None), \
             patch.object(route_worker, "route", return_value=points), \
             patch.object(nav_grid, "segment_costs", side_effect=lambda pts, ctx:
                          [math.dist(a, b) for a, b in zip(pts, pts[1:])]), \
             patch.object(travel_engine, "get_travel_speed_m_s", return_value=1.0):
            return travel_engine._bake_route(points[0], points[-1], None)[0]

    wps = bake([(0, 0), (10, 0), (10.01, 0), (20, 0)])
    check("thin before costing", wps, [[0, 0, 0], [10, 0, 10], [20, 0, 20]])
    check("same time axis at t15", travel_engine.journey_state(wps, 0.0, 15.0)["progress_m"],
          15.0)
    check("close goal replaces predecessor", bake([(0, 0), (10, 0), (10.015, 0)]),
          [[0, 0, 0], [10.015, 0, 10.015]])
    collapsed = bake([(0, 0), (0.001, 0)])
    check("collapse keeps only goal", collapsed, [[0.001, 0, 0]])
    check("collapse arrived", travel_engine.journey_state(collapsed, 0.0, 0.0)["arrived"], True)
    check("seat leg remains below 2cm", travel_engine._with_seat_leg([[0.001, 0, 0]], (0, 0)),
          [[0, 0, 0], [0.001, 0, 0]])
    rng = random.Random(2043)
    collapsed_pairs = 0
    for _ in range(10000):
        a = (rng.uniform(-1000, 1000), rng.uniform(-1000, 1000))
        gap, angle = rng.uniform(0.02, 0.05), rng.uniform(0, 2 * math.pi)
        b = (a[0] + gap * math.cos(angle), a[1] + gap * math.sin(angle))
        collapsed_pairs += tuple(round(v, 2) for v in a) == tuple(round(v, 2) for v in b)
    check("rounding proof 10000 pairs", collapsed_pairs, 0)


def main() -> int:
    print("\n[1] a running journey on a FROZEN clock — field for field")
    freeze_at(35.0)
    allv = build_worldmap_payload("demo_avatar", show_all=True)
    tr = char(allv, "demo_avatar").get("travel")
    check("the block exists", isinstance(tr, dict), True)
    tr = tr or {}
    check("exactly the § A11 fields", sorted(tr), sorted(FIELDS))
    for f in V1_FIELDS:
        check(f"no v1 cell field {f!r}", f in tr, False)
    for f in MOTION_FIELDS:
        check(f"no motion field {f!r} (the order carries it)", f in tr, False)
    check("target_id", tr.get("target_id"), B)
    # A seeded journey without a stored gait (an older one) walks.
    check("gait", tr.get("gait"), "walk")
    check("eta_game is canonical and timezone-free", tr.get("eta_game"), ETA)
    check("… with the HH:MM rendered server-side", tr.get("eta_hhmm"), "12:01")
    check("… and the calendar label beside it", tr.get("eta_label"), ETA_LABEL)
    # The journey started at the clock's own instant, so the departure bridge
    # is behind it: nothing is pending, and the countdown says so.
    check("starts_in_s is null once under way", tr.get("starts_in_s"), None)

    print("\n[2] a running clock — the arrival is a projection at the factor")
    stage(35.0, frozen=False, factor=2.0)
    rtr = char(build_worldmap_payload("demo_avatar", show_all=True),
               "demo_avatar").get("travel") or {}
    check("factor 2 → eta = 12:00:35 + 35 × 2 (a projection)",
          rtr.get("eta_game"), ETA_FACTOR2)

    print("\n[3] a movement target alone is no journey")
    freeze_at(35.0)
    allv = build_worldmap_payload("demo_avatar", show_all=True)
    idle = char(allv, "npc_idle")
    check("npc_idle.travel", idle.get("travel"), None)
    check("… but the target is still reported",
          idle.get("movement_target_id"), B)

    print("\n[4] past the end the block stands until the ticker settles it")
    freeze_at(200.0)
    allv = build_worldmap_payload("demo_avatar", show_all=True)
    tr = char(allv, "demo_avatar").get("travel") or {}
    check("the block still stands (its target)", tr.get("target_id"), B)
    check("arrived: eta_game is the calendar itself", tr.get("eta_game"),
          ETA_ARRIVED)

    print("\n[5] fog holds for travellers too")
    freeze_at(35.0)
    fog = build_worldmap_payload("demo_avatar", show_all=False)
    check("a traveller in an unknown place is gone", names(fog),
          ["demo_avatar", "npc_idle", "npc_near"])
    ftr = char(fog, "demo_avatar").get("travel") or {}
    check("the avatar sees its own journey", ftr.get("target_id"), B)
    check("… the destination stays nameless",
          char(fog, "demo_avatar").get("movement_target_name"), "")
    allv = build_worldmap_payload("demo_avatar", show_all=True)
    check("admin view has the traveller back", names(allv),
          ["demo_avatar", "npc_idle", "npc_near", "npc_walker"])
    check("… with the same block",
          (char(allv, "npc_walker").get("travel") or {}).get("eta_game"), ETA)

    print("\n[6] fog withholds the ARRIVAL of everyone but the avatar")
    freeze_at(35.0)
    fog = build_worldmap_payload("demo_avatar", show_all=False)
    near = char(fog, "npc_near").get("travel") or {}
    check("someone else's arrival is withheld",
          [f for f in THIN_NUMBERS if near.get(f) is not None], [])
    check("… the opaque target_id stays", near.get("target_id"), B)
    # The gait is not thinned: it is what the figure's legs visibly do.
    check("… and so does the gait", near.get("gait"), "walk")
    check("… and every key is there, only null", sorted(near), sorted(FIELDS))
    own = char(fog, "demo_avatar").get("travel") or {}
    check("the avatar keeps its own arrival",
          tuple(own.get(f) for f in THIN_NUMBERS), (ETA, "12:01", ETA_LABEL))
    allv = build_worldmap_payload("demo_avatar", show_all=True)
    other = char(allv, "npc_near").get("travel") or {}
    check("the admin view thins nothing",
          tuple(other.get(f) for f in THIN_NUMBERS), (ETA, "12:01", ETA_LABEL))

    contract_checks()

    print(f"\n{CHECKED} checks, {len(FAILURES)} deviation(s)")
    if FAILURES:
        print("FAILED: " + ", ".join(FAILURES))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(STORAGE, ignore_errors=True)
        shutil.rmtree(CLIPS, ignore_errors=True)
