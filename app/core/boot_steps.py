"""How a boot migration reports that it failed.

A step that throws never blocks the start, so its failure has to be seen some other way: one ERROR line that names the
step, with the traceback, and an entry in :func:`failed_steps`, which the dashboard shows until the next start.

A migration that runs under :func:`boot_step` lets its exceptions through, and raises when a writer answers False: only
what is stored may be marked as done, and the marker itself is written with ``strict=True``. One that catches a failure
itself, because the next part must still run, reports the part with :func:`step_failed`.
"""
from contextlib import contextmanager
from typing import Dict, Iterator, List, Union

from app.core.log import get_logger
from app.core.timeutils import utc_now

logger = get_logger("boot")

#: Name -> entry, in the order they failed. One process boots once; a name that fails twice keeps its last error.
_failed: Dict[str, Dict[str, str]] = {}


def step_failed(name: str, reason: Union[BaseException, str]) -> None:
    """Log the failure of the step ``name`` and keep it for the dashboard. ``reason``: the exception, or a sentence
    where a writer only answered that it stored nothing. A part names its step first: "Hairstyle migration, Kira"."""
    exc = reason if isinstance(reason, BaseException) else None
    logger.error("Boot step failed: %s: %s", name, reason, exc_info=exc)
    _failed[name] = {"name": name, "error": f"{type(exc).__name__}: {exc}" if exc else str(reason),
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
