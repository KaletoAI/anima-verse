#!/usr/bin/env python3
"""Export the ready-made faces of a body template: the head of MakeHuman's CC0 skins, in the atlas of the slider bodies.

Usage: ./.venv/bin/python scripts/export_face_skins.py --assets makehuman_system_assets_cc0.zip --mesh base.obj

Sources (both CC0 1.0): the "MakeHuman system assets" pack (https://static.makehumancommunity.org/assets/assetpacks/) and
hm08's own mesh ``base.obj`` (MPFB, ``src/mpfb/data/3dobjs/base.obj``), whose UVs the skins are painted for. The template
has the same quads under other UVs, so every texel of the atlas finds its place in the skin exactly: a quad of the cage is
eight triangles of the template (``subdiv.npz``, ``quads_compact``).

Only the head and the neck are written (alpha = how much a texel belongs to the head, 0 on the body): the body keeps its
plain painted skin. Output: ``<template>/faces/<id>.webp`` and ``faces.json`` (id, gender, age, origin, the skin
colour at the neck). Run it again when ``skin.atlas`` or the template changes.
"""
import argparse
import io
import json
import re
import sys
import zipfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

NAME = re.compile(r"skins/((young|middleage|old)_(african|asian|caucasian)_(female|male)(2?))/[^/]+\.png")
#: The eight triangles of a quad: its corners 0..3, the middles of its sides and its centre.
TRIANGLES = (("0", "01", "c"), ("0", "c", "30"), ("01", "1", "12"), ("01", "12", "c"),
             ("c", "12", "2"), ("c", "2", "23"), ("30", "c", "23"), ("30", "23", "3"))


def corner_weights() -> np.ndarray:
    at = {str(i): np.eye(4)[i] for i in range(4)}
    at.update({f"{i}{(i + 1) % 4}": 0.5 * (np.eye(4)[i] + np.eye(4)[(i + 1) % 4]) for i in range(4)}, c=np.full(4, 0.25))
    return np.array([[at[k] for k in row] for row in TRIANGLES])


def mesh_uv(path: Path) -> tuple:
    uv, faces = [], {}
    for line in path.read_text().splitlines():
        if line.startswith("vt "):
            uv.append([float(x) for x in line.split()[1:3]])
        elif line.startswith("f "):
            pairs = [tuple(int(x) - 1 for x in word.split("/")[:2]) for word in line.split()[1:]]
            faces[frozenset(v for v, _t in pairs)] = dict(pairs)
    return np.array(uv), faces


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--mesh", type=Path, required=True)
    parser.add_argument("--template", default="hm08_anny_frozen")
    args = parser.parse_args()
    from PIL import Image
    from scipy.ndimage import distance_transform_edt, map_coordinates
    from app.core import body_templates as bt
    from app.core.template_fit import head as head_mod, skin as skin_mod
    tpl = bt.get_template(args.template)
    subdiv = bt.load_companion_arrays(tpl, "subdiv.npz")
    uv, faces = mesh_uv(args.mesh)
    corners = np.full((len(bt.load_arrays(tpl)["F"]), 3, 2), np.nan)
    weights = corner_weights()
    for i, quad in enumerate(subdiv["used_v"][subdiv["quads_compact"]].tolist()):
        at = faces.get(frozenset(quad))      # none: what closes the eyes and the mouth, painted anyway
        if at is not None:
            corners[8 * i:8 * i + 8] = weights @ uv[[at[v] for v in quad]]
    rows, cols, share, _body = head_mod._texels(tpl.id)
    tri, bary = skin_mod._raster(skin_mod.atlas(tpl.id), skin_mod.SIZE)
    c, b = corners[tri[rows, cols]], bary[rows, cols]
    place = c[:, 0] * (1.0 - b.sum(axis=1, keepdims=True)) + c[:, 1] * b[:, :1] + c[:, 2] * b[:, 1:]
    known = np.isfinite(place).all(axis=1)
    rows, cols, share, place = rows[known], cols[known], share[known], place[known]
    seam = (share > 0.2) & (share < 0.8)
    empty = np.ones((skin_mod.SIZE, skin_mod.SIZE), dtype=bool)
    empty[rows, cols] = False
    away, near = distance_transform_edt(empty, return_indices=True)
    out = tpl.dir / "faces"
    out.mkdir(exist_ok=True)
    index = []
    with zipfile.ZipFile(args.assets) as pack:
        for name in sorted(pack.namelist()):
            found = NAME.fullmatch(name)
            if not found:
                continue
            picture = np.asarray(Image.open(io.BytesIO(pack.read(name))).convert("RGB")).astype(np.float32)
            h, w = picture.shape[:2]
            at = [(1.0 - place[:, 1]) * h - 0.5, place[:, 0] * w - 0.5]
            colour = np.column_stack([map_coordinates(picture[..., k], at, order=1, mode="nearest") for k in range(3)])
            neck = np.median(colour[seam], axis=0)
            image = np.zeros((*empty.shape, 4), dtype=np.float32)
            image[rows, cols, :3] = colour
            image = image[near[0], near[1]]              # no dark edge where a texel is filtered with its neighbour
            image[away > 8, :3] = neck
            image[..., 3] = 0.0
            image[rows, cols, 3] = 255.0 * share
            Image.fromarray(np.rint(image[::-1]).astype(np.uint8), "RGBA").save(
                out / f"{found[1]}.webp", quality=88, method=6, exact=True)
            index.append({"id": found[1], "age": found[2], "origin": found[3], "gender": found[4],
                          "variant": 2 if found[5] else 1, "neck": [round(float(x), 1) for x in neck]})
            print(found[1], (out / f"{found[1]}.webp").stat().st_size // 1024, "KB")
    (out / "faces.json").write_text(json.dumps({"source": "MakeHuman system assets, CC0 1.0", "faces": index}, indent=1) + "\n")


if __name__ == "__main__":
    main()
