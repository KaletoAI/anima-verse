"""Take the newest sync of a world variant back (:func:`undo`).

An undo is a sync as well, with the steps, the locks and the journal of core.variant_sync, whose own parts it uses: its base is the world
after the last sync, its new state the world before it. So a unit somebody changed since stays, and is named, as is one whose room or place
is not there any more.
What the sync parked stands in its room again, but for what an admin has set down or deleted since: it would be there twice, or against their will.
What stood on such a one lies where it stood, on the floor or on what is under it.
A character the sync brought stays, with its chats and all it has: it is retired, and its release is gone (variant_release.undone). A new one lets
the same character back in, and brings nothing twice. One that is not one of the base's here any more, deleted say, gets nothing back, and is named.
No undo ends a block, and none gives anybody back an age that is refused.
"""
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import AbstractSet, Any, Dict, List, Optional, Set, Tuple

from app.core import build_export, variant, variant_apply as apply, variant_characters as characters, variant_gate, variant_parked, variant_release, variant_sync as syncs
from app.core.db import get_connection
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.variant_apply import OF_A_FIGURE, Damaged, FileOp, Journal, Swept
from app.core.variant_names import named
from app.core.variant_paths import CHARACTERS, is_safe
from app.core.variant_plan import Plan, Wanted, World, make_plan
from app.core.variant_references import references
from app.core.variant_sync import BaseUnreachable, NothingToUndo, OtherEngine
from app.core.variant_things import of_play
from app.core.variant_units import CACHES, PRESENT, Joined, Object, Unit, Units, object_id, parent_of, parts_of, same

logger = get_logger("variant_undo")

#: Kinds of units that say something about a character: what it is, and the files made for it.
_OF_CHARACTERS = (characters.KIND, OF_A_FIGURE)


class FilesGone(BaseUnreachable):
    """Neither this world nor the base has the files from before the sync."""


def for_good(error: Exception) -> bool:
    """Whether an undo that ended like this can never work: the newest sync stays the newest, a program does not go back, files do not come back."""
    return isinstance(error, (NothingToUndo, FilesGone))


def _as_it_was(op: FileOp, saved: Optional[Path]) -> FileOp:
    """A JSON file or a text that shall say what it said before the sync comes back as the file it was, down to the order of its keys."""
    try:
        data = saved.read_bytes() if op.document is not None and saved else b""
        if data and (data.decode("utf-8", "replace") if isinstance(op.document, str) else json.loads(data)) == op.document:
            return FileOp(op.path, hashlib.sha256(data).hexdigest(), op.before)
    except (OSError, ValueError):
        pass
    return op


def _newest(conn: sqlite3.Connection, sync_id: Optional[int]) -> int:
    """The sync that can be undone, which has to be ``sync_id`` when that is given."""
    newest = syncs._undoable(conn)
    if newest is None or sync_id not in (None, newest):
        raise NothingToUndo("There is no sync that could be undone." if newest is None else "Something was taken over after this sync, so it cannot be undone.")
    forgotten, engine = conn.execute("SELECT forgotten, engine FROM variant_syncs WHERE id=?", (newest,)).fetchone()
    if forgotten:
        raise NothingToUndo("What the last sync replaced is not stored any more, so it cannot be undone.")
    if engine != syncs._engine():
        raise OtherEngine()
    return newest


def refusal(sync_id: int) -> Optional[NothingToUndo]:
    """Why :func:`undo` would refuse this sync, as far as that is known without looking at its files."""
    try:
        _newest(get_connection(), sync_id)
    except NothingToUndo as e:
        return e
    return None


def came_with(journal: Journal) -> Set[str]:
    """The characters a sync brought."""
    return {unit[1] for unit in journal.units if (unit[0], unit[2]) == (characters.KIND, PRESENT) and unit in journal.after and unit not in journal.before}


def undo(sync_id: Optional[int] = None, run_id: Optional[str] = None) -> Dict[str, Any]:
    """Take the newest sync back, once, and switch the automatic off, which would take everything over again. ``sync_id``: only when it is this one;
    ``run_id``: the open World Dev run that is taken back."""
    with syncs._one_at_a_time():
        syncs._clear_the_way(run_id)
        root, conn = get_storage_dir(), get_connection()
        sync_id = _newest(conn, sync_id)
        journal, hashes = apply.read_journal(conn, sync_id), syncs._hashes()
        files = conn.execute("SELECT path, sha256, before_sha256 FROM variant_files WHERE sync_id=? AND state='done'", (sync_id,)).fetchall()
        strange = [row[0] for row in files if not is_safe(row[0])]
        files = [tuple(row) for row in files if is_safe(row[0])]
        folder = root / variant.WORK_DIR / apply.UNDO / str(sync_id)
        saved = {before: folder / path for path, _, before in files if before}
        link = variant.link()
        before = conn.execute("SELECT number FROM variant_syncs WHERE id<? AND status='done' ORDER BY id DESC LIMIT 1",
                              (sync_id,)).fetchone()
        unparked: List[Object] = []         # what stands in its room again
        came = came_with(journal)
        known_before = {unit[1]: said or {} for unit in journal.units if unit[0] == OF_A_FIGURE for said in (journal.base_before.get(unit),)}
        of_others = [row for row in files if row[0].startswith(f"{CHARACTERS}/") and row[0].split("/")[1] not in came]

        def compute(world: World) -> syncs._Work:
            settled = {row.about for row in world.put_aside if row.sync_id == sync_id and row.status != "parked"} | {(characters.KIND, name) for name in came}
            said = _without_support(journal, settled)
            away = {(characters.KIND, unit[1]) for unit in journal.units if unit[0] in _OF_CHARACTERS and (characters.KIND, unit[1], PRESENT) not in world.units} - settled
            left = settled | away
            plan, base = _undo_plan(said, world, left)
            plan = characters.without_refused(plan, world.units)
            target = plan.target(world.units)
            known, known_files = apply.read_base(get_connection()), characters.known_files(get_connection())
            back = [unit for unit in journal.units if not of_play(unit) and unit[:2] not in left]
            kept = {unit for unit in back if unit[0] not in CACHES and not (same(unit, target.get(unit), said.before.get(unit))
                                                                             and (unit not in said.before or _has_a_place(unit[:2], target)))}
            answer = {"restored": len({unit[:2] for unit in back} - {unit[:2] for unit in kept}), "kept": named(kept | {(*one, PRESENT) for one in away}, world.units, target, said.before)}
            people = characters.people_of(plan, world, {}, blocks=False)
            of_people = characters.files_back(plan, world, of_others, known_before, known_files, root, hashes)
            work = syncs._work(root, world, plan, base, known, {unit: journal.base_before.get(unit) for unit in back if unit not in kept},
                         hashes, said, answer, people=people, files=of_people, known_files=known_files)
            unparked[:] = [unit[:2] for unit, _, after, _ in work.journal if unit[2] == PRESENT and after is not None]
            there = {op.path for op in work.ops} | work.new.files.keys() | work.new.documents.keys()
            lost = [FileOp(path, was, "") for path, now, was in files if not now and was and path not in there and not (root / path).exists()
                    and not path.startswith(f"{CHARACTERS}/") and _owner_is_there(path, work.new)]
            was_there = {path: saved[before] for path, _, before in files if before}
            return work._replace(ops=[*(_as_it_was(op, was_there.get(op.path)) for op in work.ops), *lost])

        def find(sha256: str) -> Optional[Path]:
            for file in (saved.get(sha256), link.base / build_export.EXPORT_DIR / "blobs" / sha256 if link else None):
                if file is not None and file.is_file():
                    return file
            return None

        def also(own: sqlite3.Connection) -> List[variant_gate.Change]:
            own.execute("UPDATE variant_syncs SET status='undone' WHERE id=?", (sync_id,))
            variant_parked.unpark(own, sync_id, unparked)
            own.execute("INSERT INTO world_kv (key, value) VALUES (?, '0') ON CONFLICT(key) DO UPDATE SET value='0'", (syncs.AUTOMATIC,))
            return [change for name in variant_release.undone(own, sorted(came)) for change in variant_gate.settle_on(own, name)]

        try:
            result = syncs._carry_out("undo", before[0] if before else 0, compute, find, also=also, run_id=run_id)
        except (Swept, Damaged) as e:
            # The base may hold them, when it can be reached again.
            reached = link is None or (link.base / build_export.EXPORT_DIR / "blobs").is_dir()
            raise (FilesGone if reached else BaseUnreachable)("The files from before the sync are not there any more: {error}", error=str(e)) from e
        if strange:
            logger.warning("Undo of sync %d: %d paths lead out of the build folders and are left alone: %s", sync_id, len(strange), ", ".join(map(repr, strange[:5])))
            result["kept_files"] = [*result["kept_files"], *strange]
        return result


def _has_a_place(one: Object, units: Units) -> bool:
    """Whether all it lies in is there."""
    while (one := parent_of(*one)) is not None:
        if (*one, PRESENT) not in units:
            return False
    return True


def _without_support(journal: Journal, settled: AbstractSet[Object]) -> Journal:
    """What comes back and stood on something ``settled`` stands on what was under that, or on the floor, in the same spot."""
    from app.core.room_recipe import compose_on_chain
    before = dict(journal.before)
    for unit in journal.units:
        kind, ident, field = unit
        if (kind, field) != ("placement", "#position") or unit[:2] in settled or unit not in before:
            continue
        room, seen = parts_of(kind, ident)[:2], set()
        while (support := (kind, object_id(*room, str(before[unit].get("on") or "")), field)) in journal.before and support[:2] in settled - seen:
            seen.add(support[:2])
            here, under = before[unit], journal.before[support]
            spot = compose_on_chain([{**under, "id": "under", "on": ""}, {**here, "id": "here", "on": "under"}], lambda prop, variant: {})[1]
            before[unit] = {**{k: v for k, v in here.items() if k != "on"}, "at": [round(metres, 3) for metres in spot["at"]], "yaw": round(spot["yaw"], 1),
                            **({"on": under["on"]} if under.get("on") else {})}
    return journal._replace(before=before)


def _undo_plan(journal: Journal, world: World, settled: AbstractSet[Object] = frozenset()) -> Tuple[Plan, Units]:
    """B' = the world as the sync left it, N' = as it was before, V = now; what the sync did not touch is the same on all sides, and so is
    what was parked and is ``settled`` since."""
    base, new = dict(world.units), dict(world.units)
    for unit in journal.units:
        if of_play(unit) or unit[:2] in settled:
            continue
        for side, said in ((base, journal.after), (new, journal.before)):
            if unit in said:
                side[unit] = said[unit]
            else:
                side.pop(unit, None)
    # What came with the sync goes again, unless somebody put something of their own to it: then that is no part of B' and N'.
    came = {unit[:2] for unit in journal.units if unit[2] == PRESENT and unit in journal.after and unit not in journal.before and unit[:2] not in settled}
    known = set(journal.units)

    def picks_anew(unit: Unit) -> bool:
        """The prop stays the same, and which of its variants is shown came with the sync: that goes back, and is nobody's own."""
        return unit[2] == "prop_id" and (*unit[:2], "variant") in known

    def in_what_came(one: Optional[Object]) -> bool:
        while one is not None:
            if one in came:
                return True
            one = parent_of(*one)
        return False

    if came:
        points = {source for target, sources in references(world.units).items() if in_what_came(target) for source in sources}
        for unit in world.units:
            if unit not in known and not picks_anew(unit) and (in_what_came(unit[:2]) or unit[:2] in points and unit[2] != PRESENT):
                base.pop(unit, None)
                new.pop(unit, None)
    return make_plan(base, Wanted(new, frozenset()), world.units, world.in_use, world.parked_props, park=False), base


def _owner_is_there(path: str, new: Joined) -> bool:
    folder, owner = path.split("/")[:2]
    if folder == "props":
        return f"props/{owner}/sidecar.json" in new.documents
    return any(row["id"] == owner for row in new.rows["locations" if folder in ("locations", "world_gallery") else "items"])
