"""World Dev tools: kit furnishing and the single props of a room."""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

from app.core import world_dev_undo as wu
from app.core.world_dev.args import _coord, _num, _only_keys, _shown, _str
from app.core.world_dev.common import (
    _cap_lines, _cut, _g, _motion_suffix, _plural, _refuse_building_prop, _resolve_location, _short)
from app.core.world_dev.layout import _findings_suffix, _scene_findings
from app.core.world_dev.registry import _Step, _tool, ToolRefusal


# ── Kit furnishing ───────────────────────────────────────────────────────

#: furnish_kit_building skip reasons -> what the agent reads (and does next).
_FURNISH_REASONS = {
    "no_room_type": "no room_type — set room_type with update_location "
                    "(list_catalog room_types)",
    "no_layout": "no floor plan — set_room_layout first",
    "has_furniture": "already furnished",
    "job_open": "a furnishing job is open in the editor",
    "nothing_placed": "the kit placed nothing (room too small or no fitting pieces)",
}


def _furnish_skipped(skipped: List[Dict[str, Any]],
                     loc: Optional[Dict[str, Any]]) -> List[str]:
    """The skip lines in the place's room order (rooms refused during the
    locked write are appended after the up-front skips by the writer)."""
    order = {str(r.get("id") or ""): i
             for i, r in enumerate((loc or {}).get("rooms") or []) if isinstance(r, dict)}
    ordered = sorted(skipped, key=lambda s: order.get(str(s.get("room_id") or ""),
                                                      len(order)))
    return [f"{s.get('name') or s.get('room_id')}: "
            + _FURNISH_REASONS.get(str(s.get("reason")), str(s.get("reason")))
            for s in ordered]


@_tool("furnish_rooms", True, "furnish_rooms{location_id, kit}",
       "furnish the empty rooms of a place from a furniture kit (whole kits of library "
       "props; rooms need room_type and a floor plan — use place_room_prop for a single "
       "prop) — read_manual layout first")
def _furnish_rooms(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import furniture_kits
    from app.core.furnish_kit_building import furnish_location
    from app.core.keyed_lock import keyed_lock
    from app.core.room_furnish import FurnishError
    from app.models.world import get_location_by_id, world_write_lock
    _only_keys(args, {"location_id", "kit"}, "furnish_rooms")
    lid = _str(args, "location_id", required=True)
    kit = _str(args, "kit", required=True)
    kits = list(furniture_kits.load_kits())
    if kit not in kits:
        raise ToolRefusal(f"unknown kit {kit!r} — one of: " + ", ".join(kits)
                          + " (list_catalog furniture_kits)")
    if get_location_by_id(lid) is None:
        raise ToolRefusal(f"no location {lid!r} — use find_locations")
    # The dry run is the same solver path as the write: a place where no
    # room would be furnished refuses before the backup, naming every room.
    try:
        preview = furnish_location(lid, kit, dry_run=True)
    except FurnishError as exc:
        if exc.status >= 500:
            raise
        raise ToolRefusal(exc.message)
    if not preview.get("rooms"):
        reasons = _furnish_skipped(preview.get("skipped") or [],
                                   get_location_by_id(lid))
        raise ToolRefusal(f"nothing to furnish in location {lid}: "
                          + ("; ".join(reasons) if reasons else "it has no rooms"))
    step.prepare()
    # The order furnish_location takes itself: furnish_kit, then the world
    # write lock (both re-entrant), so the snapshot and the write are one span.
    with keyed_lock("furnish_kit", lid), world_write_lock:
        cur = get_location_by_id(lid)
        if cur is None:
            raise ToolRefusal(f"no location {lid!r} — use find_locations")
        before = copy.deepcopy(cur)
        step.begin("location", lid, {"op": "restore_location", "id": lid,
                                     "before": before})

        def reconcile():
            b, w = wu.diff_keys(before, get_location_by_id(lid))
            if not b:
                return None
            return lid, {"op": "restore_location", "id": lid, "before": b}, w

        with step.writing(reconcile):
            result = furnish_location(lid, kit, dry_run=False)
        after = get_location_by_id(lid) or {}
        b, w = wu.diff_keys(before, after)
        skipped = _furnish_skipped(result.get("skipped") or [], before)
        if not b:
            # A foreign write between the dry run and this locked span left
            # nothing to furnish: the agent reads a refusal, not a success.
            msg = (f"nothing furnished in location {lid}"
                   + (f": {'; '.join(skipped)}" if skipped else ""))
            step.complete(None, f"error: {msg}", kind="refused")
            raise ToolRefusal(msg)
        step.attach(lid, {"op": "restore_location", "id": lid, "before": b},
                    before=b)
        # Piece counts come from what storage holds, not the solver's
        # report (the sanitizer may drop a placement).
        stored = {str(r.get("id")): len(((r.get("layout") or {}).get("props")) or [])
                  for r in after.get("rooms") or [] if isinstance(r, dict)}
        rooms = result.get("rooms") or []
        done = ", ".join(f"{r.get('name') or r.get('room_id')} "
                         f"({_plural(stored.get(str(r.get('room_id')), 0), 'piece')}"
                         + (f", {r['unplaced']} did not fit" if r.get("unplaced") else "")
                         + ")" for r in rooms)
        missing = "; ".join(f"{r.get('name') or r.get('room_id')}: "
                            + ", ".join(str(m) for m in r["missing_roles"])
                            for r in rooms if r.get("missing_roles"))
        line = (f'furnished {_plural(len(rooms), "room")} with kit {kit} in location '
                f'{lid} "{after.get("name") or ""}"'
                + (f": {done}" if done else "")
                + (f"; missing roles: {missing}" if missing else "")
                + (f"; skipped: {'; '.join(skipped)}" if skipped else "")
                + _findings_suffix(_scene_findings(lid)))
        line = _cut(line)
        step.complete(w, line)
    return line


#: Maximum manual prop placements stored per room (map3d_sanitize._sanitize_props).
_MAX_ROOM_PROPS = 100


def _room_for_prop(loc: Dict[str, Any], room_arg: str,
                   tool_name: str = "place_room_prop") -> Dict[str, Any]:
    """Resolve a regular room of ``loc`` by id or exact name; refuse ground/corridor
    rooms and missing rooms with a hint."""
    from app.models.world import GROUND_ROOM_ID, is_floor_room
    lid = str(loc.get("id") or "")
    if room_arg == GROUND_ROOM_ID or is_floor_room(room_arg):
        raise ToolRefusal(
            f"room {room_arg!r} is the ground or a storey corridor — {tool_name} "
            "places props in a regular room with a floor plan (use place_world_prop "
            "for open ground)")
    regular = [r for r in (loc.get("rooms") or [])
               if isinstance(r, dict)
               and str(r.get("id") or "") != GROUND_ROOM_ID
               and not is_floor_room(str(r.get("id") or ""))]
    by_id = next((r for r in regular if r.get("id") == room_arg), None)
    if by_id is not None:
        return by_id
    named = [r for r in regular if str(r.get("name") or "") == room_arg]
    if len(named) == 1:
        return named[0]
    if named:
        raise ToolRefusal(
            f"{len(named)} rooms in location {lid} are named {room_arg!r} — use the id: "
            + ", ".join(str(r.get("id")) for r in named))
    ids = ", ".join(f'{r.get("id")} "{r.get("name") or ""}"' for r in regular)
    raise ToolRefusal(f"location {lid} has no room {room_arg!r} — rooms: {ids or 'none'}")


def _check_room_prop_fit(loc: Dict[str, Any], room: Dict[str, Any],
                         prop: Dict[str, Any], x: float, z: float, yaw: float,
                         offset_y: Optional[float],
                         *, ignore_place_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Verify the room has a floor plan, is below the 100-prop cap, keeps the
    prop's turned footprint inside w×d, does not block a door/passage/window
    keep-out zone (own + mirrored openings) and does not collide with an
    existing non-underlay placement (excluding ``ignore_place_id`` when given).
    Returns the room's current placements list."""
    from app.core import furnish_geometry as fg
    from app.core.furnish_solver import DOOR_CLEAR_M, UNDERLAY_MAX_H
    from app.core.props import MOUNT_KEY, get_prop
    from app.core.room_furnish import room_openings
    rid = str(room.get("id") or "")
    rname = str(room.get("name") or "")
    lay = room.get("layout")
    if not isinstance(lay, dict) or not all(k in lay for k in ("x", "y", "w", "d")):
        raise ToolRefusal(f'room {rid} "{rname}" has no floor plan — set_room_layout first')
    try:
        w = float(lay["w"])
        d = float(lay["d"])
    except (TypeError, ValueError):
        raise ToolRefusal(f'room {rid} "{rname}" has no usable floor plan — set_room_layout first')
    if w <= 0 or d <= 0:
        raise ToolRefusal(f'room {rid} "{rname}" has no usable floor plan — set_room_layout first')
    existing = [p for p in (lay.get("props") or []) if isinstance(p, dict)]
    others_count = sum(
        1 for p in existing
        if not (ignore_place_id and str(p.get("id") or "") == ignore_place_id)
    )
    if others_count >= _MAX_ROOM_PROPS:
        raise ToolRefusal(f'room {rid} "{rname}" already holds its limit of '
                          f"{_MAX_ROOM_PROPS} prop placements — no more can be placed")
    pid = str(prop.get("id") or "")
    pname = str(prop.get("name") or pid)
    pw = max(0.0, float(prop.get("width_m") or 0.0))
    pd = max(0.0, float(prop.get("depth_m") or 0.0))
    ph = max(0.0, float(prop.get("height_m") or 0.0))
    ex, ez = fg.aabb_extents(pw, pd, yaw)
    hx, hz = ex / 2.0, ez / 2.0
    tol = 1e-6
    if ex > w + tol or ez > d + tol:
        raise ToolRefusal(
            f'prop {pid} "{pname}" ({_g(round(ex, 2))}×{_g(round(ez, 2))} m at yaw '
            f'{_g(yaw + 0.0)}) does not fit in room {rid} "{rname}" '
            f"({_g(w)}×{_g(d)} m)")
    if x < hx - tol or x > w - hx + tol or z < hz - tol or z > d - hz + tol:
        raise ToolRefusal(
            f'prop {pid} "{pname}" at ({_g(x + 0.0)}, {_g(z + 0.0)}) reaches outside '
            f'room {rid} "{rname}" ({_g(w)}×{_g(d)} m) — allowed '
            f"x: {_g(round(hx, 2))}…{_g(round(w - hx, 2))}, "
            f"z: {_g(round(hz, 2))}…{_g(round(d - hz, 2))}")
    new_mount = str(prop.get(MOUNT_KEY) or "floor").strip().lower() or "floor"
    new_underlay = new_mount == "floor" and ph <= UNDERLAY_MAX_H
    if ph > UNDERLAY_MAX_H and pw > 0 and pd > 0:
        new_corners = fg.rect_corners(x, z, pw, pd, yaw)
        y0 = float(prop.get("ground_offset_m") or 0.0) + (0.0 if offset_y is None else offset_y)
        y1 = y0 + ph
        raw_pts = lay.get("outline")
        pts = (raw_pts if isinstance(raw_pts, list) and len(raw_pts) >= 3
               else [[0.0, 0.0], [w, 0.0], [w, d], [0.0, d]])
        poly = [(float(p[0]), float(p[1])) for p in pts]
        centroid = (sum(p[0] for p in poly) / len(poly),
                    sum(p[1] for p in poly) / len(poly))
        openings = room_openings(loc, room)
        for zone in fg.opening_zones(poly, centroid, openings,
                                     DOOR_CLEAR_M, DOOR_CLEAR_M):
            if zone.blocks(new_corners, y0, y1):
                op = openings[zone.opening]
                op_type = str(op.get("type") or "door")
                raise ToolRefusal(
                    f'prop {pid} "{pname}" at ({_g(x + 0.0)}, {_g(z + 0.0)}) '
                    f'blocks a {op_type} opening in room {rid} "{rname}"')
    if not new_underlay and pw > 0 and pd > 0:
        new_corners = fg.rect_corners(x, z, pw, pd, yaw)
        y0 = float(prop.get("ground_offset_m") or 0.0) + (0.0 if offset_y is None else offset_y)
        y1 = y0 + ph
        for other in existing:
            if ignore_place_id and str(other.get("id") or "") == ignore_place_id:
                continue
            if other.get("on"):
                continue
            eat = other.get("at")
            if not isinstance(eat, (list, tuple)) or len(eat) != 2:
                continue
            opid = str(other.get("prop_id") or "")
            oprop = get_prop(opid, read_only=True) if opid else None
            if not oprop:
                continue
            ow = max(0.0, float(oprop.get("width_m") or 0.0))
            od = max(0.0, float(oprop.get("depth_m") or 0.0))
            oh = max(0.0, float(oprop.get("height_m") or 0.0))
            if ow <= 0 or od <= 0:
                continue
            omount = str(oprop.get(MOUNT_KEY) or "floor").strip().lower() or "floor"
            if omount == "floor" and oh <= UNDERLAY_MAX_H:
                continue
            try:
                ox, oz = float(eat[0]), float(eat[1])
                oyaw = float(other.get("yaw") or 0.0)
                ooff = float(other.get("offset_y") or 0.0)
            except (TypeError, ValueError):
                continue
            oy0 = float(oprop.get("ground_offset_m") or 0.0) + ooff
            oy1 = oy0 + oh
            if not fg.spans_overlap(y0, y1, oy0, oy1):
                continue
            ocorners = fg.rect_corners(ox, oz, ow, od, oyaw)
            if fg.rects_overlap(new_corners, ocorners):
                oname = str(oprop.get("name") or opid)
                oid = str(other.get("id") or "")
                raise ToolRefusal(
                    f'prop {pid} "{pname}" at ({_g(x + 0.0)}, {_g(z + 0.0)}) overlaps '
                    f'existing placement {oid} {opid} "{oname}" at '
                    f"({_g(ox + 0.0)}, {_g(oz + 0.0)})")
    return existing


@_tool("place_room_prop", True,
       "place_room_prop{location_id, room_id, prop_id, x, z, yaw?, offset_y?, label?}",
       "stand ONE library prop in a room of a place (metres from the room's min corner) "
       "— a statue, a rug, a bench; find_props lists them")
def _place_room_prop(step: _Step, args: Dict[str, Any]) -> str:
    from app.core.places_migration import new_place_id
    from app.core.props import get_prop, read_sidecar, safe_prop_id
    from app.models.world import append_room_props, get_location_by_id, world_write_lock
    _only_keys(args, {"location_id", "room_id", "prop_id", "x", "z", "yaw",
                      "offset_y", "label"}, "place_room_prop")
    loc = _resolve_location(_str(args, "location_id", required=True))
    lid = str(loc["id"])
    room_arg = _str(args, "room_id", required=True)
    prop_id = _str(args, "prop_id", required=True)
    x = _coord(args, "x", required=True)
    z = _coord(args, "z", required=True)
    yaw_arg = _num(args, "yaw")
    offset_y = _num(args, "offset_y")
    label = _str(args, "label")
    if offset_y is not None and (offset_y < -5.0 or offset_y > 5.0):
        raise ToolRefusal("'offset_y' must be between -5 and 5 metres")
    if label is not None and len(label) > 60:
        raise ToolRefusal("'label' must be at most 60 characters")
    pid = safe_prop_id(prop_id)
    meta = read_sidecar(pid, read_only=True) if pid and pid == prop_id else {}
    if not meta:
        raise ToolRefusal(f"unknown prop {_shown(prop_id)} — find_props lists the props")
    _refuse_building_prop(meta)
    if meta.get("quest_run"):
        raise ToolRefusal(f"prop {_shown(prop_id)} belongs to a running quest — find_props lists the props")
    prop = get_prop(pid, read_only=True)
    if not prop:
        raise ToolRefusal(f"unknown prop {_shown(prop_id)} — find_props lists the props")
    yaw_val = 0.0 if yaw_arg is None else float(yaw_arg)
    # Cheap pre-checks before the backup: a refused first write copies nothing.
    room = _room_for_prop(loc, room_arg)
    _check_room_prop_fit(loc, room, prop, x, z, yaw_val, offset_y)
    step.prepare()
    with world_write_lock:
        cur = get_location_by_id(lid)
        if cur is None:
            raise ToolRefusal(f"no location {lid!r} — use find_locations")
        room = _room_for_prop(cur, room_arg)
        rid = str(room["id"])
        rname = str(room.get("name") or "")
        existing = _check_room_prop_fit(cur, room, prop, x, z, yaw_val, offset_y)
        existing_ids = {str(p.get("id") or "") for p in existing}
        place_id = new_place_id()
        while place_id in existing_ids:
            place_id = new_place_id()
        entry: Dict[str, Any] = {
            "id": place_id,
            "prop_id": pid,
            "at": [x, z],
            "yaw": yaw_val,
        }
        if offset_y is not None:
            entry["offset_y"] = offset_y
        if label:
            entry["label"] = label
        before = copy.deepcopy(cur)
        step.begin("location", lid, {"op": "restore_location", "id": lid,
                                     "before": before})

        def reconcile():
            b, w = wu.diff_keys(before, get_location_by_id(lid))
            if not b:
                return None
            return lid, {"op": "restore_location", "id": lid, "before": b}, w

        with step.writing(reconcile):
            if not append_room_props(lid, rid, [entry]):
                raise ValueError(f"room {rid} did not accept prop {pid}")
        after = get_location_by_id(lid) or {}
        b, w = wu.diff_keys(before, after)
        if not b:
            msg = f"prop {pid} was not stored in room {rid}"
            step.complete(None, f"error: {msg}", kind="refused")
            raise ToolRefusal(msg)
        step.attach(lid, {"op": "restore_location", "id": lid, "before": b},
                    before=b)
        stored_room = next((r for r in after.get("rooms") or []
                            if isinstance(r, dict) and r.get("id") == rid), {})
        stored_props = ((stored_room.get("layout") or {}).get("props")) or []
        stored = next((p for p in reversed(stored_props)
                       if isinstance(p, dict) and p.get("id") == place_id), None)
        sx, sz = (stored or entry)["at"]
        syaw = float((stored or entry).get("yaw") or 0.0)
        pname = str(prop.get("name") or pid)
        line = _cut(
            f'placed prop {pid} "{_short(pname, 60)}" in room {rid} '
            f'"{_short(rname, 60)}" of {lid} at ({_g(sx + 0.0)}, {_g(sz + 0.0)}) '
            f"yaw {_g(syaw + 0.0)}"
            + _findings_suffix(_scene_findings(lid)))
        step.complete(w, line)
    return line


def _room_prop_line(room: Dict[str, Any], placement: Dict[str, Any]) -> str:
    """One list_room_props line for a single room placement."""
    from app.core.props import get_prop
    rid = str(room.get("id") or "")
    rname = _short(room.get("name") or "", 60)
    place_id = str(placement.get("id") or "")
    pid = str(placement.get("prop_id") or "")
    eat = placement.get("at")
    if isinstance(eat, (list, tuple)) and len(eat) == 2:
        try:
            x, z = float(eat[0]), float(eat[1])
        except (TypeError, ValueError):
            x, z = 0.0, 0.0
    else:
        x, z = 0.0, 0.0
    try:
        yaw = float(placement.get("yaw") or 0.0)
    except (TypeError, ValueError):
        yaw = 0.0
    prop = get_prop(pid, read_only=True) if pid else None
    pos = f"at ({_g(x + 0.0)}, {_g(z + 0.0)}) yaw {_g(yaw + 0.0)}"
    if prop is not None:
        pname = _short(prop.get("name") or pid, 60)
        dims = (f"{_g(prop.get('width_m'))}×{_g(prop.get('depth_m'))}×"
                f"{_g(prop.get('height_m'))} m")
        line = f'{rid} "{rname}" · {place_id} {pid} "{pname}" {pos} · {dims}'
    else:
        line = f'{rid} "{rname}" · {place_id} {pid} (not in library) {pos}'
    label = str(placement.get("label") or "").strip()
    if label:
        line += f' · label "{_short(label, 60)}"'
    return line + _motion_suffix(placement)


def _room_for_remove(loc: Dict[str, Any], room_arg: str) -> Dict[str, Any]:
    from app.models.world import GROUND_ROOM_ID
    if room_arg == GROUND_ROOM_ID:
        return next((r for r in (loc.get("rooms") or [])
                     if isinstance(r, dict) and r.get("id") == GROUND_ROOM_ID),
                    {"id": GROUND_ROOM_ID, "name": ""})
    return _room_for_prop(loc, room_arg, "remove_room_prop")


def _find_room_placement(lid: str, room: Dict[str, Any],
                         place_id: str) -> Dict[str, Any]:
    rid = str(room.get("id") or "")
    rname = str(room.get("name") or "")
    props_list = ((room.get("layout") or {}).get("props") or [])
    found = next((p for p in props_list
                  if isinstance(p, dict) and str(p.get("id") or "") == place_id),
                 None)
    if found is None:
        raise ToolRefusal(
            f'room {rid} "{rname}" of {lid} has no prop placement '
            f"{place_id!r} — list_room_props lists the placements")
    return found


@_tool("list_room_props", False, "list_room_props{location_id, room_id?}",
       "prop placements in one room or all rooms of a place (place_id, prop_id, "
       "position, yaw, size, label)")
def _list_room_props(step: _Step, args: Dict[str, Any]) -> str:
    from app.models.world import GROUND_ROOM_ID, is_floor_room
    _only_keys(args, {"location_id", "room_id"}, "list_room_props")
    loc = _resolve_location(_str(args, "location_id", required=True))
    lid = str(loc.get("id") or "")
    room_arg = _str(args, "room_id")
    if room_arg is not None:
        if room_arg == GROUND_ROOM_ID:
            room = next((r for r in (loc.get("rooms") or [])
                         if isinstance(r, dict) and r.get("id") == GROUND_ROOM_ID),
                        {"id": GROUND_ROOM_ID, "name": ""})
        else:
            room = _room_for_prop(loc, room_arg, "list_room_props")
        rooms = [room]
    else:
        rooms = []
        for r in loc.get("rooms") or []:
            if not isinstance(r, dict):
                continue
            rid = str(r.get("id") or "")
            if is_floor_room(rid):
                continue
            if rid == GROUND_ROOM_ID:
                gprops = [p for p in ((r.get("layout") or {}).get("props") or [])
                          if isinstance(p, dict)]
                if not gprops:
                    continue
            rooms.append(r)
    lines: List[str] = []
    for r in rooms:
        for p in ((r.get("layout") or {}).get("props") or []):
            if isinstance(p, dict):
                lines.append(_room_prop_line(r, p))
    if not lines:
        if room_arg is not None:
            r0 = rooms[0]
            return (f'no props in room {r0.get("id")} '
                    f'"{_short(r0.get("name") or "", 60)}" of {lid}')
        return f'no props in location {lid} "{_short(loc.get("name") or "", 60)}"'
    hint = ("narrow with room_id" if room_arg is None else "too many props in this room")
    return "\n".join(_cap_lines(lines, hint))


@_tool("remove_room_prop", True,
       "remove_room_prop{location_id, room_id, place_id}",
       "remove ONE prop placement from a room of a place (also one that existed "
       "before the run) — list_room_props lists the place_ids")
def _remove_room_prop(step: _Step, args: Dict[str, Any]) -> str:
    from app.core.props import get_prop
    from app.models.world import get_location_by_id, remove_room_props, world_write_lock
    _only_keys(args, {"location_id", "room_id", "place_id"}, "remove_room_prop")
    loc = _resolve_location(_str(args, "location_id", required=True))
    lid = str(loc["id"])
    room_arg = _str(args, "room_id", required=True)
    place_id = _str(args, "place_id", required=True)
    pre_room = _room_for_remove(loc, room_arg)
    _find_room_placement(lid, pre_room, place_id)
    step.prepare()
    with world_write_lock:
        cur = get_location_by_id(lid)
        if cur is None:
            raise ToolRefusal(f"no location {lid!r} — use find_locations")
        room = _room_for_remove(cur, room_arg)
        rid = str(room["id"])
        rname = str(room.get("name") or "")
        placement = _find_room_placement(lid, room, place_id)
        pid = str(placement.get("prop_id") or "")
        prop = get_prop(pid, read_only=True) if pid else None
        pname = str((prop or {}).get("name") or pid)
        before = copy.deepcopy(cur)
        step.begin("location", lid, {"op": "restore_location", "id": lid,
                                     "before": before})

        def reconcile():
            b, w = wu.diff_keys(before, get_location_by_id(lid))
            if not b:
                return None
            return lid, {"op": "restore_location", "id": lid, "before": b}, w

        with step.writing(reconcile):
            if not remove_room_props(lid, rid, [place_id]):
                raise ValueError(f"room {rid} did not remove prop placement {place_id}")
        after = get_location_by_id(lid) or {}
        b, w = wu.diff_keys(before, after)
        if not b:
            msg = f"prop placement {place_id} was not removed from room {rid}"
            step.complete(None, f"error: {msg}", kind="refused")
            raise ToolRefusal(msg)
        step.attach(lid, {"op": "restore_location", "id": lid, "before": b},
                    before=b)
        line = _cut(
            f'removed prop {pid} "{_short(pname, 60)}" ({place_id}) from room '
            f'{rid} "{_short(rname, 60)}" of {lid}')
        step.complete(w, line)
    return line


@_tool("move_room_prop", True,
       "move_room_prop{location_id, room_id, place_id, x?, z?, yaw?, to_room?}",
       "move, rotate or transfer ONE existing room prop placement (metres from the "
       "room's min corner; omitted x/z/yaw keep their current values; to_room moves "
       "it to another room of the place and requires x and z)")
def _move_room_prop(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import places
    from app.core.props import get_prop
    from app.core.map3d_sanitize import _sanitize_room_layout
    from app.models.world import (append_room_props, get_location_by_id,
                                  remove_room_props, upsert_location,
                                  world_write_lock)
    _only_keys(args, {"location_id", "room_id", "place_id", "x", "z", "yaw",
                      "to_room"}, "move_room_prop")
    loc = _resolve_location(_str(args, "location_id", required=True))
    lid = str(loc["id"])
    room_arg = _str(args, "room_id", required=True)
    place_id = _str(args, "place_id", required=True)
    x_arg = _coord(args, "x")
    z_arg = _coord(args, "z")
    yaw_arg = _num(args, "yaw")
    to_room_arg = _str(args, "to_room")
    if x_arg is None and z_arg is None and yaw_arg is None and to_room_arg is None:
        raise ToolRefusal("give at least one of 'x', 'z', 'yaw' or 'to_room'")

    def plan_move(cur_loc: Dict[str, Any]):
        src_room = _room_for_prop(cur_loc, room_arg, "move_room_prop")
        placement = _find_room_placement(lid, src_room, place_id)
        if to_room_arg is not None:
            dst_room = _room_for_prop(cur_loc, to_room_arg, "move_room_prop")
            if str(dst_room.get("id")) == str(src_room.get("id")):
                raise ToolRefusal(
                    f"'to_room' {dst_room.get('id')} is already the placement's "
                    "room — omit 'to_room' to move within the same room")
            if x_arg is None or z_arg is None:
                raise ToolRefusal(
                    "'to_room' requires both 'x' and 'z' (metres from the target "
                    "room's min corner)")
        else:
            dst_room = src_room
        pid = str(placement.get("prop_id") or "")
        prop = get_prop(pid, read_only=True) if pid else None
        if not prop:
            raise ToolRefusal(
                f"prop {_shown(pid)} is not in the library — remove it with "
                "remove_room_prop instead")
        eat = placement.get("at")
        if not isinstance(eat, (list, tuple)) or len(eat) != 2:
            raise ToolRefusal(f"placement {place_id} has no valid position")
        new_x = float(eat[0]) if x_arg is None else float(x_arg)
        new_z = float(eat[1]) if z_arg is None else float(z_arg)
        new_yaw = float(placement.get("yaw") or 0.0) if yaw_arg is None else float(yaw_arg)
        cur_off = (float(placement["offset_y"])
                   if placement.get("offset_y") is not None else None)
        _check_room_prop_fit(cur_loc, dst_room, prop, new_x, new_z, new_yaw,
                             cur_off, ignore_place_id=place_id)
        return src_room, dst_room, placement, prop, new_x, new_z, new_yaw

    plan_move(loc)
    step.prepare()
    with world_write_lock:
        cur = get_location_by_id(lid)
        if cur is None:
            raise ToolRefusal(f"no location {lid!r} — use find_locations")
        src_room, dst_room, placement, prop, new_x, new_z, new_yaw = plan_move(cur)
        src_rid = str(src_room["id"])
        dst_rid = str(dst_room["id"])
        dst_rname = str(dst_room.get("name") or "")
        pid = str(prop.get("id") or placement.get("prop_id") or "")
        entry: Dict[str, Any] = copy.deepcopy(placement)
        entry["id"] = place_id
        entry["prop_id"] = pid
        entry["at"] = [new_x, new_z]
        entry["yaw"] = new_yaw
        if dst_rid != src_rid or x_arg is not None or z_arg is not None:
            entry.pop("on", None)
            entry.pop("support_reason", None)
        before = copy.deepcopy(cur)
        step.begin("location", lid, {"op": "restore_location", "id": lid,
                                     "before": before})

        def reconcile():
            b, w = wu.diff_keys(before, get_location_by_id(lid))
            if not b:
                return None
            return lid, {"op": "restore_location", "id": lid, "before": b}, w

        with step.writing(reconcile):
            if dst_rid == src_rid:
                updated = copy.deepcopy(cur)
                troom = next((r for r in updated.get("rooms") or []
                              if isinstance(r, dict) and r.get("id") == src_rid),
                             None)
                lay = dict((troom or {}).get("layout") or {})
                lay["props"] = [
                    entry if (isinstance(p, dict) and str(p.get("id") or "") == place_id)
                    else p
                    for p in (lay.get("props") or [])
                ]
                clean = _sanitize_room_layout(lay)
                if troom is None or not clean:
                    raise ValueError(f"room {src_rid} did not accept moved prop {pid}")
                troom["layout"] = clean
                if not upsert_location(updated, sync_world=True):
                    raise ValueError(f"location {lid} was not stored")
                places.invalidate()
            else:
                if not remove_room_props(lid, src_rid, [place_id]):
                    raise ValueError(f"room {src_rid} did not remove prop {place_id}")
                if not append_room_props(lid, dst_rid, [entry], origin=str(placement.get("origin") or "")):
                    raise ValueError(f"room {dst_rid} did not accept prop {pid}")
        after = get_location_by_id(lid) or {}
        b, w = wu.diff_keys(before, after)
        step.attach(lid, {"op": "restore_location", "id": lid, "before": b},
                    before=b)
        stored_room = next((r for r in after.get("rooms") or []
                            if isinstance(r, dict) and r.get("id") == dst_rid), {})
        stored_props = ((stored_room.get("layout") or {}).get("props")) or []
        stored = next((p for p in reversed(stored_props)
                       if isinstance(p, dict) and p.get("id") == place_id), None)
        sx, sz = (stored or entry)["at"]
        syaw = float((stored or entry).get("yaw") or 0.0)
        pname = str(prop.get("name") or pid)
        line = _cut(
            f'moved prop {pid} "{_short(pname, 60)}" ({place_id}) to '
            f"({_g(sx + 0.0)}, {_g(sz + 0.0)}) yaw {_g(syaw + 0.0)} in room "
            f'{dst_rid} "{_short(dst_rname, 60)}" of {lid}'
            + _findings_suffix(_scene_findings(lid)))
        step.complete(w, line)
    return line
