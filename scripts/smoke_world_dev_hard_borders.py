#!/usr/bin/env python3
"""Smoke: World Dev free mode — hard borders (Harte Grenzen B5b).

A temp world (paths.init BEFORE any world-DB import), an EMPTY
ANIMATION_CLIPS_DIR; no server, no LLM. Every step goes through
world_dev.registry.run_tool exactly as the agent loop calls it.

Usage:
    ./.venv/bin/python -m scripts.smoke_world_dev_hard_borders

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------

Fixtures (core writers, before the runs): props CONTAINER (width 6.0,
depth 2.4, height 2.6) and FENCE (width 2.0, depth 0.2, height 2.0) through
props.create_prop (no mesh: the footprint is width × depth, walk_blockers B1);
character "Demo Outside" at (50, 50); place "loc_hb_post" with its pin at
(60, 60) and no outline. The shipped catalog has "barrier" (overlay,
passable false, no applies_inside_places) and "grass" (ground).

Part A — single cases (run A; undone at the end so part B starts empty)
  (e) first, in the empty world: check_enclosure{from [15,15]} -> no wall at
      all, the flood reaches the default box border -> "sealed: no".
      from [15] -> refused (a point is two numbers); bounds with three keys
      -> refused ("needs all of"); bounds 5000 × 5000 at 0.25 m = 20000² =
      4·10^8 cells -> refused by enclosure.check (more than max_cells).
  (a) add_terrain_type{kind "tape", name "Tape", color "#ffcc00", passable
      false, overlay true} -> ok; world_overview's kind list holds
      'tape "Tape" (impassable, overlay)' (_kind_text: impassable, then
      overlay). overlay true + surface "sand" -> refused (an overlay carries no
      surface, terrain_types.sanitize_type); applies_inside_places true without
      overlay -> refused.
  (b) barrier stroke [[0,50],[10,50]] width 0.2 -> refused "at least 0.3 m";
      width 0.3 -> ok, the line holds " · barrier" (barrier has no
      applies_inside_places, so no " inside places"); map_region{0,49,10,51}
      shows "· barrier"; get_area -> "barrier: applies_inside_places=false
      (kind default)". update_terrain_area{applies_inside_places true} ->
      "true (area)", the result line " · barrier inside places"; with null ->
      "false (kind default)" again. add_terrain_area{kind "grass", polygon,
      applies_inside_places true} -> refused naming the overlay kinds.
      A barrier polygon (58,58)-(62,62) over the pin of loc_hb_post -> the
      walk reading of the pin is barrier: 'place loc_hb_post "Demo Post" now
      stands on barrier' (_pin_grounds uses terrain_query.walk_entry_at).
      A world prop at (60, 61) inside that polygon -> "it stands on barrier,
      which nobody can walk on" (_world_prop_warnings, the walk reading).
      map_layout_apply.impassable_warning on the same pin -> code
      "on_impassable" (it read kind_at, the GROUND under an overlay, before).
  (c) path stroke [[0,70],[30,70]] width 2.4 with along [{model CONTAINER,
      spacing_m 6, blocks false}] -> ok, the stored row has no "blocks" (false
      is absence). update_terrain_area{stroke … along [{… blocks true}]} ->
      stored blocks True; get_area's along line holds "blocks=true";
      map_region shows "· blocks 1"; the result line names "1 blocking row
      (5 stations)" (stations at s = 3, 9, 15, 21, 27 on a 30 m line —
      start_m defaults to half the spacing). blocks true + reshuffle_min 60
      -> refused (terrain.sanitize_area).
  (d) set_walk_bounds: 2 points -> refused (_points: at least 3); the loop
      [[0,0],[10,10],[10,0],[0,10]] crosses itself -> refused; a point with 3
      decimals -> refused "would be stored as" (sanitize rounds to 2). The
      square [[0,0],[30,0],[30,30],[0,30]] -> "walk bounds: 4 points, x 0…30,
      z 0…30"; the warning counts what lies outside (the areas of (b)/(c) and
      the post at (60, 60)) and 'character "Demo Outside" stands outside the
      walk bounds'. world_overview -> "walk bounds: 4 points, x 0…30, z 0…30".
      The same square again -> "nothing to change"; null -> "walk bounds
      removed"; world_overview -> "walk bounds: none — …".
  undo(run A) -> complete; snapshot empty, no world terrain kind "tape".

Part C — review follow-ups (run C, two turns; undone at the end)
  (f) the edge drawn along the base ground: grass area [[0,0],[30,0],[30,30],
      [0,30]] and a FENCE at (30, 30), then set_walk_bounds with the same
      square. Every grass corner and the fence lie ON the edge, which counts as
      inside; only the post pin (60, 60) lies outside -> "warning: 1 place /
      area / prop lies outside". The same square with its first point repeated
      at the end -> refused "leave out the closing point".
  (g) a barrier polygon (40,40)-(44,44) with applies_inside_places true;
      update_terrain_area{kind "grass"} -> refused (the stored key belongs to
      an overlay); with applies_inside_places null -> ok and the key is gone.
  (h) a barrier polygon (48,48)-(52,52) around "Demo Outside" (50, 50) ->
      'character "Demo Outside" stands in it'; update_terrain_area{label "x"}
      -> no such line again (nothing a blocker depends on changed).
  (i) add_terrain_type{kind "slowzone", overlay, passable true}; an area of it
      with applies_inside_places true -> get_area "overlay:
      applies_inside_places=true (area)".
  (j) a barrier polygon (58,58)-(62,62) over the post pin -> map_region's
      place line reads "on grass (walk: barrier)" (default ground grass).
  (k) turn 2: update_terrain_area{applies_inside_places true} on the barrier
      of (h) and update_world_prop{patch {blocks false}} on the fence of (f);
      undo(C, turn 2) -> the area has no applies_inside_places, the fence's
      blocks is None again.
  undo(C) -> complete; no area, world prop, edge or kind "slowzone" left.

Part B — the 30 × 30 m test yard, tools only (run R, one turn)
  Yard = square (0,0)-(30,30).
  1. set_build_bounds{-20, -20, 50, 50}.
  2. South: path stroke [[0,-1.2],[30,-1.2]] width 2.4, along [{CONTAINER,
     spacing_m 6, yaw_deg 90, blocks true}] -> stations s = 3, 9, 15, 21, 27;
     yaw_deg 90 turns the container's 6 m width along the line: five boxes
     x ±3 around the station, z -2.4 … 0 -> a closed wall x 0 … 30, inner
     edge z = 0. Checked on the snapshot: half_w/half_d and yaw give an
     axis-aligned half extent of 3 along x and 1.2 along z.
  3. East: 15 × place_world_prop{FENCE, x 30.1, z 1, 3, …, 29, yaw 90,
     blocks true} -> wall x 30.0 … 30.2, z 0 … 30.
  4. North: barrier strokes width 0.3 [[0,30.15],[14.5,30.15]] and
     [[15.5,30.15],[31,30.15]] -> band z 30.0 … 30.3, hole x 14.5 … 15.5.
  5. West: set_walk_bounds [[0,-3],[40,-3],[40,40],[0,40]] -> closes x = 0.
  Expected:
  - snapshot: 5 + 15 = 20 boxes, 2 barriers, 4 edge points.
  - check_enclosure{from [15,15]} -> "sealed: yes" with MORE than the
    yard's 870.25 m² (below): the walk bounds close every side of the world,
    so the 1 m hole only leads into the ground between the walls and the
    edge — sealed by the edge, not by the yard's own walls. (The brief
    expected a leak here; a polygon edge cannot close the west side alone.)
  - check_enclosure{from [15,15], bounds {-1,-4,41,32}} -> the box border
    z = 32 lies north of the band (30.0 … 30.3), so the hole reaches it:
    "sealed: no", exactly one leak line, x in 15 ± 0.25, z in 30.15 ± 0.75,
    width in 1.0 ± 0.25.
  - closing stroke [[14,30.15],[16,30.15]] width 0.3 ->
    check_enclosure{from [15,15]} -> "sealed: yes — 870.25 m²", closed by
    prop, barrier and bounds. Search box = the edge's box ± 1 m =
    (-1,-4)-(41,41), cells of 0.25 m from (-1,-4): centres -0.875 + 0.25 k.
    Free centres keep more than 0.3 m from the inner edges 0 and 30:
    0.375 … 29.625 -> 118 per axis -> 118² · 0.0625 = 870.25.
  - check_enclosure{from [15,15], walk_bounds false, bounds -10…40} ->
    "sealed: no" (the west side hangs on the edge alone).
  - every write row of run R has a target and an inverse (targets terrain,
    world_prop, walk_bounds).
  - undo(R) -> complete; no area / world prop of the run, get_walk_bounds()
    None, snapshot {"boxes": [], "barriers": [], "walk_bounds": None},
    terrain_sig() equal to before the run.
"""
from __future__ import annotations

import atexit
import math
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_hb_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_hb_"))
paths.init(STORAGE)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import props  # noqa: E402
from app.core import terrain_types as tt  # noqa: E402
from app.core import walk_blockers  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402
from app.core.map_layout_apply import impassable_warning  # noqa: E402
from app.models import character as ch  # noqa: E402
from app.models import terrain  # noqa: E402
from app.models import world_props as wp  # noqa: E402
from app.models.world import upsert_location  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


CONTAINER = props.create_prop(name="Demo Container", category="outdoor", width_m=6.0,
                              depth_m=2.4, height_m=2.6, tags=["box"], mount="floor")["id"]
FENCE = props.create_prop(name="Demo Fence", category="outdoor", width_m=2.0, depth_m=0.2,
                          height_m=2.0, tags=["fence"], mount="floor")["id"]
CM = f"/assets/props/{CONTAINER}/model"
check("fixture: character",
      ch.save_character_profile("Demo Outside", {"template": "human-roleplay"},
                                create_new=True))
ch._write_character_pos("Demo Outside", 50.0, 50.0)
upsert_location({"id": "loc_hb_post", "name": "Demo Post", "pos_x": 60.0, "pos_z": 60.0,
                 "yaw_deg": 0.0}, sync_world=False)


def call(rid, turn, tool, args):
    return wt.run_tool(wt.ToolCtx(run_id=rid, turn=turn), tool, args)


def new_area(fn):
    known = {a["id"] for a in terrain.list_areas()}
    res = fn()
    added = [a["id"] for a in terrain.list_areas() if a["id"] not in known]
    return res, (added[0] if added else "")


runA = wr.create_run("hbA", "m", "p", "u", 60, 300000)

print("(e) check_enclosure in the empty world")
res = call(runA, 1, "check_enclosure", {"from": [15, 15]})
check("(e) open", res.ok and res.line.startswith("sealed: no"), res.line)
res = call(runA, 1, "check_enclosure", {"from": [15]})
check("(e) from [15] refused", not res.ok, res.line)
res = call(runA, 1, "check_enclosure", {"from": [15, 15],
                                         "bounds": {"min_x": 0, "min_z": 0, "max_x": 30}})
check("(e) three bounds keys refused", not res.ok and "needs all of" in res.line, res.line)
res = call(runA, 1, "check_enclosure", {"from": [15, 15], "bounds": {
    "min_x": -2500, "min_z": -2500, "max_x": 2500, "max_z": 2500}})
check("(e) 5000 m box refused", not res.ok, res.line)

print("(a) add_terrain_type overlay")
res = call(runA, 1, "add_terrain_type", {"kind": "tape", "name": "Tape", "color": "#ffcc00",
                                          "passable": False, "overlay": True})
check("(a) ok", res.ok, res.line)
res = call(runA, 1, "world_overview", {})
check("(a) overview names the overlay", 'tape "Tape" (impassable, overlay)' in res.line,
      res.line)
res = call(runA, 1, "add_terrain_type", {"kind": "tape2", "name": "Tape 2", "color": "#ffcc00",
                                          "overlay": True, "surface": "sand"})
check("(a) overlay + surface refused", not res.ok, res.line)
res = call(runA, 1, "add_terrain_type", {"kind": "tape3", "name": "Tape 3", "color": "#ffcc00",
                                          "applies_inside_places": True})
check("(a) applies_inside_places without overlay refused", not res.ok, res.line)

print("(b) barrier areas")
res = call(runA, 1, "add_terrain_area", {"kind": "barrier", "stroke": {
    "points": [[0, 50], [10, 50]], "width_m": 0.2}})
check("(b) 0.2 m refused", not res.ok and "at least 0.3 m" in res.line, res.line)
res, B1 = new_area(lambda: call(runA, 1, "add_terrain_area", {"kind": "barrier", "stroke": {
    "points": [[0, 50], [10, 50]], "width_m": 0.3}}))
check("(b) 0.3 m ok", res.ok and bool(B1) and " · barrier" in res.line
      and "inside places" not in res.line, res.line)
res = call(runA, 1, "map_region", {"min_x": 0, "min_z": 49, "max_x": 10, "max_z": 51})
check("(b) map_region barrier", any(l.startswith(f"terrain {B1} ") and "· barrier" in l
                                     for l in res.line.splitlines()), res.line)
res = call(runA, 1, "get_area", {"id": B1})
check("(b) get_area kind default",
      "barrier: applies_inside_places=false (kind default)" in res.line, res.line)
res = call(runA, 1, "update_terrain_area", {"id": B1, "applies_inside_places": True})
check("(b) update true", res.ok and " · barrier inside places" in res.line, res.line)
res = call(runA, 1, "get_area", {"id": B1})
check("(b) get_area area true", "barrier: applies_inside_places=true (area)" in res.line,
      res.line)
res = call(runA, 1, "update_terrain_area", {"id": B1, "applies_inside_places": None})
check("(b) update null", res.ok, res.line)
res = call(runA, 1, "get_area", {"id": B1})
check("(b) back to the kind default",
      "barrier: applies_inside_places=false (kind default)" in res.line, res.line)
res = call(runA, 1, "add_terrain_area", {"kind": "grass", "polygon": [[0, 0], [5, 0], [5, 5]],
                                          "applies_inside_places": True})
check("(b) grass + applies refused", not res.ok and "barrier" in res.line, res.line)
res = call(runA, 1, "add_terrain_area", {"kind": "barrier",
                                          "polygon": [[58, 58], [62, 58], [62, 62], [58, 62]]})
check("(b) barrier over the post: pin warning",
      res.ok and 'place loc_hb_post "Demo Post" now stands on barrier' in res.line, res.line)
res = call(runA, 1, "place_world_prop", {"prop_id": FENCE, "x": 60, "z": 61})
check("(b) prop on the barrier: walk warning",
      res.ok and "it stands on barrier, which nobody can walk on" in res.line, res.line)
cat = tt.effective_catalog()
warn = impassable_warning({"name": "Demo Post", "pos_x": 60.0, "pos_z": 60.0}, "loc_hb_post",
                          catalog=cat, areas=terrain.list_areas(), default_kind="grass")
check("(b) impassable_warning reads the walk kind",
      (warn or {}).get("code") == "on_impassable", warn)

print("(c) along rows that block")
along = {"model": CM, "spacing_m": 6, "blocks": False}
res, C1 = new_area(lambda: call(runA, 1, "add_terrain_area", {"kind": "path", "stroke": {
    "points": [[0, 70], [30, 70]], "width_m": 2.4, "along": [along]}}))
row0 = (terrain.get_area(C1) or {}).get("meta", {}).get("stroke", {}).get("along", [{}])[0]
check("(c) blocks false is stored as absence", res.ok and "blocks" not in row0, (res.line, row0))
res = call(runA, 1, "update_terrain_area", {"id": C1, "stroke": {
    "points": [[0, 70], [30, 70]], "width_m": 2.4,
    "along": [{"model": CM, "spacing_m": 6, "blocks": True}]}})
row1 = (terrain.get_area(C1) or {}).get("meta", {}).get("stroke", {}).get("along", [{}])[0]
check("(c) blocks true stored", res.ok and row1.get("blocks") is True, (res.line, row1))
check("(c) result line", "1 blocking row (5 stations)" in res.line, res.line)
res = call(runA, 1, "get_area", {"id": C1})
check("(c) get_area blocks=true", "blocks=true" in res.line, res.line)
res = call(runA, 1, "map_region", {"min_x": 0, "min_z": 69, "max_x": 30, "max_z": 71})
check("(c) map_region blocks 1", any(l.startswith(f"terrain {C1} ") and "· blocks 1" in l
                                     for l in res.line.splitlines()), res.line)
res = call(runA, 1, "update_terrain_area", {"id": C1, "stroke": {
    "points": [[0, 70], [30, 70]], "width_m": 2.4,
    "along": [{"model": CM, "spacing_m": 6, "blocks": True, "reshuffle_min": 60}]}})
check("(c) blocks + reshuffle refused", not res.ok and "reshuffle" in res.line, res.line)

print("(d) set_walk_bounds")
for poly, want in (([[0, 0], [10, 0]], "at least 3"),
                   ([[0, 0], [10, 10], [10, 0], [0, 10]], "self-intersect"),
                   ([[0, 0], [30.123, 0], [30, 30]], "would be stored as")):
    res = call(runA, 1, "set_walk_bounds", {"polygon": poly})
    check(f"(d) {poly} refused ({want})", not res.ok and want in res.line, res.line)
SQ30 = [[0, 0], [30, 0], [30, 30], [0, 30]]
res = call(runA, 1, "set_walk_bounds", {"polygon": SQ30})
check("(d) square ok", res.ok and res.line.startswith("walk bounds: 4 points, x 0…30, z 0…30"),
      res.line)
check("(d) counts what lies outside", "lie outside" in res.line, res.line)
check("(d) character outside",
      'character "Demo Outside" stands outside the walk bounds' in res.line, res.line)
res = call(runA, 1, "world_overview", {})
check("(d) overview head", "walk bounds: 4 points, x 0…30, z 0…30" in res.line, res.line)
res = call(runA, 1, "set_walk_bounds", {"polygon": SQ30})
check("(d) same again", res.ok and res.line == "nothing to change", res.line)
res = call(runA, 1, "set_walk_bounds", {"polygon": None})
check("(d) removed", res.ok and res.line == "walk bounds removed", res.line)
res = call(runA, 1, "world_overview", {})
check("(d) overview none", "walk bounds: none — set_walk_bounds{polygon}" in res.line, res.line)

u = wu.undo(runA)
check("(A) undo complete", u["complete"], u)
check("(A) snapshot empty", walk_blockers.snapshot() == {"boxes": [], "barriers": [],
                                                          "walk_bounds": None},
      walk_blockers.snapshot())
check("(A) tape gone", "tape" not in tt.effective_catalog(), sorted(tt.effective_catalog()))
wr.set_status(runA, "accepted")

print("(C) review follow-ups")
C = wr.create_run("hbC", "m", "p", "u", 60, 300000)
res, G1 = new_area(lambda: call(C, 1, "add_terrain_area", {"kind": "grass", "polygon": SQ30}))
check("(f) base ground", res.ok and bool(G1), res.line)
known_wp = {p["id"] for p in wp.list_world_props()}
res = call(C, 1, "place_world_prop", {"prop_id": FENCE, "x": 30, "z": 30})
F1 = next((p["id"] for p in wp.list_world_props() if p["id"] not in known_wp), "")
check("(f) fence on the corner", res.ok and bool(F1), res.line)
res = call(C, 1, "set_walk_bounds", {"polygon": SQ30 + [[0, 0]]})
check("(f) closing point refused", not res.ok and "leave out the closing point" in res.line,
      res.line)
res = call(C, 1, "set_walk_bounds", {"polygon": SQ30})
check("(f) only the post lies outside",
      res.ok and "warning: 1 place / area / prop lies outside" in res.line, res.line)
res, G2 = new_area(lambda: call(C, 1, "add_terrain_area", {
    "kind": "barrier", "polygon": [[40, 40], [44, 40], [44, 44], [40, 44]],
    "applies_inside_places": True}))
check("(g) barrier with inside places", res.ok and bool(G2), res.line)
res = call(C, 1, "update_terrain_area", {"id": G2, "kind": "grass"})
check("(g) kind change with the key refused", not res.ok, res.line)
res = call(C, 1, "update_terrain_area", {"id": G2, "kind": "grass",
                                          "applies_inside_places": None})
meta_g2 = (terrain.get_area(G2) or {}).get("meta") or {}
check("(g) with null ok, key gone", res.ok and "applies_inside_places" not in meta_g2,
      (res.line, meta_g2))
res, H1 = new_area(lambda: call(C, 1, "add_terrain_area", {
    "kind": "barrier", "polygon": [[48, 48], [52, 48], [52, 52], [48, 52]]}))
check("(h) figure warning on add",
      res.ok and 'character "Demo Outside" stands in it' in res.line, res.line)
res = call(C, 1, "update_terrain_area", {"id": H1, "label": "x"})
check("(h) a label update does not repeat it",
      res.ok and "stands in it" not in res.line, res.line)
res = call(C, 1, "add_terrain_type", {"kind": "slowzone", "name": "Slow zone",
                                       "color": "#00ccff", "overlay": True})
check("(i) passable overlay kind", res.ok, res.line)
res, S1 = new_area(lambda: call(C, 1, "add_terrain_area", {
    "kind": "slowzone", "polygon": [[0, 80], [5, 80], [5, 85]],
    "applies_inside_places": True}))
res = call(C, 1, "get_area", {"id": S1})
check("(i) get_area overlay line", "overlay: applies_inside_places=true (area)" in res.line,
      res.line)
res, J1 = new_area(lambda: call(C, 1, "add_terrain_area", {
    "kind": "barrier", "polygon": [[58, 58], [62, 58], [62, 62], [58, 62]]}))
res = call(C, 1, "map_region", {"min_x": 55, "min_z": 55, "max_x": 65, "max_z": 65})
check("(j) place line names the walk kind",
      any(l.startswith("place loc_hb_post") and "on grass (walk: barrier)" in l
          for l in res.line.splitlines()), res.line)
res = call(C, 2, "update_terrain_area", {"id": H1, "applies_inside_places": True})
check("(k) turn 2 inside places", res.ok, res.line)
res = call(C, 2, "update_world_prop", {"id": F1, "patch": {"blocks": False}})
check("(k) turn 2 blocks false", res.ok and next(
    (p for p in wp.list_world_props() if p["id"] == F1), {}).get("blocks") is False, res.line)
u = wu.undo(C, turn=2)
check("(k) undo turn 2 complete", u["complete"], u)
meta_h1 = (terrain.get_area(H1) or {}).get("meta") or {}
check("(k) inside places gone again", "applies_inside_places" not in meta_h1, meta_h1)
check("(k) fence blocks None again", next(
    (p for p in wp.list_world_props() if p["id"] == F1), {"blocks": "?"}).get("blocks") is None,
      wp.list_world_props())
u = wu.undo(C)
check("(C) undo complete", u["complete"], u)
check("(C) nothing left", not terrain.list_areas() and not wp.list_world_props()
      and walk_blockers.get_walk_bounds() is None
      and "slowzone" not in tt.effective_catalog(),
      (terrain.list_areas(), wp.list_world_props(), walk_blockers.get_walk_bounds()))
wr.set_status(C, "accepted")

print("(B) the 30 × 30 m yard")
sig0 = terrain.terrain_sig()
R = wr.create_run("hbR", "m", "p", "u", 60, 300000)
res = call(R, 1, "set_build_bounds", {"min_x": -20, "min_z": -20, "max_x": 50, "max_z": 50})
check("(B1) build bounds", res.ok, res.line)
res, SOUTH = new_area(lambda: call(R, 1, "add_terrain_area", {"kind": "path", "stroke": {
    "points": [[0, -1.2], [30, -1.2]], "width_m": 2.4,
    "along": [{"model": CM, "spacing_m": 6, "yaw_deg": 90, "blocks": True}]}}))
check("(B2) container row", res.ok and "1 blocking row (5 stations)" in res.line, res.line)
sbox = sorted((b for b in walk_blockers.snapshot()["boxes"]
               if str(b["id"]).startswith(f"{SOUTH}:")), key=lambda b: b["x"])


def axis_half(b):
    a = math.radians(float(b.get("yaw_deg") or 0.0))
    hw, hd = float(b["half_w"]), float(b["half_d"])
    return (round(abs(hw * math.cos(a)) + abs(hd * math.sin(a)), 6),
            round(abs(hw * math.sin(a)) + abs(hd * math.cos(a)), 6))


print("    container boxes:", [(round(b["x"], 3), round(b["z"], 3), b["half_w"], b["half_d"],
                                b.get("yaw_deg")) for b in sbox])
check("(B2) five stations at x 3, 9, 15, 21, 27, z -1.2",
      [round(b["x"], 6) for b in sbox] == [3, 9, 15, 21, 27]
      and all(abs(b["z"] + 1.2) < 1e-6 for b in sbox), sbox)
check("(B2) the 6 m width lies along x", all(axis_half(b) == (3.0, 1.2) for b in sbox),
      [axis_half(b) for b in sbox])
for z in range(1, 30, 2):
    res = call(R, 1, "place_world_prop", {"prop_id": FENCE, "x": 30.1, "z": z, "yaw": 90,
                                          "blocks": True})
    if not res.ok:
        check(f"(B3) fence z {z}", False, res.line)
res, N1 = new_area(lambda: call(R, 1, "add_terrain_area", {"kind": "barrier", "stroke": {
    "points": [[0, 30.15], [14.5, 30.15]], "width_m": 0.3}}))
check("(B4) north west part", res.ok, res.line)
res, N2 = new_area(lambda: call(R, 1, "add_terrain_area", {"kind": "barrier", "stroke": {
    "points": [[15.5, 30.15], [31, 30.15]], "width_m": 0.3}}))
check("(B4) north east part", res.ok, res.line)
res = call(R, 1, "set_walk_bounds", {"polygon": [[0, -3], [40, -3], [40, 40], [0, 40]]})
check("(B5) walk bounds", res.ok and res.line.startswith("walk bounds: 4 points"), res.line)
snap = walk_blockers.snapshot()
check("(B) snapshot 20 boxes, 2 barriers, 4 edge points",
      len(snap["boxes"]) == 20 and len(snap["barriers"]) == 2
      and len(snap["walk_bounds"] or []) == 4,
      (len(snap["boxes"]), len(snap["barriers"]), snap["walk_bounds"]))
res = call(R, 1, "check_enclosure", {"from": [15, 15]})
print("    edge only:", res.line)
area_edge = (float(res.line.split("— ")[1].split(" m²")[0])
             if res.ok and res.line.startswith("sealed: yes") else 0.0)
check("(B) the edge seals more than the yard", area_edge > 870.25, res.line)
check("(B) edge only: sealed, the edge among the closers",
      res.ok and res.line.startswith("sealed: yes") and "bounds " in res.line, res.line)
t0 = time.monotonic()
res = call(R, 1, "check_enclosure", {"from": [15, 15], "bounds": {
    "min_x": -1, "min_z": -4, "max_x": 41, "max_z": 32}})
t_open = time.monotonic() - t0
print("    open:", res.line.replace("\n", " | "), f"({t_open * 1000:.0f} ms)")
leaks = [l for l in res.line.splitlines() if l.startswith("leak at ")]
ok_leak = False
if len(leaks) == 1:
    xy, w = leaks[0][len("leak at ("):].split(") width ")
    lx, lz = (float(v) for v in xy.split(","))
    lw = float(w.split()[0])
    ok_leak = abs(lx - 15) <= 0.25 and abs(lz - 30.15) <= 0.75 and abs(lw - 1.0) <= 0.25
check("(B) one 1 m leak in the north", res.ok and res.line.startswith("sealed: no")
      and ok_leak, res.line)
res = call(R, 1, "add_terrain_area", {"kind": "barrier", "stroke": {
    "points": [[14, 30.15], [16, 30.15]], "width_m": 0.3}})
check("(B) leak closed", res.ok, res.line)
t0 = time.monotonic()
res = call(R, 1, "check_enclosure", {"from": [15, 15]})
t_sealed = time.monotonic() - t0
print("    sealed:", res.line, f"({t_sealed * 1000:.0f} ms)")
check("(B) sealed 870.25 m²", res.ok and res.line.startswith("sealed: yes — 870.25 m²"),
      res.line)
check("(B) closed by prop, barrier, bounds",
      all(w in res.line for w in ("prop ", "barrier ", "bounds ")), res.line)
res = call(R, 1, "check_enclosure", {"from": [15, 15], "walk_bounds": False, "bounds": {
    "min_x": -10, "min_z": -10, "max_x": 40, "max_z": 40}})
check("(B) without the edge: open", res.ok and res.line.startswith("sealed: no"), res.line)
writes = wr.entries(R)
check("(B) every write row has a target and an inverse",
      writes and all(e.get("target_kind") and e.get("inverse") for e in writes),
      [(e.get("tool"), e.get("target_kind"), bool(e.get("inverse"))) for e in writes])
check("(B) targets terrain, world_prop, walk_bounds",
      {e.get("target_kind") for e in writes} == {"terrain", "world_prop", "walk_bounds"},
      {e.get("target_kind") for e in writes})
u = wu.undo(R)
check("(B) undo complete", u["complete"], u)
check("(B) nothing of the run left", not terrain.list_areas() and not wp.list_world_props(),
      (terrain.list_areas(), wp.list_world_props()))
check("(B) walk bounds gone", walk_blockers.get_walk_bounds() is None,
      walk_blockers.get_walk_bounds())
check("(B) snapshot empty", walk_blockers.snapshot() == {"boxes": [], "barriers": [],
                                                          "walk_bounds": None},
      walk_blockers.snapshot())
check("(B) terrain_sig as before", terrain.terrain_sig() == sig0, (terrain.terrain_sig(), sig0))
wr.set_status(R, "accepted")

print()
if failures:
    print(f"FAILED: {len(failures)}")
    for f in failures:
        print("  - " + f)
    sys.exit(1)
print("smoke_world_dev_hard_borders: OK")
