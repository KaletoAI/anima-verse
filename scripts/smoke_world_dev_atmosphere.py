#!/usr/bin/env python3
"""Smoke: world atmosphere + far-backdrop skyline (Paket 2) — reader, payload
blocks, Setup save check and the World Dev tools with their undo.

A temp world (paths.init BEFORE any world-DB import), an EMPTY
ANIMATION_CLIPS_DIR; no server, no LLM. Every tool step goes through
world_dev.registry.run_tool exactly as the agent loop calls it.

Usage:
    ./.venv/bin/python -m scripts.smoke_world_dev_atmosphere

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------

Part A — atmosphere.py, pure
  resolve({}) == DEFAULTS + preset "default"; payload_block({}) is None and
  payload_block({"preset": "default"}) is None (both are today's look: the key
  stays out, the client runs the old code). payload_block({"preset":
  "neon_night"}): visual_hour {"mode": "fixed", "hour": 23.0} (PRESETS), fog
  start 15 / end 140 / density 0.92 / colour "#2a1638", bloom enabled,
  tonemap "agx". Every number in the block is a float (15 -> 15.0).
  map_visual_hour: follow 13.5 -> 13.5; fixed 23 at 5 -> 23; range [20, 4]
  (span (4 - 20) mod 24 = 8 h) at 12 -> 20 + 12/24·8 = 24 -> 0, at 6 ->
  20 + 2 = 22, at 18 -> 20 + 6 = 26 -> 2.
  validate_settings refuses (ValueError naming the path): fog.start_m 3 (below
  5), fog.end_m 601, tonemap.mapper "reinhard", sky.horizon_day "red",
  visual_hour [5, 29], visual_hour [6, 6], an unknown key "rain", and the
  MERGED {"preset": "neon_night", "fog": {"start_m": 200}} (200 >= the
  preset's end 140).
  apply_patch: {"fog": {...}} stored, then {"preset": "dusk"} -> {"preset":
  "dusk"} only (a preset starts over); {"fog": null} drops the group;
  "#FF00AA" is stored "#ff00aa".

Part B — backdrop.py
  Not enabled -> no key. One section without a style -> exactly the keys
  height_m, seed, arcs (the block of before, no "style"). Style skyline,
  height 120, tower_min 30, density 0.6, palette "#FF0000", "#00ff00" ->
  style "skyline", tower_min_m 30.0, density 0.6, palette lower-case. The rest
  of the module: scripts/smoke_backdrop.py.

Part C — Setup save (config_admin.save_layer, scope world)
  atmosphere.settings {"fog": {"start_m": 1}} -> LayerSaveError naming
  "fog.start_m"; {"preset": "overcast"} -> saved, get_atmosphere()["preset"]
  == "overcast". Reset by set_world_values({path: UNSET}) -> None again.

Part D — World Dev tools (run A, two turns)
  turn 1: set_atmosphere{} -> refused "nothing to set"; preset "foggy" ->
  refused naming the presets; fog.end_m 700 -> refused "5…600"; {"preset":
  "neon_night", "fog": {"end_m": 120}, "bloom": {"intensity": 1.2}} -> ok,
  the line names "preset neon_night + own fog, bloom", "fixed 23 h",
  "fog 15–120 m ×0.92", "bloom on 1.2", "agx"; the same call again ->
  "nothing to change"; world_overview carries that atmosphere line and
  "backdrop: off". set_backdrop{style "skyline", height_m 150, tower_min_m
  40, density 0.5, arcs ["N", "NE"], palette ["#ff2bd6", "#00e5ff"]} -> ok,
  "backdrop: skyline, towers 40–150 m, density 0.5, palette
  #ff2bd6,#00e5ff, directions N,NE"; the payload's arcs ==
  [[112.5, 202.5]] (N = segment index 4 -> 157.5…202.5, NE = index 3 ->
  112.5…157.5, neighbours merge); refused: style "city",
  height_m 400, tower_min_m 145 with height 150 ("10 m below"), arcs
  ["NNE"], palette ["pink"], style off + height_m.
  turn 2: set_atmosphere{"fog": null} -> fog back to the preset (15–140);
  set_backdrop{style "off"} -> "backdrop: off".
  undo(run A, turn 2) -> complete; fog 15–120 again, backdrop skyline again.
  A foreign Setup change between (bloom.threshold 2.0 written directly) ->
  discard_preview names "the atmosphere setting was changed since" and undo
  skips it (incomplete); the backdrop goes back to off (absent paths ->
  default, no key).
  Every write row of run A has target_kind "world_setting" and an inverse
  "restore_world_setting".

Part E — several backdrop sections (run B; its turn 1 is the manual's recipe)
  turn 1: mountains N,NE,NW; section "new" skyline S,SE,SW -> payload
  ``backdrops`` S first ([292.5, 427.5]), then N ([112.5, 247.5]): E and W are
  free, no seam. world_overview has a line per section, 1 = N…, 2 = S….
  Without "section": arcs ["N"] or none -> refused naming both; arcs ["E"] ->
  a third. "new" without arcs -> refused. A direction of another section ->
  refused with its name; an unknown number / a free direction as "section" ->
  refused. By direction and by number the same section is changed, the others
  stay. E (67.5…112.5) touches N… (112.5…247.5) and S… (…67.5): E becomes
  61.5…118.5.
  turn 2: style off + section "E" removes it, style off alone keeps the two
  -> no key, the overview names both; section 2 with its style switches all on.
  undo(turn 2) -> three again, on; a Setup change of one section since -> the
  discard leaves the backdrop alone and the preview says so; without it the
  discard ends with nothing stored.
  One section: a call without "section" changes it, arcs included (as before
  the sections); "new" beside "all around" -> refused; removing the last one
  -> off, nothing stored.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_atm_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_atm_"))
paths.init(STORAGE)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import atmosphere as atm  # noqa: E402
from app.core import backdrop as bd  # noqa: E402
from app.core import config_admin, config_scope  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import read as wt_read, registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def refused(settings, needle):
    try:
        atm.validate_settings(settings)
    except ValueError as e:
        return needle in str(e)
    return False


def call(rid, turn, tool, args):
    return wt.run_tool(wt.ToolCtx(run_id=rid, turn=turn), tool, args)


UNSET = config_admin.UNSET


def block():
    """The payload block of the one backdrop section, {} without one."""
    return bd.get_payload().get("backdrop") or {}


print("Part A — atmosphere.py")
check("A resolve({}) = defaults", {k: v for k, v in atm.resolve({}).items() if k != "preset"}
      == atm.DEFAULTS and atm.resolve({})["preset"] == "default")
check("A no block without values", atm.payload_block({}) is None)
check("A no block for preset default", atm.payload_block({"preset": "default"}) is None)
nb = atm.payload_block({"preset": "neon_night"})
check("A neon visual hour", nb["visual_hour"] == {"mode": "fixed", "hour": 23.0}, nb["visual_hour"])
check("A neon fog", nb["fog"]["start_m"] == 15.0 and nb["fog"]["end_m"] == 140.0
      and nb["fog"]["density"] == 0.92 and nb["fog"]["color"] == "#2a1638", nb["fog"])
check("A neon bloom/tonemap", nb["bloom"]["enabled"] is True and nb["tonemap"]["mapper"] == "agx")
check("A floats", isinstance(nb["fog"]["start_m"], float)
      and isinstance(nb["ambient"]["night"]["intensity"], float))
check("A follow", atm.map_visual_hour("follow", 13.5) == 13.5)
check("A fixed", atm.map_visual_hour(23, 5) == 23.0)
check("A range 12 -> 0", atm.map_visual_hour([20, 4], 12) == 0.0)
check("A range 6 -> 22", atm.map_visual_hour([20, 4], 6) == 22.0)
check("A range 18 -> 2", atm.map_visual_hour([20, 4], 18) == 2.0)
check("A start 3", refused({"fog": {"start_m": 3}}, "fog.start_m"))
check("A end 601", refused({"fog": {"end_m": 601}}, "fog.end_m"))
check("A mapper", refused({"tonemap": {"mapper": "reinhard"}}, "tonemap.mapper"))
check("A colour", refused({"sky": {"horizon_day": "red"}}, "sky.horizon_day"))
check("A range 29", refused({"visual_hour": [5, 29]}, "visual_hour[1]"))
check("A range equal", refused({"visual_hour": [6, 6]}, "two different hours"))
check("A unknown key", refused({"rain": 1}, "rain"))
check("A merged start >= end", refused({"preset": "neon_night", "fog": {"start_m": 200}},
                                       "must lie below"))
p = atm.apply_patch({"fog": {"start_m": 50}}, {"preset": "dusk"})
check("A preset starts over", p == {"preset": "dusk"}, p)
p = atm.apply_patch({"preset": "dusk", "fog": {"start_m": 50}}, {"fog": None})
check("A null drops a group", p == {"preset": "dusk"}, p)
p = atm.apply_patch({}, {"sky": {"horizon_day": "#FF00AA"}})
check("A colours lower-case", p == {"sky": {"horizon_day": "#ff00aa"}}, p)

print("Part B — backdrop.py")
check("B off", bd.get_payload() == {})
config_admin.set_world_values({"game.backdrop_enabled": True, "game.backdrop_sections": [{}]})
check("B mountains block unchanged", sorted(block()) == ["arcs", "height_m", "seed"], block())
config_admin.set_world_values({"game.backdrop_sections": [{
    "style": "skyline", "height_m": 120, "tower_min_m": 30, "density": 0.6, "palette": ["#FF0000", "#00ff00"]}]})
blk = block()
check("B skyline block", blk.get("style") == "skyline" and blk.get("tower_min_m") == 30.0
      and blk.get("density") == 0.6 and blk.get("palette") == ["#ff0000", "#00ff00"], blk)
config_admin.set_world_values({"game.backdrop_enabled": UNSET, "game.backdrop_sections": UNSET})
check("B reset", bd.get_payload() == {})

print("Part C — Setup save")
with config._LOCK:
    rev = config_admin.issue_revision(config_scope.WORLD)
try:
    config_admin.save_layer(config_scope.WORLD,
                            {"atmosphere": {"settings": {"fog": {"start_m": 1}}}},
                            base_revision=rev)
    check("C invalid refused", False, "saved")
except config_admin.LayerSaveError as e:
    check("C invalid refused", "fog.start_m" in str(e), str(e))
with config._LOCK:
    rev = config_admin.issue_revision(config_scope.WORLD)
config_admin.save_layer(config_scope.WORLD, {"atmosphere": {"settings": {"preset": "overcast"}}},
                        base_revision=rev)
check("C preset saved", (atm.get_atmosphere() or {}).get("preset") == "overcast",
      atm.get_atmosphere())
config_admin.set_world_values({"atmosphere.settings": UNSET})
check("C reset", atm.get_atmosphere() is None)

print("Part D — World Dev tools")
A = wr.create_run("atmA", "m", "p", "u", 60, 300000)
res = call(A, 1, "set_atmosphere", {})
check("D empty refused", not res.ok and "nothing to set" in res.line, res.line)
res = call(A, 1, "set_atmosphere", {"preset": "foggy"})
check("D bad preset", not res.ok and "neon_night" in res.line, res.line)
res = call(A, 1, "set_atmosphere", {"fog": {"end_m": 700}})
check("D fog 700", not res.ok and "5…600" in res.line, res.line)
args = {"preset": "neon_night", "fog": {"end_m": 120}, "bloom": {"intensity": 1.2}}
res = call(A, 1, "set_atmosphere", args)
check("D set", res.ok and "preset neon_night + own fog, bloom" in res.line
      and "fixed 23 h" in res.line and "fog 15–120 m ×0.92" in res.line
      and "bloom on 1.2" in res.line and "agx" in res.line, res.line)
res = call(A, 1, "set_atmosphere", args)
check("D same again", res.ok and res.line == "nothing to change", res.line)
res = call(A, 1, "world_overview", {})
check("D overview", "atmosphere: preset neon_night" in res.line and "backdrop: off" in res.line,
      res.line)
res = call(A, 1, "set_backdrop", {"style": "skyline", "height_m": 150, "tower_min_m": 40,
                                  "density": 0.5, "arcs": ["N", "NE"],
                                  "palette": ["#ff2bd6", "#00e5ff"]})
check("D backdrop", res.ok and "backdrop: skyline, towers 40–150 m, density 0.5, palette "
      "#ff2bd6,#00e5ff, directions N,NE" in res.line, res.line)
check("D arcs", block()["arcs"] == [[112.5, 202.5]], block())
for bad, needle in (({"style": "city"}, "mountains, skyline or off"),
                    ({"style": "skyline", "height_m": 400}, "20…300"),
                    ({"style": "skyline", "tower_min_m": 145}, "10 m below"),
                    ({"style": "skyline", "arcs": ["NNE"]}, "compass"),
                    ({"style": "skyline", "palette": ["pink"]}, "#rrggbb"),
                    ({"style": "off", "height_m": 100}, "no other key")):
    res = call(A, 1, "set_backdrop", bad)
    check(f"D refused {bad}", not res.ok and needle in res.line, res.line)
res = call(A, 2, "set_atmosphere", {"fog": None})
check("D fog null", res.ok and "fog 15–140 m" in res.line, res.line)
res = call(A, 2, "set_backdrop", {"style": "off"})
check("D off", res.ok and res.line.startswith("backdrop: off"), res.line)
out = wu.undo(A, turn=2)
check("D undo turn 2 complete", out["complete"] and len(out["reversed"]) == 2, out)
check("D fog back", atm.get_atmosphere()["fog"]["end_m"] == 120.0, atm.get_atmosphere())
check("D skyline back", block().get("style") == "skyline", block())
# A foreign change of the atmosphere between the run and its discard.
settings = config_admin.world_values(["atmosphere.settings"])["atmosphere.settings"]
settings["bloom"] = {**settings.get("bloom", {}), "threshold": 2.0}
config_admin.set_world_values({"atmosphere.settings": settings})
prev = wu.discard_preview(A)
prev_text = "\n".join(prev if isinstance(prev, list) else prev.get("lines", []))
check("D preview names the foreign change", "the atmosphere setting was changed since" in prev_text,
      prev)
rows = [e for e in wr.entries(A) if e.get("kind") == "write"]
check("D rows", rows and all(e.get("target_kind") == "world_setting"
                             and (e.get("inverse") or {}).get("op") == "restore_world_setting"
                             for e in rows), [(e.get("target_kind"), e.get("inverse")) for e in rows])
out = wu.undo(A)
check("D undo skips the changed atmosphere", not out["complete"]
      and any(s.get("reason") == wu.REASON_CHANGED for s in out["skipped"]), out)
check("D atmosphere kept", atm.get_atmosphere()["bloom"]["threshold"] == 2.0)
check("D backdrop off again", bd.get_payload() == {}, bd.get_payload())

print("Part E — several backdrop sections")


def backdrop_call(run, turn, args, ok=True, *words):
    result = call(run, turn, "set_backdrop", args)
    check(f"E {'' if ok else 'refused '}{args}", result.ok == ok and all(w in result.line for w in words), result.line)
    return result.line


def arcs():
    return [b["arcs"] for b in bd.get_payload().get("backdrops", [])]


def overview(run):
    return [l for l in call(run, 1, "world_overview", {}).line.split("\n") if l.startswith("backdrop")]


wr.set_status(A, "rolled_back")  # one open run at a time
B = wr.create_run("atmB", "m", "p", "u", 60, 300000)
NORTH, SOUTH = "section 1 (N, NE, NW)", "section 2 (S, SE, SW)"
backdrop_call(B, 1, {"style": "mountains", "arcs": ["N", "NE", "NW"], "height_m": 200}, True,
              "backdrop: mountains, height 200 m, directions N,NE,NW, seed 1")
backdrop_call(B, 1, {"section": "new", "style": "skyline"}, False, "free directions")
line = backdrop_call(B, 1, {"section": "new", "style": "skyline", "arcs": ["S", "SE", "SW"], "height_m": 150,
                            "tower_min_m": 40}, True, "backdrop section 2: skyline, towers 40–150 m", "(2 sections)")
check("E payload", arcs() == [[[292.5, 427.5]], [[112.5, 247.5]]] and "backdrop" not in bd.get_payload(), bd.get_payload())
check("E overview", [l.split(",")[0] for l in overview(B)]
      == ["backdrop section 1: mountains", "backdrop section 2: skyline"], overview(B))
backdrop_call(B, 1, {"style": "mountains", "height_m": 90}, False, NORTH, SOUTH, "'section'")
backdrop_call(B, 1, {"style": "mountains", "arcs": ["E", "N"]}, False, NORTH, SOUTH)
backdrop_call(B, 1, {"section": "new", "style": "mountains", "arcs": ["E", "SE"]}, False, "direction SE", SOUTH)
# Named is the section that HOLDS the direction, as stored — before the asking one or behind it.
backdrop_call(B, 1, {"section": 1, "style": "mountains", "arcs": ["N", "SW"]}, False, f"direction SW belongs to {SOUTH}")
backdrop_call(B, 1, {"section": 2, "style": "skyline", "arcs": ["S", "NE"]}, False, f"direction NE belongs to {NORTH}")
line = backdrop_call(B, 1, {"section": "new", "style": "off"}, False, "no backdrop section", NORTH, SOUTH)
check("E off offers no new section", 'or "new"' not in line, line)
backdrop_call(B, 1, {"section": 1, "style": "mountains", "arcs": []}, False, "only one")
for wanted in (3, 0, "W", "north", True):
    backdrop_call(B, 1, {"section": wanted, "style": "mountains"}, False, "no backdrop section", NORTH, SOUTH)
backdrop_call(B, 1, {"section": "SW", "style": "skyline", "tower_min_m": 145}, False, SOUTH, "10 m below")
backdrop_call(B, 1, {"style": "mountains", "arcs": ["E"], "seed": 4}, True, "backdrop section 3: mountains", "(3 sections)")
check("E the third touches both", arcs() == [[[292.5, 433.5]], [[61.5, 118.5]], [[106.5, 247.5]]], arcs())
backdrop_call(B, 1, {"section": "SE", "style": "skyline", "density": 0.9}, True, "section 2", "towers 40–150 m, density 0.9")
backdrop_call(B, 1, {"section": 2, "style": "skyline", "density": None}, True, "density 0.6")
backdrop_call(B, 1, {"section": 2, "style": "skyline"}, True, "nothing to change")
three = config_admin.world_values([bd.SECTIONS_PATH])
check("E the others stay", [s["height_m"] for s in three[bd.SECTIONS_PATH][:2]] == [200.0, 150.0]
      and three[bd.SECTIONS_PATH][2] == {"style": "mountains", "arcs": ["E"], "seed": 4}, three)

backdrop_call(B, 2, {"section": "E", "style": "off", "seed": 1}, False, "no other key")
backdrop_call(B, 2, {"section": "E", "style": "off"}, True, "removed backdrop section 3 (E)", "section 2: skyline")
backdrop_call(B, 2, {"style": "off"}, True, "backdrop: off", NORTH, SOUTH)
check("E off: no key", bd.get_payload() == {})
backdrop_call(B, 2, {"section": 2, "style": "skyline"}, True, "(2 sections)")
check("E on again", len(arcs()) == 2)
out = wu.undo(B, turn=2)
check("E undo of turn 2", out["complete"] and config_admin.world_values([bd.SECTIONS_PATH]) == three and len(arcs()) == 3, out)
rows = [e for e in wr.entries(B) if e.get("kind") == "write"]
check("E rows", all((e["target_kind"], e["target_id"]) == ("world_setting", "backdrop")
                    and e["inverse"]["op"] == "restore_world_setting" for e in rows), rows)
foreign = three[bd.SECTIONS_PATH][:2] + [{**three[bd.SECTIONS_PATH][2], "seed": 5}]
config_admin.set_world_values({bd.SECTIONS_PATH: foreign})
prev = wu.discard_preview(B)
prev_text = "\n".join(prev if isinstance(prev, list) else prev.get("lines", []))
check("E preview names the foreign change", "the backdrop setting was changed since" in prev_text, prev)
config_admin.set_world_values(three)
prev = wu.discard_preview(B)
prev_text = "\n".join(prev if isinstance(prev, list) else prev.get("lines", []))
check("E preview says nothing without one", "backdrop" not in prev_text, prev)
out = wu.undo(B)
check("E discard: nothing stored", out["complete"] and bd.get_payload() == {} and all(
    v == UNSET for v in config_admin.world_values([bd.SECTIONS_PATH, bd.ENABLED_PATH]).values()), out)

wr.set_status(B, "rolled_back")
C = wr.create_run("atmC", "m", "p", "u", 60, 300000)
backdrop_call(C, 1, {"style": "mountains"}, True, "directions all around")
backdrop_call(C, 1, {"section": "new", "style": "skyline", "arcs": ["S"]}, False, "section 1 (all around)", "only one")
backdrop_call(C, 1, {"style": "skyline", "arcs": ["S"]}, True, "backdrop: skyline", "directions S,")
check("E one section: changed in place", block()["arcs"] == [[337.5, 382.5]] and block()["style"] == "skyline", block())
backdrop_call(C, 1, {"section": "S", "style": "off"}, True, "removed backdrop section 1 (S)", "backdrop: off")
values = config_admin.world_values([bd.SECTIONS_PATH, bd.ENABLED_PATH])
check("E the last one gone", values[bd.SECTIONS_PATH] == UNSET and bd.get_payload() == {}, values)
backdrop_call(C, 1, {"section": 1, "style": "mountains"}, False, "none yet")
config_admin.set_world_values({bd.ENABLED_PATH: False, bd.SECTIONS_PATH: UNSET})
manual = wt_read.render_manual("atmosphere")
check("E manual: every key", all(f"`{k}`" in manual for k in (*bd.DEFAULTS, "section")) and "city in the south" in manual)

print()
if failures:
    print(f"FAILED: {len(failures)}")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("all ok")
