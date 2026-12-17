"""A body shape under a template piece takes the skin of the body the piece was draped on.

User report 2026-12-17 (Ragna): a figure on a meshed body SHAPE (``figure.wanted.shape`` — e.g. an ``in_body`` piece
such as painted feet makes a new body mesh from a dressed picture) wears its template pieces exactly as they were
draped on the PLAIN base body. The shape is its own hub mesh and stands up to 34 mm outside the base body (median
6.6 mm, p95 22 mm on Ragna's ``obad200f18``), so it showed through the dress at the shoulders, the upper arms and
the hips, while the same drape lies clean on the base body.

Rule. Per body vertex of the assembled (bare) body within ``REACH_M`` of a template piece: its nearest vertex ``b``
on the drape's base body (dense: a rigged base carries some 600 k vertices) and that vertex's normal ``n``; the
vertex stands ``out = (v - b) . n`` outside the base skin. Where ``b`` is COVERED by the pieces (``body_cover``'s
cone rays from the base body, the body the cloth was draped on) the vertex is pulled in by ``out`` along ``n``; over
``FADE_M`` beyond the covered skin the pull fades linearly to nothing, so the shape's own skin at a neckline, a cuff
or a hem meets the pulled part without a step. A vertex inside the base skin (``out`` <= 0) never moves. Hidden
skin is never seen, so nothing is lost; what is seen of the shape keeps its own form.

Numpy + pykdtree on the CPU, no hub job, no new drape. ``VERSION`` enters the assembly state of every template
piece, so a changed rule re-assembles once.
"""
from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

VERSION = 1
#: A body vertex further than this from every piece vertex is never moved (nothing of a piece lies over it).
REACH_M = 0.12
#: The band beyond the covered skin over which the pull fades out.
FADE_M = 0.02
#: A pull below this is left alone (noise of two meshes of the same body).
MIN_PULL_M = 0.0005


def _normals(P: np.ndarray, F: np.ndarray) -> np.ndarray:
    from app.core import body_cover
    return body_cover.vertex_normals(P, F)


def pulled_positions(body_pos: np.ndarray, base_pos: np.ndarray, base_faces: np.ndarray,
                     pieces: Sequence[Tuple[np.ndarray, np.ndarray]]) -> Tuple[np.ndarray, Dict[str, Any]]:
    """(new body positions, stats) — see the module rule. ``body_pos`` the assembled body's vertices, ``base_pos`` /
    ``base_faces`` the drape's base body, ``pieces`` (positions, faces) of the template pieces, all in one space."""
    from app.core import body_cover
    from app.core.fit_kernels import kdtree as KDTree
    B = np.asarray(body_pos, np.float64).copy()
    stats: Dict[str, Any] = {"version": VERSION, "near": 0, "covered_base": 0, "moved": 0, "max_mm": 0.0}
    pieces = [(np.asarray(p, np.float64), np.asarray(f, np.int64).reshape(-1, 3)) for p, f in pieces if len(p)]
    base = np.ascontiguousarray(np.asarray(base_pos, np.float64))
    if not pieces or not len(B) or not len(base):
        return B, stats
    G = np.ascontiguousarray(np.concatenate([p for p, _f in pieces]))
    dist, _ = KDTree(G).query(np.ascontiguousarray(B), k=1, distance_upper_bound=REACH_M)
    near = np.flatnonzero(np.isfinite(dist))
    stats["near"] = int(len(near))
    if not len(near):
        return B, stats
    nb = _normals(base, np.asarray(base_faces, np.int64).reshape(-1, 3))
    _d, bi = KDTree(base).query(np.ascontiguousarray(B[near]), k=1)
    out = np.einsum("ij,ij->i", B[near] - base[bi], nb[bi])
    poke = out > MIN_PULL_M
    if not poke.any():
        return B, stats
    # The base skin the pieces cover: the cone rays of ``body_cover`` from the base vertices near the moved ones
    # (``FADE_M`` around them, so the fade can find its covered seeds).
    tree = KDTree(base)
    seeds = np.unique(bi[poke])
    ring = tree.query(np.ascontiguousarray(base[seeds]), k=24, distance_upper_bound=FADE_M)[1]
    cand = np.unique(np.concatenate([seeds, ring[ring < len(base)].ravel()]))
    cand = cand[np.linalg.norm(nb[cand], axis=1) > 0]
    occ = body_cover.Occupancy(pieces)
    covered = cand[body_cover.rays_blocked(base[cand], nb[cand], occ).all(axis=1)]
    stats["covered_base"] = int(len(covered))
    if not len(covered):
        return B, stats
    dc, _ = KDTree(np.ascontiguousarray(base[covered])).query(np.ascontiguousarray(base[bi]), k=1,
                                                              distance_upper_bound=FADE_M)
    weight = np.where(np.isfinite(dc), 1.0 - np.minimum(np.nan_to_num(dc, posinf=FADE_M), FADE_M) / FADE_M, 0.0)
    pull = np.where(poke, out, 0.0) * weight
    move = pull > MIN_PULL_M
    B[near[move]] -= nb[bi[move]] * pull[move][:, None]
    stats["moved"] = int(move.sum())
    stats["max_mm"] = round(float(pull.max()) * 1000.0, 1) if move.any() else 0.0
    return B, stats


def pull_prims(prims: List[Any], base_prims: List[Any],
               pieces: Sequence[Tuple[np.ndarray, np.ndarray]]) -> Tuple[Dict[int, Any], Dict[str, Any]]:
    """``pulled_positions`` over the body primitives (``glb_mesh.Prim``): the changed primitives keyed by index for
    ``glb_mesh.rewrite_body_primitives`` (positions, and the NORMAL of the moved vertices recomputed from their
    faces; faces, UVs, skin and morph targets untouched) and the stats."""
    from dataclasses import replace
    if not prims or not base_prims:
        return {}, {"version": VERSION, "near": 0, "covered_base": 0, "moved": 0, "max_mm": 0.0}
    offs = np.concatenate([[0], np.cumsum([len(p.positions) for p in prims])]).astype(np.int64)
    B = np.concatenate([p.positions for p in prims])
    boffs = np.concatenate([[0], np.cumsum([len(p.positions) for p in base_prims])]).astype(np.int64)
    BP = np.concatenate([p.positions for p in base_prims])
    BF = np.concatenate([np.asarray(p.faces, np.int64) + boffs[i] for i, p in enumerate(base_prims)])
    new, stats = pulled_positions(B, BP, BF, pieces)
    out: Dict[int, Any] = {}
    for i, p in enumerate(prims):
        pos = new[offs[i]:offs[i + 1]]
        moved = np.any(pos != p.positions, axis=1)
        if not moved.any():
            continue
        attrs = dict(p.attributes)
        if "NORMAL" in attrs and len(p.faces):
            normals = np.asarray(attrs["NORMAL"], np.float64).copy()
            fresh = _normals(pos, np.asarray(p.faces, np.int64))
            ok = moved & (np.linalg.norm(fresh, axis=1) > 0)
            normals[ok] = fresh[ok]
            attrs["NORMAL"] = normals
        out[i] = replace(p, positions=pos, attributes=attrs)
    return out, stats
