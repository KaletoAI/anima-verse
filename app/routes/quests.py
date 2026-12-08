"""Admin routes for the quest system (stage 1): templates, runs and the type catalog.

A thin HTTP adapter over `app.models.quests` (storage), `app.core.quest_catalog` (types),
`app.core.quest_engine` (validation, start, cancel), `app.core.quest_effects` (retry) and
`app.core.quest_authoring` (background LLM draft generation via `POST /quests/generate` and
`GET /quests/generate/jobs`); it does auth, parsing and the HTTP mapping only.
Admin-only for reads AND writes (templates carry GM notes): `"/quests"` is on the gate's `_ADMIN_PREFIXES`
and the router carries `Depends(require_admin)` as the second layer. The player's quest book is
`GET /play/quests`, never this router.

Errors answer `{"detail": ...}`; a refusal with issues carries them unchanged as
`{"detail": {"code", "issues": [{"path", "code", "message"}]}}`. Template edits follow the revision
convention: `PUT` needs `base_revision` (428 `revision_required`, 409 `stale`).

Every error detail is an object with a `code` (`bad_json`, `bad_request`, `busy`, `not_found`, `revision_required`,
`stale`, `invalid`, `has_open_runs`, `refused`, `too_large`) and, except for the issue lists, a `message`.

The ready rule of `PUT`: the RESULTING template is checked — stored fields merged with the body — and when its
state is `ready` it must have no issues, else 422 `invalid` and nothing is written. That holds even when the body
does not name `state`, so a ready template that became invalid without an edit (a package whose type it uses was
unloaded) answers 422 to every plain edit. The way out is to send `"state": "draft"` in the same `PUT` as the fix;
set it `ready` again once its issues are gone.
"""
import asyncio
import json
import sqlite3
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile

from app.core import quest_authoring, quest_catalog, quest_effects, quest_engine, quest_story
from app.core.auth_dependency import require_admin
from app.core.log import get_logger
from app.models import quest_stories, quests

logger = get_logger("routes.quests")

router = APIRouter(prefix="/quests", tags=["quests"], dependencies=[Depends(require_admin)])

#: The fields `POST /quests/templates` accepts (`create_template`'s content keywords).
_CREATE_KEYS = quests.TEMPLATE_CONTENT_KEYS + quests.TEMPLATE_REUSE_KEYS
#: How many ended runs `GET /quests/runs` lists after the open ones.
_ENDED_RUNS_LIMIT = 50
#: The largest /quests request body (a template is copied into every run's snapshot; 256 KiB is far above any
#: hand-written quest).
_MAX_BODY_BYTES = 256 * 1024
#: What the store raises for a value it cannot write — a 400, never a 500 (e.g. a JSON value nested deeper than
#: SQLite's `json_valid` accepts fails the table's CHECK as an IntegrityError).
_STORE_REFUSALS = (TypeError, ValueError, OverflowError, sqlite3.Error)


def _not_found(what: str, ident: str) -> HTTPException:
    return HTTPException(404, {"code": "not_found", "message": f"{what} '{ident}' does not exist"})


def _bad(message: str) -> HTTPException:
    return HTTPException(400, {"code": "bad_request", "message": message})


async def _json(request: Request) -> Any:
    """The parsed request body; a malformed, empty or too deeply nested one is 400 `bad_json`, never a 500, and
    one larger than `_MAX_BODY_BYTES` is 413 `too_large`."""
    raw = await request.body()
    if len(raw) > _MAX_BODY_BYTES:
        raise HTTPException(413, {"code": "too_large",
                                  "message": f"the body is larger than {_MAX_BODY_BYTES // 1024} KiB"})
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise HTTPException(400, {"code": "bad_json", "message": "the body is not valid JSON"})


def _body_dict(body: Any) -> Dict[str, Any]:
    if not isinstance(body, dict):
        raise _bad("body must be a JSON object")
    return body


def _with_issues(template: Dict[str, Any]) -> Dict[str, Any]:
    return {**template, "issues": quest_engine.validate_template(template)}


def _label(canonical: str, lang: str) -> str:
    """The finished display label of a canonical GAME stamp; "" when unset or unreadable."""
    if not canonical:
        return ""
    from app.core.game_time import GameTime
    try:
        return GameTime.parse(canonical).display_label(lang)
    except ValueError:
        return ""


def _story_title(story_id: str) -> str:
    if not story_id:
        return ""
    story = quest_stories.get_story(story_id)
    return str(story.get("title") or "") if story else ""


def _run_row(run: Dict[str, Any], lang: str) -> Dict[str, Any]:
    snapshot = run.get("template_snapshot") or {}
    steps = snapshot.get("steps") if isinstance(snapshot.get("steps"), list) else []
    step_log = [{**entry, "game_label": _label(str(entry.get("game_ts") or ""), lang)}
                for entry in run.get("step_log") or [] if isinstance(entry, dict)]
    run_id = str(run.get("id") or "")
    objects = [
        {"kind": o.get("kind"), "label": o.get("label") or "", "permanent": bool(o.get("permanent")),
         "status": o.get("status")}
        for o in quests.list_objects(run_id)
        if o.get("kind") != "marker"
    ]
    payouts = [
        {"position": p.get("position"), "state": p.get("state"), "issues": p.get("issues") or []}
        for p in quests.list_payouts(states=(), run_id=run_id)
    ]
    if run.get("state") == "open":
        judgements = [
            {
                "mind": j.get("mind") or "",
                "avatar": j.get("avatar") or "",
                "state": j.get("state") or "",
                "reason": j.get("reason") or "",
                "judged_at": j.get("judged_at") or None,
            }
            for j in quests.list_judgements(run_id, step=int(run.get("current_step") or 0))
        ]
    else:
        judgements = []
    return {
        "id": run.get("id"),
        "template_id": run.get("template_id") or "",
        "origin": str(snapshot.get("origin") or "admin"),
        "story_id": run.get("story_id") or "",
        "chapter_index": int(run.get("chapter_index") if run.get("chapter_index") is not None else -1),
        "story_title": _story_title(str(run.get("story_id") or "")),
        "title": quest_engine.render_text(str(snapshot.get("title") or ""), run),
        "state": run.get("state"),
        "current_step": run.get("current_step"),
        "step_count": len(steps),
        "step_log": step_log,
        "bindings": run.get("bindings") or {},
        "binding_labels": run.get("binding_labels") or {},
        "issues": run.get("issues") or [],
        "started_game_label": _label(run.get("started_game_ts") or "", lang),
        "expires_label": _label(run.get("expires_at") or "", lang),
        "objects": objects,
        "payouts": payouts,
        "judgements": judgements,
    }


# --- Catalog --------------------------------------------------------------------------------------

@router.get("/catalog")
def get_catalog() -> Dict[str, Any]:
    """The registered quest types (public descriptors) plus the role kinds."""
    return {**quest_catalog.catalog_payload(), "role_kinds": list(quest_catalog.ROLE_KINDS)}


# --- Templates ------------------------------------------------------------------------------------

_GENERATED_FILTER = {"0": False, "1": True, "all": None}


@router.get("/templates")
def list_templates_route(generated: str = "0") -> Dict[str, List[Dict[str, Any]]]:
    """Templates as list rows, newest first, with their count of not yet ended runs.
    `generated`: `0` (default) = library (hides unkept generated), `1` = unkept generated only, `all` = every template."""
    if generated not in _GENERATED_FILTER:
        raise _bad("generated is 0, 1 or all")
    rows = []
    for t in quests.list_templates(generated=_GENERATED_FILTER[generated]):
        rows.append({
            "id": t["id"], "title": t.get("title") or "", "state": t.get("state"), "origin": t.get("origin"),
            "kept": bool(t.get("kept")), "revision": t.get("revision"), "updated_at": t.get("updated_at"),
            "open_runs": quests.count_runs(quests.RUN_OPEN_STATES, template_id=t["id"]),
        })
    return {"templates": rows}


@router.get("/templates/{template_id}")
def get_template_route(template_id: str) -> Dict[str, Any]:
    """The full template (GM notes included) plus its authoring issues."""
    template = quests.get_template(template_id)
    if template is None:
        raise _not_found("Quest template", template_id)
    return _with_issues(template)


@router.post("/templates")
async def create_template_route(request: Request):
    """Create a template; it always starts as a `draft` of origin `admin`."""
    body = await _json(request)
    return await asyncio.to_thread(_create_template_sync, body)


def _create_template_sync(body: Any) -> Dict[str, Any]:
    body = _body_dict(body)
    unknown = sorted(set(body) - set(_CREATE_KEYS))
    if unknown:
        raise _bad(f"not a quest template field: {', '.join(unknown)}")
    if not isinstance(body.get("title"), str) or not body["title"].strip():
        raise _bad("title is required")
    msg = quest_engine.check_template_fields(body)
    if msg:
        raise _bad(msg)
    try:
        template = quests.create_template(**body)
    except _STORE_REFUSALS as e:
        raise _bad(str(e))
    return _with_issues(template)


@router.put("/templates/{template_id}")
async def update_template_route(template_id: str, request: Request):
    """Edit the editable keys of a template against `base_revision`. A template whose resulting state is
    `ready` must have no issues (422 `invalid`)."""
    body = await _json(request)
    return await asyncio.to_thread(_update_template_sync, template_id, body)


def _update_template_sync(template_id: str, body: Any) -> Dict[str, Any]:
    body = dict(_body_dict(body))
    if "base_revision" not in body:
        raise HTTPException(428, {"code": "revision_required", "message":
                                  "base_revision missing — load the template first (field revision)"})
    base = body.pop("base_revision")
    if isinstance(base, bool) or not isinstance(base, int):
        raise _bad("base_revision must be an integer")
    unknown = sorted(set(body) - set(quests.EDITABLE_TEMPLATE_KEYS))
    if unknown:
        raise _bad(f"not editable on a quest template: {', '.join(unknown)}")
    if "state" in body and body["state"] not in ("draft", "ready"):
        raise _bad("state is draft or ready")
    msg = quest_engine.check_template_fields(body)
    if msg:
        raise _bad(msg)
    current = quests.get_template(template_id)
    if current is None:
        raise _not_found("Quest template", template_id)
    if int(current.get("revision") or 0) != base:
        raise HTTPException(409, {"code": "stale", "current": current.get("revision"),
                                  "message": "The template changed since it was loaded"})
    merged = {**current, **body}
    if merged.get("state") == "ready":
        issues = quest_engine.validate_template(merged)
        if issues:
            raise HTTPException(422, {"code": "invalid", "issues": issues})
    try:
        updated = quests.update_template(template_id, body, base_revision=base)
    except quests.StaleRevision as e:
        raise HTTPException(409, {"code": "stale", "current": e.current,
                                  "message": "The template changed since it was loaded"})
    except KeyError:
        raise _not_found("Quest template", template_id)
    except _STORE_REFUSALS as e:
        raise _bad(str(e))
    return _with_issues(updated)


@router.delete("/templates/{template_id}")
async def delete_template_route(template_id: str):
    """Delete a template; refused (409 `has_open_runs`) while one of its runs has not ended."""
    return await asyncio.to_thread(_delete_template_sync, template_id)


def _delete_template_sync(template_id: str) -> Dict[str, bool]:
    if quests.get_template(template_id) is None:
        raise _not_found("Quest template", template_id)
    if quests.count_runs(quests.RUN_OPEN_STATES, template_id=template_id) > 0:
        raise HTTPException(409, {"code": "has_open_runs",
                                  "message": "End the open runs of this template before deleting it"})
    if not quests.delete_template(template_id):
        raise _not_found("Quest template", template_id)
    return {"ok": True}


@router.post("/templates/{template_id}/start")
async def start_template_route(template_id: str, request: Request,
                               user: Dict[str, Any] = Depends(require_admin)):
    """Start a run of a `ready` template with `{"bindings": {role: binding}}`."""
    body = await _json(request)
    return await asyncio.to_thread(_start_sync, template_id, body, str(user.get("username") or ""))


def _start_sync(template_id: str, body: Any, started_by: str) -> Dict[str, Any]:
    bindings = _body_dict(body).get("bindings", {})
    if not isinstance(bindings, dict):
        raise _bad("bindings must be an object")
    if quests.get_template(template_id) is None:
        raise _not_found("Quest template", template_id)
    try:
        return quest_engine.start_run(template_id, bindings, started_by=started_by)
    except quest_engine.QuestRefused as e:
        raise HTTPException(422, {"code": "refused", "issues": e.issues})


# --- Runs -----------------------------------------------------------------------------------------

@router.get("/runs")
def list_runs_route(state: str = "", lang: str = "en") -> Dict[str, List[Dict[str, Any]]]:
    """Runs as list rows: every not yet ended run first, then the newest ended ones (at most 50).
    `state` narrows the list to that one state."""
    all_states = quests.RUN_OPEN_STATES + quests.RUN_ENDED_STATES
    if state and state not in all_states:
        raise _bad(f"state is one of {', '.join(all_states)}")
    if state:
        limit = 0 if state in quests.RUN_OPEN_STATES else _ENDED_RUNS_LIMIT
        runs = quests.list_runs(states=(state,), limit=limit)
    else:
        runs = (quests.list_runs(states=quests.RUN_OPEN_STATES)
                + quests.list_runs(states=quests.RUN_ENDED_STATES, limit=_ENDED_RUNS_LIMIT))
    return {"runs": [_run_row(r, lang) for r in runs]}


@router.post("/runs/{run_id}/cancel")
async def cancel_run_route(run_id: str):
    """End a not yet ended run as `cancelled`; `ok` is False when it had ended or is unknown."""
    return {"ok": await asyncio.to_thread(quest_engine.cancel_run, run_id)}


@router.post("/runs/{run_id}/retry")
async def retry_run_route(run_id: str):
    """Re-arms every failed payout of a not-ended (or done) run and clears a preparing run's issues."""
    return {"ok": await asyncio.to_thread(quest_effects.retry, run_id)}


# --- Authoring ------------------------------------------------------------------------------------

@router.post("/generate", status_code=202)
async def generate_quest_route(request: Request) -> Dict[str, str]:
    """Enqueue a background LLM quest-authoring job (`quest_generate`)."""
    body = _body_dict(await _json(request))
    brief = body.get("brief")
    if not isinstance(brief, str):
        raise _bad("brief must be text")
    giver = body.get("giver")
    if giver is not None and not isinstance(giver, str):
        raise _bad("giver must be text")
    try:
        task_id = await asyncio.to_thread(quest_authoring.submit, brief, giver)
    except ValueError as e:
        raise _bad(str(e))
    except quest_authoring.GenerateBusy:
        raise HTTPException(409, {"code": "busy", "message": "a quest is already being generated"})
    return {"task_id": task_id}


@router.get("/generate/jobs")
async def list_generate_jobs_route(request: Request) -> Dict[str, List[Dict[str, Any]]]:
    """Recent `quest_generate` jobs (`limit` 1..50, default 10)."""
    raw = request.query_params.get("limit")
    if raw is None or raw == "":
        n = 10
    else:
        try:
            n = int(raw)
        except ValueError:
            raise _bad("limit must be an integer between 1 and 50")
        if not 1 <= n <= 50:
            raise _bad("limit must be an integer between 1 and 50")
    return {"jobs": await asyncio.to_thread(quest_authoring.recent_jobs, n)}


# --- Stories (quest stage 4) ----------------------------------------------------------------------

def _story_refused(e: quest_story.StoryRefused) -> HTTPException:
    status = {"not_found": 404, "invalid": 422, "cap": 409, "bad_state": 409, "no_chapters": 409}.get(e.code, 409)
    detail: Dict[str, Any] = {"code": e.code, "message": e.message}
    if e.issues:
        detail["issues"] = e.issues
    return HTTPException(status, detail)


def _check_cast(body: Dict[str, Any]) -> None:
    """Every cast name must be an existing character (exact name, no first-name resolution)."""
    cast = body.get("cast_names")
    if not isinstance(cast, list):
        return
    from app.models.character import character_exists
    missing = [n for n in cast if isinstance(n, str) and n.strip() and not character_exists(n.strip())]
    if missing:
        raise _bad(f"unknown character: {', '.join(missing)}")


def _story_row(story: Dict[str, Any]) -> Dict[str, Any]:
    chapters = quest_stories.list_chapters(story["id"])
    current = next((c for c in chapters if c["idx"] == int(story["current_chapter"])), None)
    return {
        "id": story["id"], "title": story.get("title") or "", "state": story["state"],
        "approval": story["approval"], "chapters": len(story.get("chapters") or []),
        "current_chapter": int(story["current_chapter"]),
        "chapter_state": current["state"] if current else "",
        "revision": story["revision"], "updated_at": story.get("updated_at"),
    }


def _story_detail(story_id: str, lang: str) -> Dict[str, Any]:
    story = quest_stories.get_story(story_id)
    if story is None:
        raise _not_found("Story", story_id)
    chapters = []
    for ch in quest_stories.list_chapters(story_id):
        runs = {r["id"]: r for r in quest_stories.chapter_runs(story_id, ch["idx"])}
        entries = []
        for q in ch["quests"]:
            run = runs.get(str(q.get("run_id") or ""))
            tpl = quests.get_template(str(q.get("template_id") or "")) if q.get("template_id") else None
            entries.append({
                "template_id": q.get("template_id") or "", "title": q.get("title") or "",
                "template_state": (tpl or {}).get("state") or "", "template_exists": tpl is not None,
                "kept": bool((tpl or {}).get("kept")),
                "bindings": q.get("bindings") or {}, "ok": bool(q.get("ok")), "issues": q.get("issues") or [],
                "run_id": q.get("run_id") or "", "run_state": (run or {}).get("state") or "",
            })
        chapters.append({
            "idx": ch["idx"], "goal": ch["goal"], "state": ch["state"], "summary": ch["summary"],
            "issues": ch["issues"], "quests": entries,
            "opened_label": _label(ch.get("opened_game_ts") or "", lang),
            "ended_label": _label(ch.get("ended_game_ts") or "", lang),
        })
    return {**story, "chapter_rows": chapters, "max_running": quest_story.max_running()}


@router.get("/stories")
def list_stories_route() -> Dict[str, List[Dict[str, Any]]]:
    """Every story as a list row, newest first."""
    return {"stories": [_story_row(s) for s in quest_stories.list_stories()]}


@router.get("/stories/{story_id}")
def get_story_route(story_id: str, lang: str = "en") -> Dict[str, Any]:
    """One story with its frame and the chapters it reached (quests, run states, summaries)."""
    return _story_detail(story_id, lang)


@router.post("/stories")
async def create_story_route(request: Request, lang: str = "en") -> Dict[str, Any]:
    """Create a draft story from its frame (title, premise, direction, cast_names, chapters, approval)."""
    body = _body_dict(await _json(request))
    unknown = sorted(set(body) - set(quest_stories.STORY_CONTENT_KEYS))
    if unknown:
        raise _bad(f"not a story field: {', '.join(unknown)}")
    if not isinstance(body.get("title"), str) or not body["title"].strip():
        raise _bad("title must not be empty")
    await asyncio.to_thread(_check_cast, body)
    try:
        story = await asyncio.to_thread(lambda: quest_stories.create_story(**body))
    except _STORE_REFUSALS as e:
        raise _bad(str(e))
    return _story_detail(story["id"], lang)


@router.put("/stories/{story_id}")
async def update_story_route(story_id: str, request: Request, lang: str = "en") -> Dict[str, Any]:
    """Edit the frame against `base_revision` (428 `revision_required`, 409 `stale`). The chapters a started
    story already reached are fixed (400)."""
    body = dict(_body_dict(await _json(request)))
    if "base_revision" not in body:
        raise HTTPException(428, {"code": "revision_required", "message":
                                  "base_revision missing — load the story first (field revision)"})
    base = body.pop("base_revision")
    if isinstance(base, bool) or not isinstance(base, int):
        raise _bad("base_revision must be an integer")
    if "title" in body and (not isinstance(body["title"], str) or not body["title"].strip()):
        raise _bad("title must not be empty")
    await asyncio.to_thread(_check_cast, body)
    try:
        await asyncio.to_thread(quest_stories.update_story, story_id, body, base_revision=base)
    except KeyError:
        raise _not_found("Story", story_id)
    except quest_stories.StaleRevision as e:
        raise HTTPException(409, {"code": "stale", "current": e.current,
                                  "message": "The story changed since it was loaded"})
    except _STORE_REFUSALS as e:
        raise _bad(str(e))
    return _story_detail(story_id, lang)


@router.delete("/stories/{story_id}")
async def delete_story_route(story_id: str) -> Dict[str, bool]:
    """Delete a story that is not running or halted (409 `active`); its unkept generated templates that never
    got a run go with it."""
    def _sync() -> Dict[str, bool]:
        story = quest_stories.get_story(story_id)
        if story is None:
            raise _not_found("Story", story_id)
        if story["state"] in quest_stories.STORY_ACTIVE_STATES:
            raise HTTPException(409, {"code": "active", "message": "Stop the story before deleting it"})
        for ch in quest_stories.list_chapters(story_id):
            for q in ch["quests"]:
                tid = str(q.get("template_id") or "")
                tpl = quests.get_template(tid) if tid else None
                if tpl and not tpl.get("kept") and tpl.get("origin") == "story" \
                        and quests.count_runs((), template_id=tid) == 0:
                    quests.delete_template(tid)
        return {"ok": quest_stories.delete_story(story_id)}
    return await asyncio.to_thread(_sync)


@router.post("/stories/{story_id}/start")
async def start_story_route(story_id: str, lang: str = "en") -> Dict[str, Any]:
    """Start a draft story under `quests.max_running_stories` (409 `cap`); chapter 1 is written in the background."""
    try:
        await asyncio.to_thread(quest_story.start, story_id)
    except quest_story.StoryRefused as e:
        raise _story_refused(e)
    return _story_detail(story_id, lang)


@router.post("/stories/{story_id}/stop")
async def stop_story_route(story_id: str, lang: str = "en") -> Dict[str, Any]:
    """Stop a running or halted story; the open runs of its chapters are cancelled."""
    try:
        await asyncio.to_thread(quest_story.stop, story_id)
    except quest_story.StoryRefused as e:
        raise _story_refused(e)
    return _story_detail(story_id, lang)


@router.post("/stories/{story_id}/retry")
async def retry_story_route(story_id: str, lang: str = "en") -> Dict[str, Any]:
    """Write the current chapter again (a failed or awaiting chapter, or the chapter of a halted story)."""
    try:
        await asyncio.to_thread(quest_story.retry, story_id)
    except quest_story.StoryRefused as e:
        raise _story_refused(e)
    return _story_detail(story_id, lang)


@router.post("/stories/{story_id}/chapters/{idx}/approve")
async def approve_chapter_route(story_id: str, idx: int, request: Request, lang: str = "en") -> Dict[str, Any]:
    """Open an awaiting chapter: `{"bindings"?: {template_id: {role: binding}}}` replaces proposed bindings.
    Any quest that cannot start refuses the whole chapter (422 `invalid` with issues), also when every start
    was refused by the engine."""
    raw = await request.body()
    body = _body_dict(await _json(request)) if raw.strip() else {}
    bindings = body.get("bindings", {})
    if not isinstance(bindings, dict):
        raise _bad("bindings must be an object")
    try:
        await asyncio.to_thread(quest_story.approve, story_id, idx, bindings)
    except quest_story.StoryRefused as e:
        raise _story_refused(e)
    return _story_detail(story_id, lang)


# ── Reuse across worlds (quest stage 5) ──────────────────────────────────

def _zip_response(blob: bytes, name: str) -> Response:
    import re as _re
    safe = _re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-") or "quest"
    return Response(blob, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{safe}.zip"'})


@router.get("/templates/{template_id}/export")
async def export_template_route(template_id: str) -> Response:
    """The quest pack of a library template (400 for an unkept generated one)."""
    from app.core import quest_packs
    if quests.get_template(template_id) is None:
        raise _not_found("Quest template", template_id)
    try:
        blob = await asyncio.to_thread(quest_packs.export_quest, template_id)
    except ValueError as e:
        raise _bad(str(e))
    return _zip_response(blob, f"quest-{template_id}")


@router.get("/stories/{story_id}/export")
async def export_story_route(story_id: str) -> Response:
    """The story pack of a story frame."""
    from app.core import quest_packs
    if quest_stories.get_story(story_id) is None:
        raise _not_found("Story", story_id)
    try:
        blob = await asyncio.to_thread(quest_packs.export_story, story_id)
    except ValueError as e:
        raise _bad(str(e))
    return _zip_response(blob, f"story-{story_id}")


async def _pack_source(file: UploadFile | None, catalog_id: str, pack_id: str) -> bytes:
    """The pack bytes from an upload, or from a catalog (catalog_id + pack_id)."""
    if file is not None and file.filename:
        from app.core.upload_limits import read_upload_capped
        from app.routes.content_packs import _max_pack_mb
        return await read_upload_capped(file, max_bytes=_max_pack_mb() * 1024 * 1024, what="pack")
    if pack_id.strip():
        from app.routes.content_packs import fetch_pack_bytes
        _pack, blob = await fetch_pack_bytes(catalog_id.strip(), pack_id.strip())
        return blob
    raise _bad("send a pack file or a catalog pack id")


@router.post("/import/preview")
async def import_preview_route(file: UploadFile | None = File(None), catalog_id: str = Form(""),
                               pack_id: str = Form("")) -> Dict[str, Any]:
    """What importing a quest or story pack needs: roles (pinned / missing / open), unknown types, props, and the
    refusal issues no binding fixes. Writes nothing."""
    from app.core import quest_packs
    blob = await _pack_source(file, catalog_id, pack_id)
    try:
        return await asyncio.to_thread(quest_packs.preview, blob)
    except ValueError as e:
        raise _bad(f"Invalid quest pack: {e}")
    except (TypeError, KeyError, AttributeError) as e:
        logger.warning("quest pack import: unexpected %s", type(e).__name__, exc_info=True)
        raise _bad(f"Invalid quest pack: {e}")


@router.post("/import/suggest")
async def import_suggest_route(file: UploadFile | None = File(None), catalog_id: str = Form(""),
                               pack_id: str = Form("")) -> Dict[str, Any]:
    """The tool LLM's binding proposal for the open roles (task quest_import_bind); the admin confirms."""
    from app.core import quest_packs
    blob = await _pack_source(file, catalog_id, pack_id)
    try:
        return await asyncio.to_thread(quest_packs.suggest_bindings, blob)
    except ValueError as e:
        raise _bad(f"Invalid quest pack: {e}")
    except (TypeError, KeyError, AttributeError) as e:
        logger.warning("quest pack import: unexpected %s", type(e).__name__, exc_info=True)
        raise _bad(f"Invalid quest pack: {e}")
    except Exception as e:  # noqa: BLE001 - an LLM outage is a 502, never a 500
        raise HTTPException(502, {"code": "llm_failed", "message": str(e)[:300]})


@router.post("/import")
async def import_route(file: UploadFile | None = File(None), catalog_id: str = Form(""),
                       pack_id: str = Form(""), bindings: str = Form("{}")) -> Dict[str, Any]:
    """Import a quest or story pack with the admin's bindings (JSON object role key -> binding). 422 `refused`
    with issues while a role is unbound, a pinned entity is missing or a type is unknown; nothing is written then."""
    from app.core import quest_packs
    try:
        chosen = json.loads(bindings or "{}")
    except ValueError:
        raise HTTPException(400, {"code": "bad_json", "message": "bindings is not valid JSON"})
    if not isinstance(chosen, dict):
        raise _bad("bindings must be a JSON object")
    blob = await _pack_source(file, catalog_id, pack_id)
    try:
        result = await asyncio.to_thread(quest_packs.import_pack, blob, chosen)
    except quest_packs.ImportRefused as e:
        raise HTTPException(422, {"code": "refused", "issues": e.issues})
    except ValueError as e:
        raise _bad(f"Invalid quest pack: {e}")
    except (TypeError, KeyError, AttributeError) as e:
        logger.warning("quest pack import: unexpected %s", type(e).__name__, exc_info=True)
        raise _bad(f"Invalid quest pack: {e}")
    if result["type"] == "quest":
        return {"type": "quest", "template": _with_issues(result["template"])}
    return {"type": "story", "story": result["story"]}
