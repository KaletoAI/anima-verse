"""The world heightfield — rastering the authored areas and sampling them.

THE GROUND OF THE OPEN WORLD (E8 task 2). Task 1 gave the rules a height to
ask about, but only inside a detail scene: outside every footprint the world
was still the flat v1 plate. This module is what makes ``ground_y(x, z)``
answer something, and it is the ONLY place a world height is computed.

Three steps, deliberately separate:

1. **Authoring** lives next door (``app/models/heightfield.py``): polygons
   with a ``height_m`` and a ``falloff_m``. Nobody edits a grid.
2. **Rastering** (:func:`rasterize`) turns those areas into a regular grid of
   support points. It is a pure function of the areas and the step — same
   areas, same grid, every time and on every machine.
3. **Sampling** (:func:`sample_height`) reads a height between the support
   points, BILINEARLY. It is the twin of the shared client sampler
   ``packages/scene-render/src/worldHeight.ts`` (``sampleWorldHeight``), and
   the two are checked against the same hand-derived table
   (``scripts/smoke_heightfield.py`` / the browser scene's deleted ``smoke_world_height.mjs``).

**THE LATTICE IS ANCHORED AT THE WORLD ORIGIN**, never at ``world_bounds``.
Every grid point sits on a multiple of ``step_m`` counted from (0, 0), so
painting a new area at the far edge of the world grows the grid without moving
a single existing sample point. A grid derived from the current extent would
shift every height in the world whenever someone painted at its border — the
one failure mode that cannot be seen in a screenshot and ruins every stored
comparison (inventory finding 5).

**h_final IS A PURE PER-POINT FUNCTION** (plan-ein-boden.md § G1, E1). Every
step of the bake is evaluated at ONE (x, z) with parameters measured in
METRES; not a single one measures in "grid cells". :class:`HeightModel` holds
the whole authored world and answers :meth:`HeightModel.final` for any real
point, and every raster in this module is nothing but that function sampled on
a lattice::

    areas (strongest deflection)      the authored height polygons, |max| rule
      → micro-relief (ADDITIVE)       the painted kinds' own small hills,
                                      up to and including the waterline
      → STAMPS: water carve           every water polygon sinks its bed
      → STAMPS: location plateaus     every BUILT location stamps its plot

That is the whole point of the rewrite. The old bake had two steps that
measured in cells — the micro-relief's edge rule asked about the four GRID
NEIGHBOURS, the plateau ramp was ONE GRID CELL wide — so the same world came
out 2 m-ramped on a tile and 32 m-ramped on a coarsened overview: the
documented "two landscapes" bug (measured max 1.104 m apart at the same world
point). With every parameter in metres, ANY lattice — the 2 m tile, the
overview, any mip level — evaluates the same function and the answers agree at
shared lattice points BY CONSTRUCTION, not by luck.

**THE STAMPS.** Two of them, in this order:

* **Water carve** (§ A16.3): a painted area of a WATER kind carries a mirror
  PROFILE (:class:`WaterProfile`), a ``water_depth_m`` and a ``shore_ramp_m``.
  Inside the polygon the ground is pushed down to at most
  ``water_level_at(x, z) − depth_profile(d)``, where the depth profile
  smoothsteps from 0 at the rim to the full depth ``shore_ramp_m`` inside.
  Since W1 the mirror is LOCAL, and since W4a its axis is a POLYLINE: a lake is
  one knot and one constant (the lake of every round before), a river drawn with
  the line tool a knot every :data:`WATER_AXIS_STEP_M` along that line (W5b —
  the clicks are knots too, but they no longer decide where the mirror is
  allowed to bend), and the level interpolates along the line — through every
  bend, not across the chord of it. The invariant
  that buys — deeper than the shore ramp the ground is at least ``ε`` below the
  mirror AT THAT POINT, in EVERY raster — is what makes "distant terrain pokes
  through the water" impossible in the data instead of impossible in a shader.
  THE SHORE IS NO LONGER SHAPED FROM OUTSIDE (v8, Wasser v2 K-A E6). Two
  stamps used to guard the rim — a relief fade that flattened a 16 m collar
  around every water and a bank clamp that held the ground outside the outline
  a lip above the mirror — and both existed against ONE symptom: ground drawn
  above its own mirror at the rim, because the mirror was a separate mesh and
  the land beside it was not. Under K-A the land IS the mirror: the terrain
  vertex is lifted to ``max(h, w_level)`` wherever the water raster has a
  value (E3), so ground above the mirror cannot be drawn at all, and the
  guarantee moved from the bake into the renderer where it is constructive
  instead of measured (§ G4). What the bake gives back is a shore that may
  have relief on it again and a bank that may dip under the mirror — the
  ground beside a river is authored ground, not the water's apron.
* **Location plateaus** (§ G5): every location that draws a BUILT floor
  stamps its plot flat. Not a flag any more —
  ``models.heightfield.placed_footprints`` hands out every location with a
  drawn building outline or a closed room, and nothing else. The target height
  is the MEDIAN of the natural heights under the footprint (robust: one spike
  under a corner no longer decides where the house stands), and the ramp is a
  smoothstep of ``w = clamp(0.5·√(area/π), 2, 8)`` metres OUTSIDE the outline,
  widened where the rim step would otherwise be steeper than 35°.

**THE RULES READ TILES, THE DISTANCE READS THE OVERVIEW** (v2, decision
2026-08-14). One grid for the whole world cannot be both: the point budget
(:data:`MAX_POINTS`) coarsens it as soon as somebody paints far out, and at a
32 m step the ground a walker is judged against would be a landscape nobody
authored. So there are two rasters of the same landscape:

* the OVERVIEW — :func:`rasterize` / :func:`get_field`, one grid over
  everything, coarsened when it must be. It is a PICTURE for the distant view
  and nothing else reads it any more.
* the TILES — :func:`rasterize_tile`, a 256 m square of the world at the
  always-fine :data:`TILE_STEP_M`, computed on demand and cached per
  process. :func:`world_height`, i.e. every rule that asks what the ground
  does, samples THOSE.

Since E1 the two are the same function at two densities, and the overview is
no longer "a slightly different landscape": at any step the coarse grid is a
SUBSAMPLE of the fine one, so every shared point carries the identical number.
A tile is only rastered where there is something to raster: :func:`tile_index`
lists the tiles any authored box reaches into, and a point outside every one of
them is the flat world, answered without touching a grid.

**THE PYRAMID** (§ G2): a tile also knows its own ``min``/``max`` and, per mip
level (4/8/16/32/64 m), the largest vertical error a renderer makes by drawing
that level instead of the 2 m base (:func:`tile_stats`). Because the mip
lattices are SUBSETS of the base lattice — purity again — the error needs no
second evaluation of anything; it is arithmetic on the tile that already
exists.
"""

import functools
import math
import threading
from collections import OrderedDict
from typing import (Any, Dict, List, NamedTuple, Optional, Sequence, Tuple)

from app.core.log import get_logger

logger = get_logger("heightfield")

#: Code version of the bake, mixed into ``models.heightfield.height_sig`` as
#: ``code_version``. Bump whenever the code that derives this payload changes
#: its output for unchanged data — a changed carve, ramp or relief rule leaves
#: every authored area untouched, so without this the signature stands still
#: and every client and every stored raster keeps the ground of the old code.
#: It lives HERE, next to the bake it describes, and not next to the signature
#: it feeds: whoever changes ``h_final`` is reading this file.
#:
#: v2 (2026-08-23): the micro-relief reads the painted AREA's own two numbers
#: instead of its KIND's. Every authored byte of an existing world can stay
#: exactly where it is and the ground still comes out differently, which is
#: precisely the case this counter exists for.
#:
#: v3 (2026-08-24, W5b): a drawn river's flow axis is SAMPLED along the line
#: (:data:`WATER_AXIS_STEP_M`) instead of only at the clicked points, so its
#: mirror follows the ground it runs over and its carve stops digging a canyon
#: on the way to a cliff. Same stroke, same clicks, different bed — the counter
#: is what makes every client refetch and every stored raster rebuild.
#:
#: v4 to v6 (2026-08-24) were the two SHORE GUARDS — the bank clamp (the ground
#: outside a water polygon held a lip above the mirror) and the relief fade (no
#: micro-relief within a 16 m collar of any waterline). Both are gone again in
#: v8; what they were for is the entry below.
#:
#: v7 (2026-08-24, Wasser v2 K-A E1): THE TILE CARRIES A SECOND FIELD. Beside
#: ``heights`` a tile now bakes the WATER RASTER — per lattice point the local
#: mirror (:func:`water_level_at` of the topmost water covering it) and the
#: flow vector, dilated :data:`WATER_RASTER_DILATION_STEPS` steps past every
#: outline (:meth:`HeightModel.water_raster`). ``h_final`` does NOT move: the
#: mirror was always an input of the carve and is now shipped as well, not
#: computed differently. The counter still has to turn, because the tile
#: PAYLOAD is a function of the code and a client holding a v6 tile has no
#: water field at all — and because the signature is the one thing that makes
#: a running world refetch.
#:
#: v8 (2026-08-24, Wasser v2 K-A E6): THE SHORE GUARDS ARE RETIRED — the relief
#: fade (v5/v6) and the bank clamp (v4) are deleted, whole. Both were written
#: against ONE symptom of the mesh era: a mirror drawn as its own surface, with
#: ground beside and under it that knew nothing about it, so any land above the
#: mirror at the rim was a hole in the water and any land below it was water
#: standing in the air. E3 answered both in the renderer instead: the terrain
#: vertex is LIFTED to ``max(h, w_level)`` wherever the water raster has a
#: value, so ground above the mirror is not drawable and ground below it is
#: bed. The rim half of § G4 is a statement about the vertex shader now, not
#: about ``h_final``, and the E2 subset-decimation argument carries it to every
#: drawn level. What comes back with the removal: micro-relief runs up to the
#: waterline again (the collar was a 16 m flattening nobody authored) and a
#: height area may undercut the mirror at the bank (the lift covers it). Not
#: one authored byte changes and every shore of every existing world comes out
#: different — precisely the case this counter exists for.
#:
#: v9 (2026-08-24, Wasser v2 K-A, findings F-A/F-C): THE WATER FIELD GAINS AN
#: ``sd`` CHANNEL, and its FLOW is smoothed at bake time. ``sd[j][i]`` is the
#: SIGNED distance to the authored outline of the very water ``level[j][i]``
#: comes from — positive inside, negative in the dilation ring, ``null`` on
#: exactly the texels ``level`` is null on. It exists because "does this pixel
#: stand inside the painted water" was, until here, a question the CLIENT tried
#: to answer out of the ground compositor's MATERIAL mask; under a lake with a
#: ``bed_kind`` the topmost painted kind there is the BED, so that mask answered
#: "not water" over the whole lake and the mirror faded out (finding F-A, "the
#: lake is only a sand surface"). The distance to the water's OWN outline is the
#: only field that answers it, and only the bake knows that outline.
#: ``flow_x``/``flow_z`` are additionally run through a separable box of
#: :data:`WATER_FLOW_BLUR_M` radius before they ship, which takes the
#: medial-axis TANGENT JUMP out of the shipped field (finding F-C, "the water
#: does not flow and is structured differently every few metres").
#: ``h_final`` does not move by a millimetre; the counter turns because the tile
#: PAYLOAD is a function of the code, and a v8 tile carries no ``sd`` at all.
#:
#: v10 (2026-08-25, finding F-A second half): THE WATER RASTER NAMES ITS KIND
#: PER TEXEL. v9 answered "is there water here" out of the water's own field but
#: still left "WHICH water is here" to the ground compositor's material mask —
#: the id PAIR of the topmost painted kind and the one under it. That pair is
#: not a statement about water at all: a river running through a forest area
#: painted over it, a lake with a ``bed_kind``, any z-order in which the water is
#: not the top layer, and the pixel picks a NON-water row of the renderer's look
#: table. It then draws with the wrong tint, the wrong ``flow_speed`` (a river
#: standing still, or drifting at a lake's dial) and the wrong opaque depth (the
#: rim transparency working in some spots and not in others — the user's
#: evidence of 2026-08-25). So the water block gains a per-tile palette
#: ``kinds`` — the kinds of the water areas the window really touches — and a
#: ``kind_idx`` grid of indices into it, the TOPMOST water's kind exactly as the
#: level and the ``sd`` are the topmost water's. ``h_final`` does not move; the
#: counter turns because a v9 tile carries no palette and the renderer has
#: nothing to index its look table by.
#:
#: v11 (2026-10-02, bug "Wasser über Land"): THE TOPMOST PAINTED AREA DECIDES
#: WHETHER A POINT IS WET. A land area painted over a water (later in z_order /
#: paint order, :func:`water_areas_covered`) now ENDS that water where it lies:
#: no carve, no raster texel, the height areas under it act normally, and the
#: waterline it draws is a shore like a lake's rim (bed ramp, ``sd`` = 0 on its
#: edge, dilation ring with negative ``sd``). Until here the carve and the raster
#: looked at water polygons alone, so a sea painted under a whole island drowned
#: it — while ``kind_at``, the layer mask and the client's ``typeAt`` already
#: called the same ground dry. A water with no land over it takes the old code
#: path untouched, so worlds that never paint land over water bake the same
#: numbers; the counter turns because those that do get a different ``h_final``.
#:
#: v12 (2026-12-17, terrain look stage 2 — terrain shape): A HEIGHT AREA MAY
#: AUTHOR A SHAPE and a painted area MORE THAN ONE RELIEF OCTAVE. ``meta.shape``
#: "hill" smoothsteps the ramp, "mountain" multiplies a smoothstepped ramp by a
#: ridged multi-octave field (:func:`ridge_field`); ``meta.relief_octaves`` 2..4
#: adds halved waves to the micro-relief (:func:`micro_relief_at`). Every default
#: is the old rule, so a world that authors none of the new keys bakes the very
#: same numbers; the counter turns because the payload-producing code changed
#: and :func:`relief_params` grew a fourth number that ``relief_basis`` hashes.
HEIGHT_BAKE_VERSION = 12

#: Distance between two support points, in metres. Four metres is the scale of
#: the thing being described: a hill is tens of metres wide, and a walker
#: crosses one cell in a bit over a second. It travels WITH the dataset (the
#: ``world_heightfield`` row) so a stored grid always says what it is, rather
#: than being read back against whatever the constant happens to be later.
DEFAULT_STEP_M = 4.0

#: Distance between two support points INSIDE A TILE, in metres — HALF the
#: overview's step (decision 2026-08-14). The tiles are the ground every rule
#: reads (:func:`world_height`), so this, not :data:`DEFAULT_STEP_M`, is the
#: finest the world ever gets and the Nyquist limit an authored relief wave is
#: clamped against (``models.terrain.RELIEF_WAVE_MIN_M`` = 2 × this). Two metres
#: is what makes a 4 m wave authorable at all: at a 4 m step the editor had to
#: clamp anything below 8 m away, and a meadow whose swells are a walker's
#: stride wide could not be described.
#:
#: THE OVERVIEW STAYS AT :data:`DEFAULT_STEP_M`. It is a picture for the
#: distance and nothing reads it any more, so quartering its payload would buy
#: nobody anything. The two lattices stay congruent because 4 is a multiple of
#: 2 — every overview support point IS a tile support point — but they are no
#: longer the same raster: the one-cell ramp of a plateau and the neighbour
#: test of the relief edge rule both measure in the step of the grid they run
#: on, so the two answers part company exactly there (§ A16.3).
TILE_STEP_M = 2.0

#: Support points a grid may have in total. Past this the raster is built at a
#: COARSER step (doubled until it fits) instead of being cut off: a world twice
#: as wide should get a coarser relief, not a relief that stops halfway. The
#: cap is a payload budget as much as a compute one — every client fetches the
#: whole grid.
MAX_POINTS = 120_000

#: How far the micro-relief's EDGE RULE looks for flat ground, in metres
#: (E1, plan-ein-boden.md § G1). The rule itself is unchanged (2026-08-13,
#: § A16.2): a dip is cut off where the relief-carrying region ends, so a bumpy
#: meadow may run OUT over its border but must never pull the flat neighbour
#: down with it. What changed is the ruler. It used to ask about the four GRID
#: neighbours, which is 2 m on a tile and up to 32 m on a coarsened overview —
#: two different rules, hence two different landscapes at the same world point.
#: Now it asks at a fixed METRE offset and every raster gets the same answer.
#: The value is :data:`TILE_STEP_M`, so the tiles — the ground every rule reads
#: — keep exactly the heights they had.
RELIEF_EDGE_PROBE_M = 2.0

#: The plateau ramp of a built location, in metres (§ G5). Width is
#: :data:`PLATEAU_RAMP_FACTOR` · √(area/π) — half the radius of the circle of
#: the same area, i.e. a big plot gets a long ramp and a hut a short one —
#: clamped into [2, 8]. Below 2 m a ramp is not a ramp but the cliff the old
#: one-cell ring built; past 8 m it starts eating the landscape around the
#: place. It is measured OUTSIDE the outline, so the plot itself is exactly
#: flat right up to its own edge.
PLATEAU_RAMP_FACTOR = 0.5
PLATEAU_RAMP_MIN_M = 2.0
PLATEAU_RAMP_MAX_M = 8.0

#: Steepest a plateau ramp may be AT ITS STEEPEST METRE, in degrees. Where the
#: ramp would exceed it the width is WIDENED until it does not — a place on a
#: hillside gets a long ramp rather than a wall nobody can walk up.
#:
#: A smoothstep peaks at 1.5× its own mean gradient, so the widening carries
#: that factor (:data:`SMOOTHSTEP_PEAK`): ``w ≥ 1.5·Δ/tan(35°)``. Capping the
#: MEAN instead (the first cut of this wave) left a steepest metre of
#: atan(1.5·tan 35°) = 46.4° — above the walking gate's 40°, so the ramp of a
#: hillside plot was still unwalkable at its steepest point. With the peak
#: capped at 35° every plateau rim is walkable by construction
#: (measured in ``scripts/smoke_slope_gate.py``).
PLATEAU_MAX_SLOPE_DEG = 35.0

#: Peak-to-mean gradient ratio of the smoothstep ramp (max of 6t(1−t) is 1.5).
SMOOTHSTEP_PEAK = 1.5

#: The water stamp's defaults and clamps, in metres (§ G4). ``water_depth_m``
#: is how far the bed lies under the mirror once the shore ramp is done;
#: ``shore_ramp_m`` is how far inside the rim that full depth is reached (0 =
#: a step, legal for a basin). The lower depth clamp is what still reads as
#: water rather than as a wet floor; the upper one is a lake, not an ocean
#: trench.
WATER_DEPTH_DEFAULT_M = 2.0
WATER_DEPTH_MIN_M = 0.2
WATER_DEPTH_MAX_M = 20.0
WATER_SHORE_RAMP_DEFAULT_M = 3.0
WATER_SHORE_RAMP_MIN_M = 0.0
WATER_SHORE_RAMP_MAX_M = 20.0

#: How far the WATER RASTER is written PAST the outline it belongs to, in
#: lattice steps (Wasser v2 K-A E1, recherche-wasser-v2.md § 3.8/§ 6).
#:
#: A field that is only valid INSIDE a mask must not be read bilinearly at its
#: rim: the filter mixes valid texels with invalid ones. The standard
#: counter-measure is DILATION — the values are written outward before the
#: texture is used — and for this raster it is a construction rule, not a
#: residual risk: without it the shore comes back as a filter artefact.
#:
#: TWO STEPS, AND THE NUMBER IS A DIAGONAL. Let P be any point INSIDE an
#: outline. A bilinear read at P mixes the four corners of the lattice cell P
#: falls in. If such a corner C lies outside the outline, then the segment
#: P→C crosses the outline at some Q, so
#:
#:     d(C, outline) <= |CQ| <= |CP| <= one cell diagonal = sqrt(2) steps
#:
#: i.e. **a corner of a wet sample's cell is at most 1.415 steps outside**.
#: One step of dilation does NOT cover that (a diagonal corner may sit 2.83 m
#: out at :data:`TILE_STEP_M`); two do, strictly. So every point inside every
#: water polygon reads four defined corners on the BASE lattice, and that is
#: the guarantee this constant states.
#:
#: THE GUARANTEE IS THE BASE LATTICE'S ALONE, deliberately. A client's mip
#: pyramid decimates the raster, so the ring is 2 texels wide on level 0, one
#: on level 1 and gone above it, while the same diagonal argument asks for
#: sqrt(2) TEXELS at every level — 46 base steps (92 m) at the 64 m level.
#: Painting a mirror 92 m into the land would make "the topmost water covering
#: this point" a statement about ground nobody would call a shore, for a level
#: at which a 6 m river has no support point of its own anyway. The coarse
#: shore is the fragment MASK's business (K-A E4), not the raster's.
WATER_RASTER_DILATION_STEPS = 2

#: The dilation above in METRES — what :meth:`HeightModel.water_at` measures
#: against the outline. It is tied to :data:`TILE_STEP_M` because the tiles are
#: the only lattice the water raster is ever baked on.
WATER_RASTER_DILATION_M = WATER_RASTER_DILATION_STEPS * TILE_STEP_M

#: RADIUS of the box that smooths the shipped FLOW field, in metres — and it is
#: :data:`WATER_RASTER_DILATION_M` on purpose, not a number of its own (v9,
#: finding F-C).
#:
#: THE DEFECT. ``water_flow_at`` reads the tangent at the NEAREST point of the
#: flow axis, and "nearest" flips across a MEDIAL AXIS: on the inside of a bend
#: a point a hair to one side projects onto one leg and a hair to the other side
#: onto another, so the arc coordinate — and with it the tangent — JUMPS. The
#: level jumps there too and that was measured (1,2951 m over ten centimetres on
#: the hairpin fixture, § A16.5 point 6, and no lattice resolves a jump). For
#: the LEVEL the jump is a metre of water and the fragment mask covers it; for
#: the TANGENT it is the frame the ripple is drawn in, so two neighbouring
#: lattice points hand the shader two very different frames and the surface
#: breaks into triangle-sized patches that move against each other. That is the
#: user's "the water does not flow and is structured differently every few
#: metres".
#:
#: WHY THE DILATION IS THE RIGHT RADIUS, and not a taste: the raster is written
#: exactly :data:`WATER_RASTER_DILATION_M` past every outline, so a box of THIS
#: radius around any point INSIDE an outline still lies wholly inside the
#: written footprint. The blur therefore never mixes an authored flow vector
#: with the (0, 0) of true dry ground — the vectors it averages are all the same
#: water's. One metre more and a river's own current would be diluted by the
#: nothing beyond its ring; one metre less buys less smoothing for no reason.
#: At :data:`TILE_STEP_M` = 2 m that is a radius of 2 texels, i.e. a 5 × 5 box
#: spanning 8 m.
#:
#: NOT RE-NORMALISED afterwards, deliberately: where two directions really do
#: disagree the average is SHORTER, and the length of the flow vector is the
#: speed factor the client reads (``twRipple``). A shortened vector is a graceful
#: slowdown exactly where the field is ambiguous, which is the honest picture of
#: a bend's inside; re-normalising would restore full speed to a direction
#: nobody can defend. The still-water floor (length < 1e-4) is far below
#: anything this average can produce out of unit tangents.
WATER_FLOW_BLUR_M = WATER_RASTER_DILATION_M

#: The blur radius in TEXELS is capped here, because it also sizes the sampling
#: MARGIN of every window and the cost of that margin is quadratic. Eight texels
#: is already a 17 × 17 box; only a lattice four times finer than the tile's
#: could ask for more, and no bake uses one.
_WATER_FLOW_BLUR_MAX_STEPS = 8

#: How far to either side of a KNOT the flow tangent is blended from the
#: incoming segment's to the outgoing one's, in metres of arc length, at the
#: most (:func:`water_flow_at`).
#:
#: THE SERVER IS THE SOURCE OF THIS SINCE K-A E1. The rule was written in
#: the browser scene's ``waterPlaneMath.waterFlowAt`` and evaluated per VERTEX
#: of the mirror mesh; the raster evaluates the same rule per lattice point, so
#: the number moves here with it. The window is ``min(half the incoming
#: segment, half the outgoing segment, this)``, which is what keeps two
#: neighbouring knots from fighting over the same stretch of line; the cap is
#: what that rule cannot supply on its own, because a flow axis has no
#: deflection spacing and two 400 m legs would otherwise turn the ripple over
#: 200 m of river and never show a straight stretch at all. Four metres is a
#: little over one figure's height and about the width of the seeded river.
WATER_FLOW_BLEND_MAX_M = 4.0

#: What a water KIND flows at when it declares no ``flow_speed``, in m/s — the
#: mirror of ``core.surface_textures._MATERIAL_RANGES['flow_speed']`` and of
#: ``@anima/scene-render`` ``WATER_FLOW_SPEED_DEFAULT_M_S``. 0.08 -> 0.15
#: (2026-08-23) -> 0.5 by user decision on 2026-08-25, which puts the FLOWING
#: default above a lake's still 0.25 m/s instead of under it.
WATER_FLOW_SPEED_DEFAULT_M_S = 0.5

#: The fastest a water may be dialled to, in m/s — the same ceiling the kind's
#: own dial has, so an AREA can ask for nothing a kind could not have asked for.
WATER_FLOW_SPEED_MAX_M_S = 2.0

#: The smallest factor a FLOWING water may carry, and it is a hard floor rather
#: than a rounding: the factor rides on the LENGTH of the flow vector and a
#: renderer reads a length under ``1e-4`` as STILL — which drifts FASTER (a
#: lake's own ``speed``). An authored 0 m/s must therefore not reach the raster
#: as a zero-length vector; floored here it is 0.5 mm/s on the default kind
#: (0.5 m/s * 1e-3), one 1.6 m wavelength in 3200 s — under an hour, where the
#: older 0.15 default took about three: a river standing still while keeping
#: every flowing trait "still" would drop.
WATER_FLOW_FACTOR_MIN = 1e-3

#: The mip levels a tile reports an error bound for, in metres (§ G2). Each is
#: a multiple of :data:`TILE_STEP_M` AND divides the tile edge, so the coarse
#: lattice is a SUBSET of the base lattice and the pyramid needs no second
#: evaluation of the height function.
MIP_LEVELS_M = (4.0, 8.0, 16.0, 32.0, 64.0)


# ── Sampling ────────────────────────────────────────────────────────────

def sample_height(field: Optional[Dict[str, Any]], x: float, z: float) -> float:
    """Height of the world ground at (x, z) in metres — bilinear.

    ``field`` is the payload shape: ``origin_x``/``origin_z`` (world metres of
    ``heights[0][0]``), ``step_m``, ``rows``/``cols`` and ``heights[j][i]``,
    the height at ``(origin_x + i·step, origin_z + j·step)``.

    Grid fraction, then cell and mix — the very formula every renderer samples
    the ground with (``@anima/scene-render`` ``sampleWorldHeight``)::

        fx = clamp((x − origin_x) / step, 0, cols − 1)
        i  = min(floor(fx), cols − 2),   tx = fx − i        (fz/j/tz likewise)
        north = h[j][i]·(1−tx) + h[j][i+1]·tx
        south = h[j+1][i]·(1−tx) + h[j+1][i+1]·tx
        h     = north·(1−tz) + south·tz

    OUTSIDE THE GRID the border value applies (the fraction is clamped), and
    that is not an approximation: :func:`rasterize` always lays a ring of
    points OUTSIDE every authored area, so the whole border is 0 and clamping
    means "the flat world". A field without at least 2 × 2 points carries no
    relief at all and answers 0.0.

    THE SHAPE IS TAKEN FROM THE ARRAY, not from ``rows``/``cols`` — those two
    are a description of the data and this function is on the walk-report path.
    A row shorter than the rest (a hand-edited row, a truncated write) must
    make a walker sample a slightly wrong height, never turn ``POST /play/pos``
    into a 500. The client sampler reads the array the same way.
    """
    if not field:
        return 0.0
    heights = field.get("heights") or []
    rows = len(heights)
    cols = len(heights[0]) if rows and isinstance(heights[0], list) else 0
    try:
        step = float(field.get("step_m") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if rows < 2 or cols < 2 or step <= 0:
        return 0.0
    fx = (float(x) - float(field.get("origin_x") or 0.0)) / step
    fz = (float(z) - float(field.get("origin_z") or 0.0)) / step
    fx = min(max(fx, 0.0), cols - 1.0)
    fz = min(max(fz, 0.0), rows - 1.0)
    i = min(int(math.floor(fx)), cols - 2)
    j = min(int(math.floor(fz)), rows - 2)
    tx = fx - i
    tz = fz - j

    def _at(row: Any, k: int) -> float:
        try:
            return float(row[k])
        except (TypeError, ValueError, IndexError, KeyError):
            return 0.0

    row_n = heights[j]
    row_s = heights[j + 1]
    north = _at(row_n, i) * (1.0 - tx) + _at(row_n, i + 1) * tx
    south = _at(row_s, i) * (1.0 - tx) + _at(row_s, i + 1) * tx
    return north * (1.0 - tz) + south * tz


# ── Rastering ───────────────────────────────────────────────────────────

def edge_distance(px: float, pz: float,
                  ring: Sequence[Sequence[float]]) -> float:
    """Shortest distance from (x, z) to the OUTLINE of a polygon, metres.

    The outline, not the interior: a point deep inside a large area is far from
    every edge, which is exactly what the ramp needs to know. Auto-closed, like
    every polygon in this world.
    """
    parsed = _ring(ring)
    if parsed is None:
        return 0.0
    return _ring_edge_distance(px, pz, parsed)


def area_height_at(area: Dict[str, Any], x: float, z: float) -> Optional[float]:
    """What ONE height area makes of the point, or None when it does not cover
    it.

    Inside the outline the ground stands at ``height_m``, ramping there
    linearly over the last ``falloff_m`` metres::

        h = height_m · min(1, distance_to_outline / falloff_m)

    so the area meets the world at 0 exactly ON its outline and needs no
    matching neighbour to look continuous. ``falloff_m`` 0 means no ramp: the
    full height right up to the edge, a wall — legal, and what the editor
    warns about when it is steeper than a walker can climb.

    The SHAPE (``meta.shape``, stage 2) bends that ramp — see
    :func:`area_shape` and :func:`_area_value`; an area without one is the
    linear plateau above, number for number.
    """
    ring = _ring(area.get("polygon"))
    if ring is None:
        return None
    return _area_value(ring, float(area.get("height_m") or 0.0),
                       float(area.get("falloff_m") or 0.0), x, z,
                       area_shape(area))


# ── The micro-relief of a terrain kind ──────────────────────────────────

def relief_seed(kind: str) -> int:
    """The noise seed of a terrain kind — a stable hash OF ITS NAME.

    THERE IS NO SEED FIELD, on purpose (decision 2026-08-13): a seed is a
    number nobody can author meaningfully, and a stored one would have to be
    carried through every catalog edit, every export and every world clone to
    keep the ground still. The name already identifies the kind, so the hills
    of "grass" are the hills of "grass" in every world, and renaming a kind is
    honestly a different ground.

    The formula is FNV-1a, 32 bit — three lines of integer arithmetic so a
    smoke run can re-derive any support point by hand (§ B5a)::

        h = 2166136261
        for each byte b of kind, UTF-8:
            h = ((h XOR b) · 16777619) mod 2**32

    Different kinds therefore get unrelated hill patterns, and two areas of the
    SAME kind continue each other seamlessly — the lattice is one world-wide
    field per kind, not a per-area one. THAT SURVIVED the move of the two
    numbers to the area (2026-08-23), and deliberately: the seed decides the
    PATTERN, the area decides how tall and how wide it is, so two neighbouring
    meadows of one kind and one amplitude still have no seam between them,
    while two of different amplitudes read as the same ground rolling more in
    one place than in the other.
    """
    h = 2166136261
    for byte in (kind or "").encode("utf-8"):
        h = ((h ^ byte) * 16777619) & 0xFFFFFFFF
    return h


def relief_params(kind: str, area: Any
                  ) -> Optional[Tuple[int, float, float, int]]:
    """``(seed, amplitude_m, wave_m, octaves)`` of one PAINTED AREA, or None.

    ``octaves`` (stage 2, 2026-12-17) is ``meta.relief_octaves`` clamped to
    1..:data:`RELIEF_OCTAVES_MAX` — absent or junk is 1, the single wave
    every world had before; :func:`micro_relief_at` says what the others add.

    THE TWO NUMBERS COME FROM THE AREA, THE SEED FROM ITS KIND (decision
    2026-08-23). Relief used to be a catalog field, which meant every meadow in
    a world was exactly as bumpy as every other one; it is authored per painted
    shape now (``models.terrain._sanitize_relief``), and this reads that. The
    SEED stays a hash of the kind name, so two areas of one kind that ask for
    the same hills still continue each other seamlessly — and two that ask for
    different amplitudes get the same pattern at two different heights, which
    is what "the same ground, rolling here and flat there" looks like.

    None means "this area is flat", and that is the answer for a missing key, a
    junk value, a non-finite one and an amplitude of 0 alike — the sanitizer
    already drops those keys on write, so this is the reader's half of the same
    rule and covers a row that never went through it.

    BOTH NUMBERS ARE CLAMPED HERE TOO, and the wave one matters: it is the
    Nyquist limit of the raster the RULES read (2 × :data:`TILE_STEP_M`), and a
    field that cannot carry its own wave would alias differently at every step
    size.
    """
    from app.models.terrain import (DEFAULT_RELIEF_WAVE_M,
                                    RELIEF_AMPLITUDE_MAX_M,
                                    RELIEF_AMPLITUDE_MIN_M, RELIEF_WAVE_MAX_M,
                                    RELIEF_WAVE_MIN_M)
    meta = area.get("meta") if isinstance(area, dict) else None
    if not isinstance(meta, dict):
        return None
    try:
        amp = float(meta.get("relief_amplitude_m") or 0.0)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(amp) or amp <= 0.0:
        return None
    amp = min(max(amp, RELIEF_AMPLITUDE_MIN_M), RELIEF_AMPLITUDE_MAX_M)
    try:
        wave = float(meta.get("relief_wave_m") or DEFAULT_RELIEF_WAVE_M)
    except (TypeError, ValueError, OverflowError):
        wave = DEFAULT_RELIEF_WAVE_M
    if not math.isfinite(wave) or wave <= 0.0:
        wave = DEFAULT_RELIEF_WAVE_M
    wave = min(max(wave, RELIEF_WAVE_MIN_M), RELIEF_WAVE_MAX_M)
    return (relief_seed(kind), round(amp, 2), round(wave, 2),
            relief_octaves(meta))


def relief_octaves(meta: Any) -> int:
    """``meta.relief_octaves`` as the reader takes it: an integer 1..
    :data:`RELIEF_OCTAVES_MAX`, and 1 for anything that says nothing (absent,
    junk, non-finite, fractional junk rounds). The sanitizer
    (``models.terrain._sanitize_relief``) already drops such keys; this is the
    reader's half of the same rule for a row that never went through it."""
    from app.models.terrain import RELIEF_OCTAVES_MAX
    raw = meta.get("relief_octaves") if isinstance(meta, dict) else None
    try:
        num = float(raw)
    except (TypeError, ValueError, OverflowError):
        return 1
    if not math.isfinite(num):
        return 1
    return int(min(max(round(num), 1), RELIEF_OCTAVES_MAX))


def lattice_noise(seed: int, u: int, v: int) -> float:
    """One lattice corner of the noise field, in [−1, 1).

    THE FORMULA OF THE OLD SCENE RELIEF, deliberately unchanged (its two
    spatial-hash primes are imported from ``scatter_curves`` rather than
    copied): one xorshift32 draw seeded with the spatial hash of the corner::

        rnd(u, v) = XorShift32((seed + u·73856093 + v·19349663) mod 2**32)
                    .next01() · 2 − 1

    Position-independent, so a corner keeps its height no matter in which
    order, how often or on which machine it is computed — that is what makes
    the whole world heightfield reproducible.

    NEGATIVE CORNERS ARE WELL DEFINED: ``& 0xFFFFFFFF`` reads Python's
    unbounded negative integer as its two's complement, so the corner west of
    the world origin is a corner like any other and not a mirror of the one
    east of it.
    """
    from app.core.scatter_curves import (TERRAIN_HASH_I, TERRAIN_HASH_J,
                                         XorShift32)
    state = (int(seed) + int(u) * TERRAIN_HASH_I
             + int(v) * TERRAIN_HASH_J) & 0xFFFFFFFF
    return XorShift32(state).next01() * 2.0 - 1.0


def micro_relief_at(params: Optional[Tuple[int, float, float, int]],
                    x: float, z: float,
                    corners: Optional[Dict[Tuple[int, int, int], float]] = None
                    ) -> float:
    """The micro-relief a painted area adds at (x, z), in metres.

    Value noise on a lattice of edge ``wave_m`` that is ANCHORED AT THE WORLD
    ORIGIN, exactly like the height grid itself: the corner indices are
    ``floor((x, z) / wave)``, and the value between four corners is bilinear —
    the same mixing rule :func:`sample_height` uses, so the field stays smooth
    where the raster samples it::

        u, v   = floor(x/wave), floor(z/wave);  tx, tz = the fractions
        north  = rnd(u, v)·(1−tx)   + rnd(u+1, v)·tx
        south  = rnd(u, v+1)·(1−tx) + rnd(u+1, v+1)·tx
        h      = (north·(1−tz) + south·tz) · amplitude

    There is NO fade at the painted contour, and that is a decision
    (2026-08-13): the field's own bilinear interpolation carries the transition
    over one grid step, and the worst case it can build is atan(2·amp/step) —
    on the tile grid the amplitude clamp therefore allows atan(2·2.0/2.0) = 63°
    where it allowed 45° at the old 4 m step (2026-08-14). It is a theoretical
    worst case: it needs two adjacent noise corners at the full ±1, which the
    lattice hands out for one pair of corners in a very long while.

    MORE THAN ONE OCTAVE (``relief_octaves`` k = 2..4, stage 2). Octave i adds
    the same bilinear value noise at wave/2^i with weight 1/2^i, on its own
    seed (:func:`octave_seed`) and its own constant lattice shift
    (:data:`OCTAVE_SHIFTS`, in lattice units — still anchored at the world
    origin, just not on the SAME lines as octave 0, which would print a grid of
    creases). Octaves whose wave would fall below ``RELIEF_WAVE_MIN_M``
    (Nyquist on the 2 m tiles) are DROPPED, and the sum is divided by the
    weights that remain, so it never leaves ±amplitude::

        h = amplitude · Σ_i (1/2^i)·n_i(x, z) / Σ_i (1/2^i)     (i kept)

    k = 1 is the formula above, untouched — the very same expression, so every
    existing world bakes the same bits.
    """
    if not params:
        return 0.0
    seed, amp, wave, octaves = params
    cache = corners if corners is not None else {}
    if octaves <= 1:
        return _bilinear_noise(cache, seed, wave, 0.0, 0.0, x, z) * amp
    from app.models.terrain import RELIEF_WAVE_MIN_M
    total = 0.0
    norm = 0.0
    weight = 1.0
    lam = wave
    for i in range(octaves):
        if lam < RELIEF_WAVE_MIN_M:
            break
        sx, sz = OCTAVE_SHIFTS[i]
        total += weight * _bilinear_noise(cache, octave_seed(seed, i), lam,
                                          sx, sz, x, z)
        norm += weight
        weight *= 0.5
        lam *= 0.5
    return total / norm * amp


def _bilinear_noise(cache: Dict[Tuple[int, int, int], float], seed: int,
                    wave: float, sx: float, sz: float,
                    x: float, z: float) -> float:
    """One bilinear value-noise octave in [−1, 1): the lattice of edge
    ``wave`` anchored at the world origin, shifted by (sx, sz) lattice cells.
    With a zero shift it is the micro-relief formula of v1, spelled with the
    same operations in the same order (a shift of 0.0 adds an exact 0.0)."""
    fx = float(x) / wave + sx
    fz = float(z) / wave + sz
    u = math.floor(fx)
    v = math.floor(fz)
    tx = fx - u
    tz = fz - v
    north = (_corner(cache, seed, u, v) * (1.0 - tx)
             + _corner(cache, seed, u + 1, v) * tx)
    south = (_corner(cache, seed, u, v + 1) * (1.0 - tx)
             + _corner(cache, seed, u + 1, v + 1) * tx)
    return north * (1.0 - tz) + south * tz


# ── Octaves: shared by the micro-relief and the mountain ridges ─────────

#: The seed step between two octaves of one field: the 32-bit golden-ratio
#: constant, so octave i of one seed never lands on octave 0 of a neighbouring
#: seed. :func:`octave_seed` is the whole rule.
OCTAVE_SEED_STEP = 0x9E3779B9

#: Per octave a constant shift of the lattice, in LATTICE UNITS of that
#: octave: the fractional parts of i·φ⁻¹ and i·ρ⁻¹ (golden ratio, plastic
#: number). Octave 0 is NOT shifted (0, 0) — that is what keeps a one-octave
#: field bit-identical to the v11 micro-relief. Without a shift every octave's
#: lattice lines would lie on the previous one's (the wave halves exactly), and
#: the creases of value noise would add up along them into a visible grid.
OCTAVE_SHIFTS: Tuple[Tuple[float, float], ...] = tuple(
    ((i * 0.6180339887498949) % 1.0, (i * 0.7548776662466927) % 1.0)
    for i in range(8))


def octave_seed(seed: int, i: int) -> int:
    """The seed of octave ``i``: ``(seed + i·0x9E3779B9) mod 2**32`` — octave 0
    keeps the field's own seed."""
    return (int(seed) + int(i) * OCTAVE_SEED_STEP) & 0xFFFFFFFF


# ── The shape of a height area (stage 2, 2026-12-17) ────────────────────

#: How many octaves a mountain's ridge field has at most. The wave halves per
#: octave, so 160 m (the default) runs 160/80/40/20/10/5 m.
MOUNTAIN_OCTAVES = 6

#: The shortest ridge wave that is still evaluated: 2 × :data:`TILE_STEP_M`,
#: the Nyquist limit of the raster every rule reads. A shorter octave would
#: alias differently on every lattice — and add nothing a 2 m tile can carry.
MOUNTAIN_WAVE_MIN_M = 4.0

#: How strongly the slope built by the earlier octaves damps the later ones:
#: octave i is weighted by ``1 / (1 + k·|G|²)`` with G the accumulated gradient
#: (in units of the base ridge wave). 0 would be plain ridged fbm (detail
#: everywhere, a "crumpled paper" look); with damping the detail collects where
#: the coarse field is flat — in the valleys and on the crests' shoulders —
#: and steep flanks stay smooth runs, which reads as gullies and erosion.
MOUNTAIN_DAMPING = 0.5

#: Each ridge octave's lattice is ROTATED by (i + 1) × this angle about the
#: world origin (≈ 37.5°, 75°, …). Value noise is a lattice thing: unrotated,
#: its crests and gullies run along the x and z axes and every octave
#: reinforces the same two directions, which reads as masonry rather than
#: rock. A rotation is a fixed linear map of (x, z), so the field stays a pure
#: function of the point.
RIDGE_OCTAVE_ANGLE_RAD = 0.6544984694978736  # 37.5°

#: A parsed shape: None = the plateau (today's linear ramp), else
#: ``(shape, roughness, ridge_wave_m, seed)`` — roughness, wave and seed only
#: mean something for "mountain".
AreaShape = Optional[Tuple[str, float, float, int]]


def area_shape(area: Any) -> AreaShape:
    """The SHAPE one height area authors (``meta.shape``), as the bake reads it.

    THE DEFAULT IS TODAY: an area without the key — or with anything that is
    not "hill" or "mountain" — is the plateau, None, and :func:`_area_value`
    then runs the v11 expression untouched. Roughness and ridge wave are read
    with the same clamps the sanitizer writes
    (``models.heightfield.sanitize_height_area``): this is the reader's half
    of that rule, for a row that never went through it.

    The mountain's SEED is FNV-1a (:func:`relief_seed`) over the AREA ID — no
    seed field, for the reason the relief has none: the id already names the
    area, and it travels through every save, export and clone with it.
    """
    from app.models.heightfield import (MOUNTAIN_ROUGHNESS_DEFAULT,
                                        RIDGE_WAVE_DEFAULT_M, RIDGE_WAVE_MAX_M,
                                        RIDGE_WAVE_MIN_M)
    meta = area.get("meta") if isinstance(area, dict) else None
    if not isinstance(meta, dict):
        return None
    shape = meta.get("shape")
    if shape == "hill":
        return ("hill", 0.0, 0.0, 0)
    if shape != "mountain":
        return None
    rough = _num_or(meta.get("roughness"), MOUNTAIN_ROUGHNESS_DEFAULT)
    rough = min(max(rough, 0.0), 1.0)
    wave = _num_or(meta.get("ridge_wave_m"), RIDGE_WAVE_DEFAULT_M)
    if wave <= 0.0:
        wave = RIDGE_WAVE_DEFAULT_M
    wave = min(max(wave, RIDGE_WAVE_MIN_M), RIDGE_WAVE_MAX_M)
    return ("mountain", rough, wave, relief_seed(str(area.get("id") or "")))


def _num_or(raw: Any, default: float) -> float:
    """A finite float out of ``raw``, or ``default``."""
    try:
        num = float(raw)
    except (TypeError, ValueError, OverflowError):
        return default
    return num if math.isfinite(num) else default


def ridge_field(seed: int, wave: float, x: float, z: float,
                corners: Optional[Dict[Tuple[int, int, int], float]] = None
                ) -> float:
    """THE MOUNTAIN'S RIDGES at one point: R(x, z) in [0, 1].

    A pure per-point function in metres, anchored at the world origin like
    every field of this module. Octave i (i = 0..:data:`MOUNTAIN_OCTAVES`−1)
    has the wave λ_i = wave/2^i and the amplitude a_i = 1/2^i; an octave with
    λ_i < :data:`MOUNTAIN_WAVE_MIN_M` is dropped (with the octaves after it).
    Per octave, in its own lattice units (u, v) = (x, z)/λ_i + OCTAVE_SHIFTS[i]::

        corners   c00 c10 c01 c11 = rnd_i(⌊u⌋, ⌊v⌋) …   (rnd_i = :func:`lattice_noise`
                                                         on :func:`octave_seed`(seed, i))
        quintic   q(t) = t³(6t² − 15t + 10),   q'(t) = 30t²(t − 1)²
        noise     n = c00 + b·qx + c·qz + d·qx·qz
                  b = c10 − c00,  c = c01 − c00,  d = c00 − c10 − c01 + c11
        gradient  ∂n/∂u = (b + d·qz)·q'(tx),   ∂n/∂v = (c + d·qx)·q'(tz)
        ridge     s = 1 − |n|,  r = s²   (1 on the zero line of n — the crest)
                  ∂r = −2·s·sign(n)·∂n          (sign(0) taken as +1)
        damping   w_i = 1 / (1 + MOUNTAIN_DAMPING · (Gx² + Gz²))
        sum       S += a_i·w_i·r,   N += a_i
        slope     G += w_i·∂r        (the octave's a_i·w_i·∂r measured per BASE
                                      wave: a_i·2^i = 1, so only w_i remains)

    and R = S / N. Every r and w lies in [0, 1], so R does too — which is what
    lets the mountain promise never to rise above its own ``height_m``.

    The gradient is ANALYTIC (the quintic's derivative, not a finite
    difference), so this stays a function of one point: no neighbour, no
    raster, no step size.
    """
    cache = corners if corners is not None else {}
    get = cache.get
    floor = math.floor
    total = 0.0
    norm = 0.0
    gx = 0.0
    gz = 0.0
    for s_i, inv, ca, sa, sx, sz, amp in _ridge_octaves(int(seed),
                                                        float(wave)):
        # The octave's own frame: rotated by its angle, scaled to its wave,
        # shifted by its constant. (u, v) are lattice units of this octave.
        fx = (ca * x + sa * z) * inv + sx
        fz = (ca * z - sa * x) * inv + sz
        u = floor(fx)
        v = floor(fz)
        tx = fx - u
        tz = fz - v
        # The four corners, memoised inline — :func:`_corner` spelled out,
        # because this loop runs six times per point of a mountain tile.
        key = (s_i, u, v)
        c00 = get(key)
        if c00 is None:
            c00 = cache[key] = lattice_noise(s_i, u, v)
        key = (s_i, u + 1, v)
        c10 = get(key)
        if c10 is None:
            c10 = cache[key] = lattice_noise(s_i, u + 1, v)
        key = (s_i, u, v + 1)
        c01 = get(key)
        if c01 is None:
            c01 = cache[key] = lattice_noise(s_i, u, v + 1)
        key = (s_i, u + 1, v + 1)
        c11 = get(key)
        if c11 is None:
            c11 = cache[key] = lattice_noise(s_i, u + 1, v + 1)
        qx = tx * tx * tx * (tx * (tx * 6.0 - 15.0) + 10.0)
        qz = tz * tz * tz * (tz * (tz * 6.0 - 15.0) + 10.0)
        dqx = 30.0 * tx * tx * (tx - 1.0) * (tx - 1.0)
        dqz = 30.0 * tz * tz * (tz - 1.0) * (tz - 1.0)
        b = c10 - c00
        c = c01 - c00
        d = c00 - c10 - c01 + c11
        n = c00 + b * qx + c * qz + d * qx * qz
        du = (b + d * qz) * dqx
        dv = (c + d * qx) * dqz
        if n >= 0.0:
            s = 1.0 - n
            k = -2.0 * s
        else:
            s = 1.0 + n
            k = 2.0 * s
        w = 1.0 / (1.0 + MOUNTAIN_DAMPING * (gx * gx + gz * gz))
        total += amp * w * s * s
        norm += amp
        gx += w * k * du
        gz += w * k * dv
    return total / norm if norm > 0.0 else 1.0


@functools.lru_cache(maxsize=256)
def _ridge_octaves(seed: int, wave: float
                   ) -> Tuple[Tuple[int, float, float, float, float], ...]:
    """The octave table of one ridge field — ``(seed_i, λ_i, shift_x, shift_z,
    a_i)`` per KEPT octave — hoisted out of the per-point loop. Pure in its two
    arguments, hence the cache."""
    out = []
    amp = 1.0
    lam = wave
    for i in range(MOUNTAIN_OCTAVES):
        if lam < MOUNTAIN_WAVE_MIN_M:
            break
        sx, sz = OCTAVE_SHIFTS[i]
        ang = RIDGE_OCTAVE_ANGLE_RAD * (i + 1)
        out.append((octave_seed(seed, i), 1.0 / lam, math.cos(ang),
                    math.sin(ang), sx, sz, amp))
        amp *= 0.5
        lam *= 0.5
    return tuple(out)


def relief_inputs(terrain_areas: Sequence[Dict[str, Any]],
                  catalog: Optional[Dict[str, Dict[str, Any]]] = None
                  ) -> List[Tuple[Dict[str, Any],
                                  Optional[Tuple[int, float, float, int]],
                                  Tuple[float, float, float, float]]]:
    """The painted terrain the relief pass READS — ``(area, params, box)``.

    THE ONE PLACE THAT DECIDES WHAT THE FIELD DEPENDS ON, and it has two
    readers on purpose: :func:`rasterize` builds the ground from it, and
    ``models.heightfield.height_sig`` hashes it. A signature over a different
    list than the raster consumes is how a stale grid survives an edit.

    IT ASKS THE AREAS, NOT THE CATALOG, FOR RELIEF NUMBERS (decision
    2026-08-23) — relief is authored per painted shape now, which is why two
    areas of ONE kind may answer two different amplitudes here. When
    ``catalog`` is supplied (Harte Grenzen B2), overlay areas
    (``terrain_types.ground_areas``) are stripped first so a barrier ribbon
    never erases the hills of the meadow beneath it.

    Two kinds of entry come back, in the areas' own bottom-to-top order:

    * an area that AUTHORS relief — ``params`` is its
      ``(seed, amplitude, wave)``, the seed hashed from its kind;
    * an area that authors NONE but lies OVER one that does — ``params`` is
      None. It still matters, because the topmost area at a point decides
      (``terrain_query.kind_at``'s rule): a paved square painted on a bumpy
      meadow flattens the ground it covers.

    Everything else is dropped, and that is the point of the filter: painting
    on a world where nobody authored any relief changes NOTHING about the
    heightfield, so it must not change the signature and must not cost a
    re-raster. An empty list means the whole pass is a no-op.
    """
    from app.models.heightfield import polygon_bounds
    if catalog is not None:
        from app.core.terrain_types import ground_areas
        terrain_areas = ground_areas(terrain_areas or (), catalog)
    out: List[Tuple[Dict[str, Any], Optional[Tuple[int, float, float, int]],
                    Tuple[float, float, float, float]]] = []
    active: List[Tuple[float, float, float, float]] = []
    for area in (terrain_areas or []):
        polygon = area.get("polygon") or []
        if len(polygon) < 3:
            continue
        box = polygon_bounds(polygon)
        if box is None:
            continue
        params = relief_params(str(area.get("kind") or ""), area)
        if params is None:
            # A flat area is only an input where it can ERASE something: over
            # an area with relief that was painted BEFORE it. Anywhere else it
            # writes the 0 that is already there.
            # The test is the bounding BOXES, i.e. a superset of the true
            # polygon overlap: a flat area whose box merely touches a bumpy
            # one's box comes along as an input that erases nothing. That
            # costs one no-op entry in the list (and in the signature), never
            # a wrong height — the pass itself asks `kind_at` per cell.
            if not any(_overlaps(box, earlier) for earlier in active):
                continue
        else:
            active.append(box)
        out.append((area, params, box))
    # NO EARLY EXIT IS NEEDED for a world nobody made bumpy: a flat area only
    # gets in over an `active` box, and without a single bumpy area there is
    # none — the list comes out empty by itself, which is what "the whole pass
    # is off" means to both readers.
    return out


def _corner(cache: Dict[Tuple[int, int, int], float],
            seed: int, u: int, v: int) -> float:
    """:func:`lattice_noise`, memoised per raster run. A cached 0.0 is a value
    like any other — hence the ``is None`` test and not a truth test."""
    key = (seed, u, v)
    value = cache.get(key)
    if value is None:
        value = lattice_noise(seed, u, v)
        cache[key] = value
    return value


def _step_for(bounds: Tuple[float, float, float, float]) -> float:
    """The step this extent gets: the default, doubled until the grid fits
    inside :data:`MAX_POINTS`. Doubling keeps the lattice anchored at the world
    origin, so a coarser grid still samples a subset of the finer one's
    points."""
    min_x, min_z, max_x, max_z = bounds
    step = DEFAULT_STEP_M
    while True:
        cols = _axis_points(min_x, max_x, step)
        rows = _axis_points(min_z, max_z, step)
        if rows * cols <= MAX_POINTS or step >= 1024:
            if step > DEFAULT_STEP_M:
                # Said out loud: the resolution drops silently otherwise, and
                # it hangs on the UNION box of all height areas — ONE hill
                # painted far out coarsens the relief of the whole world.
                logger.info(
                    "Heightfield coarsened to a %s m step (%d x %d points): "
                    "the authored areas span %.0f x %.0f m, which is past the "
                    "%d-point budget at %s m",
                    step, rows, cols, max_x - min_x, max_z - min_z,
                    MAX_POINTS, DEFAULT_STEP_M)
            return step
        step *= 2.0


def _axis_origin(low: float, step: float) -> float:
    """First support point on one axis: the lattice point at or below ``low``,
    ONE step further out — the ring that pins the border to 0."""
    return math.floor(low / step) * step - step


def _axis_points(low: float, high: float, step: float) -> int:
    """Support points needed on one axis so the grid reaches one full step
    PAST ``high`` (the closing half of the 0-ring)."""
    origin = _axis_origin(low, step)
    return int(math.ceil((high + step - origin) / step)) + 1


#: A levelling footprint as the raster receives it (contract v6 no. 7):
#: the anchor pin, its yaw, and the boundary polygon in LOCAL metres —
#: exactly what ``models.heightfield.placed_footprints`` hands out.
Footprint = Tuple[float, float, float, List[Tuple[float, float]]]


def _footprint_box(fp: Footprint
                   ) -> Optional[Tuple[float, float, float, float]]:
    """Axis-aligned WORLD box around a polygon footprint, or None for junk.

    The v6 successor of the half-diagonal box around a rotated square: the
    outline goes through the ONE § A1.1 transform and the bounds are taken of
    the world points. None means "this footprint describes no surface" — fewer
    than three readable points — and every caller drops it, so a malformed
    outline can neither grow a grid nor index a tile.
    """
    from app.core.world_geometry import polygon_bounds, polygon_local_to_world
    try:
        cx, cz, yaw, points = fp
    except (TypeError, ValueError):
        return None
    world = polygon_local_to_world(points, float(cx), float(cz), float(yaw))
    if world is None:
        return None
    return polygon_bounds(world)


def _boxed_footprints(footprints: Sequence[Footprint]
                      ) -> List[Tuple[Footprint,
                                      Tuple[float, float, float, float]]]:
    """The footprints that describe a surface, each with its world box.

    ONE place decides what "usable" means, so the grid growth, the tile index
    and the plateau pass cannot disagree about which places level.
    """
    out: List[Tuple[Footprint, Tuple[float, float, float, float]]] = []
    for fp in (footprints or ()):
        if not fp:
            continue
        box = _footprint_box(fp)
        if box is not None:
            out.append((fp, box))
    return out


def _union(boxes: Sequence[Tuple[float, float, float, float]]
           ) -> Tuple[float, float, float, float]:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _overlaps(a: Tuple[float, float, float, float],
              b: Tuple[float, float, float, float]) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _grown(box: Tuple[float, float, float, float],
           margin: float) -> Tuple[float, float, float, float]:
    return (box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin)


# ── The authored inputs ─────────────────────────────────────────────────

#: A height area together with its bounding box, the form every pass wants.
AreaBox = Tuple[Dict[str, Any], Tuple[float, float, float, float]]

#: One entry of the micro-relief input list: the painted area, its kind's
#: ``(seed, amplitude, wave, octaves)`` — or None for a FLAT kind lying over a bumpy one
#: — and its bounding box.
ReliefEntry = Tuple[Dict[str, Any], Optional[Tuple[int, float, float, int]],
                    Tuple[float, float, float, float]]


def area_boxes(areas: Sequence[Dict[str, Any]]) -> List[AreaBox]:
    """The usable height areas with their boxes, in the order given.

    A polygon of fewer than three points describes no surface and an outline
    whose vertices are all unreadable has no box — both are dropped HERE, once,
    so every consumer downstream (the model, the tile index) works off the same
    list and cannot disagree about what is authored.
    """
    from app.models.heightfield import polygon_bounds
    out: List[AreaBox] = []
    for area in (areas or []):
        if len(area.get("polygon") or []) < 3:
            continue
        box = polygon_bounds(area.get("polygon"))
        if box is not None:
            out.append((area, box))
    return out


# ── The pure height function ────────────────────────────────────────────

def smoothstep(t: float) -> float:
    """The classic ``t²·(3 − 2t)`` on [0, 1], clamped outside it.

    THE ONE RAMP SHAPE of this module (§ G1): both stamps blend with it, so a
    shore and a plot rim are the same curve at two widths. It is flat at both
    ends (its derivative is 0 at 0 and at 1), which is what makes a ramp meet
    the landscape without a crease — a linear ramp leaves a visible kink at
    each end, and the kink is exactly where a walking gate measures.
    """
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return t * t * (3.0 - 2.0 * t)


#: The one empty list :meth:`_BoxIndex.at` hands out — allocating a fresh one
#: per point is measurable on a 129² tile.
_EMPTY: List[int] = []


class _BoxIndex:
    """Which items of a list can possibly cover a point — a bucket grid.

    THE PER-POINT COST IS THE WHOLE REASON IT EXISTS. The old bake walked each
    area over its OWN index window, which is cheap but only possible for a
    raster; a pure per-point function has to turn the loop around and ask "who
    covers this point", and doing that against every area would be
    ``points × areas`` — seconds for a full-budget overview.

    Items are bucketed by their bounding box on a fixed 64 m lattice anchored
    at the world origin. An item whose box covers absurdly many buckets (a
    single area painted across the whole world) is not bucketed at all but kept
    in :attr:`_everywhere`, which is answered for every query — a bucket list
    the size of the world would cost more to build than it saves.

    :meth:`at` answers INDICES IN THE ORIGINAL ORDER, always: every rule that
    reads this list (the |max| tie-break, "the last painted kind wins", the
    plateau overlap order) is order-dependent, and an index that arrives in
    bucket order would decide those differently from one query to the next.
    """

    CELL_M = 64.0
    MAX_CELLS = 4096

    def __init__(self, boxes: Sequence[Tuple[float, float, float, float]]):
        self._cells: Dict[Tuple[int, int], List[int]] = {}
        self._everywhere: List[int] = []
        cell = self.CELL_M
        for idx, box in enumerate(boxes):
            i0 = int(math.floor(box[0] / cell))
            i1 = int(math.floor(box[2] / cell))
            j0 = int(math.floor(box[1] / cell))
            j1 = int(math.floor(box[3] / cell))
            if (i1 - i0 + 1) * (j1 - j0 + 1) > self.MAX_CELLS:
                self._everywhere.append(idx)
                continue
            for j in range(j0, j1 + 1):
                for i in range(i0, i1 + 1):
                    self._cells.setdefault((i, j), []).append(idx)
        # Two shapes answer without a lookup at all: an empty index, and one
        # whose every item is "everywhere". Both are common (a world without
        # water, a single painted meadow over the whole map) and both sit on
        # the per-point path.
        self._trivial: Optional[List[int]] = (
            self._everywhere if not self._cells else None)

    def at(self, x: float, z: float) -> List[int]:
        if self._trivial is not None:
            return self._trivial
        cell = self.CELL_M
        hit = self._cells.get((int(x // cell), int(z // cell)))
        if not self._everywhere:
            return hit or _EMPTY
        if not hit:
            return self._everywhere
        return sorted(hit + self._everywhere)


def _rim_samples(ring: Sequence[Sequence[float]], spacing: float = 2.0,
                 cap: int = 512) -> List[Tuple[float, float]]:
    """Points ALONG a polygon outline, at most ``spacing`` metres apart.

    Both stamps need to know what the landscape does at the RIM of a shape —
    the water level defaults to the median height there, the plateau ramp is
    widened by the biggest step there. Sampling the outline rather than the
    vertices matters for exactly the shapes that hurt: a lake drawn with four
    corners has its interesting heights in the middle of its edges.

    The cap keeps an outline around a kilometre-wide area from turning into a
    hundred thousand height evaluations; past it the spacing simply grows. It
    is a cap on the SPACING, not on the count: every edge contributes at least
    one sample, so a ring with more vertices than the cap answers one per
    vertex — which is the ceiling the sanitizer sets (2050, and 670 for the
    kilometre of `wavy` river that made it that high). Degenerate rings (fewer
    than three points) answer empty.
    """
    pts: List[Tuple[float, float]] = []
    n = len(ring)
    if n < 3 or spacing <= 0:
        return pts
    perimeter = 0.0
    for k in range(n):
        ax, az = float(ring[k][0]), float(ring[k][1])
        bx, bz = float(ring[(k + 1) % n][0]), float(ring[(k + 1) % n][1])
        perimeter += math.hypot(bx - ax, bz - az)
    if perimeter > 0 and perimeter / spacing > cap:
        spacing = perimeter / cap
    for k in range(n):
        ax, az = float(ring[k][0]), float(ring[k][1])
        bx, bz = float(ring[(k + 1) % n][0]), float(ring[(k + 1) % n][1])
        length = math.hypot(bx - ax, bz - az)
        steps = max(1, int(math.ceil(length / spacing)))
        for s in range(steps):
            t = s / steps
            pts.append((ax + (bx - ax) * t, az + (bz - az) * t))
    return pts


def _median(values: Sequence[float]) -> float:
    """The middle value; the mean of the two middle ones for an even count.

    THE ROBUST ANSWER, which is why both stamps use it and neither uses a mean
    or a single probe (§ G5): one spike of micro-relief under a corner of a
    house must not decide where the house stands, and with a median it cannot —
    it would have to move half the ground under the plot to move the plateau by
    a centimetre.
    """
    ordered = sorted(values)
    n = len(ordered)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) * 0.5


#: One knot of a flow axis: ``(x, z, s, level)`` — the world position, the arc
#: coordinate measured from the FIRST knot and the mirror height there.
WaterKnot = Tuple[float, float, float, float]


class WaterProfile(NamedTuple):
    """THE MIRROR OF ONE WATER AREA AS A FUNCTION OF THE PLACE (W1/W4a, § A16.3).

    A lake is one number; a river is a surface that follows its own drawn line.
    Both are this: a POLYLINE OF KNOTS, each carrying a level, interpolated
    along the line. A lake is that polyline with ONE knot, a straight river the
    one with two — the old laws are degenerate cases of the new one, not
    branches beside it.

    * ``axis`` — the knots ``(x, z, s, level)`` in FLOW order (§ A16.3, W4a):
      ``s`` is the arc length from the first knot, ``level`` the world y there.
      ONE knot means still water and ``s`` is 0; two or more mean the water
      flows from ``axis[0]`` toward ``axis[-1]``. It is never empty, which is
      what lets :func:`water_level_at` be one straight-line expression.

    The nine numbers below are the same mirror as ONE TILTED PLANE — what a
    reader that never heard of the polyline gets, and for a two-knot axis the
    whole truth:

    * ``level_up`` / ``level_down`` — the levels of the FIRST and the LAST knot.
    * ``flow_dir_deg`` — the downstream bearing, ``None`` for still water: the
      authored one for polygon water, and for a drawn line the bearing of the
      chord FIRST → LAST knot (the best single plane through a meander). It is
      spelled like every other yaw in this contract (§ A1.1):
      ``dir = (sin θ, cos θ)``, so 0° flows toward +z, 90° toward +x.
    * ``axis_x`` / ``axis_z`` — the point that plane's axis runs through: the
      polygon's area centroid for polygon water, the first knot for a line.
    * ``dir_x`` / ``dir_z`` — that unit direction, (0, 0) for still water.
    * ``s_min`` / ``s_max`` — the axis coordinates of the upstream and the
      downstream extreme along it.

    IT IS THE WHOLE PAYLOAD TOO. ``GET /world/terrain-areas`` and
    ``GET /play/terrain`` ship the nine numbers AND the knots as
    ``meta.water_profile``, so a client evaluates :func:`water_level_at` itself
    and the server never has to rasterise a mirror.
    """
    level_up: float
    level_down: float
    flow_dir_deg: Optional[float]
    axis_x: float
    axis_z: float
    dir_x: float
    dir_z: float
    s_min: float
    s_max: float
    axis: Tuple[WaterKnot, ...]


def _axis_nearest(axis: Tuple[WaterKnot, ...], x: float,
                  z: float) -> Tuple[float, int]:
    """The point on ``axis`` NEAREST to ``(x, z)`` — ``(arc coordinate, segment)``.

    Every segment is projected onto with a clamp to its own ends, and the
    shortest distance wins; the answer is that segment's ``s`` interpolated by
    the projection. The candidate the loop starts from is the FIRST KNOT, which
    is the whole answer for a one-knot (still) axis and is dominated by the
    first segment for every longer one.

    THE WINNING SEGMENT RIDES ALONG because :func:`water_flow_at` needs the same
    projection the level is read from — two loops would be two chances for the
    tangent and the level to disagree about which leg of a bend a point is on.

    THE COMPARISON IS STRICT (``<``), and that decides the ties: a point sitting
    ON a knot is at distance 0 from both of its legs, and the earlier — the
    UPSTREAM — leg keeps it. The level is the same number either way; the flow
    tangent is not, and this is where that choice is made.
    """
    best_x, best_z, best_s, _ = axis[0]
    best_d2 = (x - best_x) * (x - best_x) + (z - best_z) * (z - best_z)
    best_seg = 0
    i = 1
    while i < len(axis):
        ax, az, a_s, _ = axis[i - 1]
        bx, bz, b_s, _ = axis[i]
        dx, dz = bx - ax, bz - az
        seg = dx * dx + dz * dz
        u = 0.0 if seg <= 1e-18 else ((x - ax) * dx + (z - az) * dz) / seg
        u = 0.0 if u < 0.0 else (1.0 if u > 1.0 else u)
        px, pz = ax + dx * u, az + dz * u
        d2 = (x - px) * (x - px) + (z - pz) * (z - pz)
        if d2 < best_d2:
            best_d2 = d2
            best_s = a_s + (b_s - a_s) * u
            best_seg = i - 1
        i += 1
    return best_s, best_seg


def _axis_s_at(axis: Tuple[WaterKnot, ...], x: float, z: float) -> float:
    """The arc coordinate of the point on ``axis`` NEAREST to ``(x, z)``."""
    return _axis_nearest(axis, x, z)[0]


def _axis_level_at(axis: Tuple[WaterKnot, ...], s: float) -> float:
    """The level of ``axis`` at arc coordinate ``s``, linear between the knots.

    CLAMPED AT BOTH ENDS, and that matters: the knots sit where the levels were
    measured, and a point past the last one must not read past the level that
    measurement stands for. A one-knot axis answers its own level here, because
    its ``s`` is both the first and the last.
    """
    if s <= axis[0][2]:
        return axis[0][3]
    if s >= axis[-1][2]:
        return axis[-1][3]
    i = 1
    while i < len(axis):
        a_s, a_level = axis[i - 1][2], axis[i - 1][3]
        b_s, b_level = axis[i][2], axis[i][3]
        if s <= b_s:
            span = b_s - a_s
            if span <= 1e-12:
                return b_level
            return a_level + (b_level - a_level) * ((s - a_s) / span)
        i += 1
    return axis[-1][3]


def water_level_at(profile: WaterProfile, x: float, z: float) -> float:
    """The mirror of ``profile`` AT ONE POINT — a pure function, no state.

    THE AXIS IS A POLYLINE (W4a), and the rule is the same three lines it was
    when it was a straight one::

        s     = arc coordinate of the NEAREST point on the polyline
                (each segment projected with a clamp, shortest distance wins)
        level = linear between the two knots s falls between, clamped at
                both ends of the line

    A MEANDER IS THE REASON: projecting a 180° loop onto one straight axis puts
    its two ends at the same axis point, so the mirror of a bend could not fall
    at all. Along its OWN line it always can.

    BOTH OLD LAWS FALL OUT OF IT, no branch beside them: still water is ONE
    knot, so the nearest point is that knot and the clamp answers its level
    everywhere; a straight river is TWO knots at the axis extremes, so the
    projection onto the single segment is exactly the ``(s − s_min)/span`` of
    W1, clamp included.
    """
    return _axis_level_at(profile.axis, _axis_s_at(profile.axis, x, z))


def flow_direction(flow_dir_deg: Optional[float]) -> Tuple[float, float]:
    """The DOWNSTREAM unit vector of a flow bearing — ``(sin θ, cos θ)``.

    THE SAME MAPPING EVERY OTHER YAW IN THIS CONTRACT USES: it is
    ``world_geometry.local_to_world(0, 1, 0, 0, θ)``, i.e. the local +z axis
    turned by θ, which is what a marker's ``facing`` and a prop's ``yaw`` mean.
    A river with ``flow_dir_deg`` 90 flows toward +x, and the client that
    scrolls its ripples along the same bearing gets the same arrow.

    The components are rounded to twelve decimals so the cardinal directions are
    EXACTLY (0, ±1) / (±1, 0): ``cos(270°)`` is −1.8e−16 in binary floating
    point, and a mirror that tilted by a femtometre across a river's width would
    make two lattices disagree in the last bit for no reason at all.
    """
    if flow_dir_deg is None:
        return (0.0, 0.0)
    rad = math.radians(float(flow_dir_deg))
    # ``0.0 if v == 0`` and not ``+ 0.0``: rounding ``cos(270°)`` gives NEGATIVE
    # zero, which is equal to zero everywhere except in the JSON it would be
    # written as.
    return tuple(0.0 if v == 0 else v                     # type: ignore[return-value]
                 for v in (round(math.sin(rad), 12), round(math.cos(rad), 12)))


def _blend_ease(t: float) -> float:
    """Cosine ease over [0, 1] — 0 at 0, 1 at 1, FLAT at both ends.

    The flat ends are the point: the blend meets a segment's own constant
    tangent at the window's rim with slope 0, so the window's edge is not a
    crease in the rotation rate the way a straight ramp's would be.
    """
    return (1.0 - math.cos(math.pi * t)) * 0.5


def _axis_segment(axis: Tuple[WaterKnot, ...], i: int
                  ) -> Optional[Tuple[float, float, float]]:
    """The unit tangent of segment ``i`` (knot ``i`` → ``i + 1``) and the arc
    length it spans — ``(ux, uz, span)``, or None where it is too short to name
    a direction.

    The span is read off the knots' own ``s``, the coordinate
    :func:`_axis_nearest` answers in, so the blend window below is measured in
    the units it is compared against.
    """
    if i < 0 or i + 1 >= len(axis):
        return None
    dx = axis[i + 1][0] - axis[i][0]
    dz = axis[i + 1][1] - axis[i][1]
    length = math.hypot(dx, dz)
    if not length > 1e-9:
        return None
    span = axis[i + 1][2] - axis[i][2]
    return (dx / length, dz / length, span if span > 0 else length)


def water_flow_at(profile: WaterProfile, x: float, z: float,
                  factor: float = 1.0) -> Tuple[float, float]:
    """The DOWNSTREAM vector at one point, of length ``factor`` — the axis
    tangent BLENDED THROUGH EVERY KNOT, or (0, 0) for still water.

    THE SERVER OWNS THIS RULE SINCE K-A E1. It was written in
    the browser scene's ``waterPlaneMath.waterFlowAt`` and evaluated per vertex
    of a mirror MESH; the mesh is going away, the rule is not, and it is
    reproduced here line for line so the raster carries exactly the vectors the
    mirror used to interpolate.

    IT IS LOCAL: a river bends, so its ripples bend with it. Reading only the
    nearest SEGMENT's tangent is a step function — every point on one side of a
    knot's cross line shares one constant direction and the value JUMPS there,
    which reads as a striped river that changes at a knot.

    THE WINDOW RULE. Around every INTERIOR knot ``c``, over the arc-length
    window::

        half = min( s(c) − s(c−1), s(c+1) − s(c) ) / 2, capped at
               WATER_FLOW_BLEND_MAX_M
        b    = ease( (s − s(c) + half) / (2·half) )      (cosine, _blend_ease)
        t    = normalize( (1 − b)·t(c−1) + b·t(c) )

    the tangent is the eased mix of the two adjacent segments' tangents;
    outside every window it is the segment's own, unchanged. Half of the
    SHORTER leg is what keeps two windows from overlapping (they can at most
    touch, and the comparison is strict), so no point is ever claimed by two
    knots — which is why this is a plain loop over the two knots bounding the
    winning segment and needs no ordering. AT THE KNOT ITSELF ``b`` = 0.5, i.e.
    exactly the normalised angle bisector of the turn.

    THE LENGTH IS ``factor``, applied AFTER the re-normalisation: the mix of
    two unit vectors is shorter than either of them, and scaling the mix would
    have made a river slow down in its own curves. The mix cannot vanish either
    — ``|(1−b)·u + b·v| ≥ cos(θ/2)`` for two unit vectors θ apart, which is
    0.707 at a right angle — so a bend would have to exceed 179.885° before the
    length even reached :data:`WATER_FLOW_FACTOR_MIN`. Two legs that double back
    exactly (θ = 180°) have no "between": the guard below keeps the segment's
    own tangent there.

    The knots are already in FLOW order — a stroke flowed ``reverse`` is
    reversed when the axis is built — so ``b − a`` is downstream and no bearing
    is read. A ONE-KNOT axis has no segment and answers (0, 0), which is every
    still water: no flow, and ``factor`` multiplies nothing.
    """
    axis = profile.axis
    if not axis or len(axis) < 2:
        return (0.0, 0.0)
    return _flow_from(axis, *_axis_nearest(axis, x, z), factor)


def _flow_from(axis: Tuple[WaterKnot, ...], s: float, seg: int,
               factor: float) -> Tuple[float, float]:
    """:func:`water_flow_at` from a projection that has ALREADY been made.

    The raster asks both questions about the same point — the level and the
    flow — and both start from the nearest point on the axis. Split out so
    :meth:`HeightModel.water_at` pays for that search once: on a meandering
    60-knot river it is half the cost of a tile's water field, and the two
    answers must come from the SAME projection anyway or the tangent and the
    level could disagree about which leg of a bend a point is on.
    """
    own = _axis_segment(axis, seg)
    if own is None:
        return (0.0, 0.0)
    # The two knots that bound the winning segment; the arc coordinate can only
    # fall inside one of their windows, so the first hit is the answer.
    for c in (seg, seg + 1):
        if c < 1 or c > len(axis) - 2:
            continue
        in_seg = _axis_segment(axis, c - 1)
        out_seg = _axis_segment(axis, c)
        if in_seg is None or out_seg is None:
            continue
        half = min(in_seg[2] * 0.5, out_seg[2] * 0.5, WATER_FLOW_BLEND_MAX_M)
        dd = s - axis[c][2]
        if not half > 1e-9 or abs(dd) >= half:
            continue
        b = _blend_ease((dd + half) / (2.0 * half))
        mx = (1.0 - b) * in_seg[0] + b * out_seg[0]
        mz = (1.0 - b) * in_seg[1] + b * out_seg[1]
        ml = math.hypot(mx, mz)
        if ml > 1e-9:
            return ((mx / ml) * factor, (mz / ml) * factor)
    return (own[0] * factor, own[1] * factor)


def _water_sample(profile: WaterProfile, x: float, z: float,
                  factor: float) -> Tuple[float, float, float]:
    """``(level, flow_x, flow_z)`` of ONE water at one point, ONE projection.

    The pair :func:`water_level_at` / :func:`water_flow_at` would answer exactly
    this — and each would search the polyline for the nearest point again. The
    raster asks for both at every lattice point of every tile, so the search
    happens once here and both readers take their answer from it.
    """
    s, seg = _axis_nearest(profile.axis, x, z)
    return (_axis_level_at(profile.axis, s),
            *(_flow_from(profile.axis, s, seg, factor)
              if len(profile.axis) >= 2 else (0.0, 0.0)))


def water_flow_factor(area_speed_ms: Optional[float],
                      kind_speed_ms: Optional[float]) -> float:
    """How much faster (or slower) ONE painted area runs than its KIND — the
    length the flow vector of :func:`water_flow_at` carries.

    ``area_speed_ms`` is the area's own ``meta.flow_speed_m_s`` (None where it
    authors none), ``kind_speed_ms`` the kind's ``flow_speed`` dial out of the
    surface library. The answer is EXACTLY 1 wherever the area authors nothing
    readable, which keeps the raster the plain unit tangent for every water in
    every world that has not touched the dial.

    WHY A RATIO AND NOT THE ABSOLUTE SPEED: the kind's speed is a MATERIAL
    number — one material serves every area of that kind — and the area may
    only scale what the material already carries. A kind that does not flow at
    all (``flow_speed`` 0, e.g. ice) therefore cannot be made to flow by an
    area: ``0 × anything`` is 0, and 1 is returned so nothing pretends
    otherwise. It is the twin of ``@anima/scene-render`` ``waterFlowFactor``.
    """
    if area_speed_ms is None or not math.isfinite(area_speed_ms):
        return 1.0
    kind = (kind_speed_ms if kind_speed_ms is not None
            and math.isfinite(kind_speed_ms) else WATER_FLOW_SPEED_DEFAULT_M_S)
    if kind <= 0:
        return 1.0
    speed = min(max(float(area_speed_ms), 0.0), WATER_FLOW_SPEED_MAX_M_S)
    return max(speed / kind, WATER_FLOW_FACTOR_MIN)


def sanitize_flow_dir(raw: Any) -> Optional[float]:
    """One authored flow bearing, 0…360 — or None for "still".

    WRAPPED, NOT CLAMPED: a bearing is an angle, so 370° is 10° and −90° is
    270°; clamping would turn a slip of the wrist into a river flowing the wrong
    way along the axis. Junk, an empty string and a non-finite number all answer
    None, which is the shape of "no flow" everywhere: no key, no tilt, one
    level.
    """
    if raw is None or f"{raw}".strip() == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(value):
        return None
    return round(value % 360.0, 3)


#: One water stamp: the polygon in WORLD metres, its box, the mirror PROFILE,
#: the depth under it, the width of the shore ramp — all in metres —, the
#: FLOW FACTOR the water raster gives its flow vector as a length
#: (:func:`water_flow_factor`; 1 for every water that authors no speed) and the
#: painted KIND this water was drawn with (v10). The kind rides along because
#: the raster ships it per texel: everything a renderer knows about how ONE
#: water LOOKS — its tint, its wavelength, its speed dials, its bed depth — is a
#: property of the kind, and the water field is the only field that can say
#: which kind a water pixel belongs to (the ground compositor's mask names the
#: topmost PAINTED kind, which is a different question — finding F-A).
WaterStamp = Tuple[List[List[float]], Tuple[float, float, float, float],
                   WaterProfile, float, float, float, str]

#: One plateau stamp: pin x/z, yaw, the outline in LOCAL metres, its world box,
#: the target height and the ramp width in metres.
PlateauStamp = Tuple[float, float, float, List[Tuple[float, float]],
                     Tuple[float, float, float, float], float, float]


#: The two directions a drawn line may be flowed along — and ``None``, which is
#: "still". ``forward`` is the drawing order of ``meta.stroke.points``.
FLOW_ALONG_VALUES = ("forward", "reverse")

#: How many probes one cross-section of a drawn river takes for its knot level
#: (§ A16.3, W4a). ODD, so the median is a probe and not a mean of two, and
#: small: the section is a handful of metres wide and the median only has to
#: outvote the micro-relief.
WATER_AXIS_CROSS_SAMPLES = 9

#: How finely a drawn river's flow axis is SAMPLED, in metres (W5b) — the
#: distance between two knots of the DENSIFIED axis, before the clicked points
#: are put back and the level is simplified again.
#:
#: TWO METRES BECAUSE THAT IS WHAT THE GROUND IS. :data:`TILE_STEP_M` is the
#: finest lattice this world is ever evaluated on and the Nyquist limit the
#: authored relief wave is clamped against, so a knot every 2 m asks the
#: landscape every question it can answer and no more.
#:
#: AND BECAUSE IT IS THE RUN AT WHICH THE TWO WATERFALL THRESHOLDS MEET. A fall
#: is a segment with ``drop > 1.0 m`` AND ``drop/run > 0.5``
#: (``@anima/scene-render``'s ``WATERFALL_MIN_DROP_M`` /
#: ``WATERFALL_MIN_SLOPE``); at a run of 2 m the smallest drop the first names
#: is exactly the smallest slope the second names. A COARSER step would hide
#: falls the thresholds call falls — at 8 m spacing a 3 m cliff reads as a
#: slope of 0.375 and no renderer would ever see it — and a finer one would
#: only interpolate the ground between two of its own support points.
WATER_AXIS_STEP_M = 2.0

#: How far a knot's level may sit off the straight line between the knots kept
#: around it before that knot is kept too, in metres (W5b).
#:
#: FIVE CENTIMETRES IS THE READER'S OWN ERROR: ``water_level_at`` interpolates
#: LINEARLY between two knots, so this deviation IS the height by which a
#: dropped knot would move the mirror — a fifth of the smallest carve depth and
#: far under anything a shore fade or a swimming figure can show. Everything
#: coarser than it is kept, which is why a cliff (metres) survives the
#: simplification untouched while the centimetre wobble of the micro-relief
#: along a long straight river collapses back to the two points that were drawn.
WATER_AXIS_SIMPLIFY_M = 0.05

#: The most knots the densifier INSERTS into one axis (W5b) — the payload cap.
#:
#: The step grows for a line longer than ``(MAX − 1) · step`` = about half a
#: kilometre, so a river drawn across a continent costs a bounded number of
#: cross-section medians at bake time and a bounded number of numbers in every
#: worldmap payload. The price is stated rather than hidden: on such a line the
#: smallest fall that can still be READ is half the grown step, so a 2 km river
#: (step 7.9 m) shows its 4 m falls and not its 2 m ones.
#:
#: THE CLICKED POINTS ARE NOT CAPPED. They are the line the author drew, and
#: dropping one would cut a bend out of the river's course — correctness before
#: byte count. A stroke may carry up to ``models.terrain.MAX_STROKE_POINTS``
#: points and every one of them stays a knot.
WATER_AXIS_MAX_KNOTS = 256


class WaterMeta(NamedTuple):
    """Everything ONE painted water area authors about its own water.

    The reader's half of ``models.terrain._sanitize_water``. The MIRROR fields
    are optional — absent means "derive it from the rim" — while the two shape
    widths always answer a number, because the KIND answers when the area does
    not (``terrain_types.water_kind_defaults``).

    ``flow_along`` and the two ``stroke_*`` fields are the DRAWN LINE (W4a):
    the centre line the line tool already stores in ``meta.stroke`` becomes the
    flow axis when the author flows the area along it. They are read here, and
    not from the polygon, because the polygon is the ribbon AROUND the line and
    has no direction of its own.

    ``flow_speed_m_s`` is the area's own SPEED override and is None where it
    authors none — the one water number that used to be pure look and became a
    bake input with the water raster (K-A E1): the raster's flow vector carries
    it as its LENGTH (:func:`water_flow_factor`), so it is hashed into
    ``height_sig`` like every other number the tiles are a function of.
    """
    level: Optional[float]
    level_up: Optional[float]
    level_down: Optional[float]
    depth_m: float
    shore_ramp_m: float
    flow_dir_deg: Optional[float]
    bed_kind: str
    flow_along: Optional[str]
    stroke_points: Tuple[Tuple[float, float], ...]
    stroke_width_m: float
    flow_speed_m_s: Optional[float]


def is_flowing(meta: WaterMeta) -> bool:
    """Does this area's mirror TILT at all? — the one predicate, once (W4a).

    A drawn line wins over a bearing: an area that carries both is a river
    somebody drew, and ``flow_dir_deg`` would be the straight axis its own line
    replaced. Without a usable line the bearing still answers, which is polygon
    water and every river painted before W4a.
    """
    if meta.flow_along in FLOW_ALONG_VALUES and len(meta.stroke_points) >= 2:
        return True
    return meta.flow_dir_deg is not None


def water_meta(area: Dict[str, Any],
               defaults: Optional[Tuple[float, float]] = None) -> WaterMeta:
    """What one painted water area says about its water (§ A16.3, W1).

    THE MIRROR IS THE AREA'S ALONE — two lakes in one world stand at two
    heights, and no kind can answer that. THE TWO WIDTHS ARE THE KIND'S UNLESS
    THE AREA OVERRIDES THEM: ``defaults`` is ``(depth_m, shore_ramp_m)`` out of
    ``terrain_types.water_kind_defaults``, and a key present on the area wins
    over it. Without ``defaults`` the module constants stand in, which is what
    every caller got before the kind had an opinion.

    ``water_level`` sets BOTH ends of the profile (a still lake); the two end
    fields override their own end, so a river may be authored at one end and
    derived at the other. A missing or unreadable number answers None and the
    model derives it (the rim median of § A16.3, per third along the axis where
    there is a flow direction).
    """
    meta = area.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    default_depth, default_ramp = (defaults if defaults is not None
                                   else (WATER_DEPTH_DEFAULT_M,
                                         WATER_SHORE_RAMP_DEFAULT_M))

    def _level(key: str) -> Optional[float]:
        try:
            value = float(meta[key])
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
        return value if math.isfinite(value) else None

    def _width(key: str, fallback: float, low: float, high: float) -> float:
        if key not in meta:
            return min(max(fallback, low), high)
        try:
            value = float(meta[key])
        except (TypeError, ValueError, OverflowError):
            value = fallback
        if not math.isfinite(value):
            value = fallback
        return min(max(value, low), high)

    along = str(meta.get("flow_along") or "").strip().lower()
    points, width = _stroke_line(meta.get("stroke"))
    return WaterMeta(
        level=_level("water_level"),
        level_up=_level("water_level_up"),
        level_down=_level("water_level_down"),
        depth_m=_width("water_depth_m", default_depth,
                       WATER_DEPTH_MIN_M, WATER_DEPTH_MAX_M),
        shore_ramp_m=_width("shore_ramp_m", default_ramp,
                            WATER_SHORE_RAMP_MIN_M, WATER_SHORE_RAMP_MAX_M),
        flow_dir_deg=sanitize_flow_dir(meta.get("flow_dir_deg")),
        bed_kind=str(meta.get("bed_kind") or "").strip(),
        flow_along=along if along in FLOW_ALONG_VALUES else None,
        stroke_points=points,
        stroke_width_m=width,
        # NOT clamped here: ``models.terrain._sanitize_water`` already clamps
        # the authored key into [0, WATER_FLOW_SPEED_MAX_M_S] and rounds it, and
        # a second clamp would be a second opinion about what an author may ask
        # for. Unreadable — including the key being absent — answers None, which
        # is "this area says nothing, the kind decides".
        flow_speed_m_s=_level("flow_speed_m_s"),
    )


def _stroke_line(raw: Any) -> Tuple[Tuple[Tuple[float, float], ...], float]:
    """The centre line of ``meta.stroke`` — points and ribbon width, or empty.

    The recipe is whitelisted on the way in (``models.terrain._sanitize_stroke``),
    so this only has to survive a hand-written fixture and an area drawn as a
    polygon: anything that is not a readable line answers ``((), 0.0)`` and the
    area is polygon water.
    """
    if not isinstance(raw, dict):
        return ((), 0.0)
    points: List[Tuple[float, float]] = []
    for point in (raw.get("points") or []):
        try:
            px, pz = float(point[0]), float(point[1])
        except (TypeError, ValueError, IndexError, KeyError, OverflowError):
            return ((), 0.0)
        if not (math.isfinite(px) and math.isfinite(pz)):
            return ((), 0.0)
        points.append((px, pz))
    try:
        width = float(raw.get("width_m"))
    except (TypeError, ValueError, OverflowError):
        width = 0.0
    if not math.isfinite(width) or width < 0.0:
        width = 0.0
    return (tuple(points), width)


def _stroke_knots(meta: WaterMeta
                  ) -> Tuple[List[Tuple[float, float, float]],
                             Tuple[int, ...]]:
    """The drawn line as ``(x, z, s)`` knots IN FLOW ORDER, DENSIFIED (W4a/W5b).

    ``forward`` is the order the author clicked the points in, ``reverse`` the
    other way round; ``s`` is the arc length from the first knot of that order.
    Repeated points are dropped: a double click leaves a zero-length segment,
    which has no tangent and no share of the arc, and every rule downstream
    would have to ask about it.

    SINCE W5b THE KNOTS ARE NOT THE CLICKS. A river drawn with two clicks over a
    3 m cliff used to get exactly two knots, one at each click, and the mirror
    between them was ONE straight ramp: it hung in the air past the edge and cut
    a canyon into the plateau before it, and no reader could see the cliff at
    all because no knot sat there. So the line is RESAMPLED by arc length at
    :data:`WATER_AXIS_STEP_M`, and the levels are measured at every one of those
    knots — the cliff lands between two of them whether the author clicked there
    or not.

    EACH DRAWN LEG IS SUBDIVIDED EVENLY, into ``ceil(len / step)`` parts, so no
    knot ever sits a centimetre from a clicked one and the spacing is at most
    the step. The CLICKED points stay knots exactly where they are (their index
    is what the second element of the answer lists): they are the bends of the
    line, they carry the arc length of the whole leg, and the (x, z) course of
    the axis is the author's, not the sampler's.

    The step GROWS for a line long enough to overrun
    :data:`WATER_AXIS_MAX_KNOTS`, which is the only cap here — the clicked
    points are never thinned.
    """
    points = list(meta.stroke_points)
    if meta.flow_along == "reverse":
        points.reverse()
    drawn: List[Tuple[float, float]] = []
    for px, pz in points:
        if drawn and math.hypot(px - drawn[-1][0], pz - drawn[-1][1]) <= 1e-9:
            continue
        drawn.append((px, pz))
    if len(drawn) < 2:
        return ([(px, pz, 0.0) for px, pz in drawn], (0,) if drawn else ())
    lengths = [math.hypot(drawn[i][0] - drawn[i - 1][0],
                          drawn[i][1] - drawn[i - 1][1])
               for i in range(1, len(drawn))]
    total = math.fsum(lengths)
    step = max(WATER_AXIS_STEP_M, total / max(1, WATER_AXIS_MAX_KNOTS - 1))
    knots: List[Tuple[float, float, float]] = [(drawn[0][0], drawn[0][1], 0.0)]
    at_click: List[int] = [0]
    s0 = 0.0
    for i, seg in enumerate(lengths):
        ax, az = drawn[i]
        bx, bz = drawn[i + 1]
        parts = max(1, int(math.ceil(seg / step)))
        for k in range(1, parts):
            u = k / parts
            knots.append((ax + (bx - ax) * u, az + (bz - az) * u, s0 + seg * u))
        s0 += seg
        knots.append((bx, bz, s0))
        at_click.append(len(knots) - 1)
    return (knots, tuple(at_click))


def _simplify_axis(knots: List[Tuple[float, float, float]],
                   levels: List[float], at_click: Tuple[int, ...]
                   ) -> List[int]:
    """Which knots the axis SHIPS — the indices to keep, in order (W5b).

    THE (x, z) COURSE MAY NOT CHANGE, and that is what makes this safe: the
    densifier only ever inserts knots ON the straight leg between two clicked
    points, so every inserted knot is collinear with the two clicks around it
    and dropping it cannot move the line by a millimetre. A CLICKED knot is a
    bend — dropping one WOULD cut the corner — so the clicked indices are kept
    unconditionally and only the inserted ones are ever candidates.

    WHAT IS SIMPLIFIED IS THEREFORE THE LEVEL ALONE: Douglas-Peucker on the
    ``(s, level)`` polyline, run per drawn leg (the clicked knots are its fixed
    anchors), keeping every knot that deviates by more than
    :data:`WATER_AXIS_SIMPLIFY_M` from the line between the knots kept around
    it. The deviation is measured VERTICALLY, in level at the knot's own ``s``,
    and not as the perpendicular distance of the textbook algorithm: vertical IS
    the error a reader of :func:`water_level_at` sees there, while a
    perpendicular would mix metres of arc with metres of height and change its
    mind with the length of the river.

    A straight river down an even slope therefore ships the two knots it was
    drawn with, and a cliff ships the two knots that straddle it.

    THE TWO ENDS NEED NO SPECIAL CASE. ``at_click`` is
    :func:`_stroke_knots`' own answer and always opens with index 0 and closes
    with the last knot — the densifier starts at the first drawn point and
    appends the last one of every leg — so keeping the clicked indices keeps
    the ends, and there are always at least two of them (the only caller,
    :meth:`HeightModel._stroke_profile`, is reached with two drawn points at
    the very least). That is also why the leg list below cannot come out empty.
    """
    keep = [False] * len(knots)
    for idx in at_click:
        keep[idx] = True
    # Douglas-Peucker per leg, explicit stack (a knot count in the hundreds is
    # no reason to lean on the interpreter's recursion limit).
    stack = [(at_click[i - 1], at_click[i]) for i in range(1, len(at_click))]
    while stack:
        lo, hi = stack.pop()
        if hi - lo < 2:
            continue
        a_s, a_level = knots[lo][2], levels[lo]
        span = knots[hi][2] - a_s
        slope = 0.0 if span <= 1e-12 else (levels[hi] - a_level) / span
        worst, at = WATER_AXIS_SIMPLIFY_M, -1
        for i in range(lo + 1, hi):
            dev = abs(levels[i] - (a_level + slope * (knots[i][2] - a_s)))
            if dev > worst:
                worst, at = dev, i
        if at < 0:
            continue
        keep[at] = True
        stack.append((lo, at))
        stack.append((at, hi))
    return [i for i, flag in enumerate(keep) if flag]


def _knot_tangent(knots: List[Tuple[float, float, float]],
                  i: int) -> Tuple[float, float]:
    """The unit flow direction AT one knot — the local tangent of the line.

    An inner knot uses the chord of its two NEIGHBOURS, so the cross section of
    a bend is cut across the bend and not across one of its two legs; the ends
    use their own single segment. A knot whose neighbours coincide (a hairpin
    that turns back on itself) has no chord and falls back to the segment
    leading INTO it, which is the direction the water arrives from.
    """
    last = len(knots) - 1
    if i <= 0:
        pairs = ((0, 1),)
    elif i >= last:
        pairs = ((last - 1, last),)
    else:
        pairs = ((i - 1, i + 1), (i - 1, i), (i, i + 1))
    for a, b in pairs:
        dx = knots[b][0] - knots[a][0]
        dz = knots[b][1] - knots[a][1]
        length = math.hypot(dx, dz)
        if length > 1e-9:
            return (dx / length, dz / length)
    return (0.0, 1.0)


def _authored_axis_levels(levels: List[float], arc: List[float],
                          meta: WaterMeta) -> List[float]:
    """The derived knot levels with the AUTHORED ends imposed (W4a).

    ``water_level`` flattens the whole line to one number. Otherwise each end
    the author named replaces its knot and the rest is remapped affinely into
    the resulting span — same shape, authored ends. A derived shape that is
    already flat has nothing to keep, so it becomes a straight ramp along the
    arc length instead of a division by zero.
    """
    if meta.level is not None:
        return [float(meta.level)] * len(levels)
    if meta.level_up is None and meta.level_down is None:
        return levels
    first, last = levels[0], levels[-1]
    up = float(meta.level_up) if meta.level_up is not None else first
    down = float(meta.level_down) if meta.level_down is not None else last
    span = first - last
    if abs(span) > 1e-9:
        scale = (up - down) / span
        return [down + (value - last) * scale for value in levels]
    total = arc[-1] - arc[0]
    if total <= 1e-9:
        return [up] * len(levels)
    return [up + (down - up) * ((s - arc[0]) / total) for s in arc]


def water_areas(terrain_areas: Sequence[Dict[str, Any]],
                catalog: Optional[Dict[str, Dict[str, Any]]]
                ) -> List[Tuple[Dict[str, Any],
                                Tuple[float, float, float, float]]]:
    """The painted areas that CARVE — every usable polygon of a water kind.

    "Water kind" is a property of the CATALOG, never of the name (§ G4):
    ``terrain_types.is_water_kind`` reads the entry's own ``meta.water`` flag,
    so a world may call its lakes whatever it likes and a world that carves
    nothing simply flags nothing. An unknown kind is not water.
    """
    from app.core.terrain_types import is_water_kind
    from app.models.heightfield import polygon_bounds
    catalog = catalog or {}
    out: List[Tuple[Dict[str, Any],
                    Tuple[float, float, float, float]]] = []
    for area in (terrain_areas or []):
        if len(area.get("polygon") or []) < 3:
            continue
        if not is_water_kind(str(area.get("kind") or ""), catalog):
            continue
        box = polygon_bounds(area.get("polygon"))
        if box is not None:
            out.append((area, box))
    return out


def water_areas_covered(terrain_areas: Sequence[Dict[str, Any]],
                        catalog: Optional[Dict[str, Dict[str, Any]]]
                        ) -> List[Tuple[Dict[str, Any],
                                        Tuple[float, float, float, float],
                                        List[Tuple[Dict[str, Any],
                                                   Tuple[float, float,
                                                         float, float]]]]]:
    """:func:`water_areas`, each with the LAND painted above it — its covers.

    THE TOPMOST PAINTED AREA DECIDES WHETHER A POINT IS WET (2026-10-02). It is
    the rule ``terrain_query.kind_at``, the layer mask, the scatter occluders
    and the client's ``typeAt`` already answered with; the carve and the water
    raster were the two readers that looked at water polygons alone, so a sea
    painted over the whole map with an island painted on top of it flooded the
    island — every building stood on its plateau like a rock in the water. A
    water is water only where no area painted AFTER it is land.

    A COVER is every usable polygon that comes LATER in the bottom-to-top list
    (``models.terrain.list_areas``: z_order, then paint order) than the water,
    is not of a water kind, and whose box overlaps the water's box. An area
    without a kind covers too — ``kind_at`` answers the world's default kind
    there, which hides what lies under it just as well. Water painted over
    water is NOT a cover: two stacked waters keep stacking exactly as before
    (the carve takes the deeper bed, the raster the upper water).

    A ROAD OVER A RIVER IS A CAUSEWAY now, and a forest over a river is dry
    forest. A river bed that should LOOK like forest floor is what
    ``meta.bed_kind`` exists for; a bridge is a prop over a road painted
    BELOW the river.

    Same order and same entries as :func:`water_areas`, so the two can never
    disagree about which waters there are.
    """
    from app.core.terrain_types import ground_areas, is_water_kind
    from app.models.heightfield import polygon_bounds
    catalog = catalog or {}
    usable: List[Tuple[Dict[str, Any], Tuple[float, float, float, float],
                       bool]] = []
    for area in ground_areas(terrain_areas or (), catalog):
        if len(area.get("polygon") or []) < 3:
            continue
        box = polygon_bounds(area.get("polygon"))
        if box is None:
            continue
        usable.append((area, box,
                       is_water_kind(str(area.get("kind") or ""), catalog)))
    out = []
    for pos, (area, box, is_water) in enumerate(usable):
        if not is_water:
            continue
        covers = [(above, above_box)
                  for above, above_box, above_water in usable[pos + 1:]
                  if not above_water and _overlaps(box, above_box)]
        out.append((area, box, covers))
    return out


def _ring(points: Any) -> Optional[List[Tuple[float, float]]]:
    """A polygon parsed ONCE into float pairs, or None when it is not one.

    The whole per-point cost of the bake used to sit in the fact that
    ``world_geometry.point_in_polygon`` and ``polygon_distance`` re-parse their
    outline on EVERY call — which a raster does hundreds of thousands of times
    per tile. The model parses each ring once at construction and the two
    primitives below work on the result. They are the same rules, spelled the
    same way; the smoke runs measure them against the shared functions.
    """
    out: List[Tuple[float, float]] = []
    for pt in (points or []):
        try:
            out.append((float(pt[0]), float(pt[1])))
        except (TypeError, ValueError, IndexError):
            return None
    return out if len(out) >= 3 else None


def _area_value(ring: List[Tuple[float, float]], height: float,
                falloff: float, x: float, z: float,
                shape: AreaShape = None,
                corners: Optional[Dict[Tuple[int, int, int], float]] = None
                ) -> Optional[float]:
    """THE height-area rule, expressed ONCE, on a parsed ring.

    ``None`` when the point is not inside the outline. Both readers go through
    here — :func:`area_height_at` (the documented single-area primitive, used
    by the smoke runs) and :meth:`HeightModel.natural` (which pre-parses its
    rings at construction) — so there is no second opinion about what one
    painted height does to a point.

    THE THREE SHAPES (stage 2), with t = min(1, d / falloff_m) the ramp
    parameter (t = 1 for falloff 0) and d the distance to the outline::

        plateau   h = height_m · t                          (v11, untouched)
        hill      h = height_m · smoothstep(t)
        mountain  h = height_m · smoothstep(t) · (1 − roughness · (1 − R(x, z)))

    with R the ridge field of :func:`ridge_field` (in [0, 1]). The factor
    behind smoothstep is ≤ 1, so a mountain never rises above ``height_m``,
    and smoothstep(0) = 0, so it meets the world ON its outline like every
    area does — no seam. A negative ``height_m`` mirrors it: a ridged hollow,
    a canyon country.
    """
    if not _inside_ring(x, z, ring):
        return None
    if shape is None:
        if falloff <= 0:
            return height
        return height * min(1.0, _ring_edge_distance(x, z, ring) / falloff)
    if falloff <= 0:
        p = 1.0
    else:
        p = smoothstep(min(1.0, _ring_edge_distance(x, z, ring) / falloff))
    if shape[0] != "mountain" or p == 0.0:
        return height * p
    _kind, rough, wave, seed = shape
    if rough <= 0.0:
        return height * p
    return height * p * (1.0 - rough * (1.0 - ridge_field(seed, wave, x, z,
                                                          corners)))


def _inside_ring(x: float, z: float, ring: List[Tuple[float, float]]) -> bool:
    """``world_geometry.point_in_polygon`` on a PARSED ring — ray casting."""
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, zi = ring[i]
        xj, zj = ring[j]
        if (zi > z) != (zj > z):
            if x < (xj - xi) * (z - zi) / (zj - zi) + xi:
                inside = not inside
        j = i
    return inside


def _ring_edge_distance(x: float, z: float,
                        ring: List[Tuple[float, float]]) -> float:
    """:func:`edge_distance` on a PARSED ring — distance to the OUTLINE.

    THE distance-to-the-outline measure of this module, and the only one: the
    carve, the relief's edge probe and the raster's dilation test all read the
    same loop, or two of them would disagree about where a shore begins by a
    rounding. It answered ``(distance, nearest x, nearest z)`` until v8, when
    the bank clamp — the one reader that needed the nearest POINT, to sample a
    river's mirror where the bank stands rather than where the walker does —
    was retired with the rest of the shore guards (K-A E6).
    """
    best = math.inf
    j = len(ring) - 1
    for i in range(len(ring)):
        ax, az = ring[j]
        bx, bz = ring[i]
        dx, dz = bx - ax, bz - az
        len2 = dx * dx + dz * dz
        if len2 < 1e-18:
            px, pz = ax, az
        else:
            t = ((x - ax) * dx + (z - az) * dz) / len2
            if t < 0.0:
                t = 0.0
            elif t > 1.0:
                t = 1.0
            px, pz = ax + t * dx, az + t * dz
        d = math.hypot(x - px, z - pz)
        if d < best:
            best = d
        j = i
    return best


def _ring_centroid(ring: Sequence[Tuple[float, float]]) -> Tuple[float, float]:
    """The AREA centroid of a parsed ring — the point a flow axis runs through.

    The signed-area formula, not the mean of the vertices: a river drawn with
    twenty points along one bank and two along the other would otherwise have
    its axis dragged onto the detailed bank. A degenerate ring (zero area, all
    points on a line) has no area centroid, so there the vertex mean is the
    honest answer — and it only ever decides where the axis is ANCHORED, never
    how steeply the mirror tilts (that is ``s_min``/``s_max``, which are
    measured from the anchor and cancel it out).
    """
    if not ring:
        return (0.0, 0.0)
    twice_area = 0.0
    cx = 0.0
    cz = 0.0
    n = len(ring)
    for i in range(n):
        ax, az = ring[i]
        bx, bz = ring[(i + 1) % n]
        cross = ax * bz - bx * az
        twice_area += cross
        cx += (ax + bx) * cross
        cz += (az + bz) * cross
    if abs(twice_area) < 1e-12:
        return (sum(p[0] for p in ring) / n, sum(p[1] for p in ring) / n)
    return (cx / (3.0 * twice_area), cz / (3.0 * twice_area))


def _ring_distance(x: float, z: float,
                   ring: List[Tuple[float, float]]) -> float:
    """``world_geometry.polygon_distance`` on a PARSED ring — 0 inside."""
    if _inside_ring(x, z, ring):
        return 0.0
    return _ring_edge_distance(x, z, ring)


#: How far to either side of a boundary candidate the WET test probes, in
#: metres. Outlines are stored to the centimetre, so a millimetre is far below
#: anything authored and far above the float noise of a world coordinate.
_COVER_SIDE_PROBE_M = 1e-3

#: Waterline pieces per distance chunk. Each chunk carries its own box, and a
#: chunk whose box lies farther away than the best distance found so far is
#: skipped whole — the reason a sea with a detailed island does not pay every
#: island vertex at every point of the open water.
_COVER_CHUNK_SEGMENTS = 16

#: Bucket size of the pair search that splits the raw edges at their crossings.
_COVER_PAIR_CELL_M = 32.0


def _segment_params(ax: float, az: float, bx: float, bz: float,
                    cx: float, cz: float, dx: float, dz: float
                    ) -> List[float]:
    """Where segment c–d meets segment a–b, as parameters ``t`` in (0, 1) of a–b.

    A proper crossing or a T junction gives its one ``t``; two COLLINEAR
    overlapping segments give the parameters of c and d that fall inside — two
    land areas sharing an edge is the ordinary case for drawn rectangles, and
    the shared stretch has to become its own piece so the side test can see
    that both sides of it are dry.
    """
    ex, ez = bx - ax, bz - az
    fx, fz = dx - cx, dz - cz
    wx, wz = cx - ax, cz - az
    len_e = math.hypot(ex, ez)
    len_f = math.hypot(fx, fz)
    if len_e < 1e-12 or len_f < 1e-12:
        return []
    denom = ex * fz - ez * fx
    if abs(denom) > 1e-12 * len_e * len_f:
        t = (wx * fz - wz * fx) / denom
        u = (wx * ez - wz * ex) / denom
        if 0.0 < t < 1.0 and -1e-12 <= u <= 1.0 + 1e-12:
            return [t]
        return []
    # Parallel: only a COLLINEAR pair (c within a micrometre of the line a–b)
    # overlaps.
    if abs(ex * wz - ez * wx) / len_e > 1e-6:
        return []
    len2 = len_e * len_e
    out = []
    for px, pz in ((cx, cz), (dx, dz)):
        t = ((px - ax) * ex + (pz - az) * ez) / len2
        if 0.0 < t < 1.0:
            out.append(t)
    return out


class _CoveredWater:
    """The WET part of one water that has land painted over it.

    ``wet(x, z)`` — inside the water's outline and inside none of its covers
    (:func:`water_areas_covered`). ``edge_distance(x, z)`` — the distance to
    the WATERLINE of that wet region: the parts of the water's own outline no
    cover hides, plus the parts of the covers' outlines that lie in the open
    water. That is the shoreline the carve ramps its bed up to and the zero
    level set the raster's ``sd`` channel is measured against, so an island
    painted into a sea gets a shore exactly like a lake's rim — bed rising to
    the mirror over ``shore_ramp_m``, ``sd`` crossing 0 on the island's edge,
    the dilation ring reaching the usual few metres in under the land with a
    NEGATIVE ``sd`` (which the client never lifts).

    THE WATERLINE IS BUILT ONCE, without a polygon clipper: every raw edge
    (outline and covers) is split where it meets another, and a piece is kept
    when the wet test answers differently a millimetre to its left and to its
    right. That definition is what makes it robust — a stretch two land areas
    share is dry on both sides and drops out, a cover edge inside another cover
    is dry on both sides and drops out, a stretch of the water's outline under
    land is dry on both sides and drops out — and it makes the distance EXACT
    on both sides of the line, not an estimate.

    A WATER WITHOUT COVERS NEVER GETS ONE of these: it keeps the plain ring
    primitives, so every world that paints no land over its water bakes the
    very same numbers it baked before.
    """

    __slots__ = ("ring", "covers", "chunks")

    def __init__(self, ring: List[Tuple[float, float]],
                 covers: List[Tuple[List[Tuple[float, float]],
                                    Tuple[float, float, float, float]]],
                 box: Tuple[float, float, float, float]):
        self.ring = ring
        self.covers = covers
        self.chunks: List[Tuple[Tuple[float, float, float, float],
                                List[Tuple[float, float, float, float]]]] = []
        self._build_waterline(box)

    def wet(self, x: float, z: float) -> bool:
        if not _inside_ring(x, z, self.ring):
            return False
        for cring, cbox in self.covers:
            if (cbox[0] <= x <= cbox[2] and cbox[1] <= z <= cbox[3]
                    and _inside_ring(x, z, cring)):
                return False
        return True

    def _build_waterline(self, box: Tuple[float, float, float, float]) -> None:
        raw: List[Tuple[float, float, float, float]] = []
        for ring in [self.ring] + [c[0] for c in self.covers]:
            j = len(ring) - 1
            for i in range(len(ring)):
                ax, az = ring[j]
                bx, bz = ring[i]
                j = i
                # A cover edge wholly outside the water's box can never bound
                # the wet region, which lies inside the outline.
                if ring is not self.ring and (
                        max(ax, bx) < box[0] or min(ax, bx) > box[2]
                        or max(az, bz) < box[1] or min(az, bz) > box[3]):
                    continue
                raw.append((ax, az, bx, bz))
        cell = _COVER_PAIR_CELL_M
        buckets: Dict[Tuple[int, int], List[int]] = {}
        spans = []
        for idx, (ax, az, bx, bz) in enumerate(raw):
            i0, i1 = int(min(ax, bx) // cell), int(max(ax, bx) // cell)
            j0, j1 = int(min(az, bz) // cell), int(max(az, bz) // cell)
            spans.append((i0, i1, j0, j1))
            for jj in range(j0, j1 + 1):
                for ii in range(i0, i1 + 1):
                    buckets.setdefault((ii, jj), []).append(idx)
        probe = _COVER_SIDE_PROBE_M
        wet = self.wet
        pieces: List[Tuple[float, float, float, float]] = []
        for idx, (ax, az, bx, bz) in enumerate(raw):
            i0, i1, j0, j1 = spans[idx]
            others = set()
            for jj in range(j0, j1 + 1):
                for ii in range(i0, i1 + 1):
                    others.update(buckets.get((ii, jj), ()))
            others.discard(idx)
            ts = [0.0, 1.0]
            for other in others:
                ts.extend(_segment_params(ax, az, bx, bz, *raw[other]))
            ts.sort()
            ex, ez = bx - ax, bz - az
            length = math.hypot(ex, ez)
            if length < 1e-12:
                continue
            nx, nz = -ez / length * probe, ex / length * probe
            for k in range(len(ts) - 1):
                t0, t1 = ts[k], ts[k + 1]
                if (t1 - t0) * length < 1e-6:
                    continue
                tm = (t0 + t1) * 0.5
                mx, mz = ax + ex * tm, az + ez * tm
                if wet(mx + nx, mz + nz) != wet(mx - nx, mz - nz):
                    pieces.append((ax + ex * t0, az + ez * t0,
                                   ax + ex * t1, az + ez * t1))
        step = _COVER_CHUNK_SEGMENTS
        for k in range(0, len(pieces), step):
            chunk = pieces[k:k + step]
            self.chunks.append(((min(min(p[0], p[2]) for p in chunk),
                                 min(min(p[1], p[3]) for p in chunk),
                                 max(max(p[0], p[2]) for p in chunk),
                                 max(max(p[1], p[3]) for p in chunk)),
                                chunk))

    def edge_distance(self, x: float, z: float,
                      cap: float = math.inf) -> float:
        """Distance to the waterline, or ``cap`` when nothing is closer.

        The cap is a shortcut and never a different answer below it: the carve
        only needs the distance up to its shore ramp (the profile is flat past
        it) and the dilation only up to its ring.
        """
        best = cap
        for (x0, z0, x1, z1), chunk in self.chunks:
            gx = x0 - x if x < x0 else (x - x1 if x > x1 else 0.0)
            gz = z0 - z if z < z0 else (z - z1 if z > z1 else 0.0)
            if gx * gx + gz * gz >= best * best:
                continue
            for ax, az, bx, bz in chunk:
                dx, dz = bx - ax, bz - az
                len2 = dx * dx + dz * dz
                if len2 < 1e-18:
                    px, pz = ax, az
                else:
                    t = ((x - ax) * dx + (z - az) * dz) / len2
                    if t < 0.0:
                        t = 0.0
                    elif t > 1.0:
                        t = 1.0
                    px, pz = ax + t * dx, az + t * dz
                d = math.hypot(x - px, z - pz)
                if d < best:
                    best = d
        return best


def _crop(grid: Sequence[Sequence[Any]], pad: int, cols: int,
          rows: int) -> List[List[Any]]:
    """The inner window of a grid sampled with a ``pad``-texel margin.

    The margin exists for the blur alone (:func:`_box_blur`); every field that
    is NOT blurred is the same number it would have been without a margin, so
    this is a slice and never an approximation.
    """
    return [list(row[pad:pad + cols]) for row in grid[pad:pad + rows]]


def _box_blur(grid: Sequence[Sequence[float]], pad: int, radius: int,
              cols: int, rows: int) -> List[List[float]]:
    """A separable ``(2·radius + 1)²`` box over a padded grid — the cropped
    window, and NOTHING clamped.

    SEPARABLE AND NOT A SINGLE 2D PASS: the same answer for ``2·(2r+1)``
    additions per texel instead of ``(2r+1)²`` — 10 against 25 at r = 2 — and a
    box is separable exactly because every weight is the same.

    THE MARGIN IS WHY NO INDEX IS CLAMPED. The caller sampled ``pad = radius``
    texels beyond the window on every side, so the x pass reads columns
    ``i ± radius`` for ``i`` in ``[pad, pad + cols)`` — inside the padded array
    by construction — and the z pass reads x-passed rows ``j ± radius`` for
    ``j`` in ``[pad, pad + rows)``, which is why the x pass runs over ALL padded
    rows and not only the cropped ones. A clamped edge would be a different
    answer at a tile border than in the middle of the neighbouring tile, and
    § G1 says a window is a window of ONE field.
    """
    if radius <= 0:
        return _crop(grid, pad, cols, rows)
    n = float(2 * radius + 1)
    # x pass: every padded row, cropped to the window's columns.
    xp = [[sum(row[i - radius:i + radius + 1]) / n
           for i in range(pad, pad + cols)] for row in grid]
    # z pass: the window's rows, each the mean of 2·radius + 1 x-passed rows.
    out: List[List[float]] = []
    for j in range(pad, pad + rows):
        acc = [0.0] * cols
        for k in range(j - radius, j + radius + 1):
            src = xp[k]
            for i in range(cols):
                acc[i] += src[i]
        out.append([v / n for v in acc])
    return out


class HeightModel:
    """The whole authored world as ONE pure function of (x, z) — ``h_final``.

    Build it from the four raster inputs plus the placed footprints and ask
    :meth:`final`. Everything in this module that produces a grid — the
    overview, a tile, a mip level — is this function sampled on a lattice, and
    that identity is the contract E1 exists to establish (§ G1): two lattices
    over the same model carry the same number at every shared point, by
    construction rather than by agreement.

    CONSTRUCTION IS IN THREE STAGES, and the order is the pipeline order:

    1. the areas and the micro-relief, which are pure inputs;
    2. the WATER stamps, whose default mirror height is the median of
       :meth:`natural` along the rim — read from the landscape BEFORE any
       stamp, so a lake does not sink itself;
    3. the PLATEAU stamps, whose target height is the median of
       :meth:`natural` under the footprint and whose ramp width is widened
       against the rim step — again read from the landscape before any stamp,
       so two neighbouring places cannot answer differently depending on which
       order the DB returned them in.

    THERE IS NO FIFTH STAGE ANY MORE (W1, 2026-08-21). The zone-water carve —
    a room whose floor kind was water — is deleted without a fallback reader:
    water left the room plan entirely and lives on the MAP, where one polygon
    carries its own mirror, its own bed and its own flow. A room that lies on
    painted water now shows a REFERENCE in its floor plan
    (``scene_recipe._floor_plan`` → ``map_water``) and shapes nothing.

    Both stamp geometries are computed ONCE here, never per point: they are
    properties of the WORLD, not of whatever window somebody is rastering.
    That is what lets a tile stamp a plateau whose centre lies in the tile next
    door and still get the same height.

    **The model is immutable once built.** It caches noise corners and topmost
    kinds, and both caches are pure memoisation of a fixed world.
    """

    def __init__(self, areas: Sequence[Dict[str, Any]] = (),
                 terrain_areas: Sequence[Dict[str, Any]] = (),
                 terrain_catalog: Optional[Dict[str, Dict[str, Any]]] = None,
                 footprints: Sequence["Footprint"] = (),
                 water_flow_speeds: Optional[Dict[str, float]] = None):
        #: kind -> that kind's ``flow_speed`` dial in m/s, the DENOMINATOR of
        #: the raster's flow factor (:func:`water_flow_factor`). It comes from
        #: the SURFACE library, not from the terrain catalog, so it is handed in
        #: like every other impure input — ``models.heightfield.water_flow_speeds``
        #: reads it once per generation and hashes it into ``height_sig``. An
        #: empty map means every kind answers
        #: :data:`WATER_FLOW_SPEED_DEFAULT_M_S`.
        self._water_flow_speeds: Dict[str, float] = dict(water_flow_speeds
                                                         or {})
        self.boxes: List[AreaBox] = area_boxes(areas)
        self._area_index = _BoxIndex([b for _a, b in self.boxes])
        # (ring, height_m, falloff_m, shape) per height area, parsed ONCE —
        # the shape too (stage 2), so no point re-reads an area's meta.
        self._area_fast: List[Tuple[List[Tuple[float, float]], float,
                                    float, AreaShape]] = []
        for _area, _box in self.boxes:
            _r = _ring(_area.get("polygon"))
            self._area_fast.append(
                ([] if _r is None else _r,
                 float(_area.get("height_m") or 0.0),
                 float(_area.get("falloff_m") or 0.0),
                 area_shape(_area)))
        # The catalog has no say in the relief numbers any more (2026-08-23):
        # the two numbers are the AREA's. What the catalog still answers is
        # which kinds are OVERLAYS (Harte Grenzen B2 — neither relief erasers
        # nor land covers over water) and the water defaults below.
        from app.core.terrain_types import ground_areas
        ground_terrain = ground_areas(terrain_areas, terrain_catalog)
        self.relief: List[ReliefEntry] = relief_inputs(ground_terrain,
                                                       terrain_catalog)
        self._relief_index = _BoxIndex([e[2] for e in self.relief])
        self._relief_fast: List[Tuple[List[Tuple[float, float]],
                                      Optional[Tuple[int, float, float,
                                                     int]]]] = [
            (_ring(e[0].get("polygon")) or [], e[1]) for e in self.relief]
        self._corners: Dict[Tuple[int, int, int], float] = {}
        self._kind_cache: Dict[Tuple[float, float],
                               Optional[Tuple[int, float, float, int]]] = {}
        #: area id -> the mirror PROFILE the carve used, authored or derived.
        self.water_profile_by_area: Dict[str, WaterProfile] = {}
        #: area id -> the bed DEPTH the carve used, in metres: the kind's
        #: default with the area's own override applied and clamped
        #: (:func:`water_meta`). Output like the profile beside it, and shipped
        #: as ``meta.water_depth_effective`` so a renderer never has to repeat
        #: that resolution to know how deep this water is.
        self.water_depth_by_area: Dict[str, float] = {}
        # THE WATER GEOMETRY IS READ ONCE, before the mirrors are settled: the
        # levels of :meth:`_build_water` are medians of :meth:`natural` along
        # the rim, so the outlines have to exist before a single height is
        # evaluated. One read, so no two steps can part company about where a
        # water is.
        self._water_input = self._read_water(ground_terrain, terrain_catalog)
        self.water: List[WaterStamp] = self._build_water()
        # THE INDEX IS THE OUTLINE'S BOX again (v8, K-A E6). It was grown by
        # ``shore_ramp_m`` while the bank clamp wrote OUTSIDE the polygon; with
        # the clamp gone the carve is the only reader here and it answers
        # nothing outside the ring — a grown box would only hand it candidates
        # it rejects.
        self._water_index = _BoxIndex([w[1] for w in self.water])
        # THE SEVENTH ENTRY IS THE COVERED SHAPE (2026-10-02): None for a water
        # with no land painted over it — which keeps the plain ring primitives
        # and therefore exactly the numbers it baked before — or the
        # :class:`_CoveredWater` that knows where its open water really ends.
        self._water_fast = []
        for w, (_area, _box, _meta, covers) in zip(self.water,
                                                   self._water_input):
            ring = _ring(w[0]) or []
            shape = None
            if ring and covers:
                rings = [(_ring(c.get("polygon")), cbox) for c, cbox in covers]
                rings = [(r, cbox) for r, cbox in rings if r]
                if rings:
                    shape = _CoveredWater(ring, rings, w[1])
            self._water_fast.append((ring, w[2], w[3], w[4], w[5], w[6],
                                     shape))
        # THE WATER RASTER HAS ITS OWN INDEX (K-A E1), grown by the DILATION and
        # not by the shore ramp: the raster writes :data:`WATER_RASTER_DILATION_M`
        # past every outline whatever the ramp is, and a ramp of 0 (a basin with
        # a step for a bank, a legal shape) would otherwise index nothing outside
        # the rim at all — the ring would then be missing exactly where a bucket
        # boundary happens to fall, which is the class of defect that hides.
        self._water_raster_index = _BoxIndex(
            [_grown(w[1], WATER_RASTER_DILATION_M) for w in self.water])
        self.plateaus: List[PlateauStamp] = self._build_plateaus(footprints)
        # THE INDEX IS OVER THE RAMP BOX, not over the outline's: a stamp
        # writes as far as its ramp reaches, and an index that only knew the
        # outline would drop the ramp of every plot whose rim lies in another
        # bucket — a bug that hides wherever the bucket happens to be large.
        self._plateau_index = _BoxIndex(
            [self.plateau_ramp_box(i) for i in range(len(self.plateaus))])
        # (cx, cz, cos yaw, sin yaw, local ring, target, ramp width) — the
        # inverse pin transform spelled out so no point pays a
        # ``math.radians``/``math.cos`` per stamp.
        self._plateau_fast = []
        for cx, cz, yaw, points, _box, h0, width in self.plateaus:
            rad = math.radians(yaw or 0.0)
            self._plateau_fast.append((cx, cz, math.cos(rad), math.sin(rad),
                                       _ring(points) or [], h0, width))

    # ── the authored landscape ──────────────────────────────────────────

    def natural(self, x: float, z: float) -> float:
        """``h_natural`` at one point: the areas, plus the micro-relief.

        The |max| rule of the height areas — the STRONGEST deflection from the
        flat world wins, at equal strength the greater value, a true tie keeps
        what is there — and then the painted kind's own hills ADDED on top.
        Additive and after, because the relief is a variation OF the authored
        landscape and not a competitor of it.

        AND IT RUNS UP TO THE WATERLINE (v8, K-A E6). Between v5 and v7 the
        noise was multiplied by a weight that faded it to nothing over a 16 m
        collar around every water; that collar was a repair for the mesh era's
        mirror, and E3's lift makes it unnecessary — a bank with waves on it is
        a bank, not a hole in the water.
        """
        h = 0.0
        fast = self._area_fast
        corners = self._corners
        for idx in self._area_index.at(x, z):
            ring, height, falloff, shape = fast[idx]
            if not ring:
                continue
            value = _area_value(ring, height, falloff, x, z, shape, corners)
            if value is None:
                continue
            if abs(value) > abs(h) or (abs(value) == abs(h) and value > h):
                h = value
        if self.relief:
            h += self._micro(x, z)
        return h

    def _kind_at(self, x: float, z: float
                 ) -> Optional[Tuple[int, float, float, int]]:
        """The relief parameters of the TOPMOST painted area at a point.

        ``terrain_query.kind_at``'s rule — the LAST painted area containing the
        point wins — which is why the list is walked backwards and the first
        hit answers. A flat area painted over a bumpy one therefore answers
        None: it ERASES the hills it covers, which is the whole reason
        :func:`relief_inputs` carries those flat areas at all. Since the relief
        is the AREA's own (2026-08-23) this also settles two areas of the SAME
        kind that ask for different hills: the upper one answers, whole.
        """
        fast = self._relief_fast
        for idx in reversed(self._relief_index.at(x, z)):
            ring, params = fast[idx]
            if ring and _inside_ring(x, z, ring):
                return params
        return None

    def _kind_memo(self, x: float, z: float
                   ) -> Optional[Tuple[int, float, float, int]]:
        """:meth:`_kind_at`, memoised on the rounded point.

        The edge rule asks about four NEIGHBOURS per evaluated point, and on a
        raster whose step is :data:`RELIEF_EDGE_PROBE_M` the neighbour of one
        support point IS the next support point — so five lookups per point
        collapse to one plus four cache hits. The key is rounded to the
        millimetre because the probe offsets are exact metre arithmetic; a
        world coordinate that differs by less than that is the same point for
        the purpose of "is there relief here".
        """
        key = (x, z)
        cache = self._kind_cache
        if key in cache:
            return cache[key]
        value = self._kind_at(x, z)
        if len(cache) > 400_000:
            cache.clear()
        cache[key] = value
        return value

    def _micro(self, x: float, z: float) -> float:
        """The micro-relief at one point, edge rule included.

        THE EDGE RULE (2026-08-13, § A16.2, METRE-BASED since E1): a DIP is cut
        off where one of the four points at :data:`RELIEF_EDGE_PROBE_M` carries
        no relief. A bumpy meadow may run OUT over its border — a shore rising
        softly is what one wants — but it must never pull the flat neighbour
        DOWN, which was the acceptance finding the rule was written for: the
        seam of a lake sank with the grass beside it.
        """
        kind_at = self._kind_memo
        params = kind_at(x, z)
        if params is None:
            return 0.0
        # The octaves (stage 2) are :func:`micro_relief_at`'s; one octave is
        # the v11 expression, the edge rule below judges the SUM.
        noise = micro_relief_at(params, x, z, self._corners)
        if noise < 0.0:
            p = RELIEF_EDGE_PROBE_M
            if (kind_at(x - p, z) is None or kind_at(x + p, z) is None
                    or kind_at(x, z - p) is None
                    or kind_at(x, z + p) is None):
                return 0.0
        return noise

    # ── the stamps ──────────────────────────────────────────────────────

    def _read_water(self, terrain_areas: Sequence[Dict[str, Any]],
                    catalog: Optional[Dict[str, Dict[str, Any]]]
                    ) -> List[Tuple[Dict[str, Any],
                                    Tuple[float, float, float, float],
                                    WaterMeta,
                                    List[Tuple[Dict[str, Any],
                                               Tuple[float, float, float,
                                                     float]]]]]:
        """Every painted water with its box, its resolved meta and the land
        painted over it (:func:`water_areas_covered`) — READ ONCE.

        Split out of :meth:`_build_water` because the outlines and their metas
        are needed BEFORE a single height is evaluated, while the mirror levels
        of :meth:`_build_water` are medians OF those heights. Two reads would
        be two chances for two steps to disagree about where a water is.
        """
        from app.core.terrain_types import water_kind_defaults
        out = []
        for area, box, covers in water_areas_covered(terrain_areas, catalog):
            kind = str(area.get("kind") or "")
            out.append((area, box,
                        water_meta(area, water_kind_defaults(kind,
                                                             catalog or {})),
                        covers))
        return out

    def _build_water(self) -> List[WaterStamp]:
        """Every water polygon with its mirror PROFILE settled (§ A16.3, W1).

        THE DEFAULT MIRROR IS A MEDIAN OF THE NATURAL HEIGHTS ALONG THE RIM,
        computed here from :meth:`natural` — i.e. from the landscape before any
        stamp, water's own included. A lake whose level was read from the
        carved ground would sink a little further every time the world was
        re-baked. An AUTHORED level always wins; the default only exists so a
        freshly painted water has a mirror at all, and
        ``models.terrain.save_area`` persists it so it stops depending on the
        landscape around it.

        WITHOUT A FLOW DIRECTION that is ONE median over the WHOLE rim and both
        ends of the profile carry it — the still lake of every round before
        this one. WITH one, the rim is split along the flow axis and each end
        gets the median of ITS OWN THIRD:

        * project every rim sample onto the axis, giving ``s`` per sample and
          the span ``[s_min, s_max]`` the polygon occupies along it;
        * ``level_up`` = median over the samples with ``s ≤ s_min + span/3``,
          ``level_down`` = median over those with ``s ≥ s_max − span/3``.

        A THIRD, not "the two extreme points": a river drawn with four corners
        has one sample at each end and would take its levels from two arbitrary
        pixels of the landscape. A third of the span is enough rim to be a
        median and short enough that the middle of the river never votes on
        either end.

        AN AREA FLOWED ALONG ITS DRAWN LINE (``meta.flow_along``, W4a) does not
        come through here at all: its axis is the line, its levels are one
        median per KNOT, and the rule is in :meth:`_stroke_profile`.
        """
        out: List[WaterStamp] = []
        for area, box, meta, _covers in self._water_input:
            polygon = area.get("polygon")
            profile = self.water_profile_for(polygon, meta)
            # THE FLOW FACTOR IS RESOLVED ONCE, HERE (K-A E1) — the area's own
            # speed against its KIND's dial, exactly as the mirror mesh resolved
            # it per area before the raster existed. It is a property of the
            # WORLD like the profile beside it, never of whatever window is
            # being rastered.
            kind = str(area.get("kind") or "")
            out.append((polygon, box, profile, meta.depth_m,
                        meta.shore_ramp_m,
                        water_flow_factor(meta.flow_speed_m_s,
                                          self._water_flow_speeds.get(kind)),
                        kind))
            # THE EFFECTIVE PROFILE, keyed by area id (E1b): the admin panel
            # offers "auto (rim)" and still wants to show the numbers the carve
            # actually used. It is server-computed OUTPUT — it is never written
            # back into the authored fields, which stay the author's.
            area_id = str(area.get("id") or "")
            if area_id:
                self.water_profile_by_area[area_id] = profile
                self.water_depth_by_area[area_id] = meta.depth_m
        return out

    def water_profile_for(self, polygon: Any,
                          meta: WaterMeta) -> WaterProfile:
        """The mirror profile of ONE water polygon — the whole rule, once.

        THREE CASES, ONE FUNCTION AT THE END (W4a). An area flowed along its
        DRAWN LINE takes that line as its axis (:meth:`_stroke_profile`); one
        with a ``flow_dir_deg`` takes the straight axis of W1, written down as
        the two-knot degenerate case; one with neither is a lake and is the
        one-knot case. Whatever comes out, ``water_level_at`` reads it the same
        way.

        Authoring beats derivation at EACH END separately: ``water_level_up`` /
        ``water_level_down`` win for their own end, a plain ``water_level`` wins
        for both (that IS the still lake), and what neither names is the rim
        median described in :meth:`_build_water`.
        """
        if (meta.flow_along in FLOW_ALONG_VALUES
                and len(meta.stroke_points) >= 2):
            knots, at_click = _stroke_knots(meta)
            if len(knots) >= 2:
                return self._stroke_profile(knots, at_click, meta)
        ring = _ring(polygon) or []
        dir_x, dir_z = flow_direction(meta.flow_dir_deg)
        axis_x, axis_z = _ring_centroid(ring)
        rim = _rim_samples(polygon)
        if meta.flow_dir_deg is None or not rim:
            # STILL WATER: no direction, one median, ONE knot. The nearest
            # point on a one-knot polyline is that knot, so ``water_level_at``
            # answers its level everywhere without ever dividing by a span.
            level = meta.level_up if meta.level_up is not None else meta.level
            if level is None:
                level = meta.level_down
            if level is None:
                level = (_median([self.natural(px, pz) for px, pz in rim])
                         if rim else 0.0)
            return WaterProfile(level_up=float(level), level_down=float(level),
                                flow_dir_deg=None, axis_x=axis_x,
                                axis_z=axis_z, dir_x=0.0, dir_z=0.0,
                                s_min=0.0, s_max=0.0,
                                axis=((axis_x, axis_z, 0.0, float(level)),))
        projected = [(((px - axis_x) * dir_x + (pz - axis_z) * dir_z), px, pz)
                     for px, pz in rim]
        s_min = min(entry[0] for entry in projected)
        s_max = max(entry[0] for entry in projected)
        third = (s_max - s_min) / 3.0
        up_cut = s_min + third
        down_cut = s_max - third
        level_up = meta.level_up if meta.level_up is not None else meta.level
        level_down = (meta.level_down if meta.level_down is not None
                      else meta.level)
        if level_up is None:
            level_up = _median([self.natural(px, pz)
                                for s, px, pz in projected if s <= up_cut])
        if level_down is None:
            level_down = _median([self.natural(px, pz)
                                  for s, px, pz in projected if s >= down_cut])
        # THE STRAIGHT AXIS AS TWO KNOTS: the upstream and the downstream
        # extreme of the polygon, ON the axis, carrying their own end level.
        # The projection onto that single segment IS the ``(s − s_min)/span``
        # of W1 — same arithmetic, one reader.
        return WaterProfile(level_up=float(level_up),
                            level_down=float(level_down),
                            flow_dir_deg=float(meta.flow_dir_deg),
                            axis_x=axis_x, axis_z=axis_z,
                            dir_x=dir_x, dir_z=dir_z,
                            s_min=s_min, s_max=s_max,
                            axis=((axis_x + dir_x * s_min,
                                   axis_z + dir_z * s_min,
                                   s_min, float(level_up)),
                                  (axis_x + dir_x * s_max,
                                   axis_z + dir_z * s_max,
                                   s_max, float(level_down))))

    def _stroke_profile(self, knots: List[Tuple[float, float, float]],
                        at_click: Tuple[int, ...],
                        meta: WaterMeta) -> WaterProfile:
        """The mirror of a river that follows its DRAWN LINE (W4a, § A16.3).

        THE KNOTS ARE THE DENSIFIED LINE (:func:`_stroke_knots`, W5b), not the
        author's clicks: a level measured only where somebody happened to click
        is a level that cannot see a cliff between two clicks.

        THE LEVEL OF ONE KNOT is the median of :meth:`natural` over a CROSS
        SECTION at that knot: :data:`WATER_AXIS_CROSS_SAMPLES` probes
        perpendicular to the local tangent, spread over the ribbon's own width
        plus the shore ramp on both sides. It is the rim median of § A16.3 taken
        LOCALLY — a river is only ever a few metres wide, and a median across
        it is decided by the valley it lies in, not by the one square metre the
        line happens to pass over.

        THEN DOWNSTREAM IS MONOTONE: a running minimum along the flow. Water
        never runs uphill, and a drawn line that crosses a rise would otherwise
        put a step in the mirror there. On the densified line this is also what
        makes an edge SHARP: the last knot before the lip keeps the plateau's
        level and the first one past it has already fallen, so the whole drop
        sits in one step of the axis instead of being smeared over the whole
        river.

        THEN THE AUTHOR WINS. ``water_level`` makes every knot that number (a
        drawn but standing water). ``water_level_up`` / ``water_level_down``
        replace the first / last knot, and the inner knots are remapped AFFINELY
        into the new span: their shape — where the river falls fast and where it
        pools — is the landscape's answer and survives, only its two ends become
        the authored ones. Where the derived shape is FLAT there is no shape to
        keep and the knots ramp linearly along ``s``.

        THEN THE LINE IS SIMPLIFIED AGAIN (:func:`_simplify_axis`): what the
        dense sampling had to ask, the payload does not have to carry. A river
        down an even slope ships the knots it was drawn with; only where the
        level actually bends does a sampled knot survive.
        """
        levels = [self._cross_median(knots, i, meta)
                  for i in range(len(knots))]
        i = 1
        while i < len(levels):
            if levels[i] > levels[i - 1]:
                levels[i] = levels[i - 1]
            i += 1
        levels = _authored_axis_levels(levels, [k[2] for k in knots], meta)
        axis = tuple((knots[i][0], knots[i][1], knots[i][2], levels[i])
                     for i in _simplify_axis(knots, levels, at_click))
        # THE NINE NUMBERS for a reader that only knows the tilted plane: the
        # chord FIRST → LAST knot is the best single axis through a meander,
        # and the two end levels are the ones the plane must hit.
        first, last = axis[0], axis[-1]
        dx, dz = last[0] - first[0], last[1] - first[1]
        if math.hypot(dx, dz) <= 1e-9:
            # A LINE THAT RETURNS TO ITS START (a full loop) has no chord; the
            # first segment is the only honest bearing left, and the span
            # collapses to zero, so the nine-number reader sees one flat plane.
            dx, dz = axis[1][0] - first[0], axis[1][1] - first[1]
        bearing = round(math.degrees(math.atan2(dx, dz)) % 360.0, 3)
        dir_x, dir_z = flow_direction(bearing)
        s_max = ((last[0] - first[0]) * dir_x + (last[1] - first[1]) * dir_z)
        return WaterProfile(level_up=axis[0][3], level_down=axis[-1][3],
                            flow_dir_deg=bearing,
                            axis_x=first[0], axis_z=first[1],
                            dir_x=dir_x, dir_z=dir_z,
                            s_min=0.0, s_max=s_max, axis=axis)

    def _cross_median(self, knots: List[Tuple[float, float, float]], i: int,
                      meta: WaterMeta) -> float:
        """The natural height ACROSS the river at knot ``i`` — its median."""
        tx, tz = _knot_tangent(knots, i)
        px, pz = knots[i][0], knots[i][1]
        half = meta.stroke_width_m * 0.5 + meta.shore_ramp_m
        n = WATER_AXIS_CROSS_SAMPLES
        step = (2.0 * half) / (n - 1)
        # The perpendicular of (tx, tz) is (−tz, tx); the offsets run from one
        # bank to the other and include the centre exactly once (n is odd).
        return _median([self.natural(px - tz * (step * k - half),
                                     pz + tx * (step * k - half))
                        for k in range(n)])

    def _build_plateaus(self, footprints: Sequence["Footprint"]
                        ) -> List[PlateauStamp]:
        """Every built location's plot, with its target height and ramp (§ G5).

        LARGEST AREA FIRST, so the SMALLEST writes last and has the final say —
        the hut on the village square is the more specific answer about the
        square metre it stands on, the rule ``location_at_point`` already
        resolves nesting by — and the same rule ``terrain_layers.world_floors``
        orders the LAYERS of the ground by. ``sorted`` is stable, so equal
        areas keep the caller's order.

        TARGET = the MEDIAN of :meth:`natural` over the footprint, sampled on
        the 2 m world lattice inside the outline (the guaranteed interior point
        alone where the outline is too small to catch one). It replaced the
        single interior probe of the old pass: a probe is decided by whatever
        the micro-relief happens to do at one square metre, a median has to be
        outvoted by half the plot.

        RAMP = :data:`PLATEAU_RAMP_FACTOR` · √(area/π), clamped into
        [:data:`PLATEAU_RAMP_MIN_M`, :data:`PLATEAU_RAMP_MAX_M`] — and then
        WIDENED where the rim step demands it: with ``Δ`` the largest
        |target − natural| along the outline, the width is at least
        ``Δ / tan(35°)``, so the ramp of a place on a hillside gets long
        instead of vertical.
        """
        from app.core.world_geometry import (polygon_area, polygon_distance,
                                             polygon_interior_point,
                                             world_to_local)
        usable: List[Tuple[float, float, float, float,
                           List[Tuple[float, float]],
                           Tuple[float, float, float, float]]] = []
        for fp, box in _boxed_footprints(footprints):
            cx, cz, yaw, points = float(fp[0]), float(fp[1]), float(fp[2]), \
                fp[3]
            if polygon_interior_point(points) is None:
                # A degenerate outline (all points on one line) encloses
                # nothing: no square metre to stand on, nothing to level.
                continue
            usable.append((polygon_area(points), cx, cz, yaw, points, box))
        ordered = sorted(usable, key=lambda entry: -entry[0])
        out: List[PlateauStamp] = []
        tan_max = math.tan(math.radians(PLATEAU_MAX_SLOPE_DEG))
        for area, cx, cz, yaw, points, box in ordered:
            samples: List[float] = []
            step = TILE_STEP_M
            i0 = int(math.floor(box[0] / step))
            i1 = int(math.ceil(box[2] / step))
            j0 = int(math.floor(box[1] / step))
            j1 = int(math.ceil(box[3] / step))
            # A very large plot is sampled on a coarser lattice rather than on
            # every one of its (possibly millions of) 2 m points — the median
            # of a plane does not get better for being asked more often.
            stride = max(1, int(math.ceil(
                math.sqrt(max(1.0, (i1 - i0 + 1) * (j1 - j0 + 1) / 4096.0)))))
            for j in range(j0, j1 + 1, stride):
                pz = j * step
                for i in range(i0, i1 + 1, stride):
                    px = i * step
                    lx, lz = world_to_local(px, pz, cx, cz, yaw)
                    if polygon_distance(lx, lz, points) <= 0.0:
                        samples.append(self.natural(px, pz))
            if not samples:
                inner = polygon_interior_point(points)
                from app.core.world_geometry import local_to_world
                wx, wz = local_to_world(inner[0], inner[1], cx, cz, yaw)
                samples.append(self.natural(wx, wz))
            h0 = _median(samples)
            width = min(max(PLATEAU_RAMP_FACTOR * math.sqrt(area / math.pi),
                            PLATEAU_RAMP_MIN_M), PLATEAU_RAMP_MAX_M)
            from app.core.world_geometry import polygon_local_to_world
            world_ring = polygon_local_to_world(points, cx, cz, yaw) or []
            drop = 0.0
            for px, pz in _rim_samples(world_ring):
                drop = max(drop, abs(h0 - self.natural(px, pz)))
            if tan_max > 0 and SMOOTHSTEP_PEAK * drop > tan_max * width:
                width = SMOOTHSTEP_PEAK * drop / tan_max
            out.append((cx, cz, yaw, points, box, h0, width))
        return out

    def plateau_ramp_box(self, index: int
                         ) -> Tuple[float, float, float, float]:
        """The world box a plateau stamp can write into — its outline PLUS its
        ramp. What the grid has to cover, and what the index has to list."""
        _cx, _cz, _yaw, _pts, box, _h0, width = self.plateaus[index]
        return _grown(box, width)

    # ── h_final ─────────────────────────────────────────────────────────

    def final(self, x: float, z: float) -> float:
        """``h_final`` at one point — the whole pipeline, in order.

        areas → micro-relief → water carve → plateaus. Every step is metre
        parametrised, so this answer does not know and cannot know which
        lattice (if any) it is being sampled on.

        THREE STEPS SINCE v8 (K-A E6). A fourth ran between the carve and the
        plateaus — the bank clamp, which held the ground in the shore band
        OUTSIDE a polygon a lip above the mirror. It was the mesh era's other
        half of the shore, and the lift (E3) makes it moot: ground under the
        mirror at the rim is drawn AS the mirror, so a dipping bank is a bed,
        not water standing in the air. The carve is now the only thing a water
        does to ``h_final``, and it only ever writes INSIDE its own outline.
        """
        h = self.natural(x, z)
        h = self._carve(h, x, z)
        return self._stamp(h, x, z)

    def _carve(self, h: float, x: float, z: float) -> float:
        """The water stamp: ``h = min(h, level_at(x,z) − depth_profile(d))``.

        ``d`` is the distance from the point to the polygon OUTLINE, so the
        profile is 0 at the rim and smoothsteps to the full depth
        ``shore_ramp_m`` metres inside. MIN, never assignment: a rock rising
        out of a lake stays where it is only if it is already below the
        mirror — anything above is cut, which is precisely the invariant.

        THE LEVEL IS LOCAL (W1). It is ``water_level_at`` of this area's
        profile, so a river's bed follows its own tilted mirror down the valley
        instead of hanging from one plane; for still water the profile answers
        the same number everywhere and this is literally the old expression. The
        invariant grows with it: past the shore ramp the second argument of the
        ``min`` is ``level_at(x,z) − depth``, so ``h ≤ level_at(x,z) − ε`` holds
        POINTWISE, not against an average.

        ONLY WHERE THE WATER IS ON TOP (v11). A water with land painted over it
        (:func:`water_areas_covered`) carves only its OPEN part, and ``d`` is
        the distance to that part's waterline — the island's edge included — so
        the bed rises to an island exactly as it rises to a rim. Waters stacked
        on waters still all take part in the ``min``: shallows painted over a
        sea keep the sea's deeper bed, as before.
        """
        if not self.water:
            return h
        fast = self._water_fast
        for idx in self._water_index.at(x, z):
            ring, water_profile, depth, ramp, _factor, _kind, shape = fast[idx]
            if shape is None:
                if not ring or not _inside_ring(x, z, ring):
                    continue
                edge = (_ring_edge_distance(x, z, ring) if ramp > 0.0
                        else 0.0)
            else:
                # LAND PAINTED OVER THIS WATER (2026-10-02): no carve where it
                # lies, and the shore ramp runs up to ITS edge as well.
                if not shape.wet(x, z):
                    continue
                edge = shape.edge_distance(x, z, ramp) if ramp > 0.0 else 0.0
            if ramp <= 0.0:
                profile = depth
            else:
                profile = depth * smoothstep(edge / ramp)
            bed = water_level_at(water_profile, x, z) - profile
            if bed < h:
                h = bed
        return h

    def _stamp(self, h: float, x: float, z: float) -> float:
        """The plateau stamps, in their order (largest area first).

        Inside the outline the answer IS the target height. Outside it the
        ramp blends back over ``width`` metres — and it blends against the
        height the pipeline holds SO FAR, not against the untouched landscape,
        so a hut inside a village square walks down onto the square's plateau
        instead of down to the hillside underneath both.
        """
        if not self.plateaus:
            return h
        fast = self._plateau_fast
        for idx in self._plateau_index.at(x, z):
            cx, cz, cos_y, sin_y, ring, h0, width = fast[idx]
            dx, dz = x - cx, z - cz
            lx = dx * cos_y - dz * sin_y
            lz = dx * sin_y + dz * cos_y
            if not ring:
                continue
            if _inside_ring(lx, lz, ring):
                h = h0
                continue
            d = _ring_edge_distance(lx, lz, ring)
            if d < width:
                h = h0 + (h - h0) * smoothstep(d / width)
        return h

    # ── what the model REACHES ──────────────────────────────────────────

    def shaped_bounds(self) -> Optional[Tuple[float, float, float, float]]:
        """The union box of everything that can move a height away from 0 —
        or None for a world that shapes nothing.

        Height areas, relief-CARRYING painted areas, water polygons plus their
        DILATION RING and every plateau's outline plus its ramp. It is a
        SUPERSET of "where the ground is not flat", which is the property the
        tile index and the grid growth both hang on: outside it the world is
        answered 0 without rastering anything.

        THE WATER BOX IS GROWN BY :data:`WATER_RASTER_DILATION_M` (v8, K-A E6),
        and no longer by ``shore_ramp_m``. The ramp was the bank clamp's reach
        and the clamp is gone; what a water still writes outside its own rim is
        the raster's ring, and a tile that the ring reaches into has to be
        INDEXED or the ring stops at a tile border — which is exactly the
        bilinear defect :data:`WATER_RASTER_DILATION_STEPS` exists to rule out.
        The old grown-by-ramp box never covered it (a legal ``shore_ramp_m`` of
        0 grew nothing at all); this one covers it by construction.
        """
        boxes = self.shaped_boxes()
        return _union(boxes) if boxes else None

    def shaped_boxes(self) -> List[Tuple[float, float, float, float]]:
        """Every box of :meth:`shaped_bounds`, unmerged — the tile index reads
        these one by one so a hut 1.6 km away indexes its own tile and not the
        whole rectangle between."""
        boxes = [b for _a, b in self.boxes]
        boxes += [e[2] for e in self.relief if e[1] is not None]
        boxes += [_grown(w[1], WATER_RASTER_DILATION_M) for w in self.water]
        boxes += [self.plateau_ramp_box(i) for i in range(len(self.plateaus))]
        return boxes

    def grid(self, origin_x: float, origin_z: float, step: float,
             cols: int, rows: int) -> List[List[float]]:
        """:meth:`final` over one window of a lattice — the ONE way a grid is
        made in this module.

        A WINDOW IS ITS ORIGIN, ITS STEP AND ITS SIZE, nothing else. It may lie
        anywhere and may be smaller than an area; what a point outside it does
        is not this function's business, because there is no window state to
        get wrong any more.
        """
        if cols < 1 or rows < 1 or step <= 0:
            return [[0.0] * max(cols, 0) for _ in range(max(rows, 0))]
        final = self.final
        out: List[List[float]] = []
        for j in range(rows):
            pz = origin_z + j * step
            out.append([final(origin_x + i * step, pz)
                        for i in range(cols)])
        return out

    # ── the water raster (K-A E1) ───────────────────────────────────────

    def water_at(self, x: float, z: float
                 ) -> Optional[Tuple[float, float, float, float, str]]:
        """THE WATER AT ONE POINT — ``(level, flow_x, flow_z, sd, kind)``, or
        None for dry ground. The second pure function of this model.

        ``level`` is :func:`water_level_at` of the winning water's profile,
        evaluated AT THIS POINT; ``flow`` is :func:`water_flow_at` of the same
        profile, scaled by that water's flow factor. Both are the very
        expressions the mirror mesh evaluated per vertex — the raster is that
        surface SAMPLED instead of triangulated, which is the whole of K-A.

        WHICH WATER WINS, in two passes and in this order:

        1. the TOPMOST water whose OUTLINE CONTAINS the point — "the last
           painted area wins", the rule :meth:`_kind_at` resolves the ground
           with, so two overlapping lakes answer the same way here as their
           kinds do there;
        2. failing that, the topmost water whose outline lies within
           :data:`WATER_RASTER_DILATION_M` — the DILATION.

        LAND PAINTED OVER A WATER ENDS IT (v11). For a water with covers
        (:func:`water_areas_covered`) "contains" means its OPEN part, and both
        the dilation test and the ``sd`` below measure against that part's
        waterline — so a point under an island is dry, the ring reaches the
        usual few metres in under the island with a negative ``sd``, and the
        zero level set is the island's painted edge.

        AUTHORSHIP BEATS DILATION, which is why it is two passes and not one:
        the ring outside a river is a filter fix, and a point that really lies
        in a lake must read the lake even when a river painted later reaches
        past it. Inside the ring alone the same top-most rule then decides.

        THE DILATED VALUE IS THE FUNCTION CONTINUED, not the rim value carried
        outward. ``water_level_at`` is defined everywhere (it is a projection
        onto a polyline plus a clamp), so a ring point gets the mirror the
        profile would have there — which is exactly what makes the bilinear mix
        inside the outline reproduce the profile instead of bending toward a
        border value. It is deliberately NOT the rim value at the NEAREST
        OUTLINE POINT — the rule the retired bank clamp used, because that one
        was a statement about the GROUND beside the water and had to hold an
        end level from running sideways across the landscape. This is the
        analytic continuation of one field and has no landscape in it at all.

        ``sd`` IS THE FOURTH NUMBER SINCE v9 (finding F-A): the SIGNED distance
        to the outline of the very water the other three come from — ``+d``
        inside it, ``−d`` in its dilation ring, and the zero level set is the
        authored outline itself. It is the winning water's own distance and not
        a maximum over all of them, for the same reason the level is the winning
        water's: "the topmost painted area wins" is ONE decision, taken once
        above, and every channel of this tuple is that water's. Two overlapping
        lakes therefore answer the top one's distance to ITS outline, which is
        ``> 0`` wherever the point is inside it — and a point inside the lower
        one only is never reached by the upper one's pass at all.

        IT COSTS ONE MORE RING WALK on the inside branch, and nothing on the
        ring branch (there the distance is already measured to decide the
        branch). That is the price of the only field that can say "inside the
        painted water" without asking the ground compositor, whose mask names
        the topmost painted KIND — the BED under a lake with a ``bed_kind``, not
        the water — and therefore answered "no water here" over whole lakes.

        ``kind`` IS THE FIFTH ANSWER SINCE v10 (the second half of F-A): the
        painted kind of the very water the other four come from. It is the
        winning water's for exactly the reason the level and the ``sd`` are —
        "the topmost painted water wins" is ONE decision, taken once above, and
        every channel of this tuple is that water's. The renderer's whole LOOK
        table (tint, wavelength, still and flowing speed, opaque depth) is keyed
        by kind, and the ground compositor's mask cannot supply that key: it
        names the topmost painted kind of the GROUND, which over a lake with a
        ``bed_kind`` is the bed. (A forest painted ABOVE a river was the other
        example until v11; since then that ground is dry forest.)
        """
        if not self.water:
            return None
        fast = self._water_fast
        candidates = self._water_raster_index.at(x, z)
        for idx in reversed(candidates):
            ring, profile, _depth, _ramp, factor, kind, shape = fast[idx]
            if shape is None:
                if ring and _inside_ring(x, z, ring):
                    return (*_water_sample(profile, x, z, factor),
                            _ring_edge_distance(x, z, ring), kind)
            elif shape.wet(x, z):
                return (*_water_sample(profile, x, z, factor),
                        shape.edge_distance(x, z), kind)
        for idx in reversed(candidates):
            ring, profile, _depth, _ramp, factor, kind, shape = fast[idx]
            if not ring:
                continue
            if shape is None:
                edge = _ring_edge_distance(x, z, ring)
            else:
                # Capped above the ring's reach: below the cap the answer is
                # the exact distance, at the cap it is "too far".
                edge = shape.edge_distance(x, z,
                                           2.0 * WATER_RASTER_DILATION_M)
            if edge <= WATER_RASTER_DILATION_M:
                return (*_water_sample(profile, x, z, factor), -edge, kind)
        return None

    def water_raster(self, origin_x: float, origin_z: float, step: float,
                     cols: int, rows: int
                     ) -> Optional[Tuple[List[List[Optional[float]]],
                                         List[List[float]],
                                         List[List[float]],
                                         List[List[Optional[float]]],
                                         List[str],
                                         List[List[int]]]]:
        """:meth:`water_at` over one window — ``(level, flow_x, flow_z, sd,
        kinds, kind_idx)``, or None when the window carries no water at all.

        The water twin of :meth:`grid`, and the same statement about windows:
        the origin, the step and the size are all there is, so a tile is a
        WINDOW of the one water field rather than a raster of its own.

        ``level[j][i]`` is None where the point is neither inside a water nor in
        its dilation ring — the DRY SENTINEL, and the only mask this raster has.
        ``sd[j][i]`` is None on exactly those texels and carries the signed
        distance to the authored outline everywhere else (v9). ``flow`` is
        (0, 0) where the level is None, which is what "still" already means to
        every reader of a flow vector, so the arrays need no second sentinel
        between them.

        ── THE KIND, AS A PALETTE AND AN INDEX GRID (v10) ─────────────────────
        ``kinds`` is this WINDOW's own palette — every painted water kind the
        window really touches, in the order it was first met, and never the
        world's whole list. ``kind_idx[j][i]`` indexes it and names the kind of
        the very water ``level[j][i]`` comes from.

        A PALETTE AND NOT A STRING PER TEXEL, because a 129 × 129 lattice of
        repeated kind names is a hundred kilobytes of the same handful of words:
        a tile carries one or two waters, so the palette is one or two entries
        and the grid is small integers. It is also exactly what a renderer needs
        — an INDEX is what indexes a look table.

        ``kind_idx`` IS 0 WHERE ``level`` IS None and means nothing there. Not a
        null sentinel: the grid is read as an integer and it is only ever read
        where the level says there is water, so a second sentinel would be a
        second mask saying what the first one already says — and would force
        every reader to carry a nullable integer through a texture that has no
        room for one.

        NONE FOR A DRY WINDOW, not six arrays of sentinels: most tiles of most
        worlds carry no water, and a tile that says nothing about water is the
        same statement as an unindexed tile saying nothing about height.

        ── THE FLOW IS BLURRED, AND THE WINDOW IS SAMPLED WITH A MARGIN (v9) ──
        The shipped flow is a separable box of radius :data:`WATER_FLOW_BLUR_M`
        over the raw field — the medial-axis fix of finding F-C, argued at that
        constant. A box needs its neighbours, so the raw field is sampled over a
        window GROWN by the blur radius and cropped back afterwards: blurring a
        tile against its own clamped edge would make the answer depend on which
        tile a point is read from, and the whole point of § G1 is that it cannot.
        The margin costs (129 + 2r)² instead of 129² samples per tile — 6,3 % at
        r = 2 — and it buys a field that is seamless across tile borders by
        construction rather than by inspection.

        THE LEVEL AND THE sd ARE NOT BLURRED. Both are read for a THRESHOLD (the
        lift fires at ``sd ≥ 0``, the vertex lands on ``max(h, level)``), and a
        blur would move the waterline off the authored outline and pull the
        mirror toward the ring's continued values. Only the flow is read as a
        DIRECTION, and only a direction has a frame to be jumpy in.
        """
        if not self.water or cols < 1 or rows < 1 or step <= 0:
            return None
        # The blur radius in TEXELS of this window's own step. Metre-anchored,
        # so a finer or coarser lattice smooths the same 8 m of world; floored,
        # because a texel is the unit a box can be written in, and 0 for a step
        # so coarse that one texel already spans the whole blur.
        radius = min(int(WATER_FLOW_BLUR_M // step), _WATER_FLOW_BLUR_MAX_STEPS)
        pad = max(radius, 0)
        water_at = self.water_at
        pcols = cols + 2 * pad
        prows = rows + 2 * pad
        px0 = origin_x - pad * step
        pz0 = origin_z - pad * step
        level: List[List[Optional[float]]] = []
        sd: List[List[Optional[float]]] = []
        raw_x: List[List[float]] = []
        raw_z: List[List[float]] = []
        # The KIND per PADDED texel, as the raw name — cropped and turned into a
        # palette below. It rides the padded pass because it is read off the same
        # `water_at` answer as the other four; nothing blurs it (see the crop).
        raw_kind: List[List[str]] = []
        wet = False
        for j in range(prows):
            pz = pz0 + j * step
            lrow: List[Optional[float]] = []
            srow: List[Optional[float]] = []
            xrow: List[float] = []
            zrow: List[float] = []
            krow: List[str] = []
            inner_row = pad <= j < pad + rows
            for i in range(pcols):
                found = water_at(px0 + i * step, pz)
                if found is None:
                    lrow.append(None)
                    srow.append(None)
                    xrow.append(0.0)
                    zrow.append(0.0)
                    krow.append("")
                    continue
                if inner_row and pad <= i < pad + cols:
                    wet = True
                lrow.append(found[0])
                xrow.append(found[1])
                zrow.append(found[2])
                srow.append(found[3])
                krow.append(found[4])
            level.append(lrow)
            sd.append(srow)
            raw_x.append(xrow)
            raw_z.append(zrow)
            raw_kind.append(krow)
        if not wet:
            return None
        # THE KIND IS NEVER BLURRED AND NEVER MIXED — it is a NAME, and the mean
        # of two names is not a name. It is cropped exactly as the level and the
        # sd are, and the client reads it with a NEAREST tap for the same reason:
        # at the border between two waters of different kinds the answer has to
        # be one of the two, and nearest is which of the two the texel is.
        kinds: List[str] = []
        index: Dict[str, int] = {}
        kind_idx: List[List[int]] = []
        for krow in _crop(raw_kind, pad, cols, rows):
            row: List[int] = []
            for name in krow:
                # A dry texel indexes 0 and means nothing: `level` is None there
                # and no reader looks. See the docstring.
                if not name:
                    row.append(0)
                    continue
                at = index.get(name)
                if at is None:
                    at = len(kinds)
                    index[name] = at
                    kinds.append(name)
                row.append(at)
            kind_idx.append(row)
        # A window whose every wet texel carries an unnamed kind (a water area
        # painted with no kind at all) still needs a palette to index, so the
        # empty name gets the one entry rather than the grid pointing nowhere.
        if not kinds:
            kinds = [""]
        return (_crop(level, pad, cols, rows),
                _box_blur(raw_x, pad, radius, cols, rows),
                _box_blur(raw_z, pad, radius, cols, rows),
                _crop(sd, pad, cols, rows),
                kinds, kind_idx)


def build_model(areas: Sequence[Dict[str, Any]] = (),
                footprints: Sequence["Footprint"] = (),
                terrain_areas: Sequence[Dict[str, Any]] = (),
                terrain_catalog: Optional[Dict[str, Dict[str, Any]]] = None,
                water_flow_speeds: Optional[Dict[str, float]] = None,
                ) -> HeightModel:
    """A :class:`HeightModel` from the raster inputs — pure, no DB.

    The argument order of :func:`rasterize`, so a smoke run can build a world
    out of literals and ask it anything. ``water_flow_speeds`` is the fifth
    input the water raster added (K-A E1): kind -> that kind's ``flow_speed``
    dial in m/s, out of the SURFACE library. Nothing about the HEIGHTS depends
    on it — it only scales the raster's flow vectors — and leaving it out is
    the default kind speed for every water, which is what every world that has
    not touched the dial gets anyway.
    """
    return HeightModel(areas=areas, terrain_areas=terrain_areas,
                       terrain_catalog=terrain_catalog, footprints=footprints,
                       water_flow_speeds=water_flow_speeds)


def rasterize(areas: Sequence[Dict[str, Any]],
              step_m: float = 0.0,
              footprints: Sequence[Footprint] = (),
              terrain_areas: Sequence[Dict[str, Any]] = (),
              terrain_catalog: Optional[Dict[str, Dict[str, Any]]] = None,
              model: Optional[HeightModel] = None,
              ) -> Dict[str, Any]:
    """The whole world as ONE grid — pure, deterministic, no DB.

    THE OVERVIEW (v2, decision 2026-08-14), and only the distant view reads it:
    it is the one raster that may be COARSENED, and a rule asked at 32 m would
    judge a landscape nobody authored. Since E1 the coarsening no longer
    changes the landscape, only how finely it is sampled — every support point
    it keeps carries the number a tile carries there, because both are
    :meth:`HeightModel.final` (§ G1).

    ``footprints`` are the BUILT locations, each a :data:`Footprint`
    ``(cx, cz, yaw_deg, boundary points in local metres)`` out of
    ``models.heightfield.placed_footprints``. Since E1 there is no flag to
    set: a location that draws a built floor stamps its plot, one that does not
    leaves the landscape running through it (§ G5).

    ``terrain_areas`` + ``terrain_catalog`` are the painted ground and its type
    catalog, and they carry two things: the MICRO-RELIEF of a kind with hills
    and the WATER polygons that carve their own bed (§ G4). They are handed IN
    rather than read, because this function stays pure — the caller
    (:func:`get_field`) does the one DB read.

    THE GRID COVERS WHAT SHAPES THE GROUND and one ring beyond
    (:func:`_axis_origin`), so the whole border is 0 and "clamp outside the
    grid" means "the flat world". A world that shapes nothing at all answers an
    empty grid: a hundred places on an unpainted world stamp plateaus of 0 onto
    ground that is already 0, and a grid of zeros is a payload nobody needs.

    ``model`` lets a caller hand in a model it has already built (the payload
    path builds one per generation); without it one is built here.
    """
    if model is None:
        model = build_model(areas, footprints, terrain_areas, terrain_catalog)
    # What the LANDSCAPE reaches — the height areas, the relief-carrying
    # painted areas and the water polygons. The plateaus are handled apart
    # because a place far outside all of that stamps 0 onto 0 and must not
    # stretch the grid across the world to do it.
    world_boxes = ([b for _a, b in model.boxes]
                   + [e[2] for e in model.relief if e[1] is not None]
                   + [w[1] for w in model.water])
    if not world_boxes:
        return {"origin_x": 0.0, "origin_z": 0.0,
                "step_m": step_m or DEFAULT_STEP_M,
                "rows": 0, "cols": 0, "heights": []}
    area_bounds = _union(world_boxes)
    ramp_boxes = [model.plateau_ramp_box(i)
                  for i in range(len(model.plateaus))]
    bounds = _union([area_bounds]
                    + [b for b in ramp_boxes if _overlaps(b, area_bounds)])
    step = float(step_m) if step_m and step_m > 0 else _step_for(bounds)
    min_x, min_z, max_x, max_z = bounds
    origin_x = _axis_origin(min_x, step)
    origin_z = _axis_origin(min_z, step)
    cols = _axis_points(min_x, max_x, step)
    rows = _axis_points(min_z, max_z, step)
    heights = model.grid(origin_x, origin_z, step, cols, rows)
    return {"origin_x": round(origin_x, 3), "origin_z": round(origin_z, 3),
            "step_m": step, "rows": rows, "cols": cols,
            "heights": [[round(v, 3) for v in row] for row in heights]}


# ── Tiles: the fine ground the RULES read ───────────────────────────────

#: Edge of one height tile, in metres. 256 is a multiple of
#: :data:`TILE_STEP_M`, which is the whole requirement: a tile's support
#: points are then global lattice points and a tile is a WINDOW of the one
#: world grid rather than a grid of its own. It is also a sensible parcel —
#: 129 × 129 points, a few milliseconds to raster, about a hundred kilobytes
#: to ship.
TILE_M = 256.0

#: Support points per tile axis — the edges INCLUDED, so tile (tx, tz) covers
#: ``[tx·256, (tx+1)·256]`` closed and the point on a seam exists in both
#: neighbours. That duplication is deliberate: bilinear sampling inside a tile
#: never needs a point from the tile next door (so a client may hold any subset
#: it likes), and the shared points guarantee the ground is continuous across
#: the seam instead of merely nearly so.
TILE_POINTS = int(TILE_M / TILE_STEP_M) + 1


def tile_key(x: float, z: float) -> Tuple[int, int]:
    """The tile a world point belongs to — ``floor((x, z) / TILE_M)``.

    A point ON a seam belongs to the tile EAST/SOUTH of it, which is the same
    half-open rule the nav grid uses for its cells. Both tiles carry that point
    with the same height, so nothing depends on the choice.
    """
    return (int(math.floor(float(x) / TILE_M)),
            int(math.floor(float(z) / TILE_M)))


def tiles_of_box(box: Tuple[float, float, float, float]
                 ) -> List[Tuple[int, int]]:
    """Every tile an axis-aligned box reaches into, seams included."""
    tx0, tz0 = tile_key(box[0], box[1])
    tx1, tz1 = tile_key(box[2], box[3])
    return [(tx, tz) for tx in range(tx0, tx1 + 1)
            for tz in range(tz0, tz1 + 1)]


def tile_index_from(areas: Sequence[Dict[str, Any]] = (),
                    footprints: Sequence[Footprint] = (),
                    terrain_areas: Sequence[Dict[str, Any]] = (),
                    terrain_catalog: Optional[Dict[str, Dict[str, Any]]]
                    = None,
                    model: Optional[HeightModel] = None,
                    ) -> frozenset:
    """Which tiles the world has a ground in — pure, no DB (v2, 2026-08-14).

    PURE BOX COVERAGE, and nothing finer: a tile is indexed when a height
    area's box, a relief-carrying terrain area's box, a WATER polygon's box or
    a plateau's outline PLUS ITS RAMP reaches into it. A polygon that only
    clips the corner of a tile still indexes the whole tile — the answer is
    "there may be ground here", and the raster then says what it is.

    OUTSIDE THE INDEX THE WORLD IS FLAT, which is the property everything else
    hangs on (:func:`world_height` answers 0.0 there without rastering
    anything), so the list has to be a SUPERSET of everywhere a height can be
    non-zero. It is: every one of the four writes only inside its own box, and
    the plateau box already carries the ramp — which since E1 is a METRE width
    off the stamp itself (§ G5) and not "one cell of whatever grid".

    A PLATEAU OUT IN THE FLAT WORLD IS DROPPED. Its target height is the median
    of the natural ground under it, i.e. 0 out there, and its ramp then blends
    0 into 0 — it writes nothing anywhere and needs no tile. The test is
    against the box of everything that shapes the LANDSCAPE, so a hut 1.6 km
    from the nearest painted thing costs no tile at all.

    THE ARGUMENTS ARE :func:`rasterize`'s, deliberately — the index and the
    grid have to be built from the same four inputs or they will disagree
    about where the ground is. Handing in a ``model`` skips the rebuild.
    """
    if model is None:
        model = build_model(areas, footprints, terrain_areas, terrain_catalog)
    world_boxes = ([b for _a, b in model.boxes]
                   + [e[2] for e in model.relief if e[1] is not None]
                   + [w[1] for w in model.water])
    if not world_boxes:
        # Nothing shapes the ground: no tile, exactly as the overview returns
        # an empty grid.
        return frozenset()
    area_bounds = _union(world_boxes)
    boxes = list(world_boxes)
    boxes += [b for b in (model.plateau_ramp_box(i)
                          for i in range(len(model.plateaus)))
              if _overlaps(b, area_bounds)]
    keys: List[Tuple[int, int]] = []
    for box in boxes:
        keys.extend(tiles_of_box(box))
    return frozenset(keys)


def rasterize_tile(
        tx: int, tz: int,
        areas: Sequence[Dict[str, Any]],
        footprints: Sequence[Footprint] = (),
        terrain_areas: Sequence[Dict[str, Any]] = (),
        terrain_catalog: Optional[Dict[str, Dict[str, Any]]] = None,
        model: Optional[HeightModel] = None,
        water_flow_speeds: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """ONE 256 m tile of the world ground as a grid — pure, no DB.

    The same payload shape :func:`sample_height` reads and the same shape the
    overview has, only with a fixed window: origin ``(tx·256, tz·256)``, step
    :data:`TILE_STEP_M`, 129 × 129 points. It takes the very inputs
    :func:`rasterize` takes, for the same reason: purity, so a smoke run can
    build a world out of literals.

    IT IS A WINDOW OF THE ONE FUNCTION, NOT A SECOND OPINION. Both go through
    :meth:`HeightModel.grid` over the world-anchored lattice, so the two carry
    the same number at every shared point — seams, plateau ramps and shore
    ramps included, and at ANY step, because since E1 nothing in the bake
    measures in grid cells (§ G1).

    NO FOOTPRINT IS FILTERED OUT HERE. A stamp whose centre lies in the tile
    next door still ramps into this one, and the ORDER of the stamps decides on
    overlap — dropping a member of that chain would let a wide plateau show
    through where a narrow one flattened it.

    SINCE K-A E1 IT CARRIES A SECOND FIELD, on the same lattice and in the same
    window: ``water`` = ``{"level", "sd", "kinds", "kind_idx", "flow_x",
    "flow_z"}``, out of :meth:`HeightModel.water_raster` (``sd`` since v9, the
    kind palette since v10). The key is ABSENT for a
    tile without a drop of water in it, which is most tiles of most worlds — the
    additive shape § A16.5 asks for, and a client that only reads ``heights``
    sees the payload it always saw.
    """
    if model is None:
        model = build_model(areas, footprints, terrain_areas, terrain_catalog,
                            water_flow_speeds)
    origin_x = tx * TILE_M
    origin_z = tz * TILE_M
    heights = model.grid(origin_x, origin_z, TILE_STEP_M,
                         TILE_POINTS, TILE_POINTS)
    tile: Dict[str, Any] = {
        "origin_x": origin_x, "origin_z": origin_z,
        "step_m": TILE_STEP_M,
        "rows": TILE_POINTS, "cols": TILE_POINTS,
        "heights": [[round(v, 3) for v in row] for row in heights]}
    water = water_raster_payload(model.water_raster(
        origin_x, origin_z, TILE_STEP_M, TILE_POINTS, TILE_POINTS))
    if water is not None:
        tile["water"] = water
    return tile


def water_raster_payload(raster: Optional[Tuple[List[List[Optional[float]]],
                                                List[List[float]],
                                                List[List[float]],
                                                List[List[Optional[float]]],
                                                List[str],
                                                List[List[int]]]]
                         ) -> Optional[Dict[str, Any]]:
    """One :meth:`HeightModel.water_raster` answer as the numbers a client
    reads — or None for a window without water.

    ``level`` is rounded like ``heights`` (a millimetre, which is two orders
    under the shallowest legal bed) and keeps ``null`` for dry. The flow
    components are rounded like the profile's ``dir_x``/``dir_z`` (1e-6), which
    is a micrometre per metre of direction — far under what a ripple can show.

    ``sd`` IS ROUNDED AND MASKED LIKE ``level`` (v9) and is always shipped where
    the raster exists: it is the field the renderer's LIFT and its water SHADING
    both gate on, so a wet tile without it is a tile that cannot be drawn. A
    millimetre of distance is three orders under the half-metre band the shading
    feathers the waterline over.

    THE FLOW ARRAYS ARE OMITTED WHERE THERE IS NO FLOW, and that is not a
    micro-optimisation: every STILL water — every lake, every ice sheet — has
    a one-knot axis and therefore an exactly zero flow everywhere
    (:func:`water_flow_at`), so a lake tile would otherwise ship two full
    lattices of zeros, doubling its payload to say nothing. Their absence reads
    as "(0, 0) everywhere", which is the same statement the zeros made. The
    BLUR cannot turn a still water into a flowing one — a box over zeros is
    zero — so the test still answers exactly "does this window flow".

    ``kinds`` + ``kind_idx`` ARE ALWAYS SHIPPED where the raster exists (v10),
    and neither is rounded or masked: the palette is a list of names and the
    grid is small integers. They are what a renderer indexes its per-kind LOOK
    table by — the tint, the wavelength, the two speed dials, the opaque depth —
    so a wet tile without them is a tile whose water can be lifted but not
    drawn, exactly as one without ``sd`` is.
    """
    if raster is None:
        return None
    level, flow_x, flow_z, sd, kinds, kind_idx = raster
    out: Dict[str, Any] = {
        "level": [[None if v is None else round(v, 3) for v in row]
                  for row in level],
        "sd": [[None if v is None else round(v, 3) for v in row]
               for row in sd],
        "kinds": list(kinds),
        "kind_idx": [list(row) for row in kind_idx]}
    if any(v for row in flow_x for v in row) or any(v for row in flow_z
                                                    for v in row):
        out["flow_x"] = [[round(v, 6) for v in row] for row in flow_x]
        out["flow_z"] = [[round(v, 6) for v in row] for row in flow_z]
    return out


# ── The pyramid: what a coarser lattice costs (§ G2) ────────────────────

def mip_error(heights: Sequence[Sequence[float]], step_m: float,
              level_m: float) -> float:
    """Largest vertical error, in metres, of drawing ``level_m`` instead of the
    base lattice this array stands on.

    THE MIP LATTICE IS A SUBSET OF THE BASE LATTICE — ``level_m`` is a multiple
    of ``step_m`` and divides the array — so the coarse level needs no second
    evaluation of anything: it IS these values, every ``stride``-th one. That
    is purity paying for itself (§ G1); with the old raster-dependent bake a
    coarser grid was a different landscape and the difference could not be
    called an error at all.

    THE NUMBER IS AN EXACT BOUND, not a sample. Both fields are bilinear
    inside one base cell — the coarse one because a bilinear function stays
    bilinear on a sub-rectangle — so their difference is bilinear there too,
    and a bilinear function on a rectangle takes its extremes AT THE CORNERS.
    The maximum over the base support points is therefore the maximum over the
    whole tile, continuum included.

    An array too small for the level, or a level that is not a whole number of
    steps, answers 0.0: there is no coarser lattice to compare against.
    """
    rows = len(heights)
    cols = len(heights[0]) if rows and isinstance(heights[0], list) else 0
    if rows < 2 or cols < 2 or step_m <= 0 or level_m <= 0:
        return 0.0
    stride = int(round(level_m / step_m))
    if stride < 1 or abs(stride * step_m - level_m) > 1e-9:
        return 0.0
    if stride == 1:
        return 0.0
    if (rows - 1) % stride or (cols - 1) % stride:
        return 0.0
    worst = 0.0
    for j in range(rows):
        jc = min(j // stride, (rows - 1) // stride - 1)
        tz = (j - jc * stride) / stride
        row_n = heights[jc * stride]
        row_s = heights[(jc + 1) * stride]
        base = heights[j]
        for i in range(cols):
            ic = min(i // stride, (cols - 1) // stride - 1)
            tx = (i - ic * stride) / stride
            a = row_n[ic * stride]
            b = row_n[(ic + 1) * stride]
            c = row_s[ic * stride]
            d = row_s[(ic + 1) * stride]
            north = a + (b - a) * tx
            south = c + (d - c) * tx
            err = abs(north + (south - north) * tz - base[i])
            if err > worst:
                worst = err
    return worst


def tile_stats_from(tile: Dict[str, Any]) -> Dict[str, Any]:
    """``{"min", "max", "err"}`` of one rastered tile (§ G2).

    ``err`` is one number per entry of :data:`MIP_LEVELS_M`, in that order:
    the largest vertical distance between the tile drawn at that level and the
    tile drawn at the 2 m base. A CDLOD renderer picks its level from exactly
    this — "at this camera distance, how many metres of error may I buy" — and
    the water invariant of § G4 is stated against the coarsest one, so the two
    consumers of the pyramid read the same numbers.

    ``min``/``max`` are the tile's own extent, the other half a quadtree node
    needs (frustum and occlusion boxes).
    """
    heights = tile.get("heights") or []
    step = float(tile.get("step_m") or TILE_STEP_M)
    flat = [v for row in heights for v in row]
    return {
        "min": round(min(flat), 3) if flat else 0.0,
        "max": round(max(flat), 3) if flat else 0.0,
        "err": [round(mip_error(heights, step, level), 4)
                for level in MIP_LEVELS_M],
    }


# ── The cached world field ──────────────────────────────────────────────

#: Bumped by :func:`invalidate_cache`, i.e. by every authoring write. It is
#: what a cache hit is checked against, and checking it costs an integer
#: comparison — deliberately NOT the signature, which is a full read of every
#: area plus an md5 (1.4 ms, measured). ``ground_y`` runs on every walk report
#: and, from task 4 on, per nav CELL: a signature per call would be seconds per
#: route. The signature still decides whether the STORED raster may be used —
#: on a miss, where it costs nothing that matters.
_GENERATION = 0

#: (generation, field) of the field this process last built or loaded.
_CACHE: Optional[Tuple[int, Dict[str, Any]]] = None

#: (generation, inputs) — the four raster inputs, read once per generation.
#: The tiles are built lazily, so without this a tile miss would be a DB read,
#: and a route crossing five tiles would pay five of them mid-A*.
_TILE_INPUTS: Optional[Tuple[int, Tuple[List[Dict[str, Any]],
                                        List[Tuple[float, float, float,
                                                   float]],
                                        List[Dict[str, Any]],
                                        Dict[str, Dict[str, Any]],
                                        Dict[str, float]]]] = None

#: (generation, keys) of the tile index.
_TILE_INDEX: Optional[Tuple[int, frozenset]] = None

#: (generation, model) — THE world's height function for this generation
#: (§ G1). Built once, read by the overview, by every tile and by every mip
#: statistic, which is what makes "the same function at every density" a fact
#: of the process and not a hope: two models built from the same DB rows would
#: agree anyway (they are pure), but they would each pay for their own stamp
#: geometry — a plateau median is a few thousand height evaluations.
_MODEL: Optional[Tuple[int, "HeightModel"]] = None

#: (generation, sig, {(tx, tz): stats}) — the pyramid statistics per tile
#: (§ G2). Kept apart from :data:`_TILES` because they outlive the tile they
#: describe: the LRU may evict a 129² array long before a client stops asking
#: what its mip error was. THE SIGNATURE RIDES ALONG because the map is
#: preloaded from — and written back to — ``world_height_tile_stats``, which is
#: keyed by it (:func:`_stats_cache`).
_TILE_STATS: Optional[Tuple[int, str,
                            Dict[Tuple[int, int], Dict[str, Any]]]] = None

#: The tiles this process holds, keyed ``(generation, tx, tz)`` and ordered
#: least-recently-used FIRST. A plain OrderedDict rather than
#: ``functools.lru_cache``: the generation has to be able to drop the whole
#: cache at once, and a decorator that only knows its own arguments cannot.
_TILES: "OrderedDict[Tuple[int, int, int], Dict[str, Any]]" = OrderedDict()

#: How many tiles stay in the process. 128 tiles are 128 × 129² floats
#: ≈ 68 MB — the same footprint as the old 512 tiles at the 4 m step, and
#: the client's want-set (~28 tiles) stays well under the limit.
TILE_CACHE_MAX = 128

#: Guards the per-generation DERIVED caches above (`_MODEL`, `_TILE_INDEX`,
#: `_TILE_INPUTS`) while they are being FILLED. Reentrant because the fillers
#: call each other (`tile_index` → `world_model` → `_tile_inputs`).
#:
#: WHY IT EXISTS. The height routes answer from the threadpool (plain ``def``
#: endpoints), so several requests can miss the same cold cache in the same
#: millisecond. Every value here is a pure function of the generation, so a
#: double build was never WRONG — it was the stamp geometry (a median under
#: every plot) paid twice or more at once. The fast hit path never takes it.
_DERIVED_LOCK = threading.RLock()

#: Guards only the swap of the `_TILE_STATS` container to a new generation —
#: deliberately NOT held across :func:`get_tile`, which takes a tile lock and
#: then `_DERIVED_LOCK`; holding this one across that call would invert the
#: lock order and could deadlock.
_STATS_LOCK = threading.Lock()

#: One lock per tile key currently being rastered, plus the guard that hands
#: them out. Per TILE and not one global lock so two threads asking for two
#: DIFFERENT cold tiles still raster in parallel — the whole point of moving
#: the routes into the threadpool. Cleared with the caches on a generation
#: bump, so the dict never outgrows the world's tile count.
_TILE_LOCKS: Dict[Tuple[int, int, int], threading.Lock] = {}
_TILE_LOCKS_GUARD = threading.Lock()


def _tile_lock(key: Tuple[int, int, int]) -> threading.Lock:
    """The build lock of one tile key, created on first ask."""
    with _TILE_LOCKS_GUARD:
        lock = _TILE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _TILE_LOCKS[key] = lock
        return lock


def invalidate_cache() -> None:
    """Drop the cached field AND every cached tile (tests + authoring writes).

    THE ONE WAY the cache learns about a change. A writer that goes round
    ``app/models/heightfield`` — raw SQL against ``height_areas`` — leaves this
    process on a stale grid until it is called; that is the price of not
    hashing on the read path, and there is no such writer in the app.

    The tiles hang off the same generation counter as the overview, because
    they describe the same authored world: a hill painted into it moves both,
    and a tile that outlived its world would let a walker walk on a ground the
    picture no longer shows. Bumping the counter alone would already do it (it
    is part of every tile key); the caches are emptied as well so a long-lived
    process does not carry a dead generation around.
    """
    global _GENERATION, _CACHE, _TILE_INDEX, _TILE_INPUTS, _MODEL, _TILE_STATS
    _GENERATION += 1
    _CACHE = None
    _TILE_INDEX = None
    _TILE_INPUTS = None
    _MODEL = None
    _TILE_STATS = None
    _TILES.clear()
    with _TILE_LOCKS_GUARD:
        _TILE_LOCKS.clear()


def generation() -> int:
    """The cache generation of this process (:data:`_GENERATION`) — bumped
    by every :func:`invalidate_cache`. A consumer that caches something
    derived from the heights (the nav context) keys on it."""
    return _GENERATION


def get_field() -> Dict[str, Any]:
    """The current world heightfield, cached, with its ``sig``.

    Three levels, cheapest first: the process cache (an integer comparison),
    the raster stored in ``world_heightfield`` (a restart costs no rastering),
    and finally the raster itself, which is then stored. The stored row is only
    used when its signature still matches the areas — a grid that no longer
    describes what is authored is not a cache, it is a lie.

    THE RASTER'S INPUTS ARE READ HERE, all four of them: the height areas, the
    levelling placements, and (since 2026-08-13) the painted terrain plus its
    type catalog, which carry the micro-relief. ``height_sig`` hashes exactly
    the same four, so "the world changed" and "this grid is stale" stay one
    question.

    **The returned dict is SHARED — treat it as read-only.** Every caller gets
    the very object the cache holds, so mutating it (a plateau pass writing
    into ``heights``, task 4) would rewrite the world for everyone else and
    survive until the next authoring write. Build a new grid instead; the
    payload route only reads.
    """
    global _CACHE
    from app.models import heightfield as store
    cached = _CACHE
    if cached is not None and cached[0] == _GENERATION:
        return cached[1]
    # A cold overview costs a 0.39 s raster AND a row written back to the DB.
    # `/play/heightfield` answers from the threadpool, so two clients arriving
    # together would each pay it and each store their own copy of the same
    # grid; `_DERIVED_LOCK` is reentrant, which is what lets `world_model()`
    # below be called from inside it.
    with _DERIVED_LOCK:
        cached = _CACHE
        if cached is not None and cached[0] == _GENERATION:
            return cached[1]
        generation = _GENERATION
        sig = store.height_sig()
        stored = store.load_grid()
        if stored is not None and stored.get("sig") == sig:
            _CACHE = (generation, stored)
            return stored
        field = rasterize((), model=world_model())
        field["sig"] = sig
        try:
            store.store_grid(field)
        except Exception as exc:   # a cache that cannot be written is not fatal
            logger.warning("Could not store the rastered heightfield: %s", exc)
        _CACHE = (generation, field)
        return field


def current_step_m() -> float:
    """The grid step the world's relief is rastered at right now, in metres.

    THE ONE SOURCE OF THAT NUMBER FOR THE EDITOR (finding 14, 2026-08-13). The
    step is not a setting: it is :func:`_step_for`'s answer to the UNION BOX of
    everything that shapes the ground, doubled until the grid fits inside
    :data:`MAX_POINTS`. So one hill painted 16 km out coarsens the relief of the
    whole world — a measured case forced 4 m to 32 m — and the micro-relief of
    a 22 m patch, whose swells are 8…12 m wide, loses every support point it
    had and simply disappears. Nothing on screen said so.

    The editor shows it and warns when a save moves it, and it asks HERE rather
    than reimplementing the doubling: a second opinion about the raster is how
    the warning starts naming a step the world does not have.

    It costs what :func:`get_field` costs — a dict lookup on a warm cache, the
    stored raster on a cold one. That is why it is asked on the editor's
    routes, which are already waiting for a round trip, and nowhere near a
    poll.
    """
    step = get_field().get("step_m")
    return float(step) if step else DEFAULT_STEP_M


def cached_sig() -> Optional[str]:
    """Signature of the field this process holds, or None when it holds none.

    The ONE cheap way to ask "is what I have still the world?": it costs a
    dict lookup, while the answer it is compared against (``height_sig``) costs
    a full read of the areas and the placed locations. That asymmetry is the
    point — the check runs on WRITE paths (a location moved, and a location
    write happens for every rename and every room edit too), where paying for
    the question once is cheap and re-rastering blindly is not.
    """
    cached = _CACHE
    if cached is None or cached[0] != _GENERATION:
        return None
    return cached[1].get("sig")


def current_sig() -> str:
    """The world relief's signature — out of the WARM CACHE where there is one.

    The same answer as ``models.heightfield.height_sig``, and that identity is
    the point: whenever this process holds the current field, the signature it
    was built from IS the current one — every writer of a height area and every
    writer of a placement drops the cache first (:func:`invalidate_cache` via
    ``_invalidate`` / ``note_world_write``), so a warm cache cannot hold a
    signature the world has moved past.

    THE READ PATH IS WHY IT EXISTS. ``build_worldmap_payload`` carries the
    signature on a 3-second poll, per client — and ``height_sig`` costs a full
    read of every area PLUS a full ``list_locations()`` PLUS an md5 (1.4 ms
    measured on the areas alone), for an answer that only changes when somebody
    edits the world. Here it is a dict lookup.

    A COLD cache falls back to the full computation and deliberately does NOT
    build the field: a poll is not the place to pay for a raster (0.39 s for a
    full-budget square, measured). Then it costs exactly what it always did.
    """
    cached = cached_sig()
    if cached is not None:
        return cached
    from app.models import heightfield as store
    return store.height_sig()


def _tile_inputs() -> Tuple[List[Dict[str, Any]],
                            List[Tuple[float, float, float, float]],
                            List[Dict[str, Any]],
                            Dict[str, Dict[str, Any]],
                            Dict[str, float]]:
    """The raster inputs, read ONCE per generation.

    The same ones :func:`get_field` reads and ``height_sig`` hashes — height
    areas, levelling placements, painted terrain, the type catalog and (since
    the water raster, K-A E1) the per-kind flow speed out of the surface
    library — kept here because the tiles are built ON DEMAND: without it a tile
    miss would be a handful of DB reads, and those misses happen in the middle
    of a route, of a walk report, of an A* expansion. With it a miss is
    arithmetic.
    """
    global _TILE_INPUTS
    cached = _TILE_INPUTS
    if cached is not None and cached[0] == _GENERATION:
        return cached[1]
    generation = _GENERATION
    from app.core.terrain_types import effective_catalog, ground_areas
    from app.models import heightfield as store
    from app.models.terrain import list_areas
    catalog = effective_catalog()
    data = (store.list_height_areas(), store.placed_footprints(),
            ground_areas(list_areas(), catalog), catalog,
            store.water_flow_speeds())
    _TILE_INPUTS = (generation, data)
    return data


def tile_inputs() -> Tuple[List[Dict[str, Any]],
                           List[Tuple[float, float, float, float]],
                           List[Dict[str, Any]],
                           Dict[str, Dict[str, Any]],
                           Dict[str, float]]:
    """The raster inputs of the current generation (:func:`_tile_inputs`) —
    what a route worker process needs to compute heights without a
    database (:func:`adopt_tile_inputs`)."""
    return _tile_inputs()


def adopt_tile_inputs(data: Tuple[List[Dict[str, Any]],
                                  List[Tuple[float, float, float, float]],
                                  List[Dict[str, Any]],
                                  Dict[str, Dict[str, Any]],
                                  Dict[str, float]]) -> None:
    """WORKER ONLY: drop every cache and take ``data`` (:func:`tile_inputs`
    of the server) as the raster inputs of the new generation, so tiles and
    the model are built from it and never from a database.

    Never call it in the server: it bumps the generation and pins inputs it
    did not read, so the process would compute on someone else's world until
    the next authoring write."""
    global _TILE_INPUTS
    invalidate_cache()
    _TILE_INPUTS = (_GENERATION, data)


def world_model() -> HeightModel:
    """THE height function of this world, built once per generation (§ G1).

    Everything that produces a height goes through it — the overview, every
    tile, every mip statistic, ``ground_y``. Building it costs the stamp
    geometry (a median under every plot, a rim median under every lake), which
    is why it is cached and why the cache is dropped by the same
    :func:`invalidate_cache` every other derived thing hangs on.
    """
    global _MODEL
    cached = _MODEL
    if cached is not None and cached[0] == _GENERATION:
        return cached[1]
    with _DERIVED_LOCK:
        cached = _MODEL
        if cached is not None and cached[0] == _GENERATION:
            return cached[1]
        generation = _GENERATION
        (areas, footprints, terrain_areas, catalog,
         flow_speeds) = _tile_inputs()
        model = build_model(areas, footprints, terrain_areas, catalog,
                            flow_speeds)
        _MODEL = (generation, model)
        return model


def cached_model() -> Optional[HeightModel]:
    """The model this process ALREADY holds for the current generation, or None.

    :func:`world_model` without the build: it answers only out of the warm
    cache and never pays for a cold one. The one caller that needs exactly that
    is ``models.terrain.settle_water_level``, which asks for a single water
    profile on a SAVE path — reusing a model somebody else already built is
    free, while building one for that single question (and then invalidating it
    two lines later with the write) is not.

    A model out of this cache describes the same world a fresh
    :func:`build_model` would read: every writer of a height area, a placement
    or a painted area invalidates (``note_world_write`` / ``_invalidate``), so a
    live generation cannot outlive the DB state it was built from — that is the
    same guarantee every tile and every ``ground_y`` already rests on.
    """
    cached = _MODEL
    if cached is None or cached[0] != _GENERATION:
        return None
    return cached[1]


def tile_index() -> frozenset:
    """The keys of every tile the world has a ground in, cached per generation.

    The reading half of :func:`tile_index_from` — same list of tiles, read out
    of the DB instead of handed in. It is asked on EVERY :func:`world_height`,
    so it must be a set lookup and nothing more; that is what the per-
    generation cache buys.
    """
    global _TILE_INDEX
    cached = _TILE_INDEX
    if cached is not None and cached[0] == _GENERATION:
        return cached[1]
    with _DERIVED_LOCK:
        cached = _TILE_INDEX
        if cached is not None and cached[0] == _GENERATION:
            return cached[1]
        generation = _GENERATION
        keys = tile_index_from(model=world_model())
        _TILE_INDEX = (generation, keys)
        return keys


def get_tile(tx: int, tz: int) -> Dict[str, Any]:
    """One tile of the world ground, rastered on demand and kept (LRU).

    NOTHING IS STORED IN THE DB, deliberately: a tile is arithmetic (about
    80 ms for 129² points over a world with relief, water and twenty plots —
    measured 2026-08-21, up from a couple of milliseconds before E1, which is
    the price of a per-point function instead of a per-area raster sweep),
    while a stored one would need its own validity token, its own migration
    and its own way of going stale.

    ITS STATISTICS ARE STORED, and that is not a contradiction (2026-08-24,
    :func:`_stats_cache`). The GRID is 129² floats — 67 kB per tile, 72 MB for
    a thousand-tile world — and only the handful of tiles somebody is standing
    near is ever asked for. The statistic read off it is under a hundred bytes,
    and a CDLOD client asks for EVERY tile's, because it takes its worst error
    per level over all of them. Same raster, opposite bargain: fifty kilobytes
    of table against a hundred seconds of arithmetic per process.

    **The returned dict is SHARED — treat it as read-only**, exactly like
    :func:`get_field`'s.

    THE MISS IS LOCKED, per tile (:func:`_tile_lock`). The height routes answer
    from the threadpool, so several requests can miss the same cold tile at
    once and each pay the 80 ms; with the lock the first one rasters and the
    rest wait for its result. The HIT path above stays lock-free — it is on the
    walk-report path and must cost a dict lookup.
    """
    key = (_GENERATION, int(tx), int(tz))
    tile = _TILES.get(key)
    if tile is not None:
        try:
            _TILES.move_to_end(key)
        except KeyError:
            # Another thread evicted the entry between the lookup and this
            # line — two batch requests can each push 64 tiles through the
            # LRU at once. We already hold the tile, so the ANSWER is right;
            # only its place in the order is lost, which costs a re-raster
            # later. A lock around the whole cache would buy nothing else and
            # would sit on the walk-report path.
            pass
        return tile
    with _tile_lock(key):
        tile = _TILES.get(key)
        if tile is not None:
            return tile
        tile = rasterize_tile(int(tx), int(tz), (), model=world_model())
        _TILES[key] = tile
        while len(_TILES) > TILE_CACHE_MAX:
            _TILES.popitem(last=False)
        return tile


def _stats_cache() -> Tuple[str, Dict[Tuple[int, int], Dict[str, Any]]]:
    """The generation's statistics map, PRELOADED FROM THE DB, with its sig.

    Three levels, cheapest first — the very shape :func:`get_field` uses for
    the overview: the process map (an integer comparison), the rows stored
    under the current signature (a restart costs one SELECT), and finally the
    raster, which is then stored (:func:`tile_stats_many`).

    WHY THE DB LEVEL EXISTS. A statistic is read off a finished 129² tile, so
    a cold map means rastering every tile a client asks about: measured
    2026-08-24 on a 1077-tile world, 17 batches of ``GET
    /play/heightfield/stats`` took 102 s against the same 17 batches taking
    1 s on a warm process. That cost is a property of the RASTER, not of the
    process, so it belongs in the same store the raster does.

    A STORED ``err`` OF THE WRONG LENGTH IS DROPPED. The list has one entry per
    :data:`MIP_LEVELS_M` and the signature does not hash that tuple — only
    :data:`HEIGHT_BAKE_VERSION` — so a changed level list would otherwise hand
    a CDLOD client a per-level error for a level it does not have. Cheap to
    test, and the tile behind a dropped row is still rasterable.

    Only the container SWAP is locked. The signature and the DB read happen
    OUTSIDE :data:`_STATS_LOCK`, so it is never held across anything that takes
    a tile lock or ``_DERIVED_LOCK`` — two threads arriving together may each
    read the same rows once, which costs a SELECT and nothing else.
    """
    global _TILE_STATS
    cached = _TILE_STATS
    if cached is not None and cached[0] == _GENERATION:
        return cached[1], cached[2]
    generation = _GENERATION
    sig = current_sig()
    table: Dict[Tuple[int, int], Dict[str, Any]] = {}
    if sig:
        from app.models import heightfield as store
        try:
            stored = store.load_tile_stats(sig)
        except Exception as exc:   # a cache that cannot be read is not fatal
            logger.warning("Could not read the stored tile statistics: %s", exc)
            stored = {}
        levels = len(MIP_LEVELS_M)
        table = {key: stats for key, stats in stored.items()
                 if len(stats.get("err") or ()) == levels}
    with _STATS_LOCK:
        cached = _TILE_STATS
        if cached is not None and cached[0] == _GENERATION:
            return cached[1], cached[2]
        _TILE_STATS = (generation, sig, table)
        return sig, table


def tile_stats(tx: int, tz: int) -> Dict[str, Any]:
    """The pyramid statistics of one tile (§ G2), cached and STORED.

    ``{"min", "max", "err": [one per MIP level]}`` — see
    :func:`tile_stats_from`. A tile outside the index answers a flat zero
    record without rastering anything, exactly as :func:`world_height` answers
    0 there, and that record is not stored: it is a statement about the flat
    world, true for every signature and worth no row.
    """
    key = (int(tx), int(tz))
    if key not in tile_index():
        return {"min": 0.0, "max": 0.0, "err": [0.0] * len(MIP_LEVELS_M)}
    return tile_stats_many((key,))[key]


def tile_stats_many(keys: Sequence[Tuple[int, int]]
                    ) -> Dict[Tuple[int, int], Dict[str, Any]]:
    """The statistics of several tiles, with ONE write back for the batch.

    The plural form exists for the write, not for the read: a payload asks for
    up to :data:`TILE_BATCH_MAX` tiles at once, and storing each of them in its
    own transaction would put a commit between two rasters that already cost
    90 ms each. Everything else is :func:`tile_stats` per key.

    KEYS OUTSIDE THE INDEX ARE LEFT OUT of the answer, the rule every tile
    payload follows: an unindexed tile IS the flat world and the callers here
    (:func:`tiles_payload`, :func:`stats_payload`, :func:`index_stats_payload`)
    filter on the index anyway.
    """
    sig, table = _stats_cache()
    index = tile_index()
    out: Dict[Tuple[int, int], Dict[str, Any]] = {}
    fresh: Dict[Tuple[int, int], Dict[str, Any]] = {}
    for tx, tz in keys:
        key = (int(tx), int(tz))
        if key in out or key not in index:
            continue
        stats = table.get(key)
        if stats is None:
            stats = tile_stats_from(get_tile(key[0], key[1]))
            table[key] = stats
            fresh[key] = stats
        out[key] = stats
    if fresh and sig:
        from app.models import heightfield as store
        try:
            store.store_tile_stats(sig, fresh)
        except Exception as exc:   # a cache that cannot be written is not fatal
            logger.warning("Could not store the tile statistics: %s", exc)
    return out


def world_height(x: float, z: float) -> float:
    """Height of the world ground at (x, z) — what ``ground_y`` answers.

    THE RULES READ TILES (v2, 2026-08-14), never the overview: this is the one
    function the walking gate, the router and every skill go through, and the
    overview may stand at a 32 m step, where a hill is a slope nobody authored
    and a 22 m patch of relief does not exist at all.

    Three lines, and the first one is the cheap answer: a point in no indexed
    tile is the flat world, which is most of the world (:func:`tile_index`).
    Otherwise the tile is fetched — a dict lookup, or a few milliseconds of
    rastering once — and read bilinearly, the very rule the overview is read
    with. The tile covers its whole square INCLUDING the seams, so the clamp in
    :func:`sample_height` never fires for a point inside it.
    """
    key = tile_key(x, z)
    if key not in tile_index():
        return 0.0
    return sample_height(get_tile(*key), x, z)


# ── The payload: the index list and the tile batch ──────────────────────

#: Tiles one batch request may ask for. 64 tiles are 4 km² of fine ground —
#: more than the client's own load radius ever wants at once — and they cost a
#: few hundred milliseconds to raster from cold. The cap is what keeps a
#: hand-written query from turning one request into a full-world raster; a
#: client that needs more asks twice.
TILE_BATCH_MAX = 64


def format_tile_key(tx: int, tz: int) -> str:
    """A tile key as it appears IN A PAYLOAD: ``"tx,tz"``.

    Deliberately not the form the QUERY uses (``tx:tz``, see
    :func:`parse_tile_keys`) — a comma separates the keys from each other
    there, so a comma inside one would need escaping. Both forms are written
    down in § A16.3.
    """
    return f"{tx},{tz}"


def _parse_tile_token(token: str) -> Optional[Tuple[int, int]]:
    """One ``"tx:tz"`` token, or None when it is not one.

    The whole rule of the query format in one place, so the parser and the
    junk-token list of the route cannot disagree about what is readable.
    Exactly one colon, an integer on each side — a float, a name, a missing
    half and a second colon are all "not a tile key".
    """
    parts = token.split(":")
    if len(parts) != 2:
        return None
    try:
        return (int(parts[0]), int(parts[1]))
    except ValueError:
        return None


def parse_tile_keys(raw: str, cap: int = TILE_BATCH_MAX
                    ) -> List[Tuple[int, int]]:
    """The ``keys=tx:tz,tx:tz`` query of the tile batch — pure, no DB.

    FORGIVING BY DESIGN, like every reader of a free-text field here: an
    unreadable token is SKIPPED rather than failing the request, because the
    tiles a client did name are still the ground it is missing, and a batch
    that answers nothing turns one typo into a flat world. What is dropped is
    said once, by the route (§ A16.3, the ``backdrop.py`` pattern).

    Duplicates collapse to their FIRST position — a client that asks for the
    same tile twice gets it once, and the order it asked in survives, which is
    the order the cap then cuts at: :data:`TILE_BATCH_MAX` keys AFTER the
    dedupe, so a repeated key cannot push a distinct one out of the batch.
    A ``cap`` of 0 does not cut at all — that is how :func:`overflow_tile_keys`
    asks what the cap threw away.
    """
    out: List[Tuple[int, int]] = []
    seen = set()
    for token in str(raw or "").split(","):
        token = token.strip()
        if not token:
            continue
        key = _parse_tile_token(token)
        if key is None or key in seen:
            continue
        seen.add(key)
        out.append(key)
        if 0 < cap <= len(out):
            break
    return out


def unusable_tile_tokens(raw: str) -> List[str]:
    """The tokens of a ``keys=`` query that are NOT tile keys.

    The other half of :func:`parse_tile_keys`, and it exists because the parser
    stays silent: a client asking with the wrong separator gets an empty batch
    and a flat world, which looks exactly like "there is no ground there". The
    route says so once. An EMPTY token is not listed — a trailing comma is a
    typo without consequence, not a misunderstanding of the format.
    """
    return [token for token in
            (t.strip() for t in str(raw or "").split(","))
            if token and _parse_tile_token(token) is None]


def overflow_tile_keys(raw: str, cap: int = TILE_BATCH_MAX
                       ) -> List[Tuple[int, int]]:
    """The distinct keys of a query that the CAP cut off, in order.

    The third reader of the same parse (:func:`parse_tile_keys` with the cap
    switched off, ``cap`` 0 = do not cut), and it exists for the same reason
    :func:`unusable_tile_tokens` does: what the batch silently does not answer
    is what a client then draws as flat ground. 100 keys in, 64 out, and the
    36 missing tiles look exactly like a world without a hill in it — so the
    route says once that they were dropped, and the client's own load policy
    is the fix (ask twice), not a bigger cap.
    """
    return parse_tile_keys(raw, cap=0)[cap:] if cap > 0 else []


def tile_index_keys() -> List[str]:
    """The indexed tiles as payload keys, sorted by ``tx``, then ``tz``.

    THE INDEX IS THE CLIENT'S MAP OF THE GROUND: it names every tile that can
    carry a height, so a client only ever asks for tiles that exist and treats
    everything else as the flat world without a round trip. Sorted because a
    payload that reorders itself between two identical worlds is a diff nobody
    can read.
    """
    return [format_tile_key(tx, tz) for tx, tz in sorted(tile_index())]


def tiles_payload(keys: Sequence[Tuple[int, int]]) -> Dict[str, Any]:
    """The batch payload of ``GET /play/heightfield/tiles`` (§ A16.3).

    ONLY INDEXED TILES COME BACK. A key outside :func:`tile_index` is left out
    — not an error, not an empty grid: the index already told the client that
    everything else is flat, so a missing entry is that same statement and
    costs neither a raster nor a kilobyte. That also makes the endpoint safe to
    ask with a stale index; the answer is simply smaller than the question.

    THE SIGNATURE IS READ FIRST, before a single tile is rastered, and that
    order matters: an authoring write landing mid-request then makes the client
    hold tiles NEWER than the signature they arrived with, which the next poll
    corrects. The other way round it would hold stale tiles labelled current.
    """
    sig = current_sig()
    index = tile_index()
    # The statistics of the whole batch first, so the ones this request has to
    # compute are written back in ONE transaction rather than one per tile.
    stats = tile_stats_many(keys)
    tiles: Dict[str, Any] = {}
    for tx, tz in keys:
        if (tx, tz) not in index:
            continue
        tile = get_tile(tx, tz)
        # The tile's own fields, minus its ``step_m``: every tile in a batch
        # has the same one and it stands at the top level.
        entry = {
            "origin_x": tile["origin_x"], "origin_z": tile["origin_z"],
            "rows": tile["rows"], "cols": tile["cols"],
            "heights": tile["heights"],
            # …and what a CDLOD renderer needs to pick a level for it (§ G2).
            # It rides HERE because the tile is already rastered: asking for
            # the statistics of a tile nobody loaded is what costs.
            "stats": stats[(tx, tz)],
        }
        # …and the WATER field of the same window (K-A E1), where there is one.
        # Absent means "not a drop in this tile", which is what most tiles of
        # most worlds are — the key is never an empty raster.
        if tile.get("water") is not None:
            entry["water"] = tile["water"]
        tiles[format_tile_key(tx, tz)] = entry
    return {"sig": sig, "tile_m": TILE_M, "step_m": TILE_STEP_M,
            "mip_levels_m": list(MIP_LEVELS_M), "tiles": tiles}


def stats_payload(keys: Sequence[Tuple[int, int]]) -> Dict[str, Any]:
    """The STATISTICS of the named tiles, without their grids (§ G2).

    The other half of :data:`TILE_STATS_MAX`. The overview ships the first
    64 tiles' statistics and says so (``tile_stats_complete``); everything past
    that used to arrive only with the tile itself, so a client that draws the
    whole world from a quadtree — where the worst error per LEVEL is taken over
    every tile it knows a statistic for — underestimated that maximum on any
    world with more than 64 tiles and drew the distant ground too coarse until
    those tiles happened to be loaded. This endpoint lets it ask for the rest.

    Same rules as :func:`tiles_payload`, for the same reasons: only indexed
    tiles come back (an unindexed one IS the flat world and needs no answer),
    and THE SIGNATURE IS READ FIRST, before a single tile is rastered, so a
    client can never hold statistics labelled newer than the raster they were
    read off.

    A tile whose statistic is not cached yet costs a raster (~90 ms), which is
    why the route caps the batch — but the raster lands in the process LRU, so
    the tile's own request afterwards is a cache hit and the bill is paid once.
    """
    sig = current_sig()
    return {"sig": sig,
            "tile_stats": {format_tile_key(tx, tz): stats
                           for (tx, tz), stats
                           in tile_stats_many(keys).items()}}


#: How many tiles the OVERVIEW payload carries statistics for. Every one of
#: them has to be rastered (the numbers are read off the finished 129² array),
#: so this is a WORK budget for one request and not a payload one — the whole
#: block is about 5 kB.
#:
#: 64 tiles are 4 km² of fine ground and cost about six seconds from cold
#: (measured 2026-08-21, ~90 ms per tile). That work is not extra: the tiles
#: land in the process LRU, so every ``/play/heightfield/tiles`` batch after it
#: is a cache hit — it is the same bill, paid on the one request that is
#: already only made when the height signature changes. Half of
#: :data:`TILE_CACHE_MAX`, so filling it cannot evict what it just built. Past
#: the cap a client gets the rest with the tiles it actually asks for
#: (:func:`tiles_payload`), and ``tile_stats_complete`` says so.
TILE_STATS_MAX = 64


def water_profile_payload(profile: WaterProfile) -> Dict[str, Any]:
    """One :class:`WaterProfile` as the numbers a client reads (W1, W4a).

    Everything ``water_level_at`` needs and nothing else, so a renderer builds
    the same mirror the bake carved against — per vertex, without asking the
    server for a raster. ``flow_dir_deg`` is ``None`` for still water, and then
    ``s_min == s_max`` and both levels are equal: the reader's own clamp
    answers ``level_up`` everywhere without a special case.

    ``axis`` is the TRUTH since W4a: the knots ``[x, z, s, level]`` in flow
    order, one for still water and two for a straight river. The nine numbers
    beside it stay what they were — the best single tilted plane — for a reader
    that has not learned the polyline yet.
    """
    return {"level_up": round(profile.level_up, 3),
            "level_down": round(profile.level_down, 3),
            "flow_dir_deg": (None if profile.flow_dir_deg is None
                             else round(profile.flow_dir_deg, 3)),
            "axis_x": round(profile.axis_x, 3),
            "axis_z": round(profile.axis_z, 3),
            "dir_x": round(profile.dir_x, 6),
            "dir_z": round(profile.dir_z, 6),
            "s_min": round(profile.s_min, 3),
            "s_max": round(profile.s_max, 3),
            "axis": [[round(kx, 3), round(kz, 3), round(ks, 3),
                      round(level, 3)]
                     for kx, kz, ks, level in profile.axis]}


def with_effective_water_level(areas: Sequence[Dict[str, Any]]
                               ) -> List[Dict[str, Any]]:
    """Copies of the painted areas carrying the bake's water OUTPUT —
    ``meta.water_level_effective``, ``meta.water_depth_effective`` and
    ``meta.water_profile``.

    THE EFFECTIVE LEVEL IS OUTPUT, not authoring (E1b). ``meta.water_level`` is
    the author's field and may be unset ("auto (rim)"); this is the number the
    bake actually carved with, so the editor can show it without guessing and
    without a second implementation of the rim median. Where the author DID set
    a level the two are equal, which is the point — one field to read, whatever
    the author chose.

    SINCE W1 IT IS THE MID LEVEL OF THE PROFILE, i.e. the mean of the two ends —
    which for still water is still exactly the mirror it always was, and for a
    river is the level at the middle of its own axis. That choice is deliberate:
    the field is what a FLAT-mirror consumer draws one plane at, and the middle
    is the plane that misses a tilted river by the least on both ends. A
    consumer that wants the truth reads ``water_profile`` beside it and
    evaluates :func:`water_level_at`.

    ``water_depth_effective`` IS THE SAME KIND OF ANSWER FOR THE BED (W4b): the
    depth the carve really used, i.e. the kind's default with this area's own
    override applied and clamped. The renderer needs it because how opaque a
    water is drawn is ¾ of its depth — a shallow river and a deep lake do not
    fade in over the same metres — and resolving kind-versus-area a second time
    in a client is exactly the double bookkeeping ``water_level_effective``
    exists to prevent.

    Only water areas gain the keys; every other area is passed through as it is.
    Nothing is written back to the DB, and the input list is not mutated.
    """
    model = world_model()
    profiles = model.water_profile_by_area
    if not profiles:
        return list(areas or [])
    depths = model.water_depth_by_area
    out: List[Dict[str, Any]] = []
    for area in (areas or []):
        area_id = str(area.get("id") or "")
        profile = profiles.get(area_id)
        if profile is None:
            out.append(area)
            continue
        meta = dict(area.get("meta") or {})
        meta["water_level_effective"] = round(
            (profile.level_up + profile.level_down) * 0.5, 3)
        depth = depths.get(area_id)
        if depth is not None:
            meta["water_depth_effective"] = round(depth, 3)
        meta["water_profile"] = water_profile_payload(profile)
        out.append({**area, "meta": meta})
    return out


def index_stats_payload() -> Dict[str, Any]:
    """The pyramid block of ``GET /play/heightfield`` (§ G2).

    ``mip_levels_m`` names the levels, ``tile_stats`` carries ``min``/``max``
    and one error per level for the indexed tiles, in the sorted order of the
    index, and ``tile_stats_complete`` says whether that is all of them.

    IT IS ADDITIVE. A client that only reads the overview grid (everything
    before E2) sees the same fields it always saw; a CDLOD client reads this
    and knows, per tile and per level, how many metres it buys by drawing
    coarser — which is the one number the water invariant of § G4 is stated
    against.
    """
    keys = sorted(tile_index())
    capped = keys[:TILE_STATS_MAX]
    return {
        "mip_levels_m": list(MIP_LEVELS_M),
        "tile_stats": {format_tile_key(tx, tz): stats
                       for (tx, tz), stats
                       in tile_stats_many(capped).items()},
        "tile_stats_complete": len(capped) == len(keys),
    }
