#!/usr/bin/env python3
"""Smoke: the template fit's unrigged partner (app/core/template_fit/partner.py) and the foot set down from tiptoe
(app/core/template_fit/fit.py ``tiptoe_pitch`` / ``pitch_rotation``).

Usage:  ./.venv/bin/python scripts/smoke_template_partner.py

No world, no hub, no fit run: the fitted pose is written by hand from the template's own mesh.

Expected, by hand:
[1] ``pitch_rotation((0, -1), 30 deg)``: toes towards -Y, so the heel lies behind at +Y: (0, 1, 0) -> (0, cos 30,
    sin 30) = (0, 0.866025, 0.5); the side axis (1, 0, 0) stays. Pitch 0 -> the identity.
[2] ``tiptoe_pitch`` on the template's left foot turned rigidly about the side axis: 20 deg -> 20 deg for both, up to
    1 deg less: the bands' middles also lie dx to the side of each other, which the turn leaves, so over a length L it
    reads atan(sin 20 / sqrt(cos^2 20 + (dx / L)^2)) = 19.1 deg for dx = 0.3 L (the toe pads); untouched -> (0, 0);
    3 deg (< TIPTOE_MIN_DEG 4) -> (0, 0); -20 deg (toes up) -> (0, 0).
[3] The pose P = the template with everything of the left arm turned 40 deg about its shoulder, box centred on the origin, feet on
    z = 0, H = its height. Source = P in a mesher's frame (glTF, y up), half the size and shifted by (1, 2, 3):
    (x / 2 + 1, z / 2 + 2, -y / 2 + 3). Rigged = the template's rest mesh with its atlas. ``partner`` = the source's
    positions at every corner (+-0.02 mm; float32), the rigged faces and UVs.
[4] A vertex split off inside an atlas triangle (weights 0.5 / 0.3 / 0.2) -> ``on_template`` gives the point
    0.5 A + 0.3 B + 0.2 C (+-0.01 mm).
[5] Another body (the rigged mesh 1.6 x as wide: edges along x and z change their ratio by up to 60 %) -> PartnerError.
[6] A slider body (``body_shape`` in its meta) or another rigger's (no template id) -> the unrigged bytes unchanged.
"""
import math
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import paths  # noqa: E402

FAILED = []


def check(cond, label):
    print(("  OK   " if cond else "  FAIL ") + label)
    if not cond:
        FAILED.append(label)


def gltf(p):
    return np.column_stack([p[:, 0], p[:, 2], -p[:, 1]])


def main() -> int:
    from app.core import body_templates as bt, glb_mesh
    from app.core.template_fit import fit, partner as pt

    template_id = "hm08_anny_frozen"
    arrays = bt.load_arrays(bt.get_template(template_id))
    V, F = np.asarray(arrays["V0"], np.float64), np.asarray(arrays["F"], np.int64)
    UV, FL = np.asarray(arrays["UV"], np.float64), np.asarray(arrays["FL"], np.int64)
    names = [str(n) for n in arrays["bone_names"]]
    main_bone = np.asarray(arrays["W52"]).argmax(axis=1)

    print("[1] pitch_rotation")
    R = fit.pitch_rotation(np.array([0.0, -1.0]), math.radians(30))
    check(np.allclose(R @ [0, 1, 0], [0, math.cos(math.radians(30)), 0.5], atol=1e-9)
          and np.allclose(R @ [1, 0, 0], [1, 0, 0], atol=1e-12), "the heel goes up, the side axis stays")
    check(np.array_equal(fit.pitch_rotation(np.array([0.0, -1.0]), 0.0), np.eye(3)), "pitch 0: identity")

    print("[2] tiptoe_pitch")
    foot = np.isin(main_bone, [names.index("mixamorig:LeftFoot"), names.index("mixamorig:LeftToeBase")])

    def turned(deg):
        x = V.copy()
        c = V[foot].mean(axis=0)
        x[foot] = (V[foot] - c) @ fit.pitch_rotation(np.array([0.0, -1.0]), math.radians(deg)).T + c
        return tuple(math.degrees(a) for a in fit.tiptoe_pitch(V, x, foot))
    got = turned(20)
    check(all(19.0 <= a <= 20.05 for a in got), f"20 deg read as {got}")
    for deg in (0, 3, -20):
        check(turned(deg) == (0.0, 0.0), f"{deg} deg: a flat foot")

    print("[3] partner")
    arm = np.isin(main_bone, [i for i, n in enumerate(names) if n.startswith("mixamorig:Left")
                              and any(k in n for k in ("Arm", "Hand"))])
    shoulder = V[arm][np.argmin(np.abs(V[arm][:, 0]))]
    a = math.radians(40)
    P = V.copy()
    P[arm] = (V[arm] - shoulder) @ np.array([[math.cos(a), 0, -math.sin(a)], [0, 1, 0], [math.sin(a), 0, math.cos(a)]]) + shoulder
    lo, hi = P.min(axis=0), P.max(axis=0)
    P -= [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]]
    height = float(hi[2] - lo[2])

    corner = np.zeros(len(UV), np.int64)
    corner[FL.ravel()] = F.ravel()
    uvs = np.column_stack([UV[:, 0], 1.0 - UV[:, 1]])
    want = gltf(P)[corner] / 2 + [1, 2, 3]
    source = glb_mesh.static_glb(want, FL, uvs)
    rigged = glb_mesh.static_glb(gltf(V)[corner], FL, uvs)
    meta = {"rig_metrics": {"template_id": template_id, "height_m": height}}
    pt.remember(source, SimpleNamespace(template_id=template_id, height_m=height, vertices_posed=P))
    back = glb_mesh.body_arrays(pt.partner(rigged, source, meta))
    off = float(np.linalg.norm(back.positions - want, axis=1).max()) * 1000
    check(off <= 0.02, f"the source's own positions, worst {off:.4f} mm")
    check(np.array_equal(back.faces, FL) and np.allclose(back.uvs, uvs, atol=1e-6), "the rigged faces and UVs")

    print("[4] a vertex between three")
    pick = FL[1000]
    v3, w3 = pt.on_template((np.array([0.5, 0.3, 0.2]) @ uvs[pick])[None], template_id)
    d = np.linalg.norm(w3[0] @ V[v3[0]] - np.array([0.5, 0.3, 0.2]) @ V[F[1000]]) * 1000
    check(d <= 0.01, f"off by {d:.5f} mm")

    print("[5] another body")
    try:
        pt.partner(glb_mesh.static_glb(gltf(V * [1.6, 1, 1])[corner], FL, uvs), source, meta)
        check(False, "refused")
    except pt.PartnerError as exc:
        check(True, f"refused: {exc}")

    print("[6] no template fit")
    check(pt.partner(rigged, source, {**meta, "body_shape": {"x": 1}}) is source, "a slider body")
    check(pt.partner(rigged, source, {"rig_metrics": {}}) is source, "another rigger")

    print(f"\nFAILED: {FAILED}" if FAILED else "\nALL OK")
    return 1 if FAILED else 0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="av-partner-") as tmp:
        paths.init(tmp)
        sys.exit(main())
