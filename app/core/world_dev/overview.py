"""World Dev tools: the world overview, build and walk bounds, atmosphere, zones, the far backdrop, the enclosure check."""
from __future__ import annotations

import copy
import secrets
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core import world_dev_runs as wr
from app.core import world_dev_variant
from app.core.world_dev.args import (
    _bool, _coord, _is_num, _num, _only_keys, _points, _refuse_rewritten, _shown, _str, _whole_in)
from app.core.world_dev.buildings import _buildings_line
from app.core.world_dev.common import (
    _area_reader, _BOX_KEYS, _box_text, _cap_lines, _cut, _g, _kind_text, _label, _place_points,
    _polygon_points, _run_bounds, _short, _warn_suffix, _where)
from app.core.world_dev.registry import _Step, _tool, ToolRefusal
from app.core.world_dev.scenery import _scenery_text
from app.core.world_dev.world_props import _blocker_warnings, _ring_edge_distance

#: The world_overview setup line's cut; the full text is in the system prompt.
SETUP_LINE_CHARS = 200


def _setup_line(text: str) -> str:
    """The setup line, cut at SETUP_LINE_CHARS; a cut line points at the
    system prompt, which carries the whole setup text."""
    whole = " ".join(str(text or "").split())
    if not whole:
        return "setup: (none)"
    if len(whole) <= SETUP_LINE_CHARS:
        return f"setup: {whole}"
    return (f"setup: {whole[:SETUP_LINE_CHARS - 1].rstrip()} … "
            "(full text in your instructions)")


def _calendar_line() -> str:
    """The world calendar (seasons, year label, week days) and the current
    game time — read only; the calendar is not the builder's to change."""
    from app.core.game_time import get_calendar
    from app.core.timeutils import game_time
    cal = get_calendar()
    seasons = ", ".join(f'{s.key} "{s.name}" {s.days} d' for s in cal.seasons)
    week = ", ".join(cal.week_days) or "none"
    return (f"calendar: {len(cal.seasons)} seasons — {seasons}; "
            f'year label "{cal.year_label}"; week days: {week}; '
            f'now {game_time().label("en")}')


def _content_language_line(roster: List[str]) -> str:
    """The content-language rule plus the languages characters speak — the
    RAW stored profile key (get_character_language answers a default for
    an unset key, which would invent a language nobody chose). The roster
    is every character row, out-of-world ones included — the same roster
    the counts line counts."""
    from app.models.character import get_character_profile
    counts: Dict[str, int] = {}
    for name in roster:
        lang = str((get_character_profile(name) or {}).get("language") or "").strip()
        if lang:
            counts[lang] = counts.get(lang, 0) + 1
    line = "content language: the language of your task text"
    if counts:
        line += "; characters speak " + ", ".join(
            f"{lang} ×{n}" for lang, n in sorted(counts.items(),
                                                 key=lambda kv: (-kv[1], kv[0])))
    return line


def _linked_line(name: str) -> Optional[str]:
    """One line on a linked family (one mind in several bodies), or None
    for an unlinked character."""
    from app.core.linked_characters import bodies_of, leader_of
    from app.models.character import get_character_status, is_out_of_world
    leader = leader_of(name)
    if leader:
        status = get_character_status(name)
        return (f"linked: body of {leader} "
                f"({status if is_out_of_world(status) else 'in the world'})")
    bodies = bodies_of(name)
    if not bodies:
        return None
    family = [name] + bodies
    out = {m: is_out_of_world(get_character_status(m)) for m in family}
    # ONE predicate for both: the present member is the first one NOT out of
    # the world (present_member() only means "not dormant" — a pooled member
    # would be in the world and in the outside list at once).
    present = next((m for m in family if not out[m]), None)

    def who(member: str) -> str:
        # The card is the leader's own: it is "this character", not a name.
        return "this character" if member == name else member

    outside = [who(m) for m in family if out[m]]
    if not present:
        where = "all of them stand outside the world"
    elif not outside:
        where = f"{who(present)} is in the world"
    else:
        listed = (outside[0] if len(outside) == 1
                  else ", ".join(outside[:-1]) + " and " + outside[-1])
        verb = "stands" if len(outside) == 1 else "stand"
        where = f"{listed} {verb} outside the world while {who(present)} is in it"
    return f"linked: leads {', '.join(bodies)} ({where})"


@_tool("world_overview", False, "world_overview{}",
       "world setup, compass, calendar, content language, built extent, build bounds, "
       "terrain kinds, counts, places")
def _world_overview(step: _Step, args: Dict[str, Any]) -> str:
    from app.core.atmosphere import get_zones
    from app.core.terrain_types import effective_catalog
    from app.models.character import list_available_characters
    from app.models.heightfield import list_height_areas
    from app.models.terrain import list_areas
    from app.models.world import list_locations
    from app.models.world_setup import get_world_setup_text
    _only_keys(args, set(), "world_overview")
    locs = list_locations()
    placed = [l for l in locs if l.get("pos_x") is not None and l.get("pos_z") is not None]
    # Every character row (pooled + dormant too): the language line and the
    # counts line read the same roster, the counts line names how many of
    # them stand outside the world.
    roster = list_available_characters(include_pooled=True)
    outside = len(roster) - len(list_available_characters())
    extent = _built_extent()
    build = _run_bounds(step.ctx.run_id)
    catalog = effective_catalog()
    kinds = [_kind_text(kind, entry, catalog) for kind, entry in sorted(catalog.items())]
    from app.core import walk_blockers
    from app.models.world_props import list_world_props
    snap = walk_blockers.snapshot()
    head = [
        _setup_line(get_world_setup_text()),
        "compass: x = east, z = south, metres",
        _calendar_line(),
        _content_language_line(roster),
        "extent: " + (_box_text(extent) if extent else "none yet"),
        "build bounds: " + (_box_text(build) if build else
                            "none — set_build_bounds{min_x, min_z, max_x, max_z} first "
                            "in an empty world"),
        "walk bounds: " + (_walk_bounds_text(snap["walk_bounds"]) if snap.get("walk_bounds")
                           else "none — set_walk_bounds{polygon} closes the world's edge"),
        _atmosphere_line(),
        *_cap_lines([_zone_line(z) for z in get_zones()], "map_region shows those of a box",
                    budget=MAX_ZONE_OVERVIEW_CHARS),
        *_backdrop_lines(),
        "terrain kinds: " + (", ".join(kinds) or "none"),
        (f"counts: {len(locs)} locations ({len(placed)} placed), "
         f"{len(roster)} characters"
         + (f" ({outside} out of the world)" if outside else "") + ", "
         f"{len(list_areas())} terrain areas, {len(list_height_areas())} height areas, "
         f"{len(list_world_props())} world props "
         f"({sum(1 for b in [*(snap.get('boxes') or []), *(snap.get('barriers') or [])] if b.get('src') == 'prop' or b.get('kind') == 'building')} blocking), "
         f"{_count_world_lights()} world lights"),
        "locations:",
    ]
    buildings = _buildings_line()
    if buildings:
        head.insert(-1, buildings)
    moving = _moving_line()
    if moving:
        head.insert(-1, moving)
    for line in (_railway_line(), _flights_line()):
        if line:
            head.insert(-1, line)
    lacking = _missing_media_line()
    if lacking:
        head.insert(-1, lacking)
    in_variant = world_dev_variant.overview_line()
    if in_variant:
        head.insert(0, in_variant)      # at the end a long overview would cut it
    used = sum(len(h) + 1 for h in head)
    body = [f'{l.get("id")} "{_short(l.get("name"), 40)}" {_where(l)}' for l in locs]
    # The header is not capped by itself (a long terrain catalog), so the
    # whole result goes through the cut as well.
    return _cut("\n".join(head + (_cap_lines(body, "use find_locations", used=used)
                                  or ["(none)"])))


def _moving_line() -> str:
    """"moving scenery: …" of world_overview (Paket 6), or '': how many placements move, by kind."""
    from collections import Counter

    from app.core import motion_props, small_motion
    from app.models.world import list_locations
    from app.models.world_props import list_world_props
    library: Dict[str, str] = {}

    def kind_of(row: Dict[str, Any]) -> str:
        pid = str(row.get("prop_id") or "")
        if pid not in library:
            made, own = motion_props.of_prop(pid), small_motion.of_prop(pid)
            library[pid] = (made[1].get("effect") or made[0]) if made else own["kind"] if own else ""
        return row["motion"]["kind"] if row.get("motion") else library[pid]

    rows = [*list_world_props(), *(p for loc in list_locations() for room in loc.get("rooms") or [] if isinstance(room, dict)
                                   for p in (room.get("layout") or {}).get("props") or [] if isinstance(p, dict))]
    found = Counter(kind for row in rows if (kind := kind_of(row)) and kind != "none")
    return "moving scenery: " + ", ".join(f"{n} {kind}" for kind, n in sorted(found.items())) if found else ""


def _railway_line() -> str:
    """"railways: …" of world_overview (Paket 6 stage 4), or ''."""
    from app.models.scenery import list_scenery
    rows = list_scenery()
    parts = []
    for row in [r for r in rows if r["kind"] == "viaduct"]:
        trains = [t["id"] for t in rows if t["kind"] == "train_line" and t["spec"]["viaduct_id"] == row["id"]]
        ends = [row["spec"]["path"][i] for i in (0, -1)]
        parts.append(f"{row['id']}" + (f' "{_label(row["label"], 30)}"' if row["label"] else "")
                     + f" ({_g(ends[0][0])},{_g(ends[0][1])})→({_g(ends[1][0])},{_g(ends[1][1])})"
                     + (f" with {', '.join(trains)}" if trains else " without trains"))
    return "viaducts: " + "; ".join(parts) if parts else ""


def _flights_line() -> str:
    """"flight paths: …" of world_overview (Paket 6 stage 5), or ''."""
    from app.models.scenery import list_scenery
    return _joined_flights([r["id"] + (f' "{_label(r["label"], 30)}"' if r["label"] else "") + " " + _scenery_text(r)
                            for r in list_scenery("flight_path")])


def _joined_flights(parts: List[str]) -> str:
    shown = "; ".join(parts[:8]) + (f"; … {len(parts) - 8} more (map_region)" if len(parts) > 8 else "")
    return "flight paths: " + shown if parts else ""


def _missing_media_line() -> str:
    """"media missing: …" of world_overview, or ''."""
    from app.core import missing_media
    n = missing_media.summary()
    parts = ([f"{n['pictures']} places without a day or night picture"] if n["pictures"] else []) \
        + ([f"{n['hulls']} without their full hull"] if n["hulls"] else [])
    return "media missing: " + ", ".join(parts) if parts else ""


#: Shortest and longest side of a run's build box (E3): a smaller side is a
#: typo, a larger one a runaway number.
BUILD_BOUNDS_MIN_SIDE_M = 50.0
BUILD_BOUNDS_MAX_SIDE_M = 20000.0


def _built_places() -> List[List[Tuple[float, float]]]:
    """The points (pin + outline) of every placed place."""
    from app.models.world import list_locations
    return [_place_points(l, l["pos_x"], l["pos_z"], l.get("yaw_deg"))
            for l in list_locations()
            if l.get("pos_x") is not None and l.get("pos_z") is not None]


def _built_extent() -> Optional[Dict[str, float]]:
    """The built extent: map_layout_apply.current_world_bounds (drawn place
    outlines and painted ground) plus every placed place's pin — a place
    without a stored outline is built too, as the point the map shows."""
    from app.core.map_layout_apply import box_union, current_world_bounds
    box = current_world_bounds()
    for pts in _built_places():
        box = box_union(box, {"min_x": round(min(p[0] for p in pts), 2),
                              "min_z": round(min(p[1] for p in pts), 2),
                              "max_x": round(max(p[0] for p in pts), 2),
                              "max_z": round(max(p[1] for p in pts), 2)})
    return box


def _count_outside(box: Dict[str, float]) -> int:
    """How many placed places, terrain areas, height areas and world props
    have a point outside the box (a world prop is its point (x, z)).

    Cost: one pass over every placed place (pin + stored outline), terrain
    area, height area and world prop, on each set_build_bounds (like
    _built_extent). Fine at village scale; if it ever gets slow, cache by the
    world/terrain/world-props generation counters or test polygon bounding
    boxes first."""
    from app.core.map_layout_apply import point_outside
    from app.models.heightfield import list_height_areas
    from app.models.terrain import list_areas
    from app.models.world_props import list_world_props
    shapes = _built_places() + [_polygon_points(a.get("polygon"))
                                for a in list(list_areas()) + list(list_height_areas())]
    shapes += [[(float(p["x"]), float(p["z"]))] for p in list_world_props()]
    return sum(1 for pts in shapes if any(point_outside(box, x, z) for x, z in pts))


@_tool("set_build_bounds", False, "set_build_bounds{min_x, min_z, max_x, max_z}",
       "the box (world metres) this run builds in — later writes warn when they leave it")
def _set_build_bounds(step: _Step, args: Dict[str, Any]) -> str:
    """Run metadata, not world data (E3): stored on the run row, journaled as
    a read, never undone. Each side 50 … 20 000 m."""
    _only_keys(args, set(_BOX_KEYS), "set_build_bounds")
    box = {k: _coord(args, k, required=True) for k in _BOX_KEYS}
    for axis in ("x", "z"):
        lo, hi = box[f"min_{axis}"], box[f"max_{axis}"]
        if lo >= hi:
            raise ToolRefusal(f"min_{axis} {_g(lo)} must be below max_{axis} {_g(hi)}")
        side = hi - lo
        if side < BUILD_BOUNDS_MIN_SIDE_M or side > BUILD_BOUNDS_MAX_SIDE_M:
            raise ToolRefusal(f"the {axis} side is {_g(side)} m — each side must be "
                              f"{_g(BUILD_BOUNDS_MIN_SIDE_M)} … "
                              f"{_g(BUILD_BOUNDS_MAX_SIDE_M)} m (a small village: 300)")
    # Count before storing: a failing read then leaves no box behind an error.
    outside = _count_outside(box)
    wr.set_bounds(step.ctx.run_id, box)
    line = "build bounds of this run: " + _box_text(box)
    if outside:
        what = ("place / area / prop lies" if outside == 1
                else "places / areas / props lie")
        line += (f"; warning: {outside} {what} outside — they stay, "
                 f"the box only guides new writes")
    return line


def _walk_bounds_text(ring: Sequence[Sequence[float]]) -> str:
    xs = [float(p[0]) for p in ring]
    zs = [float(p[1]) for p in ring]
    return (f"{len(ring)} points, x {_g(min(xs))}…{_g(max(xs))}, "
            f"z {_g(min(zs))}…{_g(max(zs))}")


def _count_outside_ring(ring: Sequence[Sequence[float]]) -> int:
    """How many placed places (pin), terrain areas (a corner) and world props
    lie outside the world edge — the same shapes as _count_outside, tested
    against the polygon instead of a box. A point on the edge is inside
    (within _RING_EDGE_EPS_M of it): ray casting alone calls half of the edge
    outside, and an edge drawn along the base ground's outline is the usual
    case."""
    from app.core.world_geometry import point_in_polygon
    from app.models.terrain import list_areas
    from app.models.world import list_locations
    from app.models.world_props import list_world_props
    pts = [list(p) for p in ring]
    shapes: List[List[Tuple[float, float]]] = [
        [(float(l["pos_x"]), float(l["pos_z"]))] for l in list_locations()
        if l.get("pos_x") is not None and l.get("pos_z") is not None]
    shapes += [_polygon_points(a.get("polygon")) for a in list_areas()]
    shapes += [[(float(p["x"]), float(p["z"]))] for p in list_world_props()]
    return sum(1 for shape in shapes
               if any(not point_in_polygon(x, z, pts)
                      and _ring_edge_distance(x, z, pts) > _RING_EDGE_EPS_M
                      for x, z in shape))


#: How close to the world edge a point still counts as inside it, metres.
_RING_EDGE_EPS_M = 0.001


@_tool("set_walk_bounds", True, "set_walk_bounds{polygon:[[x,z],...] | null}",
       "the world's edge: outside this polygon nobody walks, no route leads and no "
       "click lands; null removes it")
def _set_walk_bounds(step: _Step, args: Dict[str, Any]) -> str:
    """World data (world_kv), journaled with a restore inverse. The FORMAT
    and every limit are walk_blockers.sanitize_walk_bounds' (3 … 256 points,
    no self-crossing, a positive area): its ValueError is the refusal, and a
    point it would round is refused through _refuse_rewritten."""
    from app.core import walk_blockers
    _only_keys(args, {"polygon"}, "set_walk_bounds")
    if "polygon" not in args:
        raise ToolRefusal("'polygon' is missing — [[x, z], …] closes the world's edge, "
                          "null removes it")
    raw = args["polygon"]
    ring: Optional[List[List[float]]] = None
    if raw is not None:
        _points(raw, "polygon", 3)
        if len(raw) > 3 and list(raw[0]) == list(raw[-1]):
            raise ToolRefusal("'polygon' repeats its first point at the end — leave out "
                              "the closing point; the ring closes by itself")
        try:
            ring = walk_blockers.sanitize_walk_bounds(copy.deepcopy(raw))
        except ValueError as exc:
            raise ToolRefusal(str(exc)) from None
        _refuse_rewritten("polygon", raw, ring)
    if walk_blockers.get_walk_bounds() == ring:
        return "nothing to change"
    outside = _count_outside_ring(ring) if ring else 0
    step.prepare()
    before = walk_blockers.get_walk_bounds()
    inverse = {"op": "restore_walk_bounds", "id": "world", "before": before}
    step.begin("walk_bounds", "world", inverse)

    def reconcile():
        now = walk_blockers.get_walk_bounds()
        return None if now == before else ("world", inverse, now)

    with step.writing(reconcile):
        walk_blockers.set_walk_bounds(ring)
    written = walk_blockers.get_walk_bounds()
    if written:
        line = "walk bounds: " + _walk_bounds_text(written)
        if outside:
            what = ("place / area / prop lies" if outside == 1
                    else "places / areas / props lie")
            line += f"; warning: {outside} {what} outside"
        line += _warn_suffix(_blocker_warnings(bounds=True))
    else:
        line = "walk bounds removed"
    step.complete(written, line)
    return line


# ── Atmosphere and far backdrop (world settings, Paket 2) ────────────────

def _atmosphere_line() -> str:
    """world_overview: preset, visible hour, fog, bloom in one line."""
    from app.core import atmosphere
    s = atmosphere.get_settings()
    r = atmosphere.resolve(s)
    own = [g for g in atmosphere.GROUPS if g in s]
    fog = r["fog"]
    bloom = r["bloom"]
    return ("atmosphere: " + (f"preset {r['preset']}" + (f" + own {', '.join(own)}" if own else "")
                              if atmosphere.payload_block(s) else "today's look (none set)")
            + f"; visible hour {atmosphere._hour_text(r['visual_hour'])}"
            + (f", daylight ≤ {r['daylight_max']:g}" if r["daylight_max"] < 1 else "")
            + f"; fog {fog['start_m']:g}–{fog['end_m']:g} m"
            + (f" ×{fog['density']:g}" if fog["density"] < 1 else "")
            + (" + height fog" if fog["height"] else "")
            + "; bloom " + (f"on {bloom['intensity']:g}" if bloom["enabled"] else "off")
            + f"; tone map {r['tonemap']['mapper']}"
            + ("; light budget " + (f"{int(r['light_budget'])}" if r.get("light_budget") is not None
                                    else "unset (today's six nearest)"))
            + "; weather " + atmosphere.weather_text(r["weather"]))


#: Characters the zone lines of world_overview may take (about four zones).
MAX_ZONE_OVERVIEW_CHARS = 700


def _zone_line(zone: Dict[str, Any]) -> str:
    """One atmosphere zone: id, label, outline size, width, priority, look and weather."""
    from app.core import atmosphere
    preset = zone.get("preset")
    look = ("inherits the world" if preset is None
            else f"preset {preset}" + (" (today's look)" if preset == "default" else ""))
    own = [g for g in atmosphere.GROUPS if g in zone]
    weather = atmosphere.resolve_zone(atmosphere.get_settings(), zone)["weather"]
    return (f'zone {zone["id"]} "{_label(zone["label"], 40)}": {len(zone["polygon"])} points, '
            f'blend {_g(zone.get("blend_m", atmosphere.ZONE_BLEND_DEFAULT))} m, '
            f'priority {zone.get("priority", 0)}; {look}'
            + (f" + own {', '.join(own)}" if own else "")
            + "; weather " + atmosphere.weather_text(weather))


def _count_world_lights() -> int:
    from app.models.world_lights import count_world_lights
    return count_world_lights()


def _stored_backdrop() -> List[Any]:
    """The world's backdrop sections, as stored (a section's number is its place in the list, from 1)."""
    from app.core import backdrop, config
    raw = config.get(backdrop.SECTIONS_PATH)
    return copy.deepcopy(raw) if isinstance(raw, list) else []


def _backdrop_text(section: Dict[str, Any]) -> str:
    """One backdrop section: style, dials, directions, seed."""
    from app.core import backdrop
    r = backdrop.resolve(section)
    if r["style"] == "skyline":
        dials = (f"towers {r['tower_min_m']:g}–{r['height_m']:g} m, density {r['density']:g}, palette "
                 + ",".join(r["palette"]))
        if r["air_traffic"]:
            dials += f", air traffic {r['air_traffic']} lanes at density {r['air_traffic_density']:g}"
    else:
        dials = f"height {r['height_m']:g} m"
    return f"{r['style']}, {dials}, directions {','.join(r['arcs']) or 'all around'}, seed {r['seed']}"


def _backdrop_lines() -> List[str]:
    """world_overview: the far backdrop, one line — or one per section when there are several."""
    from app.core import backdrop
    stored = _stored_backdrop()
    usable, problems = backdrop.read_sections(stored)
    if not stored or not backdrop.get_enabled():
        if len(stored) > 1:
            return ["backdrop: off, keeps " + ", ".join(backdrop.section_name(s, i) for i, s in enumerate(stored, 1))
                    + " — set_backdrop{section, style} switches them on again"]
        return ["backdrop: off — set_backdrop{style} draws mountains or a skyline"]
    if len(stored) == 1 and usable:
        return ["backdrop: " + _backdrop_text(usable[0][1])]
    lines = {number: f"backdrop section {number}: {_backdrop_text(section)}" for number, section in usable}
    lines.update({number: f"backdrop, not drawn: {text}" for number, text in problems})
    return [lines[number] for number in sorted(lines)]


_ATMOSPHERE_PATH = "atmosphere.settings"
_ZONES_PATH = "atmosphere.zones"


def _stored_atmosphere() -> Tuple[Dict[str, Any], List[Any]]:
    """The world's own atmosphere settings and zones, as stored."""
    from app.core import config_admin
    values = config_admin.world_values([_ATMOSPHERE_PATH, _ZONES_PATH])
    settings, zones = values[_ATMOSPHERE_PATH], values[_ZONES_PATH]
    if settings == config_admin.UNSET or not isinstance(settings, dict):
        settings = {}
    return settings, zones if isinstance(zones, list) else []


def _check_atmosphere(settings: Dict[str, Any], zones: List[Any]) -> None:
    """The check of the config write, BEFORE the step is journaled: a world change
    that breaks an inheriting zone is refused with that zone's label."""
    from app.core import atmosphere
    try:
        atmosphere.validate_world({"settings": settings, "zones": zones})
    except ValueError as exc:
        raise ToolRefusal(str(exc)) from None


def _write_world_setting(step: _Step, ident: str, values: Dict[str, Any]) -> Any:
    """Journal and write world-config paths (a value, or config_admin.UNSET =
    back to the shipped default) — inverse restore_world_setting{id, before}
    with every path's own world value before (or the ABSENT marker). Returns
    the written values, read back."""
    from app.core import config_admin
    paths = sorted(values)
    step.prepare()
    before = config_admin.world_values(paths)
    inverse = {"op": "restore_world_setting", "id": ident, "before": before}
    step.begin("world_setting", ident, inverse)

    def reconcile():
        now = config_admin.world_values(paths)
        return None if now == before else (ident, inverse, now)

    with step.writing(reconcile):
        config_admin.set_world_values(values)
    return config_admin.world_values(paths)


@_tool("set_atmosphere", True,
       "set_atmosphere{preset?, visual_hour?, daylight_max?, sky?, ambient?, fog?, bloom?, tonemap?, "
       "light_budget?, weather?:{mode, rain?, wetness?, wind_deg?, wind?}}",
       "how the world LOOKS (pure optics, the game clock runs on): a preset "
       "(default, neon_night, rain_night, overcast, dusk) first, then single values; null = back "
       "to the preset/default; weather = rain and wet ground — read_manual atmosphere / "
       "weather first")
def _set_atmosphere(step: _Step, args: Dict[str, Any]) -> str:
    """The world setting atmosphere.settings (atmosphere.py), journaled with a
    restore_world_setting inverse. A value out of range is refused, never
    clamped; the merged result (preset + stored + sent) is checked too, and
    with it every zone that inherits from it."""
    from app.core import atmosphere, config_admin
    _only_keys(args, {"preset"} | set(atmosphere.GROUPS), "set_atmosphere")
    if not args:
        raise ToolRefusal("nothing to set — name a preset and/or groups "
                          "(read_manual atmosphere)")
    if "preset" in args and args["preset"] is not None and args["preset"] not in atmosphere.PRESETS:
        raise ToolRefusal("'preset' must be one of: " + ", ".join(atmosphere.PRESETS)
                          + " (or null = none)")
    for group in atmosphere.GROUPS:
        if args.get(group) is not None:
            try:
                atmosphere._CHECKS[group](args[group])
            except ValueError as exc:
                raise ToolRefusal(str(exc)) from None
    stored, zones = _stored_atmosphere()
    new = atmosphere.apply_patch(stored, args)
    _check_atmosphere(new, zones)
    if new == stored:
        return "nothing to change"
    written = _write_world_setting(
        step, "atmosphere", {_ATMOSPHERE_PATH: new if new else config_admin.UNSET})
    line = _atmosphere_line()
    step.complete(written, line)
    return line


def _zone_outline(value: Any) -> List[List[float]]:
    """from_area: the outline of terrain areas (``atmosphere_zones.outline_from_rings``)."""
    from app.core import atmosphere
    from app.core.atmosphere_zones import outline_from_rings
    from app.core.world_geometry import polygon_self_intersects
    from app.models.terrain import get_area
    idents = [value] if isinstance(value, str) else value
    if not isinstance(idents, list) or not idents or not all(isinstance(i, str) for i in idents):
        raise ToolRefusal("'from_area' must be a terrain area id or a list of them")
    idents = list(dict.fromkeys(i.strip() for i in idents))
    rings = []
    for ident in idents:
        area = get_area(ident)
        if area is None:
            if _area_reader("height")(ident) is not None:
                raise ToolRefusal(f"{ident} is a height area — 'from_area' takes terrain areas only")
            raise ToolRefusal(f"terrain area {_shown(ident)} does not exist — map_region lists the areas")
        rings.append(area["polygon"])
    ring = outline_from_rings(rings, atmosphere.ZONE_POINTS[1])
    if polygon_self_intersects(ring):
        raise ToolRefusal(f"the outline taken from {', '.join(idents)} crosses itself — send 'polygon' instead")
    return ring


def _zone_index(zones: List[Any], ident: str) -> int:
    """The place of a stored zone in the list; an unknown id is refused with the known ones."""
    known = [z for z in zones if isinstance(z, dict)]
    for i, zone in enumerate(zones):
        if isinstance(zone, dict) and zone.get("id") == ident:
            return i
    raise ToolRefusal(f"no atmosphere zone {_shown(ident)} — " + (
        "zones: " + ", ".join(f'{z.get("id")} "{_label(z.get("label"), 40)}"' for z in known)
        if known else "there are no atmosphere zones yet"))


def _write_zones(step: _Step, zones: List[Any]) -> Any:
    """Store the whole zone list; an empty one leaves no key."""
    from app.core import config_admin
    return _write_world_setting(step, "atmosphere_zones", {_ZONES_PATH: zones or config_admin.UNSET})


@_tool("set_atmosphere_zone", True,
       "set_atmosphere_zone{id?, label?, polygon?:[[x,z],...] | from_area?: id or [ids], blend_m?, priority?, "
       "preset?, visual_hour?, daylight_max?, sky?, ambient?, fog?, bloom?, tonemap?, light_budget?, weather?}",
       "an area with its own look and weather, laid over the world's: without id a new zone (label and "
       "polygon 3…64 points in world metres, or from_area = a copy of terrain areas), with id only what you "
       "send changes; blend_m 0…300 = width of the transition outside the outline (default 80), priority "
       "-100…100 (default 0, higher lies on top); values as in set_atmosphere, null = inherit from the "
       "world, preset default = today's look, nothing inherited — read_manual atmosphere first")
def _set_atmosphere_zone(step: _Step, args: Dict[str, Any]) -> str:
    """One entry of the world setting atmosphere.zones, journaled with the whole
    list as its restore_world_setting inverse. Everything is checked before the
    step is journaled (_check_atmosphere)."""
    from app.core import atmosphere
    _only_keys(args, {"id", "label", "polygon", "from_area", "blend_m", "priority", "preset"}
               | set(atmosphere.GROUPS), "set_atmosphere_zone")
    ident = _str(args, "id")
    outlines = [k for k in ("polygon", "from_area") if args.get(k) is not None]
    if len(outlines) == 2:
        raise ToolRefusal("send either 'polygon' or 'from_area', not both")
    settings, zones = _stored_atmosphere()
    if ident is None:
        if args.get("label") is None:
            raise ToolRefusal("a new zone needs a 'label' (to change one, send its 'id')")
        if not outlines:
            raise ToolRefusal("a new zone needs its outline: 'polygon' or 'from_area'")
        index, stored = len(zones), {"id": f"zone-{secrets.token_hex(4)}"}
    else:
        index = _zone_index(zones, ident)
        stored = zones[index]
    sent = {k: v for k, v in args.items() if k not in ("id", "from_area")}
    if args.get("from_area") is not None:
        sent["polygon"] = _zone_outline(args["from_area"])
    zone = atmosphere.apply_zone_patch(stored, sent)
    new = zones[:index] + [zone] + zones[index + 1:]
    _check_atmosphere(settings, new)
    if new == zones:
        return "nothing to change"
    written = _write_zones(step, new)
    line = _zone_line(zone)
    step.complete(written, line)
    return line


@_tool("delete_atmosphere_zone", True, "delete_atmosphere_zone{id}",
       "remove one atmosphere zone; its area gets the world's look again")
def _delete_atmosphere_zone(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, {"id"}, "delete_atmosphere_zone")
    ident = _str(args, "id", required=True)
    settings, zones = _stored_atmosphere()
    index = _zone_index(zones, ident)
    new = zones[:index] + zones[index + 1:]
    _check_atmosphere(settings, new)
    written = _write_zones(step, new)
    line = f'deleted zone {ident} "{_label(zones[index].get("label"), 40)}"; {len(new)} left'
    step.complete(written, line)
    return line


def _backdrop_index(stored: List[Any], wanted: Any, new: bool = True) -> int:
    """The place in the list of the section named by its number or by a direction it holds.
    ``new``: the refusal offers "new" as well."""
    from app.core import backdrop
    if _whole_in(wanted, 1, len(stored)):
        return int(wanted) - 1
    if isinstance(wanted, str) and wanted in backdrop.SEGMENTS:
        for i, section in enumerate(stored):
            if isinstance(section, dict) and wanted in (section.get("arcs") or backdrop.SEGMENTS):
                return i
    known = ", ".join(backdrop.section_name(s, i) for i, s in enumerate(stored, 1))
    raise ToolRefusal(f"no backdrop section {_shown(wanted)} — "
                      + (f"there is {known}; " if known else "there are none yet; ")
                      + "'section' is a number"
                      + (', a direction the section holds, or "new"' if new else " or a direction the section holds"))


def _backdrop_target(stored: List[Any], args: Dict[str, Any]) -> int:
    """Which section a set_backdrop call with a style means; len(stored) = a new one."""
    from app.core import backdrop
    wanted, arcs = args.get("section"), args.get("arcs")
    if wanted is None:
        if len(stored) < 2:
            return 0
        held = {w for s in stored if isinstance(s, dict) for w in s.get("arcs") or []}
        if not (isinstance(arcs, list) and arcs and not any(w in held for w in arcs)):
            raise ToolRefusal("the backdrop has several sections: "
                              + ", ".join(backdrop.section_name(s, i) for i, s in enumerate(stored, 1))
                              + " — name one with 'section' (its number or a direction it holds), or send only free "
                                "directions in 'arcs' for a new one")
    elif wanted != "new":
        return _backdrop_index(stored, wanted)
    if stored and not arcs:
        raise ToolRefusal("a new backdrop section beside another needs its free directions in 'arcs'")
    return len(stored)


def _check_directions_free(stored: List[Any], index: int, arcs: Any) -> None:
    """Refuse sent directions another STORED section holds, naming that one: ``validate_settings`` sees
    only the finished list and would name the section that asks when it stands further up."""
    from app.core import backdrop
    for i, section in enumerate(stored):
        held = section.get("arcs") if isinstance(section, dict) and i != index else None
        for word in arcs if isinstance(arcs, list) and isinstance(held, list) else ():
            if word in held:
                raise ToolRefusal(f"direction {word} belongs to {backdrop.section_name(section, i + 1)} — "
                                  "take it away from that section first")


def _patch_backdrop(section: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    """A section with the sent keys laid over it; null drops a key (= its default)."""
    from app.core import backdrop
    out = dict(section) if isinstance(section, dict) else {}
    for key in backdrop.DEFAULTS:
        if key not in args:
            continue
        v = args[key]
        if v is None:
            out.pop(key, None)
        elif key in ("seed", "air_traffic"):
            out[key] = int(v) if _is_num(v) and v == int(v) else v
        elif key == "palette" and isinstance(v, list):
            out[key] = [c.lower() if isinstance(c, str) else c for c in v]
        else:
            out[key] = float(v) if _is_num(v) else v
    return out


@_tool("set_backdrop", True,
       "set_backdrop{style, section?, arcs?, height_m?, tower_min_m?, density?, seed?, palette?, air_traffic?, "
       "air_traffic_density?}",
       "the far backdrop at the horizon (pure optics): style mountains | skyline | off; "
       "null = back to the default. Several sections, each with its own directions (arcs) and style: section = its "
       "number, a direction it holds, or \"new\" — read_manual atmosphere")
def _set_backdrop(step: _Step, args: Dict[str, Any]) -> str:
    """The world settings game.backdrop_enabled and game.backdrop_sections (backdrop.py), journaled
    with the whole list as their restore_world_setting inverse. Everything is checked before the
    step is journaled."""
    from app.core import backdrop, config_admin
    _only_keys(args, {"section"} | set(backdrop.DEFAULTS), "set_backdrop")
    style = args.get("style")
    if style not in (*backdrop.STYLES, "off"):
        raise ToolRefusal("'style' must be mountains, skyline or off")
    stored = _stored_backdrop()
    removed = ""
    if style == "off":
        extra = sorted(k for k in args if k not in ("style", "section"))
        if extra:
            raise ToolRefusal(f"style off takes no other key than 'section' ({', '.join(extra)}) — it switches the "
                              "backdrop off and keeps its dials, or removes the named section")
        if args.get("section") is None:
            values: Dict[str, Any] = {backdrop.ENABLED_PATH: False}
        else:
            index = _backdrop_index(stored, args["section"], new=False)
            removed = backdrop.section_name(stored[index], index + 1)
            rest = stored[:index] + stored[index + 1:]
            values = ({backdrop.SECTIONS_PATH: rest} if rest else
                      {backdrop.SECTIONS_PATH: config_admin.UNSET, backdrop.ENABLED_PATH: False})
    else:
        index = _backdrop_target(stored, args)
        _check_directions_free(stored, index, args.get("arcs"))
        section = _patch_backdrop(stored[index] if index < len(stored) else {}, args)
        values = {backdrop.ENABLED_PATH: True,
                  backdrop.SECTIONS_PATH: stored[:index] + [section] + stored[index + 1:]}
    now = config_admin.world_values(sorted(values))
    if all(now[p] == v for p, v in values.items()):
        return "nothing to change"
    try:
        backdrop.validate_settings({p.partition(".")[2]: v for p, v in values.items() if v != config_admin.UNSET})
    except ValueError as exc:
        raise ToolRefusal(str(exc)) from None
    written = _write_world_setting(step, "backdrop", values)
    lines = _backdrop_lines()
    if removed:
        line = f"removed backdrop {removed}; now " + "; ".join(lines)
    elif style != "off" and len(lines) > 1:
        line = f"{lines[index]} ({len(lines)} sections)"
    else:
        line = lines[0]
    step.complete(written, line)
    return line


#: check_enclosure's "closed by" order (enclosure.check's closed_by keys).
_CLOSED_BY_ORDER = ("prop", "barrier", "bounds", "place", "terrain")


@_tool("check_enclosure", False,
       "check_enclosure{from:[x,z], bounds?:{min_x, min_z, max_x, max_z}, walk_bounds?}",
       "flood fill of what a walking figure can reach from a point (terrain, barriers, "
       "blocking props, fenced plots, walk bounds); passages under 0.6 m count as closed")
def _check_enclosure(step: _Step, args: Dict[str, Any]) -> str:
    """A read (enclosure.check_enclosure): sealed or the leaks, widest first.
    walk_bounds false leaves the world edge out of the walls."""
    from app.core.enclosure import check_enclosure
    _only_keys(args, {"from", "bounds", "walk_bounds"}, "check_enclosure")
    if args.get("from") is None:
        raise ToolRefusal("'from' is missing — the start point [x, z]")
    start = _points([args["from"]], "from", 1)[0]
    bounds = args.get("bounds")
    if bounds is not None:
        if not isinstance(bounds, dict):
            raise ToolRefusal("'bounds' must be an object {min_x, min_z, max_x, max_z}")
        _only_keys(bounds, set(_BOX_KEYS), "bounds")
        missing = [k for k in _BOX_KEYS if k not in bounds]
        if missing:
            raise ToolRefusal("'bounds' needs all of min_x, min_z, max_x, max_z — "
                              f"{', '.join(missing)} missing (or leave bounds out)")
        for key in _BOX_KEYS:
            _num(bounds, key, True)
    use_wb = _bool(args, "walk_bounds")
    try:
        res = check_enclosure(start[0], start[1], bounds=bounds,
                              use_walk_bounds=True if use_wb is None else use_wb)
    except ValueError as exc:
        raise ToolRefusal(str(exc)) from None
    area = _g(round(float(res.get("area_m2") or 0.0), 2))
    sx, sz = res.get("start") or start
    if res.get("sealed"):
        closed = res.get("closed_by") or {}
        parts = [f"{k} {closed[k]}" for k in _CLOSED_BY_ORDER if closed.get(k)]
        ids = res.get("closed_by_places") or []
        if ids:
            shown = ", ".join(ids[:12]) + (f" … +{len(ids) - 12}" if len(ids) > 12 else "")
            parts = [p + f" ({shown})" if p.startswith("place ") else p for p in parts]
        return (f"sealed: yes — {area} m² reachable from ({_g(sx)},{_g(sz)})"
                + (f"; closed by {', '.join(parts)}" if parts else ""))
    leaks = res.get("leaks") or []
    box = res.get("box") or {}
    lines = [f"sealed: no — {len(leaks)} leak{'' if len(leaks) == 1 else 's'}; {area} m² "
             f"reached inside the search box "
             + (_box_text(box) if all(k in box for k in _BOX_KEYS) else "?")]
    lines += [f"leak at ({_g(l['x'])},{_g(l['z'])}) width {_g(l['width_m'])} m" for l in leaks]
    if res.get("more_leaks"):
        lines.append(f"more leaks beyond the first {len(leaks)}" if leaks
                     else "the reached ground runs out to the search box — no single gap "
                          "to name; close it or pass smaller bounds")
    if res.get("truncated"):
        lines.append("stopped at the time limit — pass smaller bounds")
    return "\n".join(_cap_lines(lines, "close the widest leaks first"))
