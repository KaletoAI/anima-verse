"""What a client reads of the world: the lists of places and rooms and the world map.

The payloads of ``GET /world/locations``, ``GET /play/worldmap`` and the avatar's rooms, with the cached location
block and the visibility gates of a character row. Reads only; places are written by ``core/world_ops``.
"""
import math
import threading
import time
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from app.core import avatar_reports, scene_recipe
from app.core.log import get_logger
from app.core.play_origin import without_marks
from app.core.world_geometry import polygon_plan_width_m
from app.core.world_ops import place_revision
from app.models.world import (
    GROUND_ROOM_ID, list_gallery_images, list_locations, location_visible_to_character, visibility_context)

logger = get_logger("world")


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
