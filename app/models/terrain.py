"""Painted terrain areas (Seamless World, E1).

A terrain area is one painted polygon on the free world map: a ``kind``
from the terrain-type catalog plus its outline in world metres. Areas may
overlap; ``z_order`` (then paint order) decides which one answers a point
query — the topmost wins, mirroring how the editor paints.

An area drawn with the LINE tool carries its recipe in ``meta.stroke`` — the
clicked centre line, the width of the ribbon it became and how that line is
bent on the way (straight/jagged/wavy). The polygon stays the truth; the
recipe only lets the editor put its handles back on the line.

An area also declares what GROWS on it: ``meta.scatter`` is a LIST of prop
scatters (model, density, target height), authored per area since finding
B17 — a forest with two kinds of tree and a clearing without any is one
painted shape each, and a terrain TYPE cannot say that.

A painted area may also shape the GROUND ITSELF: ``meta.relief_amplitude_m`` /
``meta.relief_wave_m`` bake random small hills into the world heightfield
wherever the area lies (§ A16.2) — which is why the writers here ring
``models.heightfield.note_world_write``. Since 2026-08-23 those two numbers
belong to the AREA and not to its kind: relief is a property of the shape
somebody painted, so two areas of one kind may be a rolling upland and a flat
pasture. There is no kind-level default and no fallback reader — an area that
authors nothing is flat.

Everything is validated ON WRITE: the readers downstream
(``world_geometry.point_in_polygon``) fail closed on malformed vertices
without a word in the log, so junk must never reach the DB in the first
place.
"""

import copy
import hashlib
import json
import math
import secrets
import threading
from typing import Any, Dict, List, Optional

from app.core.db import get_connection, transaction
from app.core.log import get_logger
from app.core.timeutils import utc_now_iso

logger = get_logger("terrain")

_generation_lock = threading.Lock()
_generation = 0


def terrain_generation() -> int:
    """Return the generation of committed authoring writes."""
    with _generation_lock:
        return _generation


def _bump_terrain_generation() -> None:
    global _generation
    with _generation_lock:
        _generation += 1
    from app.core import sync_topics
    sync_topics.notify("world", to=sync_topics.Everyone())


_sig_lock = threading.Lock()
_sig_cache = (None, "")


#: Vertices ONE polygon may carry — the outline of a painted area, and by
#: mirror (``app.models.heightfield``) of a height area.
#:
#: It is the LINE TOOL that sets the number. A line drawn ``wavy`` is sampled
#: every 3 m so that its sine reads as a curve instead of a chain of corners
#: (``mapMath.decorateStroke``), which a kilometre of river spends 335 centre
#: points on; the mitred ribbon around a centre line is ``2n`` points wide, so
#: the budget is ``2 · MAX_DECORATED_POINTS + 2`` = 2050 — the centre-line cap
#: (1024) doubled, plus the two points one bevelled join adds.
#:
#: What the raise costs, measured where it is spent: the terrain masks are
#: baked by a SCANLINE (``core.terrain_layers.rank_grid``), i.e. O(rows × ring)
#: and not O(texels × ring), so a 670-point river costs 2.6× a 256-point one
#: on a bake that is cached by signature; ``pointInRing`` in the scatter
#: sampler is O(ring) per candidate, some 120 candidates per 64 m cell. The one
#: place the raise does NOT pay for itself is the O(n²) self-intersection
#: WARNING of the map-apply, which is why that one skips oversized rings
#: (``core.map_layout_apply.SELF_INTERSECT_MAX_POINTS``).
MAX_POINTS = 2050
#: Points the CENTRE LINE of a stroke recipe may carry (``meta.stroke``). The
#: editor's own gesture cap is far lower (100 clicks); this is the ceiling the
#: decorated line is budgeted against.
MAX_STROKE_POINTS = 1024
MAX_COORD = 100_000.0
MAX_Z_ORDER = 10_000
#: Scatter entries one area may carry. What GROWS on a painted area is
#: authored per area since finding B17 — several props on one meadow are the
#: point of the move, an unbounded list is a payload every client parses.
MAX_SCATTER_ENTRIES = 8
#: Longest ``model`` URL a scatter entry may name. Truncating one would only
#: produce a 404 that looks like a configured model.
MODEL_URL_MAX = 300
#: Widest gap a scatter row may keep between its own instances, in metres.
#: 100 m is a whole scatter cell and a half (``SCATTER_CELL_M`` = 64), so
#: anything above it can no longer be met inside the cell it is sampled in —
#: a bigger number would not thin the wood any further, it would only make the
#: rejection loop run out of tries.
MIN_SPACING_MAX_M = 100.0
#: How a scatter entry may TURN its instances (2026-09-09; ONE mode since
#: 2026-09-10): ``aligned`` = every instance at ``yaw_deg`` RELATIVE TO THE
#: AREA AXIS — the direction of the polygon edge nearest to it, oriented so
#: that ``axis + 90°`` looks into the area, which makes 0° "parallel to the
#: rim" and 90° "facing inwards". No key = the random yaw of every scatter
#: before this existed. The sampler reads mode and angle together
#: (`@anima/scene-render` → `scatterYaw`). The mode replaced the earlier
#: ``fixed`` / ``quarter`` on 2026-09-10, and no reader accepts those any
#: more: stored areas are rewritten ONCE on boot
#: (:func:`migrate_scatter_yaw_mode_once`).
SCATTER_YAW_MODES = ("aligned",)
#: WHERE an entry puts its instances (2026-09-10). ``edge`` = an even row along
#: the outline, ``min_spacing_m`` apart and ``offset_m`` inside it; ``center``
#: = exactly ONE instance, at the point of the area furthest from its outline.
#: No key = spread, the density-sampled scatter every entry was before — the
#: absence IS the third mode, so each of the three has exactly one spelling.
SCATTER_PLACE_MODES = ("edge", "center")
#: How far an ``edge`` row stands INSIDE the outline, in metres. The same
#: ceiling an along row keeps from its centre line (:data:`ALONG_OFFSET_MAX_M`)
#: and for the same reason: it is wider than any painted shape anybody draws.
SCATTER_OFFSET_MAX_M = 100.0
#: WHICH EDGES COUNT for a scatter row (Task 10, 2026-09-10): the one longest
#: edge, or the two longest (a rectangle's long sides) — on a stroke area the
#: longer road side of the band, or both (Task 11). Absent = every edge; the
#: renderers' ``ringSelectedEdges`` / ``ribbonSelectedEdges`` know exactly
#: these words.
SCATTER_SIDES_MODES = ("longest", "opposite")
#: The longest period a row may re-roll its placement on, in GAME minutes.
#: 100000 minutes is 69 game days — a row that re-rolls less often than that
#: never visibly re-rolls at all — and the cap keeps the epoch the renderers
#: derive (``floor(game_seconds / (reshuffle_min · 60))``) a small number in
#: every client's seed. It holds for a scatter entry and an along row alike.
RESHUFFLE_MIN_MAX = 100000
#: What grows ALONG a drawn line (``meta.stroke.along``, § A9 addendum
#: 2026-09-09): at most this many rows per stroke, like the scatter list.
MAX_ALONG_ENTRIES = 8
#: The station spacing along the line, in metres — a lamp every 25 m, a parked
#: car every 7 m. Below 1 m two props of any size overlap; the ceiling keeps a
#: typo from placing one prop per kilometre and calling the row empty.
ALONG_SPACING_MIN_M, ALONG_SPACING_MAX_M = 1.0, 500.0
#: How far a row stands from the centre line, sideways. 0 = on the line (a
#: bollard row down the middle); the ceiling is a stroke width nobody draws.
ALONG_OFFSET_MAX_M = 100.0
#: Narrowest stroke of an impassable overlay kind (a barrier line), metres —
#: a thinner ribbon falls between the walk grid's sample points. The World Dev
#: tools refuse thinner barrier lines; the Game-Admin map mirrors it.
BARRIER_MIN_WIDTH_M = 0.3
#: Which side(s) of the line a row stands on, walking in drawing order.
#: ``alternate`` = station k right when k is even, left when odd; ``both`` =
#: every station twice. Absent = right.
ALONG_SIDES = ("right", "left", "both", "alternate")
#: The turn modes of an along row. Its DEFAULT is fixed (``yaw_deg`` relative
#: to the walking direction) — a lamp row is not a wood — so the only stored
#: mode is the one that says otherwise.
ALONG_YAW_MODES = ("random",)
#: How a stroke recipe bends its centre line before it is widened. The same
#: three the editor offers (``mapMath.STROKE_STYLES``); absent means straight,
#: which is what every line drawn before the styles existed is.
STROKE_STYLES = ("straight", "jagged", "wavy")
#: Roughly how far apart the deflections of a decorated line sit, in metres.
#: Below the lower bound a line is a saw blade nobody can see the shape of,
#: above the upper one the deflections are further apart than most lines are
#: long.
STROKE_SPACING_MIN_M = 2.0
STROKE_SPACING_MAX_M = 100.0
#: How far those deflections swing to either side of the line, in metres —
#: from "a hand-drawn wobble" to "a river delta".
STROKE_AMPLITUDE_MIN_M = 0.5
STROKE_AMPLITUDE_MAX_M = 30.0

#: MICRO-RELIEF, how high the random small hills of THIS PAINTED AREA stand, in
#: metres, as a half-swing around the authored level (the noise runs in
#: [-1, 1)). The upper clamp is a WALKABILITY limit, not a taste one: two
#: neighbouring support points may differ by at most 2*amp over one grid step,
#: i.e. atan(2*2.0 / 2.0) = 63 deg at the maximum on the tile grid the rules
#: read. The lower clamp is the smallest swing that is still visible at all;
#: anything below it means "no relief", and that is written by leaving the key
#: out.
#:
#: IT IS A PROPERTY OF THE AREA, NOT OF THE KIND (decision 2026-08-23). It used
#: to live on the terrain TYPE, which meant every meadow in the world was
#: exactly as bumpy as every other one: a rolling upland and a flat pasture
#: could not both be "grass". The two numbers moved here without a fallback
#: reader — a kind carries no relief any more, and an area that authors none is
#: flat.
RELIEF_AMPLITUDE_MIN_M, RELIEF_AMPLITUDE_MAX_M = 0.05, 2.0
#: How wide ONE swell of that relief is, in metres — the edge length of the
#: noise lattice. The lower clamp is 2 x ``heightfield.TILE_STEP_M``: NYQUIST.
#: A wave shorter than two support points cannot be carried by the grid at all,
#: it would only alias into a different, coarser pattern that changes whenever
#: the raster step doubles. It follows the TILE step, never the overview's —
#: the tiles are the raster every rule reads.
RELIEF_WAVE_MIN_M, RELIEF_WAVE_MAX_M = 4.0, 200.0
#: The wave an area with an amplitude but no authored wave gets — a swell every
#: 32 m, eight cells wide at the default overview step: gentle rolling, not a
#: choppy field. Read by ``core.heightfield.relief_params``, never stored.
DEFAULT_RELIEF_WAVE_M = 32.0
#: How many OCTAVES the relief of one area may stack (``relief_octaves``,
#: terrain look stage 2): each adds the wave halved at half the weight, and the
#: sum is normalised so it never leaves the amplitude
#: (``core.heightfield.micro_relief_at``). 1 — the single wave of every world
#: before — is the default and is never stored.
RELIEF_OCTAVES_MAX = 4


def _finite(value: Any) -> Any:
    """``value`` as a finite float, or None — NaN/inf are junk, not numbers."""
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return num if math.isfinite(num) else None


def _variant_index(raw: Any) -> Optional[int]:
    """The LIST POSITION of a model variant — a whole number >= 0, or None.

    Shared by a scatter entry and an along row, because it is the same fact
    under one name. A bool is not an index (``True == 1`` in Python, and no
    editor sends one), a fraction is not one either — half a variant does not
    exist, so 1.5 loses the key rather than becoming 1. Integers are answered
    without going through ``float``: a JSON body may carry a 400-digit literal,
    and ``math.isfinite`` would raise OverflowError on it.
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, float) and math.isfinite(raw) and raw >= 0 \
            and int(raw) == raw:
        return int(raw)
    return None


def _reshuffle_min(raw: Any) -> Optional[int]:
    """After how many GAME MINUTES a row re-rolls its placement, or None.

    WHOLE minutes: the renderers derive the epoch
    ``floor(game_seconds / (reshuffle_min · 60))`` and mix it into the cell
    seed, so a fraction of a minute is only another way of writing the same
    epoch boundary — a float is TRUNCATED with ``int()`` rather than refused.
    Below one minute there is no period at all: 0, negatives and junk lose the
    key, and no key means "never re-rolls", which is what every row did before
    the field existed. Clamped to :data:`RESHUFFLE_MIN_MAX`, never refused —
    a knob, like every other number in this module. An integer is clamped
    before it ever becomes a float, so a 400-digit literal ends at the ceiling
    instead of raising OverflowError.
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        num: Any = raw
    else:
        num = _finite(raw)
        if num is None:
            return None
    if num < 1:
        return None
    return int(min(num, RESHUFFLE_MIN_MAX))


def _sanitize_scatter_entry(raw: Any) -> Dict[str, Any]:
    """One entry of ``meta.scatter``, whitelisted to EXACTLY the fields
    the renderers read (``packages/scene-render/src/scatter.ts`` and the
    editor's preview + area dialog).

    * ``density_per_100m2`` — instances per 100 m2 of the painted area. Always
      present: a junk, negative or absent density means "scatter nothing"
      (0.0), which is how both renderers read it.
    * ``model`` — URL of the prop mesh to instance (``/assets/props/<id>/model``,
      the very URL ``props.model_url`` hands out). A non-string, blank or
      over-long value loses the key and the tuft stands in its place.
    * ``min_spacing_m`` — the least distance THIS entry's own instances keep
      from each other, in metres. Only a value > 0 is a spacing; junk, 0 and
      anything negative lose the key, and then the sampler places as it always
      did. Clamped to ``MIN_SPACING_MAX_M`` (never refused: the field is a
      knob, like every other metre in this module) and kept to two decimals —
      a scatter is not authored in millimetres, and the number travels to
      every client.
    * ``yaw_mode`` / ``yaw_deg`` — how the instances are TURNED (2026-09-09).
      Absent mode = the random yaw every scatter has had; ``aligned`` turns
      every instance to ``yaw_deg`` measured against the AREA AXIS, so a row
      of houses faces the rim it stands at. ``yaw_deg`` is normalised to
      0..360 with two decimals and is stored ONLY beside a mode — a bare angle
      on a random scatter would be a number that acts on nothing. A mode this
      module does not know loses both keys, and since 2026-09-10 that includes
      the retired ``fixed`` / ``quarter``.
    * ``place`` — WHERE the instances go: ``edge`` (an even row along the
      outline) or ``center`` (a single instance at the point furthest from
      it). Anything else loses the key, and NO key is the third mode, spread —
      the density-sampled scatter of every entry before this existed.
    * ``offset_m`` — how far an EDGE row stands inside the outline, 0..100 m
      with two decimals, clamped rather than refused (a knob). Stored only
      beside ``place == "edge"``: anywhere else it would be a number that acts
      on nothing, exactly like a ``yaw_deg`` without its mode.
    * ``spacing_jitter_m`` — the half-width of the random shift every station
      of an EDGE row takes along the rim (Task 9, 2026-09-10): the renderers
      walk ``s_k = s_{k-1} + spacing + j_k`` with ``j_k`` drawn from the row's
      own jitter stream in ``[-v, +v]``. Stored only beside ``place == "edge"``
      AND a ``min_spacing_m`` (the station spacing it is measured against),
      clamped to ``0..min_spacing_m`` (the clamped one) with two decimals —
      a knob, never refused; junk loses the key, and no key is the even row.
    * ``variant`` — the LIST POSITION of the model variant EVERY instance of
      this row shows, a whole number >= 0 (:func:`_variant_index`), for every
      placement since 2026-09-10 (Task 8): a car row along the kerb is one
      car model, a wood one species. Absent = the shared formula over the
      cell seed varies the instances, as every scatter did before. The
      renderers clamp the position to the variants the prop really has.
    * ``sides`` — WHICH EDGES COUNT (Task 10, 2026-09-10):
      ``longest`` (the one longest edge) or ``opposite`` (the two longest —
      a rectangle's long sides). It sets the axis an ``aligned`` turn is
      measured against AND the edges an ``edge`` row runs along, so like
      ``variant`` it is stored in EVERY placement; absent = every edge, the
      row of before. Anything else loses the key (``all`` IS the absence).
      On a STROKE area the same two words mean the ROAD SIDES of the band
      the line is widened into — the longer kerb, or both without the two
      ends (Task 11, 2026-09-10); the whitelist does not need to know what
      shape the row sits on, the renderers read the ring they have.
    * ``reshuffle_min`` — after how many GAME MINUTES the placement re-rolls
      (:func:`_reshuffle_min`); no key = never, the behaviour of every scatter
      before the field existed.

    THERE IS NO ``height_m`` ANY MORE (Task 9, 2026-09-10): the target height
    of a scattered prop is the prop's own library height, which the delivery
    adds as ``prop_height_m`` (:func:`with_scatter_props`), and 2 m where no
    prop record answers; the built-in tuft is 0.8 m. An authored height was
    a second answer to a question the Props tab already answers, so the
    whitelist drops it like any junk key and a stored one is not read.

    Raises ValueError when the entry is not an object at all — a list of junk
    is an authoring mistake worth a 400, not something to silently drop.
    """
    if not isinstance(raw, dict):
        raise ValueError("scatter entry must be an object")
    density = _finite(raw.get("density_per_100m2"))
    out: Dict[str, Any] = {
        "density_per_100m2": round(density, 3) if density and density > 0 else 0.0,
    }
    spacing = _finite(raw.get("min_spacing_m"))
    if spacing is not None and spacing > 0:
        out["min_spacing_m"] = round(min(spacing, MIN_SPACING_MAX_M), 2)
    model = raw.get("model")
    if isinstance(model, str) and model.strip():
        url = model.strip()
        if len(url) <= MODEL_URL_MAX:
            out["model"] = url
    out.update(_sanitize_yaw(raw, SCATTER_YAW_MODES))
    place = raw.get("place")
    place = place.strip() if isinstance(place, str) else ""
    if place in SCATTER_PLACE_MODES:
        out["place"] = place
    else:
        place = ""
    if place == "edge":
        offset = _finite(raw.get("offset_m"))
        if offset is not None:
            out["offset_m"] = round(min(max(offset, 0.0),
                                        SCATTER_OFFSET_MAX_M), 2)
        jitter = _finite(raw.get("spacing_jitter_m"))
        if jitter is not None and "min_spacing_m" in out:
            out["spacing_jitter_m"] = round(
                min(max(jitter, 0.0), out["min_spacing_m"]), 2)
    variant = _variant_index(raw.get("variant"))
    if variant is not None:
        out["variant"] = variant
    sides = raw.get("sides")
    if isinstance(sides, str) and sides.strip() in SCATTER_SIDES_MODES:
        out["sides"] = sides.strip()
    reshuffle = _reshuffle_min(raw.get("reshuffle_min"))
    if reshuffle is not None:
        out["reshuffle_min"] = reshuffle
    return out


def _sanitize_yaw(raw: Dict[str, Any], modes: tuple) -> Dict[str, Any]:
    """The ``yaw_mode`` / ``yaw_deg`` pair of a scatter or along entry, or
    ``{}`` when the mode is absent or unknown. ``modes`` is the caller's own
    whitelist — ``aligned`` for a scatter entry, ``random`` for an along row —
    and a mode outside it loses BOTH keys, which is what retires a mode: since
    2026-09-10 that is how ``fixed`` and ``quarter`` are refused. ``yaw_deg``
    is normalised to [0, 360) and defaults to 0.0 beside a mode, so a stored
    pair is always complete and every reader sees the same two keys."""
    mode = raw.get("yaw_mode")
    if not isinstance(mode, str) or mode.strip() not in modes:
        return {}
    deg = _finite(raw.get("yaw_deg"))
    deg = (deg or 0.0) % 360.0
    return {"yaw_mode": mode.strip(), "yaw_deg": round(deg, 2)}


def _sanitize_scatter_list(raw: Any) -> List[Dict[str, Any]]:
    """``meta.scatter`` as a whitelisted LIST — what this ground grows.

    The rest of ``meta`` stays free-form: a foreign key next to ``scatter``
    survives untouched. ``scatter`` does not, because it is a rendering
    contract — a stray key or a NaN density would travel from the editor to
    every client.

    Anything that is not a list at all raises: the field moved from the
    terrain TYPE to the area with finding B17 and it moved as a LIST, so a
    single object here is an old client, not an entry to be guessed at.
    """
    if not isinstance(raw, list):
        raise ValueError("meta.scatter must be a list of entries")
    if len(raw) > MAX_SCATTER_ENTRIES:
        raise ValueError(f"at most {MAX_SCATTER_ENTRIES} scatter entries")
    return [_sanitize_scatter_entry(entry) for entry in raw]


def _sanitize_points(raw: Any, minimum: int, what: str,
                     maximum: int = MAX_POINTS) -> List[List[float]]:
    """A list of ``[x, z]`` world metres, whitelisted and rounded — the outline
    of an area (``minimum`` 3, up to :data:`MAX_POINTS`) and the centre line of
    a stroke recipe (``minimum`` 2, up to :data:`MAX_STROKE_POINTS`) are the
    same kind of list under two names, and only the ceiling differs: the line
    is what the outline is GENERATED from, so it is half the outline's."""
    if not isinstance(raw, list) or not minimum <= len(raw) <= maximum:
        raise ValueError(f"{what} needs {minimum}..{maximum} points")
    pts: List[List[float]] = []
    for pt in raw:
        # A vertex may be any 2-element sequence of numbers. Everything else
        # is junk — including dicts, which raise KeyError on pt[0], and huge
        # integer literals (a JSON body may carry 400 digits), which raise
        # OverflowError. Both would otherwise escape as a 500 instead of a 400.
        try:
            x, z = float(pt[0]), float(pt[1])
        except (TypeError, ValueError, IndexError, KeyError, OverflowError):
            raise ValueError(f"{what} points must be [x, z] numbers")
        # isfinite first: every NaN comparison is False, so a plain range
        # check would wave NaN through and poison every later JSON response
        # (Starlette encodes with allow_nan=False -> 500).
        if not (math.isfinite(x) and math.isfinite(z)):
            raise ValueError(f"{what} coordinate must be a finite number")
        if abs(x) > MAX_COORD or abs(z) > MAX_COORD:
            raise ValueError(f"{what} coordinate out of range")
        pts.append([round(x, 2), round(z, 2)])
    return pts


def _sanitize_polygon(raw: Any) -> List[List[float]]:
    return _sanitize_points(raw, 3, "polygon")


def _sanitize_stroke(raw: Any) -> Dict[str, Any]:
    """``meta.stroke`` as a whitelist — the RECIPE of an area that was drawn as
    a line (``frontend/src/tabs/map/mapMath.decorateStroke`` →
    ``strokeToPolygon``).

    It is a recipe and nothing more: ``polygon`` stays the truth for every
    point query and every renderer, and an area whose recipe is dropped is
    simply an ordinary painted area again. That is exactly why it is
    whitelisted — the editor regenerates the polygon FROM these fields, so a
    stray key or a NaN spacing would reshape ground on the next edit.

    * ``points`` / ``width_m`` — the clicked centre line (2..1024 points, the
      same rounding and the same range as an outline) and the width of the
      ribbon it becomes. Both are required: without them there is nothing to
      regenerate, and a half-recipe would put the editor's handles where the
      shape is not.
    * ``style`` — ``straight`` (the line as clicked), ``jagged`` (triangular
      spikes across the line) or ``wavy`` (a soft sine). Anything else loses
      the key, and a missing style IS straight — the state every stroke drawn
      before the styles existed is in.
    * ``spacing_m`` — roughly how far apart the deflections sit, clamped to
      2..100 m; ``amplitude_m`` — how far they swing to either side, clamped
      to 0.5..30 m. Junk loses the key and the client's own default applies;
      clamping rather than refusing, because they are knobs, not a form.

    Raises ValueError when the recipe is not an object or its line is junk —
    a client that sends one at all is the editor, and a broken one is a defect
    worth a 400, not a shape to guess at.
    """
    if not isinstance(raw, dict):
        raise ValueError("meta.stroke must be an object")
    width = _finite(raw.get("width_m"))
    if width is None or width <= 0:
        raise ValueError("meta.stroke needs a positive width_m")
    out: Dict[str, Any] = {
        "points": _sanitize_points(raw.get("points"), 2, "meta.stroke",
                                   MAX_STROKE_POINTS),
        "width_m": round(width, 2),
    }
    style = raw.get("style")
    if isinstance(style, str) and style.strip() in STROKE_STYLES:
        out["style"] = style.strip()
    spacing = _finite(raw.get("spacing_m"))
    if spacing is not None:
        out["spacing_m"] = round(min(max(spacing, STROKE_SPACING_MIN_M),
                                     STROKE_SPACING_MAX_M), 2)
    amplitude = _finite(raw.get("amplitude_m"))
    if amplitude is not None:
        out["amplitude_m"] = round(min(max(amplitude, STROKE_AMPLITUDE_MIN_M),
                                       STROKE_AMPLITUDE_MAX_M), 2)
    if "along" in raw:
        along = _sanitize_along_list(raw.get("along"))
        # An emptied list is dropped, not stored: "nothing along this line"
        # is the absence of the key, the state of every stroke before rows
        # existed — one shape for one meaning.
        if along:
            out["along"] = along
    return out


def _sanitize_along_entry(raw: Any) -> Dict[str, Any]:
    """One row of ``meta.stroke.along`` — what stands ALONG a drawn line, at
    regular stations (§ A9 addendum 2026-09-09), whitelisted to the fields the
    shared sampler reads (``packages/scene-render/src/stroke.ts``
    ``strokeStations``):

    * ``spacing_m`` — the distance between two stations along the line,
      clamped to 1..500 m, two decimals. Always present (default 20).
    * ``offset_m`` — how far the row stands beside the centre line, 0..100 m,
      two decimals. Always present (default 0 = on the line).
    * ``side`` — ``right`` / ``left`` / ``both`` / ``alternate`` in walking
      order; junk loses the key, and no key IS right.
    * ``yaw_deg`` — the prop's turn RELATIVE to the walking direction (on the
      left side the direction is reversed, so one number faces the road from
      either side), 0..360, two decimals; junk loses the key, no key is 0.
    * ``yaw_mode`` — ``random`` for a row that should not look tiled (trees);
      anything else loses the key, and no key is the fixed turn above.
    * ``start_m`` — the arc length of the first station, 0..spacing; junk
      loses the key, no key is half a spacing (the row is centred on the line).
    * ``spacing_jitter_m`` — the half-width of the random shift every station
      takes along the line (Task 9, 2026-09-10), 0..spacing (the clamped one)
      with two decimals, clamped rather than refused; junk loses the key, and
      no key is the even row. The same knob a scatter entry carries beside
      ``place == "edge"``.
    * ``model`` — exactly as on a scatter entry. A row without a model places
      NOTHING (there is no tuft along a road). As on a scatter entry there is
      no ``height_m`` (Task 9): the station's height is the prop's own.
    * ``variant`` — the LIST POSITION of the model variant every station
      shows (a lamp row is one lamp); a whole number >= 0 survives, junk loses
      the key, and no key is the shared formula over the station index.
    * ``reshuffle_min`` — after how many GAME MINUTES the row re-rolls
      (:func:`_reshuffle_min`, the very rule a scatter entry follows); no key
      = never.
    * ``blocks`` — ``True`` when every station of this row blocks walking
      figures; ``False`` or absent omits the key, any non-bool raises
      ``ValueError``, and combining ``blocks: True`` with a ``reshuffle_min``
      period raises ``ValueError``.
    """
    if not isinstance(raw, dict):
        raise ValueError("along entry must be an object")
    spacing = _finite(raw.get("spacing_m"))
    if spacing is None:
        spacing = 20.0
    offset = _finite(raw.get("offset_m"))
    if offset is None or offset < 0:
        offset = 0.0
    out: Dict[str, Any] = {
        "spacing_m": round(min(max(spacing, ALONG_SPACING_MIN_M),
                               ALONG_SPACING_MAX_M), 2),
        "offset_m": round(min(offset, ALONG_OFFSET_MAX_M), 2),
    }
    side = raw.get("side")
    if isinstance(side, str) and side.strip() in ALONG_SIDES \
            and side.strip() != "right":
        # Right is the ABSENT side — one shape for one meaning.
        out["side"] = side.strip()
    yaw = _finite(raw.get("yaw_deg"))
    if yaw is not None:
        out["yaw_deg"] = round(yaw % 360.0, 2)
    mode = raw.get("yaw_mode")
    if isinstance(mode, str) and mode.strip() in ALONG_YAW_MODES:
        out["yaw_mode"] = mode.strip()
    start = _finite(raw.get("start_m"))
    if start is not None and start >= 0:
        out["start_m"] = round(min(start, out["spacing_m"]), 2)
    jitter = _finite(raw.get("spacing_jitter_m"))
    if jitter is not None:
        out["spacing_jitter_m"] = round(
            min(max(jitter, 0.0), out["spacing_m"]), 2)
    model = raw.get("model")
    if isinstance(model, str) and model.strip():
        url = model.strip()
        if len(url) <= MODEL_URL_MAX:
            out["model"] = url
    variant = _variant_index(raw.get("variant"))
    if variant is not None:
        out["variant"] = variant
    reshuffle = _reshuffle_min(raw.get("reshuffle_min"))
    if reshuffle is not None:
        out["reshuffle_min"] = reshuffle
    if "blocks" in raw:
        blocks = raw["blocks"]
        if not isinstance(blocks, bool):
            raise ValueError("along entry: blocks must be true or false")
        if blocks:
            if reshuffle is not None:
                raise ValueError(
                    "a blocking along row cannot reshuffle (reshuffle_min) — the "
                    "wall would move with the game clock")
            out["blocks"] = True
    return out


def _sanitize_along_list(raw: Any) -> List[Dict[str, Any]]:
    """``meta.stroke.along`` as a whitelisted LIST; a non-list raises, more
    than :data:`MAX_ALONG_ENTRIES` rows raise — the same discipline as the
    scatter list, for the same reason (the list travels to every client)."""
    if not isinstance(raw, list):
        raise ValueError("meta.stroke.along must be a list of entries")
    if len(raw) > MAX_ALONG_ENTRIES:
        raise ValueError(f"at most {MAX_ALONG_ENTRIES} along entries")
    return [_sanitize_along_entry(entry) for entry in raw]


def _sanitize_water(meta: Dict[str, Any]) -> None:
    """What a painted area authors about its own WATER, in place (§ A16.3, W1).

    A water polygon is the one painted shape that changes the GROUND without
    being a height area: the bake sinks its bed under the mirror
    (``core.heightfield.HeightModel._carve``), which is what makes "distant
    terrain pokes through the water" impossible in the DATA instead of
    impossible in a shader. The fields are:

    * ``water_level`` — the mirror of STILL water, as a world y in metres. NO
      DEFAULT IS INVENTED HERE: an absent level means "not settled yet", and
      :func:`save_area` fills it in from the landscape (the median height along
      the rim) so it is a stored number from then on and stops moving when
      somebody paints a hill next to the lake. Only a finite number survives.
    * ``water_level_up`` / ``water_level_down`` — the two ends of a FLOWING
      water's tilted mirror, same units, same "absent = derive it" rule. Each
      overrides its own end of the profile; a plain ``water_level`` sets both.
    * ``flow_dir_deg`` — which way the water flows, 0…360, wrapped not clamped
      (``heightfield.sanitize_flow_dir``). It is what turns one level into a
      profile — and it is the same bearing the ripples scroll along. It is the
      field of POLYGON water: an area that was drawn as a LINE has an axis of
      its own and ``flow_along`` below wins over it.
    * ``flow_along`` — ``"forward"`` (the drawing order of ``meta.stroke``),
      ``"reverse"`` or absent (still): which way an area drawn as a LINE flows
      along that line (W4a). Anything else loses the key, which is the same
      "no flow" state as absent — a river follows its own bends, and one
      bearing cannot say where a meander runs.
    * ``flow_speed_m_s`` — HOW FAST this one water runs, in metres per second,
      0…2 (finding 2026-08-23: "the river now moves too slowly"). It is an
      OVERRIDE like the two widths: absent, the SURFACE KIND's ``flow_speed``
      dial answers (``core.surface_textures``), so a world tunes all its rivers
      in one place and only the odd torrent says its own number. It reaches the
      renderer as the LENGTH of the per-vertex flow attribute
      (the browser scene's ``waterPlane.ts``), never as a uniform — one material
      still serves every water of a kind. It changes NOTHING about the bake:
      the carve, the mirror and the flow AXIS are untouched, so it is not part
      of ``heightfield.WaterMeta``.
    * ``water_depth_m`` — how far the bed lies under the mirror once the shore
      ramp is done. Clamped, never refused: an authoring slip should make a
      shallow lake, not lose the shape somebody drew.
    * ``shore_ramp_m`` — how far INSIDE the rim that full depth is reached. 0
      is legal and means a step, the walled basin.
    * ``bed_kind`` — which ground the layer bake paints UNDER this water
      (§ A16.7). A terrain-kind id, unvalidated here for the reason
      ``surface`` is unvalidated on a type: a catalog is a living thing and a
      reference must survive the kind being renamed into existence later.

    THE MIRROR IS THE AREA'S ALONE, because two lakes in one world stand at two
    heights. THE TWO WIDTHS ARE ONLY AN OVERRIDE since W1: absent, the KIND's
    own defaults apply (``terrain_types.water_kind_defaults``), which is why
    they are dropped rather than defaulted when they are junk — a stored default
    would silently outrank the kind forever. Whether a kind is water at all is
    the catalog's answer (``terrain_types.is_water_kind``), never the name's.
    """
    from app.core.heightfield import (FLOW_ALONG_VALUES, WATER_DEPTH_MAX_M,
                                      WATER_DEPTH_MIN_M,
                                      WATER_SHORE_RAMP_MAX_M,
                                      WATER_SHORE_RAMP_MIN_M,
                                      sanitize_flow_dir)
    # SERVER OUTPUT NEVER COMES BACK IN. ``water_level_effective`` and
    # ``water_profile`` are computed on the read path
    # (``core.heightfield.with_effective_water_level``) so the editor can show
    # what the carve really used; ``meta`` is a full replace on every write, so
    # a client that round-trips what it read would otherwise store them. They
    # are dropped here, once.
    meta.pop("water_level_effective", None)
    meta.pop("water_profile", None)
    for key in ("water_level", "water_level_up", "water_level_down"):
        if key not in meta:
            continue
        level = _finite(meta.get(key))
        if level is None:
            meta.pop(key, None)
        else:
            meta[key] = round(level, 3)
    if "flow_dir_deg" in meta:
        flow = sanitize_flow_dir(meta.get("flow_dir_deg"))
        if flow is None:
            meta.pop("flow_dir_deg", None)
        else:
            meta["flow_dir_deg"] = flow
    if "flow_along" in meta:
        along = str(meta.get("flow_along") or "").strip().lower()
        if along in FLOW_ALONG_VALUES:
            meta["flow_along"] = along
        else:
            meta.pop("flow_along", None)
    if "flow_speed_m_s" in meta:
        # The SAME range the kind's dial has (`surface_textures._MATERIAL_RANGES`
        # `flow_speed`), so an area can say anything the kind could have said and
        # nothing more. Two decimals: a centimetre per second is finer than any
        # eye can tell on a ripple, and it keeps the stored number short.
        # Junk DROPS the key rather than storing 0 — 0 m/s is a legible authored
        # state (a frozen river) and must not be what a typo means.
        speed = _finite(meta.get("flow_speed_m_s"))
        if speed is None:
            meta.pop("flow_speed_m_s", None)
        else:
            meta["flow_speed_m_s"] = round(min(max(speed, 0.0), 2.0), 2)
    for key, low, high in (
            ("water_depth_m", WATER_DEPTH_MIN_M, WATER_DEPTH_MAX_M),
            ("shore_ramp_m", WATER_SHORE_RAMP_MIN_M, WATER_SHORE_RAMP_MAX_M)):
        if key not in meta:
            continue
        value = _finite(meta.get(key))
        if value is None:
            # NOT the module default: an unreadable override is no override,
            # and the KIND is the one that answers then.
            meta.pop(key, None)
        else:
            meta[key] = round(min(max(value, low), high), 3)
    if "bed_kind" in meta:
        bed = str(meta.get("bed_kind") or "").strip()[:40]
        if bed:
            meta["bed_kind"] = bed
        else:
            meta.pop("bed_kind", None)


def _sanitize_relief(meta: Dict[str, Any]) -> None:
    """The two MICRO-RELIEF numbers of one area, IN PLACE (§ A16.2).

    THE SHAPE RULE of every optional number in this world: a value that says
    nothing — absent, junk, non-finite, zero, negative — leaves NO key behind,
    so no reader ever has to tell "authored as 0" from "not authored". Anything
    else is CLAMPED rather than refused (an authoring slip should move the
    ground to the limit, not lose the whole area) and rounded to two decimals,
    the precision the editor offers. A number that only ROUNDS to zero says
    nothing either, hence the second test after the rounding.

    Whitelisted for EVERY area, not only for the kinds that used to carry
    relief: the kind has no say in this any more, and two areas of one kind are
    exactly the case the move was made for — a rolling upland and a flat
    pasture, both "grass".
    """
    for key, low, high in (
            ("relief_amplitude_m", RELIEF_AMPLITUDE_MIN_M,
             RELIEF_AMPLITUDE_MAX_M),
            ("relief_wave_m", RELIEF_WAVE_MIN_M, RELIEF_WAVE_MAX_M)):
        if key not in meta:
            continue
        num = _finite(meta.get(key))
        if num is None or num <= 0:
            meta.pop(key, None)
            continue
        value = round(min(max(num, low), high), 2)
        if value <= 0:
            meta.pop(key, None)
        else:
            meta[key] = value
    # THE OCTAVE COUNT (stage 2): an integer 2..RELIEF_OCTAVES_MAX, rounded and
    # clamped; 1, junk, non-finite and ≤ 1 say "the single wave" and leave no
    # key, exactly like a zero amplitude says "flat".
    if "relief_octaves" in meta:
        raw = meta.get("relief_octaves")
        num = None if isinstance(raw, bool) else _finite(raw)
        if num is None or round(num) <= 1:
            meta.pop("relief_octaves", None)
        else:
            meta["relief_octaves"] = int(min(round(num), RELIEF_OCTAVES_MAX))


def _sanitize_npc_slots(meta: Dict[str, Any]) -> None:
    """The NPC slots of a painted area, in place (spec § E3.2).

    The list runs through the ONE slot sanitizer
    (``npc_spawn.normalize_slots``) so an area slot and a location slot are
    the same object; the two keys that only make sense at a PLACE are then
    forced empty, because here the polygon is the home.

    A LABEL IS MANDATORY as soon as an area wants staff, and this is the only
    thing in the whole sanitizer that refuses rather than repairs: the label
    is what the generator's briefing calls the place and what the roaming
    prompt renders ("it roams the Hunting Ground"). An area named "" cannot be
    described to an LLM at all, and silently spawning nameless NPCs into it is
    worse than a 400 at the save.

    An empty list drops the key: "wants nobody" is the absence of slots, not a
    stored fact.
    """
    if "npc_slots" not in meta:
        return
    from app.core.npc_spawn import normalize_slots
    slots = [{**slot, "room": "", "radius_m": 0}
             for slot in normalize_slots(meta.get("npc_slots"))]
    if not slots:
        meta.pop("npc_slots", None)
        return
    if not str(meta.get("label") or "").strip():
        raise ValueError("a terrain area with NPC slots needs a label — it is "
                         "what the NPCs are told they are standing in")
    meta["npc_slots"] = slots


def sanitize_area(raw: Any) -> Dict[str, Any]:
    """Whitelist + coerce one area; raises ValueError on junk."""
    from app.core.terrain_types import (INSIDE_PLACES_KEY,
                                        effective_catalog, is_overlay)
    if not isinstance(raw, dict):
        raise ValueError("terrain area must be an object")
    kind = str(raw.get("kind") or "").strip()
    catalog = effective_catalog()
    if kind not in catalog:
        raise ValueError(f"unknown terrain kind: {kind!r}")
    area_id = str(raw.get("id") or "").strip() or f"ta_{secrets.token_hex(4)}"
    # OverflowError included: stdlib json accepts the `Infinity` literal, and
    # int(inf) raises it — that happens BEFORE the clamp below, so without the
    # catch the body would 500 instead of falling back to the default layer.
    try:
        z_order = int(raw.get("z_order") or 0)
    except (TypeError, ValueError, OverflowError):
        z_order = 0
    # Clamped so an absurd layer number cannot blow past SQLite's 64-bit
    # INTEGER on insert.
    z_order = min(max(z_order, -MAX_Z_ORDER), MAX_Z_ORDER)
    meta = dict(raw.get("meta")) if isinstance(raw.get("meta"), dict) else {}
    # The ONE key of `meta` this module owns (finding B17). An empty list is
    # not "no scatter authored" but "authored to nothing", and it costs one
    # pair of brackets — so it is kept as sent rather than dropped.
    if "scatter" in meta:
        meta["scatter"] = _sanitize_scatter_list(meta["scatter"])
    # The other key this module owns: the recipe of a line-drawn area. The
    # polygon next to it stays the truth — this only has to survive well
    # enough for the editor to regenerate it.
    if "stroke" in meta:
        meta["stroke"] = _sanitize_stroke(meta["stroke"])
    # …and the three numbers of a WATER area (E1, § G4). They are whitelisted
    # for every area rather than only for a water kind: a kind may be flagged
    # as water AFTER a shape was painted with it, and a number that survived
    # that edit is one the author already set.
    _sanitize_water(meta)
    # …and the two MICRO-RELIEF numbers (§ A16.2). They live on the AREA since
    # 2026-08-23 — the kind carries no relief at all any more — and they are
    # whitelisted for every area for the same reason the water numbers are:
    # what a shape says about its own ground is the author's, whatever kind it
    # happens to wear at the moment.
    _sanitize_relief(meta)
    # …and the NPC SLOTS a painted area may want staffed (spec § E3.2). The
    # area IS the home of such an NPC, which is why ``room`` and ``radius_m``
    # are forced empty here instead of being offered: there are no rooms in a
    # polygon, and a radius would describe a second shape beside the one the
    # author painted. One sanitizer for both slot surfaces — the location's
    # (``world_ops``) and this one — so a slot means the same thing wherever
    # it is authored.
    _sanitize_npc_slots(meta)
    # Three-valued per-area override for whether an overlay barrier also blocks
    # inside location boundaries (Harte Grenzen B2, § A1.5 / § A9): absent
    # inherits the kind default; True/False overrides it on an area of an
    # overlay kind and is refused on ground kinds.
    if INSIDE_PLACES_KEY in meta:
        inside = meta[INSIDE_PLACES_KEY]
        if not isinstance(inside, bool):
            raise ValueError("applies_inside_places must be true or false")
        if not is_overlay(catalog[kind]):
            raise ValueError(
                "applies_inside_places belongs to areas of an overlay kind")
        meta[INSIDE_PLACES_KEY] = inside
    return {"id": area_id, "kind": kind,
            "polygon": _sanitize_polygon(raw.get("polygon")),
            "z_order": z_order,
            "meta": meta}


def with_scatter_props(areas: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Add what the PROP knows to every scatter entry naming one — ``variants``,
    ``model_variants``, ``prop_height_m``, ``sway_factor`` and
    ``ground_offset_m``, PAYLOAD ONLY, never stored (§ A9).

    The stored entry keeps its exactly four authored fields; every addition is
    a fact about the PROP, not about the painting, so they are derived when the
    areas are handed out instead of being frozen into the DB (a low variant
    generated afterwards, a corrected height, or a boulder later told to stand
    still would otherwise never reach a client).

    ``variants`` is ``{tier: "/assets/props/<id>/model?tier=<tier>&v=<source-sha16>"}`` for the
    tiers the prop HAS — the same map and the same ``pickVariant`` rule the
    scene payload uses for props and buildings; it stays away when the prop
    carries no mesh.

    ``model_variants`` is one such map per ACTIVE variant WITH a mesh, in the
    prop's own order, and it rides along ONLY when the prop really has more
    than one (§ B2 addendum) — exactly the rule of the scene payload
    (``scene_recipe._prop_models``) and of the world props next door
    (``world_props.payload_rows``). Element 0 IS ``variants``, the primary
    variant, so a consumer that never heard of the field renders what it always
    rendered, and the primary variant keeps its query-less URL, which is what
    keeps every client cache valid.

    WHICH variant a given instance shows is NOT resolved here, and that is the
    one place the terrain scatter differs from every other placement: its
    instances do not exist on the server. They are sampled client-side in a
    camera window (``@anima/scene-render scatterCellInstances``), so the server
    ships the LIST and the renderers run the one shared formula
    (``scatterVariantIndex``: ``(hash(cell seed) + candidate) mod count``) over
    the cell seed the sampler already uses. Same world, same cell, same mix, in
    every client and after every reload.

    ``prop_height_m`` is the prop's REAL height in metres from its library
    record — the target height a client falls back to when the entry authors
    none. A tree is a tree because the library says it is 8 m tall; the flat
    default only ever meant "nobody asked", and it made every wood
    avatar-high.

    ``ground_offset_m`` is how deep the prop stands in the ground — the SAME
    number its hand-set copies use in a room or on the world plane, because it
    belongs to the object. The instances of a painted scatter are seated by the
    client on its own height sampler (§ A9), so the value has to travel with
    the entry: the client adds it to ``heightAt(x, z)``. Like the wind factor
    it rides along ONLY when it is not the default 0.0.

    ``sway_factor`` is how much of its ground's wind this prop takes part in —
    the multiplier on the terrain kind's ``meta.sway_m``. It rides along ONLY
    when it is not the default 1.0, so an absent key means "bends fully" for
    every reader: a plain tuft entry without a prop behind it, a prop nobody
    has touched, and a foreign URL all read the same.

    No key at all when there is no model or when the URL is not the canonical
    prop URL (a foreign or absolute one names a mesh this world has no record
    for); a client without them behaves exactly as before.

    The areas are enriched IN PLACE (``list_areas`` builds fresh dicts per
    call) and handed back. All lookups touch the prop directory, so they are
    cached together per call: one read per DISTINCT prop, however many areas
    name it.
    """
    from app.core.model_store import variant_urls
    from app.core import props as _props

    cache: Dict[str, Dict[str, Any]] = {}
    for area in areas:
        meta = area.get("meta")
        if not isinstance(meta, dict):
            continue
        # BOTH lists a painted shape may grow things from: the scatter over
        # its ground and, on a drawn line, the rows along it (§ A9 addendum
        # 2026-09-09) — one enrichment, one cache, one payload shape.
        entries: List[Any] = []
        scatter = meta.get("scatter")
        if isinstance(scatter, list):
            entries.extend(scatter)
        stroke = meta.get("stroke")
        along = stroke.get("along") if isinstance(stroke, dict) else None
        if isinstance(along, list):
            entries.extend(along)
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            prop_id = _props.prop_id_from_model_url(entry.get("model"))
            if not prop_id:
                continue
            if prop_id not in cache:
                facts = _props.prop_scatter_facts(prop_id)
                base = f"/assets/props/{prop_id}/model"
                maps: List[Dict[str, str]] = []
                for pos, variant in enumerate(
                        _props.active_variant_tiers(prop_id)):
                    idx = int(variant.get("variant") or 0)
                    # The primary omits variant; the route selects its
                    # effective store index before computing the version.
                    maps.append(variant_urls(
                        base if pos == 0 else f"{base}?variant={idx}",
                        variant.get("tiers") or [], version_for_tier=lambda t:
                        _props.model_version(prop_id, t, variant=None if pos == 0 else idx)))
                cache[prop_id] = {
                    "variants": maps,
                    "height": facts.get("height_m", 0.0),
                    "sway_factor": facts.get(
                        "sway_factor", _props.SWAY_FACTOR_DEFAULT),
                    "ground_offset_m": facts.get(
                        "ground_offset_m", _props.GROUND_OFFSET_DEFAULT),
                }
            known = cache[prop_id]
            if known["variants"]:
                entry["variants"] = dict(known["variants"][0])
                # Only a prop that really HAS more than one variant says so: a
                # one-element list beside an identical `variants` map would be
                # the same fact twice in every payload of every world.
                if len(known["variants"]) > 1:
                    entry["model_variants"] = [dict(m) for m in known["variants"]]
            # 0.0 is "no such prop", never "no height authored" — a record
            # always has one (see props.prop_scatter_facts).
            if known["height"] > 0:
                entry["prop_height_m"] = known["height"]
            # The default travels as ABSENCE, exactly as it is stored: sending
            # a 1.0 would make "no factor" and "the full factor" two payload
            # shapes for one and the same behaviour.
            if known["sway_factor"] != _props.SWAY_FACTOR_DEFAULT:
                entry["sway_factor"] = known["sway_factor"]
            # …and the very same law for the ground offset, whose default is
            # 0.0: a prop that stands ON the ground ships no key at all.
            if known["ground_offset_m"] != _props.GROUND_OFFSET_DEFAULT:
                entry["ground_offset_m"] = known["ground_offset_m"]
    return areas


def list_areas() -> List[Dict[str, Any]]:
    """All areas bottom-to-top: z_order, then paint order (rowid = insert
    order, which an update keeps). The LAST entry is drawn on top."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, kind, polygon, z_order, meta FROM terrain_areas "
        "ORDER BY z_order ASC, created_at ASC, rowid ASC").fetchall()
    out = []
    for r in rows:
        try:
            polygon = json.loads(r[2])
            meta = json.loads(r[4] or "{}")
        except (TypeError, ValueError):
            continue
        out.append({"id": r[0], "kind": r[1], "polygon": polygon,
                    "z_order": int(r[3] or 0),
                    "meta": meta if isinstance(meta, dict) else {}})
    return out


def get_area(area_id: str) -> Optional[Dict[str, Any]]:
    """ONE painted area by id, or None — the same shape :func:`list_areas`
    hands out.

    The lookup the AREA HOME needs (spec § E3.2): a home is stored on the
    profile as an id, and everything that asks about it later — the shape, the
    label, the slots — starts here. Deliberately a single-row query rather
    than a scan of :func:`list_areas`: an unknown id is the normal state after
    an area was deleted, and the answer to it costs one index hit.
    """
    wanted = (area_id or "").strip()
    if not wanted:
        return None
    conn = get_connection()
    row = conn.execute(
        "SELECT id, kind, polygon, z_order, meta FROM terrain_areas WHERE id=?",
        (wanted,)).fetchone()
    if not row:
        return None
    try:
        polygon = json.loads(row[2])
        meta = json.loads(row[4] or "{}")
    except (TypeError, ValueError):
        return None
    return {"id": row[0], "kind": row[1], "polygon": polygon,
            "z_order": int(row[3] or 0),
            "meta": meta if isinstance(meta, dict) else {}}


def _note_relief_write() -> None:
    """A painted area may have moved the WORLD HEIGHTFIELD — check, then act.

    An area may carry random small hills of its own (:func:`_sanitize_relief`,
    per AREA since 2026-08-23), and they are baked into the world grid wherever
    it lies (``app/core/heightfield``, § A16.2) — as may a water polygon, which
    carves its bed. So painting is an authoring act on the RELIEF too, and the
    same hook that answers a moved location answers it: ``note_world_write``
    compares the signature of the cached field against the current one and only
    pays for a raster when the ground really moved. Painting a flat, dry area —
    the normal case — costs that comparison and nothing more.
    """
    from app.models.heightfield import note_world_write
    note_world_write()


def settle_water_level(area: Dict[str, Any]) -> Dict[str, Any]:
    """Freeze a WATER area's derived mirror into the stored meta (§ A16.3).

    THE DEFAULT IS A MEDIAN NATURAL HEIGHT ALONG THE RIM, and it is written
    down HERE, at save time, rather than being recomputed on every bake. The
    difference matters: a computed default follows the landscape, so painting a
    hill beside a lake would raise the lake — and a lake that moves when its
    neighbourhood is edited is exactly the kind of hidden coupling this plan
    exists to remove. Once stored it is a number the author owns and can drag.

    WHICH FIELD IS FROZEN FOLLOWS THE PROFILE (W1). Still water settles
    ``water_level``, one number. FLOWING water settles ``water_level_up`` and
    ``water_level_down`` — freezing a river into a single ``water_level`` would
    flatten the very tilt the author asked for the moment they saved. Each end
    is only written when the author left it open; a half-authored river keeps
    its authored end exactly.

    WHAT "FLOWING" MEANS IS THE BAKE'S ANSWER (``heightfield.is_flowing``, W4a),
    not a second reading of the fields here: an area drawn as a line and flowed
    along it (``flow_along``) is a river even without a ``flow_dir_deg``, and
    settling it as one still level would be exactly the flattening this rule
    exists to prevent. Only the two ENDS are frozen — the inner knots of a drawn
    line stay derived, because the line may be redrawn.

    A non-water kind and a world whose height model cannot be built (no DB in a
    smoke run) leave the area untouched: the bake derives the same numbers on
    the fly in that case, so nothing is lost but the stability.

    THE MODEL IS BORROWED WHERE THERE IS ONE (``heightfield.cached_model``,
    2026-08-24). Building one costs the stamp geometry of the WHOLE world, and
    since W5b that includes the stroke profile of every drawn river — up to 256
    knots × 9 cross probes each — so a fresh build per save made one editor
    stroke pay for every OTHER river in the world. The warm model answers the
    same numbers: it is dropped by the very generation counter every authoring
    write bumps (``_note_relief_write`` → ``note_world_write``), and that write
    happens AFTER this function in :func:`save_area`, so what is cached here is
    exactly the pre-save world a fresh read would return. Its footprints do not
    enter the answer either — a water profile is read from ``natural()``, which
    is the height areas plus the micro-relief and knows nothing of plateaus.

    A COLD cache still builds the lean model of before (no footprints): a save
    invalidates two lines later, so a model built here would never be reused,
    and paying for every plot's plateau on top would make the cold path worse
    rather than better.
    """
    from app.core.terrain_types import (effective_catalog, ground_areas,
                                        is_water_kind, water_kind_defaults)
    meta = area.get("meta")
    if not isinstance(meta, dict):
        return area
    kind = str(area.get("kind") or "")
    catalog = effective_catalog()
    if not is_water_kind(kind, catalog):
        return area
    from app.core.heightfield import (build_model, cached_model, is_flowing,
                                      water_meta)
    from app.models import heightfield as store
    parsed = water_meta(area, water_kind_defaults(kind, catalog))
    if not is_flowing(parsed):
        if parsed.level is not None:
            return area
        keys = ("water_level",)
    else:
        keys = tuple(key for key, value in (("water_level_up",
                                             parsed.level_up),
                                            ("water_level_down",
                                             parsed.level_down))
                     if value is None and parsed.level is None)
        if not keys:
            return area
    if len(area.get("polygon") or []) < 3:
        return area
    model = cached_model()
    if model is None:
        model = build_model(store.list_height_areas(), (),
                            ground_areas(list_areas(), catalog),
                            catalog)
    # THE ONE DERIVATION, asked of the bake itself rather than re-spelled here:
    # the profile the model builds IS what the carve will use, so the number
    # frozen into the area is the number the ground already has.
    profile = model.water_profile_for(area.get("polygon"), parsed)
    for key in keys:
        meta[key] = round(profile.level_up if key != "water_level_down"
                          else profile.level_down, 3)
    return area


def _edit_stamp() -> str:
    """``updated_at`` for an area — to the MICROSECOND, deliberately.

    The stamp is not decoration: it is the version token the batch save checks
    an editor's change against (:func:`area_stamps`, ``core.bulk_edit``). At
    the default second resolution two saves inside one second are the same
    string, and a stale write would slip through the concurrency check
    unnoticed — exactly during the burst of edits a batch save produces. The
    same resolution is used by the height areas and the world props for the
    same reason.
    """
    return utc_now_iso("microseconds")


def save_area(raw: Any, must_exist: bool = False) -> Dict[str, Any]:
    """Create (no ``id``) or replace (with ``id``) one area; returns the
    sanitized entry. Raises ValueError when the area is not usable.

    ``must_exist`` is the singular PUT's rule (``core.bulk_edit.GoneError``):
    replace an area that IS stored, and raise instead of creating one. It is
    the WRITE that decides — a plain ``UPDATE`` matching no row — and not a
    lookup before it: between a check and an upsert a DELETE from another
    thread fits, and the upsert would then put the deleted area back under its
    old id. The same reason the batch save checks its stamps in the planner and
    writes in one transaction.
    """
    area = settle_water_level(sanitize_area(raw))
    now = _edit_stamp()
    with transaction() as conn:
        if must_exist:
            cur = conn.execute(
                "UPDATE terrain_areas SET kind=?, polygon=?, z_order=?, "
                "meta=?, updated_at=? WHERE id=?",
                (area["kind"],
                 json.dumps(area["polygon"], ensure_ascii=False),
                 area["z_order"],
                 json.dumps(area["meta"], ensure_ascii=False), now,
                 area["id"]))
            if not cur.rowcount:
                from app.core.bulk_edit import GoneError
                raise GoneError("terrain area")
        else:
            conn.execute(
                "INSERT INTO terrain_areas (id, kind, polygon, z_order, meta, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, "
                "polygon=excluded.polygon, z_order=excluded.z_order, "
                "meta=excluded.meta, updated_at=excluded.updated_at",
                (area["id"], area["kind"],
                 json.dumps(area["polygon"], ensure_ascii=False),
                 area["z_order"],
                 json.dumps(area["meta"], ensure_ascii=False), now, now))
    _bump_terrain_generation()
    _note_relief_write()
    return area


def delete_area(area_id: str) -> bool:
    """Remove one area; False when there was nothing to delete."""
    with transaction() as conn:
        cur = conn.execute("DELETE FROM terrain_areas WHERE id=?",
                           ((area_id or "").strip(),))
        deleted = cur.rowcount > 0
    if deleted:
        _bump_terrain_generation()
        _note_relief_write()
    return deleted


def area_order_identity(area_id: str) -> Optional[Dict[str, Any]]:
    """What places one stored area in the paint order beside its row:
    ``{created_at, updated_at, rowid, tie_before, tie_after}``
    (``list_areas`` sorts by z_order, created_at, rowid; ``updated_at`` is
    the batch save's version token; ``tie_before`` / ``tie_after`` are the
    ids of the areas sharing its z_order and created_at that sort before /
    after it — :func:`_order_tie` checks the restored place against them),
    or None. Read by the world-dev delete so its undo can put the area back
    exactly where it was (:func:`restore_area`)."""
    conn = get_connection()
    aid = (area_id or "").strip()
    row = conn.execute(
        "SELECT created_at, updated_at, rowid, z_order FROM terrain_areas WHERE id=?",
        (aid,)).fetchone()
    if row is None:
        return None
    return _with_ties(conn, "terrain_areas", aid, row[0], row[1], row[2], row[3])


def _with_ties(conn, table: str, area_id: str, created: Any, updated: Any,
               rowid: Any, z_order: Optional[int]) -> Dict[str, Any]:
    """The order identity of one stored area (see :func:`area_order_identity`):
    its stamps and rowid plus the ids of its tie siblings on either side.
    ``z_order`` None = a table without z_order (height areas)."""
    sql = f"SELECT id, rowid FROM {table} WHERE created_at=? AND id<>?"
    args: list = [created, area_id]
    if z_order is not None:
        sql += " AND z_order=?"
        args.append(z_order)
    sibs = sorted((int(r[1]), str(r[0])) for r in conn.execute(sql, args).fetchall())
    return {"created_at": str(created or ""), "updated_at": str(updated or ""),
            "rowid": int(rowid),
            "tie_before": [s for r, s in sibs if r < int(rowid)],
            "tie_after": [s for r, s in sibs if r > int(rowid)]}


def order_tie_rule(siblings: List[tuple], identity: Dict[str, Any],
                   new_rowid: int) -> bool:
    """True when an area re-inserted under ``new_rowid`` does NOT sit where it
    sat among the areas it ties with. ``siblings`` = ``(id, rowid)`` of every
    area present now with its created_at (and z_order where the table sorts
    by it). A sibling journalled in ``identity["tie_before"]`` must sort
    before it (a smaller rowid), one in ``tie_after`` after it — on the
    free-rowid branch too: a sibling re-created meanwhile under a fresh
    rowid swaps sides with an area that gets its old rowid back. A sibling
    of unknown side (an identity without the lists, or one stored after the
    delete) counts when its rowid lies in [old, new): it sorted after before
    and sorts before now (the one at exactly the old rowid took it); with
    the old rowid free, old == new and it keeps its side. An old rowid that
    is not an int counts every unknown sibling below the new one. Shared by
    :func:`_order_tie` and the world-dev discard preview (its ``_OrderSim``)."""
    old = identity.get("rowid") if isinstance(identity, dict) else None
    low = old if isinstance(old, int) else -(1 << 62)
    before = set((identity or {}).get("tie_before") or []) if isinstance(identity, dict) else set()
    after = set((identity or {}).get("tie_after") or []) if isinstance(identity, dict) else set()
    for sid, srow in siblings:
        if sid in before:
            if srow > new_rowid:
                return True
        elif sid in after:
            if srow < new_rowid:
                return True
        elif low <= srow < new_rowid:
            return True
    return False


def _order_tie(conn, table: str, z_order: Optional[int], created: str,
               area_id: str, identity: Dict[str, Any], new_rowid: int) -> bool:
    """:func:`order_tie_rule` against the rows stored now (the area itself
    already inserted under ``new_rowid``). Shared with
    ``heightfield.restore_height_area`` (``z_order`` None: no z_order)."""
    sql = f"SELECT id, rowid FROM {table} WHERE created_at=? AND id<>?"
    args: list = [created, area_id]
    if z_order is not None:
        sql += " AND z_order=?"
        args.append(z_order)
    sibs = [(str(r[0]), int(r[1])) for r in conn.execute(sql, args).fetchall()]
    return order_tie_rule(sibs, identity, new_rowid)


def area_order_rows() -> List[Dict[str, Any]]:
    """``{id, rowid, created_at, z_order}`` of every stored area — the
    paint-order identities the world-dev discard preview simulates its
    re-creations against (:func:`restore_area` decides the same way)."""
    return [{"id": r[0], "rowid": int(r[1]), "created_at": str(r[2] or ""),
             "z_order": int(r[3] or 0)}
            for r in get_connection().execute(
                "SELECT id, rowid, created_at, z_order FROM terrain_areas").fetchall()]


def restore_area(raw: Any, identity: Dict[str, Any]) -> tuple:
    """Re-insert a DELETED area with the order identity it had
    (:func:`area_order_identity`): its original created_at / updated_at and,
    while it is still free, its rowid — so it lands at its old place in the
    paint order instead of on top of its z_order tier (save_area stamps
    "now"). The world-dev undo's writer for a deleted area.

    Returns ``(area, exact_order)``: ``exact_order`` is False when the
    relative order among the areas sharing its z_order and created_at
    changed — a journalled tie sibling now on the other side, or one of
    unknown side between the old and the new rowid (:func:`order_tie_rule`,
    checked on both branches). Raises ValueError for
    an unusable area and sqlite3.IntegrityError when the id is stored."""
    area = settle_water_level(sanitize_area(raw))
    created = str(identity.get("created_at") or "") or _edit_stamp()
    updated = str(identity.get("updated_at") or "") or created
    rowid = identity.get("rowid")
    values = (area["id"], area["kind"],
              json.dumps(area["polygon"], ensure_ascii=False), area["z_order"],
              json.dumps(area["meta"], ensure_ascii=False), created, updated)
    with transaction() as conn:
        free = isinstance(rowid, int) and conn.execute(
            "SELECT 1 FROM terrain_areas WHERE rowid=?", (rowid,)).fetchone() is None
        if free:
            conn.execute(
                "INSERT INTO terrain_areas (rowid, id, kind, polygon, z_order, meta, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (rowid,) + values)
            new_rowid = rowid
        else:
            new_rowid = conn.execute(
                "INSERT INTO terrain_areas (id, kind, polygon, z_order, meta, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)", values).lastrowid
        tie = _order_tie(conn, "terrain_areas", area["z_order"], created,
                         area["id"], identity, new_rowid)
    _bump_terrain_generation()
    _note_relief_write()
    return area, not tie


#: The scatter turn modes a stored area may still carry from before
#: 2026-09-10. They are read NOWHERE else — the sanitizer refuses both — and
#: the migration below is the only place the strings are allowed to appear.
_RETIRED_YAW_MODES = ("fixed", "quarter")


def _migrate_scatter_yaw_meta(meta: Any) -> tuple:
    """Rewrite the retired scatter yaw modes of ONE area's meta IN PLACE;
    returns ``(meta, changed)``.

    Pure, and split out for exactly the reason
    ``models.world.rewrite_building_types`` is: the DB walk below and the
    smoke check call the same rule, so what the migration does is verified
    without a world DB. ``fixed`` and ``quarter`` both become ``aligned`` and
    ``yaw_deg`` is untouched — a ``fixed`` row asked for "this angle", which
    is what ``aligned`` gives it against the area axis, and a ``quarter`` row
    loses its random 90° steps, which is the point of the retirement.
    """
    if not isinstance(meta, dict):
        return meta, False
    entries = meta.get("scatter")
    if not isinstance(entries, list):
        return meta, False
    changed = False
    for entry in entries:
        if isinstance(entry, dict) \
                and entry.get("yaw_mode") in _RETIRED_YAW_MODES:
            entry["yaw_mode"] = "aligned"
            changed = True
    return meta, changed


def migrate_scatter_yaw_mode_once() -> int:
    """Turn every stored ``fixed`` / ``quarter`` scatter yaw mode into
    ``aligned``, once, on boot (plan-scatter-erweiterung.md, 2026-09-10).

    There is no compatibility reader for the old pair anywhere — an area that
    kept one would simply lose its turn on the next save — so the stored data
    is moved instead. Idempotent by construction: afterwards nothing matches
    any more, which is why it needs no marker and may run on every boot. Only
    CHANGED rows are written. Returns the number of areas rewritten.
    """
    rows = get_connection().execute(
        "SELECT id, meta FROM terrain_areas").fetchall()
    pending = []
    for row in rows:
        try:
            meta = json.loads(row[1] or "{}")
        except (TypeError, ValueError):
            # A row whose meta is not JSON carries no scatter this migration
            # could rewrite; it is the readers' problem, not the migration's.
            continue
        meta, changed = _migrate_scatter_yaw_meta(meta)
        if changed:
            pending.append((json.dumps(meta, ensure_ascii=False), row[0]))
    if pending:
        with transaction() as conn:
            conn.executemany(
                "UPDATE terrain_areas SET meta=? WHERE id=?", pending)
        _bump_terrain_generation()
        logger.info("Scatter yaw modes migrated to 'aligned': %d areas",
                    len(pending))
    return len(pending)


def area_stamps() -> Dict[str, str]:
    """``{id: updated_at}`` of every stored area — the VERSION TOKENS the batch
    save checks against (``core.bulk_edit``).

    Deliberately not part of :func:`list_areas`, and therefore not part of
    :func:`terrain_sig`: a re-save that changes nothing about the painted world
    moves this stamp, and a signature that moved with it would re-bake every
    client's ground for a shape that is exactly where it was.
    """
    conn = get_connection()
    return {r[0]: str(r[1] or "")
            for r in conn.execute(
                "SELECT id, updated_at FROM terrain_areas").fetchall()}


def save_areas_bulk(upserts: Any, deletes: Any) -> Dict[str, Any]:
    """Write a WHOLE map edit — many areas, one transaction, one invalidation.

    This is the batch half of :func:`save_area` and :func:`delete_area`, and
    everything it does differently is about the three costs those two pay PER
    OBJECT (plan ``plan-map-save-batch.md``):

    * ONE TRANSACTION for every upsert and every delete, so a batch either
      lands or does not.
    * ONE ``_note_relief_write`` at the end instead of one per area — that hook
      re-rasters the world heightfield and moves the signature every client
      polls, which is the whole reason painting used to stutter.
    * ONE WARM WATER MODEL: :func:`settle_water_level` borrows
      ``heightfield.cached_model()``, and nothing here invalidates it until the
      writes are through — so five painted lakes settle against one model
      instead of building five.

    The sanitizer is the singular one, called verbatim; refusals are per object
    and never fail the request (see ``core.bulk_edit``). Returns
    ``{"saved": [{"temp_id", "area"}], "deleted": [id], "rejected": [...]}``.
    """
    from app.core.bulk_edit import plan_batch
    prepared, delete_ids, rejected = plan_batch(
        upserts, deletes, area_stamps(),
        lambda raw: settle_water_level(sanitize_area(raw)))
    now = _edit_stamp()
    saved: List[Dict[str, Any]] = []
    changed = 0
    with transaction() as conn:
        for area_id in delete_ids:
            cur = conn.execute("DELETE FROM terrain_areas WHERE id=?",
                               (area_id,))
            changed += int(cur.rowcount or 0)
        for entry in prepared:
            area = entry["obj"]
            conn.execute(
                "INSERT INTO terrain_areas (id, kind, polygon, z_order, meta, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, "
                "polygon=excluded.polygon, z_order=excluded.z_order, "
                "meta=excluded.meta, updated_at=excluded.updated_at",
                (area["id"], area["kind"],
                 json.dumps(area["polygon"], ensure_ascii=False),
                 area["z_order"],
                 json.dumps(area["meta"], ensure_ascii=False), now, now))
            changed += 1
            saved.append({"temp_id": entry["temp_id"], "area": area})
    # An empty batch — or one whose deletes were all already gone — moves
    # nothing, and then the signature must not move either.
    if changed:
        _bump_terrain_generation()
        _note_relief_write()
    return {"saved": saved, "deleted": delete_ids, "rejected": rejected}


def _terrain_sig_key():
    """Capture every cache dependency before reading signature inputs."""
    from app.core.db import get_db_path
    from app.core.terrain_layers import LAYER_CUT_VERSION
    from app.core.terrain_types import types_generation, types_json_stat
    from app.core.scene_recipe import prop_lib_token, season_token
    from app.core.walk_blockers import walk_bounds_generation
    from app.models.scenery import scenery_generation
    from app.models.world import world_generation
    from app.models.world_props import world_props_generation
    return (LAYER_CUT_VERSION, str(get_db_path()), terrain_generation(),
            types_generation(), world_props_generation(), world_generation(),
            walk_bounds_generation(),
            prop_lib_token(), types_json_stat(), season_token(), scenery_generation())


def _blocker_key_from_sig_key(key):
    """Project a pre-read ``_terrain_sig_key`` tuple onto ``walk_blockers._snapshot_key``."""
    return (key[1], key[4], key[2], key[3], key[8], key[6], key[7], key[9], key[10])


def areas_key():
    """The painted areas' dependency key, read WITHOUT reading any area.

    The very key ``terrain_sig`` caches under: a caller that captures it
    BEFORE its own ``list_areas()`` read may hand those areas to
    ``terrain_sig(areas=…, areas_key=…)``."""
    return _terrain_sig_key()


def areas_snapshot():
    """Return the pre-read dependency key together with the selected areas."""
    key = _terrain_sig_key()
    return key, list_areas()


def terrain_sig(*, areas=None, areas_key=None) -> str:
    """Cached signature; supplied areas require their pre-read dependency key."""
    global _sig_cache
    key = _terrain_sig_key()
    with _sig_lock:
        if _sig_cache[0] == key:
            return _sig_cache[1]
        # Unversioned or stale caller snapshots cannot populate this key.
        # with_scatter_props enriches IN PLACE: a caller's areas (possibly a
        # shared cached block) are copied before they are hashed.
        valid_areas = areas is not None and areas_key == key
        value = _terrain_sig(
            areas=copy.deepcopy(areas) if valid_areas else None,
            areas_snap_key=_blocker_key_from_sig_key(key) if valid_areas else None,
        )
        _sig_cache = (key, value)
        return value


def _terrain_sig(*, areas=None, areas_snap_key=None) -> str:
    """10-char signature over areas + the EFFECTIVE type catalog — bumps
    whenever the painted world changes, so polling clients know when to
    refetch (and the nav-grid cache key inherits it).

    The effective catalog, not the world rows alone (round 2 of the E8
    acceptance): the shared seed ``shared/terrain/types.json`` is half the
    answer every consumer gets, so a seed edit that changes a passability, a
    speed factor or a movement type has to reach a running client and a
    running router the same way a world row does. It used to sit outside the
    signature, which meant a seed change was invisible until a restart while
    ``GET /play/terrain`` already served the new numbers under the old
    ``sig``.

    AND THE CUT CODE (``terrain_layers.LAYER_CUT_VERSION``): the masks a client
    draws are a function of the cut code as much as of the polygons, and this
    is the signature the worldmap poll carries — bumping the constant has to
    reach a running client, not only the mask caches inside this process.
    """
    from app.core import walk_blockers
    from app.core.terrain_layers import LAYER_CUT_VERSION
    from app.core.terrain_types import effective_catalog
    from app.models.world_props import prop_boxes
    # The ENRICHED block, not the stored rows (2026-08-20, same doctrine as
    # the seed catalog above and the same fix world_props_sig applied): the
    # scatter enrichment (variant tier maps, prop heights) is half of what a
    # client consumes, and a prop gaining a variant or a low mesh has to
    # reach a running client the same way a painted row does. Hashing the
    # stored rows alone kept the old sig while /play/terrain already served
    # the new maps.
    #
    # AND THE PLACED PROPS' BOXES (2026-08-23), by the very same doctrine:
    # ``/play/terrain`` serves them (§ A9b) and the scatter is sampled around
    # them, so moving a bench one metre has to reach a running client — this
    # is the signature its ground hangs on, and nothing else in the poll
    # covers a world prop's geometry.
    #
    # AND THE WALK BLOCKERS (Harte Grenzen B2, 2026-12-17): ``/play/terrain``
    # delivers ``blockers`` (``boxes``, ``barriers``, ``walk_bounds``, § A1.5 /
    # § A9b). Clients refetch their terrain payload whenever ``terrain_sig``
    # moves, and the nav-grid cache key inherits ``terrain_sig`` — so flipping
    # a prop's ``blocks`` flag, toggling ``applies_inside_places`` or editing
    # ``walk_bounds`` reaches every running client and invalidates cached
    # routes through this one signature.
    if areas is None:
        areas_snap_key = walk_blockers._snapshot_key()
        raw_areas = list_areas()
    else:
        raw_areas = areas
    blockers = walk_blockers.payload_block(areas=raw_areas,
                                           areas_key=areas_snap_key)
    basis = json.dumps({"code_version": LAYER_CUT_VERSION,
                        "areas": with_scatter_props(raw_areas),
                        "prop_boxes": prop_boxes(),
                        "blockers": blockers,
                        "types": effective_catalog()},
                       sort_keys=True, default=str)
    return hashlib.md5(basis.encode()).hexdigest()[:10]
