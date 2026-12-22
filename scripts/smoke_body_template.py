#!/usr/bin/env python3
"""Smoke checks for the body-template registry (P1 of plan Template-Fit).

Usage:
    ./.venv/bin/python scripts/smoke_body_template.py

Hand-derived expected numbers for ``hm08_anny_frozen`` (version ``b1g.3``):

1. Mesh vertex, triangle, and loop counts from closed genus-0 Catmull-Clark
   subdivision of the closed MakeHuman ``hm08`` quad mesh:
     - Base closed quad mesh has ``F_0 = 12,530`` quads and genus ``g = 0``
       (topological 2-sphere, Euler characteristic ``V_0 - E_0 + F_0 = 2``).
     - Every quad has 4 sides shared 2-to-1 across edges:
       ``E_0 = (4 * 12,530) / 2 = 25,060`` edges.
     - Base vertices by Euler's polyhedron formula:
       ``V_0 = 2 + E_0 - F_0 = 2 + 25,060 - 12,530 = 12,532`` vertices.
     - One level of Catmull-Clark subdivision places one vertex at each base
       vertex, one on each base edge, and one in each base quad:
       ``V = V_0 + E_0 + F_0 = 12,532 + 25,060 + 12,530 = 50,122`` vertices,
       and splits each base quad into 4 sub-quads:
       ``F_1 = 4 * 12,530 = 50,120`` quads.
     - Triangulating each sub-quad into 2 triangles gives:
       ``T = 2 * 50,120 = 100,240`` triangles,
       and 3 face-corner UV loops per triangle gives:
       ``L = 3 * 100,240 = 300,720`` loops.

2. Joint count on the project's skinning rig (``shared/models/rig/joints.json``):
     - Axial chain (``Hips``, ``Spine``, ``Spine1``, ``Spine2``, ``Neck``, ``Head``): 6
     - Arms (``Shoulder``, ``Arm``, ``ForeArm``, ``Hand`` x 2 sides):                8
     - Fingers (5 digits x 3 phalanges x 2 hands):                                  30
     - Legs (``UpLeg``, ``Leg``, ``Foot``, ``ToeBase`` x 2 sides):                   8
     - Total skinning joints: ``6 + 8 + 30 + 8 = 52``.

3. Pinned topology digest and archive budget:
     - ``topology_id == "21f637efc61a162811aab047301979a0dc459a05f52224effe990973814478cf"``
       (SHA-256 over contiguous little-endian ``int32(F) || int32(FL) || float32(UV) || float32(W52)``).
     - Compressed ``template.npz`` size strictly below ``19 MB`` (``19 * 1024 * 1024`` bytes).

4. Synthetic external fixture in section (b):
     - Closed tetrahedron: ``V = 4`` vertices, ``T = 4`` triangles,
       ``L = 3 * 4 = 12`` loops, ``J = 2`` joints (``W52`` shape ``(4, 2)``).
"""

from dataclasses import replace
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import List

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from app.core import paths  # noqa: E402

STORAGE_TMP = paths.init(tempfile.mkdtemp(prefix="smoke-body-tpl-storage-"))
INSTANCE_TMP = paths.init_instance(tempfile.mkdtemp(prefix="smoke-body-tpl-instance-"))

from app.core import body_templates as bt  # noqa: E402

EXPECTED_TOPOLOGY_ID = "21f637efc61a162811aab047301979a0dc459a05f52224effe990973814478cf"
EXPECTED_VERTS = 50122
EXPECTED_TRIS = 100240
EXPECTED_LOOPS = 300720
EXPECTED_JOINTS = 52
MAX_NPZ_BYTES = 19 * 1024 * 1024
FORBIDDEN_PATH_TOKENS = ("smplx", "smpl-x")

FAILURES: List[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    status = "PASS" if ok else "FAIL"
    suffix = f" — {detail}" if detail else ""
    print(f"  {status} {label}{suffix}")
    if not ok:
        FAILURES.append(f"{label}: {detail}" if detail else label)


class _ListHandler(logging.Handler):
    """Collect warning+ log messages emitted by ``body_templates``."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: List[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _tetra_arrays(z_offset: float = 0.0) -> dict:
    """Build a 4-vertex, 4-triangle tetrahedron fixture with 2 joints."""
    v0 = np.array(
        [
            [0.0, 0.0, 0.0 + z_offset],
            [1.0, 0.0, 0.0 + z_offset],
            [0.5, 0.8660254, 0.0 + z_offset],
            [0.5, 0.2886751, 0.8164966 + z_offset],
        ],
        dtype=np.float64,
    )
    f = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]], dtype="<i4")
    fl = np.arange(12, dtype="<i4").reshape(4, 3)
    uv = np.array(
        [
            [0.0, 0.0], [0.5, 1.0], [1.0, 0.0],
            [0.0, 0.0], [1.0, 0.0], [0.5, 0.5],
            [1.0, 0.0], [0.5, 1.0], [0.5, 0.5],
            [0.5, 1.0], [0.0, 0.0], [0.5, 0.5],
        ],
        dtype="<f4",
    )
    w52 = np.array(
        [[1.0, 0.0], [0.75, 0.25], [0.25, 0.75], [0.0, 1.0]],
        dtype="<f4",
    )
    return {"V0": v0, "F": f, "FL": fl, "UV": uv, "W52": w52}


def _raw_topology_sha256(arrays: dict) -> str:
    h = hashlib.sha256()
    h.update(np.ascontiguousarray(arrays["F"], dtype="<i4").tobytes())
    h.update(np.ascontiguousarray(arrays["FL"], dtype="<i4").tobytes())
    h.update(np.ascontiguousarray(arrays["UV"], dtype="<f4").tobytes())
    h.update(np.ascontiguousarray(arrays["W52"], dtype="<f4").tobytes())
    return h.hexdigest()


def _write_synthetic_package(
    pkg_dir: Path,
    *,
    template_id: str,
    version: str = "1.0.0",
    redistributable: bool = False,
    omit_fields: tuple = (),
    z_offset: float = 0.0,
) -> str:
    pkg_dir.mkdir(parents=True, exist_ok=True)
    arrays = _tetra_arrays(z_offset=z_offset)
    topo_id = _raw_topology_sha256(arrays)
    np.savez_compressed(pkg_dir / "template.npz", **arrays)
    manifest = {
        "template_id": template_id,
        "template_version": version,
        "topology_id": topo_id,
        "vertex_count": 4,
        "joint_count": 2,
        "rig": "mixamo",
        "capabilities": {"uv_atlas": True},
        "license": {
            "spdx": "CC0-1.0" if redistributable else "LicenseRef-Private",
            "redistributable": redistributable,
            "attribution": "Synthetic test fixture",
            "nsfw_allowed": True,
        },
    }
    for key in omit_fields:
        manifest.pop(key, None)
    (pkg_dir / "template.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return topo_id


def check_a_shipped_template() -> None:
    print("\n(a) Shipped repository template hm08_anny_frozen")
    os.environ.pop("BODY_TEMPLATES_DIR", None)

    repo_dir = REPO / "shared" / "models" / "body_templates"
    inst_dir = INSTANCE_TMP / "body_templates"
    got_dirs = paths.get_body_templates_dirs()
    check(
        "get_body_templates_dirs() returns [repo_dir, <instance>/body_templates]",
        got_dirs == [repo_dir, inst_dir],
        str(got_dirs),
    )

    all_tpls = bt.list_templates()
    check(
        "hm08_anny_frozen is listed by list_templates()",
        any(t.id == "hm08_anny_frozen" for t in all_tpls),
        str([t.id for t in all_tpls]),
    )

    tpl = bt.get_template("hm08_anny_frozen")
    check("get_template('hm08_anny_frozen') resolves", tpl is not None)
    if tpl is None:
        return

    check("source is 'repo'", tpl.source == "repo", tpl.source)
    check("version is 'b1g.3'", tpl.version == "b1g.3", tpl.version)
    check("rig is 'mixamo'", tpl.rig == "mixamo", tpl.rig)
    check(
        "topology_id matches pinned B1g SHA-256",
        tpl.topology_id == EXPECTED_TOPOLOGY_ID,
        tpl.topology_id,
    )
    check("is_redistributable(tpl) is True", bt.is_redistributable(tpl) is True)

    # b1g.2 output skeleton: R_Jout re-places only the calibrated torso joints (Hips, Spine1/2, Neck, Head,
    # Up-Legs, Shoulders; plan template-fit §10 Fable review B1). Every other row equals R_J, every row is
    # an affine combination (sums to 1, so a translated body moves its joints by the same translation),
    # and the Up-Leg heads of the canonical body move closer together than with R_J (mesh-mia hip width
    # is about 0.10 x height, the R_J skeleton put it at 0.125 x height).
    arr = bt.load_arrays(tpl)
    has_out = "R_Jout_idx" in arr and "R_Jout_w" in arr
    check("template carries the output regressor R_Jout_idx/R_Jout_w", has_out)
    if has_out:
        names = [str(b) for b in arr["bone_names"]]
        calibrated = {"mixamorig:" + b for b in ("Hips", "Spine1", "Spine2", "Neck", "Head", "LeftUpLeg",
                                                 "RightUpLeg", "LeftShoulder", "RightShoulder")}
        same_idx = np.array_equal(arr["R_Jout_idx"], arr["R_J_idx"])
        changed = {names[j] for j in range(len(names)) if not np.allclose(arr["R_Jout_w"][j], arr["R_J_w"][j])}
        check("R_Jout keeps R_J's support and changes exactly the calibrated rows",
              same_idx and changed == calibrated, sorted(changed ^ calibrated))
        check("every R_Jout row sums to 1", bool(np.allclose(arr["R_Jout_w"].sum(axis=1), 1.0, atol=1e-5)))
        v0 = np.asarray(arr["V0"], dtype=np.float64)
        def _hipw(idx, w):
            j = (v0[idx] * np.asarray(w, dtype=np.float64)[..., None]).sum(axis=1)
            return float(np.linalg.norm(j[names.index("mixamorig:LeftUpLeg")] - j[names.index("mixamorig:RightUpLeg")]))
        h0 = float(np.ptp(v0[:, 2]))
        new_w, old_w = _hipw(arr["R_Jout_idx"], arr["R_Jout_w"]), _hipw(arr["R_J_idx"], arr["R_J_w"])
        check("canonical hip-joint width: R_Jout within 0.09-0.11 x height, R_J above 0.12 x height",
              0.09 * h0 <= new_w <= 0.11 * h0 and old_w > 0.12 * h0, f"new={new_w / h0:.3f}H old={old_w / h0:.3f}H")
    # b1g.3 chest region: Anny's two chest-bone weights on the template vertices, looked up on a model by UV.
    # By hand: the canonical body as a model, its vertices in glTF corner order (one per UV corner, y up,
    # front +z), must give the region back exactly; lifting the model by 0.10 m lifts bottom and top by
    # 0.10 m and leaves inner / outer / back alone; the mirror permutation swaps the two columns; an atlas
    # shifted by 0.01 (50 x the match limit) is no longer this template's and gives None.
    from types import SimpleNamespace
    from unittest.mock import patch

    from app.core import glb_mesh
    from app.core.template_fit import regions
    chest = np.asarray(arr["chest_region_w"], dtype=np.float64)
    check("chest_region_w is (V, 2), and the mirror permutation swaps its columns",
          chest.shape == (len(arr["V0"]), 2)
          and float(np.abs(chest[np.asarray(arr["sym_mirror_idx"]), 0] - chest[:, 1]).max()) < 0.02,
          str(chest.shape))
    corner_vertex = np.empty(len(arr["UV"]), dtype=np.int64)
    corner_vertex[np.asarray(arr["FL"]).ravel()] = np.asarray(arr["F"]).ravel()
    uv = np.column_stack([arr["UV"][:, 0], 1.0 - np.asarray(arr["UV"][:, 1])]).astype(np.float64)

    def outline_of(lift: float = 0.0, uv_shift: float = 0.0):
        p = np.asarray(arr["V0"], dtype=np.float64)[corner_vertex]
        model = SimpleNamespace(positions=np.column_stack([p[:, 0], p[:, 2] + lift, -p[:, 1]]), uvs=uv + uv_shift)
        with patch.object(glb_mesh, "body_arrays", return_value=model):
            return regions.chest_outline(b"", tpl.id)

    low, high = outline_of(), outline_of(lift=0.10)
    check("the outline follows the model: +0.10 m lifts bottom and top only",
          bool(low and high) and all(abs(high[k] - low[k] - d) < 1e-6 for k, d in
                                     (("bottom", 0.1), ("top", 0.1), ("inner", 0.0), ("outer", 0.0), ("back", 0.0))),
          str(low))
    check("a foreign atlas gives no outline", outline_of(uv_shift=0.01) is None)
    # template_vertices: the same model with its vertices shuffled must give back V0 (glTF axes) vertex by vertex,
    # with positions[tpl_to_glb] == V_tpl; a vertex whose corners were all cut out is -1 / NaN, nothing else is.
    p0 = np.asarray(arr["V0"], dtype=np.float64)
    want = np.column_stack([p0[:, 0], p0[:, 2], -p0[:, 1]])
    order = np.random.default_rng(7).permutation(len(uv))
    order_cut = order[corner_vertex[order] != 1234]

    def template_of(keep):
        model = SimpleNamespace(positions=want[corner_vertex[keep]], uvs=uv[keep])
        with patch.object(glb_mesh, "body_arrays", return_value=model):
            return model, regions.template_vertices(b"", tpl.id)

    model, full = template_of(order)
    check("template_vertices gives back every template vertex of a shuffled model",
          full is not None and bool((full[1] >= 0).all()) and float(np.abs(full[0] - want).max()) < 1e-9
          and np.array_equal(model.positions[full[1]], full[0]))
    _model, cut = template_of(order_cut)
    check("a vertex cut out of the model is -1 / NaN, and only that one",
          cut is not None and np.flatnonzero(cut[1] < 0).tolist() == [1234]
          and np.flatnonzero(np.isnan(cut[0]).any(axis=1)).tolist() == [1234])
    pair, other = {"id": "a", "op": "pair_protrusion"}, {"id": "b", "op": "pair_tip"}
    check("a model without a template keeps its groups as they are",
          regions.with_template_outlines([pair, other], b"", {}) == [pair, other]
          and regions.mark_template_source([pair, other], {}) == [pair, other])
    # Part steps add vertices of their own (here as many again, off the atlas): the outline must not change.
    from app.core.extension_rig import extension_rig_fingerprint
    p_model = want[corner_vertex]
    grown = SimpleNamespace(positions=np.vstack([p_model, p_model]), uvs=np.vstack([uv, uv + 5.0]))
    with patch.object(glb_mesh, "body_arrays", return_value=grown):
        with_parts = regions.chest_outline(b"", tpl.id)
    check("vertices a part added do not take the outline away", with_parts == low, str(with_parts))
    marked = regions.mark_template_source([pair, other], {"rig_metrics": {"template_id": tpl.id}})
    check("only the pair group names its template, and its fingerprint differs from the surface measurement's",
          marked[1] == other and marked[0]["template_source"].startswith(tpl.id)
          and extension_rig_fingerprint(marked) != extension_rig_fingerprint([pair, other]))
    check(
        "LICENSE.md exists next to template.json",
        (tpl.dir / "LICENSE.md").is_file(),
    )

    size_bytes = tpl.path_npz.stat().st_size
    check(
        "template.npz is compressed (< 19 MB)",
        0 < size_bytes < MAX_NPZ_BYTES,
        f"{size_bytes} bytes ({size_bytes / (1024 * 1024):.2f} MB)",
    )

    check("verify_topology(tpl) succeeds", bt.verify_topology(tpl) is True)
    tampered = replace(tpl, topology_id="0" * 64)
    check(
        "verify_topology rejects a mismatched topology_id",
        bt.verify_topology(tampered) is False,
    )
    check(
        "capabilities.shape_basis is True",
        isinstance(tpl.capabilities, dict) and tpl.capabilities.get("shape_basis") is True,
        str(tpl.capabilities),
    )
    check(
        "template.json files registers template.npz, shape_basis.npz, and subdiv.npz with valid SHA-256",
        set(tpl.files.keys()) >= {"template.npz", "shape_basis.npz", "subdiv.npz"}
        and bt.verify_files(tpl) is True,
        str(sorted(tpl.files.keys())),
    )

    arrays = bt.load_arrays(tpl)
    check(
        "vertex count == 50122 (manifest + V0)",
        tpl.vertex_count == EXPECTED_VERTS and arrays["V0"].shape == (EXPECTED_VERTS, 3),
        f"manifest={tpl.vertex_count}, V0={arrays['V0'].shape}",
    )
    check(
        "triangle and loop shapes == (100240, 3) and UV == (300720, 2)",
        arrays["F"].shape == (EXPECTED_TRIS, 3)
        and arrays["FL"].shape == (EXPECTED_TRIS, 3)
        and arrays["UV"].shape == (EXPECTED_LOOPS, 2),
        f"F={arrays['F'].shape}, FL={arrays['FL'].shape}, UV={arrays['UV'].shape}",
    )
    check(
        "joint count == 52 (manifest + W52 + bone_names)",
        tpl.joint_count == EXPECTED_JOINTS
        and arrays["W52"].shape == (EXPECTED_VERTS, EXPECTED_JOINTS)
        and arrays["bone_names"].shape == (EXPECTED_JOINTS,),
        f"manifest={tpl.joint_count}, W52={arrays['W52'].shape}, bones={arrays['bone_names'].shape}",
    )

    rig_joints = json.loads(
        (REPO / "shared" / "models" / "rig" / "joints.json").read_text(encoding="utf-8")
    )
    expected_bone_set = {f"mixamorig:{name}" for name in rig_joints}
    check(
        "bone_names match the 52 canonical mixamorig:* skinning joints",
        set(arrays["bone_names"].tolist()) == expected_bone_set,
    )

    required_fit_keys = {
        "V0", "F", "FL", "UV", "W52", "bone_names",
        "parent_idx", "J0_head", "J0_tail", "R0_world", "rolls",
        "R_J_idx", "R_J_w", "sym_mirror_idx",
    }
    check(
        "template.npz carries all 14 Fit/Bake arrays",
        required_fit_keys.issubset(set(arrays.keys())),
        str(sorted(arrays.keys())),
    )

    repro_err = float(
        np.max(
            np.abs(
                np.einsum("jk,jki->ji", arrays["R_J_w"], arrays["V0"][arrays["R_J_idx"]])
                - arrays["J0_head"]
            )
        )
    )
    check(
        "sparse joint regressor reproduces J0_head within 1e-12 m",
        repro_err < 1e-12,
        f"max_err={repro_err:.3e} m",
    )
    sym = arrays["sym_mirror_idx"]
    check(
        "sym_mirror_idx is a self-inverse permutation of 0..50121",
        sym.shape == (EXPECTED_VERTS,) and np.array_equal(sym[sym], np.arange(EXPECTED_VERTS)),
    )

    arrays_second = bt.load_arrays(tpl)
    check(
        "load_arrays caches by (path, mtime)",
        arrays_second is arrays,
    )


def check_b_c_d_external_and_validation() -> None:
    ext_root = Path(tempfile.mkdtemp(prefix="smoke-body-tpl-ext-"))
    handler = _ListHandler()
    lg = logging.getLogger("body_templates")
    lg.addHandler(handler)
    try:
        os.environ["BODY_TEMPLATES_DIR"] = str(ext_root)

        print("\n(b) External non-redistributable package via BODY_TEMPLATES_DIR")
        repo_dir = REPO / "shared" / "models" / "body_templates"
        check(
            "BODY_TEMPLATES_DIR overrides only the instance slot",
            paths.get_body_templates_dirs() == [repo_dir, ext_root],
            str(paths.get_body_templates_dirs()),
        )

        pkg_ext = ext_root / "private_tetra"
        expected_topo = _write_synthetic_package(
            pkg_ext,
            template_id="private_tetra",
            version="0.1.0",
            redistributable=False,
        )
        # Canary Python files inside the package directory: must NEVER be imported/executed.
        for py_name in ("__init__.py", "plugin.py"):
            (pkg_ext / py_name).write_text(
                "raise RuntimeError('package Python must never execute')\n",
                encoding="utf-8",
            )

        ext = bt.get_template("private_tetra")
        check("external package is loaded", ext is not None)
        if ext is not None:
            check("ext.source == 'instance'", ext.source == "instance", ext.source)
            check(
                "is_redistributable(ext) is False",
                bt.is_redistributable(ext) is False,
            )
            check(
                "verify_topology(ext) is True",
                bt.verify_topology(ext) is True and ext.topology_id == expected_topo,
            )
            arr0 = bt.load_arrays(ext)
            check(
                "tetrahedron arrays load (4 verts, 4 tris, 2 joints)",
                arr0["V0"].shape == (4, 3)
                and arr0["F"].shape == (4, 3)
                and arr0["W52"].shape == (4, 2),
            )

            # Mutate template.npz with bumped mtime -> cache must invalidate and reload.
            old_stat = ext.path_npz.stat()
            _write_synthetic_package(
                pkg_ext,
                template_id="private_tetra",
                version="0.1.0",
                redistributable=False,
                z_offset=2.5,
            )
            os.utime(
                ext.path_npz,
                ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns + 1_000_000_000),
            )
            arr1 = bt.load_arrays(ext)
            check(
                "load_arrays invalidates cache when mtime changes",
                arr1 is not arr0 and float(arr1["V0"][0, 2]) == 2.5,
                f"z0={float(arr1['V0'][0, 2])}",
            )

        print("\n(c) Duplicate template_id in BODY_TEMPLATES_DIR -> repo wins, warning once")
        handler.messages.clear()
        _write_synthetic_package(
            ext_root / "hm08_anny_frozen",
            template_id="hm08_anny_frozen",
            version="shadow.99",
            redistributable=False,
        )
        listed_first = bt.list_templates()
        winner_first = bt.get_template("hm08_anny_frozen")
        listed_second = bt.list_templates()
        winner_second = bt.get_template("hm08_anny_frozen")

        hm_entries = [t for t in listed_first if t.id == "hm08_anny_frozen"]
        check(
            "hm08_anny_frozen appears once in list_templates()",
            len(hm_entries) == 1 and len(listed_first) == len(listed_second),
            str([(t.id, t.source, t.version) for t in hm_entries]),
        )
        check(
            "repo package wins over instance shadow",
            winner_first is not None
            and winner_second is not None
            and winner_first.source == "repo"
            and winner_first.version == "b1g.3"
            and bt.is_redistributable(winner_first) is True,
            f"source={winner_first.source if winner_first else None}, "
            f"version={winner_first.version if winner_first else None}",
        )
        dup_warnings = [m for m in handler.messages if "hm08_anny_frozen" in m and "takes precedence" in m]
        check(
            "duplicate-ID conflict logs a warning strictly once across repeated lookups",
            len(dup_warnings) == 1,
            f"count={len(dup_warnings)}",
        )

        print("\n(d) Package with missing required field is skipped with a warning")
        handler.messages.clear()
        _write_synthetic_package(
            ext_root / "broken_no_license",
            template_id="broken_no_license",
            omit_fields=("license",),
        )
        _write_synthetic_package(
            ext_root / "broken_no_topology",
            template_id="broken_no_topology",
            omit_fields=("topology_id",),
        )
        ids_after = [t.id for t in bt.list_templates()]
        check(
            "package missing 'license' is skipped",
            "broken_no_license" not in ids_after and bt.get_template("broken_no_license") is None,
            str(ids_after),
        )
        check(
            "package missing 'topology_id' is skipped",
            "broken_no_topology" not in ids_after and bt.get_template("broken_no_topology") is None,
            str(ids_after),
        )
        check(
            "valid packages still load alongside invalid siblings",
            "hm08_anny_frozen" in ids_after and "private_tetra" in ids_after,
            str(ids_after),
        )
        skip_warnings = [m for m in handler.messages if "Skipping invalid body-template package" in m]
        check(
            "skipping invalid packages emits warning logs",
            len(skip_warnings) == 2,
            f"count={len(skip_warnings)}",
        )
    finally:
        os.environ.pop("BODY_TEMPLATES_DIR", None)
        lg.removeHandler(handler)
        shutil.rmtree(ext_root, ignore_errors=True)


def _has_forbidden_token(rel_path: str) -> bool:
    low = rel_path.lower()
    return any(tok in low for tok in FORBIDDEN_PATH_TOKENS)


def check_e_repo_guards() -> None:
    print("\n(e) Repository hygiene guards")
    os.environ.pop("BODY_TEMPLATES_DIR", None)

    # Self-test of the path matcher so a broken predicate cannot pass silently.
    check(
        "guard self-test flags forbidden tokens case-insensitively",
        _has_forbidden_token("shared/models/SMPLX/model.npz")
        and _has_forbidden_token("docs/smpl-x-notes.md")
        and not _has_forbidden_token("shared/models/body_templates/hm08_anny_frozen/template.npz"),
    )

    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        check=True,
    )
    tracked_paths = [line.strip() for line in proc.stdout.splitlines() if line.strip()]

    shared_models_root = REPO / "shared" / "models"
    worktree_paths: List[str] = []
    if shared_models_root.exists():
        for dirpath, dirnames, filenames in os.walk(shared_models_root):
            dp = Path(dirpath)
            for d in dirnames:
                worktree_paths.append((dp / d).relative_to(REPO).as_posix())
            for f in filenames:
                worktree_paths.append((dp / f).relative_to(REPO).as_posix())

    all_checked_paths = sorted(set(tracked_paths) | set(worktree_paths))
    offending_paths = [p for p in all_checked_paths if _has_forbidden_token(p)]
    check(
        "no path in git ls-files or shared/models working tree contains smplx/smpl-x",
        not offending_paths,
        str(offending_paths[:10]) if offending_paths else f"scanned {len(all_checked_paths)} paths",
    )

    repo_templates_dir = REPO / "shared" / "models" / "body_templates"
    repo_templates = [t for t in bt.list_templates() if t.source == "repo"]
    registered_npz = {
        npz_path
        for t in repo_templates
        for npz_path in bt.registered_npz_paths(t)
    }
    found_npz = sorted(p.resolve() for p in repo_templates_dir.rglob("*.npz"))
    unexpected_npz = [
        p.relative_to(repo_templates_dir.resolve()).as_posix()
        for p in found_npz
        if p not in registered_npz
    ]
    check(
        "no *.npz under shared/models/body_templates except registered package archives",
        not unexpected_npz and all(bt.verify_files(t) for t in repo_templates),
        str(unexpected_npz) if unexpected_npz else f"{len(registered_npz)} registered",
    )


def main() -> int:
    check_a_shipped_template()
    check_b_c_d_external_and_validation()
    check_e_repo_guards()

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(STORAGE_TMP, ignore_errors=True)
        shutil.rmtree(INSTANCE_TMP, ignore_errors=True)
