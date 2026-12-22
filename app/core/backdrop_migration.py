"""One-time migration of the far backdrop: the nine flat ``game.backdrop_*`` settings
(one style for the whole horizon) become one entry of ``game.backdrop_sections``.

A load migration of the config (``config._apply_file_migrations``): ``load()``
applies it in memory, ``migrate_file()`` persists it at boot (backup in
``.config-history/`` first). The section draws exactly what the flat settings drew,
so the values pass through the clamps their reader had; only what differs from
``backdrop.DEFAULTS`` is written.
"""

import math
from typing import Any, Dict, Optional

from app.core import backdrop
from app.core.log import get_logger

logger = get_logger("backdrop")

#: The flat settings this removes. ``backdrop_enabled`` stays as the switch.
FLAT_KEYS = ("backdrop_arc", "backdrop_height_m", "backdrop_seed", "backdrop_style", "backdrop_tower_min_m",
             "backdrop_density", "backdrop_palette", "backdrop_air_traffic", "backdrop_air_traffic_density")


def _number(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _clamped(raw: Any, key: str, low: float, high: float) -> float:
    value = _number(raw)
    if value is None or value <= 0:
        value = backdrop.DEFAULTS[key]
    return min(max(value, low), high)


def _seed(raw: Any) -> int:
    """Whole numbers only; negatives and oversized ones wrap into uint32."""
    if isinstance(raw, str):
        try:
            return int(raw.strip()) % 2 ** 32
        except ValueError:
            return backdrop.DEFAULTS["seed"]
    value = _number(raw)
    if value is None or value != int(value):
        return backdrop.DEFAULTS["seed"]
    return int(raw) % 2 ** 32


def _section(game: Dict[str, Any]) -> Dict[str, Any]:
    """The flat settings as one full section, every value as their reader resolved it."""
    words = [w.strip().upper() for w in str(game.get("backdrop_arc") or "").split(",")]
    style = str(game.get("backdrop_style") or "").strip().lower()
    style = style if style in backdrop.STYLES else backdrop.STYLES[0]
    height = _clamped(game.get("backdrop_height_m"), "height_m", *backdrop.HEIGHT_M)
    # A mountain ridge has no towers: its lowest tower only waits for a change of style.
    top = height - backdrop.TOWER_GAP_M if style == "skyline" else backdrop.TOWER_MIN_M[1]
    palette = [c.strip().lower() for c in str(game.get("backdrop_palette") or "").split(",") if c.strip()]
    lanes = _number(game.get("backdrop_air_traffic"))
    return {
        "arcs": [w for w in dict.fromkeys(words) if w in backdrop.SEGMENTS],
        "style": style,
        "height_m": height,
        "seed": _seed(game.get("backdrop_seed")),
        "tower_min_m": min(_clamped(game.get("backdrop_tower_min_m"), "tower_min_m", *backdrop.TOWER_MIN_M), top),
        "density": _clamped(game.get("backdrop_density"), "density", *backdrop.SHARE),
        "palette": palette if backdrop.is_palette(palette) else list(backdrop.DEFAULTS["palette"]),
        "air_traffic": (min(int(lanes), backdrop.AIR_TRAFFIC[1])
                        if lanes is not None and lanes >= 0 and lanes == int(lanes) else 0),
        "air_traffic_density": _clamped(game.get("backdrop_air_traffic_density"), "air_traffic_density",
                                        *backdrop.SHARE),
    }


def migrate(game: Dict[str, Any]) -> bool:
    """Convert a stored ``game`` section in place; True when anything changed.

    A stored list is never touched — the flat settings beside it only go. Without
    one, a world that is switched on or holds a dial off its default gets one
    section; the switch alone counts, because it drew mountains all around."""
    changed = False
    if "backdrop_sections" not in game:
        full = _section(game)
        own = {k: v for k, v in full.items() if v != backdrop.DEFAULTS[k]}
        if own or backdrop.is_enabled(game.get("backdrop_enabled")):
            game["backdrop_sections"] = [{"arcs": full["arcs"], "style": full["style"], **own}]
            logger.info("Far backdrop settings moved to game.backdrop_sections: %s", game["backdrop_sections"][0])
            changed = True
    for key in FLAT_KEYS:
        if key in game:
            del game[key]
            changed = True
    return changed
