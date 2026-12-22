"""Models of moving props (Paket 6): a screen with its pictures, a hologram.

Pure numpy and Pillow, no Blender and no image backend, deterministic. Frame of
the model as for signs: front +z, floor y = 0, centred in x and z. What moves is
NOT in the file: the client drives the materials ``screen_panel``,
``screen_ticker`` and ``holo`` from the payload field ``motion``
(``motion_math``). A renderer that does not know the field shows the still
state: the first picture, a standing hologram.
"""
from __future__ import annotations

import io
import json
import math
from typing import Any, Dict, List, Tuple

import numpy as np

from app.core import sign_font, sign_mesh

DEPTH_M = 0.12
#: Longest edge of one picture in the atlas.
FRAME_PX = 512
#: Height of the ticker's band, as a share of the picture.
TICKER_SHARE = 0.18
TICKER_PX = 64
TICKER_MAX_PX = 8192
SCREEN_STRENGTH = 1.2
HOLO_STRENGTH = 1.4
#: The mean colour of a dim picture is lifted at most this much for its light.
LIGHT_LIFT = 4.0
_LETTER_GAP = 0.25


def frame_px(size_m: List[float]) -> Tuple[int, int]:
    """Pixels of one picture: the longest edge FRAME_PX, the other in proportion (even, at least 16)."""
    w, h = size_m
    scale = FRAME_PX / max(w, h)
    return tuple(max(16, 2 * round(v * scale / 2)) for v in (w, h))


def _rgb(colour: str) -> Tuple[int, int, int]:
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def _stroke(draw, points, colour, width: float) -> None:
    pts = [(float(x), float(y)) for x, y in points]
    draw.line(pts, fill=colour, width=max(1, round(width)), joint="curve")
    r = width / 2
    for x, y in (pts[0], pts[-1]):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=colour)


def draw_board(board: Dict[str, Any], size_m: List[float]):
    """A text / glyph picture, in the letters of the neon signs."""
    from PIL import Image, ImageDraw
    w, h = frame_px(size_m)
    image = Image.new("RGB", (2 * w, 2 * h), _rgb(board["back_color"]))
    plan = sign_mesh.layout({**board, "form": "band", "size_m": size_m, "mount": "wall"})
    draw, scale = ImageDraw.Draw(image), 2 * w / size_m[0]
    width = 0.11 * (plan["cell_m"] or 0.4 * min(size_m)) * scale
    for item in plan["items"]:
        for stroke in item["strokes"]:
            _stroke(draw, [(w + x * scale, 2 * h - y * scale) for x, y in stroke],
                    _rgb(board["colors"][item["colour"]]), width)
    return image.resize((w, h), Image.LANCZOS)


def fit_picture(data: bytes, size_m: List[float]):
    """A stored picture cut to the screen's shape around its centre."""
    from PIL import Image, ImageOps
    with Image.open(io.BytesIO(data)) as raw:
        return ImageOps.fit(ImageOps.exif_transpose(raw).convert("RGB"), frame_px(size_m), Image.LANCZOS)


def draw_ticker(ticker: Dict[str, Any]):
    """The endless strip: the text once, with a gap before it starts again."""
    from PIL import Image, ImageDraw
    cell = TICKER_PX * 0.62
    advances = [sign_font.strokes(c, "tube") for c in ticker["text"]]
    length = sum(a for a, _ in advances) + sign_font.GAP * len(advances) + 2.0
    width = max(16, round(length * cell))
    image = Image.new("RGB", (width, TICKER_PX), _rgb(ticker["back_color"]))
    draw, x, top = ImageDraw.Draw(image), 1.0, (TICKER_PX + cell) / 2
    for advance, strokes in advances:
        for stroke in strokes:
            _stroke(draw, [((x + px) * cell, top - py * cell) for px, py in stroke], _rgb(ticker["color"]), 0.12 * cell)
        x += advance + sign_font.GAP
    return image


def light_colour(image) -> str:
    """The mean LINEAR colour of a picture, lifted to full brightness by at most LIGHT_LIFT."""
    c = np.asarray(image, float).reshape(-1, 3) / 255
    mean = np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4).mean(0)
    mean = mean * min(LIGHT_LIFT, 1 / max(float(mean.max()), 1e-6))
    back = np.where(mean <= .0031308, mean * 12.92, 1.055 * mean ** (1 / 2.4) - .055)
    return "#" + "".join(f"{min(255, max(0, round(float(v) * 255))):02x}" for v in back)


def _png(image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()


def _emissive(name: str, strength: float, texture: int = -1, colour=(1.0, 1.0, 1.0), alpha: float = 1.0) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "name": name, "emissiveFactor": [round(float(c), 5) for c in colour],
        "pbrMetallicRoughness": {"baseColorFactor": [0.02, 0.02, 0.02, 1.0], "metallicFactor": 0.0, "roughnessFactor": 0.4},
        "extensions": {"KHR_materials_emissive_strength": {"emissiveStrength": strength}}}
    if texture >= 0:
        out["emissiveTexture"] = {"index": texture}
    if alpha < 1:
        out["alphaMode"], out["doubleSided"] = "BLEND", True
        out["pbrMetallicRoughness"]["baseColorFactor"] = [*(round(float(c), 5) for c in colour), alpha]
    return out


def _pack(name: str, parts: List[Dict[str, Any]], images: List[bytes]) -> bytes:
    """One node, one primitive per part ``{p, n, f, uv?, material}``."""
    from app.core.glb_mesh import pack_glb
    binary, views, accessors, primitives = bytearray(), [], [], []

    def view(data: bytes, target: int = 0) -> int:
        while len(binary) % 4:
            binary.append(0)
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(data), **({"target": target} if target else {})})
        binary.extend(data)
        return len(views) - 1

    def accessor(arr, ctype: int, kind: str, target: int, bounds: bool = False) -> int:
        entry = {"bufferView": view(arr.tobytes(), target), "componentType": ctype, "count": int(len(arr)), "type": kind}
        if bounds:
            entry["min"], entry["max"] = arr.min(0).tolist(), arr.max(0).tolist()
        accessors.append(entry)
        return len(accessors) - 1

    for i, part in enumerate(parts):
        attributes = {"POSITION": accessor(np.ascontiguousarray(part["p"], "<f4"), 5126, "VEC3", 34962, True),
                      "NORMAL": accessor(np.ascontiguousarray(part["n"], "<f4"), 5126, "VEC3", 34962)}
        if "uv" in part:
            attributes["TEXCOORD_0"] = accessor(np.ascontiguousarray(part["uv"], "<f4"), 5126, "VEC2", 34962)
        primitives.append({"attributes": attributes, "material": i, "mode": 4, "indices": accessor(
            np.ascontiguousarray(np.asarray(part["f"]).reshape(-1), "<u4"), 5125, "SCALAR", 34963)})
    gltf: Dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "anima motion_mesh"}, "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"name": name, "mesh": 0}], "meshes": [{"name": name, "primitives": primitives}],
        "materials": [part["material"] for part in parts], "extensionsUsed": ["KHR_materials_emissive_strength"]}
    if images:
        gltf["images"] = [{"bufferView": view(data), "mimeType": "image/png"} for data in images]
        gltf["textures"] = [{"source": i} for i in range(len(images))]
    gltf.update(bufferViews=views, accessors=accessors, buffers=[{"byteLength": len(binary)}])
    return pack_glb(gltf, bytes(binary))


def _solids(mesh, spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for name in sorted(mesh.parts):
        p, n, f, base = [], [], [], 0
        for a, b, c in mesh.parts[name]:
            p.append(a)
            n.append(b)
            f.append(c + base)
            base += len(a)
        out.append({"p": np.concatenate(p), "n": np.concatenate(n), "f": np.concatenate(f),
                    "material": sign_mesh._material(name, spec)})
    return out


def _quad(x0, x1, y0, y1, z, u1: float, v1: float) -> Dict[str, Any]:
    return {"p": [[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]], "n": [[0, 0, 1]] * 4, "f": [[0, 1, 2], [0, 2, 3]],
            "uv": [[0, v1], [u1, v1], [u1, 0], [0, 0]]}


def build_screen(spec: Dict[str, Any], pictures: List[Any]) -> Dict[str, Any]:
    """``{full, low, dims, light, colors, ticker_run_m}``. The pictures stand in ONE
    column, the first on top; the panel's UVs cover the first of them."""
    from PIL import Image
    w, h = spec["size_m"]
    low = sign_mesh.STAND_SHARE * h if spec["mount"] != "wall" else 0.0
    total, half = h + low, DEPTH_M / 2
    mesh = sign_mesh._Mesh()
    mesh.box("neon_back", (-w / 2, low, -half), (w / 2, total, half - 0.004))
    if low:
        for x in (-0.38 * w, 0.38 * w):
            leg = min(0.12, 0.06 * w + 0.02) / 2
            mesh.box("neon_metal", (x - leg, 0, -half), (x + leg, low, half - 0.004))
    fw, fh = pictures[0].size
    atlas = Image.new("RGB", (fw, fh * len(pictures)))
    for i, picture in enumerate(pictures):
        atlas.paste(picture, (0, i * fh))
    lip = 0.02 * min(w, h)
    parts = _solids(mesh, {"back_color": spec["back_color"], "colors": ["#000000"]})
    parts.append({**_quad(-w / 2 + lip, w / 2 - lip, low + lip, total - lip, half, 1.0, 1 / len(pictures)),
                  "material": _emissive("screen_panel", SCREEN_STRENGTH, 0)})
    images, run = [_png(atlas)], 0.0
    if spec["mode"] == "ticker":
        strip = draw_ticker(spec["ticker"])
        band = TICKER_SHARE * h
        run = strip.size[0] * band / TICKER_PX
        parts.append({**_quad(-w / 2 + lip, w / 2 - lip, low + lip, low + lip + band, half + 0.002, (w - 2 * lip) / run, 1.0),
                      "material": _emissive("screen_ticker", SCREEN_STRENGTH, 1)})
        images.append(_png(strip))
    glb = _pack("screen", parts, images)
    long = max(w, h)
    colors = [light_colour(p) for p in pictures]
    light = {"color": colors[0], "intensity": round(min(8.0, 2 + 1.5 * math.sqrt(w * h)), 1),
             "range_m": round(min(16.0, max(4.0, 3 + 2 * long)), 1), "flicker": "none", "when": "always", "glow_m": 0,
             "points": [[u, round((low + v * h) / total, 3), 2.0] for u in (.25, .75) for v in (.25, .75)]}
    # A screen is a flat board: its far tier is the same model.
    return {"full": glb, "low": glb, "light": light, "colors": colors, "ticker_run_m": round(run, 4),
            "dims": {"width_m": round(w, 3), "height_m": round(total, 3), "depth_m": round(DEPTH_M, 3)}}


def _drawn(spec: Dict[str, Any], coarse: bool):
    """The tubes of a hologram's text or glyph."""
    source, (w, h) = spec["source"], spec["size_m"]
    board = {"text": source.get("text", ""), "glyphs": [source["glyph"]] if "glyph" in source else [], "colors": [spec["color"]],
             "style": "tube", "form": "band", "size_m": [w, h], "mount": "wall"}
    plan = sign_mesh.layout(board)
    r, mesh = 1.4 * sign_mesh.tube_radius(plan["cell_m"], min(w, h)), sign_mesh._Mesh()
    for item in plan["items"]:
        for stroke in item["strokes"]:
            for pts, closed in sign_mesh._split(stroke, coarse):
                mesh.add("holo", *sign_mesh._tube(pts, closed, r, 3 if coarse else 6, not coarse))
    p, n, f, base = [], [], [], 0
    for a, b, c in mesh.parts["holo"]:
        p.append(a)
        n.append(b)
        f.append(c + base)
        base += len(a)
    return np.concatenate(p), np.concatenate(n), np.concatenate(f)


def _silhouette(source: Tuple[bytes, Any], spec: Dict[str, Any]):
    """A library model ``(glb, orientation fix)`` as a hologram: its triangles,
    fitted into the size, standing centred on the floor."""
    from app.core.glb_mesh import world_triangles
    from app.core.room_recipe import _rot_matrix
    p, f = world_triangles(source[0])
    p, f = np.asarray(p, float) @ np.array(_rot_matrix(source[1])).T, np.asarray(f, int).reshape(-1, 3)
    lo, hi = p.min(0), p.max(0)
    extent = np.maximum(hi - lo, 1e-6)
    p = (p - [(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2]) * min(spec["size_m"][0] / max(extent[0], extent[2]),
                                                                      spec["size_m"][1] / extent[1])
    face = np.cross(p[f[:, 1]] - p[f[:, 0]], p[f[:, 2]] - p[f[:, 0]])
    n = np.zeros_like(p)
    for k in range(3):
        np.add.at(n, f[:, k], face)
    return p, n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12), f


def build_hologram(spec: Dict[str, Any], models: Dict[str, Any]) -> Dict[str, Any]:
    """``{full, low, dims, light}``; ``models`` = the tiers of a source prop, ``(glb, orientation fix)`` each."""
    rgb, tiers, box = sign_mesh._linear(spec["color"]), {}, None
    for tier in ("full", "low"):
        p, n, f = (_silhouette(models[tier], spec) if "prop_id" in spec["source"] else _drawn(spec, tier == "low"))
        box = (p.min(0), p.max(0)) if box is None else box
        # Both tiers in ONE box: the client scales by it.
        lo, hi = p.min(0), p.max(0)
        p = box[0] + (p - lo) * ((box[1] - box[0]) / np.maximum(hi - lo, 1e-9))
        tiers[tier] = _pack("hologram", [{"p": p - [0, box[0][1], 0], "n": n, "f": f,
                                         "material": _emissive("holo", HOLO_STRENGTH, colour=rgb, alpha=0.35)}], [])
    size = box[1] - box[0]
    w, h = spec["size_m"]
    light = {"color": spec["color"], "intensity": round(min(5.0, 1 + math.sqrt(w * h)), 1),
             "range_m": round(min(12.0, max(3.0, 2 + 2 * max(w, h))), 1), "flicker": "none", "when": "always", "glow_m": 0,
             "points": [[.5, .5, .5]]}
    return {**tiers, "light": light,
            "dims": {k: round(max(float(v), 0.01), 3) for k, v in zip(("width_m", "height_m", "depth_m"), size)}}


def fingerprint(spec: Dict[str, Any]) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
