#!/usr/bin/env python3
"""Smoke: in a world variant no character is ever active without an unambiguous age of 18 or more (app/core/variant_gate.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_gate.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md, plan task 8. REFUSED = 17, "", missing, "16-17", "ca. 20"; ACCEPTED = 18, "42".
"Active" is asked of the database: a row of `characters` whose status is "" while variant_age refuses it. The expected number is 0 after every step.

a) Every way to write. Profile route as admin and as player, World Dev create and update, NPC generator, ZIP import: a given refused age is an error (422 on the
   routes), nothing is written; ACCEPTED is written. Create route: no age yet, so the character is there, retired, and not the creator's avatar; age 18 by the
   profile route restores it. Both refusals come in the language the page asks for (Accept-Language: de). Template switch to a template without an age: 422, the template stays. Import without an age: there, retired. World Dev undo
   of a delete: a snapshot with age 17 comes back retired; undo of an edit that gave the age: the age stays, the undo says why. Config writers on a row
   that was changed underneath: retired. A pack that says "retired" is imported with 18 as active.
b) Linked: a body follows its leader. The leader's row changed underneath and settled: leader and body retired; restored: the leader present, the body dormant.
   Linking to a retired leader is refused for an accepted body. A body of a retired leader can be unlinked, stays retired; with 18 of its own it is in the world.
   repair_families and swap_presence change nothing about retired ones.
c) Boot: rows damaged while the server was off (age 16, profile no JSON, leader missing, a dog of 4): settle_all retires exactly those 4; a second one nobody.
d) What retired means: out of roster, places, wilderness, chat turn, thought, act, takeover, scheduler ("character_retired"), figure Build, mesh trigger, image job
   (the callable is not run); a job that was running when its character was retired drops its result. The player who controlled it is a spectator, a
   leader's party is gone. The memory and the item are still there. character_exists stays True; the admin list shows it with the reason. With 18 again it stands at its home.
e) A pooled NPC with a refused age does not wake: retired, remembered "pooled"; with a valid age it is pooled again.
h) Linking is no way back in. Demo Own states 17 in its own row and is linked to an accepted leader (30): retired, "under 18", also after a save (which strips a
   body's age, but not this one) and after a config write on a row that was changed underneath. Unlinked: 17 is still there, retired. A profile save that drops
   the link and brings the leader's 30 along is refused. link() refuses a retired body (age 17; no age) and a retired leader; so does a profile save that sets
   linked_to; create_linked refuses a retired leader. A body without an age of its own counts with its leader, and unlinked it takes the leader's age as ever.
i) Retired while the model writes. Control first: the same call with nobody retired says, stores or runs 1 thing. Then 0: chat turn (answer "", no publication, no
   message, no tool), its follow-up thread, a tool of any kind, thought (no post-processing), act (409, nothing perceived), story (the text ends), pair reaction,
   Instagram post. The diary call: run_on_backend_channel without a name, generate() with log_meta["agent_name"]: not rendered, and dropped when it was
   running. The same for a render for somebody else that takes a file out of a retired one's folder, by a link too. A name that is no character renders.
j) Pooling a retired NPC answers False and its 1 summary and 1 message stay; a status that cannot be written answers False. A quest: start, cooldown repeat, quest import and story
   import refuse a retired character for a role; the run that was open stays open after a tick. The transformation row of a retired body is deleted by a reset.
   Who the player controls is asked of the status alone (0 age judgements), takeover judges. A re-init that raises keeps "pooled" as what it returns to.
   Also: a secret, a diary page, any call of a model (LLMQueue.submit: not made; running, its answer is dropped; llm_call reserves none). A deferred tool that
   fails tells nobody of a retired one. The follow-up asks for the speaker too. A whole Instagram post: its task ends as failed, its picture is not left behind.
l) Every route of a character (path parameter character_name, character or post_id, and speak, story, scheduler; all but DELETE), with a body that has something
   for each, the hand-off to language models, media and task queue recorded. Control, an active one: more than ten hand something over, all in STARTS.
   A retired one: none does, every one in STARTS says 409, none ends with 500.
k) A real server (uvicorn in its own process, an instance without providers) on a world with one character of 17 and one of 30, both stored as active: afterwards
   the statuses are "retired" and "", the roster has the second only, the admin list both.
f) An ordinary world, compared with the code of e17974b47 (git archive): statuses, answers, roster rows, NPC prompt and NPC gaps are equal for all ages.
   In the variant the prompt has exactly one more line.
g) The writers of the table `characters`, by an AST scan over app/ and plugins/ (INSERT, REPLACE, UPDATE; also by a table name that is a variable): the functions named in WRITERS, no other. Each settles, or says here why not.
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

#: Functions that insert into or update a table named by a variable and never into `characters`: each names its tables beside the statement.
NOT_CHARACTERS = {("app/core/hull_styles.py", "set_world_style"), ("app/core/pose_catalog.py", "_replace_world_rows"),
                  ("app/core/pose_catalog.py", "migrate_catalog_overlay_once"), ("app/core/variant_apply.py", "write_rows"),
                  ("app/core/variant_sync.py", "_write_markers"),
                  # UPDATE: intents, group_chats, parties / memories, state_history / the pose catalog overlay / parties, intents
                  ("app/core/character_reset.py", "_prune_json_members"), ("app/core/game_calendar_migration.py", "_backfill_game_ts"),
                  ("app/core/pose_catalog.py", "migrate_participants_once"), ("app/models/character.py", "_prune_party_memberships")}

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
    ("app/core/variant_gate.py", "one_stands"): "the gate itself, after the settle of its callers: of who is not retired it writes who stands and where one stood (dormant_from), no age and no leader",
    ("app/core/variant_characters.py", "write"): "its caller, _commit of the sync, settles everybody it wrote in the same transaction",
    ("app/core/variant_characters.py", "_bring"): "inserts them retired, for write",
    ("app/core/variant_release.py", "_decide"): "the age an admin gives, checked before (_own_age), and settles in the same transaction",
    ("app/core/variant_characters.py", "_hand_out"): "its caller arrive settles in the same transaction",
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
    from app.core import linked_characters as linked
    make("Demo Lead", 30), make("Demo Young", 17), make("Demo Bare", None)
    for body in ("Demo Young", "Demo Bare"):
        out.append([linked.link(body, "Demo Lead"), status(body), json.loads(row(body)[1]).get("age"), linked.unlink(body), status(body), json.loads(row(body)[1]).get("age")])
    backend, ran = fake_backend(lambda: None)
    out += [[backend.generate("a hill", "", {"reference_images": {"1": str(user_file("Demo A"))}}, log_meta={"agent_name": who}) for who in ("Demo A", "", "Nobody")], len(ran)]
    out += [character.list_available_characters(), route._roster_rows(), npc_ops.build_npc_schema_text("nowhere")]
    return out


def fake_backend(meanwhile):
    """An image backend that answers at once, and the list of its renders; ``meanwhile()`` happens during each."""
    from app.imagegen.base import ImageBackend
    ran = []

    class Demo(ImageBackend):
        def check_availability(self):
            return True

        def _generate(self, prompt, negative_prompt, params):
            ran.append(prompt)
            meanwhile()
            return [b"picture"]
    return Demo("demo", "http://localhost", 0.0, "demo", "DEMO_"), ran


def user_file(name):
    from app.models.character import get_user_characters_dir
    path = get_user_characters_dir() / name / "images" / "one.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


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
    from app.core import character_io, npc_ops, users, variant_gate, world_dev_apply, world_dev_undo
    from app.core.world_dev import characters as world_dev_characters, registry as world_dev_registry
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

    def german(path, body):
        said = admin.post(path, json=body, headers={"Accept-Language": "de"})
        return said.status_code, said.json().get("detail")
    check("a) in the language of the page", german("/characters/Demo Own/profile", {"fields": {"age": "16-17"}}),
          (422, "Demo Own braucht in dieser Welt ein eindeutiges Alter von mindestens 18 (Alter ist keine reine Zahl)."))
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
    check("a) and that it is retired, too", german("/characters/Demo New/act", {"text": "waves"}), (409, "Demo New ist in dieser Welt stillgelegt: kein Alter."))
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
            step = world_dev_registry._Step(None, "update_character", {})
            step.prepare = lambda: (_ for _ in ()).throw(KeyError("accepted"))
            world_dev_characters._update_character(step, {"name": "Demo Other", "patch": {"age": age if given else 0}})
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

    make("Adult"), make("Demo Own"), make("Plain"), make("Bare", None), make("Minor")
    own_age = lambda n: json.loads(row(n)[1]).get("age")  # noqa: E731
    check("h) (linked)", (linked.link("Demo Own", "Adult")["ok"], linked.link("Plain", "Adult")["ok"], status("Demo Own"), own_age("Plain")), (True, True, "dormant", None))
    underneath("Demo Own", {"age": 17})
    character.save_character_config("Demo Own", {"x": 1})
    check("h) an own refused age counts, whatever the leader's is", (status("Demo Own"), variant_gate.inactive_reason("Demo Own")), ("retired", "under 18"))
    character.save_character_profile("Demo Own", {**character.get_character_profile("Demo Own"), "height": 170})
    variant_gate.settle("Demo Own")
    check("h) a save does not launder it", (status("Demo Own"), own_age("Demo Own")), ("retired", 17))
    dropped = {k: v for k, v in character.get_character_profile("Demo Own").items() if k != "linked_to"}
    check("h) nor does dropping the link with the leader's age", (character.save_character_profile("Demo Own", {**dropped, "age": 30}), status("Demo Own")), (False, "retired"))
    check("h) unlinked it has its own again", (linked.unlink("Demo Own")["ok"], own_age("Demo Own"), status("Demo Own")), (True, 17, "retired"))
    check("h) a body without one takes the leader's", (linked.unlink("Plain")["ok"], own_age("Plain"), status("Plain")), (True, 30, ""))
    underneath("Minor", {"age": 17})
    variant_gate.settle("Minor")
    for body in ("Demo Own", "Minor", "Bare"):
        check(f"h) {body} cannot be linked", (linked.link(body, "Adult")["ok"], linked.leader_of(body), status(body)), (False, None, "retired"))
        given = {**character.get_character_profile(body), "linked_to": "Adult"}
        check(f"h) {body}: nor by a profile save", (character.save_character_profile(body, given), status(body)), (False, "retired"))
    check("h) a retired leader takes nobody", (linked.link("Plain", "Minor")["ok"], linked.create_linked("Minor", "Demo Small")["ok"], row("Demo Small"), status("Plain")),
          (False, False, None, ""))
    check("h) nobody active is refused", active_refused(), [])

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
    from app.imagegen.selection import BackendPool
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
    service.enabled, service.instance, service._pool = True, None, BackendPool([])  # enabled is asked of the pool as well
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
    character.save_character_config("Gone", {**(character.get_character_config("Gone") or {}), "home_location": "P"})
    character.save_character_profile("Gone", {**character.get_character_profile("Gone"), "age": 18})
    check("d) back at home", character.get_character_current_location("Gone"), "P")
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


def during(root):
    import threading as threads
    from types import SimpleNamespace as Some
    from unittest.mock import patch
    from app.core import act_engine, chat_engine, llm_queue, llm_router, memory_situational, skill_gate, streaming, thoughts, variant_gate
    from app.core.db import get_connection, transaction
    from app.imagegen.base import MediaGenerationDisabled
    from app.imagegen.service import ImageService as Service
    from app.models import character, instagram, world
    http = client()
    admin = http["admin"][0]
    world.upsert_location({"id": "P", "name": "Place", "pos_x": 0.0, "pos_z": 0.0, "rooms": [{"id": world.GROUND_ROOM_ID, "name": ""}]}, sync_world=False)
    make("Gone"), make("Mate")
    nothing = lambda: None  # noqa: E731

    def retire():
        underneath("Gone", {"age": 17})
        variant_gate.settle("Gone")

    def back():
        underneath("Gone", {"age": 30})
        variant_gate.settle("Gone")
        for name in ("Gone", "Mate"):
            character.save_character_current_location(name, "P")

    def count(table):
        return get_connection().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def refused(call):
        try:
            got = call()
            return asyncio.run(got) if asyncio.iscoroutine(got) else got
        except variant_gate.CharacterRetired as e:
            return "media" if isinstance(e, MediaGenerationDisabled) else "refused"

    class Queue:
        meanwhile = staticmethod(nothing)

        def submit(self, **_):
            Queue.meanwhile()
            return Some(content='<tool name="Demo">{"x": 1}</tool> Hello there.', usage=None)

        def submit_gpu_task(self, callable_fn, **_):
            return callable_fn()

        async def register_chat_active_async(self, *_, overflow=False, **__):
            return ("t", chosen) if overflow else "t"

        def register_chat_done(self, _):
            pass
    chosen = Some(model="demo", provider_name="demo", create_llm=lambda **_: object())
    from app.core import provider_queue
    real_queue = llm_queue.LLMQueue
    llm_queue.get_llm_queue = Queue
    chat_engine.get_llm_queue = Queue

    # the chat turn
    ran, said, followups = [], [], []
    context = {"llm": object(), "system_content": "s", "messages": [{"role": "user", "content": "Mate: hi"}], "moment_content": "", "room_mode": False, "mode": "single",
               "tools_dict": {"Demo": lambda *_: skill_gate.run_tool("Gone", "Demo", lambda: ran.append(1) or "done")}, "tool_format": "tag", "tool_llm": None, "agent_config": {},
               "agent_tools": [], "full_chat_history": [], "user_display_name": "Mate", "speaker": "Mate", "medium": "messaging"}

    class Later:
        """The follow-up thread, run when the test says so."""
        def __init__(self, target=None, daemon=None, **_):
            self.target = target

        def start(self):
            followups.append(self.target)

    def turn(meanwhile, before_followup=nothing):
        back()
        ran.clear(), said.clear(), followups.clear()
        Queue.meanwhile = staticmethod(meanwhile)
        stored = count("chat_messages")
        with patch.object(chat_engine, "build_chat_context", lambda *_, **__: dict(context)), patch.object(threads, "Thread", Later), \
                patch.object(memory_situational, "build_situational_block", lambda *_, **__: ""):
            answer = chat_engine.run_chat_turn("", "Gone", "Mate", "hello", publish_reply=lambda text: said.append(text) or Some(source=None))
            before_followup()
            for target in list(followups):
                target()
        Queue.meanwhile = staticmethod(nothing)
        return answer, len(said), count("chat_messages") - stored, len(ran)
    check("i) (a chat turn)", turn(nothing), ("Hello there.", 1, 4, 1))
    check("i) retired while the model writes: nothing said, stored, done", turn(retire), ("", 0, 0, 0))
    check("i) retired before the follow-up: no tool", turn(nothing, retire)[3], 0)
    check("i) no post-processing", chat_engine.post_process_response("", "Gone", "hi", "**I feel glad**", {}, None, "Mate", []), {"mood": None, "location": None, "activity": None})
    check("i) no tool of any kind", (str(skill_gate.run_tool("Gone", "Demo", lambda: ran.append(1)))[:6], str(skill_gate.run_gated("Gone", "demo", lambda: ran.append(1)))[:6], len(ran)),
          ("Error:", "Error:", 0))

    # the thought
    processed = []

    class Agent:
        meanwhile = staticmethod(nothing)

        def __init__(self, **_):
            pass

        async def stream(self, *_):
            yield streaming.ContentEvent("A quiet thought")
            Agent.meanwhile()

    def think(meanwhile):
        back()
        processed.clear()
        Agent.meanwhile = staticmethod(meanwhile)
        with patch.object(streaming, "StreamingAgent", Agent), patch.object(llm_router, "resolve_llm", lambda *_, **__: chosen), \
                patch.object(chat_engine, "post_process_response", lambda *_, **__: processed.append(1) or {}):
            asyncio.run(thoughts.ThoughtRunner().run_thought_turn("Gone", system_prompt_override="s", suppress_notification=True))
        return len(processed)
    check("i) a thought: control, retired", (think(nothing), think(retire)), (1, 0))

    # the act
    def act(meanwhile):
        back()

        async def storyteller(*_, **__):
            meanwhile()
            return "The door opens.", []
        with patch.object(act_engine, "_run_storyteller_agent", storyteller):
            return refused(lambda: act_engine.perform_act("Gone", "opens the door", "room")) == "refused"
    check("i) an act: control, retired", (act(nothing), act(retire)), (False, True))

    # the story player
    from app.routes import story as stories
    demo = {"meta": {"tts": False, "visualize": False}, "sections": {"start": {"prompt": "x", "options_map": {}, "options_labels": {}}}}
    states = []

    async def resolve(*_, **__):
        return chosen

    def play(meanwhile):
        back()
        states.clear()
        Agent.meanwhile = staticmethod(meanwhile)
        with patch.object(stories, "get_story", lambda _: demo), patch.object(stories, "StreamingAgent", Agent), patch.object(llm_router, "resolve_llm_async", resolve), \
                patch.object(stories, "save_story_state", lambda *a: states.append(a)), patch.object(stories, "get_story_state", lambda *_: None):
            return admin.post("/story/play", json={"character_name": "Gone", "story_filename": "x.md"}).status_code, len(states)
    check("i) a story: control, retired", (play(nothing), play(retire)), ((200, 1), (200, 0)))
    with patch.object(stories, "get_story", lambda _: demo):
        check("i) a new one is refused", admin.post("/story/play", json={"character_name": "Gone", "story_filename": "x.md"}).status_code, 409)

    # the pair reaction, the post
    from app.core import pair_reaction
    from plugins.interact import reaction
    answers = []

    def react(meanwhile):
        back()
        answers.clear()

        def write(**_):
            meanwhile()
            return Some(content="x")
        with patch.object(reaction, "reaction_prompt", lambda *_: ("s", "u")), patch.object(llm_router, "llm_call", write), \
                patch.object(reaction, "parse_reaction", lambda _: (True, "yes", 1, False)), patch.object(pair_reaction, "answer", lambda *a, **k: answers.append(a) or {}):
            reaction._react("order", "1", "Mate", "Gone")
        return len(answers)
    check("i) a pair reaction: control, retired", (react(nothing), react(retire)), (1, 0))
    back()
    check("i) (a post)", isinstance(refused(lambda: instagram.create_post("Gone", "a.png", "hi")), dict))
    retire()
    check("i) a post", (refused(lambda: instagram.create_post("Gone", "a.png", "hi")), len(instagram.load_feed())), ("refused", 1))

    # the texts an admin asks for
    from app.core import day_consolidation, secret_engine
    from app.models import account, notifications, secrets

    def written(call, table, meanwhile):
        back()

        def write(*_, **__):
            meanwhile()
            return Some(content='[{"content": "a quiet secret"}]', usage=None)
        before = count(table)
        with patch.object(llm_router, "llm_call", write):
            refused(call)
        return count(table) - before
    for label, table, call in (("a secret", "secrets", lambda: secret_engine.generate_secrets("Gone", 1)),
                               ("a diary page", "diary_entries", lambda: day_consolidation.write_diary_page("Gone", "Y0001-D001", "a walk"))):
        check(f"i) {label}: control, retired", (written(call, table, nothing), written(call, table, retire)), (1, 0))

    # whoever calls a model: the queue itself, and the call in front of it
    handed = []

    def ask(meanwhile, start=back):
        start()
        handed.clear()

        def answer(*_, **__):
            handed.append(1)
            meanwhile()
            return Some(content="x")
        with patch.object(real_queue, "_submit_once", answer), provider_queue.caller_handles_failure():
            return refused(lambda: object.__new__(real_queue).submit("demo", 1, None, "x", agent_name="Gone").content), len(handed)
    check("i) a model call: control, retired meanwhile, retired", (ask(nothing), ask(retire), ask(nothing, retire)), (("x", 1), ("refused", 1), ("refused", 0)))
    with patch.object(llm_router, "resolve_llm", lambda *_, **__: handed.append("reserved")):
        check("i) no model is reserved for it", (refused(lambda: llm_router.llm_call("consolidation", "s", "u", agent_name="Gone")), handed), ("refused", []))

    # what failed after the answer
    told = []

    def failed():
        told.clear()
        with patch.object(account, "is_player_controlled", lambda _: True), patch.object(notifications, "create_notification", lambda *a, **k: told.append("notice")), \
                patch("app.core.perception.announce_action", lambda *a, **k: told.append("line")):
            return streaming.report_deferred_failure("Gone", "Demo", "Error: demo", speaker="Mate"), list(told)
    back()
    check("i) (a deferred tool failed)", failed(), (True, ["line", "notice"]))
    retire()
    check("i) of a retired one nobody is told", failed(), (True, []))

    def retire_speaker():
        underneath("Mate", {"age": 17})
        variant_gate.settle("Mate")
    check("i) the speaker retired before the follow-up: no tool", turn(nothing, retire_speaker)[3], 0)
    underneath("Mate", {"age": 30})
    variant_gate.settle("Mate")

    # the post, whole
    from app.core.task_queue import get_task_queue
    from plugins.instagram.skill_post import InstagramSkill

    def publish(meanwhile):
        back()
        user_file("Gone")
        skill = object.__new__(InstagramSkill)
        service = Some(generate_from_input=lambda _: "picture", last_enhanced_prompt="", last_image_meta={})

        def analysed(*_):
            meanwhile()
            return "a hill"
        before = len(instagram.load_feed())
        with patch.object(InstagramSkill, "_parse_input", lambda *_: {"image_prompt": "a hill", "caption": "hi", "agent_name": "Gone", "user_id": ""}), \
                patch.object(InstagramSkill, "_get_effective_config", lambda *_: {"post_cooldown_hours": 0}), patch.object(InstagramSkill, "_get_image_skill", lambda _: service), \
                patch.object(InstagramSkill, "_extract_filename", lambda *_: "one.png"), patch.object(InstagramSkill, "_analyze_image", analysed):
            skill.execute("{}")
        with get_task_queue()._connect() as conn:
            state = conn.execute("SELECT status FROM tasks WHERE task_type='instagram_post' ORDER BY rowid DESC").fetchone()[0]
        file = instagram.get_instagram_dir() / "one.png"
        there = file.exists()
        file.unlink(missing_ok=True)
        return len(instagram.load_feed()) - before, state, there
    check("i) a whole post: control, retired", (publish(nothing), publish(retire)), ((1, "completed", True), (0, "failed", False)))

    # the diary call: the channel gets no name, only generate() knows it
    happens = {"now": nothing}
    backend, renders = fake_backend(lambda: happens["now"]())
    picture = user_file("Gone")
    link = root / "beside.png"
    link.symlink_to(picture)

    def draw(who, refs=None, now=nothing):
        happens["now"] = now
        renders.clear()
        got = refused(lambda: Service.run_on_backend_channel(backend, lambda: backend.generate("a page", "", {"width": 1024, "height": 768, "reference_images": refs or {}},
                      log_meta={"agent_name": who, "original_prompt": "a page", "auto_enhance": False}), task_type="secret_diary_presentation", label="Page illustration"))
        return got, len(renders)
    back()
    check("i) (the diary)", draw("Gone", {"1": str(picture)}), ([b"picture"], 1))
    check("i) the diary of one retired meanwhile is dropped", draw("Gone", now=retire), ("media", 1))
    check("i) the diary of a retired one is not rendered", draw("Gone"), ("media", 0))
    check("i) nor anybody with a file of it", [draw("Mate", {"1": refs}) for refs in (str(picture), picture, str(link), [str(picture)])], [("media", 0)] * 4)
    check("i) a name that is no character, a file of somebody else", [draw("Key"), draw(""), draw("Mate", {"1": str(user_file("Mate"))}), draw("Mate", {"1": "http://localhost/Gone/a.png"})],
          [([b"picture"], 1)] * 4)

    # pooling
    from app.core import npc_pool
    from app.models.chat import save_message
    make("Guest", template="npc-temporary")
    with transaction() as conn:
        conn.execute("INSERT INTO summaries (character_name, kind, date_key, partner, content) VALUES ('Guest', 'daily', 'Y0001-D001', '', 'A quiet day.')")
    save_message({"role": "user", "content": "hello", "timestamp": "2026-01-01T00:00:00+00:00", "speaker": "Mate"}, character_name="Guest", partner_name="Mate")
    underneath("Guest", {"age": 17})
    variant_gate.settle("Guest")
    traces = lambda: [get_connection().execute(f"SELECT COUNT(*) FROM {t} WHERE character_name='Guest'").fetchone()[0] for t in ("summaries", "chat_messages")]  # noqa: E731
    check("j) a retired NPC is not pooled, nothing is lost", (traces(), npc_pool.pool_npc("Guest", "ttl"), status("Guest"), traces()), ([1, 1], False, "retired", [1, 1]))
    make("Visitor", template="npc-temporary")
    with patch.object(character, "set_character_status", lambda *_: False):
        check("j) a status that is not written is no success", npc_pool.pool_npc("Visitor", "ttl"), False)

    # quests
    from app.core import quest_engine, quest_packs, quest_repeat, quest_types
    from app.models import quest_stories, quests
    quest_types.register()
    back()
    errand = {"summary": "", "roles": [{"key": "giver", "kind": "character", "description": "who asks"}, {"key": "place", "kind": "location", "description": "where"}],
              "steps": [{"id": "s1", "text": "Go to {place}", "condition": {"type": "at_place", "params": {"place": "place"}}}], "state": "ready"}
    bound = {"giver": {"name": "Gone"}, "place": {"location_id": "P"}}
    opened = quests.create_template(title="Errand", **errand)
    again = quests.create_template(title="Again", repeat={"mode": "cooldown", "cooldown_s": 3600}, dependencies=[{"role": k, "binding": v} for k, v in bound.items()], **errand)
    run_id = quest_engine.start_run(opened["id"], bound)["id"]
    quests.set_run_state(quest_engine.start_run(again["id"], bound)["id"], "done")
    quest_pack = quest_packs.export_quest(again["id"])
    story_pack = quest_packs.export_story(quest_stories.create_story(title="The fair", premise="A fair.", cast_names=["Gone", "Mate"], chapters=[{"goal": "Open", "quests": 1}])["id"])
    retire()

    def codes(call, error):
        try:
            call()
            return []
        except error as e:
            return [i["code"] for i in e.issues]
    check("j) no new run", codes(lambda: quest_engine.start_run(opened["id"], bound), quest_engine.QuestRefused), ["character_retired"])
    with transaction() as conn:
        conn.execute("UPDATE quest_runs SET ended_game_ts='Y0001-D001T00:00:00' WHERE template_id=?", (again["id"],))
    from app.core.game_time import GameTime
    from app.core.timeutils import set_game_time
    set_game_time(GameTime.parse("Y0001-D010T12:00:00"))
    with patch.object(quest_repeat, "_frozen", lambda: False):
        check("j) no repeat", {k: v for k, v in quest_repeat.tick().items() if k != "skipped"}, {"started": [], "refused": [again["id"]]})
    check("j) no import", codes(lambda: quest_packs.import_pack(quest_pack, bound), quest_packs.ImportRefused), ["character_retired"])
    check("j) no story import", codes(lambda: quest_packs.import_pack(story_pack, {}), quest_packs.ImportRefused), ["character_retired"])
    check("j) an open run is not judged", (quest_engine.check_bindings(quests.get_template(opened["id"]), bound, strict=True), quests.get_run(run_id)["state"]), ([], "open"))

    # the transformation package, the takeover, the re-init
    from plugins.transformation import store
    store.ensure_schema()
    with transaction() as conn:
        conn.execute("INSERT INTO transformation_active (character_name, body, def_id, started_game) VALUES ('Mate', 'Gone', 'd', 'Y0001-D001T00:00:00')")
    from plugins.transformation import engine
    store.invalidate()
    check("j) a leader whose body was retired is back already", (engine.revert("Mate", reason="expired")["ok"], count("transformation_active")), (True, 0))
    with transaction() as conn:
        conn.execute("INSERT INTO transformation_active (character_name, body, def_id, started_game) VALUES ('Mate', 'Gone', 'd', 'Y0001-D001T00:00:00')")
    with transaction() as conn:
        check("j) the row of a retired body goes", store.delete_character_rows(conn, "Mate"), 1)
    from app.core import users, variant_age
    from app.models import account
    player = http["player"][1]
    users.update_user(player, allowed_characters=["Mate"], settings={"active_character": "Mate"})
    asked = []
    with patch.object(variant_age, "refusal_of", lambda n: asked.append(n) or ""):
        check("j) who is controlled: no age is judged", (account.get_active_character_for_user(player), len(asked)), ("Mate", 0))
    check("j) a takeover judges", refused(lambda: account.set_active_character("Gone")), "refused")
    from app.core import character_reset
    character.set_character_status("Guest", "pooled")

    def broken(name):
        with transaction() as conn:
            conn.execute("DELETE FROM character_state WHERE character_name=?", (name,))
        raise RuntimeError("demo")
    with patch.object(character_reset, "_reset_mechanical_state", broken):
        result = character_reset.reset_character("Guest", character_reset.SCOPE_REINIT)
    check("j) a re-init that raises keeps what it returns to", (variant_gate.retired_from("Guest"), [e["error"] for e in result["errors"] if e["store"] == "character_state"]), ("pooled", ["demo"]))
    check("j) nobody active is refused", active_refused(), [])
    return FAILURES


def before_boot(root):
    """Two characters stored as active, as a world that never knew the rule; and an admin's session."""
    from app.core import sessions, users
    from app.core.db import transaction
    for name, age in (("Demo Small", 17), ("Demo Grown", 30)):
        make(name)
        underneath(name, {"age": age})
    with transaction() as conn:
        conn.execute("UPDATE characters SET status=''")
    return sessions.create_session(users.create_user("demo-admin", "long-enough-1", role=users.ROLE_ADMIN))


def after_boot(root):
    from app.models import character
    return [status("Demo Small"), status("Demo Grown"), character.list_available_characters()]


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


#: Routes that start something for the character: the answer to a retired one is 409, before anything of the route runs.
STARTS = """act generate-profile-image expression-generation expressions/{filename}/regenerate model-refs/generate base-body/images base-body/model base-body/skin-step
    base-body/run-all base-body/shape/from-picture base-body/mesh-repair base-body/full-body-reference/generate hair hair/describe-from-profile hair/npc-from-picture
    garments/{item_id}/run garments/{item_id}/mesh/fetch garments/{item_id}/footwear/mesh/fetch model3d/generate model3d/rerig model3d/face-cleanup model3d/face-retexture
    model3d/fetch-job model3d/extension-rig model3d/extension-rig/batch model3d/build-current outfit-batch/start images/{image_name}/detect-characters images/{image_name}/regenerate
    images/{image_name}/animate images/{image_name}/suggest-animate-prompt memory/consolidate panels/{package_id}/action figure/build figure/refit figure/shape-view
    figure/template/{item_id}/suggest figure/template/{item_id}/real-drape figure/template/{item_id}/front/retry figure/template/{item_id}/views/{view}/generate
    figure/template/{item_id}/cut/generate""".split()
STARTS = {f"post /characters/{{character_name}}/{one}" for one in STARTS} | {
    "post /diary/{user_id}/{character_name}/summary", "post /secrets/{character_name}/generate", "post /tts/speak", "post /instagram/post/{post_id}/regenerate",
    "post /instagram/post/{post_id}/suggest-animate-prompt", "post /instagram/post/{post_id}/animate"}
#: What empties or changes the character of the sweep comes last.
LAST = ("/images/{image_filename}", "/switch-template", "/memory/wipe", "/fresh-start", "/link", "/linked")


def sweep(root, who="retired"):
    """Every writing route of a character, with a body that has something for each: which of them hand something to a model."""
    import base64
    import time
    from types import SimpleNamespace as Some
    from app.core import llm_queue, llm_router, task_queue, variant_gate
    from app.core.db import transaction
    from app.imagegen import routing
    from app.imagegen.service import ImageService
    from app.models import character, inventory, world
    admin, _ = client()["admin"]
    world.upsert_location({"id": "P", "name": "Place", "pos_x": 0.0, "pos_z": 0.0, "rooms": [{"id": "hall", "name": "Hall"}, {"id": world.GROUND_ROOM_ID, "name": ""}]}, sync_world=False)
    make("Gone", character_personality="calm", outfit_exposed="a coat", hair_appearance="short"), make("Mate")
    coat = inventory.add_item("Coat", category="outfit_piece", outfit_piece={"slots": ["top"]}, prompt_fragment="a red coat")["id"]
    inventory.add_to_inventory("Gone", coat)
    picture = user_file("Gone")
    picture.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="))
    for name in ("Gone", "Mate"):
        character.save_character_current_location(name, "P")
    from app.models import instagram
    post = instagram.create_post("Gone", "one.png", "a day out", image_prompt="a hill")
    (instagram.get_instagram_dir() / "one.png").write_bytes(picture.read_bytes())
    from app.core.timeutils import game_time
    from app.models.chat import save_message
    for speaker, role in (("Mate", "user"), ("Gone", "assistant")):
        save_message({"role": role, "content": "hello there", "timestamp": "2026-01-01T00:00:00+00:00", "speaker": speaker}, character_name="Gone", partner_name="Mate")
    from app.models import memory
    memory.add_memory("Gone", "a walk to the hill", memory_type="episodic")
    calls = []

    def record(what, answer=None):
        def handed(*args, **kwargs):
            if not any('"agent_name": "Mate"' in str(a) for a in args):     # the setup gave Mate an expression picture, which is made whenever
                calls.append(what)
            if answer is None:
                raise RuntimeError("demo")
            return answer
        return handed
    chosen = Some(model="demo", provider_name="demo", pinned=True, create_llm=lambda **_: object())
    said = Some(content='[{"content": "a secret"}]', usage=None)

    def replace(owner, name, new):
        """Also where a module holds the function under its own name."""
        old = getattr(owner, name)
        setattr(owner, name, new)
        for module in list(sys.modules.values()):
            if getattr(module, "__name__", "").startswith(("app.", "plugins.")) and vars(module).get(name) is old:
                setattr(module, name, new)
    replace(llm_router, "llm_call", record("llm", said))
    replace(llm_router, "resolve_llm", lambda *_, **__: chosen)
    llm_queue.LLMQueue.submit = record("llm", said)
    llm_queue.LLMQueue.register_chat_active = record("stream")
    llm_queue.LLMQueue.submit_gpu_task = record("media")
    replace(routing, "run_routed", record("media"))
    for name in ("run_on_backend_channel", "generate_from_input", "generate_video", "generate_mesh"):
        setattr(ImageService, name, staticmethod(record("media")) if name == "run_on_backend_channel" else record("media"))
    task_queue.TaskQueue.submit = record("task", "t1")
    if who == "retired":
        underneath("Gone", {"age": 17})
        variant_gate.settle("Gone")

    from app.server import app
    document = app.openapi()
    given = {"text": "waves", "scope": "here", "message": "hello", "content": "hello", "prompt": "a hill", "date": str(game_time())[:10], "count": 1, "fields": {"height": 171},
             "view": "front", "views": ["front"], "kind": "body", "location": "P", "location_id": "P", "current_location": "P", "force": True, "to": "Mate", "other": "Mate",
             "item_id": coat, "slot": "top", "leader": "Mate", "action": {"type": "send_message", "message": "x"}, "character": "Gone", "agent": "Gone", "character_name": "Gone",
             "expression": "happy", "step": "ghost", "prompt_text": "a hill", "caption": "a day", "new_template": "human-roleplay", "mode": "preview", "user_id": "x"}
    named = {"character_name": "Gone", "character": "Gone", "user_id": "x", "item_id": coat, "view": "front", "image_filename": "one.png", "image_name": "one.png", "filename": "one.png",
             "post_id": str(post.get("id", "")), "step": "ghost", "kind": "body", "skill_name": "take_photo", "slot_id": "chest", "section_id": "personality", "other": "Mate"}

    def filled(schema, depth=0):
        """A value a typed body accepts."""
        if "$ref" in schema:
            schema = document["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
        if "anyOf" in schema:
            return filled(schema["anyOf"][0], depth)
        if "default" in schema and schema["default"] not in (None, "", [], {}):
            return schema["default"]
        if schema.get("enum"):
            return schema["enum"][0]
        kind = schema.get("type")
        if kind == "object":
            return {k: given[k] if k in given and not isinstance(filled(v, depth + 1), (bool, float)) else filled(v, depth + 1) for k, v in schema.get("properties", {}).items()
                    if depth < 3 and (k in schema.get("required", ()) or k in given)}
        return {"string": "x", "integer": 1, "number": 1.0, "boolean": True, "array": []}.get(kind, {})
    out = {}
    paths = [(m, p) for p, methods in document["paths"].items() for m in methods if m != "delete"
             and (re.search(r"\{(character_name|character|post_id)\}", p) or p in ("/tts/speak", "/story/play", "/scheduler/jobs"))]
    if who != "retired":
        paths = [x for x in paths if x[1] not in ("/characters/{character_name}/link", "/characters/{character_name}/linked")]
    for method, path in sorted(paths, key=lambda x: x[1].endswith(LAST)):
        address = re.sub(r"\{(\w+)\}", lambda m: named.get(m[1], "x"), path)
        content = document["paths"][path][method].get("requestBody", {}).get("content", {})
        body = {**given, **(filled(content["application/json"]["schema"]) or {})} if "application/json" in content else given
        if any(c.startswith("multipart") for c in content):
            asked = {"files": {"file": ("a.png", picture.read_bytes() if picture.exists() else b"x", "image/png")}, "data": {"view": "front", "kind": "body"}}
        else:
            asked = {"json": body}
        calls.clear()
        before = set(threading.enumerate())
        code = admin.request(method.upper(), address, **asked).status_code
        until = time.monotonic() + 5
        for one in set(threading.enumerate()) - before:
            if one.ident and not one.name.startswith(("AnyIO", "asyncio_", "ThreadPool")):   # enumerate() lists one about to start, too
                one.join(max(0.0, until - time.monotonic()))
        time.sleep(0.02)
        out[f"{method} {path}"] = [code, sorted(set(calls))]
        if who == "retired" and status("Gone") != "retired":
            raise RuntimeError(f"{path} brought it back")
    return out


ROLES = {f.__name__: f for f in (ordinary, ways, families, meaning, during, sweep, before_boot, after_boot, prompt)}


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, *given, tree=ROOT):
    env = {**os.environ, "PYTHONPATH": str(tree), "GATE_ROOT": str(tree),
           "ANIMATION_CLIPS_DIR": str(root.parent / "clips")}
    done = subprocess.run([sys.executable, __file__, "--in", str(root), role, *given], cwd=tree, capture_output=True, text=True, timeout=900, env=env)
    lines = [line for line in done.stdout.splitlines() if line.startswith("=> ")]
    print("\n".join(line for line in done.stdout.splitlines() if re.match(r"  (ok  |FAIL| {7})", line)))
    if done.returncode or not lines:
        FAILURES.append(role)
        print(f"  FAIL {role} ended with {done.returncode}\n{done.stdout[-1500:]}\n{done.stderr[-5000:]}")
        return None
    return json.loads(lines[-1][3:])


def served(root, session, tree=ROOT):
    """The answers of a real server on ``root``: the roster and the admin list. Only this process is stopped."""
    import socket
    import time
    import urllib.request
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    work = root.parent / "server"
    (work / "instance").mkdir(parents=True)
    (work / "static").symlink_to(tree / "static")
    (work / "instance" / "config.json").write_text(json.dumps({"providers": [], "server": {"port": port}}))
    env = {**os.environ, "PYTHONPATH": str(tree), "STORAGE_DIR": str(root), "INSTANCE_DIR": str(work / "instance"), "ANIMATION_CLIPS_DIR": str(root.parent / "clips")}

    def get(path):
        ask = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Cookie": f"av_session={session}"})
        with urllib.request.urlopen(ask, timeout=20) as answer:
            return json.loads(answer.read())
    with open(work / "said", "w") as said:
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.server:app", "--host", "127.0.0.1", "--port", str(port)], cwd=work, env=env, stdout=said, stderr=said)
        try:
            for _ in range(240):
                if server.poll() is not None:
                    break
                try:
                    get("/health")
                    break
                except OSError:
                    time.sleep(0.5)
            listed = get("/characters/list")["characters"]
            return sorted((c["name"], c["status"], c.get("reason", "")) for c in listed)
        except OSError as e:
            return f"{e}: {(work / 'said').read_text()[-1500:]}"
        finally:
            server.terminate()
            try:
                server.wait(60)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


def writers():
    direct = re.compile(r'\b(INSERT(\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(\s+OR\s+\w+)?)\s+"?characters\b', re.I)
    dynamic = re.compile(r'\b(INSERT(\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(\s+OR\s+\w+)?)\s+"?$', re.I)
    found, sources = set(), {}
    for path in [*sorted((ROOT / "app").rglob("*.py")), *sorted((ROOT / "plugins").glob("*/**/*.py"))]:
        text = path.read_text(encoding="utf-8")
        if not re.search(r"characters|INTO|UPDATE", text, re.I):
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
        for role in (only and [only] or ("ways", "families", "meaning", "during")):
            if role not in ("boot", "sweep"):
                print(role)
                FAILURES.extend(run(variant(role), role) or [])
        if only in ("", "sweep"):
            print("l) every route of a character")
            active, retired = run(variant("sweep-active"), "sweep", "active") or {}, run(variant("sweep-retired"), "sweep") or {}
            hands = {route for route, (_, calls) in active.items() if calls}
            check("l) (an active one: routes that hand something to a model)", len(hands) >= 12, True)
            check("l) each of them is a start", sorted(hands - STARTS), [])
            check("l) a retired one: nothing is handed to a model", {route: calls for route, (_, calls) in retired.items() if calls}, {})
            check("l) no start begins", {route: retired.get(route, [None])[0] for route in STARTS if retired.get(route, [None])[0] != 409}, {})
            check("l) and none breaks", {route: code for route, (code, _) in retired.items() if code >= 500}, {})
        if only in ("", "boot"):
            print("k) a real server")
            real = variant("real")
            listed = served(real, run(real, "before_boot"))
            check("k) the admin list", listed, [("Demo Grown", "", ""), ("Demo Small", "retired", "under 18")])
            check("k) statuses and roster", run(real, "after_boot"), ["retired", "", ["Demo Grown"]])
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
        here, there = run(folder / "ordinary", "ordinary"), run(folder / "pinned", "ordinary", tree=old)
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
        answer = ROLES[sys.argv[3]](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main(*sys.argv[1:2]))
