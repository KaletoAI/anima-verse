"""The unrigged partner of a body the template fit rigged.

Clothing is fitted on a pair: the body as its mesher delivered it (the frame of its views) and the same body rigged in
the T-pose; ``garment_fit.uv_correspondence`` pairs their vertices through the shared UV atlas. A rigger that skins the
source keeps that atlas; the template fit replaces the mesh, so the rigged body has the template's UVs and nothing pairs
up. The fit does know the body in both poses: ``partner`` returns the rigged body's own mesh (its vertices, faces and
UVs) in the source's pose, frame and units — what stands in for the unrigged source wherever the pair is read.

The fitted positions come from the rig run (``remember``) or, for a body rigged before this file existed or after the
cache was cleared, from one more fit of the retained source (``fit_body_pooled``, about half a minute, no hub job). They
are kept in the world's ``.cache/template_pose`` by the source's content, the height and the template.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile
from typing import Any, Dict, Mapping, Tuple

import numpy as np

from app.core.log import get_logger

logger = get_logger("template_fit.partner")

#: The edges of the rigged body against those of the fitted pose, whatever the pose and size: the median deviation of their
#: ratio. The same body reads 0.008-0.019, another one 0.07-0.12 (four characters, 2026-12-23).
EDGE_MISMATCH_MAX = 0.03
#: How many atlas triangles round a UV are searched for the one it lies in.
NEAR_TRIANGLES = 24
#: How many fitted poses the cache keeps (about 0.5 MB each).
KEEP = 60


class PartnerError(ValueError):
    """The rigged body is not the fit of this source."""


def _template_of(meta: Mapping[str, Any]) -> Tuple[str, float]:
    """``(template id, height in metres)`` of a body the template fit rigged from a source mesh, else ``("", 0)``."""
    metrics = (meta or {}).get("rig_metrics") or {}
    if (meta or {}).get("body_shape"):
        return "", 0.0         # a slider body: its unrigged file is the finished body already
    return str(metrics.get("template_id") or ""), float(metrics.get("height_m") or 0.0)


def _cache_dir() -> Path:
    from app.core import paths
    return paths.get_storage_dir() / ".cache" / "template_pose"


def _cache_path(source: bytes, template_id: str, height_m: float) -> Path:
    from app.core import body_templates as bt
    tpl = bt.get_template(template_id)
    if tpl is None:
        raise PartnerError(f"Unknown body template: {template_id!r}")
    key = hashlib.sha256(f"{hashlib.sha256(source).hexdigest()}|{tpl.topology_id}|{height_m:.4f}".encode()).hexdigest()
    return _cache_dir() / f"{key[:32]}.npz"


def remember(source: bytes, fit: Any) -> None:
    """Keep the fitted pose of ``source`` (a ``FitResult``)."""
    path = _cache_path(source, fit.template_id, float(fit.height_m))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".npz")
    os.close(fd)
    try:
        np.savez_compressed(tmp, posed=np.asarray(fit.vertices_posed, np.float32))
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    ages = []
    for p in path.parent.glob("*.npz"):
        try:
            ages.append((p.stat().st_mtime, p))
        except FileNotFoundError:      # another fit tidied it away meanwhile
            continue
    for _age, old in sorted(ages, reverse=True)[KEEP:]:
        old.unlink(missing_ok=True)


def _pose(source: bytes, template_id: str, height_m: float) -> np.ndarray:
    from app.core.keyed_lock import keyed_lock
    path = _cache_path(source, template_id, height_m)
    with keyed_lock("template_pose", path.name):
        try:
            return _read(path)
        except FileNotFoundError:
            from app.core.template_fit.api import fit_body_pooled
            logger.info("Template fit: the pose of a rigged body is not stored — fitting its source once more")
            with tempfile.TemporaryDirectory(prefix="av-tpl-pose-") as tmp:
                glb = Path(tmp) / "source.glb"
                glb.write_bytes(source)
                fit = fit_body_pooled(glb, height_m, template_id)
            remember(source, fit)
            return np.asarray(fit.vertices_posed, np.float32).astype(np.float64)


def _read(path: Path) -> np.ndarray:
    """A kept pose; it counts as just used."""
    with open(path, "rb") as opened:
        os.utime(opened.fileno())
        with np.load(opened, allow_pickle=False) as arch:
            return np.asarray(arch["posed"], np.float64)


def on_template(uvs: np.ndarray, template_id: str) -> Tuple[np.ndarray, np.ndarray]:
    """``(template vertices [n, 3], their weights [n, 3])`` behind every vertex of the rigged body, read from its UV
    (glTF: v from the top): the triangle of the template's atlas it lies in. A template vertex is its own corner; what
    the local steps after the rig run split off (the extension bones refine the mesh round them) lies between three."""
    from scipy.spatial import cKDTree
    from app.core import body_templates as bt
    arrays = bt.load_arrays(bt.get_template(template_id))
    faces = np.asarray(arrays["F"], np.int64)
    tri = np.asarray(arrays["UV"], np.float64)[np.asarray(arrays["FL"], np.int64)]
    want = np.column_stack([uvs[:, 0], 1.0 - uvs[:, 1]])
    _, near = cKDTree(tri.mean(axis=1)).query(want, k=NEAR_TRIANGLES)
    a, b, c = (tri[near][:, :, i] for i in range(3))
    ab, ac, ap = b - a, c - a, want[:, None] - a
    det = ab[..., 0] * ac[..., 1] - ab[..., 1] * ac[..., 0]
    det = np.where(np.abs(det) < 1e-16, np.inf, det)
    wb = (ap[..., 0] * ac[..., 1] - ap[..., 1] * ac[..., 0]) / det
    wc = (ab[..., 0] * ap[..., 1] - ab[..., 1] * ap[..., 0]) / det
    weights = np.stack([1.0 - wb - wc, wb, wc], axis=-1)
    weights[~np.isfinite(det)] = -np.inf       # a triangle without area in the atlas holds nothing
    best = np.argmax(weights.min(axis=-1), axis=1)
    rows = np.arange(len(want))
    inside = np.clip(weights[rows, best], 0.0, None)
    return faces[near[rows, best]], inside / inside.sum(axis=1, keepdims=True)


def edge_mismatch(a: np.ndarray, b: np.ndarray, faces: np.ndarray) -> float:
    """How differently the two shapes of one mesh are built: the median deviation of their edge-length ratio."""
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]]])
    la, lb = (np.linalg.norm(x[edges[:, 0]] - x[edges[:, 1]], axis=1) for x in (a, b))
    ok = (la > 1e-5) & (lb > 1e-5)
    if not ok.any():
        return float("inf")
    ratio = la[ok] / lb[ok]
    return float(np.median(np.abs(ratio / np.median(ratio) - 1.0)))


def partner(rigged: bytes, unrigged: bytes, meta: Mapping[str, Any]) -> bytes:
    """What stands for the unrigged source beside ``rigged``: ``unrigged`` itself unless the template fit rigged it."""
    template_id, height_m = _template_of(meta)
    if not template_id or height_m <= 0.0:
        return unrigged
    from app.core import glb_mesh
    posed = _pose(unrigged, template_id, height_m)
    body = glb_mesh.body_arrays(rigged)
    vertices, weights = on_template(body.uvs, template_id)
    source = glb_mesh.body_arrays(unrigged).positions
    # ``prepare_target`` scaled the source to the height and put its box on the origin (z up): back into its frame
    low, high = source.min(axis=0), source.max(axis=0)
    scale = height_m / float(high[1] - low[1])
    mid = 0.5 * (low + high)
    at = np.einsum("ni,nik->nk", weights, posed[vertices])
    off = edge_mismatch(body.positions, at, body.faces)
    if off > EDGE_MISMATCH_MAX:
        raise PartnerError(f"The rigged body is not the template fit of its source (edges differ by {off:.1%})")
    back = np.column_stack([at[:, 0] / scale + mid[0], at[:, 2] / scale + low[1], -at[:, 1] / scale + mid[2]])
    return glb_mesh.static_glb(back, body.faces, body.uvs)


def with_partner(snapshot: Dict[str, Any]) -> bytes:
    """``partner`` of a body snapshot (``{"rigged", "unrigged", "meta"}``)."""
    return partner(snapshot["rigged"], snapshot["unrigged"], snapshot.get("meta") or {})
