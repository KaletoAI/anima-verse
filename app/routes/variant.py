"""Game-Admin -> Variant, and "Create variant" of a base (Setup -> Build export).

The work is core.variant_sync, core.variant_undo, core.variant_page, core.variant_release, core.variant_parked, core.variant_hints and core.variant_create; this module maps
it to HTTP. Admin-only (prefix /admin is on the
auth gate's admin list, the dependency is the second layer). Plain ``def`` routes: all of it reads a world or copies files, which belongs
into a worker thread. An ordinary world answers {variant: false} and refuses the rest.
"""
import errno
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core import build_export, variant_create, variant_freeze, variant_hints, variant_marks, variant_media, variant_page, variant_parked, variant_release, variant_sync, variant_undo, world_dev_runs, write_gate
from app.core.auth_dependency import require_admin
from app.core.build_names import Refusal
from app.core.build_state import ExportUnstable
from app.core.http_files import etag_matches
from app.core.i18n import t
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.variant import WORK_DIR, VariantDamaged, is_variant
from app.core.variant_apply import BACKUPS
from app.core.variant_decide import DecisionOutdated, parse

logger = get_logger("variant_route")

router = APIRouter(prefix="/admin/variant", tags=["variant"], dependencies=[Depends(require_admin)])

#: What passes by itself or with another look; every other refusal is 422.
_NOT_NOW = (variant_sync.SyncBusy, DecisionOutdated, variant_page.LookGone, build_export.ExportBusy)


def _said(refusal: Refusal, lang: str) -> str:
    if isinstance(refusal, variant_release.NotReleasable):
        return refusal.said(lang)
    return t(refusal.template, lang).format(**refusal.params)


def _error(stored: Optional[Sequence[Any]], lang: str) -> str:
    """What went wrong with a sync, as core.variant_apply.error_text keeps it."""
    return t(stored[0], lang).format(**stored[1]) if stored else ""


def _answer(work: Callable[[], Dict[str, Any]], lang: str) -> Dict[str, Any]:
    """The answer, or what went wrong in the reader's language; the log has the trace."""
    try:
        return work()
    except ExportUnstable as e:
        raise HTTPException(503, _said(e, lang)) from e
    except variant_create.TookTooLong as e:
        raise HTTPException(504, _said(e, lang)) from e
    except variant_release.UnknownCharacter as e:
        raise HTTPException(404, _said(e, lang)) from e
    except Refusal as e:
        raise HTTPException(409 if isinstance(e, _NOT_NOW) else 422, _said(e, lang)) from e
    except Exception as e:  # noqa: BLE001
        logger.exception("A request about the variant failed")
        if isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT):
            raise HTTPException(507, t("The disk is full.", lang)) from e
        raise HTTPException(500, t("That did not work: {error}", lang).format(error=e)) from e


@router.get("")
def get_variant(lang: str = "en") -> Dict[str, Any]:
    """Asked every few seconds by an open page."""
    try:
        if not is_variant():
            return {"variant": False}
    except VariantDamaged as e:
        raise HTTPException(500, str(e)) from e

    def state() -> Dict[str, Any]:
        now = variant_page.overview()
        problem, last, lost = now["problem"], now["last"], now["lost_files"]
        return {
            "variant": True, "name": now["name"], "base": now["base"], "reachable": not isinstance(problem, variant_sync.BaseUnreachable),
            "engine_matches": now["engine_matches"], "error": _said(problem, lang) if problem else "",
            "last_sync": {**{k: last[k] for k in ("action", "number", "status", "finished_at")}, "error": _error(last["error"], lang)} if last else None,
            "counts": last["counts"] if last else {}, "number": now["number"], "base_number": now["base_number"],
            "waiting": bool(now["base_number"]) and now["base_number"] != now["number"], "automatic": now["automatic"], "can_undo": now["undoable"] and not now["undo_problem"],
            "undo_hint": _said(now["undo_problem"], lang) if now["undo_problem"] else "",
            "running": now["running"], "run_open": world_dev_runs.open_run() is not None, "unfinished": now["unfinished"], "lost_files": lost,
            "lost_hint": t(variant_sync.LOST, lang).format(files=", ".join(lost[:5]), folder=f"{WORK_DIR}/{BACKUPS}") if lost else "",
            **{key: now[key] for key in ("retired", "arrived", "blocked", "missing", "to_decide")}, "homeless": now["homeless"], "parked": now["parked"]}
    return _answer(state, lang)


@router.get("/marks")
def get_marks(request: Request, lang: str = "en") -> Response:
    """Which objects of this world are not as the base has them, for the views of the Game-Admin. 304 when that is what the page has already."""
    found = _answer(_in_variant(variant_marks.marks), lang)
    headers = {"ETag": f'"{found["revision"]}"', "Cache-Control": "private, no-cache"}
    if etag_matches(request.headers.get("if-none-match"), headers["ETag"]):
        return Response(status_code=304, headers=headers)
    return JSONResponse(found, headers=headers)


@router.get("/media")
def get_media(lang: str = "en") -> Dict[str, Any]:
    """Pictures and models that do not fit what this world says of an object, with the request that makes each. Makes none."""
    return _answer(_in_variant(variant_media.rows), lang)


@router.get("/media/running")
def get_media_running(job: List[str] = Query([], max_length=1000), lang: str = "en") -> Dict[str, Any]:
    """Which of these media (``job`` of the rows of /media) are being made now. Compares nothing."""
    return _answer(_in_variant(lambda: variant_media.running(job)), lang)


class DecisionBody(BaseModel):
    change: Literal["conflict", "own", "only_here", "hidden"]
    kind: str
    id: str
    take: Literal["base", "variant"]
    mark: str
    field: str = ""


class Decisions(BaseModel):
    decisions: List[DecisionBody] = []

    def parsed(self) -> List[Any]:
        return parse(d.model_dump() for d in self.decisions)


@router.post("/preview")
def post_preview(body: Decisions, lang: str = "en") -> Dict[str, Any]:
    """What a sync with these decisions would do: numbers per list and kind, and a token for GET /rows."""
    return _answer(lambda: variant_page.look_ahead(body.parsed()), lang)


@router.get("/last")
def get_last(lang: str = "en") -> Dict[str, Any]:
    """What the last sync or undo changed, the same way."""
    return _answer(_in_variant(variant_page.look_back), lang)


@router.get("/rows")
def get_rows(token: str, change: str, kind: str = "", text: str = "", offset: int = 0, lang: str = "en") -> Dict[str, Any]:
    return _answer(lambda: variant_page.rows(token, change, kind, text, max(0, offset)), lang)


@router.post("/sync")
def post_sync(body: Decisions, lang: str = "en") -> Dict[str, Any]:
    return _answer(lambda: _and_forget(variant_sync.sync(body.parsed())), lang)


@router.post("/undo")
def post_undo(lang: str = "en") -> Dict[str, Any]:
    return _answer(_in_variant(lambda: _and_forget(variant_undo.undo())), lang)


def _and_forget(result: Dict[str, Any]) -> Dict[str, Any]:
    variant_page.forget()
    return {**result, **{key: variant_page.shortened(result[key]) for key in ("open", "kept") if key in result}}


def _in_variant(work: Callable[[], Dict[str, Any]]) -> Callable[[], Dict[str, Any]]:
    def checked() -> Dict[str, Any]:
        if not is_variant():
            raise variant_sync.NoVariant("This world is no variant.")
        return work()
    return checked


def _at_once(work: Callable[[], Dict[str, Any]]) -> Callable[[], Dict[str, Any]]:
    """For what takes effect without a sync: not beside one, and not in a World Dev run, whose Discard would not take it back."""
    def refuse() -> None:
        variant_freeze.refuse_open_run()
        if variant_sync.status()["running"]:
            raise variant_sync.SyncRunning("Another sync is running.")

    def checked() -> Dict[str, Any]:
        refuse()
        with write_gate.writing():
            refuse()        # either may have begun while this waited
            return work()
    return _in_variant(checked)


@router.get("/parked")
def get_parked(lang: str = "en") -> Dict[str, Any]:
    """What waits for a new room, and the rooms it can be set down in."""
    return _answer(_in_variant(lambda: {"parked": variant_page.shortened(variant_parked.waiting()), "rooms": variant_parked.rooms()}), lang)


class Spot(BaseModel):
    place: str
    room: str


@router.post("/parked/{parked_id}/place")
def post_place(parked_id: int, body: Spot, lang: str = "en") -> Dict[str, Any]:
    return _answer(_at_once(lambda: variant_parked.set_down(parked_id, body.place, body.room)), lang)


@router.delete("/parked/{parked_id}")
def delete_parked(parked_id: int, lang: str = "en") -> Dict[str, Any]:
    def discard() -> Dict[str, Any]:
        variant_parked.discard(parked_id)
        return {"deleted": parked_id}
    return _answer(_at_once(discard), lang)


@router.get("/characters")
def get_characters(lang: str = "en") -> Dict[str, Any]:
    """Every character of the base and what an admin decided about it."""
    def rows() -> Dict[str, Any]:
        return {"characters": [{**one, "why_not": _said(one["why_not"], lang) if one["why_not"] else ""} for one in variant_page.characters()]}
    return _answer(_in_variant(rows), lang)


def _decide(name: str, action: Callable[[str], None], lang: str) -> Dict[str, Any]:
    """Also beside a sync and in an open World Dev run: a sync asks again before it writes, and whoever takes somebody out of the world does not wait."""
    def decide() -> Dict[str, Any]:
        with write_gate.writing():
            variant_release.check_known(name)
            action(name)
        return _and_forget({"name": name})
    return _answer(_in_variant(decide), lang)


@router.post("/characters/{name}/release")
def post_release(name: str, lang: str = "en") -> Dict[str, Any]:
    """The only way a character of the base gets into this world: it comes with the next sync."""
    return _decide(name, variant_release.release, lang)


@router.post("/characters/{name}/withdraw")
def post_withdraw(name: str, lang: str = "en") -> Dict[str, Any]:
    return _decide(name, variant_release.withdraw, lang)


@router.post("/characters/{name}/exclude")
def post_exclude(name: str, lang: str = "en") -> Dict[str, Any]:
    return _decide(name, variant_release.exclude, lang)


@router.post("/characters/{name}/include")
def post_include(name: str, lang: str = "en") -> Dict[str, Any]:
    return _decide(name, variant_release.include, lang)


class Own(BaseModel):
    #: Judged by core.variant_age, which says in the reader's language what is wrong with it. None for one that goes on with its leader.
    age: Any = None


@router.post("/characters/{name}/own")
def post_own(name: str, body: Own = Own(), lang: str = "en") -> Dict[str, Any]:
    return _decide(name, lambda who: variant_release.continue_as_own(who, body.age), lang)


@router.post("/characters/{name}/seen")
def post_seen(name: str, lang: str = "en") -> Dict[str, Any]:
    """The admin knows what this one came without."""
    return _decide(name, variant_release.seen, lang)


class ObjectBody(BaseModel):
    kind: str
    id: str


class HintBody(ObjectBody):
    what: str
    other: Optional[ObjectBody] = None
    mark: str


@router.post("/hints/dismiss")
def post_dismiss(body: HintBody, lang: str = "en") -> Dict[str, Any]:
    """The object stays where it is; the hint comes back when the base changes something about it. For a mention: the texts stay, until one changes."""
    def dismiss() -> Dict[str, Any]:
        if body.what == variant_hints.MENTIONED:
            variant_page.dismiss_mention(body.kind, body.id, body.mark)
        else:
            variant_hints.dismiss(body.kind, body.id, body.what, (body.other.kind, body.other.id) if body.other else None, body.mark)
        return {"dismissed": True}
    return _answer(_at_once(dismiss), lang)


class Automatic(BaseModel):
    on: bool


@router.post("/automatic")
def post_automatic(body: Automatic, lang: str = "en") -> Dict[str, Any]:
    def switch() -> Dict[str, Any]:
        variant_sync.set_automatic(body.on)
        return {"automatic": variant_sync.automatic()}
    return _answer(_in_variant(switch), lang)


class NewVariant(BaseModel):
    name: str
    target: str
    port: int = 8001


@router.post("/create")
def post_create(body: NewVariant, lang: str = "en") -> Dict[str, Any]:
    """Writes a build export of this world and creates the variant from it. Nothing is started: the answer holds the commands."""
    def create() -> Dict[str, Any]:
        if world_dev_runs.open_run() is not None:
            raise variant_sync.RunOpen("A World Dev run is open. Accept or discard it first.")
        made = variant_create.create_apart(get_storage_dir().resolve(), body.target.strip(), body.name, body.port)
        return {**made, "notes": [t(note, lang) for note in made["notes"]]}
    return _answer(create, lang)
