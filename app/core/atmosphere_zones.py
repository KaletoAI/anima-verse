"""Atmosphere zones: areas of the world with an atmosphere of their own.

The arithmetic at a point: how strongly each zone applies there and what share of
the look belongs to each zone and to the world. The native client computes the
same numbers; ``shared/test-vectors/atmosphere_zones.json`` holds both to them.

Points and outlines are world metres (x east, z south). These functions read
``id``, ``polygon``, ``blend_m`` and ``priority`` of a zone and nothing else.
"""

import math
from itertools import groupby
from typing import Any, Dict, List, Optional, Tuple

from app.core.world_geometry import polygon_bounds, polygon_distance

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
