"""The FAR BACKDROP — mountain ridges and city skylines at the horizon, as a world setting.

PURE OPTICS. A backdrop is a silhouette the 3D client draws around the camera;
it blocks nothing, carries no collision and never touches routing. What keeps
a walker out of the distance is painted impassable terrain, not this.

Two world settings author it: the switch ``game.backdrop_enabled`` and the list
``game.backdrop_sections``, one entry per part of the horizon::

    {"arcs": ["N", "NE", …],            # directions; missing/[] = all around
     "style": "mountains" | "skyline",
     "height_m": 20…300, "seed": 0…2³²−1,
     "tower_min_m": 10…290, "density": 0.05…1, "palette": ["#rrggbb", …],
     "air_traffic": 0…6, "air_traffic_density": 0.05…1}

Every key is optional (``DEFAULTS``). A direction belongs to at most one section,
so "all around" is only possible for the only one; free directions stay empty.
The skyline's keys may stand in a mountain section too — they wait there for a
change of style.

This module is the only reader. ``validate_settings`` is STRICT (the Setup save
and the World Dev tool refuse what it rejects — nothing is clamped);
``get_sections`` is FORGIVING for the poll: an unusable section falls away with
ONE warning and the rest stays. Both read ``read_sections``, one set of rules.

THE ARCS ARE RESOLVED HERE, not in the renderer (§ A17). The payload carries
finished degree ranges, so both a renderer and a future second one only sweep
what they are given. The degrees are this contract's own figure compass
(§ A1.8): **0 = South, 90 = East, 180 = North, 270 = West**, i.e. a direction
of ``(x, z) = (sin a, cos a)`` on the ground plane where x grows east and z
grows south. Each segment covers 45° centred on its direction, adjacent
segments of a section merge into ONE arc, and an arc may run past 360 rather
than wrap: ``[start, end]`` always has ``0 <= start < 360`` and ``start < end <=
start + 360``, so the renderer sweeps increasing degrees and never needs a wrap
case.

THE SEAM. The client tapers every arc end to height 0 over 12°. Where two
sections touch, both arcs therefore run on by ``SEAM_DEG`` = 6° over the shared
border: there each of them stands at half its height, and the horizon has no
hole. An end towards an empty direction stays where it is.
"""

import math
from typing import Any, Collection, Dict, List, Optional, Tuple

from app.core.log import get_logger

logger = get_logger("backdrop")

#: Config paths of the switch and of the section list.
ENABLED_PATH = "game.backdrop_enabled"
SECTIONS_PATH = "game.backdrop_sections"

#: Compass direction -> centre degree in the figure compass (0 = South,
#: 90 = East, 180 = North, 270 = West). The ring is walked in this order, so
#: index i of a selected slot covers ``[45i - 22.5, 45i + 22.5]``.
SEGMENTS: Tuple[str, ...] = ("S", "SE", "E", "NE", "N", "NW", "W", "SW")
_SEGMENT_DEG = 360.0 / len(SEGMENTS)           # 45°
_HALF_SEGMENT_DEG = _SEGMENT_DEG / 2.0         # 22.5°
#: How far two touching sections run over their border, each: half the client's taper.
SEAM_DEG = 6.0

#: One direction each is the least a section can hold.
MAX_SECTIONS = len(SEGMENTS)

#: Each style with the dials it draws from, in the order an editor shows them. The other style's
#: keys may wait in a section, they change nothing.
STYLE_DIALS: Dict[str, Tuple[str, ...]] = {
    "mountains": ("height_m", "seed"),
    "skyline": ("height_m", "tower_min_m", "density", "seed", "palette", "air_traffic", "air_traffic_density"),
}
STYLES: Tuple[str, ...] = tuple(STYLE_DIALS)

#: Limits (inclusive) — the Setup save, the World Dev tool and the manual quote them.
HEIGHT_M = (20.0, 300.0)
SEED = (0, 2 ** 32 - 1)
TOWER_MIN_M = (10.0, 290.0)
#: Skyline: the lowest tower stays this far below the height.
TOWER_GAP_M = 10.0
SHARE = (0.05, 1.0)
AIR_TRAFFIC = (0, 6)
MAX_PALETTE = 6
_HEX_DIGITS = set("0123456789abcdef")

#: What a section draws with where it names no value.
DEFAULTS: Dict[str, Any] = {
    "arcs": [],
    "style": STYLES[0],
    "height_m": 120.0,
    "seed": 1,
    "tower_min_m": 30.0,
    "density": 0.6,
    "palette": ["#ff2bd6", "#00e5ff", "#ffb000", "#7cff4f"],
    "air_traffic": 0,
    "air_traffic_density": 0.4,
}

_warned: Dict[str, bool] = {}


def catalog() -> Dict[str, Any]:
    """What an editor needs to know (Game-Admin → Setup → Atmosphere → Backdrop)."""
    return {
        "segments": list(SEGMENTS),
        "styles": {style: list(dials) for style, dials in STYLE_DIALS.items()},
        "defaults": DEFAULTS,
        "limits": {"height_m": list(HEIGHT_M), "seed": list(SEED), "tower_min_m": list(TOWER_MIN_M),
                   "density": list(SHARE), "air_traffic": list(AIR_TRAFFIC), "air_traffic_density": list(SHARE)},
        "tower_gap_m": TOWER_GAP_M,
        "palette_max": MAX_PALETTE,
    }


def _warn_once(key: str, msg: str, *args: Any) -> None:
    """One warning per problem: the payload runs on a 3-second poll."""
    if not _warned.get(key):
        _warned[key] = True
        logger.warning(msg, *args)


# ── one section ───────────────────────────────────────────────────────────

def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_whole(v: Any, limits: Tuple[int, int]) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and limits[0] <= v <= limits[1]


def _check_number(section: Dict[str, Any], key: str, limits: Tuple[float, float], unit: str = "") -> None:
    if key in section and not (_is_num(section[key]) and limits[0] <= section[key] <= limits[1]):
        raise ValueError(f"'{key}' must be a number {limits[0]:g}…{limits[1]:g}{unit}")


def _check_whole(section: Dict[str, Any], key: str, limits: Tuple[int, int], what: str = "") -> None:
    if key in section and not _is_whole(section[key], limits):
        raise ValueError(f"'{key}' must be a whole number {limits[0]}…{limits[1]}{what}")


def is_palette(v: Any) -> bool:
    """1–6 colours "#rrggbb", either case."""
    return (isinstance(v, list) and 1 <= len(v) <= MAX_PALETTE
            and all(isinstance(c, str) and len(c) == 7 and c[0] == "#"
                    and set(c[1:].lower()) <= _HEX_DIGITS for c in v))


def _is_arcs(v: Any) -> bool:
    return (isinstance(v, list) and all(isinstance(w, str) and w in SEGMENTS for w in v)
            and len(set(v)) == len(v))


def _check_section(section: Any) -> None:
    """Raise ValueError naming the key; the directions of the OTHER sections are
    ``read_sections``' part."""
    if not isinstance(section, dict):
        raise ValueError("must be an object")
    unknown = sorted(str(k) for k in section if k not in DEFAULTS)
    if unknown:
        raise ValueError(f"unknown key(s) {', '.join(unknown)} — allowed: {', '.join(DEFAULTS)}")
    if not _is_arcs(section.get("arcs", [])):
        raise ValueError("'arcs' must be a list of distinct compass words "
                         + ", ".join(SEGMENTS) + " ([] = all around)")
    if section.get("style", STYLES[0]) not in STYLES:
        raise ValueError("'style' must be " + " or ".join(STYLES))
    _check_number(section, "height_m", HEIGHT_M, " (metres)")
    _check_whole(section, "seed", SEED)
    _check_number(section, "tower_min_m", TOWER_MIN_M, " (metres)")
    _check_number(section, "density", SHARE)
    if "palette" in section and not is_palette(section["palette"]):
        raise ValueError(f"'palette' must be a list of 1–{MAX_PALETTE} colours \"#rrggbb\"")
    _check_whole(section, "air_traffic", AIR_TRAFFIC, " (lanes of flying cars)")
    _check_number(section, "air_traffic_density", SHARE)
    r = {**DEFAULTS, **section}
    if r["style"] == "skyline" and r["tower_min_m"] > r["height_m"] - TOWER_GAP_M:
        raise ValueError(f"'tower_min_m' ({r['tower_min_m']:g}) must stay at least {TOWER_GAP_M:g} m below "
                         f"'height_m' ({r['height_m']:g})")


def section_name(section: Any, number: int) -> str:
    """"section 2 (S, SE)" — how messages and World Dev call a section (1-based)."""
    arcs = section.get("arcs", []) if isinstance(section, dict) else None
    if not _is_arcs(arcs):
        return f"section {number}"
    return f"section {number} ({', '.join(arcs) or 'all around'})"


# ── the list ──────────────────────────────────────────────────────────────

def read_sections(raw: Any) -> Tuple[List[Tuple[int, Dict[str, Any]]], List[Tuple[int, str]]]:
    """PURE: the stored list as ``(usable, problems)``, each with the 1-based number in the list
    (0 = the list itself). A problem's section is not among the usable ones; its text names it."""
    if raw is None:
        return [], []
    if not isinstance(raw, list):
        return [], [(0, "the backdrop sections must be a list")]
    problems: List[Tuple[int, str]] = []
    valid: List[Tuple[int, Dict[str, Any]]] = []
    for number, section in enumerate(raw, 1):
        try:
            _check_section(section)
        except ValueError as e:
            problems.append((number, f"{section_name(section, number)}: {e}"))
        else:
            valid.append((number, section))
    if len(valid) < 2:
        return valid, problems
    usable: List[Tuple[int, Dict[str, Any]]] = []
    holder: Dict[str, str] = {}
    for number, section in valid:
        arcs, name = section.get("arcs", []), section_name(section, number)
        taken = [w for w in arcs if w in holder]
        if not arcs:
            problems.append((number, f"{name}: a section without directions stands all around and must be the "
                                     "only one — give it its 'arcs'"))
        elif taken:
            problems.append((number, f"{name}: direction {taken[0]} already belongs to {holder[taken[0]]}"))
        else:
            holder.update({w: name for w in arcs})
            usable.append((number, section))
    return usable, problems


def is_enabled(raw: Any) -> bool:
    """The switch as stored: anything but a real boolean or a number reads as off —
    a typo must not conjure a mountain range."""
    return bool(raw) if isinstance(raw, (bool, int, float)) else False


def validate_settings(game: Optional[Dict[str, Any]]) -> None:
    """STRICT: raise ValueError for the backdrop part of a ``game`` section, naming the section
    of the backdrop. Both write paths of ``config_admin`` call this.

    Switched on without a section is refused, not read as "nothing to draw": in an old world file
    exactly this meant mountains all around, and the start would migrate it to that
    (``backdrop_migration``)."""
    game = game or {}
    raw = game.get("backdrop_sections")
    _usable, problems = read_sections(raw)
    if problems:
        raise ValueError(problems[0][1])
    if is_enabled(game.get("backdrop_enabled")) and not raw:
        raise ValueError("the backdrop is switched on but has no section — add one or switch it off")


def get_enabled() -> bool:
    """Is the backdrop drawn at all (``game.backdrop_enabled``, default off)?"""
    from app.core import config
    raw = config.get(ENABLED_PATH, False)
    if raw is not None and not isinstance(raw, (bool, int, float)):
        _warn_once(ENABLED_PATH, "Unusable %s (%r) — the backdrop stays off", ENABLED_PATH, raw)
    return is_enabled(raw)


def get_sections() -> List[Tuple[int, Dict[str, Any]]]:
    """The usable stored sections with their number in the list, one warning per unusable one."""
    from app.core import config
    usable, problems = read_sections(config.get(SECTIONS_PATH))
    for _number, text in problems:
        _warn_once(text, "Unusable backdrop section — ignored: %s", text)
    return usable


def resolve(section: Dict[str, Any]) -> Dict[str, Any]:
    """A valid section with every value filled in and typed as the payload carries it."""
    r = {**DEFAULTS, **section}
    for key in ("height_m", "tower_min_m", "density", "air_traffic_density"):
        r[key] = float(r[key])
    r["palette"] = [c.lower() for c in r["palette"]]
    r["arcs"] = list(r["arcs"])
    return r


# ── the payload ───────────────────────────────────────────────────────────

def resolve_arcs(words: Collection[str], neighbours: Collection[str] = ()) -> List[List[float]]:
    """PURE: compass words -> finished degree ranges (the renderer stays dumb).

    No word (or all of them) is the full ring, the single arc ``[0, 360]``.
    Segment ``i`` of ``SEGMENTS`` covers ``[45i - 22.5, 45i + 22.5]``, adjacent
    selected segments merge into one arc, and a run that crosses 0 is reported
    as ``start`` in [0, 360) with ``end`` past 360 instead of wrapping.
    ``neighbours`` are the directions of the other sections: an end that touches
    one runs on by ``SEAM_DEG``.
    """
    selected = [w in words for w in SEGMENTS]
    if not any(selected) or all(selected):
        return [[0.0, 360.0]]
    n = len(SEGMENTS)
    arcs: List[List[float]] = []
    for i in range(n):
        # A run STARTS where a selected segment follows an unselected one.
        if not selected[i] or selected[i - 1]:
            continue
        length = 1
        while selected[(i + length) % n]:
            length += 1
        start = i * _SEGMENT_DEG - _HALF_SEGMENT_DEG
        span = length * _SEGMENT_DEG
        if SEGMENTS[i - 1] in neighbours:
            start -= SEAM_DEG
            span += SEAM_DEG
        if SEGMENTS[(i + length) % n] in neighbours:
            span += SEAM_DEG
        start %= 360.0
        arcs.append([round(start, 6), round(start + span, 6)])
    arcs.sort(key=lambda arc: arc[0])
    return arcs


def _block(section: Dict[str, Any], neighbours: Collection[str]) -> Dict[str, Any]:
    """The payload block of one section (§ A17); a mountain block carries no ``style``."""
    r = resolve(section)
    block: Dict[str, Any] = {
        "height_m": r["height_m"],
        "seed": r["seed"],
        "arcs": resolve_arcs(r["arcs"], neighbours),
    }
    if r["style"] == "skyline":
        # § A17c: the tower range, the built-up share and the sign colours.
        block.update({
            "style": "skyline",
            "tower_min_m": r["tower_min_m"],
            "density": r["density"],
            "palette": r["palette"],
        })
        if r["air_traffic"]:
            block["air_traffic"] = {"lanes": r["air_traffic"], "density": r["air_traffic_density"]}
    return block


def get_payload() -> Dict[str, Any]:
    """The backdrop's keys of the worldmap payload (§ A17).

    ``{}`` when it is off or has no section — absent is also what an older server
    sends, so "absent" and "off" are one state for a client. One section:
    ``backdrop``, its block. Several: ``backdrops``, the blocks in the order of
    their first direction in ``SEGMENTS``, and NO ``backdrop`` — a client that
    knows only that key draws none instead of a part.
    """
    if not get_enabled():
        return {}
    sections = [section for _number, section in get_sections()]
    if len(sections) < 2:
        return {"backdrop": _block(s, ()) for s in sections}
    sections.sort(key=lambda s: min(SEGMENTS.index(w) for w in s["arcs"]))
    return {"backdrops": [
        _block(s, {w for other in sections if other is not s for w in other["arcs"]})
        for s in sections]}
