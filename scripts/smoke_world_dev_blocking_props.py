#!/usr/bin/env python3
"""Smoke: World Dev free mode — blocking props (Harte Grenzen B5a).

A temp world (paths.init BEFORE any world-DB import), an EMPTY
ANIMATION_CLIPS_DIR; no server, no LLM. Every tool call goes through
world_dev.registry.run_tool exactly as the agent loop calls it.

Usage:
    ./.venv/bin/python -m scripts.smoke_world_dev_blocking_props

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------

Props (fixtures through props.create_prop, no mesh):
  CRATE = width 2, depth 1, height 1;  BENCH = width 1.8, depth 0.6, height 0.9.
  Numbers in result lines go through world_dev.common._g (no trailing ".0").
  Without a mesh the blocking footprint is the sidecar's width x depth plus
  2 * block_pad_m (walk_blockers, B1) — the BENCH box is half_w 0.9, half_d 0.3.

(a) set_prop_blocking / find_props:
    find_props{query "crate"} -> one line without "blocks".
    set_prop_blocking{CRATE, blocks true} -> "prop <CRATE>: blocks yes, pad 0 m —
    0 placed world props follow it"; find_props now ends
    " · blocks, footprint 2×1 m" (2 + 2*0 by 1 + 2*0).
    block_pad_m 0.2 -> footprint (2 + 0.4) × (1 + 0.4) = "2.4×1.4 m".
    block_pad_m 0.6 -> refused, the text names -0.2 and 0.5 (the range).
    block_pad_m 0.123 -> props.sanitize_block_pad rounds to 0.12 -> refused
    "would be stored as 0.12". The same values again -> "nothing to change".
(b) place_world_prop{BENCH, x 10, z 5, blocks true} -> the line ends
    "blocks 1.8×0.6 m"; the row has blocks True; walk_blockers.snapshot()
    has exactly one box with this id, half_w 0.9, half_d 0.3.
    blocks "yes" -> refused ("must be true or false").
(c) update_world_prop{id, patch {x 12, yaw 90}} -> "updated world prop <id>
    (<BENCH>): x, yaw_deg" (+ the box suffix, the placement still blocks);
    the row: x 12.0, yaw_deg 90.0, z 5.0, offset_y 0.0, variant None,
    blocks True. {blocks null} -> row blocks None and no box any more (BENCH
    does not block in the library). {yaw 450} -> 450 % 360 = 90 -> refused
    "would be stored as 90.0". {} / unknown key "colour" / unknown id /
    {x null} -> refused. {x 12} again -> "nothing to change".
(d) map_region{11,4,13,6} around (12, 5): the prop line ends with
    "· blocks 1.8×0.6 m" while the placement blocks (blocks true again via
    update_world_prop), and has no "blocks" after {blocks null}.
(e) obstruction hints (_blocker_warnings):
    - Yard "loc_bp_yard": pin (100, 100), yaw 0, boundary square ±5,
      boundary_openings edge 0 at 0.5. Edge 0 runs (-5,-5) -> (5,-5); its
      midpoint (0, -5) is the gate G = (100, 95) in world metres. A blocking
      BENCH at G covers G itself (box grown by 0.3 m) -> "blocks the gate of
      loc_bp_yard". A NON-blocking BENCH (blocks false) at G -> neither hint.
    - Character "Demo Stander" at P = (150, 150): a blocking BENCH at P ->
      'character "Demo Stander" stands in it'.
    - House "loc_bp_house": pin (200, 0), yaw 0, boundary square ±5, one
      walled room x, z in [-5, 5] with an outside door S at 0.5 of width 1.2:
      door at (200, 5), outward (0, 1). The doorway corridor probes are
      z = 5.5, 6, 6.5, 7 at x = 199.4, 200, 200.6.
      * Blocking BENCH 1 m in front (200, 6): its box grown by 0.3 covers
        x 198.8..201.2, z 5.4..6.6 -> probe (200, 6) is inside -> "blocks the
        doorway of loc_bp_house".
      * Blocking BENCH 3 m in front (200, 8): grown box z 7.4..8.6, the
        farthest probe is z = 7 -> no doorway hint.
(f) Undo: run 2, turn 1: set_prop_blocking{CRATE, blocks true} (it was reset
    to false before the run), place_world_prop{CRATE, 60, 60},
    update_world_prop{that id, {x 61}}. undo(run) -> complete, no world prop
    of the run left, prop_block_facts(CRATE) == the facts before the run.
    Run 3: place + update_world_prop{x 71}; a FOREIGN save_world_prop moves
    it to x 72 -> undo(run) skips the update with REASON_CHANGED and the row
    stays at x 72.0.
(g) delete_created after an update of the run (Fable B5a review, item 1):
    run 4, turn 1: place BENCH (80, 80), update {x 81}, delete_created ->
    ok (the creating step's undo compares with the run's NEWEST write of the
    row, x 81, not the placement x 80); the row is gone; undo(run) ->
    complete (the update entry finds it "already gone"). Run 5: turn 1 place
    (82, 82) + update {x 83}; turn 2 delete_created -> ok "an earlier turn";
    undo(run) -> complete, no row of it (recreate x 83 -> restore x 82 ->
    delete).
(h) the base is read AFTER step.prepare() (item 2): a foreign write lands
    inside prepare. update_world_prop{x 11} on a row that a foreign save
    moved to z 33 -> the row is x 11.0, z 33.0 (the foreign z kept) and the
    journal inverse holds z 33.0. set_prop_blocking{CRATE, blocks true} (CRATE
    false, pad 0) with a foreign pad 0.3 -> pad 0.3 kept.
(i) a broken walk_blockers.snapshot (item 3): place_world_prop{blocks true}
    -> ok, the journal row "done" (the box suffix and hints are lost).
(j) doors are read per place, only near the blocker (item 4): a blocking
    BENCH at (1000, 1000) — farther from every pin than the place's reach
    (house: room corner (-5,-5) at 7.07 m + room diagonal 14.14 m = 21.2 m;
    probe corridor 2 m + gate 1 m + 0.5 m margin) plus the bench's disc
    (hypot(0.9, 0.3) + 0.3 = 1.25 m) -> scene_recipe.compose_uncached is
    not called. One at (200, 6), 1 m before the house door -> composed for
    loc_bp_house only (the yard has no rooms, house90 does not exist yet),
    and worldmap_payload.location_entry_geometry (the all-places block) never.
(k) follower hints (item 7): set_prop_blocking{CRATE, false}; a CRATE with
    no own blocks at the yard gate G (100, 95) -> no gate hint;
    set_prop_blocking{CRATE, true} -> "1 placed world props follow it" and
    "blocks the gate of loc_bp_yard".
(l) rotated blocker: the house door corridor probes are x 199.4 / 200 /
    200.6, z 5.5 … 7. BENCH yaw 0 at (200, 8): box z 7.7…8.3, grown by 0.3
    to 7.4…8.6 — above z 7, no hint. BENCH yaw 90 at (200, 8): its 1.8 m
    width lies along z, z 7.1…8.9, grown 6.8…9.2; x ±0.3 grown ±0.6 ->
    probe (200, 7) is inside -> doorway hint.
(m) yawed house "loc_bp_house90": pin (300, 0), yaw 90, the same room and
    door S. world_geometry.local_to_world: (cx + lx·cos + lz·sin,
    cz − lx·sin + lz·cos) -> the door at local (0, 5) is (305, 0), outward
    local (0, 1) -> (1, 0); probes x 305.5 … 307, z −0.6 / 0 / 0.6. A
    blocking BENCH at (306, 0) -> 'blocks the doorway of loc_bp_house90';
    one at (300, 6) (where the door of an unturned house would be) -> no
    doorway hint of loc_bp_house90.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CLIPS = Path(tempfile.mkdtemp(prefix="smoke_wd_bprops_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_bprops_"))
paths.init(STORAGE)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import props  # noqa: E402
from app.core import walk_blockers  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402
from app.models import character as ch  # noqa: E402
from app.models import world_props as wp  # noqa: E402
from app.models.world import upsert_location  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


CRATE = props.create_prop(name="Demo Crate", category="outdoor", width_m=2, depth_m=1,
                          height_m=1, tags=["box"], mount="floor")["id"]
BENCH = props.create_prop(name="Demo Bench", category="furniture", width_m=1.8,
                          depth_m=0.6, height_m=0.9, tags=["seat"], mount="floor")["id"]

SQ5 = [[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0]]
upsert_location({"id": "loc_bp_yard", "name": "Demo Yard", "pos_x": 100.0, "pos_z": 100.0,
                 "yaw_deg": 0.0,
                 "map3d": {"area_model": True, "boundary": SQ5,
                           "boundary_openings": [{"edge": 0, "at": 0.5, "width_m": 2.0,
                                                  "type": "passage"}]}},
                sync_world=False)
upsert_location({"id": "loc_bp_house", "name": "Demo House", "pos_x": 200.0, "pos_z": 0.0,
                 "yaw_deg": 0.0, "map3d": {"boundary": SQ5, "outline": SQ5},
                 "rooms": [{"id": "hall", "name": "Hall", "layout": {
                     "x": -5.0, "y": -5.0, "w": 10.0, "d": 10.0, "level": 0,
                     "openings": [{"edge": "S", "at": 0.5, "width_m": 1.2,
                                   "type": "door", "to": "outside"}]}}]},
                sync_world=False)
check("fixture: character created",
      ch.save_character_profile("Demo Stander", {"template": "human-roleplay"},
                                create_new=True))
ch._write_character_pos("Demo Stander", 150.0, 150.0)

run = wr.create_run("bprops", "m", "p", "u", 60, 300000)


def call(turn, tool, args, rid=None):
    return wt.run_tool(wt.ToolCtx(run_id=rid or run, turn=turn), tool, args)


def rows():
    return wp.list_world_props()


def row(pid):
    return next((r for r in rows() if r["id"] == pid), None)


def new_prop(fn):
    known = {r["id"] for r in rows()}
    res = fn()
    added = [r["id"] for r in rows() if r["id"] not in known]
    return res, (added[0] if added else "")


def boxes(pid):
    return [b for b in walk_blockers.snapshot()["boxes"] if b.get("id") == pid]


print("(a) set_prop_blocking / find_props")
res = call(1, "find_props", {"query": "crate"})
check("(a) crate line without blocks", res.ok and "blocks" not in res.line, res.line)
res = call(1, "set_prop_blocking", {"prop_id": CRATE, "blocks": True})
check("(a) set blocks true",
      res.ok and res.line == f"prop {CRATE}: blocks yes, pad 0 m — 0 placed world props "
                             "follow it", res.line)
res = call(1, "find_props", {"query": "crate"})
check("(a) find_props shows the footprint 2×1",
      res.ok and res.line.endswith(" · blocks, footprint 2×1 m"), res.line)
res = call(1, "set_prop_blocking", {"prop_id": CRATE, "blocks": True, "block_pad_m": 0.2})
check("(a) pad 0.2 ok", res.ok and "pad 0.2 m" in res.line, res.line)
res = call(1, "find_props", {"query": "crate"})
check("(a) footprint 2.4×1.4", res.ok and res.line.endswith(" · blocks, footprint 2.4×1.4 m"),
      res.line)
res = call(1, "set_prop_blocking", {"prop_id": CRATE, "blocks": True, "block_pad_m": 0.6})
check("(a) pad 0.6 refused naming the range",
      not res.ok and "-0.2" in res.line and "0.5" in res.line, res.line)
res = call(1, "set_prop_blocking", {"prop_id": CRATE, "blocks": True, "block_pad_m": 0.123})
check("(a) pad 0.123 refused", not res.ok and "would be stored as 0.12" in res.line, res.line)
res = call(1, "set_prop_blocking", {"prop_id": CRATE, "blocks": True, "block_pad_m": 0.2})
check("(a) same again -> nothing to change", res.ok and res.line == "nothing to change",
      res.line)
res = call(1, "set_prop_blocking", {"prop_id": "nope", "blocks": True})
check("(a) unknown prop refused", not res.ok and "unknown prop" in res.line, res.line)
res = call(1, "set_prop_blocking", {"prop_id": CRATE})
check("(a) blocks missing refused", not res.ok and "'blocks'" in res.line, res.line)

print("(b) place_world_prop with blocks")
res, P1 = new_prop(lambda: call(1, "place_world_prop",
                                {"prop_id": BENCH, "x": 10, "z": 5, "blocks": True}))
check("(b) ok, box suffix", res.ok and bool(P1) and "blocks 1.8×0.6 m" in res.line, res.line)
check("(b) row blocks True", (row(P1) or {}).get("blocks") is True, row(P1))
bx = boxes(P1)
check("(b) one box half_w 0.9 half_d 0.3",
      len(bx) == 1 and abs(bx[0]["half_w"] - 0.9) < 1e-9 and abs(bx[0]["half_d"] - 0.3) < 1e-9,
      bx)
n0 = len(rows())
res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 10, "z": 5, "blocks": "yes"})
check("(b) blocks 'yes' refused",
      not res.ok and "must be true or false" in res.line and len(rows()) == n0, res.line)

print("(c) update_world_prop")
res = call(1, "update_world_prop", {"id": P1, "patch": {"x": 12, "yaw": 90}})
check("(c) ok, names x and yaw_deg",
      res.ok and f"updated world prop {P1} ({BENCH}): x, yaw_deg" in res.line
      and "blocks 1.8×0.6 m" in res.line, res.line)
check("(c) row", row(P1) == {"id": P1, "prop_id": BENCH, "x": 12.0, "z": 5.0,
                             "yaw_deg": 90.0, "offset_y": 0.0, "variant": None,
                             "blocks": True, "shelter": None}, row(P1))

print("(d) map_region while blocking")
res = call(1, "map_region", {"min_x": 11, "min_z": 4, "max_x": 13, "max_z": 6})
pl = [ln for ln in res.line.splitlines() if ln.startswith(f"prop {P1} ")]
check("(d) prop line with the box", len(pl) == 1 and pl[0].endswith("· blocks 1.8×0.6 m"),
      res.line)

res = call(1, "update_world_prop", {"id": P1, "patch": {"blocks": None}})
check("(c) blocks null ok", res.ok and "blocks" in res.line, res.line)
check("(c) row blocks None, box gone",
      (row(P1) or {}).get("blocks", "x") is None and not boxes(P1), (row(P1), boxes(P1)))
res = call(1, "map_region", {"min_x": 11, "min_z": 4, "max_x": 13, "max_z": 6})
pl = [ln for ln in res.line.splitlines() if ln.startswith(f"prop {P1} ")]
check("(d) prop line without blocks", len(pl) == 1 and "blocks" not in pl[0], res.line)
for patch, want in (({"yaw": 450}, "would be stored as 90.0"),
                    ({}, "non-empty object"),
                    ({"colour": "red"}, "colour"),
                    ({"x": None}, "must not be null")):
    res = call(1, "update_world_prop", {"id": P1, "patch": patch})
    check(f"(c) {patch} refused ({want})", not res.ok and want in res.line, res.line)
res = call(1, "update_world_prop", {"id": "wp_nope", "patch": {"x": 1}})
check("(c) unknown id refused", not res.ok and "no world prop" in res.line, res.line)
res = call(1, "update_world_prop", {"id": P1, "patch": {"x": 12}})
check("(c) same value -> nothing to change", res.ok and res.line == "nothing to change",
      res.line)

print("(e) obstruction hints")
res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 100, "z": 95, "blocks": True})
check("(e) blocking at the gate", res.ok and "blocks the gate of loc_bp_yard" in res.line,
      res.line)
res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 100, "z": 95, "blocks": False})
check("(e) non-blocking at the gate: no hint",
      res.ok and "blocks the gate" not in res.line and "stands in it" not in res.line,
      res.line)
res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 150, "z": 150, "blocks": True})
check("(e) blocking on a character",
      res.ok and 'character "Demo Stander" stands in it' in res.line, res.line)
res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 200, "z": 6, "blocks": True})
check("(e) 1 m in front of the door", res.ok and "blocks the doorway of loc_bp_house" in res.line,
      res.line)
res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 200, "z": 8, "blocks": True})
check("(e) 3 m in front of the door: no hint",
      res.ok and "blocks the doorway" not in res.line, res.line)
wr.set_status(run, "accepted")

print("(f) undo")
props.update_prop(CRATE, {"blocks": False, "block_pad_m": None})
facts0 = props.prop_block_facts(CRATE)
run2 = wr.create_run("bprops2", "m", "p", "u", 60, 300000)
res = call(1, "set_prop_blocking", {"prop_id": CRATE, "blocks": True}, rid=run2)
check("(f) set_prop_blocking ok", res.ok and res.wrote, res.line)
res, P2 = new_prop(lambda: call(1, "place_world_prop",
                                {"prop_id": CRATE, "x": 60, "z": 60}, rid=run2))
check("(f) place ok (blocks via the library)", res.ok and "blocks 2×1 m" in res.line, res.line)
res = call(1, "update_world_prop", {"id": P2, "patch": {"x": 61}}, rid=run2)
check("(f) update ok", res.ok and res.wrote, res.line)
preview = wu.discard_preview(run2)
check("(f) discard preview names the created prop",
      any(f"world prop {P2}" in str(ln) for ln in preview), preview)
u = wu.undo(run2)
check("(f) undo complete", u["complete"], u)
check("(f) no world prop of the run left", row(P2) is None, row(P2))
check("(f) library facts back", props.prop_block_facts(CRATE) == facts0,
      props.prop_block_facts(CRATE))
wr.set_status(run2, "accepted")

run3 = wr.create_run("bprops3", "m", "p", "u", 60, 300000)
res, P3 = new_prop(lambda: call(1, "place_world_prop",
                                {"prop_id": BENCH, "x": 70, "z": 70}, rid=run3))
res = call(1, "update_world_prop", {"id": P3, "patch": {"x": 71}}, rid=run3)
check("(f) run 3 update ok", res.ok, res.line)
foreign = dict(row(P3))
foreign["x"] = 72.0
wp.save_world_prop(foreign, must_exist=True)
u = wu.undo(run3)
check("(f) foreign change -> REASON_CHANGED",
      not u["complete"] and any(s.get("reason") == wu.REASON_CHANGED for s in u["skipped"]), u)
check("(f) row stays at x 72", (row(P3) or {}).get("x") == 72.0, row(P3))
wr.set_status(run3, "accepted")

print("(g) delete_created after an update")
run4 = wr.create_run("bprops4", "m", "p", "u", 60, 300000)
res, P4 = new_prop(lambda: call(1, "place_world_prop", {"prop_id": BENCH, "x": 80, "z": 80},
                                rid=run4))
res = call(1, "update_world_prop", {"id": P4, "patch": {"x": 81}}, rid=run4)
check("(g) update ok", res.ok, res.line)
res = call(1, "delete_created", {"kind": "world_prop", "id": P4}, rid=run4)
check("(g) same-turn delete after the update", res.ok and row(P4) is None, res.line)
u = wu.undo(run4)
check("(g) undo complete", u["complete"] and row(P4) is None, u)
wr.set_status(run4, "accepted")
run5 = wr.create_run("bprops5", "m", "p", "u", 60, 300000)
res, P5 = new_prop(lambda: call(1, "place_world_prop", {"prop_id": BENCH, "x": 82, "z": 82},
                                rid=run5))
call(1, "update_world_prop", {"id": P5, "patch": {"x": 83}}, rid=run5)
res = call(2, "delete_created", {"kind": "world_prop", "id": P5}, rid=run5)
check("(g) earlier-turn delete after the update",
      res.ok and "an earlier turn" in res.line and row(P5) is None, res.line)
u = wu.undo(run5)
check("(g) undo complete, nothing left", u["complete"] and row(P5) is None, u)
wr.set_status(run5, "accepted")

print("(h) base read after prepare")
run6 = wr.create_run("bprops6", "m", "p", "u", 60, 300000)
res, P6 = new_prop(lambda: call(1, "place_world_prop", {"prop_id": BENCH, "x": 10, "z": 10},
                                rid=run6))
orig_prepare = wt._Step.prepare


def racing_row(self):
    r = dict(row(P6))
    r["z"] = 33.0
    wp.save_world_prop(r, must_exist=True)
    return orig_prepare(self)


wt._Step.prepare = racing_row
try:
    res = call(1, "update_world_prop", {"id": P6, "patch": {"x": 11}}, rid=run6)
finally:
    wt._Step.prepare = orig_prepare
check("(h) foreign z kept", res.ok and (row(P6) or {}).get("x") == 11.0
      and (row(P6) or {}).get("z") == 33.0, (res.line, row(P6)))
ent = wr.steps(run6)[-1]
check("(h) inverse row holds the foreign z",
      ((ent.get("inverse") or {}).get("row") or {}).get("z") == 33.0, ent.get("inverse"))
props.update_prop(CRATE, {"blocks": False, "block_pad_m": None})


def racing_pad(self):
    props.update_prop(CRATE, {"block_pad_m": 0.3})
    return orig_prepare(self)


wt._Step.prepare = racing_pad
try:
    res = call(1, "set_prop_blocking", {"prop_id": CRATE, "blocks": True}, rid=run6)
finally:
    wt._Step.prepare = orig_prepare
check("(h) foreign pad kept", res.ok and props.prop_block_facts(CRATE) == {
    "blocks": True, "block_pad_m": 0.3}, (res.line, props.prop_block_facts(CRATE)))

print("(i) broken snapshot")
orig_snapshot = walk_blockers.snapshot


def broken_snapshot(*a, **k):
    raise RuntimeError("snapshot broken (smoke)")


walk_blockers.snapshot = broken_snapshot
try:
    res, P7 = new_prop(lambda: call(1, "place_world_prop",
                                    {"prop_id": BENCH, "x": 90, "z": 90, "blocks": True},
                                    rid=run6))
finally:
    walk_blockers.snapshot = orig_snapshot
check("(i) step ok", res.ok and bool(P7), res.line)
check("(i) journal done", wr.steps(run6)[-1].get("state") == "done", wr.steps(run6)[-1])

print("(j) far blocker composes no place")
from app.core import scene_recipe, worldmap_payload  # noqa: E402
calls = []
block_calls = []
orig_compose = scene_recipe.compose_uncached
orig_geom = worldmap_payload.location_entry_geometry


def counting_compose(loc, lid, *a, **k):
    calls.append(lid)
    return orig_compose(loc, lid, *a, **k)


def counting_geom(lid, *a, **k):
    block_calls.append(lid)
    return orig_geom(lid, *a, **k)


scene_recipe.compose_uncached = counting_compose
worldmap_payload.location_entry_geometry = counting_geom
try:
    res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 1000, "z": 1000, "blocks": True},
               rid=run6)
    check("(j) far: ok, no scene composed", res.ok and calls == [], (res.line, calls))
    del calls[:]
    res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 200, "z": 6, "blocks": True},
               rid=run6)
    check("(j) near one door: that place only", res.ok and "doorway of loc_bp_house" in res.line
          and calls == ["loc_bp_house"], (res.line, calls))
    check("(j) no all-places block", block_calls == [], block_calls)
finally:
    scene_recipe.compose_uncached = orig_compose
    worldmap_payload.location_entry_geometry = orig_geom

print("(k) follower hints")
res = call(1, "set_prop_blocking", {"prop_id": CRATE, "blocks": False}, rid=run6)
check("(k) crate off", res.ok, res.line)
res = call(1, "place_world_prop", {"prop_id": CRATE, "x": 100, "z": 95}, rid=run6)
check("(k) non-blocking crate at the gate: no hint", res.ok and "gate" not in res.line,
      res.line)
res = call(1, "set_prop_blocking", {"prop_id": CRATE, "blocks": True}, rid=run6)
check("(k) follower hint", res.ok and "1 placed world props follow it" in res.line
      and "blocks the gate of loc_bp_yard" in res.line, res.line)

print("(l) rotated blocker")
res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 200, "z": 8, "blocks": True},
           rid=run6)
check("(l) yaw 0 at (200, 8): no doorway hint", res.ok and "doorway" not in res.line, res.line)
res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 200, "z": 8, "yaw": 90,
                                   "blocks": True}, rid=run6)
check("(l) yaw 90 at (200, 8): doorway hint",
      res.ok and "blocks the doorway of loc_bp_house" in res.line, res.line)

print("(m) yawed house")
upsert_location({"id": "loc_bp_house90", "name": "Demo House Turned", "pos_x": 300.0,
                 "pos_z": 0.0, "yaw_deg": 90.0, "map3d": {"boundary": SQ5, "outline": SQ5},
                 "rooms": [{"id": "hall", "name": "Hall", "layout": {
                     "x": -5.0, "y": -5.0, "w": 10.0, "d": 10.0, "level": 0,
                     "openings": [{"edge": "S", "at": 0.5, "width_m": 1.2,
                                   "type": "door", "to": "outside"}]}}]},
                sync_world=False)
res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 306, "z": 0, "blocks": True},
           rid=run6)
check("(m) in front of the turned door", res.ok
      and "blocks the doorway of loc_bp_house90" in res.line, res.line)
res = call(1, "place_world_prop", {"prop_id": BENCH, "x": 300, "z": 6, "blocks": True},
           rid=run6)
check("(m) where an unturned door would be: no hint",
      res.ok and "doorway of loc_bp_house90" not in res.line, res.line)
wr.set_status(run6, "accepted")

print()
if failures:
    print(f"FAILED: {len(failures)}")
    for f in failures:
        print("  - " + f)
    sys.exit(1)
print("smoke_world_dev_blocking_props: OK")
