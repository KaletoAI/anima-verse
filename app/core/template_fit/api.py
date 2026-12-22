"""Public API for template-based character body fitting (P2 of Template-Fit)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any, Dict, Tuple, Union

import numpy as np

from app.core import body_templates as bt
from app.core.template_fit.fit import run_arap_and_unpose
from app.core.template_fit.prepare import prepare_target
from app.core.template_fit.shape_init import fit_shape_init


@dataclass(frozen=True)
class FitResult:
    """Result of fitting an unrigged character GLB onto a frozen body template."""

    template_id: str
    topology_id: str
    height_m: float
    vertices_rest: np.ndarray       # (V, 3) float64 rest T-pose vertices in metres
    joints: np.ndarray              # (J, 3) float64 rest T-pose joint head positions in metres
    metrics: Dict[str, Any]
    vertices_posed: np.ndarray      # (V, 3) float64 posed A-pose fitted vertices in metres
    vertices_init: np.ndarray       # (V, 3) float64 pre-ARAP initialized vertices in metres
    joints_rest_tail: np.ndarray    # (J, 3) float64 rest T-pose joint tail positions in metres
    joints_posed: np.ndarray        # (J, 3) float64 posed A-pose joint head positions in metres
    bone_names: Tuple[str, ...]
    R_pose: np.ndarray              # (J, 3, 3) float64 Kabsch pose rotations
    R_unpose: np.ndarray            # (J, 3, 3) float64 inverse-LBS unposing rotations
    root_shift: np.ndarray          # (3,) float64 posed root shift
    rest_shift: np.ndarray          # (3,) float64 rest grounding shift
    scale_height: float


def fit_body(
    unrigged_glb: Path,
    height_m: float,
    template_id: str = "hm08_anny_frozen",
) -> FitResult:
    """Fit an unrigged A-pose character GLB onto ``template_id`` and unpose to Mixamo T-pose."""
    t0 = time.perf_counter()
    src_path = Path(unrigged_glb)
    if not src_path.is_file():
        raise FileNotFoundError(f"Unrigged GLB not found: {src_path}")

    tpl = bt.get_template(template_id)
    if tpl is None:
        raise ValueError(f"Unknown body template: {template_id!r}")
    if not bt.verify_topology(tpl):
        raise ValueError(f"Topology verification failed for body template {template_id!r}")
    if not (isinstance(tpl.capabilities, dict) and tpl.capabilities.get("shape_basis") is True):
        raise ValueError(f"Body template {template_id!r} does not declare capabilities.shape_basis=true")

    target = prepare_target(src_path, float(height_m))
    init = fit_shape_init(tpl, target)
    out = run_arap_and_unpose(tpl, target, init)

    total_wall_s = round(time.perf_counter() - t0, 3)
    metrics = dict(out["metrics"])
    timing = dict(metrics.get("timing_s") or {})
    timing["fit_body_total_s"] = total_wall_s
    metrics["timing_s"] = timing
    metrics["template_id"] = tpl.id
    metrics["topology_id"] = tpl.topology_id

    return FitResult(
        template_id=tpl.id,
        topology_id=tpl.topology_id,
        height_m=float(height_m),
        vertices_rest=out["X_rest"],
        joints=out["J_rest"],
        metrics=metrics,
        vertices_posed=out["X_posed"],
        vertices_init=out["V_posed_init"],
        joints_rest_tail=out["J_rest_tail"],
        joints_posed=out["J_posed"],
        bone_names=out["bone_names"],
        R_pose=out["R_pose"],
        R_unpose=out["R_unpose"],
        root_shift=out["root_shift"],
        rest_shift=out["rest_shift"],
        scale_height=float(out["scale_height"]),
    )


def compute_environment() -> Dict[str, Any]:
    """What the fit ran on, for the sidecar: a stray result can only be reproduced with the same thread setup."""
    import numba

    from app.core import fit_kernels, refit_pool
    return {
        "in_worker": bool(refit_pool._IN_WORKER),
        "fit_threads": int(fit_kernels.threads()),
        "openblas_threads": os.environ.get("OPENBLAS_NUM_THREADS", ""),
        "numba": numba.__version__,
        "numpy": np.__version__,
    }


def _fit_job(unrigged_glb: str, height_m: float, template_id: str, instance_templates: str) -> FitResult:
    """``fit_body`` as a refit-pool job. A pool worker has no instance, so the parent names its template directory."""
    from app.core import refit_pool
    if refit_pool._IN_WORKER and instance_templates:
        os.environ["BODY_TEMPLATES_DIR"] = instance_templates
    result = fit_body(Path(unrigged_glb), height_m, template_id)
    result.metrics["compute"] = compute_environment()
    return result


def fit_body_pooled(unrigged_glb: Path, height_m: float, template_id: str = "hm08_anny_frozen") -> FitResult:
    """``fit_body`` in a refit-pool worker process, never on the server's own threads.

    The worker also makes the result reproducible: the fit's bits depend on the BLAS thread count (up to 2.8 mm on
    the same source), and a worker runs BLAS on one thread; the numba kernels give the same bits for any count."""
    from app.core import refit_pool
    from app.core.paths import get_body_templates_dirs
    dirs = get_body_templates_dirs()
    return refit_pool.run(_fit_job, str(unrigged_glb), float(height_m), template_id,
                          str(dirs[1]) if len(dirs) > 1 else "")


def save_fit_artifact(result: FitResult, path: Union[str, Path]) -> Path:
    """Atomically write ``result`` as a compressed, pickle-free ``.npz`` fit artifact."""
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    metrics_json = json.dumps(result.metrics, ensure_ascii=False)

    fd, tmp_name = tempfile.mkstemp(dir=str(dst.parent), prefix=f".{dst.stem}-", suffix=".npz")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        np.savez_compressed(
            tmp_path,
            X_rest=np.ascontiguousarray(result.vertices_rest, dtype=np.float32),
            X_posed=np.ascontiguousarray(result.vertices_posed, dtype=np.float32),
            V_posed_init=np.ascontiguousarray(result.vertices_init, dtype=np.float32),
            J_rest=np.ascontiguousarray(result.joints, dtype=np.float64),
            J_rest_tail=np.ascontiguousarray(result.joints_rest_tail, dtype=np.float64),
            J_posed=np.ascontiguousarray(result.joints_posed, dtype=np.float64),
            R_pose=np.ascontiguousarray(result.R_pose, dtype=np.float64),
            R_unpose=np.ascontiguousarray(result.R_unpose, dtype=np.float64),
            root_shift=np.ascontiguousarray(result.root_shift, dtype=np.float64),
            rest_shift=np.ascontiguousarray(result.rest_shift, dtype=np.float64),
            scale_height=np.float64(result.scale_height),
            height_m=np.float64(result.height_m),
            bone_names=np.array(result.bone_names),
            template_id=np.array(result.template_id),
            topology_id=np.array(result.topology_id),
            metrics_json=np.array(metrics_json),
        )
        os.replace(tmp_path, dst)
    finally:
        tmp_path.unlink(missing_ok=True)
    return dst


def load_fit_artifact(path: Union[str, Path]) -> FitResult:
    """Load a ``FitResult`` previously written by ``save_fit_artifact`` (``allow_pickle=False``)."""
    src = Path(path)
    with np.load(src, allow_pickle=False) as arch:
        metrics = json.loads(str(arch["metrics_json"])) if "metrics_json" in arch.files else {}
        bone_names = tuple(str(x) for x in arch["bone_names"]) if "bone_names" in arch.files else ()
        template_id = str(arch["template_id"]) if "template_id" in arch.files else "hm08_anny_frozen"
        topology_id = str(arch["topology_id"])
        height_m = float(arch["height_m"]) if "height_m" in arch.files else 0.0
        return FitResult(
            template_id=template_id,
            topology_id=topology_id,
            height_m=height_m,
            vertices_rest=np.asarray(arch["X_rest"], dtype=np.float64),
            joints=np.asarray(arch["J_rest"], dtype=np.float64),
            metrics=metrics,
            vertices_posed=np.asarray(arch["X_posed"], dtype=np.float64),
            vertices_init=np.asarray(arch["V_posed_init"], dtype=np.float64),
            joints_rest_tail=np.asarray(arch["J_rest_tail"], dtype=np.float64),
            joints_posed=np.asarray(arch["J_posed"], dtype=np.float64),
            bone_names=bone_names,
            R_pose=np.asarray(arch["R_pose"], dtype=np.float64),
            R_unpose=np.asarray(arch["R_unpose"], dtype=np.float64),
            root_shift=np.asarray(arch["root_shift"], dtype=np.float64),
            rest_shift=np.asarray(arch["rest_shift"], dtype=np.float64),
            scale_height=float(arch["scale_height"]),
        )
