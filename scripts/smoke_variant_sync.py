#!/usr/bin/env python3
"""Smoke: a variant follows its base, and the last sync can be taken back (app/core/variant_sync.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_sync.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4 and its acceptance points (numbers in brackets). A base and a variant in one
temp folder, every step in a process of its own, as two servers would do it. No server runs. All records come from the normal writers.

THE BASE, export 1. Place P at (0, 0): ground, hall (table t1 with 2 keys, lamp l1), shed. Place Q at (100, 0): ground, cell. Place R at (500, 0):
  ground. Props table and lamp, each with a model; the lamp's has a walking surface. Item key. Rule r1 "be kind". Picture P/1.png. chat.top_p is 0.5.
THE VARIANT, filled from it: the same units, nothing in a second plan.
  Then its players: one stands in shed, one in Q's cell, one in the hall. 3 coins (an item only here) lie in shed, 2 in Q's cell, 1 of them made by play.
  And its admin: the hall is called "Our hall", a lamp of its own l9 stands in it. Its config.json holds a secret and a key nobody knows.
THE BASE, export 2: P is called "New place"; the hall is called "Base hall"; new prop bench with a model, standing in the hall; new painted area, viaduct
  and train; the table has another model; 1.png has other bytes, 2.png is new; shed and Q are deleted; world prop w1 (a lamp) is new; the key has a picture text;
  chat.top_p is 0.7.

a) [2] After the sync the variant has: "New place", bench, area, viaduct, train, w1, the table's new model, both pictures; no shed, no Q.
   counts: new 6 (bench, placement of it, area, viaduct, train, w1) + picture 2.png = 7; deleted 2 (shed, Q); conflicts 1 (the hall's name).
   changed 5 (config, the place's name, 1.png, the table's model, the key's text); the plan also names the order of the hall's props: 6.
   [3] "Our hall" and l9 stay. [4] The conflict is in the preview before and after the sync, with its three values. A second sync writes nothing [11].
b) [6] All play tables say the same but for whom and what stood in what is gone: the one in shed stands on P's ground, 3 coins lie there, and what was
   said in shed was said there; nobody knows Q any more; the one in Q is put into their home, on R's ground, and Q's 2 coins lie on the ground of P, which is nearer than R (100 m against 400 m). 1 of them counts as play's.
c) [8] No row, file or time stamp of the base changed; its database was never opened (no access from the variant's process: sqlite3.connect is watched).
d) [12] Every function that starts a job is patched to fail: none was called, and no row says prompt_changed.
e) The GLB with the surface has the time the surface names; the replaced files lie in .variant/undo. Three backups at most.
f) Undo: every unit and every file is as before the sync, byte for byte; coins and 2.png too; the automatic is off. Then nothing is left to undo.
g) Undo after somebody went on: "New place" was renamed again, and a vase was put on the new bench. The name stays and is named; the bench with its
   placement stays, because something of the variant stands on it. Everything else goes back.
h) Refused, with nothing changed (rows, files, freeze): other code (both stamps in the text), another world at the path, no base there,
   an open World Dev run, a full disk while copying, a damaged blob, a file nobody may read.
i) The freeze: a world that was frozen stays frozen, one that was not is not; an admin who freezes it during the sync gets his way.
j) A file that changes between the plan and the rename stays, is reported, and is a conflict afterwards.
k) A rename that fails: committed, reported, a second sync finishes it first.
m) What an admin writes after the first look and what a player lays down after the second is in the plan that counts: three looks.
l) A place whose door leads to a room that is hidden here still composes.
o) [3] A screen, 2 x 1 m, shows OPEN for 6 s and hangs at (20, 5). The variant lets it say SHUT. The base hangs it at (40, 5), turned by 90 degrees, and gives a picture
   12 s: the spec takes that, and the text that describes the screen by itself says both. SHUT stays, with its model and all that was computed with it, the 6 s
   the client is told included. No conflict. Then the base shows SALE and NOW: a conflict about the frames and nothing else; nothing in the variant changes.
   With "take the base" it is the base's screen, model included.
q) Whoever keeps a model keeps motion, size, light and box computed with it. In both worlds the smoke notes them beside the model's hash right after each build;
   later every prop has to show one of these sets. The variant gives five screens of 2 x 1 m, a hologram and lanterns own values, the base changes others:
     one, two, three   frames SHUT and 3 x 2 m; the base shows SALE and NOW: conflict on the frames alone, the size is the variant's own
     four              3 x 2 m; two frames in the base: taken, but the model still has one
     five              a ticker; the base makes it 3 x 2 m
     holo, string      another colour, 9 m long; the base: 2 x 2 m, other colours
   Undo brings every file back byte by byte. Then "take the base": for one first the frames, then the size, for two the other way round. After the first the
   decision is carried out, the model stays and is out of date; after the second all is the base's. For three both at once. The others: their own values.
   Then the admin sets the size of one to 5 x 1 x 2 m by hand and gives that up again: all three sides are those it was built with. The same when the base sets it and takes it back.
   ("#files" is an own version, too, as soon as the base's model is known.)
p) [2] World Dev builds in the base: a mill at (250, 0) with a loft, and a table in it. The model is a list of answers; the run, its tools and its journal are the real
   ones. While the run is open no export is written, and the variant has no mill. Accepted: written on the next tick, and the variant's next tick brings
   it with the ids of the place, the room and the table.
t) A sign and a screen say SHUT here and OPEN in the base, each with a model for it, 2 x 1 m. The base makes both 4 x 2 m: the variant takes the size, keeps its
   models, and notes that their light is the one of 2 x 1 m. An export of such a prop does not say that. The admin changes the text in the prop editor: the
   new model gets the light its size gives. A light dimmed to 0.5 before that stays 0.5.
r) Undo puts things back where they were. A base of its own: P has ground, hall, shed, loft; the lamp has the variants 1 and 2, in this order, so 1 is the default
   model; world prop w1 shows 2. Its export 2: hall and lamp variant 1 are gone, variant 3 is new, w1 shows 3. After the sync the variant says so. The undo
   keeps nothing back: four rooms with the hall in second place, the variants 1 and 2, w1 shows 2.
s) A sync that another version of the program made (another engine stamp stands beside it) is not undone: refused, and status() says why before anybody asks.
   With the own stamp it is undone.
u) Undo brings back what the sync deleted from the props. A base of its own; the prop vase has a model, a chosen one in selection.json, and stands nowhere; place Q has a chosen
   building model and a prompt for its picture. The base deletes vase and Q: counts deleted 2. The undo keeps nothing back: units, files and B as before. An own prop urn, given up with
   "Take the base": deleted 1, and the undo brings it back in the same way.
v) The server that syncs goes on with what the sync wrote. The lamp has the variants 1, 2, 3; an own lamp in Q's cell, an own world prop and the trees along an own area show position 2, so
   variant 3. The base puts them in the order 3, 2: variant 3 is at position 0. Nothing of those three objects is a change of the sync, and yet, in the same process:
   the cell's lamp is at 0, the world props and areas count as changed, and after Q was renamed the lamp still shows 3 and is no own version of anything.
w) Somebody whose place went and who belongs nowhere (no home, no schedule, no bed in this world): demo-four stands in Q, the base deletes Q. The sync names them, and so does homeless()
   until they stand somewhere; demo-two, who has a home, is not named.
n) What a refusal says has one line in de.json, not two: json.load() would take the last one and hide the other.
What an export may not contain: smoke_variant_paths.py. Writers at the same moment and what fails after the commit: smoke_variant_races.py.
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FAILURES = []
SHED, HALL, CELL = "p-shed-1", "p-hall-1", "q-cell-1"
WHO = ("demo-one", "demo-two", "demo-three")


def check(label, actual, expected=True):
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n         got      {actual!r}\n         expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


# --- inside a world: every function here runs in a process of its own ---------------------------------------------------

def open_world(root):
    os.environ.pop("STORAGE_DIR", None)
    from app.core import paths
    paths.init(root)
    paths.init_instance(root.parent / "instance")
    from app.core import config, db
    db.init_schema()
    config.load(root / "config.json")


def glb(text):
    """Bytes that count as a model file; nobody parses them here."""
    return b"glTF" + text.encode() * 50


def put(root, path, content, mtime=None):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content if isinstance(content, bytes) else content.encode())
    if mtime:
        os.utime(target, (mtime, mtime))
    return target


def placed(ident, prop, at=(1.0, 1.0), **more):
    return {"id": ident, "prop_id": prop, "at": list(at), "yaw": 0, **more}


def give_model(root, prop, text, surface=False):
    path = f"props/{prop}/model.glb"
    put(root, path, glb(text), 1_700_000_000)
    if surface:
        size = (root / path).stat().st_size
        put(root, path + ".surface.json", json.dumps({"version": 1, "source": {"name": "model.glb", "size": size, "mtime": 1_700_000_000}, "text": text}))


def save(place):
    from app.models import world
    return world.upsert_location(place, sync_world=False)


def area(ident=""):
    from app.models.terrain import save_area
    save_area({"id": ident, "kind": "grass", "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]]})


def make_base(root):
    from app.core import build_export, props
    from app.models import inventory, rules, world
    for name in ("table", "lamp"):
        props.create_prop(name=name.title(), prop_id=name, width_m=1.0, depth_m=1.0, height_m=1.0)
        give_model(root, name, name, surface=name == "lamp")
    key = inventory.add_item("Key")["id"]
    ground = lambda: {"id": world.GROUND_ROOM_ID, "name": ""}  # noqa: E731
    assert save({"id": "P", "name": "Place", "pos_x": 0.0, "pos_z": 0.0, "background_images": ["1.png"], "rooms": [ground(), {
        "id": HALL, "name": "Hall", "layout": {"x": 0, "y": 0, "w": 6, "d": 4, "props": [placed("t1", "table"), placed("l1", "lamp", (4, 3))]},
        "items": [{"item_id": key, "quantity": 2}]}, {"id": SHED, "name": "Shed", "layout": {"x": 6, "y": 0, "w": 3, "d": 3}}]})
    assert save({"id": "Q", "name": "Quarry", "pos_x": 100.0, "pos_z": 0.0, "rooms": [
        ground(), {"id": CELL, "name": "Cell", "layout": {"x": 0, "y": 0, "w": 3, "d": 3}}]})
    assert save({"id": "R", "name": "Ridge", "pos_x": 500.0, "pos_z": 0.0, "rooms": [ground()]})
    rules.add_rule({"id": "r1", "type": "custom", "text": "be kind", "category": "world"})
    put(root, "world_gallery/P/1.png", "picture one")
    put(root, "world_gallery/Q/9.png", "picture of the quarry")
    put(root, "world_gallery/P/prompts.json", json.dumps({"1.png": "a house"}))
    put(root, "config.json", json.dumps({"chat": {"top_p": 0.5}}))
    return build_export.write_export()["number"]


def change_base(root):
    from app.core import build_export, props
    from app.models import inventory, scenery, world, world_props
    props.create_prop(name="Bench", prop_id="bench", width_m=1.0, depth_m=0.5, height_m=0.5)
    give_model(root, "bench", "bench", surface=True)
    give_model(root, "table", "another table")
    place = world.get_location_by_id("P")
    place["name"] = "New place"
    place["rooms"] = [r for r in place["rooms"] if r["id"] != SHED]
    hall = next(r for r in place["rooms"] if r["id"] == HALL)
    hall["name"] = "Base hall"
    hall["layout"]["props"].append(placed("b1", "bench", (2, 3)))
    assert save(place)
    assert world.delete_location_row("Q")
    shutil.rmtree(root / "world_gallery/Q")
    area()
    via = scenery.save_scenery({"kind": "viaduct", "spec": {"path": [[0, 50], [200, 50]], "deck_height_m": 6, "width_m": 5, "pillar_spacing_m": 20,
                                                            "pillar_size_m": 1, "style": sorted(__import__("app.core.viaduct", fromlist=["x"]).STYLES)[0]}})["id"]
    scenery.save_scenery({"kind": "train_line", "spec": {"viaduct_id": via, "interval_s": 60, "length_cars": 2, "speed_mps": 15, "direction": "forward"}})
    world_props.save_world_prop({"id": "w1", "prop_id": "lamp", "x": 30.0, "z": 5.0, "yaw_deg": 0.0, "offset_y": 0.0})
    put(root, "world_gallery/P/1.png", "picture one, painted over")
    put(root, "world_gallery/P/2.png", "picture two")
    assert inventory.update_item("item_key", {"prompt_fragment": "a brass key"})
    put(root, "config.json", json.dumps({"chat": {"top_p": 0.7}}))
    return build_export.write_export()["number"]


def write_export(root):
    from app.core import build_export
    return build_export.write_export()["number"]


def fill(root):
    from app.core import variant_sync
    return variant_sync.fill()


def play(root):
    """What the players and the admin of the variant do."""
    from app.core.db import transaction
    from app.models import character, inventory, world
    coin = inventory.add_item("Coin")["id"]
    for name, (place, room) in zip(WHO, (("P", SHED), ("Q", CELL), ("P", HALL))):
        assert character.save_character_profile(name, {"name": name, "age": 30, "template": "human-default"}, create_new=True)
        character.save_character_current_location(name, place)
        character.save_character_current_room(name, room)
    config = character.get_character_config(WHO[1])
    assert character.save_character_config(WHO[1], {**config, "home_location": "R", "home_room": "__ground__"})
    assert inventory.add_item_to_room("P", SHED, coin, 3) and inventory.add_item_to_room("Q", CELL, coin, 2, play_quantity=1)
    with transaction() as conn:
        conn.execute("INSERT INTO chat_messages (character_name, partner, ts, role, content) VALUES (?, ?, '2026-01-01T00:00:00+00:00', 'user', 'hello')", WHO[:2])
    place = world.get_location_by_id("P")
    hall = next(r for r in place["rooms"] if r["id"] == HALL)
    hall["name"] = "Our hall"
    hall["layout"]["props"].append(placed("l9", "lamp", (5, 1)))
    assert save(place)
    config = json.loads((root / "config.json").read_text())
    put(root, "config.json", json.dumps({"chat": {**config["chat"], "password": "zz-secret"}, "zz_root": "stays"}))
    return coin


def no_jobs():
    """Patch what starts a job; the list of what was called anyway."""
    called = []

    def refuse(name):
        def fail(*args, **kwargs):
            called.append(name)
            raise AssertionError(f"{name} was called")
        return fail
    from app.core import llm_queue, llm_router, provider_manager, provider_queue, task_queue
    from app.imagegen import service
    for owner in (*(c for m in (llm_queue, provider_manager, provider_queue, task_queue) for c in vars(m).values() if isinstance(c, type) and c.__module__ == m.__name__),
                  *(c for c in vars(service).values() if isinstance(c, type) and c.__module__ == service.__name__), llm_router):
        for name in ("submit", "submit_gpu_task", "run_on_backend_channel", "llm_call"):
            if name in vars(owner):
                setattr(owner, name, refuse(f"{owner.__name__}.{name}"))
    return called


def sync(root):
    """With every job starter broken and every database that is opened noted."""
    called = no_jobs()
    opened, connect = [], sqlite3.connect

    def watched(path, *args, **kwargs):
        opened.append(str(path))
        return connect(path, *args, **kwargs)
    sqlite3.connect = watched
    from app.core import variant_sync
    before = variant_sync.preview()
    result = variant_sync.sync()
    after, state = variant_sync.preview(), variant_sync.status()
    from app.core import config
    return {"top_p": config.get("chat.top_p"), "before": before, "result": result, "after": after, "status": state, "called": called, "opened": sorted(set(opened))}


def again(root):
    from app.core import variant_sync
    return variant_sync.sync()


def undo(root):
    from app.core import variant_sync, variant_undo
    called = no_jobs()
    out = {"result": variant_undo.undo(), "automatic": variant_sync.automatic(), "called": called}
    try:
        variant_undo.undo()
        out["again"] = "done"
    except variant_sync.NothingToUndo as e:
        out["again"] = str(e)
    return out


def go_on(root):
    """An admin works on what came with the sync."""
    from app.models import world
    place = world.get_location_by_id("P")
    place["name"] = "Mine"
    next(r for r in place["rooms"] if r["id"] == HALL)["layout"]["props"].append(placed("v9", "lamp", (2, 3), on="b1"))
    assert save(place)


def refused(root, how=""):
    """Run a sync that must fail; what it says and which state it leaves."""
    from app.core import variant_apply, variant_sync, world_dev_runs
    from app.core.db import get_connection, transaction
    from app.models.world import is_world_frozen
    if how == "disk":
        def full(source, target, sha256):
            target.write_bytes(b"half")
            raise OSError(28, "No space left on device")
        variant_apply.copy_checked = full
    if how == "backup":
        def full_backup(folder, sync_id):
            raise OSError(28, "No space left on device")
        variant_apply.backup = full_backup
    if how == "run":
        with transaction() as conn:
            conn.execute("INSERT INTO world_dev_runs (id, status, created_at) VALUES ('run1', 'awaiting_review', '2026-01-01')")
    try:
        said = ("no error", str(variant_sync.sync()))
    except Exception as e:  # noqa: BLE001 — that is what is asked
        said = (type(e).__name__, str(e))
    if how == "run":
        assert world_dev_runs.open_run()
        with transaction() as conn:
            conn.execute("DELETE FROM world_dev_runs")
    owed = get_connection().execute("SELECT COUNT(*) FROM variant_syncs WHERE was_frozen IS NOT NULL OR status='staging'").fetchone()[0]
    return {"error": said[0], "text": said[1], "frozen": is_world_frozen(), "owed": owed, "staging": list_dir(root / ".variant/staging"),
            "partial": [p.name for p in (root / ".variant").rglob("*.partial")]}


def list_dir(folder):
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def freeze(root, how):
    """A sync in a frozen world, in one that is not, and with an admin who clicks in the middle."""
    from app.core import variant_apply, variant_sync, world_ops
    from app.models.world import is_world_frozen, set_world_frozen
    set_world_frozen(how in ("frozen", "thaws"))
    seen, copy = [], variant_apply.backup

    def looked(folder, sync_id):
        seen.append(is_world_frozen())
        if how in ("freezes", "thaws"):
            (world_ops.freeze_world if how == "freezes" else world_ops.unfreeze_world)()
        return copy(folder, sync_id)
    variant_apply.backup = looked
    written = variant_sync.sync()["written"]
    out = [written, seen, is_world_frozen()]
    set_world_frozen(False)
    return out


def meanwhile(root):
    """Somebody without a gate changes a picture after the second plan."""
    from app.core import variant_apply, variant_sync
    place_files = variant_apply.place_files

    def late(conn, folder, sync_id):
        put(root, "world_gallery/P/1.png", "changed in between")
        return place_files(conn, folder, sync_id)
    variant_apply.place_files = late
    result = variant_sync.sync()
    return {"result": result, "conflicts": [i for i in variant_sync.preview()["items"] if i["change"] == "conflict"]}


def busy(root):
    """An admin renames the place after the first look, a player lays a coin down after the second."""
    from app.core import variant_apply, variant_sync
    from app.models import inventory, world
    copy, stage, calls = variant_apply.backup, variant_apply.Staging.stage, []

    def renamed(folder, sync_id):
        place = world.get_location_by_id("P")
        place["name"] = "Meanwhile"
        assert save(place)
        return copy(folder, sync_id)

    def laid(self, ops):
        calls.append(len(ops))
        if len(calls) == 2:
            assert inventory.add_item_to_room("P", HALL, "item_coin", 1)
        return stage(self, ops)
    variant_apply.backup, variant_apply.Staging.stage = renamed, laid
    return {"result": variant_sync.sync(), "looks": len(calls), "conflicts": sorted(i["id"] for i in variant_sync.preview()["items"] if i["change"] == "conflict")}


def broken_rename(root):
    from app.core import variant_apply, variant_sync
    replace, count = os.replace, []

    def failing(source, target, **kwargs):
        if "/.variant/staging/" in str(source) and not Path(source).name.startswith("."):
            count.append(target)
            if len(count) == 2:
                raise OSError(5, "Input/output error")
        return replace(source, target, **kwargs)
    variant_apply.os.replace = failing
    first = variant_sync.sync()
    between = variant_sync.status()
    # still broken: no other sync starts
    count.clear()
    count.append("one before")
    try:
        variant_sync.sync()
        busy = "ran"
    except variant_sync.SyncBusy as e:
        busy = str(e)
    variant_apply.os.replace = replace
    second = variant_sync.sync()
    return {"first": first, "between": between, "busy": busy, "second": second, "status": variant_sync.status()}


def hidden_room(root):
    """The base gets a door to a room this variant has deleted; the place still composes."""
    from app.core import scene_recipe, variant_sync
    from app.models import world
    result = variant_sync.sync()
    place = world.get_location_by_id("P")
    doors = [o.get("to") for r in place["rooms"] for o in (r.get("layout") or {}).get("openings") or []]
    scene = scene_recipe.compose_scene(place) if hasattr(scene_recipe, "compose_scene") else scene_recipe.compose(place)
    return {"written": result["written"], "rooms": [r["id"] for r in place["rooms"]], "doors": doors, "scene": bool(scene)}


def delete_shed(root):
    from app.models import world
    place = world.get_location_by_id("P")
    place["rooms"] = [r for r in place["rooms"] if r["id"] != SHED]
    assert save(place)


def door_to_shed(root):
    from app.models import world
    place = world.get_location_by_id("P")
    next(r for r in place["rooms"] if r["id"] == HALL)["layout"]["openings"] = [{"type": "door", "wall": "e", "at": 1.0, "width": 1.0, "to": SHED}]
    assert save(place)
    return write_export(root)


def rename_place(root, name):
    from app.models import world
    place = world.get_location_by_id("R")
    place["name"] = name
    assert save(place)
    put(root, "world_gallery/R/1.png", f"picture of {name}")
    return write_export(root)


def world_state(root):
    """What the variant looks like now."""
    from app.core.db import get_connection
    from app.core.variant_plan import read_world
    from app.models import world
    read = read_world(get_connection(), root)
    places = {p["id"]: p for p in world.list_locations()}
    rows = get_connection().execute
    return {
        "places": {i: p["name"] for i, p in places.items()},
        "rooms": {i: {r["id"]: r.get("name") for r in p["rooms"]} for i, p in places.items()},
        "hall": sorted(x["id"] for r in places["P"]["rooms"] if r["id"] == HALL for x in r["layout"]["props"]),
        "lying": {f"{i}/{r['id']}": {e["item_id"]: [e.get("quantity", 1), e.get("play_quantity", 0)] for e in r.get("items") or []}
                  for i, p in places.items() for r in p["rooms"] if r.get("items")},
        "standing": {n: [l or "", r or ""] for n, l, r in rows("SELECT character_name, current_location, current_room FROM character_state").fetchall()},
        "scenery": sorted(k for k, in rows("SELECT kind FROM scenery").fetchall()), "areas": rows("SELECT COUNT(*) FROM terrain_areas").fetchone()[0],
        "world_props": sorted(k for k, in rows("SELECT id FROM world_props").fetchall()),
        "prompt_changed": rows("SELECT COUNT(*) FROM locations WHERE meta LIKE '%prompt_changed\": true%'").fetchone()[0],
        "units": sorted([json.dumps([u, v], sort_keys=True, default=str) for u, v in read.units.items()]), "files": dict(sorted(read.on_disk.items()))}


def surface_time(root, prop):
    from app.core import model_surface
    model = root / f"props/{prop}/model.glb"
    return [int(model.stat().st_mtime), model_surface._source_of(model) == json.loads((root / f"props/{prop}/model.glb.surface.json").read_text())["source"]]


def make_screen(root):
    from app.core import motion_props
    from app.models import world_props
    motion_props.create("Wall screen", "screen", motion_props.check_screen({"size_m": [2, 1], "interval_s": 6, "frames": [{"text": "OPEN", "colors": ["#ff0000"]}]}), prop_id="screen")
    world_props.save_world_prop({"id": "W1", "prop_id": "screen", "x": 20.0, "z": 5.0, "yaw_deg": 0.0, "offset_y": 2.0})
    return write_export(root)


def set_screen(root, changes, x=""):
    """The admin edits the screen as the prop editor does; ``x`` moves it as well."""
    from app.core import motion_props
    from app.models import world_props
    spec = motion_props.of_prop("screen")[1]
    motion_props.store("screen", "screen", motion_props.check_screen({**spec, **json.loads(changes)}))
    if x:
        world_props.save_world_prop({"id": "W1", "prop_id": "screen", "x": float(x), "z": 5.0, "yaw_deg": 90.0, "offset_y": 2.0})
    return True


def screen_state(root):
    from app.core import motion_props, props, variant, variant_sync
    from app.models import world_props
    entry = props._variant_list(props.read_sidecar("screen", read_only=True))[0]
    row = next(p for p in world_props.list_world_props() if p["id"] == "W1")
    return {"at": [row["x"], row["z"], row["yaw_deg"]], "frames": [f["text"] for f in entry["screen"]["frames"]], "interval": entry["screen"]["interval_s"],
            "motion": [entry["motion"]["interval_s"], entry["motion"]["colors"]], "text": entry.get("description"),
            "built": motion_props.build("screen", "screen", entry["screen"])["motion"] == entry["motion"],
            "models": sorted(hashlib.sha256(p.read_bytes()).hexdigest() for p in (root / "props/screen").glob("*.glb")),
            "conflicts": sorted([i["kind"], *sorted(i["fields"])] for i in variant_sync.preview()["items"] if i["change"] == "conflict") if variant.is_variant() else []}


def take_the_base(root, prop, lists="conflict"):
    """The admin chooses "Take the base" for this prop, in these lists of the page. The fields it was about, what did not go through, what is stale."""
    from app.core import variant_page, variant_sync
    from app.core.variant_decide import parse
    look = variant_page.look_ahead()
    found = {change: [row for row in variant_page.rows(look["token"], change)["rows"] if row["id"].split("/")[0] == prop] for change in lists.split(",")}
    said = variant_sync.sync(parse([{"change": change, "kind": row["kind"], "id": row["id"], "take": "base", "mark": row["mark"]}
                                    for change, rows in found.items() for row in rows]))
    stale = variant_page.look_back()
    stale = [row["id"].split("/")[0] for row in variant_page.rows(stale["token"], "stale_media")["rows"]]
    return [sorted(v["field"] for rows in found.values() for row in rows for v in row["values"]), said["open"], prop in stale]


#: What smoke o) builds, for section q): prop -> kind and spec.
BUILT = {**{name: ["screen", {"size_m": [2, 1], "frames": [{"text": "OPEN", "colors": ["#ff0000"]}]}] for name in ("one", "two", "three", "four", "five")},
         "holo": ["hologram", {"size_m": [1, 1], "source": {"glyph": "bowl"}, "color": "#33d6ff"}],
         "string": ["effect", {"effect": "lanterns", "length_m": 6, "colors": ["#ff4a2a"]}]}


def build_these(root, changes):
    """Make the props of BUILT, or change the spec of some: {prop: changes}."""
    from app.core import motion_props
    for prop, change in json.loads(changes).items():
        kind, spec = motion_props.of_prop(prop) or BUILT[prop]
        spec = getattr(motion_props, f"check_{kind}")({**spec, **change})
        motion_props.store(prop, kind, spec) if motion_props.of_prop(prop) else motion_props.create(prop, kind, spec, prop_id=prop)
    return built_state(root)


def built_state(root):
    """Per prop: its spec, and the hash of the chosen model with everything that was computed with it."""
    from app.core import motion_props, props
    out = {}
    for prop in BUILT:
        entry = props._variant_list(props.read_sidecar(prop, read_only=True))[0]
        model = props.model_path(prop)
        out[prop] = [motion_props.of_prop(prop)[1], [hashlib.sha256(model.read_bytes()).hexdigest(), entry["motion"], entry["width_m"], entry["height_m"],
                                                     entry["depth_m"], entry.get("light"), props.read_sidecar(prop, read_only=True).get("bbox")]]
    return out


def set_size(root, prop, *size):
    """The admin sets width, depth and height by hand; without them: as it was built."""
    from app.core import motion_props, props
    size = size or [motion_props.build(prop, *motion_props.of_prop(prop))["dims"][name] for name in ("width_m", "depth_m", "height_m")]
    assert props.set_variant_dims(prop, 0, dict(zip(("width_m", "depth_m", "height_m"), map(float, size))))


def conflicts_of_props(root):
    from app.core import variant_sync
    return {i["id"].split("/")[0]: sorted(i["fields"]) for i in variant_sync.preview()["items"] if i["change"] == "conflict" and i["id"].split("/")[0] in BUILT}


def bytes_of_props(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((root / "props").rglob("*")) if p.is_file() and p.name.split("/")[-1][0] != "."}


def dev_manager(replies):
    """The run state machine with a model that says these replies, one per step."""
    from app.core import world_dev_agent
    from app.core.llm_client import LLMChunk

    class Model:
        async def astream(self, messages):
            reply = replies.pop(0)
            yield LLMChunk(content=reply() if callable(reply) else reply)

    async def active(model):
        return ""
    world_dev_agent._chat_active, world_dev_agent._chat_done = active, lambda task_id: None
    manager = world_dev_agent.RunManager()
    manager.llm_factory = lambda model, provider, max_tokens: (Model(), None)
    return manager


def dev_build(root):
    """World Dev builds a mill with a loft and a table in it. The run stays open."""
    import asyncio
    from app.core import build_export, world_dev_runs
    from app.models import world

    def call(tool, args):
        return f'<tool name="{tool}">{json.dumps(args)}</tool>'

    def mill():
        place = next(p for p in world.list_locations() if p["name"] == "Mill")
        return place["id"], next(r["id"] for r in place["rooms"] if r.get("name") == "Loft")

    def plan():
        place, loft = mill()
        return call("set_room_layout", {"location_id": place, "layout": {"rooms": [{"id": loft, "x": -3, "y": -2, "w": 6, "d": 4}]}})

    def table():
        place, loft = mill()
        return call("place_room_prop", {"location_id": place, "room_id": loft, "prop_id": "table", "x": 2, "z": 2})
    manager = dev_manager([call("create_location", {"data": {"name": "Mill", "rooms": [{"name": "Loft"}]}, "x": 250, "z": 0}), plan, table, "The mill stands."])

    async def turn():
        run_id = await manager.start("build a mill", "a model", "a provider", "u1", media_enabled=False)
        for _ in range(1000):
            if world_dev_runs.get_run(run_id)["status"] != "running" and not manager.is_busy(run_id):
                return run_id
            await asyncio.sleep(0.02)
        raise AssertionError("the run does not end")
    run_id = asyncio.run(turn())
    number = build_export.current_number(root)
    return {"run": run_id, "status": world_dev_runs.get_run(run_id)["status"], "steps": [s.get("line") for s in world_dev_runs.steps(run_id)],
            "ticks": [build_export.tick() for _ in range(3)], "same number": build_export.current_number(root) == number}


def dev_accept(root, run_id):
    import asyncio
    from app.core import build_export, world_dev_runs
    asyncio.run(dev_manager([]).accept(run_id))
    return [world_dev_runs.get_run(run_id)["status"], build_export.tick()]


def follow(root):
    from app.core import variant_sync
    return variant_sync.tick()


def named_place(root, name):
    from app.models import world
    return next(([p["id"], p["pos_x"], sorted((r["name"], r["id"], [(x["id"], x["prop_id"], x["at"]) for x in (r.get("layout") or {}).get("props") or []]) for r in p["rooms"])]
                 for p in world.list_locations() if p["name"] == name), None)


def lamp_variants(root, *numbers):
    """The prop lamp with these variants, in this order; each has a model file of its own."""
    path = root / "props/lamp/sidecar.json"
    said = json.loads(path.read_text())
    said["model_variants"] = [{"uid": f"{n * 8}-{n * 4}-4{n * 3}-8{n * 3}-{n * 12}", "stem": "model" if n == "1" else f"model-v{n}", "active": True} for n in numbers]
    path.write_text(json.dumps(said))
    for n in "123":
        file = root / ("props/lamp/model.glb" if n == "1" else f"props/lamp/model-v{n}.glb")
        put(root, file.relative_to(root), glb(f"lamp {n}")) if n in numbers else file.unlink(missing_ok=True)


def make_lane(root):
    from app.models import world, world_props
    make_base(root)
    lamp_variants(root, "1", "2")
    place = world.get_location_by_id("P")
    place["rooms"].append({"id": "p-loft-1", "name": "Loft", "layout": {"x": 9, "y": 0, "w": 3, "d": 3}})
    assert save(place)
    world_props.save_world_prop({"id": "w1", "prop_id": "lamp", "x": 20.0, "z": 5.0, "yaw_deg": 0.0, "offset_y": 0.0, "variant": 1})
    return write_export(root)


def change_lane(root):
    from app.models import world, world_props
    lamp_variants(root, "2", "3")
    world_props.save_world_prop({"id": "w1", "prop_id": "lamp", "x": 20.0, "z": 5.0, "yaw_deg": 0.0, "offset_y": 0.0, "variant": 1})
    place = world.get_location_by_id("P")
    place["rooms"] = [r for r in place["rooms"] if r["id"] != HALL]
    assert save(place)
    return write_export(root)


def lane_state(root):
    """The rooms of P and the variants of the lamp, in their order, and which of them w1 shows."""
    from app.models import world, world_props
    variants = [v["uid"][0] for v in json.loads((root / "props/lamp/sidecar.json").read_text())["model_variants"]]
    row = next(p for p in world_props.list_world_props() if p["id"] == "w1")
    return [[r["id"] for r in world.get_location_by_id("P")["rooms"]], variants, variants[row["variant"]]]


def make_store(root):
    """A prop nobody uses, and a place with models and pictures, with all files several objects share."""
    make_base(root)
    unused(root, "vase")
    put(root, "locations/Q/model3d/building.glb", glb("a quarry"))
    put(root, "locations/Q/model3d/selection.json", json.dumps({"building": {"full": "building.glb"}}))
    put(root, "world_gallery/Q/prompts.json", json.dumps({"9.png": "a quarry"}))
    return write_export(root)


def unused(root, prop):
    from app.core import props
    props.create_prop(name=prop.title(), prop_id=prop, width_m=1.0, depth_m=1.0, height_m=1.0)
    give_model(root, prop, prop)
    put(root, f"props/{prop}/selection.json", json.dumps({"model": {"full": "model.glb"}}))


def clear_store(root):
    from app.core import props
    from app.models import world
    assert props.delete_prop("vase") and world.delete_location_row("Q")
    for part in ("world_gallery/Q", "locations/Q"):
        shutil.rmtree(root / part)
    return write_export(root)


def order_lamps(root, *numbers):
    lamp_variants(root, *numbers)
    path = root / "props/lamp/sidecar.json"
    said = json.loads(path.read_text())
    for entry in said["model_variants"]:        # a reader fills in a size that is missing, and that would be an own version
        entry.update(width_m=1.0, depth_m=1.0, height_m=1.0)
    path.write_text(json.dumps(said))
    return write_export(root)


def show_third(root):
    """Three own objects that show the lamp's variant at position 2."""
    from app.models import terrain, world, world_props
    place = world.get_location_by_id("Q")
    next(r for r in place["rooms"] if r["id"] == CELL)["layout"]["props"] = [placed("v9", "lamp", variant=2)]
    assert save(place)
    world_props.save_world_prop({"id": "w9", "prop_id": "lamp", "x": 20.0, "z": 5.0, "yaw_deg": 0.0, "offset_y": 0.0, "variant": 2})
    terrain.save_area({"id": "a9", "kind": "grass", "polygon": [[0, 0], [10, 0], [10, 10]], "meta": {"scatter": [{"model": "/assets/props/lamp/model", "variant": 2, "density": 0.1}]}})


def goes_on(root):
    """Sync, and work on in the same process."""
    from app.core import props, variant_sync
    from app.models import terrain, world, world_props

    def shown():
        entry = next(r for r in world.get_location_by_id("Q")["rooms"] if r["id"] == CELL)["layout"]["props"][0]
        return [entry["variant"], *(props.variant_uid_of("lamp", one["variant"])[0] for one in props.active_variant_tiers("lamp")[entry["variant"]:][:1])]
    before, numbers = shown(), (world_props.world_props_generation(), terrain.terrain_generation())
    changed = variant_sync.sync()["counts"]["changed"]
    out = [before, changed, shown(), [now > was for now, was in zip((world_props.world_props_generation(), terrain.terrain_generation()), numbers)]]
    place = world.get_location_by_id("Q")
    place["name"] = "Pit"
    assert save(place)
    said = variant_sync.preview()
    return [*out, shown(), sorted({(i["kind"], *i["fields"]) for i in said["items"] if i["change"] == "own"})]


def undo_later(root):
    """Undo a sync another version of the program made, then the same one as our own."""
    from app.core import variant_sync, variant_undo
    from app.core.db import get_connection, transaction
    engine = get_connection().execute("SELECT engine FROM variant_syncs ORDER BY id DESC LIMIT 1").fetchone()[0]
    out = []
    for stamp in (json.dumps({"schema_version": 17, "fingerprint": "f" * 64}), engine):
        with transaction() as conn:
            conn.execute("UPDATE variant_syncs SET engine=? WHERE action='sync'", (stamp,))
        problem = variant_sync.status()["undo_problem"]
        try:
            out.append([bool(problem), variant_undo.undo()["kept"]])
        except variant_sync.NothingToUndo as e:
            out.append([bool(problem), type(e).__name__])
    return out


def edit_as_admin(root, kind, prop, changes):
    """Save the sign or screen in the prop editor, by its route: what its light is, and what the spec it has now gives by itself."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.core import motion_props, sign_props
    from app.core.auth_dependency import require_admin
    from app.routes.prop_variants import router
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_admin] = lambda: {"role": "admin"}
    spec = {**(sign_props.signs(prop)[0] if kind == "sign" else motion_props.of_prop(prop)[1]), **json.loads(changes)}
    said = TestClient(app).put(f"/world/props/{prop}/variants/0/" + ("sign" if kind == "sign" else "motion"), json=spec if kind == "sign" else {"kind": kind, "spec": spec})
    assert said.status_code == 200, said.text
    return light_of(root, kind, prop)


def lodger(root):
    from app.models import character
    assert character.save_character_profile("demo-four", {"name": "demo-four", "age": 30, "template": "human-default"}, create_new=True)
    character.save_character_current_location("demo-four", "Q")
    character.save_character_current_room("demo-four", CELL)


def evicted(root):
    """Who is named by the sync, afterwards, and once they stand in R."""
    from app.core import variant_sync
    from app.models import character
    said = variant_sync.sync().get("homeless")
    after = variant_sync.homeless()
    character.save_character_current_location("demo-four", "R")
    return [said, after, variant_sync.homeless()]


def light_of(root, kind, prop):
    from app.core import motion_props, props, sign_mesh, sign_props
    spec = sign_props.signs(prop)[0] if kind == "sign" else motion_props.of_prop(prop)[1]
    made = sign_mesh.build(spec) if kind == "sign" else motion_props.build(prop, kind, spec)
    entry = props._variant_list(props.read_sidecar(prop, read_only=True))[0]
    return {"light": entry.get("light"), "computed": sign_props.final_light(spec, made["light"]), "noted": "model_facts" in entry}


def dim(root, prop, intensity):
    from app.core import props
    return bool(props.set_variant_light(prop, 0, {**props.variant_light(prop, 0), "intensity": float(intensity)}))


def make_sign(root, changes="{}"):
    from app.core import sign_props
    spec = sign_props.check_spec({"text": "OPEN", "size_m": [2, 1], "colors": ["#ff0000"], **json.loads(changes)})
    if sign_props.signs("neon"):
        sign_props.store("neon", 0, spec)
    else:
        sign_props.create("Neon", [spec], prop_id="neon")
    return True


def packed(root, prop):
    """The records of this prop in an export of its own, as they travel."""
    import io
    import zipfile
    from app.core import content_io
    with zipfile.ZipFile(io.BytesIO(content_io.export_prop_to_zip(prop))) as pack:
        return ["model_facts" in entry for entry in json.loads(pack.read("files/sidecar.json"))["model_variants"]]


def settle_badly(root):
    """The places cannot be read: that is one step, and the others are done."""
    from app.core import variant_characters, variant_sync
    from app.models import world
    placed = []
    variant_characters.place_quietly = placed.append

    def broken(ident):
        raise OSError("demo")
    world.get_location_by_id = broken
    return variant_sync._settle_people(variant_sync._Settling({"Q"}, ["Demo"], set(), set())), placed


ROLES = {f.__name__: f for f in (lodger, evicted, settle_badly, edit_as_admin, light_of, dim, make_sign, packed, make_lane, change_lane, lane_state, make_store, unused, clear_store, order_lamps, show_third, goes_on, undo_later, make_base, change_base, write_export, fill, play, sync, again, undo, go_on, refused, freeze, meanwhile, busy, broken_rename,
                                 hidden_room, delete_shed, door_to_shed, rename_place, world_state, surface_time, make_screen, set_screen, screen_state, take_the_base, build_these, built_state, set_size, conflicts_of_props, bytes_of_props,
                                 dev_build, dev_accept, follow, named_place)}


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, *args, script=__file__, noisy=False):
    """``noisy``: errors in the log are what this role is about."""
    done = subprocess.run([sys.executable, script, "--in", str(root), role, *args], cwd=ROOT, capture_output=True, text=True, timeout=600,
                          env={**{k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)})
    lines = [line for line in done.stdout.splitlines() if line.startswith("=> ")]
    if done.returncode or not lines:
        raise SystemExit(f"{role} in {root.name} failed ({done.returncode})\n{done.stdout[-3000:]}\n{done.stderr[-6000:]}")
    for line in done.stdout.splitlines() + done.stderr.splitlines():
        if " ERROR " in line and role != "broken_rename" and not noisy:
            check(f"{role}: no error in the log", line, "")
    return json.loads(lines[-1][3:])


def tables(root, keep=lambda name: True):
    """Table -> its rows, of a world nobody has open."""
    conn = sqlite3.connect(root / "world.db")
    try:
        names = [n for n, in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
        return {n: sorted(map(repr, conn.execute(f'SELECT * FROM "{n}"').fetchall())) for n in names if keep(n)}
    finally:
        conn.close()


def files(root, but=(".variant", "world.db", "world.db-wal", "world.db-shm", "logs", ".cache", "task_queue.db", "instance")):
    return {p.relative_to(root).as_posix(): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file() and p.relative_to(root).parts[0] not in but}


def meaning(root, path):
    data = (root / path).read_bytes()
    return json.loads(data) if path.endswith(".json") else hashlib.sha256(data).hexdigest()


def only_in(one, two, but="\0"):
    one, two = ({str(x) for x in side if but not in str(x)} for side in (one, two))
    return sorted(one - two), sorted(two - one)


def knows(root):
    """Name -> (the places the character knows, everything else in its row)."""
    conn = sqlite3.connect(root / "world.db")
    conn.row_factory = sqlite3.Row
    out = {}
    for row in map(dict, conn.execute("SELECT * FROM characters").fetchall()):
        config = json.loads(row.pop("config_json"))
        out[row["name"]] = (config.pop("known_locations", []), config, {k: v for k, v in row.items() if k != "updated_at"})
    conn.close()
    return out


def no_play(name):
    from app.core import world_partition as partition
    return partition.side_of_table(name) in (partition.PLAY, partition.CHARACTER) and not name.startswith("variant_") and name != "world_kv"


def new_variant(folder, base, name, world_id):
    root = folder / name
    root.mkdir()
    (root / "variant.json").write_text(json.dumps({"base": str(base), "base_id": world_id, "name": name, "created_at": "2026-01-01T00:00:00+00:00"}))
    return root


def copy_world(source, name):
    target = source.parent / name
    shutil.copytree(source, target)
    return target


def main():
    with tempfile.TemporaryDirectory(prefix="variant-sync-") as folder:
        folder = Path(folder)
        base = folder / "base"
        base.mkdir()
        run(base, "make_base")
        world_id = json.loads((base / "build_export/world.json").read_text())["id"]

        print("the new variant")
        mine = new_variant(folder, base, "mine", world_id)
        filled = run(mine, "fill")
        check("b) one step of the settling fails, the others are done", run(mine, "settle_badly", noisy=True), [False, ["Demo"]])
        first, there = run(mine, "world_state"), run(base, "world_state")
        check("the same units as the base", first["units"], there["units"])
        check("the same files; JSON may be laid out otherwise", {p: meaning(mine, p) for p in first["files"]}, {p: meaning(base, p) for p in there["files"]})
        check("its number and what is new: 3 places, 2 props, item, rule", (filled["number"], filled["written"], filled["counts"]["new"]), (1, True, 7))
        check("nothing to do in a second one", run(mine, "again")["written"], False)
        coin = run(mine, "play")
        key = next(i for i in first["lying"][f"P/{HALL}"])

        print("a) to e) the sync")
        check("export 2", run(base, "change_base"), 2)
        untouched = copy_world(mine, "untouched")
        known_before, base_known = knows(mine), tables(mine)["variant_base"]
        documents_before = {p: meaning(mine, p) for p in run(mine, "world_state")["files"] if p.endswith(".json")}
        base_before, state_before, play_before = (tables(base), files(base)), run(mine, "world_state"), tables(mine, no_play)
        out = run(mine, "sync")
        state = run(mine, "world_state")
        counts = out["result"]["counts"]
        check("a) [2] what came", (state["places"], state["scenery"], state["areas"], state["world_props"]),
              ({"P": "New place", "R": "Ridge"}, ["train_line", "viaduct"], 1, ["w1"]))
        check("a) [2] the table's model and the pictures are the base's", {p: state["files"].get(p) for p in ("props/table/model.glb", "props/bench/model.glb",
              "world_gallery/P/1.png", "world_gallery/P/2.png", "world_gallery/Q/9.png")}, {p: hashlib.sha256((base / p).read_bytes()).hexdigest() if (base / p).exists()
              else None for p in ("props/table/model.glb", "props/bench/model.glb", "world_gallery/P/1.png", "world_gallery/P/2.png", "world_gallery/Q/9.png")})
        check("a) [2] config.json: the base's value, and what only this file has", json.loads((mine / "config.json").read_text()),
              {"chat": {"top_p": 0.7, "password": "zz-secret"}, "zz_root": "stays"})
        check("a) and it is the one in use", out["top_p"], 0.7)
        check("a) the counts", {k: counts[k] for k in ("new", "deleted", "conflicts", "only_here")}, {"new": 7, "deleted": 2, "conflicts": 1, "only_here": 2})
        check("a) stale: pictures of who wears the item with the new text", out["result"]["stale_media"], [["item", key]])
        check("a) the preview said the same, but for an order that comes out as it was", (out["before"]["counts"], counts["changed"]), ({**counts, "changed": 6}, 5))
        check("a) [3] the variant's own stays", (state["rooms"]["P"].get(HALL), state["hall"]), ("Our hall", ["b1", "l1", "l9", "t1"]))
        check("a) what has no name of its own is called by what it is", sorted((i["kind"], i["name"], i.get("type")) for i in out["before"]["items"]
              if i["kind"] in ("scenery", "terrain_area")), [("scenery", "", "train_line"), ("scenery", "", "viaduct"), ("terrain_area", "Grass", None)])
        conflict = {"change": "conflict", "kind": "room", "id": f"P/{HALL}", "name": "Our hall", "fields": ["name"], "reason": "both changed",
                    "base": "Hall", "new": "Base hall", "variant": "Our hall"}
        for when in ("before", "after"):
            found = [{k: v for k, v in i.items() if k != "inside"} for i in out[when]["items"] if i["change"] == "conflict"]
            check(f"a) [4] the conflict, {when} the sync", found, [conflict])
        check("a) the state", (out["status"]["number"], out["status"]["base_number"], out["status"]["undoable"], out["status"]["last"]["status"]), (2, 2, True, "done"))
        stamps = files(mine)
        check("a) [11] a second sync writes nothing", (run(mine, "again")["written"], files(mine) == stamps), (False, True))
        check("b) who stood in what is gone", state["standing"], {WHO[0]: ["P", "__ground__"], WHO[1]: ["R", "__ground__"], WHO[2]: ["P", HALL]})
        check("b) what lay there", state["lying"], {f"P/{HALL}": {key: [2, 0]}, "P/__ground__": {coin: [5, 1]}})
        after = tables(mine, no_play)
        check("b) [6] of play, nothing else changed", sorted(n for n in after if after[n] != play_before[n]), ["character_state", "characters", "state_history", "utterances"])
        check("b) [6] state history: only what was there, and the move home", (set(play_before["state_history"]) <= set(after["state_history"]),
              [WHO[1] in row for row in set(after["state_history"]) - set(play_before["state_history"])]), (True, [True]))
        check("b) [6] characters: nobody knows the quarry any more, and who went home knows that place; that is all",
              {n: ([p for p in known if p != "Q"] + ["R"] * (n == WHO[1]), *rest) for n, (known, *rest) in known_before.items()},
              {n: tuple(value) for n, value in knows(mine).items()})
        check("b) [6] utterances: what was said in the shed was said on the ground", sorted(u.replace(SHED, "__ground__") for u in play_before["utterances"]), after["utterances"])
        check("c) [8] the base is as it was", (tables(base) == base_before[0], files(base) == base_before[1]), (True, True))
        check("c) [8] and its database was not opened", [p for p in out["opened"] if str(base) in p], [])
        check("d) [12] no job", (out["called"], state["prompt_changed"]), ([], 0))
        check("e) the walking surfaces count", [run(mine, "surface_time", p) for p in ("lamp", "bench")], [[1_700_000_000, True]] * 2)
        check("e) what was replaced", (mine / ".variant/undo/2/world_gallery/P/1.png").read_text() if (mine / ".variant/undo/2").is_dir()
              else list_dir(mine / ".variant/undo"), "picture one")
        check("e) nothing is left over", (list_dir(mine / ".variant/staging"), (mine / "world_gallery/Q").exists()), ([], False))

        print("f) undo")
        gone_on = copy_world(mine, "gone_on")
        back = run(mine, "undo")
        check("f) what counts as the base's last state", only_in(tables(mine)["variant_base"], base_known), ([], []))
        state = run(mine, "world_state")
        check("f) nothing is kept", back["result"]["kept"], [])
        check("f) every unit", only_in(state["units"], state_before["units"]), ([], []))
        check("f) every file, JSON in its content", only_in(state["files"].items(), state_before["files"].items(), but=".json"), ([], []))
        check("f) every JSON file", {p: meaning(mine, p) for p in state["files"] if p.endswith(".json")}, documents_before)
        check("f) things of players", state["lying"], state_before["lying"])
        check("f) the automatic, no job, and once only", (back["automatic"], back["called"], back["again"]), (False, [], "There is no sync that could be undone."))
        again = run(mine, "sync")
        check("f) the next sync takes it all over again", (again["result"]["counts"]["new"], again["result"]["counts"]["conflicts"]), (7, 1))
        for _ in range(2):
            run(mine, "undo"), run(mine, "again")
        check("e) three backups", len(list_dir(mine / ".variant/backups")), 3)

        print("g) undo after somebody went on")
        run(gone_on, "go_on")
        back = run(gone_on, "undo")["result"]
        state = run(gone_on, "world_state")
        kept = {(k["kind"], k["id"]) for k in back["kept"]}
        check("g) the name and the bench stay, and are named", ({("place", "P"), ("placement", f"P/{HALL}/b1"), ("prop", "bench")} <= kept,
              state["places"]["P"], state["hall"], "props/bench/model.glb" in state["files"]), (True, "Mine", ["b1", "l1", "l9", "t1", "v9"], True))
        check("g) the rest went back", (sorted(state["places"]), sorted(state["rooms"]["P"]), state["scenery"], state["areas"], state["world_props"]),
              (["P", "Q", "R"], sorted(["__ground__", HALL, SHED]), [], 0, []))
        check("g) and nothing else is kept", sorted({k["kind"] for k in back["kept"]} - {"place", "placement", "prop", "prop_variant"}), [])

        print("h) refused")
        link = json.loads((untouched / "variant.json").read_text())
        manifest = base / "build_export/exports/2/manifest.json"
        original = manifest.read_bytes()

        def attempt(label, error, part, how="", variant_json=None):
            before = (tables(untouched, lambda n: n not in ("variant_syncs", "world_kv")), files(untouched))
            if variant_json:
                (untouched / "variant.json").write_text(json.dumps({**link, **variant_json}))
            said = run(untouched, "refused", how)
            (untouched / "variant.json").write_text(json.dumps(link))
            check(f"h) {label}", (said["error"], part in said["text"] or said["text"]), (error, True))
            unchanged = {k: v[0] for k, v in files(untouched).items()} == {k: v[0] for k, v in before[1].items()}
            check(f"h) {label}: nothing changed", (tables(untouched, lambda n: n not in ("variant_syncs", "world_kv")) == before[0], unchanged, said["frozen"], said["owed"],
                                                   said["staging"], said["partial"]), (True, True, False, 0, [], []))
        value = json.loads(original)
        manifest.write_text(json.dumps({**value, "engine": {"schema_version": 3, "fingerprint": "f" * 64}}))
        attempt("other code", "EngineDiffers", "3/ffffffffffff")
        manifest.write_bytes(original)
        attempt("another world", "WrongBase", "another world", variant_json={"base_id": "somebody else"})
        attempt("no base", "BaseUnreachable", "no build export", variant_json={"base": str(folder / "nowhere")})
        attempt("an open run", "RunOpen", "World Dev", "run")
        attempt("a full disk", "OSError", "No space left", "disk")
        attempt("a full disk at the backup", "OSError", "No space left", "backup")
        blob = base / "build_export/blobs" / value["files"]["props/bench/model.glb"]["sha256"]
        content = blob.read_bytes()
        blob.write_bytes(content[::-1])
        attempt("a damaged blob", "BaseUnreachable", "damaged")
        blob.unlink()
        attempt("a blob that is gone", "BaseUnreachable", "not complete")
        blob.write_bytes(content)

        print("i) the freeze")
        for how, expected in (("frozen", [True, [True], True]), ("running", [True, [True], False]), ("freezes", [True, [True], True]), ("thaws", [True, [True], False])):
            check(f"i) {how}", run(copy_world(untouched, f"freeze-{how}"), "freeze", how), expected)

        print("j) a file that changes in between")
        late = copy_world(untouched, "late")
        said = run(late, "meanwhile")
        check("j) it stays and is reported", ((late / "world_gallery/P/1.png").read_text(), said["result"]["kept_files"]), ("changed in between", ["world_gallery/P/1.png"]))
        check("j) and is a conflict", sorted(c["id"] for c in said["conflicts"]), ["P/1.png", f"P/{HALL}"])

        print("k) a rename that fails")
        said = run(copy_world(untouched, "broken"), "broken_rename")
        check("k) committed and reported", (said["first"]["written"], "Input/output" in said["first"]["unfinished"], said["between"]["unfinished"], said["between"]["undoable"]),
              (True, True, True, False))
        check("k) no other one starts", "not all in place" in said["busy"], True)
        check("k) the next one finishes it", (said["second"]["written"], said["status"]["unfinished"], said["status"]["last"]["status"]), (False, False, "done"))
        both = [run(folder / name, "world_state") for name in ("broken", "freeze-running")]
        check("k) the world is the same as after an ordinary one", (both[0]["units"] == both[1]["units"], both[0]["files"] == both[1]["files"]), (True, True))

        print("m) a world that moves")
        moving = copy_world(untouched, "moving")
        said, state = run(moving, "busy"), run(moving, "world_state")
        check("m) the name is a conflict, the coin lies there, everything else came", (said["looks"], said["conflicts"], state["places"]["P"], state["lying"][f"P/{HALL}"][coin],
              state["world_props"]), (3, ["P", f"P/{HALL}"], "Meanwhile", [1, 0], ["w1"]))

        print("n) translations")
        texts = {text for name in ("variant_sync.py", "variant_apply.py", "variant_freeze.py", "variant_undo.py") for text in re.findall(r'raise \w+\("([^"]+)"', (ROOT / "app/core" / name).read_text())}
        lines = (ROOT / "shared/languages/de.json").read_text().splitlines()
        counts = {text: sum(line.strip().startswith(json.dumps(text, ensure_ascii=False) + ":") for line in lines) for text in texts}
        check("n) one line each", {text: n for text, n in counts.items() if n > 1}, {})

        print("o) a screen with frames of its own")
        street = folder / "street"
        street.mkdir()
        run(street, "make_base"), run(street, "make_screen")
        night = new_variant(folder, street, "night", json.loads((street / "build_export/world.json").read_text())["id"])
        run(night, "fill")
        run(night, "set_screen", json.dumps({"frames": [{"text": "SHUT", "colors": ["#0000ff"]}]}))
        mine = run(night, "screen_state")
        run(street, "set_screen", json.dumps({"interval_s": 12}), "40"), run(street, "write_export")
        run(night, "again")
        state = run(night, "screen_state")
        check("o) [3] the base's place and time, the variant's frames and model", state, {
            **mine, "at": [40.0, 5.0, 90.0], "interval": 12, "text": 'screen slideshow 1 frame every 12 s: "SHUT"', "built": False})
        check("o) no conflict", state["conflicts"], [])
        run(street, "set_screen", json.dumps({"frames": [{"text": "SALE", "colors": ["#00ff00"]}, {"text": "NOW"}]})), run(street, "write_export")
        run(night, "again")
        check("o) [3] other frames in the base: a conflict, nothing changes", run(night, "screen_state"), {**state, "conflicts": [["prop_variant", "screen.frames"]]})
        check("o) take the base", run(night, "take_the_base", "screen"), [["screen.frames"], [], False])
        check("o) all of it is the base's, the model as well", run(night, "screen_state"), run(street, "screen_state"))

        print("p) a run of World Dev in the base")
        built = run(street, "dev_build")
        check("p) three steps, and it waits for the admin", (len(built["steps"]), built["status"]), (3, "awaiting_review"))
        check("p) [2] no export while it is open", (built["ticks"], built["same number"]), (["run open"] * 3, True))
        check("p) [2] and nothing in the variant", (run(night, "follow"), run(night, "named_place", "Mill")), ("unchanged", None))
        check("p) accepted, and written on the next tick", run(street, "dev_accept", built["run"]), ["accepted", "written"])
        mill = run(street, "named_place", "Mill")
        check("p) the mill: a loft with a table in it, and the ground", (mill[1], len(mill[2]), {name: [prop for _, prop, _ in props] for name, _, props in mill[2]}["Loft"]),
              (250.0, 2, ["table"]))
        check("p) [2] the variant follows: the same ids", (run(night, "follow"), run(night, "named_place", "Mill")), ("synced", mill))

        print("q) whoever keeps a model keeps what was computed with it")
        known = set()

        def noted(state):
            known.update(json.dumps(model, sort_keys=True) for _, model in state.values())
            return state

        def fits(label, state):
            check(f"q) {label}: every model has the motion, size, light and box made with it", [p for p, (_, model) in state.items() if json.dumps(model, sort_keys=True) not in known], [])
            return state
        noted(run(street, "build_these", json.dumps({prop: {} for prop in BUILT}))), run(street, "write_export"), run(night, "again")
        fits("taken over", run(night, "built_state"))
        shut, larger = {"frames": [{"text": "SHUT", "colors": ["#0000ff"]}]}, {"size_m": [3, 2]}
        ours = noted(run(night, "build_these", json.dumps({**{p: {**shut, **larger} for p in ("one", "two", "three")}, "four": larger,
                                                           "five": {"mode": "ticker", "ticker": {"text": "HELLO"}}, "holo": {"color": "#ff0000"}, "string": {"length_m": 9}})))
        sale = {"frames": [{"text": "SALE", "colors": ["#00ff00"]}, {"text": "NOW"}]}
        theirs = noted(run(street, "build_these", json.dumps({**{p: sale for p in ("one", "two", "three", "four")}, "five": larger, "holo": {"size_m": [2, 2]}, "string": {"colors": ["#00ff00"]}})))
        run(street, "write_export")
        files_before = run(night, "bytes_of_props")
        run(night, "again")
        state = fits("own versions, a base that changed", run(night, "built_state"))
        check("q) every model is the variant's", {p: model for p, (_, model) in state.items()}, {p: model for p, (_, model) in ours.items()})
        check("q) and the rest of the description is the base's", [state["four"][0]["frames"] == theirs["four"][0]["frames"], state["five"][0]["size_m"], state["holo"][0]["size_m"],
              state["string"][0]["colors"]], [True, [3, 2], [2, 2], ["#00ff00"]])
        said = run(night, "conflicts_of_props")
        check("q) only the frames of three are in conflict, nothing computed is", said, {p: ["screen.frames"] for p in ("one", "two", "three")})
        run(night, "undo")
        check("q) undone: the files are what they were, byte by byte", run(night, "bytes_of_props"), files_before)
        fits("undone", run(night, "built_state"))
        run(night, "again")
        for prop, lists, second in (("one", ("conflict", ["screen.frames"]), ("own", ["#files", "screen.size_m"])), ("two", ("own", ["#files", "screen.size_m"]), ("conflict", ["screen.frames"]))):
            check(f"q) {prop}: take the base in one list; carried out, and the model is out of date", run(night, "take_the_base", prop, lists[0]), [lists[1], [], True])
            state = fits(f"{prop}, half", run(night, "built_state"))
            check(f"q) {prop}: the model is still the variant's", state[prop][1], ours[prop][1])
            check(f"q) {prop}: in the other list too", run(night, "take_the_base", prop, second[0]), [second[1], [], False])
            check(f"q) {prop}: all of it is the base's", fits(f"{prop}, whole", run(night, "built_state"))[prop], theirs[prop])
        check("q) three: both at once", run(night, "take_the_base", "three", "conflict,own"), [["#files", "screen.frames", "screen.size_m"], [], False])
        check("q) three: all of it is the base's", fits("three", run(night, "built_state"))["three"], theirs["three"])
        for prop in ("four", "five", "holo", "string"):
            run(night, "take_the_base", prop, "own")
        check("q) with every own version given up it is the base", run(night, "built_state"), theirs)
        run(night, "set_size", "one", "5", "1", "2")
        check("q) a size by hand", run(night, "built_state")["one"][1][2:5], [5.0, 2.0, 1.0])
        check("q) ... given up", run(night, "take_the_base", "one", "own"), [["depth_m", "height_m", "width_m"], [], False])
        check("q) ... it has the size it was built with", run(night, "built_state"), theirs)
        run(street, "set_size", "one", "4", "1", "2"), run(street, "write_export"), run(night, "again")
        check("q) the base sets it by hand", run(night, "built_state")["one"][1][2:5], [4.0, 2.0, 1.0])
        run(street, "set_size", "one"), run(street, "write_export"), run(night, "again")
        check("q) ... and as it was built again", (run(night, "built_state"), run(night, "again")["written"]), (theirs, False))

        print("t) an out-of-date model is built anew by hand")
        run(street, "make_sign"), run(street, "build_these", json.dumps({"one": {"frames": [{"text": "OPEN", "colors": ["#ff0000"]}], "size_m": [2, 1]}}))
        run(street, "write_export"), run(night, "again")
        run(night, "make_sign", json.dumps({"text": "SHUT"})), run(night, "build_these", json.dumps({"one": shut}))
        run(street, "make_sign", json.dumps({"size_m": [4, 2]})), run(street, "build_these", json.dumps({"one": {"size_m": [4, 2]}}))
        run(street, "write_export"), run(night, "again")
        by_hand = copy_world(night, "by-hand")
        for kind, prop, changes in (("sign", "neon", {"text": "SOON"}), ("screen", "one", {"frames": [{"text": "SOON", "colors": ["#00ff00"]}]})):
            before = run(night, "light_of", kind, prop)
            check(f"t) {kind}: the light belongs to the smaller model, and that is noted", (before["light"] == before["computed"], before["noted"]), (False, True))
            check(f"t) {kind}: an export of the prop says nothing of that", run(night, "packed", prop), [False])
            after = run(night, "edit_as_admin", kind, prop, json.dumps(changes))
            check(f"t) {kind}: saved in the editor, it has the light of its new model", (after["light"] == after["computed"], after["noted"]), (True, False))
            run(by_hand, "dim", prop, "0.5")
            after = run(by_hand, "edit_as_admin", kind, prop, json.dumps(changes))
            check(f"t) {kind}: a light set by hand stays", (after["light"] or {}).get("intensity"), 0.5)

        print("r) undo puts things back where they were")
        lane = folder / "lane"
        lane.mkdir()
        run(lane, "make_lane")
        side = new_variant(folder, lane, "side", json.loads((lane / "build_export/world.json").read_text())["id"])
        run(side, "fill")
        as_made = [["__ground__", HALL, SHED, "p-loft-1"], ["1", "2"], "2"]
        check("r) taken over", run(side, "lane_state"), as_made)
        run(lane, "change_lane"), run(side, "again")
        check("r) synced", run(side, "lane_state"), [["__ground__", SHED, "p-loft-1"], ["2", "3"], "3"])
        check("r) undone, and nothing is kept back", (run(side, "undo")["result"]["kept"], run(side, "lane_state")), ([], as_made))

        print("s) undo after an update of the program")
        run(side, "again")
        check("s) refused, then undone", run(side, "undo_later"), [[True, "OtherEngine"], [False, []]])

        print("u) undo of a deletion")
        store = folder / "store"
        store.mkdir()
        run(store, "make_store")
        shop = new_variant(folder, store, "shop", json.loads((store / "build_export/world.json").read_text())["id"])
        run(shop, "fill")

        def there_and_back(label, sync, deleted):
            before, known = run(shop, "world_state"), tables(shop)["variant_base"]
            check(f"u) {label}", sync(), deleted)
            kept, after = run(shop, "undo")["result"]["kept"], run(shop, "world_state")
            check(f"u) {label}: nothing is kept back", kept, [])
            check(f"u) {label}: units, files and B as before", (only_in(after["units"], before["units"]), only_in(after["files"].items(), before["files"].items()),
                                                                only_in(tables(shop)["variant_base"], known)), (([], []),) * 3)
        run(store, "clear_store")
        there_and_back("vase and quarry", lambda: run(shop, "again")["counts"]["deleted"], 2)
        run(shop, "again"), run(shop, "unused", "urn")
        there_and_back("an own prop, given up", lambda: (run(shop, "take_the_base", "urn", "only_here"), (shop / "props/urn").exists()), ([[""], [], False], False))

        print("v) the server goes on")
        yard = folder / "yard"
        yard.mkdir()
        run(yard, "make_base"), run(yard, "order_lamps", "1", "2", "3")
        ours = new_variant(folder, yard, "ours", json.loads((yard / "build_export/world.json").read_text())["id"])
        run(ours, "fill"), run(ours, "show_third"), run(yard, "order_lamps", "3", "2")
        before, changed, after, moved, later, own = run(ours, "goes_on")
        check("v) before and after the sync", (before, after, moved), ([2, "3"], [0, "3"], [True, True]))
        check("v) after the place was renamed", (later, own), ([0, "3"], [["place", "name"]]))

        print("w) nowhere to go")
        lost = folder / "lost"
        lost.mkdir()
        run(lost, "make_base")
        inn = new_variant(folder, lost, "inn", json.loads((lost / "build_export/world.json").read_text())["id"])
        run(inn, "fill"), run(inn, "play"), run(inn, "lodger"), run(lost, "change_base")
        check("w) who has no place now", run(inn, "evicted"), [["demo-four"], ["demo-four"], []])

        print("l) a door to a hidden room")
        house = folder / "house"
        house.mkdir()
        run(house, "make_base")
        hiding = new_variant(folder, house, "hiding", json.loads((house / "build_export/world.json").read_text())["id"])
        run(hiding, "fill"), run(hiding, "delete_shed"), run(house, "door_to_shed")
        said = run(hiding, "hidden_room")
        check("l) the door is taken, the room stays hidden, the place composes", (said["written"], SHED in said["rooms"], said["doors"], said["scene"]), (True, False, [SHED], True))
    print(f"\n{len(FAILURES)} failures" if FAILURES else "\nall ok")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root = Path(sys.argv[2])
        open_world(world_root)
        answer = ROLES[sys.argv[3]](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
