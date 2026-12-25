#!/usr/bin/env python3
"""Smoke: World Dev update_terrain_type — the undergrowth of an EXISTING terrain kind, with undo.

Usage:  ./.venv/bin/python -m scripts.smoke_world_dev_update_terrain_type

A temp world (paths.init BEFORE any world-DB import), an empty ANIMATION_CLIPS_DIR; no server, no LLM.
Every call goes through world_dev.registry.run_tool exactly as the agent loop calls it.

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------
Shipped seed (shared/config terrain catalog): grass = meta {sway_m 0.06, undergrowth 0.3}, no style;
forest = undergrowth 0.6 style forest; barrier = an overlay. The temp world has no world rows.

(a) run A t1 update_terrain_type{grass, undergrowth 0.6, undergrowth_style "meadow"} -> ok, line
    'updated terrain kind grass "Grass" (undergrowth 0.6 meadow)'; the catalog's grass now has
    undergrowth 0.6 + style meadow, sway_m 0.06 KEPT (the whole entry is the override, only the
    undergrowth changed), source "world". world_overview names "undergrowth 0.6 meadow".
(b) refused, nothing written: unknown kind "nope"; no value ("nothing to change"); undergrowth 1.5
    (the sanitizer's 0…1); undergrowth 0.333 (rounded to 2 decimals -> rewritten); style "jungle"
    (names the set); key "color" (only kind/undergrowth/undergrowth_style); barrier (overlay).
(c) the same call again -> "nothing to change", no new journal row (entries stay 1).
(d) undo(A, turn 1) -> complete; grass is "shared" again with undergrowth 0.3, no style.
(e) t2 update_terrain_type{forest, undergrowth_style null} -> style gone (plain grass on a forest
    floor), undergrowth 0.6 kept; t2 {forest, undergrowth null} in the same turn -> no undergrowth.
    undo(A, turn 2) walks both back newest-first -> forest shared again, 0.6 forest.
(f) run B: t1 add_terrain_type demo_moss (undergrowth 0.2), t2 update_terrain_type{demo_moss,
    undergrowth 0.8, style "forest"}. undo(B) of the whole run -> the update is restored to the
    creating row first, so the creation's delete finds its own row and demo_moss is gone.
(g) run C: t1 update_terrain_type{forest, undergrowth 0.9}; then a FOREIGN save_world_type sets
    forest's undergrowth 0.2. discard_preview(C) names "terrain kind forest was changed since";
    undo(C) skips it (changed since) and forest keeps the foreign 0.2.
"""
import atexit
import copy
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_utt_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_utt_"))
paths.init(STORAGE)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import terrain_types as tt  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def call(run, turn, tool, args):
    return wt.run_tool(wt.ToolCtx(run_id=run, turn=turn), tool, args)


def meta(kind):
    return (tt.get_type(kind) or {}).get("meta") or {}


A = wr.create_run("growth", "m", "p", "u", 60, 300000)

print("(a) shipped grass gets a flowering meadow")
res = call(A, 1, "update_terrain_type", {"kind": "grass", "undergrowth": 0.6,
                                         "undergrowth_style": "meadow"})
check("(a) ok", res.ok and res.line == 'updated terrain kind grass "Grass" (undergrowth 0.6 meadow)',
      res.line)
m = meta("grass")
check("(a) stored", m.get("undergrowth") == 0.6 and m.get("undergrowth_style") == "meadow"
      and m.get("sway_m") == 0.06, m)
check("(a) world row", tt.sources().get("grass") == "world", tt.sources().get("grass"))
res = call(A, 1, "world_overview", {})
check("(a) overview", "undergrowth 0.6 meadow" in res.line, res.line[:600])

print("(b) refusals")
for args, needle in (({"kind": "nope", "undergrowth": 0.5}, "unknown terrain kind"),
                     ({"kind": "grass"}, "nothing to change"),
                     ({"kind": "grass", "undergrowth": 1.5}, "undergrowth"),
                     ({"kind": "grass", "undergrowth": 0.333}, "undergrowth"),
                     ({"kind": "grass", "undergrowth_style": "jungle"}, "reeds"),
                     ({"kind": "grass", "undergrowth": 0.5, "color": "#ffffff"}, "color"),
                     ({"kind": "barrier", "undergrowth": 0.5}, "overlay")):
    before = copy.deepcopy(tt.effective_catalog())
    res = call(A, 1, "update_terrain_type", args)
    check(f"(b) refused {args}", not res.ok and needle in res.line, res.line)
    check(f"(b) nothing written {args}", tt.effective_catalog() == before)

print("(c) same again")
n = len(wr.entries(A))
res = call(A, 1, "update_terrain_type", {"kind": "grass", "undergrowth": 0.6,
                                         "undergrowth_style": "meadow"})
check("(c) nothing to change", res.ok and res.line == "nothing to change", res.line)
check("(c) no new row", len(wr.entries(A)) == n == 1, (n, len(wr.entries(A))))

print("(d) undo turn 1")
out = wu.undo(A, turn=1)
check("(d) complete", out["complete"], out)
check("(d) shipped again", tt.sources().get("grass") == "shared"
      and meta("grass").get("undergrowth") == 0.3 and "undergrowth_style" not in meta("grass"),
      (tt.sources().get("grass"), meta("grass")))

print("(e) null removes, two steps undone newest-first")
res = call(A, 2, "update_terrain_type", {"kind": "forest", "undergrowth_style": None})
check("(e) style removed", res.ok and "undergrowth_style" not in meta("forest")
      and meta("forest").get("undergrowth") == 0.6, (res.line, meta("forest")))
res = call(A, 2, "update_terrain_type", {"kind": "forest", "undergrowth": None})
check("(e) undergrowth removed", res.ok and "undergrowth" not in meta("forest"),
      (res.line, meta("forest")))
out = wu.undo(A, turn=2)
check("(e) undo complete", out["complete"], out)
check("(e) forest shipped again", tt.sources().get("forest") == "shared"
      and meta("forest").get("undergrowth") == 0.6
      and meta("forest").get("undergrowth_style") == "forest", meta("forest"))

wr.set_status(A, "rolled_back")

print("(f) a kind this run created, then updated")
B = wr.create_run("moss", "m", "p", "u", 60, 300000)
res = call(B, 1, "add_terrain_type", {"kind": "demo_moss", "name": "Moss", "color": "#557744",
                                      "undergrowth": 0.2})
check("(f) added", res.ok, res.line)
res = call(B, 2, "update_terrain_type", {"kind": "demo_moss", "undergrowth": 0.8,
                                         "undergrowth_style": "forest"})
check("(f) updated", res.ok and meta("demo_moss").get("undergrowth") == 0.8, res.line)
out = wu.undo(B)
check("(f) undo complete", out["complete"], out)
check("(f) demo_moss gone", tt.get_type("demo_moss") is None, tt.get_type("demo_moss"))

wr.set_status(B, "rolled_back")

print("(g) foreign change since")
C = wr.create_run("forest", "m", "p", "u", 60, 300000)
res = call(C, 1, "update_terrain_type", {"kind": "forest", "undergrowth": 0.9})
check("(g) updated", res.ok, res.line)
foreign = tt.get_type("forest")
foreign["meta"]["undergrowth"] = 0.2
tt.save_world_type(foreign)
preview = wu.discard_preview(C)
check("(g) preview", any("terrain kind forest was changed since" in l for l in preview), preview)
out = wu.undo(C)
check("(g) skipped", not out["complete"] and out["skipped"], out)
check("(g) foreign value kept", meta("forest").get("undergrowth") == 0.2, meta("forest"))

print("\nall ok" if not failures else f"\n{len(failures)} FAILED: {failures}")
sys.exit(1 if failures else 0)
