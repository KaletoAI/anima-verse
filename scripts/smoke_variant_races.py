#!/usr/bin/env python3
"""Smoke: others write while a sync runs, and what fails after its commit (app/core/variant_sync.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_races.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4 and acceptance point 6. The worlds are those of smoke_variant_sync.py: a variant that is
about to take over export 2 of its base. Shed and Q are gone after that, and who stood in Q (demo-two) is at home in R.

a) An admin saves P, or deletes it, at the moment in which the sync settles things in P after the gate is open again (repair_anchors is where it is). The
   saved name is there afterwards; the deleted place does not come back.
b) After the commit the database is locked for the renames, something else breaks there, or the program is stopped. Each time the sync counts, the
   caches are fresh (P is called "New place") and demo-two is at home. An error is reported like a broken disk, as unfinished; only the stop is raised.
   finish() does the rest: config.json is a file, so chat.top_p is 0.5 before and 0.7 after it.
c) A process that died after its commit: finish() of the next one puts demo-two home, too, and nobody knows Q any more.
d) The original a prop keeps in raw/ is in no export. An undo that takes the prop away leaves it in .variant/undo, the next sync removes it there.
e) A freeze state that could not be paid back is still owed; settle_freeze() pays it later and says so. With nothing owed it says so while somebody holds
   the lock of the freeze, so it waits for nobody.
f) Four threads write through the normal writers while sync and undo take turns, five in all: rooms own-1, own-2, … into P, a new name for the prop lamp, coins
   into the hall, lines of a chat. At the end every room that was acknowledged is there, the lamp has the last acknowledged name, there are as many coins as
   were there before (3 + 2) and laid down since, and every acknowledged line. Each thread got something acknowledged while syncs ran.
g) A World Dev run that opens at the worst moment in a world that is not frozen: "before", after the sync has seen that none is open and before it notes the
   freeze state; "during", while the sync has the world frozen, and the run writes down what it found only after the sync has paid. Both times the sync is
   refused, the world is frozen while the run is open, and not frozen after "Accept".
"""
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_crash as crash  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402

check = worlds.check
HOME = {worlds.WHO[1]: ["R", "__ground__"]}


def admin_in_between(root, how):
    """What P is called after a sync during whose last step an admin saved or deleted it."""
    from app.core import item_placement, variant_sync
    from app.models import world
    threads, repair = [], item_placement.repair_anchors

    def admin():
        if how == "deletes":
            assert world.delete_location_row("P")
            return
        place = world.get_location_by_id("P")
        place["name"] = "Saved"
        assert worlds.save(place)

    def repairing(place):
        if place.get("id") != "P" or threads:
            return repair(place)
        threads.append(threading.Thread(target=admin))
        threads[0].start()
        threads[0].join(1.5)        # as long as it takes, unless it has to wait for us
        repair(place)
        return 1
    item_placement.repair_anchors = repairing
    variant_sync.sync()
    threads[0].join()
    return (world.get_location_by_id("P") or {}).get("name", "gone")


def seen_here():
    """What the caches of this process say, and where people are."""
    from app.core import config
    from app.core.db import get_connection
    from app.models import character, world
    place, room = get_connection().execute("SELECT current_location, current_room FROM character_state WHERE character_name=?", (worlds.WHO[1],)).fetchone()
    return {"top_p": config.get("chat.top_p"), "place": world.get_location_by_id("P")["name"], "stands": [place, room],
            "knows the quarry": "Q" in (character.get_known_locations(worlds.WHO[0]) or [])}


def broken_after_the_commit(root, how):
    from app.core import config, variant_apply, variant_sync
    from app.models import world
    config.get("chat.top_p"), world.get_location_by_id("P")     # the caches are warm
    place_files = variant_apply.place_files

    def failing(*args):
        raise {"locked": sqlite3.OperationalError("database is locked"), "else": ValueError("something else"), "stopped": KeyboardInterrupt("stopped")}[how]
    variant_apply.place_files = failing
    try:
        said = variant_sync.sync()["unfinished"]
    except BaseException as e:  # noqa: BLE001
        said = f"{type(e).__name__}: {e}"
    out = {"said": said, "after": seen_here(), "unfinished": variant_sync.status()["unfinished"]}
    variant_apply.place_files = place_files
    return {**out, "finished": variant_sync.finish(), "status": variant_sync.status()["last"]["status"]}


def finish(root):
    from app.core import variant_sync
    return [variant_sync.finish(), seen_here()]


def originals(root):
    """Where the original of the new prop is after an undo, and after the next sync."""
    from app.core import variant_sync, variant_undo
    variant_sync.sync()
    worlds.put(root, "props/bench/raw/original.glb", worlds.glb("original"))
    number = variant_undo.undo()["id"]
    find = lambda: sorted(p.relative_to(root).as_posix() for p in root.rglob("original.glb"))  # noqa: E731
    undone = find()
    (root / "props/bench").exists() or variant_sync.sync()
    return [number, undone, find()]


def unpaid(root):
    from app.core import variant_freeze, variant_sync
    from app.models import world
    write, owed = world.set_world_frozen, lambda: [w for w, in worlds_rows(root, "SELECT was_frozen FROM variant_syncs WHERE was_frozen IS NOT NULL")]

    def failing(frozen):
        if not frozen:
            raise sqlite3.OperationalError("database is locked")
        write(frozen)
    world.set_world_frozen = failing
    written = variant_sync.sync()["written"]
    out = [written, world.is_world_frozen(), owed()]
    world.set_world_frozen = write
    out += [variant_freeze.settle_freeze(), world.is_world_frozen(), owed()]
    said = []
    with variant_freeze._freeze_lock:
        asking = threading.Thread(target=lambda: said.append(variant_freeze.settle_freeze()), daemon=True)
        asking.start()
        asking.join(3)
        return out + said


def worlds_rows(root, sql):
    conn = sqlite3.connect(root / "world.db")
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def crowd(root):
    from app.core import props, variant_sync, variant_undo
    from app.core.build_names import Refusal
    from app.core.write_gate import writing
    from app.models import chat, inventory, world
    over, done, errors = threading.Event(), {"rooms": [], "lamp": [], "coins": [], "lines": []}, []

    def room(n):
        with writing(), world.world_write_lock:
            place = world.get_location_by_id("P")
            place["rooms"].append({"id": f"own-{n}", "name": f"Own {n}"})
            return worlds.save(place)

    def writer(kind, write, limit):
        def work():
            for n in range(1, limit + 1):
                if over.is_set():
                    return
                try:
                    if write(n):
                        done[kind].append(n)
                except Exception as e:  # noqa: BLE001 — refused is fine, but it is looked at
                    errors.append(f"{kind} {n}: {type(e).__name__}: {e}")
                time.sleep(0.02)
        return threading.Thread(target=work)
    threads = [writer("rooms", room, 80), writer("lamp", lambda n: props.update_prop("lamp", {"name": f"Lamp {n}"}), 5000),
               writer("coins", lambda n: inventory.add_item_to_room("P", worlds.HALL, "item_coin", 1), 5000),
               writer("lines", lambda n: chat.save_message({"role": "user", "content": f"line {n}", "timestamp": "2026-01-01T00:00:00+00:00"}, worlds.WHO[0]), 5000)]
    for thread in threads:
        thread.start()
    turns, refused = 0, []
    try:
        for step in (variant_sync.sync, variant_undo.undo, variant_sync.sync, variant_undo.undo, variant_sync.sync):
            for _ in range(30):
                try:
                    turns += bool(step()["written"])
                    break
                except Refusal as e:
                    refused.append(str(e))
                    time.sleep(0.05)
    finally:
        over.set()
        for thread in threads:
            thread.join()
    place = world.get_location_by_id("P")
    rooms = {r["id"] for r in place["rooms"]}
    said = {c for c, in worlds_rows(root, "SELECT content FROM chat_messages")}
    lying = sum(int(e.get("quantity", 1)) for p in world.list_locations() for r in p["rooms"] for e in r.get("items") or [] if e["item_id"] == "item_coin")
    return {"turns": turns, "refused": refused, "errors": errors, "busy": [k for k, v in done.items() if not v],
            "rooms lost": [n for n in done["rooms"] if f"own-{n}" not in rooms], "lamp": [props.get_prop("lamp")["name"], f"Lamp {done['lamp'][-1]}"],
            "coins": [lying, 5 + len(done["coins"])], "lines lost": [n for n in done["lines"] if f"line {n}" not in said], "counts": {k: len(v) for k, v in done.items()}}


def run_opens(root, how):
    """[what the sync says, frozen while the run is open, frozen after it]."""
    import asyncio
    from app.core import variant_apply, variant_freeze, variant_sync, world_dev_runs
    from app.models.world import is_world_frozen
    begin, backup, note = variant_freeze.begin, variant_apply.backup, world_dev_runs.set_was_frozen
    opened, over = [], threading.Event()

    async def turn():
        manager = worlds.dev_manager(['<tool name="read_manual">{}</tool>', "Nothing to do."])
        run_id = await manager.start("look around", "a model", "a provider", "u1", media_enabled=False)
        opened.append(run_id)
        while manager.is_busy(run_id):
            await asyncio.sleep(0.02)
    opening = threading.Thread(target=lambda: asyncio.run(turn()))

    def begin_after(*args):
        opening.start()
        opening.join()
        return begin(*args)

    def copy_meanwhile(*args):
        opening.start()
        while world_dev_runs.open_run() is None:
            time.sleep(0.02)
        return backup(*args)

    def note_late(run_id, was_frozen):
        if threading.current_thread() is not threading.main_thread():
            over.wait(2)
        note(run_id, was_frozen)
    if how == "before":
        variant_freeze.begin = begin_after
    else:
        variant_apply.backup, world_dev_runs.set_was_frozen = copy_meanwhile, note_late
    try:
        said = str(variant_sync.sync()["written"])
    except variant_sync.RunOpen as e:
        said = type(e).__name__
    over.set()
    opening.join()
    open_and = is_world_frozen()
    asyncio.run(worlds.dev_manager([]).accept(opened[0]))
    return [said, open_and, is_world_frozen()]


ROLES = {f.__name__: f for f in (admin_in_between, broken_after_the_commit, finish, originals, unpaid, crowd, run_opens)}


def run(root, role, *args, noisy=False):
    return worlds.run(root, role, *args, script=__file__ if role in ROLES else worlds.__file__, noisy=noisy)


def main():
    with tempfile.TemporaryDirectory(prefix="variant-races-") as folder:
        folder = Path(folder)
        base = folder / "base"
        base.mkdir()
        run(base, "make_base")
        ready = worlds.new_variant(folder, base, "ready", json.loads((base / "build_export/world.json").read_text())["id"])
        run(ready, "fill"), run(ready, "play"), run(base, "change_base")
        copy = lambda name: worlds.copy_world(ready, name)  # noqa: E731

        print("a) an admin at the last step")
        check("a) what was saved is there", run(copy("saves"), "admin_in_between", "saves"), "Saved")
        check("a) what was deleted stays away", run(copy("deletes"), "admin_in_between", "deletes"), "gone")

        print("b) broken after the commit")
        fresh = {"top_p": 0.7, "place": "New place", "stands": HOME[worlds.WHO[1]], "knows the quarry": False}
        for how, said in (("locked", "database is locked"), ("else", "something else"), ("stopped", "KeyboardInterrupt: stopped")):
            root = copy("broken-" + how)
            out = run(root, "broken_after_the_commit", how, noisy=True)
            fresh_now = {**fresh, "top_p": 0.5}         # config.json is one of the files that are not there yet
            check(f"b) {how}: said, and unfinished", (out["said"], out["unfinished"]), (said, True))
            check(f"b) {how}: rows fresh, people settled", out["after"], fresh_now)
            check(f"b) {how}: finish()", (out["finished"], out["status"], run(root, "finish")), (True, "done", [False, fresh]))

        print("c) died after the commit")
        root = copy("died")
        check("c) it died", crash.run(root, "dies", "commit", dead=True), crash.DEAD)
        check("c) finish() settles people as well", run(root, "finish"), [True, fresh])

        print("d) originals")
        number, undone, synced = run(copy("originals"), "originals")
        check("d) kept by the undo, gone after the next sync", (undone, synced), ([f".variant/undo/{number}/props/bench/raw/original.glb"], []))

        print("e) a freeze that could not be paid back")
        check("e) owed, paid later, and then it waits for nobody", run(copy("unpaid"), "unpaid", noisy=True), [True, True, [0], True, False, [], False])

        print("f) everybody at once")
        out = run(copy("crowd"), "crowd")
        print(f"       {out['counts']}, refused {len(out['refused'])} times")
        check("f) all five turns, everybody wrote, nobody met an error", (out["turns"], out["busy"], out["errors"]), (5, [], []))
        check("f) every acknowledged write is there", (out["rooms lost"], out["lines lost"], out["lamp"][0], out["coins"][0]), ([], [], out["lamp"][1], out["coins"][1]))

        print("g) a World Dev run opens")
        for how in ("before", "during"):
            check(f"g) {how}", run(copy(f"run-{how}"), "run_opens", how), ["RunOpen", True, False])
    print(f"\n{len(worlds.FAILURES)} failures" if worlds.FAILURES else "\nall ok")
    return 1 if worlds.FAILURES else 0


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
