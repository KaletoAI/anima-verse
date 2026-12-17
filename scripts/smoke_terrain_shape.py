#!/usr/bin/env python3
"""Smoke run for TERRAIN LOOK STAGE 2 — the SHAPE of a height area and the
OCTAVES of the micro-relief (2026-12-17, HEIGHT_BAKE_VERSION 12).

Throwaway storage, no server, no real world. Every expected number is derived
BY HAND below from the rules in ``app/core/heightfield.py``; the corner values
come from the spec's own xorshift, re-implemented in THIS file
(:func:`spec_rnd`) and never read from the module.

THE RULES
---------
With d the distance to the outline and t = min(1, d / falloff_m) (t = 1 for a
falloff of 0)::

    plateau   h = height_m · t                       (absent shape = today)
    hill      h = height_m · smoothstep(t)           smoothstep = t²(3 − 2t)
    mountain  h = height_m · smoothstep(t) · (1 − roughness · (1 − R(x, z)))

R is the RIDGE FIELD: per octave i (wave λ_i = ridge_wave_m / 2^i, weight
a_i = 1/2^i, dropped below λ = 4 m, at most 6 octaves), in the octave's own
lattice units

    (u, v) = rot((i + 1)·37.5°)·(x, z) / λ_i + (frac(i·0.618034), frac(i·0.754878))
    rot(a)·(x, z) = (cos a·x + sin a·z,  cos a·z − sin a·x)
    seed_i = (seed + i·0x9E3779B9) mod 2**32,   seed = FNV-1a(area id)
    n  = c00 + b·q(tx) + c·q(tz) + d·q(tx)·q(tz)   (quintic q, corners
         rnd(seed_i, ⌊u⌋+0/1, ⌊v⌋+0/1), b = c10−c00, c = c01−c00,
         d = c00−c10−c01+c11)
    s  = 1 − |n|,  r = s²,   w_i = 1 / (1 + 0.5·|G|²),   G += w_i·∂r/∂(u, v)
    R  = Σ a_i·w_i·r_i / Σ a_i

THE RELIEF OCTAVES (painted area, ``relief_octaves`` k): octave i at wave/2^i,
weight 1/2^i, own seed (same step) and shift (no rotation), dropped below the
4 m wave floor, sum divided by the kept weights. k = 1 IS the v11 formula.

[1] SANITIZER — height areas.
      height_m 400 -> 300, −400 -> −300 (MAX_HEIGHT_M was 50 until stage 2)
      shape "hill" kept; "plateau", "dome", 7, absent -> no key
      on a hill or plateau, roughness / ridge_wave_m are dropped (they would
      act on nothing)
      mountain: roughness 1.7 -> 1.0, −2 -> 0.0, 0 -> 0.0 KEPT, 0.456 -> 0.46,
                "x" / True / NaN -> dropped; ridge_wave_m 5 -> 16, 9000 -> 800,
                123.456 -> 123.46, 0 / −3 / "wide" / True -> dropped
      other meta keys (label) pass untouched.
    SANITIZER — painted areas, ``relief_octaves``:
      2 -> 2, 9 -> 4, 2.6 -> 3, 1 / 1.4 / 0 / "x" / True -> dropped.

[2] THE READER. area_shape of {"id": "mt", meta {"shape": "mountain"}}:
      ("mountain", 0.6, 160.0, FNV-1a("mt") = 1462636516)
    (FNV-1a over the bytes 0x6D 0x74; smoke_heightfield [13]a writes the
    arithmetic out for one byte, :func:`spec_fnv` here does it for two.)
    Octave tables: wave 160 -> 160, 80, 40, 20, 10, 5 (6, the cap);
                   wave 16  -> 16, 8, 4 (2 m would be under the floor);
                   wave 20  -> 20, 10, 5 (2.5 dropped).

[3] HILL, square (0,0)-(200,200), height 100, falloff 50:
      (100,10)  d = 10, t = 0.2: smoothstep = 0.04·2.6 = 0.104 -> 10.4
                (the plateau of the same numbers: 100·0.2 = 20)
      (100,25)  d = 25, t = 0.5: smoothstep 0.5 -> 50   (plateau 50 too)
      (100,40)  d = 40, t = 0.8: 0.64·1.4 = 0.896 -> 89.6 (plateau 80)
      (100,60)  d = 60 ≥ 50 -> 100 (both)
      (0,100)   ON the outline -> 0

[4] MOUNTAIN, the same square, id "mt", roughness 0.5, ridge_wave_m 16
    (octaves 16, 8, 4). The point P = (100, 60), t = 1:
      octave 0 (seed 1462636516, λ 16, angle 37.5°):
        u,v = (7, −1), tx = 0.241313735603, tz = 0.170316094788
        corners 0.928077298217, −0.312172465026, 0.783779348247, −0.408483675681
        n = 0.805529248166 -> s = 0.194470751834, r = 0.037818873319, w = 1
      octave 1 (seed 4117072285, λ 8, angle 75°):
        u,v = (11, −10), n = −0.045689949379 -> r = 0.910707672716,
        w = 0.894587576176
      octave 2 (seed 2476540758, λ 4, angle 112.5°):
        u,v = (4, −29), n = 0.533479473186 -> r = 0.217641401939,
        w = 0.762896049249
      R(P) = (1·1·0.037818873 + 0.5·0.894587576·0.910707673
              + 0.25·0.762896049·0.217641402) / 1.75 = 0.278104114007
      h(P) = 100 · (1 − 0.5·(1 − 0.278104114007)) = 63.9052057004
    The point Q = (100, 25), t = 0.5, smoothstep 0.5:
      R(Q) = 0.274772147505 (octaves 0..2: r 0.361565910971 w 1,
             r 0.327928139413 w 0.624951476284, r 0.287606495512 w 0.233871765827)
      h(Q) = 100 · 0.5 · (1 − 0.5·(1 − 0.274772147505)) = 31.8693036876
    PROPERTIES, over a 2 m lattice of the whole square plus a 2 m margin:
      0 ≤ h ≤ 100 everywhere (the factor is ≤ 1), 0 ON the outline (x = 0,
      x = 200, z = 0, z = 200 — to 1e-12: the edge projection rounds, exactly
      as it does for the plateau); roughness 0 equals the hill at every point;
      height −100 gives exactly −h (the mirrored canyon).

[5] ONE FUNCTION, ANY LATTICE (` G1): the overview raster at 4 m and 8 m and
    the 2 m tile carry the identical number at every shared lattice point of a
    mountain world.

[6] RELIEF OCTAVES, kind "g" (seed 3792446982), amplitude 1, wave 16, at
    (20, 16):
      octave 0: corners rnd(1,1) = −0.596072838176, rnd(2,1) = −0.057022939436,
                tx 0.25, tz 0 -> n0 = 0.75·(−0.596072838176)
                                     + 0.25·(−0.057022939436) = −0.461310363491
      octave 1: seed 2151915455, wave 8, shift (0.618034, 0.754878):
                u,v = (3, 2), tx 0.118033988750, tz 0.754877666247 ->
                n1 = 0.135436440915
      octave 2: seed 511383928, wave 4, shift (0.236068, 0.509755):
                n2 = 0.504185932034
      k = 1: −0.461310363491 (the v11 number: smoke_heightfield R_20_16)
      k = 2: (n0 + 0.5·n1) / 1.5 = −0.262394762022
      k = 3: (n0 + 0.5·n1 + 0.25·n2) / 1.75 = −0.152883234300
      k = 4: octave 3 would be a 2 m wave -> dropped -> the k = 3 number
      wave 4, k = 2: octave 1 would be 2 m -> dropped -> exactly the k = 1 field.

[7] THE SIGNATURE covers every new field: height_sig moves when a height
    area's shape, roughness or ridge_wave_m changes and when a painted area's
    relief_octaves changes; relief_basis carries [amplitude, wave, octaves].
    And the served ground follows: world_height at P is the plateau's 100
    before and the mountain's 100·(1 − 0.5·(1 − R)) (tile rounding, 1e-3) after
    the edit — R of the stored area's own id, which the server hands out.

[8] THE OLD CODE (commit c9151aec5, HEIGHT_BAKE_VERSION 11 — pinned by hash,
    never HEAD): a world of plateaus + one-octave relief + a flat area on top
    rasters a tile and a 4 m overview of the SAME bits under the new code. Run
    in a subprocess against ``git archive c9151aec5 app``; skipped (and said
    so) when git or the commit is not available.

Usage:  ./.venv/bin/python scripts/smoke_terrain_shape.py
"""
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

STORAGE = Path(tempfile.mkdtemp(prefix="terrain-shape-smoke-"))
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="terrain-shape-clips-")

from app.core import paths  # noqa: E402
paths.init(STORAGE)
from app.core import db  # noqa: E402
db.init_schema()

from app.core import heightfield as hf  # noqa: E402
from app.core import terrain_types  # noqa: E402
from app.models import heightfield as store  # noqa: E402
from app.models import terrain  # noqa: E402

FAILURES = []
CHECKED = 0
OLD_COMMIT = "c9151aec5"


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'✓' if ok else '✗'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def near(label, actual, expected, tol=1e-9):
    global CHECKED
    CHECKED += 1
    ok = abs(float(actual) - float(expected)) <= tol
    print(f"  {'✓' if ok else '✗'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def square(x0, z0, x1, z1):
    return [[x0, z0], [x1, z0], [x1, z1], [x0, z1]]


# ── the spec, re-implemented here (never read from the module) ───────────

M32 = 0xFFFFFFFF


def spec_rnd(seed, u, v):
    """rnd(u, v) of ` A16.2: one xorshift32 step from the hashed corner."""
    x = (seed + u * 73856093 + v * 19349663) & M32 or 1
    x ^= (x << 13) & M32
    x ^= x >> 17
    x ^= (x << 5) & M32
    return x / 2 ** 32 * 2.0 - 1.0


def spec_fnv(text):
    h = 2166136261
    for b in text.encode("utf-8"):
        h = ((h ^ b) * 16777619) & M32
    return h


def waves(wave):
    """The kept octave wavelengths of a ridge field, from the module's table."""
    return [round(1.0 / o[1], 6) for o in hf._ridge_octaves(1, float(wave))]


# ── [1] sanitizers ───────────────────────────────────────────────────────

print("[1] the sanitizers")


def shape_meta(meta):
    return store.sanitize_height_area({"polygon": square(0, 0, 1, 1),
                                       "height_m": 1, "meta": meta})["meta"]


check("height 400 -> 300", store.sanitize_height_area(
    {"polygon": square(0, 0, 1, 1), "height_m": 400})["height_m"], 300.0)
check("height −400 -> −300", store.sanitize_height_area(
    {"polygon": square(0, 0, 1, 1), "height_m": -400})["height_m"], -300.0)
check("MAX_HEIGHT_M", store.MAX_HEIGHT_M, 300.0)
check("hill kept", shape_meta({"shape": "hill"}), {"shape": "hill"})
for junk in ("plateau", "dome", 7, None):
    check(f"shape {junk!r} -> no key (the plateau)",
          shape_meta({"shape": junk, "label": "a"}), {"label": "a"})
check("a hill drops the mountain numbers",
      shape_meta({"shape": "hill", "roughness": 0.3, "ridge_wave_m": 50}),
      {"shape": "hill"})
check("a plateau drops them too",
      shape_meta({"roughness": 0.3, "ridge_wave_m": 50}), {})
for raw, want in ((1.7, 1.0), (-2, 0.0), (0, 0.0), (0.456, 0.46)):
    check(f"roughness {raw!r} -> {want!r}",
          shape_meta({"shape": "mountain", "roughness": raw}).get("roughness"),
          want)
for raw in ("x", True, float("nan")):
    check(f"roughness {raw!r} -> dropped",
          "roughness" in shape_meta({"shape": "mountain", "roughness": raw}),
          False)
for raw, want in ((5, 16.0), (9000, 800.0), (123.456, 123.46)):
    check(f"ridge_wave_m {raw!r} -> {want!r}",
          shape_meta({"shape": "mountain", "ridge_wave_m": raw})
          .get("ridge_wave_m"), want)
for raw in (0, -3, "wide", True):
    check(f"ridge_wave_m {raw!r} -> dropped",
          "ridge_wave_m" in shape_meta({"shape": "mountain",
                                        "ridge_wave_m": raw}), False)


def oct_meta(raw):
    meta = {"relief_amplitude_m": 0.5, "relief_octaves": raw}
    terrain._sanitize_relief(meta)
    return meta.get("relief_octaves", "absent")


for raw, want in ((2, 2), (9, 4), (2.6, 3), (1, "absent"), (1.4, "absent"),
                  (0, "absent"), ("x", "absent"), (True, "absent")):
    check(f"relief_octaves {raw!r} -> {want!r}", oct_meta(raw), want)

# ── [2] the reader ───────────────────────────────────────────────────────

print("\n[2] the reader")
SEED_MT = 1462636516
check("FNV-1a('mt') — the spec's hash, in this file", spec_fnv("mt"), SEED_MT)
check("the module's seed is the same hash of the AREA ID",
      hf.relief_seed("mt"), SEED_MT)
check("a bare mountain reads the defaults",
      hf.area_shape({"id": "mt", "meta": {"shape": "mountain"}}),
      ("mountain", 0.6, 160.0, SEED_MT))
check("no meta / plateau / junk -> None (the plateau)",
      [hf.area_shape({"id": "a"}), hf.area_shape({"meta": {"shape": "plateau"}}),
       hf.area_shape({"meta": {"shape": 3}})], [None, None, None])
check("the reader clamps a row the sanitizer never saw",
      hf.area_shape({"id": "mt", "meta": {"shape": "mountain",
                                          "roughness": 4,
                                          "ridge_wave_m": 2}})[:3],
      ("mountain", 1.0, 16.0))
check("octave waves of 160 m", waves(160), [160.0, 80.0, 40.0, 20.0, 10.0, 5.0])
check("octave waves of 16 m", waves(16), [16.0, 8.0, 4.0])
check("octave waves of 20 m", waves(20), [20.0, 10.0, 5.0])

# ── [3] hill ─────────────────────────────────────────────────────────────

print("\n[3] the hill")
SQ = square(0, 0, 200, 200)
HILL = {"id": "hl", "polygon": SQ, "height_m": 100.0, "falloff_m": 50.0,
        "meta": {"shape": "hill"}}
PLAT = {"id": "pl", "polygon": SQ, "height_m": 100.0, "falloff_m": 50.0,
        "meta": {}}
for (x, z), hill, plat in (((100, 10), 10.4, 20.0), ((100, 25), 50.0, 50.0),
                           ((100, 40), 89.6, 80.0), ((100, 60), 100.0, 100.0),
                           ((0, 100), 0.0, 0.0)):
    near(f"hill at ({x},{z})", hf.area_height_at(HILL, x, z), hill, 1e-9)
    near(f"plateau at ({x},{z})", hf.area_height_at(PLAT, x, z), plat, 1e-9)

# ── [4] mountain ─────────────────────────────────────────────────────────

print("\n[4] the mountain")
MOUNT = {"id": "mt", "polygon": SQ, "height_m": 100.0, "falloff_m": 50.0,
         "meta": {"shape": "mountain", "roughness": 0.5,
                  "ridge_wave_m": 16.0}}
P_CORNERS = [0.928077298217, -0.312172465026, 0.783779348247, -0.408483675681]
check("octave-0 corners at P from the spec's xorshift",
      [round(spec_rnd(SEED_MT, u, v), 12)
       for u, v in ((7, -1), (8, -1), (7, 0), (8, 0))], P_CORNERS)
check("...and the module's lattice agrees",
      [round(hf.lattice_noise(SEED_MT, u, v), 12)
       for u, v in ((7, -1), (8, -1), (7, 0), (8, 0))], P_CORNERS)
check("octave seeds", [hf.octave_seed(SEED_MT, i) for i in range(3)],
      [1462636516, 4117072285, 2476540758])
near("R(P) re-summed from the pinned octave numbers",
     (0.037818873319 + 0.5 * 0.894587576176 * 0.910707672716
      + 0.25 * 0.762896049249 * 0.217641401939) / 1.75, 0.278104114007, 1e-11)
near("R(P), the module", hf.ridge_field(SEED_MT, 16.0, 100, 60),
     0.278104114007, 1e-11)
near("h(P) = 100·(1 − 0.5·(1 − R))", hf.area_height_at(MOUNT, 100, 60),
     63.9052057004, 1e-9)
near("R(Q), the module", hf.ridge_field(SEED_MT, 16.0, 100, 25),
     0.274772147505, 1e-11)
near("h(Q) = 100·0.5·(1 − 0.5·(1 − R))", hf.area_height_at(MOUNT, 100, 25),
     31.8693036876, 1e-9)

SMOOTH = {**MOUNT, "meta": {"shape": "mountain", "roughness": 0.0}}
CANYON = {**MOUNT, "height_m": -100.0}
ROUGH1 = {**MOUNT, "id": "mt2",
          "meta": {"shape": "mountain", "roughness": 1.0}}
_over, _under, _rim, _missing, _smooth, _mirror = [], [], [], [], [], []
for j in range(-1, 102):
    for i in range(-1, 102):
        x, z = 2.0 * i, 2.0 * j
        h = hf.area_height_at(ROUGH1, x, z)
        hm = hf.area_height_at(MOUNT, x, z)
        if h is None or hm is None:
            if 0 < x < 200 and 0 < z < 200:
                _missing.append((x, z))
            continue
        if h > 100.0 or hm > 100.0:
            _over.append((x, z, h))
        if h < 0.0 or hm < 0.0:
            _under.append((x, z, h))
        # 1e-12, not 0.0: the projection onto an edge rounds (14.000…02), the
        # plateau of v11 carries the same 1e-15-sized distance there.
        if ((x in (0.0, 200.0) or z in (0.0, 200.0))
                and (abs(h) > 1e-12 or abs(hm) > 1e-12)):
            _rim.append((x, z, h))
        if hf.area_height_at(SMOOTH, x, z) != hf.area_height_at(HILL, x, z):
            _smooth.append((x, z))
        if hf.area_height_at(CANYON, x, z) != -hm:
            _mirror.append((x, z))
check("never above height_m (roughness 1 and 0.5)", _over, [])
check("never below 0", _under, [])
check("exactly 0 on the outline", _rim, [])
check("every point strictly inside the square is answered", _missing, [])
check("roughness 0 IS the hill, bit for bit", _smooth, [])
check("height −100 is the mirrored canyon, bit for bit", _mirror, [])
_r = [hf.ridge_field(SEED_MT, 160.0, 7.3 * k, -3.1 * k) for k in range(400)]
check("R stays in [0, 1] over 400 points", (min(_r) >= 0.0, max(_r) <= 1.0),
      (True, True))
check("...and actually varies (not a constant)", max(_r) - min(_r) > 0.3, True)

# ── [5] lattices ─────────────────────────────────────────────────────────

print("\n[5] one function, any lattice")
BIGM = {"id": "big", "polygon": [[10, 10], [240, 20], [230, 245], [20, 230]],
        "height_m": 220.0, "falloff_m": 90.0,
        "meta": {"shape": "mountain", "roughness": 0.7, "ridge_wave_m": 60.0}}
TILE = hf.rasterize_tile(0, 0, [BIGM], footprints=(), terrain_areas=[],
                         terrain_catalog={})
for step in (4.0, 8.0):
    field = hf.rasterize([BIGM], step_m=step)
    bad = []
    shared = 0
    for j in range(field["rows"]):
        for i in range(field["cols"]):
            x = field["origin_x"] + i * step
            z = field["origin_z"] + j * step
            if not (0 <= x <= 256 and 0 <= z <= 256):
                continue
            shared += 1
            ti = int(round((x - TILE["origin_x"]) / hf.TILE_STEP_M))
            tj = int(round((z - TILE["origin_z"]) / hf.TILE_STEP_M))
            if field["heights"][j][i] != TILE["heights"][tj][ti]:
                bad.append((x, z))
    check(f"the {int(step)} m overview equals the 2 m tile at all {shared} "
          f"shared points", bad, [])
check("the tile reaches into the mountain's height range",
      100.0 < max(max(r) for r in TILE["heights"]) <= 220.0, True)

# ── [6] relief octaves ───────────────────────────────────────────────────

print("\n[6] relief octaves")
SEED_G = 3792446982


def rp(octaves, wave=16.0):
    return (SEED_G, 1.0, wave, octaves)


check("relief_params carries the octave count",
      hf.relief_params("g", {"meta": {"relief_amplitude_m": 1.0,
                                      "relief_wave_m": 16.0,
                                      "relief_octaves": 3}}),
      (SEED_G, 1.0, 16.0, 3))
check("...and a junk count reads as 1",
      hf.relief_params("g", {"meta": {"relief_amplitude_m": 1.0,
                                      "relief_octaves": "x"}})[3], 1)
near("k = 1 is the v11 number", hf.micro_relief_at(rp(1), 20, 16),
     -0.461310363491, 1e-11)
near("octave 1 by hand",
     (spec_rnd(2151915455, 3, 2) * (1 - 0.118033988750)
      + spec_rnd(2151915455, 4, 2) * 0.118033988750) * (1 - 0.754877666247)
     + (spec_rnd(2151915455, 3, 3) * (1 - 0.118033988750)
        + spec_rnd(2151915455, 4, 3) * 0.118033988750) * 0.754877666247,
     0.135436440915, 1e-11)
near("k = 2", hf.micro_relief_at(rp(2), 20, 16), -0.262394762022, 1e-11)
near("k = 3", hf.micro_relief_at(rp(3), 20, 16), -0.152883234300, 1e-11)
check("k = 4 drops the 2 m octave: the k = 3 number",
      hf.micro_relief_at(rp(4), 20, 16), hf.micro_relief_at(rp(3), 20, 16))
_same = all(hf.micro_relief_at(rp(2, 4.0), 0.7 * k, 1.3 * k)
            == hf.micro_relief_at(rp(1, 4.0), 0.7 * k, 1.3 * k)
            for k in range(200))
check("wave 4, k = 2: the 2 m octave is dropped -> the k = 1 field exactly",
      _same, True)
_amp = max(abs(hf.micro_relief_at((SEED_G, 1.5, 32.0, 4), 1.7 * k, -0.9 * k))
           for k in range(2000))
check("k = 4 never leaves the amplitude", _amp <= 1.5, True)

# ── [7] the signature ────────────────────────────────────────────────────

print("\n[7] the signature covers every new field")
terrain_types.save_world_type({"kind": "g", "name": "G", "color": "#7ac74f",
                               "passable": True, "speed_factor": 1.0,
                               "meta": {}})
_ha = store.save_height_area({"polygon": SQ, "height_m": 100.0,
                              "falloff_m": 50.0, "meta": {}})
near("the plateau stands at 100 at P", hf.world_height(100, 60), 100.0, 1e-3)
_sigs = [store.height_sig()]
for meta in ({"shape": "hill"}, {"shape": "mountain"},
             {"shape": "mountain", "roughness": 0.5},
             {"shape": "mountain", "roughness": 0.5, "ridge_wave_m": 16}):
    store.save_height_area({**_ha, "meta": meta}, must_exist=True)
    _sigs.append(store.height_sig())
check("every shape edit moves height_sig", len(set(_sigs)), len(_sigs))
_r_p = hf.ridge_field(hf.relief_seed(_ha["id"]), 16.0, 100, 60)
near("...and the served ground follows: world_height at P is the mountain",
     hf.world_height(100, 60), 100.0 * (1 - 0.5 * (1 - _r_p)), 1.1e-3)
_ta = terrain.save_area({"kind": "g", "polygon": square(300, 0, 400, 100),
                         "meta": {"relief_amplitude_m": 1.0}})
_s1 = store.height_sig()
check("relief_basis carries [amplitude, wave, octaves]",
      [e["relief"] for e in store.relief_basis()], [[1.0, 32.0, 1]])
terrain.save_area({**_ta, "meta": {"relief_amplitude_m": 1.0,
                                   "relief_octaves": 3}})
check("...and relief_octaves moves height_sig", store.height_sig() != _s1, True)
check("relief_basis after the edit", [e["relief"] for e in store.relief_basis()],
      [[1.0, 32.0, 3]])

# ── [8] the old code ─────────────────────────────────────────────────────

print(f"\n[8] unchanged data bakes the same bits as commit {OLD_COMMIT}")
WORLD = {
    "areas": [{"id": "a1", "polygon": [[10, 10], [230, 20], [200, 240],
                                       [30, 200]],
               "height_m": 40, "falloff_m": 60, "meta": {}},
              {"id": "a2", "polygon": square(100, 100, 180, 170),
               "height_m": -12, "falloff_m": 5, "meta": {"label": "x"}}],
    "terrain": [{"kind": "grass", "polygon": square(0, 0, 256, 256),
                 "meta": {"relief_amplitude_m": 1.5, "relief_wave_m": 24}},
                {"kind": "road", "polygon": square(50, 50, 90, 90),
                 "meta": {}}],
}
PROBE = (
    "import json, sys, tempfile\n"
    "from app.core import paths\n"
    "paths.init(tempfile.mkdtemp())\n"
    "from app.core import heightfield as hf\n"
    "w = json.loads(sys.argv[1])\n"
    "cat = {'grass': {'passable': True, 'meta': {}},"
    " 'road': {'passable': True, 'meta': {}}}\n"
    "t = hf.rasterize_tile(0, 0, w['areas'], footprints=(),"
    " terrain_areas=w['terrain'], terrain_catalog=cat)\n"
    "f = hf.rasterize(w['areas'], step_m=4.0, terrain_areas=w['terrain'],"
    " terrain_catalog=cat)\n"
    "print(json.dumps([hf.HEIGHT_BAKE_VERSION, t['heights'], f['heights']]))\n")


def bake_with(root):
    env = {**os.environ, "PYTHONPATH": str(root)}
    out = subprocess.run([sys.executable, "-c", PROBE, json.dumps(WORLD)],
                         cwd=tempfile.mkdtemp(), env=env, capture_output=True,
                         text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


_old_root = Path(tempfile.mkdtemp(prefix="terrain-shape-old-"))
try:
    arch = subprocess.run(["git", "-C", str(REPO), "archive", OLD_COMMIT,
                           "app"], capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(_old_root)], input=arch.stdout,
                   check=True)
except (OSError, subprocess.CalledProcessError) as exc:
    print(f"  - SKIPPED: commit {OLD_COMMIT} not available ({exc})")
else:
    old = bake_with(_old_root)
    new = bake_with(REPO)
    check("the old code is v11, the new v12", (old[0], new[0]), (11, 12))
    check("tile (0,0): identical heights", new[1] == old[1], True)
    check("4 m overview: identical heights", new[2] == old[2], True)
    check("...and the world is not flat (the comparison means something)",
          max(max(r) for r in new[1]) > 30.0, True)

print(f"\n{CHECKED} checks, {len(FAILURES)} failures")
for f in FAILURES:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILURES else 0)
