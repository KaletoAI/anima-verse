#!/usr/bin/env python3
"""Smoke run for walk-blocking props and along-stroke rows (Harte Grenzen, B1).

Usage:
    ./.venv/bin/python -m scripts.smoke_walk_blockers

Runs against a throwaway storage directory (`paths.init` before any world-DB
import) and an empty `ANIMATION_CLIPS_DIR`; no server, no LLM. Every expected
number below is derived BY HAND from the specification — never recorded from an
implementation run.

HAND-DERIVED EXPECTATIONS
-------------------------

[1] Sanitizers (`world_props.sanitize_world_prop`, `terrain._sanitize_along_entry`)
    world_props:
      `blocks` absent or None -> None (inherit prop library's `blocks`)
      `blocks` True / False   -> True / False
      `blocks` "yes" or 1     -> ValueError("blocks must be true, false or null")
    along (`meta.stroke.along[]`):
      `blocks` True           -> stored as `blocks: True`
      `blocks` False / absent -> key omitted ("absence is the default")
      `blocks` "yes" / 1 / None -> ValueError("along entry: blocks must be true or false")
      `blocks` True + `reshuffle_min` 60 -> ValueError (a blocking wall cannot
          move with the game clock); `blocks` False + `reshuffle_min` 60 stays legal.

[2] Prop library + world-prop blocker boxes (`walk_blockers.world_prop_boxes`)
    Fixture prop "Crate": width_m = 2.0, depth_m = 1.0, height_m = 1.0, placed
    at (x = 10.0, z = 5.0), yaw_deg = 0.0.
    Blocker half-extents carry NO scatter margin (`half = dim / 2 + block_pad_m`):
      library false + placement None  -> 0 boxes
      library false + placement True  -> 1 box, half_w = 2.0/2 = 1.0, half_d = 1.0/2 = 0.5
      library true  + placement None  -> 1 box, half_w = 1.0, half_d = 0.5
      library true  + placement False -> 0 boxes
      block_pad_m = +0.2 -> half_w = 1.0 + 0.2 = 1.2, half_d = 0.5 + 0.2 = 0.7
      block_pad_m = -0.2 -> half_w = 1.0 - 0.2 = 0.8, half_d = 0.5 - 0.2 = 0.3
      block_pad_m = +0.6 -> outside [-0.2, 0.5], raises ValueError (no clamping)
                            and leaves sidecar.json byte-identical on disk.
    Inside a location boundary (`loc_demo_yard` at (10, 5), 10 m square
    [-5..5] x [-5..5] -> world [5..15] x [0..10]):
      `world_props.prop_boxes()` drops it (0 scatter boxes), whereas
      `walk_blockers.world_prop_boxes()` keeps it (1 blocker box).
    `GET /world/world-props` adds `prop_blocks` (library bool) per row and
    `blocker_boxes` (`src == "prop"` from `walk_blockers.snapshot()`).

[3] Pure rotated-box geometry (`box_corners`, `point_in_box`, `segment_hits_box`,
    `box_hits_aabb`)
    Transform (§ A1.1 / `propBoxFootprint`):
      x = cx + lx*cos(yaw) + lz*sin(yaw)
      z = cz - lx*sin(yaw) + lz*cos(yaw)
    Box at (10, 5), half_w = 1.0, half_d = 0.5:
      yaw = 0° (cos = 1, sin = 0): spans x in [9.0, 11.0], z in [4.5, 5.5]
        corners: (9.0, 4.5), (11.0, 4.5), (11.0, 5.5), (9.0, 5.5)
        (10.9, 5.4) -> inside (|0.9| <= 1.0 and |0.4| <= 0.5)
        (11.1, 5.0) -> outside (1.1 > 1.0)
      yaw = 90° (cos = 0, sin = 1): half-extents swap onto world axes, spanning
        x in [9.5, 10.5], z in [4.0, 6.0] (true for either +/-90° rotation sign)
        (10.4, 5.9) -> inside (|0.4| <= 0.5 and |0.9| <= 1.0)
        (10.9, 5.0) -> outside (0.9 > 0.5)
      segments against the yaw-0 box ([9, 11] x [4.5, 5.5]):
        (8, 5) -> (12, 5) hits (passes through z = 5 in [4.5, 5.5])
        (8, 6) -> (12, 6) misses (z = 6 > 5.5)
        (8, 6) -> (12, 6) with inflate = 0.6 hits (z = 6 <= 5.5 + 0.6 = 6.1)
      `box_hits_aabb` on a 45°-turned unit square at (0, 0) (half 1.0 / 1.0,
      diamond |x| + |z| <= sqrt(2) = 1.41421356...):
        AABB [0.8, 1.3] x [0.8, 1.3] lies inside the world AABB [-1.414, 1.414]^2
        but its nearest corner (0.8, 0.8) has 0.8 + 0.8 = 1.6 > sqrt(2) -> False;
        AABB [0.6, 1.1] x [0.6, 1.1] has 0.6 + 0.6 = 1.2 <= sqrt(2) -> True.

[4] Stroke stations (`app/core/stroke_stations.py`)
    Line (0, 0) -> (30, 0) (L = 30, unit direction dx = 1, dz = 0), spacing = 6:
      offset = 0, default start = 6/2 = 3:
        s = 3, 9, 15, 21, 27 (next 33 > 30) -> 5 stations at (s, 0),
        heading = atan2(1, 0) = pi/2, ordinals 0..4.
      offset = 2, right: right normal (-dz, dx) = (0, 1) -> z = +2, yaw = pi/2.
      offset = 2, left:  left normal  (dz, -dx) = (0, -1) -> z = -2,
        yaw = pi/2 + pi = 3*pi/2.
      offset = 2, both:  2 per station (right then left) -> 10 instances,
        ordinals 0..9, z = +2, -2, +2, -2, ...
      start_m = 0: s = 0, 6, 12, 18, 24, 30 -> 6 stations.
    Corner (0, 0) -> (10, 0) -> (10, 10) (L = 20), spacing = 5, offset = 0:
      start = 2.5 -> s = 2.5, 7.5 on seg 0 (dx=1, dz=0, yaw=pi/2) -> (2.5,0), (7.5,0);
      s = 12.5, 17.5 on seg 1 (dx=0, dz=1, yaw=atan2(0,1)=0) -> (10,2.5), (10,7.5).
    Jitter = 1 at spacing = 6 on (0, 0) -> (30, 0):
      j_k in [-1, +1], so s_0 = 3 + j_0 in [2, 4] and every step s_k - s_{k-1}
      = 6 + j_k in [5, 7]; two calls with the same seed match identically.
    `yaw_mode = "random"`:
      yaw_i = i-th draw of `seeded_random(seed)()` * 2*pi, positions unchanged.
    FNV-1a 32-bit `seed_hash("abc")`:
      h0 = 2166136261
      'a' (97): ((2166136261 ^ 97) * 16777619) mod 2^32 = 3826002220
      'b' (98): ((3826002220 ^ 98) * 16777619) mod 2^32 = 1294271946
      'c' (99): ((1294271946 ^ 99) * 16777619) mod 2^32 = 440920331
      (matches `native/fixtures/scatter_reference.json` -> `seeds`).
      Digit sum of 440920331 is 4+4+0+9+2+0+3+3+1 = 26, 26 mod 3 = 2, so:
        variant_index("abc", 0, 3) = 2
        variant_index("abc", 1, 3) = 0
        variant_index("abc", 2, 3) = 1

[5] Shared test-vector parity
    Discover the vector set `scripts/smoke_stroke_styles.mjs` loads via
    `loadVectors('<name>')` -> `shared/test-vectors/<name>.json`, run every
    `fn == "strokeStations"` case that carries no `footprints` / `occluders` /
    `occupied`, and compare `x`, `z`, `yaw` (within 1e-9) and `variant` (or the
    expected exhaustion throw on the ending jitter draw).

[6] Along-stroke blocker boxes (`walk_blockers.along_boxes`)
    Stroke area (0, 0) -> (30, 0), width_m = 4, style = "straight";
    prop "Container" 6.0 x 2.4 m, spacing_m = 6, offset_m = 0, `blocks: True`:
      5 boxes at x = 3, 9, 15, 21, 27, z = 0, yaw_deg = 90.0 (degrees(pi/2)),
      half_w = 6.0 / 2 = 3.0, half_d = 2.4 / 2 = 1.2, src = "along",
      ids `<area>:0:0` .. `<area>:0:4`.
    Same row without `blocks` -> 0 boxes.

[7] Snapshot cache (`walk_blockers.snapshot`)
    - Empty world snapshot has shape `{"boxes": [], "barriers": [], "walk_bounds": None}` (§ A1.5).
    - Two back-to-back calls return the exact same dict object (`s1 is s2`).
    - `save_world_prop` bumps `world_props_generation` -> new object with the
      added box.
    - `prop_lib_token` 5 s TTL seam (`patch.object(scene_recipe.time, "monotonic", ...)`
      as in `scripts/smoke_prop_lib_token.py`): an external on-disk sidecar edit
      stays cached within 5 s and invalidates once the monotonic clock advances
      past 5 s.
    - Mid-read write race (`world_prop_boxes` hook): a write landing after
      `_snapshot_key()` capture never publishes the stale snapshot under the new
      generation.
"""

import atexit
import copy
import json
import math
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

STORAGE = Path(tempfile.mkdtemp(prefix="walk-blockers-smoke-"))
CLIPS = Path(tempfile.mkdtemp(prefix="walk-blockers-clips-"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)

from app.core import paths  # noqa: E402

paths.init(STORAGE)

from app.core import db  # noqa: E402

db.init_schema()

from app.core import props as prop_store  # noqa: E402
from app.core import scene_recipe  # noqa: E402
from app.core import stroke_stations as ss  # noqa: E402
from app.core import walk_blockers as wb  # noqa: E402
from app.core.map_layout_apply import seed_boundary, seeded_random  # noqa: E402
from app.models import terrain  # noqa: E402
from app.models import world_props as wp  # noqa: E402
from app.models.world import upsert_location  # noqa: E402
from app.routes.world import get_world_props_route  # noqa: E402

FAILURES = []
CHECKED = 0


def check(label: str, actual, expected) -> None:
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}: {actual!r}"
          + ("" if ok else f" != {expected!r}"))
    if not ok:
        FAILURES.append(label)


def check_close(label: str, actual: float, expected: float, eps: float = 1e-9) -> None:
    global CHECKED
    CHECKED += 1
    ok = isinstance(actual, (int, float)) and math.isfinite(actual) and abs(actual - expected) <= eps
    print(f"  {'ok  ' if ok else 'FAIL'} {label}: {actual!r}"
          + ("" if ok else f" != {expected!r} (eps={eps})"))
    if not ok:
        FAILURES.append(label)


def raises(label: str, fn) -> None:
    global CHECKED
    CHECKED += 1
    try:
        fn()
    except ValueError as exc:
        print(f"  ok   {label}: ValueError({exc})")
        return
    print(f"  FAIL {label}: no ValueError")
    FAILURES.append(label)


# ---------------------------------------------------------------------------
# [1] Sanitizers
# ---------------------------------------------------------------------------
print("\n[1] sanitizers")
CRATE = prop_store.create_prop(name="Crate", width_m=2.0, depth_m=1.0, height_m=1.0)["id"]

check("world_prop blocks absent -> None",
      wp.sanitize_world_prop({"prop_id": CRATE, "x": 0, "z": 0})["blocks"], None)
check("world_prop blocks None -> None",
      wp.sanitize_world_prop({"prop_id": CRATE, "x": 0, "z": 0, "blocks": None})["blocks"], None)
check("world_prop blocks True -> True",
      wp.sanitize_world_prop({"prop_id": CRATE, "x": 0, "z": 0, "blocks": True})["blocks"], True)
check("world_prop blocks False -> False",
      wp.sanitize_world_prop({"prop_id": CRATE, "x": 0, "z": 0, "blocks": False})["blocks"], False)
raises("world_prop blocks 'yes' -> ValueError",
       lambda: wp.sanitize_world_prop({"prop_id": CRATE, "x": 0, "z": 0, "blocks": "yes"}))
raises("world_prop blocks 1 -> ValueError",
       lambda: wp.sanitize_world_prop({"prop_id": CRATE, "x": 0, "z": 0, "blocks": 1}))

check("along blocks True kept",
      terrain._sanitize_along_entry({"spacing_m": 6, "blocks": True}).get("blocks"), True)
check("along blocks False omitted",
      "blocks" in terrain._sanitize_along_entry({"spacing_m": 6, "blocks": False}), False)
check("along blocks absent omitted",
      "blocks" in terrain._sanitize_along_entry({"spacing_m": 6}), False)
raises("along blocks 'yes' -> ValueError",
       lambda: terrain._sanitize_along_entry({"spacing_m": 6, "blocks": "yes"}))
raises("along blocks 1 -> ValueError",
       lambda: terrain._sanitize_along_entry({"spacing_m": 6, "blocks": 1}))
raises("along blocks True + reshuffle_min 60 -> ValueError",
       lambda: terrain._sanitize_along_entry({"spacing_m": 6, "blocks": True, "reshuffle_min": 60}))
check("along blocks False + reshuffle_min 60 allowed",
      terrain._sanitize_along_entry({"spacing_m": 6, "blocks": False, "reshuffle_min": 60}),
      {"spacing_m": 6.0, "offset_m": 0.0, "reshuffle_min": 60})


# ---------------------------------------------------------------------------
# [2] Prop "Crate" 2.0 x 1.0 at (10, 5), yaw 0
# ---------------------------------------------------------------------------
print("\n[2] world_prop_boxes + prop library flags")
check("prop_block_facts unknown -> {}", prop_store.prop_block_facts("nope"), {})
check("prop_block_facts defaults",
      prop_store.prop_block_facts(CRATE), {"blocks": False, "block_pad_m": 0.0})
rec0 = prop_store.get_prop(CRATE, read_only=True)
check("_prop_record emits blocks & block_pad_m",
      (rec0["blocks"], rec0["block_pad_m"]), (False, 0.0))

placed = wp.save_world_prop({"prop_id": CRATE, "x": 10.0, "z": 5.0, "yaw_deg": 0.0})
check("stored row carries blocks None", placed["blocks"], None)
check("library false + placement None -> 0 boxes", wb.world_prop_boxes(), [])
route0 = get_world_props_route()
check("route prop_blocks False + blocker_boxes []",
      (route0["world_props"][0]["prop_blocks"], route0["blocker_boxes"]), (False, []))

wp.save_world_prop({**placed, "blocks": True}, must_exist=True)
check("library false + placement True -> 1 box (1.0 / 0.5)",
      wb.world_prop_boxes(),
      [{"id": placed["id"], "src": "prop", "x": 10.0, "z": 5.0,
        "yaw_deg": 0.0, "half_w": 1.0, "half_d": 0.5}])

prop_store.update_prop(CRATE, {"blocks": True})
wp.save_world_prop({**placed, "blocks": None}, must_exist=True)
check("library true + placement None -> 1 box",
      wb.world_prop_boxes(),
      [{"id": placed["id"], "src": "prop", "x": 10.0, "z": 5.0,
        "yaw_deg": 0.0, "half_w": 1.0, "half_d": 0.5}])
route1 = get_world_props_route()
check("route prop_blocks True + 1 blocker_box",
      (route1["world_props"][0]["prop_blocks"], len(route1["blocker_boxes"])), (True, 1))

wp.save_world_prop({**placed, "blocks": False}, must_exist=True)
check("library true + placement False -> 0 boxes", wb.world_prop_boxes(), [])

# Bulk save round-trips blocks override too
wp.save_world_props_bulk(
    [{"id": placed["id"], "prop_id": CRATE, "x": 10.0, "z": 5.0,
      "yaw_deg": 0.0, "blocks": None,
      "updated_at": wp.world_prop_stamps()[placed["id"]]}],
    [],
)
check("bulk save restored blocks None", wp.list_world_props()[0]["blocks"], None)

prop_store.update_prop(CRATE, {"block_pad_m": 0.2})
check("block_pad_m +0.2 -> 1.2 / 0.7",
      [(b["half_w"], b["half_d"]) for b in wb.world_prop_boxes()], [(1.2, 0.7)])

prop_store.update_prop(CRATE, {"block_pad_m": -0.2})
check("block_pad_m -0.2 -> 0.8 / 0.3",
      [(b["half_w"], b["half_d"]) for b in wb.world_prop_boxes()], [(0.8, 0.3)])

sidecar_path = prop_store._sidecar_path(CRATE)
before_bytes = sidecar_path.read_text(encoding="utf-8")
raises("block_pad_m 0.6 refused (not clamped)",
       lambda: prop_store.update_prop(CRATE, {"block_pad_m": 0.6}))
raises("block_pad_m -0.25 refused (not clamped)",
       lambda: prop_store.update_prop(CRATE, {"block_pad_m": -0.25}))
check("refused block_pad_m leaves sidecar byte-identical",
      sidecar_path.read_text(encoding="utf-8"), before_bytes)

prop_store.update_prop(CRATE, {"block_pad_m": None})
check("block_pad_m None removes sidecar key",
      "block_pad_m" in prop_store.read_sidecar(CRATE, read_only=True), False)
check("reset block_pad_m -> 1.0 / 0.5",
      [(b["half_w"], b["half_d"]) for b in wb.world_prop_boxes()], [(1.0, 0.5)])

# Same placement inside a location outline (10 m square around (10, 5))
upsert_location(
    {"id": "loc_demo_yard", "name": "Demo Yard", "pos_x": 10.0, "pos_z": 5.0,
     "yaw_deg": 0.0, "map3d": {"boundary": seed_boundary()}},
    sync_world=False,
)
check("scatter prop_boxes omits placement inside location", wp.prop_boxes(), [])
check("blocker box remains inside location boundary",
      len(wb.world_prop_boxes()), 1)

# Non-positive half-extent omission: width 0.3 -> half 0.15 + (-0.2) = -0.05 <= 0
THIN = prop_store.create_prop(name="Thin", width_m=0.3, depth_m=1.0, height_m=1.0)["id"]
prop_store.update_prop(THIN, {"blocks": True, "block_pad_m": -0.2})
thin_wp = wp.save_world_prop({"prop_id": THIN, "x": 40.0, "z": 40.0})
check("box with half_w <= 0 is omitted",
      any(b["id"] == thin_wp["id"] for b in wb.world_prop_boxes()), False)
wp.delete_world_prop(thin_wp["id"])
wp.delete_world_prop(placed["id"])


# ---------------------------------------------------------------------------
# [3] Pure geometry
# ---------------------------------------------------------------------------
print("\n[3] geometry")
BOX0 = {"id": "b0", "src": "prop", "x": 10.0, "z": 5.0,
        "yaw_deg": 0.0, "half_w": 1.0, "half_d": 0.5}
BOX90 = {**BOX0, "yaw_deg": 90.0}

check("box_corners yaw 0",
      wb.box_corners(BOX0),
      [(9.0, 4.5), (11.0, 4.5), (11.0, 5.5), (9.0, 5.5)])
check("yaw 0: (10.9, 5.4) inside", wb.point_in_box(BOX0, 10.9, 5.4), True)
check("yaw 0: (11.1, 5.0) outside", wb.point_in_box(BOX0, 11.1, 5.0), False)
check("yaw 90: (10.4, 5.9) inside", wb.point_in_box(BOX90, 10.4, 5.9), True)
check("yaw 90: (10.9, 5.0) outside", wb.point_in_box(BOX90, 10.9, 5.0), False)

check("segment (8,5)->(12,5) hits", wb.segment_hits_box(8.0, 5.0, 12.0, 5.0, BOX0), True)
check("segment (8,6)->(12,6) misses", wb.segment_hits_box(8.0, 6.0, 12.0, 6.0, BOX0), False)
check("segment (8,6)->(12,6) with inflate 0.6 hits",
      wb.segment_hits_box(8.0, 6.0, 12.0, 6.0, BOX0, inflate=0.6), True)

check("box_hits_aabb overlap", wb.box_hits_aabb(BOX0, 10.5, 5.2, 12.0, 6.0), True)
check("box_hits_aabb separated", wb.box_hits_aabb(BOX0, 11.2, 4.5, 12.0, 5.5), False)
check("box_hits_aabb separated until inflated",
      wb.box_hits_aabb(BOX0, 11.2, 4.5, 12.0, 5.5, inflate=0.25), True)
DIAMOND = {"id": "d45", "src": "prop", "x": 0.0, "z": 0.0,
           "yaw_deg": 45.0, "half_w": 1.0, "half_d": 1.0}
check("box_hits_aabb 45 deg corner gap (SAT)",
      wb.box_hits_aabb(DIAMOND, 0.8, 0.8, 1.3, 1.3), False)
check("box_hits_aabb 45 deg corner touch",
      wb.box_hits_aabb(DIAMOND, 0.6, 0.6, 1.1, 1.1), True)


# ---------------------------------------------------------------------------
# [4] Stroke stations
# ---------------------------------------------------------------------------
print("\n[4] stroke_stations")
LINE30 = [(0.0, 0.0), (30.0, 0.0)]
st_mid = ss.stroke_stations(LINE30, spacing_m=6.0, offset_m=0.0, seed="s")
check("5 stations at s = 3, 9, 15, 21, 27",
      [(p["x"], p["z"], p["ordinal"]) for p in st_mid],
      [(3.0, 0.0, 0), (9.0, 0.0, 1), (15.0, 0.0, 2), (21.0, 0.0, 3), (27.0, 0.0, 4)])
for idx, p in enumerate(st_mid):
    check_close(f"station {idx} yaw == pi/2", p["yaw"], math.pi / 2.0)

st_right = ss.stroke_stations(LINE30, spacing_m=6.0, offset_m=2.0, seed="s")
check("offset 2 right -> z = +2", [p["z"] for p in st_right], [2.0] * 5)
check_close("offset 2 right yaw == pi/2", st_right[0]["yaw"], math.pi / 2.0)

st_left = ss.stroke_stations(LINE30, spacing_m=6.0, offset_m=2.0, seed="s", side="left")
check("offset 2 left -> z = -2", [p["z"] for p in st_left], [-2.0] * 5)
check_close("offset 2 left yaw == 3*pi/2", st_left[0]["yaw"], 1.5 * math.pi)

st_both = ss.stroke_stations(LINE30, spacing_m=6.0, offset_m=2.0, seed="s", side="both")
check("both -> 10 instances, ordinals 0..9",
      [p["ordinal"] for p in st_both], list(range(10)))
check("both -> alternating right/left z",
      [p["z"] for p in st_both], [2.0, -2.0] * 5)

st_zero = ss.stroke_stations(LINE30, spacing_m=6.0, offset_m=0.0, seed="s", start_m=0.0)
check("start_m 0 -> 6 stations at 0..30",
      [p["x"] for p in st_zero], [0.0, 6.0, 12.0, 18.0, 24.0, 30.0])

BEND = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)]
st_bend = ss.stroke_stations(BEND, spacing_m=5.0, offset_m=0.0, seed="s")
check("corner positions",
      [(p["x"], p["z"]) for p in st_bend],
      [(2.5, 0.0), (7.5, 0.0), (10.0, 2.5), (10.0, 7.5)])
for idx, want_yaw in enumerate((math.pi / 2.0, math.pi / 2.0, 0.0, 0.0)):
    check_close(f"corner station {idx} yaw", st_bend[idx]["yaw"], want_yaw)

jit1 = ss.stroke_stations(LINE30, spacing_m=6.0, offset_m=0.0, seed="jit-seed", jitter_m=1.0)
jit2 = ss.stroke_stations(LINE30, spacing_m=6.0, offset_m=0.0, seed="jit-seed", jitter_m=1.0)
check("jitter deterministic across two runs", jit1, jit2)
check("jitter s_0 in [2, 4]", 2.0 <= jit1[0]["x"] <= 4.0, True)
check("jitter diffs in [5, 7]",
      all(5.0 - 1e-9 <= jit1[i]["x"] - jit1[i - 1]["x"] <= 7.0 + 1e-9
          for i in range(1, len(jit1))),
      True)

rnd_seed = "terrain:along:test:0"
st_rnd = ss.stroke_stations(LINE30, spacing_m=6.0, offset_m=0.0, seed=rnd_seed, yaw_mode="random")
ref_rng = seeded_random(rnd_seed)
for idx, p in enumerate(st_rnd):
    check_close(f"random yaw draw {idx}", p["yaw"], ref_rng() * 2.0 * math.pi)

check("seed_hash('abc') == 440920331", ss.seed_hash("abc"), 440920331)
check("variant_index('abc', 0..2, 3)",
      [ss.variant_index("abc", k, 3) for k in (0, 1, 2)], [2, 0, 1])


# ---------------------------------------------------------------------------
# [5] Parity with shared test vectors loaded by smoke_stroke_styles.mjs
# ---------------------------------------------------------------------------
print("\n[5] vector parity")
mjs_text = (REPO / "scripts" / "smoke_stroke_styles.mjs").read_text(encoding="utf-8")
m_vec = re.search(r"loadVectors\(\s*['\"]([a-z0-9_]+)['\"]\s*\)", mjs_text)
assert m_vec is not None, "loadVectors(...) not found in smoke_stroke_styles.mjs"
vector_file = REPO / "shared" / "test-vectors" / f"{m_vec.group(1)}.json"
vector_data = json.loads(vector_file.read_text(encoding="utf-8"))
fixtures = vector_data.get("fixtures") or {}


def _resolve_vector_arg(val):
    if isinstance(val, list):
        return [_resolve_vector_arg(v) for v in val]
    if isinstance(val, dict):
        if "$fixture" in val:
            base = copy.deepcopy(fixtures[val["$fixture"]])
            if "$with" in val:
                base = {**base, **copy.deepcopy(val["$with"])}
            return _decode_specials(base)
        return {k: _resolve_vector_arg(v) for k, v in val.items()}
    return _decode_specials(val)


def _decode_specials(val):
    if val == "$NaN":
        return float("nan")
    if val == "$Infinity":
        return float("inf")
    if val == "$-Infinity":
        return float("-inf")
    if val == "$undefined":
        return None
    if isinstance(val, list):
        return [_decode_specials(v) for v in val]
    if isinstance(val, dict):
        return {k: _decode_specials(v) for k, v in val.items()}
    return val


def _finite_stream(values):
    it = iter(values)

    def draw():
        try:
            return float(next(it))
        except StopIteration:
            raise RuntimeError("row RNG stream exhausted")

    return draw


parity_cases = 0
for case in vector_data["cases"]:
    if case.get("fn") != "strokeStations":
        continue
    opts = _resolve_vector_arg(case["args"][0])
    if any(k in opts and opts[k] is not None
           for k in ("footprints", "occluders", "occupied")):
        continue
    parity_cases += 1
    kwargs = {
        "spacing_m": opts.get("spacingM"),
        "offset_m": opts.get("offsetM"),
        "seed": opts.get("seed", ""),
        "side": opts.get("side"),
        "yaw_deg": opts.get("yawDeg"),
        "yaw_mode": opts.get("yawMode"),
        "start_m": opts.get("startM"),
        "jitter_m": opts.get("jitterM"),
        "variant_count": opts.get("variantCount"),
        "variant": opts.get("variant"),
    }
    if "maxPoints" in opts and opts["maxPoints"] is not None:
        kwargs["max_points"] = opts["maxPoints"]
    if isinstance(opts.get("jitterRng"), list):
        kwargs["jitter_rng"] = _finite_stream(opts["jitterRng"])
    expect = case["expect"]
    eps = float(case.get("eps", 1e-9))
    label = f"vector {case['label']}"
    if isinstance(expect, dict) and expect.get("$throws") is True:
        CHECKED += 1
        try:
            ss.stroke_stations(opts.get("line"), **kwargs)
            print(f"  FAIL {label}: expected exhaustion throw")
            FAILURES.append(label)
        except RuntimeError:
            print(f"  ok   {label}: threw on exhausted jitter stream")
        continue
    actual = ss.stroke_stations(opts.get("line"), **kwargs)
    if len(actual) != len(expect):
        check(f"{label} length", len(actual), len(expect))
        continue
    case_ok = True
    for idx, (got_pt, exp_pt) in enumerate(zip(actual, expect)):
        if (abs(got_pt["x"] - exp_pt["x"]) > eps
                or abs(got_pt["z"] - exp_pt["z"]) > eps
                or abs(got_pt["yaw"] - exp_pt["yaw"]) > eps
                or ("variant" in got_pt) != ("variant" in exp_pt)
                or got_pt.get("variant") != exp_pt.get("variant")):
            case_ok = False
            break
    CHECKED += 1
    print(f"  {'ok  ' if case_ok else 'FAIL'} {label} ({len(actual)} stations)")
    if not case_ok:
        FAILURES.append(label)

print(f"  checked {parity_cases} strokeStations parity cases from {vector_file.relative_to(REPO)}")
check("at least 1 parity case checked", parity_cases >= 1, True)


# ---------------------------------------------------------------------------
# [6] along_boxes
# ---------------------------------------------------------------------------
print("\n[6] along_boxes")
CONTAINER = prop_store.create_prop(
    name="Container", width_m=6.0, depth_m=2.4, height_m=2.6
)["id"]
CONTAINER_URL = f"/assets/props/{CONTAINER}/model"
stroke_area = terrain.save_area({
    "id": "ta_containers",
    "kind": "grass",
    "polygon": [[0, -2], [30, -2], [30, 2], [0, 2]],
    "meta": {
        "stroke": {
            "points": [[0, 0], [30, 0]],
            "width_m": 4,
            "style": "straight",
            "along": [{
                "model": CONTAINER_URL,
                "spacing_m": 6,
                "offset_m": 0,
                "blocks": True,
            }],
        }
    },
})
aid = stroke_area["id"]
ab = wb.along_boxes()
check("5 along boxes",
      ab,
      [
          {"id": f"{aid}:0:{k}", "src": "along", "x": float(x), "z": 0.0,
           "yaw_deg": 90.0, "half_w": 3.0, "half_d": 1.2}
          for k, x in enumerate((3, 9, 15, 21, 27))
      ])
check("GET /world/world-props blocker_boxes excludes along boxes",
      get_world_props_route()["blocker_boxes"], [])

terrain.save_area({
    **stroke_area,
    "meta": {
        "stroke": {
            "points": [[0, 0], [30, 0]],
            "width_m": 4,
            "style": "straight",
            "along": [{
                "model": CONTAINER_URL,
                "spacing_m": 6,
                "offset_m": 0,
            }],
        }
    },
}, must_exist=True)
check("same along row without blocks -> 0 boxes", wb.along_boxes(), [])
terrain.delete_area(aid)


# ---------------------------------------------------------------------------
# [7] Snapshot cache + prop_lib_token 5 s TTL + race hook
# ---------------------------------------------------------------------------
print("\n[7] snapshot cache")
s1 = wb.snapshot()
s2 = wb.snapshot()
check("snapshot() returns identical cached object twice", s1 is s2, True)
check("initial snapshot empty", s1,
      {"boxes": [], "barriers": [], "walk_bounds": None})

p_cache = wp.save_world_prop({"prop_id": CRATE, "x": 1.0, "z": 2.0})
s3 = wb.snapshot()
check("save_world_prop invalidates snapshot", s3 is not s1, True)
check("new snapshot holds the new box",
      [b["id"] for b in s3["boxes"]], [p_cache["id"]])

# 5 s TTL seam on `scene_recipe.prop_lib_token` (as in smoke_prop_lib_token.py):
# touch sidecar.json directly on disk without `_write_sidecar`, so only the TTL
# expiry re-stats the directory.
clock = [100.0]
with patch.object(scene_recipe.time, "monotonic", side_effect=lambda: clock[0]):
    scene_recipe.invalidate_prop_lib_token()
    s_warm = wb.snapshot()
    check("warm box half_w before disk edit", s_warm["boxes"][0]["half_w"], 1.0)

    raw_meta = json.loads(sidecar_path.read_text(encoding="utf-8"))
    raw_meta["block_pad_m"] = 0.25
    sidecar_path.write_text(
        json.dumps(raw_meta, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    clock[0] += 1.0
    check("within 5 s TTL, cached object is reused", wb.snapshot() is s_warm, True)

    clock[0] += 4.01
    s_expired = wb.snapshot()
    check("after 5 s TTL, prop_lib_token re-stats and rebuilds snapshot",
          s_expired is not s_warm, True)
    check("rebuilt box reflects on-disk block_pad_m 0.25",
          s_expired["boxes"][0]["half_w"], 1.25)

# Race hook: a write committing after `_snapshot_key()` capture and before cache
# publication must never poison the newer generation.
wb._cache = (None, {"boxes": [], "barriers": [], "walk_bounds": None})
real_world_prop_boxes = wb.world_prop_boxes
pending_write = [True]


def _read_then_write():
    boxes = real_world_prop_boxes()
    if pending_write:
        pending_write.pop()
        wp.save_world_prop({**p_cache, "x": 99.0}, must_exist=True)
    return boxes


with patch.object(wb, "world_prop_boxes", side_effect=_read_then_write):
    stale_snap = wb.snapshot()
check("race hook ran and returned pre-write x", stale_snap["boxes"][0]["x"], 1.0)
check("stale snapshot was NOT stored under new key",
      wb._cache[0] != wb._snapshot_key(), True)
check("subsequent snapshot() reads fresh post-write x",
      wb.snapshot()["boxes"][0]["x"], 99.0)


print(f"\n{CHECKED} checks, {len(FAILURES)} failed")
if FAILURES:
    for f in FAILURES:
        print(f"  - {f}")
    sys.exit(1)
print("smoke_walk_blockers: OK")
