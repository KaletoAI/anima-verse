#!/usr/bin/env python3
"""Smoke: open ground (Paket 6 stage 1) — squares and streets people cross.

Usage:
    ./.venv/bin/python scripts/smoke_open_ground.py

A temp world, no server, no LLM. Every expected number by hand:

SQUARE: outline 20 x 20 m around (0, 0), i.e. corners at +-10.
  Route (-20.5, 0.5) -> (20.5, 0.5):
    crossable: the straight line, 41.0 m.
    a wall:    round a corner, at least hypot(10.5, 9.5) + 20 + hypot(10.5, 9.5)
               = 14.160 * 2 + 20 = 48.3 m.
  check_enclosure from (0, 0), box +-30 at 0.25 m:
    a wall:    cells keep 0.3 m from the outline: |c| <= 9.7, centres
               -9.625 ... 9.625 = 78 per axis -> 78^2 / 16 = 380.25 m2, sealed by
               this one place; the result names its id.
    crossable: the box border is reached -> not sealed.
Gate: boundary_openings on edge 0 -> fenced: the detour is back.
  Another boundary (24 x 20 m) sent by update_location is refused while the gate stands: "edge 0" would name a side of
  another ring. The stored ring sent again is no other boundary. With the gates cleared (set_room_layout) it goes.
area_model alone (a world of before): routes keep the detour (F2, "existing worlds").
Impassable ground under the square: the cell (0, 0) is not blocked for the crossing route (the place wins).
"""
from __future__ import annotations

import atexit
import math
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
TMP = Path(tempfile.mkdtemp(prefix="smoke_open_ground_"))
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
os.environ["ANIMATION_CLIPS_DIR"] = str(TMP / "clips")

from app.core import paths  # noqa: E402

paths.init(TMP / "world")

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import enclosure, nav_grid, scene_recipe  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402
from app.core.world_geometry import is_area_location, is_open_ground  # noqa: E402
from app.core.map3d_sanitize import _sanitize_map3d  # noqa: E402
from app.models.world import get_location_by_id, list_locations, upsert_location  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


RING = [[-10, -10], [10, -10], [10, 10], [-10, 10]]
BOX = {"min_x": -30, "min_z": -30, "max_x": 30, "max_z": 30}


def length():
    pts = nav_grid.route((-20.5, 0.5), (20.5, 0.5), nav_grid.build_nav_context())
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:])) if pts else None


def crossed():
    n = length()
    return n is not None and abs(n - 41.0) < 0.01


def detour():
    n = length()
    return n is not None and n > 48.3


print("(1) sanitizer")
check("open_ground brings the area pair", {k: _sanitize_map3d({"open_ground": True, "boundary": RING}).get(k)
      for k in ("open_ground", "area_model", "area_detail")}
      == {"open_ground": True, "area_model": True, "area_detail": True})
out = _sanitize_map3d({"open_ground": True, "area_model": True, "boundary": RING})
check("a chosen area model keeps its display", "area_detail" not in out, out)
out = _sanitize_map3d({"area_model": True, "boundary": RING})
check("area_model alone stays alone", "open_ground" not in out and "area_detail" not in out, out)

print("(2) tools: the default of an outdoor place")
RUN = wr.create_run("og", "m", "p", "u", 60, 300000, media_enabled=False)


def call(tool, args, turn=1):
    return wt.run_tool(wt.ToolCtx(run_id=RUN, turn=turn), tool, args)


def by_name(name):
    return next((l for l in list_locations() if l.get("name") == name), None) or {}


res = call("create_location", {"data": {"name": "Demo Square", "indoor": "outdoor",
                                          "rooms": [{"name": "Square", "indoor": "outdoor"}]},
                               "x": 0, "z": 0, "boundary": RING})
SQ = str(by_name("Demo Square").get("id") or "")
check("created as open ground", res.ok and "· open ground" in res.line and "is a wall" not in res.line, res.line)
check("stored", is_open_ground(get_location_by_id(SQ)) and is_area_location(get_location_by_id(SQ)))
check("get_location", "· open ground" in call("get_location", {"id": SQ}).line)
check("get_location field", "open_ground" in call("get_location", {"id": SQ, "fields": ["open_ground"]}).line)
check("map_region", "· open ground" in call("map_region", BOX).line, call("map_region", BOX).line)
check("route crosses", crossed(), length())
res = call("check_enclosure", {"from": [0, 0], "bounds": BOX})
check("not sealed", res.line.startswith("sealed: no"), res.line)

print("(3) opt out and back")
open_scene = scene_recipe.compose_scene(get_location_by_id(SQ))
res = call("update_location", {"id": SQ, "patch": {"open_ground": False}})
check("cleared", res.ok and not is_area_location(get_location_by_id(SQ)), res.line)
closed_scene = scene_recipe.compose_scene(get_location_by_id(SQ))
skip = {"area_detail", "signature"}
check("the scene differs in area_detail only",
      {k: v for k, v in open_scene.items() if k not in skip}
      == {k: v for k, v in closed_scene.items() if k not in skip},
      [k for k in set(open_scene) | set(closed_scene) if open_scene.get(k) != closed_scene.get(k)])
check("route goes round", detour(), length())
res = call("check_enclosure", {"from": [0, 0], "bounds": BOX})
check("sealed, 380.25 m2, by this place", res.line.startswith("sealed: yes — 380.25 m²") and f"({SQ})" in res.line,
      res.line)
res = call("update_location", {"id": SQ, "patch": {"open_ground": True}}, turn=2)
check("set again", res.ok and crossed(), (res.line, length()))
u = wu.undo(RUN, 2)
check("undo of turn 2 -> a wall again", u["complete"] and detour(), (u, length()))
call("update_location", {"id": SQ, "patch": {"open_ground": True}}, turn=3)

print("(4) a fence wins")
loc = get_location_by_id(SQ)
loc["map3d"] = {**loc["map3d"], "boundary_openings": [{"edge": 0, "at": 0.5, "width_m": 3}]}
upsert_location(loc, sync_world=False)
check("fenced is not open", not is_open_ground(get_location_by_id(SQ)))
check("fenced route goes round", detour(), length())
check("get_location names the fence", "open ground (fenced)" in call("get_location", {"id": SQ}).line)
WIDER = [[-12, -10], [12, -10], [12, 10], [-12, 10]]
res = call("update_location", {"id": SQ, "patch": {"map3d": {"boundary": WIDER}}}, turn=3)
m3 = get_location_by_id(SQ)["map3d"]
check("another boundary under gates: refused with the way out, nothing stored",
      not res.ok and "set_room_layout" in res.line and m3["boundary"] == RING and len(m3["boundary_openings"]) == 1,
      (res.line, m3))
res = call("update_location", {"id": SQ, "patch": {"map3d": {"boundary": RING, "floors": 1}}}, turn=3)
check("the same boundary beside another field: stored", res.ok, res.line)
rooms = [{"id": r["id"]} for r in get_location_by_id(SQ)["rooms"] if r.get("name") == "Square"]
rooms[0].update({"x": -5, "y": -5, "w": 10, "d": 10, "open": True})
res = call("set_room_layout", {"location_id": SQ, "layout": {"rooms": rooms, "boundary_openings": []}}, turn=3)
check("the way out: the gates are cleared", res.ok and not get_location_by_id(SQ)["map3d"].get("boundary_openings"),
      res.line)
res = call("update_location", {"id": SQ, "patch": {"map3d": {"boundary": WIDER}}}, turn=3)
check("then the boundary is stored", res.ok and get_location_by_id(SQ)["map3d"]["boundary"] == WIDER, res.line)
res = call("update_location", {"id": SQ, "patch": {"map3d": {"boundary": RING}}}, turn=3)
check("and back", res.ok and get_location_by_id(SQ)["map3d"]["boundary"] == RING, res.line)

print("(5) existing worlds: area_model alone keeps its routes")
loc = get_location_by_id(SQ)
loc["map3d"].pop("open_ground")
upsert_location(loc, sync_world=False)
check("area_model alone goes round", detour(), length())
res = call("update_location", {"id": SQ, "patch": {"open_ground": False}}, turn=3)
check("open_ground false leaves an editor's area model", is_area_location(get_location_by_id(SQ)), res.line)
call("update_location", {"id": SQ, "patch": {"open_ground": True}}, turn=3)

print("(6) impassable ground under the square")
from app.core.terrain_types import effective_catalog  # noqa: E402
kind = next(k for k, v in effective_catalog().items()
            if not v.get("passable", True) and not (v.get("meta") or {}).get("overlay"))
res = call("add_terrain_area", {"kind": kind, "polygon": [[-6, -6], [6, -6], [6, 6], [-6, 6]]}, turn=3)
search = nav_grid._Search(nav_grid.build_nav_context(), (-20.5, 0.5), (20.5, 0.5))
check(f"{kind} inside the square does not block", res.ok and not search.blocked((0, 0)), res.line)

print("(7) the other defaults and refusals")
res = call("create_location", {"data": {"name": "Demo Arcade", "indoor": "outdoor", "rooms": [
    {"name": "Yard", "indoor": "outdoor"}, {"name": "Shed", "indoor": "indoor"}]},
    "x": 60, "z": 0, "boundary": RING}, turn=3)
check("an indoor room: warned, not open", res.ok and "outline is a wall" in res.line
      and not is_open_ground(by_name("Demo Arcade")), res.line)
res = call("create_location", {"data": {"name": "Demo Yard", "indoor": "outdoor", "open_ground": False},
                               "x": 90, "z": 0, "boundary": RING}, turn=3)
check("asked for a wall: warned", res.ok and "outline is a wall" in res.line, res.line)
res = call("create_location", {"data": {"name": "Demo House", "indoor": "indoor"},
                               "x": 120, "z": 0, "boundary": RING}, turn=3)
check("a building: nothing said", res.ok and "· open ground" not in res.line and "is a wall" not in res.line, res.line)
res = call("update_location", {"id": SQ, "patch": {"open_ground": "yes"}}, turn=3)
check("a string is refused", not res.ok, res.line)
res = call("update_location", {"id": SQ, "patch": {"map3d": {"open_ground": False}}}, turn=3)
check("inside map3d: refused with the pointer", not res.ok and "beside map3d" in res.line, res.line)

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all ok'}")
sys.exit(1 if failures else 0)
