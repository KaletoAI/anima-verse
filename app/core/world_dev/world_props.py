"""World Dev tools: free-standing props on the map, walk blockers and shelter."""
from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core import world_dev_undo as wu
from app.core.log import get_logger
from app.core.world_dev.args import _bool, _coord, _num, _only_keys, _refuse_rewritten, _shown, _str
from app.core.world_dev.common import (
    _bounds_warnings, _building_of, _g, _new_id, _placement_entry, _placement_world, _polygon_points,
    _refuse_building_prop, _warn_suffix)
from app.core.world_dev.registry import _Step, _tool, ToolRefusal

logger = get_logger("world_dev_tools")


# ── Walk blockers (Harte Grenzen B5): blocking props, barriers, world edge ──

#: How many obstruction hints one result line carries before "… and n more".
_BLOCKER_WARN_MAX = 5
#: The doorway corridor a new blocker must keep clear: probe points this far
#: outward from an outside door (metres), each at the door's two jambs and
#: centre.
_DOOR_PROBE_M = (0.5, 1.0, 1.5, 2.0)
#: A gate (boundary opening) is probed at its point and this far either side
#: along its normal.
_GATE_PROBE_M = 1.0
#: The figure radius a blocker is grown by for the hints (the walking rule).
_BLOCKER_PROBE_RADIUS_M = 0.3


def _blocker_box(box_id: str) -> Optional[Dict[str, Any]]:
    """The walk-blocker box of one placement / row station as the snapshot
    gives it (None when it does not block). A hint read after the write: a
    failure costs the box suffix, never the step."""
    try:
        from app.core import walk_blockers
        for box in walk_blockers.snapshot().get("boxes") or []:
            if box.get("id") == box_id:
                return box
    except Exception:  # noqa: BLE001 — a hint, the write is already journalled
        logger.exception("world-dev: walk-blocker box read failed")
    return None


def _box_suffix(box: Optional[Dict[str, Any]]) -> str:
    """" · blocks <w>×<d> m" of an effectively blocking placement, else ""."""
    if not box:
        return ""
    return (f" · blocks {_g(2 * float(box['half_w']))}"
            f"×{_g(2 * float(box['half_d']))} m")


def _blocker_warnings(*, box_ids: Sequence[str] = (), box_prefixes: Sequence[str] = (),
                      barrier_ids: Sequence[str] = (), bounds: bool = False) -> List[str]:
    """Hints that a step's NEW walk blockers obstruct a doorway, a gate or a
    figure. Read AFTER the write: the step's blockers are picked out of
    ``walk_blockers.snapshot()`` — boxes by id or id prefix (an along row's
    stations are ``<area_id>:<row>:<ordinal>``), barriers by id, the world
    edge with ``bounds``. A probe point is obstructed when it lies in a
    picked box grown by the figure radius (0.3 m), within 0.3 m of a picked
    barrier polygon, or (with ``bounds``) outside the world edge.

    Probes: the 2 m corridor in front of every outside door of every placed
    place (0.5 / 1 / 1.5 / 2 m outward, each at both jambs and the centre —
    12 points, one hit is enough); every gate (``boundary_openings``) at
    its point and 1 m before and behind it along its normal; every character
    with a metre position. At most five lines, then "… and n more". Hints
    only: a read failure costs the hints, never the step."""
    try:
        return _blocker_warnings_inner(set(box_ids), tuple(box_prefixes),
                                       set(barrier_ids), bounds)
    except Exception:  # noqa: BLE001 — a hint, never a reason to refuse
        logger.exception("world-dev: blocker obstruction check failed")
        return []


def _blocker_warnings_inner(box_ids: set, box_prefixes: Tuple[str, ...],
                            barrier_ids: set, bounds: bool) -> List[str]:
    from app.core import walk_blockers
    from app.core.boundary_entry import opening_world_frames
    from app.core.world_geometry import point_in_polygon, polygon_distance
    from app.models.character import list_character_positions
    from app.models.world import list_locations
    snap = walk_blockers.snapshot()
    boxes = [b for b in snap.get("boxes") or []
             if str(b.get("id") or "") in box_ids
             or any(str(b.get("id") or "").startswith(p) for p in box_prefixes)]
    barriers = [b for b in snap.get("barriers") or []
                if str(b.get("id") or "") in barrier_ids]
    ring = snap.get("walk_bounds") if bounds else None
    if not boxes and not barriers and not ring:
        return []
    rad = _BLOCKER_PROBE_RADIUS_M
    # How far a place's doors and gates can reach from its pin is bounded by
    # its outline and rooms; a place whose whole probe disc stays clear of
    # every picked blocker is skipped BEFORE its door geometry is read (that
    # read composes the place's scene, keyed on the world-prop generation
    # the write just moved).
    discs = [(float(b["x"]), float(b["z"]),
              math.hypot(float(b["half_w"]), float(b["half_d"])) + rad) for b in boxes]

    def near(px: float, pz: float, reach: float) -> bool:
        for bx, bz, br in discs:
            if math.hypot(bx - px, bz - pz) <= reach + br:
                return True
        for b in barriers:
            if polygon_distance(px, pz, b.get("polygon") or []) <= reach + rad:
                return True
        return bool(ring) and (not point_in_polygon(px, pz, ring)
                               or _ring_edge_distance(px, pz, ring) <= reach + rad)

    def hit(x: float, z: float) -> bool:
        for b in boxes:
            if walk_blockers.point_in_box(b, x, z, inflate=rad):
                return True
        for b in barriers:
            if polygon_distance(x, z, b.get("polygon") or []) <= rad + 1e-9:
                return True
        return bool(ring) and not point_in_polygon(x, z, ring)

    # set_walk_bounds asks about the edge alone: its hints name the edge.
    edge_only = bool(ring) and not boxes and not barriers
    subject = "the walk bounds cut off" if edge_only else "it blocks"
    out: List[str] = []
    for loc in list_locations():
        if loc.get("pos_x") is None or loc.get("pos_z") is None:
            continue
        lid = str(loc.get("id") or "")
        name = str(loc.get("name") or "")
        if not near(float(loc["pos_x"]), float(loc["pos_z"]),
                    _place_reach_m(loc) + max(_DOOR_PROBE_M) + _GATE_PROBE_M + 0.5):
            continue
        for door in _place_doors(loc):
            at = door.get("at_world") or []
            nrm = door.get("outward") or []
            if len(at) < 2 or len(nrm) < 2:
                continue
            ax, az, nx, nz = float(at[0]), float(at[1]), float(nrm[0]), float(nrm[1])
            half = float(door.get("width_m") or 0.0) / 2.0
            # The door's own line runs across the outward normal.
            tx, tz = -nz, nx
            if any(hit(ax + nx * d + tx * s, az + nz * d + tz * s)
                   for d in _DOOR_PROBE_M for s in (-half, 0.0, half)):
                out.append(f'{subject} the doorway of {lid} "{name}" '
                           f"at ({_g(ax)},{_g(az)})")
        for gate in opening_world_frames(loc):
            at = gate.get("at_world") or []
            nrm = gate.get("inward") or []
            if len(at) < 2 or len(nrm) < 2:
                continue
            gx, gz, nx, nz = float(at[0]), float(at[1]), float(nrm[0]), float(nrm[1])
            if any(hit(gx + nx * d, gz + nz * d)
                   for d in (-_GATE_PROBE_M, 0.0, _GATE_PROBE_M)):
                out.append(f'{subject} the gate of {lid} "{name}" '
                           f"at ({_g(gx)},{_g(gz)})")
    for pos in list_character_positions():
        if hit(float(pos["x"]), float(pos["z"])):
            out.append(f'character "{pos["name"]}" '
                       + ("stands outside the walk bounds" if edge_only else "stands in it")
                       + f" at ({_g(pos['x'])},{_g(pos['z'])})")
    if len(out) > _BLOCKER_WARN_MAX:
        rest = len(out) - _BLOCKER_WARN_MAX
        out = out[:_BLOCKER_WARN_MAX] + [f"… and {rest} more"]
    return out


def _place_doors(loc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The level-0 outside doors of ONE place (boundary_entry
    .outside_door_frames over its own composed scene) — never through
    worldmap_payload's location block, which recomposes EVERY place once a world-prop
    write has moved its key."""
    from app.core import scene_recipe
    from app.core.boundary_entry import outside_door_frames
    if not any(isinstance(r, dict) and r.get("layout") for r in loc.get("rooms") or []):
        return []
    scene, _key = scene_recipe.compose_uncached(loc, str(loc.get("id") or ""))
    return outside_door_frames(loc, scene)


def _place_reach_m(loc: Dict[str, Any]) -> float:
    """The largest distance from a place's pin to any point of its stored
    outline, building contour or room layouts (local metres, so the place's
    yaw does not change it) — every door and gate lies within it."""
    pts: List[Tuple[float, float]] = []
    reach: List[float] = []
    m3 = loc.get("map3d") if isinstance(loc.get("map3d"), dict) else {}
    for key in ("boundary", "outline"):
        pts += _polygon_points(m3.get(key))
    for room in loc.get("rooms") or []:
        lay = room.get("layout") if isinstance(room, dict) else None
        if not isinstance(lay, dict):
            continue
        try:
            x, y = float(lay.get("x") or 0.0), float(lay.get("y") or 0.0)
            w, d = float(lay.get("w") or 0.0), float(lay.get("d") or 0.0)
        except (TypeError, ValueError):
            continue
        # A room may turn about its corner (room_recipe.room_transform):
        # corner distance plus its diagonal bounds every point of it.
        reach.append(math.hypot(x, y) + math.hypot(w, d))
    if not pts and not reach:
        # No drawn boundary (world_geometry.effective_boundary: no gate) and
        # no rooms (no door): nothing of it can be obstructed.
        return 0.0
    return max([math.hypot(px, pz) for px, pz in pts] + reach)


def _ring_edge_distance(x: float, z: float, ring: Sequence[Sequence[float]]) -> float:
    """Distance from (x, z) to the nearest edge of a closed ring."""
    best = float("inf")
    n = len(ring)
    for i in range(n):
        ax, az = float(ring[i][0]), float(ring[i][1])
        bx, bz = float(ring[(i + 1) % n][0]), float(ring[(i + 1) % n][1])
        dx, dz = bx - ax, bz - az
        length2 = dx * dx + dz * dz
        t = 0.0 if length2 <= 0 else max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / length2))
        best = min(best, math.hypot(x - (ax + t * dx), z - (az + t * dz)))
    return best


#: place_world_prop argument -> the stored world-prop key it becomes.
_WORLD_PROP_ARGS = {"prop_id": "prop_id", "x": "x", "z": "z", "yaw": "yaw_deg",
                    "offset_y": "offset_y", "variant": "variant", "blocks": "blocks",
                    "shelter": "shelter"}


def _room_contains_local(room: Dict[str, Any], lx: float, lz: float) -> bool:
    """Whether location-local point (lx, lz) lies inside a level-0 room
    (rectangle or custom outline, rim inclusive)."""
    from app.core.room_recipe import _rect_outline
    from app.core.world_geometry import _RIM_EPS, polygon_distance, polygon_points
    lay = room.get("layout")
    if not isinstance(lay, dict):
        return False
    if int(lay.get("level") or 0) != 0:
        return False
    try:
        rx = float(lay.get("x") or 0.0)
        ry = float(lay.get("y") or 0.0)
        w = float(lay.get("w") or 0.0)
        d = float(lay.get("d") or 0.0)
    except (TypeError, ValueError):
        return False
    if w <= 0 or d <= 0:
        return False
    raw_outline = polygon_points(lay.get("outline"))
    pts = raw_outline if raw_outline is not None else _rect_outline(w, d)
    local_poly = [(rx + float(p[0]), ry + float(p[1])) for p in pts]
    return polygon_distance(lx, lz, local_poly) <= _RIM_EPS


def _world_prop_warnings(x: float, z: float) -> List[str]:
    """Hints for a world prop at (x, z): impassable ground under it (the
    terrain kind the map reads there) and the outline of a placed place it
    stands in (its stored boundary; a place without one is a pin and has no
    outline to stand in). Distinguishes standing inside a level-0 room from
    standing on open ground within the outline. A read only; a failure costs
    the hints, never the step."""
    from app.core.terrain_query import walk_entry_at
    from app.core.world_geometry import boundary_contains, world_to_local
    from app.models.world import GROUND_ROOM_ID, is_floor_room, list_locations
    out: List[str] = []
    try:
        catalog, areas, default_kind = _placement_world()
        # Who may walk here — an overlay (barrier) decides over the ground.
        kind, entry = walk_entry_at(x, z, areas=areas, catalog=catalog,
                                    default_kind=default_kind)
        if not bool(entry.get("passable", True)):
            out.append(f"it stands on {kind}, which nobody can walk on")
        for loc in list_locations():
            if loc.get("pos_x") is None or loc.get("pos_z") is None:
                continue
            entry = _placement_entry(loc, loc["pos_x"], loc["pos_z"], loc.get("yaw_deg"))
            if entry["boundary"] is None:
                continue
            shape = {"pos_x": entry["pos_x"], "pos_z": entry["pos_z"],
                     "yaw_deg": entry["yaw_deg"], "map3d": {"boundary": entry["boundary"]}}
            if boundary_contains(shape, x, z):
                lx, lz = world_to_local(x, z, entry["pos_x"], entry["pos_z"],
                                        entry["yaw_deg"])
                hit_room = None
                for r in loc.get("rooms") or []:
                    if not isinstance(r, dict):
                        continue
                    rid = str(r.get("id") or "")
                    if rid == GROUND_ROOM_ID or is_floor_room(rid):
                        continue
                    if _room_contains_local(r, lx, lz):
                        hit_room = r
                        break
                if hit_room is not None:
                    out.append(
                        f'it stands inside room {hit_room.get("id")} '
                        f'"{hit_room.get("name") or ""}" of place {loc.get("id")} '
                        f'"{loc.get("name") or ""}" — use place_room_prop '
                        f"(or furnish_rooms) for props inside a room"
                    )
                else:
                    out.append(
                        f'it stands inside the outline of place {loc.get("id")} '
                        f'"{loc.get("name") or ""}" but in none of its rooms — '
                        f"fine for open ground (scatter/along on a terrain area also work there)"
                    )
    except Exception:  # noqa: BLE001 — a hint, never a reason to refuse
        logger.exception("world-dev: ground check of a world prop failed")
    return out


@_tool("place_world_prop", True,
       "place_world_prop{prop_id, x, z, yaw?, offset_y?, variant?, blocks?, shelter?}",
       "stand ONE library prop (3D object from find_props) on open ground (world "
       "metres): outside any place, or on a place's open ground inside its plot but "
       "outside its rooms (a well on a village square) — for a room use place_room_prop; "
       "blocks true/false overrides the library's flag (a blocking prop stops walkers "
       "and NPC routes); shelter true/false overrides the library's rain-shelter flag")
def _place_world_prop(step: _Step, args: Dict[str, Any]) -> str:
    from app.models import world_props as wp
    _only_keys(args, set(_WORLD_PROP_ARGS), "place_world_prop")
    prop_id = _str(args, "prop_id", required=True)
    x = _coord(args, "x", required=True)
    z = _coord(args, "z", required=True)
    yaw = _num(args, "yaw")
    offset = _num(args, "offset_y")
    variant = args.get("variant")
    if variant is not None and (isinstance(variant, bool) or not isinstance(variant, int)
                                or variant < 0):
        raise ToolRefusal("'variant' must be a whole number from 0 (a variant index of the "
                          "prop) — leave it out and the placement picks one")
    blocks = args.get("blocks")
    if blocks is not None and not isinstance(blocks, bool):
        raise ToolRefusal("'blocks' must be true or false — leave it out for the "
                          "library's value")
    shelter = args.get("shelter")
    if shelter is not None and not isinstance(shelter, bool):
        raise ToolRefusal("'shelter' must be true or false — leave it out for the "
                          "library's value")
    if wp.count_world_props() >= wp.MAX_WORLD_PROPS:
        raise ToolRefusal(f"the world already holds its limit of {wp.MAX_WORLD_PROPS} "
                          "world props — no more can be placed")
    from app.core.props import read_sidecar
    _refuse_building_prop(read_sidecar(prop_id, read_only=True))
    if read_sidecar(prop_id, read_only=True).get("quest_run"):
        raise ToolRefusal(f"prop {_shown(prop_id)} belongs to a running quest — find_props lists the props")
    existing = {r["id"] for r in wp.list_world_props()}
    wid = _new_id("wp", lambda i: i in existing)
    raw = {"id": wid, "prop_id": prop_id, "x": x, "z": z,
           "yaw_deg": 0.0 if yaw is None else yaw,
           "offset_y": 0.0 if offset is None else offset, "variant": variant,
           "blocks": blocks, "shelter": shelter}
    try:
        entry = wp.sanitize_world_prop(raw)
    except ValueError as exc:
        raise ToolRefusal(f"{exc} — find_props lists the props") from None
    sent = {k: (prop_id if k == "prop_id" else args[k])
            for k in _WORLD_PROP_ARGS if args.get(k) is not None}
    _refuse_rewritten("place_world_prop", sent,
                      {k: entry[key] for k, key in _WORLD_PROP_ARGS.items()})
    warnings = (_world_prop_warnings(entry["x"], entry["z"])
                + _bounds_warnings([(entry["x"], entry["z"])], f"world prop {wid}",
                                   step.ctx.run_id))
    inverse = {"op": "delete_world_prop", "id": wid}
    step.prepare()
    step.begin("world_prop", wid, inverse)

    def reconcile():
        stored = wu.world_prop_row(wid)
        return None if stored is None else (wid, inverse, stored)

    with step.writing(reconcile):
        wp.save_world_prop(entry)
    written = wu.world_prop_row(wid)
    box = _blocker_box(wid)
    if box:
        warnings += _blocker_warnings(box_ids=[wid])
    # `+ 0.0` turns a -0.0 into 0.0 — the line shows what the row holds.
    line = (f"placed world prop {wid} ({entry['prop_id']}) at "
            f"({_g(entry['x'] + 0.0)},{_g(entry['z'] + 0.0)}) "
            f"yaw {_g(entry['yaw_deg'] + 0.0)}"
            + _box_suffix(box)
            + _warn_suffix(warnings))
    step.complete(written, line)
    return line


#: update_world_prop patch key -> the stored world-prop key it becomes.
_WORLD_PROP_PATCH = {"x": "x", "z": "z", "yaw": "yaw_deg", "offset_y": "offset_y",
                     "variant": "variant", "blocks": "blocks", "shelter": "shelter"}
#: Patch keys whose null means "back to the default" (the formula's variant,
#: the library's blocks flag); every other key refuses a null.
_WORLD_PROP_NULLABLE = ("variant", "blocks", "shelter")


@_tool("update_world_prop", True,
       "update_world_prop{id, patch:{x?, z?, yaw?, offset_y?, variant?, blocks?, shelter?}}",
       "move, turn, lift or re-pick one placed world prop (map_region lists them) and "
       "set whether it blocks walkers or shelters from rain — variant / blocks / shelter "
       "null go back to the default")
def _update_world_prop(step: _Step, args: Dict[str, Any]) -> str:
    from app.core.bulk_edit import GoneError
    from app.models import world_props as wp
    _only_keys(args, {"id", "patch"}, "update_world_prop")
    wid = _str(args, "id", required=True)
    patch = args.get("patch")
    if not isinstance(patch, dict) or not patch:
        raise ToolRefusal("'patch' must be a non-empty object of "
                          + ", ".join(_WORLD_PROP_PATCH))
    _only_keys(patch, set(_WORLD_PROP_PATCH), "patch")
    for key, value in patch.items():
        if value is None and key not in _WORLD_PROP_NULLABLE:
            raise ToolRefusal(f"'{key}' must not be null — leave it out to keep it")
    for key in ("x", "z"):
        _coord(patch, key)
    for key in ("yaw", "offset_y"):
        _num(patch, key)
    variant = patch.get("variant")
    if variant is not None and (isinstance(variant, bool) or not isinstance(variant, int)
                                or variant < 0):
        raise ToolRefusal("'variant' must be a whole number from 0 (a variant index of the "
                          "prop) — null lets the placement pick one")
    for flag in ("blocks", "shelter"):
        if patch.get(flag) is not None and not isinstance(patch[flag], bool):
            raise ToolRefusal(f"'{flag}' must be true or false — null goes back to the "
                              "library's value")
    def build(row: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[str]]:
        """The patched row and the keys it changes — refuses an unknown id,
        a value the sanitizer rejects or would rewrite."""
        if row is None:
            raise ToolRefusal(f"no world prop {_shown(wid)} — map_region lists them")
        if _building_of(row):
            raise ToolRefusal(f"{wid} is a backdrop building — change it with update_building")
        raw = copy.deepcopy(row)
        for key, value in patch.items():
            raw[_WORLD_PROP_PATCH[key]] = value
        try:
            entry = wp.sanitize_world_prop(raw)
        except ValueError as exc:
            raise ToolRefusal(str(exc)) from None
        sent = {k: v for k, v in patch.items() if v is not None}
        _refuse_rewritten("patch", sent,
                          {k: entry[key] for k, key in _WORLD_PROP_PATCH.items()})
        return entry, [key for key in ("x", "z", "yaw_deg", "offset_y", "variant", "blocks",
                                       "shelter")
                       if entry.get(key) != row.get(key)]

    # The cheap pre-read refuses before the backup; after step.prepare() ONE
    # read is the merge base and "before" (a foreign edit during a long
    # backup copy is kept, never overwritten from an older read).
    _entry, changed = build(wu.world_prop_row(wid))
    if not changed:
        return "nothing to change"
    step.prepare()
    before = wu.world_prop_row(wid)
    entry, changed = build(before)
    if not changed:
        return "nothing to change"
    warnings: List[str] = []
    if "x" in changed or "z" in changed:
        warnings += (_world_prop_warnings(entry["x"], entry["z"])
                     + _bounds_warnings([(entry["x"], entry["z"])], f"world prop {wid}",
                                        step.ctx.run_id))
    inverse = {"op": "restore_world_prop", "row": before}
    step.begin("world_prop", wid, inverse)

    def reconcile():
        stored = wu.world_prop_row(wid)
        if stored is None or stored == before:
            return None
        return (wid, inverse, stored)

    with step.writing(reconcile):
        try:
            wp.save_world_prop(entry, must_exist=True)
        except GoneError:
            raise ToolRefusal(f"world prop {_shown(wid)} was removed meanwhile") from None
    written = wu.world_prop_row(wid)
    box = _blocker_box(wid)
    if box:
        warnings += _blocker_warnings(box_ids=[wid])
    line = (f"updated world prop {wid} ({entry['prop_id']}): {', '.join(changed)}"
            + _box_suffix(box) + _warn_suffix(warnings))
    step.complete(written, line)
    return line


@_tool("set_prop_blocking", True, "set_prop_blocking{prop_id, blocks, block_pad_m?}",
       "whether a LIBRARY prop blocks walkers and NPC routes wherever it stands (its "
       "placements without their own blocks follow it); block_pad_m −0.2…0.5 grows or "
       "shrinks the blocked footprint around the mesh")
def _set_prop_blocking(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import props as prop_store
    from app.models import world_props as wp
    _only_keys(args, {"prop_id", "blocks", "block_pad_m"}, "set_prop_blocking")
    pid = _str(args, "prop_id", required=True)
    if "blocks" not in args or args["blocks"] is None:
        raise ToolRefusal("'blocks' is required (true or false)")
    blocks = _bool(args, "blocks")
    pad = _num(args, "block_pad_m")
    if pad is not None:
        if pad < prop_store.BLOCK_PAD_MIN_M or pad > prop_store.BLOCK_PAD_MAX_M:
            raise ToolRefusal(f"'block_pad_m' {_g(pad)} is outside "
                              f"{_g(prop_store.BLOCK_PAD_MIN_M)}…"
                              f"{_g(prop_store.BLOCK_PAD_MAX_M)} m")
        _refuse_rewritten("set_prop_blocking", {"block_pad_m": pad},
                          {"block_pad_m": prop_store.sanitize_block_pad(pad) or 0.0})
    meta = prop_store.read_sidecar(pid, read_only=True) if pid else {}
    if not meta:
        raise ToolRefusal(f"unknown prop {_shown(pid)} — find_props lists the props")
    _refuse_building_prop(meta)
    if meta.get("quest_run"):
        raise ToolRefusal(f"prop {_shown(pid)} belongs to a running quest — find_props "
                          "lists the props")
    def target_of(facts: Dict[str, Any]) -> Dict[str, Any]:
        return {"blocks": blocks,
                "block_pad_m": facts.get("block_pad_m") if pad is None
                else (prop_store.sanitize_block_pad(pad) or 0.0)}

    pre = prop_store.prop_block_facts(pid)
    if target_of(pre) == pre:
        return "nothing to change"
    # Read again after the backup: that one read is "before" and the base a
    # pad left out is kept from.
    step.prepare()
    before = prop_store.prop_block_facts(pid)
    if not before:
        raise ToolRefusal(f"unknown prop {_shown(pid)} — it was removed meanwhile")
    target = target_of(before)
    if target == before:
        return "nothing to change"
    inverse = {"op": "restore_prop_blocking", "prop_id": pid, "before": before}
    step.begin("prop", pid, inverse)

    def reconcile():
        stored = prop_store.prop_block_facts(pid)
        return None if stored == before else (pid, inverse, stored)

    with step.writing(reconcile):
        prop_store.update_prop(pid, dict(target))
    written = prop_store.prop_block_facts(pid)
    followers = [r["id"] for r in wp.list_world_props()
                 if r.get("prop_id") == pid and r.get("blocks") is None]
    warnings = _blocker_warnings(box_ids=followers) if written.get("blocks") else []
    line = (f"prop {pid}: blocks {'yes' if written.get('blocks') else 'no'}, "
            f"pad {_g(written.get('block_pad_m') or 0.0)} m — {len(followers)} placed "
            f"world props follow it" + _warn_suffix(warnings))
    step.complete(written, line)
    return line


@_tool("set_prop_shelter", True, "set_prop_shelter{prop_id, shelter}",
       "whether a LIBRARY prop keeps the rain off (an awning, a canopy, a bridge, a "
       "viaduct): no drops fall under its footprint and the ground there stays drier, "
       "wherever it stands; world placements without their own shelter follow it")
def _set_prop_shelter(step: _Step, args: Dict[str, Any]) -> str:
    """The library prop's ``shelter`` flag (Paket 4), journaled with a
    restore_prop_shelter inverse. A placement's own value (place_world_prop /
    update_world_prop ``shelter``) wins over it."""
    from app.core import props as prop_store
    from app.models import world_props as wp
    _only_keys(args, {"prop_id", "shelter"}, "set_prop_shelter")
    pid = _str(args, "prop_id", required=True)
    if "shelter" not in args or args["shelter"] is None:
        raise ToolRefusal("'shelter' is required (true or false)")
    shelter = _bool(args, "shelter")
    meta = prop_store.read_sidecar(pid, read_only=True) if pid else {}
    if not meta:
        raise ToolRefusal(f"unknown prop {_shown(pid)} — find_props lists the props")
    _refuse_building_prop(meta)
    if meta.get("quest_run"):
        raise ToolRefusal(f"prop {_shown(pid)} belongs to a running quest — find_props "
                          "lists the props")
    if prop_store.prop_shelter(pid) == shelter:
        return "nothing to change"
    step.prepare()
    before = prop_store.prop_shelter(pid)
    if before is None:
        raise ToolRefusal(f"unknown prop {_shown(pid)} — it was removed meanwhile")
    if before == shelter:
        return "nothing to change"
    inverse = {"op": "restore_prop_shelter", "prop_id": pid, "before": before}
    step.begin("prop", pid, inverse)

    def reconcile():
        stored = prop_store.prop_shelter(pid)
        return None if stored == before else (pid, inverse, {"shelter": stored})

    with step.writing(reconcile):
        prop_store.update_prop(pid, {prop_store.SHELTER_KEY: shelter})
    written = prop_store.prop_shelter(pid)
    followers = [r["id"] for r in wp.list_world_props()
                 if r.get("prop_id") == pid and r.get("shelter") is None]
    line = (f"prop {pid}: rain shelter {'yes' if written else 'no'} — "
            f"{len(followers)} placed world props follow it; placed in places it "
            f"{'keeps' if written else 'no longer keeps'} the rain off as well")
    step.complete({"shelter": written}, line)
    return line
