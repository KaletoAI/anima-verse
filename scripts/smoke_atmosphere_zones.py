#!/usr/bin/env python3
"""Smoke run for the atmosphere zones: areas of one world with an atmosphere of their own.

Usage:
    ./.venv/bin/python scripts/smoke_atmosphere_zones.py

No server. One function per section; section A is pure arithmetic and needs no world.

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
"""
from __future__ import annotations

import json
import math
import random
import sys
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


def main() -> int:
    section_a()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}/{CHECKED}: {', '.join(FAILURES)}")
        return 1
    print(f"All {CHECKED} checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
