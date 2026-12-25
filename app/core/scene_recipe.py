"""Scene recipe (``shared/schnittstellen-3d.md`` part B) — the COMPLETE 3D
scene of one location as finished primitives.

⚠ Not to be confused with ``scene_photo.py`` (the rendered chat-scene image)
or with ``GET /play/scene`` (the chat perception of the avatar's room). This
module is pure GEOMETRY for the 3D map client and the Game-Admin floor-plan
preview.

Until v4 the same geometry rules lived three times — here, in the admin
preview (``FloorPlanPreview.tsx``) and in the 3D client. Every drift bug of
the last weeks came from that. From v4 on, **every geometry decision exists
exactly once: in this module**. The consumers own two generic routines only —
"build a primitive" and "place a model" — and no geometry decision of their
own.

What the composer emits (world coordinates throughout, ORIGIN = the
location's ANCHOR PIN — the consumer places the scene at the location's map
point; since v6 Nr. 2 that is also the frame every plan coordinate is STORED
in, so nothing is denormalized here):

- ``boundary`` — the location's footprint as a polygon in the scene frame
                (contract v6: the drawn outline, or the synthesized square of
                edge ``extent_m`` as its four corners),
- ``plates``  — the floors of the storeys ABOVE AND BELOW the ground: one
                contour plate per such level plus one floor plate per room on
                it. **Storey 0 has none** since "Ein Boden" E5a — the terrain
                IS the floor there, its material is the layer bake
                (``core.terrain_layers``) and its height is ``h_final``,
- ``floor_plan`` — the storey-0 rooms as polygons + floor kinds, so a consumer
                can place room spots and NPC stands without a plate to raycast
                against (E5a),
- ``walls``   — the building contour with its door gaps and the room shell
                walls already split around every opening. EVERY opening is
                cut the same way: a piece below it (a window's sill band), a
                LINTEL above it up to the top of the wall, and a PANE in the
                hole itself — glass for a window, a dark DOOR LEAF for a door.
                A door is a hole, not a slot up to the ceiling,
- ``extras``  — the elevator and staircase primitives (boxes; a stringer is
                the one box that carries a ``rotation``),
- ``style``   — the colours/opacities both renderers used to keep as copies,
- ``models``  — ONE spec form for building, room diorama and prop; the client
                runs the single ``place()`` routine of § B2 over it,
- ``figures``/``markers`` — the figure scale and every anchor point already
                resolved into world coordinates.

Numbers are NOT free here: every constant below is quoted from the contract
(``docs/schnittstellen-3d.md``, § A2/A3/A6 for the values, part B for the
payload shape) — that document, not this file, is where a value is changed.
When code and contract disagree, the CONTRACT wins.

The composer is pure: location dict + rooms in, primitives out. Loading
(world DB, model sidecars, scale anchor) is the route's job; the prop library
is read through ``room_recipe`` exactly as the room recipe does it.
"""

import math
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import (Any, Callable, Dict, FrozenSet, Iterable, Iterator, List,
                    Optional, Sequence, Set, Tuple, TypeVar)

from app.core.log import get_logger
from app.core.model_store import DEFAULT_TIER, variant_urls
from app.core.room_recipe import (SHARE_TOL_M, _WALKABLE_TYPES,
                                  compose_recipe, layout_rotation,
                                  room_transform)
# The ONE point-to-segment rule of the world (``polygon_distance`` reads the
# same one) — imported, never copied. ``world_geometry`` pulls in nothing of
# ours, so this stays a plain module import.
from app.core.world_geometry import point_segment_distance
from app.core import furnish_findings

logger = get_logger(__name__)

#: Code version of the scene geometry, mixed into :func:`_signature`.
#: Bump whenever the code that derives this payload changes its output for
#: unchanged data — otherwise the signature stays put after a pure code change
#: and every client keeps serving the old geometry until someone happens to
#: save the location.
#: 2 (2026-08-25): every opening keeps a LINTEL over it — a door no longer
#: reaches the top of the wall, and the hole it projects into the building
#: contour ends at the door's own height too.
#: 3 (2026-08-25): a door hole is filled by a DOOR LEAF — a thin dark plate
#: over its clear opening, the door's answer to a window's glass pane, so an
#: exterior door is visible as a door from outside.
#: 4 (2026-08-25): STAIRS — ``map3d.stairs`` becomes a flight of solid
#: ``stair_step`` boxes plus a ``stair_pad`` at each end, so a storey can be
#: reached on foot and the elevator is only the fallback.
#: 5 (2026-08-27): DOOR PROPS — a door opening may be filled by a PROP
#: instead of the flat leaf: a ``models[]`` spec with ``measure "fit"``,
#: hung on its HINGE edge so a renderer can swing it. The leaf wall stays in
#: ``walls[]`` (hull opening detection, ``hull_facts._edge_openings``, needs it) and says
#: ``door_prop`` so the renderers skip drawing it.
#: 6 (2026-08-27): BAKED MODEL SURFACES (spec-surface-height) — a diorama and
#: a prop tagged ``walkable`` carry the height lattice their mesh was baked
#: into (``surface``, plus ``walkable`` on the prop), so a figure stands on
#: the rock the model shows instead of on the land under it.
#: 8 (2026-08-28): a PROP MARKER NAMES ITS PLACEMENT (``markers[].anchor``) —
#: the anchor its mesh is put on the ground under, so the seat rises with the
#: bench on a slope instead of by the relief at its own point, and the only
#: link marker → mesh a renderer has (``models[].id`` is the shared prop id).
#: 9 (2026-08-29): A FLIGHT OF STAIRS IS DATA (``stairs[]``, Nachtrag
#: "Treppen (v2)") — run, rise, steps, the two landings and the footprint, so
#: no consumer re-derives them from the boxes; the floor a flight ARRIVES on
#: is cut open (``plates[].holes``); and both trigger pads clear their floor
#: by ``PROP_CLEARANCE`` instead of lying exactly on it.
#: 10 (2026-08-29): A ROOM MARKER NAMES ITS DIORAMA (``markers[].diorama``,
#: Nachtrag "Plätze auf Dioramen") — a place on a diorama has no placement of
#: its own, so the room model is the only mesh that can take its click, and
#: the marker is where the payload says so.
#: 11 (2026-09-08): PLACE TYPES ARE BODY SHAPES (plan-platztypen.md) —
#: ``bed``/``floor``/``counter`` are gone, ``lie`` and ``ground`` are new,
#: and a marker's ``group`` (with its ``root_drop``) is what a client colours
#: its glyph and drops its figure by. A cached scene would still speak the
#: old vocabulary, so the payload version moves with it.
#: 12 (2026-09-08): THE ROOT OFFSET IS A CONTACT HEIGHT — ``seat``/``lie``
#: were re-derived so the body part that meets the surface lands ON it
#: (buttocks, lowest lying point), not the hip joint
#: (``pose_catalog._load_groups``). Every seat and lying marker's
#: ``root_offset`` moved (0.544 -> 0.413, 0.128 -> 0.005) with nothing else
#: in the world changing, and the scene signature does not hash the pose
#: catalog — so a client on a cached scene would keep drawing sitters 13 cm
#: in the cushion until the version tells it to re-fetch.
#: 13 (2026-09-09): A STAIRCASE IS A STAIRCASE, NOT A WEDGE (plan: "Texturen
#: für Treppe und Aufzug") — the solid ``stair_step`` boxes are gone; a
#: flight is ``stair_tread`` + ``stair_riser`` per step and two sloped
#: ``stair_stringer`` boards, the first extras that carry a ``rotation``
#: (Euler XYZ, degrees, about the box centre). Every extra may carry a
#: ``texture_kind`` — a flight's from ``map3d.stairs[i].texture_kind``, the
#: elevator's opaque parts from ``map3d.elevator_kind`` — tiled by the
#: renderers exactly like a wall; without it the ``style`` colours apply.
#: 14 (2026-09-09): EVERY STOREY HAS A CORRIDOR (spec
#: 2026-09-09-etagen-flur-design) — the payload always carries a
#: ``corridors[]`` block (empty where no storey owns one), and the
#: ``no_building_entrance`` sentence names the door on the building
#: outline as the second way to seal a hallway ground floor. Unchanged
#: data therefore yields a different payload, so a cached scene has to
#: be re-fetched.
#: 15 (2026-10-19): Blender door models, casing anchors and double leaves.
#: 16 (2026-10-21): Blender window models with glass pane fallback.
#: 17 (2026-10-24): Prop variant lights and room ambience.
#: 18 (2026-10-25): Model-owned prop and room water regions.
#: 19 (2026-10-27): Action binding provenance and floor-only access projection.
#: 20 (2026-10-27): Preserve broken/stale support provenance in action bindings.
#: 21 (2026-10-31): Source-versioned model URLs and their scene change detection.
#: 22 (2026-11-27): default floor kind of closed rooms/plates = wooden_floor.
#: 23 (2026-12-16): a prop light carries ``points`` (one flame each); its own
#: ``offset_m``/``height_m`` are their mean.
#: 24 (2026-12-19, Paket 3): a light may be a spot (``kind``, ``dir_deg`` in
#: the location frame, ``pitch_deg``, ``cone_deg``), split into ``lamps[]``,
#: flicker ``neon``/``pulse``; model-less room lights in ``lights[]``; a hull
#: building spec carries ``window_glow``.
#: 25 (2026-12-20, Paket 4): a prop spec of a rain shelter carries
#: ``shelter: true``.
SCENE_RECIPE_VERSION = 25

# ── Contract constants (§ A2/A3/A6) ─────────────────────────────────────
# THERE IS NO REFERENCE SQUARE ANY MORE (contract v6 Nr. 2, the metric wave):
# every plan coordinate is stored in local metres, so nothing is denormalized
# on the way into this payload. What survives of the square is ``extent_m`` —
# the width of the location's bounding box (``map3d.plan_width_m``, derived
# from the drawn boundary) — as the box the location model fills, the edge of
# the terrain frame and the loading/viewport number the consumer contracts
# quote. One world metre IS one real metre everywhere (k = 1).
# The fallback edge for a location without a boundary of its own.
DEFAULT_EXTENT_M = 10.0
# Storey height in metres when the location does not declare one.
DEFAULT_STOREY_REAL_M = 3.0
# Level plate of a DECLARED STOREY (level != 0): extruded downward, top at
# level × storey + 0.08, 0.14 thick.
#
# STOREY 0 HAS NO PLATE SINCE "Ein Boden" E5a. Its floor is the world terrain:
# the height is ``h_final`` (stamped flat under a built location, § G5) and the
# material is the layer bake (§ G3). These two numbers are therefore the datum
# of an UPPER STOREY and of a BASEMENT, nowhere else — every L0 occurrence of
# 0.08/0.09/0.10 is gone, and ``scripts/smoke_scene_recipe.py`` keeps red
# counter-probes that say so.
LEVEL_PLATE_TOP = 0.08
LEVEL_PLATE_THICKNESS = 0.14
# Room floor plate: sits ABOVE the level plate (it overrides only its own
# area) — its top must clear the level plate's 0.08 top or it is buried
# under it (the old preview's 0.04 was exactly that drift; the client's
# 0.10 was the consistent value). The body is deliberately thin —
# thickness 0 is RESERVED for "texture only, no geometry" (§ A5).
ROOM_PLATE_TOP = 0.10
ROOM_PLATE_THICKNESS = 0.02
# Props stand ON the room plate, not on the abstract storey floor: bottom
# = plate top + this clearance (+ offset_y). Outdoor rooms have no
# plate — there the clearance sits on the storey/terrain level directly.
PROP_CLEARANCE = 0.01
# How far BELOW a marked surface a figure's root goes is a property of the
# PLACE TYPE the marker names — ``pose_catalog.get_groups()[group]["root_drop"]``
# × figure height (the measured numbers and their derivation sit at ``groups``
# in the catalog file). ONE source for the payload's ``root_offset`` and for
# every renderer alike; no viewer measures a pose to decide the height
# (finding 2026-08-21). A group without a drop touches at its root.
# Diorama clipping (§ B1): the shell polygon a room model may be cut against
# is capped — the shader test runs per fragment, more points than this are not
# worth the frame time, so the opt-in is ignored instead. Raised 32 → 64 for
# tessellated curved hulls (plan-area-detail-scenes.md): a hull with a few
# bends lands at 8 segments per curve and blew the old cap.
CLIP_OUTLINE_MAX_POINTS = 64
# Area locations (plan-area-locations.md): how many holes may be cut out of a
# location model and how many points each may have. Same per-polygon cap as
# the room clip — the shader that applies them is its inverted twin.
CUTOUT_MAX_POLYS = 16
CUTOUT_MAX_POINTS = CLIP_OUTLINE_MAX_POINTS
# Walls: height max(0.6, storey − 0.15), thickness 0.07; glass panes thinner.
WALL_THICKNESS = 0.07
# THE SKIRT OF A STOREY-0 WALL (§ A16.9, finding round 2026-08-21).
#
# A wall foot is a straight HORIZONTAL line at the storey floor; the ground
# under it is not straight. Until E5a that never showed, because storey 0 had
# a plate and the foot was EMBEDDED in its body: a room wall based at
# ``ROOM_PLATE_TOP`` 0.10 and a contour wall at ``LEVEL_PLATE_TOP`` 0.08, both
# over a level plate whose body reached down to 0.08 − 0.14 = −0.06. The plate
# is gone, the foot now meets the bare terrain, and every millimetre the ground
# drops away under the wall opens a lit gap.
#
# So the wall keeps the skirt the plate used to give it: it starts
# ``WALL_SINK_M`` BELOW the floor line and its top stays put (the height grows
# by the same amount), which makes this change invisible from above and a
# no-op for every consumer that reads ``base_y + height``.
#
# THE NUMBER, derived from the contract rather than picked:
#   * it must beat the plateau ramp. A built plot is stamped flat (§ A16.4),
#     but a wall's OUTER FACE lies WALL_THICKNESS/2 = 0.035 m outside the hull
#     the stamp follows, and just outside the plot the ground may fall at the
#     full ``max_slope_deg`` = 40°: 0.035 · tan 40° = 0.029 m. That is the
#     floor of the requirement.
#   * it must not be visible from the storey BELOW a declared one. There the
#     wall still stands on a plate, and the deepest foot is the contour wall's
#     ``LEVEL_PLATE_TOP`` 0.08 over a plate body that ends at −0.06 — 0.14 m
#     of solid material under it. That is the ceiling of the requirement.
# 0.14 is that ceiling exactly: the skirt is the LEVEL PLATE'S BODY, i.e. the
# precise depth of material a wall foot stood in before E5a. A declared storey
# therefore does not move by a millimetre in appearance (the skirt hides in the
# plate it was always inside), and storey 0 gets the same solidity from the
# terrain. Against the 0.029 m ramp case it carries a 4.8× margin.
WALL_SINK_M = LEVEL_PLATE_THICKNESS
WALL_MIN_HEIGHT = 0.6
WALL_HEAD_ROOM = 0.15
# A PANE — the thing that fills a hole rather than framing it — is this
# fraction of the wall's thickness. Two of them exist: a window's glass band
# and a door's LEAF (2026-08-25). Both sit in the hole the splitter left, so
# both are thinner than the reveal around them and neither is a wall.
PANE_THICKNESS_FACTOR = 0.6
# Two wall faces count as ONE wall line when their directions are (anti)parallel
# within ~1° — the same slack ``room_recipe._mirrored_openings`` uses.
_WALL_PARALLEL = 0.98
# Contour wall pieces below 0.06 m are dropped (the gap a door leaves is the
# door's own clear width — there is no constant for it any more, § 4.2).
MIN_WALL_PIECE_M = 0.06
# Anything shorter/lower than this is not worth a primitive.
MIN_SEGMENT_M = 0.02
# Two openings whose CLAMPED spans agree this closely on the same wall edge are
# the same hole (a mirrored party-wall door beside the room's own, the same
# opening entered twice). A centimetre is orders of magnitude above the 4
# decimals a mirrored ``at`` is rounded to and orders of magnitude below any
# gap an author can mean.
_SAME_SPAN_M = 0.01
# Clipping a stair hole against a plate outline (:func:`clip_ring_to_outline`).
# ``CLIP_EPS`` is a doubled-triangle-area slack, so a corner exactly ON a clip
# edge counts as inside; below ``CLIP_MIN_AREA`` an overlap is a TOUCH — an
# outline that shares a line with the ring encloses no floor to cut away.
CLIP_EPS = 1e-9
CLIP_MIN_AREA = 1e-6
# Elevator (§ A6) — metres.
ELEVATOR_SHAFT_M = 1.8
ELEVATOR_COLUMN_M = 0.14
ELEVATOR_PAD_M = 1.6
ELEVATOR_CABIN_M = 1.4
ELEVATOR_CABIN_STOREY_FRAC = 0.6
ELEVATOR_ROOF_THICKNESS = 0.05
ELEVATOR_PAD_THICKNESS = 0.05
ELEVATOR_GLASS_THICKNESS = 0.03
# Stairs (§ A6) — metres. A flight connects ONE storey to the one above it;
# where a flight exists it wins over the elevator, which stays the fallback.
STAIR_WIDTH_M = 1.2      # step width across the climb direction
STAIR_TREAD_M = 0.26     # run per step along the climb direction
STAIR_RISE_M = 0.20      # nominal rise; the real rise divides the climb evenly
STAIR_PAD_M = 0.9        # trigger pad edge (marker only, like ELEVATOR_PAD_M)
STAIR_PAD_THICKNESS = 0.05
# Clearance between a pad's edge and the first/last tread, so the marker never
# overlaps the flight it belongs to.
STAIR_PAD_GAP_M = 0.05
# The parts of ONE step (v13). A tread is a board lying on the step, a riser
# the thin plate that closes its front; both span the width BETWEEN the two
# stringers. A stringer (Wange) is a sloped board of ``STAIR_STRINGER_DEPTH_M``
# whose TOP EDGE runs through the rear-bottom corners of the treads — from
# (0, base − tread thickness) to (run, target − tread thickness) — so the
# board touches every step along one edge and shares no face with it.
STAIR_TREAD_THICKNESS = 0.04
STAIR_RISER_THICKNESS = 0.03
STAIR_STRINGER_DEPTH_M = 0.16
STAIR_STRINGER_THICKNESS = 0.05
# How many flights one location may carry. Beyond this an author is drawing
# something other than a building; the sanitizer caps the stored list at the
# same number.
STAIR_MAX = 8
# The four legal climb directions as (x, z) unit vectors — an author names the
# ANGLE, the vector is fixed here so no consumer trigonometries it back out.
_STAIR_DIRS: Dict[int, Tuple[float, float]] = {
    0: (0.0, 1.0), 90: (1.0, 0.0), 180: (0.0, -1.0), 270: (-1.0, 0.0),
}
#: The legal angles as data, for whoever validates an author's entry — the
#: sanitizer reads THIS instead of writing the four numbers down a second time.
STAIR_DIRS_DEG: Tuple[int, ...] = tuple(sorted(_STAIR_DIRS))
# A building SHELL is anchored at its WALKABLE SURFACE, exactly like a GROUND
# model — the surface lands on the storey-0 floor (``LEVEL_PLATE_TOP``) and the
# mesh hangs below it. The old free-standing socle clearance (0.06 over the
# tile floor, ``BUILDING_BOTTOM_Y``) is gone with it: it pinned the mesh's
# LOWER EDGE, which is the model's floor only for a mesh without a ground pad —
# see ``_building_model`` and the § B2 addendum of 2026-08-20.
# Figures (§ A3): 1.70 m in world metres; the clearance is a constant too.
FIGURE_HEIGHT_M = 1.70
STAND_CLEARANCE = 0.12
# A room diorama stands this far above the floor it rests on — the ROOM
# PLATE indoors, the bare storey floor outdoors. The contract's familiar
# 0.12 is this clearance plus the plate top (0.10 + 0.02); an outdoor room
# has no plate (§ A5), so quoting 0.12 there floated it 10 cm above the
# ground while the PROPS in the same room already sat correctly on it
# (user finding 2026-07-28, Mondscheinsee).
DIORAMA_CLEARANCE = 0.02
# An outdoor zone ON A DECLARED STOREY (a roof terrace) lies this far above
# that storey's level plate — coplanar with it they would z-fight. On storey 0
# it has no consumer any more: a zone there is a LAYER of the ground bake, not
# a surface laid over a slab (E5a).
OVERLAY_SURFACE_LIFT = 0.01
# The floor kind of a level plate without its own entry in map3d.level_floors —
# and of a CLOSED room that names none (shared constant from
# ``core.terrain_layers``, which must exist in the shared surface library so
# rooms without an explicit floor still render textured).
from app.core.terrain_layers import FLOOR_KIND_DEFAULT as DEFAULT_FLOOR_KIND

# The renderers' colour vocabulary — ONE place for both of them (§ B1 style).
# Editor-only overlay colours (markers, ruler) are deliberately NOT here:
# they are preview aids, not contract geometry. The elevator IS contract
# geometry (extras), so its colours are.
STYLE: Dict[str, Any] = {
    "wall_color": "#cfc4b2",
    "floor_color": "#d8d0c2",
    "glass_color": "#9fc2d8",
    "glass_opacity": 0.25,
    # The DOOR LEAF (2026-08-25): opaque, dark, neutral wood — a door has to
    # read as a door against ``wall_color`` from a hundred metres away, and it
    # is the ONE colour both renderers take for a ``leaf`` piece.
    "door_color": "#4a3a2e",
    "upper_wall_opacity": 0.45,
    "upper_floor_opacity": 0.4,
    "room_palette": ["#58a6ff", "#3fb950", "#d29922", "#f778ba",
                     "#a371f7", "#f85149", "#79c0ff", "#56d364"],
    "elevator_frame_color": "#6d7681",
    "elevator_pad_color": "#aab4be",
    "elevator_cabin_color": "#3d4650",
    "elevator_cabin_opacity": 0.85,
    "elevator_glass_opacity": 0.22,
    # A staircase is masonry, not machinery: warm stone rather than the
    # elevator's cold grey, so the two vertical connections read apart at a
    # glance.
    "stair_color": "#8a7a66",
}


def _r(v: float, nd: int = 4) -> float:
    out = round(float(v), nd)
    return out if out != 0 else 0.0  # never -0.0 in payloads


def _room_outline_world(recipe: Dict[str, Any]) -> List[List[float]]:
    """The room shell in world metres — the ONE source for the room's floor
    plate and for a diorama's ``clip_outline`` (§ B1); [] when degenerate.

    Since v6 (Nr. 2) this is a PARSE, not a transform: ``compose_recipe``
    already delivers absolute local metres, and the scene frame IS the
    location's local frame."""
    pts = [[_r(_num(p[0])), _r(_num(p[1]))]
           for p in recipe.get("outline") or []]
    return pts if len(pts) >= 3 else []


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _opacity_role(level: int, ground_level: int) -> str:
    """The LOWEST used storey is opaque, every level above is ghosted (§ A6).

    The camera looks from above, so opacity must open the view down to the
    bottom-most storey — with a basement (level -1) the terrain-level floor
    ghosts too, otherwise the basement sits invisibly under an opaque plate.
    """
    return "ground" if level == ground_level else "upper"


def derive_scalars(map3d: Dict[str, Any],
                   plan_width_m: float) -> Tuple[float, float, float]:
    """(extent_m, k, storey_m) — the three scalars the payload quotes.

    **k = 1 since E4** (2026-08-09) and since v6 (Nr. 2) nothing is derived
    from ``extent_m`` at all: it IS ``plan_width_m``, the width of the
    location's bounding box, and it is carried rather than applied. One world
    metre is one real metre — inside the scene exactly as on the map
    (§ A1.1). ``map3d.extent_m``, the world-metre dial of the tile era, is not
    read any more (the field may still sit in old blobs; nothing
    reads it, and the sanitizer drops it on the next save).

    Without a boundary (no ``plan_width_m``) the location has no width of its
    own; it falls back to ``DEFAULT_EXTENT_M`` so a plan still composes.

    ``storey_m`` = the declared storey height in metres — one dial in the
    same unit as everything else, replacing the old pair ``height_m /
    floors`` (real) and ``level_height`` (world).

    ``k`` stays in the tuple AND in the payload: consumers (floor-plan
    preview, model panels, both renderers) read it as "world metres per real
    metre" and multiplying by the constant 1 is exactly right for them.
    """
    extent = _num(plan_width_m)
    if extent <= 0:
        extent = DEFAULT_EXTENT_M
    storey = (_num((map3d or {}).get("storey_height_m"))
              or DEFAULT_STOREY_REAL_M)
    return extent, 1.0, storey


def _used_levels(recipes: List[Dict[str, Any]]) -> List[int]:
    """The levels the layout rooms occupy, ascending; [0] when there are
    none (a location may be nothing but a contour)."""
    levels = sorted({int(r.get("level") or 0) for r in recipes})
    return levels or [0]


def _parse_outline(pts: Any) -> List[List[float]]:
    """One stored point sequence as world metres, or [] when it is not one.
    Stored in local metres since v6 (Nr. 2), so nothing is scaled here."""
    if not isinstance(pts, list) or len(pts) < 3:
        return []
    out: List[List[float]] = []
    for pt in pts:
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            return []
        out.append([_r(_num(pt[0])), _r(_num(pt[1]))])
    return out


def _level_outline_levels(map3d: Dict[str, Any]) -> List[int]:
    """The storeys ``map3d.level_outlines`` names, as ints; [] when there are
    none. The keys are decimal strings (the sanitizer's own spelling)."""
    lv = (map3d or {}).get("level_outlines")
    if not isinstance(lv, dict):
        return []
    out: List[int] = []
    for key in lv:
        try:
            out.append(int(str(key)))
        except (TypeError, ValueError):
            continue
    return out


def outline_source_level(map3d: Dict[str, Any], level: int) -> Optional[int]:
    """WHICH storey's drawn footprint a storey uses, or None for the global
    ``map3d.outline``.

    THE CASCADE RUNS DOWNWARD (user decision 2026-09-06): a storey without its
    own entry in ``level_outlines`` takes the nearest LOWER storey that has
    one, and ``map3d.outline`` when none does. A tower that narrows is drawn
    once, on the storey where it narrows, and every storey above inherits the
    new shape — which is what "the building gets narrower from here up" means.
    Looking upward instead would make the top storey the author of the ones
    below it, and taking the global outline everywhere would mean redrawing
    the same shape on every storey of the tower.

    IT STOPS AT THE GROUND FLOOR. A cascade that ran through level 0 would let
    a BASEMENT redefine the house: a cellar drawn smaller than the building —
    the ordinary case — would shrink the ground floor and everything above it,
    because level −1 is the nearest lower storey with an entry. So a storey at
    or above 0 only inherits from storeys at or above 0, and a storey below
    ground uses its own entry or the global outline and nothing else. Nobody
    builds a house whose shape is dictated by its cellar.
    """
    lv = (map3d or {}).get("level_outlines")
    if not isinstance(lv, dict):
        return None
    floor = 0 if level >= 0 else level
    best: Optional[int] = None
    for key, pts in lv.items():
        try:
            k = int(str(key))
        except (TypeError, ValueError):
            continue
        if not floor <= k <= level or len(_parse_outline(pts)) < 3:
            continue
        if best is None or k > best:
            best = k
    return best


def _outline_world(map3d: Dict[str, Any],
                   level: Optional[int] = None) -> List[List[float]]:
    """The drawn BUILDING contour in world metres, or [] when there is none.

    Without ``level`` this is ``map3d.outline`` — the building's own footprint
    and the answer to "does this location have a contour at all". With one it
    is the footprint of THAT storey, resolved through
    :func:`outline_source_level`.
    """
    if level is not None:
        src = outline_source_level(map3d, level)
        if src is not None:
            got = _parse_outline((map3d or {}).get("level_outlines", {})
                                 .get(str(src)))
            if got:
                return got
    return _parse_outline((map3d or {}).get("outline"))


def _drawn_boundary(map3d: Dict[str, Any]) -> List[List[float]]:
    """``map3d.boundary`` as local metres, or [] when none is DRAWN.

    The scene frame IS the location's local frame (origin = the anchor pin),
    which is the frame the boundary is authored in — so this is a parse, not
    a transform. The winding and the point cap are the sanitizer's job
    (``map3d_sanitize._sanitize_map3d``); here a malformed outline simply is not
    one.
    """
    from app.core.world_geometry import polygon_points
    pts = polygon_points((map3d or {}).get("boundary"))
    return [] if pts is None else [[_r(x), _r(z)] for x, z in pts]


def _boundary_local(map3d: Dict[str, Any], extent: float) -> List[List[float]]:
    """The location's EFFECTIVE boundary in local metres — polygon always
    (contract v6 Nr. 1: "a square is only the special case of the polygon").

    The drawn ``map3d.boundary`` where there is one, otherwise the reference
    square as its four corners, clockwise in map view. It mirrors
    ``world_geometry.effective_boundary`` — deliberately WITHOUT its
    placement requirement, because a scene composes for an unplaced template
    too (draft preview, § B3): the square there has no pin to sit on and the
    scene frame is the pin.
    """
    drawn = _drawn_boundary(map3d)
    if drawn:
        return drawn
    half = _r(extent / 2.0)
    return [[-half, -half], [half, -half], [half, half], [-half, half]]


def _point_in_polygon(x: float, z: float, poly: List[List[float]]) -> bool:
    """Parity (ray-casting) test in the XZ plane — the same rule the renderers'
    clip shader applies per fragment, so "inside" means the same thing on both
    sides."""
    inside = False
    n = len(poly)
    for i in range(n):
        ax, az = poly[i]
        bx, bz = poly[(i + 1) % n]
        if (az > z) != (bz > z):
            t = (z - az) / ((bz - az) or 1e-12)
            if x < ax + t * (bx - ax):
                inside = not inside
    return inside


# The raster rule 3 of § 3.2 walks: fine enough to find the free middle of a
# corridor strip, coarse enough that a 60 x 60 m storey stays a few thousand
# candidates.
ANCHOR_GRID_M = 0.5


def _ring_clearance(px: float, pz: float, ring: List[List[float]]) -> float:
    """Distance from a point to the NEAREST EDGE of a closed ring — unsigned,
    so it says the same thing just inside and just outside it."""
    return min(point_segment_distance(px, pz, ring[i][0], ring[i][1],
                                      ring[(i + 1) % len(ring)][0],
                                      ring[(i + 1) % len(ring)][1])
               for i in range(len(ring)))


def floor_anchor(outline: List[List[float]],
                 hulls: List[List[List[float]]],
                 elevator: Optional[List[float]],
                 pads: List[List[float]]) -> Tuple[Optional[List[float]], bool]:
    """Where figures of a storey's corridor stand (spec § 3.2). PURE.

    1. the lift's holding point, if inside the outline and in no hull;
    2. else the first stair pad with the same property;
    3. else the ANCHOR_GRID_M raster point inside the outline and outside
       every hull with the largest clearance to any edge — ties fall to the
       smallest x, then the smallest z;
    4. else (rooms fill the storey) the outline's centroid, flagged False.
    Returns (None, False) without an outline.
    """
    if len(outline) < 3:
        return None, False

    def free(x: float, z: float) -> bool:
        return _point_in_polygon(x, z, outline) and not any(
            _point_in_polygon(x, z, h) for h in hulls)

    for cand in ([elevator] if elevator else []) + list(pads):
        if isinstance(cand, (list, tuple)) and len(cand) >= 2 \
                and free(_num(cand[0]), _num(cand[1])):
            return [_r(_num(cand[0])), _r(_num(cand[1]))], True
    xs = [p[0] for p in outline]
    zs = [p[1] for p in outline]
    best: Optional[Tuple[float, float, float]] = None
    # x ascending outside, z ascending inside, and a STRICT ">" keeps the
    # first of a tie — that is the tie rule of § 3.2 Nr. 3 spelled as a loop.
    x = math.floor(min(xs) / ANCHOR_GRID_M) * ANCHOR_GRID_M
    while x <= max(xs) + 1e-9:
        z = math.floor(min(zs) / ANCHOR_GRID_M) * ANCHOR_GRID_M
        while z <= max(zs) + 1e-9:
            # The outline's own clearance is an UPPER BOUND for the
            # candidate's (the total is a minimum over it and the hulls), so a
            # cell that cannot beat the leader on that alone needs neither the
            # inside tests nor the hull distances. Same winner, less work.
            near = _ring_clearance(x, z, outline)
            if (best is None or near > best[0] + 1e-9) and free(x, z):
                clear = min([near]
                            + [_ring_clearance(x, z, h) for h in hulls])
                if best is None or clear > best[0] + 1e-9:
                    best = (clear, x, z)
            z += ANCHOR_GRID_M
        x += ANCHOR_GRID_M
    if best:
        return [_r(best[1]), _r(best[2])], True
    n = len(outline)
    return [_r(sum(xs) / n), _r(sum(zs) / n)], False


def _corridors(location: Dict[str, Any], map3d: Dict[str, Any],
               corridor_levels: Set[int],
               room_hulls: Dict[int, List[List[List[float]]]],
               flights: List[Dict[str, Any]],
               plot: List[List[float]],
               ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """``corridors[]`` and its finding (§ 3.2/§ 3.4): one anchor per storey
    corridor, sorted by level, plus the ``corridor_without_floor`` problems.

    ``corridor_levels`` are the storeys whose corridor room is STORED — the
    same set the door rule reads, never a second census.

    THE FOOTPRINT IS RESOLVED EXACTLY AS THE PLATE'S IS (review 2026-09-09):
    ``_outline_world(map3d, lv) or plot``, with ``plot`` the DRAWN boundary
    (:func:`_drawn_boundary`). Spec § 3.2 makes plate and anchor share one
    condition — "no outline AND no boundary → no plate and no anchor" — so a
    building that was only given a boundary gets both, not a plate without a
    corridor. Reading the outline alone left such a storey's corridor out of
    the payload while its plate was drawn, and every figure of that corridor
    stood in the yard. A storey with neither is the only one that contributes
    no entry: its corridor exists as state and nothing else.

    The WALLS do not share that fallback: :func:`_hull_doorways` and
    :func:`_contour_walls` stay outline-only, because a boundary is a plot
    line and not a shell — no contour, no wall to cut a door into.

    Each entry carries the resolved storey outline it was measured on
    (whichever of the two it came from), so a client can test a point against
    the building on that storey without owning a second resolution of
    ``level_outlines``.
    """
    from app.models.world import floor_room_id
    corridors: List[Dict[str, Any]] = []
    problems: List[Dict[str, Any]] = []
    lift = (map3d or {}).get("elevator")
    holding = ([_num(lift[0]), _num(lift[1])]
               if isinstance(lift, (list, tuple)) and len(lift) == 2 else None)
    for lv in sorted(corridor_levels):
        # A pad of THIS storey: the foot of a flight starting here, the head
        # of one arriving here — the landings the flight already computed
        # (``block``), never a stair measured a second time. ONE PASS OVER
        # ``flights`` so the order is the order of ``map3d.stairs`` (§ 3.2
        # rule 2), not "every foot, then every head".
        pads = []
        for f in flights:
            if f["block"]["from_level"] == lv:
                pads.append([f["block"]["foot"][0], f["block"]["foot"][2]])
            elif f["block"]["to_level"] == lv:
                pads.append([f["block"]["head"][0], f["block"]["head"][2]])
        outline = _outline_world(map3d, lv) or plot
        anchor, free_spot = floor_anchor(outline, room_hulls.get(lv, []),
                                         holding, pads)
        if anchor is None:
            continue
        # THE STOREY OUTLINE THE ANCHOR WAS MEASURED ON travels with the
        # entry. A corridor is the complement of its storey's rooms, so
        # "is this point in the corridor" is "is it in the building on this
        # storey and in none of its rooms" — and the first half of that needs
        # the storey's footprint. The client cannot take it from the plates:
        # storey 0 draws none (E5a), and the ground-floor corridor is exactly
        # where the question is asked. Verbatim points, same frame as
        # ``anchor``, no closing duplicate.
        corridors.append({"room_id": floor_room_id(lv), "level": lv,
                          "anchor": anchor,
                          "outline": [[_r(x), _r(z)] for x, z in outline]})
        if not free_spot:
            problems.append({
                "kind": "corridor_without_floor",
                "location_id": str(location.get("id") or ""),
                "level": lv,
                "message": "The rooms of this storey leave no floor for its "
                           "corridor: figures in the corridor will stand "
                           "inside a room. Shrink a room, or draw the "
                           "corridor's storey wider.",
            })
    return corridors, problems


def clip_ring_to_outline(ring: List[List[float]],
                         outline: List[List[float]]) -> List[List[float]]:
    """The part of a hole ring that lies INSIDE one plate's outline (§ B1).

    A PLATE MAY NOT CARRY A RING THAT HANGS OVER ITS EDGE. A renderer builds
    the plate from outline + holes, and a hole reaching past the outline does
    not shrink to the overlap there — it makes the polygon self-intersect and
    the plate SPILLS (measured on Task 2: an 8 x 6 plate with a ring 2 m past
    its east edge came out 82 m² instead of 46). So the composer clips, once,
    here — geometry lives in exactly one place.

    SUTHERLAND–HODGMAN, with the roles the way round that makes it exact: the
    RING is the clip polygon (a rectangle, hence convex — the algorithm is
    exact for a convex clipper) and the OUTLINE is the subject, which may be
    any polygon a room or a contour was drawn as. A subject with a notch can
    come back with a zero-width seam joining two lobes; that is the known
    limit of the method and harmless for both consumers of a hole (a
    triangulator and a point-in-polygon test).

    Returned is one ring, or ``[]`` when there is no overlap worth cutting
    (fewer than 3 corners, or an area under :data:`CLIP_MIN_AREA` — an
    outline that merely TOUCHES the ring shares a line with it, not an area).
    The result is rounded like every outline (:func:`_r`) and canonically
    ordered (:func:`_canonical_ring`). Sutherland–Hodgman hands its result
    back in the SUBJECT's order, so without that last step the same overlap
    would come out written differently depending on where the plate outline
    happens to start — and the no-op case would not be one. With it, a ring
    that lies fully inside comes back byte for byte, because the rings this
    module emits are canonical to begin with.
    """
    from app.core.world_geometry import polygon_signed_area
    if len(ring) < 3 or len(outline) < 3:
        return []
    # The ring may be authored either way round; the inside of a clip edge is
    # the side its own winding puts there.
    orient = 1.0 if polygon_signed_area(ring) >= 0 else -1.0
    poly: List[Tuple[float, float]] = [(float(p[0]), float(p[1]))
                                       for p in outline]
    n = len(ring)
    for i in range(n):
        if len(poly) < 3:
            return []
        ax, az = float(ring[i][0]), float(ring[i][1])
        bx, bz = float(ring[(i + 1) % n][0]), float(ring[(i + 1) % n][1])
        ex, ez = bx - ax, bz - az
        if ex == 0.0 and ez == 0.0:
            continue                      # a doubled ring corner clips nothing

        def _inside(px: float, pz: float) -> bool:
            return orient * (ex * (pz - az) - ez * (px - ax)) >= -CLIP_EPS

        out: List[Tuple[float, float]] = []
        sx, sz = poly[-1]
        s_in = _inside(sx, sz)
        for cx, cz in poly:
            c_in = _inside(cx, cz)
            if c_in != s_in:
                # Where the subject edge crosses the clip edge's LINE.
                den = ex * (sz - cz) - ez * (sx - cx)
                if den:
                    t = (ex * (sz - az) - ez * (sx - ax)) / den
                    out.append((sx + t * (cx - sx), sz + t * (cz - sz)))
            if c_in:
                out.append((cx, cz))
            sx, sz, s_in = cx, cz, c_in
        poly = out
    pts = _dedup_ring([[_r(x), _r(z)] for x, z in poly])
    if len(pts) < 3 or abs(polygon_signed_area(pts)) < CLIP_MIN_AREA:
        return []
    return _canonical_ring(pts)


def _canonical_ring(pts: List[List[float]]) -> List[List[float]]:
    """A ring in the ONE order the payload writes it: CLOCKWISE in map view
    (positive shoelace — the winding of every stored outline) and starting at
    its SMALLEST corner (smallest x, then smallest z).

    Two rings that enclose the same area are then the same list, whichever way
    round and from wherever they were built. That is what lets a hole survive
    :func:`clip_ring_to_outline` unchanged when it lies fully inside its
    plate — a flight pointing north writes its rectangle from a different
    corner than one pointing east, and only a canonical order makes the two
    cases one.
    """
    from app.core.world_geometry import polygon_signed_area
    out = [list(p) for p in pts]
    if polygon_signed_area(out) < 0:
        out.reverse()
    start = min(range(len(out)), key=lambda k: (out[k][0], out[k][1]))
    return out[start:] + out[:start]


def _dedup_ring(pts: List[List[float]]) -> List[List[float]]:
    """A ring without repeated neighbours — the clip walks a corner twice
    wherever the subject grazes a clip edge."""
    out: List[List[float]] = []
    for p in pts:
        if not out or out[-1] != p:
            out.append(p)
    while len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out


def _bbox_inside(outline: List[List[float]],
                 contour: List[List[float]]) -> bool:
    """Does an outline lie fully inside the building contour?

    The BBox is enough (plan decision): all four corners inside means the room
    sits within the floor plan and behaves exactly as it does today. Without a
    contour nothing can be "inside", so every placed room counts as outside.
    """
    if not outline or len(contour) < 3:
        return False
    xs = [p[0] for p in outline]
    zs = [p[1] for p in outline]
    corners = ((min(xs), min(zs)), (max(xs), min(zs)),
               (max(xs), max(zs)), (min(xs), max(zs)))
    return all(_point_in_polygon(x, z, contour) for x, z in corners)


def storey_floor_y(level: int, storey: float) -> float:
    """The FLOOR DATUM of one storey, in scene metres — where one stands on it.

    THE WHOLE HEIGHT LADDER OF A SCENE, in one line and two cases (§ G5):

    * storey 0 is the TERRAIN. Its datum is 0 in the scene frame, because the
      scene frame's zero IS the ground under the pin — there is no plate, no
      slab and no 0.08 to clear;
    * every DECLARED storey above or below keeps its level plate, so its datum
      is that plate's top, ``level·storey + LEVEL_PLATE_TOP``.

    Before E5a this was a hard ``level·storey + 0.08`` everywhere plus a
    ``slab`` parameter that was 0 on a natural location and 0.08 elsewhere —
    two grounds, one of which the world relief knew nothing about.

    THE BASEMENT IS NOT STOREY 0 EITHER. § G5 speaks of "upper storeys", but the
    property that decides is being a DECLARED storey rather than the terrain: a
    cellar at level −1 lies a storey under the ground and would otherwise lose
    its floor to a terrain it is nowhere near.
    """
    level = int(level)
    return level * storey + (0.0 if level == 0 else LEVEL_PLATE_TOP)


def _room_floor_y(recipe: Dict[str, Any], storey: float) -> float:
    """The room's STOREY datum plus its own offset (``layout.floor_offset_y``).

    The bare storey level, not the floor one stands on: what a room's floor
    lifts over it is :func:`_plate_top`, and the two are added wherever
    something rests on that floor.

    The offset is a per-room fine adjustment and nothing else since E5a. It used
    to carry two other jobs and has lost both: it compensated for a room cutting
    a hole into a LOCATION model on a slope (there is one ground now, and it is
    the same one the mesh stands on), and the author used it as a WATERLINE for
    a zone whose floor kind was water (since W1 a room has no water at all — the
    painted AREA carries the mirror, and the room only names it via
    ``floor_plan[].map_water``).
    Everything in the room still derives from here, so plate, walls, props,
    markers and diorama move as one.
    """
    return (int(recipe.get("level") or 0) * storey
            + _num(recipe.get("floor_offset_y")))


def room_rect(room: Dict[str, Any]) -> Tuple[float, float, float, float]:
    """The room's placed rectangle (x, y, w, d) in LOCAL METRES — min corner
    plus size, exactly as stored (contract v6 Nr. 2).

    Public because the surface bake needs the same ``w``/``d`` the diorama is
    scaled by (:func:`diorama_max_m`) without a composed recipe in hand."""
    lay = (room or {}).get("layout") or {}
    return (_num(lay.get("x")), _num(lay.get("y")),
            _num(lay.get("w"), 1.0), _num(lay.get("d"), 1.0))


def _room_rect(recipe: Dict[str, Any], room: Dict[str, Any]) -> Tuple[float, float, float, float]:
    """:func:`room_rect` under the recipe the caller already holds — the
    ``recipe`` argument is the reading context, never a source of geometry."""
    return room_rect(room)


def diorama_max_m(width_m: float, room_w: float, room_d: float) -> float:
    """The WORLD size a room's diorama is scaled to: its declared real width,
    or — undeclared — the room rectangle's larger side (§ B2a).

    ONE determination, two callers: :func:`_diorama_model` puts it on the
    placement spec as ``max_m``, and the surface bake casts its lattice step at
    it (``location_model3d.request_surface``). They must not drift: a lattice
    baked for another size than the model is placed at has the wrong resolution
    in exactly the way this function exists to prevent."""
    w = _num(width_m)
    return w if w > 0 else max(_num(room_w, 1.0), _num(room_d, 1.0))


def room_size_m(location: Dict[str, Any],
                room: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    """A room's rectangle in REAL METRES ``(w_m, d_m)``, or None when it has
    no layout.

    Since v6 (Nr. 2) a layout side IS its real size — there is no scale rule
    left to apply and no anchor that could be missing. The function stays
    because consumers outside the 3D path (the image-prompt composer wants
    the footprint in metres) ask this module for geometry rather than
    reading the layout themselves. ``location`` is unused and kept only so
    the call sites read as "the room OF this location".
    """
    lay = (room or {}).get("layout") or {}
    w, d = _num(lay.get("w")), _num(lay.get("d"))
    if w <= 0 or d <= 0:
        return None
    return (round(w, 2), round(d, 2))


# ── Plates ──────────────────────────────────────────────────────────────

def level_plate_kind(level: int, level_floors: Any, ground_kind: str) -> str:
    """The texture kind ONE storey plate carries (plan-grundflaeche.md § 5).

    Three words in a fixed order:

    1. ``map3d.level_floors["<level>"]`` — the author naming this storey's
       floor outright. It always wins, on every storey.
    2. ``ground_kind`` on storey 0 — the ground OUTSIDE, resolved from the
       location's ``terrain`` against the surface library. Storey 0 is the
       terrain storey by definition, so this applies there and nowhere else:
       a first-storey plank floor is not terrain, and a cellar is none either.
    3. ``DEFAULT_FLOOR_KIND`` otherwise.

    Room plates lie ON TOP of the level plate and keep overriding their own
    area with their own ``surfaces.floor`` — untouched by this.

    RULE 2 IS UNREACHABLE FROM ``_plates`` SINCE E5a, and deliberately kept:
    storey 0 draws no level plate at all any more (the terrain is its floor and
    the layer bake its material), so no plate ever asks this function about
    level 0. The rule stays written down because it is the CONTRACT of the
    location's ``terrain`` field — the ground OUTSIDE — and it is the one place
    that says storey 0 is the terrain storey by definition.
    """
    if isinstance(level_floors, dict):
        declared = str(level_floors.get(str(level)) or "").strip()
        if declared:
            return declared
    if level == 0 and ground_kind:
        return ground_kind
    return DEFAULT_FLOOR_KIND


def level_wall_kind(level: int, level_walls: Any, wall_kind: str) -> str:
    """The texture kind the CONTOUR WALLS of one storey carry.

    The wall counterpart of :func:`level_plate_kind`, and deliberately the same
    two words in the same order: ``map3d.level_walls["<level>"]`` names this
    storey's shell outright, otherwise the shell-wide ``map3d.wall_kind``
    applies. Empty means the piece ships no ``texture_kind`` at all and the
    renderers fall back to ``style.wall_color``.

    NO CASCADE, unlike the per-level OUTLINE: a storey without an entry does
    not look for the storey below it, it takes the global kind. The outline
    cascades because a tower that narrows keeps its new shape upwards; a
    texture does not carry that meaning, and one panel with two inheritance
    rules would be a panel nobody can read.
    """
    if isinstance(level_walls, dict):
        declared = str(level_walls.get(str(level)) or "").strip()
        if declared:
            return declared
    return str(wall_kind or "").strip()


def _plate_holes(flights: List[Dict[str, Any]], level: int,
                 outline: List[List[float]],
                 *, by_centre: bool) -> List[List[List[float]]]:
    """The stair holes ONE plate carries — the rectangles of every flight that
    ARRIVES on this storey, each CLIPPED to the plate's own outline (§ B1,
    Nachtrag "Treppen (v2)").

    TWO RULES, and they answer two different questions. WHICH flights a plate
    hears: a level plate takes every one of its storey (``by_centre`` False),
    a room plate only those whose CENTRE lies in its polygon, so the flight
    opens the floor of the room it comes up in and not of its neighbour. HOW
    MUCH of a ring a plate carries: exactly the part inside its outline
    (:func:`clip_ring_to_outline`) — a stairwell that reaches into a wall is an
    authoring error, but a plate may never carry a ring hanging over its edge,
    because that plate would spill instead of shrinking to the overlap.

    A ring wholly inside its plate passes through untouched, so the ordinary
    stairwell in the middle of a room is the identity case.
    """
    holes: List[List[List[float]]] = []
    for flight in flights:
        hole = flight["hole"]
        if hole["level"] != level:
            continue
        if by_centre and not _point_in_polygon(hole["center"][0],
                                               hole["center"][1], outline):
            continue
        ring = clip_ring_to_outline(hole["ring"], outline)
        if ring:
            holes.append(ring)
    return holes


def _plates(map3d: Dict[str, Any], recipes: List[Dict[str, Any]],
            levels: List[int], storey: float, ground_kind: str,
            flights: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The floors of every DECLARED storey — one contour plate per level plus
    one floor plate per room on it. **Storey 0 gets nothing** (E5a).

    THE PLATE ERA IS OVER ON THE GROUND. Until E5a this function drew, on
    storey 0, a level plate 0.14 m thick with its top at 0.08, a room plate per
    room at 0.10 and a texture-only surface per outdoor zone at 0.09 — a second
    ground stacked on the world's own, held apart from it by constants, and the
    root of every "house sinks in the distance / grass over the parquet" finding
    the plan was written for. On storey 0 the floor is now the TERRAIN: its
    height is ``h_final`` (planed flat under a built location by the plateau
    stamp, § G5) and its material is the LAYER BAKE, where the same room
    polygons appear as the topmost layers of the ground (§ G3,
    ``core.terrain_layers.location_floors``). What is left here is
    ``floor_plan`` in the payload — the polygons, so a consumer still knows
    where the rooms are.

    A DECLARED STOREY IS UNTOUCHED, and that includes a basement: level ±1 and
    beyond are scene geometry (§ G5, "Obergeschosse bleiben Szenen-Geometrie"),
    at exactly the datums they always had — the level plate's top at
    ``level·storey + 0.08``, the room plates at 0.10 on it, an outdoor zone as a
    texture surface at 0.09. Nothing about an upper floor moved.

    The level plate carries the storey's floor kind (``level_plate_kind``);
    the rooms lay their own plates ON TOP, so a room floor overrides only its
    own area. Outdoor rooms (§ A5) get NO body — they appear as a plate of
    thickness 0, i.e. a pure texture surface on the level plate below.

    WHAT THE LEVEL PLATE IS SHAPED LIKE (contract v6 Nr. 4): the drawn
    location boundary — the plate is the triangulated boundary polygon, not a
    square any more. A drawn BUILDING contour still wins where there is one:
    it is the more specific shape, the floor plan of the house inside the
    plot, and the walls are built along it. THAT CONTOUR IS PER STOREY since
    2026-09-06 — ``map3d.level_outlines`` overrides ``map3d.outline`` from one
    storey upward (:func:`outline_source_level`), which is how a building
    narrows as it rises. A location with
    neither gets no level plate at all, exactly as before — the synthesized
    square is a transition crutch for the payload's ``boundary``
    field, never a floor somebody drew.

    A PLATE MAY HAVE HOLES since "Treppen v2": every plate carries a ``holes``
    list of rings — empty on all but the floors a staircase arrives on, where
    the flight's footprint plus its head pad is missing so one can look up the
    stairwell and walk out of it (:func:`_plate_holes`). Every ring is clipped
    to the plate it belongs to, so a hole never hangs over an outline.
    """
    plates: List[Dict[str, Any]] = []
    plot = _drawn_boundary(map3d)
    level_floors = (map3d or {}).get("level_floors") or {}
    ground = min(levels)
    for level in levels:
        if level == 0:
            continue                        # the terrain is the floor here
        # PER STOREY since 2026-09-06: a building that narrows upwards draws
        # its own footprint on the storey where it narrows, and every storey
        # above inherits it (:func:`outline_source_level`). Without any drawn
        # contour the plot stands in, as it always did.
        contour = _outline_world(map3d, level) or plot
        if contour:
            plates.append({
                "level": level,
                "outline": contour,
                "holes": _plate_holes(flights, level, contour,
                                      by_centre=False),
                "top_y": _r(level * storey + LEVEL_PLATE_TOP),
                "thickness": LEVEL_PLATE_THICKNESS,
                "texture_kind": level_plate_kind(level, level_floors,
                                                 ground_kind),
                "opacity_role": _opacity_role(level, ground),
            })
    for recipe in recipes:
        level = int(recipe.get("level") or 0)
        if level == 0:
            continue                        # …and here (``floor_plan``)
        outdoor = bool(recipe.get("always_visible"))
        outline = _room_outline_world(recipe)
        if not outline:
            continue
        entry: Dict[str, Any] = {
            "level": level,
            "outline": outline,
            "holes": _plate_holes(flights, level, outline,
                                  by_centre=True),
            "top_y": _r(_room_floor_y(recipe, storey) + _plate_top(recipe)),
            "thickness": 0.0 if outdoor else ROOM_PLATE_THICKNESS,
            "opacity_role": _opacity_role(level, ground),
            "room_id": recipe.get("room_id") or "",
        }
        kind = str(((recipe.get("surfaces") or {}).get("floor")) or "").strip()
        if kind:
            entry["texture_kind"] = kind
        plates.append(entry)
    return plates


# ── Walls ───────────────────────────────────────────────────────────────

def ceiling_height_m(storey: float) -> float:
    """Clear wall/ceiling height of one storey over its floor (metres)."""
    return max(WALL_MIN_HEIGHT, storey - WALL_HEAD_ROOM)


def _ring_ccw(pts: List[List[float]]) -> bool:
    """Does this closed ring have a POSITIVE shoelace sum in the XZ plane?

    The ONE answer to "which side of an edge is outside": the contour walls
    take the outward normal of an edge from it (``nx, nz = (uz, −ux)`` where
    it holds, the mirrored pair where it does not) and a door drawn on that
    contour (:func:`_hull_doorways`) takes its own from the very same call, so
    shell and door can never disagree about which way a hole faces.

    ``ccw`` is the name this file has always used for it. In MAP view (x east,
    z south) a positive sum is a clockwise ring — ``world_geometry
    .polygon_signed_area`` says so and stores every boundary that way — but
    the name is not worth renaming across the geometry it labels.
    """
    area2 = 0.0
    for i, (x1, z1) in enumerate(pts):
        x2, z2 = pts[(i + 1) % len(pts)]
        area2 += x1 * z2 - x2 * z1
    return area2 > 0


def _edge_frame(a: List[float], b: List[float]) -> Optional[Tuple[float, float, float]]:
    """(ux, uz, length) of the directed edge a→b; None when degenerate."""
    dx = b[0] - a[0]
    dz = b[1] - a[1]
    length = math.hypot(dx, dz)
    if length < 1e-6:
        return None
    return (dx / length, dz / length, length)


def _subtract(spans: List[Tuple[float, float]],
              holes: List[Tuple[float, float]],
              min_len: float) -> List[Tuple[float, float]]:
    """Solid stretches = spans minus every hole, pieces below ``min_len``
    dropped. The ONE splitting routine — contour doors and room openings both
    run through it (no CSG anywhere)."""
    out = list(spans)
    for h0, h1 in holes:
        nxt: List[Tuple[float, float]] = []
        for s0, s1 in out:
            if h0 > s0:
                nxt.append((s0, min(s1, h0)))
            if h1 < s1:
                nxt.append((max(s0, h1), s1))
        out = nxt
    return [(s0, s1) for s0, s1 in out if s1 - s0 >= min_len]


def _segment_points(a: List[float], ux: float, uz: float,
                    s0: float, s1: float) -> Tuple[List[float], List[float]]:
    return ([_r(a[0] + ux * s0), _r(a[1] + uz * s0)],
            [_r(a[0] + ux * s1), _r(a[1] + uz * s1)])


# A room wall counts as sitting ON the contour when its edge is colinear
# within roughly a wall thickness (0.07 m) plus slack.
COLINEAR_TOL_M = 0.09


def _colinear_span(a: List[float], ux: float, uz: float, length: float,
                   pa: List[float], pb: List[float], *,
                   tolerance: float = COLINEAR_TOL_M) -> Optional[Tuple[float, float]]:
    """Span (t0, t1) that segment ``pa→pb`` covers on the directed edge
    starting at ``a`` with unit (ux, uz) — None when it is not colinear
    with the edge or the overlap is not worth a hole."""
    def proj(p: List[float]) -> Tuple[float, float]:
        t = (p[0] - a[0]) * ux + (p[1] - a[1]) * uz
        e = abs(-(p[0] - a[0]) * uz + (p[1] - a[1]) * ux)
        return t, e
    t0, e0 = proj(pa)
    t1, e1 = proj(pb)
    if max(e0, e1) > tolerance:
        return None
    lo, hi = sorted((t0, t1))
    lo = max(lo, 0.0)
    hi = min(hi, length)
    if hi - lo < MIN_WALL_PIECE_M:
        return None
    return (lo, hi)


def _contour_hit(pts: List[List[float]], at: List[float],
                 normal: List[float]) -> Optional[Tuple[int, float]]:
    """The nearest contour spot IN FRONT of a door — index of the contour edge
    the ray ``at + s·normal`` meets first and the position ``t`` of that hit
    along the edge. ``None`` when the ray meets no edge at all (a door drawn
    outside the floor plan).

    "In front of" is the door's own outward direction, not the shortest
    distance to the polygon: a door in a set-back room opens the hull ahead of
    itself, not on whatever wall happens to be nearest (§ 4.2, "Dome
    Morgenröte"). A door whose wall sits ON the contour line hits at s = 0;
    the colinear slack keeps the rounding of such a wall in front of it.
    """
    px, pz = at
    nx, nz = normal
    best: Optional[Tuple[int, float]] = None
    best_s = math.inf
    for i, a in enumerate(pts):
        b = pts[(i + 1) % len(pts)]
        frame = _edge_frame(a, b)
        if not frame:
            continue
        ux, uz, length = frame
        # at + s·n = a + t·u, solved by crossing the equation with u and n.
        den = nx * uz - nz * ux
        if abs(den) < 1e-9:
            continue            # the ray runs along this edge, it never meets
        rx, rz = a[0] - px, a[1] - pz
        s = (rx * uz - rz * ux) / den
        t = (rx * nz - rz * nx) / den
        if s < -COLINEAR_TOL_M or s >= best_s:
            continue
        if t < -1e-9 or t > length + 1e-9:
            continue
        best, best_s = (i, min(max(t, 0.0), length)), s
    return best


def _door_outward(entry: Dict[str, Any]) -> List[float]:
    """Unit normal of a doorway pointing AWAY from the room it was cut out of.

    ``along`` leaves two perpendiculars, and the room hull decides which one:
    it is wound CLOCKWISE by contract (the editor's ``planGeometry``: the
    interior lies to the RIGHT of every edge), so the outward side of the edge
    direction (ux, uz) is (uz, −ux) — the very number ``_room_walls`` puts on
    each wall piece as ``outward_normal``.

    No centre is measured for it. A room centroid answers a different question
    and gets it wrong on a concave hull: the vertex average of an L-shaped room
    lies in the cut-out corner, i.e. OUTSIDE the room, and would flip the
    normal of every door on the two walls facing that corner.
    """
    ux, uz = entry["along"]
    return [uz, -ux]


def _contour_walls(map3d: Dict[str, Any], levels: List[int], storey: float,
                   doors: List[Dict[str, Any]],
                   room_hulls: Optional[Dict[int, List[List[List[float]]]]] = None,
                   hull_walls: Optional[Dict[str, str]] = None,
                   ) -> List[Dict[str, Any]]:
    """The building contour as walls, per used level (§ A6).

    THE HULL TAKES ITS HOLE FROM THE DOOR (plan-betreten-und-tueren.md § 4.2):
    every outside doorway is projected forward onto the contour and opens it
    there, in the DOOR's clear width. ``doors`` carries one dict per outside
    doorway — ``level``, ``at`` (middle of the clear opening), ``normal`` (the
    door's outward unit normal), ``width`` and ``top_y`` (the world height the
    door's head reaches) — all of it derived from the ``doorways`` block the
    payload itself ships, never a second time from the openings. A door drawn
    ON the contour (``map3d.hull_openings``, § 6) adds ``hit`` — the (edge
    index, position) it was authored at — and skips the projection entirely.
    The hole lands on the door's OWN storey: a hull opens where a door is,
    and a building without one stays shut and is reported instead
    (``_problems``).
    The old fallback — one 0.8 m door mid in the southernmost piece whenever
    no door projected close enough — is gone.

    The hole is the door's CLEAR width measured along the contour edge: a door
    meeting the hull at an angle keeps its own width there instead of being
    stretched, and one clamped against a corner loses the part that runs past
    the edge rather than wrapping onto the next one.

    AND IT IS THE DOOR'S CLEAR HEIGHT (finding 2026-08-25): above ``top_y``
    the contour carries on as a LINTEL piece over the opening, exactly like
    the head a window has always had on a room wall. The projected hole used
    to run from the foot to the top of the shell, so a door in an outer wall
    read as a missing wall segment rather than as a door from outside.
    Where the contour has already yielded
    to a room hull the lintel yields with it: no wall there, no lintel there,
    and the room's own wall carries both.

    AND THE HOLE ITSELF CARRIES A DOOR LEAF (user decision 2026-08-25): a thin
    dark plate from the wall's foot to ``top_y``, flagged ``leaf`` — the door's
    counterpart to a window's glass pane, and the reason an exterior door is
    visible AS a door instead of as a dark rectangle of interior. It follows
    the lintel in everything: same span, clipped against the stretches that
    yielded to a room hull (there the ROOM wall's own leaf is the only one),
    and it is emitted only for a ``door``. A ``passage`` is an authored opening
    WITHOUT a door — a leaf there would state a door nobody drew — so its
    entry arrives with ``leaf`` False and the hole stays empty.

    ONE wall, one owner (finding 2026-07-27, "Haus von Kai": 27 colinear
    pairs, 16.5 m doubled → z-fighting the moment a wall texture landed on
    the room side): wherever an INDOOR room hull runs on the contour line,
    the contour piece yields — the room wall carries texture and openings, and
    its own wall gap IS the entrance there. ``room_hulls`` maps level → list of
    room outlines in world metres.

    ``map3d.wall_kind`` textures the shell and ``map3d.level_walls`` overrides
    it PER STOREY (:func:`level_wall_kind`): every emitted piece carries the
    kind of ITS level as ``texture_kind``, the same field a room wall gets from
    its own ``surfaces.wall``. Without a kind the contour stays untextured and
    the renderers fall back to ``style.wall_color``.
    """
    height = ceiling_height_m(storey)
    # ONE kind per storey, resolved once (:func:`level_wall_kind`): the
    # storey's own entry in ``level_walls``, else the shell-wide ``wall_kind``,
    # else the active plan hull's stored kind.
    wall_kinds = {lv: level_wall_kind(lv, (map3d or {}).get("level_walls"),
                                      str((map3d or {}).get("wall_kind") or ""))
                      or (hull_walls or {}).get(str(lv), "")
                  for lv in levels}
    walls: List[Dict[str, Any]] = []
    # THE STOREY IS THE OUTER LOOP SINCE 2026-09-06, because the CONTOUR is a
    # per-storey thing now: a building that narrows upwards has different edges
    # — a different NUMBER of edges — on the storey where it narrows, so an
    # edge index means nothing until one says which storey it belongs to.
    for level in levels:
        pts = _outline_world(map3d, level)
        if len(pts) < 3:
            continue
        # Winding decides which side is outside (:func:`_ring_ccw`).
        ccw = _ring_ccw(pts)

        # Edge index → the (span, head height, has a leaf, the leaf is a PROP)
        # the doors of THIS storey cut out of it. Hit-tested against this
        # storey's own contour: a door on the narrow top floor has nothing to
        # do with the wide ground floor's edges.
        cuts: Dict[int, List[Tuple[float, float, float, bool, bool]]] = {}
        for door in doors:
            if int(door.get("level") or 0) != level:
                continue
            # A door AUTHORED on the contour hands its edge and its position
            # along it over ready-made (§ 6): it lies ON the line, so there is
            # nothing to project it onto.
            hit = door.get("hit") or _contour_hit(pts, door["at"],
                                                  door["normal"])
            if not hit:
                continue
            i, t = hit
            half = _num(door.get("width")) / 2
            cuts.setdefault(i, []).append(
                (t - half, t + half, _num(door.get("top_y")),
                 bool(door.get("leaf")), bool(door.get("door_prop"))))

        for i, a in enumerate(pts):
            b = pts[(i + 1) % len(pts)]
            frame = _edge_frame(a, b)
            if not frame:
                continue
            ux, uz, length = frame
            nx = (uz if ccw else -uz)
            nz = (-ux if ccw else ux)
            door_cuts = list(cuts.get(i, []))
            # Room-hull spans on this contour edge: colinear within roughly
            # a wall thickness → the room wall owns that stretch.
            yielded: List[Tuple[float, float]] = []
            for hull in (room_hulls or {}).get(level, []):
                for j, ha in enumerate(hull):
                    hb = hull[(j + 1) % len(hull)]
                    span = _colinear_span(a, ux, uz, length, ha, hb)
                    if span:
                        yielded.append(span)
            holes = sorted(yielded + [(c[0], c[1]) for c in door_cuts])
            sink = WALL_SINK_M if level == 0 else 0.0
            foot = storey_floor_y(level, storey)
            # (span, foot, height, kind) of every piece of this edge on this
            # storey: the full-height runs between the holes first, then one
            # LINTEL over each door hole and one LEAF in it — both clipped
            # against the stretches that yielded to a room hull, because there
            # is no contour wall there to carry either. A door as tall as the
            # wall leaves no lintel and drops out; a passage carries no leaf.
            pieces: List[Tuple[float, float, float, float, str, bool]] = [
                (s0, s1, foot - sink, height + sink, "", False)
                for s0, s1 in _subtract([(0.0, length)], holes,
                                        MIN_WALL_PIECE_M)]
            for t0, t1, top_y, has_leaf, has_prop in door_cuts:
                span = (max(t0, 0.0), min(t1, length))
                if span[1] - span[0] < MIN_WALL_PIECE_M:
                    continue
                clipped = _subtract([span], sorted(yielded), MIN_WALL_PIECE_M)
                lintel = foot + height - top_y
                if MIN_WALL_PIECE_M <= lintel <= height:
                    pieces.extend((s0, s1, top_y, lintel, "lintel", False)
                                  for s0, s1 in clipped)
                # THE LEAF fills the CLEAR opening: from the wall's own foot
                # (never skirted — it is the door, not a wall standing in the
                # terrain) up to the door's head.
                if has_leaf and top_y - foot >= MIN_WALL_PIECE_M:
                    pieces.extend((s0, s1, foot, top_y - foot, "leaf",
                                   has_prop) for s0, s1 in clipped)
            for s0, s1, base_y, piece_h, kind, has_prop in pieces:
                start, end = _segment_points(a, ux, uz, s0, s1)
                entry: Dict[str, Any] = {
                    "level": level,
                    "from": start,
                    "to": end,
                    # The foot of the shell is the floor of its storey
                    # (:func:`storey_floor_y`) — the terrain on storey 0 since
                    # E5a, the level plate's top on every declared one. On
                    # storey 0 it goes ``WALL_SINK_M`` further down, into the
                    # ground, and the height grows by the same amount: the TOP
                    # edge is untouched and no relief under the wall can open a
                    # gap between it and the terrain (§ A16.9). A LINTEL over a
                    # door and the LEAF in it hang in the wall instead: they
                    # start at the door's head / at the floor line and are
                    # never skirted.
                    "base_y": _r(base_y),
                    "height": _r(piece_h),
                    "thickness": _r(WALL_THICKNESS * PANE_THICKNESS_FACTOR, 3)
                    if kind == "leaf" else WALL_THICKNESS,
                    "opacity_role": _opacity_role(level, min(levels)),
                    "outward_normal": [_r(nx), _r(nz)],
                }
                if kind == "leaf":
                    # The door itself (§ B1 ``leaf``): drawn dark and opaque,
                    # excluded from the facade culling like a glass pane, and
                    # no barrier — one walks THROUGH a door.
                    entry["leaf"] = True
                    if has_prop:
                        # A PROP fills this hole (v5) — same rule as on a room
                        # wall: the renderers skip the plate, the entry stays
                        # for hull opening detection (hull_facts._edge_openings).
                        entry["door_prop"] = True
                elif wall_kinds.get(level):
                    entry["texture_kind"] = wall_kinds[level]
                if kind == "lintel":
                    # Over the door one WALKS — the piece is drawn, it does not
                    # block (§ B1 ``lintel``).
                    entry["lintel"] = True
                walls.append(entry)
    return walls


def _room_wall_edges(recipe: Dict[str, Any]
                     ) -> Iterator[Tuple[int, List[float], float, float,
                                         float, List[Tuple[float, float,
                                                           Dict[str, Any]]]]]:
    """Every edge of a room that HAS a shell, as
    ``(index, a, ux, uz, length, spans)`` in world metres — ``spans`` are the
    ``(s0, s1, opening)`` triples the openings cut out of that edge, sorted
    along it.

    The ONE place an opening becomes geometry: the wall splitter below
    subtracts these spans, and ``_doorways`` turns the walkable ones into
    threshold primitives. Neither derives the clamp a second time. A room
    without a shell (outdoor zone, ``no_walls``, degenerate hull) yields
    nothing — no wall is cut there, so there is no doorway there either.
    """
    if recipe.get("always_visible") or recipe.get("no_walls"):
        return
    outline = [[_num(p[0]), _num(p[1])]
               for p in recipe.get("outline") or []]
    if len(outline) < 3:
        return
    for i, a in enumerate(outline):
        b = outline[(i + 1) % len(outline)]
        frame = _edge_frame(a, b)
        if not frame:
            continue
        ux, uz, length = frame
        spans: List[Tuple[float, float, Dict[str, Any]]] = []
        for op in recipe.get("openings") or []:
            try:
                if int(op.get("edge") or 0) != i:
                    continue
            except (TypeError, ValueError):
                continue
            half = min(_num(op.get("width_m")) / 2, length / 2)
            centre = min(max(_num(op.get("at")), 0.0), 1.0) * length
            spans.append((max(0.0, centre - half),
                          min(length, centre + half), op))
        spans.sort(key=lambda s: s[0])
        yield i, a, ux, uz, length, spans


def _opening_height(op: Dict[str, Any], wall_height: float) -> float:
    """CLEAR height of one opening in metres — its authored ``height_m``.

    Every stored opening carries the field (``map3d_sanitize._sanitize_opening``
    demands 0.4…10 m and drops the entry otherwise). A dict that does not — a
    hand-written fixture, a draft coming out of a generator — keeps the
    behaviour a missing number always had: the hole reaches the top of the
    wall, so no lintel is built over it. A height taller than the wall is
    clamped by the caller, which is the only place that knows the wall.
    """
    height = _num(op.get("height_m"))
    return height if height > 0 else wall_height


def door_prop_id(opening: Dict[str, Any], default_prop_id: str = "") -> str:
    """WHICH prop stands in this opening — ``""`` when none does.

    THREE-VALUED, and the same rule everywhere this file asks (user decision
    2026-08-27, plan-door-props-texture-slots.md):

    * the opening's own ``prop_id`` wins,
    * ``door_prop: "none"`` is the explicit "no prop here" and blocks the
      location default (an EMPTY ``prop_id`` is "nothing chosen", which is
      what the default is for),
    * otherwise the location's ``default_door_prop_id``,
    * and otherwise the open hole with the flat leaf, exactly as before.

    Only a ``door`` takes one: a window's hole is glass, and a ``passage`` is
    an authored opening WITHOUT a door — putting a leaf, let alone a prop, in
    either would state something nobody drew.

    A pure function of the two records on purpose: the wall splitter, the
    doorway list and the model spec all have to agree about which openings
    have a door prop, and they do because they all ask THIS.
    """
    if str(opening.get("type") or "door").lower() != "door":
        return ""
    own = str(opening.get("prop_id") or "").strip()
    if own:
        return own
    if str(opening.get("door_prop") or "").strip().lower() == "none":
        return ""
    return str(default_prop_id or "").strip()


def door_choice(opening: Dict[str, Any], *, default_prop_id: str = "",
                default_door_style: str = "", hull_door_styles=None,
                exterior: bool = False, shop: bool = False,
                door_styles=None) -> Dict[str, str]:
    """Pure spec 3.1 resolution; own choices precede the open-gap veto.

    Exterior describes contour geometry, never connectivity. Composition
    supplies the active hull style and its once-loaded door style catalog.
    """
    if str(opening.get("type") or "door").lower() != "door":
        return {}
    valid = (door_styles if door_styles is not None else
             ("plank", "panel", "glazed", "glass", "castle", "interior"))
    own = str(opening.get("prop_id") or "").strip()
    if own:
        return {"prop": own}
    own_style = str(opening.get("door_style") or "").strip()
    if own_style in valid:
        return {"style": own_style}
    if str(opening.get("door_prop") or "").strip().lower() == "none":
        return {}
    if str(default_prop_id or "").strip():
        return {"prop": str(default_prop_id).strip()}
    if default_door_style in valid:
        return {"style": default_door_style}
    key = ("shop_door_style" if exterior and shop else
           "door_style" if exterior else "interior_door_style")
    style = (hull_door_styles or {}).get(key)
    return {"style": style if style in valid else
            "panel" if exterior else "interior"}


def window_choice(opening, *, default_window_style="", hull_style=None,
                  window_styles=None) -> str:
    """Resolve a valid window style, falling through stale stored ids."""
    if window_styles is None:
        from app.core.window_styles import load_window_styles
        window_styles = load_window_styles()
    for value in (opening.get("window_style"), default_window_style,
                  (hull_style or {}).get("window_style"), "plain"):
        if isinstance(value, str) and value in window_styles:
            return value
    return "plain"


def _window_models(walls, *, styles, color, glass, bars) -> list:
    """Build from emitted panes; retain every fallback until its model exists."""
    from app.core import door_models
    groups = []
    out = []
    for wall in walls:
        if not wall.get("glass"):
            continue
        a, b = wall["from"], wall["to"]
        dx, dz = b[0] - a[0], b[1] - a[1]
        width = math.hypot(dx, dz)
        height = _num(wall.get("height"))
        if width <= .15 + 1e-9 or height <= .15:
            continue
        ux, uz = dx / width, dz / width
        centre = [(a[0]+b[0])/2, (a[1]+b[1])/2]
        duplicate = next((g for g in groups
            if g[0] == wall.get("level", 0)
            and math.hypot(centre[0]-g[1][0], centre[1]-g[1][1]) <= SHARE_TOL_M + 1e-9
            and abs(ux*g[2][1]-uz*g[2][0]) <= 1e-5), None)
        if duplicate is not None:
            if duplicate[3]:
                wall["window_model"] = True
            continue
        style = styles.get(wall.get("window_style")) or styles["plain"]
        nx, nz = wall.get("outward_normal") or [0, -1]
        meta = door_models.ensure_window_model(
            style, width, height, WALL_THICKNESS,
            outside=1 if -uz*nx+ux*nz > 0 else -1, bars=bars,
            color=color or style["frame_material"], glass=glass or style["glass_tint"])
        groups.append((wall.get("level", 0), centre, (ux, uz), meta is not None))
        if meta is None:
            continue
        wall["window_model"] = True
        sig = meta["sig"]
        out.append({
            "role": "prop", "id": "window:" + sig,
            "variants": _variants(meta.get("url") or f"/assets/doors/{sig}/model", ["full"],
                                  version_for_tier=lambda t: door_models.model_version(sig, t)),
            "room_id": wall.get("room_id", ""), "level": wall.get("level", 0),
            "fix_euler": None, "yaw_deg": _r(math.degrees(math.atan2(-uz, ux)) % 360, 1),
            "measure": "fit", "size_m": meta["size_m"],
            "anchor": [_r(a[0]-ux*.08), _r(a[1]-uz*.08)],
            "bottom_y": _r(_num(wall.get("base_y"))-.07),
            "slots": {"glass": {"preset": "glass"}},
        })
    return out


def _door_on_contour(map3d, level, a, ux, uz, length):
    """Reuse facade-hole colinearity against this storey's contour edges."""
    pts = _outline_world(map3d or {}, level)
    b = [a[0] + ux * length, a[1] + uz * length]
    for i, ca in enumerate(pts):
        cb = pts[(i + 1) % len(pts)]
        frame = _edge_frame(ca, cb)
        if frame and _colinear_span(ca, *frame, a, b) is not None:
            return True
    return False


def door_has_leaf(opening: Dict[str, Any]) -> bool:
    """Whether this door hole gets the plain LEAF at all.

    ``door_prop: "none"`` used to mean only "no PROP here", and the hole then
    fell back to the flat leaf — which every renderer draws as a solid brown
    plate, i.e. as a door. "None" now means what the word says: NOTHING hangs
    in this hole, it is an open gap like a passage (user decision 2026-08-29).

    The plain leaf stays reachable, because it is what a door that chose
    nothing gets: "Location default" at a location that names no door prop.

    A window or a passage never had a leaf to begin with.
    """
    if str(opening.get("type") or "door").lower() != "door":
        return False
    return str(opening.get("door_prop") or "").strip().lower() != "none"


def _door_prop_of(op: Dict[str, Any],
                  default_door_prop_id: str = "", **choice_options) -> Dict[str, Any]:
    """The INTERNAL ``_door_prop`` of ONE opening: which prop fills the hole
    (:func:`door_prop_id`), which jamb it hinges on, and whether anything
    hangs in it at all (:func:`door_has_leaf`).

    One answer for a room door (:func:`_doorways`) and for a door on the
    building outline (:func:`_hull_doorways`) alike — :func:`_door_prop_models`
    and the shell both read it off the doorway, so the two derivations must
    not drift apart.
    """
    choice = door_choice(op, default_prop_id=default_door_prop_id, **choice_options)
    return {
        "id": choice.get("prop", ""),
        "style": choice.get("style", ""),
        "hinge": ("right" if str(op.get("hinge") or "").strip().lower()
                  == "right" else "left"),
        "leaf": bool(choice) or door_has_leaf(op),
    }


def _room_walls(recipe: Dict[str, Any], storey: float,
                ground_level: int,
                default_door_prop_id: str = "", *, map3d=None,
                door_context=None, shopfront=False, window_context=None) -> List[Dict[str, Any]]:
    """One room's shell walls, split around its openings (§ A4).

    EVERY opening is cut the same way (finding 2026-08-25): the wall below it
    (a window's sill band, nothing under a door — one walks THROUGH a door,
    so its sill is ignored), the LINTEL above it up to the top of the wall,
    and a PANE filling the hole. A door used to be the exception — a gap all
    the way to the ceiling, its authored ``height_m`` unused — which is what
    left doorways open to the ceiling and made an outer wall look as if it had
    lost a whole segment.
    Mirrored openings (the neighbour's door in the shared wall) arrive
    pre-translated in the recipe and are treated exactly like own ones.
    Outdoor rooms have no shell at all (§ A5).

    THE PANE IN THE HOLE has two forms (user decision 2026-08-25): a window's
    translucent GLASS band, and a door's opaque dark LEAF from the floor to its
    head. Same mechanism, same thinness, one flag each — which is why the
    renderers needed almost no new code for the leaf. A ``passage`` gets
    neither: it is an authored opening WITHOUT a door, so its hole stays empty.

    ``no_walls`` is the per-room opt-out (open zone, pavilion, an area inside
    an area model): NOTHING is emitted — no segments, no window sill or head,
    no glass, no leaf. Everything else about the room stays: its plate, its
    openings in the ``rooms`` block (the 2D editor keeps drawing them), its
    markers and its diorama. The BUILDING's contour walls are untouched.
    """
    level = int(recipe.get("level") or 0)
    # Room shell walls stand on the ROOM's own floor (``_plate_top``): the
    # room plate (0.10) on a declared storey, the TERRAIN (0.0) on storey 0.
    base = _room_floor_y(recipe, storey) + _plate_top(recipe)
    height = ceiling_height_m(storey)
    kind = str(((recipe.get("surfaces") or {}).get("wall")) or "").strip()
    room_id = recipe.get("room_id") or ""
    role = _opacity_role(level, ground_level)
    walls: List[Dict[str, Any]] = []

    for _i, a, ux, uz, length, spans in _room_wall_edges(recipe):
        # Clockwise hull → the outward normal of (ux, uz) is (uz, −ux).
        normal = [_r(uz), _r(-ux)]

        def _emit(s0: float, s1: float, y: float, h: float,
                  thickness: float, glass: bool = False,
                  lintel: bool = False, leaf: bool = False,
                  door_prop: bool = False, window_style: str = "") -> None:
            if s1 - s0 < MIN_SEGMENT_M or h < MIN_SEGMENT_M:
                return
            # Only a piece that STANDS ON THE FLOOR gets the skirt (§ A16.9):
            # the full-height segments and a window's sill, never its head and
            # never its glass band — those start further up the wall. On a
            # declared storey the plate under the foot is still there and the
            # skirt is 0. A DOOR LEAF stands on the floor line and is NOT
            # skirted for it: it fills the CLEAR opening exactly, the threshold
            # primitive lies at its foot, and the jambs either side carry the
            # skirt that keeps the light out under the wall.
            sink = (WALL_SINK_M if (level == 0 and y <= 0.0 and not leaf)
                    else 0.0)
            start, end = _segment_points(a, ux, uz, s0, s1)
            entry: Dict[str, Any] = {
                "level": level,
                "from": start,
                "to": end,
                "base_y": _r(base + y - sink),
                "height": _r(h + sink),
                "thickness": _r(thickness, 3),
                "opacity_role": role,
                "room_id": room_id,
                "outward_normal": normal,
            }
            if glass:
                entry["glass"] = True
                entry["window_style"] = window_style
            elif leaf:
                # The door itself (§ B1 ``leaf``): opaque and dark, drawn like
                # a pane, out of the facade culling like a pane, and no
                # barrier — one walks THROUGH a door.
                entry["leaf"] = True
                if door_prop:
                    # …and a PROP fills this hole (v5): the renderers skip the
                    # plate, the prop is the door. The entry itself STAYS —
                    # hull opening detection (hull_facts._edge_openings)
                    # relies on the door leaves in ``walls``.
                    entry["door_prop"] = True
            elif kind:
                entry["texture_kind"] = kind
            if lintel:
                # It hangs over a WALKABLE gap: drawn like any wall, but it
                # bars nothing in a floor plan (§ B1 ``lintel``).
                entry["lintel"] = True
            walls.append(entry)

        for s0, s1 in _subtract([(0.0, length)],
                                [(sp[0], sp[1]) for sp in spans],
                                MIN_SEGMENT_M):
            _emit(s0, s1, 0.0, height, WALL_THICKNESS)
        # ONE HOLE, ONE SET OF PIECES. Two entries can describe the same hole:
        # the neighbour's MIRRORED copy of a party-wall door next to the door
        # this room authored itself, or the same opening entered twice. The
        # solid runs never showed it (``_subtract`` merges overlapping holes),
        # but every band did — two lintels, two panes, two leaves in one gap,
        # z-fighting each other. ``_doorways`` collapses exactly these cases
        # for the threshold (``_same_gap``); this is the same rule on the wall
        # itself, and the FIRST entry wins, as it does there.
        seen: List[Tuple[float, float]] = []
        for s0, s1, op in spans:
            if any(abs(s0 - p0) <= _SAME_SPAN_M
                   and abs(s1 - p1) <= _SAME_SPAN_M for p0, p1 in seen):
                continue
            seen.append((s0, s1))
            op_type = str(op.get("type") or "door").lower()
            window = op_type == "window"
            # A door/passage starts on the floor whatever a sill says: it is
            # walked through, and the threshold primitive lies at its foot.
            sill = min(_num(op.get("sill_m")), height) if window else 0.0
            top = min(sill + _opening_height(op, height), height)
            _emit(s0, s1, 0.0, sill, WALL_THICKNESS)
            # The head. Over a WALKABLE opening it is flagged: one walks under
            # it, so it must not become a barrier in anyone's floor plan. A
            # window's head needs no flag — its own sill blocks that span.
            _emit(s0, s1, top, height - top, WALL_THICKNESS,
                  lintel=op_type in _WALKABLE_TYPES)
            # The pane in the hole: glass for a window, the LEAF for a door.
            if window:
                _emit(s0, s1, sill, top - sill,
                      WALL_THICKNESS * PANE_THICKNESS_FACTOR, glass=True,
                      window_style=window_choice(op, **(window_context or {})))
            elif op_type == "door" and door_has_leaf(op):
                # A style door keeps its flat leaf here: compose_scene
                # suppresses it only once the Blender model exists.
                choice = door_choice(op, default_prop_id=default_door_prop_id,
                                     **(door_context or {}), exterior=_door_on_contour(
                                         map3d, level, a, ux, uz, length),
                                     shop=shopfront and level == 0)
                _emit(s0, s1, 0.0, top,
                      WALL_THICKNESS * PANE_THICKNESS_FACTOR, leaf=True,
                      door_prop=bool(choice.get("prop")))
    return walls


# ── Doorways ────────────────────────────────────────────────────────────

def _doorways(recipes: List[Dict[str, Any]], storey: float,
              default_door_prop_id: str = "",
              floor_levels: Set[int] = frozenset(), *, map3d=None,
              door_context=None, shopfront=False) -> List[Dict[str, Any]]:
    """Every walkable threshold of the location as a finished primitive
    (plan-betreten-und-tueren.md § 4.1).

    A doorway is EXACTLY the gap an opening cuts out of a wall — same source,
    same clamp (``_room_wall_edges``), no second derivation. Hence ``width_m``
    is the CLEAR width after the edge clamp, not the authored width for
    anyone to re-clamp, and ``height_m`` is the clear height after the same
    clamp against the wall — the number the lintel above the gap starts at.
    The consumer rule is: nothing is recalculated.

    ``base_y`` LEAVES this function as the foot of the wall the gap belongs to
    and is the finished number only after :func:`compose_scene` has run
    :func:`threshold_base_y` over it — the payload's ``base_y`` is the STANDING
    height of the adjoining rooms (§ B doorways), and where a room diorama
    declares one, that is not knowable here: it lives on the model spec, which
    is composed later.

    ONE gap in the wall = ONE entry. Two candidates are the same hole when all
    three of ``_same_gap`` hold: same wall DIRECTION, the two wall faces no
    further apart than the mirror's own ``SHARE_TOL_M`` (plus the rounding a
    mirrored ``at`` carries — 4 decimals of a world metre), and clamped
    spans that actually meet on that line. Three cases run through it:

    * the neighbour's mirrored copy (``room_recipe._mirrored_openings``) — it
      contributes only its room id;
    * BOTH rooms of a party wall authoring their own door at the same spot;
    * the same door authored twice in one room.

    The widest span wins the GEOMETRY (the gap is the union of the overlapping
    spans — ``at_world`` and ``width_m``), never the ORIENTATION: ``along``,
    the order of ``rooms`` and the door prop stay with the entry that was kept
    first, so ``rooms[0]`` is always the room whose wall this entry was cut out
    of. A mirrored copy runs backwards along the same line and names the
    neighbour first — letting it win those would put an authored hinge on the
    other jamb and open the door into the author's room.

    ``outside`` is GEOMETRY, not authored text — see below. The GROUND room
    never appears in ``rooms``: it has no walls, and ``outside`` already says
    the door leads onto it.

    ``floor_levels`` are the storeys that OWN a corridor room (§ 3.1): there,
    a door or passage whose author named no ``to`` opens into that corridor
    instead of out of the building, so it gets the corridor as its SECOND
    room and stops being an exterior door. A storey without a corridor keeps
    the old rule. The corridor is only ever the second room of a gap NO OTHER
    ROOM claims, which is why it is appended after the dedup, next to
    ``outside`` — a party wall's mirrored copy names its own room and wins.

    A window is no way out (``_WALKABLE_TYPES``), a room without a shell has
    no threshold, and the order is deterministic (level, position, rooms):
    consumers diff whole payloads.

    THE DOOR PROP rides along in the INTERNAL key ``_door_prop`` (v5): which
    prop fills this hole (:func:`door_prop_id`) and which side its hinge is
    on. It is resolved here because this is where an opening becomes a hole —
    :func:`_door_prop_models` is its only reader and :func:`compose_scene`
    strips the key before the payload leaves. ``hinge`` is read against THIS
    entry's ``along``, i.e. against the wall of ``rooms[0]`` — which is why
    the dedup above never lets a mirrored copy replace either of the two.
    """
    from app.models.world import GROUND_ROOM_ID, floor_room_id

    def _rooms_of(room_id: str, to: str) -> List[str]:
        out = [room_id]
        if to and to.lower() != "outside" and to != GROUND_ROOM_ID \
                and to != room_id:
            out.append(to)
        return out

    tol = SHARE_TOL_M + 1e-4
    wall_h = ceiling_height_m(storey)
    # (entry, unclamped centre) of the openings on their OWN room's wall, and
    # the neighbours' mirrored copies. Own ones are deduped FIRST, so an entry
    # is based on a room that owns its wall stretch wherever one exists.
    owned: List[Tuple[Dict[str, Any], List[float]]] = []
    mirrored: List[Tuple[Dict[str, Any], List[float]]] = []
    for recipe in recipes:
        room_id = str(recipe.get("room_id") or "")
        level = int(recipe.get("level") or 0)
        # The wall's own foot — the same number _room_walls stands its
        # full-height pieces on (room plate, storey and level included).
        base = _r(_room_floor_y(recipe, storey) + _plate_top(recipe))
        for _i, a, ux, uz, length, spans in _room_wall_edges(recipe):
            for s0, s1, op in spans:
                if str(op.get("type") or "door").lower() not in _WALKABLE_TYPES:
                    continue
                if s1 - s0 < MIN_SEGMENT_M:
                    continue  # a hole the splitter does not open is no way out
                to = str(op.get("to") or "").strip()
                entry = {
                    "level": level,
                    "at_world": [_r(a[0] + ux * (s0 + s1) / 2),
                                 _r(a[1] + uz * (s0 + s1) / 2)],
                    "along": [_r(ux), _r(uz)],
                    # WHICH KIND of walkable opening this is. A ``door`` has a
                    # leaf in its hole, a ``passage`` is an open gap (§ B1
                    # ``leaf``) — the contour reads it from here instead of
                    # looking the opening up a second time.
                    "type": str(op.get("type") or "door").lower(),
                    "width_m": _r(s1 - s0),
                    # CLEAR height of the gap, clamped to the wall exactly as
                    # the splitter clamps it: the wall over the door is a
                    # lintel, and this is where that lintel begins. Consumers
                    # do not re-derive it either — same rule as ``width_m``.
                    "height_m": _r(min(_opening_height(op, wall_h), wall_h)),
                    "base_y": base,
                    "rooms": _rooms_of(room_id, to),
                    # INTERNAL, dropped below: did the AUTHOR leave this
                    # opening's ``to`` empty? The corridor rule reads it after
                    # the dedup, and a merge keeps it only while EVERY
                    # candidate of the gap was unlabelled.
                    "_unlabelled": not to,
                    # INTERNAL, stripped in compose_scene — see the
                    # docstring. Whether anything hangs here AT ALL is part of
                    # it: the hull builder reads that from here rather than
                    # looking the opening up a second time, the same way it
                    # reads the type and the width.
                    "_door_prop": _door_prop_of(
                        op, default_door_prop_id, **(door_context or {}),
                        exterior=_door_on_contour(map3d, level, a, ux, uz, length),
                        shop=shopfront and level == 0),
                }
                # The CENTRE before the edge clamp: that point is identical on
                # both faces of a shared wall (up to the wall's own offset),
                # while the clamped middle moves in a corner.
                t = min(max(_num(op.get("at")), 0.0), 1.0) * length
                centre = [a[0] + ux * t, a[1] + uz * t]
                if op.get("mirrored"):
                    mirrored.append((entry, centre))
                else:
                    owned.append((entry, centre))

    def _same_gap(kept_entry: Dict[str, Any], kept_centre: List[float],
                  entry: Dict[str, Any], centre: List[float]) -> bool:
        """Are these two candidates the same hole in the same wall?

        Three questions, all of them geometric. The DIRECTION comes first: a
        door clamped into a corner has its unclamped centre exactly ON the
        corner, so two doors meeting there are zero metres apart while lying
        on two different walls — without this test the south threshold of an
        L-corner would be swallowed by the east one.
        """
        if kept_entry["level"] != entry["level"]:
            return False
        ux, uz = kept_entry["along"]
        vx, vz = entry["along"]
        # Same wall LINE: parallel or antiparallel within the slack the mirror
        # itself uses to call two faces one wall (~1°). Perpendicular walls
        # score 0 here and never meet again.
        if abs(ux * vx + uz * vz) < _WALL_PARALLEL:
            return False
        # ...and the two lines have to be the same line: the two faces of one
        # wall lie at most SHARE_TOL_M metres apart, which is exactly the
        # offset the mirror accepted.
        dx, dz = centre[0] - kept_centre[0], centre[1] - kept_centre[1]
        if abs(dx * uz - dz * ux) > tol:
            return False
        # ...and the CLAMPED spans have to MEET on that line. Two doors pushed
        # into the same corner from the two stretches of one straight line
        # share a point, not a gap — they stay two thresholds.
        t = ((entry["at_world"][0] - kept_entry["at_world"][0]) * ux
             + (entry["at_world"][1] - kept_entry["at_world"][1]) * uz)
        return (kept_entry["width_m"] + entry["width_m"]) / 2 - abs(t) > 1e-9

    kept: List[List[Any]] = []  # [entry, unclamped centre of its opening]
    for entry, centre in owned + mirrored:
        base: Optional[List[Any]] = None
        best_d = 0.0
        for pair in kept:
            if not _same_gap(pair[0], pair[1], entry, centre):
                continue
            d = math.hypot(pair[1][0] - centre[0], pair[1][1] - centre[1])
            # Ties keep the FIRST candidate — the room order of the payload.
            if base is None or d < best_d:
                base, best_d = pair, d
        if base is None:
            kept.append([entry, centre])
            continue
        base_entry = base[0]
        if entry["width_m"] > base_entry["width_m"] + 1e-9:
            # The gap is the union of the overlapping spans, so the wider
            # entry describes the GEOMETRY — and only that. Both candidates
            # lie on the same line, so the direction, the room order and the
            # door prop stay with the base: a mirrored copy runs backwards and
            # would move an authored hinge onto the other jamb.
            keep = {k: base_entry[k] for k in ("along", "rooms", "_door_prop")}
            keep["rooms"] = keep["rooms"] + [r for r in entry["rooms"]
                                             if r not in keep["rooms"]]
            # One labelled candidate is enough to make the gap a labelled one,
            # whichever of the two won the geometry.
            keep["_unlabelled"] = (bool(base_entry.get("_unlabelled"))
                                   and bool(entry.get("_unlabelled")))
            base_entry.update(entry)
            base_entry.update(keep)
            base[1] = centre
        else:
            for room_id in entry["rooms"]:
                if room_id not in base_entry["rooms"]:
                    base_entry["rooms"].append(room_id)
            base_entry["_unlabelled"] = (bool(base_entry.get("_unlabelled"))
                                         and bool(entry.get("_unlabelled")))

    out = [entry for entry, _c in kept]
    for entry in out:
        # THE CORRIDOR IS THE SECOND ROOM OF A GAP NOBODY ELSE CLAIMS (§ 3.1),
        # so it is decided HERE, after the dedup — never while an entry is
        # built. On a party wall the neighbour's mirrored copy arrives stamped
        # with its own ``to`` (``room_recipe._mirrored_openings``), and only
        # the finished entry knows whether that copy met this gap.
        if (entry.pop("_unlabelled", False) and len(entry["rooms"]) == 1
                and entry["level"] in floor_levels):
            entry["rooms"].append(floor_room_id(entry["level"]))
        # ``outside`` is decided HERE too, on the finished geometry, and never
        # on what an author typed into ``to``: after the dedup a single room
        # means no second room's wall meets this gap AND no corridor claims
        # it, i.e. it opens out of the building — onto the ground. A door or
        # passage someone left unlabelled on a storey without a corridor is
        # therefore a proper exterior door, not a doorway to nowhere.
        entry["outside"] = len(entry["rooms"]) == 1
    out.sort(key=lambda e: (e["level"], e["at_world"], e["rooms"]))
    return out


def _hull_doorways(map3d: Dict[str, Any], storey: float,
                   corridor_levels: Set[int],
                   default_door_prop_id: str = "", *, door_context=None, shopfront=False,
                   ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The doors drawn on the BUILDING OUTLINE itself (§ 6) as doorways, plus
    the findings of the ones that lead nowhere.

    A corridor has no walls, hence no openings (§ 3.4) — so a ground floor
    whose whole front is hallway had no way of carrying a front door.
    ``map3d.hull_openings`` is that door: an opening authored ON the contour
    instead of on a room wall (``map3d_sanitize._sanitize_map3d``), with ``edge``
    an INDEX into the storey's resolved outline (:func:`_outline_world`, i.e.
    through the ``level_outlines`` cascade) and ``at`` the fraction along that
    edge. The clamps are a room door's: the clear width is the authored one
    cut back to the edge, pushed far enough in that the hole stays on it, and
    the clear height is clamped against the wall so the lintel over it starts
    where every other lintel does.

    THE ENTRY IS A NORMAL OUTSIDE DOORWAY and everything downstream treats it
    as one: it opens into the storey's corridor (that one room), it is
    ``outside`` — which is what lets it satisfy ``no_building_entrance`` on
    level 0 without a word of its own — it carries the ``_door_prop`` of a
    room door, and the shell takes its hole from it like from every other
    outside door (§ 4.2). ``hull: True`` marks it for the consumer that asks
    whose wall this threshold was cut from: nobody's, it IS the wall.

    NO PROJECTION (spec § 6). A room door is ray-cast onto the contour
    (:func:`_contour_hit`) because it stands somewhere inside the building; a
    hull door is authored on the contour, so the edge and the position along
    it are GIVEN. Both travel to :func:`_contour_walls` in the internal
    ``_hull_hit`` key, which :func:`compose_scene` strips like ``_door_prop``
    — the hole then lands on the very edge the author drew on, with no
    tolerance in between and no second derivation of a number we already have.

    THE OUTWARD NORMAL IS THE EDGE'S, measured with the same shoelace
    :func:`_contour_walls` takes the winding from: a ring whose signed double
    area is positive has the outside of the directed edge (ux, uz) at
    (uz, −ux), and a ring wound the other way flips both. There is no room
    hull to ask here (:func:`_door_outward`), because no room was pierced.

    ``along`` IS THE EDGE DIRECTION a→b, not the direction of a room wall,
    and ``rooms[0]`` is the CORRIDOR — a room without walls. Both matter to a
    consumer: the hinge is read against that edge direction, so an author's
    "left" is the end the outline's own winding comes from, and the leaf hangs
    in a piece of the HULL (``_contour_walls``) instead of in a room wall,
    because the corridor has none to hang it in.

    NOT DEDUPLICATED against room doors. A hull door pierces no room's wall,
    so there is no gap it could be the second candidate of, and it is appended
    after :func:`_doorways` has finished (``compose_scene``). Drawn on the
    same stretch of contour a room's outside door already projects onto, the
    two holes overlap and two leaves stack in one opening — the editor is what
    keeps that from being authored; the composer states no finding about it,
    because "close to another door" has no threshold that is not arbitrary.

    An opening on a storey WITHOUT a corridor room is dropped and REPORTED
    (``hull_opening_without_corridor``, once per storey): it would open the
    hull onto a storey where nobody can arrive. One that names an edge the
    storey's footprint does not have — an outline redrawn with fewer corners,
    a cascade that now resolves elsewhere, a degenerate edge — is dropped and
    REPORTED too (``hull_opening_off_the_outline``, once per opening, with the
    edge it names): the author's door would otherwise vanish without a word.
    A WINDOW is the one silent case: it is not a threshold by definition
    (``_WALKABLE_TYPES``) and the hull knows no sill, so there is nothing to
    report and nothing to fix.
    """
    from app.models.world import floor_room_id
    out: List[Dict[str, Any]] = []
    problems: List[Dict[str, Any]] = []
    reported: Set[int] = set()
    wall_h = ceiling_height_m(storey)
    for op in (map3d or {}).get("hull_openings") or []:
        if not isinstance(op, dict):
            continue
        # A window is no way through, and that is a definition rather than a
        # defect: no finding, nothing for the author to fix.
        if str(op.get("type") or "door").lower() not in _WALKABLE_TYPES:
            continue
        try:
            level = int(op.get("level") or 0)
        except (TypeError, ValueError):
            continue
        if level not in corridor_levels:
            # ONCE PER STOREY, not once per door: the finding carries nothing
            # but the level, so a second entry would be the same sentence
            # twice in the editor's list.
            if level in reported:
                continue
            reported.add(level)
            problems.append({
                "kind": "hull_opening_without_corridor",
                "level": level,
                "message": "A door on the building outline opens into the "
                           "storey's corridor, and this storey has none: "
                           "switch the hallway on, or remove the door.",
            })
            continue
        # THE EDGE HAS TO EXIST — no footprint, no such index, or an edge of
        # no length: all three mean the door stands nowhere, and all three are
        # reported rather than swallowed (§ 4.3, "findings instead of silent
        # repairs"). The author drew this door; a redrawn outline must not
        # make it disappear in silence.
        pts = _outline_world(map3d, level)
        edge = op.get("edge")
        frame = None
        if len(pts) >= 3 and isinstance(edge, int) \
                and not isinstance(edge, bool) and 0 <= edge < len(pts):
            frame = _edge_frame(pts[edge], pts[(edge + 1) % len(pts)])
        if frame is None:
            problems.append({
                "kind": "hull_opening_off_the_outline",
                "level": level,
                "edge": edge,
                "message": "A door on the building outline points at an edge "
                           "this storey's footprint no longer has: move the "
                           "door onto an existing edge of the storey, or "
                           "remove it.",
            })
            continue
        a = pts[edge]
        ux, uz, length = frame
        ccw = _ring_ccw(pts)
        nx, nz = (uz if ccw else -uz), (-ux if ccw else ux)
        half = min(_num(op.get("width_m")), length) / 2
        t = min(max(_num(op.get("at")), 0.0), 1.0) * length
        t = min(max(t, half), length - half)
        out.append({
            "level": level,
            "at_world": [_r(a[0] + ux * t), _r(a[1] + uz * t)],
            "along": [_r(ux), _r(uz)],
            "type": str(op.get("type") or "door").lower(),
            "width_m": _r(2 * half),
            "height_m": _r(min(_opening_height(op, wall_h), wall_h)),
            "base_y": _r(storey_floor_y(level, storey)),
            "rooms": [floor_room_id(level)],
            "outside": True,
            "hull": True,
            # The edge's own outward normal — see the docstring. It is in the
            # PAYLOAD because a hull door has no room whose hull a consumer
            # could read the side off (``_door_outward``).
            "outward_normal": [_r(nx), _r(nz)],
            # INTERNAL, stripped in compose_scene: the finished contour hit,
            # so the shell cuts on the authored edge instead of ray-casting a
            # point that already lies on it.
            "_hull_hit": (edge, t),
            # INTERNAL, stripped in compose_scene — as on a room door.
            "_door_prop": _door_prop_of(
                op, default_door_prop_id, **(door_context or {}),
                exterior=True, shop=shopfront and level == 0),
        })
    return out, problems


def threshold_base_y(sides: List[Tuple[float, Optional[float]]]) -> float:
    """The height a threshold LIES AT: the standing height of the rooms it
    joins (finding 2026-08-16, floating thresholds).

    ``sides`` is one ``(wall_foot_y, declared_walk_y_world)`` pair per adjoining
    room, both in scene metres. A room whose diorama DECLARES its walkable
    surface (the admin's ``walk_y``, resolved to ``walk_y_world`` on the model
    spec) says where one stands in that room; without a declaration the foot of
    the wall the gap was cut from is the floor, exactly as before.

    Two rooms → the HIGHER standing height wins: one steps OVER a threshold,
    never into it. An outside door has ONE side, the room's — the other side
    meets the plot surface.

    A pure function on purpose: this rule is the whole computation, and the
    smoke feeds it the numbers of the finding directly instead of reading them
    back out of a payload.
    """
    if not sides:
        return 0.0
    return max(foot if walk is None else float(walk) for foot, walk in sides)


# ── Problems ────────────────────────────────────────────────────────────

# A room corner is "out" only past this much — the boundary is stored to the
# centimetre, so a plan drawn flush against an edge must not be flagged.
_BOUNDARY_TOL_M = 0.01


def rooms_outside_boundary(recipes: List[Dict[str, Any]],
                           boundary: Any) -> List[str]:
    """The ids of rooms whose floor plan sticks out of the location boundary.

    Both sides are LOCAL METRES around the pin and, since v6 (Nr. 2), stored
    that way — there is no conversion left on either side, so "outside" means
    here exactly what it means in the composed scene. The room rectangle needs
    no special case: ``compose_recipe`` already resolved it into an outline.

    Measured with ``polygon_distance``, which is 0 anywhere INSIDE the
    polygon including its edges — a plan drawn flush against the boundary is
    legal, only a point further than ``_BOUNDARY_TOL_M`` out counts. Tested
    are the outline corners AND each edge's midpoint: with a concave
    boundary (a U), a room edge can cross the opening while both corners
    stand inside the arms, and the midpoint is the cheap witness for that.
    Ids come back in recipe order; an empty list means everything fits.
    """
    from app.core.world_geometry import polygon_area, polygon_distance
    if polygon_area(boundary) <= 0:
        return []
    out: List[str] = []
    for recipe in recipes:
        outline = _room_outline_world(recipe)
        if not outline:
            continue
        probes = list(outline)
        n = len(outline)
        probes.extend(((outline[i][0] + outline[(i + 1) % n][0]) / 2.0,
                       (outline[i][1] + outline[(i + 1) % n][1]) / 2.0)
                      for i in range(n))
        if any(polygon_distance(px, pz, boundary) > _BOUNDARY_TOL_M
               for px, pz in probes):
            out.append(str(recipe.get("room_id") or ""))
    return out


def _problems(location: Dict[str, Any], map3d: Dict[str, Any],
              shell_levels: Set[int], doorways: List[Dict[str, Any]],
              recipes: List[Dict[str, Any]],
              flights: Optional[List[Dict[str, Any]]] = None,
              boundary_openings: Optional[List[Dict[str, Any]]] = None,
              ) -> List[Dict[str, Any]]:
    """Findings instead of silent repairs (plan-betreten-und-tueren.md § 4.3).

    ``rooms_without_layout`` — the location has a contour, it has rooms, and
    not ONE of them composed a recipe (every layout is missing or degenerate).
    That is the quiet version of the sealed hull: without a recipe there is no
    shell either, so ``shell_levels`` stays empty and ``no_building_entrance``
    below can never speak up. The contour then stands over nothing at all.
    The GROUND room never counts — its layout is props and markers, not a
    floor plan somebody can enter (§ A13a). The room
    COUNT rides along as its own field: ``message`` is looked up as a whole
    sentence by the i18n layer, so it must stay free of numbers.

    ``no_building_entrance`` — ALL of:

    * the location has a floor-plan contour, so there is a hull to be sealed;
    * at least one room WITH A SHELL stands on level 0 (``shell_levels``) —
      that is what makes the hull a building. A contour holding nothing but
      outdoor zones or ``no_walls`` rooms is not one: such a room cannot carry
      a door at all, so there would be nothing for the author to fix;
    * not ONE doorway on level 0 leads outside. A DOOR ON THE OUTLINE counts
      like any other (§ 6): it is an ``outside`` doorway on its storey, so a
      ground floor whose whole front is hallway is answered by drawing one —
      no second rule here.

    Then nobody can get in, and since the "one door mid in the south wall"
    fallback is gone (§ 4.2) nothing hides it any more. The composer only
    states it; the floor-plan editor and the 3D client display it.

    ``openings_without_walls`` — at least one room carries openings in its
    layout while its walls are switched off (``no_walls``, or the outdoor
    ``always_visible``). ``_room_wall_edges`` yields nothing for such a room,
    so door, window, glass, door leaf and threshold all silently cease to
    exist in 3D —
    while the 2D floor plan keeps drawing the very openings the author
    authored. A wall-less room WITHOUT openings is perfectly legal (open
    zone, pavilion) and stays quiet; only the combination is the trap. Fires
    once per location, with the number of affected rooms as its own field.

    ``boundary_self_intersection`` — the drawn location boundary crosses
    itself (contract v6 Nr. 1). Concave is fine, a bow tie is not: the
    triangulated level plate, the ramp ring and every point-in-location test
    become ambiguous there. Still only a warning — the outline is stored as
    drawn and nothing is repaired behind the author's back.

    ``room_outside_boundary`` — a room's floor plan reaches out of that
    boundary (contract v6 Nr. 9), so it would stand on ground the location
    does not own. Only checked when a valid boundary exists; the affected
    room ids ride along as their own field, since ``message`` is translated
    as a whole sentence.
    """
    out: List[Dict[str, Any]] = []
    from app.models.world import GROUND_ROOM_ID, is_floor_room
    # TWO DIFFERENT QUESTIONS, TWO DIFFERENT CONTOURS (review 2026-09-06).
    # ``rooms_without_layout`` asks "is there a drawn building at all, standing
    # over nothing?" — ANY storey's contour answers that, and a location whose
    # only polygon sits in ``level_outlines`` would otherwise never be asked.
    # ``no_building_entrance`` asks about the GROUND FLOOR specifically: a door
    # on an upper storey opens the hull up there and still lets nobody in.
    ground_contour = len(_outline_world(map3d, 0)) >= 3
    any_contour = ground_contour or any(
        len(_outline_world(map3d, lv)) >= 3
        for lv in ({int(r.get("level") or 0) for r in recipes}
                   | set(_level_outline_levels(map3d))))
    # The GROUND room is out: it is the location's open surface and NEVER
    # carries a layout (the sanitizer strips one), so counting it would blame
    # the author for a room that cannot be drawn. A STOREY CORRIDOR is out for
    # the very same reason (§ 3.4): the server puts it there, its plate and
    # hull are the location's, and no author can draw it a floor plan.
    rooms = [r for r in (location.get("rooms") or [])
             if isinstance(r, dict)
             and str(r.get("id") or "") != GROUND_ROOM_ID
             and not is_floor_room(str(r.get("id") or ""))]
    # …and its RECIPE is out of the count for the same reason: a yard full of
    # props (§ A13a) composes a recipe, but it is not a room somebody can
    # enter, so it must not silence this finding.
    room_recipes = [r for r in recipes if not r.get("is_ground")]
    if any_contour and rooms and not room_recipes:
        out.append({
            "kind": "rooms_without_layout",
            "location_id": str(location.get("id") or ""),
            "room_count": len(rooms),
            "message": "No room of this location has a floor plan: the drawn "
                       "contour holds nothing that can be entered. Draw a "
                       "layout for at least one of its rooms.",
        })
    if (ground_contour
            and 0 in shell_levels
            and not any(d.get("outside") and int(d.get("level") or 0) == 0
                        for d in doorways)):
        out.append({
            "kind": "no_building_entrance",
            "location_id": str(location.get("id") or ""),
            # The GROUND FLOOR is what the rule is about: a door on an upper
            # storey opens the hull up there and still leaves nobody a way in
            # from outside, so the wording must not claim there is no door.
            # …and BOTH ways of drawing one are named: a ground floor whose
            # whole front is hallway has no room wall to put a door in, and
            # its front door goes on the building outline (§ A13c).
            "message": "No outside door on the ground floor: this building "
                       "cannot be entered from outside. Draw a door leading "
                       "outside on one of its ground-floor rooms, or a door "
                       "on the building outline of the hallway storey "
                       "(map3d.hull_openings).",
        })
    # Openings drawn into a room whose walls are off: the recipe carries them,
    # but no wall is ever split there, so nothing of them is built.
    # Only the room's OWN openings count: a neighbour's door into an outdoor
    # zone is mirrored into the zone's recipe (``mirrored``), but it is built
    # in the neighbour's wall and nothing of it is lost (finding 2026-10-20,
    # a café's terrace door).
    wall_less = [r for r in recipes
                 if (r.get("no_walls") or r.get("always_visible"))
                 and [op for op in (r.get("openings") or [])
                      if not op.get("mirrored")]]
    if wall_less:
        out.append({
            "kind": "openings_without_walls",
            "location_id": str(location.get("id") or ""),
            "room_count": len(wall_less),
            "message": "Rooms have doors or windows drawn, but their walls "
                       "are switched off — nothing of it is built in 3D. "
                       "Check 'Render walls' in the room layout.",
        })
    # The drawn location boundary (v6): its own two findings. Both are pure
    # geometry over the stored local-metre points, so they read the same for
    # the floor-plan editor and the 3D client.
    from app.core.world_geometry import polygon_self_intersects
    boundary = (map3d or {}).get("boundary")
    if polygon_self_intersects(boundary):
        out.append({
            "kind": "boundary_self_intersection",
            "location_id": str(location.get("id") or ""),
            "message": "The drawn location boundary crosses itself: what is "
                       "inside and what is outside is ambiguous there. "
                       "Redraw the outline without crossing edges.",
        })
    stray = rooms_outside_boundary(recipes, boundary)
    if stray:
        out.append({
            "kind": "room_outside_boundary",
            "location_id": str(location.get("id") or ""),
            "room_ids": stray,
            "room_count": len(stray),
            "message": "Rooms reach out of the location boundary: their "
                       "floor plan stands on ground this location does not "
                       "cover. Move them inside or widen the boundary.",
        })
    out.extend(_narrowed_storey_problems(location, map3d, recipes,
                                         flights or []))
    if boundary_openings:
        from app.core.world_geometry import point_in_polygon
        contour0 = _outline_world(map3d, 0)
        walled_rooms0 = [
            _room_outline_world(r) for r in recipes
            if not r.get("is_ground")
            and int(r.get("level") or 0) == 0
            and not (r.get("no_walls") or r.get("always_visible"))
        ]
        walled_rooms0 = [poly for poly in walled_rooms0 if len(poly) >= 3]
        for gate in boundary_openings:
            at_w = gate.get("at_world")
            inw = gate.get("inward")
            if not (isinstance(at_w, (list, tuple)) and len(at_w) >= 2
                    and isinstance(inw, (list, tuple)) and len(inw) >= 2):
                continue
            qx = float(at_w[0]) + float(inw[0]) * 0.25
            qz = float(at_w[1]) + float(inw[1]) * 0.25
            in_contour = len(contour0) >= 3 and point_in_polygon(qx, qz, contour0)
            in_room = any(point_in_polygon(qx, qz, poly) for poly in walled_rooms0)
            if in_contour or in_room:
                out.append({
                    "kind": "gate_blocked_by_building",
                    "location_id": str(location.get("id") or ""),
                    "message": "A gate of the plot lies on a building — a gate "
                               "must sit on open ground; buildings are entered "
                               "through their outside doors.",
                })
                break
    return out


def _narrowed_storey_problems(location: Dict[str, Any], map3d: Dict[str, Any],
                              recipes: List[Dict[str, Any]],
                              flights: List[Dict[str, Any]],
                              ) -> List[Dict[str, Any]]:
    """What a building that NARROWS as it rises can get wrong (§ G3).

ONLY STOREYS WHOSE SHAPE COMES FROM ``level_outlines`` ARE JUDGED — its
    own entry OR one inherited through the cascade. A storey standing on the
    building's plain ``outline`` has always been able to hold a room reaching
    past the contour: that is how an outbuilding, an area location or a
    balcony is drawn, and turning it into a finding would put a warning on
    every world that never touched this feature.

    THE INHERITING STOREY COUNTS TOO (review finding 2026-09-06). Judging only
    the storey that drew the polygon missed the more likely mistake by far: a
    tower drawn once on storey 1 hands its narrow shape to 2, 3 and 4, and a
    room — or a staircase head — left standing out there on storey 2 got no
    finding at all while its plate silently clipped the hole away. Inheriting
    is new behaviour itself, so nothing old can trip over this.

    The narrowing is what creates the mistake: floor that was there on the
    storey below is not there any more, and a room, a staircase head or a lift
    platform standing in the missing part stands on nothing.

    All three are WARNINGS, like every other finding here: the composer states
    them and builds what it was given (:func:`clip_ring_to_outline` already
    trims a hole that hangs over the edge). Nothing is repaired behind the
    author's back.
    """
    out: List[Dict[str, Any]] = []
    loc_id = str(location.get("id") or "")
    if not isinstance((map3d or {}).get("level_outlines"), dict):
        return out
    # Every storey IN PLAY: the ones that drew a polygon, the ones rooms stand
    # on, and the ones a flight starts from or arrives at. A storey is judged
    # when its shape comes from ``level_outlines`` at all — inherited counts.
    in_play: Set[int] = set(_level_outline_levels(map3d))
    for recipe in recipes:
        in_play.add(int(recipe.get("level") or 0))
    for flight in flights:
        in_play.add(int((flight.get("block") or {}).get("from_level") or 0))
        in_play.add(int((flight.get("hole") or {}).get("level") or 0))
    narrowed: Dict[int, List[List[float]]] = {}
    for lv in in_play:
        if outline_source_level(map3d, lv) is None:
            continue
        pts = _outline_world(map3d, lv)
        if len(pts) >= 3:
            narrowed[lv] = pts
    if not narrowed:
        return out

    for lv, contour in sorted(narrowed.items()):
        # INDOOR rooms only: an outdoor room is a zone on a surface, not a
        # floor the storey has to carry.
        on_level = [r for r in recipes
                    if int(r.get("level") or 0) == lv
                    and not r.get("always_visible")
                    and not r.get("is_ground")]
        stray = rooms_outside_boundary(on_level, contour)
        if stray:
            out.append({
                "kind": "room_outside_level_outline",
                "location_id": loc_id,
                "level": lv,
                "room_ids": stray,
                "room_count": len(stray),
                "message": "Rooms reach out of this storey's footprint: "
                           "the storey is narrower than the one below, and "
                           "their floor plan stands where this floor has no "
                           "floor. Move them inside or widen the storey.",
            })

    # A FLIGHT NEEDS BOTH ENDS. Its foot stands on the storey it starts from,
    # its hole opens the storey it arrives on — and a narrowed storey can have
    # dropped the ground under either. Each is reported at the storey the
    # ground is missing on, so the author is told which floor to widen.
    for flight in flights:
        # The flight's own numbers live in its ``block`` (:func:`_stair_flights`
        # returns extras/block/hole): ``at`` is the FOOT in world metres — the
        # spot the first tread begins — and ``from_level`` the storey it
        # stands on. ``block.foot``/``block.head`` are the 3D landing points,
        # not this.
        block = flight.get("block") or {}
        at = block.get("at") or []
        start = int(block.get("from_level") or 0)
        if (len(at) == 2 and start in narrowed
                and not _point_in_polygon(_num(at[0]), _num(at[1]),
                                          narrowed[start])):
            out.append({
                "kind": "stair_outside_level_outline",
                "location_id": loc_id,
                "level": start,
                "message": "A staircase starts outside this storey's "
                           "footprint: its first tread stands where this "
                           "floor has no floor. Move the flight, or widen "
                           "the storey.",
            })
        hole = flight.get("hole") or {}
        arrive = int(hole.get("level") or 0)
        centre = hole.get("center") or []
        if len(centre) != 2 or arrive not in narrowed:
            continue
        if _point_in_polygon(_num(centre[0]), _num(centre[1]),
                             narrowed[arrive]):
            continue
        out.append({
            "kind": "stair_outside_level_outline",
            "location_id": loc_id,
            "level": arrive,
            "message": "A staircase arrives outside this storey's footprint: "
                       "it opens no hole, so the climb ends under a closed "
                       "floor. Move the flight, or widen the storey.",
        })

    lift = (map3d or {}).get("elevator")
    if isinstance(lift, (list, tuple)) and len(lift) == 2:
        lx, lz = _num(lift[0]), _num(lift[1])
        missing = sorted(lv for lv, contour in narrowed.items()
                         if not _point_in_polygon(lx, lz, contour))
        if missing:
            out.append({
                "kind": "elevator_outside_level_outline",
                "location_id": loc_id,
                "levels": missing,
                "message": "The lift stands outside the footprint of one or "
                           "more storeys: there is no floor to step out onto "
                           "there. Move the lift, or widen those storeys.",
            })
    return out


# ── Extras (elevator, stairs) ───────────────────────────────────────────

def _box(kind: str, cx: float, cy: float, cz: float,
         w: float, h: float, d: float, **extra: Any) -> Dict[str, Any]:
    """ONE primitive form for the extras: an axis-aligned box by centre+size."""
    entry = {"kind": kind,
             "center": [_r(cx), _r(cy), _r(cz)],
             "size": [_r(w), _r(h), _r(d)]}
    entry.update(extra)
    return entry


def _elevator(map3d: Dict[str, Any], levels: List[int],
              storey: float) -> List[Dict[str, Any]]:
    """The elevator of a building: shaft columns + roof, glass on three sides
    (the side facing the building centre stays open), a pad per level and a
    static cabin on the ground floor (§ A6). ``map3d.elevator`` is a POINT IN
    LOCAL METRES since v6 (Nr. 2), like every other plan coordinate — the
    [0,1]² domain is gone. All sizes are metres — the
    legacy figure scale the caller used to hand in as k (storey / 3, the
    preview's kEl) is gone with E4: one metre is one metre.
    """
    pos = (map3d or {}).get("elevator")
    if not isinstance(pos, (list, tuple)) or len(pos) != 2:
        return []
    ex, ez = _num(pos[0]), _num(pos[1])
    # ``map3d.elevator_kind`` (v13): the surface-texture kind of the lift's
    # OPAQUE parts — columns, roof, pads, cabin. Glass stays glass.
    kind = str((map3d or {}).get("elevator_kind") or "").strip()
    tex: Dict[str, Any] = {"texture_kind": kind} if kind else {}
    top_level = max([0] + list(levels))
    # The shaft reaches the floor of the storey ABOVE the topmost one, which is
    # always a declared storey (``top_level`` ≥ 0) and therefore unchanged by
    # E5a. Every other height here comes off :func:`storey_floor_y`.
    shaft_top = storey_floor_y(top_level + 1, storey)
    outer = ELEVATOR_SHAFT_M
    column = max(ELEVATOR_COLUMN_M, 0.05)

    out: List[Dict[str, Any]] = []
    for sx in (-1, 1):
        for sz in (-1, 1):
            out.append(_box("elevator_shaft",
                            ex + sx * (outer - column) / 2, shaft_top / 2,
                            ez + sz * (outer - column) / 2,
                            column, shaft_top, column, **tex))
    out.append(_box("elevator_shaft", ex, shaft_top + ELEVATOR_ROOF_THICKNESS / 2,
                    ez, outer, ELEVATOR_ROOF_THICKNESS, outer, **tex))
    # Open side = the dominant axis of the elevator's offset, pointing at the
    # building centre; the other three sides are glazed.
    if abs(ex) >= abs(ez):
        open_side = "west" if ex > 0 else "east"
    else:
        open_side = "north" if ez > 0 else "south"
    sides = (
        ("north", ex, ez - outer / 2, outer, ELEVATOR_GLASS_THICKNESS),
        ("south", ex, ez + outer / 2, outer, ELEVATOR_GLASS_THICKNESS),
        ("west", ex - outer / 2, ez, ELEVATOR_GLASS_THICKNESS, outer),
        ("east", ex + outer / 2, ez, ELEVATOR_GLASS_THICKNESS, outer),
    )
    for side, gx, gz, gw, gd in sides:
        if side == open_side:
            continue
        out.append(_box("elevator_glass", gx, shaft_top / 2, gz,
                        gw, shaft_top, gd, side=side))
    pad = ELEVATOR_PAD_M
    for level in levels:
        # THE PAD LIES ON THE FLOOR OF ITS STOREY, one ``PROP_CLEARANCE``
        # above it — the floor being :func:`storey_floor_y`, so on storey 0
        # that is the terrain and on a declared storey the level plate's top.
        # The clearance is what every other ground primitive already keeps
        # (finding 7b, plan-treppen-v2.md): with the top EXACTLY on the datum
        # the pad and the floor it marks are coplanar and flicker against each
        # other, and no renderer can break the tie without a depth bias.
        out.append(_box("elevator_pad", ex,
                        storey_floor_y(level, storey) + PROP_CLEARANCE
                        - ELEVATOR_PAD_THICKNESS / 2,
                        ez, pad, ELEVATOR_PAD_THICKNESS, pad, level=level,
                        **tex))
    cabin = ELEVATOR_CABIN_M
    cabin_h = max(ELEVATOR_CABIN_STOREY_FRAC * storey, 0.3)
    out.append(_box("elevator_cabin", ex,
                    storey_floor_y(0, storey) + cabin_h / 2, ez,
                    cabin, cabin_h, cabin, level=0, **tex))
    return out


def _stair_flights(map3d: Dict[str, Any],
                   storey: float) -> List[Dict[str, Any]]:
    """The staircases of a location, each computed ONCE (§ A6, Nachtrag
    "Treppen (v2)").

    THREE CONSUMERS, ONE CALCULATION. A flight ends up in the payload three
    times over — as the boxes a renderer builds a mesh from, as the ``stairs[]``
    block a renderer walks and the plan preview draws, and as the hole it cuts
    into the floor it arrives on — and the run, the step count and the two
    landings must be the SAME numbers in all three. So this returns one entry
    per flight and nobody derives a stair from a stair primitive again:

    * ``extras`` — the ``stair_tread``/``stair_riser`` boxes of every step,
      the two sloped ``stair_stringer`` boards and the two ``stair_pad``
      markers;
    * ``block`` — the ``stairs[]`` payload entry;
    * ``hole`` — ``{"level", "ring", "center"}``: the rectangle this flight
      opens in the floor of the storey it ARRIVES on.

    ``map3d.stairs`` is a list of ``{"at": [x, z], "from_level": int,
    "dir_deg": 0|90|180|270, "texture_kind"?: str}`` in LOCAL METRES, like
    ``map3d.elevator``. ``at``
    is the FOOT — where the first tread begins — and a flight ALWAYS ends one
    storey up, at ``from_level + 1``; that is what makes a multi-storey climb a
    CHAIN of flights rather than one authored ramp.

    Every number falls out of :func:`storey_floor_y`, so a basement flight
    (``from_level`` −1) is the same formula and not a special case:

    * ``climb`` = the two floor datums apart; ``steps`` = the climb divided by
      the NOMINAL rise and rounded, at least two — the real per-step rise
      (``rise_m / steps``) then divides the climb evenly, so the last tread
      lands EXACTLY on the upper floor instead of a hand's breadth under or
      over it;
    * step *i* is a TREAD (a board ``STAIR_TREAD_THICKNESS`` thick whose top
      is the step height) plus a RISER (a plate ``STAIR_RISER_THICKNESS``
      thick at the step's front, from the tread below up to the underside of
      its own tread), both ``STAIR_WIDTH_M − 2·STAIR_STRINGER_THICKNESS``
      wide — the width between the stringers;
    * two STRINGERS, one per side at ``±(STAIR_WIDTH_M − thickness)/2``
      across: a board ``hypot(run, climb)`` long, ``STAIR_STRINGER_DEPTH_M``
      deep, pitched by ``atan2(climb, run)``, its top edge on the line
      through the treads' rear-bottom corners. The board hangs BELOW that
      line, so its centre is the line's midpoint pushed down along the
      line's normal by half the depth. It is the one extra with a
      ``rotation`` — Euler XYZ in degrees about the box centre: a flight
      along ±x pitches about z (``rz = ±θ``), one along ±z about x
      (``rx = ∓θ``), the sign chosen so the far end is the high end.
      Its foot end sinks ``cosθ·depth`` under the lower floor over the
      first ``sinθ·depth`` metres and its head end reaches
      ``sinθ·depth`` past the run under the upper floor — inside the hole
      the flight cuts there (a box cannot be cut square);
    * ``texture_kind`` — the flight's own (``map3d.stairs[i].texture_kind``)
      on every one of its boxes, pads included; absent when unset, and the
      renderers fall back to ``style.stair_color``;
    * a pad's TOP is its storey's floor plus ``PROP_CLEARANCE``, the same law
      ``elevator_pad`` follows, and it sits one pad-half plus a gap clear of
      the flight.

    The storey census of the layout is deliberately NOT read: a flight is
    anchored by its own ``from_level``, whereas the elevator needs the census
    because it puts a pad on every storey that exists.
    """
    raw = (map3d or {}).get("stairs")
    if not isinstance(raw, (list, tuple)):
        return []
    flights: List[Dict[str, Any]] = []
    for idx, item in enumerate(list(raw)[:STAIR_MAX]):
        if not isinstance(item, dict):
            continue
        at = item.get("at")
        if not isinstance(at, (list, tuple)) or len(at) != 2:
            continue
        # STRICTLY parsed, never repaired: a flight whose direction or foot
        # nobody wrote down is not silently turned north or dropped onto the
        # anchor pin — it does not exist.
        try:
            deg = int(float(item.get("dir_deg"))) % 360
            from_level = int(float(item.get("from_level")))
            ax, az = float(at[0]), float(at[1])
        except (TypeError, ValueError, OverflowError):
            continue
        if not (math.isfinite(ax) and math.isfinite(az)):
            continue
        step_dir = _STAIR_DIRS.get(deg)
        if step_dir is None:
            continue
        dx, dz = step_dir
        # ACROSS the climb = the direction turned by +90°. A flight pointing
        # east is then as wide north–south as one pointing north is east–west,
        # and every rectangle below is written in the same (along, across)
        # frame instead of branching on the axis.
        px, pz = -dz, dx

        def _pt(along: float, across: float,
                _ax: float = ax, _az: float = az,
                _dx: float = dx, _dz: float = dz,
                _px: float = px, _pz: float = pz) -> List[float]:
            """One corner in the flight's own (along, across) frame."""
            return [_r(_ax + _dx * along + _px * across),
                    _r(_az + _dz * along + _pz * across)]

        base = storey_floor_y(from_level, storey)
        target = storey_floor_y(from_level + 1, storey)
        climb = target - base
        if climb <= 0:
            continue
        steps = max(2, int(round(climb / STAIR_RISE_M)))
        rise = climb / steps
        run = steps * STAIR_TREAD_M
        extras: List[Dict[str, Any]] = []
        kind = str(item.get("texture_kind") or "").strip()
        tagged: Dict[str, Any] = {"level": from_level, "stair": idx}
        if kind:
            tagged["texture_kind"] = kind

        def _sz(along: float, across: float,
                _dx: float = dx) -> Tuple[float, float]:
            """Box x/z sizes for an extent ALONG the climb and one ACROSS it —
            which of the two is the x size depends on the direction, and
            nothing else does."""
            return (along, across) if _dx else (across, along)

        thick = STAIR_STRINGER_THICKNESS
        inner = STAIR_WIDTH_M - 2 * thick
        tt = STAIR_TREAD_THICKNESS
        for i in range(steps):
            top = base + (i + 1) * rise
            tx, tz = _sz(STAIR_TREAD_M, inner)
            along = (i + 0.5) * STAIR_TREAD_M
            extras.append(_box("stair_tread", ax + dx * along, top - tt / 2,
                               az + dz * along, tx, tt, tz, **tagged))
            rx_, rz_ = _sz(STAIR_RISER_THICKNESS, inner)
            along = i * STAIR_TREAD_M + STAIR_RISER_THICKNESS / 2
            riser_h = rise - tt
            extras.append(_box("stair_riser", ax + dx * along,
                               top - tt - riser_h / 2, az + dz * along,
                               rx_, riser_h, rz_, **tagged))
        # THE STRINGERS: top edge from (0, base − tt) to (run, target − tt) in
        # the (along, y) plane, the board hanging below it.
        theta = math.atan2(climb, run)
        length = math.hypot(run, climb)
        depth = STAIR_STRINGER_DEPTH_M
        s_along = run / 2 + math.sin(theta) * depth / 2
        s_y = base - tt + climb / 2 - math.cos(theta) * depth / 2
        deg_t = math.degrees(theta)
        rotation = ([0.0, 0.0, _r(dx * deg_t)] if dx
                    else [_r(-dz * deg_t), 0.0, 0.0])
        sx_, sz_ = _sz(length, thick)
        for side in (-1, 1):
            across = side * (STAIR_WIDTH_M - thick) / 2
            extras.append(_box("stair_stringer",
                               ax + dx * s_along + px * across, s_y,
                               az + dz * s_along + pz * across,
                               sx_, depth, sz_, rotation=rotation,
                               side=("left" if side < 0 else "right"),
                               **tagged))
        gap = STAIR_PAD_M / 2 + STAIR_PAD_GAP_M
        # THE LANDINGS. ``foot``/``head`` are these pad centres with the pad's
        # TOP as the y — the height one stands at, so a renderer takes the
        # landing straight from the block and adds nothing of its own.
        foot_top = base + PROP_CLEARANCE
        head_top = target + PROP_CLEARANCE
        foot = [_r(ax - dx * gap), _r(foot_top), _r(az - dz * gap)]
        head = [_r(ax + dx * (run + gap)), _r(head_top),
                _r(az + dz * (run + gap))]
        extras.append(_box("stair_pad", foot[0],
                           foot_top - STAIR_PAD_THICKNESS / 2, foot[2],
                           STAIR_PAD_M, STAIR_PAD_THICKNESS, STAIR_PAD_M,
                           end="foot", **tagged))
        extras.append(_box("stair_pad", head[0],
                           head_top - STAIR_PAD_THICKNESS / 2, head[2],
                           STAIR_PAD_M, STAIR_PAD_THICKNESS, STAIR_PAD_M,
                           end="head", **{**tagged, "level": from_level + 1}))
        # THE FOOTPRINT: the ``STAIR_WIDTH_M × run`` rectangle from ``at``
        # along the climb — the floor the flight really eats, and the ONE
        # outline the plan preview draws (it used to re-derive it).
        half = STAIR_WIDTH_M / 2
        footprint = [_pt(0.0, half), _pt(run, half),
                     _pt(run, -half), _pt(0.0, -half)]
        # THE HOLE: footprint ∪ head pad as ONE rectangle along the climb, so
        # a figure that has walked the last tread still has floor missing over
        # it while it steps onto the landing. Written CANONICALLY — clockwise
        # in map view, the winding every stored outline carries, and from the
        # rectangle's smallest corner. The (along, across) frame turns with
        # ``dir_deg``, so which of the four corners comes first would turn with
        # it too; ``_canonical_ring`` pins it, and only then is clipping a ring
        # that lies fully inside its plate a true no-op for every direction.
        hole_len = run + STAIR_PAD_GAP_M + STAIR_PAD_M
        hole_half = max(STAIR_WIDTH_M, STAIR_PAD_M) / 2
        flights.append({
            "extras": extras,
            "block": {
                "id": idx,
                "from_level": from_level,
                "to_level": from_level + 1,
                "at": [_r(ax), _r(az)],
                "dir_deg": deg,
                "run_m": _r(run),
                # The whole climb of the flight, NOT the per-step rise: the
                # storey gap it bridges. Per step it is ``rise_m / steps``.
                "rise_m": _r(climb),
                "steps": steps,
                "tread_m": STAIR_TREAD_M,
                "width_m": STAIR_WIDTH_M,
                "foot": foot,
                "head": head,
                "footprint": footprint,
            },
            "hole": {
                "level": from_level + 1,
                "ring": _canonical_ring(
                    [_pt(0.0, -hole_half), _pt(hole_len, -hole_half),
                     _pt(hole_len, hole_half), _pt(0.0, hole_half)]),
                "center": _pt(hole_len / 2, 0.0),
            },
        })
    return flights


# ── Placement specs (§ B2) ──────────────────────────────────────────────

def _fix_euler(rotation: Any) -> Dict[str, float]:
    """The orientation fix as a **'YXZ'** Euler in degrees (§ A1).

    Yaw (y) outermost, then tilt (x) and roll (z) in the already-turned frame,
    so "tip forward" means the same whichever way the model faces. The old
    'XYZ' let x act in world axes, which stopped matching the model's own axes
    after any y turn (user finding 2026-07-28). With a single non-zero axis —
    which is what a 90°-step fix normally is — both orders are identical.
    """
    rot = rotation if isinstance(rotation, dict) else {}
    return {axis: _r(_num(rot.get(axis)), 3) for axis in ("x", "y", "z")}


def _variants(base_url: str, tiers: Any, *, version_for_tier=None) -> Dict[str, str]:
    """``models[].variants`` (§ B1): one URL per resolution tier the subject
    HAS. A model that declares no tiers is a ``full`` one — that is what every
    model made before the tiers existed is. Consumers pick the tier they want
    and fall back to the best available one; an empty object means there is no
    mesh at all (then ``placeholder_dims`` carries the placement)."""
    names = [str(t) for t in (tiers or []) if t] or [DEFAULT_TIER]
    return variant_urls(base_url, names, version_for_tier=version_for_tier)


def scene_mesh_placement(location: Dict[str, Any], box_min: Sequence[float],
                         box_max: Sequence[float], *,
                         plan_width_m: float = 0.0) -> Dict[str, float]:
    """Place a scene-frame mesh unchanged as a shell with ``walk_y = 0``.

    Invert the building law: unit scale, AABB centre at its existing XZ
    coordinates, and the lower edge at its existing scene-frame height.
    """
    map3d = location.get("map3d") or {}
    extent, _, _ = derive_scalars(map3d, plan_width_m)
    boundary = _boundary_local(map3d, extent)
    cx = (min(p[0] for p in boundary) + max(p[0] for p in boundary)) / 2.0
    cz = (min(p[1] for p in boundary) + max(p[1] for p in boundary)) / 2.0
    return {
        "width_m": _r(max(box_max[0] - box_min[0], box_max[2] - box_min[2])),
        "offset_x": _r((box_min[0] + box_max[0]) / 2.0 - cx),
        "offset_z": _r((box_min[2] + box_max[2]) / 2.0 - cz),
        "offset_y": _r(box_min[1]),
    }


def _building_model(location: Dict[str, Any], map3d: Dict[str, Any],
                    meta: Dict[str, Any],
                    extent: float) -> Optional[Dict[str, Any]]:
    """The location model as a placement spec (§ A2/B2).

    ONE scale factor on all three axes (user decision 2026-07-28 — nothing is
    squashed in a single dimension any more), and since contract v6 Nr. 3 ONE
    scale LAW for every model in this file: the model's largest YAWED XZ side
    becomes its DECLARED REAL WIDTH in metres (sidecar ``width_m``, the same
    dial the diorama uses, § B2a). The height follows its own proportions. A
    mesh with wrong proportions is not repaired here; that is a modelling
    problem the metre ruler makes visible.

    Undeclared width = the effective boundary's bounding-box width
    (``extent_m``), flagged as ``width_estimated`` so the UI can ask for a
    calibration. That is exactly the number the retired ``map3d.size``
    produced at its default 1 (``extent_m × 1``), so a world that never
    declared a width renders identically to before the law changed.
    ``measure`` stays ``yawed_xz``: a building has to fit its plot AFTER the
    yaw, and the fix goes into that measurement rounded to 90° (v5.1 Nr. 4).

    ONE anchor rule since 2026-08-20 (§ B2 addendum), because both kinds of
    model answer the same question — WHERE IS THE FLOOR:

    - ``display "ground"`` — an area model IS the ground, so its WALKABLE
      SURFACE is not a free parameter: it lands on the LEVEL-0 FLOOR and the
      mesh hangs below it. ``offset_y`` does not apply; the only thing left
      to state is where the ground sits inside the mesh (``walk_y``, metres
      above the mesh's lower edge).
      Otherwise the two can drift apart — Willowbrook carried offset_y −0.75
      from the measurement era, so its village square (a level-0 room) sat
      at −0.75 while level 0 is at 0 and level −1 at −0.8475: the figures
      stood at basement height on a square that has no basement (user
      finding 2026-07-28). With the ground pinned to its level that is not
      expressible any more.
    - ``display "shell"`` — a building is pinned by the SAME law, to the same
      storey-0 floor: its walkable surface lands there, ``offset_y`` trims from
      there, and the mesh hangs below.

      It used to pin the mesh's LOWER EDGE (a fixed 0.06 socle clearance +
      ``offset_y``), which is the model's floor only for a mesh that has no
      ground pad under the house. "Haus von Kai" has one 0.240 m thick:
      pinned by the lower edge its floor came out at 0.000 while the room
      plates lay at 0.100 and the socle grass at 0.045 — the figure walked
      9 cm under the floor its own furniture stood on, and the tile's grass
      covered the model's floor (user finding 2026-08-20, measured). The
      dial that describes exactly this is ``walk_y``, and now it is the dial
      that places the model.

    WHAT E5a MOVES: the storey-0 floor IS the terrain now
    (:func:`storey_floor_y`), so both anchors measure from 0 instead of from the
    0.08 slab a drawn boundary used to produce. A building whose ``walk_y`` is 0
    (undeclared — the mesh's lower edge IS its floor) therefore sits 8 cm lower
    in the scene frame and exactly ON the ground, which under a built location
    is the plateau the bake stamped. No model is measured automatically to fill
    ``walk_y`` in — that law stands (below).

    Where the walkable surface SITS inside the mesh is the admin's ``walk_y``
    dial (metres above the lower edge, 0 = the lower edge itself) and
    nothing else. A measured "dominant horizontal layer" used to fill it in;
    that was an automatic repair of the kind this contract does not do — and
    it was wrong exactly where it mattered (Bernstein Academy: the campus
    roofs carry 0.38 of projected area against the ground's 0.67, so the
    heuristic declared the ROOFS walkable and sank the model 7.7 real metres).
    The user sets the base value, everything else derives from it.
    """
    if not meta:
        return None
    from urllib.parse import quote
    from app.core import location_model3d
    loc_id = str(location.get("id") or "")
    ground = bool((map3d or {}).get("area_model"))
    # Detail scene (plan-area-detail-scenes.md): the area model becomes a
    # FADING shell ("shell_area") — but it keeps the ground ANCHOR law below.
    # Only the display word changes; every number in the spec stays put, so
    # toggling the flag never moves the model.
    detail = ground and bool((map3d or {}).get("area_detail"))
    # The declared real width wins for BOTH kinds — a plot-share fraction
    # (`map3d.size`) is gone with v6 Nr. 3. Undeclared falls back to the
    # boundary's bounding-box width, which is what the old default produced.
    width_m = _num(meta.get("width_m"))
    max_m = width_m if width_m > 0 else extent
    offset_y = _num(meta.get("offset_y"))
    walk = _num(meta.get("walk_y"))
    # Centre of the plot the model fills: the boundary's bbox centre in local
    # metres. For a pin-centred plot this is (0, 0) — the square-era numbers
    # are untouched; only an off-centre boundary moves the default stand.
    _bnd = _boundary_local(map3d or {}, extent)
    _xs = [p[0] for p in _bnd]
    _zs = [p[1] for p in _bnd]
    _bbox_cx = (min(_xs) + max(_xs)) / 2.0 if _bnd else 0.0
    _bbox_cz = (min(_zs) + max(_zs)) / 2.0 if _bnd else 0.0

    # THE STOREY-0 FLOOR, and since E5a there is only one of it: the terrain,
    # i.e. 0 in the scene frame (:func:`storey_floor_y`). Both kinds of model
    # measure from it, and so does everything standing in the yard and in the
    # zones on it (``_plate_top`` answers 0 there too) — which is what makes
    # "one ground" true for a mesh as well as for a figure.
    floor = storey_floor_y(0, 0.0)
    if ground:
        # An area model IS the ground of storey 0, so its walkable surface
        # lands on that floor and ``offset_y`` does not apply.
        walk_world = floor
        bottom = walk_world - walk
    else:
        # The SAME law for a building shell: the declared walkable surface
        # lands on the storey-0 floor, the mesh hangs below it, and
        # ``offset_y`` trims from there.
        walk_world = floor + offset_y
        bottom = walk_world - walk
    spec: Dict[str, Any] = {
        "role": "building",
        "display": "shell_area" if detail else ("ground" if ground else "shell"),
        "id": loc_id,
        "variants": _variants(f"/play/locations/{quote(loc_id)}/model",
                              meta.get("tiers"), version_for_tier=lambda t:
                              location_model3d.model_version(loc_id, t)),
        "level": 0,
        "fix_euler": _fix_euler(meta.get("rotation")),
        # A building has NO yaw dial of its own any more (v6 Nr. 10): the
        # sidecar's orientation fix (``fix_euler`` y) turns the mesh, and the
        # location itself is turned by its anchor pin (§ A1.1). The old
        # ``map3d.rotation`` chain was a second turn on the SAME axis and only
        # ever a source of arithmetic error.
        "yaw_deg": 0.0,
        # The width is met AFTER the yaw — a model turned 325° must still fit
        # its location, so the rotated footprint is what gets measured.
        "max_m": _r(max_m),
        "measure": "yawed_xz",
        # The DEFAULT stand of a building is the centre of the plot it fills —
        # since v6 that is the boundary's bbox CENTRE, not the pin: a boundary
        # enlarged to one side moves the plot while the pin stays, and a model
        # anchored at the pin then overflows the plate on that side (user
        # finding 2026-08-20: the roof view showed only part of the house —
        # snapshot camera and plate sit on the bbox centre, the mesh sat on
        # the pin). Offsets shift from that centre, exactly as they used to
        # shift from the pin when both were the same point (square era).
        "anchor": [_r(_bbox_cx + _num(meta.get("offset_x"))),
                   _r(_bbox_cz + _num(meta.get("offset_z")))],
        "bottom_y": _r(bottom),
        "walk_y_world": _r(walk_world),
    }
    if width_m <= 0:
        # Not calibrated yet: the location's own width stands in, and the spec
        # says so — same signal the diorama gives (§ B2a).
        spec["width_estimated"] = True
    # Paket 3: lit windows at night — only a HULL has window glass to light
    # (window_glow.py); the style's value with the location's laid over it.
    hull = meta.get("hull") if isinstance(meta.get("hull"), dict) else None
    if hull is not None:
        from app.core import hull_styles, window_glow
        style = hull_styles.get_style(hull.get("style")) or {}
        glow = window_glow.resolve(style.get("window_glow"), (map3d or {}).get("window_glow"),
                                   loc_id)
        if glow:
            glow["cells"] = bool(hull.get("window_cells"))
            spec["window_glow"] = glow
    if meta.get("plan_hull"):
        spec["plan_hull"] = True
    if meta.get("roof_only"):
        # A GENERATED ROOF (docs/llm-blender-models.md, § B addendum
        # 2026-08-20): the model is the roof and nothing else, so it does NOT
        # replace the far-view recipe shell — the renderer keeps the walls and
        # puts this on top. Everything else about the spec stays a building's:
        # it fades on zoom-in exactly like a roof should.
        spec["roof_only"] = True
    return spec


def _diorama_model(recipe: Dict[str, Any], room: Dict[str, Any],
                   meta: Dict[str, Any], storey: float, location_id: str,
                   ) -> Optional[Dict[str, Any]]:
    """A room's diorama model as a placement spec (§ B2a).

    It rests on the SAME floor the room's props do (``_plate_top``): the
    terrain on storey 0, the room plate on a declared storey. ``model_offset_y``
    survives unchanged (user decision 4 of the plan) — it now measures from the
    one ground instead of from a slab, so it means the same thing everywhere.

    ONE law of scale, no exception left (2026-07-28): the diorama scales like
    a prop — its declared width over its largest XZ side. The room
    RECTANGLE does not influence its size, it stays floor-plan area for
    plate, shell and walkability. The old rectangle fit (``fit_box``) is
    gone; a model without ``width_m`` falls back to the rectangle's real
    width and says so via ``width_estimated`` so the UI can ask for a
    calibration instead of silently scaling by a different law.

    Coexistence (user decision 2026-07-25): the diorama ALWAYS coexists with
    the recipe scene — it is treated like one more prop (placed via model_at,
    calibrated via width_m/walk_y), whether or not the room carries prop
    placements. A room without a diorama simply has no model.

    ``walk_y_world`` derives from ``bottom_y`` and rides along by itself.
    """
    if not meta:
        return None
    from urllib.parse import quote
    from app.core import location_model3d
    lay = room.get("layout") or {}
    room_id = str(room.get("id") or "")
    level = int(recipe.get("level") or 0)
    x, y, w, d = _room_rect(recipe, room)
    # Anchor + height come from the RECIPE payload, like clip_model: only
    # payload fields move the signature, and the client must re-fetch when
    # the admin drags the ⌂ handle or dials the height (M8-review hole).
    at = recipe.get("model_at")
    if not isinstance(at, (list, tuple)) or len(at) != 2:
        at = [w / 2, d / 2]          # absent = centred, in the room's metres
    # The anchor rides the room's own turn (contract v6 addendum): rotating a
    # rigid body about the rect centre IS "move the anchor + spin the mesh
    # about it by the same angle", and the spin is ``yaw_deg`` below. Without
    # the moved anchor the model spun in place inside a straight shell — the
    # gap the addendum closes.
    place = room_transform(room.get("layout"))
    anchor_u, anchor_v = place(_num(at[0], w / 2), _num(at[1], d / 2))
    spec: Dict[str, Any] = {
        "role": "room",
        "id": room_id,
        "variants": _variants(f"/play/rooms/{quote(room_id)}/model?location_id={quote(location_id)}",
                              meta.get("tiers"), version_for_tier=lambda t:
                              location_model3d.model_version(location_id, t, room_id=room_id)),
        "room_id": room_id,
        "level": level,
        "fix_euler": _fix_euler(meta.get("rotation")),
        "yaw_deg": _r(_num(lay.get("rotation")), 1),
        "anchor": [_r(anchor_u), _r(anchor_v)],
        # Same floor the room's PROPS stand on — ONE source for all of them
        # (`_plate_top`): the terrain on storey 0, the room plate on a
        # declared storey. Plus the diorama clearance and the plan's dial.
        "bottom_y": _r(_room_floor_y(recipe, storey)
                       + _plate_top(recipe)
                       + DIORAMA_CLEARANCE
                       + _num(recipe.get("model_offset_y"))),
        "measure": "xz",
    }
    width_m = _num(meta.get("width_m"))
    # Not calibrated yet: the room rectangle's own world width is the honest
    # stand-in — same number the old rectangle fit produced, but now as a real
    # size the admin can dial at the reference figure. The bake asks
    # :func:`diorama_max_m` for the very same number.
    if width_m <= 0:
        spec["width_estimated"] = True
    spec["max_m"] = _r(diorama_max_m(width_m, w, d))
    # Modelled floors (a podium, a sunken lounge, a hole in the mesh) make the
    # standing height unreadable from outside — so the admin states it, in
    # metres above the model's lower edge, dialled against the
    # calibration figure. No measurement fills this in: guessing where a mesh
    # is walkable is an automatic repair, and the contract does not do those.
    # Absent = the room keeps whatever floor the renderer samples.
    if meta.get("walk_y") is not None:
        spec["walk_y_world"] = _r(spec["bottom_y"] + _num(meta["walk_y"]))
    # The BAKED surface (v6, spec-surface-height): rung 0 of the walking height
    # in both renderers and the server's walk gate. Shipped verbatim from the
    # sidecar file — the recipe states no geometry of its own here.
    if isinstance(meta.get("surface"), dict):
        spec["surface"] = meta["surface"]
    from app.core.model_water import compose_regions
    water = compose_regions(meta.get("water"), spec)
    if water:
        spec["water"] = water
    # Opt-in shell clip (§ B1): a diorama may stick out over its floor plan —
    # with the flag the renderer discards everything outside the room shell.
    # The polygon is the room's floor plate, not a second derivation. An
    # outdoor room has no shell to clip against (§ A5).
    if recipe.get("clip_model") and not recipe.get("always_visible"):
        clip = _room_outline_world(recipe)
        if len(clip) > CLIP_OUTLINE_MAX_POINTS:
            logger.warning(
                "Room %s: clip_model ignored — outline has %d points (max %d)",
                room_id, len(clip), CLIP_OUTLINE_MAX_POINTS)
        elif clip:
            spec["clip_outline"] = clip
    return spec


def _hull_cutouts(map3d: Dict[str, Any],
                  levels: Iterable[int]) -> List[List[List[float]]]:
    """Unique contours from levels 0..max, including facade storeys, capped to shader limits."""
    polys: List[List[List[float]]] = []
    for level in levels:
        if level < 0:
            continue
        outline = _outline_world(map3d, level)
        if not outline or outline in polys:
            continue
        if len(outline) > CUTOUT_MAX_POINTS:
            logger.warning("Plan hull level %s: outline has %d points (max %d) — "
                           "not cut out", level, len(outline), CUTOUT_MAX_POINTS)
            continue
        if len(polys) >= CUTOUT_MAX_POLYS:
            logger.warning("Plan hull: more than %d cutouts — level %s and "
                           "any further ones are not cut out",
                           CUTOUT_MAX_POLYS, level)
            break
        polys.append(outline)
    return polys


def _cutouts(contour: List[List[float]],
             outside_indoor: List[Tuple[str, List[List[float]]]],
             ) -> List[List[List[float]]]:
    """The holes to cut out of an AREA location's model (plan-area-locations).

    Two sources, both already world metres and both the SAME point source the
    plates use — nothing is re-derived here: the building contour as a whole
    (inside it stands the ordinary recipe interior: storey plate, contour
    walls, rooms), plus the outline of every placed INDOOR room that does not
    sit fully inside that contour (the hut off to the side).

    Caps mirror the shader: at most ``CUTOUT_MAX_POINTS`` per polygon and
    ``CUTOUT_MAX_POLYS`` polygons. Anything over is dropped with a warning
    rather than silently truncated — a half-cut hole is worse than none.
    """
    polys: List[List[List[float]]] = []
    if contour:
        if len(contour) > CUTOUT_MAX_POINTS:
            logger.warning("Area location: outline has %d points (max %d) — "
                           "not cut out", len(contour), CUTOUT_MAX_POINTS)
        else:
            polys.append(contour)
    for room_id, outline in outside_indoor:
        if len(polys) >= CUTOUT_MAX_POLYS:
            logger.warning("Area location: more than %d cutouts — room %s and "
                           "any further ones are not cut out",
                           CUTOUT_MAX_POLYS, room_id)
            break
        if len(outline) > CUTOUT_MAX_POINTS:
            logger.warning("Room %s: outline has %d points (max %d) — not cut "
                           "out", room_id, len(outline), CUTOUT_MAX_POINTS)
            continue
        polys.append(outline)
    return polys


def _plate_top(recipe: Dict[str, Any]) -> float:
    """How far a room's floor lifts what stands on it, over its storey datum.

    THE ONE PLACE THIS IS DECIDED — the room's own plate reads it
    (``_plates``), and so does everything that stands on that plate: props,
    markers and the room diorama.

    **ON STOREY 0 THE ANSWER IS ZERO, for every kind of room** (E5a): the
    terrain IS the floor, there is no plate to stand on, and a prop measures
    from the ground under its own anchor. That single line replaces the whole
    ``slab`` apparatus — 0.08 where a location drew a floor, 0.00 where it did
    not, plus a 1 cm anti-z-fight hair on every zone — which existed only to
    keep two grounds apart.

    On a DECLARED storey (an upper floor, a basement) nothing has moved:

    * a BUILT room has a floor plate with a body — its top (0.10);
    * an OUTDOOR room is a pure texture surface (§ A5), laid on the level plate
      plus the hair that keeps the two from z-fighting (0.08 + 0.01);
    * the GROUND (§ A13a) draws no surface of its own — it IS the yard — so its
      placements stand DIRECTLY on the level plate (0.08). It only ever exists
      on storey 0, so in practice it takes the 0 above.
    """
    if int(recipe.get("level") or 0) == 0:
        return 0.0
    if recipe.get("is_ground"):
        return LEVEL_PLATE_TOP
    if recipe.get("always_visible"):
        return LEVEL_PLATE_TOP + OVERLAY_SURFACE_LIFT
    return ROOM_PLATE_TOP


def _prop_record(prop_id: str,
                 cache: Optional[Dict[str, Dict[str, Any]]] = None,
                 *, read_only: bool = False) -> Dict[str, Any]:
    """``props.get_prop`` for ONE compose, asked once per prop id.

    Every PLACEMENT used to ask again, and the answer is a function of the
    prop alone: one sidecar parse, a bbox check, a gallery directory scan per
    active variant and a second JSON parse for its file areas — 200 placements
    of 40 props paid all of that 200 times (review finding IMG-9, measured at
    51 ms per scene request, 10 ms with this memo).

    THE CACHE IS REQUEST-LOCAL, never a module global: props are edited while
    the server runs, and a compose that outlived its own request would serve
    yesterday's sidecar to every client. ``{}`` for an unknown or empty id —
    both callers read the answer as a record either way.
    """
    if not prop_id:
        return {}
    if cache is not None:
        hit = cache.get(prop_id)
        if hit is not None:
            return hit
    from app.core import props as prop_store
    record = (prop_store.get_prop(prop_id, read_only=True) if read_only
              else prop_store.get_prop(prop_id)) or {}
    if cache is not None:
        cache[prop_id] = record
    return record


def _prop_models(recipe: Dict[str, Any], storey: float,
                 prop_cache: Optional[Dict[str, Dict[str, Any]]] = None,
                 *, read_only: bool = False) -> List[Dict[str, Any]]:
    """The room's prop placements as specs (REAL-SIZE rule, § A2).

    A placement never scales its prop: the size comes from the prop's own
    dims. Dangling ids and props without a mesh keep their placement and
    carry ``placeholder_dims`` so the consumer can draw a box.
    Furniture stands ON the room's floor (plate top + clearance). On storey 0
    that floor is the TERRAIN and ``_plate_top`` answers 0, so a prop's base is
    the clearance alone — the client puts it on the ground under its own anchor
    and the height ladder has exactly one rung there (E5a).

    GROUND OFFSET (§ B2 addendum 2026-08-20): the PROP may declare how deep it
    stands in the ground (the VARIANT's ``ground_offset_m``, ± 5 m, carried
    onto the recipe placement by ``room_recipe._carry_ground_offset``). It is added to
    the automatic base HERE and nowhere else on this path, and the placement's
    own ``offset_y`` stays what it always was — the per-instance trim on top.

    MODEL VARIANTS (E2.3, § B2 addendum): a prop may carry several meshes of
    the same object. ``model_variants`` is one tier-map per ACTIVE variant, in
    the prop's own order, and ``variant`` says which of them THIS placement
    shows. ``variants`` stays what it always was — the PRIMARY variant's tier
    map, i.e. ``model_variants[0]`` — so a consumer that never heard of
    variants renders exactly what it rendered before. The index is resolved
    here, not in the renderers: the same copy must show the same mesh in the
    3D client, in the admin preview and in the smoke.

    PICTURE AREAS (spec-picture-props.md § 5, spec-bild-props-v2.md E1):
    ``slots`` says what is IN the prop's fillable surfaces — the RESOLVED
    VARIANT's ``area_defaults`` overlaid with its ``slot_values``
    (:func:`_slot_spec`). Absent when there is nothing to say. The same
    entry gives ``fix_euler`` (the orientation fix of that variant's FILE)
    and, while its mesh has a leaf node, ``leaf_bbox`` — every variant is
    its own generation, so nothing here reads a prop-wide value.
    """
    from app.core import props as prop_store
    level = int(recipe.get("level") or 0)
    room_id = recipe.get("room_id") or ""
    plate_top = _plate_top(recipe)
    floor_y = _room_floor_y(recipe, storey) + plate_top + PROP_CLEARANCE
    out: List[Dict[str, Any]] = []
    for placement in recipe.get("placements") or []:
        pid = str(placement.get("prop_id") or "")
        dims_raw = placement.get("dims") or {}
        dims = [_num(dims_raw.get("width_m"), 1.0), _num(dims_raw.get("depth_m"), 1.0),
                _num(dims_raw.get("height_m"), 1.0)]
        at = placement.get("at") or [0.0, 0.0]
        anchor_u = _num(at[0])
        anchor_v = _num(at[1])
        has_model = bool(placement.get("has_model"))
        prop = _prop_record(pid, prop_cache, read_only=read_only)
        model_variants = (_prop_variant_urls(pid, placement)
                          if has_model else [])
        # The published entry THIS placement resolves to — its file's
        # orientation fix, areas and leaf box (v2 E1).
        entry = _placement_entry(placement, len(model_variants))
        spec: Dict[str, Any] = {
            "role": "prop",
            "id": pid,
            # The PRIMARY variant's tier map — unchanged for every prop that
            # has one variant, which is every prop until an admin adds a
            # second one.
            "variants": model_variants[0] if model_variants else {},
            "room_id": room_id,
            "level": level,
            "fix_euler": _fix_euler(entry.get("rotation")),
            "yaw_deg": _r(_num(placement.get("yaw")), 1),
            "max_m": _r(max(dims)),
            "measure": "xyz",
            "anchor": [_r(anchor_u), _r(anchor_v)],
            # THE EFFECTIVE BASE (§ B2 addendum 2026-08-20): the automatic
            # floor, the PROP's own ground offset (a sunk trunk sinks in every
            # room alike) and the PLACEMENT's trim, in that order. Both are
            # added in exactly one place per path — the offset never rides on
            # `floor_y`, which is shared by every placement of the room.
            "bottom_y": _r(floor_y + _num(placement.get("ground_offset_m"))
                           + _num(placement.get("offset_y"))),
        }
        spec["placement_id"] = placement.get("id", "")
        spec["variant_uid"] = placement.get("variant_uid", "")
        spec["definition_revision"] = placement.get("definition_revision", "")
        from app.core.room_recipe import compose_prop_light
        light = compose_prop_light(
            entry.get("light"), bbox=prop.get("bbox"),
            rotation=entry.get("rotation"), dims=dims,
            placement_yaw=_num(placement.get("yaw")))
        if light:
            spec["light"] = light
        # Paket 6: a screen, hologram or effect, else the placement's or the prop's motion.
        from app.core import small_motion
        motion = small_motion.payload(entry.get("motion"), (prop or {}).get(small_motion.KEY), placement.get("motion"),
                                      str(placement.get("id") or pid), dims[2])
        if motion:
            spec["motion"] = motion
        # A rain shelter (Paket 4, v25): only the prop that IS one says so.
        if prop and prop.get(prop_store.SHELTER_KEY):
            spec["shelter"] = True
        # Only a prop that really HAS more than one variant says so: a
        # one-element list beside an identical `variants` map would be the
        # same fact twice in every payload of every world.
        if len(model_variants) > 1:
            spec["model_variants"] = model_variants
            spec["variant"] = _variant_index(placement, len(model_variants))
        # WHAT IS IN THE PICTURE AREAS (spec-picture-props.md § 5).
        slots = _slot_spec(entry)
        if slots:
            spec["slots"] = slots
        # The door-leaf box of THAT variant's mesh (spec § 6), raw y-up model
        # metres — absent while the mesh has no leaf node.
        if isinstance(entry.get("leaf_bbox"), dict):
            spec["leaf_bbox"] = entry["leaf_bbox"]
        from app.core.model_water import compose_regions, read_water
        if has_model:
            mp = prop_store.model_path(pid, variant=_store_variant_index(placement, model_variants))
            water = compose_regions(read_water(mp, prop_store.file_areas(mp)["rotation"]), spec)
            if water:
                spec["water"] = water
        # WALKABLE (v6): only a prop that carries the tag ships its surface —
        # a table's lattice would be dead weight in every payload.
        tags = [str(t).lower() for t in (prop.get("tags") or [])]
        if "walkable" in tags:
            spec["walkable"] = True
            store_variant = _store_variant_index(placement, model_variants)
            surface = prop_store.surface_for(pid, store_variant) if has_model else None
            if surface:
                spec["surface"] = surface
        # The DEPTH CUT, already turned into a plane in world metres — the
        # renderers only hand it to a material (§ B2 addendum 2026-08-23).
        cut = depth_cut_plane(anchor_u, anchor_v, _num(placement.get("yaw")),
                              dims[1], _num(placement.get("cut_keep"), 1.0),
                              str(placement.get("cut_side") or "back"))
        if cut:
            spec["cut_plane"] = cut
        if not has_model:
            spec["placeholder_dims"] = {"w": _r(dims[0]), "d": _r(dims[1]),
                                        "h": _r(dims[2])}
        out.append(spec)
    return out


def _light_specs(recipe: Dict[str, Any], storey: float) -> List[Dict[str, Any]]:
    """The model-less lights of one room recipe (Paket 3, contract § C3 v24
    ``lights[]``) in the frame of a prop spec: ``anchor`` = the light's
    ``at``, ``bottom_y`` = the room's floor (plate top, no prop clearance),
    ``light`` with ``offset_m`` [0, 0] and its own ``height_m`` above that
    floor — so a renderer places it exactly like a prop light."""
    out: List[Dict[str, Any]] = []
    floor_y = _room_floor_y(recipe, storey) + _plate_top(recipe)
    for raw in recipe.get("lights") or []:
        light = {k: v for k, v in raw.items() if k not in ("id", "at", "height_m", "label")}
        light["offset_m"] = [0.0, 0.0]
        light["height_m"] = _r(_num(raw.get("height_m")), 3)
        at = raw.get("at") or [0.0, 0.0]
        out.append({"role": "light", "id": str(raw.get("id") or ""),
                    "room_id": recipe.get("room_id") or "",
                    "level": int(recipe.get("level") or 0),
                    "anchor": [_r(_num(at[0])), _r(_num(at[1]))],
                    "bottom_y": _r(floor_y),
                    "light": light})
    return out


def _placement_entry(placement: Dict[str, Any], count: int) -> Dict[str, Any]:
    """The published variant entry (``variant_tiers[pos]``) a placement
    resolves to with the ONE rule (:func:`_variant_index` → position in the
    published list → that entry) — ``{}`` when the prop publishes none (no
    mesh anywhere). The mesh a copy shows, the picture on it, its
    orientation fix and its leaf box all come from this one entry."""
    entries = placement.get("variant_tiers")
    if not isinstance(entries, list) or not entries:
        return {}
    pos = _variant_index(placement, count or len(entries))
    if 0 <= pos < len(entries) and isinstance(entries[pos], dict):
        return entries[pos]
    return {}


def _slot_spec(entry: Dict[str, Any]) -> Dict[str, Any]:
    """WHAT one placement shows in its prop's picture areas: the resolved
    VARIANT's ``area_defaults``, overlaid with its ``slot_values``
    (spec-picture-props.md § 5, spec-bild-props-v2.md E1).

    Two sources, one merge, in that order: the defaults are what this
    version's panes show when nobody hung anything (a door's glass), the
    values are the picture somebody hung on THIS version of the frame. A
    variant with neither gets nothing at all: an EMPTY result is an ABSENT
    key, because a renderer reads "no slots" as "render the mesh as it was
    modelled" and an empty object would say the same thing in every payload
    of every world.

    NO SECOND GATE: both were checked against that variant's real file areas
    when they were saved (``props.set_variant_slot_values`` /
    ``props.set_variant_area_defaults``), so the recipe copies them verbatim.
    """
    return {**(entry.get("area_defaults") or {}),
            **(entry.get("slot_values") or {})}


def _door_prop_models(doorways: List[Dict[str, Any]],
                      prop_cache: Optional[Dict[str, Dict[str, Any]]] = None,
                      *, door_styles=None, door_color=None,
                      ) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """The door props of a location as ``models[]`` specs (§ B2 v5), plus the
    ``{prop_id: model_signature}`` of the props they name.

    The second half is for the scene signature and nothing else: a door prop's
    URL never changes when its mesh is regenerated, so without the signature a
    running client would keep the old leaf forever — the same reason a room
    placement carries ``model_sig`` (``room_recipe._join_placements``).

    For image props, ONE spec per threshold that :func:`door_choice` gave a prop — a door two
    rooms share is one hole, so it is one door, and the dedup in
    :func:`_doorways` has already made it one entry. Call this AFTER
    :func:`threshold_base_y` has settled ``base_y``: a door prop stands on the
    threshold, not in it.

    Style doors use their cached model's own casing-inclusive size and
    outer casing hinge anchor, so fit scaling is unity. A double emits
    frame/leaf A and the opposite leaf B, only once both are ready. B is
    anchored .005 inside its jamb and .025 above the threshold. Local +z
    after yaw opposes the positive-swing direction, hence outside=-swing.

    For image props: NOT REAL-SIZE — a door prop is FITTED
    to the hole it fills (``measure "fit"``, ``size_m`` = the clear width and
    height of the doorway). A frame that is 5 cm too narrow is a lit gap in a
    wall, so the opening wins over the mesh's own metres — the renderer scales
    x to the width, y to the height and z with the width factor, keeping the
    leaf's depth in proportion.

    THE ANCHOR IS THE HINGE EDGE, not the middle, because that is the point a
    renderer swings the leaf about (the client's own view state, never the
    server's). Looking ALONG ``along``, hinge ``left`` is the end the
    direction comes from::

        left :  at_world − along · width/2
        right:  at_world + along · width/2

    and ``yaw_deg`` turns the model's local +x onto the direction the leaf
    RUNS, away from its hinge: three's ``Ry(+θ)`` (= the server's
    ``local_to_world``, § A1.1) puts local +x on ``(cos θ, −sin θ)``, so
    ``θ = atan2(−uz, ux)`` for a left hinge and 180° more for a right one.
    The shared ``place()`` hangs a ``fit`` model on its own local −x edge, so
    those two numbers together put the mesh exactly in the hole.

    ``door.swing`` is the sign of "a POSITIVE rotation about y opens the leaf
    outward". Turning the placed group by φ moves a world offset (vx, vz) with
    ``d/dφ|₀ = (vz, −vx)``, and the free end of the leaf sits at ``v = +along``
    (left hinge) or ``v = −along`` (right hinge). So the free end travels along
    ``(uz, −ux)``, and the sign is whether THAT points out: +1 where it agrees
    with the doorway's outward direction, −1 where it opposes it, and the
    right hinge turns both around.

    WHICH WAY IS OUT IS THE DOORWAY'S OWN ANSWER where it carries one. For a
    room door it is ``(uz, −ux)`` itself (:func:`_door_outward`: a room hull is
    wound clockwise by contract), so the sign stays +1 for a left hinge and −1
    for a right one, exactly as before. A door on the BUILDING OUTLINE (§ 6)
    ships its ``outward_normal``, and on a contour wound the other way that is
    the OPPOSITE perpendicular — reading the side off ``along`` alone would
    swing such a leaf into the house. The hole is the same hole either way;
    the leaf simply hangs on the other jamb and turns the other way to open
    outward, which is what the sign says.

    ``door.leaf_bbox`` (spec-picture-props.md § 6) rides along when the
    PRIMARY variant's file carries one — the ``leaf`` node's box in raw model
    metres — and is absent otherwise; nothing here measures a mesh. An
    opening names no variant (spec-bild-props-v2.md, ruling V1), so the
    orientation fix, the leaf box and the pane defaults are the primary
    variant's — ``variant_tiers[0]`` of the record, the same file the bare
    URL serves.

    A prop id that names nothing (or a prop without a mesh) keeps its spec
    with an EMPTY ``variants`` map — the same rule dangling room-prop
    placements follow. It carries no ``placeholder_dims``: a stand-in box is
    drawn centred on its anchor, and this anchor is an edge, so the box would
    stand half a door beside the hole.
    """
    from urllib.parse import quote

    from app.core import door_models, props as prop_store
    from app.core.door_styles import load_door_styles
    from app.core.door_geometry import leaves_for
    door_styles = load_door_styles() if door_styles is None else door_styles
    out: List[Dict[str, Any]] = []
    sigs: Dict[str, str] = {}
    for index, door in enumerate(doorways):
        info = door.get("_door_prop") or {}
        pid = str(info.get("id") or "")
        style = door_styles.get(info.get("style"))
        if style:
            # Publish a pair atomically; an unfinished half keeps the flat
            # leaf over the whole opening until both meshes exist.
            width, height = _num(door.get("width_m")), _num(door.get("height_m"))
            pieces = ["double_a", "double_b"] if leaves_for(style, width) == 2 else ["single"]
            pair = []
            for piece in pieces:
                hinge = "right" if info.get("hinge") == "right" else "left"
                if piece == "double_b":
                    hinge = "left" if hinge == "right" else "right"
                ux, uz = door["along"]
                nx, nz = door.get("outward_normal") or _door_outward(door)
                swing = 1 if uz * nx - ux * nz > 0 else -1
                if hinge == "right":
                    swing = -swing
                # Ry(theta) maps +z to (-uz,ux) for a left hinge,
                # opposite its positive-swing direction; right flips both.
                meta = door_models.ensure_door_model(
                    style, width, height,
                    WALL_THICKNESS,
                    piece=piece, outside=-swing, color=door_color)
                if meta is None:
                    continue
                sign = 1 if hinge == "right" else -1
                edge = sign * (width / 2 + .07)
                if piece == "double_b":
                    edge = sign * (width / 2 - .005)
                sig = meta["sig"]
                pair.append({
                    "role": "prop", "id": "door:" + sig,
                    "variants": _variants(f"/assets/doors/{sig}/model", ["full"],
                                          version_for_tier=lambda t: door_models.model_version(sig, t)),
                    "room_id": (door.get("rooms") or [""])[0],
                    "level": int(door.get("level") or 0), "fix_euler": None,
                    "yaw_deg": _r((math.degrees(math.atan2(-uz, ux)) +
                                   (180 if hinge == "right" else 0)) % 360, 1),
                    "measure": "fit", "size_m": meta["size_m"],
                    "anchor": [_r(door["at_world"][0] + ux * edge),
                               _r(door["at_world"][1] + uz * edge)],
                    "bottom_y": _r(_num(door.get("base_y")) +
                                   (.025 if piece == "double_b" else 0)),
                    "door": {"opening": index, "hinge": hinge,
                             "swing": swing, "leaf_bbox": meta["leaf_bbox"]},
                    **({"slots": {"glass": {"preset": "glass"}}}
                       if style["leaf"] in ("glass", "glazed") else {}),
                })
            info["ready"] = len(pair) == len(pieces)
            if info["ready"]:
                out.extend(pair)
                sigs.update({spec["id"]: spec["id"][5:] for spec in pair})
            continue
        if not pid:
            continue
        hinge = "right" if info.get("hinge") == "right" else "left"
        along = door.get("along") or [1.0, 0.0]
        ux, uz = _num(along[0]), _num(along[1])
        # Outward is what the ENTRY says where it says it (a hull door brings
        # its contour edge's normal); otherwise it is the room's own side.
        nx, nz = door.get("outward_normal") or _door_outward(door)
        swing = 1 if (uz * _num(nx) - ux * _num(nz)) > 0 else -1
        if hinge == "right":
            swing = -swing
        width = _num(door.get("width_m"))
        edge = (width / 2) * (1.0 if hinge == "right" else -1.0)
        yaw = math.degrees(math.atan2(-uz, ux)) + (180.0 if hinge == "right"
                                                   else 0.0)
        prop = _prop_record(pid, prop_cache)
        has_model = bool(prop.get("has_model"))
        sigs[pid] = str(prop.get("model_signature") or "")
        # The PRIMARY variant's published entry (ruling V1).
        tiers = prop.get("variant_tiers") or []
        primary = tiers[0] if tiers and isinstance(tiers[0], dict) else {}
        out.append({
            "role": "prop",
            "id": pid,
            "variants": (_variants(f"/assets/props/{quote(pid)}/model",
                                   prop.get("model_tiers"), version_for_tier=lambda t:
                                   prop_store.model_version(pid, t))
                         if has_model else {}),
            # The room the hole was cut out of — a threshold names it first,
            # and that is the parent a renderer hangs the leaf in.
            "room_id": (door.get("rooms") or [""])[0],
            "level": int(door.get("level") or 0),
            "fix_euler": _fix_euler(primary.get("rotation")),
            "yaw_deg": _r(yaw % 360, 1),
            "measure": "fit",
            "size_m": [_r(width), _r(_num(door.get("height_m")))],
            "anchor": [_r(_num(door["at_world"][0]) + ux * edge),
                       _r(_num(door["at_world"][1]) + uz * edge)],
            "bottom_y": _r(_num(door.get("base_y"))),
            # `leaf_bbox` (spec-picture-props.md § 6): the box of the prop's
            # `leaf` NODE in raw y-up model metres, copied off the primary
            # variant's FILE so a renderer hangs the leaf's pivot without
            # measuring (§ B5a). Absent when the mesh has no leaf node — then the
            # whole group swings, as before. Ruling R13: WHERE the pivot goes
            # is the shared package's `leafPivot`, which states the rule in
            # the FIXED frame (x = min, y = min, z = centre of the box turned
            # by `fix_euler` above) and maps it back — the yaw already turns a
            # right-hinged door 180° onto the same jamb, so `hinge` only feeds
            # the swing sign. With `fix_euler` 0 that is (min.x, min.y,
            # centre z), the earlier R12 wording.
            "door": {"opening": index, "hinge": hinge, "swing": swing,
                     **({"leaf_bbox": primary["leaf_bbox"]}
                        if isinstance(primary.get("leaf_bbox"), dict) else {})},
            # An opening names no variant (V1), so its panes come from the
            # PRIMARY variant's own defaults and from nothing else
            # (spec-picture-props.md § 5) — absent when it declares none.
            **({"slots": dict(primary.get("area_defaults") or {})}
               if primary.get("area_defaults") else {}),
        })
    return out, sigs


def depth_cut_plane(anchor_u: float, anchor_v: float, yaw_deg: float,
                    depth_m: float, keep: float, side: str,
                    ) -> Optional[Dict[str, Any]]:
    """THE DEPTH CUT as a FINISHED PLANE (§ B2 addendum 2026-08-23) — half a
    table against a wall, without a second prop in the library.

    Returns ``{"normal": [nx, 0, nz], "constant": c}`` in the payload's own
    world metres, with the renderer's rule: a fragment is KEPT where
    ``n·p + c >= 0``. That is exactly ``THREE.Plane``'s convention, so the
    consumer builds one object and hands it to the material — no renderer
    decides where the cut runs (the finding of § B5: geometry exists once).
    ``None`` for a prop that is not cut at all.

    The cut always runs across the prop's DEPTH, i.e. its LOCAL z axis, and it
    turns with the placement yaw. ``side`` names the half that REMAINS:
    ``"front"`` is the side the floor plan draws at the TOP of an unturned
    footprint (local −z), ``"back"`` the bottom (local +z). The prop hangs on
    its own centre (§ B2 step 3), so local z runs −d/2 … +d/2 and the plane
    sits at

        back:   z_cut = +d/2 − keep·d,  n_local = (0, 0, +1)
        front:  z_cut = −d/2 + keep·d,  n_local = (0, 0, −1)

    turned into the world by the SAME rotation the mesh gets
    (``R_y(+yaw)``, § A1.1): ``n = σ·(sin θ, 0, cos θ)`` and, with the plane
    point ``P = anchor + z_cut·(sin θ, 0, cos θ)``, ``c = −n·P``.

    The cut face stays OPEN — this is a clipping plane, not CSG. Consumers draw
    the cut mesh double-sided so the hollow does not show through.
    """
    if not (0 < keep < 1) or depth_m <= 0:
        return None
    sigma = -1.0 if side == "front" else 1.0
    z_cut = sigma * (depth_m / 2.0) - sigma * keep * depth_m
    th = math.radians(yaw_deg)
    dir_x, dir_z = math.sin(th), math.cos(th)
    nx, nz = sigma * dir_x, sigma * dir_z
    px = anchor_u + z_cut * dir_x
    pz = anchor_v + z_cut * dir_z
    return {"normal": [_r(nx, 4), 0.0, _r(nz, 4)],
            "constant": _r(-(nx * px + nz * pz), 4)}


def _prop_variant_urls(prop_id: str,
                       placement: Dict[str, Any]) -> List[Dict[str, str]]:
    """One tier-map per ACTIVE model variant of a prop, in the prop's own
    order (§ B2 addendum) — element 0 is the PRIMARY variant.

    Each map is built exactly like the single ``variants`` map has always
    been (:func:`_variants`), plus the ``variant`` query the serving route
    reads (``…/model?variant=2&tier=low&v=<source-sha16>``). The primary
    omits ``variant`` so the serving route selects the effective primary;
    each tier's source version is appended last.

    A recipe that carries no ``variant_tiers`` (a prop with one variant)
    yields the single primary map — the same list ``[variants]``, so the
    caller has one shape to reason about.

    The URL index is the entry's OWN ``variant`` number, never its position in
    the list: switching variant 1 off leaves the payload with 0 and 2, and a
    position would serve the very mesh the admin just switched off.
    """
    from urllib.parse import quote
    from app.core import props as prop_store
    base = f"/assets/props/{quote(prop_id)}/model"
    entries = placement.get("variant_tiers")
    if not isinstance(entries, list) or not entries:
        return [_variants(base, placement.get("model_tiers"),
                          version_for_tier=lambda t: prop_store.model_version(prop_id, t))]
    out: List[Dict[str, str]] = []
    for pos, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        idx = int(entry.get("variant") or 0)
        # The PRIMARY variant omits the store index: the route selects the
        # effective primary, whatever its current index in the library.
        out.append(_variants(base if pos == 0 else f"{base}?variant={idx}",
                             entry.get("tiers"), version_for_tier=lambda t:
                             prop_store.model_version(prop_id, t, variant=None if pos == 0 else idx)))
    return out


def _variant_index(placement: Dict[str, Any], count: int) -> int:
    """WHICH variant this placement shows — the resolved index into
    ``model_variants``.

    Scattered copies carry the number the recipe already computed with the
    one formula ``(scatter_seed + instance) mod count``
    (``props.scatter_variant_index``); a manually placed prop carries whatever
    the editor set, and 0 — the primary variant — until it sets anything. Out
    of range wraps rather than 404s: the variant count moves when an admin
    adds or deletes a mesh, and a stored index must not make a placement
    disappear."""
    try:
        i = int(placement.get("variant") or 0)
    except (TypeError, ValueError):
        return 0
    return i % count if count > 0 else 0


def _store_variant_index(placement: Dict[str, Any],
                         model_variants: List[Dict[str, str]]) -> Optional[int]:
    """The STORE index of the variant this placement shows (None = primary).

    Two numbers meet here and they are not the same one:
    :func:`_variant_index` answers with a POSITION in ``model_variants`` (the
    list of variants that are effectively active AND have a mesh), while the
    prop library addresses a variant by its position in the FULL variant list
    — the number ``props._published_entry`` writes into each entry as
    ``variant``, and the very number the serving URL names. Switching variant
    1 off leaves positions 0, 1 over store indices 0, 2. So the position is
    resolved through the entry's own number, exactly as
    :func:`_prop_variant_urls` builds its URLs."""
    entries = placement.get("variant_tiers")
    if not isinstance(entries, list) or len(model_variants) <= 1:
        return None
    pos = _variant_index(placement, len(model_variants))
    try:
        return int(entries[pos].get("variant") or 0)
    except (IndexError, AttributeError, TypeError, ValueError):
        return None


# ── Markers, figures ────────────────────────────────────────────────────

def marker_slots(at: Tuple[float, float], facing_deg: Optional[float],
                 capacity: int, spacing_m: float,
                 slot_axis: Optional[float] = None) -> List[List[float]]:
    """The seats of one marker, world metres, centred on the marker along the
    row the place seats its figures in. Facing 0 = south (+z), 90 = east (+x),
    and the row is the compass direction ``facing + slot_axis`` — unit vector
    (sin, cos). Capacity 1 is the marker itself.

    ``slot_axis`` is the angle of the ROW against the facing, 90° (across it)
    by default: a bench runs sideways, and so does a bed with two sleepers.
    It exists because the row is only "across the facing" for a pose that
    stands or sits UPRIGHT. A lying pose puts the body itself across the
    facing (measured on the library's laying clip), and then a 90° row runs
    down the body — two sleepers end up head-to-foot instead of side by side.
    0° lays the row along the facing for exactly that case; anything between
    is available for a place no rule anticipated (user decision 2026-08-29).
    """
    n = max(1, int(capacity))
    if n == 1:
        return [[_r(at[0]), _r(at[1])]]
    d = math.radians(float(facing_deg or 0.0)
                     + (90.0 if slot_axis is None else float(slot_axis)))
    lx, lz = math.sin(d), math.cos(d)
    return [[_r(at[0] + (i - (n - 1) / 2.0) * spacing_m * lx),
             _r(at[1] + (i - (n - 1) / 2.0) * spacing_m * lz)] for i in range(n)]


def _markers(recipe: Dict[str, Any], room: Dict[str, Any], storey: float,
             has_diorama: bool,
             unknown: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Every marker of one room, finished in world coordinates — as PLACES
    (plan-posen-plaetze.md § 3.3/3.4): a stable ``id``, the place type
    ``group``, a ``label`` for the chip, and the finished ``slots`` a figure
    can take (``capacity`` of them, ``spacing_m`` apart across the facing;
    capacity 1 ⇒ ``slots == [at_world]``). Nothing downstream computes a slot.

    Room markers are METRES from the room's min corner (v6 Nr. 2) with an
    offset additive to the sampled floor. On the GROUND that corner is the
    location's own origin (§ A13a) — the layout's absent ``x``/``y`` already
    read as 0/0, so the anchor is the stored metre verbatim. Their id is the
    marker's own; a prop marker is ``"<placement.id>/<marker.id>"`` and its
    label the placement's, else the prop's name, else the group label.

    Prop markers arrive from the recipe as placement-relative transforms
    (fix → real size → yaw already applied) and only need ``placement point +
    [dx, dz]`` — resolved here, so the consumer adds nothing.

    ``y_world`` is the SURFACE the marker names. How far below it a figure's
    root belongs travels with the marker as ``root_offset`` (world metres:
    the group's ``root_drop`` × figure height, read from the pose catalog) —
    a seated body touches at the buttocks, not at the feet. That number used
    to live in the 3D client alone and only for ROOM markers, so prop markers
    had no drop at all and every author baked one into the marker by hand.
    One source, both renderers, both marker sources.

    A marker whose group the catalog does not know is no place and is skipped
    — but not silently: its group and one of its marker ids land in
    ``unknown``, which the caller reports ONCE for the whole scene
    (plan-platztypen.md E2). Collecting beats logging on the spot because this
    is the hot path: a composition walks every room and every prop marker of a
    location on every scene request, and a single mistyped group in a
    twenty-seat tavern would otherwise write twenty identical lines per poll.
    Per composition rather than per process, because the catalog and the
    layouts are editable at runtime — a warning that fires once and never
    again would go quiet the moment someone fixes or re-breaks a marker.

    ``has_diorama`` is the caller's answer to "did :func:`_diorama_model`
    produce a spec for THIS room" — the one determination, handed down rather
    than asked a second time, because a second condition here would drift from
    the one that puts the mesh in the payload. When it is true every room
    marker carries ``diorama: True``: the furniture it sits on is part of the
    room mesh, so that mesh (``role: "room"``, same ``room_id``) is the click
    target of the place, the way a prop marker's ``anchor`` names its own. No
    diorama, no key — never a ``False``.

    ``y_world`` measures from the room's STOREY DATUM, which on storey 0 is the
    terrain itself (E5a) — so a marker on the ground says "this far over the
    ground under it" and the consumer samples ``h_final`` there.
    """
    from app.core.pose_catalog import get_groups
    room_id = recipe.get("room_id") or ""
    floor_y = _room_floor_y(recipe, storey)
    x, y, w, d = _room_rect(recipe, room)
    # A room marker is a spot IN the room, so it rides the room's own turn —
    # position through the room transform, facing by the same angle (compass
    # facing grows in the same sense as a placement yaw, § A1.8).
    place = room_transform(room.get("layout"))
    room_yaw = layout_rotation(room.get("layout"))
    figure_h = FIGURE_HEIGHT_M
    groups = get_groups()

    def _root_drop(group: str) -> float:
        """World metres a figure's root sinks below the marked surface
        (millimetres — a drop is a body measure, not a survey point)."""
        return _r(float(groups[group].get("root_drop") or 0.0) * figure_h, 3)

    out: List[Dict[str, Any]] = []
    for marker in recipe.get("markers") or []:
        group = str(marker.get("group") or "").strip().lower()
        if group not in groups:
            if unknown is not None:
                unknown.setdefault(group, f"{room_id}/{marker.get('id') or ''}")
            continue
        at = marker.get("at") or [w / 2, d / 2]
        anchor_u, anchor_v = place(_num(at[0], w / 2), _num(at[1], d / 2))
        facing: Optional[float] = None
        if marker.get("rotation") is not None:
            facing = _r((_num(marker.get("rotation")) + room_yaw) % 360, 1)
        cap = max(1, int(_num(marker.get("capacity"), 1)))
        entry: Dict[str, Any] = {
            "room_id": room_id,
            "id": str(marker.get("id") or ""),
            "group": group,
            "label": str(groups[group].get("label") or group),
            "capacity": cap,
            "at_world": [_r(anchor_u), _r(anchor_v)],
            "slots": marker_slots((anchor_u, anchor_v), facing, cap,
                                  _num(marker.get("spacing_m"), 0.6),
                                  marker.get("slot_axis")),
            "y_world": _r(floor_y + _num(marker.get("offset_y"))),
            "root_offset": _root_drop(group),
            "source": "room",
        }
        if has_diorama:
            # The room's diorama mesh is this place's click target (§ B,
            # Nachtrag "Plätze auf Dioramen"). Absent = there is no such mesh.
            entry["diorama"] = True
        if facing is not None:
            entry["facing"] = facing
        # Tilt axes (2026-07-28): a figure on a slope is not upright, and
        # facing is only the compass. Applied AFTER the facing, in the
        # figure's own frame — tilt = head up/down, roll = leaning sideways.
        for axis in ("tilt", "roll"):
            if marker.get(axis) is not None:
                entry[axis] = _r(_num(marker.get(axis)), 1)
        out.append(entry)
    placements = recipe.get("placements") or []
    # Prop markers are composed relative to the placement point on the floor;
    # the mesh itself stands plate top + clearance higher (§ A4) — the seat
    # heights ride along.
    prop_lift = _plate_top(recipe) + PROP_CLEARANCE
    for marker in recipe.get("prop_markers") or []:
        group = str(marker.get("group") or "").strip().lower()
        if group not in groups:
            if unknown is not None:
                unknown.setdefault(group, f"{room_id}/{marker.get('id') or ''}")
            continue
        try:
            placement = placements[int(marker.get("placement"))]
        except (TypeError, ValueError, IndexError):
            continue
        at = placement.get("at") or [0.0, 0.0]
        offset = marker.get("offset_m") or [0.0, 0.0]
        au = _num(at[0]) + _num(offset[0])
        av = _num(at[1]) + _num(offset[1])
        # A prop marker ALWAYS carries a composed facing (§ B, facing default).
        facing = (_r(_num(marker.get("facing")), 1)
                  if marker.get("facing") is not None else None)
        cap = max(1, int(_num(marker.get("capacity"), 1)))
        # The marker belongs to its PLACEMENT: it is sampled at the prop's
        # anchor, not at its own offset point, so a bench and every seat on
        # it rise by exactly the same amount and the mesh stays level.
        entry = {
            "room_id": room_id,
            "id": f"{placement.get('id') or ''}/{marker.get('id') or ''}",
            "group": group,
            "label": str(placement.get("label") or placement.get("prop_name")
                         or groups[group].get("label") or group),
            "capacity": cap,
            "at_world": [_r(au), _r(av)],
            "slots": marker_slots((au, av), facing, cap,
                                  _num(marker.get("spacing_m"), 0.6),
                                  marker.get("slot_axis")),
            # THE MARKER RIDES THE MESH (§ B2 addendum 2026-08-20): a sunk
            # trunk sinks its seat with it, so the placement's ground offset is
            # added here as well — the same term the prop spec adds to its
            # `bottom_y`, which keeps `y_world - bottom_y` the marker's own
            # composed height. (The placement's `offset_y` is already inside
            # `height_m`, composed by `room_recipe.compose_prop_marker`.)
            "y_world": _r(floor_y + prop_lift + _num(marker.get("height_m"))
                          + _num(placement.get("ground_offset_m"))),
            "root_offset": _root_drop(group),
            # THE PLACEMENT THIS MARKER BELONGS TO (2026-08-28): its ANCHOR,
            # the very ``[u, v]`` the prop's own spec carries. Two jobs, one
            # number, and both need it to be the placement's point rather
            # than the marker's:
            #   - the storey-0 terrain lift (§ A16.9). A placement is put on
            #     the ground under its own anchor; a seat on it was lifted at
            #     its OWN point, decimetres away, and on a slope that is a
            #     different height — the sitter floated over or sank into the
            #     bench by the relief between the two. One prop, one ground.
            #   - the LINK marker → mesh. Nothing else in the payload names
            #     it (``models[].id`` is the PROP id, shared by every copy),
            #     and a renderer that lets the prop take the seat's click has
            #     to know which mesh belongs to which place.
            "anchor": [_r(_num(at[0])), _r(_num(at[1]))],
            "source": "prop",
        }
        # Access is on the room floor, never the supporting prop's top. The
        # body anchor above intentionally includes the complete support chain.
        for key in ("placement_id", "prop_id", "variant_uid", "marker_id"):
            entry[key] = marker.get(key, "")
        entry["floor_y"] = _r(floor_y + _plate_top(recipe))
        if marker.get("access"):
            entry["access"] = {role: {**point, "y": entry["floor_y"]}
                               for role, point in marker["access"].items()}
        entry["action_bindings"] = [{**binding, "room_id": room_id}
                                    for binding in marker.get("action_bindings", [])]
        if facing is not None:
            entry["facing"] = facing
        out.append(entry)
    return out


def _figures() -> Dict[str, Any]:
    """Figure scale (§ A3): 1.70 m, everywhere and always.

    Since E4 the scene runs at k = 1, so the anchored ``1.70 × k`` and the
    legacy ``1.70 × storey / 3`` proxy are both gone — a person is 1.70 m
    tall in the scene exactly as on the map. The stand clearance was always
    a world-metre constant."""
    return {"base_height_m_world": _r(FIGURE_HEIGHT_M),
            "stand_clearance": STAND_CLEARANCE}


def season_token() -> Tuple[str, ...]:
    """All normalized current-season spellings used by variant selection.

    Cache inputs must include localized and base names as well as the key:
    renaming any spelling can change the variants selected by the matcher.
    ``current_season_tokens`` owns that matching definition; sorting only
    makes its set deterministic for cache keys and serialized signatures.
    """
    from app.core.game_time import current_season_tokens
    return tuple(sorted(current_season_tokens()))


def _signature(location: Dict[str, Any], plan_width_m: float,
               recipes: List[Dict[str, Any]], building_meta: Dict[str, Any],
               room_metas: Dict[str, Dict[str, Any]],
               ground_kind: str = "",
               door_prop_sigs: Optional[Dict[str, str]] = None,
               surface_sigs: Optional[Dict[str, str]] = None,
               corridor_levels: Optional[Set[int]] = None,
               walkable_props: Optional[Dict[str, bool]] = None,
               water_sigs: Optional[Dict[str, str]] = None,
               model_urls: Optional[List[str]] = None) -> str:
    """Change detection for the whole scene — a SUPERSET of the room recipe's
    signature: the room signatures already cover layouts, neighbour openings
    and prop sidecars, and the model metas add every anchor dial (floors,
    height_m, width_m, walk_y, rotation, offsets). Polling it is enough.

    THE INVARIANT (§ B1a): this hash is a SUPERSET of every input the payload
    reads — a mutation that changes the payload moves it. The other way round
    is deliberately NOT promised: an input that only sometimes reaches the
    payload (a lake nowhere near this location) may move the signature without
    moving a byte, which costs a needless remount and never a stale scene.
    ``scripts/smoke_scene_signature_superset.py`` mutates the world one input
    at a time and measures exactly that.

    ``ground_kind`` is in here as the RESOLVED kind, not as the raw
    ``terrain`` text: it is what the payload carries, and it also moves when
    the library gains or loses the entry a terrain names.

    THE SEASON is in here as a token (E2c, 2026-08-20), and it is the one
    input that is not a stored value: a season change swaps prop variants
    (``props._effective_indices``) and surface textures
    (``surface_textures.texture_file``) without touching a single sidecar. The
    room signatures DO move with the variant lists they carry, so props alone
    would be covered — the textures would not, and a running client would keep
    a summer ground under a winter sky until it reloaded. One token settles
    both, and a world without seasons contributes the empty string, i.e. the
    signature it always had.

    :data:`SCENE_RECIPE_VERSION` is in here as ``code_version`` because the
    payload is a function of the CODE as much as of the data: a changed
    geometry rule used to leave every signature exactly where it was, so
    clients and caches kept the old scene until someone saved the location by
    hand. Bumping the constant moves every scene signature at once.

    THE DOOR PROPS are in here twice over (v5): the location's
    ``default_door_prop_id``, which no room signature covers because it is a
    field of the LOCATION, and ``door_prop_sigs`` — the mesh signature of
    every prop a door actually resolved to, for the same reason a room
    placement carries one (a regenerated mesh keeps its URL).

    THE SURFACES are in here for that same reason once more (v6): a lattice
    that was just baked — or has just gone stale — changes no dial, no URL and
    no sidecar the room signature reads, so without ``surface_sigs`` a running
    client would keep walking the old floor. ``surface_sigs`` is the ONLY
    place a lattice enters this hash — the room metas hand theirs over to it
    and travel here without it.

    THE STOREY CORRIDORS are in here because NOTHING else in this hash sees
    them (§ 3.2, review finding 2026-09-09): a corridor room carries no
    layout, so it composes no recipe, owns no room meta and is not part of
    ``map3d``. Without them a corridor appearing or vanishing left the
    signature exactly where it was, and a polling client kept the old
    ``corridors[]`` — and the old door rule with it, which turns unlinked
    doors into hull holes or interior gaps.

    THE PAINTED TERRAIN is in here as ``models.terrain.terrain_sig()`` (the
    areas plus the effective type catalog), because ``floor_plan[].map_water``
    is composed from it: :func:`_painted_waters` asks the painted world which
    lake a room's hull lies on, and that answer reaches this hash through no
    stored value of the location — paint a lake under a house and the room
    recipes, the model metas and ``map3d`` all stay exactly where they were.
    The token is the same ``terrain_sig`` the cache fingerprint uses, so the
    two cannot disagree about what "the terrain changed" means. A world whose
    terrain is unreadable contributes the empty string, which is not a hole:
    ``_painted_waters`` swallows the very same failure and composes no water
    reference either, so "" is the signature of the payload that is really
    served. The world RELIEF is deliberately NOT in here — ``water_areas``
    takes the painted areas and the catalog as arguments and reads no height,
    and no other payload field asks the height field anything.

    THE WALKABLE PROPS are in here as ``{prop_id: bool}`` over the props this
    location really places, for the same reason the door props are: it is a
    fact of the PROP that no room signature covers. ``"walkable" in tags``
    decides whether a placement ships ``walkable`` and its baked lattice, and
    a prop's ``tags`` reach neither the placement entry (which carries dims,
    tiers and ``model_sig``) nor ``model_signature`` (mesh selection plus the
    picture part) — so untagging a crate used to silently leave every running
    client walking on it. One entry per prop id, not per placement: the tag is
    a property of the prop, so two copies of the same crate say the same thing
    twice.

    Versioned ``model_urls`` cover source replacements even when a gallery's
    stat-based signature stays unchanged (same size and restored mtime).
    They include every advertised tier and active model variant, not only
    the tier or variant currently displayed by a client."""
    import hashlib
    import json
    season = season_token()
    try:
        from app.models.terrain import terrain_sig
        from app.core.props import not_recording
        # NOT part of the prop read set (scene_etag): the props terrain_sig
        # reads (scatter enrichment, world-prop boxes) reach this payload only
        # through the value it returns, and that value is itself a
        # fingerprint input. Recorded, they would appear only when its cache
        # happened to be cold.
        with not_recording():
            terrain = terrain_sig()
    except Exception:              # noqa: BLE001 — no world, no painted water
        terrain = ""
    payload = {
        "code_version": SCENE_RECIPE_VERSION,
        "model_urls": model_urls or [],
        "map3d": location.get("map3d") or {},
        "plan_width_m": round(float(plan_width_m or 0), 3),
        "ground_kind": ground_kind,
        "season": season,
        "terrain": terrain,
        "rooms": {str(r.get("room_id") or ""): r.get("signature") or ""
                  for r in recipes},
        "building_meta": building_meta or {},
        # The room metas MINUS their lattices: a baked surface is hundreds of
        # kilobytes of integers, and json-dumping it into every signature to
        # md5 it once more would hash the very numbers ``surface_sigs`` has
        # already reduced to eight characters. Dropped, not summarized — the
        # sigs below cover the rooms too.
        "room_metas": {rid: ({k: v for k, v in meta.items() if k not in ("surface", "water")}
                             if isinstance(meta, dict) else meta)
                       for rid, meta in (room_metas or {}).items()},
        "default_door_prop_id": str(location.get("default_door_prop_id")
                                    or "").strip(),
        "default_door_style": str(location.get("default_door_style") or ""),
        "default_window_style": str(location.get("default_window_style") or ""),
        "door_props": door_prop_sigs or {},
        "surfaces": surface_sigs or {},
        "water": water_sigs or {},
        "corridors": sorted(corridor_levels or ()),
        "walkable_props": walkable_props or {},
    }
    return hashlib.md5(json.dumps(payload, sort_keys=True,
                                  default=str).encode()).hexdigest()


# ── Composer ────────────────────────────────────────────────────────────

def _boundary_openings(map3d: Dict[str, Any],
                       extent: float) -> List[Dict[str, Any]]:
    """Fence gates on the plot boundary in local metres.

    A location with non-empty ``boundary_openings`` is fenced: one enters and
    leaves the plot only through these gates. Buildings are entered through
    their level-0 outside doors, so gates carry no room link.

    ``edge`` is the 0-based index of the boundary edge (edge i = point i ->
    point i+1) and ``at`` runs along that edge. The payload carries the
    finished ``at_world`` (location-local metres) and ``inward`` normal from
    ``world_geometry.polygon_edge_frame`` — the same function ``boundary_entry``
    reads, so picture and rule cannot drift.
    """
    from app.core.world_geometry import polygon_edge_frame
    boundary = _boundary_local(map3d, extent)
    out: List[Dict[str, Any]] = []
    for op in (map3d or {}).get("boundary_openings") or []:
        if not isinstance(op, dict):
            continue
        try:
            width_m = float(op.get("width_m") or 0)
        except (TypeError, ValueError):
            continue
        # ``at`` degrades to the edge MIDPOINT inside ``polygon_edge_frame``
        # — ONE degradation rule for both consumers (E3 ledger: they used to
        # disagree, 0 here and 0.5 in the entry gate, so an opening without a
        # position sat in the corner for the renderers and in the middle for
        # the gate).
        frame = polygon_edge_frame(boundary, op.get("edge"), op.get("at"))
        if frame is None:
            continue
        (px, pz), (nx, nz) = frame
        entry: Dict[str, Any] = {
            "edge": int(op["edge"]),
            "at_world": [_r(px), _r(pz)],
            "width_m": _r(width_m, 3),
            "type": str(op.get("type") or "passage"),
            "inward": [_r(nx), _r(nz)],
        }
        out.append(entry)
    return out


# ── The floor plan (E5a) ────────────────────────────────────────────────

def _floor_plan(loc: Dict[str, Any], recipes: List[Dict[str, Any]],
                ) -> List[Dict[str, Any]]:
    """The STOREY-0 rooms as polygons + floor kinds — what replaces the plates.

    Until E5a a consumer found out where a room is by looking at its PLATE:
    the 3D client shot 6 × 6 rays at the plate meshes to find NPC stands, the
    admin preview measured room centres off them. Storey 0 has no plates any
    more (``_plates``), so the polygons travel as data instead — which is what
    they always were.

    ONE ENTRY PER LEVEL-0 ROOM, in recipe order, and every part of it is the
    SAME derivation the ground bake uses: the hull is the recipe's ``outline``,
    which is ``room_recipe.room_outline_local`` — the very polygon
    ``terrain_layers.location_floors`` transforms into world metres — and the
    kind is ``terrain_layers.floor_kind_of``. That identity is the point: the
    material of the ground and the shape a consumer places NPCs on cannot
    disagree, and it is measured in ``scripts/smoke_terrain_layers.py``, which
    puts this list beside the baked mask to the centimetre.

    * ``polygon_world`` — the room hull in the SCENE FRAME (local metres around
      the anchor pin), like every other coordinate in this payload.
    * ``floor_kind`` — what the ground WEARS there; the empty string for a zone
      that declares none (the terrain shows through, and the layer bake paints
      nothing there either).
    * ``closed`` — a room with a shell, as opposed to an open zone (§ A5).
    * ``map_water`` — ``{area_id, kind}`` when this room's hull lies on PAINTED
      water (W1). A REFERENCE and nothing more: the room owns no mirror, no
      depth and no bed, it merely stands where the map says water is, and saying
      so is what lets the plan editor show "Map ground: water — <area>" instead
      of offering per-room water sliders that shape nothing.

    THE REFERENCE IS DERIVED, NEVER STORED, which is why it cannot dangle: it is
    a MAJORITY-AREA containment test (:func:`_map_water_ref`) against the painted
    areas of a water kind, run at compose time. Delete the lake and the line is
    gone with it; move the room off the water and it is gone too.

    The yard (``is_ground``, § A13a) is not in it: it has no hull, it IS the
    plot. An unplaced location yields an empty list — it owns no world metre, so
    no containment could be decided for it either.
    """
    from app.core.terrain_layers import floor_kind_of
    from app.core.world_geometry import (effective_boundary,
                                         polygon_local_to_world)
    eff = effective_boundary(loc)
    waters = _painted_waters() if eff is not None else []
    out: List[Dict[str, Any]] = []
    for recipe in recipes:
        if recipe.get("is_ground"):
            continue
        if int(recipe.get("level") or 0) != 0:
            continue
        outline = _room_outline_world(recipe)
        if not outline:
            continue
        room_id = str(recipe.get("room_id") or "")
        closed = not bool(recipe.get("always_visible"))
        kind = floor_kind_of(recipe, closed)
        entry: Dict[str, Any] = {
            "room_id": room_id,
            "polygon_world": outline,
            "floor_kind": kind,
            "closed": closed,
        }
        if waters:
            # The hull travels to WORLD metres through the ONE transform
            # (§ A1.1) — the scene frame IS the location's local frame, so this
            # is the same polygon ``terrain_layers.location_floors`` builds.
            world = polygon_local_to_world(outline, eff[0], eff[1], eff[2])
            ref = _map_water_ref(world, waters)
            if ref is not None:
                entry["map_water"] = ref
        out.append(entry)
    return out


def _painted_waters() -> List[Dict[str, Any]]:
    """Every painted area of a WATER kind, in priority order (W1).

    ``models.terrain.list_areas`` order, i.e. z_order then paint order — the
    same list ``terrain_query.kind_at`` answers point queries from, so "which
    water is this room on" and "which ground is at this point" cannot name two
    different lakes. A world that flags no kind as water answers an empty list
    and every floor plan below costs nothing.

    EACH ENTRY IS A COPY CARRYING ``covers`` — the outlines of the land painted
    over that water (``heightfield.water_areas_covered``, v11): the topmost
    painted area decides whether a point is wet, so a house on an island painted
    into a sea does not lie on the sea. The key exists only on this in-memory
    copy, never in the stored area.
    """
    from app.core.heightfield import water_areas_covered
    from app.core.terrain_types import effective_catalog, ground_areas
    from app.models.terrain import list_areas
    try:
        catalog = effective_catalog()
        return [{**area, "covers": [c.get("polygon") for c, _cbox in covers]}
                for area, _box, covers
                in water_areas_covered(ground_areas(list_areas(), catalog),
                                       catalog)]
    except Exception:                    # noqa: BLE001 — no world, no water
        logger.warning("floor plan: painted water unreadable — no map "
                       "reference", exc_info=True)
        return []


#: Samples per axis of the majority-area test below. 32 x 32 over the room's
#: bounding box is 1024 probes — fine enough that a room half on the water
#: answers within a percent of its true share, cheap enough to run per room of a
#: scene, and a FIXED number, so the answer is a pure function of the two
#: polygons rather than of how large somebody drew them.
MAP_WATER_SAMPLES = 32


def _map_water_ref(polygon: Optional[List[List[float]]],
                   waters: Sequence[Dict[str, Any]]
                   ) -> Optional[Dict[str, str]]:
    """``{area_id, kind}`` of the painted water a room's hull LIES ON — or None.

    MAJORITY AREA, not "the centre is inside": a room whose middle happens to
    poke out of a bay is still on the lake, and a room that merely touches one
    at a corner is not. The share is measured by sampling the hull's bounding
    box on a fixed :data:`MAP_WATER_SAMPLES` lattice at CELL CENTRES, counting
    the probes inside the hull and, of those, the ones inside the water — the
    ratio of two areas, approximated the one way that needs no polygon clipper.

    LAST CONTAINING AREA WINS on a tie, which is the priority law of the whole
    ground (§ A16.7): ``waters`` arrives in paint order, so a later lake painted
    over an earlier one is the one a room on both is said to lie on.

    A PROBE UNDER LAND IS NOT ON THE WATER: an entry's optional ``covers``
    (:func:`_painted_waters`) are the outlines painted over it, and a probe
    inside one of them does not count for that water.
    """
    # The rings are parsed ONCE and probed with the pre-parsed primitives of
    # app/core/heightfield.py (``_ring`` / ``_inside_ring``) — the same ray
    # casting as ``world_geometry.point_in_polygon``, spelled the same way, but
    # without rebuilding the point list on each of the 1024 probes. A malformed
    # or degenerate ring yields None there exactly as point_in_polygon yields
    # False for every probe, so the answer does not change.
    from app.core.heightfield import _inside_ring, _ring
    if not polygon or len(polygon) < 3 or not waters:
        return None
    hull = _ring(polygon)
    if hull is None:
        return None
    xs = [p[0] for p in hull]
    zs = [p[1] for p in hull]
    min_x, max_x, min_z, max_z = min(xs), max(xs), min(zs), max(zs)
    if max_x <= min_x or max_z <= min_z:
        return None
    step_x = (max_x - min_x) / MAP_WATER_SAMPLES
    step_z = (max_z - min_z) / MAP_WATER_SAMPLES
    probes: List[Tuple[float, float]] = []
    for j in range(MAP_WATER_SAMPLES):
        pz = min_z + (j + 0.5) * step_z
        for i in range(MAP_WATER_SAMPLES):
            px = min_x + (i + 0.5) * step_x
            if _inside_ring(px, pz, hull):
                probes.append((px, pz))
    if not probes:
        return None
    best: Optional[Dict[str, str]] = None
    best_share = 0.5
    for area in waters:
        ring = _ring(area.get("polygon"))
        if ring is None:
            continue
        # Bounding-box pre-test: a lake whose box does not reach the hull's box
        # cannot hold a single probe, and in a normal world that is almost every
        # pair. STRICTLY disjoint only — a touching box still runs the probes,
        # so no borderline case changes its answer.
        rxs = [p[0] for p in ring]
        rzs = [p[1] for p in ring]
        if (max(rxs) < min_x or min(rxs) > max_x
                or max(rzs) < min_z or min(rzs) > max_z):
            continue
        # Each cover with its box, and only the ones reaching the hull's box:
        # a drawn road is a thousand-point ring, and most never come near.
        covers = []
        for raw in (area.get("covers") or ()):
            cring = _ring(raw)
            if cring is None:
                continue
            cbox = (min(p[0] for p in cring), min(p[1] for p in cring),
                    max(p[0] for p in cring), max(p[1] for p in cring))
            if (cbox[2] < min_x or cbox[0] > max_x
                    or cbox[3] < min_z or cbox[1] > max_z):
                continue
            covers.append((cring, cbox))
        inside = sum(1 for px, pz in probes
                     if _inside_ring(px, pz, ring)
                     and not any(c[1][0] <= px <= c[1][2]
                                 and c[1][1] <= pz <= c[1][3]
                                 and _inside_ring(px, pz, c[0])
                                 for c in covers))
        share = inside / len(probes)
        # A MAJORITY, so STRICTLY more than half — a room lying exactly half on
        # the water is not on it, and a tie between two lakes is won by the
        # LATER one (``>= best_share`` once the half is cleared).
        if share > 0.5 and share >= best_share:
            best_share = share
            best = {"area_id": str(area.get("id") or ""),
                    "kind": str(area.get("kind") or "")}
    return best



def layout_signature(map3d: Dict[str, Any],
                     rooms: List[Dict[str, Any]]) -> str:
    """Hash over everything that SHAPES a location's scene: its ``map3d``
    (the drawn boundary, boundary openings, rotation, size, ``plan_width_m``,
    ``storey_height_m``, ``floors``, the relief dials) plus every room that has
    a layout.

    Two consumers, deliberately one function: the worldmap payload ships the
    first 10 characters as ``layout_sig`` so a running client knows when to
    refetch a scene (E5 finding B11), and the walking gate keys its height-field
    cache on it (``core/relief``). Room layouts alone were never enough — a gate
    drawn into the boundary changes the scene and nothing else.
    """
    import hashlib
    import json
    rows = [(r.get("id"), r.get("layout"))
            for r in (rooms or [])
            if isinstance(r, dict) and r.get("layout")]
    return hashlib.md5(json.dumps([rows, map3d or {}], sort_keys=True,
                                  default=str).encode()).hexdigest()


def scene_inputs(location: Dict[str, Any], location_id: str,
                 building_model_file: str = "", *,
                 with_surface: bool = True, read_only: bool = False,
                 ) -> Tuple[float, Dict[str, Any], Dict[str, Any]]:
    """What :func:`compose_scene` needs beside the location: plan width, the
    building model's meta and one meta per laid-out room (each a
    ``get_client_meta`` dict, surfaces included).

    ``with_surface=False`` leaves the baked lattices out of the room metas —
    for a consumer that DRAWS the scene and never walks it (the admin's
    floor-plan preview, Minor 10). A lattice is a few hundred kilobytes per
    room and reading it costs a JSON parse per model; the preview would ship
    all of that on every keystroke of the plan editor and use none of it.

    Clones need no special handling: the model store redirects them to their
    template (gallery owner) and room ids are template-identical, so the same
    call works for template and clone.

    Lived in ``routes/play.py`` until the server's own walk gate needed it
    (spec-surface-height § 7) — a route may not be the only way to the
    composer's inputs."""
    from app.core.location_model3d import derive_plan_width_m, get_client_meta
    map3d = location.get("map3d") or {}
    if not location_id:
        try:
            plan_width_m = float(map3d.get("plan_width_m") or 0)
        except (TypeError, ValueError):
            plan_width_m = 0.0
        return plan_width_m, {}, {}
    room_metas: Dict[str, Any] = {}
    for room in location.get("rooms") or []:
        if not isinstance(room, dict) or not room.get("layout"):
            continue
        rid = str(room.get("id") or "")
        meta = get_client_meta(location_id, room_id=rid,
                               with_surface=with_surface, read_only=read_only) if rid else None
        if meta:
            from app.core.location_model3d import find_building_model
            from app.core.model_water import read_water
            water = read_water(find_building_model(location_id, rid), meta.get("rotation"))
            if water:
                meta["water"] = water
            room_metas[rid] = meta
    return (derive_plan_width_m(location_id, map3d),
            get_client_meta(location_id, filename=building_model_file, read_only=read_only) or {},
            room_metas)


def compose_scene(location: Dict[str, Any], *, plan_width_m: float = 0.0,
                  building_meta: Optional[Dict[str, Any]] = None,
                  room_metas: Optional[Dict[str, Dict[str, Any]]] = None,
                  surface_kinds: Optional[Set[str]] = None,
                  door_meta: Optional[Dict[str, Any]] = None,
                  read_only: bool = False,
                  ) -> Dict[str, Any]:
    """The whole scene of ONE location as finished primitives (§ B1).

    ``plan_width_m`` is the resolved scale anchor (see
    ``location_model3d.derive_plan_width_m``), ``building_meta`` the building
    model's client meta, ``room_metas`` the room models' client metas by
    room id and ``surface_kinds`` the ids the surface library holds — the
    route loads all four, the composer only computes (the plan hull's storey
    wall kinds ride in ``building_meta["hull_walls"]``). Without the library
    the location's ``terrain`` resolves to nothing and the ground keeps the
    default kind.
    """
    map3d = location.get("map3d") or {}
    # The ground OUTSIDE (plan-grundflaeche.md § 5): the location's terrain,
    # resolved against the library HERE so the world map and the detail
    # scene cannot disagree about it any more.
    from app.core.surface_textures import resolve_terrain_kind
    ground_kind = resolve_terrain_kind(location.get("terrain"),
                                       surface_kinds or ())
    rooms = [r for r in (location.get("rooms") or []) if isinstance(r, dict)]
    building_meta = building_meta or {}
    room_metas = room_metas or {}
    # ONE prop record per prop id for this compose (:func:`_prop_record`) —
    # the placements of a room and the doors of the whole location share it.
    # A no-build compose keeps the identical authored placement/collision data.
    # Only visual door/window generation and lazy prop backfills are disabled.
    prop_cache: Dict[str, Dict[str, Any]] = {}
    extent, k, storey = derive_scalars(map3d, plan_width_m)

    recipes: List[Dict[str, Any]] = []
    by_room: Dict[str, Dict[str, Any]] = {}
    for room in rooms:
        recipe = compose_recipe(room, [r for r in rooms if r is not room],
                                map3d=map3d, read_only=read_only)
        if not recipe:
            continue
        recipes.append(recipe)
        by_room[str(room.get("id") or "")] = room
    levels = _used_levels(recipes)

    # The location's own fallback door prop (v5, user decision 2026-08-27):
    # an opening that names none takes this one, and ``door_prop: "none"``
    # opts out of it. Resolved in :func:`door_prop_id`, nowhere else.
    default_door_prop_id = str(location.get("default_door_prop_id")
                               or "").strip()

    # Thresholds as finished primitives (plan-betreten-und-tueren.md § 4.1) —
    # composed BEFORE the shell, because the shell takes its holes from them
    # (§ 4.2). One derivation, two consumers: this block and the payload.
    # Which storeys own a corridor room (§ 3.1) — read off the STORED rooms,
    # not recomputed from ``floor_levels()``: the corridor entry the write
    # path put there is the truth about what a door can lead into.
    from app.models.world import floor_room_level, is_floor_room
    corridor_levels = {floor_room_level(str(r.get("id") or ""))
                       for r in rooms if is_floor_room(str(r.get("id") or ""))}
    from app.core.door_styles import load_door_styles
    door_styles = load_door_styles()
    # The hull look that picks the fallback doors: the ACTIVE hull's, unless
    # the caller names the hull it is about to build (``door_meta``, from
    # ``hull_facts(description=...)``) — a hull must carry the doors of its
    # own style, not of the one it replaces.
    door_source = (door_meta if door_meta is not None else
                   building_meta if building_meta.get("plan_hull") else {})
    door_context = {
        "default_door_style": str(location.get("default_door_style") or ""),
        "hull_door_styles": door_source.get("hull_style") or {},
        "door_styles": door_styles,
    }
    from app.core.window_styles import load_window_styles
    window_styles = load_window_styles()
    window_context = {
        "default_window_style": str(location.get("default_window_style") or ""),
        "hull_style": door_source.get("hull_style") or {},
        "window_styles": window_styles,
    }
    shopfront = bool(door_source.get("hull_shopfront"))
    doorways = _doorways(recipes, storey, default_door_prop_id,
                         floor_levels=corridor_levels, map3d=map3d,
                         door_context=door_context, shopfront=shopfront)
    # …and the doors drawn on the CONTOUR itself (§ 6), appended after the
    # dedup above and never part of it: a hull door pierces no room's wall, so
    # there is no gap it could be the second candidate of.
    hull_doors, hull_problems = _hull_doorways(map3d, storey, corridor_levels,
                                               default_door_prop_id, door_context=door_context,
                                               shopfront=shopfront)
    doorways.extend(hull_doors)
    # One order for the whole block again — consumers diff whole payloads, and
    # the sort key is the one :func:`_doorways` uses.
    doorways.sort(key=lambda e: (e["level"], e["at_world"], e["rooms"]))

    # Indoor room hulls per level, world metres — where they run on the
    # contour line, the contour wall yields (one wall, one owner).
    room_hulls: Dict[int, List[List[List[float]]]] = {}
    shell_levels: Set[int] = set()
    for recipe in recipes:
        # A room that emits no walls of its own cannot own a contour stretch
        # either — letting the contour yield to it would leave a gap with no
        # wall at all instead of one wall with one owner.
        if recipe.get("always_visible") or recipe.get("no_walls"):
            continue
        hull = _room_outline_world(recipe)
        if hull:
            level = int(recipe.get("level") or 0)
            room_hulls.setdefault(level, []).append(hull)
            shell_levels.add(level)

    # Every OUTSIDE door as a hole for the hull: middle, outward normal, clear
    # width and the world height of its head, straight off the doorway — the
    # contour projects them, it does not measure a door of its own (§ 4.2).
    # ``top_y`` is read HERE, before :func:`threshold_base_y` lifts ``base_y``
    # onto a declared walking surface: the door's head stands over the wall's
    # own foot, which is what the wall it pierces is built from.
    # A HULL DOOR BRINGS BOTH ALREADY: its normal is the contour edge's, not
    # the normal of a room wall it was cut out of, and its hit on that edge is
    # the authored (edge, t) — no ray to cast (:func:`_hull_doorways`).
    outside_doors = [{"level": d["level"], "at": d["at_world"],
                      "width": d["width_m"],
                      "normal": d.get("outward_normal") or _door_outward(d),
                      **({"hit": d["_hull_hit"]}
                         if d.get("_hull_hit") else {}),
                      "top_y": _num(d["base_y"]) + _num(d["height_m"]),
                      # …and whether the hull's hole gets a LEAF: a door has
                      # one, an open passage has not — and neither has a door
                      # whose author put NOTHING in it (``door_prop: "none"``,
                      # 2026-08-29). One answer, composed with the doorway.
                      "leaf": bool((d.get("_door_prop") or {}).get("leaf")),
                      # …and whether a PROP fills that leaf's place (v5).
                      "door_prop": bool((d.get("_door_prop") or {}).get("id"))}
                     for d in doorways if d.get("outside")]

    # The active plan hull's storey wall kinds come with the building meta the
    # route loaded (``get_client_meta``) — the composer reads no files.
    hull_walls = (building_meta.get("hull_walls") or {}
                  if building_meta.get("plan_hull") else {})
    walls: List[Dict[str, Any]] = _contour_walls(map3d, levels, storey,
                                                 outside_doors, room_hulls, hull_walls)
    # WHICH SHAPE COUNTS AS "the floor plan" — the SAME fallback the level
    # plate is built on (``_plates``): the drawn building outline, else the
    # drawn boundary. Without the second half a boundary-only location had no
    # contour at all, so every room counted as lying OUTSIDE it (a bbox can
    # never be inside nothing) and became a zone on a model that may not even
    # exist. It only became visible with the metric wave (8672c756), which
    # gave those locations a level plate to be buried under.
    contour_world = _outline_world(map3d) or _drawn_boundary(map3d)
    # THE ``slab`` IS GONE (E5a). It was the top of the storey-0 plate — 0.08
    # where a location drew a floor, 0.0 where it did not — and every anchor in
    # this composer measured from it. On storey 0 the floor is the terrain, so
    # the datum is 0 for every location alike (:func:`storey_floor_y`) and the
    # question "does this place draw a floor" only survives where it decides
    # whether the BAKE stamps a plateau — ONE spelling of it, and it lives on
    # the stored location: ``models.heightfield.draws_built_floor``.
    models: List[Dict[str, Any]] = []
    markers: List[Dict[str, Any]] = []
    building = _building_model(location, map3d, building_meta, extent)
    if building:
        models.append(building)

    # ── Area location (plan-area-locations.md) ──────────────────────────
    # The model stays standing in the interior view, so the recipe interior
    # needs holes to stand in. Which room is CUT and which one is laid ON the
    # model follows from outdoor/indoor plus its position relative to the
    # floor plan — no per-room display field exists, deliberately.
    # With ``area_detail`` (plan-area-detail-scenes.md) the model FADES like a
    # building shell instead, so there is nothing to cut holes into or to lay
    # zones onto: the rooms compose like a normal building interior (outdoor
    # rooms keep their texture-only plates) and this whole branch is skipped.
    area_model = bool(map3d.get("area_model")) \
        and not bool(map3d.get("area_detail"))
    if building and building.get("plan_hull") and not area_model:
        building["cutouts"] = _hull_cutouts(map3d, range(0, max(levels, default=-1) + 1))
    overlay_rooms: Dict[str, Dict[str, Any]] = {}
    if area_model:
        outside_indoor: List[Tuple[str, List[List[float]]]] = []
        outside_outdoor: List[Dict[str, Any]] = []
        for recipe in recipes:
            outline = _room_outline_world(recipe)
            if not outline or _bbox_inside(outline, contour_world):
                continue
            if recipe.get("always_visible"):
                outside_outdoor.append(recipe)
            else:
                outside_indoor.append((str(recipe.get("room_id") or ""), outline))
        cutout_polys = _cutouts(contour_world, outside_indoor)
        if cutout_polys and building:
            building["cutouts"] = cutout_polys
        # Outdoor zones ON the model surface: no plate, no walls — but a
        # position, so NPCs, markers and labels have somewhere to stand. The
        # height is the model's walkable surface where it declares one,
        # otherwise its lower edge; without a model the storey floor.
        for recipe in outside_outdoor:
            outline = _room_outline_world(recipe)
            xs = [p[0] for p in outline]
            zs = [p[1] for p in outline]
            cx, cz = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2
            if building:
                y = _num(building.get("walk_y_world"),
                         _num(building.get("bottom_y")))
            else:
                # No model: the zone lies on the floor of its storey, which on
                # storey 0 is the TERRAIN itself (:func:`storey_floor_y`).
                y = storey_floor_y(int(recipe.get("level") or 0), storey)
            # The room's own height offset applies here exactly as it does to a
            # built room's plate.
            y += _num(recipe.get("floor_offset_y"))
            overlay_rooms[str(recipe.get("room_id") or "")] = {
                "centre": [_r(cx), _r(cz)],
                "rect": {"x": _r(cx), "z": _r(cz),
                         "w": _r(max(max(xs) - min(xs), 0.5)),
                         "d": _r(max(max(zs) - min(zs), 0.5))},
                "y": _r(y),
            }
    # Every place type the catalog does not know, gathered over the WHOLE
    # scene and reported once below: a marker with such a group is dropped
    # from the payload and from the place inventory, and the symptom of that
    # is an empty room, not an error (plan-platztypen.md E2).
    unknown_groups: Dict[str, str] = {}
    for recipe in recipes:
        room_id = str(recipe.get("room_id") or "")
        room = by_room.get(room_id) or {}
        walls.extend(_room_walls(recipe, storey, min(levels),
                                 default_door_prop_id, map3d=map3d,
                                 door_context=door_context, shopfront=shopfront,
                                 window_context=window_context))
        diorama = _diorama_model(recipe, room, room_metas.get(room_id) or {},
                                 storey, str(location.get("id") or ""))
        if diorama:
            models.append(diorama)
        models.extend(_prop_models(recipe, storey, prop_cache, read_only=read_only))
        # ONE determination, two readers: the spec just built above IS the
        # answer to "does this room have a diorama", so the marker branch is
        # handed that very result instead of re-deciding it from the meta.
        markers.extend(_markers(recipe, room, storey, bool(diorama),
                                unknown_groups))
    if unknown_groups:
        logger.warning(
            "scene %s: %d marker place type(s) the pose catalog does not "
            "know — dropped from the scene and from the place inventory: %s",
            location.get("id") or location.get("name") or "?",
            len(unknown_groups),
            ", ".join(f"{g!r} (e.g. {mid})"
                      for g, mid in sorted(unknown_groups.items())))

    # A threshold lies at the STANDING height of the rooms it joins, and THIS
    # is where that is decided (finding 2026-08-16: the 3D client recomputed
    # the height against its own sampled room floors — and mixed tile-local
    # metres with world metres while doing it, so every quad floated 10–15 cm
    # over the floor). The declared walkable surface is read off the diorama
    # spec that already carries it, so no room's floor is derived twice.
    stand_by_room = {str(spec.get("room_id") or ""): _num(spec["walk_y_world"])
                     for spec in models
                     if spec.get("role") == "room"
                     and spec.get("walk_y_world") is not None}
    for door in doorways:
        door["base_y"] = _r(threshold_base_y(
            [(_num(door["base_y"]), stand_by_room.get(room_id))
             for room_id in door["rooms"]]))

    # DOOR PROPS (v5) — after the thresholds have found their standing height,
    # because a door prop stands ON its threshold. The resolution rode in on
    # the doorway (``_door_prop``) and leaves the payload again right here:
    # The resolved style is also public for hull construction; it remains
    # available while a door model is queued and for doors along the contour.
    palette = (door_source.get("hull_style") or {}).get("palette") or {}
    if read_only:
        door_props, door_prop_sigs = [], {}
    else:
        models.extend(_window_models(
            walls, styles=window_styles,
            color=door_source.get("hull_frame_color") or palette.get("frame"),
            glass=palette.get("glass"),
            bars=_num(door_source.get("hull_ornament_density", .5)) > 0 if door_source else True))
        door_props, door_prop_sigs = _door_prop_models(
            doorways, prop_cache, door_styles=door_styles,
            door_color=door_source.get("hull_door_color") or None)
    # Retain leaf rectangles for hull facts. Only renderer suppression
    # changes when a complete style door exists. Carry the same resolved
    # style onto mirrored walls and projected contour leaves for hull facts,
    # reusing the leaf association instead of matching geometry again there.
    for door in doorways:
        info = door.get("_door_prop") or {}
        if info.get("style"):
            door["door_style"] = info["style"]
        ux, uz = door["along"]
        at = door["at_world"]
        spans = [(at, (ux, uz))]
        if door.get("outside") and not door.get("hull"):
            pts = _outline_world(map3d, door["level"])
            hit = _contour_hit(pts, at, _door_outward(door))
            if hit:
                edge, t = hit
                a = pts[edge]
                ex, ez, _ = _edge_frame(a, pts[(edge + 1) % len(pts)])
                spans.append(([a[0] + ex*t, a[1] + ez*t], (ex, ez)))
        for wall in walls:
            if not wall.get("leaf") or wall["level"] != door["level"]:
                continue
            for centre, (dx, dz) in spans:
                half = door["width_m"] / 2
                a = [centre[0]-dx*half, centre[1]-dz*half]
                # The two room faces of one shared door can be .15 m
                # apart; facade leaves retain the contour's .09 m slack.
                tolerance = (SHARE_TOL_M + 1e-4 if wall.get("room_id") in door["rooms"]
                             else COLINEAR_TOL_M)
                if _colinear_span(a, dx, dz, 2*half, wall["from"], wall["to"],
                                  tolerance=tolerance) is not None:
                    if info.get("style"):
                        wall["door_style"] = info["style"]
                    if info.get("ready"):
                        wall["door_prop"] = True
                    break
    models.extend(door_props)
    for door in doorways:
        door.pop("_door_prop", None)
        # …and with it the hull door's finished contour hit: the shell has
        # been cut, and the payload states a threshold, not how it was made.
        door.pop("_hull_hit", None)

    # Per-room recipe vocabulary in LOCAL METRES — the 2D editor's ghost
    # openings draw from here instead of re-deriving the mirroring locally
    # (v4: no geometry twice). Pure pass-through of the room recipe: the
    # openings are already normalized AND mirrored in.
    room_blocks = []
    for r in recipes:
        # The GROUND never appears as a room block (§ A13/A13a): it has no
        # hull, no openings and no plate — it contributes props and markers
        # and nothing else.
        if r.get("is_ground"):
            continue
        block: Dict[str, Any] = {
            "room_id": r.get("room_id") or "",
            "level": int(r.get("level") or 0),
            "always_visible": bool(r.get("always_visible")),
            "outline": r.get("outline") or [],
            "openings": r.get("openings") or [],
        }
        source_room = next((room for room in rooms
                            if room.get("id") == block["room_id"]), {})
        if source_room.get("ambience") is not None:
            block["ambience"] = source_room["ambience"]
        # Zone on the model surface instead of a built room — the consumer
        # takes centre/rect/y from HERE, because there is no plate to read
        # them off (area location, plan-area-locations.md).
        overlay = overlay_rooms.get(block["room_id"])
        if overlay:
            block["overlay"] = overlay
        room_blocks.append(block)

    boundary = _boundary_openings(map3d, extent)

    # ONE calculation per staircase, three readers: the ``extras`` boxes, the
    # ``stairs`` block and the hole in the floor the flight arrives on.
    flights = _stair_flights(map3d, storey)

    # THE STOREY CORRIDORS (§ 3.2) — after the flights, because a stair
    # landing is one of the anchor candidates, and off the very set of levels
    # the door rule above already read from the stored rooms.
    corridors, corridor_problems = _corridors(location, map3d, corridor_levels,
                                              room_hulls, flights,
                                              _drawn_boundary(map3d))

    # One short hash per placement that ships a lattice — the only form in
    # which a lattice enters the scene signature (``_signature`` drops it from
    # the room metas). A room's lattice reaches the hash through no other
    # input, and a PROP's through none at all, so without this a freshly baked
    # crate would never reach a running client.
    #
    # THE VARIANT IS PART OF THE KEY: two copies of the same crate in the same
    # room may show DIFFERENT meshes with different lattices, and role + id +
    # room alone would let the second one overwrite the first in this dict —
    # a bake of the swallowed variant would then move nothing. Two copies of
    # the SAME variant do collide, and that is right: their block is the same
    # block, so one entry says everything two would.
    from app.core.model_surface import block_sig
    surface_sigs = {
        f"{m.get('role')}:{m.get('id')}:{m.get('room_id', '')}:{m.get('variant', 0)}":
            block_sig(m["surface"])
        for m in models if isinstance(m, dict) and m.get("surface")}

    water_sigs = {str(i): block_sig(m["water"])
                  for i, m in enumerate(models) if m.get("water")}

    # WHICH PLACED PROPS CARRY THE WALKABLE TAG — collected off the finished
    # specs, exactly like ``door_prop_sigs`` and ``surface_sigs`` above, and
    # handed to the signature and nowhere else. ``"walkable" in tags``
    # (:func:`_prop_models`) is the one payload decision that hangs on a
    # prop's TAGS, and tags reach no room recipe and no ``model_signature``.
    # One entry per prop id, True or False: an untagged prop has to be IN the
    # dict, or losing the tag would look like losing the placement.
    walkable_props = {str(m.get("id") or ""): bool(m.get("walkable"))
                      for m in models
                      if isinstance(m, dict) and m.get("role") == "prop"}

    model_urls = sorted({url for model in models
                         for tiers in [model.get("variants") or {},
                                       *(model.get("model_variants") or [])]
                         for url in tiers.values()})

    out = {
        "signature": _signature(location, plan_width_m, recipes,
                                building_meta, room_metas, ground_kind,
                                door_prop_sigs, surface_sigs,
                                corridor_levels, walkable_props, water_sigs, model_urls),
        "rooms": room_blocks,
        # The location's FOOTPRINT as a polygon in the scene frame (contract
        # v6 Nr. 1 + Nr. 4): the drawn ``map3d.boundary`` where there is one,
        # the synthesized square as its four corners otherwise. The scene frame
        # IS the local frame around the anchor pin, so these are the very
        # points the world map draws — no consumer transforms them a second
        # time, and none of them synthesizes a square of its own any more.
        "boundary": _boundary_local(map3d, extent),
        # extent_m = the width of the location's bounding box in metres.
        # Since v6 (Nr. 2) it converts NOTHING any more — every coordinate in
        # this payload is already a metre — but it stays, because consumer
        # contracts are built on it (loading radius, viewport, backdrop) and
        # because it is the edge of the terrain frame. Consumers must read it
        # instead of assuming a constant (they used to assume 8).
        "extent_m": _r(extent),
        # k = world metres per real metre. CONSTANT 1 since E4 — the field
        # stays because consumers multiply by it (× 1 is right for them),
        # not because it can be anything else.
        "k": _r(k, 6),
        "storey_m": _r(storey),
        "levels": [{"level": lv, "floor_y": _r(lv * storey)} for lv in levels],
        "style": STYLE,
        # THE FLOORS OF THE DECLARED STOREYS ONLY (E5a). Storey 0 has none —
        # its floor is the terrain and its material is the layer bake — so what
        # is left here is upper floors and basements. An overlay zone still
        # gets no plate from the normal path: it lies ON an area model.
        "plates": _plates(map3d,
                          [r for r in recipes
                           if str(r.get("room_id") or "") not in overlay_rooms],
                          levels, storey, ground_kind, flights),
        # THE STOREY-0 ROOMS AS DATA, which is what replaces those plates: the
        # polygons a consumer needs for room spots, NPC stands and labels
        # (``_floor_plan``). Heights are not in it on purpose — they come from
        # the height sampler, at the point the consumer actually asks about.
        "floor_plan": _floor_plan(location, recipes),
        "walls": walls,
        # The vertical connections of the building, one flat list: the
        # elevator's shaft primitives and every staircase's steps and pads.
        "extras": (_elevator(map3d, levels, storey)
                   + [box for f in flights for box in f["extras"]]),
        # A STAIRCASE IS ALSO DATA, not only boxes: run, climb, step count,
        # the two landings and the footprint, so neither renderer measures a
        # flight back out of its own mesh (§ B1, Nachtrag "Treppen (v2)").
        "stairs": [f["block"] for f in flights],
        "models": models,
        "figures": _figures(),
        "markers": markers,
        # Thresholds as finished primitives (plan-betreten-und-tueren.md
        # § 4.1) — from the same spans the walls are split by, so no consumer
        # ever measures a door back out of the geometry again.
        "doorways": doorways,
        "outdoor_rooms": [r.get("room_id") or "" for r in recipes
                          if r.get("always_visible")],
        # ONE ANCHOR PER STOREY CORRIDOR (§ 3.2): where a client stands the
        # figures of that corridor and where lift and stair lead "into the
        # corridor". Sorted by level, empty where a storey has no corridor
        # room or no footprint to put one in.
        "corridors": corridors,
        # What the composer found wrong and did NOT repair behind the
        # author's back (§ 4.3). Always present, empty when all is well;
        # editor and 3D client only display it.
        "problems": (_problems(location, map3d, shell_levels, doorways,
                               recipes, flights, boundary)
                     + corridor_problems + hull_problems
                     # WHAT THE ROOMS HOLD and WHETHER THEY CAN BE REACHED
                     # (2026-10-20, ``furnish_findings``): measured on the
                     # recipes, walls and thresholds built above — the
                     # furnishing half carries ``scope: "editor"``.
                     + furnish_findings.reachability_problems(
                         str(location.get("id") or ""), recipes, doorways,
                         [f["block"] for f in flights], map3d.get("elevator"),
                         corridors)
                     + furnish_findings.furnishing_problems(
                         str(location.get("id") or ""), recipes, walls,
                         doorways, map3d.get("elevator"), storey,
                         lambda pid: _prop_record(pid, prop_cache, read_only=read_only))),
    }
    # Paket 3: the lights WITHOUT a model (``layout.lights``), in the frame
    # of a prop spec — absent when no room carries one, so a scene of a world
    # that never placed one is the payload it always was.
    lights = [spec for recipe in recipes for spec in _light_specs(recipe, storey)]
    if lights:
        out["lights"] = lights
    if boundary:
        out["boundary_openings"] = boundary
    # Detail mode is a property of the LOCATION, not of its model: a forest
    # may have no location model at all (the whole point of the detail
    # scenes), and the renderers still need to know — fade gate and zone
    # handling key off this flag; `display: shell_area` on the building spec is
    # merely its per-model consequence.
    if map3d.get("area_model") and map3d.get("area_detail"):
        out["area_detail"] = True
    # ``natural_floor`` IS GONE (E5a). It told a consumer that this location's
    # floor was the terrain rather than a storey slab — a distinction that
    # existed only while there were two grounds. On storey 0 EVERY location's
    # floor is the terrain now, so the flag would be true everywhere and say
    # nothing. The classification survives ONCE, on the stored location, where
    # the PLATEAU STAMP reads it (``models.heightfield.draws_built_floor``) —
    # never as a payload field, and never as a second spelling here (E6).
    return out


# ── The scene cache (review finding IMG-10) ─────────────────────────────
#
# WHY. ``GET /play/locations/{id}/scene`` is a POLL: every connected 3D client
# refetches every cached location once a minute (``sceneRecipe.sweep``) and
# then compares ONE field, ``signature``. That field is built LAST, after the
# whole composition, so the unchanged case — practically every case — paid a
# full compose plus a full serialization of a payload that carries the walking
# lattices (hundreds of kilobytes per model).
#
# WHAT MAKES IT CHEAP. The signature cannot be derived without composing (it
# hashes the room recipes and the baked lattices of the finished specs), so
# the composed payload is cached per location under a fingerprint of its
# INPUTS. A poll that finds the fingerprint unchanged hands out the same
# payload — and the route answers ``304 Not Modified`` from it (the ETag is
# :func:`scene_etag`), so nothing is serialized either.
#
# The draft preview (``POST /play/scene-preview``) is deliberately NOT cached:
# it composes an unsaved draft, so it has no stored inputs to fingerprint.

#: How many locations keep their composed scene. A payload with baked walking
#: surfaces is a few hundred kilobytes, so this is memory, not a free lunch —
#: and a client sweeps only the locations it has loaded. It has to hold every
#: location ONE client keeps loaded, or each page load recomposes the rest:
#: with 8 slots a browser holding 18 locations recomposed at least 10 per
#: load (measured 2026-11-07). 32 slots stay in the tens of megabytes even
#: at the large end of the payload size (demo world: 2-65 KB JSON each).
SCENE_CACHE_MAX = 32

_scene_cache_lock = threading.Lock()
_scene_cache: "OrderedDict[str, Tuple[str, Dict[str, Any]]]" = OrderedDict()


_prop_token_lock = threading.Lock()
_prop_token_cache = (None, 0.0, "")


def invalidate_prop_lib_token() -> None:
    """Publishers invalidate the polling token after their files are visible."""
    global _prop_token_cache
    with _prop_token_lock:
        _prop_token_cache = (None, 0.0, "")
    from app.core import sync_topics
    sync_topics.notify("world", to=sync_topics.Everyone())


def prop_lib_token() -> str:
    """Stat fingerprint with a five-second system-clock TTL for polling."""
    global _prop_token_cache
    from app.core import model_texture_copies
    from app.core.props import _props_dir
    directory = _props_dir()
    with _prop_token_lock:
        now = time.monotonic()
        if _prop_token_cache[0] != directory or now >= _prop_token_cache[1]:
            _prop_token_cache = (directory, now + 5.0,
                                 _dir_stat_sig(directory, depth=1) + model_texture_copies.library_token())
        return _prop_token_cache[2]


def _dir_stat_sig(directory: Path, depth: int = 0) -> str:
    """``name:mtime_ns:size:inode:ctime_ns`` of every file under ``directory``, sorted.

    ``depth`` is how many levels of SUBDIRECTORIES are descended into (0 = the
    directory's own files only). A missing directory contributes ``""`` —
    "there is nothing here" is a stable answer, and it starts moving the
    moment the first file appears.

    Stats, not contents: this runs on a poll and must not read a mesh to
    notice that it changed. Inode and ctime also cover replacements/edits
    that preserve size and mtime, matching the source-version memo's identity.
    """
    parts: List[str] = []
    try:
        entries = sorted(os.scandir(directory), key=lambda e: e.name)
    except OSError:
        return ""
    for entry in entries:
        try:
            if entry.is_dir():
                if depth > 0:
                    parts.append(entry.name + "/["
                                 + _dir_stat_sig(Path(entry.path), depth - 1)
                                 + "]")
                continue
            st = entry.stat()
            parts.append(f"{entry.name}:{st.st_mtime_ns}:{st.st_size}:{st.st_ino}:{st.st_ctime_ns}")
        except OSError:
            continue
    return "|".join(parts)


def _fp_safe(fn) -> str:
    """One fingerprint contributor as text. A contributor that RAISES yields a
    unique token instead of a constant, so the fingerprint misses rather than
    freezing on a value it could not read — a cache key may not fail a
    request."""
    import uuid
    try:
        return str(fn())
    except Exception:   # noqa: BLE001
        return "?" + uuid.uuid4().hex


def _fingerprint_parts(location: Dict[str, Any], location_id: str) -> List[str]:
    """Every input of :func:`scene_fingerprint` EXCEPT the props — the part
    the library-wide and the per-location variants share."""
    import json

    def _terrain() -> str:
        from app.models.terrain import terrain_sig
        return terrain_sig()

    def _relief() -> str:
        from app.core.heightfield import current_sig
        return current_sig()

    def _surface_library() -> str:
        from app.core.surface_textures import library_kinds
        return ",".join(sorted(library_kinds()))

    def _place_types() -> str:
        from app.core.pose_catalog import get_groups
        return json.dumps(get_groups(), sort_keys=True, default=str)

    def _pack_actions() -> str:
        from app.core.prop_action_sources import signature
        return signature()

    def _models() -> str:
        from app.core.location_model3d import _model_dir, _owner_id
        owner = _owner_id(location_id) if location_id else ""
        return _dir_stat_sig(_model_dir(owner)) + token(PLACE, owner) if owner else ""

    def _storage() -> str:
        # The world this answer belongs to: two worlds may hold a location of
        # the same id, and their scenes are not the same scene.
        from app.core.paths import get_storage_dir
        return str(get_storage_dir())

    def _doors() -> str:
        from app.core.door_models import generation
        return f"{generation()}{token(DOORS)}"

    from app.core.model_texture_copies import DOORS, PLACE, token

    return [
        str(SCENE_RECIPE_VERSION),
        json.dumps(season_token()),
        _fp_safe(_storage),
        _fp_safe(lambda: json.dumps(location, sort_keys=True, default=str)),
        _fp_safe(_terrain),
        _fp_safe(_relief),
        _fp_safe(_surface_library),
        _fp_safe(_place_types),
        _fp_safe(_pack_actions),
        _fp_safe(_models),
        _fp_safe(_doors),
    ]


def _hash_parts(parts: List[str], props_part: str) -> str:
    import hashlib
    return hashlib.md5("\u0000".join([*parts, props_part]).encode()).hexdigest()


def scene_fingerprint(location: Dict[str, Any], location_id: str) -> str:
    """Hash over every INPUT :func:`compose_scene` reads for ONE location,
    with the props taken as the WHOLE library — the fallback of
    :func:`narrowed_fingerprint` (and so of :func:`scene_etag` and of the
    server-side composers ``places._compose``/``room_stand.room_geometry``)
    before a compose has recorded which props it reads.

    It is deliberately a SUPERSET: an input that is only sometimes read (a
    prop the location does not place, a terrain area nowhere near it) still
    moves this hash, which costs a needless recompose and never a stale scene.
    The inputs, and how a change in each is noticed:

    ``code_version``
        :data:`SCENE_RECIPE_VERSION` — the payload is a function of the code
        as much as of the data, exactly as in :func:`_signature`.
    ``storage``
        the active world's storage root — two worlds may hold a location of
        the same id, and their scenes are not the same scene.
    ``season``
        :func:`season_token` — a season swaps prop variants and surface
        textures without touching a stored value.
    ``location``
        the location record itself, as canonical JSON: ``map3d`` (boundary,
        outline, rotation, storeys, stairs, relief dials), every room with its
        layout (placements, openings, markers), ``terrain`` and
        ``default_door_prop_id``. The route holds it already, so this costs a
        dump, not a read — and it is per location, unlike the global write
        counter in ``models.world``.
    ``terrain``
        ``models.terrain.terrain_sig()`` — the painted areas plus the
        EFFECTIVE type catalog, which is what ``_painted_waters`` and
        ``_floor_plan`` (``terrain_layers.floor_kind_of``) read.
    ``relief``
        ``heightfield.current_sig()`` — the world height field behind
        ``heightfield.water_areas``. A dict lookup while the field is warm.
    ``surfaces``
        ``surface_textures.library_kinds()`` — the ground kind a location's
        ``terrain`` resolves to moves when the library gains or loses it.
    ``places``
        ``pose_catalog.get_groups()`` — the place types ``_markers``
        classifies against; an unknown group drops its marker.
    ``props``
        :func:`prop_lib_token` — one stat per file in ``<storage>/props/<id>/``
        of EVERY prop: sidecars, meshes, their tier files and their baked
        lattices all live flat in that one directory per prop. Props have no
        signature of their own. :func:`narrowed_fingerprint` narrows this
        to the props the location's last compose really read.
    ``pack actions``
        ``prop_action_sources.signature()`` — package actions bind to markers
        without a sidecar write (plan-pack-prop-actions.md).
    ``door_models``
        ``door_models.generation()`` changes after a background door build,
        so a completed model replaces the flat leaf on the next poll.
    ``model_texture_copies.token()``
        in the entries of the props, the models and the doors: a published
        texture copy is another address for the same stored file.
    ``models``
        the same, for ``<storage>/locations/<owner>/model3d/``: the building
        and room meshes, their sidecars (orientation fix, ``width_m``,
        ``walk_y``, offsets) and their baked lattices — i.e. everything
        :func:`scene_inputs` would read.

    A contributor that RAISES yields a unique token instead of a constant, so
    the fingerprint misses rather than freezing on a value it could not read.
    """
    return _hash_parts(_fingerprint_parts(location, location_id),
                       "lib:" + _fp_safe(prop_lib_token))


# ── The props a scene really read (2026-11-07) ──────────────────────────
#
# MEASURED. The library-wide prop token made the scene poll's ETag move for
# every location whenever ANY prop directory was written: generating five new
# props (source image + sidecar, placed nowhere) during a 6-minute window sent
# 93 full answers to one browser for 18 locations whose payloads had not
# changed, each a full recompose. ``scripts/smoke_scene_fingerprint_churn.py``
# measures it on a seeded world.
#
# WHAT REPLACES IT. While :func:`scene_and_etag` composes, ``props`` records
# the id of every prop whose directory the composer resolves
# (``props.recording_reads`` — every per-prop file lives in that directory,
# and :func:`props._prop_dir` is the one door to it). The ETag then hashes
# those directories only, plus the read set itself.
#
# WHY THAT IS EXACT, NOT HOPEFUL. The composer is deterministic: with the same
# non-prop inputs and the same content in the props it reads, it reads the same
# props again and yields the same payload. An ETag that matches therefore says
# "same non-prop inputs, same read set, same stats of every prop in it" — the
# payload it was issued for is the payload a compose would produce now. A read
# set that is out of date (the location was edited since) cannot produce a
# false match: the location record is part of the hash, and any compose under
# the new record replaces the read set. A library LISTING during a compose
# records ``props.ALL_PROPS`` and falls back to the library-wide token.
#
# THE KEY IS CAPTURED BEFORE THE READS. A miss stats the whole library BEFORE
# it composes and builds the stored key from that snapshot, restricted to what
# the compose read — a prop written while the compose runs leaves the stored
# key on its OLD stats, so the next poll recomposes instead of keeping a
# payload that mixes the two.
#
# CACHES ON THE COMPOSE PATH (traced 2026-11-07: every app function a warm
# compose of the demo world calls). A cache that answers a hit WITHOUT
# resolving the prop's directory would hide a read. Per cache:
#   * ``model_water._load_cache``, ``model_surface._load_cache``,
#     ``glb_delivery._hashes`` — keyed by a file PATH plus its stat; the path
#     comes from ``props.model_path``/``surface_for``/``model_version``, i.e.
#     through ``_prop_dir`` on every call, hit or miss (or from the location's
#     model dir, a fingerprint input of its own).
#   * ``ModelGallery._sel`` — per instance; ``props.model_gallery`` builds a
#     new one per call, through ``_prop_dir``.
#   * ``props._bbox_failed`` — a retry guard keyed by (prop, model mtime);
#     reaching the mtime resolves the directory.
#   * ``models.terrain._sig_cache`` (and ``world_props._payload_cache`` behind
#     ``prop_boxes``) — the ONE cache that hides prop reads on a hit. Its
#     value ``terrain_sig()`` is a fingerprint input, its key holds
#     ``prop_lib_token()`` (any prop write moves it), and the payload sees
#     those props only through that value — so ``_signature`` reads it under
#     ``props.not_recording`` and the read set does not depend on whether the
#     cache was warm.
#   * ``prop_action_sources._validated`` (fingerprint input ``pack
#     actions``), ``terrain_types`` / ``surface_textures`` / ``pose_catalog``
#     caches — no prop data.
# ``scripts/smoke_scene_fingerprint_churn.py`` [5]/[6] measures cold == warm
# for every location and the end-to-end cases.
#
# EVERY SERVER-SIDE COMPOSER records its OWN read set. ``places._compose`` and
# ``room_stand.room_geometry`` compose on their own (``read_only``, a room
# recipe instead of a whole scene), so they cannot borrow the scene path's
# set: a prop their compose reads first would not be in it. Each runs its
# compose through :func:`compose_recorded` and checks a hit with
# :func:`narrowed_fingerprint` over the set it recorded — the same two halves
# the scene path uses, so all three caches follow one rule.

_scene_reads_lock = threading.Lock()
_scene_reads: Dict[Tuple[str, str], FrozenSet[str]] = {}


def _reads_key(location_id: str) -> Tuple[str, str]:
    from app.core.paths import get_storage_dir
    return (str(get_storage_dir()), location_id)


def _remembered_reads(location_id: str) -> Optional[FrozenSet[str]]:
    try:
        key = _reads_key(location_id)
    except Exception:   # noqa: BLE001 — no world, nothing remembered
        return None
    with _scene_reads_lock:
        return _scene_reads.get(key)


def _prop_dir_sig(prop_id: str) -> str:
    """The stat signature of ONE prop directory — exactly the entry the
    library walk of :func:`prop_lib_token` gives it (its own files, no
    subdirectories) and its delivered texture copies; ``""`` for a prop
    that has no directory."""
    from app.core.model_texture_copies import PROP, token
    from app.core.props import _props_dir
    sig = _dir_stat_sig(_props_dir() / prop_id)
    return sig and sig + token(PROP, prop_id)


def _library_prop_sigs() -> Dict[str, str]:
    """:func:`_prop_dir_sig` of every directory in the library, read in one
    walk — the snapshot a miss takes before it composes."""
    from app.core.props import _props_dir
    out: Dict[str, str] = {}
    try:
        entries = list(os.scandir(_props_dir()))
    except OSError:
        return out
    for entry in entries:
        try:
            if entry.is_dir():
                out[entry.name] = _prop_dir_sig(entry.name)
        except OSError:
            continue
    return out


def _reads_part(reads: FrozenSet[str], sigs: Dict[str, str],
                lib_token: str) -> str:
    """The props contribution of a read set: the read ids with their
    directory stats, or the library token when the library itself was
    listed."""
    import json
    from app.core.props import ALL_PROPS
    if ALL_PROPS in reads:
        return "lib:" + lib_token
    return "set:" + json.dumps([[pid, sigs.get(pid, "")] for pid in sorted(reads)])


def scene_etag(location: Dict[str, Any], location_id: str) -> str:
    """The ETag of ``GET /play/locations/{id}/scene`` — :func:`scene_fingerprint`
    with the props narrowed to the ones this location's last compose read
    (see the block above). Before the first compose of a location in this
    process it IS :func:`scene_fingerprint`, which can only cause one
    needless recompose, never a stale answer."""
    reads = _remembered_reads(location_id) if location_id else None
    return narrowed_fingerprint(location, location_id, reads)


def narrowed_fingerprint(location: Dict[str, Any], location_id: str,
                         reads: Optional[FrozenSet[str]]) -> str:
    """:func:`scene_fingerprint` with the props narrowed to ``reads`` — the
    read set a compose of this location recorded (:func:`compose_recorded`).

    ``None`` (nothing recorded yet) and a set holding ``props.ALL_PROPS`` (the
    compose listed the library) fall back to the library-wide token. For the
    same inputs this equals the key :func:`compose_recorded` returned, so a
    cache compares the two to decide a hit."""
    from app.core.props import ALL_PROPS
    if reads is None or ALL_PROPS in reads:
        return scene_fingerprint(location, location_id)
    props_part = _fp_safe(lambda: _reads_part(
        reads, {pid: _prop_dir_sig(pid) for pid in reads}, ""))
    return _hash_parts(_fingerprint_parts(location, location_id), props_part)


_T = TypeVar("_T")


def compose_recorded(location: Dict[str, Any], location_id: str,
                     compose: Callable[[], _T]) -> Tuple[_T, FrozenSet[str], str]:
    """Run ``compose`` while recording the props it reads:
    ``(result, read set, key)``.

    The key is captured BEFORE the first read (the non-prop inputs and a stat
    snapshot of the whole library), then restricted to the read set — a prop
    written while ``compose`` runs leaves the key on its OLD stats, so the
    next :func:`narrowed_fingerprint` differs and the caller composes again
    instead of keeping a result that mixes the two."""
    from app.core.props import recording_reads
    parts = _fingerprint_parts(location, location_id)
    lib_token = _fp_safe(prop_lib_token)
    sigs = _library_prop_sigs()
    with recording_reads() as seen:
        result = compose()
    reads = frozenset(seen)
    return result, reads, _hash_parts(parts, _reads_part(reads, sigs, lib_token))


def replay_reads(reads: Iterable[str]) -> None:
    """Note a cached result's read set in an enclosing ``recording_reads``
    block: a cache hit resolves no prop directory, and an outer recorder must
    still see the props the cached result stands for."""
    from app.core.props import _note_read
    for pid in reads:
        _note_read(pid)


def invalidate_scene_cache(location_id: str = "") -> None:
    """Drop one location's cached scene, or all of them.

    Nothing in the server needs to call this — the fingerprint notices every
    input by itself — but a test that rewrites storage under the same
    nanosecond wants a clean slate. The remembered read sets go with it.
    """
    with _scene_cache_lock:
        if location_id:
            _scene_cache.pop(location_id, None)
        else:
            _scene_cache.clear()
    with _scene_reads_lock:
        if location_id:
            for key in [k for k in _scene_reads if k[1] == location_id]:
                del _scene_reads[key]
        else:
            _scene_reads.clear()


def _compose_stored(location: Dict[str, Any],
                    location_id: str) -> Optional[Dict[str, Any]]:
    """The composition of a STORED location, ``None`` when there is nothing to
    compose (no room with a layout, no building outline, no building model)."""
    from app.core.surface_textures import library_kinds
    plan_width_m, building_meta, room_metas = scene_inputs(location,
                                                           location_id)
    map3d = location.get("map3d") or {}
    has_layout = any(isinstance(r, dict) and r.get("layout")
                     for r in location.get("rooms") or [])
    if not has_layout and len(map3d.get("outline") or []) < 3 \
            and not building_meta:
        return None
    return compose_scene(location, plan_width_m=plan_width_m,
                         building_meta=building_meta,
                         room_metas=room_metas,
                         surface_kinds=library_kinds())


def compose_uncached(location: Dict[str, Any], location_id: str,
                     ) -> Tuple[Optional[Dict[str, Any]], str]:
    """Compose a stored location's scene without touching ``_scene_cache``.

    Records the read set in ``_scene_reads`` (just like :func:`scene_and_etag`)
    so subsequent :func:`scene_etag` calls cover the same dependencies, and
    returns ``(payload, key)``. Intended for bulk callers (e.g.
    ``worldmap_payload._build_location_block``) that only extract lightweight derived
    data and must not evict the 32-slot ``_scene_cache`` LRU.
    """
    if not location_id:
        return _compose_stored(location, location_id), ""
    payload, reads, key = compose_recorded(
        location, location_id, lambda: _compose_stored(location, location_id))
    try:
        reads_key = _reads_key(location_id)
    except Exception:   # noqa: BLE001 — no world: nothing to remember
        reads_key = None
    if reads_key is not None:
        with _scene_reads_lock:
            _scene_reads[reads_key] = reads
    return payload, key


def scene_and_etag(location: Dict[str, Any], location_id: str, etag: str = "",
                   ) -> Tuple[Optional[Dict[str, Any]], str]:
    """The composed scene of ONE STORED location plus the ETag it is valid
    under — out of the cache whenever no input moved; ``(None, etag)`` when
    there is nothing to compose.

    ``None`` is the route's 404 (the legacy auto-grid case): no room with a
    layout, no building outline and no building model. It is decided on the
    very inputs the fingerprint covers, so a cache hit is a hit on that
    decision too.

    ``etag`` is :func:`scene_etag` when the caller has already computed it —
    the route does, because it answers ``304`` from it before it ever asks for
    a payload. After a compose the returned ETag is the key the payload was
    stored under, which can differ from the one passed in: the first compose
    of a location learns its read set.

    The payload is SHARED, not copied: every caller serializes it and none of
    them writes to it. A caller that wants to change the scene has to compose
    its own (:func:`compose_scene` is unchanged and uncached).
    """
    # A location without an id is not a STORED location: nothing about it can
    # be fingerprinted, and one cache slot under "" would answer for every
    # such caller. It composes and is handed out, never cached.
    if not location_id:
        return _compose_stored(location, location_id), etag
    etag = etag or scene_etag(location, location_id)
    with _scene_cache_lock:
        hit = _scene_cache.get(location_id)
        if hit and hit[0] == etag:
            _scene_cache.move_to_end(location_id)
            return hit[1], etag
    payload, reads, key = compose_recorded(
        location, location_id, lambda: _compose_stored(location, location_id))
    try:
        reads_key = _reads_key(location_id)
    except Exception:   # noqa: BLE001 — no world: nothing to remember
        reads_key = None
    if reads_key is not None:
        with _scene_reads_lock:
            _scene_reads[reads_key] = reads
    if payload is not None:
        with _scene_cache_lock:
            _scene_cache[location_id] = (key, payload)
            _scene_cache.move_to_end(location_id)
            while len(_scene_cache) > SCENE_CACHE_MAX:
                _scene_cache.popitem(last=False)
    return payload, key


def scene_for_location(location: Dict[str, Any], location_id: str,
                       fingerprint: str = "") -> Optional[Dict[str, Any]]:
    """:func:`scene_and_etag` without the ETag — the composed scene of ONE
    STORED location, out of the cache whenever no input moved, ``None`` when
    there is nothing to compose. ``fingerprint`` is a :func:`scene_etag` the
    caller already holds."""
    return scene_and_etag(location, location_id, fingerprint)[0]
