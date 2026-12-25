"""World Dev tools: creating, changing and placing a place, with the placement checks."""
from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core import world_dev_completeness as completeness
from app.core import world_dev_undo as wu
from app.core.log import get_logger
from app.core.world_dev.args import (
    _check_location_fields, _check_npc_slots, _coord, _derived_plan_width, _drop_derived_plan_width,
    _drop_map3d_echo, _drop_none, _drop_rooms_echo, _normalize_rooms, _num, _only_keys,
    _open_ground_default, _open_ground_text, _refuse_boundary_under_gates, _refuse_map3d_dropped, _ring,
    _slot_room_ids, _str, _take_open_ground, _verify_extras, _verify_room_extras)
from app.core.world_dev.characters import _naming_refs, _secret_refs
from app.core.world_dev.common import (
    _bbox, _bounds_warnings, _place_points, _placement_entry, _placement_world, _warn_suffix, _where)
from app.core.world_dev.registry import _Step, _tool, ToolRefusal
from app.core.world_dev.systems import _event_refs, _rule_refs

logger = get_logger("world_dev_tools")

#: Maximum edge-to-edge gap (metres) between houses of a settlement before a
#: spacing warning or check_run gap is emitted.
SETTLEMENT_GAP_MAX_M = 25.0
#: Maximum edge-to-edge gap (metres) still considered part of the same
#: settlement; beyond 150 m edge to edge a place is a separate site and no
#: spacing warning or check_run gap is given.
SETTLEMENT_RADIUS_M = 150.0


def _entry_room_choices(rooms: List[Dict[str, Any]],
                        map3d: Optional[Dict[str, Any]],
                        previous: Optional[List[Dict[str, Any]]] = None
                        ) -> List[Tuple[str, str]]:
    """``(id, name)`` of every room an ``entry_room`` may name once ``rooms``
    is written with ``map3d``: the rooms of the list plus the corridors the
    writer's sync adds, of the corridors only the ground floor's
    (models.world.valid_entry_room). The ground is no choice — "" already
    means "arrive on the ground". A room without an id yet has id "".
    ``previous`` = the stored room list (None on create): a corridor the
    sync brings back takes its stored name from there, as in the writer."""
    from app.core.map3d_sanitize import _sanitize_map3d
    from app.models.world import (GROUND_ROOM_ID, ensure_floor_rooms,
                                  floor_room_level)
    sim = copy.deepcopy([r for r in rooms if isinstance(r, dict)])
    ensure_floor_rooms(sim, _sanitize_map3d(map3d) if map3d else None,
                       previous=copy.deepcopy([r for r in previous or []
                                               if isinstance(r, dict)]))
    out: List[Tuple[str, str]] = []
    for r in sim:
        rid = str(r.get("id") or "")
        if rid == GROUND_ROOM_ID:
            continue
        level = floor_room_level(rid)
        if level is not None and level != 0:
            continue
        out.append((rid, str(r.get("name") or rid).strip()))
    return out


def _resolve_entry_room(value: str,
                        choices: List[Tuple[str, str]]) -> Tuple[str, Optional[str]]:
    """``(id, None)`` for a room that already has its id (``("", None)``
    clears the entry room), ``("", name)`` for a room the write is still to
    create — resolved by name after the write. Refused unless it names
    exactly one room of ``choices`` (by id or by stripped name)."""
    v = str(value or "").strip()
    if not v:
        return "", None
    for rid, _name in choices:
        if rid and rid == v:
            return rid, None
    named = [rid for rid, name in choices if name == v]
    if len(named) > 1:
        raise ToolRefusal(f"'entry_room': {len(named)} rooms are called {v!r} — "
                          f"send the room's id")
    if named:
        return (named[0], None) if named[0] else ("", v)
    raise ToolRefusal("'entry_room' must name a room of this place: "
                      + (", ".join(name for _rid, name in choices) or "none")
                      + ' ("" = arrive on the ground)')


def _write_entry_room_by_name(lid: str, name: str, old_ids) -> None:
    """Store the id of the room ``name`` (compared stripped) that a write
    just created (its id is not in ``old_ids``) as the place's entry room."""
    from app.core.world_ops import update_location_with_extras
    from app.models.world import get_location_by_id
    loc = get_location_by_id(lid) or {}
    new = [str(r.get("id")) for r in loc.get("rooms") or []
           if isinstance(r, dict) and str(r.get("name") or "").strip() == name
           and str(r.get("id") or "") not in old_ids]
    if len(new) != 1:
        raise RuntimeError(f"entry room {name!r}: {len(new)} new rooms of that name "
                           f"after the write")
    update_location_with_extras(lid, {"entry_room": new[0]})
    if str((get_location_by_id(lid) or {}).get("entry_room") or "") != new[0]:
        raise RuntimeError(f"entry room {name!r} was not stored")


# ── Location writes ──────────────────────────────────────────────────────

def _references_to_location(loc_id: str) -> List[str]:
    """Characters naming loc_id as home, known place or schedule slot,
    secrets whose ``related_location`` is loc_id (``secret <id> of <owner>``),
    world rules whose target place is loc_id (``rule <id> "<name>"``) and
    active events at loc_id (``event <id>``)."""
    from app.models import rules as rules_mod, secrets as secrets_mod
    from app.models.character import (get_character_config,
                                      get_character_daily_schedule,
                                      list_available_characters)
    out: List[str] = []
    for name in list_available_characters(include_pooled=True):
        cfg = get_character_config(name) or {}
        why = []
        if cfg.get("home_location") == loc_id:
            why.append("home")
        if loc_id in (cfg.get("known_locations") or []):
            why.append("known place")
        slots = (get_character_daily_schedule(name) or {}).get("slots") or []
        if any(isinstance(s, dict) and s.get("location") == loc_id for s in slots):
            why.append("schedule")
        if why:
            out.append(f"{name} ({', '.join(why)})")
    out += _secret_refs(_naming_refs(secrets_mod.secrets_naming, "secrets", location=loc_id))
    out += _rule_refs(_naming_refs(rules_mod.rules_naming, "world rules", location=loc_id))
    out += _event_refs(loc_id)
    return out


# ── Placement checks (E9) ────────────────────────────────────────────────

def _check_placement(entry: Dict[str, Any], exclude_id: str = "",
                     pin_kept: bool = False) -> List[str]:
    """Refuse a pin on impassable ground; return the overlap warning texts
    against every other placed place (not ``exclude_id``). Read only.

    ``pin_kept``: the pin stays where it already stands (a turn in place, a
    new outline) — its ground is not this call's doing (the area write that
    put it there already warned), so it is not judged and never refuses.

    The overlap text names the other place by its id as well: two places may
    share a name, and ``place_location`` needs the id to move one of them."""
    from app.core.map_layout_apply import placement_warnings
    from app.models.world import list_locations
    catalog, areas, default_kind = _placement_world()
    others = [dict(_placement_entry(l, l["pos_x"], l["pos_z"], l.get("yaw_deg")),
                   id=str(l.get("id") or ""))
              for l in list_locations()
              if str(l.get("id") or "") != exclude_id
              and l.get("pos_x") is not None and l.get("pos_z") is not None]
    texts: List[str] = []
    for w in placement_warnings([entry], catalog=catalog, areas=areas,
                                default_kind=default_kind, others=others):
        if w.get("code") == "on_impassable":
            if pin_kept:
                continue
            raise ToolRefusal(str(w.get("message") or "the place stands on impassable ground")
                              + " Pick a spot on walkable ground.")
        other_id = w.get("other_id")
        if w.get("code") == "footprint_overlap" and other_id:
            texts.append(f'\'{entry["name"]}\' overlaps place {other_id} '
                         f'"{w.get("other_name") or ""}" — their outlines share ground.')
            continue
        texts.append(str(w.get("message") or ""))
    return texts


#: (min x, min z, max x, max z) in world metres
_Box = Tuple[float, float, float, float]


def _union_box(*polygons: Any) -> Optional[_Box]:
    """The bbox around every given polygon (None ones skipped); None when
    none has a point."""
    boxes = [b for b in (_bbox(p) for p in polygons if p) if b is not None]
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _pin_grounds(box: Optional[_Box]) -> Dict[str, Tuple[str, str]]:
    """{location id: (name, terrain kind under its pin)} of every placed
    place whose pin lies in ``box`` — an area write changes the ground only
    inside its old and new outline, so the pins outside are never tested.
    ``box`` None (no outline known) gives an empty map. The kind is the
    WALK reading (terrain_query.walk_entry_at): an overlay such as a barrier
    over the pin decides, because the warning asks who can walk there."""
    from app.core.terrain_query import walk_entry_at
    from app.models.world import list_locations
    if box is None:
        return {}
    min_x, min_z, max_x, max_z = box
    pins = [loc for loc in list_locations()
            if loc.get("pos_x") is not None and loc.get("pos_z") is not None
            and min_x <= float(loc["pos_x"]) <= max_x
            and min_z <= float(loc["pos_z"]) <= max_z]
    if not pins:
        return {}
    _catalog, areas, default_kind = _placement_world()
    return {str(loc.get("id")): (str(loc.get("name") or ""),
                                 walk_entry_at(float(loc["pos_x"]), float(loc["pos_z"]),
                                               areas=areas, catalog=_catalog,
                                               default_kind=default_kind)[0])
            for loc in pins}


def _edge_gap_m(a_points: Sequence[Sequence[float]],
                b_points: Sequence[Sequence[float]]) -> float:
    """Edge-to-edge distance in metres between two world shapes (0.0 when they
    overlap or one contains the other; a place without a boundary is passed as
    a single-point sequence holding its pin)."""
    from app.core.world_geometry import polygon_distance, polygons_overlap
    a = [(float(p[0]), float(p[1])) for p in (a_points or [])]
    b = [(float(p[0]), float(p[1])) for p in (b_points or [])]
    if not a or not b:
        return math.inf
    a_poly = len(a) >= 3
    b_poly = len(b) >= 3
    if a_poly and b_poly:
        if polygons_overlap(a, b):
            return 0.0
        best = math.inf
        for ax, az in a:
            best = min(best, polygon_distance(ax, az, b))
        for bx, bz in b:
            best = min(best, polygon_distance(bx, bz, a))
        return best
    if a_poly and not b_poly:
        return min(polygon_distance(bx, bz, a) for bx, bz in b)
    if b_poly and not a_poly:
        return min(polygon_distance(ax, az, b) for ax, az in a)
    return min(math.hypot(ax - bx, az - bz) for ax, az in a for bx, bz in b)


def _entry_world_shape(entry: Dict[str, Any]) -> List[Tuple[float, float]]:
    """World polygon of a placement entry, or its single-point pin without one."""
    from app.core.world_geometry import polygon_local_to_world
    if entry.get("boundary"):
        world = polygon_local_to_world(entry["boundary"], entry["pos_x"],
                                       entry["pos_z"], entry.get("yaw_deg") or 0.0)
        if world:
            return world
    return [(float(entry["pos_x"]), float(entry["pos_z"]))]


def _spacing_note(entry: Dict[str, Any], exclude_id: str, run_id: str,
                  created_by_run: bool) -> Tuple[str, List[str]]:
    """Return ``(info, warnings)`` for a placed location: ``info`` is the
    nearest-place edge-to-edge distance note (not a warning), and ``warnings``
    holds the settlement spacing warning when a run-created place stands
    > 25 m and <= 150 m from the nearest other run-created placed place while
    the run has fewer than 3 placed places (once >= 3 placed places exist,
    ``check_run`` / ``_settlement_spacing_gap`` reports it instead, avoiding a
    duplicate report). Beyond 150 m edge to edge a place is a separate site and
    no spacing warning is given. Never refuses."""
    from app.models.world import list_locations
    try:
        shape = _entry_world_shape(entry)
        others = [l for l in list_locations()
                  if str(l.get("id") or "") != exclude_id
                  and l.get("pos_x") is not None and l.get("pos_z") is not None]
        if not others:
            return "", []
        gaps: Dict[str, Tuple[float, str]] = {}
        nearest_any: Optional[Tuple[float, str, str]] = None
        for other in others:
            oid = str(other.get("id") or "")
            oname = str(other.get("name") or "")
            oentry = _placement_entry(other, other["pos_x"], other["pos_z"],
                                      other.get("yaw_deg"))
            gap = _edge_gap_m(shape, _entry_world_shape(oentry))
            gaps[oid] = (gap, oname)
            if nearest_any is None or gap < nearest_any[0]:
                nearest_any = (gap, oid, oname)
        info = ""
        if nearest_any is not None:
            gap, oid, oname = nearest_any
            info = f'nearest place {oid} "{oname}": {round(gap)} m edge to edge'
        warnings: List[str] = []
        if created_by_run and run_id:
            run_placed_ids = {
                str(r.get("id") or "") for r in completeness.run_placed_locations(run_id)
            }
            total_run_placed = len(run_placed_ids) + (
                0 if exclude_id and exclude_id in run_placed_ids else 1
            )
            if total_run_placed < 3:
                nearest_run: Optional[Tuple[float, str]] = None
                for oid in run_placed_ids:
                    if oid == exclude_id or oid not in gaps:
                        continue
                    gap, oname = gaps[oid]
                    if nearest_run is None or gap < nearest_run[0]:
                        nearest_run = (gap, oname)
                if nearest_run is not None:
                    rgap, rname = nearest_run
                    if SETTLEMENT_GAP_MAX_M < rgap <= SETTLEMENT_RADIUS_M:
                        warnings.append(
                            f"'{entry['name']}' stands {round(rgap)} m from the nearest place "
                            f"'{rname}' of this run — houses of a village stand 3–10 m apart "
                            f"edge to edge; move it closer (place_location) unless it is meant "
                            f"to stand apart"
                        )
        return info, warnings
    except Exception:  # noqa: BLE001 — a hint, never a reason to refuse
        logger.exception("world-dev: spacing note failed")
        return "", []


def _outline_overlaps(before: Dict[str, Any], after: Dict[str, Any],
                      run_id: str = "") -> Tuple[str, List[str]]:
    """After update_location: ``(spacing_info, warnings)`` of a placed place
    whose drawn outline changed (the pin stays, so its ground is not judged).
    A read after the write — a failure costs the hint, never the step."""
    old = (before.get("map3d") or {}).get("boundary") if isinstance(before.get("map3d"), dict) else None
    new = (after.get("map3d") or {}).get("boundary") if isinstance(after.get("map3d"), dict) else None
    if old == new or after.get("pos_x") is None or after.get("pos_z") is None:
        return "", []
    try:
        lid = str(after.get("id") or "")
        entry = _placement_entry(after, after["pos_x"], after["pos_z"], after.get("yaw_deg"))
        warns = _check_placement(entry, exclude_id=lid, pin_kept=True)
        created_by_run = bool(run_id) and completeness.element_scope(run_id, "location", lid) is None
        info, sp_warns = _spacing_note(entry, lid, run_id, created_by_run)
        return info, warns + sp_warns
    except Exception:  # noqa: BLE001 — a hint, the write is already journalled
        logger.exception("world-dev: overlap check after an outline change failed")
        return "", []


def _pin_grounds_before(box: Optional[_Box]) -> Optional[Dict[str, Tuple[str, str]]]:
    """:func:`_pin_grounds` before an area write, or None when the read
    fails — a hint only: the write goes ahead without its ground warnings.
    ``box`` covers the area's outline before AND after the write."""
    try:
        return _pin_grounds(box)
    except Exception:  # noqa: BLE001 — a hint, never a reason to refuse the write
        logger.exception("world-dev: pin ground check before an area write failed")
        return None


def _ground_warnings(before: Optional[Dict[str, Tuple[str, str]]],
                     box: Optional[_Box]) -> List[str]:
    """After an area write: the pins it put on impassable ground. A read
    after the write — a failure here costs the warning, never the step.
    ``before`` None (the read before the write failed) gives no warnings;
    ``box`` is the one the before read used."""
    if before is None:
        return []
    try:
        return _newly_impassable(before, _pin_grounds(box))
    except Exception:  # noqa: BLE001 — a hint, the write is already journalled
        logger.exception("world-dev: pin ground check after an area write failed")
        return []


def _newly_impassable(before: Dict[str, Tuple[str, str]],
                      after: Dict[str, Tuple[str, str]]) -> List[str]:
    """One warning per placed pin whose ground changed to an impassable kind."""
    from app.core.terrain_types import effective_catalog
    if not after:
        return []
    catalog = effective_catalog()
    out: List[str] = []
    for lid, (name, kind) in after.items():
        if kind == (before.get(lid) or ("", ""))[1]:
            continue
        if bool((catalog.get(kind) or {}).get("passable", True)):
            continue
        out.append(f'place {lid} "{name}" now stands on {kind}, which nobody can walk on')
    return out


@_tool("create_location", True,
       "create_location{data, x?, z?, yaw?, boundary?:[[x,z],...]}",
       "new place (the place fields the core writers take, plus rooms); boundary in local metres")
def _create_location(step: _Step, args: Dict[str, Any]) -> str:
    from app.core.map_layout_apply import SEED_BOUNDARY_M, seed_boundary
    from app.core.world_ops import create_location_with_extras
    from app.models.world import (get_location_by_id, list_locations,
                                  update_location_position, world_write_lock)
    _only_keys(args, {"data", "x", "z", "yaw", "boundary"}, "create_location")
    data = args.get("data")
    if not isinstance(data, dict):
        raise ToolRefusal("'data' must be an object with the location fields")
    data = _drop_none(data)
    _m3 = data.get("map3d") if isinstance(data.get("map3d"), dict) else {}
    data = _drop_derived_plan_width(data, _derived_plan_width(
        ("boundary", args.get("boundary")), ("map3d.boundary", _m3.get("boundary")))
        or (SEED_BOUNDARY_M if args.get("boundary") is None and not _m3.get("boundary")
            else 0.0))
    _check_location_fields(data, "location", creating=True)
    if "npc_slots" in data:
        _check_npc_slots(data["npc_slots"], None)
    name = _str(data, "name", required=True)
    for i, room in enumerate(data.get("rooms") or []):
        if not _str(room, "name"):
            raise ToolRefusal(f"rooms[{i}] needs a non-empty 'name'")
    x, z, yaw = _coord(args, "x"), _coord(args, "z"), _num(args, "yaw")
    if (x is None) != (z is None):
        raise ToolRefusal("give both x and z, or neither")
    if yaw is not None and x is None:
        raise ToolRefusal("yaw needs x and z")
    boundary = (_ring(args["boundary"], "boundary")
                if args.get("boundary") is not None else None)
    body = copy.deepcopy(data)
    body["name"] = name
    body["rooms"] = body.get("rooms") or []
    _normalize_rooms(body["rooms"])
    wall_note = _open_ground_default(body)
    _take_open_ground(body)
    seeded = False
    if boundary is not None:
        body["map3d"] = {**(body.get("map3d") or {}), "boundary": boundary}
    elif not (body.get("map3d") if isinstance(body.get("map3d"), dict) else {}).get("boundary"):
        # No outline given: the seed square the manual promises is STORED, so
        # the checks below, the map and the renderers all see the same area
        # (a place without a stored boundary has none). The delete_location
        # inverse removes it with the row.
        body["map3d"] = {**(body.get("map3d") or {}), "boundary": seed_boundary(),
                         "plan_width_m": SEED_BOUNDARY_M}
        seeded = True
    if body.get("map3d") is not None:
        _refuse_map3d_dropped(body["map3d"], body["map3d"])
    # The rooms get their ids from the writer: the entry room is resolved
    # against the body's rooms now and stored by id after the write.
    entry_id, entry_name = "", None
    if "entry_room" in body:
        entry_id, entry_name = _resolve_entry_room(
            body.pop("entry_room"), _entry_room_choices(body["rooms"], body.get("map3d")))
    # The create writer does not store chattiness: the update writer writes
    # it in the same step (covered by the delete_location inverse).
    chattiness = body.pop("chattiness", "")
    # Names are not keys: a name the world already has is a second place.
    body["create_new"] = True
    if x is not None:
        _entry = _placement_entry(body, x, z, yaw)
        placement = _check_placement(_entry)
        spacing_info, spacing_warns = _spacing_note(_entry, "", step.ctx.run_id, True)
        placement += spacing_warns
        placement += _bounds_warnings(_place_points(body, x, z, yaw), f'place "{name}"',
                                      step.ctx.run_id)
    else:
        spacing_info, placement = "", []

    step.prepare()
    with world_write_lock:  # re-entrant; the writers take it again
        ids_before = {str(l.get("id")) for l in list_locations()}
        taken = any(l.get("name") == name for l in list_locations())
        step.begin("location")

        def reconcile():
            new = sorted({str(l.get("id")) for l in list_locations()} - ids_before)
            if not new:
                return None
            if len(new) > 1:
                logger.error("world-dev create_location: %d new ids %s", len(new), new)
            return (new[0], {"op": "delete_location", "id": new[0]},
                    get_location_by_id(new[0]))

        with step.writing(reconcile):
            result = create_location_with_extras(body)
            lid = str(((result or {}).get("location") or {}).get("id") or "")
            if not lid or lid in ids_before:
                raise RuntimeError(f"create_location did not create a new place "
                                   f"(got {lid!r})")
            step.attach(lid, {"op": "delete_location", "id": lid})
            if x is not None:
                update_location_position(lid, x, z, yaw)
            if entry_name is not None:
                _write_entry_room_by_name(lid, entry_name, set())
            elif entry_id:
                from app.core.world_ops import update_location_with_extras
                update_location_with_extras(lid, {"entry_room": entry_id})
                if str((get_location_by_id(lid) or {}).get("entry_room") or "") != entry_id:
                    raise RuntimeError(f"entry room {entry_id!r} was not stored")
            if chattiness != "":
                from app.core.world_ops import update_location_with_extras
                update_location_with_extras(lid, {"chattiness": chattiness})
            _verify_extras(lid, data)
            _verify_room_extras(lid, body["rooms"], set())
        after = get_location_by_id(lid) or {}
        line = (f'created location {lid} "{after.get("name") or name}" at {_where(after)}'
                + _open_ground_text(after))
        if seeded:
            line += f" · outline: {SEED_BOUNDARY_M:g} m square (no boundary given)"
        if spacing_info:
            line += f" · {spacing_info}"
        line += _warn_suffix(([f'a place called "{name}" already exists — '
                               f"this is a second one"] if taken else [])
                             + ([wall_note] if wall_note else []) + placement)
        line += completeness.suffix(completeness.location_gaps(after, run_id=step.ctx.run_id))
        step.complete(after, line)
    return line


def _rooms_removed_by(cur: Dict[str, Any], new_rooms: Optional[List[Dict[str, Any]]],
                      new_map3d: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The stored rooms (and corridors) a patch would take away — simulated
    with the corridor sync the writers run (ensure_floor_rooms)."""
    from app.core.map3d_sanitize import _sanitize_map3d
    from app.models.world import GROUND_ROOM_ID, ensure_floor_rooms
    stored = [r for r in cur.get("rooms") or [] if isinstance(r, dict)]
    sim = copy.deepcopy(new_rooms if new_rooms is not None else stored)
    m3 = _sanitize_map3d(new_map3d) if new_map3d is not None else cur.get("map3d")
    ensure_floor_rooms(sim, m3, previous=copy.deepcopy(stored))
    kept = {str(r.get("id") or "") for r in sim if isinstance(r, dict)}
    # The ground comes back with every location write.
    return [r for r in stored
            if str(r.get("id") or "") not in kept and r.get("id") != GROUND_ROOM_ID]


def _room_users(loc_id: str, rooms: List[Dict[str, Any]]) -> List[str]:
    """One text per character standing in, or living in, one of the rooms."""
    from app.models.character import (get_character_config, list_available_characters,
                                      list_character_places)
    ids = {str(r.get("id")): r for r in rooms}
    out: List[str] = []
    if not ids:
        return out
    for name, (lid, room) in list_character_places().items():
        if lid == loc_id and room in ids:
            out.append(f'room "{ids[room].get("name") or room}" ({room}): '
                       f"{name} stands there")
    for name in list_available_characters(include_pooled=True):
        cfg = get_character_config(name) or {}
        room = str(cfg.get("home_room") or "")
        if cfg.get("home_location") == loc_id and room in ids:
            out.append(f'room "{ids[room].get("name") or room}" ({room}): '
                       f"home room of {name}")
    return out


def _merge_rooms(stored_rooms: List[Dict[str, Any]],
                 sent: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The room list to write for a rooms patch. The writer replaces the list
    wholesale and keeps only "items" of a stored room, while the tool lets the
    model send only the whitelisted keys — so a kept room (sent with its id)
    is the stored room with the sent keys laid over it: layout, level,
    activities, items and every other stored key survive. Stored reserved
    rooms (ground, corridors) the model did not send stay as stored; the
    writer's corridor sync still drops a corridor whose storey lost its last
    room."""
    by_id = {str(r.get("id")): r for r in stored_rooms if r.get("id")}
    for room in sent:
        if "image_prompt" in room:
            prompt = room.pop("image_prompt")
            room.setdefault("image_prompt_day", prompt)
    out: List[Dict[str, Any]] = []
    for room in sent:
        old = by_id.get(str(room.get("id") or ""))
        if old is not None:
            merged = copy.deepcopy(old)
            merged.update(copy.deepcopy(room))
            out.append(merged)
        else:
            new = copy.deepcopy(room)
            new.setdefault("image_prompt_night", "")
            out.append(new)
    sent_ids = {str(r.get("id")) for r in out if r.get("id")}
    for room in stored_rooms:
        rid = str(room.get("id") or "")
        if rid.startswith("__") and rid not in sent_ids:
            out.append(copy.deepcopy(room))
    return out


@_tool("update_location", True, "update_location{id, patch}",
       "change fields of a place; rooms = the whole list (keep ids of kept rooms)")
def _update_location(step: _Step, args: Dict[str, Any]) -> str:
    from app.core.world_ops import update_location_with_extras
    from app.models.world import get_location_by_id, world_write_lock
    _only_keys(args, {"id", "patch"}, "update_location")
    lid = _str(args, "id", required=True)
    patch = args.get("patch")
    if not isinstance(patch, dict) or not patch:
        raise ToolRefusal("'patch' must be a non-empty object of location fields")
    patch = _drop_none(patch)
    if not patch:
        raise ToolRefusal("'patch' has only null values — nothing to change")
    if "boundary" in patch:
        raise ToolRefusal(
            "'boundary' is not a place field here — use map3d.boundary: "
            '{"patch": {"map3d": {"boundary": [[x, z], …]}}}'
        )
    patch = _drop_map3d_echo(lid, patch)
    patch = _drop_rooms_echo(lid, patch)
    _check_location_fields(patch, "patch")
    if "name" in patch and not str(patch["name"] or "").strip():
        raise ToolRefusal("'name' must not be empty")
    body = copy.deepcopy(patch)

    # Cheap pre-checks before the backup (a mistyped id or slot on the run's
    # first write must not copy the world); the read under the lock decides.
    pre = get_location_by_id(lid)
    if pre is None:
        raise ToolRefusal(f"no location {lid!r} — use find_locations")
    if "npc_slots" in body:
        pre_rooms = [r for r in pre.get("rooms") or [] if isinstance(r, dict)]
        if body.get("rooms") is not None:
            # Sent rooms with a stored id stay; new rooms have no id yet. A
            # kept room may be sent as {id} alone, so its NAME (for the
            # refusal's list) is the stored one.
            stored_ids = {str(r.get("id") or "") for r in pre_rooms}
            sent_ids = {str(r.get("id") or "") for r in body["rooms"] if isinstance(r, dict)}
            for rid in sorted(sent_ids - stored_ids - {""}):
                # Same wording as the check under the lock: a mistyped room
                # id is named as such, not as a slot room outside the place.
                raise ToolRefusal(f"room id {rid!r} does not exist in {lid} — "
                                  f"omit the id for a new room")
            pre_rooms = [r for r in pre_rooms if str(r.get("id") or "") in sent_ids]
        _check_npc_slots(body["npc_slots"], _slot_room_ids(pre_rooms))
    step.prepare()
    with world_write_lock:
        cur = get_location_by_id(lid)
        if cur is None:
            raise ToolRefusal(f"no location {lid!r} — use find_locations")
        stored_rooms = [r for r in cur.get("rooms") or [] if isinstance(r, dict)]
        sent_rooms: Optional[List[Dict[str, Any]]] = None
        if body.get("rooms") is not None:
            by_id = {str(r.get("id")): r for r in stored_rooms}
            sent_ids = {str(r.get("id")) for r in body["rooms"] if r.get("id")}
            for room in body["rooms"]:
                rid = room.get("id")
                if rid and str(rid) not in by_id:
                    raise ToolRefusal(f"room id {rid!r} does not exist in {lid} — "
                                      f"omit the id for a new room")
                if not rid and not _str(room, "name"):
                    raise ToolRefusal("a new room needs a non-empty 'name'")
                if not rid:
                    same = [r for r in stored_rooms
                            if r.get("name") == room.get("name")
                            and str(r.get("id")) not in sent_ids]
                    if same:
                        raise ToolRefusal(
                            f'room "{room.get("name")}" exists ({same[0].get("id")}) '
                            f"— send its id to keep it")
            sent_rooms = copy.deepcopy(body["rooms"])
            body["rooms"] = _merge_rooms(stored_rooms, body["rooms"])
        if "event_settings" in body:
            # A patch changes the event_settings keys it names; the writer
            # stores the object whole, so the stored keys are laid under it
            # (the sent part was checked by _check_location_fields).
            body["event_settings"] = {**(cur.get("event_settings") or {}),
                                      **body["event_settings"]}
        if "npc_slots" in body:
            _check_npc_slots(body["npc_slots"], _slot_room_ids(
                body["rooms"] if body.get("rooms") is not None else stored_rooms))
        _take_open_ground(body, cur.get("map3d"))
        if body.get("map3d") is not None:
            # A patch changes the map3d keys it names; the writer replaces the
            # whole object, so the stored keys are merged back in.
            sent_m3 = body["map3d"]
            body["map3d"] = {**(cur.get("map3d") or {}), **sent_m3}
            _refuse_boundary_under_gates(sent_m3, cur.get("map3d"))
            _refuse_map3d_dropped(sent_m3, body["map3d"])
        if body.get("rooms") is not None or body.get("map3d") is not None:
            # The undo cannot put characters back into a removed room.
            removed = _rooms_removed_by(cur, body.get("rooms"), body.get("map3d"))
            users = _room_users(lid, removed)
            if users:
                raise ToolRefusal("the patch would remove a room in use — "
                                  + "; ".join(users))
            # A slot's room must stay a stored room of the place (the spawn
            # would put the NPC into a room that no longer exists).
            removed_ids = {str(r.get("id") or ""): r for r in removed}
            slots = (body["npc_slots"] if "npc_slots" in body
                     else cur.get("npc_slots") or [])
            for slot in slots:
                rid = str(slot.get("room") or "") if isinstance(slot, dict) else ""
                if rid and rid in removed_ids:
                    raise ToolRefusal(
                        f'the patch removes room "{removed_ids[rid].get("name") or rid}" '
                        f"({rid}) that NPC slot '{slot.get('role')}' uses — send npc_slots "
                        f'too (with another room, or room "")')
            # The writer keeps a stale entry_room id; never leave it dangling.
            entry_now = str(cur.get("entry_room") or "")
            gone = next((r for r in removed if str(r.get("id") or "") == entry_now), None)
            if entry_now and gone is not None and "entry_room" not in body:
                raise ToolRefusal(
                    f'the patch removes the entry room "{gone.get("name") or entry_now}" '
                    f"({entry_now}) — send entry_room too (\"\" = arrive on the ground)")
        entry_name = None
        if "entry_room" in body:
            # An existing room is sent by its id; one this call adds has no id
            # yet and is stored by name after the write, in this same step.
            rooms_after = body["rooms"] if body.get("rooms") is not None else stored_rooms
            m3_after = body["map3d"] if body.get("map3d") is not None else cur.get("map3d")
            entry_id, entry_name = _resolve_entry_room(
                body["entry_room"],
                _entry_room_choices(rooms_after, m3_after, stored_rooms))
            if entry_name is None:
                body["entry_room"] = entry_id
            else:
                body.pop("entry_room")
        old_ids = {str(r.get("id") or "") for r in stored_rooms}
        before = copy.deepcopy(cur)
        # Until the exact diff is known the inverse restores the whole record,
        # so a crash between the write and the attach is still undone.
        step.begin("location", lid, {"op": "restore_location", "id": lid,
                                     "before": before})

        def reconcile():
            b, w = wu.diff_keys(before, get_location_by_id(lid))
            if not b:
                return None
            return lid, {"op": "restore_location", "id": lid, "before": b}, w

        with step.writing(reconcile):
            update_location_with_extras(lid, body)
            _verify_extras(lid, body)
            if sent_rooms is not None:
                _verify_room_extras(lid, sent_rooms, old_ids)
            if entry_name is not None:
                _write_entry_room_by_name(lid, entry_name, old_ids)
            elif "entry_room" in body:
                stored_entry = str((get_location_by_id(lid) or {}).get("entry_room") or "")
                if stored_entry != body["entry_room"]:
                    raise RuntimeError(f"entry room {body['entry_room']!r} was not "
                                       f"stored (got {stored_entry!r})")
        after = get_location_by_id(lid) or {}
        b, w = wu.diff_keys(before, after)
        step.attach(lid, {"op": "restore_location", "id": lid, "before": b},
                    before=b)
        outline_info, outline_warns = _outline_overlaps(before, after, step.ctx.run_id)
        line = (f'updated location {lid} "{after.get("name") or ""}": '
                + (", ".join(sorted(b)) if b else "no change")
                + (_open_ground_text(after) if "open_ground" in patch else "")
                + (f" · {outline_info}" if outline_info else "")
                + _warn_suffix(outline_warns)
                + completeness.location_suffix(step.ctx.run_id, after))
        step.complete(w, line)
    return line


@_tool("place_location", True, "place_location{id, x, z, yaw?}",
       "move a place on the map (metres; yaw in degrees)")
def _place_location(step: _Step, args: Dict[str, Any]) -> str:
    from app.models.world import (get_location_by_id, update_location_position,
                                  world_write_lock)
    _only_keys(args, {"id", "x", "z", "yaw"}, "place_location")
    lid = _str(args, "id", required=True)
    x, z, yaw = _coord(args, "x", True), _coord(args, "z", True), _num(args, "yaw")
    stored = get_location_by_id(lid)
    if stored is None:  # pre-check before the backup
        raise ToolRefusal(f"no location {lid!r} — use find_locations")
    # A pin that keeps its spot (a turn in place) is not refused for the
    # ground it already stands on.
    kept = (stored.get("pos_x") is not None and stored.get("pos_z") is not None
            and float(stored["pos_x"]) == x and float(stored["pos_z"]) == z)
    _entry = _placement_entry(stored, x, z, yaw if yaw is not None else stored.get("yaw_deg"))
    placement = _check_placement(_entry, exclude_id=lid, pin_kept=kept)
    spacing_info, spacing_warns = _spacing_note(
        _entry, lid, step.ctx.run_id,
        completeness.element_scope(step.ctx.run_id, "location", lid) is None)
    placement += spacing_warns
    placement += _bounds_warnings(
        _place_points(stored, x, z, yaw if yaw is not None else stored.get("yaw_deg")),
        f'place "{stored.get("name") or lid}"', step.ctx.run_id)
    step.prepare()
    with world_write_lock:
        cur = get_location_by_id(lid)
        if cur is None:
            raise ToolRefusal(f"no location {lid!r} — use find_locations")
        before = wu.position_of(cur)
        inverse = {"op": "restore_position", "id": lid, "before": before}
        step.begin("location", lid, inverse)

        def reconcile():
            now = wu.position_of(get_location_by_id(lid))
            return None if now == before else (lid, inverse, now)

        with step.writing(reconcile):
            update_location_position(lid, x, z, yaw)
        after = get_location_by_id(lid) or {}
        # The journal row is begun above, so this call's position write is
        # already part of the location's scope.
        line = (f'placed location {lid} "{after.get("name") or ""}" at {_where(after)}'
                + (f" · {spacing_info}" if spacing_info else "")
                + _warn_suffix(placement)
                + completeness.location_suffix(step.ctx.run_id, after))
        step.complete(wu.position_of(after), line)
    return line
