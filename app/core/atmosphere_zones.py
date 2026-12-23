"""Atmosphere zones: areas of the world with an atmosphere of their own.

The arithmetic at a point: how strongly each zone applies there and what share of
the look belongs to each zone and to the world. The native client computes the
same numbers; ``shared/test-vectors/atmosphere_zones.json`` holds both to them.

Points and outlines are world metres (x east, z south). The arithmetic reads
``id``, ``polygon``, ``blend_m`` and ``priority`` of a zone and nothing else.

``character_point`` and ``location_point`` answer where a figure or a place is, for
the prompts (``atmosphere.settings_at``).
"""

import math
from itertools import groupby
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from app.core.hull_util import convex_hull
from app.core.log import get_logger
from app.core.world_geometry import polygon_bounds, polygon_distance

logger = get_logger("atmosphere_zones")

Point = Tuple[float, float]
#: What a prompt names as its place: a point, a function finding one (asked only
#: when the world has zones), or None for the world.
Place = Union[Point, Callable[[], Optional[Point]], None]

#: Shares closer together than this are a tie.
SHARE_TIE = 1e-9


def zone_weight(x: float, z: float, polygon: Any, blend_m: float) -> float:
    """How strongly a zone applies at a point: 1 inside and on the edge, outside
    ``1 - smoothstep(0, blend_m, distance)``. ``blend_m`` 0 is a hard edge."""
    bounds = polygon_bounds(polygon)
    if bounds is None:
        return 0.0
    min_x, min_z, max_x, max_z = bounds
    # The outline is never nearer than its bounding box: most zones end here.
    if math.hypot(max(min_x - x, 0.0, x - max_x), max(min_z - z, 0.0, z - max_z)) > blend_m:
        return 0.0
    distance = polygon_distance(x, z, polygon)
    if distance <= 0.0:
        return 1.0
    if distance >= blend_m:
        return 0.0
    t = distance / blend_m
    return 1.0 - t * t * (3.0 - 2.0 * t)


def zone_shares(x: float, z: float, zones: List[dict]) -> Tuple[Dict[str, float], float]:
    """The share of every zone at a point (only those above 0) and the world's; together 1.

    Zones of one priority form a layer: it covers what lies below by its largest
    weight and divides that cover by weight. Layers stack by ascending priority."""
    shares: Dict[str, float] = {}
    world = 1.0
    ordered = sorted(zones, key=lambda zone: zone["priority"])
    for _, layer in groupby(ordered, key=lambda zone: zone["priority"]):
        weights = {zone["id"]: zone_weight(x, z, zone["polygon"], zone["blend_m"]) for zone in layer}
        cover = max(weights.values())
        if cover <= 0.0:
            continue
        total = sum(weights.values())
        world *= 1.0 - cover
        shares = {zone_id: share * (1.0 - cover) for zone_id, share in shares.items()}
        shares.update({zone_id: cover * weight / total for zone_id, weight in weights.items()})
    return {zone_id: share for zone_id, share in shares.items() if share > 0.0}, world


def dominant_zone(x: float, z: float, zones: List[dict]) -> Optional[str]:
    """The id of the zone with the largest share, None for the world.

    A tie goes to the higher priority, then to a zone before the world, then to
    the smaller id."""
    shares, world = zone_shares(x, z, zones)
    largest = max(world, *shares.values()) if shares else world
    tied = [zone for zone in zones if shares.get(zone["id"], 0.0) >= largest - SHARE_TIE]
    if not tied:
        return None
    return min(tied, key=lambda zone: (-zone["priority"], zone["id"]))["id"]


def outline_from_rings(rings: List[List[List[float]]], max_points: int) -> List[List[float]]:
    """The outline of a zone taken from terrain areas: a COPY of the one ring, or the
    convex hull of several, simplified to ``max_points``. It may cross itself when
    the ring does: the caller judges that."""
    from app.core.map_layout_apply import simplify_polygon
    ring = rings[0] if len(rings) == 1 else [list(p) for p in convex_hull([p for r in rings for p in r])]
    return simplify_polygon(ring, max_points)


# ── where a figure or a place is ──────────────────────────────────────────

_warned: Set[str] = set()


def _no_point(what: str, error: Exception) -> None:
    """One warning per figure or place: a prompt never fails on its weather."""
    if what not in _warned:
        _warned.add(what)
        logger.warning("No point for %s (%s) — it gets the world's weather", what, error)


def location_point(loc: Optional[dict]) -> Optional[Point]:
    """The world point of a location, None when it is unplaced. Never raises."""
    try:
        if not loc or loc.get("pos_x") is None or loc.get("pos_z") is None:
            return None
        return float(loc["pos_x"]), float(loc["pos_z"])
    except Exception as e:  # noqa: BLE001
        _no_point("a location", e)
        return None


def character_point(name: str, profile: Optional[dict] = None) -> Optional[Point]:
    """Where a character is: the current point of its running journey, else its
    stored position, else its location's point, else None. Never raises.

    The journey comes first because the stored position is up to one ticker beat
    old. A party follower has no journey of its own; its stored position is the
    place in the formation the ticker last wrote. ``profile`` is an already
    loaded profile and saves the read."""
    if not name:
        return None
    try:
        from app.core import timeutils, travel_engine
        from app.models.character import get_character_pos, get_character_profile
        from app.models.world import get_location_by_id
        if profile is None:
            profile = get_character_profile(name) or {}
        journey = travel_engine.get_journey(name, profile=profile)
        if journey:
            return travel_engine.journey_state(
                journey["waypoints"], journey["started_at_s"], timeutils.motion_time())["pos"]
        pos = get_character_pos(name)
        if pos:
            return pos["x"], pos["z"]
        return location_point(get_location_by_id(profile.get("current_location") or ""))
    except Exception as e:  # noqa: BLE001
        _no_point(name, e)
        return None
