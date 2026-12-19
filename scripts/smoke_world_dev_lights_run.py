#!/usr/bin/env python3
"""Smoke: a World Dev FREE RUN that lights an alley (Paket 3 acceptance "Free-Run with check_lights and undo").

Usage:  ./.venv/bin/python -m scripts.smoke_world_dev_lights_run

Unlike scripts/smoke_world_dev_lights.py (tool by tool), this drives the real agent loop
(world_dev_agent.RunManager) with a scripted fake model — the way Game-Admin → World Dev runs a task —
so the tool tags, the journal, the refusal answers and the Discard path are the production ones.
A temp world (paths.init BEFORE any world-DB import), an empty ANIMATION_CLIPS_DIR; no server, no LLM.

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------
Fixture: prop LAMP (props.create_prop, one variant 0), location "Demo Tower" (loc_lr_tower, room "hall"
rect x -5, y -5, w 10, d 10). No world light, no light budget, no window_glow.

Turn 1, the model's replies in order (every one a single tool tag):
  1. set_atmosphere{light_budget 8}                                       -> written
  2. set_prop_light{LAMP, light {color #ff2fa8, kind spot, cone_deg 130}} -> REFUSED "10…120" (the run goes on)
  3. set_prop_light{LAMP, the same light with cone_deg 40}                -> written
  4.-13. place_light{x, z 5, height 4, light {range_m 6, intensity 1}} for x = 0, 1, …, 9 (10 world lights)
  14. place_light{loc_lr_tower, hall, at [2, 3], light {color #3050ff, flicker pulse}}        -> written
  15. update_location{loc_lr_tower, patch {map3d {window_glow {fraction 0.4, palette cold}}}} -> written
  16. check_lights{0, 0, 10, 10} (no budget given -> the world's 8)
  17. final text "Lit the alley."
check_lights, by hand: the box is one cell of 10 m (0…10 × 0…10). A light at (x, 5) with range 6 reaches the
cell (it lies inside), so all 10 sources count: 10 > 8 -> exactly "1 over budget", head "light budget 8 (world
setting) · 10 light sources reach the box · 1 lit cell".
Ranked from the cell centre (5, 5) with s = I·R²/max(d,1)² (R² = 36): d = |x - 5| -> x0 d 5 -> 1.44,
x1 d 4 -> 2.25, x9 d 4 -> 2.25, everyone else larger. The two weakest are x0 (1.44) and one of the
2.25 pair, so the "over:" line names x0's id and "10 sources".
After the turn: status awaiting_review; the journal has 14 written rows (1 + 1 + 10 + 1 + 1) and one refused
row; the tool answer to step 2 that the model saw in its next call contains "10…120".
Discard -> rolled_back; no world light, LAMP's variant has no light, light_budget unset, hall without "lights",
map3d without window_glow; the world is unfrozen again (it was not frozen before).
"""
import asyncio
import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_lrun_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_lrun_"))
paths.init(STORAGE)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import atmosphere as atm  # noqa: E402
from app.core import props  # noqa: E402
from app.core import world_dev_agent as wa  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core.llm_client import LLMChunk  # noqa: E402
from app.models import world_lights as wl  # noqa: E402
from app.models.world import (get_location_by_id, is_world_frozen,  # noqa: E402
                              set_world_frozen, upsert_location)

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


async def _active(_llm):
    return "t"


wa._chat_active = _active
wa._chat_done = lambda _task: None


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def astream(self, messages):
        self.calls.append([dict(m) for m in messages])
        reply = self.replies.pop(0) if self.replies else "Done."
        yield LLMChunk(content=reply)


def tag(tool, body):
    return f'<tool name="{tool}">{json.dumps(body)}</tool>'


LAMP = props.create_prop(name="Demo Alley Lamp", category="outdoor", width_m=0.4, depth_m=0.4,
                         height_m=3, tags=["lamp"], mount="floor")["id"]
SQ5 = [[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0]]
TOWER = "loc_lr_tower"
upsert_location({"id": TOWER, "name": "Demo Tower", "pos_x": 300.0, "pos_z": 0.0, "yaw_deg": 0.0,
                 "map3d": {"boundary": SQ5, "outline": SQ5},
                 "rooms": [{"id": "hall", "name": "Hall", "layout": {
                     "x": -5.0, "y": -5.0, "w": 10.0, "d": 10.0, "level": 0}}]},
                sync_world=False)

NEON = {"color": "#ff2fa8", "kind": "spot", "dir_deg": 0, "pitch_deg": -60, "cone_deg": 130,
        "intensity": 4, "range_m": 7, "flicker": "neon"}
REPLIES = ([tag("set_atmosphere", {"light_budget": 8}),
            tag("set_prop_light", {"prop_id": LAMP, "light": NEON}),
            tag("set_prop_light", {"prop_id": LAMP, "light": {**NEON, "cone_deg": 40}})]
           + [tag("place_light", {"x": x, "z": 5, "height_m": 4,
                                  "light": {"color": "#ffcc88", "range_m": 6, "intensity": 1}})
              for x in range(10)]
           + [tag("place_light", {"location_id": TOWER, "room_id": "hall", "at": [2, 3],
                                  "light": {"color": "#3050ff", "flicker": "pulse"}}),
              tag("update_location", {"id": TOWER, "patch": {"map3d": {
                  "window_glow": {"fraction": 0.4, "palette": "cold"}}}}),
              tag("check_lights", {"min_x": 0, "min_z": 0, "max_x": 10, "max_z": 10}),
              "Lit the alley."])


def hall():
    loc = get_location_by_id(TOWER) or {}
    return next(r for r in loc.get("rooms") or [] if r.get("id") == "hall")


async def main():
    set_world_frozen(False)
    rm = wa.RunManager()
    fake = FakeLLM(REPLIES)
    rm.llm_factory = lambda model, provider, max_tokens: (fake, None)
    run_id = await rm.start("Light the alley and the tower", "fake-model", "fake", "u1",
                            max_steps=40)
    for _ in range(2000):
        run = wr.get_run(run_id)
        if run["status"] != "running" and not rm.is_busy(run_id):
            break
        await asyncio.sleep(0.02)
    check("awaiting_review", run["status"] == "awaiting_review", (run["status"], run.get("note")))
    check("final note", run.get("note") == "Lit the alley.", run.get("note"))
    steps = wr.steps(run_id)
    written = [s for s in steps if s.get("kind") == "write" or s.get("status") == "written"]
    refused = [s for s in steps if s.get("status") == "refused" or s.get("kind") == "refused"]
    check("14 written rows", len(wr.entries(run_id)) == 14, len(wr.entries(run_id)))
    check("one refused step", len(refused) == 1, [(s.get("tool"), s.get("status"), s.get("kind")) for s in steps])
    seen = json.dumps(fake.calls[2] if len(fake.calls) > 2 else [])
    check("the model saw the refusal", "10…120" in seen or "10\\u2026120" in seen, seen[-400:])
    check("budget set", (atm.payload_block(atm.get_settings()) or {}).get("light_budget") == 8)
    check("prop light cone 40", (props.variant_light(LAMP) or {}).get("cone_deg") == 40.0,
          props.variant_light(LAMP))
    rows = wl.list_world_lights()
    check("10 world lights", len(rows) == 10, len(rows))
    x0 = next((r["id"] for r in rows if abs(r["x"]) < 1e-6), "")
    check("room light", len((hall().get("layout") or {}).get("lights") or []) == 1, hall())
    check("window_glow", ((get_location_by_id(TOWER) or {}).get("map3d") or {}).get("window_glow")
          == {"fraction": 0.4, "palette": "cold"}, (get_location_by_id(TOWER) or {}).get("map3d"))
    answer = json.dumps(fake.calls[-1][-1]) if fake.calls else ""
    check("check_lights head", "light budget 8 (world setting) · 10 light sources reach the box · "
          "1 lit cell" in json.loads(answer).get("content", "") if answer else False, answer[-600:])
    over = [l for l in json.loads(answer).get("content", "").splitlines() if l.startswith("over:")]
    check("check_lights over line", len(over) == 1 and "10 sources" in over[0] and x0 in over[0], over)
    check("1 over budget", "1 over budget" in answer, answer[-300:])

    await rm.discard(run_id)
    run = wr.get_run(run_id)
    check("rolled_back", run["status"] == "rolled_back", (run["status"], run.get("note")))
    check("no world light", wl.list_world_lights() == [], wl.list_world_lights())
    check("prop light gone", props.variant_light(LAMP) is None, props.variant_light(LAMP))
    check("budget unset", (atm.payload_block(atm.get_settings()) or {}).get("light_budget") is None,
          atm.get_settings())
    check("room light gone", "lights" not in (hall().get("layout") or {}), hall().get("layout"))
    check("window_glow gone", "window_glow" not in ((get_location_by_id(TOWER) or {}).get("map3d") or {}),
          (get_location_by_id(TOWER) or {}).get("map3d"))
    check("unfrozen", not is_world_frozen())


asyncio.run(main())
print("\nall ok" if not failures else f"\n{len(failures)} FAILED: {failures}")
sys.exit(1 if failures else 0)
