"""Route searches in a worker process of their own (plan "route worker").

A route search (``nav_grid.route_detailed``) is pure CPU work in Python: on a
large world it can hold the GIL for minutes, and in the server that stalls
every request, every stream and every tick at once. ``route(start, goal, ctx)``
hands one search to one of ``ROUTE_WORKERS`` long-lived worker processes and
waits for its answer; the caller stays where it was (a skill, a motion order,
a wanderer tick) and gets exactly what ``nav_grid.route`` would have returned.

- **Start method** spawn (forking a threaded server copies held locks). Each
  worker is a ``Process(daemon=True)``; ``enable()`` (the server lifespan)
  starts both on a daemon thread so the first player route pays no process
  start. Without ``enable()`` (scripts, smokes, ``queue_cli``) every search
  runs in-process — the state "not enabled", not a switch. There is no
  configuration: every number is a module constant.
- **World in the worker**: the server builds the ``NavContext`` as before and
  ships ``nav_grid.context_state(ctx)`` plus — for a context that reads the
  world's tiles and has relief — ``heightfield.tile_inputs()``; the worker
  rebuilds the context (``context_from_state``) and adopts the tile inputs
  (``heightfield.adopt_tile_inputs``), so it computes on exactly the snapshot
  the server checked and never opens a database (``sqlite3.connect`` raises
  ``WorkerDatabaseAccess`` there). A context is shipped once per worker and
  shipping key ``(ctx._token, ctx._hf_generation)``.
- **In-process even when enabled**: a context without a token (hand-built, a
  ``dataclasses.replace`` copy) or of a subclass of ``NavContext`` (its
  methods would not survive the state), a STALE context (world tiles, relief,
  and a ``_hf_generation`` that is not the current one — the heights moved
  under it, and in-process it computes on the current tiles exactly as
  before), and a request whose payload does not pickle.
- **Protocol** (pickled tuples over a pipe): server -> worker
  ``("ctx", key, state, tile_inputs | None)``, ``("route", req_id, key, start,
  goal, max_expansions, max_seconds)``, ``("where",)``, ``("stop",)``; worker
  -> server ``("ok", req_id, RouteResult, rss_mb)``, ``("ok", 0, (nav_grid
  file, route_worker file))`` for ``where``, ``("err", req_id, "<type>:
  <text>", "<traceback>")`` — raised in the caller as ``RouteWorkerError``.
  Start and goal are checked in the server (``nav_grid.finite_point``), so a
  NaN raises ``ValueError`` at the caller as before.
- **Waiting** with ``multiprocessing.connection.wait([conn, sentinel])``: a
  dead worker is seen at once, not at the reply timeout; ``REPLY_TIMEOUT_S``
  only guards against a hung, living worker (it is ended and replaced, the
  answer is ``None`` with failure ``"timeout"``).
- **Crash**: a worker that dies during a request (out of memory, killed) is
  replaced and the request runs again on the fresh worker, at most
  ``CRASH_RETRIES`` times; then the answer is ``None`` with failure
  ``"crashed"`` — never in-process, a server that just lost a worker to
  memory must not take the same search on itself. A worker found dead between
  requests is replaced when a request needs its place.
- **Restart storm**: a restart (any start of a replacement — death, crash,
  timeout, a failed start — but not the first start after ``enable`` and
  not recycling) is allowed while fewer than ``STORM_RESTARTS`` restarts lie
  in the last ``STORM_WINDOW_S``; else no worker starts until
  ``STORM_PAUSE_S`` after the last restart, then the history is empty. A
  request only takes a place whose worker lives or may start; with none, the
  answer is ``None`` with failure ``"unavailable"``.
- **Classes**: ``priority="interactive"`` (a chat turn, a player action) may
  take any free worker, ``"background"`` (wanderers, forced-rule journeys)
  at most ``BACKGROUND_SLOTS`` at once — so a worker stays free for players.
  Interactive requests are served before background ones, FIFO within a
  class, on the free worker with the smallest index; a request that finds no
  worker within ``QUEUE_TIMEOUT_S`` answers ``None`` with failure
  ``"queue_timeout"``.
- **Recycling**: every answer carries the worker's resident memory; above
  ``WORKER_RSS_MAX_MB`` the worker is ended after its answer and started
  fresh for the next request (event ``recycles``; no restart, no storm).
- None of the failures ``"timeout"``, ``"crashed"``, ``"queue_timeout"``,
  ``"unavailable"`` (:data:`WORKER_FAILURES`) is a search result: ``route_result``
  answers them with points None, and :func:`route` raises
  :class:`RouteUnavailable` for them instead of None, so the travel engine
  reports ``route_unavailable`` ("try again later", nothing stored) and never
  "no route".
- **End**: ``shutdown()`` (the lifespan exit) sets ``_closing`` first and
  wakes every waiter; from then on every running, waiting and new request
  returns ``None`` with failure ``"unavailable"`` — no retry, no new worker,
  no in-process search in a server that is ending. Idle workers get
  ``("stop",)``, computing ones are terminated; after ``STOP_GRACE_S`` the
  rest is terminated, then killed. Every worker also watches the server
  (``refit_pool.watch_parent``) and ends when it is gone.
- **Negative memo**: a DETERMINISTIC failure (``nav_grid.DETERMINISTIC_FAILURES``)
  of a leg is remembered per built context — key ``(ctx._token,
  nav_grid.leg_signature(ctx, start, goal), <the expansion limit, None
  resolved to NAV_MAX_EXPANSIONS>)``, at most
  ``NEG_MEMO_MAX`` entries, least recently used first out — and the same
  leg on the same context answers it again without a search (event
  ``memo_hits``). It sits in front of both ways (worker and in-process)
  and is asked ONCE per request, before the queue. Only a context with a
  token, of the exact type, that reads the world's tiles and is not stale
  takes part; ``nav_grid.invalidate_nav_cache`` empties it.
- **Measurement**: ``hot_path_stats.record("route_worker", ...)`` per worker
  request (``wait_ms``, ``ms``, ``rss_mb``) and
  ``hot_path_stats.count("route_worker_events", key)`` per event; ``stats()``
  mirrors the event counts for the smokes. Technical time only
  (``time.monotonic()``); the search keeps its own CPU-time budget.
"""
from __future__ import annotations

import itertools
import logging
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

#: Worker processes the server keeps.
ROUTE_WORKERS = 2
#: Background searches (wanderers, forced-rule journeys) computing at once.
BACKGROUND_SLOTS = 1
#: Seconds a worker may take for one answer before it counts as hung: 5 *
#: ``nav_grid.NAV_MAX_SECONDS`` (480 s of search CPU time). Only the guard
#: against a hung, living worker — a dead one is seen through its sentinel.
REPLY_TIMEOUT_S = 5 * 480.0
#: Seconds a request waits for a free worker (scaled 4x with NAV_MAX_SECONDS).
QUEUE_TIMEOUT_S = 600.0
#: Re-runs on a fresh worker after a worker died in the middle of a request.
CRASH_RETRIES = 1
#: At most this many restarts within ``STORM_WINDOW_S`` seconds ...
STORM_RESTARTS = 5
STORM_WINDOW_S = 60.0
#: ... else no worker starts until this many seconds after the last restart.
STORM_PAUSE_S = 30.0
#: A worker whose resident memory exceeds this (MiB) is restarted after its answer.
WORKER_RSS_MAX_MB = 1500
#: Entries of the negative memo.
NEG_MEMO_MAX = 512
#: Seconds ``shutdown`` gives a stopped worker before it is terminated, then killed.
STOP_GRACE_S = 2.0
#: Request classes (``priority``).
PRIORITIES = ("interactive", "background")
#: The search failures of ``nav_grid`` (counted as ``failures``).
_SEARCH_FAILURES = frozenset({"no_endpoint", "exhausted", "expansions", "seconds"})
#: The answers without a search result: no worker could search (the server
#: stops, no worker could be started, the queue wait ran out, the worker died
#: or hung). Not a verdict about the way — :func:`route` raises
#: :class:`RouteUnavailable` for them.
WORKER_FAILURES = frozenset({"unavailable", "queue_timeout", "crashed", "timeout"})


class RouteUnavailable(RuntimeError):
    """No search ran for a leg (``failure`` in :data:`WORKER_FAILURES`): the
    way is unknown, not blocked. Raised by :func:`route`; the travel engine
    turns it into the reason ``route_unavailable``, which every caller
    treats as "try again later" and never stores."""

    def __init__(self, failure: str):
        super().__init__(f"route search unavailable ({failure})")
        self.failure = failure


class RouteWorkerError(RuntimeError):
    """A search raised in the worker; ``worker_traceback`` is its traceback there."""

    def __init__(self, message: str, worker_traceback: str = ""):
        super().__init__(message)
        self.worker_traceback = worker_traceback


class WorkerDatabaseAccess(RuntimeError):
    """A route worker process tried to open a database."""


class _Slot:
    """One worker place: its process and pipe, the shipping key it holds, and
    whether a request has it reserved (``busy``; ``klass`` its priority)."""

    def __init__(self, index: int):
        self.index = index
        self.proc: Any = None
        self.conn: Any = None
        self.send_lock = threading.Lock()
        self.key: Optional[Tuple[Any, Any]] = None
        self.busy = False
        self.klass: Optional[str] = None
        # Started at least once since the last enable(): a further start is a restart.
        self.started = False
        # The enable()/shutdown() life the reservation belongs to (``_epoch``).
        self.epoch = 0


#: True inside a worker process (``_worker_main``): ``enable`` does nothing there.
_IN_WORKER = False
_cond = threading.Condition()
_slots: List[_Slot] = []
_enabled = False
#: Set by ``shutdown``, cleared by ``enable``: every request answers "unavailable".
_closing = False
#: Raised by ``shutdown``: a reservation of an older life sees its end even
#: after a quick ``enable`` cleared ``_closing`` again.
_epoch = 0
_stats: Dict[str, int] = {}
_stats_lock = threading.Lock()
_req_ids = itertools.count(1)
#: Waiting requests as (priority, ticket), under ``_cond``; tickets give FIFO.
_waiting: List[Tuple[str, int]] = []
_tickets = itertools.count(1)
#: Monotonic times of the restarts in the storm window (``_storm_lock``).
_restart_times: List[float] = []
_storm_lock = threading.Lock()
#: The negative memo: key -> the remembered failure, oldest use first (``_memo_lock``).
_memo: "OrderedDict[Tuple[Any, ...], str]" = OrderedDict()
_memo_lock = threading.Lock()


# ── bookkeeping ─────────────────────────────────────────────────────────

def _event(key: str) -> None:
    with _stats_lock:
        _stats[key] = _stats.get(key, 0) + 1
    from app.core import hot_path_stats
    hot_path_stats.count("route_worker_events", key)


def stats() -> Dict[str, int]:
    """The event counts since process start or ``_reset_for_tests`` (smokes only)."""
    with _stats_lock:
        return dict(_stats)


def _reset_for_tests() -> None:
    """Empty the counters, the restart history and the negative memo (smokes
    only). The workers' shipping keys stay: an unchanged context is never
    shipped again."""
    with _stats_lock:
        _stats.clear()
    with _storm_lock:
        _restart_times.clear()
    memo_clear()


# ── negative memo ───────────────────────────────────────────────────────

def memo_clear() -> None:
    """Forget every remembered failure (``nav_grid.invalidate_nav_cache``, smokes)."""
    with _memo_lock:
        _memo.clear()


def memo_size() -> int:
    """How many failures are remembered (smokes only)."""
    with _memo_lock:
        return len(_memo)


def _memo_key(ctx: Any, start: Tuple[float, float], goal: Tuple[float, float],
              max_expansions: Optional[int]) -> Optional[Tuple[Any, ...]]:
    """The memo key of a leg, or None when this context takes no part.

    The order of the checks is the contract (decision 3): a token, the exact
    type ``NavContext``, a context that reads the world's tiles, not stale —
    only then is ``leg_signature`` asked (a ``ctx`` of None never reaches it).
    The token stands for the built context: a new build (a world change, an
    invalidated cache) is a new token and never sees an older failure.

    What is bit-identical between a hit and a search is ``points`` (None),
    not always ``failure``: ``max_seconds`` is not in the key, so a leg
    remembered as "expansions" answers that reason again even to a request
    whose own time budget would have stopped it first (decision 7).

    The expansion limit enters the key RESOLVED (None -> the current
    ``nav_grid.NAV_MAX_EXPANSIONS``), so a changed default limit never
    answers with a failure found under the old one."""
    from app.core import nav_grid
    if getattr(ctx, "_token", None) is None or type(ctx) is not nav_grid.NavContext:
        return None
    if not ctx.world_tiles or _stale(ctx):
        return None
    limit = nav_grid.NAV_MAX_EXPANSIONS if max_expansions is None else max_expansions
    return (ctx._token, nav_grid.leg_signature(ctx, start, goal), limit)


def _memo_get(key: Tuple[Any, ...]) -> Optional[str]:
    """The remembered failure of ``key`` (now the most recently used), or None."""
    with _memo_lock:
        failure = _memo.get(key)
        if failure is not None:
            _memo.move_to_end(key)
        return failure


def _memo_put(key: Tuple[Any, ...], ctx: Any, result: Any) -> None:
    """Remember ``result`` under ``key`` when it is a deterministic failure
    and the heights did not move while it was searched (the answer belongs
    to the context's generation). At most ``NEG_MEMO_MAX`` entries."""
    from app.core import heightfield, nav_grid
    if result.points is not None or result.failure not in nav_grid.DETERMINISTIC_FAILURES:
        return
    if heightfield.generation() != ctx._hf_generation:
        return
    with _memo_lock:
        _memo[key] = result.failure
        _memo.move_to_end(key)
        while len(_memo) > max(0, int(NEG_MEMO_MAX)):
            _memo.popitem(last=False)


# ── restart storm ───────────────────────────────────────────────────────

def _storm_allows(now: float) -> bool:
    """May a restart happen now? Fewer than ``STORM_RESTARTS`` restarts in
    the last ``STORM_WINDOW_S``, or ``STORM_PAUSE_S`` passed since the last
    one (the history is emptied then). Caller holds ``_storm_lock``."""
    _restart_times[:] = [t for t in _restart_times if now - t < STORM_WINDOW_S]
    if len(_restart_times) < STORM_RESTARTS:
        return True
    if now - _restart_times[-1] >= STORM_PAUSE_S:
        _restart_times.clear()
        return True
    return False


def _startable(slot: _Slot) -> bool:
    """Could a worker start on ``slot`` now? A first start always may."""
    if not slot.started:
        return True
    with _storm_lock:
        return _storm_allows(time.monotonic())


def _take_restart() -> bool:
    """Book one restart in the storm history; False (nothing booked) during a storm."""
    with _storm_lock:
        now = time.monotonic()
        if not _storm_allows(now):
            return False
        _restart_times.append(now)
        return True


def enabled() -> bool:
    """Do searches go to the worker processes (the server, after ``enable``)?"""
    return _enabled and not _IN_WORKER


def _alive(proc: Any) -> bool:
    try:
        return proc is not None and bool(proc.is_alive())
    except (OSError, ValueError, AssertionError):
        return False


def worker_pids() -> List[Optional[int]]:
    """The PID of each living worker, ``None`` for a place without one (index = worker)."""
    with _cond:
        procs = [slot.proc for slot in _slots]
    return [proc.pid if _alive(proc) else None for proc in procs]


# ── lifetime ────────────────────────────────────────────────────────────

def enable() -> None:
    """Send searches to worker processes (the server lifespan; smokes that test
    it) and start the workers on a daemon thread. Ends a previous ``shutdown``'s
    ``_closing``. Does nothing inside a worker."""
    global _enabled, _closing
    if _IN_WORKER:
        return
    with _cond:
        _closing = False
        _enabled = True
        if not _slots:
            _slots.extend(_Slot(i) for i in range(ROUTE_WORKERS))
        for slot in _slots:
            if not slot.busy and not _alive(slot.proc):
                slot.started = False
    threading.Thread(target=_warm_start, name="route-worker-start", daemon=True).start()


def _warm_start() -> None:
    """Start every free place without a living worker (the first start is no restart)."""
    for slot in list(_slots):
        with _cond:
            if _closing or not _enabled or slot.busy or _alive(slot.proc):
                continue
            slot.busy, slot.klass, slot.epoch = True, "start", _epoch
        try:
            _ensure_worker(slot)
        except Exception:  # noqa: BLE001 — the next request tries again
            logger.exception("Route worker %d: start failed", slot.index)
        finally:
            _release(slot)


def _start(slot: _Slot) -> None:
    """Start the worker of ``slot`` (spawn, daemon) with a fresh pipe."""
    import multiprocessing
    mp = multiprocessing.get_context("spawn")
    parent_conn, child_conn = mp.Pipe(duplex=True)
    proc = mp.Process(target=_worker_main, args=(child_conn, os.getpid()),
                      name=f"route-worker-{slot.index}", daemon=True)
    try:
        proc.start()
    except BaseException:
        parent_conn.close()
        raise
    finally:
        # The server's copy of the child's end: without closing it, a dead
        # worker would never give an EOF.
        child_conn.close()
    slot.proc, slot.conn, slot.key = proc, parent_conn, None
    logger.info("Route worker %d: started (pid %s)", slot.index, proc.pid)


def _discard(slot: _Slot) -> None:
    """End the worker of ``slot`` (if any) and forget it and its shipping key."""
    proc, conn = slot.proc, slot.conn
    slot.proc, slot.conn, slot.key = None, None, None
    if proc is not None:
        if _alive(proc):
            try:
                proc.terminate()
            except (OSError, ValueError, AttributeError):
                pass
        _end_processes([proc], 0.5)
    if conn is not None:
        try:
            conn.close()
        except OSError:
            pass


def _end_processes(procs: List[Any], grace: float) -> None:
    """Wait up to ``grace`` seconds for ``procs`` to end, then SIGTERM, then SIGKILL."""
    deadline = time.monotonic() + grace
    for proc in procs:
        try:
            proc.join(max(0.0, deadline - time.monotonic()))
        except (OSError, ValueError, AssertionError):
            pass
    rest = [p for p in procs if _alive(p)]
    for proc in rest:
        try:
            proc.terminate()
        except (OSError, ValueError, AttributeError):
            pass
    for proc in rest:
        try:
            proc.join(0.5)
            if proc.is_alive():
                proc.kill()
                proc.join(1.0)
        except (OSError, ValueError, AssertionError, AttributeError):
            pass


def _ending(slot: _Slot) -> bool:
    """Has the server stopped since ``slot`` was reserved (or is it stopping)?"""
    return _closing or slot.epoch != _epoch


def _ensure_worker(slot: _Slot) -> bool:
    """A living worker on the reserved ``slot``: a dead one is replaced, a
    missing one started. False when none could be had (the server stops, a
    restart storm, or the start failed). A start after the first since
    ``enable`` (or since a recycling) is a restart: it needs room in the
    storm history and is booked there even when the start then fails."""
    if _alive(slot.proc):
        return True
    if slot.proc is not None:
        if _ending(slot):
            # The orderly end terminated it: no crash.
            _discard(slot)
            return False
        _event("crashes")
        logger.warning("Route worker %d: found dead (exit code %s), replacing it",
                       slot.index, getattr(slot.proc, "exitcode", None))
        _discard(slot)
    if _ending(slot):
        return False
    if slot.started:
        if not _take_restart():
            logger.warning("Route worker %d: restart storm (%d restarts in %.0f s), "
                           "no new worker for now", slot.index, STORM_RESTARTS,
                           STORM_WINDOW_S)
            return False
        _event("restarts")
    first = not slot.started
    slot.started = True
    try:
        _start(slot)
    except Exception:  # noqa: BLE001
        logger.exception("Route worker %d: start failed", slot.index)
        if first:
            # A failed start counts in the storm window like a restart.
            with _storm_lock:
                _restart_times.append(time.monotonic())
            _event("restarts")
        return False
    if _ending(slot):
        _discard(slot)
        return False
    return True


def shutdown() -> None:
    """End the workers (the lifespan exit) and stop sending searches to them.
    ``_closing`` first: every running, waiting and new request answers
    ``None`` ("unavailable") until the next ``enable``. Idle workers get
    ``("stop",)``, computing ones are terminated; after ``STOP_GRACE_S``
    whatever is left is terminated, then killed."""
    global _enabled, _closing, _epoch
    if _IN_WORKER:
        return
    with _cond:
        _closing = True
        _enabled = False
        _epoch += 1
        idle = [slot for slot in _slots if not slot.busy]
        for slot in idle:
            slot.busy, slot.klass = True, "stop"
        computing = [slot.proc for slot in _slots
                     if slot not in idle and slot.proc is not None]
        _cond.notify_all()
    for proc in computing:
        try:
            proc.terminate()
        except (OSError, ValueError, AttributeError):
            pass
    for slot in idle:
        if _alive(slot.proc) and slot.conn is not None:
            try:
                with slot.send_lock:
                    slot.conn.send(("stop",))
            except (OSError, ValueError):
                pass
    procs = [slot.proc for slot in idle if slot.proc is not None] + computing
    _end_processes(procs, STOP_GRACE_S)
    for slot in idle:
        _discard(slot)
    with _cond:
        for slot in idle:
            slot.busy, slot.klass = False, None
        _cond.notify_all()
    if procs:
        logger.info("Route worker: %d worker process(es) ended", len(procs))


# ── assignment ──────────────────────────────────────────────────────────

def _my_turn(priority: str, ticket: int) -> bool:
    """Is it this waiter's turn? Interactive before background, FIFO within a
    class, and background only while fewer than ``BACKGROUND_SLOTS`` places
    compute background requests. Caller holds ``_cond``."""
    interactive = [t for p, t in _waiting if p == "interactive"]
    if priority == "interactive":
        return ticket == min(interactive)
    if interactive:
        return False
    if ticket != min(t for p, t in _waiting if p == "background"):
        return False
    busy_bg = sum(1 for slot in _slots if slot.busy and slot.klass == "background")
    return busy_bg < BACKGROUND_SLOTS


def _acquire(priority: str, index: Optional[int] = None) -> Any:
    """Reserve a place: on its turn (``_my_turn``), the free place with the
    smallest index whose worker lives or may start (``index`` given: that
    place, outside the queue — smokes only). Returns the ``_Slot``, or the
    failure ``"unavailable"`` (the server stops, not enabled, or no place
    lives or may start) or ``"queue_timeout"`` (no place within
    ``QUEUE_TIMEOUT_S``)."""
    deadline = time.monotonic() + QUEUE_TIMEOUT_S
    entry = (priority, next(_tickets))
    with _cond:
        if index is None:
            _waiting.append(entry)
        try:
            while True:
                if _closing or not _enabled:
                    return "unavailable"
                if index is not None or _my_turn(*entry):
                    usable = [slot for slot in _slots
                              if slot.busy or _alive(slot.proc) or _startable(slot)]
                    if not usable:
                        return "unavailable"
                    for slot in usable:
                        if not slot.busy and (index is None or slot.index == index):
                            slot.busy, slot.klass, slot.epoch = True, priority, _epoch
                            return slot
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return "queue_timeout"
                # Woken by every release; the cap re-checks a storm pause that ends.
                _cond.wait(min(remaining, 1.0))
        finally:
            if index is None:
                _waiting.remove(entry)
                # Leaving the line can make it the next waiter's turn.
                _cond.notify_all()


def _release(slot: _Slot) -> None:
    """Give the place back; a dead worker, or any worker while the server
    stops, is ended and forgotten first."""
    if slot.proc is not None and (_ending(slot) or not _alive(slot.proc)):
        _discard(slot)
    with _cond:
        if slot.epoch != _epoch and slot.proc is None:
            # Reserved before a shutdown(): the next start is a first start again.
            slot.started = False
        slot.busy, slot.klass = False, None
        _cond.notify_all()


def _send(slot: _Slot, payload: bytes) -> bool:
    """Write one pickled message; False when the pipe is broken (the worker died)."""
    try:
        with slot.send_lock:
            slot.conn.send_bytes(payload)
        return True
    except (OSError, ValueError, EOFError):
        return False


def _receive(slot: _Slot, req_id: int, timeout: float) -> Tuple[str, Any]:
    """Wait for the answer to ``req_id``: ("msg", message), ("dead", None) or
    ("timeout", None)."""
    from multiprocessing.connection import wait
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "timeout", None
        try:
            ready = wait([slot.conn, slot.proc.sentinel], remaining)
        except (OSError, ValueError):
            return "dead", None
        if not ready:
            return "timeout", None
        if slot.conn in ready:
            try:
                msg = slot.conn.recv()
            except (EOFError, OSError, ValueError):
                return "dead", None
            if isinstance(msg, tuple) and len(msg) >= 2 and msg[1] == req_id:
                return "msg", msg
            continue
        return "dead", None


def _dumps(msg: Tuple[Any, ...]) -> Optional[bytes]:
    """The pickled message, or None when it does not pickle (the stream stays intact)."""
    from multiprocessing.reduction import ForkingPickler
    try:
        return bytes(ForkingPickler.dumps(msg))
    except Exception:  # noqa: BLE001 — PicklingError, TypeError, AttributeError, RuntimeError
        return None


# ── the search ──────────────────────────────────────────────────────────

def _no_route(failure: str) -> Any:
    from app.core.nav_grid import RouteResult
    return RouteResult(None, 0, failure, "")


def _finish(result: Any) -> Any:
    if result.points is None and result.failure in _SEARCH_FAILURES:
        _event("failures")
    return result


def _in_process(start_xz: Any, goal_xz: Any, ctx: Any, max_expansions: Optional[int],
                max_seconds: Optional[float]) -> Any:
    from app.core import nav_grid
    return _finish(nav_grid.route_detailed(start_xz, goal_xz, ctx,
                                           max_expansions=max_expansions,
                                           max_seconds=max_seconds))


def _stale(ctx: Any) -> bool:
    """A world-tiles context with relief whose heights belong to an older
    heightfield generation."""
    from app.core import heightfield
    return bool(ctx.world_tiles and ctx.has_relief
                and ctx._hf_generation != heightfield.generation())


def route_result(start_xz: Any, goal_xz: Any, ctx: Any = None, *,
                 priority: str = "interactive", max_expansions: Optional[int] = None,
                 max_seconds: Optional[float] = None) -> Any:
    """``nav_grid.route_detailed`` — in a worker process once ``enable`` ran
    (see the module docstring for what stays in-process). ``ctx`` None builds
    the current context here, in the server. A failure without a search
    result is ``RouteResult(None, 0, <failure>, "")`` with ``failure`` in
    :data:`WORKER_FAILURES`: ``unavailable`` (the server stops, or no worker
    could be started), ``queue_timeout``, ``crashed`` or ``timeout``; an
    exception of the search in the worker is raised as ``RouteWorkerError``.

    The order of the checks is the contract: the points first (``ValueError``
    at the caller), then ``_closing`` (a server that is ending never searches
    in-process), then the context (no token or a subclass -> in-process; stale
    -> in-process), then the negative memo (asked once, before any queue; a
    hit answers ``RouteResult(None, 0, <remembered failure>, "")``), then
    "not enabled" -> in-process, else a worker."""
    from app.core import loop_guard, nav_grid
    loop_guard.check("route_worker")
    if priority not in PRIORITIES:
        raise ValueError(f"unknown route priority {priority!r}")
    start = nav_grid.finite_point(start_xz, "start")
    goal = nav_grid.finite_point(goal_xz, "goal")
    _event("requests")
    if _closing:
        _event("unavailable")
        return _no_route("unavailable")
    if ctx is None:
        ctx = nav_grid.build_nav_context()
    if getattr(ctx, "_token", None) is None or type(ctx) is not nav_grid.NavContext:
        _event("inprocess")
        return _in_process(start_xz, goal_xz, ctx, max_expansions, max_seconds)
    if _stale(ctx):
        _event("stale_ctx")
        return _in_process(start_xz, goal_xz, ctx, max_expansions, max_seconds)
    key = _memo_key(ctx, start, goal, max_expansions)
    if key is not None:
        failure = _memo_get(key)
        if failure is not None:
            # No warning line: the first search of this leg wrote it already.
            _event("memo_hits")
            return _no_route(failure)
    if not enabled():
        _event("inprocess")
        result = _in_process(start_xz, goal_xz, ctx, max_expansions, max_seconds)
    else:
        result = _via_worker(start, goal, ctx, priority, max_expansions, max_seconds)
    if key is not None:
        _memo_put(key, ctx, result)
    return result


def route(start_xz: Any, goal_xz: Any, ctx: Any = None, *,
          priority: str = "interactive", max_expansions: Optional[int] = None,
          max_seconds: Optional[float] = None) -> Optional[List[Tuple[float, float]]]:
    """``nav_grid.route`` through :func:`route_result` — the same waypoints,
    None for a search that found no way. A request no search answered
    (failure in :data:`WORKER_FAILURES`) raises :class:`RouteUnavailable`
    instead of None: "no worker searched" must never read as "no way"."""
    result = route_result(start_xz, goal_xz, ctx, priority=priority,
                          max_expansions=max_expansions, max_seconds=max_seconds)
    if result.points is None and result.failure in WORKER_FAILURES:
        raise RouteUnavailable(result.failure)
    return result.points


def _via_worker(start: Tuple[float, float], goal: Tuple[float, float], ctx: Any,
                priority: str, max_expansions: Optional[int],
                max_seconds: Optional[float]) -> Any:
    from app.core import nav_grid
    t0 = time.monotonic()
    slot = _acquire(priority)
    if slot == "queue_timeout":
        _event("queue_timeouts")
        logger.warning("Route worker: no free worker in %.1f s for a %s search",
                       QUEUE_TIMEOUT_S, priority)
        return _no_route("queue_timeout")
    if not isinstance(slot, _Slot):
        _event("unavailable")
        return _no_route("unavailable")
    waited = time.monotonic() - t0
    try:
        crashes = 0
        while True:
            if not _ensure_worker(slot):
                _event("unavailable")
                return _no_route("unavailable")
            outcome, value = _ask(slot, start, goal, ctx, max_expansions, max_seconds)
            if outcome == "fallback":
                if crashes:
                    # After a crash the answer is "crashed", never an
                    # in-process search (decision 10).
                    logger.warning("RouteWorkerCrashed: worker %d died during the search "
                                   "%s -> %s and the retry could not ship the context; "
                                   "no route", slot.index, start, goal)
                    return _no_route("crashed")
                break
            if outcome == "dead":
                if _ending(slot):
                    _event("unavailable")
                    return _no_route("unavailable")
                _event("crashes")
                logger.warning("Route worker %d: died during a search (exit code %s)",
                               slot.index, getattr(slot.proc, "exitcode", None))
                _discard(slot)
                if crashes < CRASH_RETRIES:
                    # Once more on a fresh worker (the restart is a storm restart).
                    crashes += 1
                    continue
                logger.warning("RouteWorkerCrashed: worker %d died during the search "
                               "%s -> %s %d time(s); no route", slot.index, start, goal,
                               crashes + 1)
                return _no_route("crashed")
            if outcome == "timeout":
                _event("timeouts")
                logger.warning("Route worker %d: no answer in %.1f s, replacing it",
                               slot.index, REPLY_TIMEOUT_S)
                _discard(slot)
                if not _ending(slot):
                    _ensure_worker(slot)
                return _no_route("timeout")
            result, rss_mb = value
            from app.core import hot_path_stats
            hot_path_stats.record("route_worker", {
                "wait_ms": waited * 1000.0,
                "ms": (time.monotonic() - t0) * 1000.0,
                "rss_mb": rss_mb})
            if rss_mb > WORKER_RSS_MAX_MB:
                _recycle(slot, rss_mb)
            if result.failure in ("expansions", "seconds") and result.detail:
                # The give-up line the worker did not write (log_give_up=False).
                nav_grid.logger.warning(result.detail)
            return _finish(result)
    finally:
        _release(slot)
    # Outside the reservation: an in-process search never holds a worker place,
    # and a server that is ending never searches in-process.
    if _closing:
        _event("unavailable")
        return _no_route("unavailable")
    return _in_process(start, goal, ctx, max_expansions, max_seconds)


def _ask(slot: _Slot, start: Tuple[float, float], goal: Tuple[float, float], ctx: Any,
         max_expansions: Optional[int], max_seconds: Optional[float]) -> Tuple[str, Any]:
    """One request to the living worker of the reserved ``slot``: the context
    first when the worker does not hold it. Returns ("ok", (result, rss_mb)),
    ("fallback", None) (stale while shipping, or a payload that does not
    pickle: compute in-process), ("dead", None) or ("timeout", None); an
    exception of the search in the worker is raised as ``RouteWorkerError``."""
    from app.core import heightfield, nav_grid
    key = (ctx._token, ctx._hf_generation)
    if slot.key != key:
        state = nav_grid.context_state(ctx)
        tiles = None
        if ctx.world_tiles and ctx.has_relief:
            tiles = heightfield.tile_inputs()
            if heightfield.generation() != ctx._hf_generation:
                # The heights moved while this request ran: the context is stale.
                _event("stale_ctx")
                return "fallback", None
        payload = _dumps(("ctx", key, state, tiles))
        if payload is None:
            _event("inprocess")
            return "fallback", None
        if not _send(slot, payload):
            return "dead", None
        slot.key = key
        _event("ctx_ships")
    req_id = next(_req_ids)
    payload = _dumps(("route", req_id, key, start, goal, max_expansions, max_seconds))
    if payload is None:
        _event("inprocess")
        return "fallback", None
    if not _send(slot, payload):
        return "dead", None
    outcome, msg = _receive(slot, req_id, REPLY_TIMEOUT_S)
    if outcome != "msg":
        return outcome, None
    if msg[0] == "err":
        # The worker may have lost its context: ship it again next time.
        slot.key = None
        raise RouteWorkerError(str(msg[2]), str(msg[3]) if len(msg) > 3 else "")
    return "ok", (msg[2], float(msg[3]))


def _recycle(slot: _Slot, rss_mb: float) -> None:
    """End the worker of ``slot`` after its answer because it grew past
    ``WORKER_RSS_MAX_MB``; the next request starts a fresh one as a FIRST
    start (no restart, outside the storm history)."""
    _event("recycles")
    logger.info("Route worker %d: %.0f MiB resident (limit %d), recycling it",
                slot.index, rss_mb, WORKER_RSS_MAX_MB)
    proc, conn = slot.proc, slot.conn
    try:
        with slot.send_lock:
            conn.send(("stop",))
    except (OSError, ValueError, AttributeError):
        pass
    slot.proc, slot.conn, slot.key = None, None, None
    slot.started = False
    _end_processes([proc], 0.5)
    try:
        conn.close()
    except (OSError, AttributeError):
        pass


def worker_code_paths() -> List[Optional[Tuple[str, str]]]:
    """``(nav_grid.__file__, route_worker.__file__)`` as each worker loaded
    them (index = worker; ``None`` for a place without an answer)."""
    out: List[Optional[Tuple[str, str]]] = []
    for index in range(len(_slots)):
        slot = _acquire("interactive", index) if enabled() else None
        if not isinstance(slot, _Slot):
            out.append(None)
            continue
        try:
            payload = _dumps(("where",))
            if not _ensure_worker(slot) or payload is None or not _send(slot, payload):
                out.append(None)
                continue
            outcome, msg = _receive(slot, 0, REPLY_TIMEOUT_S)
            out.append(tuple(msg[2]) if outcome == "msg" and msg[0] == "ok" else None)
        finally:
            _release(slot)
    return out


# ── the worker process ──────────────────────────────────────────────────

def _no_database(*_args: Any, **_kwargs: Any) -> Any:
    raise WorkerDatabaseAccess("a route worker process never opens a database")


def _rss_mb() -> float:
    """Resident memory of this process in MiB (``/proc/self/statm``)."""
    try:
        with open("/proc/self/statm") as fh:
            pages = int(fh.read().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE") / (1024.0 * 1024.0)
    except (OSError, ValueError, IndexError):
        return 0.0


def _worker_main(conn: Any, parent_pid: int) -> None:
    """The worker process: no database, one BLAS thread, ends with the server;
    then answers messages until ``("stop",)`` or the pipe closes. An exception
    of one search goes back as ``("err", ...)`` and the loop goes on."""
    global _IN_WORKER
    _IN_WORKER = True
    import signal
    # Ctrl+C in a foreground server would print one traceback per worker.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    from app.core.refit_pool import watch_parent
    watch_parent(int(parent_pid))
    # numpy is not imported yet in a fresh spawned worker: these take effect.
    for var in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[var] = "1"
    import sqlite3
    sqlite3.connect = _no_database  # type: ignore[assignment]
    sqlite3.dbapi2.connect = _no_database  # type: ignore[attr-defined]
    import traceback
    from app.core import heightfield, nav_grid

    ctx: Any = None
    key: Any = None
    ctx_error = ""
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            return
        kind = msg[0] if isinstance(msg, tuple) and msg else None
        if kind == "stop":
            return
        if kind == "ctx":
            # A new context: the old one and its caches go, and so do the tiles.
            ctx, key, ctx_error = None, None, ""
            try:
                new_ctx = nav_grid.context_from_state(msg[2])
                if msg[3] is not None:
                    heightfield.adopt_tile_inputs(msg[3])
                ctx, key = new_ctx, msg[1]
            except Exception as exc:  # noqa: BLE001 — reported with the next route
                ctx_error = f"{type(exc).__name__}: {exc}"
                logger.exception("Route worker: context not taken")
            continue
        if kind == "where":
            reply: Tuple[Any, ...] = ("ok", 0, (nav_grid.__file__, __file__))
        elif kind == "route":
            _kind, req_id, rkey, start, goal, max_expansions, max_seconds = msg
            try:
                if ctx is None or rkey != key:
                    raise RuntimeError(f"ContextMissing: the worker holds {key!r}, not {rkey!r}"
                                       + (f" ({ctx_error})" if ctx_error else ""))
                result = nav_grid.route_detailed(start, goal, ctx,
                                                 max_expansions=max_expansions,
                                                 max_seconds=max_seconds,
                                                 log_give_up=False)
                reply = ("ok", req_id, result, _rss_mb())
            except Exception as exc:  # noqa: BLE001 — goes back to the caller
                reply = ("err", req_id, f"{type(exc).__name__}: {exc}", traceback.format_exc())
        else:
            continue
        try:
            conn.send(reply)
        except (OSError, ValueError):
            return
        except Exception as exc:  # noqa: BLE001 — an answer that does not pickle
            try:
                conn.send(("err", reply[1], f"{type(exc).__name__}: {exc}",
                           traceback.format_exc()))
            except (OSError, ValueError):
                return
