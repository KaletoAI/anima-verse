#!/usr/bin/env python3
"""Export the ready-made skins of a body template: MakeHuman's CC0 skins in the atlas of the slider bodies, faces and
bodies apart.

Usage: ./.venv/bin/python scripts/export_skins.py --mesh base.obj --assets makehuman_system_assets_cc0.zip skins01_cc0.zip skins02_cc0.zip

Sources (all CC0 1.0): the packs "MakeHuman system assets", "Skins 01" and "Skins 02"
(https://static.makehumancommunity.org/assets/assetpacks.html) and hm08's own mesh ``base.obj`` (MPFB,
``src/mpfb/data/3dobjs/base.obj``), whose UVs the skins are painted for. The template has the same quads under other UVs, so
every texel of the atlas finds its place in the skin exactly: a quad of the cage is eight triangles of the template
(``subdiv.npz``, ``quads_compact``).

``SKINS`` names what is taken and under which origin, age and look. A face file covers the head and the neck (alpha = how much
a texel belongs to the head), a body file the rest. A body is plain like the shape it lies on: the tips of the chest and the
groin are filled with the skin around them (``plain_body``). Output: ``<template>/faces`` and ``<template>/bodies`` with
``<id>.webp``, ``<id>.thumb.webp`` (the head from the front, or a patch of skin) and an index with the skin colour at the neck.
Run it again when ``skin.atlas`` or the template changes.
"""
import argparse
import io
import json
import sys
import zipfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_AGES, _ORIGINS, _GENDERS = ("young", "middleage", "old"), ("african", "asian", "caucasian"), ("female", "male")
#: folder in the pack -> (age, origin, gender, look, what is taken: f = face, b = body). ``look`` is a key of ``skin.LOOKS``.
SKINS = {f"{a}_{o}_{g}": (a, o, g, "natural", "fb") for a in _AGES for o in _ORIGINS for g in _GENDERS}
SKINS.update({
    "young_caucasian_female2": ("young", "caucasian", "female", "natural2", "fb"),
    "young_caucasian_male2": ("young", "caucasian", "male", "natural2", "fb"),
    "toigo_light_skin_female_freckles": ("young", "caucasian", "female", "freckles", "fb"),
    "toigo_light_skin_female_ginger": ("young", "caucasian", "female", "ginger", "fb"),
    "toigo_light_skin_female_bronze": ("young", "caucasian", "female", "bronze", "fb"),
    "nyloseth_zoeyskin": ("young", "caucasian", "female", "freckles_scar", "f"),
    "saltycowdawg_genuine_caucasian_female_with_genitals": ("young", "caucasian", "female", "blush", "f"),
    "toigo_light_skin_with_natural_makeup": ("young", "caucasian", "female", "makeup_natural", "f"),
    "toigo_light_skin_with_makeup": ("young", "caucasian", "female", "makeup_blue", "f"),
    "toigo_light_skin_female_bronze_with_makeup": ("young", "caucasian", "female", "makeup_green", "f"),
    "toigo_light_skin_female_with_violet_makeup": ("young", "caucasian", "female", "makeup_violet", "f"),
    "toigo_light_skin_female_ginger_with_makeup": ("young", "caucasian", "female", "makeup_ginger", "f"),
    "cutoff3d_indian_female_skin": ("young", "south_asian", "female", "natural", "fb"),
    "cutoff3d_indian_female_enhanced": ("young", "south_asian", "female", "makeup_dark", "f"),
    "onlytheghosts_young_eurasian_female": ("young", "mixed", "female", "natural", "fb"),
    "onlytheghosts_middle_aged_eurasian_female": ("middleage", "mixed", "female", "natural", "fb"),
    "onlytheghosts_old_eurasian_female": ("old", "mixed", "female", "natural", "fb"),
    "callharvey3d_midtoned_female": ("young", "mixed", "female", "medium", "fb"),
    "skalldyrssuppe_creamy_female": ("young", "mixed", "female", "red_lips", "f"),
    "toigo_light_skin_male_freckles": ("young", "caucasian", "male", "freckles", "fb"),
    "toigo_light_skin_male_ginger": ("young", "caucasian", "male", "ginger", "fb"),
    "toigo_light_skin_male_bronze": ("young", "caucasian", "male", "bronze", "fb"),
    "toigo_light_skin_male_with_eyeliner": ("young", "caucasian", "male", "eyeliner", "f"),
    "toigo_light_skin_male_with_emo_eyes": ("young", "caucasian", "male", "makeup_dark", "f"),
    "toigo_light_skin_male_with_goth_makeup": ("young", "caucasian", "male", "makeup_goth", "f"),
    "mindfront_aksel_skin": ("young", "caucasian", "male", "black_eye", "f"),
    "ken1138_caucasian_male_tattooed_skin": ("young", "caucasian", "male", "tattoos", "fb"),
    "rehmanpolanski_skin_viking_tattoos": ("middleage", "caucasian", "male", "tattoos", "fb"),
    "jartur69_middleage_slavic_male_with_genitals_and_beard": ("middleage", "caucasian", "male", "stubble", "fb"),
    "jartur69_old_slavic_male_with_genitals_and_beard": ("old", "caucasian", "male", "beard", "fb"),
    "mindfront_skin_male_african_middleage": ("middleage", "african", "male", "natural2", "fb"),
    "onlytheghosts_old_eurasian_male": ("old", "mixed", "male", "natural", "fb"),
})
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


def plain_zones(tpl, p: np.ndarray) -> np.ndarray:
    """How much every texel (its place ``p`` on the reference shape) lies where a body is drawn plain, 0..1."""
    from app.core import body_templates as bt
    from app.core.template_fit import shape_body as sb, skin as skin_mod
    arrays, subdiv, basis = bt.load_arrays(tpl), bt.load_companion_arrays(tpl, "subdiv.npz"), bt.load_companion_arrays(tpl, "shape_basis.npz")
    v = np.asarray(arrays["V0"], dtype=np.float64)
    tips = np.zeros(len(basis["V_cage_base"]))
    tips[sb.plain_chest(basis, sb.own_masks(basis)["breast"])[0]] = 1.0
    import scipy.sparse as sp
    fine = sp.csr_matrix((subdiv["S_data"], subdiv["S_indices"], subdiv["S_indptr"]), shape=tuple(int(n) for n in subdiv["S_shape"]))
    near = v[fine @ tips > 0.5]
    tip = np.array([np.abs(near[:, 0]).mean(), near[:, 1].mean(), near[:, 2].mean()])
    x, y, z = np.abs(p[:, 0]), p[:, 1], p[:, 2]
    chest = skin_mod._step(np.linalg.norm(np.column_stack([x, y, z]) - tip, axis=1), 0.046, 0.034)
    # the groin: where the legs meet, up the front and up between the buttocks
    names = [str(b) for b in arrays["bone_names"]]
    hip = np.asarray(arrays["J0_head"])[names.index("mixamorig:LeftUpLeg")][2]
    middle = v[(np.abs(v[:, 0]) < 0.004) & (v[:, 2] > hip - 0.25) & (v[:, 2] < hip + 0.05)]
    low = float(middle[:, 2].min())
    front = np.hypot(x / 0.095, (z - low - 0.055) / 0.115)
    behind = np.hypot(x / 0.045, (z - low - 0.03) / 0.10)
    groin = skin_mod._step(np.where(y < float(np.median(middle[:, 1])), front, behind), 1.0, 0.82)
    return np.maximum(chest, groin * (z > low - 0.07))


def plain_body(colour: np.ndarray, p: np.ndarray, zone: np.ndarray, uneven: np.ndarray) -> np.ndarray:
    """``colour`` (texels, 3) with the skin around each plain zone drawn over it, weighted by nearness, and a fine grain."""
    from scipy.spatial import cKDTree
    out, inside = colour.copy(), np.flatnonzero(zone > 0.0)
    around = np.flatnonzero(zone == 0.0)
    around = around[cKDTree(p[inside[::20]]).query(p[around], distance_upper_bound=0.03)[0] < 0.03]
    # small clusters of rim texels, each its median: a hair or a freckle on the rim is no streak in the filling
    cell = np.unique(np.floor(p[around] / 0.012).astype(np.int64), axis=0, return_inverse=True)[1].ravel()
    order = np.argsort(cell)
    parts = np.split(around[order], np.flatnonzero(np.diff(cell[order])) + 1)
    places = np.array([p[k].mean(axis=0) for k in parts])
    colours = np.array([np.median(colour[k], axis=0) for k in parts])
    for part in np.array_split(inside, max(1, len(inside) // 20000)):
        away = np.linalg.norm(p[part][:, None] - places[None], axis=2)
        w = 1.0 / (away + 0.004) ** 3
        w *= away < away.min(axis=1, keepdims=True) + 0.12
        fill = (w @ colours) / w.sum(axis=1, keepdims=True) * (1.0 + 0.6 * uneven[part, None])
        out[part] += zone[part, None] * (fill - out[part])
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--assets", type=Path, nargs="+", required=True)
    parser.add_argument("--mesh", type=Path, required=True)
    parser.add_argument("--template", default="hm08_anny_frozen")
    args = parser.parse_args()
    from PIL import Image
    from scipy.ndimage import distance_transform_edt, map_coordinates
    from app.core import body_templates as bt
    from app.core.template_fit import head as head_mod, skin as skin_mod
    tpl = bt.get_template(args.template)
    size = skin_mod.SIZE
    subdiv = bt.load_companion_arrays(tpl, "subdiv.npz")
    uv, faces = mesh_uv(args.mesh)
    corners = np.full((len(bt.load_arrays(tpl)["F"]), 3, 2), np.nan)
    weights = corner_weights()
    for i, quad in enumerate(subdiv["used_v"][subdiv["quads_compact"]].tolist()):
        at = faces.get(frozenset(quad))      # none: what closes the eyes and the mouth, painted anyway
        if at is not None:
            corners[8 * i:8 * i + 8] = weights @ uv[[at[v] for v in quad]]
    tx = skin_mod._texels(tpl.id, tpl.version, size)
    rows, cols = np.divmod(tx["at"], size)
    tri, bary = skin_mod._raster(skin_mod.atlas(tpl.id), size)
    c, b = corners[tri[rows, cols]], bary[rows, cols]
    place = c[:, 0] * (1.0 - b.sum(axis=1, keepdims=True)) + c[:, 1] * b[:, :1] + c[:, 2] * b[:, 1:]
    known = np.isfinite(place).all(axis=1)
    rows, cols, place, p, uneven = rows[known], cols[known], place[known], tx["p"][known], tx["uneven"][known]
    head = np.zeros((size, size), dtype=np.float32)
    hr, hc, share, _body = head_mod._texels(tpl.id)
    head[hr, hc] = share
    share = head[rows, cols]
    zone = plain_zones(tpl, p)
    empty = np.ones((size, size), dtype=bool)
    empty[rows, cols] = False
    away, near = distance_transform_edt(empty, return_indices=True)
    view = front_view(tpl, skin_mod)
    # a patch of the thigh's front, seen from near, tells one body skin from another
    leg = np.asarray(bt.load_arrays(tpl)["J0_head"])[[str(n) for n in bt.load_arrays(tpl)["bone_names"]].index("mixamorig:LeftLeg")]
    patch = np.flatnonzero((np.abs(p[:, 0] - leg[0]) < 0.045) & (np.abs(p[:, 2] - leg[2] - 0.13) < 0.045) & (p[:, 1] < leg[1]))
    found = {}
    for path in args.assets:
        pack = zipfile.ZipFile(path)
        for name in sorted(pack.namelist()):
            parts = name.split("/")
            if len(parts) == 3 and parts[0] == "skins" and parts[1] in SKINS and name.endswith(".png") and not name.endswith(("_NRM.png", "_SPEC.png")):
                found[parts[1]] = (pack, name)
    missing = set(SKINS) - set(found)
    if missing:
        raise SystemExit(f"Not in the packs: {sorted(missing)}")
    index = {"faces": [], "bodies": []}
    for kind in index:
        (tpl.dir / kind).mkdir(exist_ok=True)
        for old in (tpl.dir / kind).glob("*.webp"):
            old.unlink()
    for source, (age, origin, gender, look, wanted) in SKINS.items():
        pack, name = found[source]
        picture = np.asarray(Image.open(io.BytesIO(pack.read(name))).convert("RGB")).astype(np.float32)
        h, w = picture.shape[:2]
        at = [(1.0 - place[:, 1]) * h - 0.5, place[:, 0] * w - 0.5]
        colour = np.column_stack([map_coordinates(picture[..., k], at, order=1, mode="nearest") for k in range(3)])
        neck = np.median(colour[(share > 0.2) & (share < 0.8)], axis=0)
        ident = f"{age}_{origin}_{gender}" + {"natural": "", "natural2": "2"}.get(look, f"_{look}")
        row = {"id": ident, "age": age, "origin": origin, "gender": gender, "look": look, "neck": [round(float(x), 1) for x in neck]}
        for kind, sign in (("faces", "f"), ("bodies", "b")):
            if sign not in wanted:
                continue
            part = colour if kind == "faces" else plain_body(colour, p, zone, uneven)
            covers = share if kind == "faces" else 1.0 - share
            image = np.zeros((size, size, 4), dtype=np.float32)
            image[rows, cols, :3] = np.where(covers[:, None] > 0.0, part, neck)
            image = image[near[0], near[1]]              # no dark edge where a texel is filtered with its neighbour
            image[away > 8, :3] = neck
            image[..., 3] = 0.0
            image[rows, cols, 3] = 255.0 * covers
            file = tpl.dir / kind / f"{ident}.webp"
            Image.fromarray(np.clip(np.rint(image[::-1]), 0, 255).astype(np.uint8), "RGBA").save(
                file, quality=88 if kind == "faces" else 80, method=6, exact=True)
            thumb = tpl.dir / kind / f"{ident}.thumb.webp"
            if kind == "bodies":
                swatch(p[patch], part[patch], leg).save(thumb, quality=85)
            index[kind].append(row)
            print(kind, ident, file.stat().st_size // 1024, "KB", flush=True)
    for kind, rows_of in index.items():
        (tpl.dir / kind / f"{kind}.json").write_text(json.dumps(
            {"source": "MakeHuman system assets, Skins 01 and Skins 02, CC0 1.0", kind: rows_of}, indent=1) + "\n")
    skin_mod._catalogue.cache_clear()
    for row in index["faces"]:
        atlas = skin_mod.albedo({"face": row["id"]}, tpl.id, base=np.asarray(row["neck"]) / 255.0)[::-1]
        view(atlas).save(tpl.dir / "faces" / f"{row['id']}.thumb.webp", quality=85)


def front_view(tpl, skin_mod, high: int = 192):
    """A function that draws the head from the front with an atlas (row 0 at the bottom), without light."""
    from PIL import Image
    from app.core import body_templates as bt
    arrays = bt.load_arrays(tpl)
    v, f = np.asarray(arrays["V0"], dtype=np.float64), np.asarray(arrays["F"], dtype=np.int64)
    top, tall = float(v[:, 2].max()) + 0.012, 0.29
    side = tall * 2                                    # drawn twice as large, then halved: smooth edges
    big = 4 * high
    mid = v[f].mean(axis=1)
    keep = np.flatnonzero((mid[:, 2] > top - tall - 0.05) & (np.abs(mid[:, 0]) < 0.12))
    keep = keep[np.argsort(-mid[keep, 1])]             # the nearest last: it is drawn over the others
    screen = np.stack([(v[f[keep]][..., 0] + 0.5 * side) / side, (v[f[keep]][..., 2] - (top - side)) / side], axis=-1)
    tri, bary = skin_mod._raster(screen, big)
    uv = np.asarray(skin_mod.atlas(tpl.id))[keep]
    seen = tri >= 0
    t, b = uv[tri[seen]], bary[seen]
    at = np.clip(((t[:, 0] * (1.0 - b.sum(axis=1, keepdims=True)) + t[:, 1] * b[:, :1] + t[:, 2] * b[:, 1:]) * skin_mod.SIZE).astype(int),
                 0, skin_mod.SIZE - 1)

    def draw(atlas: np.ndarray):
        out = np.zeros((big, big, 4), dtype=np.uint8)
        out[seen, :3], out[seen, 3] = atlas[at[:, 1], at[:, 0]], 255
        wide = int(0.80 * big / 2)
        out = out[::-1][:big // 2, (big - wide) // 2:(big + wide) // 2]
        return Image.fromarray(out, "RGBA").resize((wide * high * 2 // big, high), Image.Resampling.LANCZOS)
    return draw


def swatch(p: np.ndarray, colour: np.ndarray, leg: np.ndarray, side: int = 96):
    """A square patch of skin from the front, no hole in it."""
    from PIL import Image
    from scipy.interpolate import griddata
    axis = (np.arange(side) + 0.5) / side * 0.08 - 0.04
    x, z = np.meshgrid(leg[0] + axis, leg[2] + 0.13 - axis)
    out = griddata(p[:, [0, 2]], colour, (x, z), method="nearest")
    return Image.fromarray(np.clip(np.rint(out), 0, 255).astype(np.uint8))


if __name__ == "__main__":
    main()
