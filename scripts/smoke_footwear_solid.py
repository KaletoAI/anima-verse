#!/usr/bin/env python3
"""Smoke: synthetic-insole fallback for FLAT solid shoe and boot meshes (``footwear_insole.analyse_solid_arrays``,
``footwear_source._strip_cap_of``, ``garment_footwear._insole_view``; INSOLE_VERSION 15).

Usage:  ./.venv/bin/python scripts/smoke_footwear_solid.py

No world DB, no hub, no server, no Blender: pure numpy on synthetic meshes and temporary ``prepared.glb`` files written
via ``glb_mesh.static_glb``.

Grid for length L = 0.26 m, width 0.08 m (z in [-0.04, 0.04]):
  STATIONS = 240, x_i = i * 0.26 / 239 (dx = 0.00108787 m);
  lateral columns nzc = int(240 * 0.08 / 0.26) = 73 over [-0.04, 0.04];
  k = NOMINAL_LENGTH_M / L = 0.26 / 0.26 = 1.0;
  AIR = AIR_SHARE * L = 0.025 * 0.26 = 0.0065 m; TOL = TOL_SHARE * L = 0.035 * 0.26 = 0.0091 m;
  SOLID_STACK_M = 0.025 m, SOLID_FLAT_MAX_M = 0.04 m;
  SOLID_HEEL_INSET_SHARE = 0.04 (0.04 L = 0.0104 m -> i >= ceil(0.04 * 239) = 10, x_10 = 10 * 0.26 / 239 =
  0.0108787 m; 10 heel stations 0..9 trimmed), SOLID_TOE_INSET_SHARE = 0.10 (0.90 L = 0.234 m -> i <= floor(0.90 *
  239) = 215, x_215 = 215 * 0.26 / 239 = 0.2338912 m; 24 toe stations 216..239 trimmed -> 206 active stations
  10..215 of 240).

Expected, by hand:
[M0] Constants: INSOLE_VERSION = 15, SOLID_STACK_M = 0.025, SOLID_FLAT_MAX_M = 0.04,
     SOLID_HEEL_INSET_SHARE = 0.04, SOLID_TOE_INSET_SHARE = 0.10.
[M1] Solid flat boot (``_footwear_fixtures.solid_flat_boot()``, L = 0.26, width 0.08, flat underside at y = 0,
     closed shaft over x in [0, 0.10] up to y = 0.20, closed forepart top at y = 0.06 over x in [0.10, 0.26], no inner
     surfaces; 2656 triangles = 416 bottom + 416 top + 1184 side walls + 320 back + 224 step + 96 toe):
     - Normal ``analyse_arrays``: frame heel at x = 0 (rear 15 % height 0.20 > front 0.06, end_ratio = 10/3 >= 1.5).
       Up-facing hits exist only on the outer top skin (0.20 for stations 0..91 where x_91 = 0.098996 < 0.10, and 0.06
       for stations 92..239 where x_92 = 0.100084 > 0.10), where height == topline so no station is open; seed at
       int(0.55 * 240) = 132 (x = 0.14360, height 0.06) tracks stations 92..239 (148 stations) and breaks at the
       0.14 > TOL 0.0091 jump at x = 0.10 -> insole_cover = 148 / 240 = 0.6166667 < 0.80, vamp_cover = 0.0,
       opening_share = 0.0 -> gates.ok False, refusal INSOLE_REFUSED, no ``solid`` key.
     - ``analyse_solid_arrays``: underside b_i = 0.0 at all 240 stations -> ground = 0.0, underside_rise_m over
       0.15..0.85 L = 0.0 <= 0.04; synthetic insole s = 0.0 + 0.025 / 1.0 = 0.025 m; s + AIR = 0.0315 m. Stations
       0..9 (x < 0.04 L) and 216..239 (x > 0.90 L) are trimmed to NaN; every column of the 206 kept stations 10..215
       has an outer-skin hit above 0.0315 (0.20 on stations 10..91, 0.06 on 92..215) -> ins = 0.025 in 206 x 73 =
       15 038 of the 240 x 73 = 17 520 sole cells -> insole_cover = 206 / 240 = 0.8583333 (>= 0.80). Profile holds
       0.025 on stations 10..215 (x_10 = 0.0108787 >= 0.04 L, x_215 = 0.2338912 <= 0.90 L) and None outside;
       vamp_cover = 1.0 (forefoot stations 216..239 without an insole cell interpolate the profile 0.025 and still
       carry the 0.06 vamp hit above 0.025 + 0.25 AIR); opening_share = 206 / 206 = 1.0 (topline >= 0.06 >= 0.0315 at
       every profile station); cavity_end_x = x_215 = 215 * 0.26 / 239 = 0.2338912 m (every roofed forefoot station
       149..215 has cavity 0.035 >= CAVITY_MIN_M 0.015, so it ends at the last insole station);
       kind = "closed", frame.flipped = False.
       Nominal (HEEL_SEAT_M / k = 0.04, PITCH_HEEL_SHARE * L = 0.026, BALL_SHARE * L = 0.1612 all lie inside
       [0.0108787, 0.2338912]): heel_seat_h_m = 0.025, insole_ball_h_m = 0.025, heel_rise_m = 0.0, pitch_deg = 0.0,
       shank_slope_deg = 0.0.
       Shaft: collar_h_raw = collar_h_nominal = 0.20 - 0.025 = 0.175 m (0.07 < 0.175 <= 0.22 -> class "ankle"),
       top_raw = 0.20, vamp_top_raw = 0.06, closed_share = 1.0, cap_removed = 160 (the 10 x 8 quads at y = 0.20 inside
       floor 0.20 - 0.02 * (0.20 - 0.06) = 0.1972). ``solid`` = {"stack_m": 0.025, "underside_rise_m": 0.0}; gates.ok
       True, refusal None.
     - ``footwear_source._strip_cap_of`` on a temp ``prepared.glb``: normal + footbed fail, solid fallback strips the
       160 shaft-cap triangles (removed = 160, changed GLB has 2656 - 160 = 2496 triangles) and re-runs
       ``analyse_solid_arrays``: trimmed ends 0..9 and 216..239 stay NaN (cavity None), open-shaft stations 10..91
       inside the closed shaft opening keep ins = 0.025 with roof = NaN (cavity None), vamp stations 92..215 keep
       cavity = 0.06 - 0.025 = 0.035 and cavity_end_x = 0.2338912; insole_cover lies within 0.01 below 206 / 240 =
       0.8583333 (>= 0.848, at most 1 % rim cells on z = +-half_w inside the stripped shaft empty), heel_seat_h_m =
       0.025, pitch_deg = 0.0, shaft.class = "ankle", shaft.cap_removed = 160, gates.ok = True, ``solid`` present;
       ``insole_map`` on the stripped mesh has all 10 x 73 = 730 heel-trim cells and 24 x 73 = 1752 toe-trim cells NaN,
       and rebuilds the 206 x 73 = 15 038 active cells at 0.025 (at most 1 % of them empty on the shaft wall planes).
     - ``footwear_source._step_insole`` writes ``insole.json`` with ``solid`` and sets ``solid: True`` on the step
       record; ``garment_footwear._insole_view`` forwards ``solid`` to ``info.insole``.
     - Solid flat low shoe (``solid_flat_boot(shaft=0.06, vamp_h=0.06)``, collar 0.06 - 0.025 = 0.035 <= 0.07 -> class
       "none", no shaft cap): ``analyse_arrays`` tracks the flat top skin everywhere, kind "open", strap_share 0 ->
       refused with STRAPLESS_REFUSED; ``_strip_cap_of`` recovers it via solid fallback with removed = 0, blob = None,
       insole_cover = 206 / 240 = 0.8583333, cavity_end_x = 0.2338912, profile stations 10..215, heel_seat_h_m = 0.025,
       shaft.class = "none", gates.ok = True.
[M2] Solid heeled shoes (excluded):
     - ``solid_flat_boot(arch_rise=0.05, arch_center=0.10)``: underside rises linearly 0 -> 0.05 on [0.05, 0.10] and
       falls 0.05 -> 0 on [0.10, 0.15] (0 elsewhere). Station 92 (x = 92 * 0.26 / 239 = 0.1000837 in [0.039, 0.221] =
       [0.15 L, 0.85 L]) has b_92 = 0.0499163 m > SOLID_FLAT_MAX_M 0.04 -> ``analyse_solid_arrays`` returns None;
       ``_strip_cap_of`` keeps the original INSOLE_REFUSED refusal (no ``solid`` key; the normal path strips its 160 lid triangles as before).
     - ``solid_flat_boot(arch_rise=0.05, arch_center=0.18)``: arch rise centred at 0.18 = 0.6923 L (0.3077 L from the
       toe end, inside 0.15..0.85 L) -> ``analyse_solid_arrays`` returns None (both halves 0.15..0.60 L from either end
       are checked).
     - ``wedge(solid=True)`` (flat bottom at 0, sloped top 0.09 -> 0.01 with no walls or roof above it): forefoot
       x >= 0.15 has top 0.01 <= s + AIR = 0.0315, so vamp_cover = 0.0 and insole_cover < 0.80 -> solid gates refuse,
       ``_strip_cap_of`` keeps the original STRAPLESS_REFUSED refusal.
[M3] Bare flat sole slab 1 cm thick (box [0, 0.26] x [0, 0.01] x [-0.04, 0.04]):
     - Normal ``analyse_arrays``: top at 0.01 tracked everywhere, kind "open", strap_share 0.0 < 0.08 -> refused with
       STRAPLESS_REFUSED.
     - ``analyse_solid_arrays``: underside flat at 0.0 (rise 0.0 <= 0.04), synthetic insole s = 0.025, s + AIR =
       0.0315 > 0.01 -> zero hits above s + AIR -> insole_cover = 0.0, vamp_cover = 0.0, opening_share = 0.0 ->
       gates.ok False (refusal INSOLE_REFUSED).
     - ``_strip_cap_of`` keeps the original STRAPLESS_REFUSED refusal unchanged (no ``solid`` key, blob None).
[M4] Normal hollow fixtures (``wedge()``, ``wedge(shaft=0.26, cap=True)``, ``flat_boot()``):
     - ``_strip_cap_of`` passes on the normal path: no ``solid`` key in the result (and ``_insole_view`` has
       ``solid: None``), ``wedge()`` and ``flat_boot()`` return removed = 0 and blob = None with numbers identical to
       ``analyse_arrays``, ``wedge(shaft=0.26, cap=True)`` strips 160 cap faces with numbers identical to
       ``analyse_arrays`` after ``strip_cap``.
"""
import hashlib
import json
import math
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import _footwear_fixtures as fx  # noqa: E402
from app.core import footwear_insole as fi  # noqa: E402
from app.core import footwear_source as fs  # noqa: E402
from app.core import garment_footwear as gf  # noqa: E402
from app.core import glb_mesh  # noqa: E402

FAILED = []


def check(label, got, expected):
    ok = got == expected
    print(f"  {'OK  ' if ok else 'FAIL'} {label}: {got!r}" + ("" if ok else f" (expected {expected!r})"))
    if not ok:
        FAILED.append(label)


def near(label, got, want, tol):
    ok = got is not None and math.isfinite(float(got)) and abs(float(got) - want) <= tol
    print(f"  {'OK  ' if ok else 'FAIL'} {label}: {got!r}" + ("" if ok else f" (expected {want} +- {tol})"))
    if not ok:
        FAILED.append(label)


def bare_slab(thickness: float = 0.01):
    """Axis-aligned flat sole slab [0, 0.26] x [0, thickness] x [-0.04, 0.04] tessellated on a 0.01 grid."""
    P, F = [], []

    def quad(a, b, c, d, facing):
        a, b, c, d = (np.asarray(v, np.float64) for v in (a, b, c, d))
        base = len(P)
        P.extend([a, b, c, d])
        flip = np.dot(np.cross(b - a, c - a), np.asarray(facing, np.float64)) < 0
        for t in ((0, 1, 2), (0, 2, 3)):
            F.append(tuple(base + i for i in ((t[0], t[2], t[1]) if flip else t)))

    xs = [round(0.01 * i, 10) for i in range(27)]
    zs = [round(-0.04 + 0.01 * j, 10) for j in range(9)]
    for x0, x1 in zip(xs[:-1], xs[1:]):
        for z0, z1 in zip(zs[:-1], zs[1:]):
            quad((x0, 0.0, z0), (x1, 0.0, z0), (x1, 0.0, z1), (x0, 0.0, z1), (0, -1, 0))
            quad((x0, thickness, z0), (x1, thickness, z0), (x1, thickness, z1), (x0, thickness, z1), (0, 1, 0))
        for z, facing in ((0.04, (0, 0, 1)), (-0.04, (0, 0, -1))):
            quad((x0, 0.0, z), (x1, 0.0, z), (x1, thickness, z), (x0, thickness, z), facing)
    for x, facing in ((0.0, (-1, 0, 0)), (0.26, (1, 0, 0))):
        for z0, z1 in zip(zs[:-1], zs[1:]):
            quad((x, 0.0, z0), (x, 0.0, z1), (x, thickness, z1), (x, thickness, z0), facing)
    return np.asarray(P, np.float64), np.asarray(F, np.int64)


def write_glb(folder: Path, name: str, P: np.ndarray, F: np.ndarray) -> Path:
    path = folder / name
    path.write_bytes(glb_mesh.static_glb(P, F, np.zeros((len(P), 2))))
    return path


def main() -> int:
    print("[M0] constants")
    check("INSOLE_VERSION / SOLID_STACK_M / SOLID_FLAT_MAX_M / INSETS",
          (fi.INSOLE_VERSION, fi.SOLID_STACK_M, fi.SOLID_FLAT_MAX_M,
           fi.SOLID_HEEL_INSET_SHARE, fi.SOLID_TOE_INSET_SHARE),
          (15, 0.025, 0.04, 0.04, 0.10))

    print("[M1] solid flat boot + solid flat low shoe")
    Pb, Fb = fx.solid_flat_boot()
    check("solid_flat_boot face count", len(Fb), 2656)
    normal = fi.analyse_arrays(Pb, Fb)
    check("normal analyse_arrays refused",
          (normal["gates"]["ok"], normal["gates"]["refusal"], "solid" in normal),
          (False, fi.INSOLE_REFUSED, False))
    near("normal insole_cover (148/240)", normal["insole_cover"], 148 / 240, 1e-6)

    solid = fi.analyse_solid_arrays(Pb, Fb)
    check("analyse_solid_arrays not None", solid is not None, True)
    if solid is not None:
        check("solid accepted + closed + unflipped",
              (solid["version"], solid["kind"], solid["frame"]["flipped"],
               solid["gates"]["ok"], solid["gates"]["refusal"]),
              (15, "closed", False, True, None))
        check("solid block", solid.get("solid"), {"stack_m": 0.025, "underside_rise_m": 0.0})
        near("solid insole_cover (206/240)", solid["insole_cover"], 206 / 240, 1e-6)
        near("solid vamp_cover", solid["vamp_cover"], 1.0, 1e-6)
        near("solid opening_share", solid["opening_share"], 1.0, 1e-6)
        near("solid cavity_end_x (x_215)", solid["cavity_end_x"], 215 * 0.26 / 239, 1e-6)
        pi = [i for i, v in enumerate(solid["profile"]) if v is not None]
        L_raw = float(solid["length_raw"])
        check("solid profile station indices (10..215, 206 stations)",
              (len(pi), pi[0], pi[-1]), (206, 10, 215))
        check("solid profile extent within [0.04 L, 0.90 L]",
              (solid["stations"][pi[0]] >= 0.04 * L_raw, solid["stations"][pi[-1]] <= 0.90 * L_raw),
              (True, True))
        nom = solid["nominal"]
        near("solid heel_seat_h_m", nom["heel_seat_h_m"], 0.025, 1e-6)
        near("solid insole_ball_h_m", nom["insole_ball_h_m"], 0.025, 1e-6)
        near("solid heel_rise_m", nom["heel_rise_m"], 0.0, 1e-6)
        near("solid pitch_deg", nom["pitch_deg"], 0.0, 1e-6)
        near("solid shank_slope_deg", nom["shank_slope_deg"], 0.0, 1e-6)
        sh = solid["shaft"]
        check("solid shaft class / cap_removed / has_shaft",
              (sh["class"], sh["cap_removed"], sh["has_shaft"]), ("ankle", 160, True))
        near("solid collar_h_nominal", sh["collar_h_nominal"], 0.175, 1e-6)
        near("solid closed_share", sh["closed_share"], 1.0, 1e-6)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        boot_glb = write_glb(root, "solid_boot.glb", Pb, Fb)
        res, removed, blob, Ps, Fs = fs._strip_cap_of(boot_glb)
        check("_strip_cap_of solid boot accepted + cap stripped",
              (res["gates"]["ok"], res["kind"], removed, blob is not None, len(Fs)),
              (True, "closed", 160, True, 2496))
        check("_strip_cap_of solid key", res.get("solid"), {"stack_m": 0.025, "underside_rise_m": 0.0})
        near("_strip_cap_of heel_seat_h_m", res["nominal"]["heel_seat_h_m"], 0.025, 1e-6)
        near("_strip_cap_of pitch_deg", res["nominal"]["pitch_deg"], 0.0, 1e-6)
        near("_strip_cap_of vamp_cover", res["vamp_cover"], 1.0, 1e-6)
        near("_strip_cap_of opening_share", res["opening_share"], 1.0, 1e-6)
        near("_strip_cap_of cavity_end_x (x_215)", res["cavity_end_x"], 215 * 0.26 / 239, 1e-5)
        pi_s = [i for i, v in enumerate(res["profile"]) if v is not None]
        Ls_raw = float(res["length_raw"])
        check("_strip_cap_of profile extent within [0.04 L, 0.90 L]",
              (len(pi_s), pi_s[0], pi_s[-1],
               res["stations"][pi_s[0]] >= 0.04 * Ls_raw, res["stations"][pi_s[-1]] <= 0.90 * Ls_raw),
              (206, 10, 215, True, True))
        # 206 of 240 stations carry the trimmed synthetic insole (206/240 = 0.8583333); inside the stripped shaft the
        # columns on the wall planes z = +-half_w lie on the opening polygon's edge, leaving at most 1 % rim cells empty
        check("_strip_cap_of insole_cover in [206/240 - 0.01, 206/240]",
              206 / 240 - 0.01 <= res["insole_cover"] <= 206 / 240 + 1e-6, True)
        check("_strip_cap_of shaft", (res["shaft"]["class"], res["shaft"]["cap_removed"]), ("ankle", 160))
        check("_strip_cap_of trimmed ends + open shaft cavity None, vamp cavity 0.035",
              (res["cavity"][5], res["cavity"][20], round(float(res["cavity"][180]), 6), res["cavity"][225]),
              (None, None, 0.035, None))
        imap = fi.insole_map(Ps, Fs, res)
        check("insole_map on stripped solid boot (trimmed ends NaN, <= 1 % active rim cells NaN)",
              (imap.shape,
               int(np.isnan(imap[:10]).sum()),
               int(np.isnan(imap[216:]).sum()),
               int(np.isnan(imap[10:216]).sum()) <= 0.01 * 206 * 73,
               round(float(np.nanmedian(imap)), 6)),
              ((240, 73), 10 * 73, 24 * 73, True, 0.025))
        view = gf._insole_view(res)
        check("_insole_view forwards solid", view.get("solid") if view else None,
              {"stack_m": 0.025, "underside_rise_m": 0.0})

        # Step record via _step_insole in throwaway world storage
        from app.core import paths
        paths.init(root / "world")
        d = fs.source_dir("solid_item", "0" * 12)
        d.mkdir(parents=True, exist_ok=True)
        prep = d / "prepared.glb"
        prep.write_bytes(boot_glb.read_bytes())
        fs._set_step(d, "mesh", {"accepted": True, "prepared_sha256": hashlib.sha256(prep.read_bytes()).hexdigest()})
        fs._step_insole("solid_item", "0" * 12, 0, d)
        step_rec = fs.step_record("solid_item", "0" * 12, "insole")
        stored_ins = json.loads((d / "insole.json").read_text(encoding="utf-8"))
        check("_step_insole record solid: True",
              (step_rec.get("accepted"), step_rec.get("solid"), step_rec.get("cap_removed"),
               step_rec.get("version"), bool(stored_ins.get("solid"))),
              (True, True, 160, 15, True))

        # Solid flat low shoe (STRAPLESS_REFUSED -> solid fallback without cap strip)
        Pl, Fl = fx.solid_flat_boot(shaft=0.06, vamp_h=0.06)
        low_norm = fi.analyse_arrays(Pl, Fl)
        check("solid low shoe normal refused (STRAPLESS_REFUSED)",
              (low_norm["gates"]["ok"], low_norm["gates"]["refusal"]), (False, fi.STRAPLESS_REFUSED))
        low_glb = write_glb(root, "solid_low.glb", Pl, Fl)
        lres, lrem, lblob, _, _ = fs._strip_cap_of(low_glb)
        check("_strip_cap_of solid low shoe",
              (lres["gates"]["ok"], lres["kind"], lres["shaft"]["class"], lrem, lblob is None,
               bool(lres.get("solid"))),
              (True, "closed", "none", 0, True, True))
        near("solid low shoe heel_seat_h_m", lres["nominal"]["heel_seat_h_m"], 0.025, 1e-6)
        near("solid low shoe insole_cover (206/240)", lres["insole_cover"], 206 / 240, 1e-6)
        near("solid low shoe cavity_end_x (x_215)", lres["cavity_end_x"], 215 * 0.26 / 239, 1e-5)
        pi_l = [i for i, v in enumerate(lres["profile"]) if v is not None]
        Ll_raw = float(lres["length_raw"])
        check("solid low shoe profile extent within [0.04 L, 0.90 L]",
              (len(pi_l), pi_l[0], pi_l[-1],
               lres["stations"][pi_l[0]] >= 0.04 * Ll_raw, lres["stations"][pi_l[-1]] <= 0.90 * Ll_raw),
              (206, 10, 215, True, True))

        print("[M2] solid heeled shoes excluded")
        Ph, Fh = fx.solid_flat_boot(arch_rise=0.05, arch_center=0.10)
        check("heeled solid boot (rear arch) -> None", fi.analyse_solid_arrays(Ph, Fh), None)
        Ph2, Fh2 = fx.solid_flat_boot(arch_rise=0.05, arch_center=0.18)
        check("heeled solid boot (front-half arch) -> None", fi.analyse_solid_arrays(Ph2, Fh2), None)
        heel_norm = fi.analyse_arrays(Ph, Fh)
        heel_glb = write_glb(root, "solid_heeled.glb", Ph, Fh)
        hres, hrem, hblob, _, _ = fs._strip_cap_of(heel_glb)
        check("_strip_cap_of heeled solid keeps original refusal",
              (hres["gates"]["ok"], hres["gates"]["refusal"], "solid" in hres, hrem, hblob is None),
              # the normal path strips the shaft's up-facing lid as it did before INSOLE_VERSION 15 (``cap_faces`` on
              # the refused analysis, 160 triangles); only the solid fallback is skipped
              (False, heel_norm["gates"]["refusal"], False, 160, False))

        Pw, Fw = fx.wedge(solid=True)
        wsolid = fi.analyse_solid_arrays(Pw, Fw)
        check("wedge(solid=True) solid gates refuse", wsolid is None or not wsolid["gates"]["ok"], True)
        wedge_glb = write_glb(root, "solid_wedge.glb", Pw, Fw)
        wres, wrem, wblob, _, _ = fs._strip_cap_of(wedge_glb)
        check("_strip_cap_of wedge(solid=True) keeps STRAPLESS_REFUSED",
              (wres["gates"]["ok"], wres["gates"]["refusal"], "solid" in wres, wrem, wblob is None),
              (False, fi.STRAPLESS_REFUSED, False, 0, True))

        print("[M3] bare flat sole slab 1 cm thick")
        Ps_slab, Fs_slab = bare_slab(0.01)
        slab_norm = fi.analyse_arrays(Ps_slab, Fs_slab)
        check("bare slab normal STRAPLESS_REFUSED",
              (slab_norm["gates"]["ok"], slab_norm["gates"]["refusal"]), (False, fi.STRAPLESS_REFUSED))
        slab_solid = fi.analyse_solid_arrays(Ps_slab, Fs_slab)
        check("bare slab solid refused",
              slab_solid is None or (not slab_solid["gates"]["ok"] and slab_solid["insole_cover"] == 0.0), True)
        slab_glb = write_glb(root, "bare_slab.glb", Ps_slab, Fs_slab)
        sres, srem, sblob, _, _ = fs._strip_cap_of(slab_glb)
        check("_strip_cap_of bare slab keeps original refusal",
              (sres["gates"]["ok"], sres["gates"]["refusal"], "solid" in sres, srem, sblob is None),
              (False, fi.STRAPLESS_REFUSED, False, 0, True))

        print("[M4] normal hollow fixtures unchanged")
        for label, (Pm, Fm), want_cap in (
            ("wedge pump", fx.wedge(), 0),
            ("flat_boot", fx.flat_boot(), 0),
            ("capped hollow boot", fx.wedge(shaft=0.26, cap=True), 160),
        ):
            h_glb = write_glb(root, f"{label.replace(' ', '_')}.glb", Pm, Fm)
            Pg, Fg = glb_mesh.static_arrays(h_glb.read_bytes())[:2]
            expected = fi.analyse_arrays(Pg, Fg)
            if want_cap:
                Pg2, Fg2, c_rem = fi.strip_cap(Pg, Fg, expected)
                expected = fi.analyse_arrays(Pg2, Fg2)
                expected["shaft"]["cap_removed"] = c_rem
            got, got_rem, got_blob, _, _ = fs._strip_cap_of(h_glb)
            check(f"{label}: accepted, no solid key, cap={want_cap}",
                  (got["gates"]["ok"], "solid" in got, got_rem, got_blob is not None,
                   gf._insole_view(got).get("solid")),
                  (True, False, want_cap, want_cap > 0, None))
            near(f"{label}: heel_seat_h_m unchanged",
                 got["nominal"]["heel_seat_h_m"], expected["nominal"]["heel_seat_h_m"], 1e-6)
            near(f"{label}: pitch_deg unchanged",
                 got["nominal"]["pitch_deg"], expected["nominal"]["pitch_deg"], 1e-6)
            near(f"{label}: insole_cover unchanged", got["insole_cover"], expected["insole_cover"], 1e-6)

    if FAILED:
        print(f"\n{len(FAILED)} check(s) failed: {FAILED}")
        return 1
    print("\nALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
