"""Flight paths: drones, police drones, flying cars and an advertising blimp (Paket 6 stage 5).

One row of ``scenery`` (app/models/scenery.py), kind ``flight_path``: ``count``
vehicles spread evenly over one way. This module checks the spec (a wrong value
is refused, never clamped), rounds the way and builds the worldmap block
``flights`` (docs/schnittstellen-3d.md "Moving scenery"). Nothing here blocks
anybody. Where a vehicle is at a given second is app/core/motion_math.py's.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.viaduct import _HEX, _choice, _flag, _g, _known, _whole

KINDS: Tuple[str, ...] = ("drone", "police_drone", "air_car", "blimp")
ROUTES: Tuple[str, ...] = ("loop", "back_and_forth", "through")
FLIGHT_KEYS = ("kind", "points", "orbit", "route", "count", "speed_mps", "lights", "searchlight", "sound", "screen", "color")
#: Length of one vehicle in metres, and the radius its corners are rounded with.
BODY_M: Dict[str, float] = {"drone": 1.0, "police_drone": 1.4, "air_car": 4.8, "blimp": 40.0}
CORNER_M: Dict[str, float] = {"drone": 4.0, "police_drone": 4.0, "air_car": 25.0, "blimp": 80.0}
COLOR: Dict[str, str] = {"drone": "#3a3f46", "police_drone": "#1c2431", "air_car": "#5a6472", "blimp": "#8b93a1"}
MAX_POINTS = 32
MAX_COUNT = 12
MAX_LENGTH_M = 10000.0
MIN_LEG_M = 1.0
HEIGHT_M = (1.5, 400.0)
SPEED_MPS = (0.5, 80.0)
RADIUS_M = (3.0, 2000.0)
ORBIT_STEPS = 72
CURVE_STEPS = 8
#: The searchlight: key -> (lowest, highest, default).
SEARCH: Dict[str, Tuple[float, float, float]] = {"sweep_m": (0.0, 40.0, 8.0), "period_s": (4.0, 60.0, 12.0),
                                                 "cone_deg": (8.0, 40.0, 18.0), "brightness": (0.2, 3.0, 1.0)}
SEARCH_COLOR = "#e8f2ff"
#: What a searchlight of brightness 1 leaves on the ground (intensity / distance²), and its highest intensity.
SEARCH_LUX = 8.0
SEARCH_MAX = 20000.0
#: The largest picture on a blimp's flank (width, height).
SCREEN_FIT_M = (18.0, 6.5)


def _within(value: Any, limits: Sequence[float], key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not limits[0] <= value <= limits[1]:
        raise ValueError(f"'{key}' must be a number {limits[0]:g}…{limits[1]:g}")
    return round(float(value), 3)


def _coord(value: Any) -> bool:
    from app.models.world_props import MAX_COORD
    return not isinstance(value, bool) and isinstance(value, (int, float)) and abs(value) <= MAX_COORD


def _points(raw: Any) -> List[List[float]]:
    if not isinstance(raw, (list, tuple)) or not 2 <= len(raw) <= MAX_POINTS:
        raise ValueError(f"'points' must be 2…{MAX_POINTS} points [x, y, z]")
    out: List[List[float]] = []
    for i, p in enumerate(raw):
        if not isinstance(p, (list, tuple)) or len(p) != 3 or not _coord(p[0]) or not _coord(p[2]):
            raise ValueError(f"point {i + 1} must be [x, y, z]: world metres, y = metres above the ground there")
        out.append([round(float(p[0]), 2) + 0.0, _within(p[1], HEIGHT_M, f"y of point {i + 1}"), round(float(p[2]), 2) + 0.0])
    for i, (a, b) in enumerate(zip(out, out[1:])):
        if math.dist(a, b) < MIN_LEG_M:
            raise ValueError(f"points {i + 1} and {i + 2} must be at least {MIN_LEG_M:g} m apart")
    return out


def _orbit(raw: Any) -> Dict[str, Any]:
    raw = _known(raw, ("center", "radius", "height"), "orbit")
    center = raw.get("center")
    if not isinstance(center, (list, tuple)) or len(center) != 2 or not all(_coord(v) for v in center):
        raise ValueError("'orbit.center' must be [x, z] in world metres")
    return {"center": [round(float(v), 2) + 0.0 for v in center], "radius": _within(raw.get("radius"), RADIUS_M, "orbit.radius"),
            "height": _within(raw.get("height"), HEIGHT_M, "orbit.height")}


def _color(value: Any, default: str, key: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or not _HEX.match(value):
        raise ValueError(f"'{key}' must be #rrggbb")
    return value.lower()


def _searchlight(raw: Any) -> Optional[Dict[str, Any]]:
    if raw is None or raw is False:
        return None
    raw = _known({} if raw is True else raw, (*SEARCH, "color"), "searchlight (true or an object)")
    out: Dict[str, Any] = {k: d if raw.get(k) is None else _within(raw[k], (lo, hi), f"searchlight.{k}") for k, (lo, hi, d) in SEARCH.items()}
    return {**out, "color": _color(raw.get("color"), SEARCH_COLOR, "searchlight.color")}


def check_flight(raw: Any) -> Dict[str, Any]:
    """The canonical spec, or ValueError. That the screen exists is app/models/scenery.py's to check."""
    raw = _known(raw, FLIGHT_KEYS, "flight path")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise ValueError(f"'kind' must be one of {', '.join(KINDS)}")
    if (raw.get("points") is None) == (raw.get("orbit") is None):
        raise ValueError("give either 'points' or 'orbit'")
    hovers = kind in ("drone", "police_drone")
    if raw.get("orbit") is not None:
        points, orbit = None, _orbit(raw["orbit"])
        if raw.get("route") not in (None, "loop"):
            raise ValueError("an orbit is a loop — leave 'route' out")
        route = "loop"
        if orbit["radius"] < BODY_M[kind]:
            raise ValueError(f"'orbit.radius' must be at least {BODY_M[kind]:g} for a {kind}")
    else:
        points, orbit = _points(raw["points"]), None
        route = _choice({"route": raw.get("route") or ("back_and_forth" if hovers else "through")}, "route", ROUTES)
        if route == "back_and_forth" and not hovers:
            raise ValueError(f"a {kind} cannot turn on the spot — 'route' loop or through")
        if route == "loop" and len(points) < 3:
            raise ValueError("a loop needs three points or more")
        if route == "loop" and math.dist(points[0], points[-1]) < MIN_LEG_M:
            raise ValueError("a loop closes itself — leave the last point out, it is the first one again")
    screen = raw.get("screen")
    if screen is not None:
        if kind != "blimp":
            raise ValueError("only a blimp carries a 'screen'")
        if not isinstance(screen, str) or not screen.strip():
            raise ValueError("'screen' must be the prop id of a screen (create_screen)")
        screen = screen.strip()
    out = {"kind": kind, "points": points, "orbit": orbit, "route": route, "count": _whole(raw, "count", 1, MAX_COUNT, 1),
           "speed_mps": _within(raw.get("speed_mps"), SPEED_MPS, "speed_mps"), "lights": _flag(raw, "lights", True),
           "searchlight": _searchlight(raw.get("searchlight")), "sound": _flag(raw, "sound", hovers), "screen": screen,
           "color": _color(raw.get("color"), COLOR[kind], "color")}
    way = length_of(shape_of(out))
    if way > MAX_LENGTH_M:
        raise ValueError(f"the way is {way:.0f} m long — at most {MAX_LENGTH_M:g} m")
    cycle = way * (2 if route == "back_and_forth" else 1)
    if out["count"] > 1 and cycle / out["count"] < 2 * BODY_M[kind]:
        raise ValueError(f"{out['count']} of them do not fit on {way:.0f} m — fewer, or a longer way")
    return out


# ── Geometry ────────────────────────────────────────────────────────────

Point = Tuple[float, float, float]


def _toward(a: Sequence[float], b: Sequence[float], metres: float) -> Point:
    k = metres / math.dist(a, b)
    return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k)


def _rounded(pts: List[Point], loop: bool, radius: float) -> List[Point]:
    """Every corner as a quadratic curve that starts and ends ``radius`` before
    and behind it (at most half a leg); a loop ends where it begins."""
    n, out = len(pts), []
    for i, b in enumerate(pts):
        if not loop and i in (0, n - 1):
            out.append(b)
            continue
        a, c = pts[i - 1], pts[(i + 1) % n]
        cut = min(radius, math.dist(a, b) / 2, math.dist(b, c) / 2)
        start, end = _toward(b, a, cut), _toward(b, c, cut)
        for k in range(CURVE_STEPS + 1):
            u = k / CURVE_STEPS
            out.append(tuple((1 - u) ** 2 * s + 2 * u * (1 - u) * m + u * u * e for s, m, e in zip(start, b, end)))
    if loop:
        out.append(out[0])
    kept = [out[0]]
    for p in out[1:]:
        if math.dist(p, kept[-1]) > 1e-6:
            kept.append(p)
    return kept


def shape_of(spec: Dict[str, Any]) -> List[Point]:
    """The way over level ground: y = metres above it."""
    return _line(spec, lambda _x, _z: 0.0)


def line_of(spec: Dict[str, Any]) -> List[Point]:
    """The finished way in world metres. A point's y counts from the ground
    under it, an orbit's height from the ground at its centre."""
    from app.core.heightfield import world_height
    return _line(spec, world_height)


def _line(spec: Dict[str, Any], ground) -> List[Point]:
    if spec["orbit"]:
        (cx, cz), r = spec["orbit"]["center"], spec["orbit"]["radius"]
        y = ground(cx, cz) + spec["orbit"]["height"]
        ring = [(cx + r * math.sin(2 * math.pi * i / ORBIT_STEPS), y, cz + r * math.cos(2 * math.pi * i / ORBIT_STEPS))
                for i in range(ORBIT_STEPS)]
        return [*ring, ring[0]]
    pts = [(x, ground(x, z) + y, z) for x, y, z in spec["points"]]
    return _rounded(pts, spec["route"] == "loop", CORNER_M[spec["kind"]])


def length_of(line: Sequence[Sequence[float]]) -> float:
    return sum(math.dist(a, b) for a, b in zip(line, line[1:]))


def samples(line: Sequence[Point], step: float = 2.0) -> List[Point]:
    """The way in steps of at most ``step`` metres (for the collision hints)."""
    out = [line[0]]
    for a, b in zip(line, line[1:]):
        n = max(1, math.ceil(math.dist(a, b) / step))
        out += [_toward(a, b, math.dist(a, b) * i / n) for i in range(1, n + 1)]
    return out


# ── The worldmap ────────────────────────────────────────────────────────

def screen_row(ident: str, prop_id: str) -> Optional[Dict[str, Any]]:
    """The screen on a blimp's flank as a ``world_props`` row at the origin
    plus ``scale``; None when the prop is gone, has no model or is no screen."""
    from app.models.world_props import _prop_facts
    facts = _prop_facts(prop_id)
    motion = (facts["entries"][0].get("motion") or {}) if facts else {}
    if motion.get("kind") != "screen":
        return None
    dims = facts["entries"][0].get("dims") or {}
    width, height = float(dims.get("width_m") or 1), float(dims.get("height_m") or 1)
    return {"id": f"{ident}:screen", "prop_id": prop_id, "name": facts["name"], "x": 0.0, "z": 0.0, "yaw_deg": 0.0, "offset_y": 0.0,
            "max_m": facts["max_list"][0], "measure": "xyz", "fix_euler": {a: float(facts["rotations"][0].get(a) or 0) for a in "xyz"},
            "variants": facts["variant_maps"][0], "motion": motion, "width_m": width, "height_m": height,
            "scale": round(min(SCREEN_FIT_M[0] / width, SCREEN_FIT_M[1] / height), 4)}


def payload(ident: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    """One row of the worldmap's ``flights``."""
    from app.core.heightfield import world_height
    from app.core.stroke_stations import seed_hash
    line = line_of(spec)
    row = {"id": ident, "kind": spec["kind"], "line": [[round(v, 3) + 0.0 for v in p] for p in line], "route": spec["route"],
           "count": spec["count"], "speed_mps": spec["speed_mps"], "body_m": BODY_M[spec["kind"]], "lights": spec["lights"],
           "sound": spec["sound"], "color": spec["color"], "seed": seed_hash(ident) % 65536}
    search = spec["searchlight"]
    if search:
        up = [max(1.0, y - world_height(x, z)) for x, y, z in line]
        far = math.hypot(max(up), search["sweep_m"])
        row["searchlight"] = {"sweep_m": search["sweep_m"], "period_s": search["period_s"], "cone_deg": search["cone_deg"],
                              "color": search["color"], "range_m": round(2 * far, 2),
                              "intensity": round(min(SEARCH_MAX, search["brightness"] * SEARCH_LUX * (sum(up) / len(up)) ** 2), 2)}
    if spec["screen"]:
        screen = screen_row(ident, spec["screen"])
        if screen:
            row["screen"] = screen
    return row


def describe_flight(spec: Dict[str, Any]) -> str:
    name = spec["kind"].replace("_", " ") + ("s" if spec["count"] > 1 else "")
    if spec["orbit"]:
        o = spec["orbit"]
        way = f"circling ({_g(o['center'][0])},{_g(o['center'][1])}) at {_g(o['radius'])} m, {_g(o['height'])} m up"
    else:
        ys = [p[1] for p in spec["points"]]
        up = _g(ys[0]) if min(ys) == max(ys) else f"{_g(min(ys))}–{_g(max(ys))}"
        way = f"{spec['route'].replace('_', ' ')} over {_g(length_of(shape_of(spec)))} m, {up} m up"
    return (f"{spec['count']} {name} {way}, {_g(spec['speed_mps'])} m/s" + (", with searchlight" if spec["searchlight"] else "")
            + (f", screen {spec['screen']}" if spec["screen"] else "") + ("" if spec["lights"] else ", dark")
            + (", with sound" if spec["sound"] else ""))
