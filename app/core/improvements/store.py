"""DB access for improvements + steps (world.db).  No engine logic here."""
import json
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.core.db import get_connection, transaction
from app.core.log import get_logger
from app.core.timeutils import parse_iso, utc_now_iso
from app.models.world import get_world_setting, set_world_setting

logger = get_logger("improvements.store")

SETTING_ENABLED = "improvements_enabled"
SETTING_IDLE_MINUTES = "improvements_idle_minutes"
DEFAULT_IDLE_MINUTES = 15

# Columns `update()` accepts — everything else is either derived (counters) or
# identity (id, type_id, created_at, position; the order has its own setter).
_UPDATABLE = {"label", "params", "mode", "status", "last_scan_at",
              "done_count", "failed_count", "forced"}

# ``done`` = the step ran successfully; ``fulfilled`` = a scan saw its subject
# satisfied (it dropped off the candidate list) — the one end state a later
# scan reopens when the same key is listed again (``replace_steps_scan``).
_STEP_STATUSES = ("pending", "running", "done", "fulfilled", "failed", "skipped")


def _row_to_improvement(row) -> Dict[str, Any]:
    """sqlite Row -> dict, with `params` decoded and the counters at zero."""
    d = dict(row)
    try:
        d["params"] = json.loads(d.get("params") or "{}")
    except (ValueError, TypeError):
        d["params"] = {}
    d["forced"] = bool(d.get("forced"))
    for s in _STEP_STATUSES:
        d.setdefault(s, 0)
    d.setdefault("pending_hub_jobs", 0)
    return d


# The per-entry hub estimate: the SUM over its PENDING steps, and whether any
# of them is unknown (NULL).  ``_hub_total`` folds the pair into one value —
# an unknown step makes the whole estimate unknown, never a silent 0.
_PENDING_HUB_SQL = ("SELECT improvement_id, SUM(hub_jobs) AS total, "
                    "SUM(hub_jobs IS NULL) AS unknown FROM improvement_steps "
                    "WHERE status='pending'")


def _hub_total(total: Any, unknown: Any) -> Optional[int]:
    if unknown:
        return None
    return int(total or 0)


def _counters() -> Dict[str, Dict[str, Any]]:
    """One GROUP BY for every improvement: {improvement_id: {status: count}},
    plus ``pending_hub_jobs`` per entry (None when a pending step is unknown)."""
    conn = get_connection()
    out: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute(
        "SELECT improvement_id, status, COUNT(*) AS n "
        "FROM improvement_steps GROUP BY improvement_id, status"
    ).fetchall():
        out.setdefault(r["improvement_id"], {})[r["status"]] = r["n"]
    for r in conn.execute(_PENDING_HUB_SQL + " GROUP BY improvement_id").fetchall():
        out.setdefault(r["improvement_id"], {})["pending_hub_jobs"] = (
            _hub_total(r["total"], r["unknown"]))
    return out


def _apply_counters(row: Dict[str, Any], counts: Dict[str, Any]) -> Dict[str, Any]:
    for s in _STEP_STATUSES:
        row[s] = int(counts.get(s, 0))
    row["pending_hub_jobs"] = counts.get("pending_hub_jobs", 0)
    return row


def create(type_id: str, label: str, params: Dict[str, Any], mode: str) -> Dict[str, Any]:
    """position = max(position)+1; returns the row dict."""
    improvement_id = uuid.uuid4().hex[:12]
    now = utc_now_iso()
    with transaction() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(position), 0) AS p FROM improvements"
        ).fetchone()
        position = int(row["p"]) + 1
        conn.execute(
            "INSERT INTO improvements (id, type_id, label, params, mode, "
            "status, position, created_at) VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
            (improvement_id, type_id, label or "", json.dumps(params or {}),
             mode or "one_shot", position, now),
        )
    return get(improvement_id) or {}


def get(improvement_id: str) -> Optional[Dict[str, Any]]:
    """Row dict incl. the same counters as list_all() (pending/running/done/fulfilled/failed/skipped)."""
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM improvements WHERE id=?", (improvement_id,)
    ).fetchone()
    if not row:
        return None
    counts: Dict[str, Any] = {}
    for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM improvement_steps "
        "WHERE improvement_id=? GROUP BY status", (improvement_id,)
    ).fetchall():
        counts[r["status"]] = r["n"]
    hub = conn.execute(_PENDING_HUB_SQL + " AND improvement_id=?",
                       (improvement_id,)).fetchone()
    counts["pending_hub_jobs"] = _hub_total(hub["total"], hub["unknown"]) if hub else 0
    return _apply_counters(_row_to_improvement(row), counts)


def list_all() -> List[Dict[str, Any]]:
    """ORDER BY position, created_at; each row gets counters pending/running/
    done/fulfilled/failed/skipped and ``pending_hub_jobs`` from improvement_steps (one
    GROUP BY query each); `params` already json-decoded."""
    conn = get_connection()
    counts = _counters()
    return [
        _apply_counters(_row_to_improvement(r), counts.get(r["id"], {}))
        for r in conn.execute(
            "SELECT * FROM improvements ORDER BY position, created_at"
        ).fetchall()
    ]


def update(improvement_id: str, **fields) -> None:
    """label, params(json), mode, status, last_scan_at, done_count,
    failed_count, forced (bool)."""
    sets: List[str] = []
    values: List[Any] = []
    for key, value in fields.items():
        if key not in _UPDATABLE:
            raise ValueError(f"improvements.update: unknown field '{key}'")
        if key == "params":
            value = json.dumps(value or {}) if not isinstance(value, str) else value
        elif key == "forced":
            value = 1 if value else 0
        sets.append(f"{key}=?")
        values.append(value)
    if not sets:
        return
    values.append(improvement_id)
    with transaction() as conn:
        conn.execute(
            f"UPDATE improvements SET {', '.join(sets)} WHERE id=?", values)


def delete(improvement_id: str) -> None:
    """Deletes the improvement and its steps."""
    with transaction() as conn:
        conn.execute("DELETE FROM improvement_steps WHERE improvement_id=?",
                     (improvement_id,))
        conn.execute("DELETE FROM improvements WHERE id=?", (improvement_id,))


def set_order(ids: List[str]) -> None:
    """position = index."""
    with transaction() as conn:
        for index, improvement_id in enumerate(ids):
            conn.execute("UPDATE improvements SET position=? WHERE id=?",
                         (index, improvement_id))


def _under(key: str, prefixes: Iterable[str]) -> bool:
    """``key`` is a step of one of the subjects ``prefixes`` name: equal to one, or one followed by ":"."""
    return any(key == prefix or key.startswith(prefix + ":") for prefix in prefixes)


def replace_steps_scan(improvement_id: str,
                       candidates: List[Tuple[str, str, Optional[int], str]],
                       withheld: Iterable[str] = (),
                       *, close_unlisted: bool = True
                       ) -> Dict[str, int]:
    """candidates = [(key, label, hub_jobs, note)].  The scan's diff onto the
    steps:

    * a NEW key is inserted as pending; a key that is already pending gets its
      ``hub_jobs``/``note`` refreshed (the estimate shrinks as the chain's
      steps get cached);
    * a key that is NOT listed any more means its subject is satisfied (the
      type lists only what is not ``is_done``): a pending step, and a done one
      (it ran, and this is the first scan that sees its subject satisfied),
      become ``fulfilled``. A pending step closed this way gets no duration —
      nothing was worked; a done one keeps the stamps of its run;
    * a ``fulfilled`` key listed AGAIN is the same reason occurring anew: the
      step is pending again with a clean slate (attempts, error, stamps);
    * a ``done`` key that is still listed stays done — its run did not satisfy
      the subject, and re-offering it would spend the same work endlessly; a
      ``skipped`` key (given up, refused, cancelled) stays skipped, listed or
      not — only Retry reopens it, and a refused candidate drops off the list
      because the type excludes it, which satisfies nothing;
    * an unlisted key under a ``withheld`` subject prefix (``base.Listing``: a
      subject the type could not judge this scan — its run in progress
      elsewhere, its state unreadable) is left as it is: neither due nor
      satisfied, so a pending step stays pending and a done one done. Without
      this a transient omission would turn a done step whose run did not
      satisfy its subject into ``fulfilled``, and the next scan would reopen it
      and spend the same run again — once per flicker.

    ``close_unlisted`` False = ADD only: the first three rules apply, no
    unlisted key is closed (the scan while the automatic passes are held,
    ``engine.automatic_pass_held`` — a step the type stopped listing may be a
    WRONG one, and closing it as fulfilled would hide it from the validity
    pass that drops it with its files once the hold ends).

    running/failed rows untouched.  Returns {"added": n, "closed": m} —
    ``added`` counts the inserted and the reopened steps, ``closed`` the
    pending ones that became fulfilled."""
    listed = {str(key) for key, _label, _hub, _note in candidates}
    withheld = tuple(str(prefix) for prefix in withheld if prefix)
    now = utc_now_iso()
    added = 0
    closed = 0
    with transaction() as conn:
        for key, label, hub_jobs, note in candidates:
            cur = conn.execute(
                "INSERT OR IGNORE INTO improvement_steps "
                "(improvement_id, candidate_key, candidate_label, status, "
                "hub_jobs, note) VALUES (?, ?, ?, 'pending', ?, ?)",
                (improvement_id, str(key), label or "", hub_jobs, note or ""),
            )
            if cur.rowcount > 0:
                added += 1
                continue
            cur = conn.execute(
                "UPDATE improvement_steps SET status='pending', candidate_label=?, "
                "attempts=0, error='', started_at=NULL, finished_at=NULL, "
                "duration_s=NULL, refused=0, hub_jobs=?, note=? "
                "WHERE improvement_id=? AND candidate_key=? AND status='fulfilled'",
                (label or "", hub_jobs, note or "", improvement_id, str(key)),
            )
            if cur.rowcount > 0:
                added += 1
                continue
            conn.execute(
                "UPDATE improvement_steps SET hub_jobs=?, note=? "
                "WHERE improvement_id=? AND candidate_key=? AND status='pending'",
                (hub_jobs, note or "", improvement_id, str(key)),
            )
        rows = conn.execute(
            "SELECT candidate_key, status FROM improvement_steps "
            "WHERE improvement_id=? AND status IN ('pending', 'done')",
            (improvement_id,),
        ).fetchall() if close_unlisted else []
        for row in rows:
            key = row["candidate_key"]
            if key in listed or _under(key, withheld):
                continue
            if row["status"] == "pending":
                conn.execute(
                    "UPDATE improvement_steps SET status='fulfilled', error='', "
                    "finished_at=? WHERE improvement_id=? AND candidate_key=?",
                    (now, improvement_id, key),
                )
                closed += 1
            else:
                conn.execute(
                    "UPDATE improvement_steps SET status='fulfilled' "
                    "WHERE improvement_id=? AND candidate_key=?",
                    (improvement_id, key),
                )
    return {"added": added, "closed": closed}


def delete_steps(improvement_id: str, keys: Iterable[str]) -> int:
    """Remove these steps of the entry (the engine's validity pass: a WRONG step is dropped, not closed).
    A running step is never removed — its worker is inside ``apply`` and writes its result back. Returns
    the number of rows removed."""
    keys = [str(k) for k in keys]
    if not keys:
        return 0
    removed = 0
    with transaction() as conn:
        for key in keys:
            cur = conn.execute(
                "DELETE FROM improvement_steps WHERE improvement_id=? AND candidate_key=? "
                "AND status != 'running'", (improvement_id, key))
            removed += cur.rowcount if cur.rowcount > 0 else 0
    return removed


def list_steps(improvement_id: str) -> List[Dict[str, Any]]:
    """Running first (that is what the panel wants at the top), then by label."""
    conn = get_connection()
    return [dict(r) for r in conn.execute(
        "SELECT * FROM improvement_steps WHERE improvement_id=? "
        "ORDER BY (status='running') DESC, candidate_label, candidate_key",
        (improvement_id,),
    ).fetchall()]


def next_pending(improvement_id: str) -> Optional[Dict[str, Any]]:
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM improvement_steps WHERE improvement_id=? "
        "AND status='pending' ORDER BY candidate_label, candidate_key LIMIT 1",
        (improvement_id,),
    ).fetchone()
    return dict(row) if row else None


def running_steps() -> List[Dict[str, Any]]:
    """All rows status='running' (any improvement)."""
    conn = get_connection()
    return [dict(r) for r in conn.execute(
        "SELECT * FROM improvement_steps WHERE status='running' "
        "ORDER BY started_at, candidate_key"
    ).fetchall()]


def mark_running(improvement_id: str, key: str) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE improvement_steps SET status='running', started_at=? "
            "WHERE improvement_id=? AND candidate_key=?",
            (utc_now_iso(), improvement_id, key),
        )


def set_note(improvement_id: str, key: str, note: str) -> None:
    """Replace a step's note (a type's result note after the step is done —
    ``ImprovementType.apply``). A rescan refreshes only PENDING notes."""
    with transaction() as conn:
        conn.execute(
            "UPDATE improvement_steps SET note=? WHERE improvement_id=? AND candidate_key=?",
            (note or "", improvement_id, key),
        )


def mark_result(improvement_id: str, key: str, *, status: str,
                error: str = "", count_attempt: bool = True,
                refused: bool = False) -> None:
    """status in done|pending|skipped; sets finished_at + duration_s (from
    started_at) on done/skipped; attempts += 1 when count_attempt; ``refused``
    marks a skip as terminal (``retry_step`` refuses it)."""
    if status not in ("done", "pending", "skipped"):
        raise ValueError(f"improvements.mark_result: bad status '{status}'")
    with transaction() as conn:
        row = conn.execute(
            "SELECT started_at FROM improvement_steps "
            "WHERE improvement_id=? AND candidate_key=?",
            (improvement_id, key),
        ).fetchone()
        if not row:
            return
        finished_at: Optional[str] = None
        duration_s: Optional[float] = None
        if status in ("done", "skipped"):
            finished_at = utc_now_iso()
            duration_s = _duration(row["started_at"], finished_at)
        conn.execute(
            "UPDATE improvement_steps SET status=?, error=?, "
            "attempts = attempts + ?, finished_at=?, duration_s=?, refused=? "
            "WHERE improvement_id=? AND candidate_key=?",
            (status, error or "", 1 if count_attempt else 0,
             finished_at, duration_s, 1 if refused else 0, improvement_id, key),
        )


def retry_step(improvement_id: str, key: str) -> bool:
    """The user's undo of a skip: a skipped step becomes runnable again, with a
    clean slate (attempts back to 0, error and finish stamps gone).  True when
    a skipped step was actually reset.  A REFUSED step is never reset here:
    its subject's gates said no, and only an explicit action may spend it."""
    with transaction() as conn:
        cur = conn.execute(
            "UPDATE improvement_steps SET status='pending', attempts=0, "
            "error='', finished_at=NULL, duration_s=NULL "
            "WHERE improvement_id=? AND candidate_key=? AND status='skipped' "
            "AND refused=0",
            (improvement_id, key),
        )
        return cur.rowcount > 0


def reset_running_to_pending() -> int:
    """A crash leaves 'running' rows behind — make them runnable again."""
    with transaction() as conn:
        cur = conn.execute(
            "UPDATE improvement_steps SET status='pending', started_at=NULL "
            "WHERE status='running'")
        return cur.rowcount if cur.rowcount > 0 else 0


def recent_done(limit: int = 20) -> List[Dict[str, Any]]:
    """done/fulfilled/skipped ORDER BY finished_at DESC, joined with improvement label/type."""
    conn = get_connection()
    return [dict(r) for r in conn.execute(
        "SELECT s.*, i.label AS label, i.type_id AS type_id "
        "FROM improvement_steps s JOIN improvements i ON i.id = s.improvement_id "
        "WHERE s.status IN ('done', 'fulfilled', 'skipped') "
        "ORDER BY s.finished_at DESC LIMIT ?", (int(limit),),
    ).fetchall()]


def avg_duration_by_type() -> Dict[str, float]:
    """AVG(duration_s) of the steps that ran to success (done, or fulfilled
    since; a step a scan closed has no duration) grouped by improvements.type_id."""
    conn = get_connection()
    return {r["type_id"]: float(r["avg_s"]) for r in conn.execute(
        "SELECT i.type_id AS type_id, AVG(s.duration_s) AS avg_s "
        "FROM improvement_steps s JOIN improvements i ON i.id = s.improvement_id "
        "WHERE s.status IN ('done', 'fulfilled') AND s.duration_s IS NOT NULL "
        "GROUP BY i.type_id"
    ).fetchall()}


def pending_count_by_type(open_only: bool = True) -> Dict[str, int]:
    """Pending steps grouped by the improvement's type_id.

    ``open_only`` (the default) counts only steps of an entry that is still
    'open' — that is what the panel means by "waiting".  A paused entry runs
    nothing, so its steps must inflate neither the pending total nor the
    estimate; pass False to count every pending step regardless of the entry.
    """
    conn = get_connection()
    entry_filter = " AND i.status='open'" if open_only else ""
    return {r["type_id"]: int(r["n"]) for r in conn.execute(
        "SELECT i.type_id AS type_id, COUNT(*) AS n "
        "FROM improvement_steps s JOIN improvements i ON i.id = s.improvement_id "
        f"WHERE s.status='pending'{entry_filter} GROUP BY i.type_id"
    ).fetchall()}


def pending_hub_jobs_total(open_only: bool = True) -> Optional[int]:
    """The hub jobs every pending step still owes, summed; None when any of
    them is unknown.  ``open_only`` as in ``pending_count_by_type``: a paused
    entry runs nothing, so its steps do not count."""
    conn = get_connection()
    entry_filter = " AND i.status='open'" if open_only else ""
    row = conn.execute(
        "SELECT SUM(s.hub_jobs) AS total, SUM(s.hub_jobs IS NULL) AS unknown "
        "FROM improvement_steps s JOIN improvements i ON i.id = s.improvement_id "
        f"WHERE s.status='pending'{entry_filter}"
    ).fetchone()
    return _hub_total(row["total"], row["unknown"]) if row else 0


def get_settings() -> Dict[str, Any]:
    raw = get_world_setting(SETTING_IDLE_MINUTES, "")
    try:
        idle_minutes = int(raw) if raw else DEFAULT_IDLE_MINUTES
    except ValueError:
        idle_minutes = DEFAULT_IDLE_MINUTES
    return {
        "enabled": get_world_setting(SETTING_ENABLED, "0") == "1",
        "idle_minutes": _clamp_idle(idle_minutes),
    }


def set_settings(enabled: Optional[bool], idle_minutes: Optional[int]) -> None:
    """Store the switch and the idle minutes; None leaves a value as it is."""
    if enabled is not None:
        set_world_setting(SETTING_ENABLED, "1" if enabled else "0")
    if idle_minutes is not None:
        set_world_setting(SETTING_IDLE_MINUTES, str(_clamp_idle(idle_minutes)))


def _clamp_idle(minutes: int) -> int:
    try:
        value = int(minutes)
    except (TypeError, ValueError):
        return DEFAULT_IDLE_MINUTES
    return max(1, min(1440, value))


def _duration(started_at: Optional[str], finished_at: str) -> Optional[float]:
    """Seconds between two ISO stamps; None when the step never started."""
    if not started_at:
        return None
    try:
        return max(0.0, (parse_iso(finished_at) - parse_iso(started_at)).total_seconds())
    except (ValueError, TypeError) as e:
        logger.debug("duration from %r failed: %s", started_at, e)
        return None
