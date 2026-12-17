"""Point queries against the painted terrain (Seamless World, E1).

Answers "what ground is at (x, z)", "can one walk there" and "how fast"
from the painted areas + the terrain-type catalog. Every caller may pass
pre-fetched areas/catalog (hot loops fetch ONCE per request); without
them the current world state is read.

The default ground of the unpainted world is the ``game.default_terrain_kind``
config value ("grass" unless configured) — the world is walkable by
default, painting is the exception (design decision: Standard-Boden).

ONE READING PER POINT. :func:`entry_at` is the GROUND reading (which material
lies at the point, together with its effective catalog entry);
:func:`walk_entry_at` is the WALK reading, which :func:`passability_at` and
:func:`speed_at` share. A second loop somewhere else is how two answers about
one square metre start to drift.

THE OVERLAY RULE LIVES HERE AND NOWHERE ELSE (Harte Grenzen B2, § A9):
a terrain kind with ``meta.overlay: True`` alters ONLY walk passability and
pace, never the ground material beneath it. At any point ``(x, z)``:

* the **ground kind** (:func:`kind_at`, :func:`entry_at`) is the topmost
  containing area whose kind is NOT an overlay, or the world's default kind;
* the **walk kind** (:func:`walk_entry_at`, :func:`passability_at`,
  :func:`speed_at`) is the topmost containing OVERLAY area whenever at least one
  overlay contains the point — even if a ground area was painted at a higher
  ``z_order`` — and otherwise the ground kind.

THE PACE RULE LIVES HERE AND NOWHERE ELSE (finding 3 of the E8 acceptance,
2026-08-13) — :func:`effective_speed_factor`, and HOW FAR IT REACHES is
:func:`ground_scope` (user decision 2026-08-13, round 2). Passability is a
WILDERNESS question (the footprint of a place replaces the ground for the
"may I stand here"); the PACE reaches further, but not everywhere: painted
water slows a walker down out in the open and inside an OPEN place (an area
location, an outdoor room), while a building and a normal interior bring
their own floor and stay neutral. The client mirrors both functions in
the browser scene's ``walk`` (``groundScope`` / ``terrainPace``).
"""

import math
from typing import Any, Collection, Dict, FrozenSet, List, Optional, Sequence, Tuple

from app.core.log import get_logger
from app.core.world_geometry import point_in_polygon

logger = get_logger(__name__)

FALLBACK_KIND = "grass"

# The catalog entry of a kind the catalog does not know (area painted, type
# deleted afterwards): walkable at normal speed, no animation. A hole in the
# catalog must never strand a character.
FALLBACK_ENTRY: Dict[str, Any] = {"passable": True, "speed_factor": 1.0,
                                  "meta": {}}

# Lower clamp on the pace factor. A terrain type may be configured passable
# with factor 0, and a rescued start may sit on impassable ground — neither
# may produce an infinite travel time. It is a COST clamp, which is why the
# client's mirror clamps higher (0.25 there: a walking lead below a quarter of
# its length is swallowed by the stall detector).
MIN_SPEED_FACTOR = 0.1

# The pace INSIDE a footprint whose ground carries no pace at all (factor 0).
# Not the world's default terrain: what is inside a location is a floor, not
# another patch of world.
NEUTRAL_SPEED_FACTOR = 1.0

# HOW FAR THE TERRAIN RULE REACHES — the three places a walking figure can be
# (user decision 2026-08-13, round 2 of the E8 acceptance). The words are the
# contract, not the implementation: the client uses the same three
# (the browser scene's ``walk.GroundScope``).
#: Out between the places — no footprint over the point.
SCOPE_WILDERNESS = "wilderness"
#: Inside an OPEN place: the footprint of an area location, or an outdoor
#: room (``always_visible``, § A5). The sky is over it and the painted ground
#: under it is the ground one really walks.
SCOPE_OPEN = "open"
#: Inside a BUILT place: a building footprint, or a normal interior room. The
#: place brings its own floor, so the painted ground has nothing to say.
SCOPE_BUILT = "built"


def _config_default_kind() -> str:
    """The configured default ground — one config read per call.

    Private so :func:`kind_at` can keep a parameter named ``default_kind``
    without shadowing the public function of the same name.
    """
    from app.core import config
    return str(config.get("game.default_terrain_kind", FALLBACK_KIND)
               or FALLBACK_KIND)


def default_kind() -> str:
    return _config_default_kind()


#: Side of one bucket of :class:`AreaIndex`, metres. Big enough that a
#: painted area spans only a handful of buckets, small enough that a bucket in
#: a busy part of the world lists a few areas rather than all of them.
AREA_BUCKET_M = 64.0


class AreaIndex:
    """The painted areas prepared ONCE for many point queries.

    :func:`kind_at` over the raw list parses every polygon and runs the ray
    cast over every area for every point — about 1.7 ms per point on a world
    with 88 areas and 7.6k vertices (measured 2026-11-25), which is what made a
    long route spend minutes inside the terrain lookup. The index answers the
    SAME question with the same rule:

    * each polygon is parsed once, exactly as :func:`point_in_polygon` parses
      it (a malformed point makes that area contain nothing, fewer than three
      points likewise);
    * its axis-aligned box is kept, and a point outside the box is rejected
      without the ray cast. That is exact, not an approximation: the ray cast
      counts an edge only when the point's z lies in the edge's half-open z
      span, so a point above or below the box meets no edge, and a point left
      of the box meets every straddling edge — an even number for a closed
      ring — while a point right of it meets none;
    * the boxes are bucketed on a :data:`AREA_BUCKET_M` grid, each bucket
      listing its areas in PAINT ORDER, so "the last containing area wins"
      reads the same as over the whole list.

    ``overlay_kinds`` defaults to the EMPTY set and loads neither the DB nor
    the catalog (so the route worker's ``AreaIndex(self.areas)`` stays
    completely DB-free and preserves pre-overlay behaviour until given a set).
    When ``overlay_kinds`` is non-empty, :meth:`kind_at` skips overlay areas
    and :meth:`walk_kind_at` applies the overlay rule.
    """

    __slots__ = ("_areas", "_buckets", "_wide", "_overlay_kinds")

    def __init__(
        self,
        areas: Sequence[Dict[str, Any]],
        overlay_kinds: Collection[str] = frozenset(),
    ):
        self._overlay_kinds: FrozenSet[str] = frozenset(overlay_kinds)
        prepared: List[Tuple[str, Tuple[float, float, float, float],
                             Tuple[Tuple[float, float], ...]]] = []
        for area in areas or []:
            pts: List[Tuple[float, float]] = []
            ok = True
            for pt in (area.get("polygon") or []):
                try:
                    pts.append((float(pt[0]), float(pt[1])))
                except (TypeError, ValueError, IndexError):
                    ok = False
                    break
            if not ok or len(pts) < 3:
                continue
            xs = [p[0] for p in pts]
            zs = [p[1] for p in pts]
            if not all(math.isfinite(v) for v in xs + zs):
                # A NaN/inf vertex: keep the area but without the box reject —
                # the ray cast decides, exactly as it does on the raw list.
                box = (-math.inf, -math.inf, math.inf, math.inf)
            else:
                box = (min(xs), min(zs), max(xs), max(zs))
            prepared.append((str(area.get("kind") or ""), box, tuple(pts)))
        self._areas = prepared
        self._buckets = {}
        self._wide = []
        for idx, (_kind, box, _pts) in enumerate(prepared):
            if not all(math.isfinite(v) for v in box):
                self._wide.append(idx)
                continue
            i0, j0 = _bucket_of(box[0], box[1])
            i1, j1 = _bucket_of(box[2], box[3])
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    self._buckets.setdefault((i, j), []).append(idx)

    def kind_at(self, x: float, z: float) -> str:
        """The kind of the topmost non-overlay area containing (x, z), or ""."""
        cands = self._buckets.get(_bucket_of(x, z), ())
        if self._wide:
            cands = sorted(set(cands) | set(self._wide))
        hit = ""
        areas = self._areas
        overlays = self._overlay_kinds
        for idx in cands:
            kind, box, pts = areas[idx]
            if kind in overlays:
                continue
            if x < box[0] or x > box[2] or z < box[1] or z > box[3]:
                continue
            if _ray_cast(x, z, pts):
                hit = kind
        return hit

    def walk_kind_at(self, x: float, z: float) -> str:
        """Topmost containing overlay kind at (x, z), else :meth:`kind_at`."""
        overlays = self._overlay_kinds
        if not overlays:
            return self.kind_at(x, z)
        cands = self._buckets.get(_bucket_of(x, z), ())
        if self._wide:
            cands = sorted(set(cands) | set(self._wide))
        ground_hit = ""
        overlay_hit = ""
        areas = self._areas
        for idx in cands:
            kind, box, pts = areas[idx]
            if x < box[0] or x > box[2] or z < box[1] or z > box[3]:
                continue
            if _ray_cast(x, z, pts):
                if kind in overlays:
                    overlay_hit = kind
                else:
                    ground_hit = kind
        return overlay_hit if overlay_hit else ground_hit


def _bucket_of(x: float, z: float) -> Tuple[int, int]:
    return (int(math.floor(x / AREA_BUCKET_M)),
            int(math.floor(z / AREA_BUCKET_M)))


def _ray_cast(x: float, z: float,
              pts: Tuple[Tuple[float, float], ...]) -> bool:
    """The loop of :func:`world_geometry.point_in_polygon` on parsed points —
    the same arithmetic in the same order, so the same answer bit for bit."""
    inside = False
    xj, zj = pts[-1]
    for xi, zi in pts:
        if (zi > z) != (zj > z):
            cross_x = (xj - xi) * (z - zi) / (zj - zi) + xi
            if x < cross_x:
                inside = not inside
        xj, zj = xi, zi
    return inside


def kind_at(x: float, z: float,
            areas: Optional[List[Dict[str, Any]]] = None,
            default_kind: Optional[str] = None,
            index: Optional[AreaIndex] = None,
            catalog: Optional[Dict[str, Dict[str, Any]]] = None) -> str:
    """Ground terrain kind at a world point — topmost non-overlay area wins.

    ``list_areas()`` returns ascending z_order/paint order, so the LAST
    containing non-overlay entry is the topmost ground.

    ``default_kind`` is the answer for a point no ground area covers. Hot loops
    (nav grid) prefetch it ONCE and pass it in; ``None`` reads it from the
    config as before. When ``index`` is passed, it answers directly and neither
    ``areas`` nor ``catalog`` is loaded; without ``index``, overlay kinds are
    derived from ``catalog`` (defaulting to ``effective_catalog()``).
    """
    if index is not None:
        return index.kind_at(x, z) or default_kind or _config_default_kind()
    if areas is None:
        from app.models.terrain import list_areas
        areas = list_areas()
    from app.core.terrain_types import effective_catalog, overlay_kinds_of
    if catalog is None:
        catalog = effective_catalog()
    overlays = overlay_kinds_of(catalog)
    hit = ""
    for area in areas:
        kind = area.get("kind") or ""
        if kind in overlays:
            continue
        if point_in_polygon(x, z, area.get("polygon")):
            hit = kind
    return hit or default_kind or _config_default_kind()


def entry_at(x: float, z: float,
             areas: Optional[List[Dict[str, Any]]] = None,
             catalog: Optional[Dict[str, Dict[str, Any]]] = None,
             default_kind: Optional[str] = None,
             index: Optional[AreaIndex] = None) -> Tuple[str, Dict[str, Any]]:
    """(ground kind, effective catalog entry) at a world point — ONE reading.

    A kind missing from the catalog (area painted, type deleted later)
    degrades to :data:`FALLBACK_ENTRY`: walkable at normal speed, so a
    catalog hole never strands a character. ``default_kind`` is passed
    through to :func:`kind_at` for callers that prefetched it.
    """
    if catalog is None:
        from app.core.terrain_types import effective_catalog
        catalog = effective_catalog()
    kind = kind_at(x, z, areas=areas, default_kind=default_kind,
                   index=index, catalog=catalog)
    entry = catalog.get(kind)
    if entry is None:
        logger.warning("terrain kind %r has no catalog entry — treating "
                       "as walkable", kind)
        return kind, dict(FALLBACK_ENTRY)
    return kind, entry


def walk_entry_at(x: float, z: float,
                  areas: Optional[List[Dict[str, Any]]] = None,
                  catalog: Optional[Dict[str, Dict[str, Any]]] = None,
                  default_kind: Optional[str] = None,
                  index: Optional[AreaIndex] = None
                  ) -> Tuple[str, Dict[str, Any]]:
    """(walk kind, effective catalog entry) at a world point — ONE walk reading.

    Applies the overlay rule (§ A9): when at least one overlay area contains
    ``(x, z)``, the topmost containing overlay decides regardless of whether a
    ground area was painted above it; otherwise the ground kind decides. When
    ``index`` is supplied, :meth:`AreaIndex.walk_kind_at` answers without
    loading ``areas`` or re-deriving overlay kinds. Missing catalog entries
    degrade to :data:`FALLBACK_ENTRY` identically to :func:`entry_at`.
    """
    if catalog is None:
        from app.core.terrain_types import effective_catalog
        catalog = effective_catalog()
    if index is not None:
        kind = (index.walk_kind_at(x, z)
                or default_kind or _config_default_kind())
    else:
        if areas is None:
            from app.models.terrain import list_areas
            areas = list_areas()
        from app.core.terrain_types import overlay_kinds_of
        overlays = overlay_kinds_of(catalog)
        ground_hit = ""
        overlay_hit = ""
        for area in areas:
            if point_in_polygon(x, z, area.get("polygon")):
                akind = area.get("kind") or ""
                if akind in overlays:
                    overlay_hit = akind
                else:
                    ground_hit = akind
        hit = overlay_hit if overlay_hit else ground_hit
        kind = hit or default_kind or _config_default_kind()
    entry = catalog.get(kind)
    if entry is None:
        logger.warning("terrain kind %r has no catalog entry — treating "
                       "as walkable", kind)
        return kind, dict(FALLBACK_ENTRY)
    return kind, entry


def passability_at(x: float, z: float,
                   areas: Optional[List[Dict[str, Any]]] = None,
                   catalog: Optional[Dict[str, Dict[str, Any]]] = None,
                   default_kind: Optional[str] = None,
                   index: Optional[AreaIndex] = None) -> Tuple[bool, float]:
    """(passable, RAW speed_factor) at a world point via :func:`walk_entry_at`.

    The factor is the catalog's own, unclamped and without the footprint
    rule — callers that need the PACE ask :func:`speed_at` or hand this
    number to :func:`effective_speed_factor`.
    """
    _kind, entry = walk_entry_at(x, z, areas=areas, catalog=catalog,
                                 default_kind=default_kind, index=index)
    return bool(entry.get("passable", True)), float(
        entry.get("speed_factor", 1.0))


def ground_scope(place_is_area: Optional[bool],
                 room_is_outdoor: Optional[bool]) -> str:
    """HOW FAR THE TERRAIN RULE REACHES at a point — the one place it exists.

    User decision 2026-08-13 (round 2 of the E8 acceptance), read
    MOST-SPECIFIC-FIRST, which is why both arguments are three-valued:

    * ``room_is_outdoor`` is ``None`` when the point lies in no room at all;
      otherwise a room ANSWERS for the point, and then only an outdoor room
      (``always_visible``, § A5) leaves the ground its say. A normal interior
      has a floor.
    * ``place_is_area`` is ``None`` when no placed footprint covers the point
      — the wilderness, where the terrain always counts. Otherwise only an
      AREA location (``world_geometry.is_area_location``) is open ground; a
      building footprint is a plate.

    So a terrace of a house wades through painted water while the house
    itself does not, and a hut inside a village square is dry while the
    square around it is not. Both arguments are the caller's LOOKUP — what
    is derivable is the rule, and only the rule lives here. The client twin
    is the browser scene's ``walk.groundScope``.
    """
    if room_is_outdoor is not None:
        return SCOPE_OPEN if room_is_outdoor else SCOPE_BUILT
    if place_is_area is not None:
        return SCOPE_OPEN if place_is_area else SCOPE_BUILT
    return SCOPE_WILDERNESS


def effective_speed_factor(factor: float, scope: str) -> float:
    """THE PACE RULE (finding 3, 2026-08-13) — the one place it exists.

    The topmost terrain's ``speed_factor`` counts wherever the sky is over
    the walker: out in the wilderness, and inside an OPEN place — an area
    location's footprint or an outdoor room. A village painted onto a lake
    is waded through, and painting the ground of a place is how one says so.
    Three cases, in this order:

    * :data:`SCOPE_BUILT` — a building footprint or a normal interior room
      brings its OWN floor (user decision 2026-08-13, round 2). The painted
      ground under it says nothing at all: the neutral
      :data:`NEUTRAL_SPEED_FACTOR`, whatever the catalog holds.
    * ``factor <= 0`` inside an OPEN place is the second neutral case — a
      factor of 0 says "this was never meant to be walked" (rock), not "one
      metre costs forever", and a place put down on it declares it walkable.
    * everything else is clamped up to :data:`MIN_SPEED_FACTOR`, so no
      sample can make a route infinitely expensive.

    ``scope`` is :func:`ground_scope` read at the point — the caller's
    lookup, never re-derived here.
    """
    if scope == SCOPE_BUILT:
        return NEUTRAL_SPEED_FACTOR
    if scope == SCOPE_OPEN and factor <= 0.0:
        return NEUTRAL_SPEED_FACTOR
    return max(factor, MIN_SPEED_FACTOR)


def speed_at(x: float, z: float, *, scope: str,
             areas: Optional[List[Dict[str, Any]]] = None,
             catalog: Optional[Dict[str, Dict[str, Any]]] = None,
             default_kind: Optional[str] = None) -> float:
    """The effective pace factor at a world point — :func:`walk_entry_at` read
    through :func:`effective_speed_factor`."""
    _kind, entry = walk_entry_at(x, z, areas=areas, catalog=catalog,
                                 default_kind=default_kind)
    return effective_speed_factor(float(entry.get("speed_factor", 1.0)), scope)
