#!/usr/bin/env python3
"""Smoke: a World Dev FREE RUN that makes a street rain (Paket 4 acceptance 4: "Free-Run sets weather,
puddles and shelter only through tools; undo restores everything; with mode fixed the prompt says rain").

Usage:  ./.venv/bin/python -m scripts.smoke_world_dev_weather_run

Drives the real agent loop (world_dev_agent.RunManager) with a scripted fake model — the way Game-Admin →
World Dev runs a task — so the tool tags, the journal, the refusal answers and the Discard path are the
production ones. A temp world (paths.init BEFORE any world-DB import), an empty ANIMATION_CLIPS_DIR; no server,
no LLM.

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------
Fixture: prop AWNING (props.create_prop, no shelter flag). No weather, no world terrain kind, no world prop.
The season word the clock stands in is read once (game_time().season_atmosphere()["weather"]).

Turn 1, the model's replies in order (every one a single tool tag):
  1. read_manual{weather}                                                   -> read
  2. set_atmosphere{weather {mode fixed, rain 1.4}}                          -> REFUSED "0…1" (the run goes on)
  3. set_atmosphere{preset rain_night}                                       -> written
  4. add_terrain_type{demo_street, puddles 0.6}                              -> written
  5. add_terrain_type{demo_grate, puddles 0}                                 -> written (no puddles key)
  6. set_prop_shelter{AWNING, true}                                          -> written
  7. place_world_prop{AWNING, x 2, z 2, shelter false}                        -> written (own value)
  8. update_world_prop{that id, patch {shelter null}}                         -> written (follows the library)
  9. world_overview                                                           -> read
 10. final text "It rains."
After the turn: status awaiting_review; 6 journal entries (3, 4, 5, 6, 7, 8); one refused step whose answer the
model saw in its next call ("0…1"). The worldmap block weather == {fixed, 0.5, 0.5, 90.0, 0.25}
(PRESETS["rain_night"]), the prompt weather (game_time().atmosphere()) says "rain" whatever the season says,
demo_street carries puddles 0.6, demo_grate none (puddles 0 = no key), AWNING's flag true, the placement's own value null, the
overview answer names "puddles 0.6" and "weather fixed — rain 0.5".
Discard -> rolled_back; no weather (and no preset) stored, both kinds gone, AWNING's flag false, no world
prop; the prompt weather is the season's own word again; the world is unfrozen again.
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

CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_wrun_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_wrun_"))
paths.init(STORAGE)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import atmosphere as atm  # noqa: E402
from app.core import props  # noqa: E402
from app.core import terrain_types as tt  # noqa: E402
from app.core import world_dev_agent as wa  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core.llm_client import LLMChunk  # noqa: E402
from app.core.timeutils import game_time  # noqa: E402
from app.models import world_props as wp  # noqa: E402
from app.models.world import is_world_frozen, set_world_frozen  # noqa: E402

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
        if callable(reply):
            reply = reply()
        yield LLMChunk(content=reply)


def tag(tool, body):
    return f'<tool name="{tool}">{json.dumps(body)}</tool>'


AWNING = props.create_prop(name="Demo Awning", category="outdoor", width_m=3, depth_m=1.5,
                           height_m=2.6, tags=["awning"], mount="floor")["id"]
SEASON_WORD = game_time().season_atmosphere()["weather"]


def placed_id():
    rows = wp.list_world_props()
    return rows[0]["id"] if rows else "missing"


REPLIES = [tag("read_manual", {"section": "weather"}),
           tag("set_atmosphere", {"weather": {"mode": "fixed", "rain": 1.4}}),
           tag("set_atmosphere", {"preset": "rain_night"}),
           tag("add_terrain_type", {"kind": "demo_street", "name": "Demo street", "color": "#2a2a2e",
                                    "puddles": 0.6}),
           tag("add_terrain_type", {"kind": "demo_grate", "name": "Demo grate", "color": "#444444",
                                    "puddles": 0}),
           tag("set_prop_shelter", {"prop_id": AWNING, "shelter": True}),
           tag("place_world_prop", {"prop_id": AWNING, "x": 2, "z": 2, "shelter": False}),
           lambda: tag("update_world_prop", {"id": placed_id(), "patch": {"shelter": None}}),
           tag("world_overview", {}),
           "It rains."]


async def main():
    set_world_frozen(False)
    rm = wa.RunManager()
    fake = FakeLLM(REPLIES)
    rm.llm_factory = lambda model, provider, max_tokens: (fake, None)
    run_id = await rm.start("Make the street rain", "fake-model", "fake", "u1", max_steps=40)
    for _ in range(2000):
        run = wr.get_run(run_id)
        if run["status"] != "running" and not rm.is_busy(run_id):
            break
        await asyncio.sleep(0.02)
    check("awaiting_review", run["status"] == "awaiting_review", (run["status"], run.get("note")))
    check("final note", run.get("note") == "It rains.", run.get("note"))
    steps = wr.steps(run_id)
    refused = [s for s in steps if s.get("status") == "refused" or s.get("kind") == "refused"]
    check("6 journal entries", len(wr.entries(run_id)) == 6, len(wr.entries(run_id)))
    check("one refused step", len(refused) == 1,
          [(s.get("tool"), s.get("status"), s.get("kind")) for s in steps])
    seen = json.dumps(fake.calls[2] if len(fake.calls) > 2 else [])
    check("the model saw the refusal", "0…1" in seen or "0\\u20261" in seen, seen[-400:])
    block = atm.payload_block(atm.get_settings()) or {}
    check("weather rain_night", block.get("weather") == {"mode": "fixed", "rain": 0.5, "wetness": 0.5,
                                                         "wind_deg": 90.0, "wind": 0.25},
          block.get("weather"))
    check("prompt says rain", game_time().atmosphere()["weather"] == "rain", game_time().atmosphere())
    cat = tt.effective_catalog()
    check("street puddles", (cat.get("demo_street", {}).get("meta") or {}).get("puddles") == 0.6,
          cat.get("demo_street"))
    check("grate no puddles", "puddles" not in (cat.get("demo_grate", {}).get("meta") or {}),
          cat.get("demo_grate"))
    check("awning shelter", props.prop_shelter(AWNING) is True)
    rows = wp.list_world_props()
    check("placement follows library", len(rows) == 1 and rows[0].get("shelter") is None, rows)
    overview = json.dumps(fake.calls[-1][-1]) if fake.calls else ""
    check("overview answer", "puddles 0.6" in overview and "weather fixed \\u2014 rain 0.5" in overview,
          overview[-600:])

    await rm.discard(run_id)
    run = wr.get_run(run_id)
    check("rolled_back", run["status"] == "rolled_back", (run["status"], run.get("note")))
    s = atm.get_settings()
    check("no weather stored", "weather" not in s and "preset" not in s, s)
    cat = tt.effective_catalog()
    check("kinds gone", "demo_street" not in cat and "demo_grate" not in cat)
    check("awning flag false", props.prop_shelter(AWNING) is False)
    check("no world prop", wp.list_world_props() == [], wp.list_world_props())
    check("prompt season again", game_time().atmosphere()["weather"] == SEASON_WORD,
          game_time().atmosphere())
    check("unfrozen", not is_world_frozen())


asyncio.run(main())
print("\nall ok" if not failures else f"\n{len(failures)} FAILED: {failures}")
sys.exit(1 if failures else 0)
