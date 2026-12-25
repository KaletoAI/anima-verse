"""The trail of a FREELY walking avatar leader and its followers' formation
(plan E7 Task 7, decision 7).

A party whose leader is an avatar is on no journey: the leader walks freely and
reports its point over ``POST /play/pos``. Every ACCEPTED report of a party
leader comes here (:func:`note_report`): the point goes onto the leader's
trail, and the free followers are written onto their formation slots behind it
— the same ``travel_engine._move_party_followers`` the journey ticker uses, with
``free_only`` (a seated, sleeping or ordered follower keeps its own state) and,
on a ``stop``, ``settle`` (the arrival: inside slots, ``stand_up``, one
``presence`` push through ``sync_topics.party_settled``).

THE TRAIL. A point is pushed once it lies :data:`POINT_SPACING_M` or more from
the last kept one; a gap of more than :data:`SNAP_M` (a teleport, an admin
move) starts a new trail; the trail keeps its last :data:`TRAIL_M` metres (the
oldest point leaves while the rest still covers that length) — the numbers and
the rule of the client's ``FollowTrail``.

THE WRITE RULE. A report writes only when its point lies POINT_SPACING_M or
more from the point of this leader's last write, or when it is a ``stop`` and
the last write was no settle; otherwise it returns 0 without writing. Without
a last write (the leader's first report) a ``tick`` writes, any other reason
only lays down the trail and the last-write point — a ``stop`` as "settled"
(a leader that stands and only turns never moves its followers), the others
as "no settle". The state
"last write point / was a settle" advances with every write PASS, even one
that skipped every follower.

LOCKS. The module lock covers only the change of the trail and of that state
and hands out a COPY of the trail; the follower writes (each under its own
``character_profile`` lock) and the push run after it is released. The caller
holds the leader's avatar-state lock (``avatar_position.pos_lock``, never waited for):
lock order ``avatar_state`` -> ``character_profile(<follower>)``. :func:`forget`
is never called under ``keyed_lock("party_membership", "world")``.

Process-local, like ``avatar_reports``: after a restart the first report of a
leader starts afresh.
"""
import math
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.log import get_logger

logger = get_logger("party_trail")

#: The trail length kept per leader, metres (= FollowTrail.TrailM).
TRAIL_M = 20.0
#: The least distance between two kept trail points, metres (= FollowTrail.PointSpacingM).
POINT_SPACING_M = 0.25
#: A gap wider than this starts a new trail, metres (= FollowTrail.SnapM).
SNAP_M = 10.0

Point = Tuple[float, float]

_lock = threading.Lock()
#: leader -> the kept trail points, oldest first.
_trails: Dict[str, List[Point]] = {}
#: leader -> (the point of the last write pass, whether it was a settle).
_last: Dict[str, Tuple[Point, bool]] = {}


def _length(points: Sequence[Point]) -> float:
    return sum(math.dist(points[k], points[k + 1]) for k in range(len(points) - 1))


def _push(trail: List[Point], p: Point) -> List[Point]:
    """The trail after ``p`` (see the module docstring); may be a new list."""
    if not trail or math.dist(trail[-1], p) > SNAP_M:
        return [p]
    if math.dist(trail[-1], p) >= POINT_SPACING_M:
        trail.append(p)
        while len(trail) > 2 and _length(trail) - math.dist(trail[0], trail[1]) >= TRAIL_M:
            trail.pop(0)
    return trail


def note_report(leader: str, x: float, z: float, reason: str, location_id: str,
                heading: Optional[Tuple[float, float]] = None, *,
                locations: Optional[List[Dict[str, Any]]] = None) -> int:
    """An accepted report of ``leader`` at (x, z) in ``location_id``: push the
    point onto its trail and — when the write rule says so — write its free
    followers onto their slots (``settle`` on a ``stop``). ``heading`` is the
    report's facing as ``(sin, cos)`` in world x/z, the direction of a trail
    without a segment. ``locations``: the caller's location snapshot, if it
    holds one. Returns the number of followers written; 0 without a party."""
    from app.core.party_engine import follower_order
    if not leader or not follower_order(leader):
        return 0
    from app.core import hot_path_stats
    hot_path_stats.count("client_exec_follow", "reports", flush=False)
    p = (float(x), float(z))
    settle = reason == "stop"
    with _lock:
        trail = _push(_trails.get(leader, []), p)
        _trails[leader] = trail
        last = _last.get(leader)
        if last is None:
            write = reason == "tick"
        else:
            write = (math.dist(p, last[0]) >= POINT_SPACING_M
                     or (settle and not last[1]))
        if last is None:
            # A first stop counts as settled: a leader standing and turning
            # sends stop after stop at one point, and a later one must not
            # move the followers (final review I2). A first room/action/
            # location keeps "no settle", so a real stop there still settles.
            _last[leader] = (p, settle)
        elif write:
            _last[leader] = (p, settle and write)
        prefix = list(trail[:-1])
    if not write:
        return 0
    from app.core.travel_engine import _move_party_followers
    written = _move_party_followers(leader, location_id or "", prefix, p, heading=heading,
                                    settle=settle, locations=locations, free_only=True)
    for _ in range(written):
        hot_path_stats.count("client_exec_follow", "writes", flush=False)
    if settle and written:
        from app.core import sync_topics
        sync_topics.party_settled(leader, location_id or "")
    return written


def forget(leader: str) -> None:
    """Drop the trail and the write state of ``leader`` (its party ended, or
    no client drives it any more)."""
    with _lock:
        _trails.pop(leader, None)
        _last.pop(leader, None)
