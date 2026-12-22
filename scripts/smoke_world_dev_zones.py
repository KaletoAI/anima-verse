#!/usr/bin/env python3
"""Smoke: World Dev tools for atmosphere zones — set_atmosphere_zone,
delete_atmosphere_zone, the zone lines of the read tools, and the undo.

A temp world (paths.init BEFORE any world-DB import), an EMPTY
ANIMATION_CLIPS_DIR; no server, no LLM. Every tool step goes through
world_dev_tools.run_tool exactly as the agent loop calls it.

Usage:
    ./.venv/bin/python scripts/smoke_world_dev_zones.py

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------

A step that refuses writes one journal row of kind "refused" without target and
inverse (run_tool); "nothing journaled" below means exactly that and no more.

(a) Create. No label, no outline, polygon AND from_area, an unknown id, an
    unknown key, blend_m 301, priority 1.5, a bow tie, 65 points, an outline
    that repeats its first point -> refused, no zone stored. The square
    (0,0)-(100,100), preset rain_night, fog end 120, blend 120, priority 10 ->
    line 'zone <id> "Neon": 4 points, blend 120 m, priority 10; preset
    rain_night + own fog; weather fixed — rain 0.5, wetness 0.5 (= rain), wind
    0.25 toward 90°' (rain_night's weather), id zone-<8 hex>, one payload zone.
(b) from_area. L (0,0) (40,0) (40,20) (20,20) (20,40) (0,40): the same 6 points.
    Squares x 0…10 and x 20…30, both z 0…10: hull (0,0) (30,0) (30,10) (0,10).
    A 200-point circle: 64 points (simplified to the limit). A stored bow tie:
    refused with the hint to send 'polygon'. A height area, an unknown id, an
    empty list: refused. Moving the terrain area afterwards: zone unchanged.
(c) Change by id. blend_m 60 keeps everything else; fog null inherits again (no
    key fog); the same again -> "nothing to change"; from_area replaces the
    outline only; preset "default" is stored and its line says today's look.
(d) A world change that breaks an inheriting zone. Zone fog {start_m 150} over the
    default end 520 is fine; set_atmosphere{fog {end_m 100, start_m 50}} leaves
    150 >= 100 in the zone -> refused with the label, nothing journaled. The
    zone tools the same way: fog {start_m 599} on that zone (599 >= 520).
(e) Readers. world_overview has one line per zone; map_region lists the zone in
    its box with its weather and, with polygons, its outline; far away it says
    "nothing in this box" as before. check_lights without budget: the zone square
    0…100 with blend 120 and rain_night's 16 lamps. Box x 150…200, z 0…50: 50 m
    away -> 16 (zone "Neon"). Box from (180,180): hypot(80,80) = 113.1 < 120 ->
    16; from (190,190): hypot(90,90) = 127.3 -> 6 (unset). Box from x 220: 120 m,
    weight 0 -> 6. A world budget of 20 beats the 16; world preset neon_night
    alone counts with its 16 as the world's setting. 32 zones: the overview shows
    the first few and points to map_region; a 33rd is refused.
(f) Undo. Turn 1 creates two zones, turn 2 changes one and deletes the other;
    undoing turn 2 gives the world config back byte for byte, undoing the run
    leaves the one from before the run (no atmosphere key). Deleting the last zone
    leaves no key either. A zone changed by Setup after the run: the preview says "the
    atmosphere zones setting was changed since", the discard skips and is
    incomplete, the foreign value stays.
(g) Roles: terrain has both tools, places neither. The manuals stay below
    16 000 characters and name the two tools.
"""
from __future__ import annotations

import atexit
import json
import math
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_zones_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_zones_"))
paths.init(STORAGE)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import atmosphere as atm  # noqa: E402
from app.core import config_admin, config_scope  # noqa: E402
from app.core import world_dev_roles as roles  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402
from app.models import heightfield, terrain  # noqa: E402

failures = []
UNSET = config_admin.UNSET
SETTINGS, ZONES = atm.SETTING_PATH, atm.ZONES_PATH
SQUARE = [[0, 0], [100, 0], [100, 100], [0, 100]]


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def call(rid, turn, tool, args):
    return wt.run_tool(wt.ToolCtx(run_id=rid, turn=turn), tool, args)


def stored():
    value = config_admin.world_values([ZONES])[ZONES]
    return [] if value == UNSET else value


def zone(ident):
    return next((z for z in stored() if z["id"] == ident), {})


def world_part():
    """The world config as the file holds it (what ships anyway is pruned on save)."""
    return json.dumps(config_scope.prune(config_admin.layer_part(config_scope.WORLD)), ensure_ascii=False)


def new_run(name):
    """A fresh run; only one may be open, so the one before is closed."""
    if wr.open_run():
        wr.set_status(wr.open_run()["id"], "rolled_back")
    return wr.create_run(name, "m", "p", "u", 60, 300000)


def file_keys():
    return set(json.loads(paths.get_config_path().read_text(encoding="utf-8")))


def new_id(res):
    found = re.search(r"zone-[0-9a-f]{8}\b", res.line)
    return found.group(0) if found else ""


def refused(label, rid, tool, args, needle):
    """Refused with the needle in the text, nothing written, and the one new journal row is a bare refusal."""
    before, rows = world_part(), len(wr.entries(rid, writes_only=False))
    res = call(rid, 1, tool, args)
    now = wr.entries(rid, writes_only=False)  # newest first
    new = now[:len(now) - rows]
    check(label, not res.ok and needle in res.line, res.line)
    check(label + " — nothing journaled", world_part() == before and not res.wrote and len(new) == 1
          and new[0]["kind"] == "refused" and not new[0].get("target_kind") and not new[0].get("inverse"), new)


def points(ring):
    return {(float(x), float(z)) for x, z in ring}


EMPTY = world_part()
R = new_run("zonesA")

print("(a) create")
Z = "set_atmosphere_zone"
base = {"label": "X", "polygon": SQUARE}
for label, args, needle in (
        ("no label", {"polygon": SQUARE}, "'label'"),
        ("no outline", {"label": "X"}, "from_area"),
        ("both outlines", {**base, "from_area": "a"}, "from_area"),
        ("unknown id", {"id": "zone-00000000", "blend_m": 5}, "no atmosphere zones yet"),
        ("unknown key", {**base, "rain": 1}, "rain"),
        ("blend 301", {**base, "blend_m": 301}, "0…300"),
        ("priority 1.5", {**base, "priority": 1.5}, "-100…100"),
        ("preset", {**base, "preset": "foggy"}, "neon_night"),
        ("bow tie", {**base, "polygon": [[0, 0], [40, 40], [40, 0], [0, 40]]}, "crosses itself"),
        ("65 points", {**base, "polygon": [[math.cos(i * math.tau / 65) * 50, math.sin(i * math.tau / 65) * 50]
                                           for i in range(65)]}, "3…64"),
        ("closed ring", {**base, "polygon": SQUARE + [[0, 0]]}, "first point")):
    refused(f"(a) {label}", R, Z, args, needle)
res = call(R, 1, Z, {"label": "Neon", "polygon": SQUARE, "preset": "rain_night", "fog": {"end_m": 120},
                     "blend_m": 120, "priority": 10})
NEON = new_id(res)
check("(a) line", res.ok and res.line == (
    f'zone {NEON} "Neon": 4 points, blend 120 m, priority 10; preset rain_night + own fog; weather fixed — '
    'rain 0.5, wetness 0.5 (= rain), wind 0.25 toward 90°'), res.line)
payload = atm.get_atmosphere_zones() or []
check("(a) one payload zone", len(payload) == 1 and payload[0]["id"] == NEON
      and payload[0]["atmosphere"]["fog"]["end_m"] == 120.0, payload)
rows = [e for e in wr.entries(R) if e["kind"] == "write"]
check("(a) journal", len(rows) == 1 and rows[0]["target_kind"] == "world_setting"
      and rows[0]["target_id"] == "atmosphere_zones"
      and rows[0]["inverse"]["op"] == "restore_world_setting", rows)
call(R, 1, "delete_atmosphere_zone", {"id": NEON})

print("(b) from_area")
L = [[0, 0], [40, 0], [40, 20], [20, 20], [20, 40], [0, 40]]


def area(ring):
    return terrain.save_area({"kind": "grass", "polygon": ring})["id"]


ELL = area(L)
LEFT, RIGHT = area([[0, 0], [10, 0], [10, 10], [0, 10]]), area([[20, 0], [30, 0], [30, 10], [20, 10]])
ROUND = area([[100 * math.cos(i * math.tau / 200), 100 * math.sin(i * math.tau / 200)] for i in range(200)])
TIE = area([[0, 0], [40, 40], [40, 0], [0, 40]])
HILL = heightfield.save_height_area({"polygon": SQUARE, "height_m": 5, "falloff_m": 5})["id"]
res = call(R, 1, Z, {"label": "Ell", "from_area": ELL})
ell = new_id(res)
check("(b) the L keeps its corner", res.ok and "6 points" in res.line and points(zone(ell)["polygon"]) == points(L),
      res.line)
check("(b) defaults in the line", "blend 80 m, priority 0; inherits the world; weather off" in res.line, res.line)
terrain.save_area({"id": ELL, "kind": "grass", "polygon": [[x + 500, z] for x, z in L]}, must_exist=True)
check("(b) a moved area leaves the zone alone", points(zone(ell)["polygon"]) == points(L), zone(ell))
res = call(R, 1, Z, {"label": "Two", "from_area": [LEFT, RIGHT]})
check("(b) hull of two", res.ok and points(zone(new_id(res))["polygon"]) == {(0, 0), (30, 0), (30, 10), (0, 10)},
      (res.line, stored()))
res = call(R, 1, Z, {"label": "Round", "from_area": [ROUND]})
check("(b) 200 points become 64", res.ok and len(zone(new_id(res)).get("polygon") or []) == 64, res.line)
for label, value, needle in (("height area", HILL, "height area"), ("unknown area", "nope", "nope"),
                             ("empty list", [], "from_area"), ("a number", 5, "from_area"),
                             ("bow tie", TIE, "send 'polygon'")):
    refused(f"(b) {label}", R, Z, {"label": "X", "from_area": value}, needle)

print("(c) change by id")
wu.undo(R)
check("(c) the undo left no key", world_part() == EMPTY and "atmosphere" not in file_keys(), world_part()[-300:])
C = new_run("zonesC")
NEON = new_id(call(C, 1, Z, {"label": "Neon", "polygon": SQUARE, "preset": "rain_night", "fog": {"end_m": 120},
                             "blend_m": 120, "priority": 10}))
was = zone(NEON)
res = call(C, 1, Z, {"id": NEON, "blend_m": 60})
check("(c) blend only", res.ok and zone(NEON) == {**was, "blend_m": 60}, zone(NEON))
res = call(C, 1, Z, {"id": NEON, "fog": None})
check("(c) fog null inherits", res.ok and zone(NEON) == {k: v for k, v in {**was, "blend_m": 60}.items()
                                                         if k != "fog"}, zone(NEON))
rows = len([e for e in wr.entries(C) if e["kind"] == "write"])
res = call(C, 1, Z, {"id": NEON, "fog": None})
check("(c) same again", res.ok and res.line == "nothing to change"
      and len([e for e in wr.entries(C) if e["kind"] == "write"]) == rows, res.line)
res = call(C, 1, Z, {"id": NEON, "from_area": LEFT})
check("(c) a new outline keeps the look", res.ok and points(zone(NEON)["polygon"]) == {(0, 0), (10, 0), (10, 10), (0, 10)}
      and zone(NEON)["preset"] == "rain_night", zone(NEON))
res = call(C, 1, Z, {"id": NEON, "preset": "default"})
check("(c) default is stored", res.ok and zone(NEON).get("preset") == "default" and "today's look" in res.line, res.line)
refused("(c) unknown id lists the zones", C, Z, {"id": "zone-00000000", "blend_m": 5}, NEON)
refused("(c) label null", C, Z, {"id": NEON, "label": None}, "'label'")
refused("(c) delete an unknown id", C, "delete_atmosphere_zone", {"id": "zone-00000000"}, NEON)

print("(d) a world change that breaks a zone")
res = call(C, 1, Z, {"label": "Haze", "polygon": SQUARE, "fog": {"start_m": 150}})
HAZE = new_id(res)
check("(d) zone fog from 150", res.ok, res.line)
refused("(d) world fog end 100", C, "set_atmosphere", {"fog": {"start_m": 50, "end_m": 100}}, 'zone "Haze"')
refused("(d) zone fog start 599", C, Z, {"id": HAZE, "fog": {"start_m": 599}}, "must lie below")
res = call(C, 1, "set_atmosphere", {"fog": {"end_m": 400}})
check("(d) a fitting world change goes through", res.ok and "fog 220–400 m" in res.line, res.line)
wu.undo(C)
check("(d) undone", world_part() == EMPTY, world_part()[-300:])

print("(e) readers")
E = new_run("zonesE")
for ident in (ELL, LEFT, RIGHT, ROUND, TIE):
    terrain.delete_area(ident)
heightfield.delete_height_area(HILL)


def box(x0, z0, x1, z1, **more):
    return {"min_x": x0, "min_z": z0, "max_x": x1, "max_z": z1, **more}


FAR = box(1000, 1000, 1050, 1050)
far_lights = call(E, 1, "check_lights", FAR).line
check("(e) no zone, no zone line", "zone" not in call(E, 1, "world_overview", {}).line)
NEON = new_id(call(E, 1, Z, {"label": "Neon", "polygon": SQUARE, "preset": "rain_night", "blend_m": 120}))
line = f'zone {NEON} "Neon": 4 points, blend 120 m, priority 0; preset rain_night; weather fixed — rain 0.5'
check("(e) overview", line in call(E, 1, "world_overview", {}).line, call(E, 1, "world_overview", {}).line)
res = call(E, 1, "map_region", box(50, 50, 60, 60))
check("(e) map_region", line in res.line and "bbox (0,0)-(100,100)" in res.line, res.line)
res = call(E, 1, "map_region", box(50, 50, 60, 60, polygons=True))
check("(e) map_region with the outline", "polygon [[0,0],[100,0],[100,100],[0,100]]" in res.line, res.line)
check("(e) map_region far away", call(E, 1, "map_region", FAR).line == "nothing in this box")
for label, where, want in (("50 m away", box(150, 0, 200, 50), 'light budget 16 (zone "Neon")'),
                           ("corner 113 m", box(180, 180, 200, 200), 'light budget 16 (zone "Neon")'),
                           ("corner 127 m", box(190, 190, 200, 200), "light budget 6 (unset:"),
                           ("120 m away", box(220, 0, 230, 50), "light budget 6 (unset:"),
                           ("around the zone", box(-10, -10, 200, 200), 'light budget 16 (zone "Neon")')):
    res = call(E, 1, "check_lights", where)
    check(f"(e) lights {label}", want in res.line, res.line)
check("(e) lights far away as before", call(E, 1, "check_lights", FAR).line == far_lights, far_lights)
res = call(E, 1, "check_lights", {**box(0, 0, 50, 50), "budget": 8})
check("(e) lights with a budget", "light budget 8 (tried)" in res.line, res.line)
call(E, 1, "set_atmosphere", {"light_budget": 20})
res = call(E, 1, "check_lights", box(0, 0, 50, 50))
check("(e) the world's 20 beats 16", "light budget 20 (world setting)" in res.line, res.line)
call(E, 1, "set_atmosphere", {"preset": "neon_night"})
res = call(E, 1, "check_lights", FAR)
check("(e) a world preset brings its budget", "light budget 16 (world setting)" in res.line, res.line)
config_admin.set_world_values({ZONES: [{"id": f"zone-{i:08x}", "label": f"Z{i}", "polygon": SQUARE} for i in range(32)]})
res = call(E, 1, "world_overview", {})
check("(e) 32 zones are capped in the overview", res.line.count("zone zone-") < 8 and "map_region shows" in res.line
      and "backdrop:" in res.line and "terrain kinds:" in res.line, res.line)
refused("(e) no 33rd zone", E, Z, {"label": "One more", "polygon": SQUARE}, "at most 32")
config_admin.set_world_values({ZONES: UNSET, SETTINGS: UNSET})

print("(f) undo")
F = new_run("zonesF")
A = new_id(call(F, 1, Z, {"label": "A", "polygon": SQUARE, "sky": {"horizon_day": "#AABBCC"}, "blend_m": 12.5}))
B = new_id(call(F, 1, Z, {"label": "B", "polygon": [[200, 0], [300, 0], [250, 80]], "preset": "dusk"}))
before = world_part()
check("(f) change", call(F, 2, Z, {"id": A, "label": "A2", "preset": None, "priority": -3}).ok)
res = call(F, 2, "delete_atmosphere_zone", {"id": B})
check("(f) delete", res.ok and [z["id"] for z in stored()] == [A] and "B" in res.line, res.line)
out = wu.undo(F, turn=2)
check("(f) turn 2 undone byte for byte", out["complete"] and world_part() == before, (out, world_part()[-300:]))
out = wu.undo(F)
check("(f) the run leaves no key", out["complete"] and world_part() == EMPTY, (out, world_part()[-300:]))
G = new_run("zonesG")
A = new_id(call(G, 1, Z, {"label": "A", "polygon": SQUARE}))
call(G, 1, "delete_atmosphere_zone", {"id": A})
check("(f) the last deletion leaves no key", world_part() == EMPTY and "atmosphere" not in file_keys(),
      world_part()[-300:])
A = new_id(call(G, 1, Z, {"label": "A", "polygon": SQUARE}))
config_admin.set_world_values({ZONES: [{**stored()[0], "blend_m": 33}]})
prev = wu.discard_preview(G)
text = "\n".join(prev if isinstance(prev, list) else prev.get("lines", []))
check("(f) preview names the zones", "the atmosphere zones setting was changed since" in text, prev)
out = wu.undo(G)
check("(f) the discard skips them", not out["complete"]
      and any(s.get("reason") == wu.REASON_CHANGED for s in out["skipped"]), out)
check("(f) the foreign value stays", zone(A).get("blend_m") == 33, stored())

print("(g) roles and manuals")
for tool in (Z, "delete_atmosphere_zone"):
    check(f"(g) {tool}", roles.ROLES["terrain"].allows(tool) and not roles.ROLES["places"].allows(tool)
          and tool in wt.render_manual("atmosphere"))
for section in ("atmosphere", "weather"):
    check(f"(g) manual {section} below 16 000", len(wt.render_manual(section)) < 16000)

print()
if failures:
    print(f"FAILED: {len(failures)}")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("all ok")
