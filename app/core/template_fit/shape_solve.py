"""Slider values for a given body: the way back from a body on the template to the sliders of ``shape_body``.

The template fit (``api.fit_body``) brings a picture's mesh onto the template's own vertices. Here the slider body is
moved towards that body, vertex by vertex, by damped Gauss-Newton steps on the small preview surface. The result is an
approximation by nature: the sliders span far fewer shapes than a mesh has.

- **Pose is not shape.** Every limb segment of the target is laid rigidly onto the slider body before the comparison, and
  a small rigid motion per segment is solved along with the sliders; torso and head count as one segment each.
- **Limb lengths would hide in that freedom**, so the distances between the joints (centres of the rings where two bones
  share the skin) are matched on their own.
- **Gender and age are given**, never solved: they come from the profile, and a flat chest is no reason for another gender.
- A ridge keeps every value the body does not call for at its start.
"""
from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Dict, List, Mapping, Tuple

import numpy as np
from scipy.optimize import lsq_linear

from app.core import body_templates as bt
from app.core.template_fit import shape_body as sb

RIDGE, NUISANCE, LENGTHS = 0.001, 0.002, 0.5
STEPS, STEP_MAX, DONE = 12, 0.5, 0.02
#: Across the surface a vertex may slide along it: only this share of a sideways difference counts.
SLIDE = 0.35
FIXED = ("gender", "age")

_LENGTHS: Tuple[Tuple[str, str], ...] = (
    ("LeftArm", "LeftForeArm"), ("LeftForeArm", "LeftHand"), ("RightArm", "RightForeArm"), ("RightForeArm", "RightHand"),
    ("LeftUpLeg", "LeftLeg"), ("LeftLeg", "LeftFoot"), ("RightUpLeg", "RightLeg"), ("RightLeg", "RightFoot"),
    ("LeftArm", "RightArm"), ("LeftUpLeg", "RightUpLeg"), ("LeftUpLeg", "Neck"), ("RightUpLeg", "Neck"),
    ("LeftArm", "Neck"), ("RightArm", "Neck"), ("Neck", "Head"))


def _segment(bone: str) -> str:
    if bone.startswith(("Hips", "Spine")) or bone.endswith("Shoulder"):
        return "torso"
    return "head" if bone.startswith(("Neck", "Head")) else bone


@dataclass
class _Surface:
    """What the solver reads of the template on the preview's vertices."""

    match: np.ndarray      # preview vertex -> template vertex
    segments: np.ndarray   # (V, S) weights of the rigid segments
    rings: Dict[str, np.ndarray]   # joint -> normalised vertex weights of its ring
    tris: np.ndarray


def _surface(tpl: bt.BodyTemplate, preview: sb.ShapePreview, height_m: float, values: Mapping[str, float]) -> _Surface:
    from app.core import fit_kernels
    arrays = bt.load_arrays(tpl)
    names = [str(n).split(":")[-1] for n in arrays["bone_names"]]
    parents = [int(p) for p in arrays["parent_idx"]]
    w52 = np.asarray(arrays["W52"], dtype=np.float64)
    body = sb.shape_body(height_m, values, {}, tpl.id).vertices_posed
    _d, match = fit_kernels.kdtree(np.ascontiguousarray(body)).query(_shape(preview, height_m, values, {})[0])
    match = np.asarray(match, dtype=np.int64)
    w = w52[match]
    labels = list(dict.fromkeys(_segment(n) for n in names))
    segments = np.stack([w[:, [i for i, n in enumerate(names) if _segment(n) == s]].sum(axis=1) for s in labels], axis=1)
    rings = {}
    for joint in {j for pair in _LENGTHS for j in pair}:
        i = names.index(joint)
        ring = w[:, i] * w[:, parents[i]]
        rings[joint] = ring / ring.sum()
    return _Surface(match, segments, rings, preview.tris.astype(np.int64))


def _shape(preview: sb.ShapePreview, height_m: float, phenotypes: Mapping[str, float], details: Mapping[str, float]
           ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(the placed surface, the solved phenotype vector, the raw surface before the own shapes)"""
    ph, lc = preview.params(phenotypes, details, height_m)
    raw = preview.raw(ph, lc).astype(np.float64)
    return sb.placed(sb.own_shapes(raw, preview.masks, details), height_m), ph, raw


def _jacobian(preview: sb.ShapePreview, sliders: List[sb.Slider], values: np.ndarray, details: Mapping[str, float],
              ph: np.ndarray, raw: np.ndarray, height_m: float) -> np.ndarray:
    """(3V, sliders): how the surface moves with every slider while the height stays the asked one."""
    own_base = sb.own_shapes(raw, preview.masks, details)
    weights = preview._weights(ph)

    def by_phenotype(index: int) -> np.ndarray:
        step = 0.02 if ph[index] <= 0.98 else -0.02
        moved = ph.copy()
        moved[index] += step
        return ((preview._weights(moved) - weights) @ preview.deltas).astype(np.float64) / step

    top, bottom = int(np.argmax(raw[:, 2])), int(np.argmin(raw[:, 2]))
    i_height = preview.phenotypes.index("height")
    taller = by_phenotype(i_height)
    grows = float(taller[3 * top + 2] - taller[3 * bottom + 2])
    solvable = 0.001 < ph[i_height] < 0.999 and grows > 1e-3
    out = np.zeros((raw.size, len(sliders)))
    for j, s in enumerate(sliders):
        if s.key in FIXED:
            continue
        if s.key in sb.OWN_SHAPES:
            step = 0.05 if values[j] + 0.05 <= s.max else -0.05
            moved = sb.own_shapes(raw, preview.masks, {**details, s.key: values[j] + step})
            out[:, j] = ((moved - own_base) / step).ravel()
            continue
        if s.kind == sb.PHENOTYPE:
            g = by_phenotype(preview.phenotypes.index(s.key))
        else:
            row = preview.details.index(s.key)
            side = preview.pos[row] if values[j] >= 0.0 else -preview.neg[row]
            g = np.asarray(side.todense(), dtype=np.float64).ravel()
        gain = float(g[3 * top + 2] - g[3 * bottom + 2])
        # the height is held by the height value itself; at its end the whole body is scaled instead
        out[:, j] = g - (gain / grows) * taller if solvable else g - (gain / height_m) * raw.ravel()
    return out


def _laid_on(target: np.ndarray, onto: np.ndarray, segments: np.ndarray) -> np.ndarray:
    """``target`` in the pose of ``onto``: the best rigid motion of every segment, blended by its weights."""
    out = np.zeros_like(target)
    for w in segments.T:
        at = w > 0.02
        if not at.any():
            continue
        share = w[at] / w[at].sum()
        a, b = target[at], onto[at]
        mid_a, mid_b = share @ a, share @ b
        u, _s, vt = np.linalg.svd((b - mid_b).T @ ((a - mid_a) * share[:, None]))
        turn = u @ np.diag([1.0, 1.0, np.sign(np.linalg.det(u @ vt))]) @ vt
        out[at] += w[at, None] * ((a - mid_a) @ turn.T + mid_b)
    return out / np.maximum(np.where(segments > 0.02, segments, 0.0).sum(axis=1), 1e-9)[:, None]


def _normals(x: np.ndarray, tris: np.ndarray) -> np.ndarray:
    face = np.cross(x[tris[:, 1]] - x[tris[:, 0]], x[tris[:, 2]] - x[tris[:, 0]])
    n = np.stack([np.bincount(tris.ravel(), weights=np.repeat(face[:, k], 3), minlength=len(x)) for k in range(3)], axis=1)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def solve_sliders(target_rest: np.ndarray, height_m: float, gender: float, age: float,
                  template_id: str = sb.DEFAULT_TEMPLATE) -> Dict[str, Any]:
    """The sliders nearest to ``target_rest`` (a body on the template's vertices): ``phenotypes``, ``details`` and
    ``accuracy`` in millimetres (surface: median and 95 %, lengths: the largest joint distance error)."""
    t0 = time.perf_counter()
    tpl = sb._template(template_id)
    preview = sb.preview(template_id)
    sliders = list(sb.SLIDERS)
    lo, hi = (np.array([getattr(s, k) for s in sliders]) for k in ("min", "max"))
    start = np.array([{"gender": gender, "age": age}.get(s.key, s.default) for s in sliders])
    start = np.clip(start, lo, hi)
    free = np.array([s.key not in FIXED for s in sliders])

    def named(v: np.ndarray, kind: str) -> Dict[str, float]:
        return {s.key: float(x) for s, x in zip(sliders, v) if s.kind == kind}

    surface = _surface(tpl, preview, height_m, named(start, sb.PHENOTYPE))
    target = np.asarray(target_rest, dtype=np.float64)[surface.match]
    target = target * (height_m / float(np.ptp(np.asarray(target_rest)[:, 2])))

    def joints(x: np.ndarray) -> Dict[str, np.ndarray]:
        return {k: ring @ x for k, ring in surface.rings.items()}

    def lengths(x: np.ndarray) -> np.ndarray:
        at = joints(x)
        return np.array([np.linalg.norm(at[a] - at[b]) for a, b in _LENGTHS])

    wanted = lengths(target)
    values, n_v = start.copy(), len(target)
    root = np.sqrt(n_v)
    steps, last = 0, np.inf
    for steps in range(1, STEPS + 1):
        details = named(values, sb.DETAIL)
        x, ph, raw = _shape(preview, height_m, named(values, sb.PHENOTYPE), details)
        jac = _jacobian(preview, sliders, values, details, ph, raw, height_m)
        gap = _laid_on(target, x, surface.segments) - x
        normal = _normals(x, surface.tris)
        weight = np.where(x[:, 2] > 0.87 * height_m, 1.6, 1.0) * np.where(np.abs(x[:, 0]) > 0.3, 0.6, 1.0)
        rigid = []
        for w in surface.segments.T:
            if w.sum() < 1.0:
                continue
            centre = (w @ x) / w.sum()
            for axis in np.eye(3):
                rigid.append((w[:, None] * axis).ravel())
                rigid.append((8.0 * w[:, None] * np.cross(axis, x - centre)).ravel())
        rigid = np.array(rigid).T

        def seen(m: np.ndarray) -> np.ndarray:
            m = m.reshape(n_v, 3, -1)
            across = np.einsum("vi,vij->vj", normal, m)
            return ((SLIDE * m + (1.0 - SLIDE) * normal[:, :, None] * across[:, None, :])
                    * weight[:, None, None]).reshape(3 * n_v, -1)

        at, moves = joints(x), jac.reshape(n_v, 3, -1)
        ring_moves = {k: np.einsum("v,vij->ij", ring, moves) for k, ring in surface.rings.items()}
        now, length_jac = lengths(x), np.empty((len(_LENGTHS), len(sliders)))
        for k, (a, b) in enumerate(_LENGTHS):
            length_jac[k] = (at[a] - at[b]) / now[k] @ (ring_moves[a] - ring_moves[b])
        n_s, n_r = len(sliders), rigid.shape[1]
        rows = np.vstack([np.hstack([seen(jac), seen(rigid)]),
                          np.hstack([np.eye(n_s) * RIDGE * root, np.zeros((n_s, n_r))]),
                          np.hstack([np.zeros((n_r, n_s)), np.eye(n_r) * NUISANCE * root]),
                          np.hstack([length_jac * LENGTHS * root, np.zeros((len(_LENGTHS), n_r))])])
        right = np.concatenate([seen(gap).ravel(), -RIDGE * root * (values - start), np.zeros(n_r),
                                (wanted - now) * LENGTHS * root])
        # the triangle of the normal equations: the bounded solver works on ~150 rows instead of 37,000
        r = np.linalg.cholesky(rows.T @ rows).T
        seen_right = np.linalg.solve(r.T, rows.T @ right)
        cost = float(right @ right)
        if cost > 0.995 * last:
            break
        last = cost
        room = np.where(free, 1.0, 0.0)
        solved = lsq_linear(r, seen_right, bounds=(
            np.concatenate([(lo - values) * room - 1e-9, np.full(n_r, -1.0)]),
            np.concatenate([(hi - values) * room + 1e-9, np.full(n_r, 1.0)])))
        move = np.clip(solved.x[:n_s], -STEP_MAX, STEP_MAX) * room
        values = np.clip(values + move, lo, hi)
        if np.abs(move).max() < DONE:
            break
    phenotypes, details = sb.clean_values({k: round(v, 3) for k, v in named(values, sb.PHENOTYPE).items()},
                                          {k: round(v, 2) for k, v in named(values, sb.DETAIL).items() if abs(v) >= 0.02})
    x, _ph, _raw = _shape(preview, height_m, phenotypes, details)
    gap = _laid_on(target, x, surface.segments) - x
    off = 1000.0 * np.abs(np.einsum("ij,ij->i", gap, _normals(x, surface.tris)))
    return {"phenotypes": phenotypes, "details": details, "steps": steps, "seconds": round(time.perf_counter() - t0, 1),
            "accuracy": {"surface_p50_mm": round(float(np.median(off)), 1), "surface_p95_mm": round(float(np.percentile(off, 95)), 1),
                         "lengths_max_mm": round(1000.0 * float(np.abs(lengths(x) - wanted).max()), 1)}}
