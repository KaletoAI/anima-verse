#!/usr/bin/env python3
"""Smoke: own objects of a variant that stand wrongly are found after a sync, and said (app/core/variant_hints.py, its geometry in furnish_findings.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_hints.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 5. Base and variant as in smoke_variant_sync.py, each step in a process of its own.

THE AREA two polygons share. L = 4 x 4 m without its corner beyond (2, 2). U = 6 x 4 m: a strip z 0..1 and two legs, x 0..1 and x 5..6. Both have a notch. In
L lie 4 x 1 of the strip and 1 x 3 of the first leg: 7 m2, whichever is first and whichever way round it is drawn.

THE BASE before: lamp and table are 1 x 1 x 1 m, the cup 0.1, the rug 2 x 2 x 0.02, the shelf 1 x 0.4 x 1 and hangs on walls. Place P at (0, 0), boundary x -20..40,
z -20..20. Its rooms, by their corner in P: hall 6 x 4 at (0, 0) with table t1 at (1, 1); den 3 x 3 at (10, 0); lobby 6 x 4 at (20, 0). at = metres from the corner.
THE VARIANT adds what follows. None of it stands wrongly yet: no hint. THEN THE BASE changes, and one sync brings all of that:

  the base ...                                    own object                       is there                        said
  hall 5.5 wide, not 6                            lamp out (5.4, 2)                x 4.9..5.9: 0.4 m2 outside      outside room
                                                  lamp edge (5.01, 3.4)            to 5.51: 0.01 m2 outside        -
  hall 4.3 deep, not 4                            shelf off (3, 3.765), yaw 180    its back 0.3 m off the wall     off wall
  den 3.1 deep, not 3                             shelf near (1.5, 2.765)          0.1 m off, 0.12 is allowed      -
  a door 1 m wide, middle of the hall's north     lamp door (2.75, 1.4)            z from 0.9: 0.1 m2 in the       in doorway
     wall: x 2.25..3.25, keep z 0..1 free                                           metre before it
                                                  lamp beside (3.73, 0.6)          x from 3.23: 0.018 m2           -
  an elevator, 1.8 m wide, at (22, 2) in P        lamp lift, lobby (2, 2)          in the middle of it             in elevator
                                                  lamp by, lobby (3.39, 2)         x from 22.89, it ends at 22.9   -
  table b1 at (1, 3) in the hall                  lamp in (1.9, 3)                 x from 1.4, b1 to 1.5: 0.1 m2   overlaps b1
                                                  lamp close (1, 2.01)             z to 2.51, b1 from 2.5: 0.01    -
                                                  lamp above (1, 3), 1 m up        on the height of its top        -
                                                  cup on t1                        t1 carries it                   -
                                                  a lamp play laid down in b1      no addition                     -
  rug r1 (4.3, 2) in the hall                     lamp out stands on it            flat                            -
  room wing 3 x 3 at (2.9, 6)                     room annex 3 x 3 at (0, 6)       0.1 x 3 m                       overlaps wing
  room attic, the annex's outline, level 1        the same                         another level                   -
  room bay 3 x 1 at (2.99, 10)                    room nook 3 x 1 at (0, 10)       0.01 x 1 m                      -
  boundary to x 32, not 40                        room jetty 3 x 3 at (30, -10)    to x 33                         outside place
                                                  room quay 3 x 3 at (29, 10)      to x 32                         -
  lamp v1 at (100.9, 0) on the map                lamp w-in (100, 0)               0.1 x 1 m                       overlaps v1
  lamp v2 at (104.99, 0)                          lamp w-close (104, 0)            0.01 x 1 m                      -
                                                  lamp w-above (105.3, 0), 1 m up  above it                        -
  lamp v3 at (110, 0), turned by 45 degrees:      lamp w-turned (111, 0)           from 110.5: 0.2071^2 = 0.043    overlaps v3
     its corner is at 110 + 0.7071                lamp w-tip (111.15, 0)           from 110.65: 0.0571^2 = 0.003   -
  place H at (200, 0), turned by 90 degrees,      lamp w-house (202, -2)           in the middle of it             in building, room
     so (x, z) in it is (200 + z, -x):            lamp w-roof (203, -1), 3 m up    a storey is 3 m                 -
     room 4 x 4 at its (0, 0): x 200..204,        lamp w-terrace (201.5, -9.5)     no walls there                  -
     z -4..0; an open terrace 3 x 3 at (8, 0)     lamp w-square (212, -2)          in the boundary alone           -
  lamp v4 at (302, 2)                             place M at (300, 0) with a       v4 is in the room               in building, v4
                                                    room 4 x 4 at (0, 0)
  lamp v5 at (1, 7.5)                             room annex, x 0..3, z 6..9       v5 is in it                     in building, v5
  place N at (319, 0), 20 x 20: x from 309        place M, 20 x 20: x to 310       1 m                             overlaps N
  place L at (421, 0), 20 x 20: x from 411        place K at (400, 0): x to 410    1 m apart                       -

a) No hint before, those of the table after. Looking starts no job and changes no file and no row, neither here nor in the base. On the page: list "position", a lamp
   by the name of its prop, with what it is in. A world without a variant is not looked at.
b) Dismissed: "in" is gone. Another mark, another object: refused. Still gone after the variant turned the lamp and the base changed a rule and laid a cup into the hall.
   Back when the base moved b1 by 0.1 m; dismissed again, back when the base makes the table 1.1 m wide.
c) The mark: 2.9 or 2.9000000000000004, 3 or 3.0 are the same; so is another order of what lies in a room. 2.91 is not.
d) "Take the base" with only_here_mark takes "in" away with the next sync. The row of its dismissal goes with the next dismissal.
e) Something in P is damaged (a level that is no number): its nine lamps, two shelves, the cup and four rooms are "not checked", and so is the lamp w-p at (-10, -10), which is in
   P's boundary. The hints on the map stay, but for the one of the annex. The log says it once, however often somebody looks.
f) P alone is composed, and once, until something in it changes. Then the lamps are made 0.5 m wide and deep. "in" is x 1.65..2.15 then, b1 ends at 1.5: no hint; "out"
   ends at 5.65, 0.15 x 0.5 = 0.075 m2 outside; "door" begins at 1.15, clear of the metre; the lift stands in the shaft. "door" at (2.75, 2.2) changes nothing in that.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_sync as worlds  # noqa: E402

check, placed = worlds.check, worlds.placed
HALL = worlds.HALL
LAMPS = {"out": (5.4, 2), "edge": (5.01, 3.4), "door": (2.75, 1.4), "beside": (3.73, 0.6), "in": (1.9, 3), "close": (1, 2.01)}
ON_MAP = {"w-in": (100, 0), "w-close": (104, 0), "w-above": (105.3, 0, 0, 1), "w-turned": (111, 0), "w-tip": (111.15, 0), "w-house": (202, -2), "w-roof": (203, -1, 0, 3),
          "w-terrace": (201.5, -9.5), "w-square": (212, -2), "w-p": (-10, -10)}


def square(low, high):
    return [[low, low], [high, low], [high, high], [low, high]]


def room(ident, x, y, w, d, **more):
    return {"id": ident, "name": ident.title(), "layout": {"x": x, "y": y, "w": w, "d": d, **more}}


def ground():
    return {"id": "__ground__", "name": ""}


# --- inside a world: every function here runs in a process of its own ---------------------------------------------------

def make_town(root):
    from app.core import props
    from app.models import rules
    for name, size, mount in (("table", (1, 1, 1), ""), ("lamp", (1, 1, 1), ""), ("cup", (0.1, 0.1, 0.1), ""), ("rug", (2, 2, 0.02), ""), ("shelf", (1, 0.4, 1), "wall")):
        props.create_prop(name=name.title(), prop_id=name, width_m=size[0], depth_m=size[1], height_m=size[2], mount=mount)
        worlds.give_model(root, name, name)
    assert worlds.save({"id": "P", "name": "Place", "pos_x": 0.0, "pos_z": 0.0, "map3d": {"boundary": [[-20, -20], [40, -20], [40, 20], [-20, 20]]}, "rooms": [
        ground(), room(HALL, 0, 0, 6, 4, props=[placed("t1", "table")]), room("den", 10, 0, 3, 3), room("lobby", 20, 0, 6, 4)]})
    rules.add_rule({"id": "r1", "type": "custom", "text": "be kind", "category": "world"})
    return worlds.write_export(root)


def edit_place(change, ident="P"):
    from app.models import world
    place = world.get_location_by_id(ident)
    change(place, {r["id"]: r.setdefault("layout", {}) for r in place["rooms"] if r["id"] != "__ground__"})
    assert worlds.save(place)


def put_on_map(entries):
    from app.models import world_props
    for ident, (x, z, *more) in entries.items():
        yaw, up = [*more, 0, 0][:2]
        world_props.save_world_prop({"id": ident, "prop_id": "lamp", "x": float(x), "z": float(z), "yaw_deg": float(yaw), "offset_y": float(up)})


def add_own(root):
    from app.models import world

    def own(place, rooms):
        rooms[HALL]["props"] += [*(placed(ident, "lamp", at) for ident, at in LAMPS.items()), placed("above", "lamp", (1, 3), offset_y=1.0),
                                 placed("cup", "cup", (0, 0), on="t1"), {**placed("off", "shelf", (3, 3.765), offset_y=1.0), "yaw": 180}]
        rooms["den"]["props"] = [{**placed("near", "shelf", (1.5, 2.765), offset_y=1.0), "yaw": 180}]
        rooms["lobby"]["props"] = [placed("lift", "lamp", (2, 2)), placed("by", "lamp", (3.39, 2))]
        place["rooms"] += [room("annex", 0, 6, 3, 3), room("nook", 0, 10, 3, 1), room("jetty", 30, -10, 3, 3), room("quay", 29, 10, 3, 3)]
    edit_place(own)
    assert world.append_room_props("P", HALL, [placed("laid", "lamp", (1, 3))], origin="play")
    assert worlds.save({"id": "M", "name": "Mill", "pos_x": 300.0, "pos_z": 0.0, "map3d": {"boundary": square(-10, 10)}, "rooms": [ground(), room("mill", 0, 0, 4, 4)]})
    assert worlds.save({"id": "K", "name": "Kiln", "pos_x": 400.0, "pos_z": 0.0, "map3d": {"boundary": square(-10, 10)}, "rooms": [ground()]})
    put_on_map(ON_MAP)


def rebuild(root):
    def change(place, rooms):
        place["map3d"].update(boundary=[[-20, -20], [32, -20], [32, 20], [-20, 20]], elevator=[22, 2])
        rooms[HALL].update(w=5.5, d=4.3, openings=[{"edge": 0, "at": 0.5, "type": "door", "width_m": 1.0, "height_m": 2.0}])
        rooms[HALL]["props"] += [placed("b1", "table", (1, 3)), placed("r1", "rug", (4.3, 2))]
        rooms["den"]["d"] = 3.1
        place["rooms"] += [room("wing", 2.9, 6, 3, 3), room("attic", 0, 6, 3, 3, level=1), room("bay", 2.99, 10, 3, 1)]
    edit_place(change)
    assert worlds.save({"id": "H", "name": "House", "pos_x": 200.0, "pos_z": 0.0, "yaw_deg": 90.0, "map3d": {"boundary": square(-10, 20)}, "rooms": [
        ground(), room("parlour", 0, 0, 4, 4), room("terrace", 8, 0, 3, 3, always_visible=True)]})
    for ident, x in (("N", 319.0), ("L", 421.0)):
        assert worlds.save({"id": ident, "name": ident, "pos_x": x, "pos_z": 0.0, "map3d": {"boundary": square(-10, 10)}, "rooms": [ground()]})
    put_on_map({"v1": (100.9, 0), "v2": (104.99, 0), "v3": (110, 0, 45), "v4": (302, 2), "v5": (1, 7.5)})
    return worlds.write_export(root)


def something_else(root):
    from app.models import rules
    rules.update_rule("r1", {"text": "be bold"})
    edit_place(lambda place, rooms: rooms[HALL]["props"].append(placed("b2", "cup", (5, 4))))
    return worlds.write_export(root)


def move_table(root):
    edit_place(lambda place, rooms: next(p for p in rooms[HALL]["props"] if p["id"] == "b1").update(at=[1.1, 3]))
    return worlds.write_export(root)


def widen_table(root):
    from app.core import props
    assert props.set_variant_dims("table", 0, {"width_m": 1.1, "depth_m": 1.0, "height_m": 1.0})
    return worlds.write_export(root)


def turn_lamp(root):
    edit_place(lambda place, rooms: next(p for p in rooms[HALL]["props"] if p["id"] == "in").update(yaw=90))


def look(root):
    """The hints as the page has them, and what looking did."""
    from app.core import variant_page
    called = worlds.no_jobs()
    ahead = variant_page.look_ahead()
    found, more = [], True
    while more:
        page = variant_page.rows(ahead["token"], "position", offset=len(found))
        found, more = found + page["rows"], len(found) + len(page["rows"]) < page["total"]
    return {"hints": found, "called": called}


def take_over(root):
    from app.core import variant_sync
    called = worlds.no_jobs()
    result = variant_sync.sync()
    assert not called, called
    return result["written"]


def dismiss(root, hint):
    from app.core import variant_hints
    from app.core.build_names import Refusal
    from app.core.db import get_connection
    hint = json.loads(hint)
    other = hint["other"] and (hint["other"]["kind"], hint["other"]["id"])
    try:
        variant_hints.dismiss(hint["kind"], hint["id"], hint["what"], other, hint["mark"])
    except Refusal as e:
        return [type(e).__name__, str(e)]
    return [list(row) for row in get_connection().execute("SELECT kind, object_id, what, other FROM variant_dismissed ORDER BY 1, 2, 3, 4").fetchall()]


def give_up(root, hint):
    from app.core import variant_sync
    from app.core.variant_decide import parse
    hint = json.loads(hint)
    return variant_sync.sync(parse([{"change": "only_here", "kind": hint["kind"], "id": hint["id"], "take": "base", "mark": hint["only_here_mark"]}]))["open"]


def damage(root):
    """What no editor writes: straight into the stored records."""
    from app.core.db import transaction
    with transaction() as conn:
        for table, column in (("locations", "meta"), ("rooms", "meta")):
            key = "id" if table == "locations" else "location_id"
            for rowid, text in conn.execute(f"SELECT rowid, {column} FROM {table} WHERE {key}='P'").fetchall():
                said = json.loads(text)
                for one in (said.get("rooms") or [said]):
                    if one.get("id") == "bay" or table == "rooms" and (one.get("layout") or {}).get("x") == 2.99:
                        one["layout"]["level"] = "zz"
                conn.execute(f"UPDATE {table} SET {column}=? WHERE rowid=?", (json.dumps(said), rowid))


def look_twice(root):
    import logging
    from app.core import variant_hints
    said = []

    class Ear(logging.Handler):
        def emit(self, record):
            said.append(record.getMessage())
    variant_hints.logger.addHandler(Ear())
    return [look(root)["hints"], look(root)["hints"], said]


def look_and_change(root):
    """In one process, where what was composed is kept."""
    from app.core import props, scene_recipe
    compose, composed = scene_recipe.compose_scene, []
    scene_recipe.compose_scene = lambda *args, **more: composed.append(1) or compose(*args, **more)
    out = []
    for change in (lambda: None, lambda: None, lambda: props.set_variant_dims("lamp", 0, {"width_m": 0.5, "depth_m": 0.5, "height_m": 1.0}),
                   lambda: edit_place(lambda place, rooms: next(p for p in rooms[HALL]["props"] if p["id"] == "door").update(at=[2.75, 2.2]))):
        change()
        before = len(composed)
        hints = look(root)["hints"]
        out.append([len(composed) - before, sorted(h["id"].split("/")[-1] for h in hints if h["kind"] == "placement")])
    return out


def no_variant(root):
    from app.core import variant_hints, variant_page, variant_sync
    asked = []
    variant_hints.hints = lambda *args: asked.append(args) or []
    try:
        variant_page.look_ahead()
    except variant_sync.NoVariant:
        return asked


ROLES = {**worlds.ROLES, **{f.__name__: f for f in (make_town, add_own, rebuild, something_else, move_table, widen_table, turn_lamp, look, take_over, dismiss, give_up, damage,
                                                    look_twice, look_and_change, no_variant)}}


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, *args, **more):
    return worlds.run(root, role, *map(str, args), script=__file__, **more)


def short(hints):
    return sorted([h["id"], h["what"], h["other"] and h["other"]["id"]] for h in hints)


def of(hints, ident, what="overlaps"):
    return next(h for h in hints if h["id"].split("/")[-1] == ident and h["what"] == what)


def the_area():
    from app.core.furnish_findings import overlap_area
    print("the area")
    ell = [[0, 0], [4, 0], [4, 2], [2, 2], [2, 4], [0, 4]]
    u = [[0, 0], [6, 0], [6, 4], [5, 4], [5, 1], [1, 1], [1, 4], [0, 4]]
    check("two with a notch", [round(overlap_area(a, b), 3) for a, b in ((ell, u), (u, ell), (ell[::-1], u), (u[2:] + u[:2], ell))], [7.0] * 4)
    check("side by side", overlap_area(ell, [[4, 0], [5, 0], [5, 4], [4, 4]]), 0.0)
    check("in the notch", overlap_area(ell, [[2.5, 2.5], [3.5, 2.5], [3.5, 3.5], [2.5, 3.5]]), 0.0)


def the_mark():
    from app.core.variant_hints import _Marks
    print("c) the mark")
    wing = ("room", "P/wing")

    def mark(x=2.9, w=3, order=("a", "b")):
        base = {(*wing, ""): True, (*wing, "name"): "Wing", (*wing, "#plan"): {"layout.x": x, "layout.w": w}, (*wing, "layout.props.#order"): list(order)}
        return _Marks(base).of(("room", "P/annex"), "overlaps", wing)
    check("c) rounding, 3 and 3.0, an order", {mark(), mark(2.9000000000000004), mark(w=3.0), mark(order=("b", "a", "c"))}, {mark()})
    check("c) moved", mark(2.91) != mark())


def the_world(folder):
    base = folder / "base"
    base.mkdir()
    run(base, "make_town")
    check("a) no variant", run(base, "no_variant"), [])
    mine = worlds.new_variant(folder, base, "mine", json.loads((base / "build_export/world.json").read_text())["id"])
    run(mine, "fill"), run(mine, "add_own")
    check("a) nothing before", short(run(mine, "look")["hints"]), [])
    run(base, "rebuild")
    check("a) nothing before the sync", short(run(mine, "look")["hints"]), [])
    check("a) the sync", run(mine, "take_over"))
    before = [(worlds.files(root), worlds.tables(root)) for root in (base, mine)]
    said = run(mine, "look")
    check("a) no job", said["called"], [])
    check("a) nothing is written", [(worlds.files(root), worlds.tables(root)) for root in (base, mine)] == before)
    hall = f"P/{HALL}/"
    in_p = [[hall + "door", "in doorway", None], [hall + "in", "overlaps", hall + "b1"], [hall + "off", "off wall", None], [hall + "out", "outside room", None],
            ["P/lobby/lift", "in elevator", None], ["P/annex", "overlaps", "P/wing"], ["P/annex", "in building", "v5"], ["P/jetty", "outside place", None]]
    on_map = [["w-in", "overlaps", "v1"], ["w-turned", "overlaps", "v3"], ["w-house", "in building", "H/parlour"], ["M", "in building", "v4"], ["M", "overlaps", "N"]]
    found = said["hints"]
    check("a) after the sync", short(found), sorted(in_p + on_map, key=lambda h: h[:2]))
    lamp = of(found, "in")
    check("a) on the page", ({k: lamp[k] for k in ("kind", "name", "inside")}, {k: lamp["other"][k] for k in ("kind", "name", "inside")}),
          ({"kind": "placement", "name": "Lamp", "inside": ["Place", HALL.title()]}, {"kind": "placement", "name": "Table", "inside": ["Place", HALL.title()]}))

    kept = worlds.copy_world(mine, "kept")

    print("b) dismissed")
    row = ["placement", hall + "in", "overlaps", f"placement/{hall}b1"]
    check("b) another mark", run(mine, "dismiss", json.dumps({**lamp, "mark": "0" * 16}))[0], "DecisionOutdated")
    check("b) another object", run(mine, "dismiss", json.dumps({**lamp, "id": hall + "close"}))[0], "DecisionOutdated")
    check("b) dismissed", run(mine, "dismiss", json.dumps(lamp)), [row])
    rest = sorted([h for h in short(found) if h[0] != hall + "in"])
    check("b) gone", short(run(mine, "look")["hints"]), rest)
    run(mine, "turn_lamp"), run(base, "something_else"), run(mine, "take_over")
    check("b) still gone", short(run(mine, "look")["hints"]), rest)
    given = worlds.copy_world(mine, "given")
    broken = worlds.copy_world(mine, "broken")
    run(base, "move_table"), run(mine, "take_over")
    moved = run(mine, "look")["hints"]
    check("b) back when b1 moved", short(moved), short(found))
    check("b) dismissed again", run(mine, "dismiss", json.dumps(of(moved, "in"))), [row])
    check("b) gone again", short(run(mine, "look")["hints"]), rest)
    run(base, "widen_table"), run(mine, "take_over")
    wide = run(mine, "look")["hints"]
    check("b) back when the table is wider", short(wide), short(found))

    print("f) what was composed is kept")
    check("f) and forgotten in time", run(kept, "look_and_change"),
          [[1, ["door", "in", "lift", "off", "out"]], [0, ["door", "in", "lift", "off", "out"]], [1, ["lift", "off", "out"]], [1, ["lift", "off", "out"]]])

    print("d) given up")
    check("d) carried out", run(mine, "give_up", json.dumps(of(wide, "in"))), [])
    after = run(mine, "look")["hints"]
    check("d) it is gone", short(after), rest)
    check("d) and its row with the next dismissal", run(mine, "dismiss", json.dumps(of(after, "annex"))), [["room", "P/annex", "overlaps", "room/P/wing"]])
    jetty = of(run(given, "look")["hints"], "jetty", "outside place")
    check("d) one about its own place", run(given, "dismiss", json.dumps(jetty)), [row, ["room", "P/jetty", "outside place", ""]])

    print("e) a damaged place")
    run(broken, "damage")
    first, second, log = run(broken, "look_twice")
    unchecked = [[hall + one, "not checked", None] for one in (*LAMPS, "above", "cup", "off")] + [[f"P/{one}", "not checked", None] for one in (
        "den/near", "lobby/lift", "lobby/by", "annex", "nook", "jetty", "quay")] + [["w-p", "not checked", "P"]]
    check("e) not checked, and the rest answers", short(first), sorted(unchecked + on_map, key=lambda h: h[:2]))
    check("e) the same again", short(second), short(first))
    check("e) said once", len(log), 1)


def main():
    the_area()
    the_mark()
    with tempfile.TemporaryDirectory(prefix="variant-hints-") as folder:
        the_world(Path(folder))
    print(f"\n{len(worlds.FAILURES)} failures" if worlds.FAILURES else "\nall ok")
    return 1 if worlds.FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root, name = Path(sys.argv[2]), sys.argv[3]
        from app.core import paths
        paths.init(world_root)
        worlds.open_world(world_root)
        answer = ROLES[name](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
