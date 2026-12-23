"""The head of a picture's body on a body from sliders.

Both stand on the same template, vertex for vertex. So the head of the fitted picture body is laid rigidly onto the slider
body's head, and across the neck the one surface runs over into the other (``_share``). A head taken at another
height grows or shrinks with the body. The texture of the picture's mesh is baked into the slider body's atlas (``skin.atlas``), and the body's painted skin takes
the colour the head has at the neck, so no edge shows.

A head is one file (``make``): the fitted surface in both poses, the texture and the colour at the neck. It stands on its
own — the picture body may be replaced or deleted afterwards.
"""
from __future__ import annotations

import dataclasses
import functools
import io
from pathlib import Path
from typing import Any, Dict, Tuple

import numpy as np

from app.core import body_templates as bt
from app.core.template_fit import shape_body, skin as skin_mod
from app.core.template_fit.api import FitResult

FORMAT = 1


@functools.lru_cache(maxsize=2)
def _share(template_id: str) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per template vertex: how much it belongs to the head (1 on the head, down to 0 at the foot of the neck), how much
    it counts for the head's pose, and how much for where the neck meets."""
    arrays = bt.load_arrays(shape_body._template(template_id))
    names = [str(n).split(":")[-1] for n in arrays["bone_names"]]
    w = np.asarray(arrays["W52"], dtype=np.float64)
    head = w[:, [i for i, n in enumerate(names) if n.startswith("Head")]].sum(axis=1)
    neck = w[:, names.index("Neck")]
    share = skin_mod._step(head + 0.5 * neck, 0.12, 0.88)
    both = head + neck
    return share, both * (both > 0.5), both * ((share > 0.05) & (share < 0.95) & (head < 0.6))


def _laid(head: np.ndarray, body: np.ndarray, pose: np.ndarray, seam: np.ndarray) -> np.ndarray:
    """``head`` turned and moved onto ``body``, in its own size, its neck where the body's neck is."""
    share = pose / pose.sum()
    a, b = share @ head, share @ body
    u, _s, vt = np.linalg.svd((body - b).T @ ((head - a) * share[:, None]))
    turn = u @ np.diag([1.0, 1.0, np.sign(np.linalg.det(u @ vt))]) @ vt
    out = (head - a) @ turn.T + b
    return out + (seam / seam.sum()) @ (body - out)


def _merged(head: np.ndarray, body: np.ndarray, weights: Tuple[np.ndarray, np.ndarray, np.ndarray],
            size: float) -> np.ndarray:
    """``body`` with the head; ``size`` = the body's height over that of the body the head was taken from."""
    share, pose, seam = weights
    head = head.astype(np.float64) * size
    return body + share[:, None] * (_laid(head, body, pose, seam) - body)


def _albedo_of(glb: Path) -> np.ndarray:
    """The base colour picture of the first material, (H, W, 3) uint8, row 0 at the top."""
    from PIL import Image

    from app.core import glb_mesh
    parsed = glb_mesh._parse(glb.read_bytes(), "head source")
    picture, _mime, _info = glb_mesh._primitive_image(parsed, glb_mesh._body_prims(parsed)[0])
    with Image.open(io.BytesIO(picture)) as image:
        return np.asarray(image.convert("RGB"))


@functools.lru_cache(maxsize=2)
def _texels(template_id: str) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(rows, columns, share of the head) of the slider atlas' texels that the head reaches, and the mask of all texels
    that lie on the body; row 0 is the bottom."""
    arrays = bt.load_arrays(shape_body._template(template_id))
    tri, bary = skin_mod._raster(skin_mod.atlas(template_id), skin_mod.SIZE)
    rows, cols = np.nonzero(tri >= 0)
    b = bary[rows, cols]
    b = np.column_stack([1.0 - b.sum(axis=1), b])
    share = np.einsum("ij,ij->i", _share(template_id)[0][np.asarray(arrays["F"])[tri[rows, cols]]], b)
    at = share > 1e-3
    return rows[at], cols[at], share[at], tri >= 0


def make(fit: FitResult, baked_glb: str, hair: str) -> bytes:
    """The head file of a fitted picture body and its bake into the slider atlas (``bake.bake_body(…, atlas=True)`` of the
    same fit); ``hair`` names the hair its mesh wears ("" = bald)."""
    from PIL import Image
    size = skin_mod.SIZE
    source = Image.fromarray(_albedo_of(Path(baked_glb))).resize((size, size), Image.Resampling.BOX)
    rows, cols, share, _body = _texels(fit.template_id)
    colour = np.asarray(source)[::-1][rows, cols]
    seam = (share > 0.2) & (share < 0.8)
    texture = np.zeros((size, size, 3), dtype=np.uint8)
    texture[rows, cols] = colour
    packed = io.BytesIO()
    Image.fromarray(texture).save(packed, format="PNG", compress_level=4)
    out = io.BytesIO()
    np.savez_compressed(out, format=FORMAT, template_id=fit.template_id, topology_id=fit.topology_id, hair=hair,
                        height_m=float(fit.height_m), rest=fit.vertices_rest.astype(np.float32),
                        posed=fit.vertices_posed.astype(np.float32), neck=np.median(colour[seam], axis=0).astype(np.float32),
                        texture=np.frombuffer(packed.getvalue(), dtype=np.uint8))
    return out.getvalue()


def make_job(fit: FitResult, baked_glb: str, hair: str, instance_templates: str) -> bytes:
    """``make`` in a refit worker."""
    import os

    from app.core import refit_pool
    if refit_pool._IN_WORKER and instance_templates:
        os.environ["BODY_TEMPLATES_DIR"] = instance_templates
    return make(fit, baked_glb, hair)


@functools.lru_cache(maxsize=4)
def load(path: str) -> Dict[str, Any]:
    """The head file ``path`` (its name is its content, so it never changes). ValueError when it fits no template here."""
    with np.load(path, allow_pickle=False) as data:
        head = {k: data[k] for k in data.files}
    template = bt.get_template(str(head["template_id"]))
    if int(head["format"]) != FORMAT or template is None or template.topology_id != str(head["topology_id"]):
        raise ValueError("The head was made for another body template")
    return {**head, "template_id": template.id}


def apply(fit: FitResult, path: str) -> FitResult:
    """The slider body ``fit`` with the head of ``path``, in both poses."""
    head = load(path)
    if head["template_id"] != fit.template_id:
        raise ValueError("The head was made for another body template")
    weights = _share(fit.template_id)
    rest, posed = (np.ascontiguousarray(_merged(head[key], body, weights, fit.height_m / float(head["height_m"])))
                   for key, body in (("rest", fit.vertices_rest), ("posed", fit.vertices_posed)))
    tris = np.asarray(bt.load_arrays(shape_body._template(fit.template_id))["F"], dtype=np.int64)
    metrics = {**fit.metrics, "self_intersections": {"si_tris_posed": shape_body._crossings(tris, posed),
                                                     "si_tris_rest": shape_body._crossings(tris, rest)}}
    return dataclasses.replace(fit, vertices_rest=rest, vertices_posed=posed, metrics=metrics)


def albedo_png(skin: Any, path: str) -> bytes:
    """The painted body with the head's texture, in the colour the head has at the neck (PNG, the slider atlas)."""
    from PIL import Image
    from scipy.ndimage import distance_transform_edt
    head = load(path)
    size = skin_mod.SIZE
    rows, cols, share, covered = _texels(head["template_id"])
    body = skin_mod.albedo(skin, head["template_id"], size)[::-1].astype(np.float32)
    seam = (share > 0.2) & (share < 0.8)
    body = np.clip(body * (head["neck"] / np.median(body[rows, cols][seam], axis=0)), 0.0, 255.0)
    with Image.open(io.BytesIO(head["texture"].tobytes())) as image:
        texture = np.asarray(image.convert("RGB"), dtype=np.float32)
    body[rows, cols] += share[:, None] * (texture[rows, cols] - body[rows, cols])
    near = distance_transform_edt(~covered, return_distances=False, return_indices=True)
    out = io.BytesIO()
    Image.fromarray(np.rint(body[near[0], near[1]][::-1]).astype(np.uint8)).save(out, format="PNG", compress_level=4)
    return out.getvalue()


@functools.lru_cache(maxsize=2)
def _preview_match(template_id: str) -> np.ndarray:
    """The template vertex that stands for every vertex of the live preview: the one the subdivision takes most of it."""
    import scipy.sparse as sp
    template = shape_body._template(template_id)
    subdiv, basis = (bt.load_companion_arrays(template, n) for n in ("subdiv.npz", "shape_basis.npz"))
    share = sp.csr_matrix((subdiv["S_data"], subdiv["S_indices"], subdiv["S_indptr"]), shape=tuple(subdiv["S_shape"])).tocsc()
    out = np.empty(len(basis["body_v_idx"]), dtype=np.int64)
    for i, v in enumerate(basis["body_v_idx"]):
        at = slice(share.indptr[v], share.indptr[v + 1])
        out[i] = share.indices[at][np.argmax(share.data[at])]
    return out


def _z_up(x: np.ndarray) -> np.ndarray:
    return x[:, [0, 2, 1]] * [1.0, -1.0, 1.0]


def on_preview(positions: np.ndarray, path: str, template_id: str) -> np.ndarray:
    """``ShapePreview.positions`` with the head of ``path``; the eyeballs move with the skin around them."""
    head = load(path)
    if head["template_id"] != template_id:
        raise ValueError("The head was made for another body template")
    match = _preview_match(head["template_id"])
    body, eyes = _z_up(positions[:-3].astype(np.float64)), _z_up(positions[-3:-1].astype(np.float64))
    merged = _merged(head["posed"][match], body, tuple(w[match] for w in _share(head["template_id"])),
                     float(np.ptp(body[:, 2])) / float(head["height_m"]))
    radius = float(positions[-1, 0])
    for k in range(2):
        away = np.linalg.norm(body - eyes[k], axis=1)
        around = away < 1.3 * away.min() + 0.004
        eyes[k] += (merged[around] - body[around]).mean(axis=0)
        # the lids of a fitted head lie flatter than the ball: it goes back until it stays behind them
        for _ in range(16):
            if (np.linalg.norm(merged[around] - eyes[k], axis=1) < radius).mean() < 0.03:
                break
            eyes[k, 1] += 0.0005
    out = np.vstack([merged, eyes])[:, [0, 2, 1]] * [1.0, 1.0, -1.0]
    return np.ascontiguousarray(np.vstack([out, positions[-1:]]), dtype=np.float32)


def record(path: str) -> Dict[str, str]:
    """What the character's profile keeps of a head file: ``{id, colour, hair}`` (the skin at its neck as #rrggbb)."""
    head = load(path)
    colour = "#" + "".join(f"{int(np.clip(round(float(c)), 0, 255)):02x}" for c in head["neck"])
    return {"id": Path(path).stem, "colour": colour, "hair": str(head["hair"])}
