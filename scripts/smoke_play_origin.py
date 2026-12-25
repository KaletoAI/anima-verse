#!/usr/bin/env python3
"""Smoke: what play creates carries a mark, and nobody outside the server sees it (app/core/play_origin.py).

Usage:
    ./.venv/bin/python scripts/smoke_play_origin.py

No server, no LLM, no media (mesh generation is stubbed). Every world is a temp folder. Needs git for part A.

EXPECTED VALUES, by hand from docs/superpowers/specs/2026-12-23-world-variants-design.md § 1 "Im Spiel Entstandenes"

 (A) A world without marks. The code of commit a2c018552 (before any mark existed) seeds a world: a place with two rooms,
     a chair standing in the hall and one on the world plane, two lamps lying in the hall. Its payloads (worldmap, scene,
     room items, places in three views, prop library) are taken with the same old code, then the CURRENT code opens the
     same folder. Schema 16 becomes 18 or newer (17 added the column), the column says '' for the old row, collect() is empty, and every payload is the
     same text.
 (B) A run whose setup creates one of each, all permanent:
       token    create_item                          -> item marked
       tokenat  place_item token, hall, 1 piece      -> hall entry token: 1 of 1 is play's
       lampat   place_item the admin's lamp, hall, 3 -> the entry had 2, now 5, of which 3 are play's; the lamp is not marked
       rock     create_prop near the place           -> 1 library prop + 1 world placement
       owl      create_prop in the hall              -> 1 library prop + 1 room placement
       chairout place_prop the admin's chair, near   -> 1 world placement; the chair is not marked
       chairin  place_prop the admin's chair, hall   -> 1 room placement
     So 1 item, 2 props, 2 world placements, 2 room placements, room pieces {token: 1, lamp: 3} — while the run exists, and
     still after its row is deleted (then the marks are all there is). The admin's lamp, chair and both chair placements
     are in none of the sets.
     A temporary item of another run is gone when that run is cancelled, and so from collect().
 (C) The outfit skill makes one piece: marked, also after its inventory entry is gone. A piece from before the marks is found
     by its inventory entry "outfit_creation". A document with an owner whose pages a package supplies (a diary) is play-made;
     one that has only the one or the other is not. A part made for a play-made host is play-made, one for an admin's host is not.
 (D) An item "item_q_0123456789ab" without a mark is a suspect; mark_items of it, twice, and of an unknown id returns 1 (each id
     once); afterwards 0, and it is no suspect but in collect(). The quest's own token never was a suspect. The admin's lamp is
     none either: marking it changes nothing and returns 0.
 (E) With marks, neither "origin" nor "play_quantity" is a key of any payload or answer, and no pack holds it. An imported pack is
     authored: the new place adds nothing to collect(), although its placements keep the ids of the quest's.
 (F) An admin's edit keeps the mark: item, prop, room, world placement (single and batch), the place saved from a payload without
     marks, a placement moved to the other room by World Dev; a world placement World Dev deletes comes back with its mark.
 (I) The room skill: a room it creates is play's, a room it describes anew is not (nor does describing the first one change that).
 (J) Every call in app/skills and plugins to a function that writes a build record is in TOOL_WRITES with the reason why its
     result needs no further mark. A writer is a function that names a build table in an INSERT, UPDATE, REPLACE or DELETE, or writes
     a prop sidecar or gallery metadata, and every function of the same modules that calls one. Counter-proof: a made-up skill that
     calls world.add_room and props.create_prop is reported with both. A call through a function of another module is not seen.
 (G) Counting pieces, lamp entry (quantity, play's), play's pieces leave first:
       start (5, 3) · pick-up refused by full hands (5, 3) · one picked up (4, 2) · dropped again (5, 2): moved, not created ·
       admin sets quantity 4 -> (4, 1) · two removed (2, 0) -> no entry in collect().room_items.
 (H) Lamps in the shed whose entry has no count, beside the row of a run:
       a run from before the marks added 3 to an admin's 2: 3 are play's while its row is live or its removal is still
       owed (revert_pending), none once the row says pending, reverted or gone ·
       a new temporary run laid 3 and was cancelled, then an admin lays 2: none are play's ·
       a new run is open, all its 3 were picked up, then an admin lays 2: none are play's.
     Other rows of a run from before the marks, all "gone": an item and a prop that exist under that id again came from an
     admin's import -> not play's; a world and a room placement still standing were moved by an admin (the clean-up leaves
     those alone) -> still play's.
"""
import ast
import contextlib
import copy
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE_COMMIT = "a2c018552"
KEYS = ("origin", "play_quantity")
#: (file, function it calls) -> why the build export is right about the result.
TOOL_WRITES = {
    ("app/skills/outfit_creation_skill.py", "add_item"): "marked with origin=play",
    ("app/skills/describe_room_skill.py", "add_room"): "marked with origin=play",
    ("app/skills/describe_room_skill.py", "update_room_description"):
        "a built room keeps its new text: docs/world-variants.md, Known limits",
    **{("app/skills/describe_room_skill.py", name): "the picture of the room above: left out with a play-made room, else exported with it"
       for name in ("save_gallery_prompt", "toggle_background_image", "set_gallery_image_room", "set_gallery_image_meta",
                    "clear_room_prompt_changed")},
    **{("plugins/secret_diary/diary_item.py", name): "a document with an owner and a page source is play-made (play_origin.collect)"
       for name in ("add_item", "update_item", "add_item_to_room")},
}
FAILURES = []


def check(label, actual, expected):
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n         got      {actual!r}\n         expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def place():
    return {
        "id": "L1", "name": "Wood", "pos_x": 100.0, "pos_z": -50.0, "entry_room": "hall",
        "map3d": {"boundary": [[-20.0, -20.0], [20.0, -20.0], [20.0, 20.0], [-20.0, 20.0]]},
        "rooms": [
            {"id": "hall", "name": "Hall", "layout": {"x": 0, "y": 0, "w": 6, "d": 4}},
            {"id": "shed", "name": "Shed", "layout": {"x": 6, "y": 0, "w": 4, "d": 4}},
        ],
    }


def open_world(tree, storage):
    """The code of ``tree`` on ``storage``, clocks standing still."""
    sys.path.insert(0, str(tree))
    os.environ["STORAGE_DIR"] = str(storage)
    os.environ["INSTANCE_DIR"] = str(Path(storage) / "instance")
    os.environ["ANIMATION_CLIPS_DIR"] = str(Path(storage) / "clips")
    from app.core import paths
    paths.init(storage)
    paths.init_instance(Path(storage) / "instance")
    import app
    assert Path(app.__file__).resolve().is_relative_to(Path(tree).resolve()), app.__file__
    from app.blender import runner
    runner.is_available = lambda: False
    from app.core import db, timeutils
    db.init_schema()
    from app.core.game_time import GameTime
    timeutils.set_game_factor(0)
    timeutils.set_game_time(GameTime.parse("Y0001-D010T12:00:00"))
    timeutils.motion_time = lambda: 1000.0
    from app.core import embedding, item_images, item_mesh
    embedding._embed_internal = lambda text: None  # a model still loading in its thread aborts the interpreter at exit
    embedding._embed_internal_many = lambda texts: [None] * len(texts)
    item_mesh.ensure_world_assets = lambda item_id: None
    item_images.generate_item_image_sync = lambda *a, **kw: None


def seed_admin():
    from app.core import props
    from app.models import character, inventory, world, world_props
    world.upsert_location(place(), sync_world=False)
    assert character.save_character_profile(
        "demo", {"name": "demo", "current_location": "L1", "current_room": "hall", "status_effects": {}}, create_new=True)
    props.create_prop(name="Chair", prop_id="chair", width_m=0.5, depth_m=0.5, height_m=1.0)
    world_props.save_world_prop({"id": "wp_admin", "prop_id": "chair", "x": 90.0, "z": -60.0, "yaw_deg": 0.0, "offset_y": 0.0})
    assert world.append_room_props("L1", "hall", [{"id": "pl_admin", "prop_id": "chair", "at": [1.0, 1.0]}])
    inventory.add_item("Lamp", item_id="item_lamp", category="tool", world_placeable=True)
    assert inventory.add_item_to_room("L1", "hall", "item_lamp", 2)


def payloads():
    """What the clients get, by the functions behind the routes."""
    from app.core import item_world, props, scene_recipe
    try:
        from app.core import worldmap_payload
    except ImportError:  # the old code of part A: the lists were in world_ops
        from app.core import world_ops as worldmap_payload
    from app.models import world
    from app.routes import inventory as inventory_routes
    from app.routes import world as world_routes
    from app.routes import play
    loc = lambda: world.get_location_by_id("L1")  # noqa: E731
    admin = {"role": "admin"}
    places = worldmap_payload.build_locations_payload("", is_admin=True)
    for one in places["locations"]:
        one.pop("revision", None)  # came later: the base of a place save (smoke_room_identity.py)
    worldmap = worldmap_payload.build_worldmap_payload(show_all=True)
    worldmap["sync"] = sorted(worldmap["sync"])  # its values measure this very call
    return {
        "worldmap": worldmap,
        "scene": scene_recipe.compose_uncached(loc(), "L1"),
        "room items": item_world.build_items_payload(loc(), "demo", "en"),
        "items here": play._items_here("demo"),
        "places, admin": places,
        "places, player": worldmap_payload.build_locations_payload("demo"),
        "places, 3d": worldmap_payload.build_locations_payload_3d(),
        "room entries": inventory_routes.list_room_items_route("L1", "hall", user=admin),
        # "source_version" came later, here and in the single record: the version in the address of the picture, read by the
        # library, the prop editor and the map's palette (smoke_prop_pictures.py)
        "prop library": [{k: v for k, v in p.items() if k != "source_version"} for p in props.list_props(full=True)],
        # "document_revision" came later, here and not in the library: what the scene compares a placement's stored
        # "definition_revision" with, since "revision" covers the model files too (smoke_prop_save_once.py)
        "prop": [{k: v for k, v in props.get_prop(p["id"]).items() if k not in ("document_revision", "source_version")} for p in props.list_props()],
        "world props": world_routes.get_world_props_route(),
        # "revision" came later: the base of an item save (smoke_item_patch_revision.py)
        "items": [{k: v for k, v in one.items() if k != "revision"}
                  for one in inventory_routes.list_items_route(include_shared=0)["items"]],
    }


def keys_of(value, found=None):
    found = set() if found is None else found
    if isinstance(value, dict):
        for k, v in value.items():
            found.add(k)
            keys_of(v, found)
    elif isinstance(value, (list, tuple)):
        for v in value:
            keys_of(v, found)
    return found


def marks_in(value):
    return sorted(set(KEYS) & keys_of(value))


def child(mode, tree, storage):
    out = subprocess.run([sys.executable, __file__, mode, str(tree), str(storage)], capture_output=True, text=True,
                         env={**os.environ, "PYTHONPATH": str(tree)}, cwd=str(tree))
    if out.returncode:
        raise SystemExit(f"{mode} in {tree} failed:\n{out.stdout[-2000:]}\n{out.stderr[-4000:]}")
    return json.loads(Path(storage, "out.json").read_text(encoding="utf-8"))


def child_main(mode, tree, storage):
    open_world(tree, storage)
    from app.core import db
    from app.models import world
    world.BOOT_EPOCH = "smoke"  # part of locations_rev, new with every process
    if mode == "--seed":
        seed_admin()
    conn = db.get_connection()
    out = {"payloads": {k: json.dumps(v, ensure_ascii=False) for k, v in payloads().items()},
           "version": conn.execute("SELECT value FROM schema_meta WHERE key='version'").fetchone()[0]}
    if mode == "--dump":
        from app.core import play_origin
        made = play_origin.collect(conn)
        out["made"] = [len(made.items), len(made.props), len(made.world_props), len(made.room_props), len(made.room_items), len(made.rooms)]
        out["origins"] = [r[0] for r in conn.execute("SELECT origin FROM world_props").fetchall()]
    Path(storage, "out.json").write_text(json.dumps(out), encoding="utf-8")


def part_a(work):
    print("(A) a world without marks")
    old = work / "old"
    old.mkdir()
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", BASE_COMMIT, "app"], capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(old)], input=archive, check=True)
    for name in ("shared", "plugins", "static"):
        (old / name).symlink_to(ROOT / name)
    storage = work / "plain"
    storage.mkdir()
    child("--seed", old, storage)
    before = child("--read", old, storage)  # a process that wrote nothing, like the one it is compared with
    after = child("--dump", ROOT, storage)
    check("schema", (before["version"], int(after["version"]) >= 18), ("16", True))
    check("the old placement has no mark", after["origins"], [""])
    check("collect() is empty", after["made"], [0] * 6)
    for name, text in before["payloads"].items():
        now = after["payloads"][name]
        at = next((i for i, (a, b) in enumerate(zip(text, now)) if a != b), min(len(text), len(now)))
        check(f"payload '{name}' ({len(text)} characters) unchanged", "" if now == text else now[max(0, at - 60):at + 60], "")


class FakeStep:
    """The part of World Dev's step the two tools below use; keeps the inverse."""
    ctx = None
    inverse = None

    def prepare(self):
        pass

    def begin(self, kind, ident, inverse):
        self.inverse = copy.deepcopy(inverse)

    @contextlib.contextmanager
    def writing(self, reconcile):
        yield

    def attach(self, *args, **kwargs):
        pass

    def complete(self, *args, **kwargs):
        pass


def zip_marks(data):
    """The mark keys in the JSON files of a pack."""
    found = set()
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            if name.endswith(".json"):
                found |= set(marks_in(json.loads(zf.read(name))))
    return sorted(found)


def build_writers():
    """``(module, function)`` of everything that writes a build record, found in the source."""
    from app.core import world_partition
    writes = re.compile(r'(?:INSERT(?: OR \w+)? INTO|UPDATE|DELETE FROM|REPLACE INTO) "?(?:' + "|".join(world_partition.build_tables()) + r')\b')
    calls = {}
    found = {("app.core.props", "_write_sidecar"), ("app.models.world", "_save_gallery_meta"), ("app.models.world", "save_gallery_prompt")}
    for path in [*(ROOT / "app/models").rglob("*.py"), *(ROOT / "app/core").rglob("*.py")]:
        name = path.relative_to(ROOT).with_suffix("").as_posix().replace("/", ".")
        if "migrat" in name or name == "app.core.db":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports = imported(tree)
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                doc = ast.get_docstring(node, clean=False)
                texts = " ".join(c.value for c in ast.walk(node) if isinstance(c, ast.Constant) and isinstance(c.value, str) and c.value != doc)
                if writes.search(re.sub(r"\s+", " ", texts)):
                    found.add((name, node.name))
                calls[name, node.name] = {target(c, imports, name) for c in ast.walk(node) if isinstance(c, ast.Call)}
    modules = {module for module, _ in found}
    # reading a prop may repair its sidecar: that is no write of whoever reads
    reads = {("app.core.props", "read_sidecar"), ("app.core.props", "_prop_record")}
    calls = {k: v for k, v in calls.items() if k[0] in modules and "migrat" not in k[1] and k not in reads}
    while more := {k for k, v in calls.items() if k not in found and v & found}:
        found |= more
    return found


def imported(tree):
    """Name in this file -> (module, name) or (module, None)."""
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            out.update({a.asname or a.name: (node.module, a.name) for a in node.names})
        elif isinstance(node, ast.Import):
            out.update({a.asname: (a.name, None) for a in node.names if a.asname})
    return out


def target(call, imports, module=""):
    """What a call calls, as (module, function); a dotted path without an import stands for itself."""
    func = call.func
    if isinstance(func, ast.Name):
        return imports.get(func.id) or (module, func.id)
    if isinstance(func, ast.Attribute):
        owner = ast.unparse(func.value)
        source, name = imports.get(owner, (owner, None))
        return (f"{source}.{name}" if name else source, func.attr)
    return "", ""


def part_j():
    print("(J) what character tools write")
    writers = build_writers()
    calls_of = lambda text: {name for tree in [ast.parse(text)] for c in ast.walk(tree) if isinstance(c, ast.Call)  # noqa: E731
                             for module, name in [target(c, imported(tree))] if (module, name) in writers}
    files = [Path(folder) / f for base in ("app/skills", "plugins") for folder, _, names in os.walk(ROOT / base, followlinks=True)
             for f in names if f.endswith(".py")]
    found = {(p.relative_to(ROOT).as_posix(), name) for p in files for name in calls_of(p.read_text(encoding="utf-8"))}
    check("no call without a stated reason", sorted(found - set(TOOL_WRITES)), [])
    present = {p.relative_to(ROOT).as_posix() for p in files}       # a private package need not be here
    check("no reason without a call", sorted(k for k in set(TOOL_WRITES) - found if k[0] in present), [])
    made_up = "from app.core import props\nfrom app.models.world import add_room as new\ndef f():\n    new('L', 'x')\n    props.create_prop(name='y')\n    props.get_prop('y')"
    check("a skill nobody thought about is found", sorted(calls_of(made_up)), ["add_room", "create_prop"])
    unmarked = [where for where in (("app/skills/outfit_creation_skill.py", "add_item"), ("app/skills/describe_room_skill.py", "add_room"))
                for c in ast.walk(ast.parse((ROOT / where[0]).read_text(encoding="utf-8")))
                if isinstance(c, ast.Call) and target(c, {})[1] == where[1] and "PLAY_ORIGIN" not in [ast.unparse(k.value) for k in c.keywords if k.arg == "origin"]]
    check("where the reason is a mark, the call passes it", unmarked, [])


def main():
    work = Path(tempfile.mkdtemp(prefix="play-origin-"))
    try:
        part_a(work)
        storage = work / "play"
        storage.mkdir()
        open_world(ROOT, storage)
        run_play()
        part_j()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"FAIL smoke_play_origin: {FAILURES}" if FAILURES else "PASS smoke_play_origin")
    return 1 if FAILURES else 0


def run_play():
    from app.core import (
        accessory_parts, content_io, db, play_origin, props, quest_effects, quest_engine, quest_types,
        world_dev_undo, world_ops, worldmap_payload)
    from app.core.world_dev import delete as world_dev_delete, room_props
    from app.models import inventory, quests, world, world_props
    from app.routes import inventory as inventory_routes
    conn = db.get_connection()
    collect = lambda: play_origin.collect(conn)  # noqa: E731
    seed_admin()
    quest_types.register()
    modeled, triggered = set(), []
    props.trigger_generation = lambda pid, **kw: triggered.append(pid) or True
    props.is_pending = lambda pid="": []
    quest_effects._prop_has_model = lambda pid: pid in modeled
    quest_effects._prop_media_problem = lambda: ""
    quest_effects._render_item_image = lambda iid: None

    print("(B) the quest effects")
    check("nothing is play's yet", collect(), play_origin.PlayMade(frozenset(), frozenset(), frozenset(), frozenset(), {}))

    def template(title, setup):
        return quests.create_template(
            title=title, summary="{giver} lost something near {wood}.", giver_role="giver", state="ready",
            roles=[{"key": "giver", "kind": "character", "description": "who asks"},
                   {"key": "wood", "kind": "location", "description": "the wood"},
                   {"key": "hall", "kind": "room", "description": "the hall"},
                   {"key": "shed", "kind": "room", "description": "the shed"},
                   {"key": "lamp", "kind": "item", "description": "a lamp"}],
            setup_effects=setup,
            steps=[{"id": "s1", "text": "Go to the shed.", "hint": "",
                    "condition": {"type": "at_place", "params": {"place": "shed"}}}])

    bindings = {"giver": {"name": "demo"}, "wood": {"location_id": "L1"}, "hall": {"location_id": "L1", "room_id": "hall"},
                "shed": {"location_id": "L1", "room_id": "shed"}, "lamp": {"item_id": "item_lamp"}}
    effect = lambda key, kind, **params: {"key": key, "type": kind, "params": params, "permanent": True}  # noqa: E731
    run = quest_engine.start_run(template("One of each", [
        effect("token", "create_item", name="Token"),
        effect("tokenat", "place_item", item="token", room="hall"),
        effect("lampat", "place_item", item="lamp", room="hall", quantity=3),
        effect("rock", "create_prop", name="Rock", prompt="a boulder", near="wood", offset_x=12, offset_z=-4),
        effect("owl", "create_prop", name="Owl", prompt="a stone owl", room="hall"),
        effect("chairout", "place_prop", prop_id="chair", near="wood", offset_x=-12, offset_z=4),
        effect("chairin", "place_prop", prop_id="chair", room="hall"),
    ])["id"], bindings)
    for _ in range(4):
        quest_effects.pass_once()
        modeled.update(triggered)
    check("the run opened", (quests.get_run(run["id"])["state"], quests.get_run(run["id"])["issues"]), ("open", []))
    refs = {}
    for obj in quests.list_objects(run["id"]):
        refs.setdefault(obj["kind"], {})[obj["effect_key"]] = obj["ref"]
    token = refs["item"]["token"]["item_id"]
    want = play_origin.PlayMade(
        items=frozenset({token}),
        props=frozenset({refs["prop"]["rock"]["prop_id"], refs["prop"]["owl"]["prop_id"]}),
        world_props=frozenset({refs["world_prop"]["rock"]["placement_id"], refs["world_prop"]["chairout"]["placement_id"]}),
        room_props=frozenset({("L1", refs["room_prop"]["owl"]["place_id"]), ("L1", refs["room_prop"]["chairin"]["place_id"])}),
        room_items={("L1", "hall", token): 1, ("L1", "hall", "item_lamp"): 3})
    check("sizes", (len(want.props), len(want.world_props), len(want.room_props)), (2, 2, 2))
    check("collect() while the run exists", collect(), want)
    quest_engine.cancel_run(run["id"])
    quest_effects.pass_once()
    quest_effects.pass_once()
    check("the run is deleted", (quests.delete_run(run["id"]), quests.list_objects(run["id"])), (True, []))
    check("collect() from the marks alone", collect(), want)
    check("the run's tag is off the props", [p for p in want.props if props.read_sidecar(p).get("quest_run")], [])

    temporary = quest_engine.start_run(template("Temporary", [
        {"key": "note", "type": "create_item", "params": {"name": "Note"}}])["id"], bindings)
    quest_effects.pass_once()
    note = quests.list_objects(temporary["id"])[0]["ref"]["item_id"]
    check("a temporary item is play's", note in collect().items, True)
    quest_engine.cancel_run(temporary["id"])
    quest_effects.pass_once()
    quests.delete_run(temporary["id"])
    check("... and gone with its run", (inventory.get_item(note), collect() == want), (None, True))

    print("(C) the outfit skill")
    from app.skills import outfit_creation_skill
    skill = outfit_creation_skill.OutfitCreationSkill.__new__(outfit_creation_skill.OutfitCreationSkill)
    skill._get_effective_config = lambda name: {"enabled": True}
    skill._generate_pieces_via_llm = lambda **kw: [{"name": "Grey scarf", "slots": ["neck"], "prompt_fragment": "a grey scarf"}]
    skill.execute(json.dumps({"agent_name": "demo", "input": "a scarf"}))
    scarf = next((i["id"] for i in inventory.list_items() if i.get("name") == "Grey scarf"), "")
    check("the piece is play's", (bool(scarf), scarf in collect().items), (True, True))
    conn.execute("DELETE FROM inventory_items WHERE item_id=?", (scarf,))
    conn.commit()
    check("... without its inventory entry too", scarf in collect().items, True)
    old_piece = inventory.add_item("Old scarf", category="outfit_piece", outfit_piece={"slots": ["neck"]})["id"]
    check("a piece from before, not yet carried", old_piece in collect().items, False)
    inventory.add_to_inventory(character_name="demo", item_id=old_piece, obtained_method="generated",
                               obtained_from="outfit_creation")
    check("... found by its inventory entry", old_piece in collect().items, True)
    belt = {"slots": ["bottom"], "mesh_mode": "accessory", "jewellery": {"kind": "belt"}}
    parts = [accessory_parts.make_part(inventory.add_item(
        f"Belt {n}", category="outfit_piece", outfit_piece=belt, origin=origin)["id"], "buckle")
        for n, origin in enumerate(("play", ""))]
    check("a part follows its host", [p in collect().items for p in parts], [True, False])
    papers = [inventory.add_item(name, category="document", owner=owner, pages_source=source)["id"]
              for name, owner, source in (("Diary", "demo", "a_package"), ("Letter", "demo", ""), ("Atlas", "", "a_package"))]
    check("a document with an owner and supplied pages is play's", [p in collect().items for p in papers], [True, False, False])

    print("(I) the room skill")
    from app.skills import describe_room_skill
    skill = describe_room_skill.DescribeRoomSkill({"enabled": True})
    skill._get_allowed_location_ids = lambda name: ["L1"]
    skill._trigger_room_image = lambda *a: None
    describe = lambda name, text: skill.execute(json.dumps(  # noqa: E731
        {"agent_name": "demo", "location_id": "L1", "room": name, "description": text}))
    describe("Attic", "Dust and old beams.")
    attic = next((r["id"] for r in world.get_location_by_id("L1")["rooms"] if r.get("name") == "Attic"), "")
    check("a new room is play's", (bool(attic), set(collect().rooms)), (True, {("L1", attic)}))
    describe("Attic", "Dust, beams and a window.")
    describe("Hall", "A long table stands here.")
    check("describing one changes nothing about that", set(collect().rooms), {("L1", attic)})
    check("both texts are there", [world.get_room_by_id(world.get_location_by_id("L1"), r)["description"] for r in (attic, "hall")],
          ["Dust, beams and a window.", "A long table stands here."])

    print("(D) suspects")
    old_item = inventory.add_item("Old token", item_id="item_q_0123456789ab")["id"]
    check("suspects", play_origin.suspects(conn), [{"id": old_item, "name": "Old token"}])
    check("not in collect()", old_item in collect().items, False)
    check("mark_items of an ordinary item", (play_origin.mark_items(["item_lamp"]), "item_lamp" in collect().items), (0, False))
    check("mark_items", play_origin.mark_items([old_item, old_item, "item_nowhere"]), 1)
    check("mark_items again", play_origin.mark_items([old_item]), 0)
    check("no suspect any more", (play_origin.suspects(conn), old_item in collect().items), ([], True))

    print("(E) nobody outside sees a mark")
    for name, payload in payloads().items():
        check(f"payload '{name}'", marks_in(payload), [])
    rock = refs["prop"]["rock"]["prop_id"]
    made = collect()
    for name, data in {"place": content_io.export_location_to_zip("L1"), "prop": content_io.export_prop_to_zip(rock),
                       "item": content_io.export_item_to_zip(token)}.items():
        check(f"pack of a {name}", zip_marks(data), [])
        if name == "place":
            result = content_io.import_location_from_zip(data)
            check("import: no warning about the props it already has",
                  [w for w in result.get("warnings") or [] if "incompatible" in w], [])
            check("import: nothing of the new place is play's", collect(), made)
            chair = refs["room_prop"]["chairin"]["place_id"]
            copied = world.get_location_by_id(result["location_id"])
            check("import: the copy's chair has the id of the quest's",
                  [p["id"] for r in copied["rooms"] for p in (r.get("layout") or {}).get("props") or [] if p["id"] == chair],
                  [chair])
            check("import: the quest's chair is play's, the copy's is not",
                  [(place_id, chair) in collect().room_props for place_id in ("L1", copied["id"])], [True, False])
    marked = {"sidecar.json": Path(props._prop_dir(rock), "sidecar.json").read_bytes()}
    check("the stored record has the mark", marks_in(json.loads(marked["sidecar.json"])), ["origin"])
    content_io._normalize_prop_payload(marked, rock)
    check("... an imported one never", marks_in(json.loads(marked["sidecar.json"])), [])

    print("(F) edits and undo keep the mark")
    wid = refs["world_prop"]["chairout"]["placement_id"]
    row = next(r for r in world_props.list_world_props() if r["id"] == wid)
    answers = [
        inventory.update_item(token, {"description": "worn"}), props.update_prop(rock, {"name": "Big rock"}),
        world_props.save_world_prop({**row, "x": 80.0}, must_exist=True),
        world_props.save_world_props_bulk([{**row, "x": 81.0}], []),
        world_ops.update_location_with_extras("L1", next(
            l for l in worldmap_payload.build_locations_payload("", is_admin=True)["locations"] if l["id"] == "L1")),
    ]
    check("the answers show none", marks_in(answers), [])
    check("collect() after the edits", collect(), made)
    owl = refs["room_prop"]["owl"]["place_id"]
    step = FakeStep()
    room_props._move_room_prop(step, {"location_id": "L1", "room_id": "hall", "place_id": owl, "to_room": "shed",
                                      "x": 2.0, "z": 2.0})
    shed = world.get_room_by_id(world.get_location_by_id("L1"), "shed")
    check("moved to the shed", [p["id"] for p in shed["layout"]["props"]], [owl])
    check("collect() after the move", collect(), made)
    for ident, origin in ((wid, "play"), ("wp_admin", "")):
        world_dev_delete._delete_world_prop_row(step, ident, "deleted")
        check(f"{'play' if origin else 'admin'} placement deleted", ident in collect().world_props, False)
        world_dev_undo._undo_recreate_world_prop({}, step.inverse)
        check("... and back as it was", world_props.world_prop_origin(ident), origin)
    check("collect() after the undo", collect(), made)

    print("(G) counting pieces")

    def lamp():
        entry = next(e for e in inventory.get_room_items("L1", "hall") if e["item_id"] == "item_lamp")
        return entry["quantity"], entry.get("play_quantity", 0)

    check("start", lamp(), (5, 3))
    real_add, inventory.add_to_inventory = inventory.add_to_inventory, lambda *a, **kw: False
    try:
        inventory.pick_up_item("demo", "L1", "hall", "item_lamp")
    finally:
        inventory.add_to_inventory = real_add
    check("hands full", lamp(), (5, 3))
    check("picked up", (inventory.pick_up_item("demo", "L1", "hall", "item_lamp")["success"], lamp()), (True, (4, 2)))
    inventory.drop_item("demo", "L1", "hall", "item_lamp")
    check("dropped", lamp(), (5, 2))
    inventory_routes._patch_room_item_route_sync("L1", "hall", "item_lamp", {"quantity": 4})
    check("quantity set to 4", lamp(), (4, 1))
    inventory.remove_item_from_room("L1", "hall", "item_lamp", 2)
    check("two removed", (lamp(), ("L1", "hall", "item_lamp") in collect().room_items), ((2, 0), False))

    print("(H) entries without a count beside the row of a run")
    key = ("L1", "shed", "item_lamp")
    shed_lamps = lambda: (sum(e["quantity"] for e in inventory.get_room_items("L1", "shed")  # noqa: E731
                              if e["item_id"] == "item_lamp"), collect().room_items.get(key, 0))
    lay = lambda n: inventory.add_item_to_room("L1", "shed", "item_lamp", n)  # noqa: E731
    before = quest_engine.start_run(template("From before", [effect("n", "create_item", name="Nail")])["id"], bindings)
    ref = {"location_id": "L1", "room_id": "shed", "item_id": "item_lamp", "quantity": 3}
    row = quests.add_object(before["id"], effect_key="lamps", position="setup", kind="room_item", ref=ref)
    lay(5)
    for status, pieces in (("live", 3), ("revert_pending", 3), ("pending", 0), ("reverted", 0), ("gone", 0)):
        quests.set_object_status(row, status)
        check(f"old row, {status}", shed_lamps(), (5, pieces))
    inventory.remove_item_from_room("L1", "shed", "item_lamp", 5)

    setup = [{"key": "lamps", "type": "place_item", "params": {"item": "lamp", "room": "shed", "quantity": 3}}]
    cancelled = quest_engine.start_run(template("Cancelled", setup)["id"], bindings)
    quest_effects.pass_once()
    check("new run", shed_lamps(), (3, 3))
    quest_engine.cancel_run(cancelled["id"])
    quest_effects.pass_once()
    lay(2)
    check("cancelled, then an admin's two", ([o["status"] for o in quests.list_objects(cancelled["id"])], shed_lamps()),
          (["reverted"], (2, 0)))
    inventory.remove_item_from_room("L1", "shed", "item_lamp", 2)

    still_open = quest_engine.start_run(template("Open", setup)["id"], bindings)
    quest_effects.pass_once()
    check("all picked up", (inventory.pick_up_item("demo", "L1", "shed", "item_lamp", 3)["success"], shed_lamps()),
          (True, (0, 0)))
    lay(2)
    check("open, then an admin's two", ([o["status"] for o in quests.list_objects(still_open["id"])], shed_lamps()),
          (["live"], (2, 0)))

    world_props.save_world_prop({"id": "wp_old", "prop_id": "chair", "x": 95.0, "z": -60.0, "yaw_deg": 0.0, "offset_y": 0.0})
    world.append_room_props("L1", "shed", [{"id": "pl_old", "prop_id": "chair", "at": [1.0, 1.0]}])
    for kind, ref in (("item", {"item_id": "item_lamp"}), ("prop", {"prop_id": "chair"}),
                      ("world_prop", {"placement_id": "wp_old", "written": {}}),
                      ("room_prop", {"location_id": "L1", "room_id": "hall", "place_id": "pl_old", "prop_id": "chair"})):
        quests.add_object(before["id"], effect_key=kind, position="setup", kind=kind, ref=ref, status="gone")
    now = collect()
    check("gone rows: item, prop, world placement, room placement",
          ("item_lamp" in now.items, "chair" in now.props, "wp_old" in now.world_props, ("L1", "pl_old") in now.room_props),
          (False, False, True, True))


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] in ("--seed", "--read", "--dump"):
        child_main(*sys.argv[1:])
    else:
        raise SystemExit(main())
