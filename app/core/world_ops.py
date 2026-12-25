"""World-domain operations behind app/routes/world.py.

Logic moved 1:1 out of the route handlers (code-review section 5b); the
routes remain thin HTTP adapters (auth, request parsing, response types).
HTTPExceptions that were embedded mid-logic moved along unchanged.
"""
from app.imagegen.selection import is_generator_backend

import asyncio
import hashlib
import json
import math
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from fastapi import HTTPException
from pathlib import Path
from typing import (Any, Callable, Dict, Iterator, List, NamedTuple, Optional, Tuple,
                    TYPE_CHECKING)
from app.core.log import get_logger
from app.core import avatar_reports, scene_recipe, variant_pictures, write_gate
from app.core.play_origin import without_marks
from app.core.scatter_curves import curve_map, tessellate
from app.core.world_geometry import polygon_plan_width_m, polygon_signed_area
from app.imagegen.base import BackendBusyError, MediaGenerationDisabled
from app.imagegen.edit_prompt import with_role_sentence

if TYPE_CHECKING:  # type-only — the composer is imported where it is used
    from app.core.prompt_compose import ShapeHint

logger = get_logger("world")

from app.models.world import (
    GROUND_ROOM_ID, is_floor_room, valid_entry_room,
    list_locations, add_location, location_visible_to_character,
    visibility_context,
    rename_location, resolve_location, get_location_by_id,
    get_background_path, get_background_file_path,
    get_background_images, remove_background_image,
    get_gallery_dir, list_gallery_images,
    save_gallery_prompt, get_all_gallery_prompts,
    set_gallery_image_room, get_gallery_image_rooms, remove_gallery_image_room,
    set_gallery_image_type, get_gallery_image_types, remove_gallery_image_type,
    set_gallery_image_meta, get_gallery_image_metas,
    get_room_by_id, prompts_of,
    toggle_background_image,
    clear_room_prompt_changed, clear_location_prompt_changed)


_LOCATION_GONE = "The location was removed while the image was rendered"


def _new_image_name() -> str:
    """Time and a random part: writers that waited at the write gate together store in the same second."""
    return f"{int(time.time())}_{uuid.uuid4().hex[:6]}.png"


# === Rooms of a location, as the avatar sees them ===

def build_avatar_rooms(avatar: str, location: Optional[Dict[str, Any]],
                       lang: str = "") -> List[Dict[str, Any]]:
    """The rooms of ``location`` with the lock state for ONE avatar.

    Entry: ``{id, name, is_entry, is_ground, is_floor, level, enterable,
    reason}``. ``is_ground`` marks the location's ground so a client can label
    it without knowing the reserved id — it is a room like any other:
    addressed by this id, entered through ``/play/enter-room``, and CHECKED
    like any other, so a rule may lock it too. ``is_floor`` marks the corridor
    of a storey the same way (spec 2026-09-09-etagen-flur § 3.3), and
    ``level`` names the storey a room stands on: the layout level, 0 for the
    ground, ``None`` for a room without a layout. The client is told the
    storey instead of deriving it — a room with no geometry has none to
    derive it from.

    ``enterable`` comes from the same ``check_access`` that route refuses
    with, so a room the UI offers and a room the server accepts can never
    drift apart; ``reason`` is the rule's own message and empty when the room
    is open. Per avatar and changing with events, therefore NEVER part of the
    signature-cached scene recipe (plan-betreten-und-tueren.md § 5).
    """
    from app.models.rules import check_access
    from app.models.world import (
        GROUND_ROOM_ID, floor_room_display_name, floor_room_level,
        get_entry_room_id, get_ground_name)

    loc_id = (location or {}).get("id", "") or ""
    entry_id = get_entry_room_id(location) if location else ""
    out: List[Dict[str, Any]] = []
    for room in ((location.get("rooms") if location else None) or []):
        rid = room.get("id", "") or ""
        name = room.get("name", "") or ""
        floor_lv = floor_room_level(rid)
        if rid == GROUND_ROOM_ID and not name.strip():
            # The ground room may stay unnamed — then it falls back to the
            # same translated word in every location. A name of blanks is no
            # name, exactly as ``get_ground_name`` reads it.
            name = get_ground_name(loc_id, lang)
        elif floor_lv is not None:
            # Same for a corridor, and the fallback lives in ONE place: the
            # author's name if there is one, else the translated default of
            # its storey — never the reserved id.
            name = floor_room_display_name(room, lang)
        lay = room.get("layout") if isinstance(room.get("layout"), dict) else None
        if rid == GROUND_ROOM_ID:
            level: Optional[int] = 0
        elif floor_lv is not None:
            level = floor_lv
        elif lay:
            level = int(lay.get("level") or 0)
        else:
            level = None
        enterable, reason = check_access(avatar, loc_id, room_id=rid)
        out.append({"id": rid, "name": name, "is_entry": rid == entry_id,
                    "is_ground": rid == GROUND_ROOM_ID,
                    "is_floor": floor_lv is not None, "level": level,
                    "enterable": enterable, "reason": reason})
    return out


# === Locations ===

def conditions_pass(conditions: Any, character_name: str,
                    location_id: str) -> bool:
    """Do ALL authored conditions hold for this character (AND semantics)?

    Takes a list or a single string; an empty entry is skipped, an empty list
    passes. Used for both ``visible_when`` and ``accessible_when`` — the map
    filter and the entry gate must read the same field the same way, and the
    travel route reads it as the ENTRY gate (``accessible_when`` is a wall,
    not a hint: backend-status-3d.md, commit bdd8598). Public because that
    consumer lives in another module.
    """
    from app.core.activity_engine import evaluate_condition
    if not conditions:
        return True
    if isinstance(conditions, str):
        conditions = [conditions]
    for c in conditions:
        if not c:
            continue
        ok, _ = evaluate_condition(str(c), character_name, location_id)
        if not ok:
            return False
    return True


def _without_hidden_placements(loc: Dict[str, Any]) -> Dict[str, Any]:
    """The location as a player may see it: hidden placements and discovery
    metadata removed. Copies only what it changes (the location list is a
    shared cache), so a world without hidden items costs nothing."""
    rooms = loc.get("rooms") or []
    if not any(p.get("hidden") or "discovery_difficulty" in p or "found_by" in p
               for room in rooms for p in (room.get("items") or [])):
        return loc
    out = dict(loc)
    out["rooms"] = [
        dict(room, items=[{k: v for k, v in p.items()
                           if k not in ("discovery_difficulty", "found_by")}
                          for p in room["items"] if not p.get("hidden")])
        if room.get("items") else room
        for room in rooms]
    return out


def location_names() -> Dict[str, Any]:
    """Every place with its rooms, id and name alone."""
    return {"locations": [
        {"id": loc.get("id", ""), "name": loc.get("name", ""),
         "rooms": [{"id": room.get("id", ""), "name": room.get("name", "")} for room in loc.get("rooms") or []]}
        for loc in list_locations()]}


def build_locations_payload(character_name: str, *, is_admin: bool = False) -> Dict[str, Any]:
    """List locations from a character's point of view.

    If ``character_name`` is set, locations with ``visible_when``/
    ``accessible_when`` are filtered against the character inventory/state.
    Invisible locations (visible_when fails) are removed; inaccessible
    locations (accessible_when fails) get an ``accessible: false`` flag.
    Without ``character_name`` location conditions are unfiltered. Hidden
    placements and discovery metadata are only included for an admin.
    """
    locations = list_locations()
    if not is_admin:
        locations = [_without_hidden_placements(loc) for loc in locations]

    if character_name:
        filtered = []
        for loc in locations:
            loc_id = loc.get("id", "")
            vw = loc.get("visible_when") or []
            if vw and not conditions_pass(vw, character_name, loc_id):
                continue  # location not visible
            aw = loc.get("accessible_when") or []
            loc["accessible"] = (conditions_pass(aw, character_name, loc_id)
                                 if aw else True)
            filtered.append(loc)
        locations = filtered

    for loc in locations:
        if is_admin:
            loc["revision"] = place_revision(loc)
        without_marks(loc)
        loc_id = loc.get("id", "")
        loc["image_count"] = len(list_gallery_images(loc_id)) if loc_id else 0
    _enrich_locations(locations)
    return {"locations": locations}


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


# Only fields read from the detail response; geometry is supplied by worldmap.
VIEW_3D_FIELDS = (
    "id", "name", "description", "rooms", "entry_room", "terrain",
    "surface_kind", "map3d",
)
VIEW_3D_ROOM_FIELDS = ("id", "name", "layout")


def locations_rev() -> str:
    """Revision of the world-only 3D view, across worlds and server boots.

    Hashed: it goes out as an ETag to every player, and the raw form would
    carry the server's world.db path.
    """
    import hashlib
    from app.models import world
    from app.core.db import get_db_path
    from app.core.surface_textures import surface_lib_sig
    raw = f"{world.BOOT_EPOCH}:{get_db_path()}:{world.world_generation()}:{surface_lib_sig()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _enrich_locations(locations: List[Dict[str, Any]]) -> None:
    """Add shared boundary and surface hints without character or gallery IO."""
    from app.core.boundary_entry import fenced
    from app.core.surface_textures import library_kinds, resolve_terrain_kind
    from app.core.world_geometry import polygon_self_intersects
    known_kinds = library_kinds()
    for loc in locations:
        # Findings about the DRAWN boundary, for the surface that draws it
        # (contract v6 Nr. 1). The scene payload states the same thing in its
        # ``problems[]``, but a bare location — a pin with an outline and
        # nothing else — composes no scene at all, so the map editor would
        # never hear about a bow tie it just drew. Only set when non-empty:
        # an absent field is "nothing to report", one less thing to render.
        _m3 = loc.get("map3d")
        if isinstance(_m3, dict) and polygon_self_intersects(_m3.get("boundary")):
            loc["boundary_problems"] = ["boundary_self_intersection"]
        # True when the plot carries authored fence gates (boundary_openings).
        loc["fenced"] = fenced(loc)
        # The ground outside, resolved (plan-grundflaeche.md § 5): '' means
        # the terrain names no library entry — the renderers keep their
        # procedural ground for it and the editor marks the miss.
        loc["surface_kind"] = resolve_terrain_kind(loc.get("terrain"),
                                                   known_kinds)


def build_locations_payload_3d() -> Dict[str, Any]:
    """Project world locations to the exact client detail contract."""
    locations = list_locations()
    _enrich_locations(locations)
    projected = []
    for loc in locations:
        without_marks(loc)
        row = {field: loc.get(field) for field in VIEW_3D_FIELDS}
        # ``is_ground`` is DERIVED, never stored: it is how a client recognises
        # the location's ground (§ A13) — the reserved id stays the server's.
        # The figure placement draws a character standing there at its own
        # ``pos``, because the ground has no hull a client could place it on.
        row["rooms"] = [
            {**{field: room.get(field) for field in VIEW_3D_ROOM_FIELDS},
             "is_ground": room.get("id") == GROUND_ROOM_ID}
            for room in loc.get("rooms", [])
        ]
        projected.append(row)
    return {"locations": projected}


# === Worldmap payload (player map panel + 3D client) ===

def _place_payload(name: str, profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The worldmap's ``place`` block: the held place validated against the
    room's inventory, reduced to what a renderer needs (id, slot, the
    slot's metre point, facing, room). None when the character holds none.
    It carries no clip clock: a furniture scene's clock rides on its run's
    ORDER (``scene`` block, § A11b, plan E5 decision 12)."""
    from app.core import places
    p = places.place_of(name, profile)
    if not p:
        return None
    return {"id": p["id"], "slot": p["slot"], "x": p["x"], "z": p["z"],
            "facing": p.get("facing"), "room_id": p["room_id"]}


#: ``name -> (cheap change token, model signature, selected path)`` for
#: :func:`_model_signature`. Process-local and unbounded by design: it holds
#: one short tuple per character of the world.
_MODEL_SIG_CACHE = {}


def _model_signature(name: str, profile: Dict[str, Any]) -> str:
    """The signature of the mesh ``GET /characters/<name>/model3d`` would
    serve right now — ``""`` when the character has no mesh store at all.

    WHY IT IS IN THE WORLDMAP (review finding UI-3). The 3D client used to ask
    the model route for every character every 20 seconds, sequentially, only to
    compare this one string; the worldmap poll already carries exactly that
    pattern for the world (``terrain_sig`` / ``height_sig``). With the field
    here the client compares and asks only when it moved.

    IT IS THE ROUTE'S OWN ANSWER, not a second derivation:
    ``model3d.find_model3d_serving`` decides which file is served (exact
    state variant → neutral → nearest stored combination) and
    ``get_model3d_info`` reports its stem as ``model.signature``. This reads
    the same function and reports the same stem.

    WHAT KEEPS IT CHEAP. That function costs two profile loads, a directory
    walk and a stored manifest per candidate mesh — far too much for every
    character on a 3-second poll, and it would break the one-profile-per-
    character bound the worldmap loop was just brought down to
    (``scripts/smoke_worldmap_profile_loads.py``). So it runs only when a
    CHANGE TOKEN moved, and the token is built from what the loop already
    holds plus candidate file metadata:

    * the worn outfit and the image-modifier trigger state — the inputs of
      ``model_refs.current_outfit_state``, read straight out of the profile
      the loop loaded (``equipped_pieces``, ``equipped_items``, the free-text
      outfit fields a template without an outfit system renders, and
      ``status_effects``). Deliberately a SUPERSET: a status flag that changes
      nothing about the appearance costs one needless re-derivation, never a
      missed model.
    * ordered mesh and sidecar stat records (including fallback reference
      sidecars): in-place writes can change nearest-model selection without
      changing directory mtime. No mesh contents are read.
    * the storage directory, so a world switch cannot serve the previous
      world's answer for a character of the same name.
    """
    from app.models.character import get_character_dir
    try:
        model_dir = get_character_dir(name) / "model3d"
        from app.core.model3d import MODEL_EXTS
        dir_mtime = model_dir.stat().st_mtime_ns
        candidates = sorted(p for p in model_dir.iterdir() if p.suffix.lower() in MODEL_EXTS)
        watched = set(candidates)
        for candidate in candidates:
            watched.add(candidate.with_suffix(".json"))
            for kind in ("tpose", "tpose_animal"):
                watched.add(model_dir.parent / "model_refs" / f"{kind}_{candidate.stem}.json")
        records = []
        for candidate in sorted(watched):
            try:
                stat = candidate.stat()
                records.append((str(candidate), True, stat.st_size, stat.st_mtime_ns, stat.st_ino))
            except FileNotFoundError:
                records.append((str(candidate), False, 0, 0, 0))
    except (OSError, ValueError):
        _MODEL_SIG_CACHE.pop(name, None)
        return ""   # no mesh store -> nothing to report, and nothing to poll
    try:
        import json
        from app.core.paths import get_storage_dir
        token_parts = [str(get_storage_dir()), str(dir_mtime), json.dumps(records),
                       json.dumps(profile.get("equipped_pieces") or {},
                                  sort_keys=True, default=str),
                       json.dumps(profile.get("equipped_items") or [],
                                  sort_keys=True, default=str),
                       str(profile.get("outfit_description") or ""),
                       str(profile.get("outfit_worn")),
                       json.dumps(profile.get("status_effects") or {},
                                  sort_keys=True, default=str)]
        token = "\u0000".join(token_parts)
    except Exception as e:   # noqa: BLE001 — a poll may not fail on this
        logger.debug("model signature token for %s: %s", name, e)
        return ""
    cached = _MODEL_SIG_CACHE.get(name)
    if cached and cached[0] == token:
        return cached[1]
    try:
        from app.core.model3d import find_model3d_serving
        path, _match = find_model3d_serving(name)
        sig = path.stem if path else ""
    except Exception as e:   # noqa: BLE001
        logger.debug("model signature for %s: %s", name, e)
        return ""
    _MODEL_SIG_CACHE[name] = (token, sig, path)
    return sig


def _fog_inputs() -> Dict[str, dict]:
    """Read only the fields needed to decide NPC visibility, in one query."""
    import json
    from app.core.db import get_connection
    from app.models.character import json_or_null_sql
    profile, meta = json_or_null_sql("c.profile_json"), json_or_null_sql("s.meta")
    rows = get_connection().execute(
        "SELECT c.name, COALESCE(s.current_location, ''), "
        f"json_extract({profile}, '$.journey'), "
        f"COALESCE(json_extract({meta}, '$.movement_target'), "
        f"json_extract({profile}, '$.movement_target'), '') "
        "FROM characters c LEFT JOIN character_state s ON s.character_name = c.name"
    ).fetchall()
    out = {}
    for name, location, raw, target in rows:
        try:
            journey = json.loads(raw) if raw else None
        except (ValueError, TypeError):
            journey = None
        out[name] = {"current_location": location,
                     "journey": journey if isinstance(journey, dict) else None,
                     "movement_target": target}
    return out


def _visible_row(name, loc_id, pos, journey, ctx) -> bool:
    """The existing off-map, sight, location and explored-ground gates."""
    if not loc_id and pos is None:
        return False
    avatar, fogged, visible_ids, in_sight, under_veil = ctx
    if not loc_id:
        # Only a journey to a location bypasses sight.
        if (fogged and name != avatar
                and not (avatar and journey and journey.get("target"))
                and not in_sight(pos)):
            return False
    elif fogged and name != avatar and loc_id not in visible_ids:
        return False
    if name != avatar and under_veil(loc_id, pos):
        return False
    return True


def row_visibility_ctx(observer: str, *, show_all: bool = False,
                       observer_profile: Optional[Dict[str, Any]] = None,
                       avatar_snap: Optional[Dict[str, Any]] = None,
                       block: Optional["LocationBlock"] = None) -> tuple:
    """The context of the character-row gates (:func:`_visible_row`) for
    ``observer``: ``(avatar, fogged, visible_ids, in_sight, under_veil)``.

    ``visible_ids`` are the locations the observer's fog lets through (every
    location without a filter; an unplaced one always passes, it hides
    nothing; without an avatar nothing placed passes). Built ONCE per request
    — by the worldmap (which hands in the profile, position snapshot and
    location block it read anyway) and by ``GET /play/orders``
    (``motion_orders.orders_since``), so an order never passes a gate its
    figure's row would not."""
    from app.core.discovery import get_discovery_range_m
    from app.core.exploration import point_explored, seen_cells
    from app.models.character import (get_avatar_sync_snapshot, get_character_current_location,
                                      get_character_profile)
    avatar = (observer or "").strip()
    fogged = not show_all
    if observer_profile is None:
        observer_profile = get_character_profile(avatar) if avatar else {}
    if avatar_snap is None and avatar:
        avatar_snap = get_avatar_sync_snapshot(avatar)
    if block is None:
        block = _location_block()
    # The fog predicate runs once per placed location on a 3-second poll —
    # read the avatar's known_locations/inventory ONCE and hand them to the
    # predicate instead of letting it re-read them per location.
    vis_ctx = visibility_context(avatar) if (fogged and avatar) else None
    visible_ids = set()
    for loc, entry in block.rows:
        if (fogged and loc.get("pos_x") is not None and loc.get("pos_z") is not None
                and not (avatar and location_visible_to_character(avatar, loc, context=vis_ctx))):
            continue
        visible_ids.add(entry["id"])

    # How far the avatar sees OUT IN THE OPEN (E6, § A12). Deliberately the
    # SAME number that discovers a place by coming close to it
    # (app/core/discovery.py) — one "how far do I see outdoors" setting, not a
    # second one beside it; 0 switches sight off. Read once per request, like
    # the avatar's own point the distance is measured from.
    sight_m = get_discovery_range_m(avatar) if (fogged and avatar) else 0.0
    # The avatar's own point — read whenever there IS an avatar and a filter,
    # because the veil gate below needs it too (its near view), not only the
    # sight rule. `in_sight` therefore says out loud that a range of 0 is no
    # sight line instead of leaning on a `None` point to mean it.
    avatar_pos = avatar_snap["pos"] if (fogged and avatar_snap) else None

    def in_sight(p: Optional[Dict[str, float]]) -> bool:
        """Is a metre point within the avatar's sight range? False without a
        range (0 = off), without the avatar's own point, and for a character
        the map does not place — none of the three is a sight line."""
        if sight_m <= 0 or not (avatar_pos and p):
            return False
        return math.hypot(float(p["x"]) - float(avatar_pos["x"]),
                          float(p["z"]) - float(avatar_pos["z"])) <= sight_m

    # THE VEIL HIDES FIGURES, TOO (plan-fog-schleier-v2.md § 2). The 3D client
    # hazes over every 64 m cell the avatar has not explored — and a figure
    # drawn crisply on hazed ground would be exactly the leak the haze is
    # there to prevent, so the SERVER decides it: a character standing in an
    # unexplored cell does not reach the player payload at all. It is the
    # same knowledge filter as the rest of § A12, one step finer — where
    # `known_locations` says which PLACES the avatar knows, the exploration
    # memory says which GROUND it has seen.
    #
    # Three exceptions, and there are no others:
    #   * the avatar itself (it is never hidden from itself),
    #   * anybody in the avatar's own location — a room-mate is not seen
    #     across the map but stood next to, and the veil is a map effect,
    #   * a character the map does not place (no point): nothing to haze.
    # The near view rides in through `seen_cells` — see there for why the
    # stored memory alone would blink.
    seen: Optional[set] = None
    avatar_loc = ""
    if fogged and avatar:
        seen = seen_cells(avatar, avatar_pos)
        avatar_loc = get_character_current_location(avatar, profile=observer_profile) or ""

    def under_veil(loc_id: str, p: Optional[Dict[str, float]]) -> bool:
        """Is this character's ground still unexplored — and is it therefore
        under the haze? Always False without a filter or without an avatar;
        those two views have no veil to be under."""
        if seen is None:
            return False
        if loc_id and loc_id == avatar_loc:
            return False
        return not point_explored(seen, p)

    return (avatar, fogged, visible_ids, in_sight, under_veil)


class LocationBlock(NamedTuple):
    """The viewer-independent part of the worldmap's location block.

    ``rows`` = (stored location, finished payload entry) for EVERY location in
    ``list_locations()`` order, BEFORE the fog filter; ``name_by_id`` covers
    every location; ``world_bounds`` is the extent over all placed locations
    and all painted areas; ``areas`` are the areas the extent was read from.
    Shared between requests and never mutated; a caller that wants to change
    something copies it first.
    """
    rows: Tuple[Tuple[Dict[str, Any], Dict[str, Any]], ...]
    name_by_id: Dict[str, str]
    world_bounds: Optional[Dict[str, float]]
    areas: List[Dict[str, Any]]
    entry_geo: Dict[str, Dict[str, Any]]


# ONE block per process: (key, LocationBlock). The lock guards only reading
# and publishing the slot, never the build.
_loc_block_lock = threading.Lock()
_loc_block_cache: Optional[Tuple[tuple, LocationBlock]] = None
# Entry-geometry cache per (storage dir, location id) -> (scene key, geo),
# keyed on scene_recipe.scene_etag so unrelated world writes never recompose
# unchanged buildings and never touch scene_recipe._scene_cache.
_entry_geo_lock = threading.Lock()
_entry_geo_cache: Dict[Tuple[str, str], Tuple[str, Dict[str, Any]]] = {}
# Test hook (smoke race): runs after a build and before its publication.
_before_publish: Optional[Callable[[], None]] = None


def _build_location_block() -> LocationBlock:
    """Read every location and every painted area and build the block."""
    from app.core.boundary_entry import (entry_geometry, fenced,
                                         opening_world_frames)
    from app.core.paths import get_storage_dir
    from app.core.world_geometry import effective_boundary, local_to_world
    from app.models.terrain import list_areas

    rows: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    name_by_id: Dict[str, str] = {}
    entry_geo: Dict[str, Dict[str, Any]] = {}
    storage_key = str(get_storage_dir())
    live_layout_lids: set = set()
    # Map extent in metres over ALL placed locations AND all painted terrain
    # areas — computed BEFORE the fog filter, so the map keeps its extent no
    # matter how much of it is still dark. A location with a drawn boundary
    # contributes the axis-aligned box of that outline IN WORLD SPACE (the
    # § A1.1 pin transform, rotation included): the extent is a viewport
    # hint, not a collision volume.
    # A placed location WITHOUT a boundary has no area, so it stretches the
    # bounds by its centre point alone — the map extent never misses a
    # location it shows.
    _min_x = _min_z = _max_x = _max_z = None

    def _stretch(x0: float, x1: float, z0: float, z1: float) -> None:
        nonlocal _min_x, _max_x, _min_z, _max_z
        _min_x = x0 if _min_x is None else min(_min_x, x0)
        _max_x = x1 if _max_x is None else max(_max_x, x1)
        _min_z = z0 if _min_z is None else min(_min_z, z0)
        _max_z = z1 if _max_z is None else max(_max_z, z1)

    for loc in list_locations():
        lid = loc.get("id") or ""
        name_by_id[lid] = loc.get("name") or ""
        # ONE geometry source: the DRAWN boundary decides both the extent and
        # the width reported in the entry — never a second hand-parse of
        # map3d.plan_width_m (which would still answer for a location whose
        # outline was never drawn, i.e. one that has no area at all).
        _bd = effective_boundary(loc)
        if _bd is not None:
            _pts_w = [local_to_world(_lx, _lz, _bd[0], _bd[1], _bd[2])
                      for _lx, _lz in _bd[3]]
            _stretch(min(p[0] for p in _pts_w), max(p[0] for p in _pts_w),
                     min(p[1] for p in _pts_w), max(p[1] for p in _pts_w))
        elif loc.get("pos_x") is not None and loc.get("pos_z") is not None:
            _cx, _cz = float(loc["pos_x"]), float(loc["pos_z"])
            _stretch(_cx, _cx, _cz, _cz)
        # The boundary's bounding-box width is hoisted out of map3d: it is
        # the scale number every map client reads (loading radius, viewport,
        # backdrop), and none of them should have to dig for it. Derived
        # through the ONE rule the sanitizer stores it by, so the payload and
        # the stored field cannot disagree; None whenever there is no area.
        # The footprint travels with the row as a POLYGON, always (contract
        # v6 "Gebiete") — the DRAWN boundary or nothing. Since 2026-08-19 no
        # square is synthesized for a location that has none: it is then a
        # bare pin, and `boundary: null` is exactly that statement.
        _width = polygon_plan_width_m(_bd[3]) if _bd is not None else None
        _has_layout = any(
            isinstance(r, dict) and r.get("layout")
            for r in (loc.get("rooms") or [])
        )
        if _has_layout:
            live_layout_lids.add(lid)
            try:
                _etag = scene_recipe.scene_etag(loc, lid)
                with _entry_geo_lock:
                    _cached_geo = _entry_geo_cache.get((storage_key, lid))
                if _cached_geo is not None and _cached_geo[0] == _etag:
                    _geo = _cached_geo[1]
                else:
                    _scene, _scene_key = scene_recipe.compose_uncached(loc, lid)
                    _geo = entry_geometry(loc, _scene)
                    with _entry_geo_lock:
                        _entry_geo_cache[(storage_key, lid)] = (_scene_key, _geo)
            except Exception as e:
                logger.debug("entry_geometry failed for %s: %s", lid, e)
                _geo = {"doors": [], "rooms": [], "contour": []}
        else:
            _geo = {"doors": [], "rooms": [], "contour": []}
        entry_geo[lid] = _geo
        entry = {
            "id": lid,
            "name": loc.get("name") or "",
            "pos_x": loc.get("pos_x"),
            "pos_z": loc.get("pos_z"),
            "yaw_deg": float(loc.get("yaw_deg") or 0.0),
            "plan_width_m": _width,
            "boundary": [[x, z] for x, z in _bd[3]] if _bd is not None else None,
            # Authored fence gates in world metres (edge, at_world, inward).
            "openings": opening_world_frames(loc),
            "fenced": fenced(loc),
            # Level-0 outside building doors in world metres.
            "doors": [
                {
                    "x": d["at_world"][0],
                    "z": d["at_world"][1],
                    "out_x": d["outward"][0],
                    "out_z": d["outward"][1],
                    "width_m": d["width_m"],
                    "room": d["room"],
                    "level": d["level"],
                }
                for d in _geo["doors"]
            ],
        }
        map3d = loc.get("map3d")
        if isinstance(map3d, dict) and map3d:
            entry["map3d"] = map3d
        # Derived floors fallback: map3d.style/floors only matter for the
        # client's PROCEDURAL rendering (no building model). Without an
        # explicit floors value the storey count comes from the room layouts
        # (highest above-ground level + 1) — one field less to maintain.
        if "floors" not in (entry.get("map3d") or {}):
            _levels = [int((r.get("layout") or {}).get("level") or 0)
                       for r in (loc.get("rooms") or [])
                       if isinstance(r, dict) and r.get("layout")]
            _top = max([l for l in _levels if l >= 0], default=None)
            if _top is not None:
                entry["map3d"] = {**(entry.get("map3d") or {}), "floors": _top + 1}
        # Layout signature (AV3D-2 addendum): a running client loads
        # /world/locations only once — this bump tells it that something which
        # SHAPES THE SCENE of this location changed, so it can re-fetch
        # specifically. Room layouts alone were not enough (E5 finding B11):
        # the scene payload is shaped by ``map3d`` just as much — boundary
        # openings drawn in the floor-plan editor, rotation, size, the drawn
        # boundary, plan_width_m, storey_height_m, floors. A gate drawn
        # into the boundary changed nothing a running client could see.
        # ``entry["map3d"]`` is the sanitized object (sanitized on save) plus
        # the derived floors — deliberately the SAME object the entry ships,
        # never a second sanitize pass.
        # ONE signature function (``scene_recipe.layout_signature``): the
        # walking gate keys its height-field cache on the very same answer,
        # and two hashes over "what shapes this scene" would drift.
        _lay_rooms = [r for r in (loc.get("rooms") or [])
                      if isinstance(r, dict) and r.get("layout")]
        _lay_map3d = entry.get("map3d") or {}
        if _lay_rooms or _lay_map3d:
            from app.core.scene_recipe import layout_signature
            entry["layout_sig"] = layout_signature(_lay_map3d,
                                                   _lay_rooms)[:10]
        rows.append((loc, entry))

    with _entry_geo_lock:
        stale_keys = [k for k in _entry_geo_cache
                      if k[0] == storage_key and k[1] not in live_layout_lids]
        for k in stale_keys:
            _entry_geo_cache.pop(k, None)

    # The painted map is part of the world frame too (E4 finding B7). Without
    # this a largely painted world with few placed locations gets cropped to
    # their box by everything that follows the frame (base plane, fog blanket,
    # camera fit, minimap). Each area contributes the axis-aligned box of its
    # polygon; malformed or non-finite points are skipped rather than poisoning
    # the extent with NaN.
    areas = list_areas()
    for _area in areas:
        for _pt in (_area.get("polygon") or []):
            if not isinstance(_pt, (list, tuple)) or len(_pt) < 2:
                continue
            try:
                _px, _pz = float(_pt[0]), float(_pt[1])
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(_px) and math.isfinite(_pz)):
                continue
            _stretch(_px, _px, _pz, _pz)

    world_bounds = ({"min_x": round(_min_x, 2), "min_z": round(_min_z, 2),
                     "max_x": round(_max_x, 2), "max_z": round(_max_z, 2)}
                    if _min_x is not None else None)
    return LocationBlock(tuple(rows), name_by_id, world_bounds, areas,
                         entry_geo)


def _location_block_keyed() -> Tuple[tuple, LocationBlock]:
    """(key, block) for the active world.

    The key (storage dir, world generation, terrain areas key) is captured
    in full BEFORE anything is read, and a build is published under exactly
    that key: a write that lands during the build moves the generation, so
    the next request misses and rebuilds instead of serving a stale block
    under a newer key. The areas key is the terrain signature's own cache key
    (a harmless superset: a prop-library or season change rebuilds once).
    """
    global _loc_block_cache
    from app.core.paths import get_storage_dir
    from app.models.terrain import areas_key
    from app.models.world import world_generation
    key = (str(get_storage_dir()), world_generation(), areas_key())
    with _loc_block_lock:
        cached = _loc_block_cache
    if cached is not None and cached[0] == key:
        return cached
    block = _build_location_block()
    hook = _before_publish
    if hook is not None:
        hook()
    with _loc_block_lock:
        _loc_block_cache = (key, block)
    return key, block


def _location_block() -> LocationBlock:
    """The cached viewer-independent location block (see :class:`LocationBlock`)."""
    return _location_block_keyed()[1]


def location_entry_geometry(location_id: str) -> Dict[str, Any]:
    """Cached entry geometry (doors, level-0 rooms, contour) for ``location_id``."""
    if not location_id:
        return {"doors": [], "rooms": [], "contour": []}
    geo = _location_block().entry_geo.get(location_id)
    if geo is None:
        return {"doors": [], "rooms": [], "contour": []}
    return geo


def build_worldmap_payload(avatar_name: Optional[str] = None,
                           show_all: bool = False,
                           timings: Optional[Dict[str, float]] = None,
                           *, overseer: bool = False
                           ) -> Dict[str, Any]:
    """Aggregated world map in METRES: locations (centre/rotation/footprint
    edge + optional map3d metadata), character positions (+avatar/activity/
    room/mood/travel target) and active disruption/danger events. One request
    instead of N fetches — read-only, for the player map panel and external
    map clients.

    Payload v2 (Seamless World, E1): the grid is gone. A location is the
    POLYGON ``map3d.boundary``, drawn in local metres around (``pos_x``,
    ``pos_z``) and rotated by ``yaw_deg`` (contract v6); every character
    carries its free metre point in ``pos``.
    Painted terrain is deliberately NOT in here — clients fetch
    ``GET /play/terrain`` once and refetch it whenever ``terrain_sig`` changes.
    The world RELIEF travels the same way: ``height_sig`` is the trigger,
    ``GET /play/heightfield`` the payload (§ A16), and so does the avatar's
    EXPLORATION MEMORY — ``explored_sig`` here, ``GET /play/explored`` there
    (§ A12).
    The AUTHORED world props (§ A9a) DO ride along — a hand-set list capped
    at 500 rows is not a raster, and it is never fogged: deco blocks nothing
    and belongs to no location, so it leaks no knowledge.
    The two walk limits (``max_step_height_m`` / ``max_slope_deg``) DO ride
    along: the client's walk mirror applies both per step, and the slope
    limit is also what the wilderness slope probe of ``POST /play/pos``
    judges with. So do the location's authored
    pass-throughs (``openings``, contract v6): finished world points plus
    inward normals off ``boundary_entry.opening_world_frames``, so no client
    anchors an opening of its own any more.

    Fog of war (§ A12): with ``show_all=False`` the payload only carries what
    the avatar knows — placed locations pass through
    ``location_visible_to_character``, characters and events follow their
    location, and a character standing on ground the avatar has never
    EXPLORED (``core/exploration``, the 64 m cells the 3D client draws its
    haze over) is dropped as well unless it shares the avatar's location.
    ``show_all=True`` is the unfiltered admin view. ``world_bounds``
    is always computed BEFORE that filter, so the map keeps its extent no
    matter how much of it is still dark — and it is not boundaries alone: a
    placed location contributes the world-space box of its DRAWN boundary
    when it has one and its bare CENTRE POINT when it has none, and every
    painted terrain area contributes the box of its polygon (E4 finding B7).

    ``timings`` (hot-path statistics): when a dict is handed in, it receives
    the milliseconds of the phases ``world_props`` (the props snapshot),
    ``locations_read`` (fetching the cached location block, a rebuild
    included when the world or terrain generation moved — see
    ``_location_block``), ``locations`` (the fog filter over that block),
    ``characters`` (the
    position/fog pre-reads plus the character loop), and ``model_sig`` /
    ``motion`` (summed over every character, already inside
    ``characters``). Measuring never changes the payload.

    ``overseer``: the caller is the admin spectator (``avatar_name`` empty); a
    row's ``order`` is then the window of its ``travel`` order and the
    movement fields of any other kind (``motion_orders.for_observer``).
    """
    _pc = time.perf_counter
    if timings is not None:
        for _k in ("world_props", "locations_read", "locations", "characters",
                   "model_sig", "motion"):
            timings[_k] = 0.0

    def _lap(key: str, started: float) -> None:
        """Add the milliseconds since ``started`` to phase ``key``."""
        if timings is not None:
            timings[key] += (_pc() - started) * 1000.0

    def _timed_motion(fn, name: str, profile: Dict[str, Any]) -> Any:
        """``fn(name, profile=profile)``, its time added to phase ``motion``
        — evaluated in place inside the row, so the call order is unchanged."""
        if timings is None:
            return fn(name, profile=profile)
        started = _pc()
        try:
            return fn(name, profile=profile)
        finally:
            _lap("motion", started)

    from app.models.events import list_active_world_events
    from app.models.character import (
        list_available_characters, get_character_current_location,
        get_character_pos, get_avatar_sync_snapshot, list_character_positions, get_character_config,
        get_effective_activity, get_effective_pose_key, get_movement_target,
        get_character_profile_image,
        get_character_current_room, get_character_current_feeling,
    )
    from app.core.exploration import explored_sig
    from app.core.backdrop import get_payload as get_backdrop_payload
    from app.core.atmosphere import get_atmosphere, get_atmosphere_zones
    from app.core.relief import get_max_slope_deg, get_max_step_height_m
    from app.core.expression_pose_maps import resolve_pose_animation
    from app.core.animation_sets import resolve_sets as resolve_animation_sets
    from app.core.interaction_engine import payload_for as _interaction_payload
    from app.core.heightfield import current_sig as height_sig
    from app.models.terrain import terrain_sig
    from app.models.world_props import payload_shared

    # Capture matching rows and signature together: a later write must not
    # pair an older payload with a newer cache token. The rows are the shared
    # cache (no copy): this payload is only encoded, never changed in place.
    _t = _pc()
    _world_props, _world_props_sig = payload_shared()
    _lap("world_props", _t)

    avatar = (avatar_name or "").strip()
    _t = _pc()
    _blk_key, _block = _location_block_keyed()
    _lap("locations_read", _t)
    # The avatar's profile and position snapshot are read ONCE here and handed
    # to every avatar-only reader below (language, badge language, own
    # location, the row gates) instead of each of them loading it again.
    from app.models.character import get_character_profile
    _observer_profile = get_character_profile(avatar) if avatar else {}
    _avatar_snap = get_avatar_sync_snapshot(avatar) if avatar else None
    _t = _pc()
    # The row gates' context (fog, sight, veil), shared with GET /play/orders
    # (``row_visibility_ctx``). The block is shared and built BEFORE the fog
    # filter (world_bounds keeps the map's extent however much of it is still
    # dark); only the filter runs per request, and the shared entry dicts go
    # into a NEW list.
    _row_ctx = row_visibility_ctx(avatar, show_all=show_all, observer_profile=_observer_profile,
                                  avatar_snap=_avatar_snap, block=_block)
    fogged, visible_ids = _row_ctx[1], _row_ctx[2]
    name_by_id = _block.name_by_id
    locations = [entry for _loc, entry in _block.rows if entry["id"] in visible_ids]
    _lap("locations", _t)
    world_bounds = _block.world_bounds
    areas, areas_key = _block.areas, _blk_key[2]

    # Journeys are a pure function of the MOTION clock (real seconds the world
    # has run unfrozen) — read it ONCE for the whole payload so every
    # character in one response shares the same now. The GAME clock is read
    # alongside for what still runs on it (pair interactions, display).
    from app.core.timeutils import (game_speed_factor, game_time_exact,
                                    motion_rate, motion_time)
    from app.core.travel_engine import get_journey, journey_eta, journey_state
    from app.models.character import get_character_language
    _now_game, _frac = game_time_exact()
    _now_s = motion_time()
    _rate = motion_rate()
    _read_mono = time.monotonic()
    _factor = game_speed_factor()
    # Display language for the ready-made time labels below — the avatar's,
    # like every other localized string this endpoint hands out. Without an
    # avatar (admin overview) the base language is what is left.
    # The avatar's profile is read ONCE here and handed to every avatar-only
    # reader below (language, badge language, own location) instead of each
    # of them loading it again.
    _lang = (get_character_language(avatar, profile=_observer_profile)
             if avatar else "") or "en"

    _t_chars = _pc()
    _pos = {r["name"]: {"x": r["x"], "z": r["z"]}
            for r in list_character_positions()}
    _fog = _fog_inputs() if fogged else {}
    _fog.pop(avatar, None)  # The avatar position and journey come from one snapshot.
    # Decision 6 (plan E3): the highest order seq, read BEFORE the rows — an
    # order published while they are built may sit on its row, but is never
    # covered by ``order_seq`` without being on it.
    from app.core import motion_orders as _motion_orders
    _order_seq = _motion_orders.current_seq()
    # The avatar's place, read once from the profile already held, and the
    # per-build memo "this participant stands in that place and its row
    # passed the gates" — filled from each row as it is built, so an order on
    # a row costs no profile load (decision 3: the index serves the rows
    # without per-row profile parsing).
    _order_here = _motion_orders.observer_place(avatar, profile=_observer_profile)
    _order_seen: Dict[str, bool] = {}
    # Plan E6 decision 5: a travel order needs no place equality, only that
    # the row passed the gates — a second memo, filled where _order_seen is.
    _row_passed: Dict[Any, Any] = {}
    # Icons behind the name tag (``name_badges``), titled in the avatar's
    # language — the same badges the chat's address chips show.
    from app.core.name_badges import badges_for as _badges_for
    from app.models.character import get_character_language as _char_lang
    _badge_lang = (_char_lang(avatar, profile=_observer_profile)
                   if avatar else "") or "de"
    # The states that replace a move clip, read ONCE per payload — in the
    # common world none does, and then no character evaluates anything.
    from app.core.prompt_filters import collect_locomotion, locomotion_states
    from app.core.travel_engine import travel_pace_factor
    _loco_states = locomotion_states()
    characters = []
    for name in list_available_characters():
        pos = _avatar_snap["pos"] if name == avatar and _avatar_snap else _pos.get(name)
        if fogged and name != avatar:
            inputs = _fog.get(name, {})
            loc_id = inputs.get("current_location") or ""
            if not loc_id and pos is None:
                continue
            try:
                _j = get_journey(name, profile=inputs)
            except Exception as e:
                _j = None
                logger.debug("journey read failed for %s: %s", name, e)
            if not _visible_row(name, loc_id, pos, _j, _row_ctx):
                _order_seen[name] = False
                _row_passed[name] = False
                continue
        try:
            from app.models.character import get_character_profile as _gcp
            _prof = _gcp(name) or {}
        except Exception:
            _prof = {}
        loc_id = get_character_current_location(name, profile=_prof) or ""
        if not loc_id and pos is None:
            continue
        # A survivor can move after the batch. Validate the profile we will
        # actually publish, while rejected NPCs still never load a profile.
        try:
            _j = _avatar_snap["journey"] if name == avatar and _avatar_snap else get_journey(name, profile=_prof)
        except Exception as e:
            _j = None
            logger.debug("journey read failed for %s: %s", name, e)
        if not _visible_row(name, loc_id, pos, _j, _row_ctx):
            _order_seen[name] = False
            _row_passed[name] = False
            continue
        # The row passes the gates: whether it stands in the avatar's place
        # decides the visibility of its order (``motion_orders.visible``); a
        # travel order only asks that the row passed.
        _row_passed[name] = True
        _order_seen[name] = (_motion_orders.observer_place(name, profile=_prof)
                              == _order_here)
        config = get_character_config(name, profile=_prof)
        mt = get_movement_target(name, profile=_prof) or ""
        prof = get_character_profile_image(name, profile=_prof) or ""
        activity = get_effective_activity(name, profile=_prof) or ""
        # The DISPLAY text above, the render KEY here — the animation is
        # resolved from the catalog key, never from the free-text flavor.
        pose_key = get_effective_pose_key(name, profile=_prof) or ""
        # AV3D-6: which clip a 3D figure plays. The KIND comes from the pose
        # catalog entry's `animation`, the SET from the character (its clip
        # family: lady/man/dog/…). Both may be empty — then the client keeps
        # guessing from the text, exactly as before.
        # Travel is deliberately NOT forced to "walk": the activity is
        # reported honestly, the client has movement_target_id anyway.
        # The set chain, most specific first: explicit attribute, then the one
        # derived from the character (animal / female / male). The client walks
        # it per kind and only falls back to the plain <kind>.fbx when neither
        # set has that clip — an explicit set may be incomplete.
        anim_sets = resolve_animation_sets(name, profile=_prof, config=config)
        # The journey read above as § A11's travel block — DISPLAY state
        # since plan E6 Task 6: target, arrival, departure countdown and gait.
        # How the figure moves (route, paces, times, floor) is the travel
        # ORDER on the row (§ A11b, `travel_orders`); the row carries no
        # motion field any more. Isolated like the ticker's per-character
        # block: one malformed journey dict degrades to travel=null, it never
        # breaks the whole worldmap.
        #
        # FOG (§ A11/§ A12): a foreign traveller keeps its ROW — it is on the
        # map and must not blink out for the whole trip — but the arrival
        # goes: it would date a route to a place the avatar may not know.
        # What stays is `target_id`, an opaque id the fog never hid either
        # (like `movement_target_id`, whose NAME the roster does withhold
        # below), and the character's own `pos` — that is where the figure is
        # drawn.
        _thin = fogged and name != avatar
        travel = None
        try:
            if _j:
                _st = journey_state(_j["waypoints"], _j["started_at_s"], _now_s)
                # The calendar arrival is a PROJECTION (the walk runs in real
                # seconds, the calendar at its factor) — see `journey_eta`.
                _eta = journey_eta(_st)
                # NOT UNDER WAY YET: the start lies ahead of the clock because
                # the figure is still getting out of its pose
                # (`travel_engine.departure_bridge`).
                _pending = max(0.0, float(_j["started_at_s"]) - _now_s)
                travel = {
                    "target_id": _j["target"],
                    "journey_id": _j.get("journey_id") if name == avatar else None,
                    # Arrival on the WORLD CALENDAR (§ A11): the canonical
                    # stamp `Y0002-D109T14:00:00` — there is no world
                    # timezone any more. Clients never slice it: the two
                    # display fields beside it are computed here, server-side.
                    "eta_game": None if _thin else _eta.canonical(),
                    "eta_hhmm": None if _thin else _eta.time_hhmm(),
                    "eta_label": None if _thin else _eta.label(_lang),
                    # REAL seconds until the figure starts walking — null
                    # once it does (and on a frozen world, where nothing
                    # counts down). A client shows the bridge clip
                    # (`activity_animation`) and moves nothing until then.
                    "starts_in_s": (round(_pending, 3)
                                    if _pending > 0 and _rate > 0 else None),
                    # The GAIT the server decided at the journey's start
                    # (`travel_engine.journey_gait`): "run" when its nominal
                    # pace is ≥ 1.5 × the world's walking pace. Not thinned:
                    # it names no route and no goal, only what the figure's
                    # legs visibly do — and a fogged traveller needs it as
                    # much as any other. An older journey without one walks.
                    "gait": "run" if _j.get("gait") == "run" else "walk",
                }
        except Exception as e:
            travel = None
            # debug, not warning: this endpoint is polled every few seconds
            # per client — a broken journey would flood the log at warning
            # level for as long as it exists.
            logger.debug("travel payload failed for %s: %s", name, e)
        # Body height in cm — the 3D client scales the figures against each
        # other with it (a 155 cm character must not tower over a 190 cm one).
        # None when unset: the client keeps its own default scale.
        try:
            from app.core.height import height_cm as _height_cm
            cm = _height_cm(_prof)
        except Exception:
            cm = None
        # STANDING UP BEFORE WALKING (`travel_engine.departure_bridge`): a
        # journey whose start lies AHEAD of the clock has not begun — the
        # figure is still getting out of its pose, and what it plays for that
        # is the very clip the start was delayed by. The position needs no
        # special case: `journey_state` clamps a not-yet-started journey to
        # its first point.
        _bridge = ""
        try:
            if _j and _j.get("exit_clip") and _j.get("started_at_s") is not None:
                if _now_s < float(_j["started_at_s"]):
                    _bridge = str(_j["exit_clip"])
        except Exception as e:
            logger.debug("departure bridge payload for %s: %s", name, e)
        # The travel target itself stays in the payload (the client draws the
        # direction), but an unknown destination stays NAMELESS — otherwise
        # the fog would leak place names through the roster.
        target_name = name_by_id.get(mt, "") or mt
        if fogged and mt and mt not in visible_ids:
            target_name = ""
        # NOT fogged: a mesh signature is an opaque cache key, it names no
        # place and no route — and the figure whose row this is has already
        # passed all three visibility gates above.
        _t = _pc()
        _model_sig = _model_signature(name, _prof)
        from app.core.model3d import model_revision
        from app.core.extension_rig import motion_payload
        _model_rev = model_revision(_MODEL_SIG_CACHE[name][2]) if _model_sig else ""
        _lap("model_sig", _t)
        characters.append({
            "name": name,
            "location_id": loc_id,
            # Free metre point, or null when the character has none (its
            # location is unplaced). Clients place the figure by `pos` and
            # only fall back to the location centre when it is null.
            "pos": pos,
            "pos_origin": (_avatar_snap["origin"] if name == avatar and _avatar_snap else None),
            # The stamp of the avatar report that put `pos` there (§ A1.4):
            # {n, at_s, reason}, null when another writer set the point or no
            # avatar ever reported it. Process memory, no query.
            "pos_report": avatar_reports.row_block(name, pos),
            # The avatar's own reported facing in radians, null when none is
            # stored (a server move clears it) and on every other row.
            "yaw": (_avatar_snap["yaw"] if name == avatar and _avatar_snap else None),
            "height_cm": cm,
            "room_id": get_character_current_room(name, profile=_prof) or "",
            "activity": activity,
            "activity_animation": _bridge or resolve_pose_animation(pose_key),
            "animation_set": (anim_sets[0] if anim_sets else ""),
            "animation_sets": anim_sets,
            "mood": get_character_current_feeling(name, profile=_prof) or "",
            "movement_target_id": mt,
            "movement_target_name": target_name,
            "travel": travel,
            # Running pair interaction (§ A8a): kind/role/members/anchor —
            # game state only; the clip clock and the finale ride on the
            # scene's order (§ A11b); null when the character has none.
            # NOT behind _thin: that flag redacts a journey's ROUTE (see
            # above); a seat or a pair anchor sits inside a room the three
            # fog gates above already let through, so hiding it only broke
            # the rendering (the 2026-08-31 stone-bench finding: every NPC
            # lost its place in the fogged view and fell back to the
            # client's seat heuristic).
            "interaction": _interaction_payload(name, _prof),
            # The place the server seated the character on (plan-posen-
            # plaetze.md § 4): the slot's metre point, so a client draws the
            # figure THERE and never picks a seat itself; null when it holds
            # none (or the marker vanished — place_of validates).
            "place": _place_payload(name, _prof),
            "avatar_url": (f"/characters/{name}/images/{prof}" if prof else ""),
            # The served 3D mesh's change key (§ A11a) — the same string
            # `GET /characters/<name>/model3d` reports as `model.signature`.
            # Only present where there IS a mesh store: a character without
            # one has nothing to poll, and an absent field says exactly that
            # (one fewer empty string per row per 3-second poll).
            **({"model_sig": _model_sig} if _model_sig else {}),
            # Icons behind the name (plan-intim-privatsphaere.md, part E);
            # absent when there are none, like model_sig.
            **({"badges": _badges} if (_badges := _badges_for(
                name, profile=_prof, lang=_badge_lang)) else {}),
            "model_rev": _model_rev,
            # The figure's motion order (plan E3, contract § "Order"), as the
            # avatar may see it (``motion_orders.for_observer``); absent when it
            # carries none or the avatar may not see it.
            **({"order": _row_order} if (_row_order := _motion_orders.for_observer(
                avatar, _o, _row_ctx, here=_order_here, seen=_order_seen,
                passed=_row_passed, overseer=overseer)
                if (_o := _motion_orders.index_get(name)) else None) else {}),
            "motion": _timed_motion(motion_payload, name, _prof),
            # The `travel_speed` rule factor the AVATAR moves with
            # (`travel_engine.travel_pace_factor`, a party leader's is its
            # slowest member's): the client multiplies its own figure's
            # walking/running pace by it, and `POST /play/pos` judges the
            # avatar's reports with the very same number. On the avatar's
            # row ONLY, null on every other: a server journey already carries
            # its pace, and someone else's speed is not the avatar's to know
            # (the fog decision of § A12). This payload is built fresh on
            # every poll (no ETag), so a condition change reaches the client
            # with the next poll.
            "travel_speed_factor": (round(travel_pace_factor(name, profile=_prof), 4)
                                    if name == avatar else None),
            # The move clips the character's active STATES replace
            # (`prompt_filters.collect_locomotion`): `{walk?, run?}` clip
            # kinds, absent when no state overrides anything.
            **({"locomotion": _loco} if _loco_states and (_loco := collect_locomotion(
                name, loc_id, _prof, definitions=_loco_states)) else {}),
        })
    _lap("characters", _t_chars)
    # Plan E6 decision 10: a party follower's row names its leader and slot —
    # ``follow = {leader, slot}`` — but only while the leader's row is in this
    # payload (null otherwise: a client cannot draw a row behind a figure it
    # does not have). One parties query and one pass over the built rows.
    try:
        from app.core.party_engine import follower_slots as _follower_slots
        _follows = _follower_slots()
    except Exception as e:
        _follows = {}
        logger.debug("party follow rows failed: %s", e)
    if _follows:
        _row_names = {c["name"] for c in characters}
        for c in characters:
            if (_f := _follows.get(c["name"])) is not None:
                c["follow"] = ({"leader": _f[0], "slot": _f[1]}
                               if _f[0] in _row_names else None)

    events_by_location = {}
    for ev in list_active_world_events():
        if ev.get("resolved"):
            continue
        cat = ev.get("category") or ""
        if cat not in ("disruption", "danger"):
            continue
        lid = ev.get("location_id") or ""
        if not lid:
            continue
        if fogged and lid not in visible_ids:
            continue
        events_by_location.setdefault(lid, []).append({
            "category": cat,
            "text": ev.get("text") or "",
        })

    from app.core.boundary_entry import (DOOR_ACROSS_M as _door_across_m,
                                         DOOR_ALONG_PAD_M as _door_along_pad_m,
                                         GATE_TOLERANCE_M as _gate_tolerance_m)
    from app.core.client_features import enabled as _client_features
    backdrop_payload = get_backdrop_payload()
    backdrop, backdrops = backdrop_payload.get("backdrop"), backdrop_payload.get("backdrops")
    atmosphere = get_atmosphere()
    atmosphere_zones = get_atmosphere_zones()
    from app.models.world_lights import payload_rows as _world_light_rows
    world_lights = _world_light_rows()
    from app.models.scenery import viaduct_rows as _viaduct_rows
    viaducts = _viaduct_rows()
    from app.models.scenery import flight_rows as _flight_rows
    flights = _flight_rows()

    payload = {
        "locations_rev": locations_rev(),
        "avatar": avatar,
        "current_location_id": (get_character_current_location(
            avatar, profile=_observer_profile) if avatar else ""),
        "locations": locations,
        "characters": characters,
        "events_by_location": events_by_location,
        # The WORLD CLOCK this payload was computed with — the same instant
        # every journey above was placed on, handed over ready to render
        # (canonical stamp, calendar parts, hour_fraction for the sun, label).
        # Clients display it, they never derive a game hour themselves.
        "game_time": _now_game.to_dict(_lang),
        "game_rate": _factor,
        # The MOTION clock this payload was built at (real seconds the world
        # ran unfrozen) — the clock every order's times are on.
        "motion_now": round(_now_s, 3),
        # The highest order seq handed out, read before the rows (decision 6).
        "order_seq": _order_seq,
        "world_bounds": world_bounds,
        # Signature of the painted terrain (areas + world type rows), read
        # ONCE per payload: when it changes, clients refetch /play/terrain.
        "terrain_sig": terrain_sig(areas=areas, areas_key=areas_key),
        # Signature of the authored world RELIEF (E8 task 2). Same job as
        # `terrain_sig` and the same reason it rides here: when it changes,
        # clients refetch `GET /play/heightfield` — the one payload too big to
        # send with a 3-second poll.
        # Asked of the FIELD CACHE (`core.heightfield.current_sig`), not
        # recomputed: the raw `models.heightfield.height_sig` re-reads every
        # area and every location and hashes them, which on this poll is a
        # second full `list_locations()` per client every three seconds. The
        # cached answer is the same string whenever the cache is warm, and a
        # cold one falls back to the full computation.
        "height_sig": height_sig(),
        # Signature of the AVATAR's exploration memory (Fog-Gedaechtnis,
        # 2026-08-16). Third of the same kind: when it changes, clients refetch
        # `GET /play/explored` — the list of 64 m cells the overview veil spares
        # in addition to the known footprints. It is the row count of an
        # append-only table (`core/exploration.explored_sig`), so this poll pays
        # one indexed COUNT and never touches the cells themselves.
        # PER AVATAR, and empty without one: the memory is that character's, and
        # an unembodied session has nothing to spare (the admin's `show_all`
        # view draws no veil at all, so it needs none either).
        "explored_sig": explored_sig(avatar) if avatar else "",
        # The AUTHORED props on the world plane (§ A9a) — a landmark rock, a
        # signpost, a bench in the wilderness. They ride IN the payload rather
        # than behind a signature like the painted ground: this is a hand-set
        # list capped at 500 entries, not a raster.
        # NEVER FOGGED, and that is the decision, not an oversight: a world
        # prop is pure decoration, it blocks nothing and it belongs to no
        # location, so there is no knowledge for it to leak. Hiding it would
        # only make the wilderness change its furniture as the veil lifts.
        "world_props": _world_props,
        # Same job as `terrain_sig` one field up, over the FINISHED block: a
        # client rebuilds its meshes when this moves and never otherwise —
        # the list itself is on every poll, comparing 500 rows by hand is not.
        "world_props_sig": _world_props_sig,
        "fogged": fogged,
        # The two WALK LIMITS (§ A12, E8 task 1). They are world settings the
        # server judges every reported point with (`POST /play/pos`, § A15),
        # and the client has to hold the same two numbers or its figure walks
        # into refusals it could have avoided. This poll is the smallest
        # honest channel there is: it already runs, it is never fogged (a
        # limit reveals nothing about the world), and it carries the other
        # thing the walker needs — the map itself.
        "max_step_height_m": get_max_step_height_m(),
        "max_slope_deg": get_max_slope_deg(),
        "door_tolerance": {
            "along_pad_m": _door_along_pad_m,
            "across_m": _door_across_m,
        },
        "gate_tolerance_m": _gate_tolerance_m,
        # The client features a package switched on (capability
        # `client.features`, `core/client_features.py`): sorted catalogue
        # words, `[]` without such a package. Computed on every poll (this
        # payload has no ETag), so it can never go stale; never fogged.
        "client_features": _client_features(),
        # The FAR BACKDROP (§ A17), riding along for the same reasons as the
        # walk limits: it is a world setting, it reveals nothing about the
        # world (a silhouette at the horizon is visible from everywhere, so it
        # is never fogged), and this poll already runs. PURE OPTICS — no
        # collision, no routing, no height.
        # The compass words of `game.backdrop_sections` are resolved to finished
        # degree ranges HERE, in this contract's figure compass (§ A1.8:
        # 0 = South, 90 = East, 180 = North, 270 = West); the renderer only
        # sweeps what it is given.
        # One section = `backdrop`, several = `backdrops`; switched off = no key
        # at all, exactly what an older server sends, so absent and off are one
        # state.
        **({"backdrop": backdrop} if backdrop else {}),
        **({"backdrops": backdrops} if backdrops else {}),
        # The WORLD ATMOSPHERE (§ A17b): visible hour, daylight cap, sky,
        # ambient light, fog, bloom, tone map — resolved here from the preset
        # and the world's own values. Same ride-along as the backdrop (a world
        # setting, reveals nothing, never fogged). `None` = today's look and
        # the key stays OUT, so a world without values gets the same payload
        # and the client runs the same code as before.
        **({"atmosphere": atmosphere} if atmosphere else {}),
        # Areas with an atmosphere of their own (§ A17d), each resolved in full.
        # Beside ``atmosphere``, because that key's absence keeps meaning
        # "today's look" outside the zones. Never fogged: wet streets are seen
        # from afar. `None` = no zones and the key stays OUT.
        **({"atmosphere_zones": atmosphere_zones} if atmosphere_zones else {}),
        # Paket 3: lights WITHOUT a model on the world plane (§ A9c), same
        # ride-along as the world props (deco, never fogged). Absent while the
        # world has none, so the payload of a world without them is unchanged.
        **({"world_lights": world_lights} if world_lights else {}),
        # Paket 6: viaducts with their train lines, finished geometry ("Moving
        # scenery"). Absent without one, for the same reason.
        **({"viaducts": viaducts} if viaducts else {}),
        **({"flights": flights} if flights else {}),
    }
    payload["sync"] = {
        "clock_age_ms": round((time.monotonic() - _read_mono) * 1000, 1),
        "build_ms": 0.0,
    }
    return payload


# Contract v6 Nr. 2 ("the metric wave"): every stored plan coordinate is a
# LENGTH IN METRES in the location's local frame (origin = the anchor pin,
# axes = § A1.1) or in a room's own frame (origin = the room's min corner).
# ONE clamp and ONE rounding for all of them: a location half a kilometre
# across in either direction is beyond anything the world map places, and the
# centimetre is the resolution ``boundary``/``plan_width_m`` already use.
_PLAN_MAX_M = 500.0


def _metre(value: Any, limit: float = _PLAN_MAX_M) -> Optional[float]:
    """One plan coordinate in metres — clamped to ±``limit``, rounded to the
    centimetre. ``None`` for anything that is not a finite number, so the
    caller can drop the whole point/entry instead of inventing a zero."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return round(min(max(v, -limit), limit), 2)


def _sanitize_map3d(raw: Any) -> Dict[str, Any]:
    """Whitelist + coerce the optional 3D-map metadata object (AV3D-1).

    Consumed by external 3D map clients; the 2D UI stores/edits but never
    renders it. Unknown keys are dropped, invalid values skipped; an empty
    result means "unset"."""
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    try:
        floors = int(raw.get("floors"))
        if floors > 0:
            out["floors"] = floors
    except (TypeError, ValueError):
        pass
    fp = raw.get("footprint")
    if isinstance(fp, (list, tuple)) and len(fp) == 2:
        try:
            w, d = int(fp[0]), int(fp[1])
            if w > 0 and d > 0:
                out["footprint"] = [w, d]
        except (TypeError, ValueError):
            pass
    for key in ("style", "color"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()
    # Ground-floor corridor opt-in (spec § 2.3): only the explicit True is
    # stored — absent means "the complement of the rooms is the yard".
    if raw.get("ground_corridor") is True:
        out["ground_corridor"] = True
    # ``rotation`` — the building yaw on the map tile — is GONE with v6
    # (Nr. 5): it turned the mesh around the very axis the model sidecar's
    # own orientation fix (``fix_euler`` y) already turns, so it was a second
    # dial on one axis and nothing but a source of arithmetic error. The
    # location itself is turned by its anchor pin (§ A1.1). Nothing reads the
    # field and it is not kept here either: a location saved once drops it.
    # ``size`` — the model's ]0, 1] share of the location's bounding box — is
    # GONE with v6 (Nr. 3): a model scales through its DECLARED REAL WIDTH in
    # metres (sidecar ``width_m``), like every other model in the contract.
    # Nothing reads the field and it is not kept here either: a location saved
    # once drops it.
    # ``tile_rotation`` — the 90° turn of the FINISHED scene payload — is GONE
    # with v6 (Nr. 4): a location faces the way its anchor pin says (§ A1.1),
    # and there is no second rotation anywhere. Nothing reads the field and it
    # is not kept here either: a location saved once drops it.
    # ``extent_m`` — the world-metre size of the old reference square — is
    # GONE with E4: the footprint decides, so the width is
    # ``plan_width_m`` and k = 1 (scene_recipe.derive_scalars). Nothing reads
    # the field any more, and it is not kept here either: a location saved
    # once drops it.
    # ``plan_width_m`` IS NOT AN INPUT (closing wave, 2026-08-19). Since v6
    # (Nr. 2) it is a DERIVED quantity — the wider side of the drawn
    # boundary's bounding box — and since the transition square died it is
    # nothing else: a submitted value is ignored here, whatever it says, and
    # a location without a boundary has no width at all (as it has no area).
    # Room rects, props, markers and figures carry their own metres, so
    # nothing scales by it any more; it survives only because consumer
    # contracts do (loading radius, viewport, backdrop, ``scene.extent_m``).
    # It is written below, in the boundary block, and nowhere else.
    # Location boundary (contract v6 "Gebiete"): the DRAWN footprint as a
    # closed point sequence in LOCAL METRES around the pin — the square is
    # only its special case, and a location without a boundary has no area at
    # all (there is no 10 m fallback any more). Concave outlines are allowed
    # and a self-intersection is a WARNING, never a rejection
    # (scene_recipe.boundary_self_intersects), so nothing is dropped for it
    # here. Stored open (a repeated closing point is removed), at most 64
    # points, rounded to the centimetre.
    bd = raw.get("boundary")
    turned = False
    if isinstance(bd, list):
        bpts: List[List[float]] = []
        for pt in bd[:64]:
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                continue
            try:
                bx, bz = float(pt[0]), float(pt[1])
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(bx) and math.isfinite(bz)):
                continue
            bpts.append([round(bx, 2), round(bz, 2)])
        if len(bpts) >= 2 and bpts[0] == bpts[-1]:
            bpts = bpts[:-1]
        if len(bpts) >= 3:
            # ONE winding in storage: CLOCKWISE in map view, which with x
            # east and z south is a POSITIVE shoelace sum (world_geometry).
            # Everything downstream may therefore assume the direction
            # instead of measuring it.
            turned = polygon_signed_area(bpts) < 0
            if turned:
                bpts.reverse()
            # v6 Nr. 2: ``plan_width_m`` is a COMPUTED quantity — the wider
            # side of the boundary's bounding box, by the ONE rule in
            # ``world_geometry.polygon_plan_width_m`` (the worldmap payload
            # reports the same answer). A boundary with no extent encloses
            # nothing — it is not an area, so neither it nor a width is kept.
            width = polygon_plan_width_m(bpts)
            if width > 0:
                out["boundary"] = bpts
                out["plan_width_m"] = width
    # Storey height in REAL metres — stacks the room-layout levels. One dial
    # in the same unit as every other length (× k at render time); it
    # replaced the pair "model height ÷ model storeys" (real) and
    # "level_height" (world metres), which were the last per-axis scaling
    # inputs. Absent = 3.
    sh = raw.get("storey_height_m")
    if sh is not None and f"{sh}".strip() != "":
        try:
            v = float(sh)
            if 0.5 <= v <= 50:
                out["storey_height_m"] = round(v, 2)
        except (TypeError, ValueError):
            pass
    # Building outline (AV3D-12): a drawn polygon replacing the rectangle —
    # the floor plan of the house INSIDE the plot, from which the client
    # renders floor plates + walls per used level.
    # SINCE v6 (Nr. 2) IN LOCAL METRES, like ``boundary``: points relative to
    # the anchor pin, negative values legal, rounded to the centimetre. The
    # fraction era is gone without a reader — an old blob's [0,1] points are
    # simply a one-metre building, which is the agreed rebuild semantics.
    def _outline_pts(value: Any) -> Optional[List[List[float]]]:
        """One stored point sequence, or None when it is not a polygon."""
        if not isinstance(value, list):
            return None
        pts: List[List[float]] = []
        for pt in value[:64]:
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                continue
            u, v = _metre(pt[0]), _metre(pt[1])
            if u is None or v is None:
                continue
            pts.append([u, v])
        return pts if len(pts) >= 3 else None

    base_outline = _outline_pts(raw.get("outline"))
    if base_outline:
        out["outline"] = base_outline
    # PER-STOREY FOOTPRINTS (2026-09-06): how a building that narrows upwards
    # is drawn. Same points, same cap, one polygon per storey — and a CASCADE
    # on the way out (``scene_recipe.outline_source_level``): a storey without
    # an entry takes the nearest lower one at or above the ground floor, so a
    # tower is drawn once where it narrows. A storey whose polygon does not
    # survive is dropped rather than repaired: half a footprint is not a
    # footprint, and the storey then simply inherits like every other.
    lo = raw.get("level_outlines")
    if isinstance(lo, dict):
        outlines: Dict[str, List[List[float]]] = {}
        for key, value in list(lo.items())[:32]:
            try:
                lvl = int(float(key))
            except (TypeError, ValueError):
                continue
            got = _outline_pts(value)
            if got:
                outlines[str(lvl)] = got
        if outlines:
            out["level_outlines"] = outlines
    # Elevator position (AV3D-12): placed once, valid for ALL levels — the
    # client builds a shaft with a platform per level. LOCAL METRES since v6.
    ev = raw.get("elevator")
    if isinstance(ev, (list, tuple)) and len(ev) == 2:
        ex, ez = _metre(ev[0]), _metre(ev[1])
        if ex is not None and ez is not None:
            out["elevator"] = [ex, ez]
    # The lift's surface-texture kind (v13): its opaque parts (columns, roof,
    # pads, cabin) tile with it, the glass stays glass; unset = style colours.
    ek = raw.get("elevator_kind")
    if isinstance(ek, str) and ek.strip():
        out["elevator_kind"] = ek.strip()[:60]
    # Staircases (Nachtrag "Treppen (v4)"): one entry per FLIGHT, i.e. per
    # storey jump — a climb from the ground floor to the second is two of
    # them. ``at`` is the foot in LOCAL METRES like every other plan
    # coordinate, ``from_level`` the storey it starts on (a basement flight is
    # −1) and ``dir_deg`` the climb direction, one of the four quarter turns.
    # An entry that misses any of the three is DROPPED rather than repaired:
    # a flight whose direction nobody wrote down would point somewhere the
    # author never chose.
    st = raw.get("stairs")
    if isinstance(st, list):
        flights = []
        for item in st[:scene_recipe.STAIR_MAX]:
            if not isinstance(item, dict):
                continue
            at = item.get("at")
            if not isinstance(at, (list, tuple)) or len(at) != 2:
                continue
            sx, sz = _metre(at[0]), _metre(at[1])
            if sx is None or sz is None:
                continue
            try:
                lvl = int(float(item.get("from_level")))
                deg = int(float(item.get("dir_deg"))) % 360
            except (TypeError, ValueError, OverflowError):
                continue
            if deg not in scene_recipe.STAIR_DIRS_DEG:
                continue
            flight = {"at": [sx, sz], "from_level": lvl, "dir_deg": deg}
            # The flight's own surface-texture kind (v13) — treads, risers,
            # stringers and pads tile with it; unset = style colour.
            tk = item.get("texture_kind")
            if isinstance(tk, str) and tk.strip():
                flight["texture_kind"] = tk.strip()[:60]
            flights.append(flight)
        if flights:
            out["stairs"] = flights
    # Floor texture per LEVEL: surface-texture kind for each storey's floor
    # plate ({"0": "parquet", "-1": "stone"}). A room's own surfaces.floor
    # overrides it for the room area only — this fills the REST of the plate
    # (rooms rarely cover a whole storey).
    lf = raw.get("level_floors")
    if isinstance(lf, dict):
        floors: Dict[str, str] = {}
        for key, val in list(lf.items())[:32]:
            try:
                lvl = int(float(key))
            except (TypeError, ValueError):
                continue
            if isinstance(val, str) and val.strip():
                floors[str(lvl)] = val.strip()[:60]
        if floors:
            out["level_floors"] = floors
    # Wall texture of the building shell: the surface-texture kind every
    # contour wall tiles with. ``wall_kind`` is the shell-wide default, and
    # ``level_walls`` overrides it for single storeys — the wall counterpart of
    # level_floors, and deliberately the SAME shape: a storey either names its
    # own kind or falls back to the global one. No cascade like the per-level
    # OUTLINE has, because two inheritance rules on one panel is one too many.
    # A room's own surfaces.wall still wins wherever a room wall owns the
    # contour stretch.
    wk = raw.get("wall_kind")
    if isinstance(wk, str) and wk.strip():
        out["wall_kind"] = wk.strip()[:60]
    lw = raw.get("level_walls")
    if isinstance(lw, dict):
        walls: Dict[str, str] = {}
        for key, val in list(lw.items())[:32]:
            try:
                lvl = int(float(key))
            except (TypeError, ValueError):
                continue
            if isinstance(val, str) and val.strip():
                walls[str(lvl)] = val.strip()[:60]
        if walls:
            out["level_walls"] = walls
    # Area location (plan-area-locations.md): the location model STAYS in the
    # interior view instead of fading out — the building outline and any
    # indoor rooms placed outside it are cut out of it, outdoor rooms outside
    # it become walkable zones ON its surface. Only set when true; absent =
    # today's behaviour (single building, model fades).
    # Open ground (Paket 6 D1): a square or a street people cross. It implies
    # the area pair; alone, area_model says nothing about routes.
    open_ground = bool(raw.get("open_ground"))
    if open_ground:
        out["open_ground"] = True
    if bool(raw.get("area_model")) or open_ground:
        out["area_model"] = True
    # Detail scene (plan-area-detail-scenes.md): ON TOP of area_model — the
    # location model becomes a FADING shell (display "shell_area") and the
    # rooms compose like a building interior (plates/textures instead of
    # cutouts/overlay zones). Only set when true; meaningless without
    # area_model, so it is dropped there.
    # An open ground without an area model of its own composes its rooms the way
    # it did without the flags, which is the detail scene.
    if out.get("area_model") and (bool(raw.get("area_detail"))
                                  or (open_ground and not raw.get("area_model"))):
        out["area_detail"] = True
    # ``map3d.relief`` IS GONE ("Ein Boden" E5a, user decision 1). A location
    # used to carry a deterministic 17 x 17 height field of its OWN — amplitude,
    # seed and wave width — composed per scene and added on top of the world
    # relief. That was the second of the two grounds the whole plan was written
    # against. Local relief is authored as HEIGHT AREAS of the map now, so the
    # three dials have no reader left and are dropped on the next save without a
    # fallback (the "no backward-compat" rule).
    # Boundary openings (plan-area-detail-scenes.md): pass-throughs at the
    # LOCATION edge (a road crossing the cell east–west = two entries).
    # Geometry + room link only — entry_room stays the gameplay gate.
    # SINCE v6 (Nr. 5) AN EDGE IS AN INDEX: 0-based into the location
    # boundary (edge i = point i → i+1), with ``at`` running along that edge.
    # The letters N/S/E/W are deleted without an alias reader — worlds are
    # rebuilt — so an entry that still carries one is DROPPED, and so is an
    # index the outline does not have. Both cases are logged: an opening that
    # silently disappears costs the author their work, and the log line is
    # what says why. ``room`` is a format check, never an existence check
    # (same rule as prop ids).
    # The WIDTH lies on that edge, so the edge's length is its maximum, and
    # never more than the location's own width (a café in the middle of a city
    # cell is entered along its whole edge, not through a 10 m slot). A
    # location without a drawn boundary has no known edge and 10 m stands in.
    # Out of range is CLAMPED, never dropped.
    max_width_m = float(out.get("plan_width_m") or 10.0)
    # How many edges there are to pick from. Without a boundary there is no
    # geometry to name — an opening authored on such a location is stored but
    # stays inert (``opening_world_frames`` finds no edge to sit on), which is
    # the same thing "no area" means everywhere else. The 4 keeps an outline
    # the author is halfway through drawing from losing its openings.
    ring = out.get("boundary") or []
    edge_count = len(ring) or 4
    bo = raw.get("boundary_openings")
    if isinstance(bo, list):
        entries = []
        for op in bo[:8]:
            if not isinstance(op, dict):
                continue
            edge = op.get("edge")
            if isinstance(edge, bool) or not isinstance(edge, int):
                logger.info("boundary opening dropped: edge %r is no edge "
                            "index (v6 Nr. 5)", edge)
                continue
            if not 0 <= edge < edge_count:
                logger.info("boundary opening dropped: edge index %d outside "
                            "the boundary's %d edges", edge, edge_count)
                continue
            try:
                at = float(op.get("at"))
                width_m = float(op.get("width_m"))
            except (TypeError, ValueError):
                continue
            at = min(max(at, 0.0), 1.0)
            widest = max_width_m
            if ring:
                if turned:
                    # The ring was reversed above: the same side has another number and runs the other way.
                    edge, at = (edge_count - 2 - edge) % edge_count, 1.0 - at
                widest = min(widest, max(0.5, math.dist(ring[edge], ring[(edge + 1) % edge_count])))
            entry: Dict[str, Any] = {
                "edge": edge,
                "at": round(at, 4),
                "width_m": round(min(max(width_m, 0.5), widest), 3),
                "type": "passage",
            }
            entries.append(entry)
        if entries:
            out["boundary_openings"] = entries
    # DOORS ON THE BUILDING OUTLINE (§ 6 of the storey-corridor spec): a
    # corridor is the complement of the rooms of its storey, so it has no
    # walls and no openings — a ground floor whose front is all hallway had no
    # place to put a front door. This is that door: the SAME fields a room
    # opening carries (``_sanitize_opening``) plus the storey it sits on, at
    # most 8 per location.
    # ``edge`` is an INDEX into the resolved storey outline (edge i = point
    # i → i+1, ``scene_recipe._outline_world``), never a rectangle's N/S/E/W:
    # those letters name the sides of a room rect, and a building contour is a
    # polygon. An entry carrying one is DROPPED and logged, exactly like a
    # boundary opening — it would otherwise sit on an edge nobody chose.
    # Whether that storey OWNS a corridor is not knowable here (it is a fact
    # of the room list, not of ``map3d``): the composer ignores such an
    # opening and reports ``hull_opening_without_corridor``.
    ho = raw.get("hull_openings")
    if isinstance(ho, list):
        hull_openings = []
        for op in ho[:8]:
            clean = _sanitize_opening(op)
            if clean is None:
                continue
            edge = clean["edge"]
            if isinstance(edge, bool) or not isinstance(edge, int):
                logger.info("hull opening dropped: edge %r is no edge index "
                            "into the storey outline", edge)
                continue
            lvl = op.get("level")
            try:
                clean["level"] = (int(float(lvl))
                                  if lvl is not None and f"{lvl}".strip() != ""
                                  else 0)
            except (TypeError, ValueError):
                logger.info("hull opening dropped: %r is no storey", lvl)
                continue
            hull_openings.append(clean)
        if hull_openings:
            out["hull_openings"] = hull_openings
    # Paket 3: the night glow of the hull's windows, laid over the style's
    # value key by key (window_glow.resolve); fraction 0 = a dark tower.
    from app.core.window_glow import sanitize as _sanitize_glow
    glow = _sanitize_glow(raw.get("window_glow"))
    if glow:
        out["window_glow"] = glow
    # Requested building hull description (World Dev build_hull): keep only a
    # dict with a non-empty style string, stored as a JSON-clean deep copy.
    hd = raw.get("hull_description")
    if isinstance(hd, dict) and isinstance(hd.get("style"), str) and hd["style"].strip():
        import json as _json
        try:
            out["hull_description"] = _json.loads(_json.dumps(hd))
        except (TypeError, ValueError):
            pass
    # Signs hung on the building's walls (Paket 5, facade_signs).
    from app.core.facade_signs import sanitize as _sanitize_signs
    signs = _sanitize_signs(raw.get("facade_signs"))
    if signs:
        out["facade_signs"] = signs
    return out


def _sanitize_room_layout(raw: Any) -> Dict[str, Any]:
    """Whitelist + coerce a room's floor-plan placement (AV3D-2).

    Consumed by external 3D clients; the 2D UI stores/edits but never renders
    it. A layout counts as set when x/y/w/d are all valid; ``level`` defaults
    to 0 and ``rotation`` (degrees yaw) is optional. Optional too: ``markers``
    (figure snap spots),
    ``surfaces`` ({floor?, wall?} surface-texture kinds), ``openings``
    (doors / windows / passages, see _sanitize_opening), ``outline``
    (drawn room hull) and ``props`` (prop-library placements). Empty result
    means "unset" → client auto-grid.

    EVERYTHING HERE IS METRES (contract v6 Nr. 2 — the fraction system is
    deleted, there is no reader for it left):

    * ``x``/``y`` = the room's MIN CORNER in the LOCATION-LOCAL frame (origin
      = the anchor pin, axes as § A1.1 — the frame ``map3d.boundary`` uses),
      so negative values are ordinary;
    * ``w``/``d`` = the rectangle's size in metres, both > 0;
    * ``outline`` points and their curve control points = metres relative to
      the room's OWN min corner, i.e. spanning 0…w / 0…d;
    * ``markers[].at``, ``props[].at`` and ``model_at`` = metres relative to
      that same min corner.

    Only the ``at`` of an OPENING stays a fraction: it runs along one edge,
    and an edge-relative ratio is not a world size.

    ``outline`` is auto-closed (no repeated closing point) and wound clockwise
    in screen coordinates (y down). Absent = the rectangle itself, i.e. the
    implicit box with edge indices 0=N, 1=E, 2=S, 3=W. x/y/w/d ALWAYS carry
    the derived bounding box, so a client that only knows rectangles keeps
    working.
    """
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    x, y = _metre(raw.get("x")), _metre(raw.get("y"))
    w, d = _metre(raw.get("w")), _metre(raw.get("d"))
    if x is None or y is None or w is None or d is None:
        return {}
    if not (w > 0 and d > 0):
        return {}
    out["x"] = x
    out["y"] = y
    out["w"] = w
    out["d"] = d
    # Drawn room hull (plan-room-props.md): a polygon that replaces the plain
    # rectangle. The points are METRES relative to the room's min corner and
    # the bounding box is x/y/w/d — a hand-posted payload whose points do not
    # span [0,w]×[0,d] is shifted/resized here and the difference folded into
    # x/y/w/d, so those ALWAYS describe the real bounding box.
    ol = raw.get("outline")
    if isinstance(ol, list) and 3 <= len(ol) <= 32:
        pts: List[List[float]] = []
        ok = True
        for pt in ol:
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                ok = False
                break
            try:
                p = [float(pt[0]), float(pt[1])]
            except (TypeError, ValueError):
                ok = False
                break
            prev = pts[-1] if pts else None
            if prev and abs(p[0] - prev[0]) < 1e-6 and abs(p[1] - prev[1]) < 1e-6:
                continue
            pts.append(p)
        # The hull is auto-closed — an explicit closing point is redundant.
        while len(pts) > 1 and abs(pts[-1][0] - pts[0][0]) < 1e-6 \
                and abs(pts[-1][1] - pts[0][1]) < 1e-6:
            pts.pop()
        if ok and len(pts) >= 3:
            shoelace = sum(pts[i][0] * pts[(i + 1) % len(pts)][1]
                           - pts[(i + 1) % len(pts)][0] * pts[i][1]
                           for i in range(len(pts)))
            if abs(shoelace) / 2 >= 1e-4:
                # Curved edges (plan-area-detail-scenes.md): the outline stays
                # the plain CONTROL polygon; curves are the parallel sparse
                # list ``outline_curves`` (one quadratic-bezier control point
                # per edge, in the room's own metres like the points). They
                # only survive when no outline point was dropped above — a
                # dropped point would silently shift every edge index under
                # them.
                curves = curve_map(raw.get("outline_curves"), len(pts)) \
                    if len(pts) == len(ol) else {}
                # The bbox invariant covers the DELIVERED geometry: fold over
                # the TESSELLATED points, so a curve bulging past the control
                # polygon still ends up inside x/y/w/d.
                shape, _ = tessellate(
                    pts, [{"edge": e, "c": list(c)} for e, c in curves.items()])
                min_u = min(p[0] for p in shape)
                max_u = max(p[0] for p in shape)
                min_v = min(p[1] for p in shape)
                max_v = max(p[1] for p in shape)
                span_u = max_u - min_u
                span_v = max_v - min_v
                folded = True
                if (abs(min_u) > 1e-6 or abs(max_u - out["w"]) > 1e-6
                        or abs(min_v) > 1e-6 or abs(max_v - out["d"]) > 1e-6):
                    # In metres the fold is a pure TRANSLATION: the hull keeps
                    # its size, only the origin of the room's own frame moves
                    # onto the hull's min corner (the fraction era had to
                    # rescale here, which is exactly the mechanic v6 deleted).
                    new_w = round(span_u, 2)
                    new_d = round(span_v, 2)
                    new_x = _metre(out["x"] + min_u)
                    new_y = _metre(out["y"] + min_v)
                    # A hull with no extent is not a room; a hull larger than
                    # the plan clamp is dropped, not silently cut.
                    if (0 < new_w <= _PLAN_MAX_M and 0 < new_d <= _PLAN_MAX_M
                            and new_x is not None and new_y is not None):
                        out["x"] = new_x
                        out["y"] = new_y
                        out["w"] = new_w
                        out["d"] = new_d
                        pts = [[p[0] - min_u, p[1] - min_v] for p in pts]
                        curves = {e: (c[0] - min_u, c[1] - min_v)
                                  for e, c in curves.items()}
                    else:
                        folded = False
                if folded:
                    # Clockwise in screen coordinates (y down) = positive
                    # shoelace sum.
                    if shoelace < 0:
                        pts.reverse()
                        # Edge i (v[i]→v[i+1]) becomes edge n-2-i in the
                        # reversed indexing; the control point itself is a
                        # position and stays.
                        n = len(pts)
                        curves = {(n - 2 - e) % n: c for e, c in curves.items()}
                    out["outline"] = [[round(p[0], 2), round(p[1], 2)]
                                      for p in pts]
                    if curves:
                        # A quadratic control point legitimately sits OUTSIDE
                        # the hull (a road bend), so it gets the plain plan
                        # clamp rather than the bbox — the same ±500 m every
                        # other stored length lives in.
                        out["outline_curves"] = [
                            {"edge": e, "c": [_metre(c[0]), _metre(c[1])]}
                            for e, c in sorted(curves.items())
                            if _metre(c[0]) is not None
                            and _metre(c[1]) is not None]
    try:
        out["level"] = int(raw.get("level") or 0)
    except (TypeError, ValueError):
        out["level"] = 0
    rot = raw.get("rotation")
    if rot is not None and f"{rot}".strip() != "":
        try:
            out["rotation"] = int(round(float(rot))) % 360
        except (TypeError, ValueError):
            pass
    # AV3D-12: the room is shown permanently, independent of the interior
    # view — for outdoor rooms that are not part of the building model.
    if raw.get("always_visible"):
        out["always_visible"] = True
    # Diorama clipping (§ B1 ``clip_outline``): opt-in per room — the renderer
    # discards model fragments outside the room's shell, so a diorama that
    # overhangs its floor plan (it scales by its real width, § B2a) is cut
    # at the shell.
    if raw.get("clip_model"):
        out["clip_model"] = True
    # ``relief_flat`` IS GONE with the scene's own relief (E5a): there is no
    # per-location height field left for a room to opt out of, and a room that
    # wants level ground under it says so by being on a BUILT location, whose
    # plot the bake planes flat (§ G5).
    #
    # HOW WIDE THIS FLOOR'S TRANSITION IS, in metres (E5a, § G3): a level-0
    # room floor is a LAYER of the ground now (``core.terrain_layers``), and
    # ``edge_blend_m`` is the width over which it gives way to the layer under
    # it. 0…8 m, and the DEFAULT IS 0 — the hard cut, because a floor is drawn
    # and not grown. It goes through the layer module's own sanitizer rather
    # than ``_metre``: 0 is a VALUE here and has to survive a save.
    from app.core.terrain_layers import EDGE_BLEND_KEY, sanitize_edge_blend
    blend = sanitize_edge_blend(raw.get(EDGE_BLEND_KEY))
    if blend is not None:
        out[EDGE_BLEND_KEY] = blend
    # A ROOM HAS NO WATER FIELDS ANY MORE (W1, 2026-08-21). ``water_level``,
    # ``water_depth_m`` and ``shore_ramp_m`` were the E5b per-room sliders of the
    # zone-water carve; that carve is deleted, so the three keys are dropped on
    # the way in without a fallback reader. Water is painted on the MAP, where
    # one polygon owns its mirror, its bed and its flow — and a room that lies on
    # painted water shows a REFERENCE to it in the floor plan
    # (``scene_recipe._floor_plan`` → ``map_water``), derived by containment and
    # never stored, so there is no such thing as a dangling water reference.
    # No recipe walls for this room: open zones, pavilions, areas inside an
    # area model. The server then emits no `walls` entries for it at all, so
    # both renderers follow without knowing the flag. Openings stay editor
    # data (the 2D plan keeps drawing them), the plate is unaffected.
    if raw.get("no_walls"):
        out["no_walls"] = True
    # Diorama-model placement IN THE PLAN (2026-07-24): the room's 3D model
    # is positioned like a prop — ``model_at`` = anchor point in METRES from
    # the room's min corner (absent = centred, today's behaviour) and
    # ``model_offset_y`` = height in metres. This REPLACES the per-model
    # sidecar offset for rooms (values migrate by hand; buildings keep their
    # sidecar offsets).
    mat = raw.get("model_at")
    if isinstance(mat, (list, tuple)) and len(mat) == 2:
        mx, my = _metre(mat[0]), _metre(mat[1])
        if mx is not None and my is not None:
            out["model_at"] = [mx, my]
    moy = raw.get("model_offset_y")
    if moy is not None and f"{moy}".strip() != "":
        try:
            out["model_offset_y"] = round(max(-25.0, min(25.0, float(moy))), 3)
        except (TypeError, ValueError):
            pass
    # Where the room's FLOOR sits, in REAL metres relative to its storey.
    # Since "Ein Boden" (§ A16.9) this is its ONLY job: a FINE TRIM of one
    # room, lifting what stands in it. Its two old side jobs are gone — there
    # is no second ground left to compensate (storey 0 IS the terrain), and
    # the waterline of a water floor is ``water_level`` above, which actually
    # moves the bake. Everything in the room still rides along: walls, props,
    # markers and the diorama.
    fo = raw.get("floor_offset_y")
    if fo is not None and f"{fo}".strip() != "":
        try:
            v = round(max(-25.0, min(25.0, float(fo))), 3)
            if v:
                out["floor_offset_y"] = v
        except (TypeError, ValueError):
            pass
    markers = _sanitize_markers(raw.get("markers"))
    if markers:
        out["markers"] = markers
    # Room shell (plan-room-props.md): per-room surface kinds + openings. Both
    # are deterministic + admin-edited (no LLM); the client derives walls from
    # the rectangle/polygon edges × storey height and splits them around the
    # openings.
    surf = raw.get("surfaces")
    if isinstance(surf, dict):
        surfaces: Dict[str, str] = {}
        for key in ("floor", "wall"):
            val = surf.get(key)
            if isinstance(val, str) and val.strip():
                surfaces[key] = val.strip()
        # A FLOOR KIND MAY NOT BE WATER (W1, 2026-08-21). Water is a thing of
        # the MAP now: it carries its own mirror, bed and flow and it carves the
        # one heightfield. A room floor that named a water kind used to be a
        # second, weaker water with its own bake stage, and stripping it here —
        # loudly, at the one write path — is what makes that impossible rather
        # than merely discouraged. ONE predicate decides it, the same one the
        # layer table asks (``terrain_types.is_water_kind``).
        floor_kind = surfaces.get("floor")
        if floor_kind:
            from app.core.terrain_types import is_water_kind
            if is_water_kind(floor_kind):
                logger.warning("room layout: floor kind %r is water — dropped; "
                               "water belongs on the map (W1)", floor_kind)
                surfaces.pop("floor", None)
        if surfaces:
            out["surfaces"] = surfaces
    ops = raw.get("openings")
    if isinstance(ops, list):
        openings = []
        for op in ops:
            clean = _sanitize_opening(op)
            if clean:
                openings.append(clean)
        if openings:
            out["openings"] = openings[:50]
    # An integer edge is a polygon edge INDEX — it only exists if the hull has
    # that many edges (n points = n edges; without an outline the implicit unit
    # square has 4). Letter edges ('N'|'S'|'E'|'W') are untouched. Openings on
    # CURVED edges are rejected (v1 decision, plan-area-detail-scenes.md) —
    # boundary pass-throughs handle the road case.
    if out.get("openings"):
        edge_count = len(out["outline"]) if out.get("outline") else 4
        curved = {c["edge"] for c in out.get("outline_curves") or []}
        kept = [o for o in out["openings"]
                if not (isinstance(o.get("edge"), int)
                        and (o["edge"] >= edge_count or o["edge"] in curved))]
        if kept:
            out["openings"] = kept
        else:
            out.pop("openings")
    placements = _sanitize_props(raw.get("props"))
    if placements:
        out["props"] = placements
    lights = sanitize_room_lights(raw.get("lights"))
    if lights:
        out["lights"] = lights
    return out


#: How many lights without a model one room (or the ground) may carry.
MAX_ROOM_LIGHTS = 40


def sanitize_room_lights(raw: Any) -> List[Dict[str, Any]]:
    """Lights WITHOUT a model in one carrier (Paket 3, ``rooms[].layout.lights``,
    contract § C3 v24): coloured fill light, a light cone out of a door, the
    glow of a sign that has no mesh. ``at`` is METRES in the carrier's
    frame exactly like a prop placement's (room min corner, or the location
    frame on the ground — § A13a), ``height_m`` metres above the carrier's
    floor; the light itself is :func:`light_spec.sanitize_fields` (a model-less
    light starts without a halo). A light without a usable colour or ``at``
    is dropped on its own; capped at :data:`MAX_ROOM_LIGHTS`."""
    if not isinstance(raw, list):
        return []
    from app.core import light_spec
    out: List[Dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        fields = light_spec.sanitize_fields(entry, glow_default=light_spec.GLOW_DEFAULT_FREE)
        at = entry.get("at")
        if fields is None or not isinstance(at, (list, tuple)) or len(at) != 2:
            continue
        try:
            ax, az = float(at[0]), float(at[1])
            h = float(entry.get("height_m", light_spec.HEIGHT_DEFAULT_M))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(ax) and math.isfinite(az) and math.isfinite(h)):
            continue
        lo, hi = light_spec.LIMITS["height_m"]
        clean: Dict[str, Any] = {"id": _place_id(entry.get("id")),
                                 "at": [round(ax, 3), round(az, 3)],
                                 "height_m": round(min(hi, max(lo, h)), 3)}
        label = str(entry.get("label") or "").strip()[:60]
        if label:
            clean["label"] = label
        clean.update(fields)
        out.append(clean)
        if len(out) >= MAX_ROOM_LIGHTS:
            break
    return out


def _place_ref(raw: Any) -> str:
    """A place id in STORED SHAPE, or ``""`` — lower-cased to ``[a-z0-9]`` and
    cut to 16 chars.

    The shaping half of :func:`_place_id`, for the places that REFER to one
    (``props[].on``): a reference that shapes to nothing must stay nothing, or
    a freshly minted id would send the reader looking for a support nobody
    ever placed."""
    return re.sub(r"[^a-z0-9]", "", str(raw or "").lower())[:16]


def _place_id(raw: Any) -> str:
    """The stable id of a place (marker or placement): the stored one in
    :func:`_place_ref` shape — or a fresh one when nothing usable was sent, so
    every stored place can be held by name."""
    from app.core.places_migration import new_place_id
    return _place_ref(raw) or new_place_id()


def _capacity(raw: Any) -> int:
    """How many figures a marker seats, 1..8 (a bench, a row of stools)."""
    try:
        return max(1, min(8, int(raw)))
    except (TypeError, ValueError):
        return 1


def _spacing(raw: Any) -> float:
    """Metres between two slots of one marker, 0.2..3.0 (default 0.6 = one
    person's width on a bench)."""
    try:
        return round(max(0.2, min(3.0, float(raw))), 2)
    except (TypeError, ValueError):
        return 0.6


def _slot_axis(raw: Any) -> float:
    """Degrees the ROW of slots stands against the marker's facing, 0..180
    (default 90 = ACROSS it, a bench running sideways).

    It is a value and not a rule because "across the facing" only holds for a
    pose that stands or sits UPRIGHT. A lying pose puts the body itself across
    the facing, so a 90° row runs down the body and two sleepers land
    head-to-foot; 0° lays the row along the facing and puts them side by side.
    180° is 0° with the slots in the other order, which is why the range stops
    there — a row is an axis, not a direction."""
    try:
        return round(max(0.0, min(180.0, float(raw))), 1)
    except (TypeError, ValueError):
        return 90.0


def _sanitize_markers(raw: Any) -> List[Dict[str, Any]]:
    """Place markers (schnittstellen-3d.md § B, plan-posen-plaetze.md): the
    spots of a layout a figure can take. ``at`` = METRES in the frame of
    whatever carries the layout — the room's min corner for a room, the
    LOCATION's own frame for the ground (§ A13a) — and ``group`` the PLACE
    TYPE from the pose catalog (``pose_catalog.get_groups()`` — today
    seat, lie, ground, stand; an admin may add one, so nothing here assumes a
    fixed set). A marker no longer names a clip: which pose
    plays there is the character's business, the marker only says what kind
    of place it is. ``id`` is stable (kept verbatim, else generated) so a
    deleted neighbour never renumbers it.

    Optional per marker: ``capacity`` (2..8 → a bench; the scene composes
    that many slots ``spacing_m`` apart, in a row ``slot_axis`` degrees off
    the facing — 90° = across it), ``rotation`` =
    the figure's facing in degrees (0 = south, 90 = east, 180 = north, 270 =
    west; absent = the client's face-the-neighbours default), ``offset_y``
    (metres, ± — ADDITIVE to the client-sampled surface height under the
    marker) and the two TILT axes ``tilt``/``roll`` (degrees, ±90): a figure
    lying on a slope or leaning against something is not upright, and facing
    alone cannot say that (user finding 2026-07-28 — lying slightly angled on
    the sand). At most 50.

    A group the catalog does not know is KEPT verbatim and reported
    (plan-platztypen.md E2). It is not corrected and it does not fall back to
    a neighbouring group — the stored value is the author's, and guessing at
    it would hide the typo instead of showing it. What the warning buys is a
    trace: further down the line :mod:`app.core.scene_recipe` drops such a
    marker from the scene AND from the place inventory, and without a line in
    the log that reads as an empty room rather than as a mistake.
    """
    if not isinstance(raw, list):
        return []
    from app.core.pose_catalog import get_groups
    known = get_groups()
    markers: List[Dict[str, Any]] = []
    for m in raw:
        if not isinstance(m, dict):
            continue
        at = m.get("at")
        group = str(m.get("group") or "").strip().lower()
        if not group or not isinstance(at, (list, tuple)) or len(at) != 2:
            continue
        if group not in known:
            logger.warning(
                "layout marker %s: the pose catalog has no place type %r — "
                "the marker is stored as it is, but the scene will drop it",
                m.get("id") or "<new>", group)
        au, av = _metre(at[0]), _metre(at[1])
        if au is None or av is None:
            continue
        entry: Dict[str, Any] = {"id": _place_id(m.get("id")), "group": group,
                                 "at": [au, av]}
        cap = _capacity(m.get("capacity"))
        if cap > 1:
            entry["capacity"] = cap
            entry["spacing_m"] = _spacing(m.get("spacing_m"))
            entry["slot_axis"] = _slot_axis(m.get("slot_axis"))
        rot = m.get("rotation")
        if rot is not None and f"{rot}".strip() != "":
            try:
                entry["rotation"] = int(round(float(rot))) % 360
            except (TypeError, ValueError):
                pass
        off = m.get("offset_y")
        if off is not None and f"{off}".strip() != "":
            try:
                entry["offset_y"] = round(max(-5.0, min(5.0, float(off))), 3)
            except (TypeError, ValueError):
                pass
        for axis in ("tilt", "roll"):
            val = m.get(axis)
            if val is None or f"{val}".strip() == "":
                continue
            try:
                deg = round(max(-90.0, min(90.0, float(val))), 1)
            except (TypeError, ValueError):
                continue
            if deg:
                entry[axis] = deg
        markers.append(entry)
    return markers[:50]


def _sanitize_props(raw: Any) -> List[Dict[str, Any]]:
    """Prop placements (plan-room-props.md): the furnishing as single objects
    from the prop library. REAL-SIZE RULE — a placement never scales the prop;
    the client sizes it from the PROP's own dims, so only position/yaw/height
    live here — plus a stable ``id`` and an optional ``label`` (a placement is
    a place a character can hold by name, plan-posen-plaetze.md). ``at`` is METRES in the carrier's frame (room min corner, or
    the LOCATION frame on the ground — § A13a).

    A placement may additionally SCATTER (plan-area-detail-scenes.md,
    2026-08-02 redesign: scatter is a placement property, not a separate
    room list): ``scatter_count`` copies of the prop are thrown over the
    area from ``scatter_seed`` at compose time; the placement itself stays as
    the manually positioned anchor. Σ scatter_count ≤ 120 per carrier, on top
    of the ≤ 100 manual placements.

    It may also be CUT (``cut_keep``/``cut_side``, § B2 addendum 2026-08-23):
    half a table against a wall is this table with a clipping plane through it,
    not a second library entry.

    A placement may STAND ON another one (``on``, decision E1 of
    plan-furnish-v2.md): "the candle on the table" is a relation, not a height.
    ``on`` names another entry of the SAME list by its ``id``, and the child's
    three pose fields are then read in the SUPPORT's frame —

    * ``at: [dx, dz]`` = metres from the support's placement point, in its
      UNTURNED frame (+x = its width axis, +z = its depth axis),
    * ``yaw`` = degrees RELATIVE to the support's heading,
    * ``offset_y`` = trim ABOVE the support's top surface (0 = exactly on it),

    — so moving the support moves everything on it and the height is the
    stacking rule (``props.stack_on_support``). The turn that leaves the child
    frame is the RENDERER's ``R_y(+yaw)``, the same matrix
    ``room_recipe.compose_prop_marker`` applies to a marker of that support
    (§ B2 step 4, E4): the child stands on the support's MESH, and the mesh
    turns with ``rotation.y = +rad(yaw)``. Chains are allowed (mug on tray on
    table) up to ``room_recipe.ON_MAX_DEPTH``. The composition into room metres
    happens ONCE, in ``room_recipe.compose_on_chain``; what is stored here
    stays relative.

    A LINK THAT DOES NOT HOLD never costs the placement: an unknown id, a
    self-reference, a circle or a chain that runs too deep loses only the
    ``on`` — the piece keeps its place, composed through whatever part of the
    chain WAS valid, and a warning names it.

    What a prop's texture slots SHOW is not a placement statement (D3): the
    picture is chosen where the prop is built, so a placement carries no
    values of its own and one that still brings some simply loses them here.
    """
    if not isinstance(raw, list):
        return []
    from app.core.props import CUT_KEEP_MIN, safe_prop_id
    placements: List[Dict[str, Any]] = []
    scatter_total = 0
    for p in raw:
        if not isinstance(p, dict):
            continue
        # Format check only, NEVER an existence check: the world lives in
        # the DB, props are files — a dangling id renders as a placeholder
        # on the client instead of silently losing the placement.
        pid = safe_prop_id(str(p.get("prop_id") or ""))
        at = p.get("at")
        if not pid or not isinstance(at, (list, tuple)) or len(at) != 2:
            continue
        au, av = _metre(at[0]), _metre(at[1])
        if au is None or av is None:
            continue
        entry: Dict[str, Any] = {"prop_id": pid, "at": [au, av]}
        # A placement is a PLACE too (plan-posen-plaetze.md): its markers are
        # addressed as "<placement.id>/<marker.id>", so the id must survive
        # every re-save, and an optional label names the piece in a chip.
        entry["id"] = _place_id(p.get("id"))
        label = str(p.get("label") or "").strip()[:60]
        if label:
            entry["label"] = label
        # Placement provenance is distinct from the published-list selector.
        # Exported dependencies retain it through room/building/ground saves.
        for key in ("variant_uid", "definition_revision"):
            value = p.get(key)
            if isinstance(value, str) and value:
                entry[key] = value
        if p.get("action_dependency_invalid") is True:
            entry["action_dependency_invalid"] = True
        if p.get("support_reason") in ("unknown", "self", "cycle", "depth"):
            entry["support_reason"] = p["support_reason"]
        # WHAT THIS PIECE STANDS ON (E1) — an id of this same list. Whether it
        # names one is decided after the whole list is read: ids are minted in
        # this very pass, so the reference can only be resolved against the
        # finished set.
        on = _place_ref(p.get("on"))
        if on:
            entry["on"] = on
        elif p.get("on"):
            entry["support_reason"] = "unknown"
        yaw = p.get("yaw")
        if yaw is not None and f"{yaw}".strip() != "":
            try:
                v = round(float(yaw) % 360, 1)
                entry["yaw"] = int(v) if float(v).is_integer() else v
            except (TypeError, ValueError):
                pass
        off = p.get("offset_y")
        if off is not None and f"{off}".strip() != "":
            try:
                entry["offset_y"] = round(max(-5.0, min(5.0, float(off))), 3)
            except (TypeError, ValueError):
                pass
        # THE DEPTH CUT (§ B2 addendum 2026-08-23): how much of the prop's
        # DEPTH survives, and from which side. Half a table against a wall is
        # a placement property, not a second prop — the mesh is cut by a
        # clipping plane at render time, so the library keeps ONE table.
        # A whole prop is the statement of ABSENCE: keep 1.0 (and anything
        # unusable) writes no key, exactly like ``ground_offset_m``.
        keep = p.get("cut_keep")
        if keep is not None and f"{keep}".strip() != "":
            try:
                v = round(max(CUT_KEEP_MIN, min(1.0, float(keep))), 3)
            except (TypeError, ValueError):
                v = 1.0
            if v < 1.0:
                entry["cut_keep"] = v
                # Which HALF REMAINS. "front" is the side the plan draws at
                # the top of an unturned footprint (local −z), "back" the
                # bottom (local +z); the plane turns with the placement yaw.
                entry["cut_side"] = ("front" if str(p.get("cut_side") or "")
                                     .strip().lower() == "front" else "back")
        # WHICH model variant this placement shows (E2.3): a POSITION in the
        # prop's active variant list, resolved by ``scene_recipe._variant_index``
        # (out of range wraps, so a deleted mesh never makes a placement
        # disappear). Only a manual placement carries it — a scattered copy
        # derives its variant from the seed at compose time.
        var = p.get("variant")
        if var is not None and f"{var}".strip() != "":
            try:
                entry["variant"] = max(0, int(var))
            except (TypeError, ValueError):
                pass
        # Its own small motion (Paket 6); an unusable one is dropped like every other field here.
        if p.get("motion") is not None:
            from app.core.small_motion import clean_placement
            try:
                entry["motion"] = clean_placement(p["motion"])
            except ValueError:
                pass
        # Scatter fields survive only complete (count + seed) and within
        # the budget — a truncated count keeps what still fits.
        try:
            sc_count = int(p.get("scatter_count"))
            sc_seed = int(p.get("scatter_seed")) & 0xFFFFFFFF
        except (TypeError, ValueError):
            sc_count = 0
            sc_seed = 0
        if sc_count >= 1:
            sc_count = min(sc_count, 120 - scatter_total)
            if sc_count >= 1:
                entry["scatter_count"] = sc_count
                entry["scatter_seed"] = sc_seed
                scatter_total += sc_count
                sp = p.get("scatter_spacing_m")
                if sp is not None and f"{sp}".strip() != "":
                    try:
                        v = round(max(0.0, min(5.0, float(sp))), 2)
                        if v:
                            entry["scatter_spacing_m"] = v
                    except (TypeError, ValueError):
                        pass
        placements.append(entry)
    kept = placements[:100]
    _resolve_prop_parents(kept)
    return kept


def _resolve_prop_parents(placements: List[Dict[str, Any]]) -> None:
    """Check every ``on`` of a finished placement list and repair the ones that
    do not hold — in place.

    Run AFTER the list is complete (the ids are minted in the same pass, and
    the 100-placement cap may have taken a support with it). The chain
    arithmetic is not repeated here: :func:`room_recipe.compose_on_chain` is the
    one place that resolves a parent link, and it is asked with an EMPTY
    library (``facts`` answers ``{}``) because the repair needs only the XZ
    composition — a fallback position, never a height.

    A link that fails leaves the piece exactly where it was drawn: composed
    through the valid part of its chain into plain metres, ``on`` gone, one
    warning per placement naming the id and the reason.
    """
    from app.core.room_recipe import compose_on_chain
    if not any(p.get("on") for p in placements):
        return
    for entry, composed in zip(placements,
                               compose_on_chain(placements, lambda p, v: {})):
        if not entry.get("on") or composed["on"]:
            continue
        logger.warning("prop placement %s drops 'on' %r (%s)", entry["id"],
                       entry["on"], composed["reason"])
        entry.pop("on", None)
        # Drawing may keep the flattened fallback, but actions must not mistake
        # a broken dependency for an intentionally floor-mounted placement.
        entry["support_reason"] = composed["reason"]
        au, av = _metre(composed["at"][0]), _metre(composed["at"][1])
        if au is not None and av is not None:
            entry["at"] = [au, av]
        yaw = round(float(composed["yaw"]) % 360, 1)
        if yaw:
            entry["yaw"] = int(yaw) if float(yaw).is_integer() else yaw
        else:
            entry.pop("yaw", None)


# Everything a ROOM layout may carry and the ground layout may not (§ A13a).
# Named explicitly so the log line can say what was thrown away — a silently
# vanishing outline costs the author their work.
_GROUND_FORBIDDEN = (
    "x", "y", "w", "d", "outline", "outline_curves", "openings", "surfaces",
    "level", "rotation", "model_at", "model_offset_y", "floor_offset_y",
    "always_visible", "no_walls", "clip_model", "edge_blend_m",
)


def sanitize_ground_layout(raw: Any) -> Dict[str, Any]:
    """The REDUCED layout of the ground room (§ A13a) — props and markers,
    nothing else.

    The ground is the surface no room takes up: it has no rectangle, so it
    has no min corner either, and ``props[].at`` / ``markers[].at`` are
    LOCATION-LOCAL METRES directly (the frame ``map3d.boundary`` lives in).
    Everything a room's geometry consists of is meaningless here and is
    dropped WITH A LOG LINE — the placements survive; a hand-posted outline
    does not turn the yard into a room.

    Empty result means "no layout": a ground carrying neither a placement nor
    a marker is exactly the ground of § A13 and stores nothing at all.
    """
    if not isinstance(raw, dict):
        return {}
    stripped = [key for key in _GROUND_FORBIDDEN if key in raw]
    if stripped:
        logger.info("ground layout: dropped room-geometry field(s) %s — the "
                    "ground has no rect, its frame IS the location (§ A13a)",
                    ", ".join(stripped))
    out: Dict[str, Any] = {}
    placements = _sanitize_props(raw.get("props"))
    if placements:
        out["props"] = placements
    lights = sanitize_room_lights(raw.get("lights"))
    if lights:
        out["lights"] = lights
    markers = _sanitize_markers(raw.get("markers"))
    if markers:
        out["markers"] = markers
    return out


def safe_window_style_id(value: Any) -> str:
    """Keep only catalog window style ids."""
    from app.core.window_styles import load_window_styles
    value = str(value or "").strip()
    return value if value in load_window_styles() else ""


def safe_door_style_id(value: Any) -> str:
    """Keep an existing shipped door style id, or the unselected empty id."""
    from app.core.door_styles import load_door_styles
    value = value.strip() if isinstance(value, str) else ""
    return value if value in load_door_styles() else ""


def _sanitize_opening(raw: Any) -> Optional[Dict[str, Any]]:
    """Whitelist + coerce ONE wall opening (door / window / passage). Returns
    None for an invalid entry so the caller can drop it individually.

    - ``edge``: 'N'|'S'|'E'|'W' (rectangle) OR an int >= 0 (polygon edge index),
    - ``at``: 0..1 along the edge (centre of the opening) — the ONE ratio the
      metric wave (v6 Nr. 2) deliberately left alone: it is relative to an
      edge, not a size in the world,
    - ``width_m`` / ``height_m``: 0.4..10 m,
    - ``sill_m``: 0..3 m (door = 0, window ≈ 0.9), default 0,
    - ``type``: 'door' | 'window' | 'passage',
    - ``to`` (optional str): connectivity target (room id or 'outside'),
    - ``prop_id`` (optional str): a frame/leaf prop scaled onto the opening,
    - ``door_prop`` (optional): only ``'none'`` — "nothing in this door",
      which is what keeps the LOCATION's ``default_door_prop_id`` out of it
      AND, since 2026-08-29, the plain leaf with it: the hole stays an empty
      gap (``scene_recipe.door_has_leaf``). An absent field means "nothing
      chosen", i.e. the default applies — and where the location names no
      door prop, that is the plain leaf (``scene_recipe.door_prop_id``),
    - ``hinge`` (optional): ``'left'`` | ``'right'``, the side the door prop
      turns about, read against the doorway's own direction; absent = left.

    What the door prop SHOWS is no statement of the opening either (D3) — it
    belongs to the prop, so an opening that still brings ``slot_values`` loses
    them here, exactly like a room placement.
    """
    if not isinstance(raw, dict):
        return None
    edge = raw.get("edge")
    edge_val: Any = None
    if isinstance(edge, str) and edge.strip().upper() in ("N", "S", "E", "W"):
        edge_val = edge.strip().upper()
    else:
        try:
            ei = int(edge)
        except (TypeError, ValueError):
            return None
        if ei < 0:
            return None
        edge_val = ei
    typ = str(raw.get("type") or "").strip().lower()
    if typ not in ("door", "window", "passage"):
        return None
    try:
        at = float(raw.get("at"))
        width_m = float(raw.get("width_m"))
        height_m = float(raw.get("height_m"))
    except (TypeError, ValueError):
        return None
    if not (0.4 <= width_m <= 10.0 and 0.4 <= height_m <= 10.0):
        return None
    sill = raw.get("sill_m", 0)
    try:
        sill_m = float(sill) if sill is not None and f"{sill}".strip() != "" else 0.0
    except (TypeError, ValueError):
        sill_m = 0.0
    sill_m = min(max(sill_m, 0.0), 3.0)
    out: Dict[str, Any] = {
        "edge": edge_val,
        "at": round(min(max(at, 0.0), 1.0), 4),
        "width_m": round(width_m, 3),
        "height_m": round(height_m, 3),
        "sill_m": round(sill_m, 3),
        "type": typ,
    }
    to = raw.get("to")
    if isinstance(to, str) and to.strip():
        out["to"] = to.strip()
    prop_id = raw.get("prop_id")
    if isinstance(prop_id, str) and prop_id.strip():
        out["prop_id"] = prop_id.strip()
    # THE THREE-VALUED DOOR PROP (2026-08-27): only the explicit "none" is
    # stored — every other value is "nothing chosen", and that is the state
    # the location default fills.
    if str(raw.get("door_prop") or "").strip().lower() == "none":
        out["door_prop"] = "none"
    window_style = safe_window_style_id(raw.get("window_style"))
    if typ == "window" and window_style:
        out["window_style"] = window_style
    door_style = safe_door_style_id(raw.get("door_style"))
    if door_style:
        out["door_style"] = door_style
    hinge = str(raw.get("hinge") or "").strip().lower()
    if hinge in ("left", "right"):
        out["hinge"] = hinge
    return out


def _sanitize_event_settings(settings: Any) -> Dict[str, Any]:
    """Keep category absence distinct from an explicitly empty effects map."""
    if not isinstance(settings, dict):
        return {}
    result = dict(settings)
    if "stat_effects" in result:
        raw = result["stat_effects"]
        sanitized = {}
        if isinstance(raw, dict):
            for category, effects in raw.items():
                if category not in ("ambient", "social", "disruption", "danger") or not isinstance(effects, dict):
                    continue
                sanitized[category] = {}
                for key, amount in effects.items():
                    if not isinstance(key, str) or not key.strip():
                        continue
                    try:
                        sanitized[category][key.strip()] = max(-100, min(100, int(amount)))
                    except (TypeError, ValueError, OverflowError):
                        continue
        result["stat_effects"] = sanitized
    return result


def _sanitize_stat_rates(rates: Any) -> List[Dict[str, Any]]:
    """Keep at most ten valid, bounded hourly stat rates."""
    result = []
    for rate in rates if isinstance(rates, list) else []:
        if not isinstance(rate, dict) or not isinstance(rate.get("stat"), str):
            continue
        stat = rate["stat"].strip()
        if not stat:
            continue
        try:
            amount = int(rate.get("per_hour"))
        except (TypeError, ValueError, OverflowError):
            continue
        result.append({"stat": stat, "per_hour": max(-50, min(50, amount))})
        if len(result) == 10:
            break
    return result


def sanitize_ambience(raw: Any) -> Optional[Dict[str, Any]]:
    """Normalize room ambience; malformed input never prevents a save."""
    import math
    import re
    if raw is None:
        return None
    try:
        if not isinstance(raw, dict):
            raise ValueError("expected an object")
        daylight = float(raw.get("daylight", 1.0))
        if not math.isfinite(daylight):
            raise ValueError("daylight must be finite")
    except (TypeError, ValueError, OverflowError) as exc:
        logger.warning("room ambience dropped: %s", exc)
        return None
    daylight = min(1.0, max(0.0, daylight))
    tint = raw.get("tint")
    if tint is not None:
        if isinstance(tint, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", tint):
            tint = tint.lower()
        else:
            logger.warning("room ambience: invalid tint dropped: %r", tint)
            tint = None
    return None if daylight == 1.0 and tint is None else {"daylight": daylight, "tint": tint}


def _sanitize_rooms_layout(rooms: Any) -> Any:
    """Sanitize layouts and stat rates in every room dict in place (rooms
    pass through add_location verbatim otherwise). Invalid layouts are dropped.

    A CORRIDOR ROOM CARRIES NO LAYOUT AT ALL (spec § 2.1): its storey plate
    and hull are the location's, so anything a call puts under ``layout``
    there is dropped and logged.

    THE GROUND ROOM CARRIES A REDUCED LAYOUT (§ A13a): props and markers only,
    positioned in LOCATION-LOCAL metres. It still has no geometry of its own —
    a rect, an outline or an opening on the ground would put walls, a plate
    and doorways on the location's open surface, which the contract says it
    has none of — so ``sanitize_ground_layout`` strips those fields and keeps
    the placements. The floor-plan editor offers exactly that reduced set;
    this is the same rule for a hand-made API call.
    """
    if not isinstance(rooms, list):
        return rooms
    for room in rooms:
        if not isinstance(room, dict):
            continue
        if "ambience" in room:
            ambience = sanitize_ambience(room["ambience"])
            if ambience is None:
                room.pop("ambience", None)
            else:
                room["ambience"] = ambience
        if "stat_rates" in room:
            room["stat_rates"] = _sanitize_stat_rates(room["stat_rates"])
        if "layout" not in room:
            continue
        if is_floor_room(str(room.get("id") or "")):
            # A corridor has no geometry of its own (spec § 2.1): whatever an
            # API call put here is dropped, and logged so the author finds it.
            logger.info("room %s: layout dropped — corridor rooms carry none",
                        room.get("id"))
            room.pop("layout", None)
            continue
        if room.get("id") == GROUND_ROOM_ID:
            ground = sanitize_ground_layout(room.get("layout"))
            if ground:
                room["layout"] = ground
            else:
                room.pop("layout", None)
            continue
        lay = _sanitize_room_layout(room.get("layout"))
        if lay:
            room["layout"] = lay
        else:
            room.pop("layout", None)
    return rooms


# ``_require_scale_anchor`` is GONE with contract v6 Nr. 2: a room layout
# carries its own metres, so there is nothing left for a plan width to anchor.
# ``plan_width_m`` survives only as the DERIVED bounding-box width of the
# location boundary (see ``_sanitize_map3d``), never as a precondition.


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


# === Location gallery ===

def build_gallery_payload(location_name: str) -> Dict[str, Any]:
    """List all gallery images of a location (with background status)."""
    loc = resolve_location(location_name)
    loc_id = loc["id"] if loc and loc.get("id") else location_name
    images = list_gallery_images(location_name)
    bg_images = get_background_images(loc_id)
    image_rooms = get_gallery_image_rooms(loc_id)
    image_types = get_gallery_image_types(loc_id)
    image_metas = get_gallery_image_metas(loc_id)
    prompts = get_all_gallery_prompts(loc_id)
    # Rooms for the dropdown in the frontend
    location_rooms = []
    if loc:
        for room in loc.get("rooms", []):
            location_rooms.append({
                "id": room.get("id", ""),
                "name": room.get("name", ""),
            })
    return {
        "images": images,
        "background_images": bg_images,
        "image_prompts": prompts,
        "image_rooms": image_rooms,
        "image_types": image_types,
        "image_metas": image_metas,
        "location_rooms": location_rooms,
        "location": location_name,
    }


def _add_lora_options(opt: Dict[str, Any], backend: Any) -> None:
    """``has_loras`` + this backend's LoRA-library entries ([{name, missing}],
    backend-scoped) on an options row — only for a backend that consumes
    LoRAs at all (``supports_loras``)."""
    if not getattr(backend, "supports_loras", False):
        return
    from app.core.config import get_lora_options
    opt["has_loras"] = True
    opt["lora_options"] = get_lora_options(
        backend.name, lora_filter=getattr(backend, "lora_filter", "") or "")


def _video_backend_option(backend: Any) -> Dict[str, Any]:
    """One options row of a VIDEO backend (the animate dialog's picker): the
    image-only fields (styles, family, negative prompt, target model) do not
    apply to an image-to-video render."""
    opt: Dict[str, Any] = {
        "type": "backend",
        "name": backend.name,
        "label": backend.name if backend.available else f"{backend.name} (offline?)",
        "available": backend.available,
        "media": "video",
        "category": getattr(backend, "category", "") or "",
        "ref_slot_count": int(getattr(backend, "ref_slot_count", 0) or 0),
    }
    _add_lora_options(opt, backend)
    return opt


def _magic_option(backend: Any, occasion: str) -> Optional[bool]:
    """The Magic Prompt preset of an explicit pick of ``backend`` in a dialog of
    ``occasion``: the switch of the first chain entry whose glob names it, else
    the hub default; None when the alias does not offer Magic Prompt."""
    from app.imagegen import magic_prompt
    hub_default = magic_prompt.supported(backend)
    if hub_default is None:
        return None
    if occasion:
        import fnmatch
        from app.imagegen.routing import chain_for
        try:
            entries = chain_for(occasion)
        except Exception:  # noqa: BLE001 — an unknown occasion has no entries
            entries = []
        for spec, _source, _pos in entries:
            if fnmatch.fnmatch(backend.name.lower(), str(spec).lower()):
                stored = magic_prompt.entry_value(occasion, spec)
                if stored is not None:
                    return stored
                break
    return hub_default


def build_imagegen_options(occasion: str = "", character: str = "", *,
                           use_source_as_reference: bool = False,
                           has_reference: Optional[bool] = None) -> Dict[str, Any]:
    """Returns the available image-generation backends (the dialogs' backend
    list).

    With ``occasion``, the answer also says what the image routing resolves
    that occasion to right now (``routing.explain_occasion`` — never probes):
    ``occasion``, ``resolved`` (backend name or None), ``via``, ``reason`` and
    the evaluated ``chain``. ``character`` puts that character's own match in
    front of a character-scoped chain (position 0), applies its backend
    switches and — like the render façade — the img2img preference of a
    render that slots the character's profile image. A profile render does
    this only with ``use_source_as_reference``. ``has_reference`` overrides
    that inference for callers with an already resolved reference context.
    The caller decides whether the requesting user may see that character's
    routing. An unknown occasion raises ``UnknownOccasionError`` (the route
    answers 400).

    The ``video`` occasion (media "video", the animate dialog) lists the
    VIDEO backends instead of the image generators, ``resolved`` being what
    its "video" chain picks; ``has_loras``/``lora_options`` appear on every
    row whose backend consumes LoRAs (``supports_loras``).
    """
    from app.core.prompt_adapters import get_target_model

    from app.imagegen.base import media_generation_enabled
    from app.imagegen.service import get_image_service
    # The world's master switch travels with every options answer: the render
    # dialogs disable their Generate button on it instead of letting the user
    # compose a prompt that the server will only refuse (409).
    media_on = media_generation_enabled()
    # The occasion's media kind decides WHICH backends are listed: a video
    # occasion (the animate dialog) lists the video backends, every other
    # occasion the ordinary image generators.
    occasion_media = "image"
    if occasion:
        from app.imagegen.occasions import get_occasion
        # UnknownOccasionError before anything else
        occasion_media = get_occasion(occasion).get("media") or "image"
    imagegen = get_image_service()
    if not imagegen.enabled:
        result: Dict[str, Any] = {"options": [], "media_generation_enabled": media_on}
        if occasion:
            # No image service = nothing a render could run on; the same keys
            # as below so the dialog reads one shape.
            result.update({"occasion": occasion, "resolved": None, "via": "none",
                           "reason": "image generation is not available",
                           "chain": []})
        return result

    options = []
    # Backends (CivitAI, Together, LocalAI, …). Every ENABLED backend is
    # offered — availability is resolved by the server at generation time via
    # match_backend. Do NOT pre-filter on b.available, otherwise a freshly
    # configured / not-yet-probed cloud backend disappears from the
    # "Service (match)" selection.
    for b in imagegen.backends:
        if not b.instance_enabled:
            continue
        if occasion_media == "video":
            if getattr(b, "MEDIA_TYPE", "image") == "video":
                options.append(_video_backend_option(b))
            continue
        # IMAGE options only — video backends appear only for the video
        # occasion and must not appear as image targets.
        if not is_generator_backend(b):
            continue
        opt = {
            "type": "backend",
            "name": b.name,
            "label": b.name if b.available else f"{b.name} (offline?)",
            "available": b.available,
            # Purpose category (e.g. "inpaint") + default prompt — the render
            # dialogs filter on the category and prefill the prompt from it.
            "category": getattr(b, "category", "") or "",
            "image_family": getattr(b, "image_family", "") or "",
            "prompt": getattr(b, "default_prompt", "") or "",
            "ref_slot_count": int(getattr(b, "ref_slot_count", 0) or 0),
            # RESOLVED tri-state (auto/yes/no -> bool, one rule in
            # negation_fold.backend_supports_negative, read off the backend
            # instance). False = no negative input: the dialog hides the
            # field and the composer folds the negative into the prompt.
            "supports_negative_prompt": bool(
                getattr(b, "supports_negative_prompt", True)),
            "target_model": get_target_model(
                getattr(b, "image_family", "") or "", getattr(b, "model", "") or ""),
            # Magic Prompt preset for an explicit pick of this backend: the
            # switch of the occasion's chain entry naming it, else the hub
            # default; None = the alias does not offer it (no checkbox).
            "magic_prompt": _magic_option(b, occasion),
        }
        # Use-case styles resolved for THIS backend (family + model): the
        # dialogs show the style as an editable prompt part, so the FINAL
        # prompt is fully visible before generating (house rule) — submit
        # sets settings_applied and the server prepends nothing.
        from app.core.config import resolve_use_case_style as _rucs
        _styles = {}
        for _uc in ("location", "building", "building_outdoor",
                    "room_model", "room_model_outdoor",
                    "building_back", "building_side",
                    "building_outdoor_back", "building_outdoor_side",
                    "room_model_back", "room_model_side",
                    "room_model_outdoor_back", "room_model_outdoor_side"):
            try:
                _styles[_uc] = _rucs(
                    _uc, opt["image_family"],
                    backend_model=getattr(b, "model", "") or "").get("prompt_style", "")
            except Exception:
                _styles[_uc] = ""
        opt["prompt_styles"] = _styles
        # Backend with a model list (e.g. Together.ai) — offer as a selection.
        backend_models = getattr(b, 'available_models', [])
        if backend_models:
            opt["models"] = backend_models
            opt["default_model"] = getattr(b, 'model', backend_models[0])
        # LoRA selection in the image-gen dialog — fed from the consolidated
        # LoRA library, the single source (the endpoint's live listing only
        # feeds the discovery sync). Backend-scoped (user decision 2026-07-16):
        # only THIS backend's LoRAs are offered, as [{name, missing}] — manual
        # entries whose LoRA vanished stay offered, marked missing. Transfer:
        # localai as <lora:> prompt tag, openai_diffusion as
        # lora_NN/strength_NN params (the backend's ``supports_loras``).
        _add_lora_options(opt, b)
        options.append(opt)
    result = {"options": options, "media_generation_enabled": media_on}
    # What the occasion's chain resolves to right now (image routing) — the
    # dialogs show it as "Auto (routing) → <backend>" and scope LoRAs/slots on it.
    if occasion:
        from app.imagegen.routing import explain_occasion
        from app.imagegen.service import render_has_reference_image
        # The same reference preference as the render: portraits opt in,
        # other character renders use their ordinary identity reference.
        has_ref = (bool(character) and render_has_reference_image(
            character, set_profile=occasion == "profile" and not use_source_as_reference)
            if has_reference is None else bool(has_reference))
        row = explain_occasion(occasion, character=character, has_ref=has_ref)
        result.update({"occasion": occasion, "resolved": row["resolved"],
                       "via": row["via"], "reason": row["reason"],
                       "chain": row["chain"]})
        # The dialogs' pose-check controls: offered for occasions with
        # people, the checkbox preset from the occasion's routing switch.
        from app.imagegen import pose_check as _pose_check
        result["pose_check"] = {"supported": _pose_check.supported(occasion),
                                "default": _pose_check.enabled_for(occasion)}
        # The Magic Prompt preset of "Auto (routing)": the resolved entry's
        # switch, else the hub default of the resolved backend.
        from app.imagegen import magic_prompt as _magic
        result["magic_prompt"] = _magic.preset_of(row)
    return result


def delete_gallery_image(location_name: str, image_name: str) -> Dict[str, Any]:
    """Delete a gallery image (by id or name); the route checks path traversal."""
    loc = resolve_location(location_name)
    loc_id = loc["id"] if loc and loc.get("id") else location_name

    gallery_dir = get_gallery_dir(loc_id)
    image_path = gallery_dir / image_name
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Bild nicht gefunden")

    before = variant_pictures.kind_here(loc_id, image_name)
    image_path.unlink()

    # If the image was marked as a background, remove the marker
    remove_background_image(loc_id, image_name)
    remove_gallery_image_room(loc_id, image_name)
    remove_gallery_image_type(loc_id, image_name)
    variant_pictures.show_own(loc_id, image_name, before)

    return {"status": "success", "deleted": image_name}


def assign_gallery_image_room(location_name: str, image_name: str,
                              room_id: str) -> Dict[str, Any]:
    """Set the room of a gallery image."""
    loc = resolve_location(location_name)
    loc_id = loc["id"] if loc and loc.get("id") else location_name

    gallery_dir = get_gallery_dir(loc_id)
    image_path = gallery_dir / image_name
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Bild nicht gefunden")

    before = variant_pictures.kind_here(loc_id, image_name)
    variant_pictures.said_by_hand(loc_id, image_name)
    set_gallery_image_room(loc_id, image_name, room_id)
    variant_pictures.show_own(loc_id, image_name, before)
    return {"status": "success", "image": image_name, "room": room_id}


def assign_gallery_image_type(location_name: str, image_name: str,
                              image_type: str) -> Dict[str, Any]:
    """Set the type of a gallery image (day/night/building-<view> or
    empty)."""
    from app.core.view_prompts import BUILDING_TYPES
    if image_type and image_type not in ("day", "night", *BUILDING_TYPES):
        raise HTTPException(
            status_code=400,
            detail="Type must be 'day', 'night', one of "
                   + ", ".join(f"'{t}'" for t in BUILDING_TYPES) + " or empty")

    loc = resolve_location(location_name)
    loc_id = loc["id"] if loc and loc.get("id") else location_name

    gallery_dir = get_gallery_dir(loc_id)
    image_path = gallery_dir / image_name
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Bild nicht gefunden")

    before = variant_pictures.kind_here(loc_id, image_name)
    variant_pictures.said_by_hand(loc_id, image_name)
    set_gallery_image_type(loc_id, image_name, image_type)
    variant_pictures.show_own(loc_id, image_name, before)
    return {"status": "success", "image": image_name, "type": image_type}


# === Background images ===

def _location_image_width() -> int:
    try:
        return int(os.environ.get("LOCATION_IMAGE_WIDTH", "1280"))
    except (TypeError, ValueError):
        return 1280


def _location_image_height() -> int:
    try:
        return int(os.environ.get("LOCATION_IMAGE_HEIGHT", "720"))
    except (TypeError, ValueError):
        return 720


# Free image resolution + floor-plan proportions (2026-07-25). A 2 x 5 m room
# rendered at 1024² becomes an unusably square diorama — the fix pulls on two
# ropes at once: the caller may pick the pixel size, and the prompt states the
# footprint the floor plan actually has.
IMAGE_DIM_MIN = 256
IMAGE_DIM_MAX = 2048
IMAGE_DIM_GRID = 64
# Up to this ratio a room is called "square", above it "rectangular". The
# threshold for the length CLAUSE lives in prompt_compose (RATIO_MIN) — this
# one only picks the shape word.
ROOM_SQUARE_MAX_RATIO = 1.05


def _clamp_image_dim(value: Any) -> int:
    """A caller-supplied image edge in pixels, rounded to the 64-px grid every
    diffusion backend expects and clamped to 256..2048. 0 = nothing usable was
    passed (the use-case/backend default stays)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0
    if v <= 0:
        return 0
    v = round(v / IMAGE_DIM_GRID) * IMAGE_DIM_GRID
    return int(max(IMAGE_DIM_MIN, min(IMAGE_DIM_MAX, v)))


def room_shape_hint(location: Optional[Dict[str, Any]],
                    room: Optional[Dict[str, Any]],
                    outdoor: bool = False) -> Optional["ShapeHint"]:
    """The room's footprint as a :class:`ShapeHint`, or None when there is
    nothing worth saying (no layout rectangle, or square without a scale
    anchor).

    This is a BUILDER, not a renderer: the wording per prompt family lives in
    ``prompt_compose.render_hint``. The rectangle (``layout.w`` x ``layout.d``)
    is the only place that knows a room is long and narrow — without the hint
    the generator answers every room with the same square box. The real
    metres come from ``scene_recipe.room_size_m`` (geometry lives in exactly
    one place); a location without a scale anchor keeps the bare proportion.
    """
    from app.core.prompt_compose import RATIO_MIN, ShapeHint
    lay = (room or {}).get("layout") or {}
    try:
        w = float(lay.get("w") or 0)
        d = float(lay.get("d") or 0)
    except (TypeError, ValueError):
        return None
    lo, hi = min(w, d), max(w, d)
    if lo <= 0:
        return None
    ratio = hi / lo
    from app.core.scene_recipe import room_size_m
    size = room_size_m(location or {}, room or {})
    if not size and ratio < RATIO_MIN:
        return None  # square-ish and sizeless — the style says it all
    long_m = short_m = None
    if size:
        long_m, short_m = max(size), min(size)
    return ShapeHint(
        shape="square" if ratio < ROOM_SQUARE_MAX_RATIO else "rectangular",
        long_m=long_m, short_m=short_m,
        surface="ground base" if outdoor else "floor slab",
        ratio=ratio)


def resolve_background_path(location_name: str, room: str = "",
                            file: str = "") -> Optional[Path]:
    """Resolve the background image of a location (by id or name).

    With an active disruption/danger event that has a rendered image_path,
    the event image is served. Within the resolve-linger window the
    resolved_image_path. Otherwise the normal location background.
    Multi-room: the swap applies to all rooms of the location (consistent
    with the location-wide block rule).

    ``file`` pins a concrete background image so the HUD scene tile shows
    ONE image steadily between polls, without a random pick per request.
    An active event image takes precedence and ignores ``file``.

    Day/night is NOT a parameter: ``get_background_path`` asks the game
    calendar itself, so no caller (least of all a browser) can decide what
    time of day the world is in.
    """
    # location_name can be an id or a name — the event swap needs the id.
    bg_path: Optional[Path] = None
    try:
        from app.core.event_images import get_effective_background_event
        from app.models.world import resolve_location
        _loc = resolve_location(location_name)
        _loc_id = _loc.get("id", "") if _loc else ""
        if _loc_id:
            bg_path = get_effective_background_event(_loc_id)
    except Exception as _e:
        logger.debug("event-bg lookup failed: %s", _e)

    if (not bg_path or not bg_path.exists()) and file:
        bg_path = get_background_file_path(location_name, file)
    if not bg_path or not bg_path.exists():
        bg_path = get_background_path(location_name, room=room)
    return bg_path


def save_uploaded_background(location_name: str, filename: str, content: bytes,
                             room_id: str) -> Dict[str, Any]:
    """Store an uploaded background image for a location (optional room).

    Saves into the location's gallery, registers it as a background and maps
    it to the room if given — the same save/register path as generation.
    """
    from app.models.world import (get_gallery_dir, toggle_background_image,
                                   set_gallery_image_room)
    from app.core.timeutils import utc_now
    from pathlib import Path as _Path

    location = resolve_location(location_name)
    if not location:
        raise HTTPException(status_code=404, detail=f"Ort '{location_name}' nicht gefunden")
    loc_id = location.get("id") or location_name

    fname = (filename or "").lower()
    ext = _Path(fname).suffix or ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(status_code=400, detail="Format nicht unterstützt")

    gallery_dir = get_gallery_dir(loc_id)
    gallery_dir.mkdir(parents=True, exist_ok=True)
    image_name = f"{loc_id}_{utc_now().strftime('%Y%m%d%H%M%S')}{ext}"
    (gallery_dir / image_name).write_bytes(content)

    toggle_background_image(loc_id, image_name)
    if room_id:
        try:
            set_gallery_image_room(location_name, image_name, room_id)
        except Exception as e:
            logger.debug("set_gallery_image_room beim Upload fehlgeschlagen: %s", e)
    variant_pictures.show_own(loc_id, image_name)
    return {"status": "success", "image": image_name, "room_id": room_id}


async def generate_location_background(location_name: str,
                                       custom_prompt: str) -> Dict[str, Any]:
    """Generate a background image for a location (by id or name) on the
    "location" chain of the image routing."""
    # Resolve the location by id or name
    location = resolve_location(location_name)
    if not location:
        raise HTTPException(status_code=404, detail=f"Location '{location_name}' not found")

    description = location.get("description", location_name)

    # SUBJECT only — the framing tail ("wide angle establishing shot, no
    # people, … 16:9 aspect ratio") is what the location style already says;
    # as a second copy it fought the real canvas size (legacy tail, N7).
    prompt = custom_prompt or description

    # Core image SERVICE (wave-6 split) — NOT the skill-manager lookup: the
    # TakePhoto VERB kept SKILL_ID "image_generation" for its per-character
    # config, but has no backends/pool (crashed with AttributeError and left
    # the location-image track pending forever).
    from app.imagegen.service import get_image_service
    img_skill = get_image_service()
    if not img_skill or not img_skill.enabled:
        raise HTTPException(status_code=503, detail="Image service not available")

    # New locations render on the "location" chain of the image routing
    # (this path read no default before — a deliberate change, see the spec).
    from app.core.atmosphere_zones import location_point
    from app.core.prompt_compose import compose as _compose
    from app.core.prompt_compose import outdoor_conditions as _conditions
    from app.imagegen.routing import NoRouteError, route_meta, run_routed
    _agent = location.get("name", location_name)

    def _render(b):
        """Style/negative for ``b`` — a re-run after a failure composes for
        the next backend of the chain."""
        # An open-air location is painted in TODAY's weather; an interior is
        # not (its light comes from the use-case style, and there is no snow
        # indoors).
        composed = _compose(use_case="location", subject=prompt, backend=b,
                            conditions=_conditions(is_outdoor_room(location, ""),
                                                   at=location_point(location)))
        for _w in composed.warnings:
            logger.info("Prompt composer (location/background): %s", _w)
        # Location background: full resolution — used as a background scene
        # image, no downscale. Fresh seed per call — avoids backend-side cache
        # hits (memory: feedback_no_new_image_sentinel).
        import random as _rnd
        params = {"width": _location_image_width(), "height": _location_image_height(),
                  "seed": _rnd.randint(1, 2**31 - 1)}
        _log_meta = {"agent_name": _agent, "original_prompt": prompt,
                     "auto_enhance": False, "compose": composed.meta}

        # EVERY backend goes through its per-backend GPU queue channel —
        # never two renders in parallel on one backend.
        def _op(bb):
            return img_skill.run_on_backend_channel(
                bb, lambda: bb.generate(composed.prompt, composed.negative, params,
                                        log_meta=_log_meta),
                task_type="image_gen", agent_name=_agent)
        images, used = img_skill.run_on_backend(b, op=_op)
        return images, used

    try:
        (images, backend), route = await asyncio.to_thread(
            run_routed, "location", _render, pool=img_skill.pool)
    except MediaGenerationDisabled:
        raise
    except BackendBusyError as _busy:
        raise HTTPException(status_code=503,
                            detail=f"The image backend is busy — please try again later ({_busy})")
    except NoRouteError as _nr:
        raise HTTPException(status_code=503, detail=str(_nr))
    except RuntimeError as _err:
        raise HTTPException(status_code=500, detail=str(_err))

    # Save into the gallery + reference as background
    loc_id = location.get("id", location_name)
    async with write_gate.writing_async():
        if not resolve_location(loc_id):
            raise HTTPException(status_code=404, detail=_LOCATION_GONE)
        gallery_dir = get_gallery_dir(loc_id)
        gallery_dir.mkdir(parents=True, exist_ok=True)
        image_name = _new_image_name()
        image_path = gallery_dir / image_name
        image_path.write_bytes(images[0])

        # Automatically mark as background
        toggle_background_image(loc_id, image_name)
        set_gallery_image_meta(loc_id, image_name, {
            "backend": backend.name, "backend_type": backend.api_type,
            "model": getattr(backend, "model", "") or "", "loras": [],
            **route_meta(route)})
    await asyncio.to_thread(variant_pictures.show_own, loc_id, image_name)

    logger.info("Image generated + marked as background: %s (%s) -> gallery/%s/%s",
                location['name'], loc_id, loc_id, image_name)
    return {"status": "success", "location": location["name"], "location_id": loc_id}


def clear_location_backgrounds(location_name: str) -> Dict[str, Any]:
    """Delete the background-image references of a location (by id or name)."""
    loc = resolve_location(location_name)
    loc_id = loc["id"] if loc and loc.get("id") else location_name
    # Remove all background markers
    for img in get_background_images(loc_id):
        toggle_background_image(loc_id, img)
    variant_pictures.said_by_hand(loc_id)
    return {"status": "success", "location": location_name}


# === prompt-changed flag ===

def set_location_prompt_changed(location_id: str, room_id: str,
                                value: Any) -> Dict[str, Any]:
    """Sets or removes the prompt_changed flag for a location or a room.

    Without ``room_id`` the flag is set/removed at location level.
    """
    from app.models.world import (_load_world_data, upsert_location,
                                  world_write_lock)

    if not value:
        # Remove the flag
        if room_id:
            ok = clear_room_prompt_changed(location_id, room_id)
        else:
            ok = clear_location_prompt_changed(location_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Location/Raum nicht gefunden")
        return {"status": "success", "prompt_changed": False}
    else:
        # Set the flag — fresh read under the write lock, one location back.
        with world_write_lock:
            data = _load_world_data()
            for loc in data.get("locations", []):
                if loc.get("id") == location_id:
                    if room_id:
                        for room in loc.get("rooms", []):
                            if room.get("id") == room_id:
                                room["prompt_changed"] = True
                                upsert_location(loc, sync_world=False)
                                return {"status": "success", "prompt_changed": True}
                        raise HTTPException(status_code=404, detail="Raum nicht gefunden")
                    else:
                        loc["prompt_changed"] = True
                        upsert_location(loc, sync_world=False)
                        return {"status": "success", "prompt_changed": True}
            raise HTTPException(status_code=404, detail="Location nicht gefunden")


# === Gallery image generation ===

def resolve_gallery_subject(location: Dict[str, Any], room_id: str,
                            prompt_type: str, fallback: str = "") -> str:
    """The SUBJECT text of a gallery render — room+type > room > location+type
    > location description. One chain, used by the generate path and by the
    compose preview, so the dialog never has to guess it client-side.
    """
    from app.core.view_prompts import building_view
    description = ""
    if room_id:
        room = get_room_by_id(location, room_id)
        if room:
            # Room with prompt type: prefer the room's day/night prompt
            if prompt_type == "day":
                description = (room.get("image_prompt_day", "") or "").strip()
            elif prompt_type == "night":
                description = (room.get("image_prompt_night", "") or "").strip()
            elif building_view(prompt_type):
                # Room-model source image: dedicated per-room prompt,
                # else the room text (mirrors the gallery dialog).
                description = ((room.get("image_prompt_building", "") or "").strip()
                               or (room.get("description", "") or "").strip())
            if not description:
                description = room.get("image_prompt_day", "") or room.get("description", "")
    if not description and prompt_type == "day":
        description = location.get("image_prompt_day", "").strip()
    elif not description and prompt_type == "night":
        description = location.get("image_prompt_night", "").strip()
    elif not description and building_view(prompt_type):
        description = location.get("image_prompt_building", "").strip()
    if not description:
        description = location.get("description", location.get("name", fallback))
    return description


def gallery_use_case(location: Dict[str, Any], room_id: str,
                     prompt_type: str) -> str:
    """The use case a gallery render belongs to.

    A building-view render FOR A ROOM is the room-model source — its own use
    case (open cutaway); the building exterior style would demand a "single
    building" even for a park room. Both split further on the indoor/outdoor
    flag (room overrides location): an outdoor location's building is a
    scene diorama, an outdoor room an open-air area. The VIEW the type names
    (``building-back`` …) then picks the base's back/side sibling
    (``view_prompts.view_use_case``); the front keeps the base.
    """
    from app.core.view_prompts import building_view, view_use_case
    view = building_view(prompt_type)
    if view:
        base = (("room_model_outdoor" if is_outdoor_room(location, room_id)
                 else "room_model") if room_id
                else ("building_outdoor" if is_outdoor_room(location, "")
                      else "building"))
        return view_use_case(base, view)
    return "location"


#: What a building-view use case shows, for the role sentence of its slotted front
#: (``view_prompts.view_reference_sentence``) — longest prefix first.
_VIEW_NOUNS = (("room_model_outdoor", "open-air area"), ("room_model", "set piece"),
               ("building_outdoor", "outdoor scene"), ("building", "building"))


def _view_noun(use_case: str) -> str:
    """The noun of ``use_case`` in ``_VIEW_NOUNS`` ("subject" for any other)."""
    return next((noun for prefix, noun in _VIEW_NOUNS if (use_case or "").startswith(prefix)), "subject")


def is_outdoor_room(location: Dict[str, Any], room_id: str) -> bool:
    """Indoor/outdoor of a room (falls back to the location's own flag)."""
    from app.models.world import resolve_indoor_flag
    room = get_room_by_id(location, room_id) if room_id else None
    return resolve_indoor_flag(location, room) == "outdoor"


def gallery_conditions(location: Dict[str, Any], room_id: str,
                       use_case: str) -> str:
    """The outdoor weather clause for a gallery render — ``""`` when none.

    Two conditions have to hold. The render must be a PICTURE OF THE WORLD
    (use case ``location``): the ``room_model*``/``building*`` cases
    are isolated 3D-asset renders on a plain ground with deliberately flat,
    shadowless lighting, and a snowstorm would wreck exactly that. And the
    place has to be open air — the room's flag wins over the location's.
    """
    from app.core.atmosphere_zones import location_point
    from app.core.prompt_compose import outdoor_conditions
    return outdoor_conditions(use_case == "location"
                              and is_outdoor_room(location, room_id),
                              at=location_point(location))


def compose_preview_core(data: Dict[str, Any]) -> Dict[str, Any]:
    """The finished prompt for a render occasion, without generating it.

    Feeds the render dialog's prefill so dialog and batch go through the SAME
    composer (the dialog used to concatenate style + subject itself and
    guessed the use case client-side). Request:
    ``{use_case?, subject?, location_id, room_id?, backend}``.
    """
    location_id = (data.get("location_id") or "").strip()
    location = resolve_location(location_id)
    if not location:
        raise HTTPException(status_code=404,
                            detail=f"Location '{location_id}' not found")
    room_id = (data.get("room_id") or "").strip()
    prompt_type = (data.get("prompt_type") or "building-front").strip()
    # A day/night variant of a gallery image: the subject the variant renders without a prompt of its own.
    variant_of = (data.get("variant_of") or "").strip()
    if variant_of:
        if prompt_type not in ("day", "night"):
            raise HTTPException(status_code=400, detail="A variant is of type 'day' or 'night'")
        return {"prompt": time_variant_subject(location, variant_of, prompt_type), "negative": "",
                "warnings": [], "use_case": "location", "llm_composed": False,
                "cache_hit": False, "supports_negative_prompt": True,
                "negative_folded": []}
    use_case = ((data.get("use_case") or "").strip()
                or gallery_use_case(location, room_id, prompt_type))
    subject = (data.get("subject") or "").strip() or resolve_gallery_subject(
        location, room_id, prompt_type, location_id)

    # A back/side view says so at the head of the subject (the use case only
    # knows "back" or "side"; left vs right is this phrase).
    #
    # DELIBERATELY BEFORE the `subject_only` early return: a regenerate of a
    # building-view image asks for the BARE subject, and that bare subject has
    # to keep saying which view it is — the self-reference (the image itself,
    # slotted as reference) plus this phrase are the only two things that hold
    # the view there. No double prefix can result: the regenerate sends its
    # text back as `custom_prompt`, which never runs through this chain again.
    from app.core.view_prompts import building_view, view_subject
    _view = building_view(prompt_type)
    if _view:
        subject = view_subject(_view, subject)

    # The regenerate dialog needs the bare SUBJECT: its prompt is a literal
    # adjustment order, so it gets no style, no hint and no guard — but the
    # resolution chain must still live in exactly one place.
    if data.get("subject_only"):
        return {"prompt": subject, "negative": "", "warnings": [],
                "use_case": use_case, "llm_composed": False,
                "cache_hit": False, "supports_negative_prompt": True,
                "negative_folded": []}

    # The backend only supplies the family (image_family/model) — availability
    # does not matter for a text preview, so take the configured instance by
    # name instead of probing it.
    backend = None
    backend_name = (data.get("backend") or "").strip()
    if backend_name:
        from app.imagegen.service import get_image_service
        _svc = get_image_service()
        backend = next((b for b in (getattr(_svc, "backends", None) or [])
                        if b.name == backend_name), None)

    hints = []
    if room_id:
        _sh = room_shape_hint(location, get_room_by_id(location, room_id),
                              outdoor=is_outdoor_room(location, room_id))
        if _sh:
            hints.append(_sh)
    from app.core.prompt_compose import compose as _compose
    composed = _compose(use_case=use_case, subject=subject, backend=backend,
                        hints=hints,
                        conditions=gallery_conditions(location, room_id,
                                                      use_case))

    # LLM stage: explicit request from the dialog button wins; without the
    # field the use-case flag decides (auto-prefill). Explicit false = off.
    from app.core import config as _cfg
    _want = data.get("llm")
    if (bool(_want) if _want is not None
            else _cfg.use_case_llm_compose(use_case)):
        from app.core.prompt_compose_llm import llm_compose
        composed = llm_compose(composed, use_case=use_case, subject=subject,
                               family=composed.meta.get("family", "keywords"),
                               force=bool(data.get("recompose")))

    # Backends without a negative input: the preview must show what the
    # engine will really see (final-prompt rule) — fold here, exactly like
    # the handoff does. The dialog then hides the negative field. Folding
    # twice is a no-op: the handoff skips every item the prompt already
    # negates, so the same terms are never appended a second time.
    prompt_out, negative_out = composed.prompt, composed.negative
    folded: List[str] = []
    supports_negative = True
    mode = "send"
    if backend is not None:
        mode = str(getattr(backend, "negative_mode", "send") or "send")
        supports_negative = mode == "send"
    if negative_out and mode != "send":
        # The same rule as the handoff (ImageBackend.generate): fold on a
        # backend without a negative input, drop on one that ignores it.
        if mode == "fold":
            from app.imagegen.negation_fold import fold_negatives
            prompt_out, folded = fold_negatives(
                prompt_out, negative_out, composed.meta.get("family", "keywords"))
        negative_out = ""

    return {"prompt": prompt_out, "negative": negative_out,
            "warnings": composed.warnings, "use_case": use_case,
            "llm_composed": bool(composed.meta.get("llm_composed")),
            "cache_hit": bool(composed.meta.get("cache_hit")),
            "supports_negative_prompt": supports_negative,
            "negative_folded": folded}


def gallery_makes(location: Dict[str, Any], data: Dict[str, Any]) -> List[str]:
    """What a gallery request makes, as its task says it (``track_start(makes=…)``): the type of picture of this place or room."""
    place, room = str(location.get("id") or ""), str(data.get("room_id") or "").strip()
    source = str(data.get("reference_image") or "").strip()
    if not room and source:         # an adjusted picture stays in the room of its source
        room = get_gallery_image_rooms(place).get(source, "")
    return ["gallery", place, room, str(data.get("prompt_type") or "").strip()]


async def generate_gallery_image_core(location_name: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Actual generation logic — fired by the single mode as a background
    task and awaited directly by the batch mode (dispatchers in
    app/routes/world.py).
    """
    import time

    try:
        custom_prompt = data.get("prompt", "").strip()
        room_id = data.get("room_id", "").strip()
        # A regenerate/adjust is a VARIANT of its source image: without an
        # explicit room_id it inherits the source's room assignment — the
        # adjust dialog never sends one, and the result silently landed as a
        # location-level image (finding 2026-07-26, "Adjust image — kitchen").
        if not room_id and (data.get("reference_image") or "").strip():
            from app.models.world import get_gallery_image_rooms
            room_id = get_gallery_image_rooms(location_name).get(
                (data.get("reference_image") or "").strip(), "")
        prompt_type = data.get("prompt_type", "").strip()  # day/night/building-<view>
        backend_name = data.get("backend", "").strip()
        loras_override = data.get("loras")
        model_override = data.get("model_override", "").strip()
        batch_track_id = data.get("_batch_track_id", "")

        location = resolve_location(location_name)
        if not location:
            raise HTTPException(status_code=404, detail=f"Location '{location_name}' not found")
        # What the render starts from; compared again when its result is stored.
        _location_prompts = prompts_of(location)
        _room_prompts = prompts_of(get_room_by_id(location, room_id)) if room_id else {}
        _replace_src = (data.get("reference_image") or "").strip() if data.get("replace_source") else ""
        _replaced = (write_gate.fingerprint(get_gallery_dir(location.get("id", location_name)) / _replace_src)
                     if _replace_src and "/" not in _replace_src and ".." not in _replace_src else "")

        # Prompt source: custom_prompt > room+type > room > prompt type > location description.
        # Subject only — framing/style come from the use case.
        prompt = custom_prompt or resolve_gallery_subject(
            location, room_id, prompt_type, location_name)
        from app.core.view_prompts import building_view, view_subject
        _view = building_view(prompt_type)
        # Composed subjects get the view phrase; a dialog prompt arrives final
        # (settings_applied) and already carries it from the preview.
        if _view and not custom_prompt:
            prompt = view_subject(_view, prompt)

        # Core image SERVICE — not the skill-manager lookup (see the
        # generate_location_image comment; TakePhoto has no backends).
        from app.imagegen.service import get_image_service
        img_skill = get_image_service()
        if not img_skill or not img_skill.enabled:
            raise HTTPException(status_code=503, detail="Image service not available")

        # An explicit dialog pick renders on exactly that backend — no
        # routing, no fallback (503 when it is not available; the single-mode
        # route checked it already, this catches a backend that dropped out
        # since). No pick = the "location" occasion of the image routing
        # (chain + re-run on the next entry after a failure). Neither path
        # probes every backend here: the explicit check probes the matching
        # ones (off the event loop), the routing its intended entry.
        backend = None
        if backend_name:
            from app.core.explicit_backend import require_explicit_backend_async
            backend = await require_explicit_backend_async(backend_name)
        explicit = backend is not None
        _attempt = {"n": 0}

        # Regenerate (self-reference): the prompt is a literal adjustment
        # instruction — no use-case prefix, no use-case negative.
        _is_regen = bool(data.get("use_source_as_reference"))
        _improve = (data.get("improvement_request") or "").strip()
        if _is_regen and _improve:
            from app.skills.image_regenerate import enhance_prompt
            prompt = await asyncio.to_thread(enhance_prompt, prompt, _improve, None)
            logger.info("Regenerate prompt rewritten via enhance_prompt: %s", prompt[:120])
        from app.core import config as _cfg
        _uc_name = gallery_use_case(location, room_id, prompt_type)
        _front_ref = (data.get("front_reference") or "").strip()
        _has_ref = ((_is_regen and bool((data.get("reference_image") or "").strip()))
                    or bool(_view and _view != "front" and _front_ref))
        _agent = location.get("name", location_name)

        from app.core.task_queue import get_task_queue
        _tq = get_task_queue()
        if batch_track_id:
            _track_id = batch_track_id
        else:
            _track_id = _tq.track_start(
                "image_gen", "Location image", agent_name=_agent,
                provider=(backend.name if explicit else ""), start_running=False,
                makes=gallery_makes(location, {"room_id": room_id, "prompt_type": prompt_type}))

        def _render(b) -> Dict[str, Any]:
            """Everything backend-dependent, built FOR ``b`` — the routing
            calls it again with the next backend after a failure."""
            first = _attempt["n"] == 0
            _attempt["n"] += 1
            _ucp = _cfg.resolve_use_case_style(
                _uc_name, getattr(b, "image_family", "") or "",
                backend_model=getattr(b, "model", "") or "")
            compose_meta: Dict[str, Any] = {}
            warnings: List[str] = []
            # A dialog-final prompt belongs to the backend it was composed
            # for: the explicit pick, or under "Auto (routing)" the backend
            # the chain resolves FIRST (the one the dialog showed). A re-run
            # on another backend composes for that backend instead.
            verbatim = bool(data.get("settings_applied")) and (explicit or first)
            if _is_regen:
                full_prompt, negative = prompt, ""
            elif verbatim:
                full_prompt = prompt
                negative = ((data.get("negative_prompt") or "").strip()
                            or _ucp.get("prompt_negative", ""))
                compose_meta = {"use_case": _uc_name, "settings_applied": True,
                                "llm_composed": bool(data.get("llm_composed")),
                                "cache_hit": bool(data.get("cache_hit"))}
            else:
                subject = prompt
                if data.get("settings_applied"):
                    # The dialog's final prompt was built for another backend:
                    # render the gallery's own subject for THIS one.
                    subject = resolve_gallery_subject(location, room_id, prompt_type,
                                                      location_name)
                    if _view:
                        subject = view_subject(_view, subject)
                from app.core.prompt_compose import compose as _compose
                _hints = []
                if room_id:
                    _sh = room_shape_hint(location, get_room_by_id(location, room_id),
                                          outdoor=is_outdoor_room(location, room_id))
                    if _sh:
                        _hints.append(_sh)
                _composed = _compose(use_case=_uc_name, subject=subject, backend=b,
                                     hints=_hints,
                                     conditions=gallery_conditions(location, room_id, _uc_name))
                if _cfg.use_case_llm_compose(_uc_name):
                    from app.core.prompt_compose_llm import llm_compose
                    _composed = llm_compose(_composed, use_case=_uc_name, subject=subject,
                                            family=_composed.meta.get("family", "keywords"))
                full_prompt, negative = _composed.prompt, _composed.negative
                compose_meta, warnings = _composed.meta, list(_composed.warnings)
                for _w in warnings:
                    logger.info("Prompt composer (%s): %s", _uc_name, _w)

            params: Dict[str, Any] = {"width": _location_image_width(),
                                      "height": _location_image_height()}
            if _view:
                # Square so the whole subject fits with a margin — every
                # building view feeds the image-to-3D pass (like the T-pose
                # reference), which needs the full silhouette in frame, not a
                # 16:9 crop.
                params["image_use_case"] = _uc_name
                params["width"] = 1024
                params["height"] = 1024
            # Caller-picked resolution beats every use-case default
            # (2026-07-25): a 2 x 5 room needs a 2 x 5 image, not the square
            # building format. Rounded/clamped by _clamp_image_dim; unset keeps
            # the default. Backends without a free size ignore the values —
            # best effort, never an error.
            _req_w = _clamp_image_dim(data.get("width"))
            _req_h = _clamp_image_dim(data.get("height"))
            if _req_w:
                params["width"] = _req_w
            if _req_h:
                params["height"] = _req_h
            if _req_w or _req_h:
                logger.info("Caller-picked image size: %sx%s",
                            params["width"], params["height"])
            # A dialog's model name belongs to the backend it was picked for
            # (backends read params["model"]).
            if model_override and (explicit or first):
                params["model"] = model_override
            # LoRA selection from the dialog. The dialog is backend-scoped
            # (LoRA library entries of the chosen backend only); the hard gate
            # is the server-side safety net for direct API calls on an explicit
            # pick. Library entries flagged missing pass — the flag can be
            # stale, a wrong pick fails visibly in the render result. A routed
            # render may land on a backend the dialog did not scope for, so
            # there the foreign entries are dropped (with one warning) instead.
            if loras_override is not None:
                if explicit:
                    from app.core.lora_library import (LoraNotAllowedError,
                                                       assert_loras_allowed)
                    try:
                        assert_loras_allowed(b, loras_override)
                    except LoraNotAllowedError as _lora_err:
                        raise HTTPException(status_code=400, detail=str(_lora_err))
                    params["lora_inputs"] = loras_override
                else:
                    from app.core.lora_library import (filter_allowed_loras,
                                                       warn_dropped_loras)
                    _kept, _dropped = filter_allowed_loras(b, loras_override)
                    if _dropped:
                        warn_dropped_loras(b.name, _dropped, "")
                    params["lora_inputs"] = _kept
            # Fresh seed per call so a regenerate produces a new image.
            import random as _rnd
            params["seed"] = _rnd.randint(1, 2**31 - 1)
            _slots = int(getattr(b, "ref_slot_count", 0) or 0)
            # Self-reference: the existing image as reference in slot 1 — for
            # "regenerate with current image". Only if the backend has
            # reference slots.
            if _is_regen and data.get("reference_image") and _slots >= 1:
                _ref_name = (data.get("reference_image") or "").strip()
                if _ref_name and "/" not in _ref_name and ".." not in _ref_name:
                    # get_gallery_dir is imported module-wide (top). NO local
                    # import here — it would turn get_gallery_dir into a
                    # function-wide local variable and blow up the save path
                    # with an UnboundLocalError as soon as this block does not
                    # run.
                    _ref_path = get_gallery_dir(location_name) / _ref_name
                    if _ref_path.exists():
                        params["reference_images"] = {"input_reference_image_1": str(_ref_path)}
                        logger.info("Gallery self reference in slot 1: %s", _ref_name)
            # A back/side view may take the FRONT render as its appearance
            # reference (design 2026-09-02) — style stays, unlike the
            # regenerate self-reference above. Only where the backend has a
            # slot and the file exists; otherwise the view renders from text
            # alone. A regenerate keeps ITS slot: the self-reference wins, so
            # the two can never overwrite each other's slot 1.
            if _view and _view != "front" and _front_ref and not _is_regen:
                if "/" in _front_ref or ".." in _front_ref:
                    logger.warning("front_reference rejected (path): %s", _front_ref)
                elif _slots < 1:
                    logger.info("front_reference ignored: backend %s has no "
                                "reference slot", b.name)
                else:
                    _front_path = get_gallery_dir(location_name) / _front_ref
                    if _front_path.exists():
                        params["reference_images"] = {
                            "input_reference_image_1": str(_front_path)}
                        params["reference_roles"] = {"input_reference_image_1": {
                            "role": "view_source", "label": "the front"}}
                        logger.info("Front reference in slot 1 for %s view: %s",
                                    _view, _front_ref)
                    else:
                        logger.warning("front_reference missing: %s", _front_ref)
            # The slotted front gets its role sentence (edit-prompt C25) — on
            # the SENT prompt only; the stored gallery prompt stays without it.
            sent_prompt = full_prompt
            if (params.get("reference_roles") or {}).get("input_reference_image_1", {}).get("role") == "view_source":
                from app.core.view_prompts import view_reference_sentence
                sent_prompt = with_role_sentence(full_prompt, view_reference_sentence(_view_noun(_uc_name)))
            # Context for the CENTRAL logging in backend.generate() (final
            # prompt, backend, model, LoRAs, refs and duration are set there).
            _log_meta = {"agent_name": _agent, "original_prompt": prompt,
                         "auto_enhance": False}
            if compose_meta:
                # Numeric verification runs over logs/image_prompts.jsonl —
                # the composer states which family, slot and hint produced
                # the final prompt.
                _log_meta["compose"] = compose_meta

            def _op(bb):
                def _gen():
                    try:
                        from app.core.task_router import match_queue_name
                        _tq.track_activate(_track_id, queue_name=match_queue_name(bb.name) or "",
                                           provider=bb.name)
                    except Exception:
                        pass
                    return bb.generate(sent_prompt, negative, params, log_meta=_log_meta)
                return img_skill.run_on_backend_channel(bb, _gen, task_type="image_gen",
                                                        agent_name=_agent)
            images, used = img_skill.run_on_backend(b, op=_op)
            return {"images": images, "backend": used, "full_prompt": full_prompt,
                    "params": params, "warnings": warnings, "log_meta": _log_meta}

        from app.imagegen.routing import NoRouteError, route_meta, run_routed
        from app.imagegen import magic_prompt as _magic
        _gen_start = time.time()
        try:
            try:
                # The dialog's Magic Prompt choice (None = the entry switch);
                # asyncio.to_thread copies the context into the worker thread.
                with _magic.override(_magic.parse_override(data.get("magic_prompt"))):
                    if explicit:
                        out, route = await asyncio.to_thread(_render, backend), None
                    else:
                        out, route = await asyncio.to_thread(
                            run_routed, "location", _render, has_ref=_has_ref,
                            pool=img_skill.pool)
            except (HTTPException, MediaGenerationDisabled) as _refused:
                _tq.track_finish(_track_id, error=str(
                    getattr(_refused, "detail", "") or _refused)[:200])
                raise
            except BackendBusyError as _busy:
                _tq.track_finish(_track_id, error="backend busy")
                raise HTTPException(status_code=503,
                                    detail=f"The image backend is busy — please try again later ({_busy})")
            except NoRouteError as _nr:
                _tq.track_finish(_track_id, error=str(_nr)[:200])
                raise HTTPException(status_code=503, detail=str(_nr))
            except RuntimeError as _err:
                _tq.track_finish(_track_id, error=str(_err)[:200])
                raise HTTPException(status_code=500, detail=str(_err))
            images, backend = out["images"], out["backend"]
            full_prompt, params, _warnings = out["full_prompt"], out["params"], out["warnings"]
            logger.info("Gallery render on backend %s%s", backend.name,
                        "" if route is None else
                        f" (routing {route.occasion}, position {route.position})")

            loc_id = location.get("id", location_name)
            async with write_gate.writing_async():
                now = resolve_location(loc_id)
                if not now:
                    _tq.track_finish(_track_id, error=_LOCATION_GONE)
                    raise HTTPException(status_code=404, detail=_LOCATION_GONE)
                gallery_dir = get_gallery_dir(loc_id)
                gallery_dir.mkdir(parents=True, exist_ok=True)
                # Replace ("new image" checkbox off): overwrite the source image
                # in place — keeps the file name and thus the room/type/map assignment
                # and the background flag. Otherwise a new image with a timestamp;
                # also when the source is no longer the image that was replaced.
                _is_replace = bool(
                    _replaced and write_gate.fingerprint(gallery_dir / _replace_src) == _replaced)
                image_name = _replace_src if _is_replace else _new_image_name()
                image_path = gallery_dir / image_name
                image_path.write_bytes(images[0])

                # Save the prompt for a later upgrade
                save_gallery_prompt(loc_id, image_name, full_prompt)

                # Mark the new image as background by default — do NOT toggle on an
                # in-place replace (otherwise an already-set flag flips over), and
                # NOT for building renders: those are mesh art, never a room
                # background.
                if not _is_replace and not _view:
                    toggle_background_image(loc_id, image_name)

                # Set the room assignment when room_id is given
                if room_id:
                    set_gallery_image_room(loc_id, image_name, room_id)
                    # Remove the prompt_changed flag — the image was created from the prompt
                    if prompts_of(get_room_by_id(now, room_id)) == _room_prompts:
                        clear_room_prompt_changed(loc_id, room_id)
                elif not custom_prompt:
                    # Location-level prompt was used — remove the flag there
                    if prompts_of(now) == _location_prompts:
                        clear_location_prompt_changed(loc_id)

                # Save generation metadata (service + model + LoRAs)
                _model_used = (getattr(backend, 'last_used_checkpoint', '')
                               or getattr(backend, 'model', '')
                               or getattr(backend, 'checkpoint', '') or '')
                _loras_used = [str(l.get("name")).strip()
                               for l in (params.get("lora_inputs") or params.get("loras") or [])
                               if isinstance(l, dict) and (l.get("name") or "").strip()
                               and l.get("name") != "None"]
                _gallery_meta = {
                    "backend": backend.name,
                    "backend_type": backend.api_type,
                    "model": _model_used,
                    "loras": _loras_used,
                    **route_meta(route),
                }
                # Magic Prompt: whether it was sent and the prompt the hub really used.
                for _k in ("magic_prompt", "revised_prompt"):
                    if _k in (out.get("log_meta") or {}):
                        _gallery_meta[_k] = out["log_meta"][_k]
                # A re-render names the picture it replaces (fallback_rerender) in
                # the SAME write — a crash in between would leave a replacement
                # nobody recognises as one, and the original would be rendered again.
                _source_file = str(data.get("source_file") or "").strip()
                if _source_file:
                    _gallery_meta["source_file"] = _source_file
                set_gallery_image_meta(loc_id, image_name, _gallery_meta)

                # Set the image type when prompt_type is given
                # (day/night/building-<view>)
                if prompt_type in ("day", "night") or _view:
                    set_gallery_image_type(loc_id, image_name, prompt_type)

            await asyncio.to_thread(variant_pictures.show_own, loc_id, image_name)
            _tq.track_finish(_track_id)
            _gen_duration = time.time() - _gen_start
            logger.info("Image generated: %s (%s)/%s%s", location['name'], loc_id, image_name,
                        f" room={room_id}" if room_id else "")

            # Image-prompt logging now happens CENTRALLY in backend.generate()
            # (with the final, trigger-injected prompt) — via log_meta below.
            return {"status": "success", "location": location["name"],
                    "location_id": loc_id, "image": image_name,
                    "warnings": _warnings}
        except (HTTPException, MediaGenerationDisabled):
            # Already finished (refused) above — never a second track_finish.
            raise
        except Exception as e:
            _tq.track_finish(_track_id, error=str(e))
            raise

    except (HTTPException, MediaGenerationDisabled):
        # The media master switch reaches the server's 409 handler untouched.
        raise
    except Exception as e:
        logger.error("Gallery error: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


# Time-of-day clauses for the day/night variant, keyed (is_room, is_night).
# Interiors get no sky or stars — their light changes, not the weather.
_TIME_VARIANT_CLAUSES = {
    (True, True): ("at night, dim warm lamp light, evening atmosphere, "
                   "cozy shadows, dark sky outside the windows"),
    (True, False): ("in daytime, bright natural light, sunlight through the "
                    "windows, warm daylight atmosphere"),
    (False, True): ("at night, dark sky, moonlight, stars, dim lighting, "
                    "evening mood"),
    (False, False): ("in daytime, bright sunlight, clear sky, natural "
                     "lighting, warm daylight atmosphere"),
}


#: The role sentence of the day/night variant's source image (edit-prompt C25):
#: the picture is the edit's canvas, only the light changes.
TIME_VARIANT_KEEP = ("Keep the layout, every building and object, and the camera angle of <ref 1> exactly as "
                     "they are; change only the time of day and the light.")


def time_variant_subject(location: Dict[str, Any], image_name: str, target_type: str) -> str:
    """What a day/night variant of a gallery image renders by itself: the day/night prompt (or the description) of the
    image's room, else of the place, plus the time-of-day clause and, in the open air, the weather."""
    prompt_field = f"image_prompt_{target_type}"
    # Check the room assignment of the source image
    source_room_id = get_gallery_image_rooms(location.get("id", "")).get(image_name, "")
    description = ""
    is_room = False
    if source_room_id:
        room = get_room_by_id(location, source_room_id)
        if room:
            is_room = True
            description = room.get(prompt_field, "") or room.get("description", "")
    if not description:
        description = location.get(prompt_field, "") or location.get("description", location.get("name", ""))

    # SUBJECT + time-of-day clause only. Framing, "no people" and the
    # photographic tail come from the location use-case style (composed
    # by the render) — repeating them here doubled the frame, and the literal
    # "16:9 aspect ratio" fought the real canvas from params.width/height.
    prompt = f"{description}, {_TIME_VARIANT_CLAUSES[(is_room, target_type == 'night')]}"

    # Weather of the current season on top — but ONLY outdoors and ONLY
    # the weather. The time of day is the one thing the user picked here
    # (target_type), so the clock's own day bucket must stay out of it or
    # a "night" variant would arrive carrying "morning".
    if is_outdoor_room(location, source_room_id):
        from app.core.atmosphere_zones import location_point
        from app.core.timeutils import game_time as _gt
        prompt += f", {_gt().atmosphere(at=location_point(location))['label']}"
    return prompt


async def generate_time_variant_core(location_name: str, image_name: str,
                                     target_type: str, backend_name: str,
                                     custom_prompt: str,
                                     loras: List[Dict[str, Any]] | None = None) -> Dict[str, Any]:
    """Logic core of the day/night time variant (img2img with the source
    image as the reference). The route keeps parsing/traversal/HTTP mapping;
    the 404 guards for location/source image sit mid-logic here.

    No ``backend_name`` = the "timevariant" occasion of the image routing
    (backends with at least one reference slot; a failure re-runs on the
    next chain entry). An explicit pick renders on exactly that backend —
    no routing, no fallback. ``loras`` (the dialog's pick): one the explicit
    backend must not use is a 400, a routed render drops it with a warning.
    """
    import time

    location = resolve_location(location_name)
    if not location:
        raise HTTPException(status_code=404, detail=f"Location '{location_name}' not found")

    loc_id = location.get("id", location_name)
    gallery_dir = get_gallery_dir(loc_id)
    source_path = gallery_dir / image_name
    if not source_path.exists():
        raise HTTPException(status_code=404, detail="Source image not found")

    # Prompt: custom or automatically from the day/night prompt / description
    prompt = custom_prompt or time_variant_subject(location, image_name, target_type)

    # Core image SERVICE (wave-6 split) — NOT the skill-manager lookup: the
    # TakePhoto VERB kept SKILL_ID "image_generation" for its per-character
    # config, but has no backends/pool (crashed with AttributeError and left
    # the track pending forever).
    from app.imagegen.service import get_image_service
    img_skill = get_image_service()
    if not img_skill or not img_skill.enabled:
        raise HTTPException(status_code=503, detail="Image service not available")

    # The time variant needs an edit backend with a reference-image slot (the
    # source image is the image being edited). An inpaint backend does NOT
    # fit — it expects a mask, which the day/night convert does not provide.
    def _suits(b) -> bool:
        return (is_generator_backend(b)
                and int(getattr(b, "ref_slot_count", 0) or 0) >= 1)

    backend = None
    if backend_name:
        # The explicit check probes the matching backends fresh, off the
        # event loop (the routed path: the routing probes its intended
        # entry); 503 when the pick is not available.
        from app.core.explicit_backend import require_explicit_backend_async
        backend = await require_explicit_backend_async(backend_name,
                                                       has_input_image=True)
        if not _suits(backend):
            raise HTTPException(
                status_code=400,
                detail=(f"Backend '{backend.name}' cannot render day/night variants "
                        "(inpaint, or no reference-image slot)."))
        if loras:
            from app.core.lora_library import LoraNotAllowedError, assert_loras_allowed
            try:
                assert_loras_allowed(backend, loras)
            except LoraNotAllowedError as _lora_err:
                raise HTTPException(status_code=400, detail=str(_lora_err))

    from app.core.prompt_compose import compose as _compose
    from app.imagegen.routing import NoRouteError, route_meta, run_routed
    from app.core.task_queue import get_task_queue
    _tq = get_task_queue()
    _variant_label = "Night view" if target_type == "night" else "Day view"
    _agent = location.get("name", location_name)
    _track_id = _tq.track_start("image_gen", _variant_label, agent_name=_agent,
                                provider=(backend.name if backend else ""),
                                start_running=False,
                                makes=gallery_makes(location, {"room_id": get_gallery_image_rooms(loc_id).get(image_name, ""), "prompt_type": target_type}))

    def _render(b):
        """Style/negative for ``b`` — a re-run after a failure composes for
        the next backend of the chain."""
        composed = _compose(use_case="location", subject=prompt, backend=b)
        for _w in composed.warnings:
            logger.info("Prompt composer (location/time-variant): %s", _w)
        # Day/night variants are background images — full size, no
        # downscale. Fresh seed per call: the variant should always produce a
        # new image instead of hitting a backend-side prompt+seed cache. The
        # source image is the primary edit reference in slot 1.
        import random as _rnd
        params = {"width": _location_image_width(), "height": _location_image_height(),
                  "seed": _rnd.randint(1, 2**31 - 1),
                  "reference_images": {"input_reference_image_1": str(source_path)}}
        params["reference_roles"] = {"input_reference_image_1": {"role": "canvas",
                                                                 "label": "the place"}}
        if loras:
            from app.core.lora_library import filter_allowed_loras, warn_dropped_loras
            kept, dropped = filter_allowed_loras(b, loras)
            if dropped:
                warn_dropped_loras(b.name, dropped, "")
            if kept:
                params["lora_inputs"] = kept
        # The source image's role sentence (edit-prompt C25) — on the SENT
        # prompt only; the stored gallery prompt stays without it.
        sent_prompt = with_role_sentence(composed.prompt, TIME_VARIANT_KEEP)
        _log_meta = {"agent_name": _agent, "original_prompt": prompt,
                     "auto_enhance": False, "compose": composed.meta}

        # GPU provider queue: serialized per backend; the track turns active
        # only once the channel picks up the work (waiting ones stay pending).
        def _op(bb):
            def _gen():
                try:
                    from app.core.task_router import match_queue_name
                    _tq.track_activate(_track_id, queue_name=match_queue_name(bb.name) or "",
                                       provider=bb.name)
                except Exception:
                    pass
                return bb.generate(sent_prompt, composed.negative, params,
                                   log_meta=_log_meta)
            return img_skill.run_on_backend_channel(bb, _gen, task_type="image_gen",
                                                    agent_name=_agent)
        images, used = img_skill.run_on_backend(b, op=_op)
        return {"images": images, "backend": used, "full_prompt": composed.prompt,
                "params": params}

    _gen_start = time.time()
    try:
        try:
            if backend is not None:
                out, route = await asyncio.to_thread(_render, backend), None
            else:
                out, route = await asyncio.to_thread(
                    run_routed, "timevariant", _render, has_ref=True, pool=img_skill.pool)
        except MediaGenerationDisabled:
            _tq.track_finish(_track_id, error="media generation disabled")
            raise
        except BackendBusyError as _busy:
            _tq.track_finish(_track_id, error="backend busy")
            raise HTTPException(status_code=503,
                                detail=f"The image backend is busy — please try again later ({_busy})")
        except NoRouteError as _nr:
            _tq.track_finish(_track_id, error=str(_nr)[:200])
            raise HTTPException(status_code=503, detail=str(_nr))
        except RuntimeError as _err:
            _tq.track_finish(_track_id, error=str(_err)[:200])
            raise HTTPException(status_code=500, detail=str(_err))
        images, backend = out["images"], out["backend"]
        full_prompt, params = out["full_prompt"], out["params"]

        async with write_gate.writing_async():
            if not resolve_location(loc_id):
                _tq.track_finish(_track_id, error=_LOCATION_GONE)
                raise HTTPException(status_code=404, detail=_LOCATION_GONE)
            gallery_dir.mkdir(parents=True, exist_ok=True)
            new_image_name = _new_image_name()
            new_image_path = gallery_dir / new_image_name
            new_image_path.write_bytes(images[0])

            # Save the prompt
            save_gallery_prompt(loc_id, new_image_name, full_prompt)

            # Mark as background
            toggle_background_image(loc_id, new_image_name)

            # Set the type (day/night)
            set_gallery_image_type(loc_id, new_image_name, target_type)

            # Take over the room assignment from the source image
            image_rooms = get_gallery_image_rooms(loc_id)
            source_room = image_rooms.get(image_name, "")
            if source_room:
                set_gallery_image_room(loc_id, new_image_name, source_room)

            # Save the meta
            _model_used = (getattr(backend, 'last_used_checkpoint', '')
                           or getattr(backend, 'model', '')
                           or getattr(backend, 'checkpoint', '') or '')
            _loras_used = [str(l.get("name")).strip()
                           for l in (params.get("lora_inputs") or params.get("loras") or [])
                           if isinstance(l, dict) and (l.get("name") or "").strip()
                           and l.get("name") != "None"]
            set_gallery_image_meta(loc_id, new_image_name, {
                "backend": backend.name,
                "backend_type": backend.api_type,
                "model": _model_used,
                "loras": _loras_used,
                "source": image_name,
                **route_meta(route),
            })
        await asyncio.to_thread(variant_pictures.show_own, loc_id, new_image_name)

        _tq.track_finish(_track_id)
        _gen_duration = time.time() - _gen_start
        logger.info("%s generated: %s (%s)/%s -> %s", _variant_label, location['name'],
                    loc_id, image_name, new_image_name)

        # Image-prompt logging now happens CENTRALLY in backend.generate()
        # (final, trigger-injected) — via log_meta on the generate call.
        return {"status": "success", "location_id": loc_id, "image": new_image_name, "source": image_name}
    except (HTTPException, MediaGenerationDisabled):
        # Already finished above — never a second track_finish.
        raise
    except Exception as e:
        _tq.track_finish(_track_id, error=str(e))
        raise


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
            logger.warning("sleep_world: %s fehlgeschlagen: %s", name, e)
    set_world_setting(WORLD_SLEEP_PRIOR_KEY, _json.dumps(prior))
    set_world_sleeping(True)
    logger.info("World sleep AKTIVIERT: %d eingeschlafen, %d schliefen schon",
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
            logger.warning("wake_world: %s fehlgeschlagen: %s", name, e)
    set_world_setting(WORLD_SLEEP_PRIOR_KEY, "[]")
    set_world_sleeping(False)
    logger.info("World sleep DEAKTIVIERT: %d aufgeweckt (%d schlafen natuerlich weiter)",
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
