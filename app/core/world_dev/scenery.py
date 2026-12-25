"""World Dev tools: moving scenery that is no prop — viaducts, train lines, flight paths."""
from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core import world_dev_undo as wu
from app.core.log import get_logger
from app.core.world_dev.args import _only_keys, _shown, _str
from app.core.world_dev.common import _building_of, _g, _new_id, _warn_suffix
from app.core.world_dev.lights import _label_arg
from app.core.world_dev.registry import _Step, _tool, ToolRefusal
from app.core.world_dev.world_props import _blocker_warnings

logger = get_logger("world_dev_tools")


# ── Moving scenery that is no prop: viaducts, trains, flight paths (Paket 6 stages 4 and 5) ──

_VIADUCT_FIX = "read_manual{motion}"


def _scenery_checked(kind: str, spec: Any, ident: Optional[str] = None) -> Dict[str, Any]:
    from app.models import scenery
    try:
        return scenery.check(kind, spec, ident)
    except ValueError as exc:
        raise ToolRefusal(f"{exc} — {_VIADUCT_FIX}") from None


def _scenery_row(ident: str, kind: Optional[str] = None) -> Dict[str, Any]:
    from app.models import scenery
    row = wu.scenery_row(ident)
    if row is None or (kind and row["kind"] != kind):
        what = scenery.KINDS[kind][1] if kind else "viaduct, train line or flight path"
        raise ToolRefusal(f"no {what} {_shown(ident)} — map_region lists them")
    return row


def _scenery_text(row: Dict[str, Any]) -> str:
    from app.core import flight, viaduct
    if row["kind"] == "flight_path":
        return flight.describe_flight(row["spec"])
    if row["kind"] == "viaduct":
        return viaduct.describe_viaduct(row["spec"])
    return f"{viaduct.describe_train(row['spec'])} on {row['spec']['viaduct_id']}"


def _viaduct_warnings(vid: str, spec: Dict[str, Any]) -> List[str]:
    """What a new or changed viaduct gets in the way of: doors, gates and
    figures under its pillars, pillars inside a building, houses its deck
    cuts through. Hints: a failure to look costs them, never the step."""
    out = _blocker_warnings(box_prefixes=(f"{vid}:",))
    try:
        out += _viaduct_collisions(spec)
    except Exception:  # noqa: BLE001 — a hint, the write is already journalled
        logger.exception("world-dev: viaduct collision check failed")
    return out


def _viaduct_collisions(spec: Dict[str, Any]) -> List[str]:
    from app.core import building_props, viaduct
    from app.core.heightfield import world_height
    from app.core.world_geometry import (boundary_world_points, is_open_ground, point_in_polygon,
                                         polygon_distance)
    from app.models.world import list_locations
    from app.models.world_props import list_world_props
    pillars, line = viaduct.pillars_of(spec), viaduct.line_of(spec)
    under = viaduct.deck_y(spec) - viaduct.DECK_THICK_M
    steps = max(1, math.ceil(viaduct.length_of(line) / 2.0))
    deck = [viaduct.at_length(line, viaduct.length_of(line) * i / steps)[:2] for i in range(steps + 1)]
    half = float(spec["width_m"]) / 2

    def standing(ring: Any) -> List[int]:
        return [i for i, (x, z, _yaw) in enumerate(pillars) if point_in_polygon(x, z, ring)]
    houses, cut = [], []
    for prop in list_world_props():
        built = _building_of(prop)
        if not built:
            continue
        ring = building_props.world_ring(built["spec"], prop["x"], prop["z"], prop["yaw_deg"])
        if standing(ring):
            houses.append(prop["id"])
        top = world_height(prop["x"], prop["z"]) + building_props.storeys_of(built["spec"]) * building_props.STOREY_M
        if top > under and any(point_in_polygon(x, z, ring) or polygon_distance(x, z, ring) < half for x, z in deck):
            cut.append(f"{prop['id']} ({_g(top)} m)")
    for loc in list_locations():
        if loc.get("pos_x") is None or loc.get("pos_z") is None or is_open_ground(loc):
            continue
        ring = boundary_world_points(loc)
        if ring and standing(ring):
            houses.append(str(loc["id"]))
    out = []
    if houses:
        out.append(f"pillars stand inside {', '.join(houses[:5])}" + (f" and {len(houses) - 5} more" if len(houses) > 5 else "")
                   + " — move them with pillar_offset_m or pillar_spacing_m")
    if cut:
        out.append(f"the deck (underside {_g(under)} m) cuts through {', '.join(cut[:5])}"
                   + (f" and {len(cut) - 5} more" if len(cut) > 5 else ""))
    return out


def _create_scenery(step: _Step, kind: str, spec: Dict[str, Any], label: Optional[str]) -> Dict[str, Any]:
    """Store a new row; the caller completes the step (its line reads the world after the write)."""
    from app.models import scenery
    ident = _new_id(scenery.KINDS[kind][0], lambda i: wu.scenery_row(i) is not None)
    inverse = {"op": "delete_scenery", "id": ident}
    step.prepare()
    step.begin("scenery", ident, inverse)

    def reconcile():
        stored = wu.scenery_row(ident)
        return None if stored is None else (ident, inverse, stored)

    with step.writing(reconcile):
        scenery.save_scenery({"id": ident, "kind": kind, "spec": spec, "label": label or ""})
    return wu.scenery_row(ident)


def _patch_scenery(step: _Step, kind: str, args: Dict[str, Any], keys: Sequence[str],
                   tool: str) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """Merge the sent keys into a stored row; (None, []) when nothing changes."""
    from app.core.bulk_edit import GoneError
    from app.models import scenery
    _only_keys(args, {"id", "label", *keys}, tool)
    ident, label = _str(args, "id", required=True), _label_arg(args)
    if not set(args) - {"id"}:
        raise ToolRefusal(f"nothing to change — {tool} takes {', '.join(keys)}, label")
    patch = {k: copy.deepcopy(args[k]) for k in keys if k in args}

    def build(row: Dict[str, Any]) -> Dict[str, Any]:
        return {**row, "label": row["label"] if label is None else label,
                "spec": _scenery_checked(kind, {**row["spec"], **patch}, ident)}
    pre = _scenery_row(ident, kind)
    if wu._norm(build(pre)) == wu._norm(pre):
        return None, []
    step.prepare()
    before = _scenery_row(ident, kind)
    entry = build(before)
    inverse = {"op": "restore_scenery", "row": before}
    step.begin("scenery", ident, inverse)

    def reconcile():
        stored = wu.scenery_row(ident)
        return None if stored is None or wu._norm(stored) == wu._norm(before) else (ident, inverse, stored)

    with step.writing(reconcile):
        try:
            scenery.save_scenery(entry, must_exist=True)
        except GoneError:
            raise ToolRefusal(f"{ident} was removed meanwhile") from None
    written = wu.scenery_row(ident)
    changed = [k for k in keys if wu._norm(before["spec"].get(k)) != wu._norm(written["spec"].get(k))]
    return written, changed + (["label"] if before["label"] != written["label"] else [])


def _pillar_spots(spec: Dict[str, Any]) -> str:
    from app.core import viaduct
    spots = [f"({_g(x + 0.0)},{_g(z + 0.0)})" for x, z, _yaw in viaduct.pillars_of(spec)]
    return "pillars at " + " ".join(spots[:12]) + (f" … {len(spots) - 12} more" if len(spots) > 12 else "")


@_tool("place_viaduct", True,
       "place_viaduct{path:[[x,z],…], deck_height_m, width_m, pillar_spacing_m, pillar_size_m, track_count?, style?, "
       "pillar_offset_m?, run_out_m?, label?}",
       "an elevated railway over the world: pillars that block walkers, a deck nobody can step on; run_out_m carries both ends "
       "on into the backdrop; trains come with add_train_line; read_manual{motion} first")
def _place_viaduct(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import viaduct
    _only_keys(args, {"label", *viaduct.VIADUCT_KEYS}, "place_viaduct")
    label = _label_arg(args)
    spec = _scenery_checked("viaduct", {k: v for k, v in args.items() if k != "label"})
    row = _create_scenery(step, "viaduct", spec, label)
    line = (f"placed viaduct {row['id']}: {_scenery_text(row)}; {_pillar_spots(spec)}; its trains: "
            f"add_train_line{{viaduct_id: {row['id']}}}" + _warn_suffix(_viaduct_warnings(row["id"], spec)))
    step.complete(row, line)
    return line


@_tool("update_viaduct", True, "update_viaduct{id, …place_viaduct's keys}",
       "change a viaduct: only the keys you send; path replaces the whole line, its trains stay on it")
def _update_viaduct(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import viaduct
    row, changed = _patch_scenery(step, "viaduct", args, viaduct.VIADUCT_KEYS, "update_viaduct")
    if row is None:
        return "nothing to change"
    line = (f"updated viaduct {row['id']} ({', '.join(changed)}): {_scenery_text(row)}; {_pillar_spots(row['spec'])}"
            + _warn_suffix(_viaduct_warnings(row["id"], row["spec"])))
    step.complete(row, line)
    return line


def _train_note(row: Dict[str, Any]) -> str:
    from app.core import viaduct
    spec = row["spec"]
    way = viaduct.length_of(viaduct.line_of(_scenery_row(spec["viaduct_id"])["spec"])) + spec["length_cars"] * viaduct.CAR_M
    return f"; one passage takes {_g(way / spec['speed_mps'])} s"


@_tool("add_train_line", True,
       "add_train_line{viaduct_id, interval_s, length_cars, speed_mps, track?, direction?: forward|back, offset_s?, lights?, "
       "sound?, shake_lights?, color?, label?}",
       "a train that runs over a viaduct on the beat, at the same moment for every player: lit windows, sparks, sound; one line "
       "per track")
def _add_train_line(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import viaduct
    _only_keys(args, {"label", *viaduct.TRAIN_KEYS}, "add_train_line")
    label = _label_arg(args)
    spec = _scenery_checked("train_line", {k: v for k, v in args.items() if k != "label"})
    row = _create_scenery(step, "train_line", spec, label)
    line = f"added train line {row['id']}: {_scenery_text(row)}{_train_note(row)}"
    step.complete(row, line)
    return line


@_tool("update_train_line", True, "update_train_line{id, …add_train_line's keys}",
       "change a train line: only the keys you send")
def _update_train_line(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import viaduct
    row, changed = _patch_scenery(step, "train_line", args, viaduct.TRAIN_KEYS, "update_train_line")
    if row is None:
        return "nothing to change"
    line = f"updated train line {row['id']} ({', '.join(changed)}): {_scenery_text(row)}{_train_note(row)}"
    step.complete(row, line)
    return line


def _flight_warnings(spec: Dict[str, Any]) -> List[str]:
    """Houses and ground the way goes through — hints, never a refusal."""
    try:
        return _flight_collisions(spec)
    except Exception:  # noqa: BLE001 — a hint, the write is already journalled
        logger.exception("world-dev: flight path collision check failed")
        return []


def _flight_collisions(spec: Dict[str, Any]) -> List[str]:
    from app.core import building_props, flight
    from app.core.heightfield import world_height
    from app.core.world_geometry import point_in_polygon
    from app.models.world_props import list_world_props
    way = flight.samples(flight.line_of(spec), 3.0)
    out, cut = [], []
    for prop in list_world_props():
        built = _building_of(prop)
        if not built:
            continue
        ring = building_props.world_ring(built["spec"], prop["x"], prop["z"], prop["yaw_deg"])
        top = world_height(prop["x"], prop["z"]) + building_props.storeys_of(built["spec"]) * building_props.STOREY_M
        if any(y < top and point_in_polygon(x, z, ring) for x, y, z in way):
            cut.append(f"{prop['id']} ({_g(top)} m)")
    if cut:
        out.append(f"the way goes through {', '.join(cut[:5])}" + (f" and {len(cut) - 5} more" if len(cut) > 5 else "") + " — fly higher or around")
    low = next(((x, z) for x, y, z in way if y < world_height(x, z) + 1), None)
    if low:
        out.append(f"the way touches the ground at ({_g(low[0])},{_g(low[1])})")
    return out


@_tool("add_flight_path", True,
       "add_flight_path{kind: drone|police_drone|air_car|blimp, points:[[x,y,z],…] | orbit:{center:[x,z],radius,height}, speed_mps, "
       "count?, route?: loop|back_and_forth|through, lights?, searchlight?: true|{…}, sound?, screen?: prop_id, color?, label?}",
       "vehicles in the air on a fixed way, the same for every player; y / height = metres above the ground; a searchlight sweeps "
       "the ground (one light of the budget each); a blimp carries a screen; read_manual{motion} first")
def _add_flight_path(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import flight
    _only_keys(args, {"label", *flight.FLIGHT_KEYS}, "add_flight_path")
    label = _label_arg(args)
    spec = _scenery_checked("flight_path", {k: v for k, v in args.items() if k != "label"})
    row = _create_scenery(step, "flight_path", spec, label)
    line = f"added flight path {row['id']}: {_scenery_text(row)}" + _warn_suffix(_flight_warnings(spec))
    step.complete(row, line)
    return line


@_tool("update_flight_path", True, "update_flight_path{id, …add_flight_path's keys}",
       "change a flight path: only the keys you send; points replace an orbit and the other way round; searchlight / screen null = none")
def _update_flight_path(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import flight
    args = dict(args)
    # One of the two ways replaces the other, and its route with it.
    for new, old in (("points", "orbit"), ("orbit", "points")):
        if args.get(new) is not None and args.get(old) is None:
            args[old] = None
            stored = wu.scenery_row(str(args.get("id") or ""))
            if stored and stored["kind"] == "flight_path" and stored["spec"][new] is None:
                args.setdefault("route", None)
    row, changed = _patch_scenery(step, "flight_path", args, flight.FLIGHT_KEYS, "update_flight_path")
    if row is None:
        return "nothing to change"
    line = f"updated flight path {row['id']} ({', '.join(changed)}): {_scenery_text(row)}" + _warn_suffix(_flight_warnings(row["spec"]))
    step.complete(row, line)
    return line


@_tool("delete_scenery", True, "delete_scenery{id}",
       "remove a flight path, a train line or a viaduct (its train lines first) — also one from before the run; the discard brings it back")
def _delete_scenery(step: _Step, args: Dict[str, Any]) -> str:
    from app.models import scenery
    _only_keys(args, {"id"}, "delete_scenery")
    ident = _str(args, "id", required=True)
    _scenery_row(ident)
    lines = scenery.lines_of(ident)
    if lines:
        raise ToolRefusal(f"trains still run on {ident} — delete_scenery {', '.join(l['id'] for l in lines)} first")
    step.prepare()
    row = _scenery_row(ident)
    inverse = {"op": "recreate_scenery", "row": copy.deepcopy(row)}
    step.begin("scenery", ident, inverse)

    def reconcile():
        return None if wu.scenery_row(ident) is not None else (ident, inverse, None)

    with step.writing(reconcile):
        if not scenery.delete_scenery(ident) and wu.scenery_row(ident) is not None:
            raise RuntimeError(f"{ident} was not deleted")
    line = f"deleted {scenery.KINDS[row['kind']][1]} {ident}"
    step.complete(None, line)
    return line
