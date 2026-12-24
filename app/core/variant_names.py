"""How the objects of a build state are called, for a page and in what a refusal says (core.variant_sync, core.variant_decide, core.variant_parked)."""
from typing import Any, Dict, Iterable, List, Mapping

from app.core.terrain_types import get_type
from app.core.variant_units import Object, Unit, Units, parent_of, parts_of

_TEXT = 160


def cut(text: str) -> str:
    """A rule is named by its whole text."""
    return text if len(text) <= _TEXT else text[:_TEXT - 1] + "…"


def _name(one: Object, *states: Units) -> str:
    kind, ident = one
    for state in states:
        for field in ("name", "label", "meta.name", "doc.name", "meta.label", "title", "text"):
            value = state.get((kind, ident, field))
            if isinstance(value, str) and value.strip():
                return value.strip()
    if kind == "scenery":
        return ""       # its type says what it is
    if kind == "terrain_area":
        ground = next((state[(kind, ident, "kind")] for state in states if state.get((kind, ident, "kind"))), "")
        return next((state[("terrain_type", ground, "name")] for state in states if state.get(("terrain_type", ground, "name"))),
                    None) or (get_type(ground) or {}).get("name") or ground or ident
    shown = ("item", parts_of(kind, ident)[-1]) if kind == "room_item" else next(
        (("prop", state[(kind, ident, "prop_id")]) for state in states if state.get((kind, ident, "prop_id"))), None)
    return _name(shown, *states) if shown else parts_of(kind, ident)[-1]


def named(units: Iterable[Unit], *states: Units) -> List[Dict[str, Any]]:
    """One entry per object: {kind, id, name, inside, fields}. ``inside`` names what it lies in, from the outside in. Scenery adds its
    ``type`` (viaduct, train_line, flight_path) and may have no name."""
    fields: Dict[Object, List[str]] = {}
    for kind, ident, field in units:
        fields.setdefault((kind, ident), []).append(field)
    out = []
    for one, names in sorted(fields.items()):
        inside = []
        above = parent_of(*one)
        while above is not None:
            inside.insert(0, _name(above, *states))
            above = parent_of(*above)
        entry = {"kind": one[0], "id": one[1], "name": _name(one, *states), "inside": inside, "fields": sorted(names)}
        if one[0] == "scenery":
            entry["type"] = next((state[(*one, "kind")] for state in states if state.get((*one, "kind"))), "")
        out.append(entry)
    return out


def called(entry: Mapping[str, Any]) -> str:
    """An entry of :func:`named` in one line: what it lies in, its name, and its own id behind it."""
    own = parts_of(entry["kind"], entry["id"])[-1]
    name = cut(entry["name"] or entry.get("type", "").replace("_", " ") or own or entry["kind"].replace("_", " "))
    return " › ".join([*map(cut, entry["inside"]), name]) + (f" ({own})" if own and own != name else "")
