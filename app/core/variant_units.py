"""The build state of a world in comparable units.

A variant compares three states: the base at the last sync, the base now, itself now. What is compared, taken over, kept or
in conflict is one UNIT, :data:`Unit` = (kind, object id, field path) -> value. :func:`split` takes a build state apart (an export
manifest with its parsed JSON files, or the variant's own rows and files), :func:`join` puts one together again.

Objects and their ids (:func:`object_id`):

* every row of a build table (:data:`RECORDS`)
* inside a place ``room``, ``facade_sign``, ``npc_slot`` (by role), ``gallery_image`` (by file) and ``place_model`` ("building" or the room's
  id); inside a room ``placement``, ``marker``, ``room_light`` and ``room_item``: their id starts with the ids of what they are in
* ``prop`` and ``prop_variant`` (by uid, by file stem when a record has no uid yet)
* ``config`` and ``world_setup`` (id ""), ``settings`` (by key), ``ui_file``, ``door_model``, and ``file`` for a build file nobody else claims

Fields: ``""`` is the object's presence (True); a file can belong to an object without one (an item of the shared library).
A nested object is taken apart key by key, the keys joined with "." ("~", "." and "#" inside a key are written "~0", "~1", "~2").
A list is one value. What belongs together is one unit whose name starts with "#" (:data:`GROUPS`); its value names its members.
A list with ids (:data:`ID_LISTS`) gives an object per entry and ``<list>.#order``, the ids in order; entries without an id of their
own are together ``<list>.#unnamed``. Files are ``#files`` of a variant, model, item or door and ``#image`` of a picture, with their
entries in the JSON files several objects share.

WHAT COUNTS AS EQUAL decides :func:`same`, never ``==``:

* the order of keys never matters, 2 is 2.0, and None is the same as no unit
* a missing key equals None, "", [], {} and the default in :data:`DEFAULTS`. Not in ``config``: there "", [] and False say something
  against the shipped default, and only None and {} are nothing
* an order is compared on the ids both sides have; a file by its hash
* what :data:`NOT_COMPARED` names is always the same: such a unit comes with a new object and stays as it is in one that exists

A world prop, a placement, a sign and a row of a terrain area show a prop variant by its POSITION among the variants that are
active and have a mesh. In a unit this position is the variant's uid, so that a new order of the variants moves nothing. A
position outside that list, and one of a prop whose variants follow the seasons, names no variant and stays a number.

No unit holds what play or a clock wrote (:data:`NOT_UNITS`); :func:`join` takes that from the stored state.

Pure: no database, no storage, no import that needs them at module level.
"""
import json
import re
from copy import deepcopy
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Set, Tuple

from app.core.log import get_logger
from app.core.play_origin import ORIGIN_KEY, PLAY_ORIGIN, UNITS_KEY
from app.core.world_partition import IGNORED_FIELDS

logger = get_logger("variant_units")

#: kind, object id, field path
Unit = Tuple[str, str, str]
Units = Dict[Unit, Any]
Object = Tuple[str, str]
Row = Dict[str, Any]


class Joined(NamedTuple):
    """A build state as records and files, with the same parts :func:`split` takes. ``documents`` are the prop sidecars and the
    JSON files several objects share; ``files`` never lists those."""
    rows: Dict[str, List[Row]] = {}
    config: Dict[str, Any] = {}
    world_setup: Dict[str, Any] = {}
    walk_bounds: Optional[str] = None
    settings: Dict[str, str] = {}
    documents: Dict[str, Any] = {}
    files: Dict[str, Dict[str, Any]] = {}


class Record(NamedTuple):
    """How a table is read: the kind of its rows, their key columns, and per JSON column what an empty one holds."""
    kind: str
    keys: Tuple[str, ...]
    documents: Dict[str, Any] = {}


# --- the tables of the comparison --------------------------------------------------------------------------------------

#: Table -> its record. ``rooms`` is missing: its rows repeat what the place's ``meta`` says.
RECORDS: Dict[str, Record] = {
    "locations": Record("place", ("id",), {"visible_when": [], "accessible_when": [], "background_images": [], "meta": {}}),
    "terrain_types": Record("terrain_type", ("kind",), {"meta": {}}),
    "terrain_areas": Record("terrain_area", ("id",), {"polygon": [], "meta": {}}),
    "height_areas": Record("height_area", ("id",), {"polygon": [], "meta": {}}),
    "world_props": Record("world_prop", ("id",), {"building": None, "motion": None}),
    "world_lights": Record("world_light", ("id",), {"light": {}}),
    "scenery": Record("scenery", ("id",), {"spec": {}}),
    "building_styles_world": Record("building_style", ("id",), {"doc": {}}),
    "rules": Record("rule", ("id",), {"meta": {}}),
    "prompt_filters": Record("prompt_filter", ("id",), {"drop_blocks": [], "meta": {}, "bone_pose": {}}),
    "llm_template_overrides": Record("template_override", ("path",)),
    "items": Record("item", ("id",), {"pieces": {}, "slots": [], "meta": {}}),
    "activities": Record("activity", ("id",), {"meta": {}}),
    "pose_catalog_world": Record("pose", ("axis", "kind", "key"), {"doc": {}}),
    "clip_transitions_world": Record("clip_transition", ("from_pose", "to_pose")),
    "stat_overrides": Record("stat_override", ("scope", "key"), {"data": {}}),
    "quest_templates": Record("quest", ("id",), {
        "roles": [], "steps": [], "start_condition": {}, "prerequisites": {}, "dependencies": [], "setup_effects": [],
        "rewards": [], "repeat": {}, "translations": {}}),
}

#: Kind -> list with ids -> (kind of its entries, the key that is their id).
ID_LISTS: Dict[str, Dict[str, Tuple[str, str]]] = {
    "place": {"rooms": ("room", "id"), "map3d.facade_signs": ("facade_sign", "id"), "npc_slots": ("npc_slot", "role")},
    "room": {"layout.props": ("placement", "id"), "layout.markers": ("marker", "id"),
             "layout.lights": ("room_light", "id"), "items": ("room_item", "item_id")},
    "prop": {"model_variants": ("prop_variant", "uid")},
}

#: Kind -> name of the unit -> the fields that are one value.
GROUPS: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "place": {
        "#position": ("pos_x", "pos_z", "yaw_deg"),
        "#plan": tuple("map3d." + key for key in (
            "boundary", "outline", "level_outlines", "floors", "storey_height_m", "level_floors", "level_walls", "stairs",
            "elevator", "boundary_openings", "hull_openings"))},
    "room": {"#plan": tuple("layout." + key for key in (
        "x", "y", "w", "d", "level", "rotation", "outline", "outline_curves", "openings"))},
    "placement": {"#position": ("at", "yaw", "offset_y", "on")},
    "world_prop": {"#position": ("x", "z", "yaw_deg", "offset_y")},
    # a sign: what it says and in which letters; and the build, whose parts allow only some of each other (sign_props.check_spec)
    "prop_variant": {"#text": ("sign.text", "sign.glyphs", "sign.style"), "#form": ("sign.form", "sign.backplate", "sign.mount")},
    "world_light": {"#position": ("x", "z", "height_m")},
    "terrain_area": {"#shape": ("polygon", "meta.stroke")},
}

#: Kind -> nested objects that are one value. A motion and a start condition say first what they are, and their other keys
#: mean nothing without that.
WHOLE: Dict[str, Tuple[str, ...]] = {
    "scenery": ("spec",),
    "world_prop": ("motion",),
    "placement": ("motion",),
    "prop": ("prop_motion",),
    "quest": ("start_condition", "repeat"),
}

#: Kind -> fields that come with a new object and are never compared: written by the machine, moved by play, or a cache.
NOT_COMPARED: Dict[str, Tuple[str, ...]] = {
    "prop": ("slots_auto", "mount_suggested"),
    "prop_variant": ("dims_estimated", "stem"),
    "quest": ("revision",),
    "room_item": ("quantity", "anchors"),
    "terrain_area": ("created_at",),    # decides which area is drawn on top
    "height_area": ("created_at",),
    "door_model": ("#files",),
}
#: Files made from the GLB beside them: they go where it goes.
FOLLOWS_GLB = (".glb.areas.json", ".glb.surface.json", ".glb.water.json")
#: Kinds that are a cache: a new one is taken over, a missing one says nothing and drops nothing.
CACHES = ("door_model",)

#: Kind -> field -> the value a missing key stands for, as the readers and sanitizers of the record have it.
DEFAULTS: Dict[str, Dict[str, Any]] = {
    "place": {"yaw_deg": 0, "swim_allowed": False},
    "room": {"swim_allowed": False, "layout.level": 0, "layout.rotation": 0},
    "placement": {"yaw": 0, "offset_y": 0},
    "world_prop": {"yaw_deg": 0, "offset_y": 0},
    "room_item": {"hidden": False},
    "prop_variant": {"active": True},
}

#: Kind -> fields that are no unit: marks of play, time stamps, what follows from other fields. "#created_at" and
#: "#updated_at" are the columns of a place, whose record is its ``meta``.
NOT_UNITS: Dict[str, Tuple[str, ...]] = {
    **{record.kind: tuple(sorted(IGNORED_FIELDS.get(table, frozenset()) - set(NOT_COMPARED.get(record.kind, ()))))
       for table, record in RECORDS.items()},
    "place": (*sorted(IGNORED_FIELDS["locations"]), "#created_at", "#updated_at", "map3d.plan_width_m"),
    "room": (*sorted(IGNORED_FIELDS["rooms"]), ORIGIN_KEY),
    "placement": (ORIGIN_KEY,),
    "prop": (ORIGIN_KEY,),
    "world_prop": (*sorted(IGNORED_FIELDS["world_props"]), ORIGIN_KEY),
    "item": (*sorted(IGNORED_FIELDS["items"]), "meta." + ORIGIN_KEY),
    "room_item": (UNITS_KEY, "found_by"),
}

_PRESENT, _ORDER, _UNNAMED = "", ".#order", ".#unnamed"
_FILES, _IMAGE = "#files", "#image"
#: Fields of a prop or place for a file, a chosen model or a gallery section that none of its parts claims.
_LOOSE_FILE, _LOOSE_CHOICE, _LOOSE_SECTION = "#files.", "#selected.", "#gallery."

_PARENTS = {**{child: parent for parent, lists in ID_LISTS.items() for child, _ in lists.values()},
            "gallery_image": "place", "place_model": "place"}
_TABLE_OF = {record.kind: table for table, record in RECORDS.items()}
#: Kinds whose object id has more than one part.
_COMPOSITE = {*_PARENTS, *(record.kind for record in RECORDS.values() if len(record.keys) > 1)}
_BUILDING = "building"
_STAMPS = ("created_at", "updated_at")
_MISSING = object()


# --- ids, paths, values ------------------------------------------------------------------------------------------------

def object_id(*parts: str) -> str:
    """The id of an object from the ids of what it is in and its own, joined with "/". One part stays as it is."""
    return parts[0] if len(parts) == 1 else "/".join(p.replace("~", "~0").replace("/", "~1") for p in parts)


def parts_of(kind: str, ident: str) -> Tuple[str, ...]:
    """The parts :func:`object_id` joined."""
    if kind not in _COMPOSITE:
        return (ident,)
    return tuple(p.replace("~1", "/").replace("~0", "~") for p in ident.split("/"))


def parent_of(kind: str, ident: str) -> Optional[Object]:
    """The object this one lies in, None for one that stands alone. The model of a room lies in the room."""
    parent = _PARENTS.get(kind)
    if parent is None:
        return None
    parts = parts_of(kind, ident)
    if kind == "place_model" and parts[-1] != _BUILDING:
        return "room", ident
    return parent, object_id(*parts[:-1])


def _key(name: Any) -> str:
    return str(name).replace("~", "~0").replace(".", "~1").replace("#", "~2")


def _names(path: str) -> List[str]:
    return [p.replace("~2", "#").replace("~1", ".").replace("~0", "~") for p in path.split(".")]


def _get(record: Any, path: str) -> Any:
    for name in _names(path):
        if not isinstance(record, dict) or name not in record:
            return _MISSING
        record = record[name]
    return record


def _take(record: Dict[str, Any], path: str) -> Any:
    """Remove and return the value at a path; a parent that is empty without it goes too."""
    first, _, rest = path.partition(".")
    name = _names(first)[0]
    if name not in record:
        return _MISSING
    if not rest:
        return record.pop(name)
    inner = record[name]
    value = _take(inner, rest) if isinstance(inner, dict) else _MISSING
    if value is not _MISSING and not inner:
        del record[name]
    return value


def _set(record: Dict[str, Any], path: str, value: Any) -> None:
    *parents, last = _names(path)
    for name in parents:
        if not isinstance(record.get(name), dict):
            record[name] = {}
        record = record[name]
    if value == {} and isinstance(record.get(last), dict):
        return      # an empty object beside its own keys
    record[last] = deepcopy(value)


def _leaves(value: Any, path: str) -> Iterator[Tuple[str, Any]]:
    if isinstance(value, dict) and value:
        for name, inner in value.items():
            yield from _leaves(inner, f"{path}.{_key(name)}" if path else _key(name))
    elif path:
        yield path, value


def _plain(kind: str, field: str, value: Any) -> Any:
    """The value for a comparison, None when it says no more than a missing key."""
    if kind in ("config", "world_setup", "settings"):
        return None if value == {} else value
    if field.startswith("#") and isinstance(value, dict):
        members = {name: _plain(kind, name, inner) for name, inner in value.items()}
        return {name: inner for name, inner in members.items() if inner is not None} or None
    return None if value in ("", [], {}) or value == DEFAULTS.get(kind, {}).get(field, _MISSING) else value


def _same_file(a: Any, b: Any) -> bool:
    if not isinstance(a, dict) or not isinstance(b, dict):
        return a == b
    if "content" in a and "content" in b:
        return _without_fingerprint(a["content"]) == _without_fingerprint(b["content"])
    return a.get("sha256") == b.get("sha256")


def _without_fingerprint(sidecar: Dict[str, Any]) -> Dict[str, Any]:
    return {**sidecar, "hull": {k: v for k, v in sidecar["hull"].items() if k != "fingerprint"}}


def _same_files(a: Any, b: Any) -> bool:
    one, two = ({name: entry for name, entry in ((side or {}).get("files") or {}).items() if not name.endswith(FOLLOWS_GLB)}
                for side in (a, b))
    return (one.keys() == two.keys() and all(_same_file(one[name], two[name]) for name in one)
            and ((a or {}).get("selected") or None) == ((b or {}).get("selected") or None))


def same(unit: Unit, a: Any, b: Any) -> bool:
    """Whether two values of a unit mean the same (module docstring). None stands for a missing unit."""
    kind, _, field = unit
    if field in NOT_COMPARED.get(kind, ()):
        return True
    if field.endswith(_ORDER):
        one, two = a or [], b or []
        return [i for i in one if i in two] == [i for i in two if i in one]
    if field == _FILES:
        return _same_files(a, b)
    if field.startswith(_LOOSE_FILE):
        return field.endswith(tuple(_key(suffix) for suffix in FOLLOWS_GLB)) or _same_file(a, b)
    if field == _IMAGE:
        a, b = a or {}, b or {}
        return _same_file(a.get("file"), b.get("file")) and all((a.get(k) or None) == (b.get(k) or None) for k in ("prompt", "meta"))
    return _plain(kind, field, a) == _plain(kind, field, b)


# --- which variant a position means ------------------------------------------------------------------------------------

_SIDECAR = re.compile(r"^props/([^/]+)/sidecar\.json$")
_VARIANT_FILE = re.compile(r"^(model|source)(-v\d+)?(?=[._])(.+)$")
_MESH = re.compile(r"^props/([^/]+)/(model(?:-v\d+)?)(?:_\d+)?\.glb$")
_MODEL_URL = re.compile(r"^/assets/props/([^/?#]+)/model$")
_NO_MODEL = "__none__"


def _variant_id(entry: Mapping[str, Any]) -> Any:
    return entry.get("uid") or entry.get("stem")


class _Shown:
    """The variants a position counts, per prop: active ones with a mesh, in order (props.active_variant_tiers)."""

    def __init__(self, documents: Mapping[str, Any], files: Iterable[str]):
        self.documents = documents
        self.meshes = {found.groups() for found in map(_MESH.match, files) if found}
        self.known: Dict[str, List[str]] = {}

    def of(self, prop: Any) -> List[str]:
        if prop not in self.known:
            self.known[prop] = self._read(prop)
        return self.known[prop]

    def _read(self, prop: Any) -> List[str]:
        sidecar = self.documents.get(f"props/{prop}/sidecar.json")
        listed = sidecar.get("model_variants") if isinstance(sidecar, dict) else None
        entries = [e for e in listed if isinstance(e, dict) and _variant_id(e)] if isinstance(listed, list) else []
        if any(e.get("seasons") for e in entries):
            return []
        chosen = self.documents.get(f"props/{prop}/selection.json")
        declined = {stem for stem, tiers in (chosen.items() if isinstance(chosen, dict) else ())
                    if isinstance(tiers, dict) and tiers.get("full") == _NO_MODEL}
        return [_variant_id(e) for e in [e for e in entries if e.get("active", True)] or entries[:1]
                if (prop, e.get("stem")) in self.meshes and e.get("stem") not in declined]

    def to_uid(self, prop: Any, variant: Any) -> Any:
        shown = self.of(prop)
        counts = isinstance(variant, int) and not isinstance(variant, bool) and 0 <= variant < len(shown)
        return shown[variant] if counts else variant

    def to_position(self, prop: Any, variant: Any) -> Any:
        if not isinstance(variant, str):
            return variant
        shown = self.of(prop)
        return shown.index(variant) if variant in shown else None


def _entries(value: Any) -> List[Dict[str, Any]]:
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def _showing(kind: str, record: Dict[str, Any]) -> Iterator[Tuple[Any, Dict[str, Any]]]:
    """``(prop id, entry)`` of everything in a record that shows a prop by the position of its variant."""
    listed: List[Dict[str, Any]] = []
    if kind == "place":
        listed = _entries((record.get("map3d") or {}).get("facade_signs") if isinstance(record.get("map3d"), dict) else None)
        for room in _entries(record.get("rooms")):
            if isinstance(room.get("layout"), dict):
                listed = listed + _entries(room["layout"].get("props"))
    elif kind == "world_prop":
        building = record.get("building")
        listed = [record, *_entries(building.get("signs") if isinstance(building, dict) else None)]
    elif kind == "terrain_area" and isinstance(record.get("meta"), dict):
        stroke = record["meta"].get("stroke")
        for entry in (*_entries(record["meta"].get("scatter")), *_entries(stroke.get("along") if isinstance(stroke, dict) else None)):
            found = _MODEL_URL.match(str(entry.get("model") or ""))
            if found:
                yield found.group(1), entry
    for entry in listed:
        yield entry.get("prop_id"), entry


def _translate(kind: str, record: Dict[str, Any], change: Callable[[Any, Any], Any]) -> None:
    """Say every ``variant`` of a record the other way, in place; one that means nothing any more goes."""
    for prop, entry in _showing(kind, record):
        if entry.get("variant") is not None:
            entry["variant"] = change(prop, entry["variant"])
            if entry["variant"] is None and entry is not record:
                del entry["variant"]


# --- a record into units -----------------------------------------------------------------------------------------------

def _own_id(kind: str, key: str, entry: Any) -> str:
    """The id of a list entry, "" when it has none that can be used."""
    if not isinstance(entry, dict):
        return ""
    value = _variant_id(entry) if kind == "prop_variant" else entry.get(key)
    if not isinstance(value, str) or not value.strip():
        return ""
    return value.strip().lower() if kind == "npc_slot" else value


def _split_object(units: Units, kind: str, parts: Tuple[str, ...], record: Dict[str, Any]) -> None:
    """Write the units of a record and of what lies in it; uses the record up."""
    ident = object_id(*parts)
    units[(kind, ident, _PRESENT)] = True
    for path, (child, key) in ID_LISTS.get(kind, {}).items():
        listed = _get(record, path)
        if not isinstance(listed, list) or not listed:
            continue
        _take(record, path)
        order: List[str] = []
        unnamed = []
        for entry in listed:
            own = _own_id(child, key, entry)
            if not own or own in order:
                unnamed.append(entry)
                continue
            order.append(own)
            # the spelling of a role, and a missing uid, are not in the id
            _split_object(units, child, (*parts, own), {k: v for k, v in entry.items()
                                                        if k != key or child in ("npc_slot", "prop_variant")})
        if len(order) > 1 and child != "room_item":
            units[(kind, ident, path + _ORDER)] = order
        if unnamed:
            units[(kind, ident, path + _UNNAMED)] = unnamed
    for name, members in GROUPS.get(kind, {}).items():
        found = {path: value for path in members if (value := _take(record, path)) is not _MISSING}
        if found:
            units[(kind, ident, name)] = found
    for path in WHOLE.get(kind, ()):
        value = _take(record, path)
        if value is not _MISSING:
            units[(kind, ident, path)] = value
    for path, value in _leaves(record, ""):
        units[(kind, ident, path)] = value


def _load(text: Any) -> Any:
    """What a JSON column holds; a text that is no JSON stays one value."""
    try:
        return json.loads(text) if isinstance(text, str) else text
    except ValueError:
        return text


def _decoded(table: str, row: Row) -> Dict[str, Any]:
    documents = RECORDS[table].documents
    return {name: _load(value) if name in documents else value for name, value in row.items()}


def _place_record(row: Row, rooms: List[Row]) -> Dict[str, Any]:
    """The record of a place: its ``meta``, read like world._load_world_data does."""
    columns = _decoded("locations", row)
    meta = columns.pop("meta", None)
    record = dict(meta) if isinstance(meta, dict) else {}
    if not record.get("id"):        # a place of an old world: the columns are the record, and the rooms are rows
        record = {**{k: v for k, v in columns.items() if k not in _STAMPS}, **record, "rooms": []}
        for room in rooms:
            inner = _load(room.get("meta"))
            inner = inner if isinstance(inner, dict) else {}
            record["rooms"].append(inner if inner.get("id") else {
                **{k: v for k, v in room.items() if k not in ("meta", "location_id")}, **inner})
    for name in ("decency", "style_hint", "swim_allowed", "activity_hint", "yaw_deg"):
        if name not in record and columns.get(name):
            record[name] = columns[name]
    return record


def _split_rows(units: Units, tables: Mapping[str, List[Row]], shown: _Shown) -> None:
    rooms: Dict[Any, List[Row]] = {}
    for row in tables.get("rooms") or []:
        rooms.setdefault(row.get("location_id"), []).append(row)
    for table, rows in tables.items():
        record_of = RECORDS.get(table)
        if record_of is None:
            if table != "rooms" and rows:
                logger.warning("variant units: table %r is not known here and is not compared", table)
            continue
        for row in rows:
            if table == "locations":
                record = _place_record(row, rooms.get(row.get("id"), []))
            elif table == "rules":
                record = _load(row.get("meta"))
                record = record if isinstance(record, dict) and record else {"text": row.get("text"), "category": row.get("category")}
            else:
                record = _decoded(table, row)
            record = deepcopy(record)
            _translate(record_of.kind, record, shown.to_uid)
            for key in record_of.keys:
                record.pop(key, None)
            parts = tuple(str(row[key]) for key in record_of.keys)
            _split_object(units, record_of.kind, parts, record)
            if table == "locations":
                units.update({("place", parts[0], "#" + name): row[name] for name in _STAMPS if name in row})


# --- files into units --------------------------------------------------------------------------------------------------

_PROMPTS, _GALLERY_META, _SELECTION = "prompts.json", "gallery_meta.json", "selection.json"


def _entry(path: str, files: Mapping[str, Dict[str, Any]], documents: Mapping[str, Any]) -> Dict[str, Any]:
    """What a unit says of a file. The sidecar of a hull is there with its content: the fingerprint in it is not compared."""
    sidecar = documents.get(path)
    hull = sidecar.get("hull") if isinstance(sidecar, dict) else None
    return {**files[path], "content": sidecar} if isinstance(hull, dict) and "fingerprint" in hull else dict(files[path])


def is_shared_document(path: str) -> bool:
    """Whether a JSON file is taken apart into the units of several objects, instead of being one file of one object."""
    folder, _, rest = path.partition("/")
    name = path.rsplit("/", 1)[-1]
    return bool(_SIDECAR.match(path)
                or folder == "props" and rest.count("/") == 1 and name == _SELECTION
                or folder == "locations" and rest.endswith("/model3d/" + _SELECTION) and rest.count("/") == 2
                or folder == "world_gallery" and rest.count("/") == 1 and name in (_PROMPTS, _GALLERY_META))


def _model_owner(name: str, rooms: Iterable[str]) -> str:
    """"building" or the id of the room a file in ``model3d/`` belongs to, "" for any other."""
    if re.match(rf"{_BUILDING}(?![^_.])", name):
        return _BUILDING
    known = max((r for r in rooms if re.match(rf"room_{re.escape(r)}(?![^_.])", name)), key=len, default="")
    guessed = re.match(r"room_(.+?)(?:_\d+)?\.", name)
    return known or (guessed.group(1) if guessed else "")


def _add_file(units: Units, kind: str, ident: str, name: str, entry: Any, *, present: bool = True) -> None:
    if present:
        units.setdefault((kind, ident, _PRESENT), True)
    units.setdefault((kind, ident, _FILES), {"files": {}})["files"][name] = entry


def _split_files(units: Units, documents: Mapping[str, Any], files: Mapping[str, Dict[str, Any]]) -> None:
    rooms: Dict[str, List[str]] = {}
    for kind, ident, field in list(units):
        if kind == "room" and field == _PRESENT:
            place, room = parts_of(kind, ident)
            rooms.setdefault(place, []).append(room)
    stems = {(parts[0], stem): parts[1] for (kind, ident, field), stem in units.items()
             if kind == "prop_variant" and field == "stem" and (parts := parts_of(kind, ident))}
    for path in files:
        if path in documents and is_shared_document(path):
            continue
        folder, _, rest = path.partition("/")
        owner, _, name = rest.partition("/")
        entry = _entry(path, files, documents)
        if folder == "ui":
            _add_file(units, "ui_file", rest.split(".")[0], path, entry)
        elif not name:
            _add_file(units, "file", path, path, entry)
        elif folder == "world_gallery":
            ident = object_id(owner, name)
            units[("gallery_image", ident, _PRESENT)] = True
            units[("gallery_image", ident, _IMAGE)] = {"file": entry}
        elif folder == "door_models":
            _add_file(units, "door_model", owner, path, entry)
        elif folder in ("items", "footwear", "jewellery"):
            _add_file(units, "item", owner, path, entry, present=False)
        elif folder == "props":
            found = _VARIANT_FILE.match(name) if "/" not in name else None
            uid = stems.get((owner, "model" + (found.group(2) or ""))) if found else None
            if uid:
                _add_file(units, "prop_variant", object_id(owner, uid), found.group(1) + found.group(3), entry)
            else:
                units[("prop", owner, _LOOSE_FILE + _key(path))] = entry
        elif folder == "locations":
            model = name.removeprefix("model3d/")
            subject = _model_owner(model, rooms.get(owner, ())) if model != name and "/" not in model else ""
            if subject:
                _add_file(units, "place_model", object_id(owner, subject), path, entry)
            else:
                units[("place", owner, _LOOSE_FILE + _key(path))] = entry
        else:
            _add_file(units, "file", path, path, entry)
    for path, document in documents.items():
        if is_shared_document(path) and isinstance(document, dict):
            _split_shared(units, path, document, stems)


def _split_shared(units: Units, path: str, document: Dict[str, Any], stems: Mapping[Tuple[str, str], str]) -> None:
    """The entries of selection.json, prompts.json and gallery_meta.json go to the object they are about."""
    folder, owner, *_, name = path.split("/")
    if name == _SELECTION:
        for stem, chosen in document.items():
            subject = stem if stem == _BUILDING else stem.removeprefix("room_") if stem.startswith("room_") else ""
            if folder == "props" and (owner, stem) in stems:
                neutral = {tier: _renamed(file, stem, "model") for tier, file in chosen.items()} if isinstance(chosen, dict) else chosen
                key = ("prop_variant", object_id(owner, stems[owner, stem]))
                units.setdefault((*key, _FILES), {"files": {}})["selected"] = neutral
            elif folder == "locations" and subject:
                key = ("place_model", object_id(owner, subject))
                units.setdefault((*key, _PRESENT), True)
                units.setdefault((*key, _FILES), {"files": {}})["selected"] = deepcopy(chosen)
            else:
                units[("prop" if folder == "props" else "place", owner, _LOOSE_CHOICE + _key(stem))] = deepcopy(chosen)
    elif name == _PROMPTS:
        for image, prompt in document.items():
            units.setdefault(("gallery_image", object_id(owner, image), _IMAGE), {})["prompt"] = prompt
    elif name == _GALLERY_META:
        for section, content in document.items():
            if isinstance(content, dict):
                for image, value in content.items():
                    unit = units.setdefault(("gallery_image", object_id(owner, image), _IMAGE), {})
                    unit.setdefault("meta", {})[section] = deepcopy(value)
            else:
                units[("place", owner, _LOOSE_SECTION + _key(section))] = deepcopy(content)


def _renamed(name: Any, stem: str, other: str) -> Any:
    """The name of a file of one stem as it is called under another stem; any other text as it is."""
    found = _VARIANT_FILE.match(name) if isinstance(name, str) else None
    if not found or "model" + (found.group(2) or "") != stem:
        return name
    return found.group(1) + other[len("model"):] + found.group(3)


# --- the state into units ----------------------------------------------------------------------------------------------

def _split_all(state: Joined) -> Units:
    """Everything a state says, with what is no unit."""
    units: Units = {}
    _split_rows(units, state.rows, _Shown(state.documents, state.files))
    for path, sidecar in state.documents.items():
        found = _SIDECAR.match(path)
        if found and isinstance(sidecar, dict):
            _split_object(units, "prop", (found.group(1),), deepcopy(sidecar))
    _split_files(units, state.documents, state.files)
    for kind, document in (("config", state.config), ("world_setup", state.world_setup)):
        for path, value in _leaves(document or {}, ""):
            units[(kind, "", path)] = deepcopy(value)
    for key, value in {**(state.settings or {}), "walk.bounds": state.walk_bounds}.items():
        if value is not None:
            units[("settings", key, "value")] = value
    return units


def _built(units: Units) -> Units:
    """The units without what play made, what it marked, and what a clock or the machine derives."""
    made: Set[Object] = {(kind, ident) for (kind, ident, field), value in units.items()
                         if value == PLAY_ORIGIN and field == ("meta." + ORIGIN_KEY if kind == "item" else ORIGIN_KEY)
                         and field in NOT_UNITS.get(kind, ())}
    pieces = {ident: int(value or 0) for (kind, ident, field), value in units.items() if (kind, field) == ("room_item", UNITS_KEY)}
    left = {ident: int(units.get(("room_item", ident, "quantity"), 1) or 1) - count for ident, count in pieces.items() if count > 0}
    made |= {("room_item", ident) for ident, quantity in left.items() if quantity <= 0}
    # an entry about a picture that is not there says nothing
    made |= {(kind, ident) for kind, ident, field in units if field == _IMAGE and (kind, ident, _PRESENT) not in units}
    out: Units = {}
    for (kind, ident, field), value in units.items():
        if field in NOT_UNITS.get(kind, ()) or _within(made, kind, ident):
            continue
        if kind == "room_item" and ident in left and field in ("quantity", "anchors"):
            value = left[ident] if field == "quantity" else value[:left[ident]] if isinstance(value, list) else value
        if field.endswith(_ORDER):
            child = ID_LISTS[kind][field.removesuffix(_ORDER)][0]
            value = [i for i in value if (child, object_id(*parts_of(kind, ident), i)) not in made]
            if len(value) < 2:
                continue
        out[(kind, ident, field)] = value
    return out


def _within(objects: Set[Object], kind: str, ident: str) -> bool:
    """Whether an object is one of these or lies in one."""
    here: Optional[Object] = (kind, ident)
    while here is not None:
        if here in objects:
            return True
        here = parent_of(*here)
    return False


def split(tables: Mapping[str, List[Row]], config: Mapping[str, Any], world_setup: Mapping[str, Any], walk_bounds: Optional[str],
          settings: Mapping[str, str], documents: Mapping[str, Any], files: Mapping[str, Dict[str, Any]]) -> Units:
    """The units of a build state. ``documents`` are the parsed JSON files among ``files``: the prop sidecars and the files
    :func:`is_shared_document` names (one that is missing is compared as a file), and the sidecars of place models, without
    which a new hull fingerprint alone is a difference."""
    return _built(_split_all(Joined(dict(tables), dict(config), dict(world_setup), walk_bounds, dict(settings),
                                    dict(documents), dict(files))))


# --- units into a state ------------------------------------------------------------------------------------------------

class _Merge:
    """The objects of a set of units, and what the stored state knows beside them."""

    def __init__(self, units: Units, before: Units):
        self.fields: Dict[Object, Dict[str, Any]] = {}
        self.inside: Dict[Tuple[str, Optional[str]], List[str]] = {}
        self.before = before
        for (kind, ident, field), value in units.items():
            self.fields.setdefault((kind, ident), {})[field] = value
        for kind, ident in self.fields:
            if self.exists(kind, ident):
                above = object_id(*parts_of(kind, ident)[:-1]) if kind in _PARENTS else None
                self.inside.setdefault((kind, above), []).append(ident)

    def exists(self, kind: str, ident: str) -> bool:
        return _PRESENT in self.fields.get((kind, ident), {})

    def all(self, kind: str) -> List[str]:
        return [ident for k, ident in self.fields if k == kind]

    def record(self, kind: str, ident: str) -> Dict[str, Any]:
        """The record of an object with everything that lies in it, without its files."""
        out: Dict[str, Any] = {}
        fields = self.fields[(kind, ident)]
        for field in sorted(fields, key=lambda f: f.count(".")):    # an object before the keys in it
            if field in GROUPS.get(kind, {}):
                for path, value in fields[field].items():
                    _set(out, path, value)
            elif field and "#" not in field:
                _set(out, field, fields[field])
        for path, (child, key) in ID_LISTS.get(kind, {}).items():
            entries = [self._entry(child, key, one) for one in self._in_order(kind, ident, path, child)]
            entries += deepcopy(fields.get(path + _UNNAMED) or [])
            if entries:
                _set(out, path, entries)
        return out

    def _entry(self, child: str, key: str, ident: str) -> Dict[str, Any]:
        record = self.record(child, ident)
        return record if child in ("npc_slot", "prop_variant") else {key: parts_of(child, ident)[-1], **record}

    def _in_order(self, kind: str, ident: str, path: str, child: str) -> List[str]:
        """The entries of a list: in the order the units say; one they do not mention behind its neighbour in the stored
        list, a new one at the end."""
        own = {parts_of(child, one)[-1]: one for one in self.inside.get((child, ident), ())}
        said = self.fields[(kind, ident)].get(path + _ORDER)
        stored = self.before.get((kind, ident, path + _ORDER)) or []
        out = [i for i in said or stored if i in own]
        for position, name in enumerate(stored):
            if name in own and name not in out:
                behind = next((n for n in reversed(stored[:position]) if n in out), None)
                out.insert(out.index(behind) + 1 if behind is not None else 0, name)
        return [own[name] for name in [*out, *(n for n in own if n not in out)]]


def _carried(units: Units, before: Units, known: Units) -> Units:
    """What the stored state says and no unit does: play marks, stamps, and objects play made, as far as what they lie in is
    still there. A unit the variant had (``known``) and has no more was dropped and is not carried."""
    objects = {(kind, ident) for kind, ident, _ in units}
    had = {(kind, ident) for kind, ident, _ in known}
    standing = {(kind, ident) for kind, ident, field in units if field == _PRESENT}
    standing |= {(kind, ident) for kind, ident, field in before if field == _PRESENT and (kind, ident) not in had}

    def stands(kind: str, ident: str) -> bool:
        above = parent_of(kind, ident)
        return above is None or above in standing and stands(*above)

    return {unit: value for unit, value in before.items() if unit not in known and unit not in units
            and (unit[:2] in objects or unit[:2] not in had) and stands(*unit[:2])}


def _variant_stems(merge: _Merge, prop: str) -> Dict[str, str]:
    """uid -> the file stem of a prop's variants. A stored variant keeps its own; two worlds may have given the same stem to
    different variants, then the one that comes in gets the next free one."""
    variants = merge.inside.get(("prop_variant", prop), [])
    out: Dict[str, str] = {}
    for ident in sorted(variants, key=lambda i: ("prop_variant", i, "stem") not in merge.before):
        stem = merge.before.get(("prop_variant", ident, "stem")) or merge.fields[("prop_variant", ident)].get("stem") or "model"
        if stem in out.values():
            stem = next(s for s in ("model", *(f"model-v{n}" for n in range(2, len(variants) + 2))) if s not in out.values())
        out[ident] = stem
    return out


def _join_media(merge: _Merge, stored: Joined) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
    documents: Dict[str, Any] = {path: {} for path in stored.documents if is_shared_document(path)
                                 and not _SIDECAR.match(path) and _owner_stands(merge, path)}
    files: Dict[str, Dict[str, Any]] = {}

    def add(path: str, entry: Dict[str, Any]) -> None:
        files[path] = {k: v for k, v in entry.items() if k != "content"}

    def shared(path: str) -> Dict[str, Any]:
        return documents.setdefault(path, {})

    for prop in merge.all("prop"):
        stems = _variant_stems(merge, prop)
        if merge.exists("prop", prop):
            sidecar = merge.record("prop", prop)
            for ident, entry in zip(merge._in_order("prop", prop, "model_variants", "prop_variant"),
                                    sidecar.get("model_variants") or []):
                if entry.get("stem"):
                    entry["stem"] = stems[ident]
            documents[f"props/{prop}/sidecar.json"] = sidecar
        for ident, stem in stems.items():
            media = merge.fields[("prop_variant", ident)].get(_FILES) or {}
            for name, entry in (media.get("files") or {}).items():
                add(f"props/{prop}/{_renamed(name, 'model', stem)}", entry)
            if media.get("selected") is not None:
                chosen = media["selected"]
                shared(f"props/{prop}/{_SELECTION}")[stem] = {
                    tier: _renamed(name, "model", stem) for tier, name in chosen.items()} if isinstance(chosen, dict) else chosen
    for (kind, ident), fields in merge.fields.items():
        if kind == "prop_variant":
            continue
        media = fields.get(_FILES) or {}
        for path, entry in (media.get("files") or {}).items():
            add(path, entry)
        if kind == "place_model" and media.get("selected") is not None:
            place, subject = parts_of(kind, ident)
            stem = subject if subject == _BUILDING else f"room_{subject}"
            shared(f"locations/{place}/model3d/{_SELECTION}")[stem] = deepcopy(media["selected"])
        if _IMAGE in fields:
            place, image = parts_of(kind, ident)
            if "file" in fields[_IMAGE]:
                add(f"world_gallery/{place}/{image}", fields[_IMAGE]["file"])
            if "prompt" in fields[_IMAGE]:
                shared(f"world_gallery/{place}/{_PROMPTS}")[image] = fields[_IMAGE]["prompt"]
            for section, value in (fields[_IMAGE].get("meta") or {}).items():
                shared(f"world_gallery/{place}/{_GALLERY_META}").setdefault(section, {})[image] = deepcopy(value)
        for field, value in fields.items():
            if field.startswith(_LOOSE_FILE):
                add(_names(field[len(_LOOSE_FILE):])[0], value)
            elif field.startswith(_LOOSE_CHOICE):
                base = f"props/{ident}" if kind == "prop" else f"locations/{ident}/model3d"
                shared(f"{base}/{_SELECTION}")[_names(field[len(_LOOSE_CHOICE):])[0]] = deepcopy(value)
            elif field.startswith(_LOOSE_SECTION):
                shared(f"world_gallery/{ident}/{_GALLERY_META}")[_names(field[len(_LOOSE_SECTION):])[0]] = deepcopy(value)
    return documents, files


def _owner_stands(merge: _Merge, path: str) -> bool:
    folder, owner = path.split("/")[:2]
    return merge.exists("prop" if folder == "props" else "place", owner)


def _join_rows(merge: _Merge, before: _Shown, shown: _Shown, stored: Joined) -> Dict[str, List[Row]]:
    from app.core.world_geometry import polygon_plan_width_m
    from app.models.rules import rule_columns
    from app.models.world import location_columns, room_columns
    rows: Dict[str, List[Row]] = {table: [] for table in stored.rows}
    for table, record_of in RECORDS.items():
        kind = record_of.kind
        for ident in merge.inside.get((kind, None), []):
            keys = dict(zip(record_of.keys, parts_of(kind, ident)))
            record = merge.record(kind, ident)
            _translate(kind, record, shown.to_position)
            if kind == "place":
                fields = merge.fields[(kind, ident)]
                stamps = {name: fields["#" + name] for name in _STAMPS if "#" + name in fields}
                record = {**keys, **record, "rooms": record.get("rooms") or []}
                width = polygon_plan_width_m(_get(record, "map3d.boundary")) if _get(record, "map3d.boundary") is not _MISSING else 0
                _take(record, "map3d.plan_width_m")
                if width > 0:
                    _set(record, "map3d.plan_width_m", width)
                rows.setdefault(table, []).append({**keys, **location_columns(record), **stamps})
                rows.setdefault("rooms", []).extend(
                    {"id": room["id"], "location_id": ident, **room_columns(room)} for room in record["rooms"] if room.get("id"))
            elif kind == "rule":
                rows.setdefault(table, []).append({**keys, **rule_columns({**keys, **record})})
            else:
                for name, empty in record_of.documents.items():
                    value = record.get(name, empty)
                    record[name] = value if value is None or isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                rows.setdefault(table, []).append({**keys, **record})
    return rows


def join(units: Units, stored: Optional[Joined] = None, known: Optional[Units] = None) -> Joined:
    """The state these units describe: rows as they are written, JSON files parsed, the other files by path.

    ``units`` is the WHOLE state wanted, not a change: an object without its presence is not there. ``stored`` is the state that
    lies in the world now, with everything play put into it. What is no unit comes from there: marks, stamps, quantity and
    anchors of an item in a room, and whole objects play made. ``known`` are the units the stored state had for a comparison;
    what is neither in there nor in ``units`` is play's and stays. Without it the marks alone tell that apart.

    A row has every column but the stamps and marks of a new record. A stored object that is not in the result was dropped.
    ``plan_width_m`` of a place is measured again."""
    stored = stored or Joined()
    before = _split_all(stored)
    merged = {**units, **_carried(units, before, _built(before) if known is None else known)}
    for unit, value in before.items():
        if unit[0] == "room_item" and unit[2] in ("quantity", "anchors") and unit in merged:
            merged[unit] = value
    merge = _Merge(merged, before)
    documents, files = _join_media(merge, stored)
    config: Dict[str, Any] = {}
    world_setup: Dict[str, Any] = {}
    settings: Dict[str, str] = {}
    for (kind, ident), fields in merge.fields.items():
        if kind in ("config", "world_setup"):
            for field in sorted(fields, key=lambda f: f.count(".")):
                _set(config if kind == "config" else world_setup, field, fields[field])
        elif kind == "settings":
            settings[ident] = fields["value"]
    rows = _join_rows(merge, _Shown(stored.documents, stored.files), _Shown(documents, files), stored)
    return Joined(rows, config, world_setup, settings.pop("walk.bounds", None), settings, documents, files)


# --- references --------------------------------------------------------------------------------------------------------

#: Name of a field -> the kind of object its text (or each text in its list) is the id of.
REFERENCE_FIELDS: Dict[str, str] = {
    "prop_id": "prop", "default_door_prop_id": "prop", "screen": "prop",
    "location_id": "place", "location": "place", "go_to": "place",
    "room_id": "room", "room_ids": "room", "rooms": "room", "room": "room", "to": "room", "entry_room": "room",
    "item_id": "item", "knowledge_item_id": "item", "item": "item",
    "viaduct_id": "scenery", "terrain": "terrain_type", "bed_kind": "terrain_type", "style": "building_style",
}
#: Fields that hold condition expressions.
_CONDITIONS = ("condition", "actor_condition", "expression", "visible_when", "accessible_when")


def _said(name: str, value: Any, around: Mapping[str, Any]) -> Iterator[Tuple[str, str, Mapping[str, Any]]]:
    """Every text in a value as (name of its field, text, the object it stands in)."""
    if isinstance(value, str):
        yield name, value, around
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield from _said(str(key).rsplit(".", 1)[-1], inner, value)
    elif isinstance(value, list):
        for inner in value:
            yield from _said(name, inner, around)


def references(units: Units) -> Dict[Object, Set[Object]]:
    """Object -> the objects that point to it, as far as both are in these units. What merely lies in an object
    (:func:`parent_of`) does not point to it. A name in a plain text is not looked for."""
    objects = {(kind, ident) for kind, ident, field in units if field == _PRESENT}
    rooms: Dict[str, List[str]] = {}
    items: Dict[str, List[str]] = {}
    for kind, ident in objects:
        if kind == "room":
            rooms.setdefault(parts_of(kind, ident)[1], []).append(ident)
        elif kind == "item":
            for name in (ident, str(units.get(("item", ident, "name")) or "")):
                items.setdefault(name.strip().casefold(), []).append(ident)
    out: Dict[Object, Set[Object]] = {}

    def point(source: Object, kind: str, ident: str) -> None:
        if (kind, ident) in objects and (kind, ident) != source:
            out.setdefault((kind, ident), set()).add(source)

    for (kind, ident, field), value in units.items():
        source, parts = (kind, ident), parts_of(kind, ident)
        if (kind, ident) not in objects or field == _PRESENT or field.endswith(_ORDER) or kind in ("config", "world_setup", "settings"):
            continue
        place = parts[0] if kind == "place" or _PARENTS.get(kind) in ("place", "room") else ""
        if kind == "room_item":
            point(source, "item", parts[2])
        if field == _FILES or field.startswith(_LOOSE_FILE):
            continue
        for name, text, around in _said(_names(field)[-1], value, {field: value}):
            wanted = REFERENCE_FIELDS.get(name)
            if wanted == "room":
                where = str(around.get("location_id") or around.get("location") or place)
                for target in [object_id(where, text)] if where else rooms.get(text, []) if not text.startswith("__") else []:
                    point(source, "room", target)
            elif wanted:
                point(source, wanted, text)
            if name == "kind" and kind == "terrain_area" and field == "kind":
                point(source, "terrain_type", text)
            elif name == "on" and kind in ("placement", "room_item"):
                point(source, "placement", object_id(*parts[:2], text))
            elif name == "background_images" and place:
                point(source, "gallery_image", object_id(place, text))
            elif name == "file" and around.get("location_id"):
                point(source, "gallery_image", object_id(str(around["location_id"]), text))
            elif name == "model" and (found := _MODEL_URL.match(text)):
                point(source, "prop", found.group(1))
                point(source, "prop_variant", object_id(found.group(1), str(around.get("variant"))))
            elif name == "variant":
                prop = around.get("prop_id") or units.get((kind, ident, "prop_id"))
                if prop:
                    point(source, "prop_variant", object_id(str(prop), text))
            elif name in _CONDITIONS:
                from app.core.activity_engine import condition_references
                for family, token in condition_references(text):
                    if family in ("item", "room_item"):
                        for target in items.get(token.casefold(), []):
                            point(source, "item", target)
    return out
