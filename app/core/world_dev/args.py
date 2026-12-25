"""World Dev: the checks of a tool's arguments — plain values, the fields of a place and its rooms, npc slots, echoes of a read."""
from __future__ import annotations

import copy
import json
import math
from typing import Any, Dict, List, Optional, Tuple

from app.core.world_dev.common import _g
from app.core.world_dev.registry import ToolRefusal


# ── Argument checks ──────────────────────────────────────────────────────

def _is_num(value: Any) -> bool:
    # An int is always finite; isfinite is only asked of a float, because
    # float() of a huge JSON integer (10**400) raises OverflowError — _num
    # refuses such an int when it converts it.
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _num(args: Dict[str, Any], key: str, required: bool = False) -> Optional[float]:
    if key not in args or args[key] is None:
        if required:
            raise ToolRefusal(f"'{key}' is required (a number)")
        return None
    if not _is_num(args[key]):
        raise ToolRefusal(f"'{key}' must be a number")
    try:
        return float(args[key])
    except OverflowError:
        raise ToolRefusal(f"'{key}' must be a number (got an integer too "
                          f"large for one)") from None


def _str(args: Dict[str, Any], key: str, required: bool = False) -> Optional[str]:
    if key not in args or args[key] is None:
        if required:
            raise ToolRefusal(f"'{key}' is required (a string)")
        return None
    if not isinstance(args[key], str):
        raise ToolRefusal(f"'{key}' must be a string")
    value = args[key].strip()
    if required and not value:
        raise ToolRefusal(f"'{key}' must not be empty")
    return value


def _bool(args: Dict[str, Any], key: str) -> Optional[bool]:
    if key not in args or args[key] is None:
        return None
    if not isinstance(args[key], bool):
        raise ToolRefusal(f"'{key}' must be true or false")
    return args[key]


def _points(value: Any, key: str, minimum: int) -> List[List[float]]:
    if not isinstance(value, list) or len(value) < minimum:
        raise ToolRefusal(f"'{key}' needs at least {minimum} [x, z] points")
    for pt in value:
        if not (isinstance(pt, (list, tuple)) and len(pt) == 2
                and _is_num(pt[0]) and _is_num(pt[1])):
            raise ToolRefusal(f"'{key}' points must be [x, z] number pairs")
    return [[float(p[0]), float(p[1])] for p in value]


def _ring(value: Any, key: str) -> List[List[float]]:
    """A closed outline: at least 3 points that enclose ground. A ring whose
    points all lie on one line (zero area) is refused — the map would show
    it as a line and no placement check could ever see it."""
    pts = _points(value, key, 3)
    twice_area = sum(pts[i][0] * pts[(i + 1) % len(pts)][1]
                     - pts[(i + 1) % len(pts)][0] * pts[i][1]
                     for i in range(len(pts)))
    if abs(twice_area) < 1e-6:
        raise ToolRefusal(f"'{key}' encloses no area — its points lie on one line")
    return pts


def _only_keys(args: Dict[str, Any], allowed, what: str) -> None:
    extra = sorted(k for k in args if k not in allowed)
    if extra:
        raise ToolRefusal(f"unknown {what} key(s) {', '.join(extra)} — allowed: "
                          + (", ".join(sorted(allowed)) or "none"))


# The location fields the core writers take, including the location
# editor's extra fields.
_LOC_STR = ("name", "description", "image_prompt_day", "image_prompt_night",
            "image_prompt_building", "indoor", "decency", "style_hint",
            "activity_hint", "terrain", "entry_room",
            "default_door_style", "default_window_style")
_LOC_INT = ("danger_level",)
#: "open_ground" is stored as map3d.open_ground (_take_open_ground).
_LOC_BOOL = ("swim_allowed", "open_ground")
#: The location editor's extra fields (gap 16): each is checked by
#: _check_location_extras and read back after the write (_verify_extras).
_LOC_EXTRA = ("event_settings", "stat_rates", "chattiness", "knowledge_item_id",
              "default_door_prop_id", "npc_slots")
_LOC_KEYS = (set(_LOC_STR) | set(_LOC_INT) | set(_LOC_BOOL) | set(_LOC_EXTRA)
             | {"rooms", "map3d"})
#: What a get_location fields read knows as a field even when the place
#: does not store it: the writable keys plus the id and the map position.
_LOC_READ_KEYS = _LOC_KEYS | {"id", "pos_x", "pos_z", "yaw_deg"}
# A room's image_prompt_building has a reader of the ROOM key
# (location_gallery.resolve_gallery_subject, the room-model source image).
_ROOM_STR = ("id", "name", "description", "indoor", "decency", "style_hint",
             "image_prompt", "image_prompt_day", "image_prompt_night",
             "image_prompt_building", "activity_hint", "room_type")
_ROOM_BOOL = ("swim_allowed",)
_ROOM_KEYS = set(_ROOM_STR) | set(_ROOM_BOOL) | {"ambience", "stat_rates"}
#: The map3d keys create_location / update_location take (E3; plan_width_m
#: is derived from the boundary, never an input — an echo of the derived
#: value is dropped by _drop_derived_plan_width). The other keys
#: map3d_sanitize._sanitize_map3d keeps are refused there with a pointer, unless
#: update_location gets them back unchanged (_drop_map3d_echo); their stored
#: values survive the map3d merge of update_location.
_MAP3D_KEYS = {"floors", "footprint", "style", "color", "ground_corridor",
               "boundary", "storey_height_m", "window_glow"}
#: map3d keys that belong to the floor plan: written by set_room_layout.
_MAP3D_PLAN_KEYS = ("stairs", "outline", "level_outlines", "boundary_openings")
#: map3d keys with no reader-safe agent shape: the floor-plan editor sets them.
_MAP3D_EDITOR_KEYS = ("elevator", "elevator_kind", "level_floors", "wall_kind",
                      "level_walls", "area_model", "area_detail", "hull_openings",
                      "open_ground")
#: map3d keys written by build_hull (and attach_sign / detach_sign).
_MAP3D_HULL_KEYS = ("hull_description", "facade_signs")
#: Longest location or room name a tool stores.
MAX_NAME_CHARS = 120
#: The decency values the location writers keep ("" = inherit / public).
_DECENCY = ("", "public", "private", "nude_ok")
#: The danger levels the location writers store (they clamp to 0-5).
_DANGER_LEVELS = tuple(range(6))
#: The indoor flags the readers know (models.world.resolve_indoor_flag;
#: the location writers blank anything else, "" = unset).
_INDOOR = ("", "indoor", "outdoor")


def _shown(value: Any) -> str:
    return '""' if value == "" else str(value)


def _one_of(data: Dict[str, Any], key: str, allowed) -> None:
    """Refuse a value of ``key`` outside ``allowed`` (the refusal lists them)."""
    if key in data and data[key] not in allowed:
        raise ToolRefusal(f"'{key}' must be one of: "
                          + ", ".join(_shown(v) for v in allowed))


def _check_location_values(data: Dict[str, Any]) -> None:
    """Value checks of a location body: a value the writers would clamp,
    blank or keep without any reader is refused, never rewritten."""
    _one_of(data, "danger_level", _DANGER_LEVELS)
    _one_of(data, "decency", _DECENCY)
    _one_of(data, "indoor", _INDOOR)
    if "default_door_style" in data:
        from app.core.door_styles import load_door_styles
        _one_of(data, "default_door_style", ("",) + tuple(sorted(load_door_styles())))
    if "default_window_style" in data:
        from app.core.window_styles import load_window_styles
        _one_of(data, "default_window_style",
                ("",) + tuple(sorted(load_window_styles())))
    if "terrain" in data:
        from app.core.terrain_types import effective_catalog
        _one_of(data, "terrain", ("",) + tuple(sorted(effective_catalog())))


_ABSENT = object()


def _rewrite_text(value: Any) -> str:
    if value is _ABSENT:
        return '"dropped"'
    return json.dumps(value, ensure_ascii=False)


def _same_leaf(sent: Any, stored: Any, tol: float = 0.0) -> bool:
    """Leaf compare of _refuse_rewritten: numbers equal after float() (within
    tol, for a writer that only rounds), a bool only equals a bool,
    everything else (strings: exact) by ==."""
    if isinstance(sent, bool) or isinstance(stored, bool):
        return type(sent) is type(stored) and sent == stored
    if _is_num(sent) and _is_num(stored):
        try:
            return abs(float(sent) - float(stored)) <= tol
        except OverflowError:
            return False
    return type(sent) is type(stored) and sent == stored


def _first_rewrite(path: str, sent: Any, stored: Any,
                   tol: float = 0.0) -> Optional[Tuple[str, Any]]:
    if stored is _ABSENT:
        return path, _ABSENT
    if isinstance(sent, dict):
        if not isinstance(stored, dict):
            return path, stored
        for key, value in sent.items():
            hit = _first_rewrite(f"{path}.{key}", value, stored.get(key, _ABSENT), tol)
            if hit:
                return hit
        return None
    if isinstance(sent, list):
        if not isinstance(stored, list):
            return path, stored
        for i, value in enumerate(sent):
            hit = _first_rewrite(f"{path}[{i}]", value,
                                 stored[i] if i < len(stored) else _ABSENT, tol)
            if hit:
                return hit
        return None
    return None if _same_leaf(sent, stored, tol) else (path, stored)


def _refuse_rewritten(what: str, sent: Any, stored: Any, tol: float = 0.0) -> None:
    """Refuse a value a core sanitizer would rewrite (clamp, drop, default
    away). Walks the SENT value — dicts by key, lists by index — and refuses
    at the first sent leaf that is missing or different in the sanitized
    value. Keys the sanitizer ADDS (defaults) are no rewrite. ``stored`` None
    for a sent dict/list means the sanitizer drops it as a whole. tol lets
    numbers through that differ by no more than a writer's rounding."""
    if stored is None and isinstance(sent, (dict, list)):
        stored = _ABSENT
    hit = _first_rewrite(what, sent, stored, tol)
    if hit:
        raise ToolRefusal(f"'{hit[0]}' would be stored as {_rewrite_text(hit[1])} "
                          f"— send that value or leave it out")


# ── Catalog sources (list_catalog and every refusal that lists values) ──

def _stat_keys() -> List[str]:
    from app.core.stat_hints import get_all_stat_keys
    return list(get_all_stat_keys())


def _event_categories() -> List[str]:
    from app.core.random_events import CATEGORIES
    return sorted(CATEGORIES)


def _room_type_ids() -> List[str]:
    from app.core.furniture_kits import load_room_types
    return list(load_room_types())


def _door_prop_ids() -> List[str]:
    from app.core.props import is_door_prop, list_props
    return sorted(str(p.get("id")) for p in list_props() if is_door_prop(p))


def _item_categories() -> List[str]:
    from app.models.inventory import VALID_ITEM_CATEGORIES
    # outfit_piece comes with outfits; garment is a mesh-only item kind
    # (equipped_mesh_pieces) that makes no sense as a free catalog item.
    return [c for c in VALID_ITEM_CATEGORIES if c not in ("outfit_piece", "garment")]


def _whole_in(value: Any, lo: int, hi: int) -> bool:
    return _is_num(value) and lo <= value <= hi and float(value) == int(value)


def _check_stat_rates(value: Any, what: str) -> None:
    """A stat_rates list (place or room): at most ten {stat, per_hour}, stat
    one of the world's stat keys, per_hour a whole number -50…50, each stat
    at most once (the sanitizer would keep a second entry and the hourly
    tick would apply both) — then nothing the editor's sanitizer would
    rewrite."""
    from app.core.map3d_sanitize import _sanitize_stat_rates
    if not isinstance(value, list):
        raise ToolRefusal(f"'{what}' must be a list of {{stat, per_hour}}")
    if len(value) > 10:
        raise ToolRefusal(f"'{what}' has {len(value)} entries — at most 10")
    keys = _stat_keys()
    for i, rate in enumerate(value):
        if not isinstance(rate, dict):
            raise ToolRefusal(f"'{what}[{i}]' must be an object {{stat, per_hour}}")
        _only_keys(rate, {"stat", "per_hour"}, f"{what}[{i}]")
        if rate.get("stat") not in keys:
            raise ToolRefusal(f"'{what}[{i}].stat' must be one of: "
                              + (", ".join(keys) or "none — this world has no stats")
                              + " (list_catalog stats)")
        if not _whole_in(rate.get("per_hour"), -50, 50):
            raise ToolRefusal(f"'{what}[{i}].per_hour' must be a whole number -50…50")
    first: Dict[str, int] = {}
    for i, rate in enumerate(value):
        stat = rate["stat"]
        if stat in first:
            raise ToolRefusal(f"'{what}[{i}].stat' {stat!r} is already rated in "
                              f"{what}[{first[stat]}] — one entry per stat")
        first[stat] = i
    _refuse_rewritten(what, value, _sanitize_stat_rates(value))


#: max_concurrent_events and event_cooldown_hours ranges of the place
#: editor (RandomEventsEditor.tsx inputs).
_EVENT_MAX_CONCURRENT = (1, 10)
_EVENT_COOLDOWN_H = (0, 48)


def _check_event_settings(value: Any) -> None:
    """A SENT event_settings object (a patch carries only the keys it
    changes; _update_location lays it over the stored object)."""
    from app.core.random_events import default_event_settings
    from app.core.map3d_sanitize import _sanitize_event_settings
    if not isinstance(value, dict):
        raise ToolRefusal("'event_settings' must be an object (list_catalog event_settings)")
    _only_keys(value, set(default_event_settings()) | {"stat_effects"}, "event_settings")
    cats = _event_categories()
    if "allowed_categories" in value:
        allowed = value["allowed_categories"]
        if not isinstance(allowed, list) or any(c not in cats for c in allowed):
            raise ToolRefusal("'event_settings.allowed_categories' must be a list of: "
                              + ", ".join(cats))
        if len(set(allowed)) != len(allowed):
            raise ToolRefusal("'event_settings.allowed_categories' names a category twice")
    if "event_blacklist" in value:
        bl = value["event_blacklist"]
        if not isinstance(bl, list) or not all(isinstance(t, str) for t in bl):
            raise ToolRefusal("'event_settings.event_blacklist' must be a list of strings")
        if any(not t.strip() or t != t.strip() for t in bl):
            raise ToolRefusal("'event_settings.event_blacklist' words must be non-empty "
                              "and without leading or trailing spaces")
        if len(set(bl)) != len(bl):
            raise ToolRefusal("'event_settings.event_blacklist' names a word twice")
    if "event_probability" in value:
        p = value["event_probability"]
        if not _is_num(p) or not 0 <= p <= 1:
            raise ToolRefusal("'event_settings.event_probability' must be a number 0…1")
    # The bounds of the place editor's own inputs (frontend
    # tabs/world/RandomEventsEditor.tsx: "Max" 1…10, "Cooldown h" 0…48).
    if "max_concurrent_events" in value:
        if not _whole_in(value["max_concurrent_events"], *_EVENT_MAX_CONCURRENT):
            raise ToolRefusal("'event_settings.max_concurrent_events' must be a whole "
                              "number %d…%d" % _EVENT_MAX_CONCURRENT)
        # Stored as the editor stores it (an int, never 2.0); the callers
        # check before they copy the sent value into the write body.
        value["max_concurrent_events"] = int(value["max_concurrent_events"])
    if "event_cooldown_hours" in value:
        # The editor input is parseInt: whole game hours only.
        if not _whole_in(value["event_cooldown_hours"], *_EVENT_COOLDOWN_H):
            raise ToolRefusal("'event_settings.event_cooldown_hours' must be a whole "
                              "number %d…%d (game hours)" % _EVENT_COOLDOWN_H)
        value["event_cooldown_hours"] = int(value["event_cooldown_hours"])
    if "stat_effects" in value:
        effects = value["stat_effects"]
        if not isinstance(effects, dict):
            raise ToolRefusal("'event_settings.stat_effects' must be an object "
                              "{category: {stat: amount}}")
        keys = _stat_keys()
        for cat, eff in effects.items():
            if cat not in cats:
                raise ToolRefusal(f"'event_settings.stat_effects' category {cat!r} must be "
                                  f"one of: " + ", ".join(cats))
            if not isinstance(eff, dict):
                raise ToolRefusal(f"'event_settings.stat_effects.{cat}' must be an object "
                                  f"{{stat: amount}}")
            for stat, amount in eff.items():
                if stat not in keys:
                    raise ToolRefusal(f"'event_settings.stat_effects.{cat}': stat {stat!r} "
                                      f"must be one of: " + (", ".join(keys) or "none"))
                if not _whole_in(amount, -100, 100):
                    raise ToolRefusal(f"'event_settings.stat_effects.{cat}.{stat}' must be "
                                      f"a whole number -100…100")
    _refuse_rewritten("event_settings", value, _sanitize_event_settings(value))


#: The keys npc_spawn.normalize_slot stores.
_SLOT_KEYS = {"role", "template", "count_min", "count_max", "briefing", "room",
              "when", "radius_m", "character"}


def _check_npc_slots(value: Any, room_ids: Optional[Dict[str, str]]) -> None:
    """npc_slots of a place: nothing normalize_slots would rewrite (duplicate
    role, counts out of range, unusable when / radius_m); a slot's room is a
    STORED room id of the place (``room_ids`` id -> name; None on create — the
    ids are minted by the create writer); a bound character is an existing
    temporary NPC. An unusable when / count / radius_m is refused here with
    its own wording, BEFORE normalize_slots runs (which would log a warning
    for it and rewrite it)."""
    from app.core.npc_spawn import SLOT_COUNT_MAX, normalize_slots
    from app.core.npc_windows import normalize_when
    from app.models.character import character_row_exists, is_temporary_npc
    if not isinstance(value, list):
        raise ToolRefusal("'npc_slots' must be a list of slot objects")
    for i, slot in enumerate(value):
        if not isinstance(slot, dict):
            raise ToolRefusal(f"'npc_slots[{i}]' must be an object")
        _only_keys(slot, _SLOT_KEYS, f"npc_slots[{i}]")
        if not isinstance(slot.get("role"), str) or not slot["role"].strip():
            raise ToolRefusal(f"'npc_slots[{i}]' needs a non-empty 'role'")
        _check_slot_values(slot, f"npc_slots[{i}]", SLOT_COUNT_MAX, normalize_when)
    _refuse_rewritten("npc_slots", value, normalize_slots(value))
    for i, slot in enumerate(value):
        room = str(slot.get("room") or "")
        if room:
            if room_ids is None:
                raise ToolRefusal(f"'npc_slots[{i}].room': room ids exist only after the "
                                  f"place is created — add the slot's room with "
                                  f"update_location")
            if room not in room_ids:
                raise ToolRefusal(f"'npc_slots[{i}].room' must be a room id of this place: "
                                  + (", ".join(f'{rid} "{n}"' for rid, n in room_ids.items())
                                     or "none"))
        tpl = slot.get("template")
        if tpl not in (None, ""):
            names = _npc_template_names()
            if not isinstance(tpl, str) or tpl not in names:
                raise ToolRefusal(f"'npc_slots[{i}].template' must be a character "
                                  f"template: " + (", ".join(names) or "none")
                                  + ' ("" = the NPC pipeline\'s default)')
        who = str(slot.get("character") or "")
        if who and not (character_row_exists(who) and is_temporary_npc(who)):
            raise ToolRefusal(f"'npc_slots[{i}].character' {who!r} is no existing "
                              f"temporary NPC")


def _slot_number(value: Any) -> Optional[float]:
    """A finite JSON number (never a bool or a numeric string), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _check_slot_values(slot: Dict[str, Any], where: str, count_max_bound: int,
                       normalize_when: Any) -> None:
    """when / count_min / count_max / radius_m of one slot, each refused with
    its own wording (an absent or null value is the slot default)."""
    when = slot.get("when")
    if when not in (None, "") and not (isinstance(when, str) and normalize_when(when)):
        raise ToolRefusal(f"'{where}.when' must be \"\" (always), \"day\", \"night\" or a "
                          f"game-time span \"HH:MM-HH:MM\" — got {when!r}")
    counts: Dict[str, float] = {}
    for key in ("count_min", "count_max"):
        if slot.get(key) is None:
            continue
        num = _slot_number(slot[key])
        if num is None or num != int(num) or not 0 <= num <= count_max_bound:
            raise ToolRefusal(f"'{where}.{key}' must be a whole number 0…{count_max_bound} "
                              f"— got {slot[key]!r}")
        counts[key] = num
    # normalize_slot's defaults: count_min 1, count_max max(1, count_min).
    low = counts.get("count_min", 1)
    if "count_max" in counts and counts["count_max"] < low:
        raise ToolRefusal(f"'{where}.count_max' must not be below count_min ({_g(low)}"
                          + ("" if "count_min" in counts else ", its default")
                          + f") — got {_g(counts['count_max'])}")
    if slot.get("radius_m") is not None:
        radius = _slot_number(slot["radius_m"])
        if radius is None or radius < 0:
            raise ToolRefusal(f"'{where}.radius_m' must be a number ≥ 0 (metres; 0 = the "
                              f"rooms) — got {slot['radius_m']!r}")


def _npc_template_names() -> List[str]:
    """The character templates a slot may name (the selectable ones)."""
    from app.models.character_template import list_templates
    return sorted(t["name"] for t in list_templates("character"))


def _slot_room_ids(rooms: List[Dict[str, Any]]) -> Dict[str, str]:
    """The room ids a slot may name: every room with an id except the
    reserved ones (the ground and the storey corridors, ids "__…" — the
    corridor sync may drop a corridor on its own)."""
    return {str(r.get("id")): str(r.get("name") or r.get("id"))
            for r in rooms if isinstance(r, dict) and r.get("id")
            and not str(r.get("id")).startswith("__")}


def _check_location_extras(data: Dict[str, Any]) -> None:
    """Value checks of the editor's extra fields that need no stored place
    (npc_slots is checked by the tools, which know the room ids)."""
    for key in ("knowledge_item_id", "default_door_prop_id"):
        _str(data, key)
    if "stat_rates" in data:
        _check_stat_rates(data["stat_rates"], "stat_rates")
    if "event_settings" in data:
        _check_event_settings(data["event_settings"])
    if "chattiness" in data:
        c = data["chattiness"]
        if not (c == "" or (_is_num(c) and 0 <= c <= 1)):
            raise ToolRefusal("'chattiness' must be a number 0…1 (\"\" = the world value)")
    if "knowledge_item_id" in data:
        from app.models.inventory import get_item
        v = data["knowledge_item_id"]
        if v != "" and (v != v.strip() or not get_item(v)):
            raise ToolRefusal(f"'knowledge_item_id': no item {v!r} (\"\" = none)")
    if "default_door_prop_id" in data:
        from app.core.props import is_door_prop, read_sidecar, safe_prop_id
        v = data["default_door_prop_id"]
        if v != "" and (safe_prop_id(v) != v
                        or not is_door_prop(read_sidecar(v, read_only=True))):
            doors = _door_prop_ids()
            raise ToolRefusal("'default_door_prop_id' must be a door prop: "
                              + (", ".join(doors[:20]) or "none")
                              + (" …" if len(doors) > 20 else "")
                              + ' ("" = none; list_catalog door_props)')


def _check_room_extras(room: Dict[str, Any], what: str) -> None:
    from app.core.map3d_sanitize import sanitize_ambience
    if "room_type" in room and room["room_type"] != "":
        types = _room_type_ids()
        if room["room_type"] not in types:
            raise ToolRefusal("'room_type' must be one of: " + ", ".join(types)
                              + ' ("" = none) — see list_catalog room_types')
    if "stat_rates" in room:
        _check_stat_rates(room["stat_rates"], f"{what}.stat_rates")
    if "ambience" in room:
        amb = room["ambience"]
        if not isinstance(amb, dict):
            raise ToolRefusal(f"'{what}.ambience' must be an object {{daylight, tint?}}")
        _only_keys(amb, {"daylight", "tint"}, f"{what}.ambience")
        # {} clears the ambience: sanitize_ambience drops it (= the default
        # light), and a kept room's merge carries the {} to the writer.
        if amb:
            _refuse_rewritten(f"{what}.ambience", amb, sanitize_ambience(amb))


def _expected_extra(key: str, value: Any) -> Any:
    """What the location writers store for an accepted extra value (None =
    the key is absent) — the read-back of _verify_extras."""
    if key == "chattiness":
        return None if value == "" else float(value)
    if key == "npc_slots":
        from app.core.npc_spawn import normalize_slots
        return normalize_slots(value) or None
    if key == "stat_rates":
        from app.core.map3d_sanitize import _sanitize_stat_rates
        return _sanitize_stat_rates(value)
    if key == "event_settings":
        from app.core.map3d_sanitize import _sanitize_event_settings
        return _sanitize_event_settings(value)
    return value


def _verify_extras(lid: str, body: Dict[str, Any]) -> None:
    """Raise (inside step.writing) when an accepted extra field was not
    stored as the writer's sanitizer would keep it."""
    from app.models.world import get_location_by_id
    loc = get_location_by_id(lid) or {}
    for key in _LOC_EXTRA:
        if key in body and loc.get(key) != _expected_extra(key, body[key]):
            raise RuntimeError(f"{key} was not stored as sent (got {loc.get(key)!r})")


#: The room keys of the location editor read back by _verify_room_extras.
_ROOM_EXTRA = ("room_type", "ambience", "stat_rates", "image_prompt_building")


def _verify_room_extras(lid: str, sent_rooms: List[Dict[str, Any]],
                        old_ids: set) -> None:
    """Raise (inside step.writing) when a SENT room extra was not stored as
    the writer's sanitizer keeps it. A sent room with an id is matched by id,
    a new one by name among the rooms the write added (ids not in old_ids)."""
    from app.core.map3d_sanitize import _sanitize_stat_rates, sanitize_ambience
    from app.models.world import get_location_by_id
    stored = [r for r in (get_location_by_id(lid) or {}).get("rooms") or []
              if isinstance(r, dict)]
    used: set = set()
    for sent in sent_rooms:
        rid = str(sent.get("id") or "")
        # Two new rooms may share a name: each takes the next unused one.
        room = next((r for r in stored if id(r) not in used and (
            str(r.get("id") or "") == rid if rid else
            (r.get("name") == sent.get("name")
             and str(r.get("id") or "") not in old_ids))), None)
        if room is not None:
            used.add(id(room))
        keys = [k for k in _ROOM_EXTRA if k in sent]
        if not keys:
            continue
        if room is None:
            raise RuntimeError(f'room {rid or sent.get("name")!r} was not stored')
        for key in keys:
            value = sent[key]
            if key == "ambience":
                want = sanitize_ambience(value)
            elif key == "stat_rates":
                want = _sanitize_stat_rates(value)
            else:
                want = value
            if room.get(key) != want:
                raise RuntimeError(f"room {room.get('id')} {key} was not stored as "
                                   f"sent (got {room.get(key)!r})")


def _check_name_length(value: Optional[str], what: str) -> None:
    if value is not None and len(value) > MAX_NAME_CHARS:
        raise ToolRefusal(f"{what} is {len(value)} characters long — "
                          f"at most {MAX_NAME_CHARS}")


def _drop_derived_plan_width(data: Dict[str, Any], derived: float) -> Dict[str, Any]:
    """``map3d.plan_width_m`` is computed by the writer from the boundary
    (world_geometry.polygon_plan_width_m), never an input. A value sent back
    unchanged — the stored map3d echoed — is dropped; any other value is
    refused with the derived width, so the agent learns where the size comes
    from. ``derived`` is the width the write would store (0 = no outline).
    Returns ``data`` itself or a copy without the key."""
    m3 = data.get("map3d")
    if not isinstance(m3, dict) or "plan_width_m" not in m3:
        return data
    sent = m3["plan_width_m"]
    ok = (sent is None or (isinstance(sent, (int, float)) and not isinstance(sent, bool)
                           and derived > 0 and abs(float(sent) - derived) <= 0.01))
    if not ok:
        raise ToolRefusal(
            "map3d.plan_width_m is derived by the writer from map3d.boundary "
            + (f"(here {_g(derived)} m)" if derived > 0 else "(this place has no outline)")
            + " — omit it; change the size through the boundary")
    out = dict(data)
    out["map3d"] = {k: v for k, v in m3.items() if k != "plan_width_m"}
    return out


def _stored_map3d(lid: str) -> Dict[str, Any]:
    """The stored map3d of a place ({} when the place or its map3d is missing).
    Read without the write lock: callers use it for pre-checks of keys that
    are dropped, never written."""
    from app.models.world import get_location_by_id
    m3 = (get_location_by_id(lid) or {}).get("map3d")
    return m3 if isinstance(m3, dict) else {}


def _stored_plan_width(stored_m3: Dict[str, Any]) -> float:
    """The plan width the stored outline yields (0.0 without one)."""
    from app.core.world_geometry import polygon_plan_width_m
    boundary = stored_m3.get("boundary")
    if boundary is None:
        return 0.0
    return float(polygon_plan_width_m(boundary) or 0.0)


def _drop_map3d_echo(lid: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    """update_location: the map3d an agent read and sends back must not be
    refused for keys it cannot write. A floor-plan or editor key
    (_MAP3D_PLAN_KEYS / _MAP3D_EDITOR_KEYS) equal to the stored value is
    dropped — a changed one stays and is refused by _check_location_fields
    with its pointer; ``plan_width_m`` goes through _drop_derived_plan_width.
    A map3d left empty stays an empty merge (a no-op for the map3d).
    Returns ``patch`` itself or a copy."""
    m3 = patch.get("map3d")
    if not isinstance(m3, dict):
        return patch
    echo_keys = [k for k in (*_MAP3D_PLAN_KEYS, *_MAP3D_EDITOR_KEYS, *_MAP3D_HULL_KEYS) if k in m3]
    if not echo_keys and "plan_width_m" not in m3:
        return patch
    stored = _stored_map3d(lid)
    out = dict(patch)
    if "plan_width_m" in m3:
        if m3.get("boundary") is not None:
            derived = _derived_plan_width(("map3d.boundary", m3["boundary"]))
        else:
            derived = _stored_plan_width(stored)
        out = _drop_derived_plan_width(out, derived)
    new_m3 = {k: v for k, v in out["map3d"].items()
              if not (k in echo_keys and k in stored and stored[k] == v)}
    out["map3d"] = new_m3
    return out


def _derived_plan_width(*rings: Tuple[str, Any]) -> float:
    """The plan width of the first given outline as (key, ring) — a malformed
    one is refused under its key; 0.0 when none is given."""
    from app.core.world_geometry import polygon_plan_width_m
    for key, ring in rings:
        if ring is not None:
            return float(polygon_plan_width_m(_ring(ring, key)) or 0.0)
    return 0.0


_ACTIVITIES_REFUSAL = (
    "'activities' is not a field — activities are free text: describe "
    "what people do here in 'activity_hint' (the place's or a room's)"
)
_ROOM_LAYOUT_REFUSAL = (
    "'layout' is read-only here — set_room_layout writes floor plans, "
    "place/move/remove_room_prop the props"
)


def _drop_rooms_echo(lid: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    """update_location: a room entry may echo the stored room's ``layout`` and
    ``activities`` (same room id), or ``activities: []`` on a new room — drop
    those unchanged values silently before validation. A changed ``layout`` or
    changed/non-empty-new ``activities`` stays and is refused by
    :func:`_check_location_fields`."""
    rooms = patch.get("rooms")
    if not isinstance(rooms, list):
        return patch
    if not any(isinstance(r, dict) and ("layout" in r or "activities" in r)
               for r in rooms):
        return patch
    from app.models.world import get_location_by_id
    loc = get_location_by_id(lid) or {}
    by_id = {str(r.get("id")): r for r in (loc.get("rooms") or [])
             if isinstance(r, dict) and r.get("id")}
    new_rooms: List[Any] = []
    for room in rooms:
        if not isinstance(room, dict):
            new_rooms.append(room)
            continue
        rid = str(room.get("id") or "").strip()
        stored = by_id.get(rid) if rid else None
        cleaned = dict(room)
        if stored is not None:
            if ("layout" in cleaned and "layout" in stored
                    and cleaned["layout"] == stored["layout"]):
                cleaned.pop("layout")
            if ("activities" in cleaned
                    and cleaned["activities"] == stored.get("activities", [])):
                cleaned.pop("activities")
        else:
            if "activities" in cleaned and cleaned["activities"] == []:
                cleaned.pop("activities")
        new_rooms.append(cleaned)
    out = dict(patch)
    out["rooms"] = new_rooms
    return out


def _check_location_fields(data: Dict[str, Any], what: str,
                           creating: bool = False) -> None:
    """Whitelist + type check of a location body (create data / update patch).
    Room ids: never twice in one list; on create never a reserved "__" id
    (ground and corridors belong to the server)."""
    if "activities" in data:
        raise ToolRefusal(_ACTIVITIES_REFUSAL)
    _only_keys(data, _LOC_KEYS, what)
    for key in _LOC_STR:
        _str(data, key)
    _check_name_length(_str(data, "name"), "'name'")
    for key in _LOC_BOOL:
        _bool(data, key)
    for key in _LOC_INT:
        value = _num(data, key)
        if value is not None and value != int(value):
            raise ToolRefusal(f"'{key}' must be a whole number")
    _check_location_values(data)
    _check_location_extras(data)
    if data.get("map3d") is not None:
        m3 = data["map3d"]
        if not isinstance(m3, dict):
            raise ToolRefusal("'map3d' must be an object")
        for key in sorted(m3):
            if key in _MAP3D_PLAN_KEYS:
                raise ToolRefusal(f"map3d.{key} is part of the floor plan — use "
                                  f"set_room_layout (read_manual layout)")
            if key == "open_ground":
                raise ToolRefusal("open_ground is a field of the place, beside map3d: "
                                  '{"open_ground": true}')
            if key in _MAP3D_EDITOR_KEYS:
                raise ToolRefusal(f"map3d.{key} is set in the floor-plan editor")
            if key in _MAP3D_HULL_KEYS:
                raise ToolRefusal(f"map3d.{key} is set by build_hull — use build_hull")
        _only_keys(m3, _MAP3D_KEYS, "map3d")
        if m3.get("boundary") is not None:
            _ring(m3["boundary"], "map3d.boundary")
        if m3.get("window_glow") is not None:
            _window_glow_arg(m3["window_glow"], "map3d.window_glow")
    if data.get("rooms") is not None:
        rooms = data["rooms"]
        if not isinstance(rooms, list):
            raise ToolRefusal("'rooms' must be a list of room objects")
        for i, room in enumerate(rooms):
            if not isinstance(room, dict):
                raise ToolRefusal(f"rooms[{i}] must be an object")
            if "activities" in room:
                raise ToolRefusal(f"rooms[{i}]: {_ACTIVITIES_REFUSAL}")
            if "layout" in room:
                raise ToolRefusal(f"rooms[{i}]: {_ROOM_LAYOUT_REFUSAL}")
            _only_keys(room, _ROOM_KEYS, f"rooms[{i}]")
            try:
                for key in _ROOM_STR:
                    _str(room, key)
                for key in _ROOM_BOOL:
                    _bool(room, key)
                _check_name_length(_str(room, "name"), "'name'")
                _one_of(room, "decency", _DECENCY)
                _one_of(room, "indoor", _INDOOR)
                _check_room_extras(room, f"rooms[{i}]")
            except ToolRefusal as exc:
                raise ToolRefusal(f"rooms[{i}]: {exc}")
        seen: Dict[str, int] = {}
        for i, room in enumerate(rooms):
            rid = str(room.get("id") or "").strip()
            if not rid:
                continue
            if rid in seen:
                raise ToolRefusal(f"rooms[{i}] repeats the id {rid!r} of rooms[{seen[rid]}] "
                                  f"— every room needs its own id (omit it for a new room)")
            seen[rid] = i
            if creating and rid.startswith("__"):
                raise ToolRefusal(f"rooms[{i}]: the id {rid!r} is reserved for the "
                                  f"server — omit the id")


#: The map3d flags open ground stands for (map3d_sanitize._sanitize_map3d).
_OPEN_GROUND_FLAGS = ("open_ground", "area_model", "area_detail")


def _take_open_ground(body: Dict[str, Any], stored: Optional[Dict[str, Any]] = None) -> None:
    """The place field "open_ground" moved into the body's map3d. False clears
    the area flags too, but only when open ground had set them — an area model
    chosen in the floor-plan editor stays."""
    value = body.pop("open_ground", None)
    if value is None:
        return
    if value:
        patch: Dict[str, Any] = {"open_ground": True}
    elif (stored or {}).get("open_ground"):
        patch = {key: False for key in _OPEN_GROUND_FLAGS}
    else:
        return
    body["map3d"] = {**(body.get("map3d") or {}), **patch}


def _open_ground_default(body: Dict[str, Any]) -> Optional[str]:
    """create_location: an outdoor place without an indoor room is open ground
    unless the call says otherwise (Paket 6 D2). Returns the warning for an
    outdoor place that stays a wall, else None."""
    if body.get("indoor") != "outdoor":
        return None
    if body.get("open_ground") is None and not any(
            r.get("indoor") == "indoor" for r in body.get("rooms") or []):
        body["open_ground"] = True
    if body.get("open_ground"):
        return None
    return ("outdoor place without open_ground: its outline is a wall for check_enclosure "
            "and for routes")


def _open_ground_text(loc: Dict[str, Any]) -> str:
    """" · open ground" of a place anybody may cross, " · open ground (fenced)"
    when gates take that back, else ""."""
    from app.core.world_geometry import is_open_ground
    m3 = loc.get("map3d")
    if not isinstance(m3, dict) or not m3.get("open_ground"):
        return ""
    return " · open ground" + ("" if is_open_ground(loc) else " (fenced)")


def _map3d_dropped(sent: Dict[str, Any], merged: Dict[str, Any]) -> List[str]:
    """The sent map3d keys whose (non-empty) value the writer's sanitizer
    would drop — refused instead of silently losing the stored value."""
    from app.core.map3d_sanitize import _sanitize_map3d
    clean = _sanitize_map3d(merged)
    return sorted(k for k, v in sent.items()
                  if k not in clean and v not in (None, False, "", [], {}))


def _refuse_boundary_under_gates(sent: Dict[str, Any], stored: Any) -> None:
    """A gate names a side of the boundary by its number, so another boundary would leave the stored gates on other
    sides. The map route refuses it too (``world_ops._placement_change``); the gates belong to set_room_layout."""
    from app.core.map3d_sanitize import _sanitize_map3d
    stored = stored if isinstance(stored, dict) else {}
    if "boundary" not in sent or not stored.get("boundary_openings"):
        return
    ring = _sanitize_map3d({"boundary": sent["boundary"]}).get("boundary")
    if ring != _sanitize_map3d({"boundary": stored.get("boundary")}).get("boundary"):
        raise ToolRefusal(
            "this place is fenced: its gates (boundary_openings) name the sides of the stored boundary — clear them "
            "first (set_room_layout with boundary_openings []), then change the boundary, then set the gates again")


def _refuse_map3d_dropped(sent: Dict[str, Any], merged: Dict[str, Any]) -> None:
    dropped = _map3d_dropped(sent, merged)
    if dropped:
        raise ToolRefusal("map3d value(s) not valid and would be dropped: "
                          + ", ".join(dropped) + " — check their shape "
                          "(read_manual locations)")


def _drop_none(body: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of a location body without the keys the model sent as JSON null
    (also inside each room and map3d). Models emit null for "empty"; the core
    writers call .strip() on what they get, so a kept None would crash a
    writer AFTER the row was stored. null means "not given"."""
    out = {k: copy.deepcopy(v) for k, v in body.items() if v is not None}
    if isinstance(out.get("rooms"), list):
        out["rooms"] = [{k: v for k, v in r.items() if v is not None}
                        if isinstance(r, dict) else r for r in out["rooms"]]
    if isinstance(out.get("map3d"), dict):
        out["map3d"] = {k: v for k, v in out["map3d"].items() if v is not None}
    if isinstance(out.get("npc_slots"), list):
        out["npc_slots"] = [{k: v for k, v in s.items() if v is not None}
                            if isinstance(s, dict) else s for s in out["npc_slots"]]
    return out


#: Farthest a place may stand from the origin (metres) — a sanity bound
#: against a model writing 1e12; far beyond any world the editor builds.
MAX_COORD_M = 100_000.0


def _coord(args: Dict[str, Any], key: str, required: bool = False) -> Optional[float]:
    value = _num(args, key, required)
    if value is not None and abs(value) > MAX_COORD_M:
        raise ToolRefusal(f"'{key}' {_g(value)} is far outside any world "
                          f"(limit ±{_g(MAX_COORD_M)} m)")
    return value


def _normalize_rooms(rooms: List[Dict[str, Any]]) -> None:
    """The image-prompt normalisation of today's World Dev location apply:
    the model writes "image_prompt", the system reads "image_prompt_day"."""
    for room in rooms:
        if "image_prompt" in room and "image_prompt_day" not in room:
            room["image_prompt_day"] = room.pop("image_prompt")
        else:
            room.pop("image_prompt", None)
        room.setdefault("image_prompt_night", "")


def _window_glow_arg(raw: Any, path: str = "window_glow") -> Dict[str, Any]:
    """The STRICT check of a lit-windows override (Paket 3) — {} removes it."""
    from app.core import window_glow
    try:
        window_glow.check(raw, path)
    except ValueError as exc:
        raise ToolRefusal(f"{exc} — read_manual{{lights}}") from None
    return raw
