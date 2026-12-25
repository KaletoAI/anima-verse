"""World Dev tools that only read: places, characters, areas, the map region, catalogs, the manual."""
from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional, Tuple

from app.core import world_dev_variant
from app.core.log import get_logger
from app.core.world_dev.args import (
    _bool, _door_prop_ids, _event_categories, _is_num, _item_categories, _LOC_READ_KEYS, _num,
    _only_keys, _open_ground_text, _points, _stat_keys, _str)
from app.core.world_dev.buildings import _building_line, _hull_text, _signs_line
from app.core.world_dev.characters import (
    _address_lines, _body_schema, _body_specs, _field_store, _HOME_PATCH_KEYS, _known_places_line,
    _missing_body_attrs, _secret_lines, _stored_known_ids, _template_fields, character_templates,
    MAX_BODY_SCHEMA_CHARS)
from app.core.world_dev.common import (
    _bbox, _building_of, _cap_lines, _CAP_RESERVE, _corners, _cut, _fmt_box, _g, _kind_text, _label,
    _light_text, _loc_line, _motion_suffix, _placement_entry, _placement_world, _real_rooms,
    _resolve_location, _short, _where, _width, _window_glow_text)
from app.core.world_dev.items import _whole_arg
from app.core.world_dev.overview import _linked_line, _zone_line
from app.core.world_dev.placement import _loaded_skills, _skill_lines
from app.core.world_dev.props import _placed_variant, _signs_text
from app.core.world_dev.registry import (
    _Step, _tool, manual_sections, MAX_RESULT_CHARS, ToolRefusal, VARIANT_SECTION)
from app.core.world_dev.scenery import _scenery_text
from app.core.world_dev.terrain import (
    _area_barrier_inside, _blocking_rows, _INSIDE_ARG, _is_barrier_kind, _RELIEF_KEYS, _shape_text,
    _WATER_KEYS)
from app.core.world_dev.world_props import _box_suffix

logger = get_logger("world_dev_tools")

#: Shared budget of the requested fields of ONE get_character / get_location
#: call (decision D8): fields are returned whole up to it, so the model can
#: read a long text and send it back unchanged.
MAX_FIELD_CHARS = 12000
#: At most this many field names per fields read, each at most
#: MAX_FIELD_KEY_CHARS long: the placeholder lines ("(not set)", "(no such
#: field)", "(not shown — over budget)") are not counted against
#: MAX_FIELD_CHARS, so these two caps bound them instead.
MAX_READ_FIELDS = 30
MAX_FIELD_KEY_CHARS = 80


def _field_text(value: Any) -> str:
    """A field value as the model reads it: strings raw (not JSON-escaped),
    everything else as JSON."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _field_blocks(items: List[Tuple[str, Optional[str], bool]],
                  missing: Optional[Dict[str, str]] = None) -> List[str]:
    """The requested fields, each "<key>:" + newline + its full text, under
    the shared MAX_FIELD_CHARS budget (counted as header + text per field).

    "items" = (key, text or None when unset, is a soul field). The field
    that does not fit is cut to what is left and gets a note; every field
    after it is named as not shown, never dropped silently. "missing" maps
    a key that names no field at all to its placeholder text, so a typo
    never reads like an empty field."""
    out: List[str] = []
    left = MAX_FIELD_CHARS
    over = False
    for key, text, soul in items:
        if missing and key in missing:
            out.append(f"{key}: {missing[key]}")
            continue
        if text is None:
            out.append(f"{key}: (not set)")
            continue
        if over:
            out.append(f"{key}: (not shown — over budget)")
            continue
        head = f"{key}:\n"
        if len(head) + len(text) <= left:
            out.append(head + text)
            left -= len(head) + len(text)
            continue
        n = max(0, left - len(head))
        note = (f"[cut at {n} of {len(text)} characters — ask for this field alone"
                + (f" — do not send it back as soul:{key}" if soul else "") + "]")
        out.append(head + text[:n] + "\n" + note)
        left, over = 0, True
    return out


def _fields_arg(args: Dict[str, Any]) -> Optional[List[str]]:
    fields = args.get("fields")
    if fields is not None and (not isinstance(fields, list)
                               or not all(isinstance(f, str) for f in fields)):
        raise ToolRefusal("'fields' must be a list of field names")
    if fields is not None and len(fields) > MAX_READ_FIELDS:
        raise ToolRefusal(f"at most {MAX_READ_FIELDS} fields per read — "
                          f"{len(fields)} were asked for; split the read")
    for key in fields or []:
        if len(key) > MAX_FIELD_KEY_CHARS:
            raise ToolRefusal(f"field name {key[:40]!r}… is longer than "
                              f"{MAX_FIELD_KEY_CHARS} characters — no field has such a name")
    return fields


@_tool("find_locations", False, "find_locations{query?, near?:[x,z], radius?}",
       "places by name/description and/or distance")
def _find_locations(step: _Step, args: Dict[str, Any]) -> str:
    from app.models.world import list_locations
    _only_keys(args, {"query", "near", "radius"}, "find_locations")
    query = (_str(args, "query") or "").lower()
    near = _points([args["near"]], "near", 1)[0] if args.get("near") is not None else None
    radius = _num(args, "radius")
    hits: List[Tuple[float, Dict[str, Any]]] = []
    for loc in list_locations():
        if query and query not in " ".join(
                (str(loc.get("id") or ""), str(loc.get("name") or ""),
                 str(loc.get("description") or ""))).lower():
            continue
        dist = 0.0
        if near is not None:
            if loc.get("pos_x") is None or loc.get("pos_z") is None:
                continue
            dist = math.hypot(float(loc["pos_x"]) - near[0],
                              float(loc["pos_z"]) - near[1])
            if radius is not None and dist > radius:
                continue
        hits.append((dist, loc))
    if near is not None:
        hits.sort(key=lambda h: h[0])
    if not hits:
        return "no matching locations"
    lines = [_loc_line(loc, f" · {_g(round(d, 1))} m away" if near is not None else "")
             for d, loc in hits]
    return "\n".join(_cap_lines(lines))


@_tool("get_location", False, "get_location{id, fields?:[...]}",
       "one place; rooms as names unless 'rooms' is asked for (rooms can be "
       "sent back unchanged to update_location); asked-for fields come whole "
       "(shared budget of 12000 characters, at most 30 fields)")
def _get_location(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, {"id", "fields"}, "get_location")
    loc = _resolve_location(_str(args, "id", required=True))
    fields = _fields_arg(args)
    if fields:
        out = [f'{loc.get("id")} "{loc.get("name")}"']
        items: List[Tuple[str, Optional[str], bool]] = []
        missing: Dict[str, str] = {}
        for key in dict.fromkeys(fields):  # a key asked for twice is answered once
            value = loc.get(key)
            if key == "open_ground":
                value = bool((loc.get("map3d") or {}).get("open_ground"))
            if key not in loc and key not in _LOC_READ_KEYS:
                # Neither stored nor a location field: a typo, not an
                # empty field.
                missing[key] = ("(no such field — location fields: "
                                + ", ".join(sorted(_LOC_READ_KEYS)) + ")")
            items.append((key, None if value in (None, "") else _field_text(value),
                          False))
        out += _field_blocks(items, missing)
        return "\n".join(out)
    rooms = [f'{r.get("name") or "?"} ({r.get("id")})' for r in _real_rooms(loc)]
    shown = {"id", "name", "description", "rooms", "pos_x", "pos_z", "yaw_deg",
             "indoor", "danger_level"}
    from app.models.rules import block_rules_at, rule_action
    block_rules = [f'{r.get("id")} "{_short(r.get("name"), 40)}" ({rule_action(r)}'
                   + (f', when {_short(r.get("condition"), 60)}' if r.get("condition") else "")
                   + ")" for r in block_rules_at(str(loc.get("id") or ""))]
    other = sorted(k for k, v in loc.items()
                   if k not in shown and v not in (None, "", [], {}))
    out = [
        f'{loc.get("id")} "{loc.get("name")}" {_where(loc)} · {_width(loc)} · '
        f'{loc.get("indoor") or "indoor unset"} · danger {loc.get("danger_level") or 0}' + _open_ground_text(loc),
        f"description: {_short(loc.get('description'), 300) or '(none)'}",
        "rooms: " + (", ".join(rooms) or "(none)"),
        "other fields: " + (", ".join(other) or "(none)"),
    ]
    if block_rules:
        out.append("rules: " + "; ".join(block_rules))
    lights = _location_lights_line(loc)
    if lights:
        out.append(lights)
    hull = _hull_text(loc)
    if hull:
        from app.core import facade_signs
        out.append(hull + _signs_line(loc["map3d"].get("facade_signs")) + "; "
                   + facade_signs.walls_text(facade_signs.location_shell(loc), float(loc.get("yaw_deg") or 0)))
    return _cut("\n".join(out))


def _location_lights_line(loc: Dict[str, Any]) -> str:
    """get_location: the place's lights without a model per room (ids for
    update_light / delete_light) and its lit windows."""
    parts: List[str] = []
    for room in loc.get("rooms") or []:
        lay = room.get("layout") if isinstance(room, dict) else None
        lights = [l for l in (lay or {}).get("lights") or [] if isinstance(l, dict)]
        if not lights:
            continue
        shown = ", ".join(f'{l.get("id")} {l.get("kind") or "omni"} {l.get("color")}'
                          for l in lights[:6])
        parts.append(f'{room.get("id")}: {shown}' + (f" … +{len(lights) - 6}" if len(lights) > 6
                                                    else ""))
    line = ("lights: " + "; ".join(parts)) if parts else ""
    glow = _window_glow_text(str(loc.get("id") or ""))
    if glow:
        line = (line + " · " if line else "") + "windows" + glow
    return line


#: Longest furniture_kits line of list_catalog (cut at whole room types).
_KIT_LINE_CHARS = 500
#: Read budget for ``list_catalog quest_types``: the whole catalog must reach
#: the model in one call; it grows with registered types.
from app.core import quest_context as _quest_context  # noqa: E402
MAX_QUEST_TYPES_CHARS = _quest_context.MAX_CATALOG_CHARS

#: The value lists list_catalog answers (the refusals that list values read
#: the same sources).
CATALOG_NAMES = ("stats", "event_categories", "event_settings", "room_types",
                 "furniture_kits", "surface_kinds", "hull_styles", "door_props",
                 "terrain_kinds", "item_categories", "secret_categories",
                 "quest_types", "quest_roles", "skills")


def _catalog_lines(name: str) -> List[str]:
    if name == "stats":
        return _stat_keys()
    if name == "event_categories":
        from app.core.random_events import CATEGORIES
        return [f"{c} — {_short(CATEGORIES[c].get('description'), 120)}"
                for c in _event_categories()]
    if name == "event_settings":
        from app.core.random_events import default_event_settings
        return ([f"{k} = {json.dumps(v, ensure_ascii=False)}"
                 for k, v in default_event_settings().items()]
                + ["stat_effects = {category: {stat: whole number -100…100}} "
                   "(categories: list_catalog event_categories, stats: list_catalog stats)"])
    if name == "room_types":
        from app.core.furniture_kits import load_room_types
        out = []
        for tid, spec in load_room_types().items():
            roles = list(dict.fromkeys(e.get("role") for e in spec.get("template") or []))
            out.append(f'{tid} "{_label(spec.get("name") or tid, 40)}" roles: '
                       + (", ".join(str(r) for r in roles) or "none"))
        return out
    if name == "furniture_kits":
        from app.core.furniture_kits import catalog
        from app.core.room_furnish import _library
        cat = catalog(library=_library())
        out = []
        for kit in cat.get("kits") or []:
            missing = {t: roles for t, roles in
                       ((cat.get("missing_roles") or {}).get(kit["id"]) or {}).items() if roles}
            head = f'{kit["id"]} "{_label(kit.get("name") or kit["id"], 40)}" · '
            if not missing:
                out.append(head + "complete")
                continue
            # Cut at whole room types, never mid-word: what does not fit is
            # counted, not shown.
            parts = [f"{t}: {', '.join(r)}" for t, r in sorted(missing.items())]
            line = head + f"missing roles in {len(parts)} room type(s): "
            shown = 0
            for part in parts:
                if shown and len(line) + len(part) + 2 > _KIT_LINE_CHARS:
                    break
                line += ("; " if shown else "") + part
                shown += 1
            if shown < len(parts):
                line += f"; … +{len(parts) - shown} more"
            out.append(line)
        return out
    if name == "surface_kinds":
        from app.core.surface_textures import library_kinds
        return sorted(library_kinds())
    if name == "hull_styles":
        from app.core.hull_styles import load_styles
        out = []
        for sid, style in sorted(load_styles().items()):
            forms = "|".join((style.get("roof") or {}).get("forms") or [])
            out.append(f'{sid} "{_label(style.get("name") or sid, 40)}" — '
                       f'{_short(style.get("description"), 120)}'
                       + (f" (roofs: {forms})" if forms else "")
                       + (" (own style of this world)" if style.get("origin") == "world" else ""))
        return out
    if name == "door_props":
        return _door_prop_ids()
    if name == "terrain_kinds":
        from app.core.terrain_types import effective_catalog
        catalog_ = effective_catalog()
        return [_kind_text(k, e, catalog_) for k, e in sorted(catalog_.items())]
    if name == "item_categories":
        return _item_categories()
    if name == "secret_categories":
        from app.models.secrets import SEVERITY_LABELS, VALID_CATEGORIES
        return ([f"category {c}" for c in VALID_CATEGORIES]
                + [f"severity {k} = {v}" for k, v in sorted(SEVERITY_LABELS.items())])
    if name == "quest_types":
        return _quest_context.catalog_lines()
    if name == "quest_roles":
        from app.core.quest_catalog import ROLE_KINDS
        return list(ROLE_KINDS)
    if name == "skills":
        # The capability group (the Skills tab's toggle) a verb belongs to —
        # set_skill takes either id and always switches the whole group.
        from app.plugins.registry import package_of_skill

        def group_of(sid: str) -> str:
            try:
                pkg = package_of_skill(sid)
            except Exception:  # noqa: BLE001 — a listing never fails on it
                return ""
            return str(pkg.id) if pkg is not None and pkg.capability_label else ""

        out = []
        for s in _loaded_skills():
            group = group_of(s.SKILL_ID)
            out.append(f"{s.SKILL_ID} — {_label(getattr(s, 'name', '') or s.SKILL_ID, 60)}"
                       + (f" (group {group})" if group else ""))
        return out
    raise ToolRefusal(f"no catalog {name!r} — catalogs: " + ", ".join(CATALOG_NAMES))


@_tool("list_catalog", False, "list_catalog{name}",
       "value lists: " + ", ".join(CATALOG_NAMES))
def _list_catalog(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, {"name"}, "list_catalog")
    name = _str(args, "name", required=True)
    lines = _catalog_lines(name)
    if not lines:
        return f"{name}: (none)"
    capped = (_cap_lines(lines, budget=MAX_QUEST_TYPES_CHARS, max_lines=len(lines))
              if name == "quest_types" else _cap_lines(lines))
    return "\n".join(capped)


@_tool("map_region", False, "map_region{min_x, min_z, max_x, max_z, polygons?}",
       "terrain/height areas, places, world props, world lights, viaducts, flight paths and atmosphere zones in a box (bboxes; "
       "polygons on request, a polygon too long for the result points to get_area)")
def _map_region(step: _Step, args: Dict[str, Any]) -> str:
    from app.models.heightfield import list_height_areas
    from app.models.terrain import list_areas
    from app.models.world import list_locations
    _only_keys(args, {"min_x", "min_z", "max_x", "max_z", "polygons"}, "map_region")
    x0, z0 = _num(args, "min_x", True), _num(args, "min_z", True)
    x1, z1 = _num(args, "max_x", True), _num(args, "max_z", True)
    if x1 < x0 or z1 < z0:
        raise ToolRefusal("max_x/max_z must not be below min_x/min_z")
    polys = bool(_bool(args, "polygons"))

    def hits(box) -> bool:
        return box is not None and not (box[2] < x0 or box[0] > x1
                                        or box[3] < z0 or box[1] > z1)
    lines: List[str] = []
    used = 0

    def add(line: str, area: Dict[str, Any]) -> None:
        """One area line; with polygons, an outline longer than its own
        ceiling (MAX_REGION_POLY_CHARS) or than the read budget still left
        becomes a pointer to get_area instead of ending the list (decision
        D11): one outline can never use up the list, later areas are listed
        all the same. The outline keeps every stored decimal (_fmt_points),
        so it can be sent back unchanged; only the bbox is rounded."""
        nonlocal used
        if polys:
            poly = area.get("polygon") or []
            text = _fmt_points(poly)
            full = line + " polygon " + text
            if (len(text) <= MAX_REGION_POLY_CHARS
                    and used + len(full) + 1 + _CAP_RESERVE <= MAX_RESULT_CHARS):
                line = full
            else:
                line += (f" polygon: {len(poly)} points — "
                         f'get_area{{"id": "{area["id"]}"}}')
        lines.append(line)
        used += len(line) + 1

    def add_ring(line: str, ring: List[Any]) -> None:
        """A line whose outline no get_area can show: with polygons, whole or not at all."""
        nonlocal used
        if polys:
            text = _fmt_points(ring)
            full = line + " polygon " + text
            if (len(text) <= MAX_REGION_POLY_CHARS
                    and used + len(full) + 1 + _CAP_RESERVE <= MAX_RESULT_CHARS):
                line = full
            else:
                line += " polygon: too long to list here"
        lines.append(line)
        used += len(line) + 1

    from app.core import atmosphere
    from app.core.world_geometry import polygon_hits_aabb
    marks = world_dev_variant.marks()
    for zone in atmosphere.get_zones():
        if polygon_hits_aabb(zone["polygon"], x0, z0, x1, z1):
            add_ring(f"{_zone_line(zone)} {_fmt_box(_bbox(zone['polygon']))}" + marks.of_zone(zone["id"]), zone["polygon"])
    from app.core.terrain_types import effective_catalog
    catalog = effective_catalog()
    for a in list_areas():
        box = _bbox(a.get("polygon"))
        if not hits(box):
            continue
        label = (a.get("meta") or {}).get("label")
        add(f'terrain {a["id"]} {a.get("kind")}'
            + (f' "{_label(label, 40)}"' if label else "")
            + f" {_fmt_box(box)} z_order {a.get('z_order') or 0}"
            + _area_extras(a, catalog) + marks.of("terrain", a["id"]), a)
    from app.core.walk_blockers import get_walk_bounds
    ring = get_walk_bounds()
    wbox = _bbox(ring) if ring else None
    if hits(wbox):
        add_ring(f"walk bounds {len(ring)} points {_fmt_box(wbox)}" + marks.of("walk_bounds", "world"), ring)
    for h in list_height_areas():
        box = _bbox(h.get("polygon"))
        if not hits(box):
            continue
        label = (h.get("meta") or {}).get("label")
        add(f'height {h["id"]}' + (f' "{_label(label, 40)}"' if label else "")
            + f" {_g(h.get('height_m'))} m falloff {_g(h.get('falloff_m'))} m"
            + _shape_text(h.get("meta")) + " " + _fmt_box(box) + marks.of("height", h["id"]), h)
    ground = None
    from app.core import facade_signs
    for loc in list_locations():
        if loc.get("pos_x") is None or loc.get("pos_z") is None:
            continue
        px, pz = float(loc["pos_x"]), float(loc["pos_z"])
        if x0 <= px <= x1 and z0 <= pz <= z1:
            if ground is None:
                ground = _placement_world()
            hull = _hull_text(loc)
            lines.append("place " + _loc_line(loc, _place_extras(loc, ground) + _open_ground_text(loc) + (f" · {hull}" if hull else "")) + marks.of("location", loc["id"]))
            for entry in (loc.get("map3d") or {}).get("facade_signs") or []:
                lines.append(f'sign on {loc["id"]}: {facade_signs.describe(entry)}'
                             + _signs_text(entry["prop_id"], entry.get("variant", 0)) + marks.of("facade_sign", loc["id"], str(entry.get("id") or "")))
    from app.models.world_props import list_world_props
    boxes: Optional[Dict[str, Dict[str, Any]]] = None
    for prop in list_world_props():
        built = _building_of(prop)
        if built:
            from app.core import building_props
            ring = building_props.world_ring(built["spec"], prop["x"], prop["z"], prop["yaw_deg"])
            if hits(_bbox(ring)):
                lines.append(_building_line(prop, ring) + marks.of("world_prop", prop["id"]))
                for entry in (prop.get("building") or {}).get("signs") or []:
                    lines.append(f'sign on {prop["id"]}: {facade_signs.describe(entry)}'
                                 + _signs_text(entry["prop_id"], entry.get("variant", 0)))
            continue
        if x0 <= prop["x"] <= x1 and z0 <= prop["z"] <= z1:
            if boxes is None:
                boxes = {}
                try:
                    from app.core import walk_blockers
                    boxes = {str(b.get("id")): b
                             for b in walk_blockers.snapshot().get("boxes") or []}
                except Exception:  # noqa: BLE001 — the suffix is a hint
                    logger.exception("world-dev: walk-blocker snapshot read failed")
            from app.core.props import variant_light
            vi = _placed_variant(prop)
            plight = variant_light(prop["prop_id"], vi) if vi is not None else None
            lines.append(f'prop {prop["id"]} {prop["prop_id"]} ({_g(prop["x"])},{_g(prop["z"])})'
                         + (f' yaw {_g(prop["yaw_deg"])}' if prop.get("yaw_deg") else "")
                         + (f" v{vi}" if vi is not None else "")
                         + (_signs_text(prop["prop_id"], vi) if vi is not None else "")
                         + (f" · light {_light_text(plight)}" if plight and plight.get("color") else "")
                         + _shelter_suffix(prop) + _motion_suffix(prop)
                         + _box_suffix(boxes.get(prop["id"])) + marks.of("world_prop", prop["id"]))
    from app.models.world_lights import list_world_lights
    for wlight in list_world_lights():
        if x0 <= wlight["x"] <= x1 and z0 <= wlight["z"] <= z1:
            lines.append(f'light {wlight["id"]} ({_g(wlight["x"])},{_g(wlight["z"])}) '
                         f'h {_g(wlight["height_m"])} m {_light_text(wlight.get("light"))}'
                         + (f' "{_label(wlight["label"], 30)}"' if wlight.get("label") else "") + marks.of("world_light", wlight["id"]))
    from app.core import viaduct
    from app.models.scenery import list_scenery
    scenery = list_scenery()
    for row in scenery:
        if row["kind"] != "viaduct" or not hits(_bbox(viaduct.line_of(row["spec"]))):
            continue
        for r in (row, *(t for t in scenery if t["kind"] == "train_line" and t["spec"]["viaduct_id"] == row["id"])):
            lines.append(f"{'viaduct' if r is row else 'train line'} {r['id']}" + (f' "{_label(r["label"], 30)}"' if r["label"] else "")
                         + f" {_scenery_text(r)}" + (f" path {_fmt_points(r['spec']['path'])}" if r is row else "") + marks.of("scenery", r["id"]))
    from app.core import flight
    for row in scenery:
        if row["kind"] == "flight_path" and hits(_bbox([(x, z) for x, _y, z in flight.shape_of(row["spec"])])):
            pts = row["spec"]["points"]
            lines.append(f"flight path {row['id']}" + (f' "{_label(row["label"], 30)}"' if row["label"] else "") + f" {_scenery_text(row)}"
                         + (" points " + " ".join(f"({_g(x)},{_g(y)},{_g(z)})" for x, y, z in pts) if pts else "") + marks.of("scenery", row["id"]))
    if not lines:
        return "nothing in this box"
    weather = atmosphere.resolve(atmosphere.get_settings())["weather"]
    if weather["mode"] != "off":
        lines.insert(0, "weather: " + atmosphere.weather_text(weather) + marks.of_setting(("config", ""), "atmosphere.settings.weather"))
    if marks.problem:
        lines.insert(0, marks.problem)
    return "\n".join(_cap_lines(lines, "use a smaller box"))


def _shelter_suffix(prop: Dict[str, Any]) -> str:
    """" · shelter" (+ where the flag comes from) of a placed world prop that
    keeps the rain off (Paket 4)."""
    from app.core.props import prop_shelter
    own = prop.get("shelter")
    if own is None:
        return " · shelter (library)" if prop_shelter(prop["prop_id"]) else ""
    return " · shelter (own)" if own else " · no shelter (own, library says yes)" if \
        prop_shelter(prop["prop_id"]) else ""


def _area_extras(area: Dict[str, Any],
                 catalog: Optional[Dict[str, Dict[str, Any]]] = None) -> str:
    """" · scatter <n> · along <n> · slots <n> · blocks <n> · barrier" of a
    terrain area — only the parts it has (prop scatters, rows of props along
    its stroke, NPC slots, along rows that block walkers, and with the
    catalog an impassable overlay kind, " inside places" when it applies
    there too)."""
    meta = area.get("meta") if isinstance(area.get("meta"), dict) else {}
    stroke = meta.get("stroke") if isinstance(meta.get("stroke"), dict) else {}
    out = ""
    for word, value in (("scatter", meta.get("scatter")), ("along", stroke.get("along")),
                        ("slots", meta.get("npc_slots"))):
        if isinstance(value, list) and value:
            out += f" · {word} {len(value)}"
    rows = _blocking_rows(area)
    if rows:
        out += f" · blocks {rows}"
    if catalog is not None:
        entry = catalog.get(str(area.get("kind") or ""))
        puddles = ((entry or {}).get("meta") or {}).get("puddles")
        if isinstance(puddles, (int, float)) and not isinstance(puddles, bool) and puddles > 0:
            out += f" · puddles {_g(puddles)}"
        if _is_barrier_kind(entry):
            out += " · barrier" + (" inside places" if _area_barrier_inside(area, entry)[0]
                                   else "")
    return out


def _place_extras(loc: Dict[str, Any],
                  ground: Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]], str]) -> str:
    """" · outline (x0,z0)-(x1,z1) · on <kind>[ (walk: <kind>)]" of a placed
    place: the world bbox of its stored boundary (none for a place without one
    — a pin has no area), the ground kind under its pin and, when an overlay
    over it decides the walking, that kind."""
    from app.core.terrain_query import kind_at
    from app.core.world_geometry import boundary_world_points
    _catalog, areas, default_kind = ground
    entry = _placement_entry(loc, loc["pos_x"], loc["pos_z"], loc.get("yaw_deg"))
    box = None
    if entry["boundary"] is not None:
        box = _bbox(boundary_world_points({"pos_x": entry["pos_x"], "pos_z": entry["pos_z"],
                                           "yaw_deg": entry["yaw_deg"],
                                           "map3d": {"boundary": entry["boundary"]}}))
    kind = kind_at(entry["pos_x"], entry["pos_z"], areas=areas, default_kind=default_kind)
    # The WALK reading (an overlay such as a barrier decides over the ground
    # under it) is named beside the ground when the two differ.
    from app.core.terrain_query import walk_entry_at
    walk, _w = walk_entry_at(entry["pos_x"], entry["pos_z"], areas=areas,
                             catalog=_catalog, default_kind=default_kind)
    return ((f" · outline {_corners(box)}" if box else "") + f" · on {kind}"
            + (f" (walk: {walk})" if walk != kind else ""))


#: Longest outline text one map_region line carries with polygons; a longer
#: one becomes a get_area pointer, so it cannot use up the list (D11).
MAX_REGION_POLY_CHARS = 400

#: Own budget of one get_area result: the stroke line (the recipe) first,
#: then the outline, each cut on a point boundary beyond it. A paged read
#: (points / offset / limit) has the same budget.
MAX_AREA_CHARS = 12000
#: The point lists of an area get_area can page through.
_AREA_PARTS = ("stroke", "polygon")


def _area_more_call(area_id: str, part: str, offset: int) -> str:
    """The get_area call that reads ``part`` on from ``offset``."""
    return (f'get_area{{"id": {json.dumps(area_id, ensure_ascii=False)}, '
            f'"points": "{part}", "offset": {offset}}}')


def _area_cut_line(area_id: str, cuts: List[Tuple[str, int, int]]) -> str:
    """get_area's closing line for the cut lists: per (part, shown, total)
    '<part>: <shown> of <total> points shown; more: <the call reading on
    from <shown>>', parts joined by "; "."""
    return "[cut — " + "; ".join(
        f"{part}: {shown} of {total} points shown; more: "
        + _area_more_call(area_id, part, shown)
        for part, shown, total in cuts) + "]"


def _area_cut_reserve(area_id: str, parts: List[Tuple[str, int]]) -> int:
    """Room kept for the cut line (and its newline): the line built by the
    same formatter with EVERY present part (part, total) cut at shown =
    offset = total — the most digits a real cut line can have — so the
    answer never exceeds MAX_AREA_CHARS, whatever the id length."""
    return len(_area_cut_line(area_id, [(part, total, total) for part, total in parts])) + 1


def _m2(value: Any) -> str:
    """A stored coordinate (2-decimal grid) as written: 2 decimals at most,
    trailing zeros dropped — exact where :g would round a large value."""
    try:
        s = f"{round(float(value), 2):.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return "?"
    return "0" if s == "-0" else s


def _fmt_points(points: Any) -> str:
    """A point list as JSON with every stored decimal kept."""
    return "[" + ",".join(f"[{_m2(p[0])},{_m2(p[1])}]" for p in points or []) + "]"


def _fit_points(prefix: str, points: Any, budget: int) -> Tuple[str, int]:
    """``prefix`` + the point list, whole when it fits ``budget`` characters;
    otherwise as many WHOLE points as fit, closed by ",…]" (not valid JSON,
    so a shortened list cannot be sent back by mistake). Returns the line
    and the number of points shown."""
    pts = list(points or [])
    whole = prefix + _fmt_points(pts)
    if len(whole) <= budget:
        return whole, len(pts)
    parts: List[str] = []
    size = len(prefix) + 1 + 3          # "[" … ",…]" (or "…]" when none fit)
    for p in pts:
        s = f"[{_m2(p[0])},{_m2(p[1])}]"
        add = len(s) + (1 if parts else 0)
        if size + add > budget:
            break
        parts.append(s)
        size += add
    if not parts:
        return prefix + "[…]", 0
    return prefix + "[" + ",".join(parts) + ",…]", len(parts)


#: Longest slots / water / relief line of get_area. The scatter and along
#: lines are never cut: the agent resends the entries it keeps from them
#: (both lists replace whole on update), and the sanitizer caps both lists.
_AREA_INFO_LINE_MAX = 300


def _area_info_lines(meta: Dict[str, Any]) -> List[str]:
    """get_area's lines for what a terrain area carries besides its shape:
    'scatter: <n> entries (<prop id> d=<density> s=<spacing> …; …)',
    'along: <n> rows (<prop id> spacing=<m> offset=<m> side=<side>; …)',
    'slots: <roles>', 'water: <key>=<value> …', 'relief: <key>=<value> …' —
    only the parts it has. The entries are spelled out IN FULL because
    scatter / along replace their WHOLE list on update: the agent resends
    the entries it keeps from this line, so a cut line would silently drop
    the entries past the cut. Only the slots / water / relief lines are cut
    at _AREA_INFO_LINE_MAX characters (get_area has its own budget)."""
    from app.core.props import prop_id_from_model_url

    def fmt(value: Any) -> str:
        if isinstance(value, str):
            return value
        if _is_num(value):
            return _g(value)
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    def entry(e: Any, keys: Tuple[Tuple[str, str], ...]) -> str:
        # EVERY stored key is printed (the common ones under their short
        # name first, the rest under their own name), because the agent
        # resends the entries it keeps from this line: a key left out here
        # would be lost on the next update of the list.
        if not isinstance(e, dict):
            return "?"
        parts = [prop_id_from_model_url(e.get("model")) or "tuft"]
        known = {key for key, _ in keys}
        for key, short in keys:
            if e.get(key) not in (None, ""):
                parts.append(f"{short}={fmt(e[key])}")
        for key in sorted(k for k in e if k != "model" and k not in known):
            if e[key] not in (None, ""):
                parts.append(f"{key}={fmt(e[key])}")
        return " ".join(parts)

    lines: List[str] = []  # scatter / along: never cut
    cut: List[str] = []    # slots / water / relief: at most _AREA_INFO_LINE_MAX
    scatter = meta.get("scatter")
    if isinstance(scatter, list) and scatter:
        keys = (("density_per_100m2", "d"), ("min_spacing_m", "s"), ("place", "place"),
                ("offset_m", "offset"), ("sides", "sides"), ("yaw_mode", "yaw"),
                ("yaw_deg", "yaw_deg"))
        lines.append(f"scatter: {len(scatter)} entries ("
                     + "; ".join(entry(e, keys) for e in scatter) + ")")
    stroke = meta.get("stroke") if isinstance(meta.get("stroke"), dict) else {}
    along = stroke.get("along")
    if isinstance(along, list) and along:
        keys = (("spacing_m", "spacing"), ("offset_m", "offset"), ("side", "side"))
        lines.append(f"along: {len(along)} rows ("
                     + "; ".join(entry(e, keys) for e in along) + ")")
    slots = meta.get("npc_slots")
    if isinstance(slots, list) and slots:
        cut.append("slots: " + ", ".join(str(s.get("role") or "?") if isinstance(s, dict)
                                            else "?" for s in slots))
    for word, keys in (("water", _WATER_KEYS), ("relief", _RELIEF_KEYS)):
        parts = [f"{k}={meta[k] if isinstance(meta[k], str) else _g(meta[k])}"
                 for k in keys if k in meta]
        if parts:
            cut.append(f"{word}: " + " ".join(parts))
    return lines + [_short(x, _AREA_INFO_LINE_MAX) for x in cut]


@_tool("get_area", False, "get_area{id, points?, offset?, limit?}",
       "one terrain or height area whole: its full polygon, and a stroke "
       "area's centre line and width (own budget of 12000 characters); a list "
       "cut there reads on with points \"stroke\"|\"polygon\" + offset (+ limit) "
       "— the cut line names the exact call")
def _get_area(step: _Step, args: Dict[str, Any]) -> str:
    from app.models.heightfield import list_height_areas
    from app.models.terrain import get_area
    _only_keys(args, {"id", "points", "offset", "limit"}, "get_area")
    aid = _str(args, "id", required=True)
    part = _str(args, "points")
    if part is None:
        if any(args.get(k) is not None for k in ("offset", "limit")):
            raise ToolRefusal("get_area: 'offset' and 'limit' page through one point "
                              "list — send them with 'points' (\"stroke\" or \"polygon\")")
    elif part not in _AREA_PARTS:
        raise ToolRefusal("get_area: 'points' must be \"stroke\" or \"polygon\"")
    offset = _whole_arg(args, "offset", 0, 1_000_000, 0, "get_area")
    limit = _whole_arg(args, "limit", 1, 1_000_000, 0, "get_area")
    area = get_area(aid)
    if area is not None:
        meta = area.get("meta") or {}
        label = meta.get("label")
        out = [f'terrain {area["id"]} {area.get("kind")}'
               + (f' "{_label(label, 80)}"' if label else "")
               + f" z_order {area.get('z_order') or 0}"]
    else:
        area = next((h for h in list_height_areas() if h.get("id") == aid), None)
        if area is None:
            raise ToolRefusal(f"no terrain or height area {aid!r} — use map_region")
        meta = area.get("meta") or {}
        label = meta.get("label")
        out = [f'height {area["id"]}' + (f' "{_label(label, 80)}"' if label else "")
               + f" height_m {_g(area.get('height_m'))}"
               + f" falloff_m {_g(area.get('falloff_m'))}" + _shape_text(meta)]
    stroke = meta.get("stroke")
    spts = (stroke.get("points") or []) if isinstance(stroke, dict) else []
    poly = area.get("polygon") or []
    if part is not None:
        if part == "stroke" and not spts:
            raise ToolRefusal(f"area {area['id']} has no stroke")
        return _area_page(area["id"], out[0], part, spts if part == "stroke" else poly,
                          offset, limit)
    # What the area carries besides its shape (scatter, NPC slots, water,
    # relief) closes the answer; those short lines are reserved first, and
    # so is the longest cut line this area can need.
    extra = _area_info_lines(meta) if out[0].startswith("terrain ") else []
    if out[0].startswith("terrain "):
        from app.core.terrain_types import effective_catalog, is_overlay
        kind_entry = effective_catalog().get(str(area.get("kind") or ""))
        if is_overlay(kind_entry):
            inside, own = _area_barrier_inside(area, kind_entry)
            extra.append(f"{'barrier' if _is_barrier_kind(kind_entry) else 'overlay'}: "
                         f"{_INSIDE_ARG}={'true' if inside else 'false'} "
                         f"({'area' if own else 'kind default'})")
    parts = ([("stroke", len(spts))] if spts else []) + [("polygon", len(poly))]
    left = (MAX_AREA_CHARS - _area_cut_reserve(area["id"], parts) - len(out[0])
            - sum(len(x) + 1 for x in extra))
    # The stroke is the authoritative recipe (a stroke area's polygon is
    # derived from it), so it comes first and is budgeted first; the
    # polygon takes what is left. Both cut on a point boundary only.
    cuts: List[Tuple[str, int, int]] = []
    if spts:
        prefix = f"stroke: width_m {_g(stroke.get('width_m'))}"
        for key in ("style", "spacing_m", "amplitude_m"):
            if stroke.get(key) not in (None, ""):
                value = stroke[key]
                prefix += f" {key} {value if isinstance(value, str) else _g(value)}"
        along = stroke.get("along")
        if isinstance(along, list) and along:
            # The rows of props along the line are not part of the stroke an
            # update sends; update_terrain_area carries them over.
            prefix += f" along: {len(along)} rows (kept on update)"
        # The polygon line always follows, so its shortest form (no point
        # shown) is reserved before the stroke takes the rest.
        poly_min = len(f"polygon ({len(poly)} points): […]") + 1
        line, shown = _fit_points(f"{prefix} points ", spts, left - 1 - poly_min)
        out.append(line)
        left -= len(line) + 1
        if shown < len(spts):
            cuts.append(("stroke", shown, len(spts)))
    line, shown = _fit_points(f"polygon ({len(poly)} points): ", poly, left - 1)
    out.append(line)
    if shown < len(poly):
        cuts.append(("polygon", shown, len(poly)))
    out.extend(extra)
    if cuts:
        out.append(_area_cut_line(area["id"], cuts))
    return "\n".join(out)


def _area_page(area_id: str, head: str, part: str, pts: List[Any], offset: int,
               limit: int) -> str:
    """A paged get_area answer: the head line, '<part> points <a>…<b> of <n>:
    [<points>]' for the slice from ``offset`` of at most ``limit`` points
    (0 = no limit) that fits MAX_AREA_CHARS — whole points, closed by ",…]"
    when the budget cut it — then, while points follow, the call reading
    on. The extras lines of the full answer are not repeated."""
    total = len(pts)
    if not total:
        raise ToolRefusal(f"area {area_id} has no {part} points")
    if offset >= total:
        raise ToolRefusal(f"offset {offset} is past the last point "
                          f"({total} points: 0…{total - 1})")
    chunk = pts[offset:offset + limit] if limit else pts[offset:]
    # Both the line prefix and the more line are budgeted at their longest
    # (indices with the most digits), so the real ones always fit.
    more_room = len(f"[more — {_area_more_call(area_id, part, total)}]") + 1
    budget = MAX_AREA_CHARS - len(head) - 1 - more_room
    _, shown = _fit_points(f"{part} points {total - 1}…{total - 1} of {total}: ",
                           chunk, budget)
    if not shown:
        raise ToolRefusal(f"point {offset} of the {part} does not fit one get_area answer")
    last = offset + shown - 1
    body = (_fmt_points(chunk) if shown == len(chunk) else
            "[" + ",".join(f"[{_m2(p[0])},{_m2(p[1])}]" for p in chunk[:shown]) + ",…]")
    out = [head, f"{part} points {offset}…{last} of {total}: {body}"]
    if last + 1 < total:
        out.append(f"[more — {_area_more_call(area_id, part, last + 1)}]")
    return "\n".join(out)


@_tool("find_characters", False, "find_characters{query?, location?, home?}",
       "characters by name, the place they stand in and/or the place they live in")
def _find_characters(step: _Step, args: Dict[str, Any]) -> str:
    from app.models.character import (get_character_config,
                                      list_available_characters,
                                      list_character_places,
                                      no_config_auto_create)
    from app.models.world import get_location_by_id
    _only_keys(args, {"query", "location", "home"}, "find_characters")
    query = (_str(args, "query") or "").lower()
    loc_filter = _str(args, "location")
    loc_id = _resolve_location(loc_filter)["id"] if loc_filter else ""
    home_filter = _str(args, "home")
    home_id = _resolve_location(home_filter)["id"] if home_filter else ""
    places = list_character_places()
    locs: Dict[str, Dict[str, Any]] = {}

    def fmt_place(lid: str, room: str) -> str:
        if lid not in locs:
            locs[lid] = get_location_by_id(lid) or {}
        loc = locs[lid]
        room_name = next((r.get("name") or room for r in loc.get("rooms") or []
                          if isinstance(r, dict) and r.get("id") == room), room)
        return (f'{lid} "{_short(loc.get("name") or lid, 40)}"'
                + (f" / {room_name}" if room else ""))

    lines: List[str] = []
    with no_config_auto_create():
        for name in list_available_characters():
            if query and query not in name.lower():
                continue
            lid, room = places.get(name, ("", ""))
            if loc_id and lid != loc_id:
                continue
            cfg = get_character_config(name) or {}
            hlid = str(cfg.get("home_location") or "")
            hroom = str(cfg.get("home_room") or "")
            if home_id and hlid != home_id:
                continue
            where = fmt_place(lid, room) if lid else "nowhere"
            home_sfx = f" · home {fmt_place(hlid, hroom)}" if hlid else ""
            lines.append(f'"{name}" at {where}{home_sfx}')
    if not lines:
        return "no matching characters"
    return "\n".join(_cap_lines(lines))


def _schedule_for_read(name: str) -> Optional[List[Dict[str, Any]]]:
    """The character's stored daily_schedule in the JSON slot-list shape
    update_character's ``schedule`` takes, or None when empty."""
    from app.models.character import get_character_daily_schedule
    raw_slots = (get_character_daily_schedule(name) or {}).get("slots") or []
    out: List[Dict[str, Any]] = []
    for s in raw_slots:
        if not isinstance(s, dict):
            continue
        hour = s.get("hour")
        if s.get("sleep"):
            out.append({"hour": hour, "sleep": True})
            continue
        slot: Dict[str, Any] = {"hour": hour}
        if s.get("location"):
            slot["location"] = s["location"]
        if s.get("role"):
            slot["role"] = s["role"]
        out.append(slot)
    return out or None


@_tool("get_character", False, "get_character{name, fields?:[...]}",
       "one character; field names unless fields are asked for, asked-for "
       "fields come whole (shared budget of 12000 characters, at most 30 "
       "fields; soul fields as the raw text soul:<field> takes, also readable "
       "under that spelling); "
       "fields [\"body_slots\"] = its body slots with values and allowed values; "
       "[\"addresses\"] = the forms of address of its pairs, both directions; "
       "[\"secrets\"] = the secrets it keeps; "
       "[\"skills\"] = its skills, on/off and whether set or the default")
def _get_character(step: _Step, args: Dict[str, Any]) -> str:
    from app.models.character import (character_row_exists, get_character_config,
                                      get_character_outfits, get_character_profile,
                                      no_config_auto_create)
    _only_keys(args, {"name", "fields"}, "get_character")
    name = _str(args, "name", required=True)
    if not character_row_exists(name):
        raise ToolRefusal(f"no character {name!r} — use find_characters")
    fields = _fields_arg(args)
    prof = get_character_profile(name) or {}
    with no_config_auto_create():
        cfg = get_character_config(name) or {}
    if fields:
        from app.core import soul_writer
        from app.core.linked_characters import soul_owner
        template = str(prof.get("template") or "human-default")
        tfields = _template_fields(template)
        soul_map = {k: str(f["source_file"]) for k, f in tfields.items()
                    if f.get("source_file")}
        out = [f'"{name}"']
        items: List[Tuple[str, Optional[str], bool]] = []
        missing: Dict[str, str] = {}
        schema: List[str] = []
        addresses: List[str] = []
        secret_block: List[str] = []
        skill_block: List[str] = []
        seen: set = set()
        for key in fields:
            if key.startswith("soul:"):
                # The write spelling of a soul field reads the same text
                # (answered under the bare key, the one update_character's
                # "soul:<key>" names).
                bare = key[len("soul:"):]
                if bare not in soul_map:
                    missing[key] = (f"(no such soul field in template {template} — "
                                    "soul fields: "
                                    + (", ".join(sorted(soul_map)) or "none") + ")")
                    items.append((key, None, True))
                    continue
                key = bare
            if key in seen:
                # The same field asked for twice (bare and as soul:<key>)
                # is answered once, not charged to the budget twice.
                continue
            seen.add(key)
            if key == "addresses":
                # Both directions of every pair with a form of address set.
                lines = _address_lines(name)
                addresses = (["forms of address:"] + lines if lines
                             else ["forms of address: none set"])
                continue
            if key == "secrets":
                lines = _secret_lines(name)
                secret_block = (["secrets:"] + lines if lines else ["secrets: none"])
                continue
            if key == "skills":
                lines = _skill_lines(name)
                skill_block = (["skills (id on|off (default|set)):"] + lines if lines
                               else ["skills: none loaded"])
                continue
            if key == "body_slots":
                # The schema of the package-declared slots, not the raw blob:
                # what can be set, to what, and what is set now.
                lines = _body_schema(prof, name)
                schema = (["body slots (slot: attribute=value [allowed]; - = unset):"]
                          + lines if lines else
                          ["body slots: none — the template declares none for this "
                           "character"])
                continue
            if key in soul_map:
                # The raw file — what update_character's soul:<key> writes —
                # not the profile's prepared copy (that one drops the top
                # heading and empty sections).
                rel = soul_map[key]
                raw = soul_writer.read_text(soul_owner(name, rel), rel)
                raw = None if raw is None else raw.rstrip("\n")
                items.append((key, raw or None, True))
                continue
            if key in _HOME_PATCH_KEYS:
                mapped = _HOME_PATCH_KEYS[key]
                if mapped == "daily_schedule":
                    hval: Any = _schedule_for_read(name)
                elif mapped == "known_places":
                    hval = _stored_known_ids(name) or None
                else:
                    hval = cfg.get(mapped)
                items.append((key,
                              None if hval in (None, "", []) else _field_text(hval),
                              False))
                continue
            stats = (prof.get("status_effects")
                     if isinstance(prof.get("status_effects"), dict) else {})
            if key in tfields and _field_store(tfields[key]) == "status":
                # A stat lives in profile.status_effects (where
                # create/update_character write it), not under its own key.
                src = stats if key in stats else None
            else:
                src = prof if key in prof else cfg if key in cfg else None
            if src is None and key not in tfields:
                # Neither a template field nor a stored key: a typo, not an
                # empty field.
                missing[key] = (f'(no such field — describe_template{{"template": '
                                f'{json.dumps(template, ensure_ascii=False)}}} lists them)')
            # A stored None or "" is "nothing there" like an absent key:
            # one spelling, "(not set)".
            value = None if src is None else src[key]
            items.append((key, None if value in (None, "") else _field_text(value),
                          False))
        text = "\n".join(out + _field_blocks(items, missing))
        if schema:
            # The body-slot schema has its own, larger budget.
            block = "\n".join(_cap_lines(schema, "too many slots",
                                          budget=MAX_BODY_SCHEMA_CHARS))
            text += "\n" + block
        if ("body_slots" in seen
                or any(k in tfields and str(tfields[k].get("lead") or "").strip()
                       for k in seen)):
            try:
                from app.core import body_slots
                full_sfx = body_slots.appearance_suffix(name, profile=prof).strip()
                face_sfx = body_slots.appearance_suffix(name, face_only=True,
                                                        profile=prof).strip()
                if full_sfx or face_sfx:
                    if full_sfx and face_sfx and face_sfx != full_sfx:
                        shown = f"{full_sfx}; portrait: {face_sfx}"
                    else:
                        shown = full_sfx or f"portrait: {face_sfx}"
                    text += ("\npackages append to the image prompts "
                             f"(do not repeat in the appearance texts): {shown}")
            except Exception as exc:  # noqa: BLE001 — a reader error must never fail get_character
                logger.warning("WorldDev: appearance_suffix for %s failed: %s", name, exc)
        if addresses:
            text += "\n" + "\n".join(_cap_lines(addresses, "too many pairs"))
        if secret_block:
            text += "\n" + "\n".join(_cap_lines(secret_block, "too many secrets"))
        if skill_block:
            text += "\n" + "\n".join(_cap_lines(skill_block, "too many skills"))
        return text

    def nonempty(d: Dict[str, Any]) -> List[str]:
        return sorted(k for k, v in d.items()
                      if v not in (None, "", [], {}) and not str(k).startswith("_"))
    # status_effects is no writable key: the overview names the template's
    # stats that hold a value instead (read and written under their own key).
    ov_fields = _template_fields(str(prof.get("template") or "human-default"))
    ov_stats = (prof.get("status_effects")
                if isinstance(prof.get("status_effects"), dict) else {})
    stat_keys = sorted(k for k, f in ov_fields.items()
                       if _field_store(f) == "status"
                       and ov_stats.get(k) not in (None, "", [], {}))
    prof_keys = sorted([k for k in nonempty(prof) if k != "status_effects"] + stat_keys)
    out = [
        f'"{name}" at {prof.get("current_location") or "nowhere"}'
        + (f' / {prof.get("current_room")}' if prof.get("current_room") else ""),
        f'home: {cfg.get("home_location") or "(none)"}'
        + (f' / {cfg.get("home_room")}' if cfg.get("home_room") else ""),
        _known_places_line(cfg),
    ]
    linked = _linked_line(name)
    if linked:
        out.append(linked)
    out += [
        "profile fields: " + (", ".join(prof_keys) or "(none)"),
        "config fields: " + (", ".join(nonempty(cfg)) or "(none)"),
    ]
    from app.core.world_dev_apply import _template_has_wardrobe
    if _template_has_wardrobe(str(prof.get("template") or "human-default")):
        names = [str(o.get("name") or "") for o in get_character_outfits(name)]
        out.append("outfits: " + (", ".join(n for n in names if n) or "(none)"))
    else:
        out.append("outfits: (template without outfit system)")
    from app.models.secrets import list_secrets
    n_secrets = len(list_secrets(name))
    if n_secrets:
        out.append(f"secrets: {n_secrets}" + ' — get_character{"fields": ["secrets"]} lists them')
    if _body_specs(prof, name):
        missing = _missing_body_attrs(name)
        out.append("body slots: " + (f"{len(missing)} attribute(s) unset" if missing
                                     else "all set")
                   + ' — get_character{"fields": ["body_slots"]} shows them')
    return _cut("\n".join(out))


@_tool("read_manual", False, "read_manual{section}",
       "one manual section", pinned=True)    # tool_list names them
def _read_manual(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import prompt_templates
    _only_keys(args, {"section"}, "read_manual")
    section = _str(args, "section", required=True)
    path = f"world_dev_free/manual_{section}.md"
    if section not in manual_sections() or not prompt_templates.template_exists(path):
        raise ToolRefusal(f"no manual section {section!r} — sections: "
                          + ", ".join(manual_sections()))
    # A manual section is reference text the model asked for by name; it is
    # the one read the 1500-character result cap does not apply to.
    return render_manual(section)


def render_manual(section: str) -> str:
    """One manual section's text — what `read_manual` returns and what a
    World Dev role pins into its system prompt (`world_dev_roles`). The
    characters section lists the offered templates and which of them take
    outfits, the variants section what is decided as one."""
    from app.core import prompt_templates
    extra = ({"character_templates": character_templates()} if section == "characters"
             else world_dev_variant.manual_values() if section == VARIANT_SECTION else {})
    return prompt_templates.render(f"world_dev_free/manual_{section}.md", **extra)
