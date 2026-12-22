"""The WORLD ATMOSPHERE — how the 3D world looks, as one world setting.

PURE OPTICS, like the far backdrop (``backdrop.py``, § A17): the visible hour,
a daylight cap, the sky, the ambient light, the fog, bloom and the tone map.
Nothing here touches the game clock — the server, NPC plans and prompts keep
the real ``game_time()``; only what the 3D client DRAWS follows ``visual_hour``.

ONE stored object (``atmosphere.settings`` in the world config, the shape of
the World Dev tool ``set_atmosphere``)::

    {"preset": "neon_night",            # start values (PRESETS), optional
     "visual_hour": "follow" | 0…24 | [from, to],
     "daylight_max": 0…1,
     "sky": {"zenith_day", "horizon_day", "zenith_night", "horizon_night",
             "stars", "moon", "horizon_glow": {"color", "strength"} | null},
     "ambient": {"day": {"sky", "ground", "intensity"}, "night": {…}},
     "fog": {"color" | null, "start_m", "end_m", "density",
             "height": {"height_m", "falloff_m"} | null},
     "bloom": {"enabled", "intensity", "threshold", "softness"},
     "tonemap": {"mapper": "linear|filmic|aces|agx", "exposure"},
     "light_budget": 6…32 | null,
     "weather": {"mode": "off|fixed|season", "rain", "wetness" | null,
                 "wind_deg", "wind"}}

Every key is optional. The RESOLVED atmosphere is DEFAULTS, then the preset's
values, then the stored individual values (field by field). DEFAULTS are the
client's constants of today, so a world whose stored object resolves to them
— nothing stored, or the preset ``default`` and nothing else — gets NO
``atmosphere`` block at all: the client then runs the very code it ran before
(the "bit-equal without values" promise of Paket 2).

ZONES (``atmosphere.zones``, a list) give areas of the world a look of their own::

    {"id", "label", "polygon": [[x, z], …], "blend_m": 0…300, "priority": -100…100,
     "preset" and the groups as above}

A zone is laid over the world's resolved atmosphere (``resolve_zone``), so what it
does not name it inherits; its preset ``default`` starts at DEFAULTS instead. How
the zones share a point is ``atmosphere_zones.py``.

This module is the only reader. ``validate_settings`` is STRICT (the World Dev
tool and the Setup save refuse what it rejects — nothing is clamped);
``get_settings`` is FORGIVING for the poll: a group that does not validate is
dropped with ONE warning (the ``backdrop.py`` channel) and the rest stays.
``validate_world`` / ``get_zones`` are the same pair for settings and zones; an
unusable zone is dropped whole, because half a zone looks like neither side.
"""

import copy
import math
import re
from functools import lru_cache
from typing import Any, Dict, List, Optional, Set, Tuple

from app.core.atmosphere_zones import Place, dominant_zone
from app.core.log import get_logger
from app.core.world_geometry import polygon_area, polygon_self_intersects
from app.models.terrain import MAX_COORD

logger = get_logger("atmosphere")

#: Config path of the stored object.
SETTING_PATH = "atmosphere.settings"
#: Config path of the zone list.
ZONES_PATH = "atmosphere.zones"

MAX_ZONES = 32
#: Limits of a zone's own fields (inclusive).
ZONE_POINTS = (3, 64)
#: An outline reaches as far as a terrain area may (``from_area`` copies one).
ZONE_COORD_M = (-MAX_COORD, MAX_COORD)
ZONE_BLEND_M = (0.0, 300.0)
ZONE_BLEND_DEFAULT = 80.0
ZONE_PRIORITY = (-100, 100)
_ZONE_LABEL_LEN = 80
_ZONE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
#: A zone's own fields; everything else in it is ``preset`` and the GROUPS.
_ZONE_FRAME = ("id", "label", "polygon", "blend_m", "priority")

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

TONEMAPPERS = ("linear", "filmic", "aces", "agx")
GROUPS = ("visual_hour", "daylight_max", "sky", "ambient", "fog", "bloom", "tonemap",
          "light_budget", "weather")
#: Paket 4: how the client draws rain (contract § A17b ``weather``).
#: ``off`` = no rain, no wet ground (today); ``fixed`` = always the set
#: state, and the prompt weather says "rain" while it rains; ``season`` =
#: rains while the season's weather is "rain" (snow is drawn dry for now).
WEATHER_MODES = ("off", "fixed", "season")
#: Paket 3: how many real lamps the client may light at once (contract
#: § A17b ``light_budget``). Unset (``None``) = today's pool: six lamps
#: chosen by distance, no light pools on the ground.
LIGHT_BUDGET = (6, 32)

#: Limits (inclusive) — the tool, the Setup save and the manual quote them.
LIMITS = {
    "hour": (0.0, 24.0),
    "daylight_max": (0.0, 1.0),
    "glow_strength": (0.0, 2.0),
    "ambient_intensity": (0.0, 4.0),
    "fog_m": (5.0, 600.0),
    "fog_density": (0.0, 1.0),
    "fog_height_m": (-50.0, 300.0),
    "fog_falloff_m": (1.0, 300.0),
    "bloom_intensity": (0.0, 4.0),
    "bloom_threshold": (0.0, 4.0),
    "bloom_softness": (0.0, 1.0),
    "exposure": (0.25, 4.0),
    "rain": (0.0, 1.0),
    "wetness": (0.0, 1.0),
    "wind_deg": (0.0, 360.0),
    "wind": (0.0, 1.0),
}

#: Today's look, field for field (the native client's constants: SkyLight.cs
#: SkyDay/SkyNight, StageLight.cs HemiSky/HemiGround, the hemisphere intensity
#: 0.35 + 1.2·day, Fog.cs 220–520 m, StageAmbience.cs linear tone map, no glow).
#: A ``None`` colour means "derived as today": a zenith of ``None`` is the
#: horizon darkened by the sky shader's own factor, a fog colour of ``None`` is
#: the current horizon (the sky colour the fog has always taken).
DEFAULTS: Dict[str, Any] = {
    "visual_hour": "follow",
    "daylight_max": 1.0,
    "sky": {
        "zenith_day": None, "horizon_day": "#9fc7e8",
        "zenith_night": None, "horizon_night": "#1a2340",
        "stars": True, "moon": True, "horizon_glow": None,
    },
    "ambient": {
        "day": {"sky": "#dfeeff", "ground": "#8a9a78", "intensity": 1.55},
        "night": {"sky": "#dfeeff", "ground": "#8a9a78", "intensity": 0.35},
    },
    "fog": {"color": None, "start_m": 220.0, "end_m": 520.0, "density": 1.0, "height": None},
    "bloom": {"enabled": False, "intensity": 0.8, "threshold": 1.0, "softness": 0.5},
    "tonemap": {"mapper": "linear", "exposure": 1.0},
    "light_budget": None,
    # wetness None = "as wet as it rains" (the resolved rain value).
    "weather": {"mode": "off", "rain": 0.5, "wetness": None, "wind_deg": 0.0, "wind": 0.2},
}

#: Start values per preset — each overrides DEFAULTS field by field.
PRESETS: Dict[str, Dict[str, Any]] = {
    "default": {},
    # Permanent smog night of a neon quarter: fixed 23:00, violet sky with a
    # petrol city glow, short sight, bloom on and the AgX roll-off so neon
    # emission shines past its surface instead of burning to white.
    "neon_night": {
        "visual_hour": 23.0,
        "daylight_max": 0.15,
        "sky": {
            "zenith_day": "#0d0818", "horizon_day": "#2a1638",
            "zenith_night": "#07050d", "horizon_night": "#2a1638",
            "stars": False, "moon": False,
            "horizon_glow": {"color": "#138f94", "strength": 0.5},
        },
        "ambient": {
            "day": {"sky": "#6a5a9c", "ground": "#1d3a44", "intensity": 0.9},
            "night": {"sky": "#5a4a8c", "ground": "#1d3a44", "intensity": 0.6},
        },
        "fog": {"color": "#2a1638", "start_m": 15.0, "end_m": 140.0, "density": 0.92,
                "height": None},
        "bloom": {"enabled": True, "intensity": 0.9, "threshold": 0.9, "softness": 0.6},
        "tonemap": {"mapper": "agx", "exposure": 1.15},
        # A neon street has dozens of signs: sixteen real lamps, the rest
        # as halo + light pool (Paket 3).
        "light_budget": 16,
    },
    # A grey, low sky: the clock runs, but noon never gets brighter than a
    # cloudy morning; no stars, no moon, a nearer haze.
    "overcast": {
        "daylight_max": 0.6,
        "sky": {
            "zenith_day": "#8f99a3", "horizon_day": "#b7bec5",
            "zenith_night": "#101317", "horizon_night": "#1f242b",
            "stars": False, "moon": False,
        },
        "ambient": {
            "day": {"sky": "#c9d0d6", "ground": "#7d8377", "intensity": 1.3},
            "night": {"sky": "#9aa4b0", "ground": "#5c6258", "intensity": 0.3},
        },
        "fog": {"start_m": 60.0, "end_m": 360.0},
        "tonemap": {"mapper": "filmic", "exposure": 1.0},
    },
    # Late golden hour held still: the sun low in the west, a warm glow at the
    # horizon, a soft bloom.
    "dusk": {
        "visual_hour": 17.6,
        "sky": {"horizon_glow": {"color": "#ff8a4c", "strength": 0.3}},
        "fog": {"start_m": 120.0, "end_m": 450.0},
        "bloom": {"enabled": True, "intensity": 0.5, "threshold": 1.0, "softness": 0.5},
        "tonemap": {"mapper": "filmic", "exposure": 1.05},
    },
}

#: The neon night in steady rain (Paket 4): neon_night plus rain 0.5 — the
#: wet ground follows the rain, the drops drift a little to the east.
PRESETS["rain_night"] = {
    **copy.deepcopy(PRESETS["neon_night"]),
    "weather": {"mode": "fixed", "rain": 0.5, "wind_deg": 90.0, "wind": 0.25},
}

_warned: Dict[str, bool] = {}


def _warn_once(key: str, msg: str, *args: Any) -> None:
    if not _warned.get(key):
        _warned[key] = True
        logger.warning(msg, *args)


# ── strict validation ─────────────────────────────────────────────────────

def _is_num(v: Any) -> bool:
    try:
        return (isinstance(v, (int, float)) and not isinstance(v, bool)
                and math.isfinite(float(v)))
    except OverflowError:  # a whole number no float can hold
        return False


def _fmt(v: float) -> str:
    return str(int(v)) if float(v) == int(v) else str(v)


def _is_whole(v: Any, limits: Tuple[int, int]) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and limits[0] <= v <= limits[1]


def _num(path: str, v: Any, limit: str) -> None:
    _within(path, v, LIMITS[limit])


def _within(path: str, v: Any, limits: Tuple[float, float]) -> None:
    lo, hi = limits
    if not _is_num(v) or not lo <= float(v) <= hi:
        raise ValueError(f"'{path}' must be a number {_fmt(lo)}…{_fmt(hi)}")


def _colour(path: str, v: Any, nullable: bool = False) -> None:
    if v is None and nullable:
        return
    if not isinstance(v, str) or not _HEX.match(v):
        raise ValueError(f"'{path}' must be a colour \"#rrggbb\""
                         + (" or null" if nullable else ""))


def _bool(path: str, v: Any) -> None:
    if not isinstance(v, bool):
        raise ValueError(f"'{path}' must be true or false")


def _keys(path: str, v: Any, allowed: Tuple[str, ...]) -> Dict[str, Any]:
    if not isinstance(v, dict):
        raise ValueError(f"'{path}' must be an object")
    extra = [k for k in v if k not in allowed]
    if extra:
        raise ValueError(f"'{path}' has unknown key(s) {', '.join(map(repr, extra))} — "
                         f"allowed: {', '.join(allowed)}")
    return v


def _check_visual_hour(v: Any) -> None:
    if v == "follow":
        return
    if _is_num(v):
        _num("visual_hour", v, "hour")
        return
    if isinstance(v, list) and len(v) == 2 and all(_is_num(x) for x in v):
        _num("visual_hour[0]", v[0], "hour")
        _num("visual_hour[1]", v[1], "hour")
        if float(v[0]) % 24 == float(v[1]) % 24:
            raise ValueError("'visual_hour' range needs two different hours — "
                             "one hour is a fixed number")
        return
    raise ValueError("'visual_hour' must be \"follow\", an hour 0…24 or a range [from, to]")


def _check_sky(v: Any) -> None:
    _keys("sky", v, ("zenith_day", "horizon_day", "zenith_night", "horizon_night",
                     "stars", "moon", "horizon_glow"))
    for k in ("zenith_day", "zenith_night"):
        if k in v:
            _colour(f"sky.{k}", v[k], nullable=True)
    for k in ("horizon_day", "horizon_night"):
        if k in v:
            _colour(f"sky.{k}", v[k])
    for k in ("stars", "moon"):
        if k in v:
            _bool(f"sky.{k}", v[k])
    if "horizon_glow" in v and v["horizon_glow"] is not None:
        g = _keys("sky.horizon_glow", v["horizon_glow"], ("color", "strength"))
        if "color" in g:
            _colour("sky.horizon_glow.color", g["color"])
        if "strength" in g:
            _num("sky.horizon_glow.strength", g["strength"], "glow_strength")


def _check_ambient(v: Any) -> None:
    _keys("ambient", v, ("day", "night"))
    for part in ("day", "night"):
        if part not in v:
            continue
        a = _keys(f"ambient.{part}", v[part], ("sky", "ground", "intensity"))
        for k in ("sky", "ground"):
            if k in a:
                _colour(f"ambient.{part}.{k}", a[k])
        if "intensity" in a:
            _num(f"ambient.{part}.intensity", a["intensity"], "ambient_intensity")


def _check_fog(v: Any) -> None:
    _keys("fog", v, ("color", "start_m", "end_m", "density", "height"))
    if "color" in v:
        _colour("fog.color", v["color"], nullable=True)
    for k in ("start_m", "end_m"):
        if k in v:
            _num(f"fog.{k}", v[k], "fog_m")
    if "density" in v:
        _num("fog.density", v["density"], "fog_density")
    if "height" in v and v["height"] is not None:
        h = _keys("fog.height", v["height"], ("height_m", "falloff_m"))
        if "height_m" in h:
            _num("fog.height.height_m", h["height_m"], "fog_height_m")
        if "falloff_m" in h:
            _num("fog.height.falloff_m", h["falloff_m"], "fog_falloff_m")


def _check_bloom(v: Any) -> None:
    _keys("bloom", v, ("enabled", "intensity", "threshold", "softness"))
    if "enabled" in v:
        _bool("bloom.enabled", v["enabled"])
    for k, lim in (("intensity", "bloom_intensity"), ("threshold", "bloom_threshold"),
                   ("softness", "bloom_softness")):
        if k in v:
            _num(f"bloom.{k}", v[k], lim)


def _check_tonemap(v: Any) -> None:
    _keys("tonemap", v, ("mapper", "exposure"))
    if "mapper" in v and v["mapper"] not in TONEMAPPERS:
        raise ValueError("'tonemap.mapper' must be one of: " + ", ".join(TONEMAPPERS))
    if "exposure" in v:
        _num("tonemap.exposure", v["exposure"], "exposure")


def _check_light_budget(v: Any) -> None:
    lo, hi = LIGHT_BUDGET
    if v is None:
        return  # an explicit "unset" over a preset's budget (neon_night brings 16)
    if not _is_whole(v, LIGHT_BUDGET):
        raise ValueError(f"'light_budget' must be a whole number {lo}…{hi} (real lamps at once) "
                         "or null = today's six by distance")


def _check_weather(v: Any) -> None:
    _keys("weather", v, ("mode", "rain", "wetness", "wind_deg", "wind"))
    if "mode" in v and v["mode"] not in WEATHER_MODES:
        raise ValueError("'weather.mode' must be one of: " + ", ".join(WEATHER_MODES))
    for k in ("rain", "wind_deg", "wind"):
        if k in v:
            _num(f"weather.{k}", v[k], k)
    if "wetness" in v and v["wetness"] is not None:
        _num("weather.wetness", v["wetness"], "wetness")


_CHECKS = {
    "light_budget": _check_light_budget,
    "weather": _check_weather,
    "visual_hour": _check_visual_hour,
    "daylight_max": lambda v: _num("daylight_max", v, "daylight_max"),
    "sky": _check_sky,
    "ambient": _check_ambient,
    "fog": _check_fog,
    "bloom": _check_bloom,
    "tonemap": _check_tonemap,
}


def _known_preset(v: Any) -> bool:
    return isinstance(v, str) and v in PRESETS


def _check_values(settings: Dict[str, Any]) -> None:
    """The preset and every group that is there, each on its own."""
    if "preset" in settings and not _known_preset(settings["preset"]):
        raise ValueError("'preset' must be one of: " + ", ".join(PRESETS))
    for group in GROUPS:
        if group in settings:
            _CHECKS[group](settings[group])


def _check_resolved(r: Dict[str, Any]) -> None:
    """What only the MERGED values can break (a preset's start with an own end)."""
    fog = r["fog"]
    if float(fog["start_m"]) >= float(fog["end_m"]):
        raise ValueError(f"'fog.start_m' ({_fmt(float(fog['start_m']))}) must lie below "
                         f"'fog.end_m' ({_fmt(float(fog['end_m']))}) — the fog would "
                         f"never thicken")
    glow = r["sky"]["horizon_glow"]
    if glow is not None and ("color" not in glow or "strength" not in glow):
        raise ValueError("'sky.horizon_glow' needs both 'color' and 'strength'")
    height = fog["height"]
    if height is not None and ("height_m" not in height or "falloff_m" not in height):
        raise ValueError("'fog.height' needs both 'height_m' and 'falloff_m'")


def validate_settings(settings: Any) -> None:
    """STRICT: raise ValueError naming the first unusable path; nothing is clamped."""
    if settings is None:
        return
    _keys("atmosphere", settings, ("preset",) + GROUPS)
    _check_values(settings)
    _check_resolved(resolve(settings))


@lru_cache(maxsize=256)
def _outline_crosses(points: Tuple[Tuple[float, float], ...]) -> bool:
    """Remembered per outline: every reader checks the zones, and the test is quadratic."""
    return polygon_self_intersects(points)


def _check_frame(zone: Dict[str, Any]) -> None:
    """The zone's own fields: id, label, outline, transition width, priority."""
    zone_id, label, polygon = zone.get("id"), zone.get("label"), zone.get("polygon")
    if not isinstance(zone_id, str) or not _ZONE_ID.fullmatch(zone_id):
        raise ValueError("'id' must be 1…64 characters a-z, 0-9, - and _, "
                         "starting with a letter or a digit")
    if not isinstance(label, str) or not label.strip() or len(label) > _ZONE_LABEL_LEN:
        raise ValueError(f"'label' must be a text of 1…{_ZONE_LABEL_LEN} characters")
    lo, hi = ZONE_POINTS
    if not isinstance(polygon, list) or not lo <= len(polygon) <= hi:
        raise ValueError(f"'polygon' must be a list of {lo}…{hi} points [x, z] in world metres")
    for i, point in enumerate(polygon):
        if not isinstance(point, list) or len(point) != 2 or not all(
                _is_num(c) and ZONE_COORD_M[0] <= c <= ZONE_COORD_M[1] for c in point):
            raise ValueError(f"'polygon[{i}]' must be a point [x, z] of two numbers "
                             f"{_fmt(ZONE_COORD_M[0])}…{_fmt(ZONE_COORD_M[1])} (world metres)")
    if polygon[0] == polygon[-1]:
        raise ValueError("'polygon' repeats its first point at the end — leave out "
                         "the closing point; the ring closes by itself")
    if _outline_crosses(tuple(map(tuple, polygon))):
        raise ValueError("'polygon' crosses itself — list the corners in order around the area")
    if not polygon_area(polygon) > 1.0:
        raise ValueError("'polygon' must enclose more than 1 m²")
    if "blend_m" in zone:
        _within("blend_m", zone["blend_m"], ZONE_BLEND_M)
    if "priority" in zone and not _is_whole(zone["priority"], ZONE_PRIORITY):
        raise ValueError(f"'priority' must be a whole number {ZONE_PRIORITY[0]}…{ZONE_PRIORITY[1]}")


def _zone_name(zone: Any, index: int) -> str:
    """What a message calls a zone: its label, else its id, else its place in the list."""
    for key in ("label", "id"):
        value = zone.get(key) if isinstance(zone, dict) else None
        if isinstance(value, str) and value.strip():
            return value[:_ZONE_LABEL_LEN]
    return f"#{index + 1}"


def _check_zone(zone: Any, index: int, world: Optional[Dict[str, Any]], taken: Set[str]) -> None:
    """One zone of the list, resolved over the world too; ``taken`` holds the
    ids before it and gets this one."""
    try:
        _keys("zone", zone, _ZONE_FRAME + ("preset",) + GROUPS)
        _check_frame(zone)
        if zone["id"] in taken:
            raise ValueError(f"'id' {zone['id']!r} belongs to another zone already")
        _check_values(zone)
        _check_resolved(resolve_zone(world, zone))
    except ValueError as e:
        raise ValueError(f'zone "{_zone_name(zone, index)}": {e}') from None
    taken.add(zone["id"])


def validate_zones(zones: Any, world: Optional[Dict[str, Any]]) -> None:
    """STRICT, like ``validate_settings``: raise ValueError naming the zone and the
    path. ``world`` are the valid world settings the zones inherit from."""
    if not isinstance(zones, list):
        raise ValueError("'zones' must be a list")
    if len(zones) > MAX_ZONES:
        raise ValueError(f"'zones' holds {len(zones)} zones — at most {MAX_ZONES}")
    taken: Set[str] = set()
    for i, zone in enumerate(zones):
        _check_zone(zone, i, world, taken)


def validate_world(part: Optional[Dict[str, Any]]) -> None:
    """The whole ``atmosphere`` section of a world config: the settings, then the
    zones against them. Both write paths of ``config_admin`` call this, so a world
    change that breaks an inheriting zone is refused with that zone's label."""
    part = part or {}
    settings = part.get("settings")
    validate_settings(settings)
    if "zones" in part:
        validate_zones(part["zones"], settings)


# ── resolution ────────────────────────────────────────────────────────────

def _lower(v: Any) -> Any:
    if isinstance(v, str) and _HEX.match(v):
        return v.lower()
    if isinstance(v, dict):
        return {k: _lower(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_lower(x) for x in v]
    return v


def _overlay(base: Any, top: Any) -> Any:
    """Field by field: a dict laid over a dict merges; anything else replaces
    (a ``null`` glow/height switches that part off)."""
    if isinstance(base, dict) and isinstance(top, dict):
        out = dict(base)
        for k, v in top.items():
            out[k] = _overlay(base.get(k), v)
        return out
    return copy.deepcopy(top)


def resolve(settings: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """DEFAULTS → preset → stored values, every field filled. PURE."""
    return _lay_over({**DEFAULTS, "preset": "default"}, settings or {})


def zone_settings(zone: Dict[str, Any]) -> Dict[str, Any]:
    """The part of a zone that has the shape of the world settings."""
    return {k: zone[k] for k in ("preset",) + GROUPS if k in zone}


def resolve_zone(world: Optional[Dict[str, Any]], zone: Dict[str, Any]) -> Dict[str, Any]:
    """The world's resolved atmosphere → the zone's preset → the zone's values, in
    the shape of ``resolve``. The preset ``default`` inherits nothing: it starts
    at DEFAULTS. PURE."""
    own = zone_settings(zone)
    return resolve(own) if own.get("preset") == "default" else _lay_over(resolve(world), own)


def _lay_over(base: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    """A resolved atmosphere with the preset and the values of ``settings`` on top."""
    out = copy.deepcopy(base)
    if _known_preset(settings.get("preset")):
        out["preset"] = settings["preset"]
        out = _overlay(out, PRESETS[out["preset"]])
    for group in GROUPS:
        if group in settings:
            out[group] = _overlay(out[group], settings[group])
    return _lower(out)


def visual_hour_block(v: Any) -> Dict[str, Any]:
    """The payload form of ``visual_hour``: ``{"mode": "follow"}``,
    ``{"mode": "fixed", "hour"}`` or ``{"mode": "range", "from", "to"}``."""
    if _is_num(v):
        return {"mode": "fixed", "hour": float(v)}
    if isinstance(v, list) and len(v) == 2:
        return {"mode": "range", "from": float(v[0]), "to": float(v[1])}
    return {"mode": "follow"}


def map_visual_hour(v: Any, hour: float) -> float:
    """The hour the client DRAWS for a real game hour (contract § A17b):
    follow = the hour; fixed = that hour; a range [from, to] maps the whole
    day 0…24 linearly onto from → to, going forward past midnight when
    ``to < from`` (so [20, 4] is a night of 8 hours). The native twin is
    ``AtmosphereSpec.VisualHour``."""
    block = visual_hour_block(v)
    if block["mode"] == "fixed":
        return block["hour"] % 24.0
    if block["mode"] == "range":
        span = (block["to"] - block["from"]) % 24.0
        return (block["from"] + (hour % 24.0) / 24.0 * span) % 24.0
    return hour


def _float_numbers(v: Any) -> Any:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, dict):
        return {k: _float_numbers(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_float_numbers(x) for x in v]
    return v


def weather_block(w: Dict[str, Any]) -> Dict[str, Any]:
    """The payload form of a resolved ``weather`` group: every number a
    float, ``wetness`` resolved (``None`` = the rain value)."""
    return {"mode": w["mode"], "rain": float(w["rain"]),
            "wetness": float(w["rain"] if w["wetness"] is None else w["wetness"]),
            "wind_deg": float(w["wind_deg"]), "wind": float(w["wind"])}


def weather_now(w: Dict[str, Any], season_weather: str) -> Dict[str, float]:
    """What the client draws NOW for a weather block (``weather_block``)
    and the season's own weather word: ``fixed`` = the set values always,
    ``season`` = the set values while the season says "rain" (snow is drawn
    dry for now), else nothing. PURE — the native twin is ``WeatherSpec.Now``."""
    if w.get("mode") == "fixed" or (w.get("mode") == "season" and season_weather == "rain"):
        return {"rain": float(w["rain"]), "wetness": float(w["wetness"])}
    return {"rain": 0.0, "wetness": 0.0}


def _is_today(r: Dict[str, Any]) -> bool:
    """Whether a RESOLVED atmosphere is today's look, whatever its preset is
    called. The weather counts only when its mode is not ``off``: an "off"
    weather with other numbers is still today's look."""
    return r["weather"]["mode"] == "off" and all(
        _float_numbers(r[g]) == _float_numbers(DEFAULTS[g]) for g in GROUPS if g != "weather")


def payload_block(settings: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The worldmap's ``atmosphere`` block for stored settings, or ``None``
    when they resolve to today's look (the key then stays out)."""
    r = resolve(settings)
    return None if _is_today(r) else _block(r)


def _block(r: Dict[str, Any]) -> Dict[str, Any]:
    """The payload form of a RESOLVED atmosphere (contract § A17b). The key
    ``weather`` stays out while its mode is ``off``."""
    block = _float_numbers({g: r[g] for g in GROUPS if g not in ("visual_hour", "weather")})
    block["preset"] = r["preset"]
    block["visual_hour"] = visual_hour_block(r["visual_hour"])
    if r["light_budget"] is not None:
        block["light_budget"] = int(r["light_budget"])
    if r["weather"]["mode"] != "off":
        block["weather"] = weather_block(r["weather"])
    return block


# ── reading the world setting ─────────────────────────────────────────────

def get_settings() -> Dict[str, Any]:
    """The stored object, FORGIVING: an unusable group is dropped with one
    warning per group (the poll must keep running), the rest stays."""
    from app.core import config
    raw = config.get(SETTING_PATH, {})
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict):
        _warn_once("settings", "Unusable %s (%r) — using today's look", SETTING_PATH, raw)
        return {}
    out: Dict[str, Any] = {}
    for key, value in raw.items():
        if key == "preset":
            if _known_preset(value):
                out["preset"] = value
            else:
                _warn_once("preset", "Unknown atmosphere preset %r — ignored", value)
            continue
        if key not in _CHECKS:
            _warn_once("key:" + str(key), "Unknown atmosphere key %r — ignored", key)
            continue
        try:
            _CHECKS[key](value)
        except ValueError as e:
            _warn_once("group:" + key,
                       "Unusable atmosphere %s — using the preset/default: %s", key, e)
            continue
        out[key] = value
    try:
        _check_resolved(resolve(out))
    except ValueError as e:
        _warn_once("resolved",
                   "Unusable atmosphere (%s) — fog and sky from the preset/default", e)
        for key in ("fog", "sky"):
            out.pop(key, None)
    return out


def get_zones() -> List[Dict[str, Any]]:
    """The stored zones, FORGIVING: a zone the strict check refuses is dropped with
    one warning, the rest stays. ``blend_m`` and ``priority`` are filled in."""
    from app.core import config
    raw = config.get(ZONES_PATH, [])
    if raw in (None, []):
        return []
    if not isinstance(raw, list):
        _warn_once("zones", "Unusable %s (%r) — no zones", ZONES_PATH, raw)
        return []
    world = get_settings()
    out: List[Dict[str, Any]] = []
    taken: Set[str] = set()
    for i, zone in enumerate(raw):
        if len(out) == MAX_ZONES:
            _warn_once("zones:max", "More than %d atmosphere zones — the rest is ignored", MAX_ZONES)
            break
        try:
            _check_zone(zone, i, world, taken)
        except ValueError as e:
            _warn_once(f"zone:{i}:{e}", "Unusable atmosphere zone — ignored: %s", e)
            continue
        out.append({"blend_m": ZONE_BLEND_DEFAULT, "priority": 0, **copy.deepcopy(zone)})
    return out


def get_atmosphere() -> Optional[Dict[str, Any]]:
    """The worldmap payload's ``atmosphere`` block, or ``None`` (today's look).
    A weather block carries ``now`` — the rain and wetness of this moment
    (``weather_now`` against the season the game clock stands in)."""
    block = payload_block(get_settings())
    if block and "weather" in block:
        block["weather"]["now"] = weather_now(block["weather"], _season_weather())
    return block


def get_atmosphere_zones() -> Optional[List[Dict[str, Any]]]:
    """The worldmap payload's ``atmosphere_zones`` (contract § A17d), or ``None``
    without zones. Each zone carries its resolved atmosphere, ``weather.now``
    included, and ``today: true`` when that is today's look: the client cannot
    tell from the values, and its fog then counts from the camera. The label
    stays here — it could name a place nobody has found yet."""
    zones = get_zones()
    if not zones:
        return None
    world, season_weather = get_settings(), _season_weather()
    out = []
    for zone in zones:
        r = resolve_zone(world, zone)
        block = _block(r)
        if "weather" in block:
            block["weather"]["now"] = weather_now(block["weather"], season_weather)
        out.append({"id": zone["id"], "polygon": _float_numbers(zone["polygon"]),
                    "blend_m": float(zone["blend_m"]), "priority": zone["priority"],
                    **({"today": True} if _is_today(r) else {}), "atmosphere": block})
    return out


def settings_at(at: Place) -> Dict[str, Any]:
    """The RESOLVED atmosphere at a place: that of the zone with the largest share
    there, else the world's. A callable is asked only when there are zones."""
    world = get_settings()
    zones = [] if at is None else get_zones()
    point = at() if zones and callable(at) else at
    if zones and point is not None:
        zone_id = dominant_zone(*point, zones)
        for zone in zones:
            if zone["id"] == zone_id:
                return resolve_zone(world, zone)
    return resolve(world)


def _season_weather() -> str:
    """The season's OWN weather word now (before the fixed-mode override)."""
    try:
        from app.core.timeutils import game_time
        return str(game_time().season_atmosphere().get("weather") or "dry")
    except Exception as e:  # noqa: BLE001 — the poll must keep running
        _warn_once("season_weather", "Season weather unreadable (%s) — drawn dry", e)
        return "dry"


#: The prompt note of a fixed weather that is wet without rain.
AFTER_RAIN_NOTE = "wet streets after the rain"


def prompt_weather(season_atm: Dict[str, Any], at: Place = None) -> Dict[str, Any]:
    """ONE TRUTH for the prompt (Paket 4): with ``weather.mode`` fixed, the
    weather word every prompt and client reads says "rain" while it rains
    visibly, "dry" (with the after-the-rain note when the ground is wet)
    while it does not — whatever the season says. ``season`` and ``off``
    hand the season's atmosphere back unchanged. ``at`` is the place the
    prompt speaks of; without one the world's weather counts. Returns
    ``{"weather", "note"}`` to lay over the season dict."""
    try:
        r = settings_at(at)
    except Exception as e:  # noqa: BLE001 — a prompt must never fail on this
        _warn_once("prompt_weather", "Atmosphere unreadable for the prompt weather (%s)", e)
        return {}
    w = r["weather"]
    if w["mode"] != "fixed":
        return {}
    b = weather_block(w)
    word = "rain" if b["rain"] > 0 else "dry"
    if word == "dry" and b["wetness"] > 0:
        return {"weather": "dry", "note": AFTER_RAIN_NOTE}
    if word == season_atm.get("weather"):
        return {}
    return {"weather": word, "note": ""}


# ── the World Dev patch ───────────────────────────────────────────────────

def _patch_group(stored: Any, sent: Any) -> Any:
    """A sent group laid over the stored one key by key (nested objects too);
    a sent value replaces — ``null`` included, which for ``horizon_glow``,
    ``height`` and the nullable colours IS a value."""
    if not isinstance(sent, dict) or not isinstance(stored, dict):
        return copy.deepcopy(sent)
    out = copy.deepcopy(stored)
    for k, v in sent.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _patch_group(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def apply_patch(stored: Dict[str, Any], args: Dict[str, Any]) -> Dict[str, Any]:
    """``set_atmosphere``'s write rule. ``preset`` first: naming a preset
    (also ``null`` = none) starts over from it — every individual value stored
    before is dropped; then the groups of this call are laid on top. A group
    sent as ``null`` goes back to the preset/default as a whole."""
    return _patch_settings(stored or {}, args, no_preset=(None, "default"))


def apply_zone_patch(stored: Dict[str, Any], args: Dict[str, Any]) -> Dict[str, Any]:
    """The same write rule for one zone, with one difference: ``default`` is stored,
    because in a zone it means today's look instead of the world's; only ``null``
    means no preset. A sent id, label, outline, width or priority replaces the
    stored one."""
    frame = {k: copy.deepcopy(v) for part in (stored, args) for k, v in part.items() if k in _ZONE_FRAME}
    return {**frame, **_patch_settings(zone_settings(stored), args, no_preset=(None,))}


def _patch_settings(stored: Dict[str, Any], args: Dict[str, Any],
                    no_preset: Tuple[Optional[str], ...]) -> Dict[str, Any]:
    """Preset and groups of a patch; a preset in ``no_preset`` is not stored."""
    out = copy.deepcopy(stored)
    if "preset" in args:
        out = {} if args["preset"] in no_preset else {"preset": args["preset"]}
    for group in GROUPS:
        if group not in args:
            continue
        if args[group] is None:
            out.pop(group, None)
        elif isinstance(args[group], dict):
            out[group] = _patch_group(out.get(group), args[group])
        else:
            out[group] = copy.deepcopy(args[group])
    return _lower(out)


# ── text ──────────────────────────────────────────────────────────────────

def _hour_text(v: Any) -> str:
    b = visual_hour_block(v)
    if b["mode"] == "fixed":
        return f"fixed {b['hour']:g} h"
    if b["mode"] == "range":
        return f"range {b['from']:g}→{b['to']:g} h"
    return "follows the clock"


def describe(settings: Optional[Dict[str, Any]] = None) -> List[str]:
    """The world_overview lines (preset, visible hour, fog, bloom)."""
    s = get_settings() if settings is None else settings
    r = resolve(s)
    own = [g for g in GROUPS if g in s]
    fog = r["fog"]
    fog_txt = (f"{fog['start_m']:g}–{fog['end_m']:g} m, density {fog['density']:g}, "
               f"colour {fog['color'] or 'the horizon'}"
               + (f", height fog below {fog['height']['height_m']:g} m "
                  f"(falloff {fog['height']['falloff_m']:g} m)" if fog["height"] else ""))
    bloom = r["bloom"]
    bloom_txt = (f"on (intensity {bloom['intensity']:g}, threshold {bloom['threshold']:g}, "
                 f"softness {bloom['softness']:g})" if bloom["enabled"] else "off")
    return [
        f"atmosphere: preset {r['preset']}"
        + (f", own values: {', '.join(own)}" if own else "")
        + ("" if payload_block(s) else " — today's look"),
        f"  visible hour: {_hour_text(r['visual_hour'])}; daylight max {r['daylight_max']:g}",
        f"  fog: {fog_txt}",
        f"  bloom: {bloom_txt}; tone map {r['tonemap']['mapper']} × "
        f"{r['tonemap']['exposure']:g}",
        "  lights: " + (f"budget {r['light_budget']} real lamps, chosen by effect, the rest "
                        "halo + light pool" if r["light_budget"] is not None
                        else "today's six lamps by distance (no light_budget)"),
        "  weather: " + weather_text(r["weather"]),
    ]


def weather_text(w: Dict[str, Any]) -> str:
    """One line for a resolved weather group (world_overview, map_region)."""
    if w["mode"] == "off":
        return "off — no rain drawn, dry ground (today's look)"
    b = weather_block(w)
    return (f"{w['mode']} — rain {b['rain']:g}, wetness {b['wetness']:g}"
            + ("" if w["wetness"] is not None else " (= rain)")
            + f", wind {b['wind']:g} toward {b['wind_deg']:g}°"
            + (" (only while the season says rain)" if w["mode"] == "season" else ""))
