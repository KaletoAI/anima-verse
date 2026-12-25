"""Places — the seats, lying places and standing spots of a room, and who
holds them (plan-posen-plaetze.md § 3.6, § 4; plan-platztypen.md).

A place is a scene marker (room or prop) finished in world metres by
``scene_recipe`` — the SAME geometry every renderer draws, so the server
seats a character exactly where the client draws the seat. Occupancy is not
a table: a character that sits somewhere carries ``profile["place"]``
(``{"id", "slot", "room_id"}``), and "free" is computed from the profiles of
the room's present characters — a character that walks out of the room or
whose marker vanished simply stops counting. The inventory is cached per
location and dropped whenever a layout, a prop sidecar or the catalog is
written (every writer calls :func:`invalidate`); the TTL only covers a
writer nobody thought of.

Raw ``assign``/``assign_pair`` serve room-owned markers only; props are claimed
by the semantic executor after exact consent and route checks. ``prefer`` never
turns a raw pose into prop authority. Free body poses remain unbound. A persisted
pair place uses ``PAIR_SLOT`` and consumes its pose's slots as one owned pair;
``release_pair`` releases that binding, never seats on a different object.

What the LLM is told about all this lives here too (plan § 5):
:func:`room_offer` is the prompt block every chat/thought consumer shows —
semantic prop actions with exact targets/effects and free/room-marker poses,
plus the room's free-text hint; :func:`room_offer_short` counts only raw
room-marker capacity for room selection; :func:`place_label`
names the seat a character holds, :func:`place_phrase` puts the group's
preposition in front of it ("on the sofa") for the 2D prompt, the presence
line and the player's Others panel.

A seat NEVER evicts: ``set_character_pos`` derives the location from the
point, so a slot outside the location's boundary (a marker authored past
the footprint) is bookkept but the figure stays put (:func:`inside`), and
an unplaced location — no pin, no world frame — has no places at all.
"""
import json
import math
import threading
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from app.core.keyed_lock import keyed_lock
from app.core.log import get_logger
from app.core.timeutils import utc_now

logger = get_logger("places")

Place = Dict[str, Any]
#: The slot value a PAIR holds: the interaction owns ``pose_places`` slots
#: of the place — the first ones no solo sitter holds — not one numbered
#: seat. At most one pair per place (``assign_pair``).
PAIR_SLOT = "pair"
_CACHE_TTL_S = 300.0          # belt and braces — every writer invalidates anyway

_lock = threading.Lock()      # guards ``_cache`` only, never held around a compose
_cache: Dict[str, Tuple[Any, Dict[str, List[Place]], str]] = {}   # location_id -> (stamp, {room_id: places}, pack signature)
_warned_outside: set = set()  # place ids already reported as lying outside their location
# location_id -> (fingerprint key, props the compose read, places)
_composed: Dict[str, Tuple[str, FrozenSet[str], Dict[str, List[Place]]]] = {}


class PlaceUnavailable(ValueError):
    """The place the caller insisted on has no free slot."""


def invalidate() -> None:
    """Drop the inventory cache — called by every layout, prop-sidecar and
    catalog writer.

    The composed markers (``_composed``) stay: their key is the input
    fingerprint of the location narrowed to the props its compose read
    (``scene_recipe.narrowed_fingerprint``), so a location whose inputs did
    not move keeps them, and one whose inputs did recomposes on its own. A
    sidecar write of a prop nobody here places — every new prop is one — used
    to recompose every location (~0.5 s each)."""
    with _lock:
        _cache.clear()


def _compose(location_id: str) -> Dict[str, List[Place]]:
    """The location's markers, composed by the scene recipe, keyed by room —
    in WORLD metres. The recipe composes in the location's LOCAL frame
    (origin = the pin, § A13a; the 3D client offsets the whole tile), so
    every slot goes through ``local_to_world`` with the location's pin and
    turn, and a turned location turns its markers' compass facing by the
    same angle (as a turned room does in ``scene_recipe._markers``). An
    UNPLACED location (no pin) has no world frame, so it has no places:
    its recipe-local metres would read as world metres, and a seat there
    would put the sitter somewhere on the map that is not this location."""
    from copy import deepcopy
    from app.core.scene_recipe import (compose_recorded, narrowed_fingerprint,
                                       replay_reads)
    from app.models.world import get_location_by_id
    loc = get_location_by_id(location_id)
    if not loc or loc.get("pos_x") is None or loc.get("pos_z") is None:
        return {}
    # A compose costs ~0.5 s and an offer poll, a request and every approach
    # tick each need one. The key covers every compose input, with the props
    # narrowed to the ones this location's compose read — equal keys mean
    # equal places; callers get a private copy.
    with _lock:
        hit = _composed.get(location_id)
    if hit and narrowed_fingerprint(loc, location_id, hit[1]) == hit[0]:
        replay_reads(hit[1])
        return deepcopy(hit[2])
    by_room, reads, key = compose_recorded(
        loc, location_id, lambda: _compose_fresh(location_id, loc))
    with _lock:
        _composed[location_id] = (key, reads, deepcopy(by_room))
    return by_room


def _compose_fresh(location_id: str, loc: dict) -> Dict[str, List[Place]]:
    from app.core.scene_recipe import compose_scene, scene_inputs
    from app.core.world_geometry import local_to_world
    plan_width_m, building_meta, room_metas = scene_inputs(loc, location_id, read_only=True)
    scene = compose_scene(loc, plan_width_m=plan_width_m,
                          building_meta=building_meta, room_metas=room_metas, read_only=True)
    cx, cz = float(loc["pos_x"]), float(loc["pos_z"])
    yaw = float(loc.get("yaw_deg") or 0.0)

    def _world(pt: List[float]) -> List[float]:
        wx, wz = local_to_world(float(pt[0]), float(pt[1]), cx, cz, yaw)
        return [round(wx, 2), round(wz, 2)]

    def _world_access(point: dict) -> dict:
        x, z = _world([point["x"], point["z"]])
        return {**point, "x": x, "z": z, "yaw": (point["yaw"] + yaw) % 360}

    by_room: Dict[str, List[Place]] = {}
    for m in scene.get("markers") or []:
        if not m.get("id") or not m.get("group"):
            continue
        room_id = str(m.get("room_id") or "")
        facing = m.get("facing")
        if facing is not None and yaw:
            facing = round((float(facing) + yaw) % 360.0, 1)
        by_room.setdefault(room_id, []).append({
            **{key: m[key] for key in
               ("placement_id", "prop_id", "variant_uid", "marker_id") if key in m},
            **({"action_bindings": [{**binding, "location_id": location_id}
                                     for binding in m["action_bindings"]]}
               if "action_bindings" in m else {}),
            **({"access": {role: _world_access(point) for role, point in m["access"].items()}}
               if "access" in m else {}),
            "floor_y": m.get("floor_y", 0.0),
            "id": m["id"], "group": m["group"], "label": m.get("label") or m["group"],
            "capacity": int(m.get("capacity") or 1),
            "slots": [_world(pt) for pt in (m.get("slots") or [m["at_world"]])],
            "facing": facing, "y_world": m.get("y_world", 0.0),
            "root_offset": m.get("root_offset", 0.0), "source": m.get("source", "room"),
            "room_id": room_id,
        })
    return by_room


class _GeometryQuery:
    """Fresh read-only geometry reused only inside one synchronous query.

    Deliberately explicit, not a thread/context-local or the TTL cache: an
    offer/check may share its measured geometry, but execution, consent and
    arrival create their own query. Profile snapshots are opt-in for offers only;
    occupancy and claims always stay fresh. An admission's claim re-check and
    its room line reuse the admission's own query (``with_fresh_profiles``).
    The owner does not share this object with another thread or a write path.
    """

    def __init__(self, *, cache_profiles=False):
        self._profiles = {} if cache_profiles else None
        self._route_graphs = {}
        self._routes = {}
        self._locations = {}
        self._rooms = {}
        self._documents = {}
        self._world = None

    def with_fresh_profiles(self):
        """A query that shares this one's world data (composed rooms, room
        geometry, prop documents, routes, the location list) but reads every
        profile anew: a re-check of an admission compares today's profiles
        against the plan without composing the room a second time."""
        other = _GeometryQuery()
        other._route_graphs, other._routes = self._route_graphs, self._routes
        other._locations, other._rooms, other._documents = self._locations, self._rooms, self._documents
        other._world = self._world
        return other

    def locations(self):
        """Every location of the world (``list_locations``), parsed once per
        query — ``inside`` asks it for each planned entry point."""
        if self._world is None:
            from app.models.world import list_locations
            self._world = list_locations()
        return self._world

    def profile(self, name):
        from app.models.character import get_character_profile
        if self._profiles is None:
            return get_character_profile(name)
        if name not in self._profiles:
            self._profiles[name] = get_character_profile(name)
        return self._profiles[name]

    def route(self, start, goal, geometry):
        from app.core.prop_action_paths import _VisibilityGraph, visibility_path
        key = id(geometry)
        route_key = (key, tuple(start), tuple(goal))
        if route_key not in self._routes:
            if key not in self._route_graphs:
                self._route_graphs[key] = _VisibilityGraph(geometry)
            self._routes[route_key] = visibility_path(start, goal, *geometry, _graph=self._route_graphs[key])
        return self._routes[route_key]

    def room_places(self, location_id: str, room_id: str) -> List[Place]:
        if location_id not in self._locations:
            self._locations[location_id] = _compose(location_id)
        return self._locations[location_id].get(room_id, [])

    def room_geometry(self, location_id: str, room_id: str):
        from app.core.room_stand import room_geometry
        key = (location_id, room_id)
        if key not in self._rooms:
            self._rooms[key] = room_geometry(location_id, room_id)
        return self._rooms[key]

    def prop_document(self, prop_id: str) -> dict:
        """The RUNTIME document: the sidecar plus the package actions it
        admits (``prop_actions.effective_document``)."""
        from app.core.props import read_sidecar
        from app.core.prop_actions import effective_document
        if prop_id not in self._documents:
            self._documents[prop_id] = effective_document(read_sidecar(prop_id, read_only=True))
        return self._documents[prop_id]


def room_places(location_id: str, room_id: str) -> List[Place]:
    """Every place of one room (a copy of the cached list). Composes the
    location on a cache miss; a location the composer chokes on has no
    places rather than no poses."""
    if not location_id or not room_id:
        return []
    from app.core.prop_action_sources import signature
    now = utc_now()
    # Package actions change the bindings without a writer: their signature
    # is part of the entry (captured before the compose reads anything).
    pack = signature()
    with _lock:
        hit = _cache.get(location_id)
        if hit and hit[2] == pack and (now - hit[0]).total_seconds() < _CACHE_TTL_S:
            return list(hit[1].get(room_id) or [])
    try:
        by_room = _compose(location_id)
    except Exception as e:                 # a broken layout must not break a pose
        logger.warning("places: compose failed for %s: %s", location_id, e)
        return []
    with _lock:
        _cache[location_id] = (now, by_room, pack)
    return list(by_room.get(room_id) or [])


def where(name: str, *, profile=None) -> Tuple[str, str]:
    """``(location_id, room_id)`` the character is in — empty strings when
    it is nowhere."""
    from app.models.character import get_character_current_location, get_character_current_room
    return (get_character_current_location(name, profile=profile) or "",
            get_character_current_room(name, profile=profile) or "")


#: The census query behind :func:`_present` and :func:`location_occupancy`.
#: Where a character STANDS (``current_location``/``current_room``) are
#: ``character_state`` COLUMNS, what it SITS ON (``place``) is an ordinary
#: ``profile_json`` key — it is not in ``character._STATE_META_KEYS`` — so the
#: census is one join plus one ``json_extract``, the same shape
#: ``character.list_active_journeys`` uses. ``json_valid`` guards the extract:
#: a single unparsable blob must not abort the census for the whole room.
_CENSUS_SQL = (
    "SELECT c.name, COALESCE(c.status, ''), COALESCE(s.current_room, ''), "
    "       CASE WHEN json_valid(c.profile_json) "
    "            THEN json_extract(c.profile_json, '$.place') END "
    "FROM characters c "
    "LEFT JOIN character_state s ON s.character_name = c.name "
    "WHERE COALESCE(s.current_location, '') = ? "
)


def _census(location_id: str, room_id: Optional[str]) -> List[Tuple[str, str, Optional[dict]]]:
    """``(name, room_id, place)`` of every roster character in the location —
    in ONE query, never a profile load per character (DATA-10).

    ``room_id`` None asks about the whole location (:func:`location_occupancy`),
    a room id restricts the census to that room. ``place`` is the parsed
    profile field or None.

    The roster gate is the one of ``list_available_characters``: names with a
    leading underscore and reserved names are no characters, and a POOLED NPC
    stands nowhere, and neither does a DORMANT one (``is_out_of_world``).
    That function's filesystem fallback has NO counterpart
    here — world data is DB-only, and a world with no rows has nobody in any
    room either.
    """
    from app.core.db import get_connection
    from app.models.character import _is_real_character, is_out_of_world
    sql = _CENSUS_SQL
    params: List[Any] = [location_id]
    if room_id is not None:
        sql += "  AND COALESCE(s.current_room, '') = ? "
        params.append(room_id)
    sql += "ORDER BY c.name ASC"
    try:
        rows = get_connection().execute(sql, tuple(params)).fetchall()
    except Exception as e:                 # a broken row must not break a pose
        logger.warning("places: census failed for %s/%s: %s", location_id, room_id, e)
        return []
    out: List[Tuple[str, str, Optional[dict]]] = []
    for name, status, room, place_raw in rows:
        if not _is_real_character(name) or is_out_of_world(status):
            continue
        place: Any = None
        if place_raw:
            try:
                place = json.loads(place_raw)
            except Exception:
                place = None
        out.append((name, room or "", place if isinstance(place, dict) else None))
    return out


def _present(location_id: str, room_id: str) -> List[Tuple[str, Dict[str, Any]]]:
    """``(name, state)`` of every roster character in the room — pooled
    NPCs stand nowhere and are not on the roster.

    ONE query for the whole room (:func:`_census`), not one full profile per
    roster character: ``assign`` holds ``keyed_lock("places", loc)`` around
    this and ``room_offer`` runs it once per chat turn, so a 40-character
    world used to pay 40 profile loads for a single sitting down.

    ``state`` is NOT a profile — it carries exactly ``place``,
    ``current_location`` and ``current_room``, the three fields the two
    consumers read (:func:`occupancy` here, ``room_stand._mates``). Anything
    else has to be read where it lives.
    """
    return [(name, {"place": place,
                    "current_location": location_id,
                    "current_room": room_id})
            for name, _room, place in _census(location_id, room_id)]


def _held_slot(pl: Any, place: Place, room_id: str) -> Optional[Any]:
    """The slot a profile ``place`` field holds OF ``place`` — None when it
    names another place, another room (marker ids are per room: ``s1`` in
    the kitchen is another chair), or a slot index today's capacity does
    not have (a shrunk marker reads like a vanished one). A pair's
    ``PAIR_SLOT`` passes as it is."""
    if not isinstance(pl, dict) or pl.get("id") != place["id"] \
            or (pl.get("room_id") or "") != room_id:
        return None
    slot = pl.get("slot", 0)
    if slot == PAIR_SLOT:
        return slot
    if isinstance(slot, int) and 0 <= slot < place["capacity"]:
        return slot
    return None


def occupancy(location_id: str, room_id: str, exclude: str = "", *,
              _places: Optional[List[Place]] = None) -> Dict[str, List[Tuple[str, Any]]]:
    """``{place_id: [(name, slot), …]}`` of the room's present characters. A
    pair holds ``PAIR_SLOT`` and counts as ``pose_places`` slots. A held
    place that today's inventory does not know — unknown id, another
    room's id, a slot beyond the capacity — is no occupancy."""
    known = {p["id"]: p for p in (_places if _places is not None else room_places(location_id, room_id))}
    out: Dict[str, List[Tuple[str, Any]]] = {}
    for name, prof in _present(location_id, room_id):
        if name == exclude:
            continue
        pl = prof.get("place")
        place = known.get(pl.get("id")) if isinstance(pl, dict) else None
        slot = _held_slot(pl, place, room_id) if place else None
        if slot is not None:
            out.setdefault(place["id"], []).append((name, slot))
    # Pending owned approaches reserve the same slots ordinary pose allocation
    # sees. Runtime is opt-in until the complete action cutover; never import/
    # register an executor merely by composing a room.
    import sys
    if "app.core.prop_action_engine" in sys.modules:
        from app.core import prop_action_store as runs
        import json
        for claim in runs.claims():
            if claim["kind"] != "slot":
                continue
            anchor = json.loads(claim["subject"])
            if anchor["location_id"] == location_id and anchor["room_id"] == room_id:
                out.setdefault(anchor["place_id"], []).append(("@prop:" + claim["execution_id"], anchor["slot"]))
    return out


def _has_pair(taken: List[Tuple[str, Any]]) -> bool:
    return any(slot == PAIR_SLOT for _, slot in taken)


def _held_slots(place: Place, taken: List[Tuple[str, Any]]) -> List[int]:
    """The slot indices of ``place`` the entries in ``taken`` hold — the ONE
    source ``free_slots`` and ``_taken_count`` both read. A solo entry holds
    its numbered slot; the PAIR entries (both partners list the place) are
    ONE pair — at most one per place, ``assign_pair`` sees to that — holding
    its pose's ``places`` slots: the first ones no solo sitter holds, counted
    once, never per partner."""
    from app.core.pose_catalog import pose_places
    from app.models.character import get_character_pose_key
    held = {slot for _, slot in taken if isinstance(slot, int)}
    need = max((pose_places(get_character_pose_key(name))
                for name, slot in taken if slot == PAIR_SLOT), default=0)
    for i in range(place["capacity"]):
        if need <= 0:
            break
        if i not in held:
            held.add(i)
            need -= 1
    return sorted(i for i in held if 0 <= i < place["capacity"])


def _taken_count(place: Place, taken: List[Tuple[str, Any]]) -> int:
    """How many slots of ``place`` are held (see :func:`_held_slots`)."""
    return len(_held_slots(place, taken))


def free_slots(place: Place, taken: List[Tuple[str, Any]]) -> List[int]:
    """The slot indices of ``place`` nobody in ``taken`` holds (the
    complement of :func:`_held_slots`)."""
    held = set(_held_slots(place, taken))
    return [i for i in range(place["capacity"]) if i not in held]


def _dist(a: Optional[Dict[str, float]], slot: List[float]) -> float:
    if not a:
        return 0.0
    return math.dist((a["x"], a["z"]), (slot[0], slot[1]))


def centre_of(place: Place) -> Tuple[float, float]:
    """The point a PAIR anchors at: the mean of the slots — capacity 1 is
    the marker itself, capacity 2 the marker position (the slots straddle
    it), a bench for three its middle seat."""
    slots = place["slots"]
    return (sum(float(s[0]) for s in slots) / len(slots),
            sum(float(s[1]) for s in slots) / len(slots))


def pair_yaw(place: Place, pose_key: str) -> float:
    """Y rotation (radians) of a pair clip on ``place``: the clip's +X
    (``interaction_engine``: mapped by ``atan2(−uz, ux)``) falls along the
    marker's facing. Compass facing f — 0 = south (+z), 90 = east (+x) — is
    the world direction (sin f, cos f), so ``atan2(−cos f, sin f)`` =
    f − 90°; the pose's ``yaw_offset`` (degrees) turns the frame further.
    No facing on the marker reads as 0 = south."""
    from app.core.pose_catalog import pose_yaw_offset
    facing = float(place.get("facing") or 0.0)
    return math.radians(facing - 90.0 + pose_yaw_offset(pose_key))


def inside(location_id: str, x: float, z: float, *, _locations=None) -> bool:
    """Does the point derive ``location_id`` — the same question
    ``set_character_pos`` asks (``location_at_point``: the smallest drawn
    boundary containing the point)? A slot that answers No must never be
    walked to: the write would evict the character from its location.
    ``_locations``: the world's locations already read by the caller
    (``_GeometryQuery.locations``), else they are read here."""
    from app.core.world_geometry import location_at_point
    if _locations is None:
        from app.models.world import list_locations
        _locations = list_locations()
    loc = location_at_point(float(x), float(z), _locations)
    return ((loc.get("id") or "") if loc else "") == (location_id or "")


def _warn_outside(location_id: str, place: Place, x: float, z: float) -> None:
    """Once per place id: the marker lies outside its location's boundary,
    so the seat is bookkept but nobody is moved onto it."""
    key = f"{location_id}/{place['room_id']}/{place['id']}"
    if key in _warned_outside:
        return
    _warned_outside.add(key)
    logger.warning("places: %s '%s' in %s/%s lies outside the location at (%.2f, %.2f) — "
                   "seated without moving the character", place["group"], place["id"],
                   location_id, place["room_id"], x, z)


def assign(name: str, pose_key: str, prefer: str = "") -> Optional[dict]:
    """Give ``name`` a free room-owned marker of its pose group, write it to
    the profile and put the character on the slot; returns the profile field
    ``{"id", "slot", "room_id"}``. None when the room has no free place of
    that group (the pose stays, the client falls back) — and a place held
    from before is released then. A pose with no group at all (an ungrouped
    catalog entry) releases the place as well. ``prefer`` names the one place that will do;
    :class:`PlaceUnavailable` when it has no free slot.

    A PAIR pose is seated by :func:`assign_pair` only (one place for two):
    here it keeps the pair seat it holds — the setter calls this right
    after the engine seated the pair — and is never put on a solo slot;
    a pair without a place (it met halfway) stands up from whatever seat
    it held before."""
    from app.core.pose_catalog import get_catalog
    from app.models.character import (get_character_pos, get_character_profile,
                                      save_character_profile, set_character_pos)
    entry = get_catalog("pose").get((pose_key or "").strip().lower())
    group = (entry or {}).get("group", "")
    loc, room = where(name)
    if not group or not loc or not room:
        release(name)
        return None
    if entry.get("participants", 1) != 1:
        profile = get_character_profile(name) or {}
        current = profile.get("place") if isinstance(profile.get("place"), dict) else None
        if current and current.get("slot") == PAIR_SLOT \
                and (current.get("room_id") or "") == room \
                and any(p["id"] == current.get("id") and p["group"] == group
                        for p in room_places(loc, room)) \
                and (not prefer or prefer == current.get("id")):
            return dict(current)
        if prefer:
            raise PlaceUnavailable(f"{prefer}: a pair pose is seated with its partner")
        release(name)
        return None
    # One lock per location: two characters choosing in the same room must
    # not both read "slot 0 is free". room_places/occupancy take only the
    # cache lock, never this one — a keyed_lock is a plain Lock.
    with keyed_lock("places", loc):
        # Semantic furniture is never allocated by a raw pose. Room-owned
        # markers keep their existing semantics; free body poses need no prop.
        cands = [p for p in room_places(loc, room)
                 if p["group"] == group and p.get("source") != "prop"]
        if prefer:
            cands = [p for p in cands if p["id"] == prefer]
        occ = occupancy(loc, room, exclude=name)
        profile = get_character_profile(name) or {}
        current = profile.get("place") if isinstance(profile.get("place"), dict) else None
        options = [(p, free_slots(p, occ.get(p["id"], []))) for p in cands]
        options = [(p, free) for p, free in options if free]
        chosen: Optional[Tuple[Place, int]] = None
        if current:
            # Same group, own place still there: stay seated (keep the very
            # slot when it is free, else any free one of the same place).
            for p, free in options:
                if p["id"] == current.get("id") and (current.get("room_id") or "") == room:
                    slot = current.get("slot") if current.get("slot") in free else free[0]
                    chosen = (p, slot)
        if chosen is None and options:
            pos = get_character_pos(name)
            # Fewest TAKEN SLOTS first (a pair of two on a bench is two, not
            # one entry per partner), then the nearest free slot.
            options.sort(key=lambda pf: (_taken_count(pf[0], occ.get(pf[0]["id"], [])),
                                         _dist(pos, pf[0]["slots"][pf[1][0]])))
            chosen = (options[0][0], options[0][1][0])
        if chosen is None:
            if prefer:
                raise PlaceUnavailable(f"{prefer} has no free slot")
            if current:
                # Through :func:`release`, not by clearing the field here: a
                # character that loses its seat has stood up, and standing up
                # is where the free standing point is chosen (T4).
                release(name)
            return None
        place, slot = chosen
        field = {"id": place["id"], "slot": slot, "room_id": room}
        # LOCK ORDER: places-lock (held here) BEFORE character_profile —
        # never the reverse, and never two characters' profile locks at once.
        # The profile is READ AGAIN under the lock: the copy above was read
        # for the seating decision, and writing that stale dict back is what
        # loses a concurrent equip (which holds this very lock) — the whole
        # profile_json blob is written out, so the other writer's fields go
        # with it. The lock is released before ``set_character_pos``, which
        # reaches ``save_character_current_location`` and ``release`` further
        # down; a plain Lock is not re-entrant, so it must not be held there.
        with keyed_lock("character_profile", name):
            profile = get_character_profile(name) or {}
            profile["place"] = field
            stored = save_character_profile(name, profile)
        sx, sz = place["slots"][slot]
        # The point derives the location: a slot inside the room's own
        # location keeps the one the character has, and preserve_movement_
        # target keeps a journey that just arrived from being cancelled by
        # its own seat. A slot OUTSIDE the boundary (a marker authored past
        # the footprint) would evict — the seat is bookkept, the figure
        # stays where it is.
        if inside(loc, sx, sz):
            set_character_pos(name, sx, sz, preserve_movement_target=True)
        else:
            _warn_outside(loc, place, sx, sz)
        from app.core import sync_topics
        if stored:
            sync_topics.changed_at(name)
        return field


def release(name: str) -> None:
    """Clear ``profile["place"]`` if set — the character STANDS UP, next to the
    seat it just left (``room_stand``, T4): the freed point is whatever the
    room offers nearest to where the exit clip of its pose sets it down (the
    seat itself when that clip stays on the spot), so nobody stays standing
    in the armchair and nobody walks across the room for it. A room that
    offers no free point leaves the position where it is.
    """
    from app.core.keyed_lock import keyed_lock
    from app.models.character import (get_character_profile, get_effective_pose_key,
                                      save_character_profile)
    # Read AND write under the per-character profile lock (DATA-3): the whole
    # profile_json blob is written out, so a stale read here would revert a
    # concurrent equip. ``stand_up`` stays OUTSIDE — it writes the profile
    # itself and a keyed_lock is a plain, non-re-entrant Lock.
    with keyed_lock("character_profile", name):
        profile = get_character_profile(name) or {}
        old = profile.get("place")
        # The EFFECTIVE key (a sleeper is `sleeping`), the one journeys, the
        # payload and the client resolve the exit clip from — read off the
        # held profile, so no second read and no lock.
        pose = get_effective_pose_key(name, profile=profile)
        released = bool(old)
        if released:
            profile["place"] = None
            stored = save_character_profile(name, profile)
    if released:
        from app.core import sync_topics
        if stored:
            sync_topics.changed_at(name)
        # The seat just left and the pose it was held for: the exit clip of
        # that pose may carry the figure off the seat, and the stand point
        # starts where it sets the figure down (``room_stand.stand_up``).
        from app.core.room_stand import stand_up
        stand_up(name, from_place=old if isinstance(old, dict) else None,
                 from_pose_key=pose)


def free_seat_groups(name: str) -> set:
    """ADVISORY: the place groups :func:`assign` could seat ``name`` in right
    now — a ROOM-OWNED marker of the group with a free slot in its room (its
    own seat counts as free). Furniture props are not in it: a raw pose never
    takes one, that is a furniture action's job. No lock, no write."""
    loc, room = where(name)
    if not loc or not room:
        return set()
    occ = occupancy(loc, room, exclude=name)
    return {p["group"] for p in room_places(loc, room)
            if p.get("source") != "prop" and free_slots(p, occ.get(p["id"], []))}


def seat_missing(name: str, pose_key: str) -> bool:
    """Would ``pose_key`` leave ``name`` without the place it needs? True
    for a SOLO pose whose group needs a marker (``needs_place``) when
    :func:`free_seat_groups` has none of it — the pose would be played in
    mid-air. Pair poses are seated by :func:`assign_pair`, ungrouped and
    placeless poses need nothing."""
    from app.core.pose_catalog import get_catalog, needs_place
    entry = get_catalog("pose").get((pose_key or "").strip().lower()) or {}
    group = entry.get("group", "")
    if not group or entry.get("participants", 1) != 1 or not needs_place(group):
        return False
    return group not in free_seat_groups(name)


def clear_placeless_poses() -> List[str]:
    """Start-up repair: a solo pose that needs a place, held WITHOUT one —
    written before ``set_pose_intent`` refused such poses — is played in
    mid-air. Its pose is cleared (nothing moves: there is no seat to stand
    up from). A character in a furniture action or a pair keeps what it has;
    those own their pose and place. Returns the names cleared."""
    from app.core.pose_catalog import get_catalog, needs_place
    from app.core.prop_action_engine import has_semantic_action
    from app.models.character import (clear_pose_intent, get_character_profile,
                                      list_available_characters)
    catalog = get_catalog("pose")
    cleared = []
    for name in list_available_characters(include_pooled=True):
        profile = get_character_profile(name) or {}
        entry = catalog.get((profile.get("pose_key") or "").strip().lower()) or {}
        group = entry.get("group", "")
        if (not group or entry.get("participants", 1) != 1 or not needs_place(group)
                or profile.get("interaction") or place_of(name, profile) is not None
                or has_semantic_action(name)):
            continue
        clear_pose_intent(name)
        cleared.append(name)
    return cleared


def can_take(name: str, pose_key: str, place_id: str, ignore: Tuple[str, ...] = ()) -> bool:
    """ADVISORY: has ``place_id`` in ``name``'s room a free slot for the
    pose's group right now, with the characters in ``ignore`` (the one
    asking, a partner about to stand up with it) not counting? No lock, no
    write — the setter asks this BEFORE it ends a running interaction for
    an insisted place, so a taken seat is refused with nothing changed; the
    authoritative answer stays :func:`assign` under the lock."""
    from app.core.pose_catalog import group_of
    group = group_of(pose_key)
    loc, room = where(name)
    if not group or not loc or not room:
        return False
    place = next((p for p in room_places(loc, room)
                  if p["id"] == place_id and p["group"] == group), None)
    if place is None:
        return False
    taken = [(n, s) for n, s in occupancy(loc, room).get(place_id, []) if n not in ignore]
    return bool(free_slots(place, taken))


def assign_pair(actor: str, partner: str, pose_key: str) -> Optional[Tuple[Place, float]]:
    """ONE place for two: a place of the pose's group in the actor's room
    with room for the pose's ``places`` slots and NO other pair on it (one
    pair per place — the centre is the pair's anchor; the partners' own
    pair seat counts as free for a re-assignment) — the nearest to the
    pair's midpoint — written to BOTH profiles as the ``PAIR_SLOT``;
    returns ``(place, yaw_rad)`` (:func:`pair_yaw`). Nobody is moved: the
    interaction engine places the figures from the anchor — and asks
    :func:`inside` first, since a centre outside the location (warned here,
    once per place) would evict both partners. None when the
    actor stands in no location/room (outdoors: the caller anchors at the
    midpoint, whatever the group) or when no place of the group fits and
    the group needs none (``needs_place: false`` — a standing pair meets
    halfway); any group that DOES need a marker raises
    :class:`PlaceUnavailable` when none fits — a seated pair without a seat
    is no pair."""
    from app.core.pose_catalog import group_of, needs_place, pose_places
    from app.models.character import (get_character_pos, get_character_profile,
                                      save_character_profile)
    group = group_of(pose_key)
    need = pose_places(pose_key)
    loc, room = where(actor)
    if not group or not loc or not room:
        return None
    with keyed_lock("places", loc):
        occ = occupancy(loc, room)
        mine = {actor, partner}
        fitting = []
        for p in room_places(loc, room):
            if p["group"] != group or p.get("source") == "prop":
                continue
            others = [(n, s) for n, s in occ.get(p["id"], []) if n not in mine]
            if not _has_pair(others) and len(free_slots(p, others)) >= need:
                fitting.append(p)
        if not fitting:
            if not needs_place(group):
                return None
            raise PlaceUnavailable(f"no free {group} for two")
        pa, pb = get_character_pos(actor), get_character_pos(partner)
        if pa and pb:
            mid = {"x": (pa["x"] + pb["x"]) / 2, "z": (pa["z"] + pb["z"]) / 2}
            fitting.sort(key=lambda p: _dist(mid, list(centre_of(p))))
        best = fitting[0]
        stored_names = []
        for name in (actor, partner):
            # ONE profile lock at a time (never both partners' at once — two
            # threads seating the same pair from opposite ends would deadlock
            # on a fixed pair order). Same order as ``assign``: places-lock
            # first, then character_profile.
            with keyed_lock("character_profile", name):
                prof = get_character_profile(name) or {}
                prof["place"] = {"id": best["id"], "slot": PAIR_SLOT,
                                 "room_id": room}
                if save_character_profile(name, prof):
                    stored_names.append(name)
        from app.core import sync_topics
        for name in stored_names:
            sync_topics.changed_at(name)
        cx, cz = centre_of(best)
        if not inside(loc, cx, cz):
            _warn_outside(loc, best, cx, cz)
        return best, pair_yaw(best, pose_key)


def release_pair(actor: str, partner: str) -> None:
    """Both partners stand up (:func:`release` each)."""
    release(actor)
    release(partner)

    # release() emits each hook only after its own successful save.


def place_of(name: str, profile: Optional[dict] = None, *, _places=None) -> Optional[Place]:
    """The place a character holds, validated against today's inventory —
    a marker that vanished, another room's id or a slot beyond the capacity
    reads as no place. The dict is the place plus ``slot`` and the ``x, z``
    of the held slot — for a pair the place's centre, its anchor."""
    from app.models.character import get_character_profile
    prof = profile if profile is not None else (get_character_profile(name) or {})
    return resolve_place(name, prof.get("place"), profile=prof, _places=_places)


def resolve_place(name: str, pl: Any, *, profile=None, _places=None) -> Optional[Place]:
    """A profile ``place`` field (``{"id", "slot", "room_id"}``) resolved
    against today's inventory of the room ``name`` is in — the body of
    :func:`place_of`, for a caller that holds the field but no longer the
    profile it came from (``clear_pose_intent`` / :func:`release` have just
    cleared it when the character stands up). Same answer, same rules: None
    for a vanished marker, another room's id or a slot beyond the capacity."""
    if not isinstance(pl, dict) or not pl.get("id"):
        return None
    loc, room = where(name, profile=profile)
    for p in (_places if _places is not None else room_places(loc, room)):
        slot = _held_slot(pl, p, room)
        if slot is not None:
            if slot == PAIR_SLOT:
                xz = centre_of(p)
            else:
                xz = p["slots"][slot] if slot < len(p["slots"]) else p["slots"][0]
            return dict(p, slot=slot, x=round(xz[0], 2), z=round(xz[1], 2))
    return None


# ── what the LLM is told ────────────────────────────────────────────────
_OFFER_MAX_LINES = 12


def _company(participants: int) -> str:
    """How the offer marks a pose that needs others: "with partner" for a
    pair, "with N others" / "with 2 to N others" for a group (it runs with
    fewer people than its roles, ``prop_action_engine.GROUP_MIN_PEOPLE``)."""
    if participants == 2:
        return "with partner"
    from app.core.prop_action_engine import GROUP_MIN_PEOPLE
    fewest, most = GROUP_MIN_PEOPLE - 1, participants - 1
    return f"with {most} others" if fewest >= most else f"with {fewest} to {most} others"
_ANYWHERE_MAX = 8             # poses on the "Anywhere here" line, defaults first
#: The preposition a prompt puts before a held place, per group — a group
#: nobody listed here (an admin-made place type) reads "at the". What is
#: named is the SURFACE, not the piece of furniture, so all of them read
#: "on": "on the couch", "on the bed", "on the floor". A group with
#: ``needs_place: false`` never appears here — its place is never named
#: (:func:`_named_place`).
_PREPOSITION = {"seat": "on", "lie": "on", "ground": "on"}


def _group_lines(location_id: str, room_id: str,
                 viewer: str) -> Tuple[List[str], Set[str]]:
    """One line per room-owned place, never an unchecked furniture offer —
    busy ones by the names holding them, free ones with the poses of their
    group the free slots allow. A pair pose needs ``places`` free slots ON
    ONE place (a pair sits on one marker, never across two chairs), so the
    gate is the largest free count of any single place in the row, not the
    row's sum. A place that already holds a pair takes no second one (one
    pair per place), so it does not count towards that gate whatever is
    left on it. ``viewer`` never counts as an occupant: the block is written
    for them.

    Returns the lines AND the set of pose keys they already offered, so the
    "Anywhere here" line below can leave them out instead of naming the same
    pose twice. A row with no free slot offers nothing and therefore covers
    nothing — a standing spot that is taken must not stop anyone standing."""
    from app.core.participation import pose_offered
    from app.core.pose_catalog import activity_catalog, poses_in_group
    occ = occupancy(location_id, room_id, exclude=viewer)
    cat = activity_catalog()
    rows: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for p in room_places(location_id, room_id):
        if p.get("source") == "prop":
            continue  # Furniture offers semantic actions, not group-wide poses.
        key = (p["id"], p["group"])
        row = rows.setdefault(key, {"label": p["label"], "group": p["group"], "count": 0,
                                    "free": 0, "max_free": 0, "cap": 0, "who": []})
        taken = occ.get(p["id"], [])
        n_free = len(free_slots(p, taken))
        row["count"] += 1
        row["free"] += n_free
        row["max_free"] = max(row["max_free"], 0 if _has_pair(taken) else n_free)
        row["cap"] += p["capacity"]
        row["who"] += [n for n, _ in taken]
    lines: List[str] = []
    covered: Set[str] = set()
    for row in rows.values():
        head = f"{row['count']}× {row['label']}" if row["count"] > 1 else row["label"]
        if row["free"] == 0:
            lines.append(f"- {head} (occupied by {', '.join(row['who'])})")
            continue
        poses = []
        for k in poses_in_group(row["group"]):
            e = cat[k]
            if not pose_offered(k, viewer):
                continue
            if e["participants"] == 1:
                poses.append(k)
            elif row["max_free"] >= e["places"]:
                poses.append(f"{k} ({_company(e['participants'])})")
            else:
                continue
            covered.add(k)
        if not poses:
            continue  # nothing this viewer can do there (a package that is not active or rules it out)
        state = ("free" if not row["who"]
                 else f"{row['free']} of {row['cap']} free, {', '.join(row['who'])} here")
        lines.append(f"- {head} ({state}): {', '.join(poses)}")
    return lines, covered


def room_offer(name: str, location_id: str, room_id: str) -> str:
    """The room's PLACE OFFER for ``name`` (plan § 5) — the block the chat,
    thought and tool prompts show::

        Places here:
        - Seat (occupied by Ann)
        - Lying place (free): lying, sleeping
        Anywhere here: standing, kneeling
        Also typical here: reading nooks

    Markers first (capped at ``_OFFER_MAX_LINES`` rows), then the poses that
    need no place at all — every pose of every group with
    ``needs_place: false``, each group's default first, then up to
    ``_ANYWHERE_MAX - 1`` more in catalog order and ``…and N more`` when
    there are more (they hold dozens of poses; the LLM may use any catalog
    key, the line is a reminder, not the menu) — then the room's free-text
    ``activity_hint`` as the tail.

    A pose a MARKER already offers is left out of "Anywhere here": a room
    with a standing spot used to repeat all 33 standing poses, once on the
    marker line and once here, which is 33 names of prompt for no new
    information. The marker line wins because it says something the other
    does not — WHERE. When every marker of the group is taken it offers
    nothing, so its poses come back here: a full room must not stop anyone
    standing.

    A pose of a package that is not active, or one a package rules out for
    ``name``, is named nowhere (``participation.pose_offered``).

    The mandatory semantic contract is present even in an empty room; it
    reports an empty offer rather than silently disappearing from prompts."""
    from app.core.participation import pose_offered
    from app.core.pose_catalog import activity_catalog, poses_without_place
    from app.models.world import get_room_activity_hint
    if location_id and room_id:
        lines, covered = _group_lines(location_id, room_id, name)
    else:
        lines, covered = [], set()
    out: List[str] = []
    if lines:
        out.append("Places here:")
        out += lines[:_OFFER_MAX_LINES]
        if len(lines) > _OFFER_MAX_LINES:
            out.append(f"…and {len(lines) - _OFFER_MAX_LINES} more")
    cat = activity_catalog()
    anywhere = [k if cat[k]["participants"] == 1 else f"{k} ({_company(cat[k]['participants'])})"
                for k in poses_without_place() if k not in covered and pose_offered(k, name)]
    if anywhere:
        line = "Anywhere here: " + ", ".join(anywhere[:_ANYWHERE_MAX])
        if len(anywhere) > _ANYWHERE_MAX:
            line += f", …and {len(anywhere) - _ANYWHERE_MAX} more (any pose key works)"
        out.append(line)
    hint = get_room_activity_hint(location_id, room_id) if location_id else ""
    if hint:
        out.append(f"Also typical here: {hint}")
    from app.core.prop_actions import prompt_block
    out.append(prompt_block(name))
    return "\n".join(out)


def location_occupancy(location_id: str) -> Dict[str, Dict[str, List[Tuple[str, Any]]]]:
    """``{room_id: {place_id: [(name, slot), …]}}`` of the whole location
    from ONE census query (:func:`_census`) — for a caller that asks about
    every room (the NPC director), where per-room :func:`occupancy` would
    query once per room. Same validation as :func:`occupancy`."""
    out: Dict[str, Dict[str, List[Tuple[str, Any]]]] = {}
    if not location_id:
        return out
    for name, room, pl in _census(location_id, None):
        if not room or not isinstance(pl, dict):
            continue
        place = next((p for p in room_places(location_id, room) if p["id"] == pl.get("id")), None)
        slot = _held_slot(pl, place, room) if place else None
        if slot is not None:
            out.setdefault(room, {}).setdefault(place["id"], []).append((name, slot))
    return out


def room_offer_short(location_id: str, room_id: str,
                     occ: Optional[Dict[str, List[Tuple[str, Any]]]] = None) -> str:
    """Per group: free slots — ``"seat 2 free, bed 1 free"`` — what the NPC
    director needs to pick a room; ``""`` for a room without markers.
    ``occ`` is the room's precomputed occupancy (one entry of
    :func:`location_occupancy`); None reads it for this room alone."""
    if occ is None:
        occ = occupancy(location_id, room_id)
    free: Dict[str, int] = {}
    for p in room_places(location_id, room_id):
        if p.get("source") == "prop":
            continue
        free[p["group"]] = free.get(p["group"], 0) + len(free_slots(p, occ.get(p["id"], [])))
    return ", ".join(f"{g} {n} free" for g, n in free.items())


def _named_place(name: str) -> Optional[Place]:
    """The place ``name`` holds when it is worth naming — a place of a group
    that needs none is not: "standing, on the standing spot" tells a prompt
    nothing. The rule hangs on ``needs_place``, not on a group name."""
    from app.core.pose_catalog import needs_place
    p = place_of(name)
    return p if p and needs_place(p["group"]) else None


def place_label(name: str) -> str:
    """Label of the place ``name`` holds ("Seat", a prop's name) or ``""``
    (nothing held, or a place of a group that needs none)."""
    p = _named_place(name)
    return p["label"] if p else ""


def phrase_for(place: Place) -> str:
    """A place ALREADY in hand as a prompt reads it — ``"on the sofa"``,
    ``"on the bed"`` (:data:`_PREPOSITION` per group). For a caller that
    just read the place itself (``/play/others``) and would otherwise pay
    for a second roster pass through :func:`place_phrase`."""
    return f"{_PREPOSITION.get(place['group'], 'at')} the {place['label'].lower()}"


def place_phrase(name: str) -> str:
    """The held place as a prompt reads it — ``"on the sofa"``, ``"on the
    bed"`` (:func:`phrase_for`) — or ``""`` like :func:`place_label`. ONE
    phrase for the 2D scene prompt, the presence line and the player's
    Others panel."""
    p = _named_place(name)
    return phrase_for(p) if p else ""
