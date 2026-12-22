"""The models of effect props (Paket 6 stage 3): steam, and strings that hang in the wind.

Steam has nothing to show but its box: two specks at the corners keep the measured
size, the client draws the plume. A string (cable, lanterns, bunting, laundry) hangs
along x between two points at its top edge; it swings about the line between them, so
its ends stay where they are.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List

import numpy as np

from app.core import motion_mesh, sign_mesh

STRINGS = ("cable", "lanterns", "bunting", "laundry")
EFFECTS = ("steam", *STRINGS)
#: What hangs on the string: spacing, height and width of one piece in metres.
PIECES = {"lanterns": (1.4, 0.42, 0.34), "bunting": (0.45, 0.34, 0.3), "laundry": (0.95, 0.85, 0.7)}
CABLE_R_M = 0.012
LANTERN_STRENGTH = 1.6


def _material(name: str, colour: str, glow: float = 0.0, double: bool = False) -> Dict[str, Any]:
    rgb = [round(float(c), 5) for c in sign_mesh._linear(colour)]
    out: Dict[str, Any] = {"name": name, "pbrMetallicRoughness": {"baseColorFactor": [*rgb, 1.0], "metallicFactor": 0.0,
                                                                 "roughnessFactor": 0.85}}
    if glow:
        out["emissiveFactor"] = rgb
        out["extensions"] = {"KHR_materials_emissive_strength": {"emissiveStrength": glow}}
    if double:
        out["doubleSided"] = True
    return out


def _lantern(cx: float, top: float, width: float, height: float, sides: int, rings: int):
    p, n, f = [], [], []
    for j in range(rings + 1):
        v = math.pi * (0.08 + 0.84 * j / rings)
        for i in range(sides):
            u = 2 * math.pi * i / sides
            d = np.array([math.sin(v) * math.cos(u), math.cos(v), math.sin(v) * math.sin(u)])
            p.append([cx + d[0] * width / 2, top - height / 2 + d[1] * height / 2, d[2] * width / 2])
            n.append(d / np.linalg.norm(d))
    for j in range(rings):
        for i in range(sides):
            a, b = j * sides + i, j * sides + (i + 1) % sides
            f += [[a, b, a + sides], [b, b + sides, a + sides]]
    return np.array(p), np.array(n), np.array(f)


def _cloth(points: List[List[float]]):
    p = np.array([[x, y, 0.0] for x, y in points])
    f = np.array([[0, k, k + 1] for k in range(1, len(points) - 1)])
    return p, np.tile([0.0, 0.0, 1.0], (len(p), 1)), f


def build_steam(spec: Dict[str, Any]) -> Dict[str, Any]:
    w, h, e = spec["size_m"], spec["height_m"], 0.002
    p = np.array([[-w / 2, 0, -w / 2], [-w / 2 + e, 0, -w / 2], [-w / 2, e, -w / 2],
                  [w / 2, h, w / 2], [w / 2 - e, h, w / 2], [w / 2, h - e, w / 2]])
    glb = motion_mesh._pack("steam", [{"p": p, "n": np.tile([0.0, 0.0, 1.0], (6, 1)), "f": np.array([[0, 1, 2], [3, 4, 5]]),
                                       "material": {"name": "effect_none", "alphaMode": "BLEND", "pbrMetallicRoughness": {
                                           "baseColorFactor": [0, 0, 0, 0], "metallicFactor": 0, "roughnessFactor": 1}}}], [])
    return {"full": glb, "low": glb, "light": None, "dims": {"width_m": w, "height_m": h, "depth_m": w}}


def build_string(spec: Dict[str, Any]) -> Dict[str, Any]:
    kind, length, sag = spec["effect"], spec["length_m"], spec["sag_m"]
    spacing, tall, wide = PIECES.get(kind, (0.0, 0.0, 0.0))
    count = max(1, math.floor((length - wide) / spacing)) if spacing else 0
    xs = [(i - (count - 1) / 2) * spacing for i in range(count)]

    def drop(x: float) -> float:
        return sag * (1 - (2 * x / length) ** 2)

    height = max([sag + CABLE_R_M] + [drop(x) + tall for x in xs]) + CABLE_R_M
    top = height - CABLE_R_M

    def tier(sides: int, rings: int, segments: int) -> bytes:
        line = np.array([[x, top - drop(x)] for x in np.linspace(-length / 2, length / 2, segments + 1)])
        p, n, f = sign_mesh._tube(line, False, CABLE_R_M, 4 if rings < 6 else 6, True)
        parts = [{"p": p, "n": n, "f": f, "material": _material("effect_cable", "#1a1a1c")}]
        colours = spec.get("colors") or []
        for c, colour in enumerate(colours):
            groups = []
            for i, x in enumerate(xs):
                if i % len(colours) != c:
                    continue
                y = top - drop(x)
                if kind == "lanterns":
                    groups.append(_lantern(x, y, wide, tall, sides, rings))
                elif kind == "bunting":
                    groups.append(_cloth([[x - wide / 2, y], [x, y - tall], [x + wide / 2, y]]))
                else:
                    # A shirt, a towel, a sheet: three cuts in turn, never the same size twice in a row.
                    w, h = wide * (1, .6, .85)[i % 3], tall * (.8, 1, .7)[i % 3]
                    groups.append(_cloth([[x - w / 2, y - h], [x + w / 2, y - h], [x + w / 2, y], [x - w / 2, y]]))
            if not groups:
                continue
            base = np.cumsum([0] + [len(g[0]) for g in groups[:-1]])
            parts.append({"p": np.concatenate([g[0] for g in groups]), "n": np.concatenate([g[1] for g in groups]),
                          "f": np.concatenate([g[2] + b for g, b in zip(groups, base)]),
                          "material": _material(f"effect_{c + 1}", colour, LANTERN_STRENGTH if kind == "lanterns" else 0.0,
                                                kind != "lanterns")})
        return motion_mesh._pack("string", parts, [])

    light = None
    if kind == "lanterns":
        points = [round(min(1.0, max(0.0, .5 + x / length)), 3) for x in xs]
        light = {"color": spec["colors"][0], "intensity": round(min(6.0, 1.2 + 0.4 * count), 1),
                 "range_m": round(min(14.0, 4 + 0.5 * length), 1), "flicker": "none", "when": "night", "glow_m": 0,
                 "points": [[u, round(max(0.0, (top - drop((u - .5) * length) - tall / 2) / height), 3), 0.5]
                            for u in points[:: max(1, math.ceil(len(points) / 6))]]}
    depth = wide if kind == "lanterns" else 2 * CABLE_R_M
    return {"full": tier(12, 8, 24), "low": tier(6, 4, 8), "light": light,
            "dims": {"width_m": round(length, 3), "height_m": round(height, 3), "depth_m": round(depth, 3)}}


def build(spec: Dict[str, Any]) -> Dict[str, Any]:
    """``{full, low, light, dims}`` of a CHECKED effect spec."""
    return build_steam(spec) if spec["effect"] == "steam" else build_string(spec)
