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
from app.core.template_fit.shape_init import (NumpyAnnyBasis, SelfIntersections, close_cage_from_basis, estimate_kabsch_pose,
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
    """One slider: ``key`` is the label of the shape space (or of ``own_shapes``), ``low`` / ``high`` name its two ends
    ("" = none), ``section`` the heading it stands under inside its group ("" = none)."""

    key: str
    label: str
    group: str
    kind: str = DETAIL
    low: str = ""
    high: str = ""
    min: float = -1.0
    max: float = 1.0
    default: float = 0.0
    section: str = ""
    #: The values at equal steps along the slider's way, where the shape does not grow evenly with the value (() = it does).
    scale: Tuple[float, ...] = ()


def _main(key: str, label: str, low: str, high: str, group: str = "body", lo: float = 0.0, default: float = 0.5,
          section: str = "", scale: Tuple[float, ...] = ()) -> Slider:
    return Slider(key, label, group, PHENOTYPE, low, high, lo, scale[-1] if scale else 1.0, default, section, scale)


def _part(group: str, section: str, *rows: Tuple[str, str, str, str]) -> Tuple[Slider, ...]:
    """The detail sliders ``(key, label, low, high)`` of one section; an own shape that only adds starts at 0."""
    return tuple(Slider(key, label, group, DETAIL, low, high, *RANGES.get(key, (-1.0, 1.0)), section=section)
                 for key, label, low, high in rows)


#: Chest size: the skin moves out about half as fast below 0.5 as above, so the slider spends less than a fifth of its way
#: on the lower half, and goes on to 1.5 (``beyond``), half as far again as the space itself. Even is the way the skin moves
#: out; the volume grows faster than that.
CHEST_SCALE = (0.0, 0.583, 0.812, 1.041, 1.27, 1.5)

#: Shapes the template's space lacks, computed on the shaped body (``own_shapes``).
BREAST_TILT, BREAST_ROUND = "own-breast-tilt", "own-breast-round"
BUTTOCKS_UP, BUTTOCKS_GAP, BUTTOCKS_ROUND = "own-buttocks-up", "own-buttocks-gap", "own-buttocks-round"
OWN_SHAPES: Tuple[str, ...] = (BREAST_TILT, BREAST_ROUND, BUTTOCKS_UP, BUTTOCKS_GAP, BUTTOCKS_ROUND)
#: Sliders with another reach than -1 to 1: a shape that only adds starts at 0, the chest spacing folds the skin beyond
#: these values.
RANGES: Dict[str, Tuple[float, float]] = {BREAST_ROUND: (0.0, 1.0), BUTTOCKS_ROUND: (0.0, 1.0), "breast-dist-incr": (-0.35, 0.5)}

#: Group id -> its heading, in the order the tab shows them; inside a group the sliders run from top to bottom.
GROUPS: Tuple[Tuple[str, str], ...] = (("body", "Body"), ("torso", "Torso"), ("chest", "Chest"), ("hips", "Hips and buttocks"),
                                       ("arms", "Arms"), ("legs", "Legs"), ("head", "Head"), ("eyes", "Eyes and brows"), ("nose", "Nose and cheeks"),
                                       ("mouth", "Mouth and chin"))

SLIDERS: Tuple[Slider, ...] = (
    _main("gender", "Gender", "Male", "Female"),
    _main("age", "Age", "Young adult", "Old", lo=ADULT_AGE, default=0.72),
    _main("weight", "Weight", "Slim", "Heavy"),
    _main("muscle", "Muscles", "None", "Strong"),
    _main("proportions", "Proportions", "Compact", "Idealised"),
    *_part("torso", "Neck and shoulders",
           ("measure-neck-height-incr", "Neck length", "Short", "Long"),
           ("measure-neck-circ-incr", "Neck thickness", "Slim", "Thick"),
           ("measure-shoulder-dist-incr", "Shoulder width", "Narrow", "Wide"),
           ("torso-vshape-incr", "V shape", "", "")),
    *_part("torso", "Ribcage and waist",
           ("torso-scale-horiz-incr", "Torso width", "Narrow", "Wide"),
           ("torso-scale-depth-incr", "Torso depth", "Shallow", "Deep"),
           ("measure-napetowaist-dist-incr", "Torso length", "Short", "Long"),
           ("measure-waist-circ-incr", "Waist", "Narrow", "Wide"),
           ("hip-waist-up", "Waist height", "Low", "High"),
           ("stomach-tone-incr", "Belly", "Soft", "Toned")),
    _main("cupsize", "Chest size", "Small", "Large", group="chest", section="Size and firmness", scale=CHEST_SCALE),
    _main("firmness", "Chest firmness", "Soft", "Firm", group="chest", section="Size and firmness"),
    *_part("chest", "Size and firmness",
           ("measure-bust-circ-incr", "Chest circumference", "Narrow", "Wide"),
           ("torso-muscle-pectoral-incr", "Chest muscles", "Shallow", "Strong")),
    *_part("chest", "Position and shape",
           ("breast-trans-up", "Chest height", "Low", "High"),
           ("breast-dist-incr", "Chest spacing", "Close together", "Far apart"),
           ("breast-volume-vert-up", "Fullness", "Fuller below", "Fuller above"),
           ("breast-point-incr", "Chest contour", "Rounded", "Pointed"),
           (BREAST_TILT, "Tip direction", "Downwards", "Upwards"),
           (BREAST_ROUND, "Implant look", "Natural", "Round and full")),
    *_part("hips", "Hips",
           ("hip-scale-horiz-incr", "Hip width", "Narrow", "Wide"),
           ("hip-scale-depth-incr", "Hip depth", "Shallow", "Deep"),
           ("measure-hips-circ-incr", "Hip circumference", "Narrow", "Wide")),
    *_part("hips", "Buttocks",
           ("buttocks-volume-incr", "Buttocks size", "Shallow", "Full"),
           (BUTTOCKS_UP, "Buttocks height", "Low", "High"),
           (BUTTOCKS_GAP, "Buttocks spacing", "Close together", "Far apart"),
           (BUTTOCKS_ROUND, "Buttocks roundness", "Natural", "Round and full")),
    *_part("arms", "",
           ("measure-upperarm-length-incr", "Upper arm length", "Short", "Long"),
           ("measure-upperarm-circ-incr", "Upper arm thickness", "Slim", "Thick"),
           ("measure-lowerarm-length-incr", "Forearm length", "Short", "Long"),
           ("lowerarm-fat-incr", "Forearm thickness", "Slim", "Thick"),
           ("measure-wrist-circ-incr", "Wrist thickness", "Slim", "Thick"),
           ("hand-scale-incr", "Hand size", "Small", "Large"),
           ("hand-fingers-length-incr", "Finger length", "Short", "Long")),
    *_part("legs", "",
           ("measure-upperleg-height-incr", "Thigh length", "Short", "Long"),
           ("measure-thigh-circ-incr", "Thigh thickness", "Slim", "Thick"),
           ("measure-knee-circ-incr", "Knee thickness", "Slim", "Thick"),
           ("measure-lowerleg-height-incr", "Lower leg length", "Short", "Long"),
           ("measure-calf-circ-incr", "Calf thickness", "Slim", "Thick"),
           ("measure-ankle-circ-incr", "Ankle thickness", "Slim", "Thick"),
           ("foot-scale-incr", "Foot size", "Small", "Large")),
    *_part("head", "Head shape",
           ("head-scale-vert-incr", "Head height", "Low", "High"),
           ("head-scale-horiz-incr", "Head width", "Narrow", "Wide"),
           ("head-scale-depth-incr", "Head depth", "Shallow", "Deep"),
           ("head-fat-incr", "Face fullness", "Lean", "Full")),
    *_part("head", "Ears",
           ("ear-scale-incr", "Ear size", "Small", "Large"),
           ("ear-trans-up", "Ear height", "Low", "High"),
           ("ear-wing-incr", "Ear angle", "Shallow", "Standing out"),
           ("ear-lobe-incr", "Earlobes", "Small", "Large")),
    Slider("african", "African features", "head", PHENOTYPE, min=0.0, default=0.5, section="Features"),
    Slider("asian", "Asian features", "head", PHENOTYPE, min=0.0, default=0.5, section="Features"),
    Slider("caucasian", "European features", "head", PHENOTYPE, min=0.0, default=0.5, section="Features"),
    *_part("eyes", "Forehead and eyebrows",
           ("forehead-scale-vert-incr", "Forehead height", "Low", "High"),
           ("forehead-trans-forward", "Forehead", "Receding", "Prominent"),
           ("eyebrows-trans-up", "Eyebrow height", "Low", "High"),
           ("eyebrows-angle-up", "Eyebrow slant", "Outside down", "Outside up"),
           ("eyebrows-trans-forward", "Brow ridge", "Shallow", "Prominent")),
    *_part("eyes", "Eyes",
           ("eye-scale-incr", "Eye size", "Small", "Large"),
           ("eye-trans-out", "Eye distance", "Close-set", "Wide-set"),
           ("eye-trans-up", "Eye height", "Low", "High"),
           ("eye-push1-out", "Eye width", "Narrow", "Wide"),
           ("eye-height2-incr", "Eye opening", "Narrow", "Wide"),
           ("eye-height1-incr", "Opening inside", "Narrow", "Wide"),
           ("eye-height3-incr", "Opening outside", "Narrow", "Wide"),
           ("eye-corner1-up", "Outer corner", "Low", "High"),
           ("eye-corner2-up", "Inner corner", "Low", "High"),
           ("eye-eyefold-up", "Eyelid crease", "Low", "High"),
           ("eye-epicanthus-out", "Inner eye fold", "Slight", "Marked"),
           ("eye-bag-incr", "Bags under the eyes", "Slight", "Marked")),
    *_part("nose", "Nose",
           ("nose-scale-vert-incr", "Nose length", "Short", "Long"),
           ("nose-scale-horiz-incr", "Nose width", "Narrow", "Wide"),
           ("nose-scale-depth-incr", "Nose depth", "Shallow", "Prominent"),
           ("nose-hump-incr", "Nose bridge", "Hollow", "Humped"),
           ("nose-width2-incr", "Bridge width", "Narrow", "Wide"),
           ("nose-point-up", "Nose tip", "Downwards", "Upwards"),
           ("nose-point-width-incr", "Tip width", "Narrow", "Wide"),
           ("nose-flaring-incr", "Nostrils", "Narrow", "Wide")),
    *_part("nose", "Cheeks",
           ("cheek-bones-incr", "Cheekbones", "Shallow", "Prominent"),
           ("cheek-volume-incr", "Cheek fullness", "Hollow", "Full")),
    *_part("mouth", "Mouth",
           ("mouth-trans-up", "Mouth height", "Low", "High"),
           ("mouth-scale-horiz-incr", "Mouth width", "Narrow", "Wide"),
           ("mouth-upperlip-volume-incr", "Upper lip", "Slim", "Full"),
           ("mouth-lowerlip-volume-incr", "Lower lip", "Slim", "Full"),
           ("mouth-cupidsbow-incr", "Cupid's bow", "Slight", "Marked"),
           ("mouth-angles-up", "Corners of the mouth", "Downwards", "Upwards")),
    *_part("mouth", "Chin and jaw",
           ("chin-height-incr", "Chin height", "Low", "High"),
           ("chin-width-incr", "Chin width", "Narrow", "Wide"),
           ("chin-prominent-incr", "Chin", "Receding", "Prominent"),
           ("chin-cleft-incr", "Chin cleft", "Slight", "Marked"),
           ("chin-bones-incr", "Jaw", "Soft", "Angular")),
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


def clean_values(phenotypes: Any, details: Any, *, saved: bool = False) -> Tuple[Dict[str, float], Dict[str, float]]:
    """``(phenotypes, details)`` complete and rounded: every phenotype slider (its default where none is given), only
    the details that differ from 0. ``ShapeValueError`` for an unknown key, a non-number or a value out of range —
    never clamped, so an age below ``ADULT_AGE`` is refused. ``saved``: values read back from a store; a detail beyond its
    slider's present range counts as the nearest end, so a narrower range never costs a character its body."""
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
            if saved and kind == DETAIL:
                value = min(max(value, slider.min), slider.max)
            if not slider.min <= value <= slider.max:
                raise ShapeValueError(f"{slider.label}: {value} is outside {slider.min} to {slider.max}")
            if kind == PHENOTYPE or value:
                out[kind][slider.key] = value
    return out[PHENOTYPE], out[DETAIL]


def beyond(ph: np.ndarray, i_size: int, evaluate: Callable[[np.ndarray], Tuple[np.ndarray, ...]]) -> Tuple[np.ndarray, ...]:
    """``evaluate(ph)`` with a chest size above 1, where the space ends: its last stretch (0.5 to 1) goes on straight."""
    size = float(ph[i_size])
    if size <= 1.0:
        return evaluate(ph)
    end, middle = ph.copy(), ph.copy()
    end[i_size], middle[i_size] = 1.0, 0.5
    return tuple(a + 2.0 * (size - 1.0) * (a - b) for a, b in zip(evaluate(end), evaluate(middle)))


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


def own_masks(arrays: Mapping[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """Where the own shapes act, per cage vertex 0..1 (the left half positive, the right half negative): the reach of the
    space's own chest-spacing and buttocks-size shapes, so both follow the topology without a list of vertices."""
    labels = [str(x) for x in arrays["local_group_labels"]]
    base = np.asarray(arrays["V_cage_base"], dtype=np.float64).reshape(-1, 3)

    def reach(label: str) -> np.ndarray:
        g, total = labels.index(label), np.zeros(len(base))
        for part in ("pos", "neg"):
            indptr, cols = arrays[f"local_{part}_indptr"], arrays[f"local_{part}_indices"]
            span = slice(int(indptr[g]), int(indptr[g + 1]))
            row = np.zeros(3 * len(base))
            row[cols[span]] = arrays[f"local_{part}_data"][span]
            total += np.linalg.norm(row.reshape(-1, 3), axis=1)
        return total / total.max()

    side = np.where(base[:, 0] >= 0.0, 1.0, -1.0)
    # the skin each vertex stands for; the cage's inner helpers have no body triangle and stay out of every average
    tris = np.asarray(arrays["body_v_idx"])[np.asarray(arrays["body_tris_local"], dtype=np.int64)]
    size = np.linalg.norm(np.cross(base[tris[:, 1]] - base[tris[:, 0]], base[tris[:, 2]] - base[tris[:, 0]]), axis=1)
    area = np.bincount(tris.ravel(), weights=np.repeat(size, 3), minlength=len(base))
    return {"breast": side * reach("breast-dist-incr") * (area > 0), "buttocks": side * reach("buttocks-volume-incr") * (area > 0),
            "area": area}


#: The radius around the tip of the chest that is drawn smooth, on the base shape (metres).
PLAIN_M = 0.020
#: A linear smoothing of the surface: vertices ``at`` become ``share @ v[of]``.
Plain = Tuple[np.ndarray, np.ndarray, np.ndarray]


def plain_chest(arrays: Mapping[str, np.ndarray], breast: np.ndarray) -> Plain:
    """The chest of every slider body is plain, like its skin: the small detail at each tip is replaced by the smoothest
    surface through the skin around it (cage numbers; ``breast`` = the mask of ``own_masks``). The detail is where the
    base shape stands out against the skin 10 to 18 mm around."""
    base = np.asarray(arrays["V_cage_base"], dtype=np.float64).reshape(-1, 3)
    tris = np.asarray(arrays["body_v_idx"])[np.asarray(arrays["body_tris_local"], dtype=np.int64)]
    inside = np.zeros(len(base), dtype=bool)
    for side in (1.0, -1.0):
        at = np.flatnonzero(breast * side > 0.2)
        far = np.linalg.norm(base[at][:, None] - base[at][None], axis=2)
        ring = (far > 0.010) & (far < 0.018)
        out = np.where(ring.any(axis=1), -base[at, 1] + (ring @ base[at, 1]) / np.maximum(ring.sum(axis=1), 1), 0.0)
        near = far[int(np.argmax(out))] < 0.015
        share = np.where(near, np.maximum(out, 0.0), 0.0) ** 2
        middle = share @ base[at] / share.sum()
        inside[at[np.linalg.norm(base[at] - middle, axis=1) < PLAIN_M]] = True
    touched = inside.copy()
    for _ in range(2):
        touched[tris[touched[tris].any(axis=1)]] = True
    local = np.flatnonzero(touched)
    number = np.full(len(base), -1)
    number[local] = np.arange(len(local))
    faces = number[tris[touched[tris].all(axis=1)]]
    free, held = np.flatnonzero(inside[local]), np.flatnonzero(~inside[local])

    # a membrane first: it spreads the vertices evenly, the detail's own folds would spoil the weights below
    even = np.zeros((len(local), len(local)))
    for i, j in ((0, 1), (1, 2), (2, 0)):
        even[faces[:, i], faces[:, j]] = even[faces[:, j], faces[:, i]] = -1.0
    np.fill_diagonal(even, -even.sum(axis=1))
    x = base[local].copy()
    x[free] = np.linalg.solve(even[np.ix_(free, free)], -even[np.ix_(free, held)] @ x[held])
    # then the surface of least bending: the cotangent Laplacian squared over the area, the slope at the rim goes on
    lap, area = _cotangents(x, faces)
    whole = inside[local] | (lap[:, free] != 0.0).any(axis=1)   # rows whose whole ring is here
    bend = lap[whole].T @ (lap[whole] / area[whole, None])
    return local[free], local[held], np.linalg.solve(bend[np.ix_(free, free)], -bend[np.ix_(free, held)])


#: The flank from the waist to the thigh: where the smoothing sets in and holds fully, as shares of the height (from
#: below, up to above), and the length below which it evens out a bend, on the base shape (metres).
FLANK_Z, FLANK_M = (0.37, 0.45, 0.60, 0.66), 0.045


def round_flanks(arrays: Mapping[str, np.ndarray]) -> Plain:
    """The outline from the waist over the hip into the thigh in one flow: the template's own shape runs straight down from
    the waist and turns at a corner, and the hip and buttocks shapes sharpen it. The skin of the flanks becomes the surface
    of least bending that stays near the shape, so a bend shorter than ``FLANK_M`` goes and the width stays."""
    base = np.asarray(arrays["V_cage_base"], dtype=np.float64).reshape(-1, 3)
    tris = np.asarray(arrays["body_v_idx"])[np.asarray(arrays["body_tris_local"], dtype=np.int64)]
    bones = [str(b) for b in arrays["bone_labels"]]
    weights = sp.csr_matrix((arrays["cage_w_data"], arrays["cage_w_indices"], arrays["cage_w_indptr"]),
                            shape=tuple(int(n) for n in arrays["cage_w_shape"]))
    trunk = [i for i, b in enumerate(bones) if b.split(".")[0] in ("root", "pelvis", "upperleg01", "upperleg02", "spine05",
                                                                 "spine04", "spine03", "spine02")]
    on_trunk = np.asarray(weights[:, trunk].sum(axis=1)).ravel()
    normal = np.zeros_like(base)
    face = np.cross(base[tris[:, 1]] - base[tris[:, 0]], base[tris[:, 2]] - base[tris[:, 0]])
    for k in range(3):
        np.add.at(normal, tris[:, k], face)
    sideways = np.abs(normal[:, 0]) / np.maximum(np.linalg.norm(normal, axis=1), 1e-12)
    skin = np.unique(tris)
    z = (base[:, 2] - base[skin, 2].min()) / np.ptp(base[skin, 2])
    a, b, c, d = FLANK_Z
    reach = (_smooth((z - a) / (b - a)) * _smooth((d - z) / (d - c)) * _smooth((sideways - 0.25) / 0.45)
             * (on_trunk > 0.98) * (np.abs(base[:, 0]) > 0.05))
    outside = np.ones(len(base), dtype=bool)
    outside[skin] = False
    reach[outside] = 0.0
    free = np.flatnonzero(reach > 0.0)
    near = np.zeros(len(base), dtype=bool)
    near[free] = True
    for _ in range(2):
        near[tris[near[tris].any(axis=1)]] = True
    local = np.flatnonzero(near)
    number = np.full(len(base), -1)
    number[local] = np.arange(len(local))
    lap, area = _cotangents(base[local], number[tris[near[tris].all(axis=1)]])
    at, whole = number[free], np.zeros(len(local), dtype=bool)
    whole[at] = True
    whole |= (lap[:, at] != 0.0).any(axis=1)
    bend = FLANK_M ** 4 * lap[whole].T @ (lap[whole] / area[whole, None])
    keep = np.diag(area)
    held = np.setdiff1d(np.arange(len(local)), at)
    share = np.zeros((len(at), len(local)))
    solved = np.linalg.solve((bend + keep)[np.ix_(at, at)], np.hstack([keep[np.ix_(at, at)], -bend[np.ix_(at, held)]]))
    share[:, at], share[:, held] = solved[:, :len(at)], solved[:, len(at):]
    w = reach[free][:, None]
    whole = np.eye(len(local))
    whole[at] = w * share + (1.0 - w) * whole[at]
    # once more what it took away, or a wide hip would lose up to 2 cm
    return free, local, (2.0 * whole - whole @ whole)[at]


def smoothings(arrays: Mapping[str, np.ndarray], breast: np.ndarray) -> Tuple[Plain, ...]:
    """What every slider body gets, in cage numbers."""
    return plain_chest(arrays, breast), round_flanks(arrays)


def _cotangents(x: np.ndarray, faces: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """``(cotangent Laplacian, vertex areas)`` of a small patch."""
    lap, area = np.zeros((len(x), len(x))), np.zeros(len(x))
    for k in range(3):
        i, j, o = faces[:, k], faces[:, (k + 1) % 3], faces[:, (k + 2) % 3]
        a, b = x[i] - x[o], x[j] - x[o]
        double = np.linalg.norm(np.cross(a, b), axis=1)
        cot = 0.5 * np.einsum("ij,ij->i", a, b) / np.maximum(double, 1e-12)
        for p, q, sign in ((i, j, -1.0), (j, i, -1.0), (i, i, 1.0), (j, j, 1.0)):
            np.add.at(lap, (p, q), sign * cot)
        np.add.at(area, i, double / 6.0)
    return lap, area


def _smooth(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def own_shapes(v: np.ndarray, masks: Mapping[str, np.ndarray], details: Mapping[str, float], plain: Tuple[Plain, ...]) -> np.ndarray:
    """``v`` (the shaped body, z up, facing -y) with a plain chest, round flanks (``plain``, see ``smoothings``) and the shapes the space lacks. Each side is one mound over the body
    wall: its centre lies in the wall, ``out`` runs from 0 there to 1 at its tip. Measured on the body itself, so the same
    value fits a small and a large one."""
    v = np.array(v, dtype=np.float64)
    for at, of, share in plain:
        v[at] = share @ v[of]
    if not any(details.get(k) for k in OWN_SHAPES):
        return v
    area = masks["area"]
    for part, front in (("breast", -1.0), ("buttocks", 1.0)):
        turn, up, gap, ball = ((details.get(BREAST_TILT, 0.0), 0.0, 0.0, details.get(BREAST_ROUND, 0.0)) if part == "breast"
                               else (0.0, details.get(BUTTOCKS_UP, 0.0), details.get(BUTTOCKS_GAP, 0.0),
                                     details.get(BUTTOCKS_ROUND, 0.0)))
        if not (turn or up or gap or ball):
            continue
        for side in (1.0, -1.0):
            w = masks[part] * side
            at = np.flatnonzero(w > 0.01)
            w, x = w[at], v[at]
            core, rim = w * w, (w > 0.02) & (w < 0.25)
            wall = float(np.mean(x[rim, 1]))
            centre = np.array([core @ x[:, 0], 0.0, core @ x[:, 2]]) / core.sum()
            centre[1] = wall
            depth = max(front * float(front * np.max(front * x[:, 1]) - wall), 1e-3)
            out = np.clip(front * (x[:, 1] - wall) / depth, 0.0, 1.0)
            rel, move = x - centre, np.zeros_like(x)
            if ball:
                far = np.linalg.norm(rel, axis=1)
                radius = float(np.average(far, weights=core * out + 1e-9))
                move += ball * (_smooth(w / 0.6) * _smooth(out / 0.35))[:, None] * (np.clip(radius / np.maximum(far, 1e-4), 0.75, 1.4) - 1.0)[:, None] * rel
            if turn:
                a = TILT_RAD * turn
                y, z = rel[:, 1], rel[:, 2]
                f = _smooth(w / 0.6) * _smooth(out / 0.6)
                move[:, 1] += f * (y * (np.cos(a) - 1.0) + z * np.sin(a))
                move[:, 2] += f * (z * (np.cos(a) - 1.0) - y * np.sin(a))
            if up:
                move[:, 2] += LIFT_M * up * _smooth(w / 0.8)
                # the slope the mound moves into is filled, so no ledge stands out there
                t = np.clip(w / FILL_AT, 0.0, 1.0)
                move[:, 1] += front * FILL * LIFT_M * max(up, 0.0) * 4.0 * t * (1.0 - t) * _smooth(rel[:, 2] / 0.05)
            if gap:   # nothing crosses the middle: the shift grows from 0 there over twice its own length and more
                move[:, 0] += side * GAP_M * gap * _smooth(w / 0.5)
            # A small detail (the tip) rides on the mound instead of being bent or flattened with it, and the shift runs
            # out softly into the skin around: the movement is averaged over CARRY_M, then faded at the rim.
            near = np.exp(-((x[:, None] - x[None]) ** 2).sum(axis=2) / (2.0 * CARRY_M[part] ** 2)) * area[at]
            move = (near @ move) / near.sum(axis=1, keepdims=True) * _smooth(w / 0.12)[:, None]
            # the middle belongs to both sides and stays in the middle
            move[:, 0] *= _smooth(np.abs(x[:, 0]) / 0.04)
            v[at] = x + move
    return v


#: The reach of the own shapes at 1: turn of the breast (radians), lift and sideways shift of the buttocks (metres).
TILT_RAD, LIFT_M, GAP_M = 0.28, 0.020, 0.014
#: How far the slope above a lifted mound fills up, as a share of the lift, and up to which reach of the mask.
FILL, FILL_AT = 0.6, 0.6
#: Over how far a movement is averaged (metres).
CARRY_M = {"breast": 0.022, "buttocks": 0.035}


class _SliderBasis(NumpyAnnyBasis):
    """The template's shape space with ``mixed`` weight and muscle and the own shapes (``own``: their slider values)."""

    def __init__(self, basis: Dict[str, np.ndarray], subdiv: Dict[str, np.ndarray], own: Mapping[str, float]) -> None:
        super().__init__(basis, subdiv)
        self._own, self._masks = dict(own), own_masks(basis)
        self._plain = smoothings(basis, self._masks["breast"])

    def eval_rest_cage_and_bones(self, ph: np.ndarray, lc_g: np.ndarray):  # noqa: D102 — see the base class
        labels = self.phenotype_labels
        cage, *rest = beyond(ph, labels.index("cupsize"), lambda q: mixed(
            q, labels.index("weight"), labels.index("muscle"),
            lambda p: NumpyAnnyBasis.eval_rest_cage_and_bones(self, p, lc_g)))
        return (own_shapes(cage, self._masks, self._own, self._plain), *rest)


def _between_lips(v: np.ndarray, cage: np.ndarray, subdiv: Mapping[str, np.ndarray]) -> np.ndarray:
    """Triangles between the upper and the lower edge of the mouth opening, from its left corner to the right one, facing
    forward. ``v`` (z up) are the preview's vertices, ``cage`` their cage numbers."""
    row = {int(old): k for k, old in enumerate(subdiv["used_v"])}
    local = {int(c): k for k, c in enumerate(cage)}
    loop = np.array([local[row[int(old)]] for old in subdiv["m_rot"]])
    loop = np.roll(loop, -int(np.argmax(v[loop, 0])))
    end = int(np.argmin(v[loop, 0]))
    one, two = list(loop[:end + 1]), [loop[0], *loop[:end - 1:-1]]
    out, i, k = [], 0, 0
    while i < len(one) - 1 or k < len(two) - 1:
        if k == len(two) - 1 or (i < len(one) - 1 and v[one[i + 1], 0] >= v[two[k + 1], 0]):
            out.append((one[i], one[i + 1], two[k]))
            i += 1
        else:
            out.append((one[i], two[k + 1], two[k]))
            k += 1
    tris = np.array([t for t in out if len(set(t)) == 3], dtype=np.int64)
    a, b, c = (v[tris[:, n]].astype(np.float64) for n in range(3))
    return tris if np.cross(b - a, c - a)[:, 1].sum() < 0 else tris[:, ::-1]


class ShapePreview:
    """The body surface of the shape space alone (12,440 vertices, float32): small enough to stay in the server and
    fast enough to follow a slider. The body stands in the shape space's own rest pose, arms held off the sides."""

    def __init__(self, tpl: bt.BodyTemplate) -> None:
        self.template = tpl
        with np.load(tpl.dir / "shape_basis.npz", allow_pickle=False) as z:
            self.phenotypes = [str(x) for x in z["phenotype_labels"]]
            self.details = [str(x) for x in z["local_group_labels"]]
            self.small = {k: z[k] for k in ("variation_keys", "interp_anchors_offsets", "interp_anchors_flat",
                                            "interp_var_cols", "interp_param_idx", "race_param_idx", "race_var_cols",
                                            "pheno_mask", "pheno_projection")}
            verts = np.asarray(z["body_v_idx"], dtype=np.int64)
            #: how many vertices the light surface has; behind them stand the few that only ``surface`` needs (what
            #: closes the eyes and the mouth)
            self.shown = len(verts)
            verts = np.concatenate([verts, np.setdiff1d(np.arange(len(z["V_cage_base"])), verts)])
            self.order = np.argsort(verts)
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
            #: the drawn triangles: the surface and a strip that closes the gap between the lips
            self.faces = np.vstack([self.tris, _between_lips(z["V_cage_base"][verts], verts, bt.load_companion_arrays(
                tpl, "subdiv.npz"))]).astype(np.uint16)
            masks = own_masks(z)
            self.masks = {k: m[verts] for k, m in masks.items()}
            local = np.full(len(z["V_cage_base"]), -1)
            local[verts] = np.arange(len(verts))
            self.plain = tuple((local[at], local[of], share) for at, of, share in smoothings(z, masks["breast"]))
            self.eyes = {k: np.concatenate([z[f"eye_{s}_{k}"] for s in ("l", "r")], axis=-2).astype(np.float32)
                         for k in ("base", "pheno_deltas", "local_pos", "local_neg")}

    def _local(self, lc: np.ndarray) -> np.ndarray:
        return (np.maximum(lc, 0.0).astype(np.float32) @ self.pos) + (np.maximum(-lc, 0.0).astype(np.float32) @ self.neg)

    def _weights(self, ph: np.ndarray) -> np.ndarray:
        """The phenotype weights, mixed: the surface is linear in them, so mixing them mixes the shapes."""
        labels = self.phenotypes
        weights, = beyond(ph, labels.index("cupsize"), lambda q: mixed(
            q, labels.index("weight"), labels.index("muscle"),
            lambda p: (phenotype_weights_and_jac(p, self.small)[0],)))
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

    def surface(self, phenotypes: Mapping[str, float], details: Mapping[str, float], height_m: float) -> np.ndarray:
        """Every vertex of the template (V, 3), z up, soles on z = 0, eyes and mouth closed: the surface the built body
        has in this pose, for the triangles and the atlas of the template."""
        ph, lc = self.params(phenotypes, details, height_m)
        body = own_shapes(self.raw(ph, lc), self.masks, details, self.plain)
        eyes = self._eyes(ph, lc).astype(np.float64)
        left, right = eyes[:len(eyes) // 2], eyes[len(eyes) // 2:]
        closed = close_cage_from_basis(body[self.order].astype(np.float64), right, left,
                                       bt.load_companion_arrays(self.template, "subdiv.npz"))
        return placed(self.fine @ closed, height_m)

    def _eyes(self, ph: np.ndarray, lc: np.ndarray) -> np.ndarray:
        """The eyeballs' vertices in the space's own size, the left one's first."""
        e, plus, minus = self.eyes, np.maximum(lc, 0.0).astype(np.float32), np.maximum(-lc, 0.0).astype(np.float32)
        return (e["base"] + np.tensordot(self._weights(ph), e["pheno_deltas"], 1) + np.tensordot(plus, e["local_pos"], 1)
                + np.tensordot(minus, e["local_neg"], 1))

    @functools.cached_property
    def fine(self) -> sp.csr_matrix:
        s = bt.load_companion_arrays(self.template, "subdiv.npz")
        return sp.csr_matrix((s["S_data"], s["S_indices"], s["S_indptr"]), shape=tuple(int(n) for n in s["S_shape"]))

    def positions(self, phenotypes: Mapping[str, float], details: Mapping[str, float], height_m: float) -> np.ndarray:
        """The preview's vertices (V, 3) float32 in metres, y up, facing +z, soles on y = 0; behind them three rows for
        the eyeballs the surface leaves open: the centre of the left one, of the right one, and (radius, 0, 0)."""
        ph, lc = self.params(phenotypes, details, height_m)
        body = own_shapes(self.raw(ph, lc), self.masks, details, self.plain)[:self.shown]
        x = placed(np.vstack([body, self._eyes(ph, lc)]), height_m)[:, [0, 2, 1]] * [1.0, 1.0, -1.0]
        balls = x[len(body):].reshape(2, -1, 3)
        centres = 0.5 * (balls.min(axis=1) + balls.max(axis=1))
        radius = float(np.linalg.norm(balls - centres[:, None], axis=2).mean())
        return np.ascontiguousarray(np.vstack([x[:len(body)], centres, [[radius, 0.0, 0.0]]]), dtype=np.float32)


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
    basis = _SliderBasis(bt.load_companion_arrays(tpl, "shape_basis.npz"), bt.load_companion_arrays(tpl, "subdiv.npz"), details)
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
