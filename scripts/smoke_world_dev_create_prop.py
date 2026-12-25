#!/usr/bin/env python3
"""Smoke: World Dev free mode — library prop creation tool: create_prop.

A temp world (STORAGE_DIR / INSTANCE_DIR temp dirs, paths.init BEFORE any
world-DB import), an EMPTY ANIMATION_CLIPS_DIR; no server, no LLM, no GPU.
``props.trigger_generation``, ``props.is_pending`` and
``app.imagegen.base.media_generation_enabled`` are monkeypatched to record
calls deterministically. Every tool call goes through
``world_dev.registry.run_tool`` exactly as the agent loop calls it.

Usage:
    ./.venv/bin/python -m scripts.smoke_world_dev_create_prop

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------

1. ``props.auto_generation_size(width_m, depth_m, height_m)``:
   Formula: ``max_dim = max(w, d, h) or 1.0``,
   ``face_num = clamp(round(6000 * max_dim), 2000, 20000)``,
   ``texture_size = 512 if max_dim <= 0.5 else (1024 if max_dim < 1.5 else 2048)``.
   Hand-derived cases:
   - 1.2 × 0.8 × 1.6 m -> max_dim = 1.6 -> round(6000 * 1.6) = 9600,
     1.6 >= 1.5 -> (9600, 2048).
   - 0.4 × 0.4 × 0.3 m -> max_dim = 0.4 -> round(6000 * 0.4) = 2400,
     0.4 <= 0.5 -> (2400, 512).
   - 0.8 × 0.6 × 1.0 m -> max_dim = 1.0 -> round(6000 * 1.0) = 6000,
     0.5 < 1.0 < 1.5 -> (6000, 1024).
   - 0.1 × 0.1 × 0.1 m -> max_dim = 0.1 -> round(600) = 600 -> clamped 2000,
     0.1 <= 0.5 -> (2000, 512).
   - 5.0 × 2.0 × 1.0 m -> max_dim = 5.0 -> round(30000) -> clamped 20000,
     5.0 >= 1.5 -> (20000, 2048).

2. Run 1 — create_prop with media ON, duplicate hint, same-turn placement,
   check_run mesh pending/missing, and full discard:
   - Pre-existing library prop EXISTING_FORGE ("Old Stone Forge", 1×1×1 m) and
     a quest-scoped prop ("Quest Stone Forge", quest_run="qr_1").
   - Pre-existing location "Demo Smithy" with room "Workshop" laid out 6×6 m
     (0..6 × 0..6).
   - create_prop "Stone Forge" (1.2×0.8×1.6 m, mount "floor", category
     "crafting", tags ["forge", "smithy"]):
     * sidecar exists with source == "generated", mount == "floor",
       variant_dims == {1.2, 0.8, 1.6}, description stored on primary variant;
     * trigger_generation called once with (pid, prompt="", face_num=9600,
       texture_size=2048);
     * result line queues mesh generation and appends
       '; similar existing: <EXISTING_FORGE> "Old Stone Forge"' (quest prop
       excluded).
   - place_room_prop of the new meshless prop in "Workshop" at (3, 3) yaw 0
     succeeds in the same turn (footprint [2.4, 3.6] × [2.6, 3.4] inside 6×6).
   - place_world_prop of the new meshless prop at (30, 30) succeeds in the same
     turn.
   - check_run lists 'prop <p1> "Stone Forge": mesh pending' while is_pending
     reports p1, and 'prop <p1> "Stone Forge": mesh missing' once not pending.
   - Second create_prop "Iron Cauldron" (0.4×0.4×0.3 m, mount "surface",
     prompt="product shot of a cast-iron cauldron") calls trigger_generation
     with (p2, prompt="product shot of a cast-iron cauldron", face_num=2400,
     texture_size=512) and has no "; similar existing:" suffix.
   - Discard of Run 1 (wu.undo(run1)) walks the journal backwards: removes the
     world prop placement and the room prop placement (restoring Demo Smithy to
     SMITHY_BEFORE) before removing both created prop directories; EXISTING_FORGE
     remains untouched.

3. Run 2 & Run 2b — media OFF (instance switch False, or run media_enabled False):
   - trigger_generation is NOT called; result line ends with
     '— no mesh generated (media off); the admin can generate it in Props'.

4. Run 3 — validation refusals, delete_created{kind: "prop"}, and 6-prop cap:
   - Refused without writing (journal step kind "refused"): bad mount ("roof"),
     size 0 (width_m=0), size > 20 (height_m=25), missing description (omitted
     and empty), name > 60 chars, category > 40 chars.
   - delete_created{kind: "prop", id}: refused while is_pending is non-empty
     with "its mesh generation is still running — delete the prop in Props when
     it has finished"; succeeds once not pending, deleting the prop directory
     and marking the creating journal row undone (so it no longer counts toward
     the 6-prop cap). Refused for pre-existing EXISTING_FORGE.
   - Creating 6 props in the run succeeds; the 7th create_prop is refused
     mentioning the limit of 6 and find_props.

5. Run 4 — Discard while is_pending is non-empty:
   - create_prop "Carved Idol" (0.5×0.5×1.2 m, mount "floor") + place_room_prop
     in "Workshop" at (3, 3).
   - With p_pend marked pending, wu.undo(run4) removes the room placement
     (Demo Smithy == SMITHY_BEFORE), leaves p_pend's directory on disk, returns
     complete=False, and reports skip reason
     "its mesh generation is still running — delete the prop in Props when it has finished".
"""
from __future__ import annotations

import atexit
import copy
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_cprop_clips_"))
STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_cprop_"))
INSTANCE = Path(tempfile.mkdtemp(prefix="smoke_wd_cprop_inst_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)
os.environ["STORAGE_DIR"] = str(STORAGE)
os.environ["INSTANCE_DIR"] = str(INSTANCE)
os.environ["ANIMATION_RIG_FILE"] = str(INSTANCE / "rig.fbx")
for _d in (CLIPS, STORAGE, INSTANCE):
    atexit.register(shutil.rmtree, _d, ignore_errors=True)

from app.core import paths  # noqa: E402

paths.init(STORAGE)
paths.init_instance(INSTANCE)
paths.get_config_path().write_text(
    json.dumps({"game": {"discovery_range_m": 0}}), encoding="utf-8"
)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import props  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402
from app.imagegen import base as imagegen_base  # noqa: E402
from app.models import world_props as wp  # noqa: E402
from app.models.world import get_location_by_id, list_locations  # noqa: E402

failures: list[str] = []


def check(label: str, cond: object, detail: object = None) -> None:
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def call(run_id: str, tool: str, args: dict, turn: int = 1) -> wt.ToolResult:
    return wt.run_tool(wt.ToolCtx(run_id=run_id, turn=turn), tool, args)


# ── Monkeypatch media_generation_enabled / trigger_generation / is_pending ─
gen_calls: list[tuple[str, dict]] = []
pending_set: set[str] = set()
master_media_on = True


def _fake_media_enabled() -> bool:
    return master_media_on


def _fake_trigger_generation(prop_id: str, **kwargs) -> bool:
    gen_calls.append((prop_id, kwargs))
    return True


def _fake_is_pending(prop_id: str = "") -> list[str]:
    if not prop_id:
        return sorted(pending_set)
    return [prop_id] if prop_id in pending_set else []


imagegen_base.media_generation_enabled = _fake_media_enabled
props.trigger_generation = _fake_trigger_generation
props.is_pending = _fake_is_pending


# ── 1. auto_generation_size ──────────────────────────────────────────────
print("1. auto_generation_size")
check("1a 1.2x0.8x1.6 -> (9600, 2048)",
      props.auto_generation_size(1.2, 0.8, 1.6) == (9600, 2048),
      props.auto_generation_size(1.2, 0.8, 1.6))
check("1b 0.4x0.4x0.3 -> (2400, 512)",
      props.auto_generation_size(0.4, 0.4, 0.3) == (2400, 512),
      props.auto_generation_size(0.4, 0.4, 0.3))
check("1c 0.8x0.6x1.0 -> (6000, 1024)",
      props.auto_generation_size(0.8, 0.6, 1.0) == (6000, 1024),
      props.auto_generation_size(0.8, 0.6, 1.0))
check("1d 0.1x0.1x0.1 -> clamped (2000, 512)",
      props.auto_generation_size(0.1, 0.1, 0.1) == (2000, 512),
      props.auto_generation_size(0.1, 0.1, 0.1))
check("1e 5.0x2.0x1.0 -> clamped (20000, 2048)",
      props.auto_generation_size(5.0, 2.0, 1.0) == (20000, 2048),
      props.auto_generation_size(5.0, 2.0, 1.0))


# ── Pre-run fixtures ─────────────────────────────────────────────────────
EXISTING_FORGE = props.create_prop(
    name="Old Stone Forge", category="crafting",
    width_m=1.0, depth_m=1.0, height_m=1.0, mount="floor",
    description="weathered brick forge"
)["id"]
QUEST_FORGE = props.create_prop(
    name="Quest Stone Forge", category="crafting",
    width_m=1.0, depth_m=1.0, height_m=1.0, mount="floor",
    description="quest forge", quest_run="qr_1"
)["id"]

seed_run = wr.create_run("seed", "m", "p", "u", 60, 600000)
res_seed = call(seed_run, "create_location", {
    "data": {"name": "Demo Smithy", "rooms": [{"name": "Workshop"}]},
    "x": 100, "z": 100,
    "boundary": [[-10, -10], [10, -10], [10, 10], [-10, 10]],
})
check("fixture: Demo Smithy created", res_seed.ok and res_seed.wrote, res_seed)
SMITHY_LOC = next(l for l in list_locations() if l.get("name") == "Demo Smithy")
SMITHY_ID = SMITHY_LOC["id"]
WORKSHOP_ID = next(r["id"] for r in SMITHY_LOC["rooms"] if r.get("name") == "Workshop")
res_lay = call(seed_run, "set_room_layout", {
    "location_id": SMITHY_ID,
    "layout": {"rooms": [{"id": WORKSHOP_ID, "x": -3, "y": -3, "w": 6, "d": 6}]},
})
check("fixture: Workshop laid out", res_lay.ok and res_lay.wrote, res_lay)
wr.set_status(seed_run, "accepted")
SMITHY_BEFORE = copy.deepcopy(get_location_by_id(SMITHY_ID))


# ── 2. Run 1: create_prop (media ON), placement, check_run, discard ──────
print("2. create_prop (media ON), same-turn placement, check_run, discard")
run1 = wr.create_run("create prop media on", "m", "p", "u", 40, 300000)

res_p1 = call(run1, "create_prop", {
    "name": "Stone Forge",
    "category": "crafting",
    "width_m": 1.2,
    "depth_m": 0.8,
    "height_m": 1.6,
    "mount": "floor",
    "description": "dark grey stone blacksmith forge with glowing coal bed",
    "tags": ["forge", "smithy"],
})
check("2a create_prop ok and wrote", res_p1.ok and res_p1.wrote, res_p1)
p1 = (wr.entries(run1)[0].get("target_id") or "") if wr.entries(run1) else ""
expected_p1_line = (
    f'created prop {p1} "Stone Forge" 1.2×0.8×1.6 m mount floor — '
    "mesh generation queued; usable now in place_room_prop / place_world_prop / "
    "along / scatter (shows once its mesh exists); "
    f'similar existing: {EXISTING_FORGE} "Old Stone Forge"'
)
check("2a exact result line with duplicate hint (quest prop excluded)",
      res_p1.line == expected_p1_line, res_p1.line)

meta1 = props.read_sidecar(p1, read_only=True)
check("2b sidecar exists with source 'generated', mount 'floor', category, tags",
      meta1.get("source") == "generated"
      and meta1.get("mount") == "floor"
      and meta1.get("category") == "crafting"
      and meta1.get("tags") == ["forge", "smithy"],
      meta1)
check("2b sidecar variant_dims == 1.2 x 0.8 x 1.6 and description stored",
      props.variant_dims(meta1) == {"width_m": 1.2, "depth_m": 0.8, "height_m": 1.6}
      and props.variant_description(meta1)
      == "dark grey stone blacksmith forge with glowing coal bed",
      (props.variant_dims(meta1), props.variant_description(meta1)))
check("2c trigger_generation called once with (p1, prompt='', face_num=9600, texture_size=2048)",
      gen_calls == [(p1, {"prompt": "", "face_num": 9600, "texture_size": 2048})],
      gen_calls)

res_place_room = call(run1, "place_room_prop", {
    "location_id": SMITHY_ID,
    "room_id": WORKSHOP_ID,
    "prop_id": p1,
    "x": 3,
    "z": 3,
    "yaw": 0,
})
check("2d place_room_prop of new meshless prop succeeds in same turn",
      res_place_room.ok and res_place_room.wrote, res_place_room)
workshop_props = next(
    r.get("layout", {}).get("props") or []
    for r in (get_location_by_id(SMITHY_ID) or {}).get("rooms") or []
    if r.get("id") == WORKSHOP_ID
)
check("2d room placement stored",
      len(workshop_props) == 1 and workshop_props[0].get("prop_id") == p1,
      workshop_props)

res_place_world = call(run1, "place_world_prop", {"prop_id": p1, "x": 30, "z": 30})
check("2e place_world_prop of new meshless prop succeeds in same turn",
      res_place_world.ok and res_place_world.wrote, res_place_world)
check("2e world prop stored", len(wp.list_world_props()) == 1, wp.list_world_props())

pending_set.add(p1)
res_cr_pending = call(run1, "check_run", {})
check("2f check_run lists mesh pending while is_pending",
      res_cr_pending.ok
      and f'prop {p1} "Stone Forge": mesh pending' in res_cr_pending.line.splitlines(),
      res_cr_pending.line)

pending_set.clear()
res_cr_missing = call(run1, "check_run", {})
check("2f check_run lists mesh missing when not pending",
      res_cr_missing.ok
      and f'prop {p1} "Stone Forge": mesh missing' in res_cr_missing.line.splitlines(),
      res_cr_missing.line)

gen_calls.clear()
res_p2 = call(run1, "create_prop", {
    "name": "Iron Cauldron",
    "category": "cookware",
    "width_m": 0.4,
    "depth_m": 0.4,
    "height_m": 0.3,
    "mount": "surface",
    "description": "black cast-iron three-legged cauldron",
    "prompt": "product shot of a cast-iron cauldron",
})
p2 = (wr.entries(run1)[0].get("target_id") or "") if wr.entries(run1) else ""
check("2g small prop create_prop ok with custom prompt",
      res_p2.ok and res_p2.wrote
      and "; similar existing:" not in res_p2.line,
      res_p2)
check("2g trigger_generation called with (p2, prompt=..., face_num=2400, texture_size=512)",
      gen_calls == [(p2, {
          "prompt": "product shot of a cast-iron cauldron",
          "face_num": 2400,
          "texture_size": 512,
      })],
      gen_calls)

preview1 = wu.discard_preview(run1)
check("2h discard_preview lists created props",
      f'prop {p1} "Stone Forge"' in preview1
      and f'prop {p2} "Iron Cauldron"' in preview1,
      preview1)

undo1 = wu.undo(run1)
check("2h discard complete True", undo1.get("complete") is True and not undo1.get("skipped"), undo1)
check("2h world prop placement removed", wp.list_world_props() == [], wp.list_world_props())
check("2h room prop placement removed (Smithy == SMITHY_BEFORE)",
      get_location_by_id(SMITHY_ID) == SMITHY_BEFORE)
check("2h both created prop directories removed",
      not props.prop_dir(p1).exists() and not props.prop_dir(p2).exists(),
      (props.prop_dir(p1).exists(), props.prop_dir(p2).exists()))
check("2h pre-existing library prop untouched",
      props.prop_dir(EXISTING_FORGE).exists())
wr.set_status(run1, "rolled_back")


# ── 3. Run 2 & 2b: media OFF ─────────────────────────────────────────────
print("3. Media OFF gates")
gen_calls.clear()
master_media_on = False
run2 = wr.create_run("media master off", "m", "p", "u", 40, 300000, media_enabled=True)
res_off_master = call(run2, "create_prop", {
    "name": "Burlap Sack",
    "category": "storage",
    "width_m": 0.5,
    "depth_m": 0.4,
    "height_m": 0.7,
    "mount": "floor",
    "description": "coarse brown burlap grain sack tied with twine",
})
p_off1 = wr.entries(run2)[0]["target_id"]
check("3a master media off -> not called and line says media off",
      res_off_master.ok and gen_calls == []
      and res_off_master.line == (
          f'created prop {p_off1} "Burlap Sack" 0.5×0.4×0.7 m mount floor — '
          "no mesh generated (media off); the admin can generate it in Props"
      ),
      (res_off_master.line, gen_calls))
wu.undo(run2)
wr.set_status(run2, "rolled_back")

master_media_on = True
run2b = wr.create_run("run media off", "m", "p", "u", 40, 300000, media_enabled=False)
res_off_run = call(run2b, "create_prop", {
    "name": "Torch Post",
    "category": "lighting",
    "width_m": 0.25,
    "depth_m": 0.25,
    "height_m": 1.8,
    "mount": "floor",
    "description": "wooden post with iron bracket holding a pitch torch",
})
p_off2 = wr.entries(run2b)[0]["target_id"]
check("3b run media_enabled False -> not called and line says media off",
      res_off_run.ok and gen_calls == []
      and res_off_run.line == (
          f'created prop {p_off2} "Torch Post" 0.25×0.25×1.8 m mount floor — '
          "no mesh generated (media off); the admin can generate it in Props"
      ),
      (res_off_run.line, gen_calls))
wu.undo(run2b)
wr.set_status(run2b, "rolled_back")


# ── 4. Run 3: validation refusals, delete_created, 6-prop cap ────────────
print("4. Validation refusals, delete_created, and 6-prop cap")
gen_calls.clear()
run3 = wr.create_run("validation and cap", "m", "p", "u", 40, 300000)
props_before_v = {p["id"] for p in props.list_props(read_only=True)}

bad_cases = [
    ("4a bad mount", {
        "name": "Bad Mount", "category": "misc",
        "width_m": 1, "depth_m": 1, "height_m": 1,
        "mount": "roof", "description": "stone block",
    }, "floor, wall, ceiling, surface"),
    ("4a width_m 0", {
        "name": "Zero Size", "category": "misc",
        "width_m": 0, "depth_m": 1, "height_m": 1,
        "mount": "floor", "description": "stone block",
    }, "0.05…20"),
    ("4a height_m > 20", {
        "name": "Huge Size", "category": "misc",
        "width_m": 1, "depth_m": 1, "height_m": 25,
        "mount": "floor", "description": "stone block",
    }, "0.05…20"),
    ("4a missing description", {
        "name": "No Desc", "category": "misc",
        "width_m": 1, "depth_m": 1, "height_m": 1,
        "mount": "floor",
    }, "'description'"),
    ("4a empty description", {
        "name": "Empty Desc", "category": "misc",
        "width_m": 1, "depth_m": 1, "height_m": 1,
        "mount": "floor", "description": "   ",
    }, "'description'"),
    ("4a name > 60 chars", {
        "name": "N" * 61, "category": "misc",
        "width_m": 1, "depth_m": 1, "height_m": 1,
        "mount": "floor", "description": "stone block",
    }, "60"),
    ("4a category > 40 chars", {
        "name": "Long Cat", "category": "c" * 41,
        "width_m": 1, "depth_m": 1, "height_m": 1,
        "mount": "floor", "description": "stone block",
    }, "40"),
]
for label, bad_args, needle in bad_cases:
    r_bad = call(run3, "create_prop", bad_args)
    check(label,
          not r_bad.ok and not r_bad.wrote and needle in r_bad.line
          and wr.steps(run3)[-1]["kind"] == "refused",
          r_bad)
check("4a no props written by refused calls",
      {p["id"] for p in props.list_props(read_only=True)} == props_before_v
      and gen_calls == [])

res_del_target = call(run3, "create_prop", {
    "name": "Temp Anvil",
    "category": "crafting",
    "width_m": 0.8,
    "depth_m": 0.4,
    "height_m": 0.8,
    "mount": "floor",
    "description": "heavy black wrought-iron blacksmith anvil",
})
p_del = wr.entries(run3)[0]["target_id"]
check("4b Temp Anvil created", res_del_target.ok and props.prop_dir(p_del).exists())

pending_set.add(p_del)
res_dc_pend = call(run3, "delete_created", {"kind": "prop", "id": p_del})
check("4b delete_created refused while pending with exact reason",
      not res_dc_pend.ok
      and "its mesh generation is still running — delete the prop in Props when it has finished"
      in res_dc_pend.line
      and props.prop_dir(p_del).exists(),
      res_dc_pend)

pending_set.clear()
res_dc_foreign = call(run3, "delete_created", {"kind": "prop", "id": EXISTING_FORGE})
check("4b delete_created refuses pre-existing prop",
      not res_dc_foreign.ok and props.prop_dir(EXISTING_FORGE).exists(),
      res_dc_foreign)

res_dc_ok = call(run3, "delete_created", {"kind": "prop", "id": p_del})
check("4b delete_created removes created prop once not pending",
      res_dc_ok.ok and not props.prop_dir(p_del).exists(),
      res_dc_ok)

created_six: list[str] = []
for idx in range(1, 7):
    r_ok = call(run3, "create_prop", {
        "name": f"Demo Piece {idx}",
        "category": "decor",
        "width_m": 0.5,
        "depth_m": 0.5,
        "height_m": 0.5,
        "mount": "floor",
        "description": f"carved wooden decorative piece number {idx}",
    })
    check(f"4c create_prop #{idx} of 6 succeeds", r_ok.ok and r_ok.wrote, r_ok)
    created_six.append(wr.entries(run3)[0]["target_id"])

gen_before_7 = len(gen_calls)
res_7th = call(run3, "create_prop", {
    "name": "Demo Piece 7",
    "category": "decor",
    "width_m": 0.5,
    "depth_m": 0.5,
    "height_m": 0.5,
    "mount": "floor",
    "description": "seventh carved wooden decorative piece",
})
check("4c 7th create_prop refused naming limit 6 and find_props",
      not res_7th.ok and not res_7th.wrote
      and "6" in res_7th.line and "find_props" in res_7th.line
      and len(gen_calls) == gen_before_7
      and wr.steps(run3)[-1]["kind"] == "refused",
      res_7th)

undo3 = wu.undo(run3)
check("4c undo of 6 props complete",
      undo3.get("complete") is True
      and all(not props.prop_dir(pid).exists() for pid in created_six),
      undo3)
wr.set_status(run3, "rolled_back")


# ── 5. Run 4: discard while is_pending ───────────────────────────────────
print("5. Discard while is_pending")
run4 = wr.create_run("discard pending prop", "m", "p", "u", 40, 300000)
res_pend_create = call(run4, "create_prop", {
    "name": "Carved Idol",
    "category": "statue",
    "width_m": 0.5,
    "depth_m": 0.5,
    "height_m": 1.2,
    "mount": "floor",
    "description": "weathered green jade carved idol on a square plinth",
})
p_pend = wr.entries(run4)[0]["target_id"]
res_pend_place = call(run4, "place_room_prop", {
    "location_id": SMITHY_ID,
    "room_id": WORKSHOP_ID,
    "prop_id": p_pend,
    "x": 3,
    "z": 3,
    "yaw": 0,
})
check("5a Carved Idol created and placed in Workshop",
      res_pend_create.ok and res_pend_place.ok)

pending_set.add(p_pend)
undo4 = wu.undo(run4)
check("5b room placement undone even when prop is pending",
      get_location_by_id(SMITHY_ID) == SMITHY_BEFORE)
check("5b pending prop directory survives discard",
      props.prop_dir(p_pend).exists())
check("5b undo complete is False and skip reason reported",
      undo4.get("complete") is False
      and len(undo4.get("skipped") or []) == 1
      and undo4["skipped"][0].get("reason")
      == "its mesh generation is still running — delete the prop in Props when it has finished",
      undo4)
pending_set.clear()
wr.set_status(run4, "rollback_incomplete")


# ── 6. Landing mesh fitted INSIDE the asked box; check_run reports it ────
print("6. landing mesh fitted inside the asked box; check_run reports it")
# Cube rule unchanged: a one-size prop (2 m cube) with a mesh box
# 1 × 0.5 × 0.25 (w, h, d) -> ratios 2/1, 2/0.5, 2/0.25 -> f = 2
# -> 2 × 1 × 0.5 m (width, height, depth) = the old largest-edge rule.
cube_id = props.create_prop(name="Cube Crate", width_m=2.0,
                            description="wooden crate")["id"]
cube_meta = props.read_sidecar(cube_id)
cube_meta["bbox"] = [1.0, 0.5, 0.25]
props._redistribute_dims(cube_meta, None)
cube_dims = props.variant_dims(cube_meta)
check("6a placeholder cube keeps its largest edge",
      cube_dims == {"width_m": 2.0, "depth_m": 0.5, "height_m": 1.0}, cube_dims)

run5 = wr.create_run("fence", "m", "p", "u", 60, 600000)
res_fence = call(run5, "create_prop", {
    "name": "Split Rail Fence", "category": "fence",
    "width_m": 3.0, "depth_m": 0.3, "height_m": 1.1, "mount": "floor",
    "description": "a long, low split-rail fence section of weathered wood",
})
fence_id = wr.entries(run5)[0]["target_id"]
# The mesh came out squarer than asked (measured on a real run): box
# 1.98103 × 1.62 × 0.1951 (w, h, d). Ratios: 3/1.98103 = 1.5144,
# 1.1/1.62 = 0.67901, 0.3/0.1951 = 1.5377 -> f = 0.67901 ->
# width 1.98103·0.67901 = 1.3451 -> 1.35, height 1.1, depth
# 0.1951·0.67901 = 0.13248 -> 0.13. The old largest-edge rule gave
# 3 × 2.45 × 0.30 (a 2.45 m tall fence).
fence_meta = props.read_sidecar(fence_id)
fence_meta["bbox"] = [1.98103, 1.62, 0.1951]
props._redistribute_dims(fence_meta, None)
props._write_sidecar(fence_id, fence_meta)
fence_dims = props.variant_dims(fence_meta)
check("6b fence fitted inside 3 × 0.3 × 1.1",
      res_fence.ok and fence_dims == {"width_m": 1.35, "depth_m": 0.13, "height_m": 1.1},
      fence_dims)

_real_get_prop = props.get_prop


def _get_prop_with_model(pid, **kw):
    rec = _real_get_prop(pid, **kw)
    if rec is not None and pid == fence_id:
        rec = dict(rec, has_model=True)
    return rec


props.get_prop = _get_prop_with_model
res_cr_fit = call(run5, "check_run", {})
props.get_prop = _real_get_prop
check("6c check_run reports the fitted size against the asked one",
      f'prop {fence_id} "Split Rail Fence": mesh fitted to 1.35×0.13×1.1 m '
      "(asked 3×0.3×1.1 m)" in (res_cr_fit.line or ""), res_cr_fit.line)
wu.undo(run5)
wr.set_status(run5, "rolled_back")

print()
if failures:
    print(f"FAILED ({len(failures)}): " + "; ".join(failures))
    sys.exit(1)
print("smoke_world_dev_create_prop: all checks passed")
