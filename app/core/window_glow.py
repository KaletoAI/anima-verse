"""Lit windows at night (Paket 3, contract § C3 v24 ``window_glow``).

A hull's window glass carries a CELL in UV2 (``hull_walls.window_cell``); the
renderer turns the block below into a 256-texel emission map — cell i is lit
when a hash of (seed, i) falls below ``fraction``, in a colour of the
palette — and drives the glass emission with the night factor. So changing
the share, the palette or the strength never rebuilds the hull; only a hull
built before Paket 3 has no cells (every window then shares cell 0) and wants
one rebuild.

The VALUE comes from the hull style (``shared/building_styles/*.json``
``window_glow``) and may be overridden per location (``map3d.window_glow``,
key by key; ``fraction`` 0 = a dark tower). No value anywhere = no glow,
today's look.
"""

import hashlib
import math
import re
from typing import Any, Dict, List, Optional

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

#: Named palettes; an author may also give 1…8 own colours.
PALETTES: Dict[str, List[str]] = {
    "warm": ["#ffd59e", "#ffbf73", "#ffe4bd", "#ffc98a"],
    "cold": ["#cfe5ff", "#a8d0ff", "#e9f4ff", "#b9f0ff"],
    "colorful": ["#ffd59e", "#a8d0ff", "#ff7ad9", "#7affe6", "#fff27a", "#c49bff"],
}
KEYS = ("fraction", "palette", "strength", "seed")
LIMITS = {"fraction": (0.0, 1.0), "strength": (0.0, 8.0), "seed": (0, 2 ** 31 - 1)}
DEFAULT_STRENGTH = 1.5
PALETTE_MAX = 8


def _finite(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def sanitize(raw: Any) -> Optional[Dict[str, Any]]:
    """FORGIVING: the known keys clamped, an unknown palette dropped; ``None``
    for anything that is not an object or keeps no key."""
    if not isinstance(raw, dict):
        return None
    out: Dict[str, Any] = {}
    for key in ("fraction", "strength"):
        f = _finite(raw.get(key))
        if f is not None:
            lo, hi = LIMITS[key]
            out[key] = round(min(hi, max(lo, f)), 3)
    pal = raw.get("palette")
    if isinstance(pal, str) and pal in PALETTES:
        out["palette"] = pal
    elif isinstance(pal, list):
        cols = [str(c).lower() for c in pal if isinstance(c, str) and _HEX.match(c)][:PALETTE_MAX]
        if cols:
            out["palette"] = cols
    seed = raw.get("seed")
    if isinstance(seed, int) and not isinstance(seed, bool):
        out["seed"] = max(0, min(LIMITS["seed"][1], seed))
    return out or None


def check(raw: Any, path: str = "window_glow") -> None:
    """STRICT twin of :func:`sanitize` (World Dev, editors): raise ValueError."""
    if not isinstance(raw, dict):
        raise ValueError(f"'{path}' must be an object {{fraction, palette?, strength?, seed?}} or null")
    unknown = sorted(k for k in raw if k not in KEYS)
    if unknown:
        raise ValueError(f"'{path}' has unknown key(s) {', '.join(unknown)} — allowed: " + ", ".join(KEYS))
    for key in ("fraction", "strength"):
        if key in raw:
            f = _finite(raw[key])
            lo, hi = LIMITS[key]
            if f is None or not lo <= f <= hi:
                raise ValueError(f"'{path}.{key}' must be a number {lo:g}…{hi:g}")
    if "palette" in raw:
        pal = raw["palette"]
        if isinstance(pal, str):
            if pal not in PALETTES:
                raise ValueError(f"'{path}.palette' must be one of {', '.join(PALETTES)} or a list of colours")
        elif isinstance(pal, list):
            if not 1 <= len(pal) <= PALETTE_MAX or not all(isinstance(c, str) and _HEX.match(c) for c in pal):
                raise ValueError(f"'{path}.palette' must hold 1…{PALETTE_MAX} colours #rrggbb")
        else:
            raise ValueError(f"'{path}.palette' must be a name ({', '.join(PALETTES)}) or a list of colours")
    if "seed" in raw:
        s = raw["seed"]
        if isinstance(s, bool) or not isinstance(s, int) or not 0 <= s <= LIMITS["seed"][1]:
            raise ValueError(f"'{path}.seed' must be a whole number ≥ 0")


def _default_seed(location_id: str) -> int:
    return int(hashlib.md5(f"window_glow:{location_id}".encode()).hexdigest()[:7], 16)


def resolve(style_glow: Any, location_glow: Any, location_id: str) -> Optional[Dict[str, Any]]:
    """The payload block: the style's value with the location's laid over it
    key by key; ``None`` without any value or with a share of 0."""
    merged: Dict[str, Any] = {}
    for layer in (sanitize(style_glow), sanitize(location_glow)):
        if layer:
            merged.update(layer)
    if not merged or float(merged.get("fraction", 0.0)) <= 0.0:
        return None
    pal = merged.get("palette", "warm")
    colors = PALETTES[pal] if isinstance(pal, str) else list(pal)
    return {"fraction": float(merged["fraction"]), "colors": colors,
            "strength": float(merged.get("strength", DEFAULT_STRENGTH)),
            "seed": int(merged.get("seed", _default_seed(location_id)))}


def lit_cells(block: Dict[str, Any]) -> List[int]:
    """Which of the 255 window cells are lit, with the native rule
    (``WindowGlow.Lit``): ``hash01(seed, i) < fraction``. For the World Dev
    lines and the smoke; the renderer computes its own."""
    return [i for i in range(255) if hash01(int(block["seed"]), i) < float(block["fraction"])]


def hash01(seed: int, i: int) -> float:
    """A 32-bit integer hash of (seed, i) mapped to [0, 1) — the SAME
    arithmetic as ``AnimaNative.Scene.WindowGlowMath.Hash01`` (vectors in
    shared/test-vectors/window_glow.json)."""
    h = (seed * 0x9E3779B1 + i * 0x85EBCA77) & 0xFFFFFFFF
    h ^= h >> 15
    h = (h * 0x2C1B3C6D) & 0xFFFFFFFF
    h ^= h >> 12
    h = (h * 0x297A2D39) & 0xFFFFFFFF
    h ^= h >> 15
    return h / 4294967296.0


def describe(block: Optional[Dict[str, Any]]) -> str:
    if not block:
        return "no lit windows"
    return (f"{block['fraction']:g} of the windows lit at night, strength {block['strength']:g}, "
            f"colours {','.join(block['colors'])}")
