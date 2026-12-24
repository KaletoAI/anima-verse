"""Where something that exists only in this variant stands wrongly: in a wall, outside its room or place, in front of a door, in the elevator, or in
something of the base.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 5. A sync brings what the base built wherever the base built it, and what an admin
added here does not make way. Nothing is moved: the page says it, and an admin moves the object, gives it up with the next sync, or dismisses the hint.

* Hints say how the world stands NOW, not how it would after a sync, and only about additions: what is in V and not in B. The other side is always of
  the base. Between two additions, and inside a room or place that is an addition itself, everything is the variant's own business. What play laid down is in no unit,
  so it is on neither side.
* The geometry is that of the scene composer (its "problems") and of core.furnish_findings. Only places with an addition are composed, ``read_only``:
  no file is written and no job started.
* The mark of a hint says what B says about the other side, and nothing of what the variant says. A dismissed hint (table ``variant_dismissed``) comes
  back when that changes, and only then. A sync and its undo leave the table alone.
* What cannot be computed is NOT_CHECKED for the additions it concerns; everything else is answered.
"""
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from app.core import furnish_findings, variant_apply as apply, variant_decide, variant_sync
from app.core.db import get_connection, transaction
from app.core.furnish_findings import Body
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.variant_plan import Wanted, World, read_world
from app.core.variant_units import DIMS, FILES, ORDER, PRESENT, UNNAMED, Object, Unit, Units, object_id as id_of, parent_of, parts_of

logger = get_logger("variant_hints")

OUTSIDE_ROOM, OFF_WALL, IN_DOORWAY, IN_ELEVATOR = "outside room", "off wall", "in doorway", "in elevator"
OVERLAPS, IN_BUILDING, OUTSIDE_PLACE, NOT_CHECKED = "overlaps", "in building", "outside place", "not checked"
KINDS = ("placement", "room", "world_prop", "place")
#: What the composer finds about a placement -> what is said here.
_FINDINGS = {"prop_outside_room": OUTSIDE_ROOM, "wall_prop_off_wall": OFF_WALL, "wall_prop_facing_wall": OFF_WALL, "prop_in_doorway": IN_DOORWAY,
             "prop_in_elevator": IN_ELEVATOR}
#: Numbers in a mark: millimetres, and thousandths of a degree.
_DIGITS = 3

#: (the world, what, the error) that is in the log already: a page asks every few seconds.
_told: Set[Tuple[Path, Object, str]] = set()


class Hint(NamedTuple):
    """``other``: the object of the base it stands in; None when it is about its own room or place."""
    kind: str
    object_id: str
    what: str
    other: Optional[Object]
    mark: str

    @property
    def about(self) -> Object:
        return self.kind, self.object_id

    @property
    def key(self) -> Tuple[str, str, str, str]:
        """As the table has it."""
        return self.kind, self.object_id, self.what, "/".join(self.other or ())


#: What a check finds: the addition, what about it, the other side.
_Found = Tuple[Object, str, Optional[Object]]


def hints(base: Units, world: World) -> List[Hint]:
    """Those nobody has dismissed. Reads the world as it is now; writes nothing."""
    dismissed = {tuple(row[:4]): row[4] for row in get_connection().execute("SELECT kind, object_id, what, other, mark FROM variant_dismissed").fetchall()}
    return [hint for hint in _all(base, world.units) if dismissed.get(hint.key) != hint.mark]


def dismiss(kind: str, object_id: str, what: str, other: Optional[Sequence[str]], mark: str) -> None:
    """The admin has seen this one and leaves it as it is. DecisionOutdated when it is not there any more, or is about something else by now."""
    conn = get_connection()
    base, units = apply.read_base(conn), read_world(conn, get_storage_dir()).units
    seen = Hint(kind, object_id, what, (other[0], other[1]) if other else None, mark)
    if seen not in _all(base, units):
        raise variant_decide.DecisionOutdated("{name} is not as it was when you decided about it. Look at the preview again and decide anew.",
                                              name=variant_sync.named([(*seen.about, PRESENT)], units, base)[0]["name"])
    with transaction() as conn:
        conn.execute("INSERT INTO variant_dismissed (kind, object_id, what, other, mark) VALUES (?, ?, ?, ?, ?) "
                     "ON CONFLICT(kind, object_id, what, other) DO UPDATE SET mark=excluded.mark", (*seen.key, mark))
        gone = [row for row in conn.execute("SELECT DISTINCT kind, object_id FROM variant_dismissed").fetchall() if (row[0], row[1], PRESENT) not in units]
        conn.executemany("DELETE FROM variant_dismissed WHERE kind=? AND object_id=?", [tuple(row) for row in gone])


def _all(base: Units, units: Units) -> List[Hint]:
    look = _Look(base, units)
    if not look.own:
        return []
    from app.models.world import list_locations
    places = [place for place in list_locations() if isinstance(place, dict)]
    found = [one for place in places for one in look.in_place(place)] + list(look.on_map(places))
    marks = _Marks(base)
    return [Hint(*one, what, other, marks.of(one, what, other)) for one, what, other in sorted(set(found), key=lambda f: (f[0], f[1], f[2] or ()))]


class _Composed(NamedTuple):
    """What was found in a place. ``key`` stands for all the composer read, as scene_recipe.compose_recorded() gives it."""
    own: FrozenSet[Object]
    reads: FrozenSet[str]
    key: str
    found: Tuple[_Found, ...]


#: Place -> the last answer: to compose one takes some 50 ms, and a page asks often.
_composed: Dict[str, _Composed] = {}


class _Broken(NamedTuple):
    """In place of a body that could not be computed. ``ring``: what it is within, None when that is not known either."""
    ring: Optional[List[List[float]]] = None


class _Look:
    """One look at the world. ``own`` are the additions."""

    def __init__(self, base: Units, units: Units):
        self.base = base
        self.own = {unit[:2] for unit in units if unit[0] in KINDS and unit[2] == PRESENT and unit not in base}
        self.records: Dict[str, Mapping[str, Any]] = {}

    def of_base(self, one: Optional[Object]) -> bool:
        return one is not None and (*one, PRESENT) in self.base

    # --- inside a place of the base ---

    def in_place(self, place: Dict[str, Any]) -> List[_Found]:
        ident = str(place.get("id") or "")
        own = {one for one in self.own if one[0] in ("room", "placement") and parts_of(*one)[0] == ident and self.of_base(parent_of(*one))}
        if not own:
            return []
        try:
            return [found for found in self._composed_once(place, ident, own) if found[0] in own and (found[2] is None or self.of_base(found[2]))]
        except Exception as e:  # noqa: BLE001 — whatever is wrong with one place says nothing about the others
            _tell(("place", ident), e)
            return [(one, NOT_CHECKED, None) for one in own]

    def _composed_once(self, place: Dict[str, Any], ident: str, own: Set[Object]) -> Sequence[_Found]:
        """Out of memory as long as nothing the composer reads has changed."""
        from app.core.scene_recipe import compose_recorded, narrowed_fingerprint
        known = _composed.get(ident)
        if known is not None and known.own == own and known.key == narrowed_fingerprint(place, ident, known.reads):
            return known.found
        found, reads, key = compose_recorded(place, ident, lambda: tuple(self._compose(place, ident, own)))
        _composed[ident] = _Composed(frozenset(own), reads, key, found)
        return found

    def _compose(self, place: Dict[str, Any], ident: str, own: Set[Object]) -> Iterator[_Found]:
        """The other side of a finding may be anything here."""
        from app.core.room_recipe import compose_recipe
        from app.core.scene_recipe import compose_scene
        for problem in compose_scene(place, read_only=True)["problems"]:
            if problem["kind"] in _FINDINGS:
                for prop in problem["prop_ids"]:
                    yield ("placement", id_of(ident, problem["room_id"], prop)), _FINDINGS[problem["kind"]], None
            elif problem["kind"] == "room_outside_boundary":
                for room in problem["room_ids"]:
                    yield ("room", id_of(ident, room)), OUTSIDE_PLACE, None
        rooms = [room for room in place.get("rooms") or () if isinstance(room, dict)]
        plans = [(("room", id_of(ident, str(room.get("id") or ""))), *_plan(room)) for room in rooms if not _is_reserved(room)]
        for one, level, ring in plans:
            if one in own:
                for other, other_level, other_ring in plans:
                    if other != one and level == other_level and furnish_findings.overlap_area(ring, other_ring) > furnish_findings.IN_EACH_OTHER_TOL_M2:
                        yield one, OVERLAPS, other
        for room in rooms:
            name = str(room.get("id") or "")
            placed = {parts_of(*one)[-1] for one in own if one[0] == "placement" and parent_of(*one) == ("room", id_of(ident, name))}
            recipe = compose_recipe(room, [r for r in rooms if r is not room], map3d=place.get("map3d") or {}, read_only=True) if placed else None
            for prop, with_prop in furnish_findings.placements_in_each_other(recipe or {}, placed):
                yield ("placement", id_of(ident, name, prop)), OVERLAPS, ("placement", id_of(ident, name, with_prop))

    # --- on the map ---

    def on_map(self, places: Sequence[Dict[str, Any]]) -> Iterator[_Found]:
        """World props, the rooms they stand in, and places."""
        if all(one[0] == "placement" for one in self.own):
            return
        from app.core.map_layout_apply import boundaries_overlap
        from app.models.world_props import list_world_props
        named = {("place", str(place.get("id") or "")): place for place in places}
        for one in self.own & named.keys():
            for other, place in named.items():
                if self.of_base(other) and boundaries_overlap(_entry(named[one]), _entry(place)):
                    yield one, OVERLAPS, other
        rows = [(("world_prop", str(row["id"])), row) for row in list_world_props()]
        props = [(one, self._prop_body(one, row)) for one, row in rows if one in self.own or self.of_base(one)]
        for one, body in props:
            if one in self.own:
                for other, other_body in props:
                    if other not in self.own:
                        yield from _meeting(one, body, OVERLAPS, other, other_body, flat=False)
        for one, place in named.items():
            for room, body in self._walled(one, place):
                owner = next((o for o in (one, room) if o in self.own), None)
                if owner is None and not self.of_base(room):
                    continue
                for prop, prop_body in props:
                    if owner is None and prop in self.own:
                        yield from _meeting(prop, prop_body, IN_BUILDING, room, body)
                    elif owner is not None and prop not in self.own:
                        yield from _meeting(owner, body, IN_BUILDING, prop, prop_body)

    def _prop_body(self, one: Object, row: Mapping[str, Any]) -> Any:
        try:
            return self._drawn(row)
        except Exception as e:  # noqa: BLE001 — one damaged record, and the page still answers
            _tell(one, e)
            return _Broken()

    def _drawn(self, row: Mapping[str, Any]) -> Optional[Body]:
        """As drawn; of a backdrop building its walls."""
        from app.core import building_props, props
        from app.models.world_props import resolved_variant
        prop = str(row["prop_id"])
        if prop not in self.records:
            self.records[prop] = props.get_prop(prop, read_only=True) or {}
        record = self.records[prop]
        if not record:
            return None
        tiers = record.get("variant_tiers") or []
        shown = resolved_variant(row["id"], row["variant"], len(tiers))
        source = (tiers[shown].get("dims") if tiers else None) or record
        body = furnish_findings.body_of({
            "at": [row["x"], row["z"]], "yaw": row["yaw_deg"], "offset_y": row["offset_y"], "variant": shown, "variant_tiers": tiers,
            "dims": {name: source.get(name) for name in DIMS}, "ground_offset_m": (tiers[shown] if tiers else record).get("ground_offset_m")})
        building = building_props.record(prop)
        if body is not None and building:
            return body._replace(ring=[list(p) for p in building_props.world_ring(building["spec"], row["x"], row["z"], row["yaw_deg"])])
        return body

    def _walled(self, one: Object, place: Mapping[str, Any]) -> List[Tuple[Object, Any]]:
        """The rooms with walls on the ground, in world metres. When they cannot be told, the place in their stead."""
        from app.core.scene_recipe import derive_scalars
        from app.core.world_geometry import boundary_world_points, polygon_local_to_world
        if place.get("pos_x") is None or place.get("pos_z") is None:
            return []
        out: List[Tuple[Object, Any]] = []
        try:
            at = float(place["pos_x"]), float(place["pos_z"]), float(place.get("yaw_deg") or 0)
            storey = derive_scalars(place.get("map3d") or {}, 0)[2]
            for room in place.get("rooms") or ():
                if not isinstance(room, dict) or _is_reserved(room):
                    continue
                (level, ring), layout = _plan(room), room.get("layout") or {}
                world = polygon_local_to_world(ring, *at) if level == 0 and not (layout.get("always_visible") or layout.get("no_walls")) else None
                if world:
                    out.append((("room", id_of(one[1], str(room.get("id") or ""))), Body([list(p) for p in world], 0.0, storey)))
        except Exception as e:  # noqa: BLE001 — as in in_place()
            _tell(one, e)
            return [(one, _Broken([list(p) for p in boundary_world_points(place) or ()] or None))]
        return out


def _tell(one: Object, error: Exception) -> None:
    key = get_storage_dir(), one, repr(error)
    if key not in _told:
        _told.add(key)
        logger.warning("The own objects in or at %s %s cannot be checked for their position", *one, exc_info=error)


def _meeting(one: Object, body: Any, what: str, other: Object, other_body: Any, flat: bool = True) -> Iterator[_Found]:
    """``flat``: whether something flat counts."""
    if body is None or other_body is None:
        return
    if isinstance(body, _Broken):
        yield one, NOT_CHECKED, None
    elif isinstance(other_body, _Broken):
        if other_body.ring is None or furnish_findings.overlap_area(body.ring, other_body.ring):
            yield one, NOT_CHECKED, other
    elif (flat or not (body.flat or other_body.flat)) and furnish_findings.in_each_other(body, other_body):
        yield one, what, other


def _entry(place: Mapping[str, Any]) -> Dict[str, Any]:
    return {**{key: place.get(key) for key in ("pos_x", "pos_z", "yaw_deg")}, "boundary": (place.get("map3d") or {}).get("boundary")}


def _is_reserved(room: Mapping[str, Any]) -> bool:
    """The ground and the corridors: the server's, and as large as what they are in."""
    from app.models.world import GROUND_ROOM_ID, is_floor_room
    ident = str(room.get("id") or "")
    return ident == GROUND_ROOM_ID or is_floor_room(ident)


def _plan(room: Mapping[str, Any]) -> Tuple[int, List[List[float]]]:
    """Its level, and its outline in metres of the place."""
    from app.core.room_recipe import room_outline_local
    layout = room.get("layout") or {}
    return int(layout.get("level") or 0), room_outline_local(layout)


# --- the mark ----------------------------------------------------------------------------------------------------------

class _Marks:
    """What B says about the other side of a hint, as variant_decide.mark() puts it."""

    def __init__(self, base: Units):
        self.base = base
        self.units: Dict[Object, List[Unit]] = {}
        for unit in base:
            self.units.setdefault(unit[:2], []).append(unit)

    def of(self, one: Object, what: str, other: Optional[Object]) -> str:
        said: Units = {}
        if other is None:
            above: Optional[Object] = one
            while (above := parent_of(*above)) is not None:
                said[(*above, "#plan")] = self.base.get((*above, "#plan"))
        while other is not None:
            said.update({unit: self.base[unit] for unit in self.units.get(other, ()) if unit[2] != PRESENT and not unit[2].endswith((ORDER, UNNAMED))})
            said.update(self._size(other))
            if other[0] == "room" and one[0] != "room":     # where the room is in the world
                above = parent_of(*other)
                said[(*above, "#position")] = self.base.get((*above, "#position"))
            on = (self.base.get((*other, "#position")) or {}).get("on") if other[0] == "placement" else None
            other = ("placement", id_of(*parts_of(*other)[:-1], str(on))) if on else None
            if other is not None and any(unit[:2] == other for unit in said):
                break
        said = {unit: _rounded(value) for unit, value in said.items() if value is not None}
        return variant_decide.mark(list(said), variant_decide.States(said, Wanted({}, frozenset()), {}))

    def _size(self, other: Object) -> Units:
        """How large its prop is: set by hand, or built with its model. Without a variant of its own, that of each."""
        prop, shown = self.base.get((*other, "prop_id")), self.base.get((*other, "variant"))
        out: Units = {}
        for one in self.units if prop else ():
            if one[0] != "prop_variant" or parts_of(*one)[0] != prop or isinstance(shown, str) and parts_of(*one)[1] != shown:
                continue
            built = ((self.base.get((*one, FILES)) or {}).get("built") or {}).get("dims") or {}
            out.update({(*one, name): self.base.get((*one, name), built.get(name)) for name in DIMS})
        return out


def _rounded(value: Any) -> Any:
    """2 is 2.0, and 0.30000000000000004 is 0.3."""
    if isinstance(value, dict):
        return {key: _rounded(inner) for key, inner in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(inner) for inner in value]
    return round(float(value), _DIGITS) + 0.0 if isinstance(value, (int, float)) and not isinstance(value, bool) else value
