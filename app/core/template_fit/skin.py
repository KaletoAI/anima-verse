"""The skin of a body from sliders: an albedo texture computed on the template's own UV atlas.

There is no picture behind a slider body, so the skin is painted from the template itself: every texel of the atlas knows
its place on the template's reference shape (``_texels``), and every feature — lips, eyebrows, eyes, nails, the lighter
palms and soles, the redder cheeks, ears, knees and elbows — is a function of that place. All slider bodies share the
topology and the atlas, so a feature sits at the same spot of every body. No hub job.

The head and the body may wear a ready-made skin instead (``face``, ``body``): one of MakeHuman's (CC0, ``<template>/faces``
and ``<template>/bodies``, ``scripts/export_skins.py``), in the colour the two skin sliders ask for; eyes and eyebrows stay
painted.

Every skin is deliberately plain, a ready-made one too: no anatomical detail on the torso (this repository ships SFW content
only).

``SKINS`` are the colour stops of the tone slider (light to deep); eyes and eyebrows take a named colour.
"""
from __future__ import annotations

import functools
import io
import json
from typing import Any, Dict, Mapping, Tuple

import numpy as np
import scipy.sparse as sp

from app.core import body_templates as bt

SIZE = 2048
#: Skin colours (sRGB 0..255) at tone 0, 0.25, 0.5, 0.75 and 1.
SKINS = ((243, 212, 194), (226, 183, 156), (194, 143, 112), (139, 93, 68), (78, 51, 40))
EYES: Dict[str, Tuple[int, int, int]] = {
    "brown": (92, 58, 34), "dark_brown": (48, 30, 21), "hazel": (128, 98, 52), "green": (88, 118, 72),
    "blue": (84, 124, 160), "grey": (122, 134, 142)}
BROWS: Dict[str, Tuple[int, int, int]] = {
    "black": (30, 25, 24), "dark_brown": (58, 41, 31), "brown": (92, 65, 45), "blond": (158, 126, 84),
    "red": (134, 74, 42), "grey": (140, 136, 132)}
LABELS = {"black": "Black", "dark_brown": "Dark brown", "brown": "Brown", "hazel": "Hazel", "green": "Green", "blue": "Blue",
          "grey": "Grey", "blond": "Blond", "red": "Red"}
DEFAULTS: Dict[str, Any] = {"tone": 0.25, "warmth": 0.5, "eyes": "brown", "brows": "dark_brown"}
#: The template whose faces the catalogue offers.
FACES_OF = "hm08_anny_frozen"
FACES, BODIES = "faces", "bodies"
#: What a ready-made skin is called beside its origin and age.
LOOKS = {"natural": "Natural", "natural2": "Natural 2", "medium": "Medium skin tone", "freckles": "Freckles", "ginger": "Red-haired",
         "freckles_scar": "Freckles and scar", "bronze": "Tanned", "blush": "Rosy cheeks", "red_lips": "Red lips",
         "makeup_natural": "Natural make-up", "makeup_blue": "Blue make-up", "makeup_green": "Green make-up",
         "makeup_violet": "Violet make-up", "makeup_ginger": "Freckles and make-up", "makeup_dark": "Dark make-up",
         "makeup_goth": "Goth make-up", "eyeliner": "Eyeliner", "black_eye": "Black eye", "tattoos": "Scars and tattoos",
         "stubble": "Stubble", "beard": "Short beard"}
#: … and a body skin, where the face's word says nothing about it.
BODY_LOOKS = {**LOOKS, "stubble": "Natural 2", "beard": "Natural 2"}
#: The eye on the reference shape, in metres.
IRIS_R, PUPIL_R = 0.0060, 0.0024


class SkinValueError(ValueError):
    """A skin value outside the catalogue."""


def clean(skin: Any) -> Dict[str, Any]:
    """The skin values with every gap filled from ``DEFAULTS``; ``SkinValueError`` for anything the catalogue lacks.
    ``face`` and ``body`` are only there when a ready-made one is worn."""
    given = skin if skin is not None else {}
    if not isinstance(given, Mapping) or set(given) - {*DEFAULTS, "face", "body"}:
        raise SkinValueError("Unknown skin values")
    out = {**DEFAULTS, **given}
    for key, table in (("face", faces(FACES_OF)), ("body", bodies(FACES_OF))):
        if not out.get(key):
            out.pop(key, None)
        elif not isinstance(out[key], str) or out[key] not in table:
            raise SkinValueError(f"Unknown {key}: {out[key]!r}")
    for key in ("tone", "warmth"):
        value = out[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.0 <= value <= 1.0:
            raise SkinValueError(f"The skin value {key!r} must be a number from 0 to 1")
        out[key] = round(float(value), 3)
    for key, table in (("eyes", EYES), ("brows", BROWS)):
        if not isinstance(out[key], str) or out[key] not in table:
            raise SkinValueError(f"Unknown colour for {key}: {out[key]!r}")
    return out


@functools.lru_cache(maxsize=2)
@functools.lru_cache(maxsize=8)
def _catalogue(template_id: str, kind: str) -> Dict[str, Dict[str, Any]]:
    tpl = bt.get_template(template_id)
    path = tpl.dir / kind / f"{kind}.json" if tpl is not None else None
    if path is None or not path.is_file():
        return {}
    return {row["id"]: row for row in json.loads(path.read_text(encoding="utf-8"))[kind]}


def faces(template_id: str) -> Dict[str, Dict[str, Any]]:
    """The ready-made faces of a template by id: ``{id, age, origin, gender, look, neck}`` (``scripts/export_skins.py``)."""
    return _catalogue(template_id, FACES)


def bodies(template_id: str) -> Dict[str, Dict[str, Any]]:
    """The ready-made body skins of a template by id, rows as in ``faces``."""
    return _catalogue(template_id, BODIES)


def skin_for(kind: str, female: bool, years: float, origin: str) -> str:
    """The ready-made face or body (``FACES`` / ``BODIES``) of a person nobody has a picture of, "" without one."""
    age = "young" if years < 38 else "middleage" if years < 58 else "old"
    name = f"{age}_{origin}_{'female' if female else 'male'}"
    return name if name in _catalogue(FACES_OF, kind) else ""


def thumb_path(kind: str, name: str) -> Any:
    """The little picture of a ready-made face or body, None for one the catalogue lacks."""
    if kind not in (FACES, BODIES) or name not in _catalogue(FACES_OF, kind):
        return None
    return bt.get_template(FACES_OF).dir / kind / f"{name}.thumb.webp"


@functools.lru_cache(maxsize=4)
def _ready(template_id: str, kind: str, name: str, size: int) -> Tuple[np.ndarray, np.ndarray]:
    """``(colour over the colour at the neck, how much it covers)`` of a ready-made skin, (size, size, 3) and (size, size),
    row 0 at the bottom."""
    from PIL import Image
    tpl = bt.get_template(template_id)
    with Image.open(tpl.dir / kind / f"{name}.webp") as picture:
        image = np.asarray(picture.convert("RGBA").resize((size, size)) if picture.size != (size, size) else picture.convert("RGBA"))
    image = image[::-1].astype(np.float32)
    return image[..., :3] / np.asarray(_catalogue(template_id, kind)[name]["neck"], dtype=np.float32), image[..., 3] / 255.0


def catalog() -> Dict[str, Any]:
    """What the tab offers: the named colours and the skin colour for every step of the two sliders
    (``tones[warmth step][tone step]``) — the browser holds no colour formula."""
    def code(rgb: Any) -> str:
        return "#" + "".join(f"{int(round(c)):02x}" for c in rgb)
    return {"eyes": [{"id": k, "label": LABELS[k], "colour": code(v)} for k, v in EYES.items()],
            "brows": [{"id": k, "label": LABELS[k], "colour": code(v)} for k, v in BROWS.items()],
            "tones": [[code(255.0 * c for c in tone_colour(t / 20.0, w / 4.0)) for t in range(21)] for w in range(5)],
            **{kind: [{**{k: row[k] for k in ("id", "age", "origin", "gender")}, "label": looks[row["look"]]}
                      for row in _catalogue(FACES_OF, kind).values()] for kind, looks in ((FACES, LOOKS), (BODIES, BODY_LOOKS))},
            "start": dict(DEFAULTS)}


def tone_colour(tone: float, warmth: float = 0.5) -> Tuple[float, float, float]:
    """The base skin colour, sRGB 0..1: the stops blended, ``warmth`` from rosy (0) to golden (1)."""
    stops = np.asarray(SKINS, dtype=np.float64) / 255.0
    at = float(np.clip(tone, 0.0, 1.0)) * (len(stops) - 1)
    i = min(int(at), len(stops) - 2)
    rgb = stops[i] + (stops[i + 1] - stops[i]) * (at - i)
    w = 2.0 * float(np.clip(warmth, 0.0, 1.0)) - 1.0
    r, g, b = (float(c) for c in np.clip(rgb * (1.0 + w * np.array([0.0, 0.025, -0.07])), 0.0, 1.0))
    return r, g, b


def nearest(picture: Any) -> Dict[str, float]:
    """``{tone, warmth}`` nearest to the skin in an RGBA picture of a body: the lit part of its skin-coloured pixels
    (red over green over blue, neither grey nor garish; the 85 to 95 % brightest of them, as the rest lies in shade), {} with fewer than 2 % of them."""
    pixels = np.asarray(picture, dtype=np.float64).reshape(-1, 4)
    pixels = pixels[pixels[:, 3] > 200, :3] / 255.0
    if not len(pixels):
        return {}
    r, g, b = pixels.T
    spread = (r - b) / np.maximum(r, 1e-6)
    skin = pixels[(r > g) & (g > b) & (spread > 0.12) & (spread < 0.70)]
    if len(skin) < 0.02 * len(pixels):
        return {}
    light = skin.sum(axis=1)
    colour = np.median(skin[(light >= np.percentile(light, 85)) & (light <= np.percentile(light, 95))], axis=0)
    grid = [(t / 50.0, w / 10.0) for t in range(51) for w in range(11)]
    # the hue decides the warmth, so differences between the channels count more than the brightness
    colours = np.array([tone_colour(t, w) for t, w in grid]) - colour
    even = colours.mean(axis=1, keepdims=True)
    tone, warmth = grid[int(np.argmin((even ** 2)[:, 0] + 2.0 * ((colours - even) ** 2).sum(axis=1)))]
    return {"tone": round(tone, 2), "warmth": round(warmth, 2)}


def _raster(uv: np.ndarray, size: int) -> Tuple[np.ndarray, np.ndarray]:
    """``(triangle, barycentrics)`` of every texel centre; triangle -1 outside the atlas. ``uv`` (T, 3, 2), v up."""
    tri = np.full((size, size), -1, dtype=np.int32)
    bary = np.zeros((size, size, 2), dtype=np.float32)
    px = uv * size
    lo = np.clip(np.ceil(px.min(axis=1) - 0.5), 0, size - 1).astype(np.int64)
    hi = np.clip(np.floor(px.max(axis=1) - 0.5), 0, size - 1).astype(np.int64)
    a, ab, ac = px[:, 0], px[:, 1] - px[:, 0], px[:, 2] - px[:, 0]
    det = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]
    for t in np.flatnonzero(np.abs(det) > 1e-12):
        x0, y0 = lo[t]
        x1, y1 = hi[t]
        if x1 < x0 or y1 < y0:
            continue
        dx = np.arange(x0, x1 + 1) + 0.5 - a[t, 0]
        dy = (np.arange(y0, y1 + 1) + 0.5 - a[t, 1])[:, None]
        u = (dx * ac[t, 1] - dy * ac[t, 0]) / det[t]
        v = (ab[t, 0] * dy - ab[t, 1] * dx) / det[t]
        inside = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1.0 + 1e-6)
        rows = slice(y0, y1 + 1), slice(x0, x1 + 1)
        tri[rows][inside] = t
        bary[rows][inside] = np.stack([np.broadcast_to(u, inside.shape), np.broadcast_to(v, inside.shape)], -1)[inside]
    return tri, bary


def _rim(points: np.ndarray, count: int = 48) -> np.ndarray:
    """An eye's opening seen from the front: ``count`` corners (x, z) of the convex outline of ``points``, evenly
    spaced and rounded, counter-clockwise."""
    from scipy.spatial import ConvexHull
    flat = points[:, [0, 2]]
    ring = flat[ConvexHull(flat).vertices]
    closed = np.vstack([ring, ring[:1]])
    at = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(closed, axis=0), axis=1))])
    want = np.linspace(0.0, at[-1], count, endpoint=False)
    even = np.column_stack([np.interp(want, at, closed[:, k]) for k in range(2)])
    for _ in range(2):
        even = 0.25 * np.roll(even, 1, axis=0) + 0.5 * even + 0.25 * np.roll(even, -1, axis=0)
    return even


def _depth(flat: np.ndarray, rim: np.ndarray) -> np.ndarray:
    """How far inside the outline ``rim`` a point lies, in metres; negative outside."""
    a, b = rim, np.roll(rim, -1, axis=0)
    side = b - a
    inward = np.column_stack([-side[:, 1], side[:, 0]]) / np.linalg.norm(side, axis=1, keepdims=True)
    inside = np.full(len(flat), np.inf)
    away = np.full(len(flat), np.inf)
    for k in range(len(a)):
        rel = flat - a[k]
        inside = np.minimum(inside, rel @ inward[k])
        t = np.clip((rel @ side[k]) / (side[k] @ side[k]), 0.0, 1.0)
        away = np.minimum(away, np.linalg.norm(rel - t[:, None] * side[k], axis=1))
    return np.where(inside > 0.0, inside, -away)


def _unit(v: np.ndarray) -> np.ndarray:
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-12)


def _cap(subdiv: Mapping[str, np.ndarray], key: str) -> np.ndarray:
    """How much each template vertex belongs to the surface that closes an opening (1 inside, about 0.5 at its rim)."""
    s = sp.csr_matrix((subdiv["S_data"], subdiv["S_indices"], subdiv["S_indptr"]),
                      shape=tuple(int(n) for n in subdiv["S_shape"])).tocsc()
    ring = np.searchsorted(subdiv["used_v"], subdiv[key])
    return np.asarray(s[:, ring].sum(axis=1)).ravel()


@functools.lru_cache(maxsize=1)
def _texels(template_id: str, version: str, size: int) -> Dict[str, np.ndarray]:
    """What the painting reads, per covered texel: its place and normal on the reference shape, the hand's weight and
    the mouth's closing surface; plus the eyes' openings (``rims``) and ``fill``, the covered texel nearest to every
    texel."""
    from scipy.ndimage import distance_transform_edt
    tpl = bt.get_template(template_id)
    if tpl is None or tpl.version != version:
        raise ValueError(f"Unknown body template: {template_id!r}")
    arrays, subdiv = bt.load_arrays(tpl), bt.load_companion_arrays(tpl, "subdiv.npz")
    v, f = np.asarray(arrays["V0"], dtype=np.float64), np.asarray(arrays["F"], dtype=np.int64)
    face_n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    normal = np.zeros_like(v)
    for k in range(3):
        np.add.at(normal, f[:, k], face_n)
    names = [str(b) for b in arrays["bone_names"]]
    hands = np.asarray(arrays["W52"])[:, [i for i, b in enumerate(names) if "Hand" in b]].sum(axis=1)
    fields = np.column_stack([v, _unit(normal), hands, _cap(subdiv, "m_rot")]).astype(np.float32)
    tri, bary = _raster(_atlas(template_id, version), size)
    rows, cols = np.nonzero(tri >= 0)
    t, b = f[tri[rows, cols]], bary[rows, cols]
    values = (fields[t[:, 0]] * (1.0 - b[:, :1] - b[:, 1:]) + fields[t[:, 1]] * b[:, :1] + fields[t[:, 2]] * b[:, 1:])
    index = np.full((size, size), -1, dtype=np.int32)
    index[rows, cols] = np.arange(len(rows), dtype=np.int32)
    near = distance_transform_edt(tri < 0, return_distances=False, return_indices=True)
    nails = []
    for finger in ("Thumb", "Index", "Middle", "Ring", "Pinky"):
        i = names.index(f"mixamorig:LeftHand{finger}3")
        nails.append(np.concatenate([arrays["J0_head"][i], arrays["J0_tail"][i]]))
    # Uneven skin: broad patches and fine grain.
    p = values[:, :3]
    uneven = 0.022 * _noise(p, 0.045, 1) + 0.014 * _noise(p, 0.011, 2) + 0.012 * _noise(p, 0.0022, 3)
    return {"at": rows * size + cols, "uneven": uneven, "p": p, "n": _unit(values[:, 3:6]), "hand": values[:, 6], "mouth": values[:, 7],
            "rims": np.stack([_rim(v[_cap(subdiv, key) > 0.5]) for key in ("er_rot", "el_rot")]), "fill": index[near[0], near[1]], "nails": np.asarray(nails),
            "bones": np.asarray(arrays["J0_head"], dtype=np.float64), "names": np.asarray(names)}


#: The eyes' patch in the atlas, and the margin around it (fractions of the atlas), and how many triangle rings around
#: the closed opening go with it (all of them face forward, so the flat patch has no overlap).
EYE_PATCH, EYE_MARGIN, EYE_RINGS = (0.115, 0.052), 0.004, 5


@functools.lru_cache(maxsize=2)
def _atlas(template_id: str, version: str) -> np.ndarray:
    tpl = bt.get_template(template_id)
    if tpl is None or tpl.version != version:
        raise ValueError(f"Unknown body template: {template_id!r}")
    arrays, subdiv = bt.load_arrays(tpl), bt.load_companion_arrays(tpl, "subdiv.npz")
    v, f = np.asarray(arrays["V0"], dtype=np.float64), np.asarray(arrays["F"], dtype=np.int64)
    uv = np.asarray(arrays["UV"], dtype=np.float64)[np.asarray(arrays["FL"], dtype=np.int64)]
    size = 1024
    taken = np.pad((_raster(uv, size)[0] >= 0).astype(np.int64), ((1, 0), (1, 0)))
    w, h = (int(np.ceil((side + 2 * EYE_MARGIN) * size)) for side in EYE_PATCH)
    for key in ("er_rot", "el_rot"):
        inside = _cap(subdiv, key) > 0.3
        for _ in range(EYE_RINGS):
            inside[f[inside[f].any(axis=1)]] = True
        faces = inside[f].any(axis=1)
        flat = v[f[faces]][:, :, [0, 2]]
        lo, span = flat.reshape(-1, 2).min(axis=0), np.ptp(flat.reshape(-1, 2), axis=0)
        table = taken.cumsum(axis=0).cumsum(axis=1)
        used = table[h:, w:] - table[:-h, w:] - table[h:, :-w] + table[:-h, :-w]
        rows, cols = np.nonzero(used == 0)
        if not len(rows):
            raise ValueError(f"Body template {template_id!r} has no room for the eyes in its atlas")
        row, col = int(rows[0]), int(cols[0])
        taken[row + 1:row + h + 1, col + 1:col + w + 1] = 1
        # One scale for both directions: a texel of the eye is square.
        scale = min(EYE_PATCH[0] / span[0], EYE_PATCH[1] / span[1])
        uv[faces] = np.array([col, row]) / size + EYE_MARGIN + (flat - lo) * scale
    uv.setflags(write=False)
    return uv


def atlas(template_id: str = "hm08_anny_frozen") -> np.ndarray:
    """The UV of every triangle corner (T, 3, 2) of a slider body: the template's, with the eyes moved to free room of
    their own. The template gives an eye's opening about 5 x 29 texels of 4096 — too few to paint one."""
    tpl = bt.get_template(template_id)
    if tpl is None:
        raise ValueError(f"Unknown body template: {template_id!r}")
    return _atlas(tpl.id, tpl.version)


def _step(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """0 below ``lo``, 1 above ``hi`` (or the other way round when ``lo > hi``), smooth between."""
    s = np.clip((x - lo) / (hi - lo), 0.0, 1.0)
    return s * s * (3.0 - 2.0 * s)


def _blob(p: np.ndarray, centre: Tuple[float, float, float], radius: Tuple[float, float, float]) -> np.ndarray:
    """A soft spot around ``centre`` on BOTH sides of the body (x is taken absolute)."""
    q = (np.column_stack([np.abs(p[:, 0]), p[:, 1], p[:, 2]]) - np.asarray(centre)) / np.asarray(radius)
    return np.exp(-0.5 * np.einsum("ij,ij->i", q, q))


def _noise(p: np.ndarray, cell: float, seed: int) -> np.ndarray:
    """Smooth value noise in space, -1..1, features about ``cell`` metres wide — seamless across the atlas."""
    rng = np.random.default_rng(seed)
    grid = rng.uniform(-1.0, 1.0, size=(64, 64, 64)).astype(np.float32)
    q = p / cell
    i = np.floor(q).astype(np.int64)
    f = q - i
    f = f * f * (3.0 - 2.0 * f)
    out = np.zeros(len(p), dtype=np.float32)
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                w = ((f[:, 0] if dx else 1 - f[:, 0]) * (f[:, 1] if dy else 1 - f[:, 1]) * (f[:, 2] if dz else 1 - f[:, 2]))
                out += w * grid[(i[:, 0] + dx) & 63, (i[:, 1] + dy) & 63, (i[:, 2] + dz) & 63]
    return out


def _mix(rgb: np.ndarray, colour: Any, weight: np.ndarray) -> None:
    rgb += (np.asarray(colour, dtype=np.float32) - rgb) * weight[:, None].astype(np.float32)


#: The eyes of the reference shape itself (``eye_stretch``).
PLAIN_EYES = ((1.0, 0.0, 0.0, 1.0), (1.0, 0.0, 0.0, 1.0))


def eye_stretch(surface: np.ndarray, template_id: str) -> Tuple[Tuple[float, ...], ...]:
    """How the body ``surface`` (V, 3), z up, stretches each eye's opening of the reference shape, seen from the front and
    beside its height: one 2 x 2 matrix (x, z) per eye. The eyes are painted through it, so that an iris is round on the body."""
    tpl = bt.get_template(template_id)
    if tpl is None:
        raise ValueError(f"Unknown body template: {template_id!r}")
    plain, inside = np.asarray(bt.load_arrays(tpl)["V0"], dtype=np.float64), _openings(tpl.id, tpl.version)
    size = np.ptp(plain[:, 2]) / np.ptp(surface[:, 2])
    out = []
    for at in inside:
        a, b = (np.asarray(v, dtype=np.float64)[at][:, [0, 2]] for v in (plain, surface))
        m = np.linalg.lstsq(a - a.mean(axis=0), size * (b - b.mean(axis=0)), rcond=None)[0].T
        out.append(tuple(round(float(c), 2) for c in m.ravel()) if np.linalg.det(m) > 0.1 else PLAIN_EYES[0])
    return tuple(out)


@functools.lru_cache(maxsize=2)
def _openings(template_id: str, version: str) -> Tuple[np.ndarray, np.ndarray]:
    subdiv = bt.load_companion_arrays(bt.get_template(template_id), "subdiv.npz")
    return tuple(np.flatnonzero(_cap(subdiv, key) > 0.5) for key in ("er_rot", "el_rot"))   # type: ignore[return-value]


def _on_body(flat: np.ndarray, rim: np.ndarray, stretch: Any) -> np.ndarray:
    """Places (x, z) near the opening ``rim`` as they lie on the body (``eye_stretch``), from the middle of the opening."""
    return (flat - 0.5 * (rim.min(axis=0) + rim.max(axis=0))) @ np.asarray(stretch, dtype=np.float64).reshape(2, 2).T


def _paint(tx: Dict[str, np.ndarray], skin: Mapping[str, Any], eyes: Any = PLAIN_EYES, face: Any = None,
           base: Any = None, body: Any = None) -> np.ndarray:
    """The covered texels' colours, sRGB 0..1; ``face`` / ``body`` = ``_ready`` of a ready-made one, ``base`` = a skin colour instead of
    the sliders'."""
    p, n = tx["p"], tx["n"]
    x, y, z = np.abs(p[:, 0]), p[:, 1], p[:, 2]
    base = np.asarray(tone_colour(skin["tone"], skin["warmth"]) if base is None else base, dtype=np.float32)
    deep = float(skin["tone"])
    rgb = np.repeat(base[None, :], len(p), axis=0)
    rgb *= 1.0 + tx["uneven"][:, None]
    bones = dict(zip((str(b) for b in tx["names"]), tx["bones"]))
    red = (0.55 * _blob(p, (0.045, -0.105, 1.478), (0.018, 0.03, 0.016))        # cheeks
           + 0.45 * _blob(p, (0.0, -0.158, 1.484), (0.011, 0.012, 0.010))       # nose
           + 0.45 * _blob(p, (0.078, -0.02, 1.505), (0.010, 0.03, 0.03)))       # ears
    knee, elbow = bones["mixamorig:LeftLeg"], bones["mixamorig:LeftForeArm"]
    red += 0.35 * _blob(p, tuple(knee), (0.05, 0.08, 0.05)) * _step(-n[:, 1], 0.0, 0.6)
    red += 0.35 * _blob(p, tuple(elbow), (0.04, 0.05, 0.05)) * _step(n[:, 1], 0.0, 0.6)
    flush = base * np.array([1.0, 0.80, 0.78], dtype=np.float32)
    _mix(rgb, flush, np.clip(red, 0.0, 0.8) * (1.0 - 0.5 * deep))
    # Palms and soles keep a light tone whatever the skin.
    pale = np.clip(base + (np.array([0.93, 0.74, 0.66]) - base) * (0.25 + 0.35 * deep), 0.0, 1.0)
    palm = _step(tx["hand"], 0.4, 0.9) * _step(-n[:, 2], 0.0, 0.5)
    sole = _step(-n[:, 2], 0.3, 0.8) * _step(z, 0.03, 0.01)
    _mix(rgb, pale, 0.8 * np.maximum(palm, sole))
    fingers = np.flatnonzero(tx["hand"] > 0.9)
    q, qn = np.column_stack([x, y, z])[fingers], n[fingers]
    for nail in tx["nails"]:
        head, tail = nail[:3], nail[3:]
        axis = _unit(tail - head)
        rel = q - head
        along = rel @ axis / np.linalg.norm(tail - head)
        off = rel - (rel @ axis)[:, None] * axis
        back = _unit(np.array([0.0, 0.0, 1.0]) - axis[2] * axis)
        across = np.linalg.norm(off - (off @ back)[:, None] * back, axis=1)
        inside = (_step(along, 0.42, 0.50) * _step(across, 0.0062, 0.0050) * _step(qn @ back, 0.45, 0.65)
                  * _step(np.linalg.norm(off, axis=1), 0.016, 0.013) * _step(along, 1.6, 1.4))
        part = rgb[fingers]
        _mix(part, np.clip(base * 0.55 + np.array([0.44, 0.34, 0.33]), 0, 1), 0.75 * inside)
        rgb[fingers] = part
    for ready in (body, face):
        if ready is not None:
            colour, covers = (part.reshape(-1, *part.shape[2:])[tx["at"]] for part in ready)
            at = np.flatnonzero(covers)
            rgb[at] += covers[at, None] * (np.clip(base * colour[at], 0.0, 1.0) - rgb[at])
    head = np.flatnonzero(z > bones["mixamorig:Head"][2] - 0.10)
    part = rgb[head]
    _paint_face(part, {"p": p[head], "mouth": tx["mouth"][head], "rims": tx["rims"]}, base, skin, eyes, lips=face is None)
    rgb[head] = part
    return np.clip(rgb, 0.0, 1.0)


def _paint_face(rgb: np.ndarray, tx: Dict[str, np.ndarray], base: np.ndarray, skin: Mapping[str, Any], eyes: Any,
                lips: bool = True) -> None:
    p = tx["p"]
    x, y, z = np.abs(p[:, 0]), p[:, 1], p[:, 2]
    front = _step(y, -0.085, -0.105)
    # Lips: a shape around the mouth line, a dip in the middle of the upper edge.
    mouth = tx["mouth"] > 0.5
    line = float(p[mouth, 2].mean())
    taper = np.clip(1.0 - (x / 0.0235) ** 2, 0.0, 1.0) ** 0.75
    top = line + 0.0080 * taper - 0.0013 * np.exp(-(x / 0.0035) ** 2)
    low = line - 0.0098 * taper
    red = _step(top - z, -0.0010, 0.0014) * _step(z - low, -0.0014, 0.0022) * _step(taper, 0.0, 0.3) * front
    _mix(rgb, base * np.array([0.92, 0.70, 0.69]) + np.array([0.01, 0.0, 0.005]), 0.75 * red * lips)
    _mix(rgb, base * np.array([0.42, 0.22, 0.21]), _step(tx["mouth"], 0.30, 0.55))
    # Eyebrows: fine strokes along an arch.
    arch = 1.5405 + 0.0040 * np.sin(np.clip((x - 0.010) / 0.046, 0.0, 1.0) * np.pi * 0.80)
    half = 0.0038 * _step(x, 0.057, 0.026) * _step(x, 0.007, 0.016) + 1e-6
    hair = 0.78 + 0.35 * _noise(p * np.array([1.0, 0.4, 1.0]) + 0.35 * p[:, [2, 1, 0]], 0.0011, 5)
    brow = _step(np.abs(z - arch) / half, 1.1, 0.2) * _step(half, 0.0004, 0.0015) * front
    _mix(rgb, np.asarray(BROWS[skin["brows"]]) / 255.0, np.clip(brow * hair, 0.0, 1.0) * 0.8)
    for rim, stretch in zip(tx["rims"], eyes):
        mid = 0.5 * (rim.min(axis=0) + rim.max(axis=0))
        near = np.flatnonzero((np.abs(p[:, 0] - mid[0]) < 0.022) & (np.abs(z - mid[1]) < 0.016) & (y < -0.09))
        part, flat = rgb[near], _on_body(p[near][:, [0, 2]].astype(np.float64), rim, stretch)
        depth = _depth(flat, _on_body(rim, rim, stretch))
        dx, dz = flat.T
        above = _step(dz, -0.001, 0.002)
        lash = np.asarray(BROWS[skin["brows"]]) / 255.0 * 0.45
        # The lids: darker towards the opening, a lash line on its rim, heavier above.
        _mix(part, base * np.array([0.74, 0.66, 0.64]), 0.45 * _step(depth, -0.0045, 0.0))
        ball = _step(depth, -0.0001, 0.0003)
        _mix(part, (0.88, 0.86, 0.84), ball)
        r = np.hypot(dx, dz - 0.0004)
        turn = np.arctan2(dz, dx)
        fibre = 1.0 + 0.10 * np.sin(turn * 23.0) + 0.06 * np.sin(turn * 41.0 + 1.0)
        shade = (np.asarray(EYES[skin["eyes"]]) / 255.0)[None, :] * (
            fibre * (1.25 - 0.55 * _step(r, IRIS_R * 0.45, IRIS_R)))[:, None]
        _mix(part, np.clip(shade, 0.0, 1.0).astype(np.float32), ball * _step(r, IRIS_R + 0.0003, IRIS_R - 0.0003))
        _mix(part, (0.02, 0.02, 0.02), ball * _step(r, PUPIL_R + 0.0003, PUPIL_R - 0.0002))
        # The upper lid shades the ball, then the light's reflection.
        _mix(part, (0.10, 0.08, 0.08), 0.40 * ball * above * _step(depth, 0.0018, 0.0002))
        _mix(part, (1.0, 1.0, 1.0), 0.9 * ball * _step(np.hypot(dx - 0.0015, dz - 0.0014), 0.0009, 0.0005))
        _mix(part, lash, (0.30 + 0.60 * above) * _step(np.abs(depth + 0.0003), 0.0012, 0.0003))
        rgb[near] = part


#: Where a painted eye runs over into the skin of a picture, metres outside its opening (the lashes end at 1.5 mm).
EYE_KEEP = (0.0018, 0.0045)


@functools.lru_cache(maxsize=2)
def eye_share(template_id: str, eyes: Any = PLAIN_EYES) -> np.ndarray:
    """How much every texel belongs to a painted eye with its lashes (SIZE, SIZE), row 0 at the bottom: 1 inside, 0 on the skin
    round it."""
    tpl = bt.get_template(template_id)
    if tpl is None:
        raise ValueError(f"Unknown body template: {template_id!r}")
    tx = _texels(tpl.id, tpl.version, SIZE)
    p = tx["p"]
    share = np.zeros(len(p), dtype=np.float32)
    near = np.flatnonzero((p[:, 1] < -0.08) & (np.abs(p[:, 2] - tx["rims"][:, :, 1].mean()) < 0.03))
    for rim, stretch in zip(tx["rims"], eyes):
        depth = _depth(_on_body(p[near][:, [0, 2]].astype(np.float64), rim, stretch), _on_body(rim, rim, stretch))
        share[near] = np.maximum(share[near], _step(depth, -EYE_KEEP[1], -EYE_KEEP[0]))
    return share[tx["fill"]]


def eye_rings(template_id: str, half: Tuple[float, float], up: float) -> np.ndarray:
    """(SIZE, SIZE), row 0 at the bottom: how far every texel of the face lies from the middle of the nearer eye's opening
    (``up`` metres above it), in ellipses of the half axes ``half`` (1 = on it); 99 everywhere else."""
    tpl = bt.get_template(template_id)
    if tpl is None:
        raise ValueError(f"Unknown body template: {template_id!r}")
    tx = _texels(tpl.id, tpl.version, SIZE)
    p, ring = tx["p"], np.full(len(tx["p"]), 99.0, dtype=np.float32)
    face = p[:, 1] < -0.08
    for rim in tx["rims"]:
        mid = 0.5 * (rim.min(axis=0) + rim.max(axis=0))
        ring[face] = np.minimum(ring[face], np.hypot((p[face, 0] - mid[0]) / half[0], (p[face, 2] - mid[1] - up) / half[1]))
    return ring[tx["fill"]]


def albedo(skin: Any = None, template_id: str = "hm08_anny_frozen", size: int = SIZE, eyes: Any = PLAIN_EYES,
           base: Any = None) -> np.ndarray:
    """The albedo texture (size, size, 3) uint8 sRGB, row 0 at the TOP of the image (v = 1); ``eyes`` = the body's
    ``eye_stretch``, ``base`` = a skin colour (0..1) instead of the sliders'."""
    values = clean(skin)
    tpl = bt.get_template(template_id)
    if tpl is None:
        raise ValueError(f"Unknown body template: {template_id!r}")
    tx = _texels(tpl.id, tpl.version, int(size))
    face, body = (_ready(tpl.id, kind, values[key], int(size)) if values.get(key) in _catalogue(tpl.id, kind) else None
                  for key, kind in (("face", FACES), ("body", BODIES)))
    rgb = np.rint(_paint(tx, values, eyes, face, base, body) * 255.0).astype(np.uint8)
    return rgb[tx["fill"]][::-1]


def albedo_png(skin: Any = None, template_id: str = "hm08_anny_frozen", size: int = SIZE, eyes: Any = PLAIN_EYES) -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.fromarray(albedo(skin, template_id, size, eyes)).save(out, format="PNG", compress_level=4)
    return out.getvalue()
