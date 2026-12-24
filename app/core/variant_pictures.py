"""Which pictures of a place are seen in a variant that has some of its own.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 7. What shows a place takes any picture of a kind: one of those by day at random, or always the first
(``world.get_background_path``), for the ground those of the building. So while the text of the picture is an own one, an own picture and those of the base are not shown side by side: the
base's are taken out of the backgrounds, and those of the building lose their type too. Their files stay, and what the base says of them. As soon as there is no own one of that kind any more, they are
shown as the base shows them.

A picture made for the page "Own media" replaces the file of the base's one instead (``replace_source`` of the gallery request): an own version of that picture like any other.

A **kind** is (room or "", type or ""). The functions about units are pure.
"""
from typing import Dict, Iterable, List, Mapping, Optional, Set, Tuple

from app.core.log import get_logger
from app.core.variant_units import IMAGE, PRESENT, Unit, Units, object_id, parts_of
from app.core.view_prompts import building_view

logger = get_logger("variant_pictures")

Kind = Tuple[str, str]
_PROMPTS = ("name", "description", "image_prompt_day", "image_prompt_night", "image_prompt_building")


def _unit(place: str, name: str) -> Unit:
    return "gallery_image", object_id(place, name), IMAGE


def pictures(units: Units, place: str) -> Dict[str, Kind]:
    """Name -> kind of every picture of a place."""
    return {parts_of(unit[0], unit[1])[1]: kind_of(value) for unit, value in units.items()
            if unit[0] == "gallery_image" and unit[2] == IMAGE and (value or {}).get("file") and parts_of(unit[0], unit[1])[0] == place}


def kind_of(value: Mapping) -> Kind:
    meta = value.get("meta") or {}
    return str(meta.get("rooms") or ""), str(meta.get("image_types") or "")


def from_base(place: str, name: str, base: Units, now: Units) -> bool:
    """Whether the file is the base's, whatever is said of it."""
    its, mine = (((units.get(_unit(place, name)) or {}).get("file") or {}).get("sha256") for units in (base, now))
    return bool(its) and its == mine


def backgrounds(units: Units, place: str) -> List[str]:
    listed = units.get(("place", place, "background_images"))
    return [str(name) for name in listed] if isinstance(listed, list) else []


def put_aside(place: str, name: str, base: Units, now: Units) -> bool:
    """Whether this is a picture of the building in the base that has no type here, because there is an own one."""
    return from_base(place, name, base, now) and bool(building_view(kind_of(base[_unit(place, name)])[1])) and not kind_of(now[_unit(place, name)])[1]


def shown(place: str, kind: Kind, base: Units, now: Units) -> List[str]:
    """The pictures of this kind that can be seen, by name: of the building all, else the backgrounds."""
    listed = backgrounds(now, place)
    return sorted(name for name, its in pictures(now, place).items() if its == kind and not put_aside(place, name, base, now) and (building_view(kind[1]) or name in listed))


def own_text(place: str, kind: Kind, base: Units, now: Units) -> bool:
    """Whether the text a picture of this kind is made from is not the base's."""
    from app.core.world_ops import resolve_gallery_subject
    texts = [_texts(units, place, kind[0]) for units in (now, base)]
    return resolve_gallery_subject(texts[0], *kind) != resolve_gallery_subject(texts[1], *kind)


def _texts(units: Units, place: str, room: str) -> Dict:
    """The record of a place as far as its pictures are made from it."""
    def record(kind: str, ident: str) -> Dict[str, str]:
        return {field: str(units.get((kind, ident, field)) or "") for field in _PROMPTS}
    return {"id": place, **record("place", place), "rooms": [{"id": room, **record("room", object_id(place, room))}] if room else []}


def settled(place: str, kind: Kind, base: Units, now: Units) -> Units:
    """What has to change so that the own pictures of this kind are seen alone, or the base's again when there is none: units of the place, {} when nothing has."""
    seen = shown(place, kind, base, now)
    theirs = [name for name in seen if from_base(place, name, base, now)]
    view, listed = building_view(kind[1]), backgrounds(now, place)
    if len(theirs) < len(seen):
        if not theirs or not own_text(place, kind, base, now):
            return {}
        out: Units = {_unit(place, name): _typed(now[_unit(place, name)], "") for name in theirs} if view else {}
        left = [name for name in listed if name not in theirs]          # a view without its type would be any picture of the place
        return out if left == listed else {**out, ("place", place, "background_images"): left}
    if seen:
        return {}
    there, order = pictures(now, place), backgrounds(base, place)
    of_base = [name for name, its in pictures(base, place).items() if its == kind and from_base(place, name, base, now) and (there[name] == kind or put_aside(place, name, base, now))]
    out = {_unit(place, name): _typed(now[_unit(place, name)], kind[1]) for name in of_base} if view else {}
    back = [name for name in order if name in of_base and name not in listed]
    if not back:
        return out
    return {**out, ("place", place, "background_images"): order if {*listed, *back} == set(order) else [*listed, *back]}


def given_up(names: Iterable[Tuple[str, str]], base: Units, now: Units) -> Units:
    """What else a sync writes when these own pictures (place, name) go: nothing lists them any more, and the base's are seen again."""
    changes: Units = {}
    for place, name in names:
        said = {**now, **changes}
        kind = pictures(said, place).get(name)
        if kind is None:
            continue
        said.pop(_unit(place, name))
        if name in (listed := backgrounds(said, place)):
            changes[("place", place, "background_images")] = said[("place", place, "background_images")] = [one for one in listed if one != name]
        changes.update(settled(place, kind, base, said))
    return changes


def _typed(value: Mapping, image_type: str) -> Dict:
    meta = {key: said for key, said in (value.get("meta") or {}).items() if key != "image_types"}
    return {**value, "meta": {**meta, "image_types": image_type} if image_type else meta}


# --- in the world ------------------------------------------------------------------------------------------------------

def kind_here(place: str, name: str) -> Kind:
    from app.models import world
    return str(world.get_gallery_image_rooms(place).get(name) or ""), str(world.get_gallery_image_types(place).get(name) or "")


def show_own(place: str, name: str, before: Optional[Kind] = None) -> None:
    """After an own picture was stored, put into another kind than ``before`` or deleted: settle both kinds. Nothing in an ordinary world, and nothing about a picture of the
    base. The picture is stored whatever happens here: when the world does not hold still, the row of "Own media" stays, and its button does the rest."""
    from app.core import write_gate
    if not write_gate.applies():
        return
    from app.core import variant_base
    from app.models import world
    try:
        with write_gate.writing(), world.world_write_lock:
            base = variant_base.object_base("place", place)
            now = variant_base.object_now("place", place)
            here = pictures(now, place).get(name)
            if ("place", place, PRESENT) not in base or (from_base(place, name, base, now) if here else _unit(place, name) in base):
                return
            for kind in dict.fromkeys(kind for kind in (before, here) if kind):
                changes = settled(place, kind, base, now)
                now = {**now, **changes}
                for (what, ident, _), value in changes.items():
                    if what == "gallery_image":
                        world.set_gallery_image_type(place, parts_of(what, ident)[1], kind_of(value)[1])
                    else:
                        _list_backgrounds(place, value)
    except Exception as e:  # noqa: BLE001 — see above
        logger.warning("The pictures of %s beside the own one %s are as they were: %s", place, name, e)


def _list_backgrounds(place: str, names: List[str]) -> None:
    from app.core import sync_topics
    from app.models import world
    record = world.get_location_by_id(place)
    if record is not None and world.upsert_location({**record, "background_images": names}, sync_world=False):
        sync_topics.notify("scene", to=sync_topics.AtLocation(place))


def is_put_aside(place: str, name: str) -> bool:
    """:func:`put_aside` of the world as it is; False in an ordinary one."""
    from app.core import write_gate
    if not write_gate.applies():
        return False
    from app.core import variant_base
    try:
        return put_aside(place, name, variant_base.object_base("place", place), variant_base.object_now("place", place))
    except Exception as e:  # noqa: BLE001 — then it counts as any other picture
        logger.warning("Whether %s of %s is shown cannot be said: %s", name, place, e)
        return False
