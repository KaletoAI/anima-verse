"""Building styles: shipped JSON seeds with whole-entry world overrides."""
import json
import math
import re
import sqlite3
from typing import Any, Dict, Optional

from app.core.log import get_logger
from app.core.paths import get_shared_dir
from app.core.hull_util import tone
from app.core.surface_textures import safe_kind

SHARED_DIR = get_shared_dir() / "building_styles"
STORES = ("shared", "world")
WORLD_TABLE = "building_styles_world"
MATERIAL_KEYS = ("wall", "wall_ground", "plinth", "roof", "trim", "door", "chimney", "facade_module")
ROOF_FORMS = ("gable", "hip", "shed", "flat")
#: The facade-fitting shares of a high-rise style (Paket 5) and their upper
#: bound; ``fire_escapes`` counts sides, everything else is a share 0…1.
FITTING_LIMITS = {"fire_escapes": 2, "ac_units": 1, "rolled_shutters": 1, "boarded": 1, "pipes": 1,
                  "cables": 1, "ad_panels": 1, "roof_tanks": 1, "antennas": 1, "vents": 1}
FITTING_COLORS = {"metal": "#3a3d40", "unit": "#8f918c", "shutter": "#6a6f73", "board": "#64503a",
                  "panel": "#7b2c3c", "pipe": "#4c4a46", "tank": "#5b4a3a"}
#: The id of a style made in a world (set_building_style, the style editor).
STYLE_ID = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
logger = get_logger("hull_styles")


def _fittings(raw: Any) -> Dict[str, Any]:
    """The clamped ``fittings`` block; {} = the style has none (every style
    without the key builds exactly what it built before)."""
    raw = _doc(raw)
    if not raw:
        return {}
    colors = _doc(raw.get("colors"))
    result = {key: _number(raw.get(key), 0, high, 0) for key, high in FITTING_LIMITS.items()}
    result["fire_escapes"] = int(result["fire_escapes"])
    result["colors"] = {key: tone(colors.get(key), default) for key, default in FITTING_COLORS.items()}
    return result


def _doc(raw: Any) -> dict:
    return raw if isinstance(raw, dict) else {}


def _number(value: Any, low: float, high: float, default: float) -> float:
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError):
        return default
    return max(low, min(high, value)) if math.isfinite(value) else default


def _range(value: Any, low: float, high: float, default: list, integer: bool = False) -> list:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return list(default)
    values = [_number(v, low, high, d) for v, d in zip(value, default)]
    return sorted(int(v) if integer else v for v in values)


def _choice(value: Any, choices: tuple, default: str) -> str:
    return value if isinstance(value, str) and value in choices else default


def _subset(value: Any, choices: tuple, default: list) -> list:
    if not isinstance(value, list):
        return list(default)
    return list(dict.fromkeys(v for v in value if isinstance(v, str) and v in choices)) or list(default)


def validate_style(raw: Any, style_id: str) -> Dict[str, Any]:
    """Clamp the known schema; material IDs are sanitized without library lookup."""
    raw = _doc(raw)
    materials, palette = _doc(raw.get("materials")), _doc(raw.get("palette"))
    blind = _doc(raw.get("blind_windows"))
    roof, towers = _doc(raw.get("roof")), _doc(raw.get("towers"))
    result = {
        "name": raw.get("name", style_id)[:200] if isinstance(raw.get("name", style_id), str) else style_id[:200],
        "description": raw.get("description", "")[:600] if isinstance(raw.get("description", ""), str) else "",
        "materials": {key: safe_kind(materials.get(key)) if isinstance(materials.get(key), str) else ""
                      for key in MATERIAL_KEYS},
        "palette": {"glass": tone(palette.get("glass"), "#3a4a55"),
                    "interior": tone(palette.get("interior"), "#4a443e"),
                    "frame": tone(palette.get("frame"), "#ece8df"),
                    "shop": tone(palette.get("shop"), "#2f6f6a"),
                    "awning": tone(palette.get("awning"), "#d9cfb8")},
        "corners": _choice(raw.get("corners"), ("none", "quoins", "posts", "log_ends"), "none"),
        "frames": _choice(raw.get("frames"), ("none", "timber", "stone", "metal"), "timber"),
        "timber_frame": _choice(raw.get("timber_frame"), ("none", "upper", "all"), "none"),
        "roof": {
            "forms": _subset(roof.get("forms"), ROOF_FORMS, ["gable"]),
            "pitch_deg": _range(roof.get("pitch_deg"), 5, 60, [30, 40]),
            "overhang_m": _range(roof.get("overhang_m"), 0, 1, [0.3, 0.5]),
            "max_rise_ratio": _number(roof.get("max_rise_ratio"), .3, 3, 1.0),
            "max_rise_m": _number(roof.get("max_rise_m"), 1.5, 12, 6.0),
            "min_pitch_deg": _number(roof.get("min_pitch_deg"), 5, 60, 20),
            "parapet": roof.get("parapet") if isinstance(roof.get("parapet"), bool) else False,
        },
        "towers": {
            "chance": _number(towers.get("chance"), 0, 1, 0),
            "radius_m": _range(towers.get("radius_m"), 0.8, 4, [1.4, 2.2]),
            "rise_m": _range(towers.get("rise_m"), 0, 10, [2.5, 5]),
            "roof": _subset(towers.get("roof"), ("cone", "crenel"), ["cone"]),
        },
        "blind_windows": {
            "bay_m": _range(blind.get("bay_m"), 1.5, 6, [2.4, 3.0]),
            "width_m": _range(blind.get("width_m"), 0.4, 4, [0.9, 1.2]),
            "height_m": _range(blind.get("height_m"), 0.6, 3, [1.3, 1.5]),
            "sill_m": _number(blind.get("sill_m"), 0, 1.5, 0.9),
        },
        "rooftop_units": _range(raw.get("rooftop_units"), 0, 4, [0, 0], integer=True),
        "chimneys": _range(raw.get("chimneys"), 0, 4, [0, 1], integer=True),
    }
    from app.core.door_styles import load_door_styles
    door_styles = load_door_styles()
    from app.core.window_styles import load_window_styles
    window_styles = load_window_styles()
    window_style = raw.get("window_style", "plain")
    result["window_style"] = window_style if isinstance(window_style, str) and window_style in window_styles else "plain"
    for key, default in (("door_style", "panel"), ("interior_door_style", "interior"),
                         ("shop_door_style", "glazed")):
        value = raw.get(key)
        result[key] = value if isinstance(value, str) and value in door_styles else default
    from app.core.window_glow import sanitize as _glow
    glow = _glow(raw.get("window_glow"))
    if glow:
        result["window_glow"] = glow
    fittings = _fittings(raw.get("fittings"))
    if fittings:
        result["fittings"] = fittings
    if raw.get("pbr") is True:
        result["pbr"] = True
    for key in ("cornice", "log_walls", "crenellations", "porch",
                "storey_bands", "roof_housing", "entrance_canopy", "parapet_cap"):
        result[key] = raw.get(key) if isinstance(raw.get(key), bool) else False
    for key, low, high, default in (
        ("chimney_width_m", 0.3, 1.5, 0.6),
        ("wall_thickness_m", 0.2, 1.2, 0.4), ("plinth_height_m", 0, 1.5, 0.4),
        ("shutters", 0, 1, 0), ("jetty_m", 0, 0.3, 0), ("dormers", 0, 1, 0),
        ("tint_jitter", 0, 0.2, 0.06), ("weathering", 0, 1, 0.5),
    ):
        result[key] = _number(raw.get(key), low, high, default)
    return result


def _world_rows() -> Dict[str, dict]:
    """Missing schema means an empty layer; other database errors propagate."""
    from app.core.db import get_connection
    try:
        rows = get_connection().execute(f"SELECT id, doc FROM {WORLD_TABLE}").fetchall()
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error):
            raise
        return {}
    result = {}
    for key, doc in rows:
        try:
            parsed = json.loads(doc)
        except ValueError:
            logger.warning("World building style %s unreadable", key)
            continue
        if isinstance(parsed, dict):
            result[str(key)] = parsed
    return result


def load_styles() -> Dict[str, Dict[str, Any]]:
    """Read fresh shared seeds, then replace each world entry in full."""
    styles = {}
    for path in sorted(SHARED_DIR.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError) as error:
            logger.warning("Shared building style %s unreadable: %s", path.stem, error)
            continue
        styles[path.stem] = {**validate_style(raw, path.stem), "origin": "shared"}
    for key, raw in _world_rows().items():
        styles[key] = {**validate_style(raw, key), "origin": "world"}
    return styles


def get_style(style_id: str) -> Optional[Dict[str, Any]]:
    return load_styles().get(style_id)


def world_style(style_id: str) -> Optional[Dict[str, Any]]:
    """The world's own document of a style, None = it has none."""
    raw = _world_rows().get(style_id)
    return None if raw is None else validate_style(raw, style_id)


def _style_changed() -> None:
    """Signs on facades hang on the style's wall thickness (facade_signs)."""
    from app.models.world_props import _bump_world_props_generation
    _bump_world_props_generation()


def set_world_style(style_id: str, doc: Any) -> Dict[str, Any]:
    from app.core.db import transaction
    from app.core.timeutils import utc_now_iso
    validated = validate_style(doc, style_id)
    with transaction() as conn:
        conn.execute(
            f"INSERT INTO {WORLD_TABLE} (id, doc, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET doc=excluded.doc, updated_at=excluded.updated_at",
            (style_id, json.dumps(validated, ensure_ascii=False), utc_now_iso()),
        )
    _style_changed()
    return validated


def delete_world_style(style_id: str) -> bool:
    from app.core.db import transaction
    with transaction() as conn:
        cursor = conn.execute(f"DELETE FROM {WORLD_TABLE} WHERE id=?", (style_id,))
    _style_changed()
    return cursor.rowcount > 0


def validate_description(raw: Any, styles: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Keep only supported description overrides and a bounded deterministic seed."""
    raw = _doc(raw)
    style = raw.get("style")
    if not isinstance(style, str) or style not in styles:
        style = "steinhaus"
    try:
        seed = max(0, min(2**31 - 1, int(raw.get("seed", 0))))
    except (ValueError, TypeError, OverflowError):
        seed = 0
    source = _doc(raw.get("overrides"))
    overrides = {}
    try:
        total = max(0, min(40, int(source.get("storeys_total", 0))))
    except (ValueError, TypeError, OverflowError):
        total = 0
    if total > 0:
        overrides["storeys_total"] = total
    balcony = _doc(source.get("balconies"))
    if balcony and balcony.get("edge", "front") == "front":
        levels = balcony.get("storeys")
        levels = levels if isinstance(levels, list) else []
        overrides["balconies"] = {
            "edge": "front",
            "storeys": sorted({lv for lv in levels if type(lv) is int
                               and 1 <= lv < min(total or 2, 12)}),
            "layout": _choice(balcony.get("layout"), ("per_window", "continuous"), "per_window"),
            "depth_m": _number(balcony.get("depth_m"), .5, 1.6, .9),
            "railing": _choice(balcony.get("railing"), ("iron", "solid", "glass"), "iron"),
        }
    if isinstance(source.get("roof_form"), str) and source["roof_form"] in ROOF_FORMS:
        overrides["roof_form"] = source["roof_form"]
    if "max_rise_m" in source:
        overrides["max_rise_m"] = _number(source["max_rise_m"], 1.5, 12, 6.0)
    if "pitch_deg" in source:
        overrides["pitch_deg"] = _number(source["pitch_deg"], 5, 60, 30)
    overrides["ornament_density"] = _number(source.get("ornament_density"), 0, 1, 0.5)
    if isinstance(source.get("party_edges"), list):
        overrides["party_edges"] = sorted({i for i in source["party_edges"]
                                           if type(i) is int and i >= 0})
    if source.get("ridge") in ("width", "depth"):
        overrides["ridge"] = source["ridge"]
    if "frames" in source:
        overrides["frames"] = _choice(source["frames"], ("none", "timber", "stone", "metal"), "timber")
    if "shutters" in source:
        overrides["shutters"] = _number(source["shutters"], 0, 1, 0)
    for key in ("blind_windows", "shopfront", "blind_recess", "filler_windows"):
        if source.get(key) is True:
            overrides[key] = True
    if styles.get(style, {}).get("fittings"):
        # A high-rise style lives from its windows: every free wall gets some.
        overrides.update(blind_windows=True, blind_recess=True, filler_windows=True)
    for key in ("tint", "roof_tint", "frame_color", "shop_color", "awning_color", "door_color"):
        tint = tone(source.get(key), "")
        if tint:
            overrides[key] = tint
    materials = {key: safe_kind(value) for key, value in _doc(source.get("materials")).items()
                 if key in ("roof", "trim", "plinth") and isinstance(value, str) and safe_kind(value)}
    if materials:
        overrides["materials"] = materials
    return {"style": style, "seed": seed, "overrides": overrides}
