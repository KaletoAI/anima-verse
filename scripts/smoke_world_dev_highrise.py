#!/usr/bin/env python3
"""Smoke: high-rise hulls, facade signs and world styles through World Dev (Paket 5, stage 2).

Usage:
    ./.venv/bin/python -m scripts.smoke_world_dev_highrise

A temp world, no server, no LLM, media OFF; every call goes through
world_dev.registry.run_tool as the agent loop calls it.

WHERE THE EXPECTED VALUES COME FROM
-----------------------------------
The house: one closed room x -6…6, y -4…4 on level 0, storey height 3 m, the
pin at (100, 50). Its contour is that rectangle, so edge 0 runs along the north
(12 m), 1 east (8 m), 2 south (12 m), 3 west (8 m).

(a) A sign band 3 x 0.8 m is 0.12 m deep (sign_mesh sheet). On edge 2 at 0.5,
    storey 0, without a hull: the wall's outer face stands WALL_THICKNESS / 2
    south of the plan line y = 4, the sign's centre 0.06 m further: z = 50 + 4 +
    WALL_THICKNESS / 2 + 0.06, x = 100, yaw 0, lower edge = head of storey 0
    (floor of storey 1 = 3 + 0.08) - 0.1 - 0.8 = 2.18 m.
(b) After build_hull beton_neon the wall's outer face is the style's
    (wall_offsets), and storey 3 centres the sign: floor 9.08, head 12.08 ->
    lower edge 9.08 + (3 - 0.8) / 2 = 10.18 m.
(c) Turning the place by 90 degrees turns the sign with it: local (0, 4 + d) ->
    world (100 + 4 + d, 50), yaw 90.
(d) The row carries base = the pin, blocks nobody, and stands in the light check.
(e) Refusals write nothing: unknown edge, a sign over the end of the wall, a
    storey that is not there, two signs over each other, a prop that is no sign,
    a roof sign on a wall, storeys_total 41, party edge 7, an unknown key.
(f) Undo of a turn takes the turn's signs, hull options and style away again.
(g) set_building_style: unknown keys and values outside the range are refused
    with their path; a good one is listed as the world's own and usable; the
    shipped file stays untouched.
(h) Five shipped styles from before (all but beton_neon) build byte-identical
    jobs: their descriptions carry none of the new keys, checked against the
    commit before this stage in scripts/smoke_hull_fittings.py.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
TMP = Path(tempfile.mkdtemp(prefix="smoke_wd_highrise_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(TMP / "clips")
from app.core import paths  # noqa: E402

paths.init(TMP)
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()
from app.core import hull_styles, props, sign_props  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import read as wt_read, registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402
from app.core.hull_walls import wall_offsets  # noqa: E402
from app.core.scene_recipe import WALL_THICKNESS  # noqa: E402
from app.models import world, world_props  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def call(rid, turn, tool, args):
    return wt.run_tool(wt.ToolCtx(run_id=rid, turn=turn), tool, args)


def near(a, b, tol=0.011):
    return abs(a - b) <= tol


def signs():
    return [r for r in world_props.payload_rows() if r.get("attached")]


rid = wr.create_run("t", "m", "p", "u", 60, 300000, media_enabled=False)
made = call(rid, 1, "create_location", {"data": {"name": "Tower", "rooms": [{"name": "Lobby"}],
                                                 "map3d": {"boundary": [[-9, -7], [9, -7], [9, 7], [-9, 7]]}},
                                        "x": 100, "z": 50})
lid = next(l["id"] for l in world.list_locations() if l["name"] == "Tower")
room = next(r["id"] for r in world.get_location_by_id(lid)["rooms"] if not str(r["id"]).startswith("__"))
got = call(rid, 1, "set_room_layout", {"location_id": lid, "layout": {"rooms": [
    {"id": room, "x": -6, "y": -4, "w": 12, "d": 8, "openings": [
        {"edge": 2, "at": 0.5, "width_m": 1.2, "type": "door", "to": "outside"}]}]}})
check("setup: the floor plan stands", got.ok, got.line)
got = call(rid, 1, "create_sign", {"name": "Ramen", "text": "RAMEN", "size_m": [3, 0.8], "colors": ["#ff2fa8"]})
band = next(p["id"] for p in props.list_props(read_only=True) if p["name"] == "Ramen")
check("setup: the band exists", bool(sign_props.signs(band)), got.line)
call(rid, 1, "create_sign", {"name": "Hotel", "text": "HOTEL", "form": "roof", "size_m": [5, 1.6], "colors": ["#22e0ff"]})
hotel = next(p["id"] for p in props.list_props(read_only=True) if p["name"] == "Hotel")

print("(a) a sign on the bare plan wall")
got = call(rid, 2, "attach_sign", {"location_id": lid, "prop_id": band, "edge": 2, "at": 0.5, "storey": 0})
check("attach_sign is accepted", got.ok, got.line)
check("the edges are listed with direction and length",
      "0 N 12.0 m" in got.line and "1 E 8.0 m" in got.line and "2 S 12.0 m" in got.line and "3 W 8.0 m" in got.line, got.line)
row = signs()[0] if signs() else {}
d = WALL_THICKNESS / 2 + 0.06
check("x and z", row and near(row["x"], 100) and near(row["z"], 54 + d), row)
check("yaw and lower edge", row and row["yaw_deg"] == 0 and near(row["offset_y"], 2.18), row)
print("(d) what the row carries")
check("base is the pin, nothing blocks", row and row["base"] == [100.0, 50.0] and not row.get("blocks"), row)
check("its light counts in check_lights", "1 light sources" in call(rid, 2, "check_lights", {
    "min_x": 80, "min_z": 30, "max_x": 120, "max_z": 70}).line or row.get("light"), row.get("light"))
from app.core import walk_blockers  # noqa: E402
check("no walk blocker", not [b for b in walk_blockers.snapshot().get("boxes") or [] if "loc:" in str(b.get("id"))])

print("(b) the hull with its options")
got = call(rid, 3, "build_hull", {"location_id": lid, "style": "beton_neon", "storeys_total": 12, "party_edges": [1],
                                  "shopfront": True, "balconies": {"storeys": [2, 4]},
                                  "signs": [{"prop_id": band, "edge": 2, "at": 0.5, "storey": 3},
                                            {"prop_id": hotel, "edge": 2, "at": 0.5, "storey": "roof"}]})
check("build_hull takes every option", got.ok, got.line)
desc = world.get_location_by_id(lid)["map3d"].get("hull_description") or {}
over = desc.get("overrides") or {}
check("they are stored", over.get("storeys_total") == 12 and over.get("party_edges") == [1] and over.get("shopfront")
      and over.get("filler_windows") and (over.get("balconies") or {}).get("storeys") == [2, 4], over)
check("the line says that media are off", "media are off" in got.line, got.line)
style = hull_styles.get_style("beton_neon")
outer = wall_offsets(style, 3)[1]
rows = signs()
check("storey 3: wall face of the style, centred in the storey",
      len(rows) == 2 and near(rows[0]["z"], 54 + outer + 0.06) and near(rows[0]["offset_y"], 10.18), rows)
roof = rows[1] if len(rows) == 2 else {}
check("the roof sign stands over the top storey (12 x 3 + 0.08)", roof and roof["offset_y"] > 36.08, roof)

print("(c) a turned place")
call(rid, 4, "place_location", {"id": lid, "x": 100, "z": 50, "yaw": 90})
rows = signs()
check("the sign turned with it", len(rows) == 2 and near(rows[0]["x"], 104 + outer + 0.06) and near(rows[0]["z"], 50)
      and near(rows[0]["yaw_deg"], 90), rows[:1])
text = call(rid, 4, "map_region", {"min_x": 80, "min_z": 30, "max_x": 120, "max_z": 70}).line
check("map_region names hull and signs", "hull beton_neon · 12 storeys" in text and "sign on " in text and "RAMEN" in text, text)
text = call(rid, 4, "get_location", {"id": lid}).line
check("get_location names hull, signs and edges", "hull beton_neon" in text and "fs_1" in text and "edges:" in text, text)

print("(e) refusals write nothing")
before = wu._norm(world.get_location_by_id(lid))
base = {"location_id": lid, "prop_id": band, "edge": 2, "at": 0.5, "storey": 1}
for label, tool, args, word in (
        ("unknown edge", "attach_sign", {**base, "edge": 9}, "edges 0, 1, 2, 3"),
        ("over the end of the wall", "attach_sign", {**base, "at": 0.02}, "'at' must be"),
        ("storey not there", "attach_sign", {**base, "storey": 12}, "0…11"),
        ("two signs over each other", "attach_sign", {**base, "storey": 3, "at": 0.55}, "over the sign"),
        ("no sign prop", "attach_sign", {**base, "prop_id": "nope"}, "no sign of create_sign"),
        ("roof sign on a wall", "attach_sign", {**base, "prop_id": hotel}, "roof"),
        ("unknown sign id", "attach_sign", {"location_id": lid, "id": "fs_9", "at": 0.4}, "fs_1"),
        ("41 storeys", "build_hull", {"location_id": lid, "style": "beton_neon", "storeys_total": 41}, "1…40"),
        ("party edge 7", "build_hull", {"location_id": lid, "style": "beton_neon", "party_edges": [7]}, "0…3"),
        ("balcony on the ground floor", "build_hull",
         {"location_id": lid, "style": "beton_neon", "storeys_total": 5, "balconies": {"storeys": [0]}}, "1…4"),
        ("unknown key", "build_hull", {"location_id": lid, "style": "beton_neon", "tower": True}, "tower")):
    got = call(rid, 5, tool, args)
    check(label, not got.ok and word in got.line, got.line)
check("nothing was written", wu._norm(world.get_location_by_id(lid)) == before)

print("change and take off")
got = call(rid, 5, "attach_sign", {"location_id": lid, "id": "fs_1", "storey": 5, "offset_m": 0.5})
rows = signs()
check("a changed sign keeps its id", got.ok and rows[0]["id"].endswith("fs_1") and near(rows[0]["offset_y"], 15.08 + 1.1 + 0.5), rows[:1])
got = call(rid, 5, "detach_sign", {"location_id": lid, "id": "fs_2"})
check("detach_sign", got.ok and len(signs()) == 1, got.line)

print("(g) styles of this world")
shipped = (hull_styles.SHARED_DIR / "beton_neon.json").read_bytes()
for label, args, word in (
        ("new without base", {"style_id": "slum_rot", "changes": {"weathering": 1}}, "base"),
        ("unknown key", {"style_id": "slum_rot", "base": "beton_neon", "changes": {"colour": "#ff0000"}}, "colour is unknown"),
        ("share over 1", {"style_id": "slum_rot", "base": "beton_neon", "changes": {"fittings": {"ac_units": 3}}}, "fittings.ac_units"),
        ("unknown surface", {"style_id": "slum_rot", "base": "beton_neon", "changes": {"materials": {"wall": "cheese"}}}, "cheese"),
        ("bad glow", {"style_id": "slum_rot", "base": "beton_neon", "changes": {"window_glow": {"fraction": 2}}}, "fraction")):
    got = call(rid, 6, "set_building_style", args)
    check(label, not got.ok and word in got.line, got.line)
got = call(rid, 6, "set_building_style", {"style_id": "slum_rot", "base": "beton_neon", "changes": {
    "materials": {"wall": "corrugated_steel"}, "fittings": {"ac_units": 0.7}, "window_glow": {"fraction": 0.2}}})
own = hull_styles.get_style("slum_rot") or {}
check("a good one is stored", got.ok and own.get("origin") == "world" and own["fittings"]["ac_units"] == 0.7
      and own["materials"]["wall"] == "corrugated_steel" and own["materials"]["roof"] == style["materials"]["roof"], got.line)
check("list_catalog marks it", "slum_rot" in (t := call(rid, 6, "list_catalog", {"name": "hull_styles"}).line)
      and "own style of this world" in t, t)
got = call(rid, 6, "build_hull", {"location_id": lid, "style": "slum_rot", "storeys_total": 8})
check("build_hull takes it", got.ok, got.line)
check("the signs stay when left out", len(signs()) == 1, signs())
check("the shipped file is untouched", (hull_styles.SHARED_DIR / "beton_neon.json").read_bytes() == shipped)

print("(f) undo")
rep = wu.undo(rid, turn=6)
check("turn 6 undone: style gone, old hull back", hull_styles.get_style("slum_rot") is None
      and world.get_location_by_id(lid)["map3d"]["hull_description"]["style"] == "beton_neon", rep)
for turn in (5, 4, 3, 2):
    wu.undo(rid, turn=turn)
m3 = world.get_location_by_id(lid)["map3d"]
check("turns 2…5 undone: no hull, no sign", not m3.get("hull_description") and not m3.get("facade_signs") and not signs(), m3)

print("the manuals")
for name in ("signs", "layout"):
    text = wt_read.render_manual(name)
    check(f"{name} fits the read budget and names the tools", len(text) < 16000 and "attach_sign" in text, len(text))

print("\n" + ("FAILED: " + ", ".join(failures) if failures else "all ok"))
sys.exit(1 if failures else 0)
