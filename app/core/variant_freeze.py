"""The freeze a sync of a world variant puts on the world, and the state it owes for that.

The state the world had is owed from before the freeze begins (``variant_syncs.was_frozen``) until it is paid (:func:`settle_freeze`): at
the end of the sync, at boot after a crash, else by the next tick. An admin who freezes or thaws the world meanwhile changes what is owed
(:func:`admin_freezes`). A World Dev run freezes the world too; :func:`freeze_order` keeps the two apart.
"""
import threading
from contextlib import nullcontext
from typing import Any, List, Optional, Tuple

from app.core.build_names import Refusal
from app.core.db import get_connection, transaction
from app.core.log import get_logger
from app.core.timeutils import utc_now_iso
from app.core.write_gate import applies

logger = get_logger("variant_freeze")

#: So many failed syncs stay on record.
KEEP_FAILED = 20
#: Around the freeze flag and what variant_syncs owes it.
_freeze_lock = threading.Lock()
_active: Optional[int] = None       # the sync of this process that is at work


class SyncBusy(Refusal):
    """Not now."""


class RunOpen(SyncBusy):
    """A World Dev run keeps the world."""


def refuse_open_run(run_id: Optional[str] = None) -> None:
    """``run_id``: the run that asks for the sync or the undo itself. It is let through while it is the open one, and nobody else is."""
    from app.core import world_dev_runs
    run = world_dev_runs.open_run()
    if (run["id"] if run is not None else None) != run_id:
        raise RunOpen("A World Dev run is open. Accept or discard it first.")


def none_at_work() -> None:
    global _active
    _active = None


def admin_freezes(frozen: bool) -> None:
    """The header of Game-Admin in a variant: what an admin decides during a sync is what stays after it."""
    from app.models.world import set_world_frozen
    with _freeze_lock:
        set_world_frozen(frozen)
        with transaction() as conn:
            conn.execute("UPDATE variant_syncs SET was_frozen=? WHERE was_frozen IS NOT NULL", (int(frozen),))


def freeze_order() -> Any:
    """Around opening a World Dev run and its freeze: a sync that starts or ends sees both or neither. An ordinary world waits for nobody."""
    return _freeze_lock if applies() else nullcontext()


def _owed() -> List[Tuple[int, int]]:
    return [tuple(row) for row in get_connection().execute(
        "SELECT id, was_frozen FROM variant_syncs WHERE was_frozen IS NOT NULL AND id IS NOT ? ORDER BY id", (_active,)).fetchall()]


def settle_freeze() -> bool:
    """Give the world the freeze state a sync owes it, and say whether there was one: at the end of a sync, at boot after a crash, and in
    every tick, because paying may fail. Not for the one at work. Nothing owed is one small read, without a lock."""
    if not _owed():
        return False
    from app.core import world_dev_runs
    from app.models.world import is_world_frozen, set_world_frozen
    with _freeze_lock:
        rows = _owed()
        if not rows:
            return False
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
    return True


def begin(action: str, number: int, engine: str, live: bool, run_id: Optional[str] = None) -> int:
    """The row of the sync, then the freeze: a crash in between owes a state the world still has. In a run (``run_id``) nothing is owed: the freeze
    is the run's, and the run gives back what was before it."""
    global _active
    from app.models.world import is_world_frozen, set_world_frozen
    with _freeze_lock:
        if live:
            refuse_open_run(run_id)     # its freeze is not the one the world had
        was = int(is_world_frozen(strict=True)) if live and run_id is None else None
        with transaction() as conn:
            conn.execute("DELETE FROM variant_syncs WHERE status='failed' AND was_frozen IS NULL AND id NOT IN "
                         "(SELECT id FROM variant_syncs WHERE status='failed' ORDER BY id DESC LIMIT ?)", (KEEP_FAILED - 1,))
            _active = conn.execute("INSERT INTO variant_syncs (action, number, status, was_frozen, engine, started_at) VALUES (?, ?, 'staging', ?, ?, ?)",
                                   (action, number, was, engine, utc_now_iso())).lastrowid
        if live:
            set_world_frozen(True)
    return _active


def pay() -> None:
    """The sync of this process has nothing more to keep still."""
    none_at_work()
    try:
        settle_freeze()
    except Exception as e:  # noqa: BLE001 — still owed: the next tick, sync or boot tries again
        logger.error("The freeze state from before the sync could not be restored: %s", e)
