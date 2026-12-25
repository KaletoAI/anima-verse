#!/usr/bin/env python3
"""Smoke: flight paths and far air traffic (Paket 6 stage 5) — geometry, payload, World Dev, undo.

Usage:
    ./.venv/bin/python scripts/smoke_flight.py

By hand:
(a) Orbit round (0,-60), radius 22, 16 m up: 72 chords of 2 * 22 * sin(2.5 deg) = 1.91925 -> 138.186 m; first point (0, -38).
(b) Points (0,10,0), (100,10,0), (100,10,100) for a car (25 m): the curve leaves at (75,0), arrives at (100,25), its middle is
    .25 * 75 + .75 * 100 = 93.75 on x and .25 * 25 = 6.25 on z. As a loop the way ends where it begins and has three corners.
    A leg of 20 m gives the curve 10 m.
(c) y counts from the ground under each point: a plateau of 3 m under the second one lifts it from 10 to 13.
(d) Searchlight at 16 m, sweep 8: range 2 * hypot(16, 8) = 35.78, intensity 8 * 16^2 = 2048.
(e) Two drones need 2 * 2 * 1 m of round trip: 12 cars (12 * 9.6 = 115.2 m) do not fit on 100 m.
(f) A screen of 3 x 1.7 m on a blimp: min(18 / 3, 6.5 / height) with the height the library gives.
(g) World Dev, media off: add, change (points replace the orbit), refusals, listings, warnings, undo of a turn and of the run.
(h) A house of 5 storeys (15 m) in the way of a drone at 10 m is named, at 20 m not.
(i) Backdrop: no key without lanes; with 3 lanes {"lanes": 3, "density": 0.4}; mountains never carry it.
"""
from __future__ import annotations

import math
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="smoke_flight_"))
os.environ["STORAGE_DIR"], os.environ["INSTANCE_DIR"] = str(TMP / "world"), str(TMP / "instance")
from app.core import paths  # noqa: E402

paths.init(TMP / "world")
from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()
from app.core import backdrop, config_admin, flight, hull_styles  # noqa: E402
from app.core import world_dev_runs as wr, world_dev_tools, world_dev_undo as wu  # noqa: E402,F401 — world_dev_tools registers the tools
from app.core.world_dev import read as wt_read, registry as wt  # noqa: E402
from app.models import heightfield as hf  # noqa: E402
from app.models import scenery, world_props  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def near(a, b, eps=1e-3):
    return abs(a - b) <= eps


def refused(label, over, word):
    try:
        flight.check_flight({**PATROL, **over})
    except ValueError as exc:
        check(f"refused: {label}", word in str(exc), str(exc))
        return
    check(f"refused: {label}", False, "accepted")


ORBIT = {"kind": "police_drone", "orbit": {"center": [0, -60], "radius": 22, "height": 16}, "count": 2, "speed_mps": 5, "searchlight": True}
PATROL = {"kind": "drone", "points": [[-40, 6, 12], [40, 6, 12]], "speed_mps": 4}
CARS = {"kind": "air_car", "points": [[0, 10, 0], [100, 10, 0], [100, 10, 100]], "speed_mps": 20}

print("(a) (b) the way")
ring = flight.shape_of(flight.check_flight(ORBIT))
check("orbit", near(flight.length_of(ring), 72 * 44 * math.sin(math.radians(2.5))) and near(flight.length_of(ring), 138.186)
      and near(math.dist(ring[0], (0, 16, -38)), 0) and ring[0] == ring[-1], (flight.length_of(ring), ring[0]))
bend = flight.shape_of(flight.check_flight(CARS))
check("the corner", all(any(math.dist(p, q) < 1e-6 for p in bend) for q in ((75, 10, 0), (93.75, 10, 6.25), (100, 10, 25))), bend)
loop = flight.shape_of(flight.check_flight({**CARS, "route": "loop"}))
check("a loop closes", loop[0] == loop[-1] and len(loop) == 3 * (flight.CURVE_STEPS + 1) + 1, len(loop))
tight = flight.shape_of(flight.check_flight({**CARS, "points": [[0, 10, 0], [20, 10, 0], [20, 10, 100]]}))
check("a short leg", any(math.dist(p, (10, 10, 0)) < 1e-6 for p in tight) and any(math.dist(p, (20, 10, 10)) < 1e-6 for p in tight), tight)
got = flight.check_flight(PATROL)
check("defaults of a drone", (got["route"], got["count"], got["sound"], got["lights"], got["searchlight"]) == ("back_and_forth", 1, True, True, None), got)
got = flight.check_flight(CARS)
check("defaults of a car", (got["route"], got["sound"]) == ("through", False), got)
check("the canonical spec is its own canon", flight.check_flight(got) == got and all(flight.check_flight(s) == s for s in [flight.check_flight(ORBIT)]))

print("refusals")
for label, over, word in (
        ("kind", {"kind": "ufo"}, "police_drone"), ("no way", {"points": None}, "either"), ("both", {"orbit": ORBIT["orbit"]}, "either"),
        ("one point", {"points": [[0, 5, 0]]}, "2…32"), ("too low", {"points": [[0, 1, 0], [9, 5, 0]]}, "point 1"), ("nan", {"points": [[0, float("nan"), 0], [9, 5, 0]]}, "point 1"),
        ("same point", {"points": [[0, 5, 0], [0, 5, .5]]}, "apart"), ("loop of two", {"route": "loop"}, "three"), ("a car turning", {"kind": "air_car", "route": "back_and_forth"}, "turn on the spot"),
        ("loop closed by hand", {"route": "loop", "points": [[0, 5, 0], [9, 5, 0], [0, 5, 0]]}, "closes itself"), ("speed", {"speed_mps": 100}, "0.5…80"),
        ("true is no number", {"speed_mps": True}, "speed_mps"), ("count", {"count": 13}, "1…12"), ("(e) too many", {"kind": "air_car", "points": [[0, 5, 0], [100, 5, 0]], "count": 12}, "do not fit"),
        ("orbit route", {"points": None, "orbit": ORBIT["orbit"], "route": "through"}, "loop"), ("tight orbit", {"kind": "blimp", "points": None, "orbit": ORBIT["orbit"]}, "at least 40"),
        ("searchlight", {"searchlight": {"sweep_m": 90}}, "searchlight.sweep_m"), ("searchlight key", {"searchlight": {"size": 1}}, "size"), ("screen on a drone", {"screen": "x"}, "only a blimp"),
        ("colour", {"color": "red"}, "#rrggbb"), ("unknown key", {"height": 3}, "height")):
    refused(label, over, word)

print("(c) (d) payload")
check("nothing without one", scenery.flight_rows() == [])
fid = scenery.save_scenery({"kind": "flight_path", "spec": ORBIT})["id"]
row = scenery.flight_rows()[0]
check("searchlight", row["searchlight"]["range_m"] == 35.78 and row["searchlight"]["intensity"] == 2048 and row["count"] == 2 and "screen" not in row, row)
hf.save_height_area({"polygon": [[90, -10], [110, -10], [110, 10], [90, 10]], "height_m": 3, "falloff_m": 1})
cid = scenery.save_scenery({"kind": "flight_path", "spec": {**CARS, "points": CARS["points"][:2]}})["id"]
line = next(r for r in scenery.flight_rows() if r["id"] == cid)["line"]
check("over the plateau", near(line[0][1], 10) and near(line[-1][1], 13), line)
for area in hf.list_height_areas():
    hf.delete_height_area(area["id"])
check("the ground is part of the cache", near(next(r for r in scenery.flight_rows() if r["id"] == cid)["line"][-1][1], 10))
from app.routes import world as routes  # noqa: E402
listed = routes.get_scenery_route()
check("route", len(listed["flights"]) == 2 and listed["scenery"][0]["text"].startswith("2 police drones circling (0,-60) at 22 m, 16 m up"), listed["scenery"][0])
check("deleted", scenery.delete_scenery(fid) and scenery.delete_scenery(cid) and scenery.flight_rows() == [])

print("(f) (g) World Dev")


def call(rid, turn, tool, args):
    return wt.run_tool(wt.ToolCtx(run_id=rid, turn=turn), tool, args)


run = wr.create_run("flight", "m", "p", "u", 60, 300000, media_enabled=False)
res = call(run, 1, "add_flight_path", {**ORBIT, "label": "Barrier"})
fid = scenery.list_scenery()[0]["id"] if res.ok else ""
check("added", res.ok and fid.startswith("fly_") and "2 police drones" in res.line and "with searchlight" in res.line, res.line)
res = call(run, 1, "create_screen", {"name": "Ad", "size_m": [3, 1.7], "frames": [{"text": "HALCYON"}]})
from app.core import props  # noqa: E402
board = next(iter(p["id"] for p in props.list_props()), "") if res.ok else ""
BLIMP = {"kind": "blimp", "points": [[-300, 90, 0], [300, 90, 0]], "speed_mps": 3, "screen": board}
res = call(run, 1, "add_flight_path", BLIMP)
row = next((r for r in scenery.flight_rows() if r["kind"] == "blimp"), {})
screen = row.get("screen") or {}
check("a blimp with its screen", res.ok and screen.get("prop_id") == board and screen["motion"]["kind"] == "screen" and screen["variants"]
      and near(screen["scale"], min(18 / 3, 6.5 / screen["height_m"]), .02), (res.line, screen))
for tool, args, word in (("add_flight_path", {**BLIMP, "screen": "nope"}, "no screen"), ("add_flight_path", {**PATROL, "path": 1}, "path"), ("update_flight_path", {"id": "fly_x", "count": 2}, "no flight path"),
                         ("update_flight_path", {"id": fid}, "nothing to change"), ("update_viaduct", {"id": fid, "width_m": 8}, "no viaduct")):
    res = call(run, 1, tool, args)
    check(f"refused: {tool} {word}", not res.ok and word in res.line and not res.wrote, res.line)
box = {"min_x": -30, "min_z": -90, "max_x": 30, "max_z": -30}
region, overview, lights = call(run, 1, "map_region", box).line, call(run, 1, "world_overview", {}).line, call(run, 1, "check_lights", box).line
check("map_region", f'flight path {fid} "Barrier" 2 police drones' in region and "blimp" not in region, region)
check("world_overview", f"flight paths: {fid}" in overview, overview)
check("check_lights counts one light each", f"2 lights more along {fid}" in lights, lights)
first = scenery.get_scenery(fid)
res = call(run, 2, "update_flight_path", {"id": fid, "points": [[0, 12, -60], [40, 12, -60]]})
now = scenery.get_scenery(fid)["spec"]
check("points replace the orbit", res.ok and now["orbit"] is None and now["route"] == "back_and_forth" and now["count"] == 2, res.line)
res = call(run, 2, "update_flight_path", {"id": fid, "orbit": ORBIT["orbit"], "searchlight": None})
now = scenery.get_scenery(fid)["spec"]
check("and back, without its light", res.ok and now["points"] is None and now["route"] == "loop" and now["searchlight"] is None, res.line)
check("no change", "nothing to change" in call(run, 2, "update_flight_path", {"id": fid, "count": 2}).line)
report = wu.undo(run, turn=2)
check("the turn is undone", scenery.get_scenery(fid) == first, report)
res = call(run, 3, "delete_scenery", {"id": fid})
check("deleted", res.ok and "flight path" in res.line and scenery.get_scenery(fid) is None, res.line)
wu.undo(run, turn=3)
check("and back again", scenery.get_scenery(fid) == first)

print("(h) houses")
res = call(run, 4, "place_building", {"x": 0, "z": 12, "footprint": [8, 8], "storeys": 5, "style": next(iter(hull_styles.load_styles()))})
house = next(iter(p["id"] for p in world_props.list_world_props()), "?")
for up, named in ((10, True), (20, False)):
    res = call(run, 4, "add_flight_path", {**PATROL, "points": [[-40, up, 12], [40, up, 12]]})
    check(f"{up} m up", res.ok and (f"goes through {house}" in res.line) == named, res.line)

print("(i) the backdrop")
res = call(run, 5, "set_backdrop", {"style": "skyline"})
check("no key without lanes", res.ok and "air_traffic" not in backdrop.get_payload()["backdrop"], res.line)
res = call(run, 5, "set_backdrop", {"style": "skyline", "air_traffic": 3})
check("three lanes", res.ok and "air traffic 3 lanes" in res.line and backdrop.get_payload()["backdrop"]["air_traffic"] == {"lanes": 3, "density": .4}, res.line)
for value in (7, -1, 1.5, True):
    check(f"refused: {value}", not call(run, 5, "set_backdrop", {"style": "skyline", "air_traffic": value}).ok)
call(run, 5, "set_backdrop", {"style": "mountains"})
check("mountains carry none", "air_traffic" not in backdrop.get_payload()["backdrop"])
report = wu.undo(run)
check("the discard leaves nothing", scenery.list_scenery() == [] and backdrop.get_payload() == {}
      and config_admin.world_values([backdrop.SECTIONS_PATH])[backdrop.SECTIONS_PATH] == config_admin.UNSET
      and wu.is_complete(report["skipped"] if isinstance(report, dict) else report), report)
text = wt_read.render_manual("motion")
check("manual", len(text) < 16000 and all(k in text for k in (*flight.FLIGHT_KEYS, *flight.KINDS, *flight.ROUTES, *flight.SEARCH)),
      [k for k in (*flight.FLIGHT_KEYS, *flight.KINDS, *flight.ROUTES, *flight.SEARCH) if k not in text])

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all ok'}")
sys.exit(1 if failures else 0)
