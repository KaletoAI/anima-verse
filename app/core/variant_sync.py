"""The sync of a world variant: take over what the base built, and say what would happen.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. What changes is decided in core.variant_plan, how rows and files get
into the world in core.variant_apply, which caches go in core.variant_refresh, the freeze is core.variant_freeze. Here is the order of it
all and who waits for whom.

    nothing blocked    read the export and the world, plan; freeze; copy the database; copy the new files and check them
    the gate closed    look again and plan again, copy what is new since; one transaction; rename the files; drop the caches
    the gate open      people and their things; the freeze state the admin had

* **The base is only read**: its current export and the blobs of that. Never its database, never a write below it.
* **The plan that counts is the second one**, made while no writer of the build can be at work. Inside the transaction the rows must still
  be the ones it saw: items lie in the rows of the rooms, and players move them without the gate. Otherwise once more.
* **The freeze** is owed from before it begins (``variant_syncs.was_frozen``) until it is paid. An admin who freezes or thaws the world
  meanwhile changes what is owed (core.variant_freeze).
* **People and their things.** Who stands in a room that goes is put on the ground, who stands in a place that goes where they belong.
  What players laid there goes along: to the ground, or into the nearest place that stays. Undo brings it back. The commit owes this too
  (``variant_syncs.unsettled``), until all of it is done: at the end of the sync, else at the next boot or sync (:func:`_settle_owed`). As long
  as files are missing it stays owed: with them in place it is done once more.
* **Characters** (core.variant_characters). What an admin released comes with it, and who is not vouched for any more is retired in the same transaction, also
  when there is nothing else to write. Whoever holds the lock of a profile may wait at the gate. So the gate opens again when one of those locks is
  not free, and all of it is tried anew. What somebody brings along is handed out after the gate, like the rest of what is owed.
* **What is parked** (core.variant_parked) is noted in the same transaction that takes its room away.
* **Undo** is a sync as well (core.variant_undo).
* **Decisions** of an admin about conflicts and deviations come with the sync that carries them out, and go with its undo (core.variant_decide).
* **A new world** (:func:`fill`) goes the same way with nothing on both other sides, in a process without a server: no freeze, no gate.
* **The migrations of a boot** change what is stored without anybody having decided anything: core.variant_boot.

Locks, in this order: gate → world_write_lock → rules.layer_lock → item_write_lock → the profiles of the characters touched, sorted, then their soul files
(for a moment only, all or none) → the author mutex of every prop touched, sorted → config._LOCK → stat_rules → transaction. While the gate is held none of the locks of the media builders is taken (core.write_gate).
"""
import hashlib
import json
import os
import sqlite3
import threading
import time
from collections import Counter
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from app.core import (build_export, variant, variant_apply as apply, variant_characters as characters, variant_freeze, variant_gate, variant_parked, variant_refresh,
                      variant_release, world_partition as partition)
from app.core.build_names import Refusal
from app.core.build_state import HashCache, Moved, holders, read_rows, read_settings
from app.core.db import get_connection, transaction
from app.core.engine_stamp import engine_stamp
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.timeutils import utc_now_iso
from app.core.variant_apply import CONFIG, WORLD_SETUP, FileOp, Journal, Staging, Swept
from app.core.variant_decide import Decided, Decision, decide
from app.core.variant_freeze import RunOpen, SyncBusy
from app.core.variant_names import named
from app.core.variant_paths import check_manifest, is_hash, is_safe, remove_tree, way_is_open
from app.core.variant_plan import Plan, Wanted, World, make_plan, read_world, wanted
from app.core.variant_things import PERSON, PIECES, Rooms, bring_back, move_things, of_play, pieces, stored_pieces
from app.core.variant_units import (FILES, IMAGE, LOOSE_FILE, ORDER, PRESENT, RECORDS, Joined, Object, Unit, Units, join, object_id,
                                    parent_of, parts_of, same, split)
from app.core.write_gate import GateBusy, applies, exclusive, writing

logger = get_logger("variant_sync")

#: How often a sync starts over because the world or the export changed under it.
ROUNDS = 3
#: How long it waits for the writers inside, and then for each lock.
WAIT_S = 15.0
#: How long, with the gate closed, for the lock of a character. Who holds it may be waiting at the gate.
CHARACTER_S = 2.0
AUTOMATIC = "variant.automatic"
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


class SyncRunning(SyncBusy):
    """Another one is at work; it ends by itself."""


class NothingToUndo(Refusal):
    """There is no sync that could be undone."""


class OtherEngine(NothingToUndo):
    """Another version of the program wrote what an undo would write back, and a migration may have changed how that is stored."""

    def __init__(self) -> None:
        super().__init__("The program was updated since the last sync, so that sync cannot be undone any more.")


class _Changed(Exception):
    """The world is not the one the plan saw."""


class _Held(Exception):
    """Somebody has the lock of a character and may be waiting for the gate."""


class _OthersReleased(Swept):
    """An admin released or took back a character since the export was read."""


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
    decided: bool = False                               # an admin decided something for it
    people: characters.People = characters.People()

    def counts(self) -> Dict[str, int]:
        """What changes, as the journal says it, and beside it what the plan leaves alone."""
        said = Journal({u: before for u, before, *_ in self.journal if before is not None}, {u: after for u, _, after, _ in self.journal if after is not None},
                       {}, [u for u, *_ in self.journal])
        done = carried_out(said).counts()
        return {**self.plan.counts(), **{name: done[name] for name in ("new", "changed", "deleted")}}

    @property
    def only_notes(self) -> bool:
        """Whether the world is as the base has it already, and only B has to learn that."""
        return not (self.decided or self.ops or any(self.rows.values()) or _settings(self.old) != _settings(self.new)
                    or any(before != after for _, before, after, _ in self.journal))

    @property
    def touched(self) -> Set[Unit]:
        return {*self.plan.set, *self.plan.drop}

    @property
    def rewritten(self) -> Set[Unit]:
        """What the rows that are written or go are about, for the caches. More than :attr:`touched`: an object shows a prop variant by its position, and
        that changes with the variants of its prop."""
        out: Set[Unit] = set()
        for table, (written, gone) in self.rows.items():
            kind, keys = ("room", ("location_id", "id")) if table == "rooms" else RECORDS[table][:2]
            out |= {(kind, object_id(*map(str, key)), PRESENT) for key in (*(tuple(row[name] for name in keys) for row in written), *gone)}
        return out

    @property
    def props(self) -> List[str]:
        return sorted({parts_of(kind, ident)[0] for kind, ident, _ in self.touched if kind in ("prop", "prop_variant")}
                      | {op.path.split("/")[1] for op in self.ops if op.path.startswith("props/")})

    @property
    def characters(self) -> Set[str]:
        """Of whom something is written: a row or a file."""
        return {*self.people.names, *variant_refresh.characters_in((), [op.path for op in self.ops])}

    def gone(self, table: str) -> List[Tuple]:
        return self.rows.get(table, ((), []))[1]


# --- one at a time -----------------------------------------------------------------------------------------------------

_running = threading.Lock()


@contextmanager
def _one_at_a_time() -> Iterator[None]:
    if not _running.acquire(blocking=False):
        raise SyncRunning("Another sync is running.")
    try:
        yield
    finally:
        variant_freeze.none_at_work()
        _running.release()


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


@contextmanager
def _of_characters(names: Iterable[str]) -> Iterator[None]:
    """The locks of these profiles and of their soul files, all or none; inside :func:`_alone`. _Held when one is not free in a moment."""
    from app.core.keyed_lock import keyed_lock
    from app.core.soul_sections import SECTION_FILE_MAP
    from app.models.character import get_character_dir
    names = sorted(names)
    texts = {str(path) for name in names for below in SECTION_FILE_MAP.values() for path in (get_character_dir(name) / below, (get_character_dir(name) / below).resolve())}
    with ExitStack() as stack:
        for lock in (*(keyed_lock("character_profile", name) for name in names), *(keyed_lock("soul_file", path) for path in sorted(texts))):
            if not lock.acquire(timeout=CHARACTER_S):
                raise _Held()
            stack.callback(lock.release)
        yield


def _with_the_gate_closed(step: Callable[[], Any], live: bool = True) -> Any:
    """``step()`` inside :func:`_alone`; once more, after the gate was open for a moment, when somebody holds a character."""
    for left in reversed(range(ROUNDS)):
        try:
            with _alone() if live else nullcontext():
                return step()
        except _Held:
            if left:
                time.sleep(0.2)
    raise SyncBusy("The world is being written to. Try again in a moment.")


def _engine() -> str:
    return json.dumps(engine_stamp(), sort_keys=True)


# --- the base ----------------------------------------------------------------------------------------------------------

class Export(NamedTuple):
    """``released``: whose release it was read with (variant_release.coming)."""
    number: int
    world_id: str
    wanted: Wanted
    blobs: Path
    markers: Mapping[str, Mapping[str, Optional[str]]]
    released: Mapping[str, str] = {}


def _read_export() -> Export:
    link = variant.link()
    if link is None:
        raise NoVariant("This world is no variant.")
    export = read_export(link.base, link.base_id, variant_release.coming())
    taken = tuple((name, variant_release.NAME_TAKEN) for name in variant_release.name_taken())
    return export._replace(wanted=export.wanted._replace(blocked=(*export.wanted.blocked, *taken)))


def read_export(base: Path, base_id: Optional[str] = None, released: Mapping[str, str] = {}) -> Export:
    """The current export of the world in ``base``, which has to be the one with this id, with the released characters. A Refusal
    when this code cannot take it over."""
    for _ in range(ROUNDS):
        try:
            manifest = build_export.read_current(base)
            if manifest is None:
                raise BaseUnreachable("The base has no build export at {path}.", path=str(base))
            if base_id is not None and manifest.get("world_id") != base_id:
                raise WrongBase("At {path} lies another world than the base of this variant.", path=str(base))
            mine, theirs = engine_stamp(), manifest.get("engine") or {}
            if theirs != mine:
                raise EngineDiffers("The export of the base was written by other code: {base}, this world runs {variant}. Bring both to the same "
                                    "version and write a new build export.", base=_stamp(theirs), variant=_stamp(mine))
            check_manifest(manifest)
            blobs = base / build_export.EXPORT_DIR / "blobs"
            return Export(int(manifest["number"]), manifest["world_id"], wanted(manifest, blobs, released.keys()), blobs, manifest["markers"], released)
        except FileNotFoundError:
            continue        # swept: there is a newer one
        except build_export.OlderFormat as e:
            raise BaseUnreachable(variant_release.OLDER_EXPORT) from e
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:      # anything may stand in a file of another world
            raise BaseUnreachable("The build export of the base cannot be read: {error}", error=str(e)) from e
    raise BaseUnreachable("The build export of the base is not complete.")


def _stamp(engine: Mapping[str, Any]) -> str:
    return f"{engine.get('schema_version')}/{str(engine.get('fingerprint'))[:12]}"


# --- what is written ---------------------------------------------------------------------------------------------------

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
        if not is_safe(f"{folder}/x") or not way_is_open(root, f"{folder}/x"):
            logger.warning("Sync: %s stays, it is no folder of its own", folder)
            continue
        for current, _, names in os.walk(root / folder):
            for name in names:
                file = Path(current) / name
                path = file.relative_to(root).as_posix()
                if path in known or path in new.files or path in new.documents or file.is_symlink():
                    continue
                info = file.stat()
                out.append(FileOp(path, "", hashes.of(path, (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino))))
    return out


def _built(units: Units) -> Units:
    """Without the characters, who lie in no table and file of the build."""
    return {unit: value for unit, value in units.items() if unit[0] != characters.KIND}


def _work(root: Path, world: World, plan: Plan, base: Units, known_base: Units, after: Dict[Unit, Any], hashes: HashCache, undo: Optional[Journal] = None,
          answer: Optional[Dict[str, Any]] = None, *, people: characters.People = characters.People(), files: characters.Changes = characters.Changes([], {}),
          known_files: Mapping[str, Any] = MappingProxyType({})) -> _Work:
    """``base`` is what the plan compared with, ``known_base`` what is stored as B, ``after`` what that says afterwards; ``files`` those of characters,
    ``known_files`` what is stored about the carried ones."""
    units, target = world.units, plan.target(world.units)
    old, new = (join(_built(state), world.stored, known=_built(units)) for state in (units, target))
    rooms = Rooms(new.rows)
    taken = bring_back(undo, world, rooms) if undo else {}
    journal = move_things(world, base, new, rooms, taken)
    things = Counter(taken)
    things.update({unit[1]: pieces(before) for unit, before, *_ in journal})
    rooms.save()
    ops = apply.file_changes(old, new, world.on_disk)
    ops += _patched_file(root, world, CONFIG, old.config, new.config) + _patched_file(root, world, WORLD_SETUP, old.world_setup, new.world_setup)
    ops += _left_behind(root, plan, new, ops, hashes)
    documents = {path: document for path, document in world.stored.documents.items() if path in new.files}       # what goes says nothing any more
    said = split(new.rows, new.config, new.world_setup, new.walk_bounds, new.settings, {**documents, **new.documents},
                 {**new.files, **{path: {"size": 0, "sha256": ""} for path in new.documents}})
    # An order says where an undo puts what goes from it, although the sync does not change it.
    above = {parent_of(*unit[:2]) for unit in plan.drop if unit[2] == PRESENT}
    orders = {unit for unit in units if unit[2].endswith(ORDER) and unit[:2] in above and (*unit[:2], PRESENT) not in plan.drop}
    for unit in {*plan.set, *plan.drop, *after, *orders}:       # as it is stored: a pick may have got lost, an order completed
        value, before = (target if unit[0] == characters.KIND or unit[2].startswith(_FILE_FIELDS) else said).get(unit), units.get(unit)
        if unit[0] == "room_item" and unit[1] in things:        # the units count them as well; they come back once
            left = stored_pieces(world, unit[1]) - things[unit[1]]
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
    journal += [(unit, None, None, known_files.get(unit[1])) for unit in files.base]
    return _Work(world, plan, new, old, apply.row_changes(old.rows, new.rows), [*ops, *files.ops], {**after, **files.base}, journal, stale, answer or {}, people=people)


# --- carrying it out ---------------------------------------------------------------------------------------------------

def _carry_out(action: str, number: int, compute: Callable[[World], Optional[_Work]], find: Callable[[str], Optional[Path]],
               *, live: bool = True, also: Callable[[sqlite3.Connection], Optional[List[variant_gate.Change]]] = lambda conn: None,
               released: Optional[Mapping[str, str]] = None, run_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The steps of the module docstring. None when there is nothing to write. ``released``: whose release the work was computed with, None when it asks
    for none. ``run_id``: the World Dev run that does this. ``also`` writes in the same transaction, and says who was retired or came back by that."""
    begun = time.monotonic()
    root, conn = get_storage_dir(), get_connection()
    world = read_world(conn, root)
    work = _computed(compute, world)
    if work is None:
        return None
    if live:        # who writes and does not leave is known before the world is frozen and copied
        with _alone():
            pass
    sync_id = variant_freeze.begin(action, number, _engine(), live, run_id)
    committed = nothing = False
    settled: List[variant_gate.Change] = []
    missing: List[Dict[str, str]] = []

    def look_for(sha256: str) -> Optional[Path]:
        return find(sha256) or _on_disk(root, world, sha256)

    def exchange() -> Tuple[float, Dict[str, Any]]:
        nonlocal world, work, committed
        for _ in range(ROUNDS):
            if live:
                variant_freeze.refuse_open_run(run_id)
            now = read_world(conn, root)
            if now != world or work is _AGAIN:
                world, work = now, _computed(compute, now)
            if work is None:
                raise _Nothing()
            if work is _AGAIN:
                continue
            staged = staging.stage(work.ops)
            with _of_characters(work.characters) if live else nullcontext(), _records(work.props) if live else nullcontext():
                try:
                    held, settled[:] = _commit(sync_id, work, staged, also, released)
                except (_Changed, Moved):
                    continue
                committed = True
                return held, _finish_files(conn, root, sync_id, work.touched | work.rewritten, [op.path for op in work.ops], live)
        raise SyncBusy("The world kept changing. Try again in a moment.")

    staging = Staging(root, sync_id, look_for)
    try:
        if work is not _AGAIN:
            apply.check_space(root, work.ops, look_for)
        if live:
            apply.backup(root, sync_id)
        if work is not _AGAIN:
            staging.stage(work.ops)
        held, result = _with_the_gate_closed(exchange, live)
    except _Nothing:
        nothing = True
        return None
    except BaseException as e:
        committed = committed or _counts(root, sync_id)
        if not committed:
            _fail(conn, sync_id, e)
        raise
    finally:
        try:
            if not committed:
                staging.drop()
            if live:
                apply.sweep_backups(root, sync_id, committed)
            if live and committed:      # without the gate: this takes the profile locks of characters, and who holds one may wait at the gate
                variant_gate.finish(settled, quiet=True)
                characters.forget_expressions(work.characters)
                missing = _settle_all()
        finally:
            if live:
                variant_freeze.pay()
        if nothing:
            with transaction() as own:
                own.execute("DELETE FROM variant_syncs WHERE id=? AND was_frozen IS NULL", (sync_id,))
    seconds = round(time.monotonic() - begun, 3)
    logger.info("Variant %s %d (export %d): %s in %.2f s, the database was held for %.3f s", action, sync_id, number, work.counts(), seconds, held)
    _note_number(number if action != "undo" else 0, released or {}, work.people.named)
    return {"id": sync_id, "number": number, "written": action != "sync" or not work.only_notes or bool(settled), "counts": work.counts(),
            "seconds": seconds, "transaction_seconds": round(held, 3), **_about(work.people, missing),
            "stale_media": [list(one) for one in work.stale_media], "homeless": homeless() if live else [], **result, **work.answer}


def _about(people: characters.People, missing: Sequence[Mapping[str, str]]) -> Dict[str, Any]:
    """What an answer says about characters. ``missing``: what one brought along names and this world does not have, until an admin has seen it, or ``place`` when nothing says where
    one of them belongs; {name, what, id}. Who was deleted here is not ``blocked``. ``not_here``: the
    names in ``blocked`` that have not come."""
    away, came = variant_release.deleted_here(), variant_release.arrived()
    return {"arrived": sorted(people.arriving), "blocked": [{"name": name, "reason": reason} for name, reason in people.blocked or () if name not in away], "missing": list(missing),
            "not_here": [name for name, _ in people.blocked or () if name not in came]}


class _Nothing(Exception):
    """At the second look there was nothing left to do."""


_AGAIN = object()       # the world changed while the work was computed


def _computed(compute: Callable[[World], Optional[_Work]], world: World) -> Any:
    try:
        return compute(world)
    except (_Changed, Moved, FileNotFoundError):
        return _AGAIN


def _on_disk(root: Path, world: World, sha256: str) -> Optional[Path]:
    return next((root / path for path, sha in world.on_disk.items() if sha == sha256), None)


def _counts(root: Path, sync_id: int) -> bool:
    """Whether the database says this sync is committed; also when it cannot be asked, for then nothing may be thrown away."""
    try:
        own = sqlite3.connect(root / apply.DB_NAME, timeout=30)     # the one of this thread may be in the middle of a transaction
        try:
            row = own.execute("SELECT status FROM variant_syncs WHERE id=?", (sync_id,)).fetchone()
            return row is not None and row[0] != "staging"
        finally:
            own.close()
    except sqlite3.Error as e:
        logger.error("Sync %d broke off, and whether it counts could not be read: %s", sync_id, e)
        return True


def _fail(conn: sqlite3.Connection, sync_id: int, error: BaseException) -> None:
    try:
        with transaction() as own:
            own.execute("UPDATE variant_syncs SET status='failed', error=?, finished_at=? WHERE id=?",
                        (apply.error_text(error), utc_now_iso(), sync_id))
    except sqlite3.Error as e:      # the row stays "staging": the next sync or boot drops it
        logger.error("Sync %d failed, and that could not be written: %s", sync_id, e)


def _commit(sync_id: int, work: _Work, staged: Mapping[str, str], also: Callable[[sqlite3.Connection], Optional[List[variant_gate.Change]]],
            released: Optional[Mapping[str, str]]) -> Tuple[float, List[variant_gate.Change]]:
    """The one transaction; how long the database was held, and what variant_gate.finish() has to do."""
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
            if released is not None and variant_release.coming() != released:
                raise _OthersReleased()
            people = _leave(conn, work)
            apply.write_rows(conn, work.rows)
            apply.write_settings(conn, _settings(work.old), _settings(work.new))
            apply.write_base(conn, work.base)
            action = conn.execute("SELECT action FROM variant_syncs WHERE id=?", (sync_id,)).fetchone()[0]
            if action == "sync" and work.only_notes:
                action = "follow"
            apply.write_journal(conn, sync_id, (*work.journal, *people) if action in ("sync", "undo") else (), work.ops, staged)
            variant_parked.park(conn, sync_id, named([(*one, PRESENT) for one in work.plan.parked], work.world.units), stored.rows, work.world.units)
            counts = {**work.counts(), "stale_media": work.stale_media}
            conn.execute("UPDATE variant_syncs SET action=?, status='committed', counts=?, unsettled=? WHERE id=?",
                         (action, json.dumps(counts), int(action in ("sync", "undo")), sync_id))
            written = characters.write(conn, get_storage_dir(), work.people, _hashes(), work.characters)
            settled = [*_settle_people_of(conn, written, work.people), *(also(conn) or ())]
            settled += variant_gate.one_stands(conn, sorted({*written, *variant_release.arrived()}), settled, work.people.leaders_before)
        return time.monotonic() - begun, settled
    finally:
        try:
            conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error as e:      # slower from now on, and no reason to call a committed sync a failed one
            logger.warning("The database stays at synchronous=FULL: %s", e)


def _settle_people_of(conn: sqlite3.Connection, written: Iterable[str], people: characters.People) -> List[variant_gate.Change]:
    """Give everybody who came from the base the status the gate allows, also who was not written: whose body one is in the base may have changed, and its own row
    says that already."""
    if people.blocked is not None:
        variant_release.note_blocks(conn, people.blocked, people.named)
    names = dict.fromkeys([*written, *sorted(variant_release.arrived())])
    return [change for name in names for change in variant_gate.settle_on(conn, name)]


def _settings(state: Joined) -> Dict[str, str]:
    return state.settings if state.walk_bounds is None else {**state.settings, "walk.bounds": state.walk_bounds}


def _leave(conn: sqlite3.Connection, work: _Work) -> List[Tuple[Unit, Any, Any, Any]]:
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
        people += [((PERSON, name, ""), place, None, None) for name, in conn.execute("SELECT character_name FROM character_state WHERE current_location=?", (place,)).fetchall()]
        conn.execute("UPDATE character_state SET current_location='', current_room='', pos_x=NULL, pos_z=NULL, pos_yaw=NULL, pos_session=NULL, "
                     "pos_seq=NULL WHERE current_location=?", (place,))
    return people


def _finish_files(conn: sqlite3.Connection, root: Path, sync_id: int, units: Iterable[Unit], paths: List[str], live: bool) -> Dict[str, Any]:
    """Rename, drop the caches, done. What fails leaves the sync committed: the next one, :func:`finish` or
    a boot goes on. The rows are written, so the caches go in any case."""
    kept: List[str] = []
    try:
        try:
            kept = apply.place_files(conn, root, sync_id)
        finally:
            if live:
                variant_refresh.after(units, paths)
        apply.set_done(conn, sync_id)
    except Exception as e:  # noqa: BLE001 — the sync counts, whatever it is: saying it failed would be wrong
        error = str(e) or type(e).__name__
        logger.error("Sync %d: the files are not all in place yet: %s", sync_id, error, exc_info=not isinstance(e, (OSError, sqlite3.Error)))
        try:
            kept = apply.kept_files(conn, sync_id)
            with transaction() as own:
                own.execute("UPDATE variant_syncs SET error=? WHERE id=?", (apply.error_text(e), sync_id))
        except sqlite3.Error as again:
            logger.error("Sync %d: and that could not be written: %s", sync_id, again)
        return {"kept_files": kept, "unfinished": error}
    try:
        _forget_older(conn, root)
    except (OSError, sqlite3.Error) as e:       # the next sync does it
        logger.warning("Sync %d is done, but what the older ones left could not be removed: %s", sync_id, e)
    return {"kept_files": kept, "unfinished": ""}


def _forget_older(conn: sqlite3.Connection, root: Path) -> None:
    """Only the newest sync can be undone: the values and files of the others go. That they touched something stays known. What an undo
    replaced or moved away stays until the next sync, although nothing brings it back by itself: some of it is in no export."""
    with transaction() as own:
        _forget_values(own)
    newest = conn.execute("SELECT MAX(id) FROM variant_syncs WHERE status IN ('committed', 'done') AND action != 'follow'").fetchone()[0]
    folder = f"{variant.WORK_DIR}/{apply.UNDO}"
    if not way_is_open(root, f"{folder}/x"):
        logger.warning("%s stays: it is no folder of its own", folder)
        return
    for old in (root / folder).iterdir() if (root / folder).is_dir() else ():
        if old.name != str(newest):
            remove_tree(root, f"{folder}/{old.name}")


def _forget_values(own: sqlite3.Connection) -> None:
    """Of every sync that can neither be undone, nor still needs them: for its files, for people and things, for the undo it will have."""
    own.execute("UPDATE variant_syncs SET forgotten=1 WHERE NOT forgotten AND NOT unsettled AND status IN ('done', 'undone') AND id IS NOT ?",
                (_undoable(own),))
    own.execute("UPDATE variant_undo SET before=NULL, after=NULL, base_before=NULL WHERE sync_id IN (SELECT id FROM variant_syncs WHERE forgotten) "
                "AND (before IS NOT NULL OR after IS NOT NULL OR base_before IS NOT NULL)")


def _undoable(conn: sqlite3.Connection) -> Optional[int]:
    """The newest step that changed the world, when it is a sync."""
    row = conn.execute("SELECT id, action, status FROM variant_syncs WHERE status IN ('committed', 'done', 'undone') AND action != 'follow' "
                       "ORDER BY id DESC LIMIT 1").fetchone()
    return row[0] if row and tuple(row[1:]) == ("sync", "done") else None


class _Settling(NamedTuple):
    """What is left to do for people and their things once the rows are written."""
    gone: Set[str]              # places
    people: List[str]           # who stood in one of them
    touched: Set[str]           # places something changed in
    items: Set[str]             # what lies elsewhere now


def _to_settle(records: Iterable[Tuple[Unit, Any, Any]]) -> _Settling:
    """From the records of a journal: (unit, before, after)."""
    records = list(records)
    gone = {unit[1] for unit, before, after in records if (unit[0], unit[2]) == ("place", PRESENT) and before is not None and after is None}
    return _Settling(gone, [unit[1] for unit, *_ in records if unit[0] == PERSON],
                     variant_refresh.places_in(unit for unit, before, after in records if before != after) - gone,
                     {parts_of("room_item", unit[1])[-1] for unit, *_ in records if unit[0] == PIECES})


def _settle_people(settling: _Settling) -> bool:
    """What deleting a place by hand does to who knew it or stood there; and spots for things that lie elsewhere now. The gate is open
    again, so all of it looks at the world as it is by now, and may be done twice: only who stands nowhere is moved, only a place that is
    not there is forgotten. The sync is done: whatever fails here is logged, and False."""
    from app.core.item_placement import backfill_anchors, repair_anchors
    from app.models.world import get_location_by_id, purge_location_references, upsert_location, world_write_lock

    def anchors(ident: str) -> None:
        with writing(), world_write_lock:       # an admin may save or delete this place at any moment: read and write as one
            there = get_location_by_id(ident)
            if there and repair_anchors(there):         # a table with something on it may be gone
                upsert_location(there, sync_world=False)

    def forget(places: Set[str]) -> None:
        gone = {ident for ident in places if get_location_by_id(ident) is None}
        if gone:
            purge_location_references(gone)

    steps: List[Tuple[Callable[[Any], Any], Any]] = [(forget, set(settling.gone))] if settling.gone else []
    steps += [(characters.place_quietly, name) for name in settling.people]
    steps += [(anchors, ident) for ident in sorted(settling.touched)] + [(backfill_anchors, item) for item in sorted(settling.items)]
    done = True
    for step, about in steps:
        try:
            step(about)
        except Exception as e:  # noqa: BLE001
            done = False
            logger.error("After the sync: %s could not be settled: %s", about, e, exc_info=True)
    return done


def _settle_owed() -> List[int]:
    """Settle, from their journals, all syncs that owe it; which ones have it behind them now. What fails stays owed, and so does a sync whose
    files are not all in place: a spot on a prop cannot be judged without them."""
    out: List[int] = []
    try:
        conn = get_connection()
        for sync_id, status in conn.execute("SELECT id, status FROM variant_syncs WHERE unsettled ORDER BY id").fetchall():
            journal = apply.read_journal(conn, sync_id)
            settled = _settle_people(_to_settle((unit, journal.before.get(unit), journal.after.get(unit)) for unit in journal.units))
            if settled and status != "committed":
                with transaction() as own:
                    own.execute("UPDATE variant_syncs SET unsettled=0 WHERE id=?", (sync_id,))
                    _forget_values(own)
                out.append(sync_id)
    except sqlite3.Error as e:
        logger.error("After the sync: who and what stood in its way could not be settled, the next sync or boot tries again: %s", e)
    return out


def _settle_all() -> List[Dict[str, str]]:
    """What is owed to places, people and things, then to the characters that came; what these did not find here (:func:`_about`)."""
    _settle_owed()
    return characters.settle_arrivals()


def homeless() -> List[str]:
    """Whose place went with a sync or an undo, and who stands nowhere since: nothing says where they belong."""
    from app.core.belonging import needs_placing
    from app.models.character import list_available_characters
    try:
        gone = {name for name, in get_connection().execute("SELECT DISTINCT object_id FROM variant_undo WHERE sync_id IN (SELECT id FROM variant_syncs) AND kind=?", (PERSON,)).fetchall()}
        return sorted(name for name in (gone & set(list_available_characters()) if gone else ()) if needs_placing(name))
    except Exception as e:  # noqa: BLE001 — the sync that asks is done
        logger.error("Who has no place since a sync could not be read: %s", e, exc_info=True)
        return []


def finish() -> bool:
    """Carry on with a sync whose files are not all in place; False without one. OSError when it still does not work."""
    with _one_at_a_time():
        return _finish()


def _finish() -> bool:
    root, conn = get_storage_dir(), get_connection()
    sync_id = apply.unfinished(conn)
    if sync_id is None:
        return False
    _fetch_lost(conn, root, sync_id)
    units = [unit for unit in apply.read_journal(conn, sync_id).units if not of_play(unit)]
    paths = [path for path, in conn.execute("SELECT path FROM variant_files WHERE sync_id=?", (sync_id,)).fetchall() if is_safe(path)]
    people = variant_refresh.characters_in(units, paths)

    def place() -> str:
        with _of_characters(people), _records({path.split("/")[1] for path in paths if path.startswith("props/")}):
            return _finish_files(conn, root, sync_id, units, paths, live=True)["unfinished"]
    try:
        error = _with_the_gate_closed(place)
    finally:        # whoever committed it may not have come to this
        characters.forget_expressions(people)
        _settle_all()
    if error:
        raise OSError(error)
    return True


#: What the last attempt to finish a sync could not find: of which world and sync, and the paths.
_lost: Tuple[Optional[Path], int, List[str]] = (None, 0, [])


def _fetch_lost(conn: sqlite3.Connection, root: Path, sync_id: int) -> None:
    """Before the files are placed: what of them is gone from the staging folder comes from the base's blobs again; for an undo from the
    copies it brings back. What cannot be found stays lost, place_files() says so, and :func:`status` names it."""
    global _lost
    link = variant.link()

    def find(path: str, sha256: str) -> Iterator[Path]:
        if link is not None and is_hash(sha256):
            yield link.base / build_export.EXPORT_DIR / "blobs" / sha256
        if way_is_open(root, f"{variant.WORK_DIR}/{apply.UNDO}/x"):
            for folder in sorted((root / variant.WORK_DIR / apply.UNDO).glob("*"), reverse=True):
                if way_is_open(root, f"{variant.WORK_DIR}/{apply.UNDO}/{folder.name}/{path}"):
                    yield folder / path

    def documents() -> Dict[str, Any]:
        """What the sync wrote into the JSON files: the world as it is, with the values of the journal."""
        world, journal = read_world(conn, root), apply.read_journal(conn, sync_id)
        target = {unit: value for unit, value in world.units.items() if unit not in set(journal.units)}
        target.update((unit, value) for unit, value in journal.after.items() if not of_play(unit))
        built = _built(world.units)
        old, new = join(built, world.stored, known=built), join(_built(target), world.stored, known=built)
        texts = {**characters.texts_in(target), **characters.texts_owed(conn)}
        return {**new.documents, **texts, **{op.path: op.document for op in (*_patched_file(root, world, CONFIG, old.config, new.config),
                                                                   *_patched_file(root, world, WORLD_SETUP, old.world_setup, new.world_setup))}}

    lost = apply.stage_again(conn, root, sync_id, find, documents)
    _lost = (root, sync_id, lost)
    if lost:
        logger.debug("Sync %d: nobody has these files any more: %s", sync_id, ", ".join(lost))


def settle_recovered() -> None:
    """At boot, once the services are up: a sync that variant_apply.recover() finished, or whose server stopped too early, did not come to
    this, and nor did somebody who set down a parked object. Nothing owed is two small reads. When a sync runs already, that one does it."""
    variant_parked.settle_placed()
    conn = get_connection()
    if not conn.execute("SELECT 1 FROM variant_syncs WHERE unsettled").fetchone() and not characters.owed(conn):
        return
    try:
        with _one_at_a_time():
            for sync_id in _settle_owed():
                logger.info("Variant: who and what stood in the way of the recovered sync %d has a place again", sync_id)
            characters.settle_arrivals()
    except SyncBusy:
        pass


def _clear_the_way(run_id: Optional[str] = None) -> None:
    """What an earlier sync left: files on their way, a broken start, a freeze. And what somebody set down stands in its room before that may go."""
    variant_freeze.refuse_open_run(run_id)
    try:
        _finish()
    except OSError as e:
        raise SyncBusy("The files of the last sync are not all in place yet: {error}", error=str(e)) from e
    _settle_all()
    variant_parked.settle_placed()
    if apply.drop_staged(get_connection(), get_storage_dir(), "This sync was broken off. Nothing of it was taken over."):
        remove_tree(get_storage_dir(), f"{variant.WORK_DIR}/{apply.STAGING}")
    variant_freeze.settle_freeze()


# --- what the page and the ticker call ---------------------------------------------------------------------------------

def _hashes() -> HashCache:
    root = get_storage_dir()
    return HashCache(root, root / variant.WORK_DIR / "hashes.json")


def _take_over(action: str, live: bool, also: Callable[[sqlite3.Connection, Export], None] = lambda conn, export: None,
               decisions: Sequence[Decision] = (), run_id: Optional[str] = None) -> Dict[str, Any]:
    """``also`` writes in the same transaction."""
    left: List[Dict[str, Any]] = []         # decisions that did not go through, also when nothing is written because of that
    blocked: List[Tuple[str, str]] = []
    others = False

    for _ in range(ROUNDS):
        export, hashes = _read_export(), _hashes()

        def compute(world: World) -> Optional[_Work]:
            conn = get_connection()
            base, known, new = apply.read_base(conn), characters.known_files(conn), export.wanted     # noqa: B023 — called in this round
            plan, compared, in_the_way = decide(base, new, world, decisions)
            plan = characters.without_refused(plan, world.units)
            left[:], blocked[:] = named_decisions(in_the_way, world.units, new.units), plan.blocked
            people = characters.people_of(plan, world, new.once)._replace(named=new.named)
            files = characters.file_changes(plan, world, new, people, known, get_storage_dir(), hashes)          # noqa: B023
            if plan.empty and not files.ops and not files.base:
                return None
            work = _work(get_storage_dir(), world, plan, compared, base, plan.base, hashes, answer={"open": list(left)},      # noqa: B023
                         people=people, files=files, known_files=known)
            return work._replace(decided=len(decisions) > len(left))

        def find(sha256: str) -> Optional[Path]:
            blob = export.blobs / sha256         # noqa: B023
            return blob if blob.is_file() else None

        try:
            result = _carry_out(action, export.number, compute, find, live=live, also=lambda conn: also(conn, export), released=export.released, run_id=run_id)      # noqa: B023
            if result is None:
                changes = _note_blocks(export, also, blocked)
        except Swept as e:
            others = isinstance(e, _OthersReleased)
            continue
        except ValueError as e:         # a blob that is not what its name says
            raise BaseUnreachable("The build export of the base cannot be read: {error}", error=str(e)) from e
        if result is None:
            variant_gate.finish(changes, quiet=True)
            _note_number(export.number, export.released, export.wanted.named)
            return {"number": export.number, "written": bool(changes), "counts": Plan({}, set(), {}, [], [], [], [], []).counts(), "seconds": 0.0, "open": left,
                    **_about(characters.People(blocked=blocked), characters.settle_arrivals() if live else [])}
        return result
    if others:
        raise SyncBusy("The world kept changing. Try again in a moment.")
    raise BaseUnreachable("The build export of the base is not complete.")


def _note_blocks(export: Export, also: Callable[[sqlite3.Connection, Export], None], blocked: Sequence[Tuple[str, str]]) -> List[variant_gate.Change]:
    """A comparison that finds nothing to write still says for whom the base does not vouch."""
    with transaction() as conn:
        if variant_release.coming() != export.released:
            raise _OthersReleased()
        also(conn, export)
        settled = _settle_people_of(conn, (), characters.People(blocked=blocked, named=export.wanted.named))
        return [*settled, *variant_gate.one_stands(conn, sorted(variant_release.arrived()), settled)]


#: The world, the export this process compared it with last, and who was released then. A comparison that changed nothing is written down
#: nowhere else.
_seen: Tuple[Optional[Path], int, Mapping[str, str]] = (None, 0, {})


def _note_number(number: int, released: Mapping[str, str], named: Iterable[str]) -> None:
    """``named``: whom the export names. The release of everybody else has ended with this comparison (variant_release.note_blocks)."""
    global _seen
    _seen = (get_storage_dir(), number, {name: decided for name, decided in released.items() if name in named})


def _taken(conn: sqlite3.Connection) -> int:
    """The number of the export this world stands at; 0 without one."""
    if _seen[1] and _seen[0] == get_storage_dir():
        return _seen[1]
    row = conn.execute("SELECT number FROM variant_syncs WHERE status IN ('committed', 'done') ORDER BY id DESC LIMIT 1").fetchone()
    return row[0] if row else 0


def _knows(released: Mapping[str, str]) -> bool:
    """Whether the last comparison was made with these releases. After a restart nobody remembers it: then whoever has not come yet is a reason to look."""
    if _seen[1] and _seen[0] == get_storage_dir():
        return _seen[2] == released
    return released.keys() <= variant_release.arrived()


def sync(decisions: Sequence[Decision] = (), run_id: Optional[str] = None) -> Dict[str, Any]:
    """Take over what is new in the base, and carry out what an admin decided; ``open`` names the decisions something stood in the way of.
    ``run_id``: the open World Dev run whose tool this is. Blocks: not on the event loop, and not inside the gate."""
    with _one_at_a_time():
        _clear_the_way(run_id)
        return _take_over("sync", live=True, decisions=decisions, run_id=run_id)


def newest_id() -> int:
    """Of all steps so far, whatever became of them."""
    return get_connection().execute("SELECT COALESCE(MAX(id), 0) FROM variant_syncs").fetchone()[0]


def sync_after(step_id: int) -> Optional[Tuple[int, int, str]]:
    """(id, number of the export, status) of the first sync behind this step that changed the world. A World Dev run finds its own by that, also after a crash."""
    row = get_connection().execute("SELECT id, number, status FROM variant_syncs WHERE id>? AND action='sync' AND status IN ('committed', 'done', 'undone') "
                                   "ORDER BY id LIMIT 1", (step_id,)).fetchone()
    return tuple(row) if row else None


def fill() -> Dict[str, Any]:
    """The first sync of a new variant, in a process of its own: an initialised database, variant.json, and no server. The done-markers of
    the one-time migrations come from the same export as the records that have those behind them."""
    with _one_at_a_time():
        if apply.read_base(get_connection()):
            raise SyncBusy("This variant is filled already.")
        return _take_over("create", live=False, also=lambda conn, export: _write_markers(conn, export.markers))


def _write_markers(conn: sqlite3.Connection, markers: Mapping[str, Mapping[str, Optional[str]]]) -> None:
    """As they are in the export; null stands for a value that is computed here. ValueError for anything that is no done-marker."""
    from app.core.expression_sets_migration import ungrouped_shared_keys
    computed = {("schema_meta", "expression_sets_v1"): lambda: json.dumps(ungrouped_shared_keys())}
    for table, values in markers.items():
        for key, value in values.items():
            if key not in partition.BUILD_MARKERS.get(table, ()):
                raise ValueError(f"{key!r} in {table!r} is no done-marker of the build")
            if value is None:
                if (table, key) not in computed:
                    raise ValueError(f"the done-marker {key!r} has no value")
                value = computed[table, key]()
            conn.execute(f"INSERT INTO {table} (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


# --- saying it ---------------------------------------------------------------------------------------------------------

def carried_out(journal: Journal) -> Plan:
    """What a sync or an undo really changed of the build. Its plan may name more: an order that comes out as it was."""
    moved = [u for u in journal.units if not of_play(u) and not same(u, journal.before.get(u), journal.after.get(u))]
    return Plan({u: journal.after[u] for u in moved if u in journal.after}, {u for u in moved if u not in journal.after}, {}, [], [], [], [], [])


def items_of(plan: Plan, variant_units: Units, new: Units) -> List[Dict[str, Any]]:
    """What a sync would do and what it leaves alone, for a page to show."""
    states = (variant_units, new)

    def outermost(units: Iterable[Unit]) -> List[Unit]:
        there = {unit[:2] for unit in units if unit[2] == PRESENT}
        return [(*one, PRESENT) for one in there if parent_of(*one) not in there]

    whole = {unit[:2] for unit in (*plan.set, *plan.drop) if unit[2] == PRESENT}
    out = []
    for change, units in (("new", outermost(plan.set)), ("changed", [u for u in (*plan.set, *plan.drop) if u[:2] not in whole and not (u[2] == FILES and same(u, variant_units.get(u), plan.set.get(u)))]),
                          ("deleted", outermost(plan.drop)), ("parked", [(*one, PRESENT) for one in plan.parked]), ("own", plan.own), ("only_here", [(*one, PRESENT) for one in plan.added]),
                          ("hidden", [(*one, PRESENT) for one in plan.hidden]), ("stale_media", [(*one, PRESENT) for one in plan.stale_media])):
        out += [{"change": change, **entry} for entry in named(units, *states)]
    for conflict in plan.conflicts:
        out += [{"change": "conflict", **entry, "reason": conflict.reason, "base": conflict.base, "new": conflict.new, "variant": conflict.variant}
                for entry in named([conflict[:3]], *states)]
    return out


def named_decisions(decisions: Iterable[Decision], *states: Units) -> List[Dict[str, Any]]:
    return [{"change": one.change, "field": one.field, **entry} for one in decisions for entry in named([(*one.about, PRESENT)], *states)]


class Compared(NamedTuple):
    """The three states as they are now, and the plan of a sync without decisions."""
    export: Export
    base: Units
    world: World
    plan: Plan

    def with_decisions(self, decisions: Sequence[Decision]) -> Decided:
        return decide(self.base, self.export.wanted, self.world, decisions)


def compare() -> Compared:
    """Writes nothing but the hash cache."""
    export, base = _read_export(), apply.read_base(get_connection())
    world = read_world(get_connection(), get_storage_dir())
    plan = make_plan(base, export.wanted, world.units, world.in_use, world.parked_props)
    return Compared(export, base, world, characters.without_refused(plan, world.units))


def preview() -> Dict[str, Any]:
    """What :func:`sync` would do now."""
    export, _, world, plan = compare()
    return {"number": export.number, "counts": plan.counts(), "items": items_of(plan, world.units, export.wanted.units)}


def automatic() -> bool:
    """Whether a new export of the base is taken over by itself. On until somebody switches it off."""
    from app.models.world import get_world_setting
    return get_world_setting(AUTOMATIC, "1") != "0"


def set_automatic(on: bool) -> None:
    with transaction() as conn:
        conn.execute("INSERT INTO world_kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (AUTOMATIC, "1" if on else "0"))


def status() -> Dict[str, Any]:
    """Where this variant stands; cheap enough to ask every few seconds, and it never raises because of the base. ``last``: the newest step but
    a "follow", its ``error`` as [template, values] or None. ``undo_problem``: the Refusal an undo of what is ``undoable`` would end with, or None."""
    link, conn = variant.link(), get_connection()
    if link is None:
        raise NoVariant("This world is no variant.")
    rows = [dict(zip(("id", "action", "number", "status", "counts", "error", "started_at", "finished_at"), tuple(row))) for row in conn.execute(
        "SELECT id, action, number, status, counts, error, started_at, finished_at FROM variant_syncs WHERE action != 'follow' ORDER BY id DESC LIMIT 1").fetchall()]
    for row in rows:
        row["error"] = json.loads(row["error"]) if row["error"] else None
        row["counts"] = json.loads(row["counts"])
        row["stale_media"] = row["counts"].pop("stale_media", [])
    undoable, unfinished = _undoable(conn), apply.unfinished(conn)
    writer = conn.execute("SELECT engine FROM variant_syncs WHERE id=?", (undoable,)).fetchone()
    lost = list(_lost[2]) if _lost[:2] == (get_storage_dir(), unfinished) else []       # the tick looks again; hashing files is not for here
    try:
        offered, problem = build_export.current_number(link.base), ""
        if not offered:
            problem = "no export"
    except (OSError, ValueError, TypeError) as e:
        offered, problem = 0, str(e)
    return {"base": str(link.base), "base_id": link.base_id, "name": link.name, "created_at": link.created_at, "automatic": automatic(),
            "arrived": sorted(variant_release.arrived()), "blocked": variant_release.blocked(), "running": _running.locked(), "last": rows[0] if rows else None, "number": _taken(conn),
            "base_number": offered, "base_problem": problem, "undoable": undoable is not None,
            "undo_problem": OtherEngine() if writer and writer[0] != _engine() else None, "unfinished": unfinished is not None,
            "lost_files": lost, "lost_hint": LOST.format(files=", ".join(lost[:5]), folder=f"{variant.WORK_DIR}/{apply.BACKUPS}") if lost else ""}


#: What status() says about files nobody has any more.
LOST = ("New files of the last sync are lost, and the base has them no more: {files}. Best is that the base brings them back. Otherwise {folder} holds "
        "the database as it was before that sync. Putting its newest copy in the place of world.db, with the server stopped, loses everything played "
        "since, and files that are replaced already stay as they are now.")


# --- following the base ------------------------------------------------------------------------------------------------

#: How long the tick leaves an export alone that could not be taken over. An attempt freezes the world, closes the gate and drops caches.
RETRY_S = 600.0
#: The same when it did not come to an attempt, because somebody kept writing: only the gate was closed, for up to WAIT_S.
BUSY_S = 120.0


class _Refused(NamedTuple):
    """The last attempt that led to nothing: of which world, export, unfinished sync and releases, and what the tick said."""
    root: Path
    number: int
    unfinished: Optional[int]
    released: Mapping[str, str]
    until: float
    said: str


_ticking = threading.Lock()
_told = ""
_refused: Optional[_Refused] = None


def tick() -> str:
    """Follow the base; every 30 s from periodic_jobs, also in a frozen world. Says what it did:

    "off" (no variant; nothing is asked), "paused" (the automatic is off), "run open" (World Dev), "unchanged" or "synced"; and when something
    stood in the way "busy" (somebody writes, or the world kept changing; without a word when another sync is at work), "unreachable" (no
    export to be read), "refused" (one this world does not take) or "failed", each told once until it changes. What a sync left is carried
    on with in any case: the freeze it owes, files on their way. Only a number this world has not seen, or another set of released characters,
    costs a comparison, and one that led to nothing is left alone for RETRY_S (BUSY_S)."""
    global _told
    if not applies():
        return "off"
    if not _ticking.acquire(blocking=False):
        return "busy"
    try:
        try:
            said = _follow()
        except SyncRunning:
            return "busy"
        except RunOpen:         # one that was opened meanwhile
            return "run open"
        except SyncBusy as e:
            said, error = "busy", e
        except BaseUnreachable as e:
            said, error = "unreachable", e
        except Refusal as e:
            said, error = "refused", e
        except Exception as e:  # noqa: BLE001 — a full disk must not be a stack trace every 30 s
            said, error = "failed", e
        else:
            if said in ("unchanged", "synced"):
                _told = ""
            return said
        cause = f"{said}: {error.errno if isinstance(error, OSError) and error.errno else error}"
        if cause != _told:
            _told = cause
            logger.warning("Variant: the base is not followed, tried again later (%s): %s", said, error, exc_info=error if said == "failed" else None)
        return said
    finally:
        _ticking.release()


def _follow() -> str:
    global _refused
    from app.core import world_dev_runs
    if _running.locked():
        raise SyncRunning("Another sync is running.")
    variant_freeze.settle_freeze()
    root, conn, link = get_storage_dir(), get_connection(), variant.link()
    unfinished, on = apply.unfinished(conn), automatic()
    if unfinished is None and not on:
        return "paused"
    if world_dev_runs.open_run() is not None:
        return "run open"
    try:
        offered, problem = build_export.current_number(link.base), None
        if not offered:
            problem = BaseUnreachable("The base has no build export at {path}.", path=str(link.base))
    except (OSError, ValueError, TypeError, AttributeError) as e:
        offered, problem = 0, BaseUnreachable("The build export of the base cannot be read: {error}", error=str(e))
    released = variant_release.coming()
    if _refused is not None and _refused[:4] == (root, offered, unfinished, released) and time.monotonic() < _refused.until:
        return _refused.said
    before = newest_id()
    try:
        if unfinished is not None:
            finish()
            if not on:
                return "paused"
        if problem is not None:
            raise problem
        _refused = None
        if offered == _taken(conn) and _knows(released):
            return "unchanged"
        return "synced" if sync()["written"] else "unchanged"
    except (SyncRunning, RunOpen):
        raise
    except Exception as e:
        if e is not problem:        # looking whether the base is back costs nothing
            said = next((word for kind, word in ((SyncBusy, "busy"), (BaseUnreachable, "unreachable"), (Refusal, "refused")) if isinstance(e, kind)), "failed")
            begun = said != "busy" or newest_id() != before
            _refused = _Refused(root, offered, apply.unfinished(conn), released, time.monotonic() + (RETRY_S if begun else BUSY_S), said)
        raise
