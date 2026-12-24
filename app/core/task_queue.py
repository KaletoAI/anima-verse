"""Persistent task queue — SQLite-backed, multi-queue, prioritized, pausable.

This is the ONE background queue of the server: every deferred job (memory
consolidation, social dialog, package background work, …) is
submitted here via ``get_task_queue().submit(...)`` and executed by a fixed
pool of ``_NUM_WORKERS`` worker threads — so up to that many tasks run at the
same time, in priority order.

Features:
  - Persistent via SQLite (no task loss on restart)
  - Several named queues (e.g. "background", "GamingPC", "EvoX2") — the name is
    a label for the UI and for pausing, it does not route to its own worker
  - Priorities (lower value = higher priority)
  - Pause/resume per queue name (survives a restart)
  - Per-character hold (Ruling A42, ``app/core/generation_pause.py``): a task
    submitted as AUTOMATIC generation work of a character (``submit(...,
    character_hold=True)``, ``agent_name`` = the character) is not dequeued
    while that character's automatic generation is paused — it stays pending,
    the queue view marks it ``held``, and Resume lets it run in its original
    order (priority, then age). A task a person started is never held.
  - Tasks can be moved (queue, priority)
  - Configurable auto-retry
  - Tracked tasks: externally running jobs (GPU, TTS) are registered in the
    same DB so the UI shows them alongside the queued ones
  - CLI: python queue_cli.py <command>

Environment:
    TASK_QUEUE_MAX_RETRIES=0
"""
import json
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime

from app.core.timeutils import utc_now, utc_now_iso
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from app.core import loop_guard
from app.core.log import get_logger

logger = get_logger("task_queue")

#: The answer to a request with ``once`` while the same thing is being made.
BEING_MADE = "This is being made already."


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
from app.core.paths import get_storage_dir as _get_storage_dir
# A finished task whose result still waits for a person's decision (progress
# state "awaiting_choice"/"publishing", e.g. generated pose-animation variants)
# is not history yet: a cleanup keeps it. queue_cli.py repeats this clause.
KEEP_HELD_RESULTS_SQL = ("COALESCE(CASE WHEN json_valid(progress) THEN "
                         "json_extract(progress, '$.state') END, '') "
                         "NOT IN ('awaiting_choice', 'publishing')")


# The task whose handler runs on the current worker thread — the OWNER of a
# hub operation started inside it (app/core/hub_ops.py): after a restart the
# same task runs again and resumes what it left open.
_worker_ctx = threading.local()


def current_task_id() -> str:
    """The queued task whose handler runs on this thread, or ""."""
    return getattr(_worker_ctx, "task_id", "") or ""


def _get_db_path() -> Path:
    return _get_storage_dir() / "task_queue.db"
MAX_RETRIES_DEFAULT = int(os.environ.get("TASK_QUEUE_MAX_RETRIES", "0"))
_NUM_WORKERS = 2  # Fixed background worker pool size


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------
_SCHEMA_STMTS = [
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    """CREATE TABLE IF NOT EXISTS tasks (
        task_id      TEXT    PRIMARY KEY,
        queue_name   TEXT    NOT NULL DEFAULT 'default',
        task_type    TEXT    NOT NULL,
        priority     INTEGER NOT NULL DEFAULT 20,
        status       TEXT    NOT NULL DEFAULT 'pending',
        payload      TEXT    NOT NULL DEFAULT '{}',
        result       TEXT    DEFAULT NULL,
        error        TEXT    DEFAULT '',
        created_at   TEXT    NOT NULL,
        started_at   TEXT    DEFAULT NULL,
        completed_at TEXT    DEFAULT NULL,
        duration_s   REAL    DEFAULT 0,
        agent_name   TEXT    DEFAULT '',
        user_id      TEXT    DEFAULT '',
        retry_count  INTEGER DEFAULT 0,
        max_retries  INTEGER DEFAULT 0
    )""",
    """CREATE INDEX IF NOT EXISTS idx_tasks_pending
       ON tasks (queue_name, priority, created_at)
       WHERE status = 'pending'""",
    """CREATE INDEX IF NOT EXISTS idx_tasks_status
       ON tasks (status, completed_at)""",
    """CREATE TABLE IF NOT EXISTS queue_paused (
        queue_name TEXT PRIMARY KEY,
        paused     INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT    NOT NULL
    )""",
    # Ruling A42: the characters whose automatic generation is paused (one row
    # per paused character; Resume deletes it).
    """CREATE TABLE IF NOT EXISTS character_generation_paused (
        agent_name TEXT PRIMARY KEY,
        since      TEXT NOT NULL
    )""",
    # Ruling A42: automatic triggers that fired while their character was
    # paused (one per character and key — a repeat keeps the first stamp, so
    # Resume replays them in the order they were first held).
    """CREATE TABLE IF NOT EXISTS character_held_triggers (
        agent_name TEXT NOT NULL,
        key        TEXT NOT NULL,
        label      TEXT NOT NULL DEFAULT '',
        payload    TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        PRIMARY KEY (agent_name, key)
    )""",
]


# ---------------------------------------------------------------------------
# TaskQueue
# ---------------------------------------------------------------------------
class TaskQueue:
    """Persistent, multi-queue task processor backed by SQLite.

    ``submit()`` / ``register_handler()`` are the whole submission API; on top
    of them come the management operations (pause, retry, move, …) the admin
    panel and ``queue_cli.py`` use.
    """

    def __init__(self) -> None:
        self._db_path: Path = _get_db_path()
        self._handlers: Dict[str, Callable] = {}
        self._write_lock = threading.Lock()
        self._wake_event = threading.Event()
        self._workers: List[threading.Thread] = []
        self._started = False
        self._stopped = False
        self._track_start_times: Dict[str, float] = {}  # task_id → monotonic
        # Tracked rows whose owner is known to be alive although it may run
        # for hours (a hub job collected after a restart): the stale reaper
        # leaves them alone. Process-local, like the reaper itself.
        self._held_tracks: set = set()
        #: A191: what a tracked task's Cancel also stops (``on_track_cancel``) — the render behind the row.
        self._track_cancel_hooks: Dict[str, Callable[[], None]] = {}
        # Ruling A42: the characters whose automatic generation is paused —
        # the persisted table mirrored in memory (this object is its only
        # writer), so the many trigger checks never touch the DB.
        self._paused_characters: Dict[str, str] = {}

        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self._reset_stale_running()
        with self._connect() as conn:
            self._paused_characters = {r["agent_name"]: r["since"] for r in conn.execute(
                "SELECT agent_name, since FROM character_generation_paused").fetchall()}

    # ------------------------------------------------------------------
    # DB helpers
    # ------------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        loop_guard.check("tq")
        conn = sqlite3.connect(
            str(self._db_path),
            check_same_thread=False,
            timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            for stmt in _SCHEMA_STMTS:
                conn.execute(stmt)
            # Migrations: additional columns for tracked tasks.
            for col, typedef in [
                ("label", "TEXT DEFAULT ''"),
                ("provider", "TEXT DEFAULT ''"),
                ("task_origin", "TEXT DEFAULT 'queued'"),
                ("progress", "TEXT DEFAULT ''"),
                # Ruling A42: automatic generation work of ``agent_name`` — held while it is paused.
                ("character_hold", "INTEGER DEFAULT 0"),
            ]:
                try:
                    conn.execute(f"ALTER TABLE tasks ADD COLUMN {col} {typedef}")
                except sqlite3.OperationalError:
                    pass  # Column already exists.
            conn.commit()
        logger.info("DB initialisiert: %s", self._db_path)

    def _reset_stale_running(self) -> None:
        """Recover stale tasks on startup.

        Queued running tasks return to pending because their handlers can retry.
        Tracked running or pending tasks become interrupted: their external
        GPU/image/TTS process no longer exists. Pending tracked tasks that never
        reached ``track_activate`` must also be cleared instead of waiting forever.
        """
        now = utc_now_iso()
        with self._write_lock, self._connect() as conn:
            # Requeue interrupted handler-backed tasks.
            c1 = conn.execute(
                "UPDATE tasks SET status='pending', started_at=NULL, error='Server-Neustart'"
                " WHERE status='running' AND (task_origin='queued' OR task_origin IS NULL)"
            )
            # Tracked running or pending tasks cannot finish after their
            # external process has disappeared during restart.
            c2 = conn.execute(
                "UPDATE tasks SET status='interrupted', completed_at=?, error='Server-Neustart'"
                " WHERE status IN ('running','pending') AND task_origin='tracked'",
                (now,))
            conn.commit()
        if c1.rowcount:
            logger.warning("Stale queued Tasks wiederhergestellt: %d", c1.rowcount)
        if c2.rowcount:
            logger.warning("Stale tracked Tasks als interrupted markiert: %d", c2.rowcount)

    # Reap tracked tasks stuck within a session: the in-process generator
    # died or blocked without calling track_finish. Run lazily on status
    # reads instead of adding a dedicated thread.
    _TRACKED_STALE_TIMEOUT_MIN = 20

    def _reap_stale_tracked_runtime(self) -> int:
        from datetime import timedelta
        now = utc_now()
        cutoff = (now - timedelta(minutes=self._TRACKED_STALE_TIMEOUT_MIN)).isoformat(timespec="seconds")
        held = sorted(self._held_tracks)
        held_clause = (" AND task_id NOT IN (" + ",".join("?" * len(held)) + ")") if held else ""
        where_clause = (
            "WHERE task_origin='tracked' AND ("
            "  (status='pending'  AND created_at < ?) OR "
            "  (status='running'  AND COALESCE(started_at, created_at) < ?))"
            + held_clause
        )
        try:
            with self._write_lock, self._connect() as conn:
                stale_rows = conn.execute(
                    "SELECT task_id FROM tasks " + where_clause,
                    (cutoff, cutoff, *held),
                ).fetchall()
                stale_ids = [r["task_id"] for r in stale_rows]
                if not stale_ids:
                    return 0
                placeholders = ",".join("?" * len(stale_ids))
                c = conn.execute(
                    "UPDATE tasks SET status='interrupted', completed_at=?, "
                    "error='Timeout — haengender Task aufgeraeumt (Backend evtl. zwischenzeitlich weg)' "
                    f"WHERE task_id IN ({placeholders}) AND status IN ('pending', 'running')",
                    (now.isoformat(timespec="seconds"), *stale_ids),
                )
                conn.commit()
            for tid in stale_ids:
                self._track_start_times.pop(tid, None)
                self._track_cancel_hooks.pop(tid, None)
            if c.rowcount:
                logger.warning("Stale tracked Tasks (Laufzeit-Timeout) aufgeraeumt: %d", c.rowcount)
            return c.rowcount
        except Exception as e:
            logger.debug("_reap_stale_tracked_runtime: %s", e)
            return 0

    # ------------------------------------------------------------------
    # Public API — submission and handler registration
    # ------------------------------------------------------------------

    def register_handler(self, task_type: str, handler: Callable) -> None:
        """Registers a handler function for a task type."""
        self._handlers[task_type] = handler
        logger.info("Handler registriert: %s", task_type)

    @staticmethod
    def _find_pending(conn, task_type: str, agent_name: str = "") -> str:
        """task_id of a pending/running task of this type, or "".

        With an agent_name the question is per character. Without it, ANY task
        of the type answers — `submit_consolidation_for_all` would otherwise
        discard every character after the first as a duplicate.
        """
        if agent_name:
            row = conn.execute(
                "SELECT task_id FROM tasks WHERE task_type=? AND agent_name=? "
                "AND status IN ('pending','running') LIMIT 1",
                (task_type, agent_name)).fetchone()
        else:
            row = conn.execute(
                "SELECT task_id FROM tasks WHERE task_type=? "
                "AND status IN ('pending','running') LIMIT 1",
                (task_type,)).fetchone()
        return row["task_id"] if row else ""

    def has_pending_task(self, task_type: str, agent_name: str = "") -> bool:
        """True while a task of this type (for this agent) is still owed.

        The same question `submit(deduplicate=True)` asks — exposed because a
        caller sometimes has to know that a job is still coming BEFORE it
        decides to queue one (see ``npc_assets.is_awaiting_assets``).
        """
        with self._connect() as conn:
            return bool(self._find_pending(conn, task_type, agent_name))

    def list_tasks_of_type(self, task_type: str) -> List[Dict[str, Any]]:
        """Every still-owed task of one type: task_id, status, payload.

        Deliberately unlimited and unsorted by priority, unlike ``get_status``,
        whose pending list is the admin panel's top-50 window — a low-priority
        task (background work sits far behind anything a player waits for)
        falls out of that window under load. A caller that has to act on ITS
        OWN task, e.g. cancel it, must see it regardless of the load.
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT task_id, status, payload FROM tasks WHERE task_type=? "
                "AND status IN ('pending','running') ORDER BY created_at, rowid",
                (task_type,)).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            try:
                payload = json.loads(row["payload"] or "{}")
            except (ValueError, TypeError):
                payload = {}
            out.append({"task_id": row["task_id"], "status": row["status"],
                        "payload": payload})
        return out

    def is_making(self, makes: Sequence[str]) -> bool:
        """Whether an open task makes exactly this: one started for it (``track_start(makes=…)``) or one that says so (:meth:`now_making`)."""
        with self._connect() as conn:
            return conn.execute(
                "SELECT 1 FROM tasks WHERE status IN ('pending','running') AND json_valid(payload) "
                "AND json_extract(payload, '$.makes')=json(?) LIMIT 1",
                (json.dumps(list(makes)),)).fetchone() is not None

    def now_making(self, task_id: str, makes: Sequence[str]) -> None:
        """A queued task says what it makes, once it knows; its payload keeps everything else."""
        with self._write_lock, self._connect() as conn:
            conn.execute("UPDATE tasks SET payload=json_set(payload, '$.makes', json(?)) WHERE task_id=? AND json_valid(payload)",
                         (json.dumps(list(makes)), task_id))
            conn.commit()

    def update_task_progress(self, task_id: str, progress: Dict[str, Any]) -> None:
        """Replace the task's progress JSON completely."""
        with self._write_lock, self._connect() as conn:
            conn.execute("UPDATE tasks SET progress=? WHERE task_id=?",
                         (json.dumps(progress, ensure_ascii=False, default=str), task_id))
            conn.commit()

    def get_task_progress(self, task_id: str) -> Dict[str, Any]:
        """Return progress, or an empty dict for missing or invalid data."""
        with self._connect() as conn:
            row = conn.execute("SELECT progress FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        try:
            data = json.loads((row["progress"] if row else "") or "{}")
        except (ValueError, TypeError):
            data = {}
        return data if isinstance(data, dict) else {}

    def list_recent_tasks(self, task_type: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Return recent tasks of one type, including finished tasks."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT task_id, status, payload, progress, error, created_at, completed_at "
                "FROM tasks WHERE task_type=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (task_type, limit)).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            for field in ("payload", "progress"):
                try:
                    value = json.loads(data[field] or "{}")
                except (ValueError, TypeError):
                    value = {}
                data[field] = value if isinstance(value, dict) else {}
            out.append(data)
        return out

    def submit(
        self,
        task_type: str,
        payload: Dict[str, Any],
        queue_name: str = "",
        priority: int = 20,
        agent_name: str = "", max_retries: int = -1,
        deduplicate: bool = False, character_hold: bool = False) -> str:
        """Persist a task and wake a worker. Returns task_id.

        character_hold: the task is AUTOMATIC generation work of the character
                     ``agent_name`` (Ruling A42): while that character's
                     automatic generation is paused it is not dequeued.
                     Never for a task a person started.

        queue_name: informational label (for UI display), no routing effect.
        deduplicate: if True, skip submission when a task with the same
                     task_type is already pending or running.
                     Returns empty string if skipped.

        The SUBMITTER is recorded: ``auth_dependency.current_user_ctx`` (the
        ContextVar the request middleware sets) is written to the ``user_id``
        column, which existed but was never filled — it makes a row in the
        queue view attributable. Empty means the server's own work: the agent
        loop, the scheduler, a ticker, or an admin, whose rows are not
        attributed to a player. Nothing is refused here. This queue carries
        ENGINE work — intents, memory consolidation, NPC assets — that merely
        happens to run on whichever thread triggered it, so a per-user quota
        would drop exactly that work and protect nothing; the GPU jobs a user
        can really flood with are admitted in
        ``ProviderQueue.submit_gpu_task``.
        """
        if max_retries < 0:
            max_retries = MAX_RETRIES_DEFAULT

        if not queue_name:
            queue_name = "background"

        from app.core.provider_queue import limited_user_key
        user_id = limited_user_key()

        task_id = f"task_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()

        with self._write_lock, self._connect() as conn:
            # Dedup check: skip if the same task_type (+ the same agent if one
            # is given) is already pending/running.
            if deduplicate:
                existing = self._find_pending(conn, task_type, agent_name)
                if existing:
                    logger.debug(
                        "Deduplicated: %s/%s is already running (%s), skipped",
                        task_type, agent_name or "*", existing)
                    return ""

            conn.execute(
                """INSERT INTO tasks
                   (task_id, queue_name, task_type, priority, status, payload,
                    created_at, agent_name, user_id, max_retries, character_hold)
                   VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?)""",
                (
                    task_id, queue_name, task_type, priority,
                    json.dumps(payload, ensure_ascii=False),
                    now, agent_name, user_id, max_retries,
                    1 if (character_hold and agent_name) else 0))
            conn.commit()

        logger.info(
            "Task eingereicht: %s (%s) prio=%d",
            task_id, task_type, priority)
        self._wake_event.set()

        # Auto-start workers on first submit (backward compat)
        if not self._started:
            self.start()

        return task_id

    def start(self) -> None:
        """Start background worker threads.

        Called at server startup after all handlers are registered.
        """
        with self._write_lock:
            if self._started:
                return
            self._started = True
            self._stopped = False

        self._recover_stale_running()
        self._ensure_workers()

        # Wake workers if there are pending tasks from previous session
        if self._has_pending():
            self._wake_event.set()
        logger.info("TaskQueue gestartet: %d workers", _NUM_WORKERS)

    def stop(self) -> None:
        """Signal background worker threads to stop cleanly on shutdown."""
        with self._write_lock:
            if not self._started:
                self._stopped = True
                return
            self._stopped = True
            self._started = False
        self._wake_event.set()

    def _recover_stale_running(self) -> None:
        """Reset tasks stuck in 'running' from a previous server session."""
        with self._write_lock, self._connect() as conn:
            cur = conn.execute(
                """UPDATE tasks SET status='pending', started_at=NULL,
                          error='Server-Neustart'
                   WHERE status='running' AND task_origin='queued'"""
            )
            if cur.rowcount:
                conn.commit()
                logger.warning(
                    "Startup-Cleanup: %d haengende Tasks auf 'pending' zurueckgesetzt",
                    cur.rowcount)

    def _has_pending(self) -> bool:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT 1 FROM tasks WHERE status='pending' AND (task_origin='queued' OR task_origin IS NULL) LIMIT 1"
            ).fetchone()
            return row is not None
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Management API
    # ------------------------------------------------------------------

    def pause_queue(self, queue_name: str) -> bool:
        """Pauses a queue (persisted — survives restart). Returns True."""
        now = utc_now_iso()
        with self._write_lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO queue_paused (queue_name, paused, updated_at)
                   VALUES (?, 1, ?)
                   ON CONFLICT(queue_name) DO UPDATE SET paused=1, updated_at=?""",
                (queue_name, now, now))
            conn.commit()
        logger.info("Queue pausiert: %s", queue_name)
        return True

    def resume_queue(self, queue_name: str) -> bool:
        """Resumes a paused queue. Starts workers if not running."""
        now = utc_now_iso()
        with self._write_lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO queue_paused (queue_name, paused, updated_at)
                   VALUES (?, 0, ?)
                   ON CONFLICT(queue_name) DO UPDATE SET paused=0, updated_at=?""",
                (queue_name, now, now))
            conn.commit()
        self._wake_event.set()
        logger.info("Queue fortgesetzt: %s", queue_name)
        return True

    # --- Ruling A42: per-character pause of automatic generation -------------

    def character_paused(self, agent_name: str) -> bool:
        """Whether the character's automatic generation is paused (memory, no DB read)."""
        return bool(agent_name) and agent_name in self._paused_characters

    def character_paused_since(self, agent_name: str) -> str:
        """The SYSTEM stamp the character was paused at, "" when it is not paused."""
        return self._paused_characters.get(agent_name, "")

    def set_character_paused(self, agent_name: str, paused: bool) -> bool:
        """Persist the character's pause (``app/core/generation_pause.py`` is the
        caller). Resuming wakes the workers, so its held tasks run in order.
        True when the state changed."""
        if not agent_name:
            return False
        now = utc_now_iso()
        with self._write_lock, self._connect() as conn:
            if paused:
                if agent_name in self._paused_characters:
                    return False
                conn.execute("INSERT OR REPLACE INTO character_generation_paused (agent_name, since) "
                             "VALUES (?, ?)", (agent_name, now))
                conn.commit()
                self._paused_characters[agent_name] = now
            else:
                if agent_name not in self._paused_characters:
                    return False
                conn.execute("DELETE FROM character_generation_paused WHERE agent_name=?", (agent_name,))
                conn.commit()
                self._paused_characters.pop(agent_name, None)
        if not paused:
            self._wake_event.set()
        logger.info("Automatic generation of %s %s", agent_name, "paused" if paused else "resumed")
        return True

    def held_tasks(self, agent_name: str) -> List[Dict[str, Any]]:
        """The character's pending automatic generation tasks (``character_hold``),
        in the order they will run (priority, then age) — held while it is paused."""
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(
                """SELECT task_id, task_type, label, payload, queue_name, created_at
                   FROM tasks WHERE status='pending' AND agent_name=?
                   AND COALESCE(character_hold, 0)=1
                   AND (task_origin='queued' OR task_origin IS NULL)
                   ORDER BY priority ASC, created_at ASC, rowid ASC""", (agent_name,)).fetchall()]
        finally:
            conn.close()

    def running_tasks_of(self, agent_name: str) -> List[Dict[str, Any]]:
        """The character's tasks running now (queued and tracked) — they finish."""
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(
                """SELECT task_id, task_type, label, task_origin FROM tasks
                   WHERE status='running' AND agent_name=? ORDER BY started_at""",
                (agent_name,)).fetchall()]
        finally:
            conn.close()

    def hold_trigger(self, agent_name: str, key: str, label: str,
                     payload: Optional[Dict[str, Any]] = None) -> None:
        """Record an automatic trigger that fired while its character was paused.
        A repeat of the key keeps the FIRST stamp (its place in the replay
        order) and takes the newest label and payload."""
        now = utc_now_iso()
        with self._write_lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO character_held_triggers (agent_name, key, label, payload, created_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(agent_name, key) DO UPDATE SET label=excluded.label, payload=excluded.payload""",
                (agent_name, key, label, json.dumps(payload or {}, ensure_ascii=False), now))
            conn.commit()

    def held_triggers(self, agent_name: str) -> List[Dict[str, Any]]:
        """The character's held triggers in the order they were first held."""
        conn = self._connect()
        try:
            out = []
            for r in conn.execute(
                    """SELECT key, label, payload, created_at FROM character_held_triggers
                       WHERE agent_name=? ORDER BY created_at, rowid""", (agent_name,)).fetchall():
                d = dict(r)
                try:
                    d["payload"] = json.loads(d["payload"] or "{}")
                except ValueError:
                    d["payload"] = {}
                out.append(d)
            return out
        finally:
            conn.close()

    def drop_trigger(self, agent_name: str, key: str) -> bool:
        """Forget one held trigger. True when it was held."""
        with self._write_lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM character_held_triggers WHERE agent_name=? AND key=?",
                               (agent_name, key))
            conn.commit()
        return bool(cur.rowcount)

    def cancel_task(self, task_id: str) -> bool:
        """Cancels a pending or running task. Returns True if cancelled."""
        now = utc_now_iso()
        with self._write_lock, self._connect() as conn:
            row = conn.execute("SELECT status FROM tasks WHERE task_id=?",
                               (task_id,)).fetchone()
            cur = conn.execute(
                """UPDATE tasks SET status='cancelled', completed_at=?, error='Cancelled'
                   WHERE task_id=? AND status IN ('pending', 'running')""",
                (now, task_id))
            conn.commit()
        if cur.rowcount:
            logger.info("Task abgebrochen: %s", task_id)
            if row is not None and row["status"] == "pending":
                # A pending task never reaches the worker again: the hub
                # operations it left open (a restart) go with it now. A running
                # one is released by its worker when the handler returns.
                try:
                    from app.core.hub_ops import release_task_ops
                    release_task_ops(task_id, cancelled=True)
                except Exception as rel_err:  # noqa: BLE001
                    logger.warning("hub ops of %s not released: %s", task_id, rel_err)
            return True
        logger.warning("Task nicht gefunden oder nicht pending/running: %s", task_id)
        return False

    def retry_task(self, task_id: str) -> bool:
        """Resets a failed/cancelled task to pending for retry."""
        with self._write_lock, self._connect() as conn:
            row = conn.execute(
                "SELECT queue_name FROM tasks WHERE task_id=? AND status IN ('failed','cancelled')",
                (task_id,)).fetchone()
            if not row:
                return False
            conn.execute(
                """UPDATE tasks
                   SET status='pending', error='', result=NULL,
                       started_at=NULL, completed_at=NULL, duration_s=0
                   WHERE task_id=?""",
                (task_id,))
            conn.commit()
        self._wake_event.set()
        logger.info("Task wird wiederholt: %s", task_id)
        return True

    def move_task(self, task_id: str, new_queue: str) -> bool:
        """Moves a pending task to a different queue."""
        with self._write_lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE tasks SET queue_name=? WHERE task_id=? AND status='pending'",
                (new_queue, task_id))
            conn.commit()
        if cur.rowcount:
            self._wake_event.set()
            logger.info("Task verschoben: %s → %s", task_id, new_queue)
            return True
        return False

    def change_priority(self, task_id: str, new_priority: int) -> bool:
        """Changes the priority of a pending task."""
        with self._write_lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE tasks SET priority=? WHERE task_id=? AND status='pending'",
                (new_priority, task_id))
            conn.commit()
        if cur.rowcount:
            logger.info("Task-Priorität: %s → %d", task_id, new_priority)
            return True
        return False

    # Statuses a cleanup may delete. A task that is pending or running is
    # never one of them, whatever the caller asks for.
    _CLEARABLE_STATUSES = ("completed", "failed", "cancelled", "interrupted")

    def clear_completed(self, older_than_hours: float = 24, queue_name: str = "",
                        status: str = "") -> int:
        """Deletes finished tasks older than N hours.

        ``status`` narrows the deletion to a single finished status (the same
        filter ``queue_cli.py clear --status`` offers); an unknown status
        deletes nothing instead of everything.
        """
        from datetime import timedelta
        cutoff = (utc_now() - timedelta(hours=older_than_hours)).isoformat(timespec="seconds")
        if status:
            statuses = tuple(s for s in (status,) if s in self._CLEARABLE_STATUSES)
            if not statuses:
                logger.info("Bereinigt: 0 Tasks (unbekannter Status '%s')", status)
                return 0
        else:
            statuses = self._CLEARABLE_STATUSES
        placeholders = ",".join("?" * len(statuses))
        sql = (f"DELETE FROM tasks WHERE status IN ({placeholders}) "
               "AND completed_at < ? AND " + KEEP_HELD_RESULTS_SQL)
        params: List[Any] = [*statuses, cutoff]
        if queue_name:
            sql += " AND queue_name=?"
            params.append(queue_name)
        with self._write_lock, self._connect() as conn:
            cur = conn.execute(sql, tuple(params))
            conn.commit()
        logger.info("Bereinigt: %d Tasks", cur.rowcount)
        return cur.rowcount

    def delete_finished_task(self, task_id: str) -> Optional[bool]:
        """Deletes one finished task. ``None`` = no such task, ``False`` = it is
        still pending/running or holds a result waiting for a decision."""
        placeholders = ",".join("?" * len(self._CLEARABLE_STATUSES))
        with self._write_lock, self._connect() as conn:
            if not conn.execute("SELECT 1 FROM tasks WHERE task_id=?", (task_id,)).fetchone():
                return None
            cur = conn.execute(
                f"DELETE FROM tasks WHERE task_id=? AND status IN ({placeholders}) AND "
                + KEEP_HELD_RESULTS_SQL, (task_id, *self._CLEARABLE_STATUSES))
            conn.commit()
        if cur.rowcount:
            logger.info("Task entfernt: %s", task_id)
        return bool(cur.rowcount)

    def get_status(self) -> Dict[str, Any]:
        """Returns status for background tasks (queued + tracked)."""
        # Reap stuck tracked tasks before reading; see the helper above.
        self._reap_stale_tracked_runtime()
        conn = self._connect()
        try:
            pending = [
                dict(r) for r in conn.execute(
                    """SELECT task_id, task_type, priority, created_at, queue_name,
                              agent_name, label, provider, task_origin, character_hold
                       FROM tasks WHERE status='pending'
                       ORDER BY priority, created_at LIMIT 50""").fetchall()
            ]
            paused_characters = dict(self._paused_characters)
            for row in pending:
                # Ruling A42: held while its character's automatic generation is paused.
                row["held"] = bool(row.pop("character_hold", 0)) and row.get("agent_name") in paused_characters
            running_rows = conn.execute(
                """SELECT task_id, task_type, priority, started_at, queue_name,
                          agent_name, label, provider, task_origin
                   FROM tasks WHERE status='running'""").fetchall()
            running = []
            for r in running_rows:
                d = dict(r)
                if d.get("task_origin") == "tracked":
                    t0 = self._track_start_times.get(d["task_id"])
                    d["duration_s"] = round(time.monotonic() - t0, 2) if t0 else 0.0
                running.append(d)
            recent = [
                dict(r) for r in conn.execute(
                    """SELECT task_id, task_type, status, duration_s,
                              completed_at, agent_name, error, label, provider, task_origin
                       FROM tasks
                       WHERE status IN ('completed','failed','cancelled','interrupted')
                       ORDER BY completed_at DESC LIMIT 30""").fetchall()
            ]

            return {
                "workers": _NUM_WORKERS,
                "pending_count": len(pending),
                "pending": pending,
                "running": running,
                "recent": recent,
                "handlers": sorted(self._handlers.keys()),
            }
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def get_task_agent(self, task_id: str) -> Optional[str]:
        """Return ``agent_name`` of ``task_id`` (``""`` if global), or ``None`` if absent."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT agent_name FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            return str(row["agent_name"] or "") if row is not None else None
        finally:
            conn.close()

    def is_task_cancelled(self, task_id: str) -> bool:
        """Check if a task has been cancelled (for long-running handlers)."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT status FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            return bool(row and row["status"] == "cancelled")
        finally:
            conn.close()

    def _ensure_workers(self) -> None:
        alive = [t for t in self._workers if t.is_alive()]
        for i in range(_NUM_WORKERS - len(alive)):
            t = threading.Thread(
                target=self._worker_loop,
                daemon=True,
                name=f"TaskQueue-worker-{len(alive) + i}")
            alive.append(t)
            t.start()
            logger.debug("Worker gestartet: %s", t.name)
        self._workers = alive

    def is_paused(self, queue_name: str = "default") -> bool:
        """Read the persisted pause flag shared with autonomous world services."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT paused FROM queue_paused WHERE queue_name=?",
                (queue_name,)).fetchone()
            return bool(row and row["paused"])
        finally:
            conn.close()

    def _dequeue(self) -> Optional[Dict[str, Any]]:
        """Atomically picks the next pending queued task (not tracked).

        The paused queue names are excluded IN the SELECT instead of the head
        row being fetched and then thrown away: a paused queue holds back its
        own tasks only. Otherwise one pending task of a paused queue (and
        "default" is what the AgentLoop pause switch pauses) stops every other
        queue behind it — background, improvements, instagram (LLM-4).
        Priority ordering is unchanged; tasks of one priority and second run in
        the order they were submitted (``rowid``). Ruling A42: a pending task marked
        ``character_hold`` whose ``agent_name`` is paused is excluded the same
        way, so it keeps its place and runs in order after the Resume.
        """
        now = utc_now_iso()
        with self._write_lock, self._connect() as conn:
            paused = [r["queue_name"] for r in conn.execute(
                "SELECT queue_name FROM queue_paused WHERE paused=1").fetchall()]
            pause_clause = ""
            if paused:
                pause_clause = (" AND queue_name NOT IN ("
                                + ",".join("?" * len(paused)) + ")")
            # Ruling A42: a paused character's automatic generation tasks stay pending.
            held = sorted(self._paused_characters)
            if held:
                pause_clause += (" AND NOT (COALESCE(character_hold, 0)=1 AND agent_name IN ("
                                 + ",".join("?" * len(held)) + "))")
            row = conn.execute(
                f"""SELECT task_id, task_type, payload, priority, queue_name,
                          agent_name, retry_count, max_retries
                   FROM tasks
                   WHERE status='pending'
                   AND (task_origin='queued' OR task_origin IS NULL)
                   {pause_clause}
                   ORDER BY priority ASC, created_at ASC, rowid ASC
                   LIMIT 1""", (*paused, *held)).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE tasks SET status='running', started_at=? WHERE task_id=?",
                (now, row["task_id"]))
            conn.commit()
        return dict(row)

    def _finish_task(
        self,
        task_id: str,
        status: str,
        result: Any = None,
        error: str = "",
        duration_s: float = 0.0,
        retry: bool = False) -> None:
        now = utc_now_iso()
        with self._write_lock, self._connect() as conn:
            if retry:
                conn.execute(
                    """UPDATE tasks
                       SET status='pending', started_at=NULL,
                           error=?, retry_count=retry_count+1
                       WHERE task_id=? AND status != 'cancelled'""",
                    (error, task_id))
            else:
                result_json = (
                    json.dumps(result, ensure_ascii=False, default=str)
                    if result is not None else None
                )
                conn.execute(
                    """UPDATE tasks
                       SET status=?, completed_at=?, duration_s=?, result=?, error=?
                       WHERE task_id=? AND status != 'cancelled'""",
                    (status, now, round(duration_s, 3), result_json, error, task_id))
            conn.commit()

    # ------------------------------------------------------------------
    # Tracked Tasks — extern laufende Tasks in DB registrieren
    # ------------------------------------------------------------------

    def track_start(
        self,
        task_type: str,
        label: str,
        agent_name: str = "",
        provider: str = "",
        queue_name: str = "",
        start_running: bool = True,
        makes: Sequence[str] = (),
        alone: bool = False) -> str:
        """Register an externally-running task for unified UI visibility.

        Used for GPU tasks, TTS, image generation etc. that are executed
        outside of TaskQueue workers but should appear in the unified UI.

        Args:
            start_running: If True (default), task starts as 'running' with
                timer immediately. If False, starts as 'pending' — call
                track_activate() later to start the timer when actual
                processing begins.
            makes: What the task makes, as ``is_making`` is asked for it.
            alone: Start nothing while another task makes the same.

        Returns task_id, "" when ``alone`` refused it.
        """
        task_id = f"track_{uuid.uuid4().hex[:8]}"
        now = utc_now_iso()
        if not queue_name:
            # Resolve provider/backend name to a configured queue name
            try:
                from app.core.task_router import match_queue_name
                queue_name = match_queue_name(provider or "") or "default"
            except Exception:
                queue_name = provider or "default"

        if start_running:
            status = "running"
            started_at = now
        else:
            status = "pending"
            started_at = None

        payload = json.dumps({"makes": list(makes)}) if makes else "{}"
        with self._write_lock:
            if alone and self.is_making(makes):
                return ""
            if start_running:
                self._track_start_times[task_id] = time.monotonic()
            with self._connect() as conn:
                conn.execute(
                    """INSERT INTO tasks
                       (task_id, queue_name, task_type, priority, status, payload,
                        created_at, started_at, agent_name, label, provider, task_origin)
                       VALUES (?, ?, ?, 10, ?, ?, ?, ?, ?, ?, ?, 'tracked')""",
                    (task_id, queue_name, task_type, status, payload, now, started_at,
                     agent_name, label, provider))
                conn.commit()

        logger.info(
            "Track start: %s (%s) status=%s label=%s agent=%s provider=%s queue=%s",
            task_id, task_type, status, label, agent_name, provider, queue_name)
        return task_id

    def track_activate(self, task_id: str, queue_name: str = "", provider: str = "") -> None:
        """Transition a pending tracked task to 'running' and start the timer.

        Called when the actual processing (e.g. GPU work) begins, so that
        the elapsed time reflects real processing time, not queue wait time.

        Args:
            queue_name: If set, also moves the task to the correct queue
                (e.g. when the GPU provider is only known at execution time).
            provider: If set, updates the provider field (e.g. when the
                backend is only known at execution time).
        """
        now = utc_now_iso()
        with self._write_lock:
            self._track_start_times[task_id] = time.monotonic()
            with self._connect() as conn:
                # Build dynamic SET clause
                set_parts = ["status='running'", "started_at=?"]
                params: list = [now]
                if queue_name:
                    set_parts.append("queue_name=?")
                    params.append(queue_name)
                if provider:
                    set_parts.append("provider=?")
                    params.append(provider)
                params.extend([task_id])
                conn.execute(
                    f"UPDATE tasks SET {', '.join(set_parts)} "
                    "WHERE task_id=? AND status='pending' AND task_origin='tracked'",
                    params)
                conn.commit()
        logger.debug("Track activate: %s queue=%s provider=%s", task_id, queue_name or "(unchanged)", provider or "(unchanged)")

    def track_update_label(self, task_id: str, label: str) -> None:
        """Update the label of a tracked task (sub-step visibility)."""
        with self._write_lock, self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET label=? WHERE task_id=?",
                (label, task_id))
            conn.commit()

    def track_hold(self, task_id: str) -> None:
        """Exempt a live tracked row from the 20-minute stale reaper — for an
        owner that is known to be alive and may legitimately wait for hours
        (a hub job collected after a restart). Released by the finish."""
        if task_id:
            self._held_tracks.add(task_id)

    def task_status(self, task_id: str) -> str:
        """The status of one task row, "" when there is none."""
        if not task_id:
            return ""
        with self._connect() as conn:
            row = conn.execute("SELECT status FROM tasks WHERE task_id=?",
                               (task_id,)).fetchone()
        return str(row["status"]) if row else ""

    def annotate_error(self, task_id: str, suffix: str) -> None:
        """Append ``suffix`` to a row's error text (e.g. an interrupted row
        learns which row resumed its work)."""
        if not task_id or not suffix:
            return
        with self._write_lock, self._connect() as conn:
            conn.execute("UPDATE tasks SET error=COALESCE(error,'') || ? WHERE task_id=?",
                         (suffix, task_id))
            conn.commit()

    def track_finish(self, task_id: str, error: str = "") -> None:
        """Mark a tracked task as completed or failed."""
        self._held_tracks.discard(task_id)
        t0 = self._track_start_times.pop(task_id, None)
        duration_s = round(time.monotonic() - t0, 2) if t0 else 0.0
        status = "failed" if error else "completed"
        now = utc_now_iso()

        with self._write_lock, self._connect() as conn:
            conn.execute(
                """UPDATE tasks
                   SET status=?, completed_at=?, duration_s=?, error=?
                   WHERE task_id=?""",
                (status, now, duration_s, error, task_id))
            conn.commit()

        log_fn = logger.warning if error else logger.info
        log_fn(
            "Track %s: %s (%.1fs)%s",
            status, task_id, duration_s, f" error={error}" if error else "")

    def track_finish_if_open(self, task_id: str, error: str = "", status: Optional[str] = None) -> bool:
        """``track_finish`` for a safety net: finishes the tracked task only
        while it is still pending or running, so a track its owner already
        finished keeps its own status, error and duration. Returns True when
        it finished the task. ``status`` overrides the derived one
        (``failed`` with an error, else ``completed``) — e.g. ``interrupted``
        for work left due (``refit_pool.finish``).

        One conditional UPDATE: a cancel (``track_cancel``) that lands while
        this runs either closes the row first — then nothing is written — or
        finds it closed; it is never overwritten by a read-then-write."""
        self._held_tracks.discard(task_id)
        t0 = self._track_start_times.pop(task_id, None)
        duration_s = round(time.monotonic() - t0, 2) if t0 else 0.0
        status = status or ("failed" if error else "completed")
        now = utc_now_iso()
        with self._write_lock, self._connect() as conn:
            cur = conn.execute(
                """UPDATE tasks
                   SET status=?, completed_at=?, duration_s=?, error=?
                   WHERE task_id=? AND task_origin='tracked' AND status IN ('pending', 'running')""",
                (status, now, duration_s, error, task_id))
            conn.commit()
        if not cur.rowcount:
            return False
        log_fn = logger.warning if error else logger.info
        log_fn(
            "Track %s: %s (%.1fs)%s",
            status, task_id, duration_s, f" error={error}" if error else "")
        return True

    def track_cancel(self, task_id: str) -> bool:
        """Cancel a tracked task. Returns True if found."""
        self._held_tracks.discard(task_id)
        t0 = self._track_start_times.pop(task_id, None)
        duration_s = round(time.monotonic() - t0, 2) if t0 else 0.0
        now = utc_now_iso()

        with self._write_lock, self._connect() as conn:
            cur = conn.execute(
                """UPDATE tasks
                   SET status='cancelled', completed_at=?, duration_s=?,
                       error='Manuell abgebrochen'
                   WHERE task_id=? AND status IN ('running', 'pending') AND task_origin='tracked'""",
                (now, duration_s, task_id))
            conn.commit()

        hook = self._track_cancel_hooks.pop(task_id, None)
        if cur.rowcount:
            logger.info("Track cancelled: %s", task_id)
            if hook is not None:
                try:
                    hook()
                except Exception:  # noqa: BLE001 — the row is cancelled either way
                    logger.exception("Cancel hook of %s failed", task_id)
            return True
        return False

    def on_track_cancel(self, task_id: str, fn: Callable[[], None]) -> None:
        """A191: ``fn`` runs when the tracked task ``task_id`` is cancelled (``track_cancel``, the queue panel) —
        it stops the work behind the row (a render's cancel scope). ``drop_track_cancel`` forgets it."""
        if task_id:
            self._track_cancel_hooks[task_id] = fn

    def drop_track_cancel(self, task_id: str) -> None:
        self._track_cancel_hooks.pop(task_id, None)

    def track_discard(self, task_id: str) -> bool:
        """Remove a tracked placeholder entry entirely (no history row).

        For placeholders such as expression_regen during a mutex wait, remove
        the entry after its visibility work. Unlike track_cancel, this does
        not record a user cancellation. Return True when a row was deleted.
        """
        self._held_tracks.discard(task_id)
        self._track_start_times.pop(task_id, None)
        with self._write_lock, self._connect() as conn:
            cur = conn.execute(
                """DELETE FROM tasks
                   WHERE task_id=? AND status IN ('running', 'pending')
                     AND task_origin='tracked'""",
                (task_id,))
            conn.commit()
        if cur.rowcount:
            logger.debug("Track discarded: %s", task_id)
            return True
        return False

    def get_tracked_recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Returns recently completed tracked tasks (for UI compatibility). A row that ended with an ``outcome``
        and a ``log_tail`` in its progress (``refit_pool.finish``) carries both (the TaskPanel's "left due")."""
        conn = self._connect()
        try:
            rows = conn.execute(
                """SELECT task_id, task_type, label, agent_name, status,
                          created_at, duration_s, error, provider, progress
                   FROM tasks
                   WHERE task_origin='tracked'
                   AND status IN ('completed','failed','interrupted','cancelled')
                   ORDER BY completed_at DESC LIMIT ?""",
                (limit,)).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                if d.get("provider"):
                    d["provider_name"] = d["provider"]
                try:
                    progress = json.loads(d.pop("progress", None) or "{}")
                except (ValueError, TypeError):
                    progress = {}
                if isinstance(progress, dict):
                    d.update({k: str(progress[k]) for k in ("outcome", "log_tail") if progress.get(k)})
                result.append(d)
            return result
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Internal — worker loop
    # ------------------------------------------------------------------

    def _worker_loop(self) -> None:
        """Continuous worker — picks and executes background tasks."""
        logger.info("Worker aktiv: %s", threading.current_thread().name)

        while not self._stopped:
            # Clear BEFORE looking for work: submit() commits its row and only
            # then sets the event, so a set that lands between clear() and
            # _dequeue() is already covered by the row this _dequeue sees.
            # Clearing AFTER a successful wait() would drop the notification
            # for a task this worker has not looked at yet (LLM-14).
            self._wake_event.clear()
            task = self._dequeue()
            if task is None:
                self._wake_event.wait(timeout=10)
                continue

            task_id = task["task_id"]
            task_type = task["task_type"]
            handler = self._handlers.get(task_type)

            if not handler:
                logger.error("Kein Handler: %s (%s)", task_id, task_type)
                self._finish_task(task_id, "failed", error=f"Kein Handler für '{task_type}'")
                try:
                    from app.core.hub_ops import release_task_ops
                    release_task_ops(task_id)
                except Exception as rel_err:  # noqa: BLE001
                    logger.warning("hub ops of %s not released: %s", task_id, rel_err)
                continue

            logger.info(
                "Verarbeite: %s (%s) queue=%s agent=%s",
                task_id, task_type, task.get("queue_name", ""), task.get("agent_name", ""))
            t0 = time.monotonic()
            _worker_ctx.task_id = task_id
            try:
                payload = json.loads(task["payload"])
                payload["_task_id"] = task_id  # Allow handlers to check cancellation
                result = handler(payload)
                duration_s = time.monotonic() - t0
                self._finish_task(task_id, "completed", result=result, duration_s=duration_s)
                logger.info("Fertig: %s (%s) %.1fs", task_id, task_type, duration_s)

            except Exception as e:
                duration_s = time.monotonic() - t0
                retry_count = task.get("retry_count", 0)
                max_retries = task.get("max_retries", 0)
                # A lost hub job is TERMINAL (app.imagegen.base.HubJobLost):
                # a retry would run the handler again and submit the same
                # work as a new hub job — the one thing a lost job must
                # never get automatically.
                from app.imagegen.base import HubJobLost
                if isinstance(e, HubJobLost):
                    max_retries = retry_count
                if retry_count < max_retries:
                    logger.warning(
                        "Fehler (Retry %d/%d): %s: %s",
                        retry_count + 1, max_retries, task_id, e)
                    self._finish_task(task_id, "failed", error=str(e),
                                      duration_s=duration_s, retry=True)
                else:
                    logger.error(
                        "Fehler: %s (%s): %s", task_id, task_type, e, exc_info=True)
                    self._finish_task(task_id, "failed", error=str(e), duration_s=duration_s)
            finally:
                _worker_ctx.task_id = ""
            # Final = anything but back to pending: a retry of a task that was
            # cancelled meanwhile leaves the row cancelled, and that is final.
            status_now = self.task_status(task_id)
            final = status_now != "pending"
            if final:
                # A hub operation the handler left open (it skipped the
                # producer, or ended before reaching it) continues on its own
                # thread; a cancelled task takes its hub jobs along.
                try:
                    from app.core.hub_ops import release_task_ops
                    release_task_ops(task_id, cancelled=status_now == "cancelled")
                except Exception as rel_err:  # noqa: BLE001
                    logger.warning("hub ops of %s not released: %s", task_id, rel_err)


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------
_task_queue: Optional[TaskQueue] = None
_init_lock = threading.Lock()


def get_task_queue() -> TaskQueue:
    """Returns the global TaskQueue singleton."""
    global _task_queue
    if _task_queue is None:
        with _init_lock:
            if _task_queue is None:
                _task_queue = TaskQueue()
    return _task_queue
