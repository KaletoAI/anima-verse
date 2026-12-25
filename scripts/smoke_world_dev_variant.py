#!/usr/bin/env python3
"""Smoke: World Dev in a world variant reads where it stands, and every line says what is not as the base has it (app/core/world_dev_variant.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_world_dev_variant.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 8. No model, no job: every call goes through world_dev.registry.run_tool as the loop does it.
That the whole input of the model in an ordinary world is what it was before variants: smoke_world_dev_roles.py.

THE BASE: P (hall 6 x 4 m with table t1 at (1, 1) and lamp l1 at (4, 3); shed), Q, R as in smoke_variant_sync.py; besides, built by World Dev: a mill with a
neon sign on its wall, a screen, an area "Lawn", a hill of 3 m, a lamp at (30, 5) and a light on the map, a flight path, walk bounds, a zone "Haze". The variant is made from
its export 2 and has all of it with the same ids.
a) In the base, an ordinary world: each of the five tools is an unknown tool and in no list, "variants" is no manual section, no line and no overview says anything.
b) In the variant: general, terrain, places and systems have the five tools, characters has two of them. None writes. The manual is there, under the limit of what a
   role may pin, and names each group of variant_units.GROUPS.
c) WRITES, one after the other. A base object changed: "· own version". The value of the base again: nothing. A new object: "· only here". For a place, a table in a room, a lamp and
   a light in a room, a sign on a wall, a world prop, an area, a hill, a light on the map, a flight path, the text of a sign, the light of a prop, walk bounds, the
   weather, a zone, a rule, a terrain kind; a kind the program ships gets a row of this world, which is only here. A write that changes nothing says what map_region says. A screen that shows SHUT and then OPEN again was built anew and shows what the base's shows: nothing. What a tool deletes gets no mark, also when it stood next to objects of the variant.
   In every case the line in the journal is the one the model gets, and the mark stands in its first line.
d) check_run names the new kiosk "· only here". map_region marks each kind of line; a place in which something differs, but not itself, is "· own version inside". world_overview begins
   with one line about the variant.
e) The base goes on: table t1 to (3, 1), where the variant has it at (2, 2): a conflict. The shed is gone, in which the variant has a lamp: parked. A table at (5, 1) in the hall, where the
   variant has a lamp. Q is "Pit". R speaks of demo-one, who is 30; demo-young is 17. Expected: export 3 waits; the preview lists shed as going, the lamp in it as parked,
   Q as changing, the new table as coming, one conflict. After the sync by the admin: one conflict on the position of P/p-hall-1/t1 with the arguments of move_room_prop, one object that stands
   wrongly, R names demo-one; 1 parked; nothing waits; demo-one waits for a release, demo-young is refused.
f) Ids: those of variant_page (what a decision is about). With the id of a room all in it, with a kind only that. An unknown kind, id or argument is refused.
g) 60 lamps more: at most 1500 characters, and the lines shown plus the number behind "more:" are all there are.
   Own versions, by hand from the last write of each in c): config, hill, table, sign, flight path, walk bounds, lamp on the map: 7, and weather
   with the zone, both in config: one object, two values. Not rule r1 (from smoke_variant_sync.py), which has no message: writing another rule leaves it as the base has it. Only here: sign on the wall, kiosk, two lamps in rooms, prop, light in the hall, rule, area, kind, light, lamp on the map, the world's row of grass: 12.
i) CHARACTERS, in a copy of the world. demo-one is released and comes, appearance "short", personality "calm". Appearance or personality changed: own version; the base's value again: nothing.
   What arrives once (goals, home, schedule, inventory) or is this world's alone (where somebody stands) is never compared: nothing, also while the appearance is an own version. In one call with the
   appearance: own version. A new character: only here, and so is a change of its appearance; its schedule: nothing.
j) One object read alone (variant_plan.read_object, before and after each write) says what a look at the whole world says of it, for every object of the world that stands alone; only the
   folders of that object are looked into.
h) The base's folder is gone: the lists are refused, the status says so, none raises. What the base was at the last sync is kept in the variant: a write has its mark as before. When that cannot be
   read either, by a refusal or by an error nobody expected, a write goes through without one, and map_region and check_run say why nothing is marked.
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_gate as gate  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402

check = worlds.check
HALL, SHED = worlds.HALL, worlds.SHED
OWN, HERE, INSIDE, NOTHING = " · own version", " · only here", " · own version inside", ""
READ = ("variant_status", "preview_variant_sync", "list_variant_overrides", "list_variant_conflicts", "list_variant_characters")
GLOW = {"color": "#ffcc88", "intensity": 1, "range_m": 5}
LOOKS = "{age} year old {gender}, "
SQUARE = [[-900, -900], [900, -900], [900, 900], [-900, 900]]


# --- inside a world ----------------------------------------------------------------------------------------------------

class Run:
    """An open run whose calls are noted as [tool, ok, line, line of the journal]."""

    def __init__(self):
        from app.core import world_dev_runs
        self.calls = worlds.no_jobs()
        self.id = world_dev_runs.create_run("demo", "m", "p", "u", 500, 9_000_000, media_enabled=False)

    def __call__(self, tool, **args):
        from app.core import world_dev_runs as wr, world_dev_tools  # noqa: F401 — world_dev_tools registers the tools
        from app.core.world_dev import registry as wt
        res = wt.run_tool(wt.ToolCtx(self.id, 1), tool, args)
        return [tool, res.ok, res.line, wr.steps(self.id)[-1]["line"]]

    def close(self):
        from app.core.db import transaction
        with transaction() as conn:
            conn.execute("UPDATE world_dev_runs SET status='accepted' WHERE id=?", (self.id,))
        assert not self.calls, self.calls


def ids():
    from app.core import atmosphere, props
    from app.models import heightfield, terrain, world, world_lights, world_props
    from app.models.scenery import list_scenery
    mill = next(place for place in world.list_locations() if place["name"] == "Mill")
    by_name = {prop["name"]: prop["id"] for prop in props.list_props(read_only=True)}
    return {"mill": mill["id"], "loft": next(room["id"] for room in mill["rooms"] if room.get("name") == "Loft"), "sign": by_name["Open sign"], "board": by_name["Board"],
            "area": terrain.list_areas()[0]["id"], "hill": heightfield.list_height_areas()[0]["id"], "lamp": world_props.list_world_props()[0]["id"],
            "light": world_lights.list_world_lights()[0]["id"], "drone": list_scenery()[0]["id"], "zone": atmosphere.get_zones()[0]["id"]}


def town(root):
    from app.core import build_export, world_dev_tools  # noqa: F401 — world_dev_tools registers the tools
    from app.core.world_dev import registry as wt
    worlds.make_base(root)
    run = Run()
    said = [run("create_sign", name="Open sign", text="OPEN", size_m=[2, 1], colors=["#ff2fa8"]),
            run("create_screen", name="Board", size_m=[2, 1], frames=[{"text": "OPEN"}]),
            run("add_terrain_area", kind="grass", polygon=[[0, 0], [10, 0], [10, 10], [0, 10]], label="Lawn"),
            run("add_height_area", polygon=[[40, 0], [60, 0], [60, 20], [40, 20]], height_m=3, label="Hill"),
            run("place_world_prop", prop_id="lamp", x=30, z=5),
            run("place_light", light=GLOW, x=35, z=5, height_m=3, label="Glow"),
            run("add_flight_path", kind="drone", points=[[0, 30, 0], [50, 30, 0]], speed_mps=5),
            run("set_walk_bounds", polygon=SQUARE),
            run("set_atmosphere_zone", label="Haze", polygon=[[0, 0], [90, 0], [90, 90], [0, 90]], fog={"density": 0.01}),
            run("create_location", data={"name": "Mill", "rooms": [{"name": "Loft"}]}, x=250, z=0)]
    one = ids()
    said += [run("set_room_layout", location_id=one["mill"], layout={"rooms": [{"id": one["loft"], "x": -3, "y": -2, "w": 6, "d": 4}]}),
             run("attach_sign", location_id=one["mill"], prop_id=one["sign"], edge=0, at=0.5, storey=0)]
    lists = [run("world_overview"), run("map_region", min_x=-50, min_z=-50, max_x=300, max_z=300), run("check_run")]
    unknown = [run(tool) for tool in READ] + [run("read_manual", section="variants")]
    listed = [tool for tool in READ if tool in wt.available() or tool in "\n".join(wt.tool_list())]
    run.close()
    return {"said": said, "lists": lists, "unknown": unknown, "listed": listed, "sections": wt.manual_sections(), "export": build_export.write_export()["number"]}


def offered(root):
    """What a role sees in a variant."""
    from app.core import world_dev_agent, world_dev_roles as roles, world_dev_tools  # noqa: F401 — world_dev_tools registers the tools
    from app.core.world_dev import read as wt_read, registry as wt
    from app.core.variant_units import GROUPS
    manual = wt_read.render_manual("variants")
    return {"tools": {name: [tool for tool in role.tool_names() if tool in READ] for name, role in roles.ROLES.items()}, "writes": [tool for tool in READ if wt.TOOLS[tool].write],
            "lines": [tool for tool in READ if f"{wt.TOOLS[tool].signature} — " in "\n".join(wt.tool_list())], "sections": wt.manual_sections(), "summary": wt.tool_list(["read_manual"])[0],
            "manual": len(manual), "limit": world_dev_agent.MAX_PINNED_CHARS, "groups": [name for groups in GROUPS.values() for name in groups if f"`{name}`" not in manual]}


def writes(root):
    run, one, said = Run(), ids(), []

    def do(expected, tool, **args):
        said.append([expected, *run(tool, **args)])
        return said[-1][3]

    hall = {"location_id": "P", "room_id": HALL}
    do(OWN, "update_location", id="P", patch={"name": "Mine"})
    do(NOTHING, "update_location", id="P", patch={"name": "Place"})
    do(OWN, "move_room_prop", **hall, place_id="t1", x=2, z=2)
    do(HERE, "place_room_prop", **hall, prop_id="lamp", x=5, z=1)
    do(NOTHING, "move_room_prop", **hall, place_id="t1", x=1, z=1)
    do(HERE, "place_light", **hall, light=GLOW, at=[1, 3], height_m=2)
    do(NOTHING, "remove_room_prop", **hall, place_id="l1")
    do(OWN, "move_room_prop", **hall, place_id="t1", x=2, z=2)
    do(HERE, "place_room_prop", location_id="P", room_id=SHED, prop_id="lamp", x=1, z=1)
    do(OWN, "attach_sign", location_id=one["mill"], id=one_sign(one["mill"]), at=0.6)
    do(NOTHING, "attach_sign", location_id=one["mill"], id=one_sign(one["mill"]), at=0.5)
    do(HERE, "attach_sign", location_id=one["mill"], prop_id=one["board"], edge=2, at=0.5, storey=0)
    do(HERE, "create_location", data={"name": "Kiosk", "rooms": [{"name": "Counter"}]}, x=300, z=0)
    do(OWN, "update_world_prop", id=one["lamp"], patch={"x": 31})
    do(NOTHING, "update_world_prop", id=one["lamp"], patch={"x": 30})
    do(OWN, "update_world_prop", id=one["lamp"], patch={"x": 31})
    do(HERE, "place_world_prop", prop_id="lamp", x=33, z=9)
    do(OWN, "update_terrain_area", id=one["area"], label="Meadow")
    do(NOTHING, "update_terrain_area", id=one["area"], label="Lawn")
    do(HERE, "add_terrain_area", kind="grass", polygon=[[20, 0], [30, 0], [30, 10], [20, 10]])
    do(OWN, "update_height_area", id=one["hill"], height_m=4)
    do(NOTHING, "update_height_area", id=one["hill"], height_m=3)
    do(OWN, "update_height_area", id=one["hill"], height_m=4)
    do(NOTHING, "update_light", id=one["light"], patch={"height_m": 3})
    do(OWN, "update_light", id=one["light"], patch={"height_m": 4})
    do(NOTHING, "update_light", id=one["light"], patch={"height_m": 3})
    do(HERE, "place_light", light=GLOW, x=36, z=5, height_m=3)
    do(OWN, "update_flight_path", id=one["drone"], speed_mps=6)
    do(NOTHING, "update_flight_path", id=one["drone"], speed_mps=5)
    do(OWN, "update_flight_path", id=one["drone"], speed_mps=6)
    do(OWN, "update_screen", prop_id=one["board"], frames=[{"text": "SHUT"}])
    do(NOTHING, "update_screen", prop_id=one["board"], frames=[{"text": "OPEN"}])
    do(OWN, "update_sign", prop_id=one["sign"], text="SHUT")
    do(HERE, "create_sign", name="New sign", text="NEW", size_m=[2, 1], colors=["#ff2fa8"])
    do(OWN, "set_prop_light", prop_id="lamp", light=GLOW)
    do(NOTHING, "set_prop_light", prop_id="lamp", light=None)
    do(OWN, "set_walk_bounds", polygon=[[-800, -900], *SQUARE[1:]])
    do(NOTHING, "set_walk_bounds", polygon=SQUARE)
    do(OWN, "set_walk_bounds", polygon=[[-800, -900], *SQUARE[1:]])
    do(OWN, "set_atmosphere", weather={"mode": "fixed", "rain": 0.5})
    do(OWN, "set_atmosphere_zone", id=one["zone"], label="Fog")
    do(NOTHING, "set_atmosphere_zone", id=one["zone"], label="Haze")
    do(HERE, "set_atmosphere_zone", label="Red", polygon=[[0, 0], [20, 0], [20, 20], [0, 20]], fog={"density": 0.02})
    do(HERE, "add_terrain_type", kind="moss", name="Moss", color="#335533")
    do(HERE, "update_terrain_type", kind="grass", puddles=0.2)
    do(INSIDE, "update_location", id="P", patch={"name": "Place"})
    do(HERE, "add_block_rule", name="No entry", message="Closed.", location_id="P", condition="stamina<10")
    lists = [run(*one_call[:1], **one_call[1]) for one_call in (("world_overview", {}), ("map_region", dict(min_x=-50, min_z=-50, max_x=310, max_z=300)), ("check_run", {}),
                                                                ("list_variant_overrides", {}), ("map_region", dict(min_x=12, min_z=-2, max_x=18, max_z=2)),
                                                                ("map_region", dict(min_x=34, min_z=4, max_x=38, max_z=6)))]
    run.close()
    return {"said": said, "lists": lists, "ids": one}


def one_sign(place):
    from app.models import world
    return world.get_location_by_id(place)["map3d"]["facade_signs"][0]["id"]


def single(root):
    """Every object that stands alone, read by itself and as part of the whole world; and the folders that are looked into for a place, a lamp on the map and a prop."""
    from app.core.db import get_connection
    from app.core.variant_plan import read_object, read_world
    from app.core.variant_units import lies_in, parent_of
    from app.core.world_dev_variant import UNIT_KINDS
    conn = get_connection()
    units = read_world(conn, root).units
    alone = sorted({unit[:2] for unit in units if unit[0] in UNIT_KINDS.values() and parent_of(*unit[:2]) is None})
    differ = [one for one in alone if read_object(conn, root, *one) != {unit: value for unit, value in units.items() if lies_in(unit[:2], one)}]
    looked, scandir = {}, os.scandir

    def noted(path="."):
        seen.add(os.path.relpath(path, root))
        return scandir(path)
    for one in (("place", "P"), ("world_prop", ids()["lamp"]), ("prop", "lamp")):
        seen = set()
        os.scandir = noted
        try:
            read_object(conn, root, *one)
        finally:
            os.scandir = scandir
        looked[one[0]] = sorted(folder for folder in seen if not folder.startswith(".."))
    return {"kinds": sorted({kind for kind, _ in alone}), "differ": differ, "looked": looked}


def people(root):
    """demo-one is released and comes; then World Dev writes to it and to a character of this world."""
    from app.core import variant_release, variant_sync, world_dev_variant
    variant_release.release("demo-one")
    variant_sync.sync()
    run, said = Run(), []

    def do(expected, tool, **args):
        said.append([expected, *run(tool, **args)])

    def patch(expected, name="demo-one", **values):
        do(expected, "update_character", name=name, patch={key.replace("__", ":"): value for key, value in values.items()})
    slots = [{"hour": 8, "location": "R"}]
    patch(OWN, character_appearance=LOOKS + "tall")
    patch(NOTHING, character_appearance=LOOKS + "short")
    patch(OWN, soul__character_personality="loud\n")
    patch(NOTHING, soul__character_personality="calm\n")
    patch(NOTHING, soul__character_goals="rest")
    patch(NOTHING, home="R", schedule=slots)
    do(NOTHING, "give_items", character="demo-one", items=[{"item_id": "item_key"}])
    do(NOTHING, "place_character", name="demo-one", location_id="R")
    patch(OWN, soul__character_goals="run", character_appearance=LOOKS + "tall")
    patch(NOTHING, home="Q")
    do(HERE, "create_character", data={"character_name": "demo-own", "age": 40, "character_appearance": LOOKS + "wide"})
    patch(HERE, "demo-own", character_appearance=LOOKS + "narrow")
    patch(NOTHING, "demo-own", home="R", schedule=slots)
    marks = world_dev_variant.marks()
    run.close()
    return {"said": said, "marks": [marks.of("character", name) for name in ("demo-one", "demo-own")]}


def goes_on(root):
    from app.core import build_export
    from app.models import world
    place = world.get_location_by_id("P")
    place["rooms"] = [room for room in place["rooms"] if room["id"] != SHED]
    props = next(room for room in place["rooms"] if room["id"] == HALL)["layout"]["props"]
    next(entry for entry in props if entry["id"] == "t1")["at"] = [3.0, 1.0]
    props.append(worlds.placed("b1", "table", (5, 1)))
    assert worlds.save(place)
    assert worlds.save({**world.get_location_by_id("Q"), "name": "Pit"})
    assert worlds.save({**world.get_location_by_id("R"), "description": "Demo-one built this."})
    assert gate.make("demo-one", 30, character_appearance=LOOKS + "short", height=170)
    worlds.put(root, "characters/demo-one/soul/personality.md", "calm\n")
    assert gate.make("demo-young", 17, "human-default")
    return build_export.write_export()["number"]


def reads(root):
    from app.core import variant_page, variant_sync
    run = Run()
    before = {tool: run(tool) for tool in READ}
    run.close()
    variant_sync.sync()
    run = Run()
    after = {tool: run(tool) for tool in READ}
    narrow = {"room": run("list_variant_overrides", id=f"P/{HALL}"), "kind": run("list_variant_overrides", kind="placement"), "table": run("list_variant_overrides", id="Q"),
              "value": run("list_variant_overrides", id=ids()["hill"], kind="height_area"),
              "wrong": [run("list_variant_overrides", kind="zebra"), run("list_variant_overrides", id="zebra"), run("list_variant_overrides", kind=["prop"]),
                        run("variant_status", id="P")]}
    rows = variant_page.to_decide(variant_sync.compare())
    for x in range(60):
        assert run("place_world_prop", prop_id="lamp", x=400 + 2 * x, z=9)[1]
    many = run("list_variant_overrides", kind="world_prop")
    run.close()
    return {"before": before, "after": after, "narrow": narrow, "rows": {change: [[row["kind"], row["id"]] for row in found] for change, found in rows.items()}, "many": many}


def alone(root):
    from app.core import variant_base, variant_sync
    from app.core.build_names import Refusal
    run = Run()
    out = {"tools": [run(tool) for tool in READ], "write": run("update_location", id="P", patch={"name": "Alone"}), "overview": run("world_overview")}

    for how, error in (("refused", Refusal("not readable")), ("broken", TypeError("not readable"))):
        def damaged(*args, error=error):
            raise error
        variant_base.base_and_now = variant_base.object_now = variant_sync.compare = damaged
        out[how] = [run("update_location", id="P", patch={"name": how}), run("create_location", data={"name": f"Hut {how}", "rooms": [{"name": "Room"}]}, x=600, z=600 if how == "broken" else 700),
                    run("map_region", min_x=-50, min_z=-50, max_x=310, max_z=300), run("check_run"), run("world_overview"), run("variant_status")]
    run.close()
    return out


ROLES = {function.__name__: function for function in (town, offered, writes, single, goes_on, reads, people, alone)}


# --- the smoke ---------------------------------------------------------------------------------------------------------

def mark(line):
    """The mark at the end of the first line."""
    found = re.search(r" · (own version inside|own version|only here)$", line.partition("\n")[0])
    return found[0] if found else NOTHING


def the_world(folder):
    run = lambda root, role, **more: worlds.run(root, role, script=__file__, **more)  # noqa: E731
    base = folder / "base"
    base.mkdir()

    print("a) an ordinary world")
    said = run(base, "town")
    check("all is built", [call for call in said["said"] + said["lists"] if not call[1]], [])
    check("no line says anything", [call[2] for call in said["said"] + said["lists"] if "own version" in call[2] or "only here" in call[2] or "variant of" in call[2]], [])
    check("unknown tools", [(ok, line.partition(" — ")[0]) for _, ok, line, _ in said["unknown"][:5]], [(False, f"error: unknown tool '{tool}'") for tool in READ])
    check("... and in no list", (said["listed"], [line for _, _, line, _ in said["unknown"] if any(f" {tool}," in line for tool in READ)]), ([], []))
    check("no such manual", (said["unknown"][5][1], said["unknown"][5][2].startswith("error: no manual section 'variants'"), "variants" in said["sections"]), (False, True, False))

    mine = worlds.new_variant(folder, base, "mine", json.loads((base / "build_export/world.json").read_text())["id"])
    worlds.run(mine, "fill")

    print("b) what a variant offers")
    said = run(mine, "offered")
    people = ["variant_status", "list_variant_characters"]
    check("the tools of the roles", {name: sorted(tools) for name, tools in said["tools"].items()},
          {**{name: sorted(READ) for name in ("general", "terrain", "places", "systems")}, "characters": sorted(people)})
    check("none writes, each has its line", (said["writes"], said["lines"]), ([], list(READ)))
    check("the manual", (said["sections"][-1], said["summary"].endswith(", variants"), 0 < said["manual"] <= said["limit"], said["groups"]), ("variants", True, True, []))

    print("c) writes")
    said = run(mine, "writes")
    for expected, tool, ok, line, stored in said["said"]:
        check(f"{tool}{expected or ' (nothing)'}", (ok, mark(line), stored == line), (True, expected, True))
        if (ok, mark(line)) != (True, expected):
            print("         " + line)

    print("d) lists")
    overview, region, elements, overrides = (call[2] for call in said["lists"][:4])
    one = said["ids"]
    check("the overview begins with it", overview.partition("\n")[0].startswith('variant of the base world "base": '), True)
    check("... in one line", sum("variant of" in line for line in overview.splitlines()), 1)
    check("check_run", [mark(line) for line in elements.splitlines() if "Kiosk" in line], [HERE])
    lines = region.splitlines()
    about = lambda start: [mark(line) for line in lines if line.startswith(start)]  # noqa: E731
    check("places", (about("place P "), about("place Q "), about(f"place {one['mill']} "), [mark(line) for line in lines if '"Kiosk"' in line]),
          ([" · own version inside"], [NOTHING], [" · own version inside"], [HERE]))
    check("signs", about("sign on "), [NOTHING, HERE])
    check("world props", (about(f"prop {one['lamp']} "), about("prop ")), ([OWN], [OWN, HERE]))
    check("areas", (about("terrain "), about("height ")), ([NOTHING, HERE], [OWN]))
    check("lights", [mark(line) for line in said["lists"][5][2].splitlines() if line.startswith("light ")], [NOTHING, HERE])
    check("the flight path", [mark(line) for line in said["lists"][4][2].splitlines() if line.startswith("flight path ")], [OWN])
    check("walk bounds, weather, zones", (about("walk bounds "), about("weather: "), about("zone ")), ([OWN], [OWN], [NOTHING, HERE]))
    count = lambda text, word: int(re.search(rf"{word} (\d+)", text)[1])  # noqa: E731
    first = overrides.partition("\n")[0]
    check("the first line of the overrides counts what the lines name", (count(first, "own version"), count(first, "only here"), count(first, "hidden")), (7, 12, 1))
    check("... and the overview says the same", "7 own versions, 12 only here, 1 hidden, 0 conflicts, 0 parked" in overview, True)

    print("j) one object alone")
    said = run(mine, "single")
    check("read as in the whole world", (said["differ"], len(said["kinds"]) >= 10), ([], True))
    print("         " + ", ".join(said["kinds"]))
    check("only its own folders are looked into", said["looked"], {"place": ["world_gallery/P"], "world_prop": [], "prop": ["props/lamp"]})

    print("e) the base goes on")
    check("export 3", run(base, "goes_on"), 3)
    said = run(mine, "reads")
    check("all five answer", [call[:2] for when in ("before", "after") for call in said[when].values()], [[tool, True] for tool in READ] * 2)
    before, after = ({tool: call[2].splitlines() for tool, call in said[when].items()} for when in ("before", "after"))
    status = before["variant_status"]
    check("what waits", (status[0], status[2]), ('variant "mine" of the base world "base"', "export of the base: export 3 waits — preview_variant_sync"))
    check("... and who", status[5], "characters of the base: 2 waiting — list_variant_characters")
    preview = before["preview_variant_sync"]
    check("the preview", preview[0], "export 3 of the base: 1 deleted, 1 parked, 3 changed, 1 new")
    starts = lambda lines, word: [line.partition(" [")[0].removeprefix(word + ": ") for line in lines if line.startswith(word + ": ")]  # noqa: E731
    check("... what goes and comes", (starts(preview, "goes"), starts(preview, "comes")), ([f'room P/{SHED} "Shed" in Place'], [f'placement P/{HALL}/b1 "Table" in Place › Hall']))
    check("... is parked", [re.sub(r"/[^/ ]+ ", "/* ", line) for line in starts(preview, "is parked")], [f'placement P/{SHED}/* "Lamp" in Place › Shed'])
    check("... changes", [line for line in starts(preview, "changes")][:1], ['place Q "Quarry": name'])
    table = f'conflict: placement P/{HALL}/t1 "Table" in Place › Hall [location_id P, room_id {HALL}, place_id t1]'
    value = lambda x, z: f'{{"at": [{x}, {z}], "yaw": 0}}'  # noqa: E731
    conflict = [table, f"  #position (both changed): here {value(2.0, 2.0)}, base now {value(3.0, 1.0)}, at the last sync {value(1.0, 1.0)}"]
    check("the conflict", before["list_variant_conflicts"], ["conflicts 1 (placement 1) · stands wrongly 0 · names somebody who is not here 0", *conflict])
    status = after["variant_status"]
    check("after the sync", (status[1].startswith("last sync: took over export 3, "), status[1].endswith("(1 new, 2 changed, 1 deleted, 1 parked)"), status[2]),
          (True, True, "export of the base: none waits, this world stands at the newest one"))
    check("... one parked", status[4], "not as the base has it: 6 own versions, 11 only here, 1 hidden, 1 conflicts, 1 parked")
    check("... nothing comes", after["preview_variant_sync"][0], "export 3 of the base: a sync would change nothing")
    looked = after["list_variant_conflicts"]
    check("... the conflict is still there", (looked[0], looked[1:3]), ("conflicts 1 (placement 1) · stands wrongly 1 (placement 1) · names somebody who is not here 1 (place 1)", conflict))
    check("... the lamp stands in the new table", (looked[3].startswith(f"stands wrongly: placement P/{HALL}/"), looked[3].endswith(f': overlaps — placement P/{HALL}/b1 "Table" in Place › Hall')),
          (True, True))
    check("... and R names somebody", looked[4:], ['names demo-one: place R "Ridge": description'])
    check("the characters", after["list_variant_characters"][1:], ["demo-one — waiting", "demo-young — waiting; the base does not accept it: under 18"])

    print("f) ids")
    rows, lines = said["rows"], after["list_variant_overrides"]
    named = [[kind, ident] for change in ("own", "only_here", "hidden") for kind, ident in rows[change]]
    found = [said_in.groups("") for line in lines[1:] if (said_in := re.match(r"(?:own version|only here|hidden): (\w+)(?: ([^ ]+?))?(?::? |:?$)", line))]
    more = re.match(r"more: (\d+)", lines[-1])
    check("they are those of a decision", ([list(one) for one in found], len(named) - len(found)), (named[:len(found)], int(more[1]) if more else 0))
    room, kind, same = (said["narrow"][how][2].splitlines() for how in ("room", "kind", "table"))
    check("a room", room[0], "only here 2 (placement 1, room_light 1) · hidden 1 (placement 1)")
    check("a kind", kind[0], "only here 1 (placement 1) · hidden 1 (placement 1)")
    check("the hidden lamp", (room[-1], kind[-1]), (f'hidden: placement P/{HALL}/l1 "Lamp" in Place › Hall [location_id P, room_id {HALL}, place_id l1]',) * 2)
    check("a value", said["narrow"]["value"][2].splitlines()[1:], [f'own version: height_area {one["hill"]} "Hill"', "  height_m: here 4.0, base 3.0"])
    check("nothing", same, ["nothing of this differs from the base"])
    check("refused", [(ok, line.partition(" — ")[0][:40]) for _, ok, line, _ in said["narrow"]["wrong"]],
          [(False, "error: 'kind' must be one of: activity, "), (False, "error: no object 'zebra' here or in the "), (False, "error: 'kind' must be a string"),
           (False, "error: unknown variant_status key(s) id")])

    print("g) a long list")
    many = said["many"][2]
    shown = many.splitlines()
    check("within the limit, and all are counted", (len(many) <= 1500, len(shown) - 2 + int(re.match(r"more: (\d+) — ", shown[-1])[1])), (True, 62))

    print("i) characters")
    crew = worlds.copy_world(mine, "crew")
    said = run(crew, "people")
    for expected, tool, ok, line, _ in said["said"]:
        check(f"{tool}{expected or ' (nothing)'}", (ok, mark(line)), (True, expected))
        if (ok, mark(line)) != (True, expected):
            print("         " + line)
    check("the marks of a list", said["marks"], [OWN, HERE])

    print("h) without its base")
    base.rename(folder / "elsewhere")
    said = run(mine, "alone", noisy=True)
    answers = {tool: (ok, line) for tool, ok, line, _ in said["tools"]}
    check("the lists are refused", [tool for tool, (ok, line) in answers.items() if not ok and line.startswith("error: The base has no build export at ")], list(READ[1:]))
    check("the status says so", (answers[READ[0]][0], [line.split(" at ")[0] for line in answers[READ[0]][1].splitlines()[2:3]], answers[READ[0]][1].splitlines()[5]),
          (True, ["export of the base: the base cannot be read: The base has no build export"], "characters of the base: not known — list_variant_characters"))
    check("the overview too", said["overview"][2].startswith('variant of the base world "base": cannot be compared with the base now: '), True)
    check("a write still has its mark", (said["write"][1], mark(said["write"][2])), (True, OWN))
    for how in ("refused", "broken"):
        write, new, region, elements, overview, status = said[how]
        check(f"{how}: one that cannot be compared has none", ([write[1], new[1]], [mark(write[2]), mark(new[2])], write[2]), ([True] * 2, [NOTHING] * 2, f'updated location P "{how}": name; complete'))
        for what, call in (("the map", region), ("check_run", elements)):
            check(f"{how}: {what} says why", (call[1], call[2].splitlines()[0]), (True, "own versions are not marked: not readable"))
            check("... on no other line", {mark(line) for line in call[2].splitlines()[1:]}, {NOTHING})
        check(f"{how}: overview and status answer", (overview[1], status[1], "cannot be compared with the base now: not readable" in overview[2]), (True, True, True))


def main():
    with tempfile.TemporaryDirectory(prefix="wd-variant-") as folder:
        os.environ["ANIMATION_CLIPS_DIR"] = str(Path(folder) / "clips")
        the_world(Path(folder))
    print(f"{len(worlds.FAILURES)} failures" + "".join(f"\n  {label}" for label in worlds.FAILURES))
    return 1 if worlds.FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        root, role, *args = sys.argv[2:]
        from app.core import paths
        paths.init(Path(root))      # open_world does it too; said here for smoke_scripts_storage_lint.py
        worlds.open_world(Path(root))
        print("=> " + json.dumps({**worlds.ROLES, **ROLES}[role](Path(root), *args)))
    else:
        sys.exit(main())
