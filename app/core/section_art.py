"""Section view drawings a package ships as data (capability ``section_view.art``).

The native client's section view (client feature ``section_view``) draws a
schematic lengthwise section through a channel and the part in it. The core
draws a neutral tube and capsule; a package may contribute DRAWINGS: layers of
polygons, lines and ellipses in normalised coordinates that the client stretches
onto the real measures of the running scene. The core names no package and no
channel: a package contributes with
``hooks.register_provider("section_view.art", fn, owner=..., multiple=True)``,
called as ``fn()`` and answering ``{"channels": [entry, ...], "parts": [entry, ...]}``.

``payload()`` collects every contributor in registration order, keeps only what
the schema allows (docs/schnittstellen-3d.md § A1.10) and drops the rest with
one warning per contributor; a contributor that raises counts as nothing.
``etag()`` is the payload's content hash. Packages load at server start, so the
answer only changes with a restart.
"""
import hashlib
import json
import math
from typing import Any, Dict, List, Optional

from app.core.log import get_logger

logger = get_logger("section_art")

CAPABILITY = "section_view.art"
VERSION = 1

MAX_ENTRIES = 32
MAX_LAYERS = 64
MAX_POINTS = 512
SHAPES = ("polygon", "polyline", "ellipse")
CHANNEL_ALONG = ("fraction", "open", "end")
PART_ALONG = ("fraction", "tip", "root")
UPS = ("body_up", "body_front", "head_up")
WHEN = ("always", "engaged", "apart")
# What a channel entry may ask the client to draw behind its layers (channels only): "receiver" = a still, side-on
# picture of the receiving figure taken once in the section plane and anchored at the opening.
BACKDROPS = ("receiver",)


def _color(value: Any) -> Optional[str]:
    if not isinstance(value, str) or len(value) not in (7, 9) or value[0] != "#":
        return None
    try:
        int(value[1:], 16)
    except ValueError:
        return None
    return value.lower()


def _num(value: Any, lo: float, hi: float) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if not math.isfinite(v) or v < lo or v > hi:
        return None
    return v


def _points(value: Any, along: tuple) -> Optional[List[list]]:
    if not isinstance(value, list) or len(value) > MAX_POINTS:
        return None
    out = []
    for p in value:
        if not isinstance(p, list) or len(p) not in (2, 3):
            return None
        x, v = _num(p[0], -100, 100), _num(p[1], -100, 100)
        if x is None or v is None:
            return None
        if len(p) == 3:
            if p[2] not in along:
                return None
            out.append([x, v, p[2]])
        else:
            out.append([x, v])
    return out


def _gradient(value: Any) -> Optional[dict]:
    if not isinstance(value, dict) or not isinstance(value.get("stops"), list):
        return None
    stops = []
    for s in value["stops"][:16]:
        if isinstance(s, list) and len(s) == 2 and _num(s[0], -100, 100) is not None and _color(s[1]):
            stops.append([float(s[0]), _color(s[1])])
    if not stops:
        return None
    out = {"axis": "x" if value.get("axis") == "x" else "v", "stops": stops}
    if value.get("signed") is True and out["axis"] == "v":
        out["signed"] = True
    return out


def _layer(raw: Any, along: tuple, channel: bool) -> Optional[dict]:
    if not isinstance(raw, dict) or raw.get("shape") not in SHAPES:
        return None
    layer: Dict[str, Any] = {"shape": raw["shape"]}
    if "along" in raw:
        if raw["along"] not in along:
            return None
        layer["along"] = raw["along"]
    if raw["shape"] == "ellipse":
        c, r = raw.get("center"), raw.get("radii")
        if not (isinstance(c, list) and len(c) == 2 and isinstance(r, list) and len(r) == 2):
            return None
        cx, cv = _num(c[0], -100, 100), _num(c[1], -100, 100)
        rx, rv = _num(r[0], 1e-6, 100), _num(r[1], 1e-6, 100)
        if None in (cx, cv, rx, rv):
            return None
        layer["center"], layer["radii"] = [cx, cv], [rx, rv]
    else:
        pts = _points(raw.get("points"), along)
        if pts is None or len(pts) < (3 if raw["shape"] == "polygon" else 2):
            return None
        layer["points"] = pts
    for key in ("fill", "stroke", "stretch_fill", "stretch_stroke"):
        c = _color(raw.get(key))
        if c:
            layer[key] = c
    g = _gradient(raw.get("gradient"))
    if g:
        layer["gradient"] = g
    if raw["shape"] == "polyline" and "stroke" not in layer:
        return None
    if raw["shape"] != "polyline" and not ({"fill", "stroke", "gradient"} & layer.keys()):
        return None
    w = _num(raw.get("width"), 0.1, 12)
    if w is not None:
        layer["width"] = w
    if raw.get("mirror") is True:
        layer["mirror"] = True
    if raw.get("sharp") is True:
        layer["sharp"] = True
    if channel and raw.get("flatten") is True:
        layer["flatten"] = True
    if channel and raw.get("z") == "over":
        layer["z"] = "over"
    if raw.get("when") in WHEN and raw.get("when") != "always":
        layer["when"] = raw["when"]
    rep = raw.get("repeat")
    if isinstance(rep, dict):
        count, step = _num(rep.get("count"), 1, 64), _num(rep.get("step"), -100, 100)
        if count is not None and step is not None:
            layer["repeat"] = {"count": int(round(count)), "step": step}
    return layer


def _entry(raw: Any, channel: bool) -> Optional[dict]:
    keys_field = "ids" if channel else "ops"
    along = CHANNEL_ALONG if channel else PART_ALONG
    if not isinstance(raw, dict) or not isinstance(raw.get(keys_field), list):
        return None
    keys = [k for k in raw[keys_field] if isinstance(k, str) and k]
    if not keys:
        return None
    entry: Dict[str, Any] = {keys_field: keys}
    if raw.get("along") in along:
        entry["along"] = raw["along"]
    if raw.get("up") in UPS:
        entry["up"] = raw["up"]
    for key, lo, hi in (("rest_lumen", 1e-3, 10), ("stretch_full", 1.0001, 20), ("width", 0.1, 12)):
        v = _num(raw.get(key), lo, hi)
        if v is not None:
            entry[key] = v
    if channel and raw.get("backdrop") in BACKDROPS:
        entry["backdrop"] = raw["backdrop"]
    if not channel and raw.get("capture") is True:
        entry["capture"] = True
    curve_key = "axis_curve" if channel else "profile"
    if curve_key in raw:
        pts = _points(raw.get(curve_key), along)
        if pts is not None and len(pts) >= 2:
            entry[curve_key] = pts
    if not channel:
        for key in ("fill", "stroke"):
            c = _color(raw.get(key))
            if c:
                entry[key] = c
        g = _gradient(raw.get("gradient"))
        if g:
            entry["gradient"] = g
    layers = []
    for layer in raw.get("layers") or []:
        if len(layers) >= MAX_LAYERS:
            break
        clean = _layer(layer, along, channel)
        if clean is not None:
            layers.append(clean)
    entry["layers"] = layers
    return entry


def payload() -> dict:
    """Every contributor's entries, cleaned to the schema, in registration order."""
    from app.core.hooks import get_providers
    channels: List[dict] = []
    parts: List[dict] = []
    for fn in get_providers(CAPABILITY) or []:
        name = getattr(fn, "__qualname__", repr(fn))
        try:
            answer = fn() or {}
        except Exception as e:  # noqa: BLE001 - one broken package never takes another's drawings
            logger.warning("section art provider %s failed: %s", name, e)
            continue
        if not isinstance(answer, dict):
            logger.warning("section art provider %s answered %s, not an object - ignored", name, type(answer).__name__)
            continue
        dropped = 0
        for field, target, channel in (("channels", channels, True), ("parts", parts, False)):
            for raw in answer.get(field) or []:
                clean = _entry(raw, channel)
                if clean is None or len(target) >= MAX_ENTRIES:
                    dropped += 1
                    continue
                raw_layers = raw.get("layers") if isinstance(raw, dict) else None
                dropped += max(0, len(raw_layers or []) - len(clean["layers"]))
                target.append(clean)
        if dropped:
            logger.warning("section art provider %s: %d entries or layers outside the schema dropped", name, dropped)
    return {"version": VERSION, "channels": channels, "parts": parts}


def etag(body: dict) -> str:
    """The payload's content hash (canonical JSON)."""
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]
