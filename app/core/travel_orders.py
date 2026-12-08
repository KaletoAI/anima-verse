"""Travel orders: the ``travel`` motion order of an overland journey (plan E6).

A journey (``travel_engine.start_journey``) is the truth; its order is a pure
view of it (plan E6 decision 2): ``order_of`` builds the same order from the
same stored journey every time, so a boot reproduces it without a stored copy.
This module holds the pure parts (Task 1): the order of a journey, the motion
second at which the route first enters the target's footprint and the place of
a party follower behind its leader. Publication, end and cancellation follow in
later tasks of the plan.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Iterable, Optional, Sequence

from app.core import motion_orders as mo

# Sampling step of ``cross_time`` along the route, in metres, and the width the
# bisection narrows the crossing down to (plan E6 decision 11).
CROSS_SAMPLE_M = 1.0
CROSS_BISECT_M = 0.01

# The rest pose a traveller holds at the end of its order.
REST_POSE = "standing"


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

    def at(s: float) -> tuple[float, float, float]:
        for c0, length, a, b in segs:
            if s <= c0 + length:
                f = max(0.0, (s - c0) / length)
                return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f,
                        a[2] + (b[2] - a[2]) * f)
        last = segs[-1][3]
        return last

    samples = {k * CROSS_SAMPLE_M for k in range(int(math.ceil(total / CROSS_SAMPLE_M)) + 1)}
    samples.update(c0 for c0, _l, _a, _b in segs)
    started = float(journey["started_at_s"])
    prev = None
    for s in sorted(v for v in samples if v < total - 1e-9):
        x, z, t = at(s)
        if inside(x, z):
            if prev is None:
                return round(started + t, 3)
            lo, hi = prev, s
            while hi - lo > CROSS_BISECT_M:
                mid = (lo + hi) / 2.0
                mx, mz, _mt = at(mid)
                if inside(mx, mz):
                    hi = mid
                else:
                    lo = mid
            return round(started + at(hi)[2], 3)
        prev = s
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
