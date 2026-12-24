"""What play itself created, told apart from what somebody built.

A quest effect creates items, library props and placements, a character's outfit skill creates clothing, and its room
skill rooms. All of it
lies in the same tables and folders as the build state, often for good (a permanent quest object outlives its run), but
it is play state and never belongs into a build export (docs/superpowers/specs/2026-12-23-world-variants-design.md § 1).
The code that creates such a thing marks it at once; :func:`collect` is the one reader of the marks.

Where the mark lies:

* item            ``items.meta.origin`` — written by ``inventory.add_item(origin=…)``
* library prop    ``origin`` in the prop's sidecar — ``props.create_prop(origin=…)``
* world prop      column ``world_props.origin`` — ``world_props.save_world_prop(origin=…)``
* room placement  ``origin`` on the entry of ``layout.props`` — ``world.append_room_props(origin=…)``
* room            ``origin`` in the room itself — ``world.add_room(origin=…)``
* item in a room  ``play_quantity`` on the entry of ``rooms[].items`` — ``inventory.add_item_to_room(play_quantity=…)``.
  A count and not a flag: one entry holds every piece of an item in that room, and a quest may add its piece to one an
  admin laid there. A piece somebody picks up and drops again was moved, not created, and is not counted.

A document that has an owner and takes its pages from a package (``items.meta.pages_source``: a diary) needs no mark: what is
in it happened here, and packages create such items on their own.

The mark belongs to this world only. The readers of items and world props do not hand it out; a location and a prop
sidecar carry it inside the server, and :func:`without_marks` takes it off a location before it leaves (client payloads,
content packs, imports). No editor therefore ever sends it back, so the writers keep the stored one (:func:`carry_marks`).

Importing this module touches no storage and no database.
"""
import json
from dataclasses import dataclass, field
from typing import AbstractSet, Any, Dict, FrozenSet, Iterator, List, Mapping, Optional, Set, Tuple

PLAY_ORIGIN = "play"
#: The key (or column) that carries :data:`PLAY_ORIGIN`.
ORIGIN_KEY = "origin"
#: How many pieces of a room's item entry play created. Stays at 0 once they are gone.
UNITS_KEY = "play_quantity"
#: In the object row of a quest's ``place_item``: its pieces are counted on the room's entry.
COUNTED_KEY = "counted"
#: The id prefix of an item a quest effect minted.
QUEST_ITEM_PREFIX = "item_q"


@dataclass(frozen=True)
class PlayMade:
    """Ids of everything play created. ``world_props`` holds PLACEMENT ids, ``room_props`` pairs ``(location id, placement
    id)``, because a place imported from a pack keeps the placement ids of the original. ``room_items`` says how many
    pieces of the entry ``(location id, room id, item id)`` are play's — the item itself may well be an admin's. ``rooms`` are
    pairs ``(location id, room id)``; what lies in such a room is not listed on its own."""
    items: FrozenSet[str]
    props: FrozenSet[str]
    world_props: FrozenSet[str]
    room_props: FrozenSet[Tuple[str, str]]
    room_items: Mapping[Tuple[str, str, str], int] = field(default_factory=dict)
    rooms: FrozenSet[Tuple[str, str]] = frozenset()


# --- the marks inside a location dict ----------------------------------------------------------------------------------

def _rooms(location: Any) -> Iterator[Dict[str, Any]]:
    for room in (location.get("rooms") if isinstance(location, dict) else None) or []:
        if isinstance(room, dict):
            yield room


def _placements(room: Dict[str, Any]) -> List[Dict[str, Any]]:
    layout = room.get("layout")
    placements = layout.get("props") if isinstance(layout, dict) else None
    return [p for p in placements if isinstance(p, dict)] if isinstance(placements, list) else []


def _item_entries(room: Dict[str, Any]) -> List[Dict[str, Any]]:
    entries = room.get("items")
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def _quantity(entry: Dict[str, Any]) -> int:
    return int(entry.get("quantity", 1) or 1)


def without_marks(location: Any) -> Any:
    """``location`` with every mark removed, IN PLACE — for a dict the caller owns and is about to hand out. So is what a
    variant noted about its own pictures (``core.variant_pictures``)."""
    if isinstance(location, dict):
        location.pop("pictures_aside", None)
    for room in _rooms(location):
        room.pop(ORIGIN_KEY, None)
        for placement in _placements(room):
            placement.pop(ORIGIN_KEY, None)
        for entry in _item_entries(room):
            entry.pop(UNITS_KEY, None)
    return location


def add_units(entry: Dict[str, Any], units: int) -> None:
    """Count ``units`` more pieces of a room's item entry as play's; its quantity already includes them."""
    if units > 0:
        entry[UNITS_KEY] = min(_quantity(entry), int(entry.get(UNITS_KEY) or 0) + units)


def take_units(entry: Dict[str, Any], removed: int) -> int:
    """``removed`` pieces leave the entry: play's go first, so what an admin laid there stays counted as built.
    Returns how many of them were play's."""
    have = int(entry.get(UNITS_KEY) or 0)
    taken = min(have, max(0, removed))
    if taken:
        entry[UNITS_KEY] = have - taken
    return taken


def carry_marks(stored: Any, location: Any) -> None:
    """Put the marks of the ``stored`` location onto the version that replaces it, in place. A room is recognised by its id,
    a placement by its id in whatever room it now stands, an item entry by its room; one that says something itself keeps
    it."""
    rooms = {str(room.get("id")) for room in _rooms(stored) if room.get(ORIGIN_KEY) == PLAY_ORIGIN and room.get("id")}
    placed = {str(p.get("id")) for room in _rooms(stored) for p in _placements(room)
              if p.get(ORIGIN_KEY) == PLAY_ORIGIN and p.get("id")}
    lying = {(str(room.get("id")), str(e.get("item_id"))): e for room in _rooms(stored)
             for e in _item_entries(room) if UNITS_KEY in e}
    if not rooms and not placed and not lying:
        return
    for room in _rooms(location):
        if str(room.get("id")) in rooms:
            room[ORIGIN_KEY] = PLAY_ORIGIN
        for placement in _placements(room):
            if str(placement.get("id")) in placed:
                placement[ORIGIN_KEY] = PLAY_ORIGIN
        for entry in _item_entries(room):
            before = lying.get((str(room.get("id")), str(entry.get("item_id"))))
            if before is not None and UNITS_KEY not in entry:
                entry[UNITS_KEY] = before[UNITS_KEY]
                take_units(entry, _quantity(before) - _quantity(entry))


# --- reading the marks -------------------------------------------------------------------------------------------------

def _document(text: Any) -> Dict[str, Any]:
    try:
        value = json.loads(text or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def item_origin(meta_text: Optional[str]) -> str:
    """The mark in the ``meta`` text of an ``items`` row, "" without one."""
    if not meta_text or f'"{ORIGIN_KEY}"' not in meta_text:
        return ""
    return PLAY_ORIGIN if _document(meta_text).get(ORIGIN_KEY) == PLAY_ORIGIN else ""


#: The statuses of a quest run's object row that count, per kind. An item or a library prop whose row is finished was
#: deleted; one that has the id again came in with an admin's pack. A placement counts whatever its row says: its id is
#: random, no builder's new placement gets it again, and the clean-up reports one an admin has moved as "gone" and leaves
#: it standing. Pieces in a room have no id at all, so only a row that says they were laid down and not yet taken back
#: speaks for them.
_STATUSES = {
    "item": ("pending", "live", "revert_pending"),
    "prop": ("pending", "live", "revert_pending"),
    "world_prop": ("pending", "live", "revert_pending", "reverted", "gone"),
    "room_prop": ("pending", "live", "revert_pending", "reverted", "gone"),
    "room_item": ("live", "revert_pending"),
}


def _quest_objects(conn) -> Dict[str, List[Dict[str, Any]]]:
    """The refs of what the stored quest runs created, per object kind (:data:`_STATUSES`)."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for kind, ref, status in conn.execute("SELECT kind, ref, status FROM quest_run_objects").fetchall():
        if status in _STATUSES.get(kind, ()):
            out.setdefault(kind, []).append(_document(ref))
    return out


def _filled_by_play(meta_text: Optional[str]) -> bool:
    """Whether an item is somebody's document whose pages a package supplies."""
    if not meta_text or '"pages_source"' not in meta_text:
        return False
    meta = _document(meta_text)
    return bool(meta.get("owner") and meta.get("pages_source"))


def _outfit_items(conn) -> Set[str]:
    return {str(item_id) for item_id, meta in conn.execute(
        "SELECT item_id, meta FROM inventory_items WHERE instr(meta, 'outfit_creation') > 0").fetchall()
        if _document(meta).get("obtained_from") == "outfit_creation"}


def collect(conn, place: Optional[str] = None, props: Optional[AbstractSet[str]] = None) -> PlayMade:
    """Everything play created in the world ``conn`` reads; with ``place`` of the rooms only those of that place, with ``props`` of the library only these. Beside the marks it knows two traces of things made before
    there were any: the object list of a quest run (until the run is deleted) and clothing whose inventory entry says
    ``outfit_creation``. Prop sidecars are files and come from the active storage folder."""
    from app.core import props as prop_store
    objects = _quest_objects(conn)

    def ids(kind: str, key: str) -> Set[str]:
        return {str(ref[key]) for ref in objects.get(kind, []) if ref.get(key)}

    items = {str(item_id) for item_id, meta in conn.execute(
        "SELECT id, meta FROM items WHERE instr(meta, ?) OR instr(meta, '\"pages_source\"')", (f'"{ORIGIN_KEY}"',)).fetchall()
             if item_origin(meta) or _filled_by_play(meta)}
    library = {pid for pid in (prop_store._all_prop_ids() if props is None else props)
               if prop_store.read_sidecar(pid, read_only=True).get(ORIGIN_KEY) == PLAY_ORIGIN}
    world_props = {str(r[0]) for r in conn.execute(
        "SELECT id FROM world_props WHERE origin=?", (PLAY_ORIGIN,)).fetchall()}

    # Pieces laid down by a run that knew no count yet: entry -> pieces. Where they are counted, the entry says it all.
    uncounted: Dict[Tuple[str, str, str], int] = {}
    for ref in objects.get("room_item", []):
        if ref.get(COUNTED_KEY):
            continue
        key = (str(ref.get("location_id") or ""), str(ref.get("room_id") or ""), str(ref.get("item_id") or ""))
        uncounted[key] = uncounted.get(key, 0) + _quantity(ref)
    room_props = {(str(ref.get("location_id") or ""), str(ref["place_id"]))
                  for ref in objects.get("room_prop", []) if ref.get("place_id")}
    room_items: Dict[Tuple[str, str, str], int] = {}
    rooms: Set[Tuple[str, str]] = set()
    for location_id, room_id, meta in conn.execute(
            "SELECT location_id, id, meta FROM rooms" + ("" if place is None else " WHERE location_id=?"), () if place is None else (place,)).fetchall():
        room = _document(meta)
        if room.get(ORIGIN_KEY) == PLAY_ORIGIN:
            rooms.add((str(location_id), str(room_id)))
        room_props |= {(str(location_id), str(p.get("id"))) for p in _placements(room)
                       if p.get(ORIGIN_KEY) == PLAY_ORIGIN and p.get("id")}
        for entry in _item_entries(room):
            key = (str(location_id), str(room_id), str(entry.get("item_id") or ""))
            units = int(entry[UNITS_KEY] or 0) if UNITS_KEY in entry else uncounted.get(key, 0)
            if units > 0:
                room_items[key] = min(units, _quantity(entry))
    return PlayMade(
        items=frozenset(items | ids("item", "item_id") | _outfit_items(conn)),
        props=frozenset(library | ids("prop", "prop_id")),
        world_props=frozenset(world_props | ids("world_prop", "placement_id")),
        room_props=frozenset(room_props),
        room_items=room_items,
        rooms=frozenset(rooms))


def suspects(conn) -> List[Dict[str, Any]]:
    """Items that look like a quest made them (:data:`QUEST_ITEM_PREFIX`) although nothing proves it any more, as
    ``{id, name}`` in id order. An item named "Quill" gets such an id too, so a human decides (:func:`mark_items`)."""
    named = [{"id": str(item_id), "name": str(name or "")}
             for item_id, name in conn.execute("SELECT id, name FROM items ORDER BY id").fetchall()
             if str(item_id).startswith(QUEST_ITEM_PREFIX)]
    known = collect(conn).items if named else ()        # reads every prop sidecar
    return [item for item in named if item["id"] not in known]


def mark_items(ids: List[str]) -> int:
    """Mark these items of the active world as made in play, as far as they are :func:`suspects`; every other id is left
    out. Returns how many got the mark."""
    from app.core.db import get_connection, transaction
    suspected = {item["id"] for item in suspects(get_connection())}
    marked = 0
    with transaction() as conn:
        for item_id in dict.fromkeys(i for i in ids or [] if i in suspected):
            row = conn.execute("SELECT meta FROM items WHERE id=?", (item_id,)).fetchone()
            if row is None or item_origin(row[0]):
                continue
            meta = {**_document(row[0]), ORIGIN_KEY: PLAY_ORIGIN}
            conn.execute("UPDATE items SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), item_id))
            marked += 1
    return marked
