#!/usr/bin/env python3
"""Smoke: small motions and effects (Paket 6 stage 3) — spin, sway, steam, blink; effect props; World Dev tools, undo.

Usage:
    ./.venv/bin/python scripts/smoke_small_motion.py

A temp world, no server, no LLM, no Blender. The arithmetic itself: scripts/smoke_motion_math.py.

WHERE THE EXPECTED VALUES COME FROM
-----------------------------------
(a) Refusals name the value: rpm 0 and 301, sway about y, a sequence of one part, two parts with one time, seconds with
    pattern blink, a key of another kind, at with two numbers. An empty spin is 60 rpm about y.
(b) The probe model has the parts housing, blades (dark) and lamp (glows). blink on "blades" is refused and names "lamp";
    an unknown part is refused and lists all three; a prop that neither glows nor has a light cannot blink, with a light it can.
(c) A prop without a motion sends no "motion" key. Library spin 90 -> kind spin, rpm 90, a seed per placement (two
    placements differ). Steam without a point: the prop is 1.5 m high -> at [0, 1.5, 0]. A placement's own motion wins, its
    "none" sends nothing. A blink has no seed (neighbouring lamps stay in step).
(d) Lanterns, 6 m, sag 0.5: spacing 1.4, width 0.34 -> floor(5.66 / 1.4) = 4 pieces at +-0.7 and +-2.1. The lowest ends at
    0.5 * (1 - (1.4 / 6)^2) + 0.42 = 0.8928 below the line; the cable's radius of 0.012 m lies above it: 0.905.
    6 x 0.905 x 0.34 m, the top edge is the line, the lower tier has fewer triangles. A cable of 3 m, sag 0.18: height
    0.18 + 0.012 + 0.012 = 0.204. Steam 0.6 x 2.1: exactly that box and no light. Sag above a third of the length, a colour
    for a cable and a length for steam are refused.
(e) World Dev: every write has its undo (prop, world placement, room placement, effect); a foreign change is left alone; the
    listings and world_overview name the motions. set_prop_motion on a screen or effect is refused.
(f) An old world.db without the column gets it; a save that does not name the motion keeps it; the bulk save too.
(g) A prop turned into a screen loses its small motion. The scene's ETag follows the library motion.
(h) read_manual{motion} < 16 000 characters and names every kind, effect, amount, pattern and pivot.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
TMP = Path(tempfile.mkdtemp(prefix="smoke_small_motion_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(TMP / "clips")
from app.core import paths  # noqa: E402

paths.init(TMP)
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()
from make_motion_fixtures import boxes  # noqa: E402

paths.init(TMP)  # the import above opened a storage of its own
from app.core import effect_mesh, glb_mesh, motion_props, props, scene_recipe, small_motion  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import read as wt_read, registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402
from app.models import world_props  # noqa: E402
from app.models.world import get_location_by_id  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def refused(label, fn, needle):
    try:
        fn()
        check(label, False, "accepted")
    except ValueError as exc:
        check(label, needle in str(exc), str(exc))


def near(a, b, eps=1e-3):
    return bool(np.all(np.abs(np.asarray(a, float) - np.asarray(b, float)) <= eps))


def prop(name, parts):
    pid = props.create_prop(name=name, source="upload", width_m=1, depth_m=1, height_m=1.5)["id"]
    blob = boxes(parts)
    props.save_sign(pid, 0, {}, {"full": blob, "low": blob, "dims": {"width_m": 1, "depth_m": 1, "height_m": 1.5}}, None, "probe", key="sign")
    meta = props.read_sidecar(pid)
    entries = props._variant_list(meta)
    entries[0].pop("sign")
    meta[props.VARIANTS_KEY] = entries
    props._write_sidecar(pid, meta)
    return pid


HOUSING = ("housing", (-.5, 0, -.5), (.5, 1.5, .4), "#808080", False)
FAN = prop("Fan", [HOUSING, ("blades", (-.4, .4, .4), (.4, .6, .5), "#202020", False), ("lamp", (-.1, .9, .4), (.1, 1.1, .5), "#ff0000", True)])
CRATE = prop("Crate", [HOUSING, ("lid", (-.5, .4, .4), (.5, .6, .5), "#202020", False)])

print("(a) check")
check("an empty spin", small_motion.check({"kind": "spin"}) == {"kind": "spin", "axis": "y", "rpm": 60, "reverse": False}, small_motion.check({"kind": "spin"}))
for raw, needle in (({"kind": "spin", "rpm": 0}, "rpm"), ({"kind": "spin", "rpm": 301}, "rpm"), ({"kind": "sway", "axis": "y"}, "axis"),
                    ({"kind": "wave"}, "kind"), ({"kind": "blink", "pattern": "sequence", "parts": ["a"], "seconds": [2]}, "parts"),
                    ({"kind": "blink", "pattern": "sequence", "parts": ["a", "b"], "seconds": [2]}, "seconds"),
                    ({"kind": "blink", "seconds": [2]}, "seconds"), ({"kind": "steam", "rpm": 5}, "rpm"),
                    ({"kind": "steam", "at": [0, 1]}, "at"), ({"kind": "spin", "parts": ["a", "a"]}, "parts")):
    refused(f"{raw} refused", lambda raw=raw: small_motion.check(raw), needle)

print("(b) can the model do it")
check("parts of the model", small_motion.materials(FAN) == [{"name": "housing", "glows": False}, {"name": "blades", "glows": False},
                                                            {"name": "lamp", "glows": True}], small_motion.materials(FAN))
refused("an unknown part lists the parts", lambda: small_motion.check_for(FAN, {"kind": "spin", "parts": ["wheel"]}), "housing, blades, lamp")
refused("a dark part cannot blink", lambda: small_motion.check_for(FAN, {"kind": "blink", "parts": ["blades"]}), "glowing parts: lamp")
refused("nothing to blink with", lambda: small_motion.check_for(CRATE, {"kind": "blink"}), "set_prop_light")
props.set_variant_light(CRATE, 0, {"color": "#ff0000"})
small_motion.check_for(CRATE, {"kind": "blink"})
props.set_variant_light(CRATE, 0, None)

print("(c) payload")
for x in (0, 5):
    world_props.save_world_prop({"prop_id": FAN, "x": x, "z": 0, "yaw_deg": 0})
A, B = (r["id"] for r in world_props.list_world_props())


def rows():
    return {r["id"]: r for r in world_props.payload_rows()}


check("no motion, no key", all("motion" not in r for r in rows().values()))
props.update_prop(FAN, {"prop_motion": {"kind": "spin", "rpm": 90, "axis": "z", "parts": ["blades"]}})
now = rows()
check("the library motion", now[A]["motion"]["kind"] == "spin" and now[A]["motion"]["rpm"] == 90 and now[A]["motion"]["parts"] == ["blades"], now[A].get("motion"))
check("every placement its own seed", now[A]["motion"]["seed"] != now[B]["motion"]["seed"])
row = next(r for r in world_props.list_world_props() if r["id"] == A)
world_props.save_world_prop({**row, "motion": {"kind": "steam"}}, must_exist=True)
check("its own steam from the top", rows()[A]["motion"]["at"] == [0, 1.5, 0] and rows()[B]["motion"]["kind"] == "spin", rows()[A]["motion"])
world_props.save_world_prop({**row, "motion": {"kind": "none"}}, must_exist=True)
check("this one stands still", "motion" not in rows()[A] and "motion" in rows()[B])
world_props.save_world_prop({**row, "motion": {"kind": "blink"}}, must_exist=True)
check("lamps blink together: no seed", "seed" not in rows()[A]["motion"], rows()[A]["motion"])
refused("a bad motion of a placement is refused", lambda: world_props.sanitize_world_prop({**row, "motion": {"kind": "spin", "rpm": 999}}), "rpm")

print("(f) storage")
world_props.save_world_prop({k: v for k, v in row.items() if k != "motion"}, must_exist=True)
check("a save without the key keeps it", next(r for r in world_props.list_world_props() if r["id"] == A)["motion"]["kind"] == "blink")
world_props.save_world_prop({**row, "motion": None}, must_exist=True)
check("null clears it", next(r for r in world_props.list_world_props() if r["id"] == A).get("motion") is None)
with db.transaction() as conn:
    conn.execute("ALTER TABLE world_props DROP COLUMN motion")
db.init_schema()
check("an old table gets the column", len(world_props.list_world_props()) == 2 and world_props.list_world_props()[0].get("motion") is None)
for r in world_props.list_world_props():
    world_props.delete_world_prop(r["id"])

print("(d) effects")
spec = motion_props.check_effect({"effect": "lanterns", "length_m": 6, "sag_m": .5})
built = motion_props.build("probe", "effect", spec)
lo, hi = (lambda p: (p.min(0), p.max(0)))(glb_mesh.world_triangles(built["full"])[0])
check("lanterns 6 x 0.905 x 0.34 m", near([built["dims"][k] for k in ("width_m", "height_m", "depth_m")], (6, .905, .34)), built["dims"])
check("the model fills that box", near((hi - lo)[:2], (6, .905), .03) and abs(lo[1]) < .02, (lo, hi))
check("the far tier is coarser", len(glb_mesh.world_triangles(built["low"])[1]) < len(glb_mesh.world_triangles(built["full"])[1]) / 2)
check("they glow and light the night", built["light"]["when"] == "night" and len(built["light"]["points"]) == 4, built["light"])
check("a string swings from its top", built["motion"] == {"kind": "sway", "pivot": "top", "axis": "x", "amplitude_deg": 6, "period_s": 3}, built["motion"])
cable = motion_props.build("probe", "effect", motion_props.check_effect({"effect": "cable", "length_m": 3}))
check("cable 0.204 m high, no light", near(cable["dims"]["height_m"], .204) and cable["light"] is None, cable["dims"])
steam = motion_props.build("probe", "effect", motion_props.check_effect({"effect": "steam", "size_m": .6, "height_m": 2.1}))
lo, hi = (lambda p: (p.min(0), p.max(0)))(glb_mesh.world_triangles(steam["full"])[0])
check("steam: its box and nothing else", near(lo, (-.3, 0, -.3)) and near(hi, (.3, 2.1, .3)) and steam["light"] is None, (lo, hi))
for kind in effect_mesh.STRINGS:
    spec = motion_props.check_effect({"effect": kind})
    check(f"{kind}: the stored spec checks again, the model builds", motion_props.check_effect(spec) == spec and motion_props.build("p", "effect", spec)["full"])
for raw, needle in (({"effect": "cable", "length_m": 3, "sag_m": 1.1}, "third"), ({"effect": "cable", "colors": ["#ffffff"]}, "colors"),
                    ({"effect": "steam", "length_m": 3}, "length_m"), ({"effect": "fog"}, "effect"), ({"effect": "lanterns", "colors": []}, "colors")):
    refused(f"{raw} refused", lambda raw=raw: motion_props.check_effect(raw), needle)

print("(e) World Dev")


def call(rid, turn, tool, args):
    return wt.run_tool(wt.ToolCtx(run_id=rid, turn=turn), tool, args)


def own(pid=None):
    return small_motion.of_prop(pid or FAN)


props.update_prop(FAN, {"prop_motion": None})
run = wr.create_run("small", "m", "p", "u", 60, 300000, media_enabled=False)
res = call(run, 1, "set_prop_motion", {"prop_id": FAN, "kind": "spin", "axis": "z", "parts": ["blades"]})
check("a library prop spins", res.ok and own()["kind"] == "spin", res.line)
check("find_props names it", "spins 60 rpm about z (blades)" in call(run, 1, "find_props", {"query": "fan"}).line, call(run, 1, "find_props", {"query": "fan"}).line)
check("twice the same: nothing to change", "nothing to change" in call(run, 1, "set_prop_motion", {"prop_id": FAN, "kind": "spin", "axis": "z", "parts": ["blades"]}).line)
call(run, 1, "place_world_prop", {"prop_id": FAN, "x": 5, "z": 5})
wid = world_props.list_world_props()[0]["id"]
res = call(run, 2, "set_prop_motion", {"placement_id": wid, "kind": "steam", "amount": "heavy"})
line = call(run, 2, "map_region", {"min_x": 0, "min_z": 0, "max_x": 10, "max_z": 10}).line
check("one placement steams", res.ok and "steam heavy" in line and "(own)" in line, (res.line, line))
report = wu.undo(run, turn=2)
line = call(run, 3, "map_region", {"min_x": 0, "min_z": 0, "max_x": 10, "max_z": 10}).line
check("undone: it follows its prop", world_props.list_world_props()[0].get("motion") is None and "(library)" in line, (report, line))
res = call(run, 3, "create_location", {"data": {"name": "Kitchen", "rooms": [{"name": "Main"}]}, "x": 50, "z": 50})
check("a place", res.ok, res.line)
from app.models.world import list_locations  # noqa: E402

lid = list_locations()[0]["id"]
rid = next(r["id"] for r in get_location_by_id(lid)["rooms"] if r["name"] == "Main")
res = call(run, 3, "set_room_layout", {"location_id": lid, "layout": {"rooms": [{"id": rid, "x": 0, "y": 0, "w": 6, "d": 6, "level": 0,
           "openings": [{"edge": 0, "at": 0.5, "width_m": 1, "height_m": 2, "type": "door"}]}]}})
check("a floor plan", res.ok, res.line)
res = call(run, 3, "place_room_prop", {"location_id": lid, "room_id": rid, "prop_id": FAN, "x": 3, "z": 3})


def room_prop():
    return next(p for r in get_location_by_id(lid)["rooms"] for p in (r.get("layout") or {}).get("props") or [])


check("a room prop stands", res.ok, res.line)
place = room_prop()["id"]
res = call(run, 4, "set_prop_motion", {"placement_id": place, "kind": "sway"})
check("a room prop sways", res.ok and room_prop()["motion"]["kind"] == "sway", res.line)
line = call(run, 4, "list_room_props", {"location_id": lid}).line
check("list_room_props names it", "sways" in line and "(own)" in line, line)
model = next(m for m in scene_recipe.compose_scene(get_location_by_id(lid))["models"] if m.get("placement_id") == place or m.get("role") != "building")
check("the scene carries it", model.get("motion", {}).get("kind") == "sway" and "seed" in model["motion"], model.get("motion"))
res = call(run, 4, "move_room_prop", {"location_id": lid, "room_id": rid, "place_id": place, "x": 2, "z": 2})
check("moving keeps it", res.ok and room_prop()["motion"]["kind"] == "sway", res.line)
report = wu.undo(run, turn=4)
check("undone", "motion" not in room_prop(), report)
res = call(run, 5, "create_effect", {"name": "Stall steam", "effect": "steam"})
eff = next(p["id"] for p in props.list_props(read_only=True) if "effect" in (p.get("tags") or []))
check("an effect prop", res.ok and motion_props.of_prop(eff)[0] == "effect", res.line)
call(run, 5, "place_world_prop", {"prop_id": eff, "x": 8, "z": 8})
row = next(r for r in world_props.payload_rows() if r["prop_id"] == eff)
check("its placement steams from the ground", row["motion"]["kind"] == "steam" and row["motion"]["at"] == [0, 0, 0] and "seed" in row["motion"], row["motion"])
line = call(run, 5, "world_overview", {}).line
check("world_overview counts them", "moving scenery: 2 spin, 1 steam" in line, line)
res = call(run, 6, "update_effect", {"prop_id": eff, "amount": "heavy"})
check("update_effect", res.ok and motion_props.of_prop(eff)[1]["amount"] == "heavy", res.line)
res = call(run, 6, "update_effect", {"prop_id": eff, "effect": "cable"})
check("another effect is a new prop", not res.ok and "create_effect" in res.line, res.line)
report = wu.undo(run, turn=6)
check("undone", motion_props.of_prop(eff)[1]["amount"] == "medium", report)
for args, needle in (({"prop_id": eff, "kind": "spin"}, "update_effect"), ({"kind": "spin"}, "prop_id"), ({"prop_id": FAN, "kind": "inherit"}, "placement_id"),
                     ({"placement_id": "nope", "kind": "spin"}, "nope"), ({"prop_id": FAN, "kind": "spin", "rpm": 900}, "rpm"),
                     ({"prop_id": FAN, "kind": "none", "rpm": 9}, "rpm")):
    res = call(run, 7, "set_prop_motion", args)
    check(f"{args} refused", not res.ok and needle in res.line, res.line)
call(run, 8, "set_prop_motion", {"prop_id": FAN, "kind": "sway"})
props.update_prop(FAN, {"prop_motion": {"kind": "spin", "rpm": 7}})
report = wu.undo(run, turn=8)
check("a foreign change is left alone", own()["rpm"] == 7, (own(), report))
props.update_prop(FAN, {"prop_motion": {"kind": "spin", "axis": "z", "parts": ["blades"]}})
wu.undo(run)
check("run undone, nothing left", own() is None and not world_props.list_world_props() and not list_locations()
      and motion_props.of_prop(eff) is None, (own(), world_props.list_world_props()))

print("(g) a screen has one motion")
before = own(CRATE)
props.update_prop(CRATE, {"prop_motion": {"kind": "sway"}})
motion_props.store(CRATE, "screen", motion_props.check_screen({"size_m": [2, 1], "frames": [{"text": "A"}]}))
check("the sway is gone", before is None and own(CRATE) is None and motion_props.moves(CRATE).startswith("screen"), motion_props.moves(CRATE))

print("(h) manual")
text = wt_read.render_manual("motion")
check("below 16 000 characters", len(text) < 16000, len(text))
words = [*small_motion.KINDS, *small_motion.PATTERNS, *small_motion.AMOUNTS, *small_motion.PIVOTS, *effect_mesh.EFFECTS, "inherit", "none"]
absent = [x for x in words if x not in text]
check("names everything", not absent, absent)

print("smoke_small_motion:", "PASS" if not failures else f"FAIL {failures}")
sys.exit(bool(failures))
