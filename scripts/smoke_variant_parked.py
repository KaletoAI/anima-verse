#!/usr/bin/env python3
"""Smoke: what stood in a room the base deleted is parked (app/core/variant_plan.py, variant_parked.py, and its place in a sync and an undo).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_parked.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4.

THE PLAN, on the small world of smoke_variant_plan.py: place P with hall (table t1, lamp l1 on it) and shed, a rule about P, props table and lamp, world
prop w1 (a lamp). Expected from the rule "a root the base deleted goes when all that holds it is loose additions, and those are parked":

  the base deleted ...   the variant has in it ...             result
  the hall               lamp l9                               hall goes, l9 parked, in no other list; counts: deleted 1, parked 1, only_here 0
  the hall               light g9                              the same
  the hall               l9, and t1 moved                      conflict on the hall, l9 is only here, nothing parked
  the hall               l9, and a marker                      the same
  the hall               l9, and an own door in the shed to it the same
  place P                l9                                    P goes, l9 parked
  the hall               cup on an own table                   both parked; the same for a cup on t1, which goes
  the hall and the lamp  l9                                    hall goes, l9 parked; the prop lamp stays, "parked", and can only be kept
  ... the next time      nothing, but l9 is parked             the lamp still stays, for the same reason; when nothing is parked any more it goes
  the lamp's variant B   nothing, but a lamp is parked         B stays: a parked entry shows a variant by its position
  the hall and the lamp  l9, and the lamp has a name here      the lamp stays as "parked": taking the base's side could not go through
  the hall               l9, park=False                        as for any addition: the hall is a conflict, l9 only here
  the hall               l9 and t1 moved, "take the base"      hall and l9 go, nothing is parked

THE WORLD, base and variant as in smoke_variant_sync.py. Hall: 6 x 4 m at (0, 0). The base has a loft in P besides, a U of 6 x 4 m at (10, 5): a strip 1 m deep
in the north and two legs 1 m wide. In the shed the variant has lamp l9 (yaw 90, 0.5 m up, on nothing) and light g9 ("Glow", 2 m up); l9 carries a key no unit
knows. The base deletes the shed.
a) After the sync two rows wait, named "Lamp" and "Glow", from ["Place", "Shed"], with the entries as they were stored. The shed is gone, no conflict. The
   preview had them in the list "parked". A second sync writes nothing and leaves the rows. No job was started, no row says prompt_changed.
b) l9 into the hall: the middle of the rectangle, (3, 2); id, yaw and height stay. The composed scene has it there. It waits no more; once more is refused.
c) l9 into the loft: the centre of the U, (3, 1.5), lies in its notch, so half way down in the first leg: (0.5, 2). In the frame of the place (10.5, 7).
   The loft has a lamp l9 already: a new id, and both stand there.
d) g9 into a room with 40 lights: refused, still parked, the 40 are the same. Into a room or place that is not there, or a room without a floor plan: refused.
   Onto the ground, whose boundary is (-20, -20) to (40, 20): (10, 0).
e) Deleting: gone from the list, once.
f) Undo right after the sync: every unit as before, no row left. After l9 was set down in the hall: shed and g9 are back, l9 stands in the hall only. After l9 was
   deleted, also when that happens while the undo is on its way: shed and g9 are back, l9 is not, and the undo names nothing as kept. After an
   admin deleted P: nothing can come back, both still wait, and the undo names the shed and both as kept.
g) The process of a sync ends after its commit, before the first file is renamed: recover() finishes it and both rows are there, whole. It ends before
   the commit: no row.
h) The lamp has variants "one" and "two" in the base; in the variant, l1 in the hall and l9 in the shed show position 1, "two". One export of the base puts
   "two" first and deletes the shed. l9 is set down in the loft: both show position 0, which is "two", in the scene as well. A second sync writes nothing.
   With "two" taken out of the variant's prop before: l9 stands in the loft with the default model, "one", without a variant, and the answer says other_variant.
i) The process ends between the write of the world and that of the row: l9 stands in the hall, and is on no list; setting it down or deleting it again is
   refused, the hall has it once. An undo as the first thing after such an end: shed and g9 are back, l9 stands in the hall only.
   It ends before the write of the world: l9 is still parked, and goes into the loft, once.
   When the world was not written (the process ended and the list was asked for, the writer raised, or it lost the object), an unrelated lamp that is called l9
   later says nothing about the parked one: both still wait. When the writer raised after it wrote, l9 stands there and waits no more.
   l9 is set down in the loft and the process ends before the row is written; then the base deletes the loft. The sync parks l9 of the loft, and the old
   row is "placed": l9 waits once.
j) In the shed table t9 at (1, 1), turned by 90; on it tray t8 at (0.2, 0), not turned; on that cup c9 at (0.1, 0.1), turned by 10. A turn by 90 takes (x, z)
   to (z, -x). The tray is set down in the hall, then the undo: c9 on t9 at (0.2 + 0.1, 0 + 0.1) = (0.3, 0.1), turned by 10. Table deleted and tray set down, then
   the undo: c9 on nothing at (1 + 0.1, 1 - 0.3) = (1.1, 0.7), turned by 100. The undo names nothing as kept, and no row waits.
k) Setting something down writes that and nothing else. In the base table t1 stands at x 3.0999999999999996, and the hall has a door without a sill, both as an older program
   stored them; the editor would make 3.1 and a sill of 0 of it. Both sides rename the hall, the base deletes the shed. After l9 was set down in the hall the variant has no own version,
   the conflict has the mark it had, and door and table are stored as before. Then the base moves t1 to (2, 2), and the variant follows.
l) The process ends as in i), after the world was written; the server starts (settle_recovered) and an admin deletes l9 in the floor plan: it is on no list, only g9 waits.
m) The prop lamp is deleted while l9 waits: setting it down is refused, and l9 can still be deleted.
n) The stored room does not have l9 under the id the units have (invented; no way there is known): the sync is refused with l9's name, nothing is written, and the next one parks it.
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_crash as crash  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402

check = worlds.check
LAMP = {"id": "l9", "prop_id": "lamp", "at": [1.0, 1.0], "yaw": 90, "offset_y": 0.5, "zz_unknown": "stays"}
LIGHT = {"id": "g9", "at": [2.0, 1.0], "height_m": 2.0, "label": "Glow", "color": "#ff8800", "intensity": 1.0, "range_m": 4.0}


# --- the plan ----------------------------------------------------------------------------------------------------------

def the_plan():
    import smoke_variant_plan as plans      # not above: a recover() must run without what this loads
    from app.core import variant_decide as vd, variant_plan as vp
    from app.core.variant_units import Joined
    print("the plan")
    units, put, every, without = plans.units, plans.put, plans.every, plans.without_room("hall")
    lamp, parked = put("hall", id="l9", prop_id="lamp", at=[3, 2]), [("placement", "P/hall/l9")]
    moved = lambda w: plans.room(w, "hall")["layout"]["props"][0].update(at=[3, 3])  # noqa: E731

    def said(new, variant, **more):
        plan = vp.make_plan(units(), vp.Wanted(units(new), frozenset()), units(variant), frozenset(), **more)
        return plan, (("room", "P/hall", "") in plan.drop, plan.parked, plan.added, [c[:3] + (c.reason,) for c in plan.conflicts])

    plan, got = said(without, lamp)
    check("a lamp: parked, and in no other list", got, (True, parked, [], []))
    check("... what goes names the lamp too", {u for u in units(lamp) if u[1] == "P/hall/l9"} <= plan.drop)
    check("... counted once", {k: v for k, v in plan.counts().items() if v}, {"deleted": 1, "parked": 1})
    light = lambda w: plans.room(w, "hall")["layout"].update(lights=[dict(LIGHT)])  # noqa: E731
    check("a light", said(without, light)[1], (True, [("room_light", "P/hall/g9")], [], []))
    stays = (False, [], parked, [("room", "P/hall", "", vp.DELETED)])
    check("a moved table keeps the room", said(without, every(lamp, moved))[1], stays)
    marker = lambda w: plans.room(w, "hall")["layout"].update(markers=[{"id": "m9", "group": "seat", "at": [1, 1]}])  # noqa: E731
    check("an own marker does", said(without, every(lamp, marker))[1], (False, [], [*parked, ("marker", "P/hall/m9")], stays[3]))
    door = lambda w: plans.room(w, "shed")["layout"].update(openings=[{"edge": 0, "at": 0.5, "type": "door", "to": "hall"}])  # noqa: E731
    check("an own door to it does", said(without, every(lamp, door))[1], stays)
    check("a whole place", said(every(plans.no_place, plans.no_rule), lamp)[1], (True, parked, [], []))
    cup = put("hall", id="c9", prop_id="lamp", at=[0, 0], on="t9")
    check("a cup on an own table", said(without, every(put("hall", id="t9", prop_id="table", at=[3, 2]), cup))[1],
          (True, [("placement", "P/hall/t9"), ("placement", "P/hall/c9")], [], []))
    check("a cup on the base's table", said(without, put("hall", id="c9", prop_id="lamp", at=[0, 0], on="t1"))[1], (True, [("placement", "P/hall/c9")], [], []))
    check("without parking", said(without, lamp, park=False)[1], stays)

    def no_lamp(world):
        without(world)
        world["world_props"] = []
        world["lamp"] = None
        world["files"] = {p: e for p, e in world["files"].items() if "/lamp/" not in p}

    waits = [("prop", "lamp", "", vp.PARKED)]
    plan, got = said(no_lamp, lamp)
    check("its prop is deleted as well: it stays", got, (True, parked, [], waits))
    check("... and can only be kept", vd.choices(plan, "conflict", ("prop", "lamp")), ("variant",))
    b, v = plans.carried_out(plan, units(), units(lamp))
    new = vp.Wanted(units(no_lamp), frozenset())
    again = vp.make_plan(b, new, v, frozenset(), frozenset({"lamp"}))
    check("... the next time as well", (again.empty, [c[:3] + (c.reason,) for c in again.conflicts]), (True, waits))
    after = vp.make_plan(b, new, v, frozenset())
    check("... and goes when nothing is parked", (after.conflicts, ("prop", "lamp", "") in after.drop), ([], True))
    named = said(no_lamp, every(lamp, lambda w: w["lamp"].update(name="Torch")))[1]
    check("... and with a name of its own", named, (True, parked, [], waits))

    def no_second(world):
        world["lamp"]["model_variants"].pop(1)
        world["files"].pop("props/lamp/model-v2_1.glb")

    plan = said(no_second, None, parked_props=frozenset({"lamp"}))[0]
    check("a variant of a parked prop stays", ([c[:3] + (c.reason,) for c in plan.conflicts], ("prop_variant", f"lamp/{plans.B}", "") in plan.drop), ([(*plans.SCREEN_B, "", vp.PARKED)], False))

    here = vp.World(units(every(lamp, moved)), Joined(), {}, frozenset())
    new = vp.Wanted(units(without), frozenset())
    plan, states = vp.make_plan(units(), new, here.units, frozenset()), vd.States(units(), new, here.units)
    decision = vd.Decision("conflict", "room", "P/hall", "base", vd.mark(vd.about(plan, "conflict", ("room", "P/hall")), states))
    decided = vd.decide(units(), new, here, [decision])
    check("take the base: the lamp goes with the room, unparked", (decided.plan.parked, decided.open, decided.plan.conflicts, {u[:2] for u in decided.plan.drop} >= {("room", "P/hall"), *parked}),
          ([], [], [], True))


# --- inside a world: every function here runs in a process of its own ---------------------------------------------------

def make_lofty(root):
    from app.models import world
    worlds.make_base(root)
    place = world.get_location_by_id("P")
    place["map3d"] = {"boundary": [[-20, -20], [40, -20], [40, 20], [-20, 20]]}
    place["rooms"].append({"id": "p-loft-1", "name": "Loft", "layout": {
        "x": 10, "y": 5, "w": 6, "d": 4, "outline": [[0, 0], [6, 0], [6, 4], [5, 4], [5, 1], [1, 1], [1, 4], [0, 4]]}})
    place["rooms"].append({"id": "p-bare-1", "name": "Bare"})
    assert worlds.save(place)
    return worlds.write_export(root)


def furnish(root):
    from app.models import world
    place = world.get_location_by_id("P")
    shed = next(r for r in place["rooms"] if r["id"] == worlds.SHED)
    shed["layout"].update(props=[dict(LAMP)], lights=[dict(LIGHT)])
    assert worlds.save(place)


def no_shed(root):
    worlds.delete_shed(root)
    return worlds.write_export(root)


def take_over(root):
    from app.core import variant_page, variant_sync
    called = worlds.no_jobs()
    ahead = variant_page.look_ahead()
    result = variant_sync.sync()
    again = variant_sync.sync()
    return {"groups": [[g["change"], g["kind"], g["count"]] for g in ahead["groups"]], "shown": [r["name"] for r in variant_page.rows(ahead["token"], "parked")["rows"]],
            "counts": result["counts"], "again": again["written"], "called": called, "conflicts": variant_sync.preview()["counts"]["conflicts"]}


def waiting(root):
    from app.core import variant_parked
    return [{k: v for k, v in one.items() if k != "parked_at"} for one in variant_parked.waiting()]


def set_down(root, ident, place, room):
    from app.core import variant_parked
    from app.core.build_names import Refusal
    called = worlds.no_jobs()
    try:
        said = variant_parked.set_down(int(ident), place, room)
    except Refusal as e:
        said = [type(e).__name__, str(e)]
    assert not called, called
    return said


def set_down_dies(root, before):
    """l9 into the hall, by a process that ends ``before`` "world" or "row" is written; "loft": the row, and into the loft."""
    from app.core import variant_parked
    from app.models import world
    if before == "world":
        world.upsert_location = lambda *args, **more: os._exit(crash.DEAD)
    else:
        variant_parked._settle = lambda *args: os._exit(crash.DEAD)
    variant_parked.set_down(1, "P", "p-loft-1" if before == "loft" else worlds.HALL)
    return "survived"


def set_down_fails(root, how):
    """l9 into the hall, while the writer of the world "raises", "loses" the object without a word, or raises "after" it wrote."""
    from app.core import variant_parked
    from app.models import world
    write = world.upsert_location

    def fails(*args, **more):
        if how == "after":
            write(*args, **more)
        if how != "loses":
            raise OSError("no space")
    world.upsert_location = fails
    try:
        variant_parked.set_down(1, "P", worlds.HALL)
    except (OSError, variant_parked.NoSpot) as e:
        return type(e).__name__


def no_loft(root):
    from app.models import world
    place = world.get_location_by_id("P")
    place["rooms"] = [r for r in place["rooms"] if r["id"] != "p-loft-1"]
    assert worlds.save(place)
    return worlds.write_export(root)


def edit_hall(root, what, export=""):
    """Store something in the hall as it is said here, past the editor. "raw": as an older program did."""
    from app.models import world
    place = world.get_location_by_id("P")
    hall = next(r for r in place["rooms"] if r["id"] == worlds.HALL)
    table = next(e for e in hall["layout"]["props"] if e["id"] == "t1")
    if what == "raw":
        table["at"] = [3.0999999999999996, 1.0]
        hall["layout"]["openings"] = [{"edge": 0, "at": 0.5, "type": "door", "width_m": 0.9, "height_m": 2.0}]
    elif what == "move":
        table["at"] = [2, 2]
    else:
        hall["name"] = what
    assert worlds.save(place)
    return worlds.write_export(root) if export else None


def hall_now(root):
    """Table t1 and the doors as they are stored; the own versions; the conflicts with their marks."""
    from app.core import variant_page
    from app.models import world
    hall = next(r for r in world.get_location_by_id("P")["rooms"] if r["id"] == worlds.HALL)
    look = variant_page.look_ahead()
    listed = {change: variant_page.rows(look["token"], change)["rows"] for change in ("own", "conflict")}
    return [next(e["at"] for e in hall["layout"]["props"] if e["id"] == "t1"), hall["layout"].get("openings"), [r["id"] for r in listed["own"]],
            [[r["id"], r["fields"], r["mark"]] for r in listed["conflict"]]]


def boot(root):
    """What a server does once its services are up."""
    from app.core import variant_sync
    variant_sync.settle_recovered()


def take_away(root):
    """An admin deletes l9 in the floor plan."""
    from app.models import world
    place = world.get_location_by_id("P")
    for room in place["rooms"]:
        if (room.get("layout") or {}).get("props"):
            room["layout"]["props"] = [e for e in room["layout"]["props"] if e["id"] != "l9"]
    assert worlds.save(place)


def no_lamps(root):
    """The prop lamp is deleted, with everything that shows it."""
    from app.core import props
    from app.models import world, world_props
    place = world.get_location_by_id("P")
    for room in place["rooms"]:
        if (room.get("layout") or {}).get("props"):
            room["layout"]["props"] = [e for e in room["layout"]["props"] if e["prop_id"] != "lamp"]
    assert worlds.save(place)
    for one in world_props.list_world_props():
        if one["prop_id"] == "lamp":
            world_props.delete_world_prop(one["id"])
    props.delete_prop("lamp")
    return props.get_prop("lamp")


def sync_elsewhere(root):
    """The rows say another id than the units."""
    from app.core import variant_parked, variant_sync
    from app.core.build_names import Refusal
    read = variant_parked.details

    def details(*args):
        return json.loads(json.dumps(read(*args)).replace('"l9"', '"zz"'))
    variant_parked.details = details
    try:
        return variant_sync.sync()["counts"]
    except Refusal as e:
        return str(e)
    except Exception as e:  # noqa: BLE001 — what the smoke wants to see
        return type(e).__name__


def lamps(root, *numbers):
    worlds.lamp_variants(root, *numbers)


def show_two(root):
    """l1 and l9 show what is at position 1."""
    from app.models import world
    place = world.get_location_by_id("P")
    shown = [e for r in place["rooms"] for e in (r.get("layout") or {}).get("props") or () if e["id"] in ("l1", "l9")]
    assert len(shown) == 2
    for entry in shown:
        entry["variant"] = 1
    assert worlds.save(place)


def pile(root):
    """A cup on a tray on a table in the shed."""
    from app.models import world
    place = world.get_location_by_id("P")
    shed = next(r for r in place["rooms"] if r["id"] == worlds.SHED)
    shed["layout"].update(props=[{"id": "t9", "prop_id": "table", "at": [1.0, 1.0], "yaw": 90}, {"id": "t8", "prop_id": "table", "at": [0.2, 0.0], "yaw": 0, "on": "t9"},
                                 {"id": "c9", "prop_id": "lamp", "at": [0.1, 0.1], "yaw": 10, "on": "t8"}])
    assert worlds.save(place)


def shown_uids(root):
    """Placement -> the variant the scene shows."""
    from app.core import scene_recipe
    from app.models import world
    scene = scene_recipe.compose_scene(world.get_location_by_id("P"), plan_width_m=60.0)
    return {m["placement_id"]: m["variant_uid"][:4] for m in scene["models"] if m.get("id") == "lamp"}


def discard(root, ident):
    from app.core import variant_parked
    try:
        return variant_parked.discard(int(ident))
    except variant_parked.NotParked as e:
        return str(e)


def fill_room(root, room, what):
    """40 lights in a room, or a lamp called l9."""
    from app.models import world
    place = world.get_location_by_id("P")
    layout = next(r for r in place["rooms"] if r["id"] == room)["layout"]
    if what == "lights":
        layout["lights"] = [{**LIGHT, "id": f"n{i}"} for i in range(40)]
    else:
        layout["props"] = [worlds.placed("l9", "lamp", (0.5, 0.5))]
    assert worlds.save(place)


def rooms(root):
    """Room of P -> its placements and lights as they are stored."""
    from app.models import world
    place = world.get_location_by_id("P")
    return {r["id"]: [(r.get("layout") or {}).get(k) or [] for k in ("props", "lights")] for r in (place or {"rooms": []})["rooms"]}


def composed(root, ident):
    """Where the scene of P has this placement, per room: its spot in metres of the place, yaw, height, and whether that is inside the room's outline."""
    from app.core import scene_recipe
    from app.core.world_geometry import point_in_polygon
    from app.models import world
    scene = scene_recipe.compose_scene(world.get_location_by_id("P"), plan_width_m=60.0)
    outlines = {r["room_id"]: r["outline"] for r in scene["rooms"]}
    return {m["room_id"]: [m["anchor"], m["yaw_deg"], m["bottom_y"], point_in_polygon(*m["anchor"], outlines[m["room_id"]])]
            for m in scene["models"] if m.get("placement_id") == ident}


def delete_place(root):
    from app.models import world
    assert world.delete_location_row("P")


def undo(root, how=""):
    """``how`` "discarding": an admin deletes the first parked object while the undo is on its way."""
    from app.core import variant_apply, variant_parked, variant_undo
    copy = variant_apply.backup

    def meanwhile(folder, sync_id):
        variant_parked.discard(variant_parked.waiting()[0]["id"])
        return copy(folder, sync_id)
    if how:
        variant_apply.backup = meanwhile
    return variant_undo.undo()["kept"]


ROLES = {**worlds.ROLES, **{f.__name__: f for f in (make_lofty, furnish, no_shed, take_over, waiting, set_down, discard, fill_room, rooms, composed, delete_place, undo, set_down_dies, set_down_fails, no_loft, edit_hall, hall_now, boot, take_away, no_lamps, sync_elsewhere, lamps, show_two, pile, shown_uids)},
         "dies": crash.dies, "recover": crash.recover}


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, *args):
    return worlds.run(root, role, *map(str, args), script=__file__)


def dies(root, where, role="dies"):
    return subprocess.run([sys.executable, __file__, "--in", str(root), role, where], cwd=ROOT, capture_output=True, text=True, timeout=600,
                          env={**{k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)}).returncode


def stored(root):
    """The table: kind, id, name, was in, entry, status."""
    conn = sqlite3.connect(root / "world.db")
    try:
        return [[kind, ident, name, json.loads(was_in), json.loads(entry), status] for kind, ident, name, was_in, entry, status in
                conn.execute("SELECT kind, object_id, name, was_in, entry, status FROM variant_parked ORDER BY id").fetchall()]
    finally:
        conn.close()


def the_world(folder):
    shed, hall, loft = worlds.SHED, worlds.HALL, "p-loft-1"
    base = folder / "base"
    base.mkdir()
    run(base, "make_lofty")
    ready = worlds.new_variant(folder, base, "ready", json.loads((base / "build_export/world.json").read_text())["id"])
    run(ready, "fill"), run(ready, "furnish"), run(base, "no_shed")
    before = run(ready, "world_state")
    lamp_row = ["placement", f"P/{shed}/l9", "Lamp", ["Place", "Shed"], LAMP, "parked"]
    light_row = ["room_light", f"P/{shed}/g9", "Glow", ["Place", "Shed"], LIGHT, "parked"]

    print("a) the sync")
    mine = worlds.copy_world(ready, "mine")
    out = run(mine, "take_over")
    check("a) the preview", ([g for g in out["groups"] if g[0] in ("deleted", "parked", "only_here")], out["shown"]),
          ([["deleted", "room", 1], ["parked", "placement", 1], ["parked", "room_light", 1]], ["Lamp", "Glow"]))
    check("a) the numbers", {k: out["counts"][k] for k in ("new", "deleted", "parked", "conflicts", "only_here")}, {"new": 0, "deleted": 1, "parked": 2, "conflicts": 0, "only_here": 0})
    check("a) a second sync writes nothing; no conflict, no job", (out["again"], out["conflicts"], out["called"]), (False, 0, []))
    check("a) the rows", stored(mine), [lamp_row, light_row])
    check("a) what the page gets", run(mine, "waiting"), [{"id": 1, "kind": "placement", "object_id": f"P/{shed}/l9", "name": "Lamp", "prop_id": "lamp", "inside": ["Place", "Shed"]},
                                                         {"id": 2, "kind": "room_light", "object_id": f"P/{shed}/g9", "name": "Glow", "prop_id": "", "inside": ["Place", "Shed"]}])
    check("a) the shed is gone", shed in run(mine, "rooms"), False)

    print("b) set down")
    one = worlds.copy_world(mine, "one")
    check("b) into the hall", run(one, "set_down", 1, "P", hall), {"place": "P", "room": hall, "object_id": "l9"})
    there = [e for e in run(one, "rooms")[hall][0] if e["id"] == "l9"]
    check("b) as it was, in the middle", there, [{"prop_id": "lamp", "at": [3.0, 2.0], "id": "l9", "yaw": 90, "offset_y": 0.5}])
    check("b) the others still stand there", sorted(e["id"] for e in run(one, "rooms")[hall][0]), ["l1", "l9", "t1"])
    check("b) the scene has it there, 0.5 m above the floor (0.01)", run(one, "composed", "l9"), {hall: [[3.0, 2.0], 90.0, 0.51, True]})
    check("b) it waits no more", ([r[5] for r in stored(one)], [r["id"] for r in run(one, "waiting")]), (["placed", "parked"], [2]))
    check("b) once more", run(one, "set_down", 1, "P", loft), ["NotParked", "This is not parked any more."])
    check("b) nothing says prompt_changed", run(one, "world_state")["prompt_changed"], 0)

    print("c) an id that is taken, a room that is no rectangle")
    two = worlds.copy_world(mine, "two")
    run(two, "fill_room", loft, "lamp")
    new = run(two, "set_down", 1, "P", loft)["object_id"]
    check("c) a new id", (new != "l9", {e["id"]: e["at"] for e in run(two, "rooms")[loft][0]}), (True, {"l9": [0.5, 0.5], new: [0.5, 2.0]}))
    check("c) the scene has it inside the U", run(two, "composed", new), {loft: [[10.5, 7.0], 90.0, 0.51, True]})

    print("d) refused")
    full = worlds.copy_world(mine, "full")
    run(full, "fill_room", loft, "lights")
    lights = run(full, "rooms")[loft][1]
    check("d) 40 lights", run(full, "set_down", 2, "P", loft), ["NoSpot", "Loft has 40 lights already, and more are not possible."])
    check("d) ... which are the same, and it is still parked", (run(full, "rooms")[loft][1] == lights, stored(full)[1]), (True, light_row))
    for place, room, text in (("P", shed, "This room is not there any more."), ("X", hall, "This room is not there any more."),
                              ("P", "p-bare-1", "Bare has no floor plan, so nothing can be set down there.")):
        check(f"d) {place}, {room}", run(full, "set_down", 1, place, room), ["NoSpot", text])
    check("d) both still wait", [r[5] for r in stored(full)], ["parked", "parked"])
    check("d) the ground", (run(full, "set_down", 2, "P", "__ground__")["object_id"], run(full, "rooms")["__ground__"][1][0]["at"]), ("g9", [10.0, 0.0]))

    print("e) deleted")
    less = worlds.copy_world(mine, "less")
    check("e) once", (run(less, "discard", 1), run(less, "discard", 1), [r[5] for r in stored(less)]), (None, "This is not parked any more.", ["deleted", "parked"]))

    print("f) undo")
    back = worlds.copy_world(mine, "back")
    check("f) nothing is kept", run(back, "undo"), [])
    check("f) everything as before, and no row", (worlds.only_in(run(back, "world_state")["units"], before["units"]), stored(back)), (([], []), []))
    check("f) with what no unit knows", run(back, "rooms")[shed], [[LAMP], [LIGHT]])
    check("f) one was set down: it stands once", (run(one, "undo"), {r: [e["id"] for e in v[0]] for r, v in run(one, "rooms").items() if v[0]}, run(one, "rooms")[shed][1], [r[5] for r in stored(one)]),
          ([], {hall: ["t1", "l1", "l9"]}, [LIGHT], ["placed"]))
    check("f) one was deleted: it stays away", (run(less, "undo"), run(less, "rooms")[shed], [r[5] for r in stored(less)]), ([], [[], [LIGHT]], ["deleted"]))
    late = worlds.copy_world(mine, "late")
    check("f) one is deleted meanwhile: the same", (run(late, "undo", "discarding"), run(late, "rooms")[shed], [r[5] for r in stored(late)]), ([], [[], [LIGHT]], ["deleted"]))
    gone = worlds.copy_world(mine, "gone")
    run(gone, "delete_place")
    named = {one["id"] for one in run(gone, "undo")}
    check("f) the place is gone: both still wait", stored(gone), [lamp_row, light_row])
    check("f) ... and they are named, with the shed", {f"P/{shed}", f"P/{shed}/l9", f"P/{shed}/g9"} <= named)

    print("g) a crash")
    dead = worlds.copy_world(ready, "dead")
    check("g) after the commit", (dies(dead, "commit"), run(dead, "recover"), stored(dead)), (crash.DEAD, ["finished", []], [lamp_row, light_row]))
    dead = worlds.copy_world(ready, "dead-early")
    check("g) before it", (dies(dead, "staging"), run(dead, "recover"), stored(dead)), (crash.DEAD, ["dropped", []], []))

    print("h) the base puts the variants in another order")
    picky = folder / "picky"
    picky.mkdir()
    run(picky, "make_lofty"), run(picky, "lamps", 1, 2), run(picky, "write_export")
    ours = worlds.new_variant(folder, picky, "ours", json.loads((picky / "build_export/world.json").read_text())["id"])
    run(ours, "fill"), run(ours, "furnish"), run(ours, "show_two")
    check("h) before", run(ours, "shown_uids"), {"l1": "2222", "l9": "2222"})
    run(picky, "lamps", 2, 1), run(picky, "no_shed")
    out = run(ours, "take_over")
    check("h) the sync, and one more", (out["counts"]["parked"], out["counts"]["conflicts"], out["again"]), (2, 0, False))
    check("h) the entry is as it was", stored(ours)[0][4], {**LAMP, "variant": 1})
    less = worlds.copy_world(ours, "less-two")
    check("h) set down", run(ours, "set_down", 1, "P", loft), {"place": "P", "room": loft, "object_id": "l9"})
    now = {e["id"]: e.get("variant") for listed in run(ours, "rooms").values() for e in listed[0] if e["prop_id"] == "lamp"}
    check("h) both show the same as before", (now, run(ours, "shown_uids")), ({"l1": 0, "l9": 0}, {"l1": "2222", "l9": "2222"}))
    run(less, "lamps", 1)
    check("h) it is gone: another one, and that is said", run(less, "set_down", 1, "P", loft), {"place": "P", "room": loft, "object_id": "l9", "other_variant": True})
    check("h) ... the default model", ([e.get("variant") for e in run(less, "rooms")[loft][0]], run(less, "shown_uids")["l9"]), ([None], "1111"))

    print("i) a crash while something is set down")
    half = worlds.copy_world(mine, "half")
    check("i) before its row is written", (dies(half, "row", "set_down_dies"), [r[5] for r in stored(half)]), (crash.DEAD, ["parked", "parked"]))
    undone = worlds.copy_world(half, "half-undone")
    check("i) it is on no list", ([r["id"] for r in run(half, "waiting")], [r[5] for r in stored(half)]), ([2], ["placed", "parked"]))
    halves = [worlds.copy_world(undone, "half-down"), worlds.copy_world(undone, "half-deleted")]
    check("i) once more is refused", (run(halves[0], "set_down", 1, "P", loft), run(halves[1], "discard", 1)),
          (["NotParked", "This is not parked any more."], "This is not parked any more."))
    where = lambda root, one: [room for room, listed in run(root, "rooms").items() for e in listed[0] if e["id"] == one]  # noqa: E731
    check("i) it stands there once", [where(root, "l9") for root in (half, *halves)], [[hall]] * 3)
    check("i) an undo first", (run(undone, "undo"), where(undone, "l9"), run(undone, "rooms")[shed], [r[5] for r in stored(undone)]), ([], [hall], [[], [LIGHT]], ["placed"]))
    early = worlds.copy_world(mine, "early")
    check("i) before the world is written", (dies(early, "world", "set_down_dies"), [r["id"] for r in run(early, "waiting")]), (crash.DEAD, [1, 2]))
    check("i) ... then into another room", (run(early, "set_down", 1, "P", loft)["object_id"], where(early, "l9")), ("l9", [loft]))

    later = worlds.copy_world(mine, "later")
    dies(later, "world", "set_down_dies"), run(later, "waiting"), run(later, "fill_room", hall, "lamp")
    check("i) an unrelated l9 comes after a crash", [r["id"] for r in run(later, "waiting")], [1, 2])
    for how, error in (("raises", "OSError"), ("loses", "NoSpot")):
        failed = worlds.copy_world(mine, f"failed-{how}")
        said = run(failed, "set_down_fails", how)
        run(failed, "fill_room", hall, "lamp")
        check(f"i) ... after the writer {how}", (said, [r["id"] for r in run(failed, "waiting")]), (error, [1, 2]))
    failed = worlds.copy_world(mine, "failed-after")
    check("i) the writer raises after it wrote", (run(failed, "set_down_fails", "after"), [r["id"] for r in run(failed, "waiting")], where(failed, "l9")), ("OSError", [2], [hall]))
    again = worlds.copy_world(mine, "again")
    dies(again, "loft", "set_down_dies"), run(base, "no_loft")
    check("i) its new room goes with the next sync: it waits once", (run(again, "take_over")["counts"]["parked"], [[r[1], r[5]] for r in stored(again)]),
          (1, [[f"P/{shed}/l9", "placed"], [f"P/{shed}/g9", "parked"], [f"P/{loft}/l9", "parked"]]))

    print("l) deleted after a crash")
    swept = worlds.copy_world(mine, "swept")
    check("l) it ends before its row is written", dies(swept, "row", "set_down_dies"), crash.DEAD)
    run(swept, "boot"), run(swept, "take_away")
    check("l) it is not parked again", ([r["id"] for r in run(swept, "waiting")], [r[5] for r in stored(swept)]), ([2], ["placed", "parked"]))

    print("m) its prop is gone")
    bare = worlds.copy_world(mine, "bare")
    check("m) no such prop", run(bare, "no_lamps"), None)
    check("m) refused", (run(bare, "set_down", 1, "P", hall), [r[5] for r in stored(bare)]),
          (["NoSpot", "Lamp cannot be set down: its prop lamp does not exist any more."], ["parked", "parked"]))
    check("m) but it can be deleted", (run(bare, "discard", 1), [r[5] for r in stored(bare)]), (None, ["deleted", "parked"]))

    print("n) a room that says something else")
    odd = worlds.copy_world(ready, "odd")
    check("n) refused by name", run(odd, "sync_elsewhere"),
          "Place › Shed › Lamp (l9) cannot be parked, because the stored room does not have it under this id. Open the floor plan of the place and save it once.")
    check("n) nothing is written", (stored(odd), shed in run(odd, "rooms")), ([], True))
    check("n) the next one parks it", (run(odd, "take_over")["counts"]["parked"], stored(odd)), (2, [lamp_row, light_row]))

    print("j) undo when what it stood on is somewhere else")
    whole = folder / "whole"
    whole.mkdir()
    run(whole, "make_lofty")
    piled = worlds.new_variant(folder, whole, "piled", json.loads((whole / "build_export/world.json").read_text())["id"])
    run(piled, "fill"), run(piled, "pile"), run(whole, "no_shed")
    check("j) three wait", (run(piled, "take_over")["counts"]["parked"], [r[1].split("/")[-1] for r in stored(piled)]), (3, ["c9", "t8", "t9"]))
    both = worlds.copy_world(piled, "piled-both")
    run(piled, "set_down", 2, "P", hall)
    cup = lambda root: next(e for e in run(root, "rooms")[shed][0] if e["id"] == "c9")  # noqa: E731
    check("j) without the tray", (run(piled, "undo"), cup(piled), where(piled, "t8"), [r[5] for r in stored(piled)]),
          ([], {"id": "c9", "prop_id": "lamp", "at": [0.3, 0.1], "yaw": 10, "on": "t9"}, [hall], ["placed"]))
    run(both, "discard", 3), run(both, "set_down", 2, "P", hall)
    check("j) without both", (run(both, "undo"), cup(both), run(both, "composed", "c9")[shed][0], [r[5] for r in stored(both)]),
          ([], {"id": "c9", "prop_id": "lamp", "at": [1.1, 0.7], "yaw": 100}, [7.1, 0.7], ["placed", "deleted"]))

    print("k) nothing else is written")
    old = folder / "old"
    old.mkdir()
    run(old, "make_lofty"), run(old, "edit_hall", "raw", "export")
    raw = worlds.new_variant(folder, old, "raw", json.loads((old / "build_export/world.json").read_text())["id"])
    run(raw, "fill"), run(raw, "furnish"), run(raw, "edit_hall", "Our hall")
    run(old, "edit_hall", "Base hall"), run(old, "no_shed"), run(raw, "take_over")
    before = run(raw, "hall_now")
    check("k) one conflict, no own version", (before[0], before[2], [c[:2] for c in before[3]]), ([3.0999999999999996, 1.0], [], [[f"P/{hall}", ["name"]]]))
    check("k) set down: all of it is as before", (run(raw, "set_down", 1, "P", hall)["object_id"], run(raw, "hall_now")), ("l9", before))
    run(old, "edit_hall", "move", "export"), run(raw, "take_over")
    after = run(raw, "hall_now")
    check("k) the base moves the table: the variant follows", (after[0], after[2], where(raw, "l9")), ([2, 2], [], [hall]))


def main():
    the_plan()
    with tempfile.TemporaryDirectory(prefix="variant-parked-") as folder:
        the_world(Path(folder))
    print(f"\n{len(worlds.FAILURES)} failures" if worlds.FAILURES else "\nall ok")
    return 1 if worlds.FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root, name = Path(sys.argv[2]), sys.argv[3]
        if name != "recover":
            from app.core import paths
            paths.init(world_root)
            worlds.open_world(world_root)
        answer = ROLES[name](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
