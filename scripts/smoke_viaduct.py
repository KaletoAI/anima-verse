#!/usr/bin/env python3
"""Smoke: viaducts and train lines (Paket 6 stage 4) — geometry, blockers, payload, World Dev, undo.

Usage:
    ./.venv/bin/python scripts/smoke_viaduct.py

By hand:
(a) Path (-60,-19) to (60,-19), a pillar every 24 m, the first one half a spacing in: x = -48, -24, 0, 24, 48, yaw 90 (the path
    runs to +x). With 60 m of run-out the line is 240 m from -120 to 120 and (60 + 12) mod 24 = 0: x = -120, -96 … 120 = 11.
(b) Path (0,0), (100,0), (100,100): a corner of 90 deg, radius 40: the arc leaves at (60,0), arrives at (100,40), centre (60,40),
    its middle (60 + 40 sin 45, 40 - 40 cos 45) = (88.284, 11.716). Arc in ceil(90/4) = 23 chords:
    60 + 23 * 80 * sin(45/23 deg) + 60 = 182.82. A first leg of 20 m gives the arc 10 m, so the radius is 10.
(c) Two tracks on 8 m stand at -2 and +2.
(d) The rails lie deck_height_m over the highest ground on the path: a plateau of 3 m at its middle lifts 14 to 17; a run-out
    over higher ground changes nothing.
(e) Pillars of 1.6 m block (half 0.8): (0,-19) blocked, (12,-19) — between two of them — free. The terrain signature moves with
    the pillars, not with a train.
(f) 4 cars = 72 m + 20 m of room at 16 m/s = 5.75 s: every 20 s is fine; 12 cars (216 + 20) at 2 m/s need 118 s, 100 is refused.
(g) World Dev, media off: place, add, change, refusals with a reason, listings; the undo of a turn brings the row back, the undo
    of the run removes both; a line changed by hand since stays, and with it its viaduct.
(h) A viaduct through a backdrop building of 5 storeys (15 m) at 14 m is named; one of 4 storeys (12 m, under 12.8) is not.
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
TMP = Path(tempfile.mkdtemp(prefix="smoke_viaduct_"))
os.environ["STORAGE_DIR"], os.environ["INSTANCE_DIR"] = str(TMP / "world"), str(TMP / "instance")
from app.core import paths  # noqa: E402

paths.init(TMP / "world")
from app.core import db  # noqa: E402

db.init_schema()
from app.core import viaduct, walk_blockers, world_dev_runs as wr, world_dev_tools, world_dev_undo as wu  # noqa: E402,F401 — world_dev_tools registers the tools
from app.core.world_dev import read as wt_read, registry as wt  # noqa: E402
from app.models import scenery  # noqa: E402
from app.models import heightfield as hf  # noqa: E402
from app.models.terrain import terrain_sig  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def near(a, b, eps=1e-3):
    return abs(a - b) <= eps


def refused(label, fn, word):
    try:
        fn()
    except ValueError as exc:
        check(label, word in str(exc), str(exc))
        return
    check(label, False, "accepted")


SPEC = {"path": [[-60, -19], [60, -19]], "deck_height_m": 14, "width_m": 6, "pillar_spacing_m": 24, "pillar_size_m": 1.6}
TRAIN = {"interval_s": 180, "length_cars": 4, "speed_mps": 16}


def spec(**over):
    return viaduct.check_viaduct({**SPEC, **over})


print("(a) pillars")
got = viaduct.pillars_of(spec())
check("five, 24 m apart", [round(p[0], 6) for p in got] == [-48, -24, 0, 24, 48] and all(near(p[1], -19) and near(p[2], 90) for p in got), got)
long = spec(run_out_m=60)
check("run-out", near(viaduct.length_of(viaduct.line_of(long)), 240)
      and [round(p[0], 6) for p in viaduct.pillars_of(long)] == list(range(-120, 121, 24)), viaduct.pillars_of(long))
check("shifted", round(viaduct.pillars_of(spec(pillar_offset_m=0))[0][0], 6) == -60)

print("(b) corners")
bend = viaduct.line_of(spec(path=[[0, 0], [100, 0], [100, 100]]))
check("arc from (60,0) to (100,40)", any(math.dist(p, (60, 0)) < 1e-6 for p in bend) and any(math.dist(p, (100, 40)) < 1e-6 for p in bend), bend)
check("every arc point 40 m from (60,40)", all(near(math.dist(p, (60, 40)), 40) for p in bend[1:-1]))
x, z, yaw = viaduct.at_length(bend, viaduct.length_of(bend) / 2)
check("its middle", math.dist((x, z), (88.284, 11.716)) < .05 and near(yaw, 45, .1), (x, z, yaw))
check("length", near(viaduct.length_of(bend), 120 + 23 * 80 * math.sin(math.radians(45 / 23))), viaduct.length_of(bend))
left = viaduct.line_of(spec(path=[[0, 0], [100, 0], [100, -100]]))
check("the other way round is the mirror image", all(near(a[0], b[0]) and near(a[1], -b[1]) for a, b in zip(bend, left)))
tight = viaduct.line_of(spec(path=[[0, 0], [20, 0], [20, 100]]))
check("a short leg: radius 10", all(near(math.dist(p, (10, 10)), 10) for p in tight[1:-1]), tight)

print("(c) tracks")
check("two tracks", viaduct.tracks_of(spec(width_m=8, track_count=2)) == [-2, 2] and viaduct.tracks_of(spec()) == [0])

print("refusals")
refused("one point", lambda: spec(path=[[0, 0]]), "2…32")
refused("points too close", lambda: spec(path=[[0, 0], [0, 3]]), "5 m apart")
refused("turns back", lambda: spec(path=[[0, 0], [100, 0], [50, 20]]), "point 2")
refused("too low", lambda: spec(deck_height_m=3), "4…60")
refused("true is no number", lambda: spec(width_m=True), "width_m")
refused("two tracks on 6 m", lambda: spec(track_count=2), "8")
refused("pillar wider than half the spacing", lambda: spec(pillar_spacing_m=6, pillar_size_m=4), "half")
refused("unknown key", lambda: spec(colour="red"), "colour")
refused("too long", lambda: spec(path=[[0, 0], [2900, 0]], run_out_m=60), "3000")
refused("nan", lambda: spec(path=[[0, 0], [float("nan"), 0]]), "point 2")
refused("a train without a viaduct", lambda: scenery.check("train_line", {**TRAIN, "viaduct_id": "via_no"}), "via_no")
refused("trains into each other", lambda: viaduct.check_train({"viaduct_id": "v", "interval_s": 100, "length_cars": 12, "speed_mps": 2}), "118")
check("4 cars every 20 s", viaduct.check_train({**TRAIN, "viaduct_id": "v", "interval_s": 20})["interval_s"] == 20)

print("(d) (e) level, blockers, payload")
check("nothing without a viaduct", scenery.viaduct_rows() == [])
before = terrain_sig()
via = scenery.save_scenery({"kind": "viaduct", "spec": long})["id"]
row = scenery.viaduct_rows()[0]
check("flat ground: 14 m", row["deck_y"] == 14 and row["thick_m"] == 1.2 and len(row["pillars"]) == 11 and row["trains"] == [], row)
check("blocked at a pillar only", walk_blockers.point_blocked(0, -19, in_place=False) and walk_blockers.point_blocked(0, -19, in_place=True)
      and not walk_blockers.point_blocked(12, -19, in_place=False))
with_pillars = terrain_sig()
check("the terrain signature moves", with_pillars != before)
trn = scenery.save_scenery({"kind": "train_line", "spec": {**TRAIN, "viaduct_id": via}})["id"]
row = scenery.viaduct_rows()[0]
check("the train is in", [t["id"] for t in row["trains"]] == [trn] and row["trains"][0]["cars"] == 4 and row["trains"][0]["car_m"] == 18
      and row["trains"][0]["offset_m"] == 0 and row["trains"][0]["reverse"] is False, row["trains"])
check("a train moves no terrain signature", terrain_sig() == with_pillars)
hf.save_height_area({"polygon": [[-10, -29], [10, -29], [10, -9], [-10, -9]], "height_m": 3, "falloff_m": 1})
hf.save_height_area({"polygon": [[90, -40], [130, -40], [130, 0], [90, 0]], "height_m": 9, "falloff_m": 1})
check("3 m of ground lift it to 17, the hill under the run-out does not", near(scenery.viaduct_rows()[0]["deck_y"], 17), scenery.viaduct_rows()[0]["deck_y"])
refused("one line per track", lambda: scenery.save_scenery({"kind": "train_line", "spec": {**TRAIN, "viaduct_id": via}}), trn)
refused("the viaduct holds its line", lambda: scenery.delete_scenery(via), trn)
check("both at once", scenery.delete_scenery(via, with_lines=True) and scenery.list_scenery() == [] and terrain_sig() != with_pillars)
for area in hf.list_height_areas():
    hf.delete_height_area(area["id"])

print("routes")
from fastapi import HTTPException  # noqa: E402
from app.routes import world as routes  # noqa: E402


def status(fn):
    try:
        fn()
    except HTTPException as exc:
        return exc.status_code
    return 200


made = routes.post_scenery_route({"id": "mine", "kind": "viaduct", "spec": SPEC, "label": "Line 3"})["scenery"]
check("created under a server id", made["id"].startswith("via_") and made["label"] == "Line 3", made)
line = routes.post_scenery_route({"kind": "train_line", "spec": {**TRAIN, "viaduct_id": made["id"]}})["scenery"]
check("listed with text and geometry", [r["text"][:8] for r in routes.get_scenery_route()["scenery"]] == ["concrete", "train of"]
      and len(routes.get_scenery_route()["viaducts"]) == 1)
check("400 / 404 / 409", [status(lambda: routes.put_scenery_route(made["id"], {"kind": "viaduct", "spec": {**SPEC, "width_m": 1}})),
                          status(lambda: routes.put_scenery_route("via_gone", {"kind": "viaduct", "spec": SPEC})),
                          status(lambda: routes.put_scenery_route(made["id"], {"kind": "train_line", "spec": line["spec"]})),
                          status(lambda: routes.delete_scenery_route(made["id"]))] == [400, 404, 400, 409])
check("deleted with its line", status(lambda: routes.delete_scenery_route(made["id"], with_lines=True)) == 200 and scenery.list_scenery() == [])

print("(g) World Dev")


def call(rid, turn, tool, args):
    return wt.run_tool(wt.ToolCtx(run_id=rid, turn=turn), tool, args)


run = wr.create_run("viaduct", "m", "p", "u", 60, 300000, media_enabled=False)
res = call(run, 1, "place_viaduct", {**SPEC, "label": "Line 3"})
vid = scenery.list_scenery()[0]["id"] if res.ok else ""
check("placed", res.ok and vid in res.line and "5 pillars" in res.line and "(-48,-19)" in res.line, res.line)
res = call(run, 1, "add_train_line", {**TRAIN, "viaduct_id": vid})
tid = (scenery.lines_of(vid) or [{"id": ""}])[0]["id"]
# 120 m + 72 m at 16 m/s = 12 s
check("train", res.ok and tid in res.line and "takes 12 s" in res.line, res.line)
for tool, args, word in (("place_viaduct", {**SPEC, "deck_height_m": 100}, "4…60"), ("place_viaduct", {**SPEC, "speed": 3}, "speed"),
                         ("add_train_line", {**TRAIN, "viaduct_id": vid}, "already runs"), ("update_viaduct", {"id": tid, "width_m": 8}, "no viaduct"),
                         ("update_viaduct", {"id": vid}, "nothing to change"), ("delete_scenery", {"id": vid}, tid),
                         ("add_train_line", {**TRAIN, "viaduct_id": vid, "track": 2}, "one track")):
    res = call(run, 1, tool, args)
    check(f"refused: {tool} {word}", not res.ok and word in res.line and not res.wrote, res.line)
region = call(run, 1, "map_region", {"min_x": -10, "min_z": -25, "max_x": 10, "max_z": 0}).line
check("map_region", f'viaduct {vid} "Line 3" concrete viaduct 120 m' in region and f"train line {tid}" in region, region)
overview = call(run, 1, "world_overview", {}).line
check("world_overview", f"viaducts: {vid}" in overview and f"with {tid}" in overview, overview)
lights = call(run, 1, "check_lights", {"min_x": -10, "min_z": -25, "max_x": 10, "max_z": 0}).line
check("check_lights names the moving one", tid in lights, lights)
first = scenery.get_scenery(vid)
res = call(run, 2, "update_viaduct", {"id": vid, "width_m": 8, "track_count": 2, "style": "steel"})
check("changed", res.ok and "(width_m, track_count, style)" in res.line, res.line)
check("no change", "nothing to change" in call(run, 2, "update_viaduct", {"id": vid, "width_m": 8}).line)
res = call(run, 2, "update_train_line", {"id": tid, "track": 2, "shake_lights": True})
check("train to track 2", res.ok and scenery.get_scenery(tid)["spec"]["track"] == 2, res.line)
res = call(run, 2, "update_viaduct", {"id": vid, "track_count": 1})
check("its track cannot go", not res.ok and tid in res.line, res.line)
report = wu.undo(run, turn=2)
check("the turn is undone", scenery.get_scenery(vid) == first and scenery.get_scenery(tid)["spec"]["track"] == 1, report)
res = [call(run, 3, "delete_scenery", {"id": i}) for i in (tid, vid)]
check("deleted", all(r.ok for r in res) and scenery.list_scenery() == [], [r.line for r in res])
report = wu.undo(run, turn=3)
check("and back again", scenery.get_scenery(vid) == first and len(scenery.lines_of(vid)) == 1, report)
report = wu.undo(run)
check("discard removes both", scenery.list_scenery() == [] and wu.is_complete(report["skipped"] if isinstance(report, dict) else report), report)

wr.set_status(run, "rolled_back")
run2 = wr.create_run("viaduct 2", "m", "p", "u", 60, 300000, media_enabled=False)
call(run2, 1, "place_viaduct", SPEC)
vid = scenery.list_scenery()[0]["id"]
call(run2, 1, "add_train_line", {**TRAIN, "viaduct_id": vid})
call(run2, 1, "update_viaduct", {"id": vid, "width_m": 7})
mine = scenery.lines_of(vid)[0]
preview = wu.discard_preview(run2)
check("the preview lists both, its own change is none", f"viaduct {vid}" in preview and f"train line {mine['id']}" in preview, preview)
scenery.save_scenery({**mine, "spec": {**mine["spec"], "interval_s": 60}}, must_exist=True)
check("a foreign change is announced", any(mine["id"] in line and "changed since" in line for line in wu.discard_preview(run2)), wu.discard_preview(run2))
report = wu.undo(run2)
check("a line changed by hand stays, and its viaduct", len(scenery.list_scenery()) == 2, report)
scenery.delete_scenery(vid, with_lines=True)

print("(h) houses")
from app.core import hull_styles  # noqa: E402
from app.models import world_props  # noqa: E402
for storeys, named in ((5, True), (4, False)):
    res = call(run2, 2, "place_building", {"x": 12, "z": -19, "footprint": [8, 8], "storeys": storeys, "style": next(iter(hull_styles.load_styles()))})
    placed = [p["id"] for p in world_props.list_world_props()]
    if not placed:
        check("a house stands", False, res.line)
        continue
    res = call(run2, 2, "place_viaduct", SPEC)
    check(f"{storeys} storeys", ("cuts through " + placed[0] in res.line) == named, res.line)
    scenery.delete_scenery(scenery.list_scenery()[0]["id"])
    world_props.delete_world_prop(placed[0])

text = wt_read.render_manual("motion")
check("manual", len(text) < 16000 and all(k in text for k in (*viaduct.VIADUCT_KEYS, *viaduct.TRAIN_KEYS, *viaduct.STYLES)),
      [k for k in (*viaduct.VIADUCT_KEYS, *viaduct.TRAIN_KEYS) if k not in text])

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all ok'}")
sys.exit(1 if failures else 0)
