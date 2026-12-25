#!/usr/bin/env python3
"""Smoke: which characters of the base a variant takes, and what a sync would do with them (app/core/variant_release.py, variant_plan.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_release.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md, stage 4.

PURE. The export: demo-one (30), demo-twin (another body of it, no age of its own), demo-two (20). The coat hangs on one and two (a ring), the scarf on
two; rule r1 names one, rule r2 and quest q1 both; the frame shows a picture of each. Expected, by the rules of the stage:
a) units of demo-one: "" / age / template / language / #look (height, face_appearance, profile_image, and its file) / #links (an empty leader) /
   body_slots.hands and .feet, each whole / soul.personality. 9 units.
b) nobody released: no unit of a character; coat, scarf, r1, r2 and q1 wait; the frame comes without pictures.
c) one released: its 9 units are new; coat and r1 come, scarf, r2 and q1 wait; the frame has the picture of one. Both: nothing waits, both pictures.
   Files: images/me.png is in #look, model3d/ and the shown picture are carried, skills/ is neither.
d) three-way per field: text here and there -> conflict on that text alone; height there and face here -> one conflict, #look; hands there and feet
   here -> hands are taken, feet are own. "Keep the variant" and "take the base" work on #look and #links like on any group.
e) age: there 20 -> 25 and here 22: 25 is set, no conflict. Here 22 and there still 20: 20 is set. A body without one: nothing. One that had 22 of its own there and is linked there
   again loses that here only when it is linked here as well: unlinked here it would be left without any age.
f) age 17, "refused" and deleted: blocked with the reason; nothing of the character set, dropped or forgotten; what differs here stays own; the coat
   stays. Only its picture leaves the frame (1 unit), as in b); in the export without it nobody says whose picture that is. Vouched again: no block,
   and what the base changed meanwhile comes. Taken back (not in the released set): no block in the plan, and nothing of it goes either.
g) An export that calls a 17-year-old accepted is not believed. A body: its leader not released -> "its leader is not released"; leader gone -> unreadable.
h) Deleted here: hidden, and stays hidden when the base changes it.
i) carry(): new stem -> added; as it came -> replaced, all of the stem; changed or swept here -> left alone; an own file under the same stem -> left
   alone; not in the base any more -> stays, still known; equal by now -> only known; half copied -> the rest.

WORLD. A real base (demo-one 30 with a key, its body demo-twin, demo-two 20, demo-far 40, demo-young 17) and a real variant with an own "Demo-Two". What a
sync does with who is released: smoke_variant_characters.py. Expected:
j) every NotReleasable; none of them writes a row.
k) tick: "unchanged" without reading; released -> it compares, the ring comes and its owner, nobody else; then "unchanged" again without reading.
   Released and taken back between two ticks -> the row is gone, nothing is read. After a restart one comparison because somebody has not arrived.
l) demo-one of 30 has arrived: 31 is refused by the profile save, the routes (422, in German) and World Dev, any import under its name too, and nothing is written; the same
   age with another height is stored. A character that is not from the base may become 31.
m) taken back / excluded / blocked by the base: retired at once with its body, the reason is said (route 409); a profile save, a status write, a boot
   and a body of its own leave it retired, and so does unlinking the body the base links to it. Released again, or vouched for again: demo-one is back in the world, its body dormant.
   A body unlinked here (then in the world like its leader) is the base's body all the same: retired and back with it. It can be linked to that leader
   again and to nobody else, and its leader to nobody.
n) own: refused while the base has it; once deleted there it is back, B has nothing of it any more, 31 is stored, 17 is refused, and it cannot be released.
o) demo-far arrived and was deleted here: nobody creates or imports another one of that name (route, in other letters too, import, World Dev, NPC, a body,
   the bare profile save). Excluded, the name is free: the new one of 50 is this world's, may become 51, and the base's cannot be released beside it.
p) CONTINUE AS OWN ASKS FOR THE AGE. demo-old (20) and its body: 16 in the base, then both deleted there. No age, 17, "16-17", true and 20.5 are refused, each with a sentence, and
   nothing changes. 100001 and thirty nines are refused as too old, a number of 400 digits as none; with a profile that cannot be read ("{", "[]", nothing, a NaN in it) nothing is decided. With 25 it is active at R, and has 25. Its body goes on with it, without an age: one given for it is refused. A body unlinked here is asked for its own (21), and does not come back
   with the "own" of the leader it had, not even before a sync has seen that both are gone. A body kept as own while its leader follows has the age of that one; that leader excluded, both are
   retired, and the body cannot take the 20 along, neither by a save nor by leaving it: "no age" until an admin enters 30. The same for a body that was made here.
u) UNLINKED WHILE ACTIVE. Leader and body come with 20, the base says 22, a sync, its undo: 20 again. The body is unlinked: it stays active, with 20.
v) TAKEN OFF ITS LEADER THERE. The release of the leader is taken back; the base makes the body, unlinked here, one of its own with 20; it is released, and a sync comes that changes only what is known of it: active, no reason
   against it. That sync (which gave somebody else an age) undone, its leader in the base is not released again: retired, and the reason says so.
   A body linked here again (that is a value of this world, so the base's change is a conflict) and taken off its leader there, with 22: it can be unlinked here, and is active with 22.
   A leader taken back, and a sync: its body is retired too, and noted. The leader released again: both are back at once.
x) ONE OF EACH FAMILY STANDS IN THE WORLD. A leader at R and its dormant body, neither with a home of its own. The base makes the body one of its own: both stand at R. Undone: one, the leader. The base links it
   again: one, undone: both. A user plays the body: linked, it is the body that stays, with its journey and its party, and the leader steps back; unlinked there both stand, undone the body does. The repair changes
   nothing about that, and when the body is retired by its age it puts the leader at R. Both are played: the leader stays, and both users play it. Nobody is played: after a swap, the unlinking and its undo the leader
   stands. The body stands for its leader and is excluded: the leader stands at R.
w) DELETED HERE BY WORLD DEV, and the run discarded: excluded, it comes back and stays retired. Released anew meanwhile, it does not come back: the next sync brings it like a new one.
q) DELETED THERE ENDS A RELEASE. demo-back (20, home R, a chat) comes, is deleted there, and another one of 45 has the name there later: the one here stays retired, "in the base
   again: release it again", nothing of it is written, it counts as one to decide about and can be released; it cannot go on as one of this world meanwhile. Released, it is active
   at once, and the next sync makes it 45; the chat is there. Released and never come: once the base deleted it the release is gone, and the one that has the name there later waits. No export is read a second time for that.
r) CONTINUED, AND PLACED. demo-stay and its body are continued as own: demo-stay stands at R at once, not after a restart. So does a body that was made here and stood in the world
   for its leader demo-pair.
s) DELETED HERE. demo-gone, refused at 16, is named by the sync and by blocked(); deleted here it is named by neither.
t) A LEADER DELETED HERE. demo-top and its body come, and both are deleted here: the body cannot be brought back before its leader. A second body, released before the leader was
   deleted: does not come, and the answer and the list say "its leader was deleted here", not "profile not readable"; the answer says that it is not here. Both come once the leader is back.
"""
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

ROOT = Path(os.environ.get("RELEASE_ROOT") or Path(__file__).resolve().parents[1])
sys.path[:0] = [str(ROOT), str(Path(__file__).resolve().parent)]
import smoke_variant_gate as gate  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402

check, FAILURES = worlds.check, worlds.FAILURES
ONE, TWIN, TWO, FAR, YOUNG, ZOE = "demo-one", "demo-twin", "demo-two", "demo-far", "demo-young", "demo-zoë"
A = "a" * 32


# --- pure --------------------------------------------------------------------------------------------------------------

def info(text):
    return {"size": len(text), "sha256": hashlib.sha256(text.encode()).hexdigest()}


def person(name, age=30, leader="", refusal="", soul=None, **profile):
    if refusal:
        return {"name": name, "refusal": refusal}
    return {"name": name, "refusal": "", "template": "human-default", "linked_to": leader, "secrets": 0, "soul": soul or {}, "once": {},
            "profile": {**({} if age is None else {"age": age}), **profile}}


def one(**change):
    return person(**{**dict(name=ONE, soul={"personality": "calm"}, language="en", height=170, face_appearance="round", profile_image="me.png",
                            body_slots={"hands": {"prompt": "small"}, "feet": {"prompt": "wide"}}), **change})


def export(tmp, *people, **more):
    """A manifest by hand and its blobs."""
    def picture(name):
        return {"picture": {"image_url": f"/characters/{name}/images/1.png"}}
    sidecar = json.dumps({"name": "Frame", "model_variants": [{"stem": "model", "uid": A, "active": True, "slot_values": {"a": picture(ONE), "b": picture(TWO)}}]})
    (tmp / info(sidecar)["sha256"]).write_text(sidecar)
    names = {p["name"] for p in people}
    held = lambda **of: {k: [n for n in v if n in names] for k, v in of.items() if names & set(v)}  # noqa: E731
    return {"tables": {"rules": [{"id": i, "meta": json.dumps({"text": i})} for i in ("r1", "r2")],
                       "items": [{"id": i, "name": i} for i in ("coat", "scarf")], "quest_templates": [{"id": "q1", "title": "Find them"}]},
            "config": {}, "world_setup": {}, "walk_bounds": None, "settings": {}, "files": {"props/frame/sidecar.json": info(sidecar)},
            "held_items": held(coat=[ONE, TWO], scarf=[TWO]), "held_rules": held(r1=[ONE], r2=[ONE, TWO]), "held_quests": held(q1=[ONE, TWO]),
            "held_props": held(frame=[ONE, TWO]), "characters": list(people), "character_files": more.get("files", {})}


def pure(tmp):
    from app.core import variant_decide as vd
    from app.core import variant_plan as vp
    from app.core import variant_units as vu
    files = {ONE: {"look": {"images/me.png": info("me")}, "models": {"model3d/x.glb": info("mesh")}, "shown": {"images/1.png": info("one")},
                   "once": {"skills/s.json": info("s")}}}
    twin, two = person(TWIN, age=None, leader=ONE, height=180), person(TWO, age=20)

    def wanted(released, *people, **more):
        return vp.wanted(export(tmp, *(people or (one(), twin, two)), **more), tmp, set(released))

    def of(units, name=ONE):
        return {u[2]: v for u, v in units.items() if u[:2] == ("character", name)}

    def pictures(got):
        return sorted(v for u, v in got.units.items() if "slot_values" in u[2])

    def plan_of(base, new, variant=None, **change):
        """``change``: field -> value here, None = not there."""
        here = copy.deepcopy(dict(base.units if variant is None else variant))
        for field, value in change.items():
            unit = ("character", ONE, field.replace("__", ".").replace("GROUP", "#"))
            here.pop(unit, None) if value is None else here.update({unit: value})
        plan = vp.make_plan(base.units, new, here, set())
        after = vp.make_plan({u: v for u, v in {**base.units, **plan.base}.items() if v is not None}, new, plan.target(here), set())
        check("  (settled)", (after.set, after.drop, after.base, [c[:3] for c in after.conflicts]), ({}, set(), {}, [c[:3] for c in plan.conflicts]))
        return plan

    def says(label, plan, **want):
        got = {"set": {u[2]: v for u, v in plan.set.items()}, "drop": plan.drop, "own": [u[2] for u in plan.own], "hidden": plan.hidden,
               "conflicts": [c.field for c in plan.conflicts], "blocked": plan.blocked, "added": plan.added}
        check(label, {k: v for k, v in got.items() if v}, want)

    print("a) the units of a character")
    look = {"height": 170, "face_appearance": "round", "profile_image": "me.png", "#files": {"images/me.png": info("me")}}
    alone = wanted({ONE}, files=files)
    check("a) nine, by hand", of(alone.units), {
        "": True, "age": 30, "template": "human-default", "language": "en", "#look": look, "#links": {"linked_to": ""},
        "body_slots.hands": {"prompt": "small"}, "body_slots.feet": {"prompt": "wide"}, "soul.personality": "calm"})
    check("a) the same, taken apart from a profile", vu.split_character(ONE, {**one()["profile"], "template": "human-default", "linked_to": ""},
                                                                        {"personality": "calm"}, files[ONE]["look"]), {u: v for u, v in alone.units.items() if u[0] == "character"})
    check("a) an empty leader says nothing", vu.same(("character", ONE, "#links"), {"linked_to": ""}, None))

    print("b) nobody is released")
    waiting = wanted(())
    check("b) who comes", {u[1] for u in waiting.units if u[0] == "character"}, set())
    check("b) what waits", waiting.held, {("item", "coat"), ("item", "scarf"), ("rule", "r1"), ("rule", "r2"), ("quest", "q1")})
    check("b) pictures, carried, blocked", (pictures(waiting), waiting.carried, waiting.blocked), ([], {}, ()))
    check("b) an export of before says no word about characters", vp.wanted({k: v for k, v in export(tmp).items() if not k.startswith("character")}, tmp).units != {})

    print("c) released")
    check("c) one: what still waits", alone.held, {("item", "scarf"), ("rule", "r2"), ("quest", "q1")})
    check("c) one: its picture", pictures(alone), [f"/characters/{ONE}/images/1.png"])
    check("c) one: carried", alone.carried, {ONE: {"model3d/x.glb": info("mesh"), "images/1.png": info("one")}})
    says("c) all of it is new", vp.make_plan(waiting.units, alone, waiting.units, set()), set={
        u[2]: v for u, v in alone.units.items() if u not in waiting.units})
    check("c) ... the character, the coat and the rule", {u[:2] for u in alone.units.keys() - waiting.units.keys() if u[0] != "prop_variant"},
          {("character", ONE), ("item", "coat"), ("rule", "r1")})
    both = wanted({ONE, TWO})
    check("c) both: nothing waits", (both.held, len(pictures(both))), (set(), 2))
    check("c) two alone: the ring as well", wanted({TWO}).held, {("rule", "r1"), ("rule", "r2"), ("quest", "q1")})

    print("d) field by field")
    changed = lambda **c: wanted({ONE}, one(**c), twin, two)  # noqa: E731
    base = wanted({ONE})
    says("d) nothing new", plan_of(base, base))
    says("d) a new text there", plan_of(base, changed(soul={"personality": "loud"})), set={"soul.personality": "loud"})
    says("d) a text here", plan_of(base, base, soul__personality="mine"), own=["soul.personality"])
    says("d) both", plan_of(base, changed(soul={"personality": "loud"}), soul__personality="mine"), conflicts=["soul.personality"])
    face = {**of(base.units)["#look"], "face_appearance": "long"}
    says("d) height there, face here: one decision", plan_of(base, changed(height=180), GROUPlook=face), conflicts=["#look"])
    slots = {"hands": {"prompt": "big"}, "feet": {"prompt": "wide"}}
    says("d) hands there, feet here: two", plan_of(base, changed(body_slots=slots), body_slots__feet={"prompt": "bare"}),
         set={"body_slots.hands": {"prompt": "big"}}, own=["body_slots.feet"])

    def decided(new, field, value, take, change="conflict"):
        here = {**base.units, ("character", ONE, field): value}
        world = vp.World(here, vu.Joined(), {}, set())
        plan, states = vp.make_plan(base.units, new, here, set()), vd.States(base.units, new, here)
        units = vd.about(plan, change, ("character", ONE), field)
        got = vd.decide(base.units, new, world, [vd.Decision(change, "character", ONE, take, vd.mark(units, states), field)])
        return got.plan.set, {u[2]: v for u, v in got.plan.base.items()}, got.plan.conflicts, got.open, got.plan.blocked
    taller = changed(height=180)
    new_look = of(taller.units)["#look"]
    check("d) keep the variant's look", decided(taller, "#look", face, "variant"), ({}, {"#look": new_look}, [], [], []))
    check("d) take the base's look", decided(taller, "#look", face, "base"), ({("character", ONE, "#look"): new_look}, {"#look": new_look}, [], [], []))
    check("d) take the base's own links back", decided(base, "#links", {"linked_to": TWO}, "base", "own")[0], {("character", ONE, "#links"): {"linked_to": ""}})

    print("e) the age")
    aged = lambda age: wanted({ONE}, one(age=age), twin, two)  # noqa: E731
    says("e) 20 -> 25 over 22 here", plan_of(aged(20), aged(25), age=22), set={"age": 25})
    says("e) 22 here, 20 there as before", plan_of(aged(20), aged(20), age=22), set={"age": 20})
    says("e) gone here", plan_of(aged(20), aged(20), age=None), set={"age": 20})
    says("e) 25 here already", plan_of(aged(20), aged(25), age=25))
    check("e) ... and B follows", vp.make_plan(aged(20).units, aged(25), aged(25).units, set()).base, {("character", ONE, "age"): 25})
    pair = wanted({ONE, TWIN})
    check("e) a body has none", vp.make_plan(pair.units, pair, {**pair.units, ("character", TWIN, "age"): 44}, set()).set, {})

    link, years = ("character", TWIN, "#links"), ("character", TWIN, "age")
    aged_there = {**pair.units, years: 22}
    check("e) linked there again, on its own here: it keeps its age", vp.make_plan(aged_there, pair, {**aged_there, link: {"linked_to": ""}}, set()).drop, set())
    check("e) ... linked here too: it needs none", vp.make_plan(aged_there, pair, aged_there, set()).drop, {years})

    print("f) nobody vouches for it")
    in_frame = {u for u in base.units.keys() - waiting.units.keys() if u[0] == "prop_variant"}
    check("f) (its picture in the frame)", len(in_frame), 1)
    mine = {**base.units, ("character", ONE, "soul.personality"): "mine"}
    for label, people, reason in (("17", (one(age=17), twin, two), "under 18"), ("refused", (person(ONE, refusal="no age"), two), "no age"), ("deleted", (two,), "deleted in the base")):
        new = wanted({ONE}, *people)
        got = plan_of(base, new, mine)
        says(f"f) {label}", got, blocked=[(ONE, reason)], own=["soul.personality"], **({} if label == "deleted" else {"drop": in_frame}))
        check(f"f) {label}: B stays, nobody comes", ({u for u in got.base if u[0] == "character"}, of(new.units), new.carried), (set(), {}, {}))
        world = vp.World(mine, vu.Joined(), {}, set())
        check(f"f) {label}: the plan of a sync says so too", vd.decide(base.units, new, world, []).plan.blocked, [(ONE, reason)])
    again = plan_of(base, changed(language="de"), mine)
    says("f) vouched for again", again, set={"language": "de"}, own=["soul.personality"])
    says("f) taken back: not a word, and nothing of it goes", plan_of(base, waiting, mine), own=["soul.personality"], drop=in_frame)

    print("g) an export is not believed")
    check("g) 17 and called accepted", vp.blocks(export(tmp, one(age=17), twin, two), {ONE, TWIN}), [(ONE, "under 18"), (TWIN, "under 18")])
    check("g) the body alone", vp.blocks(export(tmp, one(), twin), {TWIN}), [(TWIN, "its leader is not released")])
    check("g) the body with its leader", vp.blocks(export(tmp, one(), twin), {TWIN, ONE}), [])
    check("g) a body without a leader", vp.blocks(export(tmp, twin), {TWIN}), [(TWIN, "profile not readable")])
    check("g) a body that says 16", vp.blocks(export(tmp, one(), person(TWIN, age=16, leader=ONE)), {TWIN, ONE}), [(TWIN, "under 18")])

    print("h) deleted here")
    without = {u: v for u, v in base.units.items() if u[0] != "character"}
    says("h) hidden", plan_of(base, base, without), hidden=[("character", ONE)])
    says("h) stays hidden", plan_of(base, changed(language="de"), without), hidden=[("character", ONE)])

    print("i) the files that are carried")
    f = lambda **k: {name.replace("__", ".").replace("_IN_", "/"): info(text) for name, text in k.items()}  # noqa: E731

    def carried(base, new, here):
        got = vp.carry(base, new, here)
        return got.add, got.replace, got.base
    old, new = f(m_IN_x__glb="1", m_IN_x__json="1"), f(m_IN_x__glb="2", m_IN_x__json="2", m_IN_x__low__glb="2")
    check("i) new", carried({}, old, {}), (["m/x.glb", "m/x.json"], [], old))
    check("i) as it came", carried(old, new, old), (["m/x.low.glb"], ["m/x.glb", "m/x.json"], new))
    check("i) one of the two changed here", carried(old, new, {**old, **f(m_IN_x__json="own")}), ([], [], old))
    check("i) one swept here", carried(old, new, f(m_IN_x__glb="1")), ([], [], old))
    check("i) an own tier beside it", carried(old, new, {**old, **f(m_IN_x__low__glb="own")}), ([], [], old))
    check("i) an own file of that name", carried({}, old, f(m_IN_x__glb="own")), ([], [], {}))
    check("i) the same name in another folder", carried({}, old, f(n_IN_x__glb="own"))[0], ["m/x.glb", "m/x.json"])
    check("i) gone there", carried(old, {}, old), ([], [], old))
    check("i) nothing new there, changed here", carried(old, old, f(m_IN_x__glb="own")), ([], [], old))
    check("i) equal by now", carried(old, new, new), ([], [], new))
    check("i) half of it is there", carried(old, new, {**old, **f(m_IN_x__glb="2")}), (["m/x.low.glb"], ["m/x.json"], new))


# --- inside a world: every function here runs in a process of its own --------------------------------------------------

def people(root):
    """The base."""
    from app.models import inventory
    worlds.make_base(root)
    gate.make(ONE, 30, "human-default"), gate.make(TWIN, None, "human-default", linked_to=ONE)
    gate.make(TWO, 20, "human-default"), gate.make(FAR, 40, "human-default"), gate.make(YOUNG, 17, "human-default")
    gate.make(ZOE, 33, "human-default")
    ring = inventory.add_item("Ring", item_id="ring")["id"]
    inventory.add_to_inventory(ONE, ring, 1)
    return worlds.write_export(root)


def leaves(root, *names):
    from app.core.db import transaction
    with transaction() as conn:
        for name in names:
            conn.execute("DELETE FROM characters WHERE name=?", (name,))
            conn.execute("DELETE FROM inventory_items WHERE character_name=?", (name,))
    return worlds.write_export(root)


def joins(root, name, age, leader=""):
    """Somebody whose home is R, another body when there is a leader."""
    from app.core.db import transaction
    assert gate.make(name, int(age) if age else None, "human-default", **({"linked_to": leader} if leader else {}))
    with transaction() as conn:
        conn.execute("UPDATE characters SET config_json=? WHERE name=?", (json.dumps({"home_location": "R"}), name))
    return worlds.write_export(root)


def aged(root, name, age):
    gate.underneath(name, {"age": int(age)})
    return worlds.write_export(root)


def unlinks(root, name, age):
    """The body goes on alone there, with an age of its own."""
    gate.underneath(name, {"linked_to": "", "age": int(age)})
    return worlds.write_export(root)


def links(root, name, leader):
    """That one becomes another body of the leader there."""
    gate.underneath(name, {"linked_to": leader, "age": None})
    return worlds.write_export(root)


def arrives(name):
    """The sync brings a released character."""
    from app.core import variant_sync
    variant_sync.sync()
    assert gate.row(name) is not None


def refused(action, *args):
    from app.core.variant_release import NotReleasable
    try:
        action(*args)
    except NotReleasable as e:
        return str(e)
    return ""


def error(action, *args, **kwargs):
    try:
        action(*args, **kwargs)
    except Exception as e:  # noqa: BLE001
        return str(e)
    return ""


def world(root, base):
    from app.core import build_export, variant_gate, variant_page, variant_release as release, variant_sync
    from app.core.world_dev import characters as world_dev_characters, registry as world_dev_registry
    from app.core.i18n import t
    from app.core.db import get_connection, transaction
    from app.models import character, inventory
    base, calls, read = Path(base), worlds.no_jobs(), []
    current = build_export.read_current

    def noted(folder):
        read.append(folder)
        return current(folder)
    build_export.read_current = noted

    def rows():
        return [tuple(r) for r in get_connection().execute("SELECT name, state, blocked, arrived FROM variant_characters ORDER BY name").fetchall()]

    def tick():
        read.clear()
        return variant_sync.tick(), len(read)

    def said(name):
        return next({k: v for k, v in row.items() if k not in ("name", "why_not")} for row in release.listed() if row["name"] == name)

    def family():
        return gate.status(ONE), gate.status(TWIN)
    gate.make("Demo-Two", 50, "human-default")
    decomposed = unicodedata.normalize("NFD", ZOE)        # how an old world may have stored it
    with transaction() as conn:
        conn.execute("INSERT INTO characters (name, profile_json, created_at, updated_at) VALUES (?, ?, '', '')", (decomposed, json.dumps({"age": 50})))

    print("j) who cannot be released")
    listed = {row.pop("name"): row for row in release.listed()}
    blank = {"state": "waiting", "refusal": "", "blocked": "", "linked_to": "", "body_of": "", "secrets": 0, "can_release": False, "missing": [], "here": False, "came": False, "in_base": True}
    texts = {name: str(row.pop("why_not") or "") for name, row in listed.items()}
    check("j) the list", listed, {ONE: {**blank, "can_release": True}, TWIN: {**blank, "linked_to": ONE}, TWO: blank, FAR: {**blank, "can_release": True},
                                  YOUNG: {**blank, "refusal": "under 18"}, ZOE: blank})
    release.exclude(FAR)
    expected = {YOUNG: f"{YOUNG} cannot be released: under 18.", TWIN: f"{TWIN} is another body of {ONE}. Release {ONE} first.",
                TWO: "This world has a character of its own called Demo-Two.", FAR: f"{FAR} is excluded. Take that back first.",
                ZOE: f"This world has a character of its own called {decomposed}.", "demo-nobody": "demo-nobody is not in the build export of the base."}
    check("j) each with its reason", {name: refused(release.release, name) for name in expected}, expected)
    check("j) the list says the same", {name: text for name, text in texts.items() if name in (YOUNG, TWIN, TWO)}, {name: expected[name] for name in (YOUNG, TWIN, TWO)})
    try:
        release.release(YOUNG)
    except release.NotReleasable as e:
        check("j) in German, with the reason", e.said("de"), f"{YOUNG} kann nicht freigegeben werden: unter 18.")
    release.include(FAR)
    export, away = base / "build_export", base / "away"
    export.rename(away)
    check("j) no export", refused(release.release, ONE), f"The base has no build export at {base}.")
    check("j) ... the list still answers", (release.listed(), rows()), ([], []))
    away.rename(export)
    path = max(export.glob("exports/*/manifest.json"))
    text = path.read_text()
    path.write_text(json.dumps({**json.loads(text), "format": 2}))
    older = "The build export of the base was written by an older version of the program. Write a new one there."
    check("j) an export of format 2", (refused(release.release, ONE), error(variant_sync.read_export, base), str(variant_page.overview()["problem"])), (older,) * 3)
    for label, entry in (("no name", {"refusal": ""}), ("no refusal", {"name": "demo-bare"}), ("a name with a slash", {"name": "demo/bare", "refusal": "no age"}),
                         ("no profile", {"name": "demo-bare", "refusal": ""})):
        path.write_text(json.dumps({**json.loads(text), "characters": [*json.loads(text)["characters"], entry]}))
        check(f"j) an entry with {label}", (error(release.release, FAR).split(": ")[0], error(release.listed), error(variant_sync.read_export, base).split(": ")[0]),
              ("The build export of the base cannot be read", "", "The build export of the base cannot be read"))
    path.write_text(text)
    with transaction() as conn:
        conn.execute("DELETE FROM characters WHERE name=?", (decomposed,))
    for action, name, why in ((release.withdraw, ONE, f"{ONE} is not released."), (release.include, ONE, f"{ONE} is not excluded."),
                              (release.exclude, "demo-nobody", "demo-nobody is not in the build export of the base."),
                              (release.continue_as_own, ONE, f"{ONE} did not come from the base.")):
        check(f"j) {action.__name__}", refused(action, name), why)
    check("j) no row was written", rows(), [])

    print("k) the tick")
    check("k) nothing new", (tick(), inventory.get_item("ring") is None), (("unchanged", 0), True))
    release.release(ONE)
    release.release(ONE)
    check("k) released", (rows(), said(ONE)["state"], said(ONE)["can_release"]), ([(ONE, "released", "", 0)], "released", False))
    check("k) the ring comes, and the one who has it", (tick(), inventory.get_item("ring") is not None, gate.status(ONE), gate.row(TWIN), rows()),
          (("synced", 1), True, "", None, [(ONE, "released", "", 1)]))
    check("k) of the characters only this one is noted", [n for n, in get_connection().execute("SELECT DISTINCT object_id FROM variant_base WHERE kind='character'").fetchall()], [ONE])
    check("k) once", tick(), ("unchanged", 0))
    release.release(FAR), release.withdraw(FAR)
    check("k) taken back before it came", (rows(), tick()), ([(ONE, "released", "", 1)], ("unchanged", 0)))
    release.release(TWIN)
    variant_sync._seen = (None, 0, frozenset())
    check("k) after a restart: somebody has not come", (tick(), tick()), (("synced", 1), ("unchanged", 0)))
    variant_sync._seen = (None, 0, frozenset())
    check("k) ... and now they have", (tick(), said(ONE)["state"], family()), (("unchanged", 0), "arrived", ("", "dormant")))

    print("l) the age is the base's")
    http = gate.client()
    admin = http["admin"][0]

    def post(path, body):
        got = admin.post(path, json=body, headers={"Accept-Language": "de"})
        return got.status_code, got.json().get("detail")
    taken = f"{ONE} ist hier ein Charakter der Basis. Bitte zuerst ausschließen, dann ist der Name frei für einen Charakter dieser Welt."
    german = f"Das Alter von {ONE} folgt der Basis und kann in dieser Welt nicht geändert werden."
    older = {**character.get_character_profile(ONE), "age": 31}
    check("l) profile save", character.save_character_profile(ONE, older), False)
    check("l) route", post(f"/characters/{ONE}/profile", {"fields": {"age": 31}}), (422, german))
    check("l) 17 has its own reason", post(f"/characters/{ONE}/profile", {"fields": {"age": 17}})[1].endswith("(unter 18)."))
    step = world_dev_registry._Step(None, "update_character", {})
    try:
        world_dev_characters._update_character(step, {"name": ONE, "patch": {"age": 31}})
        check("l) World Dev", False)
    except world_dev_registry.ToolRefusal as e:
        check("l) World Dev", str(e), f"The age of {ONE} follows the base and cannot be changed in this world.")
    packed = gate.pack(ONE, ONE, profile={"age": 31})
    got = admin.post("/characters/import?overwrite=true", files={"file": ("x.zip", packed, "application/zip")}, headers={"Accept-Language": "de"})
    check("l) import: another one", (got.status_code, got.json().get("detail")), (422, taken))
    check("l) nothing was written", character.get_character_profile(ONE)["age"], 30)
    check("l) the same age, another height", (post(f"/characters/{ONE}/profile", {"fields": {"height": 171, "age": 30}})[0], character.get_character_profile(ONE)["height"]), (200, 171))
    check("l) one of this world", (character.save_character_profile("Demo-Two", {**character.get_character_profile("Demo-Two"), "age": 31})), True)

    print("m) nobody vouches for it any more")
    from app.core.linked_characters import link, swap_presence, unlink
    only = f"{TWIN} comes from the base and can only be linked to the leader it has there."
    check("m) unlinked here", (unlink(TWIN)["ok"], family()), (True, ("", "")))
    check("m) not linked to another one", (link(TWIN, "Demo-Two"), character.save_character_profile(TWIN, {**character.get_character_profile(TWIN), "linked_to": "Demo-Two"})),
          ({"ok": False, "error": only}, False))
    check("m) nor its leader to anybody", link(ONE, "Demo-Two")["error"], only.replace(TWIN, ONE))
    release.withdraw(ONE)
    check("m) taken back: the unlinked body as well, at once", family(), ("retired", "retired"))
    for name in (ONE, TWIN):
        with transaction() as conn:
            conn.execute("UPDATE characters SET status='' WHERE name=?", (name,))
        character.save_character_profile(name, character.get_character_profile(name))
    check("m) a profile save asks for the block", family(), ("retired", "retired"))
    release.release(ONE)
    check("m) both are back", family(), ("", ""))
    gate.underneath(TWIN, {"linked_to": f" {ONE} "})
    check("m) a leader with blanks around it", release._leaders(TWIN), {ONE})
    gate.underneath(TWIN, {"linked_to": ""})
    check("m) linked to the leader it has in the base", (link(TWIN, ONE), family()), ({"ok": True, "error": ""}, ("", "dormant")))

    def stays_retired(label, reason):
        check(f"m) {label}: both retired", (family(), variant_gate.inactive_reason(ONE), variant_gate.inactive_reason(TWIN)), (("retired", "retired"), reason, reason))
        check(f"m) {label}: listed", {r["name"]: r["reason"] for r in variant_gate.retired()}, {ONE: reason, TWIN: reason})
        saved = character.save_character_profile(ONE, {**character.get_character_profile(ONE), "height": 172})
        character.set_character_status(ONE, "")
        character.save_character_profile(TWIN, character.get_character_profile(TWIN))
        check(f"m) {label}: after a save, a status and a boot", (saved, variant_gate.settle_all(), family()), (True, {}, ("retired", "retired")))
    release.withdraw(ONE)
    stays_retired("taken back", "its release was taken back")
    check("m) said to who asks", post(f"/characters/{ONE}/act", {"text": "waves"}), (409, f"{ONE} ist in dieser Welt stillgelegt: die Freigabe wurde zurückgenommen."))
    check("m) the list", (said(ONE)["state"], said(ONE)["blocked"], said(ONE)["can_release"], said(TWIN)["blocked"]),
          ("arrived", "its release was taken back", True, "its leader is not released"))
    gate.make("demo-shade", None, "human-default", linked_to=ONE)
    check("m) a body made here answers for it too", gate.status("demo-shade"), "retired")
    with transaction() as conn:
        conn.execute("DELETE FROM characters WHERE name='demo-shade'")
    gate.underneath(ONE, {})        # clears the map of the families
    check("m) unlinked it is still the base's body of that one", (unlink(TWIN)["ok"], character.get_character_profile(TWIN).get("linked_to"), gate.status(TWIN)), (True, None, "retired"))
    gate.underneath(TWIN, {"linked_to": ONE, "age": None})
    release.release(ONE)
    check("m) released again", family(), ("", "dormant"))
    release.exclude(ONE)
    stays_retired("excluded", "it is excluded")
    check("m) an excluded one is not released", refused(release.release, ONE), f"{ONE} is excluded. Take that back first.")
    release.include(ONE)
    check("m) not excluded any more: still retired", (family(), rows()[0]), (("retired", "retired"), (ONE, "released", "its release was taken back", 1)))
    release.release(ONE)

    def base_says(*blocked):
        """Whose row says something else afterwards."""
        before = {row[0]: row[2] for row in rows()}
        with transaction() as conn:
            release.note_blocks(conn, blocked, {ONE, TWIN})
            changes = [c for name in (ONE, TWIN) for c in variant_gate.settle_on(conn, name)]
        variant_gate.finish(changes)
        return [row[0] for row in rows() if row[2] != before[row[0]]]
    check("m) the base refuses it", base_says((ONE, "under 18")), [ONE])
    stays_retired("refused there", "under 18")
    check("m) the same again changes nothing", base_says((ONE, "under 18")), [])
    check("m) it vouches again", (base_says(), family()), ([ONE], ("", "dormant")))
    release.withdraw(ONE)
    check("m) what an admin took back is not ended by a sync", (base_says(), family()), ([], ("retired", "retired")))
    release.release(ONE)

    print("n) one of this world")
    check("n) the base has it", refused(release.continue_as_own, ONE), f"{ONE} is still in the base. Only a character that was deleted there can go on as one of this world.")
    run(base, "leaves", ONE, TWIN)
    check("n) the list knows before the sync", (said(ONE)["state"], said(ONE)["blocked"], family()), ("arrived", "deleted in the base", ("", "dormant")))
    with transaction() as conn:
        release.note_blocks(conn, ((ONE, "deleted in the base"), (TWIN, "deleted in the base")), set())
        changes = [c for name in (ONE, TWIN) for c in variant_gate.settle_on(conn, name)]
    variant_gate.finish(changes)
    check("n) retired", family(), ("retired", "retired"))
    release.continue_as_own(ONE, 30)
    check("n) back, and the body not yet", (family(), rows()[0]), (("", "retired"), (ONE, "own", "", 1)))
    check("n) B has only the body", {r[0] for r in get_connection().execute("SELECT object_id FROM variant_base WHERE kind='character'").fetchall()}, {TWIN})
    check("n) 31 is stored, 17 is not", [character.save_character_profile(ONE, {**character.get_character_profile(ONE), "age": age}) for age in (31, 17)], [True, False])
    check("n) it cannot be released", refused(release.release, ONE), f"{ONE} belongs to this world and does not follow the base any more.")
    check("n) nor be excluded", refused(release.exclude, ONE), f"{ONE} belongs to this world and does not follow the base any more.")
    release.continue_as_own(TWIN)
    check("n) the body follows", family(), ("", "dormant"))

    print("o) a name of the base")
    from app.core import npc_ops, world_dev_apply
    from app.core.linked_characters import create_linked
    release.release(FAR), arrives(FAR)
    packed = gate.pack("Demo-Two", FAR, profile={"age": 50})
    good = character.get_character_profile(FAR)
    for label, row in (("empty", "{}"), ("damaged", "{zz")):
        gate.underneath(FAR, row)
        check(f"o) {label} row: the age still follows", (variant_gate.refuses(FAR, {**good, "age": 50}), character.save_character_profile(FAR, {**good, "age": 50})),
              (getattr(variant_gate, "AGE_FOLLOWS"), False))
    gate.underneath(FAR, json.dumps(good))
    assert character.delete_character(FAR)
    text = f"{FAR} is a character of the base here. Exclude it first, then the name is free for one of this world."
    german = taken.replace(ONE, FAR)

    def upload():
        got = admin.post("/characters/import?overwrite=true", files={"file": ("x.zip", packed, "application/zip")}, headers={"Accept-Language": "de"})
        return got.status_code, got.json().get("detail")

    def gone():
        """Every way below has to leave nothing; what one of them made anyway does not disturb the next."""
        left = gate.status(FAR), (root / "characters" / FAR).exists()
        if left[0] is not None:
            character.delete_character(FAR)
        return left
    person_of = {"character_name": FAR, "age": 50, "template": "human-default"}
    nobody = (None, False)
    check("o) create", (post("/characters/create", {"character_name": FAR, "template": "human-default"}), gone()), ((422, german), nobody))
    check("o) create, other letters", post("/characters/create", {"character_name": "Demo-Far", "template": "human-default"}), (422, german.replace(FAR, "Demo-Far")))
    check("o) import", (upload(), gone()), ((422, german), nobody))
    check("o) World Dev, the tool", error(world_dev_characters._create_character, world_dev_registry._Step(None, "create_character", {}), {"data": person_of}), text)
    check("o) World Dev, the writer", (error(world_dev_apply.apply_character, dict(person_of), must_be_new=True), gone()), (text, nobody))
    check("o) temporary NPC", (error(npc_ops.apply_npc, dict(person_of), "", created_by="smoke"), gone()), (text, nobody))
    check("o) another body", (create_linked("Demo-Two", FAR), gone()), ({"ok": False, "error": text}, nobody))
    check("o) any other writer", (gate.make(FAR, 50, "human-default"), gone()), (False, nobody))
    release.withdraw(FAR)
    check("o) taken back is not excluded", (error(npc_ops.apply_npc, dict(person_of), "", created_by="smoke"), gone()), (text, nobody))
    release.exclude(FAR)
    check("o) excluded: an own one comes, of its own age", (upload()[0], gate.status(FAR), character.get_character_profile(FAR).get("age")), (200, "", 50))
    check("o) ... follows nobody", (character.save_character_profile(FAR, {**character.get_character_profile(FAR), "age": 51}), [r for r in rows() if r[0] == FAR],
                                    release.block_of(FAR)), (True, [(FAR, "excluded", "", 0)], ""))
    release.include(FAR)
    check("o) ... and stands in the way of the base's", refused(release.release, FAR), f"This world has a character of its own called {FAR}.")
    release.release(ZOE), arrives(ZOE), release.exclude(ZOE)
    gate.make("Demo-Zoë", 40, "human-default")
    check("o) an own one of other letters does not wake the excluded one", (gate.status(ZOE), gate.status("Demo-Zoë")), ("retired", ""))
    packed = gate.pack("Demo-Two", ZOE, profile={"age": 50})
    check("o) excluded and still here: an import replaces it", (upload()[0], gate.status(ZOE), character.get_character_profile(ZOE)["age"], [r for r in rows() if r[0] == ZOE]),
          (200, "", 50, [(ZOE, "excluded", "", 0)]))
    release.include(ZOE)
    for name in (ZOE, "Demo-Zoë"):
        character.delete_character(name)
    release.release(ZOE), arrives(ZOE), release.exclude(ZOE), character.delete_character(ZOE)
    check("o) excluded and deleted: a new one by a plain save", (gate.make(ZOE, 44, "human-default"), gate.status(ZOE), release.block_of(ZOE)), (True, "", ""))

    print("p) continue as own asks for the age")

    def comes(*people):
        """They are made in the base, (name, age, leader), released here and brought by a sync."""
        for one in people:
            run(base, "joins", *one)
        for one in people:
            release.release(one[0])
        variant_sync.sync()

    def after(role, *args):
        run(base, role, *args)
        return variant_sync.sync()

    def stored(name):
        return json.loads(gate.row(name)[1]).get("age")

    def gives(name, age):
        return character.save_character_profile(name, {**character.get_character_profile(name), "age": age}), gate.status(name)
    def owns(name, *age):
        """What stood in the way, "" when it belongs to this world now."""
        return error(release.continue_as_own, name, *age)

    def of(*names):
        return [(gate.status(name), stored(name)) for name in names]
    old, body = "demo-old", "demo-old-body"
    comes((old, 20), (body, "", old))
    after("aged", old, 16)
    check("p) 16 there", of(old, body), [("retired", 20), ("retired", None)])
    after("leaves", old, body)
    before, needs = (rows(), of(old, body)), f"{old} needs an unambiguous age of 18 or more in this world ({{}})."
    check("p) no age, or one that is not accepted", [owns(old, *age) for age in ((), (None,), (17,), ("16-17",), (True,), (20.5,))],
          [needs.format(why) for why in ("no age", "no age", "under 18", *["age is not a plain number"] * 3)])
    check("p) ... and nothing changed", (rows(), of(old, body)), before)
    check("p) nobody is older than 100000", [owns(old, age) for age in (100001, "9" * 30, 10 ** 400)],
          [*[f"{old} cannot be older than 100000 years in this world."] * 2, needs.format("age is not a plain number")])
    kept = gate.row(old)[1]
    for broken in ("{", "[]", "", '{"height": NaN}'):
        with transaction() as conn:
            conn.execute("UPDATE characters SET profile_json=? WHERE name=?", (broken, old))
        check(f"p) a profile that is {broken or 'empty'}: nothing is decided", (owns(old, 25), rows(), gate.row(old)[1]), (f"{old} cannot go on as one of this world: profile not readable.", before[0], broken))
    with transaction() as conn:
        conn.execute("UPDATE characters SET profile_json=? WHERE name=?", (kept, old))
    check("p) with 25", (owns(old, 25), of(old, body)), ("", [("", 25), ("retired", None)]))
    check("p) ... and stands where it belongs", get_connection().execute("SELECT current_location FROM character_state WHERE character_name=?", (old,)).fetchone()[0], "R")
    check("p) its body has the age of it", (said(body).get("body_of"), owns(body, 30)), (old, f"{body} is another body of {old} and has the age of that one."))
    check("p) ... and goes on with it", (owns(body), of(body)), ("", [("dormant", None)]))

    lead, alone = "demo-lead", "demo-alone"
    comes((lead, 20), (alone, "", lead))
    assert unlink(alone)["ok"]
    after("aged", lead, 16), after("leaves", lead, alone)
    check("p) a body unlinked here does not come back with its leader", (owns(lead, 30), of(lead, alone)), ("", [("", 30), ("retired", 20)]))
    check("p) ... it is asked for its own age", (owns(alone), of(alone), owns(alone, "21"), of(alone)), (needs.replace(old, alone).format("no age"), [("retired", 20)], "", [("", 21)]))

    lead, alone = "demo-quick", "demo-quick-body"
    comes((lead, 20), (alone, "", lead))
    assert unlink(alone)["ok"]
    release.withdraw(lead)
    run(base, "leaves", lead, alone)
    check("p) not before a sync either", (owns(lead, 30), of(lead, alone), variant_gate.status_reason(alone)), ("", [("", 30), ("retired", 20)], "its leader is not released"))

    def take_along(name, age):
        """A save that leaves the leader and brings an age along."""
        return character.save_character_profile(name, {**{k: v for k, v in character.get_character_profile(name).items() if k != "linked_to"}, "age": age})
    lead, kept, made = "demo-out", "demo-out-body", "demo-out-made"
    comes((lead, 20), (kept, "", lead))
    assert create_linked(lead, made)["ok"]
    after("leaves", kept)
    check("p) an own body of one that follows", (owns(kept), of(kept)), ("", [("dormant", None)]))
    release.exclude(lead)
    for name in (kept, made):
        check(f"p) {name}: its leader is excluded, and no save takes the 20 along", (gate.status(name), take_along(name, 20), gate.status(name)), ("retired", False, "retired"))
        check(f"p) {name}: nor does leaving it", (unlink(name)["ok"], of(name), variant_gate.status_reason(name)), (True, [("retired", None)], "no age"))
        check(f"p) {name}: an admin enters 17, then 30", (gives(name, 17), gives(name, 30)), ((False, "retired"), (True, "")))

    print("u) unlinked while it is active")
    from app.core import variant_undo
    lead, body = "demo-back-then", "demo-back-then-body"
    comes((lead, 20), (body, "", lead))
    after("aged", lead, 22)
    now = stored(lead)
    variant_undo.undo()
    check("u) 22, and 20 again", (now, of(lead, body)), (22, [("", 20), ("dormant", None)]))
    check("u) the body stays active, with 20", (unlink(body)["ok"], of(body), variant_gate.status_reason(body)), (True, [("", 20)], ""))

    print("v) taken off its leader there")
    from app.core.linked_characters import leader_of as linked_to
    lead, loose = "demo-top-old", "demo-loose"
    comes((lead, 20), (loose, "", lead))
    assert unlink(loose)["ok"]
    release.withdraw(lead), release.withdraw(loose)
    run(base, "unlinks", loose, 20), run(base, "aged", "demo-back-then", 23)
    release.release(loose)
    variant_sync.sync()
    check("v) active, and nothing against it", (of(loose), variant_gate.status_reason(loose)), ([("", 20)], ""))
    variant_undo.undo()
    check("v) undone: it answers for that leader again", (of(loose), variant_gate.status_reason(loose)), ([("retired", 20)], "its release was taken back"))
    variant_sync.sync()
    check("v) and once more", of(loose), [("", 20)])
    variant_sync.set_automatic(True)        # an undo switches it off
    lead, body = "demo-asks", "demo-asks-body"
    comes((lead, 20), (body, "", lead))
    assert unlink(body)["ok"] and link(body, lead)["ok"]
    after("unlinks", body, 22)
    check("v) linked again here, and taken off its leader there: it can leave that one, with the age it has there", (linked_to(body), unlink(body)["ok"], of(body)), (lead, True, [("", 22)]))
    lead, body = "demo-waits", "demo-waits-body"
    comes((lead, 20), (body, "", lead))
    release.withdraw(lead)
    variant_sync.sync()
    noted = [row for row in rows() if row[0] == body]
    release.release(lead)
    check("v) a body waits for its leader, also by the word of a sync, and is back with it", (noted, of(lead, body)), ([(body, "released", "its leader is not released", 1)], [("", 20), ("dormant", None)]))

    print("w) deleted here by World Dev, and the run discarded")
    from app.core import world_dev_undo
    comes(("demo-wd", 20), ("demo-wd-two", 20))
    taken = {name: world_dev_undo.character_snapshot(name) for name in ("demo-wd", "demo-wd-two")}
    release.exclude("demo-wd")
    assert all(character.delete_character(name) for name in taken)
    release.release("demo-wd-two")
    answers = [error(world_dev_undo._restore_character, name, taken[name]) for name in taken]
    check("w) the excluded one is back, and retired", (answers[0], gate.status("demo-wd"), variant_gate.status_reason("demo-wd")), ("", "retired", "it is excluded"))
    check("w) one released anew is not", (answers[1], gate.row("demo-wd-two")), ("changed since", None))
    variant_sync.sync()
    check("w) ... it comes like a new one", of("demo-wd-two"), [("", 20)])

    print("x) one of each family stands in the world")
    from app.core import party_engine
    from app.core.linked_characters import repair_families
    from app.core.users import create_user, get_user_by_username, update_user

    def spot(name):
        found = get_connection().execute("SELECT current_location FROM character_state WHERE character_name=?", (name,)).fetchone()
        return gate.status(name), (found[0] if found else "") or ""
    in_it, out_of_it = ("", "R"), ("dormant", "")

    def homeless(*names):
        """Nothing but the family says where they belong."""
        with transaction() as conn:
            conn.executemany("UPDATE characters SET config_json='{}' WHERE name=?", [(name,) for name in names])

    def spots(*names):
        return [spot(name) for name in names]
    lead, body = "demo-kin", "demo-kin-body"
    comes((lead, 20), (body, "", lead), ("demo-kin-friend", 20)), homeless(lead, body)
    check("x) (a leader and its body)", spots(lead, body), [in_it, out_of_it])
    after("unlinks", body, 22)
    check("x) unlinked there: it stands where its leader stands", (spots(lead, body), stored(body)), ([in_it, in_it], 22))
    variant_undo.undo()
    check("x) ... undone", spots(lead, body), [in_it, out_of_it])
    variant_sync.sync()
    check("x) ... and once more", spots(lead, body), [in_it, in_it])
    after("links", body, lead)
    check("x) linked there: one of the two stands", spots(lead, body), [in_it, out_of_it])
    variant_undo.undo()
    check("x) ... undone", (spots(lead, body), stored(body)), ([in_it, in_it], 22))

    def plays(user, name):
        if get_user_by_username(user) is None:
            create_user(user, "demo-password")
        update_user(get_user_by_username(user)["id"], settings={"active_character": name, "current_character": name})

    def played(user):
        return get_user_by_username(user)["settings"]["active_character"]

    def on_the_way(name):
        return character.get_character_profile(name).get("journey"), party_engine.party_followers(name)
    plays("demo", body)
    variant_sync.sync()
    check("x) ... and once more: the one who is played stays", (spots(lead, body), played("demo")), ([out_of_it, in_it], body))
    variant_undo.undo()
    check("x) ... undone: the leader is back where that one stands", (spots(lead, body), played("demo")), ([in_it, in_it], body))
    character.save_character_profile(body, {**character.get_character_profile(body), "journey": {"target": "R", "waypoints": []}})
    assert party_engine.add_to_party(body, "demo-kin-friend")
    walks = on_the_way(body)
    variant_sync.sync()
    check("x) ... and its journey and its party stay", (spots(lead, body), on_the_way(body), walks[1]), ([out_of_it, in_it], walks, ["demo-kin-friend"]))
    party_engine.leave_party(body)
    character.save_character_profile(body, {**character.get_character_profile(body), "journey": None})

    after("unlinks", body, 23)
    check("x) unlinked there while it stands for its leader: both stand", spots(lead, body), [in_it, in_it])
    variant_undo.undo()
    check("x) ... undone: the one who is played", (spots(lead, body), played("demo")), ([out_of_it, in_it], body))
    check("x) the repair finds nothing", (repair_families(), spots(lead, body)), (0, [out_of_it, in_it]))
    gate.underneath(body, {"age": 16}), variant_gate.settle(body)
    check("x) ... and has a place for the leader when that one is retired", (repair_families(), spots(lead, body)), (1, [in_it, ("retired", "")]))
    gate.underneath(body, {"age": None}), variant_gate.settle(body)
    check("x) (back)", spots(lead, body), [in_it, out_of_it])

    variant_sync.sync()                 # unlinked once more
    plays("demo", body), plays("demo-too", lead)
    after("links", body, lead)
    check("x) both are played: the leader stays", (spots(lead, body), played("demo"), played("demo-too")), ([in_it, out_of_it], lead, lead))
    for user in ("demo", "demo-too"):
        plays(user, "")
    assert swap_presence(lead, body)["ok"]
    after("unlinks", body, 24)
    variant_undo.undo()
    check("x) nobody is played: the leader stands after an undo", spots(lead, body), [in_it, out_of_it])
    assert swap_presence(lead, body)["ok"]
    release.exclude(body)
    check("x) excluded while it stands for its leader", spots(lead, body), [in_it, ("retired", "")])
    release.include(body), release.release(body)
    check("x) ... and back", spots(lead, body), [in_it, out_of_it])
    variant_sync.set_automatic(True)

    print("q) deleted there ends a release")
    again, back = "in the base again: release it again", "demo-back"
    comes((back, 20))
    with transaction() as conn:
        conn.execute("INSERT INTO chat_messages (character_name, partner, ts, role, content) VALUES (?, 'demo', '2026-01-01T00:00:00+00:00', 'user', 'hello')", (back,))

    def stands(name):
        return gate.status(name), (get_connection().execute("SELECT current_location FROM character_state WHERE character_name=?", (name,)).fetchone() or ("",))[0] or ""

    def brief(name):
        one = next((row for row in variant_page.characters() if row["name"] == name), {})
        return {key: one.get(key) for key in ("state", "blocked", "can_release", "gone", "released")}
    check("q) here", stands(back), ("", "R"))
    gone_there = after("leaves", back)["blocked"]
    check("q) deleted there", (gone_there, brief(back)), ([{"name": back, "reason": "deleted in the base"}], {"state": "arrived", "blocked": "deleted in the base", "can_release": False, "gone": True, "released": False}))
    to_decide = variant_page.overview()["to_decide"]
    check("q) another one there: not taken over", (after("joins", back, 45)["arrived"], stands(back), stored(back)), ([], ("retired", ""), 20))
    check("q) the list offers it", (brief(back), variant_gate.inactive_reason(back)), ({"state": "arrived", "blocked": again, "can_release": True, "gone": False, "released": False}, again))
    check("q) still one to decide about", variant_page.overview()["to_decide"], to_decide)
    check("q) in German", t(again, "de"), "wieder in der Basis: bitte neu freigeben")
    check("q) not as one of this world", refused(release.continue_as_own, back).startswith(f"{back} is still in the base."))
    after("leaves", back)
    check("q) deleted there once more", brief(back)["blocked"], "deleted in the base")
    after("joins", back, 45)
    release.release(back)
    check("q) released: active at once", (stands(back), stored(back)), (("", "R"), 20))
    variant_sync.sync()
    check("q) and it follows again, with its chat", (stored(back), get_connection().execute("SELECT COUNT(*) FROM chat_messages WHERE character_name=?", (back,)).fetchone()[0]), (45, 1))
    run(base, "joins", "demo-soon", 20)
    release.release("demo-soon")
    said_so = after("leaves", "demo-soon")["blocked"]
    check("q) never came: the release is gone", (said_so, brief("demo-soon")["state"], tick()), ([{"name": "demo-soon", "reason": "deleted in the base"}], None, ("unchanged", 0)))
    after("joins", "demo-soon", 45)
    check("q) ... another one of that name waits", (gate.row("demo-soon"), brief("demo-soon")["state"], brief("demo-soon")["can_release"]), (None, "waiting", True))

    print("r) continued as own, and placed")
    comes(("demo-stay", 20), ("demo-stay-body", "", "demo-stay"))
    after("leaves", "demo-stay", "demo-stay-body")
    release.continue_as_own("demo-stay-body"), release.continue_as_own("demo-stay", 20)
    check("r) at home, without a restart", (stands("demo-stay"), stands("demo-stay-body")), (("", "R"), ("dormant", "")))

    first, own = "demo-pair", "demo-pair-own"
    comes((first, 20))
    assert create_linked(first, own)["ok"]
    with transaction() as conn:
        conn.execute("UPDATE characters SET config_json=? WHERE name=?", (json.dumps({"home_location": "R"}), own))
    assert swap_presence(first, own)["ok"], "the own body stands for its leader"
    after("leaves", first)
    check("r) (a body that is of this world, and its leader)", (stands(first), stands(own)), (("retired", ""), ("retired", "")))
    release.continue_as_own(first, 20)
    check("r) the body of this world is back at home too", (stands(first), stands(own)), (("dormant", ""), ("", "R")))

    print("s) deleted here")
    comes(("demo-gone", 20))
    refusal = [{"name": "demo-gone", "reason": "under 18"}]
    check("s) refused there: named", (after("aged", "demo-gone", 16)["blocked"], [b for b in release.blocked() if b["name"] == "demo-gone"]), (refusal, refusal))
    character.delete_character("demo-gone")
    check("s) deleted here: not a word", (variant_sync.sync()["blocked"], [b for b in release.blocked() if b["name"] == "demo-gone"], brief("demo-gone")["blocked"]), ([], [], ""))

    print("t) a leader that was deleted here")
    top, first, second = "demo-top", "demo-top-body", "demo-top-late"
    comes((top, 20), (first, "", top))
    run(base, "joins", second, "", top)
    release.release(second)
    assert character.delete_character(first) and character.delete_character(top)
    wanted, reason = f"{first} is another body of {top}, who was deleted here. Bring back {top} first.", "its leader was deleted here"
    check("t) not before its leader", (refused(release.release, first), brief(first)["can_release"], str(next(r["why_not"] for r in release.listed() if r["name"] == first))), (wanted, False, wanted))
    check("t) one that was released already", ((answer := variant_sync.sync())["blocked"], answer.get("not_here"), brief(second)["blocked"], gate.row(second)), ([{"name": second, "reason": reason}], [second], reason, None))
    release.release(top), release.release(first), variant_sync.sync()
    check("t) all of them come with the leader", [stands(name) for name in (top, first, second)], [("", "R"), ("dormant", ""), ("dormant", "")])
    check("nothing started a job", calls, [])
    return FAILURES


ROLES = {f.__name__: f for f in (people, leaves, joins, aged, unlinks, links, world)}


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, *args):
    done = subprocess.run([sys.executable, __file__, "--in", str(root), role, *map(str, args)], cwd=ROOT, capture_output=True, text=True, timeout=600,
                          env={**{k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)})
    lines = done.stdout.splitlines()
    if role == "world":
        print("\n".join(line for line in lines if line.startswith(("  ok ", "  FAIL", "         ")) or line[1:3] == ") "))
    if done.returncode or not lines or not lines[-1].startswith("=> "):
        raise SystemExit(f"{role} failed ({done.returncode})\n{done.stdout[-1500:]}\n{done.stderr[-5000:]}")
    return json.loads(lines[-1][3:])


def main():
    with tempfile.TemporaryDirectory(prefix="variant-release-") as folder:
        folder = Path(folder)
        (folder / "blobs").mkdir()
        os.environ["ANIMATION_CLIPS_DIR"] = str(folder / "clips")
        pure(folder / "blobs")
        base = folder / "base"
        base.mkdir()
        run(base, "people")
        mine = worlds.new_variant(folder, base, "mine", json.loads((base / "build_export/world.json").read_text())["id"])
        worlds.run(mine, "fill")
        FAILURES.extend(run(mine, "world", base))
    print(f"\n{len(FAILURES)} failures" if FAILURES else "\nall ok")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root = Path(sys.argv[2])
        from app.core import paths
        paths.init(world_root)
        gate.open_world(world_root)
        answer = ROLES[sys.argv[3]](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
