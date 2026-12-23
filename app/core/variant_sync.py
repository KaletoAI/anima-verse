"""The sync of a world variant: take over what the base built, undo that, and say what would happen.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. What changes is decided in core.variant_plan, how rows and files get
into the world in core.variant_apply, which caches go in core.variant_refresh. Here is the order of it all and who waits for whom.

    nothing blocked    read the export and the world, plan; freeze; copy the database; copy the new files and check them
    the gate closed    look again and plan again, copy what is new since; one transaction; rename the files; drop the caches
    the gate open      people and their things; the freeze state the admin had

* **The base is only read**: its current export and the blobs of that. Never its database, never a write below it.
* **The plan that counts is the second one**, made while no writer of the build can be at work. Inside the transaction the rows must still
  be the ones it saw: items lie in the rows of the rooms, and players move them without the gate. Otherwise once more.
* **The freeze** is owed from before it begins (``variant_syncs.was_frozen``) until it is paid (:func:`settle_freeze`). An admin who
  freezes or thaws the world meanwhile changes what is owed (:func:`admin_freezes`).
* **People and their things.** Who stands in a room that goes is put on the ground, who stands in a place that goes where they belong.
  What players laid there goes along: to the ground, or into the nearest place that stays. Undo brings it back.
* **Undo** is a sync as well: its base is the world after the last sync, its new state the world before it. So a unit somebody changed
  since stays, and is named.
* **A new world** (:func:`fill`) goes the same way with nothing on both other sides, in a process without a server: no freeze, no gate.

Locks, in this order: gate → world_write_lock → rules.layer_lock → item_write_lock → the author mutex of every prop touched, sorted →
config._LOCK → stat_rules → transaction. While the gate is held none of the locks of the media builders is taken (core.write_gate).
"""
import hashlib
import json
import math
import os
import shutil
import sqlite3
import threading
import time
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Set, Tuple

from app.core import build_export, variant, variant_apply as apply, variant_refresh
from app.core.build_names import Refusal, details
from app.core.build_state import HashCache, holders, read_rows, read_settings
from app.core.db import get_connection, transaction
from app.core.engine_stamp import engine_stamp
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.play_origin import UNITS_KEY, add_units, take_units
from app.core.timeutils import utc_now_iso
from app.core.variant_apply import CONFIG, WORLD_SETUP, FileOp, Journal, Staging, Swept
from app.core.variant_plan import Plan, Wanted, World, make_plan, read_world, wanted
from app.core.variant_references import references
from app.core.variant_units import (CACHES, FILES, IMAGE, LOOSE_FILE, PRESENT, Joined, Object, Unit, Units, join, object_id, parent_of,
                                    parts_of, same, split)
from app.core.write_gate import GateBusy, exclusive

logger = get_logger("variant_sync")

#: How often a sync starts over because the world or the export changed under it.
ROUNDS = 3
#: How long it waits for the writers inside, and then for each lock.
WAIT_S = 15.0
AUTOMATIC = "variant.automatic"
#: A record of the journal: pieces of an item that lay in a room which went.
_PIECES = "play.item"
#: An item's text in pictures of who wears it. Whoever changes it makes those stale.
_IN_PICTURES = ("prompt_fragment", "partially_covers", "jewellery")
_FILE_FIELDS = (FILES, IMAGE, LOOSE_FILE, "#selected.", "#gallery.")


class NoVariant(Refusal):
    """This world follows no base."""


class BaseUnreachable(Refusal):
    """The export of the base cannot be read."""


class EngineDiffers(Refusal):
    """Base and variant run different code; the records may not fit."""


class WrongBase(Refusal):
    """At the path of the base lies another world."""


class SyncBusy(Refusal):
    """Not now."""


class NothingToUndo(Refusal):
    """There is no sync that could be undone."""


class _Changed(Exception):
    """The world is not the one the plan saw."""


class _Work(NamedTuple):
    """Everything one sync writes, computed for the world it was computed from."""
    world: World
    plan: Plan
    new: Joined
    old: Joined
    rows: Dict[str, Tuple[List[Dict[str, Any]], List[Tuple]]]
    ops: List[FileOp]
    base: Dict[Unit, Any]                               # what B says afterwards, None = forget
    journal: List[Tuple[Unit, Any, Any, Any]]
    stale_media: List[Object]
    answer: Dict[str, Any]                              # what undo() says beside the numbers

    @property
    def touched(self) -> Set[Unit]:
        return {*self.plan.set, *self.plan.drop}

    @property
    def props(self) -> List[str]:
        return sorted({parts_of(kind, ident)[0] for kind, ident, _ in self.touched if kind in ("prop", "prop_variant")}
                      | {op.path.split("/")[1] for op in self.ops if op.path.startswith("props/")})

    def gone(self, table: str) -> List[Tuple]:
        return self.rows.get(table, ((), []))[1]


# --- one at a time -----------------------------------------------------------------------------------------------------

_running = threading.Lock()
#: Around the freeze flag and what variant_syncs owes it.
_freeze_lock = threading.Lock()
_active: Optional[int] = None       # the sync of this process that is at work


@contextmanager
def _one_at_a_time() -> Iterator[None]:
    global _active
    if not _running.acquire(blocking=False):
        raise SyncBusy("Another sync is running.")
    try:
        yield
    finally:
        _active = None
        _running.release()


def _refuse_open_run() -> None:
    from app.core import world_dev_runs
    if world_dev_runs.open_run() is not None:
        raise SyncBusy("A World Dev run is open. Accept or discard it first.")


@contextmanager
def _locks(*locks: Any) -> Iterator[None]:
    """These locks, in this order; SyncBusy when one is not free in time."""
    with ExitStack() as stack:
        for lock in locks:
            if hasattr(lock, "acquire"):
                if not lock.acquire(timeout=WAIT_S):
                    raise SyncBusy("The world is being written to. Try again in a moment.")
                stack.callback(lock.release)
            else:
                stack.enter_context(lock)
        yield


@contextmanager
def _alone() -> Iterator[None]:
    """The gate and the locks that cover all records of their kind."""
    from app.models.inventory import item_write_lock
    from app.models.rules import layer_lock
    from app.models.world import world_write_lock
    try:
        with ExitStack() as stack:
            stack.enter_context(exclusive(WAIT_S))
            stack.enter_context(_locks(world_write_lock, layer_lock(), item_write_lock()))
            yield
    except GateBusy as e:
        raise SyncBusy("The world is being written to. Try again in a moment.") from e


def _records(props: Iterable[str]) -> Any:
    """The locks of single records and of what is kept in memory; inside :func:`_alone`."""
    from app.core import config, stat_rules
    from app.core.props import _author_mutex
    return _locks(*(_author_mutex(prop) for prop in sorted(props)), config._LOCK, stat_rules._snapshot_lock)


# --- the freeze --------------------------------------------------------------------------------------------------------

def admin_freezes(frozen: bool) -> None:
    """The header of Game-Admin in a variant: what an admin decides during a sync is what stays after it."""
    from app.models.world import set_world_frozen
    with _freeze_lock:
        set_world_frozen(frozen)
        with transaction() as conn:
            conn.execute("UPDATE variant_syncs SET was_frozen=? WHERE was_frozen IS NOT NULL", (int(frozen),))


def settle_freeze() -> None:
    """Give the world the freeze state a sync owes it: at the end of one, and at boot after a crash. Not for the one at work."""
    from app.core import world_dev_runs
    from app.models.world import is_world_frozen, set_world_frozen
    with _freeze_lock:
        rows = get_connection().execute("SELECT id, was_frozen FROM variant_syncs WHERE was_frozen IS NOT NULL AND id IS NOT ? "
                                        "ORDER BY id", (_active,)).fetchall()
        if not rows:
            return
        owed = bool(rows[0][1])         # a later one found the world as an earlier one had frozen it
        run = world_dev_runs.open_run()
        if run is not None:             # started meanwhile, and froze the world itself: it gives this state back
            world_dev_runs.set_was_frozen(run["id"], owed)
        else:
            set_world_frozen(owed)
            if is_world_frozen(strict=True) != owed:
                raise RuntimeError("the freeze state could not be written")
        with transaction() as conn:
            conn.executemany("UPDATE variant_syncs SET was_frozen=NULL WHERE id=?", [(row[0],) for row in rows])


def _begin(action: str, number: int, live: bool) -> int:
    """The row of the sync, then the freeze: a crash in between owes a state the world still has."""
    global _active
    from app.models.world import is_world_frozen, set_world_frozen
    with _freeze_lock:
        was = int(is_world_frozen(strict=True)) if live else None
        with transaction() as conn:
            _active = conn.execute("INSERT INTO variant_syncs (action, number, status, was_frozen, started_at) VALUES (?, ?, 'staging', ?, ?)",
                                   (action, number, was, utc_now_iso())).lastrowid
        if live:
            set_world_frozen(True)
    return _active


def _pay() -> None:
    """The sync of this process has nothing more to keep still."""
    global _active
    _active = None
    try:
        settle_freeze()
    except Exception as e:  # noqa: BLE001 — still owed: the next sync or boot tries again
        logger.error("The freeze state from before the sync could not be restored: %s", e)


# --- the base ----------------------------------------------------------------------------------------------------------

class _Export(NamedTuple):
    number: int
    wanted: Wanted
    blobs: Path


def _read_export() -> _Export:
    link = variant.link()
    if link is None:
        raise NoVariant("This world is no variant.")
    for _ in range(ROUNDS):
        try:
            manifest = build_export.read_current(link.base)
            if manifest is None:
                raise BaseUnreachable("The base has no build export at {path}.", path=str(link.base))
            if manifest.get("world_id") != link.base_id:
                raise WrongBase("At {path} lies another world than the base of this variant.", path=str(link.base))
            mine, theirs = engine_stamp(), manifest.get("engine") or {}
            if theirs != mine:
                raise EngineDiffers("The export of the base was written by other code: {base}, this world runs {variant}. Bring both to the same "
                                    "version and write a new build export.", base=_stamp(theirs), variant=_stamp(mine))
            blobs = link.base / build_export.EXPORT_DIR / "blobs"
            return _Export(int(manifest["number"]), wanted(manifest, blobs), blobs)
        except FileNotFoundError:
            continue        # swept: there is a newer one
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise BaseUnreachable("The build export of the base cannot be read: {error}", error=str(e)) from e
    raise BaseUnreachable("The build export of the base is not complete.")


def _stamp(engine: Mapping[str, Any]) -> str:
    return f"{engine.get('schema_version')}/{str(engine.get('fingerprint'))[:12]}"


# --- what is written ---------------------------------------------------------------------------------------------------

class _Rooms:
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
        before = _pieces(known)
        anchors = known.get("anchors") or []
        if entry.get("anchors") and len(anchors) >= before:     # an anchor belongs to the piece at its position
            known["anchors"] = [*anchors[:before], *entry["anchors"]]
        known["quantity"] = before + _pieces(entry)
        add_units(known, int(entry.get(UNITS_KEY) or 0))
        return before

    def take(self, place: str, room: str, item: str, count: int, there: int) -> int:
        """Take back up to ``count`` pieces of what lies there beyond ``there``; how many it were."""
        items = (self.get(place, room) or {}).get("items") or []
        entry = next((e for e in items if isinstance(e, dict) and e.get("item_id") == item), None)
        count = min(count, max(0, _pieces(entry) - there)) if entry else 0
        if count:
            self.changed.add(place)
            take_units(entry, count)
            entry["quantity"] = _pieces(entry) - count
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


def _pieces(entry: Mapping[str, Any]) -> int:
    return int(entry.get("quantity", 1) or 1)


def _move_things(world: World, base: Units, new: Joined, rooms: _Rooms) -> List[Tuple[Unit, Any, Any, Any]]:
    """What players laid into rooms that go, laid down elsewhere: everything beyond what the base put there. For the journal."""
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
            built = int(base.get(("room_item", one, "quantity")) or 1) if ("room_item", one, PRESENT) in base else 0
            laid = _pieces(entry) - built
            unit = (_PIECES, one, "")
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


def _stored_pieces(world: World, ident: str) -> int:
    place, room, item = parts_of("room_item", ident)
    row = next(row for row in world.stored.rows["rooms"] if (row["location_id"], row["id"]) == (place, room))
    return next(_pieces(e) for e in details("rooms", row)["items"] if isinstance(e, dict) and e.get("item_id") == item)


def _bring_back(journal: Journal, rooms: _Rooms) -> None:
    """The other way round, as far as the things still lie where they were laid."""
    for unit in reversed(journal.units):        # last laid, first taken: "there" counts what the earlier ones brought
        if unit[0] != _PIECES:
            continue
        place, room, item = parts_of("room_item", unit[1])
        things, after = journal.before[unit], journal.after.get(unit)
        if rooms.get(place, room) is None:
            continue
        count = _pieces(things)
        if after:
            count = rooms.take(after["place"], after["room"], item, count, after["there"])
        if count:
            back = {**things, "quantity": count}
            if UNITS_KEY in back:
                back[UNITS_KEY] = min(count, back[UNITS_KEY])
            if "anchors" in back:
                back["anchors"] = back["anchors"][:count]
            rooms.lay(place, room, back)


def _patched_file(root: Path, world: World, path: str, old: Any, new: Any) -> List[FileOp]:
    """config.json and world_setup.json: only what changed, everything else in them stays."""
    if old == new:
        return []
    try:
        data = (root / path).read_bytes()
    except FileNotFoundError:
        data = b""
    if (hashlib.sha256(data).hexdigest() if data else "") != world.on_disk.get(path, ""):
        raise _Changed(path)
    raw = json.loads(data) if data else {}
    value = apply.patched(raw, old, new)
    return [FileOp(path, "", world.on_disk.get(path, ""), value)] if value != raw else []


def _left_behind(root: Path, plan: Plan, new: Joined, ops: List[FileOp], hashes: HashCache) -> List[FileOp]:
    """The files of a record that goes which are in no unit: the originals in raw/, what a writer left."""
    from app.models.inventory import is_shared_item
    folders: List[str] = []
    for kind, ident, field in plan.drop:
        if field == PRESENT:
            folders += {"prop": [f"props/{ident}"], "place": [f"locations/{ident}", f"world_gallery/{ident}"]}.get(kind, [])
            if kind == "item" and not is_shared_item(ident):
                folders += [f"{folder}/{ident}" for folder in ("items", "footwear", "jewellery")]
    known = {op.path for op in ops}
    out = []
    for folder in folders:
        for current, _, names in os.walk(root / folder):
            for name in names:
                file = Path(current) / name
                path = file.relative_to(root).as_posix()
                if path in known or path in new.files or path in new.documents or file.is_symlink():
                    continue
                info = file.stat()
                out.append(FileOp(path, "", hashes.of(path, (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino))))
    return out


def _work(root: Path, world: World, plan: Plan, base: Units, known_base: Units, after: Dict[Unit, Any],
          hashes: HashCache, undo: Optional[Journal] = None, answer: Optional[Dict[str, Any]] = None) -> _Work:
    """``base`` is what the plan compared with, ``known_base`` what is stored as B, ``after`` what that says afterwards."""
    units, target = world.units, plan.target(world.units)
    old, new = (join(state, world.stored, known=units) for state in (units, target))
    rooms = _Rooms(new.rows)
    if undo:
        _bring_back(undo, rooms)
    journal = _move_things(world, base, new, rooms)
    things = {unit[1]: _pieces(before) for unit, before, *_ in journal}
    rooms.save()
    ops = apply.file_changes(old, new, world.on_disk)
    ops += _patched_file(root, world, CONFIG, old.config, new.config) + _patched_file(root, world, WORLD_SETUP, old.world_setup, new.world_setup)
    ops += _left_behind(root, plan, new, ops, hashes)
    said = split(new.rows, new.config, new.world_setup, new.walk_bounds, new.settings, {**world.stored.documents, **new.documents},
                 {**new.files, **{path: {"size": 0, "sha256": ""} for path in new.documents}})
    for unit in {*plan.set, *plan.drop, *after}:        # as it is stored: a pick may have got lost, an order completed
        value, before = (target if unit[2].startswith(_FILE_FIELDS) else said).get(unit), units.get(unit)
        if unit[0] == "room_item" and unit[1] in things:        # the units count them as well; they come back once
            left = _stored_pieces(world, unit[1]) - things[unit[1]]
            if left <= 0:
                continue
            if unit[2] == "quantity":
                before = left
            elif unit[2] == "anchors" and isinstance(before, list):
                before = before[:left]
        journal.append((unit, before, value, known_base.get(unit)))
    stale = plan.stale_media + sorted({("item", ident) for kind, ident, field in (*plan.set, *plan.drop) if kind == "item"
                                       and (kind, ident, PRESENT) in units and (kind, ident, PRESENT) in target
                                       and any(name in _IN_PICTURES for name in field.split("."))})
    return _Work(world, plan, new, old, apply.row_changes(old.rows, new.rows), ops, after, journal, stale, answer or {})


# --- carrying it out ---------------------------------------------------------------------------------------------------

def _carry_out(action: str, number: int, compute: Callable[[World], Optional[_Work]], find: Callable[[str], Optional[Path]],
               *, live: bool = True, also: Callable[[sqlite3.Connection], None] = lambda conn: None) -> Optional[Dict[str, Any]]:
    """The steps of the module docstring. None when there is nothing to write."""
    begun = time.monotonic()
    root, conn = get_storage_dir(), get_connection()
    world = read_world(conn, root)
    work = _computed(compute, world)
    if work is None:
        return None
    sync_id = _begin(action, number, live)
    committed = nothing = False
    staging = Staging(root, sync_id, lambda sha: find(sha) or _on_disk(root, world, sha))
    try:
        if live:
            apply.backup(root, sync_id)
        if work is not _AGAIN:
            staging.stage(work.ops)
        with _alone() if live else nullcontext():
            for _ in range(ROUNDS):
                if live:
                    _refuse_open_run()
                now = read_world(conn, root)
                if now != world or work is _AGAIN:
                    world, work = now, _computed(compute, now)
                if work is None:
                    raise _Nothing()
                if work is _AGAIN:
                    continue
                staged = staging.stage(work.ops)
                with _records(work.props) if live else nullcontext():
                    try:
                        people, held = _commit(sync_id, work, staged, also)
                    except _Changed:
                        continue
                    committed = True
                    result = _finish_files(conn, root, sync_id, work.touched, [op.path for op in work.ops], live)
                break
            else:
                raise SyncBusy("The world kept changing. Try again in a moment.")
        if live:        # without the gate: this takes the profile locks of characters, and who holds one may wait at the gate
            _settle_people(work, people)
    except _Nothing:
        nothing = True
        return None
    except BaseException as e:
        if not committed:
            _fail(conn, sync_id, e)
        raise
    finally:
        if not committed:
            staging.drop()
        if live:
            _pay()
        if nothing:
            with transaction() as own:
                own.execute("DELETE FROM variant_syncs WHERE id=? AND was_frozen IS NULL", (sync_id,))
    seconds = round(time.monotonic() - begun, 3)
    logger.info("Variant %s %d (export %d): %s in %.2f s, the database was held for %.3f s", action, sync_id, number, work.plan.counts(), seconds, held)
    return {"id": sync_id, "number": number, "written": True, "counts": work.plan.counts(), "seconds": seconds, "transaction_seconds": round(held, 3),
            "stale_media": [list(one) for one in work.stale_media], **result, **work.answer}


class _Nothing(Exception):
    """At the second look there was nothing left to do."""


_AGAIN = object()       # the world changed while the work was computed


def _computed(compute: Callable[[World], Optional[_Work]], world: World) -> Any:
    try:
        return compute(world)
    except (_Changed, FileNotFoundError):
        return _AGAIN


def _on_disk(root: Path, world: World, sha256: str) -> Optional[Path]:
    return next((root / path for path, sha in world.on_disk.items() if sha == sha256), None)


def _fail(conn: sqlite3.Connection, sync_id: int, error: BaseException) -> None:
    try:
        with transaction() as own:
            own.execute("UPDATE variant_syncs SET status='failed', error=?, finished_at=? WHERE id=?",
                        (str(error) or type(error).__name__, utc_now_iso(), sync_id))
    except sqlite3.Error as e:      # the row stays "staging": the next sync or boot drops it
        logger.error("Sync %d failed, and that could not be written: %s", sync_id, e)


def _commit(sync_id: int, work: _Work, staged: Mapping[str, str], also: Callable[[sqlite3.Connection], None]) -> Tuple[List[str], float]:
    """The one transaction. Who stood in a place that goes, and how long the database was held."""
    conn, stored = get_connection(), work.world.stored
    items = {ident for kind, ident, field in work.plan.drop if (kind, field) == ("item", PRESENT)}
    conn.execute("PRAGMA synchronous=FULL")     # the renames must not outlive the rows
    begun = time.monotonic()
    try:
        with transaction() as conn:
            begun = time.monotonic()
            rows = read_rows(conn)
            if rows != stored.rows or read_settings(conn) != _settings(stored) or items and items & holders(conn, rows["items"]).keys():
                raise _Changed()
            people = _leave(conn, work)
            apply.write_rows(conn, work.rows)
            apply.write_settings(conn, _settings(work.old), _settings(work.new))
            apply.write_base(conn, work.base)
            action = conn.execute("SELECT action FROM variant_syncs WHERE id=?", (sync_id,)).fetchone()[0]
            apply.write_journal(conn, sync_id, work.journal if action != "create" else (), work.ops, staged)
            counts = {**work.plan.counts(), "stale_media": work.stale_media}
            conn.execute("UPDATE variant_syncs SET status='committed', counts=? WHERE id=?", (json.dumps(counts), sync_id))
            also(conn)
        return people, time.monotonic() - begun
    finally:
        conn.execute("PRAGMA synchronous=NORMAL")


def _settings(state: Joined) -> Dict[str, str]:
    return state.settings if state.walk_bounds is None else {**state.settings, "walk.bounds": state.walk_bounds}


def _leave(conn: sqlite3.Connection, work: _Work) -> List[str]:
    """Nobody stands in what goes. Where those of a whole place belong is found out later; until then they stand nowhere, which a boot
    after a crash repairs (belonging.place_unplaced_characters)."""
    from app.models.world import evict_rooms_to_ground
    places = {ident for ident, in work.gone("locations")}
    rooms: Dict[str, List[str]] = {}
    for place, room in work.gone("rooms"):
        if place not in places:
            rooms.setdefault(place, []).append(room)
    for place, gone in rooms.items():
        evict_rooms_to_ground(place, gone)
    people = []
    for place in places:
        people += [name for name, in conn.execute("SELECT character_name FROM character_state WHERE current_location=?", (place,)).fetchall()]
        conn.execute("UPDATE character_state SET current_location='', current_room='', pos_x=NULL, pos_z=NULL, pos_yaw=NULL, pos_session=NULL, "
                     "pos_seq=NULL WHERE current_location=?", (place,))
    return people


def _finish_files(conn: sqlite3.Connection, root: Path, sync_id: int, units: Iterable[Unit], paths: List[str], live: bool) -> Dict[str, Any]:
    """Rename, drop the caches, done. A rename that fails leaves the sync committed: the next one, :func:`finish` or a boot goes on."""
    error = ""
    kept: List[str] = []
    try:
        kept = apply.place_files(conn, root, sync_id)
    except OSError as e:
        error = str(e)
        logger.error("Sync %d: the files are not all in place yet: %s", sync_id, e)
    if live:
        variant_refresh.after(units, paths)
    if error:
        with transaction() as own:
            own.execute("UPDATE variant_syncs SET error=? WHERE id=?", (error, sync_id))
    else:
        apply.set_done(conn, sync_id)
        _forget_older(conn, root)
    return {"kept_files": kept, "unfinished": error}


def _forget_older(conn: sqlite3.Connection, root: Path) -> None:
    """Only the newest sync can be undone: the values and files of the others go. That they touched something stays known."""
    newest = _undoable(conn)
    with transaction() as own:
        own.execute("UPDATE variant_undo SET before=NULL, after=NULL, base_before=NULL WHERE sync_id IS NOT ? "
                    "AND (before IS NOT NULL OR after IS NOT NULL OR base_before IS NOT NULL)", (newest,))
    folder = root / variant.WORK_DIR / apply.UNDO
    for old in folder.iterdir() if folder.is_dir() else ():
        if old.name != str(newest):
            shutil.rmtree(old, ignore_errors=True)


def _undoable(conn: sqlite3.Connection) -> Optional[int]:
    row = conn.execute("SELECT id, action, status FROM variant_syncs WHERE status IN ('committed', 'done', 'undone') ORDER BY id DESC LIMIT 1").fetchone()
    return row[0] if row and tuple(row[1:]) == ("sync", "done") else None


def _settle_people(work: _Work, people: List[str]) -> None:
    """What deleting a place by hand does to who knew it or stood there; and spots for things that lie elsewhere now. The sync is
    done: whatever fails here is logged."""
    from app.core.belonging import place_where_they_belong
    from app.core.item_placement import backfill_anchors, repair_anchors
    from app.models.world import get_location_by_id, purge_location_references, upsert_location
    try:
        places = {ident for ident, in work.gone("locations")}
        if places:
            purge_location_references(places)
        for name in people:
            place_where_they_belong(name)
        for ident in variant_refresh.places_in(work.touched) - places:
            there = get_location_by_id(ident)
            if there and repair_anchors(there):         # a table with something on it may be gone
                upsert_location(there, sync_world=False)
        for unit, *_ in work.journal:
            if unit[0] == _PIECES:
                backfill_anchors(parts_of("room_item", unit[1])[-1])
    except Exception as e:  # noqa: BLE001
        logger.error("After the sync: people and things could not all be settled: %s", e, exc_info=True)


def finish() -> bool:
    """Carry on with a sync whose files are not all in place; False without one. OSError when it still does not work."""
    with _one_at_a_time():
        return _finish()


def _finish() -> bool:
    root, conn = get_storage_dir(), get_connection()
    sync_id = apply.unfinished(conn)
    if sync_id is None:
        return False
    units = [unit for unit in apply.read_journal(conn, sync_id).units if unit[0] != _PIECES]
    paths = [path for path, in conn.execute("SELECT path FROM variant_files WHERE sync_id=?", (sync_id,)).fetchall()]
    with _alone(), _records({path.split("/")[1] for path in paths if path.startswith("props/")}):
        error = _finish_files(conn, root, sync_id, units, paths, live=True)["unfinished"]
    if error:
        raise OSError(error)
    return True


def _clear_the_way() -> None:
    """What an earlier sync left: files on their way, a broken start, a freeze."""
    _refuse_open_run()
    try:
        _finish()
    except OSError as e:
        raise SyncBusy("The files of the last sync are not all in place yet: {error}", error=str(e)) from e
    if apply.drop_staged(get_connection(), get_storage_dir(), "broken off"):
        shutil.rmtree(get_storage_dir() / variant.WORK_DIR / apply.STAGING, ignore_errors=True)
    settle_freeze()


# --- what the page and the ticker call ---------------------------------------------------------------------------------

def _hashes() -> HashCache:
    root = get_storage_dir()
    return HashCache(root, root / variant.WORK_DIR / "hashes.json")


def _take_over(action: str, live: bool) -> Dict[str, Any]:
    for _ in range(ROUNDS):
        export, hashes = _read_export(), _hashes()

        def compute(world: World) -> Optional[_Work]:
            base = apply.read_base(get_connection())
            plan = make_plan(base, export.wanted, world.units, world.in_use)     # noqa: B023 — called in this round
            return None if plan.empty else _work(get_storage_dir(), world, plan, base, base, plan.base, hashes)      # noqa: B023

        def find(sha256: str) -> Optional[Path]:
            blob = export.blobs / sha256         # noqa: B023
            return blob if blob.is_file() else None

        try:
            result = _carry_out(action, export.number, compute, find, live=live)
        except Swept:
            continue
        except ValueError as e:         # a blob that is not what its name says
            raise BaseUnreachable("The build export of the base cannot be read: {error}", error=str(e)) from e
        if result is None:
            _note_number(export.number)
            return {"number": export.number, "written": False, "counts": Plan({}, set(), {}, [], [], [], [], []).counts(), "seconds": 0.0}
        return result
    raise BaseUnreachable("The build export of the base is not complete.")


#: The world and the export that was found to change nothing there: nothing is written for it.
_seen: Tuple[Optional[Path], int] = (None, 0)


def _note_number(number: int) -> None:
    global _seen
    _seen = (get_storage_dir(), number)


def sync() -> Dict[str, Any]:
    """Take over what is new in the base. Blocks: not on the event loop, and not inside the gate."""
    with _one_at_a_time():
        _clear_the_way()
        return _take_over("sync", live=True)


def fill() -> Dict[str, Any]:
    """The first sync of a new variant, in a process of its own: an initialised database, variant.json, and no server."""
    with _one_at_a_time():
        if apply.read_base(get_connection()):
            raise SyncBusy("This variant is filled already.")
        return _take_over("create", live=False)


def undo() -> Dict[str, Any]:
    """Take the newest sync back, once, and switch the automatic off, which would take everything over again."""
    with _one_at_a_time():
        _clear_the_way()
        root, conn = get_storage_dir(), get_connection()
        sync_id = _undoable(conn)
        if sync_id is None:
            raise NothingToUndo("There is no sync that could be undone.")
        journal, hashes = apply.read_journal(conn, sync_id), _hashes()
        files = conn.execute("SELECT path, sha256, before_sha256 FROM variant_files WHERE sync_id=? AND state='done'", (sync_id,)).fetchall()
        folder = root / variant.WORK_DIR / apply.UNDO / str(sync_id)
        saved = {before: folder / path for path, _, before in files if before}
        link = variant.link()
        before = conn.execute("SELECT number FROM variant_syncs WHERE id<? AND status='done' ORDER BY id DESC LIMIT 1",
                              (sync_id,)).fetchone()

        def compute(world: World) -> _Work:
            plan, base = _undo_plan(journal, world)
            target = plan.target(world.units)
            known = apply.read_base(get_connection())
            back = [unit for unit in journal.units if unit[0] != _PIECES]
            kept = {unit for unit in back if unit[0] not in CACHES and not same(unit, target.get(unit), journal.before.get(unit))}
            answer = {"restored": len({unit[:2] for unit in back} - {unit[:2] for unit in kept}), "kept": _named(kept, world.units, target)}
            work = _work(root, world, plan, base, known, {unit: journal.base_before.get(unit) for unit in back if unit not in kept},
                         hashes, journal, answer)
            there = {op.path for op in work.ops} | work.new.files.keys() | work.new.documents.keys()
            lost = [FileOp(path, was, "") for path, now, was in files if not now and was and path not in there and not (root / path).exists()
                    and _owner_is_there(path, work.new)]
            return work._replace(ops=[*work.ops, *lost])

        def find(sha256: str) -> Optional[Path]:
            for file in (saved.get(sha256), link.base / build_export.EXPORT_DIR / "blobs" / sha256 if link else None):
                if file is not None and file.is_file():
                    return file
            return None

        def also(own: sqlite3.Connection) -> None:
            own.execute("UPDATE variant_syncs SET status='undone' WHERE id=?", (sync_id,))
            own.execute("INSERT INTO world_kv (key, value) VALUES (?, '0') ON CONFLICT(key) DO UPDATE SET value='0'", (AUTOMATIC,))

        try:
            result = _carry_out("undo", before[0] if before else 0, compute, find, also=also)
        except (Swept, ValueError) as e:
            raise BaseUnreachable("The files from before the sync are not there any more: {error}", error=str(e)) from e
        _note_number(0)
        return result


def _undo_plan(journal: Journal, world: World) -> Tuple[Plan, Units]:
    """B' = the world as the sync left it, N' = as it was before, V = now; what the sync did not touch is the same on all sides."""
    base, new = dict(world.units), dict(world.units)
    for unit in journal.units:
        if unit[0] == _PIECES:
            continue
        for side, said in ((base, journal.after), (new, journal.before)):
            if unit in said:
                side[unit] = said[unit]
            else:
                side.pop(unit, None)
    # What came with the sync goes again, unless somebody put something of their own to it: then that is no part of B' and N'.
    came = {unit[:2] for unit in journal.units if unit[2] == PRESENT and unit in journal.after and unit not in journal.before}
    known = set(journal.units)

    def in_what_came(one: Optional[Object]) -> bool:
        while one is not None:
            if one in came:
                return True
            one = parent_of(*one)
        return False

    if came:
        points = {source for target, sources in references(world.units).items() if in_what_came(target) for source in sources}
        for unit in world.units:
            if unit not in known and (in_what_came(unit[:2]) or unit[:2] in points and unit[2] != PRESENT):
                base.pop(unit, None)
                new.pop(unit, None)
    return make_plan(base, Wanted(new, frozenset()), world.units, world.in_use), base


def _owner_is_there(path: str, new: Joined) -> bool:
    folder, owner = path.split("/")[:2]
    if folder == "props":
        return f"props/{owner}/sidecar.json" in new.documents
    return any(row["id"] == owner for row in new.rows["locations" if folder in ("locations", "world_gallery") else "items"])


# --- saying it ---------------------------------------------------------------------------------------------------------

def _name(one: Object, *states: Units) -> str:
    kind, ident = one
    for state in states:
        for field in ("name", "label", "meta.name", "doc.name", "meta.label", "title", "text"):
            value = state.get((kind, ident, field))
            if isinstance(value, str) and value.strip():
                return value.strip()
    return parts_of(kind, ident)[-1]


def _named(units: Iterable[Unit], *states: Units) -> List[Dict[str, Any]]:
    """One entry per object: {kind, id, name, inside, fields}. ``inside`` names what it lies in, from the outside in."""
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
        out.append({"kind": one[0], "id": one[1], "name": _name(one, *states), "inside": inside, "fields": sorted(names)})
    return out


def _items(plan: Plan, variant_units: Units, new: Units) -> List[Dict[str, Any]]:
    """What a sync would do and what it leaves alone, for a page to show."""
    states = (variant_units, new)

    def outermost(units: Iterable[Unit]) -> List[Unit]:
        there = {unit[:2] for unit in units if unit[2] == PRESENT}
        return [(*one, PRESENT) for one in there if parent_of(*one) not in there]

    whole = {unit[:2] for unit in (*plan.set, *plan.drop) if unit[2] == PRESENT}
    out = []
    for change, units in (("new", outermost(plan.set)), ("changed", [u for u in (*plan.set, *plan.drop) if u[:2] not in whole]),
                          ("deleted", outermost(plan.drop)), ("own", plan.own), ("only_here", [(*one, PRESENT) for one in plan.added]),
                          ("hidden", [(*one, PRESENT) for one in plan.hidden]), ("stale_media", [(*one, PRESENT) for one in plan.stale_media])):
        out += [{"change": change, **entry} for entry in _named(units, *states)]
    for conflict in plan.conflicts:
        out += [{"change": "conflict", **entry, "reason": conflict.reason, "base": conflict.base, "new": conflict.new, "variant": conflict.variant}
                for entry in _named([conflict[:3]], *states)]
    return out


def preview() -> Dict[str, Any]:
    """What :func:`sync` would do now. Writes nothing but the hash cache."""
    export = _read_export()
    world = read_world(get_connection(), get_storage_dir())
    plan = make_plan(apply.read_base(get_connection()), export.wanted, world.units, world.in_use)
    return {"number": export.number, "counts": plan.counts(), "items": _items(plan, world.units, export.wanted.units)}


def automatic() -> bool:
    """Whether a new export of the base is taken over by itself. On until somebody switches it off."""
    from app.models.world import get_world_setting
    return get_world_setting(AUTOMATIC, "1") != "0"


def set_automatic(on: bool) -> None:
    with transaction() as conn:
        conn.execute("INSERT INTO world_kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (AUTOMATIC, "1" if on else "0"))


def status() -> Dict[str, Any]:
    """Where this variant stands; cheap enough to ask every few seconds, and it never raises because of the base."""
    link, conn = variant.link(), get_connection()
    if link is None:
        raise NoVariant("This world is no variant.")
    rows = [dict(zip(("id", "action", "number", "status", "counts", "error", "started_at", "finished_at"), tuple(row))) for row in conn.execute(
        "SELECT id, action, number, status, counts, error, started_at, finished_at FROM variant_syncs ORDER BY id DESC LIMIT 1").fetchall()]
    for row in rows:
        row["counts"] = json.loads(row["counts"])
        row["stale_media"] = row["counts"].pop("stale_media", [])
    taken = conn.execute("SELECT number FROM variant_syncs WHERE status IN ('committed', 'done') ORDER BY id DESC LIMIT 1").fetchone()
    try:
        offered, problem = build_export.current_number(link.base), ""
        if not offered:
            problem = "no export"
    except (OSError, ValueError, TypeError) as e:
        offered, problem = 0, str(e)
    return {"base": str(link.base), "base_id": link.base_id, "name": link.name, "created_at": link.created_at, "automatic": automatic(),
            "running": _running.locked(), "last": rows[0] if rows else None, "number": max(taken[0] if taken else 0, _seen[1] if _seen[0] == get_storage_dir() else 0),
            "base_number": offered, "base_problem": problem, "undoable": _undoable(conn) is not None, "unfinished": apply.unfinished(conn) is not None}
