"""Travel orders: the ``travel`` motion order of an overland journey (plan E6).

A journey (``travel_engine.start_journey``) is the truth; its order is a pure
view of it (plan E6 decision 2): ``order_of`` builds the same order from the
same stored journey every time, so a boot reproduces it without a stored copy.
This module holds the pure parts (Task 1): the order of a journey, the motion
second at which the route first enters the target's footprint and the place of
a party follower behind its leader. Publication, end and cancellation follow in
later tasks of the plan.

Since Task 2 it also publishes: every journey carries its order from the start
(:func:`publish_start`, under the profile lock of ``start_journey``), ends it
with a revision ``ended`` on the arrival (:func:`ended`) and with a ``cancel``
order on every other end (:func:`dropped`, the one exit every remover of a
journey takes); :func:`reconcile` is the tick's net in both directions (plan
E6 decision 8a) and :func:`boot` publishes every stored journey at server
start, back-filling the order fields of a journey from before E6 (decision
13). :func:`pure_pos` is the point a journey stands on right now, the target
rule applied (decision 8).
"""
from __future__ import annotations

import math
import copy
import logging
import threading
import uuid
from typing import Callable, Iterable, Optional, Sequence

from app.core import motion_orders as mo

logger = logging.getLogger(__name__)

# Sampling step of ``cross_time`` along the route, in metres, and the width the
# bisection narrows the crossing down to (plan E6 decision 11).
CROSS_SAMPLE_M = 1.0
CROSS_BISECT_M = 0.01

# The rest pose a traveller holds at the end of its order.
REST_POSE = "standing"

# A stored journey whose order is not live in the index is published again by
# the tick (decision 8a b) only once this many motion seconds have passed since
# it was issued: a ``publish_start`` still to come is not taken for a missed one.
RECONCILE_GRACE_S = 2.0

#: journey ids the tick has already warned about (a live order of another
#: kind over a stored journey): one warning per journey, not one per beat.
_WARNED: set = set()
_WARNED_LOCK = threading.Lock()


def _issued_s(journey: dict) -> float:
    """The motion second the journey was decided: ``issued_motion_s``, for a
    journey from before E6 ``started_at_s - exit_s`` (without ``exit_s`` the
    start itself)."""
    issued = journey.get("issued_motion_s")
    if issued is not None:
        return float(issued)
    return float(journey["started_at_s"]) - float(journey.get("exit_s") or 0.0)


def order_of(name: str, journey: dict, *, height_cm: float) -> dict:
    """The ``travel`` order of ``name``'s stored ``journey`` (plan E6 decision 3),
    a pure function of the journey (decision 2).

    ``order_id`` is the journey's own (never the journey id, which only the
    avatar learns). Issued at ``issued_motion_s`` (:func:`_issued_s`);
    ``eta = flip = started_at_s + t_cum[-1]``; the deadline is
    :func:`motion_orders.deadline` (informative, the ticker decides the
    arrival). One actor, role ``actor``, that reports no arrival (decision 9),
    starting at the first waypoint with ``y``, ``room_id`` and ``level`` from
    ``journey["order_start"]``; its sequence is ``exit`` (only with an
    ``exit_clip``: the pose kind of ``order_start["pose_key"]`` when the start
    recorded the pose it left, ``nominal_s = exit_s``), ``walk``, ``loop`` in
    the rest pose. ``target`` = the target location, the asked-for room (or
    ""), level 0; ``hint_route`` stays empty because the ``travel`` block
    carries the route: ``started_at_s``, the stored waypoints exactly (a
    zero-time seat leg included) and ``cross_motion_s``."""
    from app.core.pose_catalog import group_of

    waypoints = [[float(v) for v in wp[:3]] for wp in journey.get("waypoints") or []]
    if len(waypoints) < 2:
        raise ValueError(f"journey of {name!r} has no route")
    order_id = journey.get("order_id")
    if not order_id:
        raise ValueError(f"journey of {name!r} carries no order_id")
    started = float(journey["started_at_s"])
    issued = _issued_s(journey)
    eta = started + waypoints[-1][2]
    origin = journey.get("order_start") or {}
    first = waypoints[0]
    start = {"x": first[0], "y": float(origin.get("y") or 0.0), "z": first[1], "yaw": None,
             "room_id": str(origin.get("room_id") or ""), "level": int(origin.get("level") or 0)}
    sequence = []
    exit_s = float(journey.get("exit_s") or 0.0)
    if journey.get("exit_clip") and exit_s > 0:
        held = str(origin.get("pose_key") or "")
        sequence.append(mo.step("exit", group_of(held) if held else "", held, exit_s))
    sequence.append(mo.step("walk"))
    sequence.append(mo.step("loop", group_of(REST_POSE), REST_POSE))
    actor = mo.actor_row(name, "actor", "", height_cm, start, sequence=sequence,
                         reports_arrival=False)
    return mo.new_order(
        "travel", issued_s=issued, eta_s=eta, flip_s=eta, deadline_s=mo.deadline(issued, eta),
        actors=[actor], speed_m_s=float(journey.get("speed_m_s") or 0.0),
        gait=str(journey.get("gait") or "walk"), status="approaching",
        target={"location_id": str(journey.get("target") or ""),
                "room_id": str(journey.get("target_room") or ""), "level": 0},
        hint_route=[], order_id=str(order_id),
        travel={"started_at_s": started, "waypoints": waypoints,
                "cross_motion_s": journey.get("cross_motion_s")})


def _route(journey: dict) -> list[tuple[float, float, float]]:
    pts = []
    for wp in journey.get("waypoints") or []:
        try:
            pts.append((float(wp[0]), float(wp[1]), float(wp[2])))
        except (TypeError, ValueError, IndexError):
            continue
    return pts


def cross_time(journey: dict, inside: Callable[[float, float], bool]) -> Optional[float]:
    """The first motion second at which the journey's route enters the
    target's footprint (plan E6 decision 11), or None when only its end point
    touches it.

    ``inside(x, z)`` is the footprint test of the target (injected: the caller
    passes ``places_inside(target, ...)``, a smoke a plain predicate). The route
    is sampled every ``CROSS_SAMPLE_M`` metres of arc length plus at every
    waypoint, the last waypoint excluded; between the last sample outside and
    the first one inside, a bisection on the arc length narrows the edge down
    to ``CROSS_BISECT_M`` and keeps the INSIDE end. Its time is interpolated
    over ``t_cum`` (the earliest one at a corner); a first sample already
    inside answers the start of the route. Rounded to 3 decimals."""
    pts = _route(journey)
    if len(pts) < 2:
        return None
    segs = []                     # (cum start, length, a, b) of every segment with length
    cum = 0.0
    for a, b in zip(pts, pts[1:]):
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length > 1e-9:
            segs.append((cum, length, a, b))
            cum += length
    total = cum
    if total <= 0.0:
        return None

    def at(s: float, k: int) -> tuple[tuple[float, float, float], int]:
        # The point at arc length s, scanning on from segment k (a cursor that
        # only moves forward: the samples rise, and the bisection stays at or
        # after the last sample outside — final review M3, O(samples +
        # segments) instead of O(samples x segments)). The first segment
        # whose end is at or beyond s holds it, past the route the last point.
        while k < len(segs) - 1 and s > segs[k][0] + segs[k][1]:
            k += 1
        c0, length, a, b = segs[k]
        if s > c0 + length:
            return b, k
        f = max(0.0, (s - c0) / length)
        return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f,
                a[2] + (b[2] - a[2]) * f), k

    samples = {k * CROSS_SAMPLE_M for k in range(int(math.ceil(total / CROSS_SAMPLE_M)) + 1)}
    samples.update(c0 for c0, _l, _a, _b in segs)
    started = float(journey["started_at_s"])
    prev = None
    prev_k = cursor = 0
    for s in sorted(v for v in samples if v < total - 1e-9):
        (x, z, t), cursor = at(s, cursor)
        if inside(x, z):
            if prev is None:
                return round(started + t, 3)
            lo, hi = prev, s
            while hi - lo > CROSS_BISECT_M:
                mid = (lo + hi) / 2.0
                (mx, mz, _mt), _k = at(mid, prev_k)
                if inside(mx, mz):
                    hi = mid
                else:
                    lo = mid
            return round(started + at(hi, prev_k)[0][2], 3)
        prev, prev_k = s, cursor
    return None


def slot_point(prefix: Iterable[Sequence[float]], pos: Sequence[float], i: int, *,
               heading: Optional[Sequence[float]] = None) -> tuple[float, float]:
    """The place of the ``i``-th party follower (plan E6 decision 10).

    ``prefix`` is the leader's walked route as ``(x, z)`` points, ``pos`` where
    the leader stands. With ``(back, side) = motion_orders.formation_slot(i)``,
    the place is the point ``back`` metres back along ``prefix + [pos]`` from
    its end (zero-length segments skipped) plus ``side`` times the left
    normal ``(-dz, dx) / |d|`` of the segment it lies on. A walked line
    shorter than ``back`` continues straight behind its first point, along
    its first segment with length, else along ``heading`` (the direction of
    the route's first segment, for a leader that has not walked yet), else
    along +x. Rounded to 3 decimals."""
    pts = [(float(p[0]), float(p[1])) for p in prefix or []]
    pts.append((float(pos[0]), float(pos[1])))
    back, side = mo.formation_slot(i)
    remaining = back
    point = None
    d = None
    for k in range(len(pts) - 1, 0, -1):
        a, b = pts[k - 1], pts[k]
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length <= 1e-9:
            continue
        d = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        if length >= remaining:
            point = (b[0] - d[0] * remaining, b[1] - d[1] * remaining)
            break
        remaining -= length
    if point is None:
        u = None
        for a, b in zip(pts, pts[1:]):
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            if length > 1e-9:
                u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
                break
        if u is None and heading is not None:
            hx, hz = float(heading[0]), float(heading[1])
            norm = math.hypot(hx, hz)
            if norm > 1e-9:
                u = (hx / norm, hz / norm)
        if u is None:
            u = (1.0, 0.0)
        d = u
        point = (pts[0][0] - u[0] * remaining, pts[0][1] - u[1] * remaining)
    nx, nz = -d[1], d[0]
    return (round(point[0] + side * nx, 3), round(point[1] + side * nz, 3))


def inward_slot_point(prefix: Iterable[Sequence[float]], pos: Sequence[float], i: int, *,
                      heading: Optional[Sequence[float]] = None) -> tuple[float, float]:
    """The place of the ``i``-th party follower mirrored to the FRONT of the
    leader (plan E7 Task 7, I2): where an arriving follower stands when its
    :func:`slot_point` behind the leader lies outside the leader's location —
    the party has just come in through the rim, so "behind" is outside and
    "ahead" is inside.

    ``pos + back * d + side * n`` with ``(back, side) =
    motion_orders.formation_slot(i)``, ``d`` the direction of the LAST segment
    with length of ``prefix + [pos]`` (zero-length segments skipped), else the
    normalised ``heading``, else +x, and ``n = (-d_z, d_x)`` — the same left
    normal as :func:`slot_point`. Rounded to 3 decimals."""
    pts = [(float(p[0]), float(p[1])) for p in prefix or []]
    pts.append((float(pos[0]), float(pos[1])))
    back, side = mo.formation_slot(i)
    d = None
    for k in range(len(pts) - 1, 0, -1):
        a, b = pts[k - 1], pts[k]
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length > 1e-9:
            d = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
            break
    if d is None and heading is not None:
        hx, hz = float(heading[0]), float(heading[1])
        norm = math.hypot(hx, hz)
        if norm > 1e-9:
            d = (hx / norm, hz / norm)
    if d is None:
        d = (1.0, 0.0)
    nx, nz = -d[1], d[0]
    px, pz = pts[-1]
    return (round(px + back * d[0] + side * nx, 3), round(pz + back * d[1] + side * nz, 3))


# ---------------------------------------------------------------------------
# Publication, end and cancellation (plan E6 Task 2, decisions 8, 8a and 13)
# ---------------------------------------------------------------------------

def new_order_id() -> str:
    """A fresh order id (decision 2: random, never the journey id)."""
    return f"ord-{uuid.uuid4().hex[:16]}"


def _geometry_ok(journey: dict) -> bool:
    """The journey has a route to stand on: waypoints and a numeric start
    (review R2 N10). Without it there is no pure point at all."""
    started = journey.get("started_at_s")
    return bool(journey.get("waypoints")) and isinstance(started, (int, float)) \
        and not isinstance(started, bool)


def _pure_point(journey: dict, now_s: float):
    """``((x, z), raw)`` of a journey at motion second ``now_s``, or None
    without a usable route.

    The point is ``journey_state(now).pos`` (2 decimals, like
    ``set_character_pos``) — unless it lies in the footprint of the journey's
    own target (``places.inside``): a write there would derive the target and
    run its entry cascade without the arrival gate, so the point is the
    standoff ``_standoff_point(_walked_prefix(journey, st), pos, target)``
    (decision 8, review R1 #4). When not one point of the walked route lies
    outside the target, the pure point stays and ``raw`` is True: it may
    only be written raw, with location and room cleared."""
    from app.core import travel_engine as travel
    from app.core.places import inside as places_inside
    if not isinstance(journey, dict) or not _geometry_ok(journey):
        return None
    st = travel.journey_state(journey["waypoints"], journey["started_at_s"], now_s)
    pos = (round(float(st["pos"][0]), 2), round(float(st["pos"][1]), 2))
    target = str(journey.get("target") or "")
    if target and places_inside(target, pos[0], pos[1]):
        stand = travel._standoff_point(travel._walked_prefix(journey, st), pos, target)
        if stand is None:
            return pos, True
        return (round(float(stand[0]), 2), round(float(stand[1]), 2)), False
    return pos, False


def pure_pos(name: str, profile: Optional[dict] = None) -> Optional[tuple[float, float]]:
    """Where ``name``'s running journey stands right now (the motion clock),
    the target rule of :func:`_pure_point` applied; None without a running
    journey (or without a usable route). The stored position is the last
    ticker point and up to one beat old; every reader that starts something
    from a traveller (a walk, a pair approach, a replaced journey) reads this
    instead (decision 8, review R2 N3)."""
    from app.core import travel_engine as travel
    journey = travel.get_journey(name, profile=profile)
    if not journey:
        return None
    found = _pure_point(journey, mo._now_s())
    return None if found is None else found[0]


def _live_travel(name: str) -> Optional[dict]:
    """The live (no tail yet) ``travel`` order ``name`` carries, or None."""
    with mo._INDEX_LOCK:
        entry = mo._INDEX.get(name)
    if entry is None or entry[1] is not None or entry[0].get("kind") != "travel":
        return None
    return entry[0]


def _push_party(name: str) -> None:
    """The party followers of a traveller are participants of its order
    (decision 5): they get the push too (after every lock), without being
    filed under it."""
    from app.core import sync_topics
    from app.core.keyed_lock import _after_locks
    from app.core.party_engine import party_followers
    try:
        followers = [f for f in party_followers(name) if f and f != name]
    except Exception:  # noqa: BLE001 — a push is no reason to fail a publication
        followers = []
    if followers:
        _after_locks(lambda: sync_topics.order_changed(followers, []))


def publish_start(name: str, journey: dict, *, profile: Optional[dict] = None,
                  start_location: Optional[str] = None) -> dict:
    """Publish the order of the journey ``start_journey`` has just saved.

    Called UNDER the profile lock, after the successful save (review R3 K3,
    R4 K3; the pattern of ``issue_walk``): the order is a pure function of
    the stored journey (:func:`order_of`), so the profile needs nothing of the
    result; the push runs after every lock (``publish`` queues it). The
    recipients are the actor, the start's and the target's location and the
    party followers."""
    from app.core import places
    from app.core.height import height_cm
    from app.core.motion_orders import publish
    if start_location is None:
        start_location = places.where(name, profile=profile)[0]
    order = order_of(name, journey, height_cm=height_cm(profile or {}))
    order["revision"] = int(journey.get("order_revision") or 1)
    published = publish(order, names=[name],
                        locations=[start_location or "", str(journey.get("target") or "")])
    _push_party(name)
    return published


def ended(name: str, journey: dict) -> Optional[dict]:
    """The arrival: publish the revision ``status "ended"`` of the journey's
    live order with ``eta = flip = now`` (decision 8), filed only where the
    order is still current (``only_current``, E5 decision 16). Nothing when
    the journey has no live order (one from before E6 the boot did not see).
    After every profile lock."""
    from app.core.motion_orders import publish
    order_id = (journey or {}).get("order_id")
    live = _live_travel(name) if order_id else None
    if live is None or live.get("order_id") != order_id:
        return None
    _forget_warning(journey)
    now = round(mo._now_s(), 3)
    revision = copy.deepcopy(live)
    revision.update(status="ended", revision=int(live.get("revision", 1)) + 1,
                    eta_motion_s=now, flip_motion_s=now,
                    deadline_motion_s=max(float(live.get("deadline_motion_s") or now), now))
    target = str((live.get("target") or {}).get("location_id") or "")
    published = publish(revision, names=[name], locations=[target], only_current=order_id)
    _push_party(name)
    return published


def _write_stand(name: str, journey: dict, point: tuple[float, float], raw: bool) -> None:
    """Write where an ended journey leaves the figure. A point in the
    journey's own target (or a pure point without a standoff, ``raw``) is
    written raw with location and room cleared, like the blocked arrival:
    the end of a journey is never readable as an entry. Any other point goes
    through ``set_character_pos(..., preserve_movement_target=True)`` — it
    derives the location like a ticker step."""
    from app.core.places import inside as places_inside
    from app.models.character import (_clear_location_and_room, _write_character_pos,
                                      set_character_pos)
    x, z = point
    target = str(journey.get("target") or "")
    if raw or (target and places_inside(target, x, z)):
        _write_character_pos(name, x, z)
        _clear_location_and_room(name)
        return
    set_character_pos(name, x, z, preserve_movement_target=True)


def _publish_cancel(name: str, point: tuple[float, float], snap: bool) -> dict:
    """The ``cancel`` order of an ended journey: ``stand`` = ``point``
    (where the server has the figure), room and level as stored now."""
    from app.core.motion_orders import publish
    order, location_id = mo.cancel_order(name, point, snap=snap)
    return publish(order, names=[name], locations=[location_id])


def dropped(name: str, journey: dict, stand: Optional[Sequence[float]] = None, *,
            snap: bool = False, quiet: bool = False, write_pos: bool = True,
            drop_now: bool = False) -> None:
    """A journey has been removed from ``name``'s profile by anything but its
    arrival (decision 8) — the one exit every remover takes, after all of its
    profile locks. Two halves (review R2 N2):

    (1) Position: with ``write_pos`` the stand point is written — ``stand``
        when given, else the pure point (:func:`_pure_point`, target rule) —
        whether or not an order exists (a journey from before E6 would stand
        on the old ticker point otherwise). A journey without a usable route
        has no pure point: nothing is written then. ``write_pos=False`` is
        for the callers that write the point themselves (or a foreign writer
        that places the figure right after, review R3 W2).
    (2) Orders, only while the journey's own order (same ``order_id``) is
        live: ``retire`` it (``drop_now``: out of the index at once,
        ``motion_orders.drop``, review R4 #2) and, unless ``quiet`` (a
        replacer whose own order follows), publish a ``cancel`` order with
        ``stand`` and ``snap``."""
    if not name or not isinstance(journey, dict):
        return
    point = None
    raw = False
    if stand is not None:
        point = (round(float(stand[0]), 2), round(float(stand[1]), 2))
    else:
        found = _pure_point(journey, mo._now_s())
        if found is not None:
            point, raw = found
    if write_pos and point is not None:
        try:
            _write_stand(name, journey, point, raw)
        except Exception:  # noqa: BLE001 — the orders below must still end
            logger.exception("journey end of %s: stand point not written", name)
    _forget_warning(journey)
    order_id = journey.get("order_id")
    live = _live_travel(name) if order_id else None
    if live is None or live.get("order_id") != order_id:
        return
    if drop_now:
        mo.drop(order_id)
    else:
        mo.retire(order_id)
    # The followers are participants of the order (decision 5): they learn
    # its end by push as well, not only at their next poll.
    _push_party(name)
    if quiet or point is None:
        return
    try:
        _publish_cancel(name, point, snap)
    except Exception:  # noqa: BLE001 — the journey has ended; the order is retired
        logger.exception("cancel order of %s not published", name)


def _backfill(name: str, journey: dict) -> dict:
    """The order fields of a journey from before E6 (decisions 2 and 13):
    a fresh ``order_id``, ``issued_motion_s`` (:func:`_issued_s`),
    ``order_start`` (no room, level 0, the ground at the first waypoint —
    the start location is no longer readable) and ``cross_motion_s``."""
    from app.core.places import inside as places_inside
    from app.core.world_geometry import ground_y
    from app.models.world import list_locations
    first = journey["waypoints"][0]
    target = str(journey.get("target") or "")
    locations = list_locations()
    cross = cross_time(journey, lambda x, z: places_inside(target, x, z, _locations=locations)) \
        if target else None
    return {"order_id": new_order_id(), "issued_motion_s": round(_issued_s(journey), 3),
            "order_start": {"room_id": "", "level": 0,
                            "y": round(float(ground_y(float(first[0]), float(first[1]))), 3)},
            "cross_motion_s": cross}


def _other_live(name: str) -> bool:
    """``name`` carries a live (no tail) order of another kind than travel."""
    with mo._INDEX_LOCK:
        entry = mo._INDEX.get(name)
    return entry is not None and entry[1] is None and entry[0].get("kind") != "travel"


def _lift_and_publish(name: str, journey_id: Optional[str]) -> str:
    """Publish the stored journey ``journey_id`` of ``name`` (boot and the
    tick's net, decisions 8a b and 13): under the profile lock, re-read; only
    the same journey (``journey_id``) is lifted; a missing ``order_id`` is
    back-filled (:func:`_backfill`); ``order_revision + 1`` and the order
    are written in one save and published under the lock after it (review R3
    K3). Never over a live order of another kind (review R3 K4): then nothing
    is written or published. Returns ``published``, ``other_live``,
    ``gone`` or ``write_failed``."""
    from app.core import places
    from app.core import travel_engine as travel
    from app.core.height import height_cm
    from app.core.keyed_lock import keyed_lock
    from app.core.motion_orders import publish
    from app.models.character import get_character_profile, save_character_profile
    with keyed_lock("character_profile", name):
        profile = get_character_profile(name) or {}
        journey = travel.get_journey(name, profile=profile)
        if not journey or journey.get("journey_id") != journey_id or not _geometry_ok(journey):
            return "gone"
        lifted = dict(journey)
        if not lifted.get("order_id"):
            lifted.update(_backfill(name, lifted))
        revision = int(lifted.get("order_revision") or 0) + 1
        lifted["order_revision"] = revision
        order = order_of(name, lifted, height_cm=height_cm(profile))
        order["revision"] = revision
        if _other_live(name):
            return "other_live"
        # Saved WITHOUT the index lock (review minor 4: every worldmap
        # ``index_get`` waits on it); the check is repeated under it right
        # before the publication. A live order of another kind that slipped in
        # between leaves a revision bump without a publication — harmless, the
        # next lift counts on from it.
        profile["journey"] = lifted
        if not save_character_profile(name, profile):
            return "write_failed"
        with mo._INDEX_LOCK:
            if _other_live(name):
                return "other_live"
            publish(order, names=[name],
                    locations=[places.where(name, profile=profile)[0],
                               str(lifted.get("target") or "")])
    _push_party(name)
    return "published"


def _forget_warning(journey: dict) -> None:
    """An ended journey leaves the warned set (``_WARNED`` stays bounded)."""
    key = (journey or {}).get("journey_id")
    if key:
        with _WARNED_LOCK:
            _WARNED.discard(str(key))


def _warn_once(name: str, journey: dict, order: dict) -> None:
    key = str(journey.get("journey_id") or name)
    with _WARNED_LOCK:
        if key in _WARNED:
            return
        _WARNED.add(key)
    logger.warning("journey %s of %s: a live %s order %s stands over it; not published",
                   journey.get("journey_id"), name, order.get("kind"), order.get("order_id"))


def reconcile(stored: dict, seq0: int, now_s: float) -> None:
    """The tick's net in both directions (decision 8a), at the end of
    ``advance_all_journeys``.

    ``stored`` maps every name whose journey ``get_journey`` accepted this
    tick to that journey (read BEFORE the owner check); ``seq0`` is
    ``motion_orders.current_seq()`` read before the tick's query.

    (a) A live ``travel`` order with ``seq <= seq0`` whose actor has no
        stored journey with the same ``order_id`` leaves the index at once
        (``motion_orders.drop``, one warning). An order published during the
        tick (``seq > seq0``) is not in the snapshot and stays.
    (b) A stored journey whose actor has no live order in the index (none, or
        one in its tail) is published again (:func:`_lift_and_publish`) once
        ``RECONCILE_GRACE_S`` have passed since it was issued. A live order
        of another kind over it is never replaced: one warning per journey."""
    with mo._INDEX_LOCK:
        live = [(name, order) for name, (order, until) in mo._INDEX.items()
                if until is None and order.get("kind") == "travel"]
    for name, order in live:
        if int(order.get("seq", 0)) > int(seq0):
            continue
        journey = stored.get(name)
        if journey is not None and journey.get("order_id") == order.get("order_id"):
            continue
        logger.warning("travel order %s of %s has no stored journey any more; dropped",
                       order.get("order_id"), name)
        mo.drop(order.get("order_id"))
    for name, journey in stored.items():
        with mo._INDEX_LOCK:
            entry = mo._INDEX.get(name)
        if entry is not None and entry[1] is None:
            if entry[0].get("kind") != "travel":
                _warn_once(name, journey, entry[0])
            continue
        try:
            if _issued_s(journey) + RECONCILE_GRACE_S > float(now_s):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        try:
            status = _lift_and_publish(name, journey.get("journey_id"))
        except Exception:  # noqa: BLE001 — the net must not stop the tick
            logger.exception("travel order of %s not published again", name)
            continue
        if status == "other_live":
            with mo._INDEX_LOCK:
                entry = mo._INDEX.get(name)
            _warn_once(name, journey, entry[0] if entry else {})
        elif status == "published":
            logger.warning("travel order of %s was not live; published again", name)


def live_ids() -> frozenset:
    """The ``order_id``s of every live (no tail yet) ``travel`` order in the
    index right now — what a ticker pass is about to judge (plan E6 Task 7)."""
    with mo._INDEX_LOCK:
        return frozenset(str(order.get("order_id") or "") for order, until in mo._INDEX.values()
                         if until is None and order.get("kind") == "travel")


def due_in_s(now_s: Optional[float] = None, *, served_s: Optional[float] = None,
             served_ids: Iterable[str] = ()) -> Optional[float]:
    """Motion seconds until the soonest due time of a live ``travel`` order —
    its crossing into the target (``cross_motion_s``) or its arrival
    (``eta_motion_s``) — from the index alone (no SQL); None without one
    (decision 11; the ticker's beat, plan E6 Task 7). A pure read: calling it
    changes nothing.

    ``served_s`` / ``served_ids``: the motion time the last ticker pass
    judged the journeys at and the orders live when it started
    (``travel_engine._SERVED``). A due time counts while it is later than
    ``served_s`` — once a pass has run at or after it, it is served and
    never counts again (a refused arrival must not pull the ticker into a
    0.1 s beat loop), whether or not the pass could settle it. An order the
    last pass did not see (published after it started) counts with every due
    time, past ones as due now (≤ 0). Without ``served_s`` (no pass yet)
    every due time counts. A pass that ran across a due time (started before
    it, planned after it) leaves it unserved, so the next beat is at once."""
    now = mo._now_s() if now_s is None else float(now_s)
    seen = frozenset(served_ids)
    with mo._INDEX_LOCK:
        orders = {str(order.get("order_id") or ""): order for order, until in mo._INDEX.values()
                  if until is None and order.get("kind") == "travel"}
    soonest = None
    for order_id, order in orders.items():
        fresh = served_s is None or order_id not in seen
        for t in ((order.get("travel") or {}).get("cross_motion_s"), order.get("eta_motion_s")):
            if t is None:
                continue
            due = float(t)
            if fresh or due > float(served_s):
                soonest = due if soonest is None else min(soonest, due)
    return None if soonest is None else soonest - now


def boot() -> dict:
    """Server start (decision 13, from ``motion_orders.boot`` after the
    e3/e5 migration and the free pairs, before the heartbeat): every stored
    journey with a target of a character in the roster is published through
    :func:`_lift_and_publish` — a journey from before E6 gets its order fields
    first (``migrated``), one with an order keeps its id at the next
    revision. Times are never shifted (spec 6): a journey whose arrival lay
    in the downtime arrives on the first beat. A journey under a live order
    of another kind (a stayer of a pair approach from before E6, review R3
    K4) is not published but ended (``e6_migration``, no position write,
    no cancel). Read through ``get_journey``, so a discarded format is
    never published. Returns ``{"published": n, "migrated": m}``."""
    from app.core import travel_engine as travel
    from app.models.character import list_active_journeys, list_available_characters
    roster = set(list_available_characters())
    published = migrated = 0
    for entry in list_active_journeys():
        name = entry["name"]
        if name not in roster:
            continue
        try:
            journey = travel.get_journey(name, profile={
                "journey": entry["journey"], "movement_target": entry["movement_target"]})
            if not journey:
                continue
            had_id = bool(journey.get("order_id"))
            status = _lift_and_publish(name, journey.get("journey_id"))
            if status == "published":
                published += 1
                migrated += 0 if had_id else 1
            elif status == "other_live":
                logger.warning("journey %s of %s lies under a live order of another kind; "
                               "ended (e6_migration)", journey.get("journey_id"), name)
                travel.cancel_journey(name, journey_id=journey.get("journey_id"),
                                      reason="e6_migration", write_pos=False, quiet=True)
        except Exception:  # noqa: BLE001 — one journey must not stop the boot
            logger.exception("boot: journey of %s not published", name)
    return {"published": published, "migrated": migrated}
