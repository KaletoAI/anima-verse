#!/usr/bin/env python3
"""Smoke: the build export page of Game-Admin (routes/build_export.py) - who may call it, what it answers, how it fails.

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_build_export_routes.py

The real router behind the real auth gate, on a world in a temp folder, without a server. Spec:
docs/superpowers/specs/2026-12-23-world-variants-design.md § 2. The world, and by hand from it what the page has to say:

  place L1 "Wood" with the entry conditions "day" and "NOT present:demo-minor", its gallery picture 1.png (3 bytes)
  characters      demo-adult 30 -> accepted (""), demo-minor "16-17" -> "age is not a plain number", demo-none -> "no age"
  rules           2 name demo-minor, 1 names nobody -> 2 were left out
  items           "Old token" and "Quill" with ids of the quest form item_q…, and "Lamp" with an ordinary one

  a  who          GET, POST and POST play-made: anonymous 401, player 403; nothing is created by any of them
  b  no export    GET: enabled false, number null, 0 files, 0 bytes, no characters, both suspects; build_export/ does not exist.
                  A first export that failed after world.json was written: still enabled false, number null
  c  write        200 {number 1, written, 1 file, 3 bytes}; GET: enabled, 1, 1 file, 3 bytes, the three characters, and the place
                  "Wood" that lost 1 condition (the one naming the refused demo-minor); again: number 1, not written
  d  the cache    2 GETs after an export read its manifest once at most; after the next export (picture of 5 bytes) GET says 2 and 5
  e  two at once  the second POST while the first one writes: 409, the first 200; a GET in between is answered (the loop is free)
  f  suspects     marking "Lamp", an ordinary item -> {marked 0} and the export is the same; "Old token" -> 1 and only "Quill" is
                  left; again -> 0; a body without a list of texts -> 422
  g  obstacles    each with a text in detail, the export stays: open run 409 (and run_open true), a world that never holds still 503,
                  a damaged room 422 naming it, a full disk 507, another OSError 500, anything else 500
                  with lang=de each of these texts, and the one of (h), is German; what fills it (an id, an error) stays
  i  older        an export of format 2, an older version wrote it -> GET 200, older true, number null, enabled false; after a new export 5 older is false.
                  One of format 99 is not older: GET 500, as for any that cannot be read
  h  switched off world.json enabled false -> enabled false, number still there; an unreadable manifest -> GET 500 with a text
"""
import asyncio
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
WORK = Path(tempfile.mkdtemp(prefix="build-routes-"))
ROOT = WORK / "world"
ROOT.mkdir()
os.environ.update(STORAGE_DIR=str(ROOT), INSTANCE_DIR=str(WORK / "instance"), ANIMATION_CLIPS_DIR=str(WORK / "clips"))
from app.core import paths  # noqa: E402
paths.init(ROOT)
paths.init_instance(WORK / "instance")

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402

URL = "/admin/build-export"
FAILURES = []


def check(label, actual, expected=True):
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n         got      {actual!r}\n         expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def quiet(name):
    """The obstacles of this smoke are logged on purpose; the output stays readable."""
    logger = logging.getLogger(name)
    logger.addHandler(logging.NullHandler())
    logger.propagate = False


def picture(text):
    target = ROOT / "world_gallery/L1/1.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def seed():
    from app.core.db import transaction
    from app.models import character, inventory, world
    with transaction() as conn:
        for rid, meta in (("r1", {}), ("r2", {"character": "demo-minor"}), ("r3", {"condition": "present:demo-minor"})):
            conn.execute("INSERT INTO rules (id, text, meta) VALUES (?, 'a rule', ?)", (rid, json.dumps(meta)))
    assert world.upsert_location({"id": "L1", "name": "Wood", "accessible_when": ["day", "NOT present:demo-minor"],
                                  "rooms": [{"id": "hall", "name": "Hall"}]}, sync_world=False)
    picture("one")
    for name, age in (("demo-adult", "30"), ("demo-minor", "16-17"), ("demo-none", "")):
        assert character.save_character_profile(name, {"name": name, "template": "human-default", "age": age}, create_new=True)
    inventory.add_item("Old token", item_id="item_q_0123456789ab")
    inventory.add_item("Quill", item_id="item_quill")
    inventory.add_item("Lamp", item_id="item_lamp")


async def run():
    from app.core import auth_dependency as auth, build_export, db, sessions, users, world_dev_runs
    from app.routes import build_export as route
    export = ROOT / "build_export"
    for name in ("build_export", "variant_age", route.logger.name):
        quiet(name)
    app = FastAPI()
    app.include_router(route.router)
    app.middleware("http")(auth.auth_gate_middleware)
    app.middleware("http")(auth.user_context_middleware)
    admin_id = users.create_user("demo", "test-password", role=users.ROLE_ADMIN)
    player_id = users.create_user("demo-player", "test-password")

    def client(user_id=None):
        # the way the server answers: an exception nobody caught is a bare 500, not a crash of this smoke
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://f")
        if user_id:
            c.cookies.set(sessions.SESSION_COOKIE_NAME, sessions.create_session(user_id))
        return c

    async with client() as anonymous, client(player_id) as player, client(admin_id) as admin:
        async def state():
            return (await admin.get(URL)).json()

        async def refused(c):
            return [(await c.get(URL)).status_code, (await c.post(URL)).status_code,
                    (await c.post(URL + "/play-made", json={"ids": ["item_quill"]})).status_code]

        print("a) Who may")
        check("anonymous", await refused(anonymous), [401] * 3)
        check("player", await refused(player), [403] * 3)
        check("nothing was created", export.exists(), False)

        print("b) No export yet")
        old, quill = {"id": "item_q_0123456789ab", "name": "Old token"}, {"id": "item_quill", "name": "Quill"}
        nothing = {"enabled": False, "number": None, "created_at": "", "files": 0, "bytes": 0, "characters": [],
                   "dropped_conditions": [], "dropped_rules": 0, "older": False, "suspects": [old, quill], "run_open": False}
        check("state", await state(), nothing)
        check("reading creates nothing", export.exists(), False)
        write_json = build_export.write_json

        def failing(error):
            def write(path, value):
                if path.name == "manifest.json":
                    raise error
                write_json(path, value)
            return write

        async def post_failing(error, lang="en"):
            build_export.write_json = failing(error)
            try:
                answer = await admin.post(URL, params={"lang": lang})
            finally:
                build_export.write_json = write_json
            return answer.status_code, answer.json().get("detail")

        check("a first export that failed", ((await post_failing(OSError(28, "No space left on device")))[0],
                                             (export / "world.json").exists(), await state()), (507, True, nothing))

        print("c) Write")
        answer = await admin.post(URL)
        body = answer.json()
        check("written", (answer.status_code, body.get("number"), body.get("written"), body.get("files"), body.get("bytes")),
              (200, 1, True, 1, 3))
        now = await state()
        check("created_at is a time", now.pop("created_at", "")[:2], "20")
        check("state", now, {
            "enabled": True, "number": 1, "files": 1, "bytes": 3, "run_open": False, "older": False, "suspects": [old, quill],
            "characters": [{"name": "demo-adult", "refusal": ""}, {"name": "demo-minor", "refusal": "age is not a plain number"},
                           {"name": "demo-none", "refusal": "no age"}],
            "dropped_conditions": [{"id": "L1", "name": "Wood", "conditions": 1}], "dropped_rules": 2})
        body = (await admin.post(URL)).json()
        check("the same again", (body.get("number"), body.get("written")), (1, False))

        print("d) The manifest is read once")
        read_current, reads = build_export.read_current, []
        build_export.read_current = lambda folder: reads.append(folder) or read_current(folder)
        await state()
        await state()
        check("at most one read", len(reads) <= 1)
        picture("three")
        check("the next export", (await admin.post(URL)).json().get("number"), 2)
        reads.clear()
        now = [await state(), await state()]
        check("the page follows", [(s["number"], s["bytes"]) for s in now], [(2, 5)] * 2)
        check("one read", len(reads), 1)
        build_export.read_current = read_current

        print("e) Two at once")
        collect_round, inside, go_on = build_export.collect_round, threading.Event(), threading.Event()

        def waiting(root, hashes):
            inside.set()
            assert go_on.wait(20)
            return collect_round(root, hashes)

        build_export.collect_round = waiting
        first = asyncio.create_task(admin.post(URL))
        try:
            while not inside.is_set():
                await asyncio.sleep(0.01)
            second = await admin.post(URL)
            between = await admin.get(URL)
        finally:
            go_on.set()
            build_export.collect_round = collect_round
        check("the second", (second.status_code, second.json()), (409, {"detail": "A build export is already being written."}))
        check("a GET in between", between.status_code, 200)
        check("the first", (await first).status_code, 200)

        print("f) Suspects")

        async def mark(body):
            answer = await admin.post(URL + "/play-made", json=body)
            return answer.status_code, answer.json() if answer.status_code == 200 else None

        check("an ordinary item", (await mark({"ids": ["item_lamp"]}), (await admin.post(URL)).json().get("written")), ((200, {"marked": 0}), False))
        check("marked", await mark({"ids": [old["id"]]}), (200, {"marked": 1}))
        check("one is left", (await state())["suspects"], [quill])
        check("again", await mark({"ids": [old["id"]]}), (200, {"marked": 0}))
        check("no list", [await mark({}), await mark({"ids": "item_quill"}), await mark({"ids": [1]})], [(422, None)] * 3)
        check("still there", (await state())["suspects"], [quill])
        # the marked item is no longer build state
        check("the export follows", (await admin.post(URL)).json().get("number"), 3)

        print("g) What stands in the way")

        async def post():
            answer = await admin.post(URL)
            german = await admin.post(URL, params={"lang": "de"}) if answer.status_code != 200 else answer
            if answer.status_code != 200:
                translated.append((german.status_code == answer.status_code, *german.json()["detail"].split()[:2]))
            return answer.status_code, answer.json().get("detail")

        translated = []

        run_id = world_dev_runs.create_run("task", "model", "provider", admin_id, 1, 1)
        check("an open run", await post(), (409, "A World Dev run is open. Accept or discard it first."))
        check("... and the page says so", (await state())["run_open"], True)
        world_dev_runs.set_status(run_id, "accepted")
        check("... until it is closed", (await state())["run_open"], False)

        from app.core.build_state import Moved

        def restless(root, hashes):
            raise Moved("a file moved")

        build_export.collect_round = restless
        status, detail = await post()
        build_export.collect_round = collect_round
        check("never still", (status, "Try again" in str(detail)), (503, True))

        with db.transaction() as conn:
            meta = conn.execute("SELECT meta FROM rooms WHERE id='hall'").fetchone()[0]
            conn.execute("UPDATE rooms SET meta='{broken' WHERE id='hall'")
        status, detail = await post()
        check("a damaged room", (status, "'hall'" in str(detail), "Hall" in str(detail)), (422, True, True))
        with db.transaction() as conn:
            conn.execute("UPDATE rooms SET meta=? WHERE id='hall'", (meta,))

        picture("seventh")
        status, detail = await post_failing(OSError(28, "No space left on device"))
        check("a full disk", (status, "disk is full" in str(detail)), (507, True))
        status, detail = await post_failing(PermissionError(13, "Permission denied"))
        check("another file error", (status, "Permission denied" in str(detail)), (500, True))
        status, detail = await post_failing(RuntimeError("something else"))
        check("anything else", (status, "something else" in str(detail)), (500, True))
        check("... in German", translated, [(True, "Ein", "World-Dev-Lauf"), (True, "Die", "Welt"), (True, "Der", "Bau-Export")])
        check("a file error in German", [(await post_failing(e, "de"))[1] for e in (OSError(28, "No space"), RuntimeError("something else"))],
              ["Der Bau-Export konnte nicht geschrieben werden: Die Festplatte ist voll.",
               "Der Bau-Export konnte nicht geschrieben werden: something else"])
        check("the export stayed", (await state())["number"], 3)
        check("then it works", (await post(), (await state())["number"]), ((200, None), 4))

        print("h) Switched off, damaged")
        world_file = export / "world.json"
        text = world_file.read_text(encoding="utf-8")
        world_file.write_text(text.replace("true", "false"), encoding="utf-8")
        now = await state()
        check("switched off", (now["enabled"], now["number"]), (False, 4))
        world_file.write_text(text, encoding="utf-8")

        print("i) Written by an older version")

        def formatted(number):
            path = export / "exports/4/manifest.json"
            path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "format": number}), encoding="utf-8")
            os.utime(export / "current.json", ns=(number, number))     # not the file the page has read already
        formatted(99)
        check("a format nobody knows", (await admin.get(URL)).status_code, 500)
        formatted(2)
        answer = await admin.get(URL)
        check("a state of the page", (answer.status_code, *(answer.json().get(key) for key in ("older", "number", "enabled", "characters"))), (200, True, None, False, []))
        check("a new one", ((await admin.post(URL)).json().get("number"), [(await state()).get(key) for key in ("older", "number", "enabled")]), (5, [False, 5, True]))
        (export / "exports/5/manifest.json").write_text("{broken", encoding="utf-8")
        os.utime(export / "current.json", ns=(1, 1))
        answer = await admin.get(URL)
        check("a damaged export", (answer.status_code, "cannot be read" in str(answer.json().get("detail"))), (500, True))
        answer = await admin.get(URL, params={"lang": "de"})
        check("... in German", str(answer.json().get("detail")).startswith("Der aktuelle Bau-Export ist nicht lesbar: "))


def main():
    from app.core import db
    try:
        db.init_schema()
        seed()
        asyncio.run(run())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
    print(f"FAIL smoke_build_export_routes: {FAILURES}" if FAILURES else "PASS smoke_build_export_routes")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
