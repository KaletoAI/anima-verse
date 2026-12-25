"""Reachability probes of the media backends, side by side.

``check_availability()`` is one or two HTTP calls that may take their whole
timeout on a dead endpoint, so probing a pool one after the other cost the sum
of every backend's wait. Here a set of backends is probed on worker threads,
and the set costs about as much as its slowest member.

Two callers, two entries:

- ``start_round(backends)`` — the round after the pool was built. It runs in
  the background, nobody waits for it, and it does not run at all while the
  media master switch is off.
- ``probe(backends)`` / ``ensure_checked(backends)`` — a render that is about
  to choose a backend. It waits, but only for the backends it could use.

A backend is probed once at a time: whoever asks for one that is being probed
waits for that answer instead of sending a second request.
"""
import threading
from typing import Any, Dict, Iterable, List, Set

from app.core.log import get_logger

logger = get_logger("image_gen")

#: Probes that run at the same time. The work is waiting for a socket, not CPU.
MAX_PARALLEL = 16

_guard = threading.Lock()
#: id(backend) -> set when the probe running on it has ended.
_running: Dict[int, threading.Event] = {}
#: The part of ``_running`` that is a FIRST probe: such a backend may already
#: say it is available while its alias schema is still being read.
_first: Set[int] = set()


def _probe_one(backend: Any) -> None:
    """Probe ``backend``, or wait for the probe that already runs on it."""
    key = id(backend)
    with _guard:
        done = _running.get(key)
        mine = done is None
        if mine:
            done = _running[key] = threading.Event()
            if not getattr(backend, "checked", True):
                _first.add(key)
    if not mine:
        done.wait()
        return
    try:
        answer = False
        try:
            answer = bool(backend.check_availability())
        except Exception as e:  # noqa: BLE001 — one broken probe must not end the round
            logger.error("%s: availability probe failed: %s", backend.name, e)
            backend.available = False
        # A check that only answers and sets nothing still counts as checked.
        if not getattr(backend, "checked", True):
            backend.available = answer
    finally:
        with _guard:
            _running.pop(key, None)
            _first.discard(key)
        done.set()


def probe(backends: Iterable[Any]) -> None:
    """Probe every backend now, side by side, and return when all answered."""
    todo: List[Any] = list(backends)
    if len(todo) < 2:
        for b in todo:
            _probe_one(b)
        return
    lock = threading.Lock()

    def _work() -> None:
        while True:
            with lock:
                if not todo:
                    return
                b = todo.pop(0)
            _probe_one(b)

    # Daemon threads: a hanging endpoint never holds up the end of the process.
    workers = [threading.Thread(target=_work, daemon=True, name=f"backend-probe-{i}")
               for i in range(min(MAX_PARALLEL, len(todo)))]
    for t in workers:
        t.start()
    for t in workers:
        t.join()


def ensure_checked(backends: Iterable[Any]) -> List[Any]:
    """Probe the backends nobody has checked yet and wait for them. Returns
    the ones that were unchecked, so the caller does not probe them again."""
    todo = list(backends)
    with _guard:
        new = [b for b in todo if not getattr(b, "checked", True) or id(b) in _first]
    probe(new)
    return new


def start_round(backends: Iterable[Any]) -> bool:
    """Probe every enabled backend in the background. False = not started:
    media generation is switched off, or there is nothing to probe."""
    from app.imagegen.base import media_generation_enabled
    todo = [b for b in backends if b.instance_enabled]
    if not todo or not media_generation_enabled():
        return False

    def _round() -> None:
        probe(todo)
        logger.info("%d/%d media backend(s) reachable",
                    sum(1 for b in todo if b.available), len(todo))

    threading.Thread(target=_round, daemon=True, name="backend-probe-round").start()
    return True
