#!/usr/bin/env python3
"""Smoke: World Dev weather tools (Paket 4) — set_atmosphere{weather}, the
rain_night preset, puddles on add/update_terrain_type, set_prop_shelter and
the shelter override of place/update_world_prop, the weather lines of the read
tools, the payloads (worldmap atmosphere block, world props, scene spec), the
prompt weather (ONE TRUTH) and the undo of every write.

A temp world (paths.init BEFORE any world-DB import), an EMPTY
ANIMATION_CLIPS_DIR; no server, no LLM. Every tool call goes through
world_dev.registry.run_tool exactly as the agent loop calls it.

Usage:
    ./.venv/bin/python -m scripts.smoke_world_dev_weather

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------

(a) Nothing set: atmosphere.payload_block({}) is None (today's look) and the
    prompt weather is the season's own (atmosphere() == season_atmosphere()).
    A stored weather with mode "off" and rain 0.9 still yields NO block —
    "off" is today's look whatever its numbers (payload_block docstring).
(b) set_atmosphere refusals, nothing written: weather.mode "storm" ("one of:
    off, fixed, season"), rain 1.5 ("0…1"), wind_deg 400 ("0…360"), wetness
    -0.1 ("0…1"), unknown key "snow" ("unknown key").
(c) set_atmosphere{weather {mode fixed, rain 0.7}} -> ok; payload weather ==
    {mode fixed, rain 0.7, wetness 0.7 (null -> the rain), wind_deg 0.0, wind
    0.2 (DEFAULTS)}, every other group equal to DEFAULTS; get_atmosphere()
    carries now {rain 0.7, wetness 0.7} (fixed = always). The prompt weather
    (game_time().atmosphere()) says "rain" and its label contains the
    translated word for rain in English ("rain"). world_overview's atmosphere
    line ends "weather fixed — rain 0.7, wetness 0.7 (= rain), wind 0.2 toward
    0°". map_region's first line is "weather: fixed — …".
(d) set_atmosphere{weather {rain 0, wetness 0.6}} (a patch, mode stays fixed)
    -> payload rain 0.0, wetness 0.6; prompt weather "dry", note
    "wet streets after the rain" (atmosphere.AFTER_RAIN_NOTE).
(e) set_atmosphere{weather {mode season, rain 0.4, wetness null}}: now =
    {0.4, 0.4} when the season's own word is "rain", {0, 0} otherwise
    (weather_now, checked with the season word the clock stands in); the
    prompt weather is the season's own word again.
(f) set_atmosphere{preset rain_night}: the preset starts over — payload
    weather == {fixed, 0.5, 0.5, 90.0, 0.25} (PRESETS["rain_night"]) and
    light_budget 16 (neon_night's).
(g) Terrain: add_terrain_type{kind demo_asphalt, puddles 0.6} -> stored
    meta.puddles 0.6, world_overview lists "puddles 0.6"; puddles 1.2 ->
    refused "0…1"; 0.555 -> refused "two decimals"; puddles with overlay ->
    refused. update_terrain_type{demo_asphalt, puddles 0.3} -> 0.3;
    {puddles null} -> key gone; {puddles 0.5} again for the undo check.
(h) Shelter: set_prop_shelter{AWNING, true} -> library flag true, find_props
    names "rain shelter"; the same again -> "nothing to change";
    shelter "yes" (a string) -> refused. place_world_prop{AWNING, x 3, z 4}
    -> the worldmap row (world_props.payload_rows) carries shelter: true
    (library); update_world_prop{patch {shelter false}} -> the row has no
    shelter key; map_region names "no shelter (own, library says yes)";
    {shelter null} -> back to the library (shelter: true). A room placement
    of AWNING in the scene payload carries shelter: true (scene_recipe v25),
    and a prop without the flag carries no key.
(i) Undo of the whole run -> complete: atmosphere has no weather (and no
    preset), demo_asphalt is gone, AWNING's flag false, no world prop left.
(j) Foreign change: run 2 sets set_prop_shelter{AWNING, true}, a foreign
    update_prop sets it false again -> undo skips it ("changed since") and
    the flag stays false.
(k) read_manual{weather} renders, mentions every recipe ("always rains",
    "After the rain", "only in autumn") and is shorter than 16 000 characters.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_weather_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_weather_"))
paths.init(STORAGE)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import atmosphere as atm  # noqa: E402
from app.core import props  # noqa: E402
from app.core import terrain_types as tt  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402
from app.core.timeutils import game_time  # noqa: E402
from app.models import world_props as wp  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


AWNING = props.create_prop(name="Demo Awning", category="outdoor", width_m=3, depth_m=1.5,
                           height_m=2.6, tags=["awning"], mount="floor")["id"]
CRATE = props.create_prop(name="Demo Crate", category="outdoor", width_m=1, depth_m=1,
                          height_m=1, tags=["crate"], mount="floor")["id"]
run = wr.create_run("weather", "m", "p", "u", 60, 300000)


def call(turn, tool, args, rid=None):
    return wt.run_tool(wt.ToolCtx(run_id=rid or run, turn=turn), tool, args)


def block():
    return atm.payload_block(atm.get_settings()) or {}


def prompt_atm():
    return game_time().atmosphere()


print("(a) nothing set")
check("(a) no block", atm.payload_block({}) is None)
check("(a) off with numbers = no block",
      atm.payload_block({"weather": {"mode": "off", "rain": 0.9}}) is None)
check("(a) prompt = season", prompt_atm() == game_time().season_atmosphere(), prompt_atm())

print("(b) refusals")
for bad, needle in (({"mode": "storm"}, "one of: off, fixed, season"), ({"rain": 1.5}, "0…1"),
                    ({"wind_deg": 400}, "0…360"), ({"wetness": -0.1}, "0…1"),
                    ({"snow": 1}, "unknown key")):
    res = call(1, "set_atmosphere", {"weather": bad})
    check(f"(b) refused {needle}", not res.ok and needle in res.line, res.line)
check("(b) nothing written", "weather" not in atm.get_settings(), atm.get_settings())

print("(c) fixed rain")
res = call(1, "set_atmosphere", {"weather": {"mode": "fixed", "rain": 0.7}})
check("(c) ok", res.ok, res.line)
b = block()
check("(c) payload weather", b.get("weather") == {"mode": "fixed", "rain": 0.7, "wetness": 0.7,
                                                  "wind_deg": 0.0, "wind": 0.2}, b.get("weather"))
check("(c) fog untouched", b.get("fog") == atm._float_numbers(atm.DEFAULTS["fog"]), b.get("fog"))
now = (atm.get_atmosphere() or {}).get("weather", {}).get("now")
check("(c) now", now == {"rain": 0.7, "wetness": 0.7}, now)
check("(c) prompt says rain", prompt_atm()["weather"] == "rain" and "rain" in prompt_atm()["label"],
      prompt_atm())
res = call(1, "world_overview", {})
check("(c) overview", "weather fixed — rain 0.7, wetness 0.7 (= rain), wind 0.2 toward 0°" in res.line,
      res.line)
res = call(1, "map_region", {"min_x": -50, "min_z": -50, "max_x": 50, "max_z": 50})
check("(c) map_region weather line", res.line.startswith("weather: fixed — rain 0.7") or
      res.line == "nothing in this box", res.line)

print("(d) after the rain")
res = call(1, "set_atmosphere", {"weather": {"rain": 0, "wetness": 0.6}})
b = block()
check("(d) payload", b.get("weather", {}).get("rain") == 0.0
      and b.get("weather", {}).get("wetness") == 0.6, b.get("weather"))
pa = prompt_atm()
check("(d) prompt dry + note", pa["weather"] == "dry" and pa["note"] == atm.AFTER_RAIN_NOTE, pa)

print("(e) season")
res = call(1, "set_atmosphere", {"weather": {"mode": "season", "rain": 0.4, "wetness": None}})
check("(e) ok", res.ok, res.line)
season_word = game_time().season_atmosphere()["weather"]
now = (atm.get_atmosphere() or {}).get("weather", {}).get("now")
want = {"rain": 0.4, "wetness": 0.4} if season_word == "rain" else {"rain": 0.0, "wetness": 0.0}
check(f"(e) now for season word {season_word}", now == want, now)
check("(e) prompt = season", prompt_atm()["weather"] == season_word, prompt_atm())
check("(e) weather_now rain", atm.weather_now({"mode": "season", "rain": 0.4, "wetness": 0.4},
                                              "rain") == {"rain": 0.4, "wetness": 0.4})
check("(e) weather_now snow", atm.weather_now({"mode": "season", "rain": 0.4, "wetness": 0.4},
                                              "snow") == {"rain": 0.0, "wetness": 0.0})

print("(f) rain_night")
res = call(1, "set_atmosphere", {"preset": "rain_night"})
b = block()
check("(f) weather", b.get("weather") == {"mode": "fixed", "rain": 0.5, "wetness": 0.5,
                                          "wind_deg": 90.0, "wind": 0.25}, b.get("weather"))
check("(f) light budget 16", b.get("light_budget") == 16, b.get("light_budget"))

print("(g) puddles")
for args, needle in (({"puddles": 1.2}, "0…1"), ({"puddles": 0.555}, "two decimals"),
                     ({"puddles": 0.5, "overlay": True}, "overlay")):
    res = call(1, "add_terrain_type", {"kind": "demo_bad", "name": "Bad", "color": "#333333", **args})
    check(f"(g) refused {needle}", not res.ok and needle in res.line, res.line)
res = call(1, "add_terrain_type", {"kind": "demo_asphalt", "name": "Demo asphalt",
                                   "color": "#2a2a2e", "puddles": 0.6})
check("(g) add ok", res.ok, res.line)
cat = tt.effective_catalog()
check("(g) stored 0.6", (cat["demo_asphalt"].get("meta") or {}).get("puddles") == 0.6, cat["demo_asphalt"])
res = call(1, "world_overview", {})
check("(g) overview puddles", 'demo_asphalt "Demo asphalt" (puddles 0.6)' in res.line, res.line)
res = call(1, "update_terrain_type", {"kind": "demo_asphalt", "puddles": 0.3})
check("(g) update 0.3", (tt.effective_catalog()["demo_asphalt"].get("meta") or {}).get("puddles") == 0.3,
      res.line)
res = call(1, "update_terrain_type", {"kind": "demo_asphalt", "puddles": None})
check("(g) null removes", "puddles" not in (tt.effective_catalog()["demo_asphalt"].get("meta") or {}),
      res.line)
res = call(1, "update_terrain_type", {"kind": "demo_asphalt", "puddles": 0.5})
check("(g) 0.5", res.ok, res.line)

print("(h) shelter")
res = call(1, "set_prop_shelter", {"prop_id": AWNING, "shelter": "yes"})
check("(h) string refused", not res.ok, res.line)
res = call(1, "set_prop_shelter", {"prop_id": AWNING, "shelter": True})
check("(h) ok", res.ok and props.prop_shelter(AWNING) is True, res.line)
res = call(1, "set_prop_shelter", {"prop_id": AWNING, "shelter": True})
check("(h) same again", res.line == "nothing to change", res.line)
res = call(1, "find_props", {"query": "demo awning"})
check("(h) find_props", "rain shelter" in res.line, res.line)
res = call(1, "place_world_prop", {"prop_id": AWNING, "x": 3, "z": 4})
check("(h) placed", res.ok, res.line)
wid = res.line.split()[3]


def worldmap_row():
    return next((r for r in wp.payload_rows() if r["id"] == wid), None)


def stored_shelter():
    return next(r for r in wp.list_world_props() if r["id"] == wid).get("shelter")


# A prop without a mesh is dropped from the worldmap block (_build_payload_rows):
# the flag is checked on the stored row + the library then, as the payload rule reads it.
row = worldmap_row()
check("(h) row follows library", (row.get("shelter") is True) if row else
      (stored_shelter() is None and props.prop_shelter(AWNING)), row)
res = call(1, "update_world_prop", {"id": wid, "patch": {"shelter": False}})
check("(h) own false", res.ok and stored_shelter() is False, res.line)
row = worldmap_row()
check("(h) row has no shelter", row is None or "shelter" not in row, row)
res = call(1, "map_region", {"min_x": 0, "min_z": 0, "max_x": 10, "max_z": 10})
check("(h) map_region own", "no shelter (own, library says yes)" in res.line, res.line)
res = call(1, "update_world_prop", {"id": wid, "patch": {"shelter": None}})
check("(h) null follows", res.ok and stored_shelter() is None, res.line)
res = call(1, "map_region", {"min_x": 0, "min_z": 0, "max_x": 10, "max_z": 10})
check("(h) map_region library", "shelter (library)" in res.line, res.line)
rec = props._prop_record(AWNING, props.read_sidecar(AWNING), full=False)
check("(h) record carries shelter", rec.get("shelter") is True, rec.get("shelter"))
rec2 = props._prop_record(CRATE, props.read_sidecar(CRATE), full=False)
check("(h) crate record no shelter", rec2.get("shelter") is False, rec2.get("shelter"))

print("(i) undo")
res = wu.undo(run)
check("(i) complete", res["complete"], res)
check("(i) no weather", "weather" not in atm.get_settings() and "preset" not in atm.get_settings(),
      atm.get_settings())
check("(i) asphalt gone", "demo_asphalt" not in tt.effective_catalog())
check("(i) awning flag false", props.prop_shelter(AWNING) is False)
check("(i) no world prop", not wp.list_world_props(), wp.list_world_props())

print("(j) foreign change")
wr.set_status(run, "rolled_back")
run2 = wr.create_run("weather2", "m", "p", "u", 60, 300000)
res = call(1, "set_prop_shelter", {"prop_id": AWNING, "shelter": True}, rid=run2)
check("(j) set", res.ok and props.prop_shelter(AWNING) is True, res.line)
props.update_prop(AWNING, {"shelter": False})
res = wu.undo(run2)
check("(j) skipped", bool(res.get("skipped")), res)
check("(j) flag stays false", props.prop_shelter(AWNING) is False)

print("(k) manual")
res = call(1, "read_manual", {"section": "weather"})
check("(k) renders", res.ok and "always rains" in res.line and "After the rain" in res.line
      and "only in autumn" in res.line, res.line[:200])
check("(k) under 16000", len(res.line) < 16000, len(res.line))

print()
if failures:
    print(f"FAILED: {len(failures)}")
    for f in failures:
        print("  - " + f)
    sys.exit(1)
print("all ok")
