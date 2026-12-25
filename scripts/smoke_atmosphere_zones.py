#!/usr/bin/env python3
"""Smoke run for the atmosphere zones: areas of one world with an atmosphere of their own.

Usage:
    ./.venv/bin/python scripts/smoke_atmosphere_zones.py

No server. One function per section. The world is a temp directory, set up before anything of the app is imported.

Section A — weights and shares (app/core/atmosphere_zones.py)
=============================================================
Replays shared/test-vectors/atmosphere_zones.json, the file the C# client reads too. Rules:

  weight  1 inside and on the edge; outside 1 - s(t) with t = distance / blend_m and
          s(t) = t^2 * (3 - 2t); 0 from blend_m on; blend_m 0 is a hard edge.
  shares  priorities ascending; a layer has cover = max(w) and gives zone i cover * w_i / sum(w);
          everything below, the world included, is multiplied by 1 - cover.
  dominant  the largest share; ties: higher priority, then a zone before the world, then the smaller id.

[A1] Weights. S = (0,0) (100,0) (100,100) (0,100), blend 80.
  (50,50) inside -> 1; (100,50) on the edge, distance 0 -> 1
  (120,50) t = 20/80 = 1/4: s = 1/16 * 5/2 = 5/32      -> 27/32 = 0.84375
  (140,50) t = 1/2:         s = 1/4 * 2 = 1/2          -> 0.5
  (160,50) t = 3/4:         s = 9/16 * 3/2 = 27/32     -> 5/32 = 0.15625
  (180,50) t = 1:           s = 1                      -> 0
  blend 0: (100,50) distance 0 -> 1; (100.01,50) distance 0.01 -> 0
  (130,140) nearest is the corner (100,100): hypot(30,40) = 50, t = 0.625:
            s = 0.625^2 * (3 - 1.25) = 0.390625 * 1.75 = 0.68359375 -> 0.31640625
  L-shape (0,0) (100,0) (100,50) (50,50) (50,100) (0,100) at (90,90): the bounding box contains the point, the
            outline does not; both notch edges (z = 50 and x = 50) are 40 m away -> 0.5

[A2]/[A3] Shares and the dominant zone. Every zone has blend 80 and is S, shifted:
  A = S; B_EAST_90 = x 90..190; B_EAST_180 = x 180..280; B_SAME = S; C_SOUTH_90 = z 90..190.
  At (50,50): A 1; B_EAST_90 is 40 m away -> 0.5; C_SOUTH_90 likewise 0.5; B_SAME 1.
  At (140,50): A is 40 m away -> 0.5; B_EAST_180 is 40 m away -> 0.5.
  A prio 0 w 1 under B prio 10 w 0.5: A layer: a 1, world 0. B layer, cover 0.5: a 0.5, b 0.5, world 0.
            Tie -> the higher priority: b.
  One layer, w 1 and 0.5: cover 1, sum 1.5: a 2/3, b 1/3, world 0 -> a.
  One layer, w 0.5 and 0.5: cover 0.5, sum 1: a 0.25, b 0.25, world 0.5 -> the world (null).
  A alone, w 0.5: a 0.5, world 0.5 -> tie, a zone before the world: a. The same at priority -10: the
            world is what lies under every zone, it has no priority a zone could fall below.
  No zones: world 1 -> the world. A out of reach at (180,50), w 0: no entry, world 1 -> the world.
  A prio 0 w 1 under B prio 10 w 1: cover 1 leaves nothing below: only b 1.
  A and B_SAME in one layer, w 1 and 1: cover 1, sum 2: 0.5 each -> tie in priority too, the smaller id: a.
  A and B_EAST_90 (prio 0) under C prio 10 w 0.5: a 2/3, b 1/3 halved -> a 1/3, b 1/6, c 0.5 -> c.

[A4] 1 000 seeded points over 5 overlapping zones: every share > 0 and the sum 1 within 1e-9; the shares used as
  coefficients of one number per zone give what the design's fold gives (result = mix(result, layer mean, cover),
  starting with the world); the order of the list changes nothing; zone_weight equals the formula without the
  bounding-box exit. At least 100 points must lie where two or more zones share with the world, or the check says little.

Section B — resolution (app/core/atmosphere.py: resolve_zone)
=============================================================
DEFAULTS -> world preset -> world values -> zone preset -> zone values; zone preset "default" starts at DEFAULTS.
World W = {"preset": "neon_night"}: visual_hour 23.0, fog 15-140 in "#2a1638", bloom on, daylight_max 0.15.
  zone without values         = resolve(W)
  {"preset": "default"}       = resolve({}): fog 220-520, hour "follow", bloom off
  {"preset": "default", "fog": {"end_m": 400}}: DEFAULTS' 220 with the zone's 400, nothing of the neon night
  {"preset": "overcast"}      overcast names daylight_max 0.6 and fog 60-360, but no hour, no bloom and no fog
                              colour: those stay 23.0, on and "#2a1638"
  {"fog": {"end_m": 90}}      start stays the neon night's 15 -> 15-90
  World {"preset": "neon_night", "fog": {"end_m": 200}} with zone {"bloom": {"enabled": false}}: the world's own
                              200 is inherited too, bloom is off
  zone_settings keeps the preset and the groups only. Resolving changes neither input.

Section C — refusals (validate_zones, validate_world)
=====================================================
The base zone is S with an id and a label; it passes, and so do the limits themselves: 32 zones, 3 and 64 points,
blend_m 0 and 300, priority -100 and 100, a label of 80 characters. One step further is refused, and the message
starts with zone "<label>": and names the path. Point rings lie on a circle of radius 100 m.
  Bow tie (0,0) (40,40) (40,0) (0,40): the diagonals cross in (20,20).
  Area: (0,0) (2,0) (0,1) has 2 * 1 / 2 = 1 m2, not above 1 -> refused; (0,0) (2,0) (0,1.1) has 1.1 m2 -> passes.
  A zone without a usable label is named by its id, without both by its place in the list ("#2").
  true is no number and no whole number; NaN and infinity are refused in blend_m and in the outline.
  The outline is open: S with (0,0) once more at the end is refused, also as (0.0, 0.0), which is the same point.
  A coordinate lies in -100000…100000, the limit of the terrain areas (models/terrain.py MAX_COORD): the triangle
  (-100000,0) (100000,0) (0,100000) passes; 100001, -100000.5 and 1e200 are refused. 10**400 is a whole number no
  float can hold (they end near 1.8e308): refused as well, in the outline and in blend_m, never an OverflowError.
  Inherited: world fog 20-100, zone "Nord" fog.start_m 150: 150 >= 100 -> refused. Zone "Nord" with preset "default"
  and the same 150: DEFAULTS end at 520 -> passes.

Section D — both write paths, reading, the patch
================================================
  "Nord" (fog.start_m 150) is stored in a world without values: 150 < 520 passes. Then the world gets fog 20-100:
  save_layer and set_world_values both refuse with "Nord" in the message and the stored config stays as it was.
  An older Setup page, zones stored since:
    base revision from before the zones, body with settings only -> saved, zones untouched (the zone list is a
      change unit of its own and this page did not change it)
    the current revision, or none, body with settings only -> LayerDropRefused naming atmosphere.zones
    "zones": [] with the current revision -> LayerDropRefused; "zones": null -> LayerSaveError
  An intended removal still works: "zones": [] with confirm_drop ["atmosphere.zones"].
  get_zones: a good zone, one with 2 points, a second one with the good id, a text -> only the good one, blend_m 80 and
  priority 0 filled in, one warning per dropped zone however often it is read. A list that is no list -> [].
  apply_zone_patch: see the checks; "default" is stored, null removes the preset and every old value, a group as null is
  dropped, id / label / polygon stay, a sent blend_m replaces, a label that looks like a colour keeps its capitals.

Section E — the worldmap payload (get_atmosphere_zones)
=======================================================
  No zones: None, and build_worldmap_payload() has no key atmosphere_zones. With zones the payload has the keys it
  had, in the same order, and atmosphere_zones between atmosphere and world_lights.
  World empty, zone "rain_night": no atmosphere, and one zone of id, polygon, blend_m 80.0, priority 0, atmosphere: no
  label, no today. rain_night = neon_night (hour 23, 16 lamps) plus weather fixed, rain 0.5, wetness unset = the
  rain, wind 0.25 toward 90 -> now 0.5 / 0.5. The polygon arrives as floats.
  A zone's atmosphere is what a world with these values would get as its own block: dusk with fog.end_m 300.
  today is judged on the resolved values:
    "default" in a neon world                -> true, fog 220-520, no weather, light_budget null
    no values in an empty world              -> true
    "default" with weather off, rain 0.9     -> true: nothing of it is drawn
    preset "overcast" with every group sent as DEFAULTS has it -> true, whatever the preset is called
    "default" with fog.end_m 400             -> absent; no values in a neon world -> absent
    "default" with weather season            -> absent, even while it is dry: a weather block is not today's look
  Zone weather {mode season, rain 0.4}: the shipped seasons have 30 days each. Day 10 is spring and says rain ->
  now 0.4 / 0.4; day 40 is summer and says dry -> 0 / 0.
  An unusable zone stays out and the poll goes on. The payload encodes to JSON.
"""
from __future__ import annotations

import atexit
import copy
import json
import logging
import math
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

VECTORS = ROOT / "shared" / "test-vectors" / "atmosphere_zones.json"
EPS = 1e-9

CHECKED = 0
FAILURES: List[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    """Count and print one check; a failure shows its detail."""
    global CHECKED
    CHECKED += 1
    if ok:
        print(f"  ok   {label}")
    else:
        FAILURES.append(label)
        print(f"  FAIL {label}{': ' + detail if detail else ''}")


# ── Section A: weights and shares ──────────────────────────────────────

def _resolve(value: Any, fixtures: Dict[str, Any]) -> Any:
    """Expand the vector format's {"$fixture": name, "$with": {...}} references."""
    if isinstance(value, list):
        return [_resolve(v, fixtures) for v in value]
    if isinstance(value, dict):
        if "$fixture" in value:
            base = fixtures[value["$fixture"]]
            return {**base, **value["$with"]} if "$with" in value else base
        return {k: _resolve(v, fixtures) for k, v in value.items()}
    return value


def _near(expect: Any, actual: Any, eps: float) -> bool:
    """The comparison of the vector format, but strict about extra keys."""
    if isinstance(expect, dict):
        return (isinstance(actual, dict) and expect.keys() == actual.keys()
                and all(_near(v, actual[k], eps) for k, v in expect.items()))
    if isinstance(expect, list):
        return (isinstance(actual, list) and len(expect) == len(actual)
                and all(_near(e, a, eps) for e, a in zip(expect, actual)))
    if expect is None or isinstance(expect, str):
        return expect == actual
    return isinstance(actual, (int, float)) and abs(expect - actual) <= eps


def section_a_vectors() -> None:
    """[A1]–[A3] every case of the shared vector file."""
    from app.core.atmosphere_zones import dominant_zone, zone_shares, zone_weight

    def shares_row(x: float, z: float, zones: List[dict]) -> dict:
        shares, world = zone_shares(x, z, zones)
        return {"shares": [[zid, shares[zid]] for zid in sorted(shares)], "world": world}

    dispatch = {"zoneWeight": zone_weight, "zoneShares": shares_row, "dominantZone": dominant_zone}
    data = json.loads(VECTORS.read_text(encoding="utf-8"))
    for case in data["cases"]:
        actual = dispatch[case["fn"]](*_resolve(case["args"], data["fixtures"]))
        check(case["label"], _near(case["expect"], actual, case.get("eps", EPS)),
              f"expected {case['expect']}, got {actual}")


def section_a_random() -> None:
    """[A4] the invariants at 1 000 seeded points."""
    from app.core.atmosphere_zones import zone_shares, zone_weight
    from app.core.world_geometry import polygon_distance

    def square(x: float, z: float, side: float) -> List[List[float]]:
        return [[x, z], [x + side, z], [x + side, z + side], [x, z + side]]

    zones = [
        {"id": "z1", "polygon": square(0, 0, 200), "blend_m": 80, "priority": 0},
        {"id": "z2", "polygon": square(150, 50, 200), "blend_m": 120, "priority": 0},
        {"id": "z3", "polygon": [[100, 100], [300, 150], [180, 200], [120, 330]], "blend_m": 40, "priority": 10},
        {"id": "z4", "polygon": square(50, 180, 150), "blend_m": 0, "priority": -5},
        {"id": "z5", "polygon": square(220, 220, 90), "blend_m": 300, "priority": 10},
    ]
    value = {"z1": 3.0, "z2": -7.0, "z3": 11.0, "z4": 0.5, "z5": 20.0}
    world_value = 5.0

    def plain_weight(x: float, z: float, zone: dict) -> float:
        dist, blend = polygon_distance(x, z, zone["polygon"]), zone["blend_m"]
        if dist == 0.0:
            return 1.0
        if dist >= blend:
            return 0.0
        t = dist / blend
        return 1.0 - t * t * (3.0 - 2.0 * t)

    rng = random.Random(20261222)
    bad: Dict[str, int] = {"positive": 0, "sum": 0, "fold": 0, "order": 0, "weight": 0}
    shared_points = 0
    for _ in range(1000):
        x, z = rng.uniform(-300, 700), rng.uniform(-300, 700)
        shares, world = zone_shares(x, z, zones)
        shared_points += len(shares) >= 2 and world > 0.0
        bad["positive"] += any(s <= 0.0 for s in shares.values()) or world < 0.0
        bad["sum"] += not math.isclose(sum(shares.values()) + world, 1.0, rel_tol=0.0, abs_tol=EPS)
        weights = {zone["id"]: plain_weight(x, z, zone) for zone in zones}
        bad["weight"] += any(abs(zone_weight(x, z, zone["polygon"], zone["blend_m"]) - weights[zone["id"]]) > EPS
                             for zone in zones)
        fold = world_value
        for layer in (["z4"], ["z1", "z2"], ["z3", "z5"]):      # priorities -5, 0, 10
            total = sum(weights[i] for i in layer)
            if total > 0.0:
                cover = max(weights[i] for i in layer)
                mean = sum(weights[i] * value[i] for i in layer) / total
                fold = fold * (1.0 - cover) + mean * cover
        mixed = world * world_value + sum(s * value[i] for i, s in shares.items())
        bad["fold"] += abs(mixed - fold) > EPS
        again, world_again = zone_shares(x, z, zones[::-1])
        bad["order"] += (again.keys() != shares.keys() or abs(world - world_again) > EPS
                         or any(abs(again[i] - s) > EPS for i, s in shares.items()))
    for label, key in (("every share is positive", "positive"), ("the shares sum to 1", "sum"),
                       ("the shares give the fold of the design", "fold"),
                       ("the order of the list changes nothing", "order"),
                       ("the bounding-box exit changes no weight", "weight")):
        check(f"[A4] {label}", bad[key] == 0, f"{bad[key]} of 1000 points")
    check("[A4] at least 100 points are shared by two zones and the world", shared_points >= 100, str(shared_points))


def section_a() -> None:
    print("A. Weights and shares")
    section_a_vectors()
    section_a_random()


# ── Sections B–D: zones in the world config ────────────────────────────

SQUARE = [[0, 0], [100, 0], [100, 100], [0, 100]]
NEON = {"preset": "neon_night"}


def _zone(**values: Any) -> dict:
    return {"id": "zone-1", "label": "Nord", "polygon": copy.deepcopy(SQUARE), **values}


def _ring(n: int) -> List[List[float]]:
    return [[100 * math.cos(2 * math.pi * i / n), 100 * math.sin(2 * math.pi * i / n)] for i in range(n)]


def _error(call: Any, *args: Any, **kwargs: Any) -> str:
    """The text of the ValueError a call raises, "" when it raises none."""
    try:
        call(*args, **kwargs)
    except ValueError as e:
        return str(e) or type(e).__name__
    return ""


def section_b() -> None:
    print("B. Resolution")
    from app.core.atmosphere import resolve, resolve_zone, zone_settings

    check("[B] no values: the world", resolve_zone(NEON, _zone()) == resolve(NEON))
    check("[B] no values in an empty world: today's look", resolve_zone({}, _zone()) == resolve({}))
    check("[B] default: today's look", resolve_zone(NEON, _zone(preset="default")) == resolve({}))
    r = resolve_zone(NEON, _zone(preset="default", fog={"end_m": 400}))
    check("[B] default with an own value starts at DEFAULTS",
          (r["fog"]["start_m"], r["fog"]["end_m"], r["visual_hour"]) == (220.0, 400, "follow"), str(r))
    r = resolve_zone(NEON, _zone(preset="overcast"))
    check("[B] overcast: its own values",
          (r["preset"], r["daylight_max"], r["fog"]["start_m"], r["fog"]["end_m"]) == ("overcast", 0.6, 60.0, 360.0),
          str(r))
    check("[B] overcast: the rest from the world",
          (r["visual_hour"], r["bloom"]["enabled"], r["fog"]["color"]) == (23.0, True, "#2a1638"), str(r))
    r = resolve_zone(NEON, _zone(fog={"end_m": 90}))
    check("[B] one fog value", (r["fog"]["start_m"], r["fog"]["end_m"]) == (15.0, 90), str(r["fog"]))
    world, zone = {**NEON, "fog": {"end_m": 200}}, _zone(bloom={"enabled": False})
    before = copy.deepcopy((world, zone))
    r = resolve_zone(world, zone)
    check("[B] the world's own values are inherited",
          (r["fog"]["start_m"], r["fog"]["end_m"], r["bloom"]["enabled"]) == (15.0, 200, False), str(r))
    r["fog"]["end_m"] = 1
    check("[B] the inputs stay as they were", (world, zone) == before)
    check("[B] zone_settings", zone_settings(_zone(preset="dusk", blend_m=5, fog={"end_m": 90}))
          == {"preset": "dusk", "fog": {"end_m": 90}})


def section_c() -> None:
    print("C. Refusals")
    from app.core.atmosphere import validate_world, validate_zones

    def many(n: int) -> List[dict]:
        return [_zone(id=f"zone-{i}") for i in range(n)]

    def without(key: str) -> dict:
        return {k: v for k, v in _zone().items() if k != key}

    for label, zones in (
            ("no zones", []), ("the base zone", [_zone()]), ("32 zones", many(32)),
            ("3 points", [_zone(polygon=_ring(3))]), ("64 points", [_zone(polygon=_ring(64))]),
            ("blend_m 0", [_zone(blend_m=0)]), ("blend_m 300", [_zone(blend_m=300)]),
            ("priority -100", [_zone(priority=-100)]), ("priority 100", [_zone(priority=100)]),
            ("a label of 80", [_zone(label="x" * 80)]), ("1.1 m2", [_zone(polygon=[[0, 0], [2, 0], [0, 1.1]])]),
            ("coordinates at the limit", [_zone(polygon=[[-100000, 0], [100000, 0], [0, 100000]])])):
        error = _error(validate_zones, zones, {})
        check(f"[C] passes: {label}", error == "", error)

    nord = 'zone "Nord": '
    nan, inf = float("nan"), float("inf")
    for label, zones, start, needle in (
            ("33 zones", many(33), "", "at most 32"),
            ("no list", {"a": 1}, "", "must be a list"),
            ("null", None, "", "must be a list"),
            ("2 points", [_zone(polygon=[[0, 0], [9, 0]])], nord, "'polygon'"),
            ("65 points", [_zone(polygon=_ring(65))], nord, "'polygon'"),
            ("no polygon", [without("polygon")], nord, "'polygon'"),
            ("a point with 3 numbers", [_zone(polygon=[[0, 0, 0], [9, 0], [9, 9]])], nord, "'polygon[0]'"),
            ("a point of truth values", [_zone(polygon=[[0, 0], [True, 0], [9, 9]])], nord, "'polygon[1]'"),
            ("a NaN point", [_zone(polygon=[[0, 0], [9, 0], [9, nan]])], nord, "'polygon[2]'"),
            ("an infinite point", [_zone(polygon=[[0, 0], [inf, 0], [9, 9]])], nord, "'polygon[1]'"),
            ("a bow tie", [_zone(polygon=[[0, 0], [40, 40], [40, 0], [0, 40]])], nord, "crosses itself"),
            ("1 m2", [_zone(polygon=[[0, 0], [2, 0], [0, 1]])], nord, "1 m²"),
            ("a closed ring", [_zone(polygon=SQUARE + [[0, 0]])], nord, "leave out the closing point"),
            ("a ring closed with floats", [_zone(polygon=SQUARE + [[0.0, 0.0]])], nord, "leave out the closing point"),
            ("x 100001", [_zone(polygon=[[0, 0], [100001, 0], [9, 9]])], nord, "'polygon[1]'"),
            ("z -100000.5", [_zone(polygon=[[0, 0], [9, 0], [9, -100000.5]])], nord, "-100000…100000"),
            ("x 1e200", [_zone(polygon=[[0, 0], [1e200, 0], [9, 9]])], nord, "'polygon[1]'"),
            ("x 10**400", [_zone(polygon=[[0, 0], [10 ** 400, 0], [9, 9]])], nord, "'polygon[1]'"),
            ("blend_m 10**400", [_zone(blend_m=10 ** 400)], nord, "'blend_m'"),
            ("blend_m 301", [_zone(blend_m=301)], nord, "'blend_m'"),
            ("blend_m -1", [_zone(blend_m=-1)], nord, "'blend_m'"),
            ("blend_m true", [_zone(blend_m=True)], nord, "'blend_m'"),
            ("blend_m NaN", [_zone(blend_m=nan)], nord, "'blend_m'"),
            ("blend_m infinite", [_zone(blend_m=inf)], nord, "'blend_m'"),
            ("blend_m null", [_zone(blend_m=None)], nord, "'blend_m'"),
            ("priority 1.5", [_zone(priority=1.5)], nord, "'priority'"),
            ("priority 101", [_zone(priority=101)], nord, "'priority'"),
            ("priority -101", [_zone(priority=-101)], nord, "'priority'"),
            ("priority true", [_zone(priority=True)], nord, "'priority'"),
            ("a double id", [_zone(), _zone(label="Hafen")], 'zone "Hafen": ', "'id'"),
            ("no id", [without("id")], nord, "'id'"),
            ("an id with a capital", [_zone(id="Zone-1")], nord, "'id'"),
            ("an id with a line break", [_zone(id="zone-1\n")], nord, "'id'"),
            ("an id of 65", [_zone(id="z" * 65)], nord, "'id'"),
            ("an empty label", [_zone(label="")], 'zone "zone-1": ', "'label'"),
            ("a blank label", [_zone(label="  ")], 'zone "zone-1": ', "'label'"),
            ("a label of 81", [_zone(label="x" * 81)], 'zone "xxx', "'label'"),
            ("no label and no id", [_zone(), {"polygon": SQUARE}], 'zone "#2": ', "'id'"),
            ("a zone that is a text", ["Nord"], 'zone "#1": ', "must be an object"),
            ("an unknown key", [_zone(colour="#ffffff")], nord, "colour"),
            ("an unknown preset", [_zone(preset="foggy")], nord, "'preset'"),
            ("a preset that is a list", [_zone(preset=["dusk"])], nord, "'preset'"),
            ("fog.start_m 3", [_zone(fog={"start_m": 3})], nord, "'fog.start_m'"),
            ("the second zone", [_zone(), _zone(id="zone-2", label="Hafen", blend_m=301)], 'zone "Hafen": ', "'blend_m'")):
        error = _error(validate_zones, zones, {})
        check(f"[C] refused: {label}", error.startswith(start) and needle in error, repr(error))

    near = {"fog": {"start_m": 20, "end_m": 100}}
    error = _error(validate_zones, [_zone(fog={"start_m": 150})], near)
    check("[C] refused: fog start behind the inherited end", error.startswith(nord) and "'fog.start_m'" in error, error)
    error = _error(validate_zones, [_zone(preset="default", fog={"start_m": 150})], near)
    check("[C] passes: the same start on default", error == "", error)
    error = _error(validate_world, {"settings": near, "zones": [_zone(fog={"start_m": 150})]})
    check("[C] validate_world: zones against the settings", error.startswith(nord), error)
    error = _error(validate_world, {"settings": {"fog": {"start_m": 3}}, "zones": [_zone()]})
    check("[C] validate_world: the settings themselves", error.startswith("'fog.start_m'"), error)
    check("[C] validate_world: nothing stored", _error(validate_world, None) == _error(validate_world, {}) == "")


def section_d() -> None:
    print("D. Write paths, reading, the patch")
    from app.core import atmosphere, config, config_admin, config_scope
    from app.core.atmosphere import ZONES_PATH, apply_zone_patch, get_zones

    unset = config_admin.UNSET
    near = {"fog": {"start_m": 20, "end_m": 100}}
    nord = _zone(fog={"start_m": 150})

    def revision() -> str:
        with config._LOCK:
            return config_admin.issue_revision(config_scope.WORLD)

    def save(block: Any, base: Any = None, **kwargs: Any) -> Any:
        """None when saved, else the exception."""
        try:
            config_admin.save_layer(config_scope.WORLD, {"atmosphere": block}, base_revision=base, **kwargs)
        except config_admin.LayerSaveError as e:
            return e
        return None

    def stored() -> Any:
        """The atmosphere part of the file on disk."""
        from app.core import paths
        return json.loads(Path(paths.get_config_path()).read_text(encoding="utf-8")).get("atmosphere")

    before_zones = revision()
    config_admin.set_world_values({ZONES_PATH: [nord]})
    check("[D] stored on disk", stored() == {"zones": [nord]}, str(stored()))

    error = save({"settings": near, "zones": [nord]}, revision())
    check("[D] save_layer refuses the world change", isinstance(error, config_admin.LayerSaveError)
          and 'zone "Nord": ' in str(error), repr(error))
    error = _error(config_admin.set_world_values, {"atmosphere.settings": near})
    check("[D] set_world_values refuses the world change", error.startswith('zone "Nord": '), repr(error))
    error = save({"settings": near}, before_zones)
    check("[D] an older page with that change is refused too", 'zone "Nord": ' in str(error), repr(error))
    check("[D] nothing was written", stored() == {"zones": [nord]} and config.get("atmosphere.settings", {}) in (None, {}),
          str(stored()))

    error = save({"settings": {"preset": "overcast"}}, before_zones)
    check("[D] older page, base before the zones: saved, zones kept",
          error is None and stored() == {"settings": {"preset": "overcast"}, "zones": [nord]}, f"{error!r} {stored()}")
    for label, block, base in (("current base, settings only", {"settings": {"preset": "dusk"}}, revision()),
                               ("no base, settings only", {"settings": {"preset": "dusk"}}, None),
                               ("current base, an empty list", {"settings": {"preset": "dusk"}, "zones": []}, revision())):
        error = save(block, base)
        check(f"[D] {label}: LayerDropRefused", isinstance(error, config_admin.LayerDropRefused)
              and error.paths == [ZONES_PATH], repr(error))
    error = save({"settings": {"preset": "dusk"}, "zones": None}, revision())
    check("[D] zones null: refused", isinstance(error, config_admin.LayerSaveError), repr(error))
    check("[D] the zones are still there", stored() == {"settings": {"preset": "overcast"}, "zones": [nord]}, str(stored()))
    error = save({"settings": {"preset": "overcast"}, "zones": [{**nord, "blend_m": 301}]}, revision())
    check("[D] save_layer refuses a bad zone", 'zone "Nord": ' in str(error) and "blend_m" in str(error), repr(error))
    error = save({"settings": {"preset": "overcast"}, "zones": []}, revision(), confirm_drop=[ZONES_PATH])
    check("[D] a confirmed removal is saved", error is None and get_zones() == [], repr(error))
    config_admin.set_world_values({"atmosphere.settings": unset, ZONES_PATH: unset})

    # A file edited by hand: past the write checks, straight into the loaded config.
    good = _zone(id="zone-9", label="Hafen")
    broken = [good, _zone(polygon=[[0, 0], [9, 0]]), {**good, "label": "Doppelt"}, "text"]
    warnings: List[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: warnings.append(record.getMessage())  # type: ignore[method-assign]
    atmosphere.logger.addHandler(handler)
    try:
        config._CONFIG["atmosphere"] = {"zones": broken}
        first, second = get_zones(), get_zones()
        check("[D] get_zones: the good zone, filled in", first == second == [{**good, "blend_m": 80.0, "priority": 0}],
              str(first))
        check("[D] get_zones: one warning per dropped zone", len(warnings) == 3 and all(
            name in text for name, text in zip(("Nord", "Doppelt", "#4"), warnings)), str(warnings))
        first[0]["polygon"][0][0] = 77
        check("[D] get_zones hands out copies", config._CONFIG["atmosphere"]["zones"][0]["polygon"][0][0] == 0)
        config._CONFIG["atmosphere"] = {"zones": [{**_zone(id=f"zone-{i}")} for i in range(33)]}
        check("[D] get_zones: 32 of 33", [z["id"] for z in get_zones()] == [f"zone-{i}" for i in range(32)])
        config._CONFIG["atmosphere"] = {"settings": near, "zones": [nord, good]}
        check("[D] get_zones: the world breaks one zone", [z["label"] for z in get_zones()] == ["Hafen"])
        config._CONFIG["atmosphere"] = {"zones": {"a": 1}}
        check("[D] get_zones: no list", get_zones() == [])
    finally:
        atmosphere.logger.removeHandler(handler)
        config._CONFIG.pop("atmosphere", None)

    base = _zone(blend_m=120, priority=10, preset="rain_night", fog={"end_m": 90, "density": 0.5})
    frame = _zone(blend_m=120, priority=10)
    before = copy.deepcopy(base)
    for label, args, expect in (
            ("default survives, old values go", {"preset": "default"}, {**frame, "preset": "default"}),
            ("null removes the preset and the old values", {"preset": None}, frame),
            ("a preset with a group", {"preset": "dusk", "fog": {"end_m": 300}},
             {**frame, "preset": "dusk", "fog": {"end_m": 300}}),
            ("a group as null is dropped", {"fog": None}, {**frame, "preset": "rain_night"}),
            ("a group is laid over the stored one", {"fog": {"density": 0.7, "color": "#FF00AA"}},
             {**base, "fog": {"end_m": 90, "density": 0.7, "color": "#ff00aa"}}),
            ("blend_m alone", {"blend_m": 60}, {**base, "blend_m": 60}),
            ("a label like a colour", {"label": "#FF00AA"}, {**base, "label": "#FF00AA"})):
        got = apply_zone_patch(base, args)
        check(f"[D] patch: {label}", got == expect, str(got))
    check("[D] patch: the stored zone stays as it was", base == before)
    got = apply_zone_patch({}, {**_zone(), "preset": "default"})
    check("[D] patch: from nothing", got == _zone(preset="default"), str(got))


def section_e() -> None:
    print("E. The worldmap payload")
    from app.core import config
    from app.core.atmosphere import DEFAULTS, get_atmosphere_zones, payload_block
    from app.core.game_time import GameTime
    from app.core.timeutils import set_game_time
    from app.core.worldmap_payload import build_worldmap_payload

    def store(settings: Any = None, *zones: dict) -> None:
        config._CONFIG["atmosphere"] = {"settings": settings or {}, "zones": list(zones)}

    def only(settings: Any, **values: Any) -> dict:
        """The one payload zone of a world with these settings and this zone."""
        store(settings, _zone(**values))
        got = get_atmosphere_zones() or []
        return got[0] if len(got) == 1 else {"atmosphere": {}, "count": len(got)}

    try:
        set_game_time(GameTime.from_parts(1, 10, 12))
        check("[E] the shipped spring says rain", _season_word() == "rain", _season_word())

        store()
        plain = build_worldmap_payload(show_all=True)
        check("[E] no zones: None", get_atmosphere_zones() is None)
        check("[E] no zones: no key", "atmosphere_zones" not in plain and "atmosphere" not in plain)

        store({}, _zone(preset="rain_night"))
        payload = build_worldmap_payload(show_all=True)
        zones = payload.get("atmosphere_zones") or [{}]
        zone, look = zones[0], zones[0].get("atmosphere") or {}
        check("[E] the world itself stays without a block", "atmosphere" not in payload)
        check("[E] the other keys keep their order", [k for k in payload if k != "atmosphere_zones"] == list(plain))
        check("[E] the keys of a zone", len(zones) == 1
              and list(zone) == ["id", "polygon", "blend_m", "priority", "atmosphere"], str(list(zone)))
        check("[E] the frame", (zone.get("id"), zone.get("polygon"), zone.get("blend_m"), zone.get("priority"))
              == ("zone-1", SQUARE, 80.0, 0), str(zone))
        check("[E] metres are floats, the priority a whole number", isinstance(zone.get("blend_m"), float)
              and type(zone.get("priority")) is int
              and all(isinstance(c, float) for point in zone.get("polygon", [[0]]) for c in point))
        check("[E] rain_night: hour and lamps", (look.get("visual_hour"), look.get("light_budget"))
              == ({"mode": "fixed", "hour": 23.0}, 16), str(look))
        check("[E] rain_night: weather", look.get("weather") == {
            "mode": "fixed", "rain": 0.5, "wetness": 0.5, "wind_deg": 90.0, "wind": 0.25,
            "now": {"rain": 0.5, "wetness": 0.5}}, str(look.get("weather")))
        text = json.dumps(payload, allow_nan=False)
        check("[E] the label stays on the server", "Nord" not in text and '"label"' not in json.dumps(zones))

        store(NEON, _zone(preset="default"))
        keys = list(build_worldmap_payload(show_all=True))
        check("[E] the key follows atmosphere", "atmosphere_zones" in keys
              and keys[keys.index("atmosphere_zones") - 1] == "atmosphere", str(keys))

        zone = only({}, preset="dusk", fog={"end_m": 300})
        check("[E] the form of the world's own block",
              zone["atmosphere"] == payload_block({"preset": "dusk", "fog": {"end_m": 300}}), str(zone))

        zone = only(NEON, preset="default")
        fog = zone["atmosphere"].get("fog", {})
        check("[E] today: default in a neon world", zone.get("today") is True
              and (fog.get("start_m"), fog.get("end_m")) == (220.0, 520.0)
              and "weather" not in zone["atmosphere"] and zone["atmosphere"].get("light_budget", 0) is None, str(zone))
        same = {group: value for group, value in DEFAULTS.items() if group != "weather"}
        for label, settings, values, today in (
                ("no values in an empty world", {}, {}, True),
                ("weather off with rain", NEON, {"preset": "default", "weather": {"mode": "off", "rain": 0.9}}, True),
                ("another preset, every value as today", NEON, {"preset": "overcast", **same}, True),
                ("default with an own fog", NEON, {"preset": "default", "fog": {"end_m": 400}}, None),
                ("no values in a neon world", NEON, {}, None),
                ("default with a season's weather", NEON, {"preset": "default", "weather": {"mode": "season"}}, None)):
            zone = only(settings, **values)
            check(f"[E] today {'true' if today else 'absent'}: {label}",
                  bool(zone["atmosphere"]) and zone.get("today") is today and ("today" in zone) is bool(today), str(zone))

        season = {"weather": {"mode": "season", "rain": 0.4}}
        now = only({}, **season)["atmosphere"].get("weather", {}).get("now")
        check("[E] season: rain", now == {"rain": 0.4, "wetness": 0.4}, str(now))
        set_game_time(GameTime.from_parts(1, 40, 12))
        check("[E] the shipped summer says dry", _season_word() == "dry", _season_word())
        now = only({}, **season)["atmosphere"].get("weather", {}).get("now")
        check("[E] season: dry", now == {"rain": 0.0, "wetness": 0.0}, str(now))

        store({}, _zone(blend_m=301), _zone(id="zone-2", label="Hafen", priority=-3, blend_m=0))
        got = get_atmosphere_zones() or []
        check("[E] an unusable zone stays out", [(z["id"], z["blend_m"], z["priority"]) for z in got]
              == [("zone-2", 0.0, -3)], str(got))
        store({}, _zone(blend_m=301))
        check("[E] only unusable zones: None", get_atmosphere_zones() is None)
    finally:
        config._CONFIG.pop("atmosphere", None)


def _season_word() -> str:
    from app.core.timeutils import game_time
    return game_time().season_atmosphere()["weather"]


def init_world() -> None:
    """A temp world, before any module that could reach a world DB is imported."""
    clips, storage = (Path(tempfile.mkdtemp(prefix=f"smoke_atm_zones_{part}_")) for part in ("clips", "world"))
    for path in (clips, storage):
        atexit.register(shutil.rmtree, path, ignore_errors=True)
    os.environ["ANIMATION_CLIPS_DIR"] = str(clips)
    from app.core import paths
    paths.init(storage)
    from app.core import config, db
    config.load(paths.get_config_path())
    db.init_schema()


def main() -> int:
    init_world()
    for section in (section_a, section_b, section_c, section_d, section_e):
        try:
            section()
        except Exception as e:  # noqa: BLE001 — one broken section must not hide the others
            check(f"{section.__name__} runs to its end", False, repr(e))
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}/{CHECKED}: {', '.join(FAILURES)}")
        return 1
    print(f"All {CHECKED} checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
