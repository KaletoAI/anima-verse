"""World Dev tools: the floor plan of a place and what the composed scene finds wrong with it."""
from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Optional, Tuple

from app.core import world_dev_completeness as completeness
from app.core import world_dev_undo as wu
from app.core.log import get_logger
from app.core.world_dev.args import _ABSENT, _check_name_length, _is_num, _only_keys, _refuse_rewritten, _str
from app.core.world_dev.common import _cut, _g, _plural, _warn_suffix
from app.core.world_dev.registry import _Step, _tool, ToolRefusal

logger = get_logger("world_dev_tools")


# ── Floor plans ──────────────────────────────────────────────────────────

#: The layout_apply.sanitize_layout codes that stay WARNINGS (E2): authoring
#: states of a plan in progress that drop nothing. Every other code refuses —
#: also a code added to the sanitizer later (never silently a warning).
_LAYOUT_KEPT_CODES = frozenset({"unknown_opening_target", "room_outside_boundary",
                                "no_boundary"})
#: The keys of a set_room_layout `layout` (the json:layout object; `hull`
#: is refused, E4).
_LAYOUT_KEYS = ("rooms", "entry_room", "boundary_openings", "stairs",
                "storey_height_m", "summary")

#: Room keys of a layout entry that are no part of the room's stored
#: layout (identity, text, the open/closed flag trio, the furnishing type);
#: every OTHER sent key is compared with what the sanitizer keeps.
_LAYOUT_ROOM_META = ("id", "name", "description", "open", "room_type")
#: Room-layout keys other editors own (furnishing, figure snap spots, lights, the
#: room model's anchor): a plan refuses them, and a named existing room
#: keeps its stored ones (_carry_room_content) — moving a door never takes
#: the furniture away.
_LAYOUT_ROOM_CONTENT = ("props", "markers", "lights", "model_at", "model_offset_y")
#: Which tools write such a key, for the refusal.
_LAYOUT_CONTENT_TOOLS = {"lights": "place_light / update_light / delete_light"}
#: The plan writers round metres to the centimetre and an opening's "at" to
#: 1e-4; a sent number within this of the stored one is that rounding, any
#: larger difference is a clamp and refuses.
_LAYOUT_TOL = 0.006
#: The opening types a room wall takes (map3d_sanitize._sanitize_opening).
_OPENING_TYPES = ("door", "window", "passage")


def _layout_level(layout: Any) -> Optional[int]:
    if not isinstance(layout, dict) or not layout:
        return None
    try:
        return int(layout.get("level") or 0)
    except (TypeError, ValueError):
        return 0


def _layout_rewrites(layout: Dict[str, Any], normalized: Dict[str, Any],
                     loc: Dict[str, Any]) -> None:
    """Refuse every sent value the sanitizer would clamp, drop or rewrite —
    room geometry and openings, plot openings, stair flights — and resolve
    a plot opening's "room" (an id, or the name of a room of the place or
    of this plan; anything else refuses). Runs after the drop check, so the
    sent rooms and the normalized entries correspond one to one."""
    for i, (raw, entry) in enumerate(zip(layout.get("rooms") or [],
                                         normalized.get("rooms") or [])):
        where = f"rooms[{i}]"
        if str(raw.get("id") or "").strip() and str(raw.get("name") or "").strip():
            raise ToolRefusal(f"'{where}' gives both 'id' and 'name' — an existing "
                              f"room by its id, a new one by its name")
        if entry.get("is_new"):
            _check_name_length(str(raw.get("name") or "").strip(), f"'{where}.name'")
        if not entry.get("is_new") and "description" in raw:
            raise ToolRefusal(f"'{where}.description' is not written by a floor plan "
                              f"for an existing room — use update_location for its text")
        for j, op in enumerate(raw.get("openings") or []):
            if isinstance(op, dict) and "type" in op and op["type"] not in _OPENING_TYPES:
                raise ToolRefusal(f"'{where}.openings[{j}].type' must be one of: "
                                  + ", ".join(_OPENING_TYPES))
        if "outline" in raw and "outline" not in entry["layout"]:
            raise ToolRefusal(f"'{where}.outline' is unusable — 3…32 [x, y] points in "
                              f"metres from the room's minimum corner, enclosing an "
                              f"area; fix it or leave it out")
        geometry = {k: v for k, v in raw.items() if k not in _LAYOUT_ROOM_META}
        _refuse_rewritten(where, geometry, entry["layout"], _LAYOUT_TOL)
    if isinstance(layout.get("boundary_openings"), list):
        stored = normalized.get("boundary_openings") or []
        submitted = [
            {k: v for k, v in op.items() if k != "room"}
            if isinstance(op, dict) else op
            for op in layout["boundary_openings"]
        ]
        _refuse_rewritten("boundary_openings", submitted, stored, _LAYOUT_TOL)
    if isinstance(layout.get("stairs"), list):
        _refuse_rewritten("stairs", layout["stairs"], normalized.get("stairs") or [],
                          _LAYOUT_TOL)


def _layout_reach_warnings(normalized: Dict[str, Any],
                           loc: Dict[str, Any]) -> List[str]:
    """Warnings on the plan as it will be stored (sent rooms plus the stored
    layouts of the rooms it omits): a sent room sharing floor with an
    omitted one, a flight from or onto a storey without rooms, a storey other
    than 0 that no flight reaches. Nothing is dropped for any of them."""
    from app.core.layout_apply import rooms_overlap
    from app.models.world import GROUND_ROOM_ID, is_floor_room
    entries = normalized.get("rooms") or []
    named = {e["room_id"] for e in entries}
    omitted = [r for r in loc.get("rooms") or []
               if isinstance(r, dict) and str(r.get("id") or "") not in named
               and r.get("id") != GROUND_ROOM_ID and not is_floor_room(str(r.get("id")))
               and _layout_level(r.get("layout")) is not None]
    overlaps: List[str] = []
    for e in entries:
        lvl = _layout_level(e["layout"])
        for r in omitted:
            if _layout_level(r["layout"]) == lvl and rooms_overlap(e["layout"], r["layout"]):
                overlaps.append(
                    f"'{e['name']}' shares floor on level {lvl} with "
                    f"'{r.get('name') or r.get('id')}', which this plan does not name")
    if overlaps:
        raise ToolRefusal("rooms on the same level may not overlap, nothing was written: "
                          + "; ".join(overlaps))
    out: List[str] = []
    from app.core.furniture_kits import load_room_types
    from app.core.room_furnish import _poly_area
    room_types = load_room_types()
    existing_types = {
        str(r.get("id") or ""): r.get("room_type")
        for r in (loc.get("rooms") or []) if isinstance(r, dict)
    }
    for e in entries:
        rtype = e.get("room_type") or existing_types.get(e["room_id"])
        spec = room_types.get(rtype) if isinstance(rtype, str) else None
        max_m2 = spec.get("max_m2") if isinstance(spec, dict) else None
        if not max_m2:
            continue
        lay = e["layout"]
        pts = lay.get("outline")
        if isinstance(pts, list) and len(pts) >= 3:
            area = _poly_area([[float(p[0]), float(p[1])] for p in pts])
        else:
            area = float(lay.get("w") or 0.0) * float(lay.get("d") or 0.0)
        if area > max_m2:
            out.append(
                f"'{e['name']}' is {_g(round(area, 1))} m² — a {rtype} is rarely "
                f"over {_g(max_m2)} m²; smaller rooms furnish better")
    levels = {_layout_level(e["layout"]) for e in entries}
    levels |= {_layout_level(r["layout"]) for r in omitted}
    m3 = loc.get("map3d") if isinstance(loc.get("map3d"), dict) else {}
    stairs = normalized.get("stairs")
    if stairs is None:
        stairs = m3.get("stairs") or []
    starts = []
    for st in stairs:
        try:
            starts.append(int(st.get("from_level")))
        except (TypeError, ValueError, AttributeError):
            continue
    present = levels | {0}
    for lvl in starts:
        empty = [x for x in (lvl, lvl + 1) if x not in present]
        if empty:
            out.append(f"a stair flight from level {lvl} to level {lvl + 1}, but level "
                       f"{empty[0]} has no room")
    if not m3.get("elevator"):
        for lvl in sorted(x for x in levels if x):
            # A flight leads from its storey to the one above: a level above
            # 0 is reached from below, a cellar from the flight on itself.
            if (lvl - 1 if lvl > 0 else lvl) not in starts:
                out.append(f"level {lvl} has rooms but no stair flight reaches it")
    return out


def _layout_shapes(layout: Dict[str, Any]) -> None:
    """Refuse up front the value shapes the sanitizer would silently ignore
    or crash on: a non-list boundary_openings / stairs (one object instead of
    a list of one), a non-list room openings or a non-object opening, an
    'open' that is no boolean, and the room keys other editors own."""
    for key in ("boundary_openings", "stairs"):
        if key in layout and not isinstance(layout[key], list):
            raise ToolRefusal(f"'{key}' must be a list (one object goes in a list "
                              f"of one); leave it out to keep what is stored")
    rooms = layout.get("rooms")
    for i, raw in enumerate(rooms if isinstance(rooms, list) else []):
        if not isinstance(raw, dict):
            continue
        where = f"rooms[{i}]"
        for key in _LAYOUT_ROOM_CONTENT:
            if key in raw:
                tools = _LAYOUT_CONTENT_TOOLS.get(key)
                raise ToolRefusal(f"'{where}.{key}' is not written by a floor plan — "
                                  f"a named room keeps its stored {key}; leave it out"
                                  + (f" and use {tools}" if tools else ""))
        if "openings" in raw:
            ops = raw["openings"]
            if not isinstance(ops, list):
                raise ToolRefusal(f"'{where}.openings' must be a list of opening objects")
            for j, op in enumerate(ops):
                if not isinstance(op, dict):
                    raise ToolRefusal(f"'{where}.openings[{j}]' must be an object "
                                      f"(edge, at, width_m, …)")
        if "open" in raw and not isinstance(raw["open"], bool):
            raise ToolRefusal(f"'{where}.open' must be true or false")


def _carry_room_content(normalized: Dict[str, Any], loc: Dict[str, Any]) -> None:
    """A named existing room keeps the layout keys other editors own
    (_LAYOUT_ROOM_CONTENT): its plan entry replaces the geometry only."""
    stored = {str(r.get("id")): r.get("layout") for r in loc.get("rooms") or []
              if isinstance(r, dict) and r.get("id")}
    for entry in normalized.get("rooms") or []:
        if entry.get("is_new"):
            continue
        old = stored.get(entry["room_id"])
        if not isinstance(old, dict):
            continue
        for key in _LAYOUT_ROOM_CONTENT:
            if key in old:
                entry["layout"][key] = copy.deepcopy(old[key])


def _layout_pass(layout: Dict[str, Any], loc: Dict[str, Any],
                 kinds: List[str]) -> Tuple[Dict[str, Any], List[str]]:
    """One sanitize_layout pass against loc: (normalized, kept warning
    texts). A finding outside _LAYOUT_KEPT_CODES refuses with every such
    message; any sent value the sanitizer would rewrite refuses too
    (_layout_rewrites; a storey_height_m outside the sanitizer's range
    included)."""
    from app.core.layout_apply import sanitize_layout
    _layout_shapes(layout)
    if "storey_height_m" in layout:
        height = layout["storey_height_m"]
        if not _is_num(height) or isinstance(height, bool) or not math.isfinite(height):
            raise ToolRefusal("'storey_height_m' must be a number 2.6…4.5 (metres)")
    normalized, warnings = sanitize_layout(copy.deepcopy(layout), location=loc,
                                           surface_kinds=kinds)
    dropped = [w for w in warnings if w.get("code") not in _LAYOUT_KEPT_CODES]
    overlaps = [w for w in dropped if w.get("code") == "room_overlap"]
    if overlaps and len(overlaps) == len(dropped):
        raise ToolRefusal("rooms on the same level may not overlap, nothing was written: "
                          + "; ".join(str(w.get("message") or w.get("code")) for w in overlaps))
    if dropped:
        text = "; ".join(f"{w.get('ref') or '?'}: {w.get('message') or w.get('code')}"
                         for w in dropped)
        if any(w.get("code") == "room_type_dropped" for w in dropped):
            text += " — see list_catalog room_types"
        raise ToolRefusal("the floor plan would lose parts, nothing was written: " + text)
    if "storey_height_m" in layout:
        _refuse_rewritten("storey_height_m", layout["storey_height_m"],
                          normalized.get("storey_height_m", _ABSENT), _LAYOUT_TOL)
    _layout_rewrites(layout, normalized, loc)
    _carry_room_content(normalized, loc)
    kept = [str(w.get("message") or w.get("code")) for w in warnings]
    if isinstance(layout.get("boundary_openings"), list) and any(
        isinstance(op, dict) and "room" in op
        for op in layout["boundary_openings"]
    ):
        kept.append(
            "boundary_openings[].room is gone — a gate leads onto the plot; "
            "the room follows from where one stands"
        )
    return normalized, kept + _layout_reach_warnings(normalized, loc)


def _layout_contour(normalized: Dict[str, Any], loc: Dict[str, Any]) -> Tuple[List[str], bool]:
    """Derive and attach the building contour (outline / level_outlines) from
    the closed above-ground rooms (level >= 0) as they will be stored.

    Deliberate difference from ``app/core/layout_apply.py::sanitize_layout(derive_contour=True)``:
    ``sanitize_layout`` passes ALL rooms (both closed and open rooms, plus
    omitted rooms with layouts) to ``align_rooms`` / ``derive_contour`` (which
    skips only cellars at ``level < 0``), and also emits ``room_not_placed``
    and ``hull_style_unknown`` warnings. In World Dev, the contour is derived
    ONLY from closed rooms (``not layout.get("no_walls")``) at ``level >= 0``:
    open rooms (yard, terrace, market stall) and cellars are excluded because
    the contour is the hull's footprint (``build_hull`` builds facade and roof
    around it), and including open areas would wrap a building shell around
    open ground.

    Returns ``(notes, drop_hull)``. When no closed above-ground room remains,
    ``normalized["outline"]`` is set to ``[]`` and ``normalized["level_outlines"]``
    to ``{}`` so any previously stored contour is cleared (without touching
    ``boundary``); if ``loc["map3d"]`` also holds a ``hull_description``,
    ``drop_hull`` is True so ``_set_room_layout`` removes it in the same
    journaled step. Otherwise closed rooms are aligned within 0.3 m via
    ``layout_contour`` and contoured; contour errors refuse the whole call.
    """
    from app.core.layout_contour import align_rooms, derive_contour, seed_boundary
    from app.models.world import GROUND_ROOM_ID, is_floor_room

    plan_entries = normalized.get("rooms") or []
    plan_ids = {str(e.get("room_id") or "") for e in plan_entries}

    closed_meta: List[Tuple[str, Dict[str, Any], Dict[str, Any]]] = []
    for entry in plan_entries:
        lay = entry.get("layout")
        if not isinstance(lay, dict) or lay.get("no_walls"):
            continue
        if int(lay.get("level", 0) or 0) < 0:
            continue
        closed_meta.append(("plan", entry, {
            "room_id": entry["room_id"],
            "name": entry.get("name") or entry["room_id"],
            "layout": lay,
        }))

    for room in loc.get("rooms") or []:
        if not isinstance(room, dict):
            continue
        rid = str(room.get("id") or "")
        if not rid or rid in plan_ids or rid == GROUND_ROOM_ID or is_floor_room(rid):
            continue
        lay = room.get("layout")
        if not isinstance(lay, dict) or lay.get("no_walls"):
            continue
        if int(lay.get("level", 0) or 0) < 0:
            continue
        closed_meta.append(("omitted", room, {
            "room_id": rid,
            "name": str(room.get("name") or rid),
            "layout": lay,
        }))

    if not closed_meta:
        normalized["outline"] = []
        normalized["level_outlines"] = {}
        old_m3 = loc.get("map3d") or {}
        had_contour = bool(old_m3.get("outline") or old_m3.get("level_outlines"))
        had_hull = bool(old_m3.get("hull_description"))
        if had_contour and had_hull:
            return ["building contour cleared (no closed room left); hull request dropped"], True
        if had_contour:
            return ["building contour cleared (no closed room left)"], False
        if had_hull:
            return ["hull request dropped"], True
        return [], False

    raw_closed = [item[2] for item in closed_meta]
    aligned, align_warnings = align_rooms(raw_closed)
    contour = derive_contour(aligned)
    if contour["errors"]:
        msgs = "; ".join(str(e.get("message") or e.get("code"))
                         for e in contour["errors"])
        raise ToolRefusal(
            f"the closed rooms do not form one building, nothing was written: {msgs}; "
            "a place is ONE building — rooms must touch along walls without gaps or "
            "holes and an upper storey must stand on the one below; put a separate "
            "building into its own place, or make its rooms open (open: true)"
        )

    moved_names: List[str] = []
    max_delta = 0.0
    for (kind, ref, orig_entry), aligned_entry in zip(closed_meta, aligned):
        old_lay = orig_entry["layout"]
        new_lay = aligned_entry["layout"]
        deltas = [abs(float(new_lay[k]) - float(old_lay[k])) for k in ("x", "y", "w", "d")]
        room_delta = max(deltas) if deltas else 0.0
        outline_changed = new_lay.get("outline") != old_lay.get("outline")
        if room_delta > 0.0 or outline_changed:
            if room_delta > max_delta:
                max_delta = room_delta
            moved_names.append(str(orig_entry["name"]))
            if kind == "plan":
                for k in ("x", "y", "w", "d"):
                    ref["layout"][k] = new_lay[k]
                if "outline" in new_lay:
                    ref["layout"]["outline"] = copy.deepcopy(new_lay["outline"])
            else:
                updated_lay = copy.deepcopy(old_lay)
                for k in ("x", "y", "w", "d"):
                    updated_lay[k] = new_lay[k]
                if "outline" in new_lay:
                    updated_lay["outline"] = copy.deepcopy(new_lay["outline"])
                normalized["rooms"].append({
                    "room_id": orig_entry["room_id"],
                    "is_new": False,
                    "name": orig_entry["name"],
                    "description": "",
                    "layout": updated_lay,
                })

    normalized["outline"] = contour["outline"]
    normalized["level_outlines"] = contour["level_outlines"]
    if contour["outline"]:
        normalized["boundary"] = seed_boundary(contour["outline"])

    notes: List[str] = []
    if moved_names:
        notes.append(
            f"aligned {len(moved_names)} room(s) to the building contour "
            f"(moved by up to {round(max_delta, 2):.2f} m): {', '.join(moved_names)}"
        )
    for w in align_warnings:
        if w.get("code") == "room_too_small":
            notes.append(str(w.get("message") or w.get("code")))
    return notes, False


#: Scene finding kinds reported back after layout, furnishing and prop placement.
_SCENE_FINDING_KINDS = frozenset({
    "room_unreachable",
    "prop_in_doorway",
    "prop_outside_room",
    "ceiling_prop_through_ceiling",
    "ceiling_prop_not_hanging",
    "wall_prop_on_floor",
    "wall_prop_facing_wall",
    "wall_prop_off_wall",
})


def _scene_findings(lid: str) -> List[str]:
    """Compose the location's 3D scene and format furnishing / reachability
    findings for the tool result line. Composition errors are logged and return
    an empty list."""
    try:
        from app.core.scene_recipe import compose_scene
        from app.models.world import get_location_by_id
        loc = get_location_by_id(lid)
        if not loc:
            return []
        room_names = {
            str(r.get("id") or ""): str(r.get("name") or r.get("id") or "")
            for r in (loc.get("rooms") or []) if isinstance(r, dict)
        }
        scene = compose_scene(loc, read_only=True)
        out: List[str] = []
        for p in scene.get("problems") or []:
            if not isinstance(p, dict):
                continue
            kind = str(p.get("kind") or "")
            if kind not in _SCENE_FINDING_KINDS:
                continue
            rid = str(p.get("room_id") or "")
            rname = room_names.get(rid) or rid or "room"
            pnames = [str(n) for n in (p.get("prop_names") or []) if n]
            if pnames:
                out.append(f"{rname}: {kind} ({', '.join(pnames)})")
            else:
                out.append(f"{rname}: {kind}")
        return out
    except Exception:
        logger.exception("scene findings failed for location %s", lid)
        return []


def _findings_suffix(findings: List[str]) -> str:
    findings = [f for f in findings if f]
    return f"; findings: {'; '.join(findings)}" if findings else ""


@_tool("set_room_layout", True, "set_room_layout{location_id, layout}",
       "floor plan of a place: rooms (x, y, w, d, level, openings), entry_room, "
       "boundary_openings, stairs, storey_height_m — read_manual layout first")
def _set_room_layout(step: _Step, args: Dict[str, Any]) -> str:
    from app.core.layout_apply import apply_layout, layout_context, layout_counts
    from app.core.world_ops import update_location_with_extras
    from app.models.world import get_location_by_id, world_write_lock
    _only_keys(args, {"location_id", "layout"}, "set_room_layout")
    lid = _str(args, "location_id", required=True)
    layout = args.get("layout")
    if not isinstance(layout, dict) or not layout:
        raise ToolRefusal("'layout' must be an object with 'rooms' (read_manual layout)")
    if "hull" in layout:
        raise ToolRefusal("'hull' is not part of a floor plan — build the outer shell "
                          "with build_hull{location_id, style} after the plan "
                          "(the building panel's button does the same)")
    _only_keys(layout, _LAYOUT_KEYS, "layout")

    def context() -> Tuple[Dict[str, Any], List[str]]:
        try:
            return layout_context(lid)
        except ValueError:
            raise ToolRefusal(f"no location {lid!r} — use find_locations")

    # Cheap checks before the backup: a refused first write copies nothing.
    pre_cur, pre_kinds = context()
    pre_norm, _ = _layout_pass(layout, pre_cur, pre_kinds)
    _layout_contour(pre_norm, pre_cur)
    step.prepare()
    with world_write_lock:
        # The ids a plan mints for new rooms are per pass, so the write uses
        # the pass taken under the lock; a room deleted meanwhile refuses.
        cur, kinds = context()
        normalized, kept = _layout_pass(layout, cur, kinds)
        contour_notes, drop_hull = _layout_contour(normalized, cur)
        kept = kept + contour_notes
        before = copy.deepcopy(cur)
        step.begin("location", lid, {"op": "restore_location", "id": lid,
                                     "before": before})

        def reconcile():
            b, w = wu.diff_keys(before, get_location_by_id(lid))
            if not b:
                return None
            return lid, {"op": "restore_location", "id": lid, "before": b}, w

        with step.writing(reconcile):
            apply_layout(normalized)
            if "storey_height_m" in layout:
                # apply_layout writes the storey height only with a derived
                # contour; a sent one is written here, in the same step.
                m3 = dict((get_location_by_id(lid) or {}).get("map3d") or {})
                m3["storey_height_m"] = normalized["storey_height_m"]
                update_location_with_extras(lid, {"map3d": m3})
                got = ((get_location_by_id(lid) or {}).get("map3d") or {}).get(
                    "storey_height_m")
                if got != normalized["storey_height_m"]:
                    raise RuntimeError(f"storey_height_m {normalized['storey_height_m']} "
                                       f"was not stored (got {got!r})")
            if drop_hull:
                m3 = dict((get_location_by_id(lid) or {}).get("map3d") or {})
                if "hull_description" in m3:
                    m3.pop("hull_description", None)
                    update_location_with_extras(lid, {"map3d": m3})
                    got_hd = ((get_location_by_id(lid) or {}).get("map3d") or {}).get(
                        "hull_description")
                    if got_hd is not None:
                        raise RuntimeError(f"hull_description was not cleared for location {lid} "
                                           f"(got {got_hd!r})")
        after = get_location_by_id(lid) or {}
        b, w = wu.diff_keys(before, after)
        step.attach(lid, {"op": "restore_location", "id": lid, "before": b},
                    before=b)
        counts = layout_counts(normalized)
        stairs = len((after.get("map3d") or {}).get("stairs") or [])
        line = _cut(
            f'updated layout of location {lid} "{after.get("name") or ""}": '
            f'{_plural(counts["rooms"], "room")} ({counts["new_rooms"]} new) '
            f'with {_plural(counts["openings"], "opening")}; the place has '
            f'{_plural(stairs, "stair flight")}'
            + ("" if b else " — no change")
            + _warn_suffix(kept)
            + _findings_suffix(_scene_findings(lid))
            + completeness.location_suffix(step.ctx.run_id, after))
        step.complete(w, line)
    return line
