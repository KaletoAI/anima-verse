"""Travel engine — server-authoritative journeys across the metre world.

A journey turns a cross-location move into elapsed REAL time instead of an
instant state switch: the position is a pure function of the MOTION clock
(``timeutils.motion_time`` — real seconds the world has run unfrozen), so a
frozen world freezes every journey with it, the game clock's factor never
changes how fast anybody walks, and all clients derive the same position from
the same payload ("the server computes, clients render"). Real-time movement
is a user decision (2026-11-05, plan-bewegung-echtzeit.md): before it the
journey ran on GAME seconds, and a world at factor 2 walked twice as fast.

Journey v2 (Seamless World, E3) — the grid is gone, a journey is a METRE
POLYLINE with baked times:

    profile["journey"] = {
        "target": "<location-id>",
        "waypoints": [[x, z, t_cum], ...],   # world metres + cumulative
                                             # REAL seconds since the start
                                             # (waypoint 0 carries 0.0)
        "started_at_s": 31536000.25,         # MOTION-clock seconds
        "speed_m_s": 1.5,                    # metres per REAL second, the
                                             # world setting at journey start
                                             # × the travel_speed factor
        "gait": "walk",                      # "walk" | "run" (journey_gait),
                                             # baked at the start like speed
        "entry_edge": 2,                     # BOUNDARY EDGE INDEX of the
                                             # target's plot gate the route
                                             # aims at (None for outside doors
                                             # and boundary-rim fallbacks)
    }

``entry_edge`` records which plot-fence gate the journey aimed at (``None``
when aiming at a building outside door or a boundary-rim point). On arrival,
the room comes from the level-0 outside door at the journey's goal point,
otherwise from the arrival rule (``world.get_arrival_room_id``). Baked at the
start like ``t_cum``.

``t_cum`` is baked ONCE at the start from ``nav_grid.segment_costs`` (which
already carries the terrain ``speed_factor``) divided by the travel speed —
nothing is recomputed while walking, so a repainted meadow or a changed
setting never re-times someone already on the road. The route search behind
it runs in the route worker process (``route_worker.route``) once the server
enabled it; the caller waits for the answer, and the costing stays here.
``movement_target`` stays the plain target-id field existing readers use.

A journey always walks to a LOCATION. A walk to a free point in the open
(an NPC roaming its home area, a stroll) is a walk order (``motion_orders``,
plan E3), not a journey; the point journeys of before plan E5 (an empty
``target`` plus a goal point) are dropped at the first boot
(``motion_orders.boot``, ``e5_migration``).

There is no migration: a stored OLD journey — the one with a ``path`` of
location ids (v1), or one timed on the game clock (``started_at_game``, before
2026-11-05) — is discarded on read together with its movement target.

A walk to a piece of furniture is NOT a journey (plan E3): a prop-action run
walks on its published order (``motion_orders``) and flips on the estimate
timer of ``prop_action_engine``; the server writes no indoor approach steps.
The only OWNED journeys left are party trip intents (``execution_kind``
``party_intent``, the package's ``journey_execution_context`` /
``journey_arrival_validate`` providers); any other owned journey has no owner
and is cancelled (``unknown_execution_owner``).
"""
import asyncio
import math
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

from app.core.game_time import GameTime
from app.core.log import get_logger
from app.core import timeutils
from app.core.timeutils import game_clock_factor, game_time, game_time_exact

logger = get_logger("travel_engine")

Point = Tuple[float, float]

# Metres per REAL second on neutral ground when the world setting
# `game.travel_speed_m_s` is missing or unusable — a human walking pace.
DEFAULT_SPEED_M_S = 1.5
_MIN_SPEED_M_S = 0.1
_MAX_SPEED_M_S = 20.0

# THE GAIT IS THE SERVER'S WORD (§ A11 ``gait``). A journey whose nominal pace
# is at least this many times the world's walking pace RUNS; anything slower
# walks. 1.5 sits between a brisk walk (a tired or hurried character stays
# near 1×) and a pace a walking clip can no longer carry without sliding —
# a 2.5× transformation runs, a 1.2× good mood still walks.
RUN_GAIT_RATIO = 1.5

# How often the TravelTicker settles journeys at the least, in REAL seconds
# (plan E6 Task 7: 10, was 5). Journeys get their own beats at their crossing
# and arrival (``travel_orders.due_in_s``), so the fixed beat is only the net.
_TICK_SECONDS = 10.0

# The arrival tolerance's unit (``_at_goal``), in REAL seconds of walking —
# kept apart from the tick since plan E6 Task 7 (it was the 5 s tick).
_GOAL_WINDOW_S = 5.0

#: What the last ``advance_all_journeys`` pass judged (plan E6 Task 7,
#: review I1): (the motion time it settled the journeys at, the order_ids of
#: the travel orders live when it started). ``_next_beat_s`` hands it to
#: ``travel_orders.due_in_s``: a crossing or arrival counts until a pass has
#: run at or after it. None until the first pass.
_SERVED: Optional[Tuple[float, frozenset]] = None


@dataclass(frozen=True)
class JourneyExecutionOwner:
    """The owner of an owned journey (today only a party trip intent, whose
    package provides both callbacks). They run under its guard's execution
    lock, never a profile lock.

    guard(name, journey) returns a context manager yielding bool. A false value
    may pause a live execution (e.g. Freeze), or mean the owner cancelled it.
    validate_arrival(name, journey, room_id) returns (allowed, reason).
    """
    guard: Callable
    validate_arrival: Callable


def _execution_owner(journey: dict) -> JourneyExecutionOwner | None:
    """The owner of an owned journey: the party package's providers for a
    ``party_intent`` journey, None for any other kind (which
    ``_execution_context`` then cancels as ``unknown_execution_owner``)."""
    kind = journey.get("execution_kind")
    if not journey.get("execution_ref"):
        return None
    if kind == "party_intent":
        # Resolve dynamically: package unloading remains a real capability loss.
        from app.core.hooks import get_provider
        guard = get_provider("journey_execution_context")
        validate = get_provider("journey_arrival_validate")
        return JourneyExecutionOwner(guard, validate) if guard and validate else None
    return None


def _owned(journey: dict) -> bool:
    return bool(journey.get("execution_kind") or journey.get("execution_ref"))


@contextmanager
def _execution_context(name: str, journey: dict):
    if not _owned(journey):
        yield True
        return
    owner = _execution_owner(journey)
    if owner is None:
        cancel_journey(name, journey_id=journey.get("journey_id"),
                       execution_kind=journey.get("execution_kind"),
                       execution_ref=journey.get("execution_ref"),
                       reason="unknown_execution_owner")
        yield False
        return
    # A cached ticker row must never drive or cancel a replacement journey.
    if get_journey(name) != journey:
        yield False
        return
    with owner.guard(name, journey) as allowed:
        yield allowed


def _validate_owned_arrival(name: str, journey: dict, room: str) -> tuple[bool, str]:
    if not _owned(journey):
        return True, ""
    owner = _execution_owner(journey)
    return (owner.validate_arrival(name, journey, room) if owner else
            (False, "unknown_execution_owner"))


def get_travel_speed_m_s() -> float:
    """Walking speed in metres per REAL second, from the world setting
    `game.travel_speed_m_s` (independent of the game clock's factor).

    The boundary between "garbage" and "extreme but meant":
      * missing, non-numeric, bool, NaN/inf, **zero or negative** -> the
        default. Zero counts as garbage on purpose: an emptied admin field
        arrives as 0, and silently reading that as "stand still forever"
        would break every new journey without anyone asking for it.
      * 0 < value < 0.1 is absurdly slow but positive and deliberate ->
        clamped up to 0.1; anything above 20 m/s is clamped down.

    Read at journey START only: the speed is written onto the journey, so a
    running journey keeps the pace it started with and clients keep deriving
    the same position from the same payload.
    """
    from app.core import config
    raw = config.get("game.travel_speed_m_s", DEFAULT_SPEED_M_S)
    if raw is None:
        return DEFAULT_SPEED_M_S
    if isinstance(raw, bool):
        return _reject_speed(raw)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return _reject_speed(raw)
    if not math.isfinite(value) or value <= 0:
        return _reject_speed(raw)
    return min(max(value, _MIN_SPEED_M_S), _MAX_SPEED_M_S)


def journey_gait(speed_m_s: float, walk_m_s: float) -> str:
    """``"run"`` when ``speed_m_s`` is at least :data:`RUN_GAIT_RATIO` × the
    walking pace ``walk_m_s``, else ``"walk"`` — pure. A walking pace that is
    not positive (nothing to compare against) never runs."""
    try:
        speed, walk = float(speed_m_s), float(walk_m_s)
    except (TypeError, ValueError):
        return "walk"
    if not (math.isfinite(speed) and math.isfinite(walk)) or walk <= 0:
        return "walk"
    return "run" if speed >= RUN_GAIT_RATIO * walk else "walk"


def travel_pace_factor(name: str, *, profile: Optional[Dict[str, Any]] = None) -> float:
    """The ``travel_speed`` rule factor ``name`` moves with — the ONE number a
    journey start, the worldmap payload (``travel_speed_factor``) and the
    avatar's position check (``avatar_position.pos_step_allowance``) agree on.

    A party moves at its slowest member: a LEADER's factor is the minimum over
    itself and its followers (the quantity's registered meaning). Each
    member's own profile goes into ``modifiers.factor`` so the cache sees a
    condition change at once (``modifiers._CACHE_TTL_S``).
    """
    from app.core.modifiers import factor
    from app.core.party_engine import party_followers
    from app.models.character import get_character_profile
    if not name:
        return 1.0
    names = [name, *party_followers(name)]
    pace = None
    for member in names:
        prof = profile if (member == name and profile is not None) else (
            get_character_profile(member) or {})
        value = factor(member, "travel_speed", profile=prof)
        pace = value if pace is None else min(pace, value)
    return 1.0 if pace is None else pace


_speed_warned = False


def _reject_speed(raw: Any) -> float:
    """Log the discarded setting ONCE and return the default — the fallback
    sits on the journey-start path, a warning per journey would spam."""
    global _speed_warned
    if not _speed_warned:
        _speed_warned = True
        logger.warning("Unusable game.travel_speed_m_s (%r) — using the "
                       "default %.2f m/s", raw, DEFAULT_SPEED_M_S)
    return DEFAULT_SPEED_M_S


def journey_state(waypoints: Sequence[Sequence[float]], started_at_s: float,
                  now_s: float) -> Dict[str, Any]:
    """Position on ``waypoints`` at motion-clock time ``now_s`` — pure, no I/O.

    ``started_at_s`` and ``now_s`` are MOTION-clock seconds
    (``timeutils.motion_time``): real seconds the world has run unfrozen. The
    baked ``t_cum`` stamps are real seconds too, so a figure covers the same
    metres per real second at every game-clock factor.

    Returns ``{pos, seg, arrived, remaining_s, progress_m, total_m}``:

    pos          (x, z) in world metres, interpolated inside the segment the
                 elapsed time falls into
    seg          index of the segment being walked (0-based); a waypoint's
                 own instant belongs to the segment STARTING there
    arrived      the elapsed time has reached the last waypoint's ``t_cum``
    remaining_s  REAL seconds until the arrival (start + last ``t_cum`` −
                 now), a delayed start included; 0.0 once arrived. The game-
                 calendar arrival is a projection of it, ``journey_eta``
    progress_m   metres walked so far, ``total_m`` the polyline length

    Robustness the caller may rely on:
      * zero-LENGTH and zero-TIME segments are skipped, never divided by
        (``segment_costs`` legitimately returns 0.0 for waypoint pairs that
        round to the same point);
      * a time beyond the end stays at the LAST waypoint — a journey never
        walks past its goal;
      * a negative elapsed time (the start is delayed by an exit clip)
        clamps to the FIRST waypoint instead of walking backwards — before
        any zero-time leg at the start is walked.
    """
    pts: List[Tuple[float, float, float]] = []
    for wp in waypoints or []:
        try:
            pts.append((float(wp[0]), float(wp[1]), float(wp[2])))
        except (TypeError, ValueError, IndexError):
            continue
    started = float(started_at_s)
    if not pts:
        # Nothing to walk: an empty polyline is an arrived journey at no
        # point at all — the callers treat `arrived` as "settle it".
        return {"pos": (0.0, 0.0), "seg": 0, "arrived": True,
                "remaining_s": 0.0, "progress_m": 0.0, "total_m": 0.0}

    lengths = [math.dist((pts[i][0], pts[i][1]), (pts[i + 1][0], pts[i + 1][1]))
               for i in range(len(pts) - 1)]
    total_m = round(sum(lengths), 2)
    total_t = pts[-1][2]
    raw_elapsed = float(now_s) - started
    elapsed = max(0.0, raw_elapsed)
    remaining_s = round(max(0.0, total_t - raw_elapsed), 3)

    if len(pts) == 1 or elapsed >= total_t:
        last = pts[-1]
        return {"pos": (round(last[0], 2), round(last[1], 2)),
                "seg": max(len(pts) - 2, 0), "arrived": True,
                "remaining_s": 0.0, "progress_m": total_m,
                "total_m": total_m}
    if raw_elapsed < 0:
        # Not started yet (the exit clip still plays): the FIRST point,
        # before any zero-time leg is walked. A journey off a seat begins
        # with one (seat -> stand point, which the exit clip covers), and the
        # figure is on the seat until it has got up.
        first = pts[0]
        return {"pos": (round(first[0], 2), round(first[1], 2)), "seg": 0,
                "arrived": False, "remaining_s": remaining_s,
                "progress_m": 0.0, "total_m": total_m}

    walked = 0.0
    for i in range(len(pts) - 1):
        t0, t1 = pts[i][2], pts[i + 1][2]
        span = t1 - t0
        if span <= 0 or elapsed >= t1:
            # Zero-time segment (or one already behind us): its whole length
            # is walked in no time at all.
            walked += lengths[i]
            continue
        frac = (elapsed - t0) / span
        x = pts[i][0] + (pts[i + 1][0] - pts[i][0]) * frac
        z = pts[i][1] + (pts[i + 1][1] - pts[i][1]) * frac
        return {"pos": (round(x, 2), round(z, 2)), "seg": i, "arrived": False,
                "remaining_s": remaining_s,
                "progress_m": round(walked + lengths[i] * frac, 2),
                "total_m": total_m}

    # Unreachable in practice (elapsed < total_t means some segment still has
    # time left), kept as the honest fallback instead of an IndexError.
    last = pts[-1]
    return {"pos": (round(last[0], 2), round(last[1], 2)),
            "seg": max(len(pts) - 2, 0), "arrived": True,
            "remaining_s": 0.0, "progress_m": total_m, "total_m": total_m}


def journey_eta(st: Dict[str, Any]) -> GameTime:
    """The arrival of a journey state ``st`` on the GAME calendar.

    A PROJECTION, not a stored stamp: the journey runs in real seconds, so the
    calendar time it arrives at depends on how fast the calendar runs
    meanwhile. Exact game now + ``remaining_s`` × the CONFIGURED factor
    (``game_clock_factor`` — while frozen too, so a paused world shows the
    arrival it will reach once thawed instead of "now"). A factor change moves
    the displayed arrival, never the walker. Rounded to the whole second.
    """
    now, fraction = game_time_exact()
    remaining = max(0.0, float(st.get("remaining_s") or 0.0))
    ahead = remaining * max(0.0, game_clock_factor())
    return GameTime(max(0, int(round(now.total_seconds + fraction + ahead))))


def get_journey(character_name: str,
                profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any] | None:
    """The character's active journey dict, or None.

    A journey whose target does not match ``movement_target`` is stale (a
    manual teleport cleared the target, or another writer re-pointed it) and
    is treated as absent.

    An OLD-format journey (``path`` of location ids, v1) is discarded here —
    no migration by decision: the stored travel ends, and the movement target
    is cleared with it so nothing keeps pointing at a route that no longer
    exists. One write, on the first read after the format change.

    ``profile``: an already-loaded character profile to read from. Callers
    that hold one anyway (the worldmap loop) pass it and save a DB round-trip.
    """
    if not character_name:
        return None
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    j = profile.get("journey")
    if not isinstance(j, dict):
        return None
    if j.get("path") is not None:
        from app.models.character import clear_movement_target
        logger.info("Discarding a v1 journey of %s (no migration)",
                    character_name)
        clear_movement_target(character_name)   # drops the journey dict too
        profile.pop("journey", None)
        profile["movement_target"] = ""
        return None
    if j.get("started_at_s") is None and j.get("started_at_game") is not None:
        # Timed on the GAME clock (before real-time movement, 2026-11-05) —
        # discarded like a v1 journey, no migration: its stamps cannot be
        # read as real seconds. An owned one tells its owner.
        logger.info("Discarding a game-clock journey of %s (no migration)",
                    character_name)
        if _owned(j):
            cancel_journey(character_name, journey_id=j.get("journey_id"),
                           execution_kind=j.get("execution_kind"),
                           execution_ref=j.get("execution_ref"),
                           reason="journey_format_outdated")
        else:
            from app.models.character import clear_movement_target
            clear_movement_target(character_name)
        profile.pop("journey", None)
        profile["movement_target"] = ""
        return None
    if not (j.get("waypoints") and isinstance(j.get("started_at_s"), (int, float))
            and not isinstance(j.get("started_at_s"), bool)):
        if _owned(j):
            cancel_journey(character_name, journey_id=j.get("journey_id"),
                           execution_kind=j.get("execution_kind"),
                           execution_ref=j.get("execution_ref"), reason="invalid_journey_geometry")
        return None
    if j.get("execution_ref") and not j.get("execution_kind"):
        # One-time persisted normalization, not an alias in every dispatcher.
        # Cached ticker rows cannot overwrite a newer manual/ordinary journey.
        from app.core.keyed_lock import keyed_lock
        from app.models.character import get_character_profile, save_character_profile
        with keyed_lock("character_profile", character_name):
            current = get_character_profile(character_name) or {}
            if current.get("journey") != j:
                return None
            j = {**j, "execution_kind": "party_intent"}
            current["journey"] = j
            if not save_character_profile(character_name, current):
                return None
            profile["journey"] = j
    target = j.get("target") or ""
    if not target:
        # No location target is no journey: the point journeys of before plan
        # E5 are gone (the boot drops a stored one, ``motion_orders.boot``),
        # so a dict without a target is treated as absent like a v1 remnant.
        return None
    if (profile.get("movement_target") or "").strip() != target:
        return None
    return j


def _boundary_rim_point(loc: Dict[str, Any],
                        toward: Point) -> Optional[Point]:
    """The point on the location's BOUNDARY RIM nearest to ``toward``, or None
    when the location has no area at all.

    The fallback for a location without an authored opening: the journey still
    has to end somewhere on the place, and the closest rim point is where a
    traveller coming from ``toward`` would touch it. Deterministic by
    construction — ``toward`` is projected onto EVERY boundary edge (clamped to
    the edge, so a corner answers for the wedge beyond it) and the shortest of
    those projections wins; there is no candidate list to pick from and no
    dependence on the winding start. On a square this is the old facing-edge
    midpoint whenever the traveller stands straight in front of the edge, and a
    strictly better goal when it does not (contract v6 "Gebiete": concave
    outlines have no "facing edge" to speak of).

    (Whether a location may be entered at all is a gameplay question —
    ``boundary_entry.fenced`` and the access rules answer it, not this
    geometry.)
    """
    from app.core.world_geometry import boundary_world_points
    pts = boundary_world_points(loc)
    if not pts:
        return None
    tx, tz = float(toward[0]), float(toward[1])
    best: Optional[Point] = None
    best_d = 0.0
    j = len(pts) - 1
    for i, (xi, zi) in enumerate(pts):
        xj, zj = pts[j]
        j = i
        dx, dz = xi - xj, zi - zj
        length_sq = dx * dx + dz * dz
        if length_sq < 1e-18:
            px, pz = xj, zj                 # degenerate edge: its own vertex
        else:
            t = ((tx - xj) * dx + (tz - zj) * dz) / length_sq
            t = max(0.0, min(1.0, t))
            px, pz = xj + t * dx, zj + t * dz
        d = math.dist((px, pz), (tx, tz))
        if best is None or d < best_d:
            best, best_d = (round(px, 2), round(pz, 2)), d
    return best


def _opening_point(loc: Dict[str, Any],
                   toward: Point) -> Optional[Tuple[int, Point]]:
    """``(edge index, point)`` of the authored opening of ``loc`` nearest to
    ``toward``, or None when the location has none (or is unplaced).

    The EDGE travels with the point because the arrival needs it: an opening's
    room link is what routes the arriving character, and only the boundary
    edge it sits on identifies which of several openings the route aimed at.
    """
    from app.core.boundary_entry import opening_world_points
    points = opening_world_points(loc)
    if not points:
        return None
    return min(points, key=lambda ep: math.dist(ep[1], toward))


def _arrival_point(loc: Dict[str, Any],
                   toward: Point) -> Optional[Tuple[Optional[int], Point]]:
    """Where a journey ENDS on ``loc``, as ``(entry_edge, point)``:

    - Fenced plot (non-empty ``boundary_openings``): the nearest gate
      ``(edge, point)``.
    - Unfenced location whose ``entry_room`` is non-empty, WALLED
      (not :func:`boundary_entry.room_is_open`), and has at least one level-0
      outside door: the nearest such door's outer point ``door + outward * 0.5``,
      edge ``None``.
    - Otherwise: the nearest point on the boundary rim, edge ``None``.

    The departure side of the same door rule is :func:`_departure_points`.
    """
    from app.core.boundary_entry import fenced, room_is_open
    if fenced(loc):
        found = _opening_point(loc, toward)
        if found is not None:
            return found
    else:
        entry_room = str(loc.get("entry_room") or "").strip()
        lid = str(loc.get("id") or "")
        if lid and entry_room and not room_is_open(loc, entry_room):
            from app.core.worldmap_payload import location_entry_geometry
            doors = location_entry_geometry(lid).get("doors") or []
            entry_doors = [d for d in doors if d.get("room") == entry_room]
            if entry_doors:
                best = min(entry_doors, key=lambda d: math.dist(
                    (d["at_world"][0], d["at_world"][1]), toward))
                px = round(best["at_world"][0] + best["outward"][0] * 0.5, 2)
                pz = round(best["at_world"][1] + best["outward"][1] * 0.5, 2)
                return (None, (px, pz))
    rim_point = _boundary_rim_point(loc, toward)
    return None if rim_point is None else (None, rim_point)


def _start_point(character_name: str, current_loc: Optional[Dict[str, Any]],
                 current_id: str) -> Optional[Point]:
    """Where a journey of ``character_name`` sets off from, or None.

    The metre position is the truth; a character that has never been
    positioned falls back to the anchor pin of the placed location it stands
    in. Neither of the two — the character is nowhere on the map and no route
    can start.
    """
    from app.core.world_geometry import effective_boundary
    from app.models.character import get_character_pos

    pos = get_character_pos(character_name)
    if pos is not None:
        return (float(pos["x"]), float(pos["z"]))
    if current_loc is not None and effective_boundary(current_loc) is not None:
        cx, cz, _yaw, _pts = effective_boundary(current_loc)
        return (cx, cz)
    logger.info("No start point for %s (pos None, location %r) — no journey",
                character_name, current_id or "")
    return None


# 2/sqrt(2) cm > the 1 cm rounding grid on at least one axis: no collapsed pair.
MIN_WAYPOINT_GAP_M = 0.02


def _thin_points(points: List[Point]) -> List[Point]:
    """Drop points within 2 cm of the last kept one, always preserving the goal.

    Two kept points differ by >= 1.414 cm on at least one axis, so rounding
    the payload to two decimals cannot collapse a segment (spec section 4.3).
    """
    if len(points) <= 1:
        return points
    kept = [points[0]]
    for pt in points[1:-1]:
        if math.dist(kept[-1], pt) >= MIN_WAYPOINT_GAP_M:
            kept.append(pt)
    goal = points[-1]
    while kept and math.dist(kept[-1], goal) < MIN_WAYPOINT_GAP_M:
        kept.pop()  # Even the start goes when only the goal fits.
    kept.append(goal)
    return kept


#: How far the inner and outer points of a door lie from the door line
#: (``at_world ∓ outward · 0.5``, the same half metre as :func:`_arrival_point`).
DOOR_STEP_M = 0.5
#: How far a detour corner is pushed out of the polygon it walks round.
DETOUR_OFFSET_M = 0.5
#: The mitre of a sharp corner is capped at this distance from the corner.
DETOUR_OFFSET_CAP_M = 1.5
#: A door counts as lying ON the building contour within this distance.
DOOR_ON_CONTOUR_M = 0.3


def _departure_points(loc: Dict[str, Any], room_id: str,
                      toward: Point) -> List[Point]:
    """``[inner, outer]`` of the outside door a journey leaves its start
    room through, or ``[]`` (plan E7 decision 6).

    Only a WALLED (not :func:`boundary_entry.room_is_open`) room on level 0
    with at least one level-0 outside door of its own has such a door; of
    several, the one whose ``at_world`` lies nearest to ``toward`` wins.
    Inner = ``at_world − outward · 0.5``, outer = ``at_world + outward · 0.5``,
    rounded to two decimals. A room without an outside door (an inner room) or
    on an upper storey keeps the straight start — not solved here.
    """
    from app.core.boundary_entry import room_is_open
    from app.core.motion_orders import _room_level
    room_id = (room_id or "").strip()
    lid = str((loc or {}).get("id") or "")
    if not lid or not room_id or room_is_open(loc, room_id):
        return []
    if _room_level(loc, room_id) != 0:
        return []
    from app.core.worldmap_payload import location_entry_geometry
    doors = [d for d in location_entry_geometry(lid).get("doors") or []
             if d.get("room") == room_id]
    if not doors:
        return []
    best = min(doors, key=lambda d: math.dist(
        (float(d["at_world"][0]), float(d["at_world"][1])), toward))
    ax, az = float(best["at_world"][0]), float(best["at_world"][1])
    ox, oz = float(best["outward"][0]), float(best["outward"][1])
    inner = (round(ax - ox * DOOR_STEP_M, 2), round(az - oz * DOOR_STEP_M, 2))
    outer = (round(ax + ox * DOOR_STEP_M, 2), round(az + oz * DOOR_STEP_M, 2))
    return [inner, outer]


def _poly(points: Any) -> List[Point]:
    """``points`` as a list of float pairs (``[]`` for anything unusable)."""
    out: List[Point] = []
    for pt in points or []:
        try:
            out.append((float(pt[0]), float(pt[1])))
        except (TypeError, ValueError, IndexError):
            return []
    return out


def _segment_point_distance(p: Point, a: Point, b: Point) -> float:
    """Distance from ``p`` to the segment ``a``–``b``."""
    dx, dz = b[0] - a[0], b[1] - a[1]
    length_sq = dx * dx + dz * dz
    if length_sq < 1e-18:
        return math.dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / length_sq))
    return math.dist(p, (a[0] + t * dx, a[1] + t * dz))


def _detour_polygon(geo: Dict[str, Any], room_id: str,
                    door_at: Point) -> List[Point]:
    """The polygon a departure walks round (plan E7 decision 6, review R2 N2).

    The building contour when the door lies on it (≤ 0.3 m from one of its
    edges); otherwise the start room's own level-0 outline from the entry
    geometry (a location without a drawn outline, or a walled room standing
    outside the contour); otherwise ``[]`` — no detour.
    """
    contour = _poly((geo or {}).get("contour"))
    if len(contour) >= 3:
        n = len(contour)
        if min(_segment_point_distance(door_at, contour[i], contour[(i + 1) % n])
               for i in range(n)) <= DOOR_ON_CONTOUR_M:
            return contour
    for entry in (geo or {}).get("rooms") or []:
        if isinstance(entry, dict) and entry.get("room") == room_id:
            outline = _poly(entry.get("outline"))
            if len(outline) >= 3:
                return outline
    return []


def _hits_open_interior(a: Point, b: Point, polygon: List[Point]) -> bool:
    """Whether the segment ``a``–``b`` passes through the OPEN interior of
    ``polygon``. Running along an edge or touching a corner from outside is
    no hit: the segment is cut at every edge crossing and every vertex it
    touches, and only the midpoint of a piece strictly inside counts."""
    from app.core.world_geometry import point_in_polygon
    dx, dz = b[0] - a[0], b[1] - a[1]
    length_sq = dx * dx + dz * dz
    ts = [0.0, 1.0]
    n = len(polygon)
    for i in range(n):
        p, q = polygon[i], polygon[(i + 1) % n]
        ex, ez = q[0] - p[0], q[1] - p[1]
        denom = dx * ez - dz * ex
        if abs(denom) > 1e-12:
            t = ((p[0] - a[0]) * ez - (p[1] - a[1]) * ex) / denom
            u = ((p[0] - a[0]) * dz - (p[1] - a[1]) * dx) / denom
            if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9:
                ts.append(min(1.0, max(0.0, t)))
        if length_sq > 1e-18 and _segment_point_distance(p, a, b) <= 1e-9:
            ts.append(min(1.0, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / length_sq)))
    ts.sort()
    for t0, t1 in zip(ts, ts[1:]):
        if t1 - t0 <= 1e-9:
            continue
        tm = (t0 + t1) / 2.0
        mx, mz = a[0] + dx * tm, a[1] + dz * tm
        # point_in_polygon is the half-open ray cast, so the piece must also
        # keep off the rim: a midpoint within 1e-9 of an edge runs along it.
        if point_in_polygon(mx, mz, polygon) and min(
                _segment_point_distance((mx, mz), polygon[i], polygon[(i + 1) % n])
                for i in range(n)) > 1e-9:
            return True
    return False


def _offset_corners(polygon: List[Point]) -> List[Point]:
    """Every corner pushed 0.5 m outwards along the mitre
    ``0.5 · (n1 + n2) / (1 + n1·n2)`` of its two edges' outward normals,
    capped at 1.5 m. The winding is read off the signed (shoelace) area, so
    either orientation gives outward normals."""
    n = len(polygon)
    area2 = sum(polygon[i][0] * polygon[(i + 1) % n][1]
                - polygon[(i + 1) % n][0] * polygon[i][1] for i in range(n))
    sign = 1.0 if area2 > 0 else -1.0
    normals: List[Point] = []
    for i in range(n):
        p, q = polygon[i], polygon[(i + 1) % n]
        ex, ez = q[0] - p[0], q[1] - p[1]
        length = math.hypot(ex, ez) or 1.0
        # Counter-clockwise in (x, z) (positive area): the outward normal of
        # the edge direction (ex, ez) is (ez, −ex).
        normals.append((sign * ez / length, -sign * ex / length))
    out: List[Point] = []
    for i in range(n):
        n1, n2 = normals[i - 1], normals[i]     # edge into, edge out of corner i
        dot = n1[0] * n2[0] + n1[1] * n2[1]
        sx, sz = n1[0] + n2[0], n1[1] + n2[1]
        if 1.0 + dot > 1e-9:
            vx, vz = DETOUR_OFFSET_M * sx / (1.0 + dot), DETOUR_OFFSET_M * sz / (1.0 + dot)
        else:                                   # a hairpin: straight out along n1
            vx, vz = DETOUR_OFFSET_CAP_M * n1[0], DETOUR_OFFSET_CAP_M * n1[1]
        length = math.hypot(vx, vz)
        if length > DETOUR_OFFSET_CAP_M:
            vx, vz = vx * DETOUR_OFFSET_CAP_M / length, vz * DETOUR_OFFSET_CAP_M / length
        out.append((round(polygon[i][0] + vx, 2), round(polygon[i][1] + vz, 2)))
    return out


def _contour_detour(outer: Point, target: Point, polygon: List[Point],
                    door_at: Point) -> List[Point]:
    """The offset corners that take the stretch ``outer`` → ``target`` round
    ``polygon`` instead of through it (plan E7 decision 6, review I4/R2 m2).

    Empty when the polygon is degenerate, when the stretch does not cross the
    polygon's open interior, or when neither walking direction is usable.
    The two directions start at the two endpoints of the polygon edge nearest
    to ``door_at`` (ascending index from its end corner, descending from its
    start corner) and add the next offset corner greedily until the stretch
    from the last corner to ``target`` crosses no more; a direction needing
    more than ``len(polygon)`` corners is unusable. The shorter total
    (``outer`` → corners → ``target``) wins, a tie goes to the ascending
    direction.
    """
    poly = _poly(polygon)
    n = len(poly)
    if n < 3 or not _hits_open_interior(outer, target, poly):
        return []
    corners = _offset_corners(poly)
    k = min(range(n), key=lambda i: _segment_point_distance(door_at, poly[i], poly[(i + 1) % n]))

    def walk(first: int, step: int) -> Optional[List[Point]]:
        picked: List[Point] = []
        idx = first
        for _ in range(n):
            picked.append(corners[idx])
            if not _hits_open_interior(corners[idx], target, poly):
                return picked
            idx = (idx + step) % n
        return None

    def length(path: List[Point]) -> float:
        chain = [outer] + path + [target]
        return sum(math.dist(p, q) for p, q in zip(chain, chain[1:]))

    candidates = [c for c in (walk((k + 1) % n, 1), walk(k, -1)) if c is not None]
    if not candidates:
        return []
    return min(candidates, key=length)     # min keeps the first (ascending) on a tie


#: The reason of :func:`start_journey` (and of a walk in the open,
#: ``motion_orders._walk_length``) when no route search could run — the route
#: worker was unavailable, closing, crashed, hung or its queue wait ran out
#: (``route_worker.WORKER_FAILURES``). Unlike ``no_route`` it says nothing
#: about the way: every caller stores nothing for it (no travel_failed note,
#: no pooling, no flags at the origin, no blocked intent), logs one line and
#: lets the next tick or turn try again.
ROUTE_UNAVAILABLE = "route_unavailable"


def _leg_key(a: Point, b: Point) -> Tuple[Point, Point]:
    """The memo key of the nav-grid leg a -> b (:func:`_route_stops`)."""
    return (float(a[0]), float(a[1])), (float(b[0]), float(b[1]))


def _route_stops(stops: List[Point], ctx: Any,
                 memo: Optional[Dict[Tuple[Point, Point], Any]] = None, *,
                 route_priority: str = "interactive"
                 ) -> Optional[List[List[Point]]]:
    """One nav-grid leg per consecutive pair of ``stops`` (a stop within
    1e-9 of the previous one is dropped), or None when any leg has no route.
    A single remaining stop still gets its one-point leg (already there).

    Every leg is searched through ``route_worker.route`` (in the route
    worker process once the server enabled it) with the request class
    ``route_priority`` ("interactive" for a player or a chat turn,
    "background" for wanderers and forced-rule journeys).

    ``memo`` (the caller's dict, one per route build) keeps every searched
    leg's answer, a failed one included: a failed search runs to the nav
    grid's budget, so the fallback stages of :func:`_bake_route` must never
    search the same leg twice (final review I1). Across route builds the
    route worker's negative memo does the same for a failed leg on the same
    built context.

    A leg no search answered raises ``route_worker.RouteUnavailable`` out of
    here (nothing is memoised for it): the route is unknown, not blocked, so
    no fallback stage may run on it either."""
    from app.core import route_worker
    kept: List[Point] = []
    for stop in stops:
        if not kept or math.dist(kept[-1], stop) > 1e-9:
            kept.append(stop)
    if len(kept) == 1:
        kept.append(kept[0])
    legs: List[List[Point]] = []
    for a, b in zip(kept, kept[1:]):
        key = _leg_key(a, b)
        if memo is not None and key in memo:
            leg = memo[key]
        else:
            leg = route_worker.route(a, b, ctx, priority=route_priority)
            if memo is not None:
                memo[key] = leg
        if not leg:
            return None
        legs.append(leg)
    return legs


#: A start point counts as inside its stored start room within this distance
#: of the room outline (stored positions are rounded to the centimetre).
START_IN_ROOM_M = 0.01


def _start_in_room(geo: Dict[str, Any], room_id: str, start: Point) -> bool:
    """Whether ``start`` lies in the level-0 outline of ``room_id`` from the
    entry geometry (rim inclusive). The stored room can be stale — a
    replaced or cancelled journey on the own plot leaves location and room
    as they were while the point is already outside the house — and the
    door route from such a point would walk back through the wall. A room
    without an outline in the entry geometry gives False (no door route)."""
    from app.core.world_geometry import polygon_distance
    for entry in (geo or {}).get("rooms") or []:
        if isinstance(entry, dict) and entry.get("room") == room_id:
            outline = _poly(entry.get("outline"))
            if len(outline) >= 3:
                return polygon_distance(start[0], start[1], outline) <= START_IN_ROOM_M
    return False


def _corner_in_foreign_place(corners: List[Point], outer: Point,
                             current_loc: Optional[Dict[str, Any]], ctx: Any) -> bool:
    """Whether a detour corner lies in a placed location other than
    ``current_loc`` that does NOT also hold the outer door point — a
    neighbour the detour would trespass on. An enclosing village that holds
    both changes nothing. Rim inclusive, like ``boundary_contains``, over
    the nav context's location snapshot (its world-metre regions)."""
    from app.core.world_geometry import polygon_distance
    own = str((current_loc or {}).get("id") or "")
    for region in getattr(ctx, "regions", None) or []:
        if region.lid == own:
            continue
        if polygon_distance(outer[0], outer[1], region.points) <= 1e-9:
            continue
        if any(polygon_distance(c[0], c[1], region.points) <= 1e-9 for c in corners):
            return True
    return False


def _journey_speed(character_name: str) -> float:
    """The metres per REAL second a journey of ``character_name`` walks at:
    the world's travel speed × the character's pace factor, clamped. The one
    source for :func:`_bake_route_ex` and the plan check of
    :func:`start_journey`."""
    pace = travel_pace_factor(character_name) if character_name else 1.0
    return min(_MAX_SPEED_M_S, max(_MIN_SPEED_M_S, get_travel_speed_m_s() * pace))


def _bake_route(start: Point, goal: Point,
                current_loc: Optional[Dict[str, Any]], *, character_name: str = "",
                start_room: str = "", route_priority: str = "interactive"
                ) -> Tuple[Optional[List[List[float]]], float]:
    """``(waypoints, speed)`` of :func:`_bake_route_ex` — the route builder
    without the signature of the nav context it searched on. Raises
    ``route_worker.RouteUnavailable`` like it."""
    waypoints, speed, _sig = _bake_route_ex(start, goal, current_loc,
                                            character_name=character_name,
                                            start_room=start_room,
                                            route_priority=route_priority)
    return waypoints, speed


def _bake_route_ex(start: Point, goal: Point,
                   current_loc: Optional[Dict[str, Any]], *, character_name: str = "",
                   start_room: str = "", route_priority: str = "interactive"
                   ) -> Tuple[Optional[List[List[float]]], float, Optional[Tuple[str, str]]]:
    """``(waypoints, speed, ctx_sig)`` for the walk ``start`` → ``goal``, or
    ``(None, speed, ctx_sig)`` when there is no walkable polyline. Raises
    ``route_worker.RouteUnavailable`` (carrying ``ctx_sig``) when a leg could
    not be searched at all — :data:`ROUTE_UNAVAILABLE`, never "no route".
    ``ctx_sig`` is the signature of the ONE nav context every leg was
    searched on (``None`` for a context without one, e.g. a smoke's patched
    ``build_nav_context``) — what :func:`start_journey` compares a
    :class:`RoutePlan` against.

    The one route builder both journey kinds share — a LOCATION goal and a
    free POINT goal differ in where the goal comes from, never in how it is
    walked to. ``current_loc`` is the placed location the character is
    standing IN (None out in the open): the route then leaves through ITS
    opening first, exactly like every other way out. A location without an
    opening gets no such waypoint — the character simply walks off its own
    footprint, which the nav grid exempts for the start.

    ``start_room`` is the room the character stands in. A walled level-0 room
    with an outside door is left THROUGH that door (plan E7 decision 6) —
    only when ``start`` really lies in that room's outline (a stale stored
    room must not lead back into the house, :func:`_start_in_room`): the
    nav grid knows no walls, so without the door the first leg cut straight
    through them. The stops are start → inner → outer door point → the
    offset corners round the detour polygon (:func:`_detour_polygon`,
    :func:`_contour_detour`; only when the stretch outer point → next stop
    crosses it) → the fenced plot's gate → goal. The fallback chain never
    turns a route that existed before into None: stage 1 is that full chain;
    when one of its legs has no route, or a corner lies in a foreign location
    that does not hold the outer point too, stage 2 drops the corners; when
    that fails as well, stage 3 is the route without the door. The stages
    share one leg memo (no leg is searched twice), and the chain stops as
    soon as the leg gate → goal has failed — every stage ends with it, so
    none can succeed (final review I1). Not solved:
    inner rooms without an outside door and upper storeys keep the straight
    start, and the leg gate → goal takes no detour.

    ``t_cum`` is baked here and only here: ``segment_costs`` answers
    seconds at 1 m/s (the terrain ``speed_factor`` is already inside), and
    the world's travel speed — read ONCE, and returned so the caller can
    write it onto the journey — turns that into the journey's own clock.

    ``route_priority`` is the request class of every leg search
    (:func:`_route_stops`). The costing itself stays in the caller's thread
    and is measured as ``hot_path_stats`` line ``route_bake`` (``cost_ms``,
    ``legs``).
    """
    from app.core.nav_grid import build_nav_context, segment_costs
    from app.core.route_worker import RouteUnavailable

    speed = _journey_speed(character_name)
    ctx = build_nav_context()               # ONE context for the whole start
    ctx_sig = getattr(ctx, "sig", None)
    own_opening = (_opening_point(current_loc, goal)
                   if current_loc is not None else None)
    exit_point = None if own_opening is None else own_opening[1]
    gate = [exit_point] if exit_point is not None else []

    legs: Optional[List[List[Point]]] = None
    memo: Dict[Tuple[Point, Point], Any] = {}

    def dead_end() -> bool:
        # The last leg gate -> goal is the same in every stage: once it has
        # no route, no later stage can have one.
        if not gate:
            return False
        key = _leg_key(gate[0], goal)
        return key in memo and not memo[key]

    door = (_departure_points(current_loc, start_room, goal)
            if current_loc is not None and start_room else [])
    geo: Dict[str, Any] = {}
    if door:
        from app.core.worldmap_payload import location_entry_geometry
        geo = location_entry_geometry(str(current_loc.get("id") or ""))
        if not _start_in_room(geo, start_room, start):
            door = []                       # stale room: the start is outside it
    try:
        if door:
            inner, outer = door
            corners: List[Point] = []
            # The door line is the midpoint of inner and outer point.
            door_at = ((inner[0] + outer[0]) / 2.0, (inner[1] + outer[1]) / 2.0)
            polygon = _detour_polygon(geo, start_room, door_at)
            if polygon:
                corners = _contour_detour(outer, gate[0] if gate else goal, polygon, door_at)
            if corners and not _corner_in_foreign_place(corners, outer, current_loc, ctx):
                legs = _route_stops([start, inner, outer] + corners + gate + [goal], ctx, memo,
                                    route_priority=route_priority)
            if legs is None and not dead_end():  # stage 2: no corners
                legs = _route_stops([start, inner, outer] + gate + [goal], ctx, memo,
                                    route_priority=route_priority)
        if legs is None and not dead_end():     # stage 3: the route without a door
            legs = _route_stops([start] + gate + [goal], ctx, memo,
                                route_priority=route_priority)
    except RouteUnavailable as e:
        # No search ran: the verdict is "unknown", and no later stage may run
        # on it. The plan check needs the signature of this context too
        # (start_journey adopts a plan's verdict like its waypoints).
        e.ctx_sig = ctx_sig
        raise
    if legs is None:
        return None, speed, ctx_sig

    points: List[Point] = []
    for leg in legs:
        for pt in leg:
            # The joint between two legs is the same point twice — drop it,
            # a zero-length segment carries no information (journey_state
            # tolerates one, but the payload should not invent it).
            if points and math.dist(points[-1], pt) <= 1e-9:
                continue
            points.append((float(pt[0]), float(pt[1])))
    if not points:
        return None, speed, ctx_sig

    points = _thin_points(points)
    from app.core import hot_path_stats
    cost_t0 = time.monotonic()
    costs = segment_costs(points, ctx)      # seconds at 1 m/s
    hot_path_stats.record("route_bake", {"cost_ms": (time.monotonic() - cost_t0) * 1000.0,
                                         "legs": float(len(legs))})
    waypoints: List[List[float]] = [[points[0][0], points[0][1], 0.0]]
    t_cum = 0.0
    for i, cost in enumerate(costs):
        # A cost of 0.0 is legal (two waypoints closer than a millimetre):
        # the next waypoint then simply carries the same t_cum.
        t_cum += max(cost, 0.0) / speed
        waypoints.append([points[i + 1][0], points[i + 1][1],
                          round(t_cum, 3)])
    return waypoints, speed, ctx_sig


def departure_bridge(character_name: str) -> Tuple[str, float]:
    """``(clip kind, clip seconds)`` a figure needs to LEAVE its current pose
    before it can walk — ``("", 0.0)`` when nothing is configured. The
    seconds are the clip's REAL playback length — exactly what a journey
    waits (:func:`_departure_start`).

    A character that walks away while still sitting is the jump this exists to
    remove. The rule comes from the transition table
    (``animation_clips.resolve_transition``): from what the pose plays now, to
    what walking plays (the admin's ``walk`` role). The length is the CLIP's
    own, from its sidecar — no separate number to keep in step with it.

    A rule with ``accel`` above 0 is NOT a wait: the figure is meant to get
    going while the clip runs, so such a rule delays nothing and the answer is
    empty. Only a rule that keeps the figure on the spot holds the journey.

    Never raises: a missing catalog, an unknown pose or a clip without a
    sidecar all mean "no bridge", and the journey starts as it always did.
    The work is :func:`exit_bridge_for_pose` on the character's effective
    pose.
    """
    try:
        from app.models.character import get_effective_pose_key
        pose_key = get_effective_pose_key(character_name)
    except Exception as e:                                   # pragma: no cover
        logger.debug("departure bridge for %s: %s", character_name, e)
        return "", 0.0
    from app.core.transition_misses import note_switch
    note_switch(character_name, pose_key, "walking")
    return exit_bridge_for_pose(pose_key)


def exit_bridge_for_pose(pose_key: str) -> Tuple[str, float]:
    """``(clip kind, clip seconds)`` of the exit clip that takes a figure out
    of ``pose_key`` into walking — :func:`departure_bridge` starting from a
    POSE instead of a character, for a caller that knows the pose a
    character HELD (it has just been cleared) rather than the one it holds.

    Same rules: a ramping rule (``accel`` > 0) and a clip without a length
    answer ``("", 0.0)``, and nothing here raises.
    """
    try:
        from app.core.animation_clips import clip_meta, resolve_pose_transition, rule_kind
        rule = resolve_pose_transition(pose_key, "walking")
        if not rule or float(rule.get("accel") or 0) > 0:
            return "", 0.0
        via = rule_kind(rule)
        meta = clip_meta(via) or {}
        seconds = float(meta.get("duration_s") or 0.0)
        return (via, seconds) if seconds > 0 else ("", 0.0)
    except Exception as e:                                   # pragma: no cover
        logger.debug("exit bridge for pose %r: %s", pose_key, e)
        return "", 0.0


def _seat_leg(character_name: str, start: Point,
              current_id: str) -> Tuple[Optional[Point], Point]:
    """``(seat, start)`` for a journey that begins on a SEAT whose exit clip
    carries the figure off it: the route then starts at the stand point
    (``room_stand.bridge_stand_point``), and the seat comes back as the
    first point of a ZERO-TIME leg — the clip walked it, not the route.
    ``(None, start)`` unchanged when the character holds no place, the clip
    stays on the spot, or the stand point lies outside the current location
    (walking there would already leave it — the journey starts as today).
    Never raises: a broken layout or clip table means the journey starts
    as it always did."""
    try:
        from app.core import places
        from app.core.room_stand import bridge_stand_point
        from app.models.character import get_effective_pose_key
        held = places.place_of(character_name)
        if held is None:
            return None, start
        stand = bridge_stand_point(character_name, held,
                                   get_effective_pose_key(character_name))
        if stand is not None and (current_id == ""
                                  or places.inside(current_id, *stand)):
            return start, stand
    except Exception as e:                                   # pragma: no cover
        logger.debug("seat leg for %s: %s", character_name, e)
    return None, start


def _with_seat_leg(waypoints: List[List[float]],
                   seat: Optional[Point]) -> List[List[float]]:
    """The seat as a zero-time first waypoint in front of a route baked
    from the stand point. ``journey_state`` walks a zero-time leg in no
    time once the journey runs, and clamps to the seat — where the exit
    clip begins — before the delayed start."""
    if seat is None:
        return waypoints
    return [[seat[0], seat[1], 0.0]] + waypoints


def _departure_start(exit_s: float) -> float:
    """MOTION-clock second at which a journey starts walking: now plus the
    exit clip's REAL length. The client plays the clip in real seconds and the
    journey counts real seconds, so the clip length IS the delay — at every
    game-clock factor. Rounded UP to the millisecond the stamp is stored with,
    so the route never begins under the running clip."""
    start = timeutils.motion_time() + max(0.0, float(exit_s or 0.0))
    return math.ceil(start * 1000.0) / 1000.0


class _RouteInputs(NamedTuple):
    """What a journey's route search is built from (:func:`_journey_route_inputs`)."""
    current_id: str
    current_loc: Optional[Dict[str, Any]]
    start: Point
    seat: Optional[Point]
    entry_edge: Any
    goal: Point
    start_room: str


def _journey_target(character_name: str, target_id: str
                    ) -> Tuple[Optional[Dict[str, Any]], str]:
    """``(target location, "")`` or ``(None, reason)`` — the target gates
    of :func:`start_journey` (unknown, not known to the character, unplaced).
    Reads only; shared with :func:`plan_journey_route`."""
    from app.core.world_geometry import effective_boundary
    from app.models.character import get_known_locations
    from app.models.world import get_location_by_id

    if not character_name or not target_id:
        return None, "unknown_target"
    target = get_location_by_id(target_id)
    if not target:
        return None, "unknown_target"
    if target_id not in (get_known_locations(character_name) or []):
        return None, "unknown_target"
    if effective_boundary(target) is None:
        return None, "unplaced_target"
    return target, ""


def _journey_route_inputs(character_name: str, target_id: str,
                          target: Dict[str, Any]) -> Tuple[Optional[_RouteInputs], str]:
    """``(inputs, "")`` or ``(None, "no_route")`` — the current location,
    start point (after the seat leg), seat, arrival and start room a route to
    ``target`` is searched from. Reads only: the ONE source of these steps
    for :func:`start_journey` and :func:`plan_journey_route`, so a plan and
    its check under the lock can never drift apart."""
    from app.models.character import get_character_current_location
    from app.models.world import get_location_by_id

    current_id = (get_character_current_location(character_name) or "").strip()
    if current_id == target_id:
        # Already standing in the target — there is nothing to walk. The
        # callers guard this (SetLocation only journeys across locations), so
        # this is the belt, not the braces.
        return None, "no_route"

    current_loc = get_location_by_id(current_id) if current_id else None
    start = _start_point(character_name, current_loc, current_id)
    if start is None:
        # No point and no placed location to derive one from: the character
        # is nowhere on the map, so no route can start. Not a knowledge or
        # placement problem of the TARGET — reported as no_route, the only
        # reason that describes "there is no walkable line".
        return None, "no_route"
    # Getting up off a seat may already carry the figure a step: the route
    # starts where the exit clip sets it down.
    seat, start = _seat_leg(character_name, start, current_id)

    arrival = _arrival_point(target, start)
    if arrival is None:                     # placement was checked by the caller
        return None, "no_route"
    entry_edge, goal = arrival

    from app.core import places
    start_room = places.where(character_name)[1] if current_loc is not None else ""
    return _RouteInputs(current_id, current_loc, start, seat, entry_edge, goal,
                        start_room), ""


@dataclass(frozen=True)
class RoutePlan:
    """A route searched BEFORE the caller takes ``party_membership``
    (:func:`plan_journey_route`, plan "route worker" decision 8).

    ``world_gen`` and ``hf_generation`` are the plan's FIRST reads (the
    whole key before its inputs); ``ctx_sig`` is the signature of the nav
    context the route was really searched on (``None``: never adopted).
    ``waypoints`` is the baked route BEFORE the seat leg (None: no route).
    ``unavailable`` is the route worker failure when no search could run
    (waypoints None then, and the verdict is :data:`ROUTE_UNAVAILABLE`, not
    "no route"). :func:`start_journey` adopts it only when every input it
    reads under the lock is the same."""
    target_id: str
    current_id: str
    start: Point
    seat: Any
    goal: Point
    entry_edge: Any
    start_room: str
    ctx_sig: Optional[Tuple[str, str]]
    world_gen: int
    hf_generation: int
    speed: float
    waypoints: Optional[List[List[float]]]
    unavailable: str = ""


def plan_journey_route(character_name: str, target_id: str, *,
                       route_priority: str = "interactive") -> Optional[RoutePlan]:
    """The route search of :func:`start_journey`, done ahead and WITHOUT any
    write — so a caller can run it before it takes ``party_membership``
    and hand it to ``start_journey(..., route_plan=...)``, which re-checks
    it exactly under the lock.

    The world and heightfield generations are read FIRST (a key captured
    after its inputs would match under the lock although the route came from
    older data). None — the caller then searches under the lock as before —
    when the character is travelling (a journey dict in the profile: its
    start is the old journey's pure point, which moves on with the motion
    clock; checked WITHOUT :func:`get_journey`, which may write), the target
    is unknown/unplaced, there is no start point, or any read raises
    (logged at DEBUG)."""
    from app.core import heightfield
    from app.models.world import world_generation
    world_gen = world_generation()
    hf_generation = heightfield.generation()
    try:
        from app.models.character import get_character_profile
        if isinstance((get_character_profile(character_name) or {}).get("journey"), dict):
            return None
        target, _reason = _journey_target(character_name, target_id)
        if target is None:
            return None
        inputs, _reason = _journey_route_inputs(character_name, target_id, target)
        if inputs is None:
            return None
        from app.core.route_worker import RouteUnavailable
        unavailable = ""
        try:
            waypoints, speed, ctx_sig = _bake_route_ex(
                inputs.start, inputs.goal, inputs.current_loc, character_name=character_name,
                start_room=inputs.start_room, route_priority=route_priority)
        except RouteUnavailable as e:
            # Carried to the lock like a route: searching again under
            # party_membership would hold it for another queue wait.
            waypoints, speed = None, _journey_speed(character_name)
            ctx_sig, unavailable = getattr(e, "ctx_sig", None), e.failure
        return RoutePlan(target_id=target_id, current_id=inputs.current_id,
                         start=inputs.start, seat=inputs.seat, goal=inputs.goal,
                         entry_edge=inputs.entry_edge, start_room=inputs.start_room,
                         ctx_sig=ctx_sig, world_gen=world_gen,
                         hf_generation=hf_generation, speed=speed, waypoints=waypoints,
                         unavailable=unavailable)
    except Exception as e:  # noqa: BLE001 — no plan: the search runs under the lock
        logger.debug("no route plan for %s -> %s: %s", character_name, target_id, e)
        return None


def _plan_matches(plan: RoutePlan, target_id: str, inputs: _RouteInputs,
                  character_name: str) -> bool:
    """Whether every input of the route search read now (under the caller's
    lock) is the one ``plan`` searched with. The generations are read
    LAST: equal to the plan's FIRST reads, nothing was written in between."""
    from app.core import heightfield
    from app.core.nav_grid import build_nav_context
    from app.models.world import world_generation
    if plan.ctx_sig is None:
        return False
    if (plan.target_id != target_id or plan.current_id != inputs.current_id
            or plan.start != inputs.start or plan.seat != inputs.seat
            or plan.goal != inputs.goal or plan.entry_edge != inputs.entry_edge
            or plan.start_room != inputs.start_room):
        return False
    if plan.speed != _journey_speed(character_name):
        return False
    if getattr(build_nav_context(), "sig", None) != plan.ctx_sig:
        return False
    return (world_generation() == plan.world_gen
            and heightfield.generation() == plan.hf_generation)


def start_journey(character_name: str, target_id: str,
                  target_room: str = "", target_pose: str = "",
                  journey_id: str = "", execution_ref: str = "",
                  execution_kind: str = "", route_priority: str = "interactive",
                  route_plan: Optional[RoutePlan] = None
                  ) -> Tuple[Dict[str, Any] | None, str]:
    """Begin a timed journey to ``target_id``.

    Returns ``(journey, reason)`` — exactly one of the two is filled:

    ``''``              the journey was stored and is running
    ``unknown_target``  no such location, or the character does not know it
                        (the knowledge gate sits on the TARGET only; the way
                        over open terrain is free)
    ``unplaced_target`` the location exists but stands on no map
    ``no_route``        no walkable polyline (terrain, buildings, or the
                        character has no point to start from)
    ``route_unavailable`` no route search could run (:data:`ROUTE_UNAVAILABLE`:
                        the route worker was unavailable, closing, crashed,
                        hung, or its queue wait ran out) — transient, says
                        nothing about the way; the caller stores nothing and
                        tries again later

    Leave/access checks are the CALLER's job (SetLocation already does them)
    — this only handles the mechanics. The route is
    ``position → own opening → target opening``: a character standing in a
    placed location leaves through ITS opening, exactly like every other way
    out. Where the journey ARRIVES (which room) is decided at arrival time by
    the ticker, not here.

    ``target_room`` / ``target_pose``: what the character ASKED for at the
    destination ("Cafe, Hauptraum, sitting"). They ride on the journey and the
    arrival honours them (``_settle_arrival``) — without them a journey only
    knows the place, and every arrival fell back to the ground. Access to the
    room is re-checked at arrival, because rules may flip on the road.

    ``route_priority``: the request class of the route search
    (:func:`_bake_route`) — "background" for wanderers and forced-rule
    journeys, so a route worker stays free for players.

    ``route_plan``: a route searched ahead by :func:`plan_journey_route`
    (``move_character`` does it before ``party_membership``). Its
    waypoints are adopted only when every input read here is the same
    (:func:`_plan_matches`) and no journey was replaced on the way
    (route worker event ``plan_reused``); otherwise the route is searched
    here as without a plan (``plan_stale``).
    """
    from app.models.character import get_character_profile, save_character_profile

    target, reason = _journey_target(character_name, target_id)
    if target is None:
        return None, reason

    # A REPLACED journey (plan E6 decision 8, review R1 #7): the new route
    # starts on the old journey's pure point, not on the stored ticker point
    # (up to one beat old) — written BEFORE the location is read (review R2
    # N9), raw, because this runs under party_membership (review R3 K5).
    # The write stays even when the new start is refused below (no_route,
    # stale, write_failed): the old journey then runs on from the very point
    # it stands on, so the stored point is only fresher, never wrong.
    from app.core import travel_orders
    replaced = get_journey(character_name)
    if replaced:
        _write_pure_point(character_name, replaced)

    inputs, reason = _journey_route_inputs(character_name, target_id, target)
    if inputs is None:
        return None, reason
    current_id, current_loc = inputs.current_id, inputs.current_loc
    seat = inputs.seat

    adopted = False
    if route_plan is not None:
        from app.core import route_worker
        # A replaced journey means another start ran between plan and lock:
        # never adopt, whatever the comparison says (decision 8).
        adopted = (not replaced
                   and _plan_matches(route_plan, target_id, inputs, character_name))
        route_worker._event("plan_reused" if adopted else "plan_stale")
    if adopted:
        if route_plan.unavailable:
            return None, ROUTE_UNAVAILABLE
        # A copy: the journey dict must not share lists with the plan.
        waypoints = (None if route_plan.waypoints is None
                     else [list(w) for w in route_plan.waypoints])
        speed = route_plan.speed
    else:
        from app.core.route_worker import RouteUnavailable
        try:
            waypoints, speed = _bake_route(inputs.start, inputs.goal, current_loc,
                                           character_name=character_name,
                                           start_room=inputs.start_room,
                                           route_priority=route_priority)
        except RouteUnavailable:
            return None, ROUTE_UNAVAILABLE
    if waypoints is None:
        return None, "no_route"
    waypoints = _with_seat_leg(waypoints, seat)
    entry_edge = inputs.entry_edge

    # STANDING UP TAKES TIME. The journey starts that much LATER, so the
    # figure stays where it is while it gets up instead of gliding away
    # mid-animation — `journey_state` clamps a not-yet-started journey to its
    # first point on its own, and the ETA moves with it because it is derived
    # from the same stamp.
    exit_clip, exit_s = departure_bridge(character_name)
    # The order of the journey (plan E6 decision 2): its id, the motion second
    # it was decided (BEFORE the departure delay) and where it starts — room,
    # storey, floor and the pose it leaves, unreadable at a later boot.
    issued = round(timeutils.motion_time(), 3)
    origin = _order_start(character_name, current_id, current_loc)
    journey = {"target": target_id, "waypoints": waypoints,
               "started_at_s": _departure_start(exit_s), "speed_m_s": speed,
               "gait": journey_gait(speed, get_travel_speed_m_s()),
               "entry_edge": entry_edge}
    journey["order_id"] = travel_orders.new_order_id()
    journey["issued_motion_s"] = issued
    journey["order_start"] = origin
    journey["order_revision"] = 1
    # Preserve the caller's party claim in the same write as the journey.
    journey["journey_id"] = journey_id or uuid.uuid4().hex
    if execution_ref:
        journey["execution_ref"] = execution_ref
        journey["execution_kind"] = execution_kind or "party_intent"
    if (target_room or "").strip():
        journey["target_room"] = target_room.strip()
    if (target_pose or "").strip():
        journey["target_pose"] = target_pose.strip()
    if exit_clip:
        # What to PLAY while the world waits, and the clip's REAL length (the
        # wait itself is ``started_at_s``) — the roster reads them off the
        # journey rather than resolving the rule a second time (and possibly
        # differently) per poll.
        journey["exit_clip"] = exit_clip
        journey["exit_s"] = round(exit_s, 3)
    # The motion second the route first enters the target's footprint
    # (decision 11): only the target's own footprint is asked (review R1 #13).
    from app.core.places import inside as places_inside
    from app.models.world import list_locations
    _locations = list_locations()
    journey["cross_motion_s"] = travel_orders.cross_time(
        journey, lambda x, z: places_inside(target_id, x, z, _locations=_locations))
    # Walking away ends a running pair interaction for BOTH participants —
    # unless the turn deciding the walk began before the pair did.
    from app.core.interaction_engine import end_interaction, stale_against_pair
    stale = stale_against_pair(character_name)
    if stale:
        return None, stale
    from app.models.character import _interrupt_prop_action
    _interrupt_prop_action(character_name, "journey")
    end_interaction(character_name, reason="journey")
    # A walk order this journey replaces must not write its target at its
    # flip (plan E3 decision 20).
    from app.core.motion_orders import cancel_for
    cancel_for(character_name, reason="journey")
    # Read AND write under the per-character profile lock (DATA-3): the save
    # writes the whole profile_json blob, so a stale read would revert what a
    # concurrent writer (an equip route, the seat assignment) just stored.
    # ``end_interaction`` runs BEFORE the lock on purpose — it writes both
    # partners' profiles itself; profile locks must follow their sorted order.
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        stored = profile.get("journey")
        profile["journey"] = journey
        profile["movement_target"] = target_id
        if not save_character_profile(character_name, profile):
            return None, "write_failed"
        # Published under the lock, after the save (review R3 K3, R4 K3):
        # the push waits for every lock (motion_orders.publish).
        # A failed publication must not fail the start: the journey is saved
        # and runs; the tick's net (decision 8a b) publishes its order again.
        try:
            travel_orders.publish_start(character_name, journey, profile=profile,
                                        start_location=current_id)
        except Exception:  # noqa: BLE001 — the saved journey stands
            logger.exception("travel order of %s not published at the start", character_name)
    if isinstance(stored, dict):
        # The replaced journey's order ends without a cancel: the new order
        # of the same actor has just replaced it (decision 8).
        travel_orders.dropped(character_name, stored, quiet=True, write_pos=False)

    st = journey_state(waypoints, journey["started_at_s"], timeutils.motion_time())
    try:
        from app.core.state_events import publish as _publish_state
        _publish_state("travel_started", character_name, target_id=target_id,
                       total_m=st["total_m"], eta_game=journey_eta(st).canonical())
    except Exception:
        pass
    from app.core import sync_topics
    sync_topics.travel_changed(character_name)
    logger.info("Journey started: %s -> %s (%.1f m, %d waypoints, %.2f m/s)",
                character_name, target_id, st["total_m"], len(waypoints), speed)
    return journey, ""


def _order_start(name: str, current_id: str,
                 current_loc: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``{room_id, level, y, pose_key}`` of a journey's start (plan E6
    decision 2): the stored room, its storey and floor (as
    ``motion_orders.start_of`` reads them) and the pose it leaves."""
    from app.core import motion_orders
    from app.models.character import get_character_current_room, get_effective_pose_key
    room_id = (get_character_current_room(name) or "") if current_id else ""
    level = motion_orders._room_level(current_loc or {}, room_id) if current_id else 0
    try:
        pose = get_effective_pose_key(name) or ""
    except Exception:  # noqa: BLE001
        pose = ""
    return {"room_id": room_id, "level": int(level),
            "y": round(motion_orders._level_floor_y(current_loc, current_id, level), 3),
            "pose_key": pose}


def _write_pure_point(name: str, journey: Dict[str, Any]) -> None:
    """Write a running journey's pure point (travel_orders, target rule) RAW,
    before a replacing journey reads where it starts (decision 8, review R3
    K5): no ``set_character_pos`` (it would derive the location over every
    place and run the cascade, party drag included, under party_membership).
    A point still in the stored location only moves the figure; any other
    one leaves location and room empty — a third place it crosses is derived
    on the next beat, as between two beats."""
    from app.core import travel_orders
    from app.core.places import inside as places_inside
    from app.models.character import (_clear_location_and_room, _write_character_pos,
                                      get_character_current_location)
    found = travel_orders._pure_point(journey, timeutils.motion_time())
    if found is None:
        return
    (x, z), _raw = found
    stored = (get_character_current_location(name) or "").strip()
    _write_character_pos(name, x, z)
    if stored and not places_inside(stored, x, z):
        _clear_location_and_room(name)


def cancel_journey(character_name: str, *, journey_id: Optional[str] = None,
                   execution_ref: Optional[str] = None,
                   execution_kind: Optional[str] = None, reason: str = "cancelled",
                   at: Optional[Sequence[float]] = None, snap: bool = False,
                   quiet: bool = False, write_pos: bool = True,
                   drop_now: bool = False) -> None:
    """Remove only the selected journey. All supplied selectors must match;
    an owned journey (a party trip intent) also records its result in
    ``last_journey_result`` (written for diagnosis; no core reader), so an
    owner may hold its own lock and cancel its exact journey safely. Without
    any selector it also ends a live walk order (``motion_orders.cancel_for``).

    The end of the journey's order (plan E6 decision 8) runs after the lock
    through ``travel_orders.dropped`` — except for ``reason="arrived"``, whose
    caller publishes the ``ended`` revision itself. ``at`` is the stand point
    (default: the journey's pure point, target rule applied), ``write_pos``
    whether this writes it (False: the caller writes, or a foreign writer
    places the figure right after — review R3 B1/W2), ``quiet`` no ``cancel``
    order (a replacer's order follows), ``drop_now`` out of the index at once
    instead of a tail (review R4 #2), ``snap`` the cancel's snap."""
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    if journey_id is None and execution_ref is None and execution_kind is None:
        # "Stop moving" without a selector also ends a walk order (plan E3
        # decision 20, the choke point of every movement write).
        from app.core.motion_orders import cancel_for
        cancel_for(character_name, reason=reason)
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        journey = profile.get("journey")
        if not isinstance(journey, dict):
            if journey_id is None and execution_ref is None and execution_kind is None:
                profile["movement_target"] = ""
                save_character_profile(character_name, profile)
            return
        for key, expected in (("journey_id", journey_id), ("execution_ref", execution_ref),
                              ("execution_kind", execution_kind)):
            actual = journey.get(key)
            if key == "execution_kind" and not actual and journey.get("execution_ref"):
                actual = "party_intent"
            if expected is not None and actual != expected:
                return
        profile.pop("journey", None)
        profile["movement_target"] = ""
        if _owned(journey):
            profile["last_journey_result"] = {
                "journey_id": journey.get("journey_id"), "execution_kind": journey.get("execution_kind"),
                "execution_ref": journey.get("execution_ref"),
                "status": "arrived" if reason == "arrived" else "cancelled", "reason": reason}
        if not save_character_profile(character_name, profile):
            return
    if reason != "arrived":
        from app.core import travel_orders
        travel_orders.dropped(character_name, journey, stand=at, snap=snap, quiet=quiet,
                              write_pos=write_pos, drop_now=drop_now)
    try:
        from app.core.state_events import publish as _publish_state
        _publish_state("travel_cancelled", character_name, reason=reason,
                       journey_id=journey.get("journey_id"))
    except Exception:
        pass
    from app.core import sync_topics
    sync_topics.travel_changed(character_name)
    logger.info("Journey cancelled: %s (%s)", character_name, reason)


# Arc-length step for walking a blocked journey back off the target, in metres.
_DOOR_STANDOFF_M = 0.5


def _point_back_along(pts: Sequence[Point], distance: float) -> Point:
    """The point ``distance`` metres back from the END of the polyline ``pts``.

    UNROUNDED — the caller decides when to snap, because rounding is what can
    push a point back onto a footprint boundary. Degenerate geometry is walked
    over, not divided by: zero-length segments are skipped (``segment_costs``
    legitimately produces them), a distance longer than the polyline ends at
    its first point.
    """
    remaining = distance
    for i in range(len(pts) - 1, 0, -1):
        start, end = pts[i - 1], pts[i]
        length = math.dist(start, end)
        if length <= 1e-9:
            continue
        if length >= remaining:
            frac = remaining / length
            return (end[0] + (start[0] - end[0]) * frac,
                    end[1] + (start[1] - end[1]) * frac)
        remaining -= length
    return pts[0]


def _standoff_point(waypoints: Sequence[Sequence[float]], fallback: Point,
                    target_id: str) -> Optional[Point]:
    """Where a REFUSED journey comes to rest — or None when there is no such
    point on the whole route.

    The route's goal is the target's OPENING, and that point lies ON the
    target's footprint (the footprint test is inclusive): a character parked
    there stands in the very location the rule just refused it, and the next
    ordinary position write derives exactly that and walks it in through the
    closed door.

    "One step back is outside" is FALSE, so nothing here is by construction —
    every candidate is VERIFIED. Two geometries put a fixed back-step inside
    the target: a final segment running collinear with a footprint wall (the
    nav grid's cell centre lines fall on the walls for common placements, so
    A* plus smoothing walks straight down one), and a route that legally cuts
    through the target's own footprint (the grid exempts it for its own
    route), which puts every approach from behind or beside it inside. So the
    walk continues backwards in ``_DOOR_STANDOFF_M`` steps until a point no
    longer DERIVES the target — measured the way the consumer measures it,
    with ``location_at_point`` over all locations. Landing inside a foreign
    third footprint on the way is accepted: that character really is standing
    in that place, and pretending otherwise would be the dishonest answer.

    Rounding is part of the test, not an afterthought: 94.997 snaps onto an
    inclusive boundary at 95.0, so a candidate is checked unrounded AND after
    the snap, and a snap that lands inside costs one more step back.

    None means not one point of the polyline lies outside the target (a route
    running entirely within its footprint — possible, see the exemption
    above). The caller owns that case; there is no honest "in front of the
    door" to report.
    """
    from app.core.world_geometry import location_at_point
    from app.models.world import list_locations

    pts: List[Point] = []
    for wp in waypoints or []:
        try:
            pts.append((float(wp[0]), float(wp[1])))
        except (TypeError, ValueError, IndexError):
            continue
    if not pts:
        pts = [(float(fallback[0]), float(fallback[1]))]
    locations = list_locations()

    def outside(point: Point) -> bool:
        at = location_at_point(point[0], point[1], locations)
        return ((at.get("id") or "") if at else "") != target_id

    total = sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
    distance = _DOOR_STANDOFF_M
    while distance <= total + 1e-9:
        raw = _point_back_along(pts, distance)
        if outside(raw):
            snapped = (round(raw[0], 2), round(raw[1], 2))
            if outside(snapped):
                return snapped
            # The snap pushed it back onto the footprint — one more step.
        distance += _DOOR_STANDOFF_M
    # The steps may not have reached the very first waypoint (the polyline is
    # rarely a multiple of the step); it is the last candidate there is.
    start = (round(pts[0][0], 2), round(pts[0][1], 2))
    return start if outside(start) else None


def _route_heading(waypoints: Sequence[Sequence[float]]) -> Optional[Point]:
    """The direction of the route's first segment with length, or None.

    The formation's fallback for a leader that has not walked yet (plan E6
    decision 10): the party lines up behind its first step."""
    for a, b in zip(waypoints, waypoints[1:]):
        try:
            dx, dz = float(b[0]) - float(a[0]), float(b[1]) - float(a[1])
        except (IndexError, TypeError, ValueError):
            continue
        if math.hypot(dx, dz) > 1e-9:
            return (dx, dz)
    return None


def _move_party_followers(leader: str, leader_location: str, prefix: Sequence[Sequence[float]],
                          pos: Point, *, heading: Optional[Point] = None, settle: bool = False,
                          locations: Optional[List[Dict[str, Any]]] = None,
                          free_only: bool = False) -> int:
    """Walk the leader's followers in a row behind them for this tick.

    Plan E6 decision 10: follower ``i`` (``party_engine.follower_order``) stands
    on ``travel_orders.slot_point(prefix, pos, i)`` — ``back`` metres back along
    the leader's walked route ``prefix + [pos]`` plus ``side`` along the left
    normal of the segment there (``motion_orders.formation_slot``), the same
    formula every client draws the formation with. ``heading`` is the route's
    first direction, for a leader that has not walked a metre yet.

    Followers are a pure function of the leader's walked route, so nothing has
    to be settled for them and a follower joining mid-journey simply appears
    in formation on the next tick. Their LOCATION change is not done here: the
    arrival's ``_drag_party_followers_to_location`` hook owns that, unchanged.

    The formation NEVER puts a follower somewhere the leader is not. The slot
    point derives its own location like every other position write, and a
    point behind the route is easily inside a shed the party merely walks
    past — which would run the whole location-change cascade (events, history,
    compliance, background renders) for a figure that is gone again on the
    next tick. When the slot point disagrees with the leader's own location,
    the formation yields and the follower stands on the leader's point: one
    deterministic answer, no shrink-until-it-fits search whose result would
    depend on the step size. At the ARRIVAL (``settle``, plan E7 Task 7, I2)
    one candidate comes in between: the slot mirrored to the front of the
    leader (``travel_orders.inward_slot_point``) — the party has just come in
    through the rim, so behind is outside and ahead is inside; only when that
    lies outside too does the follower take the leader's point.

    ``locations``: the caller's location snapshot — the travel tick already
    holds one, and loading the whole world a second time per travelling
    leader is what this avoids. Omitted, the snapshot is fetched here.

    ``settle`` is the ARRIVAL: the party has stopped, so the formation point
    becomes a PREFERENCE rather than the result — ``room_stand.stand_up``
    keeps a follower whose slot is free exactly where the formation put it and
    steps the one whose slot lies in a table beside it. Off while the party is
    walking: in flight a follower stands in no room at all, and the formation
    is the whole point of a marching column.

    ``free_only`` (plan E7 Task 7, decision 7; only ``party_trail`` sets it —
    the leader walks freely, the party is NOT on a journey): a follower that
    is busy keeps its own state and is skipped — one that holds a place
    (``place``), one with a live motion order of its own
    (``motion_orders.index_get``, neither ended nor a cancel) and one asleep.

    Returns the number of followers written (the journey callers ignore it).
    """
    from app.core.party_engine import follower_order
    from app.core.room_stand import stand_up
    from app.core.travel_orders import inward_slot_point, slot_point
    from app.core.world_geometry import location_at_point
    from app.models.character import (get_character_profile, is_character_sleeping,
                                      set_character_pos)
    from app.models.world import list_locations
    followers = follower_order(leader)
    if not followers:
        return 0
    if locations is None:
        locations = list_locations()
    walked = [(float(p[0]), float(p[1])) for p in prefix or []]
    written = 0
    for i, follower in enumerate(followers):
        try:
            if free_only and _busy_follower(follower, get_character_profile, is_character_sleeping):
                continue
            fx, fz = slot_point(walked, pos, i, heading=heading)
            fx, fz = round(fx, 2), round(fz, 2)
            at = location_at_point(fx, fz, locations)
            if ((at.get("id") or "") if at else "") != leader_location:
                fx = fz = None
                if settle:
                    ix, iz = inward_slot_point(walked, pos, i, heading=heading)
                    ix, iz = round(ix, 2), round(iz, 2)
                    at = location_at_point(ix, iz, locations)
                    if ((at.get("id") or "") if at else "") == leader_location:
                        fx, fz = ix, iz
                if fx is None:
                    fx, fz = round(pos[0], 2), round(pos[1], 2)
            # preserve_movement_target=True although a follower has nothing to
            # preserve: this IS a travel step, and the plain write would fire
            # the manual-teleport journey cancel on every single tick.
            set_character_pos(follower, fx, fz, preserve_movement_target=True)
            written += 1
            # Followers are settled in list order, so each one already counts
            # as the next one's neighbour — and the leader, settled before
            # this call, counts for all of them.
            if settle:
                stand_up(follower)
        except Exception as e:
            logger.debug("party follow failed for %s: %s", follower, e)
    return written


def _busy_follower(follower: str, get_profile, is_sleeping) -> bool:
    """A follower that keeps its own state behind a free leader
    (``_move_party_followers(free_only=True)``): it holds a place, carries a
    live motion order of its own, or sleeps."""
    from app.core import motion_orders
    order = motion_orders.index_get(follower)
    if order and order.get("kind") != "cancel" and order.get("status") != "ended":
        return True
    profile = get_profile(follower) or {}
    if profile.get("place"):
        return True
    return bool(is_sleeping(follower, profile=profile))


def _cancel_follower_journeys(leader: str,
                              travelling: Optional[Set[str]] = None) -> None:
    """Followers do not travel on their own account.

    A follower that joined WHILE travelling keeps its own journey, and the
    ticker would otherwise advance it beside the formation write (which of the
    two lands last depending on the character order) and, worse, keep walking
    it after the party has long arrived somewhere else. A character loses
    SetLocation when it joins a party, so it loses the journey with it — on
    every tick the leader is on the road AND on the tick it arrives.

    ``travelling``: the set of names that have a journey at all, as the tick
    already established it (``list_active_journeys``). A follower outside it
    provably has none, so it costs no profile load — which is the normal case
    and used to be a full load per follower per tick.
    """
    from app.core.party_engine import party_followers
    for follower in party_followers(leader):
        if not follower or follower == leader:
            continue
        if travelling is not None and follower not in travelling:
            continue
        if get_journey(follower) is not None:
            cancel_journey(follower)


def _leave_still_allowed(name: str) -> bool:
    """Leave re-check for a traveller that has not left its start location yet.

    Returns False after cancelling the journey and recording the denial — the
    old walk step wrote it to state_history too, so diary and recent-activity
    surface the aborted trip in the next thought turn.
    """
    try:
        from app.models.rules import check_leave
        ok, reason = check_leave(name)
    except Exception:
        return True
    if ok:
        return True
    cancel_journey(name)
    try:
        from app.models.character import (get_character_current_location,
                                          record_access_denied)
        from app.models.world import get_location_name
        cur = (get_character_current_location(name) or "").strip()
        record_access_denied(name, cur, get_location_name(cur) or cur,
                             reason, action="leave")
    except Exception:
        logger.debug("record_access_denied(travel-leave) failed", exc_info=True)
    logger.info("Journey blocked (leave rule): %s — %s", name, reason)
    return False


def _arrival_gate(name: str, target_id: str, target: Dict[str, Any],
                  entry_room: str) -> Tuple[bool, str]:
    """The two walls in front of a journey's target — ``(ok, reason)``.

    ``rules.check_access`` is the rule engine's own gate. ``accessible_when``
    is the field the world map greys a place out with, and NO rule row backs
    it: it is enforced only where a movement path asks for it, and that is
    FOUR places — ``POST /play/travel`` and ``POST /play/pos`` (the free
    walker) in ``routes/play.py``, the SetLocation skill, and this arrival.
    All four read ``worldmap_payload.conditions_pass``. This one is what makes the
    condition bite for every NPC and for every rule that flips while someone
    is already on the road.
    """
    from app.core.worldmap_payload import conditions_pass
    from app.models.rules import check_access

    ok, reason = check_access(name, target_id, room_id=entry_room)
    if not ok:
        return False, reason
    if not conditions_pass(target.get("accessible_when") or [], name,
                           target_id):
        from app.core.i18n import t
        from app.models.character import get_character_language
        return False, t("This place is not accessible to you.",
                        get_character_language(name) or "de")
    return True, ""


def _walked_prefix(journey: Dict[str, Any],
                   st: Dict[str, Any]) -> List[List[float]]:
    """The route as far as it has actually been WALKED, ending on ``st['pos']``.

    The standoff of a refused arrival must never teleport anyone FORWARD: an
    EARLY arrival (the derived crossing, see ``advance_all_journeys``) is
    refused in the middle of the route, and stepping back from the polyline's
    END would drop the character next to a door it has not reached yet.
    Waypoints 0..``seg`` are behind the walker, ``pos`` is where it stands.

    For a real arrival this reproduces the full polyline exactly (``seg`` is
    then the last segment and ``pos`` its end point), so both paths share one
    standoff computation.
    """
    waypoints = journey.get("waypoints") or []
    try:
        seg = int(st.get("seg") or 0)
    except (TypeError, ValueError):
        seg = 0
    prefix: List[List[float]] = []
    for wp in waypoints[:max(seg, 0) + 1]:
        try:
            prefix.append([float(wp[0]), float(wp[1])])
        except (TypeError, ValueError, IndexError):
            continue
    prefix.append([float(st["pos"][0]), float(st["pos"][1])])
    return prefix


def _at_goal(journey: Dict[str, Any], st: Dict[str, Any]) -> bool:
    """Is the settling point on the FINAL APPROACH to the journey's own goal?

    Measured as REMAINING ROUTE (``total_m − progress_m``) against
    ``_GOAL_WINDOW_S`` seconds of travel at the journey's own speed — not as
    the Euclidean distance to the last waypoint (E3 residual, decided in E4).

    The Euclidean radius was wrong for exactly the geometry the pathfinder
    produces most often: a final approach that runs COLLINEAR with the
    target's own wall. The footprint test is inclusive, so the route's last
    metres already lie IN the target, the ticker catches the crossing a few
    metres before the door — and a 0.5 m radius then called that "somewhere
    else entirely" and handed out the arrival room, although the traveller is
    walking to that very opening.

    The window was one tick's travel while the beat was a fixed 5 s. Since
    plan E6 Task 7 the ticker beats right after a journey's crossing and its
    arrival (``travel_orders.due_in_s``) and the fixed beat grew to 10 s, so
    the window is its own constant, unchanged at 5 s of walking — wide
    enough for a crossing caught late, no wider than before. Since movement
    runs in real time (2026-11-05) it does not depend on the game clock's
    factor:

        window_m = _GOAL_WINDOW_S (REAL seconds)
                 × speed_m_s (metres per REAL second)

    A frozen world walks nothing between two ticks, but the window keeps its
    size.

    False for an early derived crossing far from the end (the route legally
    cuts through the target's footprint on its way to a door facing away):
    that figure entered the building somewhere else, and claiming the door's
    room for it would be a lie.
    """
    if not (journey.get("waypoints") or []):
        return False
    try:
        speed = float(journey.get("speed_m_s") or 0.0)
        remaining = (float(st.get("total_m") or 0.0)
                     - float(st.get("progress_m") or 0.0))
    except (TypeError, ValueError):
        return False
    if speed <= 0:                      # a journey without a usable speed
        speed = DEFAULT_SPEED_M_S       # still walks at the default pace
    return remaining <= _GOAL_WINDOW_S * speed


def _requested_room(name: str, journey: Dict[str, Any], target_id: str,
                    target: Dict[str, Any], fallback: str) -> str:
    """The room a journey was ASKED to end in, or ``fallback``.

    ``journey['target_room']`` wins when it is still a room of the target and
    the character may enter it. A stale id falls back silently; a refused room
    falls back with an ``access_denied`` diary entry naming the room — the
    location itself is not refused by this (``_arrival_gate`` decides that).
    """
    wanted = (journey.get("target_room") or "").strip()
    if not wanted or wanted == fallback:
        return fallback
    room = next((r for r in (target.get("rooms") or [])
                 if isinstance(r, dict) and r.get("id") == wanted), None)
    if room is None:
        return fallback
    from app.models.rules import check_access
    ok, reason = check_access(name, target_id, room_id=wanted)
    if ok:
        return wanted
    from app.models.character import record_access_denied
    label = " / ".join(p for p in (target.get("name") or target_id,
                                   room.get("name") or "") if p)
    try:
        record_access_denied(name, target_id, label, reason)
    except Exception:
        logger.debug("record_access_denied(arrival room) failed",
                     exc_info=True)
    logger.info("Journey arrival: %s may not enter %s (%s) — arrival room "
                "%s instead", name, label, reason, fallback or "-")
    return fallback


def _settle_arrival(name: str, journey: Dict[str, Any],
                    st: Dict[str, Any]) -> None:
    """The journey reaches its target: entry gate, then the crossing.

    Called for BOTH ways into the target — the ordinary arrival at the last
    waypoint AND the early derived crossing the ticker catches in flight (see
    ``advance_all_journeys``). Everything that differs between the two is
    derived from ``st`` here: which room the arrival lands in (the opening's
    only when the walker really stands at that opening) and how far back the
    standoff of a refusal may step (only over the walked prefix).

    ``journey`` is the ticker's snapshot. An owned journey was re-verified by
    ``_execution_context``; an unowned one (every plain SetLocation journey) is
    re-read here, once per arrival: a replacement journey stored since the
    snapshot (a new SetLocation right after this one arrived) is not settled
    as this arrival and is not ended by it. The cancels below name the
    snapshot's ``journey_id`` for the same reason.
    """
    if not _owned(journey) and get_journey(name) != journey:
        logger.info("Journey arrival skipped: %s stores another journey now", name)
        return
    from app.core.boundary_entry import at_door, room_at_point
    from app.core.places import inside as places_inside
    from app.core.room_stand import stand_up
    from app.core.worldmap_payload import location_entry_geometry
    from app.models.character import (clear_pose_intent, get_movement_target,
                                      record_access_denied,
                                      save_character_current_location,
                                      save_character_current_room,
                                      set_character_pos)
    from app.models.world import get_location_by_id, get_location_name

    target_id = journey["target"]
    target = get_location_by_id(target_id) or {}
    # The arrival room: if the journey reached its goal and the journey's goal
    # point (last waypoint, produced by _arrival_point) lies at a level-0
    # outside door, arrive in that door's room; otherwise derive the room from
    # the arrival point (goal point when at_goal, else the caught position).
    at_goal = _at_goal(journey, st)
    geo = location_entry_geometry(target_id)
    wps = journey.get("waypoints") or []
    goal_pt = (float(wps[-1][0]), float(wps[-1][1])) if wps else st["pos"]
    entry_room = ""
    if at_goal:
        gx, gz = goal_pt
        for door in geo.get("doors") or []:
            if at_door(door, gx, gz):
                entry_room = str(door.get("room") or "")
                break
    if not entry_room:
        px, pz = goal_pt if at_goal else st["pos"]
        entry_room = room_at_point(geo, px, pz)
    # The room the character ASKED for outranks both — the door only says
    # where one comes in, not where one was going. It still has to pass its
    # own access check (a rule may have flipped on the road); refused, the
    # arrival lands where the rule above says and the refusal goes into the
    # diary, exactly like a refused room change on the spot.
    entry_room = _requested_room(name, journey, target_id, target,
                                 entry_room)

    ok, reason = _arrival_gate(name, target_id, target, entry_room)
    if ok:
        ok, reason = _validate_owned_arrival(name, journey, entry_room)
    if not ok:
        # Blocked at the door: the journey ends on the last point of its route
        # that does not lie in the refused location (see _standoff_point).
        # Cancel first, then write the position the ORDINARY way — the journey
        # is over, so this is no travel step any more, and letting the write
        # derive the location is the point: the standoff was verified against
        # the same reader, so it cannot walk anyone through the closed door.
        stand = _standoff_point(_walked_prefix(journey, st), st["pos"],
                                target_id)
        # The cancel order stands where this branch writes (plan E6 decision
        # 8); the writes below are this branch's own (write_pos=False).
        cancel_journey(name, journey_id=journey.get("journey_id"),
                       at=stand if stand is not None else st["pos"], write_pos=False)
        if stand is not None:
            set_character_pos(name, stand[0], stand[1])
        else:
            # Not ONE point of the route lies outside the target — the whole
            # polyline runs within its footprint (the nav grid exempts a
            # route's own start/target footprints, so this is reachable, not
            # theoretical). There is no honest "in front of the door" to
            # stand on, so this is the one place a RAW position write is
            # right: the figure keeps the door point it walked to, and
            # location + room are cleared explicitly — the refusal must never
            # be readable as an entry, and no deriving write may re-invent one.
            from app.models.character import (_clear_location_and_room,
                                              _write_character_pos)
            _write_character_pos(name, st["pos"][0], st["pos"][1])
            _clear_location_and_room(name)
        try:
            record_access_denied(name, target_id,
                                 get_location_name(target_id) or target_id,
                                 reason, action="enter")
        except Exception:
            logger.debug("record_access_denied(travel-enter) failed",
                         exc_info=True)
        try:
            from app.core.state_events import publish as _publish_state
            _publish_state("travel_blocked", name, target_id=target_id,
                           reason=reason)
        except Exception:
            pass
        from app.core import sync_topics
        if not get_journey(name):
            sync_topics.travel_changed(name)
        logger.info("Journey blocked at the door: %s -> %s (%s)",
                    name, target_id, reason)
        return

    # WHERE THE ARRIVAL LANDS: on the point the journey walked to — the
    # doorstep — and not on the location's centre. `sync_pos=True` drags the
    # position to the centre because a TELEPORT has no point of its own; a
    # journey has one, and it is the point this very tick's gate was checked
    # against. It has to be there BEFORE the crossing, because everything
    # after it measures from the character's position: the standing point of
    # the arrival room is chosen nearest to where the figure came in
    # (`room_stand`, T4), and from the centre that reads as "walks to the
    # middle of the room".
    #
    # The raw write is right here and nowhere else: the location is written in
    # the very next line, so a deriving write would run the crossing cascade
    # twice. And it only happens when the point really DOES derive the target
    # (the same reader the gate used) — otherwise position and location would
    # disagree, and the centre stays the honest answer.
    ax, az = float(st["pos"][0]), float(st["pos"][1])
    keep_point = places_inside(target_id, ax, az)
    if keep_point:
        from app.models.character import _write_character_pos
        _write_character_pos(name, ax, az)
    # The crossing. _preserve_movement_target=True marks it as a PROGRAMMED
    # step: the setter clears target + journey precisely because the new
    # location IS the target, and drags the party followers along on the way.
    save_character_current_location(name, target_id,
                                    _preserve_movement_target=True,
                                    sync_pos=not keep_point)
    # Write the room explicitly: the opening may route somewhere other than
    # the arrival room the location write picks by itself, and only an
    # explicit write clears the room the character came from.
    save_character_current_room(name, entry_room)
    # …and STAND somewhere free in it. The two writes above each place the
    # character themselves, but only when what they write actually changes:
    # `sync_pos=False` skips the location write's own placement (the point is
    # ours), and an arrival room that equals the one the location write picked
    # is no room CHANGE. This is the arrival, so it asks outright — and a
    # second ask costs nothing, because a point that is already free is
    # returned unchanged (`room_stand.pick_stand`).
    stand_up(name)
    # The one case the setter cannot clear: the character ALREADY stood in the
    # target (an editor moved the location onto it mid-journey), so nothing
    # changed and the clearing branch never ran — without this the arrival
    # would be re-settled on every single tick, forever.
    if get_movement_target(name):
        cancel_journey(name, journey_id=journey.get("journey_id"), reason="arrived")
    # The journey's order ends with its revision "ended" (plan E6 decision 8):
    # every client blends into the row's rest placement written above.
    from app.core import travel_orders
    travel_orders.ended(name, journey)
    # The arrival formation (plan E6 decision 10): the location write above
    # dragged every follower into the target and put them on its centre. Each
    # follower gets the same slot formula on the whole route without its end
    # point, ending on the leader's stand point. A slot that falls outside the
    # target location puts the follower on the leader's point instead (rule
    # [P2]) — a journey that ends at an entry point on the target's rim
    # usually has its slots 1.2 m back OUTSIDE. The settle below spreads them
    # again: room_stand.stand_up moves each follower to free_stand_point, at
    # least MATE_CLEAR_M 0.70 m from the leader and from each other, whenever
    # the room has a hull. Followers stay stacked on the leader's point only in
    # a room without geometry (ruling of the E6 final review; an inward slot at
    # the rim is an E7 follow-up).
    try:
        from app.models.character import get_character_pos
        pos = get_character_pos(name)
        waypoints = journey.get("waypoints") or []
        if pos is not None and len(waypoints) >= 2:
            _move_party_followers(name, target_id, waypoints[:-1],
                                  (float(pos["x"]), float(pos["z"])),
                                  heading=_route_heading(waypoints), settle=True)
    except Exception:
        logger.debug("party arrival formation failed for %s", name,
                     exc_info=True)
    try:
        clear_pose_intent(name, arriving=True)   # D6: arrival = location change
    except Exception:
        logger.debug("clear pose on arrival failed for %s", name, exc_info=True)
    # …and the pose the character set off to strike there, if any. A
    # two-person pose has no partner at the door and is simply dropped (same
    # rule as SetLocation's own arrival pose).
    target_pose = (journey.get("target_pose") or "").strip()
    if target_pose:
        from app.core.pose_catalog import PairPoseWithoutPartner
        from app.models.character import set_pose_intent
        try:
            set_pose_intent(name, target_pose, arriving=True)
        except PairPoseWithoutPartner:
            logger.info("Journey arrival [%s]: pose '%s' needs a partner — "
                        "not set", name, target_pose)
        except Exception:
            logger.debug("arrival pose failed for %s", name, exc_info=True)
    # Roll-on-entry, exactly like the avatar step: arriving somewhere is what
    # rolls for an event ("wolves block the path"). The v1 asymmetry (the step
    # rolled, the journey did not) is resolved in favour of the step.
    try:
        from app.core.random_events import try_roll_on_entry
        try_roll_on_entry(name, target_id, target)
    except Exception:
        logger.debug("try_roll_on_entry failed for %s", name, exc_info=True)
    # check_discover_rules is deliberately NOT called HERE: arriving already
    # discovers the target (``save_character_current_location``), and the
    # sight pass at the end of every tick (``_note_positions``) has long
    # revealed everything else within range. The rule's own roll belongs to
    # the thought turn, where its CONDITION is evaluated against a character
    # that is about to think. (Its message has no reader anywhere today — the
    # agent loop discards the return value; wiring it up as a perception
    # payload is an open follow-up.)
    try:
        from app.core.agent_loop import get_agent_loop
        get_agent_loop().bump(name)    # think at the destination
    except Exception:
        pass
    logger.info("Journey arrived: %s @ %s (room %s)", name, target_id,
                entry_room)


def advance_all_journeys() -> None:
    """Apply elapsed motion time to every active journey: write the in-flight
    position, keep the party together, settle arrivals.

    Called by the TravelTicker; each call is cheap when no one travels.

    The in-flight write goes through ``set_character_pos(...,
    preserve_movement_target=True)``: the point DERIVES the location (walking
    over open terrain with an empty ``current_location`` is the normal state
    of a journey, not an error), and only the preserving variant survives the
    moment that derived location changes — the plain write would pop
    ``movement_target`` and the journey with it.

    **An in-flight point may never derive the journey's own TARGET.** The nav
    grid exempts the target's footprint for the target's own route, so a route
    to an opening that faces away legally crosses the building — and the first
    tick inside it would otherwise write the target as an ordinary derived
    location: entry cascade without the access gate, the ground room instead
    of the opening's, and the journey silently cleared halfway (the setter
    clears target + journey exactly when the new location IS the target).
    Such a tick is therefore treated as an EARLY ARRIVAL and settled through
    the same gate as the ordinary one — the crossing happens at most one tick
    late and never ungated. The check is skipped when the character already
    STANDS in the target: nothing is crossed then, and the write changes no
    location.

    The tick ALSO carries what a POSITION IMPLIES: after the positions are
    written, ``_note_positions`` reveals what everybody now stands close enough
    to (discovery by sight, E6) and records the ground they stand on in the
    exploration memory (2026-08-16). It runs as a second pass over the same
    character list and the same location snapshot — after, so a traveller sees
    what THIS tick walked it past, not what the last one did. That pass is
    deliberately NOT narrowed to the travellers: a teleport, an admin move or
    a scheduler jump puts someone beside a hut just as a road does, and this
    is the one loop that sees all of them.

    WHO travels is answered by ONE query (``list_active_journeys``), not by a
    full profile load per character: the answer is almost always "nobody", and
    a profile load costs two SELECTs, a template deepcopy and the soul files.
    The hits carry their own ``journey``/``movement_target``/
    ``current_location``, so the loop below hands them on instead of reading
    them again.
    """
    from app.core.world_geometry import location_at_point
    from app.models.character import (list_active_journeys,
                                      list_available_characters,
                                      set_character_pos)
    from app.models.world import list_locations
    # The tick's net (plan E6 decision 8a): the publication counter BEFORE the
    # query — an order published while the tick runs is newer than seq0 and
    # not judged against this snapshot — and every journey get_journey
    # accepts, read before the owner check.
    from app.core import motion_orders, travel_orders
    global _SERVED
    seq0 = motion_orders.current_seq()
    # The orders this pass judges, read before the query like seq0: one
    # published later is not served by it (review I1).
    seen_ids = travel_orders.live_ids()
    try:
        # ONE snapshot per tick, shared by both passes — the locations do not
        # move while the ticker walks, and the discovery pass needs it every
        # tick anyway, so there is nothing left to be lazy about.
        locations: List[Dict[str, Any]] = list_locations()
        names = list_available_characters()
        active = list_active_journeys()
    finally:
        # Recorded even when a read raises (final review M2): an unrecorded
        # pass left every due time due, and the ticker looped at its minimum
        # delay with a traceback per pass until the read worked again. The
        # regular beat retries a due arrival instead.
        now_s = timeutils.motion_time()
        _SERVED = (now_s, seen_ids)
    stored: Dict[str, Dict[str, Any]] = {}
    active_names = {a["name"] for a in active}
    roster = set(names)
    for entry in active:
        name = entry["name"]
        if name not in roster:
            continue
        try:
            # get_journey reads exactly these two keys — the query already
            # produced them, so this is the profile it would have loaded.
            j = get_journey(name, profile={
                "journey": entry["journey"],
                "movement_target": entry["movement_target"],
            })
            if not j:
                continue
            stored[name] = j
            with _execution_context(name, j) as allowed:
                if not allowed:
                    continue
                st = journey_state(j["waypoints"], j["started_at_s"], now_s)
                target_id = j["target"]
                current_id = (entry["current_location"] or "").strip()
                # Leave rules apply only while still standing in a footprint,
                # never strand a walker after leaving the departure location.
                if current_id and current_id != target_id \
                        and not _leave_still_allowed(name):
                    continue
                _cancel_follower_journeys(name, active_names)
                if not st["arrived"]:
                    if current_id != target_id:
                        at = location_at_point(st["pos"][0], st["pos"][1], locations)
                        if ((at.get("id") or "") if at else "") == target_id:
                            _settle_arrival(name, j, st)
                            continue
                    written = set_character_pos(name, st["pos"][0], st["pos"][1],
                                                preserve_movement_target=True)
                    _move_party_followers(
                        name, (written.get("location_id") or "").strip(),
                        _walked_prefix(j, st)[:-1], st["pos"],
                        heading=_route_heading(j["waypoints"]), locations=locations)
                    continue
                _settle_arrival(name, j, st)
        except Exception as e:
            logger.warning("advance journey failed for %s: %s", name, e)
            if isinstance(entry.get("journey"), dict) and _owned(entry["journey"]):
                failed = entry["journey"]
                cancel_journey(name, journey_id=failed.get("journey_id"),
                               execution_kind=failed.get("execution_kind"),
                               execution_ref=failed.get("execution_ref"),
                               reason="execution_owner_error")
    try:
        travel_orders.reconcile(stored, seq0, now_s)
    except Exception:  # noqa: BLE001 — the net must not stop the tick
        logger.exception("travel order reconcile failed")
    _note_positions(names, locations)


def _note_positions(names: List[str],
                    locations: List[Dict[str, Any]]) -> None:
    """What everybody's CURRENT point implies — the two additive records.

    1. DISCOVERY BY SIGHT (E6, ``core/discovery.py``): a place within sight
       range becomes known.
    2. The EXPLORATION MEMORY (2026-08-16, ``core/exploration.py``): the 3×3
       block of 64 m cells around the point is recorded as explored, so the
       overview veil spares walked ground. Marked for EVERY character, not only
       for the avatar — today's NPC is tomorrow's taken-over avatar, and the
       memory is per character either way. It is nearly free: a character that
       has not left its cell since the last tick costs no query at all.

    EVERY character with a point, not only the travellers: a scheduler jump, a
    teleport spell or an admin move puts someone beside a hut just as a road
    does, and the ticker is the one loop that sees all of them. Someone
    without a point (off-map) is not near anything and is skipped.

    Cheap by construction rather than by a special case: the location snapshot
    is the tick's, the POSITIONS are ONE bulk read for the whole cast
    (``list_character_positions`` — a SELECT per character per 10 s inside the
    event loop is what this loop used to cost), and ``discover_in_range`` drops
    the already-known ids BEFORE any distance is measured, so a character that
    knows its whole neighbourhood costs one blob read per tick and writes
    nothing.

    That known-locations blob is deliberately NOT bundled into a second bulk
    SELECT: it is served by ``get_character_config``, which falls back to a
    JSON file and may auto-CREATE (and write) a config for a character whose
    DB row is empty. A bulk ``SELECT config_json`` would answer differently for
    exactly the rows those branches exist for — that is a semantic change, not
    a read optimisation.

    ``names`` stays the roster: the position table can outlive a deleted
    character, and only the roster says who is still playable.
    """
    from app.core.discovery import discover_in_range
    from app.core.exploration import mark_explored
    from app.models.character import list_character_positions
    points = {p["name"]: p for p in list_character_positions()}
    for name in names:
        pos = points.get(name)
        if pos is None:
            continue
        try:
            discover_in_range(name, pos["x"], pos["z"], locations=locations)
        except Exception as e:
            logger.debug("sight discovery failed for %s: %s", name, e)
        mark_explored(name, pos["x"], pos["z"])


class TravelTicker:
    """Background loop that settles journeys every few seconds.

    Runs independently of the AgentLoop: positions must advance even while
    every character is idle or the loop is paused. A frozen world needs no
    special casing — the motion clock stands still, so journey_state simply
    stops moving."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None

    def wake(self) -> None:
        """Thread-safe: re-plan the next beat now (a short approach started)."""
        loop, event = self._loop, self._wake
        if loop is not None and event is not None and not loop.is_closed():
            loop.call_soon_threadsafe(event.set)

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._loop = asyncio.get_running_loop()
            self._wake = asyncio.Event()
            self._task = asyncio.create_task(self._run(), name="travel-ticker")
            logger.info("TravelTicker started (%.0fs interval)", _TICK_SECONDS)

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
            logger.info("TravelTicker stopped")

    async def _run(self) -> None:
        # BOTH halves run in a worker thread. They are plain synchronous work
        # — SQLite reads and writes per travelling character, sight discovery
        # and `mark_explored`, and discovery reads the ground, which may raster
        # a cold height tile (~80 ms each). On the loop that was a stall of the
        # whole server every few seconds; in a thread it delays nothing but the
        # next tick.
        while True:
            try:
                await asyncio.to_thread(advance_all_journeys)
            except Exception:
                logger.exception("travel tick failed")
            try:
                # The same beat binds the free pairs whose approach order
                # reached its flip (plan E5 decision 5) and ends the ones that
                # expired. Nothing ENDS a running pair here: an interaction
                # has no clock end, only signals (E4).
                from app.core.pair_orders import settle_due
                await asyncio.to_thread(settle_due)
            except Exception:
                logger.exception("interaction settle failed")
            try:
                # An entry clip or a phase that has run out moves its run on
                # now; the world-admin tick would take up to a minute.
                await asyncio.to_thread(_advance_due_prop_actions)
            except Exception:
                logger.exception("prop action advance failed")
            try:
                # A walk order whose flip has come writes its target once
                # (plan E3 Task 9).
                from app.core import motion_orders
                await asyncio.to_thread(motion_orders.settle_due)
            except Exception:
                logger.exception("walk order settle failed")
            try:
                # The motion orders' liveness stamp (plan E3 decision 7b): a
                # restart shifts every order by the downtime after it.
                from app.core import motion_orders
                await asyncio.to_thread(motion_orders.heartbeat)
            except Exception:
                logger.exception("motion order heartbeat failed")
            try:
                delay = await asyncio.to_thread(_next_beat_s)
            except Exception:
                logger.exception("travel tick planning failed")
                delay = _TICK_SECONDS
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()


#: Earliest re-check after a due step; one tick may land a hair early.
_MIN_BEAT_S = 0.1


def _count_ticker(key: str) -> None:
    """Count one client-execution ticker event (hot-path line
    ``client_exec_ticker``); a counter never breaks the tick."""
    try:
        from app.core import hot_path_stats
        hot_path_stats.count("client_exec_ticker", key)
    except Exception:  # noqa: BLE001 — a counter, never a failure
        pass


def _next_beat_s() -> float:
    """Real seconds until the next beat: the fixed tick, or sooner when a
    furniture run's next timed step comes first (``prop_action_engine.due_in_s``:
    an NPC's eta, the entry's flip, the deadline, a combined phase end, a
    gauge beat), a walk order flips, a pair approach flips or runs out
    (``pair_orders.due_in_s``), a pose scene ends after its finale or an
    overland journey crosses into its target or arrives
    (``travel_orders.due_in_s``, each due time until a pass has run at or
    after it, ``_SERVED``). While a live walk, pair or run order exists
    (``motion_orders._live_count``, travel not counted) the beat is at most
    ``motion_orders.HEARTBEAT_S``, so the liveness stamp a restart shifts by
    never falls behind (review R3 W3).
    """
    _count_ticker("beat")
    if timeutils.motion_rate() <= 0:
        return _TICK_SECONDS
    soonest = _TICK_SECONDS
    engine = _prop_action_engine()
    due = engine.due_in_s(game_time()) if engine is not None else None
    if due is not None:
        soonest = min(soonest, max(0.0, due) + _MIN_BEAT_S)
    from app.core.motion_orders import walk_due_in_s
    walk = walk_due_in_s()
    if walk is not None:
        # A walk order's flip (plan E3 Task 9): its one write is seconds away.
        soonest = min(soonest, max(0.0, walk) + _MIN_BEAT_S)
    from app.core.pair_orders import due_in_s as pair_due_in_s
    pair = pair_due_in_s()
    if pair is not None:
        # A free pair's approach binds at its flip (plan E5 decision 5).
        soonest = min(soonest, max(0.0, pair) + _MIN_BEAT_S)
    from app.core.pose_scene import next_end_in_s
    end = next_end_in_s()
    if end is not None:
        # A scene that ends after its finale (pose_scene.end_after_finale).
        soonest = min(soonest, max(0.0, end) + _MIN_BEAT_S)
    from app.core import travel_orders
    served = _SERVED
    travel = travel_orders.due_in_s(served_s=served[0] if served else None,
                                    served_ids=served[1] if served else ())
    if travel is not None:
        # A journey's crossing into its target or its arrival (plan E6 Task 7).
        soonest = min(soonest, max(0.0, travel) + _MIN_BEAT_S)
    from app.core import motion_orders
    if motion_orders._live_count() > 0:
        # The heartbeat cadence (decision 7b) while orders a restart shifts live.
        soonest = min(soonest, motion_orders.HEARTBEAT_S)
    return max(_MIN_BEAT_S, soonest)


def _prop_action_engine():
    """The prop-action engine when it is loaded — opt-in like the periodic
    job (periodic_jobs._sub_prop_action_runs); never imported from here."""
    import sys
    return sys.modules.get("app.core.prop_action_engine")


def _advance_due_prop_actions() -> None:
    """Run the prop-action clock once a timed step of a run is due, then the
    scene layer's due step (``pose_scene.advance(due_only=True)``: the gauge
    beat of a free scene, a pending end after a finale)."""
    from app.core import pose_scene
    engine = _prop_action_engine()
    now = game_time()
    if engine is not None:
        due = engine.due_in_s(now)
        if due is not None and due <= 0:
            engine.advance(now, due_only=True)
    pose_scene.advance(now, due_only=True)


_ticker: TravelTicker | None = None


def get_travel_ticker() -> TravelTicker:
    global _ticker
    if _ticker is None:
        _ticker = TravelTicker()
    return _ticker
