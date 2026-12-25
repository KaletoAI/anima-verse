#!/usr/bin/env python3
"""Smoke: the light of EVERY variant in find_props and the light a placed prop really has in map_region (Paket 3
acceptance N2/N3, 2026-12-19).

Usage:  ./.venv/bin/python -m scripts.smoke_world_dev_light_variants

A temp world (paths.init BEFORE any world-DB import), an empty ANIMATION_CLIPS_DIR; no server, no LLM, no meshes.
The props have no mesh, so props.active_variant_tiers (meshed, active variants in payload order) is replaced by a
stub naming store indices 0 and 1 — exactly what it answers for a prop with two meshed active variants.

Expected, by hand:
(a) LAMP with ONE variant and light {#ffb060, intensity 8, range 6} -> find_props line ends
    "· light omni #ffb060 intensity 8 range 6 m glow 0.1 m" (the old single form; a prop light's halo
    defaults to 0.1 m).
(b) add_variant(LAMP) -> variant 1 without a light -> "· lights v0 omni #ffb060 intensity 8 range 6 m glow 0.1 m; v1 none".
    set_prop_light{variant 1, the same light} -> "· light (all 2 variants) omni #ffb060 …".
(c) set_prop_light{variant 1, light {#3050ff, intensity 2, range 4}}; place_world_prop{LAMP, x 3, z 4, variant 1}
    and {LAMP, x 5, z 4, variant 0} -> map_region lists "v1 · light omni #3050ff intensity 2 range 4 m" for the
    first and "v0 · light omni #ffb060 intensity 8 range 6 m" for the second (resolved_variant: an authored
    index wins, modulo the 2 active variants).
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_lv_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_lv_"))
paths.init(STORAGE)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import props  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import registry as wt  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


LAMP = props.create_prop(name="Demo Post Lamp", category="outdoor", width_m=0.3, depth_m=0.3,
                         height_m=2.5, tags=["lamp"], mount="floor")["id"]
run = wr.create_run("variants", "m", "p", "u", 60, 300000)


def call(tool, args):
    return wt.run_tool(wt.ToolCtx(run_id=run, turn=1), tool, args)


def line():
    res = call("find_props", {"query": "post lamp"})
    return next((l for l in res.line.splitlines() if LAMP in l), res.line)


WARM = {"color": "#ffb060", "intensity": 8, "range_m": 6}
res = call("set_prop_light", {"prop_id": LAMP, "light": WARM})
check("(a) set", res.ok, res.line)
check("(a) one variant: one light", line().endswith("· light omni #ffb060 intensity 8 range 6 m glow 0.1 m"),
      line())

props.add_variant(LAMP)
check("(b) two variants", props.variant_count(LAMP) == 2, props.variant_count(LAMP))
check("(b) per variant", "· lights v0 omni #ffb060 intensity 8 range 6 m glow 0.1 m; v1 none" in line(), line())
res = call("set_prop_light", {"prop_id": LAMP, "variant": 1, "light": WARM})
check("(b) same on both", res.ok and "· light (all 2 variants) omni #ffb060 intensity 8 range 6 m" in line(),
      (res.line, line()))

res = call("set_prop_light", {"prop_id": LAMP, "variant": 1,
                              "light": {"color": "#3050ff", "intensity": 2, "range_m": 4}})
check("(c) v1 blue", res.ok, res.line)
props.active_variant_tiers = lambda pid: ([{"variant": 0}, {"variant": 1}] if pid == LAMP else [])
for x, v in ((3, 1), (5, 0)):
    res = call("place_world_prop", {"prop_id": LAMP, "x": x, "z": 4, "variant": v})
    check(f"(c) placed x {x}", res.ok, res.line)
res = call("map_region", {"min_x": 0, "min_z": 0, "max_x": 10, "max_z": 10})
rows = [l for l in res.line.splitlines() if l.startswith("prop ")]
blue = next((l for l in rows if "(3,4)" in l), "")
warm = next((l for l in rows if "(5,4)" in l), "")
check("(c) x 3 shows v1 blue", " v1 · light omni #3050ff intensity 2 range 4 m" in blue, rows)
check("(c) x 5 shows v0 warm", " v0 · light omni #ffb060 intensity 8 range 6 m" in warm, rows)

wr.set_status(run, "rolled_back")
print("\nall ok" if not failures else f"\n{len(failures)} FAILED: {failures}")
sys.exit(1 if failures else 0)
