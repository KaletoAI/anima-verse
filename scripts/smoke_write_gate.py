#!/usr/bin/env python3
"""Smoke: writers of the build wait while a variant's sync exchanges it (app/core/write_gate.py, write_gate_middleware.py).

Usage: PYTHONPATH=<repo> ./.venv/bin/python scripts/smoke_write_gate.py      (no server; about 35 s, two real waits of 15 s)

Every expected value follows from the contract (docs/superpowers/specs/2026-12-23-world-variants-design.md § 4 step 3):

A) An ordinary world (no variant.json): writing() enters at once although somebody holds the gate, and so does a
   gated HTTP request. "At once" is under 0.3 s; the holder holds for 1 s.
B) A variant: the holder holds for 0.6 s; a writer that asks 0.1 s later enters after the holder has left, so it
   waited 0.5 s, and never before. try_writing() says False meanwhile and True afterwards.
C) A sync waits for a running write. The write enters writing() a second time, and a thread that got a copy of its
   context enters too: neither waits. The sync enters only when all three are out.
D) A write that takes 20 s: exclusive() with its own limit gives up at 15 s (14.9 to 16) with GateBusy. A second
   writer that came during that wait enters within 0.5 s of it, while the long write still runs.
E) A task or thread that outlives the write it was started in holds nothing: its writing() waits like any other.
F) exclusive() inside writing() can only wait for itself: RuntimeError at once. The holder itself may write.
G) HTTP, through the middleware order of the server (CORS outside, the gate innermost):
   - POST /world/x waits for a holder of 0.6 s, a GET sent meanwhile answers before the holder leaves;
   - a holder of 16 s: the POST is answered 409 after 15 s (14.9 to 16), with the detail of the contract and
     access-control-allow-origin for the asking origin;
   - a running POST is a holder: exclusive(0.3) raises GateBusy; the handler's own writing() in the thread pool
     goes on although the sync waits;
   - a streaming answer lets go when it starts: exclusive(0.5) succeeds while the stream is still open;
   - a handler that raises lets go;
   - a client that sends its body slowly is not inside yet: exclusive(0.3) succeeds after the first of two chunks, and the
     handler then gets both. Calling the body multipart changes nothing, except on a route of UPLOAD_ROUTES (GateBusy);
   - a body read before the entry is kept in memory: above the upload cap (here 10 bytes) it is a 413, by its
     Content-Length before anything is read, else after the chunk that exceeds it. A multipart upload is left to its route;
   - a route of SLOW_ROUTES waits at the entry for a holder of 0.6 s, but is not inside while it runs: exclusive(0.3)
     succeeds meanwhile, and the handler's own writing() waits for that holder;
   - a route of NO_BUILD_ROUTES answers while the gate is held.
   In app.server the gate is the innermost middleware (the last of app.user_middleware).
H) Prefixes, by hand: a prefix covers itself and what lies below it, not a longer word. A listed route is recognised by
   its path: {x} is one segment, {rel:path} may be several; every listed route is below a gated prefix.
I) AST: each publisher's final write is inside writing() / writing_async() or in a function decorated with it, and
   no render, mesh job or Blender run is. props._author_write takes the gate before the prop's mutex.
J) A real publisher: ModelGallery.select in a variant waits for the holder.
K) A sync changes a file or a row between the reading and the writing of a publisher. The new value survives:
   - item_mesh._reduce_worker, _generate_worker: model.glb and model.json are the ones of the sync, the job's are dropped,
     and a failure of the job is not written over them either;
   - item_mesh._record_auto_failure: the sync brought a mesh, so no auto_error is written;
   - item_mesh.recover_interrupted: the record of the sync ("done", bbox 7) stays, no interrupted_at;
   - refine.apply_script: the sync's model stays, applied False, outcome "interrupted", no raw/ copy of it;
   - bake_surface_result: the sync's lattice stays, reason "busy"; store_item_image: the sync's image stays;
   - describe_room with an image prompt only: the description the sync brought stays, the image prompt is written;
   - props._ensure_bbox: a sidecar replaced after it was read is not written back.
   - props._reduce_to_low, started while the sync holds: the sync changes the full mesh, so no low mesh is stored;
   - a generated prop mesh with one distance mesh: while that is re-encoded nobody is inside and the author mutex is free;
     stored are the re-encoded file and, under raw/, the delivered one.
   watch(): True only when a sync held the gate since or at that moment AND the value differs. Without a sync the later
   writer wins.
   AST: every other publisher with long work asks again inside the gate.
"""
import ast
import asyncio
import contextvars
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
_TMP = tempfile.TemporaryDirectory(prefix="av-write-gate-")
ROOT = Path(_TMP.name)
ORDINARY, VARIANT = ROOT / "ordinary", ROOT / "variant"
for folder in (ORDINARY, VARIANT, ROOT / "instance"):
    folder.mkdir()
(VARIANT / "variant.json").write_text(json.dumps(
    {"base": str(ORDINARY), "base_id": "b1", "name": "Winter", "created_at": "2026-12-23T00:00:00+00:00"}), encoding="utf-8")
os.environ["STORAGE_DIR"] = str(ORDINARY)
os.environ["INSTANCE_DIR"] = str(ROOT / "instance")

from app.core import paths  # noqa: E402

paths.init(ORDINARY)

from app.core import write_gate  # noqa: E402
from app.core.write_gate import GateBusy, exclusive, try_writing, writing  # noqa: E402
from app.core.write_gate_middleware import (GATED_PREFIXES, NO_BUILD_ROUTES, SLOW_ROUTES, WriteGateMiddleware, is_gated,  # noqa: E402
                                            is_slow)

FAILED = []


def check(what: str, ok: bool, said: object = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {what}" + ("" if ok else f" — {said}"))
    if not ok:
        FAILED.append(what)


def run(target, *, context=None) -> threading.Thread:
    thread = threading.Thread(target=context.run, args=(target,)) if context else threading.Thread(target=target)
    thread.daemon = True
    thread.start()
    return thread


class Holder:
    """Holds the gate in its own thread, for a time or until released."""

    def __init__(self, seconds: float = 60.0):
        self.held, self.release, self.left_at = threading.Event(), threading.Event(), 0.0

        def hold() -> None:
            with exclusive():
                self.held.set()
                self.release.wait(seconds)
                self.left_at = time.monotonic()
        self.thread = run(hold)
        assert self.held.wait(5)

    def done(self) -> None:
        self.release.set()
        self.thread.join(5)


def section_ordinary() -> None:
    print("A) an ordinary world")
    paths.init(ORDINARY)
    holder = Holder(1.0)
    start = time.monotonic()
    with writing():
        waited = time.monotonic() - start
    check("writing() does not wait", waited < 0.3, waited)
    with try_writing() as free:
        check("try_writing() says yes", free is True, free)

    async def ask() -> float:
        started = time.monotonic()
        async with client(application()) as http:
            answer = await http.post("/world/x")
        assert answer.status_code == 200
        return time.monotonic() - started
    waited = asyncio.run(ask())
    check("a gated request does not wait", waited < 0.3 and not holder.left_at, waited)
    holder.done()


def section_waits() -> None:
    print("B) a writer waits for the holder")
    holder = Holder(0.6)
    time.sleep(0.1)
    with try_writing() as free:
        check("try_writing() says no while it is held", free is False, free)
    start = time.monotonic()
    with writing():
        entered = time.monotonic()
    check("it entered after the holder left", holder.left_at and entered >= holder.left_at, (entered, holder.left_at))
    check("it waited about 0.5 s", 0.3 < entered - start < 0.9, entered - start)
    with try_writing() as free:
        check("try_writing() says yes afterwards", free is True, free)


def section_nested() -> None:
    print("C) nested writes while a sync waits")
    order = []
    inside, leave = threading.Event(), threading.Event()

    def sync() -> None:
        with exclusive(5.0):
            order.append("sync")
    with writing():
        syncing = run(sync)
        wait_until_closed()
        start = time.monotonic()
        with writing():
            order.append("nested")

        def child() -> None:
            with writing():
                order.append("child")
                inside.set()
                leave.wait(5)
        copied = run(child, context=contextvars.copy_context())
        check("neither the nested write nor the thread waited", inside.wait(1) and time.monotonic() - start < 0.5, order)
    time.sleep(0.2)
    check("the sync still waits for the thread", order == ["nested", "child"], order)
    leave.set()
    copied.join(5)
    syncing.join(5)
    check("then the sync entered", order == ["nested", "child", "sync"], order)


def section_busy() -> None:
    print("D) a write of 20 s")
    end, running = threading.Event(), threading.Event()
    second = {}

    def long_write() -> None:
        with writing():
            running.set()
            end.wait(20)
    writer = run(long_write)
    running.wait(5)

    def late() -> None:
        wait_until_closed()
        with writing():
            second["at"] = time.monotonic()
    late_writer = run(late)
    start = time.monotonic()
    raised = False
    try:
        with exclusive():
            pass
    except GateBusy:
        raised = True
    gave_up = time.monotonic()
    check("exclusive() raised GateBusy at 15 s", raised and 14.9 <= gave_up - start <= 16, (raised, gave_up - start))
    late_writer.join(2)
    check("a waiting writer went on at once", 14.9 <= second.get("at", 0) - start and second["at"] - gave_up < 0.5, second)
    check("while the long write still ran", writer.is_alive())
    end.set()
    writer.join(5)
    with exclusive(1.0):
        pass
    check("the next sync gets the gate", True)


def section_outlived() -> None:
    print("E) work that outlives its write")
    with writing():
        context = contextvars.copy_context()
    holder = Holder(0.5)
    entered = {}

    def late() -> None:
        with writing():
            entered["at"] = time.monotonic()
    run(late, context=context).join(5)
    check("it waited for the holder", holder.left_at and entered["at"] >= holder.left_at, entered)


def section_misuse() -> None:
    print("F) exclusive() and writing() in one context")
    start = time.monotonic()
    raised = False
    try:
        with writing(), exclusive():
            pass
    except RuntimeError as e:
        raised = not isinstance(e, GateBusy)
    check("exclusive() inside writing() is an error at once", raised and time.monotonic() - start < 0.5)
    with exclusive(1.0), writing():
        pass
    check("the holder may write", True)
    with exclusive(1.0):
        pass
    check("nobody is left inside", True)


# --- HTTP --------------------------------------------------------------------------------------------------------------

def application():
    from starlette.applications import Starlette
    from starlette.middleware.cors import CORSMiddleware
    from starlette.responses import JSONResponse, StreamingResponse
    from starlette.routing import Route

    async def answer(request):
        return JSONResponse({"ok": True})

    def slow(request):                      # a plain def: runs in the thread pool, like most routes
        STARTED.set()
        wait_until_closed()
        with writing():
            return JSONResponse({"wrote": True})

    async def stream(request):
        async def parts():
            yield b"first"
            await asyncio.sleep(0.8)
            yield b"last"
        return StreamingResponse(parts(), media_type="text/event-stream")

    async def broken(request):
        raise ValueError("broken")

    def renders(request):
        STARTED.set()
        SYNCED.wait(5)
        with writing():
            WROTE["at"] = time.monotonic()
        return JSONResponse({"wrote": True})

    app = Starlette(routes=[Route("/world/x", answer, methods=["GET", "POST"]), Route("/world/slow", slow, methods=["POST"]),
                            Route("/world/stream", stream, methods=["POST"]), Route("/world/broken", broken, methods=["POST"]),
                            Route("/world/props/mount-classify", renders, methods=["POST"]),
                            Route("/world/compose-preview", answer, methods=["POST"]),
                            Route("/admin/variant/sync", answer, methods=["POST"])])
    app.add_middleware(WriteGateMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=["http://client.test"], allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])
    return app


STARTED, SYNCED = threading.Event(), threading.Event()
WROTE = {}


def client(app):
    import httpx
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://server.test",
                             headers={"origin": "http://client.test"}, timeout=30)


def try_exclusive(seconds: float) -> bool:
    try:
        with exclusive(seconds):
            return True
    except GateBusy:
        return False


async def http_waits() -> None:
    async with client(application()) as http:
        holder = Holder(0.6)
        post = asyncio.create_task(http.post("/world/x"))
        await asyncio.sleep(0.1)
        got = await http.get("/world/x")
        exempt = await http.post("/admin/variant/sync")
        check("a GET and the sync's own route answer while the POST waits",
              got.status_code == exempt.status_code == 200 and not holder.left_at and not post.done())
        answer = await post
        check("the POST is answered after the holder left", answer.status_code == 200 and holder.left_at > 0)

        holder = Holder(16.5)
        start = time.monotonic()
        answer, german = await asyncio.gather(http.post("/world/x"), http.post("/world/x", headers={"Accept-Language": "de"}))
        waited = time.monotonic() - start
        check("409 after 15 s", answer.status_code == 409 and 14.9 <= waited <= 16, (answer.status_code, waited))
        check("with the detail", answer.json() == {"detail": "The world is being synchronised. Try again."}, answer.text)
        check("in the language of the page", german.json() == {"detail": "Die Welt wird gerade abgeglichen. Bitte noch einmal versuchen."}, german.text)
        check("and the CORS header", answer.headers.get("access-control-allow-origin") == "http://client.test", answer.headers)
        await asyncio.to_thread(holder.done)

        STARTED.clear()
        post = asyncio.create_task(http.post("/world/slow"))
        await asyncio.to_thread(STARTED.wait, 5)
        entered = await asyncio.to_thread(try_exclusive, 5.0)
        answer = await post
        check("the handler writes although a sync waits for it", entered and answer.json() == {"wrote": True}, answer.text)

        answer = await http.post("/world/broken")
        check("a handler that raised let go", answer.status_code == 500 and await asyncio.to_thread(try_exclusive, 0.3))

        STARTED.clear()
        holder = Holder(0.6)
        post = asyncio.create_task(http.post("/world/props/mount-classify"))
        preview = await http.post("/world/compose-preview")
        check("a preview answers while the gate is held", preview.status_code == 200 and not holder.left_at)
        await asyncio.sleep(0.2)
        check("a slow request waits at the entry", not STARTED.is_set())
        await asyncio.to_thread(STARTED.wait, 5)
        try:
            holder = await asyncio.to_thread(Holder, 0.5)
        except AssertionError:
            holder = None
        SYNCED.set()
        answer = await post
        check("it is not inside while it runs", holder is not None)
        check("its write waits for the sync", holder is not None and holder.left_at and WROTE["at"] >= holder.left_at
              and answer.json() == {"wrote": True}, WROTE)


async def http_running_and_streaming() -> None:
    async def running(scope, receive, send):
        await asyncio.sleep(1.0)
    scope = {"type": "http", "method": "POST", "path": "/world/x", "headers": []}

    def body_then_silence():
        messages = [{"type": "http.request", "body": b"", "more_body": False}]

        async def receive():
            if not messages:
                await asyncio.sleep(30)
            return messages.pop()
        return receive
    request = asyncio.create_task(WriteGateMiddleware(running)(scope, body_then_silence(), None))
    await asyncio.sleep(0.1)
    check("a running request is a holder", not await asyncio.to_thread(try_exclusive, 0.3))
    await request

    seen, begun = [], asyncio.Event()

    async def send(message):
        seen.append(message)
        if message.get("body") == b"first":
            begun.set()
    request = asyncio.create_task(
        application()({**scope, "path": "/world/stream", "query_string": b""}, body_then_silence(), send))
    await asyncio.wait_for(begun.wait(), 5)
    entered = await asyncio.to_thread(try_exclusive, 0.5)
    check("a stream that has started is none", entered and not request.done(), (entered, request.done()))
    await request


async def http_slow_body() -> None:
    for path, kind, inside in (("/play/drop", b"application/json", False), ("/play/drop", b"multipart/form-data", False),
                               ("/inventory/characters/demo/equip", b"multipart/x", False),
                               ("/world/x", b"application/json", False), ("/world/x", b"multipart/form-data", False),
                               ("/world/props/import", b"application/json", False),
                               ("/world/props/import", b"multipart/form-data", True)):
        got, rest = [], asyncio.Event()

        async def app(scope, receive, send):
            more = True
            while more:
                message = await receive()
                got.append(message["body"])
                more = message["more_body"]
        parts = [b"one", b"two"]

        async def receive():
            if len(parts) == 1:
                await rest.wait()
            return {"type": "http.request", "body": parts.pop(0), "more_body": bool(parts)}

        async def send(_):
            pass
        scope = {"type": "http", "method": "POST", "path": path, "headers": [(b"content-type", kind)]}
        request = asyncio.create_task(WriteGateMiddleware(app)(scope, receive, send))
        await asyncio.sleep(0.1)
        free = await asyncio.to_thread(try_exclusive, 0.3)
        rest.set()
        await asyncio.wait_for(request, 5)
        check(f"half a body, {path} as {kind.decode()}: {'inside' if inside else 'not inside yet'}",
              (free, got) == (not inside, [b"one", b"two"]), (free, got))


async def http_big_body() -> None:
    from unittest.mock import patch
    from app.core import upload_limits
    for what, length, parts, kind, status, taken in (
            ("declared 11 bytes", b"11", [b"x" * 11], b"application/json", 413, 0),
            ("11 bytes without a length", None, [b"x" * 6, b"x" * 5, b"x"], b"application/json", 413, 2),
            ("10 bytes", b"10", [b"x" * 10], b"application/json", 200, 1),
            ("a multipart upload of 11 bytes, which its handler judges", b"11", [b"x" * 11], b"multipart/form-data", 200, 1)):
        sent, left = [], list(parts)

        async def app(scope, receive, send):
            while (await receive())["more_body"]:
                pass
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"0")]})

        async def receive():
            return {"type": "http.request", "body": left.pop(0), "more_body": bool(left)}

        async def send(message):
            sent.append(message)
        headers = [(b"content-type", kind)] + ([(b"content-length", length)] if length else [])
        with patch.object(upload_limits, "max_upload_bytes", lambda: 10):
            await WriteGateMiddleware(app)({"type": "http", "method": "POST", "path": "/world/props/import",
                                            "headers": headers}, receive, send)
        check(f"limit 10, {what}: {status}", (sent[0]["status"], len(parts) - len(left)) == (status, taken),
              (sent, len(parts) - len(left)))


def section_http() -> None:
    print("G) HTTP")
    asyncio.run(http_slow_body())
    asyncio.run(http_big_body())
    asyncio.run(http_waits())
    asyncio.run(http_running_and_streaming())


def section_server() -> None:
    print("G) the server's order")
    paths.init(ORDINARY)
    from app.server import app
    check("the gate is the innermost middleware", app.user_middleware[-1].cls is WriteGateMiddleware, app.user_middleware)
    paths.init(VARIANT)


def section_prefixes() -> None:
    print("H) prefixes")
    wanted = {"/world", "/inventory", "/rules", "/quests", "/poses", "/assets", "/admin/prompt-filters", "/admin/templates",
              "/admin/settings", "/admin/world-settings", "/admin/world-setup", "/admin/stat-rules",
              "/admin/image-postprocess", "/api/content", "/world-dev", "/play/drop", "/play/pickup", "/play/room-item"}
    check("the list", set(GATED_PREFIXES) == wanted, set(GATED_PREFIXES) ^ wanted)
    for method, path, gated in (
            ("POST", "/world/locations", True), ("PATCH", "/world-dev/free/r1", True), ("PUT", "/admin/settings/save", True),
            ("DELETE", "/play/room-item/take", True), ("POST", "/play/drop", True), ("GET", "/world/locations", False),
            ("HEAD", "/world/locations", False), ("OPTIONS", "/world/locations", False), ("POST", "/worldly", False),
            ("POST", "/admin/variant/sync", False), ("POST", "/admin/variant", False), ("POST", "/play/say", False),
            ("POST", "/characters/create", False), ("POST", "/chat/x", False)):
        check(f"{method} {path}: {'gated' if gated else 'free'}", is_gated(method, path) is gated)
    for method, path, gated, slow in (
            ("POST", "/world/locations/l1/background", True, True), ("PUT", "/world/locations/l1/background", True, False),
            ("POST", "/world/locations/l1/gallery/a.png/time-variant", True, True),
            ("POST", "/world/locations/l1/gallery/a.png/room", True, False),
            ("DELETE", "/world/props/p1/variants/0", True, True), ("DELETE", "/world/props/p1", True, False),
            ("DELETE", "/world/props/p1/variants/0/source", True, False),
            ("POST", "/world/locations/l1/hull/propose", False, False), ("POST", "/world/locations/l1/hull", True, False),
            ("POST", "/assets/animation-clips/free/female/walk.fbx/orient", False, False),
            ("POST", "/quests/import/suggest", False, False), ("POST", "/quests/import", True, True)):
        check(f"{method} {path}: {'slow' if slow else 'gated' if gated else 'free'}",
              (is_gated(method, path), is_slow(method, path)) == (gated, slow))
    listed = [*SLOW_ROUTES, *NO_BUILD_ROUTES]
    outside = [path for _, path in listed if not any(path.startswith(prefix + "/") for prefix in GATED_PREFIXES)]
    check("each listed route is below a gated prefix", not outside, outside)


# --- the publishers ----------------------------------------------------------------------------------------------------

#: file -> function -> the calls in it that write the build.
PUBLISHERS = {
    "app/core/props.py": {
        "_publish_generated_mesh": ("write_bytes", "write_model_sidecar", "select"),
        "save_sign": ("_publish_built_tiers", "_write_sidecar"),
        "save_house_models": ("_publish_built_tiers",),
        "save_building": ("_publish_built_tiers", "_write_sidecar"),
        "_publish_built_tiers": ("write_bytes", "select", "delete"),
        "_publish_shrunk": ("write_bytes", "write_model_sidecar", "select"),
        "_land_low": ("write_bytes", "write_model_sidecar", "_select_low_if_current"),
        "_land_areas_result": ("_land_split", "set_file_areas", "_write_sidecar"),
        "_landing_run_failed": ("set_file_areas",),
        "_reconcile_areas": ("set_file_areas", "_write_sidecar"),
        "_autofill_slots": ("_write_sidecar",),
        "_land_bbox_result": ("_write_sidecar",),
        "_land_generated_metadata": ("_write_sidecar",),
        "_ensure_bbox": ("_write_sidecar",),
        "read_sidecar": ("_write_sidecar",),
        "save_source_image": ("_write_sidecar",),
        "create_prop": ("_write_sidecar",),
        "select_model": ("select",),
        "delete_model": ("delete",),
    },
    "app/core/building_props.py": {"_publish": ("save_building",), "build_full": ("_publish",)},
    "app/core/house_props.py": {"build_house_variant": ("save_house_models", "set_variant_dims")},
    "app/core/location_model3d.py": {
        "_publish_mesh": ("write_bytes", "write_sidecar", "select_model", "_store_lod_stages"),
        "_publish_shrunk": ("write_bytes", "write_sidecar", "select_model"),
        "_land_low": ("write_bytes", "write_sidecar", "select_model"),
        "save_hull_model": ("write_bytes", "write_sidecar", "select_model", "prune_hull_models"),
    },
    "app/core/door_models.py": {"_publish": ("write_bytes", "replace"), "sweep_cache": ("remove_owned_dir",)},
    "app/core/item_mesh.py": {
        "_generate_worker": ("atomic_replace", "_write_meta"),
        "_reduce_worker": ("atomic_replace", "_write_meta"),
        "start_generate": ("_write_meta",), "start_reduce": ("_write_meta",),
        "_record_auto_failure": ("_write_meta",), "recover_interrupted": ("_write_meta",),
        "_mark_image_step": ("_write_meta",),
    },
    "app/core/item_images.py": {"store_item_image": ("replace_item_image", "set_item_image_meta")},
    "app/core/motion_props.py": {"_land": ("_keep_picture", "store")},
    "app/core/model_store.py": {"_update_selection": ("_write_all",), "delete": ("unlink",)},
    "app/core/model_surface.py": {"bake_surface_result": ("replace",)},
    "app/core/model_water.py": {"detect_water": ("_write",)},
    "app/blender/refine.py": {"apply_script": ("copy2", "replace")},
    "app/core/location_gallery.py": {
        "generate_gallery_image_core": (
            "write_bytes", "save_gallery_prompt", "toggle_background_image", "set_gallery_image_room",
            "set_gallery_image_meta", "set_gallery_image_type"),
        "generate_location_background": ("write_bytes", "toggle_background_image", "set_gallery_image_meta"),
        "generate_time_variant_core": (
            "write_bytes", "save_gallery_prompt", "toggle_background_image", "set_gallery_image_type",
            "set_gallery_image_room", "set_gallery_image_meta"),
    },
    "app/routes/content_packs.py": {"install_pack": ("_install_downloaded",), "install_pack_url": ("_install_downloaded",)},
    "app/core/quest_packs.py": {"import_pack": ("create_template", "_import_story", "_install_props", "update_template")},
    "app/core/room_furnish.py": {"accept": ("_create_built_props", "append_room_props", "_apply_surfaces")},
    "app/core/quest_effects.py": {"pass_once": (
        "_step_setup", "_step_payout", "_step_cleanup_row", "_untag_permanent_props", "_drop_generated_templates")},
    "app/core/footwear_source.py": {
        "_write_bytes": ("replace",), "_move": ("replace",), "_copy": ("copyfile",), "_write_record": ("write_record",),
        "_set_step": ("_write_record",), "_drop_from": ("unlink", "_write_record"), "undo_accept_step": ("unlink",),
        "remove": ("rmtree", "unlink"),
    },
    "app/core/accessory_pendant.py": {
        "_write": ("replace",), "_run": ("unlink", "drop_other_pendants"), "drop_other_pendants": ("rmtree",)},
    "app/core/world_dev_media.py": {"remove_artefacts": ("_decide",)},
    "app/skills/outfit_creation_skill.py": {None: ("add_item",)},
    "app/skills/describe_room_skill.py": {
        "_generate": ("write_bytes", "save_gallery_prompt", "toggle_background_image", "set_gallery_image_room",
                      "clear_room_prompt_changed", "set_gallery_image_meta"),
        "_execute_inner": ("update_room_description", "add_room")},
}
#: What takes minutes; a sync would wait for it.
SLOW = {"generate_mesh", "generate_mesh_variant", "run_routed", "build_static_lod", "decimate_to", "_reduce_to_target", "_download",
        "_download_catalog_pack",
        "shrink_texture", "run_on_backend_channel", "fetch_mesh_job", "postprocess_outfit_image", "llm_call"}
GATES = {"writing", "writing_async", "try_writing"}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def called(node: ast.AST) -> str:
    function = node.func if isinstance(node, ast.Call) else node
    return function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")


def calls_of(tree: ast.Module):
    """(enclosing function, name of the call, inside the gate?) of every call; a nested function starts outside."""
    def walk(node, function, gated):
        if isinstance(node, FUNCTIONS):
            function = node.name
            gated = any(called(d) in GATES | {"_author_write"} for d in node.decorator_list)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                yield from walk(item, function, gated)
            gated = gated or any(isinstance(i.context_expr, ast.Call) and called(i.context_expr) in GATES for i in node.items)
            for child in node.body:
                yield from walk(child, function, gated)
            return
        if isinstance(node, ast.Call):
            yield function, called(node), gated
        for child in ast.iter_child_nodes(node):
            yield from walk(child, function, gated)
    yield from walk(tree, "", False)


def section_publishers() -> None:
    print("I) the publishers")
    for file, functions in PUBLISHERS.items():
        found = list(calls_of(ast.parse((REPO / file).read_text(encoding="utf-8"))))
        for function, names in functions.items():
            for name in names:
                sites = [gated for where, call, gated in found if call == name and function in (where, None)]
                check(f"{file} {function or 'anywhere'}: {name}()", bool(sites) and all(sites), sites)
        slow = sorted({f"{where}: {call}" for where, call, gated in found if gated and call in SLOW})
        check(f"{file}: nothing slow inside the gate", not slow, slow)
    tree = ast.parse((REPO / "app/core/props.py").read_text(encoding="utf-8"))
    author = next(n for n in tree.body if isinstance(n, FUNCTIONS) and n.name == "_author_write")
    taken = [[called(i.context_expr) for i in n.items] for n in ast.walk(author) if isinstance(n, ast.With)]
    check("props._author_write: the gate, then the mutex", taken == [["writing", "_author_mutex"]], taken)
    kinds = {n.name: [called(d) for d in n.decorator_list] for n in tree.body if isinstance(n, FUNCTIONS)}
    gated = {name for name, kind in kinds.items() if {"_author_write", "writing"} & set(kind)}
    late = sorted(f"{where}: {call}" for where, call, _ in calls_of(tree)
                  if "_author_transaction" in kinds.get(where, ()) and call in gated)
    check("no function of props waits at the gate with only the mutex in hand", not late, late)


def section_gallery() -> None:
    print("J) a real publisher")
    from app.core.model_store import ModelGallery
    folder = VARIANT / "props" / "bench"
    folder.mkdir(parents=True)
    (folder / "model_1.glb").write_bytes(b"glb")
    holder = Holder(0.5)
    ModelGallery(folder, "model").select("model_1.glb")
    check("select() waited for the holder", holder.left_at and time.monotonic() >= holder.left_at)
    check("and wrote", json.loads((folder / "selection.json").read_text(encoding="utf-8")) == {"model": {"full": "model_1.glb"}})


class Sync:
    """Takes the gate at once and changes something once the publisher has had 0.3 s to come and wait."""

    def __init__(self, change):
        held = threading.Event()

        def hold() -> None:
            with exclusive():
                held.set()
                time.sleep(0.3)
                change()
        self.thread = run(hold)
        assert held.wait(5)


def section_survives() -> None:
    from unittest.mock import patch
    print("K) what a sync brought survives a publisher that started before")
    value = {"v": 1}
    changed = write_gate.watch(lambda: value["v"])
    value["v"] = 2
    check("watch(): no sync, the later writer wins", not changed())
    value["v"] = 1
    with exclusive(1.0):
        pass
    check("watch(): a sync that left it alone", not changed())
    value["v"] = 2
    check("watch(): a sync, and it differs", changed())
    with exclusive(1.0):
        changed, same = (write_gate.watch(lambda: value["v"]) for _ in range(2))
        value["v"] = 3
    check("watch() during a sync that then changes it", changed())
    value["v"] = 2
    check("watch() during a sync that leaves it alone", not same())

    from app.core import db, item_mesh
    db.init_schema()
    folder = VARIANT / "items" / "item_1"
    folder.mkdir(parents=True)
    glb, meta = folder / "model.glb", folder / "model.json"
    monitored = {"id": "item_1", "name": "Lamp"}

    def reset(**record) -> None:
        glb.write_bytes(b"old mesh")
        meta.write_text(json.dumps(record), encoding="utf-8")

    def bring() -> None:
        glb.write_bytes(b"new mesh")
        meta.write_text(json.dumps({"status": "done", "bbox": 7}), encoding="utf-8")

    def stored() -> tuple:
        return (glb.read_bytes() if glb.is_file() else b"", json.loads(meta.read_text(encoding="utf-8")))
    brought = (b"new mesh", {"status": "done", "bbox": 7})
    fails = {"now": False}

    def reduce(source, faces, tris, out):
        Sync(bring)
        if fails["now"]:
            raise RuntimeError("Blender failed")
        (out / "low.glb").write_bytes(b"low")
        return out / "low.glb", 10, 1

    class Service:
        def generate_mesh(self, output_path="", **_):
            Sync(bring)
            Path(output_path).write_bytes(b"made")
            return {"ok": True, "path": output_path}
    picture = ROOT / "lamp.png"
    picture.write_bytes(b"png")
    with (patch.object(item_mesh, "get_item", lambda _: monitored), patch.object(item_mesh, "_reduce_to_target", reduce),
          patch.object(item_mesh, "mesh_paths", lambda _: (glb, meta)),
          patch.object(item_mesh, "_has_embedded_images", lambda _: False),
          patch.object(item_mesh, "_read_texture_size", lambda _: None),
          patch.object(item_mesh, "_compute_bbox", lambda _: [1, 1, 1])):
        with patch.object(item_mesh, "triangle_count", lambda _: 99999):
            reset(status="running")
            item_mesh._reduce_worker("item_1", 100)
            check("item_mesh._reduce_worker", stored() == brought, stored())
            fails["now"] = True
            reset(status="running")
            item_mesh._reduce_worker("item_1", 100)
            check("item_mesh._reduce_worker: its failure", stored() == brought, stored())
        with patch.object(item_mesh, "triangle_count", lambda _: 5), \
                patch("app.imagegen.service.get_image_service", Service):
            reset(status="running")
            item_mesh._generate_worker("item_1", str(picture))
            check("item_mesh._generate_worker", stored() == brought, stored())
        glb.unlink()
        meta.write_text(json.dumps({"status": "none"}), encoding="utf-8")
        Sync(bring)
        item_mesh._record_auto_failure("item_1", "no backend")
        check("item_mesh._record_auto_failure", stored() == brought, stored())
        reset(status="running", started_at="x")
        with patch("app.models.inventory.list_items", lambda: [monitored]):
            Sync(bring)
            item_mesh.recover_interrupted()
        check("item_mesh.recover_interrupted", stored() == brought, stored())

    from app.blender import refine, runner
    model = ROOT / "bench.glb"
    model.write_bytes(b"old model, large")

    def script(name, out_dir=None, **_):
        Sync(lambda: model.write_bytes(b"new model of the sync"))
        (Path(out_dir) / "model.glb").write_bytes(b"small")
        return {"ok": True, "outcome": "ok", "data": {}, "outputs": {"model": str(Path(out_dir) / "model.glb")}}
    with patch.object(runner, "run", script), \
            patch("app.core.model_validate.rig_frames_preserved", lambda *a, **k: {"ok": True}):
        out = refine.apply_script(model, "retexture", {})
    check("refine.apply_script", model.read_bytes() == b"new model of the sync" and out["applied"] is False
          and out["outcome"] == "interrupted" and not refine.raw_backup_path(model).exists(), out)

    from app.core import model_surface
    lattice = model_surface.surface_path(model)

    def bring_model() -> None:
        model.write_bytes(b"another model of the sync")
        lattice.write_text('{"of": "the sync"}', encoding="utf-8")

    def grid(name, **_):
        Sync(bring_model)
        return {"ok": True, "outcome": "ok", "data": {**dict.fromkeys(model_surface.PAYLOAD_KEYS, 1), "step_world": 1}}
    with patch.object(runner, "run", grid), patch.object(runner, "is_available", lambda: True), \
            patch.object(runner, "version", lambda: "5"):
        said = model_surface.bake_surface_result(model, {})
    check("model_surface.bake_surface_result", said == (None, "busy") and "the sync" in lattice.read_text(encoding="utf-8"), said)

    from app.core import item_images
    image = {"id": "item_1", "image": "old.png"}
    replaced = []
    with (patch.object(item_images, "get_item", lambda _: image),
          patch.object(item_images, "get_item_image_path", lambda _: None),
          patch.object(item_images, "replace_item_image", lambda _, name: replaced.append(name) or True),
          patch("app.models.character.postprocess_outfit_image", lambda p: p)):
        changed = write_gate.watch(lambda: item_images._image_now("item_1"))
        Sync(lambda: image.update(image="sync.png"))
        kept = item_images.store_item_image("item_1", b"rendered", changed=changed)
        check("item_images.store_item_image", kept == "" and not replaced and not list(folder.glob("*.png")), (kept, replaced))
        changed = write_gate.watch(lambda: item_images._image_now("item_1"))
        image["image"] = "second render.png"
        kept = item_images.store_item_image("item_1", b"rendered", changed=changed)
        check("… and without a sync the later render wins", bool(kept) and replaced == [kept], (kept, replaced))

    from app.models import world
    from app.skills.describe_room_skill import DescribeRoomSkill
    place = world.add_location("Harbour", "A quay")
    room = world.add_room(place["id"], "Office", "The old text", sync_world=False)
    skill = DescribeRoomSkill({})
    with (patch.object(skill, "_get_allowed_location_ids", lambda _: [place["id"]]),
          patch.object(skill, "_trigger_room_image", lambda *_: None)):
        Sync(lambda: world.update_room_description(place["id"], room["id"], "The text of the sync"))
        said = skill._execute_inner(json.dumps({"agent_name": "demo", "location_id": place["id"], "room": "Office",
                                                "image_prompt": "a desk"}))
    now = world.get_room_by_id(world.get_location_by_id(place["id"]), room["id"])
    check("describe_room keeps the description it was not given",
          (now["description"], now["image_prompt_day"]) == ("The text of the sync", "a desk"), (said, now))

    from app.core import props
    prop = props.create_prop(name="Bench")["id"]
    read_before = props.read_sidecar(prop)

    def measure(_):
        with exclusive(1.0):
            props._write_sidecar(prop, {**read_before, "name": "Bench of the sync"})
        return [1.0, 1.0, 1.0]
    with patch.object(props, "model_path", lambda *_, **__: model), patch.object(props, "_extract_bbox", measure):
        props._ensure_bbox(prop, dict(read_before))
    check("props._ensure_bbox", props.read_sidecar(prop)["name"] == "Bench of the sync", props.read_sidecar(prop)["name"])

    full = props.model_gallery(prop, 0).new_path(".glb")
    full.write_bytes(b"full mesh")
    props.model_gallery(prop, 0).select(full.name, "full")
    started = threading.Event()

    def reduce_static(*_):
        started.set()
        return {"ok": True, "outcome": "ok", "blob": b"low"}
    said = {}
    with patch.object(refine, "build_static_lod", reduce_static):
        with exclusive(1.0):
            worker = threading.Thread(target=lambda: said.update(props._reduce_to_low(prop, full, 0.5, 0)))
            worker.start()
            assert started.wait(5)
            full.write_bytes(b"full mesh of the sync")
        worker.join(10)
    check("props._reduce_to_low, started during the sync",
          said.get("error") == "full mesh changed during the build"
          and props.model_gallery(prop, 0).find("low", fallback=False) is None, said)

    encoding = []

    def reencode(path, **_):
        def look() -> None:
            mutex = props._author_mutex(prop)
            encoding.append((try_exclusive(0.3), mutex.acquire(blocking=False)))
            if encoding[-1][1]:
                mutex.release()
        run(look).join(5)
        backup = refine.raw_backup_path(path)
        backup.parent.mkdir(exist_ok=True)
        backup.write_bytes(path.read_bytes())
        path.write_bytes(b"re-encoded")
        return {"applied": True}

    class Meshes:
        def generate_mesh(self, output_path="", **_):
            Path(output_path).write_bytes(b"made")
            return {"ok": True, "path": output_path, "format": "glb",
                    "stages": [{"faces": 5, "format": "glb", "blob": b"delivered"}]}
    (props.prop_dir(prop) / props.SOURCE_NAME).write_bytes(b"png")
    with (patch("app.imagegen.service.get_image_service", Meshes), patch.object(refine, "retexture", reencode),
          patch.object(refine, "auto_retexture_enabled", lambda: True), patch.object(props, "_extract_bbox", lambda *_: None),
          patch.object(props, "_areas_after_landing", lambda *_, **__: None), patch.object(props, "_autofill_slots", lambda *_: None),
          patch.object(props, "bake_surfaces", lambda *_: None)):
        made = props._generate(prop, "", "", "", "", mesh_only=True)
    low = props.model_gallery(prop, 0).find("low", fallback=False)
    check("the distance mesh is re-encoded outside the gate and the mutex", encoding == [(True, True)], (made, encoding))
    check("the re-encoded one is stored, the delivered one under raw/",
          low is not None and (low.read_bytes(), refine.raw_backup_path(low).is_file()
                               and refine.raw_backup_path(low).read_bytes()) == (b"re-encoded", b"delivered"), low)
    with (patch("app.imagegen.service.get_image_service", Meshes), patch.object(refine, "auto_retexture_enabled", lambda: False),
          patch.object(props.hub_ops, "watch", lambda *_, **__: lambda: True)):
        made = props._generate(prop, "", "", "", "", mesh_only=True)
    check("a mesh dropped for a sync's is called that", (made.get("ok"), made.get("error")) == (False, "a sync brought another model meanwhile"), made)

    for file, functions in RECHECKED.items():
        found = list(calls_of(ast.parse((REPO / file).read_text(encoding="utf-8"))))
        for function, call in functions.items():
            sites = [gated for where, name, gated in found if name == call and where == function]
            check(f"{file} {function}: asks {call}() inside the gate", any(sites), sites)


#: file -> function -> the call that says whether what the work started from is still there.
RECHECKED = {
    "app/core/props.py": {"_land_low": "changed", "_publish_shrunk": "changed", "_publish_generated_mesh": "changed",
                          "_render_source": "changed", "_land_areas_result": "_area_model_token",
                          "_land_bbox_result": "_bbox_snapshot", "_landing_run_failed": "_areas_snapshot",
                          "_ensure_bbox": "read_sidecar"},
    "app/core/location_model3d.py": {"_land_low": "changed", "_publish_shrunk": "changed", "_publish_mesh": "changed"},
    "app/core/hull_model.py": {"generate_hull": "changed"},
    "app/core/house_props.py": {"build_house_variant": "changed"},
    "app/core/accessory_pendant.py": {"_run": "changed", "regate": "changed"},
    "app/core/model_water.py": {"detect_water": "_valid"},
    "app/core/motion_props.py": {"_land": "of_prop"},
    "app/core/building_props.py": {"build_full": "record"},
    "app/core/room_furnish.py": {"accept": "_get_row"},
    "app/core/location_gallery.py": {"generate_location_background": "resolve_location"},
}


def wait_until_closed() -> None:
    """Until a sync waits for the gate or holds it."""
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if write_gate._sync is not None:
            return
        time.sleep(0.01)
    raise AssertionError("no sync came")


def main() -> int:
    section_ordinary()
    paths.init(VARIANT)
    for section in (section_waits, section_nested, section_busy, section_outlived, section_misuse, section_http,
                    section_server, section_prefixes, section_publishers, section_gallery,
                    section_survives):
        section()
    print(f"\n{'FAILED: ' + str(len(FAILED)) if FAILED else 'all checks passed'}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
