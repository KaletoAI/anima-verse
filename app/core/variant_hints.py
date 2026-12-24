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
* What cannot be computed is NOT_CHECKED for the additions it concerns; everything else is answered. That cannot be dismissed (its mark is ""): it goes when
  the thing can be computed again.
"""
import threading
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from app.core import furnish_findings, variant_apply as apply, variant_decide
from app.core.build_names import Refusal
from app.core.db import get_connection, transaction
from app.core.furnish_findings import Body
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.variant_names import called, named
from app.core.variant_plan import Wanted, World, read_world
from app.core.variant_units import DIMS, FILES, ORDER, PRESENT, UNNAMED, Object, Unit, Units, object_id as id_of, parent_of, parts_of

logger = get_logger("variant_hints")

OUTSIDE_ROOM, OFF_WALL, IN_DOORWAY, IN_ELEVATOR = "outside room", "off wall", "in doorway", "in elevator"
OVERLAPS, IN_BUILDING, OUTSIDE_PLACE, NOT_CHECKED = "overlaps", "in building", "outside place", "not checked"
KINDS = ("placement", "room", "world_prop", "place")
#: Dismissed in the same table, and no hint of this module: core.variant_mentions.
MENTIONED = "names somebody"
#: What the composer finds about a placement -> what is said here.
_FINDINGS = {"prop_outside_room": OUTSIDE_ROOM, "wall_prop_off_wall": OFF_WALL, "wall_prop_facing_wall": OFF_WALL, "prop_in_doorway": IN_DOORWAY,
             "prop_in_elevator": IN_ELEVATOR}
#: Numbers in a mark: millimetres, and thousandths of a degree.
_DIGITS = 3
#: How far around its position something of unknown size is taken to reach, in metres.
_REACH_M = 30.0

#: (the world, what, the error) that is in the log already: a page asks every few seconds.
_told: Dict[Tuple[Path, Object, str], bool] = {}
#: Most entries of _told and of _composed; the oldest goes first.
MOST_KEPT = 1000
_lock = threading.Lock()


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
    name = called(named([(*seen.about, PRESENT)], units, base)[0])
    if what == NOT_CHECKED:
        raise Refusal("It cannot be told how {name} stands, so there is nothing to dismiss.", name=name)
    if seen not in _all(base, units):
        raise variant_decide.DecisionOutdated("{name} is not as it was when you decided about it. Look at the preview again and decide anew.", name=name)
    with transaction() as conn:
        conn.execute("INSERT INTO variant_dismissed (kind, object_id, what, other, mark) VALUES (?, ?, ?, ?, ?) "
                     "ON CONFLICT(kind, object_id, what, other) DO UPDATE SET mark=excluded.mark", (*seen.key, mark))
        gone = [row for row in conn.execute("SELECT DISTINCT kind, object_id FROM variant_dismissed WHERE what<>?", (MENTIONED,)).fetchall() if (row[0], row[1], PRESENT) not in units]
        conn.executemany("DELETE FROM variant_dismissed WHERE kind=? AND object_id=? AND what<>?", [(*row, MENTIONED) for row in gone])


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
    """What was computed for a place. ``asked``: what it was asked for. ``key`` stands for all the composer read, as scene_recipe.compose_recorded() gives it."""
    asked: FrozenSet[Object]
    reads: FrozenSet[str]
    key: str
    result: Tuple[Any, ...]


#: (which computation, place) -> the last answer: to compose one takes some 50 ms, and a page asks often.
_composed: Dict[Tuple[str, str], _Composed] = {}


def _keep(store: Dict[Any, Any], key: Any, value: Any) -> None:
    with _lock:
        store[key] = value
        while len(store) > MOST_KEPT:
            del store[next(iter(store))]


def _remembered(which: str, place: Dict[str, Any], asked: Set[Object], compute: Callable[[], Iterator[Any]]) -> Tuple[Any, ...]:
    """Out of memory as long as nothing the composer reads has changed."""
    from app.core.scene_recipe import compose_recorded, narrowed_fingerprint
    ident = str(place.get("id") or "")
    known = _composed.get((which, ident))
    if known is not None and known.asked == asked and known.key == narrowed_fingerprint(place, ident, known.reads):
        return known.result
    result, reads, key = compose_recorded(place, ident, lambda: tuple(compute()))
    _keep(_composed, (which, ident), _Composed(frozenset(asked), reads, key, result))
    return result


class _Broken(NamedTuple):
    """In place of a body that could not be computed. ``ring``: what it is within; None when it is nowhere, as far as anyone can tell."""
    ring: Optional[List[List[float]]]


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
            found = _remembered("inside", place, own, lambda: self._compose(place, ident, own))
            return [one for one in found if one[0] in own and (one[2] is None or self.of_base(one[2]))]
        except Exception as e:  # noqa: BLE001 — whatever is wrong with one place says nothing about the others
            _tell(("place", ident), e)
            return [(one, NOT_CHECKED, None) for one in own]

    def _compose(self, place: Dict[str, Any], ident: str, own: Set[Object]) -> Iterator[_Found]:
        """Either side of a finding may be anything here."""
        from app.core.room_recipe import boundary_points, compose_recipe
        from app.core.scene_recipe import compose_scene
        rooms = [room for room in place.get("rooms") or () if isinstance(room, dict)]
        problems = compose_scene(place, read_only=True)["problems"]
        for problem in problems:
            if problem["kind"] in _FINDINGS and problem["kind"] != "prop_in_doorway":
                yield from _said_about(problem, ident)
            elif problem["kind"] == "room_outside_boundary":
                for room in problem["room_ids"]:
                    yield ("room", id_of(ident, room)), OUTSIDE_PLACE, None
        doors = [problem for problem in problems if problem["kind"] == "prop_in_doorway"]
        of_base = [room for room in rooms if _is_reserved(room) or self.of_base(("room", id_of(ident, str(room.get("id") or ""))))]
        if doors and any((room.get("layout") or {}).get("openings") for room in rooms if room not in of_base):   # the doors of the base alone
            doors = [problem for problem in compose_scene({**place, "rooms": of_base}, read_only=True)["problems"] if problem["kind"] == "prop_in_doorway"]
        for problem in doors:
            yield from _said_about(problem, ident)
        plans = [(("room", id_of(ident, str(room.get("id") or ""))), *_plan(room)) for room in rooms if not _is_reserved(room)]
        for one, level, ring in plans:
            if one in own:
                for other, other_level, other_ring in plans:
                    if other != one and level == other_level and furnish_findings.overlap_area(ring, other_ring) > furnish_findings.IN_EACH_OTHER_TOL_M2:
                        yield one, OVERLAPS, other
        walled, boundary = _walled(place), boundary_points(place.get("map3d"))
        for room in rooms:
            name = str(room.get("id") or "")
            here = "room", id_of(ident, name)
            placed = {parts_of(*one)[-1] for one in own if one[0] == "placement" and parent_of(*one) == here}
            is_open = _is_open(room)
            if not placed and not (is_open and any(one in own for one, _ in walled)):
                continue
            recipe = compose_recipe(room, [r for r in rooms if r is not room], map3d=place.get("map3d") or {}, read_only=True) or {}
            for prop, with_prop in furnish_findings.placements_in_each_other(recipe, placed):
                yield ("placement", id_of(ident, name, prop)), OVERLAPS, ("placement", id_of(ident, name, with_prop))
            for prop, body in furnish_findings.bodies_of(recipe).items() if is_open else ():
                thing = "placement", id_of(ident, name, prop)
                for other, walls in walled:
                    if furnish_findings.in_each_other(body, walls):
                        yield thing, IN_BUILDING, other
                        yield other, IN_BUILDING, thing
                if boundary and _is_ground(room) and furnish_findings.reaches_out(body, boundary):
                    yield thing, OUTSIDE_PLACE, None

    # --- on the map ---

    def on_map(self, places: Sequence[Dict[str, Any]]) -> Iterator[_Found]:
        """World props, what stands in the open around them, the rooms they stand in, and places."""
        from app.core.world_geometry import boundary_world_points
        from app.models.world_props import list_world_props
        named = {("place", str(place.get("id") or "")): place for place in places}
        in_the_open = [pair for one, place in named.items() if self.of_base(one) for pair in self._in_the_open(one, place)]
        if not in_the_open and all(one[0] == "placement" for one in self.own):
            return
        rings = {one: [list(p) for p in boundary_world_points(place) or ()] for one, place in named.items()} if self.own & named.keys() else {}
        for one in self.own & named.keys():
            for other, ring in rings.items():       # neighbours may touch
                if self.of_base(other) and furnish_findings.overlap_area(rings[one], ring) > furnish_findings.IN_EACH_OTHER_TOL_M2:
                    yield one, OVERLAPS, other
        rows = [(("world_prop", str(row["id"])), row) for row in list_world_props()]
        props = [(one, self._prop_body(one, row)) for one, row in rows if one in self.own or self.of_base(one)]
        for some, others in ((props, props + in_the_open), (in_the_open, props)):
            for one, body in some:
                if one in self.own:
                    for other, other_body in others:
                        if other not in self.own:
                            yield from _meeting(one, body, OVERLAPS, other, other_body, flat=False)
        for one, place in named.items():
            for room, body in self._buildings(one, place):
                owner = next((o for o in (one, room) if o in self.own), None)
                if room not in self.own and not self.of_base(room):     # made in play
                    continue
                for prop, prop_body in props:
                    if owner is None and prop in self.own:
                        yield from _meeting(prop, prop_body, IN_BUILDING, room, body)
                    elif owner is not None and prop not in self.own:
                        yield from _meeting(owner, body, IN_BUILDING, prop, prop_body)

    def _in_the_open(self, one: Object, place: Dict[str, Any]) -> List[Tuple[Object, Any]]:
        """What stands on the ground of a place of the base and in its rooms without walls, in world metres. Of the base's only when there is something own on
        the map to compare it with. When it cannot be told, the place in its stead."""
        if place.get("pos_x") is None or place.get("pos_z") is None:
            return []
        try:
            rooms = {("room", id_of(one[1], str(room.get("id") or ""))) for room in place.get("rooms") or ()
                     if isinstance(room, dict) and (room.get("layout") or {}).get("props") and _is_open(room)}
            asked = {room for room in rooms if self.of_base(room)}
            if not any(o[0] == "world_prop" for o in self.own):
                asked &= {parent_of(*o) for o in self.own if o[0] == "placement"}
            bodies = _remembered("in the open", place, asked, lambda: _open_bodies(place, asked)) if asked else ()
            return [(thing, body) for thing, body in bodies if thing in self.own or self.of_base(thing)]
        except Exception as e:  # noqa: BLE001 — as in in_place()
            _tell(one, e)
            return [(one, _Broken(_reach(place)))]

    def _prop_body(self, one: Object, row: Mapping[str, Any]) -> Any:
        try:
            return self._drawn(row)
        except Exception as e:  # noqa: BLE001 — one damaged record, and the page still answers
            _tell(one, e)
            return _Broken(_around(row["x"], row["z"]))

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

    def _buildings(self, one: Object, place: Mapping[str, Any]) -> List[Tuple[Object, Any]]:
        """_walled() in world metres. When it cannot be told, the place in its stead."""
        if place.get("pos_x") is None or place.get("pos_z") is None:
            return []
        try:
            return [(room, _on_map(body, place)) for room, body in _walled(place)]
        except Exception as e:  # noqa: BLE001 — as in in_place()
            _tell(one, e)
            return [(one, _Broken(_reach(place)))]


def _said_about(problem: Mapping[str, Any], ident: str) -> Iterator[_Found]:
    for prop in problem["prop_ids"]:
        yield ("placement", id_of(ident, problem["room_id"], prop)), _FINDINGS[problem["kind"]], None


def _walled(place: Mapping[str, Any]) -> List[Tuple[Object, Body]]:
    """The rooms with walls that stand on the ground, in metres of the place."""
    from app.core.scene_recipe import derive_scalars
    storey = derive_scalars(place.get("map3d") or {}, 0)[2]
    out = []
    for room in place.get("rooms") or ():
        if isinstance(room, dict) and not _is_reserved(room) and not _is_open(room):
            level, ring = _plan(room)
            if level == 0 and ring:
                out.append((("room", id_of(str(place.get("id") or ""), str(room.get("id") or ""))), Body(ring, 0.0, storey)))
    return out


def _open_bodies(place: Mapping[str, Any], asked: Set[Object]) -> Iterator[Tuple[Object, Body]]:
    """What stands in the rooms ``asked`` for, in world metres."""
    from app.core.room_recipe import compose_recipe
    rooms = [room for room in place.get("rooms") or () if isinstance(room, dict)]
    for room in rooms:
        parts = str(place.get("id") or ""), str(room.get("id") or "")
        if ("room", id_of(*parts)) in asked:
            recipe = compose_recipe(room, [r for r in rooms if r is not room], map3d=place.get("map3d") or {}, read_only=True) or {}
            for prop, body in furnish_findings.bodies_of(recipe).items():
                yield ("placement", id_of(*parts, prop)), _on_map(body, place)


def _on_map(body: Body, place: Mapping[str, Any]) -> Body:
    from app.core.world_geometry import polygon_local_to_world
    ring = polygon_local_to_world(body.ring, float(place["pos_x"]), float(place["pos_z"]), float(place.get("yaw_deg") or 0))
    return body._replace(ring=[list(p) for p in ring or ()])


def _reach(place: Mapping[str, Any]) -> Optional[List[List[float]]]:
    """What is within the boundary, or near the place when it has none."""
    from app.core.world_geometry import boundary_world_points
    return [list(p) for p in boundary_world_points(place) or ()] or _around(place["pos_x"], place["pos_z"])


def _around(x: Any, z: Any) -> Optional[List[List[float]]]:
    try:
        return furnish_findings.footprint(float(x), float(z), 2 * _REACH_M, 2 * _REACH_M, 0.0)
    except (TypeError, ValueError):
        return None


def _tell(one: Object, error: Exception) -> None:
    key = get_storage_dir(), one, repr(error)
    if key not in _told:
        _keep(_told, key, True)
        logger.warning("The own objects in or at %s %s cannot be checked for their position", *one, exc_info=error)


def _meeting(one: Object, body: Any, what: str, other: Object, other_body: Any, flat: bool = True) -> Iterator[_Found]:
    """``flat``: whether something flat counts."""
    if body is None or other_body is None:
        return
    if isinstance(body, _Broken):
        yield one, NOT_CHECKED, None
    elif isinstance(other_body, _Broken):
        if other_body.ring and furnish_findings.overlap_area(body.ring, other_body.ring):
            yield one, NOT_CHECKED, other
    elif (flat or not (body.flat or other_body.flat)) and furnish_findings.in_each_other(body, other_body):
        yield one, what, other


def _is_ground(room: Mapping[str, Any]) -> bool:
    from app.models.world import GROUND_ROOM_ID
    return str(room.get("id") or "") == GROUND_ROOM_ID


def _is_open(room: Mapping[str, Any]) -> bool:
    """The ground, and a room on it that has no walls."""
    layout = room.get("layout") or {}
    return _is_ground(room) or not _is_reserved(room) and bool(layout.get("always_visible") or layout.get("no_walls")) and int(layout.get("level") or 0) == 0


def _is_reserved(room: Mapping[str, Any]) -> bool:
    """The ground and the corridors: the server's, and as large as what they are in."""
    from app.models.world import is_floor_room
    return _is_ground(room) or is_floor_room(str(room.get("id") or ""))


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
        if what == NOT_CHECKED:
            return ""
        said: Units = {}
        if what == IN_DOORWAY:
            said.update(self._next_door(parent_of(*one)))
        within = set(_above(one))
        if other is None:
            said.update({(*above, "#plan"): self.base.get((*above, "#plan")) for above in within})
        while other is not None:
            said.update({unit: self.base[unit] for unit in self.units.get(other, ()) if unit[2] != PRESENT and not unit[2].endswith((ORDER, UNNAMED))})
            said.update(self._size(other))
            for above in _above(other):     # where all of that is, unless ``one`` is in it too
                if above not in within:
                    name = "#plan" if above[0] == "room" else "#position"
                    said[(*above, name)] = self.base.get((*above, name))
            on = (self.base.get((*other, "#position")) or {}).get("on") if other[0] == "placement" else None
            other = ("placement", id_of(*parts_of(*other)[:-1], str(on))) if on else None
            if other is not None and any(unit[:2] == other for unit in said):
                break
        said = {unit: _rounded(value) for unit, value in said.items() if value is not None}
        return variant_decide.mark(list(said), variant_decide.States(said, Wanted({}, frozenset()), {}))

    def _next_door(self, room: Object) -> Units:
        """The plans of the rooms that have a wall in common with this one: a door may be stored with either."""
        from app.core.room_recipe import share_a_wall
        plans = {(*one, "#plan"): self.base.get((*one, "#plan")) or {} for one in self.units if one[0] == "room" and parent_of(*one) == parent_of(*room)}
        layouts = {unit: {name.removeprefix("layout."): value for name, value in plan.items()} for unit, plan in plans.items()}
        mine = layouts.get((*room, "#plan"), {})
        return {unit: plans[unit] for unit, layout in layouts.items() if unit[:2] != room and share_a_wall(mine, layout)}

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


def _above(one: Object) -> Iterator[Object]:
    """What it is in: the room, the place."""
    above: Optional[Object] = one
    while (above := parent_of(*above)) is not None:
        yield above


def _rounded(value: Any) -> Any:
    """2 is 2.0, and 0.30000000000000004 is 0.3."""
    if isinstance(value, dict):
        return {key: _rounded(inner) for key, inner in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(inner) for inner in value]
    return round(float(value), _DIGITS) + 0.0 if isinstance(value, (int, float)) and not isinstance(value, bool) else value
