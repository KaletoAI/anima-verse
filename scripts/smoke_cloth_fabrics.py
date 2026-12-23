#!/usr/bin/env python3
"""Smoke: the cloth a worn piece moves as (``cloth_fabrics``), and the hidden body under the clothing
(``glb_mesh.rewrite_body_primitives`` ``under`` + ``garment_assembly._hidden_faces``), contract
``docs/schnittstellen-3d.md`` § A3a (``extras.garment.cloth``, ``body_under``).

Usage:  ./.venv/bin/python scripts/smoke_cloth_fabrics.py

No storage, no world DB, no server: plain functions and the hand-built GLB of ``smoke_glb_rewrite_body.fixture``
(meshes 0 = [A, B] on node 0, 1 = [C] on node 1, 2 = the attached part; body primitive order A = 0, B = 1, C = 2;
A = the triangle (0,0,0) (1,0,0) (0,1,0), B = A + (2,0,0)).

Expected, by hand:
[F] the fabric rule — the template fabric wins unless it is ``medium``, then the material preset, then ``medium``:
    flowing + denim -> silk; stiff + leather -> stiff; leather_rough -> leather; sheer -> sheer;
    medium + denim -> stiff; medium + knit -> knit; medium + cotton -> medium; medium + none -> medium;
    no template + leather -> leather; no template + metal -> None (rigid); no template + none -> medium.
[C] ``cloth_of``: a flowing top with fit 0 and sleeve_fit 0.5 -> {fabric silk, bend 0.15, friction 0.2, drag 1.2,
    settle 25, reach 0.03 (the schema default of ``cloth_motion.reach_cm_silk``, 3 cm, with no world setting),
    body_reach 0.03 x 0 = 0, sleeve_reach 0.03 x 0.5 = 0.015, opening_band 0.05 (a top has a neckline; the default
    5 cm)}; a flowing top without fit fields -> the fields' defaults 0.3 / 0.3: body and sleeve 0.009; a skirt (no
    neckline, no sleeve_fit) of denim with fit absent -> opening_band 0, sleeve_reach = reach (a kind without the field
    is loose) = 0.01; a piece without a template (cotton preset) -> body = sleeve = reach 0.02, band 0. A bra, tights,
    briefs or gloves (any fabric) -> None; a shell piece -> None; an own-mesh metal piece -> None. ``state_key``:
    "silk.r30.b0.s15.o50.e0.v4" / "rigid.v4" (VERSION 4, mm; seam in %). The seam: edge_seam 0.6 on a top -> seam
    0.6 and ".e60" in the key; 3 -> clamped to 1; a piece without a template -> 0; edge_seam is no part of the drape key
    (``garment_template.keyed_params``, ``MOTION_ONLY``).
[R] the world's reach, read live: reach_cm_silk 5 -> 0.05 m and the fit-0 top's key "silk.r50.b0.s25.o50.e0.v4" (a
    change re-assembles); opening_band_cm 8 -> 0.08 m, 0 -> 0, 40 -> clamped to 20 cm = 0.2 m;
    100 -> clamped to 15 cm = 0.15 m; 0 -> clamped to 0.2 cm = 0.002 m; "x" -> the default 0.03 m; every fabric of
    ``FABRICS`` has a schema field (``field_default`` answers) with a default inside the clamp.
[H] ``_hidden_faces``: before [[0,1,2],[0,2,3],[1,2,3]], after [[0,1,2],[1,2,3]] -> {0: [[0,2,3]]}; an unchanged
    primitive -> no entry.
[U1] rewrite {0: A' = the unit square (0,0,0) (1,0,0) (1,1,0) (0,1,0), drawn face [0,1,2]}, under {0: [[0,2,3]]}:
    4 meshes, the last named "body_under" with extras {body_under: true}; no node names mesh 3; its one primitive
    has the indices [0, 2, 3] and the SAME POSITION accessor as mesh 0 primitive 0 (shared, not copied);
    ``body_primitive_arrays`` still reads 3 primitives (the hidden mesh is no body), A' with the faces [[0,1,2]].
[U2] rewrite {1: B without a face}, under {1: [[0,1,2]]}: mesh 0 keeps A alone; the hidden primitive's POSITION
    reads B's vertices (2,0,0) (3,0,0) (2,1,0); 2 body primitives (A, C).
[U3] under {1: ...} while only primitive 0 is replaced -> ValueError.
"""
from __future__ import annotations

import importlib.util
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import cloth_fabrics, glb_mesh  # noqa: E402
from app.core import garment_template as gt  # noqa: E402
from app.core.model_validate import parse_glb  # noqa: E402

FAILED: list = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(("ok   " if ok else "FAIL ") + label + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        FAILED.append(label)


def fixture() -> bytes:
    spec = importlib.util.spec_from_file_location("rewrite_smoke", ROOT / "scripts" / "smoke_glb_rewrite_body.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.fixture()


def main() -> int:
    print("[F] the fabric rule")
    cases = [(("flowing", "denim"), "silk"), (("stiff", "leather"), "stiff"), (("leather_rough", None), "leather"),
             (("sheer", None), "sheer"), (("medium", "denim"), "stiff"), (("medium", "knit"), "knit"),
             (("medium", "cotton"), "medium"), (("medium", None), "medium"), ((None, "leather"), "leather"),
             ((None, "metal"), None), ((None, None), "medium")]
    for (fabric, preset), want in cases:
        got = cloth_fabrics.fabric_of({"fabric": fabric} if fabric else None, preset)
        check(f"{fabric} + {preset} -> {want}", got == want, f"got {got}")

    print("[C] cloth_of")
    tight = {"kind": "top", "fabric": "flowing", "fit": 0.0, "sleeve_fit": 0.5}
    top = cloth_fabrics.cloth_of(tight, None)
    check("tight flowing top", top == {"fabric": "silk", "bend": 0.15, "friction": 0.2, "drag": 1.2, "settle": 25.0,
                                       "reach": 0.03, "body_reach": 0.0, "sleeve_reach": 0.015, "opening_band": 0.05,
                                       "seam": 0.0}, top)
    plain = cloth_fabrics.cloth_of({"kind": "top", "fabric": "flowing"}, None)
    check("fit defaults 0.3", (plain["body_reach"], plain["sleeve_reach"]) == (0.009, 0.009), plain)
    skirt = cloth_fabrics.cloth_of({"kind": "skirt", "fabric": "stiff"}, None)
    check("a skirt has no opening, sleeves count loose", (skirt["opening_band"], skirt["sleeve_reach"]) == (0.0, 0.01), skirt)
    seamed = cloth_fabrics.cloth_of(dict(tight, edge_seam=0.6), None)
    check("edge_seam 0.6", seamed["seam"] == 0.6 and ".e60." in cloth_fabrics.state_key(seamed), seamed)
    check("edge_seam clamped", cloth_fabrics.cloth_of(dict(tight, edge_seam=3), None)["seam"] == 1.0)
    check("edge_seam is not in the drape key", "edge_seam" not in gt.keyed_params(dict(tight, edge_seam=0.6)))
    own = cloth_fabrics.cloth_of(None, "cotton", mesh_mode="own_mesh")
    check("no template: no seam", own["seam"] == 0.0, own)
    check("no template: the full reach", (own["body_reach"], own["sleeve_reach"], own["opening_band"]) == (0.02, 0.02, 0.0), own)
    for kind in ("bra", "tights", "briefs", "gloves"):
        check(f"{kind} stays skinned", cloth_fabrics.cloth_of({"kind": kind, "fabric": "flowing"}, None) is None)
    check("shell stays skinned", cloth_fabrics.cloth_of(None, "cotton", mesh_mode="shell") is None)
    check("metal stays skinned", cloth_fabrics.cloth_of(None, "metal", mesh_mode="own_mesh") is None)
    check("state keys", (cloth_fabrics.state_key(top), cloth_fabrics.state_key(None)) == ("silk.r30.b0.s15.o50.e0.v4", "rigid.v4"),
          (cloth_fabrics.state_key(top), cloth_fabrics.state_key(None)))

    print("[R] the world's reach")
    from app.core import config
    from app.core.config_schema import field_default
    for cm, want in ((5, 0.05), (100, 0.15), (0, 0.002), ("x", 0.03)):
        config._CONFIG["cloth_motion"] = {"reach_cm_silk": cm}
        check(f"reach_cm_silk {cm!r} -> {want} m", cloth_fabrics.reach_m("silk") == want, cloth_fabrics.reach_m("silk"))
    config._CONFIG["cloth_motion"] = {"reach_cm_silk": 5}
    key = cloth_fabrics.state_key(cloth_fabrics.cloth_of(tight, None))
    check("a new reach is a new assembly key", key == "silk.r50.b0.s25.o50.e0.v4", key)
    for cm, want in ((8, 0.08), (0, 0.0), (40, 0.2)):
        config._CONFIG["cloth_motion"] = {"opening_band_cm": cm}
        check(f"opening_band_cm {cm} -> {want} m", cloth_fabrics.opening_band_m() == want, cloth_fabrics.opening_band_m())
    config._CONFIG.pop("cloth_motion", None)
    lo, hi = cloth_fabrics.REACH_LIMITS_CM
    for fabric in cloth_fabrics.FABRICS:
        d = float(field_default(cloth_fabrics.REACH_SECTION, f"reach_cm_{fabric}"))
        check(f"{fabric} has a reach setting inside the clamp", lo <= d <= hi, d)

    print("[H] the hidden faces")
    from app.core.garment_assembly import _hidden_faces
    before = glb_mesh.Prim(positions=np.zeros((4, 3)), faces=np.array([[0, 1, 2], [0, 2, 3], [1, 2, 3]]),
                           attributes={}, joints=np.zeros((0, 4)), weights=np.zeros((0, 4)), targets=[], joint_names=[])
    after = replace(before, faces=np.array([[0, 1, 2], [1, 2, 3]]))
    got = _hidden_faces([before, before], {0: after, 1: before})
    check("lost faces of the replaced primitive", set(got) == {0} and got[0].tolist() == [[0, 2, 3]], got)

    base = fixture()
    prims = glb_mesh.body_primitive_arrays(base)

    print("[U1] a primitive with hidden faces")
    square = replace(prims[0], positions=np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], float),
                     faces=np.array([[0, 1, 2]]))
    out = glb_mesh.rewrite_body_primitives(base, {0: square}, under={0: np.array([[0, 2, 3]])})
    parsed = parse_glb(out)
    gltf = parsed["gltf"]
    meshes = gltf["meshes"]
    last = meshes[-1]
    check("4 meshes, the last the hidden body", len(meshes) == 4 and last.get("name") == "body_under"
          and (last.get("extras") or {}).get("body_under") is True, [m.get("name") for m in meshes])
    check("no node draws it", all(node.get("mesh") != len(meshes) - 1 for node in gltf.get("nodes") or []))
    hp = last["primitives"][0]
    check("hidden indices", glb_mesh.accessor_array(parsed, hp["indices"]).ravel().tolist() == [0, 2, 3])
    check("shares the drawn primitive's POSITION",
          hp["attributes"]["POSITION"] == meshes[0]["primitives"][0]["attributes"]["POSITION"])
    again = glb_mesh.body_primitive_arrays(out)
    check("3 body primitives, A' draws [0,1,2]", len(again) == 3 and again[0].faces.tolist() == [[0, 1, 2]],
          len(again))

    print("[U2] a primitive left with hidden faces only")
    out = glb_mesh.rewrite_body_primitives(base, {1: replace(prims[1], faces=np.zeros((0, 3), np.int64))},
                                           under={1: np.array([[0, 1, 2]])})
    parsed = parse_glb(out)
    meshes = parsed["gltf"]["meshes"]
    check("mesh 0 keeps A alone", len(meshes[0]["primitives"]) == 1)
    pos = glb_mesh.accessor_array(parsed, meshes[-1]["primitives"][0]["attributes"]["POSITION"])
    check("hidden primitive reads B", np.allclose(pos, [[2, 0, 0], [3, 0, 0], [2, 1, 0]]), pos.tolist())
    check("2 body primitives", len(glb_mesh.body_primitive_arrays(out)) == 2)

    print("[U3] hidden faces of a primitive not replaced")
    try:
        glb_mesh.rewrite_body_primitives(base, {0: square}, under={1: np.array([[0, 1, 2]])})
        check("ValueError", False, "no error")
    except ValueError:
        check("ValueError", True)

    print(f"{len(FAILED)} failure(s)" if FAILED else "all ok")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
