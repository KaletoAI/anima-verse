"""Nav grid: A* over the painted metre world + string-pulling (E3).

Turns two world points into a walkable METRE POLYLINE. The grid used to
find it is an INTERNAL implementation detail — it never appears in a
payload, in the 3D contract or on a character profile. Callers see
metres: ``route()`` hands back waypoints, ``segment_costs()`` hands back
game-seconds per segment at 1 m/s, and the travel engine bakes those into
a journey.

The model in one paragraph: the world is rastered into ``NAV_CELL_M``
squares anchored at the origin (cell ``i`` covers ``[i*c, (i+1)*c)``, its
centre is ``(i + 0.5) * c``). A cell is blocked when a placed location
BOUNDARY that is FOREIGN to this route overlaps it (contract v6 "Gebiete":
that outline is a polygon, a square only when nobody drew one) — the places
containing the start or the goal are exempt, otherwise nobody could ever
leave or enter a building — or when the terrain AT ITS CENTRE is impassable
AND that centre lies out in the WILDERNESS (the place wins, decision
2026-08-13: painted ground judges PASSABILITY between the places, never the
inside of one — see :meth:`_Search.blocked`), or when the GROUND UNDER IT IS
TOO STEEP to stand on (E8 task 4, the walking rule of § A15 no. 9 measured as
the slope at the cell centre — :meth:`_Search.too_steep`; that one steps back
only inside a place that LEVELS its ground, since flattening became opt-in).
A* walks the 8 neighbours (no corner-cutting: a diagonal needs both
orthogonals free), paying ``distance / speed_factor`` for every step PLUS
``SLOPE_COST_S_PER_M`` per metre of climb, and the resulting cell chain is
pulled straight again by a line-of-sight pass so the journey follows the
terrain instead of the raster.

THE PACE, unlike the passability, follows the ground into a place — but only
into an OPEN one (finding 3 of the E8 acceptance, 2026-08-13, reach decided
2026-08-13 round 2): a route through a village on a lake wades at the water's
factor, a route through a HALL on the same lake walks the hall's floor at the
neutral 1.0. The rules are ``terrain_query.ground_scope`` and
``terrain_query.effective_speed_factor`` — this file only supplies the lookup
(:func:`_region_scope`, :meth:`_Search.factor`, :func:`_segment_cost`).
A route never walks a room's interior, so the ROOM half of ``ground_scope``
is always ``None`` here; it is the 3D client that has rooms under its feet.

Performance discipline (E1 review lesson): the terrain areas, the type
catalog and the placed boundaries are read ONCE into a :class:`NavContext`
and every cell sample runs against that prefetched data — never a DB or
config round trip per cell, and never a re-derivation of an outline the
context already holds in world metres (:class:`Region`). The context is cached
on the terrain and relief signatures plus a placement hash, so it survives
every route that does not change the world; :func:`invalidate_nav_cache` drops
it. The HEIGHT
of a cell is the one thing not carried in the context since v2 (2026-08-14):
it comes from ``heightfield.world_height``, i.e. the world's 2 m tiles, which
keep their own per-generation cache of exactly the same shape — the inputs are
read once per authoring write, a tile is rastered once, and a sample is a
lookup.

Where it runs: the SERVER builds the context (``build_nav_context`` reads the
DB once, as above) and ``app.core.route_worker`` computes. Server code never
calls :func:`route` directly (only the nav smokes do, to check the search
itself) — ``route_worker.route`` is the one entry (the travel engine's
``_bake_route`` goes through it): once the server lifespan has
enabled it, the search runs in a spawned worker process that receives
:func:`context_state` plus ``heightfield.tile_inputs()`` once per built
context, rebuilds the context with :func:`context_from_state` and runs
:func:`route_detailed` on exactly that snapshot without ever opening a
database. Without enabling (scripts, smokes) and for a context the worker
cannot take (no token, a subclass, heights that moved under it) the same
:func:`route_detailed` runs in-process. Either way the answer is the same
bits — the search itself does not know which process it runs in.
"""

import bisect
import dataclasses
import hashlib
import heapq
import itertools
import json
import math
import time
from dataclasses import dataclass, field
from typing import (Any, Dict, FrozenSet, List, NamedTuple, Optional,
                    Sequence, Set, Tuple)

from app.core.log import get_logger
from app.core.terrain_query import (MIN_SPEED_FACTOR, effective_speed_factor,
                                    ground_scope)
from app.core.world_geometry import (
    _segments_intersect,
    boundary_world_points,
    is_area_location,
    is_open_ground,
    point_in_polygon,
    point_segment_distance,
    polygon_area,
    polygon_bounds,
    polygon_hits_aabb,
    polygon_points,
    segment_hits_polygon,
)

Point = Tuple[float, float]
Cell = Tuple[int, int]

logger = get_logger(__name__)


class Region(NamedTuple):
    """One placed location as the router keeps it (contract v6 "Gebiete").

    The outline is a POLYGON, and it is kept in WORLD metres, DERIVED ONCE
    when the context is built. That is the whole performance argument of this
    file made concrete: ``world_geometry``'s ``boundary_*`` wrappers re-read
    ``map3d``, re-parse the points and re-run the pin transform on every call,
    and the router asks per 1 m cell over a search box that can be hundreds or
    thousands of cells per axis. With the outline already in world space the
    per-cell tests
    are the pure polygon primitives (``point_in_polygon``,
    ``polygon_hits_aabb``, ``segment_hits_polygon``) on a prefetched tuple —
    the same answers, no transform per sample.

    ``bounds`` is the polygon's own axis-aligned box, kept for the cheap
    reject in :meth:`_Search.blocked` (most cells miss most places).
    ``area_m2`` is the nesting rule of contract v6 (E1.2, smallest AREA wins),
    ``is_area`` whether the place is OPEN GROUND
    (``world_geometry.is_area_location`` — it decides how far the terrain pace
    reaches into it) and ``built_floor`` whether it STAMPS A PLATEAU (draws_built_floor — the one name of the one law since "Ein Boden" E6)
    under itself — since E1 (§ G5) that is ``draws_built_floor``, i.e. "does
    this location draw a built floor", never a flag — which decides whether
    the steepness rule is measured inside it at all.
    """

    lid: str
    points: Tuple[Point, ...]
    bounds: Tuple[float, float, float, float]
    area_m2: float
    is_area: bool
    built_floor: bool
    #: Anybody may cross it (world_geometry.is_open_ground): exempt on EVERY route.
    open_ground: bool = False


# Raster resolution in metres. Narrow alleys between buildings or props are
# 2-4 m wide, and a 2.5 m alley must retain a free row of cell centres at
# every grid alignment — 2 m cells can straddle it, 1 m cells always fit one.
NAV_CELL_M = 1.0

# The search box is the data bounding box (see :func:`_route_bounds`) grown
# by this margin, so a detour may leave the painted world a little without
# the grid running to infinity.
BOUNDS_MARGIN_M = 10.0

# How far the start/goal cell may be rescued when it is blocked itself
# (Chebyshev cells — 4 m at 1 m cells). An arrival point in front of a door
# touches the wall; without this the journey would fail on its last metre.
RESCUE_RADIUS_CELLS = 4

# Half-span in cells of the central difference in :meth:`_Search._measure_steep`
# (cells i +/- STEEP_SPAN_CELLS, run = 2 * STEEP_SPAN_CELLS * NAV_CELL_M = 4 m).
# Decoupled from NAV_CELL_M so the 4 m slope baseline stays metric.
STEEP_SPAN_CELLS = 2

# Sampling step of the line-of-sight test used by the string-pulling.
# Half a cell (0.5 m): fine enough that no blocked cell can hide between two
# samples of a straightened segment.
LOS_STEP_M = NAV_CELL_M / 2.0

# Cost sampling step (:func:`segment_costs`) in metres — fixed at 2.0 m and
# deliberately decoupled from ``NAV_CELL_M`` so baked travel times do not move
# with the search raster.
COST_STEP_M = 2.0

# Extra game-seconds a metre of CLIMB costs, up or down, on top of the
# horizontal metres (E8 task 4). Four is the honest end of "a metre up is
# worth several metres along" and it is deliberately a PENALTY only: A*'s
# heuristic knows nothing about the relief, so any cost that could be
# NEGATIVE would make it overestimate and the route stop being optimal.
# Downhill pays too — it is a rope-length argument, not a physiological one:
# the route has to stay symmetric or the way back would find another way.
SLOPE_COST_S_PER_M = 4.0

# How close to an authored opening a cell centre may sit and still be exempt
# from the steepness rule (metres): fixed at 3.5 m (the 1.5 m crossing
# tolerance of ``POST /play/pos`` plus 2.0 m reach), deliberately not coupled
# to ``NAV_CELL_M`` so the ramp-end exemption stays metric. An opening is BY
# DEFINITION the way in — a place on its own plateau has its step exactly
# there, and refusing it would lock every such location behind its own door
# for the router while an avatar walks through it (§ A15 no. 9, the ramp-end
# exemption).
OPENING_EXEMPT_M = 3.5

# THE SEARCH BUDGET (2026-11-25), measured on a copy of the largest world
# (Anima Divide: box 4470 m x 4110 m = 2235 x 2055 cells, 88 painted areas,
# 32 placed locations). All 91 routes between 14 locations spread over the
# whole map were searched without a budget; the longest valid one
# (Silberquelle -> Relaisturm, 4.6 km walked) closed 1 340 667 cells in 64 s
# of A* (cold caches, the machine shared with 11 other searches; 46 s alone,
# 27-39 s with warm caches). The next
# ones closed 1.11 M and 1.06 M. The budget is that maximum times a safety
# factor of about 2.2 for routes between places not sampled, rounded up —
# an unreachable goal used to walk all ~4.6 M cells of the box instead, and
# with the old per-cell cost one valid route ran 2076 s.
#
# (2026-12-17) The measurement above was taken on 2 m cells. With 1 m cells
# there are four times as many cells per unit area, so both budgets are
# extrapolated by a factor of 4 (12 000 000 expansions, 480.0 s CPU time); a
# re-measurement on the large world is still pending.
NAV_MAX_EXPANSIONS = 12_000_000
# The same longest route (64 s on 2 m cells, see above) times two, then scaled
# by 4 for 1 m cells (2026-12-17), counted in CPU time of the searching thread
# (``time.thread_time``), NOT wall time: a search that waits for the GIL while
# another thread computes does no work, and with a wall-clock budget one busy
# neighbour thread was enough to turn that very route into "no route" (1.2 M
# of its 1.34 M expansions at 120 s wall). Only a backstop for a slow machine:
# the expansion count decides first on an ordinary day. The warning still
# reports the wall seconds.
NAV_MAX_SECONDS = 480.0
# How often the search yields the GIL (``time.sleep(0)``), in closed cells.
# 64 cells are 2-3 ms of search. Measured on the route above, run in a thread
# while a second thread timed 200 ``os.stat`` calls: without the yield the
# p95 of one stat was 5.1 ms (the interpreter's 5 ms switch interval, paid
# on every GIL re-acquisition), with it 0.018 ms — the unloaded figure is
# 0.012 ms — and the route itself did not get slower. Those stat calls were
# spaced 10 ms apart; a BURST is not free: 2000 back-to-back stat calls take
# 2.8 ms unloaded, about 100 ms beside a yielding search and up to 9.7 s
# beside one that never yields — the waiting thread's wake-up dominates.
NAV_YIELD_EVERY = 64

# Half body width in metres, used to inflate blocker boxes and barrier polygons.
# Passage-width guarantee on 1 m cells: inflating two obstacles leaves a band
# of (gap - 2 * AGENT_RADIUS_M) = (gap - 0.6 m) for cell centres; an interval
# >= 1.0 m always contains a half-integer cell row, so an axis-aligned gap
# >= 1.6 m is guaranteed passable at every grid alignment, < 0.6 m is never
# passable, and 0.6..1.6 m depends on alignment.
AGENT_RADIUS_M = 0.3

# Sampling step along a segment when testing a barrier with inside_places=False
# (0.1 m < minimum 0.3 m stroke ribbon width, so no ribbon can be stepped over).
BARRIER_STEP_M = 0.1

# Bucket side in metres of :class:`_BlockerIndex` (spatial prefilter over boxes,
# barriers and walk_bounds edges).
BLOCKER_BUCKET_M = 8.0

# How far around an edge it is registered in the buckets (:class:`_PolygonShape`).
# Barriers: the clearance radius plus slack, so every edge within
# AGENT_RADIUS_M of a point is in that point's bucket. walk_bounds: only the
# rim itself matters (a 1e-9 m rim test), so a hair of slack suffices.
_BARRIER_PAD_M = AGENT_RADIUS_M + 1e-6
_WALK_BOUNDS_PAD_M = 1e-6

_SQRT2 = math.sqrt(2.0)
_NEIGHBOURS = ((1, 0), (-1, 0), (0, 1), (0, -1),
               (1, 1), (1, -1), (-1, 1), (-1, -1))


# ── context ─────────────────────────────────────────────────────────────

@dataclass
class NavContext:
    """One prefetched snapshot of everything routing needs.

    ``regions`` are :class:`Region` records of the PLACED locations,
    ``data_bounds`` the bounding box over all boundary points and area
    vertices (None for a world without either).
    """

    areas: List[Dict[str, Any]]
    catalog: Dict[str, Dict[str, Any]]
    regions: List[Region]
    data_bounds: Optional[Tuple[float, float, float, float]]
    sig: Tuple[str, str]
    # The ground of every unpainted point, resolved ONCE — the hot loop must
    # not read the config per sample.
    default_kind: str = "grass"
    # Best speed factor of the catalog (>= 1.0) — the A* heuristic divides
    # by it so it stays admissible on fast terrain.
    best_factor: float = 1.0
    # The world relief (E8) as the OVERVIEW raster, prefetched like everything
    # else here. Since the tiles (v2, 2026-08-14) it answers exactly one
    # question for a world context — IS there a relief at all
    # (:attr:`has_relief`) — because the overview may be coarsened and a route
    # must not be judged on a ground nobody authored. ``None`` (or an empty
    # grid) is the flat world, where every height below is 0 and the whole
    # slope machinery is inert.
    height_field: Optional[Dict[str, Any]] = None
    # Does this context read the WORLD's tiles for its heights? True for the
    # real one (:func:`build_nav_context`), which is the rule side of "rules
    # read tiles". A hand-built context leaves it False and is judged against
    # the ``height_field`` it was handed — that is what makes a cliff testable
    # without a world behind it.
    world_tiles: bool = False
    # World points of every authored boundary opening — the ramp ends the
    # steepness rule is not allowed to seal (see ``OPENING_EXEMPT_M``).
    openings: Tuple[Point, ...] = ()
    # The two walking limits, read ONCE (they are world settings, i.e. config
    # — the same treatment ``default_kind`` gets).
    max_step_m: float = 0.4
    max_slope_deg: float = 40.0
    # Hard walk blockers (Harte Grenzen B3): rotated prop/along boxes,
    # impassable overlay barrier polygons, and the optional outer world ring.
    # Public and plain-data so :func:`context_state` ships them to route workers.
    blocker_boxes: Tuple[Dict[str, Any], ...] = ()
    barriers: Tuple[Dict[str, Any], ...] = ()
    walk_bounds: Optional[Tuple[Point, ...]] = None
    # Cell centre -> (passable, speed_factor), filled lazily. Terrain only;
    # placed boundaries are per route (their exemption depends on the ends).
    _terrain_cache: Dict[Cell, Tuple[bool, float]] = field(
        default_factory=dict, repr=False)
    # The painted areas prepared for point queries (parsed polygons, boxes,
    # buckets — ``terrain_query.AreaIndex``), built on the first sample. Same
    # answers as the raw list, without walking every polygon per point.
    _area_index: Optional[Any] = field(default=None, repr=False)
    # Lazy 8 m bucket index over ``blocker_boxes``, ``barriers`` and
    # ``walk_bounds`` edges (:class:`_BlockerIndex`). Pure prefilter.
    _blocker_index: Optional[Any] = field(default=None, repr=False)
    # A running mark per NEWLY BUILT context (:func:`build_nav_context`, one
    # module counter): a route worker compares it to know whether it already
    # holds this very context. A hand-built context and a
    # ``dataclasses.replace`` copy carry None.
    _token: Optional[int] = field(default=None, init=False, compare=False,
                                  repr=False)
    # ``heightfield.generation()`` read by :func:`build_nav_context` BEFORE
    # its inputs — the tile inputs this context's heights belong to. A cache
    # hit needs it to equal the current generation.
    _hf_generation: Optional[int] = field(default=None, init=False,
                                          compare=False, repr=False)

    def terrain_at(self, x: float, z: float) -> Tuple[bool, float]:
        """(passable, speed_factor) of a POINT, from prefetched data."""
        from app.core.terrain_query import AreaIndex, passability_at
        from app.core.terrain_types import overlay_kinds_of
        index = self._area_index
        if index is None:
            index = self._area_index = AreaIndex(
                self.areas, overlay_kinds_of(self.catalog))
        return passability_at(x, z, catalog=self.catalog,
                              default_kind=self.default_kind, index=index)

    def blocker_index(self) -> "_BlockerIndex":
        """Spatial bucket index over this context's blockers, built once."""
        index = self._blocker_index
        if index is None:
            index = self._blocker_index = _BlockerIndex(
                self.blocker_boxes, self.barriers, self.walk_bounds)
        return index

    def cell_terrain(self, cell: Cell) -> Tuple[bool, float]:
        """Terrain of a CELL, sampled once at its centre and memoized."""
        hit = self._terrain_cache.get(cell)
        if hit is None:
            hit = self.terrain_at(*cell_centre(cell))
            self._terrain_cache[cell] = hit
        return hit

    @property
    def has_relief(self) -> bool:
        """Does this world have a relief at all? A flat world skips every
        height sample — the gate stays exactly as cheap as it was.

        Asked of the OVERVIEW even when the heights come from the tiles: the
        two are empty together (both are built from the same authored boxes,
        and without one there is neither a grid nor a tile), and the overview
        is one prefetched dict rather than a set that would have to be built.
        """
        return bool(self.height_field
                    and len(self.height_field.get("heights") or []) >= 2)

    def height_at(self, x: float, z: float) -> float:
        """Ground height at a world point, metres — the WORLD relief.

        Under a BUILT place (``draws_built_floor``, § G5) the world grid is
        LEVELLED FLAT by the plateau stamp, so the ground a route crosses inside
        such a place is the plateau; under a natural one the authored landscape
        simply runs on, and this reads it like any other ground. Since "Ein
        Boden" E5a there is no second field to add either way — a location
        carries no relief of its own.

        IT IS ``heightfield.world_height`` NOW (v2, 2026-08-14), i.e. the 2 m
        TILES — the very function the walking gate of ``POST /play/pos`` asks.
        That identity is the point of the change: a route that led a traveller
        somewhere the gate then refuses is the two movement models disagreeing
        about the same square metre, and with the overview coarsened past 4 m
        (one hill painted 16 km out is enough) they did. A tile is rastered on
        demand and cached per process, so a cell sample stays a lookup and the
        prefetch discipline of this file holds.
        """
        if not self.has_relief:
            return 0.0
        if self.world_tiles:
            from app.core.heightfield import world_height
            return world_height(x, z)
        from app.core.heightfield import sample_height
        return sample_height(self.height_field, x, z)

    def near_opening(self, x: float, z: float) -> bool:
        """Is that point at an authored opening (``OPENING_EXEMPT_M``)?"""
        for ox, oz in self.openings:
            if math.hypot(ox - x, oz - z) <= OPENING_EXEMPT_M:
                return True
        return False


_CACHE: Optional[Tuple[Tuple[str, str], NavContext]] = None

# Source of :attr:`NavContext._token` — one fresh number per built context.
_TOKENS = itertools.count(1)


def invalidate_nav_cache() -> None:
    """Drop the cached context (tests + world mutations) and the route
    worker's negative memo with it."""
    global _CACHE
    _CACHE = None
    from app.core import route_worker
    route_worker.memo_clear()


def _placement_sig(regions: Sequence[Region],
                   openings: Sequence[Point] = (),
                   max_step_m: float = 0.0,
                   max_slope_deg: float = 0.0) -> str:
    """Hash of everything the context prefetches that is NOT covered by the
    terrain and relief signatures.

    The placements were the whole story until E8 task 4; then the context also
    started holding the authored OPENINGS and the two WALK LIMITS, and a
    cached input outside the cache key is a stale answer waiting to happen
    (review finding I1):

    * an opening is authored in ``map3d`` and changes no terrain area, no
      height area and no placement — the router would keep exempting the old
      doorway from the steepness rule, and none of it until a restart;
    * ``game.max_slope_deg`` / ``game.max_step_height_m`` are admin dials that
      ``POST /play/pos`` reads live. With the router judging by the limits of
      an hour ago, "ONE predicate, two consumers" quietly becomes two.

    THE OUTLINE ITSELF is what is hashed since v6 — the world points of the
    boundary, not a centre and an edge length. That covers strictly more than
    the old tuple did: a re-DRAWN boundary changes no position, no yaw and no
    width dial, and a router still routing around yesterday's shape is exactly
    the stale answer this signature exists to prevent.

    The AREA FLAG of every place rides along, so flipping a location between
    "open ground" and "building" (``map3d.area_model``) hands out
    a new context — it decides how far the terrain pace reaches into that place
    and therefore what a route costs.

    SO DOES WHETHER THE PLACE IS BUILT (E1, § G5). It is the input of a rule
    of THIS file — whether the steepness of the ground is measured inside that
    place (:meth:`_Search.in_level_region`) — and the context caches the answer
    per cell, so it belongs in the key that decides how long the context lives.
    ``height_sig`` moves with it as well (``placed_footprints`` lists exactly
    the built places), and that overlap is the same deliberate one the two
    halves already have for a MOVE: either would catch it, neither alone would
    catch everything.
    """
    places = sorted((r.lid, list(r.points), r.is_area, r.built_floor)
                    for r in regions)
    inputs: Dict[str, Any] = {"places": places,
                              "openings": sorted(openings),
                              "limits": [max_step_m, max_slope_deg]}
    crossable = sorted(r.lid for r in regions if r.open_ground)
    if crossable:
        inputs["open_ground"] = crossable
    basis = json.dumps(inputs, sort_keys=True)
    return hashlib.md5(basis.encode()).hexdigest()[:10]


def build_nav_context() -> NavContext:
    """The current nav context — cached until the world changes.

    The cache key is ``(terrain.terrain_sig() + height_sig(), placement
    hash)``: the first covers painted areas, world terrain types AND the
    authored relief, the second every placed BOUNDARY (its world points, so
    position, yaw and the drawn shape in one).
    The relief belongs in the key because the ground a route crosses is part of
    what a cell is — a hill raised after the context was built must not be
    routed over as if it were still flat. Checking it costs one areas read and
    one world read; building it adds the catalog on top.

    "World terrain types" is the whole EDITABLE catalog: ``terrain_sig`` hashes
    the ``terrain_types`` rows, and every catalog edit (a speed factor, a
    movement type) writes such a row — so a re-typed ground hands out a new
    context, which matters now that the pace of a type reaches inside the
    places too. Since round 2 of the acceptance ``terrain_sig`` hashes the
    EFFECTIVE catalog (shared seed overlaid by the world rows), so a changed
    seed reaches a running client and a running router as well.

    Since E8 task 4 the two halves of that key OVERLAP on purpose:
    ``height_sig`` covers the placements too, because a moved location moves
    the plateau levelled under it and therefore the relief itself. Either half
    alone would catch a move; neither alone would catch both a move and a
    painted hill.

    EVERYTHING PREFETCHED IS IN THE KEY, and the second half grew twice for
    it: the authored openings and the two walk limits are inputs of the
    steepness rule, so they decide routes and therefore decide cache validity
    (see :func:`_placement_sig`). The openings are read on every call, cache
    hit included — that is one ``map3d`` parse per placed location, on the
    same list this function already walks for the boundaries. Walk blockers
    (``blocker_boxes``, ``barriers``, ``walk_bounds`` from
    ``walk_blockers.snapshot()``) are already covered by ``terrain_sig()`` in
    the first half of the key and are stored here as independent copies.
    """
    global _CACHE
    from app.core import heightfield
    # Read FIRST, before any input: a heightfield write that lands while this
    # build reads leaves the context marked with the older generation, so the
    # next call rebuilds instead of keeping a mix.
    hf_generation = heightfield.generation()
    from app.core.boundary_entry import opening_world_points
    from app.core.relief import get_max_slope_deg, get_max_step_height_m
    from app.core.worldmap_payload import location_entry_geometry
    from app.models.heightfield import draws_built_floor, height_sig
    from app.models.terrain import list_areas, terrain_sig
    from app.models.world import list_locations

    locations = list_locations()
    regions: List[Region] = []
    openings: List[Point] = []
    for loc in locations:
        for _edge, point in opening_world_points(loc):
            openings.append((float(point[0]), float(point[1])))
        lid_str = str(loc.get("id") or "")
        if lid_str:
            for door in location_entry_geometry(lid_str).get("doors") or []:
                pt = door.get("at_world")
                if pt and len(pt) >= 2:
                    openings.append((float(pt[0]), float(pt[1])))
        # ONE derivation of the outline per location per context — every cell
        # test below runs on these world points (see :class:`Region`).
        world_pts = boundary_world_points(loc)
        box = polygon_bounds(world_pts)
        if world_pts is None or box is None:
            continue
        regions.append(Region(lid=str(loc.get("id") or ""),
                              points=tuple(world_pts), bounds=box,
                              area_m2=polygon_area(world_pts),
                              is_area=is_area_location(loc),
                              # WHO STAMPS A PLATEAU (E1, plan-ein-boden.md
                              # § G5): the location that draws a BUILT floor,
                              # never a flag. The ONE rule the bake uses, asked
                              # of the same function, so the exemption below
                              # cannot step back for a place the ground was
                              # never levelled under (or fail to for one it
                              # was).
                              built_floor=draws_built_floor(loc),
                              open_ground=is_open_ground(loc)))
    max_step_m = get_max_step_height_m()
    max_slope_deg = get_max_slope_deg()

    key = (terrain_sig() + ":" + height_sig(),
           _placement_sig(regions, openings, max_step_m, max_slope_deg))
    cached = _CACHE
    if (cached is not None and cached[0] == key
            and cached[1]._hf_generation == hf_generation):
        return cached[1]

    from app.core import walk_blockers
    from app.core.heightfield import get_field
    from app.core.terrain_query import default_kind
    from app.core.terrain_types import effective_catalog
    areas = list_areas()
    catalog = effective_catalog()
    snap = walk_blockers.snapshot()
    blocker_boxes = tuple(dict(b) for b in (snap.get("boxes") or ()))
    barriers = tuple(
        {
            "id": str(b.get("id") or ""),
            "inside_places": bool(b.get("inside_places", False)),
            "polygon": tuple(
                (float(pt[0]), float(pt[1])) for pt in (b.get("polygon") or ())
            ),
        }
        for b in (snap.get("barriers") or ())
        if len(b.get("polygon") or ()) >= 3
    )
    raw_wb = snap.get("walk_bounds")
    walk_bounds = (
        tuple((float(pt[0]), float(pt[1])) for pt in raw_wb)
        if raw_wb and len(raw_wb) >= 3
        else None
    )

    # Over ALL entries, passable or not: since finding 3 an impassable type's
    # speed factor still applies — inside a location boundary, and in the
    # wilderness rescue clamp — so an impassable "fast" type would otherwise
    # let the heuristic overestimate and stop being admissible.
    best = 1.0
    for entry in catalog.values():
        best = max(best, float(entry.get("speed_factor", 1.0) or 1.0))

    ctx = NavContext(areas=areas, catalog=catalog, regions=regions,
                     data_bounds=_data_bounds(areas, regions), sig=key,
                     default_kind=default_kind(), best_factor=best,
                     height_field=get_field(), world_tiles=True,
                     openings=tuple(openings),
                     max_step_m=max_step_m, max_slope_deg=max_slope_deg,
                     blocker_boxes=blocker_boxes, barriers=barriers,
                     walk_bounds=walk_bounds)
    ctx._token = next(_TOKENS)
    ctx._hf_generation = hf_generation
    _CACHE = (key, ctx)
    return ctx


def context_state(ctx: NavContext) -> Dict[str, Any]:
    """The public fields of a context as a plain dict — what a route worker
    process needs to rebuild it (:func:`context_from_state`). Every
    dataclass field without a leading underscore, values unchanged; the
    caches, the token and the heightfield generation stay behind."""
    return {f.name: getattr(ctx, f.name) for f in dataclasses.fields(ctx)
            if not f.name.startswith("_")}


def context_from_state(state: Dict[str, Any]) -> NavContext:
    """A context rebuilt from :func:`context_state` (no token, no
    generation, empty caches)."""
    return NavContext(**state)


def _data_bounds(areas: List[Dict[str, Any]], regions: Sequence[Region]
                 ) -> Optional[Tuple[float, float, float, float]]:
    """Bounding box over all area vertices and boundary points."""
    xs: List[float] = []
    zs: List[float] = []
    for area in areas:
        for pt in (area.get("polygon") or []):
            try:
                xs.append(float(pt[0]))
                zs.append(float(pt[1]))
            except (TypeError, ValueError, IndexError):
                continue
    for region in regions:
        xs.extend((region.bounds[0], region.bounds[2]))
        zs.extend((region.bounds[1], region.bounds[3]))
    if not xs:
        return None
    return (min(xs), min(zs), max(xs), max(zs))


def _in_region_polygon(x: float, z: float, region: Region) -> bool:
    """``point_in_polygon`` against a placed outline, its box rejecting first.

    Exact, not an approximation: the ray cast never counts a point outside the
    polygon's own box as inside (``terrain_query.AreaIndex`` spells out why),
    and the box is derived from the very points tested."""
    b = region.bounds
    if x < b[0] or x > b[2] or z < b[1] or z > b[3]:
        return False
    return point_in_polygon(x, z, region.points)


def _region_scope(x: float, z: float, regions: Sequence[Region]) -> str:
    """How far the terrain rule reaches at a point, judged by the placed
    BOUNDARIES only.

    The routing half of ``terrain_query.ground_scope``: the SMALLEST
    containing area answers (a hut on a village square is the more specific
    place — the same rule ``world_geometry.location_at_point`` follows since
    contract v6, decision E1.2), an area location leaves the ground its say
    and a building replaces it. No boundary at all is the wilderness.

    The ROOM half is always ``None`` out here: a route runs between the
    places and never through an interior, so there is no room under the
    sample. That is a property of the router, not a shortcut — the one rule
    is asked either way.
    """
    best_area_m2: Optional[float] = None
    best_open = False
    for region in regions:
        # This runs per cost sample over EVERY placed boundary: the box
        # rejects first.
        if not _in_region_polygon(x, z, region):
            continue
        if best_area_m2 is None or region.area_m2 < best_area_m2:
            best_area_m2, best_open = region.area_m2, region.is_area
    return ground_scope(best_open if best_area_m2 is not None else None, None)


def _segment_hits_ring_edges(
    ax: float,
    az: float,
    bx: float,
    bz: float,
    edges: Sequence[Tuple[float, float, float, float]],
) -> bool:
    """Whether closed segment ``(ax, az) -> (bx, bz)`` touches any edge in
    ``edges`` (using ``world_geometry._segments_intersect`` directly — unlike
    ``segment_hits_polygon``, an interior endpoint inside ``walk_bounds`` does
    not count as a hit)."""
    for x0, z0, x1, z1 in edges:
        if _segments_intersect(ax, az, bx, bz, x0, z0, x1, z1):
            return True
    return False


def _blocker_bucket(x: float, z: float) -> Tuple[int, int]:
    return (int(math.floor(x / BLOCKER_BUCKET_M)),
            int(math.floor(z / BLOCKER_BUCKET_M)))


def _segment_buckets(x0: float, z0: float, x1: float, z1: float,
                     pad: float) -> List[Tuple[int, int]]:
    """The buckets the segment ``(x0, z0) -> (x1, z1)`` grown by ``pad``
    really passes through — column by column, not its whole bounding box.

    Superset guarantee: every point P within ``pad`` of the segment lies in a
    returned bucket. The nearest segment point S has ``|S.x - P.x| <= pad`` and
    ``|S.z - P.z| <= pad``; for P in column ``bi`` that puts S.x in the
    column's x-range grown by ``pad`` (clipped to the segment), where the
    segment's z runs linearly between ``za`` and ``zb`` — so P.z lies in
    ``[min(za, zb) - pad, max(za, zb) + pad]``, which is the row range taken.
    (A square margin, i.e. slightly more than the round Minkowski sum.)"""
    size = BLOCKER_BUCKET_M
    lo_x, hi_x = (x0, x1) if x0 <= x1 else (x1, x0)
    dx = x1 - x0
    dz = z1 - z0
    out: List[Tuple[int, int]] = []
    for bi in range(int(math.floor((lo_x - pad) / size)),
                    int(math.floor((hi_x + pad) / size)) + 1):
        sx0 = max(lo_x, bi * size - pad)
        sx1 = min(hi_x, (bi + 1) * size + pad)
        if dx == 0.0:
            za, zb = z0, z1
        else:
            za = z0 + dz * ((sx0 - x0) / dx)
            zb = z0 + dz * ((sx1 - x0) / dx)
        z_lo, z_hi = (za, zb) if za <= zb else (zb, za)
        for bj in range(int(math.floor((z_lo - pad) / size)),
                        int(math.floor((z_hi + pad) / size)) + 1):
            out.append((bi, bj))
    return out


class _PolygonShape:
    """One polygon (a barrier or the ``walk_bounds`` ring) prepared for EXACT
    point and segment queries through :data:`BLOCKER_BUCKET_M` buckets, so a
    query touches the few edges near it instead of every edge (B3 fix round:
    a 240-vertex diagonal fence used to cost the full polygon per cell).

    * ``edge_buckets``: every edge sits in the buckets its ``pad``-grown
      segment really passes (:func:`_segment_buckets`). A bucket holding an
      edge is a RIM bucket; any other bucket has no boundary point within
      ``pad`` of it, so it lies wholly inside or wholly outside.
    * ``row_crossings``: per bucket row, the sorted x of every edge crossing
      the row's centre line, computed with ``point_in_polygon``'s own formula
      and edge orientation — so the inside/outside status of an edge-free
      bucket (:meth:`status`) is exactly ``point_in_polygon`` at its centre.

    The answers are those of the plain primitives over ALL edges (see each
    method); only the work differs.
    """

    __slots__ = ("pts", "bounds", "pad", "edges", "edge_aabbs",
                 "edge_buckets", "row_crossings")

    def __init__(self, pts: Sequence[Point], pad: float):
        self.pts: Tuple[Point, ...] = tuple(pts)
        xs = [p[0] for p in self.pts]
        zs = [p[1] for p in self.pts]
        self.bounds = (min(xs), min(zs), max(xs), max(zs))
        self.pad = pad
        n = len(self.pts)
        edges: List[Tuple[float, float, float, float]] = []
        aabbs: List[Tuple[float, float, float, float]] = []
        buckets: Dict[Tuple[int, int], List[int]] = {}
        for i in range(n):
            # (i, i - 1): the pairing and orientation of point_in_polygon.
            xi, zi = self.pts[i]
            xj, zj = self.pts[i - 1]
            edges.append((xi, zi, xj, zj))
            aabbs.append((min(xi, xj) - pad, min(zi, zj) - pad,
                          max(xi, xj) + pad, max(zi, zj) + pad))
            for key in _segment_buckets(xi, zi, xj, zj, pad):
                buckets.setdefault(key, []).append(i)
        self.edges = edges
        self.edge_aabbs = aabbs
        self.edge_buckets = buckets
        rows: Dict[int, List[float]] = {}
        size = BLOCKER_BUCKET_M
        for bj in range(int(math.floor(self.bounds[1] / size)),
                        int(math.floor(self.bounds[3] / size)) + 1):
            zc = (bj + 0.5) * size
            cross = [(xj - xi) * (zc - zi) / (zj - zi) + xi
                     for xi, zi, xj, zj in edges if (zi > zc) != (zj > zc)]
            if cross:
                cross.sort()
                rows[bj] = cross
        self.row_crossings = rows

    def status(self, key: Tuple[int, int]) -> bool:
        """``point_in_polygon`` at the CENTRE of bucket ``key``: the number
        of row crossings right of the centre is odd. Meant for edge-free
        buckets, where it is the answer for every point of the bucket."""
        cross = self.row_crossings.get(key[1])
        if not cross:
            return False
        xc = (key[0] + 0.5) * BLOCKER_BUCKET_M
        return (len(cross) - bisect.bisect_right(cross, xc)) % 2 == 1

    def contains(self, x: float, z: float) -> bool:
        """Exactly ``point_in_polygon(x, z, pts)``, from the nearby edges.

        The ray cast counts edges straddling ``z`` with ``x < cross_x``.
        Walk east from the point's bucket over rim buckets to the first
        edge-free bucket C (there always is one: nothing is registered east
        of the polygon), with centre x ``xc``. Split the count at ``xc``:
        crossings in ``(x, xc]`` lie in the buckets walked before C (a
        crossing inside C would be an edge registered in C), so they are
        counted from those buckets' edges; crossings right of ``xc`` are
        ``point_in_polygon(xc, z)``, which is :meth:`status` of C because C
        lies wholly on one side of the boundary."""
        bi, bj = _blocker_bucket(x, z)
        buckets = self.edge_buckets
        edges = self.edges
        seen: Set[int] = set()
        crossings: List[float] = []
        idxs = buckets.get((bi, bj))
        while idxs is not None:
            for k in idxs:
                if k in seen:
                    continue
                seen.add(k)
                xi, zi, xj, zj = edges[k]
                if (zi > z) != (zj > z):
                    cross_x = (xj - xi) * (z - zi) / (zj - zi) + xi
                    if x < cross_x:
                        crossings.append(cross_x)
            bi += 1
            idxs = buckets.get((bi, bj))
        xc = (bi + 0.5) * BLOCKER_BUCKET_M
        odd = sum(1 for cx in crossings if cx <= xc) % 2 == 1
        return odd != self.status((bi, bj))

    def near(self, x: float, z: float, radius: float) -> bool:
        """Exactly ``polygon_distance(x, z, pts) <= radius`` for
        ``radius < pad``: 0 inside; outside, an edge within ``radius`` is
        within ``pad`` too and therefore registered in the point's bucket."""
        if self.contains(x, z):
            return True
        edges = self.edges
        for k in self.edge_buckets.get(_blocker_bucket(x, z), ()):
            xi, zi, xj, zj = edges[k]
            if point_segment_distance(x, z, xj, zj, xi, zi) <= radius:
                return True
        return False

    def segment_touches(self, ax: float, az: float,
                        bx: float, bz: float) -> bool:
        """Exactly ``segment_hits_polygon(ax, az, bx, bz, pts)``: an endpoint
        inside, or an edge touching the segment — such an edge passes the
        touching point, so it is registered in that point's bucket, one of
        the buckets the segment itself passes."""
        if self.contains(ax, az) or self.contains(bx, bz):
            return True
        buckets = self.edge_buckets
        edges = self.edges
        seen: Set[int] = set()
        for key in _segment_buckets(ax, az, bx, bz, 1e-9):
            for k in buckets.get(key, ()):
                if k in seen:
                    continue
                seen.add(k)
                xi, zi, xj, zj = edges[k]
                if _segments_intersect(ax, az, bx, bz, xj, zj, xi, zi):
                    return True
        return False

    def touches_box(self, key: Tuple[int, int], min_x: float, min_z: float,
                    max_x: float, max_z: float) -> bool:
        """Whether the part of the box inside bucket ``key`` comes within
        ``pad`` of an edge or lies inside the polygon (conservative: a True
        may be a near miss, a False never misses either)."""
        idxs = self.edge_buckets.get(key)
        if idxs is None:
            return self.status(key)
        aabbs = self.edge_aabbs
        for k in idxs:
            a = aabbs[k]
            if not (a[0] > max_x or a[2] < min_x or a[1] > max_z or a[3] < min_z):
                return True
        # No edge passes this part of the box, so it lies wholly on one side:
        # its lower-left corner decides.
        size = BLOCKER_BUCKET_M
        return self.contains(max(min_x, key[0] * size), max(min_z, key[1] * size))


class _BlockerIndex:
    """8 m spatial bucket prefilter over inflated boxes, barriers and
    ``walk_bounds`` edges. Pure candidate filter — never alters an answer.

    Barriers are bucketed EDGE BY EDGE (:class:`_PolygonShape`): a barrier is
    listed in a bucket only when one of its edges, grown by
    :data:`AGENT_RADIUS_M`, really passes through it (a RIM bucket) or when
    the bucket lies wholly INSIDE the polygon — never merely because it lies
    in the polygon's bounding box, which for a long diagonal fence is almost
    everything. ``walk_bounds`` edges likewise sit only in the buckets they
    pass through."""

    __slots__ = (
        "_boxes",
        "_box_buckets",
        "_barriers",
        "_barrier_buckets",
        "_edges",
        "_edge_buckets",
        "walk_bounds",
        "walk_bounds_aabb",
        "_wb_shape",
        "has_any",
    )

    def __init__(
        self,
        boxes: Sequence[Dict[str, Any]],
        barriers: Sequence[Dict[str, Any]],
        walk_bounds: Optional[Sequence[Any]],
    ):
        from app.core.walk_blockers import box_corners

        eps = 1e-9
        prep_boxes: List[Tuple[Tuple[float, float, float, float], Dict[str, Any]]] = []
        box_buckets: Dict[Tuple[int, int], List[int]] = {}
        for box in boxes or ():
            corners = box_corners(box, inflate=AGENT_RADIUS_M)
            if not corners:
                continue
            xs = [c[0] for c in corners]
            zs = [c[1] for c in corners]
            aabb = (min(xs) - eps, min(zs) - eps, max(xs) + eps, max(zs) + eps)
            idx = len(prep_boxes)
            prep_boxes.append((aabb, box))
            i0, j0 = _blocker_bucket(aabb[0], aabb[1])
            i1, j1 = _blocker_bucket(aabb[2], aabb[3])
            for bi in range(i0, i1 + 1):
                for bj in range(j0, j1 + 1):
                    box_buckets.setdefault((bi, bj), []).append(idx)

        prep_barriers: List[Tuple[bool, _PolygonShape]] = []
        barrier_buckets: Dict[Tuple[int, int], List[int]] = {}
        for bar in barriers or ():
            if not isinstance(bar, dict):
                continue
            pts = polygon_points(bar.get("polygon"))
            if pts is None:
                continue
            shape = _PolygonShape(pts, _BARRIER_PAD_M)
            idx = len(prep_barriers)
            prep_barriers.append((bool(bar.get("inside_places", False)), shape))
            # RIM buckets: an edge passes through them.
            for key in shape.edge_buckets:
                barrier_buckets.setdefault(key, []).append(idx)
            # INSIDE buckets: edge-free, centre inside (row by row, between
            # pairs of sorted crossings — the same parity :meth:`status` reads).
            size = BLOCKER_BUCKET_M
            for bj, cross in shape.row_crossings.items():
                for t in range(0, len(cross) - 1, 2):
                    lo, hi = cross[t], cross[t + 1]
                    bi = int(math.floor(lo / size - 0.5))
                    while (bi + 0.5) * size < hi:
                        key = (bi, bj)
                        if ((bi + 0.5) * size >= lo
                                and key not in shape.edge_buckets):
                            barrier_buckets.setdefault(key, []).append(idx)
                        bi += 1

        wb_pts = polygon_points(walk_bounds) if walk_bounds is not None else None
        self.walk_bounds: Optional[Tuple[Point, ...]] = (
            tuple(wb_pts) if wb_pts is not None else None
        )
        self.walk_bounds_aabb = (
            polygon_bounds(wb_pts) if wb_pts is not None else None
        )
        self._wb_shape: Optional[_PolygonShape] = (
            _PolygonShape(wb_pts, _WALK_BOUNDS_PAD_M) if wb_pts is not None else None
        )
        prep_edges: List[Tuple[Tuple[float, float, float, float], Tuple[float, float, float, float]]] = []
        edge_buckets: Dict[Tuple[int, int], List[int]] = {}
        if wb_pts is not None:
            n_pts = len(wb_pts)
            for k in range(n_pts):
                x0, z0 = wb_pts[k]
                x1, z1 = wb_pts[(k + 1) % n_pts]
                aabb = (min(x0, x1) - eps, min(z0, z1) - eps,
                        max(x0, x1) + eps, max(z0, z1) + eps)
                idx = len(prep_edges)
                prep_edges.append((aabb, (x0, z0, x1, z1)))
                # Only the buckets the edge passes through (not its box).
                for key in _segment_buckets(x0, z0, x1, z1, _WALK_BOUNDS_PAD_M):
                    edge_buckets.setdefault(key, []).append(idx)

        self._boxes = prep_boxes
        self._box_buckets = box_buckets
        self._barriers = prep_barriers
        self._barrier_buckets = barrier_buckets
        self._edges = prep_edges
        self._edge_buckets = edge_buckets
        self.has_any = bool(prep_boxes or prep_barriers or self.walk_bounds is not None)

    def outside_walk_bounds(self, x: float, z: float, *, rim_ok: bool) -> bool:
        """Whether ``(x, z)`` lies outside ``walk_bounds`` (False when unset).

        THE RIM ITSELF is answered differently for the two kinds of point,
        on purpose:

        * a CELL CENTRE exactly on the rim (``rim_ok=False``) counts as
          OUTSIDE, i.e. the cell is blocked. Every A* step out of such a
          centre touches the ring edge, and :func:`_segment_hits_ring_edges`
          counts a grazing contact as a hit (``_segments_intersect``), so the
          cell could never be left anyway; blocked, it is not entered, and an
          endpoint in it is rescued inward by :meth:`_Search.nearest_free`.
        * a GOAL exactly on the rim (``rim_ok=True``, :func:`route_detailed`)
          is ALLOWED: the walkable area is the CLOSED polygon — the server's
          walking gate ``walk_blockers.point_blocked`` refuses only points
          more than ``_GEOM_EPS`` outside it — so a point an avatar may stand
          on must not be answered "no_endpoint" by the router. Its cell is
          then rescued inward like any blocked endpoint cell (the rim is not
          a hard blocker the rescue segment would have to respect).

        Inside test and rim distance go through the bucketed ring
        (:class:`_PolygonShape`) — the answers of ``point_in_polygon`` and
        ``polygon_distance <= 1e-9`` over all edges.
        """
        wb = self.walk_bounds
        if wb is None:
            return False
        b = self.walk_bounds_aabb
        if b is not None and (
            x < b[0] - 1e-9 or x > b[2] + 1e-9 or z < b[1] - 1e-9 or z > b[3] + 1e-9
        ):
            return True
        shape = self._wb_shape
        inside = shape.contains(x, z)
        if rim_ok:
            if inside:
                return False
            return not shape.near(x, z, 1e-9)
        if not inside:
            return True
        # A cell centre sitting directly on a ring edge would fail every step's
        # _segments_intersect test; treat the rim itself as out of bounds for
        # cell centres so nearest_free rescues inward.
        e_idxs = self._edge_buckets.get(_blocker_bucket(x, z), ())
        for idx in e_idxs:
            aabb, edge = self._edges[idx]
            if aabb[0] <= x <= aabb[2] and aabb[1] <= z <= aabb[3]:
                if _segments_intersect(x, z, x, z, *edge):
                    return True
        return False

    def has_candidates_near(
        self, min_x: float, min_z: float, max_x: float, max_z: float
    ) -> bool:
        """Whether any box, barrier or ``walk_bounds`` edge overlaps the AABB."""
        if not self.has_any:
            return False
        i0, j0 = _blocker_bucket(min_x, min_z)
        i1, j1 = _blocker_bucket(max_x, max_z)
        for bi in range(i0, i1 + 1):
            for bj in range(j0, j1 + 1):
                key = (bi, bj)
                for idx in self._box_buckets.get(key, ()):
                    aabb = self._boxes[idx][0]
                    if not (aabb[0] > max_x or aabb[2] < min_x
                            or aabb[1] > max_z or aabb[3] < min_z):
                        return True
                for idx in self._barrier_buckets.get(key, ()):
                    # Edge-exact: a rim bucket counts only where an edge
                    # comes near the box or the box lies inside the polygon
                    # (:meth:`_PolygonShape.touches_box`). That is all a step
                    # inside the box could hit: crossing the outline means
                    # passing an edge, and a step that crosses none lies
                    # wholly inside or wholly outside.
                    if self._barriers[idx][1].touches_box(
                            key, min_x, min_z, max_x, max_z):
                        return True
                for idx in self._edge_buckets.get(key, ()):
                    aabb = self._edges[idx][0]
                    if not (aabb[0] > max_x or aabb[2] < min_x
                            or aabb[1] > max_z or aabb[3] < min_z):
                        return True
        return False

    def candidates_near(
        self, min_x: float, min_z: float, max_x: float, max_z: float
    ) -> Tuple[
        List[Dict[str, Any]],
        List[Tuple[bool, _PolygonShape]],
        List[Tuple[float, float, float, float]],
    ]:
        """``(boxes, bound_edges)`` whose inflated AABBs hit the box, and
        ``(inside_places, shape)`` of every barrier with a rim or inside
        bucket in the box's bucket range (its exact methods decide)."""
        if not self.has_any:
            return ([], [], [])
        i0, j0 = _blocker_bucket(min_x, min_z)
        i1, j1 = _blocker_bucket(max_x, max_z)
        out_boxes: List[Dict[str, Any]] = []
        out_barriers: List[Tuple[bool, _PolygonShape]] = []
        out_edges: List[Tuple[float, float, float, float]] = []
        if i0 == i1 and j0 == j1:
            key = (i0, j0)
            for idx in self._box_buckets.get(key, ()):
                aabb, box = self._boxes[idx]
                if not (aabb[0] > max_x or aabb[2] < min_x
                        or aabb[1] > max_z or aabb[3] < min_z):
                    out_boxes.append(box)
            for idx in self._barrier_buckets.get(key, ()):
                out_barriers.append(self._barriers[idx])
            for idx in self._edge_buckets.get(key, ()):
                aabb, edge = self._edges[idx]
                if not (aabb[0] > max_x or aabb[2] < min_x
                        or aabb[1] > max_z or aabb[3] < min_z):
                    out_edges.append(edge)
            return (out_boxes, out_barriers, out_edges)

        seen_b: Set[int] = set()
        seen_bar: Set[int] = set()
        seen_e: Set[int] = set()
        for bi in range(i0, i1 + 1):
            for bj in range(j0, j1 + 1):
                key = (bi, bj)
                for idx in self._box_buckets.get(key, ()):
                    if idx in seen_b:
                        continue
                    seen_b.add(idx)
                    aabb, box = self._boxes[idx]
                    if not (aabb[0] > max_x or aabb[2] < min_x
                            or aabb[1] > max_z or aabb[3] < min_z):
                        out_boxes.append(box)
                for idx in self._barrier_buckets.get(key, ()):
                    if idx in seen_bar:
                        continue
                    seen_bar.add(idx)
                    out_barriers.append(self._barriers[idx])
                for idx in self._edge_buckets.get(key, ()):
                    if idx in seen_e:
                        continue
                    seen_e.add(idx)
                    aabb, edge = self._edges[idx]
                    if not (aabb[0] > max_x or aabb[2] < min_x
                            or aabb[1] > max_z or aabb[3] < min_z):
                        out_edges.append(edge)
        return (out_boxes, out_barriers, out_edges)


# ── grid math ───────────────────────────────────────────────────────────

def cell_of(x: float, z: float) -> Cell:
    """The cell a world point falls into (grid anchored at the origin)."""
    return (int(math.floor(x / NAV_CELL_M)), int(math.floor(z / NAV_CELL_M)))


def cell_centre(cell: Cell) -> Point:
    """World centre of a cell in metres."""
    return ((cell[0] + 0.5) * NAV_CELL_M, (cell[1] + 0.5) * NAV_CELL_M)


def cell_box(cell: Cell) -> Tuple[float, float, float, float]:
    """(min_x, min_z, max_x, max_z) of a cell square in metres."""
    return (cell[0] * NAV_CELL_M, cell[1] * NAV_CELL_M,
            (cell[0] + 1) * NAV_CELL_M, (cell[1] + 1) * NAV_CELL_M)


def finite_point(raw: Any, label: str) -> Point:
    """``raw`` as a finite (x, z) float pair, or ValueError naming ``label``."""
    try:
        x, z = float(raw[0]), float(raw[1])
    except (TypeError, ValueError, IndexError, KeyError, OverflowError):
        raise ValueError(f"{label} must be an (x, z) pair of numbers")
    if not (math.isfinite(x) and math.isfinite(z)):
        raise ValueError(f"{label} must be finite")
    return (x, z)


def _route_bounds(ctx: NavContext, start: Point,
                  goal: Point) -> Tuple[float, float, float, float]:
    """Search box: data bounds ∪ both endpoints, grown by the margin.

    A detour that would only exist further outside than the margin is not
    found — deliberate, the alternative is an unbounded grid.
    """
    xs = [start[0], goal[0]]
    zs = [start[1], goal[1]]
    if ctx.data_bounds is not None:
        min_x, min_z, max_x, max_z = ctx.data_bounds
        xs += [min_x, max_x]
        zs += [min_z, max_z]
    return (min(xs) - BOUNDS_MARGIN_M, min(zs) - BOUNDS_MARGIN_M,
            max(xs) + BOUNDS_MARGIN_M, max(zs) + BOUNDS_MARGIN_M)


def _exempt_and_box(ctx: NavContext, start: Point, goal: Point
                    ) -> Tuple[Set[str], Tuple[int, int, int, int]]:
    """The two per-route inputs of a search besides its end cells: the
    EXEMPT regions and the search box in cells.

    A boundary containing the start or the goal is exempt for THIS route — a
    character standing in a house has to be able to walk out of it, and
    arriving means walking in. An OPEN GROUND (a square, ``Region.open_ground``)
    is exempt for every route: people cross it, and inside it the place wins
    over painted terrain as it does for ``POST /play/pos``. The box is :func:`_route_bounds` rastered to
    ``(min_i, min_j, max_i, max_j)``. :class:`_Search` and
    :func:`leg_signature` both take them from here, so the two can never
    disagree."""
    exempt: Set[str] = set()
    for region in ctx.regions:
        if (region.open_ground
                or point_in_polygon(start[0], start[1], region.points)
                or point_in_polygon(goal[0], goal[1], region.points)):
            exempt.add(region.lid)
    min_x, min_z, max_x, max_z = _route_bounds(ctx, start, goal)
    min_i, min_j = cell_of(min_x, min_z)
    max_i, max_j = cell_of(max_x, max_z)
    return exempt, (min_i, min_j, max_i, max_j)


def leg_signature(ctx: NavContext, start: Point, goal: Point
                  ) -> Tuple[Cell, Cell, FrozenSet[str],
                             Tuple[int, int, int, int]]:
    """Everything of a route's endpoints the SEARCH depends on: the start
    cell, the goal cell, the exempt regions and the search box.

    Two legs with the same signature on the same context run the same
    search over the same cells (the endpoints themselves only enter the
    smoothing, never the A* answer). The end cells alone are not enough: two
    starts in one cell can lie on either side of a boundary, and that
    changes which places block."""
    start = finite_point(start, "start")
    goal = finite_point(goal, "goal")
    exempt, box = _exempt_and_box(ctx, start, goal)
    return (cell_of(*start), cell_of(*goal), frozenset(exempt), box)


class _Search:
    """Per-route view of the grid: bounds, exempt regions, blocking."""

    def __init__(self, ctx: NavContext, start: Point, goal: Point):
        self.ctx = ctx
        exempt, box = _exempt_and_box(ctx, start, goal)
        self.exempt: Set[str] = exempt
        self.blocking = [r for r in ctx.regions if r.lid not in self.exempt]
        # …and the same split kept as geometry, for the "the place wins"
        # tests below (:meth:`in_region`).
        self.exempt_regions = [r for r in ctx.regions if r.lid in self.exempt]
        # The PLATEAU half of them — the BUILT places (E1, § G5), the only
        # ones the STEEPNESS rule steps back for (:meth:`in_level_region`).
        # The passability exemption above is a different rule and keeps the
        # whole list.
        self.level_regions = [r for r in self.exempt_regions if r.built_floor]
        self.min_i, self.min_j, self.max_i, self.max_j = box
        self._blocked: Dict[Cell, bool] = {}
        self._steep: Dict[Cell, bool] = {}
        # Per-search memos of the two per-cell numbers A* asks for on every
        # relaxation: the ground height at the cell centre and the pace. Both
        # are pure functions of the cell for the life of this search, so a
        # memo changes no answer — it only stops the second, third, … asking.
        self._height: Dict[Cell, float] = {}
        self._factor: Dict[Cell, float] = {}
        # Cells A* closed — set by :func:`_astar`, read by its callers' logs.
        self.expansions = 0
        # Why the search found no route ("" = it did, or it never ran) and the
        # text of its give-up warning — set by :func:`_astar`/:func:`_give_up`.
        self.failure = ""
        self.detail = ""
        # Whether :func:`_give_up` writes its warning line (a route worker
        # reports the detail instead).
        self.log_give_up = True

    def in_bounds(self, cell: Cell) -> bool:
        return (self.min_i <= cell[0] <= self.max_i
                and self.min_j <= cell[1] <= self.max_j)

    def in_region(self, x: float, z: float) -> bool:
        """Does that point lie inside one of this route's EXEMPT boundaries?

        The routing half of "THE PLACE WINS" (decision 2026-08-13, the rule
        ``POST /play/pos`` walks by): painted terrain judges the WILDERNESS,
        not the inside of a placed location — neither its passability nor
        its pace.

        The exempt list is the whole list here, by invariant: every caller
        has ALREADY excluded the foreign boundaries when it gets this far.
        :meth:`blocked` asks only after the polygon/box test found no blocking
        boundary over the cell — and a centre inside a polygon means the
        polygon overlaps that cell — and :meth:`line_clear` asks only
        after the exact segment test, which a sample point inside a
        blocking boundary could never survive. Testing all of them would
        answer the same and cost the foreign ones per sample.
        """
        return any(_in_region_polygon(x, z, r) for r in self.exempt_regions)

    def in_level_region(self, x: float, z: float) -> bool:
        """Does that point lie inside an exempt boundary that STAMPS a
        plateau, i.e. a BUILT place (E1, § G5)?

        The steepness half of the exemption, and it is a NARROWER list than
        :meth:`in_region` on purpose: stepping back from
        the slope rule was only ever justified by the world grid being flat
        under the place, and since flattening is opt-in that is true of the
        flagged places alone. Under an unflagged one the authored landscape
        runs through, and a route judges it exactly like the ground outside —
        which is also what the walking gate of ``POST /play/pos`` does, since
        it never knew about placed locations at all.

        The same invariant :meth:`in_region` documents applies: the foreign
        boundaries are already gone by the time anybody asks.
        """
        return any(_in_region_polygon(x, z, r) for r in self.level_regions)

    def scope_at(self, x: float, z: float) -> str:
        """How far the terrain rule reaches at that point — over this route's
        EXEMPT boundaries, for the same invariant :meth:`in_region`
        documents (the foreign ones are already gone by the time anybody
        asks). The rule is :func:`_region_scope`."""
        return _region_scope(x, z, self.exempt_regions)

    def blocked(self, cell: Cell) -> bool:
        """A CELL is blocked by ``walk_bounds``, a blocker box, a barrier
        polygon, a foreign BOUNDARY overlapping it, or by impassable terrain at
        its centre OUT IN THE WILDERNESS — cells outside the search box count
        as blocked so A* cannot wander off.

        Hard blockers (Harte Grenzen B3):
        * ``walk_bounds`` (when set) and rotated ``blocker_boxes`` inflated by
          :data:`AGENT_RADIUS_M` (0.3 m) block everywhere, including inside a
          route's own exempt location;
        * ``barriers`` block when the cell centre lies within
          :data:`AGENT_RADIUS_M` of the polygon AND either ``inside_places`` is
          True or the centre lies outside this route's exempt locations.
        Between two hard blockers, inflating both leaves ``gap - 0.6 m`` for
        cell centres; on 1 m cells an axis-aligned gap ``>= 1.6 m`` always
        retains at least one free cell row, ``< 0.6 m`` never does, and
        ``0.6..1.6 m`` depends on grid alignment.

        Boundaries are tested against the whole cell square, not against
        its centre: a building may cover most of a cell without touching
        the centre, and a step between two such cells would walk through
        the wall.

        THE PLACE WINS (decision 2026-08-13, the same rule the walking gate
        of ``POST /play/pos`` applies). For a FOREIGN boundary the rule
        changes nothing — a cell whose centre lies inside it is hit by the
        polygon/box test above anyway. It matters for the EXEMPT ones, the
        boundaries of this route's own start and goal: there the terrain
        probe at the cell centre was the one thing that could still veto,
        and it vetoed exactly the case the walking rule now accepts — a
        location placed on painted rock or water (a hall on a plateau, a
        village on a lake). Nobody could be routed to it while its avatar
        walks around in it freely, which is the two movement models
        disagreeing about the same square metre.

        THE PASSABILITY EXEMPTION IS UNCONDITIONAL — it does NOT ask whether
        the place is built. Painted ground judges the world BETWEEN the places
        whether or not a place stamps its own; being built only ever says who
        moved the height field (E1, § G5). The steepness question below is the
        one that follows it.
        """
        hit = self._blocked.get(cell)
        if hit is None:
            if not self.in_bounds(cell):
                hit = True
            else:
                bindex = self.ctx.blocker_index()
                px, pz = cell_centre(cell)
                if bindex.outside_walk_bounds(px, pz, rim_ok=False):
                    hit = True
                else:
                    cand_boxes, cand_barriers, _ = (
                        bindex.candidates_near(px, pz, px, pz)
                        if bindex.has_any else ([], [], [])
                    )
                    box = cell_box(cell)
                    if cand_boxes and self._point_hits_boxes(px, pz, cand_boxes):
                        hit = True
                    # The prefetched bounds reject first: most cells miss most
                    # places, and a box/box compare costs four comparisons where
                    # the exact polygon test walks every edge.
                    elif any(not (r.bounds[0] > box[2] or r.bounds[2] < box[0]
                                  or r.bounds[1] > box[3] or r.bounds[3] < box[1])
                             and polygon_hits_aabb(r.points, *box)
                             for r in self.blocking):
                        hit = True
                    elif cand_barriers and self._point_hits_barriers(
                        px, pz, cand_barriers
                    ):
                        hit = True
                    elif self.ctx.cell_terrain(cell)[0]:
                        hit = self.too_steep(cell)
                    else:
                        # Impassable ground — only a wilderness cell dies of it.
                        # The point test runs LAST on purpose: it costs one pass
                        # over the exempt boundaries and is reached only by the
                        # few cells the terrain would refuse. A cell that
                        # survives it lies inside a place — and is STILL asked
                        # for its steepness, exactly like the passable-ground
                        # branch above.
                        hit = (not self.in_region(px, pz)
                               or self.too_steep(cell))
            self._blocked[cell] = hit
        return hit

    @staticmethod
    def _point_hits_boxes(
        px: float, pz: float, boxes: Sequence[Dict[str, Any]]
    ) -> bool:
        from app.core.walk_blockers import point_in_box
        for b in boxes:
            if point_in_box(b, px, pz, inflate=AGENT_RADIUS_M):
                return True
        return False

    def _point_hits_barriers(
        self,
        px: float,
        pz: float,
        barriers: Sequence[Tuple[bool, "_PolygonShape"]],
    ) -> bool:
        in_own: Optional[bool] = None
        for inside_places, shape in barriers:
            if not inside_places:
                if in_own is None:
                    in_own = self.in_region(px, pz)
                if in_own:
                    continue
            # == polygon_distance(px, pz, pts) <= AGENT_RADIUS_M + 1e-12
            if shape.near(px, pz, AGENT_RADIUS_M + 1e-12):
                return True
        return False

    def segment_blocked(self, a: Point, b: Point, *,
                        box_inflate: float = AGENT_RADIUS_M) -> bool:
        """Whether straight segment ``a -> b`` hits a hard walk blocker.

        ``box_inflate`` grows the blocker boxes (default the body radius);
        the rescue side test of :meth:`nearest_free` passes 0 to test the
        physical boxes.

        Shared by A* neighbour transitions (so a 0.2-0.3 m ribbon lying between
        two free cell centres cannot be stepped across) and :meth:`line_clear`
        during string-pulling:

        * ``walk_bounds`` set and ``a -> b`` crosses or touches a ring edge;
        * ``walk_blockers.segment_hits_box(..., inflate=box_inflate)`` on a
          candidate box;
        * ``segment_hits_polygon`` on a candidate barrier: immediately blocked
          when ``inside_places`` is True, otherwise sampled at
          :data:`BARRIER_STEP_M` (0.1 m) and blocked as soon as a sample lies
          inside the barrier polygon and outside this route's exempt locations.
        """
        bindex = self.ctx.blocker_index()
        if not bindex.has_any:
            return False
        ax, az = a
        bx, bz = b
        min_x = ax if ax < bx else bx
        max_x = bx if ax < bx else ax
        min_z = az if az < bz else bz
        max_z = bz if az < bz else az
        cand_boxes, cand_barriers, cand_edges = bindex.candidates_near(
            min_x, min_z, max_x, max_z
        )
        if cand_edges and _segment_hits_ring_edges(ax, az, bx, bz, cand_edges):
            return True
        if cand_boxes:
            from app.core.walk_blockers import segment_hits_box
            for box in cand_boxes:
                if segment_hits_box(ax, az, bx, bz, box, inflate=box_inflate):
                    return True
        if cand_barriers:
            length: Optional[float] = None
            steps = 0
            for inside_places, shape in cand_barriers:
                # == segment_hits_polygon(ax, az, bx, bz, pts)
                if not shape.segment_touches(ax, az, bx, bz):
                    continue
                if inside_places:
                    return True
                if length is None:
                    length = math.hypot(bx - ax, bz - az)
                    steps = max(1, int(math.ceil(length / BARRIER_STEP_M)))
                for k in range(steps + 1):
                    t = k / steps
                    px = ax + (bx - ax) * t
                    pz = az + (bz - az) * t
                    if shape.contains(px, pz) and not self.in_region(px, pz):
                        return True
        return False

    def too_steep(self, cell: Cell) -> bool:
        """Is the GROUND under this cell too steep to stand on (E8 task 4)?

        The same rule the walking gate applies (``relief.slope_blocks``, § A15
        no. 8) and the same limits, so a route never leads a traveller
        somewhere ``POST /play/pos`` would refuse to let an avatar walk. What
        differs is only what is measured, and it has to: a walk report compares
        two REPORTED points, a cell has no direction. So the cell is judged by
        the STEEPNESS OF THE GROUND AT ITS CENTRE — the central difference over
        ``STEEP_SPAN_CELLS`` cells to either side per axis
        (``s = STEEP_SPAN_CELLS · NAV_CELL_M`` = 2 m)::

            rise = hypot(h(x+s, z) − h(x−s, z),  h(x, z+s) − h(x, z−s))
            run  = 2 · STEEP_SPAN_CELLS · NAV_CELL_M

        A CENTRAL difference, not the distance to the worst neighbour, and that
        is the whole design of this predicate: one-sided, every flat cell at
        the FOOT of a cliff would inherit the cliff's slope and the shore of
        every lake would stop being walkable. Central, the number is the slope
        of the ground one stands on, which is the thing the rule is about. The
        run is 4 m (decoupled from the 1 m cell step), so the STEP half of
        ``slope_blocks`` never fires here — over 4 m a height change is a hill,
        never a kerb.

        TWO EXEMPTIONS, both of them rules this file already lives by:

        * INSIDE A **BUILT** PLACE nothing is measured (the place wins). The
          world grid is stamped flat under such a place anyway (E1, § G5), so
          this only matters at the rim, where the plateau's own ramp would
          otherwise wall its location in. Since "Ein Boden" it is the places
          that DRAW A BUILT FLOOR alone — ``models.heightfield.
          draws_built_floor``, the very rule the bake stamps by: under a
          NATURAL place (a lake, a clearing) the authored landscape runs on,
          so there is real ground to judge and the rule judges it, the same
          ground the walking gate of ``POST /play/pos`` judges. A natural
          location drawn onto a steep slope can therefore be unroutable; that
          is the authoring consequence, and the cure is to give it a floor.
        * AT AN OPENING nothing is measured either (``OPENING_EXEMPT_M``) —
          the ramp-end exemption of the walking gate. A place on a plateau is
          entered exactly where its ground steps up.
        """
        ctx = self.ctx
        if not ctx.has_relief:
            return False
        hit = self._steep.get(cell)
        if hit is not None:
            return hit
        self._steep[cell] = hit = self._measure_steep(cell)
        return hit

    def cell_height(self, cell: Cell) -> float:
        """Ground height at the CENTRE of a cell, memoized for this search.

        The one height reading of the hot loop: A*'s climb term and the
        steepness test both ask for cell centres (the steepness test's four
        samples ``STEEP_SPAN_CELLS`` cells away are cell centres as well), so
        each centre is read from the tiles once per search instead of up to
        six times."""
        hit = self._height.get(cell)
        if hit is None:
            hit = self._height[cell] = self.ctx.height_at(*cell_centre(cell))
        return hit

    def _measure_steep(self, cell: Cell) -> bool:
        """:meth:`too_steep` without the memo — the arithmetic itself."""
        ctx = self.ctx
        cx, cz = cell_centre(cell)
        if self.in_level_region(cx, cz) or ctx.near_opening(cx, cz):
            return False
        from app.core.relief import slope_blocks
        s = STEEP_SPAN_CELLS
        run = 2.0 * s * NAV_CELL_M
        # The samples s cells to either side are cell centres
        # ((i ± s + 0.5)·c == (i + 0.5)·c ± s·c exactly — integers and halves).
        i, j = cell
        d_x = self.cell_height((i + s, j)) - self.cell_height((i - s, j))
        d_z = self.cell_height((i, j + s)) - self.cell_height((i, j - s))
        return slope_blocks(math.hypot(d_x, d_z), run, ctx.max_step_m,
                            ctx.max_slope_deg)

    def factor(self, cell: Cell) -> float:
        """Speed of a cell — the TERRAIN's, into an OPEN place as well.

        THE PACE OF THE TOPMOST TERRAIN REACHES AS FAR AS THE SKY DOES
        (finding 3 of the E8 acceptance, 2026-08-13; reach decided in round
        2). The PASSABILITY half of "the place wins" stays exactly as it was
        (:meth:`blocked`) — a place on rock has to stay reachable — but the
        pace is a property of the ground one crosses, and a village painted
        onto a lake is waded through whether the walker is a routed NPC or an
        avatar. A BUILDING boundary is the other half of the decision: it
        brings its own floor and pays the neutral 1.0.

        The rules are ``terrain_query.ground_scope`` and
        ``terrain_query.effective_speed_factor`` — this method supplies the
        lookup and the cached cell reading, nothing else.
        """
        hit = self._factor.get(cell)
        if hit is None:
            hit = self._factor[cell] = effective_speed_factor(
                self.ctx.cell_terrain(cell)[1],
                self.scope_at(*cell_centre(cell)))
        return hit

    def nearest_free(self, cell: Cell,
                     point: Optional[Point] = None) -> Optional[Cell]:
        """The cell itself, or the closest passable cell within
        ``RESCUE_RADIUS_CELLS`` (Chebyshev), or None.

        THE RESCUE STAYS ON THE POINT'S SIDE OF A HARD BLOCKER (B3 fix
        round). With ``point`` (the true endpoint, as :func:`route_detailed`
        passes it) a candidate only counts when
        ``segment_blocked(point, candidate centre)`` is False — otherwise a
        point 0.2 m east of a thin barrier whose cell centre lies in the
        barrier would be "rescued" to the cell west of it, and the route would
        start on the wrong side of the wall. Two exceptions, where that test
        cannot judge and every candidate counts as before:

        * the point lies OUTSIDE ``walk_bounds`` or on its rim
          (``outside_walk_bounds(rim_ok=False)``) — every way in crosses the
          ring, and rescuing inward is the point of the rescue;
        * the point lies IN A HARD BLOCKER ITSELF:
          ``segment_blocked(point, point, box_inflate=0)`` — inside the
          PHYSICAL box (not the box grown by ``AGENT_RADIUS_M``), inside a
          barrier polygon that applies here, or on a ring edge. From there no
          side can be judged.

        THE SIDE TEST USES THE PHYSICAL BOXES (B3 fix round 2). A point in
        the 0.3 m margin of a thin box (a figure standing beside a blocking
        wall) is outside the box itself; tested against the grown box, every
        segment from it would hit, so the side test could not tell east from
        west and the scan order picked the cell behind the wall. Against the
        un-grown box the segment to a candidate on the point's own side stays
        clear and the one through the wall does not. Barriers and ring edges
        are tested un-grown by :meth:`segment_blocked` anyway.

        The point's OWN cell passes the same side test: when it is free but
        the stretch point -> its centre crosses a blocker (a diagonal ribbon
        clipping the cell corner), the scan looks for a cell on the point's
        side instead.

        Without ``point`` (or without any hard blocker) the rescue is the
        plain nearest free cell. Among equally near candidates the first in
        scan order wins (``di`` then ``dj`` from ``-RESCUE_RADIUS_CELLS``)."""
        guard = point is not None and not self._rescue_unguarded(point)
        if not self.blocked(cell) and not (
                guard and self.segment_blocked(
                    point, cell_centre(cell), box_inflate=0.0)):
            return cell
        best: Optional[Cell] = None
        best_d = 0.0
        for di in range(-RESCUE_RADIUS_CELLS, RESCUE_RADIUS_CELLS + 1):
            for dj in range(-RESCUE_RADIUS_CELLS, RESCUE_RADIUS_CELLS + 1):
                dist = math.hypot(di, dj)
                if best is not None and dist >= best_d:
                    continue
                cand = (cell[0] + di, cell[1] + dj)
                if self.blocked(cand):
                    continue
                if guard and self.segment_blocked(
                        point, cell_centre(cand), box_inflate=0.0):
                    continue
                best, best_d = cand, dist
        return best

    def _rescue_unguarded(self, point: Point) -> bool:
        """The two exceptions of :meth:`nearest_free` (True = no side test)."""
        bindex = self.ctx.blocker_index()
        if not bindex.has_any:
            return True
        if bindex.outside_walk_bounds(point[0], point[1], rim_ok=False):
            return True
        return self.segment_blocked(point, point, box_inflate=0.0)

    def line_clear(self, a: Point, b: Point) -> bool:
        """Whether the straight segment a→b is walkable.

        Foreign boundaries are tested EXACTLY (segment vs. polygon, edge by
        edge) — sampling misses the sub-metre corner clip that a
        straightened segment produces. Terrain is sampled every
        ``LOS_STEP_M`` metres (both endpoints included), the same
        resolution the raster itself works at — and, like
        :meth:`blocked`, it only judges samples OUT IN THE WILDERNESS
        (the place wins, for ALL exempt boundaries — the passability
        exemption does not ask ``built_floor``). Without that the
        straightening would still break on the ground inside the start/goal
        location and leave the polyline zig-zagging over cell centres A* had
        already accepted.

        THE STEEPNESS IS ASKED HERE TOO (E8 task 4). The cost guard of
        :func:`_smooth` alone would not do: it weighs a shortcut against a
        detour, and a short scramble over a cliff can weigh less than a long
        way round it — while a traveller sent over that cliff is refused by
        the very rule the route was planned with. So a shortcut across a cell
        the search itself would not enter is not walkable, full stop. That
        question goes through :meth:`too_steep`, so it steps back only inside
        a LEVELLING place — a shortcut through an unflagged place crosses
        the authored slope and is judged on it.
        """
        for region in self.blocking:
            if segment_hits_polygon(a[0], a[1], b[0], b[1], region.points):
                return False
        if self.segment_blocked(a, b):
            return False
        relief = self.ctx.has_relief
        length = math.dist(a, b)
        steps = max(1, int(math.ceil(length / LOS_STEP_M)))
        for k in range(steps + 1):
            t = k / steps
            px, pz = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            if not self.ctx.terrain_at(px, pz)[0] \
                    and not self.in_region(px, pz):
                return False
            if relief and self.too_steep(cell_of(px, pz)):
                return False
        return True


# ── routing ─────────────────────────────────────────────────────────────

def _astar(search: _Search, start_cell: Cell, goal_cell: Cell,
           max_expansions: Optional[int] = None,
           max_seconds: Optional[float] = None) -> Optional[List[Cell]]:
    """8-neighbour A*; cost per step = metres / speed_factor of the entered
    cell PLUS the climb between the two cell centres, heuristic = octile
    distance / best catalog factor (admissible).

    THE CLIMB IS A PENALTY, NEVER A BONUS (E8 task 4,
    ``SLOPE_COST_S_PER_M``): the heuristic knows nothing about the relief, so
    it stays a lower bound only as long as every height term ADDS. A downhill
    discount would make it overestimate, and A* would return the first route it
    stumbled over instead of the cheapest one. That is also why the penalty is
    the absolute rise: a route that saved time going down a mountain would not
    be the same route coming back up.

    THE SEARCH HAS A BUDGET (2026-11-25): at most ``max_expansions`` closed
    cells (default :data:`NAV_MAX_EXPANSIONS`) and ``max_seconds`` of CPU
    time of the searching thread (``time.thread_time``, default
    :data:`NAV_MAX_SECONDS`) — time spent waiting for the GIL behind another
    thread does not count, so a busy process does not turn a valid long route
    into no route. Past either it gives up with
    None — the "no route" every caller already handles — and ONE warning line.
    Without it an unreachable goal walks the whole world box (millions of
    cells) and a single route held a thread for over half an hour.

    It YIELDS THE GIL every :data:`NAV_YIELD_EVERY` expansions
    (``time.sleep(0)``): a pure-Python search that never blocks starves every
    other thread of the process, which pays up to the interpreter's switch
    interval for each GIL re-acquisition. The count of closed cells is left on
    the search as ``search.expansions``."""
    search.expansions = 0
    if start_cell == goal_cell:
        return [start_cell]
    limit = NAV_MAX_EXPANSIONS if max_expansions is None else max_expansions
    budget_s = NAV_MAX_SECONDS if max_seconds is None else max_seconds
    started = time.monotonic()
    started_cpu = time.thread_time()
    inv_best = 1.0 / max(search.ctx.best_factor, MIN_SPEED_FACTOR)
    relief = search.ctx.has_relief
    bindex = search.ctx.blocker_index()
    has_blockers = bindex.has_any

    def heuristic(cell: Cell) -> float:
        dx = abs(cell[0] - goal_cell[0])
        dz = abs(cell[1] - goal_cell[1])
        octile = NAV_CELL_M * (max(dx, dz) + (_SQRT2 - 1.0) * min(dx, dz))
        return octile * inv_best

    counter = itertools.count()
    open_heap = [(heuristic(start_cell), next(counter), start_cell)]
    came: Dict[Cell, Cell] = {}
    g_score: Dict[Cell, float] = {start_cell: 0.0}
    closed: Set[Cell] = set()
    expansions = 0

    while open_heap:
        _f, _n, cell = heapq.heappop(open_heap)
        if cell in closed:
            continue
        if cell == goal_cell:
            search.expansions = expansions
            path = [cell]
            while cell in came:
                cell = came[cell]
                path.append(cell)
            path.reverse()
            return path
        if expansions >= limit:
            _give_up(search, start_cell, goal_cell, expansions, started,
                     f"expansion budget {limit}", "expansions")
            return None
        expansions += 1
        if expansions % NAV_YIELD_EVERY == 0:
            search.expansions = expansions
            if time.thread_time() - started_cpu > budget_s:
                _give_up(search, start_cell, goal_cell, expansions, started,
                         f"time budget {budget_s:g} s", "seconds")
                return None
            time.sleep(0)
        closed.add(cell)
        base_g = g_score[cell]
        here_h = search.cell_height(cell) if relief else 0.0
        cx, cz = cell_centre(cell)
        near_blockers = (
            has_blockers
            and bindex.has_candidates_near(
                cx - NAV_CELL_M, cz - NAV_CELL_M,
                cx + NAV_CELL_M, cz + NAV_CELL_M,
            )
        )
        for di, dj in _NEIGHBOURS:
            nxt = (cell[0] + di, cell[1] + dj)
            if nxt in closed or search.blocked(nxt):
                continue
            if di and dj:
                # No corner-cutting: squeezing diagonally between two
                # blocked cells would walk through a wall.
                if (search.blocked((cell[0] + di, cell[1]))
                        or search.blocked((cell[0], cell[1] + dj))):
                    continue
                step = NAV_CELL_M * _SQRT2
            else:
                step = NAV_CELL_M
            if near_blockers and search.segment_blocked((cx, cz), cell_centre(nxt)):
                continue
            climb = 0.0
            if relief:
                climb = SLOPE_COST_S_PER_M * abs(
                    search.cell_height(nxt) - here_h)
            tentative = base_g + step / search.factor(nxt) + climb
            if tentative < g_score.get(nxt, math.inf):
                g_score[nxt] = tentative
                came[nxt] = cell
                heapq.heappush(open_heap,
                               (tentative + heuristic(nxt), next(counter),
                                nxt))
    search.expansions = expansions
    search.failure = "exhausted"
    return None


def _give_up(search: _Search, start_cell: Cell, goal_cell: Cell,
             expansions: int, started: float, which: str,
             failure: str) -> None:
    """The ONE warning line of a search that ran out of budget.

    The text is also left on the search as ``search.detail`` (with the
    reason ``failure``), and the line is only written while
    ``search.log_give_up`` holds — a route worker hands the text back
    instead of logging it in its own process."""
    search.expansions = expansions
    fmt = ("Route search gave up (%s): start %s -> goal %s, %d expansions, "
           "%.1f s — answering no route")
    args = (which, cell_centre(start_cell), cell_centre(goal_cell), expansions,
            time.monotonic() - started)
    search.failure = failure
    search.detail = fmt % args
    if search.log_give_up:
        logger.warning(fmt, *args)


def _segment_cost(ctx: NavContext, a: Point, b: Point) -> float:
    """Game-seconds for one straight segment at 1 m/s — the sampling rule
    documented on :func:`segment_costs` (midpoints of ``n`` equal parts).

    EVERY sample pays the TERRAIN's pace (finding 3, 2026-08-13,
    ``terrain_query.effective_speed_factor``), a sample inside an AREA
    location included — a journey through a village on a lake honestly wades.
    A BUILDING boundary pays the neutral 1.0, and so does a factor-0 ground
    under an area location; that is what keeps a journey through a hall on
    rock from taking ten times as long as walking the same hall does. There
    is no route context at cost time, so ALL placed boundaries count; a baked
    polyline never crosses a foreign one anyway (``blocked`` and
    ``line_clear`` saw to that), so the two readings answer the same.

    THE CLIMB IS PAID HERE TOO (E8 task 4), per part and over the part's own
    two ends, so the sum is the total up-and-down along the segment rather
    than the difference between its endpoints — a segment over a ridge costs
    the ridge. Two things hang on it: a journey over a mountain honestly takes
    longer than the flat metres suggest, and the string-pulling
    (:func:`_smooth`) can no longer straighten a slope detour away, because
    the shortcut it compares against now carries the hill it would cross.
    """
    length = math.dist(a, b)
    if length <= 0.0:
        return 0.0
    n = max(1, int(math.ceil(length / COST_STEP_M)))
    part = length / n
    relief = ctx.has_relief
    total = 0.0
    for k in range(n):
        t = (k + 0.5) / n
        px, pz = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        total += part / effective_speed_factor(
            ctx.terrain_at(px, pz)[1], _region_scope(px, pz, ctx.regions))
        if relief:
            t0, t1 = k / n, (k + 1) / n
            h0 = ctx.height_at(a[0] + (b[0] - a[0]) * t0,
                               a[1] + (b[1] - a[1]) * t0)
            h1 = ctx.height_at(a[0] + (b[0] - a[0]) * t1,
                               a[1] + (b[1] - a[1]) * t1)
            total += SLOPE_COST_S_PER_M * abs(h1 - h0)
    return total


def _dedupe(points: List[Point]) -> List[Point]:
    out: List[Point] = []
    for pt in points:
        if not out or math.dist(out[-1], pt) > 1e-9:
            out.append(pt)
    return out


def _smooth(search: _Search, points: List[Point]) -> List[Point]:
    """String-pulling: drop a waypoint when the straight line from its
    predecessor to its successor is walkable AND not more expensive than
    the two segments it replaces. Repeated until stable, so a corridor of
    cell centres collapses to the few real corners.

    The cost guard is what keeps A*'s terrain work: a shortcut is always
    SHORTER, but a shortcut through a swamp can still cost more time than
    the detour around it — a purely geometric string-pull would silently
    undo every detour the search made for a slow-but-passable area.
    """
    ctx = search.ctx
    out = list(points)
    changed = True
    while changed and len(out) > 2:
        changed = False
        i = 0
        while i + 2 < len(out):
            # line_clear first: it exits at the first blocked sample, while
            # the cost guard always samples the whole segment. In a maze
            # most candidates are blocked, so the order is worth an order
            # of magnitude.
            if search.line_clear(out[i], out[i + 2]):
                detour = (_segment_cost(ctx, out[i], out[i + 1])
                          + _segment_cost(ctx, out[i + 1], out[i + 2]))
                shortcut = _segment_cost(ctx, out[i], out[i + 2])
                # Relative epsilon: collinear points must still collapse
                # despite float noise in the sampling sums.
                if shortcut <= detour * (1.0 + 1e-9) + 1e-9:
                    del out[i + 1]
                    changed = True
                    continue
            i += 1
    return out


class RouteResult(NamedTuple):
    """What one search answered (:func:`route_detailed`).

    ``points`` is :func:`route`'s answer. ``failure`` is "" for a route
    and otherwise why there is none: "no_endpoint" (no free cell near the
    start or the goal), "exhausted" (the reachable cells ran out), or a
    budget, "expansions" / "seconds". The route worker adds its own reasons
    ("timeout", "crashed", "queue_timeout", "unavailable"). ``detail`` is
    the text of the give-up warning ("" except for a budget)."""

    points: Optional[List[Point]]
    expansions: int
    failure: str
    detail: str


#: Failures that the same search on the same context answers again, every
#: time — the time budget is not one of them (it depends on the machine).
DETERMINISTIC_FAILURES = frozenset({"no_endpoint", "exhausted", "expansions"})


def route(start_xz: Any, goal_xz: Any,
          ctx: Optional[NavContext] = None, *,
          max_expansions: Optional[int] = None,
          max_seconds: Optional[float] = None) -> Optional[List[Point]]:
    """Walkable polyline from start to goal in world metres, or None.

    The first waypoint is always the real start point and the last the real
    goal point (a rescued endpoint keeps its true position — the character
    stands where it stands). Everything in between are the corners left
    after the line-of-sight smoothing. ``None`` means unreachable: no
    passable cell near an endpoint, or no route inside the search box.

    Resolution caveat & guaranteed passage width: regular TERRAIN is judged at
    cell centres (and at 0.5 m samples along a smoothed segment), whereas
    building outlines, rotated ``blocker_boxes``, ``barriers`` and
    ``walk_bounds`` are tested geometrically against both cell steps and
    smoothed segments (so even a 0.3 m barrier ribbon between two cell centres
    blocks). Inflating two blockers by :data:`AGENT_RADIUS_M` (0.3 m) leaves a
    ``(gap - 0.6 m)`` band for cell centres; on 1 m cells an axis-aligned band
    ``>= 1.0 m`` always contains a cell row, so an axis-aligned gap ``>= 1.6 m``
    is always passable, ``< 0.6 m`` is never passable, and ``0.6..1.6 m``
    depends on grid alignment.

    :func:`route_detailed` is the same search with its reason for "no route".
    """
    return route_detailed(start_xz, goal_xz, ctx,
                          max_expansions=max_expansions,
                          max_seconds=max_seconds).points


def route_detailed(start_xz: Any, goal_xz: Any,
                   ctx: Optional[NavContext] = None, *,
                   max_expansions: Optional[int] = None,
                   max_seconds: Optional[float] = None,
                   log_give_up: bool = True) -> RouteResult:
    """:func:`route` plus the closed cells and why there is no route
    (:class:`RouteResult`). ``log_give_up=False`` only suppresses the
    give-up warning line; its text still comes back as ``detail``."""
    start = finite_point(start_xz, "start")
    goal = finite_point(goal_xz, "goal")
    if ctx is None:
        ctx = build_nav_context()
    if ctx.blocker_index().outside_walk_bounds(goal[0], goal[1], rim_ok=True):
        return RouteResult(None, 0, "no_endpoint", "")
    search = _Search(ctx, start, goal)
    search.log_give_up = log_give_up

    start_cell = search.nearest_free(cell_of(*start), start)
    goal_cell = search.nearest_free(cell_of(*goal), goal)
    if start_cell is None or goal_cell is None:
        return RouteResult(None, 0, "no_endpoint", "")

    cells = _astar(search, start_cell, goal_cell,
                   max_expansions=max_expansions, max_seconds=max_seconds)
    if cells is None:
        return RouteResult(None, search.expansions, search.failure,
                           search.detail)

    # Real endpoints + every cell centre; the smoothing throws away what the
    # straight line covers anyway (in an empty world: everything).
    points = _dedupe([start] + [cell_centre(c) for c in cells] + [goal])
    # Dedupe again: smoothing a start==goal route collapses to two identical
    # points, and "already there" must be ONE waypoint, not a zero-length
    # segment the journey engine would have to special-case.
    points = _dedupe(_smooth(search, points))
    return RouteResult([(round(x, 2), round(z, 2)) for x, z in points],
                       search.expansions, "", "")


def segment_costs(waypoints: Sequence[Point],
                  ctx: Optional[NavContext] = None) -> List[float]:
    """Game-seconds per segment at 1 m/s (Task 2 divides by the world speed).

    Sampling rule: a segment of length L is split into
    ``n = max(1, ceil(L / COST_STEP_M))`` equal parts and the terrain factor
    is read at the MIDPOINT of each part (midpoints, not endpoints — a
    waypoint typically sits exactly on a terrain border, where the reading
    is a coin flip). The cost is the sum of ``(L / n) / factor``, i.e. the
    length divided by the harmonic mean of the sampled factors. THE FACTOR IS
    THE TERRAIN'S out in the open and inside an AREA location (finding 3,
    2026-08-13); a building boundary and a factor-0 ground under an area
    location pay the neutral 1.0.
    """
    if ctx is None:
        ctx = build_nav_context()
    costs: List[float] = []
    for i in range(len(waypoints) - 1):
        a = finite_point(waypoints[i], "waypoint")
        b = finite_point(waypoints[i + 1], "waypoint")
        costs.append(_segment_cost(ctx, a, b))
    return costs
