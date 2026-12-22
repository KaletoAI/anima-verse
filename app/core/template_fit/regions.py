"""Body regions a template knows by its topology, read back from a finished model.

A template-fitted model keeps the template's UV atlas through every later step, whatever a glTF export does to the
vertex order. A per-vertex region of the template is therefore looked up by UV on the model itself.

The one region so far is the chest pair (``chest_region_w``: Anny's CC0 skin weights of its two chest bones on the
template vertices). It replaces the outline the extension-bone script otherwise measures from the front depth map: on a
fitted body that outline came out 8.3 cm high instead of 11.3 cm, which tilted the attachment wall and let the region
run onto the back.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.core.log import get_logger

logger = get_logger("template_fit.regions")

#: A model vertex belongs to a template corner when their UVs agree this closely (a 4096 texel is 2.4e-4).
UV_MATCH_MAX = 2e-4
#: Share of the model's vertices that must match, else the model does not carry this template's atlas.
UV_MATCH_MIN_SHARE = 0.95
#: Build of the template's chest outline: part of the extension fingerprint, so a change here makes models due.
OUTLINE_BUILD = 1
#: Share of the region's template vertices that must still be on the model.
REGION_MIN_SHARE = 0.95
#: Weight levels the outline is read at. Calibrated on the outline measured on the same character's previous rig
#: (inner 0.020, outer 0.146, bottom 1.208, top 1.321 m; these levels give 0.025, 0.143, 1.216, 1.328 m).
EXTENT_LEVEL = 0.10
BACK_LEVEL = 0.25
TOP_LEVEL = 0.40


def _corner_vertex(arrays: Any) -> np.ndarray:
    """The template vertex of every UV corner."""
    out = np.empty(len(arrays["UV"]), np.int64)
    out[np.asarray(arrays["FL"]).ravel()] = np.asarray(arrays["F"]).ravel()
    return out


def template_vertices(glb: bytes, template_id: str) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """``(V_tpl, tpl_to_glb)`` of a finished template-fitted model: per template vertex its position (glTF space,
    y up, metres, bind pose) and its index in ``glb_mesh.body_arrays(glb).positions``, so
    ``positions[tpl_to_glb] == V_tpl``. A template vertex the model no longer has (cut out by an inset part) has
    index -1 and a NaN position. None when the model does not carry the template's atlas.

    Read from the model itself, never stored: every later step (extension bones, hair strip, posture) may move or
    re-order vertices, and a stored copy would have to follow each of them."""
    from app.core import body_templates as bt
    from app.core import fit_kernels, glb_mesh
    tpl = bt.get_template(template_id)
    if tpl is None:
        return None
    arrays = bt.load_arrays(tpl)
    body = glb_mesh.body_arrays(glb)
    corners = np.column_stack([arrays["UV"][:, 0], 1.0 - np.asarray(arrays["UV"][:, 1])]).astype(np.float64)
    dist, idx = fit_kernels.kdtree(np.ascontiguousarray(body.uvs, np.float64)).query(
        np.ascontiguousarray(corners), k=1)
    dist, idx = np.ravel(dist), np.ravel(idx).astype(np.int64)
    # the best of a vertex's corners: written in order of falling distance, so the closest one stays
    order = np.argsort(-dist, kind="stable")
    order = order[dist[order] <= UV_MATCH_MAX]
    tpl_to_glb = np.full(len(arrays["V0"]), -1, np.int64)
    tpl_to_glb[_corner_vertex(arrays)[order]] = idx[order]
    found = tpl_to_glb >= 0
    if found.mean() < UV_MATCH_MIN_SHARE:
        return None
    vertices = np.full((len(tpl_to_glb), 3), np.nan)
    vertices[found] = body.positions[tpl_to_glb[found]]
    return vertices, tpl_to_glb


def chest_outline(glb: bytes, template_id: str) -> Optional[Dict[str, Any]]:
    """The chest pair's outline on a template-fitted model, in the extension script's side coordinates (``d`` from
    the midline, ``z`` up, metres; one outline for both sides), plus ``back``: the depth (front = -y) the region
    never passes. None when the template has no chest region or the model does not carry its atlas."""
    from app.core import body_templates as bt
    tpl = bt.get_template(template_id)
    if tpl is None:
        return None
    arrays = bt.load_arrays(tpl)
    if "chest_region_w" not in arrays:
        return None
    read = template_vertices(glb, template_id)
    if read is None:
        return None
    weights = np.asarray(arrays["chest_region_w"], np.float64)
    found = read[1] >= 0
    # Judged on the region itself: parts built elsewhere (mouth, inset) add vertices of their own and cut others.
    if found[(weights > EXTENT_LEVEL).any(axis=1)].mean() < REGION_MIN_SHARE:
        return None
    positions, weights = read[0][found], weights[found]
    rows: List[List[float]] = []
    for column, sign in ((0, 1.0), (1, -1.0)):
        w = weights[:, column]
        if not (w > TOP_LEVEL).any():
            return None
        side, up, depth = sign * positions[:, 0], positions[:, 1], -positions[:, 2]
        extent = w > EXTENT_LEVEL
        rows.append([*np.percentile(side[extent], [1, 99]), np.percentile(up[extent], 1),
                     np.percentile(up[w > TOP_LEVEL], 99), np.percentile(depth[w > BACK_LEVEL], 99)])
    inner, outer, bottom, top, back = (float(x) for x in np.mean(rows, axis=0))
    centre, half = [0.5 * (inner + outer), 0.5 * (bottom + top)], [0.5 * (outer - inner), 0.5 * (top - bottom)]
    if min(half) <= 0.0:
        return None
    return {"centre": centre, "half": half, "inner": inner, "outer": outer, "bottom": bottom, "top": top,
            "circle": [*centre, 0.5 * (half[0] + half[1])], "back": back, "source": "template"}


def _template_id(meta: Dict[str, Any]) -> str:
    return str(meta.get("template_id") or (meta.get("rig_metrics") or {}).get("template_id") or "")


def mark_template_source(groups: List[Dict[str, Any]], meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """``groups`` with ``template_source`` on every ``pair_protrusion`` group of a template-fitted model. The key is
    part of ``extension_rig_fingerprint``: a model built from the surface measurement, or with an older outline, is
    due for an extension rebuild. Unchanged for every other model."""
    template_id = _template_id(meta)
    if not template_id:
        return groups
    return [{**g, "template_source": f"{template_id}:{OUTLINE_BUILD}"} if g.get("op") == "pair_protrusion" else g
            for g in groups]


def with_template_outlines(groups: List[Dict[str, Any]], glb: bytes, meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """``groups`` with the template's chest outline on every ``pair_protrusion`` group, when ``meta`` names a body
    template; unchanged for every other model."""
    template_id = _template_id(meta)
    if not template_id or not any(g.get("op") == "pair_protrusion" for g in groups):
        return groups
    outline = chest_outline(glb, template_id)
    if outline is None:
        logger.warning("Template %s gives no chest outline on this model: the surface measurement is used", template_id)
        return groups
    return [{**g, "outline": outline} if g.get("op") == "pair_protrusion" else g for g in groups]
