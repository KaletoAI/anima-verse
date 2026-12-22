"""Stacked living boxes (Paket 5 D10): containers or capsules in columns, rows and
levels, with grating walkways, stairs and single lit windows.

Parts in the frame of building_mesh; the walkway and stair materials are named
``fit_*`` like every facade fitting (``--shot-sets no-facade-props``).
"""
import math
from typing import Any, Dict, List, Optional, Tuple

from app.core.hull_mesh import Part, PartBuilder, rng
from app.core.hull_util import tone_to_linear

#: module -> (width along x, height, depth along z) in metres.
MODULES = {"container20": (6.06, 2.59, 2.44), "container40": (12.19, 2.59, 2.44), "capsule": (2.0, 2.0, 4.0)}
LIMITS = {"columns": (1, 8), "rows": (1, 4), "levels": (1, 8)}
GAP_M = (0.0, 3.0)
COLORS = ["#8a3b2a", "#2f5d73", "#6f7a3a", "#a8782c", "#5a5f66", "#7d2f4a"]
CAPSULE_COLORS = ["#c9ccc8", "#8fa3a8", "#b8a98c", "#6d7478"]
WALKWAY_M = 1.0
#: How far the flights stand in front of the walkway, and a ladder off the end.
STAIRS_M = .72
LADDER_M = .18
RAIL_M = 1.05
POST = .06


def size(spec: Dict[str, Any]) -> Tuple[float, float, float]:
    """(width, height, depth) of the boxes, without walkways."""
    w, h, d = MODULES[spec["module"]]
    gap = spec["gap_m"]
    return (spec["columns"] * w + (spec["columns"] - 1) * gap, spec["levels"] * h, spec["rows"] * d + (spec["rows"] - 1) * gap)


def _box(material: str, x0, x1, y0, y1, z0, z1, *, tint=None, uv=2.0) -> Part:
    builder = PartBuilder("stack", material, uv_size_m=uv)
    builder.prism([[x0, z0], [x1, z0], [x1, z1], [x0, z1]], y0, y1)
    return {**builder.part(), **({"tint": tint} if tint else {})}


def _beam(material: str, a, b, thick: float, z0: float, z1: float) -> Part:
    """A sloping slab in the x/y plane from a to b, z0…z1 deep: a stair string."""
    builder = PartBuilder("stack", material)
    section = [a, b, (b[0], b[1] - thick), (a[0], a[1] - thick)]
    near, far = [[x, y, z0] for x, y in section], [[x, y, z1] for x, y in section]
    if (b[0] - a[0]) > 0:
        near, far = near[::-1], far[::-1]
    builder.poly(near[::-1])
    builder.poly(far)
    for i in range(4):
        j = (i + 1) % 4
        builder.poly([near[i], near[j], far[j], far[i]])
    return builder.part()


def _pane(material: str, x0, x1, y0, y1, z, front: bool) -> Part:
    builder = PartBuilder("stack", material)
    points = [[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]]
    builder.poly(points if front else points[::-1])
    return builder.part()


def _module(spec, column, row, level, x, y, z, full: bool) -> List[Part]:
    from app.core.hull_walls import window_cell
    w, h, d = MODULES[spec["module"]]
    dice = rng(spec["seed"], f"stack:{column}:{row}:{level}")
    tint = tone_to_linear(dice.choice(spec["colors"]))
    wear = dice.uniform(.8, 1.0)
    tint = [c * wear for c in tint]
    capsule = spec["module"] == "capsule"
    inner = .04 if full else 0.0
    parts = [_box("shell", x + inner, x + w - inner, y + inner, y + h - inner, z + inner, z + d - inner, tint=tint)]
    if full:  # corner posts and rails stand proud of the ribbed sheet
        t, frame = .12, [c * .7 for c in tint]
        for px in (x, x + w - t):
            for pz in (z, z + d - t):
                parts.append(_box("frame", px, px + t, y, y + h, pz, pz + t, tint=frame))
        for py in (y, y + h - t):
            for pz in (z, z + d - t):
                parts.append(_box("frame", x + t, x + w - t, py, py + t, pz, pz + t, tint=frame))
    sides = ([True] if row == spec["rows"] - 1 else []) + ([False] if row == 0 else [])
    for front in sides:
        face = z + d if front else z
        out = 1 if front else -1
        spots = max(1, int(w // 2.4))
        door = dice.randrange(spots) if front and not capsule else -1
        for k in range(spots):
            middle = x + (k + .5) * w / spots
            if k == door:
                if full:
                    parts.append(_box("frame", middle - .5, middle + .5, y + .12, y + 2.15, *sorted((face, face + out * .05)),
                                      tint=[c * .45 for c in tint]))
                continue
            roll = dice.random()
            if not capsule and roll > (.7 if front else .4):
                continue
            half, y0, y1 = (.7, y + .55, y + 1.65) if capsule else (.6, y + .95, y + 1.95)
            if full:
                for a0, a1, b0, b1 in ((middle - half - .07, middle + half + .07, y0 - .07, y0),
                                       (middle - half - .07, middle + half + .07, y1, y1 + .07),
                                       (middle - half - .07, middle - half, y0, y1), (middle + half, middle + half + .07, y0, y1)):
                    parts.append(_box("frame", a0, a1, b0, b1, *sorted((face, face + out * .06)), tint=[.02, .02, .022]))
            pane = _pane("glass", middle - half, middle + half, y0, y1, face + out * .03, front)
            parts.append({**pane, "window_cell": window_cell(level, column * 8 + row * 2 + int(front), k, True)})
            if full and dice.random() < .3 and y0 - .62 > y + .1:
                parts.append(_box("fit_unit", middle - .38, middle + .38, y0 - .62, y0 - .12, *sorted((face, face + out * .32))))
    return parts


def _walkway(spec, front: bool, full: bool) -> List[Part]:
    """Gratings along one long side at every level above the ground."""
    width, _, depth = size(spec)
    h = MODULES[spec["module"]][1]
    side = 1 if front else -1
    near, far = side * depth / 2, side * (depth / 2 + WALKWAY_M)
    z0, z1 = sorted((near, far))
    parts = []
    posts = max(2, int(width // 3) + 1)
    xs = [-width / 2 + POST / 2 + i * (width - POST) / (posts - 1) for i in range(posts)]
    top = (spec["levels"] - 1) * h
    for level in range(1, spec["levels"]):
        y = level * h
        parts.append(_box("fit_grating", -width / 2, width / 2, y - .06, y, z0, z1))
        if not full:
            continue
        rail = far - side * POST / 2
        for height in (RAIL_M, RAIL_M / 2):
            parts.append(_box("fit_metal", -width / 2, width / 2, y + height - .04, y + height, rail - .02, rail + .02))
        for x in xs:
            parts.append(_box("fit_metal", x - POST / 2, x + POST / 2, y, y + RAIL_M, rail - POST / 2, rail + POST / 2))
    if full and top > 0:
        rail = far - side * POST / 2
        for x in xs:
            parts.append(_box("fit_metal", x - POST / 2, x + POST / 2, 0, top - .06, rail - POST / 2, rail + POST / 2))
    return parts


def _stairs(spec, full: bool) -> List[Part]:
    """With walkways zigzag flights in front of them, else a ladder on the +x end."""
    width, height, depth = size(spec)
    h = MODULES[spec["module"]][1]
    parts: List[Part] = []
    if spec["walkways"] and spec["levels"] > 1:
        z0, z1 = depth / 2 + WALKWAY_M + .02, depth / 2 + WALKWAY_M + STAIRS_M
        run = min(h * 1.1, width * .8)
        right = width / 2
        for level in range(spec["levels"] - 1):
            a, b = (right - run, level * h), (right, (level + 1) * h)
            if level % 2:
                a, b = (right, level * h), (right - run, (level + 1) * h)
            for z in (z0, z1 - .05):
                parts.append(_beam("fit_metal", a, b, .16, z, z + .05))
            if full:
                steps = max(3, round(h / .22))
                for i in range(1, steps):
                    x, y = a[0] + (b[0] - a[0]) * i / steps, a[1] + h * i / steps
                    parts.append(_box("fit_grating", x - .11, x + .11, y - .03, y, z0 + .05, z1 - .05))
        return parts
    x = width / 2 + LADDER_M - .02
    for z in (-.23, .23):
        parts.append(_box("fit_metal", x - .02, x + .02, 0, height + .9, z - .02, z + .02))
    if full:
        for i in range(1, int((height + .6) / .3)):
            parts.append(_box("fit_metal", x - .015, x + .015, i * .3 - .015, i * .3 + .015, -.21, .21))
    return parts


def build_parts(spec: Dict[str, Any], *, full: bool) -> List[Part]:
    """All parts of one tier."""
    w, h, d = MODULES[spec["module"]]
    width, _, depth = size(spec)
    parts: List[Part] = []
    for level in range(spec["levels"]):
        for row in range(spec["rows"]):
            for column in range(spec["columns"]):
                parts += _module(spec, column, row, level, -width / 2 + column * (w + spec["gap_m"]), level * h,
                                 -depth / 2 + row * (d + spec["gap_m"]), full)
    if spec["walkways"]:
        parts += _walkway(spec, True, full)
        if spec["rows"] > 1:
            parts += _walkway(spec, False, full)
    if spec["stairs"]:
        parts += _stairs(spec, full)
    return parts


def materials(spec: Dict[str, Any], directory) -> Dict[str, Dict[str, Any]]:
    """The writer's materials; the sheet takes the ribbed steel of the surface
    library untinted, so every stack embeds the same bytes."""
    from app.core import surface_textures
    from app.core.hull_model import _pbr_material
    metal = {"color": tone_to_linear("#4a4d50"), "roughness": .55, "metallic": .6}
    shell: Dict[str, Any] = {"color": [1.0, 1.0, 1.0], "roughness": .6}
    source = surface_textures.base_texture_file("corrugated_steel") if spec["module"] != "capsule" else None
    if source and source.is_file():
        paths: Dict[str, str] = {}
        entry = _pbr_material("shell", source, [1.0, 1.0, 1.0], directory, paths)
        shell.update({role: paths[entry[role]] for role in ("texture", "normal", "orm") if entry.get(role)})
    return {"shell": shell, "frame": {"color": [1.0, 1.0, 1.0], "roughness": .6},
            "glass": {"color": tone_to_linear("#20282e"), "roughness": .1},
            "fit_unit": {"color": tone_to_linear("#8d9290"), "roughness": .6}, "fit_metal": metal,
            "fit_grating": {**metal, "color": tone_to_linear("#5b5e60")}}


def outline(spec: Dict[str, Any]) -> List[List[float]]:
    width, _, depth = size(spec)
    x, z = round(width / 2, 3), round(depth / 2, 3)
    return [[-x, -z], [x, -z], [x, z], [-x, z]]


def reach(spec: Dict[str, Any]) -> Optional[Tuple[float, float, float, float]]:
    """(x0, z0, x1, z1) of the boxes with their walkways and stairs, None when
    neither hangs over the outline."""
    width, _, depth = size(spec)
    x0, z0, x1, z1 = -width / 2, -depth / 2, width / 2, depth / 2
    if spec["walkways"] and spec["levels"] > 1:
        z1 += WALKWAY_M + (STAIRS_M if spec["stairs"] else 0.0)
        z0 -= WALKWAY_M if spec["rows"] > 1 else 0.0
    elif spec["stairs"]:
        x1 += LADDER_M
    else:
        return None
    return x0, z0, x1, z1
