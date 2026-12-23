"""Which object of a build state points to which (variant_units): what a deletion would leave hanging.

Pure, like :mod:`app.core.variant_units`.
"""
from typing import Any, Dict, Iterator, List, Mapping, Set, Tuple

from app.core.variant_units import (_FILES, _LOOSE_FILE, _MODEL_URL, _ORDER, _PARENTS, _PRESENT, Object, Units, _names,
                                    object_id, parts_of)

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
    (variant_units.parent_of) does not point to it. A name in a plain text is not looked for."""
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
