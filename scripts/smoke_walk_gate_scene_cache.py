#!/usr/bin/env python3
"""Smoke run: the walk gate reads its scene through the scene cache.

QQmodel_surface._scene_specsQQ (the server's stand-height reader, which fed
the walk gate of QQPOST /play/posQQ until plan E4) used to call QQscene_inputsQQ + QQcompose_sceneQQ itself every time its own
5-second TTL ran out — a full composition per walked location every 5 s,
although QQGET /play/locations/{id}/sceneQQ already holds exactly that
composition per location under an input fingerprint
(QQscene_recipe.scene_for_locationQQ). Now both read the same cached payload.

Runs against a THROWAWAY storage directory — never a real world, no server,
no LLM, no image call. QQlocation_model3d._demand_lowQQ is stubbed (it would
ask for a distance mesh); QQscene_recipe.compose_sceneQQ is wrapped by a
counter and is otherwise the real composer.

The seed (hand-built, every expectation below is derived from it):

    location "Yard"   pin (0, 0), plan_width_m 20, a drawn 20 m square
                      (corners ±10), one room "hut" with layout
                      x=-4 y=-4 w=8 d=8, level 0, model_offset_y 0.0
    room model        one stored file in the hut's gallery, sidecar
                      {tier full, width_m 4, walk_y 0.5} (the same helper as
                      scripts/smoke_prop_water.py: gallery.new_path +
                      write_sidecar + gallery.select)
    location "Bare"   pin (100, 0), no layout, no outline, no model

The declared walk height (scripts/smoke_scene_recipe.py [4i] derives the
chain): storey 0 is the terrain (floor 0.00), the diorama hangs at
bottom_y = floor 0.00 + DIORAMA_CLEARANCE 0.02 + model_offset_y, and
walk_y_world = bottom_y + walk_y:

    offset  0.00  -> bottom_y  0.02 -> walk_y_world  0.02 + 0.5 = 0.52
    offset -0.30  -> bottom_y -0.28 -> walk_y_world -0.28 + 0.5 = 0.22
    offset -0.10  -> only used to force a fresh compose in [S4]

Hand-derived expectations
-------------------------

[S1] QQ_scene_specs(yard)QQ -> compose counter 1; the hut declares
     walk_y_world 0.52. QQforget_surfaces("yard")QQ drops the gate's own
     5 s cache; the second call finds the SCENE cache warm (no input moved)
     -> counter stays 1. Before the change the gate composed on its own:
     counter 2 — that is the RED half.
[S2] QQscene_for_location(yard, id)QQ right after [S1] -> counter stays 1:
     the walk gate and the scene route share ONE composition.
     A caller may hand the reader the entry of QQlist_locations()QQ instead
     of the QQget_location_by_idQQ read (the way POST /play/pos fed it until
     plan E4; since then QQ`command grep -Rna stand_height_at app`QQ finds
     no caller outside model_surface itself — the walk report probes the
     bare world ground at the point, see scripts/smoke_play_pos.py [23]).
     That entry must hit the SAME cache slot:
     QQforget_surfaces(yard)QQ, QQ_scene_specs(entry)QQ and
     QQscene_for_location(entry, id)QQ -> counter still 1, and the payload is
     the very object the QQget_location_by_idQQ read got. The other order
     too: QQinvalidate_scene_cache()QQ, compose through the list entry
     (counter 2), then QQscene_for_location(yard(), id)QQ -> counter stays 2.
     Were the two dicts ever to fingerprint differently, route and walk gate
     would evict each other in the one slot per location and every call
     would compose again.
[S3] the hut's layout gets model_offset_y -0.30 via QQupsert_locationQQ,
     QQforget_surfacesQQ -> the next QQ_scene_specsQQ composes: counter 2,
     and the declaration names the hut with walk_y_world 0.22.
[S4] offset -0.10 (a fresh input), QQforget_surfacesQQ, QQcompose_sceneQQ
     raising -> QQ([], [])QQ, the composer asked once and exactly ONE
     QQlogger.exceptionQQ from model_surface; a second call within the 5 s
     TTL composes nothing and logs nothing more.
[S5] back to the [S3] layout (offset -0.30). [S4] cached no scene, so the
     scene cache still holds the [S3] payload under the [S3] fingerprint:
     QQscene_for_locationQQ composes nothing. Then QQ_scene_specsQQ and
     QQstand_height_at(yard, 0, 0)QQ — (0, 0) lies inside the hut's hull,
     the room has no lattice, so rung 1 answers: datum (flat, empty terrain)
     0 + lift 0 + 0.22, and max(ground 0, 0.22) = 0.22. The shared payload is
     byte-identical before and after (json.dumps(sort_keys=True)) and the very
     same object — nobody wrote into it.
[S6] "Bare" -> QQscene_for_locationQQ is None, QQ_scene_specsQQ ->
     QQ([], [])QQ, no composition.

THE READER ITSELF — moved here from scripts/smoke_play_pos.py [23]/[23h]
(plan E4, task 3), where it was measured through the walk gate that no longer
reads it. "Lattice Yard" is a location pinned at (1000, 1000) with nothing to
compose; [S7b]..[S8] STUB QQ_scene_specsQQ so the cases own their numbers.

[S7] THE LADDER ON PROPS. Two walkable props, each a 1 m x 1 m box of ONE
     height with a 5 x 5 lattice (1 m / 0.25 m + 1 nodes per side, origin on
     the box's lower corner), max_m 1 and measure "xyz", so the placement
     scale is s = max_m / max(1, h, 1) = 1 and a node reads
     bottom_y + lift + s * value/100 = the box height itself, over the local
     square x, z in [-0.5, 0.5] around the anchor:
       CRATE at the pin, local (0, 0)  -> 0.30 m,
       BLOCK 10 m east, local (10, 0)  -> 0.80 m.
       a) THE CACHE: unstubbed, the yard composes nothing (the 404 case), the
          empty answer is cached under its id and QQforget_surfacesQQ drops it;
          the reading is the bare ground 0.00.
       b) THE READINGS: beside the crate (999.3) 0.00, on it 0.30, on the
          block 0.80, and without a location the bare ground 0.00.
       c) THE LIFT (§ 6.2): the ground stubbed to g(x) = (x − 1000) · 0.1;
          the datum is g(1000) = 0 under the pin, the block's lift is
          g(1010) − 0 = 1.0, so it reads 0 + 1.0 + 0.8 = 1.80. On storey 1 it
          drops out of the ground ladder and the terrain answers, 1.00. And
          the filter does it, not the arithmetic: on flat ground a storey-1
          lattice at bottom_y 3.0 (balcony at local (5, 0)) would read 3.80 —
          the ladder still says 0.00.
       d) A BROKEN LATTICE IS NOT A WALL: with QQ_scene_specsQQ raising, the
          reader answers the ground (0.00) and flags the location ONCE
          (QQ_read_warned == {id: True}QQ); QQforget_surfacesQQ clears the flag.
[S8] A HOLE IN THE LATTICE FALLS TO THE ROOM'S DECLARATION. ONE room spec and
     ONE declaration, both hand-made: room "hall" at the pin, max_m 4 over
     extent_snapped [4, 0.6, 4], measure "xyz" -> s = 4/4 = 1, anchor (0, 0),
     yaw 0, bottom_y 0, box_min [-2, 0, -2], box_max [2, 0.6, 2], so a
     tile-local x reads at the node coordinate u = (x + 0 + 2)/1 = x + 2.
     Its lattice: 5 x 5 nodes at step 1, origin [-2, -2], 60 cm at every node
     with i <= 2 and null at i = 3, 4 — u in [2, 4] answers None, a hole.
     walk_y_world 0.9 inside the room's 4 m x 4 m hull (world x, z in
     [998, 1002]).
       a) world 999.0 (u = 1.0) -> the lattice, 0.60;
       b) world 1000.5 (u = 2.5, a null corner) -> the declaration, 0.90;
       c) world 1003.0 (outside lattice and hull) -> the terrain, 0.00;
       d) an always-visible 20 m x 20 m zone declaring 0.2 contains the
          hall: the SMALLEST hull wins, the hole still reads 0.90, and where
          only the zone contains the point (1003.0) it answers 0.20.

Usage:  ./.venv/bin/python scripts/smoke_walk_gate_scene_cache.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

STORAGE = Path(tempfile.mkdtemp(prefix="walk-gate-scene-smoke-"))
CLIPS = Path(tempfile.mkdtemp(prefix="walk-gate-scene-clips-"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

paths.init(STORAGE)

from app.core import db  # noqa: E402

db.init_schema()

from app.core import location_model3d as lm  # noqa: E402
from app.core import model_surface  # noqa: E402
from app.core import scene_recipe  # noqa: E402
from app.core.model_store import write_sidecar  # noqa: E402
from app.models.world import (  # noqa: E402
    add_location, get_location_by_id, list_locations,
    update_location_position, upsert_location)

FAILURES = []
CHECKED = 0


def check(label, ok, detail=""):
    global CHECKED
    CHECKED += 1
    print(f"  {'OK ' if ok else 'FAIL'} {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def near(a, b, eps=1e-6):
    try:
        return abs(float(a) - float(b)) <= eps
    except (TypeError, ValueError):
        return False


# ── stubs: no distance-mesh demand, a counting composer ─────────────────
lm._demand_low = lambda *a, **k: None
REAL_COMPOSE = scene_recipe.compose_scene
COMPOSES = [0]
RAISE = [False]


def counting_compose(*args, **kwargs):
    COMPOSES[0] += 1
    if RAISE[0]:
        raise RuntimeError("smoke: compose failed on purpose")
    return REAL_COMPOSE(*args, **kwargs)


scene_recipe.compose_scene = counting_compose

EXCEPTIONS = [0]
_real_exception = model_surface.logger.exception


def counting_exception(*args, **kwargs):
    EXCEPTIONS[0] += 1
    return _real_exception(*args, **kwargs)


model_surface.logger.exception = counting_exception

# ── the world ───────────────────────────────────────────────────────────
YARD = add_location(name="Yard", description="walk gate smoke",
                    rooms=[{"id": "hut", "name": "Hut"}])["id"]
update_location_position(YARD, 0.0, 0.0)
BARE = add_location(name="Bare", description="nothing to compose")["id"]
update_location_position(BARE, 100.0, 0.0)


def shape(offset_y):
    """The yard's drawn square plus the hut's layout at `offset_y`."""
    loc = get_location_by_id(YARD)
    loc["map3d"] = {"plan_width_m": 20.0,
                    "boundary": [[-10.0, -10.0], [10.0, -10.0],
                                 [10.0, 10.0], [-10.0, 10.0]]}
    loc["rooms"][0]["layout"] = {"x": -4, "y": -4, "w": 8, "d": 8,
                                 "level": 0, "model_offset_y": offset_y}
    assert upsert_location(loc, sync_world=False)


shape(0.0)
gallery = lm._gallery(YARD, "hut")
room_model = gallery.new_path()
room_model.write_bytes(b"room-stub")
write_sidecar(room_model, {"tier": "full", "width_m": 4, "walk_y": 0.5,
                           "rotation": {}})
gallery.select(room_model.name, "full")


def yard():
    return get_location_by_id(YARD)


def hut_walk(decs):
    return [round(float(d["spec"]["walk_y_world"]), 6) for d in decs
            if str(d["spec"].get("room_id")) == "hut"]


print("[S1] the walk gate reads the scene cache")
model_surface.forget_surfaces()
scene_recipe.invalidate_scene_cache()
specs, decs = model_surface._scene_specs(yard())
check("first call composes once", COMPOSES[0] == 1, str(COMPOSES[0]))
check("the hut declares walk_y_world 0.52", hut_walk(decs) == [0.52],
      str(hut_walk(decs)))
model_surface.forget_surfaces(YARD)
model_surface._scene_specs(yard())
check("after forget_surfaces: still 1 compose (scene-cache hit)",
      COMPOSES[0] == 1, str(COMPOSES[0]))

print("[S2] walk gate and scene route share one composition")
scene = scene_recipe.scene_for_location(yard(), YARD)
check("scene_for_location returns the payload", scene is not None)
check("scene_for_location composes nothing more", COMPOSES[0] == 1,
      str(COMPOSES[0]))


def yard_listed():
    """The yard as POST /play/pos sees it: its entry of list_locations()."""
    return next(l for l in list_locations() if l.get("id") == YARD)


model_surface.forget_surfaces(YARD)
model_surface._scene_specs(yard_listed())
check("walk gate with the list_locations entry: no compose",
      COMPOSES[0] == 1, str(COMPOSES[0]))
listed_scene = scene_recipe.scene_for_location(yard_listed(), YARD)
check("scene_for_location(list entry): no compose", COMPOSES[0] == 1,
      str(COMPOSES[0]))
check("...the very payload of the get_location_by_id read",
      listed_scene is scene)
scene_recipe.invalidate_scene_cache()
model_surface.forget_surfaces(YARD)
model_surface._scene_specs(yard_listed())
check("cold cache, list entry composes once (counter 2)", COMPOSES[0] == 2,
      str(COMPOSES[0]))
scene_recipe.scene_for_location(yard(), YARD)
check("then get_location_by_id hits it (counter stays 2)", COMPOSES[0] == 2,
      str(COMPOSES[0]))
COMPOSES[0] = 1  # [S3]..[S6] count from the [S1]/[S2] state

print("[S3] a layout change recomposes")
shape(-0.30)
model_surface.forget_surfaces(YARD)
specs, decs = model_surface._scene_specs(yard())
check("compose counter 2", COMPOSES[0] == 2, str(COMPOSES[0]))
check("the hut declares walk_y_world 0.22", hut_walk(decs) == [0.22],
      str(hut_walk(decs)))

print("[S4] a failing compose blocks nothing and logs once")
shape(-0.10)
model_surface.forget_surfaces(YARD)
RAISE[0] = True
before_c, before_e = COMPOSES[0], EXCEPTIONS[0]
try:
    got = model_surface._scene_specs(yard())
    check("answer ([], [])", got == ([], []), str(got))
    check("the composer was asked once", COMPOSES[0] == before_c + 1,
          str(COMPOSES[0] - before_c))
    check("exactly one logger.exception", EXCEPTIONS[0] == before_e + 1,
          str(EXCEPTIONS[0] - before_e))
    got2 = model_surface._scene_specs(yard())
    check("second call within 5 s: ([], [])", got2 == ([], []), str(got2))
    check("...composes nothing", COMPOSES[0] == before_c + 1,
          str(COMPOSES[0] - before_c))
    check("...logs nothing more", EXCEPTIONS[0] == before_e + 1,
          str(EXCEPTIONS[0] - before_e))
finally:
    RAISE[0] = False

print("[S5] the shared payload stays untouched")
shape(-0.30)
model_surface.forget_surfaces(YARD)
c0 = COMPOSES[0]
shared = scene_recipe.scene_for_location(yard(), YARD)
check("the [S3] payload is still cached (no compose)", COMPOSES[0] == c0,
      str(COMPOSES[0] - c0))
dump_before = json.dumps(shared, sort_keys=True, default=str)
specs, decs = model_surface._scene_specs(yard())
h = model_surface.stand_height_at(yard(), 0.0, 0.0)
check("stand_height_at inside the hut = 0.22 (rung 1)", near(h, 0.22), str(h))
again = scene_recipe.scene_for_location(yard(), YARD)
check("payload byte-identical after the walk gate read it",
      dump_before == json.dumps(again, sort_keys=True, default=str))
check("...and it is the very same object", again is shared)
check("still no compose", COMPOSES[0] == c0, str(COMPOSES[0] - c0))

print("[S6] nothing to compose")
c0 = COMPOSES[0]
bare = get_location_by_id(BARE)
check("scene_for_location(bare) is None",
      scene_recipe.scene_for_location(bare, BARE) is None)
model_surface.forget_surfaces(BARE)
check("_scene_specs(bare) == ([], [])",
      model_surface._scene_specs(bare) == ([], []))
check("no composition", COMPOSES[0] == c0, str(COMPOSES[0] - c0))


# ── the reader itself (moved from smoke_play_pos [23]/[23h]) ────────────
from app.core import relief  # noqa: E402

LYARD = add_location(name="Lattice Yard",
                     description="stand_height_at smoke")["id"]
update_location_position(LYARD, 1000.0, 1000.0)


def lyard():
    return get_location_by_id(LYARD)


def h(x, z, loc="yard"):
    target = lyard() if loc == "yard" else None
    return round(model_surface.stand_height_at(target, x, z), 3)


def lattice(value_cm, height_m):
    """A 5 x 5 lattice of ONE height over a 1 m x 1 m box (model frame)."""
    return {"step": 0.25, "origin": [-0.5, -0.5], "cols": 5, "rows": 5,
            "values": [value_cm] * 25,
            "box_min": [-0.5, 0.0, -0.5], "box_max": [0.5, height_m, 0.5],
            "extent_snapped": [1.0, height_m, 1.0]}


def walkable_prop(pid, anchor, value_cm, height_m, level=0):
    """One placement spec of the shape compose_scene ships for a walkable
    prop — tile-local metres, max_m 1 so the scale is 1."""
    return {"role": "prop", "id": pid, "room_id": "", "level": level,
            "anchor": list(anchor), "yaw_deg": 0.0, "bottom_y": 0.0,
            "max_m": 1.0, "measure": "xyz", "walkable": True,
            "surface": lattice(value_cm, height_m)}


print("[S7] the ladder on props")
model_surface.forget_surfaces()
check("a: no scene -> the bare ground", near(h(1000.0, 1000.0), 0.0),
      str(h(1000.0, 1000.0)))
check("a: ...and the empty answer was cached",
      LYARD in model_surface._placed_cache)
model_surface.forget_surfaces(LYARD)
check("a: ...forget_surfaces drops it",
      LYARD not in model_surface._placed_cache)

yard_specs = [walkable_prop("crate", (0.0, 0.0), 30, 0.3),
              walkable_prop("block", (10.0, 0.0), 80, 0.8)]
REAL_SPECS = model_surface._scene_specs
model_surface._scene_specs = lambda loc: (
    (yard_specs, []) if str((loc or {}).get("id") or "") == LYARD
    else ([], []))
try:
    check("b: beside the crate 0.00", near(h(999.3, 1000.0), 0.0))
    check("b: on the crate 0.30", near(h(1000.0, 1000.0), 0.3))
    check("b: on the block 0.80", near(h(1010.0, 1000.0), 0.8))
    check("b: no location, no lattice", near(h(1000.0, 1000.0, None), 0.0))
    real_ground = relief.ground_at
    relief.ground_at = lambda x, z: (float(x) - 1000.0) * 0.1
    try:
        check("c: the block rides the ground under its anchor, 1.80",
              near(h(1010.0, 1000.0), 1.8), str(h(1010.0, 1000.0)))
        yard_specs[1]["level"] = 1
        check("c: on storey 1 the terrain answers, 1.00",
              near(h(1010.0, 1000.0), 1.0), str(h(1010.0, 1000.0)))
    finally:
        yard_specs[1]["level"] = 0
        relief.ground_at = real_ground
    upstairs = walkable_prop("balcony", (5.0, 0.0), 80, 0.8, level=1)
    upstairs["bottom_y"] = 3.0
    yard_specs.append(upstairs)
    try:
        check("c: a storey-1 lattice at bottom_y 3 does not raise the ladder",
              near(h(1005.0, 1000.0), 0.0), str(h(1005.0, 1000.0)))
    finally:
        yard_specs.pop()

    def _broken(_loc):
        raise RuntimeError("a malformed surface sidecar")

    model_surface._scene_specs = _broken
    model_surface._read_warned.clear()
    _real_exc = model_surface.logger.exception
    model_surface.logger.exception = lambda *a, **k: None
    try:
        check("d: a broken lattice answers the ground",
              near(h(1000.7, 1000.0), 0.0))
        h(1000.7, 1000.0)
        check("d: ...flagged once per location",
              model_surface._read_warned == {LYARD: True},
              str(model_surface._read_warned))
        model_surface.forget_surfaces(LYARD)
        check("d: forget_surfaces clears the flag",
              model_surface._read_warned == {})
    finally:
        model_surface.logger.exception = _real_exc
finally:
    model_surface._scene_specs = REAL_SPECS
    model_surface.forget_surfaces()

print("[S8] a hole in the lattice falls to the room's declaration")
hall_lattice = {
    "step": 1.0, "origin": [-2.0, -2.0], "cols": 5, "rows": 5,
    "values": [(60 if i <= 2 else None) for _j in range(5) for i in range(5)],
    "box_min": [-2.0, 0.0, -2.0], "box_max": [2.0, 0.6, 2.0],
    "extent_snapped": [4.0, 0.6, 4.0],
}
hall_spec = {"role": "room", "id": "hall", "room_id": "hall", "level": 0,
             "anchor": [0.0, 0.0], "yaw_deg": 0.0, "bottom_y": 0.0,
             "max_m": 4.0, "measure": "xyz", "walk_y_world": 0.9,
             "surface": hall_lattice}
hall_decls = [{"spec": hall_spec,
               "hull": [[-2.0, -2.0], [2.0, -2.0], [2.0, 2.0], [-2.0, 2.0]]}]
model_surface._scene_specs = lambda loc: (
    ([hall_spec], hall_decls) if str((loc or {}).get("id") or "") == LYARD
    else ([], []))
try:
    model_surface.forget_surfaces()
    check("a: west of the hole the lattice, 0.60", near(h(999.0, 1000.0), 0.6))
    check("b: in the hole the declaration, 0.90", near(h(1000.5, 1000.0), 0.9))
    check("c: outside every hull the ground, 0.00",
          near(h(1003.0, 1000.0), 0.0))
    zone_spec = dict(hall_spec, id="zone", room_id="zone", walk_y_world=0.2)
    zone_spec.pop("surface")
    hall_decls.insert(0, {"spec": zone_spec,
                          "hull": [[-10.0, -10.0], [10.0, -10.0],
                                   [10.0, 10.0], [-10.0, 10.0]]})
    try:
        check("d: the smallest hull wins, the hole stays 0.90",
              near(h(1000.5, 1000.0), 0.9))
        check("d: where only the zone contains the point, 0.20",
              near(h(1003.0, 1000.0), 0.2))
    finally:
        hall_decls.pop(0)
finally:
    model_surface._scene_specs = REAL_SPECS
    model_surface.forget_surfaces()

print(f"\n{CHECKED - len(FAILURES)}/{CHECKED} checks passed")
if FAILURES:
    print("FAILED:", ", ".join(FAILURES))
    sys.exit(1)
