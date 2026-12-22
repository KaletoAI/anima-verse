"""A body from sliders: slider values and a height -> a rest T-pose body on the frozen template, without a source mesh.

The shape space is the template's own (``shape_basis.npz``, CC0): phenotypes (0..1) and local shapes (-1..1). Two things
differ from the raw space on purpose:

* **Adults only.** The raw ``age`` runs from newborn (-0.333) to old (1.0); a slider body starts at ``ADULT_AGE``
  (young adult) and ``clean_values`` refuses less.
* **Weight and muscle act independently.** In the raw space an average-muscle body of maximal weight ends at a BMI of
  about 25 (man, 1.78 m) while one without muscle reaches 42. Towards either end of the weight slider the body is
  therefore mixed from the shape without and the shape with full muscle (``mixed``), which reaches both ends for every
  muscle value and leaves the middle of the weight slider untouched.

The height is not a slider: the raw ``height`` phenotype is solved so that the body has the wanted height with the
proportions that belong to it; the rest is scaled exactly.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import functools
import os
import time
from typing import Any, Callable, Dict, List, Mapping, Tuple

import numpy as np
import scipy.sparse as sp

from app.core import body_templates as bt
from app.core.template_fit import fit as fit_mod
from app.core.template_fit.api import FitResult, compute_environment
from app.core.template_fit.shape_init import (NumpyAnnyBasis, SelfIntersections, estimate_kabsch_pose,
                                              phenotype_weights_and_jac, relax_init_si)

DEFAULT_TEMPLATE = "hm08_anny_frozen"
#: The raw ``age`` anchor "young adult" (about 25 years); 1.0 is about 90 years.
ADULT_AGE = 0.667
ADULT_YEARS = 18
#: Heights the shape space reaches for an adult of either gender (cm); outside it the body is only scaled.
MIN_HEIGHT_CM, MAX_HEIGHT_CM = 130, 230
PHENOTYPE, DETAIL = "phenotype", "detail"


@dataclass(frozen=True)
class Slider:
    """One slider: ``key`` is the label of the shape space, ``low`` / ``high`` name its two ends ("" = none)."""

    key: str
    label: str
    group: str
    kind: str = DETAIL
    low: str = ""
    high: str = ""
    min: float = -1.0
    max: float = 1.0
    default: float = 0.0


def _main(key: str, label: str, low: str, high: str, group: str = "body", lo: float = 0.0, default: float = 0.5) -> Slider:
    return Slider(key, label, group, PHENOTYPE, low, high, lo, 1.0, default)


#: Group id -> its heading, in the order the tab shows them ("body" is always open).
GROUPS: Tuple[Tuple[str, str], ...] = (("body", "Body"), ("torso", "Upper body"), ("arms", "Arms"), ("legs", "Legs"),
                                       ("head", "Head"), ("face", "Face"))

SLIDERS: Tuple[Slider, ...] = (
    _main("gender", "Gender", "Male", "Female"),
    _main("age", "Age", "Young adult", "Old", lo=ADULT_AGE, default=0.72),
    _main("weight", "Weight", "Slim", "Heavy"),
    _main("muscle", "Muscles", "None", "Strong"),
    _main("proportions", "Proportions", "Compact", "Idealised"),
    _main("cupsize", "Chest size", "Small", "Large", group="torso"),
    _main("firmness", "Chest firmness", "Soft", "Firm", group="torso"),
    Slider("measure-shoulder-dist-incr", "Shoulder width", "torso", low="Narrow", high="Wide"),
    Slider("torso-vshape-incr", "V shape", "torso"),
    Slider("torso-scale-horiz-incr", "Torso width", "torso", low="Narrow", high="Wide"),
    Slider("torso-scale-depth-incr", "Torso depth", "torso", low="Shallow", high="Deep"),
    Slider("measure-napetowaist-dist-incr", "Torso length", "torso", low="Short", high="Long"),
    Slider("measure-waist-circ-incr", "Waist", "torso", low="Narrow", high="Wide"),
    Slider("stomach-tone-incr", "Belly", "torso", low="Soft", high="Toned"),
    Slider("hip-scale-horiz-incr", "Hip width", "torso", low="Narrow", high="Wide"),
    Slider("buttocks-volume-incr", "Buttocks", "torso", low="Shallow", high="Full"),
    Slider("measure-neck-circ-incr", "Neck thickness", "torso", low="Slim", high="Thick"),
    Slider("measure-neck-height-incr", "Neck length", "torso", low="Short", high="Long"),
    Slider("measure-upperarm-circ-incr", "Upper arm thickness", "arms", low="Slim", high="Thick"),
    Slider("lowerarm-fat-incr", "Forearm thickness", "arms", low="Slim", high="Thick"),
    Slider("measure-upperarm-length-incr", "Upper arm length", "arms", low="Short", high="Long"),
    Slider("measure-lowerarm-length-incr", "Forearm length", "arms", low="Short", high="Long"),
    Slider("hand-scale-incr", "Hand size", "arms", low="Small", high="Large"),
    Slider("measure-thigh-circ-incr", "Thigh thickness", "legs", low="Slim", high="Thick"),
    Slider("measure-calf-circ-incr", "Calf thickness", "legs", low="Slim", high="Thick"),
    Slider("measure-upperleg-height-incr", "Thigh length", "legs", low="Short", high="Long"),
    Slider("measure-lowerleg-height-incr", "Lower leg length", "legs", low="Short", high="Long"),
    Slider("foot-scale-incr", "Foot size", "legs", low="Small", high="Large"),
    Slider("head-scale-horiz-incr", "Head width", "head", low="Narrow", high="Wide"),
    Slider("head-scale-vert-incr", "Head height", "head", low="Low", high="High"),
    Slider("head-scale-depth-incr", "Head depth", "head", low="Shallow", high="Deep"),
    Slider("ear-scale-incr", "Ear size", "head", low="Small", high="Large"),
    Slider("ear-wing-incr", "Ear angle", "head", low="Shallow", high="Standing out"),
    Slider("head-fat-incr", "Face fullness", "face", low="Lean", high="Full"),
    Slider("forehead-scale-vert-incr", "Forehead height", "face", low="Low", high="High"),
    Slider("eye-scale-incr", "Eye size", "face", low="Small", high="Large"),
    Slider("eye-trans-out", "Eye distance", "face", low="Close-set", high="Wide-set"),
    Slider("cheek-bones-incr", "Cheekbones", "face", low="Shallow", high="Prominent"),
    Slider("nose-scale-vert-incr", "Nose length", "face", low="Short", high="Long"),
    Slider("nose-scale-horiz-incr", "Nose width", "face", low="Narrow", high="Wide"),
    Slider("nose-hump-incr", "Nose bridge", "face", low="Hollow", high="Humped"),
    Slider("mouth-scale-horiz-incr", "Mouth width", "face", low="Narrow", high="Wide"),
    Slider("mouth-upperlip-volume-incr", "Upper lip", "face", low="Slim", high="Full"),
    Slider("mouth-lowerlip-volume-incr", "Lower lip", "face", low="Slim", high="Full"),
    Slider("chin-width-incr", "Chin width", "face", low="Narrow", high="Wide"),
    Slider("chin-prominent-incr", "Chin", "face", low="Receding", high="Prominent"),
    Slider("african", "African features", "face", PHENOTYPE, min=0.0, default=0.5),
    Slider("asian", "Asian features", "face", PHENOTYPE, min=0.0, default=0.5),
    Slider("caucasian", "European features", "face", PHENOTYPE, min=0.0, default=0.5),
)
_BY_KEY: Dict[str, Slider] = {s.key: s for s in SLIDERS}

#: Starting points of the build; gender, age and the details stay as they are.
PRESETS: Tuple[Dict[str, Any], ...] = (
    {"id": "average", "label": "Average", "phenotypes": {"weight": 0.5, "muscle": 0.5, "proportions": 0.5}},
    {"id": "slim", "label": "Slim", "phenotypes": {"weight": 0.25, "muscle": 0.4, "proportions": 0.55}},
    {"id": "athletic", "label": "Athletic", "phenotypes": {"weight": 0.5, "muscle": 0.85, "proportions": 0.75}},
    {"id": "sturdy", "label": "Sturdy", "phenotypes": {"weight": 0.75, "muscle": 0.6, "proportions": 0.4}},
    {"id": "heavy", "label": "Heavy", "phenotypes": {"weight": 0.95, "muscle": 0.35, "proportions": 0.35}},
)


class ShapeValueError(ValueError):
    """A slider value that is not allowed (unknown key, not a number, out of range)."""


def catalog() -> Dict[str, Any]:
    """The sliders, their groups and the presets as the tab shows them."""
    return {"groups": [{"id": i, "label": text} for i, text in GROUPS], "sliders": [asdict(s) for s in SLIDERS],
            "presets": [dict(p) for p in PRESETS]}


def age_value(years: float) -> float:
    """The ``age`` slider value of an adult of ``years``: 25 and younger 0.667, 90 and older 1.0, linear between."""
    return round(ADULT_AGE + min(max((float(years) - 25.0) / 65.0, 0.0), 1.0) * (1.0 - ADULT_AGE), 3)


def clean_values(phenotypes: Any, details: Any) -> Tuple[Dict[str, float], Dict[str, float]]:
    """``(phenotypes, details)`` complete and rounded: every phenotype slider (its default where none is given), only
    the details that differ from 0. ``ShapeValueError`` for an unknown key, a non-number or a value out of range —
    never clamped, so an age below ``ADULT_AGE`` is refused."""
    out: Dict[str, Dict[str, float]] = {PHENOTYPE: {s.key: s.default for s in SLIDERS if s.kind == PHENOTYPE}, DETAIL: {}}
    for kind, given in ((PHENOTYPE, phenotypes), (DETAIL, details)):
        if given is not None and not isinstance(given, Mapping):
            raise ShapeValueError(f"{kind} values must be an object")
        for key, raw in (given or {}).items():
            slider = _BY_KEY.get(str(key))
            if slider is None or slider.kind != kind:
                raise ShapeValueError(f"Unknown slider: {key}")
            if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not np.isfinite(raw):
                raise ShapeValueError(f"{slider.label}: not a number")
            value = round(float(raw), 3)
            if not slider.min <= value <= slider.max:
                raise ShapeValueError(f"{slider.label}: {value} is outside {slider.min} to {slider.max}")
            if kind == PHENOTYPE or value:
                out[kind][slider.key] = value
    return out[PHENOTYPE], out[DETAIL]


def mixed(ph: np.ndarray, i_weight: int, i_muscle: int, evaluate: Callable[[np.ndarray], Tuple[np.ndarray, ...]]
          ) -> Tuple[np.ndarray, ...]:
    """``evaluate(ph)`` with weight and muscle uncoupled (module docstring): at distance ``h`` (0..1) of the weight from
    its middle, ``(1 - h) * shape(muscle) + h * ((1 - muscle) * shape(0) + muscle * shape(1))``."""
    h = 2.0 * abs(float(ph[i_weight]) - 0.5)
    here = evaluate(ph)
    if h < 1e-9:
        return here
    m = float(ph[i_muscle])
    lean, strong = ph.copy(), ph.copy()
    lean[i_muscle], strong[i_muscle] = 0.0, 1.0
    return tuple((1.0 - h) * a + h * ((1.0 - m) * b + m * c) for a, b, c in zip(here, evaluate(lean), evaluate(strong)))


class _SliderBasis(NumpyAnnyBasis):
    """The template's shape space with ``mixed`` weight and muscle."""

    def eval_rest_cage_and_bones(self, ph: np.ndarray, lc_g: np.ndarray):  # noqa: D102 — see the base class
        labels = self.phenotype_labels
        return mixed(ph, labels.index("weight"), labels.index("muscle"),
                     lambda p: NumpyAnnyBasis.eval_rest_cage_and_bones(self, p, lc_g))


class ShapePreview:
    """The body surface of the shape space alone (12,440 vertices, float32): small enough to stay in the server and
    fast enough to follow a slider. The body stands in the shape space's own rest pose, arms held off the sides."""

    def __init__(self, tpl: bt.BodyTemplate) -> None:
        with np.load(tpl.dir / "shape_basis.npz", allow_pickle=False) as z:
            self.phenotypes = [str(x) for x in z["phenotype_labels"]]
            self.details = [str(x) for x in z["local_group_labels"]]
            self.small = {k: z[k] for k in ("variation_keys", "interp_anchors_offsets", "interp_anchors_flat",
                                            "interp_var_cols", "interp_param_idx", "race_param_idx", "race_var_cols",
                                            "pheno_mask", "pheno_projection")}
            verts = np.asarray(z["body_v_idx"], dtype=np.int64)
            cols = (3 * verts[:, None] + np.arange(3)[None, :]).ravel()
            self.base = np.asarray(z["V_cage_base"], dtype=np.float32)[verts].ravel()
            deltas = z["pheno_deltas"]
            self.deltas = np.ascontiguousarray(deltas.reshape(len(deltas), -1)[:, cols], dtype=np.float32)
            self.deltas_z = np.ascontiguousarray(self.deltas[:, 2::3])
            shape = tuple(z["local_shape"])
            self.pos, self.neg = (sp.csr_matrix((z[f"local_{s}_data"].astype(np.float32), z[f"local_{s}_indices"],
                                                 z[f"local_{s}_indptr"]), shape=shape)[:, cols].tocsr()
                                  for s in ("pos", "neg"))
            self.tris = np.ascontiguousarray(z["body_tris_local"], dtype=np.uint16)

    def _local(self, lc: np.ndarray) -> np.ndarray:
        return (np.maximum(lc, 0.0).astype(np.float32) @ self.pos) + (np.maximum(-lc, 0.0).astype(np.float32) @ self.neg)

    def _weights(self, ph: np.ndarray) -> np.ndarray:
        """The phenotype weights, mixed: the surface is linear in them, so mixing them mixes the shapes."""
        labels = self.phenotypes
        weights, = mixed(ph, labels.index("weight"), labels.index("muscle"),
                         lambda p: (phenotype_weights_and_jac(p, self.small)[0],))
        return weights.astype(np.float32)

    def raw(self, ph: np.ndarray, lc: np.ndarray) -> np.ndarray:
        """The surface (V, 3) in the space's own size, z up."""
        return (self.base + self._weights(ph) @ self.deltas + self._local(lc)).reshape(-1, 3)

    def params(self, phenotypes: Mapping[str, float], details: Mapping[str, float], height_m: float
               ) -> Tuple[np.ndarray, np.ndarray]:
        """The parameter vectors, the ``height`` phenotype solved by bisection (the body grows with it)."""
        ph = np.array([float(phenotypes.get(k, 0.5)) for k in self.phenotypes])
        lc = np.array([float(details.get(k, 0.0)) for k in self.details])
        i, lo, hi = self.phenotypes.index("height"), 0.0, 1.0
        fixed_z = self.base[2::3] + self._local(lc)[2::3]
        for _ in range(14):
            ph[i] = 0.5 * (lo + hi)
            if float(np.ptp(fixed_z + self._weights(ph) @ self.deltas_z)) < height_m:
                lo = ph[i]
            else:
                hi = ph[i]
        return ph, lc

    def positions(self, phenotypes: Mapping[str, float], details: Mapping[str, float], height_m: float) -> np.ndarray:
        """The preview's vertices (V, 3) float32 in metres, y up, facing +z, soles on y = 0."""
        ph, lc = self.params(phenotypes, details, height_m)
        return np.ascontiguousarray(placed(self.raw(ph, lc), height_m)[:, [0, 2, 1]] * [1.0, 1.0, -1.0], dtype=np.float32)


def placed(x: np.ndarray, height_m: float) -> np.ndarray:
    """``x`` (z up) scaled to exactly ``height_m``, centred, soles on z = 0."""
    x = np.asarray(x, dtype=np.float64) * (height_m / float(np.ptp(x[:, 2])))
    lo, hi = x.min(axis=0), x.max(axis=0)
    return x - np.array([0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1]), lo[2]])


@functools.lru_cache(maxsize=1)
def _preview(template_id: str, version: str) -> ShapePreview:
    return ShapePreview(_template(template_id))


def preview(template_id: str = DEFAULT_TEMPLATE) -> ShapePreview:
    """The preview evaluator of a template, kept while its version stays the same."""
    return _preview(template_id, _template(template_id).version)


def _template(template_id: str) -> bt.BodyTemplate:
    tpl = bt.get_template(template_id)
    if tpl is None:
        raise ValueError(f"Unknown body template: {template_id!r}")
    if not (isinstance(tpl.capabilities, dict) and tpl.capabilities.get("shape_basis") is True):
        raise ValueError(f"Body template {template_id!r} has no shape space")
    return tpl


def shape_body(height_m: float, phenotypes: Mapping[str, float], details: Mapping[str, float],
               template_id: str = DEFAULT_TEMPLATE) -> FitResult:
    """The slider body of exactly ``height_m`` in the Mixamo T-pose — the fit's own steps B and C on the pure shape."""
    t0 = time.perf_counter()
    phenotypes, details = clean_values(phenotypes, details)
    tpl = _template(template_id)
    if not bt.verify_topology(tpl):
        raise ValueError(f"Topology verification failed for body template {template_id!r}")
    ph, lc = ShapePreview(tpl).params(phenotypes, details, height_m)
    basis = _SliderBasis(bt.load_companion_arrays(tpl, "shape_basis.npz"), bt.load_companion_arrays(tpl, "subdiv.npz"))
    frame = fit_mod.template_frame(tpl, height_m)
    x_shape = placed(basis.eval_posed_subdivided(ph, lc, np.zeros((basis.n_bones, 3)))["X_subdiv"], height_m)
    x_posed, _passes = relax_init_si(np.ascontiguousarray(x_shape), frame.f_tris, max_passes=60)
    x_posed = np.ascontiguousarray(x_posed, dtype=np.float64)
    r_pose, root_shift, _meta = estimate_kabsch_pose(frame.v_s, frame.j_s_head, frame.parent_idx, frame.w52,
                                                     frame.bone_names, x_posed)
    n_v = len(x_posed)
    e_u, e_v, _w, _l, _ltl, a_unw, deg_unw = fit_mod.build_area_balanced_cotangent_graph(x_posed, frame.f_tris, np.ones(n_v))
    rest = fit_mod.unpose_to_rest(frame, x_posed, r_pose, np.ones(n_v, dtype=bool), e_u, e_v, a_unw, deg_unw)
    # Turning the legs upright changes the height by a few millimetres; the soles stand on z = 0, so scale about it.
    exact = height_m / float(np.ptp(rest["x_rest"][:, 2]))
    x_rest, j_rest, j_tail = (np.ascontiguousarray(rest[k] * exact) for k in ("x_rest", "j_rest", "j_rest_tail"))
    metrics = {
        "template_id": tpl.id, "topology_id": tpl.topology_id,
        "self_intersections": {"si_tris_posed": _crossings(frame.f_tris, x_posed),
                               "si_tris_rest": _crossings(frame.f_tris, x_rest)},
        "volumes_liters": {"fit_posed_l": _litres(x_posed, frame.f_tris), "fit_rest_l": _litres(x_rest, frame.f_tris)},
        "finger_axis_dev_deg": fit_mod.compute_finger_axis_deviations(j_rest, frame.parent_idx, frame.r0_world,
                                                                      frame.bone_names),
        "height_scale": round(exact, 6),
        "timing_s": {"shape_body_s": round(time.perf_counter() - t0, 3)},
    }
    return FitResult(
        template_id=tpl.id, topology_id=tpl.topology_id, height_m=float(height_m), vertices_rest=x_rest, joints=j_rest,
        metrics=metrics, vertices_posed=x_posed, vertices_init=x_posed, joints_rest_tail=j_tail,
        joints_posed=rest["j_posed"], bone_names=tuple(frame.bone_names), R_pose=r_pose, R_unpose=rest["r_unpose"],
        root_shift=root_shift, rest_shift=rest["rest_shift"], scale_height=float(frame.s_h),
    )


def _crossings(tris: np.ndarray, x: np.ndarray) -> int:
    return int(SelfIntersections(tris).find(np.ascontiguousarray(x)).sum())


def _litres(x: np.ndarray, tris: np.ndarray) -> float:
    a, b, c = (x[tris[:, k]] for k in range(3))
    return round(abs(float(np.einsum("ij,ij->", a, np.cross(b, c)))) / 6.0 * 1000.0, 3)


def _job(height_m: float, phenotypes: Dict[str, float], details: Dict[str, float], template_id: str,
         instance_templates: str) -> FitResult:
    from app.core import refit_pool
    if refit_pool._IN_WORKER and instance_templates:
        os.environ["BODY_TEMPLATES_DIR"] = instance_templates
    result = shape_body(height_m, phenotypes, details, template_id)
    result.metrics["compute"] = compute_environment()
    return result


def shape_body_pooled(height_m: float, phenotypes: Mapping[str, float], details: Mapping[str, float],
                      template_id: str = DEFAULT_TEMPLATE) -> FitResult:
    """``shape_body`` in a refit-pool worker (``api.fit_body_pooled``: never on the server's threads, same bits)."""
    from app.core import refit_pool
    from app.core.paths import get_body_templates_dirs
    dirs: List[Any] = get_body_templates_dirs()
    return refit_pool.run(_job, float(height_m), dict(phenotypes), dict(details), template_id,
                          str(dirs[1]) if len(dirs) > 1 else "")
