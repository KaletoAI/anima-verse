"""World lights — lights WITHOUT a model on the world plane (Paket 3).

The world-props twin for light alone: a coloured fill that paints an alley, the
spill of a sign whose mesh is somewhere else, a cone out of a doorway in the
wilderness. One row = one point in world metres, a height above the ground the
renderer samples under it, and the light's own fields
(:func:`app.core.light_spec.sanitize_fields` — kind omni|spot, colour,
intensity, range, flicker, when, glow).

Lights INSIDE a location are not here: they belong to the room (or the ground
room) they shine in, ``rooms[].layout.lights`` (map3d_sanitize.sanitize_room_lights).

The worldmap payload carries every row as ``world_lights`` (contract § A9c),
unfiltered by fog like the world props; a spot's ``dir_deg`` is already a
world bearing (0 = south/+z, 90 = east/+x).
"""

import json
import math
import secrets
import threading
from typing import Any, Dict, List, Optional, Tuple

from app.core.db import get_connection, transaction
from app.core.timeutils import utc_now_iso

#: World coordinates a light may carry (the world props' box).
MAX_COORD = 100_000.0
#: How many lights one world may carry outside its locations.
MAX_WORLD_LIGHTS = 400

_generation_lock = threading.Lock()
_generation = 0
_cache: Tuple[Any, List[Dict[str, Any]]] = (None, [])


def world_lights_generation() -> int:
    with _generation_lock:
        return _generation


def _bump_generation() -> None:
    global _generation
    with _generation_lock:
        _generation += 1
    from app.core import sync_topics
    sync_topics.notify("world", to=sync_topics.Everyone())


def _finite(value: Any) -> Optional[float]:
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return num if math.isfinite(num) else None


def sanitize_world_light(raw: Any) -> Dict[str, Any]:
    """Whitelist + coerce one row; raises ValueError on junk (no colour, no
    position). Numbers of the light are clamped by light_spec — the strict
    refusal is World Dev's (light_spec.check_fields)."""
    from app.core import light_spec
    if not isinstance(raw, dict):
        raise ValueError("world light must be an object")
    light = light_spec.sanitize_fields(raw.get("light") if isinstance(raw.get("light"), dict) else raw,
                                       glow_default=light_spec.GLOW_DEFAULT_FREE)
    if light is None:
        raise ValueError("world light needs a colour #rrggbb")
    out: Dict[str, Any] = {"id": str(raw.get("id") or "").strip() or f"wl_{secrets.token_hex(4)}"}
    for key in ("x", "z"):
        num = _finite(raw.get(key))
        if num is None or abs(num) > MAX_COORD:
            raise ValueError(f"{key} must be a finite number within ±{MAX_COORD:g}")
        out[key] = round(num, 2)
    h = _finite(raw.get("height_m", light_spec.HEIGHT_DEFAULT_M))
    if h is None:
        raise ValueError("height_m must be a finite number")
    lo, hi = light_spec.LIMITS["height_m"]
    out["height_m"] = round(min(hi, max(lo, h)), 3)
    out["label"] = str(raw.get("label") or "").strip()[:60]
    out["light"] = light
    return out


def _row(r: Any) -> Dict[str, Any]:
    try:
        light = json.loads(r[4] or "{}")
    except ValueError:
        light = {}
    return {"id": r[0], "x": float(r[1]), "z": float(r[2]), "height_m": float(r[3]),
            "light": light, "label": r[5] or ""}


def list_world_lights() -> List[Dict[str, Any]]:
    conn = get_connection()
    rows = conn.execute("SELECT id, x, z, height_m, light, label FROM world_lights "
                        "ORDER BY created_at ASC, rowid ASC").fetchall()
    return [_row(r) for r in rows]


def get_world_light(light_id: str) -> Optional[Dict[str, Any]]:
    conn = get_connection()
    r = conn.execute("SELECT id, x, z, height_m, light, label FROM world_lights WHERE id=?",
                     (str(light_id or "").strip(),)).fetchone()
    return _row(r) if r else None


def count_world_lights() -> int:
    conn = get_connection()
    row = conn.execute("SELECT COUNT(*) FROM world_lights").fetchone()
    return int(row[0] if row else 0)


def save_world_light(raw: Any, must_exist: bool = False) -> Dict[str, Any]:
    """Create or replace one row; the cap is checked on create only. With
    ``must_exist`` an update of a removed row raises ``bulk_edit.GoneError``."""
    entry = sanitize_world_light(raw)
    now = utc_now_iso("microseconds")
    blob = json.dumps(entry["light"], sort_keys=True)
    with transaction() as conn:
        exists = conn.execute("SELECT 1 FROM world_lights WHERE id=?", (entry["id"],)).fetchone()
        if must_exist and exists is None:
            from app.core.bulk_edit import GoneError
            raise GoneError("world light")
        if exists is None:
            n = conn.execute("SELECT COUNT(*) FROM world_lights").fetchone()[0]
            if int(n) >= MAX_WORLD_LIGHTS:
                raise ValueError(f"at most {MAX_WORLD_LIGHTS} world lights per world")
            conn.execute("INSERT INTO world_lights (id, x, z, height_m, light, label, created_at, "
                         "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (entry["id"], entry["x"], entry["z"], entry["height_m"], blob,
                          entry["label"], now, now))
        else:
            conn.execute("UPDATE world_lights SET x=?, z=?, height_m=?, light=?, label=?, "
                         "updated_at=? WHERE id=?",
                         (entry["x"], entry["z"], entry["height_m"], blob, entry["label"], now,
                          entry["id"]))
    _bump_generation()
    return entry


def delete_world_light(light_id: str) -> bool:
    with transaction() as conn:
        cur = conn.execute("DELETE FROM world_lights WHERE id=?", (str(light_id or "").strip(),))
        deleted = cur.rowcount > 0
    if deleted:
        _bump_generation()
    return deleted


def payload_rows() -> List[Dict[str, Any]]:
    """The worldmap's ``world_lights`` block (§ A9c): ``{id, x, z, height_m,
    light}`` per row, the light in its canonical form plus ``offset_m``
    [0, 0] and ``height_m`` (the prop-light shape every renderer reads).
    Cached per database and generation; empty list when the world has none."""
    global _cache
    from app.core.db import get_db_path
    key = (str(get_db_path()), world_lights_generation())
    if _cache[0] == key:
        return _cache[1]
    from app.core import light_spec
    out: List[Dict[str, Any]] = []
    for row in list_world_lights():
        light = light_spec.sanitize_fields(row["light"], glow_default=light_spec.GLOW_DEFAULT_FREE)
        if light is None:
            continue
        light["offset_m"] = [0.0, 0.0]
        light["height_m"] = row["height_m"]
        out.append({"id": row["id"], "x": row["x"], "z": row["z"],
                    "height_m": row["height_m"], "light": light})
    _cache = (key, out)
    return out
