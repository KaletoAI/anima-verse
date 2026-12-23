"""Python wrapper for Blender 4096^2 texture baking and Mixamo GLB export (P3 of Template-Fit).

Runs ``app/blender/scripts/template_bake.py`` through ``app.blender.runner``,
then enforces ``model_validate.validate_glb`` (``rig == "mixamo"``, 52 joints)
and ``model_validate.rig_frames_preserved`` against the canonical template rest
frames. Any failure raises ``TemplateBakeError`` — never continues silently.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Union

import numpy as np

from app.blender import runner
from app.core import body_templates as bt
from app.core import fit_kernels, glb_mesh, model_validate
from app.core.template_fit.api import FitResult, save_fit_artifact

_BLENDER_TO_GLTF_ZUP = np.array(
    [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]],
    dtype=np.float64,
)


class TemplateBakeError(RuntimeError):
    """Raised when template texture baking, GLB export, or rig validation fails."""


def build_template_rig_reference_glb(tpl_arrays: Mapping[str, np.ndarray]) -> bytes:
    """Build a minimal canonical 52-joint glTF 2.0 GLB from ``template.npz`` rest orientations.

    For root joint ``j`` (``parent_idx[j] < 0``), the glTF local rotation under an
    identity armature root node is ``C @ R0_world[j]``; for every child joint ``j``
    with parent ``p = parent_idx[j]``, the glTF local rotation is
    ``(C @ R0_world[p]).T @ (C @ R0_world[j]) == R0_world[p].T @ R0_world[j]``.
    """
    bone_names = [str(x) for x in tpl_arrays["bone_names"]]
    parent_idx = np.asarray(tpl_arrays["parent_idx"], dtype=np.int64)
    r0_world = np.asarray(tpl_arrays["R0_world"], dtype=np.float64)
    n_joints = len(bone_names)

    children_of: Dict[int, List[int]] = {i: [] for i in range(n_joints)}
    roots: List[int] = []
    for j in range(n_joints):
        p = int(parent_idx[j])
        if p < 0:
            roots.append(j)
        else:
            children_of[p].append(j)

    nodes: List[Dict[str, Any]] = []
    for j in range(n_joints):
        p = int(parent_idx[j])
        if p < 0:
            r_loc = _BLENDER_TO_GLTF_ZUP @ r0_world[j]
        else:
            r_loc = r0_world[p].T @ r0_world[j]
        u_s, _, vt_s = np.linalg.svd(r_loc)
        r_orth = u_s @ vt_s
        if float(np.linalg.det(r_orth)) < 0.0:
            u_s[:, -1] *= -1.0
            r_orth = u_s @ vt_s
        node_entry: Dict[str, Any] = {
            "name": bone_names[j],
            "rotation": glb_mesh._quaternion(r_orth),
        }
        if children_of[j]:
            node_entry["children"] = children_of[j]
        nodes.append(node_entry)

    arm_idx = n_joints
    nodes.append({"name": "TArmature", "children": roots})
    gltf_doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [arm_idx]}],
        "nodes": nodes,
        "skins": [{"joints": list(range(n_joints))}],
    }
    return glb_mesh.pack_glb(gltf_doc, b"")


def bake_body(
    unrigged_glb: Optional[Union[str, Path]],
    fit: Union[FitResult, str, Path],
    out_glb: Union[str, Path],
    *,
    height_m: Optional[float] = None,
    template_id: Optional[str] = None,
    resolution: int = 4096,
    tol_deg: float = 0.05,
    timeout_s: int = 600,
    skin: Optional[Mapping[str, Any]] = None,
    extras_dir: Optional[Union[str, Path]] = None,
    head: str = "",
    painted_eyes: bool = False,
    painted_face: bool = False,
    atlas: bool = False,
) -> Dict[str, Any]:
    """Bake 4096^2 Albedo + ORM + Tangent-Normal onto template UVs, export Mixamo GLB, and validate.

    ``atlas``: bake a source mesh into the atlas of the slider bodies (``skin.atlas``: room for the eyes) instead.

    ``unrigged_glb`` None (a body from sliders): nothing is baked, the body gets the painted ``skin``
    (``template_fit.skin``; with the texture of the ``head`` file, ``template_fit.head``, ``painted_eyes`` = but for the eyes, ``painted_face`` = its eyes alone), and ``extras_dir`` receives ``unrigged.glb`` (the body in the fit's pose, no rig) and
    ``view_<front|back|left|right>.png`` of it (RGBA)."""
    if (unrigged_glb is None) != (skin is not None) or (skin is not None) != (extras_dir is not None):
        raise ValueError("bake_body needs either a source mesh or a skin with a folder for its views")
    src_path = Path(unrigged_glb) if unrigged_glb is not None else None
    if src_path is not None and not src_path.is_file():
        raise FileNotFoundError(f"Source unrigged GLB not found: {src_path}")

    dst_path = Path(out_glb)
    res_px = int(resolution)
    if res_px < 64:
        raise ValueError(f"Bake resolution must be >= 64, got {res_px}")

    with tempfile.TemporaryDirectory(prefix="av-tpl-bake-") as tmp_root_str:
        tmp_root = Path(tmp_root_str)
        if isinstance(fit, FitResult):
            fit_npz_path = save_fit_artifact(fit, tmp_root / "fit_input.npz")
            resolved_tpl_id = template_id or fit.template_id
            resolved_height_m = float(height_m if height_m is not None else fit.height_m)
            fit_topo_id = fit.topology_id
        else:
            fit_npz_path = Path(fit)
            if not fit_npz_path.is_file():
                raise FileNotFoundError(f"Fit artifact not found: {fit_npz_path}")
            with np.load(fit_npz_path, allow_pickle=False) as arch:
                arch_tpl_id = str(arch["template_id"]) if "template_id" in arch.files else "hm08_anny_frozen"
                arch_h = float(arch["height_m"]) if "height_m" in arch.files else 0.0
                fit_topo_id = str(arch["topology_id"]) if "topology_id" in arch.files else ""
            resolved_tpl_id = template_id or arch_tpl_id
            resolved_height_m = float(height_m if height_m is not None else arch_h)

        if resolved_height_m <= 0.0:
            raise ValueError(f"height_m must be > 0, got {resolved_height_m}")

        tpl = bt.get_template(resolved_tpl_id)
        if tpl is None:
            raise TemplateBakeError(f"Unknown body template: {resolved_tpl_id!r}")
        if not bt.verify_topology(tpl):
            raise TemplateBakeError(f"Template topology verification failed for {resolved_tpl_id!r}")
        if fit_topo_id and fit_topo_id.lower() != tpl.topology_id.lower():
            raise TemplateBakeError(
                f"Fit artifact topology_id {fit_topo_id} does not match template {tpl.topology_id}"
            )

        job_out_dir = tmp_root / "out"
        job_out_dir.mkdir(parents=True, exist_ok=True)
        painted: Dict[str, Path] = {}
        if skin is not None:
            from app.core.template_fit import skin as skin_mod
            painted["skin"] = tmp_root / "skin.png"
            eyes = skin_mod.eye_stretch(fit.vertices_posed, tpl.id) if isinstance(fit, FitResult) else skin_mod.PLAIN_EYES
            if head:
                from app.core.template_fit import head as head_mod
                painted["skin"].write_bytes(head_mod.painted_png(skin, head) if painted_face
                                            else head_mod.albedo_png(skin, head, eyes if painted_eyes else None))
            else:
                painted["skin"].write_bytes(skin_mod.albedo_png(skin, tpl.id, eyes=eyes))
        if skin is not None or atlas:
            from app.core.template_fit import skin as skin_mod
            painted["atlas"] = tmp_root / "atlas.npy"
            np.save(painted["atlas"], skin_mod.atlas(tpl.id), allow_pickle=False)

        run_res = runner.run(
            "template_bake",
            inputs={
                **({"source": src_path} if src_path is not None else {}),
                "template": tpl.path_npz,
                "fit": fit_npz_path,
                **painted,
            },
            params={
                "target_height_m": resolved_height_m,
                "resolution": res_px,
                "threads": int(fit_kernels.threads()),
            },
            out_dir=job_out_dir,
            timeout_s=int(timeout_s),
        )
        if not run_res.get("ok"):
            tail = run_res.get("log_tail") or ""
            tail_msg = f"\nBlender log tail:\n{tail}" if tail else ""
            raise TemplateBakeError(
                f"Blender template_bake failed ({run_res.get('outcome')}): {run_res.get('error')}{tail_msg}"
            )

        produced = (run_res.get("outputs") or {}).get("model")
        if not produced or not Path(produced).is_file():
            raise TemplateBakeError("Blender template_bake produced no output GLB")

        glb_bytes = Path(produced).read_bytes()
        extras: Dict[str, str] = {}
        if skin is not None and extras_dir is not None:
            for name in ("unrigged", *(f"view_{v}" for v in ("front", "back", "left", "right"))):
                made = Path((run_res.get("outputs") or {}).get(name) or "")
                if not made.is_file():
                    raise TemplateBakeError(f"Blender template_bake produced no {name}")
                extras[name] = str(Path(shutil.copyfile(made, Path(extras_dir) / made.name)))

        # Mandatory post-export Gate 1: validate_glb (rig == "mixamo", 52 joints, embedded textures)
        val = model_validate.validate_glb(glb_bytes)
        if not (val.get("ok") is True and val.get("rig") == "mixamo" and val.get("joint_count") == tpl.joint_count):
            raise TemplateBakeError(
                f"Exported GLB failed validate_glb (ok={val.get('ok')}, rig={val.get('rig')!r}, "
                f"joint_count={val.get('joint_count')}, errors={val.get('errors')})"
            )

        # Mandatory post-export Gate 2: rig_frames_preserved against canonical template rest frames
        tpl_arrays = bt.load_arrays(tpl)
        ref_glb_bytes = build_template_rig_reference_glb(tpl_arrays)
        rfp = model_validate.rig_frames_preserved(ref_glb_bytes, glb_bytes, tol_deg=float(tol_deg))
        if not rfp.get("ok"):
            raise TemplateBakeError(
                f"Exported GLB failed rig_frames_preserved(tol_deg={tol_deg}): {rfp.get('errors')}"
            )

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        fd, staged_name = tempfile.mkstemp(dir=str(dst_path.parent), prefix=f".{dst_path.stem}-", suffix=".glb")
        os.close(fd)
        staged_path = Path(staged_name)
        try:
            staged_path.write_bytes(glb_bytes)
            os.replace(staged_path, dst_path)
        finally:
            staged_path.unlink(missing_ok=True)

    return {
        "ok": True,
        "extras": extras,
        "out_glb": str(dst_path),
        "template_id": tpl.id,
        "topology_id": tpl.topology_id,
        "validate_glb": {
            "ok": val["ok"],
            "rig": val["rig"],
            "joint_count": val["joint_count"],
            "errors": val["errors"],
            "warnings": val["warnings"],
        },
        "rig_frames_preserved": rfp,
        "bake": run_res.get("data") or {},
        "seconds": run_res.get("seconds", 0.0),
    }
