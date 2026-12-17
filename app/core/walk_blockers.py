"""Server source of walk-blocking prop footprints (world metres, rotated boxes).

Collects every rotated rectangle on the world plane that blocks walking figures:

1. Hand-placed world props (``world_props``): effective flag is the placement's
   ``blocks`` override when non-null, otherwise the prop library's ``blocks``.
   Unlike ``world_props.prop_boxes`` (scatter clearance), placements inside
   location boundaries are NOT excluded, and no scatter margin is added.
2. Blocking along-stroke rows (``terrain_areas.meta.stroke.along[]`` with
   ``blocks: True``): every station produced by :mod:`app.core.stroke_stations`
   contributes one box (no occluder/footprint/occupancy rejection).

Box shape matches ``world_props.prop_boxes`` plus ``src``::

    {"id": str, "src": "prop" | "along",
     "x": float, "z": float, "yaw_deg": float,
     "half_w": float, "half_d": float}

where ``half_w = round(width_m / 2 + block_pad_m, 3)`` and
``half_d = round(depth_m / 2 + block_pad_m, 3)``; boxes with ``half_w <= 0`` or
``half_d <= 0`` are omitted.

Rotation convention matches ``packages/scene-render`` ``propBoxFootprint``,
``TerrainPayload.PropFootprints``, ``WorldPropsLayer`` (``Mat3.RotY``) and
``ScatterField.Drape`` alike: ``yaw = 0`` faces ``+z``, ``yaw = +90°`` (``+pi/2``)
faces ``+x``, mapping local ``(lx, lz)`` to world
``(cx + lx*cos(yaw) + lz*sin(yaw), cz - lx*sin(yaw) + lz*cos(yaw))``.
"""

import math
import threading
from typing import Any, Dict, List, Optional, Tuple

_GEOM_EPS = 1e-12

_cache_lock = threading.Lock()
_cache: Tuple[Any, Dict[str, List[Dict[str, Any]]]] = (None, {"boxes": []})


def _num(value: Any) -> Optional[float]:
    """Finite float for numeric non-bool values, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def world_prop_boxes() -> List[Dict[str, Any]]:
    """Blocker boxes of placed ``world_props`` in authoring order."""
    from app.core.props import (active_variant_tiers, prop_block_facts,
                                prop_ground_extent)
    from app.models.world_props import list_world_props, resolved_variant

    rows = list_world_props()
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


def along_boxes() -> List[Dict[str, Any]]:
    """Blocker boxes of ``meta.stroke.along`` rows with ``blocks: True``."""
    from app.core.props import (active_variant_tiers, prop_block_facts,
                                prop_ground_extent, prop_id_from_model_url)
    from app.core.stroke_stations import (along_seed, stroke_centre_line,
                                          stroke_stations)
    from app.models.terrain import list_areas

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


def _snapshot_key() -> Tuple[str, int, int, str, Tuple[str, ...]]:
    """Capture every cache dependency before reading any blocker input."""
    from app.core.db import get_db_path
    from app.core.scene_recipe import prop_lib_token, season_token
    from app.models.terrain import terrain_generation
    from app.models.world_props import world_props_generation

    return (
        str(get_db_path()),
        world_props_generation(),
        terrain_generation(),
        prop_lib_token(),
        season_token(),
    )


def snapshot() -> Dict[str, List[Dict[str, Any]]]:
    """Cached ``{"boxes": [...]}`` — world props first, then along rows, each
    in authoring order.

    SHARED AND READ-ONLY: the returned dict, its ``boxes`` list and every box
    dict inside it belong to the cache and are handed to every caller until a
    dependency generation moves. Callers that need to mutate entries must copy
    them first.
    """
    global _cache
    key = _snapshot_key()
    with _cache_lock:
        if _cache[0] != key:
            boxes = world_prop_boxes() + along_boxes()
            _cache = (key, {"boxes": boxes})
        return _cache[1]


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
