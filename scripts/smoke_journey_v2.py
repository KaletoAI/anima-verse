#!/usr/bin/env python3
"""Smoke run for Journey v2 + the travel-speed setting
(Seamless World, E3 Task 2).

Runs against a THROWAWAY storage directory — never touches a real world.

Rules every expectation below is derived from BY HAND:

  * A journey on the profile is
    ``{target, waypoints: [[x, z, t_cum], …], started_at_s, speed_m_s}``.
    ``t_cum`` = cumulative REAL seconds since the start, waypoint 0 is 0.0;
    ``started_at_s`` is a MOTION-clock second (``timeutils.motion_time`` —
    real seconds the world has run unfrozen; movement runs in real time since
    2026-11-05, plan-bewegung-echtzeit.md). The motion clock is PINNED in this
    smoke (``timeutils.motion_time`` / ``motion_rate`` replaced) at M = 1000.0.
  * The OLD formats are discarded silently on read, and ``movement_target``
    is cleared with them — no migration: v1 (a dict carrying ``path``) and
    the game-clock format (``started_at_game`` without ``started_at_s``).
  * ``journey_state`` is a pure function of the motion clock: the position is
    the linear interpolation inside the segment the elapsed time falls in.
  * An opening's world point: the opening names a boundary EDGE INDEX and a
    fraction along it (contract v6 Nr. 5). Without a drawn boundary the
    effective one is the square of edge ``map3d.plan_width_m`` around
    (``pos_x``, ``pos_z``): local corners (−w/2,−w/2) (w/2,−w/2) (w/2,w/2)
    (−w/2,w/2), so edge 0 runs west→east along the north side, 1
    north→south on the east, 2 east→west on the south and 3 south→north on
    the west. ``yaw_deg`` then maps local→world per § A1.1:
    ``x = cx + lx·cos(yaw) + lz·sin(yaw)``,
    ``z = cz − lx·sin(yaw) + lz·cos(yaw)``.

Hand-derived expectations:

  New journeys persist a 32-character lowercase hexadecimal UUID; a supplied
  party claim stays unchanged. A replacement journey gets a distinct ID.

  [1] ``get_travel_speed_m_s``: unset → 1.4; 3.0 → 3.0; 0.05 → 0.1 and
      50 → 20.0 (clamped); 0, −2, "fast", True, NaN → 1.4 (garbage, and an
      emptied admin field arrives as 0 — silently reading that as "fastest
      legal pace" would re-time every new journey).

  [2] ``journey_state`` with waypoints [[0,0,0], [10,0,10], [10,20,40]]
      (10 m in 10 s, then 20 m in 30 s — factor ⅔), started at motion second
      S = 1000.0, asked at S + t. total_m = 30.0; remaining_s at t = 0 is
      40.0, at t = 25 it is 15.0, once arrived 0.0.
        t = 0  → (0,0),  seg 0, progress_m 0
        t = 5  → (5,0),  seg 0, progress_m 5   (half of segment 0)
        t = 10 → (10,0), seg 1, progress_m 10  (the joint belongs to seg 1)
        t = 25 → (10,10) — 15 of 30 s into segment 1, so half of its 20 m
                 → progress_m 20
        t = 40 → arrived, (10,20), progress_m 30
        t = 99 → arrived (beyond the end never runs past the last waypoint)
        t = −5 → clamped to the start (a start still ahead — an exit clip —
                 must not walk the figure backwards); remaining_s 45.0
      Zero-length / zero-time segments are skipped, not divided by:
      [[0,0,0], [10,0,10], [10,0,10], [10,20,40]] answers exactly like the
      3-waypoint case at t = 10 and t = 25.
      A single waypoint [[7,8,0]] is an arrived journey at (7,8),
      total_m 0.

  [3] Format discard: a profile carrying the OLD journey
      ({target, path, started_at_game, seconds_per_cell}) plus a matching
      ``movement_target`` → ``get_journey`` is None, ``movement_target``
      is empty afterwards and the journey dict is gone from the profile.
      The same for a GAME-CLOCK journey ({target, waypoints,
      started_at_game, speed_m_s}, no ``started_at_s``, no owner).

  [4] ``opening_world_point`` at a location (50, 50), plan_width_m 10.
      Without a drawn boundary the effective one is the reference square
      (−5,−5) (5,−5) (5,5) (−5,5), so edge 0 is the north side (west→east),
      1 the east (north→south), 2 the south (east→west), 3 the west
      (south→north) — contract v6 Nr. 5:
        yaw 0,  edge 0 at 0.5 → local (0, −5)  → (50.0, 45.0)
        yaw 0,  edge 0 at 0.2 → local (−3, −5) → (47.0, 45.0)
        yaw 0,  edge 1 at 0.5 → local (5, 0)   → (55.0, 50.0)
        yaw 0,  edge 2 at 0.5 → local (0, 5)   → (50.0, 55.0)
        yaw 90, edge 0 at 0.5 → x = 50 + 0·cos90 + (−5)·sin90 = 45,
                           z = 50 − 0·sin90 + (−5)·cos90 = 50 → (45.0, 50.0)
        yaw 180, edge 0 at 0.5 → (50.0, 55.0)
        An edge without an opening → None; an index the boundary does not
        have → None; an unplaced location → None; a location without a
        scale anchor → None.

  [5] Gates of ``start_journey`` (character "demo_npc" at HOME):
        unknown id                        → (None, 'unknown_target')
        placed, but not in known_locations→ (None, 'unknown_target')
        known, but unplaced               → (None, 'unplaced_target')
        known + placed + walkable         → journey, reason ''
        known + placed, drowned in a lake → (None, 'no_route')
      The last one is asked from wild_npc at (40,40) — a character standing
      IN the target would be answered by the same-target early return and
      would never reach the router at all.

  [6] The journey itself. HOME at (0,0) w 10 (opening on edge 2 = south at
      0.5 → (0,5)), MARKET at (100,0) w 10 (edge 3 = west at 0.5 → (95,0)),
      all grass,
      speed 1.4 m/s:
        waypoints[0] = [0, 0, 0.0]        (the character's real position)
        waypoints[1] = [0, 5, …]          (leaves through its OWN opening)
        waypoints[-1] = [95, 0, …]        (the target's opening point)
        every t_cum is non-decreasing, the last equals
        (polyline length) / 1.4 within 0.05 s (grass = factor 1.0, so the
        cost is pure length), and journey_state at the start stamp reports
        the start point with progress_m 0.
      ``movement_target`` is the target, the entry-room pre-set is GONE
      (the character stays in the room it was in) and the stored dict has
      exactly the five v2 keys — the fifth is ``entry_edge``, the boundary
      EDGE INDEX the route aims at (3 here), which the ARRIVAL needs to
      pick the room that opening links to (E3 Task 3).
      A character standing in the WILDERNESS (no location) starts at its
      own position — its first waypoint is that point, and no opening of
      any location is inserted.

  [7] The ticker: with the motion clock pinned, a journey whose start lies
      3600 motion seconds in the past is finished (its route is ~68 s), so
      ``advance_all_journeys`` settles the arrival — the
      character stands in MARKET, movement_target and journey are gone.
      (The in-flight position write is Task 3's; this only pins that an
      arrival never hangs.)

Usage:  ./.venv/bin/python scripts/smoke_journey_v2.py
"""
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STORAGE = Path(tempfile.mkdtemp(prefix="journey-v2-smoke-"))
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="journey-v2-clips-")

from app.core import paths  # noqa: E402
paths.init(STORAGE)
from app.core import db  # noqa: E402
db.init_schema()

from app.core import config, travel_engine  # noqa: E402
from app.core.keyed_lock import keyed_lock  # noqa: E402
from app.core.boundary_entry import opening_world_point  # noqa: E402
from app.core.config_schema import SECTIONS  # noqa: E402
from app.core.game_time import GameTime  # noqa: E402
from app.core import timeutils as _tu  # noqa: E402
from app.core.timeutils import set_game_factor  # noqa: E402
from app.models.character import (  # noqa: E402
    get_character_current_location, get_character_current_room,
    get_character_profile, get_movement_target,
    save_character_current_location, save_character_profile,
    set_character_pos, set_known_locations)
from app.models import terrain  # noqa: E402
from app.models.world import (  # noqa: E402
    _load_world_data, _save_world_data, add_location, update_location_position)

FAILURES = []
CHECKED = 0

# The motion clock, pinned: every journey stamp below is exact. RATE is the
# clock's rate (1.0 running, 0.0 frozen).
START = 1000.0
MOTION = [START]
RATE = [1.0]
_tu.motion_time = lambda: MOTION[0]
_tu.motion_rate = lambda: RATE[0]


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'✓' if ok else '✗'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def check_true(label, cond, detail=""):
    global CHECKED
    CHECKED += 1
    ok = bool(cond)
    print(f"  {'✓' if ok else '✗'} {label}" + (f": {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def approx(label, actual, expected, tol=1e-6):
    global CHECKED
    CHECKED += 1
    ok = isinstance(actual, (int, float)) and abs(actual - expected) <= tol
    print(f"  {'✓' if ok else '✗'} {label}: {actual!r}"
          + ("" if ok else f" — expected ≈{expected!r} (tol {tol})"))
    if not ok:
        FAILURES.append(label)


def set_map3d(location_id: str, **fields) -> None:
    """Merge fields into a location's map3d blob (boundary, openings).

    A ``plan_width_m`` handed in is DRAWN as the centred square of that edge
    (clockwise in map view) and the width is kept alongside — exactly what
    ``_sanitize_map3d`` stores for such an outline. Since 2026-08-19 the width
    alone is no shape at all: a location without a drawn boundary has no area
    anywhere, so every fixture that wants ground has to say so.
    """
    width = fields.get("plan_width_m")
    if width:
        _h = round(float(width) / 2.0, 2)
        fields.setdefault("boundary", [[-_h, -_h], [_h, -_h],
                                       [_h, _h], [-_h, _h]])
    data = _load_world_data()
    for loc in data.get("locations", []):
        if loc.get("id") == location_id:
            map3d = dict(loc.get("map3d") or {})
            map3d.update(fields)
            loc["map3d"] = map3d
    _save_world_data(data)


def state_at(waypoints, seconds):
    return travel_engine.journey_state(waypoints, START, START + seconds)


def loc_dict(cx, cz, width, yaw=0.0, openings=None):
    """A minimal location dict — opening_world_point is a PURE function.

    ``width`` is DRAWN as the centred square (contract v6): since 2026-08-19
    the dial alone is no shape, so a fixture that wants edges has to have an
    outline. The four corners are the very ones the old synthesis produced,
    so every hand-derived number below is unchanged."""
    _h = round(float(width) / 2.0, 2)
    map3d = {"plan_width_m": width,
             "boundary": [[-_h, -_h], [_h, -_h], [_h, _h], [-_h, _h]]}
    if openings is not None:
        map3d["boundary_openings"] = openings
    return {"id": "lit", "pos_x": cx, "pos_z": cz, "yaw_deg": yaw,
            "map3d": map3d}


def polyline_length(wps):
    return sum(math.dist((wps[i][0], wps[i][1]), (wps[i + 1][0], wps[i + 1][1]))
               for i in range(len(wps) - 1))


def rounded(point, nd=2):
    return (round(point[0], nd), round(point[1], nd))


# ── [1] the travel-speed setting ────────────────────────────────────────
print("[1] game.travel_speed_m_s: default, clamps, garbage")
config._CONFIG.setdefault("game", {}).pop("travel_speed_m_s", None)
approx("unset → default", travel_engine.get_travel_speed_m_s(), 1.4)
for raw, expected in ((3.0, 3.0), (0.05, 0.1), (50, 20.0), (0, 1.4),
                      (-2, 1.4), ("fast", 1.4), (True, 1.4),
                      (float("nan"), 1.4), (None, 1.4)):
    config._CONFIG["game"]["travel_speed_m_s"] = raw
    approx(f"{raw!r} → {expected}", travel_engine.get_travel_speed_m_s(),
           expected)
config._CONFIG["game"].pop("travel_speed_m_s", None)
check("the old key is gone from the schema",
      "travel_seconds_per_cell" in SECTIONS["game"]["fields"], False)
check("the new key is in the schema",
      "travel_speed_m_s" in SECTIONS["game"]["fields"], True)

# ── [2] journey_state ───────────────────────────────────────────────────
print("[2] journey_state — pure interpolation over cumulative real seconds")
WPS = [[0, 0, 0], [10, 0, 10], [10, 20, 40]]
st = state_at(WPS, 0)
check("t=0 pos", rounded(st["pos"]), (0.0, 0.0))
check("t=0 arrived", st["arrived"], False)
approx("t=0 progress_m", st["progress_m"], 0.0)
approx("total_m", st["total_m"], 30.0)
approx("t=0 remaining_s", st["remaining_s"], 40.0)
check("no eta_game any more (journey_eta projects it)", "eta_game" in st, False)
st = state_at(WPS, 5)
check("t=5 pos", rounded(st["pos"]), (5.0, 0.0))
check("t=5 seg", st["seg"], 0)
approx("t=5 progress_m", st["progress_m"], 5.0)
st = state_at(WPS, 10)
check("t=10 pos", rounded(st["pos"]), (10.0, 0.0))
check("t=10 seg (the joint belongs to the next segment)", st["seg"], 1)
approx("t=10 progress_m", st["progress_m"], 10.0)
st = state_at(WPS, 25)
check("t=25 pos", rounded(st["pos"]), (10.0, 10.0))
check("t=25 seg", st["seg"], 1)
approx("t=25 progress_m", st["progress_m"], 20.0)
approx("t=25 remaining_s", st["remaining_s"], 15.0)
st = state_at(WPS, 40)
check("t=40 arrived", st["arrived"], True)
check("t=40 pos", rounded(st["pos"]), (10.0, 20.0))
approx("t=40 progress_m", st["progress_m"], 30.0)
approx("t=40 remaining_s", st["remaining_s"], 0.0)
st = state_at(WPS, 99)
check("t=99 stays at the last waypoint", rounded(st["pos"]), (10.0, 20.0))
check("t=99 arrived", st["arrived"], True)
st = state_at(WPS, -5)
check("a start still ahead clamps to the start", rounded(st["pos"]), (0.0, 0.0))
check("… and is not arrived", st["arrived"], False)
approx("… remaining_s counts the wait: 5 + 40", st["remaining_s"], 45.0)

ZERO = [[0, 0, 0], [10, 0, 10], [10, 0, 10], [10, 20, 40]]
check("zero-length segment: t=10 pos", rounded(state_at(ZERO, 10)["pos"]),
      (10.0, 0.0))
check("zero-length segment: t=25 pos", rounded(state_at(ZERO, 25)["pos"]),
      (10.0, 10.0))
approx("zero-length segment: total_m", state_at(ZERO, 0)["total_m"], 30.0)

ONE = [[7, 8, 0]]
st = state_at(ONE, 0)
check("single waypoint is an arrived journey", st["arrived"], True)
check("single waypoint pos", rounded(st["pos"]), (7.0, 8.0))
approx("single waypoint total_m", st["total_m"], 0.0)

# ── [3] the old format is discarded ─────────────────────────────────────
print("[3] an old journey (path key) is dropped on read, target cleared")
save_character_profile("legacy_npc", {"current_location": ""}, create_new=True)
with keyed_lock("character_profile", "legacy_npc"):
    prof = get_character_profile("legacy_npc")
    prof["movement_target"] = "loc_old"
    prof["journey"] = {"target": "loc_old", "path": ["loc_a", "loc_old"],
                       "started_at_game": "Y0001-D001T12:00:00",
                       "seconds_per_cell": 60.0}
    save_character_profile("legacy_npc", prof)
check("old journey is not returned",
      travel_engine.get_journey("legacy_npc"), None)
check("movement_target cleared", get_movement_target("legacy_npc"), "")
check("journey dict removed from the profile",
      "journey" in get_character_profile("legacy_npc"), False)
print("[3b] a game-clock journey (started_at_game, no started_at_s) is dropped too")
with keyed_lock("character_profile", "legacy_npc"):
    prof = get_character_profile("legacy_npc")
    prof["movement_target"] = "loc_old"
    prof["journey"] = {"target": "loc_old", "waypoints": [[0, 0, 0], [10, 0, 10]],
                       "started_at_game": "Y0001-D001T12:00:00", "speed_m_s": 1.0}
    save_character_profile("legacy_npc", prof)
check("game-clock journey is not returned",
      travel_engine.get_journey("legacy_npc"), None)
check("… movement_target cleared", get_movement_target("legacy_npc"), "")
check("… journey dict removed from the profile",
      "journey" in get_character_profile("legacy_npc"), False)

# ── [4] opening world points ────────────────────────────────────────────
print("[4] opening_world_point — hand-derived")
N_MID = [{"edge": 0, "at": 0.5, "width_m": 4.0}]
check("yaw 0, edge 0 mid", opening_world_point(loc_dict(50, 50, 10, 0, N_MID), 0),
      (50.0, 45.0))
check("yaw 0, edge 0 at 0.2",
      opening_world_point(loc_dict(50, 50, 10, 0,
                                   [{"edge": 0, "at": 0.2}]), 0),
      (47.0, 45.0))
check("yaw 0, edge 1 mid",
      opening_world_point(loc_dict(50, 50, 10, 0,
                                   [{"edge": 1, "at": 0.5}]), 1),
      (55.0, 50.0))
check("yaw 0, edge 2 mid",
      opening_world_point(loc_dict(50, 50, 10, 0,
                                   [{"edge": 2, "at": 0.5}]), 2),
      (50.0, 55.0))
check("yaw 90, edge 0 mid", opening_world_point(loc_dict(50, 50, 10, 90, N_MID),
                                                0), (45.0, 50.0))
check("yaw 180, edge 0 mid", opening_world_point(loc_dict(50, 50, 10, 180, N_MID),
                                                 0), (50.0, 55.0))
check("an edge without an opening",
      opening_world_point(loc_dict(50, 50, 10, 0, N_MID), 2), None)
check("an index the square does not have",
      opening_world_point(loc_dict(50, 50, 10, 0,
                                   [{"edge": 7, "at": 0.5}]), 7), None)
check("an unplaced location",
      opening_world_point({"map3d": {"plan_width_m": 10,
                                     "boundary_openings": N_MID}}, 0), None)
check("a location without a scale anchor",
      opening_world_point({"pos_x": 50, "pos_z": 50,
                           "map3d": {"boundary_openings": N_MID}}, 0), None)

# ── seed for [5]/[6] ────────────────────────────────────────────────────
HOME = add_location(name="Smoke Home", description="journey v2 smoke")["id"]
update_location_position(HOME, 0.0, 0.0)
set_map3d(HOME, plan_width_m=10.0,
          boundary_openings=[{"edge": 2, "at": 0.5, "width_m": 4.0,
                              "type": "passage"}])
MARKET = add_location(name="Smoke Market", description="journey v2 smoke")["id"]
update_location_position(MARKET, 100.0, 0.0)
set_map3d(MARKET, plan_width_m=10.0,
          boundary_openings=[{"edge": 3, "at": 0.5, "width_m": 4.0,
                              "type": "passage"}])
SECRET = add_location(name="Smoke Secret", description="unknown to the npc")["id"]
update_location_position(SECRET, 0.0, 100.0)
set_map3d(SECRET, plan_width_m=10.0)
GHOST = add_location(name="Smoke Ghost", description="never placed")["id"]

save_character_profile("demo_npc", {"current_location": ""}, create_new=True)
save_character_current_location("demo_npc", HOME)
set_character_pos("demo_npc", 0.0, 0.0)
set_known_locations("demo_npc", [HOME, MARKET, GHOST])

# ── [5] gates ───────────────────────────────────────────────────────────
print("[5] start_journey gates")
check("unknown id", travel_engine.start_journey("demo_npc", "loc_nope"),
      (None, "unknown_target"))
check("placed but not known",
      travel_engine.start_journey("demo_npc", SECRET),
      (None, "unknown_target"))
check("known but unplaced", travel_engine.start_journey("demo_npc", GHOST),
      (None, "unplaced_target"))

# ── [6] the journey ─────────────────────────────────────────────────────
print("[6] a real journey HOME → MARKET")
room_before = get_character_current_room("demo_npc")
journey, reason = travel_engine.start_journey("demo_npc", MARKET)
check("reason", reason, "")
check_true("journey created", isinstance(journey, dict), f"{journey}")
if isinstance(journey, dict):
    check("journey keys", sorted(journey),
          sorted(["target", "waypoints", "started_at_s", "speed_m_s",
                  "gait", "entry_edge", "journey_id",
                  # E6: the travel order's fields (decision 2).
                  "order_id", "issued_motion_s", "order_start", "order_revision",
                  "cross_motion_s"]))
    # The world pace without a travel_speed rule: 1× < 1.5× → it walks.
    check("gait", journey.get("gait"), "walk")
    check_true("start sets stored journey_id", bool(re.fullmatch(r"[0-9a-f]{32}",
               get_character_profile("demo_npc")["journey"].get("journey_id", ""))))
    check("target", journey["target"], MARKET)
    check("entry_edge is the aimed-at opening (MARKET's west gate = 3)",
          journey["entry_edge"], 3)
    approx("speed_m_s", journey["speed_m_s"], 1.4)
    wps = journey["waypoints"]
    check("first waypoint is the real position",
          [round(wps[0][0], 2), round(wps[0][1], 2), wps[0][2]], [0.0, 0.0, 0.0])
    check("second waypoint is the OWN opening (S mid of HOME)",
          rounded(wps[1]), (0.0, 5.0))
    check("last waypoint is the target's opening (W mid of MARKET)",
          rounded(wps[-1]), (95.0, 0.0))
    ts = [w[2] for w in wps]
    check_true("t_cum is non-decreasing", all(ts[i] <= ts[i + 1]
                                              for i in range(len(ts) - 1)),
               f"{ts}")
    approx("the last t_cum is the polyline length / 1.4",
           ts[-1], polyline_length(wps) / 1.4, tol=0.05)
    check("no exit clip: it starts at the motion now", journey["started_at_s"], START)
    st = travel_engine.journey_state(wps, journey["started_at_s"],
                                     journey["started_at_s"])
    check("state at the start stamp is the start point", rounded(st["pos"]),
          (0.0, 0.0))
    approx("progress_m at the start", st["progress_m"], 0.0)
    approx("total_m equals the polyline length", st["total_m"],
           polyline_length(wps), tol=0.01)
check("movement_target", get_movement_target("demo_npc"), MARKET)
check("the journey survives get_journey",
      travel_engine.get_journey("demo_npc") is not None, True)
check("no entry-room pre-set (the room is untouched)",
      get_character_current_room("demo_npc"), room_before)

print("[6b] a wilderness character starts at its own point")
save_character_profile("wild_npc", {"current_location": ""}, create_new=True)
set_character_pos("wild_npc", 40.0, 40.0)
set_known_locations("wild_npc", [MARKET])
journey_w, reason_w = travel_engine.start_journey("wild_npc", MARKET)
check("wilderness reason", reason_w, "")
if isinstance(journey_w, dict):
    check("wilderness first waypoint", rounded(journey_w["waypoints"][0]),
          (40.0, 40.0))
    check("wilderness last waypoint", rounded(journey_w["waypoints"][-1]),
          (95.0, 0.0))

print("[6c] cancel_journey clears journey and target")
travel_engine.cancel_journey("wild_npc")
check("journey gone", travel_engine.get_journey("wild_npc"), None)
check("target gone", get_movement_target("wild_npc"), "")

# ── [7] the ticker still settles arrivals ───────────────────────────────
print("[7] a finished journey is settled by the ticker (Task 3 rebuilds it)")
# The position is a pure function of the (pinned) motion clock, so a start
# 3600 motion seconds back makes "the journey has finished" exact.
with keyed_lock("character_profile", "demo_npc"):
    prof = get_character_profile("demo_npc")
    # Back-date the start so the whole route lies in the past.
    prof["journey"] = dict(prof["journey"], started_at_s=MOTION[0] - 3600.0)
    save_character_profile("demo_npc", prof)
travel_engine.advance_all_journeys()
check("arrived at the target", get_character_current_location("demo_npc"),
      MARKET)
check("movement_target cleared on arrival",
      get_movement_target("demo_npc"), "")
check("journey gone on arrival", travel_engine.get_journey("demo_npc"), None)

# ── [5b] the drowned target ─────────────────────────────────────────────
print("[5b] a target surrounded by water is unreachable")
# wild_npc stands at (40,40) in the wilderness — NOT in MARKET, so the
# same-target early return cannot answer for the router. Its journey was
# cancelled in [6c], and its route to MARKET was walkable a moment ago
# ([6b]) — the water ring below is the ONLY new fact.
check("the route was walkable before the water",
      travel_engine.get_journey("wild_npc"), None)
terrain.save_area({"kind": "deep_water",
                   "polygon": [[85, -20], [125, -20], [125, 20], [85, 20]],
                   "z_order": 0})
check("no_route", travel_engine.start_journey("wild_npc", MARKET),
      (None, "no_route"))
check("a failed start leaves no target behind",
      get_movement_target("wild_npc"), "")
check("… and stores no journey", travel_engine.get_journey("wild_npc"), None)

# ── Standing up before walking (T2) ─────────────────────────────────────
#
# `travel_engine.departure_bridge` asks for the effective pose's transition
# into walking and uses the bridge clip's own duration.
print("\n[departure bridge]")
import app.core.animation_clips as _ac                        # noqa: E402
import app.models.character as _ch                            # noqa: E402

_keep = (_ch.get_effective_pose_key,
         _ac.resolve_transition, _ac.clip_meta)
try:
    _ch.get_effective_pose_key = lambda n: "sitting"
    def _rule(a, b, rules=None, accel=0.0):
        return ({"from": a, "to": b, "kind": "standup", "accel": accel}
                if (a, b) == ("sitting", "walking") else None)

    _ac.resolve_transition = _rule
    _ac.clip_meta = lambda kind, *a, **k: ({"duration_s": 2.23}
                                           if kind == "standup" else None)
    check("the bridge is the ruled clip and ITS OWN length",
          travel_engine.departure_bridge("wild_npc"), ("standup", 2.23))

    # A rule that lets the figure GET GOING is no wait: it walks while the
    # clip plays, so the journey must not be held back.
    _ac.resolve_transition = lambda a, b, rules=None: _rule(a, b, accel=0.6)
    check("a rule with a speed-up delays nothing",
          travel_engine.departure_bridge("wild_npc"), ("", 0.0))

    _ac.resolve_transition = lambda a, b, rules=None: None
    check("no rule means no delay",
          travel_engine.departure_bridge("wild_npc"), ("", 0.0))

    # A clip whose sidecar says nothing about its length cannot delay a
    # journey by a number nobody knows.
    _ac.resolve_transition = lambda a, b, rules=None: _rule(a, b)
    _ac.clip_meta = lambda kind, *a, **k: {}
    check("a clip without a length is no delay either",
          travel_engine.departure_bridge("wild_npc"), ("", 0.0))

    # A collaborator that throws is no delay — walking away must not fail
    # because an animation table is broken.
    def _boom(*a, **k):
        raise RuntimeError("catalog on fire")
    _ac.resolve_transition = _boom
    check("a broken table is no delay, and no exception",
          travel_engine.departure_bridge("wild_npc"), ("", 0.0))

    # The departure is the motion now plus the clip's REAL seconds, rounded
    # UP to the millisecond (``_departure_start``): M = 1000.0, so a 2.23 s
    # clip starts at 1002.23, 1.0 s at 1001.0, no clip at 1000.0 — and the
    # game clock's factor changes none of it (factor 10 and 0.5 alike).
    for _f in (1.0, 10.0, 0.5):
        set_game_factor(_f)
        check(f"factor {_f}: a 2.23 s clip starts at M + 2.23",
              travel_engine._departure_start(2.23), 1002.23)
    set_game_factor(1.0)
    check("… a 1.0 s clip at M + 1", travel_engine._departure_start(1.0), 1001.0)
    check("… and no clip is no delay", travel_engine._departure_start(0.0), 1000.0)
    check("… 0.0005 s rounds UP to the next millisecond",
          travel_engine._departure_start(0.0005), 1000.001)
finally:
    (_ch.get_effective_pose_key,
     _ac.resolve_transition, _ac.clip_meta) = _keep

# ── A journey from a SEAT starts where the exit clip set the figure down ──
#
# plan-bruecken-root-motion Task 7. Derived BY HAND.
#
# The exit clip `smoke-rise` (a hand-made sidecar in the TEMP clip directory)
# carries its figure travel_m [0, 0.4] (clip frame: +Z forward) measured on a
# 1.75 m reference rig; seat_npc is 175 cm, so the scale is 1.75 / 1.75 = 1.
# The seat is at (2, 3) with compass facing 90 (east): the clip's forward
# turns onto +x (x' = x·cos 90 + z·sin 90 = 0.4, z' = −x·sin 90 + z·cos 90 = 0),
# so the stand point is (2.4, 3) — inside HOME (the square −5…5).
#
#   [J1] waypoints[0] = [2, 3, 0.0]    the seat, where the clip BEGINS
#        waypoints[1] = [2.4, 3, 0.0]  the stand point — a ZERO-TIME leg,
#                                      the clip walked it, not the route
#        waypoints[2] = HOME's own opening (0, 5), t_cum measured from the
#        stand point: sqrt(2.4² + 2²) = sqrt(9.76) = 3.1241 m / 1.4 m/s
#        = 2.2315 s (grass, factor 1.0).
#   [J2] the exit clip lasts 2.0 s -> the journey starts 2 real seconds after
#        the order (`_departure_start`: M + 2.0 = 1002.0). journey_state
#          one second BEFORE started_at_s -> (2, 3), progress 0: the
#            figure is still getting up, clamped to the SEAT (the zero-time
#            leg must not be walked before the journey runs);
#          AT started_at_s -> (2.4, 3), progress 0.4: the clip is over;
#          one second AFTER -> progress 0.4 + 1.4 = 1.8 m (>= 0.4).
#   [J3] the same seat with an exit clip in mode `strip` (no travel) ->
#        no extra point: waypoints[0] = [2, 3, 0.0], waypoints[1] = (0, 5)
#        at sqrt(2² + 2²) = 2.8284 m / 1.4 = 2.0203 s — the route as today.
print("\n[seat leg: a journey starts at the stand point]")
import json as _json                                           # noqa: E402
from app.core import places as _places                         # noqa: E402

_CLIPS = Path(os.environ["ANIMATION_CLIPS_DIR"])
for _kind, _mode in (("smoke-rise", "foot_lock"), ("smoke-rise-strip", "strip")):
    (_CLIPS / f"{_kind}.json").write_text(_json.dumps({
        "kind": _kind, "duration_s": 2.0, "loop": False,
        "geometry": {"root_motion": {"mode": _mode, "travel_m": [0.0, 0.4],
                                     "ref_height_m": 1.75}}}), encoding="utf-8")

PARK = add_location(name="Smoke Park", description="seat-leg smoke")["id"]
update_location_position(PARK, -40.0, 0.0)
set_map3d(PARK, plan_width_m=10.0,
          boundary_openings=[{"edge": 1, "at": 0.5, "width_m": 4.0,
                              "type": "passage"}])
save_character_profile("seat_npc", {"current_location": "", "height": 175},
                       create_new=True)
save_character_current_location("seat_npc", HOME)
set_known_locations("seat_npc", [HOME, PARK])
_SEAT = {"id": "s1", "slot": 0, "x": 2.0, "z": 3.0, "facing": 90.0,
         "room_id": "r1"}

_keep_seat = (_ch.get_effective_pose_key,
              _ac.resolve_transition, _places.place_of)


def _seat_journey(kind):
    travel_engine.cancel_journey("seat_npc")
    set_character_pos("seat_npc", 2.0, 3.0)
    _ac.resolve_transition = lambda a, b, rules=None: (
        {"from": a, "to": b, "kind": kind, "accel": 0.0}
        if (a, b) == ("sitting", "walking") else None)
    return travel_engine.start_journey("seat_npc", PARK)


try:
    _ch.get_effective_pose_key = lambda n, *a, **k: "sitting"
    _places.place_of = lambda n, *a, **k: dict(_SEAT) if n == "seat_npc" else None

    _j, _why = _seat_journey("smoke-rise")
    check("[J1] the journey starts", _why, "")
    _w = (_j or {}).get("waypoints") or [[0, 0, 0]] * 3
    check("[J1] waypoints[0] is the seat",
          [round(_w[0][0], 2), round(_w[0][1], 2), _w[0][2]], [2.0, 3.0, 0.0])
    check("[J1] waypoints[1] is seat + (0.4, 0), in no time",
          [round(_w[1][0], 2), round(_w[1][1], 2), _w[1][2]], [2.4, 3.0, 0.0])
    check("[J1] waypoints[2] is HOME's opening", rounded(_w[2]), (0.0, 5.0))
    approx("[J1] … timed from the stand point: 3.1241 m / 1.4",
           _w[2][2], math.sqrt(9.76) / 1.4, tol=0.01)
    _s = (_j or {}).get("started_at_s") or START
    check("[J2] the journey starts after the 2.0 s clip: M + 2", _s, 1002.0)
    _st = travel_engine.journey_state(_w, _s, _s - 1)
    check("[J2] before the start the figure is on the seat",
          rounded(_st["pos"]), (2.0, 3.0))
    approx("[J2] … having walked nothing", _st["progress_m"], 0.0)
    _st = travel_engine.journey_state(_w, _s, _s)
    check("[J2] at the start it stands on the stand point",
          rounded(_st["pos"]), (2.4, 3.0))
    approx("[J2] … 0.4 m along", _st["progress_m"], 0.4)
    _st = travel_engine.journey_state(_w, _s, _s + 1)
    check_true("[J2] one second later progress_m >= 0.4",
               _st["progress_m"] >= 0.4, str(_st["progress_m"]))
    approx("[J2] … exactly 0.4 + 1.4 = 1.8 m", _st["progress_m"], 1.8, tol=0.01)

    _j, _why = _seat_journey("smoke-rise-strip")
    check("[J3] the strip journey starts", _why, "")
    _w = (_j or {}).get("waypoints") or [[0, 0, 0]] * 2
    check("[J3] waypoints[0] is the seat",
          [round(_w[0][0], 2), round(_w[0][1], 2), _w[0][2]], [2.0, 3.0, 0.0])
    check("[J3] waypoints[1] is HOME's opening — no extra point",
          rounded(_w[1]), (0.0, 5.0))
    approx("[J3] … timed from the seat: 2.8284 m / 1.4",
           _w[1][2], math.sqrt(8.0) / 1.4, tol=0.01)
finally:
    (_ch.get_effective_pose_key,
     _ac.resolve_transition, _places.place_of) = _keep_seat
    travel_engine.cancel_journey("seat_npc")

# ── The world WAITS: a journey that starts later ────────────────────────
#
# Derived BY HAND. A journey of 10 m over 10 real seconds, started 2.23 s
# after the motion clock reads START (the length of the standing-up clip):
#
#   now = START + 0.00 s  ->  elapsed −2.23 s, clamped to 0 -> the first point
#   now = START + 2.23 s  ->  elapsed  0.00 s               -> the first point
#   now = START + 7.23 s  ->  elapsed  5.00 s, half the line -> (5, 0)
#   remaining_s at START   =  2.23 + 10 = 12.23 s, NOT 10 —
#                             getting up is part of how long it takes to
#                             arrive, which is the whole point of delaying it.
#   journey_eta at factor 2 = game now + 12.23 × 2 = 24.46 -> + 24 game s.
print("\n[the world waits for the exit clip]")
_WPS = [[0.0, 0.0, 0.0], [10.0, 0.0, 10.0]]
_EXIT = 2.23
_LATER = START + _EXIT


def _at(seconds):
    return travel_engine.journey_state(_WPS, _LATER, START + seconds)


approx("at the moment of the order the figure has not moved",
       _at(0.0)["progress_m"], 0.0)
check("… and stands on the first waypoint", rounded(_at(0.0)["pos"]), (0.0, 0.0))
approx("still nothing a breath before the start",
       _at(_EXIT - 0.01)["progress_m"], 0.0)
approx("at the start it begins", _at(_EXIT)["progress_m"], 0.0)
approx("five seconds later it is halfway", _at(_EXIT + 5.0)["progress_m"], 5.0)
check("… at the middle of the line", rounded(_at(_EXIT + 5.0)["pos"]), (5.0, 0.0))
approx("the arrival is the delay LATER: 2.23 + 10 real s",
       _at(0.0)["remaining_s"], 12.23)
check_true("and it is not the undelayed arrival",
           abs(_at(0.0)["remaining_s"] - 10.0) > 1e-6)
set_game_factor(2.0)
_g_now = GameTime(100000)
with patch.object(travel_engine, "game_time_exact", return_value=(_g_now, 0.0)):
    check("journey_eta at factor 2: game now + round(12.23 × 2) = + 24 s",
          (travel_engine.journey_eta(_at(0.0)) - _g_now).seconds, 24.0)
set_game_factor(1.0)

# ── What the ROSTER says while the figure gets up ───────────────────────
#
# The delay only works if everything that could move the figure says so. The
# client reads three of these fields, and reading `travel` alone walked a
# figure whose standing-up clip was still running:
#
#   activity_animation  the bridge clip, so it PLAYS standing up
#   starts_in_s         real seconds until it walks — the "not yet" flag
#   pace/speed_m_s_real null, so nothing extrapolates between polls
#
# Derived by hand: the start stamp is a motion second, so a start 2.23 s
# ahead is starts_in_s 2.23 at every factor; once the start has passed, all
# three go back to their normal value.
print("\n[the roster says 'not yet']")
from app.core import world_ops as _wo                          # noqa: E402

_ROSTER_NPC = "roster_npc"
try:
    set_game_factor(1.0)
    # A figure only reaches the roster once it stands somewhere.
    save_character_profile(_ROSTER_NPC, {"current_location": ""}, create_new=True)
    save_character_current_location(_ROSTER_NPC, HOME)
    set_character_pos(_ROSTER_NPC, 0.0, 0.0)

    def _roster(offset_s):
        with keyed_lock("character_profile", _ROSTER_NPC):
            _p = get_character_profile(_ROSTER_NPC) or {}
            _p["journey"] = {
                "target": "somewhere", "waypoints": [[0.0, 0.0, 0.0], [10.0, 0.0, 10.0]],
                "started_at_s": MOTION[0] + offset_s,
                "speed_m_s": 1.0, "exit_clip": "standup", "exit_s": 2.23}
            _p["movement_target"] = "somewhere"
            save_character_profile(_ROSTER_NPC, _p)
        _rows = _wo.build_worldmap_payload(show_all=True)["characters"]
        return next((c for c in _rows if c["name"] == _ROSTER_NPC), None)

    # 2.23: that is what `start_journey` writes for a 2.23 s clip.
    _up = _roster(2.23)
    _go = _roster(0.0)
    check_true("the figure is in the roster at all", _up is not None)
    if _up and _go:
        check("while getting up it plays the bridge clip",
              _up["activity_animation"], "standup")
        approx("… and the roster says how long that still takes",
               _up["travel"]["starts_in_s"], 2.23)
        check("… and nothing may extrapolate its position",
              (_up["travel"]["pace_m_s_real"], _up["travel"]["speed_m_s_real"]),
              (None, None))
        approx("… while it has walked nothing", _up["travel"]["progress_m"], 0.0)
        check("once under way the bridge is gone",
              _go["activity_animation"], "")
        check("… the 'not yet' flag with it",
              _go["travel"]["starts_in_s"], None)
        check_true("… and the pace is a number again",
                   _go["travel"]["pace_m_s_real"] is not None,
                   str(_go["travel"]["pace_m_s_real"]))
except Exception as _e:                                        # pragma: no cover
    check_true(f"the roster check ran ({_e})", False)

# ── The wait is the clip's REAL length, whatever the clock's pace ───────
#
# The client plays the exit clip in REAL seconds and the journey start is a
# MOTION-clock second, so the delay IS the clip length at every game-clock
# factor (`_departure_start`, ceil to the millisecond):
#
#   factor 1, 10, 0.5:  2.23 s clip -> started_at_s = M + 2.23
#                                   -> starts_in_s  = 2.23
#
# (Under the game-clock model factor 10 needed ceil(2.23 × 10) = 23 game s
# and the roster turned it back into 2.3 real s.) The motion clock is pinned,
# so nothing eats into `pending` between the order and the payload.
print("\n[the exit delay is the clip's REAL length]")
_keep_bridge = travel_engine.departure_bridge
try:
    travel_engine.departure_bridge = lambda n: ("standup", 2.23)
    set_known_locations(_ROSTER_NPC, [HOME, PARK])
    for _factor in (1.0, 10.0, 0.5):
        set_game_factor(_factor)
        travel_engine.cancel_journey(_ROSTER_NPC)
        _j, _why = travel_engine.start_journey(_ROSTER_NPC, PARK)
        check(f"factor {_factor}: the journey starts", _why, "")
        approx(f"factor {_factor}: it starts 2.23 real s after the order",
               ((_j or {}).get("started_at_s") or 0.0) - MOTION[0], 2.23, tol=1e-9)
        _row = next((c for c in _wo.build_worldmap_payload(show_all=True)
                     ["characters"] if c["name"] == _ROSTER_NPC), None) or {}
        _in = (_row.get("travel") or {}).get("starts_in_s")
        approx(f"factor {_factor}: starts_in_s = 2.23", _in, 2.23)
    set_game_factor(1.0)
except Exception as _e:                                        # pragma: no cover
    check_true(f"the real-length check ran ({_e})", False)
finally:
    travel_engine.departure_bridge = _keep_bridge
    travel_engine.cancel_journey(_ROSTER_NPC)

# Hand expectation: UUID4 hex is exactly 32 lowercase hexadecimal digits;
# an explicit party claim is retained verbatim; each replacement is distinct.
print("\n[start identity of a journey and its replacement]")
set_known_locations("demo_npc", [HOME, MARKET, PARK])
with patch.object(
        travel_engine, "_bake_route", return_value=([[0, 0, 0], [1, 0, 1]], 1.0)):
    claimed, why = travel_engine.start_journey("demo_npc", PARK, journey_id="party-claim")
    check("caller claim preserved", (claimed or {}).get("journey_id"), "party-claim")
    plain, why = travel_engine.start_journey("demo_npc", PARK)
    check("an unclaimed journey starts", why, "")
    plain_id = get_character_profile("demo_npc")["journey"].get("journey_id", "")
    check_true("an unclaimed start sets a stored journey_id", bool(re.fullmatch(r"[0-9a-f]{32}", plain_id)))
    again, why = travel_engine.start_journey("demo_npc", PARK)
    check_true("replacement gets distinct ID", (again or {}).get("journey_id") != plain_id)

print("\n[travel arrival at unfenced building B -> door + outward*0.5, room 'hall']")
BLDG_B = add_location(name="Fixture B", description="travel door arrival")["id"]
update_location_position(BLDG_B, 100.0, 100.0, 0.0)
set_map3d(BLDG_B,
          boundary=[[-5.0, -3.0], [5.0, -3.0], [5.0, 3.0], [-5.0, 3.0]],
          plan_width_m=10.0)
_b_data = _load_world_data()
for _loc in _b_data.get("locations", []):
    if _loc.get("id") == BLDG_B:
        _loc["entry_room"] = "hall"
        _loc["rooms"] = [
            {"id": "__ground__", "name": "Ground"},
            {
                "id": "hall", "name": "Hall",
                "layout": {
                    "x": -5.0, "y": -3.0, "w": 6.0, "d": 6.0, "level": 0,
                    "openings": [
                        {"edge": "S", "at": 0.5, "width_m": 1.2,
                         "type": "door", "to": "outside"},
                    ],
                },
            },
            {
                "id": "kitchen", "name": "Kitchen",
                "layout": {
                    "x": 1.0, "y": -3.0, "w": 4.0, "d": 6.0, "level": 0,
                    "openings": [
                        {"edge": "E", "at": 0.5, "width_m": 0.9,
                         "type": "door", "to": "outside"},
                    ],
                },
            },
        ]
_save_world_data(_b_data)
travel_engine.cancel_journey("demo_npc")
set_character_pos("demo_npc", 100.0, 120.0)
set_known_locations("demo_npc", [HOME, MARKET, PARK, BLDG_B])
j_b, why_b = travel_engine.start_journey("demo_npc", BLDG_B)
check("journey to B starts", why_b, "")
check("B journey entry_edge is None", (j_b or {}).get("entry_edge"), None)
end_pt = (round(j_b["waypoints"][-1][0], 2), round(j_b["waypoints"][-1][1], 2)) if j_b else None
check("B journey end point is (98.0, 103.5)", end_pt, (98.0, 103.5))
if j_b:
    _arr_s = float(j_b["started_at_s"]) + float(j_b["waypoints"][-1][2]) + 1.0
    MOTION[0] = _arr_s
    travel_engine.advance_all_journeys()
    check("arrived at B", get_character_current_location("demo_npc"), BLDG_B)
    check("arrival room is 'hall'", get_character_current_room("demo_npc"), "hall")

# Hand-derived second case (Item 6): unfenced building B at (100, 100),
# boundary +-5 x +-3 (x 95..105, z 97..103), whose entry_room "hall" has NO
# outside door (only "kitchen" has one). _arrival_point uses an outside door
# ONLY when entry_room itself is walled and has an outside door, so it falls
# back to the nearest boundary rim point from (100, 120): (100.0, 103.0),
# entry_edge = None. On arrival, (100.0, 103.0) is not at kitchen's door
# (105, 100) and room_at_point returns "__ground__".
print("\n[travel arrival when entry_room has no outside door -> rim (100.0, 103.0), room '__ground__']")
_b_data2 = _load_world_data()
for _loc in _b_data2.get("locations", []):
    if _loc.get("id") == BLDG_B:
        for _rm in _loc.get("rooms") or []:
            if _rm.get("id") == "hall" and isinstance(_rm.get("layout"), dict):
                _rm["layout"]["openings"] = []
_save_world_data(_b_data2)
travel_engine.cancel_journey("demo_npc")
set_character_pos("demo_npc", 100.0, 120.0)
j_k, why_k = travel_engine.start_journey("demo_npc", BLDG_B)
check("journey to B (rim fallback) starts", why_k, "")
check("rim fallback entry_edge is None", (j_k or {}).get("entry_edge"), None)
end_pt_k = (round(j_k["waypoints"][-1][0], 2), round(j_k["waypoints"][-1][1], 2)) if j_k else None
check("rim fallback end point is (100.0, 103.0)", end_pt_k, (100.0, 103.0))
if j_k:
    _arr_k = float(j_k["started_at_s"]) + float(j_k["waypoints"][-1][2]) + 1.0
    MOTION[0] = _arr_k
    travel_engine.advance_all_journeys()
    check("arrived at B via rim", get_character_current_location("demo_npc"), BLDG_B)
    check("arrival room is '__ground__'", get_character_current_room("demo_npc"), "__ground__")

# Hand-derived third case (Item 4): fenced plot at (200, 100), boundary +-5
# (x 195..205, z 95..105), gate edge 0 at 0.5 -> (200.0, 95.0), entry_room
# "hall" WITHOUT layout. Travel arrives at the gate (200.0, 95.0), entry_edge 0,
# and arrival room is room_at_point -> "__ground__" (NOT "hall").
print("\n[travel arrival at fenced plot with entry_room 'hall' (no layout) -> '__ground__']")
FENCED_P = add_location(name="Fenced Plot", description="fenced arrival")["id"]
update_location_position(FENCED_P, 200.0, 100.0, 0.0)
set_map3d(FENCED_P, plan_width_m=10.0,
          boundary_openings=[{"edge": 0, "at": 0.5, "width_m": 3.0, "type": "passage"}])
_fp_data = _load_world_data()
for _loc in _fp_data.get("locations", []):
    if _loc.get("id") == FENCED_P:
        _loc["entry_room"] = "hall"
        _loc["rooms"] = [
            {"id": "__ground__", "name": "Ground"},
            {"id": "hall", "name": "Hall"},
        ]
_save_world_data(_fp_data)
travel_engine.cancel_journey("demo_npc")
set_character_pos("demo_npc", 200.0, 80.0)
set_known_locations("demo_npc", [HOME, MARKET, PARK, BLDG_B, FENCED_P])
j_f, why_f = travel_engine.start_journey("demo_npc", FENCED_P)
check("journey to fenced plot starts", why_f, "")
check("fenced plot entry_edge is 0", (j_f or {}).get("entry_edge"), 0)
end_pt_f = (round(j_f["waypoints"][-1][0], 2), round(j_f["waypoints"][-1][1], 2)) if j_f else None
check("fenced plot end point is gate (200.0, 95.0)", end_pt_f, (200.0, 95.0))
if j_f:
    _arr_f = float(j_f["started_at_s"]) + float(j_f["waypoints"][-1][2]) + 1.0
    MOTION[0] = _arr_f
    travel_engine.advance_all_journeys()
    check("arrived at fenced plot", get_character_current_location("demo_npc"), FENCED_P)
    check("fenced plot arrival room is '__ground__' (not 'hall')",
          get_character_current_room("demo_npc"), "__ground__")

print()
if FAILURES:
    print(f"FAILED {len(FAILURES)}/{CHECKED}: {FAILURES}")
    sys.exit(1)
print(f"OK — {CHECKED} checks passed")
