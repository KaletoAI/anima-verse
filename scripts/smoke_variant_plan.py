#!/usr/bin/env python3
"""Smoke: what a sync would change (app/core/variant_plan.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_plan.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. B = the base at the last sync, N = the base now, V = the variant.

The small world: place P with the rooms hall (table t1, lamp l1 on it, 2 keys) and shed; the props table and lamp (variants A, B, C; B is a
screen); a world prop w1 that is the lamp; the item key; the rule r1 about P; the picture 1.png of P. Every case below changes N or V (or B)
of it by hand and says which units the plan names.

After EVERY case the plan is carried out (join of the target, taken apart again; B with Plan.base in it) and two things must hold:
  settled   the plan of the result is empty, and names the same conflicts: a conflict is found again, a taken change is not
  nothing of V's own is lost   each unit in which V differed from B, or that only V had, says the same as before. Left out are the
            entries of items in rooms, which move with their room (Task 5 of the plan), what is parked, and what is equal to N

a) The table of § 4, one unit each: the name of P.      B V N -> result
     same same same -> empty;  B B N -> set, B = N;  B V B -> own;  B N N -> B = N alone;  B V N -> "both changed", nothing written
b) Objects. Only in N: taken with all in it, B gets every unit. Only in V: added, one entry for the outermost. In B, not in V: hidden, also
   when N changes it or puts something in it (then only B follows), and forgotten when N deletes it. In B alone: B forgets it.
c) The same new id on both sides: "same id", V stays; equal ones: only B follows. The same picture name with other bytes: "file exists".
d) Deleted in the base. Untouched: the place goes with its rooms, placements, picture; counts deleted 1. It stays, with everything in it, as
   ONE conflict when V put a marker into it, renamed something in it, or has something elsewhere that needs it: a door to the shed, a vase
   on the table, a rule about the place. With nothing but a lamp of V in it it goes, and the lamp is parked (more: smoke_variant_parked.py). When the base's own rule still names it, that keeps nothing. An item in use: "in use".
e) Items in rooms. A new one is set with its quantity 3. One the base took away: 2 keys as laid go; with 1 key left, or moved, the entry stays,
   no conflict, and B forgets it; with an own note it is a conflict. Picked up: neither hidden nor deleted. Laid down by a player: neither
   added nor a reason to keep a room, but the item itself stays. Changed quantities in the base are no change.
f) A screen with own frames, whose size and model the base changes: the size is taken, the model not, and it is in stale_media. With an own
   model as well: B follows, the next plan has nothing. When the base makes a hologram of it, that is one conflict, named by the
   first field that differs, and nothing of the hologram comes. Other frames in the base, two instead of one: one conflict, and the model, which was made
   for the variant's frames, stays and is not stale. A deviating name of the variant is no reason to keep the model.
g) Picks. V shows B at w1, the base switches B off: the prop waits as a whole ("in use" on the pick), the next plan says the same. The base
   lets w1 show C, V switched C off: not taken, a conflict. The base puts the table there instead: prop and variant come together or not at all,
   and then the lamp stays, too, although the base deleted it.
   The base lets w1 show C and switches A off; V has C off: w1 keeps A, so A stays on (l1 follows the base to B). A larger screen that waits
   with the lamp makes no model stale. After every case, a pick nobody can show is one of a new object or was already lost. A new world prop that shows C: comes without the pick.
h) Orders: the base inserts a room between two; V, which added one of its own, gets the base's order. Its own room stays behind the room it was behind, or first.
   A room the base deleted, and has again in the next export at another place, is put there, although nobody told that place before.
i) Held things: a rule and an item held back come neither in, nor go when V has them. In a prop the picture slot of a held character is
   empty, another one stays. wanted() says both in one value, so nobody can forget it.
j) A door model is a cache: a new one is taken, a missing one is neither hidden nor taken again, one gone in the base drops nothing.
k) A real export and a real world: wanted(export) and current(base) are the same units, the plan of the three is empty and the one for an
   empty variant drops nothing. current() writes hashes.json and believes it: a hash changed in there is the hash of the file. What play made
   is not in it. A blob that is not what its name says is refused, a missing one is a FileNotFoundError.
m) The variant dims the light of a screen, switches it off, or makes the screen 5 m wide; the size is one thing, so all three sides are its own. While the base
   stays as it is, only that is an own version. The base shows other frames, with the model for them: the model is taken and what was set by hand stays.
   The base had the size set by hand and has it as built again: so has the variant, all three sides of it, or the light. With another depth here that is one conflict, and the
   three stay. Set by hand on both sides, each side is a field of its own.
   A size given up is no other model: the preview names the three sides alone. A plain prop whose record loses its width has no size as built, and its files are not in the plan.
   The base's screen grows from 2 x 1 to 3 x 2 m and has its size as built again, the variant has another text and keeps its model: 2 m wide, as that model was built, not 3; it is out of date.
   The same with a model the variant never built anew for its text.
l) counts() for a plan with one of each: new 1 (a room with a table), changed 1, deleted 1, conflicts 1, own 1, only_here 1, hidden 1; parked 0.
"""
import copy
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core import variant_plan as vp  # noqa: E402
from app.core import variant_units as vu  # noqa: E402

BOTH, GONE, SAME_ID = vp.BOTH_CHANGED, vp.DELETED, vp.SAME_ID
FAILURES = []
A, B, C, T = ("00000000-0000-4000-8000-00000000000" + n for n in "abcd")
SCREEN_B = ("prop_variant", f"lamp/{B}")


def check(name, got, want=True):
    ok = got == want
    print(("ok    " if ok else "FAIL  ") + name)
    if not ok:
        FAILURES.append(name)
        print(f"      got  {got!r}\n      want {want!r}")


def file(name, version=1):
    return {"size": len(name), "sha256": f"sha-{name}-{version}"}


def small_world():
    """Records and files as plain values, for a case to change."""
    return {
        "place": {"id": "P", "name": "Place", "pos_x": 1.0, "pos_z": 2.0, "rooms": [
            {"id": "hall", "name": "Hall", "layout": {
                "x": 0, "y": 0, "w": 4, "d": 3, "openings": [],
                "props": [{"id": "t1", "prop_id": "table", "at": [1, 1]}, {"id": "l1", "prop_id": "lamp", "at": [0, 0], "on": "t1", "variant": 0}]},
             "items": [{"item_id": "key", "quantity": 2, "anchors": [{"at": [1, 1]}, {"at": [2, 2]}]}]},
            {"id": "shed", "name": "Shed", "layout": {"x": 5, "y": 0, "w": 2, "d": 2}}]},
        "more": [],
        "world_props": [{"id": "w1", "prop_id": "lamp", "x": 9.0, "z": 9.0, "variant": 0}],
        "items": [{"id": "key", "name": "Key"}],
        "rules": [{"id": "r1", "meta": {"text": "Closed at night", "target": {"location_id": "P"}}}],
        "terrain_types": [],
        "lamp": {"name": "Lamp", "model_variants": [
            {"stem": "model", "uid": A, "name": "one"},
            {"stem": "model-v2", "uid": B, "name": "two", "screen": {"size_m": [1, 1], "mode": "still", "frames": [{"text": "OPEN"}]}},
            {"stem": "model-v3", "uid": C, "name": "three"}]},
        "props": {"table": {"name": "Table", "model_variants": [{"stem": "model", "uid": T}]}},
        "documents": {},
        "files": {n: file(n) for n in ("props/lamp/model_1.glb", "props/lamp/model-v2_1.glb", "props/lamp/model-v3_1.glb",
                                       "props/table/model_1.glb", "world_gallery/P/1.png")},
        "config": {},
    }


def units(change=None):
    world = small_world()
    if change:
        change(world)
    places = [p for p in [world["place"], *world["more"]] if p]
    documents = {**world["documents"], **{f"props/{i}/sidecar.json": s for i, s in {"lamp": world["lamp"], **world["props"]}.items() if s}}
    rows = {"locations": [{"id": p["id"], "meta": json.dumps(p)} for p in places], "world_props": world["world_props"], "items": world["items"],
            "terrain_types": world["terrain_types"], "rules": [{**r, "meta": json.dumps(r["meta"])} for r in world["rules"]]}
    return vu.split(rows, world["config"], {}, None, {}, documents, {**world["files"], **{p: file(p) for p in documents}})


def same_everywhere(one, two):
    return [u for u in {**one, **two} if not vu.same(u, one.get(u), two.get(u))]


def carried_out(plan, base, variant):
    joined = vu.join(plan.target(variant))
    after = vu.split(joined.rows, joined.config, joined.world_setup, joined.walk_bounds, joined.settings, joined.documents,
                     {**joined.files, **{p: file(p) for p in joined.documents}})
    return {u: v for u, v in {**base, **plan.base}.items() if v is not None}, after


def plan_of(label, base=None, new=None, variant=None, in_use=(), waiting=()):
    """The plan of the small world, changed by these functions; and what has to hold for every plan."""
    b, n, v = (one if isinstance(one, dict) else units(one) for one in (base, new, variant))
    before = copy.deepcopy((b, n, v))
    wanted = vp.Wanted(n, set(waiting))
    plan = vp.make_plan(b, wanted, v, set(in_use))
    check(f"{label}: the states are untouched", (b, n, v) == before)
    b2, v2 = carried_out(plan, b, v)
    second = vp.make_plan(b2, wanted, v2, set(in_use), {v[(*one, "prop_id")] for one in plan.parked if (*one, "prop_id") in v})
    names = [c[:3] + (c.reason,) for c in plan.conflicts]
    check(f"{label}: settled", (second.set, second.drop, second.base, [c[:3] + (c.reason,) for c in second.conflicts]), ({}, set(), {}, names))
    lost = [u for u, value in v.items() if not vu.same(u, value, b.get(u)) and not vu.same(u, value, n.get(u))
            and u[0] != "room_item" and u[:2] not in plan.parked and not vu.same(u, value, v2.get(u))]
    check(f"{label}: nothing of the variant is lost", lost, [])
    refused = {c[:3] for c in plan.conflicts if (*c[:2], "") in plan.set}
    earlier = vu.join(v).lost_picks
    check(f"{label}: every pick can be shown", [p for p in vu.join(plan.target(v)).lost_picks if p[0] not in refused and p not in earlier], [])
    return plan


def says(label, plan, **want):
    """Every part of a plan; one that is not named has to be empty. ``base`` is compared when it is named."""
    got = {"set": plan.set, "drop": plan.drop, "own": plan.own, "added": plan.added, "hidden": plan.hidden,
           "conflicts": [c[:3] + (c.reason,) for c in plan.conflicts], "stale": plan.stale_media, "parked": plan.parked}
    if "base" in want:
        got["base"] = plan.base
    check(label, {k: v for k, v in got.items() if v or k in want}, want)


def objects(some):
    return sorted({u[:2] for u in some})


def rename(name):
    return lambda w: w["place"].update(name=name)


def every(*changes):
    def change(world):
        for one in changes:
            one(world)
    return change


def room(world, name):
    return next(r for r in world["place"]["rooms"] if r["id"] == name)


def without_room(name):
    return lambda w: w["place"].update(rooms=[r for r in w["place"]["rooms"] if r["id"] != name])


def no_place(world):
    world["place"] = None
    world["files"].pop("world_gallery/P/1.png", None)


def no_rule(world):
    world["rules"] = []


def put(where, **placement):
    return lambda w: room(w, where)["layout"].setdefault("props", []).append(placement)


ATTIC = {"id": "attic", "name": "Attic", "layout": {"x": 0, "y": 4, "props": [{"id": "t9", "prop_id": "table", "at": [0, 0]}]}}


def with_attic(world):
    world["place"]["rooms"].append(copy.deepcopy(ATTIC))


def no_key(world):
    world["items"] = []
    room(world, "hall")["items"] = []


# --- the sections of the docstring -------------------------------------------------------------------------------------

def the_table():
    print("a) the table")
    name = ("place", "P", "name")
    says("nothing changed", plan_of("BBB"), base={})
    check("... is empty", vp.make_plan(units(), vp.Wanted(units(), set()), units(), set()).empty)
    says("V = B", plan_of("BNB", new=rename("N")), set={name: "N"}, base={name: "N"})
    says("N = B", plan_of("BBV", variant=rename("V")), own=[name], base={})
    equal = plan_of("BNN", new=rename("N"), variant=rename("N"))
    says("V = N", equal, base={name: "N"})
    check("... B has to be written", equal.empty, False)
    clash = plan_of("BNV", new=rename("N"), variant=rename("V"))
    says("all different", clash, conflicts=[(*name, BOTH)], base={})
    check("... with its values", clash.conflicts[0], vp.Conflict(*name, "Place", "N", "V", BOTH))
    check("... and nothing to write", clash.empty)
    says("a field goes", plan_of("field gone", base=rename("N"), variant=rename("N"), new=lambda w: w["place"].pop("name")), drop={name}, base={name: None})
    says("a field comes", plan_of("field new", new=lambda w: w["place"].update(terrain="grass")), set={("place", "P", "terrain"): "grass"})
    config = ("config", "", "memory.days")
    says("a setting", plan_of("config", new=lambda w: w["config"].update(memory={"days": 3})), set={config: 3}, base={config: 3})


def objects_come_and_hide():
    print("b) objects")
    more = plan_of("new room", new=with_attic)
    in_attic = {u: v for u, v in units(with_attic).items() if u[1] in ("P/attic", "P/attic/t9")}
    order = {("place", "P", "rooms.#order"): ["hall", "shed", "attic"]}
    says("only in N", more, set={**in_attic, **order}, base={**in_attic, **order})
    says("only in V", plan_of("own room", variant=with_attic), added=[("room", "P/attic")])
    says("hidden", plan_of("hidden", variant=without_room("shed")), hidden=[("room", "P/shed")])
    says("hidden, whatever the base does to it", plan_of(
        "hidden, changed", variant=without_room("shed"), new=every(lambda w: room(w, "shed").update(name="Barn"), put("shed", id="t5", prop_id="table", at=[1, 1]))),
        hidden=[("room", "P/shed")], base={("room", "P/shed", "name"): "Barn", ("placement", "P/shed/t5", ""): True,
                                           ("placement", "P/shed/t5", "prop_id"): "table", ("placement", "P/shed/t5", "#position"): {"at": [1, 1]}})
    forgotten = plan_of("hidden, then deleted", variant=without_room("shed"), new=without_room("shed"))
    says("hidden, then deleted", forgotten)
    check("... B forgets it, and with one room left there is no order", (objects(forgotten.base), set(forgotten.base.values())), ([("place", "P"), ("room", "P/shed")], {None}))
    says("a whole hidden place is one", plan_of("hidden place", variant=every(no_place, no_rule)), hidden=[("place", "P"), ("rule", "r1")])


def same_ids():
    print("c) the same id")
    yard = {"id": "Y", "name": "Yard", "rooms": [{"id": "gate", "name": "Gate"}]}

    def with_yard(gate):
        return lambda w: w["more"].append({**yard, "rooms": [{"id": "gate", "name": gate}]})

    says("both added it", plan_of("same id", new=with_yard("Gate"), variant=with_yard("Arch")), conflicts=[("place", "Y", "", SAME_ID)], base={})
    alike = plan_of("same id, equal", new=with_yard("Gate"), variant=with_yard("Gate"))
    says("both added the same", alike)
    check("... B follows", objects(alike.base), [("place", "Y"), ("room", "Y/gate")])

    def picture(version):
        return lambda w: w["files"].update({"world_gallery/P/2.png": file("2.png", version)})

    says("the same file name", plan_of("file exists", new=picture(1), variant=picture(2)), conflicts=[("gallery_image", "P/2.png", "", vp.FILE_EXISTS)])
    note = "props/lamp/note.txt"
    says("... beside a prop", plan_of("loose file exists", new=lambda w: w["files"].update({note: file(note, 1)}), variant=lambda w: w["files"].update(
        {note: file(note, 2)})), conflicts=[("prop", "lamp", "#files.props/lamp/note~1txt", vp.FILE_EXISTS)])
    says("a new picture", plan_of("new picture", new=picture(1)), set={("gallery_image", "P/2.png", ""): True, ("gallery_image", "P/2.png", "#image"): {"file": file("2.png", 1)}})


def deletions():
    print("d) deleted in the base")
    without_place = every(no_place, no_rule)
    away = plan_of("place deleted", new=without_place)
    all_of_it = {u for u in units() if u[:2] == ("rule", "r1") or u[0] not in ("item", "prop", "prop_variant", "world_prop")}
    says("untouched: all of it goes", away, drop=all_of_it, base=dict.fromkeys(all_of_it))
    check("... two objects", away.counts()["deleted"], 2)
    kept = [("place", "P", "", GONE)]

    own_lamp = put("hall", id="mine", prop_id="lamp", at=[3, 2])
    own_marker = lambda w: room(w, "hall")["layout"].update(markers=[{"id": "mine", "group": "seat", "at": [3, 2]}])  # noqa: E731
    mine = {u for u in units(own_lamp) if u[1] == "P/hall/mine"}
    for label, change, extra in (
            ("an own marker", own_marker, {"added": [("marker", "P/hall/mine")]}),
            ("a renamed room", lambda w: room(w, "shed").update(name="Barn"), {}),
            ("a moved table", lambda w: room(w, "hall")["layout"]["props"][0].update(at=[3, 3]), {})):
        says(f"{label} keeps the place", plan_of(label, new=without_place, variant=change), conflicts=kept, drop={u for u in all_of_it if u[0] == "rule"}, **extra)
    says("a room with an own marker stays", plan_of("own in hall", new=without_room("hall"), variant=own_marker), added=[("marker", "P/hall/mine")],
         conflicts=[("room", "P/hall", "", GONE)])
    says("a place with an own placement goes, and that is parked", plan_of("own placement", new=without_place, variant=own_lamp),
         parked=[("placement", "P/hall/mine")], drop=all_of_it | mine)
    says("a room something was hidden in goes", plan_of("hidden in hall", new=without_room("hall"), variant=lambda w: room(w, "hall")["layout"]["props"].pop()),
         drop={u for u in units() if u[1].startswith("P/hall")} - {u for u in units() if u[1] == "P/hall/l1"}
         - {("room", "P/hall", "layout.props.#order")})

    door = {"edge": 0, "at": 0.5, "type": "door", "to": "shed"}
    says("an own door keeps the room behind it", plan_of("own door", new=without_room("shed"), variant=lambda w: room(w, "hall")["layout"].update(openings=[door])),
         own=[("room", "P/hall", "#plan")], conflicts=[("room", "P/shed", "", GONE)])
    bare_hall = lambda w: room(w, "hall")["layout"].update(props=[])  # noqa: E731
    says("an own vase keeps the table under it", plan_of(
        "own vase", new=bare_hall, variant=put("hall", id="vase", prop_id="lamp", at=[0, 0], on="t1")), added=[("placement", "P/hall/vase")],
        conflicts=[("placement", "P/hall/t1", "", GONE)],
        drop={u for u in units() if u[1] == "P/hall/l1"})
    own_rule = lambda w: w["rules"].append({"id": "mine", "meta": {"text": "No dogs", "target": {"location_id": "P"}}})  # noqa: E731
    says("an own rule keeps its place", plan_of("own rule", new=without_place, variant=own_rule), added=[("rule", "mine")], conflicts=kept,
         drop={u for u in all_of_it if u[0] == "rule"})
    hanging = plan_of("the base's own rule", new=no_place, variant=lambda w: w["rules"][0]["meta"].update(text="Open"))
    says("a rule the base left hanging keeps nothing", hanging, own=[("rule", "r1", "text")], drop={u for u in all_of_it if u[0] != "rule"})

    def no_table(world):
        world["props"] = {}
        world["files"].pop("props/table/model_1.glb")
        room(world, "hall")["layout"]["props"].pop(0)
        room(world, "hall")["layout"]["props"][0].pop("on")

    says("a table that stands elsewhere here keeps its prop", plan_of(
        "own table", new=no_table, variant=lambda w: w["world_props"].append({"id": "mine", "prop_id": "table", "x": 0.0, "z": 0.0})),
        added=[("world_prop", "mine")], conflicts=[("prop", "table", "", GONE)], set={("placement", "P/hall/l1", "#position"): {"at": [0, 0]}},
        drop={u for u in units() if u[1] == "P/hall/t1"})

    key_here = {u for u in units() if u[0] == "room_item"}
    key_itself = {u for u in units() if u[0] == "item"}
    says("an item nobody has goes", plan_of("item deleted", new=no_key), drop=key_here | key_itself)
    says("one in use stays", plan_of("item in use", new=no_key, in_use=["key"]), drop=key_here, conflicts=[("item", "key", "", vp.IN_USE)])


def items_in_rooms():
    print("e) items in rooms")
    key_here = {u for u in units() if u[0] == "room_item"}

    def lay(where, item, quantity=1, **more):
        def change(world):
            entries = room(world, where).setdefault("items", [])
            entries[:] = [e for e in entries if e["item_id"] != item] + ([{"item_id": item, "quantity": quantity, **more}] if quantity else [])
        return change

    no_entry = lay("hall", "key", 0)
    spot = [{"at": [1, 1]}, {"at": [2, 2]}]
    says("a new entry", plan_of("new entry", new=lay("shed", "key", 3)), set={
        ("room_item", "P/shed/key", ""): True, ("room_item", "P/shed/key", "quantity"): 3})
    says("as it was laid: goes", plan_of("entry gone", new=no_entry), drop=key_here)
    for label, change in (("one was taken", lay("hall", "key", 1, anchors=spot[:1])), ("one lies elsewhere", lay("hall", "key", 2, anchors=[spot[0], {"at": [3, 1]}]))):
        plan = plan_of(label, new=no_entry, variant=change)
        says(f"{label}: stays", plan)
        check("... and B forgets it", (set(plan.base), set(plan.base.values())), (key_here, {None}))
    says("with an own note: a conflict", plan_of("own note", new=no_entry, variant=lay("hall", "key", 2, anchors=spot, note="shiny")),
         conflicts=[("room_item", "P/hall/key", "", GONE)])
    says("picked up", plan_of("picked up", variant=no_entry), base={})
    says("picked up, changed in the base", plan_of("picked up, more", variant=no_entry, new=lay("hall", "key", 5, note="old")), base={})
    says("laid down in the shed", plan_of("laid down", variant=lay("shed", "key", 1)), base={})
    says("laid down where the base puts one", plan_of("laid down there", variant=lay("shed", "key", 1), new=lay("shed", "key", 2, note="base")), base={})
    says("more of them in the base", plan_of("quantity", new=lay("hall", "key", 9, anchors=[])), base={})
    # carried out by hand: the sync moves the piece into another room, which join does not know
    rid = vp.make_plan(units(), vp.Wanted(units(every(without_room("shed"), no_key)), set()), units(lay("shed", "key", 1)), set())
    check("a player's piece keeps no room", [c[:3] + (c.reason,) for c in rid.conflicts], [("item", "key", "", GONE)])
    check("... the shed goes with it", ("room", "P/shed", "") in rid.drop and ("room_item", "P/shed/key", "") in rid.drop)


def own_frames():
    print("f) own frames")

    def screen(**changes):
        return lambda w: w["lamp"]["model_variants"][1]["screen"].update(changes)

    def model(version):
        return lambda w: w["files"].update({"props/lamp/model-v2_1.glb": file("model", version)})

    frames, size, mesh = ((*SCREEN_B, f) for f in ("screen.frames", "screen.size_m", "#files"))
    own_frames = screen(frames=[{"text": "SHUT"}])
    larger = every(screen(size_m=[2, 1]), model(2))
    says("size taken, model not", plan_of("own frames", new=larger, variant=own_frames), set={size: [2, 1]}, base={size: [2, 1]}, own=[frames], stale=[SCREEN_B])
    rendered = plan_of("own frames and model", new=larger, variant=every(own_frames, model(7)))
    says("... with an own model", rendered, set={size: [2, 1]}, own=[frames], stale=[SCREEN_B], base={size: [2, 1], mesh: units(larger)[mesh]})
    says("own frames, the base only made its model anew", plan_of("own frames, new model", new=model(2), variant=every(own_frames, model(7))), own=[frames],
         base={mesh: units(model(2))[mesh]})
    both = plan_of("other frames in the base", new=every(screen(frames=[{"text": "SALE"}, {"text": "NOW"}]), model(2)), variant=every(own_frames, model(7)))
    says("other frames there: one conflict, and the model stays", both, conflicts=[(*frames, BOTH)], base={mesh: units(model(2))[mesh]})
    def hologram(w):
        entry = w["lamp"]["model_variants"][1]
        del entry["screen"]
        entry["hologram"] = {"source": {"glyph": "bowl"}, "size_m": [1, 1]}
    turned = every(hologram, model(2))
    says("a hologram there: one conflict, nothing is mixed", plan_of("a hologram there", new=turned, variant=every(own_frames, model(7))),
         conflicts=[(*SCREEN_B, "#mode", BOTH)], base={mesh: units(turned)[mesh]})
    says("own frames and nothing new", plan_of("own frames alone", variant=every(own_frames, model(7))), own=[frames, mesh], base={})
    says("an own name takes the model", plan_of("own name", new=model(2), variant=lambda w: w["lamp"]["model_variants"][1].update(name="mine")),
         set={mesh: units(model(2))[mesh]}, own=[(*SCREEN_B, "name")])
    says("an own model alone: a conflict", plan_of("own model", new=model(2), variant=model(7)), conflicts=[(*mesh, BOTH)])
    says("the same frames by now", plan_of("same frames", new=every(own_frames, model(2)), variant=own_frames), set={mesh: units(model(2))[mesh]})


def picks():
    print("g) picks")

    def shows(position):
        return lambda w: w["world_props"][0].update(variant=position)

    def switched(index, on=False):
        return lambda w: w["lamp"]["model_variants"][index].update(active=on)

    pick = ("world_prop", "w1", "variant")
    says("the base switches off what V shows", plan_of("own pick", new=every(switched(1), lambda w: w["lamp"].update(name="Light")), variant=shows(1)),
         own=[pick], conflicts=[(*pick, vp.IN_USE)], base={})
    says("... and shows it itself no more", plan_of("own pick, base too", new=switched(1), variant=shows(1), base=None), own=[pick], conflicts=[(*pick, vp.IN_USE)])
    says("V switched off what the base shows now", plan_of("base pick", new=shows(2), variant=switched(2)), own=[("prop_variant", f"lamp/{C}", "active")],
         conflicts=[(*pick, BOTH)], base={})
    says("... and switches off what V goes on showing: the lamp waits too", plan_of(
        "two lost picks", new=every(switched(0), shows(1)), variant=switched(2)), own=[("prop_variant", f"lamp/{C}", "active")],
        conflicts=[(*pick, BOTH)], set={("placement", "P/hall/l1", "variant"): B})
    resized = lambda w: w["lamp"]["model_variants"][1]["screen"].update(size_m=[2, 1])  # noqa: E731
    own_screen = lambda w: (w["lamp"]["model_variants"][1]["screen"].update(frames=[{"text": "SHUT"}]),  # noqa: E731
                            w["files"].update({"props/lamp/model-v2_1.glb": file("model", 7)}))
    says("a description that waits makes no model stale", plan_of(
        "stale taken back", new=every(resized, switched(2)), variant=every(own_screen, shows(2))),
        own=[pick, (*SCREEN_B, "screen.frames"), (*SCREEN_B, "#files")], conflicts=[(*pick, vp.IN_USE)], base={})
    second = {"id": "w2", "prop_id": "lamp", "x": 1.0, "z": 1.0, "variant": 2}
    newcomer = plan_of("new, cannot show it", new=lambda w: w["world_props"].append(dict(second)), variant=switched(2))
    check("a new one comes without", ([c[:3] + (c.reason,) for c in newcomer.conflicts], ("world_prop", "w2", "") in newcomer.set,
                                      ("world_prop", "w2", "variant") in newcomer.base), ([("world_prop", "w2", "variant", BOTH)], True, False))
    prop = ("world_prop", "w1", "prop_id")

    def table_there(world):
        world["world_props"][0].update(prop_id="table", variant=0)

    says("another prop with its variant", plan_of("prop swapped", new=table_there), set={prop: "table", pick: T}, base={prop: "table", pick: T})
    says("... where V shows another variant: one conflict", plan_of("prop swapped, own pick", new=table_there, variant=shows(1)), conflicts=[(*prop, BOTH)], base={})
    says("... whose model V does not have: neither", plan_of(
        "prop swapped, no model", new=table_there, variant=lambda w: w["props"]["table"]["model_variants"][0].update(seasons=["Winter"])),
        own=[("prop_variant", f"table/{T}", "seasons")], conflicts=[(*pick, BOTH)], base={})

    def table_instead(world):
        """The table stands where the lamp was, and there is no lamp any more."""
        table_there(world)
        room(world, "hall")["layout"]["props"].pop()
        world["lamp"] = None
        world["files"] = {p: e for p, e in world["files"].items() if "/lamp/" not in p}

    kept_lamp = plan_of("prop swapped, the old one deleted", new=table_instead,
                        variant=lambda w: w["props"]["table"]["model_variants"][0].update(seasons=["Winter"]))
    says("what stays because of that keeps its prop", kept_lamp, own=[("prop_variant", f"table/{T}", "seasons")],
         conflicts=[(*pick, BOTH), ("prop", "lamp", "", GONE)], drop={u for u in units() if u[1] == "P/hall/l1"})
    says("another order moves no pick", plan_of("order", new=lambda w: (w["lamp"]["model_variants"].reverse(), shows(2)(w), room(w, "hall")["layout"]["props"][1].update(variant=2)),
                                                variant=shows(1)), own=[pick], set={("prop", "lamp", "model_variants.#order"): [C, B, A]})

    def no_second(world):
        world["lamp"]["model_variants"].pop(1)
        world["files"].pop("props/lamp/model-v2_1.glb")

    says("a deleted variant that V shows", plan_of("pick deleted", new=no_second, variant=shows(1)), own=[pick], conflicts=[(*SCREEN_B, "", GONE)])


def orders():
    print("h) orders")

    def between(world):
        world["place"]["rooms"].insert(1, {"id": "middle", "name": "Middle"})

    b, n, v = units(), units(between), units(with_attic)
    _, after = carried_out(vp.make_plan(b, vp.Wanted(n, set()), v, set()), b, v)
    plan_of("order of rooms", new=between, variant=with_attic)
    check("the new room is where the base has it", after["place", "P", "rooms.#order"], ["hall", "middle", "shed", "attic"])

    def attic_at(position):
        return lambda w: w["place"]["rooms"].insert(position, copy.deepcopy(ATTIC))

    rooms = ("place", "P", "rooms.#order")
    for label, position, want in (("behind the hall", 1, ["hall", "attic", "middle", "shed"]), ("first", 0, ["attic", "hall", "middle", "shed"])):
        says(f"an own room {label} stays there", plan_of(f"own room {label}", new=between, variant=attic_at(position)), added=[("room", "P/attic")],
             set={**{u: v for u, v in units(between).items() if u[1] == "P/middle"}, rooms: want})


    b, v = (units(attic_at(0)) for _ in range(2))
    for label, n, want in (("the attic goes", units(), None), ("... and is there again behind the hall", units(attic_at(1)), ["hall", "attic", "shed"])):
        plan = vp.make_plan(b, vp.Wanted(n, set()), v, set())
        b, v = carried_out(plan, b, v)
        again = vp.make_plan(b, vp.Wanted(n, set()), v, set())
        check(f"{label}: nobody changed the order here, so it is no conflict, and settled", (plan.conflicts, again.conflicts, again.empty), ([], [], True))
        if want:
            check("... it is where the base has it", v[rooms], want)


def board(text, color, version, size=(2, 1), **mine):
    """The table is a screen that shows this text, built, and then changed by hand."""
    from PIL import Image
    from app.core import motion_mesh, motion_props, sign_props
    spec = motion_props.check_screen({"size_m": list(size), "frames": [{"text": text}]})
    made = motion_mesh.build_screen(spec, [Image.new("RGB", (4, 4), color)])
    entry = {"stem": "model", "uid": T, "screen": spec, "motion": {"kind": "screen", "frames": 1, "colors": made["colors"]}, **made["dims"],
             "light": sign_props.final_light(spec, made["light"])}

    def change(world):
        changed = {k: v for k, v in {**entry, **{k: v(entry[k]) if callable(v) else v for k, v in mine.items()}}.items() if v is not None}
        world["props"]["table"]["model_variants"][0] = changed
        world["files"]["props/table/model_1.glb"] = file("props/table/model_1.glb", version)
    return change


def size_of(some):
    """Width, depth and height of the table as they would be stored."""
    entry = vu.join(some).documents["props/table/sidecar.json"]["model_variants"][0]
    return [entry.get(name) for name in ("width_m", "depth_m", "height_m")]


def by_hand():
    from app.core import variant_sync
    print("m) a light or a size set by hand")
    files, one = ("prop_variant", f"table/{T}", "#files"), ("prop_variant", f"table/{T}")
    old, new = board("OPEN", "#ff0000", 1), board("SALE", "#00ff00", 2)
    dimmed = {"light": lambda light: {**light, "intensity": 0.5}}
    for label, mine, own in (("dimmed", dimmed, ["#light"]), ("switched off", {"light": None}, ["#light"]), ("5 m wide", {"width_m": 5.0}, ["depth_m", "height_m", "width_m"])):
        here = units(board("OPEN", "#ff0000", 1, **mine))
        plan = plan_of(f"{label}, the base unchanged", base=old, new=old, variant=here)
        check(f"{label}: that is the variant's own, the model is not", (sorted(u[2] for u in plan.own), plan.empty, plan.conflicts, plan.stale_media), (own, True, [], []))
        plan = plan_of(f"{label}, new frames and their model", base=old, new=new, variant=here)
        _, after = carried_out(plan, units(old), here)
        check(f"{label}: the base's model comes, no conflict, nothing out of date", (after[files]["files"], plan.conflicts, plan.stale_media), (units(new)[files]["files"], [], []))
        check(f"{label}: and what was set stays", {u[2]: after.get(u) for u in after if u[:2] == one and u[2] in own}, {field: here[(*one, field)] for field in own})


    def by_hand_too(width, depth, height, **more):
        return board("OPEN", "#ff0000", 1, width_m=width, depth_m=depth, height_m=height, **more)
    as_built, hand = size_of(units(old)), by_hand_too(4.0, 1.0, 2.0)
    check("the size as built is whole", (as_built[0], None in as_built), (2.0, False))
    for label, new_one in (("", old), (", with a new model", new)):
        plan = plan_of(f"set in the base, as built again{label}", base=hand, new=new_one, variant=hand)
        _, after = carried_out(plan, units(hand), units(hand))
        check("... it has the size as built", (size_of(after), plan.conflicts), (as_built, []))
        changed = [e["fields"] for e in variant_sync.items_of(plan, units(hand), units(new_one)) if e["change"] == "changed"]
        check("... the preview names a model only when there is another", ["#files" in fields for fields in changed], [bool(label)])
        plan = plan_of(f"the same, another depth here{label}", base=hand, new=new_one, variant=by_hand_too(4.0, 3.0, 2.0))
        _, after = carried_out(plan, units(hand), units(by_hand_too(4.0, 3.0, 2.0)))
        check("... one conflict, and the size stays whole", ([c[:2] for c in plan.conflicts], size_of(after)), ([one], [4.0, 3.0, 2.0]))
    plain = lambda *names: lambda w: w["props"]["table"]["model_variants"][0].update({name: 1.0 for name in names})  # noqa: E731
    plan = plan_of("a plain prop loses its width", base=plain("width_m", "depth_m", "height_m"), new=plain("depth_m", "height_m"), variant=plain("width_m", "depth_m", "height_m"))
    check("... and that is all", (files in plan.set, (*one, "width_m") in plan.drop), (False, True))
    for version in (7, 1):
        ours = board("SHUT", "#ff0000", version, width_m=4.0, depth_m=1.0, height_m=2.0)
        plan = plan_of(f"another size in the base, the variant keeps model {version}", base=hand, new=board("OPEN", "#ff0000", 2, size=(3, 2)), variant=ours)
        after = carried_out(plan, units(hand), units(ours))[1]
        check("... it has the size of the model it keeps", (after[files]["files"], size_of(after), plan.conflicts, plan.stale_media), (units(ours)[files]["files"], as_built, [], [one]))
    plan = plan_of("as built here, a new model in the base with the size set by hand", base=hand, variant=old, new=board("SALE", "#00ff00", 2, width_m=4.0, depth_m=1.0, height_m=2.0))
    check("... the size as built stays", size_of(carried_out(plan, units(hand), units(old))[1]), as_built)
    plan = plan_of("as built once, set on both sides", base=old, new=by_hand_too(4.0, 1.0, 2.0), variant=by_hand_too(5.0, 1.0, 2.0))
    check("... only the width is a conflict", [c[2] for c in plan.conflicts], ["width_m"])
    dark = board("OPEN", "#ff0000", 1, **dimmed)
    plan = plan_of("a light dimmed in the base, as built again", base=dark, new=old, variant=dark)
    after = carried_out(plan, units(dark), units(dark))[1]
    check("... it has the light as built", after[files]["built"].get("light"), units(old)[files]["built"]["light"])


def held_things(tmp):
    print("i) held")
    rule = ("rule", "r1")
    says("a held rule does not go", plan_of("held rule", new=no_rule, waiting=[rule]), base={})
    says("... nor an own one of it", plan_of("held rule, own", new=no_rule, waiting=[rule], variant=lambda w: w["rules"][0]["meta"].update(text="Open")),
         own=[(*rule, "text")])
    says("without the word it would go", plan_of("deleted rule", new=no_rule), drop={u for u in units() if u[0] == "rule"})
    held_world(tmp / "held")


def caches():
    print("j) a cache")
    door_file = "door_models/0123456789abcdef/model.glb"
    with_door = lambda w: w["files"].update({door_file: file(door_file)})  # noqa: E731
    model_of = ("door_model", "0123456789abcdef")
    says("a new one is taken", plan_of("new door", new=with_door), set={(*model_of, ""): True, (*model_of, "#files"): {"files": {door_file: file(door_file)}}})
    says("a missing one says nothing", plan_of("door swept here", base=with_door, new=with_door), base={})
    says("one gone in the base drops nothing", plan_of("door swept there", base=with_door, variant=with_door),
         base={(*model_of, ""): None, (*model_of, "#files"): None})
    says("both have it", plan_of("door in both", new=with_door, variant=with_door))
    says("an own one is not named", plan_of("own door model", variant=with_door), base={})


def real_export(tmp):
    print("k) a real world")
    real_world(tmp / "world")


def numbers():
    print("l) the numbers")

    def base_side(world):
        with_attic(world)                       # new: a room with a table
        no_rule(world)                          # deleted
        rename("N")(world)                      # conflict
        world["lamp"].update(name="Light")      # changed

    def variant_side(world):
        rename("V")(world)
        without_room("shed")(world)             # hidden
        world["world_props"].append({"id": "mine", "prop_id": "table", "x": 0.0, "z": 0.0})     # only here
        world["items"][0].update(name="Latchkey")       # own

    plan = plan_of("one of each", new=base_side, variant=variant_side)
    # the place P is touched too: its order of rooms names the attic
    check("one of each", plan.counts(), {"new": 1, "changed": 2, "deleted": 1, "conflicts": 1, "own": 1, "only_here": 1, "hidden": 1, "parked": 0})


def on_disk(root, files):
    """Write files (path -> bytes or JSON value); returns their entries."""
    out = {}
    for path, content in files.items():
        data = content if isinstance(content, bytes) else json.dumps(content).encode()
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)
        out[path] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return out


def held_world(folder):
    """An export by hand, whose rule r2 and item coat wait for Ann, and whose prop shows a picture of her."""
    def slot(address):
        return {"picture": {"image_url": address}}

    def sidecar(**slots):
        return {"name": "Frame", "model_variants": [{"stem": "model", "uid": A, "active": True, "slot_values": slots}]}

    files = on_disk(folder, {"props/frame/sidecar.json": sidecar(a=slot("/characters/Ann/images/1.png"), b=slot("/world/P/1.png")),
                             "props/frame/model_1.glb": b"mesh", "items/coat/image.png": b"coat"})
    blobs = folder / "blobs"
    blobs.mkdir()
    for path, info in files.items():
        shutil.copy(folder / path, blobs / info["sha256"])
    manifest = {
        "tables": {"rules": [{"id": i, "meta": json.dumps({"text": i})} for i in ("r1", "r2")], "items": [{"id": "coat", "name": "Coat"}, {"id": "cup", "name": "Cup"}],
                   "quest_templates": [{"id": "q1", "title": "Find Ann"}]},
        "config": {}, "world_setup": {}, "walk_bounds": None, "settings": {}, "files": files,
        "held_items": {"coat": ["Ann"]}, "held_rules": {"r2": ["Ann"]}, "held_quests": {"q1": ["Ann"]}, "held_props": {"frame": ["Ann"]}}
    got = vp.wanted(manifest, blobs)
    check("what waits", got.held, {("item", "coat"), ("rule", "r2"), ("quest", "q1")})
    check("... is not wanted, with its files", sorted({u[:2] for u in got.units}), [
        ("item", "cup"), ("prop", "frame"), ("prop_variant", f"frame/{A}"), ("rule", "r1")])
    check("the picture of a held character is not there", {u[2]: v for u, v in got.units.items() if "slot_values" in u[2]},
          {"slot_values.b.picture.image_url": "/world/P/1.png"})
    # a variant that has what the base holds back now
    earlier = vp.wanted({**manifest, "held_items": {}, "held_rules": {}, "held_quests": {}}, blobs).units
    waits = vp.make_plan(earlier, got, earlier, set())
    check("what the variant has of it stays", (waits.empty, waits.conflicts), (True, []))
    free = vp.wanted({**manifest, "held_items": {}, "held_rules": {}, "held_quests": {}, "held_props": {}}, blobs).units
    check("without holding, all of it", len({u[:2] for u in free}), 7)
    check("... with the picture", sum("slot_values" in u[2] for u in free), 2)
    blob = blobs / files["props/frame/sidecar.json"]["sha256"]
    blob.write_bytes(b"{}")
    try:
        vp.wanted(manifest, blobs)
        check("a damaged blob is refused", False)
    except ValueError:
        check("a damaged blob is refused", True)
    blob.unlink()
    try:
        vp.wanted(manifest, blobs)
        check("a missing blob is told", False)
    except FileNotFoundError:
        check("a missing blob is told", True)


def real_world(root):
    from app.core import paths
    root.mkdir()
    paths.init(root)
    from app.core import build_export
    from app.core.db import get_connection, init_schema, transaction
    from app.models.world import upsert_location
    init_schema()
    world = small_world()
    room = world["place"]["rooms"][0]
    room["layout"]["props"].append({"id": "q1", "prop_id": "table", "at": [2, 2], "origin": "play"})
    if not upsert_location(world["place"], sync_world=False):
        raise SystemExit("the place was not written")
    stamps = {"created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00"}
    with transaction() as conn:
        for table, record in (("items", {"id": "key", "name": "Key", **stamps}),
                              ("items", {"id": "loot", "name": "Loot", "meta": '{"origin": "play"}', **stamps}),
                              ("world_props", {"id": "w1", "prop_id": "lamp", "x": 9.0, "z": 9.0, "variant": 1, **stamps}),
                              ("rules", {"id": "r1", "text": "Closed", "category": "block", "meta": '{"text": "Closed"}'})):
            conn.execute(f"INSERT INTO {table} ({', '.join(record)}) VALUES ({', '.join('?' * len(record))})", list(record.values()))
    on_disk(root, {**{path: path.encode() for path in world["files"]}, "props/lamp/sidecar.json": world["lamp"],
                   "props/lamp/model-v2_1.json": {"source_file": "source-v2.png"}, "props/table/sidecar.json": world["props"]["table"],
                   "props/broken/sidecar.json": b"[1]", "world_gallery/P/prompts.json": {"1.png": "a hall"},
                   "config.json": {"memory": {"days": 3}}, "world_setup.json": {"description": "A valley"}})
    build_export.write_export()
    manifest = build_export.read_current(root)
    new = vp.wanted(manifest, root / "build_export" / "blobs")
    wanted = new.units
    here = vp.current(get_connection(), root)
    check("the export says what the world is", same_everywhere(wanted, here), [])
    check("what play made is in neither", [u for u in {**wanted, **here} if u[1] in ("loot", "P/hall/q1")], [])
    check("no transaction is left open", get_connection().in_transaction, False)
    check("the plan of the three is empty", vp.make_plan(wanted, new, here, set()).empty)
    first = vp.make_plan({}, new, {}, set())
    check("into nothing: everything", (first.set, first.base, first.drop, first.conflicts), (wanted, wanted, set(), []))
    with transaction() as conn:
        check("the same inside a transaction", same_everywhere(vp.current(conn, root), here), [])
        check("... which stays open", conn.in_transaction)
    cache = root / ".variant" / "hashes.json"
    # a file made less than two seconds ago is not remembered: make them old and read again
    import os
    import time
    import app.core.build_state as build_state
    build_state._FRESH_NS, fresh = -1, build_state._FRESH_NS
    vp.current(get_connection(), root)
    build_state._FRESH_NS = fresh
    known = json.loads(cache.read_text())
    check("the hashes are remembered", sorted(known), sorted(p for p in manifest["files"] if not p.endswith(".json")))
    known["world_gallery/P/1.png"]["sha256"] = "remembered"
    cache.write_text(json.dumps(known))
    image = ("gallery_image", "P/1.png", "#image")
    check("... and believed", vp.current(get_connection(), root)[image]["file"]["sha256"], "remembered")
    later = time.time_ns() + 5_000_000_000
    os.utime(root / "world_gallery/P/1.png", ns=(later, later))
    check("a file that looks different is read again", vp.current(get_connection(), root)[image], here[image])


def main():
    tmp = Path(tempfile.mkdtemp(prefix="variant-plan-"))
    try:
        the_table()
        objects_come_and_hide()
        same_ids()
        deletions()
        items_in_rooms()
        own_frames()
        picks()
        orders()
        by_hand()
        held_things(tmp)
        caches()
        real_export(tmp)
        numbers()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nall checks passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
