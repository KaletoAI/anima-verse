"""The write gate of a variant: writers of the build wait while a sync exchanges it.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4, step 3. No lock of the core covers terrain, props,
lights AND files, so the sync gets one of its own: many writers may be inside together (:func:`writing`), or one sync
alone (:func:`exclusive`).

* **Order.** The gate is outermost: gate → ``world_write_lock`` → ``rules.layer_lock`` → ``item_write_lock`` →
  ``transaction()``, and before a prop's author mutex. The sync takes those locks while it holds the gate; whoever waited
  here with one of them in hand would never be let in.
* **Only the final write.** Never around a render, a Blender run or an LLM call: the sync would wait for it.
* **What was read before may be gone.** The sync replaces rows and files while a writer waits. A result made from something
  read before the gate is written only if that something is still the same inside (:func:`fingerprint`, :func:`watch`);
  otherwise it is dropped.
* **Waiting writers.** From the moment a sync asks, new writers wait. Those inside go on, may enter again, and pass that on
  to what they start with a copy of their context (``asyncio.to_thread``, a route's worker thread). A plain
  ``threading.Thread`` gets no copy and waits like anybody else.
* **No limit for a writer.** A finished render is not thrown away because a sync takes long. The holder writes rows and
  renames files, nothing else. A holder that hangs stops every publisher of this world until the server is restarted;
  requests are answered 409 meanwhile (``write_gate_middleware``).
* **An ordinary world** has no gate: :func:`writing` asks ``variant.is_variant()``, a dictionary lookup, and that is all.
"""
import asyncio
import hashlib
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterator, Optional

from app.core import variant
from app.core.paths import StorageNotInitialised

_POLL_S = 0.05


class GateBusy(RuntimeError):
    """The gate did not become free in time."""


class Lease:
    """One stay inside the gate. It ends when everybody who joined it has left."""
    __slots__ = ("alone", "members")

    def __init__(self, alone: bool):
        self.alone = alone
        self.members = 1


_changed = threading.Condition()
#: Guarded by _changed: how many writers are inside, and the sync that waits for them or holds the gate.
_writers = 0
_sync: Optional[Lease] = None
#: Rises when a sync gets the gate and again when it leaves: whoever looked before or meanwhile sees another number.
_syncs = 0
#: The stay this context belongs to. Never reset: a lease everybody has left counts as none.
_current: ContextVar[Optional[Lease]] = ContextVar("write_gate_lease", default=None)


def fingerprint(path: Path) -> str:
    """The content of a file as a hash, "" without one. Taken before the work and again inside the gate."""
    try:
        with open(path, "rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError:
        return ""


def watch(read: Callable[[], Any]) -> Callable[[], bool]:
    """For long work whose result replaces something: ``changed = watch(read)`` before it, ``changed()`` inside the gate.
    True when a sync has held the gate since, or held it at that moment, and ``read()`` gives something else now. What this world
    itself changed meanwhile does not count: there the later writer wins, as in a world without a gate."""
    started, before = _syncs, read() if applies() else None
    return lambda: _syncs != started and read() != before


def syncs() -> int:
    """Another number whenever a sync was, or is, in the gate since."""
    return _syncs


def sync_in_progress() -> bool:
    """A sync waits for the gate or holds it. For background work that would rather look again later than wait inside."""
    return _sync is not None


def applies() -> bool:
    """Whether this world has a gate. A damaged variant has none: no sync runs in it."""
    try:
        return variant.is_variant()
    except (variant.VariantDamaged, StorageNotInitialised):
        return False


def _enter_now() -> Optional[Lease]:
    """Join the context's own stay, or start one; None while a sync waits or holds. The caller holds _changed."""
    global _writers
    lease = _current.get()
    if lease is not None and lease.members:
        lease.members += 1
        return lease
    if _sync is not None:
        return None
    _writers += 1
    return Lease(alone=False)


def leave(lease: Lease) -> None:
    """Give back one entry; as often as it was entered."""
    global _writers, _sync, _syncs
    with _changed:
        lease.members -= 1
        if lease.members:
            return
        if lease.alone:
            _sync = None
            _syncs += 1
        else:
            _writers -= 1
        _changed.notify_all()


@contextmanager
def writing() -> Iterator[None]:
    """Around the final write of build rows or build files. Waits while a sync waits or holds, without a limit.
    Not for the event loop: there it is :func:`writing_async`."""
    if not applies():
        yield
        return
    with _changed:
        while (lease := _enter_now()) is None:
            _changed.wait()
    _current.set(lease)
    try:
        yield
    finally:
        leave(lease)


@contextmanager
def try_writing() -> Iterator[bool]:
    """For a write that can be left out: says whether it may happen now, and never waits. For readers that repair what
    they read; they may hold any lock."""
    if not applies():
        yield True
        return
    with _changed:
        lease = _enter_now()
    if lease is None:
        yield False
        return
    _current.set(lease)
    try:
        yield True
    finally:
        leave(lease)


async def enter(timeout_s: Optional[float] = None) -> Lease:
    """Enter without blocking the event loop; the caller calls :func:`leave`. GateBusy after ``timeout_s``."""
    end = None if timeout_s is None else time.monotonic() + timeout_s
    while True:
        with _changed:
            lease = _enter_now()
        if lease is not None:
            _current.set(lease)
            return lease
        if end is not None and time.monotonic() >= end:
            raise GateBusy("the world is being synchronised")
        await asyncio.sleep(_POLL_S)


@asynccontextmanager
async def writing_async() -> AsyncIterator[None]:
    """:func:`writing` for a coroutine."""
    if not applies():
        yield
        return
    lease = await enter()
    try:
        yield
    finally:
        leave(lease)


@contextmanager
def exclusive(timeout_s: float = 15.0) -> Iterator[None]:
    """For the sync: alone in the gate. GateBusy when the writers inside, or another sync, are not out after
    ``timeout_s``; either way the waiting writers go on afterwards. Blocks its thread: never on the event loop."""
    global _sync, _syncs
    end = time.monotonic() + timeout_s
    lease = Lease(alone=True)
    with _changed:
        mine = _current.get()
        if mine is not None and mine.members:
            raise RuntimeError("exclusive() inside writing() or exclusive() would wait for itself")
        if not _changed.wait_for(lambda: _sync is None, end - time.monotonic()):
            raise GateBusy("another sync holds the gate")
        _sync = lease
        try:
            drained = _changed.wait_for(lambda: not _writers, end - time.monotonic())
        except BaseException:
            _sync = None
            _changed.notify_all()
            raise
        if not drained:
            _sync = None
            _changed.notify_all()
            raise GateBusy(f"{_writers} writes did not end within {timeout_s:g} s")
        _syncs += 1
    _current.set(lease)
    try:
        yield
    finally:
        leave(lease)
