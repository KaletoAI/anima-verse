"""The fields of ONE light — shared by prop variant lights, room lights and
world lights (Paket 3, contract § Prop lights v24 / § A9c).

Two readers with one vocabulary:

* :func:`sanitize_fields` is FORGIVING — what a stored sidecar, a layout
  write or a payload builder holds is clamped into range, an unknown word
  falls back to its default; a missing or malformed colour means "no light"
  (``None``).
* :func:`check_fields` is STRICT — World Dev and the editors' saves refuse
  a value out of range or an unknown key instead of clamping it, and the
  message names the field and its range.

The canonical form only carries what differs from today's light: ``kind``
and the three spot angles appear for a spot only, so an omni light written
before Paket 3 stays byte-identical in every sidecar and payload.
"""

import math
import re
from typing import Any, Dict, Iterable, Optional, Tuple

KINDS = ("omni", "spot")
FLICKERS = ("none", "candle", "fire", "neon", "pulse", "buzz")
WHENS = ("always", "night")

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

#: Inclusive ranges — the clamp of :func:`sanitize_fields`, the refusal of
#: :func:`check_fields`, the manual and the editors quote them.
LIMITS: Dict[str, Tuple[float, float]] = {
    "intensity": (0.05, 100.0),
    "range_m": (0.5, 40.0),
    "glow_m": (0.0, 2.0),
    "dir_deg": (-360.0, 360.0),
    "pitch_deg": (-90.0, 90.0),
    "cone_deg": (10.0, 120.0),
    "height_m": (-5.0, 60.0),
}

#: Defaults of the numbers a light may leave out.
DEFAULTS: Dict[str, float] = {
    "intensity": 1.5, "range_m": 4.0, "dir_deg": 0.0, "pitch_deg": -90.0, "cone_deg": 60.0,
}
#: A prop light glows a little by default (a lamp shade); a light without a
#: model has nothing to glow at and starts without a halo.
GLOW_DEFAULT_PROP = 0.10
GLOW_DEFAULT_FREE = 0.0

#: Above the ground or the floor, for a light without a model.
HEIGHT_DEFAULT_M = 2.5
#: Where a prop's light sits when no point is named (fractions of its box).
POINT_DEFAULT = (0.5, 0.9, 0.5)
KIND_DEFAULT, FLICKER_DEFAULT, WHEN_DEFAULT = KINDS[0], FLICKERS[0], WHENS[0]

#: The keys of the light itself (without its position).
FIELD_KEYS = ("color", "intensity", "range_m", "kind", "dir_deg", "pitch_deg", "cone_deg",
              "flicker", "when", "glow_m")
SPOT_KEYS = ("dir_deg", "pitch_deg", "cone_deg")


def _num(value: Any, default: float, key: str) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        value = default
    if not math.isfinite(value):
        value = default
    lo, hi = LIMITS[key]
    return min(hi, max(lo, value))


def _round(v: float) -> Any:
    v = round(float(v), 3)
    return v


def sanitize_fields(raw: Any, *, glow_default: float = GLOW_DEFAULT_PROP) -> Optional[Dict[str, Any]]:
    """The canonical light fields of ``raw`` (clamped), or ``None`` without a
    usable ``#rrggbb`` colour."""
    if not isinstance(raw, dict) or not _HEX.match(str(raw.get("color") or "")):
        return None
    out: Dict[str, Any] = {
        "color": str(raw["color"]).lower(),
        "intensity": _num(raw.get("intensity"), DEFAULTS["intensity"], "intensity"),
        "range_m": _num(raw.get("range_m"), DEFAULTS["range_m"], "range_m"),
        "flicker": raw.get("flicker") if raw.get("flicker") in FLICKERS else FLICKER_DEFAULT,
        "when": raw.get("when") if raw.get("when") in WHENS else WHEN_DEFAULT,
        "glow_m": _num(raw.get("glow_m"), glow_default, "glow_m"),
    }
    if raw.get("kind") == "spot":
        out["kind"] = "spot"
        out["dir_deg"] = _round(_num(raw.get("dir_deg"), DEFAULTS["dir_deg"], "dir_deg") % 360.0)
        out["pitch_deg"] = _round(_num(raw.get("pitch_deg"), DEFAULTS["pitch_deg"], "pitch_deg"))
        out["cone_deg"] = _round(_num(raw.get("cone_deg"), DEFAULTS["cone_deg"], "cone_deg"))
    return out


def field_defaults(glow_default: float) -> Dict[str, Any]:
    """What each field a light may leave out stands for in :func:`sanitize_fields`."""
    return {**DEFAULTS, "kind": KIND_DEFAULT, "flicker": FLICKER_DEFAULT, "when": WHEN_DEFAULT, "glow_m": glow_default}


def _fmt(v: float) -> str:
    return f"{v:g}"


def check_number(key: str, value: Any, path: str = "") -> float:
    """STRICT: ``value`` as a float inside ``LIMITS[key]``, else ValueError."""
    name = path or key
    lo, hi = LIMITS[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"'{name}' must be a number {_fmt(lo)}…{_fmt(hi)}")
    if not lo <= float(value) <= hi:
        raise ValueError(f"'{name}' {_fmt(float(value))} is outside {_fmt(lo)}…{_fmt(hi)}")
    return float(value)


def check_fields(raw: Any, *, extra: Iterable[str] = (), path: str = "light") -> None:
    """STRICT: raise ValueError naming the first unusable field; nothing is
    clamped. ``extra`` are the further keys the caller allows (points, lamps,
    position); it checks those itself."""
    if not isinstance(raw, dict):
        raise ValueError(f"'{path}' must be an object")
    allowed = set(FIELD_KEYS) | set(extra)
    unknown = sorted(k for k in raw if k not in allowed)
    if unknown:
        raise ValueError(f"'{path}' has unknown key(s) {', '.join(unknown)} — allowed: "
                         + ", ".join(sorted(allowed)))
    if not _HEX.match(str(raw.get("color") or "")):
        raise ValueError(f"'{path}.color' must be #rrggbb")
    for key in ("intensity", "range_m", "glow_m"):
        if key in raw:
            check_number(key, raw[key], f"{path}.{key}")
    kind = raw.get("kind", "omni")
    if kind not in KINDS:
        raise ValueError(f"'{path}.kind' must be one of: " + ", ".join(KINDS))
    for key in SPOT_KEYS:
        if key in raw:
            if kind != "spot":
                raise ValueError(f"'{path}.{key}' only applies to kind spot")
            check_number(key, raw[key], f"{path}.{key}")
    if "flicker" in raw and raw["flicker"] not in FLICKERS:
        raise ValueError(f"'{path}.flicker' must be one of: " + ", ".join(FLICKERS))
    if "when" in raw and raw["when"] not in WHENS:
        raise ValueError(f"'{path}.when' must be one of: " + ", ".join(WHENS))


def describe(light: Dict[str, Any]) -> str:
    """One short line: kind, colour, intensity, range (+ spot angles, flicker,
    night) — the World Dev listings print it."""
    if not light:
        return "-"
    parts = [light.get("kind", "omni"), str(light.get("color")),
             f"intensity {float(light.get('intensity', 0)):g}",
             f"range {float(light.get('range_m', 0)):g} m"]
    if light.get("kind") == "spot":
        parts.append(f"dir {float(light.get('dir_deg', 0)):g}° pitch "
                     f"{float(light.get('pitch_deg', 0)):g}° cone {float(light.get('cone_deg', 0)):g}°")
    if int(light.get("lamps") or 1) > 1:
        parts.append(f"{int(light['lamps'])} lamps")
    if light.get("flicker", "none") != "none":
        parts.append(f"flicker {light['flicker']}")
    if light.get("when") == "night":
        parts.append("night only")
    if float(light.get("glow_m") or 0) > 0:
        parts.append(f"glow {float(light['glow_m']):g} m")
    return " ".join(parts)
