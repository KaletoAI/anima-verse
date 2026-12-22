"""Server-written building models (Paket 5 stage 3): the GLB writer for hull
parts, the rough box hull of a backdrop building and what every tier shares
(skirt, bounds keepers). Pure numpy, no Blender, deterministic.

Frame of the model: front +z, ground y = 0, the placement's point at x = z = 0.
"""
import math
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.core.hull_mesh import Part, PartBuilder, _normal, offset_ring
from app.core.hull_util import tone_to_linear
from app.core.scene_recipe import _ring_ccw

#: How deep a building reaches into the ground, so a slope opens no gap under it.
SKIRT_M = 1.0
ROOF_SLAB_M = 0.25
PARAPET_M = 1.05
_WINDOW = {"bay": 2.6, "w": 1.3, "h": 1.45, "sill": .9}


def triangles(points: List[List[float]]) -> List[Tuple[int, int, int]]:
    """One planar face as triangles, keeping its winding (ear clipping)."""
    if len(points) == 3:
        return [(0, 1, 2)]
    normal = _normal(points)
    axis = max(range(3), key=lambda i: abs(normal[i]))
    a, b = [(1, 2), (2, 0), (0, 1)][axis]
    flat = [(p[a], p[b]) for p in points]
    sign = 1 if normal[axis] > 0 else -1

    def cross(o, p, q):
        return sign * ((p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0]))
    rest, out = list(range(len(points))), []
    while len(rest) > 3:
        for k, i in enumerate(rest):
            before, after = rest[k - 1], rest[(k + 1) % len(rest)]
            o, p, q = flat[before], flat[i], flat[after]
            if cross(o, p, q) <= 1e-12:
                continue
            if any(cross(o, p, flat[j]) >= 0 and cross(p, q, flat[j]) >= 0 and cross(q, o, flat[j]) >= 0
                   for j in rest if j not in (before, i, after)):
                continue
            out.append((before, i, after))
            rest.pop(k)
            break
        else:  # collinear remainder
            rest.pop(1)
    return out + [tuple(rest)]


def pack(parts: List[Part], materials: Dict[str, Dict[str, Any]], *, name: str = "building") -> bytes:
    """One node per material (``<name>_<material>``), flat normals, linear vertex
    colours, window cells in TEXCOORD_1. ``materials[m]`` = {color (linear),
    roughness, metallic?, alpha?, texture?, normal?, orm? (file paths)}."""
    from app.core.glb_mesh import pack_glb
    from app.core.hull_model import GLOW_MATERIALS
    from app.core.hull_walls import WINDOW_CELL_NONE, WINDOW_CELLS
    merged: Dict[str, Dict[str, list]] = {}
    for part in parts:
        mesh = merged.setdefault(part["material"], {"p": [], "n": [], "uv": [], "c": [], "cell": [], "f": []})
        cell = (int(part.get("window_cell", WINDOW_CELL_NONE)) + .5) / WINDOW_CELLS
        tint = part.get("tint") or (1.0, 1.0, 1.0)
        for face, uvs in zip(part["faces"], part["uvs"]):
            points = [part["vertices"][i] for i in face]
            normal = np.asarray(_normal(points), float)
            normal = normal / np.linalg.norm(normal)
            base = len(mesh["p"])
            mesh["p"] += points
            mesh["n"] += [normal] * len(points)
            mesh["uv"] += [[u, 1 - v] for u, v in uvs]
            mesh["c"] += [[*tint, 1.0]] * len(points)
            mesh["cell"] += [[cell, .5]] * len(points)
            mesh["f"] += [[base + i for i in t] for t in triangles(points)]
    binary, views, accessors = bytearray(), [], []
    out_materials, meshes, nodes, images, textures = [], [], [], [], []

    def view(raw: bytes, target: Optional[int] = None) -> int:
        binary.extend(b"\0" * (-len(binary) % 4))
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(raw), **({"target": target} if target else {})})
        binary.extend(raw)
        return len(views) - 1

    def accessor(rows, dtype, ctype, kind, target, **extra) -> int:
        array = np.ascontiguousarray(rows, dtype)
        entry = {"bufferView": view(array.tobytes(), target), "componentType": ctype, "count": len(array), "type": kind, **extra}
        if kind == "VEC3" and extra.get("minmax"):
            entry["min"], entry["max"] = array.min(0).tolist(), array.max(0).tolist()
        entry.pop("minmax", None)
        accessors.append(entry)
        return len(accessors) - 1

    def texture(path: str) -> Dict[str, int]:
        with open(path, "rb") as file:
            raw = file.read()
        images.append({"bufferView": view(raw), "mimeType": "image/png" if raw[:4] == b"\x89PNG" else "image/jpeg"})
        textures.append({"source": len(images) - 1})
        return {"index": len(textures) - 1}

    for key in sorted(merged):
        mesh, spec = merged[key], materials[key]
        alpha = float(spec.get("alpha", 1.0))
        pbr: Dict[str, Any] = {"baseColorFactor": [*spec["color"], alpha], "metallicFactor": spec.get("metallic", 0.0),
                               "roughnessFactor": spec.get("roughness", .8)}
        entry: Dict[str, Any] = {"name": key, "pbrMetallicRoughness": pbr, "doubleSided": bool(spec.get("double"))}
        if alpha < 1:
            entry["alphaMode"] = "BLEND"
        if spec.get("texture"):
            pbr["baseColorTexture"] = texture(spec["texture"])
        if spec.get("normal"):
            entry["normalTexture"] = texture(spec["normal"])
        if spec.get("orm"):
            pbr.update(metallicRoughnessTexture=texture(spec["orm"]), metallicFactor=1.0, roughnessFactor=1.0)
        out_materials.append(entry)
        attributes = {"POSITION": accessor(mesh["p"], "<f4", 5126, "VEC3", 34962, minmax=True),
                      "NORMAL": accessor(mesh["n"], "<f4", 5126, "VEC3", 34962),
                      "TEXCOORD_0": accessor(mesh["uv"], "<f4", 5126, "VEC2", 34962)}
        if key in GLOW_MATERIALS:
            attributes["TEXCOORD_1"] = accessor(mesh["cell"], "<f4", 5126, "VEC2", 34962)
        attributes["COLOR_0"] = accessor(mesh["c"], "<f4", 5126, "VEC4", 34962)
        indices = accessor(np.asarray(mesh["f"]).reshape(-1), "<u4", 5125, "SCALAR", 34963)
        meshes.append({"name": f"{name}_{key}", "primitives": [
            {"attributes": attributes, "indices": indices, "material": len(out_materials) - 1, "mode": 4}]})
        nodes.append({"name": f"{name}_{key}", "mesh": len(meshes) - 1})
    binary.extend(b"\0" * (-len(binary) % 4))
    gltf: Dict[str, Any] = {"asset": {"version": "2.0", "generator": "anima building_mesh"}, "scene": 0,
                            "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes, "meshes": meshes,
                            "materials": out_materials, "bufferViews": views, "accessors": accessors,
                            "buffers": [{"byteLength": len(binary)}]}
    if images:
        gltf.update(images=images, textures=textures, samplers=[{}])
    return pack_glb(gltf, bytes(binary))


def extents(points) -> Tuple[float, float, float, float]:
    """(half width, half depth, floor, top): the box symmetric about the
    placement's point — clients centre a model by its box."""
    return (max(abs(p[0]) for p in points), max(abs(p[2]) for p in points),
            min(p[1] for p in points), max(p[1] for p in points))


def keepers(box: Tuple[float, float, float, float], material: str) -> List[Part]:
    """Two thumbnail-sized triangles at opposite corners that pin a tier's box."""
    hx, hz, floor, top = box
    out = []
    for sign, y in ((1, floor), (-1, top)):
        x, z, up = sign * hx, sign * hz, .02 if y == floor else -.02
        builder = PartBuilder("keeper", material)
        builder.poly([[x, y, z], [x - sign * .02, y, z], [x, y + up, z - sign * .02]])
        out.append(builder.part())
    return out


def skirt(ring: List[List[float]], material: str) -> List[Part]:
    """The outer walls continued into the ground."""
    builder = PartBuilder("skirt", material, uv_size_m=2.0)
    ccw = _ring_ccw(ring)
    for i, a in enumerate(ring):
        b = ring[(i + 1) % len(ring)]
        if math.dist(a, b) > 1e-6:
            _wall(builder, a, b, ccw, -SKIRT_M, 0.0)
    return [builder.part()]


def _wall(builder: PartBuilder, a, b, ccw: bool, y0: float, y1: float) -> None:
    points = [[a[0], y0, a[1]], [b[0], y0, b[1]], [b[0], y1, b[1]], [a[0], y1, a[1]]]
    outward = (b[1] - a[1], -(b[0] - a[0])) if ccw else (-(b[1] - a[1]), b[0] - a[0])
    normal = _normal(points)
    builder.poly(points if normal[0] * outward[0] + normal[2] * outward[1] > 0 else points[::-1])


@lru_cache(maxsize=64)
def _average(path: str, _stamp: float) -> Tuple[float, float, float]:
    from PIL import Image
    with Image.open(path) as image:
        pixel = image.convert("RGB").resize((1, 1), Image.BOX).getpixel((0, 0))
    return tuple(tone_to_linear("#%02x%02x%02x" % pixel))


def surface_tone(kind: str, fallback: str) -> List[float]:
    """The mean colour of a surface texture, linear — what its wall looks like from afar."""
    from app.core import surface_textures
    source = surface_textures.base_texture_file(kind) if kind else None
    if source and source.is_file():
        return list(_average(str(source), source.stat().st_mtime))
    return tone_to_linear(fallback)


def rough_hull(ring: List[List[float]], storeys: int, storey_m: float, style: Dict[str, Any],
               overrides: Dict[str, Any], door_edge: Optional[int]) -> Tuple[List[Part], Dict[str, Dict[str, Any]]]:
    """The box hull a backdrop building stands with until Blender has built the
    full one: walls, a grid of windows with their night cells, door, shop panes,
    flat roof. ``ring`` is the outer face of the walls."""
    from app.core.hull_model import FALLBACK_TONES
    from app.core.hull_walls import window_cell
    slots, ccw = style["materials"], _ring_ccw(ring)
    party = set(overrides.get("party_edges") or [])
    top = storeys * storey_m + ROOF_SLAB_M
    crown = top + (PARAPET_M if (style.get("roof") or {}).get("parapet") else 0)
    walls = PartBuilder("wall", "wall", uv_size_m=2.0)
    parts = [walls.part()]
    dark = PartBuilder("door", "interior")
    for i, a in enumerate(ring):
        b = ring[(i + 1) % len(ring)]
        length = math.dist(a, b)
        if length < 1e-6:
            continue
        _wall(walls, a, b, ccw, -SKIRT_M, crown)
        if i in party:
            continue
        u = [(b[k] - a[k]) / length for k in (0, 1)]
        n = (u[1], -u[0]) if ccw else (-u[1], u[0])

        def pane(builder, s0, s1, y0, y1, off=.03):
            p = [[a[k] + u[k] * s + n[k] * off for k in (0, 1)] for s in (s0, s1)]
            _wall(builder, p[0], p[1], ccw, y0, y1)
        middle = length / 2
        if i == door_edge:
            pane(dark, middle - .55, middle + .55, 0, 2.15, .04)
        for level in range(storeys):
            shop = level == 0 and overrides.get("shopfront")
            bay, w = (3.2, 2.6) if shop else (_WINDOW["bay"], _WINDOW["w"])
            y0, y1 = (.45, 2.3) if shop else (_WINDOW["sill"], _WINDOW["sill"] + _WINDOW["h"])
            count = max(0, int((length - .6) // bay))
            for k in range(count):
                s = middle + (k - (count - 1) / 2) * bay
                if level == 0 and i == door_edge and abs(s - middle) < w / 2 + .75:
                    continue
                glass = PartBuilder("window", "glass")
                pane(glass, s - w / 2, s + w / 2, level * storey_m + y0, level * storey_m + y1)
                parts.append({**glass.part(), "window_cell": window_cell(level, i, k, True)})
    roof = PartBuilder("roof", "roof", uv_size_m=2.0)
    flat = [[x, top, z] for x, z in ring]
    roof.poly(flat if _normal(flat)[1] > 0 else flat[::-1])
    parts += [p for p in (dark.part(), roof.part()) if p["faces"]]
    tint = tone_to_linear(overrides.get("tint") or "#ffffff")
    wall = [c * t for c, t in zip(surface_tone(slots["wall"], FALLBACK_TONES["wall"]), tint)]
    materials = {"wall": {"color": wall, "roughness": .85, "double": crown > top},
                 "roof": {"color": surface_tone(slots["roof"], FALLBACK_TONES["roof"]), "roughness": .9},
                 "glass": {"color": tone_to_linear(style["palette"]["glass"]), "roughness": .1},
                 "interior": {"color": tone_to_linear(style["palette"]["interior"]), "roughness": .8}}
    return parts, materials


def inset(ring: List[List[float]], distance: float) -> List[List[float]]:
    return offset_ring(ring, _ring_ccw(ring), -distance)


def inset_edges(ring: List[List[float]], distances: List[float]) -> List[List[float]]:
    """Every edge moved inwards by its own distance; the edges keep their numbers."""
    sign = -1 if _ring_ccw(ring) else 1
    lines = []
    for i, a in enumerate(ring):
        b = ring[(i + 1) % len(ring)]
        length = math.dist(a, b)
        u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        lines.append((u, (sign * u[1], -sign * u[0]), distances[i]))
    out = []
    for i, p in enumerate(ring):
        (u, n, d), (_v, m, e) = lines[i - 1], lines[i]
        cross = n[0] * m[1] - n[1] * m[0]
        if abs(cross) < 1e-6:  # one flush wall split in two
            d = min(d, e)
            out.append([round(p[k] + n[k] * d, 4) for k in (0, 1)])
        else:
            out.append([round(p[0] + (d * m[1] - e * n[1]) / cross, 4), round(p[1] + (e * n[0] - d * m[0]) / cross, 4)])
    return out
