"""How a boot migration reports that it failed.

A step that throws never blocks the start, so its failure has to be seen some other way: one ERROR line that names the
step, with the traceback, and an entry in :func:`failed_steps`, which the dashboard shows until the next start.

A migration that runs under :func:`boot_step` lets its exceptions through. One that catches them itself, because the
next part must still run, reports the part with :func:`step_failed`.
"""
from contextlib import contextmanager
from typing import Dict, Iterator, List

from app.core.log import get_logger
from app.core.timeutils import utc_now

logger = get_logger("boot")

#: Name -> entry, in the order they failed. One process boots once; a name that fails twice keeps its last error.
_failed: Dict[str, Dict[str, str]] = {}


def step_failed(name: str, exc: BaseException) -> None:
    """Log the failure of the step ``name`` and keep it for the dashboard."""
    logger.error("Boot step failed: %s: %s", name, exc, exc_info=exc)
    _failed[name] = {"name": name, "error": f"{type(exc).__name__}: {exc}",
                     "at": utc_now().isoformat(timespec="seconds")}


@contextmanager
def boot_step(name: str) -> Iterator[None]:
    """Run the body as the boot step ``name``: an exception is reported and the start goes on."""
    try:
        yield
    except Exception as exc:  # noqa: BLE001 — a step never blocks the boot
        step_failed(name, exc)


def failed_steps() -> List[Dict[str, str]]:
    """The steps of this start that failed: ``name``, ``error``, ``at`` (system time)."""
    return [dict(entry) for entry in list(_failed.values())]
