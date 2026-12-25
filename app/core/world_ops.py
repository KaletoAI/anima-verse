"""World-domain operations behind app/routes/world.py: create and save places, world settings, freeze and sleep.

The routes are thin HTTP adapters (auth, request parsing, response types); HTTPExceptions carry their answer.
The other parts of the domain: ``core/worldmap_payload`` (what clients read), ``core/map3d_sanitize`` (what a place may
hold) and ``core/location_gallery`` (its pictures).
"""
import hashlib
import json
import math
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

from fastapi import HTTPException

from app.core.log import get_logger
from app.core.map3d_sanitize import (
    _sanitize_event_settings, _sanitize_map3d, _sanitize_rooms_layout, _sanitize_stat_rates, safe_door_style_id,
    safe_window_style_id)
from app.core.play_origin import without_marks
from app.models.world import (
    add_location, get_location_by_id, GROUND_ROOM_ID, is_floor_room, list_locations, rename_location,
    valid_entry_room)

logger = get_logger("world")


#: What a place save writes (``update_location_with_extras``), and so what its revision is about. The position, the
#: "prompts changed" marks and what lies in the rooms have writers of their own.
PLACE_SAVE_FIELDS = (
    "name", "description", "rooms", "entry_room", "image_prompt_day", "image_prompt_night", "image_prompt_building",
    "danger_level", "stat_rates", "event_settings", "outfit_type", "decency", "style_hint", "swim_allowed",
    "chattiness", "activity_hint", "knowledge_item_id", "default_door_prop_id", "default_door_style",
    "default_window_style", "indoor", "terrain", "map3d", "npc_slots",
)
#: Fields of a room that no place or room save writes.
ROOM_SERVER_FIELDS = ("items", "prompt_changed")
#: What a drawn boundary is inside ``map3d``: the ring, the width derived from it and the gates, which name its sides.
BOUNDARY_KEYS = ("boundary", "plan_width_m", "boundary_openings")


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _boundary_revision(map3d: Any) -> str:
    """Hash of the drawn boundary with its gates; the same for a whole number and its float, as a browser sends it back."""
    map3d = map3d if isinstance(map3d, dict) else {}
    try:
        ring = [[round(float(v), 2) for v in point] for point in map3d.get("boundary") or []]
        gates = [[int(gate["edge"]), round(float(gate["at"]), 4), round(float(gate["width_m"]), 3)]
                 for gate in map3d.get("boundary_openings") or []]
        return _hash([ring, gates])[:12]
    except (KeyError, TypeError, ValueError):
        return ""


def place_revision(location: Dict[str, Any]) -> str:
    """Hash of what a place save writes, over the stored record; another one after every edit of the place.

    ``<place>.<boundary>``: the boundary has a part of its own, because the map writes it alone (:func:`save_placements`)
    and must notice only another boundary, while an open place editor stays usable after that (:func:`save_place`)."""
    saved = {key: location.get(key) for key in PLACE_SAVE_FIELDS}
    if isinstance(saved["map3d"], dict):
        saved["map3d"] = {key: value for key, value in saved["map3d"].items() if key not in BOUNDARY_KEYS} or None
    saved["rooms"] = [{key: value for key, value in room.items() if key not in ROOM_SERVER_FIELDS}
                      for room in location.get("rooms") or [] if isinstance(room, dict)]
    return f"{_hash(saved)[:32]}.{_boundary_revision(location.get('map3d'))}"


@contextmanager
def noting_revisions(location_id: str) -> Iterator[Dict[str, Any]]:
    """Around a write the open place editor makes at once (a furnishing, a hull): the yielded dict carries
    ``revision_before`` and, afterwards, ``revision``. An editor whose own base is the first one goes on with the second."""
    from app.models.world import world_write_lock
    with world_write_lock:
        noted = {"revision_before": place_revision(get_location_by_id(location_id) or {})}
        yield noted
        noted["revision"] = place_revision(get_location_by_id(location_id) or {})


def create_place(data: Dict[str, Any], lang: str = "en") -> Dict[str, Any]:
    """Create a place from the admin's New or Copy dialog; a name the world already has is refused with 409.

    Only a person naming ONE place is asked for a free name. World Dev and the imports call
    :func:`create_location_with_extras` themselves: there two mills are two mills.

    A copy sends the rooms of its source with their ids. The reserved ones (ground, corridors) stay what they are,
    every other room gets a new random id, and the doors and the entry room follow.
    """
    from app.core.content_io import remap_room_refs
    from app.core.i18n import t
    from app.models.world import _generate_room_id, upsert_location, world_write_lock
    data = {**data, "create_new": True}
    corridors: Dict[str, Dict[str, Any]] = {}
    if isinstance(data.get("rooms"), list):
        _sanitize_rooms_layout(data["rooms"])
        new_ids: Dict[str, str] = {}
        rooms = []
        for room in data["rooms"]:
            source_id = str(room.get("id") or "") if isinstance(room, dict) else ""
            if is_floor_room(source_id):
                corridors[source_id] = room     # the server brings the corridors; their texts follow below
                continue
            if source_id and source_id != GROUND_ROOM_ID:
                room["id"] = new_ids[source_id] = _generate_room_id()
            rooms.append(room)
        data["rooms"] = rooms
        remap_room_refs(data, new_ids)
        data["entry_room"] = new_ids.get(data.get("entry_room"), data.get("entry_room"))
    name = str(data.get("name") or "").strip()
    with world_write_lock:  # re-entrant: nobody takes the name between the look and the write
        taken = next((stored for loc in list_locations()
                      if (stored := str(loc.get("name") or "").strip()).casefold() == name.casefold()), "")
        if taken:
            raise HTTPException(status_code=409,
                                detail=t('A place named "{name}" already exists.', lang).replace("{name}", taken))
        result = create_location_with_extras(data)
        if corridors:
            location = get_location_by_id(result["location"]["id"])
            for room in location.get("rooms") or []:
                room.update({key: value for key, value in corridors.get(str(room.get("id") or ""), {}).items()
                             if key not in ("id", "level")})
            upsert_location(location, sync_world=True)
            result["location"] = without_marks(get_location_by_id(location["id"]))
        return result


def create_location_with_extras(data: Dict[str, Any]) -> Dict[str, Any]:
    """Create or update a location from a parsed request body (incl. extra fields)."""
    user_id = data.get("user_id", "").strip()
    location_name = data.get("name", "").strip()
    description = data.get("description", "").strip()
    rooms = data.get("rooms", [])
    image_prompt_day = data.get("image_prompt_day")
    image_prompt_night = data.get("image_prompt_night")
    image_prompt_building = data.get("image_prompt_building")
    danger_level = data.get("danger_level")
    event_settings = data.get("event_settings")
    outfit_type = data.get("outfit_type")
    decency = data.get("decency")
    style_hint = data.get("style_hint")
    swim_allowed = data.get("swim_allowed")
    activity_hint = data.get("activity_hint")
    knowledge_item_id = data.get("knowledge_item_id")
    entry_room = data.get("entry_room")
    default_door_prop_id = data.get("default_door_prop_id")
    default_door_style = data.get("default_door_style")
    default_window_style = data.get("default_window_style")
    indoor = data.get("indoor")
    terrain = data.get("terrain")
    map3d = data.get("map3d")
    npc_slots = data.get("npc_slots")
    if not location_name:
        raise HTTPException(status_code=400, detail="Name missing")
    if not isinstance(rooms, list):
        raise HTTPException(status_code=400, detail="rooms must be a list")
    _sanitize_rooms_layout(rooms)
    # THE CORRIDOR IDS BELONG TO THE SERVER (spec § 2.1): ``ensure_floor_rooms``
    # creates and removes those rooms, an author never does. Only a place that
    # already carries such a room may send it back — that is the editor
    # returning a list it was handed. Which place that is follows the very rule
    # ``add_location`` decides create-vs-update by: the exact name, and nothing
    # at all when the caller demands a new place.
    _reserved = [str(r.get("id") or "") for r in rooms
                 if isinstance(r, dict) and is_floor_room(str(r.get("id") or ""))]
    if _reserved:
        _stored = None if data.get("create_new") else next(
            (_loc for _loc in list_locations()
             if _loc.get("name") == location_name), None)
        _known = {str(r.get("id") or "")
                  for r in ((_stored or {}).get("rooms") or [])
                  if isinstance(r, dict)}
        for _rid in _reserved:
            if _rid not in _known:
                raise HTTPException(
                    status_code=400,
                    detail=f"room id {_rid!r} is reserved for the storey corridor")

    location = add_location(location_name, description, rooms=rooms,
                            image_prompt_day=image_prompt_day,
                            image_prompt_night=image_prompt_night,
                            image_prompt_building=image_prompt_building,
                            # A caller that generates places in bulk (a map
                            # draft's stubs) says so: a name it repeats is a
                            # second place, not an edit of the first.
                            create_new=bool(data.get("create_new")))

    # Set extra fields directly in the location
    _has_extra = ("stat_rates" in data or danger_level is not None or event_settings is not None
                  or outfit_type is not None or knowledge_item_id is not None
                  or entry_room is not None or indoor is not None
                  or default_door_prop_id is not None
                  or default_door_style is not None
                  or default_window_style is not None
                  or decency is not None or style_hint is not None
                  or swim_allowed is not None or activity_hint is not None
                  or terrain is not None
                  or map3d is not None or npc_slots is not None)
    if _has_extra and location:
        from app.models.world import (
            _load_world_data, ensure_floor_rooms, upsert_location,
            evict_rooms_to_ground, world_write_lock,
        )
        with world_write_lock:
            _target = None
            wdata = _load_world_data()
            _evict_corridors: List[str] = []
            for _l in wdata.get("locations", []):
                if _l.get("id") == location.get("id"):
                    if "stat_rates" in data:
                        _l["stat_rates"] = _sanitize_stat_rates(data["stat_rates"])
                    if danger_level is not None:
                        try:
                            _l["danger_level"] = max(0, min(5, int(danger_level)))
                        except (TypeError, ValueError):
                            pass
                    if event_settings is not None:
                        _l["event_settings"] = _sanitize_event_settings(event_settings)
                    if outfit_type is not None:
                        _l["outfit_type"] = (outfit_type or "").strip()
                    if decency is not None:
                        _v = (decency or "").strip().lower()
                        _l["decency"] = _v if _v in ("public", "private", "nude_ok") else ""
                    if style_hint is not None:
                        _l["style_hint"] = (style_hint or "").strip()
                    if swim_allowed is not None:
                        _l["swim_allowed"] = bool(swim_allowed)
                    if activity_hint is not None:
                        _l["activity_hint"] = (activity_hint or "").strip()
                    if knowledge_item_id is not None:
                        _l["knowledge_item_id"] = (knowledge_item_id or "").strip()
                    if default_window_style is not None:
                        _l["default_window_style"] = safe_window_style_id(default_window_style)
                    if default_door_style is not None:
                        _l["default_door_style"] = safe_door_style_id(default_door_style)
                    if default_door_prop_id is not None:
                        # THE PLACE'S OWN DOOR (2026-08-27): every door opening
                        # that names no prop of its own gets this one, unless it
                        # opts out with ``door_prop: "none"``. Normalized through
                        # the ONE prop-id rule, so a typo cannot become a
                        # directory name; empty = no default.
                        from app.core.props import safe_prop_id
                        _l["default_door_prop_id"] = safe_prop_id(
                            str(default_door_prop_id or ""))
                    if indoor is not None:
                        _v = (indoor or "").strip().lower()
                        _l["indoor"] = _v if _v in ("indoor", "outdoor") else ""
                    if terrain is not None:
                        _l["terrain"] = (terrain or "").strip()
                    if map3d is not None:
                        _m3 = _sanitize_map3d(map3d)
                        if _m3:
                            _l["map3d"] = _m3
                        else:
                            _l.pop("map3d", None)
                        # The corridors are re-synced against the map3d that was
                        # just stored — this is the write the ground-floor opt-in
                        # (``map3d.ground_corridor``) travels through. Whoever
                        # stood in a corridor that just vanished is moved only
                        # AFTER the save below, against a room list that really
                        # lost it — same order as ``add_location``.
                        _evict_corridors += ensure_floor_rooms(
                            _l.setdefault("rooms", []), _l.get("map3d"))
                    if entry_room is not None:
                        # AFTER the map3d block, never before: only a room this
                        # place really has counts, and the ground-floor hallway
                        # comes into existence in that very block. One request may
                        # switch ``ground_corridor`` on AND declare ``__floor__0``
                        # the arrival room (spec § 4) — of the reserved corridors
                        # only that one, nobody arrives in a basement corridor.
                        _l["entry_room"] = valid_entry_room(
                            _l.get("rooms") or [], entry_room)
                    if npc_slots is not None:
                        # The NPC slots of this place (plan-npc-auto-spawn.md § 1).
                        # Sanitized by the one function the spawn logic reads them
                        # with, so what the editor saves and what the trigger
                        # counts can never be two different shapes.
                        from app.core.npc_spawn import normalize_slots
                        _slots = normalize_slots(npc_slots)
                        if _slots:
                            _l["npc_slots"] = _slots
                        else:
                            _l.pop("npc_slots", None)
                    _target = _l
                    break
            if _target is not None:
                # ONE location written, under the lock the fresh read
                # above was taken with — a parallel editor's new place
                # is none of this edit's business.
                upsert_location(_target, sync_world=True)
        if _evict_corridors:
            evict_rooms_to_ground(str(location.get("id") or ""),
                                  _evict_corridors)
        # The seat inventory reads this layout — drop the cached one.
        from app.core import places; places.invalidate()
        location = get_location_by_id(location["id"])

    return {"status": "success", "location": without_marks(location)}


def update_location_with_extras(location_id: str,
                                data: Dict[str, Any]) -> Dict[str, Any]:
    """Update a location by id from a parsed request body (incl. extra fields)."""
    user_id = data.get("user_id", "").strip()
    new_name = data.get("name", "").strip()
    description = data.get("description")
    rooms = data.get("rooms")
    image_prompt_day = data.get("image_prompt_day")
    image_prompt_night = data.get("image_prompt_night")
    image_prompt_building = data.get("image_prompt_building")
    danger_level = data.get("danger_level")
    event_settings = data.get("event_settings")
    outfit_type = data.get("outfit_type")
    decency = data.get("decency")
    style_hint = data.get("style_hint")
    swim_allowed = data.get("swim_allowed")
    activity_hint = data.get("activity_hint")
    knowledge_item_id = data.get("knowledge_item_id")
    entry_room = data.get("entry_room")
    default_door_prop_id = data.get("default_door_prop_id")
    default_door_style = data.get("default_door_style")
    default_window_style = data.get("default_window_style")
    indoor = data.get("indoor")
    terrain = data.get("terrain")
    map3d = data.get("map3d")
    npc_slots = data.get("npc_slots")
    # THE CHATTINESS OVERRIDE IS CLEARABLE, so an empty value is NOT "leave it
    # alone": a request that carries the key with ``None``/``""`` takes the
    # override away again and the world value (``chat.chattiness``) applies.
    # Only a request without the key at all leaves the stored value untouched.
    chattiness_given = isinstance(data, dict) and "chattiness" in data
    chattiness = data.get("chattiness")

    loc = get_location_by_id(location_id)
    if not loc:
        raise HTTPException(status_code=404, detail="Location not found")

    if new_name:
        rename_location(location_id, new_name)

    # Update description, rooms and image prompts if provided
    if rooms is not None:
        _sanitize_rooms_layout(rooms)
    has_updates = any(v is not None for v in [description, rooms, image_prompt_day, image_prompt_night, image_prompt_building])
    if has_updates:
        loc = get_location_by_id(location_id)
        if loc:
            add_location(loc["name"],
                description if description is not None else loc.get("description", ""),
                rooms=rooms if rooms is not None else loc.get("rooms", []),
                image_prompt_day=image_prompt_day if image_prompt_day is not None else loc.get("image_prompt_day", ""),
                image_prompt_night=image_prompt_night if image_prompt_night is not None else loc.get("image_prompt_night", ""),
                image_prompt_building=image_prompt_building if image_prompt_building is not None else loc.get("image_prompt_building", ""),
                location_id=location_id)  # update by id — unambiguous with duplicate names

    # Set extra fields (incl. knowledge_item_id) directly in the location
    _has_extra = ("stat_rates" in data or danger_level is not None or event_settings is not None
                  or outfit_type is not None or knowledge_item_id is not None
                  or entry_room is not None or indoor is not None
                  or default_door_prop_id is not None
                  or default_door_style is not None
                  or default_window_style is not None
                  or decency is not None or style_hint is not None
                  or swim_allowed is not None or activity_hint is not None
                  or terrain is not None
                  or map3d is not None or npc_slots is not None
                  or chattiness_given)
    if _has_extra:
        from app.models.world import (
            _load_world_data, ensure_floor_rooms, upsert_location,
            evict_rooms_to_ground, world_write_lock,
        )
        with world_write_lock:
            _target = None
            wdata = _load_world_data()
            _evict_corridors: List[str] = []
            for _l in wdata.get("locations", []):
                if _l.get("id") == location_id:
                    if "stat_rates" in data:
                        _l["stat_rates"] = _sanitize_stat_rates(data["stat_rates"])
                    if danger_level is not None:
                        try:
                            _l["danger_level"] = max(0, min(5, int(danger_level)))
                        except (TypeError, ValueError):
                            pass
                    if event_settings is not None:
                        _l["event_settings"] = _sanitize_event_settings(event_settings)
                    if outfit_type is not None:
                        _l["outfit_type"] = (outfit_type or "").strip()
                    if decency is not None:
                        _v = (decency or "").strip().lower()
                        _l["decency"] = _v if _v in ("public", "private", "nude_ok") else ""
                    if style_hint is not None:
                        _l["style_hint"] = (style_hint or "").strip()
                    if swim_allowed is not None:
                        _l["swim_allowed"] = bool(swim_allowed)
                    if chattiness_given:
                        # How likely a bystander chimes in on a line that was not
                        # addressed to them (plan-gespraechs-auswahl.md § 3.2).
                        # Empty — or anything that is no number at all — takes the
                        # override away, so the world value from the chat settings
                        # counts again; a number is clamped into [0, 1].
                        try:
                            if chattiness is None or chattiness == "":
                                raise ValueError
                            _l["chattiness"] = max(0.0, min(1.0, float(chattiness)))
                        except (TypeError, ValueError):
                            _l.pop("chattiness", None)
                    if activity_hint is not None:
                        _l["activity_hint"] = (activity_hint or "").strip()
                    if knowledge_item_id is not None:
                        _l["knowledge_item_id"] = (knowledge_item_id or "").strip()
                    if default_window_style is not None:
                        _l["default_window_style"] = safe_window_style_id(default_window_style)
                    if default_door_style is not None:
                        _l["default_door_style"] = safe_door_style_id(default_door_style)
                    if default_door_prop_id is not None:
                        # THE PLACE'S OWN DOOR (2026-08-27): every door opening
                        # that names no prop of its own gets this one, unless it
                        # opts out with ``door_prop: "none"``. Normalized through
                        # the ONE prop-id rule, so a typo cannot become a
                        # directory name; empty = no default.
                        from app.core.props import safe_prop_id
                        _l["default_door_prop_id"] = safe_prop_id(
                            str(default_door_prop_id or ""))
                    if indoor is not None:
                        _v = (indoor or "").strip().lower()
                        _l["indoor"] = _v if _v in ("indoor", "outdoor") else ""
                    if terrain is not None:
                        _l["terrain"] = (terrain or "").strip()
                    if map3d is not None:
                        _m3 = _sanitize_map3d(map3d)
                        if _m3:
                            _l["map3d"] = _m3
                        else:
                            _l.pop("map3d", None)
                        # The corridors are re-synced against the map3d that was
                        # just stored — this is the write the ground-floor opt-in
                        # (``map3d.ground_corridor``) travels through. Whoever
                        # stood in a corridor that just vanished is moved only
                        # AFTER the save below, against a room list that really
                        # lost it — same order as ``add_location``.
                        _evict_corridors += ensure_floor_rooms(
                            _l.setdefault("rooms", []), _l.get("map3d"))
                    if entry_room is not None:
                        # AFTER the map3d block, never before: only a room this
                        # place really has counts, and the ground-floor hallway
                        # comes into existence in that very block. One request may
                        # switch ``ground_corridor`` on AND declare ``__floor__0``
                        # the arrival room (spec § 4) — of the reserved corridors
                        # only that one, nobody arrives in a basement corridor.
                        _l["entry_room"] = valid_entry_room(
                            _l.get("rooms") or [], entry_room)
                    if npc_slots is not None:
                        # The NPC slots of this place (plan-npc-auto-spawn.md § 1).
                        # Sanitized by the one function the spawn logic reads them
                        # with, so what the editor saves and what the trigger
                        # counts can never be two different shapes.
                        from app.core.npc_spawn import normalize_slots
                        _slots = normalize_slots(npc_slots)
                        if _slots:
                            _l["npc_slots"] = _slots
                        else:
                            _l.pop("npc_slots", None)
                    _target = _l
                    break
            if _target is not None:
                # ONE location written, under the lock the fresh read
                # above was taken with — a parallel editor's new place
                # is none of this edit's business.
                upsert_location(_target, sync_world=True)
        if _evict_corridors:
            evict_rooms_to_ground(location_id, _evict_corridors)
        from app.core import places; places.invalidate()

    updated = get_location_by_id(location_id)
    return {"status": "success", "location": without_marks(updated)}


def save_place(location_id: str, data: Any, lang: str = "en") -> Dict[str, Any]:
    """The save of an open editor (place, room): :func:`update_location_with_extras`, refused when the place
    changed since the editor loaded it. World Dev and the other callers inside the server read and write in one step
    and need no revision.

    A boundary that only the MAP changed meanwhile is no conflict: the editor's ``map3d`` still holds the ring it was
    loaded with, so the stored one is kept. It is one when the editor changed the ring or its gates too."""
    from app.core.i18n import t
    from app.models.world import world_write_lock
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")
    with world_write_lock:  # nobody changes the place between the look and the write
        stored = get_location_by_id(location_id)
        if not stored:
            raise HTTPException(status_code=404, detail="Location not found")
        base = data.get("base_revision")
        if base is None:
            raise HTTPException(status_code=428, detail={
                "code": "revision_required", "message": t("Reload the place before saving.", lang)})
        if not isinstance(base, str):
            raise HTTPException(status_code=400, detail="base_revision must be a string")
        base_place, _, base_boundary = base.partition(".")
        now_place, _, now_boundary = place_revision(stored).partition(".")
        stale = base_place != now_place
        sent, kept = data.get("map3d"), stored.get("map3d") or {}
        if not stale and base_boundary != now_boundary and isinstance(sent, dict):
            stale = _boundary_revision(sent) != base_boundary
            data["map3d"] = {**sent, **{key: kept.get(key) for key in BOUNDARY_KEYS}}
        if stale:
            raise HTTPException(status_code=409, detail={"code": "stale", "message": t(
                "This place was changed elsewhere since you opened it. Reload it to continue; your edits here are lost.",
                lang)})
        for room in data["rooms"] if isinstance(data.get("rooms"), list) else []:
            if isinstance(room, dict):
                for key in ROOM_SERVER_FIELDS:
                    room.pop(key, None)
        result = update_location_with_extras(location_id, data)
        result["revision"] = place_revision(get_location_by_id(location_id) or {})
        return result


def _placement_change(entry: Any, stored: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """What one entry of :func:`save_placements` changes; ValueError with the reason when it is refused."""
    from app.core.bulk_edit import REASON_CHANGED, REASON_GONE
    from app.models.world import placement_point
    if not isinstance(entry, dict):
        raise ValueError("entry must be an object")
    place = stored.get(str(entry.get("id") or ""))
    if place is None:
        raise ValueError(REASON_GONE)
    change: Dict[str, Any] = {}
    named = [key for key in ("pos_x", "pos_z", "yaw_deg") if key in entry]
    if "unplace" in entry:
        if entry["unplace"] is not True or named:
            raise ValueError("unplace is true, without a position")
        change["point"] = None
    elif named or "boundary" not in entry:
        if entry.get("pos_x") is None or entry.get("pos_z") is None:
            raise ValueError("pos_x and pos_z are required; unplace: true takes a place off the map")
        change["point"] = placement_point(entry["pos_x"], entry["pos_z"], entry.get("yaw_deg"))
    if "boundary" in entry:
        base = entry.get("base_revision")
        if not isinstance(base, str) or not base:
            raise ValueError("a boundary needs the base_revision of its place")
        if base.partition(".")[2] != _boundary_revision(place.get("map3d")):
            raise ValueError(REASON_CHANGED)
        ring = entry["boundary"]
        if not isinstance(ring, list) or not 3 <= len(ring) <= 64:
            raise ValueError("a boundary has 3 to 64 points")
        for point in ring:
            if not isinstance(point, list) or len(point) != 2:
                raise ValueError("a boundary point is [x, z]")
            placement_point(*point)
        gates = entry.get("boundary_openings")
        if gates is None and (place.get("map3d") or {}).get("boundary_openings"):
            # A gate names a side by its number, and which side that is after the change only the editor knows.
            raise ValueError("the boundary of a fenced place needs its boundary_openings")
        if gates is not None and not isinstance(gates, list):
            raise ValueError("boundary_openings must be a list")
        # The check of a place save, for the ring and its gates; the rest of map3d is not its business here.
        clean = _sanitize_map3d({"boundary": ring, "boundary_openings": gates})
        if "boundary" not in clean:
            raise ValueError("the boundary encloses nothing")
        change["boundary"] = {key: clean.get(key) for key in BOUNDARY_KEYS}
    return change


def save_placements(data: Any) -> Dict[str, Any]:
    """The places of a map draft: ``{"placements": [{"id", "pos_x", "pos_z", "yaw_deg"?} | {"id", "unplace": true}, …]}``,
    each with or without ``boundary`` + ``boundary_openings`` (its gates) + ``base_revision`` (a boundary alone leaves
    the position as it is).

    One transaction. Nothing else of a place is written, so a floor plan saved meanwhile stays; a boundary changed
    meanwhile refuses its entry. Refusals are per entry, as in ``core.bulk_edit``: ``{"saved": [what is stored now],
    "rejected": [{"op", "id", "temp_id", "reason"}], "gates_removed": how many gates the new boundaries lost}``."""
    from app.models.world import save_placements as store, world_write_lock
    entries = data.get("placements") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise HTTPException(status_code=400, detail="'placements' must be a list")
    changes: Dict[str, Dict[str, Any]] = {}
    rejected: List[Dict[str, str]] = []
    with world_write_lock:  # nobody changes a place between the look and the write
        stored = {loc["id"]: loc for loc in list_locations() if loc.get("id")}
        for entry in entries:
            place_id = str(entry.get("id") or "") if isinstance(entry, dict) else ""
            try:
                if place_id in changes:
                    raise ValueError("named twice")
                changes[place_id] = _placement_change(entry, stored)
            except ValueError as exc:
                rejected.append({"op": "upsert", "id": place_id, "temp_id": "", "reason": str(exc)})
        gates_removed = sum(max(0, len((stored[place_id].get("map3d") or {}).get("boundary_openings") or [])
                                   - len(change["boundary"]["boundary_openings"] or []))
                            for place_id, change in changes.items() if "boundary" in change)
        store(changes)
        saved = []
        for place_id in changes:
            loc = get_location_by_id(place_id) or {}
            saved.append({"id": place_id, "revision": place_revision(loc),
                          **{key: loc.get(key) for key in ("pos_x", "pos_z", "yaw_deg", "map3d")}})
    if any("boundary" in change for change in changes.values()):
        from app.core import places
        places.invalidate()
    return {"saved": saved, "rejected": rejected, "gates_removed": gates_removed}


def seed_missing_boundaries() -> Dict[str, Any]:
    """Give every placed location that has no DRAWN boundary the centred
    square its legacy ``plan_width_m`` described — the repair gesture for
    worlds authored before contract v6.

    THE TRANSITION SQUARE IS GONE (2026-08-19): ``effective_boundary``
    synthesizes nothing any more, so a location that was never drawn has no
    area at all — it vanishes from the nav grid, from ``location_at_point``,
    from the plateau pass and from every renderer, and stands on the map as a
    bare pin. This turns that same square into a REAL, editable boundary, and
    it is an EXPLICIT user action ("Seed missing boundaries" in the map
    editor), never a fallback reader: after the run the shape is stored, the
    author can drag its vertices, and nothing is derived behind their back.

    Seeded is a location that is PLACED (finite ``pos_x``/``pos_z``), has no
    valid boundary, and carries a positive ``plan_width_m``. The square is
    the one the synthesis produced — corners (±w/2, ±w/2) in LOCAL metres,
    clockwise in map view — and it is written through the ordinary save path
    (``update_location_with_extras`` → ``_sanitize_map3d``), so the winding,
    the centimetre rounding and the derived width are the sanitizer's, not a
    second implementation's.

    A location without a width has nothing to seed FROM: an invented edge
    would be a shape the author never chose. It is reported separately so the
    editor can say why it was left alone.
    """
    from app.core.world_geometry import placed_boundary, polygon_points

    seeded: List[str] = []
    skipped: List[str] = []
    for loc in list_locations():
        loc_id = loc.get("id") or ""
        if not loc_id:
            continue
        px, pz = loc.get("pos_x"), loc.get("pos_z")
        if px is None or pz is None:
            continue                        # unplaced: not on the map at all
        try:
            if not (math.isfinite(float(px)) and math.isfinite(float(pz))):
                continue
        except (TypeError, ValueError):
            continue
        map3d = loc.get("map3d") if isinstance(loc.get("map3d"), dict) else {}
        if polygon_points(map3d.get("boundary")) is not None:
            continue                        # already drawn — never touched
        try:
            width = float(map3d.get("plan_width_m") or 0)
        except (TypeError, ValueError):
            width = 0.0
        if not (math.isfinite(width) and width > 0):
            skipped.append(loc_id)
            continue
        half = round(width / 2.0, 2)
        square = [[-half, -half], [half, -half], [half, half], [-half, half]]
        update_location_with_extras(loc_id, {"map3d": {**map3d,
                                                       "boundary": square}})
        # Measured at the consumer, not at the writer: the location counts as
        # seeded only when the stored world answers with a real area.
        if placed_boundary(get_location_by_id(loc_id) or {}) is not None:
            seeded.append(loc_id)
        else:
            skipped.append(loc_id)
    return {"status": "success", "seeded": seeded, "skipped": skipped}


# --- World-level settings ---------------------------------------------------

def build_world_settings_payload() -> Dict[str, Any]:
    """Return world settings (news channel).

    Temperature and weather used to live here as world-wide values; they are
    per-season now (`game_seasons` in the world config, Admin settings →
    Game calendar — seasons).
    """
    from app.models.world import get_world_setting
    return {
        "news": {
            # Presentation style of the player news channel.
            "style": get_world_setting("news.style", "modern") or "modern",
            "title": get_world_setting("news.title", "") or "",
        },
        "choices": {
            "news_style": ["modern", "newspaper", "flyer"],
        },
    }


def apply_world_settings(data: Dict[str, Any]) -> Dict[str, Any]:
    """Set world settings from a parsed request body."""
    from app.models.world import set_world_setting
    news = data.get("news") or {}
    if "style" in news:
        v = (news.get("style") or "").strip().lower()
        if v in ("modern", "newspaper", "flyer"):
            set_world_setting("news.style", v)
    if "title" in news:
        set_world_setting("news.title", (news.get("title") or "").strip())
    return {"status": "ok"}


def list_condition_filters() -> Dict[str, Any]:
    """List all filter ids from prompt_filters (shared + world overlay).

    The filter ``id`` is at the same time the canonical condition name:
    as soon as it appears as a tag in the profile (active_conditions), the
    corresponding filter triggers implicitly. An additional ``condition``
    expression on the filter (e.g. ``stamina<10``) acts as a second
    auto-trigger.

    Returns: {"conditions": [{"name": "drunk", "label": "...", "icon": "🍺"}, ...]}
    """
    from app.core.prompt_filters import load_filters
    seen: Dict[str, Dict[str, Any]] = {}
    for f in load_filters():
        if not f.get("enabled", True):
            continue
        fid = (f.get("id") or "").strip().lower()
        if not fid or fid in seen:
            continue
        seen[fid] = {
            "name": fid,
            "label": (f.get("label") or "").strip(),
            "icon": (f.get("icon") or "").strip(),
        }
    return {"conditions": sorted(seen.values(), key=lambda e: e["name"])}


# ═══════════════════════════════════════════════════════════════════════════
# World freeze — the header unfreeze
# ═══════════════════════════════════════════════════════════════════════════

def _set_frozen(frozen: bool) -> None:
    """An admin's choice. In a variant it also holds for the end of a sync that is running (``core.variant_sync``)."""
    from app.core import write_gate
    if write_gate.applies():
        from app.core.variant_freeze import admin_freezes
        admin_freezes(frozen)
        return
    from app.models.world import set_world_frozen
    set_world_frozen(frozen)


def freeze_world() -> None:
    """Freeze the world (the Game-Admin header's freeze).

    While a World Dev free-mode run is open the world is already frozen, and
    the run restores its pre-run state when it ends; the click is recorded
    on the run (``was_frozen`` = True) so that close leaves the world
    frozen instead of silently dropping the admin's wish. (Not locked
    against ``RunManager.start``: a click between start reading the freeze
    state and recording it can still be overwritten — milliseconds.)"""
    from app.core import world_dev_runs
    _set_frozen(True)
    run = world_dev_runs.open_run()
    if run is not None:
        world_dev_runs.set_was_frozen(run["id"], True)


def unfreeze_world() -> None:
    """Thaw the world (the Game-Admin header's unfreeze).

    Refused with ``world_dev_runs.RunOpenError`` while a World Dev free-mode
    run is open: the run froze the world and restores the pre-run state
    itself when it ends (``RunManager._close`` calls ``set_world_frozen``
    directly, never this function). The check is repeated AFTER the thaw: a
    run that started in between (check-then-act, no shared lock with
    ``RunManager.start``) gets its world frozen again and the unfreeze is
    refused."""
    from app.core import world_dev_runs
    from app.models.world import set_world_frozen
    run = world_dev_runs.open_run()
    if run is not None:
        raise world_dev_runs.RunOpenError(run["id"])
    _set_frozen(False)
    run = world_dev_runs.open_run()
    if run is not None:
        set_world_frozen(True)
        raise world_dev_runs.RunOpenError(run["id"])


# ═══════════════════════════════════════════════════════════════════════════
# World sleep mode — all NPCs really fall asleep (plan-game-time.md)
# ═══════════════════════════════════════════════════════════════════════════

def sleep_world() -> Dict[str, Any]:
    """Sleep mode ON: every awake NPC falls asleep in place (real
    ``is_sleeping``; no off-map move, no location change). NPCs that were
    already sleeping naturally are remembered (``world_sleep_prior``) so
    ``wake_world`` leaves them asleep. The avatar is untouched. While the
    mode is on, NPC LLM-chat triggers are gated (agent loop, direct chat); ticks/memory/scheduler/task queue keep running and the
    game clock keeps moving (unlike freeze)."""
    import json as _json
    from app.models.character import (list_available_characters,
                                      is_character_sleeping, is_temporary_npc,
                                      set_is_sleeping)
    from app.models.account import is_player_controlled
    from app.models.world import (set_world_sleeping, set_world_setting,
                                  WORLD_SLEEP_PRIOR_KEY)
    prior, slept = [], []
    for name in list_available_characters():
        try:
            if is_player_controlled(name):
                continue
            # A temporary NPC has no RP layer to rest: no moods, no status
            # effects — and no way back up. Sleep/WakeUp are ALWAYS_LOAD
            # verbs, i.e. off until a character's own skill config switches
            # them on, and the standard set of a temporary NPC never does
            # (plan-npc-leben task 3). It stays awake at its standing task
            # for the handful of hours it exists.
            if is_temporary_npc(name):
                continue
            if is_character_sleeping(name):
                prior.append(name)
                continue
            set_is_sleeping(name, True)
            slept.append(name)
        except Exception as e:
            logger.warning("sleep_world: %s failed: %s", name, e)
    set_world_setting(WORLD_SLEEP_PRIOR_KEY, _json.dumps(prior))
    set_world_sleeping(True)
    logger.info("World sleep ON: %d fell asleep, %d were asleep already",
                len(slept), len(prior))
    return {"sleeping": True, "slept": slept, "already_asleep": prior}


def wake_world() -> Dict[str, Any]:
    """Sleep mode OFF: wakes every NPC the sleep mode put to sleep. NPCs from
    the prior list (asleep before the button) stay asleep — natural sleep is
    not interrupted."""
    import json as _json
    from app.models.character import (list_available_characters,
                                      is_character_sleeping, set_is_sleeping)
    from app.models.account import is_player_controlled
    from app.models.world import (set_world_sleeping, get_world_setting,
                                  set_world_setting, WORLD_SLEEP_PRIOR_KEY)
    try:
        prior = set(_json.loads(get_world_setting(WORLD_SLEEP_PRIOR_KEY, "[]")))
    except Exception:
        prior = set()
    woken = []
    for name in list_available_characters():
        try:
            if is_player_controlled(name) or name in prior:
                continue
            if is_character_sleeping(name):
                set_is_sleeping(name, False)
                woken.append(name)
        except Exception as e:
            logger.warning("wake_world: %s failed: %s", name, e)
    set_world_setting(WORLD_SLEEP_PRIOR_KEY, "[]")
    set_world_sleeping(False)
    logger.info("World sleep OFF: %d woken (%d stay naturally asleep)",
                len(woken), len(prior))
    return {"sleeping": False, "woken": woken, "still_asleep": sorted(prior)}


# === Relationship summary (Others panel) ===


def build_relation_map(avatar: str) -> Dict[str, Dict[str, Any]]:
    """Partner -> the short relationship summary the Others panel shows.

    ONE relationship read per request; the caller looks the present
    characters up in the returned dict.

    Reads the relationship rows directly instead of going through the Mind
    panel's `build_memory_relationships`: that one additionally loads the
    WHOLE memory table (only to count memories per partner, a field nobody
    here wants) and scans the character list to drop ghost partners — far
    too much for a path `/play/others` polls every 5 seconds.

    No ghost filter is needed here: this returns a map, and the caller only
    looks up characters that are PRESENT in the room. A relationship row
    pointing at a deleted character therefore has no key anyone asks for.
    """
    avatar = (avatar or "").strip()
    if not avatar:
        return {}
    from app.models.relationship import (get_character_relationships,
                                         own_sentiment, visible_to)
    try:
        rels = get_character_relationships(avatar)
    except Exception as e:
        logger.warning("build_relation_map(%s): %s", avatar, e)
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for r in rels:
        # A leader row that only carries another mind's side is no
        # relationship of the avatar's (it never met that leader).
        if not visible_to(r, avatar):
            continue
        # Partner = the other side. _row_to_rel fills character_a/b with
        # from_char/to_char (DB order); we want the non-self name.
        a = r.get("character_a") or ""
        b = r.get("character_b") or ""
        partner = (b if a == avatar else a).strip()
        if not partner:
            continue
        # The avatar's own feeling — a linked body feels with its mind, so
        # the value comes from the leader row (ruling R1).
        sentiment = own_sentiment(avatar, partner, rel=r)
        out[partner] = {
            "type": r.get("type", "neutral"),
            "strength": r.get("strength", 10),
            "sentiment": round(sentiment, 3),
        }
    return out


def relation_summary(avatar: str, other: str) -> Optional[Dict[str, Any]]:
    """The avatar's relationship to ONE other character, or None if there is
    none. For a whole room use build_relation_map."""
    return build_relation_map(avatar).get((other or "").strip())
