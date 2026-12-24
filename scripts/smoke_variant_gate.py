#!/usr/bin/env python3
"""Smoke: in a world variant no character is ever active without an unambiguous age of 18 or more (app/core/variant_gate.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_gate.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md, plan task 8. REFUSED = 17, "", missing, "16-17", "ca. 20"; ACCEPTED = 18, "42".
"Active" is asked of the database: a row of `characters` whose status is "" while variant_age refuses it. The expected number is 0 after every step.

a) Every way to write. Profile route as admin and as player, World Dev create and update, NPC generator, ZIP import: a given refused age is an error (422 on the
   routes), nothing is written; ACCEPTED is written. Create route: no age yet, so the character is there, retired, and not the creator's avatar; age 18 by the
   profile route restores it. Template switch to a template without an age: 422, the template stays. Import without an age: there, retired. World Dev undo
   of a delete: a snapshot with age 17 comes back retired; undo of an edit that gave the age: the age stays, the undo says why. Config writers on a row
   that was changed underneath: retired. A pack that says "retired" is imported with 18 as active.
b) Linked: a body follows its leader. The leader's row changed underneath and settled: leader and body retired; restored: the leader present, the body dormant.
   Linking to a retired leader is refused for an accepted body. A body of a retired leader can be unlinked, stays retired; with 18 of its own it is in the world.
   repair_families and swap_presence change nothing about retired ones.
c) Boot: rows damaged while the server was off (age 16, profile no JSON, leader missing, a dog of 4): settle_all retires exactly those 4; a second one nobody.
d) What retired means: out of roster, places, wilderness, chat turn, thought, act, takeover, scheduler ("character_retired"), figure Build, mesh trigger, image job
   (the callable is not run); a job that was running when its character was retired drops its result. The player who controlled it is a spectator, a
   leader's party is gone. The memory and the item are still there. character_exists stays True; the admin list shows it with the reason.
e) A pooled NPC with a refused age does not wake: retired, remembered "pooled"; with a valid age it is pooled again.
f) An ordinary world, compared with the code of e17974b47 (git archive): statuses, answers, roster rows, NPC prompt and NPC gaps are equal for all ages.
   In the variant the prompt has exactly one more line.
g) The writers of the table `characters`, by an AST scan over app/ and plugins/: the functions named in WRITERS, no other. Each settles, or says here why not.
"""
import ast
import asyncio
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from pathlib import Path

ROOT = Path(os.environ.get("GATE_ROOT") or Path(__file__).resolve().parents[1])
sys.path[:0] = [str(ROOT)]
PINNED = "e17974b47"
REFUSED = (17, "", None, "16-17", "ca. 20")     # None = the key is missing
ACCEPTED = (18, "42")
FAILURES = []

#: Functions that insert into a table named by a variable and never into `characters`: each names its tables beside the statement.
NOT_CHARACTERS = {("app/core/hull_styles.py", "set_world_style"), ("app/core/pose_catalog.py", "_replace_world_rows"),
                  ("app/core/pose_catalog.py", "migrate_catalog_overlay_once"), ("app/core/variant_apply.py", "write_rows"),
                  ("app/core/variant_sync.py", "_write_markers")}

#: (file, function) -> why it needs no settle of its own; "" = its source settles.
WRITERS = {
    ("app/models/character.py", "save_character_profile"): "",
    ("app/models/character.py", "set_character_status"): "outside a variant only; inside one _set_status_in_variant",
    ("app/models/character.py", "save_character_config"): "",
    ("app/models/character.py", "write_known_locations"): "",
    ("app/models/character.py", "write_effect_profile"): "",
    ("app/models/character.py", "release_prop_action_state"): "",
    ("app/core/linked_characters.py", "_write_presence"): "its callers swap_presence and _restore settle in the same transaction",
    ("app/core/variant_gate.py", "_set_status"): "the gate itself",
    ("app/core/soul_blob_migration.py", "migrate_soul_blobs_once"): "removes soul texts from the blob, at boot and in an import, which settles",
    ("app/core/db.py", None): "one-time migration of config_json, before settle_all",
    # by a table name that is a variable; write_rows of the sync writes RECORDS and rooms (check g)
    ("app/core/character_io.py", "_restore_table"): "its caller import_character_from_zip settles in the same transaction",
    ("app/core/world_dev_undo.py", "_restore_character"): "",
}


def check(label, actual, expected=True):
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n         got      {actual!r}\n         expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def aged(age, **more):
    return {**more, **({} if age is None else {"age": age})}


# --- inside a world ----------------------------------------------------------------------------------------------------

def open_world(root):
    from app.core import paths
    instance = root.parent / "instance"
    os.environ["STORAGE_DIR"] = str(root)           # app.server reads both
    os.environ["INSTANCE_DIR"] = str(instance)
    paths.init(root)
    paths.init_instance(instance)
    from app.core import config, db
    db.init_schema()
    config.load(root / "config.json")


def row(name):
    from app.core.db import get_connection
    got = get_connection().execute("SELECT status, profile_json FROM characters WHERE name=?", (name,)).fetchone()
    return got and (got[0] or "", got[1])


def status(name):
    got = row(name)
    return got[0] if got else None


def active_refused():
    """Active and refused: must be nobody, ever."""
    from app.core import read_scope, variant_age
    from app.core.db import get_connection
    read_scope.clear()
    return [n for n, in get_connection().execute("SELECT name FROM characters WHERE COALESCE(status,'')=''").fetchall() if variant_age.refusal_of(n)]


def make(name, age=30, template="human-roleplay", **more):
    from app.models.character import save_character_profile
    return save_character_profile(name, aged(age, character_name=name, template=template, **more), create_new=True)


def underneath(name, change):
    """Another process writes the row: no settle, no cache."""
    from app.core import linked_characters
    from app.core.db import transaction
    with transaction() as conn:
        raw = conn.execute("SELECT profile_json FROM characters WHERE name=?", (name,)).fetchone()[0]
        raw = change if isinstance(change, str) else json.dumps({**json.loads(raw), **change})
        conn.execute("UPDATE characters SET profile_json=? WHERE name=?", (raw, name))
    linked_characters.invalidate()


def ordinary(root):
    """Section f: only what the pinned code has as well."""
    from app.core import npc_ops
    from app.models import character
    from app.routes import characters as route
    out = []
    for i, age in enumerate(REFUSED + ACCEPTED):
        name = f"Demo {chr(65 + i)}"
        out.append([make(name, age), status(name)])
        profile = character.get_character_profile(name)
        profile["age"] = 12
        out.append([character.save_character_profile(name, profile), character.set_character_status(name, "pooled"), status(name),
                    character.set_character_status(name, ""), status(name), character.character_exists(name)])
        out.append(npc_ops.validate_npc_fields(aged(age, character_name="Someone New")))
    out += [character.list_available_characters(), route._roster_rows(), npc_ops.build_npc_schema_text("nowhere")]
    return out


def client():
    from fastapi.testclient import TestClient
    from app.core import sessions, users
    from app.server import app
    made = {}
    for who, role in (("admin", users.ROLE_ADMIN), ("player", users.ROLE_USER)):
        user = users.create_user(f"demo-{who}", "long-enough-1", role=role)
        http = TestClient(app, raise_server_exceptions=False)
        http.cookies.set(sessions.SESSION_COOKIE_NAME, sessions.create_session(user))
        made[who] = (http, user)
    return made


def pack(name, new_name, **column):
    """The export of a character under another name and with other columns."""
    from app.core.character_io import export_character_to_zip
    source, out = zipfile.ZipFile(io.BytesIO(export_character_to_zip(name))), io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:
        for member in source.namelist():
            text = source.read(member)
            if member.endswith(".json") and (member.startswith("db/") or member == "manifest.json"):
                text = text.decode().replace(name, new_name).encode()
            if member == "db/characters.json":
                rows = json.loads(text)
                profile = json.loads(rows[0]["profile_json"])
                profile.pop("age", None)
                profile.update(column.pop("profile", {}))
                rows[0].update(column, profile_json=json.dumps(profile))
                text = json.dumps(rows).encode()
            target.writestr(member, text)
    return out.getvalue()


def ways(root):
    from app.core import character_io, npc_ops, users, variant_gate, world_dev_apply, world_dev_tools, world_dev_undo
    from app.models import account, character
    http = client()
    (admin, admin_id), (player, player_id) = http["admin"], http["player"]
    make("Demo Own"), make("Demo Other")
    users.update_user(player_id, allowed_characters=["Demo Own"])

    def post(who, path, body):
        return who.post(path, json=body)
    for who, label in ((admin, "admin"), (player, "player")):
        said = [post(who, "/characters/Demo Own/profile", {"fields": {"age": "" if a is None else a}}).status_code for a in REFUSED]
        check(f"a) profile route, {label}: refused", said, [422] * 5)
        check(f"a) profile route, {label}: accepted", [post(who, "/characters/Demo Own/profile", {"fields": {"age": a}}).status_code for a in ACCEPTED], [200] * 2)
    answer = post(admin, "/characters/Demo Own/profile", {"fields": {"age": "16-17"}}).json()
    check("a) the reason is named", "age is not a plain number" in str(answer.get("detail")))
    check("a) nothing was written", (json.loads(row("Demo Own")[1])["age"], status("Demo Own")), ("42", ""))
    profile = character.get_character_profile("Demo Own")
    profile.pop("age")
    check("a) an accepted age cannot be left out", (character.save_character_profile("Demo Own", profile), json.loads(row("Demo Own")[1])["age"]), (False, "42"))
    check("a) template switch without an age", (post(admin, "/characters/Demo Own/switch-template", {"new_template": "base-character", "mode": "apply"}).status_code,
          character.get_character_profile("Demo Own")["template"]), (422, "human-roleplay"))

    before = users.get_user_by_id(admin_id)["settings"].get("active_character", "")
    made = post(admin, "/characters/create", {"character_name": "Demo New", "template": "human-roleplay"})
    check("a) create route: there, retired, nobody's avatar", (made.status_code, status("Demo New"), users.get_user_by_id(admin_id)["settings"].get("active_character", "")),
          (200, "retired", before))
    check("a) an edit of something else is stored", (post(admin, "/characters/Demo New/profile", {"fields": {"height": 170}}).status_code, status("Demo New")), (200, "retired"))
    check("a) a refused age is not", (post(admin, "/characters/Demo New/profile", {"fields": {"age": 17}}).status_code, status("Demo New")), (422, "retired"))
    check("a) 18 restores it", (post(admin, "/characters/Demo New/profile", {"fields": {"age": 18}}).status_code, status("Demo New")), (200, ""))
    check("a) nobody active is refused", active_refused(), [])

    for i, age in enumerate(REFUSED + ACCEPTED):
        good, given = age in ACCEPTED, age not in ("", None)
        name = f"Demo W{chr(65 + i)}"
        try:
            world_dev_apply.apply_character(aged(age, character_name=name, template="human-roleplay"), must_be_new=True)
        except variant_gate.AgeRefused:
            pass
        check(f"a) World Dev create {age!r}", status(name), "" if good else None if given else "retired")
        npc = f"Demo N{chr(65 + i)}"
        gaps = [g for g in npc_ops.validate_npc_fields(aged(age, character_name=npc)) if g.startswith("age —")]
        try:
            npc_ops.apply_npc(aged(age, character_name=npc), "", created_by="smoke")
        except variant_gate.AgeRefused:
            pass
        check(f"a) NPC generator {age!r}: gap, row", (len(gaps), row(npc) is not None), (0 if good else 1, good))
        packed = pack("Demo Other", f"Demo Z{chr(65 + i)}", profile=aged(age))
        code = admin.post("/characters/import", files={"file": ("x.zip", packed, "application/zip")}).status_code
        check(f"a) import {age!r}", (code, status(f"Demo Z{chr(65 + i)}")), (200, "") if good else (422, None) if given else (200, "retired"))
        with_place = character.get_character_current_location(f"Demo Z{chr(65 + i)}") if not good and not given else ""
        check(f"a) import {age!r}: no place", with_place, "")
        said = ""
        try:
            step = world_dev_tools._Step(None, "update_character", {})
            step.prepare = lambda: (_ for _ in ()).throw(KeyError("accepted"))
            world_dev_tools._update_character(step, {"name": "Demo Other", "patch": {"age": age if given else 0}})
        except Exception as e:  # noqa: BLE001
            said = type(e).__name__
        check(f"a) World Dev update {age!r}", said, "KeyError" if age == 18 else "ToolRefusal")     # it takes numbers only: "42" too
    refused = admin.post("/characters/import?overwrite=true", files={"file": ("x.zip", pack("Demo Other", "Demo Own", profile={"age": 17}), "application/zip")})
    check("a) a refused import wipes nothing", (refused.status_code, json.loads(row("Demo Own")[1])["age"]), (422, "42"))
    character_io.import_character_from_zip(pack("Demo Other", "Demo Back", status="retired", profile={"age": 18}))
    check("a) retired in a pack is judged here", status("Demo Back"), "")
    check("a) nobody active is refused", active_refused(), [])

    make("Demo Undo")
    snap = json.loads(json.dumps(world_dev_undo.character_snapshot("Demo Undo")))
    bad = json.loads(json.dumps(snap).replace('\\"age\\": 30', '\\"age\\": 17'))
    check("(the snapshot was changed)", bad != snap)
    for shot, want in ((snap, ""), (bad, "retired")):
        character.delete_character("Demo Undo")
        world_dev_undo._undo_recreate_character({}, {"name": "Demo Undo", "snapshot": shot})
        check(f"a) undo of a delete: {want or 'active'}", status("Demo Undo"), want)
    make("Demo Later", None)
    character.save_character_profile("Demo Later", {**character.get_character_profile("Demo Later"), "age": 30, "height": 180})
    try:
        world_dev_undo._undo_restore_character({"state": "pending"}, {"name": "Demo Later", "profile": {"age": world_dev_undo.ABSENT, "height": 170}})
        said = ""
    except world_dev_undo._Skip as e:
        said = e.reason
    kept = json.loads(row("Demo Later")[1])
    check("a) undo of the edit that gave the age: the rest is undone", ("no age" in said, kept["age"], kept["height"], status("Demo Later")), (True, 30, 170, ""))

    for label, write in (("save_character_config", lambda n: character.save_character_config(n, {"x": 1})),
                         ("write_known_locations", lambda n: character.write_known_locations(n, []))):
        name = f"Demo {label}"
        make(name)
        underneath(name, {"age": 17})
        write(name)
        check(f"a) {label} on a row that was changed", status(name), "retired")
    check("a) nobody active is refused", active_refused(), [])
    return FAILURES


def families(root):
    from app.core import linked_characters as linked, variant_gate
    from app.models import character
    make("Lead"), make("Body"), make("Loner")
    linked.link("Body", "Lead")
    check("b) (linked)", (status("Lead"), status("Body")), ("", "dormant"))
    underneath("Lead", {"age": 17})
    check("b) the leader takes its body along", (variant_gate.settle("Lead"), status("Lead"), status("Body")), ("retired", "retired", "retired"))
    check("b) reasons", variant_gate.retired(), [{"name": n, "reason": "under 18"} for n in ("Body", "Lead")])
    linked.repair_families()
    swap = linked.swap_presence("Lead", "Body")
    check("b) neither repair nor swap brings anybody back", (swap["ok"], status("Lead"), status("Body")), (False, "retired", "retired"))
    character.set_character_status("Body", ""), character.set_character_status("Lead", "")
    linked.place_at("Lead", "somewhere"), linked.make_dormant("Body")
    check("b) nor does a setter", (status("Lead"), status("Body"), character.get_character_current_location("Lead")), ("retired", "retired", ""))
    check("b) linking to a retired leader", (linked.link("Loner", "Lead")["ok"], status("Loner")), (False, ""))
    check("b) described as retired", (linked.describe("Body")["status"], linked.describe("Lead")["bodies"]), ("retired", [{"name": "Body", "status": "retired"}]))
    character.save_character_profile("Lead", {**character.get_character_profile("Lead"), "age": "42"})
    check("b) restored: one is present", (status("Lead"), status("Body")), ("", "dormant"))
    underneath("Lead", {"age": 17})
    variant_gate.settle("Lead")
    check("b) unlinked from a retired leader", (linked.unlink("Body")["ok"], status("Body"), linked.leader_of("Body")), (True, "retired", None))
    character.save_character_profile("Body", {**character.get_character_profile("Body"), "age": 18})
    check("b) with an age of its own", (status("Body"), status("Lead")), ("", "retired"))
    child = linked.create_linked("Body", "Child")
    check("b) a new body of an accepted leader", (child["ok"], status("Child")), (True, "dormant"))
    swapped = linked.swap_presence("Body", "Child")
    check("b) (swap)", (swapped["ok"], status("Body"), status("Child")), (True, "dormant", ""))
    underneath("Body", {"age": 17})
    variant_gate.settle("Body")
    character.save_character_profile("Body", {**character.get_character_profile("Body"), "age": 18})
    check("b) each has the status it had", (status("Body"), status("Child")), ("dormant", ""))
    check("b) nobody active is refused", active_refused(), [])

    for name in ("Sixteen", "Broken", "Orphan", "Dog", "Fine"):
        make(name)
    underneath("Sixteen", {"age": 16}), underneath("Broken", "{no json"), underneath("Orphan", {"linked_to": "Nobody"})
    underneath("Dog", {"template": "animal-default", "age": 4})
    check("c) boot", variant_gate.settle_all(), {n: "retired" for n in ("Sixteen", "Broken", "Orphan", "Dog")})
    check("c) once", variant_gate.settle_all(), {})
    check("c) nobody active is refused", active_refused(), [])
    return FAILURES


def meaning(root):
    from app.core import act_engine, chat_engine, expression_regen, figure_build, llm_queue, model3d, perception, thoughts, variant_gate
    from app.core.prompt_builder import PromptBuilder
    from app.imagegen.base import MediaGenerationDisabled
    from app.imagegen.service import ImageService as Service
    from app.models import account, character, inventory, memory
    from app.core import users
    from app.scheduler import scheduler_manager
    http = client()
    admin, player, player_id = http["admin"][0], http["player"][0], http["player"][1]
    make("Gone"), make("Mate")
    users.update_user(player_id, allowed_characters=["Gone", "Mate"])
    from app.models import world
    world.upsert_location({"id": "P", "name": "Place", "pos_x": 0.0, "pos_z": 0.0, "rooms": [{"id": world.GROUND_ROOM_ID, "name": ""}]}, sync_world=False)
    for name in ("Gone", "Mate"):
        character.save_character_current_location(name, "P")
    check("d) (takeover)", player.post("/account/switch-character", json={"character_name": "Gone"}).status_code, 200)
    from app.core.db import get_connection, transaction
    with transaction() as conn:
        conn.execute("DELETE FROM parties")
        conn.execute("INSERT INTO parties (party_id, leader, members, created_at) VALUES ('p1', 'Gone', ?, '2026-01-01T00:00:00+00:00')", (json.dumps(["Gone", "Mate"]),))
    memory.add_memory("Gone", "a quiet day", memory_type="semantic")
    item = inventory.add_item("Key")["id"]
    inventory.add_to_inventory("Gone", item)

    class Queue:
        """Runs the callable at once; what happens meanwhile is the test's."""
        meanwhile, ran = staticmethod(lambda: None), 0

        def submit_gpu_task(self, callable_fn, **_):
            Queue.ran += 1
            result = callable_fn()
            Queue.meanwhile()
            return result
    llm_queue.get_llm_queue = Queue
    backend = type("Backend", (), {"name": "demo", "api_type": "demo", "prompt_limit": 0})()
    job = lambda who: Service.run_on_backend_channel(backend, lambda: ["picture"], task_type="demo", agent_name=who)  # noqa: E731
    check("d) (a job of an active one)", job("Gone"), ["picture"])

    def retire():
        underneath("Gone", {"age": 17})
        variant_gate.settle("Gone")
    Queue.meanwhile = staticmethod(retire)

    def refused(call):
        try:
            got = call()
            return asyncio.run(got) if asyncio.iscoroutine(got) else got
        except variant_gate.CharacterRetired as e:
            return "media" if isinstance(e, MediaGenerationDisabled) else "refused"
    check("d) a job that was running drops its result", refused(lambda: job("Gone")), "media")
    Queue.meanwhile, ran = staticmethod(lambda: None), Queue.ran
    check("d) a new one is not run", (refused(lambda: job("Gone")), Queue.ran - ran), ("media", 0))
    check("d) nor one of somebody else hindered", (job("Mate"), job("system"), job("Key")), (["picture"],) * 3)
    check("d) status, place", (status("Gone"), character.get_character_current_location("Gone"), character.get_character_pos("Gone")), ("retired", "", None))
    settings = users.get_user_by_id(player_id)["settings"]
    check("d) the player is a spectator", (settings.get("active_character"), settings.get("avatar_released"), account.get_active_character_for_user(player_id),
          "Gone" in account.get_all_avatars()), ("", True, "", False))
    check("d) its party is gone", get_connection().execute("SELECT COUNT(*) FROM parties").fetchone()[0], 0)
    check("d) rosters", [("Gone" in names) for names in (character.list_available_characters(), character.list_available_characters(include_dormant=True),
          character.list_character_places(), character.list_existing_characters())], [False, False, False, True])
    check("d) exists; memory and item stay", (character.character_exists("Gone"), len(memory.load_memories("Gone")),
          [e["item_id"] for e in inventory.get_character_inventory("Gone")["inventory"]]), (True, 1, [item]))
    check("d) the admin list", [(r["status"], r["reason"]) for r in admin.get("/characters/list").json()["characters"] if r["name"] == "Gone"], [("retired", "under 18")])
    check("d) no other row has a reason", [r["name"] for r in admin.get("/characters/list").json()["characters"] if "reason" in r], ["Gone"])
    check("d) takeover", (player.post("/account/switch-character", json={"character_name": "Gone"}).status_code, refused(lambda: account.set_active_character("Gone"))),
          (404, "refused"))
    check("d) does not speak", [refused(call) for call in (
        lambda: chat_engine.run_chat_turn("Mate", "Gone", "Mate", "hello"), lambda: chat_engine.run_chat_turn("Gone", "Mate", "Gone", "hello"),
        lambda: act_engine.perform_act("Gone", "waves", "room"), lambda: thoughts.ThoughtRunner().run_thought_turn("Gone"),
        lambda: perception.record_utterance(speaker="Gone", content="hello", location_id="P", room_id="x"))], ["refused"] * 4 + [None])
    service = object.__new__(Service)
    service.__dict__.update(enabled=True, instance=None)
    stage = type("Stage", (), {"op": type("Op", (), {"inputs": {"character": "Gone"}})(), "prepare": lambda self: 1 / 0})()
    check("d) media entries", [refused(call) for call in (lambda: figure_build.start("Gone", reason="manual"), lambda: model3d.trigger_generation("Gone"),
          lambda: service.generate_from_input(json.dumps({"agent_name": "Gone", "prompt": "a hill"})),
          lambda: PromptBuilder("Mate").detect_persons("", character_names=["Mate", "Gone"]), lambda: service._hub_attached(stage))],
          ["refused"] * 2 + ["media"] * 3)
    check("d) an expression picture is not started", [expression_regen._allowed(type("Request", (), {"character": n})(), True) for n in ("Gone", "Mate")], [False, True])
    check("d) a job that names its character beside the agent", refused(lambda: Service.run_on_backend_channel(
        backend, lambda: ["picture"], task_type="demo", agent_name="system", character="Gone")), "media")
    check("d) as a route: 409 with the reason", [(r.status_code, "under 18" in r.text) for r in (admin.post("/characters/Gone/figure/build"),
          admin.post("/characters/Gone/model3d/generate", json={}), admin.post("/tts/speak", json={"text": "hello", "character_name": "Gone"}))], [(409, True)] * 3)
    character._write_character_pos("Gone", 1.0, 2.0)
    character.save_character_current_location("Gone", "P")
    check("d) nothing puts it back", (character.get_character_current_location("Gone"), character.get_character_pos("Gone")), ("", None))
    manager = object.__new__(scheduler_manager.SchedulerManager)
    manager._log_execution = lambda *a, **k: None
    manager._save_jobs_for_character = lambda *a: None
    manager.jobs = {}
    check("d) scheduler", scheduled(manager, "Gone"), "character_retired")
    character.save_character_profile("Gone", {**character.get_character_profile("Gone"), "age": 18})
    check("d) restored", (status("Gone"), "Gone" in character.list_available_characters(), job("Gone")), ("", True, ["picture"]))

    make("Pooled", template="npc-temporary")
    character.set_character_status("Pooled", "pooled")
    underneath("Pooled", {"age": 17})
    check("e) does not wake", (character.set_character_status("Pooled", ""), status("Pooled")), (False, "retired"))
    character.set_character_status("Pooled", "pooled")
    character.save_character_profile("Pooled", {**character.get_character_profile("Pooled"), "age": 18})
    check("e) back in the pool", status("Pooled"), "pooled")
    check("e) and wakes", (character.set_character_status("Pooled", ""), status("Pooled")), (True, ""))
    check("d) nobody active is refused", active_refused(), [])
    return FAILURES


def scheduled(manager, name):
    """The answer of the scheduler's job runner for a job of ``name``."""
    job = {"id": "j1", "character": name, "agent": name, "action": {"type": "send_message", "message": "x"}, "enabled": True}
    manager.jobs = {"j1": job}
    import inspect
    runner = manager._execute_job
    given = {"job_id": "j1", "job_config": job, "character": name, "agent": name, "action": job["action"], "manual": True}
    return runner(**{k: given[k] for k in inspect.signature(runner).parameters if k in given})["reason"]


def prompt(root):
    from app.core import npc_ops
    return npc_ops.build_npc_schema_text("nowhere")


ROLES = {f.__name__: f for f in (ordinary, ways, families, meaning, prompt)}


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, tree=ROOT):
    env = {**os.environ, "PYTHONPATH": str(tree), "GATE_ROOT": str(tree),
           "ANIMATION_CLIPS_DIR": str(root.parent / "clips")}
    done = subprocess.run([sys.executable, __file__, "--in", str(root), role], cwd=tree, capture_output=True, text=True, timeout=900, env=env)
    lines = [line for line in done.stdout.splitlines() if line.startswith("=> ")]
    print("\n".join(line for line in done.stdout.splitlines() if re.match(r"  (ok  |FAIL| {7})", line)))
    if done.returncode or not lines:
        FAILURES.append(role)
        print(f"  FAIL {role} ended with {done.returncode}\n{done.stdout[-1500:]}\n{done.stderr[-5000:]}")
        return None
    return json.loads(lines[-1][3:])


def writers():
    direct = re.compile(r'\b(INSERT(\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(\s+OR\s+\w+)?)\s+"?characters\b', re.I)
    dynamic = re.compile(r'\b(INSERT(\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO)\s+"?$', re.I)
    found, sources = set(), {}
    for path in [*sorted((ROOT / "app").rglob("*.py")), *sorted((ROOT / "plugins").glob("*/**/*.py"))]:
        text = path.read_text(encoding="utf-8")
        if not re.search(r"characters|INTO", text):
            continue
        where = path.relative_to(ROOT).as_posix()

        def visit(node, inside):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                inside = inside or node.name
                sources.setdefault((where, inside), ast.get_source_segment(text, node) or "")
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and direct.search(node.value):
                found.add((where, inside))
            if isinstance(node, ast.JoinedStr):
                parts = [v.value if isinstance(v, ast.Constant) else None for v in node.values]
                if any(a and dynamic.search(a) and b is None for a, b in zip(parts, parts[1:])):
                    found.add((where, inside, "dynamic"))
            for child in ast.iter_child_nodes(node):
                visit(child, inside)
        visit(ast.parse(text), "")
    return found, sources


def main(only=""):
    print("g) the writers")
    found, sources = writers()
    known = {(f, n) for f, n in WRITERS if n} | {(f, "") for f, n in WRITERS if not n}
    direct = {(w[0], "" if w[0] == "app/core/db.py" else w[1]) for w in found if len(w) == 2}
    dynamic = {w[:2] for w in found if len(w) == 3}
    check("g) who writes the table by its name", sorted(direct - known), [])
    check("g) whoever writes a table by a variable was looked at", sorted(dynamic - known - NOT_CHARACTERS), [])
    from app.core import variant_apply
    check("g) the sync writes no character", "characters" in variant_apply._KEYS, False)
    check("g) the list names nobody who is gone", sorted(known - direct - dynamic), [])
    check("g) each settles", [k for k, why in WRITERS.items() if not why and "settle" not in sources.get(k, "")], [])
    for file, name in (("app/core/linked_characters.py", "swap_presence"), ("app/core/linked_characters.py", "_restore"),
                       ("app/core/character_io.py", "import_character_from_zip")):
        check(f"g) {name} settles", "settle" in sources.get((file, name), ""))

    with tempfile.TemporaryDirectory(prefix="variant-gate-") as folder:
        folder = Path(folder)
        for name in ("instance", "clips", "ordinary", "pinned"):
            (folder / name).mkdir()

        def variant(name):
            root = folder / name
            root.mkdir()
            (root / "variant.json").write_text(json.dumps({"base": str(folder / "ordinary"), "base_id": "demo-base", "name": name,
                                                           "created_at": "2026-01-01T00:00:00+00:00"}))
            return root
        for role in (only and [only] or ("ways", "families", "meaning")):
            print(role)
            FAILURES.extend(run(variant(role), role) or [])
        if only:
            return 1 if FAILURES else 0
        print("f) an ordinary world")
        archive = subprocess.run(["git", "archive", PINNED, "app", "plugins", "shared/templates", "shared/languages", "shared/world_dev_schemas", "shared/config"],
                                 cwd=ROOT, capture_output=True, check=True).stdout
        old = folder / "old"
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(old, filter="fully_trusted")
        for link in (old / "plugins").iterdir():
            if link.is_symlink():
                link.unlink()
        # The private packages are links out of the tree: the new code gets a copy of the same three folders without them.
        here, there = run(folder / "ordinary", "ordinary"), run(folder / "pinned", "ordinary", old)
        check("f) everything as before", here == there and here is not None)
        for a, b in zip(here or [], there or []):
            if a != b:
                check("f) differs", a, b)
        plain, adult = run(folder / "ordinary", "prompt"), run(variant("prompt"), "prompt")
        strip = lambda text: [x for x in (text or "").splitlines() if "existing" not in x and not x.startswith("Demo A")]  # noqa: E731
        more = [x for x in strip(adult) if x not in strip(plain)]
        check("f) one more line in a variant", [x for x in more if x != "(none yet)"], ["Every character of this world is an adult: `age` is one plain number, 18 or more."])
    print(f"\n{len(FAILURES)} failures" if FAILURES else "\nall ok")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root = Path(sys.argv[2])
        open_world(world_root)
        answer = ROLES[sys.argv[3]](world_root)
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main(*sys.argv[1:2]))
