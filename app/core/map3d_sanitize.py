"""What a place, a room layout and their parts may hold: whitelist, types and limits.

Every writer of a location (the editors, World Dev, the layout and furnishing tools, an import) sends its raw values
through here, so one rule decides what is stored. Reads the catalogs it checks against, writes nothing.
"""
import math
import re
from typing import Any, Dict, List, Optional

from app.core import scene_recipe
from app.core.log import get_logger
from app.core.scatter_curves import curve_map, tessellate
from app.core.world_geometry import polygon_plan_width_m, polygon_signed_area
from app.models.world import GROUND_ROOM_ID, is_floor_room

logger = get_logger("world")


# Contract v6 Nr. 2 ("the metric wave"): every stored plan coordinate is a
# LENGTH IN METRES in the location's local frame (origin = the anchor pin,
# axes = § A1.1) or in a room's own frame (origin = the room's min corner).
# ONE clamp and ONE rounding for all of them: a location half a kilometre
# across in either direction is beyond anything the world map places, and the
# centimetre is the resolution ``boundary``/``plan_width_m`` already use.
_PLAN_MAX_M = 500.0


def _metre(value: Any, limit: float = _PLAN_MAX_M) -> Optional[float]:
    """One plan coordinate in metres — clamped to ±``limit``, rounded to the
    centimetre. ``None`` for anything that is not a finite number, so the
    caller can drop the whole point/entry instead of inventing a zero."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return round(min(max(v, -limit), limit), 2)


def _sanitize_map3d(raw: Any) -> Dict[str, Any]:
    """Whitelist + coerce the optional 3D-map metadata object (AV3D-1).

    Consumed by external 3D map clients; the 2D UI stores/edits but never
    renders it. Unknown keys are dropped, invalid values skipped; an empty
    result means "unset"."""
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    try:
        floors = int(raw.get("floors"))
        if floors > 0:
            out["floors"] = floors
    except (TypeError, ValueError):
        pass
    fp = raw.get("footprint")
    if isinstance(fp, (list, tuple)) and len(fp) == 2:
        try:
            w, d = int(fp[0]), int(fp[1])
            if w > 0 and d > 0:
                out["footprint"] = [w, d]
        except (TypeError, ValueError):
            pass
    for key in ("style", "color"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()
    # Ground-floor corridor opt-in (spec § 2.3): only the explicit True is
    # stored — absent means "the complement of the rooms is the yard".
    if raw.get("ground_corridor") is True:
        out["ground_corridor"] = True
    # ``rotation`` — the building yaw on the map tile — is GONE with v6
    # (Nr. 5): it turned the mesh around the very axis the model sidecar's
    # own orientation fix (``fix_euler`` y) already turns, so it was a second
    # dial on one axis and nothing but a source of arithmetic error. The
    # location itself is turned by its anchor pin (§ A1.1). Nothing reads the
    # field and it is not kept here either: a location saved once drops it.
    # ``size`` — the model's ]0, 1] share of the location's bounding box — is
    # GONE with v6 (Nr. 3): a model scales through its DECLARED REAL WIDTH in
    # metres (sidecar ``width_m``), like every other model in the contract.
    # Nothing reads the field and it is not kept here either: a location saved
    # once drops it.
    # ``tile_rotation`` — the 90° turn of the FINISHED scene payload — is GONE
    # with v6 (Nr. 4): a location faces the way its anchor pin says (§ A1.1),
    # and there is no second rotation anywhere. Nothing reads the field and it
    # is not kept here either: a location saved once drops it.
    # ``extent_m`` — the world-metre size of the old reference square — is
    # GONE with E4: the footprint decides, so the width is
    # ``plan_width_m`` and k = 1 (scene_recipe.derive_scalars). Nothing reads
    # the field any more, and it is not kept here either: a location saved
    # once drops it.
    # ``plan_width_m`` IS NOT AN INPUT (closing wave, 2026-08-19). Since v6
    # (Nr. 2) it is a DERIVED quantity — the wider side of the drawn
    # boundary's bounding box — and since the transition square died it is
    # nothing else: a submitted value is ignored here, whatever it says, and
    # a location without a boundary has no width at all (as it has no area).
    # Room rects, props, markers and figures carry their own metres, so
    # nothing scales by it any more; it survives only because consumer
    # contracts do (loading radius, viewport, backdrop, ``scene.extent_m``).
    # It is written below, in the boundary block, and nowhere else.
    # Location boundary (contract v6 "Gebiete"): the DRAWN footprint as a
    # closed point sequence in LOCAL METRES around the pin — the square is
    # only its special case, and a location without a boundary has no area at
    # all (there is no 10 m fallback any more). Concave outlines are allowed
    # and a self-intersection is a WARNING, never a rejection
    # (scene_recipe.boundary_self_intersects), so nothing is dropped for it
    # here. Stored open (a repeated closing point is removed), at most 64
    # points, rounded to the centimetre.
    bd = raw.get("boundary")
    turned = False
    if isinstance(bd, list):
        bpts: List[List[float]] = []
        for pt in bd[:64]:
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                continue
            try:
                bx, bz = float(pt[0]), float(pt[1])
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(bx) and math.isfinite(bz)):
                continue
            bpts.append([round(bx, 2), round(bz, 2)])
        if len(bpts) >= 2 and bpts[0] == bpts[-1]:
            bpts = bpts[:-1]
        if len(bpts) >= 3:
            # ONE winding in storage: CLOCKWISE in map view, which with x
            # east and z south is a POSITIVE shoelace sum (world_geometry).
            # Everything downstream may therefore assume the direction
            # instead of measuring it.
            turned = polygon_signed_area(bpts) < 0
            if turned:
                bpts.reverse()
            # v6 Nr. 2: ``plan_width_m`` is a COMPUTED quantity — the wider
            # side of the boundary's bounding box, by the ONE rule in
            # ``world_geometry.polygon_plan_width_m`` (the worldmap payload
            # reports the same answer). A boundary with no extent encloses
            # nothing — it is not an area, so neither it nor a width is kept.
            width = polygon_plan_width_m(bpts)
            if width > 0:
                out["boundary"] = bpts
                out["plan_width_m"] = width
    # Storey height in REAL metres — stacks the room-layout levels. One dial
    # in the same unit as every other length (× k at render time); it
    # replaced the pair "model height ÷ model storeys" (real) and
    # "level_height" (world metres), which were the last per-axis scaling
    # inputs. Absent = 3.
    sh = raw.get("storey_height_m")
    if sh is not None and f"{sh}".strip() != "":
        try:
            v = float(sh)
            if 0.5 <= v <= 50:
                out["storey_height_m"] = round(v, 2)
        except (TypeError, ValueError):
            pass
    # Building outline (AV3D-12): a drawn polygon replacing the rectangle —
    # the floor plan of the house INSIDE the plot, from which the client
    # renders floor plates + walls per used level.
    # SINCE v6 (Nr. 2) IN LOCAL METRES, like ``boundary``: points relative to
    # the anchor pin, negative values legal, rounded to the centimetre. The
    # fraction era is gone without a reader — an old blob's [0,1] points are
    # simply a one-metre building, which is the agreed rebuild semantics.
    def _outline_pts(value: Any) -> Optional[List[List[float]]]:
        """One stored point sequence, or None when it is not a polygon."""
        if not isinstance(value, list):
            return None
        pts: List[List[float]] = []
        for pt in value[:64]:
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                continue
            u, v = _metre(pt[0]), _metre(pt[1])
            if u is None or v is None:
                continue
            pts.append([u, v])
        return pts if len(pts) >= 3 else None

    base_outline = _outline_pts(raw.get("outline"))
    if base_outline:
        out["outline"] = base_outline
    # PER-STOREY FOOTPRINTS (2026-09-06): how a building that narrows upwards
    # is drawn. Same points, same cap, one polygon per storey — and a CASCADE
    # on the way out (``scene_recipe.outline_source_level``): a storey without
    # an entry takes the nearest lower one at or above the ground floor, so a
    # tower is drawn once where it narrows. A storey whose polygon does not
    # survive is dropped rather than repaired: half a footprint is not a
    # footprint, and the storey then simply inherits like every other.
    lo = raw.get("level_outlines")
    if isinstance(lo, dict):
        outlines: Dict[str, List[List[float]]] = {}
        for key, value in list(lo.items())[:32]:
            try:
                lvl = int(float(key))
            except (TypeError, ValueError):
                continue
            got = _outline_pts(value)
            if got:
                outlines[str(lvl)] = got
        if outlines:
            out["level_outlines"] = outlines
    # Elevator position (AV3D-12): placed once, valid for ALL levels — the
    # client builds a shaft with a platform per level. LOCAL METRES since v6.
    ev = raw.get("elevator")
    if isinstance(ev, (list, tuple)) and len(ev) == 2:
        ex, ez = _metre(ev[0]), _metre(ev[1])
        if ex is not None and ez is not None:
            out["elevator"] = [ex, ez]
    # The lift's surface-texture kind (v13): its opaque parts (columns, roof,
    # pads, cabin) tile with it, the glass stays glass; unset = style colours.
    ek = raw.get("elevator_kind")
    if isinstance(ek, str) and ek.strip():
        out["elevator_kind"] = ek.strip()[:60]
    # Staircases (Nachtrag "Treppen (v4)"): one entry per FLIGHT, i.e. per
    # storey jump — a climb from the ground floor to the second is two of
    # them. ``at`` is the foot in LOCAL METRES like every other plan
    # coordinate, ``from_level`` the storey it starts on (a basement flight is
    # −1) and ``dir_deg`` the climb direction, one of the four quarter turns.
    # An entry that misses any of the three is DROPPED rather than repaired:
    # a flight whose direction nobody wrote down would point somewhere the
    # author never chose.
    st = raw.get("stairs")
    if isinstance(st, list):
        flights = []
        for item in st[:scene_recipe.STAIR_MAX]:
            if not isinstance(item, dict):
                continue
            at = item.get("at")
            if not isinstance(at, (list, tuple)) or len(at) != 2:
                continue
            sx, sz = _metre(at[0]), _metre(at[1])
            if sx is None or sz is None:
                continue
            try:
                lvl = int(float(item.get("from_level")))
                deg = int(float(item.get("dir_deg"))) % 360
            except (TypeError, ValueError, OverflowError):
                continue
            if deg not in scene_recipe.STAIR_DIRS_DEG:
                continue
            flight = {"at": [sx, sz], "from_level": lvl, "dir_deg": deg}
            # The flight's own surface-texture kind (v13) — treads, risers,
            # stringers and pads tile with it; unset = style colour.
            tk = item.get("texture_kind")
            if isinstance(tk, str) and tk.strip():
                flight["texture_kind"] = tk.strip()[:60]
            flights.append(flight)
        if flights:
            out["stairs"] = flights
    # Floor texture per LEVEL: surface-texture kind for each storey's floor
    # plate ({"0": "parquet", "-1": "stone"}). A room's own surfaces.floor
    # overrides it for the room area only — this fills the REST of the plate
    # (rooms rarely cover a whole storey).
    lf = raw.get("level_floors")
    if isinstance(lf, dict):
        floors: Dict[str, str] = {}
        for key, val in list(lf.items())[:32]:
            try:
                lvl = int(float(key))
            except (TypeError, ValueError):
                continue
            if isinstance(val, str) and val.strip():
                floors[str(lvl)] = val.strip()[:60]
        if floors:
            out["level_floors"] = floors
    # Wall texture of the building shell: the surface-texture kind every
    # contour wall tiles with. ``wall_kind`` is the shell-wide default, and
    # ``level_walls`` overrides it for single storeys — the wall counterpart of
    # level_floors, and deliberately the SAME shape: a storey either names its
    # own kind or falls back to the global one. No cascade like the per-level
    # OUTLINE has, because two inheritance rules on one panel is one too many.
    # A room's own surfaces.wall still wins wherever a room wall owns the
    # contour stretch.
    wk = raw.get("wall_kind")
    if isinstance(wk, str) and wk.strip():
        out["wall_kind"] = wk.strip()[:60]
    lw = raw.get("level_walls")
    if isinstance(lw, dict):
        walls: Dict[str, str] = {}
        for key, val in list(lw.items())[:32]:
            try:
                lvl = int(float(key))
            except (TypeError, ValueError):
                continue
            if isinstance(val, str) and val.strip():
                walls[str(lvl)] = val.strip()[:60]
        if walls:
            out["level_walls"] = walls
    # Area location (plan-area-locations.md): the location model STAYS in the
    # interior view instead of fading out — the building outline and any
    # indoor rooms placed outside it are cut out of it, outdoor rooms outside
    # it become walkable zones ON its surface. Only set when true; absent =
    # today's behaviour (single building, model fades).
    # Open ground (Paket 6 D1): a square or a street people cross. It implies
    # the area pair; alone, area_model says nothing about routes.
    open_ground = bool(raw.get("open_ground"))
    if open_ground:
        out["open_ground"] = True
    if bool(raw.get("area_model")) or open_ground:
        out["area_model"] = True
    # Detail scene (plan-area-detail-scenes.md): ON TOP of area_model — the
    # location model becomes a FADING shell (display "shell_area") and the
    # rooms compose like a building interior (plates/textures instead of
    # cutouts/overlay zones). Only set when true; meaningless without
    # area_model, so it is dropped there.
    # An open ground without an area model of its own composes its rooms the way
    # it did without the flags, which is the detail scene.
    if out.get("area_model") and (bool(raw.get("area_detail"))
                                  or (open_ground and not raw.get("area_model"))):
        out["area_detail"] = True
    # ``map3d.relief`` IS GONE ("Ein Boden" E5a, user decision 1). A location
    # used to carry a deterministic 17 x 17 height field of its OWN — amplitude,
    # seed and wave width — composed per scene and added on top of the world
    # relief. That was the second of the two grounds the whole plan was written
    # against. Local relief is authored as HEIGHT AREAS of the map now, so the
    # three dials have no reader left and are dropped on the next save without a
    # fallback (the "no backward-compat" rule).
    # Boundary openings (plan-area-detail-scenes.md): pass-throughs at the
    # LOCATION edge (a road crossing the cell east–west = two entries).
    # Geometry + room link only — entry_room stays the gameplay gate.
    # SINCE v6 (Nr. 5) AN EDGE IS AN INDEX: 0-based into the location
    # boundary (edge i = point i → i+1), with ``at`` running along that edge.
    # The letters N/S/E/W are deleted without an alias reader — worlds are
    # rebuilt — so an entry that still carries one is DROPPED, and so is an
    # index the outline does not have. Both cases are logged: an opening that
    # silently disappears costs the author their work, and the log line is
    # what says why. ``room`` is a format check, never an existence check
    # (same rule as prop ids).
    # The WIDTH lies on that edge, so the edge's length is its maximum, and
    # never more than the location's own width (a café in the middle of a city
    # cell is entered along its whole edge, not through a 10 m slot). A
    # location without a drawn boundary has no known edge and 10 m stands in.
    # Out of range is CLAMPED, never dropped.
    max_width_m = float(out.get("plan_width_m") or 10.0)
    # How many edges there are to pick from. Without a boundary there is no
    # geometry to name — an opening authored on such a location is stored but
    # stays inert (``opening_world_frames`` finds no edge to sit on), which is
    # the same thing "no area" means everywhere else. The 4 keeps an outline
    # the author is halfway through drawing from losing its openings.
    ring = out.get("boundary") or []
    edge_count = len(ring) or 4
    bo = raw.get("boundary_openings")
    if isinstance(bo, list):
        entries = []
        for op in bo[:8]:
            if not isinstance(op, dict):
                continue
            edge = op.get("edge")
            if isinstance(edge, bool) or not isinstance(edge, int):
                logger.info("boundary opening dropped: edge %r is no edge "
                            "index (v6 Nr. 5)", edge)
                continue
            if not 0 <= edge < edge_count:
                logger.info("boundary opening dropped: edge index %d outside "
                            "the boundary's %d edges", edge, edge_count)
                continue
            try:
                at = float(op.get("at"))
                width_m = float(op.get("width_m"))
            except (TypeError, ValueError):
                continue
            at = min(max(at, 0.0), 1.0)
            widest = max_width_m
            if ring:
                if turned:
                    # The ring was reversed above: the same side has another number and runs the other way.
                    edge, at = (edge_count - 2 - edge) % edge_count, 1.0 - at
                widest = min(widest, max(0.5, math.dist(ring[edge], ring[(edge + 1) % edge_count])))
            entry: Dict[str, Any] = {
                "edge": edge,
                "at": round(at, 4),
                "width_m": round(min(max(width_m, 0.5), widest), 3),
                "type": "passage",
            }
            entries.append(entry)
        if entries:
            out["boundary_openings"] = entries
    # DOORS ON THE BUILDING OUTLINE (§ 6 of the storey-corridor spec): a
    # corridor is the complement of the rooms of its storey, so it has no
    # walls and no openings — a ground floor whose front is all hallway had no
    # place to put a front door. This is that door: the SAME fields a room
    # opening carries (``_sanitize_opening``) plus the storey it sits on, at
    # most 8 per location.
    # ``edge`` is an INDEX into the resolved storey outline (edge i = point
    # i → i+1, ``scene_recipe._outline_world``), never a rectangle's N/S/E/W:
    # those letters name the sides of a room rect, and a building contour is a
    # polygon. An entry carrying one is DROPPED and logged, exactly like a
    # boundary opening — it would otherwise sit on an edge nobody chose.
    # Whether that storey OWNS a corridor is not knowable here (it is a fact
    # of the room list, not of ``map3d``): the composer ignores such an
    # opening and reports ``hull_opening_without_corridor``.
    ho = raw.get("hull_openings")
    if isinstance(ho, list):
        hull_openings = []
        for op in ho[:8]:
            clean = _sanitize_opening(op)
            if clean is None:
                continue
            edge = clean["edge"]
            if isinstance(edge, bool) or not isinstance(edge, int):
                logger.info("hull opening dropped: edge %r is no edge index "
                            "into the storey outline", edge)
                continue
            lvl = op.get("level")
            try:
                clean["level"] = (int(float(lvl))
                                  if lvl is not None and f"{lvl}".strip() != ""
                                  else 0)
            except (TypeError, ValueError):
                logger.info("hull opening dropped: %r is no storey", lvl)
                continue
            hull_openings.append(clean)
        if hull_openings:
            out["hull_openings"] = hull_openings
    # Paket 3: the night glow of the hull's windows, laid over the style's
    # value key by key (window_glow.resolve); fraction 0 = a dark tower.
    from app.core.window_glow import sanitize as _sanitize_glow
    glow = _sanitize_glow(raw.get("window_glow"))
    if glow:
        out["window_glow"] = glow
    # Requested building hull description (World Dev build_hull): keep only a
    # dict with a non-empty style string, stored as a JSON-clean deep copy.
    hd = raw.get("hull_description")
    if isinstance(hd, dict) and isinstance(hd.get("style"), str) and hd["style"].strip():
        import json as _json
        try:
            out["hull_description"] = _json.loads(_json.dumps(hd))
        except (TypeError, ValueError):
            pass
    # Signs hung on the building's walls (Paket 5, facade_signs).
    from app.core.facade_signs import sanitize as _sanitize_signs
    signs = _sanitize_signs(raw.get("facade_signs"))
    if signs:
        out["facade_signs"] = signs
    return out


def _sanitize_room_layout(raw: Any) -> Dict[str, Any]:
    """Whitelist + coerce a room's floor-plan placement (AV3D-2).

    Consumed by external 3D clients; the 2D UI stores/edits but never renders
    it. A layout counts as set when x/y/w/d are all valid; ``level`` defaults
    to 0 and ``rotation`` (degrees yaw) is optional. Optional too: ``markers``
    (figure snap spots),
    ``surfaces`` ({floor?, wall?} surface-texture kinds), ``openings``
    (doors / windows / passages, see _sanitize_opening), ``outline``
    (drawn room hull) and ``props`` (prop-library placements). Empty result
    means "unset" → client auto-grid.

    EVERYTHING HERE IS METRES (contract v6 Nr. 2 — the fraction system is
    deleted, there is no reader for it left):

    * ``x``/``y`` = the room's MIN CORNER in the LOCATION-LOCAL frame (origin
      = the anchor pin, axes as § A1.1 — the frame ``map3d.boundary`` uses),
      so negative values are ordinary;
    * ``w``/``d`` = the rectangle's size in metres, both > 0;
    * ``outline`` points and their curve control points = metres relative to
      the room's OWN min corner, i.e. spanning 0…w / 0…d;
    * ``markers[].at``, ``props[].at`` and ``model_at`` = metres relative to
      that same min corner.

    Only the ``at`` of an OPENING stays a fraction: it runs along one edge,
    and an edge-relative ratio is not a world size.

    ``outline`` is auto-closed (no repeated closing point) and wound clockwise
    in screen coordinates (y down). Absent = the rectangle itself, i.e. the
    implicit box with edge indices 0=N, 1=E, 2=S, 3=W. x/y/w/d ALWAYS carry
    the derived bounding box, so a client that only knows rectangles keeps
    working.
    """
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    x, y = _metre(raw.get("x")), _metre(raw.get("y"))
    w, d = _metre(raw.get("w")), _metre(raw.get("d"))
    if x is None or y is None or w is None or d is None:
        return {}
    if not (w > 0 and d > 0):
        return {}
    out["x"] = x
    out["y"] = y
    out["w"] = w
    out["d"] = d
    # Drawn room hull (plan-room-props.md): a polygon that replaces the plain
    # rectangle. The points are METRES relative to the room's min corner and
    # the bounding box is x/y/w/d — a hand-posted payload whose points do not
    # span [0,w]×[0,d] is shifted/resized here and the difference folded into
    # x/y/w/d, so those ALWAYS describe the real bounding box.
    ol = raw.get("outline")
    if isinstance(ol, list) and 3 <= len(ol) <= 32:
        pts: List[List[float]] = []
        ok = True
        for pt in ol:
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                ok = False
                break
            try:
                p = [float(pt[0]), float(pt[1])]
            except (TypeError, ValueError):
                ok = False
                break
            prev = pts[-1] if pts else None
            if prev and abs(p[0] - prev[0]) < 1e-6 and abs(p[1] - prev[1]) < 1e-6:
                continue
            pts.append(p)
        # The hull is auto-closed — an explicit closing point is redundant.
        while len(pts) > 1 and abs(pts[-1][0] - pts[0][0]) < 1e-6 \
                and abs(pts[-1][1] - pts[0][1]) < 1e-6:
            pts.pop()
        if ok and len(pts) >= 3:
            shoelace = sum(pts[i][0] * pts[(i + 1) % len(pts)][1]
                           - pts[(i + 1) % len(pts)][0] * pts[i][1]
                           for i in range(len(pts)))
            if abs(shoelace) / 2 >= 1e-4:
                # Curved edges (plan-area-detail-scenes.md): the outline stays
                # the plain CONTROL polygon; curves are the parallel sparse
                # list ``outline_curves`` (one quadratic-bezier control point
                # per edge, in the room's own metres like the points). They
                # only survive when no outline point was dropped above — a
                # dropped point would silently shift every edge index under
                # them.
                curves = curve_map(raw.get("outline_curves"), len(pts)) \
                    if len(pts) == len(ol) else {}
                # The bbox invariant covers the DELIVERED geometry: fold over
                # the TESSELLATED points, so a curve bulging past the control
                # polygon still ends up inside x/y/w/d.
                shape, _ = tessellate(
                    pts, [{"edge": e, "c": list(c)} for e, c in curves.items()])
                min_u = min(p[0] for p in shape)
                max_u = max(p[0] for p in shape)
                min_v = min(p[1] for p in shape)
                max_v = max(p[1] for p in shape)
                span_u = max_u - min_u
                span_v = max_v - min_v
                folded = True
                if (abs(min_u) > 1e-6 or abs(max_u - out["w"]) > 1e-6
                        or abs(min_v) > 1e-6 or abs(max_v - out["d"]) > 1e-6):
                    # In metres the fold is a pure TRANSLATION: the hull keeps
                    # its size, only the origin of the room's own frame moves
                    # onto the hull's min corner (the fraction era had to
                    # rescale here, which is exactly the mechanic v6 deleted).
                    new_w = round(span_u, 2)
                    new_d = round(span_v, 2)
                    new_x = _metre(out["x"] + min_u)
                    new_y = _metre(out["y"] + min_v)
                    # A hull with no extent is not a room; a hull larger than
                    # the plan clamp is dropped, not silently cut.
                    if (0 < new_w <= _PLAN_MAX_M and 0 < new_d <= _PLAN_MAX_M
                            and new_x is not None and new_y is not None):
                        out["x"] = new_x
                        out["y"] = new_y
                        out["w"] = new_w
                        out["d"] = new_d
                        pts = [[p[0] - min_u, p[1] - min_v] for p in pts]
                        curves = {e: (c[0] - min_u, c[1] - min_v)
                                  for e, c in curves.items()}
                    else:
                        folded = False
                if folded:
                    # Clockwise in screen coordinates (y down) = positive
                    # shoelace sum.
                    if shoelace < 0:
                        pts.reverse()
                        # Edge i (v[i]→v[i+1]) becomes edge n-2-i in the
                        # reversed indexing; the control point itself is a
                        # position and stays.
                        n = len(pts)
                        curves = {(n - 2 - e) % n: c for e, c in curves.items()}
                    out["outline"] = [[round(p[0], 2), round(p[1], 2)]
                                      for p in pts]
                    if curves:
                        # A quadratic control point legitimately sits OUTSIDE
                        # the hull (a road bend), so it gets the plain plan
                        # clamp rather than the bbox — the same ±500 m every
                        # other stored length lives in.
                        out["outline_curves"] = [
                            {"edge": e, "c": [_metre(c[0]), _metre(c[1])]}
                            for e, c in sorted(curves.items())
                            if _metre(c[0]) is not None
                            and _metre(c[1]) is not None]
    try:
        out["level"] = int(raw.get("level") or 0)
    except (TypeError, ValueError):
        out["level"] = 0
    rot = raw.get("rotation")
    if rot is not None and f"{rot}".strip() != "":
        try:
            out["rotation"] = int(round(float(rot))) % 360
        except (TypeError, ValueError):
            pass
    # AV3D-12: the room is shown permanently, independent of the interior
    # view — for outdoor rooms that are not part of the building model.
    if raw.get("always_visible"):
        out["always_visible"] = True
    # Diorama clipping (§ B1 ``clip_outline``): opt-in per room — the renderer
    # discards model fragments outside the room's shell, so a diorama that
    # overhangs its floor plan (it scales by its real width, § B2a) is cut
    # at the shell.
    if raw.get("clip_model"):
        out["clip_model"] = True
    # ``relief_flat`` IS GONE with the scene's own relief (E5a): there is no
    # per-location height field left for a room to opt out of, and a room that
    # wants level ground under it says so by being on a BUILT location, whose
    # plot the bake planes flat (§ G5).
    #
    # HOW WIDE THIS FLOOR'S TRANSITION IS, in metres (E5a, § G3): a level-0
    # room floor is a LAYER of the ground now (``core.terrain_layers``), and
    # ``edge_blend_m`` is the width over which it gives way to the layer under
    # it. 0…8 m, and the DEFAULT IS 0 — the hard cut, because a floor is drawn
    # and not grown. It goes through the layer module's own sanitizer rather
    # than ``_metre``: 0 is a VALUE here and has to survive a save.
    from app.core.terrain_layers import EDGE_BLEND_KEY, sanitize_edge_blend
    blend = sanitize_edge_blend(raw.get(EDGE_BLEND_KEY))
    if blend is not None:
        out[EDGE_BLEND_KEY] = blend
    # A ROOM HAS NO WATER FIELDS ANY MORE (W1, 2026-08-21). ``water_level``,
    # ``water_depth_m`` and ``shore_ramp_m`` were the E5b per-room sliders of the
    # zone-water carve; that carve is deleted, so the three keys are dropped on
    # the way in without a fallback reader. Water is painted on the MAP, where
    # one polygon owns its mirror, its bed and its flow — and a room that lies on
    # painted water shows a REFERENCE to it in the floor plan
    # (``scene_recipe._floor_plan`` → ``map_water``), derived by containment and
    # never stored, so there is no such thing as a dangling water reference.
    # No recipe walls for this room: open zones, pavilions, areas inside an
    # area model. The server then emits no `walls` entries for it at all, so
    # both renderers follow without knowing the flag. Openings stay editor
    # data (the 2D plan keeps drawing them), the plate is unaffected.
    if raw.get("no_walls"):
        out["no_walls"] = True
    # Diorama-model placement IN THE PLAN (2026-07-24): the room's 3D model
    # is positioned like a prop — ``model_at`` = anchor point in METRES from
    # the room's min corner (absent = centred, today's behaviour) and
    # ``model_offset_y`` = height in metres. This REPLACES the per-model
    # sidecar offset for rooms (values migrate by hand; buildings keep their
    # sidecar offsets).
    mat = raw.get("model_at")
    if isinstance(mat, (list, tuple)) and len(mat) == 2:
        mx, my = _metre(mat[0]), _metre(mat[1])
        if mx is not None and my is not None:
            out["model_at"] = [mx, my]
    moy = raw.get("model_offset_y")
    if moy is not None and f"{moy}".strip() != "":
        try:
            out["model_offset_y"] = round(max(-25.0, min(25.0, float(moy))), 3)
        except (TypeError, ValueError):
            pass
    # Where the room's FLOOR sits, in REAL metres relative to its storey.
    # Since "Ein Boden" (§ A16.9) this is its ONLY job: a FINE TRIM of one
    # room, lifting what stands in it. Its two old side jobs are gone — there
    # is no second ground left to compensate (storey 0 IS the terrain), and
    # the waterline of a water floor is ``water_level`` above, which actually
    # moves the bake. Everything in the room still rides along: walls, props,
    # markers and the diorama.
    fo = raw.get("floor_offset_y")
    if fo is not None and f"{fo}".strip() != "":
        try:
            v = round(max(-25.0, min(25.0, float(fo))), 3)
            if v:
                out["floor_offset_y"] = v
        except (TypeError, ValueError):
            pass
    markers = _sanitize_markers(raw.get("markers"))
    if markers:
        out["markers"] = markers
    # Room shell (plan-room-props.md): per-room surface kinds + openings. Both
    # are deterministic + admin-edited (no LLM); the client derives walls from
    # the rectangle/polygon edges × storey height and splits them around the
    # openings.
    surf = raw.get("surfaces")
    if isinstance(surf, dict):
        surfaces: Dict[str, str] = {}
        for key in ("floor", "wall"):
            val = surf.get(key)
            if isinstance(val, str) and val.strip():
                surfaces[key] = val.strip()
        # A FLOOR KIND MAY NOT BE WATER (W1, 2026-08-21). Water is a thing of
        # the MAP now: it carries its own mirror, bed and flow and it carves the
        # one heightfield. A room floor that named a water kind used to be a
        # second, weaker water with its own bake stage, and stripping it here —
        # loudly, at the one write path — is what makes that impossible rather
        # than merely discouraged. ONE predicate decides it, the same one the
        # layer table asks (``terrain_types.is_water_kind``).
        floor_kind = surfaces.get("floor")
        if floor_kind:
            from app.core.terrain_types import is_water_kind
            if is_water_kind(floor_kind):
                logger.warning("room layout: floor kind %r is water — dropped; "
                               "water belongs on the map (W1)", floor_kind)
                surfaces.pop("floor", None)
        if surfaces:
            out["surfaces"] = surfaces
    ops = raw.get("openings")
    if isinstance(ops, list):
        openings = []
        for op in ops:
            clean = _sanitize_opening(op)
            if clean:
                openings.append(clean)
        if openings:
            out["openings"] = openings[:50]
    # An integer edge is a polygon edge INDEX — it only exists if the hull has
    # that many edges (n points = n edges; without an outline the implicit unit
    # square has 4). Letter edges ('N'|'S'|'E'|'W') are untouched. Openings on
    # CURVED edges are rejected (v1 decision, plan-area-detail-scenes.md) —
    # boundary pass-throughs handle the road case.
    if out.get("openings"):
        edge_count = len(out["outline"]) if out.get("outline") else 4
        curved = {c["edge"] for c in out.get("outline_curves") or []}
        kept = [o for o in out["openings"]
                if not (isinstance(o.get("edge"), int)
                        and (o["edge"] >= edge_count or o["edge"] in curved))]
        if kept:
            out["openings"] = kept
        else:
            out.pop("openings")
    placements = _sanitize_props(raw.get("props"))
    if placements:
        out["props"] = placements
    lights = sanitize_room_lights(raw.get("lights"))
    if lights:
        out["lights"] = lights
    return out


#: How many lights without a model one room (or the ground) may carry.
MAX_ROOM_LIGHTS = 40


def sanitize_room_lights(raw: Any) -> List[Dict[str, Any]]:
    """Lights WITHOUT a model in one carrier (Paket 3, ``rooms[].layout.lights``,
    contract § C3 v24): coloured fill light, a light cone out of a door, the
    glow of a sign that has no mesh. ``at`` is METRES in the carrier's
    frame exactly like a prop placement's (room min corner, or the location
    frame on the ground — § A13a), ``height_m`` metres above the carrier's
    floor; the light itself is :func:`light_spec.sanitize_fields` (a model-less
    light starts without a halo). A light without a usable colour or ``at``
    is dropped on its own; capped at :data:`MAX_ROOM_LIGHTS`."""
    if not isinstance(raw, list):
        return []
    from app.core import light_spec
    out: List[Dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        fields = light_spec.sanitize_fields(entry, glow_default=light_spec.GLOW_DEFAULT_FREE)
        at = entry.get("at")
        if fields is None or not isinstance(at, (list, tuple)) or len(at) != 2:
            continue
        try:
            ax, az = float(at[0]), float(at[1])
            h = float(entry.get("height_m", light_spec.HEIGHT_DEFAULT_M))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(ax) and math.isfinite(az) and math.isfinite(h)):
            continue
        lo, hi = light_spec.LIMITS["height_m"]
        clean: Dict[str, Any] = {"id": _place_id(entry.get("id")),
                                 "at": [round(ax, 3), round(az, 3)],
                                 "height_m": round(min(hi, max(lo, h)), 3)}
        label = str(entry.get("label") or "").strip()[:60]
        if label:
            clean["label"] = label
        clean.update(fields)
        out.append(clean)
        if len(out) >= MAX_ROOM_LIGHTS:
            break
    return out


def _place_ref(raw: Any) -> str:
    """A place id in STORED SHAPE, or ``""`` — lower-cased to ``[a-z0-9]`` and
    cut to 16 chars.

    The shaping half of :func:`_place_id`, for the places that REFER to one
    (``props[].on``): a reference that shapes to nothing must stay nothing, or
    a freshly minted id would send the reader looking for a support nobody
    ever placed."""
    return re.sub(r"[^a-z0-9]", "", str(raw or "").lower())[:16]


def _place_id(raw: Any) -> str:
    """The stable id of a place (marker or placement): the stored one in
    :func:`_place_ref` shape — or a fresh one when nothing usable was sent, so
    every stored place can be held by name."""
    from app.core.places_migration import new_place_id
    return _place_ref(raw) or new_place_id()


def _capacity(raw: Any) -> int:
    """How many figures a marker seats, 1..8 (a bench, a row of stools)."""
    try:
        return max(1, min(8, int(raw)))
    except (TypeError, ValueError):
        return 1


def _spacing(raw: Any) -> float:
    """Metres between two slots of one marker, 0.2..3.0 (default 0.6 = one
    person's width on a bench)."""
    try:
        return round(max(0.2, min(3.0, float(raw))), 2)
    except (TypeError, ValueError):
        return 0.6


def _slot_axis(raw: Any) -> float:
    """Degrees the ROW of slots stands against the marker's facing, 0..180
    (default 90 = ACROSS it, a bench running sideways).

    It is a value and not a rule because "across the facing" only holds for a
    pose that stands or sits UPRIGHT. A lying pose puts the body itself across
    the facing, so a 90° row runs down the body and two sleepers land
    head-to-foot; 0° lays the row along the facing and puts them side by side.
    180° is 0° with the slots in the other order, which is why the range stops
    there — a row is an axis, not a direction."""
    try:
        return round(max(0.0, min(180.0, float(raw))), 1)
    except (TypeError, ValueError):
        return 90.0


def _sanitize_markers(raw: Any) -> List[Dict[str, Any]]:
    """Place markers (schnittstellen-3d.md § B, plan-posen-plaetze.md): the
    spots of a layout a figure can take. ``at`` = METRES in the frame of
    whatever carries the layout — the room's min corner for a room, the
    LOCATION's own frame for the ground (§ A13a) — and ``group`` the PLACE
    TYPE from the pose catalog (``pose_catalog.get_groups()`` — today
    seat, lie, ground, stand; an admin may add one, so nothing here assumes a
    fixed set). A marker no longer names a clip: which pose
    plays there is the character's business, the marker only says what kind
    of place it is. ``id`` is stable (kept verbatim, else generated) so a
    deleted neighbour never renumbers it.

    Optional per marker: ``capacity`` (2..8 → a bench; the scene composes
    that many slots ``spacing_m`` apart, in a row ``slot_axis`` degrees off
    the facing — 90° = across it), ``rotation`` =
    the figure's facing in degrees (0 = south, 90 = east, 180 = north, 270 =
    west; absent = the client's face-the-neighbours default), ``offset_y``
    (metres, ± — ADDITIVE to the client-sampled surface height under the
    marker) and the two TILT axes ``tilt``/``roll`` (degrees, ±90): a figure
    lying on a slope or leaning against something is not upright, and facing
    alone cannot say that (user finding 2026-07-28 — lying slightly angled on
    the sand). At most 50.

    A group the catalog does not know is KEPT verbatim and reported
    (plan-platztypen.md E2). It is not corrected and it does not fall back to
    a neighbouring group — the stored value is the author's, and guessing at
    it would hide the typo instead of showing it. What the warning buys is a
    trace: further down the line :mod:`app.core.scene_recipe` drops such a
    marker from the scene AND from the place inventory, and without a line in
    the log that reads as an empty room rather than as a mistake.
    """
    if not isinstance(raw, list):
        return []
    from app.core.pose_catalog import get_groups
    known = get_groups()
    markers: List[Dict[str, Any]] = []
    for m in raw:
        if not isinstance(m, dict):
            continue
        at = m.get("at")
        group = str(m.get("group") or "").strip().lower()
        if not group or not isinstance(at, (list, tuple)) or len(at) != 2:
            continue
        if group not in known:
            logger.warning(
                "layout marker %s: the pose catalog has no place type %r — "
                "the marker is stored as it is, but the scene will drop it",
                m.get("id") or "<new>", group)
        au, av = _metre(at[0]), _metre(at[1])
        if au is None or av is None:
            continue
        entry: Dict[str, Any] = {"id": _place_id(m.get("id")), "group": group,
                                 "at": [au, av]}
        cap = _capacity(m.get("capacity"))
        if cap > 1:
            entry["capacity"] = cap
            entry["spacing_m"] = _spacing(m.get("spacing_m"))
            entry["slot_axis"] = _slot_axis(m.get("slot_axis"))
        rot = m.get("rotation")
        if rot is not None and f"{rot}".strip() != "":
            try:
                entry["rotation"] = int(round(float(rot))) % 360
            except (TypeError, ValueError):
                pass
        off = m.get("offset_y")
        if off is not None and f"{off}".strip() != "":
            try:
                entry["offset_y"] = round(max(-5.0, min(5.0, float(off))), 3)
            except (TypeError, ValueError):
                pass
        for axis in ("tilt", "roll"):
            val = m.get(axis)
            if val is None or f"{val}".strip() == "":
                continue
            try:
                deg = round(max(-90.0, min(90.0, float(val))), 1)
            except (TypeError, ValueError):
                continue
            if deg:
                entry[axis] = deg
        markers.append(entry)
    return markers[:50]


def _sanitize_props(raw: Any) -> List[Dict[str, Any]]:
    """Prop placements (plan-room-props.md): the furnishing as single objects
    from the prop library. REAL-SIZE RULE — a placement never scales the prop;
    the client sizes it from the PROP's own dims, so only position/yaw/height
    live here — plus a stable ``id`` and an optional ``label`` (a placement is
    a place a character can hold by name, plan-posen-plaetze.md). ``at`` is METRES in the carrier's frame (room min corner, or
    the LOCATION frame on the ground — § A13a).

    A placement may additionally SCATTER (plan-area-detail-scenes.md,
    2026-08-02 redesign: scatter is a placement property, not a separate
    room list): ``scatter_count`` copies of the prop are thrown over the
    area from ``scatter_seed`` at compose time; the placement itself stays as
    the manually positioned anchor. Σ scatter_count ≤ 120 per carrier, on top
    of the ≤ 100 manual placements.

    It may also be CUT (``cut_keep``/``cut_side``, § B2 addendum 2026-08-23):
    half a table against a wall is this table with a clipping plane through it,
    not a second library entry.

    A placement may STAND ON another one (``on``, decision E1 of
    plan-furnish-v2.md): "the candle on the table" is a relation, not a height.
    ``on`` names another entry of the SAME list by its ``id``, and the child's
    three pose fields are then read in the SUPPORT's frame —

    * ``at: [dx, dz]`` = metres from the support's placement point, in its
      UNTURNED frame (+x = its width axis, +z = its depth axis),
    * ``yaw`` = degrees RELATIVE to the support's heading,
    * ``offset_y`` = trim ABOVE the support's top surface (0 = exactly on it),

    — so moving the support moves everything on it and the height is the
    stacking rule (``props.stack_on_support``). The turn that leaves the child
    frame is the RENDERER's ``R_y(+yaw)``, the same matrix
    ``room_recipe.compose_prop_marker`` applies to a marker of that support
    (§ B2 step 4, E4): the child stands on the support's MESH, and the mesh
    turns with ``rotation.y = +rad(yaw)``. Chains are allowed (mug on tray on
    table) up to ``room_recipe.ON_MAX_DEPTH``. The composition into room metres
    happens ONCE, in ``room_recipe.compose_on_chain``; what is stored here
    stays relative.

    A LINK THAT DOES NOT HOLD never costs the placement: an unknown id, a
    self-reference, a circle or a chain that runs too deep loses only the
    ``on`` — the piece keeps its place, composed through whatever part of the
    chain WAS valid, and a warning names it.

    What a prop's texture slots SHOW is not a placement statement (D3): the
    picture is chosen where the prop is built, so a placement carries no
    values of its own and one that still brings some simply loses them here.
    """
    if not isinstance(raw, list):
        return []
    from app.core.props import CUT_KEEP_MIN, safe_prop_id
    placements: List[Dict[str, Any]] = []
    scatter_total = 0
    for p in raw:
        if not isinstance(p, dict):
            continue
        # Format check only, NEVER an existence check: the world lives in
        # the DB, props are files — a dangling id renders as a placeholder
        # on the client instead of silently losing the placement.
        pid = safe_prop_id(str(p.get("prop_id") or ""))
        at = p.get("at")
        if not pid or not isinstance(at, (list, tuple)) or len(at) != 2:
            continue
        au, av = _metre(at[0]), _metre(at[1])
        if au is None or av is None:
            continue
        entry: Dict[str, Any] = {"prop_id": pid, "at": [au, av]}
        # A placement is a PLACE too (plan-posen-plaetze.md): its markers are
        # addressed as "<placement.id>/<marker.id>", so the id must survive
        # every re-save, and an optional label names the piece in a chip.
        entry["id"] = _place_id(p.get("id"))
        label = str(p.get("label") or "").strip()[:60]
        if label:
            entry["label"] = label
        # Placement provenance is distinct from the published-list selector.
        # Exported dependencies retain it through room/building/ground saves.
        for key in ("variant_uid", "definition_revision"):
            value = p.get(key)
            if isinstance(value, str) and value:
                entry[key] = value
        if p.get("action_dependency_invalid") is True:
            entry["action_dependency_invalid"] = True
        if p.get("support_reason") in ("unknown", "self", "cycle", "depth"):
            entry["support_reason"] = p["support_reason"]
        # WHAT THIS PIECE STANDS ON (E1) — an id of this same list. Whether it
        # names one is decided after the whole list is read: ids are minted in
        # this very pass, so the reference can only be resolved against the
        # finished set.
        on = _place_ref(p.get("on"))
        if on:
            entry["on"] = on
        elif p.get("on"):
            entry["support_reason"] = "unknown"
        yaw = p.get("yaw")
        if yaw is not None and f"{yaw}".strip() != "":
            try:
                v = round(float(yaw) % 360, 1)
                entry["yaw"] = int(v) if float(v).is_integer() else v
            except (TypeError, ValueError):
                pass
        off = p.get("offset_y")
        if off is not None and f"{off}".strip() != "":
            try:
                entry["offset_y"] = round(max(-5.0, min(5.0, float(off))), 3)
            except (TypeError, ValueError):
                pass
        # THE DEPTH CUT (§ B2 addendum 2026-08-23): how much of the prop's
        # DEPTH survives, and from which side. Half a table against a wall is
        # a placement property, not a second prop — the mesh is cut by a
        # clipping plane at render time, so the library keeps ONE table.
        # A whole prop is the statement of ABSENCE: keep 1.0 (and anything
        # unusable) writes no key, exactly like ``ground_offset_m``.
        keep = p.get("cut_keep")
        if keep is not None and f"{keep}".strip() != "":
            try:
                v = round(max(CUT_KEEP_MIN, min(1.0, float(keep))), 3)
            except (TypeError, ValueError):
                v = 1.0
            if v < 1.0:
                entry["cut_keep"] = v
                # Which HALF REMAINS. "front" is the side the plan draws at
                # the top of an unturned footprint (local −z), "back" the
                # bottom (local +z); the plane turns with the placement yaw.
                entry["cut_side"] = ("front" if str(p.get("cut_side") or "")
                                     .strip().lower() == "front" else "back")
        # WHICH model variant this placement shows (E2.3): a POSITION in the
        # prop's active variant list, resolved by ``scene_recipe._variant_index``
        # (out of range wraps, so a deleted mesh never makes a placement
        # disappear). Only a manual placement carries it — a scattered copy
        # derives its variant from the seed at compose time.
        var = p.get("variant")
        if var is not None and f"{var}".strip() != "":
            try:
                entry["variant"] = max(0, int(var))
            except (TypeError, ValueError):
                pass
        # Its own small motion (Paket 6); an unusable one is dropped like every other field here.
        if p.get("motion") is not None:
            from app.core.small_motion import clean_placement
            try:
                entry["motion"] = clean_placement(p["motion"])
            except ValueError:
                pass
        # Scatter fields survive only complete (count + seed) and within
        # the budget — a truncated count keeps what still fits.
        try:
            sc_count = int(p.get("scatter_count"))
            sc_seed = int(p.get("scatter_seed")) & 0xFFFFFFFF
        except (TypeError, ValueError):
            sc_count = 0
            sc_seed = 0
        if sc_count >= 1:
            sc_count = min(sc_count, 120 - scatter_total)
            if sc_count >= 1:
                entry["scatter_count"] = sc_count
                entry["scatter_seed"] = sc_seed
                scatter_total += sc_count
                sp = p.get("scatter_spacing_m")
                if sp is not None and f"{sp}".strip() != "":
                    try:
                        v = round(max(0.0, min(5.0, float(sp))), 2)
                        if v:
                            entry["scatter_spacing_m"] = v
                    except (TypeError, ValueError):
                        pass
        placements.append(entry)
    kept = placements[:100]
    _resolve_prop_parents(kept)
    return kept


def _resolve_prop_parents(placements: List[Dict[str, Any]]) -> None:
    """Check every ``on`` of a finished placement list and repair the ones that
    do not hold — in place.

    Run AFTER the list is complete (the ids are minted in the same pass, and
    the 100-placement cap may have taken a support with it). The chain
    arithmetic is not repeated here: :func:`room_recipe.compose_on_chain` is the
    one place that resolves a parent link, and it is asked with an EMPTY
    library (``facts`` answers ``{}``) because the repair needs only the XZ
    composition — a fallback position, never a height.

    A link that fails leaves the piece exactly where it was drawn: composed
    through the valid part of its chain into plain metres, ``on`` gone, one
    warning per placement naming the id and the reason.
    """
    from app.core.room_recipe import compose_on_chain
    if not any(p.get("on") for p in placements):
        return
    for entry, composed in zip(placements,
                               compose_on_chain(placements, lambda p, v: {})):
        if not entry.get("on") or composed["on"]:
            continue
        logger.warning("prop placement %s drops 'on' %r (%s)", entry["id"],
                       entry["on"], composed["reason"])
        entry.pop("on", None)
        # Drawing may keep the flattened fallback, but actions must not mistake
        # a broken dependency for an intentionally floor-mounted placement.
        entry["support_reason"] = composed["reason"]
        au, av = _metre(composed["at"][0]), _metre(composed["at"][1])
        if au is not None and av is not None:
            entry["at"] = [au, av]
        yaw = round(float(composed["yaw"]) % 360, 1)
        if yaw:
            entry["yaw"] = int(yaw) if float(yaw).is_integer() else yaw
        else:
            entry.pop("yaw", None)


# Everything a ROOM layout may carry and the ground layout may not (§ A13a).
# Named explicitly so the log line can say what was thrown away — a silently
# vanishing outline costs the author their work.
_GROUND_FORBIDDEN = (
    "x", "y", "w", "d", "outline", "outline_curves", "openings", "surfaces",
    "level", "rotation", "model_at", "model_offset_y", "floor_offset_y",
    "always_visible", "no_walls", "clip_model", "edge_blend_m",
)


def sanitize_ground_layout(raw: Any) -> Dict[str, Any]:
    """The REDUCED layout of the ground room (§ A13a) — props and markers,
    nothing else.

    The ground is the surface no room takes up: it has no rectangle, so it
    has no min corner either, and ``props[].at`` / ``markers[].at`` are
    LOCATION-LOCAL METRES directly (the frame ``map3d.boundary`` lives in).
    Everything a room's geometry consists of is meaningless here and is
    dropped WITH A LOG LINE — the placements survive; a hand-posted outline
    does not turn the yard into a room.

    Empty result means "no layout": a ground carrying neither a placement nor
    a marker is exactly the ground of § A13 and stores nothing at all.
    """
    if not isinstance(raw, dict):
        return {}
    stripped = [key for key in _GROUND_FORBIDDEN if key in raw]
    if stripped:
        logger.info("ground layout: dropped room-geometry field(s) %s — the "
                    "ground has no rect, its frame IS the location (§ A13a)",
                    ", ".join(stripped))
    out: Dict[str, Any] = {}
    placements = _sanitize_props(raw.get("props"))
    if placements:
        out["props"] = placements
    lights = sanitize_room_lights(raw.get("lights"))
    if lights:
        out["lights"] = lights
    markers = _sanitize_markers(raw.get("markers"))
    if markers:
        out["markers"] = markers
    return out


def safe_window_style_id(value: Any) -> str:
    """Keep only catalog window style ids."""
    from app.core.window_styles import load_window_styles
    value = str(value or "").strip()
    return value if value in load_window_styles() else ""


def safe_door_style_id(value: Any) -> str:
    """Keep an existing shipped door style id, or the unselected empty id."""
    from app.core.door_styles import load_door_styles
    value = value.strip() if isinstance(value, str) else ""
    return value if value in load_door_styles() else ""


def _sanitize_opening(raw: Any) -> Optional[Dict[str, Any]]:
    """Whitelist + coerce ONE wall opening (door / window / passage). Returns
    None for an invalid entry so the caller can drop it individually.

    - ``edge``: 'N'|'S'|'E'|'W' (rectangle) OR an int >= 0 (polygon edge index),
    - ``at``: 0..1 along the edge (centre of the opening) — the ONE ratio the
      metric wave (v6 Nr. 2) deliberately left alone: it is relative to an
      edge, not a size in the world,
    - ``width_m`` / ``height_m``: 0.4..10 m,
    - ``sill_m``: 0..3 m (door = 0, window ≈ 0.9), default 0,
    - ``type``: 'door' | 'window' | 'passage',
    - ``to`` (optional str): connectivity target (room id or 'outside'),
    - ``prop_id`` (optional str): a frame/leaf prop scaled onto the opening,
    - ``door_prop`` (optional): only ``'none'`` — "nothing in this door",
      which is what keeps the LOCATION's ``default_door_prop_id`` out of it
      AND, since 2026-08-29, the plain leaf with it: the hole stays an empty
      gap (``scene_recipe.door_has_leaf``). An absent field means "nothing
      chosen", i.e. the default applies — and where the location names no
      door prop, that is the plain leaf (``scene_recipe.door_prop_id``),
    - ``hinge`` (optional): ``'left'`` | ``'right'``, the side the door prop
      turns about, read against the doorway's own direction; absent = left.

    What the door prop SHOWS is no statement of the opening either (D3) — it
    belongs to the prop, so an opening that still brings ``slot_values`` loses
    them here, exactly like a room placement.
    """
    if not isinstance(raw, dict):
        return None
    edge = raw.get("edge")
    edge_val: Any = None
    if isinstance(edge, str) and edge.strip().upper() in ("N", "S", "E", "W"):
        edge_val = edge.strip().upper()
    else:
        try:
            ei = int(edge)
        except (TypeError, ValueError):
            return None
        if ei < 0:
            return None
        edge_val = ei
    typ = str(raw.get("type") or "").strip().lower()
    if typ not in ("door", "window", "passage"):
        return None
    try:
        at = float(raw.get("at"))
        width_m = float(raw.get("width_m"))
        height_m = float(raw.get("height_m"))
    except (TypeError, ValueError):
        return None
    if not (0.4 <= width_m <= 10.0 and 0.4 <= height_m <= 10.0):
        return None
    sill = raw.get("sill_m", 0)
    try:
        sill_m = float(sill) if sill is not None and f"{sill}".strip() != "" else 0.0
    except (TypeError, ValueError):
        sill_m = 0.0
    sill_m = min(max(sill_m, 0.0), 3.0)
    out: Dict[str, Any] = {
        "edge": edge_val,
        "at": round(min(max(at, 0.0), 1.0), 4),
        "width_m": round(width_m, 3),
        "height_m": round(height_m, 3),
        "sill_m": round(sill_m, 3),
        "type": typ,
    }
    to = raw.get("to")
    if isinstance(to, str) and to.strip():
        out["to"] = to.strip()
    prop_id = raw.get("prop_id")
    if isinstance(prop_id, str) and prop_id.strip():
        out["prop_id"] = prop_id.strip()
    # THE THREE-VALUED DOOR PROP (2026-08-27): only the explicit "none" is
    # stored — every other value is "nothing chosen", and that is the state
    # the location default fills.
    if str(raw.get("door_prop") or "").strip().lower() == "none":
        out["door_prop"] = "none"
    window_style = safe_window_style_id(raw.get("window_style"))
    if typ == "window" and window_style:
        out["window_style"] = window_style
    door_style = safe_door_style_id(raw.get("door_style"))
    if door_style:
        out["door_style"] = door_style
    hinge = str(raw.get("hinge") or "").strip().lower()
    if hinge in ("left", "right"):
        out["hinge"] = hinge
    return out


def _sanitize_event_settings(settings: Any) -> Dict[str, Any]:
    """Keep category absence distinct from an explicitly empty effects map."""
    if not isinstance(settings, dict):
        return {}
    result = dict(settings)
    if "stat_effects" in result:
        raw = result["stat_effects"]
        sanitized = {}
        if isinstance(raw, dict):
            for category, effects in raw.items():
                if category not in ("ambient", "social", "disruption", "danger") or not isinstance(effects, dict):
                    continue
                sanitized[category] = {}
                for key, amount in effects.items():
                    if not isinstance(key, str) or not key.strip():
                        continue
                    try:
                        sanitized[category][key.strip()] = max(-100, min(100, int(amount)))
                    except (TypeError, ValueError, OverflowError):
                        continue
        result["stat_effects"] = sanitized
    return result


def _sanitize_stat_rates(rates: Any) -> List[Dict[str, Any]]:
    """Keep at most ten valid, bounded hourly stat rates."""
    result = []
    for rate in rates if isinstance(rates, list) else []:
        if not isinstance(rate, dict) or not isinstance(rate.get("stat"), str):
            continue
        stat = rate["stat"].strip()
        if not stat:
            continue
        try:
            amount = int(rate.get("per_hour"))
        except (TypeError, ValueError, OverflowError):
            continue
        result.append({"stat": stat, "per_hour": max(-50, min(50, amount))})
        if len(result) == 10:
            break
    return result


def sanitize_ambience(raw: Any) -> Optional[Dict[str, Any]]:
    """Normalize room ambience; malformed input never prevents a save."""
    import math
    import re
    if raw is None:
        return None
    try:
        if not isinstance(raw, dict):
            raise ValueError("expected an object")
        daylight = float(raw.get("daylight", 1.0))
        if not math.isfinite(daylight):
            raise ValueError("daylight must be finite")
    except (TypeError, ValueError, OverflowError) as exc:
        logger.warning("room ambience dropped: %s", exc)
        return None
    daylight = min(1.0, max(0.0, daylight))
    tint = raw.get("tint")
    if tint is not None:
        if isinstance(tint, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", tint):
            tint = tint.lower()
        else:
            logger.warning("room ambience: invalid tint dropped: %r", tint)
            tint = None
    return None if daylight == 1.0 and tint is None else {"daylight": daylight, "tint": tint}


def _sanitize_rooms_layout(rooms: Any) -> Any:
    """Sanitize layouts and stat rates in every room dict in place (rooms
    pass through add_location verbatim otherwise). Invalid layouts are dropped.

    A CORRIDOR ROOM CARRIES NO LAYOUT AT ALL (spec § 2.1): its storey plate
    and hull are the location's, so anything a call puts under ``layout``
    there is dropped and logged.

    THE GROUND ROOM CARRIES A REDUCED LAYOUT (§ A13a): props and markers only,
    positioned in LOCATION-LOCAL metres. It still has no geometry of its own —
    a rect, an outline or an opening on the ground would put walls, a plate
    and doorways on the location's open surface, which the contract says it
    has none of — so ``sanitize_ground_layout`` strips those fields and keeps
    the placements. The floor-plan editor offers exactly that reduced set;
    this is the same rule for a hand-made API call.
    """
    if not isinstance(rooms, list):
        return rooms
    for room in rooms:
        if not isinstance(room, dict):
            continue
        if "ambience" in room:
            ambience = sanitize_ambience(room["ambience"])
            if ambience is None:
                room.pop("ambience", None)
            else:
                room["ambience"] = ambience
        if "stat_rates" in room:
            room["stat_rates"] = _sanitize_stat_rates(room["stat_rates"])
        if "layout" not in room:
            continue
        if is_floor_room(str(room.get("id") or "")):
            # A corridor has no geometry of its own (spec § 2.1): whatever an
            # API call put here is dropped, and logged so the author finds it.
            logger.info("room %s: layout dropped — corridor rooms carry none",
                        room.get("id"))
            room.pop("layout", None)
            continue
        if room.get("id") == GROUND_ROOM_ID:
            ground = sanitize_ground_layout(room.get("layout"))
            if ground:
                room["layout"] = ground
            else:
                room.pop("layout", None)
            continue
        lay = _sanitize_room_layout(room.get("layout"))
        if lay:
            room["layout"] = lay
        else:
            room.pop("layout", None)
    return rooms


# ``_require_scale_anchor`` is GONE with contract v6 Nr. 2: a room layout
# carries its own metres, so there is nothing left for a plan width to anchor.
# ``plan_width_m`` survives only as the DERIVED bounding-box width of the
# location boundary (see ``_sanitize_map3d``), never as a precondition.
