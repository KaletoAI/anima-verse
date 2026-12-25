"""What stood in a room or place of the base that a sync took away: put aside with its name and where it was, until an admin sets it down
somewhere else or deletes it.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. Which objects are parked is decided in core.variant_plan (loose things only:
placements and lights of rooms), and core.variant_sync writes them in its own transaction (:func:`park`). An undo brings them back and
forgets them, but for the ones that were set down or deleted since (core.variant_undo). While something is parked, its prop stays.

A row keeps the entry as it was stored in the room, with everything no unit knows. An entry shows a variant of its prop by position, which the base
may change; so the row says which one it is as well. ``status``: parked | placed | deleted; only "parked" waits for somebody. The world and the row are
written one after the other, so the row says first where the object will be: one that stands there is not parked any more, and one that does not
never got there (:func:`settle_placed`).
Setting down writes the one entry and leaves everything else in the place as it is stored. Setting down and deleting take effect at once. They wait
at the write gate, because a sync looks at these rows: not on the event loop.
"""
import json
import sqlite3
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from app.core import write_gate
from app.core.build_names import Refusal, details
from app.core.db import get_connection, transaction
from app.core.log import get_logger
from app.core.timeutils import utc_now_iso
from app.core.variant_names import called
from app.core.variant_units import ID_LISTS, Object, Units, parts_of

logger = get_logger("variant_parked")

#: Kind -> the list of a room's layout its entries are in.
_LISTS = {kind: path.removeprefix("layout.") for path, (kind, _) in ID_LISTS["room"].items() if path.startswith("layout.")}


class NotParked(Refusal):
    """It was set down or deleted already, or an undo brought it back."""


class NotStored(Refusal):
    """The room that goes does not say what stands in it."""


class NoSpot(Refusal):
    """It cannot stand there."""


class Row(NamedTuple):
    """What a sync and an undo have to know of a parked object. ``prop_id`` is "" for a light."""
    id: int
    sync_id: int
    kind: str
    object_id: str
    status: str
    prop_id: str

    @property
    def about(self) -> Object:
        return self.kind, self.object_id


def rows(conn: sqlite3.Connection) -> Tuple[Row, ...]:
    """All that was ever parked. The first start with a new version asks before the table is there."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='variant_parked'").fetchone():
        return ()
    return tuple(Row(*said, str(json.loads(entry).get("prop_id") or "")) for *said, entry in conn.execute(
        "SELECT id, sync_id, kind, object_id, status, entry FROM variant_parked ORDER BY id").fetchall())


def park(conn: sqlite3.Connection, sync_id: int, objects: Sequence[Mapping[str, Any]], stored: Mapping[str, List[Dict[str, Any]]], units: Units) -> None:
    """In the transaction of the sync. ``objects`` as variant_names.named() gives them; ``stored`` and ``units``: the rows and the units of the world
    before the sync."""
    now = utc_now_iso()
    for one in objects:
        shown = units.get((one["kind"], one["id"], "variant"))
        conn.execute("INSERT INTO variant_parked (sync_id, kind, object_id, name, was_in, entry, variant_uid, status, parked_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, 'parked', ?)",
                     (sync_id, one["kind"], one["id"], one["name"], json.dumps(one["inside"], ensure_ascii=False),
                      json.dumps(_entry(stored, one), ensure_ascii=False), shown if isinstance(shown, str) else None, now))


def _entry(stored: Mapping[str, List[Dict[str, Any]]], one: Mapping[str, Any]) -> Dict[str, Any]:
    """As it is stored in its room. NotStored when it is not: without that nothing could bring it back."""
    place, room, own = parts_of(one["kind"], one["id"])
    row = next((row for row in stored["rooms"] if (row["location_id"], row["id"]) == (place, room)), None)
    entry = _by_id((details("rooms", row).get("layout") or {}).get(_LISTS[one["kind"]]) or (), own) if row else None
    if entry is None:
        raise NotStored("{name} cannot be parked, because the stored room does not have it under this id. Open the floor plan of the place and save it once.",
                        name=called(one))
    return entry


def unpark(conn: sqlite3.Connection, sync_id: int, objects: Sequence[Object]) -> None:
    """In the transaction of an undo: these stand in their room again."""
    conn.executemany("DELETE FROM variant_parked WHERE sync_id=? AND kind=? AND object_id=? AND status='parked'", [(sync_id, *one) for one in objects])


# --- what the page calls -----------------------------------------------------------------------------------------------

def count() -> int:
    """How many are parked; read only, for a page that asks every few seconds."""
    return get_connection().execute("SELECT COUNT(*) FROM variant_parked WHERE status='parked'").fetchone()[0]


def rooms() -> List[Dict[str, str]]:
    """Where something can be set down: the rooms with a floor plan, and the ground of a place with a boundary (its ``room_name`` is "")."""
    from app.models.world import GROUND_ROOM_ID, list_locations
    out = []
    for place in list_locations():
        for room in place.get("rooms") or ():
            try:
                if _middle(place, room) is None:
                    continue
            except (TypeError, ValueError, KeyError, AttributeError):     # damaged: nothing can be set down there, and the others are still offered
                continue
            name = "" if room["id"] == GROUND_ROOM_ID else str(room.get("name") or room["id"])
            out.append({"place": place["id"], "place_name": str(place.get("name") or place["id"]), "room": room["id"], "room_name": name})
    return out


def waiting() -> List[Dict[str, Any]]:
    """What is parked now, the oldest first. ``inside`` names what it was in, from the outside in; ``object_id`` is the one it had there."""
    settle_placed()
    return [{"id": ident, "kind": kind, "object_id": object_id, "name": name, "prop_id": str(json.loads(entry).get("prop_id") or ""), "inside": json.loads(was_in), "parked_at": at}
            for ident, kind, object_id, name, was_in, entry, at in get_connection().execute(
                "SELECT id, kind, object_id, name, was_in, entry, parked_at FROM variant_parked WHERE status='parked' ORDER BY id").fetchall()]


def set_down(parked_id: int, place: str, room: str) -> Dict[str, Any]:
    """Put a parked object into a room, on the floor in the middle of it; the admin moves it from there. Yaw, height and variant stay. What it stood
    on is not there, and it gets a new id when its own is taken in this place. When its variant cannot be shown any more, it has the default model
    of its prop, and the answer says ``other_variant``."""
    from app.core import map3d_sanitize, places, props
    from app.models.world import get_location_by_id, upsert_location, world_write_lock
    with write_gate.writing(), world_write_lock:
        settle_placed()
        kind, name, entry, uid = _parked(parked_id)
        prop = str(entry.get("prop_id") or "")
        if prop and not props.read_sidecar(prop, read_only=True):
            raise NoSpot("{name} cannot be set down: its prop {prop} does not exist any more.", name=name, prop=prop)
        there = get_location_by_id(place)
        target = _room(there, room)
        if there is None or target is None:
            raise NoSpot("This room is not there any more.")
        where = str(target.get("name") or there.get("name") or room)
        at = _middle(there, target)
        if at is None:
            raise NoSpot("{room} has no floor plan, so nothing can be set down there.", room=where)
        taken = {str(e.get("id")) for r in there.get("rooms") or () for listed in ("props", "lights", "markers")
                 for e in (r.get("layout") or {}).get(listed) or () if isinstance(e, dict)}
        own = map3d_sanitize._place_id(entry.get("id"))
        while own in taken:
            own = map3d_sanitize._place_id(None)
        entry = {**{k: v for k, v in entry.items() if k not in ("on", "support_reason")}, "id": own, "at": list(at)}
        position = _position(prop, uid) if uid else None
        other_variant = bool(uid) and position is None
        if position is not None:
            entry["variant"] = position
        elif other_variant:
            entry = {k: v for k, v in entry.items() if k not in ("variant", "variant_uid", "definition_revision")}     # the last two: of what it showed
        layout = target.setdefault("layout", {})
        listed = [*(layout.get(_LISTS[kind]) or ()), entry]
        if kind == "room_light" and len(listed) > map3d_sanitize.MAX_ROOM_LIGHTS:
            raise NoSpot("{room} has {count} lights already, and more are not possible.", room=where, count=map3d_sanitize.MAX_ROOM_LIGHTS)
        # The editor's rules, for this entry alone: with the others in its form as well they would be own versions. They cut off what is too much, without a word.
        cleaned = (map3d_sanitize.sanitize_room_lights if kind == "room_light" else map3d_sanitize._sanitize_props)(listed)
        fits = cleaned[-1] if cleaned and cleaned[-1]["id"] == own else None
        if fits is None or fits.get("scatter_count") != entry.get("scatter_count"):
            raise NoSpot("{room} cannot take {name}: it holds as much as a room can.", room=where, name=name)
        layout[_LISTS[kind]] = [*listed[:-1], fits]
        with transaction() as conn:
            conn.execute("UPDATE variant_parked SET target=? WHERE id=?", (json.dumps([place, room, own]), parked_id))
        try:
            upsert_location(there, sync_world=True)
            places.invalidate()
            now = _room(get_location_by_id(place), room) or {}
            if _by_id((now.get("layout") or {}).get(_LISTS[kind]) or (), own) is None:
                raise NoSpot("{name} could not be stored in {room}.", name=name, room=where)
            _settle(parked_id, "placed")
        except Exception:       # whatever comes later and is called the same is not this one
            settle_placed()
            raise
    logger.info("Parked %s %d stands in room %s of %s now, as %s", kind, parked_id, room, place, own)
    return {"place": place, "room": room, "object_id": own, **({"other_variant": True} if other_variant else {})}


def discard(parked_id: int) -> None:
    """Delete a parked object. An undo of its sync does not bring it back."""
    from app.models.world import world_write_lock
    with write_gate.writing(), world_write_lock:        # not while somebody sets it down
        settle_placed()
        _settle(parked_id, "deleted")


def settle_placed() -> None:
    """The server ended while an object was set down: say now whether it stands there. The id was free in the whole place then; later something else may
    get it, so a row whose object does not stand there forgets where it was to go."""
    from app.models.world import get_location_by_id, world_write_lock
    noted = "SELECT id, kind, target FROM variant_parked WHERE status='parked' AND target IS NOT NULL"
    if not get_connection().execute(noted).fetchone():
        return
    with write_gate.writing(), world_write_lock:
        for ident, kind, target in get_connection().execute(noted).fetchall():
            place, _, own = json.loads(target)
            if any(_by_id((room.get("layout") or {}).get(_LISTS[kind]) or (), own) for room in (get_location_by_id(place) or {}).get("rooms") or ()):
                _settle(ident, "placed")
            else:
                with transaction() as conn:
                    conn.execute("UPDATE variant_parked SET target=NULL WHERE id=?", (ident,))


def _parked(parked_id: int) -> Tuple[str, str, Dict[str, Any], str]:
    row = get_connection().execute("SELECT kind, name, entry, variant_uid FROM variant_parked WHERE id=? AND status='parked'", (parked_id,)).fetchone()
    if row is None:
        raise NotParked("This is not parked any more.")
    return row[0], row[1], json.loads(row[2]), row[3] or ""


def _position(prop: str, uid: str) -> Optional[int]:
    """Where this variant is now among those the prop shows."""
    from app.core import props
    shown = [props.variant_uid_of(prop, one["variant"]) for one in props.active_variant_tiers(prop)]
    return shown.index(uid) if uid in shown else None


def _settle(parked_id: int, status: str) -> None:
    with transaction() as conn:
        if not conn.execute("UPDATE variant_parked SET status=?, done_at=? WHERE id=? AND status='parked'", (status, utc_now_iso(), parked_id)).rowcount:
            raise NotParked("This is not parked any more.")


def _by_id(entries: Sequence[Any], ident: str) -> Any:
    return next((entry for entry in entries if isinstance(entry, dict) and entry.get("id") == ident), None)


def _room(place: Any, room: str) -> Any:
    return _by_id((place or {}).get("rooms") or (), room)


def _middle(place: Mapping[str, Any], room: Mapping[str, Any]) -> Any:
    """A point inside the room in the frame of its ``at``: metres from its min corner, on the ground those of the place. None without a floor plan."""
    from app.core.room_recipe import boundary_points, tessellate
    from app.core.world_geometry import polygon_interior_point
    from app.models.world import GROUND_ROOM_ID
    if room["id"] == GROUND_ROOM_ID:
        return polygon_interior_point(boundary_points(place.get("map3d")))
    layout = room.get("layout") or {}
    width, depth = float(layout.get("w") or 0), float(layout.get("d") or 0)
    if width <= 0 or depth <= 0:        # a corridor, or nobody drew it
        return None
    drawn = layout.get("outline")
    corners = drawn if isinstance(drawn, list) and len(drawn) >= 3 else [[0.0, 0.0], [width, 0.0], [width, depth], [0.0, depth]]
    return polygon_interior_point(tessellate(corners, layout.get("outline_curves"))[0])
