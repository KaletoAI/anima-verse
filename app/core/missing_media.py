"""What the places of the world still lack: day and night pictures and hulls.

A World Dev run renders the media of what it touched. This module answers the
other question — which places have no picture or hull at all, whoever built
them — and queues exactly that on the same lane
(``world_dev_media.schedule_world``). An existing picture is never replaced.

In a variant a place or room that is as the base built it lacks nothing here: its
pictures and hull come with a sync (``variant_base``).
"""
from __future__ import annotations

from typing import Any, Dict, List, Set, Tuple

from app.core import variant_base
from app.core.log import get_logger
from app.core.variant_units import object_id

logger = get_logger("missing_media")


def _lacking(loc: Dict[str, Any], step_ids: List[str]) -> Set[str]:
    """The media steps of a place whose output does not exist."""
    from app.core import location_model3d
    from app.models.world import (get_gallery_image_rooms, get_gallery_image_types,
                                  list_gallery_images)
    loc_id = str(loc.get("id") or "")
    images = list_gallery_images(loc_id)
    types = get_gallery_image_types(loc_id) if images else {}
    rooms = get_gallery_image_rooms(loc_id) if images else {}
    have = {f"{types.get(name) or ''}:{rooms.get(name) or ''}" for name in images}
    out = {s for s in step_ids if s.startswith(("day:", "night:")) and s not in have}
    if "hull" in step_ids and location_model3d.find_building_model(loc_id) is None:
        out.add("hull")
    return out


def missing() -> List[Tuple[Dict[str, Any], List[Any]]]:
    """(place, its lacking steps) of every place that lacks something. A place
    that cannot be read is logged and left out."""
    from app.core import world_dev_media
    from app.models.world import list_locations
    out: List[Tuple[Dict[str, Any], List[Any]]] = []
    carried = variant_base.carried_objects()

    def from_base(loc_id: str, step_id: str) -> bool:
        room = step_id.partition(":")[2]
        return (("room", object_id(loc_id, room)) if room else ("place", loc_id)) in carried

    for loc in list_locations():
        loc_id = str(loc.get("id") or "")
        try:
            steps = world_dev_media.element_steps("location", loc_id) or []
            lacking = _lacking(loc, [s.id for s in steps if not from_base(loc_id, s.id)])
        except Exception:  # noqa: BLE001 — one place never hides the others
            logger.exception("missing media of place %s not readable", loc_id)
            continue
        if lacking:
            out.append((loc, [s for s in steps if s.id in lacking]))
    return out


def summary() -> Dict[str, int]:
    """Counts for the overview and the admin map: places without their own day
    or night picture, places without the hull they ask for, places that lack
    anything (rooms included), and the pictures and hulls missing in all."""
    rows = missing()
    ids = [{s.id for s in steps} for _loc, steps in rows]
    return {"places": len(rows), "steps": sum(len(i) for i in ids),
            "pictures": sum(1 for i in ids if i & {"day:", "night:"}),
            "hulls": sum(1 for i in ids if "hull" in i)}


def request() -> int:
    """Queue everything that is missing; returns the number of places queued."""
    from app.core import world_dev_media
    return world_dev_media.schedule_world([(str(loc["id"]), steps) for loc, steps in missing()])
