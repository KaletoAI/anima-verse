"""An elevated railway: a viaduct over the world and the trains on it (Paket 6 stage 4).

Both are rows of ``scenery`` (app/models/scenery.py), kinds ``viaduct`` and
``train_line``. This module checks their specs (a wrong value is refused, never
clamped), computes the finished geometry (docs/schnittstellen-3d.md "Moving
scenery": rounded line, level deck, pillars) and builds the worldmap block
``viaducts``. The pillars block walkers (app/core/walk_blockers.py); the deck
blocks nothing and nobody can stand on it. Where a train is, is a pure function
of the motion clock (app/core/motion_math.py): the client computes it.

Frame: world metres, yaw 0 = +z, 90 = +x; tracks count from the left of the
path's direction.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
STYLES = ("concrete", "steel", "brick")
#: (lowest, highest) of every number.
LIMITS: Dict[str, Tuple[float, float]] = {
    "deck_height_m": (4, 60), "width_m": (4.5, 20), "pillar_spacing_m": (6, 60), "pillar_size_m": (0.5, 5),
    "pillar_offset_m": (0, 60), "run_out_m": (0, 600),
    "interval_s": (20, 3600), "speed_mps": (2, 60), "offset_s": (0, 3600),
}
MAX_POINTS = 32
MAX_LENGTH_M = 3000.0
MIN_LEG_M = 5.0
MAX_TURN_DEG = 90.0
MAX_CARS = 12
#: Two tracks need this width.
TWO_TRACKS_M = 8.0
CORNER_RADIUS_M = 40.0
#: The arc of a corner is drawn in steps of at most this angle.
ARC_STEP_DEG = 4.0
DECK_THICK_M = 1.2
#: One car with its coupling; the room two trains of one line keep.
CAR_M = 18.0
TRAIN_GAP_M = 20.0
VIADUCT_KEYS = ("path", "deck_height_m", "width_m", "pillar_spacing_m", "pillar_size_m", "pillar_offset_m", "run_out_m",
                "track_count", "style")
TRAIN_KEYS = ("viaduct_id", "track", "interval_s", "offset_s", "length_cars", "speed_mps", "direction", "lights", "sound",
              "shake_lights", "color")


def _number(raw: Dict[str, Any], key: str, default: Optional[float] = None) -> float:
    value = raw.get(key)
    if value is None:
        if default is None:
            raise ValueError(f"'{key}' is required (a number)")
        return default
    lo, hi = LIMITS[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
        raise ValueError(f"'{key}' must be a number {lo:g}…{hi:g}")
    return round(float(value), 3)


def _whole(raw: Dict[str, Any], key: str, lo: int, hi: int, default: Optional[int] = None) -> int:
    value = raw.get(key, default)
    if value is None:
        value = default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value) or not lo <= value <= hi:
        raise ValueError(f"'{key}' must be a whole number {lo}…{hi}")
    return int(value)


def _flag(raw: Dict[str, Any], key: str, default: bool) -> bool:
    value = raw.get(key)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"'{key}' must be true or false")
    return value


def _choice(raw: Dict[str, Any], key: str, words: Sequence[str]) -> str:
    value = raw.get(key)
    if value is None:
        return words[0]
    if value not in words:
        raise ValueError(f"'{key}' must be one of {', '.join(words)}")
    return value


def _known(raw: Any, keys: Sequence[str], what: str) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"a {what} must be an object")
    extra = sorted(set(raw) - set(keys))
    if extra:
        raise ValueError(f"unknown key {extra[0]!r} — a {what} takes {', '.join(keys)}")
    return raw


def _path(raw: Any) -> List[List[float]]:
    from app.models.world_props import MAX_COORD
    if not isinstance(raw, (list, tuple)) or not 2 <= len(raw) <= MAX_POINTS:
        raise ValueError(f"'path' must be 2…{MAX_POINTS} points [x, z]")
    out: List[List[float]] = []
    for i, p in enumerate(raw):
        if (not isinstance(p, (list, tuple)) or len(p) != 2
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not abs(v) <= MAX_COORD for v in p)):
            raise ValueError(f"path point {i + 1} must be [x, z] in world metres")
        out.append([round(float(v), 2) + 0.0 for v in p])
    for i in range(1, len(out)):
        if math.dist(out[i - 1], out[i]) < MIN_LEG_M:
            raise ValueError(f"path points {i} and {i + 1} must be at least {MIN_LEG_M:g} m apart")
    for i in range(1, len(out) - 1):
        turn = abs(math.degrees(_turn(out[i - 1], out[i], out[i + 1])))
        if turn > MAX_TURN_DEG + 1e-6:
            raise ValueError(f"the path turns by {turn:.0f}° at point {i + 1} — a railway turns by at most {MAX_TURN_DEG:g}°, "
                             "spread the bend over more points")
    return out


def check_viaduct(raw: Any) -> Dict[str, Any]:
    """The canonical spec of a viaduct, or ValueError."""
    raw = _known(raw, VIADUCT_KEYS, "viaduct")
    tracks = _whole(raw, "track_count", 1, 2, 1)
    width = _number(raw, "width_m")
    if tracks == 2 and width < TWO_TRACKS_M:
        raise ValueError(f"two tracks need 'width_m' of at least {TWO_TRACKS_M:g}")
    spacing, size = _number(raw, "pillar_spacing_m"), _number(raw, "pillar_size_m")
    if size > width:
        raise ValueError("'pillar_size_m' must not be wider than the deck ('width_m')")
    if size > spacing / 2:
        raise ValueError("'pillar_size_m' must be at most half of 'pillar_spacing_m'")
    offset = _number(raw, "pillar_offset_m", round(spacing / 2, 3))
    if offset > spacing:
        raise ValueError("'pillar_offset_m' must not be larger than 'pillar_spacing_m'")
    out = {"path": _path(raw.get("path")), "deck_height_m": _number(raw, "deck_height_m"), "width_m": width,
           "pillar_spacing_m": spacing, "pillar_size_m": size, "pillar_offset_m": offset,
           "run_out_m": _number(raw, "run_out_m", 0.0), "track_count": tracks, "style": _choice(raw, "style", STYLES)}
    length = length_of(line_of(out))
    if length > MAX_LENGTH_M:
        raise ValueError(f"the viaduct is {length:.0f} m long with its run-out — at most {MAX_LENGTH_M:g} m")
    return out


def check_train(raw: Any) -> Dict[str, Any]:
    """The canonical spec of a train line, or ValueError. That the viaduct
    exists and its track is free is app/models/scenery.py's to check."""
    raw = _known(raw, TRAIN_KEYS, "train line")
    vid = raw.get("viaduct_id")
    if not isinstance(vid, str) or not vid.strip():
        raise ValueError("'viaduct_id' is required (the id place_viaduct answered with)")
    interval, speed, cars = _number(raw, "interval_s"), _number(raw, "speed_mps"), _whole(raw, "length_cars", 1, MAX_CARS)
    if interval * speed < cars * CAR_M + TRAIN_GAP_M:
        raise ValueError(f"the trains would run into each other: at {speed:g} m/s a train of {cars * CAR_M:g} m needs "
                         f"'interval_s' of at least {math.ceil((cars * CAR_M + TRAIN_GAP_M) / speed)}")
    offset = _number(raw, "offset_s", 0.0)
    if offset >= interval:
        raise ValueError("'offset_s' must be smaller than 'interval_s'")
    color = raw.get("color")
    if color is None:
        color = "#8d99a6"
    if not isinstance(color, str) or not _HEX.match(color):
        raise ValueError("'color' must be #rrggbb")
    return {"viaduct_id": vid.strip(), "track": _whole(raw, "track", 1, 2, 1), "interval_s": interval, "offset_s": offset,
            "length_cars": cars, "speed_mps": speed, "direction": _choice(raw, "direction", ("forward", "back")),
            "lights": _flag(raw, "lights", True), "sound": _flag(raw, "sound", True),
            "shake_lights": _flag(raw, "shake_lights", False), "color": color.lower()}


# ── Geometry ────────────────────────────────────────────────────────────

def _turn(a: Sequence[float], b: Sequence[float], c: Sequence[float]) -> float:
    """The signed angle the path turns by at b (radians)."""
    u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
    return math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])


def line_of(spec: Dict[str, Any]) -> List[Tuple[float, float]]:
    """The centre line: every corner an arc of 40 m radius (less where a leg
    is short: an arc takes at most half of it), both ends run out straight."""
    pts = [tuple(p) for p in spec["path"]]
    out: List[Tuple[float, float]] = [pts[0]]
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        turn = _turn(a, b, c)
        if abs(turn) < 1e-6:
            continue
        back, ahead = math.dist(a, b), math.dist(b, c)
        half = math.tan(abs(turn) / 2)
        cut = min(CORNER_RADIUS_M * half, back / 2, ahead / 2)
        radius = cut / half
        u, v = ((b[0] - a[0]) / back, (b[1] - a[1]) / back), ((c[0] - b[0]) / ahead, (c[1] - b[1]) / ahead)
        start = (b[0] - u[0] * cut, b[1] - u[1] * cut)
        side = 1.0 if turn > 0 else -1.0
        centre = (start[0] - side * u[1] * radius, start[1] + side * u[0] * radius)
        steps = max(1, math.ceil(math.degrees(abs(turn)) / ARC_STEP_DEG))
        rx, rz = start[0] - centre[0], start[1] - centre[1]
        for i in range(steps + 1):
            at = turn * i / steps
            out.append((centre[0] + rx * math.cos(at) - rz * math.sin(at), centre[1] + rx * math.sin(at) + rz * math.cos(at)))
        assert math.dist(out[-1], (b[0] + v[0] * cut, b[1] + v[1] * cut)) < 1e-6
    out.append(pts[-1])
    kept = [out[0]]
    for p in out[1:]:
        if math.dist(p, kept[-1]) > 1e-6:
            kept.append(p)
    run = float(spec["run_out_m"])
    if run:
        def beyond(end: Tuple[float, float], inner: Tuple[float, float]) -> Tuple[float, float]:
            d = math.dist(end, inner)
            return (end[0] + (end[0] - inner[0]) / d * run, end[1] + (end[1] - inner[1]) / d * run)
        kept = [beyond(kept[0], kept[1]), *kept, beyond(kept[-1], kept[-2])]
    return kept


def length_of(line: Sequence[Sequence[float]]) -> float:
    return sum(math.dist(a, b) for a, b in zip(line, line[1:]))


def at_length(line: Sequence[Sequence[float]], s: float) -> Tuple[float, float, float]:
    """(x, z, yaw in degrees) of the line at arc length s (held at its ends)."""
    left = max(0.0, s)
    for a, b in zip(line, line[1:]):
        d = math.dist(a, b)
        if left <= d or b is line[-1]:
            k = min(1.0, left / d)
            return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k,
                    math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360)
        left -= d
    raise ValueError("a line needs two points")


def pillars_of(spec: Dict[str, Any]) -> List[Tuple[float, float, float]]:
    """(x, z, yaw) of every pillar: the first ``pillar_offset_m`` behind the
    first path point, then one per spacing, both ways into the run-out."""
    line = line_of(spec)
    total, spacing = length_of(line), float(spec["pillar_spacing_m"])
    first = (float(spec["run_out_m"]) + float(spec["pillar_offset_m"])) % spacing
    return [at_length(line, first + k * spacing) for k in range(int((total - first) / spacing + 1e-9) + 1)]


def tracks_of(spec: Dict[str, Any]) -> List[float]:
    """Metres of each track from the centre line, + = to the right of the path."""
    return [0.0] if spec["track_count"] == 1 else [-float(spec["width_m"]) / 4, float(spec["width_m"]) / 4]


def deck_y(spec: Dict[str, Any]) -> float:
    """The level of the rails: ``deck_height_m`` above the highest ground on
    the authored path (its points and the pillars between them)."""
    from app.core.heightfield import world_height
    core = {**spec, "run_out_m": 0.0}
    spots = [*(tuple(p) for p in spec["path"]), *((x, z) for x, z, _ in pillars_of(core))]
    return max(world_height(x, z) for x, z in spots) + float(spec["deck_height_m"])


def pillar_boxes(vid: str, spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The walk-blocker boxes of the pillars (app/core/walk_blockers.py)."""
    half = round(float(spec["pillar_size_m"]) / 2, 3)
    return [{"id": f"{vid}:{i}", "src": "viaduct", "x": round(x, 3) + 0.0, "z": round(z, 3) + 0.0, "yaw_deg": round(yaw, 2) % 360,
             "half_w": half, "half_d": half} for i, (x, z, yaw) in enumerate(pillars_of(spec))]


def payload(vid: str, spec: Dict[str, Any], trains: List[Tuple[str, Dict[str, Any]]]) -> Dict[str, Any]:
    """One row of the worldmap's ``viaducts``: finished geometry, no rule left to the client."""
    from app.core.stroke_stations import seed_hash
    tracks = tracks_of(spec)
    return {"id": vid, "style": spec["style"], "line": [[round(x, 3) + 0.0, round(z, 3) + 0.0] for x, z in line_of(spec)],
            "deck_y": round(deck_y(spec), 3), "width_m": spec["width_m"], "thick_m": DECK_THICK_M,
            "pillar_size_m": spec["pillar_size_m"],
            "pillars": [[b["x"], b["z"], b["yaw_deg"]] for b in pillar_boxes(vid, spec)], "tracks": tracks,
            "trains": [{"id": tid, "offset_m": tracks[t["track"] - 1], "reverse": t["direction"] == "back",
                        "cars": t["length_cars"], "car_m": CAR_M,
                        **{k: t[k] for k in ("interval_s", "offset_s", "speed_mps", "lights", "sound", "shake_lights", "color")},
                        "seed": seed_hash(tid) % 65536} for tid, t in trains]}


# ── Words ───────────────────────────────────────────────────────────────

def _g(v: float) -> str:
    return f"{round(float(v), 2):g}"


def describe_viaduct(spec: Dict[str, Any]) -> str:
    n = len(pillars_of(spec))
    return (f"{spec['style']} viaduct {_g(length_of(line_of(spec)))} m, rails {_g(spec['deck_height_m'])} m up, {_g(spec['width_m'])} m wide, "
            f"{n} pillars every {_g(spec['pillar_spacing_m'])} m, {spec['track_count']} track{'s' if spec['track_count'] > 1 else ''}"
            + (f", runs out {_g(spec['run_out_m'])} m at both ends" if spec["run_out_m"] else ""))


def describe_train(spec: Dict[str, Any]) -> str:
    return (f"train of {spec['length_cars']} cars every {_g(spec['interval_s'])} s at {_g(spec['speed_mps'])} m/s, track {spec['track']} {spec['direction']}"
            + ("" if spec["lights"] else ", dark") + ("" if spec["sound"] else ", silent") + (", shakes the lights" if spec["shake_lights"] else ""))
