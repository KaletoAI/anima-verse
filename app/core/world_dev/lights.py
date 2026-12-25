"""World Dev tools: prop lights, lights without a model, and the light budget check."""
from __future__ import annotations

import copy
import math
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core import world_dev_undo as wu
from app.core.log import get_logger
from app.core.world_dev.args import _coord, _is_num, _only_keys, _shown, _str, MAX_COORD_M
from app.core.world_dev.common import (
    _bbox, _bounds_warnings, _corners, _cut, _g, _label, _light_text, _new_id, _refuse_building_prop,
    _resolve_location, _warn_suffix)
from app.core.world_dev.registry import _Step, _tool, ToolRefusal
from app.core.world_dev.room_props import _room_for_prop

logger = get_logger("world_dev_tools")


# ── Lights (Paket 3): prop lights, lights without a model, the budget check ──

#: Most room lights one room (or the ground) carries (map3d_sanitize cap).
def _max_room_lights() -> int:
    from app.core.map3d_sanitize import MAX_ROOM_LIGHTS
    return MAX_ROOM_LIGHTS


def _light_arg(raw: Any, path: str = "light") -> Dict[str, Any]:
    """The STRICT check of a light object (kind, colour, numbers, flicker,
    when) — a value out of range is refused, never clamped."""
    from app.core import light_spec
    try:
        light_spec.check_fields(raw, path=path)
    except ValueError as exc:
        raise ToolRefusal(f"{exc} — read_manual{{lights}}") from None
    return raw


@_tool("set_prop_light", True, "set_prop_light{prop_id, variant?, light|null}",
       "the light a LIBRARY prop gives wherever it stands (one variant; default the "
       "primary one): light {color #rrggbb, intensity?, range_m?, kind? omni|spot, "
       "dir_deg?, pitch_deg?, cone_deg?, flicker?, when?, glow_m?, points?, lamps?} — "
       "null removes it; read_manual{lights} first")
def _set_prop_light(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import props as prop_store
    _only_keys(args, {"prop_id", "variant", "light"}, "set_prop_light")
    pid = _str(args, "prop_id", required=True)
    if "light" not in args:
        raise ToolRefusal("'light' is required — an object, or null to remove the light")
    light = args.get("light")
    if light is not None:
        try:
            prop_store.check_light(light)
        except ValueError as exc:
            raise ToolRefusal(f"{exc} — read_manual{{lights}}") from None
    meta = prop_store.read_sidecar(pid, read_only=True) if pid else {}
    if not meta or prop_store.safe_prop_id(pid) != pid:
        raise ToolRefusal(f"unknown prop {_shown(pid)} — find_props lists the props")
    _refuse_building_prop(meta)
    if meta.get("quest_run"):
        raise ToolRefusal(f"prop {_shown(pid)} belongs to a running quest — find_props "
                          "lists the props")
    count = prop_store.variant_count(pid)
    variant = args.get("variant")
    if variant is None:
        vi = prop_store.primary_variant_index(pid)
        if vi is None:
            raise ToolRefusal(f"prop {_shown(pid)} has no variant to light yet")
    else:
        if isinstance(variant, bool) or not isinstance(variant, int) or not 0 <= variant < count:
            raise ToolRefusal(f"'variant' must be a whole number 0…{max(0, count - 1)} "
                              f"(prop {pid} has {count} variant(s))")
        vi = int(variant)
    want = prop_store.sanitize_light(copy.deepcopy(light)) if light is not None else None
    if wu._norm(prop_store.variant_light(pid, vi)) == wu._norm(want):
        return "nothing to change"
    step.prepare()
    before = prop_store.variant_light(pid, vi)
    if wu._norm(before) == wu._norm(want):
        return "nothing to change"
    inverse = {"op": "restore_prop_light", "prop_id": pid, "variant": vi,
               "before": wu.ABSENT if before is None else before}
    step.begin("prop", pid, inverse)

    def reconcile():
        stored = prop_store.variant_light(pid, vi)
        if wu._norm(stored) == wu._norm(before):
            return None
        return (pid, inverse, stored)

    with step.writing(reconcile):
        if not prop_store.set_variant_light(pid, vi, copy.deepcopy(light)):
            raise ToolRefusal(f"prop {_shown(pid)} or its variant {vi} was removed meanwhile")
    written = prop_store.variant_light(pid, vi)
    line = (f"prop {pid} variant {vi}: "
            + (f"light {_light_text(written)}" if written else "light removed"))
    step.complete(written, line)
    return line


def _light_room(loc: Dict[str, Any], room_arg: str) -> Dict[str, Any]:
    """The carrier of a room light: the ground (``__ground__`` or "ground") or
    a regular room with a floor plan — never a storey corridor."""
    from app.models.world import GROUND_ROOM_ID, is_floor_room
    lid = str(loc.get("id") or "")
    if room_arg in (GROUND_ROOM_ID, "ground"):
        ground = next((r for r in loc.get("rooms") or []
                       if isinstance(r, dict) and r.get("id") == GROUND_ROOM_ID), None)
        if ground is None:
            raise ToolRefusal(f"location {lid} has no ground room yet — update_location "
                              "it once (any field) or place the light in a room")
        return ground
    if is_floor_room(room_arg):
        raise ToolRefusal(f"room {room_arg!r} is a storey corridor — a light goes into a "
                          "regular room or onto the ground (room_id \"__ground__\")")
    room = _room_for_prop(loc, room_arg, tool_name="place_light")
    lay = room.get("layout")
    if not isinstance(lay, dict) or not all(k in lay for k in ("x", "y", "w", "d")):
        raise ToolRefusal(f'room {room.get("id")} "{room.get("name") or ""}" has no floor '
                          "plan — set_room_layout first")
    return room


def _room_light_at(room: Dict[str, Any], at: Any) -> List[float]:
    """``at`` [x, z] in the carrier's metres (room: from its min corner,
    inside w×d; ground: the location frame) — refused, never clamped."""
    from app.models.world import GROUND_ROOM_ID
    if (not isinstance(at, list) or len(at) != 2
            or any(isinstance(v, bool) or not _is_num(v) for v in at)):
        raise ToolRefusal("'at' must be [x, z] in metres")
    ax, az = float(at[0]), float(at[1])
    if room.get("id") == GROUND_ROOM_ID:
        if abs(ax) > MAX_COORD_M or abs(az) > MAX_COORD_M:
            raise ToolRefusal("'at' is far outside any place")
        return [ax, az]
    lay = room.get("layout") or {}
    w, d = float(lay.get("w") or 0), float(lay.get("d") or 0)
    if not (0 <= ax <= w and 0 <= az <= d):
        raise ToolRefusal(f"'at' [{_g(ax)}, {_g(az)}] lies outside room "
                          f"{room.get('id')} (0…{_g(w)} × 0…{_g(d)} m from its min corner)")
    return [ax, az]


def _height_arg(args: Dict[str, Any]) -> Optional[float]:
    from app.core import light_spec
    if args.get("height_m") is None:
        return None
    try:
        return light_spec.check_number("height_m", args["height_m"])
    except ValueError as exc:
        raise ToolRefusal(str(exc)) from None


def _label_arg(args: Dict[str, Any]) -> Optional[str]:
    label = _str(args, "label")
    if label is not None and len(label) > 60:
        raise ToolRefusal("'label' must be at most 60 characters")
    return label


def _write_room_lights(step: _Step, lid: str, room_arg: str,
                       change: Callable[[List[Dict[str, Any]], Dict[str, Any]], str]) -> str:
    """The one write path of a room light: read the place under
    ``world_write_lock``, let ``change`` edit the room's light list (it
    returns the result line), store it, journal restore_room_lights."""
    from app.models.world import get_location_by_id, upsert_location, world_write_lock
    step.prepare()
    with world_write_lock:
        cur = get_location_by_id(lid)
        if cur is None:
            raise ToolRefusal(f"no location {lid!r} — use find_locations")
        cur = copy.deepcopy(cur)
        room = _light_room(cur, room_arg)
        rid = str(room["id"])
        before = wu.room_lights_value(room)
        lights = copy.deepcopy(before) if isinstance(before, list) else []
        line = change(lights, room)
        lay = room.get("layout") if isinstance(room.get("layout"), dict) else {}
        room["layout"] = lay
        if lights:
            lay["lights"] = lights
        else:
            lay.pop("lights", None)
        inverse = {"op": "restore_room_lights", "location_id": lid, "room_id": rid,
                   "before": before}
        step.begin("location", lid, inverse)

        def stored_lights() -> Any:
            loc = get_location_by_id(lid)
            r = next((x for x in (loc or {}).get("rooms") or []
                      if isinstance(x, dict) and x.get("id") == rid), None)
            return wu.ABSENT if r is None else wu.room_lights_value(r)

        def reconcile():
            now = stored_lights()
            return None if wu._norm(now) == wu._norm(before) else (lid, inverse, now)

        with step.writing(reconcile):
            if not upsert_location(cur, sync_world=True):
                raise RuntimeError(f"the lights of room {rid} of {lid} were not stored")
        written = stored_lights()
    step.complete(written, line)
    return line


@_tool("place_light", True,
       "place_light{light, x, z, height_m?, label?} | place_light{light, location_id, "
       "room_id, at:[x,z], height_m?, label?}",
       "a light WITHOUT a model: on the world plane (x, z world metres, height_m above "
       "the ground) or in a room / on a place's ground (room_id \"__ground__\"; at = "
       "metres from the room's min corner, on the ground the place's frame); light as in "
       "set_prop_light without points/lamps — read_manual{lights}")
def _place_light(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import light_spec
    _only_keys(args, {"light", "x", "z", "height_m", "label", "location_id", "room_id",
                      "at"}, "place_light")
    light = _light_arg(args.get("light"))
    height = _height_arg(args)
    label = _label_arg(args)
    if args.get("location_id") is not None or args.get("room_id") is not None:
        if args.get("x") is not None or args.get("z") is not None:
            raise ToolRefusal("a room light takes at:[x,z], not x/z — x/z are for a light "
                              "on the world plane")
        loc = _resolve_location(_str(args, "location_id", required=True))
        lid = str(loc["id"])
        room_arg = _str(args, "room_id", required=True)
        room = _light_room(loc, room_arg)
        _room_light_at(room, args.get("at"))

        def change(lights: List[Dict[str, Any]], room: Dict[str, Any]) -> str:
            from app.core.places_migration import new_place_id
            at = _room_light_at(room, args.get("at"))
            if len(lights) >= _max_room_lights():
                raise ToolRefusal(f"room {room['id']} already carries its limit of "
                                  f"{_max_room_lights()} lights")
            ids = {str(l.get("id") or "") for l in lights}
            new_id = new_place_id()
            while new_id in ids:
                new_id = new_place_id()
            entry = {"id": new_id, "at": at, "height_m": 2.5 if height is None else height,
                     **copy.deepcopy(light)}
            if label:
                entry["label"] = label
            lights.append(entry)
            return (f"placed light {new_id} in room {room['id']} of {lid} at "
                    f"[{_g(at[0])}, {_g(at[1])}] height {_g(entry['height_m'])} m: "
                    f"{_light_text(light_spec.sanitize_fields(light, glow_default=0.0))}")
        return _write_room_lights(step, lid, room_arg, change)
    if args.get("at") is not None:
        raise ToolRefusal("'at' belongs to a room light (with location_id and room_id) — a "
                          "light on the world plane takes x and z")
    from app.models import world_lights as wl
    x = _coord(args, "x", required=True)
    z = _coord(args, "z", required=True)
    if wl.count_world_lights() >= wl.MAX_WORLD_LIGHTS:
        raise ToolRefusal(f"the world already holds its limit of {wl.MAX_WORLD_LIGHTS} "
                          "world lights")
    lid = _new_id("wl", lambda i: wl.get_world_light(i) is not None)
    raw = {"id": lid, "x": x, "z": z, "height_m": 2.5 if height is None else height,
           "label": label or "", "light": copy.deepcopy(light)}
    try:
        entry = wl.sanitize_world_light(raw)
    except ValueError as exc:
        raise ToolRefusal(str(exc)) from None
    warnings = _bounds_warnings([(entry["x"], entry["z"])], f"world light {lid}",
                                step.ctx.run_id)
    inverse = {"op": "delete_world_light", "id": lid}
    step.prepare()
    step.begin("world_light", lid, inverse)

    def reconcile():
        stored = wu.world_light_row(lid)
        return None if stored is None else (lid, inverse, stored)

    with step.writing(reconcile):
        wl.save_world_light(entry)
    written = wu.world_light_row(lid)
    line = (f"placed world light {lid} at ({_g(entry['x'] + 0.0)},{_g(entry['z'] + 0.0)}) "
            f"height {_g(entry['height_m'])} m: {_light_text(entry['light'])}"
            + _warn_suffix(warnings))
    step.complete(written, line)
    return line


def _merge_light(base: Dict[str, Any], patch: Any) -> Dict[str, Any]:
    """A light patch key by key on the stored light; switching to omni drops the
    spot angles the patch does not name again."""
    from app.core import light_spec
    if not isinstance(patch, dict) or not patch:
        raise ToolRefusal("'patch.light' must be a non-empty object of light fields")
    merged = {k: v for k, v in base.items() if k in light_spec.FIELD_KEYS}
    merged.update(patch)
    if merged.get("kind", "omni") != "spot":
        for key in light_spec.SPOT_KEYS:
            if key not in patch:
                merged.pop(key, None)
    return _light_arg(merged, "patch.light")


def _find_room_light(loc: Dict[str, Any], light_id: str
                     ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    for room in loc.get("rooms") or []:
        lay = room.get("layout") if isinstance(room, dict) else None
        for entry in (lay or {}).get("lights") or []:
            if isinstance(entry, dict) and str(entry.get("id") or "") == light_id:
                return room, entry
    return None, None


@_tool("update_light", True,
       "update_light{id, location_id?, patch:{x?, z?, at?, height_m?, label?, light?}}",
       "change a light without a model — world light wl_… by id; a room light needs its "
       "location_id (get_location fields [\"rooms\"] lists them); patch.light changes "
       "only the light fields it names")
def _update_light(step: _Step, args: Dict[str, Any]) -> str:
    from app.core.bulk_edit import GoneError
    _only_keys(args, {"id", "location_id", "patch"}, "update_light")
    ident = _str(args, "id", required=True)
    patch = args.get("patch")
    if not isinstance(patch, dict) or not patch:
        raise ToolRefusal("'patch' must be a non-empty object of x, z, at, height_m, label, "
                          "light")
    _only_keys(patch, {"x", "z", "at", "height_m", "label", "light"}, "patch")
    for key, value in patch.items():
        if value is None:
            raise ToolRefusal(f"'{key}' must not be null — leave it out to keep it "
                              "(delete_light removes a light)")
    height = _height_arg(patch)
    label = _label_arg(patch)
    if args.get("location_id") is not None:
        if "x" in patch or "z" in patch:
            raise ToolRefusal("a room light moves with patch.at, not x/z")
        loc = _resolve_location(_str(args, "location_id", required=True))
        lid = str(loc["id"])
        room, found = _find_room_light(loc, ident)
        if found is None:
            raise ToolRefusal(f"location {lid} has no light {_shown(ident)} — get_location "
                              'fields ["rooms"] lists its room lights')
        if "light" in patch:
            _merge_light(found, patch["light"])
        if "at" in patch:
            _room_light_at(room, patch["at"])
        room_id = str(room["id"])
        changed: List[str] = []

        def change(lights: List[Dict[str, Any]], room: Dict[str, Any]) -> str:
            entry = next((l for l in lights if str(l.get("id") or "") == ident), None)
            if entry is None:
                raise ToolRefusal(f"light {ident} was removed meanwhile")
            if "at" in patch:
                entry["at"] = _room_light_at(room, patch["at"])
                changed.append("at")
            if height is not None:
                entry["height_m"] = height
                changed.append("height_m")
            if label is not None:
                if label:
                    entry["label"] = label
                else:
                    entry.pop("label", None)
                changed.append("label")
            if "light" in patch:
                merged = _merge_light(entry, patch["light"])
                for key in list(entry):
                    if key not in ("id", "at", "height_m", "label"):
                        entry.pop(key)
                entry.update(copy.deepcopy(merged))
                changed.append("light")
            return f"updated light {ident} in room {room['id']} of {lid}: {', '.join(changed)}"
        return _write_room_lights(step, lid, room_id, change)
    if "at" in patch:
        raise ToolRefusal("a world light moves with patch.x / patch.z — at is for a room "
                          "light (give its location_id)")
    from app.models import world_lights as wl
    for key in ("x", "z"):
        _coord(patch, key)

    def build(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if row is None:
            raise ToolRefusal(f"no world light {_shown(ident)} — map_region lists them; a "
                              "room light needs its location_id")
        raw = copy.deepcopy(row)
        for key in ("x", "z"):
            if key in patch:
                raw[key] = patch[key]
        if height is not None:
            raw["height_m"] = height
        if label is not None:
            raw["label"] = label
        if "light" in patch:
            raw["light"] = _merge_light(row.get("light") or {}, patch["light"])
        try:
            return wl.sanitize_world_light(raw)
        except ValueError as exc:
            raise ToolRefusal(str(exc)) from None

    pre = wu.world_light_row(ident)
    if wu._norm(build(pre)) == wu._norm(pre):
        return "nothing to change"
    step.prepare()
    before = wu.world_light_row(ident)
    entry = build(before)
    if wu._norm(entry) == wu._norm(before):
        return "nothing to change"
    inverse = {"op": "restore_world_light", "row": before}
    step.begin("world_light", ident, inverse)

    def reconcile():
        stored = wu.world_light_row(ident)
        if stored is None or wu._norm(stored) == wu._norm(before):
            return None
        return (ident, inverse, stored)

    with step.writing(reconcile):
        try:
            wl.save_world_light(entry, must_exist=True)
        except GoneError:
            raise ToolRefusal(f"world light {_shown(ident)} was removed meanwhile") from None
    written = wu.world_light_row(ident)
    keys = [k for k in ("x", "z", "height_m", "label", "light")
            if wu._norm((before or {}).get(k)) != wu._norm((written or {}).get(k))]
    warnings = (_bounds_warnings([(entry["x"], entry["z"])], f"world light {ident}",
                                 step.ctx.run_id) if ("x" in keys or "z" in keys) else [])
    line = f"updated world light {ident}: {', '.join(keys)}" + _warn_suffix(warnings)
    step.complete(written, line)
    return line


@_tool("delete_light", True, "delete_light{id, location_id?}",
       "remove a light without a model (a world light wl_…, or a room light with its "
       "location_id) — also one from before the run; the discard brings it back")
def _delete_light(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, {"id", "location_id"}, "delete_light")
    ident = _str(args, "id", required=True)
    if args.get("location_id") is not None:
        loc = _resolve_location(_str(args, "location_id", required=True))
        lid = str(loc["id"])
        room, found = _find_room_light(loc, ident)
        if found is None:
            raise ToolRefusal(f"location {lid} has no light {_shown(ident)} — get_location "
                              'fields ["rooms"] lists its room lights')

        def change(lights: List[Dict[str, Any]], room: Dict[str, Any]) -> str:
            keep = [l for l in lights if str(l.get("id") or "") != ident]
            if len(keep) == len(lights):
                raise ToolRefusal(f"light {ident} was removed meanwhile")
            lights[:] = keep
            return f"deleted light {ident} in room {room['id']} of {lid}"
        return _write_room_lights(step, lid, str(room["id"]), change)
    from app.models.world_lights import delete_world_light
    if wu.world_light_row(ident) is None:
        raise ToolRefusal(f"no world light {_shown(ident)} — map_region lists them; a room "
                          "light needs its location_id")
    step.prepare()
    row = wu.world_light_row(ident)
    if row is None:
        raise ToolRefusal(f"world light {ident} does not exist any more")
    inverse = {"op": "recreate_world_light", "row": copy.deepcopy(row)}
    step.begin("world_light", ident, inverse)

    def reconcile():
        return None if wu.world_light_row(ident) is not None else (ident, inverse, None)

    with step.writing(reconcile):
        if not delete_world_light(ident) and wu.world_light_row(ident) is not None:
            raise RuntimeError(f"world light {ident} was not deleted")
    line = f"deleted world light {ident} at ({_g(row['x'] + 0.0)},{_g(row['z'] + 0.0)})"
    step.complete(None, line)
    return line


# ── check_lights: who gets a real light, who only a halo and a pool ──

#: Side of one cell of the budget check, metres.
LIGHT_CELL_M = 10.0
#: The budget an unset world runs on (Paket 3 D1: today's pool of six).
LIGHT_BUDGET_LEGACY = 6
#: Most overloaded cells check_lights lists by name.
MAX_LIGHT_CELL_LINES = 8


def light_sources(box: Tuple[float, float, float, float]) -> List[Dict[str, Any]]:
    """Every light source whose reach touches the world box (x0, z0, x1, z1):
    world lights, world-prop lights, and the prop and model-less lights of
    every place's rooms — one row per LAMP (a light split into lamps counts
    each, Paket 3 D3) with {id, kind, src, x, z, intensity, range_m, when}."""
    from app.core.props import sanitize_light
    from app.core.room_recipe import compose_recipe
    from app.core.scene_recipe import _placement_entry
    from app.core.world_geometry import local_to_world
    from app.models import world_lights as wl
    from app.models import world_props as wp
    from app.models.world import list_locations
    x0, z0, x1, z1 = box
    out: List[Dict[str, Any]] = []

    def add(ident: str, src: str, x: float, z: float, light: Dict[str, Any]) -> None:
        reach = float(light.get("range_m") or 0)
        if x + reach < x0 or x - reach > x1 or z + reach < z0 or z - reach > z1:
            return
        lamps = light.get("lamps")
        n = len(lamps) if isinstance(lamps, list) else (
            int(lamps) if isinstance(lamps, int) and not isinstance(lamps, bool) else 1)
        n = max(1, n)
        for i in range(n):
            out.append({"id": ident + (f"#{i + 1}" if n > 1 else ""), "src": src,
                        "x": x, "z": z, "kind": light.get("kind") or "omni",
                        "intensity": float(light.get("intensity") or 0) / n,
                        "range_m": reach, "when": light.get("when") or "always"})

    for row in wl.payload_rows():
        add(row["id"], "world light", row["x"], row["z"], row["light"])
    for row in wp.payload_rows():
        if row.get("light"):
            add(row["id"], f"world prop {row.get('prop_id')}", row["x"], row["z"], row["light"])
    for loc in list_locations():
        if loc.get("pos_x") is None or loc.get("pos_z") is None:
            continue
        cx, cz = float(loc["pos_x"]), float(loc["pos_z"])
        yaw = float(loc.get("yaw_deg") or 0)
        map3d = loc.get("map3d") if isinstance(loc.get("map3d"), dict) else {}
        rooms = [r for r in loc.get("rooms") or [] if isinstance(r, dict)]
        for room in rooms:
            lay = room.get("layout")
            if not isinstance(lay, dict):
                continue
            if not (lay.get("lights") or lay.get("props")):
                continue
            try:
                recipe = compose_recipe(room, rooms, map3d, read_only=True)
            except Exception:  # noqa: BLE001 — one broken room never stops the check
                logger.exception("check_lights: recipe of %s/%s failed", loc.get("id"),
                                 room.get("id"))
                continue
            if not recipe:
                continue
            for p in recipe.get("placements") or []:
                # The variant this placement shows (the scene's ONE rule);
                # the light's offset inside the mesh is below the cell size.
                entry = _placement_entry(p, len(p.get("variant_tiers") or []))
                light = sanitize_light(entry.get("light"))
                at = p.get("at")
                if not light or not isinstance(at, (list, tuple)) or len(at) != 2:
                    continue
                wx, wz = local_to_world(float(at[0]), float(at[1]), cx, cz, yaw)
                add(f"{loc['id']}/{p.get('id') or p.get('prop_id')}",
                    f"prop {p.get('prop_id')} in {loc['id']}/{room.get('id')}", wx, wz, light)
            for light in recipe.get("lights") or []:
                at = light.get("at") or [0.0, 0.0]
                wx, wz = local_to_world(float(at[0]), float(at[1]), cx, cz, yaw)
                add(f"{loc['id']}/{light.get('id')}", f"room light in {loc['id']}/"
                    f"{room.get('id')}", wx, wz, light)
    return out


def light_cells(sources: List[Dict[str, Any]], box: Tuple[float, float, float, float],
                budget: int) -> List[Dict[str, Any]]:
    """Per 10 m cell of the box: the sources whose reach touches the cell
    (circle against square), ranked like the client ranks them from the cell
    centre (Paket 3 D6: s = I·R² / max(d, 1)², nearest first on a tie) — the
    first ``budget`` are real lights, the rest halo + light pool only."""
    x0, z0, x1, z1 = box
    nx = max(1, int(math.ceil((x1 - x0) / LIGHT_CELL_M)))
    nz = max(1, int(math.ceil((z1 - z0) / LIGHT_CELL_M)))
    cells: List[Dict[str, Any]] = []
    for j in range(nz):
        for i in range(nx):
            cx0, cz0 = x0 + i * LIGHT_CELL_M, z0 + j * LIGHT_CELL_M
            cx1, cz1 = min(x1, cx0 + LIGHT_CELL_M), min(z1, cz0 + LIGHT_CELL_M)
            mx, mz = (cx0 + cx1) / 2, (cz0 + cz1) / 2
            hits = []
            for s in sources:
                dx = max(cx0 - s["x"], 0.0, s["x"] - cx1)
                dz = max(cz0 - s["z"], 0.0, s["z"] - cz1)
                if dx * dx + dz * dz > s["range_m"] ** 2:
                    continue
                d = math.hypot(s["x"] - mx, s["z"] - mz)
                score = s["intensity"] * s["range_m"] ** 2 / max(d, 1.0) ** 2
                hits.append((-score, d, s["id"], s))
            if not hits:
                continue
            hits.sort(key=lambda h: (h[0], h[1], h[2]))
            cells.append({"box": (cx0, cz0, cx1, cz1), "count": len(hits),
                          "real": [h[3] for h in hits[:budget]],
                          "halo": [h[3] for h in hits[budget:]]})
    return cells


def _zone_reaches(zone: Dict[str, Any], box: Tuple[float, float, float, float]) -> bool:
    """Whether a zone, its transition included, applies somewhere in the box."""
    from app.core.world_geometry import polygon_distance, polygon_hits_aabb
    ring = zone["polygon"]
    if polygon_hits_aabb(ring, *box):
        return True
    x0, z0, x1, z1 = box
    # Two outlines that do not meet are nearest at a corner of one of them.
    gaps = [polygon_distance(x, z, ring) for x in (x0, x1) for z in (z0, z1)]
    gaps += [math.hypot(max(x0 - x, 0.0, x - x1), max(z0 - z, 0.0, z - z1)) for x, z in ring]
    return min(gaps) < zone["blend_m"]


def _zone_covers(zone: Dict[str, Any], box: Tuple[float, float, float, float]) -> bool:
    """Whether the box lies wholly inside the zone's outline (on it counts as inside)."""
    from app.core.world_geometry import point_in_polygon, segment_hits_polygon
    ring = zone["polygon"]
    x0, z0, x1, z1 = box
    if not point_in_polygon((x0 + x1) / 2, (z0 + z1) / 2, ring):
        return False
    # The middle is inside, so all of it is unless an edge enters the box. A hair
    # smaller, because an edge may run along the box's own side.
    e = 1e-6
    inner = [(x0 + e, z0 + e), (x1 - e, z0 + e), (x1 - e, z1 - e), (x0 + e, z1 - e)]
    return not any(segment_hits_polygon(*a, *b, inner) for a, b in zip(ring, ring[1:] + ring[:1]))


def _light_budget_at(box: Tuple[float, float, float, float]) -> Tuple[int, str]:
    """The largest light budget that applies in the box, and where it comes from.
    An unset one counts as LIGHT_BUDGET_LEGACY; a set one wins the tie with it.
    Wholly inside one zone the world has no share, so its budget is left out."""
    from app.core import atmosphere
    world = atmosphere.get_settings()
    zones = [zone for zone in atmosphere.get_zones() if _zone_reaches(zone, box)]
    found = [] if any(_zone_covers(zone, box) for zone in zones) else [
        (atmosphere.resolve(world)["light_budget"], "world setting")]
    found += [(atmosphere.resolve_zone(world, zone)["light_budget"], f'zone "{_label(zone["label"], 40)}"')
              for zone in zones]
    budget, source = max(found, key=lambda f: (LIGHT_BUDGET_LEGACY if f[0] is None else f[0], f[0] is not None))
    if budget is None:
        return LIGHT_BUDGET_LEGACY, ("unset: the client keeps today's nearest-six choice "
                                     "and draws no light pools")
    return budget, source


#: Largest box side check_lights takes (cells stay countable).
CHECK_LIGHTS_MAX_SIDE_M = 1000.0


@_tool("check_lights", False, "check_lights{min_x, min_z, max_x, max_z, budget?}",
       "read-only light budget check of a world box: light sources per 10 m cell, the cells "
       "over the budget (the largest light_budget of the world and of the atmosphere zones that "
       "reach the box, without the world's when one zone covers the whole box; unset = 6) and which lights there are "
       "drawn only as halo + light pool; budget 6…32 tries another value")
def _check_lights(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import atmosphere
    _only_keys(args, {"min_x", "min_z", "max_x", "max_z", "budget"}, "check_lights")
    x0, z0 = _coord(args, "min_x", True), _coord(args, "min_z", True)
    x1, z1 = _coord(args, "max_x", True), _coord(args, "max_z", True)
    if x1 <= x0 or z1 <= z0:
        raise ToolRefusal("max_x/max_z must lie above min_x/min_z")
    if x1 - x0 > CHECK_LIGHTS_MAX_SIDE_M or z1 - z0 > CHECK_LIGHTS_MAX_SIDE_M:
        raise ToolRefusal(f"a side of at most {_g(CHECK_LIGHTS_MAX_SIDE_M)} m — check a "
                          "smaller box")
    box = (x0, z0, x1, z1)
    budget, source = args.get("budget"), "tried"
    if budget is not None:
        lo, hi = atmosphere.LIGHT_BUDGET
        if isinstance(budget, bool) or not isinstance(budget, int) or not lo <= budget <= hi:
            raise ToolRefusal(f"'budget' must be a whole number {lo}…{hi}")
    else:
        budget, source = _light_budget_at(box)
    sources = light_sources(box)
    cells = light_cells(sources, box, budget)
    over = [c for c in cells if c["halo"]]
    head = (f"light budget {budget} ({source})"
            f" · {len(sources)} light sources reach the box · {len(cells)} lit cells of "
            f"{_g(LIGHT_CELL_M)} m · {len(over)} over budget")
    lines = [head]
    if cells:
        peak = max(cells, key=lambda c: c["count"])
        lines.append(f"busiest cell {_corners(peak['box'])}: {peak['count']} sources")
    over.sort(key=lambda c: (-c["count"], c["box"]))
    for c in over[:MAX_LIGHT_CELL_LINES]:
        halo = ", ".join(s["id"] for s in c["halo"][:5]) + (
            f" … +{len(c['halo']) - 5}" if len(c["halo"]) > 5 else "")
        lines.append(f"over: cell {_corners(c['box'])} {c['count']} sources — halo + "
                     f"pool only: {halo}")
    if len(over) > MAX_LIGHT_CELL_LINES:
        lines.append(f"… {len(over) - MAX_LIGHT_CELL_LINES} more cells over budget — check a "
                     "smaller box")
    if not over and cells:
        lines.append("every cell fits the budget")
    from app.models.scenery import viaduct_rows
    for row in viaduct_rows():
        lit = [t["id"] for t in row["trains"] if t["lights"]]
        path = _bbox(row["line"])
        if lit and not (path[2] < x0 or path[0] > x1 or path[3] < z0 or path[1] > z1):
            lines.append(f"moving: one light more along {row['id']} while a train of {', '.join(lit)} passes")
    from app.models.scenery import flight_rows
    for row in flight_rows():
        light = row.get("searchlight")
        path = _bbox([(x, z) for x, _y, z in row["line"]])
        reach = light["sweep_m"] + 10 if light else 0
        if light and not (path[2] + reach < x0 or path[0] - reach > x1 or path[3] + reach < z0 or path[1] - reach > z1):
            lines.append(f"moving: {row['count']} light{'s' if row['count'] > 1 else ''} more along {row['id']} (searchlights)")
    if not sources:
        lines.append("no light reaches this box")
    return _cut("\n".join(lines))
