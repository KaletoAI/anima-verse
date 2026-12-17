"""Pure server port of ``packages/scene-render/src/stroke.ts`` station placement.

Computes the decorated centre line and regular along-stroke stations with the
exact FNV-1a / xorshift random stream and draw order of the TypeScript
reference, without DB or configuration access and without client-side instance
rejection (occluders, footprints, occupancy).
"""

import math
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.map_layout_apply import decorate_stroke, seeded_random

#: Duplicate-point / arc-end tolerance from packages/scene-render/src/stroke.ts:23.
STROKE_EPS = 1e-9
#: Per-entry instance cap from packages/scene-render/src/scatter.ts:170
#: (``SCATTER_MAX_PER_ENTRY``, used as default in stroke.ts:592).
MAX_PER_ENTRY = 2000

#: Toolbar / recipe defaults from packages/scene-render/src/stroke.ts:423-424.
STROKE_SPACING_DEFAULT_M = 10.0
STROKE_AMPLITUDE_DEFAULT_M = 2.0
_STROKE_STYLES = ("straight", "jagged", "wavy")


def _num(value: Any) -> Optional[float]:
    """Finite float for numeric non-bool values, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def seed_hash(seed: str) -> int:
    """FNV-1a 32-bit unsigned over UTF-16 code units (``scatterSeedHash``)."""
    data = str(seed).encode("utf-16-le")
    h = 2166136261
    for i in range(0, len(data), 2):
        code = data[i] | (data[i + 1] << 8)
        h = ((h ^ code) * 16777619) & 0xFFFFFFFF
    return h


def along_seed(area_id: str, index: int) -> str:
    """Row-stable seed ``terrain:along:<area_id>:<index>`` (no reshuffle epoch)."""
    return f"terrain:along:{area_id}:{int(index)}"


def variant_index(seed: str, ordinal: Any, count: Any) -> int:
    """``(seed_hash(seed) + ordinal) mod count``, or 0 when ``count <= 1``."""
    cn = _num(count)
    if cn is None:
        return 0
    n = math.floor(cn)
    if n <= 1:
        return 0
    on = _num(ordinal)
    if on is None:
        return 0
    i = math.floor(on)
    return (seed_hash(seed) + i) % n


def pinned_variant(variant: Any, count: Any) -> int:
    """Clamped pinned variant ``min(max(floor(v), 0), n - 1)``, or -1."""
    v = _num(variant)
    cn = _num(count)
    if v is None or cn is None:
        return -1
    n = math.floor(cn)
    if n < 1:
        return -1
    return min(max(math.floor(v), 0), n - 1)


def stroke_centre_line(recipe: Any) -> List[Tuple[float, float]]:
    """Decorated centre line ``[(x, z), ...]`` of a ``meta.stroke`` recipe."""
    if not isinstance(recipe, dict):
        return []
    raw_points = recipe.get("points")
    if not isinstance(raw_points, (list, tuple)):
        return []
    pts: List[List[float]] = []
    for pt in raw_points:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            return []
        x, z = _num(pt[0]), _num(pt[1])
        if x is None or z is None:
            return []
        pts.append([x, z])
    raw_style = recipe.get("style")
    style = (raw_style if isinstance(raw_style, str) and raw_style in _STROKE_STYLES
             else "straight")
    sp = _num(recipe.get("spacing_m"))
    am = _num(recipe.get("amplitude_m"))
    spacing = sp if (sp is not None and sp > 0.0) else STROKE_SPACING_DEFAULT_M
    amplitude = am if (am is not None and am > 0.0) else STROKE_AMPLITUDE_DEFAULT_M
    decorated = decorate_stroke(pts, style, spacing, amplitude)["points"]
    return [(float(p[0]), float(p[1])) for p in decorated]


def stroke_stations(
    line: Any,
    *,
    spacing_m: Any,
    offset_m: Any,
    seed: str,
    side: Optional[str] = None,
    yaw_deg: Any = None,
    yaw_mode: Optional[str] = None,
    start_m: Any = None,
    jitter_m: Any = None,
    variant_count: Any = None,
    variant: Any = None,
    max_points: Any = MAX_PER_ENTRY,
    jitter_rng: Optional[Callable[[], float]] = None,
) -> List[Dict[str, Any]]:
    """Stations along a decorated centre line — twin of ``stroke.ts``
    ``strokeStations`` without instance rejection.

    Returns ``[{"x", "z", "yaw", "ordinal", ("variant")}, ...]`` with ``yaw``
    in radians normalized to ``[0, 2*pi)``.
    """
    spacing = _num(spacing_m)
    offset = _num(offset_m)
    if spacing is None or spacing <= 0.0:
        return []
    if offset is None or offset < 0.0:
        return []
    if not isinstance(line, (list, tuple)):
        return []
    cleaned: List[Tuple[float, float]] = []
    for pt in line:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            return []
        x, z = _num(pt[0]), _num(pt[1])
        if x is None or z is None:
            return []
        if (cleaned
                and abs(cleaned[-1][0] - x) < STROKE_EPS
                and abs(cleaned[-1][1] - z) < STROKE_EPS):
            continue
        cleaned.append((x, z))
    if len(cleaned) < 2:
        return []

    cum = [0.0]
    for i in range(1, len(cleaned)):
        cum.append(cum[i - 1] + math.hypot(cleaned[i][0] - cleaned[i - 1][0],
                                           cleaned[i][1] - cleaned[i - 1][1]))
    total = cum[-1]
    if not (total > 0.0):
        return []

    sides = [-1] if side == "left" else ([1, -1] if side == "both" else [1])
    alternate = side == "alternate"
    st = _num(start_m)
    start = min(st, spacing) if (st is not None and st >= 0.0) else spacing / 2.0
    rnd = seeded_random(seed) if yaw_mode == "random" else None
    yd = _num(yaw_deg)
    yaw_rel = (yd if yd is not None else 0.0) * math.pi / 180.0
    vc = _num(variant_count)
    variants = math.floor(vc) if vc is not None else 0
    mixing = variants > 1
    vv = _num(variant)
    pinned = (pinned_variant(vv, variants)
              if (mixing and vv is not None and vv >= 0.0) else -1)
    mp = _num(max_points) if max_points is not None else float(MAX_PER_ENTRY)
    if mp is None or mp <= 0.0:
        return []
    limit = math.floor(mp)
    tau = math.pi * 2.0
    jm = _num(jitter_m)
    jitter = jm if (jm is not None and jm > 0.0) else 0.0
    jitter_rnd = (
        (jitter_rng if jitter_rng is not None else seeded_random(f"{seed}:jitter"))
        if jitter > 0.0 else None
    )

    out: List[Dict[str, Any]] = []
    seg = 1
    ordinal = 0
    s = 0.0
    k = 0
    while True:
        if jitter_rnd is not None:
            j = (2.0 * jitter_rnd() - 1.0) * jitter
            s = (start + j) if k == 0 else (s + spacing + j)
            if s < 0.0:
                s = 0.0
        else:
            s = start + k * spacing
        if s > total + STROKE_EPS:
            break
        if len(out) >= limit:
            break
        while seg < len(cleaned) - 1 and cum[seg] < s - STROKE_EPS:
            seg += 1
        ax, az = cleaned[seg - 1]
        bx, bz = cleaned[seg]
        seg_len = cum[seg] - cum[seg - 1]
        t = min(1.0, max(0.0, (s - cum[seg - 1]) / seg_len)) if seg_len > 0.0 else 0.0
        dx = (bx - ax) / seg_len
        dz = (bz - az) / seg_len
        px = ax + t * (bx - ax)
        pz = az + t * (bz - az)
        heading = math.atan2(dx, dz)
        at = [1 if k % 2 == 0 else -1] if alternate else sides
        for sign in at:
            index = ordinal
            ordinal += 1
            x = px + (-dz if sign > 0 else dz) * offset + 0.0
            z = pz + (dx if sign > 0 else -dx) * offset + 0.0
            raw_yaw = (rnd() * tau if rnd is not None
                       else heading + (0.0 if sign > 0 else math.pi) + yaw_rel)
            yaw = math.fmod(math.fmod(raw_yaw, tau) + tau, tau) + 0.0
            entry: Dict[str, Any] = {
                "x": x,
                "z": z,
                "yaw": yaw,
                "ordinal": index,
            }
            if mixing:
                entry["variant"] = (pinned if pinned >= 0
                                    else variant_index(seed, index, variants))
            out.append(entry)
        k += 1
    return out
