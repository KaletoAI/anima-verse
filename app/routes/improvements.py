"""Admin routes for the improvements queue.

A thin HTTP adapter: parsing, status codes, and the shape the Game-Admin tab
consumes.  Every decision lives in ``app/core/improvements`` — the engine owns
the gates and the order, the store owns the rows, the registry owns the types.
This module never names an improvement type.
"""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.auth_dependency import require_admin
from app.core.improvements import engine, registry, store
from app.core.log import get_logger
from app.core.task_queue import get_task_queue

logger = get_logger("improvements.route")

router = APIRouter(prefix="/improvements", tags=["improvements"],
                   dependencies=[Depends(require_admin)])


# ---------------------------------------------------------------------------
# Bodies
# ---------------------------------------------------------------------------

class CreateBody(BaseModel):
    type_id: str
    label: str = ""
    mode: str = "one_shot"
    params: Dict[str, Any] = {}


class PreviewBody(BaseModel):
    type_id: str
    params: Dict[str, Any] = {}


class OrderBody(BaseModel):
    ids: List[str]


class SettingsBody(BaseModel):
    """A value that is not sent stays as it is."""
    enabled: Optional[bool] = None
    idle_minutes: Optional[int] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _improvement_or_404(improvement_id: str) -> Dict[str, Any]:
    improvement = store.get(improvement_id)
    if improvement is None:
        raise HTTPException(404, f"improvement '{improvement_id}' not found")
    return improvement


def _type_or_400(type_id: str):
    improvement_type = registry.get(type_id)
    if improvement_type is None:
        raise HTTPException(400, f"unknown improvement type '{type_id}'")
    return improvement_type


def _validated(type_id: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """Normalised params, or 400 with the type's own message — that string is
    what the tab shows the user, so it is passed through unchanged."""
    try:
        return _type_or_400(type_id).validate(params or {})
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def _cancel_in_flight(improvement_id: str) -> None:
    """Cancel the QUEUED task(s) of this entry — never a running one.

    A running task's worker is inside ``apply()`` and keeps generating no
    matter what the row says; cancelling it only flips the status, and
    ``has_pending_task`` then reports False, so the very next tick would submit
    a second step and two generations would run on one backend at once. So a
    running step is left to finish: its ``mark_result`` writes into a step row
    that the delete has already removed, which the store handles as a no-op.

    Ownership is decided by the task's own payload, never by "there is only one
    improvement_step owed": a foreign entry's task must survive this delete.
    ``list_tasks_of_type`` is used rather than ``get_status``, whose pending
    list is the admin panel's top-50 window ordered by priority — improvement
    steps run at the very back (STEP_PRIORITY 90), so under load the task to
    cancel is exactly the one that window drops.
    """
    task_queue = get_task_queue()
    for row in task_queue.list_tasks_of_type(engine.TASK_TYPE):
        if (row["payload"] or {}).get("improvement_id") != improvement_id:
            continue
        if row["status"] != "pending":
            logger.info("improvements: task %s of deleted entry %s is running "
                        "— left to finish", row["task_id"], improvement_id)
            continue
        task_queue.cancel_task(row["task_id"])
        logger.info("improvements: cancelled task %s of deleted entry %s",
                    row["task_id"], improvement_id)


# ---------------------------------------------------------------------------
# Types + entries
# ---------------------------------------------------------------------------

@router.get("/types")
def list_types() -> List[Dict[str, Any]]:
    return [{"id": t.id, "label": t.label, "description": t.description,
             "params_schema": [f.to_dict() for f in t.params_schema]}
            for t in registry.list_types()]


@router.get("")
def list_improvements() -> List[Dict[str, Any]]:
    """The entries as stored — a read changes nothing. Wrong steps are dropped by the tick's
    validity pass (``engine.validate_due_entries``) or the explicit "Remove invalid";
    ``GET /improvements/invalid`` shows what that would drop."""
    return store.list_all()


@router.get("/invalid")
def invalid_preview() -> Dict[str, Any]:
    """What "Remove invalid" would drop: the wrong steps per entry with their reason, and the files that
    belong only to them (nothing is changed)."""
    return engine.remove_invalid(explicit=True, dry_run=True)


@router.post("/remove-invalid")
def remove_invalid_steps() -> Dict[str, Any]:
    """Drops every wrong step and deletes the files that belong only to it (``engine.remove_invalid``)."""
    return engine.remove_invalid(explicit=True)


@router.post("")
def create_improvement(body: CreateBody) -> Dict[str, Any]:
    """Create and scan in one go — an entry that showed 0/0 until the next tick
    would look broken."""
    params = _validated(body.type_id, body.params)
    improvement = store.create(body.type_id, body.label, params, body.mode)
    engine.scan(improvement["id"])
    return store.get(improvement["id"]) or {**improvement, "removed": True}


@router.post("/preview")
def preview(body: PreviewBody) -> Dict[str, Any]:
    """What the type would work on with these params — asked before creating."""
    params = _validated(body.type_id, body.params)
    candidates = _type_or_400(body.type_id).find_candidates(params)
    known = [c.hub_jobs for c in candidates if c.hub_jobs is not None]
    return {"count": len(candidates),
            # The hub cost BEFORE anything starts: the sum of the known
            # estimates, and how many candidates could not be estimated.
            "hub_jobs": sum(known),
            "unknown": len(candidates) - len(known),
            "sample": [{"label": c.label, "hub_jobs": c.hub_jobs, "note": c.note}
                       for c in candidates[:20]]}


@router.patch("/order")
def reorder(body: OrderBody) -> Dict[str, Any]:
    store.set_order(body.ids)
    return {"ok": True}


@router.get("/queue")
def queue() -> Dict[str, Any]:
    return {"queue": engine.ordered_queue(), "recent": store.recent_done(20)}


@router.get("/status")
def engine_status() -> Dict[str, Any]:
    return engine.status()


@router.put("/settings")
def put_settings(body: SettingsBody) -> Dict[str, Any]:
    """Answers with what was STORED — idle_minutes is clamped, and the tab must
    show the value that is really in effect."""
    store.set_settings(body.enabled, body.idle_minutes)
    return store.get_settings()


@router.post("/clear-finished")
def clear_finished() -> Dict[str, int]:
    removed = 0
    for improvement in store.list_all():
        if improvement["status"] == "done":
            _cancel_in_flight(improvement["id"])
            store.delete(improvement["id"])
            removed += 1
    return {"removed": removed}


@router.delete("/{improvement_id}")
def delete_improvement(improvement_id: str) -> Dict[str, Any]:
    """Removes the entry and its steps; queued tasks of it are cancelled, a
    step already running is left to finish (see ``_cancel_in_flight``)."""
    _improvement_or_404(improvement_id)
    _cancel_in_flight(improvement_id)
    store.delete(improvement_id)
    return {"ok": True}


@router.post("/{improvement_id}/pause")
def pause(improvement_id: str) -> Dict[str, Any]:
    _improvement_or_404(improvement_id)
    # A pause ends a "Run now" too — otherwise resuming would silently go on
    # past the idle window.
    store.update(improvement_id, status="paused", forced=False)
    return store.get(improvement_id) or {}


@router.post("/{improvement_id}/resume")
def resume(improvement_id: str) -> Dict[str, Any]:
    _improvement_or_404(improvement_id)
    store.update(improvement_id, status="open")
    return store.get(improvement_id) or {}


@router.post("/{improvement_id}/run-now")
def run_now(improvement_id: str) -> Dict[str, Any]:
    """Forces the entry and submits its next step at once; the rest follow
    tick by tick, past the idle window, the engine switch, a freeze and a queue
    pause. ``reason`` says what happened (``engine.run_now``)."""
    _improvement_or_404(improvement_id)
    return engine.run_now(improvement_id)


@router.post("/{improvement_id}/stop-run")
def stop_run(improvement_id: str) -> Dict[str, Any]:
    """Ends a "Run now": the entry follows the normal gates again; a step
    already in flight finishes."""
    _improvement_or_404(improvement_id)
    engine.stop_run_now(improvement_id)
    return store.get(improvement_id) or {}


@router.post("/{improvement_id}/rescan")
def rescan(improvement_id: str) -> Dict[str, int]:
    _improvement_or_404(improvement_id)
    return engine.scan(improvement_id)


@router.get("/{improvement_id}/steps")
def list_steps(improvement_id: str) -> List[Dict[str, Any]]:
    _improvement_or_404(improvement_id)
    return store.list_steps(improvement_id)


@router.post("/{improvement_id}/steps/{candidate_key}/retry")
def retry_step(improvement_id: str, candidate_key: str) -> Dict[str, Any]:
    improvement = _improvement_or_404(improvement_id)
    # Reopen only when a step really became runnable again — an open entry
    # with nothing pending would never close.
    if store.retry_step(improvement_id, candidate_key):
        if improvement["status"] == "done":
            store.update(improvement_id, status="open")
        return {"ok": True}
    # A refused step is terminal: its subject's gates said no, and only an
    # explicit action (the Wardrobe, the 3D tab) may spend it again.
    step = next((s for s in store.list_steps(improvement_id)
                 if s["candidate_key"] == candidate_key), None)
    if step is not None and step.get("refused"):
        raise HTTPException(409, "refused")
    return {"ok": True}
