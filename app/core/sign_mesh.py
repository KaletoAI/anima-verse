"""Neon sign geometry (Paket 5): one checked sign spec -> two GLB tiers, size and light.

Pure numpy, no Blender and no image backend, and deterministic. The far tier
is BUILT here (three-sided tubes, fewer bow segments), never reduced from the
near one: a reduction ate whole letters. Frame of the model: front +z, floor
y = 0, centred in x and z. A ``blade`` stands along z with its back edge
(-z) at the wall and reads from both sides.
"""
import json
import math
from typing import Any, Dict, List, Tuple

import numpy as np

from app.core import sign_font

FORMS = ("band", "blade", "box", "vertical", "roof")
DEPTH_M = {"band": 0.12, "vertical": 0.16, "box": 0.22, "blade": 0.16}
#: Share of the height the stand of a floor / roof sign takes.
STAND_SHARE = 0.2
#: Smallest letter height that still reads and still has a tube.
MIN_CELL_M = 0.04
#: Emission of a lit tube: above the bloom threshold, below the point where the
#: tone map washes the colour out to white.
TUBE_STRENGTH = 1.8
PANEL_STRENGTH = 0.9
_MARGIN = 0.1
_FRAME_INSET = {"frame_rect": 1, "frame_round": 1, "frame_double": 2}


def characters(spec: Dict[str, Any]) -> List[str]:
    """What the broken indices count: the text without line breaks, then the
    glyphs that take a cell, then the frames."""
    glyphs = spec.get("glyphs") or []
    return ([c for c in spec.get("text") or "" if c != "\n"]
            + [g for g in glyphs if g not in sign_font.FRAMES]
            + [g for g in glyphs if g in sign_font.FRAMES])


def _rows(spec: Dict[str, Any], stacked: bool) -> List[List[Tuple[int, str, bool]]]:
    """Rows of ``(index, name, is_glyph)``; stacked = one cell per row."""
    rows: List[List[Tuple[int, str, bool]]] = []
    index = 0
    text = spec.get("text") or ""
    for line in text.split("\n") if text else []:
        row = []
        for char in line:
            row.append((index, char, False))
            index += 1
        rows.append(row)
    cells = []
    for name in spec.get("glyphs") or []:
        if name not in sign_font.FRAMES:
            cells.append((index, name, True))
            index += 1
    if cells:
        if len(rows) == 1:
            rows[0] += [(-1, " ", False), *cells] if not stacked else cells
        else:
            rows.append(cells)
    if stacked:
        rows = [[cell] for row in rows for cell in row]
    return [r for r in rows if r]


def is_stacked(spec: Dict[str, Any]) -> bool:
    w, h = spec["size_m"]
    return spec["form"] == "vertical" or (
        spec["form"] == "blade" and h >= 1.5 * w and "\n" not in (spec.get("text") or ""))


def _face(spec: Dict[str, Any]) -> Tuple[float, float, float, float]:
    """``(width, height, x offset, y offset)`` of the lettered face."""
    w, h = spec["size_m"]
    low = STAND_SHARE * h if spec["mount"] != "wall" else 0.0
    arm = min(0.12, 0.2 * w) if spec["form"] == "blade" else 0.0
    return w - arm, h - low, arm / 2, low


def layout(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Place every cell on the face: ``{cell_m, items: [{index, name, colour,
    strokes}]}`` with strokes in metres, x centred on the sign, y from its floor."""
    w, h, dx, low = _face(spec)
    style, n = spec["style"], len(spec["colors"])
    frames = [g for g in spec.get("glyphs") or [] if g in sign_font.FRAMES]
    short = min(w, h)
    pad = short * (_MARGIN + 0.1 * max([_FRAME_INSET[f] for f in frames], default=0))
    rows = _rows(spec, is_stacked(spec))
    gap = sign_font.GAP

    def draw(name, is_glyph):
        return sign_font.glyph(name, style) if is_glyph else sign_font.strokes(name, style)

    items, cell = [], 0.0
    if rows:
        widths = [sum(draw(c, g)[0] for _, c, g in row) + gap * (len(row) - 1) for row in rows]
        pitch = 1.0 + (0.3 if len(rows) > 1 else 0.0)
        tall = 1.0 + pitch * (len(rows) - 1)
        cell = min((w - 2 * pad) / max(max(widths), 0.3), (h - 2 * pad) / tall)
        text_rows = len((spec.get("text") or "").split("\n")) if spec.get("text") else 0
        for r, (row, width) in enumerate(zip(rows, widths)):
            x = -width / 2
            y = low + h / 2 + cell * (tall / 2 - 1 - pitch * r)
            for index, name, is_glyph in row:
                advance, parts = draw(name, is_glyph)
                line = 0 if is_stacked(spec) else min(r, max(0, text_rows - 1))
                items.append({"index": index, "name": name,
                              "colour": 1 % n if is_glyph and text_rows else line % n,
                              "strokes": [[(dx + (x + px) * cell, y + py * cell) for px, py in s]
                                          for s in parts]})
                x += advance + gap
    index = len(characters(spec)) - len(frames)
    for name in frames:
        strokes = []
        for ring in range(2 if name == "frame_double" else 1):
            inset = short * (0.06 + 0.06 * ring)
            x0, x1, y0, y1 = dx - w / 2 + inset, dx + w / 2 - inset, low + inset, low + h - inset
            r = short * 0.16 if name == "frame_round" else 0.0
            if r:
                ring_pts = []
                for cx, cy, a in ((x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90),
                                  (x0 + r, y0 + r, 180), (x1 - r, y0 + r, 270)):
                    ring_pts += [(cx + r * math.cos(math.radians(a + d)), cy + r * math.sin(math.radians(a + d)))
                                 for d in (0, 22.5, 45, 67.5, 90)]
                strokes.append(ring_pts + ring_pts[:1])
            else:
                strokes.append([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)])
        items.append({"index": index, "name": name, "colour": n - 1, "strokes": strokes})
        index += 1
    return {"cell_m": cell, "items": items}


def tube_radius(cell: float, face_short: float) -> float:
    return min(0.03, max(0.005, 0.035 * (cell or 0.4 * face_short)))


class _Mesh:
    """Triangles collected per material name."""

    def __init__(self) -> None:
        self.parts: Dict[str, List[Tuple[np.ndarray, np.ndarray, np.ndarray]]] = {}

    def add(self, material: str, p, n, f) -> None:
        self.parts.setdefault(material, []).append(
            (np.asarray(p, float), np.asarray(n, float), np.asarray(f, int)))

    def box(self, material: str, lo, hi) -> None:
        lo, hi = np.asarray(lo, float), np.asarray(hi, float)
        p, n, f = [], [], []
        for axis in range(3):
            u, v = (axis + 1) % 3, (axis + 2) % 3
            for sign in (0, 1):
                base = len(p)
                for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                    q = np.zeros(3)
                    q[axis] = (lo, hi)[sign][axis]
                    q[u], q[v] = (lo, hi)[a][u], (lo, hi)[b][v]
                    p.append(q)
                    normal = np.zeros(3)
                    normal[axis] = 2 * sign - 1
                    n.append(normal)
                order = ((0, 1, 2), (0, 2, 3)) if sign else ((0, 2, 1), (0, 3, 2))
                f += [[base + i for i in t] for t in order]
        self.add(material, p, n, f)


def _split(stroke: List[Tuple[float, float]], coarse: bool) -> List[Tuple[np.ndarray, bool]]:
    """Runs of a polyline between its hard corners (the round tube ends overlap
    there), each with whether it is a closed ring. ``coarse`` drops every other
    point of a bow."""
    pts = [np.asarray(p, float) for p in stroke]
    pts = [p for i, p in enumerate(pts) if i == 0 or np.linalg.norm(p - pts[i - 1]) > 1e-6]
    if len(pts) < 2:
        return []
    closed = len(pts) > 3 and np.linalg.norm(pts[0] - pts[-1]) < 1e-6

    def turn(a, b, c):
        d0, d1 = b - a, c - b
        return abs(math.degrees(math.atan2(d0[0] * d1[1] - d0[1] * d1[0], float(d0 @ d1))))

    turns = [0.0] + [turn(pts[i - 1], pts[i], pts[i + 1]) for i in range(1, len(pts) - 1)] + [0.0]
    if coarse:
        keep = [i for i in range(len(pts))
                if i in (0, len(pts) - 1) or turns[i] > 30 or turns[i] < 1 or i % 2 == 0]
        pts, turns = [pts[i] for i in keep], [turns[i] for i in keep]
    hard = [i for i, t in enumerate(turns) if t > 60]
    if closed and not hard and turn(pts[-2], pts[0], pts[1]) <= 60:
        return [(np.array(pts[:-1]), True)]
    cuts = [0, *hard, len(pts) - 1]
    return [(np.array(pts[a:b + 1]), False) for a, b in zip(cuts, cuts[1:]) if b > a]


def _tube(pts: np.ndarray, closed: bool, r: float, sides: int, caps: bool):
    """Sweep a circle along a planar polyline (mitred) -> positions, normals, faces."""
    count = len(pts)
    seg = np.diff(np.vstack([pts, pts[:1]]) if closed else pts, axis=0)
    seg /= np.linalg.norm(seg, axis=1, keepdims=True)
    rings = []
    for i in range(count):
        a = seg[i - 1] if closed or i else seg[0]
        b = seg[i] if i < len(seg) else seg[-1]
        t = a + b
        t = t / max(np.linalg.norm(t), 1e-9)
        side = np.array([-t[1], t[0]])
        rings.append((pts[i], side, 1 / max(float(t @ a), 0.6), 1.0, 0.0, t))
    if caps and not closed:
        first, last = rings[0], rings[-1]
        rings = ([(first[0] - first[5] * r * k, first[1], 1.0, s, -k, first[5]) for k, s in ((1.0, 0.0), (.7, .7))]
                 + rings + [(last[0] + last[5] * r * k, last[1], 1.0, s, k, last[5]) for k, s in ((.7, .7), (1.0, 0.0))])
    angles = [2 * math.pi * (k + .5) / sides for k in range(sides)]
    p, n, f = [], [], []
    for centre, side, miter, scale, tilt, t in rings:
        for a in angles:
            c, s = math.cos(a), math.sin(a)
            p.append([*(centre + side * c * r * scale * miter), s * r * scale])
            normal = np.array([*(side * c * scale + t * tilt), s * scale])
            n.append(normal / max(np.linalg.norm(normal), 1e-9))
    total = len(rings)
    for i in range(total if closed else total - 1):
        j = (i + 1) % total
        for k in range(sides):
            m = (k + 1) % sides
            a, b, c, d = i * sides + k, i * sides + m, j * sides + k, j * sides + m
            f += [[a, b, c], [b, d, c]]
    return np.array(p), np.array(n), np.array(f)


def _faces(spec: Dict[str, Any], depth: float, r: float):
    """The lettered faces as point / normal maps from ``(x, y, out)``."""
    if spec["form"] == "blade":
        off = depth / 2 - r

        def right(v, base):
            return np.stack([v[:, 2] + base * off, v[:, 1], -v[:, 0]], 1)

        def left(v, base):
            return np.stack([-(v[:, 2] + base * off), v[:, 1], v[:, 0]], 1)
        # The arm sits at -z; mirrored text must keep the same face centre.
        return [(right, -1), (left, 1)]
    front = depth / 2 - r

    def ahead(v, base):
        return np.stack([v[:, 0], v[:, 1], v[:, 2] + base * front], 1)
    return [(ahead, 1)]


def depth_of(spec: Dict[str, Any]) -> float:
    if spec["form"] == "roof":
        return min(0.8, max(0.2, 0.3 * spec["size_m"][1]))
    return DEPTH_M[spec["form"]]


def _structure(mesh: _Mesh, spec: Dict[str, Any], depth: float, r: float, coarse: bool) -> None:
    """Back plate, case, rails, arms and stand."""
    w, h = spec["size_m"]
    fw, fh, dx, low = _face(spec)
    blade = spec["form"] == "blade"
    behind = 4 * r

    def put(material, x0, x1, y0, y1, z0, z1):
        """A box in face coordinates (x along the face, z out of it)."""
        if blade:
            mesh.box(material, (z0, y0, x0), (z1, y1, x1))
        else:
            mesh.box(material, (x0, y0, z0), (x1, y1, z1))

    x0, x1, y0, y1 = dx - fw / 2, dx + fw / 2, low, low + fh
    back = -depth / 2
    front = depth / 2 - behind
    if blade:
        back, front = -depth / 2 + behind, depth / 2 - behind
    plate = spec["backplate"]
    if spec["form"] == "box":
        put("neon_back", x0, x1, y0, y1, back, depth / 2 - 0.02)
        lip = 0.05 * min(fw, fh)
        put("neon_panel", x0 + lip, x1 - lip, y0 + lip, y1 - lip, depth / 2 - 0.02, depth / 2 - 0.012)
    elif plate == "box":
        put("neon_back", x0, x1, y0, y1, back, front)
    elif plate == "sheet":
        mid = (back + front) / 2 if blade else front - 0.01
        put("neon_back", x0, x1, y0, y1, mid - 0.01, mid + 0.01)
    else:
        mid = 0.0 if blade else front - 0.01
        bars = [low + fh * k for k in (0.25, 0.75)]
        for y in bars:
            put("neon_metal", x0, x1, y - 0.01, y + 0.01, mid - 0.01, mid + 0.01)
        if plate == "grid":
            step = 2 if coarse else 1
            for k in range(0, min(24, max(2, round(fw / 0.12))) + 1, step):
                x = x0 + 0.005 + (fw - 0.01) * k / min(24, max(2, round(fw / 0.12)))
                put("neon_back", x - 0.004, x + 0.004, y0, y1, mid - 0.004, mid + 0.004)
            for k in range(0, min(24, max(2, round(fh / 0.12))) + 1, step):
                y = y0 + 0.005 + (fh - 0.01) * k / min(24, max(2, round(fh / 0.12)))
                put("neon_back", x0, x1, y - 0.004, y + 0.004, mid - 0.004, mid + 0.004)
    if blade:
        # Two arms from the wall edge (-z) into the sign.
        for y in (low + 0.15 * fh, low + 0.85 * fh):
            put("neon_metal", -w / 2, x0 + 0.02, y - 0.025, y + 0.025, -0.025, 0.025)
    elif spec["mount"] == "wall" and spec["form"] != "box" and plate != "box":
        for x in (x0 + 0.2 * fw, x1 - 0.2 * fw):
            put("neon_metal", x - 0.02, x + 0.02, y0 + 0.25 * fh - 0.02, y0 + 0.75 * fh + 0.02, back, front)
    if low:
        leg = min(0.05, 0.05 * w + 0.01)
        mid = 0.0 if blade else front - 0.01
        for x in (x0 + 0.12 * fw, x1 - 0.12 * fw):
            put("neon_metal", x - leg / 2, x + leg / 2, 0, low + 0.75 * fh, mid - leg / 2, min(mid + leg / 2, front))
            put("neon_metal", x - leg / 2, x + leg / 2, 0, leg, -depth / 2, depth / 2)


def _linear(colour: str) -> List[float]:
    out = []
    for i in (1, 3, 5):
        c = int(colour[i:i + 2], 16) / 255
        out.append(round(c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4, 5))
    return out


def _material(name: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    def mat(rgb, rough, metal=0.0, emit=None, strength=1.0):
        out: Dict[str, Any] = {"name": name, "pbrMetallicRoughness": {
            "baseColorFactor": [*rgb, 1.0], "metallicFactor": metal, "roughnessFactor": rough}}
        if emit:
            out["emissiveFactor"] = emit
            out["extensions"] = {"KHR_materials_emissive_strength": {"emissiveStrength": strength}}
        return out
    if name == "neon_back":
        # Matt: the sign's own light stands right in front of it.
        return mat(_linear(spec["back_color"]), .9)
    if name == "neon_metal":
        return mat([.05, .05, .055], .5, .7)
    if name == "neon_off":
        return mat([.09, .09, .1], .25)
    if name == "neon_ink":
        return mat([.01, .01, .012], .6)
    if name == "neon_panel":
        rgb = _linear(spec["colors"][0])
        return mat([round(c * .05, 5) for c in rgb], .9, 0.0, rgb, PANEL_STRENGTH)
    rgb = _linear(spec["colors"][int(name.rsplit("_", 1)[1])])
    return mat([round(c * .25, 5) for c in rgb], .35, 0.0, rgb, TUBE_STRENGTH)


def _glb(mesh: _Mesh, spec: Dict[str, Any]) -> Tuple[bytes, int]:
    """One node, one primitive per material (sorted: the same spec, the same bytes)."""
    from app.core.glb_mesh import pack_glb
    binary = bytearray()
    views, accessors, primitives, materials = [], [], [], []

    def accessor(arr, ctype, kind, target, minmax=False):
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": arr.nbytes, "target": target})
        binary.extend(arr.tobytes())
        entry = {"bufferView": len(views) - 1, "componentType": ctype, "count": int(len(arr)), "type": kind}
        if minmax:
            entry["min"], entry["max"] = arr.min(0).tolist(), arr.max(0).tolist()
        accessors.append(entry)
        return len(accessors) - 1

    tris = 0
    for name in sorted(mesh.parts):
        p, n, f, base = [], [], [], 0
        for a, b, c in mesh.parts[name]:
            p.append(a)
            n.append(b)
            f.append(c + base)
            base += len(a)
        faces = np.concatenate(f).reshape(-1)
        tris += len(faces) // 3
        materials.append(_material(name, spec))
        primitives.append({"attributes": {
            "POSITION": accessor(np.ascontiguousarray(np.concatenate(p), "<f4"), 5126, "VEC3", 34962, True),
            "NORMAL": accessor(np.ascontiguousarray(np.concatenate(n), "<f4"), 5126, "VEC3", 34962)},
            "indices": accessor(np.ascontiguousarray(faces, "<u4"), 5125, "SCALAR", 34963),
            "material": len(materials) - 1, "mode": 4})
    gltf = {"asset": {"version": "2.0", "generator": "anima sign_mesh"}, "scene": 0,
            "scenes": [{"nodes": [0]}], "nodes": [{"name": "sign", "mesh": 0}],
            "meshes": [{"name": "sign", "primitives": primitives}], "materials": materials,
            "extensionsUsed": ["KHR_materials_emissive_strength"],
            "bufferViews": views, "accessors": accessors, "buffers": [{"byteLength": len(binary)}]}
    return pack_glb(gltf, bytes(binary)), tris


def broken_modes(spec: Dict[str, Any]) -> Dict[int, str]:
    return {(b if isinstance(b, int) else b["index"]): ("dark" if isinstance(b, int) else b["mode"])
            for b in spec.get("broken") or []}


def _light(spec: Dict[str, Any], lit: List[Tuple[int, np.ndarray]], box: np.ndarray) -> Dict[str, Any]:
    """The automatic light: points spaced evenly along the lit tubes, colour of
    the longest tubes, strength and reach from the size of the sign. The points
    stand one sign depth IN FRONT of the face (a blade: a quarter of its reach
    beyond the free edge) — a lamp on the tubes would burn a white spot into the
    plate. No halo: the tubes glow themselves, one halo per point reads as a
    string of bulbs."""
    from app.core.props import LIGHT_LAMPS_MAX
    w, h = spec["size_m"]
    lengths = [float(np.linalg.norm(np.diff(p, axis=0), axis=1).sum()) for _, p in lit]
    total = sum(lengths)
    per_colour: Dict[int, float] = {}
    for (colour, _), length in zip(lit, lengths):
        per_colour[colour] = per_colour.get(colour, 0.0) + length
    count = max(2, min(12, round(total / 0.6)))
    points, want, walked = [], [total * (i + .5) / count for i in range(count)], 0.0
    for _, line in lit:
        for a, b in zip(line, line[1:]):
            step = float(np.linalg.norm(b - a))
            while want and want[0] <= walked + step + 1e-9:
                q = a + (b - a) * ((want.pop(0) - walked) / max(step, 1e-9))
                u, v, _ = (float(c) for c in (q - box[0]) / (box[1] - box[0]))
                points.append([.5, round(v, 3), 1.25] if spec["form"] == "blade" else [round(u, 3), round(v, 3), 2.0])
            walked += step
    long = max(w, h)
    lamps = min(LIGHT_LAMPS_MAX, len(points), 1 + int(long >= 3) + int(long >= 6))
    out = {"color": spec["colors"][max(per_colour, key=lambda c: (per_colour[c], -c))],
           "intensity": round(min(8.0, 2 + 1.5 * math.sqrt(w * h)), 1),
           "range_m": round(min(16.0, max(4.0, 3 + 2 * long)), 1),
           "flicker": spec["flicker"], "when": "always",
           "glow_m": 0, "points": points}
    if lamps > 1:
        out["lamps"] = lamps
    return out


def build(spec: Dict[str, Any]) -> Dict[str, Any]:
    """``{full, low, dims, light, chars, tris}`` of a spec ``sign_props.check_spec`` passed.

    ``chars`` = ``{index, name, material}`` per drawn character; ``light`` is None
    when every tube is dark."""
    w, h = spec["size_m"]
    depth = depth_of(spec)
    plan = layout(spec)
    face_w, face_h, _, _ = _face(spec)
    r = tube_radius(plan["cell_m"], min(face_w, face_h))
    printed = spec["form"] == "box"
    if printed:
        r = min(2 * r, 0.03)  # painted letters are bolder than a tube
    broken = broken_modes(spec)
    half = np.array([depth / 2, h / 2, w / 2] if spec["form"] == "blade" else [w / 2, h / 2, depth / 2])
    box = np.array([[-half[0], 0, -half[2]], [half[0], h, half[2]]])
    out: Dict[str, Any] = {"tris": {}, "chars": [], "dims": {
        "width_m": round(2 * half[0], 3), "height_m": round(h, 3), "depth_m": round(2 * half[2], 3)}}
    lit: List[Tuple[int, np.ndarray]] = []
    for tier in ("full", "low"):
        coarse = tier == "low"
        mesh = _Mesh()
        _structure(mesh, spec, depth, r, coarse)
        for item in plan["items"]:
            mode = broken.get(item["index"])
            material = ("neon_ink" if printed and len(spec["colors"]) == 1
                        else f"neon_{max(1, item['colour']) if printed else item['colour']}")
            if mode == "dark":
                material = "neon_off"
            elif mode == "flicker":
                material = f"neon_flicker_{item['colour']}"
            if tier == "full" and item["strokes"]:
                out["chars"].append({"index": item["index"], "name": item["name"], "material": material})
            for put, side in _faces(spec, depth, r):
                for stroke in item["strokes"]:
                    # On the blade's +x side the text runs towards -z: mirror the
                    # face centre so both sides stay on the plate.
                    shift = -2 * _face(spec)[2] if side == -1 else 0.0
                    if tier == "full" and mode != "dark" and not printed:
                        line = np.array([[x + shift, y, 0.0] for x, y in stroke])
                        lit.append((item["colour"], put(line, 1)))
                    for pts, closed in _split(stroke, coarse):
                        p, n, f = _tube(pts + np.array([shift, 0.0]), closed, r, 3 if coarse else 6, not coarse)
                        mesh.add(material, put(p, 1), put(n, 0), f)
        # Two slivers pin both tiers to the same box: the client scales by it.
        for corner, sign in ((box[0], 1), (box[1], -1)):
            e = np.eye(3) * 0.002 * sign
            mesh.add("neon_metal", [corner, corner + e[0], corner + e[1] + e[2]], [[0, 1, 0]] * 3, [[0, 1, 2]])
        out[tier], out["tris"][tier] = _glb(mesh, spec)
    if printed:
        low = _face(spec)[3]
        lit = [(0, np.array([[-w * .35, low + (h - low) * y, depth / 2], [w * .35, low + (h - low) * y, depth / 2]]))
               for y in (.3, .7)]
    out["light"] = _light(spec, lit, box) if lit else None
    return out


def fingerprint(spec: Dict[str, Any]) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
