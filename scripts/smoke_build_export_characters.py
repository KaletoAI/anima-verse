#!/usr/bin/env python3
"""Smoke: what a build export says about the characters of a world (app/core/build_characters.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_build_export_characters.py

Runs on a world in a temp folder, without a server, a job or an LLM. The rows are written by hand, so that nothing but what is
listed here lies in the world. Expected values, by hand from docs/superpowers/plans/2026-12-24-world-variants-stage4.md
(decisions 1, 2 and 6, Task 1):

The characters
  demo-one     30       everything: accepted
  demo-twin    no age   a body of demo-one: accepted, its leader is 30. Two secrets lie under demo-one, the mind of both
  Demo Örtel   "18"     a space and an umlaut, nothing else: accepted
  demo-minor   17 -> under 18 · demo-none "" -> no age · demo-vague "ca. 20" -> age is not a plain number
  demo-shade   no age   a body of demo-minor -> under 18, the reason of its leader
  demo-guest   40       a temporary NPC: not listed at all

demo-one in the manifest
  profile      age, height, character_appearance, profile_image, full_body_reference, body_shape, garment_fit_settings and
               zz_field, which a package adds to the template. NOT: mood, place, journey (local), zz_flag (a state flag that is
               set), zz_off (one that was cleared: false, no stamp), zz_new (nobody knows it: one warning in two exports)
  soul         personality "calm"; once: goals "rest". The twin shares soul, beliefs, lessons with its leader: of its own
               files soul.md is not read, personality.md is
  once.config  tts_voice, chat_mode, calm_hourly. NOT: known_locations, away_note (local), api_key (a secret), zz_conf (unknown)
  home         L1 / hall. The twin's home is a room made in play: place L1, no room. Demo Örtel has none
  worn         top = coat, hair = bob; a made piece (relic, made in play) is not in the export and not worn there
  inventory    bob 1, coat 1, key 2 - in the order of their ids; relic is left out; the key came from demo-minor: the way it
               came stays, the giver does not
  outfits      s1 with coat and its picture, hairstyle bob; the relic is taken out of its pieces
  schedule     enabled, one slot
Files of demo-one (each content is its own path, so every blob is told apart)
  look    images/me.png (the profile image) · model_refs/references/full.png · body_heads/h1.npz
  models  model_refs/tpose_base00000001.png + .json · model3d/base00000001.glb + .json · garments/coat_f1.json
          the T-pose lists demo-minor and a picture of theirs beside its own character: only its own is left
          the garment's record says which character the drape came from (demo-minor): the exported one says "(another character)",
          which no character can be called
  once    outfits/s1.png · skills/zz_skill.json without last_run_timestamp and without its api_key
  shown   images/shown.png, which hangs on the prop "frame"
  NOT     images/play.png, images/me.json, drafts/, rollback/, attempts/, .process-1/, outfits/mood.png, documents/, the pose
          of a state (pose_x-p0123abcd.png), a model of a retired state (x-s0123abcd.glb), skills/zz_cache.json, .cache/

Signature: the same after mood, place, one key more, a photo, a goal and a new hourly rate; another one after a changed
appearance, soul text, model or T-pose, each. The automatic is silent about the first group, the button writes it: n + 1 with
the new inventory. The export lists no folder of a refused character or an NPC and opens none of their files; the age check
(variant_age.refusal_of) reads their profile through the general reader, which opens the soul texts, as before this stage.

The check once a minute: demo-one has 4 JSON records that leave (T-pose, model, garment, skill). The first check after an export reads them, the next one none. One changed: that one,
and the export it leads to holds the new bytes. A character more in the world: all 4, and the garment that names them does not any more. One deleted: nothing is
remembered of it. A record as young as its clock tick is read every time.

Damaged columns: demo-one's outfit pieces, schedule slots and the meta of two inventory items are no JSON. Each leaves empty, with one
warning per column (3) in two rounds. Its config_json is none either: "profile not readable" for demo-one and its body, and no file of theirs.
"""
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FAILURES = []
STAMP = "2026-01-01T00:00:00+00:00"
ONE, TWIN, FAR = "demo-one", "demo-twin", "Demo Örtel"
MINOR, NONE, VAGUE, SHADE, GUEST = "demo-minor", "demo-none", "demo-vague", "demo-shade", "demo-guest"
LEFT = (MINOR, NONE, VAGUE, SHADE, GUEST)
REASONS = {MINOR: "under 18", NONE: "no age", VAGUE: "age is not a plain number", SHADE: "under 18"}
#: In every file and text of somebody who stays behind.
BARRED = "zz-barred"

FOLLOWS = {
    "age": 30, "height": 172, "character_appearance": "short and quiet", "profile_image": "me.png",
    "full_body_reference": {"image": "full.png", "sha256": "0" * 64, "origin": "generated"},
    "body_shape": {"source": "picture", "head": {"id": "h1"}}, "garment_fit_settings": {"coat": {"depth": 1}}, "zz_field": "kept"}
STAYS = {"current_feeling": "zz-mood", "place": {"id": "zz-place"}, "journey": {"target": "zz-journey"}, "zz_flag": "zz-flag",
         "zz_off": False, "zz_new": "zz-unknown", "character_name": ONE}
CARRIED = {
    "look": ["body_heads/h1.npz", "images/me.png", "model_refs/references/full.png"],
    "models": ["garments/coat_f1.json", "model3d/base00000001.glb", "model3d/base00000001.json",
               "model_refs/tpose_base00000001.json", "model_refs/tpose_base00000001.png"],
    "once": ["outfits/s1.png", "skills/zz_skill.json"],
    "shown": ["images/shown.png"]}
LEFT_LYING = ("images/play.png", "images/me.json", "model_refs/drafts/d.png", "model_refs/pose_x-p0123abcd.png", "model3d/x-s0123abcd.glb",
              "model3d/rollback/x/a.glb", "model3d/.process-1/a.glb", "garments/attempts/a.glb", "outfits/mood.png",
              "documents/a.md", ".cache/portraits/a.png", "skills/zz_cache.json", "model_refs/references/older.png")


def check(label, actual, expected=True):
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n         got      {actual!r}\n         expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


class Messages(logging.Handler):
    """Collects what a logger says instead of printing it."""

    def __init__(self, name):
        super().__init__(logging.WARNING)
        self.texts, logger = [], logging.getLogger(name)
        logger.addHandler(self)
        logger.propagate = False

    def emit(self, record):
        self.texts.append(record.getMessage())


def put(root, path, content):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def person(conn, name, profile, config=None, template="human-default", state=None):
    conn.execute("INSERT INTO characters (name, template, profile_json, config_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                 (name, template, json.dumps({**profile, "template": template}), json.dumps(config or {}), STAMP, STAMP))
    conn.execute("INSERT INTO character_state (character_name, meta) VALUES (?, ?)", (name, json.dumps(state or {})))


def carry(conn, name, item, quantity=1, meta=None):
    conn.execute("INSERT INTO inventory_items (character_name, item_id, quantity, acquired_at, meta) VALUES (?, ?, ?, ?, ?)",
                 (name, item, quantity, STAMP, json.dumps(meta or {})))


def seed(root):
    from app.core import props
    from app.core.db import transaction
    from app.models import world
    assert world.upsert_location({"id": "L1", "name": "Wood", "rooms": [
        {"id": "hall", "name": "Hall", "items": [{"item_id": "key", "quantity": 1}]},
        {"id": "nook", "name": "Nook", "origin": "play"}]}, sync_world=False)
    props.create_prop(name="Frame", prop_id="frame", width_m=0.5, depth_m=0.1, height_m=0.5)
    with transaction() as conn:
        for item, meta in (("bob", {"owner": ONE}), ("coat", {}), ("key", {}), ("relic", {"origin": "play"})):
            conn.execute("INSERT INTO items (id, name, category, meta, created_at, updated_at) VALUES (?, ?, 'tool', ?, ?, ?)",
                         (item, item, json.dumps(meta), STAMP, STAMP))
        person(conn, ONE, {**FOLLOWS, **STAYS, "equipped_options": {"boot_hem": "over"}}, {
            "tts_voice": "low", "chat_mode": "single", "calm_hourly": 2, "home_location": "L1", "home_room": "hall",
            "known_locations": ["zz-known"], "away_note": "zz-away", "api_key": "zz-key", "zz_conf": "zz-unknown"},
            state={"equipped_pieces": {"top": "coat", "neck": "relic"}, "equipped_items": ["relic"],
                   "equipped_mesh_pieces": {"hair": "bob"}, "state_flag_since": {"zz_flag": "Y0001-D001T00:00:00"}})
        person(conn, TWIN, {"linked_to": ONE, "height": 180}, {"home_location": "L1", "home_room": "nook"})
        person(conn, FAR, {"age": "18"})
        person(conn, MINOR, {"age": 17, "character_appearance": BARRED}, {"tts_voice": BARRED})
        person(conn, NONE, {"age": "", "character_appearance": BARRED})
        person(conn, VAGUE, {"age": "ca. 20", "character_appearance": BARRED})
        person(conn, SHADE, {"linked_to": MINOR, "character_appearance": BARRED})
        person(conn, GUEST, {"age": 40, "character_appearance": BARRED}, template="npc-temporary")
        carry(conn, ONE, "relic")
        carry(conn, ONE, "key", 2, {"obtained_from": MINOR, "obtained_method": "gift"})
        carry(conn, ONE, "coat")
        carry(conn, ONE, "bob")
        conn.execute("INSERT INTO outfits_sets (id, character_name, name, pieces, image, meta, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     ("s1", ONE, "Walk", json.dumps(["coat", "relic"]), "s1.png", json.dumps({"hairstyle": "bob"}), STAMP))
        conn.execute("INSERT INTO daily_schedules (character_name, enabled, slots) VALUES (?, 1, ?)", (ONE, json.dumps([{"hour": 8}])))
        for who, count in ((ONE, 2), (MINOR, 1)):
            for _ in range(count):
                conn.execute("INSERT INTO secrets (character_name, content) VALUES (?, 'zz-secret')", (who,))
    folder = f"characters/{ONE}"
    for path in (*(p for group in CARRIED.values() for p in group), *LEFT_LYING):
        put(root, f"{folder}/{path}", f"bytes of {path}" if path in sum(CARRIED.values(), []) else "zz-lying")
    put(root, f"{folder}/model_refs/tpose_base00000001.json", json.dumps({
        "characters": [ONE, MINOR], "reference_images": [f"{MINOR}_1.png", f"{ONE}_2.png"], "base_identity": "base00000001"}))
    put(root, f"{folder}/model3d/base00000001.json", json.dumps({"character": ONE, "rig": "mixamo"}))
    put(root, f"{folder}/garments/coat_f1.json", json.dumps({"transfer": {"from_character": MINOR, "from_tsig": "t1"}}))
    put(root, f"{folder}/skills/zz_skill.json", json.dumps({"enabled": True, "last_run_timestamp": "zz-run", "api_key": "zz-key"}))
    put(root, f"{folder}/soul/personality.md", "calm")
    put(root, f"{folder}/soul/goals.md", "rest")
    put(root, f"characters/{TWIN}/soul/soul.md", "zz-stale")
    put(root, f"characters/{TWIN}/soul/personality.md", "loud")
    put(root, f"characters/{FAR}/model3d/base00000002.glb", "far")
    for name in LEFT:
        for path in ("images/me.png", "images/shown.png", "model3d/base00000003.glb", "soul/personality.md", "skills/a.json"):
            put(root, f"characters/{name}/{path}", BARRED)
    sidecar = root / "props/frame/sidecar.json"
    document = json.loads(sidecar.read_text(encoding="utf-8"))
    document["variants"] = [{"label": "a", "slot_values": {
        "front": {"image": f"/characters/{ONE}/images/shown.png?v=1"}, "back": {"image": f"/characters/{MINOR}/images/shown.png"},
        "side": {"image": f"/characters/{ONE}/images/gone.png"}}}]
    sidecar.write_text(json.dumps(document), encoding="utf-8")


def blob(export, info):
    return (export / "blobs" / info["sha256"]).read_text(encoding="utf-8")


def edit_profile(name, **values):
    from app.core.db import transaction
    with transaction() as conn:
        profile = json.loads(conn.execute("SELECT profile_json FROM characters WHERE name=?", (name,)).fetchone()[0])
        conn.execute("UPDATE characters SET profile_json=? WHERE name=?", (json.dumps({**profile, **values}), name))


def main() -> int:
    from app.core import paths
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "world"
        paths.init(root)
        paths.init_instance(Path(tmp) / "instance")
        from app.core import build_characters, build_export, build_state, character_name, config, db
        from app.models import character_template
        db.init_schema()
        put(root, "config.json", "{}")
        config.load(root / "config.json")
        # a package's field: the template is cached, so it is added to the cached copy
        template = character_template.get_template("human-default")
        template["sections"][0]["fields"].append({"key": "zz_field", "type": "text"})
        character_template._template_cache["human-default"] = template
        seed(root)
        said = Messages("build_state")
        opened, looked, real_scan = [], [], os.scandir

        def watched(path="."):
            looked.append(str(path))
            return real_scan(path)

        sys.addaudithook(lambda event, args: opened.append(str(args[0])) if event == "open" else None)
        os.scandir = watched
        try:
            first = build_export.write_export()
        finally:
            os.scandir = real_scan
        export = root / "build_export"
        manifest = build_export.read_current(root)
        people = {c["name"]: c for c in manifest["characters"]}

        print("a) The entries")
        check("format", manifest["format"], 3)
        check("who is in it", sorted(people), sorted([ONE, TWIN, FAR, *REASONS]))
        check("name and reason, nothing else", [people[n] for n in sorted(REASONS)],
              [{"name": n, "refusal": REASONS[n]} for n in sorted(REASONS)])
        check("the whole entry", people[ONE], {
            "name": ONE, "refusal": "", "template": "human-default", "linked_to": "", "secrets": 2, "profile": FOLLOWS,
            "soul": {"personality": "calm"}, "once": {
                "profile": {"equipped_options": {"boot_hem": "over"}},
                "config": {"tts_voice": "low", "chat_mode": "single", "calm_hourly": 2}, "soul": {"goals": "rest"},
                "worn": {"pieces": {"top": "coat"}, "items": [], "mesh_pieces": {"hair": "bob"}},
                "inventory": [{"item_id": "bob", "quantity": 1, "meta": {}}, {"item_id": "coat", "quantity": 1, "meta": {}},
                              {"item_id": "key", "quantity": 2, "meta": {"obtained_method": "gift"}}],
                "outfits": [{"id": "s1", "name": "Walk", "pieces": ["coat"], "image": "s1.png", "meta": {"hairstyle": "bob"}}],
                "schedule": {"enabled": True, "slots": [{"hour": 8}], "meta": {}},
                "home": {"location": "L1", "room": "hall"}}})
        twin, nothing = people[TWIN], {"pieces": {}, "items": [], "mesh_pieces": {}}
        check("the body: leader, the secrets of its mind, its own look and soul", (
            twin["linked_to"], twin["secrets"], twin["profile"], twin["soul"], twin["once"]["home"]),
            (ONE, 2, {"height": 180}, {"personality": "loud"}, {"location": "L1", "room": ""}))
        check("one with nothing", people[FAR], {
            "name": FAR, "refusal": "", "template": "human-default", "linked_to": "", "secrets": 0, "profile": {"age": "18"},
            "soul": {}, "once": {"profile": {}, "config": {}, "soul": {}, "worn": nothing, "inventory": [], "outfits": [],
                                 "schedule": None, "home": {"location": "", "room": ""}}})

        print("b) The files")
        files = manifest["character_files"]
        check("whose: the twin has no file, its soul is text", sorted(files), sorted([ONE, FAR]))
        check("which", {group: sorted(found) for group, found in files[ONE].items()}, CARRIED)
        check("a space and an umlaut", blob(export, files[FAR]["models"]["model3d/base00000002.glb"]), "far")
        check("a picture is its own bytes", blob(export, files[ONE]["look"]["images/me.png"]), "bytes of images/me.png")
        check("the skill without its run and its key", json.loads(blob(export, files[ONE]["once"]["skills/zz_skill.json"])), {"enabled": True})
        check("the garment names nobody", json.loads(blob(export, files[ONE]["models"]["garments/coat_f1.json"])),
              {"transfer": {"from_character": "(another character)", "from_tsig": "t1"}})
        try:
            character_name.validate_character_name(build_characters.SOMEBODY)
            check("... and nobody can have that name", False)
        except character_name.CharacterNameError:
            check("... and nobody can have that name", True)
        check("a T-pose names its own character only", json.loads(blob(export, files[ONE]["models"]["model_refs/tpose_base00000001.json"])),
              {"characters": [ONE], "reference_images": [f"{ONE}_2.png"], "base_identity": "base00000001"})
        count = sum(len(found) for groups in files.values() for found in groups.values()) + len(manifest["files"])
        check("counted", first["files"], count)
        everything = b"".join(p.read_bytes() for p in export.rglob("*") if p.is_file())
        for text in (BARRED, "zz-lying", "zz-secret", "zz-key", "zz-run", "zz-stale", "zz-mood", "zz-flag", "zz-place", "zz-journey",
                     "zz-unknown", "zz-known", "zz-away", GUEST, "relic"):
            check(f"{text} is nowhere", text.encode() in everything, False)
        folders = [f"/characters/{name}" for name in LEFT]
        theirs = lambda paths: [p for p in paths if any(f in p for f in folders)]  # noqa: E731
        check("no folder of theirs is listed", theirs(looked), [])
        check("no file of theirs is opened, but for the soul by the age check", [p for p in theirs(opened) if "/soul/" not in p], [])

        print("c) What nobody knows")
        build_export.write_export()
        told = [t for t in said.texts if "zz_" in t]
        check("each once", (len(told), [k for k in ("zz_new", "zz_conf") if sum(k in t for t in told) == 1]), (2, ["zz_new", "zz_conf"]))

        print("d) Playing changes nothing")
        signature = lambda: build_state.collect_state().signature  # noqa: E731
        before = signature()
        check("the current export", before, manifest["signature"])
        with db.transaction() as conn:
            conn.execute("UPDATE inventory_items SET quantity=3 WHERE item_id='key'")
            conn.execute("UPDATE character_state SET current_location='L1', current_feeling='merry'")
            conn.execute("UPDATE characters SET config_json=json_set(config_json, '$.calm_hourly', 5) WHERE name=?", (ONE,))
            conn.execute("DELETE FROM daily_schedules")
        edit_profile(ONE, place={"id": "p"}, equipped_options={})
        put(root, f"characters/{ONE}/images/new.png", "zz-photo")
        put(root, f"characters/{ONE}/soul/goals.md", "walk")
        put(root, f"characters/{ONE}/outfits/s1.png", "another picture of it")
        check("the same signature", signature(), before)
        check("the automatic is silent", [build_export.tick() for _ in range(3)], ["unchanged"] * 3)
        second = build_export.write_export()
        check("the button writes it", (second["number"], second["written"]), (2, True))
        manifest = build_export.read_current(root)
        now = manifest["characters"][[c["name"] for c in manifest["characters"]].index(ONE)]["once"]
        check("... with the new inventory, goal, rate and day", (now["inventory"][2]["quantity"], now["soul"], now["config"]["calm_hourly"], now["schedule"]),
              (3, {"goals": "walk"}, 5, None))
        check("... and the new picture", blob(export, manifest["character_files"][ONE]["once"]["outfits/s1.png"]), "another picture of it")
        check("once more: nothing to write", build_export.write_export()["written"], False)
        lost = export / "blobs" / manifest["character_files"][ONE]["look"]["images/me.png"]["sha256"]
        lost.unlink()
        check("a lost picture is written again", ([build_export.tick() for _ in range(3)], lost.exists()), (["settling", "written", "unchanged"], True))

        print("e) Who it is and how it looks does")
        seen = [signature()]
        for label, change in (
                ("a description", lambda: edit_profile(ONE, character_appearance="tall")),
                ("a soul text", lambda: put(root, f"characters/{ONE}/soul/personality.md", "wild")),
                ("a model", lambda: put(root, f"characters/{ONE}/model3d/base00000001.glb", "another model")),
                ("a T-pose", lambda: put(root, f"characters/{ONE}/model_refs/tpose_base00000001.png", "another pose")),
                ("a picture on a prop", lambda: put(root, f"characters/{ONE}/images/shown.png", "another photo")),
                ("an age", lambda: edit_profile(ONE, age=31))):
            change()
            seen.append(signature())
            check(label, seen[-1] not in seen[:-1])

        print("i) The check once a minute")
        fresh, build_state._FRESH_NS = build_state._FRESH_NS, -1
        records, read_one = [], build_characters.read_small_file

        def noted(folder, path, look):
            if path.endswith(".json"):
                records.append(path.split("/", 2)[2])
            return read_one(folder, path, look)
        build_characters.read_small_file = noted

        def check_now():
            records.clear()
            return build_export.tick(), len(records)
        garment = "garments/coat_f1.json"

        def exported():
            now = build_export.read_current(root)["character_files"][ONE]["models"].get(garment)
            return now and json.loads(blob(export, now))["transfer"]["from_character"]
        build_export.write_export()
        check("all of them, then none", [check_now() for _ in range(3)], [("unchanged", 4), ("unchanged", 0), ("unchanged", 0)])
        put(root, f"characters/{ONE}/{garment}", json.dumps({"transfer": {"from_character": "demo-rider", "from_tsig": "t2"}}))
        check("one changed", (check_now(), list(records)), (("settling", 1), [garment]))
        check("... and is exported", (check_now()[0], exported()), ("written", "demo-rider"))
        check("the next export", [check_now() for _ in range(2)], [("unchanged", 4), ("unchanged", 0)])
        with db.transaction() as conn:
            person(conn, "demo-rider", {"age": 16})
        check("one more name in the world", check_now(), ("settling", 4))
        check("... whom the record does not name any more", (check_now()[0], exported()), ("written", build_characters.SOMEBODY))
        check_now()
        (root / f"characters/{ONE}/{garment}").unlink()
        check("one deleted", check_now(), ("settling", 0))
        kept = getattr(build_export._watch.hashes, "records", None)
        check("nothing is remembered of it", kept and sorted(path.split("/", 2)[2] for path in kept.known), ["model3d/base00000001.json", "model_refs/tpose_base00000001.json", "skills/zz_skill.json"])
        check("... and it is not exported", (check_now()[0], exported()), ("written", None))
        build_state._FRESH_NS = 10 ** 18
        check_now()
        check("too young to tell a change", [check_now()[1] for _ in range(2)], [3, 3])
        build_state._FRESH_NS, build_characters.read_small_file = fresh, read_one

        print("f) A leader that is refused takes its body along")
        edit_profile(ONE, age=16)
        state = build_state.collect_state()
        check("both", [c for c in state.characters if c["name"] in (ONE, TWIN)],
              [{"name": ONE, "refusal": "under 18"}, {"name": TWIN, "refusal": "under 18"}])
        check("and their files", sorted(state.character_files), [FAR])

        print("h) Damaged columns")
        edit_profile(ONE, age=30)
        with db.transaction() as conn:
            conn.execute("UPDATE outfits_sets SET pieces='{zz' WHERE id='s1'")
            conn.execute("INSERT OR REPLACE INTO daily_schedules (character_name, enabled, slots) VALUES (?, 1, '[zz')", (ONE,))
            conn.execute("UPDATE inventory_items SET meta='zz' WHERE character_name=? AND item_id IN ('key', 'coat')", (ONE,))
        said = Messages("build_characters")
        once = [{c["name"]: c for c in build_state.collect_state().characters}[ONE]["once"] for _ in range(2)][0]
        check("they leave empty", (once["outfits"][0]["pieces"], once["schedule"]["slots"], [i["meta"] for i in once["inventory"]]), ([], [], [{}, {}, {}]))
        check("one warning per column, with the name", sorted(said.texts), sorted(
            f"Build export: {column} of {ONE!r} is not readable and leaves empty" for column in ("outfits_sets.pieces", "daily_schedules.slots", "inventory_items.meta")))
        with db.transaction() as conn:
            conn.execute("UPDATE characters SET config_json='{zz' WHERE name=?", (ONE,))
        state = build_state.collect_state()
        check("a damaged config refuses the character and its body", [c for c in state.characters if c["name"] in (ONE, TWIN)],
              [{"name": ONE, "refusal": "profile not readable"}, {"name": TWIN, "refusal": "profile not readable"}])
        check("... and their files", sorted(state.character_files), [FAR])

        print("g) A reader checks the paths")
        from app.core.variant_paths import check_manifest
        good = next(iter(manifest["character_files"][ONE]["look"].values()))

        def verdict(change):
            value = json.loads(json.dumps(manifest))
            change(value["character_files"])
            try:
                check_manifest(value)
            except ValueError:
                return "refused"
            return "taken"

        def adds(group, path, info=good, name=ONE):
            return lambda files: files.setdefault(name, {}).setdefault(group, {}).update({path: info})

        check("as it was written", verdict(lambda files: None), "taken")
        for label, change in (
                ("a way up", adds("look", "images/../../x.png")), ("an absolute path", adds("look", "/images/x.png")),
                ("a folder that stays", adds("models", "documents/a.md")), ("a folder nobody knows", adds("models", "zz/a.md")),
                ("a soul file", adds("look", "soul/soul.md")), ("a model among the photos", adds("shown", "model3d/a.glb")),
                ("a folder alone", adds("look", "images")), ("a group nobody knows", adds("zz", "images/a.png")),
                ("a name that is a way", adds("look", "images/a.png", name="..")), ("a refused one", adds("look", "images/a.png", name=MINOR)),
                ("somebody unknown", adds("look", "images/a.png", name="demo-nobody")),
                ("no hash", adds("look", "images/a.png", {"size": 1, "sha256": "../x"})),
                ("no size", adds("look", "images/a.png", {**good, "size": -1}))):
            check(label, verdict(change), "refused")
        for label, entry in (("a name that is a way, without files", {"name": "../x", "refusal": "no age"}), ("no name", {"refusal": "no age"}),
                             ("no refusal", {"name": "demo-bare"}), ("an accepted one without a profile", {"name": "demo-bare", "refusal": ""})):
            try:
                check_manifest({**manifest, "characters": [*manifest["characters"], entry]})
                said = "taken"
            except ValueError:
                said = "refused"
            check(label, said, "refused")
    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nAll checks passed.")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
