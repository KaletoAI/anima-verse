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
e) age: there 20 -> 25 and here 22: 25 is set, no conflict. Here 22 and there still 20: 20 is set. A body without one: nothing.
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
p) 20, then 16 in the base, then deleted there: both reasons are said, for the body of it as well. "Continue as own" takes the age of 20 away, which nobody vouches for any
   more: retired ("no age") until an admin enters an accepted one, not 17. A body that goes on alone does not get the age of its leader, neither by a save nor by leaving it. 22 in
   between ends the refusal: active with 22. An excluded one is noted too. Refused, then excluded or taken back, deleted, another one of 45 under that name, deleted: the refusal is
   still known, so "Continue as own" takes the 20 away. The same for a body unlinked here, which is blocked while another one has the name of its leader (smoke_variant_release_random.py
   tries such sequences at random). Taken back and accepted again with 22: known until it is released, then not any more. With 25 demo-old stands at R at once.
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
    from app.core import build_export, variant_gate, variant_page, variant_release as release, variant_sync, world_dev_tools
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
    blank = {"state": "waiting", "refusal": "", "blocked": "", "age_refused": "", "linked_to": "", "secrets": 0, "can_release": False, "missing": [], "here": False, "came": False, "in_base": True}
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
    step = world_dev_tools._Step(None, "update_character", {})
    try:
        world_dev_tools._update_character(step, {"name": ONE, "patch": {"age": 31}})
        check("l) World Dev", False)
    except world_dev_tools.ToolRefusal as e:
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
        with transaction() as conn:
            changed = release.note_blocks(conn, blocked, {})
            changes = [c for name in changed for c in variant_gate.settle_on(conn, name)]
        variant_gate.finish(changes)
        return changed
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
    base_says((ONE, "deleted in the base"), (TWIN, "deleted in the base"))
    check("n) retired", family(), ("retired", "retired"))
    release.continue_as_own(ONE)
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
    check("o) World Dev, the tool", error(world_dev_tools._create_character, world_dev_tools._Step(None, "create_character", {}), {"data": person_of}), text)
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

    print("p) an age the base refused, and then the deletion there")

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
    old, body = "demo-old", "demo-old-body"
    comes((old, 20), (body, "", old))
    after("aged", old, 16)
    check("p) 16 there", (gate.status(old), gate.status(body), said(old).get("age_refused"), said(body).get("age_refused")), ("retired", "retired", "under 18", "under 18"))
    after("leaves", old, body)
    check("p) deleted there: both reasons", [(said(n)["blocked"], said(n).get("age_refused")) for n in (old, body)], [("deleted in the base", "under 18")] * 2)
    release.continue_as_own(old)
    check("p) goes on as one of this world, without the age that is refused", (gate.status(old), gate.status(body), stored(old), variant_gate.inactive_reason(old)), ("retired", "retired", None, "no age"))
    check("p) an admin enters 17, then 25", (gives(old, 17), gives(old, 25)), ((False, "retired"), (True, "")))
    check("p) ... and stands where it belongs", get_connection().execute("SELECT current_location FROM character_state WHERE character_name=?", (old,)).fetchone()[0], "R")
    check("p) its body still waits for its own decision, and follows it", (gate.status(body), release.continue_as_own(body), gate.status(body)), ("retired", None, "dormant"))
    lead, alone = "demo-lead", "demo-alone"
    comes((lead, 20), (alone, "", lead))
    after("aged", lead, 16), after("leaves", lead, alone)
    release.continue_as_own(alone)
    check("p) the body alone", gate.status(alone), "retired")
    check("p) no save gives it the age of its leader", (character.save_character_profile(alone, {**{k: v for k, v in character.get_character_profile(alone).items() if k != "linked_to"}, "age": 20}),
                                                      gate.status(alone)), (False, "retired"))
    check("p) nor does leaving it", (unlink(alone)["ok"], gate.status(alone), stored(alone)), (True, "retired", None))
    check("p) an admin enters 30", gives(alone, 30), (True, ""))
    comes(("demo-fine", 20))
    after("aged", "demo-fine", 16), after("aged", "demo-fine", 22)
    check("p) vouched for again", (gate.status("demo-fine"), said("demo-fine").get("age_refused")), ("", ""))
    after("leaves", "demo-fine")
    release.continue_as_own("demo-fine")
    check("p) ... nothing is held against it", (gate.status("demo-fine"), stored("demo-fine")), ("", 22))
    comes(("demo-out", 20))
    release.exclude("demo-out")
    after("aged", "demo-out", 16), after("leaves", "demo-out")
    release.continue_as_own("demo-out")
    check("p) noted for an excluded one too", (gate.status("demo-out"), stored("demo-out")), ("retired", None))

    for name, *steps in (("demo-shut", release.exclude), ("demo-shut-two", release.exclude, release.include), ("demo-taken", release.withdraw)):
        comes((name, 20))
        after("aged", name, 16)
        for step in steps:
            step(name)
        after("leaves", name), after("joins", name, 45)
        there = said(name).get("age_refused")
        after("leaves", name)
        release.continue_as_own(name)
        check(f"p) {name}: another one of that name vouches for nothing", (there, gate.status(name), stored(name)), ("under 18", "retired", None))
    comes(("demo-again", 20))
    after("aged", "demo-again", 16)
    release.withdraw("demo-again")
    after("aged", "demo-again", 22)
    known = said("demo-again").get("age_refused")
    release.release("demo-again")
    check("p) taken back and accepted: known until it is released", (known, said("demo-again").get("age_refused"), gate.status("demo-again")), ("under 18", "", ""))

    lead, body = "demo-name", "demo-name-body"
    comes((lead, 20), (body, "", lead))
    assert unlink(body)["ok"]
    after("aged", lead, 16), after("leaves", lead), after("joins", lead, 45)
    known = said(body)["blocked"], said(body)["age_refused"]
    after("leaves", lead, body)
    release.continue_as_own(body)
    check("p) a body unlinked here, and another one with the name of its leader", (known, gate.status(body), stored(body)), (("its leader is not released", "profile not readable"), "retired", None))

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
    release.continue_as_own("demo-stay-body"), release.continue_as_own("demo-stay")
    check("r) at home, without a restart", (stands("demo-stay"), stands("demo-stay-body")), (("", "R"), ("dormant", "")))

    first, own = "demo-pair", "demo-pair-own"
    comes((first, 20))
    assert create_linked(first, own)["ok"]
    with transaction() as conn:
        conn.execute("UPDATE characters SET config_json=? WHERE name=?", (json.dumps({"home_location": "R"}), own))
    assert swap_presence(first, own)["ok"], "the own body stands for its leader"
    after("leaves", first)
    check("r) (a body that is of this world, and its leader)", (stands(first), stands(own)), (("retired", ""), ("retired", "")))
    release.continue_as_own(first)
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


ROLES = {f.__name__: f for f in (people, leaves, joins, aged, world)}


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
