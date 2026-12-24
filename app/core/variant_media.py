"""Pictures and models of a variant that no longer fit what it says of an object (GET /admin/variant/media).

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 7. A sync makes no medium, and neither does this module: it names each one, says what making it costs,
and which existing route makes it. An admin presses the button. Nothing is stored: a row is there as long as the comparison finds it.

* **Model out of date**: a sign, screen, hologram, effect or house is described otherwise than in the base and shows the model of the base. The server builds it from the
  description, without a job of a backend.
* **Own medium missing**: the text a picture is made from differs from the base's, while the picture is the base's. For places and rooms that is one row per type of
  picture (day, night, each view of the building), gone as soon as there is one of its own; for an item its picture, then its mesh, which is made from the picture; for a
  prop variant whose model was made from a picture, both together. A place or room that shows the base's model gets a row for the 3D model when its text for the building or
  its picture from the front is its own; it is made from that picture, so the picture comes first.

What is being made is known by the thing itself, not by a name: ``job`` of a row, which :func:`running` answers without a comparison.
"""
import json
from typing import Any, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Tuple
from urllib.parse import quote

from app.core import variant_base
from app.core.build_names import Refusal
from app.core.variant_names import cut, named
from app.core.variant_plan import describes_model
from app.core.variant_units import AUTOMATIC, FILES, IMAGE, PRESENT, Object, Units, object_id, parts_of, same

OUT_OF_DATE, MISSING = "out of date", "missing"
_BUILT_HERE = ("sign", "screen", "hologram", "effect", "house")
_PROMPTS = ("name", "description", "image_prompt_day", "image_prompt_night", "image_prompt_building")
_FRONT, _SIDES = "building-front", ("building-back", "building-left", "building-right")
MODEL_3D = "3D model"
#: Models nobody made from a picture: uploaded, or built from the floor plan. Another text makes them no other.
_NOT_FROM_A_PICTURE = ("upload", "hull_build")
_JOBS = {"gallery": 4, "item image": 2, "item mesh": 2, "place model": 3, "prop": 3}        # how many parts each job has


class _Row(NamedTuple):
    about: Object
    medium: str
    why: str
    jobs: int
    job: Tuple[str, ...]        # what running() is asked
    make: Optional[Dict[str, Any]]      # the request that makes it; None: its picture comes first
    more: Mapping[str, Any] = {}


def _url(*parts: str) -> str:
    return "/" + "/".join(quote(part, safe="") for part in parts)


def _request(path: str, body: Mapping[str, Any], method: str = "POST") -> Dict[str, Any]:
    return {"method": method, "path": path, "body": dict(body)}


def _runs(what: str, *of: str) -> bool:
    from app.core import house_props, item_mesh, location_model3d, props
    from app.core.task_queue import get_task_queue
    if what in ("gallery", "item image"):
        return get_task_queue().is_making("image_gen", (what, *of))
    if what == "item mesh":
        return (item_mesh.mesh_meta(*of) or {}).get("status") == "running"
    if what == "place model":
        return location_model3d.is_pending(*of)
    if what == "prop":
        prop, uid = of
        index = next((i for i, entry in enumerate(props._variant_list(props.read_sidecar(prop, read_only=True))) if entry.get("uid") == uid), -1)
        with house_props._running_lock:
            return index in props.pending_variants(prop).get(prop, ()) or prop in house_props._running
    raise ValueError(what)


def _job(said: str) -> Tuple[str, ...]:
    try:
        job = json.loads(said)
        if isinstance(job, list) and all(isinstance(part, str) for part in job) and len(job) == _JOBS[job[0]]:
            return tuple(job)
    except (ValueError, LookupError):
        pass
    raise Refusal("There is no such picture or model: {job}", job=said)


def running(jobs: Iterable[str]) -> Dict[str, Any]:
    """{media_enabled, running}: which of these (``job`` of the rows) are being made now. Asked every few seconds while something is; it compares nothing."""
    from app.imagegen.base import media_generation_enabled
    return {"media_enabled": media_generation_enabled(), "running": [job for job in jobs if _runs(*_job(job))]}


# --- props -------------------------------------------------------------------------------------------------------------

def _props(base: Units, now: Units) -> Iterator[_Row]:
    described: Dict[Object, bool] = {}
    for unit in {**base, **now}:
        if unit[0] == "prop_variant" and not same(unit, base.get(unit), now.get(unit)):
            if describes_model(unit):
                described[unit[:2]] = True
            elif unit[2] == "description" and now.get(unit) not in (None, "", AUTOMATIC):
                described.setdefault(unit[:2], False)
    for one, built in sorted(described.items()):
        if (*one, PRESENT) in base and (*one, PRESENT) in now and (row := _prop_variant(one, built, base, now)):
            yield row


def _prop_variant(one: Object, built: bool, base: Units, now: Units) -> Optional[_Row]:
    from app.core import motion_props, props
    prop, uid = parts_of(*one)
    entries = props._variant_list(props.read_sidecar(prop, read_only=True))
    index = next((i for i, entry in enumerate(entries) if entry.get("uid") == uid), None)
    if index is None:       # gone since the comparison
        return None
    path = _url("world", "props", prop, "variants", str(index))
    job, here = ("prop", prop, uid), f"?variant_uid={quote(uid, safe='')}"
    more = {"variant": index}       # it has no name, only this place
    of_the_base = now.get((*one, FILES)) is not None and same((*one, FILES), now.get((*one, FILES)), base.get((*one, FILES)))
    kind = next((key for key in _BUILT_HERE if entries[index].get(key)), "")
    if built and kind and of_the_base:
        if kind == "house":
            return _Row(one, "model", OUT_OF_DATE, 0, job, _request(f"{path}/house/build{here}", {}), more)
        spec = entries[index][kind]
        make = _request(f"{path}/sign{here}", spec, "PUT") if kind == "sign" else _request(f"{path}/motion{here}", {"kind": kind, "spec": spec}, "PUT")
        return _Row(one, "model", OUT_OF_DATE, 0, job, make, more)
    if built and kind == "screen" and (waiting := motion_props.lacking(prop)):
        return _Row(one, "screen pictures", MISSING, len(waiting), job, _request(f"{path}/motion/pictures{here}", {}), more)
    model = props.model_path(prop, variant=index) if of_the_base else None
    if model and props._infer_variant_generator(entries[index]) == "img2mesh" and props.read_model_sidecar(model).get("source") not in _NOT_FROM_A_PICTURE:
        return _Row(one, "picture and model", MISSING, 2, job, _request(f"{path}/generate", {"variant_uid": uid}), more)
    return None


# --- items -------------------------------------------------------------------------------------------------------------

def _items(base: Units, now: Units) -> Iterator[_Row]:
    from app.core import item_mesh

    def said(side: Units, one: Object, field: str) -> str:
        return str(side.get((*one, field)) or side.get((*one, "meta." + field)) or "").strip()

    def subject(side: Units, one: Object) -> str:
        """What item_images.item_subject() begins with."""
        return next(filter(None, (said(side, one, field) for field in ("image_prompt", "prompt_fragment", "name"))), one[1])

    def from_base(one: Object, name: str) -> Optional[bool]:
        """Whether this file is the base's; None when there is none."""
        mine, its = ((side.get((*one, FILES)) or {}).get("files", {}).get(f"items/{one[1]}/{name}") for side in (now, base))
        return None if not name or not mine else bool(its) and mine.get("sha256") == its.get("sha256")

    for one in sorted({unit[:2] for unit in now if unit[0] == "item" and unit[2] == PRESENT and unit in base}):
        if subject(now, one) == subject(base, one):
            continue
        picture = from_base(one, said(now, one, "image"))
        if picture:
            yield _Row(one, "picture", MISSING, 1, ("item image", one[1]), _request(_url("inventory", "items", one[1], "generate-image"), {"once": True}))
        elif picture is False and from_base(one, item_mesh.MODEL_FILENAME):
            yield _Row(one, "model", MISSING, 1, ("item mesh", one[1]), _request(_url("inventory", "items", one[1], "mesh", "generate"), {"once": True}))


# --- places and rooms --------------------------------------------------------------------------------------------------

def _pictures(units: Units) -> Dict[Tuple[str, str], Dict[str, List[Object]]]:
    """(place, room or "") -> type -> its pictures."""
    out: Dict[Tuple[str, str], Dict[str, List[Object]]] = {}
    for (kind, ident, field), value in units.items():
        if kind == "gallery_image" and field == IMAGE and (value or {}).get("file"):
            meta = value.get("meta") or {}
            out.setdefault((parts_of(kind, ident)[0], str(meta.get("rooms") or "")), {}).setdefault(str(meta.get("image_types") or ""), []).append((kind, ident))
    return out


def _texts(units: Units, place: str, room: str) -> Dict[str, Any]:
    """The record of a place as far as its pictures are made from it."""
    def record(one: Object) -> Dict[str, str]:
        return {field: str(units.get((*one, field)) or "") for field in _PROMPTS}
    return {"id": place, **record(("place", place)), "rooms": [{"id": room, **record(("room", object_id(place, room)))}] if room else []}


def _model_of_the_base(place: str, room: str, base: Units, now: Units) -> str:
    """The source of the model a place or room shows ("generated", "upload", …; "?" when it says none) while that is a file of the base, else ""."""
    from app.core.location_model3d import find_building_model
    from app.core.model_store import read_sidecar
    model = find_building_model(place, room)
    if not model:
        return ""
    mine, its = (((units.get(("place_model", object_id(place, room or "building"), FILES)) or {}).get("files") or {}).get(f"locations/{place}/model3d/{model.name}") for units in (now, base))
    if not mine or not its or mine.get("sha256") != its.get("sha256"):
        return ""
    return str(read_sidecar(model).get("source") or "?")


def _places(base: Units, now: Units) -> Iterator[_Row]:
    from app.core.world_ops import resolve_gallery_subject
    pictures = _pictures(now)
    models = {(place, "" if subject == "building" else subject) for kind, ident, field in now if (kind, field) == ("place_model", FILES) for place, subject in [parts_of(kind, ident)]}
    for place, room in sorted({*pictures, *models}):
        about: Object = ("room", object_id(place, room)) if room else ("place", place)
        if (*about, PRESENT) not in base or (*about, PRESENT) not in now:
            continue
        types, texts = pictures.get((place, room), {}), [_texts(units, place, room) for units in (now, base)]

        def is_own(one: Object) -> bool:
            return not same((*one, IMAGE), now.get((*one, IMAGE)), base.get((*one, IMAGE)))

        def differs(kind: str) -> bool:
            return resolve_gallery_subject(texts[0], room, kind) != resolve_gallery_subject(texts[1], room, kind)

        own = {kind: max((parts_of(*one)[1] for one in found if is_own(one)), default="") for kind, found in types.items()}      # the newest: its name has the time
        model = _model_of_the_base(place, room, base, now)
        front, its_model = own.get(_FRONT, ""), bool(model) and (bool(own.get(_FRONT)) or model not in _NOT_FROM_A_PICTURE and differs(_FRONT))
        lacks = [kind for kind in sorted({*types, *([_FRONT] if its_model else [])}) if not own.get(kind) and differs(kind)]
        for kind in lacks:
            if kind in _SIDES and _FRONT in lacks:      # made to match the front, so that one comes first
                continue
            body = {"room_id": room, "prompt_type": kind, "once": True, **({"front_reference": front} if front and kind in _SIDES else {})}
            yield _Row(about, kind or "picture", MISSING, 1, ("gallery", place, room, kind), _request(_url("world", "locations", place, "gallery"), body))
        if its_model:
            views = {kind.removeprefix("building-"): own[kind] for kind in _SIDES if own.get(kind)}
            where = _url("world", "locations", place, *(("rooms", room) if room else ()), "model3d", "generate")
            yield _Row(about, MODEL_3D, MISSING, 1, ("place model", place, room), _request(where, {"source_image": front, "once": True, **({"view_images": views} if views else {})}) if front else None)


def rows() -> Dict[str, Any]:
    """{media_enabled, rows}: each row is an entry of variant_names.named() with ``medium``, ``why``, ``jobs`` (of a backend), ``job`` for :func:`running`, ``running`` and
    ``make``, the request that makes exactly this medium (None: its picture comes first). A prop variant also says which one it is (``variant``, its place in the prop)."""
    from app.imagegen.base import media_generation_enabled
    base, now = variant_base.base_and_now()
    found = [*_props(base, now), *_items(base, now), *_places(base, now)]
    names = {(entry["kind"], entry["id"]): entry for entry in named({(*row.about, PRESENT) for row in found}, now, base)}
    return {"media_enabled": media_generation_enabled(), "rows": [
        {**{key: entry[key] for key in ("kind", "id")}, "name": cut(entry["name"]), "inside": [cut(name) for name in entry["inside"]],
         "medium": row.medium, "why": row.why, "jobs": row.jobs, "job": json.dumps(row.job, ensure_ascii=False), "running": _runs(*row.job), "make": row.make, **row.more} for row in found for entry in [names[row.about]]]}
