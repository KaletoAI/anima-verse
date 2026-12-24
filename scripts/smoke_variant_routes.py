#!/usr/bin/env python3
"""Smoke: the page of a variant and "Create variant" (app/routes/variant.py, app/core/variant_page.py) - who may, what they answer, how they fail.

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_routes.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 3 to 5 and 8. The real router behind the real auth gate, each world in a process of its
own, no server. The worlds are those of smoke_variant_sync.py: base (places P with hall and shed, Q, R; props table, lamp; item key), export 1.

THE BASE (role base): GET is {variant: false} and nothing else, preview, sync, undo, last, automatic, what is parked and hints are refused with 422. Create: a relative target, no
  name, a base inside: 422 and no export is written; an open run: 409. Then 200: 4 commands, the 4 notes in German, the folder is there with
  variant.json. The same target again: 422. So is one in static/ of the program, in the instance folder or in another world. A
  creation that hangs is stopped: 504, in minutes, and nothing is left. One stopped after the folder got its name is a success: 200, like any other. Anonymous 401, player 403 everywhere, and they create nothing.
THE VARIANT is the one just created. Its players and its admin go on (smoke_variant_sync.play), a character without an age is retired. The base gets
  export 3 (change_base; creating wrote 2 if anything had changed, else it is 1 + 1 = 2) and a ring that only an adult character of the base holds.
a) who: as above.
b) GET: the number it stands at, the newer one is waiting, automatic on, nothing to undo, the retired character "no age". The routes for the characters of the base:
   smoke_variant_acceptance_characters.py.
c) Preview: what smoke_variant_sync.py expects: new 7, deleted 2 (shed, Q); 1 conflict (the hall's name: "Hall", "Base hall", "Our hall"); only here
   2 (item coin, placement l9); the ring is held for demo-holder. Rows: by kind, by text, a page behind the end is empty, an old token is 409.
   With "take the base" for l9 it says 1 deletion more (3); it still writes nothing. l9 is called by its prop, "Lamp". A decision with a wrong mark beside
   it is named as outdated, and the numbers are those without it (3).
d) A decision with a wrong mark, 409. A sync with: the hall's name keeps the variant, l9 takes the base. Afterwards: "Our hall", no l9, no conflict, the
   hall is an own version, nothing is waiting. "last": new 7, deleted 3, changed 5: top_p, picture 1.png, the key's text, the place's name, the table's model;
   the state says the same. (The plan also names the order of the hall's props, which comes out as it was.) The old token is gone.
   Then "take the base" for the item coin, which lies in rooms: nothing is written, and the decision is named as open.
e) Undo: l9 is there again and the conflict too (B is as before), the automatic is off; a second undo 422. Automatic on again.
f) Not now: another sync 409, an open run 409 (and run_open), in German.
g) The base runs other code: GET engine_matches false with both stamps, preview and sync 422. The base is away: reachable false, 422, and GET is still 200.
h) Files that are lost: named, with the hint in German. A full disk 507, anything else 500 with a text.
i) A sync at work: GET is answered meanwhile and says running.
j) One field. The rule r1 ("be kind", "world") has a text and a category of its own here: one row under "own" with two values, and each has a mark. All of it and
   its text in one request: 422 for preview and sync, in German, and nothing is written. A wrong mark for the text: outdated, with the field. The text alone: "be kind" again, the
   category stays, and is the only value of the row then, without a mark of its own.
k) Parked objects and hints; how they are resolved is in smoke_variant_conflicts.py. Nothing is parked; of the rooms the hall alone has a floor plan (shed and cell
   are gone, no place has a boundary). A row put into the table is counted by GET.
   Two lamps l1 and l2 in rooms called the same, and an own l3 beside the base's l4: what reads the same in one list says its own id, its whole id when that is the same too, and nothing else says one.
   Setting down, deleting and dismissing: 409 in an open run and beside a sync. A
   run or a sync that begins while they wait at the gate: 409 as well, and the object is still parked. A
   room that is not there and an object that is not parked: 422, a hint that is not there: 409, one that says "not checked": 422. All in German. Deleted: counted no more.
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

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_sync as worlds  # noqa: E402

URL = "/admin/variant"
HALL = f"P/{worlds.HALL}"
SPOT = {"place": "P", "room": worlds.HALL}
HINT = {"kind": "placement", "id": f"{HALL}/l9", "what": "overlaps", "other": {"kind": "placement", "id": f"{HALL}/b1"}, "mark": "zz"}
FAILURES = []


def check(label, actual, expected=True):
    if actual != expected:
        FAILURES.append(f"{label}\n         got      {actual!r}\n         expected {expected!r}")


# --- inside a world ----------------------------------------------------------------------------------------------------

def clients():
    import httpx
    from fastapi import FastAPI
    from app.core import auth_dependency as auth, sessions, users
    from app.routes import variant as route
    for name in ("variant_route", "variant_sync", "variant_create"):        # what goes wrong here goes wrong on purpose
        logging.getLogger(name).addHandler(logging.NullHandler())
        logging.getLogger(name).propagate = False
    app = FastAPI()
    app.include_router(route.router)
    app.middleware("http")(auth.auth_gate_middleware)
    app.middleware("http")(auth.user_context_middleware)

    def client(user=None):
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://f", timeout=120)
        if user:
            c.cookies.set(sessions.SESSION_COOKIE_NAME, sessions.create_session(user))
        return c
    def user(name, **more):
        known = users.get_user_by_username(name)
        return known["id"] if known else users.create_user(name, "test-password", **more)
    return client(), client(user("demo-player")), client(user("demo", role=users.ROLE_ADMIN))


async def who_may(anonymous, player):
    async def statuses(c):
        gets = [await c.get(URL), await c.get(URL + "/last"), await c.get(URL + "/rows", params={"token": "x", "change": "new"}), await c.get(URL + "/parked"), await c.get(URL + "/characters"),
                await c.delete(URL + "/parked/1")]
        posts = [await c.post(URL + path, json=body) for path, body in (
            ("/preview", {}), ("/sync", {}), ("/undo", {}), ("/automatic", {"on": False}), ("/create", {"name": "x", "target": "/tmp/zz-never"}),
            ("/parked/1/place", SPOT), ("/hints/dismiss", HINT), *((f"/characters/demo-holder/{step}", {}) for step in ("release", "withdraw", "exclude", "include", "own", "seen")))]
        return {answer.status_code for answer in (*gets, *posts)}
    check("who: anonymous", await statuses(anonymous), {401})
    check("who: player", await statuses(player), {403})
    check("who: nothing was created", Path("/tmp/zz-never").exists(), False)


def open_run():
    from app.core.db import transaction
    with transaction() as conn:
        conn.execute("INSERT INTO world_dev_runs (id, status, created_at) VALUES ('run1', 'awaiting_review', '2026-01-01')")


def close_run():
    from app.core.db import transaction
    with transaction() as conn:
        conn.execute("DELETE FROM world_dev_runs")


async def while_waiting(send, begin, end):
    """The answer to a request that finds the gate closed; ``begin`` happens while it waits there."""
    from app.core import write_gate
    closed, waits, go_on = threading.Event(), threading.Event(), threading.Event()
    enter = write_gate._enter_now

    def hold():
        with write_gate.exclusive():
            closed.set()
            go_on.wait(30)

    def noticed():
        lease = enter()
        if lease is None:
            waits.set()
        return lease
    holder = threading.Thread(target=hold)
    holder.start()
    write_gate._enter_now = noticed
    try:
        assert await asyncio.to_thread(closed.wait, 10)
        answer = asyncio.create_task(send())
        assert await asyncio.to_thread(waits.wait, 10), "it does not wait at the gate"
        begin()
        go_on.set()
        try:
            status, said = await answer
        finally:
            end()
    finally:
        go_on.set()
        write_gate._enter_now = enter
        holder.join()
    return status, str(said.get("detail", said)).split(".")[0]


def base(root, target):
    async def go():
        anonymous, player, admin = clients()
        await who_may(anonymous, player)
        check("base: state", (await admin.get(URL)).json(), {"variant": False})
        refused = [await admin.post(URL + "/preview", json={}), await admin.post(URL + "/sync", json={}), await admin.post(URL + "/undo"), await admin.get(URL + "/last"),
                   await admin.post(URL + "/automatic", json={"on": True}), await admin.get(URL + "/parked"), await admin.post(URL + "/parked/1/place", json=SPOT),
                   await admin.delete(URL + "/parked/1"), await admin.post(URL + "/hints/dismiss", json=HINT),
                   await admin.get(URL + "/characters"), await admin.post(URL + "/characters/demo-holder/release")]
        check("base: everything else", {(a.status_code, a.json()["detail"]) for a in refused}, {(422, "This world is no variant.")})
        pointer = root / "build_export/current.json"
        os.environ["INSTANCE_DIR"] = tempfile.mkdtemp(prefix="elsewhere-", dir=root.parent)
        instance, other = Path(os.environ["INSTANCE_DIR"]), root.parent / "other"
        other.mkdir()
        (other / "world.db").write_bytes(b"")
        before = pointer.read_bytes()

        async def create(lang="en", **body):
            answer = await admin.post(URL + "/create", params={"lang": lang}, json={"name": "Winter", "target": target, "port": 8123, **body})
            return answer.status_code, answer.json()
        for label, said, body in (("a relative target", "no absolute path", {"target": "worlds/x"}), ("no name", "needs a name", {"name": " "}),
                                  ("no port", "no port", {"port": 0}), ("inside the base", "in each other", {"target": str(root / "x")}),
                                  ("in static/, which is served without a login", "program folder", {"target": str(ROOT / "static/zz-winter")}),
                                  ("too deep in worlds/", "program folder", {"target": str(ROOT / "worlds/deep/zz-winter")}),
                                  ("in the instance folder", "instance folder", {"target": str(instance / "zz-winter")}),
                                  ("in another world", "is a world already", {"target": str(other / "deep/down")})):
            status, answer = await create(**body)
            check(f"create: {label}", (status, said in answer.get("detail", "")), (422, True))
        open_run()
        check("create: an open run", (await create())[0], 409)
        close_run()
        check("create: none of them wrote an export", pointer.read_bytes(), before)
        from app.core import variant_create
        run_it = variant_create.subprocess.run

        def hangs(*args, timeout=None, **kwargs):
            Path(target + ".creating").mkdir()
            raise variant_create.subprocess.TimeoutExpired("x", timeout or 1)
        variant_create.subprocess.run = hangs
        status, answer = await create("de")
        check("create: it hangs", (status, "60 Minuten" in answer["detail"], Path(target).exists(), Path(target + ".creating").exists()), (504, True, False, False))

        def late(*args, **kwargs):
            run_it(*args, **{**kwargs, "timeout": None})
            raise variant_create.subprocess.TimeoutExpired("x", kwargs.get("timeout") or 1)
        variant_create.subprocess.run = late
        status, made = await create(target=target + "-late")
        variant_create.subprocess.run = run_it
        check("create: stopped when it was there already", (status, made.get("path"), made.get("files", 0) > 0, len(made.get("commands", ())),
              (Path(target + "-late") / "variant.json").exists()), (200, target + "-late", True, 4, True))
        status, made = await create("de")
        check("create", (status, made.get("path"), len(made.get("commands", ())), [n.split()[0] for n in made.get("notes", ())]),
              (200, target, 4, ["Die", "Der", "Ein", "Während"]))
        check("create: the command", ("--port 8123" in made["commands"][3], f"STORAGE_DIR={target}" in made["commands"][3]), (True, True))
        check("create: it is there", json.loads((Path(target) / "variant.json").read_text())["name"], "Winter")
        check("create: this world is still open", (await admin.get(URL)).json(), {"variant": False})
        check("create: the same again", (await create())[0], 422)
    asyncio.run(go())
    return FAILURES


def held(root):
    from app.models import character, inventory
    ring = inventory.add_item("Ring")["id"]
    assert character.save_character_profile("demo-holder", {"name": "demo-holder", "age": 30, "template": "human-default"}, create_new=True)
    assert inventory.add_to_inventory("demo-holder", ring)
    return worlds.write_export(root)


def ageless(root):
    from app.models import character
    character.save_character_profile("demo-ageless", {"name": "demo-ageless", "template": "human-default"}, create_new=True)


LONG = "A long rule. " * 400


def large(root, start, stop):
    """Rules start..stop, and a place with 4 rooms of 6 props for every tenth of them."""
    from app.models import rules
    for i in range(int(start), int(stop)):
        rules.add_rule({"id": f"big{i:04}", "type": "custom", "text": LONG if i == int(start) else f"rule {i}", "category": "world"})
        if i % 10 == 0:
            assert worlds.save({"id": f"B{i}", "name": f"House {i}", "pos_x": 1000.0 + 50 * i, "pos_z": 900.0, "rooms": [
                {"id": f"B{i}-{r}", "name": f"Room {r}", "layout": {"x": 7 * r, "y": 0, "w": 6, "d": 4, "props": [
                    worlds.placed(f"q{i}-{r}-{p}", "table", (0.5 + 0.8 * p, 2)) for p in range(6)]}} for r in range(4)]})


def own_rules(root, start, stop):
    from app.models import rules
    for i in range(int(start), int(stop)):
        rules.update_rule(f"big{i:04}", {"text": f"our rule {i}"})


def rename(root, name):
    """The base calls the hall something else, and exports."""
    from app.models import world
    place = world.get_location_by_id("P")
    next(r for r in place["rooms"] if r["id"] == worlds.HALL)["name"] = name
    assert worlds.save(place)
    return worlds.write_export(root)


def same_names():
    from app.core import variant_page

    def lamp(ident, other=None, name="Lamp", inside="Hall"):
        return {"kind": "placement", "id": ident, "name": name, "inside": ["Place", inside], **({"other": other} if other else {})}

    alike = [lamp("P/a/l1"), lamp("P/a/l2"), lamp("P/a/l5", name="Table"), lamp("P/a/l6", inside="Shed"), lamp("P/a/l1", lamp("P/a/l4"))]
    twice = [lamp("P/a/l1"), lamp("P/b/l1"), lamp("P/a/l2", name="x" * 200 + "1"), lamp("P/a/l3", name="x" * 200 + "2")]
    kept = variant_page._keep({"own": alike, "hidden": twice, "position": [lamp("P/a/l3", lamp("P/a/l4")), lamp("P/a/l3", lamp("P/a/l7", name="Bed"))]})
    told = {change: [(r.get("apart"), (r.get("other") or {}).get("apart")) for r in variant_page.rows(kept["token"], change)["rows"]] for change in ("own", "hidden", "position")}
    check("k) what reads the same is told apart", told, {"own": [("l1", None), ("l2", None), (None, None), (None, None), ("l1", "l4")],
                                                        "hidden": [("P/a/l1", None), ("P/b/l1", None), ("l2", None), ("l3", None)], "position": [("l3", "l4"), ("l3", None)]})


def variant(root, number):
    from app.core import variant_apply, variant_sync, world_dev_runs
    from app.models import rules, world
    newest = int(number)

    def hall():
        room = next(r for r in world.get_location_by_id("P")["rooms"] if r["id"] == worlds.HALL)
        return room["name"], "l9" in [p["id"] for p in room["layout"]["props"]]

    async def go():
        anonymous, player, admin = clients()
        await who_may(anonymous, player)

        async def state(lang="en"):
            answer = await admin.get(URL, params={"lang": lang})
            check("GET is answered", answer.status_code, 200)
            return answer.json()

        async def post(path, body=None, lang="en"):
            answer = await admin.post(URL + path, params={"lang": lang}, json=body or {})
            return answer.status_code, answer.json()

        async def rows(look, change, **more):
            return await admin.get(URL + "/rows", params={"token": look["token"], "change": change, **more})

        def counts(look):
            out = {}
            for group in look["groups"]:
                out[group["change"]] = out.get(group["change"], 0) + group["count"]
            return out

        now = await state()
        check("b) the state", {k: now[k] for k in ("variant", "name", "reachable", "engine_matches", "waiting", "base_number", "automatic", "can_undo", "error", "retired", "lost_hint", "homeless")},
              {"variant": True, "name": "Winter", "reachable": True, "engine_matches": True, "waiting": True, "base_number": newest, "automatic": True, "can_undo": False,
               "error": "", "retired": [{"name": "demo-ageless", "reason": "no age"}], "lost_hint": "", "homeless": []})

        status, look = await post("/preview")
        numbers = counts(look)
        check("c) preview", (status, look["number"], {k: numbers.get(k) for k in ("new", "deleted", "conflict", "only_here", "held", "own", "hidden")}),
              (200, newest, {"new": 7, "deleted": 2, "conflict": 1, "only_here": 2, "held": 1, "own": None, "hidden": None}))
        conflict = (await rows(look, "conflict")).json()["rows"][0]
        check("c) the conflict", (conflict["kind"], conflict["id"], conflict["name"], conflict["inside"], conflict["values"], conflict["choices"]),
              ("room", HALL, "Our hall", ["Place"], [{"field": "name", "base": "Hall", "new": "Base hall", "variant": "Our hall", "reason": "both changed"}], ["base", "variant"]))
        ring = (await rows(look, "held")).json()["rows"]
        check("c) what waits", [(r["kind"], r["name"], r["characters"]) for r in ring], [("item", "Ring", ["demo-holder"])])
        own_lamp = (await rows(look, "only_here", kind="placement")).json()["rows"]
        check("c) by kind", [(r["id"], r["name"]) for r in own_lamp], [(f"{HALL}/l9", "Lamp")])
        check("c) by text", [(await rows(look, "deleted", text=t)).json()["total"] for t in ("QUARR", "", "zz")], [1, 2, 0])
        check("c) a page behind the end", (await rows(look, "new", offset=50)).json(), {"total": 7, "rows": []})
        check("c) an unknown token", (await rows({"token": "zz"}, "new")).status_code, 409)
        keep = {"change": "conflict", "kind": "room", "id": HALL, "take": "variant", "mark": conflict["mark"]}
        take = {"change": "only_here", "kind": "placement", "id": f"{HALL}/l9", "take": "base", "mark": own_lamp[0]["mark"]}
        status, decided = await post("/preview", {"decisions": [take]})
        check("c) with a decision", (status, counts(decided)["deleted"], decided["open"], hall()), (200, 3, [], ("Our hall", True)))
        check("c) nothing is outdated", decided.get("outdated"), [])
        status, decided = await post("/preview", {"decisions": [{**keep, "mark": "zz"}, take]})
        check("c) with an outdated one", (status, [(o["change"], o["kind"], o["id"], o["name"]) for o in decided.get("outdated", ())], decided.get("groups") and counts(decided)["deleted"]),
              (200, [("conflict", "room", HALL, "Our hall")], 3))

        status, said = await post("/sync", {"decisions": [{**keep, "mark": "zz"}]})
        check("d) a wrong mark", (status, said["detail"].split(" is ")[0], hall(), (await state())["number"] == newest), (409, f"Place › Our hall ({worlds.HALL})", ("Our hall", True), False))
        check("d) no such choice", (await post("/sync", {"decisions": [{**keep, "take": "both"}]}))[0], 422)
        status, said = await post("/sync", {"decisions": [keep, take]})
        check("d) sync", (status, said.get("written"), said.get("open"), said["counts"]["conflicts"], hall()), (200, True, [], 0, ("Our hall", False)))
        now = await state()
        check("d) the state", (now["number"], now["waiting"], now["can_undo"], now["last_sync"]["action"], now["counts"]["new"]), (newest, False, True, "sync", 7))
        check("d) the old comparison is gone", (await rows(look, "new")).status_code, 409)
        _, look = await post("/preview")
        check("d) now it is an own version", {k: v for k, v in counts(look).items() if k in ("new", "changed", "deleted", "conflict", "own", "only_here")}, {"own": 1, "only_here": 1})
        last = (await admin.get(URL + "/last")).json()
        check("d) what the last one did", (last["action"], last["number"], counts(last)["new"], counts(last)["deleted"]), ("sync", newest, 7, 3))
        check("d) the numbers are those of the list", (said["counts"]["changed"], now["counts"]["changed"], counts(last)["changed"]), (5, 5, 5))
        coin = (await rows(look, "only_here", kind="item")).json()["rows"][0]
        status, said = await post("/sync", {"decisions": [{"change": "only_here", "kind": "item", "id": coin["id"], "take": "base", "mark": coin["mark"]}]})
        check("d) nothing to write, and the decision is named", (status, said["written"], [(o["change"], o["kind"], o["id"], o["name"]) for o in said["open"]]),
              (200, False, [("only_here", "item", coin["id"], "Coin")]))

        status, said = await post("/undo")
        check("e) undo", (status, said["kept"], hall()), (200, [], ("Our hall", True)))
        now = await state()
        check("e) the state", (now["automatic"], now["can_undo"], now["waiting"]), (False, False, True))
        _, look = await post("/preview")
        check("e) all is open again", {k: counts(look).get(k) for k in ("new", "conflict", "own", "only_here")}, {"new": 7, "conflict": 1, "own": None, "only_here": 2})
        check("e) once only", (await post("/undo"))[0], 422)
        check("e) the switch", [await post("/automatic", {"on": on}) for on in (True, False)], [(200, {"automatic": True}), (200, {"automatic": False})])

        with variant_sync._running:
            check("f) another sync", [await post(path, lang="de") for path in ("/sync", "/undo")], [(409, {"detail": "Es läuft schon ein Abgleich."})] * 2)
        open_run()
        check("f) an open run", ((await post("/sync", lang="de")), (await state())["run_open"]),
              ((409, {"detail": "Ein World-Dev-Lauf ist offen. Bitte zuerst annehmen oder verwerfen."}), True))
        close_run()

        stamp = variant_sync.engine_stamp
        variant_sync.engine_stamp = lambda: {"schema_version": 1, "fingerprint": "e" * 64}
        from app.core import variant_page
        variant_page._base = None
        now = await state()
        check("g) other code", (now["engine_matches"], now["reachable"], "1/eeeeeeeeeeee" in now["error"], (await post("/preview"))[0], (await post("/sync"))[0]), (False, True, True, 422, 422))
        variant_sync.engine_stamp = stamp
        export = Path(now["base"]) / "build_export"
        export.rename(export.with_name("away"))
        now = await state("de")
        check("g) the base is away", (now["reachable"], now["error"].split()[:2], now["waiting"], (await post("/sync"))[0]), (False, ["Die", "Basis"], False, 422))
        export.with_name("away").rename(export)
        check("g) and back", (await state())["reachable"], True)

        ask = variant_sync.status
        variant_sync.status = lambda: {**ask(), "lost_files": ["props/x/model.glb"], "unfinished": True}
        now = await state("de")
        check("h) lost files", (now["lost_files"], now["lost_hint"].split()[:2], "props/x/model.glb" in now["lost_hint"], ".variant/backups" in now["lost_hint"]),
              (["props/x/model.glb"], ["Neue", "Dateien"], True, True))
        variant_sync.status = ask
        backup = variant_apply.backup

        def broken(error):
            def fail(*args):
                raise error
            return fail
        for label, error, status, text in (("a full disk", OSError(28, "No space left on device"), 507, "Die Festplatte ist voll."),
                                           ("anything else", RuntimeError("zz"), 500, "Das hat nicht geklappt: zz")):
            variant_apply.backup = broken(error)
            check(f"h) {label}", await post("/sync", lang="de"), (status, {"detail": text}))
        inside, go_on = threading.Event(), threading.Event()

        def waiting(*args):
            inside.set()
            assert go_on.wait(30)
            return backup(*args)
        variant_apply.backup = waiting
        running = asyncio.create_task(post("/sync"))
        try:
            while not inside.is_set():
                await asyncio.sleep(0.01)
            check("i) meanwhile", (await state())["running"], True)
        finally:
            go_on.set()
        check("i) it ends well", (await running)[0], 200)
        check("no run is left", world_dev_runs.open_run(), None)

        rules.update_rule("r1", {"text": "be bold", "category": "house", "message": ""})      # else the old text comes along as the message

        def rule():
            found = next(r for r in rules.load_rules() if r["id"] == "r1")
            return found["text"], found["category"]
        _, look = await post("/preview")
        own = (await rows(look, "own", kind="rule")).json()["rows"][0]
        check("j) two values", ([(v["field"], v["new"], v["variant"]) for v in own["values"]], len({own["mark"], *(v.get("mark") for v in own["values"])})),
              ([("category", "world", "house"), ("text", "be kind", "be bold")], 3))
        whole = {"change": "own", "kind": "rule", "id": "r1", "take": "base", "mark": own["mark"]}
        single = {**whole, "field": "text", "mark": own["values"][1].get("mark", "")}
        check("j) all of it and a field", [(status, answer["detail"].split(":")[1].split()[:2]) for status, answer in [
            await post(path, {"decisions": [whole, single]}, "de") for path in ("/preview", "/sync")]], [(422, ["Du", "hast"])] * 2)
        check("j) ... nothing is written", rule(), ("be bold", "house"))
        _, decided = await post("/preview", {"decisions": [{**single, "mark": "zz"}]})
        check("j) outdated", [(o["id"], o["field"]) for o in decided["outdated"]], [("r1", "text")])
        _, decided = await post("/preview", {"decisions": [single]})
        check("j) preview", (decided["outdated"], decided["open"], counts(decided).get("changed")), ([], [], 1))
        status, said = await post("/sync", {"decisions": [single]})
        check("j) the text alone", (status, said.get("written"), said.get("open"), rule()), (200, True, [], ("be kind", "house")))
        _, look = await post("/preview")
        check("j) what is left", [(sorted(v), v["field"]) for v in (await rows(look, "own", kind="rule")).json()["rows"][0]["values"]],
              [(["base", "field", "new", "reason", "variant"], "category")])

        def asking():
            return (("POST", "/parked/1/place", SPOT), ("DELETE", "/parked/1", None), ("POST", "/hints/dismiss", HINT))

        async def ask(method, path, body=None):
            answer = await admin.request(method, URL + path, params={"lang": "de"}, json=body)
            return answer.status_code, answer.json()
        _, said = await ask("GET", "/parked")
        same_names()
        check("k) nothing is parked", (said, (await state())["parked"]),
              ({"parked": [], "rooms": [{"place": "P", "place_name": "New place", "room": worlds.HALL, "room_name": "Our hall"}]}, 0))
        from app.core.db import transaction
        with transaction() as conn:
            conn.execute("INSERT INTO variant_parked (id, sync_id, kind, object_id, name, was_in, entry, status, parked_at) VALUES (1, 1, 'placement', 'P/x/l7', 'Lamp', "
                         "'[\"Place\", \"Shed\"]', '{\"id\": \"l7\", \"prop_id\": \"lamp\", \"at\": [1, 1]}', 'parked', '2026-01-01')")
        _, said = await ask("GET", "/parked")
        check("k) one is", ([(p["id"], p["kind"], p["name"], p["inside"]) for p in said["parked"]], (await state())["parked"]), ([(1, "placement", "Lamp", ["Place", "Shed"])], 1))
        open_run()
        check("k) an open run", {(status, answer["detail"].split(".")[0]) for status, answer in [await ask(*one) for one in asking()]}, {(409, "Ein World-Dev-Lauf ist offen")})
        close_run()
        with variant_sync._running:
            check("k) a sync", {(status, answer["detail"]) for status, answer in [await ask(*one) for one in asking()]}, {(409, "Es läuft schon ein Abgleich.")})
        for label, detail, begin, end in (("a run", "Ein World-Dev-Lauf ist offen", open_run, close_run),
                                          ("a sync", "Es läuft schon ein Abgleich", variant_sync._running.acquire, variant_sync._running.release)):
            check(f"k) {label} begins while they wait", [await while_waiting(lambda: ask(*one), begin, end) for one in asking()], [(409, detail)] * 3)  # noqa: B023
            check(f"k) {label}: it is still parked", (await state())["parked"], 1)
        check("k) no such room", await ask("POST", "/parked/1/place", {**SPOT, "room": "zz"}), (422, {"detail": "Diesen Raum gibt es nicht mehr."}))
        check("k) no such hint", [(status, "entscheide neu" in answer["detail"]) for status, answer in [await ask("POST", "/hints/dismiss", HINT)]], [(409, True)])
        check("k) not checked", [(status, "lässt sich nicht feststellen" in answer["detail"]) for status, answer in [
            await ask("POST", "/hints/dismiss", {**HINT, "what": "not checked", "other": None, "mark": ""})]], [(422, True)])
        check("k) deleted, once", [await ask("DELETE", "/parked/1") for _ in range(2)], [(200, {"deleted": 1}), (422, {"detail": "Das ist nicht mehr geparkt."})])
        check("k) none is left", ((await state())["parked"], (await ask("GET", "/parked"))[1]["parked"]), (0, []))
    asyncio.run(go())
    return FAILURES


ROLES = {**worlds.ROLES, "base": base, "variant": variant, "held": held, "ageless": ageless, "large": large, "own_rules": own_rules, "rename": rename}


def run(root, role, *args):
    return worlds.run(root, role, *map(str, args), script=__file__, noisy=True)


def main():
    folder = Path(tempfile.mkdtemp(prefix="variant-routes-"))
    failures = []
    try:
        main_world, target = folder / "base", folder / "winter"
        main_world.mkdir()
        run(main_world, "make_base")
        for title, work in (("the base", lambda: run(main_world, "base", str(target))),
                            ("the variant", lambda: (run(target, "play"), run(target, "ageless"), run(main_world, "change_base"),
                                                     run(target, "variant", str(run(main_world, "held"))))[-1])):
            found = work()
            print(f"  {'FAIL' if found else 'ok  '} {title}" + "".join(f"\n       {f}" for f in found))
            failures += found
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    print(f"FAIL smoke_variant_routes: {len(failures)}" if failures else "PASS smoke_variant_routes")
    return 1 if failures else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root = Path(sys.argv[2])
        from app.core import paths
        paths.init(world_root)
        worlds.open_world(world_root)
        answer = ROLES[sys.argv[3]](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
