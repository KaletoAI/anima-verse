"""World Dev: small helpers several tool modules share — result lines, map geometry, the run's build box, ids."""
from __future__ import annotations

import secrets
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core import world_dev_runs as wr
from app.core.world_dev.registry import MAX_LIST_LINES, MAX_RESULT_CHARS, ToolRefusal


# ── Formatting helpers ───────────────────────────────────────────────────

def _g(value: Any) -> str:
    try:
        # Rounded first: a turned outline ends at 6e-16, not at 0.
        return f"{round(float(value), 6) + 0.0:g}"
    except (TypeError, ValueError):
        return "?"


def _short(text: Any, n: int = 160) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def _where(loc: Dict[str, Any]) -> str:
    if loc.get("pos_x") is None or loc.get("pos_z") is None:
        return "unplaced"
    yaw = float(loc.get("yaw_deg") or 0.0)
    return (f"({_g(loc['pos_x'])},{_g(loc['pos_z'])})"
            + (f" yaw {_g(yaw)}" if yaw else ""))


def _width(loc: Dict[str, Any]) -> str:
    from app.core.location_model3d import derive_plan_width_m
    try:
        w = derive_plan_width_m(str(loc.get("id") or ""), loc.get("map3d"))
    except Exception:  # noqa: BLE001 — a size is a hint, never a failure
        w = 0.0
    return f"{_g(w)} m" if w > 0 else "no outline"


#: Characters _cap_lines keeps free for its "… N more" line.
_CAP_RESERVE = 60


def _cap_lines(lines: List[str], hint: str = "narrow the query",
               budget: int = MAX_RESULT_CHARS, used: int = 0,
               max_lines: int = MAX_LIST_LINES) -> List[str]:
    """At most "max_lines" lines and "budget" characters ("used" already
    spent by a header), with "… N more — <hint>" for the rest."""
    out: List[str] = []
    total = used
    for i, line in enumerate(lines):
        if len(out) >= max_lines or total + len(line) + 1 + _CAP_RESERVE > budget:
            out.append(f"… {len(lines) - i} more — {hint}")
            return out
        out.append(line)
        total += len(line) + 1
    return out


def _cut(text: str) -> str:
    if len(text) <= MAX_RESULT_CHARS:
        return text
    tail = "\n… (cut — ask for fewer fields)"
    return text[:MAX_RESULT_CHARS - len(tail)].rstrip() + tail


def _real_rooms(loc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The authored rooms — without the reserved ground and corridors."""
    return [r for r in loc.get("rooms") or [] if isinstance(r, dict)
            and not str(r.get("id") or "").startswith("__")]


def _loc_line(loc: Dict[str, Any], extra: str = "") -> str:
    """One compact list line; rooms and size only when there are any (30
    lines have to fit the result cap)."""
    n_rooms = len(_real_rooms(loc))
    width = _width(loc)
    return (f'{loc.get("id")} "{_short(loc.get("name"), 40)}" {_where(loc)}'
            + (f" · {n_rooms} rooms" if n_rooms else "")
            + (f" · {width}" if width != "no outline" else "") + extra)


def _resolve_location(ident: str) -> Dict[str, Any]:
    from app.models.world import get_location_by_id, list_locations
    loc = get_location_by_id(ident)
    if loc:
        return loc
    named = [l for l in list_locations() if l.get("name") == ident]
    if len(named) == 1:
        return named[0]
    if named:
        raise ToolRefusal(f"{len(named)} locations are named {ident!r} — use the id: "
                          + ", ".join(str(l.get("id")) for l in named))
    raise ToolRefusal(f"no location {ident!r} — use find_locations")


def _bbox(polygon: Any) -> Optional[Tuple[float, float, float, float]]:
    xs, zs = [], []
    for pt in polygon or []:
        try:
            xs.append(float(pt[0]))
            zs.append(float(pt[1]))
        except (TypeError, ValueError, IndexError):
            continue
    if not xs:
        return None
    return min(xs), min(zs), max(xs), max(zs)


def _corners(box: Tuple[float, float, float, float]) -> str:
    return f"({_g(box[0])},{_g(box[1])})-({_g(box[2])},{_g(box[3])})"


def _fmt_box(box: Optional[Tuple[float, float, float, float]]) -> str:
    if box is None:
        return "no area"
    return "bbox " + _corners(box)


def _kind_text(kind: str, entry: Dict[str, Any], catalog: Dict[str, Dict[str, Any]]) -> str:
    """One terrain kind as the overview lists it: id, name and the flags that
    differ from the default (walkable, dry, speed ×1)."""
    from app.core.terrain_types import INSIDE_PLACES_KEY, is_overlay, is_water_kind
    flags: List[str] = []
    if not bool(entry.get("passable", True)):
        flags.append("impassable")
    if is_water_kind(kind, catalog):
        flags.append("water")
    if is_overlay(entry):
        flags.append("overlay")
        if (entry.get("meta") or {}).get(INSIDE_PLACES_KEY):
            flags.append("inside places")
    try:
        speed = float(entry.get("speed_factor", 1.0))
    except (TypeError, ValueError):
        speed = 1.0
    if speed != 1.0:
        flags.append(f"speed ×{_g(speed)}")
    growth = (entry.get("meta") or {}).get("undergrowth")
    if isinstance(growth, (int, float)) and not isinstance(growth, bool) and growth > 0:
        flags.append(f"undergrowth {_g(growth)} "
                     + str((entry.get("meta") or {}).get("undergrowth_style") or "grass"))
    puddles = (entry.get("meta") or {}).get("puddles")
    if isinstance(puddles, (int, float)) and not isinstance(puddles, bool) and puddles > 0:
        flags.append(f"puddles {_g(puddles)}")
    return (f'{kind} "{_label(entry.get("name") or kind, 40)}"'
            + (f" ({', '.join(flags)})" if flags else ""))


_BOX_KEYS = ("min_x", "min_z", "max_x", "max_z")


def _box_text(box: Dict[str, Any]) -> str:
    return (f"x {_g(box['min_x'])}…{_g(box['max_x'])}, "
            f"z {_g(box['min_z'])}…{_g(box['max_z'])}")


def _run_bounds(run_id: str) -> Optional[Dict[str, float]]:
    """The run's build box (world_dev_runs.set_bounds), or None."""
    from app.core.map_layout_apply import valid_box
    box = (wr.get_run(run_id) or {}).get("bounds")
    return box if valid_box(box) else None


def _place_points(loc_like: Dict[str, Any], x: Any, z: Any,
                  yaw: Any) -> List[Tuple[float, float]]:
    """The pin plus the world outline of a place standing at (x, z, yaw) —
    its stored boundary; a place without one is its pin only (it has no area
    on the map, _placement_entry)."""
    from app.core.world_geometry import boundary_world_points
    entry = _placement_entry(loc_like, x, z, yaw)
    if entry["boundary"] is None:
        return [(entry["pos_x"], entry["pos_z"])]
    outline = boundary_world_points({
        "pos_x": entry["pos_x"], "pos_z": entry["pos_z"], "yaw_deg": entry["yaw_deg"],
        "map3d": {"boundary": entry["boundary"]}}) or []
    return ([(entry["pos_x"], entry["pos_z"])]
            + [(float(px), float(pz)) for px, pz in outline])


def _polygon_points(polygon: Any) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    for pt in polygon or []:
        try:
            out.append((float(pt[0]), float(pt[1])))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def _bounds_warnings(points: List[Tuple[float, float]], what: str,
                     run_id: str) -> List[str]:
    """Out-of-box WARNINGS against the run's build box (E3 — never a
    refusal); [] without a box or when every point lies inside. One point
    reads "<what> (x,z) lies outside …", several "<what>: k of n points lie
    outside …" ("1 of n points lies outside …" when exactly one is out)."""
    from app.core.map_layout_apply import point_outside
    box = _run_bounds(run_id)
    if box is None or not points:
        return []
    outside = [p for p in points if point_outside(box, p[0], p[1])]
    if not outside:
        return []
    if len(points) == 1:
        x, z = points[0]
        return [f"{what} ({_g(x + 0.0)},{_g(z + 0.0)}) lies outside the build bounds"]
    verb = "lies" if len(outside) == 1 else "lie"
    return [f"{what}: {len(outside)} of {len(points)} points {verb} outside the build bounds"]


def _motion_suffix(placement: Dict[str, Any]) -> str:
    """" · sways …" of a placement that moves (Paket 6), and where that comes from."""
    from app.core import small_motion
    own, library = placement.get("motion"), small_motion.of_prop(str(placement.get("prop_id") or ""))
    if own:
        return f" · {small_motion.describe(own)} (own)"
    return f" · {small_motion.describe(library)} (library)" if library else ""


def _label(label: Any, limit: int) -> str:
    """A label for a quoted head field: shortened, inner double quotes
    replaced by single ones so the quoting stays readable."""
    return _short(str(label).replace('"', "'"), limit)


def _placement_entry(loc_like: Dict[str, Any], x: Any, z: Any, yaw: Any) -> Dict[str, Any]:
    """The placement-check entry of a place standing at (x, z, yaw): its name
    and its outline in local metres — ``map3d.boundary`` of a location body or
    row, else None: a place without a stored outline has no area on the map
    (world_geometry.effective_boundary), so every check judges it by its pin
    only. create_location stores the seed square itself when no boundary is
    given, so a run-made place always has one."""
    m3 = loc_like.get("map3d") if isinstance(loc_like.get("map3d"), dict) else {}
    return {"name": str(loc_like.get("name") or loc_like.get("id") or ""),
            "pos_x": float(x), "pos_z": float(z), "yaw_deg": float(yaw or 0.0),
            "boundary": m3.get("boundary") or None}


def _placement_world() -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]], str]:
    """(terrain catalog, the world's terrain areas bottom-to-top, default
    kind) — the ground the placement checks read (only the ground: no
    location outlines, no world bounds)."""
    from app.core.terrain_types import effective_catalog
    from app.core.world_dev_apply import default_terrain_kind
    from app.models.terrain import list_areas
    # list_areas is z_order-then-paint order already; the stable sort keeps
    # the paint order inside one z_order, as the map judges it.
    return (effective_catalog(),
            sorted(list_areas(), key=lambda a: a.get("z_order") or 0),
            default_terrain_kind())


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _window_glow_text(lid: str, style_doc: Optional[Dict[str, Any]] = None) -> str:
    """", lit windows 40 % warm …" of a place (style value + own override), or ''."""
    from app.core import window_glow
    from app.models.world import get_location_by_id
    loc = get_location_by_id(lid) or {}
    m3 = loc.get("map3d") if isinstance(loc.get("map3d"), dict) else {}
    if style_doc is None:
        from app.core.hull_styles import load_styles
        sid = str((m3.get("hull_description") or {}).get("style") or "")
        style_doc = load_styles().get(sid) or {}
    block = window_glow.resolve((style_doc or {}).get("window_glow"), m3.get("window_glow"), lid)
    return f"; {window_glow.describe(block)}" if block else ""


def _building_of(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """{spec, state} when a world-prop row is a backdrop building."""
    from app.core import building_props
    return building_props.record(row["prop_id"]) if row else None


def _refuse_building_prop(meta: Dict[str, Any]) -> None:
    from app.core import building_props
    if building_props.of_meta(meta):
        raise ToolRefusal("that is the model of a backdrop building — place_building / place_stack put one up, "
                          "update_building changes it")


def _new_id(prefix: str, exists: Callable[[str], bool]) -> str:
    """An area id chosen BEFORE the write, so the inverse is known at begin."""
    for _ in range(20):
        candidate = f"{prefix}_{secrets.token_hex(4)}"
        if not exists(candidate):
            return candidate
    raise RuntimeError("no free area id")


def _warn_suffix(texts: List[str]) -> str:
    texts = [t for t in texts if t]
    return f"; warnings: {'; '.join(texts)}" if texts else ""


def _height_area(aid: str) -> Optional[Dict[str, Any]]:
    from app.models.heightfield import list_height_areas
    return next((a for a in list_height_areas() if a.get("id") == aid), None)


#: The area kinds delete_area / _delete_area_row take (journal target kinds).
_AREA_KINDS = ("terrain", "height")


def _area_reader(kind: str) -> Callable[[str], Optional[Dict[str, Any]]]:
    from app.models.terrain import get_area
    return get_area if kind == "terrain" else _height_area


def _light_text(light: Any) -> str:
    from app.core import light_spec
    return light_spec.describe(light) if isinstance(light, dict) else "-"
