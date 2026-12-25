"""Which pictures of a place are seen in a variant that has some of its own.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 7. What shows a place takes any picture of a kind: one of those by day at random, or always the first
(``world.get_background_path``), for the ground those of the building. So while the text of the picture is an own one, an own picture and those of the base are not shown side by side: the
base's are taken out of the backgrounds, and those of the building lose their type too. Their files stay, and the place notes which they were (:data:`ASIDE`). As soon as there is no own one of that kind any more, these are
shown as the base shows them then; what an admin took out by hand stays out.

A picture made for the page "Own media" replaces the file of the base's one instead (``replace_source`` of the gallery request): an own version of that picture like any other.

A **kind** is (room or "", type or ""). The functions about units are pure.
"""
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

from app.core.log import get_logger
from app.core.variant_units import IMAGE, PRESENT, Unit, Units, object_id, parts_of
from app.core.view_prompts import building_view

logger = get_logger("variant_pictures")

Kind = Tuple[str, str]
#: Field of a place: what was put aside for an own picture, [{name, room, type, untyped, listed}]. Never compared (variant_units.NOT_COMPARED), so a sync leaves it; the undo of a sync puts the whole place back.
ASIDE = "pictures_aside"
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


def _aside(units: Units, place: str) -> List[Dict]:
    marks = units.get(("place", place, ASIDE))
    return [mark for mark in marks if isinstance(mark, dict)] if isinstance(marks, list) else []


def put_aside(place: str, name: str, units: Units) -> bool:
    """Whether this is a picture of the building that has no type here because an own one is shown instead."""
    return _without_type(_aside(units, place), name, units.get(_unit(place, name)))


def _without_type(marks: List[Dict], name: str, value: Optional[Mapping]) -> bool:
    return any(mark.get("name") == name and mark.get("untyped") for mark in marks) and not kind_of(value or {})[1]


def shown(place: str, kind: Kind, units: Units) -> List[str]:
    """The pictures of this kind that can be seen, by name: of the building all, else the backgrounds."""
    listed = backgrounds(units, place)
    return sorted(name for name, its in pictures(units, place).items() if its == kind and (building_view(kind[1]) or name in listed))


def own_text(place: str, kind: Kind, base: Units, now: Units) -> bool:
    """Whether the text a picture of this kind is made from is not the base's."""
    from app.core.location_gallery import resolve_gallery_subject
    texts = [_texts(units, place, kind[0]) for units in (now, base)]
    return resolve_gallery_subject(texts[0], *kind) != resolve_gallery_subject(texts[1], *kind)


def _texts(units: Units, place: str, room: str) -> Dict:
    """The record of a place as far as its pictures are made from it."""
    def record(kind: str, ident: str) -> Dict[str, str]:
        return {field: str(units.get((kind, ident, field)) or "") for field in _PROMPTS}
    return {"id": place, **record("place", place), "rooms": [{"id": room, **record("room", object_id(place, room))}] if room else []}


def alone(place: str, kind: Kind, base: Units, now: Units) -> Units:
    """What has to change so that the own pictures of this kind are seen without the base's: units of the place, {} when nothing has."""
    seen = shown(place, kind, now)
    theirs = [name for name in seen if from_base(place, name, base, now)]
    if not theirs or len(theirs) == len(seen) or not own_text(place, kind, base, now):
        return {}
    view, listed = building_view(kind[1]), backgrounds(now, place)
    out: Units = {_unit(place, name): _typed(now[_unit(place, name)], "") for name in theirs} if view else {}
    if any(name in listed for name in theirs):      # a view without its type would be any picture of the place
        out[("place", place, "background_images")] = [name for name in listed if name not in theirs]
    marks = {mark.get("name"): mark for mark in _aside(now, place)}
    for name in theirs:
        marks[name] = {"name": name, "room": kind[0], "type": kind[1], "untyped": bool(view), "listed": name in listed or bool((marks.get(name) or {}).get("listed"))}
    return {**out, ("place", place, ASIDE): list(marks.values())}


def back(place: str, base: Units, now: Units, new: Optional[Units] = None) -> Units:
    """What has to change so that each picture that was put aside is seen as the base shows it now, once no own one of its kind is seen. Only what was put aside: what an admin took
    out stays out. Where the base has another picture instead by now, or one of another kind, it is what the base shows of that kind.
    ``new``: what the base says after the sync this is part of."""
    marks = _aside(now, place)
    if not marks:
        return {}
    shows = base if new is None else new
    theirs, order, before = pictures(shows, place), backgrounds(shows, place), pictures(base, place)
    here = {**{name: kind for name, kind in theirs.items() if name not in before}, **pictures(now, place)}      # with those the sync brings
    out: Units = {}
    left, again, aside = [], set(), {mark.get("name") for mark in marks}

    def taken(kind: Kind) -> bool:
        return any(not from_base(place, name, base, now) for name in shown(place, kind, now) if name not in aside)

    for mark in marks:
        name, was = str(mark.get("name")), (str(mark.get("room") or ""), str(mark.get("type") or ""))
        kind = theirs.get(name, was)
        if taken(kind):
            left.append(mark)
            continue
        if name in theirs and name in here:
            if _without_type([mark], name, now.get(_unit(place, name))):
                out[_unit(place, name)] = _typed(now[_unit(place, name)], kind[1])
            if mark.get("listed"):
                again.add(name)
        if kind != was or name not in theirs:
            again |= {other for other, its in theirs.items() if its == here.get(other) == was and not taken(was)}
    listed = backgrounds(now, place)
    more = [name for name in order if name in again and name not in listed]
    if more:
        out[("place", place, "background_images")] = order if {*listed, *more} == set(order) else _in_order(listed, more, order)
    return out if left == marks else {**out, ("place", place, ASIDE): left}


def _in_order(listed: List[str], more: List[str], order: List[str]) -> List[str]:
    """``listed`` with each of ``more`` in front of the first one the base lists after it: the pictures come back one by one, and the first of the list is the one always shown."""
    out = list(listed)
    for name in more:
        later = set(order[order.index(name) + 1:])
        out.insert(next((at for at, other in enumerate(out) if other in later), len(out)), name)
    return out


def given_up(names: Iterable[Tuple[str, str]], base: Units, new: Units, now: Units) -> Units:
    """What else a sync writes when these pictures (place, name) become what the base says of them: nothing lists the ones it does not have, and what was put aside for them is seen again."""
    changes: Units = {}
    for place, name in names:
        said, unit = {**now, **changes}, _unit(place, name)
        if new.get(unit) is not None:
            said[unit] = new[unit]
        else:
            said.pop(unit, None)
            if name in (listed := backgrounds(said, place)):
                changes[("place", place, "background_images")] = said[("place", place, "background_images")] = [one for one in listed if one != name]
        changes.update(back(place, base, said, new))
    return changes


def by_hand(record: Dict, name: str = "", *, all_of_it: bool = False) -> None:
    """In the record of a place: an admin said themselves whether this picture is a background (``all_of_it``: or of what kind it is), so nothing brings it back. Without a name: every one."""
    if ASIDE not in record:
        return
    marks = [{**mark, "listed": False} if name in ("", mark.get("name")) else mark for mark in record[ASIDE] if not (all_of_it and name in ("", mark.get("name")))]
    record[ASIDE] = [mark for mark in marks if mark.get("listed") or mark.get("untyped")]
    if not record[ASIDE]:
        del record[ASIDE]


def _typed(value: Mapping, image_type: str) -> Dict:
    meta = {key: said for key, said in (value.get("meta") or {}).items() if key != "image_types"}
    return {**value, "meta": {**meta, "image_types": image_type} if image_type else meta}


# --- in the world ------------------------------------------------------------------------------------------------------

def kind_here(place: str, name: str) -> Kind:
    from app.models import world
    return str(world.get_gallery_image_rooms(place).get(name) or ""), str(world.get_gallery_image_types(place).get(name) or "")


def show_own(place: str, name: str, before: Optional[Kind] = None) -> None:
    """After an own picture was stored, put into another kind than ``before``, moved away or deleted. Nothing in an ordinary world, and nothing about a picture of the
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
            if ("place", place, PRESENT) not in base or here and from_base(place, name, base, now):
                return
            changes: Units = {}
            for change in (*(lambda said, kind=kind: alone(place, kind, base, said) for kind in dict.fromkeys((before, here)) if kind), lambda said: back(place, base, said)):
                changes.update(change({**now, **changes}))
            for (what, ident, _), value in changes.items():
                if what == "gallery_image":
                    world.set_gallery_image_type(place, parts_of(what, ident)[1], kind_of(value)[1])
            fields = {field: value for (what, _, field), value in changes.items() if what == "place"}
            if fields:
                _write(place, fields)
    except Exception as e:  # noqa: BLE001 — see above
        logger.warning("The pictures of %s beside the own one %s are as they were: %s", place, name, e)


def _write(place: str, fields: Dict[str, List]) -> None:
    from app.core import sync_topics
    from app.models import world
    record = world.get_location_by_id(place)
    if record is None:
        return
    record = {**record, **fields}
    if not record.get(ASIDE):
        record.pop(ASIDE, None)
    if world.upsert_location(record, sync_world=False) and "background_images" in fields:
        sync_topics.notify("scene", to=sync_topics.AtLocation(place))


def said_by_hand(place: str, name: str = "") -> None:
    """:func:`by_hand`, stored: about the kind of this picture, or without a name about every background. Nothing where nothing was put aside."""
    from app.models import world
    with world.world_write_lock:
        record = world.get_location_by_id(place)
        if record is not None and any(name in ("", mark.get("name")) for mark in record.get(ASIDE) or ()):
            by_hand(record, name, all_of_it=bool(name))
            world.upsert_location(record, sync_world=False)


def is_put_aside(place: str, name: str) -> bool:
    """:func:`put_aside` of the world as it is; False in an ordinary one."""
    from app.models import world
    record = world.get_location_by_id(place) or {}
    return _without_type(record.get(ASIDE) or [], name, {"meta": {"image_types": world.get_gallery_image_types(place).get(name)}})
