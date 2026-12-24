#!/usr/bin/env python3
"""Smoke: released characters arrive in a variant, follow the base, and are taken back (app/core/variant_characters.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_characters.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md, stage 4, and the plan of that stage. A real base and real variants in temp folders. The base:
  demo-one   30  text "short", height 170, language "low" voice, look image images/me.png, a T-pose, a model of the worn outfit and one of the body, soul personality "calm" and
                 presence "quiet", goals "rest"; wears coat (top) and bob (hair); has coat 1, bob 1, ring 2; outfit s1 of the coat; a day with one slot at Q; home R
  demo-twin      a body of demo-one, no age of its own
  demo-two   20  nothing but a home at R
Expected, by the rules of that stage:
a) ARRIVAL. After release and sync everything listed above is in the variant what it is in the base, and so are the files; the model served is that of the body, as
   in the base (nobody has built the outfit on it); chats and memories are empty; demo-one and demo-two are active and stand at R, demo-twin is dormant; the answer names all three, nothing blocked
   and nothing missing. While it arrives (after the transaction, before the equipment) each is retired. The next sync writes nothing, no row of any
   table differs. No job; the base's files are the same bytes. For the improvements and the refit it is the base's.
b) FOLLOWING. Base: text "tall", personality "loud", another model, a new T-pose. Here meanwhile: presence "mine", a mood, a journey, an order, a goal text
   -> all of these stay and all of the base's comes. The ring that was given away does not come again.
c) CONFLICT and BLOCK in one plan: text changed on both sides, demo-two is 16 in the base -> one open conflict, demo-two retired, in no roster, not playable
   (409), its chat still there; a second sync writes nothing. 20 again -> active, and stands somewhere. A leader of 16 takes its body along, and brings it back. Deleted in the base -> retired, listed, chat there.
d) UNDO of a) -> all retired, "release undone", not released, every row and file still there; a new release and a sync: active, no second equipment, the
   chats are there. UNDO of b): text, personality, model and T-pose are the old ones, presence, mood and goal stay; a model that was changed here since stays.
e) CRASH of the sync of a) at each of five points, then recover and the settling of a boot: before the commit the old world, whose next sync does it;
   afterwards every row of every table and every file is what an undisturbed sync leaves. Texts lost from the staging folder are written again.
   The undo, dying after its commit, is finished the same way. Dies between commit and equipment: retired until the boot.
f) RACES. A thread that saves the profile all the time: its last count is there, and the text of the base. A thread that holds the profile and waits at the
   gate: both end. Withdrawn after the export was read: nothing of it is written. A name that came up here meanwhile: blocked with that reason.
g) WHAT IS NOT HERE. Ring deleted, place Q deleted, an own outfit "s1": the ring is left out and named, the slot has no place, the set gets another id.
   No room on the disk: refused before anything is written.
h) An export that says "accepted" of a 17-year-old brings nobody. One that brings along an age or a leader does not get it into the profile.
"""
import copy
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_crash as crash  # noqa: E402
import smoke_variant_gate as gate  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402

check, FAILURES = worlds.check, worlds.FAILURES
ONE, TWIN, TWO = "demo-one", "demo-twin", "demo-two"
ALL = (ONE, TWIN, TWO)
FOLLOW = ("age", "height", "character_appearance", "profile_image", "language", "linked_to", "template")


# --- inside a world: every function here runs in a process of its own ---------------------------------------------------

def rows(query, *values):
    from app.core.db import get_connection
    return [tuple(r) for r in get_connection().execute(query, values).fetchall()]


def underneath(name, **values):
    gate.underneath(name, values)


def signature(name):
    from app.core.model_refs import current_outfit_state
    return current_outfit_state(name)[2]


def people(root):
    from app.core.db import transaction
    from app.models import inventory
    worlds.make_base(root)
    for name, age, more in ((ONE, 30, {"height": 170, "character_appearance": "short", "profile_image": "me.png", "language": "de"}), (TWIN, None, {"linked_to": ONE}), (TWO, 20, {})):
        assert gate.make(name, age, "human-default", **more)
    for item, category in (("coat", "outfit_piece"), ("bob", "outfit_piece"), ("ring", "tool")):
        inventory.add_item(item.title(), item_id=item, category=category)
    with transaction() as conn:
        for name, config in ((ONE, {"home_location": "R", "tts_voice": "low"}), (TWIN, {"home_location": "R"}), (TWO, {"home_location": "R"})):
            conn.execute("UPDATE characters SET config_json=? WHERE name=?", (json.dumps(config), name))
        conn.execute("INSERT INTO character_state (character_name, meta) VALUES (?, ?) ON CONFLICT(character_name) DO UPDATE SET meta=excluded.meta",
                     (ONE, json.dumps({"equipped_pieces": {"top": "coat", "hair": "bob"}, "equipped_items": [], "equipped_mesh_pieces": {"hair": "bob"}})))
        for item, count in (("coat", 1), ("bob", 1), ("ring", 2)):
            conn.execute("INSERT INTO inventory_items (character_name, item_id, quantity, acquired_at, meta) VALUES (?, ?, ?, '', '{}')", (ONE, item, count))
        conn.execute("INSERT INTO outfits_sets (id, character_name, name, pieces, image, meta, created_at) VALUES ('s1', ?, 'Walk', '[\"coat\"]', '', '{}', '')", (ONE,))
        conn.execute("INSERT INTO daily_schedules (character_name, enabled, slots, meta) VALUES (?, 1, ?, '{}')", (ONE, json.dumps([{"hour": 8, "location": "Q"}])))
    folder = f"characters/{ONE}"
    for path, text in (("soul/personality.md", "calm"), ("soul/presence.md", "quiet"), ("soul/goals.md", "rest"), ("images/me.png", "a face")):
        worlds.put(root, f"{folder}/{path}", text)
    models(root, "first")
    return worlds.write_export(root)


def models(root, text):
    from app.core import read_scope
    from app.core.base_body import base_signature
    read_scope.clear()
    now = signature(ONE)
    worlds.put(root, f"characters/{ONE}/model3d/{now}.glb", worlds.glb(text))
    worlds.put(root, f"characters/{ONE}/model3d/{now}.json", json.dumps({"character": ONE, "text": text}))
    worlds.put(root, f"characters/{ONE}/model3d/{base_signature(ONE)}.glb", worlds.glb(f"body {text}"))
    worlds.put(root, f"characters/{ONE}/model_refs/tpose_{now}.png", f"T-pose {text}")


def change(root, name, values, *also):
    """The base goes on."""
    underneath(name, **json.loads(values))
    if "models" in also:
        models(root, "second")
        worlds.put(root, f"characters/{ONE}/soul/personality.md", "loud")
    return worlds.write_export(root)


def leaves(root, name):
    from app.core.db import transaction
    with transaction() as conn:
        conn.execute("DELETE FROM characters WHERE name=?", (name,))
    return worlds.write_export(root)


def lie(root, how):
    """An export that says what this code would not."""
    path = max((root / "build_export/exports").glob("*/manifest.json"))
    manifest = json.loads(path.read_text())
    entry = next(e for e in manifest["characters"] if e["name"] == (TWO if how == "young" else ONE))
    if how == "young":
        entry["profile"]["age"] = 17
    else:
        entry["once"]["profile"] = {**(entry["once"].get("profile") or {}), "age": 12, "linked_to": TWO, "character_appearance": "x"}
    path.write_text(json.dumps(manifest))


def picture(root):
    """What there is of each character: what follows, what came along, how it stands."""
    from app.core.model3d import find_model3d_serving
    out = {}
    for name in ALL:
        got = rows("SELECT profile_json, config_json, status FROM characters WHERE name=?", name)
        if not got:
            continue
        profile, config = json.loads(got[0][0]), json.loads(got[0][1])
        state = rows("SELECT meta, current_location FROM character_state WHERE character_name=?", name)
        folder = root / "characters" / name
        model, match = find_model3d_serving(name)
        out[name] = {
            "profile": {k: profile.get(k) or "" for k in FOLLOW}, "voice": config.get("tts_voice") or "", "home": [config.get("home_location") or "", config.get("home_room") or ""],
            "worn": {k: v for k, v in json.loads(state[0][0] or "{}").items() if k.startswith("equipped_") and v} if state else {},
            "has": rows("SELECT item_id, quantity FROM inventory_items WHERE character_name=? ORDER BY item_id", name),
            "outfits": rows("SELECT id, name, pieces FROM outfits_sets WHERE character_name=? ORDER BY name", name),
            "day": [[on, json.loads(slots)] for on, slots in rows("SELECT enabled, slots FROM daily_schedules WHERE character_name=?", name)],
            "soul": {p.stem: p.read_text() for p in sorted((folder / "soul").glob("*.md")) if p.stem in ("personality", "presence", "goals")},
            "files": {str(p.relative_to(folder)): worlds.meaning(folder, str(p.relative_to(folder))) for d in ("images", "model3d", "model_refs") for p in sorted((folder / d).glob("*.*"))},
            "model": [model.name if model else "", match]}
    return out


def stands(root=None):
    return {name: [status or "", place or ""] for name, status, place in
            rows("SELECT c.name, c.status, s.current_location FROM characters c LEFT JOIN character_state s ON s.character_name = c.name ORDER BY c.name")}


def comes(root, *names):
    """Release and sync."""
    from app.core import variant_characters, variant_release, variant_sync
    calls, between, hand_out = worlds.no_jobs(), {}, variant_characters.settle_arrivals

    def noted():
        between.update(stands())
        return hand_out()
    variant_characters.settle_arrivals = noted
    from app.core import expression_regen
    trigger, started = expression_regen.trigger_expression_generation, []
    expression_regen.trigger_expression_generation = lambda *args, **kwargs: started.append(trigger(*args, **kwargs))
    for name in names or ALL:
        variant_release.release(name)
    result = variant_sync.sync()
    from app.core import garment_refit, variant_base
    from app.core.improvements.types import mesh_from_tpose
    step = next(c for c in vars(mesh_from_tpose).values() if isinstance(c, type) and c.__module__ == mesh_from_tpose.__name__ and hasattr(c, "build_objects"))
    assert step.build_objects(step(), f"{ONE}:sig:token", {}) == [("character", ONE)]
    carried = [variant_base.carried("character", name) for name in names or ALL]
    return {"result": {k: result.get(k) for k in ("written", "arrived", "blocked", "missing", "open", "unfinished", "kept_files")}, "between": between, "stands": stands(),
            "carried": carried, "refit": garment_refit._not_of_the_base(), "calls": [*calls, *(one for one in started if one)],
            "chats": rows("SELECT (SELECT COUNT(*) FROM chat_messages) + (SELECT COUNT(*) FROM memories)")[0][0]}


def releases(root, name):
    from app.core import variant_release
    variant_release.release(name)


def again(root):
    from app.core import variant_sync
    result = variant_sync.sync()
    return {k: result.get(k) for k in ("written", "arrived", "blocked", "missing", "unfinished", "kept_files")} | {"open": variant_sync.preview()["counts"]["conflicts"]}


def lives(root):
    """What happens in the variant between two syncs, then a sync."""
    from app.core import motion_orders
    from app.core.db import transaction
    worlds.no_jobs()
    journey = {"target": "Q", "waypoints": [[500, 0], [100, 0]], "started_at_s": 5.0, "speed_m_s": 1.0}
    from app.models import character
    assert character.save_character_profile(ONE, {**character.get_character_profile(ONE), "current_feeling": "glad", "journey": journey})
    worlds.put(root, f"characters/{ONE}/soul/presence.md", "mine")
    worlds.put(root, f"characters/{ONE}/soul/goals.md", "run")
    talk(root)
    with transaction() as conn:
        conn.execute("DELETE FROM inventory_items WHERE item_id='ring'")
    order = {"order_id": "o1", "kind": "stay", "seq": 1, "actors": []}
    motion_orders.index_put(copy.deepcopy(order), [ONE])
    result = again(root)
    profile = character.get_character_profile(ONE)
    return {"result": result, "mood": profile["current_feeling"], "journey": profile["journey"] == journey, "order": (motion_orders.index_get(ONE) or {}).get("order_id")}


def talk(root):
    from app.core.db import transaction
    with transaction() as conn:
        for name in (ONE, TWO):
            conn.execute("INSERT INTO chat_messages (character_name, partner, ts, role, content) VALUES (?, 'demo', '2026-01-01T00:00:00+00:00', 'user', 'hello')", (name,))


def own_text(root, text):
    underneath(ONE, character_appearance=text)


def of_two(root):
    """How reachable demo-two is."""
    from app.core import variant_gate, variant_sync
    from app.models.character import list_available_characters
    from app.core.db import transaction
    with transaction() as conn:
        conn.execute("DELETE FROM users")
    admin = gate.client()["admin"][0]
    return {"status": stands()[TWO], "roster": TWO in list_available_characters(), "act": admin.post(f"/characters/{TWO}/act", json={"text": "waves"}).status_code == 409,
            "retired": {r["name"]: r["reason"] for r in variant_gate.retired()}.get(TWO, ""), "said": {b["name"]: b["reason"] for b in variant_sync.status()["blocked"]}.get(TWO, ""),
            "chats": rows("SELECT COUNT(*) FROM chat_messages WHERE character_name=?", TWO)[0][0]}


def undo(root):
    from app.core import variant_release, variant_undo
    calls = worlds.no_jobs()
    result = variant_undo.undo()
    return {"stands": stands(), "blocked": {b["name"]: b["reason"] for b in variant_release.blocked()}, "released": sorted(variant_release.released()),
            "kept": result["kept"], "calls": calls, "kept_files": result["kept_files"]}


def own_model(root):
    now = signature(ONE)
    worlds.put(root, f"characters/{ONE}/model3d/{now}.glb", worlds.glb("mine"))


def dies_undo(root):
    worlds.no_jobs()
    return crash.dies(root, "commit", "undo")


def dies(root, where):
    from app.core import variant_characters, variant_release
    worlds.no_jobs()
    for name in ALL:
        variant_release.release(name)
    if where == "equipment":
        hand_out = variant_characters.settle_arrivals
        variant_characters.settle_arrivals = lambda: os._exit(crash.DEAD) if rows("SELECT 1 FROM variant_characters WHERE equipment<>''") else hand_out()
    return crash.dies(root, where)


def boots(root):
    """What a server does once it is up."""
    from app.core import variant_sync
    calls, before = worlds.no_jobs(), stands()
    variant_sync.settle_recovered()
    return [before, stands(), calls]


def saves(root):
    """A thread saves the profile all the time while a sync runs."""
    from app.core.keyed_lock import keyed_lock
    from app.core import variant_sync
    from app.models import character
    worlds.no_jobs()
    count, stop = [0], threading.Event()

    def busy():
        while not stop.is_set():
            with keyed_lock("character_profile", ONE):
                profile = character.get_character_profile(ONE)
                if character.save_character_profile(ONE, {**profile, "current_feeling": str(count[0] + 1)}):
                    count[0] += 1
            time.sleep(0.02)
    thread = threading.Thread(target=busy)
    thread.start()
    time.sleep(0.2)
    try:
        written = variant_sync.sync()["written"]
    finally:
        time.sleep(0.2)
        stop.set()
        thread.join()
    profile = character.get_character_profile(ONE)
    return [written, profile["current_feeling"] == str(count[0]) and count[0] > 3, profile["character_appearance"]]


def waits(root):
    """Somebody holds the profile and wants to write: they wait at the gate, and the sync for them."""
    from app.core import variant_sync, write_gate
    from app.core.keyed_lock import keyed_lock
    worlds.no_jobs()
    variant_sync.CHARACTER_S = 0.5
    alone, closed, done = variant_sync._alone, threading.Event(), []

    def other():
        with keyed_lock("character_profile", ONE):
            closed.wait(20)
            with write_gate.writing():
                done.append("wrote")
    thread = threading.Thread(target=other)
    from contextlib import contextmanager

    @contextmanager
    def noted():
        with alone():
            closed.set()
            time.sleep(0.1)
            yield
    variant_sync._alone = noted
    thread.start()
    time.sleep(0.1)
    written = variant_sync.sync()["written"]
    thread.join(20)
    return [written, done, json.loads(rows("SELECT profile_json FROM characters WHERE name=?", ONE)[0][0])["character_appearance"]]


def withdrawn(root):
    """An admin takes the release back while the sync copies."""
    from app.core import variant_apply, variant_release, variant_sync
    worlds.no_jobs()
    variant_release.release(TWO), variant_release.release(ONE)
    backup = variant_apply.backup

    def late(*args):
        if ONE in variant_release.released():
            variant_release.withdraw(ONE)
        return backup(*args)
    variant_apply.backup = late
    result = variant_sync.sync()
    return [result["arrived"], sorted(stands()), rows("SELECT COUNT(*) FROM variant_base WHERE kind='character' AND object_id=?", ONE)[0][0], (root / "characters" / ONE).exists()]


def name_taken(root):
    from app.core import variant_release, variant_sync
    from app.core.db import transaction
    worlds.no_jobs()
    variant_release.release(TWO)
    with transaction() as conn:
        conn.execute("INSERT INTO characters (name, template, profile_json, created_at, updated_at) VALUES ('Demo-Two', 'human-default', '{\"age\": 50}', '', '')")
    result = variant_sync.sync()
    return [result["arrived"], result["blocked"], next(r["blocked"] for r in variant_release.listed() if r["name"] == TWO), stands()]


def without(root):
    """The variant has not all of what demo-one names."""
    from app.core.db import transaction
    from app.core import variant_sync
    worlds.no_jobs()
    gate.make("demo-own", 40, "human-default")
    variant_sync.sync()
    with transaction() as conn:
        conn.execute("INSERT INTO outfits_sets (id, character_name, name, pieces, image, meta, created_at) VALUES ('s1', 'demo-own', 'Mine', '[]', '', '{}', '')")
    comes(root, TWO)
    return "ready"


def deletes(root):
    from app.core import variant_apply, variant_characters, variant_release, variant_sync
    from app.models import inventory, world
    worlds.no_jobs()
    variant_release.release(ONE)
    hand_out = variant_characters.settle_arrivals

    def later():       # the world goes on between the transaction and the equipment
        if not rows("SELECT 1 FROM variant_characters WHERE equipment<>''"):
            return hand_out()
        variant_characters.settle_arrivals = hand_out
        assert inventory.delete_item("ring")
        world.delete_location("Q")
        return hand_out()
    variant_characters.settle_arrivals = later
    disk, variant_apply.shutil.disk_usage = variant_apply.shutil.disk_usage, lambda path: type("Usage", (), {"free": 10})
    try:
        full = str(variant_sync.sync())
    except variant_apply.NoSpace as e:
        full = [str(e).split(":")[0], [s for s, in rows("SELECT status FROM variant_syncs ORDER BY id DESC LIMIT 1")], ONE in stands(), sorted(p.name for p in (root / ".variant/staging").glob("*"))]
    variant_apply.shutil.disk_usage = disk
    result = variant_sync.sync()
    return [full, result["missing"], picture(root)[ONE]]


ROLES = {f.__name__: f for f in (people, change, leaves, lie, picture, stands, comes, releases, again, lives, talk, own_text, of_two, undo, own_model, dies, boots, saves, waits,
                                 dies_undo, withdrawn, name_taken, without, deletes, models)}
ROLES["recover"] = crash.recover


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, *args, dead=False):
    done = subprocess.run([sys.executable, __file__, "--in", str(root), role, *args], cwd=ROOT, capture_output=True, text=True, timeout=600,
                          env={**{k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)})
    if dead:
        return done.returncode if done.returncode == crash.DEAD else done.stdout[-2000:] + done.stderr[-4000:]
    lines = [line for line in done.stdout.splitlines() if line.startswith("=> ")]
    if done.returncode or not lines:
        raise SystemExit(f"{role} in {root.name} failed ({done.returncode})\n{done.stdout[-2000:]}\n{done.stderr[-5000:]}")
    for line in done.stdout.splitlines() + done.stderr.splitlines():
        if " ERROR " in line and "no LLM available" not in line:
            check(f"{role}: no error in the log", line, "")
    return json.loads(lines[-1][3:])


def column(root, query):
    conn = sqlite3.connect(root / "world.db")
    try:
        return conn.execute(query).fetchall()
    finally:
        conn.close()


def all_files(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file() and not p.name.startswith("world.db") and p.suffix != ".log"}


def main():
    with tempfile.TemporaryDirectory(prefix="variant-characters-") as folder:
        folder = Path(folder)
        os.environ["ANIMATION_CLIPS_DIR"] = str(folder / "clips")
        base = folder / "base"
        base.mkdir()
        run(base, "people")
        empty = worlds.new_variant(folder, base, "empty", json.loads((base / "build_export/world.json").read_text())["id"])
        worlds.run(empty, "fill")
        there, before = run(base, "picture"), all_files(base)

        print("a) arrival")
        mine = worlds.copy_world(empty, "mine")
        came = run(mine, "comes")
        check("a) the answer", came["result"], {"written": True, "arrived": sorted(ALL), "blocked": [], "missing": [], "open": [], "unfinished": "", "kept_files": []})
        check("a) nobody sees them before they have everything", came["between"], {name: ["retired", ""] for name in ALL})
        home = {ONE: ["", "R"], TWIN: ["dormant", ""], TWO: ["", "R"]}
        check("a) then they are where they belong", came["stands"], home)
        here = run(mine, "picture")
        for name in ALL:
            check(f"a) {name} is as in the base", {k: [here[name][k], v] for k, v in there[name].items() if here[name][k] != v}, {})
        check("a) (the base has it all)", (there[ONE]["voice"], there[ONE]["has"], there[ONE]["model"][1], len(there[ONE]["files"]), there[ONE]["soul"], there[ONE]["worn"]["equipped_pieces"]),
              ("low", [["bob", 1], ["coat", 1], ["ring", 2]], "base", 5, {"goals": "rest", "personality": "calm", "presence": "quiet"}, {"top": "coat", "hair": "bob"}))
        check("a) no chat, no memory, no job", (came["chats"], came["calls"]), (0, []))
        check("a) for every automatic they are the base's", (came["carried"], came["refit"]), ([True] * 3, []))
        tables = crash.all_rows(mine)
        check("a) the next sync", run(mine, "again"), {"written": False, "arrived": [], "blocked": [], "missing": [], "unfinished": None, "kept_files": None, "open": 0})
        check("a) wrote nothing", crash.all_rows(mine) == tables, True)
        check("a) the base is untouched", all_files(base) == before, True)

        print("e) a crash at each point")
        whole = {"rows": tables, "files": {p: worlds.meaning(mine, p) for p in all_files(mine) if p.startswith("characters/")}}
        nobody = {}
        for where, said in (("freeze", "dropped"), ("staging", "dropped"), ("commit", "finished"), ("first rename", "finished"), ("last rename", "finished"), ("equipment", "nothing")):
            root = worlds.copy_world(empty, "dies-" + where.replace(" ", "-"))
            check(f"e) dies: {where}", run(root, "dies", where, dead=True), crash.DEAD)
            check(f"e) {where}: recover", crash.run(root, "recover"), [said, []])
            first, then, calls = run(root, "boots")
            check(f"e) {where}: until the boot nobody is awake", first, nobody if said == "dropped" else {name: ["retired", ""] for name in ALL})
            check(f"e) {where}: the boot", (then, calls), (nobody if said == "dropped" else home, []))
            check(f"e) {where}: the next sync", run(root, "again")["written"], said == "dropped")
            now = crash.all_rows(root)
            check(f"e) {where}: every row", {t: [sorted(set(now[t]) ^ set(whole["rows"][t]))][0] for t in now if now[t] != whole["rows"][t]}, {})
            check(f"e) {where}: every file", {p: worlds.meaning(root, p) for p in all_files(root) if p.startswith("characters/")} == whole["files"], True)

        root = worlds.copy_world(empty, "lost")
        run(root, "dies", "commit", dead=True)
        for text in ("personality", "goals"):
            next((root / ".variant/staging").rglob(f"{text}.md")).unlink()
        check("e) two texts of the soul are lost", crash.run(root, "recover")[0].split(":")[0], "StagedMissing 2 new files are lost")
        check("e) the next sync writes them again", (run(root, "again")["unfinished"], run(root, "picture") == here, run(root, "stands")), (None, True, home))

        print("d) undo of the arrival")
        root = worlds.copy_world(mine, "undo-dies")
        check("d) an undo dies after its commit", (run(root, "dies_undo", dead=True), crash.run(root, "recover")[0]), (crash.DEAD, "finished"))
        check("d) finished at the boot", (run(root, "boots")[1], run(root, "picture") == here), ({name: ["retired", ""] for name in home}, True))
        taken = worlds.copy_world(mine, "taken")
        run(taken, "talk")
        gone = run(taken, "undo")
        check("d) retired, their release is gone", (gone["stands"], gone["blocked"], gone["released"], gone["calls"]),
              ({name: ["retired", ""] for name in home}, {name: "release undone" for name in ALL}, [], []))
        after = run(taken, "picture")
        check("d) nothing of them is deleted", {n: {k: v for k, v in after[n].items() if v != here[n][k]} for n in ALL}, {n: {} for n in ALL})
        run(taken, "lives")     # the ring is given away; a sync does not let anybody in
        check("d) a sync alone brings nobody back", {n: s[0] for n, s in run(taken, "stands").items()}, {n: "retired" for n in ALL})
        back = run(taken, "comes")
        check("d) released again", ({n: s[0] for n, s in back["stands"].items()}, back["chats"], back["calls"]), ({ONE: "", TWIN: "dormant", TWO: ""}, 4, []))
        check("d) and nothing came twice", run(taken, "picture")[ONE]["has"], [["bob", 1], ["coat", 1]])

        print("b) following")
        run(base, "change", ONE, json.dumps({"character_appearance": "tall"}), "models")
        there = run(base, "picture")
        racing, waiting = worlds.copy_world(mine, "racing"), worlds.copy_world(mine, "waiting")
        got = run(mine, "lives")
        check("b) taken over", (got["result"]["written"], got["result"]["open"], got["result"]["kept_files"], got["result"]["arrived"]), (True, 0, [], []))
        check("b) what runs here goes on", (got["mood"], got["journey"], got["order"]), ("glad", True, "o1"))
        now = run(mine, "picture")[ONE]
        check("b) the base's text and files", (now["profile"], now["files"], now["model"]), (there[ONE]["profile"], there[ONE]["files"], there[ONE]["model"]))
        check("b) both texts of the soul", now["soul"], {"personality": "loud", "presence": "mine", "goals": "run"})
        check("b) the ring does not come again", now["has"], [["bob", 1], ["coat", 1]])

        print("d) undo of the following")
        other = worlds.copy_world(mine, "other")
        old = here[ONE]
        run(mine, "undo")
        now = run(mine, "picture")[ONE]
        check("d) the old texts and files", (now["profile"], now["files"], now["model"]), (old["profile"], old["files"], old["model"]))
        check("d) what was done here stays", (now["soul"], now["has"], run(mine, "stands")[ONE]), ({"personality": "calm", "presence": "mine", "goals": "run"}, [["bob", 1], ["coat", 1]], ["", "R"]))
        run(other, "own_model")
        mine_now = run(other, "picture")[ONE]["files"]
        run(other, "undo")
        kept = run(other, "picture")[ONE]["files"]
        worn = next(p for p in old["files"] if p.startswith("model3d/") and p.endswith(".json")).removesuffix(".json")
        check("d) a model made here since stays, with its sidecar; the others go back", kept, {p: mine_now[p] if p.startswith(worn) else text for p, text in old["files"].items()})

        print("f) races")
        check("f) a thread that saves all the time", run(racing, "saves"), [True, True, "tall"])
        check("f) one that holds the profile and waits at the gate", run(waiting, "waits"), [True, ["wrote"], "tall"])
        check("f) withdrawn meanwhile", run(worlds.copy_world(empty, "withdrawn"), "withdrawn"), [[TWO], [TWO], 0, False])
        reason = "this world has a character of that name"
        check("f) the name is taken", run(worlds.copy_world(empty, "named"), "name_taken"), [[], [{"name": TWO, "reason": reason}], reason, {"Demo-Two": ["", ""]}])

        print("g) what is not here")
        less = worlds.copy_world(empty, "less")
        run(less, "without")
        full, missing, one = run(less, "deletes")
        check("g) no room on the disk", full, ["The disk has no room for this sync", ["failed"], False, []])
        check("g) named", missing, [{"name": ONE, "what": "item", "id": "ring"}, {"name": ONE, "what": "place", "id": "Q"}])
        check("g) left out", (one["has"], one["day"], [o[1:] for o in one["outfits"]], one["outfits"][0][0] != "s1"),
              ([["bob", 1], ["coat", 1]], [[1, [{"hour": 8, "location": ""}]]], [["Walk", '["coat"]']], True))

        print("c) a conflict and a block")
        third = worlds.copy_world(empty, "third")
        run(third, "comes"), run(third, "talk"), run(third, "own_text", "round")
        run(base, "change", ONE, json.dumps({"character_appearance": "wide"}))
        run(base, "change", TWO, json.dumps({"age": 16}))
        blocked = [{"name": TWO, "reason": "under 18"}]
        check("c) in one sync", {k: v for k, v in run(third, "again").items() if k in ("written", "blocked", "open")}, {"written": True, "blocked": blocked, "open": 1})
        check("c) retired, not in the world, not playable", run(third, "of_two"), {"status": ["retired", ""], "roster": False, "act": True, "retired": "under 18", "said": "under 18", "chats": 1})
        check("c) the own text stays", run(third, "picture")[ONE]["profile"]["character_appearance"], "round")
        check("c) once", {k: v for k, v in run(third, "again").items() if k in ("written", "blocked")}, {"written": False, "blocked": blocked})
        run(base, "change", TWO, json.dumps({"age": 20}))
        check("c) 20 again", (run(third, "again")["written"], run(third, "of_two")),
              (True, {"status": ["", "R"], "roster": True, "act": False, "retired": "", "said": "", "chats": 1}))

        print("h) an export that lies")
        run(base, "lie", "once")
        wrong = worlds.copy_world(empty, "wrong")
        came = run(wrong, "comes", ONE)
        got = json.loads(column(wrong, f"SELECT profile_json FROM characters WHERE name='{ONE}'")[0][0])
        check("h) nothing gets past the units", (came["stands"][ONE], got["age"], got.get("linked_to") or "", got["character_appearance"]), (["", "R"], 30, "", "wide"))
        run(wrong, "releases", TWO)
        run(base, "lie", "young")
        check("h) 17 is 17", (run(wrong, "again")["blocked"], TWO in run(wrong, "stands")), ([{"name": TWO, "reason": "under 18"}], False))

        run(base, "change", ONE, json.dumps({"age": 16}))
        check("c) a leader of 16, and its body", ({b["name"]: b["reason"] for b in run(third, "again")["blocked"]}, {n: s[0] for n, s in run(third, "stands").items()}),
              ({ONE: "under 18", TWIN: "under 18"}, {ONE: "retired", TWIN: "retired", TWO: ""}))
        run(base, "change", ONE, json.dumps({"age": 30}))
        check("c) and back", (run(third, "again")["blocked"], {n: s[0] for n, s in run(third, "stands").items()}), ([], {ONE: "", TWIN: "dormant", TWO: ""}))

        print("c) and then")
        run(base, "leaves", TWO)
        reason = run(third, "again")["blocked"][0]["reason"]
        check("c) deleted in the base", run(third, "of_two"), {"status": ["retired", ""], "roster": False, "act": True, "retired": reason, "said": reason, "chats": 1})
    print(f"\n{len(FAILURES)} failures" if FAILURES else "\nall ok")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root = Path(sys.argv[2])
        from app.core import paths
        paths.init(world_root)
        gate.open_world(world_root) if sys.argv[3] == "of_two" else worlds.open_world(world_root)
        answer = ROLES[sys.argv[3]](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
