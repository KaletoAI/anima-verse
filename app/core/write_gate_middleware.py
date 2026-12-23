"""Requests that write the build wait at the write gate (core.write_gate) while a variant is synchronised.

The innermost middleware: a request that is refused anyway (401, 403) never waits, and the 409 carries the CORS headers. A
request inside counts as a writer until it is answered, so its handler and its worker threads write without waiting. A
streaming answer lets go when it starts; what it writes afterwards waits on its own.

GET routes are not gated. The door and window models that composing a scene queues are covered by their publisher
(``door_models._publish``), like every other write in the background.
"""
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core import write_gate

WAIT_S = 15.0

#: Below these paths a write can touch build tables or build folders. ``/admin/variant`` must never be one of them: the
#: sync would wait for its own request.
GATED_PREFIXES = (
    "/world", "/inventory", "/rules", "/quests", "/poses", "/assets",
    "/admin/prompt-filters", "/admin/templates", "/admin/settings", "/admin/world-settings", "/admin/world-setup",
    "/admin/stat-rules", "/admin/image-postprocess",
    "/api/content", "/world-dev", "/play/drop", "/play/pickup", "/play/room-item",
)
_WRITES = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def is_gated(method: str, path: str) -> bool:
    return method in _WRITES and any(path == prefix or path.startswith(prefix + "/") for prefix in GATED_PREFIXES)


def _is_stream(start: Message) -> bool:
    return not any(name.lower() == b"content-length" for name, _ in start.get("headers") or ())


class WriteGateMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_gated(scope["method"], scope["path"]) or not write_gate.applies():
            await self.app(scope, receive, send)
            return
        try:
            lease = await write_gate.enter(WAIT_S)
        except write_gate.GateBusy:
            answer = JSONResponse({"detail": "The world is being synchronised. Try again."}, status_code=409)
            await answer(scope, receive, send)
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
