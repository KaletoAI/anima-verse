"""World Dev tools: terrain areas, height areas and the terrain kinds of the world."""
from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Optional, Tuple

from app.core import world_dev_undo as wu
from app.core.log import get_logger
from app.core.world_dev.args import (
    _ABSENT, _bool, _check_npc_slots, _is_num, _num, _only_keys, _points, _refuse_rewritten, _ring,
    _shown, _str)
from app.core.world_dev.common import (
    _bbox, _bounds_warnings, _fmt_box, _g, _height_area, _kind_text, _label, _new_id, _polygon_points,
    _warn_suffix)
from app.core.world_dev.locations import _ground_warnings, _pin_grounds_before, _union_box
from app.core.world_dev.registry import _Step, _tool, ToolRefusal
from app.core.world_dev.world_props import _blocker_warnings

logger = get_logger("world_dev_tools")


# ── Terrain and height areas ─────────────────────────────────────────────

def _sanitize_layout(key: str, raw: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """One area through sanitize_map_layout with the real world context;
    refused (with the warning texts) when the sanitizer drops it.

    ``bounds=None`` on purpose (E3): in free mode an area is judged only
    against the run's build box (:func:`_bounds_warnings`), never against
    the built extent — that extent grows with every write, so judging
    against it would flag every second area in an empty world."""
    from app.core.map_layout_apply import sanitize_map_layout
    from app.core.world_dev_apply import _map_world_context
    catalog, locations_by_id, _extent, default_kind = _map_world_context()
    normalized, warnings = sanitize_map_layout(
        {key: [raw]}, catalog=catalog, locations_by_id=locations_by_id,
        bounds=None, default_kind=default_kind)
    texts = [str(w.get("message") or w.get("code") or "") for w in warnings]
    if not normalized.get(key):
        raise ToolRefusal("; ".join(t for t in texts if t) or "area dropped")
    return normalized[key][0], texts


def _geometry_raw(args: Dict[str, Any], fallback_polygon: Any = None) -> Dict[str, Any]:
    if args.get("polygon") is not None and args.get("stroke") is not None:
        raise ToolRefusal("give polygon OR stroke, not both")
    if args.get("polygon") is not None:
        return {"polygon": _ring(args["polygon"], "polygon")}
    if args.get("stroke") is not None:
        stroke = args["stroke"]
        if not isinstance(stroke, dict):
            raise ToolRefusal("'stroke' must be an object {points, width_m, style?}")
        _only_keys(stroke, {"points", "width_m", "style", "spacing_m", "amplitude_m",
                            "along"}, "stroke")
        _points(stroke.get("points"), "stroke.points", 2)
        _num(stroke, "width_m", True)
        _str(stroke, "style")
        _num(stroke, "spacing_m")
        _num(stroke, "amplitude_m")
        return {"stroke": copy.deepcopy(stroke)}
    if fallback_polygon is not None:
        return {"polygon": fallback_polygon}
    raise ToolRefusal("give a polygon [[x,z],...] or a stroke {points, width_m}")


#: Flat water keys an area may author (terrain._sanitize_water decides each).
_WATER_KEYS = ("water_level", "water_level_up", "water_level_down", "flow_dir_deg",
               "flow_along", "flow_speed_m_s", "water_depth_m", "shore_ramp_m", "bed_kind")
#: The micro-relief numbers of an area (terrain._sanitize_relief).
_RELIEF_KEYS = ("relief_amplitude_m", "relief_wave_m", "relief_octaves")
#: The shape keys of a height area (models.heightfield._sanitize_shape).
_HEIGHT_SHAPE_KEYS = ("shape", "roughness", "ridge_wave_m")


def _relief_removal(key: str, value: Any) -> bool:
    """Does this sent relief value REMOVE the key? 0 for every number, and 1
    for the octave count too — one octave is the default and is never stored
    (terrain._sanitize_relief)."""
    if not _is_num(value):
        return False
    return float(value) == 0 or (key == "relief_octaves" and float(value) == 1)


#: Extras of a terrain area beside kind / geometry / label / z_order.
_AREA_EXTRA_KEYS = ("scatter", "npc_slots", "water") + _RELIEF_KEYS
_FLOW_DEFAULT_NOTE = ('flows forward (drawing order) — send water {"flow_along": ""} '
                      'for still water')
#: An area's own say whether its barrier also blocks inside places
#: (terrain_types.INSIDE_PLACES_KEY): true / false overrides the kind's
#: default, null on update_terrain_area drops the key (the kind decides).
_INSIDE_ARG = "applies_inside_places"
#: Narrowest stroke of an impassable overlay kind (a barrier line) — the
#: terrain model owns the number.
from app.models.terrain import BARRIER_MIN_WIDTH_M  # noqa: E402


def _check_inside_arg(args: Dict[str, Any], allow_null: bool) -> None:
    if _INSIDE_ARG not in args:
        return
    value = args[_INSIDE_ARG]
    if value is None and allow_null:
        return
    if not isinstance(value, bool):
        raise ToolRefusal(f"'{_INSIDE_ARG}' must be true or false"
                          + (" (null = the kind's default)" if allow_null else ""))


def _along_defaults_dropped(args: Dict[str, Any]) -> Dict[str, Any]:
    """``args`` with ``blocks: false`` taken out of every stroke.along row:
    false is the default and is stored as absence (terrain.sanitize_area), so
    it is no rewrite to refuse. Any other value goes on to the sanitizer."""
    stroke = args.get("stroke")
    rows = stroke.get("along") if isinstance(stroke, dict) else None
    if not isinstance(rows, list) or not any(
            isinstance(r, dict) and r.get("blocks") is False for r in rows):
        return args
    out = dict(args)
    out["stroke"] = dict(stroke)
    out["stroke"]["along"] = [
        {k: v for k, v in r.items() if k != "blocks"}
        if isinstance(r, dict) and r.get("blocks") is False else r for r in rows]
    return out


def _is_barrier_kind(entry: Any) -> bool:
    """An overlay kind nobody can walk on — what walk_blockers lists as a barrier."""
    from app.core.terrain_types import is_overlay
    return is_overlay(entry) and not bool((entry or {}).get("passable", True))


def _area_barrier_inside(area: Dict[str, Any], entry: Any) -> Tuple[bool, bool]:
    """(applies inside places, set on the area itself) of an overlay area."""
    from app.core.terrain_types import INSIDE_PLACES_KEY
    meta = area.get("meta") if isinstance(area.get("meta"), dict) else {}
    if isinstance(meta.get(INSIDE_PLACES_KEY), bool):
        return meta[INSIDE_PLACES_KEY], True
    return bool(((entry or {}).get("meta") or {}).get(INSIDE_PLACES_KEY)), False


def _blocking_rows(area: Dict[str, Any]) -> int:
    meta = area.get("meta") if isinstance(area.get("meta"), dict) else {}
    stroke = meta.get("stroke") if isinstance(meta.get("stroke"), dict) else {}
    return sum(1 for r in stroke.get("along") or []
               if isinstance(r, dict) and r.get("blocks") is True)


def _area_walk_result(area: Dict[str, Any],
                      warn: bool = True) -> Tuple[str, List[str]]:
    """The result-line suffix of a written area that stops walkers —
    " · barrier[ inside places]" and " · <n> blocking rows (<m> stations)" —
    and the obstruction hints of its blockers (_blocker_warnings), the latter
    only with ``warn`` (an update that touched nothing a blocker depends on
    does not repeat them). Read after the write; a failure costs the suffix,
    never the step."""
    try:
        from app.core import walk_blockers
        from app.core.terrain_types import effective_catalog
        entry = effective_catalog().get(str(area.get("kind") or ""))
        aid = str(area.get("id") or "")
        suffix = ""
        barrier = _is_barrier_kind(entry)
        if barrier:
            inside, _own = _area_barrier_inside(area, entry)
            suffix += " · barrier" + (" inside places" if inside else "")
        rows = _blocking_rows(area)
        if rows:
            stations = sum(1 for b in walk_blockers.snapshot().get("boxes") or []
                           if str(b.get("id") or "").startswith(f"{aid}:"))
            suffix += (f" · {rows} blocking row{'' if rows == 1 else 's'} "
                       f"({stations} station{'' if stations == 1 else 's'})")
        if not barrier and not rows:
            return "", []
        if not warn:
            return suffix, []
        return suffix, _blocker_warnings(box_prefixes=[f"{aid}:"],
                                         barrier_ids=[aid] if barrier else [])
    except Exception:  # noqa: BLE001 — a hint, the write is already journalled
        logger.exception("world-dev: walk-blocker summary of an area failed")
        return "", []


def _check_prop_model(entry: Dict[str, Any], what: str, required: bool) -> None:
    """The 'model' of a scatter entry / along row must be the model URL
    find_props prints (/assets/props/<id>/model) of a prop that exists — the
    stored shape is the renderer's, so it is checked, never translated (E10)."""
    from app.core.props import get_prop, prop_id_from_model_url
    model = entry.get("model")
    if model in (None, ""):
        if required:
            raise ToolRefusal(f"'{what}.model' is missing — a row without a model places "
                              f"nothing; give a prop model URL /assets/props/<id>/model")
        return
    pid = prop_id_from_model_url(model) if isinstance(model, str) else ""
    prop = get_prop(pid, read_only=True) if pid else None
    if not pid or model != f"/assets/props/{pid}/model" \
            or prop is None or prop.get("quest_run") or prop.get("building"):
        raise ToolRefusal(f"'{what}.model' must be the model URL /assets/props/<id>/model "
                          f"of an existing prop — {_shown(model)} is none")


def _check_entry_list(value: Any, what: str, required_model: bool,
                      scatter: bool = False) -> None:
    if not isinstance(value, list):
        raise ToolRefusal(f"'{what}' must be a list of objects ([] removes them all)")
    for i, entry in enumerate(value):
        if not isinstance(entry, dict):
            raise ToolRefusal(f"'{what}[{i}]' must be an object")
        _check_prop_model(entry, f"{what}[{i}]", required_model)
        # A spread entry (no place) is density-sampled: without a density
        # above 0 it is stored as 0.0 and scatters nothing. An edge row or a
        # centre instance ignores the density (scene-render scatter.ts).
        if scatter and entry.get("place") not in ("edge", "center"):
            density = entry.get("density_per_100m2")
            if not _is_num(density) or float(density) <= 0:
                raise ToolRefusal(f"'{what}[{i}].density_per_100m2' must be a number above 0 "
                                  f"— an entry without a density scatters nothing "
                                  f'(only place "edge" / "center" goes without one)')
        # An edge row is walked at min_spacing_m: without a spacing above 0
        # the renderer places no station (scene-render scatterAxis.ts
        # ringStations).
        if scatter and entry.get("place") == "edge":
            spacing = entry.get("min_spacing_m")
            if not _is_num(spacing) or float(spacing) <= 0:
                raise ToolRefusal(f"'{what}[{i}].min_spacing_m' must be a number above 0 — "
                                  f'an edge row needs min_spacing_m, the distance between '
                                  f"its props")


def _check_area_extra_args(args: Dict[str, Any]) -> None:
    """Shape checks of the area extras an add/update sends (scatter,
    npc_slots, water, relief, stroke.along) — before any read or backup."""
    from app.core.terrain_types import effective_catalog
    if args.get("scatter") is not None:
        _check_entry_list(args["scatter"], "scatter", False, scatter=True)
    stroke = args.get("stroke")
    if isinstance(stroke, dict) and stroke.get("along") is not None:
        _check_entry_list(stroke["along"], "stroke.along", True)
    slots = args.get("npc_slots")
    if slots is not None:
        if not isinstance(slots, list):
            raise ToolRefusal("'npc_slots' must be a list of slot objects ([] removes them all)")
        for i, slot in enumerate(slots):
            if isinstance(slot, dict) and any(k in slot for k in ("room", "radius_m")):
                raise ToolRefusal(f"'npc_slots[{i}]': an area slot has no room or radius_m "
                                  f"— the painted area itself is the slot's home")
        if slots:
            _check_npc_slots(slots, None)
    water = args.get("water")
    if water is not None:
        if not isinstance(water, dict):
            raise ToolRefusal("'water' must be an object {" + ", ".join(_WATER_KEYS) + "}")
        _only_keys(water, set(_WATER_KEYS), "water")
        bed = water.get("bed_kind")
        if bed not in (None, ""):
            kinds = sorted(effective_catalog())
            if not isinstance(bed, str) or bed not in kinds:
                raise ToolRefusal("'water.bed_kind' must be a terrain kind: "
                                  + ", ".join(kinds) + ' ("" = the kind\'s own bed)')
    for key in _RELIEF_KEYS:
        if args.get(key) is not None:
            _num(args, key)


def _area_meta_extras(args: Dict[str, Any], stored_meta: Dict[str, Any]) -> Dict[str, Any]:
    """The meta to write: the sent extras laid over the stored meta (an add
    passes the meta its geometry produced). scatter / npc_slots replace their
    whole list, [] removes it; water keys are flat meta keys, "" removes one;
    a relief number 0 removes it. Everything not sent stays as stored."""
    meta = copy.deepcopy(stored_meta) if isinstance(stored_meta, dict) else {}
    for key in ("scatter", "npc_slots"):
        if args.get(key) is not None:
            if args[key]:
                meta[key] = copy.deepcopy(args[key])
            else:
                meta.pop(key, None)
    for key, value in (args.get("water") or {}).items():
        if value == "" or value is None:
            meta.pop(key, None)
        else:
            meta[key] = copy.deepcopy(value)
    for key in _RELIEF_KEYS:
        value = args.get(key)
        if value is None:
            continue
        if _relief_removal(key, value):
            meta.pop(key, None)
        else:
            meta[key] = value
    if _INSIDE_ARG in args:
        from app.core.terrain_types import INSIDE_PLACES_KEY
        if args[_INSIDE_ARG] is None:
            meta.pop(INSIDE_PLACES_KEY, None)
        else:
            meta[INSIDE_PLACES_KEY] = args[_INSIDE_ARG]
    return meta


def _set_stroke_along(meta: Dict[str, Any], args: Dict[str, Any],
                      old_stroke: Any = None) -> None:
    """meta.stroke.along after a stroke was (re)drawn: the sent rows replace
    the list ([] removes it); no along sent keeps the stored rows."""
    stroke = meta.get("stroke")
    if not isinstance(stroke, dict):
        return
    sent = args.get("stroke") if isinstance(args.get("stroke"), dict) else {}
    if sent.get("along") is not None:
        along = sent["along"]
    elif isinstance(old_stroke, dict) and old_stroke.get("along"):
        along = old_stroke["along"]
    else:
        along = None
    stroke.pop("along", None)
    if along:
        stroke["along"] = copy.deepcopy(along)


def _is_water_stroke(row: Dict[str, Any]) -> bool:
    from app.core.terrain_types import is_water_kind
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    return is_water_kind(str(row.get("kind") or "")) and isinstance(meta.get("stroke"), dict)


def _flow_default(row: Dict[str, Any], args: Dict[str, Any], was_water_stroke: bool) -> bool:
    """E11: a water area drawn as a stroke flows along its line unless the
    call says otherwise — set when the area BECOMES a water stroke and no
    flow key is sent or stored. True when the default was set."""
    water = args.get("water") or {}
    meta = row.setdefault("meta", {})
    if (was_water_stroke or not _is_water_stroke(row)
            or any(k in water for k in ("flow_along", "flow_dir_deg"))
            or any(k in meta for k in ("flow_along", "flow_dir_deg"))):
        return False
    meta["flow_along"] = "forward"
    return True


def _check_area_row(row: Dict[str, Any], args: Dict[str, Any]) -> None:
    """The full row through terrain.sanitize_area BEFORE anything is
    written: its ValueError (NPC slots without a label, too many entries) is
    the refusal, and every sent extra the sanitizer would rewrite is refused
    (a sent "" water key, 0 relief or [] list is a removal, not a value)."""
    from app.core.terrain_types import (INSIDE_PLACES_KEY, effective_catalog, is_overlay,
                                        is_water_kind, overlay_kinds_of)
    from app.models.terrain import sanitize_area
    kind_entry = effective_catalog().get(str(row.get("kind") or ""))
    row_meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    if INSIDE_PLACES_KEY in row_meta and not is_overlay(kind_entry):
        overlays = sorted(overlay_kinds_of(effective_catalog()))
        raise ToolRefusal(f"'{_INSIDE_ARG}' acts only on an area of an overlay kind ("
                          + (", ".join(overlays) or "none in this world")
                          + f") — {row.get('kind')} is ground"
                          + (f"; send {_INSIDE_ARG} null to drop it"
                             if args.get(_INSIDE_ARG) is None else ""))
    stroke_now = row_meta.get("stroke") if isinstance(row_meta.get("stroke"), dict) else None
    if (stroke_now is not None and _is_barrier_kind(kind_entry)
            and (args.get("stroke") is not None or args.get("kind") is not None)):
        width = stroke_now.get("width_m")
        if _is_num(width) and float(width) < BARRIER_MIN_WIDTH_M - 1e-9:
            raise ToolRefusal(f"a barrier stroke is at least {_g(BARRIER_MIN_WIDTH_M)} m wide "
                              f"— stroke.width_m is {_g(width)}")
    # A water object of removals only ("" values) is let through on any
    # kind: it is how leftover keys of a former water kind are cleared.
    if (any(v not in ("", None) for v in (args.get("water") or {}).values())
            and not is_water_kind(str(row.get("kind") or ""))):
        catalog = effective_catalog()
        raise ToolRefusal("'water' acts only on a water kind: "
                          + (", ".join(k for k in sorted(catalog)
                                       if is_water_kind(k, catalog)) or "none"))
    meta = sanitize_area(copy.deepcopy(row))["meta"]
    for key in ("scatter", "npc_slots"):
        if args.get(key):
            _refuse_rewritten(key, args[key], meta.get(key))
    water = {k: v for k, v in (args.get("water") or {}).items() if v not in ("", None)}
    if water.get("flow_along") and not isinstance((row.get("meta") or {}).get("stroke"), dict):
        # heightfield.is_flowing needs a stroke's line: on a polygon the key
        # would be stored and act on nothing.
        raise ToolRefusal("'water.flow_along' follows a stroke's line — use flow_dir_deg "
                          "on a polygon")
    if water:
        _refuse_rewritten("water", water, {k: meta[k] for k in water if k in meta})
    for key in _RELIEF_KEYS:
        value = args.get(key)
        if value is not None and not _relief_removal(key, value):
            _refuse_rewritten(key, value, meta.get(key, _ABSENT))
    for key in ("relief_wave_m", "relief_octaves"):
        value = args.get(key)
        if (value is not None and not _relief_removal(key, value)
                and "relief_amplitude_m" not in meta):
            raise ToolRefusal(f"'{key}' acts only beside a relief_amplitude_m — "
                              "send both (the area has no amplitude)")
    sent_stroke = args.get("stroke") if isinstance(args.get("stroke"), dict) else {}
    if sent_stroke.get("along"):
        _refuse_rewritten("stroke.along", sent_stroke["along"],
                          (meta.get("stroke") or {}).get("along"))


@_tool("add_terrain_area", True,
       "add_terrain_area{kind, polygon | stroke:{points, width_m, style?, along?}, label?, "
       "z_order?, scatter?, npc_slots?, water?, relief_amplitude_m?, relief_wave_m?, "
       "relief_octaves?, applies_inside_places?}",
       "paint ground of a terrain kind (world metres), with what grows on it, "
       "NPC slots, water and relief; an overlay kind (barrier) only changes who may "
       "walk there; along rows with blocks:true are walls")
def _add_terrain_area(step: _Step, args: Dict[str, Any]) -> str:
    from app.models.terrain import get_area, save_area
    _only_keys(args, {"kind", "polygon", "stroke", "label", "z_order", *_AREA_EXTRA_KEYS,
                      _INSIDE_ARG}, "add_terrain_area")
    _check_inside_arg(args, allow_null=False)
    args = _along_defaults_dropped(args)
    raw: Dict[str, Any] = {"kind": _str(args, "kind", required=True)}
    raw.update(_geometry_raw(args))
    label = _str(args, "label")
    if label:
        raw["label"] = label
    z_order = _num(args, "z_order")
    if z_order is not None:
        raw["z_order"] = z_order
    _check_area_extra_args(args)
    area, warnings = _sanitize_layout("terrain_areas", raw)
    aid = _new_id("ta", lambda i: get_area(i) is not None)
    row = copy.deepcopy(area)
    row["id"] = aid
    row["meta"] = _area_meta_extras(args, row.get("meta") or {})
    _set_stroke_along(row["meta"], args)
    flows = _flow_default(row, args, was_water_stroke=False)
    _check_area_row(row, args)
    if flows:
        warnings = warnings + [_FLOW_DEFAULT_NOTE]
    warnings = warnings + _bounds_warnings(_polygon_points(row.get("polygon")),
                                           f"terrain area {aid}", step.ctx.run_id)
    inverse = {"op": "delete_terrain_area", "id": aid}
    step.prepare()
    box = _union_box(row.get("polygon"))
    grounds = _pin_grounds_before(box)
    step.begin("terrain", aid, inverse)

    def reconcile():
        stored = get_area(aid)
        return None if stored is None else (aid, inverse, stored)

    with step.writing(reconcile):
        save_area(row)
    written = get_area(aid)
    warnings = warnings + _ground_warnings(grounds, box) + _along_occlusion_warnings(aid)
    walk_suffix, walk_warnings = _area_walk_result(written or row)
    warnings = warnings + walk_warnings
    label_txt = f' "{label}"' if label else ""
    line = (f"added terrain area {aid} ({row['kind']}){label_txt} "
            f"{_fmt_box(_bbox((written or row).get('polygon')))}{walk_suffix}"
            f"{_warn_suffix(warnings)}")
    step.complete(written, line)
    return line


def _stroke_along_samples(area: Dict[str, Any]) -> List[Tuple[float, float]]:
    """1-metre samples along the centre line of ``area`` when it has a stroke
    with non-empty ``along`` rows; ``[]`` otherwise.

    For a polyline of total arc length ``L > 0``, samples sit at stations
    ``0, 1, 2, …, floor(L)`` plus ``L`` when ``L - floor(L) > 1e-6`` (so an
    integer-length 10 m segment from (0,0) to (10,0) yields 11 samples at
    0, 1, …, 10 m)."""
    meta = area.get("meta") if isinstance(area.get("meta"), dict) else {}
    stroke = meta.get("stroke") if isinstance(meta.get("stroke"), dict) else {}
    along = stroke.get("along")
    if not isinstance(along, list) or not along:
        return []
    pts = _polygon_points(stroke.get("points"))
    if len(pts) < 2:
        return []
    segs: List[Tuple[float, float, float, float, float]] = []
    total = 0.0
    for (x0, z0), (x1, z1) in zip(pts, pts[1:]):
        seg_len = math.hypot(x1 - x0, z1 - z0)
        if seg_len > 1e-12:
            segs.append((x0, z0, x1, z1, seg_len))
            total += seg_len
    if total <= 1e-12:
        return [pts[0]]
    n_whole = int(math.floor(total))
    stations = [float(i) for i in range(n_whole + 1)]
    if total - n_whole > 1e-6:
        stations.append(total)
    samples: List[Tuple[float, float]] = []
    seg_idx = 0
    seg_start = 0.0
    for s in stations:
        while (seg_idx + 1 < len(segs)
               and seg_start + segs[seg_idx][4] < s - 1e-12):
            seg_start += segs[seg_idx][4]
            seg_idx += 1
        x0, z0, x1, z1, seg_len = segs[seg_idx]
        t = min(1.0, max(0.0, (s - seg_start) / seg_len))
        samples.append((x0 + t * (x1 - x0), z0 + t * (z1 - z0)))
    return samples


def _along_occlusion_warnings(aid: str) -> List[str]:
    """After ``add_terrain_area`` or ``update_terrain_area`` stored ``aid``:
    warn when ``aid``'s own ``stroke.along`` rows lie under later-painted areas
    in ``list_areas()`` order, and when ``aid`` itself covers ``stroke.along``
    rows of earlier-painted areas. Point-in-polygon uses closed-rim containment
    (``world_geometry.polygon_distance <= _RIM_EPS``)."""
    from app.core.world_geometry import (
        _RIM_EPS, polygon_bounds, polygon_distance, polygon_points,
    )
    from app.models.terrain import list_areas
    try:
        areas = list_areas()
        idx = next((i for i, a in enumerate(areas) if a.get("id") == aid), None)
        if idx is None:
            return []
        target = areas[idx]

        def area_ring(a: Dict[str, Any]):
            pts = polygon_points(a.get("polygon"))
            if pts is None:
                return None, None
            return pts, polygon_bounds(pts)

        def contains(pts, bounds, x: float, z: float) -> bool:
            if (x < bounds[0] - 1e-6 or x > bounds[2] + 1e-6
                    or z < bounds[1] - 1e-6 or z > bounds[3] + 1e-6):
                return False
            return polygon_distance(x, z, pts) <= _RIM_EPS

        out: List[str] = []
        own_samples = _stroke_along_samples(target)
        if own_samples:
            covered = [False] * len(own_samples)
            covering_labels: List[str] = []
            for later in areas[idx + 1:]:
                lpts, lbounds = area_ring(later)
                if lpts is None or lbounds is None:
                    continue
                hit_any = False
                for si, (sx, sz) in enumerate(own_samples):
                    if contains(lpts, lbounds, sx, sz):
                        covered[si] = True
                        hit_any = True
                if hit_any:
                    llabel = ((later.get("meta") or {}).get("label")
                              if isinstance(later.get("meta"), dict) else None)
                    lz = int(later.get("z_order") or 0)
                    who = (f'{later.get("id")} "{_label(llabel, 40)}" (z_order {lz})'
                           if llabel else f'{later.get("id")} (z_order {lz})')
                    covering_labels.append(who)
            n_cov = sum(1 for c in covered if c)
            if n_cov > 0:
                pct = max(1, round(n_cov * 100 / len(own_samples)))
                shown = ", ".join(covering_labels[:5])
                if len(covering_labels) > 5:
                    shown += f", … +{len(covering_labels) - 5} more"
                out.append(
                    f"along rows: {pct}% of the line lies under later-painted "
                    f"area(s) {shown} and is not drawn — raise this area's "
                    "z_order or reshape"
                )

        tpts, tbounds = area_ring(target)
        if tpts is not None and tbounds is not None:
            for earlier in areas[:idx]:
                esamples = _stroke_along_samples(earlier)
                if not esamples:
                    continue
                nhit = sum(1 for sx, sz in esamples
                           if contains(tpts, tbounds, sx, sz))
                if nhit > 0:
                    pct = max(1, round(nhit * 100 / len(esamples)))
                    elabel = ((earlier.get("meta") or {}).get("label")
                              if isinstance(earlier.get("meta"), dict) else None)
                    ewho = (f'{earlier.get("id")} "{_label(elabel, 40)}"'
                            if elabel else f'{earlier.get("id")}')
                    out.append(
                        f"covers {pct}% of the along rows of {ewho} — "
                        "those parts are not drawn"
                    )
        return out
    except Exception:  # noqa: BLE001 — a hint, the write is already journalled
        logger.exception("world-dev: along-row occlusion check failed")
        return []


@_tool("update_terrain_area", True,
       "update_terrain_area{id, kind?, polygon? | stroke?, label?, z_order?, scatter?, "
       "npc_slots?, water?, relief_amplitude_m?, relief_wave_m?, relief_octaves?, "
       "applies_inside_places?}",
       "reshape/relabel an area or change what grows on it; everything not sent is kept "
       "(applies_inside_places null = the kind's default)")
def _update_terrain_area(step: _Step, args: Dict[str, Any]) -> str:
    from app.models.terrain import get_area, save_area
    _only_keys(args, {"id", "kind", "polygon", "stroke", "label", "z_order",
                      *_AREA_EXTRA_KEYS, _INSIDE_ARG}, "update_terrain_area")
    _check_inside_arg(args, allow_null=True)
    args = _along_defaults_dropped(args)
    aid = _str(args, "id", required=True)
    kind = _str(args, "kind")
    label = _str(args, "label")
    z_order = _num(args, "z_order")
    new_geom = args.get("polygon") is not None or args.get("stroke") is not None
    # An empty water object changes nothing (unlike [] for a list, which
    # removes it), so it does not count as sent.
    extras = any((bool(args.get(k)) if k == "water" else args.get(k) is not None)
                 for k in _AREA_EXTRA_KEYS)
    if (not new_geom and kind is None and label is None and z_order is None and not extras
            and _INSIDE_ARG not in args):
        raise ToolRefusal("nothing to change — give kind, polygon/stroke, label, z_order, "
                          "scatter, npc_slots, water, relief or applies_inside_places")
    if new_geom:
        _geometry_raw(args)  # shape errors refused before the backup
    _check_area_extra_args(args)
    # The backup first, then ONE read that is both the merge base and
    # "before": a second read after a long backup copy would let a foreign
    # edit in between be overwritten by a row built from the older read.
    # The row is also built and checked on the cheap pre-read, so a refusal
    # (a rewritten extra, slots without a label) comes before the backup.
    pre = get_area(aid)
    if pre is None:
        raise ToolRefusal(f"no terrain area {aid!r} — use map_region")
    pre_row, _ = _terrain_update_row(pre, args, kind, label, z_order, new_geom)
    # Only a call that sends a new outline is judged against the build box.
    out_of_box = (_bounds_warnings(_polygon_points(pre_row.get("polygon")),
                                   f"terrain area {aid}", step.ctx.run_id)
                  if new_geom else [])
    step.prepare()
    stored = get_area(aid)
    if stored is None:
        raise ToolRefusal(f"no terrain area {aid!r} — use map_region")
    before = copy.deepcopy(stored)
    row, warnings = _terrain_update_row(stored, args, kind, label, z_order, new_geom)
    warnings = warnings + out_of_box
    inverse = {"op": "restore_terrain_area", "row": before}
    box = _union_box(before.get("polygon"), row.get("polygon"))
    grounds = _pin_grounds_before(box)
    step.begin("terrain", aid, inverse)

    def reconcile():
        now = get_area(aid)
        return None if now == before else (aid, inverse, now)

    with step.writing(reconcile):
        save_area(row, must_exist=True)
    written = get_area(aid) or {}
    warnings = warnings + _ground_warnings(grounds, box) + _along_occlusion_warnings(aid)
    # Obstruction hints only when the call touched what a blocker depends on:
    # its kind, its shape, its along rows (in the stroke) or the inside rule.
    walk_suffix, walk_warnings = _area_walk_result(
        written or row, warn=any(k in args for k in ("kind", "polygon", "stroke",
                                                      _INSIDE_ARG)))
    warnings = warnings + walk_warnings
    changed = [k for k in ("kind", "polygon", "z_order", "meta")
               if written.get(k) != before.get(k)]
    line = (f"updated terrain area {aid} ({written.get('kind') or row.get('kind')}): "
            + (", ".join(changed) or "no change") + walk_suffix + _warn_suffix(warnings))
    step.complete(written, line)
    return line


def _terrain_update_row(stored: Dict[str, Any], args: Dict[str, Any], kind: Optional[str],
                        label: Optional[str], z_order: Optional[float],
                        new_geom: bool) -> Tuple[Dict[str, Any], List[str]]:
    """The row update_terrain_area writes: merged onto the stored row, never
    rebuilt, and checked whole (_check_area_row) — refuses before a write."""
    warnings: List[str] = []
    norm: Dict[str, Any] = {}
    if new_geom or kind is not None:
        # Only the NEW geometry/kind is normalised; the stored outline only
        # rides along when the kind alone changes (the sanitizer needs one).
        raw: Dict[str, Any] = {"kind": kind if kind is not None else stored.get("kind")}
        raw.update(_geometry_raw(args, fallback_polygon=stored.get("polygon")))
        norm, warnings = _sanitize_layout("terrain_areas", raw)
        if not new_geom:
            warnings = []
    # The stored row is merged, never rebuilt: id and every meta key not
    # sent (scatter, water, relief, slots, ...) stay as they are.
    row = copy.deepcopy(stored)
    was_water_stroke = _is_water_stroke(stored)
    stroke_dropped = False
    meta = row.setdefault("meta", {})
    if kind is not None:
        row["kind"] = norm["kind"]
    if new_geom:
        row["polygon"] = norm["polygon"]
        if (norm.get("meta") or {}).get("stroke"):
            # The rows of props along the line (meta.stroke.along) are kept
            # by a reshaped stroke unless the call sends its own along.
            old_stroke = meta.get("stroke")
            meta["stroke"] = copy.deepcopy(norm["meta"]["stroke"])
            _set_stroke_along(meta, args, old_stroke)
        else:
            old_stroke = meta.pop("stroke", None)
            if old_stroke is not None:
                stroke_dropped = True
                rows = (old_stroke.get("along") if isinstance(old_stroke, dict) else None)
                if isinstance(rows, list) and rows:
                    # The rows of props along the line have no line to
                    # follow on a polygon: they go with the stroke.
                    from app.core.props import prop_id_from_model_url
                    ids = [prop_id_from_model_url(r.get("model")) or "?"
                           if isinstance(r, dict) else "?" for r in rows]
                    warnings = warnings + [
                        f"{len(rows)} along row{'' if len(rows) == 1 else 's'} "
                        f"({', '.join(ids)}) dropped with the stroke"]
                if ("flow_along" not in (args.get("water") or {})
                        and meta.pop("flow_along", None) is not None):
                    # flow_along follows the stroke's line; a polygon has
                    # none, so the key would act on nothing.
                    warnings = warnings + ["flow_along dropped with the stroke"]
    if label is not None:
        if label:
            meta["label"] = label
        else:
            meta.pop("label", None)
    if z_order is not None:
        row["z_order"] = int(z_order)
    row["meta"] = _area_meta_extras(args, meta)
    if stroke_dropped:
        # Decided on the MERGED meta, whoever cleared the flow (the stroke
        # drop above or a sent water {flow_along: ""}): without any flow the
        # polygon settles as a still lake on water_level, and the end levels
        # of the flowing stroke would be dead keys that read like a tilted
        # surface. End levels the call sends itself stay.
        merged = row["meta"]
        sent_water = args.get("water") or {}
        if (merged.get("flow_along") in (None, "")
                and merged.get("flow_dir_deg") in (None, "")):
            ends = [k for k in ("water_level_up", "water_level_down")
                    if k not in sent_water and merged.pop(k, None) is not None]
            if ends:
                warnings = warnings + [", ".join(ends) + " dropped with the stroke "
                                       "(still water)"]
    if _flow_default(row, args, was_water_stroke):
        warnings = warnings + [_FLOW_DEFAULT_NOTE]
    _check_area_row(row, args)
    return row, warnings


def _height_m(args: Dict[str, Any], required: bool) -> Optional[float]:
    """height_m as sent — refused beyond ±MAX_HEIGHT_M (300 m since stage 2)
    instead of being clamped silently by the store."""
    from app.models.heightfield import MAX_HEIGHT_M
    value = _num(args, "height_m", required)
    if value is not None and abs(value) > MAX_HEIGHT_M:
        raise ToolRefusal(f"'height_m' must lie within ±{_g(MAX_HEIGHT_M)} m")
    return value


def _height_shape_meta(args: Dict[str, Any], meta: Dict[str, Any]) -> Dict[str, Any]:
    """The meta of a height area with the sent SHAPE keys applied (terrain
    look stage 2) and checked against models.heightfield._sanitize_shape:
    shape "plateau" removes the shape and both mountain numbers, roughness /
    ridge_wave_m need a mountain (sent or stored), and a value the sanitizer
    would clamp is refused like every other rewritten value."""
    from app.models.heightfield import HEIGHT_SHAPES, sanitize_height_area
    out = copy.deepcopy(meta) if isinstance(meta, dict) else {}
    shape = args.get("shape")
    if shape is not None:
        if shape not in HEIGHT_SHAPES:
            raise ToolRefusal("'shape' must be one of " + ", ".join(HEIGHT_SHAPES))
        if shape == "plateau":
            for key in _HEIGHT_SHAPE_KEYS:
                out.pop(key, None)
        else:
            out["shape"] = shape
            if shape != "mountain":
                out.pop("roughness", None)
                out.pop("ridge_wave_m", None)
    for key in ("roughness", "ridge_wave_m"):
        if args.get(key) is None:
            continue
        _num(args, key)
        if out.get("shape") != "mountain":
            raise ToolRefusal(f"'{key}' acts only on shape \"mountain\" — send "
                              f"shape: \"mountain\" with it")
        out[key] = args[key]
    stored = sanitize_height_area({"polygon": [[0, 0], [1, 0], [1, 1]],
                                   "meta": out})["meta"]
    for key in ("roughness", "ridge_wave_m"):
        if args.get(key) is not None:
            _refuse_rewritten(key, args[key], stored.get(key, _ABSENT))
    return out


def _shape_text(meta: Any) -> str:
    """" shape mountain roughness 0.6 ridge_wave_m 160" — empty for a plateau."""
    meta = meta if isinstance(meta, dict) else {}
    shape = meta.get("shape")
    if shape not in ("hill", "mountain"):
        return ""
    out = f" shape {shape}"
    for key in ("roughness", "ridge_wave_m"):
        if shape == "mountain" and key in meta:
            out += f" {key} {_g(meta[key])}"
    return out


@_tool("add_height_area", True,
       "add_height_area{polygon, height_m, falloff_m?, label?, shape?, roughness?, "
       "ridge_wave_m?}",
       "raise (or lower) the ground inside a polygon (world metres): a plateau, "
       "a hill or a mountain")
def _add_height_area(step: _Step, args: Dict[str, Any]) -> str:
    from app.models.heightfield import save_height_area
    _only_keys(args, {"polygon", "height_m", "falloff_m", "label", *_HEIGHT_SHAPE_KEYS},
               "add_height_area")
    raw: Dict[str, Any] = {"polygon": _ring(args.get("polygon"), "polygon"),
                           "height_m": _height_m(args, True)}
    falloff = _num(args, "falloff_m")
    if falloff is not None:
        raw["falloff_m"] = falloff
    label = _str(args, "label")
    if label:
        raw["label"] = label
    area, warnings = _sanitize_layout("height_areas", raw)
    aid = _new_id("ha", lambda i: _height_area(i) is not None)
    row = copy.deepcopy(area)
    row["id"] = aid
    row["meta"] = _height_shape_meta(args, row.get("meta") or {})
    warnings = warnings + _bounds_warnings(_polygon_points(row.get("polygon")),
                                           f"height area {aid}", step.ctx.run_id)
    inverse = {"op": "delete_height_area", "id": aid}
    step.prepare()
    step.begin("height", aid, inverse)

    def reconcile():
        stored = _height_area(aid)
        return None if stored is None else (aid, inverse, stored)

    with step.writing(reconcile):
        save_height_area(row)
    written = _height_area(aid)
    line = (f"added height area {aid} {_g((written or row).get('height_m'))} m"
            f"{_shape_text((written or row).get('meta'))} "
            f"{_fmt_box(_bbox(row.get('polygon')))}{_warn_suffix(warnings)}")
    step.complete(written, line)
    return line


@_tool("update_height_area", True,
       "update_height_area{id, polygon?, height_m?, falloff_m?, label?, shape?, roughness?, "
       "ridge_wave_m?}",
       "reshape or change the height or shape of a height area")
def _update_height_area(step: _Step, args: Dict[str, Any]) -> str:
    from app.models.heightfield import save_height_area
    _only_keys(args, {"id", "polygon", "height_m", "falloff_m", "label", *_HEIGHT_SHAPE_KEYS},
               "update_height_area")
    aid = _str(args, "id", required=True)
    height = _height_m(args, False)
    falloff = _num(args, "falloff_m")
    label = _str(args, "label")
    polygon = (_ring(args["polygon"], "polygon")
               if args.get("polygon") is not None else None)
    shaping = any(args.get(k) is not None for k in _HEIGHT_SHAPE_KEYS)
    if (polygon is None and height is None and falloff is None and label is None
            and not shaping):
        raise ToolRefusal("nothing to change — give polygon, height_m, falloff_m, label, "
                          "shape, roughness or ridge_wave_m")
    # Backup first, then one read = merge base and "before" (see
    # update_terrain_area).
    pre = _height_area(aid)
    if pre is None:  # cheap pre-check before the backup
        raise ToolRefusal(f"no height area {aid!r} — use map_region")
    # Only a call that sends a new outline is judged against the build box,
    # on the outline the CALLER sent — it does not depend on the stored row,
    # so no second read and no extra sanitizer pass feed the warning.
    out_of_box = (_bounds_warnings(_polygon_points(polygon), f"height area {aid}",
                                   step.ctx.run_id)
                  if polygon is not None else [])
    step.prepare()
    stored = _height_area(aid)
    if stored is None:
        raise ToolRefusal(f"no height area {aid!r} — use map_region")
    before = copy.deepcopy(stored)
    raw = {"polygon": polygon if polygon is not None else stored.get("polygon"),
           "height_m": height if height is not None else stored.get("height_m"),
           "falloff_m": falloff if falloff is not None else stored.get("falloff_m")}
    norm, warnings = _sanitize_layout("height_areas", raw)
    warnings = (warnings + out_of_box) if polygon is not None else []
    row = copy.deepcopy(stored)
    if polygon is not None:
        row["polygon"] = norm["polygon"]
    if height is not None:
        row["height_m"] = norm["height_m"]
    if falloff is not None:
        row["falloff_m"] = norm["falloff_m"]
    if label is not None:
        meta = row.setdefault("meta", {})
        if label:
            meta["label"] = label
        else:
            meta.pop("label", None)
    if shaping:
        row["meta"] = _height_shape_meta(args, row.get("meta") or {})
    inverse = {"op": "restore_height_area", "row": before}
    step.begin("height", aid, inverse)

    def reconcile():
        now = _height_area(aid)
        return None if now == before else (aid, inverse, now)

    with step.writing(reconcile):
        save_height_area(row, must_exist=True)
    written = _height_area(aid) or {}
    changed = [k for k in ("polygon", "height_m", "falloff_m", "meta")
               if written.get(k) != before.get(k)]
    line = (f"updated height area {aid}: " + (", ".join(changed) or "no change")
            + _warn_suffix(warnings))
    step.complete(written, line)
    return line


# ── Custom terrain kinds (E12) ───────────────────────────────────────────

_TERRAIN_TYPE_KEYS = ("kind", "name", "color", "passable", "speed_factor", "water", "surface",
                      "undergrowth", "undergrowth_style", "puddles", "overlay",
                      "applies_inside_places")


def _puddles_arg(args: Dict[str, Any]) -> Optional[float]:
    """The puddle share of add/update_terrain_type (Paket 4): a number 0…1,
    refused outside, never clamped; 0 is "no puddles" (stored as no key)."""
    from app.core import terrain_types as tt
    value = _num(args, "puddles")
    if value is None:
        return None
    if not tt.PUDDLES_MIN <= value <= tt.PUDDLES_MAX:
        raise ToolRefusal(f"'puddles' {_g(value)} is outside {_g(tt.PUDDLES_MIN)}…"
                          f"{_g(tt.PUDDLES_MAX)} (share of the ground that holds puddles "
                          "when the world is wet)")
    if round(value, 2) != value:
        raise ToolRefusal(f"'puddles' {_g(value)} has more than two decimals — "
                          "the catalog stores two")
    return value


_TERRAIN_TYPE_WATER_KEYS = ("water_depth_m", "shore_ramp_m")


def _kind_users_text(users: List[Tuple[str, str, str]], cap: int = 6) -> str:
    texts = [text for _k, _i, text in users]
    more = len(texts) - cap
    return "; ".join(texts[:cap]) + (f"; … {more} more" if more > 0 else "")


@_tool("add_terrain_type", True,
       "add_terrain_type{kind, name, color, passable?, speed_factor?, "
       "water?:{water_depth_m?, shore_ramp_m?}, surface?, undergrowth?, undergrowth_style?, "
       "puddles?, overlay?, applies_inside_places?}",
       "create a NEW terrain kind for this world (an existing kind is never changed); "
       "an overlay kind changes only who may walk there — the ground, its texture and "
       "its scatter stay; applies_inside_places (overlay only) lets an impassable one "
       "block inside places too")
def _add_terrain_type(step: _Step, args: Dict[str, Any]) -> str:
    """Create one world terrain kind. The FORMAT of the kind id and every
    range are the catalog sanitizer's (terrain_types.sanitize_type): its
    ValueError is the refusal, and a value it would rewrite (clamp, round,
    trim) is refused through _refuse_rewritten. A kind the effective catalog
    already holds (shared seed or world row) is refused — editing a kind
    changes every area of it world-wide, which is the editor's job (E12)."""
    from app.core import terrain_types as tt
    _only_keys(args, set(_TERRAIN_TYPE_KEYS), "add_terrain_type")
    for key in ("kind", "name", "color"):
        _str(args, key, required=True)
    _str(args, "surface")
    _bool(args, "passable")
    _num(args, "speed_factor")
    overlay = _bool(args, "overlay")
    inside = _bool(args, "applies_inside_places")
    raw: Dict[str, Any] = {k: args[k] for k in ("kind", "name", "color", "passable",
                                                "speed_factor", "surface")
                           if args.get(k) is not None}
    # What grows on the kind by itself (§ A9, terrain look stage 4a): the
    # density dial and the closed style word. Both go into meta and through the
    # catalog sanitizer like everything else; a value it would rewrite (a
    # density clamped or rounded, a share of 0) is refused. The style word is
    # one of the set — anything else is refused by name, and "grass" (the
    # default, stored as no key) is accepted as the same thing as leaving it out.
    sent_growth: Dict[str, Any] = {}
    if _num(args, "undergrowth") is not None:
        sent_growth["undergrowth"] = args["undergrowth"]
    style = _str(args, "undergrowth_style")
    if style is not None:
        word = style.strip().lower()
        if word not in tt.UNDERGROWTH_STYLES:
            raise ToolRefusal("'undergrowth_style' must be one of "
                              + ", ".join(tt.UNDERGROWTH_STYLES))
        if word != tt.UNDERGROWTH_STYLE_DEFAULT:
            sent_growth["undergrowth_style"] = style
    puddles = _puddles_arg(args)
    if puddles and overlay:
        raise ToolRefusal("'puddles' needs a ground of its own — an overlay kind has none")
    if puddles:
        sent_growth[tt.PUDDLES_KEY] = puddles
    water = args.get("water")
    sent_water: Dict[str, Any] = {}
    if water is not None:
        if not isinstance(water, dict):
            raise ToolRefusal("'water' must be an object {"
                              + ", ".join(_TERRAIN_TYPE_WATER_KEYS) + "} ({} = water "
                              "with the default depth and shore)")
        _only_keys(water, set(_TERRAIN_TYPE_WATER_KEYS), "water")
        for key in _TERRAIN_TYPE_WATER_KEYS:
            if _num(water, key) is not None:
                sent_water[key] = water[key]
        raw["meta"] = {tt.WATER_META_KEY: True, **sent_water}
    if sent_growth:
        raw["meta"] = {**(raw.get("meta") or {}), **sent_growth}
    if overlay or inside is not None:
        # The sanitizer refuses an overlay with water or a surface and
        # applies_inside_places without an overlay; false of either is the
        # default and stored as absence.
        meta = raw.setdefault("meta", {})
        if overlay:
            meta[tt.OVERLAY_KEY] = True
        if inside is not None:
            meta[tt.INSIDE_PLACES_KEY] = inside
    try:
        entry = tt.sanitize_type(copy.deepcopy(raw))
    except ValueError as exc:
        raise ToolRefusal(str(exc)) from None
    sent = {k: v for k, v in raw.items() if k != "meta"}
    stored: Dict[str, Any] = dict(entry)
    if sent_water:
        sent["water"] = sent_water
        stored["water"] = entry.get("meta") or {}
    for key, value in sent_growth.items():
        sent[key] = value
        stored[key] = (entry.get("meta") or {}).get(key)
    _refuse_rewritten("add_terrain_type", sent, stored)
    kind = entry["kind"]
    surface = entry.get("surface")
    if surface:
        from app.core.surface_textures import library_kinds
        library = sorted(library_kinds())
        if library and surface not in library:
            raise ToolRefusal(f"'surface' must be a kind of the surface library — "
                              f"list_catalog{{name: surface_kinds}} lists them")
    source = tt.sources().get(kind)
    if source:
        raise ToolRefusal(f"terrain kind {kind!r} already exists ({source}) — an existing "
                          "kind is changed in the terrain editor, never here; pick a new id")
    inverse = {"op": "delete_terrain_type", "kind": kind}
    step.prepare()
    step.begin("terrain_type", kind, inverse)

    def reconcile():
        now = wu.terrain_type_row(kind)
        return None if now is None else (kind, inverse, now)

    with step.writing(reconcile):
        tt.save_world_type(entry)
    written = wu.terrain_type_row(kind)
    line = "added terrain kind " + _kind_text(kind, written or entry, tt.effective_catalog())
    step.complete(written, line)
    return line


@_tool("update_terrain_type", True,
       "update_terrain_type{kind, undergrowth?|null, undergrowth_style?|null, puddles?|null}",
       "change what grows by itself on an EXISTING terrain kind (shipped or this world's), "
       "or how much of it holds puddles when the world is wet (puddles 0…1) — "
       "every area of the kind changes with it; null removes the value; everything else "
       "about an existing kind stays the terrain editor's")
def _update_terrain_type(step: _Step, args: Dict[str, Any]) -> str:
    """Change the undergrowth of one existing kind — the only part of an
    existing kind World Dev may touch: it is pure look (no walking, no water,
    no ground height), so a world-wide change is what the author wants when
    they say "the meadows should flower". A shipped kind gets a world override
    row (the whole entry, only the undergrowth changed); its undo drops that
    row again, a world row is put back as it was (restore_terrain_type).
    Ranges and the style word are the catalog sanitizer's, a value it would
    rewrite is refused like in add_terrain_type."""
    from app.core import terrain_types as tt
    _only_keys(args, {"kind", "undergrowth", "undergrowth_style", "puddles"},
               "update_terrain_type")
    kind = (_str(args, "kind", required=True) or "").strip()
    catalog = tt.effective_catalog()
    entry = catalog.get(kind)
    if entry is None:
        raise ToolRefusal(f"unknown terrain kind {_shown(kind)} — world_overview lists the "
                          "kinds; a new kind is add_terrain_type")
    if not any(k in args for k in ("undergrowth", "undergrowth_style", "puddles")):
        raise ToolRefusal("nothing to change — give undergrowth, undergrowth_style "
                          "and/or puddles")
    if tt.is_overlay(entry):
        raise ToolRefusal(f"terrain kind {kind!r} is an overlay — it changes only who may walk "
                          "there and has no ground of its own to grow on")
    meta = copy.deepcopy(entry.get("meta") or {})
    sent: Dict[str, Any] = {}
    if "undergrowth" in args:
        if args["undergrowth"] is None:
            meta.pop("undergrowth", None)
        else:
            _num(args, "undergrowth")
            meta["undergrowth"] = args["undergrowth"]
            sent["undergrowth"] = args["undergrowth"]
    if "undergrowth_style" in args:
        style = _str(args, "undergrowth_style")
        word = (style or "").strip().lower()
        if style is not None and word not in tt.UNDERGROWTH_STYLES:
            raise ToolRefusal("'undergrowth_style' must be one of "
                              + ", ".join(tt.UNDERGROWTH_STYLES) + " (or null)")
        if style is None or word == tt.UNDERGROWTH_STYLE_DEFAULT:
            meta.pop(tt.UNDERGROWTH_STYLE_KEY, None)
        else:
            meta[tt.UNDERGROWTH_STYLE_KEY] = style
            sent["undergrowth_style"] = style
    if "puddles" in args:
        puddles = _puddles_arg(args)
        if not puddles:
            meta.pop(tt.PUDDLES_KEY, None)
        else:
            meta[tt.PUDDLES_KEY] = puddles
            sent["puddles"] = puddles
    try:
        want = tt.sanitize_type({**copy.deepcopy(entry), "meta": meta})
    except ValueError as exc:
        raise ToolRefusal(str(exc)) from None
    _refuse_rewritten("update_terrain_type", sent,
                      {k: (want.get("meta") or {}).get(k) for k in sent})
    if wu._norm(want.get("meta")) == wu._norm(entry.get("meta")):
        return "nothing to change"
    step.prepare()
    before = wu.terrain_type_row(kind)
    inverse = {"op": "restore_terrain_type", "kind": kind,
               "before": wu.ABSENT if before is None else before}
    step.begin("terrain_type", kind, inverse)

    def reconcile():
        now = wu.terrain_type_row(kind)
        return None if wu._norm(now) == wu._norm(before) else (kind, inverse, now)

    with step.writing(reconcile):
        tt.save_world_type(want)
    written = wu.terrain_type_row(kind)
    line = "updated terrain kind " + _kind_text(kind, written or want, tt.effective_catalog())
    step.complete(written, line)
    return line
