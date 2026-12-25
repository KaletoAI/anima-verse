#!/usr/bin/env python3
"""Smoke: World Dev decides about conflicts, syncs once per run and hides objects of the base, and a discard takes all of it back (app/core/world_dev_variant.py, world_dev_undo.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_world_dev_variant_sync.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 8. The runs go through the agent with a model that says fixed replies; no job. Each step in
a process of its own, so every discard of a run that was left open comes after a restart of the server.

THE WORLDS: the base of smoke_world_dev_variant.py (P with hall and shed, Q, R, a mill with a sign, an area, a hill, a lamp and a light on the map, a flight path), with a
terrain kind "moss" and a light in the hall besides. The variant is made from its export 3 and played in (smoke_variant_sync.play: the hall is "Our hall" and has a lamp l9 more, three characters,
a chat). Then change_base() and export 4: hall "Base hall" (a conflict), P "New place", shed and Q gone; new: bench, one in the hall, an area, viaduct, train, lamp w1, picture 2.png.
"The world" below is every row of every table and every file, but for the journals of runs and syncs and when a row was written. config.json and secrets.json
count as one, without the root key no program knows: every save of settings sorts them like that, in any world, and keeps a copy in .config-history.

a) AS ON THE TAB. A run gives R a text, decides the conflict for the base, gives l9 up, syncs, renames P, is accepted. Another copy does the same with the tab in between. By hand: 7 new (above); 3 deleted: Q, shed, l9;
   6 changed: config, P, hall, 1.png, the key, the model of the table. Both worlds are equal, chats too, the tab can undo both, and they are equal again.
b) DISCARD. Turn 1 builds one of each kind and changes objects of the base, turn 2 decides (one of the things the run built is given up, one own value goes back), syncs and works
   on what came: P renamed, bench moved, w1 deleted, the new area hidden. By hand, on top of the 7, 6 and 2 (l9 stays):
   new the lawn that turn 1 deleted = 8; changed R, the hill, the bounds, the table t1 = 10 (the config counts already); deleted the barn and the lamp of turn 1 = 4. After a restart the discard gives the world of a copy that synced and undid on the tab (who stood in what went stands where the undo leaves them), and
   everything built is as before the run. The automatic is off, and the first line of the preview had said so. A second sync and a second decision in the run: "Accept this run first". The base is untouched.
c) TURNS. A turn that fails after the sync is taken back, with its decisions, and says that the automatic is off; the next turn can sync. The same for a stop in the middle of a sync. A first turn that fails: the run is over, the world as before.
d) DECISIONS. Whatever is not in the lists, ambiguous, about a character, or not possible is refused. The later decision about the same counts. A decision about something that changed since: refused by name, nothing
   written, the sync works without it. Nothing to take over: no write in the journal, and a later sync is possible. The preview counts the decisions in.
e) EVERY REFUSAL of the variant modules, raised below each of the nine tools: an answer to the model, no exception.
f) THE UNDO THAT DOES NOT WORK. rollback_incomplete, what the run did before the sync stays too, freeze as before the run, automatic off. Not while another run is open.
   After "busy", and after an error that says nothing about the files, discarded again: rolled back. Undone on the tab meanwhile: the discard does the rest. What never works again (another program version, the files of the export gone or damaged): closed with its reason, no second discard.
g) CRASH in the sync, before its commit and after it: after the restart the discard gives the old world, an accept keeps the sync. Nobody owes the world a freeze.
h) FREEZE. Before the run on or off, clicked in the run or not, accepted or discarded: on when it was on or was clicked.
i) While the run is open: the tab's sync and undo, one of another run, and the automatic are refused.
j) HIDE. One of each kind; each is listed as hidden, also after the next sync; the discard brings all back. Refused: a character, a prop, a room, a place with a picture, one somebody lives in, one
   that holds something of this world, what is only here, what is hidden already. A place where a coin of play lies: refused, also when the coin falls while the tool is on its way to delete. Neither writes.
k) CHARACTERS an admin released come with the sync of a run, the preview of the discard names them, and the discard retires them as the undo of the tab does. In a world that has settled after export 4 (nobody stands in what goes) all
   tables and files about characters say the same after the discard as before the run, but for demo-new; and of demo-new itself only "retired" is new against the state right after the sync, and the mark that the release is undone. The three others and demo-new: 4.
l) MEDIA. A run with media on: what the sync changes about a place the run touched queues nothing.
m) DELETE_CREATED after the sync, of what the run built before it, is one of an earlier turn. Given up and gone with the sync: refused, a discard leaves nothing. Else area, hill, lamp, clay and the barn go, the
   rule is refused, and so is the hut: next to Q, it holds the coin the sync laid there. Accepted, the coins are those of the other copy; discarded, the old world.
n) A FAILED TURN whose sync cannot be taken back (busy): the note says that the sync stays and the automatic is off. The later discard takes it back.
o) SOMEBODY the run put into Q, which the sync deletes: the preview says that the discard does not put them back. Not said of who stands where the run put them.
"""
import asyncio
import json
import os
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_gate as gate  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402
import smoke_world_dev_variant as first  # noqa: E402

check, run_role = worlds.check, worlds.run
HALL, SHED = worlds.HALL, worlds.SHED
ACCEPT_FIRST = "error: this run has had its sync. Accept this run first"
TOOLS = (*first.READ, "resolve_variant_conflict", "reset_to_base", "sync_variant", "hide_base_object")
DEAD = 77


# --- inside a world ----------------------------------------------------------------------------------------------------

def known(value):
    """"@Kiosk" and "@Kiosk/Counter" are the ids of a place and of its room, "@base:light" what was built in the base (names()), "@new:lamp" the newest of the kind."""
    from app.core.paths import get_storage_dir
    from app.models import heightfield, terrain, world, world_lights, world_props
    if isinstance(value, dict):
        return {key: known(one) for key, one in value.items()}
    if isinstance(value, list):
        return [known(one) for one in value]
    if not isinstance(value, str) or not value.startswith("@"):
        return value
    names = json.loads((get_storage_dir().parent / "names.json").read_text())
    if value.startswith("@base:"):
        return names[value[6:]]
    if value.startswith("@own:"):       # what the open run wrote, by the kind and the number in its journal, also when it is gone
        from app.core import world_dev_runs as wr
        kind, _, number = value[5:].partition(":")
        return list(dict.fromkeys(row["target_id"] for row in wr.steps(wr.open_run()["id"]) if row["kind"] == "write" and row["target_kind"] == kind))[int(number or 0)]
    lists = {"@new:area": terrain.list_areas, "@new:hill": heightfield.list_height_areas, "@new:light": world_lights.list_world_lights, "@new:lamp": world_props.list_world_props}
    if value in lists:
        return max(lists[value](), key=lambda row: row["id"] not in names.values() and row["id"] != "w1")["id"]
    place, _, room = value[1:].partition("/")
    found = next(one for one in world.list_locations() if one["name"] == place)
    return next(one["id"] for one in found["rooms"] if one.get("name") == room) if room else found["id"]


def dev(root, spec):
    """A run, or what follows in one, through the agent. spec: turns [[[tool, args], ...], ...], end accept | discard, run, media, frozen (before), click (an admin freezes during the run),
    fail (the turn in which the model breaks after its calls), stop (an admin stops during a sync), busy (the undo of the sync is refused n times), no_files (from before the sync, here and in the base), dies (the process, at a point of the sync)."""
    from app.core import variant_apply, variant_sync, variant_undo, world_dev_media, world_dev_runs as wr, world_dev_undo as wu, world_ops
    from app.models.world import is_world_frozen, set_world_frozen
    spec = json.loads(spec)
    called = worlds.no_jobs()
    world_dev_media._ensure_lane_locked = lambda: False
    if "frozen" in spec:
        set_world_frozen(spec["frozen"])
    replies, out = [], {"turns": [], "rows": 0}
    manager = worlds.dev_manager(replies)
    if spec.get("run"):
        manager.mark_interrupted_on_boot()
    if spec.get("dies") == "early":
        variant_apply.backup = lambda *args: os._exit(DEAD)
    if spec.get("dies") == "late":
        variant_apply.place_files = lambda *args: os._exit(DEAD)
    if spec.get("no_files"):
        def fails(*args):
            raise {"files": FileNotFoundError, "damaged": variant_apply.Damaged, "odd": ValueError}[spec["no_files"]]("this one")
        variant_apply.copy_checked = fails
    left, undo = [spec.get("busy", 0)], variant_undo.undo

    def busy(*args, **kwargs):
        if left[0]:
            left[0] -= 1
            raise variant_sync.SyncBusy("The world kept changing. Try again in a moment.")
        return undo(*args, **kwargs)
    variant_undo.undo = busy

    def call(tool, args):
        return lambda: f'<tool name="{tool}">{json.dumps(known(args))}</tool>'

    def broken():
        raise RuntimeError("the model is gone")

    async def ended(run_id):
        for _ in range(3000):
            if wr.get_run(run_id)["status"] != "running" and not manager.is_busy(run_id):
                return
            await asyncio.sleep(0.02)
        raise AssertionError("the run does not end")

    async def play():
        run_id = spec.get("run", "")
        sync, loop = variant_sync.sync, asyncio.get_running_loop()

        def stopped(*args, **kwargs):
            asyncio.run_coroutine_threadsafe(manager.stop(run_id or wr.open_run()["id"]), loop).result(10)
            return sync(*args, **kwargs)
        for number, calls in enumerate(spec.get("turns", ())):
            variant_sync.sync = stopped if spec.get("stop") == number else sync
            seen = len(wr.steps(run_id)) if run_id else 0
            replies[:] = [*(call(*one) for one in calls), broken if spec.get("fail") == number else "Done."]
            if run_id:
                await manager.message(run_id, "go on")
            else:
                run_id = await manager.start("a task", "a model", "a provider", "u1", media_enabled=spec.get("media", False))
            await ended(run_id)
            out["turns"].append([[row["tool"], row["kind"], row["line"]] for row in wr.steps(run_id)[seen:]])
        if spec.get("click"):
            world_ops.freeze_world()
        out["run"], out["note"] = run_id, wr.get_run(run_id)["note"]
        out["preview"] = wu.discard_preview(run_id)
        if spec.get("end") == "accept":
            await manager.accept(run_id)
        elif spec.get("end") == "discard":
            try:
                out["report"] = await manager.discard(run_id)
            except Exception as e:  # noqa: BLE001 — that is what is asked
                out["report"] = f"{type(e).__name__}: {e}"
    asyncio.run(play())
    run = wr.get_run(out["run"])
    assert not called, called
    return {**out, "status": run["status"], "keys": sorted(run), "frozen": is_world_frozen(), "automatic": variant_sync.automatic(), "again": wu.has_synced(out["run"]),
            "rows": [[row["kind"], row["target_id"]] for row in wr.media_rows(out["run"])], "owed": owed()}


def owed():
    from app.core.db import get_connection
    return get_connection().execute("SELECT COUNT(*) FROM variant_syncs WHERE was_frozen IS NOT NULL OR status='staging'").fetchone()[0]


def boot(root, recovered):
    """A start of the server after a crash, in its order; recover() came before the world was opened."""
    from app.core import variant_freeze, variant_sync, world_dev_agent
    worlds.no_jobs()
    world_dev_agent.mark_interrupted_on_boot()
    variant_freeze.settle_freeze()
    variant_sync.settle_recovered()
    return recovered


def calls(root, spec):
    """[[tool, args], ...] in an open run without a model -> [ok, line]."""
    run, out = first.Run(), []
    for tool, args in json.loads(spec):
        said = run(tool, **known(args))
        out.append(said[1:3])
    from app.core import world_dev_runs as wr
    kinds = [row["kind"] for row in wr.steps(run.id)]
    run.close()
    return {"said": out, "kinds": kinds}


def more_base(root):
    from app.core import build_export
    from app.models import rules
    run = first.Run()
    said = [run("add_terrain_type", kind="moss", name="Moss", color="#335533"), run("place_light", location_id="P", room_id=HALL, light=first.GLOW, at=[1, 3], height_m=2)]
    run.close()
    assert all(one[1] for one in said), said
    rules.add_rule({"id": "r1", "type": "custom", "text": "be kind", "category": "world"})
    config = json.loads((root / "config.json").read_text())
    worlds.put(root, "config.json", json.dumps({**config, "chat": {"top_p": 0.5}}))      # a save in the process of make_base() did not know it
    return build_export.write_export()["number"]


def names(root):
    from app.models import world
    said = first.ids()
    hall = next(room for room in world.get_location_by_id("P")["rooms"] if room["id"] == HALL)
    (root.parent / "names.json").write_text(json.dumps({**said, "sign": f"{said['mill']}/{first.one_sign(said['mill'])}", "halllight": f"P/{HALL}/{hall['layout']['lights'][0]['id']}"}))


def later_base(root):
    """change_base(), which knows no other setting than its own."""
    config, put = json.loads((root / "config.json").read_text()), worlds.put
    worlds.put = lambda root, path, content, *args: put(root, path, json.dumps({**config, **json.loads(content)}) if path == "config.json" else content, *args)
    return worlds.change_base(root)


def on_the_tab(root):
    """The hall as the base has it, l9 given up."""
    from app.core import variant_page, variant_sync
    from app.core.variant_decide import parse
    lists = variant_page.to_decide(variant_sync.compare())
    rows = [("conflict", row) for row in lists["conflict"]] + [("only_here", row) for row in lists["only_here"] if row["id"] == f"P/{HALL}/l9"]
    return variant_sync.sync(parse([{"change": change, "kind": row["kind"], "id": row["id"], "take": "base", "mark": row["mark"]} for change, row in rows]))["counts"]


def sync_and_undo(root):
    from app.core import variant_sync, variant_undo
    variant_sync.sync()
    return variant_undo.undo()["kept"]


def in_a_mood(root):
    from app.models.character import save_character_current_feeling
    save_character_current_feeling("demo-one", "calm")


def moods(root):
    from app.core.db import get_connection
    return {name: mood for name, mood in get_connection().execute("SELECT character_name, current_feeling FROM character_state") if mood}


def apart(root):
    """What deviates from the base, as the tab lists it."""
    from app.core import variant_page, variant_sync
    return {change: sorted([row["kind"], row["id"]] for row in rows) for change, rows in variant_page.to_decide(variant_sync.compare()).items()}


def tab_undo(root):
    from app.core import variant_undo
    return variant_undo.undo()["kept"]


def every_refusal(root):
    """Each class of a refusal, raised where the tools ask the variant modules: [class, tool, what went wrong]."""
    import importlib
    import pkgutil
    import app.core
    from app.core import variant_base, variant_page, variant_sync, world_dev_undo, world_dev_variant  # noqa: F401
    from app.core.build_names import Refusal
    for module in pkgutil.iter_modules(app.core.__path__):
        if module.name.startswith(("variant", "build_")):
            importlib.import_module(f"app.core.{module.name}")

    def below(cls):
        return {cls, *(deeper for one in cls.__subclasses__() for deeper in below(one))}
    args = {"resolve_variant_conflict": {"id": f"P/{HALL}", "keep": "base"}, "reset_to_base": {"kind": "placement", "id": f"P/{HALL}/l9"}, "hide_base_object": {"kind": "place", "id": "R"}}
    run, wrong, asked = first.Run(), [], []
    for cls in sorted(below(Refusal), key=lambda one: one.__name__):
        def refuse(*_, **__):
            asked.append(cls)
            try:
                error = cls("No, for {why}.", why="a reason")       # noqa: B023 — called in this round
            except TypeError:
                error = cls()                                       # noqa: B023
            raise error
        for module, name in ((variant_sync, "compare"), (variant_sync, "sync"), (variant_base, "object_base"), (variant_page, "overview"), (variant_page, "characters")):
            setattr(module, name, refuse)
        for tool in TOOLS:
            before = len(asked)
            try:
                _, ok, line, _ = run(tool, **args.get(tool, {}))
            except BaseException as e:  # noqa: BLE001 — that would end the turn
                wrong.append([cls.__name__, tool, repr(e)])
                continue
            if ok or not line.startswith("error: ") or len(asked) == before:
                wrong.append([cls.__name__, tool, line])
    run.close()
    return {"wrong": wrong, "classes": len(below(Refusal))}


def others(root):
    """What everybody else is told while a run is open."""
    from app.core import variant_sync, variant_undo
    from app.core.db import transaction
    with transaction() as conn:
        conn.execute("INSERT INTO world_dev_runs (id, status, created_at) VALUES ('run1', 'awaiting_review', '2026-01-01')")
    out = []
    for step in (variant_sync.sync, variant_undo.undo, lambda: variant_sync.sync(run_id="run2"), lambda: variant_undo.undo(run_id="run2")):
        try:
            step()
            out.append("done")
        except variant_sync.Refusal as e:
            out.append(type(e).__name__)
    return [*out, variant_sync.tick(), owed()]


def other_run(root, status):
    from app.core.db import transaction
    with transaction() as conn:
        conn.execute("DELETE FROM world_dev_runs WHERE id='run1'")
        if status:
            conn.execute("INSERT INTO world_dev_runs (id, status, created_at) VALUES ('run1', ?, '2026-01-01')", (status,))


def engine(root):
    """The last sync was made by another version of the program."""
    from app.core.db import transaction
    with transaction() as conn:
        conn.execute("UPDATE variant_syncs SET engine='x' || engine WHERE action='sync'")


def with_people(root):
    from app.core import build_export
    assert gate.make("demo-new", 30, character_appearance="short", height=170)
    return build_export.write_export()["number"]


def release(root):
    from app.core import variant_release
    variant_release.release("demo-new")


def coin_falls(root, when):
    """The mill holds a coin before the tool is called, or gets it once the first look is over: [ok, line, is it there, what was written]."""
    from app.core import world_dev_runs as wr, world_dev_tools  # noqa: F401 — world_dev_tools registers the tools
    from app.core.world_dev import delete as wt_delete
    from app.models import inventory, world
    mill, remove = known("@Mill"), wt_delete._remove_earlier_media
    loft = world.get_location_by_id(mill)["rooms"][0]["id"]
    coin = next(item["id"] for item in inventory.list_items() if item["name"] == "Coin")

    def falls(*args):
        assert inventory.add_item_to_room(mill, loft, coin, 1)
        return remove(*args) if args else 0
    if when == "before":
        falls()
    else:
        wt_delete._remove_earlier_media = falls
    run = first.Run()
    said = run("hide_base_object", kind="place", id=mill)
    writes = [row["kind"] for row in wr.steps(run.id)]
    run.close()
    lies = [entry["quantity"] for room in (world.get_location_by_id(mill) or {}).get("rooms") or [] for entry in room.get("items") or []]
    return [said[1], said[2], lies, writes]


def who(root):
    from app.core import variant_release
    from app.core.db import get_connection
    return {"status": dict(get_connection().execute("SELECT name, status FROM characters").fetchall()), "released": sorted(variant_release.released())}


def export_again(root, name):
    from app.core import build_export
    from app.models import world
    assert worlds.save({**world.get_location_by_id("R"), "name": name})
    return build_export.write_export()["number"]


ROLES = {f.__name__: f for f in (dev, boot, calls, more_base, names, later_base, on_the_tab, sync_and_undo, in_a_mood, moods, apart, tab_undo, every_refusal, others, other_run, engine, with_people, release, coin_falls, who, export_again)}


# --- from outside ------------------------------------------------------------------------------------------------------

#: When something was written, not what.
STAMPS = ("created_at", "updated_at", "timestamp", "ts", "game_ts", "location_changed_at")


def plain(value):
    """A cell without the order of its keys, without what is empty, 3.0 as 3."""
    if isinstance(value, str) and value[:1] in ("{", "["):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    if isinstance(value, dict):
        return {key: said for key, one in sorted(value.items()) if (said := plain(one)) not in (None, "", {}, []) and key not in STAMPS}
    if isinstance(value, list):
        return [plain(one) for one in value]
    return int(value) if isinstance(value, float) and value.is_integer() else value


def world(root, left_out=()):
    """See the docstring: {table or path: its rows or its bytes}."""
    conn = sqlite3.connect(root / "world.db")
    conn.row_factory = sqlite3.Row
    out = {}
    for name, in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        if name.startswith(("world_dev_", "variant_syncs", "variant_undo", "variant_files")) or name in left_out:
            continue
        rows = [{key: plain(row[key]) for key in row.keys() if key not in STAMPS} for row in conn.execute(f'SELECT * FROM "{name}"').fetchall()]
        if name == "world_kv":
            rows = [row for row in rows if not re.search("clock|alive|motion|game_|automatic|epoch", row["key"]) and (row["key"], row["value"]) != ("world_frozen", "0")]
        out[name] = sorted(json.dumps(row, sort_keys=True, ensure_ascii=False) for row in rows)
    conn.close()
    for path, (digest, _) in worlds.files(root).items():
        if path.startswith(".config-history/"):
            continue
        data = (root / path).read_bytes()
        out[path] = plain(data.decode()) if path.endswith(".json") else digest
    config = {key: value for key, value in out.pop("config.json").items() if key != "zz_root"}
    for section, more in (out.pop("secrets.json", None) or {}).items():
        config[section] = {**config.get(section, {}), **more}
    out["settings"] = [json.dumps(config, sort_keys=True)]
    return out


def differ(one, two):
    return {key: worlds.only_in(one.get(key) or [], two.get(key) or []) if isinstance(one.get(key), list) else "file" for key in sorted({*one, *two}) if one.get(key) != two.get(key)}


#: Who stood in what went, and what noted where they went.
PLAY = ("characters", "character_state", "state_history", "utterances")
KIOSK = ["create_location", {"data": {"name": "Kiosk", "rooms": [{"name": "Counter"}]}, "x": 300, "z": 0}]
CONFLICT = ["resolve_variant_conflict", {"id": f"P/{HALL}", "keep": "base"}]
SYNC = ["sync_variant", {}]


def the_world(folder):
    def go(root, role, *args, **more):
        return run_role(root, role, *(json.dumps(one) if isinstance(one, (dict, list)) else one for one in args), script=__file__, **more)

    def copy(name, source=None):
        return worlds.copy_world(source or mine, name)

    def lines(turn, tool=None):
        return [line for name, _, line in turn if tool in (None, name)]

    base = folder / "base"
    base.mkdir()
    worlds.run(base, "town", script=first.__file__)
    go(base, "more_base"), go(base, "names")
    mine = worlds.new_variant(folder, base, "mine", json.loads((base / "build_export/world.json").read_text())["id"])
    go(mine, "fill"), go(mine, "play"), go(mine, "in_a_mood")
    fresh = copy("fresh")
    check("export 4", go(base, "later_base"), 4)
    before, of_base = world(mine), (worlds.tables(base), worlds.files(base))

    print("a) as on the tab")
    run, tab = copy("run"), copy("tab")
    earlier, later = ["update_location", {"id": "R", "patch": {"description": "High."}}], ["update_location", {"id": "P", "patch": {"name": "Mine"}}]
    said = go(run, "dev", {"turns": [[earlier, CONFLICT, ["reset_to_base", {"kind": "placement", "id": f"P/{HALL}/l9"}], SYNC, later]], "end": "accept"})
    go(tab, "calls", [earlier])
    numbers = go(tab, "on_the_tab")
    go(tab, "calls", [later])
    check("accepted, and the world runs", (said["status"], said["frozen"], said["owed"]), ("accepted", False, 0))
    check("two are noted, one writes", [kind for _, kind, _ in said["turns"][0]], ["write", "read", "read", "write", "write"])
    answer = lines(said["turns"][0])[3].splitlines()
    check("the answer", answer[:3], ["took over export 4 of the base: 7 new, 6 changed, 3 deleted", "decisions carried out: 2",
                                     "a discard of this run takes the sync back and switches the automatic sync off; no further decision or sync in this run"])
    check("... is short", (len(answer), answer[-1]), (14, "more: 6 — the tab Variant in Game-Admin lists all"))
    check("the tab counts the same", [numbers[key] for key in ("new", "changed", "deleted")], [7, 6, 3])
    check("the same world", differ(world(run), world(tab)), {})
    check("chats and moods as before", [world(run)["chat_messages"], go(run, "moods")], [before["chat_messages"], {"demo-one": "calm"}])
    check("no key more in the payload of a run", "variant_decisions" in said["keys"], False)
    kept = go(run, "tab_undo"), go(tab, "tab_undo")
    check("the tab undoes both, but for the name that is newer", ("Mine" in json.dumps(world(run)["locations"]), kept[0] == kept[1], len(kept[0])), (True, True, 1))
    check("... to the same world", differ(world(run), world(tab)), {})

    print("b) discard")
    twin = copy("twin")
    go(twin, "sync_and_undo")
    undone = world(twin)
    check("the undo of the tab moves only people", [key for key in differ(before, undone) if key not in PLAY], [])
    # An undone change of R leaves it with the defaults its writer spells out, sync or not.
    changed = copy("twin-changed")
    check("a change of R discarded", go(changed, "dev", {"turns": [[["update_location", {"id": "R", "patch": {"name": "Crest"}}]]], "end": "discard"})["status"], "rolled_back")
    go(changed, "sync_and_undo")
    undone_changed = world(changed)
    run = copy("discard")
    hall = {"location_id": "P", "room_id": HALL}
    ring = lambda x, z: [[x, z], [x + 8, z], [x + 8, z + 8], [x, z + 8]]  # noqa: E731
    build = [KIOSK, ["set_room_layout", {"location_id": "@Kiosk", "layout": {"rooms": [{"id": "@Kiosk/Counter", "x": -3, "y": -2, "w": 6, "d": 4}]}}],
             ["place_room_prop", {"location_id": "@Kiosk", "room_id": "@Kiosk/Counter", "prop_id": "table", "x": 2, "z": 2}],
             ["create_location", {"data": {"name": "Barn", "rooms": [{"name": "Loft"}]}, "x": 360, "z": 0}],
             ["add_terrain_area", {"kind": "grass", "polygon": ring(20, 0)}], ["add_height_area", {"polygon": ring(70, 0), "height_m": 2}],
             ["place_world_prop", {"prop_id": "lamp", "x": 33, "z": 9}], ["place_light", {"light": first.GLOW, "x": 36, "z": 5, "height_m": 3}],
             ["add_flight_path", {"kind": "drone", "points": [[0, 30, 40], [50, 30, 40]], "speed_mps": 5}], ["add_terrain_type", {"kind": "clay", "name": "Clay", "color": "#775533"}],
             ["add_block_rule", {"name": "No entry", "message": "Closed.", "location_id": "@Kiosk", "condition": "stamina<10"}],
             ["update_location", {"id": "R", "patch": {"name": "Crest", "description": "High."}}], ["move_room_prop", {**hall, "place_id": "t1", "x": 2, "z": 2}],
             ["remove_room_prop", {**hall, "place_id": "l1"}], ["update_world_prop", {"id": "@base:lamp", "patch": {"x": 31}}], ["update_height_area", {"id": "@base:hill", "height_m": 4}],
             ["set_walk_bounds", {"polygon": [[-800, -900], *first.SQUARE[1:]]}], ["set_atmosphere", {"weather": {"mode": "fixed", "rain": 0.5}}],
             ["set_prop_light", {"prop_id": "lamp", "light": first.GLOW}], ["delete_area", {"kind": "terrain", "id": "@base:area"}]]
    decide = [CONFLICT, ["reset_to_base", {"kind": "place", "id": "@Barn"}], ["reset_to_base", {"kind": "place", "id": "R", "fields": ["name"]}],
              ["reset_to_base", {"kind": "world_prop", "id": "@new:lamp"}], ["reset_to_base", {"kind": "terrain_area", "id": "@base:area"}],
              ["reset_to_base", {"kind": "height_area", "id": "@base:hill"}], ["reset_to_base", {"kind": "settings", "id": "walk.bounds"}], ["reset_to_base", {"kind": "config"}],
              ["reset_to_base", {"kind": "placement", "id": f"P/{HALL}/t1"}], ["preview_variant_sync", {}]]
    after = [["update_location", {"id": "P", "patch": {"name": "Mine"}}], ["move_room_prop", {**hall, "place_id": "b1", "x": 3, "z": 3}], ["delete_world_prop", {"id": "w1"}],
             ["update_location", {"id": "R", "patch": {"name": "Peak"}}], ["update_height_area", {"id": "@base:hill", "height_m": 5}],
             ["update_location", {"id": "@Kiosk", "patch": {"name": "Stall"}}]]
    said = go(run, "dev", {"frozen": False, "turns": [build, [*decide, SYNC, *after, SYNC, CONFLICT, ["reset_to_base", {"kind": "place", "id": "P"}]]]})
    check("all is built", [line for turn in said["turns"] for name, kind, line in turn if kind == "refused" and not line.startswith(ACCEPT_FIRST)], [])
    second = said["turns"][1]
    check("nine decisions in the preview", "with 9 decisions of this run" in lines(second, "preview_variant_sync")[0].splitlines(), True)
    check("... and carried out", lines(second, "sync_variant")[0].splitlines()[1], "decisions carried out: 9")
    check("no second sync, no decision after it", [line.startswith(ACCEPT_FIRST) for _, kind, line in second[-3:]], [True] * 3)
    check("the preview of the discard", said["preview"][0], "the sync with export 4 of the base is taken back: 8 new, 10 changed, 4 deleted; the automatic sync is switched off")
    check("... speaks of nothing that would stay", [line for line in said["preview"] if "leaves" in line or "exists again" in line], [])
    print("         " + " | ".join(said["preview"][1:]))
    check("the run keeps the world still", (said["frozen"], said["status"]), (True, "awaiting_review"))
    said = go(run, "dev", {"run": said["run"], "end": "discard"})
    check("all is taken back", (said["status"], said["report"]["skipped"], said["report"]["complete"]), ("rolled_back", [], True))
    check("running, automatic off, nothing owed", (said["frozen"], said["automatic"], said["owed"], said["again"]), (False, False, 0, False))
    check("the world of the twin", differ(undone_changed, world(run)), {})
    check("... with the same deviations", go(run, "apart"), go(twin, "apart"))
    check("the base is untouched", (worlds.tables(base), worlds.files(base)) == of_base, True)

    print("c) turns")
    run = copy("turns")
    said = go(run, "dev", {"turns": [[KIOSK], [CONFLICT, SYNC], [SYNC], [SYNC]], "fail": 1, "stop": 2, "end": "accept"}, noisy=True)
    check("the last sync went through", [kind for turn in said["turns"][1:] for _, kind, _ in turn], ["read", "write", "write", "write"])
    check("... without the decision of the turn that failed", "decisions" in lines(said["turns"][3])[0].splitlines()[1], False)
    check("... the conflict is open", lines(said["turns"][3])[0].splitlines()[1], "undecided conflicts, as they are here: 1 — list_variant_conflicts")
    check("accepted", (said["status"], said["automatic"]), ("accepted", False))
    for how in ("fail", "stop"):
        run = copy(f"first-{how}")
        said = go(run, "dev", {"turns": [[KIOSK, SYNC, ["update_location", {"id": "P", "patch": {"name": "Mine"}}]]], how: 0}, noisy=True)
        check(f"{how} in the first turn", (said["status"], said["frozen"], said["automatic"], "the automatic sync is switched off" in said["note"]), ("rolled_back", False, False, True))
        check("... the world of the twin", differ(undone, world(run)), {})

    print("d) decisions")
    run = copy("decide")
    wrong = [[["resolve_variant_conflict", {"id": "zebra", "keep": "base"}], "no object 'zebra' in list_variant_conflicts"],
             [["resolve_variant_conflict", {"id": f"P/{HALL}", "keep": "both"}], "'keep' must be one of: "],
             [["resolve_variant_conflict", {"id": f"P/{HALL}"}], "'keep' is required"],
             [["resolve_variant_conflict", {"kind": "character", "id": "demo-one", "keep": "base"}], "Decided on the tab Variant"],
             [["reset_to_base", {"kind": "character", "id": "demo-one"}], "Decided on the tab Variant"],
             [["hide_base_object", {"kind": "character", "id": "demo-one"}], "Decided on the tab Variant"],
             [["reset_to_base", {"kind": "zebra", "id": "P"}], "'kind' must be one of: "],
             [["reset_to_base", {"id": "P"}], "'kind' is required"],
             [["reset_to_base", {"kind": "room", "id": f"P/{HALL}"}], f"no room 'P/{HALL}' in list_variant_overrides"],
             [["reset_to_base", {"kind": "placement", "id": f"P/{HALL}/l9", "fields": ["#position"]}], "'fields' goes with an own version only"],
             [["reset_to_base", {"kind": "placement", "id": f"P/{HALL}/l9", "fields": "name"}], "'fields' must be a list"],
             [["sync_variant", {"decisions": []}], "unknown sync_variant key(s) decisions"]]
    said = go(run, "calls", [one for one, _ in wrong])
    for (one, expected), (ok, line) in zip(wrong, said["said"]):
        check(f"{one[0]} {json.dumps(one[1])}", (ok, line.removeprefix("error: ").startswith(expected)), (False, True))
    rename = lambda name: ["update_location", {"id": "R", "patch": {"name": name, "description": "High."}}]  # noqa: E731
    fields = lambda *names: ["reset_to_base", {"kind": "place", "id": "R", **({"fields": list(names)} if names else {})}]  # noqa: E731
    said = go(run, "dev", {"turns": [[rename("Crest"), fields("name"), fields("height"), fields("description"), fields(), ["resolve_variant_conflict", {"id": f"P/{HALL}", "keep": "variant"}], CONFLICT,
                                      ["update_location", {"id": "R", "patch": {"name": "Peak"}}], SYNC, ["list_variant_conflicts", {}], SYNC, ["list_variant_overrides", {}]]], "end": "accept"})
    turn = [line for _, _, line in said["turns"][0]]
    noted = [int(found[1]) for line in turn if (found := re.search(r"\((\d+) noted in this run\)", line))]
    check("a field, another, all of it, the conflict twice", noted, [1, 2, 1, 2, 2])
    check("no such value", turn[2].startswith("error: no own value 'height' of place R"), True)
    check("changed since", (turn[8].startswith('error: not as it was when you decided about it: place R "Peak". Nothing was written'), turn[9].splitlines()[0][:11]), (True, "conflicts 1"))
    check("... the other one counts, the later way", turn[10].splitlines()[1], "decisions carried out: 1")
    check("... what was dropped stays", ('own version: place R "Peak": description, name' in turn[11], "Our hall" in turn[11]), (True, False))
    said = go(run, "dev", {"turns": [[SYNC, rename("Top"), fields("name"), SYNC]], "end": "accept"})
    kinds = [kind for _, kind, _ in said["turns"][0]]
    check("nothing to take over", (kinds, lines(said["turns"][0])[0]), (["read", "write", "read", "write"],
                                                                      "nothing to take over: this world stands at export 4 of the base. No sync was made, so this run still has its one"))

    print("e) every refusal")
    said = go(copy("refuse"), "every_refusal", noisy=True)
    check(f"{said['classes']} classes, {len(TOOLS)} tools", (said["wrong"], said["classes"] > 15), ([], True))

    print("f) an undo that does not work")
    ordinary = [[KIOSK, rename("Crest")], [["reset_to_base", {"kind": "place", "id": "R"}], SYNC, ["update_location", {"id": "P", "patch": {"name": "Mine"}}]]]
    for how in ("engine", "files", "damaged"):
        run = copy(f"never-{how}")
        said = go(run, "dev", {"turns": ordinary})
        if how == "engine":
            go(run, "engine")
        said = go(run, "dev", {"run": said["run"], "end": "discard", "no_files": how if how != "engine" else ""}, noisy=True)
        check(f"{how}: it stays for good", (said["status"], said["again"], said["frozen"], said["automatic"], said["owed"]), ("rollback_incomplete", False, False, False, 0))
        reasons = [one["reason"] for one in said["report"]["skipped"]]
        check("... with its reason, and what came before it", ("".join(reasons[:1]).startswith("undo failed: "), reasons[1:]), (True, ["the sync of this run stays for good, and so does what the run did before it"] * 2))
        check("... Mine went, Crest stays", ["Mine" in json.dumps(world(run)["locations"]), "Kiosk" in json.dumps(world(run)["locations"])], [False, True])
        if how == "engine":
            check("... so says the preview", (said["preview"][0].startswith("the sync with export 4 of the base cannot be taken back: "), "(2 steps)" in said["preview"][0], "again" in said["preview"][0], len(said["preview"])),
                  (True, True, False, 1))
            print("         " + said["preview"][0])
        said = go(run, "dev", {"run": said["run"], "end": "discard"})
        check("... not discarded again", said["report"], "RunStateError: run is rollback_incomplete, cannot discard")
    for how in ("busy", "tab", "odd"):
        run = copy(f"undo-{how}")
        said = go(run, "dev", {"turns": ordinary})
        said = go(run, "dev", {"run": said["run"], "end": "discard", "busy": how != "odd", "no_files": how if how == "odd" else ""}, noisy=True)
        check(f"{how}: it stays", (said["status"], said["again"], said["frozen"], said["automatic"], said["owed"]), ("rollback_incomplete", True, False, False, 0))
        check("... with what came before it", [one["reason"].partition(" — ")[0][:41] for one in said["report"]["skipped"]],
              [said["report"]["skipped"][0]["reason"].partition(" — ")[0][:41]] + ["waits for the sync of this run, which is "] * 2)
        check("... and says why", said["report"]["skipped"][0]["reason"].startswith("undo failed: "), True)
        if how == "busy":
            go(run, "other_run", "awaiting_review")
            refused = go(run, "dev", {"run": said["run"], "end": "discard"})
            check("... not while another run is open", (refused["report"], refused["status"]), ("RunStateError: another run is open (run1), cannot discard", "rollback_incomplete"))
            go(run, "other_run", "")
        if how == "tab":
            go(run, "tab_undo")
        said = go(run, "dev", {"run": said["run"], "end": "discard"})
        check("... discarded again", (said["status"], said["again"], said["frozen"], said["automatic"]), ("rolled_back", False, False, False))
        check("... the world of the twin", differ(undone_changed, world(run)), {})

    print("g) a crash in the sync")
    for point in ("early", "late"):
        for end in ("accept", "discard"):
            run = copy(f"{point}-{end}")
            said = go(run, "dev", {"turns": [[KIOSK]]})
            try:
                dies(run, {"run": said["run"], "turns": [[SYNC]], "dies": point})
            except AssertionError as e:
                check(f"{point}: it dies", str(e), "")
            check(f"{point}: the start of the server", go(run, "boot"), "dropped" if point == "early" else "finished")
            said = go(run, "dev", {"run": said["run"], "end": end})
            check(f"{point}, {end}", (said["status"], said["frozen"], said["owed"], said["automatic"]),
                  ("accepted" if end == "accept" else "rolled_back", False, 0, not (point == "late" and end == "discard")))
            if end == "discard":
                check("... the old world", {key: value for key, value in differ(undone, world(run)).items() if point == "late" or key not in PLAY}, {})
            else:
                check("... with the sync, or without", any('"w1"' in row for row in world(run)["world_props"]), point == "late")

    print("h) the freeze")
    for frozen in (False, True):
        for click in (False, True):
            for end in ("accept", "discard"):
                run = copy(f"freeze-{frozen}-{click}-{end}")
                said = go(run, "dev", {"frozen": frozen, "turns": [[SYNC]], "click": click, "end": end})
                check(f"{'frozen' if frozen else 'running'}, {'clicked' if click else 'not clicked'}, {end}", (said["frozen"], said["owed"]), (frozen or click, 0))

    print("i) everybody else")
    run = copy("others")
    check("refused", go(run, "others"), ["RunOpen"] * 4 + ["run open", 0])

    print("j) hide")
    run = copy("hide", fresh)
    hidden = [("terrain_area", "@base:area"), ("height_area", "@base:hill"), ("world_prop", "@base:lamp"), ("world_light", "@base:light"), ("scenery", "@base:drone"), ("terrain_type", "moss"),
              ("placement", f"P/{HALL}/l1"), ("room_light", "@base:halllight"), ("facade_sign", "@base:sign"), ("place", "@Mill")]
    refused = [("prop", "lamp", "World Dev cannot bring a prop back exactly"), ("room", f"P/{SHED}", "World Dev cannot bring a room back exactly"), ("place", "Q", 'place Q "Quarry" has images or models'),
               ("place", "R", "location R is still named by: demo-two"), ("placement", f"P/{HALL}/l9", "the base does not have placement"), ("placement", f"P/{HALL}/zz", "no placement"),
               ("place", "P", 'place P "Place" holds what only this world has')]
    start = world(run)
    turn = [["hide_base_object", {"kind": kind, "id": ident}] for kind, ident, _ in refused]
    turn += [["hide_base_object", {"kind": kind, "id": ident}] for kind, ident in hidden] + [["hide_base_object", {"kind": "terrain_type", "id": "moss"}], ["list_variant_overrides", {}]]
    said = go(run, "dev", {"turns": [turn]})
    for (kind, ident, expected), line in zip(refused, lines(said["turns"][0])):
        check(f"not {kind} {ident}", line.removeprefix("error: ").startswith(expected), True)
        if not line.removeprefix("error: ").startswith(expected):
            print("         " + line)
    done = said["turns"][0][len(refused):][:len(hidden)]
    for (kind, _), (_, wrote, line) in zip(hidden, done):
        check(f"hidden: {kind}", (wrote, line.partition("\n")[0].endswith(" — hidden here, the base keeps it")), ("write", True))
        if wrote != "write" or not line.partition("\n")[0].endswith("keeps it"):
            print("         " + line)
    again, listed = lines(said["turns"][0])[-2:]
    check("hidden already", again.startswith("error: no terrain_type 'moss' here: it is hidden already"), True)
    # The sign went with its mill: it lies in it, and one line names the mill.
    check("they are listed", re.search(r"hidden (\d+)", listed.splitlines()[0])[1], str(len(hidden) - 1))
    said = go(run, "dev", {"run": said["run"], "end": "discard"})
    check("the discard brings all back", (said["status"], differ(start, world(run))), ("rolled_back", {}))
    for when in ("before", "meanwhile"):
        ok, line, lies, writes = go(copy(f"coin-{when}", fresh), "coin_falls", when)
        check(f"a coin fell {when}: the place stays", (ok, "holds 1 item" in line, lies, writes), (False, True, [1], ["refused"]))
    keep = copy("hidden", fresh)
    go(keep, "dev", {"turns": [turn, [SYNC]], "end": "accept"})
    said = go(keep, "calls", [["list_variant_overrides", {}]])["said"][0][1]
    check("hidden after a sync as well", re.search(r"hidden (\d+)", said.splitlines()[0])[1], str(len(hidden) - 1))

    print("m) delete_created after the sync")
    own = [["location", "@own:location"], ["location", "@own:location:1"], ["terrain", "@own:terrain"], ["height", "@own:height"], ["world_prop", "@own:world_prop"], ["terrain_type", "clay"], ["rule", "@own:rule"]]
    built = [["place_character", {"name": "demo-two", "location_id": "R"}], ["create_location", {"data": {"name": "Hut", "rooms": [{"name": "Den"}]}, "x": 100, "z": 30}],
             next(one for one in build if "Barn" in json.dumps(one)), *(next(one for one in build if one[0] == tool) for tool in ("add_terrain_area", "add_height_area", "place_world_prop", "add_terrain_type")),
             ["add_block_rule", {"name": "No entry", "message": "Closed.", "location_id": "R", "condition": "stamina<10"}]]
    delete = [["delete_created", {"kind": kind, "id": ident}] for kind, ident in own]
    units = {"location": "place", "terrain": "terrain_area", "height": "height_area"}
    give_up = [["reset_to_base", {"kind": units.get(kind, kind), "id": ident}] for kind, ident in own]
    calm = lambda one, two: {key: value for key, value in differ(one, two).items() if key not in PLAY}  # noqa: E731
    run = copy("given-up")
    said = go(run, "dev", {"turns": [[*built, *give_up, SYNC, *delete]], "end": "discard"})
    check("given up, synced", [kind for _, kind, _ in said["turns"][0][:-len(own)]], ["write"] * len(built) + ["read"] * len(own) + ["write"])
    for (kind, _), (_, how, line) in zip(own, said["turns"][0][-len(own):]):
        check(f"gone already: {kind}", (how, "does not exist any more" in line or "cannot be deleted now" in line), ("refused", True))
    check("... the discard leaves nothing", (said["status"], calm(undone, world(run))), ("rolled_back", {}))
    coins = lambda root: sorted(re.findall(r'"item_id": "item_[^"]*", [^{}]*"quantity": (\d+)', "".join(world(root)["locations"])))  # noqa: E731
    for end in ("accept", "discard"):
        run = copy(f"after-{end}")
        said = go(run, "dev", {"turns": [[*built, SYNC, *delete]], "end": end})
        done = dict(zip([(kind, ident) for kind, ident in own], said["turns"][0][-len(own):]))
        hut, barn = done[("location", "@own:location")], done[("location", "@own:location:1")]
        check("the place holds what the sync laid there", (hut[1], "holds 1 item" in hut[2]), ("refused", True))
        check("the place that holds nothing goes", (barn[1], "before the sync" in barn[2]), ("write", True))
        check("the rule stays", (done[("rule", "@own:rule")][1], "before the sync" in done[("rule", "@own:rule")][2]), ("refused", True))
        check("the others go", [done[(kind, ident)][1] for kind, ident in own[2:-1]], ["write"] * 4)
        if end == "discard":
            check("... and the discard is exact", (said["status"], calm(undone, world(run))), ("rolled_back", {}))
        else:
            rows = "".join(world(run)["locations"])
            check("... accepted with all that lay about", (said["status"], '"Hut"' in rows, '"Barn"' in rows, coins(run)), ("accepted", True, False, coins(twin)))

    print("n) the sync of a turn that failed stays")
    run = copy("stays")
    said = go(run, "dev", {"turns": [[KIOSK], [SYNC]], "fail": 1, "busy": 1}, noisy=True)
    check("said in the note", ("the sync stays and the automatic sync is switched off" in said["note"], "was taken back" in said["note"], said["automatic"]), (True, False, False))
    said = go(run, "dev", {"run": said["run"], "end": "discard"})
    check("... and the discard takes it back", (said["status"], differ(undone, world(run))), ("rolled_back", {}))

    print("o) somebody the run put into a place the base deleted")
    run = copy("placed")
    said = go(run, "dev", {"turns": [[["place_character", {"name": "demo-three", "location_id": "Q"}], ["place_character", {"name": "demo-two", "location_id": "R"}], SYNC]]})
    lost = [line for line in said["preview"] if "demo-" in line]
    check("the preview names them", [("demo-three" in line, "does not put them back" in line) for line in lost], [(True, True)])
    said = go(run, "dev", {"run": said["run"], "end": "discard"})
    check("... and so it is", [one["reason"] for one in said["report"]["skipped"] if "demo-" in one["line"]][0][:13], "changed since")

    print("l) media")
    run = copy("media")
    said = go(run, "dev", {"media": True, "turns": [[["update_location", {"id": "P", "patch": {"danger_level": 1}}], SYNC]], "end": "discard"})
    check("what the sync changed queues nothing", (said["rows"], said["status"]), ([], "rolled_back"))
    check("... the world of the twin", differ(undone, world(run)), {})

    print("k) characters")
    settled = copy("settled")
    go(settled, "dev", {"turns": [[CONFLICT, SYNC]], "end": "accept"})
    check("export 5", go(base, "with_people"), 5)
    run, tab = copy("crew"), copy("crew-tab")
    go(run, "release"), go(tab, "release")
    said = go(run, "dev", {"turns": [[SYNC]]})
    check("named", "characters an admin released, now here: demo-new" in lines(said["turns"][0])[0].splitlines(), True)
    check("here", (go(run, "who")["status"]["demo-new"], go(run, "who")["released"]), ("", ["demo-new"]))
    line = [line for line in said["preview"] if "demo-new" in line]
    check("the preview names who came", line, ["demo-new came with this sync: retired, needs a new release"])
    said = go(run, "dev", {"run": said["run"], "end": "discard"})
    go(tab, "sync_and_undo")
    check("retired by the discard, as by the tab", (said["status"], go(run, "who")), ("rolled_back", go(tab, "who")))
    check("... retired", go(run, "who")["status"]["demo-new"], "retired")
    check("... the same world", differ(world(tab, ("variant_characters",)), world(run, ("variant_characters",))), {})
    go(settled, "release")
    old = world(settled)
    said = go(settled, "dev", {"turns": [[SYNC]]})
    synced = world(settled)
    go(settled, "dev", {"run": said["run"], "end": "discard"})
    now = world(settled)
    of_new = lambda one, new: {key: [row for row in said if ("demo-new" in row) == new] if isinstance(said, list) else said for key, said in one.items() if isinstance(said, list) or ("demo-new" in key) == new}  # noqa: E731
    check("everybody else is as before the run", {key: said for key, said in differ(of_new(old, False), of_new(now, False)).items() if said != ([], [])}, {})
    check("... and that is somebody", len(now["characters"]), 4)
    apart_now = differ(of_new(synced, True), of_new(now, True))
    check("... of demo-new only this is new", {table: [{key: (one[key], two[key]) for key in one if one[key] != two[key]} for one, two in zip(*(map(json.loads, side) for side in said))]
                                               for table, said in apart_now.items()}, {"characters": [{"status": ("", "retired")}], "variant_characters": [{"blocked": ("", "release undone")}]})


def dies(root, spec):
    import subprocess
    done = subprocess.run([sys.executable, __file__, "--in", str(root), "dev", json.dumps(spec)], cwd=ROOT, capture_output=True, text=True, timeout=600,
                          env={**{k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)})
    assert done.returncode == DEAD, done.stdout[-2000:] + done.stderr[-3000:]


def main():
    with tempfile.TemporaryDirectory(prefix="wd-variant-sync-") as folder:
        os.environ["ANIMATION_CLIPS_DIR"] = str(Path(folder) / "clips")
        the_world(Path(folder))
    print(f"{len(worlds.FAILURES)} failures" + "".join(f"\n  {label}" for label in worlds.FAILURES))
    return 1 if worlds.FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        root, role, *args = sys.argv[2:]
        from app.core import paths
        paths.init(Path(root))      # open_world does it too; said here for smoke_scripts_storage_lint.py
        if role == "boot":
            from app.core import variant_apply
            args = [variant_apply.recover(Path(root))]
        worlds.open_world(Path(root))
        print("=> " + json.dumps({**worlds.ROLES, **ROLES}[role](Path(root), *args)))
    else:
        sys.exit(main())
