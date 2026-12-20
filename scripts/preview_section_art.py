"""Preview and validate ``section_view.art`` drawings against Anima's schema.

Usage:
    ./.venv/bin/python scripts/preview_section_art.py <art.json> [-o out.jpg]
    ./.venv/bin/python scripts/preview_section_art.py <art.json> --baseline -o compare.jpg
    ./.venv/bin/python scripts/preview_section_art.py --compare <base.json> <cand.json> -o compare.jpg
    ./.venv/bin/python scripts/preview_section_art.py <art.json> --json-only --strict

No server, world DB, or ``STORAGE_DIR`` is required. Every channel/part entry
and layer is validated through ``app.core.section_art`` (``_entry``); dropped
entries or layers are reported loudly on stderr.

Mirrors the native Godot client renderer (420x296 viewport, Gouraud triangle
rasterization, ear-clipping triangulation) so authors can run fast
review-and-refine loops without restarting Godot:
  - native/Core/Figures/SectionArt.cs
  - native/Core/Figures/SectionView.cs
  - native/Figures/SectionCanvas.cs
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# Constants from SectionViewWindow.cs & SectionCanvas.cs
WINDOW_W = 420
VIEWPORT_H = 296
STRIP_H = 44
PICTURE_H = VIEWPORT_H - STRIP_H  # 252
FRAME_MARGIN_PX = 18

BG_COLOR = (0x15, 0x13, 0x1A, 255)
STRIP_BG = (0x1B, 0x18, 0x20, 255)
TRACK_COL = (0x2C, 0x28, 0x33, 255)
BAR_FILL = (0xE7, 0xA6, 0x9C, 255)
MUTED_COL = (0x8F, 0x87, 0x9B, 255)
TEXT_COL = (0xCF, 0xC8, 0xD8, 255)
STRETCH_LOW = (0x8F, 0xB3, 0x9A)
STRETCH_HIGH = (0xE0, 0x70, 0x5A)

# Constants from SectionView.cs
ALIGN_GAIN = 3.0
KERNEL_WIDTH = 1.5
MAX_GAP_SHARE = 0.5
STATIONS = 64
MIN_FOCUS_M = 0.04
MIN_UP_SHARE = 0.25
ROOT_FADE_RADII = 0.6
SMOOTH_STEPS = 6
DEFAULT_STRETCH_FULL = 2.0


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else (hi if x > hi else x)


@dataclass(frozen=True)
class Color:
    r: float
    g: float
    b: float
    a: float = 1.0

    @staticmethod
    def parse(text: Optional[str]) -> Optional["Color"]:
        if not isinstance(text, str) or len(text) not in (7, 9) or text[0] != "#":
            return None
        try:
            r = int(text[1:3], 16) / 255.0
            g = int(text[3:5], 16) / 255.0
            b = int(text[5:7], 16) / 255.0
            a = int(text[7:9], 16) / 255.0 if len(text) == 9 else 1.0
            return Color(r, g, b, a)
        except ValueError:
            return None

    def lerp(self, other: "Color", t: float) -> "Color":
        if not math.isfinite(t):
            t = 0.0
        t = clamp(t, 0.0, 1.0)
        return Color(
            self.r + (other.r - self.r) * t,
            self.g + (other.g - self.g) * t,
            self.b + (other.b - self.b) * t,
            self.a + (other.a - self.a) * t,
        )

    def with_alpha(self, k: float) -> "Color":
        return Color(self.r, self.g, self.b, self.a * clamp(k, 0.0, 1.0))

    def rgba_u8(self) -> Tuple[int, int, int, int]:
        return (
            int(round(clamp(self.r, 0, 1) * 255)),
            int(round(clamp(self.g, 0, 1) * 255)),
            int(round(clamp(self.b, 0, 1) * 255)),
            int(round(clamp(self.a, 0, 1) * 255)),
        )


WHITE = Color(1, 1, 1, 1)


@dataclass(frozen=True)
class V3:
    x: float
    y: float
    z: float

    def __add__(self, o: "V3") -> "V3":
        return V3(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o: "V3") -> "V3":
        return V3(self.x - o.x, self.y - o.y, self.z - o.z)

    def __mul__(self, s: float) -> "V3":
        return V3(self.x * s, self.y * s, self.z * s)

    def dot(self, o: "V3") -> float:
        return self.x * o.x + self.y * o.y + self.z * o.z

    def cross(self, o: "V3") -> "V3":
        return V3(
            self.y * o.z - self.z * o.y,
            self.z * o.x - self.x * o.z,
            self.x * o.y - self.y * o.x,
        )

    def length(self) -> float:
        return math.sqrt(self.dot(self))

    def normalized(self) -> "V3":
        l = self.length()
        return self * (1.0 / l) if l > 1e-12 else V3(1, 0, 0)


@dataclass(frozen=True)
class S2:
    x: float
    y: float

    def __add__(self, o: "S2") -> "S2":
        return S2(self.x + o.x, self.y + o.y)

    def __sub__(self, o: "S2") -> "S2":
        return S2(self.x - o.x, self.y - o.y)

    def __mul__(self, s: float) -> "S2":
        return S2(self.x * s, self.y * s)

    def length(self) -> float:
        return math.hypot(self.x, self.y)


@dataclass(frozen=True)
class ArtPoint:
    x: float
    v: float
    along: str = "fraction"


@dataclass
class Gradient:
    along_x: bool
    stops: List[Tuple[float, Color]]
    signed: bool = False

    def at(self, value: float) -> Color:
        if not self.stops:
            return WHITE
        if value <= self.stops[0][0]:
            return self.stops[0][1]
        for i in range(1, len(self.stops)):
            at_i, col_i = self.stops[i]
            if value <= at_i:
                at_p, col_p = self.stops[i - 1]
                span = at_i - at_p
                t = (value - at_p) / span if span > 0 else 1.0
                return col_p.lerp(col_i, t)
        return self.stops[-1][1]


@dataclass
class ArtLayer:
    shape: str
    points: List[ArtPoint] = field(default_factory=list)
    center: ArtPoint = ArtPoint(0.0, 0.0, "fraction")
    rx: float = 0.0
    rv: float = 0.0
    mirror: bool = False
    over: bool = False
    fill: Optional[Color] = None
    stroke: Optional[Color] = None
    width: float = 1.5
    stretch_fill: Optional[Color] = None
    stretch_stroke: Optional[Color] = None
    gradient: Optional[Gradient] = None
    repeat_count: int = 1
    repeat_step: float = 0.0
    when: str = "always"
    sharp: bool = False
    flatten: bool = False


@dataclass
class ArtEntry:
    keys: List[str]
    up: str = "body_front"
    rest_lumen: float = 1.0
    stretch_full: float = DEFAULT_STRETCH_FULL
    axis_curve: List[ArtPoint] = field(default_factory=list)
    profile: List[ArtPoint] = field(default_factory=list)
    body_fill: Optional[Color] = None
    body_stroke: Optional[Color] = None
    body_width: float = 1.5
    body_gradient: Optional[Gradient] = None
    layers: List[ArtLayer] = field(default_factory=list)


# Exact FallbackChannel & FallbackPart from SectionArt.cs
_WALL = Color(0xB8 / 255, 0x70 / 255, 0x6A / 255)
_LUMEN = Color(0x3B / 255, 0x1F / 255, 0x26 / 255)
_EDGE = Color(0xE7 / 255, 0xA6 / 255, 0x9C / 255)
_PART = Color(0xF1 / 255, 0xDC / 255, 0xC0 / 255)
_PART_EDGE = Color(0xFF / 255, 0xF4 / 255, 0xE2 / 255)
_STRETCH = Color(0xE0 / 255, 0x8A / 255, 0x7A / 255)


def _capsule_profile() -> List[ArtPoint]:
    pts = [ArtPoint(0.0, 1.0, "fraction")]
    for i in range(9):
        phi = i * math.pi / 16.0
        pts.append(ArtPoint(1.0 - math.sin(phi), math.cos(phi), "tip"))
    return pts


FALLBACK_CHANNEL = ArtEntry(
    keys=[],
    up="body_front",
    rest_lumen=1.0,
    stretch_full=DEFAULT_STRETCH_FULL,
    layers=[
        ArtLayer(
            shape="polygon",
            points=[
                ArtPoint(0, 1, "fraction"),
                ArtPoint(-1.0, 1.0, "end"),
                ArtPoint(-1.0, 2.6, "end"),
                ArtPoint(0, 2.6, "fraction"),
            ],
            fill=_WALL,
            stretch_fill=_STRETCH,
            mirror=True,
            sharp=True,
        ),
        ArtLayer(
            shape="polygon",
            points=[
                ArtPoint(1, 1, "fraction"),
                ArtPoint(-1.0, 1.0, "end"),
                ArtPoint(-1.0, -1.0, "end"),
                ArtPoint(1, -1, "fraction"),
            ],
            fill=_WALL,
            stretch_fill=_STRETCH,
            sharp=True,
        ),
        ArtLayer(
            shape="polygon",
            points=[
                ArtPoint(0, 1, "fraction"),
                ArtPoint(1, 1, "fraction"),
                ArtPoint(1, -1, "fraction"),
                ArtPoint(0, -1, "fraction"),
            ],
            fill=_LUMEN,
            sharp=True,
        ),
        ArtLayer(
            shape="polyline",
            points=[
                ArtPoint(0, 1, "fraction"),
                ArtPoint(1, 1, "fraction"),
                ArtPoint(1, -1, "fraction"),
                ArtPoint(0, -1, "fraction"),
            ],
            stroke=_EDGE,
            width=2.0,
            sharp=True,
        ),
    ],
)

FALLBACK_PART = ArtEntry(
    keys=[],
    up="",
    profile=_capsule_profile(),
    body_fill=_PART,
    body_stroke=_PART_EDGE,
    body_width=1.5,
)


def _parse_gradient(raw: Optional[dict]) -> Optional[Gradient]:
    if not isinstance(raw, dict) or not isinstance(raw.get("stops"), list):
        return None
    stops = []
    for s in raw["stops"]:
        if isinstance(s, list) and len(s) == 2 and isinstance(s[0], (int, float)):
            c = Color.parse(s[1])
            if c is not None:
                stops.append((float(s[0]), c))
    if not stops:
        return None
    stops.sort(key=lambda t: t[0])
    along_x = raw.get("axis") == "x"
    signed = (not along_x) and (raw.get("signed") is True)
    return Gradient(along_x=along_x, stops=stops, signed=signed)


def _parse_points(raw: Optional[list], default_along: str, channel: bool) -> List[ArtPoint]:
    allowed = {"fraction", "open", "end"} if channel else {"fraction", "tip", "root"}
    pts = []
    for p in raw or []:
        if not isinstance(p, list) or len(p) not in (2, 3):
            continue
        along = p[2] if len(p) == 3 and p[2] in allowed else default_along
        pts.append(ArtPoint(float(p[0]), float(p[1]), along))
    return pts


def parse_entry(raw: dict, channel: bool) -> ArtEntry:
    keys_field = "ids" if channel else "ops"
    allowed = {"fraction", "open", "end"} if channel else {"fraction", "tip", "root"}
    default_along = raw.get("along") if raw.get("along") in allowed else "fraction"
    layers: List[ArtLayer] = []
    for l in raw.get("layers") or []:
        if len(layers) >= 64:
            break
        la = l.get("along") if l.get("along") in allowed else default_along
        shape = l.get("shape")
        if shape not in ("polygon", "polyline", "ellipse"):
            continue
        if shape == "ellipse":
            c, r = l["center"], l["radii"]
            layer = ArtLayer(
                shape="ellipse",
                center=ArtPoint(float(c[0]), float(c[1]), la),
                rx=float(r[0]),
                rv=float(r[1]),
            )
        else:
            layer = ArtLayer(shape=shape, points=_parse_points(l.get("points"), la, channel))
        layer.fill = Color.parse(l.get("fill"))
        layer.stroke = Color.parse(l.get("stroke"))
        layer.stretch_fill = Color.parse(l.get("stretch_fill"))
        layer.stretch_stroke = Color.parse(l.get("stretch_stroke"))
        layer.gradient = _parse_gradient(l.get("gradient"))
        layer.width = float(l.get("width", 1.5))
        layer.mirror = bool(l.get("mirror") is True)
        layer.over = bool(channel and l.get("z") == "over")
        layer.sharp = bool(l.get("sharp") is True)
        layer.flatten = bool(channel and l.get("flatten") is True)
        layer.when = l.get("when", "always") if l.get("when") in ("always", "engaged", "apart") else "always"
        rep = l.get("repeat")
        if isinstance(rep, dict):
            layer.repeat_count = int(clamp(round(float(rep.get("count", 1))), 1, 64))
            layer.repeat_step = float(rep.get("step", 0.0))
        layers.append(layer)
    profile = [] if channel else _parse_points(raw.get("profile"), default_along, False)
    if not channel and len(profile) < 2:
        profile = list(FALLBACK_PART.profile)
    body_fill = None if channel else (Color.parse(raw.get("fill")) or (FALLBACK_PART.body_fill if not layers else None))
    body_stroke = None if channel else Color.parse(raw.get("stroke"))
    body_grad = None if channel else _parse_gradient(raw.get("gradient"))
    return ArtEntry(
        keys=list(raw.get(keys_field) or []),
        up=raw.get("up") or ("body_front" if channel else ""),
        rest_lumen=float(raw.get("rest_lumen", 1.0)),
        stretch_full=float(raw.get("stretch_full", DEFAULT_STRETCH_FULL)),
        axis_curve=_parse_points(raw.get("axis_curve"), default_along, True) if channel else [],
        profile=profile,
        body_fill=body_fill,
        body_stroke=body_stroke,
        body_width=float(raw.get("width", 1.5)),
        body_gradient=body_grad,
        layers=layers,
    )


@dataclass
class SectionInput:
    channel_id: str
    opening: V3
    axis: V3
    depth: float
    radius: float
    part_op: str
    segments: List[Tuple[V3, V3, float]]
    engagement: float
    engaged: bool
    body_up: Optional[V3] = V3(0, 1, 0)
    body_front: Optional[V3] = V3(0, 0, 1)
    head_up: Optional[V3] = None


@dataclass
class SectionShape:
    points: List[S2]
    colors: List[Color]
    filled: bool
    closed: bool
    width: float = 1.5
    group: int = 0


@dataclass
class SectionScene:
    shapes: List[SectionShape] = field(default_factory=list)
    engaged: bool = False
    depth_share: float = 0.0
    stretch_max: float = 1.0
    part_to_rest: float = 1.0
    gap_m: float = 0.0
    part_len_m: float = 0.0
    rest_radius_m: float = 0.0
    depth_m: float = 0.0
    min_x: float = 0.0
    min_y: float = 0.0
    max_x: float = 0.0
    max_y: float = 0.0
    skipped: int = 0


@dataclass(frozen=True)
class ViewBox:
    cx: float
    cy: float
    scale: float


@dataclass(frozen=True)
class AV:
    a: float
    v: float
    x: float


class SectionPart:
    def __init__(self, arc: List[float], pos: List[S2], radii: List[float]):
        self._arc = arc
        self._pos = pos
        self._r = radii
        self.max_radius = max(radii)

    @property
    def length(self) -> float:
        return self._arc[-1]

    @property
    def root_radius(self) -> float:
        return self._r[0]

    @property
    def tip_radius(self) -> float:
        return self._r[-1]

    @staticmethod
    def drawn_radius(segments: Sequence[Tuple[V3, V3, float]]) -> float:
        rs = sorted(max(0.0, s[2]) for s in segments)
        if not rs:
            return 0.0
        n = len(rs)
        return rs[n // 2] if n % 2 == 1 else 0.5 * (rs[n // 2 - 1] + rs[n // 2])

    @staticmethod
    def of(segments: Sequence[Tuple[V3, V3, float]], project: Callable[[V3], S2]) -> Optional["SectionPart"]:
        if not segments:
            return None
        r_drawn = SectionPart.drawn_radius(segments)
        pts3 = [s[0] for s in segments] + [segments[-1][1]]
        radii = [r_drawn] * len(pts3)
        last = segments[-1][1] - segments[-1][0]
        last_len = last.length()
        if last_len <= 1e-9:
            return None
        pts3.append(segments[-1][1] + last * (r_drawn / last_len))
        radii.append(r_drawn)
        arc = [0.0]
        for i in range(1, len(pts3)):
            arc.append(arc[-1] + (pts3[i] - pts3[i - 1]).length())
        if arc[-1] <= 1e-6:
            return None
        pos = [project(p) for p in pts3]
        return SectionPart(arc, pos, radii)

    def arc_of(self, x: float, along: str) -> float:
        if along == "tip":
            return self.length - x * self.tip_radius
        if along == "root":
            return x * self.root_radius
        return x * self.length

    def radius_at(self, arc: float) -> float:
        if arc <= 0:
            return self._r[0]
        for i in range(1, len(self._arc)):
            if arc <= self._arc[i]:
                span = self._arc[i] - self._arc[i - 1]
                return self._r[i - 1] + (self._r[i] - self._r[i - 1]) * (arc - self._arc[i - 1]) / span if span > 0 else self._r[i]
        return self._r[-1]

    def _dir(self, a: int, b: int) -> S2:
        d = self._pos[b] - self._pos[a]
        l = d.length()
        span = self._arc[b] - self._arc[a]
        return d * (1.0 / span) if l > 1e-12 and span > 1e-12 else S2(1, 0)

    def position_at(self, arc: float) -> S2:
        if arc <= 0:
            return self._pos[0] + self._dir(0, 1) * arc
        for i in range(1, len(self._arc)):
            if arc <= self._arc[i]:
                span = self._arc[i] - self._arc[i - 1]
                t = (arc - self._arc[i - 1]) / span if span > 0 else 1.0
                return self._pos[i - 1] + (self._pos[i] - self._pos[i - 1]) * t
        return self._pos[-1] + self._dir(len(self._arc) - 2, len(self._arc) - 1) * (arc - self._arc[-1])

    def tangent_at(self, arc: float) -> S2:
        h = max(1e-4, 0.5 * self.radius_at(arc))
        d = self.position_at(arc + h) - self.position_at(arc - h)
        l = d.length()
        return d * (1.0 / l) if l > 1e-12 else S2(1, 0)

    def map_arc(self, arc: float, v: float) -> S2:
        t = self.tangent_at(arc)
        return self.position_at(arc) + S2(-t.y, t.x) * (v * self.radius_at(arc))


def stretch_ratio(hw: float, rest: float) -> float:
    return hw / rest if rest > 0 else 1.0


def wall_radius(v: float, rest: float, hw: float) -> float:
    if v <= 1.0:
        return v * hw
    return math.sqrt(hw * hw + (v * v - 1.0) * rest * rest)


def flatten_v(v: float, stretch: float) -> float:
    if v <= 1.0:
        return v
    return 1.0 + (v - 1.0) / max(1.0, stretch * stretch)


def kernel(d: float) -> float:
    a = abs(d)
    return 0.0 if a >= 1.0 else 0.5 * (1.0 + math.cos(math.pi * a))


def _kernel_of(rest: float, stations: List[Tuple[float, float, float]]) -> float:
    hw = rest
    for s in stations:
        hw = max(hw, s[2])
    return KERNEL_WIDTH * hw


def lumen_half_width(a: float, rest: float, stations: List[Tuple[float, float, float]], engagement: float) -> float:
    if engagement <= 0 or not stations:
        return rest
    k = _kernel_of(rest, stations)
    best = 0.0
    for sa, _, shw in stations:
        if sa < -rest:
            continue
        e = shw - rest
        if e > 0:
            best = max(best, e * kernel((a - sa) / k))
    for i in range(len(stations) - 1):
        p, q = stations[i], stations[i + 1]
        if p[0] < -rest and q[0] < -rest:
            continue
        lo, hi = min(p[0], q[0]), max(p[0], q[0])
        if a < lo or a > hi or hi - lo <= 1e-12:
            continue
        hw = p[2] + (q[2] - p[2]) * (a - p[0]) / (q[0] - p[0])
        best = max(best, hw - rest)
    return rest + min(1.0, engagement) * best


def follow_factor(a: float, rest: float, stations: List[Tuple[float, float, float]], engagement: float) -> float:
    if engagement <= 0 or not stations:
        return 0.0
    k = _kernel_of(rest, stations)
    best = 0.0
    for sa, _, _ in stations:
        if sa >= 0:
            best = max(best, kernel((a - sa) / k))
    return min(1.0, engagement) * best


def _interp_sorted(items: List[Tuple[float, float]], x: float, default: float = 0.0, hold_ends: bool = True) -> float:
    if not items:
        return default
    if x < items[0][0] - 1e-12:
        return items[0][1] if hold_ends else 0.0
    if x > items[-1][0] + 1e-12:
        return items[-1][1] if hold_ends else 0.0
    if x <= items[0][0]:
        return items[0][1]
    for i in range(1, len(items)):
        if x <= items[i][0]:
            span = items[i][0] - items[i - 1][0]
            return items[i - 1][1] + (items[i][1] - items[i - 1][1]) * (x - items[i - 1][0]) / span if span > 1e-12 else items[i][1]
    return items[-1][1]


def align_to_axis(segments: List[Tuple[V3, V3, float]], o: V3, u: V3, w: float) -> List[Tuple[V3, V3, float]]:
    last = segments[-1]
    d_last = (last[1] - last[0]).normalized()
    tip = last[1] + d_last * max(0.0, last[2])
    s_fn = lambda p: (p - o).dot(u)
    s_tip = s_fn(tip)
    c = segments[0][0]
    if not (s_tip > 0):
        c = tip
    elif s_fn(c) < 0:
        prev = c
        found = False
        for i in range(len(segments) + 1):
            nxt = segments[i][1] if i < len(segments) else tip
            sp, sn = s_fn(prev), s_fn(nxt)
            if sp < 0 and sn >= 0:
                c = prev + (nxt - prev) * (-sp / (sn - sp))
                found = True
                break
            prev = nxt
        if not found:
            return segments
    d = d_last if c == tip else (tip - c)
    dl = d.length()
    if dl <= 1e-6:
        return segments
    d = d * (1.0 / dl)
    cos = clamp(d.dot(u), -1.0, 1.0)
    k = d.cross(u)
    kl = k.length()
    angle = math.acos(cos) * min(1.0, ALIGN_GAIN * w)

    def turn(p: V3) -> V3:
        if kl <= 1e-12 or angle == 0:
            return p
        axis = k * (1.0 / kl)
        v = p - c
        ca, sa = math.cos(angle), math.sin(angle)
        return c + v * ca + axis.cross(v) * sa + axis * (axis.dot(v) * (1.0 - ca))

    shift = s_tip - s_fn(turn(tip))
    return [(turn(s[0]) + u * shift, turn(s[1]) + u * shift, s[2]) for s in segments]


def place_apart(segments: List[Tuple[V3, V3, float]], o: V3, u: V3, gap: float) -> List[Tuple[V3, V3, float]]:
    last = segments[-1]
    d_last = (last[1] - last[0]).normalized()
    tip = last[1] + d_last * max(0.0, last[2])
    d = tip - segments[0][0]
    dl = d.length()
    d = d * (1.0 / dl) if dl > 1e-9 else d_last
    cos = clamp(d.dot(u), -1.0, 1.0)
    k = d.cross(u)
    kl = k.length()
    if kl <= 1e-9 and cos < 0:
        k = u.cross(V3(1, 0, 0)) if abs(u.x) < 0.9 else u.cross(V3(0, 1, 0))
        kl = k.length()
    angle = math.acos(cos)
    target = o - u * gap

    def move(p: V3) -> V3:
        v = p - tip
        if kl > 1e-9 and angle != 0:
            axis = k * (1.0 / kl)
            ca, sa = math.cos(angle), math.sin(angle)
            v = v * ca + axis.cross(v) * sa + axis * (axis.dot(v) * (1.0 - ca))
        return target + v

    return [(move(s[0]), move(s[1]), s[2]) for s in segments]


def up_of(inp: SectionInput, want: str) -> Optional[V3]:
    u = inp.axis
    ul = u.length()
    if ul <= 1e-9:
        return None
    u = u * (1.0 / ul)
    named = {"body_up": inp.body_up, "body_front": inp.body_front, "head_up": inp.head_up}.get(want)
    for cand in (named, inp.body_front, inp.body_up, inp.head_up, V3(0, 1, 0), V3(1, 0, 0), V3(0, 0, 1)):
        if cand is None:
            continue
        cl = cand.length()
        if cl <= 1e-9:
            continue
        n = cand * (1.0 / cl)
        perp = n - u * n.dot(u)
        pl = perp.length()
        if pl >= MIN_UP_SHARE:
            return perp * (1.0 / pl)
    return None


def _outlines(layer: ArtLayer) -> List[List[ArtPoint]]:
    if layer.shape == "ellipse":
        n = 40
        baseline = [
            ArtPoint(
                layer.center.x + layer.rx * math.cos(2 * math.pi * i / n),
                layer.center.v + layer.rv * math.sin(2 * math.pi * i / n),
                layer.center.along,
            )
            for i in range(n)
        ]
    else:
        baseline = list(layer.points)
    out = []
    for k in range(max(1, layer.repeat_count)):
        dx = k * layer.repeat_step
        shifted = [ArtPoint(p.x + dx, p.v, p.along) for p in baseline]
        out.append(shifted)
        if layer.mirror:
            out.append([ArtPoint(p.x, -p.v, p.along) for p in shifted])
    return out


def _catmull_rom(pts: List[AV], closed: bool, norm: float, steps: int) -> List[AV]:
    n = len(pts)

    def P(i: int) -> Tuple[float, float]:
        if closed:
            q = pts[i % n]
            return (q.a / norm, q.v)
        if i < 0:
            a, b = pts[0], pts[1]
            return (2 * a.a / norm - b.a / norm, 2 * a.v - b.v)
        if i >= n:
            a, b = pts[n - 1], pts[n - 2]
            return (2 * a.a / norm - b.a / norm, 2 * a.v - b.v)
        return (pts[i].a / norm, pts[i].v)

    def knot(t: float, a: Tuple[float, float], b: Tuple[float, float]) -> float:
        d = math.sqrt(math.hypot(b[0] - a[0], b[1] - a[1]))
        return t + max(d, 1e-6)

    def lerp2(a, b, ta, tb, t):
        s = (t - ta) / (tb - ta) if tb - ta > 1e-12 else 0.0
        return (a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s)

    res: List[AV] = []
    edges = n if closed else n - 1
    for i in range(edges):
        p0, p1, p2, p3 = P(i - 1), P(i), P(i + 1), P(i + 2)
        t0 = 0.0
        t1 = knot(t0, p0, p1)
        t2 = knot(t1, p1, p2)
        t3 = knot(t2, p2, p3)
        x1 = pts[i].x
        x2 = pts[(i + 1) % n].x
        for j in range(steps):
            s = j / steps
            t = t1 + (t2 - t1) * s
            a1 = lerp2(p0, p1, t0, t1, t)
            a2 = lerp2(p1, p2, t1, t2, t)
            a3 = lerp2(p2, p3, t2, t3, t)
            b1 = lerp2(a1, a2, t0, t2, t)
            b2 = lerp2(a2, a3, t1, t3, t)
            c = lerp2(b1, b2, t1, t2, t)
            res.append(AV(c[0] * norm, c[1], x1 + (x2 - x1) * s))
    if not closed:
        res.append(pts[-1])
    return res


def _subdivide(pts: List[AV], closed: bool, max_step_m: float) -> List[AV]:
    res: List[AV] = []
    n = len(pts)
    edges = n if closed else n - 1
    step = max(1e-5, max_step_m)
    for i in range(edges):
        p, q = pts[i], pts[(i + 1) % n]
        k = int(clamp(math.ceil(max(abs(q.a - p.a) / step, abs(q.v - p.v) / 0.25)), 1, 48))
        for j in range(k):
            t = j / k
            res.append(AV(p.a + (q.a - p.a) * t, p.v + (q.v - p.v) * t, p.x + (q.x - p.x) * t))
    if not closed and n > 0:
        res.append(pts[-1])
    return res


def _prepare(outline: List[ArtPoint], closed: bool, axial: Callable[[ArtPoint], float], norm: float, sharp: bool, max_step_m: float) -> List[AV]:
    pts = [AV(axial(p), p.v, p.x) for p in outline]
    if not sharp and len(pts) >= 3:
        pts = _catmull_rom(pts, closed, max(1e-6, norm), SMOOTH_STEPS)
    return _subdivide(pts, closed, max_step_m)


def _root_fade(arc: float, radius: float) -> float:
    t = clamp(arc / max(1e-6, ROOT_FADE_RADII * radius), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _layer_color(layer: ArtLayer, p: AV) -> Color:
    if layer.gradient is not None:
        return layer.gradient.at(p.x if layer.gradient.along_x else (p.v if layer.gradient.signed else abs(p.v)))
    return layer.fill or layer.stroke or WHITE


def _shown(when: str, engaged: bool) -> bool:
    return when == "always" or (when == "engaged") == engaged


def build_scene(inp: SectionInput, ch_art: ArtEntry, part_art: ArtEntry) -> SectionScene:
    y_axis = up_of(inp, ch_art.up)
    assert y_axis is not None
    u = inp.axis.normalized()
    o = inp.opening
    project = lambda p: S2((p - o).dot(u), (p - o).dot(y_axis))
    w = clamp(inp.engagement, 0.0, 1.0) if inp.engaged else 0.0
    r_drawn = SectionPart.drawn_radius(inp.segments)
    drawn_segs = [(a, b, r_drawn) for a, b, _ in inp.segments]
    last_a, last_b, last_r = drawn_segs[-1]
    last_dir = (last_b - last_a).normalized()
    tip_depth = (last_b + last_dir * max(0.0, last_r) - o).dot(u)
    rest = inp.radius * ch_art.rest_lumen
    gap_m = (last_b + last_dir * r_drawn - o).length()
    if inp.engaged:
        segs = align_to_axis(drawn_segs, o, u, w) if w > 0 else drawn_segs
    else:
        total_len = r_drawn + sum((b - a).length() for a, b, _ in drawn_segs)
        allowed = max(MAX_GAP_SHARE * total_len, 4.0 * rest)
        segs = place_apart(drawn_segs, o, u, min(gap_m, allowed))
    part = SectionPart.of(segs, project)
    assert part is not None
    depth = inp.depth
    scene = SectionScene(
        engaged=inp.engaged,
        part_len_m=part.length,
        rest_radius_m=rest,
        depth_m=depth,
        gap_m=0.0 if inp.engaged else gap_m,
    )

    profile = sorted([(part.arc_of(p.x, p.along), abs(p.v)) for p in part_art.profile], key=lambda t: t[0])
    stations = []
    hw_max = 0.0
    for i in range(STATIONS + 1):
        arc = part.length * i / STATIONS
        p = part.position_at(arc)
        hw = part.radius_at(arc) * _interp_sorted(profile, arc, default=1.0, hold_ends=False)
        hw_max = max(hw_max, hw)
        stations.append((p.x, p.y, hw))
    scene.part_to_rest = stretch_ratio(hw_max, rest)
    sorted_st = sorted(stations, key=lambda t: t[0])
    sorted_y = [(a, y) for a, y, _ in sorted_st]
    if inp.engaged:
        scene.depth_share = clamp(tip_depth / depth, 0.0, 1.0)
    smax = 1.0
    for i in range(65):
        smax = max(smax, stretch_ratio(lumen_half_width(depth * i / 64.0, rest, stations, w), rest))
    scene.stretch_max = smax

    def ch_a(x: float, along: str) -> float:
        if along == "open":
            return x * rest
        if along == "end":
            return depth - x * rest
        return x * depth

    rest_curve = sorted([(ch_a(p.x, p.along), p.v) for p in ch_art.axis_curve], key=lambda t: t[0])

    def centre(a: float) -> float:
        f = follow_factor(a, rest, stations, w)
        r = _interp_sorted(rest_curve, a, default=0.0, hold_ends=True) * rest
        if f > 0:
            py = _interp_sorted(sorted_y, a, default=0.0, hold_ends=True)
            return r + (py - r) * f
        return r

    def map_channel(a: float, v: float, flatten: bool) -> Tuple[S2, float]:
        h = lumen_half_width(a, rest, stations, w)
        st = stretch_ratio(h, rest)
        av = abs(v)
        if flatten:
            av = flatten_v(av, st)
        r = wall_radius(av, rest, h)
        return S2(a, centre(a) + (-r if v < 0 else r)), st

    def emit_channel(layer: ArtLayer, group: int):
        closed = layer.shape != "polyline"
        for outline in _outlines(layer):
            dense = _prepare(outline, closed, lambda p: ch_a(p.x, p.along), rest, layer.sharp, rest * 0.2)
            if closed and (layer.fill is not None or layer.gradient is not None):
                if layer.shape == "polygon" and layer.sharp and len(outline) == 4:
                    p0, p1, p2, p3 = [AV(ch_a(p.x, p.along), p.v, p.x) for p in outline]
                    step_a = max(1e-5, rest * 0.2)
                    span_u = max(abs(p1.a - p0.a), abs(p2.a - p3.a))
                    span_v = max(abs(p3.v - p0.v), abs(p2.v - p1.v))
                    nu = int(clamp(math.ceil(span_u / step_a), 1, 48))
                    nv = int(clamp(math.ceil(span_v / 0.25), 1, 16))

                    def _bilerp(u: float, v: float) -> AV:
                        w00, w10, w11, w01 = (1 - u) * (1 - v), u * (1 - v), u * v, (1 - u) * v
                        return AV(
                            w00 * p0.a + w10 * p1.a + w11 * p2.a + w01 * p3.a,
                            w00 * p0.v + w10 * p1.v + w11 * p2.v + w01 * p3.v,
                            w00 * p0.x + w10 * p1.x + w11 * p2.x + w01 * p3.x,
                        )

                    for iu in range(nu):
                        u0, u1 = iu / nu, (iu + 1) / nu
                        for iv in range(nv):
                            v0, v1 = iv / nv, (iv + 1) / nv
                            pts, cols = [], []
                            for av in (_bilerp(u0, v0), _bilerp(u1, v0), _bilerp(u1, v1), _bilerp(u0, v1)):
                                mp, st = map_channel(av.a, av.v, layer.flatten)
                                c = _layer_color(layer, av)
                                if layer.stretch_fill is not None:
                                    c = c.lerp(layer.stretch_fill, (st - 1.0) / (ch_art.stretch_full - 1.0))
                                pts.append(mp)
                                cols.append(c)
                            scene.shapes.append(SectionShape(pts, cols, True, True, group=group))
                else:
                    pts, cols = [], []
                    for p in dense:
                        mp, st = map_channel(p.a, p.v, layer.flatten)
                        c = _layer_color(layer, p)
                        if layer.stretch_fill is not None:
                            c = c.lerp(layer.stretch_fill, (st - 1.0) / (ch_art.stretch_full - 1.0))
                        pts.append(mp)
                        cols.append(c)
                    scene.shapes.append(SectionShape(pts, cols, True, True, group=group))
            if layer.stroke is not None:
                pts, cols = [], []
                for p in dense:
                    mp, st = map_channel(p.a, p.v, layer.flatten)
                    c = layer.stroke
                    if layer.stretch_stroke is not None:
                        c = c.lerp(layer.stretch_stroke, (st - 1.0) / (ch_art.stretch_full - 1.0))
                    pts.append(mp)
                    cols.append(c)
                scene.shapes.append(SectionShape(pts, cols, False, closed, width=layer.width, group=group))

    def emit_part_body():
        if len(profile) < 2:
            return
        upper = [ArtPoint(arc / part.length, v, "fraction") for arc, v in profile]
        half = _prepare(upper, False, lambda p: part.arc_of(p.x, p.along), part.max_radius, False, 0.15 * max(1e-4, part.max_radius))
        dense = list(half)
        for i in range(len(half) - 1, -1, -1):
            if not (i == len(half) - 1 and abs(half[i].v) < 1e-12):
                dense.append(AV(half[i].a, -half[i].v, half[i].x))
        body_layer = ArtLayer(
            shape="polygon",
            fill=part_art.body_fill,
            stroke=part_art.body_stroke,
            width=part_art.body_width,
            gradient=part_art.body_gradient,
        )
        if part_art.body_fill is not None or part_art.body_gradient is not None:
            for i in range(len(half) - 1):
                a, b = half[i], half[i + 1]
                if abs(a.v) < 1e-12 and abs(b.v) < 1e-12:
                    continue
                for sign in (1.0, -1.0):
                    pts, cols = [], []
                    for p in (AV(a.a, sign * a.v, a.x), AV(b.a, sign * b.v, b.x), AV(b.a, 0.0, b.x), AV(a.a, 0.0, a.x)):
                        at = part.map_arc(p.a, p.v)
                        if pts and pts[-1] == at:
                            continue
                        pts.append(at)
                        cols.append(_layer_color(body_layer, p).with_alpha(_root_fade(p.a, part.max_radius)))
                    if len(pts) >= 3:
                        scene.shapes.append(SectionShape(pts, cols, True, True, group=1))
        if part_art.body_stroke is not None:
            pts, cols = [], []
            for p in dense:
                pts.append(part.map_arc(p.a, p.v))
                cols.append(part_art.body_stroke.with_alpha(_root_fade(p.a, part.max_radius)))
            scene.shapes.append(SectionShape(pts, cols, False, True, width=part_art.body_width, group=1))

    def emit_part_layer(layer: ArtLayer):
        closed = layer.shape != "polyline"
        for outline in _outlines(layer):
            dense = _prepare(outline, closed, lambda p: part.arc_of(p.x, p.along), part.max_radius, layer.sharp, 0.15 * max(1e-4, part.max_radius))
            if closed and (layer.fill is not None or layer.gradient is not None):
                pts, cols = [], []
                for p in dense:
                    pts.append(part.map_arc(p.a, p.v))
                    cols.append(_layer_color(layer, p).with_alpha(_root_fade(p.a, part.max_radius)))
                scene.shapes.append(SectionShape(pts, cols, True, True, group=1))
            if layer.stroke is not None:
                pts, cols = [], []
                for p in dense:
                    pts.append(part.map_arc(p.a, p.v))
                    cols.append(layer.stroke.with_alpha(_root_fade(p.a, part.max_radius)))
                scene.shapes.append(SectionShape(pts, cols, False, closed, width=layer.width, group=1))

    for layer in ch_art.layers:
        if _shown(layer.when, inp.engaged) and not layer.over:
            emit_channel(layer, 0)
    emit_part_body()
    for layer in part_art.layers:
        if _shown(layer.when, inp.engaged):
            emit_part_layer(layer)
    for layer in ch_art.layers:
        if _shown(layer.when, inp.engaged) and layer.over:
            emit_channel(layer, 2)

    # Bounding box (mirrors SectionView.cs)
    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")
    for s in scene.shapes:
        if s.group != 1:
            for p in s.points:
                min_x, max_x = min(min_x, p.x), max(max_x, p.x)
                min_y, max_y = min(min_y, p.y), max(max_y, p.y)
    if not math.isfinite(min_x):
        min_x, max_x, min_y, max_y = 0.0, depth, -rest, rest
    for i in range(STATIONS + 1):
        arc = part.length * i / STATIONS
        rad = max(1e-9, part.radius_at(arc))
        hw = rad * max(1.0, _interp_sorted(profile, arc, default=1.0, hold_ends=False))
        for p in (part.map_arc(arc, hw / rad), part.map_arc(arc, -hw / rad)):
            min_x, max_x = min(min_x, p.x), max(max_x, p.x)
            min_y, max_y = min(min_y, p.y), max(max_y, p.y)
    tip = part.position_at(part.length)
    min_x, max_x = min(min_x, tip.x), max(max_x, tip.x)
    min_y, max_y = min(min_y, tip.y), max(max_y, tip.y)
    scene.min_x, scene.min_y, scene.max_x, scene.max_y = min_x, min_y, max_x, max_y
    return scene


def fit_view(min_x: float, min_y: float, max_x: float, max_y: float, w_px: float, h_px: float, margin_px: float) -> ViewBox:
    bw = max(MIN_FOCUS_M, max_x - min_x)
    bh = max(MIN_FOCUS_M, max_y - min_y)
    sx = max(1.0, w_px - 2 * margin_px) / bw
    sy = max(1.0, h_px - 2 * margin_px) / bh
    return ViewBox(0.5 * (min_x + max_x), 0.5 * (min_y + max_y), min(sx, sy))


def to_pixels(p: S2, view: ViewBox, w_px: float, h_px: float) -> Tuple[float, float]:
    return (0.5 * w_px + (p.x - view.cx) * view.scale, 0.5 * h_px - (p.y - view.cy) * view.scale)


# --- Ear-clipping triangulation + Gouraud triangle rasterizer ---

def _signed_area(pts: np.ndarray) -> float:
    x = pts[:, 0]
    y = pts[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _pt_in_tri(p, a, b, c) -> bool:
    v0x, v0y = b[0] - a[0], b[1] - a[1]
    v1x, v1y = c[0] - b[0], c[1] - b[1]
    v2x, v2y = a[0] - c[0], a[1] - c[1]
    c0 = v0x * (p[1] - a[1]) - v0y * (p[0] - a[0])
    c1 = v1x * (p[1] - b[1]) - v1y * (p[0] - b[0])
    c2 = v2x * (p[1] - c[1]) - v2y * (p[0] - c[0])
    return (c0 >= -1e-9 and c1 >= -1e-9 and c2 >= -1e-9)


def ear_clip(pts: np.ndarray) -> List[Tuple[int, int, int]]:
    """Ear-clipping triangulation matching Geometry2D.TriangulatePolygon behaviour."""
    n = len(pts)
    if n < 3:
        return []
    # Deduplicate consecutive identical points
    indices = []
    for i in range(n):
        if indices and abs(pts[i, 0] - pts[indices[-1], 0]) < 1e-6 and abs(pts[i, 1] - pts[indices[-1], 1]) < 1e-6:
            continue
        indices.append(i)
    if len(indices) >= 2 and abs(pts[indices[0], 0] - pts[indices[-1], 0]) < 1e-6 and abs(pts[indices[0], 1] - pts[indices[-1], 1]) < 1e-6:
        indices.pop()
    if len(indices) < 3:
        return []
    area = _signed_area(pts[indices])
    if abs(area) < 1e-6:
        return []
    if area < 0:
        indices.reverse()
    tris: List[Tuple[int, int, int]] = []
    guard = len(indices) * len(indices) + 10
    while len(indices) > 3 and guard > 0:
        guard -= 1
        m = len(indices)
        clipped = False
        for k in range(m):
            ia, ib, ic = indices[(k - 1) % m], indices[k], indices[(k + 1) % m]
            a, b, c = pts[ia], pts[ib], pts[ic]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if cross <= 1e-9:
                continue
            inside = False
            for j in indices:
                if j in (ia, ib, ic):
                    continue
                if _pt_in_tri(pts[j], a, b, c):
                    inside = True
                    break
            if not inside:
                tris.append((ia, ib, ic))
                indices.pop(k)
                clipped = True
                break
        if not clipped:
            # Degenerate/self-intersecting — mirror Godot TriangulatePolygon failing
            return []
    if len(indices) == 3:
        tris.append((indices[0], indices[1], indices[2]))
    return tris


def _blend_gouraud_tri(buf: np.ndarray, p0, p1, p2, c0, c1, c2):
    """Alpha-blend a Gouraud-shaded triangle onto float RGBA buf (H, W, 4) in [0, 1]."""
    h, w, _ = buf.shape
    minx = max(0, int(math.floor(min(p0[0], p1[0], p2[0]))))
    maxx = min(w - 1, int(math.ceil(max(p0[0], p1[0], p2[0]))))
    miny = max(0, int(math.floor(min(p0[1], p1[1], p2[1]))))
    maxy = min(h - 1, int(math.ceil(max(p0[1], p1[1], p2[1]))))
    if maxx < minx or maxy < miny:
        return
    denom = (p1[1] - p2[1]) * (p0[0] - p2[0]) + (p2[0] - p1[0]) * (p0[1] - p2[1])
    if abs(denom) < 1e-9:
        return
    xs = np.arange(minx, maxx + 1, dtype=np.float32) + 0.5
    ys = np.arange(miny, maxy + 1, dtype=np.float32) + 0.5
    gx, gy = np.meshgrid(xs, ys)
    w0 = ((p1[1] - p2[1]) * (gx - p2[0]) + (p2[0] - p1[0]) * (gy - p2[1])) / denom
    w1 = ((p2[1] - p0[1]) * (gx - p2[0]) + (p0[0] - p2[0]) * (gy - p2[1])) / denom
    w2 = 1.0 - w0 - w1
    mask = (w0 >= -1e-5) & (w1 >= -1e-5) & (w2 >= -1e-5)
    if not np.any(mask):
        return
    r = w0[mask] * c0[0] + w1[mask] * c1[0] + w2[mask] * c2[0]
    g = w0[mask] * c0[1] + w1[mask] * c1[1] + w2[mask] * c2[1]
    b = w0[mask] * c0[2] + w1[mask] * c1[2] + w2[mask] * c2[2]
    a = np.clip(w0[mask] * c0[3] + w1[mask] * c1[3] + w2[mask] * c2[3], 0.0, 1.0)
    region = buf[miny:maxy + 1, minx:maxx + 1]
    dst = region[mask]
    inv = 1.0 - a
    out_r = r * a + dst[:, 0] * inv
    out_g = g * a + dst[:, 1] * inv
    out_b = b * a + dst[:, 2] * inv
    out_a = a + dst[:, 3] * inv
    region[mask] = np.stack([out_r, out_g, out_b, out_a], axis=-1)


def _draw_segment_aa(buf: np.ndarray, p0, p1, c0, c1, width: float):
    """Draw a rounded-cap anti-aliased capsule segment with linear color interp."""
    h, w, _ = buf.shape
    rad = max(0.25, width * 0.5)
    pad = rad + 1.5
    minx = max(0, int(math.floor(min(p0[0], p1[0]) - pad)))
    maxx = min(w - 1, int(math.ceil(max(p0[0], p1[0]) + pad)))
    miny = max(0, int(math.floor(min(p0[1], p1[1]) - pad)))
    maxy = min(h - 1, int(math.ceil(max(p0[1], p1[1]) + pad)))
    if maxx < minx or maxy < miny:
        return
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    l2 = dx * dx + dy * dy
    xs = np.arange(minx, maxx + 1, dtype=np.float32) + 0.5
    ys = np.arange(miny, maxy + 1, dtype=np.float32) + 0.5
    gx, gy = np.meshgrid(xs, ys)
    if l2 < 1e-8:
        t = np.zeros_like(gx)
        dist = np.hypot(gx - p0[0], gy - p0[1])
    else:
        t = np.clip(((gx - p0[0]) * dx + (gy - p0[1]) * dy) / l2, 0.0, 1.0)
        px = p0[0] + t * dx
        py = p0[1] + t * dy
        dist = np.hypot(gx - px, gy - py)
    cov = np.clip(rad + 0.5 - dist, 0.0, 1.0)
    mask = cov > 1e-4
    if not np.any(mask):
        return
    tm = t[mask]
    cm = cov[mask]
    r = c0[0] + (c1[0] - c0[0]) * tm
    g = c0[1] + (c1[1] - c0[1]) * tm
    b = c0[2] + (c1[2] - c0[2]) * tm
    a = np.clip((c0[3] + (c1[3] - c0[3]) * tm) * cm, 0.0, 1.0)
    region = buf[miny:maxy + 1, minx:maxx + 1]
    dst = region[mask]
    inv = 1.0 - a
    region[mask] = np.stack([
        r * a + dst[:, 0] * inv,
        g * a + dst[:, 1] * inv,
        b * a + dst[:, 2] * inv,
        a + dst[:, 3] * inv,
    ], axis=-1)


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def render_panel(scene: SectionScene, view: ViewBox, ss: int = 2) -> Image.Image:
    """Render one 420x296 panel (picture 420x252 + strip 420x44) faithfully to SectionCanvas.cs."""
    pw, ph = WINDOW_W * ss, PICTURE_H * ss
    buf = np.zeros((ph, pw, 4), dtype=np.float32)
    buf[..., 0] = BG_COLOR[0] / 255.0
    buf[..., 1] = BG_COLOR[1] / 255.0
    buf[..., 2] = BG_COLOR[2] / 255.0
    buf[..., 3] = 1.0

    skipped = 0
    for shape in scene.shapes:
        n = len(shape.points)
        if n < 2:
            continue
        pts = np.array([to_pixels(p, view, WINDOW_W, PICTURE_H) for p in shape.points], dtype=np.float64) * ss
        cols = [(c.r, c.g, c.b, c.a) for c in shape.colors]
        if shape.filled:
            if n < 3:
                skipped += 1
                continue
            tris = ear_clip(pts)
            if not tris:
                skipped += 1
                continue
            # Check if uniform solid color (fast path via PIL? No, Gouraud handles alpha + exact match)
            for ia, ib, ic in tris:
                ca = cols[min(ia, len(cols) - 1)]
                cb = cols[min(ib, len(cols) - 1)]
                cc = cols[min(ic, len(cols) - 1)]
                if max(ca[3], cb[3], cc[3]) <= 1e-4:
                    continue
                _blend_gouraud_tri(buf, pts[ia], pts[ib], pts[ic], ca, cb, cc)
        else:
            width = max(0.5, shape.width) * ss
            count = n if shape.closed else n - 1
            for i in range(count):
                j = (i + 1) % n
                c0 = cols[i] if len(cols) >= n else cols[0]
                c1 = cols[j] if len(cols) >= n else cols[0]
                if max(c0[3], c1[3]) <= 1e-4:
                    continue
                _draw_segment_aa(buf, pts[i], pts[j], c0, c1, width)
    scene.skipped = skipped

    pic = Image.fromarray(np.clip(buf * 255.0, 0, 255).astype(np.uint8), mode="RGBA").resize(
        (WINDOW_W, PICTURE_H), Image.Resampling.LANCZOS
    )
    canvas = Image.new("RGBA", (WINDOW_W, VIEWPORT_H), BG_COLOR)
    canvas.paste(pic, (0, 0))
    draw = ImageDraw.Draw(canvas)

    # Scale bar (SectionCanvas.DrawScaleBar)
    cm = 0.01 * view.scale
    pick = 1.0
    for c in (1.0, 2.0, 5.0, 10.0):
        if c * cm <= WINDOW_W * 0.25:
            pick = c
    slen = pick * cm
    x1 = WINDOW_W - 14
    x0 = x1 - slen
    y = 22
    draw.line([(x0, y), (x1, y)], fill=MUTED_COL, width=2)
    draw.line([(x0, y - 4), (x0, y + 4)], fill=MUTED_COL, width=2)
    draw.line([(x1, y - 4), (x1, y + 4)], fill=MUTED_COL, width=2)
    f_small = _load_font(11)
    label = f"{int(pick)} cm"
    tw = draw.textlength(label, font=f_small)
    draw.text((x0 + (slen - tw) * 0.5, y - 16), label, fill=MUTED_COL, font=f_small)

    # Strip (SectionCanvas.DrawStrip)
    draw.rectangle([0, PICTURE_H, WINDOW_W, VIEWPORT_H], fill=STRIP_BG)
    f_strip = _load_font(12)
    left, bar_w, bar_h = 16, 220, 7
    bar_y = PICTURE_H + 12
    draw.rectangle([left, bar_y, left + bar_w, bar_y + bar_h], fill=TRACK_COL)
    if scene.engaged:
        fw = bar_w * clamp(scene.depth_share, 0.0, 1.0)
        if fw > 0:
            draw.rectangle([left, bar_y, left + fw, bar_y + bar_h], fill=BAR_FILL)
        draw.text((left, bar_y + 12), f"Depth {round(100 * scene.depth_share)} %", fill=MUTED_COL, font=f_strip)
    else:
        draw.text((left, bar_y + 12), f"Not engaged · {100 * scene.gap_m:.1f} cm to the opening", fill=MUTED_COL, font=f_strip)

    sx = left + bar_w + 24
    sw = WINDOW_W - sx - 16
    stretch = scene.stretch_max if scene.engaged else 1.0
    share = clamp((stretch - 1.0) / 1.0, 0.0, 1.0)
    draw.rectangle([sx, bar_y, sx + sw, bar_y + bar_h], fill=TRACK_COL)
    scol = (
        int(round(STRETCH_LOW[0] + (STRETCH_HIGH[0] - STRETCH_LOW[0]) * share)),
        int(round(STRETCH_LOW[1] + (STRETCH_HIGH[1] - STRETCH_LOW[1]) * share)),
        int(round(STRETCH_LOW[2] + (STRETCH_HIGH[2] - STRETCH_LOW[2]) * share)),
        255,
    )
    if share > 0:
        draw.rectangle([sx, bar_y, sx + sw * share, bar_y + bar_h], fill=scol)
    draw.text((sx, bar_y + 12), f"Stretch ×{stretch:.2f}", fill=TEXT_COL if scene.engaged else MUTED_COL, font=f_strip)
    return canvas.convert("RGB")


# ---------------------------------------------------------------------------
# Validation, default 3-state fixtures, sheet composer, and CLI
# ---------------------------------------------------------------------------

def default_states(channel_id: str = "sleeve", part_op: str = "rod") -> List[Tuple[str, SectionInput]]:
    """Three neutral schematic states: apart (rest), half engaged, deep + stretched."""
    depth = 0.14
    rest_r = 0.014
    part_r = 0.022
    part_len = 0.14

    def _make_segs(tip_x: float) -> List[Tuple[V3, V3, float]]:
        root_x = tip_x - part_len
        n = 6
        segs = []
        for i in range(n):
            x0 = root_x + (part_len - part_r) * (i / n)
            x1 = root_x + (part_len - part_r) * ((i + 1) / n)
            segs.append((V3(x0, 0.0, 0.0), V3(x1, 0.0, 0.0), part_r))
        return segs

    return [
        (
            "Ruhe (apart)",
            SectionInput(
                channel_id=channel_id,
                opening=V3(0.0, 0.0, 0.0),
                axis=V3(1.0, 0.0, 0.0),
                depth=depth,
                radius=rest_r,
                part_op=part_op,
                segments=_make_segs(-0.042),
                engagement=0.0,
                engaged=False,
            ),
        ),
        (
            "Halb (50 %)",
            SectionInput(
                channel_id=channel_id,
                opening=V3(0.0, 0.0, 0.0),
                axis=V3(1.0, 0.0, 0.0),
                depth=depth,
                radius=rest_r,
                part_op=part_op,
                segments=_make_segs(depth * 0.50),
                engagement=0.75,
                engaged=True,
            ),
        ),
        (
            "Tief + gedehnt (90 %)",
            SectionInput(
                channel_id=channel_id,
                opening=V3(0.0, 0.0, 0.0),
                axis=V3(1.0, 0.0, 0.0),
                depth=depth,
                radius=rest_r,
                part_op=part_op,
                segments=_make_segs(depth * 0.90),
                engagement=1.0,
                engaged=True,
            ),
        ),
    ]


def validate_art_doc(raw_doc: Any) -> Tuple[dict, List[str]]:
    """Validate a ``section_view.art`` JSON object using ``app.core.section_art``.

    Returns ``(clean_doc, warnings)`` where ``warnings`` lists every dropped
    entry or layer loudly.
    """
    import sys
    from pathlib import Path

    repo_root = str(Path(__file__).resolve().parent.parent)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from app.core import section_art as sa

    warnings: List[str] = []
    if not isinstance(raw_doc, dict):
        return {"version": sa.VERSION, "channels": [], "parts": []}, [
            f"root must be an object, got {type(raw_doc).__name__}"
        ]

    clean_out: dict = {"version": sa.VERSION, "channels": [], "parts": []}
    for field_name, is_channel in (("channels", True), ("parts", False)):
        raw_list = raw_doc.get(field_name)
        if raw_list is None:
            continue
        if not isinstance(raw_list, list):
            warnings.append(f"{field_name}: expected list, got {type(raw_list).__name__}")
            continue
        for idx, raw_entry in enumerate(raw_list):
            if len(clean_out[field_name]) >= sa.MAX_ENTRIES:
                warnings.append(f"{field_name}[{idx}]: dropped (exceeds MAX_ENTRIES={sa.MAX_ENTRIES})")
                continue
            clean = sa._entry(raw_entry, is_channel)
            if clean is None:
                warnings.append(f"{field_name}[{idx}]: entry rejected by schema")
                continue
            raw_layers = raw_entry.get("layers") if isinstance(raw_entry, dict) else None
            if isinstance(raw_layers, list):
                kept_l = len(clean["layers"])
                if kept_l < len(raw_layers):
                    along = sa.CHANNEL_ALONG if is_channel else sa.PART_ALONG
                    for lidx, raw_l in enumerate(raw_layers):
                        if sa._layer(raw_l, along, is_channel) is None:
                            warnings.append(f"{field_name}[{idx}].layers[{lidx}]: layer rejected by schema")
                        elif lidx >= sa.MAX_LAYERS:
                            warnings.append(f"{field_name}[{idx}].layers[{lidx}]: dropped (exceeds MAX_LAYERS={sa.MAX_LAYERS})")
            clean_out[field_name].append(clean)
    return clean_out, warnings


def _pick_entries(clean_doc: dict, channel_id: Optional[str], part_op: Optional[str]) -> Tuple[ArtEntry, ArtEntry, str, str]:
    ch_entry = FALLBACK_CHANNEL
    ch_id = channel_id or "sleeve"
    for raw in clean_doc.get("channels") or []:
        if channel_id is None or channel_id in (raw.get("ids") or []):
            ch_entry = parse_entry(raw, channel=True)
            ch_id = channel_id or (raw["ids"][0] if raw.get("ids") else ch_id)
            break
    part_entry = FALLBACK_PART
    p_op = part_op or "rod"
    for raw in clean_doc.get("parts") or []:
        if part_op is None or part_op in (raw.get("ops") or []):
            part_entry = parse_entry(raw, channel=False)
            p_op = part_op or (raw["ops"][0] if raw.get("ops") else p_op)
            break
    return ch_entry, part_entry, ch_id, p_op


def render_row(
    label: str,
    ch_art: ArtEntry,
    part_art: ArtEntry,
    states: List[Tuple[str, SectionInput]],
    ss: int = 2,
) -> Tuple[List[Image.Image], List[dict]]:
    """Render one horizontal row of panels for the given states."""
    panels: List[Image.Image] = []
    stats: List[dict] = []
    for state_name, inp in states:
        scene = build_scene(inp, ch_art, part_art)
        view = fit_view(scene.min_x, scene.min_y, scene.max_x, scene.max_y, WINDOW_W, PICTURE_H, FRAME_MARGIN_PX)
        img = render_panel(scene, view, ss=ss)
        panels.append(img)
        stats.append({
            "row": label,
            "state": state_name,
            "shapes": len(scene.shapes),
            "skipped": scene.skipped,
            "scale": round(view.scale, 1),
            "stretch": round(scene.stretch_max if scene.engaged else 1.0, 2),
        })
    return panels, stats


def compose_sheet(
    rows: List[Tuple[str, List[Image.Image], List[dict]]],
    state_titles: List[str],
    title: str = "Anima section_view.art Preview",
) -> Image.Image:
    """Compose a labelled comparison sheet from rendered rows."""
    pad = 10
    label_w = 136
    header_h = 48
    meta_h = 18
    cols = len(state_titles)
    w = label_w + cols * WINDOW_W + (cols + 1) * pad
    h = header_h + len(rows) * (VIEWPORT_H + meta_h + pad) + pad
    sheet = Image.new("RGB", (w, h), (0x12, 0x10, 0x16))
    draw = ImageDraw.Draw(sheet)
    f_title = _load_font(16)
    f_sub = _load_font(12)
    f_meta = _load_font(10)

    draw.text((pad, 10), title, fill=(0xEA, 0xE5, 0xF0), font=f_title)
    for c, st_title in enumerate(state_titles):
        x = label_w + pad + c * (WINDOW_W + pad)
        draw.text((x + 4, 30), st_title, fill=(0xB9, 0xB0, 0xC6), font=f_sub)

    for r, (row_label, panels, stats) in enumerate(rows):
        y = header_h + pad + r * (VIEWPORT_H + meta_h + pad)
        draw.text((pad, y + 18), row_label, fill=(0xE7, 0xA6, 0x9C), font=f_sub)
        for c, (img, st) in enumerate(zip(panels, stats)):
            x = label_w + pad + c * (WINDOW_W + pad)
            sheet.paste(img, (x, y))
            meta = f"shapes={st['shapes']} skipped={st['skipped']} scale={st['scale']:.0f}px/m stretch={st['stretch']:.2f}x"
            col = (0xE0, 0x70, 0x5A) if st["skipped"] else (0x8F, 0x87, 0x9B)
            draw.text((x + 4, y + VIEWPORT_H + 2), meta, fill=col, font=f_meta)
    return sheet


def _load_json(path: str) -> Any:
    import json
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Validate and preview section_view.art JSON drawings.")
    parser.add_argument("input", nargs="?", help="Path to section_view.art JSON file.")
    parser.add_argument("--compare", nargs=2, metavar=("BASE_JSON", "CAND_JSON"), help="Render two JSON files stacked for comparison.")
    parser.add_argument("--baseline", action="store_true", help="Include the built-in core fallback tube/capsule as top row.")
    parser.add_argument("-o", "--output", default="section_preview.jpg", help="Output image path (default: section_preview.jpg).")
    parser.add_argument("--channel", default=None, help="Select channel id (default: first).")
    parser.add_argument("--part", default=None, help="Select part op (default: first).")
    parser.add_argument("--ss", type=int, default=2, choices=(1, 2, 3), help="Supersampling factor (default: 2).")
    parser.add_argument("--json-only", action="store_true", help="Validate only; do not render.")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any entry/layer was dropped or triangulation skipped.")
    args = parser.parse_args(argv)

    if args.compare and args.input:
        parser.error("Use either <input> or --compare BASE CAND, not both.")
    if not args.compare and not args.input:
        parser.error("Provide <input> or --compare BASE CAND.")

    targets: List[Tuple[str, str]] = (
        [("Base", args.compare[0]), ("Candidate", args.compare[1])]
        if args.compare
        else [("Candidate", args.input)]
    )

    loaded_rows: List[Tuple[str, ArtEntry, ArtEntry, str, str]] = []
    all_warnings: List[str] = []
    for label, path in targets:
        raw = _load_json(path)
        clean, warnings = validate_art_doc(raw)
        for w in warnings:
            msg = f"[{path}] {w}"
            print(f"WARNING: {msg}", file=sys.stderr)
            all_warnings.append(msg)
        ch_e, pt_e, ch_id, p_op = _pick_entries(clean, args.channel, args.part)
        loaded_rows.append((label, ch_e, pt_e, ch_id, p_op))
        print(f"OK {path}: channels={len(clean['channels'])} parts={len(clean['parts'])} dropped={len(warnings)}")

    if args.json_only:
        return 1 if (args.strict and all_warnings) else 0

    _, _, _, ref_ch, ref_op = loaded_rows[-1]
    states = default_states(channel_id=ref_ch, part_op=ref_op)
    rendered_rows: List[Tuple[str, List[Image.Image], List[dict]]] = []
    total_skipped = 0

    if args.baseline and not args.compare:
        b_panels, b_stats = render_row("Baseline\n(Core Fallback)", FALLBACK_CHANNEL, FALLBACK_PART, states, ss=args.ss)
        total_skipped += sum(s["skipped"] for s in b_stats)
        rendered_rows.append(("Baseline\n(Core Fallback)", b_panels, b_stats))

    for label, ch_e, pt_e, _, _ in loaded_rows:
        panels, stats = render_row(label, ch_e, pt_e, states, ss=args.ss)
        total_skipped += sum(s["skipped"] for s in stats)
        rendered_rows.append((label, panels, stats))

    sheet = compose_sheet(rendered_rows, [s[0] for s in states])
    sheet.save(args.output, quality=92)
    print(f"Saved {args.output} ({sheet.width}x{sheet.height}), skipped={total_skipped}")

    if args.strict and (all_warnings or total_skipped > 0):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
