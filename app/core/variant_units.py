"""The build state of a world in comparable units.

A variant compares three states: the base at the last sync, the base now, itself now. What is compared, taken over, kept or
in conflict is one UNIT, :data:`Unit` = (kind, object id, field path) -> value. :func:`split` takes a build state apart (an export
manifest with its parsed JSON files, or the variant's own rows and files), :func:`join` puts one together again.

Objects and their ids (:func:`object_id`):

* every row of a build table (:data:`RECORDS`)
* inside a place ``room``, ``facade_sign``, ``npc_slot`` (by role), ``gallery_image`` (by file) and ``place_model`` ("building" or the room's
  id); inside a room ``placement``, ``marker``, ``room_light`` and ``room_item``: their id starts with the ids of what they are in
* ``prop`` and ``prop_variant`` (by uid; a record without one gets the uid props.variant_uid derives)
* ``character`` (by name, :func:`split_character`): in no table of the build, so neither split() nor join() knows one
* ``config`` and ``world_setup`` (id ""), ``settings`` (by key), ``ui_file``, ``door_model``, and ``file`` for a build file nobody else claims

Fields: ``""`` is the object's presence (True); a file can belong to an object without one (an item of the shared library).
A nested object is taken apart key by key, the keys joined with "." ("~", "." and "#" inside a key are written "~0", "~1", "~2", an empty key "~3").
A list is one value. What belongs together is one unit whose name starts with "#" (:data:`GROUPS`); its value names its members.
A list with ids (:data:`ID_LISTS`) gives an object per entry and ``<list>.#order``, the ids in order; entries without an id of their
own are together ``<list>.#unnamed``. Files are ``#files`` of a variant, model, item or door and ``#image`` of a picture, with their
entries in the JSON files several objects share.

WHAT COUNTS AS EQUAL decides :func:`same`, never ``==``:

* the order of keys never matters, 2 is 2.0, and None is the same as no unit
* a missing key equals None, "", [], {} and the default in :data:`DEFAULTS`, or in :data:`INNER_DEFAULTS` inside a list that is one value. Not in ``config``: there "", [] and False say something
  against the shipped default, and only None and {} are nothing
* an order is compared on the ids both sides have; a file by its hash
* a model the server built from a description (sign, screen, hologram, effect, house) by what it shows: tier, hash, rotation, what it was built from. When it was built, and so
  what its files are called, says nothing. What B says from before this was noted is compared by name and hash
* what :data:`NOT_COMPARED` names is always the same: such a unit comes with a new object and stays as it is in one that exists

A world prop, a placement, a sign and a row of a terrain area show a prop variant by its POSITION among the variants that are
active and have a mesh. In a unit this position is the variant's uid, so that a new order of the variants moves nothing. A
position outside that list, and one of a prop whose variants follow the seasons, names no variant and stays a number. A uid that
has no position in the joined state keeps the stored number or goes; either way ``Joined.lost_picks`` names it.

The model of a sign, screen, hologram or effect is computed from its spec, and so are "motion" (what the client is told about the model),
the size and the light. These are ``built`` in the unit of the model's files: they stay and go with it. A size somebody set is a field as
ever, a light somebody set or switched off is ``#light``; either is not in ``built`` then, and the files are compared without it. The
description it gives itself is :data:`AUTOMATIC`, whatever it says. The ``bbox`` of a prop stays and goes with the files of its first
variant as well, but is never compared.

No unit holds what play or a clock wrote (:data:`NOT_UNITS`); :func:`join` takes that from the stored state.

Pure: no database, no storage, no import that needs them at module level.
"""
import hashlib
import json
import re
from copy import deepcopy
from functools import lru_cache
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Set, Tuple

from app.core import light_spec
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
    JSON files several objects share, and a model's sidecar :func:`join` had to rewrite; ``files`` never lists those.

    Only :func:`join` fills the last two. ``renames``: where a prop variant's file lies in the state its unit came from -> its path
    here. ``lost_picks``: the units that show a prop variant which cannot be shown here, with what they asked for."""
    rows: Dict[str, List[Row]] = {}
    config: Dict[str, Any] = {}
    world_setup: Dict[str, Any] = {}
    walk_bounds: Optional[str] = None
    settings: Dict[str, str] = {}
    documents: Dict[str, Any] = {}
    files: Dict[str, Dict[str, Any]] = {}
    renames: Dict[str, str] = {}
    lost_picks: Tuple[Tuple[Unit, str], ...] = ()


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
    # and the mode of a screen with what only that mode has
    "prop_variant": {"#text": ("sign.text", "sign.glyphs", "sign.style"), "#form": ("sign.form", "sign.backplate", "sign.mount"),
                     "#mode": ("screen.mode", "screen.scroll", "screen.ticker"),
                     # the light of any other prop: a rest of it without its colour would be none ("#light": the one of a built prop)
                     "#lamp": tuple("light." + key for key in (*light_spec.FIELD_KEYS, "lamps", "points"))},
    "world_light": {"#position": ("x", "z", "height_m")},
    "terrain_area": {"#shape": ("polygon", "meta.stroke")},
    # what decides the base body, with the pictures it is made from; and whose body it is
    "character": {"#look": ("character_appearance", "face_appearance", "height", "gender", "species", "breed", "body_shape", "profile_image",
                            "full_body_reference", "#files"),
                  "#links": ("linked_to", "shared_soul_sections")},
}

#: Kind -> how many levels of nested objects are taken apart; every other kind down to the last. A slot of a body, a section of the soul or
#: the fit of one garment is one value.
LEVELS: Dict[str, int] = {"character": 2}

#: Kind -> fields the base alone decides: no deviation of the variant counts, and none is ever a conflict.
OF_THE_BASE: Dict[str, Tuple[str, ...]] = {"character": ("age",)}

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
    "place": ("pictures_aside",),       # the variant's own note (core.variant_pictures)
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

def _in_light(fields: Dict[str, Any]) -> Dict[str, Any]:
    return {f"light.{name}": value for name, value in fields.items()}


#: A place marker that seats several, and an NPC slot.
_MARKER = {"capacity": 1, "spacing_m": 0.6, "slot_axis": 90}
_NPC_SLOT = {"count_min": 1, "count_max": 1, "radius_m": 0}

#: Kind -> field -> the value a missing key stands for, as the readers and sanitizers of the record have it.
#: scripts/smoke_variant_saved_unchanged.py saves every kind and finds what is missing here.
DEFAULTS: Dict[str, Dict[str, Any]] = {
    "place": {"yaw_deg": 0, "swim_allowed": False},
    "npc_slot": _NPC_SLOT,
    "room": {"swim_allowed": False, "layout.level": 0, "layout.rotation": 0, "ambience.daylight": 1},
    "placement": {"yaw": 0, "offset_y": 0, "cut_side": "back"},
    "marker": _MARKER,
    "room_light": {"height_m": light_spec.HEIGHT_DEFAULT_M, **light_spec.field_defaults(light_spec.GLOW_DEFAULT_FREE)},
    "world_light": _in_light(light_spec.field_defaults(light_spec.GLOW_DEFAULT_FREE)),
    "world_prop": {"yaw_deg": 0, "offset_y": 0},
    "room_item": {"hidden": False},
    "item": {"meta.rarity": "common", "meta.world_placeable": False},
    "pose": {"doc.yaw_offset": 0, "doc.root_drop": 0, "doc.needs_place": True},
    "stat_override": {"data.per_hour": 0, "data.pull": 0, "data.rates": [], "data.thresholds": []},
    "prop_variant": {"active": True, **_in_light({**light_spec.field_defaults(light_spec.GLOW_DEFAULT_PROP), "points": [list(light_spec.POINT_DEFAULT)]})},
}

#: Kind -> field that is one value -> the same for the objects in it; a list names the keys of each of its entries.
INNER_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "place": {"map3d.boundary_openings": [{"type": "passage"}], "map3d.hull_openings": [{"sill_m": 0, "level": 0}]},
    "room": {"layout.openings": [{"sill_m": 0}]},
    "terrain_area": {"meta.stroke": {"along": [{"spacing_m": 20, "offset_m": 0}]}, "meta.scatter": [{"density_per_100m2": 0}], "meta.npc_slots": [_NPC_SLOT]},
    "prop_variant": {"markers": [_MARKER]},
    "stat_override": {"data.rates": [{"condition": "", "per_hour": 0, "label": ""}], "data.thresholds": [{"label": "", "text": ""}]},
}

#: Kind -> fields that are no unit: marks of play, time stamps, what follows from other fields. "#created_at" and
#: "#updated_at" are the columns of a place, whose record is its ``meta``. A place without a boundary keeps ``plan_width_m`` as a
#: unit: nothing else says how wide it is.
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

PRESENT, ORDER, UNNAMED = "", ".#order", ".#unnamed"
FILES, IMAGE = "#files", "#image"
#: Fields of a prop or place for a file, a chosen model or a gallery section that none of its parts claims.
LOOSE_FILE, _LOOSE_CHOICE, _LOOSE_SECTION = "#files.", "#selected.", "#gallery."

PARENTS = {**{child: parent for parent, lists in ID_LISTS.items() for child, _ in lists.values()},
            "gallery_image": "place", "place_model": "place"}
_TABLE_OF = {record.kind: table for table, record in RECORDS.items()}
#: Kinds whose object id has more than one part.
_COMPOSITE = {*PARENTS, *(record.kind for record in RECORDS.values() if len(record.keys) > 1)}
#: Kinds that are a place or lie in one.
IN_A_PLACE = {"place", *(kind for kind in PARENTS if kind != "prop_variant")}
_BUILDING = "building"
#: What the entry of a file in a unit says beyond size and hash.
_BESIDE_THE_FILE = ("path", "content", "variants", "source_created", "made")
#: How the sidecar of a model names its source when the server built it from a description (props._publish_built_tiers).
_BUILT_HERE = "_build"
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
    parent = PARENTS.get(kind)
    if parent is None:
        return None
    parts = parts_of(kind, ident)
    if kind == "place_model" and parts[-1] != _BUILDING:
        return "room", ident
    return parent, object_id(*parts[:-1])


def lies_in(one: Object, outer: Object) -> bool:
    """Whether ``one`` is that object or lies in it."""
    here: Optional[Object] = one
    while here is not None and here != outer:
        here = parent_of(*here)
    return here is not None


def _key(name: Any) -> str:
    return str(name).replace("~", "~0").replace(".", "~1").replace("#", "~2") or "~3"


def path_names(path: str) -> List[str]:
    return ["" if p == "~3" else p.replace("~2", "#").replace("~1", ".").replace("~0", "~") for p in path.split(".")]


def _get(record: Any, path: str) -> Any:
    for name in path_names(path):
        if not isinstance(record, dict) or name not in record:
            return _MISSING
        record = record[name]
    return record


def _take(record: Dict[str, Any], path: str) -> Any:
    """Remove and return the value at a path; a parent that is empty without it goes too."""
    first, _, rest = path.partition(".")
    name = path_names(first)[0]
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
    *parents, last = path_names(path)
    for name in parents:
        if not isinstance(record.get(name), dict):
            record[name] = {}
        record = record[name]
    if value == {} and isinstance(record.get(last), dict):
        return      # an empty object beside its own keys
    record[last] = deepcopy(value)


def _leaves(value: Any, path: str, levels: int = -1) -> Iterator[Tuple[str, Any]]:
    if isinstance(value, dict) and value and levels:
        for name, inner in value.items():
            yield from _leaves(inner, f"{path}.{_key(name)}" if path else _key(name), levels - 1)
    elif path:
        yield path, value


def _bare(value: Any, defaults: Any) -> Any:
    """The value without what ``defaults`` (:data:`INNER_DEFAULTS`) says a missing key stands for."""
    if isinstance(value, list) and isinstance(defaults, list):
        return [_bare(one, defaults[0]) for one in value]
    if not isinstance(value, dict) or not isinstance(defaults, dict):
        return value
    said = {name: _bare(inner, defaults.get(name)) for name, inner in value.items()}
    return {name: inner for name, inner in said.items() if inner not in (None, "", [], {}) and (name not in defaults or inner != defaults[name])}


def _plain(kind: str, field: str, value: Any) -> Any:
    """The value for a comparison, None when it says no more than a missing key."""
    if kind in ("config", "world_setup", "settings"):
        return None if value == {} else value
    if field.startswith("#") and isinstance(value, dict):
        members = {name: _plain(kind, name, inner) for name, inner in value.items()}
        return {name: inner for name, inner in members.items() if inner is not None} or None
    inner = INNER_DEFAULTS.get(kind, {}).get(field)
    if inner is not None:
        value = _bare(value, inner)
    return None if value in ("", [], {}) or value == DEFAULTS.get(kind, {}).get(field, _MISSING) else value


def _same_file(a: Any, b: Any) -> bool:
    if not isinstance(a, dict) or not isinstance(b, dict):
        return a == b
    if "content" in a and "content" in b:
        return _neutral(a) == _neutral(b)
    return a.get("sha256") == b.get("sha256")


def _neutral(entry: Dict[str, Any]) -> Dict[str, Any]:
    """The content of a sidecar without the fingerprint of a hull, and with the variants' uids instead of their stems."""
    content = dict(entry["content"])
    if isinstance(content.get("hull"), dict):
        content["hull"] = {k: v for k, v in content["hull"].items() if k != "fingerprint"}
    uids = entry.get("variants") or {}
    content = _with_names(content, lambda name, stem: f"{uids[stem]}/{_renamed(name, stem, 'model')}" if stem in uids else name)
    if "source_created" in entry:
        content["copied_from"]["signature"] = [entry["source_created"]]
    return content


def _by_what_they_show(files: Mapping[str, Any], selected: Any) -> Tuple[Dict[str, Any], Any, List[str]]:
    """(the other files, the chosen models, the models the server built) with what a built model shows in the place of its name: each build gives
    its files new names."""
    left, shown = dict(files), {}
    for sidecar, entry in files.items():
        model = sidecar.removesuffix(".json") + ".glb"
        if isinstance(entry, dict) and entry.get("made") and model in files:
            shown[model] = json.dumps([entry["made"], files[model].get("sha256")], sort_keys=True)
            del left[sidecar], left[model]
    chosen = {tier: shown.get(name, name) for tier, name in selected.items()} if isinstance(selected, dict) else selected
    return left, chosen or None, sorted(shown.values())


def _same_models(one: Mapping[str, Any], chosen: Any, two: Mapping[str, Any], chosen_there: Any) -> bool:
    return one.keys() == two.keys() and all(_same_file(one[name], two[name]) for name in one) and (chosen or None) == (chosen_there or None)


def _same_files(a: Any, b: Any) -> bool:
    one, two = ({name: entry for name, entry in ((side or {}).get("files") or {}).items() if not name.endswith(FOLLOWS_GLB)}
                for side in (a, b))
    selected = [(side or {}).get("selected") for side in (a, b)]
    built = [dict((side or {}).get("built") or {}) for side in (a, b)]
    for name in ("dims", "light"):      # a size or light somebody set is a field of its own, and says nothing about the model
        if a and b and (name in built[0]) != (name in built[1]):
            for side in built:
                side.pop(name, None)
    if built[0] != built[1]:
        return False
    if _same_models(one, selected[0], two, selected[1]):
        return True
    one, chosen, shown = _by_what_they_show(one, selected[0])
    two, chosen_there, shown_there = _by_what_they_show(two, selected[1])
    return bool(shown) and shown == shown_there and _same_models(one, chosen, two, chosen_there)


def same(unit: Unit, a: Any, b: Any) -> bool:
    """Whether two values of a unit mean the same (module docstring). None stands for a missing unit."""
    kind, _, field = unit
    if field in NOT_COMPARED.get(kind, ()):
        return True
    if field.endswith(ORDER):
        one, two = a or [], b or []
        return [i for i in one if i in two] == [i for i in two if i in one]
    if field == FILES:
        return _same_files(a, b)
    if field.startswith(LOOSE_FILE):
        a, b = (None if side is None or "empty" in side else side for side in (a, b))     # a document that says nothing
        return field.endswith(tuple(_key(suffix) for suffix in FOLLOWS_GLB)) or _same_file(a, b)
    if field == IMAGE:
        a, b = a or {}, b or {}
        return _same_file(a.get("file"), b.get("file")) and all((a.get(k) or None) == (b.get(k) or None) for k in ("prompt", "meta"))
    return _plain(kind, field, a) == _plain(kind, field, b)


# --- which variant a position means ------------------------------------------------------------------------------------

_SIDECAR = re.compile(r"^props/([^/]+)/sidecar\.json$")
_VARIANT_FILE = re.compile(r"^(model|source)(-v\d+)?(?=[._])(.+)$")
#: A text that is such a file name as a whole.
_VARIANT_NAME = re.compile(r"^(model|source)(-v\d+)?(?=[._])[\w.-]*\.\w+$")
_MESH = re.compile(r"^props/([^/]+)/(model(?:-v\d+)?)(?:_\d+)?\.glb$")
MODEL_URL = re.compile(r"^/assets/props/([^/?#]+)/model$")
_NO_MODEL = "__none__"


def _identified(documents: Mapping[str, Any]) -> Dict[str, Any]:
    """The documents with a uid on every prop variant, the way props reads a sidecar that has none."""
    from app.core import props
    out = dict(documents)
    for path, sidecar in documents.items():
        found = _SIDECAR.match(path)
        if not found or not isinstance(sidecar, dict):
            continue
        prop, listed = found.group(1), sidecar.get("model_variants")
        if not listed:
            listed = props._variant_list({}, prop)
        elif isinstance(listed, list):
            listed = list(listed)
            uids: Set[str] = set()
            stems: Set[str] = set()
            for index, entry in enumerate(listed):
                stem = entry.get("stem") if isinstance(entry, dict) else None
                if isinstance(stem, str) and stem and stem not in stems:
                    stems.add(stem)
                    listed[index] = {**entry, "uid": props.variant_uid(prop, stem, entry.get("uid"), uids)}
        out[path] = {**sidecar, "model_variants": listed}
    return out


class _Shown:
    """The variants a position counts, per prop: active ones with a mesh, in order (props.active_variant_tiers)."""

    def __init__(self, documents: Mapping[str, Any], files: Iterable[str]):
        self.documents = documents
        self.meshes = {found.groups() for found in map(_MESH.match, files) if found}
        self.known: Dict[str, List[str]] = {}

    def of(self, prop: Any) -> List[str]:
        if prop not in self.known:
            self.known[prop] = self._active(prop)
        return self.known[prop]

    def _active(self, prop: Any) -> List[str]:
        sidecar = self.documents.get(f"props/{prop}/sidecar.json")
        listed = sidecar.get("model_variants") if isinstance(sidecar, dict) else None
        entries = [e for e in listed if isinstance(e, dict) and e.get("uid")] if isinstance(listed, list) else []
        if any(e.get("seasons") for e in entries):
            return []
        from app.core.props import variant_max
        chosen = self.documents.get(f"props/{prop}/selection.json")
        declined = {stem for stem, tiers in (chosen.items() if isinstance(chosen, dict) else ())
                    if isinstance(tiers, dict) and tiers.get("full") == _NO_MODEL}
        active = [e for e in entries if e.get("active", True)] or entries[:1]
        return [e["uid"] for e in active[:variant_max()] if (prop, e.get("stem")) in self.meshes and e.get("stem") not in declined]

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


def showing(kind: str, field: str, value: Any) -> Iterator[Tuple[Any, Dict[str, Any]]]:
    """``(prop id, entry)`` of everything INSIDE a unit's value that shows a prop by the position of its variant."""
    if (kind, field) in (("world_prop", "building.signs"), ("place", "map3d.facade_signs" + UNNAMED), ("room", "layout.props" + UNNAMED)):
        yield from ((entry.get("prop_id"), entry) for entry in _entries(value))
    elif (kind, field) == ("place", "rooms" + UNNAMED):
        for room in _entries(value):
            layout = room.get("layout")
            yield from ((entry.get("prop_id"), entry) for entry in _entries(layout.get("props") if isinstance(layout, dict) else None))
    elif kind == "terrain_area" and field in ("meta.scatter", "#shape"):
        if field == "#shape":
            stroke = value.get("meta.stroke")
            value = stroke.get("along") if isinstance(stroke, dict) else None
        for entry in _entries(value):
            found = MODEL_URL.match(str(entry.get("model") or ""))
            if found:
                yield found.group(1), entry


def _translate(units: Units, change: Callable[[Unit, Any, Any], Any]) -> None:
    """Say every pick of a variant the other way, in place: ``change(unit, prop id, variant)``; None means there is none any more."""
    for unit, value in list(units.items()):
        kind, ident, field = unit
        if field == "variant" and kind in ("placement", "facade_sign", "world_prop"):
            if value is not None:
                units[unit] = change(unit, units.get((kind, ident, "prop_id")), value)
                if units[unit] is None and kind != "world_prop":        # there it is a column
                    del units[unit]
        elif any(entry.get("variant") is not None for _, entry in showing(kind, field, value)):
            units[unit] = deepcopy(value)
            for prop, entry in showing(kind, field, units[unit]):
                if entry.get("variant") is not None:
                    entry["variant"] = change(unit, prop, entry["variant"])
                    if entry["variant"] is None:
                        del entry["variant"]


#: The description of a prop variant that nobody wrote: it follows from the sign, screen, … and is made anew from the joined one.
AUTOMATIC = ["automatic"]


def _automatic_description(entry: Mapping[str, Any]) -> Optional[str]:
    """What the builders of signs, screens, holograms and effects call this variant; None when it is none of them."""
    try:
        if entry.get("sign"):
            from app.core.sign_props import automatic_description
            return automatic_description(entry["sign"])
        from app.core import motion_props
        return next((motion_props.describe(kind, entry[kind]) for kind in motion_props.KINDS if entry.get(kind)), None)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):       # a spec that is not whole
        return None


#: "#light" when somebody switched the light of a sign, screen, … off.
NO_LIGHT = "none"
DIMS = ("width_m", "depth_m", "height_m")
#: props.MODEL_FACTS_KEY: what was computed with a model whose spec says something newer by now.
_FACTS = "model_facts"


def _computed(entry: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """``{dims, light}`` as the builder made them from the spec of this variant; None when it is no built one. ``dims`` None: only a library
    model knows them. Both None: a spec that cannot be built."""
    kind = next((k for k in ("sign", "screen", "hologram", "effect") if entry.get(k)), None)
    if kind is None:
        return None
    colors = (entry.get("motion") or {}).get("colors") if isinstance(entry.get("motion"), dict) else None
    try:
        return deepcopy(_compute(kind, json.dumps(entry[kind], sort_keys=True), colors[0] if colors else ""))
    except Exception as e:  # noqa: BLE001 — a spec of another version or by hand: its values are fields like any other
        logger.debug("variant units: a %s that cannot be built: %s", kind, e)
        return {"dims": None, "light": None}


@lru_cache(maxsize=512)
def _compute(kind: str, spec_json: str, color: str) -> Dict[str, Any]:
    from app.core import effect_mesh, motion_mesh, sign_mesh, sign_props
    spec = json.loads(spec_json)
    if kind == "sign":
        made = sign_mesh.build(spec)
    elif kind == "effect":
        made = effect_mesh.build(spec)
    elif kind == "hologram":
        library = "prop_id" in spec["source"]       # its light needs no model
        made = motion_mesh.build_hologram({**spec, "source": {"glyph": "bowl"}} if library else spec, {})
        if library:
            made["dims"] = None
    else:       # the pictures lie in the world; they give the light its colour, and "motion" remembers that
        from PIL import Image
        made = motion_mesh.build_screen(spec, [Image.new("RGB", (1, 1))] * len(spec["frames"]))
        made["light"]["color"] = color
    return {"dims": made["dims"], "light": sign_props.final_light(spec, made["light"])}


def _take_built(record: Dict[str, Any]) -> Dict[str, Any]:
    """Take out of a variant's record what was computed with its model."""
    facts = record.pop(_FACTS, None) or {}
    computed = _computed(record)
    if computed is None:
        return {}
    built: Dict[str, Any] = {}
    if "motion" in record:
        built["motion"] = record.pop("motion")
    dims = {name: record[name] for name in DIMS if name in record}
    if dims and (dims in (computed["dims"], facts.get("dims")) or computed["dims"] is None and "source" in (record.get("hologram") or {})):
        built["dims"] = {name: record.pop(name) for name in dims}
    light, automatic = record.pop("light", None), facts["light"] if "light" in facts else computed["light"]
    if light and light in (automatic, computed["light"]):
        built["light"] = light
    elif light or automatic:
        record["#light"] = light or NO_LIGHT
    return built


def _put_built(record: Dict[str, Any], built: Mapping[str, Any], light: Any) -> None:
    """The other way round. What somebody set is there already and stays."""
    if "motion" in built:
        record["motion"] = deepcopy(built["motion"])
    for name, value in (built.get("dims") or {}).items():
        record.setdefault(name, value)
    chosen = light if light is not None else built.get("light")
    if chosen and chosen != NO_LIGHT:
        record["light"] = deepcopy(chosen)
    computed = _computed(record)
    if computed and built:      # split() would take these for somebody's
        facts = {"dims": built["dims"]} if built.get("dims") else {}
        if light is None:
            facts["light"] = built.get("light")
        if any(value != computed[name] for name, value in facts.items()) and (computed["dims"] or "light" in facts and facts["light"] != computed["light"]):
            record[_FACTS] = deepcopy(facts)


# --- a record into units -----------------------------------------------------------------------------------------------

def _own_id(kind: str, key: str, entry: Any) -> str:
    """The id of a list entry, "" when it has none that can be used."""
    if not isinstance(entry, dict):
        return ""
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        return ""
    return value.strip().lower() if kind == "npc_slot" else value


def _split_object(units: Units, kind: str, parts: Tuple[str, ...], record: Dict[str, Any]) -> None:
    """Write the units of a record and of what lies in it; uses the record up."""
    ident = object_id(*parts)
    units[(kind, ident, PRESENT)] = True
    if kind == "prop_variant" and record.get("description") and record["description"] == _automatic_description(record):
        record["description"] = AUTOMATIC
    if kind == "prop_variant":
        built = _take_built(record)
        if "#light" in record:
            units[(kind, ident, "#light")] = record.pop("#light")
        if built:
            units[(kind, ident, FILES)] = {"files": {}, "built": built}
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
            # the spelling of a role is not in the id
            _split_object(units, child, (*parts, own), {k: v for k, v in entry.items() if k != key or child == "npc_slot"})
        if len(order) > 1 and child != "room_item":
            units[(kind, ident, path + ORDER)] = order
        if unnamed:
            units[(kind, ident, path + UNNAMED)] = unnamed
    for name, members in GROUPS.get(kind, {}).items():
        found = {path: value for path in members if (value := _take(record, path)) is not _MISSING}
        if found:
            units[(kind, ident, name)] = found
    for path in WHOLE.get(kind, ()):
        value = _take(record, path)
        if value is not _MISSING:
            units[(kind, ident, path)] = value
    for path, value in _leaves(record, "", LEVELS.get(kind, -1)):
        units[(kind, ident, path)] = value


def regrouped(units: Units) -> Units:
    """What has to change in units that were stored before some of their fields became one value (:data:`GROUPS`); None: this unit goes."""
    out: Units = {}
    for kind, groups in GROUPS.items():
        member_of = {field: name for name, fields in groups.items() for field in fields}
        for (one, ident, field), value in units.items():
            if one == kind and field in member_of:
                group = (kind, ident, member_of[field])
                out.setdefault(group, dict(units.get(group) or {})).setdefault(field, value)
                out[(kind, ident, field)] = None
    return out


def split_character(name: str, profile: Mapping[str, Any], soul: Mapping[str, str], look: Mapping[str, Dict[str, Any]]) -> Units:
    """The units of a character: ``profile`` the keys of it that follow the base (world_partition), ``soul`` the text of each section, ``look`` its
    files of that group by their path below the character's folder."""
    units: Units = {}
    record = deepcopy({**profile, **({"soul": dict(soul)} if soul else {}), **({FILES: dict(look)} if look else {})})
    _split_object(units, "character", (name,), record)
    return units


def join_character(profile: Mapping[str, Any], given: Mapping[str, Any], gone: Iterable[str] = ()) -> Dict[str, Any]:
    """The other way round, into the profile that is stored: ``given`` (field -> value) is set, ``gone`` is taken out, every other key stays as it is.
    The soul and the files are in no profile and are left out."""
    out = deepcopy(dict(profile))
    groups = GROUPS["character"]
    fields = {field: value for field, value in given.items() if field != PRESENT and not field.startswith("soul.")}
    for field in (*(f for f in gone if f != PRESENT and not f.startswith("soul.")), *(f for f in fields if f in groups)):
        for path in groups.get(field, (field,)):
            if path != FILES:
                _take(out, path)
    for field, value in sorted(fields.items(), key=lambda one: one[0].count(".")):
        for path, inner in value.items() if field in groups else ((field, value),):
            if path != FILES and (path != "linked_to" or inner):
                _set(out, path, inner)
    return out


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


def _split_rows(units: Units, tables: Mapping[str, List[Row]]) -> None:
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


def _variant_entry(path: str, prop: str, files: Mapping[str, Dict[str, Any]], documents: Mapping[str, Any],
                   stems: Mapping[Tuple[str, str], str]) -> Dict[str, Any]:
    """What a unit says of a file of a prop variant: where it lies, and for a sidecar that names files of variants
    (``source_file``, ``copied_from``) its content, whose stems these are, and when the source of a copy was made, as long as the
    signature the copy remembers is that source's. ``made``: what the sidecar of a model the server built says of it, but for the time."""
    out = {**files[path], "path": path}
    sidecar = documents.get(path)
    if not isinstance(sidecar, dict):
        return out
    if str(sidecar.get("source") or "").endswith(_BUILT_HERE):
        out["made"] = {key: value for key, value in sidecar.items() if key not in _STAMPS}
    named: Dict[str, str] = {}

    def note(name: str, stem: str) -> str:
        if (prop, stem) in stems:
            named[stem] = stems[prop, stem]
        return name

    _with_names(sidecar, note)
    if named:
        out.update(content=sidecar, variants=named)
        copied = sidecar.get("copied_from")
        if isinstance(copied, dict) and isinstance(copied.get("file"), str):
            source = documents.get(f"props/{prop}/{copied['file'].rsplit('.', 1)[0]}.json")
            created = str(source.get("created_at", "")) if isinstance(source, dict) else ""
            if copied.get("signature") == _signature(copied["file"], created):
                out["source_created"] = created
    return out


def _signature(name: str, created: str) -> str:
    """model_store.ModelGallery.signature of the full tier."""
    return hashlib.md5(f"full:{name}:{created}".encode()).hexdigest()[:12]


def _with_names(value: Any, change: Callable[[str, str], str]) -> Any:
    """A copy of a document with ``change(file name, stem)`` in the place of every name of a variant's file."""
    if isinstance(value, dict):
        return {key: _with_names(inner, change) for key, inner in value.items()}
    if isinstance(value, list):
        return [_with_names(inner, change) for inner in value]
    found = _VARIANT_NAME.match(value) if isinstance(value, str) else None
    return change(value, "model" + (found.group(2) or "")) if found else value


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
        units.setdefault((kind, ident, PRESENT), True)
    units.setdefault((kind, ident, FILES), {"files": {}})["files"][name] = entry


def _split_files(units: Units, documents: Mapping[str, Any], files: Mapping[str, Dict[str, Any]]) -> None:
    rooms: Dict[str, List[str]] = {}
    for kind, ident, field in list(units):
        if kind == "room" and field == PRESENT:
            place, room = parts_of(kind, ident)
            rooms.setdefault(place, []).append(room)
    stems = {(parts[0], stem): parts[1] for (kind, ident, field), stem in units.items()
             if kind == "prop_variant" and field == "stem" and (parts := parts_of(kind, ident))}
    for path in files:
        shared = is_shared_document(path)
        if shared and isinstance(documents.get(path), dict):
            continue
        folder, _, rest = path.partition("/")
        owner, _, name = rest.partition("/")
        entry = _entry(path, files, documents)
        if folder == "ui":
            _add_file(units, "ui_file", rest.split(".")[0], path, entry)
        elif not name:
            _add_file(units, "file", path, path, entry)
        elif shared:        # unread, or not the object it should be: a file like any other
            units[("prop" if folder == "props" else "place", owner, LOOSE_FILE + _key(path))] = entry
        elif folder == "world_gallery":
            ident = object_id(owner, name)
            units[("gallery_image", ident, PRESENT)] = True
            units[("gallery_image", ident, IMAGE)] = {"file": entry}
        elif folder == "door_models":
            _add_file(units, "door_model", owner, path, entry)
        elif folder in ("items", "footwear", "jewellery"):
            _add_file(units, "item", owner, path, entry, present=False)
        elif folder == "props":
            found = _VARIANT_FILE.match(name) if "/" not in name else None
            uid = stems.get((owner, "model" + (found.group(2) or ""))) if found else None
            if uid:
                _add_file(units, "prop_variant", object_id(owner, uid), found.group(1) + found.group(3),
                          _variant_entry(path, owner, files, documents, stems))
            else:
                units[("prop", owner, LOOSE_FILE + _key(path))] = entry
        elif folder == "locations":
            model = name.removeprefix("model3d/")
            subject = _model_owner(model, rooms.get(owner, ())) if model != name and "/" not in model else ""
            if subject:
                _add_file(units, "place_model", object_id(owner, subject), path, entry)
            else:
                units[("place", owner, LOOSE_FILE + _key(path))] = entry
        else:
            _add_file(units, "file", path, path, entry)
    for path, document in documents.items():
        if not is_shared_document(path) or _SIDECAR.match(path) or not isinstance(document, dict):
            continue
        said: Units = {}
        _split_shared(said, path, document, stems)
        for unit, value in said.items():
            merge = unit in units and isinstance(value, dict)
            units[unit] = {**units[unit], **{k: v for k, v in value.items() if k != "files"}} if merge else value
        if path in files and all(kind == "gallery_image" and (kind, ident, PRESENT) not in units for kind, ident, _ in said):
            folder, owner = path.split("/")[:2]
            units[("prop" if folder == "props" else "place", owner, LOOSE_FILE + _key(path))] = {**files[path], "empty": document}
    _box_with_model(units)


def _box_with_model(units: Units) -> None:
    """The box of a prop is measured on its first variant: it goes with that one's files."""
    for kind, ident, field in [unit for unit in units if unit[0] == "prop" and unit[2] == "bbox"]:
        first = next(iter(units.get((kind, ident, "model_variants" + ORDER)) or ()), None)
        files = ("prop_variant", object_id(ident, first), FILES) if first else next(
            (unit for unit in units if unit[0] == "prop_variant" and unit[2] == FILES and parts_of(*unit[:2])[0] == ident), None)
        if files in units and units[files]["files"]:
            units[files] = {**units[files], "bbox": units.pop((kind, ident, field))}


def _split_shared(units: Units, path: str, document: Dict[str, Any], stems: Mapping[Tuple[str, str], str]) -> None:
    """The entries of selection.json, prompts.json and gallery_meta.json go to the object they are about."""
    folder, owner, *_, name = path.split("/")
    if name == _SELECTION:
        for stem, chosen in document.items():
            subject = stem if stem == _BUILDING else stem.removeprefix("room_") if stem.startswith("room_") else ""
            if folder == "props" and (owner, stem) in stems:
                neutral = {tier: _renamed(file, stem, "model") for tier, file in chosen.items()} if isinstance(chosen, dict) else chosen
                key = ("prop_variant", object_id(owner, stems[owner, stem]))
                units.setdefault((*key, FILES), {"files": {}})["selected"] = neutral
            elif folder == "locations" and subject:
                key = ("place_model", object_id(owner, subject))
                units.setdefault((*key, PRESENT), True)
                units.setdefault((*key, FILES), {"files": {}})["selected"] = deepcopy(chosen)
            else:
                units[("prop" if folder == "props" else "place", owner, _LOOSE_CHOICE + _key(stem))] = deepcopy(chosen)
    elif name == _PROMPTS:
        for image, prompt in document.items():
            units.setdefault(("gallery_image", object_id(owner, image), IMAGE), {})["prompt"] = prompt
    elif name == _GALLERY_META:
        for section, content in document.items():
            if isinstance(content, dict):
                for image, value in content.items():
                    unit = units.setdefault(("gallery_image", object_id(owner, image), IMAGE), {})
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
    documents = _identified(state.documents)
    shown = _Shown(documents, state.files)
    _split_rows(units, state.rows)
    _translate(units, lambda unit, prop, variant: shown.to_uid(prop, variant))
    for path, sidecar in documents.items():
        found = _SIDECAR.match(path)
        if found and isinstance(sidecar, dict):
            _split_object(units, "prop", (found.group(1),), deepcopy(sidecar))
    _split_files(units, documents, state.files)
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
    made |= {(kind, ident) for kind, ident, field in units if field == IMAGE and (kind, ident, PRESENT) not in units}
    out: Units = {}
    for (kind, ident, field), value in units.items():
        measured = field != "map3d.plan_width_m" or (units.get((kind, ident, "#plan")) or {}).get("map3d.boundary")
        if field in NOT_UNITS.get(kind, ()) and measured or _within(made, kind, ident):
            continue
        if field.endswith(UNNAMED):
            value = _built_entries(ID_LISTS[kind][field.removesuffix(UNNAMED)][0], value)
            if not value:
                continue
        if kind == "room_item" and ident in left and field in ("quantity", "anchors"):
            value = left[ident] if field == "quantity" else value[:left[ident]] if isinstance(value, list) else value
        if field.endswith(ORDER):
            child = ID_LISTS[kind][field.removesuffix(ORDER)][0]
            value = [i for i in value if (child, object_id(*parts_of(kind, ident), i)) not in made]
            if len(value) < 2:
                continue
        out[(kind, ident, field)] = value
    return out


def _built_entries(kind: str, entries: List[Any]) -> List[Any]:
    """Entries without a usable id, without what play made and marked."""
    out = []
    for entry in deepcopy(entries):
        if not isinstance(entry, dict):
            out.append(entry)
            continue
        if entry.get(ORIGIN_KEY) == PLAY_ORIGIN and ORIGIN_KEY in NOT_UNITS.get(kind, ()):
            continue
        count = int(entry.get(UNITS_KEY) or 0) if kind == "room_item" else 0
        for field in NOT_UNITS.get(kind, ()):
            entry.pop(field, None)
        if count > 0:
            entry["quantity"] = _quantity(entry) - count
            if entry["quantity"] <= 0:
                continue
            if isinstance(entry.get("anchors"), list):
                entry["anchors"] = entry["anchors"][:entry["quantity"]]
        if kind == "room":
            layout = entry.get("layout")
            for holder, key, child in ((layout, "props", "placement"), (entry, "items", "room_item")):
                if isinstance(holder, dict) and isinstance(holder.get(key), list):
                    holder[key] = _built_entries(child, holder[key])
        out.append(entry)
    return out


def _quantity(entry: Mapping[str, Any]) -> int:
    return int(entry.get("quantity", 1) or 1)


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
    :func:`is_shared_document` names (one that is missing, or is no object, is compared as a file); the sidecars of place models,
    without which a new hull fingerprint alone is a difference; and those of prop models, without which a file that gets another
    name keeps its old one in them."""
    return _built(_split_all(Joined(dict(tables), dict(config), dict(world_setup), walk_bounds, dict(settings),
                                    dict(documents), dict(files))))


def automatic_text(units: Units, one: Object) -> str:
    """The description a sign, screen, … gives itself in this state."""
    return _automatic_description(_Merge({unit: value for unit, value in units.items() if unit[:2] == one}, {}).record(*one)) or ""


#: What a prop variant has either as it was built, with its model, or as somebody set it -> the fields it is set in.
BY_HAND = {"dims": DIMS, "light": ("#light",)}


def has_whole(units: Units, one: Object, what: str) -> bool:
    """Whether this state says all of a prop variant's size (``what`` "dims") or its light, whoever it is from."""
    built = _built_with(units, one).get(what) or {}
    return all(units.get((*one, field)) is not None or (field in built if what == "dims" else built) for field in BY_HAND[what])


def _built_with(units: Units, one: Object) -> Dict[str, Any]:
    return (units.get((*one, FILES)) or {}).get("built") or {}


def completed(units: Units, one: Object, *sides: Units, described: Units) -> Any:
    """The ``#files`` of a prop variant in ``units``, with the size and the light it has as built when it has none set by hand any more: those one of the
    ``sides`` has for the same model, else what the description gives that this model was made from, which is the one in ``described``. Nothing for what the
    first side does not have either."""
    files, computed = units.get((*one, FILES)), None
    for what in BY_HAND:
        if has_whole(units, one, what) or not has_whole(sides[0], one, what):
            continue
        said = next((built[what] for side in sides if (built := _built_with(side, one)).get(what) and same((*one, FILES), files, side.get((*one, FILES)))), None)
        if not said:
            if computed is None:
                record = _Merge({unit: value for unit, value in described.items() if unit[:2] == one}, {}).record(*one)
                computed = _computed({**record, **{"motion": motion for motion in [_built_with(units, one).get("motion")] if motion}}) or {}
            said = computed.get(what) or _built_with(sides[0], one).get(what)
        if said:
            files = {"files": {}, **(files or {}), "built": {**((files or {}).get("built") or {}), what: deepcopy(said)}}
    return files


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
                above = object_id(*parts_of(kind, ident)[:-1]) if kind in PARENTS else None
                self.inside.setdefault((kind, above), []).append(ident)

    def exists(self, kind: str, ident: str) -> bool:
        return PRESENT in self.fields.get((kind, ident), {})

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
            entries += deepcopy(fields.get(path + UNNAMED) or [])
            if entries:
                _set(out, path, entries)
        return out

    def _entry(self, child: str, key: str, ident: str) -> Dict[str, Any]:
        record = self.record(child, ident)
        if child == "prop_variant":
            if record.get("description") == AUTOMATIC:
                record["description"] = _automatic_description(record) or ""
            fields = self.fields[(child, ident)]
            _put_built(record, (fields.get(FILES) or {}).get("built") or {}, fields.get("#light"))
        return record if child == "npc_slot" else {key: parts_of(child, ident)[-1], **record}

    def _in_order(self, kind: str, ident: str, path: str, child: str) -> List[str]:
        """The entries of a list: in the order the units say; one they do not mention behind its neighbour in the stored
        list, a new one at the end."""
        own = {parts_of(child, one)[-1]: one for one in self.inside.get((child, ident), ())}
        said = self.fields[(kind, ident)].get(path + ORDER)
        stored = self.before.get((kind, ident, path + ORDER)) or []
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
    standing = {(kind, ident) for kind, ident, field in units if field == PRESENT}
    standing |= {(kind, ident) for kind, ident, field in before if field == PRESENT and (kind, ident) not in had}

    def stands(kind: str, ident: str) -> bool:
        above = parent_of(kind, ident)
        return above is None or above in standing and stands(*above)

    return {unit: value for unit, value in before.items() if unit not in known and unit not in units
            and (unit[:2] in objects or unit[:2] not in had) and stands(*unit[:2])}


def _keep_stored(merged: Units, units: Units, before: Units, known: Units) -> None:
    """Put back, in place, what the units leave out of the stored values because it is play's. A value that did not change stays
    as it is stored; one that did keeps the doors into rooms play made, what stands on props play placed, and the background
    pictures of those rooms, as long as these are still there."""
    def plays(kind: str, *parts: str) -> bool:
        unit = (kind, object_id(*parts), PRESENT)
        return unit in merged and unit not in known

    for unit, value in units.items():
        kind, ident, field = unit
        if unit not in before or unit not in known or field.endswith(ORDER):       # an order is completed in the list
            continue
        stored = before[unit]
        if same(unit, value, known[unit]):
            merged[unit] = stored
            if field == FILES and not (value.get("built") or {}).keys() <= (stored.get("built") or {}).keys():      # completed(): the size or light by hand went
                merged[unit] = {**stored, "built": {**value["built"], **(stored.get("built") or {})}}
        elif (kind, field) == ("room", "#plan"):
            openings = deepcopy(value.get("layout.openings") or [])
            mine = stored.get("layout.openings")
            for opening in mine if isinstance(mine, list) else ():
                if not isinstance(opening, dict) or not plays("room", parts_of(kind, ident)[0], str(opening.get("to") or "")):
                    continue
                if opening.get("type") != "window":
                    openings.append(deepcopy(opening))
                    continue
                closed = {k: v for k, v in opening.items() if k != "to"}
                if closed in openings:
                    openings[openings.index(closed)] = deepcopy(opening)
            if openings:
                merged[unit] = {**value, "layout.openings": openings}
        elif (kind, field) == ("placement", "#position"):
            if not value.get("on") and stored.get("on") and plays(kind, *parts_of(kind, ident)[:2], str(stored["on"])):
                merged[unit] = {**value, "on": stored["on"]}
        elif (kind, field) == ("place", "background_images") and isinstance(value, list) and isinstance(stored, list):
            merged[unit] = [*value, *(i for i in stored if i not in value and plays("gallery_image", ident, str(i)))]
        elif field.endswith(UNNAMED):
            _say_dropped(unit, _of_play(unit, stored))
    for unit, stored in before.items():         # the target has nothing there that it could be put into
        kind, ident, field = unit
        if unit in units or unit not in known or (kind, ident, PRESENT) not in units:
            continue
        if (kind, field) == ("place", "background_images") and isinstance(stored, list):
            _say_dropped(unit, [i for i in stored if plays("gallery_image", ident, str(i))])
        elif (kind, field) == ("room", "#plan"):
            doors = stored.get("layout.openings")
            _say_dropped(unit, [o for o in doors if isinstance(o, dict) and plays("room", parts_of(kind, ident)[0], str(o.get("to") or ""))] if isinstance(doors, list) else [])
        elif field.endswith(UNNAMED):
            _say_dropped(unit, _of_play(unit, stored))


def _of_play(unit: Unit, entries: Any) -> List[Any]:
    """The entries without an id that play made: nothing says where they would belong in a list that changed."""
    kind = ID_LISTS[unit[0]][unit[2].removesuffix(UNNAMED)][0]
    return [entry for entry in entries if not _built_entries(kind, [entry])] if isinstance(entries, list) else []


def _say_dropped(unit: Unit, dropped: List[Any]) -> None:
    if dropped:
        logger.warning("%s of %s %s changed, and what play had put there goes: %s", unit[2].removesuffix(UNNAMED), unit[0], unit[1],
                       json.dumps(dropped, ensure_ascii=False, default=str)[:500])


def _keep_pieces(merged: Units, units: Units, before: Units, known: Units) -> None:
    """The pieces of an item play laid into a room stay, whatever happens to the built ones in the same entry. The built
    pieces and their anchors come first (:func:`_built`)."""
    def field(source: Units, ident: str, name: str) -> Any:
        return source.get(("room_item", ident, name))

    for kind, ident, name in before:
        if kind != "room_item" or name != PRESENT:
            continue
        here = {f: v for (k, i, f), v in before.items() if (k, i) == (kind, ident)} if (kind, ident, PRESENT) not in units else {}
        built = _quantity({"quantity": field(known, ident, "quantity")}) if (kind, ident, PRESENT) in known else 0
        count = _quantity({"quantity": field(before, ident, "quantity")}) - built
        anchors = field(before, ident, "anchors")
        anchors = anchors[built:] if isinstance(anchors, list) else []
        if count <= 0:
            continue
        if here:
            place, room, item = parts_of(kind, ident)
            gone = ("item", item, PRESENT) in known and ("item", item, PRESENT) not in units
            if not built or gone or any(unit not in merged for unit in (("place", place, PRESENT), ("room", object_id(place, room), PRESENT))):
                continue        # carried as a whole, or there is nothing left it could lie in
            merged.update({(kind, ident, f): v for f, v in here.items()})
            total = count
        elif built:
            continue            # the stored entry stands (_keep_stored)
        else:
            total = _quantity({"quantity": field(units, ident, "quantity")})
            incoming = field(units, ident, "anchors")
            incoming = incoming if isinstance(incoming, list) else []
            # an anchor belongs to the piece at its position: with one missing before them play's would move up
            anchors = [*incoming[:total], *anchors] if len(incoming) >= total else incoming
            total += count
        merged[(kind, ident, "quantity")] = total
        merged[(kind, ident, "anchors")] = anchors
        merged[(kind, ident, UNITS_KEY)] = count


def _variant_stems(merge: _Merge, prop: str) -> Dict[str, str]:
    """Object id -> the file stem of a prop's variants. A stored variant keeps its own; two worlds may have given the same stem to
    different variants, or left files of it behind, then the one that comes in gets the next free one."""
    variants = merge.inside.get(("prop_variant", prop), [])
    wanted = {ident: str(merge.fields[("prop_variant", ident)].get("stem") or "model") for ident in variants}
    left: Set[str] = set()
    for field in merge.fields[("prop", prop)]:
        if field.startswith(LOOSE_FILE):
            found = _VARIANT_FILE.match(path_names(field[len(LOOSE_FILE):])[0].removeprefix(f"props/{prop}/"))
            left |= {"model" + (found.group(2) or "")} if found else set()
        elif field.startswith(_LOOSE_CHOICE):
            left.add(path_names(field[len(_LOOSE_CHOICE):])[0])
    out: Dict[str, str] = {}
    for ident in sorted(variants, key=lambda i: ("prop_variant", i, "stem") not in merge.before):
        stem = wanted[ident]
        if stem in out.values() or stem in left and ("prop_variant", ident, "stem") not in merge.before:
            taken = {*out.values(), *wanted.values(), *left}
            stem = next(s for s in ("model", *(f"model-v{n}" for n in range(2, len(taken) + 3))) if s not in taken)
        out[ident] = stem
    return out


class _Media(NamedTuple):
    documents: Dict[str, Any]
    files: Dict[str, Dict[str, Any]]
    renames: Dict[str, str]


def _join_media(merge: _Merge, stored: Joined) -> _Media:
    documents: Dict[str, Any] = {path: {} for path, document in stored.documents.items() if is_shared_document(path)
                                 and isinstance(document, dict) and not _SIDECAR.match(path) and _owner_stands(merge, path)}
    files: Dict[str, Dict[str, Any]] = {}
    renames: Dict[str, str] = {}

    def add(path: str, entry: Dict[str, Any]) -> None:
        files[path] = {k: v for k, v in entry.items() if k not in _BESIDE_THE_FILE}

    def shared(path: str) -> Dict[str, Any]:
        return documents.setdefault(path, {})

    for prop in merge.all("prop"):
        stems = _variant_stems(merge, prop)
        if merge.exists("prop", prop):
            sidecar = merge.record("prop", prop)
            order = merge._in_order("prop", prop, "model_variants", "prop_variant")
            for ident, entry in zip(order, sidecar.get("model_variants") or []):
                if entry.get("stem"):
                    entry["stem"] = stems[ident]
            box = (merge.fields[("prop_variant", order[0])].get(FILES) or {}).get("bbox") if order else None
            if box:
                sidecar.setdefault("bbox", deepcopy(box))
            documents[f"props/{prop}/sidecar.json"] = sidecar
        for ident, stem in stems.items():
            media = merge.fields[("prop_variant", ident)].get(FILES) or {}
            for name, entry in (media.get("files") or {}).items():
                path = f"props/{prop}/{_renamed(name, 'model', stem)}"
                if entry.get("path", path) != path:
                    renames[entry["path"]] = path
                other = {old: stems[one] for old, uid in (entry.get("variants") or {}).items()
                         if (one := object_id(prop, uid)) in stems and stems[one] != old}
                if other:
                    documents[path] = _with_new_names(entry, other)
                else:
                    add(path, entry)
            if media.get("selected") is not None:
                chosen = media["selected"]
                shared(f"props/{prop}/{_SELECTION}")[stem] = {
                    tier: _renamed(name, "model", stem) for tier, name in chosen.items()} if isinstance(chosen, dict) else chosen
    for (kind, ident), fields in merge.fields.items():
        if kind == "prop_variant":
            continue
        media = fields.get(FILES) or {}
        for path, entry in (media.get("files") or {}).items():
            add(path, entry)
        if kind == "place_model" and media.get("selected") is not None:
            place, subject = parts_of(kind, ident)
            stem = subject if subject == _BUILDING else f"room_{subject}"
            shared(f"locations/{place}/model3d/{_SELECTION}")[stem] = deepcopy(media["selected"])
        if IMAGE in fields:
            place, image = parts_of(kind, ident)
            if "file" in fields[IMAGE]:
                add(f"world_gallery/{place}/{image}", fields[IMAGE]["file"])
            if "prompt" in fields[IMAGE]:
                shared(f"world_gallery/{place}/{_PROMPTS}")[image] = fields[IMAGE]["prompt"]
            for section, value in (fields[IMAGE].get("meta") or {}).items():
                shared(f"world_gallery/{place}/{_GALLERY_META}").setdefault(section, {})[image] = deepcopy(value)
        for field, value in fields.items():
            if field.startswith(LOOSE_FILE):
                path = path_names(field[len(LOOSE_FILE):])[0]
                if "empty" not in value:
                    add(path, value)
                elif not documents.get(path):
                    documents[path] = deepcopy(value["empty"])
            elif field.startswith(_LOOSE_CHOICE):
                base = f"props/{ident}" if kind == "prop" else f"locations/{ident}/model3d"
                shared(f"{base}/{_SELECTION}")[path_names(field[len(_LOOSE_CHOICE):])[0]] = deepcopy(value)
            elif field.startswith(_LOOSE_SECTION):
                shared(f"world_gallery/{ident}/{_GALLERY_META}")[path_names(field[len(_LOOSE_SECTION):])[0]] = deepcopy(value)
    return _Media(documents, {path: entry for path, entry in files.items() if path not in documents}, renames)


def _with_new_names(entry: Dict[str, Any], stems: Mapping[str, str]) -> Dict[str, Any]:
    """The sidecar of a model with the files of these stems under their new ones. A copy that was up to date stays so."""
    content = _with_names(entry["content"], lambda name, stem: _renamed(name, stem, stems[stem]) if stem in stems else name)
    if "source_created" in entry:
        content["copied_from"]["signature"] = _signature(content["copied_from"]["file"], entry["source_created"])
    return content


def _owner_stands(merge: _Merge, path: str) -> bool:
    folder, owner = path.split("/")[:2]
    return merge.exists("prop" if folder == "props" else "place", owner)


def _join_rows(merge: _Merge, stored: Joined) -> Dict[str, List[Row]]:
    from app.core.world_geometry import polygon_plan_width_m
    from app.models.rules import rule_columns
    from app.models.world import location_columns, room_columns
    rows: Dict[str, List[Row]] = {table: [] for table in stored.rows}
    for table, record_of in RECORDS.items():
        kind = record_of.kind
        for ident in merge.inside.get((kind, None), []):
            keys = dict(zip(record_of.keys, parts_of(kind, ident)))
            record = merge.record(kind, ident)
            if kind == "place":
                fields = merge.fields[(kind, ident)]
                stamps = {name: fields["#" + name] for name in _STAMPS if "#" + name in fields}
                record = {**keys, **record, "rooms": record.get("rooms") or []}
                boundary = _get(record, "map3d.boundary")
                width = polygon_plan_width_m(boundary) if isinstance(boundary, list) and boundary else 0
                if width > 0:
                    _set(record, "map3d.plan_width_m", width)
                rows.setdefault(table, []).append({**keys, **location_columns(record), **stamps})
                rows.setdefault("rooms", []).extend(
                    {"id": room["id"], "location_id": ident, **room_columns(room)}
                    for room in record["rooms"] if isinstance(room, dict) and room.get("id"))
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

    A value that is the :func:`same` in ``units`` and ``known`` stays as it is stored, down to a door into a room play made.

    A row has every column but the stamps and marks of a new record. A stored object that is not in the result was dropped.
    ``plan_width_m`` of a place with a boundary is measured again. A variant whose file stem is taken here gets another one:
    ``renames`` has its files, and ``documents`` the sidecars that had to follow. ``lost_picks``: see :class:`Joined`."""
    stored = stored or Joined()
    before = _split_all(stored)
    if known is None:
        known = _built(before)
    merged = {**units, **_carried(units, before, known)}
    _keep_stored(merged, units, before, known)
    _keep_pieces(merged, units, before, known)
    documents, files, renames = _join_media(_Merge(merged, before), stored)
    shown, earlier = _Shown(documents, files), _Shown(_identified(stored.documents), stored.files)
    lost: List[Tuple[Unit, str]] = []

    def position_of(unit: Unit, prop: Any, variant: Any) -> Any:
        position = shown.to_position(prop, variant)
        if position is None and unit in before:
            position = earlier.to_position(prop, variant)
        if position is None or shown.to_uid(prop, position) != variant:
            lost.append((unit, str(variant)))
        return position

    _translate(merged, position_of)
    merge = _Merge(merged, before)
    config: Dict[str, Any] = {}
    world_setup: Dict[str, Any] = {}
    settings: Dict[str, str] = {}
    for (kind, ident), fields in merge.fields.items():
        if kind in ("config", "world_setup"):
            for field in sorted(fields, key=lambda f: f.count(".")):
                _set(config if kind == "config" else world_setup, field, fields[field])
        elif kind == "settings":
            settings[ident] = fields["value"]
    rows = _join_rows(merge, stored)
    return Joined(rows, config, world_setup, settings.pop("walk.bounds", None), settings, documents, files, renames, tuple(lost))
