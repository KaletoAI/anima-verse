"""Server source of walk-blocking geometry (world metres).

Collects the three walk-blocker inputs of a world into one generation-keyed
snapshot (``{"boxes": [...], "barriers": [...], "walk_bounds": [...] | None}``):

1. **Rotated blocker boxes (``boxes``)**:
   - Hand-placed world props (``world_props``): effective flag is the
     placement's ``blocks`` override when non-null, otherwise the prop library's
     ``blocks``. Unlike ``world_props.prop_boxes`` (scatter clearance),
     placements inside location boundaries are NOT excluded, and no scatter
     margin is added.
   - Blocking along-stroke rows (``terrain_areas.meta.stroke.along[]`` with
     ``blocks: True``): every station produced by :mod:`app.core.stroke_stations`
     contributes one box (no occluder/footprint/occupancy rejection).
   - The pillars of every viaduct (``scenery``, Paket 6): one box each, id
     ``<viaduct>:<n>``.
   Shape::

       {"id": str, "src": "prop" | "along" | "viaduct",
        "x": float, "z": float, "yaw_deg": float,
        "half_w": float, "half_d": float}

   where ``half_w = round(width_m / 2 + block_pad_m, 3)`` and
   ``half_d = round(depth_m / 2 + block_pad_m, 3)``; boxes with ``half_w <= 0``
   or ``half_d <= 0`` are omitted.
2. **Barrier polygons (``barriers``)**: every painted terrain area whose
   effective catalog type is an impassable overlay (``meta.overlay: True`` and
   ``passable: False``), in paint order (``terrain.list_areas()``), carrying
   its stored polygon (including widened stroke ribbons)::

       {"id": str, "kind": str, "inside_places": bool,
        "polygon": [[float, float], ...]}

   where ``inside_places`` resolves ``area.meta.applies_inside_places`` first,
   then ``type.meta.applies_inside_places``, else ``False``.
3. **Outer walkable world ring (``walk_bounds``)**: one simple polygon without
   holes in world metres (3..256 finite points, ``|coord| <= 100_000``, rounded
   to 2 decimals, non-self-intersecting, positive area) stored in ``world_kv``
   under ``walk.bounds``, or ``None`` when the world is unbounded::

       [[float, float], ...] | None

Rotation convention for ``boxes`` matches ``packages/scene-render``
``propBoxFootprint``, ``TerrainPayload.PropFootprints``, ``WorldPropsLayer``
(``Mat3.RotY``) and ``ScatterField.Drape`` alike: ``yaw = 0`` faces ``+z``,
``yaw = +90°`` (``+pi/2``) faces ``+x``, mapping local ``(lx, lz)`` to world
``(cx + lx*cos(yaw) + lz*sin(yaw), cz - lx*sin(yaw) + lz*cos(yaw))``.
"""

from copy import deepcopy
import json
import math
import threading
from typing import Any, Dict, List, Optional, Tuple

from app.core.log import get_logger

logger = get_logger(__name__)

_GEOM_EPS = 1e-12

WALK_BOUNDS_KEY = "walk.bounds"
WALK_BOUNDS_MIN_POINTS = 3
WALK_BOUNDS_MAX_POINTS = 256
WALK_BOUNDS_MAX_COORD = 100_000.0

_walk_bounds_gen_lock = threading.Lock()
_walk_bounds_gen = 0


def walk_bounds_generation() -> int:
    """Return the generation of committed ``walk_bounds`` writes."""
    with _walk_bounds_gen_lock:
        return _walk_bounds_gen


def _bump_walk_bounds_generation() -> None:
    global _walk_bounds_gen
    with _walk_bounds_gen_lock:
        _walk_bounds_gen += 1
    from app.core import sync_topics
    sync_topics.notify("world", to=sync_topics.Everyone())


_cache_lock = threading.Lock()
_cache: Tuple[Any, Dict[str, Any]] = (
    None,
    {"boxes": [], "barriers": [], "walk_bounds": None},
)


def _num(value: Any) -> Optional[float]:
    """Finite float for numeric non-bool values, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        val = float(value)
    except OverflowError:
        return None
    return val if math.isfinite(val) else None


def sanitize_walk_bounds(raw: Any) -> Optional[List[List[float]]]:
    """Validate and normalize ``walk_bounds`` into a closed ring or ``None``.

    Accepts ``None`` (no outer bound) or a list of ``[x, z]`` pairs (booleans
    refused, finite, ``|coord| <= 100_000``, rounded to 2 decimals). Exactly
    one repeated closing vertex equal to the first vertex is stripped; any
    remaining repeated consecutive vertices (including duplicates after
    rounding or multiple closing points) raise ``ValueError``. The resulting
    ring must have 3..256 points, must not self-intersect and must enclose a
    positive area.
    """
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ValueError("walk_bounds must be a list of [x, z] points or null")
    if len(raw) < WALK_BOUNDS_MIN_POINTS:
        raise ValueError(
            f"walk_bounds needs {WALK_BOUNDS_MIN_POINTS}.."
            f"{WALK_BOUNDS_MAX_POINTS} points"
        )
    pts: List[List[float]] = []
    for pt in raw:
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            raise ValueError("walk_bounds points must be [x, z] pairs")
        x = _num(pt[0])
        z = _num(pt[1])
        if x is None or z is None:
            raise ValueError("walk_bounds points must be finite [x, z] numbers")
        if abs(x) > WALK_BOUNDS_MAX_COORD or abs(z) > WALK_BOUNDS_MAX_COORD:
            raise ValueError("walk_bounds coordinate out of range")
        pts.append([round(x, 2) + 0.0, round(z, 2) + 0.0])
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts.pop()
    if len(pts) >= 2 and any(
        pts[i] == pts[(i + 1) % len(pts)] for i in range(len(pts))
    ):
        raise ValueError("walk_bounds has repeated consecutive points")
    if not WALK_BOUNDS_MIN_POINTS <= len(pts) <= WALK_BOUNDS_MAX_POINTS:
        raise ValueError(
            f"walk_bounds needs {WALK_BOUNDS_MIN_POINTS}.."
            f"{WALK_BOUNDS_MAX_POINTS} points"
        )
    from app.core.world_geometry import polygon_area, polygon_self_intersects
    if polygon_self_intersects(pts):
        raise ValueError("walk_bounds polygon must not self-intersect")
    if polygon_area(pts) <= 0.0:
        raise ValueError("walk_bounds polygon must have positive area")
    return pts


def get_walk_bounds() -> Optional[List[List[float]]]:
    """Read ``walk.bounds`` from ``world_kv`` (``strict=True`` on DB errors;
    corrupt JSON or invalid stored geometry logs a warning and returns None)."""
    from app.models.world import get_world_setting
    raw = get_world_setting(WALK_BOUNDS_KEY, "", strict=True)
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return sanitize_walk_bounds(parsed)
    except ValueError as exc:
        logger.warning("invalid %s in world_kv — ignoring (%s)",
                       WALK_BOUNDS_KEY, exc)
        return None


def set_walk_bounds(raw: Any) -> Optional[List[List[float]]]:
    """Sanitize and persist ``walk_bounds`` in ``world_kv`` in one transaction
    (UPSERT, or DELETE when ``None``). Does not swallow DB errors; bumps
    :func:`walk_bounds_generation` after commit and returns the stored value."""
    from app.core.db import transaction
    cleaned = sanitize_walk_bounds(raw)
    with transaction() as conn:
        if cleaned is None:
            conn.execute("DELETE FROM world_kv WHERE key=?", (WALK_BOUNDS_KEY,))
        else:
            conn.execute(
                "INSERT INTO world_kv (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (WALK_BOUNDS_KEY, json.dumps(cleaned, separators=(",", ":"))),
            )
    _bump_walk_bounds_generation()
    return cleaned


def world_prop_boxes() -> List[Dict[str, Any]]:
    """Blocker boxes of placed ``world_props`` in authoring order."""
    from app.core.props import (active_variant_tiers, prop_block_facts,
                                prop_ground_extent)
    from app.models.world_props import list_world_props, resolved_variant

    rows = [r for r in list_world_props() if not _building_polygon(r["prop_id"])]
    if not rows:
        return []

    block_facts: Dict[str, Dict[str, Any]] = {}
    published: Dict[str, List[int]] = {}
    extents: Dict[Tuple[str, Optional[int]], Dict[str, float]] = {}
    out: List[Dict[str, Any]] = []

    for row in rows:
        pid = row["prop_id"]
        if pid not in block_facts:
            block_facts[pid] = prop_block_facts(pid)
        facts = block_facts[pid]
        if not facts:
            continue
        effective_blocks = (facts["blocks"] if row["blocks"] is None
                            else bool(row["blocks"]))
        if not effective_blocks:
            continue
        if pid not in published:
            published[pid] = [int(e.get("variant") or 0)
                              for e in active_variant_tiers(pid)]
        store = published[pid]
        if store:
            pos = resolved_variant(row["id"], row["variant"], len(store))
            store_index: Optional[int] = store[pos]
        else:
            store_index = None
        if (pid, store_index) not in extents:
            extents[(pid, store_index)] = prop_ground_extent(pid, store_index)
        dims = extents[(pid, store_index)]
        if not dims:
            continue
        pad = facts["block_pad_m"]
        half_w = round(dims["width_m"] / 2.0 + pad, 3)
        half_d = round(dims["depth_m"] / 2.0 + pad, 3)
        if half_w <= 0.0 or half_d <= 0.0:
            continue
        out.append({
            "id": row["id"],
            "src": "prop",
            "x": row["x"],
            "z": row["z"],
            "yaw_deg": row["yaw_deg"],
            "half_w": half_w,
            "half_d": half_d,
        })
    return out


def _building_polygon(prop_id: str) -> Optional[Dict[str, Any]]:
    """The spec of a backdrop building whose outline is no box, else None."""
    from app.core import building_props
    found = building_props.record(prop_id)
    if not found or building_props.is_rectangle(building_props.outline_of(found["spec"])):
        return None
    return found["spec"]


def building_barriers() -> List[Dict[str, Any]]:
    """The backdrop buildings with corners (Paket 5): their outline blocks like
    a painted barrier, inside places too."""
    from app.core import building_props
    from app.models.world_props import list_world_props
    out = []
    for row in list_world_props():
        if row["blocks"] is False:
            continue
        spec = _building_polygon(row["prop_id"])
        if spec:
            out.append({"id": row["id"], "kind": "building", "inside_places": True,
                        "polygon": [[round(px, 3), round(pz, 3)] for px, pz in
                                    building_props.world_ring(spec, row["x"], row["z"], row["yaw_deg"])]})
    return out


def along_boxes(
    areas: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Blocker boxes of ``meta.stroke.along`` rows with ``blocks: True``."""
    from app.core.props import (active_variant_tiers, prop_block_facts,
                                prop_ground_extent, prop_id_from_model_url)
    from app.core.stroke_stations import (along_seed, stroke_centre_line,
                                          stroke_stations)
    from app.models.terrain import list_areas

    if areas is None:
        areas = list_areas()
    if not areas:
        return []

    block_facts: Dict[str, Dict[str, Any]] = {}
    tiers_cache: Dict[str, List[Dict[str, Any]]] = {}
    extents: Dict[Tuple[str, Optional[int]], Dict[str, float]] = {}
    out: List[Dict[str, Any]] = []

    for area in areas:
        meta = area.get("meta")
        if not isinstance(meta, dict):
            continue
        stroke = meta.get("stroke")
        if not isinstance(stroke, dict):
            continue
        along = stroke.get("along")
        if not isinstance(along, list) or not along:
            continue
        area_id = str(area.get("id") or "")
        line: Optional[List[Tuple[float, float]]] = None
        for row_index, row in enumerate(along):
            if not isinstance(row, dict) or row.get("blocks") is not True:
                continue
            pid = prop_id_from_model_url(row.get("model"))
            if not pid:
                continue
            if pid not in block_facts:
                block_facts[pid] = prop_block_facts(pid)
            facts = block_facts[pid]
            if not facts:
                continue
            if line is None:
                line = stroke_centre_line(stroke)
            if len(line) < 2:
                break
            if pid not in tiers_cache:
                tiers_cache[pid] = active_variant_tiers(pid)
            tiers = tiers_cache[pid]
            stations = stroke_stations(
                line,
                spacing_m=row.get("spacing_m"),
                offset_m=row.get("offset_m", 0.0),
                seed=along_seed(area_id, row_index),
                side=row.get("side"),
                yaw_deg=row.get("yaw_deg"),
                yaw_mode=row.get("yaw_mode"),
                start_m=row.get("start_m"),
                jitter_m=row.get("spacing_jitter_m"),
                variant_count=len(tiers),
                variant=row.get("variant"),
            )
            pad = facts["block_pad_m"]
            for st in stations:
                if tiers:
                    pos = int(st.get("variant", 0))
                    store_index: Optional[int] = int(
                        tiers[pos].get("variant") or 0)
                else:
                    store_index = None
                if (pid, store_index) not in extents:
                    extents[(pid, store_index)] = prop_ground_extent(
                        pid, store_index)
                dims = extents[(pid, store_index)]
                if not dims:
                    continue
                half_w = round(dims["width_m"] / 2.0 + pad, 3)
                half_d = round(dims["depth_m"] / 2.0 + pad, 3)
                if half_w <= 0.0 or half_d <= 0.0:
                    continue
                yaw_deg = round(math.degrees(st["yaw"]), 2) + 0.0
                out.append({
                    "id": f"{area_id}:{row_index}:{st['ordinal']}",
                    "src": "along",
                    "x": float(st["x"]) + 0.0,
                    "z": float(st["z"]) + 0.0,
                    "yaw_deg": yaw_deg,
                    "half_w": half_w,
                    "half_d": half_d,
                })
    return out


def barrier_areas(
    areas: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Impassable overlay areas in paint order (``terrain.list_areas()``)."""
    from app.core.terrain_types import (INSIDE_PLACES_KEY, effective_catalog,
                                        is_overlay)
    from app.models.terrain import list_areas

    if areas is None:
        areas = list_areas()
    if not areas:
        return []
    catalog = effective_catalog()
    barrier_defaults: Dict[str, bool] = {}
    for kind, entry in catalog.items():
        if is_overlay(entry) and not bool(entry.get("passable", True)):
            tmeta = entry.get("meta")
            barrier_defaults[kind] = bool(
                isinstance(tmeta, dict)
                and tmeta.get(INSIDE_PLACES_KEY) is True
            )
    if not barrier_defaults:
        return []
    out: List[Dict[str, Any]] = []
    for area in areas:
        kind = str(area.get("kind") or "")
        if kind not in barrier_defaults:
            continue
        ameta = area.get("meta")
        if (isinstance(ameta, dict)
                and INSIDE_PLACES_KEY in ameta
                and isinstance(ameta[INSIDE_PLACES_KEY], bool)):
            inside = ameta[INSIDE_PLACES_KEY]
        else:
            inside = barrier_defaults[kind]
        poly = area.get("polygon")
        out.append({
            "id": str(area.get("id") or ""),
            "kind": kind,
            "inside_places": inside,
            "polygon": ([list(pt) for pt in poly]
                        if isinstance(poly, list) else poly),
        })
    return out


def _snapshot_key() -> Tuple[Any, ...]:
    """Capture every cache dependency before reading any blocker input."""
    from app.core.db import get_db_path
    from app.core.scene_recipe import prop_lib_token, season_token
    from app.core.terrain_types import types_generation, types_json_stat
    from app.models.scenery import scenery_generation
    from app.models.terrain import terrain_generation
    from app.models.world_props import world_props_generation

    return (
        str(get_db_path()),
        world_props_generation(),
        terrain_generation(),
        types_generation(),
        types_json_stat(),
        walk_bounds_generation(),
        prop_lib_token(),
        season_token(),
        scenery_generation(),
    )


def snapshot(
    *,
    areas: Optional[List[Dict[str, Any]]] = None,
    areas_key: Any = None,
) -> Dict[str, Any]:
    """Cached ``{"boxes": [...], "barriers": [...], "walk_bounds": [...] | None}``.

    SHARED AND READ-ONLY: the returned dict and every list/dict inside it
    belong to the cache and are handed to every caller until a dependency
    generation moves. Callers that serialize or mutate entries must use
    :func:`payload_block` or copy first.

    LOCK ORDER: ``app.models.terrain.terrain_sig`` holds ``terrain._sig_lock``
    while calling :func:`payload_block` / :func:`snapshot`, which acquires
    ``_cache_lock``. This module must therefore NEVER call ``terrain_sig``.
    """
    global _cache
    key = _snapshot_key()
    with _cache_lock:
        if _cache[0] != key:
            from app.models.terrain import list_areas
            use_areas = (areas
                         if areas is not None and areas_key == key
                         else list_areas())
            from app.models.scenery import pillar_boxes
            boxes = world_prop_boxes() + along_boxes(areas=use_areas) + pillar_boxes()
            barriers = barrier_areas(areas=use_areas) + building_barriers()
            bounds = get_walk_bounds()
            _cache = (key, {
                "boxes": boxes,
                "barriers": barriers,
                "walk_bounds": bounds,
            })
        return _cache[1]


def payload_block(
    *,
    areas: Optional[List[Dict[str, Any]]] = None,
    areas_key: Any = None,
) -> Dict[str, Any]:
    """Deep copy of :func:`snapshot` for payload serializers and hashing."""
    return deepcopy(snapshot(areas=areas, areas_key=areas_key))


# ── Pure rotated-box geometry ────────────────────────────────────────────


def _unpack_box(
    box: Any, inflate: Any = 0.0
) -> Optional[Tuple[float, float, float, float, float]]:
    """Validate ``box`` and ``inflate`` into ``(cx, cz, yaw_rad, hw, hd)``."""
    if not isinstance(box, dict):
        return None
    cx = _num(box.get("x"))
    cz = _num(box.get("z"))
    hw0 = _num(box.get("half_w"))
    hd0 = _num(box.get("half_d"))
    inf = _num(inflate)
    if cx is None or cz is None or hw0 is None or hd0 is None or inf is None:
        return None
    if hw0 <= 0.0 or hd0 <= 0.0:
        return None
    hw = hw0 + inf
    hd = hd0 + inf
    if hw <= 0.0 or hd <= 0.0:
        return None
    yaw_deg = _num(box.get("yaw_deg"))
    yaw_rad = math.radians(yaw_deg if yaw_deg is not None else 0.0)
    return (cx, cz, yaw_rad, hw, hd)


def box_corners(
    box: Dict[str, Any], inflate: float = 0.0
) -> List[Tuple[float, float]]:
    """Four world-metre corners ``[(-hw,-hd), (+hw,-hd), (+hw,+hd), (-hw,+hd)]``
    mapped through the ``propBoxFootprint`` / ``TerrainPayload.PropFootprints``
    transform; ``[]`` for a degenerate box."""
    unpacked = _unpack_box(box, inflate)
    if unpacked is None:
        return []
    cx, cz, yaw_rad, hw, hd = unpacked
    cos_y = math.cos(yaw_rad)
    sin_y = math.sin(yaw_rad)
    return [
        (cx + lx * cos_y + lz * sin_y, cz - lx * sin_y + lz * cos_y)
        for lx, lz in ((-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd))
    ]


def point_in_box(
    box: Dict[str, Any], x: float, z: float, inflate: float = 0.0
) -> bool:
    """Whether world point ``(x, z)`` lies inside ``box`` (edges inclusive),
    with both half-extents grown by ``inflate``."""
    px, pz = _num(x), _num(z)
    if px is None or pz is None:
        return False
    unpacked = _unpack_box(box, inflate)
    if unpacked is None:
        return False
    cx, cz, yaw_rad, hw, hd = unpacked
    cos_y = math.cos(yaw_rad)
    sin_y = math.sin(yaw_rad)
    dx = px - cx
    dz = pz - cz
    lx = dx * cos_y - dz * sin_y
    lz = dx * sin_y + dz * cos_y
    return abs(lx) <= hw + _GEOM_EPS and abs(lz) <= hd + _GEOM_EPS


def segment_hits_box(
    ax: float,
    az: float,
    bx: float,
    bz: float,
    box: Dict[str, Any],
    inflate: float = 0.0,
) -> bool:
    """Whether closed world segment ``(ax, az) -> (bx, bz)`` touches ``box``
    (interior or rim), with both half-extents grown by ``inflate``."""
    x0w, z0w = _num(ax), _num(az)
    x1w, z1w = _num(bx), _num(bz)
    if x0w is None or z0w is None or x1w is None or z1w is None:
        return False
    unpacked = _unpack_box(box, inflate)
    if unpacked is None:
        return False
    cx, cz, yaw_rad, hw, hd = unpacked
    cos_y = math.cos(yaw_rad)
    sin_y = math.sin(yaw_rad)
    dx0, dz0 = x0w - cx, z0w - cz
    dx1, dz1 = x1w - cx, z1w - cz
    x0 = dx0 * cos_y - dz0 * sin_y
    z0 = dx0 * sin_y + dz0 * cos_y
    x1 = dx1 * cos_y - dz1 * sin_y
    z1 = dx1 * sin_y + dz1 * cos_y

    t_min = 0.0
    t_max = 1.0
    for p0, p1, half in ((x0, x1, hw + _GEOM_EPS), (z0, z1, hd + _GEOM_EPS)):
        delta = p1 - p0
        if abs(delta) < 1e-15:
            if abs(p0) > half:
                return False
        else:
            t1 = (-half - p0) / delta
            t2 = (half - p0) / delta
            if t1 > t2:
                t1, t2 = t2, t1
            if t1 > t_min:
                t_min = t1
            if t2 < t_max:
                t_max = t2
            if t_min > t_max:
                return False
    return True


def box_hits_aabb(
    box: Dict[str, Any],
    min_x: float,
    min_z: float,
    max_x: float,
    max_z: float,
    inflate: float = 0.0,
) -> bool:
    """Whether ``box`` (grown by ``inflate``) overlaps the closed world-axis
    box ``[min_x, max_x] x [min_z, max_z]`` (exact 2D SAT, edge touch counts)."""
    x_lo, z_lo = _num(min_x), _num(min_z)
    x_hi, z_hi = _num(max_x), _num(max_z)
    if x_lo is None or z_lo is None or x_hi is None or z_hi is None:
        return False
    if x_lo > x_hi or z_lo > z_hi:
        return False
    unpacked = _unpack_box(box, inflate)
    if unpacked is None:
        return False
    cx, cz, yaw_rad, hw, hd = unpacked
    cos_y = math.cos(yaw_rad)
    sin_y = math.sin(yaw_rad)
    abs_cos = abs(cos_y)
    abs_sin = abs(sin_y)

    ax = (x_lo + x_hi) * 0.5
    az = (z_lo + z_hi) * 0.5
    ahw = (x_hi - x_lo) * 0.5
    ahd = (z_hi - z_lo) * 0.5
    dx = ax - cx
    dz = az - cz

    if abs(dx) > ahw + hw * abs_cos + hd * abs_sin + _GEOM_EPS:
        return False
    if abs(dz) > ahd + hw * abs_sin + hd * abs_cos + _GEOM_EPS:
        return False
    if abs(dx * cos_y - dz * sin_y) > hw + ahw * abs_cos + ahd * abs_sin + _GEOM_EPS:
        return False
    if abs(dx * sin_y + dz * cos_y) > hd + ahw * abs_sin + ahd * abs_cos + _GEOM_EPS:
        return False
    return True


def point_blocked(
    x: float,
    z: float,
    *,
    in_place: bool,
    radius: float = 0.0,
) -> str:
    """Why world point ``(x, z)`` cannot be stood on, or ``""`` when clear.

    Reads :func:`snapshot` and checks in strict precedence order:

    1. ``"bounds"`` — ``walk_bounds`` is set and ``(x, z)`` lies outside it;
    2. ``"prop"`` — ``(x, z)`` lies inside a blocker box grown by ``radius``;
    3. ``"barrier"`` — distance to a barrier polygon is ``<= radius`` and
       either ``inside_places`` is True or ``in_place`` is False.
    """
    px, pz, rad = _num(x), _num(z), _num(radius)
    if px is None or pz is None or rad is None:
        raise ValueError("point_blocked requires finite x, z and radius")
    from app.core.world_geometry import point_in_polygon, polygon_distance

    snap = snapshot()
    wb = snap.get("walk_bounds")
    if wb is not None:
        if not point_in_polygon(px, pz, wb) and polygon_distance(px, pz, wb) > _GEOM_EPS:
            return "bounds"
    for box in snap.get("boxes") or ():
        if point_in_box(box, px, pz, inflate=rad):
            return "prop"
    for barrier in snap.get("barriers") or ():
        if not (barrier.get("inside_places") or not in_place):
            continue
        poly = barrier.get("polygon")
        if poly and polygon_distance(px, pz, poly) <= rad + _GEOM_EPS:
            return "barrier"
    return ""
