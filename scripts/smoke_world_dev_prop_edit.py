#!/usr/bin/env python3
"""Smoke: World Dev free mode — room/world prop editing, home character lookup,
character home/schedule field reads, location rooms echo, and along-row occlusion.

A temp world (STORAGE_DIR / INSTANCE_DIR temp dirs, paths.init BEFORE any
world-DB import), an EMPTY ANIMATION_CLIPS_DIR; no server, no LLM. Every tool
call goes through ``world_dev.registry.run_tool`` exactly as the agent loop calls
it.

Usage:
    ./.venv/bin/python -m scripts.smoke_world_dev_prop_edit

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------

Library props (created via props.create_prop):
  - BED:    "Demo Bed", width 1.2, depth 2.0, height 0.8, mount floor
      at yaw 0  -> ex 1.2, ez 2.0 -> hx 0.6, hz 1.0
      at yaw 90 -> ex 2.0, ez 1.2 -> hx 1.0, hz 0.6
  - HEARTH: "Demo Hearth", width 1.6, depth 0.8, height 1.4, mount floor
      at yaw 0  -> ex 1.6, ez 0.8 -> hx 0.8, hz 0.4
      at yaw 90 -> ex 0.8, ez 1.6 -> hx 0.4, hz 0.8
  - LAMP:   "Demo Lantern", width 0.4, depth 0.4, height 1.2, mount floor
      model URL = "/assets/props/<LAMP>/model"

Pre-run fixture location "Demo House" (LID) at (100, 100), boundary ±10 square:
  - "Main Hall" (HALL), laid out at x=-5, y=-4, w=6, d=6 (room frame 0..6 x 0..6)
  - "Side Chamber" (CHAMBER), laid out at x=1, y=-4, w=4, d=6 (room frame 0..4 x 0..6;
    shares wall x=1 with Main Hall so closed rooms form one building)
  Seeded in Main Hall before any run (append_room_props):
  - P_BED:    prop_id BED,    at [1.5, 2.0], yaw 0,  label "Wrong Bed"
              footprint [0.9, 2.1] x [1.0, 3.0]
  - P_HEARTH: prop_id HEARTH, at [4.5, 1.0], yaw 90, offset_y 0.1
              footprint [4.1, 4.9] x [0.2, 1.8]
  LOC_BEFORE = deepcopy(get_location_by_id(LID))

Pre-run world prop WP_PRE (world_props.save_world_prop):
  prop_id LAMP, x 25.5, z -12.0, yaw_deg 45.0, offset_y 0.0, variant None.
  WP_PRE_ROW = deepcopy(world_prop_row(WP_PRE)).

Cases:
  (a) list_room_props:
      - list_room_props{location_id: LID} -> 2 exact lines (__ground__ has no
        props so it is omitted; Side Chamber has no props):
        line 0: '<HALL> "Main Hall" · <P_BED> <BED> "Demo Bed" at (1.5, 2) yaw 0 · 1.2×2×0.8 m · label "Wrong Bed"'
        line 1: '<HALL> "Main Hall" · <P_HEARTH> <HEARTH> "Demo Hearth" at (4.5, 1) yaw 90 · 1.6×0.8×1.4 m'
      - list_room_props{location_id: LID, room_id: CHAMBER} ->
        'no props in room <CHAMBER> "Side Chamber" of <LID>'.
      - On scratch location LID_G: a placement referencing missing prop id
        "ghost-prop" prints '(not in library)', and a placement on "__ground__"
        makes "__ground__" appear when room_id is omitted.

  (b) remove_room_prop + run undo:
      - unknown place_id "p_nope" -> refused, names "list_room_props".
      - remove_room_prop{location_id: LID, room_id: HALL, place_id: P_BED} ->
        exact line:
        'removed prop <BED> "Demo Bed" (<P_BED>) from room <HALL> "Main Hall" of <LID>'.
        Main Hall holds 1 placement (P_HEARTH).
      - wu.undo(run1) -> complete True, get_location_by_id(LID) == LOC_BEFORE.

  (c) move_room_prop:
      - Self-overlap accepted: move P_BED to x=1.7 (z, yaw omitted -> kept as
        2.0, 0). New footprint [1.1, 2.3] x [1.0, 3.0] overlaps old [0.9, 2.1]
        x [1.0, 3.0], accepted because ignore_place_id excludes P_BED itself.
        Exact line:
        'moved prop <BED> "Demo Bed" (<P_BED>) to (1.7, 2) yaw 0 in room <HALL> "Main Hall" of <LID>'.
        id, prop_id, label "Wrong Bed" preserved.
      - Move P_HEARTH within Main Hall to (4.5, 4.5) yaw 0 -> ok, offset_y 0.1
        preserved (footprint [3.7, 5.3] x [4.1, 4.9] inside 6x6).
      - Overlap with another placement refused: move P_BED to (4.5, 4.5) ->
        [3.9, 5.1] x [3.5, 5.5] overlaps P_HEARTH -> refused naming P_HEARTH.
      - to_room without x/z refused: {to_room: CHAMBER} and {to_room: CHAMBER,
        x: 2} -> both refused.
      - to_room with x and z accepted: {to_room: CHAMBER, x: 2, z: 3, yaw: 90}
        (in 4x6 chamber, hx=1.0, hz=0.6 -> [1, 3] x [2.4, 3.6] fits) -> P_BED
        removed from Main Hall and stored in Side Chamber with id and label kept.
      - wu.undo(run2) -> complete True, get_location_by_id(LID) == LOC_BEFORE.

  (d) delete_world_prop:
      - Pre-run WP_PRE deleted in turn 1 -> exact line:
        'deleted world prop <WP_PRE> (<LAMP>) at (25.5,-12)'; row is gone.
      - WP_NEW placed in turn 1 at (30, 30); delete_world_prop{id: WP_NEW} in
        turn 1 -> refused naming "created in this turn" and "delete_created".
      - Turn 2: delete_world_prop{id: WP_NEW} -> ok, exact line:
        'deleted world prop <WP_NEW> (<LAMP>) at (30,30) (created in step #<seq>, an earlier turn)'.
      - wu.undo(run3) -> complete True; WP_NEW absent, world_prop_row(WP_PRE)
        == WP_PRE_ROW.

  (e) find_characters{home} & get_character{fields: [home, home_room, schedule, known_places]}:
      - Second place "Demo Forge" (FORGE) at (150, 100).
      - "Demo Resident": home LID, home_room "Side Chamber",
        schedule [{hour: 0, sleep: True}, {hour: 9, location: FORGE, role: "smithing"},
                  {hour: 18, role: "resting"}].
      - "Demo Drifter": home FORGE, placed at LID.
      - find_characters{home: "Demo House"} and {home: LID} -> 1 line ("Demo Resident"
        only, not Drifter), ending ' · home <LID> "Demo House" / Side Chamber'.
      - get_character{name: "Demo Resident", fields: ["home", "home_room",
        "schedule", "known_places"]} -> home == LID, home_room == CHAMBER,
        schedule JSON == [{hour: 0, sleep: true}, {hour: 9, location: FORGE,
        role: "smithing"}, {hour: 18, role: "resting"}], known_places JSON ==
        [LID, FORGE]; sending the read schedule straight back to update_character
        succeeds.

  (f) update_location with get_location rooms echo:
      - get_location{id: LID, fields: ["rooms"]} returns rooms carrying both
        "layout" (with props) and "activities".
      - Sending that exact rooms list (with Main Hall's description edited,
        layout and activities untouched) to update_location succeeds and keeps
        the props and layout intact.
      - Changing layout (w -> 99) is refused with:
        "'layout' is read-only here — set_room_layout writes floor plans, place/move/remove_room_prop the props".
      - Changing activities (["dance"]) is refused with today's 'activity_hint'
        message.

  (g) Terrain along-row occlusion warnings:
      - Sampling rule (_stroke_along_samples): stations every 1 m at
        0, 1, ..., floor(L) (plus L when L is non-integer).
      - Boundary rule (_along_occlusion_warnings): closed-rim containment
        (world_geometry.polygon_distance(x, z, poly) <= _RIM_EPS, 1e-9), so a
        sample lying on a polygon edge counts as covered.
      - Case g1 (10 m line (0,0)->(10,0), polygon x in [5,10], z in [-5,5]):
          stations s = 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10 -> 11 samples.
          x = 0, 1, 2, 3, 4 -> outside (5 samples).
          x = 5, 6, 7, 8, 9, 10 -> inside/on rim (6 samples, x=5 and x=10 on edges).
          share = round(6 * 100 / 11) = round(54.545...) = 55 -> "55%".
      - Case g2 (9 m line (1,20)->(10,20), polygon x in [6,10], z in [15,25]):
          stations s = 0, 1, ..., 9 -> 10 samples at x = 1, 2, ..., 10.
          x = 1, 2, 3, 4, 5 -> outside (5 samples).
          x = 6, 7, 8, 9, 10 -> inside/on rim (5 samples).
          share = round(5 * 100 / 10) = 50 -> "50%".
      - Forward warning (written stroke area at z_order 0 under existing z_order 1
        polygon), cleared by update_terrain_area raising z_order to 2, and
        reverse warning (new z_order 3 polygon covering the z_order 2 stroke's
        along rows -> 'covers 55% of the along rows of <id> "Demo Fence" —
        those parts are not drawn').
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

CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_pedit_clips_"))
STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_pedit_"))
INSTANCE = Path(tempfile.mkdtemp(prefix="smoke_wd_pedit_inst_"))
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
from app.models import world_props as wp  # noqa: E402
from app.models.character import save_character_current_location  # noqa: E402
from app.models.world import (  # noqa: E402
    GROUND_ROOM_ID,
    append_room_props,
    get_location_by_id,
    list_locations,
    upsert_location,
)

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def call(run_id, tool, args, turn=1):
    return wt.run_tool(wt.ToolCtx(run_id=run_id, turn=turn), tool, args)


def named(name):
    return next((l for l in list_locations() if l.get("name") == name), {})


def room_of(lid, rname):
    return next((r for r in (get_location_by_id(lid) or {}).get("rooms") or []
                 if r.get("name") == rname), {})


# ── Library props & pre-run fixtures ─────────────────────────────────────
BED = props.create_prop(
    name="Demo Bed", category="furniture",
    width_m=1.2, depth_m=2.0, height_m=0.8, mount="floor",
)["id"]
HEARTH = props.create_prop(
    name="Demo Hearth", category="furniture",
    width_m=1.6, depth_m=0.8, height_m=1.4, mount="floor",
)["id"]
LAMP = props.create_prop(
    name="Demo Lantern", category="light",
    width_m=0.4, depth_m=0.4, height_m=1.2, mount="floor",
)["id"]
LAMP_URL = f"/assets/props/{LAMP}/model"

seed_run = wr.create_run("seed", "m", "p", "u", 60, 600000)
res_seed = call(seed_run, "create_location", {
    "data": {"name": "Demo House",
             "rooms": [{"name": "Main Hall"}, {"name": "Side Chamber"}]},
    "x": 100, "z": 100,
    "boundary": [[-10, -10], [10, -10], [10, 10], [-10, 10]],
})
check("fixture: Demo House created", res_seed.ok and res_seed.wrote, res_seed)
LID = named("Demo House").get("id") or ""
HALL = room_of(LID, "Main Hall").get("id") or ""
CHAMBER = room_of(LID, "Side Chamber").get("id") or ""

res_lay = call(seed_run, "set_room_layout", {
    "location_id": LID,
    "layout": {"rooms": [
        {"id": HALL, "x": -5, "y": -4, "w": 6, "d": 6},
        {"id": CHAMBER, "x": 1, "y": -4, "w": 4, "d": 6},
    ]},
})
check("fixture: rooms laid out", res_lay.ok and res_lay.wrote, res_lay)
wr.set_status(seed_run, "accepted")

check("fixture: seeded 2 room props", append_room_props(LID, HALL, [
    {"id": "pbed01", "prop_id": BED, "at": [1.5, 2.0], "yaw": 0, "label": "Wrong Bed"},
    {"id": "phearth01", "prop_id": HEARTH, "at": [4.5, 1.0], "yaw": 90, "offset_y": 0.1},
]))
P_BED = "pbed01"
P_HEARTH = "phearth01"
LOC_BEFORE = copy.deepcopy(get_location_by_id(LID))

WP_PRE = wp.save_world_prop({
    "prop_id": LAMP, "x": 25.5, "z": -12.0,
    "yaw_deg": 45.0, "offset_y": 0.0, "variant": None,
})["id"]
WP_PRE_ROW = copy.deepcopy(wu.world_prop_row(WP_PRE))


# ── (a) list_room_props ──────────────────────────────────────────────────
print("(a) list_room_props")
run1 = wr.create_run("prop_edit_1", "m", "p", "u", 60, 600000)

res_list = call(run1, "list_room_props", {"location_id": LID})
check("(a) list_room_props ok", res_list.ok and not res_list.wrote, res_list)
want_lines = [
    f'{HALL} "Main Hall" · {P_BED} {BED} "Demo Bed" at (1.5, 2) yaw 0 · 1.2×2×0.8 m · label "Wrong Bed"',
    f'{HALL} "Main Hall" · {P_HEARTH} {HEARTH} "Demo Hearth" at (4.5, 1) yaw 90 · 1.6×0.8×1.4 m',
]
check("(a) list_room_props exact lines",
      res_list.line.splitlines() == want_lines,
      (res_list.line.splitlines(), want_lines))

res_empty = call(run1, "list_room_props", {"location_id": LID, "room_id": CHAMBER})
check("(a) empty room message",
      res_empty.ok and res_empty.line == f'no props in room {CHAMBER} "Side Chamber" of {LID}',
      res_empty.line)

# Scratch location for missing library prop + __ground__ inclusion rule
wr.set_status(run1, "accepted")
run_g = wr.create_run("seed_g", "m", "p", "u", 20, 100000)
call(run_g, "create_location", {
    "data": {"name": "Demo Ghost Yard", "rooms": [{"name": "Shed"}]},
    "x": -300, "z": -300, "boundary": [[-6, -6], [6, -6], [6, 6], [-6, 6]],
})
LID_G = named("Demo Ghost Yard").get("id") or ""
SHED_G = room_of(LID_G, "Shed").get("id") or ""
call(run_g, "set_room_layout", {
    "location_id": LID_G,
    "layout": {"rooms": [{"id": SHED_G, "x": -2, "y": -2, "w": 4, "d": 4}]},
})
append_room_props(LID_G, SHED_G, [{"id": "pghost1", "prop_id": "ghost-prop", "at": [2, 2], "yaw": 15}])
append_room_props(LID_G, GROUND_ROOM_ID, [{"id": "pground1", "prop_id": LAMP, "at": [0, 0], "yaw": 0}])
res_ghost = call(run_g, "list_room_props", {"location_id": LID_G})
g_lines = res_ghost.line.splitlines()
check("(a) missing library prop shows (not in library)",
      any("pghost1 ghost-prop (not in library) at (2, 2) yaw 15" in ln for ln in g_lines),
      g_lines)
check("(a) __ground__ included when it has props",
      any(ln.startswith(f'{GROUND_ROOM_ID} "') and "pground1" in ln for ln in g_lines),
      g_lines)
wr.set_status(run_g, "accepted")


# ── (b) remove_room_prop + undo ──────────────────────────────────────────
print("(b) remove_room_prop")
run_rm = wr.create_run("prop_remove", "m", "p", "u", 60, 600000)

res_rm_bad = call(run_rm, "remove_room_prop", {
    "location_id": LID, "room_id": HALL, "place_id": "p_nope",
})
check("(b) missing placement refused with list_room_props hint",
      not res_rm_bad.ok and not res_rm_bad.wrote and "list_room_props" in res_rm_bad.line,
      res_rm_bad)

res_rm = call(run_rm, "remove_room_prop", {
    "location_id": LID, "room_id": HALL, "place_id": P_BED,
})
want_rm = f'removed prop {BED} "Demo Bed" ({P_BED}) from room {HALL} "Main Hall" of {LID}'
check("(b) remove_room_prop ok", res_rm.ok and res_rm.wrote, res_rm)
check("(b) remove_room_prop exact line", res_rm.line == want_rm, (res_rm.line, want_rm))
after_rm_props = ((room_of(LID, "Main Hall").get("layout") or {}).get("props")) or []
check("(b) one placement left (P_HEARTH)",
      [p.get("id") for p in after_rm_props] == [P_HEARTH], after_rm_props)

rep_rm = wu.undo(run_rm)
check("(b) undo complete", rep_rm.get("complete") is True, rep_rm)
check("(b) location restored identically after undo",
      get_location_by_id(LID) == LOC_BEFORE,
      get_location_by_id(LID))
wr.set_status(run_rm, "rolled_back")


# ── (c) move_room_prop ───────────────────────────────────────────────────
print("(c) move_room_prop")
run_mv = wr.create_run("prop_move", "m", "p", "u", 60, 600000)

# Self-collision accepted: nudge P_BED by 0.2 m (new [1.1,2.3]x[1.0,3.0] overlaps old [0.9,2.1]x[1.0,3.0])
res_mv_self = call(run_mv, "move_room_prop", {
    "location_id": LID, "room_id": HALL, "place_id": P_BED, "x": 1.7,
})
want_mv = (f'moved prop {BED} "Demo Bed" ({P_BED}) to (1.7, 2) yaw 0 '
           f'in room {HALL} "Main Hall" of {LID}')
check("(c) self-overlapping move accepted", res_mv_self.ok and res_mv_self.wrote, res_mv_self)
check("(c) move_room_prop exact line", res_mv_self.line == want_mv, (res_mv_self.line, want_mv))
moved_bed = next(
    (p for p in ((room_of(LID, "Main Hall").get("layout") or {}).get("props") or [])
     if p.get("id") == P_BED), {},
)
check("(c) id, prop_id and label preserved",
      moved_bed.get("id") == P_BED and moved_bed.get("prop_id") == BED
      and moved_bed.get("label") == "Wrong Bed" and moved_bed.get("at") == [1.7, 2.0],
      moved_bed)

# Move P_HEARTH within room, preserving offset_y 0.1
res_mv_h = call(run_mv, "move_room_prop", {
    "location_id": LID, "room_id": HALL, "place_id": P_HEARTH,
    "x": 4.5, "z": 4.5, "yaw": 0,
})
check("(c) move P_HEARTH within room ok", res_mv_h.ok and res_mv_h.wrote, res_mv_h)
moved_h = next(
    (p for p in ((room_of(LID, "Main Hall").get("layout") or {}).get("props") or [])
     if p.get("id") == P_HEARTH), {},
)
check("(c) offset_y preserved on move", moved_h.get("offset_y") == 0.1, moved_h)

# Move onto another placement refused
res_mv_col = call(run_mv, "move_room_prop", {
    "location_id": LID, "room_id": HALL, "place_id": P_BED, "x": 4.5, "z": 4.5,
})
check("(c) move onto another placement refused",
      not res_mv_col.ok and not res_mv_col.wrote
      and "overlaps" in res_mv_col.line and P_HEARTH in res_mv_col.line,
      res_mv_col)

# to_room without x/z refused
res_to_noxz = call(run_mv, "move_room_prop", {
    "location_id": LID, "room_id": HALL, "place_id": P_BED, "to_room": CHAMBER,
})
check("(c) to_room without x and z refused",
      not res_to_noxz.ok and not res_to_noxz.wrote and "'x'" in res_to_noxz.line and "'z'" in res_to_noxz.line,
      res_to_noxz)
res_to_noz = call(run_mv, "move_room_prop", {
    "location_id": LID, "room_id": HALL, "place_id": P_BED, "to_room": CHAMBER, "x": 2,
})
check("(c) to_room without z refused",
      not res_to_noz.ok and not res_to_noz.wrote, res_to_noz)

# to_room with x and z transfers placement
res_to_ok = call(run_mv, "move_room_prop", {
    "location_id": LID, "room_id": HALL, "place_id": P_BED,
    "to_room": CHAMBER, "x": 2, "z": 3, "yaw": 90,
})
check("(c) to_room with x and z ok", res_to_ok.ok and res_to_ok.wrote, res_to_ok)
hall_ids = [p.get("id") for p in ((room_of(LID, "Main Hall").get("layout") or {}).get("props") or [])]
cham_props = ((room_of(LID, "Side Chamber").get("layout") or {}).get("props") or [])
check("(c) P_BED moved from Main Hall to Side Chamber with label kept",
      P_BED not in hall_ids and len(cham_props) == 1
      and cham_props[0].get("id") == P_BED and cham_props[0].get("label") == "Wrong Bed",
      (hall_ids, cham_props))

rep_mv = wu.undo(run_mv)
check("(c) undo move run complete", rep_mv.get("complete") is True, rep_mv)
check("(c) location back to LOC_BEFORE", get_location_by_id(LID) == LOC_BEFORE)
wr.set_status(run_mv, "rolled_back")


# ── (d) delete_world_prop ────────────────────────────────────────────────
print("(d) delete_world_prop")
run_wp = wr.create_run("world_prop_del", "m", "p", "u", 60, 600000)

res_dwp = call(run_wp, "delete_world_prop", {"id": WP_PRE}, turn=1)
want_dwp = f"deleted world prop {WP_PRE} ({LAMP}) at (25.5,-12)"
check("(d) pre-run world prop deleted", res_dwp.ok and res_dwp.wrote, res_dwp)
check("(d) delete_world_prop exact line", res_dwp.line == want_dwp, (res_dwp.line, want_dwp))
check("(d) WP_PRE gone from storage", wu.world_prop_row(WP_PRE) is None)

known_wps = {r["id"] for r in wp.list_world_props()}
res_pwp = call(run_wp, "place_world_prop", {"prop_id": LAMP, "x": 30, "z": 30}, turn=1)
check("(d) new world prop placed in turn 1", res_pwp.ok and res_pwp.wrote, res_pwp)
WP_NEW = next((r["id"] for r in wp.list_world_props() if r["id"] not in known_wps), "")
create_seq = res_pwp.seq

res_same_turn = call(run_wp, "delete_world_prop", {"id": WP_NEW}, turn=1)
check("(d) same-turn delete_world_prop refused with delete_created hint",
      not res_same_turn.ok and not res_same_turn.wrote
      and "created in this turn" in res_same_turn.line
      and "delete_created" in res_same_turn.line
      and wu.world_prop_row(WP_NEW) is not None,
      res_same_turn)

res_earlier_turn = call(run_wp, "delete_world_prop", {"id": WP_NEW}, turn=2)
want_earlier = (f"deleted world prop {WP_NEW} ({LAMP}) at (30,30) "
                f"(created in step #{create_seq}, an earlier turn)")
check("(d) earlier-turn delete_world_prop ok",
      res_earlier_turn.ok and res_earlier_turn.wrote
      and res_earlier_turn.line == want_earlier
      and wu.world_prop_row(WP_NEW) is None,
      (res_earlier_turn.line, want_earlier))

rep_wp = wu.undo(run_wp)
check("(d) undo run complete", rep_wp.get("complete") is True, rep_wp)
check("(d) WP_PRE restored identically", wu.world_prop_row(WP_PRE) == WP_PRE_ROW,
      (wu.world_prop_row(WP_PRE), WP_PRE_ROW))
check("(d) WP_NEW net absent", wu.world_prop_row(WP_NEW) is None)
wr.set_status(run_wp, "rolled_back")


# ── (e) find_characters home filter & get_character home/schedule read ───
print("(e) find_characters & get_character")
run_ch = wr.create_run("char_home_sched", "m", "p", "u", 60, 600000)

res_fg = call(run_ch, "create_location", {
    "data": {"name": "Demo Forge", "rooms": [{"name": "Smithy"}]},
    "x": 150, "z": 100, "boundary": [[-6, -6], [6, -6], [6, 6], [-6, 6]],
})
check("(e) Demo Forge created", res_fg.ok and res_fg.wrote, res_fg)
FORGE = named("Demo Forge").get("id") or ""

SCHED_SLOTS = [
    {"hour": 0, "sleep": True},
    {"hour": 9, "location": FORGE, "role": "smithing"},
    {"hour": 18, "role": "resting"},
]
res_c1 = call(run_ch, "create_character", {
    "data": {"name": "Demo Resident"},
    "home": LID,
    "home_room": "Side Chamber",
    "schedule": SCHED_SLOTS,
})
check("(e) Demo Resident created", res_c1.ok and res_c1.wrote, res_c1)

res_c2 = call(run_ch, "create_character", {
    "data": {"name": "Demo Drifter"},
    "home": FORGE,
})
check("(e) Demo Drifter created", res_c2.ok and res_c2.wrote, res_c2)
save_character_current_location("Demo Drifter", LID)

res_fc_name = call(run_ch, "find_characters", {"home": "Demo House"})
res_fc_id = call(run_ch, "find_characters", {"home": LID})
check("(e) find_characters{home} matches only Demo Resident",
      res_fc_name.ok and res_fc_name.line == res_fc_id.line
      and len(res_fc_name.line.splitlines()) == 1
      and '"Demo Resident"' in res_fc_name.line
      and '"Demo Drifter"' not in res_fc_name.line,
      res_fc_name.line)
check("(e) find_characters line ends with home + home room",
      res_fc_name.line.endswith(f' · home {LID} "Demo House" / Side Chamber'),
      res_fc_name.line)

res_gc = call(run_ch, "get_character", {
    "name": "Demo Resident",
    "fields": ["home", "home_room", "schedule", "known_places"],
})
check("(e) get_character ok", res_gc.ok, res_gc)
gc_lines = res_gc.line.splitlines()
check("(e) home field read",
      f"home:\n{LID}" in res_gc.line and f"home_room:\n{CHAMBER}" in res_gc.line,
      res_gc.line)
sched_idx = gc_lines.index("schedule:") if "schedule:" in gc_lines else -1
read_sched = json.loads(gc_lines[sched_idx + 1]) if sched_idx >= 0 else None
check("(e) schedule matches update_character input shape",
      read_sched == SCHED_SLOTS, (read_sched, SCHED_SLOTS))
kp_idx = gc_lines.index("known_places:") if "known_places:" in gc_lines else -1
read_kp = json.loads(gc_lines[kp_idx + 1]) if kp_idx >= 0 else None
check("(e) known_places read", read_kp == [LID, FORGE], read_kp)

res_rt_sched = call(run_ch, "update_character", {
    "name": "Demo Resident",
    "patch": {"schedule": read_sched},
})
check("(e) schedule read round-trips into update_character",
      res_rt_sched.ok and res_rt_sched.wrote, res_rt_sched)


# ── (f) update_location with get_location rooms echo ─────────────────────
print("(f) update_location rooms echo")
loc_f = copy.deepcopy(get_location_by_id(LID))
for r in loc_f.get("rooms") or []:
    if r.get("id") == HALL:
        r["activities"] = [{"id": "feast", "name": "Feast"}]
upsert_location(loc_f, sync_world=True)

res_gl = call(run_ch, "get_location", {"id": LID, "fields": ["rooms"]})
check("(f) get_location rooms ok", res_gl.ok, res_gl)
rooms_json = res_gl.line.split("rooms:\n", 1)[1]
echo_rooms = json.loads(rooms_json)
check("(f) echoed rooms carry layout and activities",
      any("layout" in r and "activities" in r for r in echo_rooms),
      echo_rooms)

hall_layout_before = copy.deepcopy(room_of(LID, "Main Hall").get("layout"))
for r in echo_rooms:
    if r.get("id") == HALL:
        r["description"] = "A hall with two props kept intact."
res_echo_ok = call(run_ch, "update_location", {
    "id": LID, "patch": {"rooms": echo_rooms},
})
check("(f) update_location with unchanged layout+activities echo succeeds",
      res_echo_ok.ok and res_echo_ok.wrote, res_echo_ok)
hall_after = room_of(LID, "Main Hall")
check("(f) description updated and layout+props+activities preserved",
      hall_after.get("description") == "A hall with two props kept intact."
      and hall_after.get("layout") == hall_layout_before
      and hall_after.get("activities") == [{"id": "feast", "name": "Feast"}]
      and len((hall_after.get("layout") or {}).get("props") or []) == 2,
      hall_after)

bad_layout_rooms = copy.deepcopy(echo_rooms)
for r in bad_layout_rooms:
    if r.get("id") == HALL:
        r["layout"]["w"] = 99
res_bad_lay = call(run_ch, "update_location", {
    "id": LID, "patch": {"rooms": bad_layout_rooms},
})
want_lay_msg = ("'layout' is read-only here — set_room_layout writes floor plans, "
                "place/move/remove_room_prop the props")
check("(f) changed layout refused with new message",
      not res_bad_lay.ok and not res_bad_lay.wrote and want_lay_msg in res_bad_lay.line,
      res_bad_lay.line)

bad_act_rooms = copy.deepcopy(echo_rooms)
for r in bad_act_rooms:
    if r.get("id") == HALL:
        r["activities"] = ["dance"]
res_bad_act = call(run_ch, "update_location", {
    "id": LID, "patch": {"rooms": bad_act_rooms},
})
check("(f) changed activities keeps activity_hint refusal",
      not res_bad_act.ok and not res_bad_act.wrote and "'activity_hint'" in res_bad_act.line,
      res_bad_act.line)


# ── (g) Terrain along-row occlusion warnings ─────────────────────────────
print("(g) along-row occlusion warnings")
# g1: cover polygon x in [5, 10] at z_order 1 first, then stroke (0,0)->(10,0) at z_order 0
# 11 samples at x=0,1,...,10; closed-rim containment includes x=5,6,7,8,9,10 -> 6/11 -> 55%
res_cov = call(run_ch, "add_terrain_area", {
    "kind": "grass", "label": "Demo Cover", "z_order": 1,
    "polygon": [[5, -5], [10, -5], [10, 5], [5, 5]],
})
check("(g1) cover area added", res_cov.ok and res_cov.wrote, res_cov)
TA_COVER = res_cov.line.split()[3]

res_row = call(run_ch, "add_terrain_area", {
    "kind": "path", "label": "Demo Fence", "z_order": 0,
    "stroke": {"points": [[0, 0], [10, 0]], "width_m": 2,
               "along": [{"model": LAMP_URL, "spacing_m": 2}]},
})
check("(g1) stroke with along added", res_row.ok and res_row.wrote, res_row)
TA_ROW = res_row.line.split()[3]
want_occ_fwd = (
    f'along rows: 55% of the line lies under later-painted area(s) '
    f'{TA_COVER} "Demo Cover" (z_order 1) and is not drawn — '
    f"raise this area's z_order or reshape"
)
check("(g1) forward occlusion warning exact (6/11 = 55%)",
      want_occ_fwd in res_row.line, (res_row.line, want_occ_fwd))

# Raising TA_ROW's z_order to 2 puts it above TA_COVER -> no warning
res_raise = call(run_ch, "update_terrain_area", {"id": TA_ROW, "z_order": 2})
check("(g1) raising z_order clears occlusion warning",
      res_raise.ok and "along rows:" not in res_raise.line
      and "covers " not in res_raise.line,
      res_raise.line)

# Reverse warning: adding z_order 3 polygon over x in [5, 10] warns that it covers 55% of TA_ROW
res_top = call(run_ch, "add_terrain_area", {
    "kind": "grass", "label": "Demo Plaza", "z_order": 3,
    "polygon": [[5, -5], [10, -5], [10, 5], [5, 5]],
})
want_occ_rev = f'covers 55% of the along rows of {TA_ROW} "Demo Fence" — those parts are not drawn'
check("(g1) reverse occlusion warning exact (6/11 = 55%)",
      res_top.ok and want_occ_rev in res_top.line, (res_top.line, want_occ_rev))

# g2: 9 m line (1, 20) -> (10, 20) -> 10 samples at x=1..10; polygon x in [6, 10] covers 5/10 = 50%
res_cov2 = call(run_ch, "add_terrain_area", {
    "kind": "grass", "label": "Demo Half Cover", "z_order": 1,
    "polygon": [[6, 15], [10, 15], [10, 25], [6, 25]],
})
res_row2 = call(run_ch, "add_terrain_area", {
    "kind": "path", "label": "Demo Half Row", "z_order": 0,
    "stroke": {"points": [[1, 20], [10, 20]], "width_m": 2,
               "along": [{"model": LAMP_URL, "spacing_m": 2}]},
})
check("(g2) 10-sample line with 5 covered gives exact 50%",
      res_row2.ok and "along rows: 50% of the line lies under later-painted area(s)" in res_row2.line,
      res_row2.line)
wr.set_status(run_ch, "accepted")

print()
if failures:
    print(f"FAILED: {len(failures)} check(s)")
    for f in failures:
        print("  - " + f)
    sys.exit(1)
print("all checks passed")
