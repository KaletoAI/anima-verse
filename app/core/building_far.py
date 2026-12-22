"""The distance models of a backdrop building (Paket 5 stage 4), derived from its
low tier: ``low`` without relief maps, and ``far`` — the same walls and the same
windows with their night cells in two untextured materials. Pure numpy.
"""
import hashlib
import io
from typing import Any, Dict, List, Tuple

import numpy as np

from app.core.glb_mesh import _parse, _vertex_colors, accessor_array, pack_glb
from app.core.hull_util import tone_to_linear

#: Parts nobody sees from afar: every fitting and the ironmongery of the doors.
_SKIP = ("fit_", "hardware")
FACADE = "facade"
GLASS = "glass"

_means: Dict[str, Tuple[float, float, float]] = {}


def _image(parsed: dict, texture: int) -> bytes:
    gltf = parsed["gltf"]
    view = gltf["bufferViews"][gltf["images"][gltf["textures"][texture]["source"]]["bufferView"]]
    start = view.get("byteOffset", 0)
    return bytes(parsed["bin"][start:start + view["byteLength"]])


def _mean(raw: bytes) -> Tuple[float, float, float]:
    """The mean colour of a texture, linear."""
    key = hashlib.sha256(raw).hexdigest()
    if key not in _means:
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as image:
            pixel = image.convert("RGB").resize((1, 1), Image.BOX).getpixel((0, 0))
        _means[key] = tuple(tone_to_linear("#%02x%02x%02x" % pixel))
    return _means[key]


class _Writer:
    def __init__(self) -> None:
        self.binary, self.views, self.accessors = bytearray(), [], []

    def view(self, raw: bytes, target: int = 0) -> int:
        self.binary.extend(b"\0" * (-len(self.binary) % 4))
        self.views.append({"buffer": 0, "byteOffset": len(self.binary), "byteLength": len(raw),
                           **({"target": target} if target else {})})
        self.binary.extend(raw)
        return len(self.views) - 1

    def accessor(self, array: np.ndarray, kind: str, *, index: bool = False, bounds: bool = False) -> int:
        array = np.ascontiguousarray(array, "<u4" if index else "<f4")
        entry: Dict[str, Any] = {"bufferView": self.view(array.tobytes(), 34963 if index else 34962),
                                 "componentType": 5125 if index else 5126, "count": len(array), "type": kind}
        if bounds:
            entry["min"], entry["max"] = array.min(0).tolist(), array.max(0).tolist()
        self.accessors.append(entry)
        return len(self.accessors) - 1

    def glb(self, gltf: Dict[str, Any]) -> bytes:
        self.binary.extend(b"\0" * (-len(self.binary) % 4))
        return pack_glb({**gltf, "bufferViews": self.views, "accessors": self.accessors,
                         "buffers": [{"byteLength": len(self.binary)}]}, bytes(self.binary))


def without_relief(glb: bytes) -> bytes:
    """The model with its colour textures only: from 60 m a normal or roughness
    map shows nothing and is two thirds of the file. No map, no change."""
    parsed = _parse(glb, "Building")
    gltf, out = parsed["gltf"], _Writer()
    materials: List[Dict[str, Any]] = []
    kept: Dict[int, int] = {}  # texture -> new index
    changed = False
    for source in gltf.get("materials") or []:
        entry = {k: v for k, v in source.items() if k not in ("normalTexture", "occlusionTexture")}
        pbr = dict(entry.get("pbrMetallicRoughness") or {})
        if pbr.pop("metallicRoughnessTexture", None) is not None:
            pbr.update(metallicFactor=0.0, roughnessFactor=.85)
            changed = True
        changed = changed or len(entry) != len(source)
        base = pbr.get("baseColorTexture")
        if base:
            pbr["baseColorTexture"] = {**base, "index": kept.setdefault(base["index"], len(kept))}
        entry["pbrMetallicRoughness"] = pbr
        materials.append(entry)
    if not changed:
        return glb
    moved: Dict[int, int] = {}
    accessors = []
    for source in gltf["accessors"]:
        entry = dict(source)
        old = entry["bufferView"]
        if old not in moved:
            view = gltf["bufferViews"][old]
            start = view.get("byteOffset", 0)
            moved[old] = out.view(bytes(parsed["bin"][start:start + view["byteLength"]]), view.get("target", 0))
            if view.get("byteStride"):
                out.views[-1]["byteStride"] = view["byteStride"]
        entry["bufferView"] = moved[old]
        accessors.append(entry)
    out.accessors = accessors
    images, textures = [], []
    for texture in kept:  # in the order of their new index
        source = gltf["textures"][texture]
        images.append({"bufferView": out.view(_image(parsed, texture)),
                       "mimeType": gltf["images"][source["source"]].get("mimeType", "image/png")})
        textures.append({**source, "source": len(images) - 1})
    rest = {k: v for k, v in gltf.items() if k not in ("images", "textures", "bufferViews", "accessors", "buffers", "materials")}
    return out.glb({**rest, "materials": materials, **({"images": images, "textures": textures} if images else {})})


def far(glb: bytes) -> bytes:
    """Walls, roof and window glass of the low tier in two materials: textures
    and base colours become vertex colours, the glass keeps its window cells."""
    from app.core.hull_model import GLOW_MATERIALS
    parsed = _parse(glb, "Building")
    gltf = parsed["gltf"]
    groups: Dict[str, List[Tuple[np.ndarray, ...]]] = {FACADE: [], GLASS: []}
    for node in gltf["nodes"]:
        if any(k in node for k in ("matrix", "rotation", "scale", "translation")):
            raise ValueError("the building model has a transformed node")
        if "mesh" not in node:
            continue
        for primitive in gltf["meshes"][node["mesh"]]["primitives"]:
            material = gltf["materials"][primitive["material"]]
            name = str(material.get("name") or "")
            if name.startswith(_SKIP):
                continue
            attributes = primitive["attributes"]
            points = accessor_array(parsed, attributes["POSITION"]).astype(float)
            pbr = material.get("pbrMetallicRoughness") or {}
            tone = np.asarray((pbr.get("baseColorFactor") or [1, 1, 1, 1])[:3], float)
            if pbr.get("baseColorTexture"):
                tone = tone * _mean(_image(parsed, pbr["baseColorTexture"]["index"]))
            colours = _vertex_colors(parsed, primitive, len(points))
            colours = np.ones((len(points), 4)) if colours is None else np.asarray(colours, float)
            colours = np.concatenate([colours[:, :3] * tone, np.ones((len(points), 1))], 1)
            cells = (accessor_array(parsed, attributes["TEXCOORD_1"]).astype(float)
                     if name in GLOW_MATERIALS and "TEXCOORD_1" in attributes else None)
            groups[GLASS if cells is not None else FACADE].append((
                points, accessor_array(parsed, attributes["NORMAL"]).astype(float), colours,
                cells, accessor_array(parsed, primitive["indices"]).astype(np.int64).reshape(-1)))
    out = _Writer()
    materials, meshes, nodes = [], [], []
    for name, parts in groups.items():
        if not parts:
            continue
        offsets = np.cumsum([0, *[len(p[0]) for p in parts[:-1]]])
        attributes = {"POSITION": out.accessor(np.concatenate([p[0] for p in parts]), "VEC3", bounds=True),
                      "NORMAL": out.accessor(np.concatenate([p[1] for p in parts]), "VEC3")}
        if name == GLASS:
            attributes["TEXCOORD_1"] = out.accessor(np.concatenate([p[3] for p in parts]), "VEC2")
            attributes["TEXCOORD_0"] = attributes["TEXCOORD_1"]
        attributes["COLOR_0"] = out.accessor(np.concatenate([p[2] for p in parts]), "VEC4")
        indices = out.accessor(np.concatenate([p[4] + o for p, o in zip(parts, offsets)]), "SCALAR", index=True)
        materials.append({"name": name, "pbrMetallicRoughness": {
            "metallicFactor": 0.0, "roughnessFactor": .4 if name == GLASS else .85}})
        meshes.append({"name": f"far_{name}", "primitives": [
            {"attributes": attributes, "indices": indices, "material": len(materials) - 1, "mode": 4}]})
        nodes.append({"name": f"far_{name}", "mesh": len(meshes) - 1})
    return out.glb({"asset": {"version": "2.0", "generator": "anima building_far"}, "scene": 0,
                    "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes, "meshes": meshes, "materials": materials})
