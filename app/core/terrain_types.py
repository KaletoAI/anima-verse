"""Terrain-type catalog (Seamless World, E1).

Data-driven ground vocabulary for the painted terrain areas: what a kind
looks like on the schematic 2D map (color), whether it can be walked on,
how fast, and — since finding 3 of the E8 acceptance — HOW one moves over
it (``meta.movement``, one of the fixed movement types) and how
DEEP one stands in it while moving or waiting (``meta.move_sink_m`` /
``meta.idle_sink_m`` — two depths, because a swimmer lies flat and a treader
hangs upright, and the same drop cannot serve both). Since 2026-08-14 also how
far what grows on it WAVES in the wind (``meta.sway_m``, § A9) and, since
2026-08-15, how much grows there WITHOUT anybody authoring it
(``meta.undergrowth``, § A9). NO terrain property is ever hardcoded anywhere
else — every consumer (passability, pace, payload, editor palette) reads this
catalog.

HOW BUMPY THE GROUND IS, IT DOES NOT SAY (decision 2026-08-23). The
micro-relief (``relief_amplitude_m`` / ``relief_wave_m``, § A16.2) was a
catalog field from 2026-08-13 until then, which made every meadow in a world
exactly as bumpy as every other one. It belongs to the painted AREA now
(``models.terrain._sanitize_relief``), and it left here WITHOUT a default and
without a fallback reader: a kind that still carries the keys in a hand-edited
row loses them on the next save, and nothing reads them meanwhile.

Two layers, override-replace per kind (the activity-library rule): the
shared seed ``shared/terrain/types.json`` ships the defaults, a world row
in ``terrain_types`` replaces the whole entry of the same kind. Deleting a
world row brings the shared entry back; shared entries are never deleted.

WHICH GROUND MATERIAL A KIND WEARS IS SAID, NOT GUESSED (2026-08-16):
``surface`` names the kind of the surface-texture library (a string, the
library's own id) that both renderers skin this ground with. It used to be
the NAME: a terrain kind was skinned by the library entry that happened to
be called the same, which meant a type could never wear "deep_forest",
renaming a library entry silently undressed every ground using it, and two
types could not share one material. The match by name is gone without a
fallback — a type without ``surface`` renders the default ground, exactly as
a type without a same-named library entry did before. Nothing is validated
against the library on save: the library is a living thing, and a texture
generated tomorrow must be nameable today (the admin tab marks a value the
library does not hold, the way the LoRA library marks a missing LoRA).
"""

from copy import deepcopy
import json
import math
import re
import threading
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from app.core.db import get_connection, transaction
from app.core.heightfield import (WATER_DEPTH_DEFAULT_M, WATER_DEPTH_MAX_M,
                                  WATER_DEPTH_MIN_M,
                                  WATER_SHORE_RAMP_DEFAULT_M,
                                  WATER_SHORE_RAMP_MAX_M,
                                  WATER_SHORE_RAMP_MIN_M)
from app.core.log import get_logger
from app.core.terrain_layers import EDGE_BLEND_KEY, sanitize_edge_blend
from app.core.timeutils import utc_now_iso

logger = get_logger(__name__)

_KIND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
SPEED_MIN, SPEED_MAX = 0.0, 2.0
DEFAULT_COLOR = "#888888"

#: HOW DEEP A FIGURE STANDS IN THIS GROUND, in metres — the clamp shared by
#: the two depth keys. The clip ground normalisation puts the LOWEST body point
#: of a terrain clip on the surface — for a swimmer that is a bent knee, so the
#: body lies on the water instead of in it. This is the extra drop on top, and
#: it is a property of the GROUND, not of the clip: the same stroke sits deeper
#: in a lake than in a ford. The upper clamp is a body length and a half: past
#: that the figure is under the ground rather than in it, and nothing would be
#: visible to correct it by. Zero means "no sinking" and is written by leaving
#: the key out.
SINK_MIN, SINK_MAX = 0.0, 1.5

#: THE TWO DEPTHS, one per pose (finding 13, 2026-08-13): one number could not
#: serve both. A moving swimmer lies HORIZONTAL, and its lowest point is an
#: angled knee a hand's width under the body; a waiting one treads water
#: UPRIGHT, and its lowest point is a foot a whole body length down. Normalised
#: onto the same surface, the same extra drop puts one of them right and the
#: other in the wrong world — the swimmer submerged or the treader standing on
#: the lake. So the ground says both, and the renderer picks by what the figure
#: is doing (§ A9).
SINK_KEYS = ("move_sink_m", "idle_sink_m")

#: FROM WHICH WATER DEPTH ONE SWIMS, in metres (W4c, 2026-08-23). Swimming
#: used to be a property of the KIND alone — a ground with ``movement: swim``
#: was swum on every one of its pixels, ankle-deep on the shore ramp included,
#: which is what made a figure crawl through a puddle. It is a DEPTH: shallower
#: water is WADED (the figure keeps its own walk/run clip and stands on the
#: bed, no sink at all), from here on it swims with ``move_sink_m`` under the
#: mirror, and the standing case is the same line — the resting pose /
#: ``idle_sink_m`` only apply from this depth, below it the figure keeps its
#: own standing clip on the bed.
#:
#: The default is a metre, which is roughly where an adult's feet stop carrying
#: it; a kind that names nothing gets exactly that. ZERO IS A VALUE and has to
#: survive a save (the ``shore_ramp_m`` rule): it means "swim from the very
#: rim", i.e. the behaviour of every water kind before this round. The upper
#: clamp is ten metres — past that no authored water is deep enough to ever
#: reach the threshold, so the figure would wade across a sea.
#:
#: THE NUMBER IS READ BY THE CLIENT ONLY (the browser scene's ``walk.wadeGate``):
#: passability and pace stay the kind's business, and ``speed_factor`` keeps
#: counting over the whole area — wading is slow too.
SWIM_FROM_KEY = "swim_from_m"
SWIM_FROM_MIN_M, SWIM_FROM_MAX_M = 0.0, 10.0

#: HOW FAR THE SCATTER OF THIS GROUND BENDS IN THE WIND, in metres — the
#: maximum sideways deflection of a blade's TIP (decision 2026-08-14). The
#: number hangs on the KIND, so all scatter of a swaying kind moves, tufts and
#: props alike; the area FILL never moves (only the water class animates
#: there). The lower clamp is the smallest swing that reads as motion at all at
#: eye level; the upper one is a hand's breadth and a half, past which grass
#: does not bend but shears — the deflection is quadratic in the height above
#: the ground, so the tip carries the whole of it while the base stands still.
#: Frequency and wind direction are fixed in the renderer, not authored.
SWAY_MIN, SWAY_MAX = 0.01, 0.5

#: HOW MUCH GROWS ON THIS GROUND ALL BY ITSELF, as a share of the renderer's
#: full undergrowth density (decision 2026-08-15). A wood only reads as a wood
#: when something stands BETWEEN the trunks, and asking an author to paint a
#: second scatter row of tufts on every wood is authoring work for something
#: the KIND already says: forest is undergrown, a path is not. So this is a
#: dial and not a list — 0…1, where 1 is the client's full base density
#: (``UNDERGROWTH_DENSITY_PER_M2``, 0.80 instances per square metre) and every
#: value in between scales it linearly. No key means "bare ground", which is
#: what every kind without it stays; there is no lower limit but 0 because the
#: layer thins out continuously and a very small share is simply a few blades.
#: The renderer owns everything else about it — where the tufts stand (the
#: shared seed-stable sampler), how tall they are and how far they are drawn.
#:
#: THE NUMBER IS A RATE PER SQUARE METRE AND NOTHING ELSE, and since 2026-08-16
#: the renderer really pays it everywhere: the layer is grown per 64 m CELL
#: around the camera anchor rather than per painted shape, so a square
#: kilometre of forest is locally exactly as dense as a small meadow. Under the
#: old per-shape build a ceiling of 20 000 instances had to cap huge areas,
#: which turned this dial into a lie on exactly the grounds that need it most
#: (0.6 over a square kilometre came out at 0.02/m²) — that is why the base
#: density could be raised from 0.15 to 0.40 at the same time. The sight
#: acceptance of 2026-08-16 then took it from 0.40 to 0.80: at 0.40 a full
#: value put a tuft every 1.6 m and the layer read as SEPARATE clumps of grass,
#: while 0.80 puts one every 1.1 m — close enough for the tufts to touch and
#: read as a closed floor. Contract detail for the renderers:
#: ``docs/schnittstellen-3d.md`` § A9.
UNDERGROWTH_MIN, UNDERGROWTH_MAX = 0.0, 1.0

#: WHAT GROWS THERE BY ITSELF, as one word out of a small fixed set (terrain
#: look stage 4a, 2026-12-18). The density dial above says HOW MUCH; this says
#: WHAT the client grows from it — a mix of procedural elements the renderer
#: owns (§ A9): `grass` (the default: tufts in the colour of the ground under
#: them), `meadow` (grass with flowers and some tall grass), `forest` (ferns,
#: leaf litter, mushrooms, sparse shade grass), `scrub` (dry grass and low
#: woody bushes), `rocky` (pebbles and small stones, sparse grass) and
#: `reeds` (tall reeds and sedge for shores). The set is CLOSED on purpose: an
#: element is client code, a word the client does not know would draw nothing
#: new. Same shape rule as the numbers: a word that says nothing — absent, junk,
#: unknown, or the default `grass` itself — leaves NO key behind, so "no key"
#: is the one way to write the default.
UNDERGROWTH_STYLE_KEY = "undergrowth_style"

#: HOW MUCH OF THIS GROUND HOLDS STANDING PUDDLES when the world is wet
#: (Paket 4, contract § A9 ``meta.puddles``): 0…1, the share of the ground a
#: world-space noise mask fills with near-smooth water once the weather's
#: wetness is up (asphalt 0.6, a grating 0, grass 0.1). Same shape rule as the
#: undergrowth dial: no key = no puddles, which is what every kind without it
#: keeps; the client owns the mask, the fill and the ripples.
PUDDLES_KEY = "puddles"
PUDDLES_MIN, PUDDLES_MAX = 0.0, 1.0
UNDERGROWTH_STYLES = ("grass", "meadow", "forest", "scrub", "rocky", "reeds")
UNDERGROWTH_STYLE_DEFAULT = "grass"

#: The catalog meta key that marks a kind as a WATER SURFACE (E1, § G4) — see
#: :func:`is_water_kind`. It lives on the TYPE because "is this water" is a
#: property of the material, and it is the ONE predicate: table, bake and
#: sanitizer all ask it and nobody asks anything else (W1, 2026-08-21).
WATER_META_KEY = "water"

#: THE TWO SHAPE NUMBERS, as DEFAULTS OF THE KIND (W1, 2026-08-21). How deep
#: this water's bed lies under its mirror and how far inside the rim that full
#: depth is reached. They used to live only on the AREA, which meant every
#: painted puddle of a world had to repeat the same two numbers; now the KIND
#: carries what its water is normally like and a single area may still override
#: it (``models.terrain._sanitize_water``, area wins). The MIRROR stays on the
#: area alone — two lakes of one kind stand at two heights, and that is the one
#: number a kind can never answer.
WATER_DEPTH_KEY = "water_depth_m"
SHORE_RAMP_KEY = "shore_ramp_m"

#: OVERLAY TERRAIN KINDS (Harte Grenzen B2, 2026-12-17): an overlay changes ONLY
#: how a point is walked (``passable`` and ``speed_factor``). The ground beneath
#: it keeps its own kind, surface texture cut, water bed and scatter — a painted
#: fence line or slow zone must not repaint the meadow it crosses. An overlay
#: therefore never wears a ``surface`` and never flags ``meta.water``.
OVERLAY_KEY = "overlay"

#: Whether an impassable overlay ALSO blocks inside placed location boundaries
#: (2026-12-17, § A1.5 / § A9). Ordinary impassable terrain only judges the
#: wilderness ("footprint wins"); this flag is the authored opt-in for a barrier
#: that stands inside a yard or square as well. Stored on overlay TYPES as the
#: kind default (``True`` only; ``False`` is absence) and on areas of an overlay
#: kind as a three-valued per-area override.
INSIDE_PLACES_KEY = "applies_inside_places"


def _shared_path() -> Path:
    from app.core.paths import get_shared_dir
    return get_shared_dir() / "terrain" / "types.json"


_generation_lock = threading.Lock()
_generation = 0


def types_generation() -> int:
    """Return the generation of committed authoring writes."""
    with _generation_lock:
        return _generation


def _bump_types_generation() -> None:
    global _generation
    with _generation_lock:
        _generation += 1
    from app.core import sync_topics
    sync_topics.notify("world", to=sync_topics.Everyone())


_catalog_lock = threading.RLock()
_shared_cache = (None, {})
_catalog_cache = (None, {})


def types_json_stat():
    """Seed identity, including replacement and same-size in-place edits."""
    path = _shared_path()
    try:
        st = path.stat()
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    except OSError:
        return None


def _shared_types() -> Dict[str, Dict[str, Any]]:
    global _shared_cache
    key = types_json_stat()
    with _catalog_lock:
        if _shared_cache[0] != key:
            _shared_cache = (key, _read_shared_types())
        return deepcopy(_shared_cache[1])


def _read_shared_types() -> Dict[str, Dict[str, Any]]:
    try:
        raw = json.loads(_shared_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("shared terrain types unreadable — empty catalog base")
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for entry in (raw.get("types") or []):
        try:
            entry = sanitize_type(entry)
        except ValueError:
            continue
        out[entry["kind"]] = entry
    return out


def _finite(value: Any) -> Optional[float]:
    """``value`` as a finite float, or None — NaN/inf are junk, not numbers.

    They must never reach a clamp: every NaN comparison is False, so min/max
    hand them straight through and the un-encodable value poisons every later
    JSON response (Starlette encodes with ``allow_nan=False`` -> 500).
    """
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return num if math.isfinite(num) else None


def _clamped_meta_number(meta: Dict[str, Any], key: str,
                         low: float, high: float) -> None:
    """One optional numeric ``meta`` key, IN PLACE — clamped or gone.

    The shape rule for optional numbers: a value that says nothing
    (absent, junk, zero, negative) leaves NO key behind, so no reader ever has
    to tell "authored as 0" from "not authored". Everything else is CLAMPED
    rather than refused — an authoring slip should move the ground to the
    limit, not lose the whole catalog entry — and rounded to two decimals,
    which is the precision the editor offers.

    A NUMBER THAT ROUNDS TO ZERO SAYS NOTHING EITHER (review 2026-08-13). Where
    the lower clamp is 0 — the sink depths — 0.004 survived the "> 0" test and
    then rounded to a stored 0.0, exactly the "authored as 0" the rule above is
    written to make impossible. The test belongs AFTER the rounding, because
    the rounding is what makes the value what it is.
    """
    num = _finite(meta.get(key))
    if num is None or num <= 0:
        meta.pop(key, None)
        return
    value = round(min(max(num, low), high), 2)
    if value <= 0:
        meta.pop(key, None)
        return
    meta[key] = value


def _trimmed_meta_string(holder: Dict[str, Any], key: str,
                         limit: int = 40) -> None:
    """One optional string key, IN PLACE — trimmed, capped or GONE.

    The shape rule of the animation keys: they name a clip KIND out of the
    open vocabulary of ``shared/models/clips``, so nothing is validated against
    a list; what is enforced is the shape (a trimmed string, ``limit``
    characters like a ``kind``) and that an empty one leaves no key behind —
    "no animation" must not be an empty string every reader has to test for.

    ``holder`` is usually ``meta``, but the rule is about the SHAPE of an
    optional string and not about where it lives: ``surface`` is a key of the
    entry itself and follows it letter for letter, so the two cannot drift.
    """
    if key not in holder:
        return
    value = str(holder.get(key) or "").strip()[:limit]
    if value:
        holder[key] = value
    else:
        holder.pop(key)


def sanitize_undergrowth_style(value: Any) -> Optional[str]:
    """``meta.undergrowth_style`` as it is stored: one of
    :data:`UNDERGROWTH_STYLES` other than the default, else None (no key).

    A non-string, an empty or unknown word and ``"grass"`` itself all answer
    None — the default is written by leaving the key out."""
    if not isinstance(value, str):
        return None
    word = value.strip().lower()
    if word not in UNDERGROWTH_STYLES or word == UNDERGROWTH_STYLE_DEFAULT:
        return None
    return word


def sanitize_type(raw: Any) -> Dict[str, Any]:
    """Whitelist + coerce one catalog entry; raises ValueError on junk."""
    if not isinstance(raw, dict):
        raise ValueError("terrain type must be an object")
    kind = str(raw.get("kind") or "").strip()
    if not _KIND_RE.match(kind):
        raise ValueError(f"invalid terrain kind: {kind!r}")
    name = str(raw.get("name") or "").strip()[:60] or kind
    color = str(raw.get("color") or "").strip()
    if color and not _COLOR_RE.match(color):
        raise ValueError(f"invalid color for {kind}: {color!r}")
    try:
        speed = float(raw.get("speed_factor", 1.0))
    except (TypeError, ValueError):
        speed = 1.0
    # NaN/inf must never reach the clamp: every NaN comparison is False, so
    # min/max hand it straight through and the un-renderable value poisons
    # every later JSON response. Non-finite is junk — fall back to the default.
    if not math.isfinite(speed):
        speed = 1.0
    speed = min(max(speed, SPEED_MIN), SPEED_MAX)
    # `meta` is free-form and stays that way: a type declares how ground
    # LOOKS and how it is walked, nothing about what grows on it. Scatter used
    # to be whitelisted here and moved to the AREA with finding B17 — see
    # `app/models/terrain._sanitize_scatter_list`.
    meta = dict(raw.get("meta")) if isinstance(raw.get("meta"), dict) else {}
    # Terrain names a movement type; poses own the animation clips.
    from app.core.movement import MOVEMENT_TYPES
    meta.pop("move_anim", None)
    meta.pop("idle_anim", None)
    if meta.get("movement") not in MOVEMENT_TYPES:
        meta.pop("movement", None)
    # TWO MORE belong to the same picture (2026-08-13): `move_sink_m` and
    # `idle_sink_m`, how deep a figure stands in this ground while it MOVES
    # over it and while it WAITS on it. The clips are normalised onto the
    # surface, which is right for a walker and too high for a swimmer — the
    # ground says how much of the body belongs below it, once per pose, because
    # a horizontal swimmer and an upright treader do not share a depth
    # (finding 13). There is no third key averaging them: the renderer knows
    # which of the two clips is running.
    for _sink_key in SINK_KEYS:
        if _sink_key in meta:
            _clamped_meta_number(meta, _sink_key, SINK_MIN, SINK_MAX)
    # AND THE DEPTH THOSE TWO START AT (W4c, 2026-08-23): `swim_from_m`. It
    # belongs next to the two sinks because it is the same sentence — how a
    # figure carries itself in this ground — and it is what turns "swimming" from
    # a property of the KIND into one of the water DEPTH under the figure.
    # Unlike the sinks it does NOT go through `_clamped_meta_number`: 0 is a
    # value here (swim from the very rim, the pre-W4c behaviour) and has to
    # survive a save, exactly like `shore_ramp_m` and `edge_blend_m`. Junk
    # leaves no key, and no key is the module default of one metre.
    if SWIM_FROM_KEY in meta:
        _swim = _finite(meta.get(SWIM_FROM_KEY))
        if _swim is None:
            meta.pop(SWIM_FROM_KEY, None)
        else:
            meta[SWIM_FROM_KEY] = round(
                min(max(_swim, SWIM_FROM_MIN_M), SWIM_FROM_MAX_M), 2)
    # THE MICRO-RELIEF IS NOT HERE ANY MORE (decision 2026-08-23). Its two
    # numbers moved to the painted AREA (``models.terrain._sanitize_relief``),
    # because "how bumpy is this ground" is a statement about one painted shape
    # and not about a material: a kind-level amplitude made every meadow in the
    # world equally bumpy. Nothing is whitelisted for them here, so a row that
    # still carries the keys loses them on its next save — and nothing reads
    # them in the meantime.
    # ONE MORE since the terrain-animation decision (2026-08-14): how far
    # what GROWS on this ground bends in the wind. Same shape rule as every
    # other number here — no key means "stands still", which is what every
    # kind without it does. The renderer reads it off the AREA's kind, so a
    # meadow's tufts and its trees sway together or not at all.
    if "sway_m" in meta:
        _clamped_meta_number(meta, "sway_m", SWAY_MIN, SWAY_MAX)
    # AND ONE MORE since the undergrowth decision (2026-08-15): how much grows
    # on this ground without anybody authoring it. Same shape rule again — no
    # key means bare, which is what a value of 0 would have to mean anyway.
    # NOTHING about the layer itself is stored: this is the density DIAL, the
    # client owns the sampler, the height and the distances (§ A9).
    if "undergrowth" in meta:
        _clamped_meta_number(meta, "undergrowth",
                             UNDERGROWTH_MIN, UNDERGROWTH_MAX)
    # …AND THE PUDDLE SHARE (Paket 4), the same dial shape.
    if PUDDLES_KEY in meta:
        _clamped_meta_number(meta, PUDDLES_KEY, PUDDLES_MIN, PUDDLES_MAX)
    # …AND WHAT IT IS (terrain look stage 4a): one word of the closed set,
    # trimmed and lower-cased; junk, an unknown word and the default leave no
    # key. Independent of the dial: a style without a density grows nothing
    # until a density is set, and keeps its word for when one is.
    if UNDERGROWTH_STYLE_KEY in meta:
        _style = sanitize_undergrowth_style(meta.get(UNDERGROWTH_STYLE_KEY))
        if _style is None:
            meta.pop(UNDERGROWTH_STYLE_KEY, None)
        else:
            meta[UNDERGROWTH_STYLE_KEY] = _style
    # AND ONE MORE since "Ein Boden" (E1, § G4): is this ground a WATER
    # SURFACE? It is a plain flag and it is authored, never guessed from the
    # kind's NAME — terrain kinds are an open vocabulary, and a world whose
    # lakes are called "lagoon" must carve exactly like one whose lakes are
    # called "water". What it switches on is the bake's water stamp: an area
    # painted with a flagged kind sinks its own bed under its water level
    # (``core.heightfield.HeightModel._carve``) and carries the three numbers
    # that shape it (``models.terrain._sanitize_water``).
    if WATER_META_KEY in meta:
        meta[WATER_META_KEY] = bool(meta[WATER_META_KEY])
    # …AND THE TWO SHAPE NUMBERS THE KIND DEFAULTS (W1, 2026-08-21): how deep
    # its bed lies and how wide its shore ramp is. Clamped against the very
    # limits the area sanitizer clamps against, so "the kind says 2 m" and "this
    # lake says 2 m" cannot mean two different things. They are whitelisted for
    # EVERY kind, flagged or not: a kind may be turned into water long after
    # somebody set the numbers, and a value that survived that edit is one the
    # author already chose.
    #
    # ``shore_ramp_m`` shares the rule ``edge_blend_m`` has: 0 IS A VALUE (the
    # walled basin, a step instead of a ramp), so it must survive a save — which
    # is why neither goes through `_clamped_meta_number`.
    for _key, _low, _high in (
            (WATER_DEPTH_KEY, WATER_DEPTH_MIN_M, WATER_DEPTH_MAX_M),
            (SHORE_RAMP_KEY, WATER_SHORE_RAMP_MIN_M, WATER_SHORE_RAMP_MAX_M)):
        if _key not in meta:
            continue
        _num = _finite(meta.get(_key))
        if _num is None:
            meta.pop(_key, None)
        else:
            meta[_key] = round(min(max(_num, _low), _high), 3)
    # AND ONE MORE since "Ein Boden" (E3, § G3): HOW WIDE the transition from
    # this ground to the one under it is, in metres. It is the number that
    # replaces the renderer's fixed 1.5 m alpha fringe — the look becomes a
    # property of the MATERIAL instead of a constant of the client.
    #
    # THE ONE KEY HERE WHERE 0 IS A VALUE, which is why it does not go through
    # `_clamped_meta_number`: everywhere else a zero says "not authored" and
    # leaves no key, but a width of zero is the HARD CUT — the floor of a room,
    # a kerb, a paved path — and § G3 names it explicitly. The whole shape rule
    # lives in `terrain_layers.sanitize_edge_blend` so the sanitizer and the
    # reader (`edge_blend_of`) cannot drift apart.
    if EDGE_BLEND_KEY in meta:
        value = sanitize_edge_blend(meta.get(EDGE_BLEND_KEY))
        if value is None:
            meta.pop(EDGE_BLEND_KEY, None)
        else:
            meta[EDGE_BLEND_KEY] = value
    # OVERLAY KINDS AND THEIR PLACE REACH (Harte Grenzen B2, 2026-12-17):
    # ``meta.overlay`` marks a kind that alters walk passability/pace without
    # replacing the underlying ground material or layer cut (§ A9). Truthy
    # values coerce to ``True``; falsy values drop the key so "ground kind" has
    # one representation. ``meta.applies_inside_places`` is strict boolean (no
    # truthy coercion on a hard-bounds gate), belongs exclusively to overlay
    # types, and stores only ``True`` on the type because ``False`` is the
    # type-level default.
    if OVERLAY_KEY in meta:
        if meta[OVERLAY_KEY]:
            meta[OVERLAY_KEY] = True
        else:
            meta.pop(OVERLAY_KEY, None)
    if INSIDE_PLACES_KEY in meta:
        inside = meta[INSIDE_PLACES_KEY]
        if not isinstance(inside, bool):
            raise ValueError("applies_inside_places must be true or false")
        if not meta.get(OVERLAY_KEY):
            raise ValueError("applies_inside_places belongs to overlay types")
        if inside:
            meta[INSIDE_PLACES_KEY] = True
        else:
            meta.pop(INSIDE_PLACES_KEY, None)
    entry = {
        "kind": kind,
        "name": name,
        "color": color or DEFAULT_COLOR,
        "passable": bool(raw.get("passable", True)),
        "speed_factor": round(speed, 2),
        "meta": meta,
    }
    # WHICH GROUND MATERIAL THIS KIND WEARS (2026-08-16) — the library id, said
    # out loud instead of matched by name (see the module doc). Same shape rule
    # as the clip keys, applied to the ENTRY rather than to `meta`: it is a
    # reference like `kind`, not a free-form extra. Nothing is checked against
    # the library here — the library changes, a stored reference does not, and
    # a save must never fail because a texture has not been generated yet.
    if "surface" in raw:
        entry["surface"] = raw.get("surface")
        _trimmed_meta_string(entry, "surface")
    if meta.get(OVERLAY_KEY) and (meta.get(WATER_META_KEY) or "surface" in entry):
        raise ValueError("an overlay type carries no surface and no water")
    return entry


def is_overlay(entry: Any) -> bool:
    """Pure predicate: whether a catalog entry dict has ``meta.overlay`` set."""
    if not isinstance(entry, dict):
        return False
    meta = entry.get("meta")
    return bool(isinstance(meta, dict) and meta.get(OVERLAY_KEY))


def overlay_kinds_of(
    catalog: Optional[Dict[str, Dict[str, Any]]],
) -> FrozenSet[str]:
    """Pure set of kind ids marked ``meta.overlay`` in ``catalog`` (no DB)."""
    if not isinstance(catalog, dict):
        return frozenset()
    return frozenset(k for k, v in catalog.items() if is_overlay(v))


def ground_areas(
    areas: Sequence[Dict[str, Any]],
    catalog: Optional[Dict[str, Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """Pure filter returning areas whose kind is NOT an overlay in ``catalog``.

    An area whose kind is missing from ``catalog`` counts as ground (never
    overlay), matching :mod:`app.core.terrain_query`'s catalog-hole rule.
    """
    overlays = overlay_kinds_of(catalog)
    if not overlays:
        return list(areas or [])
    return [a for a in (areas or []) if a.get("kind") not in overlays]


def is_water_kind(kind: str,
                  catalog: Optional[Dict[str, Dict[str, Any]]] = None) -> bool:
    """Is this terrain kind a WATER SURFACE (E1, plan-ein-boden.md § G4)?

    THE ONE PLACE THAT ANSWERS IT, and it answers from the CATALOG, never from
    the name: kinds are an open vocabulary here, so "water", "lagoon" and
    "brook" are all the same question and only the author knows it. The flag is
    ``meta.water`` on the type; a kind without it is not water, and a kind the
    catalog does not know at all is not water either.

    ``catalog`` may be handed in — the bake holds one already and this sits on
    a per-point path — and defaults to :func:`effective_catalog`.
    """
    if catalog is None:
        catalog = effective_catalog()
    entry = catalog.get((kind or "").strip())
    if not isinstance(entry, dict):
        return False
    meta = entry.get("meta")
    return bool(isinstance(meta, dict) and meta.get(WATER_META_KEY))


def water_kind_defaults(kind: str,
                        catalog: Optional[Dict[str, Dict[str, Any]]] = None
                        ) -> Tuple[float, float]:
    """``(water_depth_m, shore_ramp_m)`` this KIND declares — the DEFAULTS a
    painted area of it inherits (W1, 2026-08-21).

    THE ONE PLACE THE KIND'S TWO NUMBERS ARE READ, and the mirror image of
    :func:`is_water_kind`: it answers from the catalog and never from the name,
    so a world may call its rivers whatever it likes. A kind that declares
    neither — including every kind that existed before this round — answers the
    module defaults, which is exactly what the areas already carved with.

    The AREA still wins over both (``models.terrain._sanitize_water`` keeps its
    own copy of the key, ``heightfield.water_meta`` prefers it): the kind says
    what its water is normally like, one lake says what IT is like.
    """
    if catalog is None:
        catalog = effective_catalog()
    entry = catalog.get((kind or "").strip())
    meta = entry.get("meta") if isinstance(entry, dict) else None
    meta = meta if isinstance(meta, dict) else {}
    depth = _finite(meta.get(WATER_DEPTH_KEY))
    ramp = _finite(meta.get(SHORE_RAMP_KEY))
    return (WATER_DEPTH_DEFAULT_M if depth is None
            else min(max(depth, WATER_DEPTH_MIN_M), WATER_DEPTH_MAX_M),
            WATER_SHORE_RAMP_DEFAULT_M if ramp is None
            else min(max(ramp, WATER_SHORE_RAMP_MIN_M),
                     WATER_SHORE_RAMP_MAX_M))


def _world_types() -> Dict[str, Dict[str, Any]]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT kind, name, color, passable, speed_factor, meta, surface "
        "FROM terrain_types").fetchall()
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        try:
            meta = json.loads(r[5] or "{}")
        except ValueError:
            meta = {}
        entry = {"kind": r[0], "name": r[1] or r[0],
                 "color": r[2] or DEFAULT_COLOR, "passable": bool(r[3]),
                 "speed_factor": float(r[4]),
                 "meta": meta if isinstance(meta, dict) else {}}
        # An empty column leaves NO key — the same rule the sanitizer writes
        # by, so a row that names no material reads exactly like a seed entry
        # that names none.
        surface = str(r[6] or "").strip()
        if surface:
            entry["surface"] = surface
        out[r[0]] = entry
    return out


def effective_catalog() -> Dict[str, Dict[str, Any]]:
    """shared overlaid by world rows — override-replace per kind."""
    global _catalog_cache
    from app.core.db import get_db_path
    key = (str(get_db_path()), types_generation(), types_json_stat())
    with _catalog_lock:
        if _catalog_cache[0] != key:
            shared = _shared_types()
            shared.update(_world_types())
            _catalog_cache = (key, shared)
        return deepcopy(_catalog_cache[1])


def sources() -> Dict[str, str]:
    """Where each effective kind comes from: ``"shared"`` or ``"world"``."""
    shared = set(_shared_types())
    world = set(_world_types())
    return {k: ("world" if k in world else "shared")
            for k in shared | world}


def get_type(kind: str) -> Optional[Dict[str, Any]]:
    """One effective entry, or None when the kind is unknown."""
    return effective_catalog().get((kind or "").strip())


def _note_ground_write() -> None:
    """A catalog write may have moved the WORLD HEIGHTFIELD — check, then act.

    A terrain KIND still carries ground: ``meta.water`` decides whether a
    painted area carves a bed at all, and ``water_depth_m``/``shore_ramp_m``
    are the DEFAULTS that carve resolves against (W1) — so dialling a world's
    "river" from 2 m to 6 m deep moves every river bed in it without a single
    area being touched. The micro-relief left this file on 2026-08-23 and is
    the AREA's business now, but the hook is not: editing the catalog can still
    change the ground itself, exactly as moving a height area does.

    The same hook answers it either way: ``note_world_write`` compares the
    signature the cached field was built from against the current one and only
    pays for a raster when the answer really moved. A colour or a name change
    costs the comparison and nothing else.
    """
    from app.models.heightfield import note_world_write
    note_world_write()


def save_world_type(raw: Any) -> Dict[str, Any]:
    """Create/replace the WORLD override of one kind; returns the sanitized
    entry. Raises ValueError when the entry is not usable."""
    entry = sanitize_type(raw)
    with transaction() as conn:
        conn.execute(
            "INSERT INTO terrain_types (kind, name, color, passable, "
            "speed_factor, meta, surface, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(kind) DO UPDATE SET name=excluded.name, "
            "color=excluded.color, passable=excluded.passable, "
            "speed_factor=excluded.speed_factor, meta=excluded.meta, "
            "surface=excluded.surface, updated_at=excluded.updated_at",
            (entry["kind"], entry["name"], entry["color"],
             1 if entry["passable"] else 0, entry["speed_factor"],
             json.dumps(entry["meta"], ensure_ascii=False),
             entry.get("surface", ""), utc_now_iso()))
    _bump_types_generation()
    _note_ground_write()
    return entry


def delete_world_type(kind: str) -> bool:
    """Drop the world override of one kind. A shared entry of the same kind
    stays untouched and becomes effective again."""
    with transaction() as conn:
        cur = conn.execute("DELETE FROM terrain_types WHERE kind=?",
                           ((kind or "").strip(),))
        deleted = cur.rowcount > 0
    if deleted:
        _bump_types_generation()
        # The SHARED entry becomes effective again — including its water
        # defaults, or its lack of them. Dropping an override is a ground
        # change like any other.
        _note_ground_write()
    return deleted
