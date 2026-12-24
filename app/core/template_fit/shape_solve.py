"""Slider values for a given body: the way back from a body on the template to the sliders of ``shape_body``.

The template fit (``api.fit_body``) brings a picture's mesh onto the template's own vertices. Here the slider body is
moved towards that body, vertex by vertex, by damped Gauss-Newton steps on the small preview surface. The result is an
approximation by nature: the sliders span far fewer shapes than a mesh has.

- **Pose is not shape.** Every limb segment of the target is laid rigidly onto the slider body before the comparison, and
  a small rigid motion per segment is solved along with the sliders; the torso bends at the
  hips, the waist and the chest (a body in a picture rarely stands straight).
- **Limb lengths would hide in that freedom**, so the distances between the joints (centres of the rings where two bones
  share the skin) are matched on their own.
- **Gender and age are given**, never solved: they come from the profile, and a flat chest is no reason for another gender.
- A ridge keeps every value the body does not call for at its start.
- **The face is solved again on its own** (``_face``): beside a whole body it hardly counts.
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
#: At most so many steps, no value further than this in one; done once a step lowers the cost by less than this share.
STEPS, STEP_MAX, DONE = 12, 0.5, 0.01
#: How much more the head and the chest count than their area.
HEAD, CHEST = 2.5, 3.0
#: Across the surface a vertex may slide along it: only this share of a sideways difference counts.
SLIDE = 0.5
#: Where a person's features come from shapes the whole body a little, so a body fitted a few millimetres off would decide
#: it (it gave a European face Asian features): held in the first solve, found from the face alone.
FEATURES = ("african", "asian", "caucasian")
FIXED = ("gender", "age")
#: The second solve, for the face alone: its groups, its ridge, its steps, and the difference (metres) from which a vertex
#: counts less and less (an ear or a strand that was fitted wrongly pulls at nothing else).
FACE_GROUPS = ("head", "eyes", "nose", "mouth")
FACE_RIDGE, FACE_STEPS, FACE_OFF = 0.0002, 5, 0.004

_LENGTHS: Tuple[Tuple[str, str], ...] = (
    ("LeftArm", "LeftForeArm"), ("LeftForeArm", "LeftHand"), ("RightArm", "RightForeArm"), ("RightForeArm", "RightHand"),
    ("LeftUpLeg", "LeftLeg"), ("LeftLeg", "LeftFoot"), ("RightUpLeg", "RightLeg"), ("RightLeg", "RightFoot"),
    ("LeftArm", "RightArm"), ("LeftUpLeg", "RightUpLeg"), ("LeftUpLeg", "Neck"), ("RightUpLeg", "Neck"),
    ("LeftArm", "Neck"), ("RightArm", "Neck"), ("Neck", "Head"))


def _segment(bone: str) -> str:
    if bone.endswith("Shoulder") or bone == "Spine2":
        return "chest"
    if bone in ("Spine", "Spine1"):
        return "waist"
    return "head" if bone.startswith("Head") else bone


@dataclass
class _Surface:
    """What the solver reads of the template on the preview's vertices."""

    match: np.ndarray      # preview vertex -> template vertex
    segments: np.ndarray   # (V, S) weights of the rigid segments
    head: int              # the column of the head in it
    rings: Dict[str, np.ndarray]   # joint -> normalised vertex weights of its ring
    tris: np.ndarray
    rest: np.ndarray       # the start body in the T-pose, on the preview's vertices


def _surface(tpl: bt.BodyTemplate, preview: sb.ShapePreview, height_m: float, values: Mapping[str, float]) -> _Surface:
    from app.core import fit_kernels
    arrays = bt.load_arrays(tpl)
    names = [str(n).split(":")[-1] for n in arrays["bone_names"]]
    parents = [int(p) for p in arrays["parent_idx"]]
    w52 = np.asarray(arrays["W52"], dtype=np.float64)
    body = sb.shape_body(height_m, values, {}, tpl.id)
    _d, match = fit_kernels.kdtree(np.ascontiguousarray(body.vertices_posed)).query(_shape(preview, height_m, values, {})[0])
    match = np.asarray(match, dtype=np.int64)
    w = w52[match]
    labels = list(dict.fromkeys(_segment(n) for n in names))
    segments = np.stack([w[:, [i for i, n in enumerate(names) if _segment(n) == s]].sum(axis=1) for s in labels], axis=1)
    rings = {}
    for joint in {j for pair in _LENGTHS for j in pair}:
        i = names.index(joint)
        ring = w[:, i] * w[:, parents[i]]
        rings[joint] = ring / ring.sum()
    return _Surface(match, segments, labels.index("head"), rings, preview.tris.astype(np.int64), body.vertices_rest[match])


def _shape(preview: sb.ShapePreview, height_m: float, phenotypes: Mapping[str, float], details: Mapping[str, float]
           ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(the placed surface, the solved phenotype vector, the raw surface before the own shapes)"""
    ph, lc = preview.params(phenotypes, details, height_m)
    raw = preview.raw(ph, lc).astype(np.float64)
    return sb.placed(sb.own_shapes(raw, preview.masks, details, preview.plain), height_m), ph, raw


#: One unknown of the solve: a slider and its side. A native detail has two shapes, one for each sign, that are not each
#: other's mirror, so it is two unknowns (value = plus side - minus side); everything else has the one side 0.
_Column = Tuple[sb.Slider, int]


def _columns() -> List[_Column]:
    out: List[_Column] = []
    for s in sb.SLIDERS:
        if s.key in FIXED:
            continue
        native = s.kind == sb.DETAIL and s.key not in sb.OWN_SHAPES
        out += [(s, 1), (s, -1)] if native else [(s, 0)]
    return out


def _jacobian(preview: sb.ShapePreview, columns: List[_Column], details: Mapping[str, float], ph: np.ndarray,
              raw: np.ndarray, height_m: float) -> np.ndarray:
    """(3V, columns): how the surface moves with every column while the height stays the asked one."""
    own_base = sb.own_shapes(raw, preview.masks, details, preview.plain)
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
    out = np.zeros((raw.size, len(columns)))
    for j, (s, side) in enumerate(columns):
        if s.key in sb.OWN_SHAPES:
            value = details.get(s.key, 0.0)
            step = 0.05 if value + 0.05 <= s.max else -0.05
            moved = sb.own_shapes(raw, preview.masks, {**details, s.key: value + step}, preview.plain)
            out[:, j] = ((moved - own_base) / step).ravel()
            continue
        if s.kind == sb.PHENOTYPE:
            g = by_phenotype(preview.phenotypes.index(s.key))
        else:
            row = preview.details.index(s.key)
            g = np.asarray((preview.pos if side > 0 else preview.neg)[row].todense(), dtype=np.float64).ravel()
        gain = float(g[3 * top + 2] - g[3 * bottom + 2])
        # the height is held by the height value itself; at its end the whole body is scaled instead
        move = (g - (gain / grows) * taller if solvable else g - (gain / height_m) * raw.ravel()).reshape(-1, 3)
        for at, of, share in preview.plain:
            move[at] = share @ move[of]
        out[:, j] = move.ravel()
    return out


def _one_sided(v: np.ndarray, minus: np.ndarray) -> np.ndarray:
    """``v`` with the shared part of every plus / minus pair (the minus follows its plus) taken off both."""
    v = v.copy()
    at = np.flatnonzero(minus)
    shared = np.minimum(v[at], v[at - 1])
    v[at] -= shared
    v[at - 1] -= shared
    return v


def _under_hair(head: np.ndarray, x: np.ndarray, eyes: np.ndarray) -> np.ndarray:
    """The vertices of the head (``head`` = its weight) that hair covers on the start body ``x`` (z up, facing -y): above
    a plane from 5.5 cm over the eyes at the forehead, over the ears, down to the nape."""
    front = x[head > 0.5, 1].min()
    return (head > 0.5) & (x[:, 2] - x[eyes, 2].mean() > 0.055 - 0.65 * (x[:, 1] - front))


def _laid_on(target: np.ndarray, onto: np.ndarray, segments: np.ndarray, count: np.ndarray, everywhere: bool = False
             ) -> np.ndarray:
    """``target`` in the pose of ``onto``: the best rigid motion of every segment (each vertex counts ``count`` times),
    blended by its weights. ``everywhere``: the motion of the one segment given moves the vertices outside it too."""
    out = np.zeros_like(target)
    for w in segments.T:
        at = w > 0.02
        if not at.any():
            continue
        share = w[at] * count[at]
        share /= share.sum()
        a, b = target[at], onto[at]
        mid_a, mid_b = share @ a, share @ b
        u, _s, vt = np.linalg.svd((b - mid_b).T @ ((a - mid_a) * share[:, None]))
        turn = u @ np.diag([1.0, 1.0, np.sign(np.linalg.det(u @ vt))]) @ vt
        if everywhere:
            return (target - mid_a) @ turn.T + mid_b
        out[at] += w[at, None] * ((a - mid_a) @ turn.T + mid_b)
    return out / np.maximum(np.where(segments > 0.02, segments, 0.0).sum(axis=1), 1e-9)[:, None]


def _face(preview: sb.ShapePreview, height_m: float, phenotypes: Dict[str, float], details: Dict[str, float],
          target: np.ndarray, weight: np.ndarray, tris: np.ndarray) -> Tuple[Dict[str, float], Dict[str, float]]:
    """(phenotypes, details) with the face's own sliders solved again, everything else held. Beside a whole body the face
    has next to no say: a nose is less skin than the ridge weighs, so it would stay the average one. ``target``: the wanted
    surface in the preview's pose, ``weight`` per vertex (0 = not compared); every vertex of the face counts, not its area,
    because they are dense where the features are."""
    columns = [c for c in _columns() if c[0].group in FACE_GROUPS]
    at = np.flatnonzero(weight > 0.0)
    three = (3 * at[:, None] + np.arange(3)).ravel()
    start = np.array([0.0 if side else s.default for s, side in columns])
    lo = np.array([0.0 if side else s.min for s, side in columns])
    hi = np.array([-s.min if side < 0 else s.max for s, side in columns])
    minus = np.array([side < 0 for _s, side in columns])
    v = np.array([max(side * details.get(s.key, 0.0), 0.0) if side else phenotypes[s.key] for s, side in columns])
    phenotypes, details = dict(phenotypes), dict(details)
    for _ in range(FACE_STEPS):
        x, ph, raw = _shape(preview, height_m, phenotypes, details)
        normal, gap = _normals(x, tris)[at], target[at] - x[at]
        off = np.linalg.norm(gap - np.median(gap, axis=0), axis=1)
        w = weight[at] / np.sqrt(1.0 + (off / FACE_OFF) ** 2)
        moves = _jacobian(preview, columns, details, ph, raw, height_m)[three].reshape(len(at), 3, -1)
        rel = x[at] - x[at].mean(axis=0)
        rigid = np.stack([np.broadcast_to(a, rel.shape) for a in np.eye(3)] + [8.0 * np.cross(a, rel) for a in np.eye(3)], axis=2)
        rows = np.concatenate([moves, rigid], axis=2)
        rows = SLIDE * rows + (1.0 - SLIDE) * normal[:, :, None] * np.einsum("vi,vij->vj", normal, rows)[:, None, :]
        gap = SLIDE * gap + (1.0 - SLIDE) * normal * np.einsum("ij,ij->i", normal, gap)[:, None]
        root, n = FACE_RIDGE * np.sqrt(len(at)), len(columns)
        a = np.vstack([(rows * w[:, None, None]).reshape(3 * len(at), -1), np.hstack([np.eye(n) * root, np.zeros((n, 6))])])
        b = np.concatenate([(gap * w[:, None]).ravel(), -root * (v - start)])
        r = np.linalg.cholesky(a.T @ a).T   # as in solve_sliders: the small triangle instead of every row
        solved = lsq_linear(r, np.linalg.solve(r.T, a.T @ b), bounds=(np.concatenate([lo - v - 1e-9, np.full(6, -1.0)]),
                                                                      np.concatenate([hi - v + 1e-9, np.full(6, 1.0)])))
        new = _one_sided(np.clip(v + solved.x[:n], lo, hi), minus)
        done = np.abs(new - v).max() < 0.01
        v = new
        for (s, side), value in zip(columns, v):
            if side:
                details[s.key] = (details.get(s.key, 0.0) if side < 0 else 0.0) + side * float(value)
            else:
                phenotypes[s.key] = float(value)
        if done:
            break
    return phenotypes, details


def _areas(x: np.ndarray, tris: np.ndarray) -> np.ndarray:
    size = np.linalg.norm(np.cross(x[tris[:, 1]] - x[tris[:, 0]], x[tris[:, 2]] - x[tris[:, 0]]), axis=1) / 6.0
    return np.bincount(tris.ravel(), weights=np.repeat(size, 3), minlength=len(x))


def _share_below(values: np.ndarray, area: np.ndarray, share: float) -> float:
    """The value that ``share`` (0..1) of the area stays below."""
    order = np.argsort(values)
    return float(values[order][np.searchsorted(np.cumsum(area[order]), share * area.sum())])


def _normals(x: np.ndarray, tris: np.ndarray) -> np.ndarray:
    face = np.cross(x[tris[:, 1]] - x[tris[:, 0]], x[tris[:, 2]] - x[tris[:, 0]])
    n = np.stack([np.bincount(tris.ravel(), weights=np.repeat(face[:, k], 3), minlength=len(x)) for k in range(3)], axis=1)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def solve_sliders(target_rest: np.ndarray, height_m: float, gender: float, age: float,
                  template_id: str = sb.DEFAULT_TEMPLATE, *, hair: bool = False) -> Dict[str, Any]:
    """The sliders nearest to ``target_rest`` (a body on the template's vertices): ``phenotypes``, ``details`` and
    ``accuracy`` in millimetres (surface: median and 95 %, lengths: the largest joint distance error). ``hair``: the
    target wears hair as part of its mesh, so what lies under it says nothing about the skull and is left out."""
    t0 = time.perf_counter()
    tpl = sb._template(template_id)
    preview = sb.preview(template_id)
    columns = [c for c in _columns() if c[0].key not in FEATURES]
    given = {"gender": float(gender), "age": float(age), **{k: sb._BY_KEY[k].default for k in FEATURES}}
    # one entry per column; a two-sided slider is plus - minus, both from 0 up
    start = np.array([0.0 if side else s.default for s, side in columns])
    lo = np.array([0.0 if side else s.min for s, side in columns])
    hi = np.array([-s.min if side < 0 else s.max for s, side in columns])

    def named(v: np.ndarray) -> Tuple[Dict[str, float], Dict[str, float]]:
        phenotypes, details = dict(given), {}
        for (s, side), x in zip(columns, v):
            if s.kind == sb.PHENOTYPE:
                phenotypes[s.key] = float(x)
            else:
                details[s.key] = details.get(s.key, 0.0) + (float(x) if side >= 0 else -float(x))
        return phenotypes, details

    surface = _surface(tpl, preview, height_m, named(start)[0])
    target = np.asarray(target_rest, dtype=np.float64)[surface.match]
    # A picture's body often stands on its toes, the slider body on flat soles, and both are "height_m" tall: compared as
    # they are, the lift of the heels would have to go into the body (Kira: 3 cm of forehead). So the height from the
    # ankles up is made equal instead.
    def ankles(x: np.ndarray) -> float:
        return float(np.mean([surface.rings[f"{side}Foot"] @ x[:, 2] for side in ("Left", "Right")])) - float(x[:, 2].min())
    first = _shape(preview, height_m, *named(start))[0]
    bare = np.ones(len(target))
    if hair:
        # The hair stands on the crown, so the height is taken at the eyes, with the start body's distance to its crown.
        balls = preview.positions(*named(start), height_m)
        eyes = np.array([int(np.argmin(np.linalg.norm(balls[:-3] - ball, axis=1))) for ball in balls[-3:-1]])
        bare = np.where(_under_hair(surface.segments[:, surface.head], first, eyes), 0.0, 1.0)
        up_to = float(surface.rest[eyes, 2].mean() - surface.rest[:, 2].min()), float(target[eyes, 2].mean() - target[:, 2].min())
        target = target * ((up_to[0] - ankles(surface.rest)) / (up_to[1] - ankles(target)))
    else:
        target = target * ((height_m - ankles(surface.rest)) / (float(np.ptp(target[:, 2])) - ankles(target)))

    def joints(x: np.ndarray) -> Dict[str, np.ndarray]:
        return {k: ring @ x for k, ring in surface.rings.items()}

    def lengths(x: np.ndarray) -> np.ndarray:
        at = joints(x)
        return np.array([np.linalg.norm(at[a] - at[b]) for a, b in _LENGTHS])

    # The target stands in the T-pose, the preview holds its arms down, and the same body is not the same there: lengths
    # differ by up to 12 mm, a large chest by more. So what the T-pose does to the slider body itself is taken off: of the
    # start body first, then once more of the body found with it.
    def posed(rest: np.ndarray, x: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        return x - _laid_on(rest, x, surface.segments, bare), lengths(target) - (lengths(rest) - lengths(x))

    undo, wanted = posed(surface.rest, first)
    own = surface.rest, first   # a slider body in both poses, for the face below
    n_v, n_c = len(target), len(columns)
    root = np.sqrt(n_v)
    # Every piece of skin counts by its area: two thirds of the vertices sit in the face, the hands and the feet, and
    # counted one by one they leave the torso next to no say.
    area = _areas(target, surface.tris)
    area = area * bare
    extent = np.sqrt(area / area.mean()) * (1.0 + (CHEST - 1.0) * np.abs(preview.masks["breast"]))

    def seen(m: np.ndarray, normal: np.ndarray, weight: np.ndarray) -> np.ndarray:
        m = m.reshape(n_v, 3, -1)
        across = np.einsum("vi,vij->vj", normal, m)
        return ((SLIDE * m + (1.0 - SLIDE) * normal[:, :, None] * across[:, None, :])
                * weight[:, None, None]).reshape(3 * n_v, -1)

    def compared(v: np.ndarray) -> Dict[str, Any]:
        """The body of ``v`` beside the target: its surface, the gap to the target in its pose, and the cost."""
        phenotypes, details = named(v)
        x, ph, raw = _shape(preview, height_m, phenotypes, details)
        normal = _normals(x, surface.tris)
        weight = extent * np.where(x[:, 2] > 0.87 * height_m, HEAD, 1.0) * np.where(np.abs(x[:, 0]) > 0.3, 0.6, 1.0)
        rigid = []
        for w in surface.segments.T:
            if w.sum() < 1.0:
                continue
            centre = (w @ x) / w.sum()
            for axis in np.eye(3):
                rigid.append((w[:, None] * axis).ravel())
                rigid.append((8.0 * w[:, None] * np.cross(axis, x - centre)).ravel())
        rigid = seen(np.array(rigid).T, normal, weight)
        gap = seen(_laid_on(target, x, surface.segments, bare) + undo - x, normal, weight).ravel()
        # What a better pose would still take off is no difference of the shape: without this a good step looks worse
        # than none and the solve ends early.
        pose = np.linalg.solve(rigid.T @ rigid + np.eye(rigid.shape[1]) * (NUISANCE * root) ** 2, rigid.T @ gap)
        right = np.concatenate([gap - rigid @ pose, -RIDGE * root * (v - start), (wanted - lengths(x)) * LENGTHS * root])
        return {"v": v, "x": x, "ph": ph, "raw": raw, "details": details, "normal": normal, "weight": weight,
                "rigid": rigid, "right": right, "cost": float(right @ right)}

    here = compared(start)
    steps, corrected = 0, False
    while steps < STEPS:
        steps += 1
        x, values = here["x"], here["v"]
        jac = _jacobian(preview, columns, here["details"], here["ph"], here["raw"], height_m)
        minus = np.array([side < 0 for _s, side in columns])
        rigid = here["rigid"]
        at, moves = joints(x), jac.reshape(n_v, 3, -1)
        ring_moves = {k: np.einsum("v,vij->ij", ring, moves) for k, ring in surface.rings.items()}
        length_jac = np.empty((len(_LENGTHS), n_c))
        for k, (a, b) in enumerate(_LENGTHS):
            length_jac[k] = (at[a] - at[b]) / np.linalg.norm(at[a] - at[b]) @ (ring_moves[a] - ring_moves[b])
        n_r = rigid.shape[1]
        rows = np.vstack([np.hstack([seen(jac, here["normal"], here["weight"]), rigid]),
                          np.hstack([np.eye(n_c) * RIDGE * root, np.zeros((n_c, n_r))]),
                          np.hstack([length_jac * LENGTHS * root, np.zeros((len(_LENGTHS), n_r))]),
                          np.hstack([np.zeros((n_r, n_c)), np.eye(n_r) * NUISANCE * root])])
        right = np.concatenate([here["right"], np.zeros(n_r)])
        # the triangle of the normal equations: the bounded solver works on ~220 rows instead of 37,000
        r = np.linalg.cholesky(rows.T @ rows).T
        solved = lsq_linear(r, np.linalg.solve(r.T, rows.T @ right), bounds=(
            np.concatenate([lo - values - 1e-9, np.full(n_r, -1.0)]), np.concatenate([hi - values + 1e-9, np.full(n_r, 1.0)])))
        move = np.clip(solved.x[:n_c], -STEP_MAX, STEP_MAX)
        better = None
        for share in (1.0, 0.5, 0.25):   # a step that makes it worse is shortened, never kept
            tried = compared(_one_sided(np.clip(values + share * move, lo, hi), minus))
            if tried["cost"] < here["cost"]:
                better = tried
                break
        gain = 0.0 if better is None else 1.0 - better["cost"] / here["cost"]
        here = better or here
        if gain < DONE:
            if corrected:
                break
            corrected = True
            own = sb.shape_body(height_m, *named(here["v"]), tpl.id).vertices_rest[surface.match], here["x"]
            undo, wanted = posed(*own)
            here = compared(here["v"])
    named_phenotypes, named_details = named(here["v"])
    head = surface.segments[:, surface.head]   # laid by the skull alone: the neck's own pose would pull at the jaw
    skull = (head > 0.9)[:, None] * 1.0
    named_phenotypes, named_details = _face(preview, height_m, named_phenotypes, named_details,
                          _laid_on(target, here["x"], skull, bare, everywhere=True)
                          + own[1] - _laid_on(own[0], own[1], skull, bare, everywhere=True),
                          bare * (head > 0.5), surface.tris)
    phenotypes, details = sb.clean_values({k: round(v, 3) for k, v in named_phenotypes.items()},
                                          {k: round(v, 2) for k, v in named_details.items() if abs(v) >= 0.02})
    x, _ph, _raw = _shape(preview, height_m, phenotypes, details)
    gap = _laid_on(target, x, surface.segments, bare) + undo - x
    off = 1000.0 * np.abs(np.einsum("ij,ij->i", gap, _normals(x, surface.tris)))
    return {"phenotypes": phenotypes, "details": details, "steps": steps, "seconds": round(time.perf_counter() - t0, 1),
            "accuracy": {"surface_p50_mm": round(_share_below(off, area, 0.5), 1), "surface_p95_mm": round(_share_below(off, area, 0.95), 1),
                         "lengths_max_mm": round(1000.0 * float(np.abs(lengths(x) - wanted).max()), 1)}}
