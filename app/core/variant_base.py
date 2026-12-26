"""Which objects of a variant are the base's, just as it built them.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. What the base builds comes with the next sync, its pictures and meshes too. So
everything that starts work by itself (a scan, a boot, a payload that notices a gap) leaves an object alone that is CARRIED: the base has it and
no unit of it differs here. A picture or mesh made here would be a deviation nobody decided, and the base's own one a conflict. What somebody
asks for by hand is never asked about here.

An ordinary world carries nothing, and is not asked: no query, no file.
"""
import sqlite3
import threading
import time
from pathlib import Path
from typing import AbstractSet, Callable, Dict, FrozenSet, Iterable, NamedTuple, Optional, Set, Tuple

from app.core import variant_apply as apply, write_gate
from app.core.build_state import ExportUnstable
from app.core.db import get_connection
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.variant_units import CACHES, OF_THE_BASE, PRESENT, Object, Units, parent_of, same

logger = get_logger("variant_base")

#: How long :func:`carried` goes by what it read last. Payloads that are asked for every few seconds call it.
KEEP_S = 30.0


class Carried(NamedTuple):
    """The answer for a whole scan: ``(kind, object id) in carried_objects()``."""
    known: FrozenSet[Object] = frozenset()
    own: FrozenSet[Object] = frozenset()
    around: FrozenSet[Object] = frozenset()     # props that only differ in a variant
    shared: Callable[[str], bool] = lambda ident: False

    def _of_base(self, one: Tuple[str, str]) -> bool:
        return one in self.known or one[0] == "item" and self.shared(one[1])

    def __contains__(self, one: object) -> bool:
        return isinstance(one, tuple) and one not in self.own and one not in self.around and self._of_base(one)

    def covers(self, objects: Iterable[Tuple[str, str]]) -> bool:
        """Whether something made from and for these objects is the base's to make: it has one of them, and none differs here."""
        objects = list(objects)
        return not any(one in self.own for one in objects) and any(self._of_base(one) for one in objects)


def _carried(base: Units, now: Units, moving: AbstractSet[Object], shared: Callable[[str], bool]) -> Carried:
    """A prop is no more the base's than its variants are. ``moving``: objects whose files are still on their way. Asked is who makes pictures, models and
    garments, so what a character says of itself in words makes it no other one."""
    own = {unit[:2] for unit in {**base, **now} if unit[:2] not in moving and not (unit[0] == "character" and unit[2].startswith("soul."))
           and not same(unit, now.get(unit), base.get(unit))}
    around = {above for one in own if one[0] == "prop_variant" and (above := parent_of(*one)) is not None}
    return Carried(frozenset(unit[:2] for unit in base), frozenset(own), frozenset(around), shared)


def carried_objects() -> Carried:
    """Everything that is as the base built it, for one scan. Waits while a sync exchanges the world: not on the event loop, and
    not with a lock in hand."""
    if not write_gate.applies():
        return Carried()
    with write_gate.writing():
        return _read()


def base_and_now() -> Tuple[Units, Units]:
    """(B, V) of the whole variant; of a character of this world V says only that it is here. An object whose files are still on their way counts as unchanged. Waits like :func:`carried_objects`; ExportUnstable
    when the world does not hold still."""
    from app.core.variant_characters import KIND, own_here
    from app.core.variant_plan import read_world
    with write_gate.writing():
        conn = get_connection()
        base, now = apply.read_base(conn), {**read_world(conn, get_storage_dir()).units, **{(KIND, name, PRESENT): True for name in own_here(conn)}}
        moving = _moving(conn)
    return base, {**{unit: value for unit, value in now.items() if unit[:2] not in moving}, **{unit: value for unit, value in base.items() if unit[:2] in moving}}


OWN, ONLY_HERE, HIDDEN = "own", "only_here", "hidden"
#: What lies in a room changes with play, and a cache is nobody's.
_NOBODYS = ("room_item", *CACHES)


def differences(base: Units, now: Units) -> Dict[Object, str]:
    """Every object that is not as the base built it -> OWN, ONLY_HERE or HIDDEN. Marks of a page and of World Dev say this."""
    out: Dict[Object, str] = {}
    for unit in {**base, **now}:
        one = unit[:2]
        if one in out or one[0] in _NOBODYS:
            continue
        in_base, here = (*one, PRESENT) in base, (*one, PRESENT) in now
        if in_base != here:
            out[one] = ONLY_HERE if here else HIDDEN
        elif unit[2] not in OF_THE_BASE.get(one[0], ()) and not same(unit, now.get(unit), base.get(unit)):
            out[one] = OWN
    return out


def around(objects: Iterable[Object]) -> Set[Object]:
    """Everything one of these lies in."""
    out: Set[Object] = set()
    for one in objects:
        while (above := parent_of(*one)) is not None:
            out.add(above)
            one = above
    return out


def object_base(kind: str, object_id: str) -> Units:
    """B of one object that stands alone, with all that lies in it."""
    return apply.read_base_of(get_connection(), kind, object_id)


def object_now(kind: str, object_id: str) -> Units:
    """V of the same, at this very moment; of a character, also one of this world, what follows the base. Never waits, so also with a lock in hand;
    ExportUnstable when its files do not hold still."""
    from app.core.variant_characters import KIND, read_one
    from app.core.variant_plan import read_object
    return read_one(get_connection(), get_storage_dir(), object_id) if kind == KIND else read_object(get_connection(), get_storage_dir(), kind, object_id)


def _moving(conn: sqlite3.Connection) -> AbstractSet[Object]:
    sync_id = apply.unfinished(conn)
    return {unit[:2] for unit in apply.read_journal(conn, sync_id).units} if sync_id is not None else set()


def _read() -> Carried:
    from app.core.variant_plan import read_world
    from app.models.inventory import is_shared_item
    conn = get_connection()
    base = apply.read_base(conn)
    try:
        now = read_world(conn, get_storage_dir()).units
    except ExportUnstable as e:     # when in doubt no job is started: the next scan looks again
        logger.info("The world does not hold still, everything of the base counts as unchanged for now: %s", e)
        now = base
    return _carried(base, now, _moving(conn), is_shared_item)


class _Kept(NamedTuple):
    root: Path
    syncs: int
    until: float
    objects: Carried


_kept: Optional[_Kept] = None
_told = ""
_reading = threading.Lock()


def carried(kind: str, object_id: str) -> bool:
    """Whether this one object is as the base built it; up to KEEP_S old, but never from before the last sync. For readers that notice a gap:
    never waits for a sync, nor for another thread that reads just now — that one takes the locks of the props one by one, and whoever asks here may
    hold one of them. While a sync is at work, or when the database or a file refuses, the answer is yes, and the next one asks again; while another
    thread reads, it is what was read last since that sync, else yes."""
    global _kept, _told
    if not write_gate.applies():
        return False
    root, syncs, kept = get_storage_dir(), write_gate.syncs(), _kept
    if kept is not None and kept[:2] != (root, syncs):
        kept = None
    if kept is None or time.monotonic() >= kept.until:
        if not _reading.acquire(blocking=False):
            return kept is None or (kind, object_id) in kept.objects
        try:
            with write_gate.try_writing() as free:
                if not free:
                    return True
                try:
                    kept = _kept = _Kept(root, syncs, time.monotonic() + KEEP_S, _read())
                except (sqlite3.Error, OSError, ValueError) as e:
                    if str(e) != _told:
                        _told = str(e)
                        logger.warning("What the base built could not be read: %s", e)
                    return True
        finally:
            _reading.release()
    return (kind, object_id) in kept.objects


def synced_since(kind: str, object_id: str, since: str, *, inside: bool = False) -> bool:
    """Whether a sync or an undo changed this object after ``since`` (system time), for work a restart interrupted: write_gate.watch()
    knows only the syncs of its own process. ``inside``: this object or anything in it. Where the values of a sync are gone, all it
    touched counts as changed."""
    if not write_gate.applies():
        return False
    rows = get_connection().execute(
        "SELECT DISTINCT u.kind, u.object_id FROM variant_undo u JOIN variant_syncs s ON s.id = u.sync_id "
        "WHERE s.status IN ('committed', 'done', 'undone') AND COALESCE(s.finished_at, '9999') >= ? AND (s.forgotten OR u.before IS NOT u.after)",
        (since,)).fetchall()

    def meant(one: Tuple[str, str]) -> bool:
        above: Optional[Object] = one
        while above is not None:
            if above == (kind, object_id):
                return True
            above = parent_of(*above) if inside else None
        return False

    return any(meant((found, ident)) for found, ident in rows)
