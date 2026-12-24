"""What players laid into rooms, while a sync takes rooms away or an undo brings them back (core.variant_sync).

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. Things from a room that goes are laid on the ground of its place, those from a
place that goes into the nearest one that stays. The journal remembers them (:data:`PIECES`), and an undo lays them back, as far as they
still lie there. Nothing here writes: the rows are changed in memory, before the sync writes them.
"""
import json
import math
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from app.core.build_names import details
from app.core.log import get_logger
from app.core.play_origin import UNITS_KEY, add_units, take_units
from app.core.variant_apply import OF_A_FIGURE, Journal
from app.core.variant_plan import World
from app.core.variant_units import PRESENT, Joined, Unit, Units, object_id, parts_of

logger = get_logger("variant_things")

#: Kinds of the journal that are no units of the build: pieces of an item that lay in a room which went, and who stood in a place that went.
PIECES, PERSON = "play.item", "play.person"


def of_play(unit: Unit) -> bool:
    """Whether an entry of the journal is no unit of the build; the files made for a character are none either."""
    return unit[0] in (PIECES, PERSON, OF_A_FIGURE)


class Rooms:
    """The rooms of joined rows, to change what lies in them. A place repeats its rooms in its ``meta``."""

    def __init__(self, rows: Dict[str, List[Dict[str, Any]]]):
        self.rows = rows
        self.places = {row["id"]: row for row in rows.get("locations") or ()}
        self.read: Dict[str, Dict[str, Any]] = {}
        self.changed: Set[str] = set()

    def place(self, ident: str) -> Dict[str, Any]:
        if ident not in self.read:
            self.read[ident] = json.loads(self.places[ident]["meta"])
        return self.read[ident]

    def of(self, place: str) -> List[Dict[str, Any]]:
        return [room for room in self.place(place).get("rooms") or () if isinstance(room, dict)] if place in self.places else []

    def get(self, place: str, room: str) -> Optional[Dict[str, Any]]:
        return next((one for one in self.of(place) if one.get("id") == room), None)

    def for_things_from(self, place: str, before: Mapping[str, Any]) -> Optional[Tuple[str, str]]:
        """Where things from a room that goes are laid: on the ground of its place, else of the nearest one that has a room."""
        from app.models.world import GROUND_ROOM_ID

        def away(ident: str) -> float:
            there = self.place(ident)
            try:
                return math.dist(*((float(p["pos_x"]), float(p["pos_z"])) for p in (before, there)))
            except (KeyError, TypeError, ValueError):
                return math.inf     # not on the map

        for ident in [place] if self.of(place) else sorted((i for i in self.places if self.of(i)), key=away):
            rooms = [str(room.get("id")) for room in self.of(ident)]
            return ident, GROUND_ROOM_ID if GROUND_ROOM_ID in rooms else rooms[0]
        return None

    def lay(self, place: str, room: str, entry: Dict[str, Any]) -> int:
        """Add these pieces; how many of the item lay there before."""
        self.changed.add(place)
        there = self.get(place, room)
        items = there.setdefault("items", [])
        known = next((e for e in items if isinstance(e, dict) and e.get("item_id") == entry["item_id"]), None)
        if known is None:
            items.append(entry)
            return 0
        before = pieces(known)
        anchors = known.get("anchors") or []
        if entry.get("anchors") and len(anchors) >= before:     # an anchor belongs to the piece at its position
            known["anchors"] = [*anchors[:before], *entry["anchors"]]
        known["quantity"] = before + pieces(entry)
        add_units(known, int(entry.get(UNITS_KEY) or 0))
        return before

    def take(self, place: str, room: str, item: str, count: int, there: int) -> int:
        """Take back up to ``count`` pieces of what lies there beyond ``there``; how many it were."""
        items = (self.get(place, room) or {}).get("items") or []
        entry = next((e for e in items if isinstance(e, dict) and e.get("item_id") == item), None)
        count = min(count, max(0, pieces(entry) - there)) if entry else 0
        if count:
            self.changed.add(place)
            take_units(entry, count)
            entry["quantity"] = pieces(entry) - count
            if entry["quantity"] <= 0:
                items.remove(entry)
                if not items:
                    del self.get(place, room)["items"]
            elif isinstance(entry.get("anchors"), list):
                entry["anchors"] = entry["anchors"][:entry["quantity"]]
        return count

    def save(self) -> None:
        from app.models.world import location_columns, room_columns
        for place in self.changed:
            self.places[place].update(location_columns(self.place(place)))
            rooms = {room.get("id"): room for room in self.of(place)}
            for row in self.rows["rooms"]:
                if row["location_id"] == place:
                    row.update(room_columns(rooms[row["id"]]))


def pieces(entry: Mapping[str, Any]) -> int:
    return int(entry.get("quantity", 1) or 1)


def move_things(world: World, base: Units, new: Joined, rooms: Rooms, taken: Mapping[str, int]) -> List[Tuple[Unit, Any, Any, Any]]:
    """What players laid into rooms that go, laid down elsewhere: everything beyond what the base put there. For the journal. ``taken``:
    what :func:`bring_back` has fetched from them."""
    stay = {(row["location_id"], row["id"]) for row in new.rows.get("rooms") or ()}
    items = [{row["id"] for row in rows.get("items") or ()} for rows in (world.stored.rows, new.rows)]
    places = {row["id"]: row for row in world.stored.rows["locations"]}
    moved: Dict[Unit, Tuple[Unit, Any, Any, Any]] = {}
    for row in world.stored.rows["rooms"]:
        place, room = row["location_id"], row["id"]
        if (place, room) in stay:
            continue
        for entry in details("rooms", row).get("items") or ():
            item = str(entry.get("item_id") or "") if isinstance(entry, dict) else ""
            if not item or item in items[0] - items[1]:
                continue
            one = object_id(place, room, item)
            if one in taken:
                entry = {**entry, "quantity": pieces(entry) - taken[one]}
                take_units(entry, taken[one])
                if isinstance(entry.get("anchors"), list):
                    entry["anchors"] = entry["anchors"][:entry["quantity"]]
            built = int(base.get(("room_item", one, "quantity")) or 1) if ("room_item", one, PRESENT) in base else 0
            laid = (pieces(entry) if one not in taken else entry["quantity"]) - built
            unit = (PIECES, one, "")
            if laid <= 0 or unit in moved:
                continue
            anchors = entry.get("anchors") if isinstance(entry.get("anchors"), list) else []
            things = {k: v for k, v in entry.items() if k not in ("anchors", UNITS_KEY)} | {"quantity": laid}
            if marked := min(laid, int(entry.get(UNITS_KEY) or 0)):
                things[UNITS_KEY] = marked
            target = rooms.for_things_from(place, places.get(place, {}))
            if target is None:
                logger.warning("Sync: %d of item %s lay in a place that goes, and no room is left for them", laid, item)
            after = {"place": target[0], "room": target[1], "there": rooms.lay(*target, dict(things))} if target else None
            moved[unit] = (unit, {**things, **({"anchors": anchors[built:]} if anchors[built:] else {})}, after, None)
    return list(moved.values())


def stored_pieces(world: World, ident: str) -> int:
    """How many lie there; 0 without such an entry, or without the room."""
    place, room, item = parts_of("room_item", ident)
    row = next((row for row in world.stored.rows["rooms"] if (row["location_id"], row["id"]) == (place, room)), None)
    lying = details("rooms", row).get("items") or () if row else ()
    return next((pieces(e) for e in lying if isinstance(e, dict) and e.get("item_id") == item), 0)


def bring_back(journal: Journal, world: World, rooms: Rooms) -> Dict[str, int]:
    """The other way round, as far as the things still lie where they were laid. That may be a room this undo removes, because the sync had
    brought it: what was fetched from such rooms, by the id of the entry."""
    taken: Dict[str, int] = {}
    for unit in reversed(journal.units):        # last laid, first taken: "there" counts what the earlier ones brought
        if unit[0] != PIECES:
            continue
        place, room, item = parts_of("room_item", unit[1])
        things, after = journal.before[unit], journal.after.get(unit)
        if rooms.get(place, room) is None:
            continue
        count = pieces(things)
        if after and rooms.get(after["place"], after["room"]) is None:
            lies = object_id(after["place"], after["room"], item)
            count = min(count, max(0, stored_pieces(world, lies) - taken.get(lies, 0) - after["there"]))
            taken[lies] = taken.get(lies, 0) + count
        elif after:
            count = rooms.take(after["place"], after["room"], item, count, after["there"])
        if count:
            back = {**things, "quantity": count}
            if UNITS_KEY in back:
                back[UNITS_KEY] = min(count, back[UNITS_KEY])
            if "anchors" in back:
                back["anchors"] = back["anchors"][:count]
            rooms.lay(place, room, back)
    return {one: count for one, count in taken.items() if count}
