#!/usr/bin/env python3
"""Smoke run for overlay terrain kinds, barriers and walk_bounds (Harte Grenzen, B2).

Usage:
    ./.venv/bin/python -m scripts.smoke_terrain_overlay

Runs against a throwaway storage directory (`paths.init` before any world-DB
import) and an empty `ANIMATION_CLIPS_DIR`; no server, no LLM. Every expected
value below is derived BY HAND from the specification — never recorded from an
implementation run.

HAND-DERIVED EXPECTATIONS
-------------------------

Fixture geometry:
  - Unpainted default ground: `"grass"` (passable = True, speed_factor = 1.0).
  - Ground area S (`"sand"`, passable = True, speed_factor = 0.85):
    axis-aligned square `[[0, 0], [20, 0], [20, 20], [0, 20]]`, z_order = 0.
  - Barrier area B (`"barrier"`, passable = False, speed_factor = 0.0,
    `meta.overlay = True`): straight stroke `(0, 10) -> (20, 10)`,
    `width_m = 0.3`, `z_order = 1`, widened through
    `map_layout_apply.stroke_to_polygon([[0, 10], [20, 10]], 0.3)`.

  Band-end rule of `stroke_to_polygon` (`app/core/map_layout_apply.py:377-450`):
    Segment direction `(dx, dz) = (20, 0)`, length `L = 20`:
      unit side-A normal `nA = (dz/L, -dx/L) = (0, -1)`
      unit side-B normal `nB = -nA = (0, +1)`
      half-width `off = width_m / 2 = 0.3 / 2 = 0.15`
    Caps are FLAT (butt caps): `build_side` offsets `line[0]` and `line[-1]`
    purely along `+/- off * nrm` without extending past the endpoints along the
    tangent, then concatenates side A forward with side B reversed and rounds
    each coordinate to 2 decimals (`_round2`):
      side A (+1): (0, 10 - 0.15) = (0.0, 9.85) -> (20.0, 9.85)
      side B (-1, reversed): (20, 10 + 0.15) = (20.0, 10.15) -> (0.0, 10.15)
    => stored polygon `[[0.0, 9.85], [20.0, 9.85], [20.0, 10.15], [0.0, 10.15]]`
       (4 points, x in {0.0, 20.0}, z in {9.85, 10.15}).

[1] Type sanitizer (`terrain_types.sanitize_type`) & seed catalog
    - `meta.overlay: 1`   -> `meta == {"overlay": True}`
    - `meta.overlay: 0`   -> `"overlay"` omitted (`meta == {}`)
    - `meta.applies_inside_places: True` without overlay -> ValueError
    - `meta.applies_inside_places: "yes"` with overlay   -> ValueError
    - `meta.overlay: True` + `meta.water: True`          -> ValueError
    - `meta.overlay: True` + `surface: "sand"`           -> ValueError
    - Shipped `shared/terrain/types.json` holds `"barrier"` with
      `passable == False`, `speed_factor == 0.0`, `meta == {"overlay": True}`,
      and no `"surface"` key.

[2] Area sanitizer (`terrain.sanitize_area`)
    - `meta.applies_inside_places: True` on B (`"barrier"`, overlay) -> kept True;
      `False` on B -> kept False; absent -> no key.
    - `meta.applies_inside_places: True` (or `False`) on S (`"sand"`, ground) ->
      ValueError("applies_inside_places belongs to areas of an overlay kind").
    - `meta.applies_inside_places: "yes"` (or `1`) on B -> ValueError.

[3] Point queries (`terrain_query`)
    - `(10, 10)` lies inside S ([0..20] x [0..20]) and inside B ([0..20] x [9.85..10.15]):
        `kind_at(10, 10)`       == `"sand"`  (overlay skipped for ground kind)
        `entry_at(10, 10)[0]`   == `"sand"`
        `passability_at(10, 10)` == `(False, 0.0)` (overlay wins for walking)
    - `(10, 10.14)` has `9.85 <= 10.14 <= 10.15` -> inside B -> `(False, 0.0)`.
    - `(10, 10.2)` has `10.2 > 10.15` -> outside B, inside S -> `(True, 0.85)`.
    - `(30, 30)` lies outside S and B -> default `"grass"` -> `(True, 1.0)`.
    - Move B to `z_order = -1` (painted UNDER S at `z_order = 0`):
        `passability_at(10, 10)` stays `(False, 0.0)` and `kind_at(10, 10)` stays
        `"sand"` (overlay rule: any containing overlay beats ground regardless of
        ground z_order); then restore B to `z_order = 1`.
    - World type `"slow"` (`overlay: True, passable: True, speed_factor: 0.5`),
      area `(0,0)-(5,5)` at `z_order = 2`:
        at `(2, 2)`: `passability_at(2, 2)` == `(True, 0.5)`,
                     `kind_at(2, 2)` == `"sand"`.
    - `AreaIndex(areas)` WITHOUT `overlay_kinds` (empty default, DB-free):
        at `(10, 10)` (topmost area in list is B at z_order 1):
        `kind_at(10, 10)` == `"barrier"` and `walk_kind_at(10, 10)` == `"barrier"`.
    - `AreaIndex(areas, overlay_kinds={"barrier", "slow"})`:
        `kind_at(10, 10)` == `"sand"`, `walk_kind_at(10, 10)` == `"barrier"`.
    - `POST /play/pos` wilderness gate (`avatar_position.judge_report` at `(10, 10)`
      for English character `"probe_walker"`): `walk_entry_at` names `"barrier"`
      (`"Barrier"`), so the 409 `"impassable"` message reads
      `"You cannot walk there — that is Barrier."` (never `"Sand"`) and the info
      log records `"on barrier"`.

[4] Layer cut / heightfield / water bake (`terrain_layers`, `heightfield`,
    `scene_recipe`)
    - `layers_sig()` before and after saving B is identical.
    - `world_model().layers` lists `["grass", "sand"]` — neither `"barrier"` nor
      `"slow"` appears.
    - `terrain.terrain_sig()` before and after saving B differs.
    - Relief meadow M (`"grass"`, (100,100)-(140,140), `relief_amplitude_m = 1.0`,
      `relief_wave_m = 16.0`): painting barrier `B_rel` (108,108)-(132,132) over
      M leaves `models.heightfield.height_sig()`, `heightfield.relief_inputs`
      (1 entry: M, no flat eraser) and `heightfield.world_model().final(116, 116)`
      unchanged.
    - Water lake W (`"water"`, (200,200)-(260,260), `water_level = 0.0`,
      `water_depth_m = 2.0`, `shore_ramp_m = 0.0`, so `final(230, 230) = -2.0`
      and `water_at(230, 230)[0] = 0.0`): painting barrier `B_wat`
      (220,220)-(240,240) over W leaves `height_sig()`, `water_areas_covered`
      (`covers == []`), `scene_recipe._painted_waters()` (`covers == []`), and
      the carved bed `-2.0` / wet mirror `0.0` at `(230, 230)` unchanged.
    - World type `"gravel_band"` toggled between ground and `meta.overlay = True`
      with a relief-carrying painted band `(300,300)-(320,304)`
      (`relief_amplitude_m = 0.8`, `relief_wave_m = 12.0`):
        * with `"gravel_band"` registered as ground, before painting the band:
          `(hsig_without, lsig_without)`;
        * after painting the band as a ground type: `(hsig_with, lsig_with)` both
          differ from `(hsig_without, lsig_without)`;
        * flipping `"gravel_band"` to `meta: {"overlay": True}` filters the band
          out of `ground_areas`, so `height_sig()` jumps back to `hsig_without`
          and `layers_sig()` jumps back to `lsig_without` (exact equality);
        * flipping `"gravel_band"` back to ground (`meta: {}`) restores
          `height_sig() == hsig_with` and `layers_sig() == lsig_with` (exact).

[5] Barriers (`walk_blockers.snapshot()["barriers"]`)
    - Contains exactly one entry (for B): `kind == "barrier"`,
      `inside_places == False`, `polygon == [[0.0, 9.85], [20.0, 9.85],
      [20.0, 10.15], [0.0, 10.15]]`; `"slow"` (passable = True) is omitted.
    - Area `meta.applies_inside_places = True` -> `inside_places == True`.
    - World override of `"barrier"` with `meta.applies_inside_places = True` and
      area without the key -> `inside_places == True`.
    - Same world override + area `meta.applies_inside_places = False` ->
      `inside_places == False`.

[6] Outer world ring (`walk_bounds`)
    - Initial state: `get_walk_bounds()` is None, `snapshot()["walk_bounds"]` is
      None, `s0 = terrain.terrain_sig()`.
    - `set_walk_bounds([[0,0],[30,0],[30,30],[0,30]])` stores float pairs
      `[[0.0, 0.0], [30.0, 0.0], [30.0, 30.0], [0.0, 30.0]]`; signature != `s0`.
    - With repeated closing point `[[0,0],[30,0],[30,30],[0,30],[0,0]]` -> same
      4 points stored.
    - Invalid rings each raise `ValueError` and leave the stored 4-point square
      untouched:
        * 2 points `[[0,0],[10,0]]`
        * bow-tie self-intersection `[[0,0],[10,10],[10,0],[0,10]]`
        * out-of-range coordinate `1e9` `[[0,0],[1e9,0],[0,10]]`
        * three collinear points `[[0,0],[10,10],[20,20]]` (shoelace area = 0)
        * boolean coordinate `[[True,0],[10,0],[10,10]]`
        * repeated consecutive points (exact `[[0,0],[10,0],[10,0],[10,10],[0,10]]`,
          after 2-decimal rounding `[[0,0],[10,0],[10.004,-0.004],[10,10],[0,10]]`,
          and double ring closure `[[0,0],[10,0],[10,10],[0,10],[0,0],[0,0]]`) ->
          `ValueError("walk_bounds has repeated consecutive points")`
    - `set_walk_bounds(None)` clears back to None and restores
      `terrain.terrain_sig() == s0` (identical basis => identical hash).

[7] Terrain payload (`GET /play/terrain`) & cache-key projection
    - Direct call to `get_terrain_route(user=None)` returns `"blockers"` with
      exact key set `{"boxes", "barriers", "walk_bounds"}`.
    - `blockers["boxes"] == walk_blockers.snapshot()["boxes"]`,
      `blockers["barriers"] == walk_blockers.snapshot()["barriers"]`,
      `blockers["walk_bounds"] == walk_blockers.snapshot()["walk_bounds"]`.
    - Mutating the returned `blockers` dict, its lists and inner polygon/box
      coordinates leaves `walk_blockers.snapshot()` unchanged (deep copy).
    - `terrain._blocker_key_from_sig_key(terrain._terrain_sig_key()) ==
      walk_blockers._snapshot_key()` with pairwise-distinct generation counters.
"""

import atexit
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_terrain_overlay_"))
CLIPS = Path(tempfile.mkdtemp(prefix="smoke_terrain_overlay_clips_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)
atexit.register(shutil.rmtree, CLIPS, ignore_errors=True)

from app.core import paths  # noqa: E402

paths.init(STORAGE)

from fastapi import HTTPException  # noqa: E402
from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import heightfield as hf  # noqa: E402
from app.core import map_layout_apply as mla  # noqa: E402
from app.core import props as prop_store  # noqa: E402
from app.core import scene_recipe  # noqa: E402
from app.core import terrain_layers  # noqa: E402
from app.core import terrain_query  # noqa: E402
from app.core import terrain_types as tt  # noqa: E402
from app.core import walk_blockers as wb  # noqa: E402
from app.models import heightfield as hf_store  # noqa: E402
from app.models import terrain  # noqa: E402
from app.models import world_props as wp  # noqa: E402
from app.models.character import save_character_profile  # noqa: E402
from app.core import avatar_position  # noqa: E402
from app.routes.play import get_terrain_route  # noqa: E402
from app.routes.world import (  # noqa: E402
    _put_walk_bounds_route_sync,
    get_walk_bounds_route,
)

CHECKED = 0
FAILURES = []


def check(label: str, actual, expected) -> None:
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"  (got {actual!r}, expected {expected!r})")
    )
    if not ok:
        FAILURES.append(label)


def check_raises(label: str, exc_type, fn) -> None:
    global CHECKED
    CHECKED += 1
    try:
        res = fn()
    except exc_type:
        print(f"  ok   {label}")
        return
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL {label}  (raised {type(exc).__name__}: {exc})")
        FAILURES.append(label)
        return
    print(f"  FAIL {label}  (did not raise, returned {res!r})")
    FAILURES.append(label)


# ---------------------------------------------------------------------------
# [1] Type sanitizer + seed catalog + pure helpers
# ---------------------------------------------------------------------------
print("[1] type sanitizer & seed catalog")
check(
    "meta.overlay: 1 -> True",
    tt.sanitize_type({"kind": "ov", "meta": {"overlay": 1}})["meta"],
    {"overlay": True},
)
check(
    "meta.overlay: 0 -> key omitted",
    tt.sanitize_type({"kind": "ov", "meta": {"overlay": 0}})["meta"],
    {},
)
check(
    "overlay + applies_inside_places: True -> stored",
    tt.sanitize_type(
        {"kind": "ov", "meta": {"overlay": True, "applies_inside_places": True}}
    )["meta"],
    {"overlay": True, "applies_inside_places": True},
)
check(
    "overlay + applies_inside_places: False -> key omitted",
    tt.sanitize_type(
        {"kind": "ov", "meta": {"overlay": True, "applies_inside_places": False}}
    )["meta"],
    {"overlay": True},
)
check_raises(
    "applies_inside_places: True without overlay -> ValueError",
    ValueError,
    lambda: tt.sanitize_type(
        {"kind": "ov", "meta": {"applies_inside_places": True}}
    ),
)
check_raises(
    "applies_inside_places: False without overlay -> ValueError",
    ValueError,
    lambda: tt.sanitize_type(
        {"kind": "ov", "meta": {"applies_inside_places": False}}
    ),
)
check_raises(
    "applies_inside_places non-bool -> ValueError",
    ValueError,
    lambda: tt.sanitize_type(
        {"kind": "ov", "meta": {"overlay": True, "applies_inside_places": "yes"}}
    ),
)
check_raises(
    "overlay + meta.water: True -> ValueError",
    ValueError,
    lambda: tt.sanitize_type(
        {"kind": "ov", "meta": {"overlay": True, "water": True}}
    ),
)
check_raises(
    "overlay + surface: 'sand' -> ValueError",
    ValueError,
    lambda: tt.sanitize_type(
        {"kind": "ov", "surface": "sand", "meta": {"overlay": True}}
    ),
)

cat0 = tt.effective_catalog()
check("seed catalog contains 'barrier'", "barrier" in cat0, True)
check("seed barrier passable False", cat0["barrier"]["passable"], False)
check("seed barrier speed_factor 0.0", cat0["barrier"]["speed_factor"], 0.0)
check("seed barrier meta.overlay True", cat0["barrier"]["meta"], {"overlay": True})
check("seed barrier carries no surface", "surface" in cat0["barrier"], False)
check("is_overlay(barrier)", tt.is_overlay(cat0["barrier"]), True)
check("is_overlay(sand)", tt.is_overlay(cat0["sand"]), False)
check("overlay_kinds_of(seed)", tt.overlay_kinds_of(cat0), frozenset({"barrier"}))
check(
    "ground_areas keeps ground and unknown kinds, drops overlays",
    [
        a["id"]
        for a in tt.ground_areas(
            [
                {"id": "a_sand", "kind": "sand"},
                {"id": "a_bar", "kind": "barrier"},
                {"id": "a_missing", "kind": "deleted_kind"},
            ],
            cat0,
        )
    ],
    ["a_sand", "a_missing"],
)


# ---------------------------------------------------------------------------
# Seed S (sand) and B (barrier stroke), capturing pre-B signatures for [4]
# ---------------------------------------------------------------------------
S = terrain.save_area({
    "id": "ta_sand",
    "kind": "sand",
    "polygon": [[0, 0], [20, 0], [20, 20], [0, 20]],
    "z_order": 0,
})
lsig_before_b = terrain_layers.layers_sig()
tsig_before_b = terrain.terrain_sig()

B_POLY = mla.stroke_to_polygon([[0, 10], [20, 10]], 0.3)
EXPECTED_B_POLY = [[0.0, 9.85], [20.0, 9.85], [20.0, 10.15], [0.0, 10.15]]
check("stroke_to_polygon flat-cap band", B_POLY, EXPECTED_B_POLY)

B = terrain.save_area({
    "id": "ta_barrier",
    "kind": "barrier",
    "polygon": B_POLY,
    "z_order": 1,
    "meta": {
        "stroke": {
            "points": [[0, 10], [20, 10]],
            "width_m": 0.3,
            "style": "straight",
        }
    },
})
lsig_after_b = terrain_layers.layers_sig()
tsig_after_b = terrain.terrain_sig()


# ---------------------------------------------------------------------------
# [2] Area sanitizer
# ---------------------------------------------------------------------------
print("\n[2] area sanitizer")
check(
    "applies_inside_places: True kept on barrier area",
    terrain.sanitize_area({
        "kind": "barrier",
        "polygon": EXPECTED_B_POLY,
        "meta": {"applies_inside_places": True},
    })["meta"],
    {"applies_inside_places": True},
)
check(
    "applies_inside_places: False kept on barrier area",
    terrain.sanitize_area({
        "kind": "barrier",
        "polygon": EXPECTED_B_POLY,
        "meta": {"applies_inside_places": False},
    })["meta"],
    {"applies_inside_places": False},
)
check_raises(
    "applies_inside_places: True on sand area -> ValueError",
    ValueError,
    lambda: terrain.sanitize_area({
        "kind": "sand",
        "polygon": S["polygon"],
        "meta": {"applies_inside_places": True},
    }),
)
check_raises(
    "applies_inside_places: 'yes' on barrier area -> ValueError",
    ValueError,
    lambda: terrain.sanitize_area({
        "kind": "barrier",
        "polygon": EXPECTED_B_POLY,
        "meta": {"applies_inside_places": "yes"},
    }),
)
check_raises(
    "applies_inside_places: 1 on barrier area -> ValueError",
    ValueError,
    lambda: terrain.sanitize_area({
        "kind": "barrier",
        "polygon": EXPECTED_B_POLY,
        "meta": {"applies_inside_places": 1},
    }),
)


# ---------------------------------------------------------------------------
# [3] Point queries & AreaIndex
# ---------------------------------------------------------------------------
print("\n[3] point queries & AreaIndex")
check("kind_at(10, 10) == 'sand'", terrain_query.kind_at(10, 10), "sand")
check("entry_at(10, 10)[0] == 'sand'", terrain_query.entry_at(10, 10)[0], "sand")
check(
    "walk_entry_at(10, 10)[0] == 'barrier'",
    terrain_query.walk_entry_at(10, 10)[0],
    "barrier",
)
check(
    "passability_at(10, 10) == (False, 0.0)",
    terrain_query.passability_at(10, 10),
    (False, 0.0),
)
check(
    "passability_at(10, 10.14) == (False, 0.0)",
    terrain_query.passability_at(10, 10.14),
    (False, 0.0),
)
check(
    "passability_at(10, 10.2) == (True, 0.85)",
    terrain_query.passability_at(10, 10.2),
    (True, 0.85),
)
check(
    "passability_at(30, 30) == (True, 1.0)",
    terrain_query.passability_at(30, 30),
    (True, 1.0),
)

# Paint B UNDER S (z_order = -1 < 0): overlay still governs walking.
terrain.save_area({**B, "z_order": -1}, must_exist=True)
check(
    "B at z_order -1 (under S): passability_at(10, 10) stays (False, 0.0)",
    terrain_query.passability_at(10, 10),
    (False, 0.0),
)
check(
    "B at z_order -1 (under S): kind_at(10, 10) stays 'sand'",
    terrain_query.kind_at(10, 10),
    "sand",
)
terrain.save_area({**B, "z_order": 1}, must_exist=True)

# Passable overlay world type "slow" (speed_factor 0.5) on (0,0)-(5,5).
tt.save_world_type({
    "kind": "slow",
    "name": "Slow Zone",
    "color": "#557799",
    "passable": True,
    "speed_factor": 0.5,
    "meta": {"overlay": True},
})
SLOW_AREA = terrain.save_area({
    "id": "ta_slow",
    "kind": "slow",
    "polygon": [[0, 0], [5, 0], [5, 5], [0, 5]],
    "z_order": 2,
})
check(
    "slow overlay: passability_at(2, 2) == (True, 0.5)",
    terrain_query.passability_at(2, 2),
    (True, 0.5),
)
check(
    "slow overlay: speed_at(2, 2, wilderness) == 0.5",
    terrain_query.speed_at(2, 2, scope=terrain_query.SCOPE_WILDERNESS),
    0.5,
)
check(
    "slow overlay: kind_at(2, 2) == 'sand'",
    terrain_query.kind_at(2, 2),
    "sand",
)

all_areas = terrain.list_areas()
idx_plain = terrain_query.AreaIndex(all_areas)
check(
    "AreaIndex(areas) without overlay_kinds: kind_at(10, 10) == 'barrier'",
    idx_plain.kind_at(10, 10),
    "barrier",
)
check(
    "AreaIndex(areas) without overlay_kinds: walk_kind_at(10, 10) == 'barrier'",
    idx_plain.walk_kind_at(10, 10),
    "barrier",
)
idx_overlay = terrain_query.AreaIndex(
    all_areas, overlay_kinds={"barrier", "slow"}
)
check(
    "AreaIndex(areas, overlay_kinds): kind_at(10, 10) == 'sand'",
    idx_overlay.kind_at(10, 10),
    "sand",
)
check(
    "AreaIndex(areas, overlay_kinds): walk_kind_at(10, 10) == 'barrier'",
    idx_overlay.walk_kind_at(10, 10),
    "barrier",
)
check(
    "AreaIndex(areas, overlay_kinds): kind_at(2, 2) == 'sand'",
    idx_overlay.kind_at(2, 2),
    "sand",
)
check(
    "AreaIndex(areas, overlay_kinds): walk_kind_at(2, 2) == 'slow'",
    idx_overlay.walk_kind_at(2, 2),
    "slow",
)

# POST /play/pos wilderness refusal names the blocking overlay ("Barrier"),
# not the ground beneath it ("Sand").
save_character_profile(
    "probe_walker", {"language": "en", "current_location": ""}, create_new=True
)
_pos_logs = []


class _ListHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        _pos_logs.append(record.getMessage())


_handler = _ListHandler()
avatar_position.logger.addHandler(_handler)
_pos_detail = None
try:
    avatar_position.judge_report(
        "probe_walker", {"x": 10.0, "z": 10.0, "reason": "stop"}
    )
except avatar_position.PositionRefused as exc:
    if exc.status_code == 409:
        _pos_detail = exc.detail
finally:
    avatar_position.logger.removeHandler(_handler)

check(
    "POST /play/pos on barrier over sand -> 409 impassable naming 'Barrier'",
    (_pos_detail or {}).get("message"),
    "You cannot walk there — that is Barrier.",
)
check(
    "POST /play/pos log names 'on barrier'",
    any("on barrier" in msg for msg in _pos_logs),
    True,
)


# ---------------------------------------------------------------------------
# [4] Bake (layers_sig, heightfield relief & water vs terrain_sig)
# ---------------------------------------------------------------------------
print("\n[4] bake ignores overlays")
check("layers_sig() identical before and after B", lsig_after_b, lsig_before_b)
check("terrain_sig() differs before and after B", tsig_after_b != tsig_before_b, True)
check(
    "world_model().layers lists grass and sand, omitting barrier and slow",
    [layer["kind"] for layer in terrain_layers.world_model().layers],
    ["grass", "sand"],
)

# Relief meadow + barrier overlay on top: height_sig, relief_inputs and heights stay put.
MEADOW = terrain.save_area({
    "id": "ta_relief_meadow",
    "kind": "grass",
    "polygon": [[100, 100], [140, 100], [140, 140], [100, 140]],
    "z_order": 0,
    "meta": {"relief_amplitude_m": 1.0, "relief_wave_m": 16.0},
})
hf.invalidate_cache()
hsig_meadow = hf_store.height_sig()
cat_now = tt.effective_catalog()
r_before = [
    (a["id"], p)
    for a, p, _b in hf.relief_inputs(terrain.list_areas(), cat_now)
]
h_meadow_before = hf.world_model().final(116.0, 116.0)
check("meadow produces non-zero micro-relief at (116, 116)", h_meadow_before != 0.0, True)

B_RELIEF = terrain.save_area({
    "id": "ta_barrier_over_meadow",
    "kind": "barrier",
    "polygon": [[108, 108], [132, 108], [132, 132], [108, 132]],
    "z_order": 5,
})
hf.invalidate_cache()
check(
    "barrier over relief meadow leaves height_sig unchanged",
    hf_store.height_sig(),
    hsig_meadow,
)
check(
    "barrier over relief meadow leaves relief_inputs unchanged",
    [(a["id"], p) for a, p, _b in hf.relief_inputs(terrain.list_areas(), cat_now)],
    r_before,
)
check(
    "barrier over relief meadow does not erase meadow height at (116, 116)",
    hf.world_model().final(116.0, 116.0),
    h_meadow_before,
)
terrain.delete_area(B_RELIEF["id"])
terrain.delete_area(MEADOW["id"])

# Water lake + barrier overlay on top: water covers, height_sig, carve & scene_recipe unchanged.
LAKE = terrain.save_area({
    "id": "ta_water_lake",
    "kind": "water",
    "polygon": [[200, 200], [260, 200], [260, 260], [200, 260]],
    "z_order": 0,
    "meta": {"water_level": 0.0, "water_depth_m": 2.0, "shore_ramp_m": 0.0},
})
hf.invalidate_cache()
hsig_lake = hf_store.height_sig()
B_WATER = terrain.save_area({
    "id": "ta_barrier_over_lake",
    "kind": "barrier",
    "polygon": [[220, 220], [240, 220], [240, 240], [220, 240]],
    "z_order": 5,
})
hf.invalidate_cache()
check(
    "barrier over water leaves height_sig unchanged",
    hf_store.height_sig(),
    hsig_lake,
)
check(
    "barrier over water adds no cover in water_areas_covered",
    [
        (a["id"], [c["id"] for c, _cb in cov])
        for a, _b, cov in hf.water_areas_covered(terrain.list_areas(), cat_now)
    ],
    [(LAKE["id"], [])],
)
check(
    "barrier over water adds no cover in scene_recipe._painted_waters",
    [(w["id"], w["covers"]) for w in scene_recipe._painted_waters()],
    [(LAKE["id"], [])],
)
check(
    "barrier over water leaves carved bed -2.0 at (230, 230)",
    hf.world_model().final(230.0, 230.0),
    -2.0,
)
check(
    "barrier over water leaves wet mirror 0.0 at (230, 230)",
    (hf.world_model().water_at(230.0, 230.0) or (None,))[0],
    0.0,
)
terrain.delete_area(B_WATER["id"])
terrain.delete_area(LAKE["id"])

# World type switching between ground and overlay: height_sig and layers_sig
# jump to the exact values without / with the band (ground_areas filters overlays).
tt.save_world_type({
    "kind": "gravel_band",
    "name": "Gravel Band",
    "color": "#888877",
    "passable": True,
    "speed_factor": 1.0,
    "meta": {},
})
hf.invalidate_cache()
terrain_layers.invalidate_cache()
hsig_without_band = hf_store.height_sig()
lsig_without_band = terrain_layers.layers_sig()
BAND = terrain.save_area({
    "id": "ta_gravel_band",
    "kind": "gravel_band",
    "polygon": [[300, 300], [320, 300], [320, 304], [300, 304]],
    "z_order": 3,
    "meta": {"relief_amplitude_m": 0.8, "relief_wave_m": 12.0},
})
hf.invalidate_cache()
terrain_layers.invalidate_cache()
hsig_with_band = hf_store.height_sig()
lsig_with_band = terrain_layers.layers_sig()
check(
    "ground gravel_band moves height_sig",
    hsig_with_band != hsig_without_band,
    True,
)
check(
    "ground gravel_band moves layers_sig",
    lsig_with_band != lsig_without_band,
    True,
)

tt.save_world_type({
    "kind": "gravel_band",
    "name": "Gravel Band",
    "color": "#888877",
    "passable": True,
    "speed_factor": 1.0,
    "meta": {"overlay": True},
})
hf.invalidate_cache()
terrain_layers.invalidate_cache()
check(
    "flipping gravel_band to overlay restores exact height_sig without band",
    hf_store.height_sig(),
    hsig_without_band,
)
check(
    "flipping gravel_band to overlay restores exact layers_sig without band",
    terrain_layers.layers_sig(),
    lsig_without_band,
)

tt.save_world_type({
    "kind": "gravel_band",
    "name": "Gravel Band",
    "color": "#888877",
    "passable": True,
    "speed_factor": 1.0,
    "meta": {},
})
hf.invalidate_cache()
terrain_layers.invalidate_cache()
check(
    "flipping gravel_band back to ground restores exact height_sig with band",
    hf_store.height_sig(),
    hsig_with_band,
)
check(
    "flipping gravel_band back to ground restores exact layers_sig with band",
    terrain_layers.layers_sig(),
    lsig_with_band,
)
terrain.delete_area(BAND["id"])
tt.delete_world_type("gravel_band")
hf.invalidate_cache()
terrain_layers.invalidate_cache()


# ---------------------------------------------------------------------------
# [5] Barriers in walk_blockers.snapshot()
# ---------------------------------------------------------------------------
print("\n[5] barriers snapshot & inside_places precedence")
check(
    "snapshot()['barriers'] holds only B (slow omitted)",
    wb.snapshot()["barriers"],
    [{
        "id": B["id"],
        "kind": "barrier",
        "inside_places": False,
        "polygon": EXPECTED_B_POLY,
    }],
)

terrain.save_area(
    {**B, "meta": {**B["meta"], "applies_inside_places": True}},
    must_exist=True,
)
check(
    "area applies_inside_places: True -> inside_places True",
    wb.snapshot()["barriers"][0]["inside_places"],
    True,
)

tt.save_world_type({
    "kind": "barrier",
    "name": "Barrier",
    "color": "#d62828",
    "passable": False,
    "speed_factor": 0.0,
    "meta": {"overlay": True, "applies_inside_places": True},
})
terrain.save_area(B, must_exist=True)
check(
    "world-type applies_inside_places: True + area unset -> inside_places True",
    wb.snapshot()["barriers"][0]["inside_places"],
    True,
)

terrain.save_area(
    {**B, "meta": {**B["meta"], "applies_inside_places": False}},
    must_exist=True,
)
check(
    "world-type True + area False -> inside_places False",
    wb.snapshot()["barriers"][0]["inside_places"],
    False,
)

tt.delete_world_type("barrier")
terrain.save_area(B, must_exist=True)
check(
    "restored shared barrier + area unset -> inside_places False",
    wb.snapshot()["barriers"][0]["inside_places"],
    False,
)


# ---------------------------------------------------------------------------
# [6] walk_bounds
# ---------------------------------------------------------------------------
print("\n[6] walk_bounds")
check("initial get_walk_bounds() is None", wb.get_walk_bounds(), None)
check("initial snapshot()['walk_bounds'] is None", wb.snapshot()["walk_bounds"], None)
s0 = terrain.terrain_sig()

EXPECTED_BOUNDS = [[0.0, 0.0], [30.0, 0.0], [30.0, 30.0], [0.0, 30.0]]
saved_bounds = wb.set_walk_bounds([[0, 0], [30, 0], [30, 30], [0, 30]])
check("set_walk_bounds returns float pairs", saved_bounds, EXPECTED_BOUNDS)
check(
    "all coordinates are float instances",
    all(isinstance(c, float) for pt in (saved_bounds or []) for c in pt),
    True,
)
check("get_walk_bounds() reads stored ring", wb.get_walk_bounds(), EXPECTED_BOUNDS)
check(
    "snapshot()['walk_bounds'] reflects stored ring",
    wb.snapshot()["walk_bounds"],
    EXPECTED_BOUNDS,
)
s1 = terrain.terrain_sig()
check("terrain_sig changed after setting walk_bounds", s1 != s0, True)

check(
    "repeated closing point [0,0] stripped to same 4 points",
    wb.set_walk_bounds([[0, 0], [30, 0], [30, 30], [0, 30], [0, 0]]),
    EXPECTED_BOUNDS,
)

for bad_label, bad_ring in (
    ("2 points", [[0, 0], [10, 0]]),
    ("bow-tie self-intersection", [[0, 0], [10, 10], [10, 0], [0, 10]]),
    ("coordinate 1e9 out of range", [[0, 0], [1e9, 0], [0, 10]]),
    ("three collinear points (area 0)", [[0, 0], [10, 10], [20, 20]]),
    ("bool coordinate", [[True, 0], [10, 0], [10, 10]]),
):
    check_raises(
        f"set_walk_bounds({bad_label}) -> ValueError",
        ValueError,
        lambda ring=bad_ring: wb.set_walk_bounds(ring),
    )
    check(
        f"stored walk_bounds unchanged after {bad_label}",
        wb.get_walk_bounds(),
        EXPECTED_BOUNDS,
    )

for dup_label, dup_ring in (
    ("exact consecutive duplicate", [[0, 0], [10, 0], [10, 0], [10, 10], [0, 10]]),
    (
        "post-rounding consecutive duplicate",
        [[0, 0], [10, 0], [10.004, -0.004], [10, 10], [0, 10]],
    ),
    (
        "double ring closure",
        [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0], [0, 0]],
    ),
):
    _dup_msg = None
    try:
        wb.set_walk_bounds(dup_ring)
    except ValueError as exc:
        _dup_msg = str(exc)
    check(
        f"{dup_label} -> exact repeated-consecutive error",
        _dup_msg,
        "walk_bounds has repeated consecutive points",
    )
    check(
        f"stored walk_bounds unchanged after {dup_label}",
        wb.get_walk_bounds(),
        EXPECTED_BOUNDS,
    )

check("set_walk_bounds(None) returns None", wb.set_walk_bounds(None), None)
check("get_walk_bounds() is None after clear", wb.get_walk_bounds(), None)
check("snapshot()['walk_bounds'] is None after clear", wb.snapshot()["walk_bounds"], None)
check(
    "clearing walk_bounds restores exact terrain_sig s0",
    terrain.terrain_sig(),
    s0,
)

# Corrupt JSON in world_kv degrades to None (+ warning log) rather than 500.
with db.transaction() as conn:
    conn.execute(
        "INSERT INTO world_kv (key, value) VALUES (?, ?)",
        (wb.WALK_BOUNDS_KEY, "{broken-json"),
    )
check("corrupt JSON in world_kv -> get_walk_bounds() None", wb.get_walk_bounds(), None)
wb.set_walk_bounds(None)

# World route helpers GET/PUT /world/walk-bounds
check(
    "GET /world/walk-bounds when unset",
    get_walk_bounds_route(),
    {"walk_bounds": None},
)
check(
    "PUT /world/walk-bounds valid ring",
    _put_walk_bounds_route_sync({"walk_bounds": [[0, 0], [30, 0], [30, 30], [0, 30]]}),
    {"status": "success", "walk_bounds": EXPECTED_BOUNDS},
)
check(
    "GET /world/walk-bounds after PUT",
    get_walk_bounds_route(),
    {"walk_bounds": EXPECTED_BOUNDS},
)
check_raises(
    "PUT /world/walk-bounds invalid ring -> HTTPException 400",
    HTTPException,
    lambda: _put_walk_bounds_route_sync({"walk_bounds": [[0, 0], [10, 0]]}),
)


# ---------------------------------------------------------------------------
# [7] GET /play/terrain payload
# ---------------------------------------------------------------------------
print("\n[7] GET /play/terrain payload")
CRATE = prop_store.create_prop(
    name="Crate", width_m=2.0, depth_m=1.0, height_m=1.0
)["id"]
wp.save_world_prop({"prop_id": CRATE, "x": 10.0, "z": 5.0, "blocks": True})

snap_before = wb.payload_block()
payload = get_terrain_route(user=None)
check("'blockers' present in /play/terrain", "blockers" in payload, True)
check(
    "blockers keys == {'boxes', 'barriers', 'walk_bounds'}",
    set(payload["blockers"].keys()),
    {"boxes", "barriers", "walk_bounds"},
)
check("blockers.boxes == snapshot()['boxes']", payload["blockers"]["boxes"], wb.snapshot()["boxes"])
check("blockers.barriers == snapshot()['barriers']", payload["blockers"]["barriers"], wb.snapshot()["barriers"])
check("blockers.walk_bounds == snapshot()['walk_bounds']", payload["blockers"]["walk_bounds"], wb.snapshot()["walk_bounds"])

# Mutate every level of the returned payload and verify snapshot cache isolation.
payload["blockers"]["boxes"][0]["x"] = -999.0
payload["blockers"]["boxes"].append({"id": "fake"})
payload["blockers"]["barriers"][0]["polygon"][0][0] = -999.0
payload["blockers"]["walk_bounds"][0][0] = -999.0
payload["blockers"]["extra"] = True
check(
    "mutating /play/terrain response leaves walk_blockers.snapshot() untouched",
    wb.snapshot(),
    snap_before,
)

# Verify key projection with pairwise-distinct generation counters so no swapped
# integer slot could match by accident.
while len({
    terrain.terrain_generation(),
    tt.types_generation(),
    wp.world_props_generation(),
    wb.walk_bounds_generation(),
}) < 4:
    if wb.walk_bounds_generation() in {
        terrain.terrain_generation(),
        tt.types_generation(),
        wp.world_props_generation(),
    }:
        wb._bump_walk_bounds_generation()
    elif wp.world_props_generation() in {
        terrain.terrain_generation(),
        tt.types_generation(),
    }:
        wp._bump_world_props_generation()
    else:
        tt._bump_types_generation()

check(
    "all 4 generation counters are pairwise distinct for projection check",
    len({
        terrain.terrain_generation(),
        tt.types_generation(),
        wp.world_props_generation(),
        wb.walk_bounds_generation(),
    }),
    4,
)
check(
    "_blocker_key_from_sig_key(_terrain_sig_key()) == walk_blockers._snapshot_key()",
    terrain._blocker_key_from_sig_key(terrain._terrain_sig_key()),
    wb._snapshot_key(),
)

print(f"\n{CHECKED} checks, {len(FAILURES)} failed")
if FAILURES:
    for f in FAILURES:
        print(f"  - {f}")
    sys.exit(1)
print("smoke_terrain_overlay: OK")
