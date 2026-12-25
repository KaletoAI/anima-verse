#!/usr/bin/env python3
"""Smoke: World Dev light tools (Paket 3) — set_prop_light, place_light /
update_light / delete_light (world plane and room), check_lights, the light
budget of set_atmosphere, window_glow through update_location / build_hull,
the light lines of the read tools, and the undo of every write.

A temp world (paths.init BEFORE any world-DB import), an EMPTY
ANIMATION_CLIPS_DIR; no server, no LLM. Every tool call goes through
world_dev.registry.run_tool exactly as the agent loop calls it.

Usage:
    ./.venv/bin/python -m scripts.smoke_world_dev_lights

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------

(a) set_prop_light on LAMP (props.create_prop, no mesh, one variant 0):
    light {color "#FF2FA8", kind spot, dir_deg 90, pitch_deg -30, cone_deg 40,
    intensity 4, range_m 7, flicker neon, points 4, lamps 2} -> ok; the stored
    light (props.variant_light) has colour "#ff2fa8" (lower-cased), kind spot,
    dir 90.0, lamps 2, 4 points. find_props names "light spot #ff2fa8
    intensity 4 range 7 m dir 90° pitch -30° cone 40° 2 lamps flicker neon".
    Refused, nothing written: lamps 3 with 2 points ("needs at least 3
    points"), cone_deg 130 ("10…120"), dir_deg on an omni light ("only
    applies to kind spot"), unknown key radius, colour "pink" ("#rrggbb"),
    variant 5 ("0…0"). The same light again -> "nothing to change".
(b) world light: place_light{x 2.., z 5} — 8 lights at x = 2…9, range 2,
    intensity 1 (x = 2: 1.1). map_region{0,0,20,10} lists 8 "light wl_…"
    lines. x 2e6 -> refused (far outside). update_light{x9, patch {light
    {intensity 3}}} -> "updated world light <id>: light", colour kept.
    delete_light of x8 + undo of that turn brings it back with its row.
(c) check_lights{0,0,20,10, budget 6}: cells of 10 m -> A = x 0…10, B =
    x 10…20 (both z 0…10). A light at x reaches B when 10 - x <= 2, i.e.
    x = 8, 9 -> B has 2 sources, A all 8. Ranked from A's centre (5, 5):
    s = I·R²/max(d,1)² with R² = 4: x5 -> 4 (d 0 -> 1), x4/x6 -> 4,
    x3/x7 -> 1, x2 -> 1.1·4/9 = 0.489, x8 -> 4/9 = 0.444, x9 (intensity 3
    after (b)) -> 3·4/16 = 0.75. Budget 6 -> the two weakest, x8 and x2, are
    halo + pool only; the line names both ids and "1 over budget".
    Budget 8 -> "every cell fits the budget". Without budget and no world
    setting -> "light budget 6 (unset: …)". budget 40 -> refused.
(d) set_atmosphere{light_budget 40} -> refused "6…32"; {light_budget 12} ->
    ok, the line names "; light budget 12;" (the weather part follows since Paket 4); check_lights without budget now
    says "light budget 12 (world setting)" and nothing is over budget.
(e) room light in "hall" of loc_li_house (room rect x -5, y -5, w 10, d 10):
    place_light{at [2, 3], height_m 2.2, light {color "#3050ff", intensity 2,
    range_m 6, flicker pulse}} -> ok; at [11, 3] -> refused "outside room";
    x/z with a location -> refused. get_location shows "lights: hall: <id>
    omni #3050ff". update_light{id, location_id, patch {light {intensity 3}}}
    -> the stored entry has intensity 3.0 and still "#3050ff"; delete_light
    removes it. The scene recipe of the room carries the light at
    room_transform (min corner + at) = (-5 + 2, -5 + 3) = (-3, -2) before the
    delete (room_recipe.compose_recipe "lights").
(f) window_glow: update_location{patch {map3d {window_glow {fraction 0.4,
    palette "warm"}}}} -> stored map3d.window_glow == {fraction 0.4, palette
    "warm"} (window_glow.sanitize keeps what was sent); fraction 1.5 ->
    refused "0…1"; build_hull with a valid style and window_glow {strength
    9} -> refused "0…8".
(g) Undo of the whole run -> complete; no world light left, the hall has no
    "lights" key, LAMP's variant has no light, light_budget unset, the
    location's map3d has no window_glow.
(h) Foreign change: run 2 places a world light, a foreign save_world_light
    moves it to x 50 -> undo skips it (changed since) and the row stays.
(i) read_manual{lights} renders and is shorter than 16 000 characters.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_lights_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_lights_"))
paths.init(STORAGE)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import atmosphere as atm  # noqa: E402
from app.core import props  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402
from app.core.hull_styles import load_styles  # noqa: E402
from app.core.room_recipe import compose_recipe  # noqa: E402
from app.models import world_lights as wl  # noqa: E402
from app.models.world import get_location_by_id, upsert_location  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


LAMP = props.create_prop(name="Demo Neon Lamp", category="outdoor", width_m=2, depth_m=0.2,
                         height_m=1, tags=["lamp"], mount="floor")["id"]
SQ5 = [[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0]]
upsert_location({"id": "loc_li_house", "name": "Demo House", "pos_x": 200.0, "pos_z": 0.0,
                 "yaw_deg": 0.0, "map3d": {"boundary": SQ5, "outline": SQ5},
                 "rooms": [{"id": "hall", "name": "Hall", "layout": {
                     "x": -5.0, "y": -5.0, "w": 10.0, "d": 10.0, "level": 0}}]},
                sync_world=False)

run = wr.create_run("lights", "m", "p", "u", 60, 300000)


def call(turn, tool, args, rid=None):
    return wt.run_tool(wt.ToolCtx(run_id=rid or run, turn=turn), tool, args)


def hall():
    loc = get_location_by_id("loc_li_house") or {}
    return next(r for r in loc.get("rooms") or [] if r.get("id") == "hall")


print("(a) set_prop_light")
check("(a) one variant", props.variant_count(LAMP) >= 1, props.variant_count(LAMP))
NEON = {"color": "#FF2FA8", "kind": "spot", "dir_deg": 90, "pitch_deg": -30, "cone_deg": 40,
        "intensity": 4, "range_m": 7, "flicker": "neon",
        "points": [[0.1, 0.6, 0.5], [0.3, 0.6, 0.5], [0.7, 0.6, 0.5], [0.9, 0.6, 0.5]],
        "lamps": 2}
for bad, needle in (({**NEON, "lamps": 3, "points": NEON["points"][:2]}, "at least 3 points"),
                    ({**NEON, "cone_deg": 130}, "10…120"),
                    ({"color": "#ffffff", "dir_deg": 10}, "only applies to kind spot"),
                    ({"color": "#ffffff", "radius": 3}, "radius"),
                    ({"color": "pink"}, "#rrggbb")):
    res = call(1, "set_prop_light", {"prop_id": LAMP, "light": bad})
    check(f"(a) refused {needle}", not res.ok and needle in res.line, res.line)
res = call(1, "set_prop_light", {"prop_id": LAMP, "variant": 5, "light": NEON})
check("(a) variant 5 refused", not res.ok and "0…0" in res.line, res.line)
check("(a) nothing written by the refusals", props.variant_light(LAMP) is None,
      props.variant_light(LAMP))
res = call(1, "set_prop_light", {"prop_id": LAMP, "light": NEON})
stored = props.variant_light(LAMP) or {}
check("(a) set ok", res.ok, res.line)
check("(a) stored", stored.get("color") == "#ff2fa8" and stored.get("kind") == "spot"
      and stored.get("dir_deg") == 90.0 and stored.get("lamps") == 2
      and len(stored.get("points") or []) == 4, stored)
res = call(1, "find_props", {"query": "neon lamp"})
check("(a) find_props light", "light spot #ff2fa8 intensity 4 range 7 m dir 90° pitch -30° "
      "cone 40° 2 lamps flicker neon" in res.line, res.line)
res = call(1, "set_prop_light", {"prop_id": LAMP, "light": NEON})
check("(a) same again", res.ok and res.line == "nothing to change", res.line)

print("(b) world lights")
ids = {}
for x in range(2, 10):
    res = call(1, "place_light", {"x": x, "z": 5, "height_m": 3,
                                  "light": {"color": "#ffcc88", "range_m": 2,
                                            "intensity": 1.1 if x == 2 else 1}})
    check(f"(b) place x {x}", res.ok and res.line.startswith("placed world light wl_"), res.line)
    ids[x] = res.line.split()[3]
res = call(1, "map_region", {"min_x": 0, "min_z": 0, "max_x": 20, "max_z": 10})
check("(b) map_region lists 8", res.line.count("light wl_") == 8, res.line)
res = call(1, "place_light", {"x": 2e6, "z": 5, "light": {"color": "#ffffff"}})
check("(b) far refused", not res.ok, res.line)
res = call(1, "update_light", {"id": ids[9], "patch": {"light": {"intensity": 3}}})
row9 = wl.get_world_light(ids[9])
check("(b) update", res.ok and res.line == f"updated world light {ids[9]}: light"
      and row9["light"]["intensity"] == 3.0 and row9["light"]["color"] == "#ffcc88",
      (res.line, row9))
before8 = wl.get_world_light(ids[8])
res = call(2, "delete_light", {"id": ids[8]})
check("(b) delete", res.ok and wl.get_world_light(ids[8]) is None, res.line)
out = wu.undo(run, turn=2)
check("(b) undo turn 2", out["complete"] and wl.get_world_light(ids[8]) == before8, out)

print("(c) check_lights")
res = call(3, "check_lights", {"min_x": 0, "min_z": 0, "max_x": 20, "max_z": 10, "budget": 6})
check("(c) head", "light budget 6 (tried) · 8 light sources reach the box · 2 lit cells of "
      "10 m · 1 over budget" in res.line, res.line)
over = [l for l in res.line.splitlines() if l.startswith("over:")]
check("(c) halo = x8 and x2", len(over) == 1 and "8 sources" in over[0]
      and ids[8] in over[0] and ids[2] in over[0] and ids[9] not in over[0], res.line)
res = call(3, "check_lights", {"min_x": 0, "min_z": 0, "max_x": 20, "max_z": 10, "budget": 8})
check("(c) budget 8 fits", "every cell fits the budget" in res.line, res.line)
res = call(3, "check_lights", {"min_x": 0, "min_z": 0, "max_x": 20, "max_z": 10})
check("(c) unset", "light budget 6 (unset:" in res.line, res.line)
res = call(3, "check_lights", {"min_x": 0, "min_z": 0, "max_x": 20, "max_z": 10, "budget": 40})
check("(c) budget 40 refused", not res.ok and "6…32" in res.line, res.line)

print("(d) light budget")
res = call(3, "set_atmosphere", {"light_budget": 40})
check("(d) 40 refused", not res.ok and "6" in res.line and "32" in res.line, res.line)
res = call(3, "set_atmosphere", {"light_budget": 12})
check("(d) 12 ok", res.ok and "; light budget 12;" in res.line, res.line)
check("(d) payload", (atm.payload_block(atm.get_settings()) or {}).get("light_budget") == 12)
res = call(3, "check_lights", {"min_x": 0, "min_z": 0, "max_x": 20, "max_z": 10})
check("(d) world setting", "light budget 12 (world setting)" in res.line
      and "0 over budget" in res.line, res.line)

print("(e) room lights")
ROOM_LIGHT = {"color": "#3050ff", "intensity": 2, "range_m": 6, "flicker": "pulse"}
res = call(3, "place_light", {"location_id": "loc_li_house", "room_id": "hall", "at": [11, 3],
                              "light": ROOM_LIGHT})
check("(e) outside refused", not res.ok and "outside room" in res.line, res.line)
res = call(3, "place_light", {"location_id": "loc_li_house", "room_id": "hall", "x": 1, "z": 1,
                              "light": ROOM_LIGHT})
check("(e) x/z refused", not res.ok and "at:[x,z]" in res.line, res.line)
res = call(3, "place_light", {"location_id": "loc_li_house", "room_id": "hall", "at": [2, 3],
                              "height_m": 2.2, "light": ROOM_LIGHT})
check("(e) placed", res.ok and "in room hall of loc_li_house at [2, 3] height 2.2 m" in res.line,
      res.line)
room_lights = (hall().get("layout") or {}).get("lights") or []
rl_id = room_lights[0]["id"] if room_lights else ""
check("(e) stored", len(room_lights) == 1 and room_lights[0]["color"] == "#3050ff", room_lights)
res = call(3, "get_location", {"id": "loc_li_house"})
check("(e) get_location", f"lights: hall: {rl_id} omni #3050ff" in res.line, res.line)
loc = get_location_by_id("loc_li_house")
rec = compose_recipe(hall(), loc["rooms"], loc.get("map3d"), read_only=True) or {}
check("(e) recipe at (-3, -2)", [l.get("at") for l in rec.get("lights") or []] == [[-3.0, -2.0]],
      rec.get("lights"))
res = call(3, "update_light", {"id": rl_id, "location_id": "loc_li_house",
                               "patch": {"light": {"intensity": 3}}})
entry = ((hall().get("layout") or {}).get("lights") or [{}])[0]
check("(e) update", res.ok and entry.get("intensity") == 3.0 and entry.get("color") == "#3050ff",
      (res.line, entry))
res = call(3, "delete_light", {"id": rl_id, "location_id": "loc_li_house"})
check("(e) delete", res.ok and not (hall().get("layout") or {}).get("lights"), res.line)
res = call(3, "place_light", {"location_id": "loc_li_house", "room_id": "hall", "at": [1, 1],
                              "light": ROOM_LIGHT})
check("(e) placed again", res.ok, res.line)

print("(f) window_glow")
res = call(3, "update_location", {"id": "loc_li_house",
                                  "patch": {"map3d": {"window_glow": {"fraction": 1.5}}}})
check("(f) 1.5 refused", not res.ok and "0…1" in res.line, res.line)
res = call(3, "update_location", {"id": "loc_li_house", "patch": {"map3d": {
    "window_glow": {"fraction": 0.4, "palette": "warm"}}}})
glow = ((get_location_by_id("loc_li_house") or {}).get("map3d") or {}).get("window_glow")
check("(f) stored", res.ok and glow == {"fraction": 0.4, "palette": "warm"}, (res.line, glow))
style = sorted(load_styles())[0]
res = call(3, "build_hull", {"location_id": "loc_li_house", "style": style,
                             "window_glow": {"strength": 9}})
check("(f) build_hull strength 9 refused", not res.ok and "0…8" in res.line, res.line)

print("(g) undo of the run")
out = wu.undo(run)
check("(g) complete", out["complete"], out)
check("(g) no world light", wl.count_world_lights() == 0, wl.list_world_lights())
check("(g) hall without lights", "lights" not in (hall().get("layout") or {}), hall())
check("(g) prop light gone", props.variant_light(LAMP) is None, props.variant_light(LAMP))
check("(g) budget unset", atm.get_settings().get("light_budget") is None, atm.get_settings())
check("(g) glow gone", "window_glow" not in ((get_location_by_id("loc_li_house") or {})
                                             .get("map3d") or {}))

print("(h) foreign change")
wr.set_status(run, "rolled_back")
run2 = wr.create_run("lights2", "m", "p", "u", 60, 300000)
res = call(1, "place_light", {"x": 40, "z": 40, "light": {"color": "#ffffff"}}, rid=run2)
lid = res.line.split()[3]
row = wl.get_world_light(lid)
wl.save_world_light({**row, "x": 50.0}, must_exist=True)
out = wu.undo(run2)
check("(h) skipped changed", not out["complete"] and any(
    s.get("reason") == wu.REASON_CHANGED for s in out["skipped"]), out)
check("(h) row kept", (wl.get_world_light(lid) or {}).get("x") == 50.0, wl.get_world_light(lid))

print("(i) manual")
res = call(1, "read_manual", {"section": "lights"}, rid=run2)
check("(i) manual renders", res.ok and "set_prop_light" in res.line and len(res.line) < 16000,
      len(res.line))

print()
if failures:
    print(f"FAILED: {len(failures)}")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("all ok")
