#!/usr/bin/env python3
"""The 2026-12-12 Build-all repairs (owner): soft stretch, the clicked re-mesh of a shoe, the push out of the body.

Usage: ./.venv/bin/python scripts/smoke_build_reroll_2026_12_12.py

No server, no world, no hub (``paths.init`` on a temp dir).

[1] ``garment_template.stretch_soft`` (limit ``THRESHOLDS["stretch_max"]`` 1.3; soft while < 3.0, at most 40 edges
    over 1.3 and p99 <= 1.10 — measured on Anima Divide: Rosi 1.564 / 2 edges / p99 1.04, Dario 1.974 / 24 / 1.086,
    Ragna 2.306 / 24 / 1.034 soft; Glut's gloves p99 1.125 and Liv's dress 4.156 hard):
      1.2 (under the limit) -> False; 1.974/24/1.086 -> True; 2.306/24/1.034 -> True; 1.5/2/1.125 -> False (p99);
      4.156/10/1.05 -> False (>= 3.0); 2.0/41/1.05 -> False (41 > 40); missing p99 -> False.
    ``judge_build`` on 1.974/24/1.086: the stretch row is not a gate, ``warn`` True, ``ok`` False; and
    ``stretch_warning`` of a record with that row -> {value 1.974, limit 1.3, edges 24}. On 4.156: gate True, no warn.
[2] ``garment_footwear._remesh_due`` is True only for: not ok, default run (wanted None), clicked
    (``garments.CLICKED_RUN``), "mesh" not yet in ran, step "mesh" or "insole", failure ``footwear_source.GATE``.
    Each condition flipped alone -> False (6 cases), all held -> True.
[3] ``accessory_band.clear_inside`` on a closed axis-aligned cube [-0.1, 0.1]^3 (12 faces, outward winding):
    point (0.09, 0, 0) is 10 mm inside the +x face -> moved to cp + n * 0.002 = (0.102, 0, 0); point (0.15, 0, 0)
    outside stays; point (0.099, 0.099, 0) (1 mm inside both +x and +y) ends outside (signed distance >= 0).
[4] ``accessory_pendant.pose_check(all_faces=...)``: a vertex counts inside only where BOTH readings agree —
    covered by ``np.maximum`` of the two signed distances, checked directly: with ``Fb`` a wrong half of the cube
    (the +x face flipped inward) the point (0.102, 0, 0) reads -2 mm against Fb, +2 mm against every face ->
    max = +2 mm (outside).
[5] ``garment_cut_texture.prefill_colour`` lifts a pre-fill whose largest channel is under ``PREFILL_MIN_DARK`` 16 by
    (16 - max), hue kept: (0,0,0) -> (16,16,16); (12,13,13) -> (15,16,16); (19,8,3) stays; (250,250,250) is 5 from
    white < ``PREFILL_MIN_DIST`` 40 -> 255 - 5 * 40/5 = 215 each.
[6] ``garment_cut_texture.front_outlier``: a rejected back entry with two answers failing only weave/grain -> True
    (Kai 2026-12-12: 6.32 / 4.11 and 6.27 / 3.56 against 1.43 / 0.96); one such answer -> False; two answers where
    one also fails "colour" -> False; a "ready" back -> False; None -> False. ``reused_jobs`` then keeps no front
    answer: checked on a temp record (front "ready" with its raw file, back as above) -> {} ; with one weave-only
    back answer -> {"front": ...}.
"""
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FAIL = []


def check(label, got, want):
    ok = got == want
    print(f"  {'OK  ' if ok else 'FAIL'} {label}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok:
        FAIL.append(label)


def cube():
    P = np.array([[x, y, z] for x in (-0.1, 0.1) for y in (-0.1, 0.1) for z in (-0.1, 0.1)], float)
    idx = {tuple(np.sign(p).astype(int)): i for i, p in enumerate(P)}
    F = []
    for ax in range(3):
        for s in (-1, 1):
            o = [a for a in range(3) if a != ax]
            quad = []
            for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                k = [0, 0, 0]
                k[ax], k[o[0]], k[o[1]] = s, u, v
                quad.append(idx[tuple(k)])
            a, b, c, d = quad
            tri = [[a, b, c], [a, c, d]]
            for t in tri:
                n = np.cross(P[t[1]] - P[t[0]], P[t[2]] - P[t[0]])
                F.append(t if n[ax] * s > 0 else t[::-1])
    return P, np.array(F, np.int64)


with tempfile.TemporaryDirectory() as tmp:
    from app.core import paths
    paths.init(storage_dir=Path(tmp))
    from app.core import garment_template as gt, garment_footwear as gfw, footwear_source, accessory_band as ab
    from app.core.garments import CLICKED_RUN
    from app.core.garment_shell import signed_distance

    print("[1] soft stretch")
    def d(v, e, p):
        out = {"stretch_max": v, "stretch_at": {"over_1_3": e}}
        if p is not None:
            out["stretch_p99"] = p
        return out
    check("1.2 under the limit", gt.stretch_soft(d(1.2, 0, 1.0)), False)
    check("Dario 1.974/24/1.086", gt.stretch_soft(d(1.974, 24, 1.086)), True)
    check("Ragna 2.306/24/1.034", gt.stretch_soft(d(2.306, 24, 1.034)), True)
    check("p99 1.125", gt.stretch_soft(d(1.5, 2, 1.125)), False)
    check("4.156 >= 3.0", gt.stretch_soft(d(4.156, 10, 1.05)), False)
    check("41 edges", gt.stretch_soft(d(2.0, 41, 1.05)), False)
    check("no p99", gt.stretch_soft(d(2.0, 10, None)), False)
    rows = gt.judge_build({"drape": d(1.974, 24, 1.086)})
    sr = next(r for r in rows if r["check"] == "stretch_max")
    check("soft row gate/warn/ok", (sr["gate"], sr.get("warn"), sr["ok"]), (False, True, False))
    check("stretch_warning", gt.stretch_warning({"rows": rows, "metrics": {"drape": d(1.974, 24, 1.086)}}),
          {"value": 1.974, "limit": 1.3, "edges": 24})
    hr = next(r for r in gt.judge_build({"drape": d(4.156, 10, 1.05)}) if r["check"] == "stretch_max")
    check("hard row gate/warn", (hr["gate"], hr.get("warn")), (True, None))

    print("[2] clicked re-mesh of a shoe")
    base = {"ok": False, "step": "insole", "failure": footwear_source.GATE}
    tok = CLICKED_RUN.set(True)
    try:
        check("all held", gfw._remesh_due(base, None, ["insole"]), True)
        check("step mesh", gfw._remesh_due({**base, "step": "mesh"}, None, []), True)
        check("ok", gfw._remesh_due({**base, "ok": True}, None, []), False)
        check("wanted steps", gfw._remesh_due(base, ["insole"], []), False)
        check("already meshed", gfw._remesh_due(base, None, ["mesh", "insole"]), False)
        check("other step", gfw._remesh_due({**base, "step": "texture"}, None, []), False)
        check("backend failure", gfw._remesh_due({**base, "failure": footwear_source.BACKEND}, None, []), False)
    finally:
        CLICKED_RUN.reset(tok)
    check("not clicked", gfw._remesh_due(base, None, []), False)

    print("[3] clear_inside")
    P, F = cube()
    X = np.array([[0.09, 0, 0], [0.15, 0, 0], [0.099, 0.099, 0]])
    Y = ab.clear_inside(X, P, F, F, 0.002)
    check("10 mm inside -> 2 mm out", np.round(Y[0], 6).tolist(), [0.102, 0.0, 0.0])
    check("outside stays", Y[1].tolist(), [0.15, 0.0, 0.0])
    check("corner ends outside", bool(signed_distance(Y[2:3], P, F, kq=12)[0] >= 0), True)

    print("[4] both readings")
    Fwrong = F.copy()
    plusx = [i for i, t in enumerate(F) if np.allclose(P[t][:, 0], 0.1)]
    Fwrong[plusx] = Fwrong[plusx][:, ::-1]
    q = np.array([[0.102, 0, 0]])
    a = float(signed_distance(q, P, Fwrong, kq=12)[0])
    b = float(signed_distance(q, P, F, kq=12)[0])
    check("Fb reading -2 mm", round(a * 1000, 3), -2.0)
    check("max of both +2 mm", round(max(a, b) * 1000, 3), 2.0)

    print("[5] prefill")
    from app.core import garment_cut_texture as gct
    check("black lifted", gct.prefill_colour({"rgb": [0, 0, 0]}), (16, 16, 16))
    check("12,13,13 lifted", gct.prefill_colour({"rgb": [12, 13, 13]}), (15, 16, 16))
    check("19,8,3 kept", gct.prefill_colour({"rgb": [19, 8, 3]}), (19, 8, 3))
    check("near white darkened", gct.prefill_colour({"rgb": [250, 250, 250]}), (215, 215, 215))

    print("[6] front outlier")
    def att(*failed):
        return {"state": "rejected", "metrics": {"gates": [{"gate": "colour", "ok": "colour" not in failed}]
                                                 + [{"gate": g, "ok": False} for g in failed if g != "colour"]}}
    two = {"state": "rejected", "attempts": [att("weave", "grain"), att("weave", "grain")]}
    check("two weave-only backs", gct.front_outlier(two), True)
    check("one", gct.front_outlier({"state": "rejected", "attempts": [att("weave")]}), False)
    check("one also colour", gct.front_outlier({"state": "rejected", "attempts": [att("weave"),
                                                                                  att("weave", "colour")]}), False)
    check("ready back", gct.front_outlier({**two, "state": "ready"}), False)
    check("none", gct.front_outlier(None), False)
    import json as _json
    sig = "abcdef012345"
    stem = gct._stem("Demo", "item_x", sig)
    gct._file(stem, ".raw_front.png").parent.mkdir(parents=True, exist_ok=True)
    gct._file(stem, ".raw_front.png").write_bytes(b"x")
    rec_path = gct._file(stem, ".json")
    for label, back, want in (("outlier: front rendered anew", two, []),
                              ("one weave back: front kept", {"state": "rejected", "attempts": [att("weave")]},
                               ["front"])):
        rec_path.write_text(_json.dumps({"jobs": {"front": {"state": "ready"}, "back": back}}), encoding="utf-8")
        check(f"reused_jobs {label}", sorted(gct.reused_jobs("Demo", "item_x", sig, ["front", "back"])), want)

if FAIL:
    print(f"\n{len(FAIL)} check(s) failed: {FAIL}")
    sys.exit(1)
print("\nall checks passed")
