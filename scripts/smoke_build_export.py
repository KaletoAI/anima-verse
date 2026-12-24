#!/usr/bin/env python3
"""Smoke: a world writes its build state as one export (app/core/build_state.py, app/core/build_export.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_build_export.py

Runs on a world in a temp folder, without a server. Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 1, 2.

The world (P = made in play), and by hand from the rules what the export holds:

  places     L1 (hall, shed), L2 (yard)                                 -> locations 2, rooms 3
  terrain    1 area; 1 viaduct                                          -> 1, 1
  rules      (12 besides the event's) r1 names nobody -> exported; r_adult (character), r_meets (condition) name the adult -> exported, in held_rules;
             the minor in: character (other case), condition, influence.actor, influence.recipient, actor_condition, a field
             comparison, in a condition the parser rejects, and beside the adult; the temporary NPC in a condition
             -> none of these 9, counted in dropped_rules; r_event was made by a random event -> not exported  -> rules 3
  quests     q1 kept, q2 not; q_adult pins the adult -> in held_quests; the minor pinned in dependencies, pinned in a role,
             in an expression; the NPC pinned -> none of these 4                -> quest_templates 2
  names in   a prompt filter with the minor in its condition is left out (1 of 2 stays); a stat rate, two conditions of
  other      L1 (counted in dropped_conditions, without a name) and the NPC of a slot (L1, terrain area) are taken off their record; the lamp loses its owner, its tracked
  records    character and its secret, all of refused characters; the key keeps "the miller"
  library    chair; questbox (P)                                        -> only files of chair
  world      wp_admin chair; wp_play chair (P); wp_box questbox         -> world_props 1
  hall       pl_admin chair; pl_play chair (P); pl_on chair standing on pl_play; pl_box questbox
             -> pl_admin and pl_on, pl_on without "on"
  items      lamp    3 lie in the hall, 1 of them P; the minor carries one too  -> exported, quantity 2, 2 anchors
             key     nobody has it, its owner "the miller" is no character      -> exported
             coat    the adult wears it                                         -> exported, held by the adult
             ring    the adult and the minor carry one                          -> exported, held by the adult
             belt    in a saved outfit of the adult, linked to the part buckle  -> both exported, both held by the adult
             dress   the minor wears it, and the veil as a mesh-only piece      -> neither
             hat     in a saved outfit of the minor, hairdo is that outfit's hairstyle -> neither
             diary   owned by the minor                                         -> not exported
             sash    carried by the minor, linked to the part charm             -> neither
             bag     carried by the temporary NPC                               -> not exported
             relic   P, lies in the hall                                        -> not exported, not in the hall
             -> items 6: belt buckle coat key lamp ring; held 4: belt buckle coat ring
  characters (what an accepted one takes along: smoke_build_export_characters.py)
             adult 30 -> no refusal, minor 17 -> "under 18", the temporary NPC is not named
  files      14 on the list EXPECTED_FILES. Not among them: raw/ originals, dot files, *.tmp, a link, the folders of a
             deleted place, of the items above that are not exported, characters/, and a folder nobody assigned.
             config.json and world_setup.json are manifest keys, not files.
  config     the world part of config.json without "password"; the server's part (providers) and an unknown root are out.

Then: an unchanged world writes nothing (no file of the export folder changes); a new stamp or prompt flag alone is no
change; the lamp's quantity and anchors in the hall alone are no change, though the state holds them (2 of 3, 1 anchor), an
entry more or less is one; one changed sidecar adds exactly 1 blob; 5 exports leave the last 3 (3, 4, 5) and only their blobs; the world
itself is byte-identical after all that. A world that never exported has no build_export/ after collect_state().

A prop, or a folder of a shared item, that appears between the first look at the files and the records costs one round and
is then there with its files. An unreadable place or room refuses the export and is named. A lost hashes.json comes back
with the next call although nothing changed; the call after that touches no file.

Names in files (section g, in the same world): of the prop "frame", variant by variant
  1  shows a picture of the minor, label = its file name           -> no slot value, no label
  2  the minor's picture and one of the place, label "both names"  -> the place's picture, label = its file name "1"
  3  a picture of the place, the label still the minor's old one   -> label "1"
  4  a picture of the NPC (name percent-encoded), an own label     -> no slot value, the label "Passing" stays
The prop "portrait" shows a picture of the adult: its sidecar is exported byte for byte, held_props {portrait: [adult]}. A path
into the minor's folder in a gallery's metadata and in a door's is taken out, the rest of these files stays. The blob of a
rewritten file is the rewritten text under its own hash, the same one with and without hashes.json, and a call after it writes
nothing. A sidecar that changes while files are copied: this export holds what was read, the next one the change.

A room made in play (section h): the attic in L1, with a lamp, a placement, a picture 2.png (and 3.png made from it) and a model.
  Not exported: its row and its copy in the place, 2.png and 3.png with every entry about them, its model and that model's
  entry in selection.json; the pin, which only lies there and is carried by the minor. In the hall the door to the attic goes, the
  door to the shed stays, a window that named the attic stays without the name. entry_room is dropped, the NPC slot of the attic
  loses its room. An admin's save keeps the mark; the rows count as before (rooms 3).

By hand or by itself (section i): with one lamp fewer in the hall the tick says unchanged, the button writes, and then writes nothing.

The engine stamp: an edit in an unrelated function of app/models/world.py leaves it, an edit in a boot migration, in its
helper or in the schema changes it (sources are read through a replaced reader, no file is touched).
"""
import ast
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FAILURES = []
ADULT, MINOR, NPC, USER = "demo-adult", "demo-minor", "demo-npc", "demo-user"
STAMP = "2026-01-01T00:00:00+00:00"
CHAT, SECRET, PROFILE = "zz-chat-line", "zz-secret-value", "zz-minor-profile-text"
SLOT = {"role": "smith", "count_min": 1, "count_max": 1, "character": NPC}
#: Rules that name somebody; the ones not in HELD_RULES name the minor or the temporary NPC.
RULES = {
    "r_adult": {"type": "block", "character": ADULT}, "r_meets": {"type": "block", "condition": f"night AND NOT present:{ADULT}"},
    "r_minor": {"type": "block", "character": MINOR.title(), "message": "zz-named"},
    "r_present": {"type": "block", "condition": f"night OR present:{MINOR}"},
    "r_npc": {"type": "force", "condition": f"relationship:{NPC}>10"},
    "r_actor": {"type": "influence", "influence": {"actor": MINOR, "recipient": "", "stat": "calm"}},
    "r_recipient": {"type": "influence", "influence": {"actor": "", "recipient": MINOR, "stat": "calm"}},
    "r_pair": {"type": "influence", "influence": {"actor": "", "recipient": "", "stat": "calm"}, "actor_condition": f"romantic:{MINOR}>5"},
    "r_field": {"type": "block", "condition": f"partner != {MINOR} AND day"},
    "r_rejected": {"type": "block", "condition": f"relationship:{MINOR.title()}>50%"},
    "r_event": {"type": "block", "event_id": "e1", "message": "zz-named"},
    "r_both": {"type": "block", "character": ADULT, "condition": f"present:{MINOR}"},
}
HELD_RULES = {"r_adult": [ADULT], "r_meets": [ADULT]}
#: Texts that must be nowhere in the export folder: play state, users, secrets, what belongs to the refused characters.
FORBIDDEN = (CHAT, SECRET, PROFILE, NPC, USER, "zz-dress", "zz-veil", "zz-hat", "zz-hairdo", "zz-diary", "zz-sash", "zz-charm", "zz-bag",
             "zz-relic", "zz-questbox", "zz-raw", "zz-orphan", "zz-linked", "zz-temporary", "zz-frozen", "wp_play", "wp_box",
             "pl_play", "pl_box", "questbox", "Demo-Minor", "zz-named", "zz-shared-secret", "play_quantity", "provider", "unassigned", "variant_base")
EXPECTED_FILES = sorted((
    "props/chair/sidecar.json", "props/chair/model.glb",
    "locations/L1/model3d/building.glb",
    "world_gallery/L1/1.png", "world_gallery/L1/gallery_meta.json", "world_gallery/L1/prompts.json",
    "items/lamp/1.png", "items/coat/1.png", "footwear/coat/source.glb", "jewellery/buckle/part.glb", "items/buckle/1.png",
    "door_models/d1/door.glb", "ui/messaging_frame.png", "ui/messaging_frame.json"))


def check(label, actual, expected=True):
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n         got      {actual!r}\n         expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


class Messages(logging.Handler):
    """Collects what a logger says instead of printing it."""

    def __init__(self, name):
        super().__init__(logging.WARNING)
        self.logger, self.texts = logging.getLogger(name), []
        self.logger.addHandler(self)
        self.logger.propagate = False

    def emit(self, record):
        self.texts.append(record.getMessage())


def put(root, path, content):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content if isinstance(content, bytes) else content.encode())


def seed(root):
    from app.core import accessory_spec, props
    from app.core.db import transaction
    from app.models import character, world, world_props
    chair = lambda pid, **more: {"id": pid, "prop_id": "chair", "at": [1.0, 1.0], **more}  # noqa: E731
    lamp = {"item_id": "lamp", "quantity": 3, "play_quantity": 1, "found_by": [MINOR], "anchors": [{"at": [x, 1.0]} for x in (1.0, 2.0, 3.0)]}
    assert world.upsert_location({"id": "L1", "name": "Wood", "pos_x": 10.0, "pos_z": 5.0, "background_images": ["1.png"], "rooms": [
        {"id": "hall", "name": "Hall", "layout": {"x": 0, "y": 0, "w": 6, "d": 4, "props": [
            chair("pl_admin"), chair("pl_play", origin="play"), chair("pl_on", on="pl_play"),
            {**chair("pl_box"), "prop_id": "questbox"}]}, "items": [{"item_id": "relic", "quantity": 1}]},
        {"id": "shed", "name": "Shed", "layout": {"x": 6, "y": 0, "w": 4, "d": 4}}]}, sync_world=False)
    assert world.upsert_location({"id": "L2", "name": "Hill", "rooms": [{"id": "yard", "name": "Yard"}]}, sync_world=False)
    props.create_prop(name="Chair", prop_id="chair", width_m=0.5, depth_m=0.5, height_m=1.0)
    props.create_prop(name="zz-questbox", prop_id="questbox", origin="play")
    for pid, prop, origin in (("wp_admin", "chair", ""), ("wp_play", "chair", "play"), ("wp_box", "questbox", "")):
        world_props.save_world_prop({"id": pid, "prop_id": prop, "x": 1.0, "z": 2.0, "yaw_deg": 0.0, "offset_y": 0.0}, origin=origin)

    for name, age, template, about in ((ADULT, 30, "human-default", "an adult"), (MINOR, 17, "human-default", PROFILE),
                                       (NPC, 30, "npc-temporary", "passing by")):
        assert character.save_character_profile(name, {
            "name": name, "age": age, "template": template, "character_personality": about,
            "equipped_pieces": {ADULT: {"top": "coat"}, MINOR: {"top": "dress"}}.get(name, {}),
            "equipped_mesh_pieces": {"hair": "veil"} if name == MINOR else {}}, create_new=True), name
    linked = lambda part: accessory_spec.normalize({"kind": "belt", "buckle": {"item": part}})  # noqa: E731
    with transaction() as conn:
        def item(iid, name, meta=None, category="tool"):
            conn.execute("INSERT INTO items (id, name, category, meta, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (iid, name, category, json.dumps(meta or {}), STAMP, STAMP))
        for iid in ("lamp", "coat", "ring", "buckle"):
            item(iid, iid)
        item("key", "key", {"owner": "the miller"})
        conn.execute("UPDATE items SET meta=? WHERE id='lamp'", (json.dumps({
            "owner": MINOR.title(), "tracks_character": NPC, "reveals_secret": {"owner": MINOR, "secret_id": "zz-shared-secret"}}),))
        for iid in ("dress", "veil", "hat", "hairdo", "charm", "bag"):
            item(iid, f"zz-{iid}")
        item("belt", "belt", {"outfit_piece": {"jewellery": linked("buckle")}}, "outfit_piece")
        item("sash", "zz-sash", {"outfit_piece": {"jewellery": linked("charm")}}, "outfit_piece")
        item("diary", "zz-diary", {"owner": MINOR})
        item("relic", "zz-relic", {"origin": "play"})
        for who, iid in ((MINOR, "lamp"), (ADULT, "ring"), (MINOR, "ring"), (MINOR, "sash"), (NPC, "bag")):
            conn.execute("INSERT INTO inventory_items (character_name, item_id, acquired_at) VALUES (?, ?, ?)", (who, iid, STAMP))
        for sid, who, pieces, meta in (("s1", ADULT, ["belt"], {}), ("s2", MINOR, ["hat"], {"hairstyle": "hairdo"})):
            conn.execute("INSERT INTO outfits_sets (id, character_name, name, pieces, meta, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (sid, who, "set", json.dumps(pieces), json.dumps(meta), STAMP))
        conn.execute("INSERT INTO terrain_areas (id, kind, polygon, created_at, updated_at) VALUES ('t1', 'grass', '[]', ?, ?)", (STAMP,) * 2)
        conn.execute("INSERT INTO scenery (id, kind, spec, created_at, updated_at) VALUES ('v1', 'viaduct', '{}', ?, ?)", (STAMP,) * 2)
        conn.execute("INSERT INTO rules (id, text) VALUES ('r1', 'be kind')")
        for rid, meta in RULES.items():
            conn.execute("INSERT INTO rules (id, text, meta) VALUES (?, ?, ?)",
                         (rid, "a rule" if rid in HELD_RULES else "zz-named", json.dumps(meta)))
        pinned = lambda name: [{"role": "who", "binding": {"name": name}}]  # noqa: E731
        asks = {"all": [{"type": "expression", "params": {"expression": f"day AND present:{MINOR}"}}]}
        for tid, kept, more in (("q1", 1, {}), ("q2", 0, {}), ("q_adult", 1, {"dependencies": pinned(ADULT)}),
                                ("q_minor", 1, {"dependencies": pinned(MINOR)}), ("q_npc", 1, {"dependencies": pinned(NPC)}),
                                ("q_role", 1, {"roles": [{"key": "who", "kind": "character", "binding": {"name": MINOR}}]}),
                                ("q_asks", 1, {"steps": [{"id": "s", "text": "zz-named", "condition": asks}]})):
            conn.execute("INSERT INTO quest_templates (id, kept, dependencies, roles, steps, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (tid, kept, *(json.dumps(more.get(k, [])) for k in ("dependencies", "roles", "steps")), STAMP, STAMP))
        for fid, condition in (("f_night", "night"), ("f_minor", f"night OR present:{MINOR}")):
            conn.execute("INSERT INTO prompt_filters (id, condition) VALUES (?, ?)", (fid, condition))
        conn.execute("INSERT INTO stat_overrides (scope, key, data) VALUES ('stat', 'calm', ?)", (json.dumps({"rates": [
            {"condition": "night", "per_hour": 1}, {"condition": f"present:{MINOR}", "per_hour": 2, "label": "zz-named"}]}),))
        conn.execute("UPDATE terrain_areas SET meta=? WHERE id='t1'", (json.dumps({"label": "Moor", "npc_slots": [SLOT]}),))
        for key, value in (("walk.bounds", "[1,2]"), ("news.title", "The Leaf"), ("news.style", "dry"),
                           ("world_frozen", "zz-frozen"), ("zz_unassigned", "x")):
            conn.execute("INSERT OR REPLACE INTO world_kv (key, value) VALUES (?, ?)", (key, value))
        conn.execute("CREATE TABLE zz_unassigned (x)")
        conn.execute("INSERT INTO chat_messages (character_name, partner, ts, role, content) VALUES (?, ?, ?, 'user', ?)",
                     (ADULT, MINOR, STAMP, CHAT))
        conn.execute("INSERT INTO users (id, username, password_hash, role, created_at) VALUES ('u1', ?, ?, 'admin', ?)",
                     (USER, SECRET, STAMP))
    # the hall's lamps, after the item exists
    loc = world.get_location_by_id("L1")
    loc["rooms"][0]["items"].append(lamp)
    loc.update(npc_slots=[SLOT], accessible_when=["day", f"NOT present:{MINOR}"], visible_when=[f"relationship:{MINOR}>50%"])
    with transaction() as conn:
        conn.execute("UPDATE rooms SET meta=? WHERE id='hall'", (json.dumps(loc["rooms"][0]),))
        conn.execute("UPDATE locations SET meta=?, accessible_when=?, visible_when=? WHERE id='L1'",
                     (json.dumps(loc), json.dumps(loc["accessible_when"]), json.dumps(loc["visible_when"])))

    for path in EXPECTED_FILES:
        if path != "props/chair/sidecar.json":
            put(root, path, f"bytes of {path}")
    for path, content in (("props/chair/raw/model.glb", "zz-raw"), ("props/chair/.model.tmp", "zz-temporary"),
                          ("props/chair/model.npz.tmp", "zz-temporary"), ("props/questbox/model.glb", "zz-questbox"),
                          ("items/dress/1.png", "zz-dress"), ("footwear/dress/source.glb", "zz-dress"), ("jewellery/charm/part.glb", "zz-charm"),
                          ("items/relic/1.png", "zz-relic"), ("items/gone/1.png", "zz-orphan"), ("world_gallery/L9/1.png", "zz-orphan"),
                          ("locations/L9/model3d/building.glb", "zz-orphan"), ("zz_unassigned/a.txt", "unassigned"),
                          (f"characters/{MINOR}/images/1.png", PROFILE), ("secrets.json", json.dumps({"api_key": SECRET})),
                          ("outside.txt", "zz-linked")):
        put(root, path, content)
    (root / "ui/linked.png").symlink_to(root / "outside.txt")
    put(root, "config.json", json.dumps({"chat": {"top_p": 0.5, "password": SECRET}, "providers": [{"name": "provider", "api_key": SECRET}],
                                         "zz_root": "unassigned"}))
    put(root, "world_setup.json", json.dumps({"description": "A quiet wood."}))


def file_hashes(folder, skip=()):
    return {p.relative_to(folder).as_posix(): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in sorted(folder.rglob("*")) if p.is_file() and p.relative_to(folder).parts[0] not in skip}


def world_content(root):
    """All rows of the database and every other file of the world."""
    from app.core.db import get_connection
    return "\n".join(get_connection().iterdump()), file_hashes(root, ("build_export", "world.db", "world.db-wal", "world.db-shm"))


def blobs(export):
    return {p.name for p in (export / "blobs").iterdir()}


def numbers(export):
    return sorted(p.name for p in (export / "exports").iterdir())


def wrong_blobs(export, manifest):
    """Files of the export whose blob is missing or does not hold what the manifest says."""
    out = []
    for path, info in manifest["files"].items():
        blob = export / "blobs" / info["sha256"]
        if not blob.exists() or hashlib.sha256(blob.read_bytes()).hexdigest() != info["sha256"] or blob.stat().st_size != info["size"]:
            out.append(path)
    return out


def check_content(root, export, manifest):
    tables = manifest["tables"]
    check("manifest keys", sorted(manifest), sorted(
        "format world_id number created_at engine signature tables config world_setup walk_bounds settings files characters "
        "character_files held_items held_rules held_quests held_props dropped_conditions dropped_rules markers".split()))
    check("rows", {t: len(rows) for t, rows in tables.items() if rows},
          {"locations": 2, "rooms": 3, "terrain_areas": 1, "scenery": 1, "rules": 3, "world_props": 1, "items": 6, "quest_templates": 2,
           "prompt_filters": 1, "stat_overrides": 1})
    row = lambda table, value, key="id": next((r for r in tables[table] if r[key] == value), {})  # noqa: E731
    check("the exported rules", sorted(r["id"] for r in tables["rules"]), ["r1", "r_adult", "r_meets"])
    check("held rules", manifest.get("held_rules"), HELD_RULES)
    check("how many rules were left out for a name", manifest.get("dropped_rules"), 9)
    check("no prop shows an accepted character", manifest.get("held_props"), {})
    check("the exported quests", sorted(r["id"] for r in tables["quest_templates"]), ["q1", "q_adult"])
    check("held quests", manifest.get("held_quests"), {"q_adult": [ADULT]})
    check("the exported prompt filters", [r["id"] for r in tables["prompt_filters"]], ["f_night"])
    check("the rates of a stat", [r["condition"] for r in json.loads(row("stat_overrides", "calm", "key")["data"])["rates"]], ["night"])
    place = json.loads(row("locations", "L1")["meta"])
    check("the conditions of a place, in both copies",
          [[json.loads(row("locations", "L1")[key]), place[key]] for key in ("accessible_when", "visible_when")], [[["day"]] * 2, [[]] * 2])
    check("which place lost how many", manifest.get("dropped_conditions"), [{"location_id": "L1", "conditions": 2}])
    check("the slots of a place and of an area", (place["npc_slots"], json.loads(row("terrain_areas", "t1")["meta"])["npc_slots"]),
          ([{**SLOT, "character": ""}],) * 2)
    lamp = json.loads(row("items", "lamp")["meta"])
    check("an item without the characters it named", (lamp["owner"], lamp["tracks_character"], lamp["reveals_secret"]), ("", "", None))
    check("a free text as owner stays", json.loads(row("items", "key")["meta"])["owner"], "the miller")
    check("the exported items", sorted(r["id"] for r in tables["items"]), ["belt", "buckle", "coat", "key", "lamp", "ring"])
    check("held items", manifest["held_items"], {i: [ADULT] for i in ("belt", "buckle", "coat", "ring")})
    hall = json.loads(next(r["meta"] for r in tables["rooms"] if r["id"] == "hall"))
    copy = next(r for r in json.loads(next(r["meta"] for r in tables["locations"] if r["id"] == "L1"))["rooms"] if r["id"] == "hall")
    for label, room in (("the room's row", hall), ("its copy in the place's row", copy)):
        check(f"{label}: placements", [(p["id"], p.get("on")) for p in room["layout"]["props"]], [("pl_admin", None), ("pl_on", None)])
        check(f"{label}: items", room["items"], [{"item_id": "lamp", "quantity": 2, "anchors": [{"at": [1.0, 1.0]}, {"at": [2.0, 1.0]}]}])
    check("no item left out still lies in a room", sorted({e["item_id"] for r in tables["rooms"] for e in json.loads(r["meta"]).get("items", [])}
                                                          - {r["id"] for r in tables["items"]}), [])
    check("characters", [{k: c[k] for k in ("name", "refusal")} for c in manifest["characters"]], [{"name": ADULT, "refusal": ""}, {"name": MINOR, "refusal": "under 18"}])
    check("world settings", (manifest["walk_bounds"], manifest["settings"]), ("[1,2]", {"news.title": "The Leaf", "news.style": "dry"}))
    check("config: the world layer without its secret", manifest["config"], {"chat": {"top_p": 0.5}})
    check("world setup", manifest["world_setup"], {"description": "A quiet wood."})
    check("files", sorted(manifest["files"]), EXPECTED_FILES)
    check("every blob holds what the manifest says", wrong_blobs(export, manifest), [])
    check("blobs are copies, not links", [p.name for p in (export / "blobs").iterdir() if p.is_symlink() or p.stat().st_nlink != 1], [])
    everything = {p.relative_to(export).as_posix(): p.name.encode() + p.read_bytes() for p in export.rglob("*") if p.is_file()}
    check("nothing that must stay behind", sorted({(text, name) for text in FORBIDDEN for name, data in everything.items()
                                                    if text.encode() in data}), [])
    check("the refused character: one name and one refusal", everything["exports/1/manifest.json"].count(MINOR.encode()), 1)


#: What the migrations use of their modules without it deciding what they write: general readers and writers with their
#: paths, locks and caches; flags and timers; the building of media; shipped defaults, which are no stored records.
NOT_IN_FINGERPRINT = set("""
    logger LIBRARIES library_root _write_json_atomic reload_clip_caches
    _LOCK _CONFIG_PATH _resolve_instance_path _persist _compose _note_seasons_on_disk
    _DEFAULT_MARKETPLACE_CATALOGS _default_mesh_backend_entries _DEFAULT_PROVIDERS _DEFAULT_IMAGE_USE_CASES
    get_connection get_db_path height_cm _SCALE_FRAME_FLAG _owner_id find_building_model _list_files
    required_rig save_uploaded_model find_model3d FLAG _views_on_plain_first _view_files remake_view _remove
    START_DELAY_S WORLD_FLAG SHARED_KEY _write _warn_once derive reload_catalogs legacy_overlay_path WORLD_TABLE
    _dir _meta_lock SurfaceLibraryCorrupt _write_kind_meta _read_kind_meta _read_blends _files_by_kind
    get_template clear_template_cache _bump_terrain_generation
    world_write_lock _load_world_data list_locations upsert_locations delete_location_row purge_location_references
    get_world_setting set_world_setting _load_gallery_meta _save_gallery_meta get_gallery_dir _remove_location_media
""".split())


#: Around the migrations of a boot, and none themselves: what a variant remembers of them (core.variant_boot).
NO_MIGRATION = {("app/core/variant_boot.py", name) for name in ("before_migrations", "after_migrations")}


def check_engine():
    from app.core import config_schema, engine_stamp
    from app.core.config import SENSITIVE_FIELDS
    named = set()
    for source in ("app/server.py", "app/core/boot_migrations.py"):
        for node in ast.walk(ast.parse((ROOT / source).read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app.") \
                    and any(re.search(r"migrat|_once$", a.name) for a in node.names):
                named |= {(node.module.replace(".", "/") + ".py", a.name) for a in node.names if re.search(r"migrat|_once$", a.name)}
    source = lambda name: (ROOT / name).read_text(encoding="utf-8")  # noqa: E731
    parts = {(module, name) for module, names in engine_stamp.ENGINE_PARTS.items() for name in names}
    whole = set(engine_stamp.ENGINE_FILES) | {p.relative_to(ROOT).as_posix() for p in (ROOT / "app/core").glob("*migrat*.py")}
    check(f"every migration that runs at boot is in the fingerprint ({len(named)})", sorted(n for n in named - parts - NO_MIGRATION if n[0] not in whole), [])
    stored = {module: engine_stamp.source_parts(source(module)) for module in engine_stamp.ENGINE_PARTS}
    check("every listed name exists", sorted(p for p in parts if p[1] not in stored[p[0]]), [])
    used = {(module, node.id) for module, name in parts & {(m, n) for m in stored for n in stored[m]}
            for node in ast.walk(ast.parse(stored[module][name])) if isinstance(node, ast.Name) and node.id in stored[module]}
    check("every helper or constant a listed part uses is listed or left out on purpose",
          sorted(n for n in used - parts if n[1] not in NOT_IN_FINGERPRINT), [])
    check("nothing is left out that nobody uses", sorted(NOT_IN_FINGERPRINT - {n for _, n in used - parts}), [])

    def changed(module, name):
        """Whether one more statement in this function changes the fingerprint."""
        def read(path):
            text = source(path)
            if path != module:
                return text
            old = stored[module][name]
            assert text.count(old) == 1, name
            return text.replace(old, old + "\n    return None")
        return engine_stamp.engine_fingerprint(read) != engine_stamp.engine_stamp()["fingerprint"]

    module = "app/models/world.py"
    check("an unrelated function of a big module leaves it", changed(module, "get_room_name"), False)
    check("a migration, its helper and one in config.py change it",
          [changed(module, "migrate_ground_rooms_once"), changed(module, "ground_room_action"), changed("app/core/config.py", "_migrate_garment_routing")],
          [True, True, True])
    schema = "app/core/world_db_schema.py"
    check("any change of the schema changes it",
          engine_stamp.engine_fingerprint(lambda p: source(p) + ("# x" if p == schema else "")) != engine_stamp.engine_stamp()["fingerprint"])
    imported = [n for n in ast.parse(source("app/server.py")).body if isinstance(n, ast.Import) and n.names[0].name == "app.core.engine_stamp"]
    check("the server takes the stamp at boot", len(imported), 1)
    from app.core.world_db_schema import SCHEMA_VERSION
    check("engine stamp", (engine_stamp.engine_stamp()["schema_version"], len(engine_stamp.engine_stamp()["fingerprint"])), (SCHEMA_VERSION, 64))
    secret_names = set()

    def visit(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, dict) and (value.get("sensitive") is True or value.get("type") == "password"):
                    secret_names.add(key)
                visit(value)
        elif isinstance(node, (list, tuple)):
            for value in node:
                visit(value)
    visit(config_schema.SECTIONS)
    check("the secret fields of the schema are the ones left out", sorted(secret_names - set(SENSITIVE_FIELDS)), [])


def main():
    work = Path(tempfile.mkdtemp(prefix="build-export-"))
    root = work / "world"
    os.environ.update(STORAGE_DIR=str(root), INSTANCE_DIR=str(work / "instance"), ANIMATION_CLIPS_DIR=str(work / "clips"))
    try:
        from app.core import paths
        paths.init(root)
        paths.init_instance(work / "instance")
        logging.disable(logging.INFO)       # the seeding talks; Messages below only needs warnings
        from app.core import build_export, build_state, db
        from app.blender import runner
        runner.is_available = lambda: False
        db.init_schema()
        run(root, build_export, build_state, db)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"FAIL smoke_build_export: {FAILURES}" if FAILURES else "PASS smoke_build_export")
    return 1 if FAILURES else 0


def run(root, build_export, build_state, db):
    from app.core import play_origin, world_dev_runs
    from app.models import world
    export = root / "build_export"
    state_log, export_log = Messages("build_state"), Messages("build_export")
    seed(root)
    before = world_content(root)

    print("a) What the first export holds")
    check("no export yet", build_export.read_current(root), None)
    build_export.collect_state()
    check("collecting writes nothing", export.exists(), False)
    fresh, build_state._FRESH_NS = build_state._FRESH_NS, -1     # every hash may be cached, however fast the smoke runs
    first = build_export.write_export()
    check("result", {k: first[k] for k in ("number", "written", "files")}, {"number": 1, "written": True, "files": 14})
    manifest = build_export.read_current(root)
    check("bytes", first["bytes"], sum((root / p).stat().st_size for p in EXPECTED_FILES))
    check_content(root, export, manifest)
    check("each thing without a side is logged once, over two collections",
          sorted(t.split(":")[1].split(" has ")[0].strip() for t in state_log.texts if "no side" in t),
          ["entry 'outside.txt'", "entry 'zz_unassigned'", "key 'zz_unassigned'", "table 'zz_unassigned'"])
    identity = json.loads((export / "world.json").read_text())
    check("world.json", (sorted(identity), identity["enabled"], manifest["world_id"] == identity["id"]), (["enabled", "id"], True, True))

    print("b) Nothing changed")
    folder = file_hashes(export)
    second = build_export.write_export()
    check("second call", (second["number"], second["written"], second["files"]), (1, False, 14))
    check("no file of the export was touched", file_hashes(export), folder)
    check("the world is untouched", world_content(root) == before)
    (export / "hashes.json").unlink()
    check("a lost hash cache comes back, though nothing changed",
          (build_export.write_export()["written"], (export / "hashes.json").exists()), (False, True))
    folder = file_hashes(export)
    build_export.write_export()
    check("and is not written again", file_hashes(export) == folder)
    build_state._FRESH_NS = fresh
    with db.transaction() as conn:
        conn.execute("UPDATE terrain_areas SET updated_at='2027-01-01'")
        for table in ("rooms", "locations"):
            rows = conn.execute(f"SELECT rowid, meta FROM {table}").fetchall()
            for rowid, meta in rows:
                meta = {**json.loads(meta), "prompt_changed": True}
                for room in meta.get("rooms", []):
                    room["prompt_changed"] = True
                conn.execute(f"UPDATE {table} SET meta=? WHERE rowid=?", (json.dumps(meta), rowid))
        conn.execute("INSERT INTO rules (id, text, meta) VALUES ('evtrule_e2_enter', 'fire', ?)", (json.dumps({"type": "block", "event_id": "e2"}),))
    check("a stamp, a prompt flag and the rule of a random event are no change", build_export.collect_state().signature,
          build_export.read_current(root)["signature"])
    from app.core.build_names import release_names
    texts = {"word": f"nonsense {MINOR.upper()} !", "part": f"nonsense {MINOR}ity !", "adult": f"relationship:{ADULT}>50%", "prose": "night"}
    rules = {"rules": [{"id": k, "meta": json.dumps({"condition": c, "message": f"about {MINOR}"})} for k, c in texts.items()]}
    held, _ = release_names(rules, [ADULT], [MINOR])[:2]
    check("a rejected condition is searched for whole barred names, a message is not",
          ([r["id"] for r in rules["rules"]], held), (["part", "adult", "prose"], {}))

    malformed = {"quoted": f'partner = "{MINOR}"', "list": f"present:{MINOR}, {ADULT}", "note": f"present:{MINOR.title()} (home)",
                 "semicolon": f"night AND present:{MINOR};night", "longer word": f"present:{MINOR}ity", "namesake": f"present:{MINOR} Stone"}
    rules = {"rules": [{"id": k, "meta": json.dumps({"condition": c})} for k, c in malformed.items()]}
    held = release_names(rules, [ADULT, f"{MINOR} Stone"], [MINOR])
    check("a name inside a malformed argument counts, inside a longer name it does not",
          ([r["id"] for r in rules["rules"]], held[0], held[3]), (["longer word", "namesake"], {"namesake": [f"{MINOR} Stone"]}, 4))

    signature = build_export.read_current(root)["signature"]

    def hall_items(change):
        """The signature and the hall's items after ``change`` of the entries, in both places that store them."""
        with db.transaction() as conn:
            for table, where in (("rooms", "id='hall'"), ("locations", "id='L1'")):
                meta = json.loads(conn.execute(f"SELECT meta FROM {table} WHERE {where}").fetchone()[0])
                room = meta if table == "rooms" else next(r for r in meta["rooms"] if r["id"] == "hall")
                room["items"] = change(room["items"])
                conn.execute(f"UPDATE {table} SET meta=? WHERE {where}", (json.dumps(meta),))
        state = build_export.collect_state()
        room = json.loads(next(r["meta"] for r in state.tables["rooms"] if r["id"] == "hall"))
        return state.signature == signature, [(e["item_id"], e["quantity"], len(e.get("anchors", []))) for e in room["items"]]

    with db.transaction() as conn:
        stored = json.loads(conn.execute("SELECT meta FROM rooms WHERE id='hall'").fetchone()[0])["items"]
    check("a lamp fewer, lying elsewhere: in the state, but no change", hall_items(lambda entries: [
        {**e, "quantity": 2, "anchors": [{"at": [5.0, 3.0]}]} if e["item_id"] == "lamp" else e for e in entries]), (True, [("lamp", 1, 1)]))
    check("an entry more is a change", hall_items(lambda _: [*stored, {"item_id": "key", "quantity": 1}]), (False, [("lamp", 2, 2), ("key", 1, 0)]))
    check("an entry gone is a change", hall_items(lambda _: [e for e in stored if e["item_id"] != "lamp"]), (False, []))
    check("as before", hall_items(lambda _: list(stored)), (True, [("lamp", 2, 2)]))

    print("c) Changes")
    known = blobs(export)
    sidecar = root / "props/chair/sidecar.json"
    sidecar.write_text(sidecar.read_text() + "\n")
    check("a changed sidecar", (build_export.write_export()["number"], len(blobs(export) - known), len(known - blobs(export))), (2, 1, 0))
    original = build_state.engine_stamp
    build_state.engine_stamp = lambda: {"schema_version": 0, "fingerprint": "other code"}
    changed = build_export.collect_state().signature
    build_state.engine_stamp = original
    check("other code is a change", changed != build_export.read_current(root)["signature"])
    for i in (3, 4, 5):
        put(root, "ui/messaging_frame.png", f"frame {i}")
        build_export.write_export()
    kept = {info["sha256"] for n in "345" for info in json.loads((export / "exports" / n / "manifest.json").read_text())["files"].values()}
    check("5 exports leave 3", numbers(export), ["3", "4", "5"])
    check("only their blobs are left", blobs(export) == kept)
    cache, name, frame = build_state.HashCache(root), "ui/messaging_frame.png", root / "ui/messaging_frame.png"
    look = lambda: build_state.look_of(frame.stat())  # noqa: E731
    os.utime(frame, ns=(10 ** 18, 10 ** 18))
    first_look = look()
    cache.of(name, first_look)
    check("the hash of a file that just changed is not cached", name in cache.known, False)
    build_state._FRESH_NS, fresh = -1, build_state._FRESH_NS
    cache.of(name, first_look)
    build_state._FRESH_NS = fresh
    time.sleep(0.05)    # longer than a tick of the file system's clock
    frame.write_bytes(b"frame X")
    os.utime(frame, ns=(10 ** 18, 10 ** 18))
    check("the cache answers for the same look, but not for other bytes of the same size and time",
          (cache.of(name, first_look), cache.of(name, look())), tuple(hashlib.sha256(x).hexdigest() for x in (b"frame 5", b"frame X")))
    frame.write_bytes(b"frame 5")
    check("the id of the world stays", json.loads((export / "world.json").read_text()), identity)
    (root / "ui/messaging_frame.json").unlink()
    build_export.write_export()
    check("a removed file leaves the list", "ui/messaging_frame.json" in build_export.read_current(root)["files"], False)

    print("d) The world moves while it is read")
    copy_file, frame, rounds = build_export._copy_file, root / "ui/messaging_frame.png", []

    def restless(source, target, times):
        if source == frame and len(rounds) < times:
            rounds.append(1)
            frame.write_bytes(b"changed %d of %d" % (len(rounds), times))
        return copy_file(source, target)

    frame.write_bytes(b"before the copy")
    build_export._copy_file = lambda s, t: restless(s, t, 1)
    result = build_export.write_export()
    manifest = build_export.read_current(root)
    check("changed once: written in the second round, with the bytes that are there",
          (result["number"], len(rounds), manifest["files"]["ui/messaging_frame.png"]["sha256"], wrong_blobs(export, manifest)),
          (7, 1, hashlib.sha256(b"changed 1 of 1").hexdigest(), []))
    rounds.clear()
    frame.write_bytes(b"before the copy 2")
    build_export._copy_file = lambda s, t: restless(s, t, 99)
    try:
        build_export.write_export()
        outcome = "written"
    except build_export.ExportUnstable:
        outcome = "ExportUnstable"
    build_export._copy_file = copy_file
    check("changing all the time: given up after 3 rounds, the last export stays", (outcome, len(rounds), build_export.read_current(root)["number"]),
          ("ExportUnstable", 3, 7))
    collect, outcome = play_origin.collect, []

    def writes_meanwhile(conn):
        def write():
            place = world.get_location_by_id("L2")
            place["description"] = "written meanwhile"
            outcome.append(world.upsert_location(place, sync_world=False))
        writer = threading.Thread(target=write)
        writer.start()
        writer.join(4)      # below SQLite's busy timeout of 5 s: a blocked writer is still waiting then
        outcome.append(writer.is_alive())
        return collect(conn)

    play_origin.collect = writes_meanwhile
    state = build_export.collect_state()
    play_origin.collect = collect
    check("a writer is not held up while the records are read", outcome, [True, False])
    rooms = conn_text(state.tables)
    check("and its change is not in this state, but in the next", ("written meanwhile" in rooms, "written meanwhile" in conn_text(build_export.collect_state().tables)),
          (False, True))

    from app.core import props
    from app.models import inventory, world_props
    shared = sorted(i["id"] for i in inventory._load_shared_items())[0]

    def appears(make):
        """The state when ``make`` runs right after the first look at the files, and how often the files were looked at."""
        scan, looks = build_state._scan, []

        def first_then_make(folder):
            seen = scan(folder)
            looks.append(1)
            if len(looks) == 1:
                make()
            return seen

        build_state._scan = first_then_make
        try:
            return build_export.collect_state(), len(looks)
        finally:
            build_state._scan = scan

    def bench():
        props.create_prop(name="Bench", prop_id="bench", width_m=1.0, depth_m=0.5, height_m=0.5)
        world_props.save_world_prop({"id": "wp_bench", "prop_id": "bench", "x": 3.0, "z": 3.0, "yaw_deg": 0.0, "offset_y": 0.0})

    state, looks = appears(bench)
    check("a prop that appears before the records are read is there with its files",
          (any(r["prop_id"] == "bench" for r in state.tables["world_props"]), "props/bench/sidecar.json" in state.files, looks), (True, True, 4))
    state, looks = appears(lambda: put(root, f"items/{shared}/1.png", "shared"))
    check("so are the files of a shared item", (f"items/{shared}/1.png" in state.files, looks), (True, 4))

    def broken(table, where, column="meta", texts=("{half", "[]")):
        """What the export says about a record whose details are no JSON object."""
        kept = db.get_connection().execute(f"SELECT {column} FROM {table} WHERE {where}").fetchone()[0]
        number, said = build_export.read_current(root)["number"], "written"
        for text in texts:
            with db.transaction() as conn:
                conn.execute(f"UPDATE {table} SET {column}=? WHERE {where}", (text,))
            try:
                build_export.write_export()
            except Exception as e:  # noqa: BLE001 - the type is checked with the text
                said = f"{type(e).__name__}: {e}"
        with db.transaction() as conn:
            conn.execute(f"UPDATE {table} SET {column}=? WHERE {where}", (kept,))
        return said, build_export.read_current(root)["number"] == number

    for label, table, where, names in (("place", "locations", "id='L2'", ("L2", "Hill")), ("room", "rooms", "id='shed'", ("L1", "shed", "Shed")),
                                       ("rule", "rules", "id='r1'", ("r1",)), ("item", "items", "id='key'", ("key",))):
        said, stays = broken(table, where)
        check(f"an unreadable {label} refuses the export and is named",
              (said.startswith("RecordUnreadable: "), [n for n in names if n not in said], stays), (True, [], True))

    said, stays = broken("locations", "id='L1'", "accessible_when", ("[half",))
    check("so do unreadable entry conditions", (said.startswith("RecordUnreadable: "), "accessible_when" in said and "L1" in said, stays), (True,) * 3)

    print("e) The process dies before current.json")
    write_json = build_export.write_json

    def dies(path, value):
        if path.name == "current.json":
            raise KeyboardInterrupt
        write_json(path, value)

    build_export.write_json = dies
    try:
        build_export.write_export()
    except KeyboardInterrupt:
        pass
    build_export.write_json = write_json
    manifest = build_export.read_current(root)
    check("the export before stays valid", (manifest["number"], wrong_blobs(export, manifest), "8" in numbers(export)), (7, [], True))
    put(export, "exports/.8.tmp/manifest.json", "{")
    put(export, "blobs/.half.tmp", "half")
    check("the next one gets a new number and sweeps", (build_export.write_export()["number"], numbers(export)), (9, ["6", "7", "9"]))
    check("no aborted blob is left", [b for b in blobs(export) if b.startswith(".")], [])

    print("f) One writer")
    busy = []

    def second_writer(source, target):
        if not busy:
            try:
                build_export.write_export()
                busy.append("written")
            except build_export.ExportBusy:
                busy.append("ExportBusy")
        return copy_file(source, target)

    frame.write_bytes(b"one writer")
    build_export._copy_file = second_writer
    check("a second call during an export", (build_export.write_export()["written"], busy), (True, ["ExportBusy"]))
    build_export._copy_file = copy_file
    run_id = world_dev_runs.create_run("task", "model", "provider", "u1", 1, 1)
    try:
        build_export.write_export()
        outcome = "written"
    except build_export.ExportBusy:
        outcome = "ExportBusy"
    check("an open World Dev run", outcome, "ExportBusy")
    world_dev_runs.set_status(run_id, "accepted")
    check("after it was accepted", build_export.write_export()["written"], False)
    check("nothing went wrong unseen", [t for t in export_log.texts if "could not" in t], [])

    check_names(root, export, build_export, build_state)
    check_play_room(root, export, build_export, db)

    print("i) By hand or by itself")
    with db.transaction() as conn:
        for table, where in (("rooms", "id='hall'"), ("locations", "id='L1'")):
            meta = json.loads(conn.execute(f"SELECT meta FROM {table} WHERE {where}").fetchone()[0])
            room = meta if table == "rooms" else next(r for r in meta["rooms"] if r["id"] == "hall")
            next(e for e in room["items"] if e["item_id"] == "lamp")["quantity"] -= 1
            conn.execute(f"UPDATE {table} SET meta=? WHERE {where}", (json.dumps(meta),))
    check("one lamp fewer: the tick, the button, the button again, the tick",
          [build_export.tick(), build_export.write_export()["written"], build_export.write_export()["written"], build_export.tick()],
          ["unchanged", True, False, "unchanged"])

    print("j) The engine stamp and the secret fields")
    check_engine()


def blob_json(export, manifest, path):
    return json.loads((export / "blobs" / manifest["files"][path]["sha256"]).read_bytes())


def named_in(value, barred, where=""):
    """Where a structured value is a barred name or an address below that character's folder."""
    if isinstance(value, dict):
        return [hit for k, v in value.items() for hit in named_in(k, barred, where) + named_in(v, barred, f"{where}/{k}")]
    if isinstance(value, list):
        return [hit for i, v in enumerate(value) for hit in named_in(v, barred, f"{where}/{i}")]
    text = unquote(value).casefold() if isinstance(value, str) else ""
    if text[:1] in ("{", "["):      # a document stored as a text
        try:
            return named_in(json.loads(value), barred, where)
        except ValueError:
            pass
    return [where] if any(text == name or f"characters/{name}/" in text for name in barred) else []


def nothing_barred(export, manifest):
    """Every structured place of the manifest and of every exported JSON file that names somebody who stays behind."""
    documents = {"manifest": {k: v for k, v in manifest.items() if k != "characters"}}
    documents.update({p: blob_json(export, manifest, p) for p, info in manifest["files"].items()
                      if p.endswith(".json") and (export / "blobs" / info["sha256"]).read_bytes()[:1] in b"{["})
    return {p: hits for p, d in documents.items() if (hits := named_in(d, (MINOR, NPC)))}


def check_names(root, export, build_export, build_state):
    print("g) Names in files")
    fresh, build_state._FRESH_NS = build_state._FRESH_NS, -1
    of = lambda name, file: {"image": f"/characters/{name}/images/{file}.png"}  # noqa: E731
    wood = {"image": "/world/locations/L1/gallery/1.png"}
    variant = lambda n, **more: {"stem": f"model-v{n}", "active": True, "width_m": 1.0, "depth_m": 0.1, "height_m": 1.0, **more}  # noqa: E731
    frame = {"name": "Frame", "model_variants": [
        variant(1, slot_values={"panel": of(MINOR, f"{MINOR}_1")}, label=f"{MINOR}_1"),
        variant(2, slot_values={"left": of(MINOR, f"{MINOR}_1"), "right": wood}, label=f"{MINOR}_1, 1"),
        variant(3, slot_values={"panel": wood}, label=f"{MINOR.title()}_7"),
        variant(4, slot_values={"panel": of(NPC.replace("-", "%2D"), "x")}, label="Passing")]}
    portrait = {"name": "Portrait", "model_variants": [variant(1, slot_values={"panel": of(ADULT, f"{ADULT}_1")}, label=f"{ADULT}_1")]}
    gallery = {"rooms": {"1.png": "hall"}, "image_metas": {"1.png": {"backend": "b", "reference_paths": {
        "a": f"characters/{MINOR}/images/1.png", "room": "world_gallery/L1/1.png"}}}}
    texts = {"props/frame/sidecar.json": json.dumps(frame, indent=1), "props/portrait/sidecar.json": json.dumps(portrait, indent=1),
             "world_gallery/L1/gallery_meta.json": json.dumps(gallery), "world_gallery/L1/prompts.json": json.dumps({"1.png": "a wood"}),
             "door_models/d1/meta.json": json.dumps({"sig": "d1", "made_from": [f"/characters/{MINOR}/images/1.png", "oak"]})}
    for path, text in texts.items():
        put(root, path, text)
    check("written", build_export.write_export()["written"])
    manifest = build_export.read_current(root)
    shown = lambda path: [(v.get("slot_values"), v.get("label")) for v in blob_json(export, manifest, path)["model_variants"]]  # noqa: E731
    check("the frame", shown("props/frame/sidecar.json"), [(None, None), ({"right": wood}, "1"), ({"panel": wood}, "1"), (None, "Passing")])
    check("the rest of its variants stays", [v["stem"] for v in blob_json(export, manifest, "props/frame/sidecar.json")["model_variants"]],
          [f"model-v{n}" for n in (1, 2, 3, 4)])
    check("the portrait is what the world has", manifest["files"]["props/portrait/sidecar.json"]["sha256"],
          hashlib.sha256(texts["props/portrait/sidecar.json"].encode()).hexdigest())
    check("held props", manifest.get("held_props"), {"portrait": [ADULT]})
    check("a gallery's metadata", blob_json(export, manifest, "world_gallery/L1/gallery_meta.json"),
          {"rooms": {"1.png": "hall"}, "image_metas": {"1.png": {"backend": "b", "reference_paths": {"room": "world_gallery/L1/1.png"}}}})
    check("a door's", blob_json(export, manifest, "door_models/d1/meta.json"), {"sig": "d1", "made_from": ["oak"]})
    check("no structured place names who stays behind", nothing_barred(export, manifest), {})
    everything = {p: (export / "blobs" / info["sha256"]).read_bytes() for p, info in manifest["files"].items()}
    check("nor does any text of a file", [p for p, data in everything.items() if MINOR.encode() in data.lower() or NPC.encode() in data], [])
    check("every blob holds what the manifest says", wrong_blobs(export, manifest), [])
    folder = file_hashes(export)
    check("again: nothing written, nothing touched", (build_export.write_export()["written"], file_hashes(export) == folder), (False, True))
    (export / "hashes.json").unlink()
    check("the same without the hash cache", build_export.write_export()["written"], False)
    build_state._FRESH_NS = fresh
    check("the world keeps its files", {p: (root / p).read_text() for p in texts}, texts)

    copy_file, sidecar = build_export._copy_file, root / "props/frame/sidecar.json"

    def changes(source, target):
        sidecar.write_text(json.dumps({**frame, "name": "Old frame"}))
        return copy_file(source, target)

    put(root, "ui/messaging_frame.png", "one more file to copy")
    build_export._copy_file = changes
    build_export.write_export()
    build_export._copy_file = copy_file
    manifest = build_export.read_current(root)
    check("changed while files are copied: what was read", (blob_json(export, manifest, "props/frame/sidecar.json")["name"], wrong_blobs(export, manifest)),
          ("Frame", []))
    build_export.write_export()
    manifest = build_export.read_current(root)
    check("... the next one has it", (blob_json(export, manifest, "props/frame/sidecar.json")["name"], wrong_blobs(export, manifest)), ("Old frame", []))
    put(root, "door_models/d1/meta.json", f'{{"made_from": "/characters/{MINOR}/images/1.png", ')
    try:
        said = str(build_export.write_export())
    except build_export.RecordUnreadable as e:
        said = str(e)
    check("a damaged file that names them refuses the export and is named", "door_models/d1/meta.json" in said)
    (root / "door_models/d1/meta.json").unlink()


def check_play_room(root, export, build_export, db):
    print("h) A room made in play")
    from app.models import world
    attic = world.add_room("L1", "Attic", "zz-attic", sync_world=False, origin="play")["id"]
    door = lambda to, kind="door": {"edge": "N", "at": 0.5, "width_m": 1.0, "height_m": 2.0, "sill_m": 0, "type": kind, "to": to}  # noqa: E731
    place = world.get_location_by_id("L1")
    hall, room = (next(r for r in place["rooms"] if r["id"] == i) for i in ("hall", attic))
    hall["layout"]["openings"] = [door(attic), door("shed"), door(attic, "window")]
    room["layout"] = {"x": 0, "y": 4, "w": 4, "d": 4, "props": [{"id": "pl_attic", "prop_id": "chair", "at": [1.0, 1.0]}], "openings": [door("hall")]}
    room["items"] = [{"item_id": "lamp", "quantity": 1}, {"item_id": "pin", "quantity": 1}]
    place.update(entry_room=attic, background_images=["1.png", "2.png"], npc_slots=[{**SLOT, "character": "", "room": attic}, {**SLOT, "character": "", "room": "hall"}])
    room.pop("origin", None)        # an editor sends the room without its mark
    with db.transaction() as conn:
        conn.execute("INSERT INTO items (id, name, category, meta, created_at, updated_at) VALUES ('pin', 'zz-pin', 'tool', '{}', ?, ?)", (STAMP,) * 2)
        conn.execute("INSERT INTO inventory_items (character_name, item_id, acquired_at) VALUES (?, 'pin', ?)", (MINOR, STAMP))
    assert world.upsert_location(place, sync_world=False)
    texts = {"world_gallery/L1/2.png": "zz-two", "world_gallery/L1/3.png": "zz-three",
             "world_gallery/L1/gallery_meta.json": json.dumps({
                 "rooms": {"1.png": "hall", "2.png": attic, "3.png": attic}, "image_types": {"1.png": "day", "3.png": "night"},
                 "image_metas": {"1.png": {"backend": "b"}, "2.png": {"backend": "b"}, "3.png": {"source": "2.png"}}}),
             "world_gallery/L1/prompts.json": json.dumps({"1.png": "a wood", "2.png": "zz-two"}),
             f"locations/L1/model3d/room_{attic}.glb": "zz-model", f"locations/L1/model3d/room_{attic}_17.json": "{}",
             "locations/L1/model3d/room_hall.glb": "the hall",
             "locations/L1/model3d/selection.json": json.dumps({"room_hall": {"full": "room_hall.glb"}, f"room_{attic}": {"full": f"room_{attic}.glb"}})}
    for path, text in texts.items():
        put(root, path, text)
    build_export.write_export()
    manifest = build_export.read_current(root)
    tables = manifest["tables"]
    row = next(r for r in tables["locations"] if r["id"] == "L1")
    meta = json.loads(row["meta"])
    check("the rooms", (sorted(r["id"] for r in tables["rooms"]), [r["id"] for r in meta["rooms"]]), (["hall", "shed", "yard"], ["hall", "shed"]))
    for label, room in (("the hall's row", json.loads(next(r["meta"] for r in tables["rooms"] if r["id"] == "hall"))), ("its copy", meta["rooms"][0])):
        check(f"{label}: the openings", [(o["type"], o.get("to")) for o in room["layout"]["openings"]], [("door", "shed"), ("window", None)])
    check("entry room, slots, backgrounds in both copies", (meta.get("entry_room"), [s["room"] for s in meta["npc_slots"]], meta["background_images"],
                                                            json.loads(row["background_images"])), (None, ["", "hall"], ["1.png"], ["1.png"]))
    check("the item that lay there and hangs on a refused character", [r["id"] for r in tables["items"] if r["id"] == "pin"], [])
    check("the files of the place", [p for p in sorted(manifest["files"]) if "/L1/" in p],
          ["locations/L1/model3d/building.glb", "locations/L1/model3d/room_hall.glb", "locations/L1/model3d/selection.json",
           "world_gallery/L1/1.png", "world_gallery/L1/gallery_meta.json", "world_gallery/L1/prompts.json"])
    check("what the gallery says", blob_json(export, manifest, "world_gallery/L1/gallery_meta.json"),
          {"rooms": {"1.png": "hall"}, "image_types": {"1.png": "day"}, "image_metas": {"1.png": {"backend": "b"}}})
    check("the prompts", blob_json(export, manifest, "world_gallery/L1/prompts.json"), {"1.png": "a wood"})
    check("the chosen models", blob_json(export, manifest, "locations/L1/model3d/selection.json"), {"room_hall": {"full": "room_hall.glb"}})
    everything = json.dumps(manifest).encode() + b"".join((export / "blobs" / i["sha256"]).read_bytes() for i in manifest["files"].values())
    check("nothing speaks of it", [t for t in (attic, "zz-attic", "pl_attic", "zz-pin", "zz-two", "zz-three", "zz-model", '"origin": "play"') if t.encode() in everything], [])
    check("every blob holds what the manifest says", wrong_blobs(export, manifest), [])
    check("no change after it", build_export.write_export()["written"], False)


def conn_text(tables):
    return json.dumps(tables, ensure_ascii=False)


if __name__ == "__main__":
    sys.exit(main())
