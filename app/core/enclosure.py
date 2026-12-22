"""Enclosure check for player walkability (Harte Grenzen, B4).

Pure read-only analysis answering whether the walkable region around a start
point ``(x, z)`` is completely enclosed for a player figure, and if not, where
the leaks lie and how wide they are.

Player collision model and Minkowski inflation
----------------------------------------------
A player figure is modelled as a circle of radius :data:`FIGURE_RADIUS_M`
(0.3 m, diameter 0.6 m — passages narrower than 0.6 m are impassable). Instead
of sliding a disc across the plane, obstacles are inflated by 0.3 m and a
single point is flooded over a square raster of step :data:`CELL_M` (0.25 m),
evaluating each cell at its centre ``(min_x + (i + 0.5)*c, min_z + (j + 0.5)*c)``.

The five wall rules (recorded per wall cell in priority order):

1. ``bounds`` — **Outer world ring**: ``walk_bounds`` is present (and
   ``use_walk_bounds`` is ``True``) and the point lies outside the ring OR
   strictly closer than 0.3 m to one of the ring's edges.
2. ``prop`` — **Blocking props**: the point lies inside a blocker box from
   ``walk_blockers`` with ``inflate=0.3`` (applies everywhere, inside placed
   locations included).
3. ``barrier`` — **Barriers**: the distance from the point to a barrier polygon
   is ``<= 0.3`` m (interior distance is 0) AND (``inside_places`` is ``True``
   OR the point lies inside no placed location).
4. ``terrain`` — **Terrain**: the walk passability reading
   (:func:`app.core.terrain_query.passability_at`, overlay rule included) is
   impassable AND the point lies inside no placed location. Terrain is NOT
   inflated because impassable ground is areal.
5. ``place`` — **Location hulls**: for every placed location with a valid
   boundary that is fenced (:func:`app.core.boundary_entry.fenced`) OR is a
   building (``not is_area_location(loc)``), the boundary ring is a wall
   wherever a point lies closer than 0.3 m to a wall segment. Wall segments are
   the ring edges with every ``boundary_openings`` interval (opening centre
   ``+/- width_m / 2`` along its edge) cut out. The location interior remains
   walkable; ``doorways`` do NOT count as openings here; an unfenced open area
   location is not a wall.

Slope and height are intentionally NOT checked.

Raster resolution and detection limits
--------------------------------------
An obstacle gap of geometric width ``g`` leaves an inflated free band of width
``g - 2 * FIGURE_RADIUS_M = g - 0.6`` m:

* ``g < 0.6`` m (band ``< 0``): never contains a free cell centre in any grid
  alignment — always sealed.
* ``g >= 0.85`` m at ``CELL_M = 0.25`` m (axis-aligned band ``>= 0.25`` m):
  contains at least one row or column of cell centres in EVERY grid alignment —
  always detected.
* ``0.6 <= g < 0.85`` m (band ``0 .. 0.25`` m): whether a cell centre falls
  into the band depends on the alignment of the raster relative to the gap.
* Diagonal bands under 4-connected flooding: a 4-connected flood steps only
  horizontally and vertically, so traversing a 45-degree diagonal free band
  requires adjacent orthogonal centres to stay inside the band, i.e. a free
  band width of at least ``CELL_M * sqrt(2)`` (approx. ``0.354`` m at
  ``CELL_M = 0.25`` m, corresponding to ``g >= 0.954`` m).
* Diagonal leaks are reported up to ~0.35 m too NARROW: their cross run is
  counted in whole diagonal steps of ``CELL_M * sqrt(2)`` (approx. 0.354 m),
  so ``width_m`` of a diagonal gap can fall short of the geometric gap by up to
  one such step (axis-aligned gaps stay within ``+/- CELL_M``).

Leak extraction
---------------
When the flooded region reaches the search-box border, leaks are extracted
one at a time on a working copy of the free raster:

1. **Climb** — from the start cell, climb the wall-clearance field (exact
   squared cell distance to the nearest wall cell, capped at
   :data:`CLEARANCE_CAP_M`) to a local maximum, the *peak*: repeatedly
   breadth-first search the plateau of the current clearance (4-connected,
   neighbour order west, east, south, north) and step to the highest
   neighbour of the first plateau cell that has a strictly higher one; stop at
   the cap or when the plateau has no higher neighbour. This removes the
   *start niche*: a start 0.4 m in front of a wall climbs into the open area
   and is treated exactly like a start in its middle.
2. **Widest path** — a 4-connected path from the peak to the box border that
   maximises its minimum clearance (bucketed Dial search, FIFO within a level).
3. **Constriction** — the path cells AFTER the peak with minimum clearance
   (the start niche never counts). Consecutive runs of such cells form
   segments; each segment offers its middle cell first, then cells by distance
   from the middle (the border-side one first on a tie); the segment whose
   first usable candidate has the shortest cross run wins.
   *Tie at the cap* (minimum clearance equals the cap, i.e. the opening is
   wider than ``2 * (CLEARANCE_CAP_M + FIGURE_RADIUS_M) = 10.6`` m): the
   constriction is the path cell with the shortest CLOSED cross run. Example:
   a 12 m opening in a 1 m thick wall leaves an inflated band of
   ``12 - 0.6 = 11.4`` m holding 46 cell centres (``46 * 0.25 = 11.5`` m), so
   ``width_m = 11.5 + 0.6 = 12.1`` (12.0 +/- 0.25); every other path cell has
   a longer closed run (29.5 m across a 30 m courtyard) or only open runs.
4. **Cross run** — the shortest straight free run through the constriction
   along the 4 axes (horizontal, vertical, both diagonals). A run is *closed*
   when both ends meet a wall cell, *open* when an end meets the box edge;
   closed runs are preferred. A run that contains the start cell or one of its
   8 neighbours is never used, so the start can never be sealed in.
   ``width_m = run length + 2 * FIGURE_RADIUS_M``; the position is the run
   midpoint. The run is sealed (made wall) and the start is flooded again.

The loop stops when the start region is sealed (``more_leaks = False``) or
when no sealable constriction exists (``more_leaks = True``):

* *Open area*: the widest path from the peak never drops below the peak's own
  clearance (below the cap), or at the cap no path cell has a closed cross run.
  Then the start's area reaches the box border without any constriction
  narrower than itself. Example — empty world, 50 x 50 m box: no wall cell, so
  every clearance equals the cap, the peak is the start, and every cross run
  ends at the box edge (open) -> ``sealed False``, ``leaks []``,
  ``more_leaks True``.
* *Start inside an opening*: the start belongs to the side whose higher
  ground the climb reaches first (fewest plateau steps; ties by neighbour
  order). On the enclosed side the opening is reported like from any other
  start, its seal shifted along the passage to stay clear of the start's 3 x 3
  neighbourhood (the leak position may move by a few cells along the passage,
  the width is unchanged); on the open side the result is the open area above.
  If every candidate run touches the start's neighbourhood, the loop stops.
* ``max_leaks`` reached while still open, or the time budget ran out
  (``truncated = True``).
"""

from collections import deque
from dataclasses import dataclass, field
import math
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from app.core.terrain_types import overlay_kinds_of
from app.core.walk_blockers import box_corners
from app.core.world_geometry import polygon_bounds, polygon_points

#: Default raster cell size in world metres.
CELL_M = 0.25
#: Upper bound on caller-supplied ``cell_m`` (refuses silent coarsening).
MAX_CELL_M = 0.5
#: Lower bound on caller-supplied ``cell_m`` (keeps per-cell Python loops bounded).
MIN_CELL_M = 0.05
#: Player collision circle radius in world metres (passages < 0.6 m are sealed).
FIGURE_RADIUS_M = 0.3
#: Half-extent around ``(x, z)`` when neither ``bounds`` nor ``walk_bounds`` sets the box.
DEFAULT_REACH_M = 60.0
#: Margin added around the axis-aligned box of ``walk_bounds`` when deriving the search box.
WALK_BOUNDS_PAD_M = 1.0
#: Hard ceiling on ``nx * nz`` cells per check call.
MAX_CELLS = 1_000_000
#: Maximum number of leaks extracted and sealed before stopping.
MAX_LEAKS = 20
#: Wall-clock time budget (``time.monotonic``) in seconds for one check call.
MAX_SECONDS = 20.0
#: Upper cap in metres on the Euclidean wall-clearance field used for widest-path search.
CLEARANCE_CAP_M = 5.0

#: Rim inclusion tolerance matching ``world_geometry._RIM_EPS`` for place membership.
_RIM_EPS = 1e-9
#: Small AABB slicing pad to guard floating-point boundary touches.
_SLICE_EPS = 1e-9
#: Minimum residual wall stub length after subtracting a boundary opening from an edge.
_STUB_EPS = 1e-9
#: Maximum cell count in one 2D segment-distance tile before subdividing the segment.
_SEG_TILE_MAX_CELLS = 16_384
#: Target axis span in cells when subdividing a long diagonal segment.
_SEG_CHUNK_CELLS = 64.0
#: Popped-cell interval between ``time.monotonic`` deadline checks inside search loops.
_CLOCK_CHECK_STRIDE = 16_384

_SQRT2 = math.sqrt(2.0)

#: Cross-run axes ``(di, dj, step factor)``: horizontal, vertical, diagonal, anti-diagonal.
_RUN_AXES: Tuple[Tuple[int, int, float], ...] = (
    (1, 0, 1.0),
    (0, 1, 1.0),
    (1, 1, _SQRT2),
    (1, -1, _SQRT2),
)

_KIND_FREE = 0
_KIND_BOUNDS = 1
_KIND_PROP = 2
_KIND_BARRIER = 3
_KIND_TERRAIN = 4
_KIND_PLACE = 5

_KIND_NAMES: Dict[int, str] = {
    _KIND_BOUNDS: "bounds",
    _KIND_PROP: "prop",
    _KIND_BARRIER: "barrier",
    _KIND_TERRAIN: "terrain",
    _KIND_PLACE: "place",
}


@dataclass
class EnclosureWorld:
    """Prefetched, DB-free world inputs for :func:`check` (hand-constructible)."""

    boxes: List[Dict[str, Any]] = field(default_factory=list)
    barriers: List[Dict[str, Any]] = field(default_factory=list)
    walk_bounds: Optional[List[List[float]]] = None
    areas: List[Dict[str, Any]] = field(default_factory=list)
    catalog: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    default_kind: str = "grass"
    places: List[Dict[str, Any]] = field(default_factory=list)


def _num(value: Any) -> Optional[float]:
    """Finite float for non-bool numeric values, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        val = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return val if math.isfinite(val) else None


def _r2(value: float) -> float:
    """Round a coordinate to 2 decimals and normalize ``-0.0`` to ``0.0``."""
    return round(float(value), 2) + 0.0


def load_world() -> EnclosureWorld:
    """Read all enclosure inputs from the active world DB once."""
    from app.core import walk_blockers
    from app.core.boundary_entry import fenced, opening_world_frames_with_width
    from app.core.terrain_query import default_kind as read_default_kind
    from app.core.terrain_types import effective_catalog
    from app.core.world_geometry import boundary_world_points, is_area_location
    from app.models.terrain import list_areas
    from app.models.world import list_locations

    snap = walk_blockers.payload_block()
    areas = list_areas()
    catalog = effective_catalog()
    def_kind = read_default_kind()
    locations = list_locations()

    places: List[Dict[str, Any]] = []
    for loc in locations:
        world_pts = boundary_world_points(loc)
        if world_pts is None:
            continue
        is_wall = bool(fenced(loc) or not is_area_location(loc))
        # Frame and authored width come from the SAME gate entry, so invalid
        # entries before a valid one cannot shift the pairing.
        openings: List[Dict[str, Any]] = []
        for frame in opening_world_frames_with_width(loc):
            width_m = _num(frame.get("width_m"))
            if width_m is None or width_m <= 0.0:
                continue
            at_w = frame["at_world"]
            openings.append({
                "x": float(at_w[0]),
                "z": float(at_w[1]),
                "width_m": width_m,
                "edge": int(frame["edge"]),
            })
        places.append({
            "id": str(loc.get("id") or ""),
            "ring": [(float(px), float(pz)) for px, pz in world_pts],
            "wall": is_wall,
            "openings": openings,
        })

    return EnclosureWorld(
        boxes=snap["boxes"],
        barriers=snap["barriers"],
        walk_bounds=snap["walk_bounds"],
        areas=areas,
        catalog=catalog,
        default_kind=def_kind,
        places=places,
    )


def _grid_slice(
    bx0: float,
    bz0: float,
    bx1: float,
    bz1: float,
    min_x: float,
    min_z: float,
    c: float,
    nx: int,
    nz: int,
) -> Tuple[int, int, int, int]:
    """Index slice ``(i0, i1, j0, j1)`` of cell centres inside ``[bx0..bx1] x [bz0..bz1]``."""
    i0 = max(0, int(math.ceil((bx0 - _SLICE_EPS - min_x) / c - 0.5)))
    i1 = min(nx, int(math.floor((bx1 + _SLICE_EPS - min_x) / c - 0.5)) + 1)
    j0 = max(0, int(math.ceil((bz0 - _SLICE_EPS - min_z) / c - 0.5)))
    j1 = min(nz, int(math.floor((bz1 + _SLICE_EPS - min_z) / c - 0.5)) + 1)
    return i0, i1, j0, j1


def _raster_polygon_fill(
    pts: Sequence[Tuple[float, float]],
    sub_xs: np.ndarray,
    sub_zs: np.ndarray,
) -> np.ndarray:
    """Exact ray-cast point-in-polygon over ``sub_zs x sub_xs`` (matches ``point_in_polygon``)."""
    h = len(sub_zs)
    w = len(sub_xs)
    diff = np.zeros((h, w + 1), dtype=np.uint8)
    xj, zj = pts[-1]
    for xi, zi in pts:
        z_mask = (zi > sub_zs) != (zj > sub_zs)
        rows = np.nonzero(z_mask)[0]
        if rows.size:
            cross_x = (xj - xi) * (sub_zs[rows] - zi) / (zj - zi) + xi
            cols = np.searchsorted(sub_xs, cross_x, side="left")
            diff[rows, 0] ^= 1
            diff[rows, cols] ^= 1
        xj, zj = xi, zi
    return (np.cumsum(diff[:, :-1], axis=1) & 1) != 0


def _raster_segment_tile(
    mask: np.ndarray,
    ax: float,
    az: float,
    bx: float,
    bz: float,
    radius: float,
    inclusive: bool,
    xs: np.ndarray,
    zs: np.ndarray,
    min_x: float,
    min_z: float,
    c: float,
) -> None:
    """Mark cells in ``mask`` whose centre lies within ``< radius`` (or ``<= radius``) of ``A->B``."""
    nz, nx = mask.shape
    bx0 = min(ax, bx) - radius
    bz0 = min(az, bz) - radius
    bx1 = max(ax, bx) + radius
    bz1 = max(az, bz) + radius
    i0, i1, j0, j1 = _grid_slice(bx0, bz0, bx1, bz1, min_x, min_z, c, nx, nz)
    if i0 >= i1 or j0 >= j1:
        return
    w = i1 - i0
    h = j1 - j0
    if w * h > _SEG_TILE_MAX_CELLS:
        chunks = max(2, int(math.ceil(max(w, h) / _SEG_CHUNK_CELLS)))
        dx_full = (bx - ax) / chunks
        dz_full = (bz - az) / chunks
        for k in range(chunks):
            s0x = ax + k * dx_full
            s0z = az + k * dz_full
            s1x = bx if k + 1 == chunks else ax + (k + 1) * dx_full
            s1z = bz if k + 1 == chunks else az + (k + 1) * dz_full
            _raster_segment_tile(
                mask, s0x, s0z, s1x, s1z, radius, inclusive, xs, zs, min_x, min_z, c
            )
        return

    sub_xs = xs[i0:i1]
    sub_zs = zs[j0:j1]
    dx = bx - ax
    dz = bz - az
    len_sq = dx * dx + dz * dz
    if len_sq < 1e-18:
        dist = np.hypot(sub_xs[None, :] - ax, sub_zs[:, None] - az)
    else:
        t = ((sub_xs[None, :] - ax) * dx + (sub_zs[:, None] - az) * dz) / len_sq
        np.clip(t, 0.0, 1.0, out=t)
        px = ax + t * dx
        pz = az + t * dz
        dist = np.hypot(sub_xs[None, :] - px, sub_zs[:, None] - pz)
    hit = (dist <= radius) if inclusive else (dist < radius)
    mask[j0:j1, i0:i1] |= hit


def _place_wall_segments(
    ring: Sequence[Tuple[float, float]],
    openings: Sequence[Any],
) -> List[Tuple[float, float, float, float]]:
    """Wall segments of ``ring`` after subtracting ``boundary_openings`` intervals."""
    n = len(ring)
    by_edge: Dict[int, List[Tuple[float, float, float]]] = {}
    for op in openings or []:
        if not isinstance(op, dict):
            continue
        edge = op.get("edge")
        if isinstance(edge, bool) or not isinstance(edge, int) or not (0 <= edge < n):
            continue
        ox = _num(op.get("x"))
        oz = _num(op.get("z"))
        width_m = _num(op.get("width_m"))
        if ox is None or oz is None or width_m is None or width_m <= 0.0:
            continue
        by_edge.setdefault(edge, []).append((ox, oz, width_m))

    segments: List[Tuple[float, float, float, float]] = []
    for idx in range(n):
        ax, az = ring[idx]
        bx, bz = ring[(idx + 1) % n]
        dx = bx - ax
        dz = bz - az
        length = math.hypot(dx, dz)
        if length < 1e-12:
            continue
        edge_ops = by_edge.get(idx)
        if not edge_ops:
            segments.append((ax, az, bx, bz))
            continue
        ux = dx / length
        uz = dz / length
        intervals: List[Tuple[float, float]] = [(0.0, length)]
        for ox, oz, width_m in edge_ops:
            s0 = (ox - ax) * ux + (oz - az) * uz
            cut_lo = s0 - width_m * 0.5
            cut_hi = s0 + width_m * 0.5
            next_intervals: List[Tuple[float, float]] = []
            for lo, hi in intervals:
                if cut_hi <= lo or cut_lo >= hi:
                    next_intervals.append((lo, hi))
                else:
                    if cut_lo - lo > _STUB_EPS:
                        next_intervals.append((lo, cut_lo))
                    if hi - cut_hi > _STUB_EPS:
                        next_intervals.append((cut_hi, hi))
            intervals = next_intervals
            if not intervals:
                break
        for lo, hi in intervals:
            segments.append((
                ax + lo * ux,
                az + lo * uz,
                ax + hi * ux,
                az + hi * uz,
            ))
    return segments


def _parse_area_points(raw_poly: Any) -> Optional[List[Tuple[float, float]]]:
    """Parse an area polygon identically to ``terrain_query.AreaIndex`` / ``point_in_polygon``."""
    pts: List[Tuple[float, float]] = []
    for pt in raw_poly or []:
        try:
            pts.append((float(pt[0]), float(pt[1])))
        except (TypeError, ValueError, IndexError):
            return None
    if len(pts) < 3:
        return None
    return pts


def _build_wall_grid(
    world: EnclosureWorld,
    min_x: float,
    min_z: float,
    c: float,
    nx: int,
    nz: int,
    use_walk_bounds: bool,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rasterize the five wall rules into ``uint8`` grid ``wall[nz, nx]``."""
    xs = min_x + (np.arange(nx, dtype=np.float64) + 0.5) * c
    zs = min_z + (np.arange(nz, dtype=np.float64) + 0.5) * c
    wall = np.zeros((nz, nx), dtype=np.uint8)

    # Precompute place membership (needed by barrier rule 3 and terrain rule 4)
    # and collect place rings that act as walls for rule 5.
    in_place = np.zeros((nz, nx), dtype=bool)
    wall_places: List[Tuple[List[Tuple[float, float]], Sequence[Any]]] = []
    for place in world.places or []:
        if not isinstance(place, dict):
            continue
        ring = polygon_points(place.get("ring"))
        if ring is None:
            continue
        pbounds = polygon_bounds(ring)
        if pbounds is not None:
            i0, i1, j0, j1 = _grid_slice(
                pbounds[0] - _RIM_EPS,
                pbounds[1] - _RIM_EPS,
                pbounds[2] + _RIM_EPS,
                pbounds[3] + _RIM_EPS,
                min_x,
                min_z,
                c,
                nx,
                nz,
            )
            if i0 < i1 and j0 < j1:
                in_place[j0:j1, i0:i1] |= _raster_polygon_fill(
                    ring, xs[i0:i1], zs[j0:j1]
                )
                n_pts = len(ring)
                for idx in range(n_pts):
                    ax, az = ring[idx]
                    bx, bz = ring[(idx + 1) % n_pts]
                    _raster_segment_tile(
                        in_place, ax, az, bx, bz, _RIM_EPS, True,
                        xs, zs, min_x, min_z, c,
                    )
        if bool(place.get("wall", False)):
            wall_places.append((ring, place.get("openings") or ()))

    # 1. Outer walkable world ring (walk_bounds)
    if use_walk_bounds and world.walk_bounds is not None:
        wb_pts = polygon_points(world.walk_bounds)
        if wb_pts is not None:
            inside_wb = np.zeros((nz, nx), dtype=bool)
            wbb = polygon_bounds(wb_pts)
            if wbb is not None:
                i0, i1, j0, j1 = _grid_slice(
                    wbb[0], wbb[1], wbb[2], wbb[3], min_x, min_z, c, nx, nz
                )
                if i0 < i1 and j0 < j1:
                    inside_wb[j0:j1, i0:i1] = _raster_polygon_fill(
                        wb_pts, xs[i0:i1], zs[j0:j1]
                    )
            bounds_mask = ~inside_wb
            n_wb = len(wb_pts)
            for idx in range(n_wb):
                ax, az = wb_pts[idx]
                bx, bz = wb_pts[(idx + 1) % n_wb]
                _raster_segment_tile(
                    bounds_mask, ax, az, bx, bz, FIGURE_RADIUS_M, False,
                    xs, zs, min_x, min_z, c,
                )
            wall[bounds_mask] = _KIND_BOUNDS

    # 2. Blocking props (rotated boxes, inflated by FIGURE_RADIUS_M)
    for box in world.boxes or []:
        if not isinstance(box, dict):
            continue
        corners = box_corners(box, inflate=FIGURE_RADIUS_M)
        if not corners:
            continue
        bx0 = min(p[0] for p in corners)
        bz0 = min(p[1] for p in corners)
        bx1 = max(p[0] for p in corners)
        bz1 = max(p[1] for p in corners)
        i0, i1, j0, j1 = _grid_slice(bx0, bz0, bx1, bz1, min_x, min_z, c, nx, nz)
        if i0 >= i1 or j0 >= j1:
            continue
        cx = float(box["x"])
        cz = float(box["z"])
        hw = float(box["half_w"]) + FIGURE_RADIUS_M
        hd = float(box["half_d"]) + FIGURE_RADIUS_M
        yaw_deg = _num(box.get("yaw_deg"))
        yaw_rad = math.radians(yaw_deg if yaw_deg is not None else 0.0)
        cos_y = math.cos(yaw_rad)
        sin_y = math.sin(yaw_rad)
        dx = xs[i0:i1] - cx
        dz = zs[j0:j1] - cz
        lx = dx[None, :] * cos_y - dz[:, None] * sin_y
        lz = dx[None, :] * sin_y + dz[:, None] * cos_y
        hit = (np.abs(lx) <= hw + 1e-12) & (np.abs(lz) <= hd + 1e-12)
        sub = wall[j0:j1, i0:i1]
        sub[hit & (sub == _KIND_FREE)] = _KIND_PROP

    # 3. Barriers (distance <= FIGURE_RADIUS_M, suppressed inside places unless inside_places)
    for barrier in world.barriers or []:
        if not isinstance(barrier, dict):
            continue
        b_pts = polygon_points(barrier.get("polygon"))
        if b_pts is None:
            continue
        bb = polygon_bounds(b_pts)
        if bb is None:
            continue
        i0, i1, j0, j1 = _grid_slice(
            bb[0] - FIGURE_RADIUS_M,
            bb[1] - FIGURE_RADIUS_M,
            bb[2] + FIGURE_RADIUS_M,
            bb[3] + FIGURE_RADIUS_M,
            min_x,
            min_z,
            c,
            nx,
            nz,
        )
        if i0 >= i1 or j0 >= j1:
            continue
        b_mask = _raster_polygon_fill(b_pts, xs[i0:i1], zs[j0:j1])
        sub_min_x = min_x + i0 * c
        sub_min_z = min_z + j0 * c
        sub_xs = xs[i0:i1]
        sub_zs = zs[j0:j1]
        n_bp = len(b_pts)
        for idx in range(n_bp):
            ax, az = b_pts[idx]
            bx, bz = b_pts[(idx + 1) % n_bp]
            _raster_segment_tile(
                b_mask, ax, az, bx, bz, FIGURE_RADIUS_M, True,
                sub_xs, sub_zs, sub_min_x, sub_min_z, c,
            )
        if not bool(barrier.get("inside_places", False)):
            b_mask &= ~in_place[j0:j1, i0:i1]
        sub = wall[j0:j1, i0:i1]
        sub[b_mask & (sub == _KIND_FREE)] = _KIND_BARRIER

    # 4. Terrain (walk passability reading including overlay rule; wilderness only, uninflated)
    catalog = world.catalog if isinstance(world.catalog, dict) else {}
    def_kind = str(world.default_kind or "grass")

    def _kind_passable(kind: str) -> bool:
        entry = catalog.get(kind)
        if not isinstance(entry, dict):
            return True
        return bool(entry.get("passable", True))

    def_passable = _kind_passable(def_kind)
    any_impassable = not def_passable or any(
        isinstance(a, dict) and not _kind_passable(str(a.get("kind") or ""))
        for a in (world.areas or ())
    )
    if any_impassable:
        overlays = overlay_kinds_of(catalog)
        ground_pass = np.full((nz, nx), def_passable, dtype=bool)
        has_overlay = np.zeros((nz, nx), dtype=bool)
        overlay_pass = np.ones((nz, nx), dtype=bool)
        for area in world.areas or ():
            if not isinstance(area, dict):
                continue
            pts = _parse_area_points(area.get("polygon"))
            if pts is None:
                continue
            akind = str(area.get("kind") or "")
            apass = _kind_passable(akind)
            xs_pt = [p[0] for p in pts]
            zs_pt = [p[1] for p in pts]
            if all(math.isfinite(v) for v in xs_pt + zs_pt):
                i0, i1, j0, j1 = _grid_slice(
                    min(xs_pt), min(zs_pt), max(xs_pt), max(zs_pt),
                    min_x, min_z, c, nx, nz,
                )
            else:
                i0, i1, j0, j1 = 0, nx, 0, nz
            if i0 >= i1 or j0 >= j1:
                continue
            amask = _raster_polygon_fill(pts, xs[i0:i1], zs[j0:j1])
            if akind in overlays:
                has_overlay[j0:j1, i0:i1][amask] = True
                overlay_pass[j0:j1, i0:i1][amask] = apass
            else:
                ground_pass[j0:j1, i0:i1][amask] = apass
        walk_pass = np.where(has_overlay, overlay_pass, ground_pass)
        terrain_wall = (~walk_pass) & (~in_place) & (wall == _KIND_FREE)
        wall[terrain_wall] = _KIND_TERRAIN

    # 5. Location hulls (fenced plots and buildings, minus boundary_openings)
    if wall_places:
        place_mask = np.zeros((nz, nx), dtype=bool)
        for ring, openings in wall_places:
            pbounds = polygon_bounds(ring)
            if pbounds is None:
                continue
            i0, i1, j0, j1 = _grid_slice(
                pbounds[0] - FIGURE_RADIUS_M,
                pbounds[1] - FIGURE_RADIUS_M,
                pbounds[2] + FIGURE_RADIUS_M,
                pbounds[3] + FIGURE_RADIUS_M,
                min_x,
                min_z,
                c,
                nx,
                nz,
            )
            if i0 >= i1 or j0 >= j1:
                continue
            for ax, az, bx, bz in _place_wall_segments(ring, openings):
                _raster_segment_tile(
                    place_mask, ax, az, bx, bz, FIGURE_RADIUS_M, False,
                    xs, zs, min_x, min_z, c,
                )
        wall[place_mask & (wall == _KIND_FREE)] = _KIND_PLACE

    return wall, xs, zs


def _places_at(world: EnclosureWorld, cells: np.ndarray, xs: np.ndarray, zs: np.ndarray,
               min_x: float, min_z: float, c: float) -> List[str]:
    """The ids of the wall places whose outline marks one of ``cells``."""
    out = set()
    for place in world.places or []:
        ring = polygon_points(place.get("ring")) if isinstance(place, dict) else None
        if ring is None or not place.get("wall") or not place.get("id"):
            continue
        mask = np.zeros(cells.shape, dtype=bool)
        for ax, az, bx, bz in _place_wall_segments(ring, place.get("openings") or ()):
            _raster_segment_tile(mask, ax, az, bx, bz, FIGURE_RADIUS_M, False,
                                 xs, zs, min_x, min_z, c)
        if bool((mask & cells).any()):
            out.add(str(place["id"]))
    return sorted(out)


def _flood_4(free_mask: np.ndarray, si: int, sj: int) -> np.ndarray:
    """4-connected flood over ``free_mask[nz, nx]`` starting at ``(si, sj)``."""
    nz, nx = free_mask.shape
    if not free_mask[sj, si]:
        return np.zeros((nz, nx), dtype=bool)
    stride = nx + 2
    padded = np.zeros((nz + 2, nx + 2), dtype=np.uint8)
    padded[1:-1, 1:-1] = free_mask.view(np.uint8)
    buf = bytearray(padded.tobytes())

    start_pos = (sj + 1) * stride + (si + 1)
    buf[start_pos] = 0
    queue = deque([start_pos])
    popleft = queue.popleft
    append = queue.append

    while queue:
        pos = popleft()
        n = pos - 1
        if buf[n]:
            buf[n] = 0
            append(n)
        n = pos + 1
        if buf[n]:
            buf[n] = 0
            append(n)
        n = pos - stride
        if buf[n]:
            buf[n] = 0
            append(n)
        n = pos + stride
        if buf[n]:
            buf[n] = 0
            append(n)

    after = np.frombuffer(buf, dtype=np.uint8).reshape(nz + 2, nx + 2)[1:-1, 1:-1]
    return free_mask & (after == 0)


def _touches_box_border(flooded: np.ndarray) -> bool:
    """Whether ``flooded`` contains any cell of the outermost row or column."""
    return bool(
        flooded[0, :].any()
        or flooded[-1, :].any()
        or flooded[:, 0].any()
        or flooded[:, -1].any()
    )


def _flood_reaches_border_timed(
    free_mask: np.ndarray,
    si: int,
    sj: int,
    deadline: float,
) -> Tuple[bool, bool]:
    """Return ``(reaches_border, timed_out)`` for a 4-connected flood from ``(si, sj)``."""
    nz, nx = free_mask.shape
    if not free_mask[sj, si]:
        return False, False
    if si == 0 or si == nx - 1 or sj == 0 or sj == nz - 1:
        return True, False

    stride = nx + 2
    padded = np.zeros((nz + 2, nx + 2), dtype=np.uint8)
    padded[1:-1, 1:-1] = free_mask.view(np.uint8)
    # Mark free border cells with sentinel value 2 so reaching any border cell terminates immediately.
    padded[1, 1:-1] *= 2
    if nz > 1:
        padded[nz, 1:-1] *= 2
    padded[2:nz, 1] *= 2
    if nx > 1:
        padded[2:nz, nx] *= 2
    buf = bytearray(padded.tobytes())

    start_pos = (sj + 1) * stride + (si + 1)
    buf[start_pos] = 0
    queue = deque([start_pos])
    popleft = queue.popleft
    append = queue.append
    steps = 0

    while queue:
        steps += 1
        if (steps & (_CLOCK_CHECK_STRIDE - 1)) == 0 and time.monotonic() >= deadline:
            return True, True
        pos = popleft()
        for n in (pos - 1, pos + 1, pos - stride, pos + stride):
            val = buf[n]
            if val:
                if val == 2:
                    return True, False
                buf[n] = 0
                append(n)
    return False, False


def _squared_clearance_ranks(wall_mask: np.ndarray, c: float) -> Tuple[np.ndarray, int]:
    """Exact integer squared-cell Euclidean distance to nearest wall cell, capped at ``CLEARANCE_CAP_M``.

    Every cell with Euclidean distance ``< CLEARANCE_CAP_M`` gets its exact integer
    ``dx^2 + dz^2``; cells with distance ``>= CLEARANCE_CAP_M`` (including all cells when
    ``wall_mask`` is empty) get ``cap_int = ceil((CLEARANCE_CAP_M / c)^2)``. Because
    ``min(sqrt(d_sq) * c, CLEARANCE_CAP_M)`` is a strictly increasing function of
    ``min(d_sq, cap_int)``, this integer rank orders clearances without float rounding.
    """
    nz, nx = wall_mask.shape
    cap_cells = int(math.floor(CLEARANCE_CAP_M / c))
    cap_sq_f = (CLEARANCE_CAP_M / c) ** 2
    cap_int = max(1, int(math.ceil(cap_sq_f - 1e-12)))

    if not wall_mask.any():
        return np.full((nz, nx), cap_int, dtype=np.int32), cap_int

    inf_d = cap_cells + 2
    cols = np.arange(nx, dtype=np.int32)[None, :]
    left_w = np.where(wall_mask, cols, -inf_d * 2)
    left_w = np.maximum.accumulate(left_w, axis=1)
    right_w = np.where(wall_mask, cols, nx + inf_d * 2)
    right_w = np.minimum.accumulate(right_w[:, ::-1], axis=1)[:, ::-1]
    dx = np.minimum(cols - left_w, right_w - cols)
    np.minimum(dx, inf_d, out=dx)
    dx_sq = dx * dx

    d_sq = np.minimum(dx_sq, cap_int)
    for dj in range(1, cap_cells + 1):
        dj2 = dj * dj
        if dj2 >= cap_int:
            break
        np.minimum(d_sq[dj:, :], dx_sq[:-dj, :] + dj2, out=d_sq[dj:, :])
        np.minimum(d_sq[:-dj, :], dx_sq[dj:, :] + dj2, out=d_sq[:-dj, :])
    np.minimum(d_sq, cap_int, out=d_sq)
    return d_sq, cap_int


def _widest_path_to_border(
    free_mask: np.ndarray,
    rank_grid: np.ndarray,
    max_rank: int,
    si: int,
    sj: int,
    deadline: float,
) -> Tuple[Optional[List[Tuple[int, int]]], bool]:
    """Find a 4-connected path from ``(si, sj)`` to the outer border maximizing minimum clearance.

    Uses monotone bucketed Dial search over integer squared-clearance ranks ``max_rank .. 0``:
    each cell is visited at most once and expanded in FIFO shortest-hop order within each
    clearance level. Returns ``(path_cells, timed_out)``.
    """
    nz, nx = free_mask.shape
    if not free_mask[sj, si]:
        return None, False
    if si == 0 or si == nx - 1 or sj == 0 or sj == nz - 1:
        return [(si, sj)], False

    stride = nx + 2
    padded = np.zeros((nz + 2, nx + 2), dtype=np.uint8)
    padded[1:-1, 1:-1] = free_mask.view(np.uint8)
    padded[1, 1:-1] *= 2
    if nz > 1:
        padded[nz, 1:-1] *= 2
    padded[2:nz, 1] *= 2
    if nx > 1:
        padded[2:nz, nx] *= 2
    avail = bytearray(padded.tobytes())

    pad_rank = np.zeros((nz + 2, nx + 2), dtype=np.int32)
    pad_rank[1:-1, 1:-1] = rank_grid
    rank_mv = memoryview(pad_rank.ravel())

    parent = [-1] * ((nz + 2) * (nx + 2))
    buckets: List[Optional[deque]] = [None] * (max_rank + 1)

    start_pos = (sj + 1) * stride + (si + 1)
    start_r = rank_mv[start_pos]
    avail[start_pos] = 0
    buckets[start_r] = deque([start_pos])

    end_pos = -1
    steps = 0
    cur_r = start_r
    while cur_r >= 0:
        q = buckets[cur_r]
        if q:
            popleft = q.popleft
            while q:
                steps += 1
                if (steps & (_CLOCK_CHECK_STRIDE - 1)) == 0 and time.monotonic() >= deadline:
                    return None, True
                pos = popleft()
                for n in (pos - 1, pos + 1, pos - stride, pos + stride):
                    state = avail[n]
                    if state:
                        avail[n] = 0
                        parent[n] = pos
                        nr = rank_mv[n]
                        if cur_r < nr:
                            nr = cur_r
                        if state == 2 and nr == cur_r:
                            end_pos = n
                            break
                        bq = buckets[nr]
                        if bq is None:
                            buckets[nr] = deque([n])
                        else:
                            bq.append(n)
                if end_pos != -1:
                    break
        if end_pos != -1:
            break
        cur_r -= 1
        # A border cell pushed into a lower bucket ``nr < old_cur_r`` sits in ``buckets[cur_r]``:
        # mark border positions explicitly so we detect them immediately when ``cur_r`` reaches ``nr``.
        if cur_r >= 0 and buckets[cur_r]:
            for cand in buckets[cur_r]:
                cj, ci = divmod(cand, stride)
                if ci == 1 or ci == nx or cj == 1 or cj == nz:
                    end_pos = cand
                    break
            if end_pos != -1:
                break

    if end_pos == -1:
        return None, False

    rev_path: List[Tuple[int, int]] = []
    cur = end_pos
    while cur != -1:
        pj, pi = divmod(cur, stride)
        rev_path.append((pi - 1, pj - 1))
        cur = parent[cur]
    rev_path.reverse()
    return rev_path, False


def _climb_to_peak(
    free_mask: np.ndarray,
    rank_grid: np.ndarray,
    cap_rank: int,
    si: int,
    sj: int,
    deadline: float,
) -> Tuple[int, int, bool]:
    """Climb the clearance field from ``(si, sj)`` to a local maximum (the *peak*).

    Each round breadth-first searches the 4-connected plateau of the current
    clearance rank (neighbour order west, east, south, north) and steps to the
    highest strictly higher neighbour of the first plateau cell that has one.
    Stops at ``cap_rank`` or on a plateau without a higher neighbour. Ranks
    strictly increase per round and plateaus of different ranks are disjoint,
    so the climb visits every cell at most once. Returns ``(pi, pj, timed_out)``.
    """
    nz, nx = free_mask.shape
    ci, cj = si, sj
    cur = int(rank_grid[cj, ci])
    steps = 0
    while cur < cap_rank:
        seen = {(ci, cj)}
        queue = deque([(ci, cj)])
        step_to: Optional[Tuple[int, int]] = None
        while queue and step_to is None:
            steps += 1
            if (steps & (_CLOCK_CHECK_STRIDE - 1)) == 0 and time.monotonic() >= deadline:
                return ci, cj, True
            i, j = queue.popleft()
            best_r = cur
            for ni, nj in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)):
                if not (0 <= ni < nx and 0 <= nj < nz) or not free_mask[nj, ni]:
                    continue
                r = int(rank_grid[nj, ni])
                if r > best_r:
                    best_r = r
                    step_to = (ni, nj)
                elif r == cur and (ni, nj) not in seen:
                    seen.add((ni, nj))
                    queue.append((ni, nj))
        if step_to is None:
            break
        ci, cj = step_to
        cur = int(rank_grid[cj, ci])
    return ci, cj, False


def _shortest_free_run(
    free_mask: np.ndarray,
    bi: int,
    bj: int,
    c: float,
    exclude: Optional[frozenset] = None,
    closed_only: bool = False,
) -> Optional[Tuple[float, List[Tuple[int, int]], bool]]:
    """Shortest usable free cell run through ``(bi, bj)`` along the 4 axes.

    A run is *closed* when both ends meet a non-free cell inside the grid and
    *open* when an end meets the grid edge. Open runs are skipped when
    ``closed_only``. Preference: closed before open, then shorter, then axis
    order. Returns ``(run_len_m, cells, closed)`` or ``None`` when no axis is
    usable — and ``None`` too when the preferred run contains a cell of
    ``exclude`` (the start's 3 x 3): the caller then moves on to the next
    candidate cell along the passage. Substituting another axis of the SAME
    cell would measure a different, often long and open, run across the area
    instead of the passage (a phantom leak for a start on a gate-edge cell).
    """
    nz, nx = free_mask.shape
    best_key: Optional[Tuple[int, float, int]] = None
    best: Optional[Tuple[float, List[Tuple[int, int]], bool]] = None

    for axis_idx, (di, dj, factor) in enumerate(_RUN_AXES):
        back: List[Tuple[int, int]] = []
        i, j = bi - di, bj - dj
        while 0 <= i < nx and 0 <= j < nz and free_mask[j, i]:
            back.append((i, j))
            i -= di
            j -= dj
        back_closed = 0 <= i < nx and 0 <= j < nz
        back.reverse()

        fwd: List[Tuple[int, int]] = []
        i, j = bi + di, bj + dj
        while 0 <= i < nx and 0 <= j < nz and free_mask[j, i]:
            fwd.append((i, j))
            i += di
            j += dj
        fwd_closed = 0 <= i < nx and 0 <= j < nz

        closed = back_closed and fwd_closed
        if closed_only and not closed:
            continue
        cells = back + [(bi, bj)] + fwd
        run_len = len(cells) * c * factor
        key = (0 if closed else 1, round(run_len, 12), axis_idx)
        if best_key is None or key < best_key:
            best_key = key
            best = (run_len, cells, closed)

    if best is not None and exclude is not None and not exclude.isdisjoint(best[1]):
        return None
    return best


def _runs_along_rows(stop: np.ndarray, wall: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Per cell: free-run length (cells) along axis 1 and whether both run ends are walls.

    ``stop`` marks every non-free position (walls and padding), ``wall`` the
    subset that are real grid walls; an end at padding or beyond the array is
    open. Values at ``stop`` positions are meaningless.
    """
    h, w = stop.shape
    idx = np.arange(w, dtype=np.int32)[None, :]
    left = np.where(stop, idx, np.int32(-1)).astype(np.int32)
    np.maximum.accumulate(left, axis=1, out=left)
    right = np.where(stop, idx, np.int32(w)).astype(np.int32)
    right = np.minimum.accumulate(right[:, ::-1], axis=1)[:, ::-1]
    length = right - left - 1
    rows = np.arange(h)[:, None]
    left_wall = (left >= 0) & wall[rows, np.clip(left, 0, w - 1)]
    right_wall = (right < w) & wall[rows, np.clip(right, 0, w - 1)]
    return length, left_wall & right_wall


def _closed_run_lengths(
    free_mask: np.ndarray,
    cells: Sequence[Tuple[int, int]],
    c: float,
) -> np.ndarray:
    """Shortest CLOSED cross-run length in metres per cell of ``cells`` (``inf`` if none).

    Vectorised over the whole grid with the same run and closedness rules as
    :func:`_shortest_free_run`; diagonals are evaluated on sheared copies of
    the grid so each diagonal becomes a row.
    """
    nz, nx = free_mask.shape
    ci = np.fromiter((p[0] for p in cells), dtype=np.int64, count=len(cells))
    cj = np.fromiter((p[1] for p in cells), dtype=np.int64, count=len(cells))
    best = np.full(len(cells), np.inf)
    wall = ~free_mask

    def _merge(lengths: np.ndarray, closed: np.ndarray, step: float) -> None:
        cand = np.where(closed, lengths.astype(np.float64) * step, np.inf)
        np.minimum(best, cand, out=best)

    length, closed = _runs_along_rows(wall, wall)
    _merge(length[cj, ci], closed[cj, ci], c)
    wall_t = np.ascontiguousarray(wall.T)
    length, closed = _runs_along_rows(wall_t, wall_t)
    _merge(length[ci, cj], closed[ci, cj], c)

    width = nx + nz - 1
    jj, ii = np.indices((nz, nx))
    for key in (ii - jj + (nz - 1), ii + jj):
        stop = np.ones((nz, width), dtype=bool)
        sheared_wall = np.zeros((nz, width), dtype=bool)
        stop[jj, key] = wall
        sheared_wall[jj, key] = wall
        length, closed = _runs_along_rows(
            np.ascontiguousarray(stop.T), np.ascontiguousarray(sheared_wall.T)
        )
        k = key[cj, ci]
        _merge(length[k, cj], closed[k, cj], c * _SQRT2)
    return best


def _mid_order(seg_len: int) -> List[int]:
    """Indices of a segment: middle first, then by distance, border side first on ties."""
    mid = seg_len // 2
    return sorted(range(seg_len), key=lambda k: (abs(k - mid), -k))


def _segments(
    cells: Sequence[Tuple[int, int]], member: Sequence[bool]
) -> List[List[Tuple[int, int]]]:
    """Maximal consecutive runs of ``cells`` whose ``member`` flag is set."""
    segments: List[List[Tuple[int, int]]] = []
    cur_seg: List[Tuple[int, int]] = []
    for cell, flag in zip(cells, member):
        if flag:
            cur_seg.append(cell)
        elif cur_seg:
            segments.append(cur_seg)
            cur_seg = []
    if cur_seg:
        segments.append(cur_seg)
    return segments


def _choose_seal(
    path: Sequence[Tuple[int, int]],
    rank_grid: np.ndarray,
    cap_rank: int,
    free_mask: np.ndarray,
    exclude: frozenset,
    c: float,
) -> Optional[Tuple[float, List[Tuple[int, int]], bool]]:
    """Cross run sealing the constriction on ``path`` (peak first), or ``None``.

    ``None`` means no sealable constriction: the open area (path never drops
    below the peak, or at the cap no closed cross run exists) or every
    candidate run touches ``exclude`` (the start's 3 x 3 neighbourhood).
    """
    tail = list(path[1:])
    if not tail:
        return None
    pi, pj = path[0]
    peak_r = int(rank_grid[pj, pi])
    tail_r = [int(rank_grid[j, i]) for i, j in tail]
    min_r = min(tail_r)

    if min_r < peak_r:
        best: Optional[Tuple[float, List[Tuple[int, int]], bool]] = None
        best_key: Optional[Tuple[int, float]] = None
        for seg in _segments(tail, [r == min_r for r in tail_r]):
            for k in _mid_order(len(seg)):
                run = _shortest_free_run(free_mask, seg[k][0], seg[k][1], c, exclude)
                if run is None:
                    continue
                key = (0 if run[2] else 1, round(run[0], 12))
                if best_key is None or key < best_key:
                    best_key = key
                    best = run
                break
        return best

    if peak_r < cap_rank:
        return None

    # Tie at the clearance cap: the constriction is the shortest closed cross run.
    lengths = _closed_run_lengths(free_mask, tail, c)
    finite = np.isfinite(lengths)
    if not finite.any():
        return None
    rounded = [round(float(v), 12) if ok else math.inf for v, ok in zip(lengths, finite)]
    for level in sorted(set(v for v in rounded if v != math.inf)):
        for seg in _segments(tail, [v == level for v in rounded]):
            for k in _mid_order(len(seg)):
                run = _shortest_free_run(
                    free_mask, seg[k][0], seg[k][1], c, exclude, closed_only=True
                )
                if run is not None:
                    return run
    return None


def check(
    world: EnclosureWorld,
    x: float,
    z: float,
    *,
    bounds: Optional[Dict[str, Any]] = None,
    use_walk_bounds: bool = True,
    cell_m: float = CELL_M,
    max_cells: int = MAX_CELLS,
    max_leaks: int = MAX_LEAKS,
    max_seconds: float = MAX_SECONDS,
) -> Dict[str, Any]:
    """Pure enclosure check around ``(x, z)`` against ``world`` (no DB access).

    Rasterizes the five wall rules (module docstring) over the search box,
    floods the free cells 4-connected from the start cell and, when the flood
    reaches the box border, extracts leaks as described under *Leak
    extraction* in the module docstring.

    Raises ``ValueError`` for non-finite ``x``/``z``, ``cell_m`` outside
    ``[MIN_CELL_M, MAX_CELL_M]``, invalid ``bounds``/``max_cells``/
    ``max_leaks``/``max_seconds``, a start outside the search box, a box with
    more than ``max_cells`` cells, or a start cell that is a wall (the message
    names the wall rule).

    Returns a dict with:

    * ``start`` — ``[x, z]`` rounded to 2 decimals.
    * ``box`` — search box ``{min_x, min_z, max_x, max_z}`` (2 decimals):
      ``bounds`` if given, else the ``walk_bounds`` AABB padded by
      :data:`WALK_BOUNDS_PAD_M`, else ``+/- DEFAULT_REACH_M`` around the start.
    * ``cell_m`` — raster cell size used.
    * ``sealed`` — ``True`` when the flood from the start never reaches the
      outermost row/column of the box.
    * ``area_m2`` — reached free area, ``cells * cell_m^2`` (before sealing).
    * ``cells`` — number of free cells REACHED by the flood from the start
      (before any leak was sealed).
    * ``box_cells`` — number of cells of the search box, ``nx * nz``.
    * ``leaks`` — list of ``{x, z, width_m}`` (sorted by ``width_m``
      descending, then ``x``, then ``z``): run midpoint and ``run length + 2 * FIGURE_RADIUS_M``;
      ``[]`` when sealed.
    * ``more_leaks`` — ``True`` when the region still reaches the box border
      after sealing the listed leaks: ``max_leaks`` reached, time budget
      exhausted, open area or a start inside an opening without a usable seal.
    * ``truncated`` — ``True`` when the time budget ``max_seconds`` ran out
      during leak extraction.
    * ``use_walk_bounds`` — whether rule 1 (``walk_bounds``) was applied.
    * ``closed_by`` — per wall rule (``bounds``, ``prop``, ``barrier``,
      ``terrain``, ``place``) the number of wall cells 4-adjacent to the
      reached region.
    * ``closed_by_places`` — the ids of the places whose outline owns those
      ``place`` cells, sorted.
    """
    t0 = time.monotonic()

    sx = _num(x)
    sz = _num(z)
    if sx is None or sz is None:
        raise ValueError("x and z must be finite numbers")

    c = _num(cell_m)
    if c is None or c < MIN_CELL_M or c > MAX_CELL_M:
        raise ValueError(
            f"cell_m must be in [{MIN_CELL_M}, {MAX_CELL_M}], got {cell_m!r}"
        )

    if isinstance(max_cells, bool) or not isinstance(max_cells, int) or max_cells < 1:
        raise ValueError("max_cells must be a positive integer")
    if isinstance(max_leaks, bool) or not isinstance(max_leaks, int) or max_leaks < 0:
        raise ValueError("max_leaks must be a non-negative integer")
    budget_s = _num(max_seconds)
    if budget_s is None or budget_s <= 0.0:
        raise ValueError("max_seconds must be a positive finite number")
    deadline = t0 + budget_s

    use_wb = bool(use_walk_bounds)
    derived_from_wb = False
    if bounds is not None:
        if not isinstance(bounds, dict):
            raise ValueError("bounds must be a dict with min_x, min_z, max_x, max_z")
        b_min_x = _num(bounds.get("min_x"))
        b_min_z = _num(bounds.get("min_z"))
        b_max_x = _num(bounds.get("max_x"))
        b_max_z = _num(bounds.get("max_z"))
        if (
            b_min_x is None
            or b_min_z is None
            or b_max_x is None
            or b_max_z is None
        ):
            raise ValueError("bounds coordinates must be finite numbers")
        if not (b_min_x < b_max_x and b_min_z < b_max_z):
            raise ValueError("bounds requires min_x < max_x and min_z < max_z")
        min_x, min_z, max_x, max_z = b_min_x, b_min_z, b_max_x, b_max_z
    elif use_wb and world.walk_bounds is not None:
        wbb = polygon_bounds(world.walk_bounds)
        if wbb is not None:
            min_x = wbb[0] - WALK_BOUNDS_PAD_M
            min_z = wbb[1] - WALK_BOUNDS_PAD_M
            max_x = wbb[2] + WALK_BOUNDS_PAD_M
            max_z = wbb[3] + WALK_BOUNDS_PAD_M
            derived_from_wb = True
        else:
            min_x = sx - DEFAULT_REACH_M
            min_z = sz - DEFAULT_REACH_M
            max_x = sx + DEFAULT_REACH_M
            max_z = sz + DEFAULT_REACH_M
    else:
        min_x = sx - DEFAULT_REACH_M
        min_z = sz - DEFAULT_REACH_M
        max_x = sx + DEFAULT_REACH_M
        max_z = sz + DEFAULT_REACH_M

    if not (min_x <= sx <= max_x and min_z <= sz <= max_z):
        if derived_from_wb:
            raise ValueError("start point is not walkable: bounds")
        raise ValueError("start point must lie inside search bounds")

    nx = max(1, int(math.ceil((max_x - min_x) / c - 1e-12)))
    nz = max(1, int(math.ceil((max_z - min_z) / c - 1e-12)))
    total_cells = nx * nz
    if total_cells > max_cells:
        raise ValueError(
            f"search box has {total_cells} cells, at most {max_cells} — pass smaller bounds"
        )

    si = min(max(int(math.floor((sx - min_x) / c)), 0), nx - 1)
    sj = min(max(int(math.floor((sz - min_z) / c)), 0), nz - 1)

    wall, xs, zs = _build_wall_grid(world, min_x, min_z, c, nx, nz, use_wb)
    closing_places: List[str] = []
    start_kind = int(wall[sj, si])
    if start_kind != _KIND_FREE:
        raise ValueError(f"start point is not walkable: {_KIND_NAMES[start_kind]}")

    free_mask = wall == _KIND_FREE
    flooded = _flood_4(free_mask, si, sj)
    reached_cells = int(np.count_nonzero(flooded))
    area_m2 = round(reached_cells * (c * c), 6) + 0.0
    sealed = not _touches_box_border(flooded)

    # Count wall cells per kind 4-adjacent to the initial flooded region.
    adj = np.zeros((nz, nx), dtype=bool)
    adj[:, 1:] |= flooded[:, :-1]
    adj[:, :-1] |= flooded[:, 1:]
    adj[1:, :] |= flooded[:-1, :]
    adj[:-1, :] |= flooded[1:, :]
    border_walls = wall[adj & (wall != _KIND_FREE)]
    if border_walls.size:
        counts = np.bincount(border_walls, minlength=6)
    else:
        counts = np.zeros(6, dtype=np.int64)
    closed_by = {
        "bounds": int(counts[_KIND_BOUNDS]),
        "prop": int(counts[_KIND_PROP]),
        "barrier": int(counts[_KIND_BARRIER]),
        "terrain": int(counts[_KIND_TERRAIN]),
        "place": int(counts[_KIND_PLACE]),
    }

    if counts[_KIND_PLACE]:
        closing_places = _places_at(world, adj & (wall == _KIND_PLACE), xs, zs, min_x, min_z, c)

    leaks: List[Dict[str, float]] = []
    more_leaks = False
    truncated = False

    if not sealed:
        if time.monotonic() >= deadline:
            truncated = True
            more_leaks = True
        elif max_leaks == 0:
            more_leaks = True
        else:
            rank_grid, max_rank = _squared_clearance_ranks(wall != _KIND_FREE, c)
            work_free = free_mask.copy()
            still_open = True
            start_hood = frozenset(
                (si + di, sj + dj) for di in (-1, 0, 1) for dj in (-1, 0, 1)
            )

            while still_open and len(leaks) < max_leaks:
                if time.monotonic() >= deadline:
                    truncated = True
                    break
                pi, pj, timed_out = _climb_to_peak(
                    work_free, rank_grid, max_rank, si, sj, deadline
                )
                if timed_out:
                    truncated = True
                    break
                path, timed_out = _widest_path_to_border(
                    work_free, rank_grid, max_rank, pi, pj, deadline
                )
                if timed_out:
                    truncated = True
                    break
                if not path:
                    still_open = False
                    break

                seal = _choose_seal(path, rank_grid, max_rank, work_free, start_hood, c)
                if seal is None:
                    # Open area or start inside the constriction: nothing sealable.
                    break
                run_len, run_cells, _closed = seal
                width_m = round(run_len + 2.0 * FIGURE_RADIUS_M, 2) + 0.0
                first_i, first_j = run_cells[0]
                last_i, last_j = run_cells[-1]
                leak_x = _r2(0.5 * (float(xs[first_i]) + float(xs[last_i])))
                leak_z = _r2(0.5 * (float(zs[first_j]) + float(zs[last_j])))
                leaks.append({
                    "x": leak_x,
                    "z": leak_z,
                    "width_m": width_m,
                })

                for ri, rj in run_cells:
                    work_free[rj, ri] = False

                if time.monotonic() >= deadline:
                    truncated = True
                    break
                still_open, timed_out = _flood_reaches_border_timed(
                    work_free, si, sj, deadline
                )
                if timed_out:
                    truncated = True
                    break

            # Widest first; equal widths by position, so the order does not
            # depend on where the start lies.
            leaks.sort(key=lambda item: (-item["width_m"], item["x"], item["z"]))
            more_leaks = bool(still_open)

    return {
        "start": [_r2(sx), _r2(sz)],
        "box": {
            "min_x": _r2(min_x),
            "min_z": _r2(min_z),
            "max_x": _r2(max_x),
            "max_z": _r2(max_z),
        },
        "cell_m": float(c),
        "sealed": sealed,
        "area_m2": area_m2,
        "cells": reached_cells,
        "box_cells": total_cells,
        "leaks": leaks,
        "more_leaks": more_leaks,
        "truncated": truncated,
        "use_walk_bounds": use_wb,
        "closed_by": closed_by,
        "closed_by_places": closing_places,
    }


def check_enclosure(x: float, z: float, **kwargs: Any) -> Dict[str, Any]:
    """Load the active world DB once and run :func:`check` around ``(x, z)``."""
    return check(load_world(), x, z, **kwargs)
