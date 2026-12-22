"""Facade fittings of a high-rise style (Paket 5): fire escapes, air-conditioning
units, rolled shutters and boards, pipes and cables, advertising panels, a shop
row and the clutter of a flat roof.

A style opts in with its ``fittings`` block (``hull_styles.FITTING_LIMITS``);
without it nothing here runs and the hull stays what it was. Every material of
this module is named ``fit_*``: that prefix is the contract by which a client
hides the facade fittings (``--shot-sets no-facade-props``).

Placement is a pure function of (seed, storey, edge, opening): the same building
keeps its clutter over every rebuild.
"""
import math
from typing import Dict, List

from app.core.hull_facades import blind_raster, shop_band, street_edges
from app.core.hull_mesh import Part, PartBuilder, offset_ring, rng
from app.core.hull_util import tone_to_linear
from app.core.hull_walls import _axes, _span, party_edges, wall_offsets

#: material -> (colour key of ``fittings.colors``, roughness).
MATERIALS = {"fit_metal": ("metal", .55), "fit_unit": ("unit", .6), "fit_shutter": ("shutter", .5),
             "fit_board": ("board", .9), "fit_panel": ("panel", .45), "fit_pipe": ("pipe", .6),
             "fit_tank": ("tank", .8)}
ESCAPE_W, ESCAPE_D, STAIR_W = 3.2, 1.15, .5
SHOP_SILL, SHOP_HEAD, SHOP_BAY, SHOP_W = .45, 2.3, 3.2, 2.6


def material_specs(style: Dict) -> List[Dict]:
    """The Blender material entries of the fittings, untextured."""
    colors = style["fittings"]["colors"]
    specs = [{"name": name, "texture": None, "color": tone_to_linear(colors[key]), "roughness": rough, "alpha": 1.0}
             for name, (key, rough) in MATERIALS.items()]
    specs.append({"name": "fit_dark", "texture": None, "color": [.006, .007, .008], "roughness": .7, "alpha": 1.0})
    return specs


def _free(level: Dict, edge: Dict) -> bool:
    """A shop window stands only where no room of the plan is behind the wall
    (ruling 2026-10-21: a room's author decided its windows)."""
    return not edge.get("rooms")


def shop_openings(facts: Dict, style: Dict, desc: Dict) -> None:
    """Add shop windows to the street edges of the ground storey, in place.

    Where a room stands behind the wall its author decided the windows: there
    the free stretches get closed roller shutters (``edge["gates"]``), no pane."""
    level = next((lv for lv in facts["levels"] if lv["level"] == 0), None)
    if level is None:
        return
    streets, parties = street_edges(level), party_edges(level, desc)
    outer = wall_offsets(style, 0)[1]
    ring = offset_ring(level["outline"], level["ccw"], outer)
    for edge in level["edges"]:
        if edge["index"] not in streets or edge in parties:
            continue
        free = _free(level, edge)
        if free:
            edge["openings"] = [h for h in edge["openings"] if not h.get("blind")]
        else:
            edge["gates"] = []
        real = list(edge["openings"])
        low, high = _span(ring, edge, outer)
        cuts = sorted([low + .4, high - .4, *(v for h in real for v in (h["s0"] - .4, h["s1"] + .4))])
        for start, end in zip(cuts[::2], cuts[1::2]):
            for i, (left, right) in enumerate(blind_raster(start, end, SHOP_BAY, SHOP_W)):
                if not free:
                    edge["gates"].append((left, right))
                    continue
                edge["openings"].append(dict(kind="window", blind=True, shop=True, index=i, s0=left, s1=right,
                                             y0=level["floor_y"] + SHOP_SILL, y1=level["floor_y"] + SHOP_HEAD))


class _Wall:
    """One wall of one storey: boxes in (span, height, depth) of its outside."""

    def __init__(self, level, edge, outer, uv_sizes, parts):
        self.level, self.edge, self.outer, self.uv, self.parts = level, edge, outer, uv_sizes, parts
        self.u, self.n = _axes(edge)

    def point(self, s, y, d):
        a = self.edge["a"]
        return [a[0] + self.u[0] * s + self.n[0] * (self.outer + d), y,
                a[1] + self.u[1] * s + self.n[1] * (self.outer + d)]

    def _builder(self, material, protrudes=True):
        return PartBuilder("fitting", material, uv_size_m=self.uv.get(material, 2.0), protrudes=protrudes)

    def _keep(self, builder):
        part = builder.part()
        if part["faces"]:
            part["fit_level"] = self.level["level"]
            self.parts.append(part)

    def box(self, material, s0, s1, y0, y1, d0, d1):
        if s1 - s0 < 1e-4 or y1 - y0 < 1e-4:
            return
        builder = self._builder(material)
        builder.prism([[p[0], p[2]] for p in (self.point(s0, 0, d0), self.point(s1, 0, d0),
                                              self.point(s1, 0, d1), self.point(s0, 0, d1))], y0, y1)
        self._keep(builder)

    def sheet(self, material, s0, s1, y0, y1, d):
        """One outward quad — the far tier's shutter."""
        builder = self._builder(material)
        points = [self.point(s0, y0, d), self.point(s1, y0, d), self.point(s1, y1, d), self.point(s0, y1, d)]
        turn = self.u[0] * self.n[1] - self.u[1] * self.n[0]
        # u × up points along n when (u, n) turns negative in the x/z plane.
        builder.poly(points if turn < 0 else points[::-1])
        self._keep(builder)

    def flight(self, material, s0, y0, s1, y1, d0, d1, thick):
        """A sloping slab from (s0, y0) to (s1, y1): the string of a stair."""
        from app.core.hull_ornaments import _extrude
        builder = self._builder(material)
        section = [(s0, y0), (s1, y1), (s1, y1 - thick), (s0, y0 - thick)]
        _extrude(builder, [self.point(s, y, d0) for s, y in section], [self.point(s, y, d1) for s, y in section])
        self._keep(builder)


def _window_columns(facts, index):
    """Occupied spans of ONE edge index over all storeys (a vertical run must miss every window)."""
    return [(h["s0"] - .12, h["s1"] + .12) for level in facts["levels"] for edge in level["edges"]
            if edge["index"] == index for h in edge["openings"]]


def _gap(taken, low, high, width, random):
    """A seeded free centre of a ``width`` wide vertical run, None when the wall is full."""
    steps = int((high - low - width) / .1)
    spots = [low + width / 2 + i * .1 for i in range(max(0, steps + 1))]
    spots = [s for s in spots if not any(a < s + width / 2 and b > s - width / 2 for a, b in taken)]
    return random.choice(spots) if spots else None


def _escape_edges(facts, desc, count):
    """The walls that carry a fire escape: quiet walls first, then street walls, longest first."""
    first = facts["levels"][0]
    streets = street_edges(first)
    walls = [e for e in first["edges"] if e not in party_edges(first, desc) and e["length"] >= ESCAPE_W + 1.2]
    walls.sort(key=lambda e: (e["index"] in streets, -e["length"], e["index"]))
    return [e["index"] for e in walls[:count]]


def _escape(wall, s, storey_h, first, top, full, flip):
    """Landing, flight up to the next storey and rails of ONE storey."""
    floor = wall.level["floor_y"]
    left, right = s - ESCAPE_W / 2, s + ESCAPE_W / 2
    wall.box("fit_metal", left, right, floor - .08, floor, .02, ESCAPE_D)
    if not top:
        a, b = (left + .45, right - .45) if flip else (right - .45, left + .45)
        wall.flight("fit_metal", a, floor + .04, b, floor + storey_h, ESCAPE_D - .08 - STAIR_W, ESCAPE_D - .08, .1)
    if not full:
        return
    for height in (.5, 1.0):
        wall.box("fit_metal", left, right, floor + height - .02, floor + height + .02, ESCAPE_D - .04, ESCAPE_D)
        for side in (left, right - .04):
            wall.box("fit_metal", side, side + .04, floor + height - .02, floor + height + .02, .02, ESCAPE_D - .04)
    for post in (left, s - .02, right - .04):
        wall.box("fit_metal", post, post + .04, floor, floor + .98, ESCAPE_D - .04, ESCAPE_D)
    if first:
        low = max(0.0, floor - storey_h) + 1.9
        for side in (right - .75, right - .35):
            wall.box("fit_metal", side, side + .04, low, floor - .08, ESCAPE_D - .1, ESCAPE_D - .06)
        rung = low + .2
        while rung < floor - .2:
            wall.box("fit_metal", right - .71, right - .35, rung, rung + .03, ESCAPE_D - .1, ESCAPE_D - .06)
            rung += .35


def _covers(wall, hole, fittings, density, full, random):
    """Shut some windows: a roller at a seeded height, or planks. Returns True when closed."""
    s0, s1, y0, y1 = (hole[k] for k in ("s0", "s1", "y0", "y1"))
    draw, share = random.random(), min(1.0, density * 2)
    rolled = fittings["rolled_shutters"] * share
    if hole.get("shop"):
        rolled = min(1.0, .25 + rolled)
    back, front = (-.06, -.015) if hole.get("blind") else (-.05, .0)
    if draw < rolled:
        low = y0 + (y1 - y0) * random.choice((0.0, 0.0, .25, .5))
        if full:
            wall.box("fit_shutter", s0, s1, low, y1, back, front)
        else:
            wall.sheet("fit_shutter", s0, s1, low, y1, .03)
        return True
    if not hole.get("shop") and draw < rolled + fittings["boarded"] * share:
        if not full:
            wall.sheet("fit_board", s0, s1, y0 + .1, y1 - .1, .03)
            return True
        planks = 4
        pitch = (y1 - y0) / planks
        for i in range(planks):
            if random.random() < .85:
                wall.box("fit_board", s0 - .06, s1 + .06, y0 + i * pitch + .02, y0 + (i + 1) * pitch - .03, .035, .06)
        return True
    return False


def _behind(panel, number, floor, levels, middle):
    """Is this window behind the wall's advertising panel?"""
    if panel is None:
        return False
    start = next(level["floor_y"] for level in levels if level["level"] == panel[0])
    return number >= panel[0] and floor < start + .4 + panel[3] and abs(middle - panel[1]) < panel[2] / 2 + .5


def _shop(wall, streets, full, style, signs=()):
    """Fascia for signs, shutter boxes and a grille in front of the open shop windows."""
    level, edge = wall.level, wall.edge
    if edge["index"] not in streets:
        return
    ring = offset_ring(level["outline"], level["ccw"], wall.outer)
    left, right = _span(ring, edge, wall.outer)
    bottom, top = shop_band(level, edge)
    if top - bottom >= .25:
        wall.box("shop", left + .1, right - .1, bottom, top, 0, .06)

    def case(s0, s1, y):
        """The roller's case — left out where a sign hangs."""
        if not any(sign["edge"] == edge["index"] and sign["s0"] < s1 + .1 and sign["s1"] > s0 - .1
                   and sign["y0"] < y + .24 and sign["y1"] > y for sign in signs):
            wall.box("fit_metal", s0 - .1, s1 + .1, y - .02, y + .24, .061, .28)

    for s0, s1 in edge.get("gates", ()):
        low, high = max(level["floor_y"], 0) + .06, level["floor_y"] + SHOP_HEAD
        wall.box("fit_shutter", s0, s1, low, high, 0, .04)
        for side in (s0 - .06, s1):
            wall.box("fit_metal", side, side + .06, low, high, 0, .08)
        if full:
            for i in range(1, 8):
                y = low + (high - low) * i / 8
                wall.box("fit_shutter", s0, s1, y - .02, y + .02, .04, .055)
        case(s0, s1, high)
    for hole in edge["openings"]:
        if hole["kind"] not in ("window", "door", "passage") or not (hole.get("shop") or not hole.get("blind")):
            continue
        case(hole["s0"], hole["s1"], hole["y1"])
        if full and hole.get("shop") and not hole.get("_closed"):
            count = max(2, round((hole["s1"] - hole["s0"]) / .22))
            for i in range(count + 1):
                s = hole["s0"] + (hole["s1"] - hole["s0"] - .025) * i / count
                wall.box("fit_metal", s, s + .025, hole["y0"], hole["y1"], .01, .035)


def _roof(facts, style, desc, info, fittings, density, full, parts):
    """Stair housing, water tank, antennas and vents on the biggest flat top."""
    from app.core.scene_recipe import _point_in_polygon
    from app.core.world_geometry import point_segment_distance
    top_level = max((flat["level"] for flat in info.get("flat_tops", [])), default=None)
    flats = [flat for flat in info.get("flat_tops", []) if flat["level"] == top_level]
    if not flats:
        return

    def area(ring):
        return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1]))) / 2
    flat = max(flats, key=lambda item: area(item["outline"]))
    ring, y = flat["outline"], flat["y"]
    xs, zs = [p[0] for p in ring], [p[1] for p in ring]
    taken: List = []
    margin = style["wall_thickness_m"] + .25

    def spot(tag, half):
        random = rng(desc.get("seed", 0), f"fit:roof:{tag}")
        for _ in range(24):
            x, z = random.uniform(min(xs), max(xs)), random.uniform(min(zs), max(zs))
            if not _point_in_polygon(x, z, ring):
                continue
            if min(point_segment_distance(x, z, *a, *b) for a, b in zip(ring, ring[1:] + ring[:1])) < half + margin:
                continue
            if any(abs(x - ox) < half + o + .3 and abs(z - oz) < half + o + .3 for ox, oz, o in taken):
                continue
            taken.append((x, z, half))
            return x, z
        return None

    def add(material, build):
        builder = PartBuilder("fitting", material, uv_size_m=2.0, protrudes=True)
        build(builder)
        parts.append(builder.part())

    place = spot("housing", 1.4)
    if place:
        x, z = place
        add("wall", lambda b: b.box([x, y + 1.25, z], [2.6, 2.5, 2.6]))
        add("fit_metal", lambda b: b.box([x, y + 2.55, z], [2.8, .1, 2.8]))
    if rng(desc.get("seed", 0), "fit:tank").random() < fittings["roof_tanks"]:
        place = spot("tank", 1.25)
        if place:
            x, z = place
            sides = 14 if full else 8
            add("fit_tank", lambda b: b.cylinder(x, z, y + 1.3, y + 3.3, 1.15, sides))
            add("fit_metal", lambda b: b.cylinder(x, z, y + 3.3, y + 3.85, 1.25, sides, r_top=0))
            for dx in (-.75, .75):
                for dz in (-.75, .75):
                    add("fit_metal", lambda b, dx=dx, dz=dz: b.box([x + dx, y + .65, z + dz], [.1, 1.3, .1]))
    for i in range(round(3 * fittings["antennas"])):
        place = spot(f"antenna{i}", .2)
        if place:
            x, z = place
            height = rng(desc.get("seed", 0), f"fit:antenna:{i}").uniform(2.5, 6)
            add("fit_metal", lambda b: b.box([x, y + height / 2, z], [.07, height, .07]))
            if full:
                for step in range(4):
                    add("fit_metal", lambda b, step=step: b.box([x, y + height - .15 - step * .3, z],
                                                               [1.1 - step * .18, .03, .03]))
    for i in range(round(6 * fittings["vents"] * min(1.0, density * 2))):
        place = spot(f"vent{i}", .55)
        if not place:
            continue
        x, z = place
        if i % 2:
            add("fit_unit", lambda b: b.box([x, y + .4, z], [1.0, .8, .9]))
        elif full:
            add("fit_unit", lambda b: b.cylinder(x, z, y, y + .9, .22, 8))
            add("fit_metal", lambda b: b.cylinder(x, z, y + .9, y + 1.1, .36, 8, r_top=.08))


def build_fittings(facts: Dict, style: Dict, desc: Dict, roof_info: Dict, *, tier: str,
                   uv_sizes=None) -> List[Part]:
    """All fittings of one tier. Facade parts are clipped at lower roofs like every other detail."""
    from app.core.hull_roofs import clip_detail
    fittings, full = style["fittings"], tier == "full"
    density = desc.get("overrides", {}).get("ornament_density", .5)
    share, seed = min(1.0, density * 2), desc.get("seed", 0)
    uv_sizes, parts = uv_sizes or {}, []
    levels = sorted(facts["levels"], key=lambda level: level["level"])
    escapes = {}
    if density > 0 and len(levels) > 1:
        for index in _escape_edges(facts, desc, fittings["fire_escapes"]):
            length = next(e["length"] for e in levels[0]["edges"] if e["index"] == index)
            half = ESCAPE_W / 2 + .4
            spot = _gap([(sign["s0"], sign["s1"]) for sign in facts.get("sign_spans", []) if sign["edge"] == index],
                        half - ESCAPE_W / 2, length - half + ESCAPE_W / 2, ESCAPE_W,
                        rng(seed, f"fit:escape:{index}"))
            if spot is not None:
                escapes[index] = spot
    signs = facts.get("sign_spans", [])
    streets = street_edges(levels[0]) if desc.get("overrides", {}).get("shopfront") else set()
    runs, panels = {}, {}
    for edge in levels[0]["edges"]:
        index = edge["index"]
        taken = _window_columns(facts, index)
        if index in escapes:
            taken.append((escapes[index] - ESCAPE_W / 2 - .1, escapes[index] + ESCAPE_W / 2 + .1))
        taken += [(sign["s0"] - .1, sign["s1"] + .1) for sign in signs if sign["edge"] == index]
        runs[index] = []
        for kind, width, material in (("pipes", .13, "fit_pipe"), ("cables", .2, "fit_metal")):
            random = rng(seed, f"fit:{kind}:{index}")
            for _ in range(round(fittings[kind] * share * max(1, edge["length"] / 8))):
                s = _gap(taken, .15, edge["length"] - .15, width, random)
                if s is not None:
                    runs[index].append((kind, s, width, material))
                    taken.append((s - width, s + width))
        random = rng(seed, f"fit:panel:{index}")
        if len(levels) >= 4 and random.random() < fittings["ad_panels"] * share and edge["length"] >= 5:
            width, start = random.uniform(1.8, 3.0), random.randrange(2, max(3, len(levels) - 1))
            blocked = [(sign["s0"] - .2, sign["s1"] + .2) for sign in signs if sign["edge"] == index]
            s = _gap(blocked, .4, edge["length"] - .4, width, random)
            if s is not None and not (index in escapes and abs(s - escapes[index]) < (width + ESCAPE_W) / 2 + .2):
                panels[index] = (levels[start]["level"], s, width, random.uniform(2.6, 4.6))
    # One pipe over the whole height where every storey repeats the outline.
    uniform = all(level["outline"] == levels[0]["outline"] for level in levels)
    for position, level in enumerate(levels):
        number, floor, top = level["level"], level["floor_y"], level["top_y"]
        outer = wall_offsets(style, number)[1]
        parties = party_edges(level, desc)
        for edge in level["edges"]:
            if edge in parties:
                continue
            index, wall = edge["index"], _Wall(level, edge, outer, uv_sizes, parts)
            escape = escapes.get(index)
            for hole in edge["openings"]:
                if hole["kind"] != "window":
                    continue
                random = rng(seed, f"fit:window:{number}:{index}:{hole.get('index', 0)}:{round(hole['s0'], 1)}")
                # A real room's window stays open: somebody may look through it.
                closed = bool(hole.get("blind")) and _covers(wall, hole, fittings, density, full, random)
                hole["_closed"] = closed
                middle = (hole["s0"] + hole["s1"]) / 2
                covered = any(sign["edge"] == index and sign["s0"] - .5 < middle < sign["s1"] + .5
                              and sign["y0"] < hole["y0"] and sign["y1"] > hole["y0"] - .7 for sign in signs)
                behind = covered or _behind(panels.get(index), number, floor, levels, middle) or escape is not None and abs(middle - escape) < ESCAPE_W / 2 + .5
                sill = hole["y0"] - floor
                if (full and number >= 1 and not behind and sill >= .7
                        and random.random() < fittings["ac_units"] * share):
                    shift = random.uniform(-.2, .2)
                    wall.box("fit_unit", middle + shift - .4, middle + shift + .4, hole["y0"] - .66, hole["y0"] - .12, .03, .36)
                    wall.box("fit_dark", middle + shift - .3, middle + shift + .16, hole["y0"] - .6, hole["y0"] - .18, .36, .372)
            if escape is not None and number >= 1 and escape + ESCAPE_W / 2 < edge["length"]:
                _escape(wall, escape, top - floor, number == 1, position == len(levels) - 1, full, number % 2 == 0)
            for kind, s, width, material in runs.get(index, []):
                if s >= edge["length"] or (uniform and position):
                    continue
                head = facts["eaves_y"] if uniform else top
                if kind == "pipes":
                    wall.box(material, s - .06, s + .06, max(0.0, floor), head, .02, .15)
                elif full:
                    for shift in (-.07, 0, .07):
                        wall.box(material, s + shift - .015, s + shift + .015, max(0.0, floor), head, .01, .05)
            if index in panels and panels[index][0] == number:
                _, s, width, height = panels[index]
                high = min(floor + .4 + height, facts["eaves_y"])
                wall.box("fit_panel", s - width / 2, s + width / 2, floor + .4, high, .24, .32)
                if full:
                    for low, up in ((floor + .34, floor + .4), (high, high + .06)):
                        wall.box("fit_metal", s - width / 2 - .06, s + width / 2 + .06, low, up, .2, .36)
                    for side in (s - width / 3, s + width / 3):
                        wall.box("fit_metal", side - .03, side + .03, floor + .8, floor + .86, .0, .24)
                        wall.box("fit_metal", side - .03, side + .03, high - .6, high - .54, .0, .24)
            if number == 0 and streets:
                _shop(wall, streets, full, style, signs)
    kept = []
    for part in parts:
        number = part.pop("fit_level")
        clipped = clip_detail(part, number, roof_info, style)
        if clipped is not None:
            kept.append(clipped)
    _roof(facts, style, desc, roof_info, fittings, density, full, kept)
    return kept
