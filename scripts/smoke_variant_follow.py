#!/usr/bin/env python3
"""Smoke: a variant follows new exports by itself, and no automatic makes a picture or a mesh of what it carries
(variant_sync.tick, app/core/variant_base.py, hub_ops.watch).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_follow.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4, acceptance point 12. The worlds are those of smoke_variant_sync.py: base (places P, Q,
R; props table, lamp; item key; export 1), change_base (export 2). The base is written by processes of its own, the variant's process ticks.

a) The states. An ordinary world: "off", and its database is not asked. New number: "synced"; the same number again: "unchanged", and the manifest is not
   read. An export that differs only in who holds an item of the base: "unchanged", then no manifest is read. Automatic off: "paused". World Dev run: "run open".
   A sync at work: "busy". Then the next tick takes over what waited.
b) What stands in the way: export folder away, current.json half written ("unreachable", 2 causes: told 2 times in 4 ticks, looked at in every tick);
   another world, other code ("refused"), a full disk ("failed"): each told once in 2 ticks, tried once; no freeze left, no copy of the database more.
   After RETRY_S, or with a new number, it is tried again. A writer that never leaves ("busy") is found before anything is frozen, copied or written down;
   a world that changes in every round has cost one attempt. Both are told once and left alone for the next tick. Of 25 failures 20 stay on record.
c) A world that was frozen stays frozen and is synced. A freeze a dead sync owes (row was_frozen=0, world frozen) is paid with the automatic off. After an
   undo: "paused". The table of periodic_jobs: every 30 s, detached, also while paused; a pass every 30 s in a variant, every 60 s elsewhere.
d) Files on their way. A sync died after its commit and its whole staging folder is gone: the tick fetches everything again, also with the automatic
   off, and the world is the one an undisturbed sync makes, to the last byte. One blob is gone as well: "failed" once, status() names that one file and
   .variant/backups. The blob is back and the time has come: done.
e) After an ordinary sync (export 2) both sides give R the name "Hill". The next sync only moves B: it says that nothing was written, the page still shows the
   sync before as the last step, and "undo" takes that one back: P is called "Place" again, R stays "Hill". The number is the one of the first sync, 1.
   That forgotten values are refused is in smoke_variant_crash.py.
f) carried(): R is; renamed it is not. table is; with a changed variant the variant and the prop are not, lamp is. Own and unknown objects are not.
   An ordinary world carries nothing and is not asked. A full disk (the hashes cannot be saved) and three threads that read at once disturb nobody; a
   database or file that cannot be read is a yes. Who asks with a prop in hand while another thread reads (and waits for that prop) is answered at
   once: yes, or what was read last; both waited for each other for good. status() hashes no file while a sync is unfinished; it goes by what the last attempt found.
g) The automatics, each with a control. The base has: placeable item "globe" whose mesh job a restart interrupted, an outfit piece "vest" without a back text, no pictures of any
   place, props without a product picture. In the variant nothing is due. Then the admin makes his own of each: item "orb" (interrupted too), piece "cape", renames
   R, describes the lamp anew. Due are exactly those: 1 mesh, 1 back text, R (place and ground: 4 pictures), 1 product picture.
   The distance mesh of the carried table is not asked for, that of the changed lamp is. The full hull of a carried rough building: only by hand.
   ensure_world_assets(globe), asked for by name, still starts.
   Q has a front picture of the base and no building model: not due. P gets a front picture of the admin's: due, although the place P is carried. The table
   gets another name: its product picture is made from that, so it is due as well, its distance mesh is not. A part mesh refused by gates of an older
   version is judged again on reading, but not in the variant, where the item is carried. An ordinary scan does not ask what a candidate is made from.
h) A hub job a restart interrupted. Created before the sync that brings another table: dropped, the table's model is the base's. The same for the lamp,
   which no sync touched: stored. An operation that was not resumed asks no journal.
i) [12] A server boots with every job starter patched (LLM, image, mesh, Blender), a sync comes, and 10 minutes of ticks follow (20 passes over the whole
   table of periodic_jobs, 30 s apart): nothing was started but OF_PLAY. The base itself, booted the same way: something was.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_sync as worlds  # noqa: E402

check, HALL = worlds.check, worlds.HALL
CRASH = str(ROOT / "scripts/smoke_variant_crash.py")
#: Jobs about people, which run in every world: the hourly decay of relationships, passers-by.
OF_PLAY = ("relationship_decay", "npc_spawn")
PSIG = "0123456789ab"
BLANK = {"style": None, "storeys": 3, "outline": [[-5, -4], [5, -4], [5, 4], [-5, 4]], "seed": 7}


# --- inside a world ----------------------------------------------------------------------------------------------------

def tempting(root):
    """What the automatics of a server would like to work on."""
    from app.core import building_props, hull_styles
    from app.models import inventory
    inventory.add_item("Globe", item_id="globe")
    inventory.add_item("Vest", item_id="vest", category="outfit_piece", prompt_fragment="a vest with a printed front", outfit_piece={"slots": ["top"]})
    from app.models import world
    world.set_gallery_image_type("Q", "9.png", "building-front")
    worlds.put(root, f"jewellery/vest/{PSIG}/record.json", json.dumps({"accepted": False, "failure": "gate", "gate_version": 1, "error": "in two pieces"}))
    worlds.put(root, f"jewellery/vest/{PSIG}/raw.glb", "a mesh")
    inventory.update_item("globe", {"world_placeable": True}, make_assets=False)
    worlds.put(root, "items/globe/model.json", json.dumps({"status": "running"}))
    ident, _ = building_props.ensure(building_props.check_hull({**BLANK, "style": sorted(hull_styles.load_styles())[0]}))
    from app.models import world_props
    world_props.save_world_prop({"id": "house", "prop_id": ident, "x": 60.0, "z": 60.0, "yaw_deg": 0.0, "offset_y": 0.0})
    worlds.write_export(root)
    return ident


class Log(list):
    """The warnings of the tick."""

    def __init__(self, module):
        super().__init__()
        module.logger = SimpleNamespace(warning=lambda text, *a, **k: self.append(text % a), info=lambda *a, **k: None, debug=lambda *a, **k: None,
                                        error=lambda text, *a, **k: self.append(text % a))


def counted(owner, name):
    calls, real = [], getattr(owner, name)

    def noted(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)
    setattr(owner, name, noted)
    return calls


def off(root):
    from app.core import variant_base, variant_sync
    from app.core.db import get_connection
    asked = []
    get_connection().set_trace_callback(asked.append)
    said = [variant_sync.tick(), ("place", "R") in variant_base.carried_objects(), variant_base.carried("place", "R"),
            variant_base.synced_since("place", "R", "")]
    get_connection().set_trace_callback(None)
    from app.core import periodic_jobs
    return [said, asked, periodic_jobs._get_tick_interval()]


def states(root, base):
    base = Path(base)
    from app.core import build_export, periodic_jobs, variant_sync
    from app.core.db import get_connection, transaction
    read, out = counted(build_export, "read_current"), {}

    def tick():
        before = len(read)
        said = variant_sync.tick()
        return [said, len(read) - before]
    worlds.run(base, "change_base")
    out["new"], out["same"] = tick()[0], tick()
    run(base, "another_key")
    out["said already"], out["and then"] = tick()[0], tick()
    variant_sync.set_automatic(False)
    worlds.run(base, "rename_place", "Hill 2")
    out["off"] = tick()
    variant_sync.set_automatic(True)
    with transaction() as conn:
        conn.execute("INSERT INTO world_dev_runs (id, status, created_at) VALUES ('run1', 'awaiting_review', '2026-01-01')")
    out["run"] = tick()
    with transaction() as conn:
        conn.execute("DELETE FROM world_dev_runs")
    with variant_sync._running:
        out["busy"] = tick()
    with variant_sync._ticking:
        out["ticking"] = variant_sync.tick()
    out["at last"] = tick()[0]
    out["table"] = [row[1] for row in periodic_jobs._SUB_TASKS if row[2] == "variant_sync"] + [
        "variant_sync" in periodic_jobs._DETACHED, "variant_sync" in periodic_jobs._RUNS_WHILE_PAUSED, periodic_jobs._get_tick_interval()]
    out["number"] = [variant_sync.status()["number"], build_export.current_number(base)]
    out["syncs"] = get_connection().execute("SELECT COUNT(*) FROM variant_syncs WHERE action='sync'").fetchone()[0]
    return out


def another_key(root):
    from app.models import character, inventory
    assert character.save_character_profile("demo-base", {"name": "demo-base", "age": 30, "template": "human-default"}, create_new=True)
    inventory.add_to_inventory("demo-base", "item_key", 1)
    return worlds.write_export(root)


def in_the_way(root, base):
    base = Path(base)
    from app.core import build_export, variant, variant_apply, variant_sync
    from app.core.db import get_connection, transaction
    from app.models.world import is_world_frozen
    told, read, out = Log(variant_sync), counted(build_export, "read_current"), {}
    rows = lambda: get_connection().execute("SELECT COUNT(*) FROM variant_syncs").fetchone()[0]  # noqa: E731

    def twice():
        told.clear(), read.clear()
        before = rows()
        return [variant_sync.tick(), variant_sync.tick(), len(told), len(read), rows() - before, is_world_frozen(), worlds.list_dir(root / ".variant/backups")]
    worlds.run(base, "change_base")
    export, away = base / "build_export", base / "away"
    export.rename(away)
    out["away"] = twice()
    away.rename(export)
    pointer = (export / "current.json").read_text()
    (export / "current.json").write_text(pointer[:9])
    out["half"] = twice()
    (export / "current.json").write_text(pointer)
    link = variant._links[root]
    variant._links[root] = type(link)(link.base, "another", link.name, link.created_at)
    out["another world"] = twice()
    variant._links[root] = link
    variant_sync._refused = None
    stamp, variant_sync.engine_stamp = variant_sync.engine_stamp, lambda: {"schema_version": 0, "fingerprint": "x"}
    out["other code"] = twice()
    variant_sync.engine_stamp, variant_sync._refused = stamp, None
    from app.core import write_gate
    from app.models import world
    frozen, inside, done = counted(world, "set_world_frozen"), threading.Event(), threading.Event()

    def stays():
        with write_gate.writing():
            inside.set()
            done.wait()
    writer = threading.Thread(target=stays)
    writer.start()
    inside.wait()
    wait, variant_sync.WAIT_S = variant_sync.WAIT_S, 0.2
    out["a writer that stays"] = twice()
    out["never frozen"] = len(frozen)
    done.set(), writer.join()
    variant_sync.WAIT_S, variant_sync._refused = wait, None
    commit = variant_sync._commit

    def moved(*args):
        raise variant_sync._Changed()
    variant_sync._commit = moved
    out["a world that moves"] = twice()
    for _ in range(25):
        variant_sync._refused = None
        variant_sync.tick()
    out["on record"] = get_connection().execute("SELECT COUNT(*) FROM variant_syncs WHERE status='failed'").fetchone()[0]
    variant_sync._commit, variant_sync._refused = commit, None
    with transaction() as conn:
        conn.execute("DELETE FROM variant_syncs WHERE status='failed'")
    copy = variant_apply.copy_checked

    def full(*args):
        raise OSError(28, "No space left on device")
    variant_apply.copy_checked = full
    out["full disk"] = twice()
    variant_sync._refused = variant_sync._refused._replace(until=time.monotonic())
    out["later"] = twice()
    worlds.run(base, "rename_place", "Hill")
    variant_apply.copy_checked = copy
    out["a new number"] = twice()[:3]
    return out


def freeze(root, base):
    from app.core import variant_sync, variant_undo
    from app.core.db import transaction
    from app.models.world import is_world_frozen, set_world_frozen
    set_world_frozen(True)
    worlds.run(Path(base), "change_base")
    out = [[variant_sync.tick(), is_world_frozen()]]
    variant_sync.set_automatic(False)
    with transaction() as conn:
        conn.execute("UPDATE variant_syncs SET was_frozen=0 WHERE id=(SELECT MAX(id) FROM variant_syncs)")
    out.append([variant_sync.tick(), is_world_frozen()])
    variant_sync.set_automatic(True)
    variant_undo.undo()
    out.append([variant_sync.tick(), is_world_frozen()])
    return out


def lost(root, how=""):
    """The staging folder of a committed sync is gone."""
    from app.core import variant, variant_sync
    shutil.rmtree(root / ".variant/staging")
    told = Log(variant_sync)
    blobs = variant.link().base / "build_export/blobs"
    sha = next(iter(__import__("hashlib").sha256((variant.link().base / path).read_bytes()).hexdigest() for path in ("props/bench/model.glb",)))
    if how == "off":
        variant_sync.set_automatic(False)
    if how == "blob":
        (blobs / sha).rename(blobs.parent / "kept")
    said = [variant_sync.tick(), variant_sync.tick(), sum(line.startswith("Variant:") for line in told)]
    from app.core import variant_apply
    looked = counted(variant_apply, "lost_files")
    state = variant_sync.status()
    assert not looked, "status() looks for lost files itself"
    if how == "blob":
        (blobs.parent / "kept").rename(blobs / sha)
        variant_sync._refused = variant_sync._refused._replace(until=time.monotonic())
        said += [state["lost_files"], ".variant/backups" in state["lost_hint"] and "props/bench/model.glb" in state["lost_hint"] and "loses everything played" in state["lost_hint"], variant_sync.tick()]
        state = variant_sync.status()
    return [said, state["unfinished"], state["lost_files"], state["lost_hint"]]


def only_b(root):
    from app.core import variant_sync, variant_undo
    from app.models import world
    written, state = variant_sync.sync()["written"], variant_sync.status()
    said = [written, state["undoable"], state["last"]["number"], state["number"], variant_sync.sync()["written"]]
    undone = variant_undo.undo()
    return [said, undone["written"], undone["kept"], [world.get_location_by_id(place)["name"] for place in ("P", "R")], variant_sync.status()["number"]]


def fresh():
    from app.core import variant_base
    variant_base._kept = None


def carried(root):
    from app.core import props, variant_base
    from app.core.variant_units import object_id
    from app.models import world_props
    variants = {p: object_id(p, props.variant_uid_of(p)) for p in ("table", "lamp")}
    asked = [("place", "R"), ("prop", "table"), ("prop_variant", variants["table"]), ("prop_variant", variants["lamp"]), ("room", object_id("P", HALL)),
             ("item", "item_key"), ("place", "nowhere"), ("world_prop", "mine")]
    answer = lambda: [[one in variant_base.carried_objects() for one in asked], [variant_base.carried(*one) for one in asked]]  # noqa: E731
    out = [answer()]
    place = __import__("app.models.world", fromlist=["x"]).get_location_by_id("R")
    place["name"] = "Mine"
    worlds.save(place)
    worlds.give_model(root, "table", "my own table")
    world_props.save_world_prop({"id": "mine", "prop_id": "lamp", "x": 1.0, "z": 1.0, "yaw_deg": 0.0, "offset_y": 0.0})
    fresh()
    return out + [answer()]


def disturbed(root):
    """What carried() and the reading below it make of a full disk, of each other, and of files that cannot be read."""
    from app.core import build_state, props, variant_base, variant_plan
    from app.core.db import get_connection
    build_state._FRESH_NS = -10 ** 18       # else the files are too young for the cache
    cache, write, out = root / ".variant/hashes.json", build_state.write_json, {}

    def tried(call):
        try:
            return call()
        except Exception as e:  # noqa: BLE001
            return f"{type(e).__name__}: {e}"

    def full(path, value):
        raise OSError(28, "No space left on device")
    cache.unlink(missing_ok=True)
    build_state.write_json = full
    out["full"] = [tried(lambda: bool(variant_plan.read_world(get_connection(), root).units)), tried(lambda: variant_base.carried("prop", "table")),
                   tried(lambda: len(props.list_props()) > 0), cache.exists()]
    build_state.write_json = write
    sync, said, start = os.fsync, [], threading.Barrier(3)
    os.fsync = lambda number: (time.sleep(0.005), sync(number))[1]

    def reader():
        for _ in range(8):
            start.wait()
            said.append(tried(lambda: variant_plan.read_world(get_connection(), root) and "read"))
            start.wait()
            cache.unlink(missing_ok=True)
    threads = [threading.Thread(target=reader) for _ in range(3)]
    [one.start() for one in threads], [one.join() for one in threads]
    out["threads"] = [len(said), sorted(set(said)), [n for n in worlds.list_dir(root / ".variant") if "tmp" in n]]
    for error in (OSError(5, "Input/output error"), ValueError("no JSON")):
        fresh()

        def broken(conn, error=error):
            raise error
        read, variant_base.apply.read_base = variant_base.apply.read_base, broken
        out[type(error).__name__] = tried(lambda: variant_base.carried("place", "nowhere"))
        variant_base.apply.read_base = read
    fresh()
    out["after"] = variant_base.carried("place", "nowhere")

    def with_the_prop_in_hand(said):
        """A payload holds a prop and asks, while another thread reads and waits for that prop."""
        with props._author_mutex("table"):
            other = threading.Thread(target=variant_base.carried, args=("place", "R"), daemon=True)
            other.start()
            until = time.monotonic() + 10
            while not variant_base._reading.locked() and time.monotonic() < until:
                time.sleep(0.01)
            said.append(variant_base._reading.locked())
            said.append(variant_base.carried("place", "nowhere"))
        other.join(20)
        said.append(not other.is_alive())
    kept = variant_base._kept
    for name, before in (("nothing read yet", None), ("read a while ago", kept._replace(until=0.0))):
        variant_base._kept, out[name] = before, []
        asker = threading.Thread(target=with_the_prop_in_hand, args=(out[name],), daemon=True)
        asker.start()
        asker.join(40)
    return out


def automatics(root, house):
    from app.blender import refine
    from app.core import accessory_pendant, building_props, item_mesh, missing_media, model_validate, piece_back_text, props
    from app.core.db import transaction
    from app.core.improvements import engine, store
    from app.models import inventory, world
    from app.models.world import set_world_setting
    assets, asked, lows, hulls = [], [], [], []
    item_mesh._auto_assets_worker = lambda ident: (assets.append(ident), item_mesh._AUTO_IN_FLIGHT.discard(ident))
    import app.core.improvements.types  # noqa: F401 — registers them
    enabled = __import__("app.imagegen.base", fromlist=["x"])
    enabled.media_generation_enabled = lambda: True
    piece_back_text.derive = lambda front, **more: (asked.append(more["label"]), (False, ""))[1]
    refine.auto_lod_enabled = lambda: True
    model_validate.shrink_capability = lambda path: {"shrinkable": True}
    props._lod_ratio_for = lambda *args: 0.5
    props._reduce_to_low = lambda pid, *args: (lows.append(pid), {"ok": True})[1]
    building_props.build_full = lambda pid: hulls.append(pid)
    accessory_pendant.current_psig, accessory_pendant.judge = lambda ident: PSIG, lambda folder: (True, [], {})
    entry, houses = (store.create("fill_missing", kind, engine.registry.get("fill_missing").validate({"subject": kind}), "standing")["id"]
                     for kind in ("prop_images", "building_model"))
    made_from = counted(engine.registry.get("fill_missing"), "build_objects")
    pending = lambda which: sorted(s["candidate_label"] for s in store.list_steps(which) if s["status"] == "pending")  # noqa: E731

    def look():
        fresh()
        for calls in (assets, asked, lows, hulls):
            calls.clear()
        set_world_setting(piece_back_text.WORLD_FLAG, "")
        item_mesh.recover_interrupted()
        piece_back_text.migrate_once()
        engine.scan(entry), engine.scan(houses)
        before = (root / f"jewellery/vest/{PSIG}/record.json").read_bytes()
        accessory_pendant.pendant_state("vest")
        judged = (root / f"jewellery/vest/{PSIG}/record.json").read_bytes() != before
        for prop in ("table", "lamp"):
            props.request_low_tier(prop)
        building_props.request_full([house])
        wait()
        return {"meshes": sorted(assets), "texts": sorted(asked), "pictures": {str(p["id"]): sorted(s.id for s in steps) for p, steps in missing_media.missing()},
                "products": pending(entry), "houses": pending(houses), "judged": judged, "low": sorted(set(lows)), "hulls": hulls[:]}

    def wait():
        time.sleep(0.3)
        while building_props.pending() or item_mesh._AUTO_IN_FLIGHT or props._lod_building:
            time.sleep(0.05)
    out = [look()]
    inventory.add_item("Orb", item_id="orb", world_placeable=True, make_assets=False)
    worlds.put(root, "items/orb/model.json", json.dumps({"status": "running"}))
    inventory.add_item("Cape", item_id="cape", category="outfit_piece", prompt_fragment="a cape with a clasp", outfit_piece={"slots": ["top"]})
    place = world.get_location_by_id("R")
    place["name"] = "Mine"
    worlds.save(place)
    assert props.set_variant_description("lamp", 0, "a green lamp")
    assert props.update_prop("table", {"name": "Desk"})
    worlds.put(root, "world_gallery/P/front.png", "the house from the street")
    world.set_gallery_image_type("P", "front.png", "building-front")
    wait()
    out.append(look())
    assets.clear(), hulls.clear()
    said = item_mesh.ensure_world_assets("globe")
    queued = building_props.request_full([house], by_hand=True)
    wait()
    return out + [[said, assets, queued == [house], hulls == [house]], len(made_from) > 0]


def interrupted(root):
    """Two mesh jobs whose hub stage is done when the server stops."""
    from app.core import hub_ops, props
    for name in ("table", "lamp"):
        uid = props.variant_uid_of(name)
        op = hub_ops.create(props._OP_MESH, f"prop:{name}", {"prop_id": name, "variant": 0, "variant_uid": uid, "name": name, "guard_key": name, "tier": "full"})
        built = op.path("mesh", "model.glb")
        built.write_bytes(worlds.glb(f"{name} of the hub"))
        op.complete("mesh", {"path": op.rel(built), "format": "glb", "backend": "none", "stages": []})
    time.sleep(1.1)         # the stamps are whole seconds


def resumed(root):
    from app.core import hub_ops, props, variant_base
    asked, out = counted(variant_base, "synced_since"), {}
    for name in ("_auto_bake_vc", "_auto_retexture", "request_low_tier", "bake_surfaces", "_autofill_slots", "_areas_after_landing"):
        if hasattr(props, name):
            setattr(props, name, lambda *args, **kwargs: True)
    assert hub_ops.watch(SimpleNamespace(resumed=False, created_at=""), lambda: 1, "prop", "table")() is False and not asked
    for op in hub_ops.list_ops():
        name = op.inputs["prop_id"]
        try:
            said = bool(props._resume_open(op).get("ok"))
        except Exception as e:  # noqa: BLE001
            said = f"{type(e).__name__}: {e}"
        out[name] = [said, props.model_path(name).read_bytes() == worlds.glb(f"{name} of the hub")]
    return out


def server(root, base=""):
    """A server without its port: the lifespan, one sync, 20 passes of the ticker. Nothing leaves this machine."""
    import smoke_variant_create as create
    instance = Path(os.environ["INSTANCE_DIR"])
    instance.mkdir(exist_ok=True)
    (instance / "config.json").write_text(json.dumps(create.INSTANCE))
    os.environ.update({"HF_HUB_OFFLINE": "1", **{name: create.NOWHERE for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")}})
    called = worlds.no_jobs()

    def refuse(module, name):
        def fail(*args, **kwargs):
            called.append(name)
            raise RuntimeError(f"{name} was called")
        setattr(module, name, fail)
    from app.blender import refine, runner
    from app.core import building_props, hull_model, item_mesh, piece_back_text
    from app.imagegen import base as imagegen
    imagegen.media_generation_enabled = lambda: True
    for module, name in ((runner, "run"), (refine, "build_static_lod"), (hull_model, "generate_hull"), (building_props, "build_full"),
                         (item_mesh, "_auto_assets_worker"), (piece_back_text, "derive")):
        refuse(module, name)
    piece_back_text.start_migration.__defaults__ = (0.0,)
    from app.core.task_queue import TaskQueue

    def submit(self, task_type, *args, **kwargs):
        if task_type not in OF_PLAY:
            called.append(f"job {task_type}")
        return "none"
    TaskQueue.submit = submit
    from fastapi.testclient import TestClient
    from app import server as app_server
    from app.core import periodic_jobs, variant_sync
    import app.core.improvements.types  # noqa: F401 — registers them
    from app.core.improvements import engine, store
    store.set_settings(True, 1)
    engine.user_activity.seconds_since = lambda *args, **kwargs: 1e9
    for subject in ("prop_images", "building_model", "prop_model"):
        store.create("fill_missing", subject, engine.registry.get("fill_missing").validate({"subject": subject}), "standing")
    periodic_jobs.start = lambda: None
    said = []
    tick = variant_sync.tick
    variant_sync.tick = lambda: (said.append(tick()), said[-1])[1]
    with TestClient(app_server.app):
        last = {}
        for turn in range(20):
            if turn == 2 and base:
                worlds.run(Path(base), "change_base")
            for func, every, label in periodic_jobs._SUB_TASKS:
                if turn * 30 - last.get(label, -1e9) >= every:
                    last[label] = turn * 30
                    try:
                        func()
                    except Exception as e:  # noqa: BLE001 — as the ticker does
                        print(f"{label}: {e}")
        time.sleep(1)
    return [said, sorted(set(called))]


ROLES = {f.__name__: f for f in (tempting, off, states, in_the_way, freeze, lost, only_b, carried, disturbed, automatics, another_key, interrupted, resumed, server)}


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, *args):
    return worlds.run(root, role, *map(str, args), script=__file__, noisy=True)


def main():
    with tempfile.TemporaryDirectory(prefix="variant-follow-") as folder:
        folder = Path(folder)
        base = folder / "base"
        base.mkdir()
        worlds.run(base, "make_base")
        world_id = json.loads((base / "build_export/world.json").read_text())["id"]
        blank = worlds.new_variant(folder, base, "blank", world_id)
        worlds.run(blank, "fill")
        worlds.run(blank, "play")
        first = worlds.copy_world(base, "first")

        def pair(name):
            """A base of its own at export 1, and a variant of it."""
            mine, own = worlds.copy_world(blank, name), worlds.copy_world(first, name + "-base")
            link = json.loads((mine / "variant.json").read_text())
            (mine / "variant.json").write_text(json.dumps({**link, "base": str(own)}))
            return mine, own

        print("a) the states")
        check("an ordinary world: off, nothing carried, no query, a pass a minute", run(base, "off"), [["off", False, False, False], [], 60])
        mine, own = pair("states")
        check("every state", run(mine, "states", own), {
            "new": "synced", "same": ["unchanged", 0], "said already": "unchanged", "and then": ["unchanged", 0], "off": ["paused", 0], "run": ["run open", 0],
            "busy": ["busy", 0], "ticking": "busy", "at last": "synced", "table": [30, True, True, 30], "number": [4, 4], "syncs": 2})

        print("b) what stands in the way")
        mine, own = pair("way")
        said = run(mine, "in_the_way", own)
        for name, wanted in {"away": ["unreachable", "unreachable", 1, 0, 0], "half": ["unreachable", "unreachable", 1, 0, 0],
                             "another world": ["refused", "refused", 1, 1, 0], "other code": ["refused", "refused", 1, 1, 0],
                             "full disk": ["failed", "failed", 1, 1, 1], "later": ["failed", "failed", 0, 1, 1],
                             "a writer that stays": ["busy", "busy", 1, 1, 0], "a world that moves": ["busy", "busy", 1, 1, 1]}.items():
            check(f"{name}: said, told, manifests read, attempts, frozen, copies", said[name], [*wanted, False, []])
        check("the writer: the world was never frozen for it; failures on record", (said["never frozen"], said["on record"]), (0, 20))
        check("a new number", said["a new number"], ["synced", "unchanged", 0])

        print("c) the freeze and the automatic")
        mine, own = pair("freeze")
        check("frozen stays frozen; the owed state is paid; paused after an undo", run(mine, "freeze", own), [["synced", True], ["paused", False], ["paused", False]])

        print("d) files on their way")
        mine, own = pair("lost")
        worlds.run(own, "change_base")
        whole = worlds.copy_world(mine, "whole")
        worlds.run(whole, "again")
        wanted = worlds.run(whole, "world_state")
        died = subprocess.run([sys.executable, CRASH, "--in", str(mine), "dies", "commit"], cwd=ROOT, capture_output=True, text=True,
                              env={**os.environ, "PYTHONPATH": str(ROOT)})
        check("it died after the commit", (died.returncode != 0, worlds.list_dir(mine / ".variant/staging")), (True, ["2"]))
        off_too, blob = worlds.copy_world(mine, "lost-off"), worlds.copy_world(mine, "lost-blob")
        for name, world, how, said in (("everything is fetched again", mine, "", ["unchanged", "unchanged", 0]),
                                       ("also with the automatic off", off_too, "off", ["paused", "paused", 0]),
                                       ("a blob is gone as well, and comes back", blob, "blob", ["failed", "failed", 1, ["props/bench/model.glb"], True, "unchanged"])):
            check(name, run(world, "lost", how), [said, False, [], ""])
            state = worlds.run(world, "world_state")
            check("  the world of an undisturbed sync", {k: v for k, v in state.items() if v != wanted[k]}, {})
            check("  the bench's surface is valid", worlds.run(world, "surface_time", "bench"), worlds.run(whole, "surface_time", "bench"))

        print("e) a sync that only moved B")
        mine, own = pair("only-b")
        worlds.run(own, "change_base"), worlds.run(mine, "again")
        for root in (mine, own):
            run(root, "same_name")
        worlds.run(own, "write_export")
        check("nothing written, and the one before can still be undone", run(mine, "only_b"), [[False, True, 2, 3, False], True, [], ["Place", "Hill"], 1])

        print("f) carried")
        mine, own = pair("carried")
        there, after = [True, True, True, True, False, True, False, False], [False, False, False, True, False, True, False, False]
        check("before and after the admin's changes", run(mine, "carried"), [[there, there], [after, after]])

        mine, own = pair("disturbed")
        check("a full disk, three threads, files that cannot be read", run(mine, "disturbed"), {
            "full": [True, True, True, False], "threads": [24, ["read"], []], "OSError": True, "ValueError": True, "after": False,
            "nothing read yet": [True, True, True], "read a while ago": [True, False, True]})

        print("g) the automatics")
        rich = worlds.copy_world(first, "rich")
        house = run(rich, "tempting")
        mine = worlds.new_variant(folder, rich, "rich-variant", world_id)
        worlds.run(mine, "fill")
        nothing = {"meshes": [], "texts": [], "pictures": {}, "products": [], "houses": [], "judged": False, "low": [], "hulls": []}
        before, after, by_hand, asked = run(mine, "automatics", house)
        check("nothing is due", before, nothing)
        check("the admin's own is", after, {"meshes": ["orb"], "texts": ["piece_back_text:cape"], "pictures": {"R": ["day:", "night:"]},
                                            "products": ["Desk", "Lamp"], "houses": ["Place"], "judged": False, "low": ["lamp"], "hulls": []})
        check("by hand", by_hand, ["queued", ["globe"], True, True])
        control = run(worlds.copy_world(rich, "rich-control"), "automatics", house)
        check("control: all of it is due in the base", {k: bool(v) for k, v in control[0].items()}, dict.fromkeys(nothing, True))
        check("what a candidate is made from is asked in the variant only", (asked, control[3]), (True, False))

        print("h) a hub job from before a restart")
        mine, own = pair("hub")
        run(mine, "interrupted")
        worlds.run(own, "change_base")
        worlds.run(mine, "again")
        answer = run(mine, "resumed")
        check("the table: dropped; the lamp: stored", answer, {"table": [False, False], "lamp": [True, True]})
        check("the table's model is the base's", (mine / "props/table/model.glb").read_bytes() == (own / "props/table/model.glb").read_bytes())

        print("i) a boot and 10 minutes")
        mine = worlds.new_variant(folder, rich, "server", world_id)
        worlds.run(mine, "fill")
        control = worlds.copy_world(rich, "server-control")
        said, called = run(mine, "server", rich)
        check("[12] synced once, nothing started", (said.count("synced"), len(said), called), (1, 20, []))
        said, called = run(control, "server")
        check("control: the base itself starts something", (set(said), bool(called)), ({"off"}, True))
        print(f"      (the base started: {', '.join(called)})")
    print(f"\n{len(worlds.FAILURES)} failures" if worlds.FAILURES else "\nall ok")
    return 1 if worlds.FAILURES else 0


def same_name(root):
    from app.models import world
    place = world.get_location_by_id("R")
    place["name"] = "Hill"
    assert worlds.save(place)


ROLES["same_name"] = same_name

if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root, name = Path(sys.argv[2]), sys.argv[3]
        os.environ["INSTANCE_DIR"] = tempfile.mkdtemp(prefix="instance-", dir=world_root.parent)
        os.environ["ANIMATION_CLIPS_DIR"] = str(world_root.parent / "clips")
        worlds.open_world(world_root)
        if name == "server":
            os.environ["STORAGE_DIR"] = str(world_root)
        answer = ROLES[name](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
