"""Signs hung on a building's outer wall (Paket 5 D11).

An attachment names a WALL, not a point: ``{id, prop_id, edge, at, storey,
offset_m?, variant?}`` — the outline edge, the fraction along it, the storey
(or "roof"). Its place in the world is worked out here every time the world
props are composed, from the building as it stands: a new plan, style or storey
count moves the sign along by itself.

The result is an ordinary world-prop row (``world_props._build_payload_rows``)
with a derived id and ``base``, the point whose ground the building stands on:
light, instancing, budget and wet reflections are the world prop's. A sign
blocks nobody and claims no ground.
"""
import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple

MAX_SIGNS = 24
KEYS = ("id", "prop_id", "edge", "at", "storey", "offset_m", "variant")
OFFSET_M = 10.0
#: Upper edge of a sign on the ground storey, below that storey's head: over
#: the door, on the fascia of a shop row.
GROUND_HEAD_M = 0.1
#: Lowest lower edge of a sign over the ground.
MIN_CLEAR_M = 0.2
_ID = re.compile(r"^fs_[0-9a-z]{1,16}$")


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def check_entry(raw: Any) -> Dict[str, Any]:
    """STRICT shape of one attachment (whether the wall exists: :func:`resolve`)."""
    if not isinstance(raw, dict):
        raise ValueError("a sign is {prop_id, edge, at, storey, offset_m?, variant?}")
    unknown = sorted(set(raw) - set(KEYS))
    if unknown:
        raise ValueError(f"unknown sign key(s) {', '.join(unknown)} — allowed: " + ", ".join(KEYS))
    out: Dict[str, Any] = {"prop_id": raw.get("prop_id")}
    if not isinstance(out["prop_id"], str) or not out["prop_id"]:
        raise ValueError("'prop_id' is required")
    edge = raw.get("edge")
    if isinstance(edge, bool) or not isinstance(edge, int) or edge < 0:
        raise ValueError("'edge' must be the number of an outline edge (0…)")
    at = _number(raw.get("at"))
    if at is None or not 0 <= at <= 1:
        raise ValueError("'at' must be 0…1 (the fraction along the edge)")
    storey = raw.get("storey")
    if storey != "roof" and (isinstance(storey, bool) or not isinstance(storey, int) or storey < 0):
        raise ValueError("'storey' must be 0… (0 = ground floor) or \"roof\"")
    out.update(edge=edge, at=round(at, 4), storey=storey)
    if raw.get("offset_m") is not None:
        offset = _number(raw["offset_m"])
        if offset is None or abs(offset) > OFFSET_M:
            raise ValueError(f"'offset_m' must be -{OFFSET_M:g}…{OFFSET_M:g} (metres up or down)")
        if offset:
            out["offset_m"] = round(offset, 3)
    if raw.get("variant") is not None:
        if isinstance(raw["variant"], bool) or not isinstance(raw["variant"], int) or raw["variant"] < 0:
            raise ValueError("'variant' must be 0…")
        out["variant"] = raw["variant"]
    if isinstance(raw.get("id"), str) and _ID.match(raw["id"]):
        out["id"] = raw["id"]
    return out


def with_ids(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The same entries, each with an id of its own (fs_1, fs_2 …)."""
    taken, out, number = {e.get("id") for e in entries if e.get("id")}, [], 0
    seen = set()
    for entry in entries:
        ident = entry.get("id")
        if not ident or ident in seen:
            while True:
                number += 1
                ident = f"fs_{number}"
                if ident not in taken:
                    break
            taken.add(ident)
        seen.add(ident)
        out.append({"id": ident, **{k: v for k, v in entry.items() if k != "id"}})
    return out


def sanitize(raw: Any) -> List[Dict[str, Any]]:
    """FORGIVING list for the location sanitizer: unusable entries drop."""
    out = []
    for item in raw if isinstance(raw, list) else []:
        try:
            out.append(check_entry(item))
        except ValueError:
            continue
    return with_ids(out[:MAX_SIGNS])


def shell(outline_of, storeys: int, storey_m: float, style: Optional[Dict[str, Any]],
          roof_form: str = "flat", shopfront: bool = False) -> Dict[str, Any]:
    """What a wall needs to be found: per storey its ring, floor, head and how
    far its outer face stands off the plan line. ``outline_of(level)`` -> ring."""
    from app.core.hull_walls import wall_offsets
    from app.core.scene_recipe import WALL_THICKNESS, _ring_ccw, storey_floor_y
    levels = []
    for number in range(max(1, storeys)):
        ring = [[float(p[0]), float(p[1])] for p in outline_of(number)]
        if len(ring) < 3:
            continue
        outer = wall_offsets(style, number)[1] if style else WALL_THICKNESS / 2
        if style and style.get("fittings") and shopfront and number == 0:
            outer += .062  # the fascia of the shop row
        levels.append({"level": number, "ring": ring, "ccw": _ring_ccw(ring), "outer": outer,
                       "floor_y": storey_floor_y(number, storey_m), "top_y": storey_floor_y(number + 1, storey_m)})
    return {"levels": levels, "roof_form": roof_form,
            "parapet": bool(style and (style.get("roof") or {}).get("parapet")),
            "wall_m": float((style or {}).get("wall_thickness_m") or 0)}


def walls(form: Dict[str, Any], level: int = 0) -> List[Dict[str, Any]]:
    """[{index, a, b, length, normal}] of one storey, normals outward."""
    row = form["levels"][min(level, len(form["levels"]) - 1)]
    out, ring = [], row["ring"]
    for index, a in enumerate(ring):
        b = ring[(index + 1) % len(ring)]
        length = math.dist(a, b)
        if length < 1e-6:
            continue
        u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        normal = (u[1], -u[0]) if row["ccw"] else (-u[1], u[0])
        out.append({"index": index, "a": a, "b": b, "u": u, "length": length, "normal": normal})
    return out


def resolve(entry: Dict[str, Any], form: Dict[str, Any], dims: Dict[str, float]) -> Dict[str, Any]:
    """Place one sign on its wall in the building's own frame: {x, z, y, yaw_deg,
    s0, s1, y1, level}. Raises ValueError naming what does not fit."""
    levels = form["levels"]
    if not levels:
        raise ValueError("the building has no outline")
    roof = entry["storey"] == "roof"
    level = len(levels) - 1 if roof else entry["storey"]
    if level >= len(levels):
        raise ValueError(f"the building has storeys 0…{len(levels) - 1}, not {entry['storey']}")
    wall = next((w for w in walls(form, level) if w["index"] == entry["edge"]), None)
    if wall is None:
        raise ValueError(f"storey {level} has edges "
                         + ", ".join(str(w["index"]) for w in walls(form, level)) + f", not {entry['edge']}")
    row = levels[level]
    width, depth, height = (float(dims[k]) for k in ("width_m", "depth_m", "height_m"))
    s = entry["at"] * wall["length"]
    if s - width / 2 < -1e-6 or s + width / 2 > wall["length"] + 1e-6:
        low = width / 2 / wall["length"]
        raise ValueError(f"the sign is {width:g} m wide and edge {wall['index']} {wall['length']:.1f} m long — "
                         + (f"'at' must be {math.ceil(low * 100) / 100:g}…{math.floor((1 - low) * 100) / 100:g}"
                            if low < .5 else "it does not fit there"))
    shift = float(entry.get("offset_m") or 0)
    if roof:
        if form["roof_form"] != "flat":
            raise ValueError("a sign stands only on a flat roof")
        # On the parapet, else a step behind the roof's edge.
        y = row["top_y"] + form.get("roof_lift", .25) + (1.05 if form["parapet"] else 0) + shift
        off = row["outer"] - (form["wall_m"] / 2 if form["parapet"] else depth / 2 + .3)
    else:
        y = (row["top_y"] - GROUND_HEAD_M - height if level == 0
             else (row["floor_y"] + row["top_y"] - height) / 2) + shift
        off = row["outer"] + depth / 2
        if entry["edge"] in form.get("walkway_edges", ()):  # on the railing of a stack's walkway
            off += 1.0
        if y < MIN_CLEAR_M:
            raise ValueError(f"its lower edge would be {y:.2f} m over the ground — raise it with offset_m "
                             "or take a higher storey")
        if y + height > levels[-1]["top_y"] + 1.3:
            raise ValueError(f"its upper edge ({y + height:.1f} m) would stand over the roof "
                             f"({levels[-1]['top_y']:.1f} m)")
    normal = wall["normal"]
    return {"x": wall["a"][0] + wall["u"][0] * s + normal[0] * off,
            "z": wall["a"][1] + wall["u"][1] * s + normal[1] * off, "y": y,
            "yaw_deg": math.degrees(math.atan2(normal[0], normal[1])) % 360,
            "s0": s - width / 2, "s1": s + width / 2, "y1": y + height, "level": level}


def overlaps(a: Tuple[Dict[str, Any], Dict[str, Any]], b: Tuple[Dict[str, Any], Dict[str, Any]]) -> bool:
    """Do two placed signs, (entry, place) each, cover the same piece of wall?"""
    (one, p), (two, q) = a, b
    return (one["edge"] == two["edge"] and (one["storey"] == "roof") == (two["storey"] == "roof")
            and p["s0"] < q["s1"] and q["s0"] < p["s1"] and p["y"] < q["y1"] and q["y"] < p["y1"])


def sign_dims(prop_id: str, variant: Optional[int]) -> Optional[Dict[str, float]]:
    """The size of the sign variant an attachment shows; None = no such prop."""
    from app.core import props
    meta = props.read_sidecar(prop_id, read_only=True) if props.safe_prop_id(prop_id) == prop_id else {}
    return props.variant_dims(meta, variant or 0) if meta else None


def _description(loc: Dict[str, Any]) -> Dict[str, Any]:
    """The hull a place asks for (World Dev), else the one that stands there."""
    wanted = (loc.get("map3d") or {}).get("hull_description") if isinstance(loc.get("map3d"), dict) else None
    if isinstance(wanted, dict):
        return wanted
    from app.core.hull_model import active_description
    return active_description(str(loc.get("id") or "")) or {}


def location_shell(loc: Dict[str, Any]) -> Dict[str, Any]:
    """The walls of a place's building: its hull style's when one is requested
    or built, else the bare plan walls."""
    from app.core import hull_styles
    from app.core import scene_recipe as sr
    from app.core.location_model3d import derive_plan_width_m
    map3d = loc.get("map3d") if isinstance(loc.get("map3d"), dict) else {}
    desc = _description(loc)
    over = desc.get("overrides") or {}
    style = hull_styles.get_style(str(desc.get("style"))) if desc.get("style") else None
    storey = sr.derive_scalars(map3d, derive_plan_width_m(str(loc.get("id") or ""), map3d))[2]
    real = 1 + max([0, *(int(r.get("level") or 0) for r in loc.get("rooms") or [] if isinstance(r, dict))])
    forms = ((style or {}).get("roof") or {}).get("forms") or ["flat"]
    return shell(lambda n: sr._outline_world(map3d, min(n, real - 1)), max(real, int(over.get("storeys_total") or 0)),
                 storey, style, over.get("roof_form") or forms[0], bool(over.get("shopfront")))


def hung(entries: List[Dict[str, Any]], form: Dict[str, Any]) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """[(entry, place)] of the attachments that have a wall; the rest are left
    out silently — a plan change may bring their wall back."""
    out = []
    for entry in entries or []:
        dims = sign_dims(entry["prop_id"], entry.get("variant"))
        if not dims:
            continue
        try:
            out.append((entry, resolve(entry, form, dims)))
        except ValueError:
            continue
    return out


def _rows(owner: str, entries, form, x: float, z: float, yaw: float, lift: float = 0.0) -> List[Dict[str, Any]]:
    from app.core.world_geometry import local_to_world
    rows = []
    for entry, place in hung(entries, form):
        wx, wz = local_to_world(place["x"], place["z"], x, z, yaw)
        rows.append({"id": f"{owner}:{entry['id']}", "prop_id": entry["prop_id"], "x": round(wx, 3), "z": round(wz, 3),
                     "yaw_deg": round((place["yaw_deg"] + yaw) % 360, 2), "offset_y": round(place["y"] + lift, 3),
                     "variant": entry.get("variant", 0), "blocks": None, "shelter": None,
                     "base": [x, z], "attached": owner})
    return rows


def _signed_locations() -> List[Dict[str, Any]]:
    from app.models.world import list_locations
    return [loc for loc in list_locations() if isinstance(loc.get("map3d"), dict)
            and loc["map3d"].get("facade_signs") and loc.get("pos_x") is not None and loc.get("pos_z") is not None]


def token() -> Any:
    """What the derived rows depend on beside the world props and the library:
    the place writes — but only in a world that hangs signs on places."""
    from app.models.world import world_generation
    signed = _signed_locations()
    if not signed:
        return None
    built = [_description(loc) for loc in signed if not loc["map3d"].get("hull_description")]
    return world_generation(), json.dumps(built, sort_keys=True)


def derived_rows() -> List[Dict[str, Any]]:
    """The world-prop rows of every sign hung on a building: a place's hull or a
    backdrop building (both in the caller's cache key: token / world props)."""
    out = []
    for loc in _signed_locations():
        out += _rows(f"loc:{loc['id']}", loc["map3d"]["facade_signs"], location_shell(loc), float(loc["pos_x"]),
                     float(loc["pos_z"]), float(loc.get("yaw_deg") or 0))
    from app.core import building_props
    from app.models.world_props import list_world_props
    for row in list_world_props():
        entries = (row.get("building") or {}).get("signs")
        found = building_props.record(row["prop_id"]) if entries else None
        if found:
            out += _rows(f"wp:{row['id']}", entries, building_props.shell(found["spec"]), row["x"], row["z"],
                         row["yaw_deg"], row["offset_y"])
    return out


def clear_spans(entries: List[Dict[str, Any]], form: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The wall rectangles the signs cover: a hull hangs no air conditioner,
    pipe or stair there."""
    return [{"edge": entry["edge"], "s0": place["s0"], "s1": place["s1"], "y0": place["y"], "y1": place["y1"]}
            for entry, place in hung(entries, form) if entry["storey"] != "roof"]


def describe(entry: Dict[str, Any]) -> str:
    where = "roof" if entry["storey"] == "roof" else f"storey {entry['storey']}"
    return (f"{entry.get('id', '')} {entry['prop_id']} edge {entry['edge']} at {entry['at']:g} {where}"
            + (f" {entry['offset_m']:+g} m" if entry.get("offset_m") else "")).strip()


def report(loc: Dict[str, Any]) -> Dict[str, Any]:
    """What the sign editor shows of a place's building."""
    return report_of((loc.get("map3d") or {}).get("facade_signs") or [], location_shell(loc),
                     float(loc.get("yaw_deg") or 0))


def report_of(entries: List[Dict[str, Any]], form: Dict[str, Any], yaw: float) -> Dict[str, Any]:
    """The walls of a building, its storeys and, per stored sign, what is wrong
    with it ("" = it hangs well)."""
    signs, placed = [], []
    for entry in entries:
        dims = sign_dims(entry["prop_id"], entry.get("variant"))
        problem = "" if dims else "the sign is no longer in the library"
        if dims:
            try:
                spot = (entry, resolve(entry, form, dims))
                other = next((p for p in placed if overlaps(spot, p)), None)
                problem = f"it covers the sign {describe(other[0])}" if other else ""
                placed.append(spot)
            except ValueError as exc:
                problem = str(exc)
        signs.append({"id": entry["id"], "problem": problem})
    return {"storeys": len(form["levels"]), "flat_roof": form["roof_form"] == "flat", "signs": signs,
            "edges": [{"index": w["index"], "side": side(w, yaw), "length_m": round(w["length"], 2)}
                      for w in walls(form)] if form["levels"] else []}


_SIDES = ("S", "SE", "E", "NE", "N", "NW", "W", "SW")


def side(wall: Dict[str, Any], yaw_deg: float) -> str:
    angle = (math.degrees(math.atan2(wall["normal"][0], wall["normal"][1])) + yaw_deg) % 360
    return _SIDES[round(angle / 45) % 8]


def walls_text(form: Dict[str, Any], yaw_deg: float = 0.0) -> str:
    """"edges: 0 N 12 m, 1 E 9 m …" — what the outline's edge numbers mean on the map."""
    return "edges: " + ", ".join(f"{w['index']} {side(w, yaw_deg)} {w['length']:.1f} m" for w in walls(form))
