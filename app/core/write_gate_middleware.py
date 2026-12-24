"""Requests that write the build wait at the write gate (core.write_gate) while a variant is synchronised.

The innermost middleware: a request that is refused anyway (401, 403) never waits, and the 409 carries the CORS headers. A
request inside counts as a writer until it is answered, so its handler and its worker threads write without waiting. A
streaming answer lets go when it starts; what it writes afterwards waits on its own. The body is read before the entry,
UPLOAD_ROUTES excepted.

A request that renders, asks an LLM, runs Blender or loads from another server must not be inside meanwhile: the sync would
wait for it. Such a route is in SLOW_ROUTES or NO_BUILD_ROUTES; scripts/smoke_write_gate_routes.py finds one that is not.

GET routes are not gated. The door and window models that composing a scene queues are covered by their publisher
(``door_models._publish``), like every other write in the background.
"""
import re
from typing import Iterable

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core import upload_limits, write_gate
from app.core.i18n import language_of, t

WAIT_S = 15.0

#: Below these paths a write can touch build tables or build folders. ``/admin/variant`` must never be one of them: the
#: sync would wait for its own request.
GATED_PREFIXES = (
    "/world", "/inventory", "/rules", "/quests", "/poses", "/assets",
    "/admin/prompt-filters", "/admin/templates", "/admin/settings", "/admin/world-settings", "/admin/world-setup",
    "/admin/stat-rules", "/admin/image-postprocess",
    "/api/content", "/world-dev", "/play/drop", "/play/pickup", "/play/room-item",
)
_LOCATION = "/world/locations/{location_id}"
_GALLERY = "/world/locations/{location_name}"
_PROP = "/world/props/{prop_id}"
_VARIANT = _PROP + "/variants/{index}"

#: These wait at the entry like the others (or are answered 409), but are not inside while they run: each write of theirs
#: goes through writing() / writing_async(). Route -> what it waits for.
SLOW_ROUTES = {
    ("POST", _LOCATION + "/model3d/lod"): "Blender",
    ("POST", _LOCATION + "/rooms/{room_id}/model3d/lod"): "Blender",
    ("POST", _LOCATION + "/rooms/{room_id}/model3d/water/detect"): "Blender",
    ("POST", _GALLERY + "/background"): "a render",
    ("POST", _GALLERY + "/gallery"): "a render",
    ("POST", _GALLERY + "/gallery/{image_name}/time-variant"): "a render",
    ("POST", "/world/props/mount-classify"): "an LLM",
    ("POST", _PROP + "/surface"): "Blender",
    ("POST", _PROP + "/rotation"): "Blender",
    ("POST", _PROP + "/areas"): "Blender",
    ("DELETE", _PROP + "/areas/{area_id}"): "Blender",
    ("DELETE", _VARIANT): "Blender",
    ("POST", _VARIANT + "/upload"): "Blender",
    ("POST", _VARIANT + "/models/select"): "Blender",
    ("POST", _VARIANT + "/models/lod"): "Blender",
    ("DELETE", _VARIANT + "/models"): "Blender",
    ("POST", _VARIANT + "/water/detect"): "Blender",
    ("POST", "/api/content/install"): "a download",
    ("POST", "/api/content/install_url"): "a download",
    ("POST", "/quests/import"): "a download",
    # Inside, it would wait for itself. No sync of the tab starts while the run is open.
    ("POST", "/world-dev/free/{run_id}/discard"): "the gate, to take back a sync of the run",
}
#: These write no build data and are not gated. Route -> what they do instead.
NO_BUILD_ROUTES = {
    ("POST", _LOCATION + "/building-assistant/propose"): "a proposal of an LLM",
    ("POST", _LOCATION + "/hull/propose"): "a proposal of an LLM",
    ("POST", "/world/rooms/{room_id}/description-sync"): "a proposal of an LLM",
    ("POST", "/world/imagegen-enhance-prompt"): "a proposal of an LLM",
    ("POST", "/world/compose-preview"): "a preview",
    ("POST", "/inventory/items/suggest-back-text"): "a proposal of an LLM",
    ("POST", "/api/content/character-intro-suggest"): "a proposal of an LLM",
    ("POST", "/api/content/publish"): "an upload to a catalog",
    ("POST", "/quests/import/preview"): "a preview",
    ("POST", "/quests/import/suggest"): "a proposal of an LLM",
    ("POST", "/admin/settings/decision/test"): "a call to a decision model",
    # The clip library belongs to the installation, not to the world.
    ("POST", "/assets/animation-clips/{library}/{rel:path}/orient"): "a clip",
    ("POST", "/assets/clip-catalog/{take_id}/import"): "a clip",
    ("POST", "/assets/clips-inbox/upload"): "a clip",
    ("POST", "/assets/clips-inbox/preview"): "a preview",
    ("POST", "/assets/clips-inbox/import"): "a clip",
    ("POST", "/assets/clips-inbox/import-alt"): "a clip",
}
#: Multipart uploads that are too big to keep in memory: their body is read while they are inside. Admins only; the
#: handler checks the size.
UPLOAD_ROUTES = (
    ("POST", _LOCATION + "/model3d/upload"),
    ("POST", _LOCATION + "/rooms/{room_id}/model3d/upload"),
    ("POST", _GALLERY + "/background/upload"),
    ("POST", _VARIANT + "/source"),
    ("POST", "/world/surface-textures/{kind}/upload"),
    ("POST", "/world/props/import"),
    ("POST", "/world/map/import"),
    ("POST", "/world/locations/import"),
    ("POST", "/inventory/items/import"),
    ("POST", "/rules/import"),
    ("POST", "/admin/prompt-filters/import"),
    ("POST", "/api/content/install_upload"),
    ("POST", "/api/content/preview"),
    ("POST", "/api/content/import"),
)
_WRITES = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _patterns(routes: Iterable[tuple]) -> list:
    """(method, regex) of each route; the middleware runs before the routing and knows only the path."""
    parts = {"path": ".+", "": "[^/]+"}
    return [(method, re.compile("".join(
        parts[piece.partition(":")[2].rstrip("}")] if piece.startswith("{") else re.escape(piece)
        for piece in re.split(r"(\{[^}]*\})", path)))) for method, path in routes]


_SLOW, _NO_BUILD, _UPLOADS = _patterns(SLOW_ROUTES), _patterns(NO_BUILD_ROUTES), _patterns(UPLOAD_ROUTES)


def _is_one_of(patterns: list, method: str, path: str) -> bool:
    return any(method == wanted and pattern.fullmatch(path) for wanted, pattern in patterns)


def is_gated(method: str, path: str) -> bool:
    return (method in _WRITES and any(path == prefix or path.startswith(prefix + "/") for prefix in GATED_PREFIXES)
            and not _is_one_of(_NO_BUILD, method, path))


def is_slow(method: str, path: str) -> bool:
    return _is_one_of(_SLOW, method, path)


def _is_stream(start: Message) -> bool:
    return not any(name.lower() == b"content-length" for name, _ in start.get("headers") or ())


def _is_upload(scope: Scope) -> bool:
    kind = next((value for name, value in scope["headers"] if name.lower() == b"content-type"), b"")
    return kind.lower().startswith(b"multipart/") and _is_one_of(_UPLOADS, scope["method"], scope["path"])


async def _body_first(scope: Scope, receive: Receive) -> Receive:
    """Read the whole body and hand it on afterwards: a client that sends slowly must not be inside meanwhile. It is kept
    in memory, so HTTPException 413 above the server's upload cap, by its Content-Length or as soon as it is exceeded."""
    upload_limits.guard_content_length(Request(scope), what="Request body")
    limit, size, messages = upload_limits.max_upload_bytes(), 0, []
    while True:
        messages.append(await receive())
        size += len(messages[-1].get("body") or b"")
        if size > limit:
            raise HTTPException(413, f"Request body exceeds the {upload_limits.mb(limit)} MB limit (server.max_upload_mb)")
        if messages[-1]["type"] != "http.request" or not messages[-1].get("more_body"):
            break
    waiting = iter(messages)

    async def replay() -> Message:
        message = next(waiting, None)
        return await receive() if message is None else message
    return replay


class WriteGateMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_gated(scope["method"], scope["path"]) or not write_gate.applies():
            await self.app(scope, receive, send)
            return
        slow = is_slow(scope["method"], scope["path"])
        if not slow and not _is_upload(scope):
            try:
                receive = await _body_first(scope, receive)
            except HTTPException as e:
                await JSONResponse({"detail": e.detail}, status_code=e.status_code)(scope, receive, send)
                return
        try:
            lease = await write_gate.enter(WAIT_S)
        except write_gate.GateBusy:
            said = t("The world is being synchronised. Try again.", language_of(Request(scope).headers))
            answer = JSONResponse({"detail": said}, status_code=409)
            await answer(scope, receive, send)
            return
        if slow:
            write_gate.leave(lease)
            await self.app(scope, receive, send)
            return
        inside = True

        def let_go() -> None:
            nonlocal inside
            if inside:
                inside = False
                write_gate.leave(lease)

        async def watched(message: Message) -> None:
            if message["type"] == "http.response.start" and _is_stream(message):
                let_go()
            await send(message)

        try:
            await self.app(scope, receive, watched)
        finally:
            let_go()
