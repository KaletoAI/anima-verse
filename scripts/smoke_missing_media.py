#!/usr/bin/env python3
"""Smoke: missing media of the world and the media lane during turns (Paket 6 stage 1).

Usage:
    ./.venv/bin/python scripts/smoke_missing_media.py

A temp world, no server, no LLM, no render (the gallery producer is a fake).

Three places with one room each: 4 picture steps per place (day/night of the
place and of the room), no hull.
  (a) "Demo A" gets a day picture of the place by hand: it lacks 3 steps, B and C 4
      -> places 3, steps 11, pictures 3 (A still lacks its night), hulls 0.
  (b) request() queues 3 rows under the run id "world"; again -> 0.
      A restart (reset_on_boot) with the first row "running" -> requeued 1.
      run_lane -> 11 producer calls, then nothing is missing.
  (c) Lane during a turn: run with B and C queued; turn 2 writes B only -> B's row
      is cancelled "turn 2 changes it", C's row stays queued.
  (d) The lost steps (noodle bar): the lane renders C's first step; meanwhile a
      turn writes C and ends (schedule) -> the new row holds the 3 other steps,
      the current one is not planned twice.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
TMP = Path(tempfile.mkdtemp(prefix="smoke_missing_media_"))
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
os.environ["ANIMATION_CLIPS_DIR"] = str(TMP / "clips")

from app.core import paths  # noqa: E402

paths.init(TMP / "world")

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import missing_media  # noqa: E402
from app.core import world_dev_media as wdm  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import registry as wt  # noqa: E402
from app.core.task_queue import get_task_queue  # noqa: E402
from app.models.world import (get_gallery_dir, list_locations, set_gallery_image_room,  # noqa: E402
                              set_gallery_image_type)

get_task_queue()._started = True
failures, CALLS, HOOK = [], [], {}


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def picture(loc_id, step_id):
    kind, room = step_id.split(":", 1)
    gdir = get_gallery_dir(loc_id)
    gdir.mkdir(parents=True, exist_ok=True)
    name = f"{kind}_{room or 'place'}_{len(CALLS)}.png"
    (gdir / name).write_bytes(b"png")
    set_gallery_image_type(loc_id, name, kind)
    if room:
        set_gallery_image_room(loc_id, name, room)
    return name


def fake_gallery(ctx, kind, ident, step):
    CALLS.append((ident, step.id))
    if HOOK.get("fn"):
        HOOK.pop("fn")()
    name = picture(ident, step.id)
    path = get_gallery_dir(ident) / name
    return "", [{"type": "gallery_image", "location_id": ident, "image": name, "path": wdm._rel(path),
                 "size": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns}]


wdm.PRODUCERS["gallery"] = fake_gallery
wdm.route_check = lambda *a, **k: None
wdm.step_gate = lambda run, *a, **k: None if (run or {}).get("media_enabled") else "off"

RUN = wr.create_run("mm", "m", "p", "u", 60, 300000)
wr.next_turn(RUN)


def call(tool, args, turn):
    return wt.run_tool(wt.ToolCtx(run_id=RUN, turn=turn), tool, args)


for i, name in enumerate("ABC"):
    call("create_location", {"data": {"name": f"Demo {name}", "indoor": "outdoor", "rooms": [{"name": "Room"}]},
                             "x": i * 40, "z": 0}, 1)
IDS = {l["name"][-1]: str(l["id"]) for l in list_locations()}
wr.set_status(RUN, "accepted")

print("(a) what is missing")
picture(IDS["A"], "day:")
got = missing_media.summary()
check("counts", got == {"places": 3, "steps": 11, "pictures": 3, "hulls": 0}, got)
R0 = wr.create_run("read", "m", "p", "u", 60, 300000)
line = wt.run_tool(wt.ToolCtx(run_id=R0, turn=1), "world_overview", {}).line
check("overview", "media missing: 3 places without a day or night picture" in line, line)
wr.set_status(R0, "accepted")

print("(b) request, restart, lane")
check("3 places queued", missing_media.request() == 3)
check("again: 0", missing_media.request() == 0)
rows = wr.media_rows(wdm.WORLD_RUN)
wr.update_media_row(rows[0]["id"], status="running")
check("restart requeues", wdm.reset_on_boot()["requeued"] == 1)
wdm.run_lane({})
check("11 pictures rendered", len(CALLS) == 11, CALLS)
check("rows done", {r["status"] for r in wr.media_rows(wdm.WORLD_RUN)} == {"done"})
check("nothing missing", missing_media.summary()["places"] == 0, missing_media.summary())

print("(c) a turn cancels only what it writes")
RUN = wr.create_run("mm2", "m", "p", "u", 60, 300000)
wr.next_turn(RUN)
for k in "BC":
    call("update_location", {"id": IDS[k], "patch": {"image_prompt_day": f"new {k}", "image_prompt_night": f"night {k}"}}, 1)
wr.set_status(RUN, "awaiting_review")
wdm.schedule(RUN)
wr.set_status(RUN, "running")
wr.next_turn(RUN)
call("update_location", {"id": IDS["B"], "patch": {"image_prompt_day": "newer B"}}, 2)
rows = {r["target_id"]: r for r in wr.media_rows(RUN)}
check("B cancelled", (rows[IDS["B"]]["status"], rows[IDS["B"]]["note"]) == ("cancelled", "turn 2 changes it"), rows)
check("C still queued", rows[IDS["C"]]["status"] == "queued", rows)

print("(d) a turn that ends while the cancelled row renders")
planned = [s["id"] for s in rows[IDS["C"]]["steps"]]
seen = {}


def turn_during_render():
    call("update_location", {"id": IDS["C"], "patch": {"description": "touched"}}, 2)
    wr.set_status(RUN, "awaiting_review")
    wdm.schedule(RUN)
    seen["rows"] = [(r["target_id"], [s["id"] for s in r["steps"]])
                    for r in wr.media_rows(RUN, statuses=("queued",))]


CALLS.clear()
HOOK["fn"] = turn_during_render
wdm.run_lane({})
again = dict(seen["rows"]).get(IDS["C"])
check("the open steps are queued again, the current one is not", again == planned[1:], (planned, seen))
of_c = [s for i, s in CALLS if i == IDS["C"]]
check("every step of C rendered exactly once", sorted(of_c) == sorted(planned), of_c)
check("nothing left to plan", wdm.plan(RUN) == [], wdm.plan(RUN))

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all ok'}")
sys.exit(1 if failures else 0)
