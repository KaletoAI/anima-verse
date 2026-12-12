"""HairDeck hair fit: place a HairDeck hair-card mesh on the rigged base body, push it out of the body, correct its
vertex colours and add a scalp cap — pure numpy/scipy on GLB bytes (plan 2026-11-09-hairdeck-hair, Task 3).

A port of the HairDeck fit spike (``~/claude-out/hairdeck/fit/src/fit.py``, user-approved). HairDeck delivers one
character image as hair cards (node ``hair_cards``, ``COLOR_0`` linear, double-sided) plus a ``head_proxy`` sphere
in the same space (the "with head" result file). Facts the code relies on:

- Proxy and body face the same way (+z, yaw 0) and HairDeck's space is uniform: placement is scale + translation.
- The proxy is matched to the CRANIUM, the part of the head the hair rests on: rigged vertices with Head weight
  > 0.5 above ``chin + 0.6 * (top - chin)``. A skin-weight criterion, so an unskinned stray mesh in the body GLB
  (all weights 0) never enters it.
- Cards are separate pieces: no component is dropped and there is no largest-component gate.
- Everything is in the rigged body's metres (k = 1); the push-out uses the garment-fit SDF and spread constants.
- The head match alone leaves the hair too far back (user test 2026-11-09): a placement correction follows it —
  a forward shift and a forward tilt, per character or automatic ("hairline to the brow line", ``_place_and_push``).

Colour: HairDeck samples its vertex colours from the character image itself. A manual override (``colour_target``,
sRGB) maps their median there by a per-channel gain; without one, the profile's NAMED hair colour
(``colour_profile``, e.g. "brunette") is transferred in CIELAB (``_transfer_colours``: the median moves onto the
named colour, every vertex keeps its offset from the median, so the strand shading stays) when HairDeck's median is
more than ``AUTO_RECOLOUR_MIN_DE`` away from it (Kai 2026-11-09: HairDeck's near-black cards, ΔE 17 from
"brunette"). Both are decided by the caller — ``fit_hairdeck`` reads no file and no profile. (A plan-time sampler of
the hair colour from the profile picture was dropped after the spike renders: its skin reference landed on the
shadowed neck in HairDeck's long-hair box and it turned blond hair pink.)

Length class: short hair lies on the scalp, so nearly all of it is pushed out — the ``moved_share`` gate depends on
the hair's length class (``gates_for``).
"""
from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.core import drape, hair_cards
from app.core.garment_fit import (MOVED_EPS_M, SDF_MARGIN_M, SPREAD_DEPTH_M, VOX_M, FitResult, body_sdf,
                                  chin_height, dense_weights, gate as _gate_against, hair_weights, joint_index,
                                  push_out, vertex_normals, weld)
from app.core.glb_mesh import GarmentMesh, body_arrays, card_arrays

# Clearance of a card from the body surface (the spike's 0.004 m; cards are thin, unlike a generated hair shell).
CARD_CLEAR_M = 0.004
# The push-out's crown spread (garment_fit.push_out: per vertex the LARGEST displacement within SPREAD_M, iterated
# 6 times + smoothing) floods: one card pushed out of the scalp lifts every card on the head with it. Kira
# 2026-11-11 (~/claude-out/kira-hairdeck): sd before the push p50 5.9 / 11.2 / 9.6 mm (front / sides / back), yet
# 100 % of the head moved by p50 9 / 5 / 8 mm -> scalp -> innermost strand p50 7.4 mm front, outer layer 17.9 mm;
# a puffed helmet. On the head the cards are pushed layer-keeping instead (``layer_push``): a monotone map of the
# distance, so a card above CARD_CLEAR_M + LAYER_BAND_M never moves and the ones below keep their order (no poke:
# share 0.0 at POKE_TOL_M); below the head (the curtain deep in the upper back, up to 3.8 cm inside) the smoothed
# push stays — per-vertex there crumples the ends on the shoulders. The two blend over LAYER_BLEND_M in height.
# The smoothed push runs WITHOUT the crown spread (FIT_VERSION hair 7): with it, the flood it was replaced for came
# back through the blend. Rosi 2026-11-11 (~/claude-out/rosi-hair): the spread lifted the whole head p50 36-50 mm,
# (1 - w) of that entered the blend band (1.554 .. 1.584 m) and the mesh smoothing carried it down the cards to
# ~1.51 -> a ring round the head at eye level, push p50 32.5 mm at 1.55 m against 4.6 mm at 1.58 m and 3.7 above,
# at every angle round the head (27-35 mm -> 0-10 mm). Without the spread: p50 <= 5.4 mm through the band.
LAYER_BAND_M = 0.006
LAYER_BLEND_M = 0.03
LAYER_CLAMP_ITERATIONS = 4
# The back curtain is draped BEHIND the nape before the push (``drape_back``, FIT_VERSION hair 8). HairDeck's
# proxy is a head without a neck; its inner back cards hang straight down from the occiput, through where the
# neck is. Rosi 2026-11-12 (~/claude-out/rosi-hair2): below the ear line 7.7k welded vertices of the back curtain
# lay inside the neck / upper back (96-98 % of them on cards rooted behind the head's mid plane), up to 5-7 cm deep,
# some on a sheet through the middle of the neck (y 1.40: z 0.10 against the neck's 0.04 .. 0.15). The push moves
# each to its NEAREST surface — for a vertex 1 cm from the neck's side and 6 cm from its back that is the side, so
# the curtain wrapped round the neck as a collar (push p50 35-44 mm in the back sectors, 40-70 % of it upward).
# Draped, a back card's vertex below the ear line that lies closer than the clearance goes backward (-z) out of
# the body (stepping DRAPE_STEP_M up to DRAPE_MAX_M; beyond that the push decides), and along its card the shift
# is carried down (a strand once behind the nape stays behind) and faded in over DRAPE_RAMP_M above.
DRAPE_STEP_M = 0.002
DRAPE_MAX_M = 0.10
DRAPE_RAMP_M = 0.03
# Below the ear line the hair falls under gravity (``drape_below_ear``, plan 2026-11-12 fit-sdf-speed-drape, Task 10):
# an XPBD drape (``app/core/drape.py``) with the drape spike's parameters h2 (~/claude-out/drape-spike/runs/
# rosi__h2.json: Rosi's 61k welded vertices refined to 128k, 2500 substeps of 1 ms, 10 s on 4 threads). Everything
# at or above the ear line stays where the placement and the push put it (pinned), and so does each card's top
# CARD_PIN_TOP_M when the card has no vertex at or above the ear line; every free vertex starts at its PLACED
# position (inside the neck for a curtain that hangs through it) with today's placed shape as its rest, tethered to
# its card's nearest pin (long-range attachments), and the body grows round it from DRAPE_CLEAR_M - grow to
# DRAPE_CLEAR_M; a card held only by its top cm starts where the fit put it (``drape_below_ear``). The field reaches DRAPE_FIELD_DROP_M below the hair for its sag. On since acceptance
# B (2026-11-13, FIT hair 12; HAIR_DRAPE_ON; ``fit_hairdeck(drape=...)`` overrides it per call). Known limitation: a
# raised arm crossing the draped front strands squeezes them into the chest (Kira celebrating 0.21 -> 0.85 % excess
# with the served capsules) — the cross-person spec's squeeze rule (Ruling B11j) fixes it.
# Acceptance B fix 1 (Rulings B11a-e, ~/claude-out/fit-sdf-speed-drape/accept/B): the refinement is coarser (lmax
# 0.02 instead of the spike's 0.012: Rosi 127k -> 71k drape vertices) and the run ends at rest (``rest_vmax`` / ``rest_substeps``); the
# drape keeps DRAPE_CLEAR_M from the body, not CARD_CLEAR_M — Kira's raised-shoulder pose pressed into hair laid at
# 4 mm (celebrating excess 0.19 -> 1.41 %); the face is cleared once more after the drape, on the draped vertices
# only (a side strand fell back into the face box: Rosi 10, Kira 4, Lirien 58 vertices). Rest = the largest vertex
# speed below 3 mm/s for 100 substeps (0.1 s) once the body has grown (substep 1500): a vertex at rest no longer
# speeds up, so the slow creep left covers at most 3 mm/s x the <= 1 s skipped = 3 mm (smoke_drape_xpbd X7: 1.2 mm
# on a hanging cloth). Rosi's largest speed falls below 3 mm/s near substep 2300. A few dozen vertices of Kira /
# Lirien (< 0.2 %, 2 cm off the body) keep cycling between a stretch constraint and their tether at up to 0.25 m/s
# while the p99 speed is 0.5 mm/s: those runs take all substeps.
DRAPE_CLEAR_M = 0.008
HAIR_DRAPE = drape.DrapeParams(substeps=2500, dt=1e-3, gravity=9.81, a_stretch=0.0, a_bend=1e-5, damp=0.02, mu=0.6,
                               grow=0.08, max_push=0.002, lmax=0.02, rest_vmax=0.003, rest_substeps=100)
HAIR_DRAPE_ON = True
CARD_PIN_TOP_M = 0.01
DRAPE_FIELD_DROP_M = 0.10
# A card the drape tears (``drape_below_ear``): one free vertex starts inside the body on the far side of a ridge
# from its neighbours (a shoulder top), the growing body pushes each out on its own nearer side and the edge between
# them stretches (Kira 2026-11-14: 5 back cards whose tips parted across the shoulder, single card segments of 8-11 mm
# rest drawn out to 25-128 mm — a lone straight thread over the shoulder blade; those vertices kept cycling at 0.25 m/s,
# so her drape never came to rest). Torn = an edge with a free vertex longer than DRAPE_TEAR_STRETCH x its placed
# length, floored at DRAPE_TEAR_FLOOR_M (a tip row is a fraction of a millimetre wide). A torn card is draped once more
# from where the fit put it (outside the body, whole), every other vertex held; still torn, it keeps the fit's shape.
DRAPE_TEAR_STRETCH = 3.0
DRAPE_TEAR_FLOOR_M = 0.002
# The face stays clear (``_clear_face``, after the push), Kira 2026-11-11 (~/claude-out/kira-hairdeck,
# face_back.py): 100 hair vertices hung in the face box (brow .. chin, the inner FACE_CLEAR_SHARE of the face width
# at that height, in front of the head's mid plane), p50 54 mm in front of that plane — HairDeck's side strands fall
# where its own head had no face, over the cheeks and the outer eyes. They move sideways out of the box; the move
# spreads along the card (FACE_FALLOFF per ring, FACE_FALLOFF_RINGS rings) so the strand bends instead of tearing,
# and a clamp keeps the clearance to the cheek. Kira: 100 -> 0 in the box, max move 21.6 mm. A front hairline at or
# below the brows is a fringe from the image and is kept.
FACE_CLEAR_SHARE = 0.8
FACE_FALLOFF = 0.85
FACE_FALLOFF_RINGS = 12
# Every vertex in the box went to exactly the box's side, |x - cx| = reach: the moved strands piled up in one
# vertical plane beside the eye — a cut line (Ruling A89: Lirien 204 vertices within 0.5 mm of that plane against
# ~80 for an even spread, Glut 89 / ~29, Ylva 107 / ~39). Each card goes FACE_CLEAR_SPREAD_M * frac(card * GOLDEN)
# further out (its own share, deterministic), so the moved ends spread over a band instead.
FACE_CLEAR_SPREAD_M = 0.008
# ``_face_roots`` (Ruling A89): a card rooted on the bare face is turned round when its tip lies over the cap's floor or
# at least this much azimuth farther back than its root (swept back past the ear).
FACE_ROOT_BACK_DEG = 15.0
# Cranium = Head-weighted vertices above chin + CRANIUM_FROM * (top - chin).
CRANIUM_FROM = 0.6
ICP_ITERATIONS = 30
# Neighbours of the PCA normals the point-to-plane ICP measures along.
PCA_NORMAL_K = 12
# Scalp cap: body triangles within CAP_REACH_M of a hair vertex, offset CAP_OFFSET_M along the outward normal.
CAP_OFFSET_M = 0.0015
CAP_REACH_M = 0.03
# A cap triangle whose centroid lies deeper than this inside the body solid belongs to an inner wall (the generator
# body is double-walled: on the spike's head 43 % of the candidate triangles sat ~4.5 mm inside) and is dropped.
CAP_INNER_DEPTH_M = VOX_M
# The cap's lower edge (FIT_VERSION hair 14, Ruling T-U2b): the body triangles are cut along the level
# y = hairline + CAP_TUCK_M (``clip_patch``) instead of being kept whole when their centroid lies above the hairline.
# Whole triangles left teeth: Ylva's forehead triangles are up to ~15 mm tall, and her cap's front edge, seen from
# the front within +-35 mm of the middle, had 5 teeth reaching 10.6 mm below their neighbours (edge peak-to-peak
# 14.8 mm). Cut, the edge is the straight line where that level meets the head. CAP_TUCK_M keeps it under the hair:
# the hair cards end at the hairline and the fill cards (``scalp_fill_cards``) run down to it, 3 mm past the cap.
CAP_TUCK_M = 0.003
# The cap never reaches into the face (Ruling A80, FIT_VERSION hair 15; A80b, hair 16). The hairline above is the
# lowest FRONT hair vertex, and on a fringe that is the fringe's tip, not where the hair grows: Vallerie's fringe
# ends at 1.5335 m, on her nasion floor (1.5332), so the one level y = hairline + CAP_TUCK_M cut the cap 43.3 mm below
# her brow line (1.5786) and 22.5 mm below her eye line (1.5578) — a brown band over forehead, brows and eyes,
# because the fringe hangs in front of the face and every face triangle there has hair within CAP_REACH_M (Glut's
# fringe fit: 21.1 mm below the brow). Hair 15 lifted the cap to the brow: the eyes were clear, but the forehead
# became a flat 4 cm slab of cap and fill with a hard edge on the brows (a visor, not hair). On a FRINGE (a front
# hairline at or below the brow line, as in ``_clear_face``) the cap's floor in the face sector — the hairline height
# its edge sits CAP_TUCK_M above, ``cap_floor`` — is the natural hairline of the scalp instead: ``hairline_target``,
# brow + HAIRLINE_BROW_RATIO * (crown - brow) of the placement landmarks — the height the auto tilt brings every
# hairline without a fringe to, so a fringe fit's cap ends where a fit without one ends anyway (pushed hairlines
# of Anima Divide's fits without a fringe against it: Glut +1.4, Rosi +0.9, Ylva -0.9, Lirien -1.8, Kira -3.4 mm).
# Below it the forehead is skin; the fringe's own cards are the only hair over it. The face sector: azimuth about the
# head's centre (atan2(x - cx, z - cz), the face looks along +z) within FACE_SECTOR_DEG of the front, fading linearly
# to the plain hairline over FACE_SECTOR_FADE_DEG (the temples; at 85 deg the sideburn in front of the ear follows
# the hair as before). The fill cards land on the same floor (the T-U2b edge: they run CAP_TUCK_M past the cap and
# fill the band above it). A hairline above the brow is no fringe: its cap is today's, bit for bit.
FACE_SECTOR_DEG = 60.0
FACE_SECTOR_FADE_DEG = 25.0
# The front edge is a hairline, not a cut (Ruling A89, FIT_VERSION hair 17). The floor above was one height across
# the face, so the cap and the fill ended in a straight line, and seen from the front the skin under it was a
# rectangle with right-angle corners where the side hair or a side-swept fringe leaves the forehead open (Vallerie
# seed 43: 85 deg of turn within 2 mm of the visible hairline at x +69.5 mm; Glut / Ylva / Rosi / Lirien straight
# too). ``hairline_offset`` adds the shape of a natural hairline on top of that floor, the same on both sides:
# - from the middle to HAIRLINE_ARC_DEG of azimuth the floor rises by HAIRLINE_ARC_RISE_M in a cosine S (flat in
#   the middle and at the temple): higher at the temples, lower in the middle;
# - from there over HAIRLINE_TURN_ARC_M of arc (``hairline_shape``: as azimuth at the head's radius just under the
#   floor) it turns down by HAIRLINE_ARC_RISE_M + HAIRLINE_DROP_M in a smoothstep: the temple turns down towards
#   the sideburn in a wide curve (the steepest bend: 6 * (rise + drop) / turn arc^2, about 3 deg per 2 mm), no
#   right angle;
# - behind that it stays HAIRLINE_DROP_M under the floor (the cap tucks under the side hair) and fades back to the
#   floor between HAIRLINE_SIDE_FADE_DEG (over the ear, where the side cap is as before).
# A turn picked per side where the hair starts to cover the skin was tried first: a fit whose side hair lies close
# to the temples (Glut seed 42: cover from 20-25 deg) turned down right next to the middle, a tent instead of an
# arc, and a fringe fit's fill then ran down the temple beside the eye. The fill's front band keeps its plane.
HAIRLINE_ARC_RISE_M = 0.006
HAIRLINE_ARC_DEG = 35.0
HAIRLINE_DROP_M = 0.010
HAIRLINE_TURN_ARC_M = 0.06
HAIRLINE_RADIUS_BAND_M = (0.002, 0.012)
HAIRLINE_SIDE_FADE_DEG = (85.0, 100.0)
# A soft edge (Ruling A89): the cap's last CAP_EDGE_FADE_M above its edge sinks from CAP_OFFSET_M over the body to
# CAP_EDGE_SINK_M under it, so the edge tucks under the skin instead of standing on it as a 1.5 mm step (the light
# line under the fill band); each fill card lands up to FILL_LAND_JITTER_M under the floor (its own share, the
# golden-ratio sequence of its seed — deterministic), so the strands do not all end on one line.
CAP_EDGE_FADE_M = 0.004
CAP_EDGE_SINK_M = 0.001
FILL_LAND_JITTER_M = 0.0025
GOLDEN = 0.6180339887498949
# Front hairline region: z > head centre z + 0.25 * head depth and |x - head cx| < 0.15 * head width. The plan said
# 0.3 * width (+-5.1 cm on the spike's head): that strip reaches the face-framing strands, whose tips hang at eye
# level (x +-4.5..5.6 cm, y 1.572), and the cap then covered forehead and temples (seen in the render, and 52 cap
# triangles below that hairline). The centre strip (+-2.5 cm) finds the forehead hairline at the parting (1.645).
HAIRLINE_FRONT_DEPTH = 0.25
HAIRLINE_HALF_WIDTH = 0.15
# Scalp fill (``scalp_fill_cards``, FIT_VERSION hair 14): where no hair card lies over the cap, flat alpha cards lie
# on it. HairDeck's hair can leave the scalp bare between its cards — Ylva's centre parting sweeps its front cards
# sideways and leaves a band from the parting to the hairline open (user test 2026-11-14: "too little hair over the
# forehead (on the red area)" — the red is the cap, an opaque patch in the hair colour; in the front view the band
# from her hairline 1.647 m to 1.70 m, +-5 cm, showed 48 % cap, 50 % hair cards). The cap stays; the fill cards show
# strands over it. A cap triangle is open when no hair vertex lies within FILL_COVER_M of its centroid (the hair
# lies 6.8 mm off the cap at the median, Ylva); seeds on the open ones, FILL_SPACING_M apart (Ruling T-U2b: 6 mm
# left the band reading as a flat surface, the cap showing 21 % of Ylva's forehead window; 3 mm: 7 %); each card is
# FILL_LENGTH_M long and FILL_WIDTH_M wide (HairDeck's cards: 13.6 mm at their widest, p50), FILL_ROWS rows centred
# on its seed, FILL_OFFSET_M above the body (between the cap's CAP_OFFSET_M and the cards' CARD_CLEAR_M), running
# away from the crown in the scalp's tangent plane (root towards the crown): one direction field, so neighbouring
# cards never cross (the hair cards' own flow was tried first: a centre parting's left and right sweeps met in the
# open band and the fill cross-hatched). A card ends where it leaves the cap (no cap vertex within FILL_CAP_REACH_M)
# or on the hairline height (CAP_TUCK_M below the cap's edge), so it never reaches further into the forehead than
# the hair cards do, and where its direction turns by more than
# acos(FILL_MAX_TURN_COS) in one row (a card that would run over the crown, where away-from-crown flips).
FILL_COVER_M = 0.008
FILL_MAX_TURN_COS = 0.5
FILL_SPACING_M = 0.003
FILL_LENGTH_M = 0.04
FILL_WIDTH_M = 0.012
FILL_ROWS = 9
FILL_OFFSET_M = 0.0025
FILL_CAP_REACH_M = 0.006
# Ruling T-U2b: the hair must end over the cap's lower edge, not the cap. Cap triangles in front (centroid z beyond
# the head's middle by HAIRLINE_FRONT_DEPTH of its depth) within FILL_EDGE_BAND_M above the cap's cut edge
# (``CAP_TUCK_M`` above the hairline) are filled whatever hair lies near, and a card running down ends with a row
# exactly on the hairline — CAP_TUCK_M past the cap — unless that last part is shorter than FILL_LAND_MIN of a row.
FILL_EDGE_BAND_M = 0.012
FILL_LAND_MIN = 0.05
# The strip's lines end at 80-100 % of its length (``hair_cards``): mapped root -> tip over the whole card they faded out
# above the cap's edge and left it showing as a straight line; a landing card reaches v FILL_EDGE_V at the edge, so
# most lines run past it and end over the CAP_TUCK_M below.
FILL_EDGE_V = 0.5
# Under the fill the cap is shaded: in the hair colour the strands lay on it unseen. A cap vertex within
# FILL_SHADE_NEAR_M of a fill card's vertex takes FILL_CAP_SHADE of the cap colour, one FILL_SHADE_FAR_M or further
# from every fill vertex keeps it, linear between — so the gaps between the fill strands read as depth, and the cap
# under the hair cards away from the fill stays as it was (a darker cap there was rejected, CAP_COLOUR_PERCENTILE).
# (Until Ruling T-U2b the shade followed the distance to the hair cards, which left the cap under the fill at the
# hairline — near the front cards — in the full hair colour: a flat band.) The HAAR scalp layer uses the same 0.6.
FILL_CAP_SHADE = 0.6
FILL_SHADE_NEAR_M = 0.006
FILL_SHADE_FAR_M = 0.010
# The scalp cap takes the hair's median colour: the 20th percentile (until 2026-11-11) showed as a darker cap at the
# parting and the crown (Kira's HairDeck renders).
CAP_COLOUR_PERCENTILE = 50

# Scalp hair instead of a fill band (Ruling A89b, FIT_VERSION hair 18). Until hair 17 the fill cards
# (``scalp_fill_cards``) were all alike: 12 mm wide, 40 mm long, centred on their seed, every one running straight
# away from the crown — on the forehead straight down — 2.5 mm over the scalp, and the cap under them shaded to 0.6.
# Seen from the front that was a flat dark band with bright vertical stripes between the hairline and where the
# strands begin (Vallerie seed 43: 91 cards over a 2 cm band, ending in one line), not hair growing from the scalp.
# With ``SCALP_HAIR_ON`` the fill is short hair rooted on the scalp (``scalp_fill_cards(flow=...)``):
# - DIRECTION: the strands' own flow (``hair_flow``: root -> tip of the hair cards' faces, the gradient of their
#   strip's v) near the point, Gaussian-weighted with FLOW_SIGMA_M, plus FLOW_CROWN_SHARE of the away-from-crown
#   direction. The flow enters with its coherence (|sum of weighted directions| / sum of weights): where the
#   strands near a point disagree — a centre parting's left and right sweeps — the crown direction takes over, so
#   neighbouring cards never cross (the hair cards' own flow without that weighting was tried for hair 14 and
#   cross-hatched in Ylva's parting band). Each row re-reads the field: a card bends with the combing.
# - ROOTS on the open scalp (points ``SCALP_SEED_STEP_M`` apart on the open cap, thinned to ``SCALP_SPACING_M``), the
#   root moved upstream by SCALP_ROOT_BACK of the card's length in SCALP_BACK_STEPS steps (so the seed's spot lies
#   under the card's body and a seed beside the strands roots under them; FLOW_BEHIND_M keeps the hair on the far
#   side of the skull out of the field), the card growing from its root along that direction in rows SCALP_ROW_M
#   apart (at most SCALP_ROWS_MAX) — longer the higher its root sits over the cap's edge (from
#   SCALP_LEN_EDGE_M at the edge to SCALP_LEN_FAR_M at SCALP_GROW_M over it, golden-ratio jitter
#   +-SCALP_LEN_JITTER), wider too (SCALP_WIDTH_EDGE_M -> FILL_WIDTH_M), and lifted at the root by up to
#   SCALP_ROOT_LIFT_M towards the strands' layer, so the high cards run in under the strands and merge with them.
# - THE HAIRLINE: a card running down stops at its own height over the cap's edge, spread over SCALP_TIP_SPAN_M by
#   the golden-ratio sequence, so at the very edge only some tips arrive and skin shows between them; a root closer
#   to the edge than SCALP_KEEP_RAMP_M is kept only with probability SCALP_KEEP_EDGE .. 1 (fewer roots at the edge).
# - CARD ENDS: width tapers at the root (SCALP_ROOT_WIDTH of the card's width, full from a quarter of its length)
#   and towards the tip; the root end fades in vertex alpha (``root_fade``, below) so no card begins bluntly.
# - LAYERS: each card lies its own golden-ratio share of SCALP_LAYER_M higher, so overlapping cards never z-fight.
# - COLOUR: a fill card takes the colour of the hair vertex nearest its root (and a tone of its own,
#   +-SCALP_TONE_JITTER); the cap under the fill is shaded from SCALP_DEEP_SHADE deep under the hair
#   (SCALP_SHADE_RAMP_M or more over its edge) to SCALP_EDGE_SHADE at the edge — root-dark to tip-light, as the
#   strands lying on it are — instead of one FILL_CAP_SHADE (0.6) band.
# - A hair card that faded its root (``root_fade``) covers no scalp: only hair vertices with alpha >= 0.5 close the
#   cap to the fill, so the parting under faded roots gets scalp hair too.
SCALP_HAIR_ON = True
FLOW_SIGMA_M = 0.018
FLOW_CROWN_SHARE = 0.25
SCALP_ROOT_BACK = 0.45
FLOW_BEHIND_M = 0.004
SCALP_TONE_JITTER = 0.12
SCALP_BACK_STEPS = 3
SCALP_SEED_STEP_M = 0.0015
SCALP_SPACING_M = 0.002
SCALP_DEEP_SHADE = 0.7
SCALP_LEN_EDGE_M = 0.012
SCALP_LEN_FAR_M = 0.045
SCALP_LEN_JITTER = 0.2
SCALP_GROW_M = 0.02
SCALP_WIDTH_EDGE_M = 0.006
SCALP_ROOT_WIDTH = 0.4
SCALP_TIP_WIDTH = 0.6
SCALP_ROOT_LIFT_M = 0.002
SCALP_TIP_SPAN_M = (-0.005, 0.005)
SCALP_KEEP_EDGE = 0.4
SCALP_KEEP_RAMP_M = 0.008
SCALP_ROW_M = 0.005
SCALP_ROWS_MAX = 10
SCALP_LAYER_M = 0.0008
SCALP_EDGE_SHADE = 0.85
SCALP_SHADE_RAMP_M = 0.015
GOLDEN_2 = 0.7548776662466927      # the plastic ratio's 1 / rho: a second low-discrepancy sequence beside GOLDEN
GOLDEN_3 = 0.5698402909980532      # 1 / rho^2
# The root end of every card fades (Ruling A89b): HairDeck's strip starts every strand line at the root at full
# alpha, so a card whose root is in view ends in a blunt, dense edge — on Vallerie's served fit a dark card end at
# brow height, on seed 43 a stepped cluster at the left temple (cards pushed out from inside the head, roots above
# the floor). The vertex alpha (COLOR_0 alpha, which three.js multiplies into the map's alpha before the MASK test)
# rises with a smoothstep from 0 on the root row to 1 at ROOT_FADE_M along the card (at most ROOT_FADE_SHARE of its
# length; 12 mm: the strip's first 15 % are its darkened, densest part, and a 6 mm fade still left Vallerie's
# served fit a dark near-root block beside the eye): each strand line's anti-aliased profile drops under the cutoff
# from its edges first, so the lines taper to points instead of starting on one row. Roots under other hair only
# show a little more cap (hair colour).
ROOT_FADE_M = 0.012
ROOT_FADE_SHARE = 0.4
SCALP_ROOT_FADE_M = 0.006
SCALP_ROOT_INSERT = (0.25, 0.6)
# A fill card fades over the full SCALP_ROOT_FADE_M at its root whatever its length (with rows of its own at
# SCALP_ROOT_INSERT of that length, since the vertex alpha is interpolated linearly between rows), and over TIP_FADE_M
# at its tip: a short card cut at its stop height maps the whole strip onto a few mm, so its strand lines' own fade
# (the last 18 % of each line) is under a millimetre long. A fill card shorter than SCALP_MIN_LEN_M (it would show
# as a faint smudge) is not made.
TIP_FADE_M = 0.003
SCALP_MIN_LEN_M = 0.006

# Swing on (Ruling H11): a chain bone's ``anchor_blend`` row is the least-squares row that reproduces today's skin
# over the chain's vertices, pulled towards the row at the bone's segment middle with this ridge (relative to the
# mean diagonal of the normal matrix) so a bone with few vertices stays near that row.
ANCHOR_BLEND_RIDGE = 0.05
#: Weight of each row's "shares sum to 1" equation in that bounded (0..1) least-squares solve.
ANCHOR_BLEND_SUM_WEIGHT = 100.0

# Placement correction (user test 2026-11-09, finding 5). The proxy is a near-sphere, the cranium is longer (Kira:
# depth 0.20 m, width 0.17 m) and its back dominates the ICP point set, so the placed proxy sits ~1.2 cm to the back
# and its front lands ~6 mm behind the forehead: the hairline rides 3.5 cm above the brow ridge (a long forehead).
# After ``place_proxy`` the hair is pitched forward about the x axis through the placed proxy centre and moved
# forward along +z; both are per-character inputs (profile ``hair_forward_m`` / ``hair_tilt_deg``, None = auto).
# A manual up/down (``hair_up_m``, Ruling A85; None = 0) moves it along +y as well — there is no automatic one.
#: Forward shift when the character sets none: the measured gap between the proxy front and the forehead.
DEFAULT_FORWARD_M = 0.006
#: Auto tilt: the front hairline goes to brow + HAIRLINE_BROW_RATIO * (crown - brow) (Kira today: 0.39).
HAIRLINE_BROW_RATIO = 0.25
#: The auto tilt is searched in [0, AUTO_TILT_MAX_DEG]: it only LOWERS a hairline that sits too high (the
#: systematic error above). A hairline already at or below the target (bangs) keeps tilt 0 — tilting it back
#: would lift the bangs off the brows.
AUTO_TILT_MAX_DEG = 15.0
AUTO_TILT_TOL_DEG = 0.01
#: The auto tilt aims at the PUSHED hairline: at most this many push-outs, done within HAIRLINE_TOL_M.
PLACEMENT_ROUNDS = 4
HAIRLINE_TOL_M = 0.001
#: Step of the auto tilts tried when the hairline tilt fails the push gate (``_place_and_push``).
GATE_TILT_STEP_DEG = 1.5
#: Bounds of the manual values (the hair row's placement inputs; ``garment_hair.set_hair_placement``). The tilt is
#: asymmetric (Ruling A85, user 2026-11-15: "forward tilt must reach 30"): forward up to TILT_FORWARD_LIMIT_DEG, back
#: down to -TILT_BACK_LIMIT_DEG as before. The auto tilt keeps its own range [0, AUTO_TILT_MAX_DEG], so an automatic
#: fit is the same as before the wider manual range.
TILT_FORWARD_LIMIT_DEG = 30.0
TILT_BACK_LIMIT_DEG = 15.0
FORWARD_LIMIT_M = 0.03
#: Manual up/down shift (Ruling A85, ``hair_up_m``: metres along +y, positive = up, None = 0): the hair moved
#: vertically after the tilt, like the forward shift along +z. Within +-UP_LIMIT_M (see the A85 report for the
#: measurement the limit comes from).
UP_LIMIT_M = 0.03
#: Hair width (``narrow_sides``, per character, profile ``hair_width_scale``; None = automatic, ``auto_width_scale``): the
#: hair's lateral reach beyond the head scaled about the head's mid plane. Rosi 2026-11-12 (~/claude-out/rosi-hair2):
#: the sides stand off the head by HairDeck's own volume — proxy -> hair at 1.52-1.56 m p50 11 / p90 29-34 mm in
#: HairDeck's space (x the ICP scale 1.50, whose proxy is no wider than her head: half width 77.5 mm against
#: 86.5 mm), placed 8-10 / 28-32 mm, final 12-15 / 28-33 mm; the push leaves the outer reach as it was (|x| p90
#: 101 / 107 mm placed, 102 / 108 final). Nothing in the fit adds it; the automatic width caps it at the ears.
WIDTH_SCALE_LIMITS = (0.5, 1.5)
#: The head's half width per height (``_side_profile``): Head- or Neck-weighted body vertices, the
#: WIDTH_PROFILE_PERCENTILE of |x - cx| per WIDTH_PROFILE_BIN_M bin (an ear is no head width), smoothed over
#: WIDTH_PROFILE_SMOOTH bins; above / below the measured bins the outermost value holds.
WIDTH_PROFILE_BIN_M = 0.005
WIDTH_PROFILE_PERCENTILE = 95
WIDTH_PROFILE_SMOOTH = 5
#: Automatic hair width (``auto_width_scale``, FIT_VERSION hair 14; a manual width wins). Without one the hair kept
#: HairDeck's own width, and HairDeck's volume at the ears is the image's: Ylva's wavy hair stood p99 32 mm beyond her
#: head (ears included) at the ear band, a bell over the ears and jaw (user test 2026-11-14: "the hair stands far off the
#: head at the ears"; the push adds 1.4 mm of that, the innermost hair lies at 3.6 mm in front of the ear).
#: Measured as below on the placed hair of Anima Divide's HairDeck fits: Glut 20.7, Kira 23.3, Lirien 24.3 mm
#: automatic and kept; Ylva 32.1 automatic (the user then set 0.75 by hand), Rosi 45.2 (she set 0.9 -> 40.0). The
#: automatic width is the widest that keeps the SIDE REACH at most SIDE_REACH_MAX_M: Glut and Kira keep 1, Lirien
#: 0.98, Ylva 0.78 (reach 23.8 mm); a manual width always wins.
#: Side reach (``side_reach``): in SIDE_BIN_M bins of height over the band SIDE_BAND_M above the ear line and within
#: SIDE_BAND_DEPTH of the head's depth from its middle (the ears, the temples and the sides of the cheeks), per bin
#: the SIDE_REACH_PERCENTILE of the hair's |x - cx| minus the head's widest (Head- or Neck-weighted vertices, the
#: ears included) — the mean over the bins with SIDE_MIN_VERTICES hair vertices. Measured on the placed hair with the
#: forward shift and no tilt (a tilt about the x axis moves no vertex sideways); searched by bisection down to
#: WIDTH_AUTO_MIN, rounded down to WIDTH_AUTO_STEP.
SIDE_REACH_MAX_M = 0.024
SIDE_BAND_M = (0.02, 0.08)
SIDE_BAND_DEPTH = 0.3
SIDE_BIN_M = 0.01
SIDE_REACH_PERCENTILE = 99
SIDE_MIN_VERTICES = 10
WIDTH_AUTO_MIN = 0.6
WIDTH_AUTO_STEP = 0.01
#: Head centre profile for the landmarks: Head-weighted body vertices with |x - head cx| below this, in y bins.
PROFILE_HALF_WIDTH_M = 0.02
PROFILE_BIN_M = 0.005
#: A nose tip stands out of the nasion below the brow, and the brow out of the nasion, by at least this much.
LANDMARK_MIN_DIP_M = 0.003
#: A nose tip lies in the front of the head: front z >= cz + LANDMARK_NOSE_FRONT * depth (the front 20 %). Keeps a
#: chin/neck junction from passing for a face (on the smoke's sphere head the neck ring at z 0.04 dips into the
#: sphere's south pole).
LANDMARK_NOSE_FRONT = 0.3
#: Plausible landmarks on a base head (the rigged body's metres): the brow lies BROW_CROWN_MIN_M..BROW_CROWN_MAX_M
#: below the crown and above the eye line, the nose tip below it; eye line = chin + EYE_LINE_RATIO * (crown - chin)
#: (canon: the eyes halve the head). Kira (bases base233fdd2a / base20d5701a): brow 9.3-9.4 cm below the crown,
#: brow at 0.61-0.63 and nose at 0.21-0.25 of chin..crown. Kai (base634402e5, beard modelled: chin 1.581, crown
#: 1.860) reads as nose 1.613 (lower lip), brow 1.684 (the nose tip): 17.6 cm below the crown, under the eye line
#: 1.720 — the auto tilt then pulled the hairline 2-3 cm below his real brow (~1.743).
BROW_CROWN_MIN_M = 0.08
BROW_CROWN_MAX_M = 0.13
EYE_LINE_RATIO = 0.5
#: Fallback of an implausible profile reading ("proportions"): brow at chin + FALLBACK_BROW_RATIO * (crown - chin)
#: (Kira's profile 0.61-0.63, Kai's real brow ~0.58), the hairline floor (the nasion's role) at
#: chin + FALLBACK_FLOOR_RATIO * (crown - chin) (Kira's nasion 0.33-0.37).
FALLBACK_BROW_RATIO = 0.6
FALLBACK_FLOOR_RATIO = 0.4

#: Owner decision 2026-12-10: on a live 496-card fit, 52 card roots lay below the chin and 12 below the Neck joint,
#: some straight in front of the throat (6-7 cm below and in front of the Head joint); every root row is skinned
#: 100 % to the Head bone (``hair_strands._follow``), so when the head pitches or turns such a card swings through the
#: throat while nothing is inside the body at rest. Cards whose Head-carried points enter the body below the chin line
#: (neck and torso) deeper than ``NECK_INSIDE_MM`` under pitch +-30 deg / yaw +-45 deg about the Head joint are removed
#: after the drape; if more than ``NECK_REMOVE_MAX_SHARE`` of all cards would go, the fit is refused instead.
NECK_PITCH_DEG = 30
NECK_YAW_DEG = 45
NECK_INSIDE_MM = 3.0
NECK_REMOVE_MAX_SHARE = 0.15
NECK_POSES: Tuple[Tuple[float, float], ...] = (
    (NECK_PITCH_DEG, 0.0),
    (-NECK_PITCH_DEG, 0.0),
    (0.0, NECK_YAW_DEG),
    (0.0, -NECK_YAW_DEG),
    (NECK_PITCH_DEG, NECK_YAW_DEG),
    (NECK_PITCH_DEG, -NECK_YAW_DEG),
)

GATES = {
    "max_push_m": ("max", 0.12, "largest push-out after the drape"),
    "moved_share": ("max", 0.90, "share of vertices moved by the push-out"),
    "icp_resid_p95_m": ("max", 0.012, "95th percentile of the proxy-to-cranium distance"),
    "neck_cards_share": ("max", NECK_REMOVE_MAX_SHARE, "the hairstyle hangs through the neck when the head moves"),
}
#: ``moved_share`` limit per hair length class (``garment_hair.hair_length_class``); other classes and an unknown
#: one keep ``GATES``' 0.90. Hair that hangs free of the head is mostly not pushed (Kira, medium: 0.65-0.69 over
#: five fits). Short hair lies on the scalp, so nearly all of it is pushed — the share measures no defect there
#: (Kai, short: 0.870 / 0.912 / 0.930, ICP residual p95 7 mm — good placements, two refused at 0.90): 0.97 keeps
#: a margin above Kai and still refuses hair that was pushed out entirely (a sunk shell, 1.0). Very short hair is
#: all scalp: not gated (1.0).
MOVED_SHARE_BY_CLASS = {"very short": 1.0, "short": 0.97}


def gates_for(length_class: Optional[str] = None) -> Dict[str, Tuple[str, float, str]]:
    """The HairDeck gates for a hair length class: ``GATES`` with the class's ``moved_share`` limit."""
    limit = MOVED_SHARE_BY_CLASS.get(str(length_class or "").strip().lower())
    if limit is None:
        return GATES
    kind, _limit, label = GATES["moved_share"]
    return {**GATES, "moved_share": (kind, limit, f"{label}, {length_class} hair")}


def gate(m: Dict[str, Any], length_class: Optional[str] = None) -> Tuple[bool, List[str]]:
    """``(ok, reasons)`` against the HairDeck gates of ``length_class`` (``gates_for``); a missing or non-finite
    number refuses."""
    return _gate_against(m, gates_for(length_class))


# --- colour --------------------------------------------------------------------------------------------------------

def srgb_to_linear(c) -> np.ndarray:
    c = np.asarray(c, np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _correct_colours(C: np.ndarray, colour_target) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Per-channel linear gain mapping the median of ``C`` to the sRGB ``colour_target``, clamped to 1."""
    C = np.asarray(C, np.float64).copy()
    median = np.median(C[:, :3], 0)
    info: Dict[str, Any] = {"median_before_linear": [round(float(v), 4) for v in median]}
    if colour_target is None:
        return C, info
    target = np.asarray(colour_target, np.float64).ravel()
    if target.shape != (3,) or not np.isfinite(target).all() or (target < 0).any() or (target > 1).any():
        raise ValueError(f"The hair colour target must be three sRGB values in 0..1, got {colour_target!r}")
    lin = srgb_to_linear(target)
    gain = lin / np.maximum(median, 1e-6)
    C[:, :3] = np.minimum(C[:, :3] * gain, 1.0)
    target_lab = linear_to_lab(lin)
    info.update({"method": "gain", "target_linear": [round(float(v), 4) for v in lin],
                 "gain": [round(float(v), 4) for v in gain],
                 "median_after_linear": [round(float(v), 4) for v in np.median(C[:, :3], 0)],
                 "delta_e_before": round(delta_e(linear_to_lab(median), target_lab), 2),
                 "delta_e_after": round(delta_e(linear_to_lab(np.median(C[:, :3], 0)), target_lab), 2)})
    return C, info


#: sRGB (D65) linear -> XYZ, and the D65 white the Lab conversion divides by.
_RGB_TO_XYZ = np.array([[0.4124564, 0.3575761, 0.1804375],
                        [0.2126729, 0.7151522, 0.0721750],
                        [0.0193339, 0.1191920, 0.9503041]])
_D65 = np.array([0.95047, 1.0, 1.08883])
_LAB_EPS = (6 / 29) ** 3
#: The profile colour is transferred only when HairDeck's median is further than this (CIE76 ΔE) from it: within
#: it the image-sampled colour already reads as the named one and keeps its own nuance.
AUTO_RECOLOUR_MIN_DE = 5.0


def linear_to_lab(lin) -> np.ndarray:
    """Linear sRGB (..., 3) -> CIELAB (D65)."""
    xyz = np.asarray(lin, np.float64) @ _RGB_TO_XYZ.T / _D65
    f = np.where(xyz > _LAB_EPS, np.cbrt(np.maximum(xyz, 0.0)), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def lab_to_linear(lab) -> np.ndarray:
    """CIELAB (D65) (..., 3) -> linear sRGB, clipped to 0..1 (the gamut)."""
    lab = np.asarray(lab, np.float64)
    fy = (lab[..., 0] + 16) / 116
    f = np.stack([fy + lab[..., 1] / 500, fy, fy - lab[..., 2] / 200], -1)
    xyz = np.where(f > 6 / 29, f ** 3, 3 * (6 / 29) ** 2 * (f - 4 / 29)) * _D65
    return np.clip(xyz @ np.linalg.inv(_RGB_TO_XYZ).T, 0.0, 1.0)


def delta_e(lab_a, lab_b) -> float:
    """CIE76 colour difference."""
    return float(np.linalg.norm(np.asarray(lab_a, np.float64) - np.asarray(lab_b, np.float64)))


def _transfer_colours(C: np.ndarray, colour_profile) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Recolour the hair to the profile's named colour ``colour_profile`` (sRGB 0..1) in CIELAB: every vertex
    colour moves by (target - median), so the median lands on the named colour and each vertex keeps its offset
    from it — the lightness detail (strand shading, darker roots) and the relative hue spread stay. Skipped
    (``applied`` False) when HairDeck's median lies within ``AUTO_RECOLOUR_MIN_DE`` of it. Reports the CIE76 ΔE
    of the median to the target before and after (after > 0 only where the gamut clips)."""
    C = np.asarray(C, np.float64).copy()
    target = np.asarray(colour_profile, np.float64).ravel()
    if target.shape != (3,) or not np.isfinite(target).all() or (target < 0).any() or (target > 1).any():
        raise ValueError(f"The profile hair colour must be three sRGB values in 0..1, got {colour_profile!r}")
    target_lab = linear_to_lab(srgb_to_linear(target))
    lab = linear_to_lab(C[:, :3])
    median = np.median(lab, 0)
    before = delta_e(median, target_lab)
    info: Dict[str, Any] = {"method": "lab_transfer", "target_lab": [round(float(v), 2) for v in target_lab],
                            "median_lab_before": [round(float(v), 2) for v in median],
                            "delta_e_before": round(before, 2), "min_delta_e": AUTO_RECOLOUR_MIN_DE}
    if before <= AUTO_RECOLOUR_MIN_DE:
        return C, {**info, "applied": False, "delta_e_after": round(before, 2)}
    C[:, :3] = lab_to_linear(lab - median + target_lab)
    after_median = np.median(linear_to_lab(C[:, :3]), 0)
    return C, {**info, "applied": True, "median_lab_after": [round(float(v), 2) for v in after_median],
               "delta_e_after": round(delta_e(after_median, target_lab), 2)}


# --- placement -----------------------------------------------------------------------------------------------------

def _pca_normals(X: np.ndarray, k: int = PCA_NORMAL_K) -> np.ndarray:
    """Unsigned surface normals of a point set: the least-variance axis of each point's ``k`` nearest neighbours.
    No winding is read (the generator body's is not trusted); point-to-plane residuals are squared, so the sign
    does not matter."""
    from scipy.spatial import cKDTree
    _, nn = cKDTree(X).query(X, k=min(k, len(X)))
    Y = X[nn] - X[nn].mean(1, keepdims=True)
    _, vectors = np.linalg.eigh(np.einsum("nki,nkj->nij", Y, Y))
    return vectors[:, :, 0]


def place_proxy(proxy: np.ndarray, cranium: np.ndarray, *, iterations: int = ICP_ITERATIONS
                ) -> Tuple[float, np.ndarray, Dict[str, Any]]:
    """Scale + translation ``(s, t)`` with ``s * proxy + t`` on the cranium (yaw 0).

    Start: the bounding-box match of the proxy's upper half (vertices above the proxy's bbox centre y) and the
    cranium (s = mean of the three extent ratios, bbox centres aligned). Each ICP iteration pairs every upper-half
    point with its nearest cranium point and every cranium point with its nearest point of the WHOLE proxy (the
    spike's symmetric pairing: the cranium's lower rim may find the proxy's equator), then solves s and t in closed
    form, POINT-TO-PLANE (residual along the partner's normal). Point-to-point, as in the spike, is biased by how
    the two surfaces are sampled: on a sphere sampled 60 x 128 against 61 x 120 it settled 1.8 % large; point-to-
    plane lands within 0.1 % for every sampling tried, and on the spike's real files within 0.2 % of the spike.
    Residual = distance of each mapped upper-half point to its nearest cranium point (the spike's measure).
    """
    from scipy.spatial import cKDTree
    centre = (proxy.min(0) + proxy.max(0)) / 2
    upper = proxy[proxy[:, 1] > centre[1]]
    if len(upper) < PCA_NORMAL_K or len(cranium) < PCA_NORMAL_K:
        raise ValueError("Too few proxy or cranium points to place the hair")
    ext_u, ext_c = np.ptp(upper, 0), np.ptp(cranium, 0)
    if (ext_u <= 0).any():
        raise ValueError("The head proxy is flat")
    s = float(np.mean(ext_c / ext_u))
    t = (cranium.min(0) + cranium.max(0)) / 2 - s * (upper.min(0) + upper.max(0)) / 2
    s0, t0 = s, t.copy()
    n_cranium, n_proxy = _pca_normals(cranium), _pca_normals(proxy)
    tree_c = cKDTree(cranium)
    for _ in range(iterations):
        _, j = tree_c.query(s * upper + t)
        _, k = cKDTree(s * proxy + t).query(cranium)
        A = np.concatenate([upper, proxy[k]])
        B = np.concatenate([cranium[j], cranium])
        N = np.concatenate([n_cranium[j], n_proxy[k]])
        # residual n . (s A + t - B), linear in (s, tx, ty, tz)
        x = np.linalg.lstsq(np.column_stack([(N * A).sum(1), N]), (N * B).sum(1), rcond=None)[0]
        s, t = float(x[0]), x[1:]
    if not (s > 0 and math.isfinite(s)):
        raise ValueError("Could not place the hair on the head (degenerate scale)")
    resid, _ = tree_c.query(s * upper + t)
    info = {"scale_init": round(s0, 4), "translation_init": [round(float(v), 5) for v in t0],
            "scale": round(s, 5), "translation": [float(v) for v in t], "iterations": iterations,
            "proxy_centre": [round(float(v), 5) for v in centre],
            "proxy_size": [round(float(v), 5) for v in np.ptp(proxy, 0)],
            "upper_points": int(len(upper)), "cranium_points": int(len(cranium)), "resid": resid}
    return s, t, info


# --- placement correction: hairline to the brow line ---------------------------------------------------------------

def _head_box(P: np.ndarray, head_v: np.ndarray) -> Tuple[float, float, float, float]:
    """``(cx, cz, width, depth)`` of the Head-weighted vertices' bounding box."""
    H = P[head_v]
    lo, hi = H.min(0), H.max(0)
    return float((lo[0] + hi[0]) / 2), float((lo[2] + hi[2]) / 2), float(hi[0] - lo[0]), float(hi[2] - lo[2])


def _front_strip(hair_X: np.ndarray, box: Tuple[float, float, float, float],
                 floor_y: Optional[float] = None) -> np.ndarray:
    cx, cz, width, depth = box
    front = ((hair_X[:, 2] > cz + HAIRLINE_FRONT_DEPTH * depth)
             & (np.abs(hair_X[:, 0] - cx) < HAIRLINE_HALF_WIDTH * width))
    return front if floor_y is None else front & (hair_X[:, 1] >= floor_y)


def front_hairline(hair_X: np.ndarray, box: Tuple[float, float, float, float],
                   floor_y: Optional[float] = None) -> Optional[float]:
    """The front hairline: the lowest hair vertex with ``z > cz + HAIRLINE_FRONT_DEPTH * depth`` and
    ``|x - cx| < HAIRLINE_HALF_WIDTH * width`` (``box`` = ``_head_box``) and, with ``floor_y`` (the nasion of
    ``head_landmarks``), at or above it: a strand hanging in front of the face below eye level is no hairline (Kira's
    HairDeck seed 43 has one down to the chin, y 1.445 — the scalp cap then covered the whole face). None without
    hair in that strip."""
    front = _front_strip(hair_X, box, floor_y)
    return float(hair_X[front, 1].min()) if front.any() else None


def head_landmarks(P: np.ndarray, head_v: np.ndarray, chin: float, top: float) -> Optional[Dict[str, float]]:
    """Nose tip, nasion and brow of the head's centre profile, or None when the profile shows no face.

    Profile = the Head-weighted vertices within ``PROFILE_HALF_WIDTH_M`` of the head's centre x and in front of its
    centre z (a bin holding only back-of-head vertices must not read as a dip), front z = the largest z per
    ``PROFILE_BIN_M`` bin of y (bins from the chin up). Every bin of the lower half of the head (centre <= chin +
    0.5 * (top - chin)) is a nose-tip candidate; its nasion = the bin of SMALLEST front z between it and halfway from
    it to the crown, its brow = the profile vertex of largest z above that nasion bin (the brow ridge / forehead).
    The nose tip is the candidate with the deepest dip to its nasion, counting only candidates whose dip is at least
    ``LANDMARK_MIN_DIP_M``, whose brow stands out of the nasion by as much and which lies in the front of the head
    (``LANDMARK_NOSE_FRONT``). Not "the largest z of the lower half":
    on a head pitched back (chin up; Kira's base ``base20d5701a``: the nose 1.8 cm BEHIND the forehead) that is the
    top of the band, and no face was found. None for a profile without that dip (a sphere)."""
    cx, cz, _, depth = _head_box(P, head_v)
    S = P[head_v & (np.abs(P[:, 0] - cx) < PROFILE_HALF_WIDTH_M) & (P[:, 2] > cz)]
    if len(S) < 3 or not top > chin:
        return None
    n_bins = int(math.ceil((top - chin) / PROFILE_BIN_M))
    idx = np.clip(((S[:, 1] - chin) / PROFILE_BIN_M).astype(np.int64), 0, n_bins - 1)
    zmax = np.full(n_bins, -np.inf)
    np.maximum.at(zmax, idx, S[:, 2])
    centre_y = chin + (np.arange(n_bins) + 0.5) * PROFILE_BIN_M
    filled = np.isfinite(zmax)
    best: Optional[Tuple[float, int, int, np.ndarray]] = None
    nose_band = filled & (centre_y <= chin + 0.5 * (top - chin)) & (zmax >= cz + LANDMARK_NOSE_FRONT * depth)
    for nose in np.flatnonzero(nose_band):
        band = filled & (centre_y > centre_y[nose]) & (centre_y <= centre_y[nose] + 0.5 * (top - centre_y[nose]))
        if not band.any():
            continue
        nasion = int(np.flatnonzero(band)[np.argmin(zmax[band])])
        dip = float(zmax[nose] - zmax[nasion])
        above = S[S[:, 1] >= chin + (nasion + 1) * PROFILE_BIN_M]
        if dip < LANDMARK_MIN_DIP_M or not len(above):
            continue
        brow = above[int(np.argmax(above[:, 2]))]
        if brow[2] - zmax[nasion] < LANDMARK_MIN_DIP_M:
            continue
        if best is None or dip > best[0]:
            best = (dip, int(nose), nasion, brow)
    if best is None:
        return None
    _, nose, nasion, brow = best
    return {"nose_tip_y": round(float(centre_y[nose]), 5), "nose_tip_z": round(float(zmax[nose]), 5),
            "nasion_y": round(float(centre_y[nasion]), 5), "nasion_z": round(float(zmax[nasion]), 5),
            "brow_y": round(float(brow[1]), 5), "brow_z": round(float(brow[2]), 5),
            "crown_y": round(float(top), 5)}


def landmark_doubts(landmarks: Dict[str, float], chin: float, top: float) -> List[str]:
    """Why a ``head_landmarks`` reading is implausible on a base head ([] = plausible): the brow must lie
    ``BROW_CROWN_MIN_M``..``BROW_CROWN_MAX_M`` below the crown and above the eye line (chin + ``EYE_LINE_RATIO``
    * (crown - chin)), the nose tip below the eye line."""
    eye = chin + EYE_LINE_RATIO * (top - chin)
    gap = top - landmarks["brow_y"]
    doubts = []
    if not BROW_CROWN_MIN_M <= gap <= BROW_CROWN_MAX_M:
        doubts.append(f"brow {gap * 100:.1f} cm below the crown (plausible {BROW_CROWN_MIN_M * 100:g}-"
                      f"{BROW_CROWN_MAX_M * 100:g} cm)")
    if landmarks["brow_y"] <= eye:
        doubts.append(f"brow {landmarks['brow_y']:.3f} not above the eye line {eye:.3f}")
    if landmarks["nose_tip_y"] >= eye:
        doubts.append(f"nose tip {landmarks['nose_tip_y']:.3f} not below the eye line {eye:.3f}")
    return doubts


def placement_landmarks(P: np.ndarray, head_v: np.ndarray, chin: float, top: float
                        ) -> Tuple[Optional[Dict[str, float]], str, Optional[Dict[str, Any]]]:
    """``(landmarks, source, rejected)`` the auto tilt aims with. ``source``: ``"profile"`` (``head_landmarks``,
    plausible), ``"proportions"`` (the profile reading failed ``landmark_doubts`` — a beard modelled into the base
    mesh shifts every dip of the profile down by one feature: brow ``FALLBACK_BROW_RATIO`` and floor
    ``FALLBACK_FLOOR_RATIO`` of chin..crown instead, ``rejected`` = ``{landmarks, doubts}`` of the reading) or
    ``"none"`` (the profile shows no face — a sphere; landmarks None, tilt 0)."""
    landmarks = head_landmarks(P, head_v, chin, top)
    if landmarks is None:
        return None, "none", None
    doubts = landmark_doubts(landmarks, chin, top)
    if not doubts:
        return landmarks, "profile", None
    span = top - chin
    fallback = {"brow_y": round(chin + FALLBACK_BROW_RATIO * span, 5),
                "nasion_y": round(chin + FALLBACK_FLOOR_RATIO * span, 5), "crown_y": round(float(top), 5)}
    return fallback, "proportions", {"landmarks": landmarks, "doubts": doubts}


def hairline_target(brow_y: float, crown_y: float, ratio: float = HAIRLINE_BROW_RATIO) -> float:
    """Where the front hairline belongs: ``brow + ratio * (crown - brow)``."""
    return brow_y + ratio * (crown_y - brow_y)


def adjust_placement(Q: np.ndarray, pivot: np.ndarray, forward_m: float, tilt_deg: float,
                     up_m: float = 0.0) -> np.ndarray:
    """The placed hair pitched forward by ``tilt_deg`` about the x axis through ``pivot`` (positive = the front,
    +z, goes down: (0, 0, r) -> (0, -r sin a, r cos a)), then moved ``forward_m`` along +z and ``up_m`` along +y
    (Ruling A85; 0 adds nothing, so a fit without it is the one before, bit for bit)."""
    a = math.radians(tilt_deg)
    c, s = math.cos(a), math.sin(a)
    D = np.asarray(Q, np.float64) - pivot
    out = np.empty_like(D)
    out[:, 0] = D[:, 0]
    out[:, 1] = c * D[:, 1] - s * D[:, 2]
    out[:, 2] = s * D[:, 1] + c * D[:, 2]
    out += pivot
    out[:, 2] += forward_m
    if up_m:
        out[:, 1] += up_m
    return out


def solve_tilt(Q: np.ndarray, pivot: np.ndarray, forward_m: float, box: Tuple[float, float, float, float],
               target_y: float, floor_y: Optional[float] = None, up_m: float = 0.0) -> Tuple[float, str]:
    """``(tilt_deg, how)``: the forward tilt in [0, AUTO_TILT_MAX_DEG] whose ``front_hairline`` (placed hair,
    before the push-out) reaches ``target_y``, by bisection to ``AUTO_TILT_TOL_DEG``. ``how``: ``"solved"``,
    ``"at_or_below_target"`` (0: the hairline is already low enough), ``"clamped"`` (the largest tilt still leaves
    it above) or ``"no_hairline"`` (0: no hair in the front strip). ``floor_y``: as in ``front_hairline``. ``up_m``:
    the manual up/down shift, applied with every tilt tried (``adjust_placement``)."""
    def hairline(deg: float) -> Optional[float]:
        return front_hairline(adjust_placement(Q, pivot, forward_m, deg, up_m), box, floor_y)

    h0 = hairline(0.0)
    if h0 is None:
        return 0.0, "no_hairline"
    if h0 <= target_y:
        return 0.0, "at_or_below_target"
    h1 = hairline(AUTO_TILT_MAX_DEG)
    if h1 is not None and h1 > target_y:
        return AUTO_TILT_MAX_DEG, "clamped"
    lo, hi = 0.0, AUTO_TILT_MAX_DEG
    while hi - lo > AUTO_TILT_TOL_DEG:
        mid = (lo + hi) / 2
        h = hairline(mid)
        if h is not None and h > target_y:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2, "solved"


def _check_manual(forward_m: Optional[float], tilt_deg: Optional[float], width_scale: Optional[float] = None,
                  up_m: Optional[float] = None) -> None:
    for value, lo, hi, name in ((forward_m, -FORWARD_LIMIT_M, FORWARD_LIMIT_M, "forward_m"),
                                (tilt_deg, -TILT_BACK_LIMIT_DEG, TILT_FORWARD_LIMIT_DEG, "tilt_deg"),
                                (up_m, -UP_LIMIT_M, UP_LIMIT_M, "up_m")):
        if value is not None and not (isinstance(value, (int, float)) and math.isfinite(value)
                                      and lo <= value <= hi):
            span = f"+-{hi:g}" if lo == -hi else f"{lo:g}..{hi:g}"
            raise ValueError(f"The hair {name} must be a number within {span}, got {value!r}")
    lo, hi = WIDTH_SCALE_LIMITS
    if width_scale is not None and not (isinstance(width_scale, (int, float)) and math.isfinite(width_scale)
                                        and lo <= width_scale <= hi):
        raise ValueError(f"The hair width_scale must be a number within {lo:g}..{hi:g}, got {width_scale!r}")


def _side_profile(P: np.ndarray, side_v: np.ndarray, cx: float) -> Tuple[np.ndarray, np.ndarray]:
    """``(heights, half widths)`` of the head and neck (``side_v``: Head- or Neck-weighted body vertices) about
    the mid plane ``cx``: per ``WIDTH_PROFILE_BIN_M`` bin the ``WIDTH_PROFILE_PERCENTILE`` of ``|x - cx|``, a
    moving mean over ``WIDTH_PROFILE_SMOOTH`` filled bins."""
    S = P[side_v]
    y0 = float(S[:, 1].min())
    idx = ((S[:, 1] - y0) / WIDTH_PROFILE_BIN_M).astype(np.int64)
    ys, hs = [], []
    for b in np.unique(idx):
        sel = idx == b
        if sel.sum() >= 3:
            ys.append(y0 + (b + 0.5) * WIDTH_PROFILE_BIN_M)
            hs.append(float(np.percentile(np.abs(S[sel, 0] - cx), WIDTH_PROFILE_PERCENTILE)))
    h = np.asarray(hs)
    k = WIDTH_PROFILE_SMOOTH // 2
    smooth = np.array([h[max(0, i - k):i + k + 1].mean() for i in range(len(h))])
    return np.asarray(ys), smooth


def narrow_sides(Q: np.ndarray, profile: Tuple[np.ndarray, np.ndarray], cx: float, width_scale: float
                 ) -> np.ndarray:
    """The hair ``Q`` with its lateral reach beyond the head scaled by ``width_scale`` about the mid plane ``cx``:
    a vertex ``a = |x - cx|`` beyond the head's half width ``h(y)`` (``_side_profile``, interpolated) goes to
    ``h + (a - h) * width_scale``; within ``h`` it stays. Monotone in ``a`` (no layer passes another), the identity
    at the head's side, so hair lying on the scalp and the front hairline (``HAIRLINE_HALF_WIDTH`` of the width,
    inside ``h``) keep their place; the push-out afterwards clears what moved into the body."""
    Q = np.asarray(Q, np.float64).copy()
    if width_scale == 1.0 or not len(profile[0]):
        return Q
    h = np.interp(Q[:, 1], profile[0], profile[1])
    off = Q[:, 0] - cx
    a = np.abs(off)
    Q[:, 0] = cx + np.sign(off) * np.where(a > h, h + (a - h) * width_scale, a)
    return Q


def side_reach(Q: np.ndarray, side_pts: np.ndarray, cx: float, cz: float, depth: float, ear_y: float
               ) -> Optional[float]:
    """How far the hair ``Q`` reaches beyond the head at the ears (``SIDE_REACH_MAX_M``'s measure): over the bins
    of ``SIDE_BIN_M`` from ``ear_y + SIDE_BAND_M[0]`` to ``ear_y + SIDE_BAND_M[1]``, the hair vertices with
    ``|z - cz| < SIDE_BAND_DEPTH * depth``; per bin with at least ``SIDE_MIN_VERTICES`` of them and a head point
    (``side_pts``: the Head- or Neck-weighted body vertices) the ``SIDE_REACH_PERCENTILE`` of ``|x - cx|`` minus
    the largest ``|x - cx|`` of the head points in the bin; the mean over those bins (None without one)."""
    Q = np.asarray(Q, np.float64)
    S = np.asarray(side_pts, np.float64)
    lo, hi = ear_y + SIDE_BAND_M[0], ear_y + SIDE_BAND_M[1]
    n_bins = int(round((hi - lo) / SIDE_BIN_M))
    hair = Q[(np.abs(Q[:, 2] - cz) < SIDE_BAND_DEPTH * depth) & (Q[:, 1] >= lo) & (Q[:, 1] < hi)]
    hb = np.floor((hair[:, 1] - lo) / SIDE_BIN_M).astype(np.int64)
    sb = np.floor((S[:, 1] - lo) / SIDE_BIN_M).astype(np.int64)
    reach = []
    for b in range(n_bins):
        h, k = hair[hb == b], S[sb == b]
        if len(h) >= SIDE_MIN_VERTICES and len(k):
            reach.append(float(np.percentile(np.abs(h[:, 0] - cx), SIDE_REACH_PERCENTILE))
                         - float(np.abs(k[:, 0] - cx).max()))
    return float(np.mean(reach)) if reach else None


def auto_width_scale(Q: np.ndarray, profile: Tuple[np.ndarray, np.ndarray], side_pts: np.ndarray, cx: float,
                     cz: float, depth: float, ear_y: float) -> Tuple[float, Dict[str, Any]]:
    """``(width_scale, report)`` of the automatic hair width: 1 when the placed hair ``Q``'s ``side_reach`` is at
    most ``SIDE_REACH_MAX_M`` (or there is none), else the largest ``s`` in [``WIDTH_AUTO_MIN``, 1] whose
    ``narrow_sides(Q, profile, cx, s)`` keeps it there — bisection, rounded down to ``WIDTH_AUTO_STEP`` —
    ``WIDTH_AUTO_MIN`` when even that does not. ``report``: the reach before and after, the target."""
    def reach(s: float) -> Optional[float]:
        X = narrow_sides(Q, profile, cx, s) if s != 1.0 else Q
        return side_reach(X, side_pts, cx, cz, depth, ear_y)

    r1 = reach(1.0)
    info: Dict[str, Any] = {"target_m": SIDE_REACH_MAX_M, "reach_m": None if r1 is None else round(r1, 5)}
    if r1 is None or r1 <= SIDE_REACH_MAX_M:
        return 1.0, dict(info, reach_after_m=info["reach_m"])
    lo, hi = WIDTH_AUTO_MIN, 1.0
    if (reach(lo) or 0.0) > SIDE_REACH_MAX_M:
        s = lo
    else:
        for _ in range(30):
            mid = (lo + hi) / 2
            if (reach(mid) or 0.0) <= SIDE_REACH_MAX_M:
                lo = mid
            else:
                hi = mid
        s = max(WIDTH_AUTO_MIN, math.floor(lo / WIDTH_AUTO_STEP + 1e-6) * WIDTH_AUTO_STEP)
    after = reach(s)
    return round(s, 4), dict(info, reach_after_m=None if after is None else round(after, 5))


# --- scalp cap -----------------------------------------------------------------------------------------------------

def face_weight(points: np.ndarray, centre_xz: Tuple[float, float]) -> np.ndarray:
    """Per point how much of the face sector it lies in: 1 within ``FACE_SECTOR_DEG`` of the front (+z) about the
    head centre ``centre_xz`` = ``(cx, cz)``, 0 beyond ``FACE_SECTOR_DEG + FACE_SECTOR_FADE_DEG``, linear between."""
    X = np.asarray(points, np.float64).reshape(-1, 3)
    azimuth = np.degrees(np.abs(np.arctan2(X[:, 0] - centre_xz[0], X[:, 2] - centre_xz[1])))
    return np.clip((FACE_SECTOR_DEG + FACE_SECTOR_FADE_DEG - azimuth) / FACE_SECTOR_FADE_DEG, 0.0, 1.0)


BACK_COVER_SECTOR_DEG = 150.0  # the back of the head, for tilt_back_drop's coverage (Ruling A85)
BACK_COVER_BAND_M = 0.01       # its bands
BACK_COVER_REACH_M = 0.012     # a body vertex is covered when a hair vertex lies this close
BACK_COVER_MIN = 0.9           # a band the cap reaches down into is covered this much


def back_weight(points: np.ndarray, centre_xz: Tuple[float, float]) -> np.ndarray:
    """Per point how far it lies towards the back (Ruling A85): 0 up to ``FACE_SECTOR_DEG + FACE_SECTOR_FADE_DEG``
    of azimuth about the head centre ``centre_xz`` (where ``face_weight`` ends), 1 at the back (180 deg), linear
    between."""
    X = np.asarray(points, np.float64).reshape(-1, 3)
    azimuth = np.degrees(np.abs(np.arctan2(X[:, 0] - centre_xz[0], X[:, 2] - centre_xz[1])))
    start = FACE_SECTOR_DEG + FACE_SECTOR_FADE_DEG
    return np.clip((azimuth - start) / (180.0 - start), 0.0, 1.0)


def tilt_back_drop(tilt_deg: float, depth: float, P: np.ndarray, head_v: np.ndarray, hair_X: np.ndarray,
                   centre_xz: Tuple[float, float], hairline: float) -> float:
    """How far the cap's floor drops at the back of the head under a MANUAL forward tilt (Ruling A85; 0 for a tilt
    <= 0). The tilt lifts the back hair up the occiput (Vallerie at 30 deg: skin between the locks from 1.555 m up
    to the cap edge at 1.594 m — a hole), so the cap follows the hair down: from ``hairline`` downward in bands of
    ``BACK_COVER_BAND_M``, as long as at least ``BACK_COVER_MIN`` of the Head-weighted body vertices of the back
    (``|azimuth| >= BACK_COVER_SECTOR_DEG``) in the band have a hair vertex within ``BACK_COVER_REACH_M`` — the cap
    ends where the hair stops covering it, never below the hair (the hard edge). At most ``depth * sin(tilt)``,
    how far a point a whole head depth behind the pivot rises."""
    from scipy.spatial import cKDTree
    if tilt_deg <= 0.0 or len(hair_X) == 0:
        return 0.0
    X = np.asarray(P, np.float64)[np.asarray(head_v, bool)]
    azimuth = np.degrees(np.abs(np.arctan2(X[:, 0] - centre_xz[0], X[:, 2] - centre_xz[1])))
    X = X[azimuth >= BACK_COVER_SECTOR_DEG]
    if not len(X):
        return 0.0
    covered = cKDTree(hair_X).query(X, distance_upper_bound=BACK_COVER_REACH_M)[0] <= BACK_COVER_REACH_M
    most = float(depth) * math.sin(math.radians(float(tilt_deg)))
    y = float(hairline)
    while float(hairline) - y < most:
        band = (X[:, 1] >= y - BACK_COVER_BAND_M) & (X[:, 1] < y)
        if band.sum() < 6 or covered[band].mean() < BACK_COVER_MIN:
            break
        y -= BACK_COVER_BAND_M
    return min(most, float(hairline) - y)


def fringe_floor(hairline: Optional[float], landmarks: Optional[Dict[str, float]]) -> Optional[float]:
    """The natural hairline height the cap ends at in the face (Ruling A80b) when the front ``hairline`` is a fringe
    — at or below the landmarks' brow line: ``hairline_target(brow, crown)``; None without a hairline, without
    landmarks or above the brow (no fringe: the cap keeps the hairline)."""
    if hairline is None or not landmarks or landmarks.get("brow_y") is None or landmarks.get("crown_y") is None:
        return None
    if hairline > float(landmarks["brow_y"]):
        return None
    return hairline_target(float(landmarks["brow_y"]), float(landmarks["crown_y"]))


def cap_floor(hairline: float, face_y: Optional[float], centre_xz: Tuple[float, float], back_drop: float = 0.0,
              shape: Optional[Dict[str, Any]] = None):
    """The cap's floor per point (Ruling A80): ``floor(points (N, 3)) -> (N,)`` heights, the hairline lifted towards
    ``face_y`` (``fringe_floor``) by ``face_weight``: ``hairline + w * max(0, face_y - hairline)``. The cap's edge
    lies ``CAP_TUCK_M`` above it, the fill cards land on it. Without ``face_y`` or with one at or below the hairline
    the floor is the hairline everywhere.

    ``back_drop`` (Ruling A85, ``tilt_back_drop``; > 0 only under a manual forward tilt): behind the face sector the
    floor is lowered by up to that much — 0 at ``FACE_SECTOR_DEG + FACE_SECTOR_FADE_DEG`` (85 deg), all of it at the
    back (180 deg), linear between (``back_weight``) — the face part is unchanged. 0: the floor above, bit for bit.

    ``shape`` (Ruling A89, ``hairline_shape``): its offset (``hairline_offset``) is added — the arc and the temple's
    turn down. None: the floor above, bit for bit."""
    lift = 0.0 if face_y is None else max(0.0, float(face_y) - float(hairline))

    def base(X: np.ndarray) -> np.ndarray:
        if back_drop > 0.0:
            plain = float(hairline) - float(back_drop) * back_weight(X, centre_xz)
            return plain + lift * face_weight(X, centre_xz)
        if lift <= 0.0:
            return np.full(len(X), float(hairline))
        return float(hairline) + lift * face_weight(X, centre_xz)

    def floor(points: np.ndarray) -> np.ndarray:
        X = np.asarray(points, np.float64).reshape(-1, 3)
        if shape is None:
            return base(X)
        return base(X) + hairline_offset(X, centre_xz, shape)
    return floor


def hairline_offset(points: np.ndarray, centre_xz: Tuple[float, float], shape: Dict[str, Any]) -> np.ndarray:
    """The floor's offset of the hairline shape per point (Ruling A89): by the absolute azimuth ``a`` about
    ``centre_xz``, with ``a1 = HAIRLINE_ARC_DEG`` and the turn's span ``t = shape["turn_deg"]``:
    ``rise = HAIRLINE_ARC_RISE_M * (1 - cos(pi * min(a, a1) / a1)) / 2``, ``s = smoothstep((a - a1) / t)``, offset
    ``rise * (1 - s) - HAIRLINE_DROP_M * s``, times the side fade ``1 - smoothstep((a - 85) / 15)`` (0 from 100 deg
    on)."""
    X = np.asarray(points, np.float64).reshape(-1, 3)
    a = np.abs(np.degrees(np.arctan2(X[:, 0] - centre_xz[0], X[:, 2] - centre_xz[1])))
    a1, span = HAIRLINE_ARC_DEG, float(shape["turn_deg"])
    rise = HAIRLINE_ARC_RISE_M * (1.0 - np.cos(np.pi * np.minimum(a, a1) / a1)) / 2.0
    u = np.clip((a - a1) / span, 0.0, 1.0)
    s = u * u * (3.0 - 2.0 * u)
    lo, hi = HAIRLINE_SIDE_FADE_DEG
    v = np.clip((a - lo) / (hi - lo), 0.0, 1.0)
    fade = 1.0 - v * v * (3.0 - 2.0 * v)
    return (rise * (1.0 - s) - HAIRLINE_DROP_M * s) * fade


def hairline_shape(P: np.ndarray, F: np.ndarray, head_v: np.ndarray, centre_xz: Tuple[float, float],
                   floor) -> Dict[str, Any]:
    """The shape of the front hairline (Ruling A89): ``{turn_deg, radius_m}``. ``radius_m``: the median horizontal
    distance from ``centre_xz`` of the head's points (the Head-weighted vertices and the centroids of the faces
    between them) ``HAIRLINE_RADIUS_BAND_M`` under ``floor`` (the cap's floor without the shape) in front
    (|azimuth| <= 90), 0.08 without one; ``turn_deg`` = ``HAIRLINE_TURN_ARC_M`` as azimuth at that radius."""
    P = np.asarray(P, np.float64)
    F = np.asarray(F, np.int64).reshape(-1, 3)
    head_v = np.asarray(head_v, bool)
    pts = np.vstack([P[head_v], P[F[head_v[F].all(1)]].mean(1)])
    signed = np.degrees(np.arctan2(pts[:, 0] - centre_xz[0], pts[:, 2] - centre_xz[1]))
    below = floor(pts) - pts[:, 1]
    band = (below > HAIRLINE_RADIUS_BAND_M[0]) & (below <= HAIRLINE_RADIUS_BAND_M[1]) & (np.abs(signed) <= 90.0)
    radius = float(np.median(np.hypot(pts[band, 0] - centre_xz[0], pts[band, 2] - centre_xz[1]))) if band.any() \
        else 0.08
    return {"turn_deg": round(math.degrees(HAIRLINE_TURN_ARC_M / max(radius, 1e-3)), 4), "radius_m": round(radius, 5)}


def _scalp_cap(body, head_w: np.ndarray, hair_X: np.ndarray, sdf, floor_y: Optional[float] = None,
               landmarks: Optional[Dict[str, float]] = None, tilt_deg: float = 0.0, shaped: bool = True
               ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, Optional[float], Dict[str, Any]]:
    """``(positions, faces, normals, hairline_y, info)`` of the scalp cap (faces index the returned positions).

    Rigged body triangles whose three vertices carry Head weight > 0.5, reaching above the cap's edge and whose
    nearest hair vertex is within ``CAP_REACH_M``, minus the inner-wall ones (centroid deeper than
    ``CAP_INNER_DEPTH_M`` inside the body SDF), cut along the edge (``clip_patch``); offset ``CAP_OFFSET_M`` along
    the outward vertex normals. The edge lies ``CAP_TUCK_M`` above the floor ``cap_floor``: the front hairline —
    the lowest hair vertex with ``z > head cz + 0.25 depth`` and ``|x - head cx| < 0.15 width`` (head bbox = the
    Head-weighted vertices) at or above ``floor_y`` (the nasion) — lifted in the face sector to ``fringe_floor``
    when it is a fringe (Ruling A80b; ``landmarks`` = the placement's). ``tilt_deg``: a MANUAL tilt (0 for an automatic
    one) — behind the face sector the floor drops by ``tilt_back_drop`` (Ruling A85, ``info.back_drop_m``). Face normals are oriented by the SDF gradient at the centroid before they are accumulated into vertex
    normals — the generator body's winding is never trusted — and the winding is flipped to match, so a cap face
    looks outward.

    ``shaped`` (Ruling A89): the floor carries ``hairline_shape`` (``info.shape``, the same dict ``cap_floor`` takes,
    so the fill lands on the same floor), and the cap's last ``CAP_EDGE_FADE_M`` above its edge sinks to
    ``CAP_EDGE_SINK_M`` under the body (``info.edge_fade_m``). False: the cap of FIT hair 16, bit for bit.
    """
    from scipy.spatial import cKDTree
    P, F = body.positions, body.faces
    head_v = head_w > 0.5
    box = _head_box(P, head_v)
    cx, cz, width, depth = box
    front = _front_strip(hair_X, box, floor_y)
    empty = (np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 3)))
    hairline = front_hairline(hair_X, box, floor_y)
    if hairline is None:
        return (*empty, None, {"note": "no hair in front of the head: no hairline, no cap"})
    centroid = P[F].mean(1)
    near, _ = cKDTree(hair_X).query(centroid, distance_upper_bound=CAP_REACH_M * 1.0001)
    edge_y = hairline + CAP_TUCK_M
    face_y = fringe_floor(hairline, landmarks)
    back_drop = tilt_back_drop(tilt_deg, depth, P, head_v, hair_X, (cx, cz), hairline) if tilt_deg else 0.0
    shape = (hairline_shape(P, F, head_v, (cx, cz), cap_floor(hairline, face_y, (cx, cz), back_drop))
             if shaped else None)
    floor = cap_floor(hairline, face_y, (cx, cz), back_drop, shape)
    level = P[:, 1] - (floor(P) + CAP_TUCK_M)
    sel = head_v[F].all(1) & (level[F].max(1) > 0) & (near <= CAP_REACH_M)
    candidates = int(sel.sum())
    sel[sel] = sdf.sample(centroid[sel]) > -CAP_INNER_DEPTH_M
    if not sel.any():
        return (*empty, hairline, {"note": "no scalp triangle above the hairline near the hair"})
    Pc, Fcut = clip_patch(P, F[sel], level)
    if shape is None:
        V, Fl, N, flipped = offset_patch(Pc, Fcut, sdf, CAP_OFFSET_M)
    else:
        # the soft edge: the offset runs from CAP_OFFSET_M (CAP_EDGE_FADE_M or more over the edge) down to
        # -CAP_EDGE_SINK_M on the edge, measured on the body (offset 0)
        V0, Fl, N, flipped = offset_patch(Pc, Fcut, sdf, 0.0)
        over = V0[:, 1] - (floor(V0) + CAP_TUCK_M)
        t = np.clip(over / CAP_EDGE_FADE_M, 0.0, 1.0)
        V = V0 + (-CAP_EDGE_SINK_M + (CAP_OFFSET_M + CAP_EDGE_SINK_M) * t)[:, None] * N
    lifted = face_y is not None and face_y > hairline
    brow_y = (landmarks or {}).get("brow_y")
    info = {"head_centre_xz": [round(float(cx), 5), round(float(cz), 5)],
            "head_width_m": round(float(width), 5), "head_depth_m": round(float(depth), 5),
            "front_hair_vertices": int(front.sum()), "flipped_faces": flipped,
            "inner_wall_dropped": candidates - int(sel.sum()), "edge_y": round(float(edge_y), 5),
            "brow_y": None if brow_y is None else round(float(brow_y), 5),
            "face_floor_y": round(float(face_y), 5) if lifted else None,
            "face_edge_y": round(float((face_y if lifted else hairline) + CAP_TUCK_M), 5),
            "face_lift_m": round(float(face_y - hairline), 5) if lifted else 0.0}
    if back_drop > 0.0:
        info["back_drop_m"] = back_drop
    if shape is not None:
        info["shape"] = shape
        info["edge_fade_m"] = [CAP_EDGE_FADE_M, -CAP_EDGE_SINK_M]
    return V, Fl, N, hairline, info


def clip_patch(P: np.ndarray, F: np.ndarray, level: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """``(positions, faces)``: the triangles ``F`` (indices into ``P``) cut to where ``level`` (per vertex of ``P``,
    linear across a triangle) is >= 0. A triangle with every vertex at or above 0 stays, one with every vertex below
    goes; a crossing one keeps its part on the >= 0 side — one vertex above: one triangle, two above: two — with new
    vertices where its edges cross 0, shared by the triangles on either side of the edge (appended after ``P``).
    The cut follows the level's zero line, not the triangles. Winding is kept."""
    P = np.asarray(P, np.float64)
    F = np.asarray(F, np.int64).reshape(-1, 3)
    level = np.asarray(level, np.float64)
    extra: List[np.ndarray] = []
    at: Dict[Tuple[int, int], int] = {}

    def cross(i: int, j: int) -> int:
        key = (min(i, j), max(i, j))
        if key not in at:
            t = level[i] / (level[i] - level[j])
            at[key] = len(P) + len(extra)
            extra.append(P[i] + t * (P[j] - P[i]))
        return at[key]

    out: List[Tuple[int, int, int]] = []
    for tri in F:
        up = level[tri] >= 0
        k = int(up.sum())
        if k == 3:
            out.append(tuple(int(v) for v in tri))
        elif k == 1 or k == 2:
            r = int(np.flatnonzero(up if k == 1 else ~up)[0])          # the lone vertex, kept in winding order
            a, b, c = (int(tri[(r + q) % 3]) for q in range(3))
            ab, ac = cross(a, b), cross(a, c)
            if k == 1:
                out.append((a, ab, ac))
            else:
                out += [(ab, b, c), (ab, c, ac)]
    Pout = np.vstack([P, np.asarray(extra).reshape(-1, 3)])
    return Pout, np.asarray(out, np.int64).reshape(-1, 3)


def offset_patch(P: np.ndarray, Fc: np.ndarray, sdf, offset: float
                 ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """``(positions, faces, normals, flipped)`` of the body triangles ``Fc`` (indices into ``P``) as their own patch,
    moved ``offset`` out along the outward vertex normals. Face normals are oriented by the SDF gradient at the
    centroid before they are accumulated into vertex normals — the generator body's winding is never trusted — and
    the winding is flipped to match, so a face looks outward (``flipped`` = how many were)."""
    used, Fl = np.unique(Fc, return_inverse=True)
    Fl = Fl.reshape(-1, 3)
    V = P[used]
    fn = np.cross(V[Fl[:, 1]] - V[Fl[:, 0]], V[Fl[:, 2]] - V[Fl[:, 0]])
    flip = (fn * sdf.grad(V[Fl].mean(1))).sum(1) < 0
    fn[flip] *= -1
    Fl[flip] = Fl[flip][:, [0, 2, 1]]
    N = np.zeros_like(V)
    for i in range(3):
        np.add.at(N, Fl[:, i], fn)
    length = np.linalg.norm(N, axis=1, keepdims=True)
    grad = sdf.grad(V)
    fallback = grad / np.maximum(np.linalg.norm(grad, axis=1, keepdims=True), 1e-12)
    N = np.where(length > 1e-12, N / np.maximum(length, 1e-12), fallback)
    return V + offset * N, Fl, N, int(flip.sum())


def _smoothstep(x) -> np.ndarray:
    x = np.clip(np.asarray(x, np.float64), 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def hair_flow(X: np.ndarray, F: np.ndarray, U: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(centroids, directions, weights)`` of the hair's flow (Ruling A89b): per hair face whose strip ``v`` changes
    across it, the unit direction of falling ``v`` in the face's plane — root -> tip, the strip runs from v 1 at the
    root to 0 at the tip — at its centroid, weighted by its area. Faces without a v gradient (a row's cross section)
    are left out. ``X`` the hair positions, ``F`` its faces, ``U`` its UVs (HairDeck's, before any turn round)."""
    X = np.asarray(X, np.float64)
    F = np.asarray(F, np.int64).reshape(-1, 3)
    v = np.asarray(U, np.float64).reshape(-1, 2)[:, 1]
    p0, p1, p2 = X[F[:, 0]], X[F[:, 1]], X[F[:, 2]]
    e1, e2 = p1 - p0, p2 - p0
    n = np.cross(e1, e2)
    nn = (n * n).sum(1)
    dv1, dv2 = (v[F[:, 1]] - v[F[:, 0]])[:, None], (v[F[:, 2]] - v[F[:, 0]])[:, None]
    grad = (dv1 * np.cross(n, e2) * -1.0 + dv2 * np.cross(n, e1)) / np.maximum(nn, 1e-30)[:, None]
    # grad v = (dv1 (e2 x n) + dv2 (n x e1)) / |n|^2
    g = np.linalg.norm(grad, axis=1)
    keep = (nn > 1e-16) & (g > 1e-6)
    area = 0.5 * np.sqrt(nn[keep])
    return (X[F[keep]].mean(1), -grad[keep] / g[keep, None], area)


def root_fade(X: np.ndarray, U: np.ndarray, card: np.ndarray, *, fade: float = ROOT_FADE_M,
              share: float = ROOT_FADE_SHARE) -> np.ndarray:
    """The vertex alpha of the cards' root fade (Ruling A89b), per vertex: a row of a card (its vertices at one ``v``)
    at the distance ``s`` along the card from its root row (``v`` = the card's largest; the distance runs over the
    row centres) gets ``smoothstep(s / L)``, ``L = min(fade, share * the card's length)``; 1 for card -1 and for a
    card without a ``v`` run."""
    X = np.asarray(X, np.float64)
    card = np.asarray(card, np.int64).reshape(-1)
    v = np.round(np.asarray(U, np.float64).reshape(-1, 2)[:, 1], 6)
    alpha = np.ones(len(card))
    hair = np.flatnonzero(card >= 0)
    if not len(hair):
        return alpha
    rows, inv = np.unique(np.stack([card[hair].astype(np.float64), -v[hair]], 1), axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    nr = len(rows)
    cnt = np.bincount(inv, minlength=nr).astype(np.float64)
    cen = np.stack([np.bincount(inv, X[hair, k], nr) for k in range(3)], 1) / cnt[:, None]
    rc = rows[:, 0].astype(np.int64)            # sorted by card, then root (largest v) first
    step = np.r_[0.0, np.linalg.norm(np.diff(cen, axis=0), axis=1)]
    first = np.r_[True, rc[1:] != rc[:-1]]
    step[first] = 0.0
    run = np.cumsum(step)
    start = run[np.maximum.accumulate(np.where(first, np.arange(nr), 0))]
    s = run - start
    total = np.zeros(int(rc.max()) + 1)
    np.maximum.at(total, rc, s)
    length = np.minimum(fade, share * total[rc])
    a = np.where(length > 1e-9, _smoothstep(s / np.maximum(length, 1e-12)), 1.0)
    alpha[hair] = a[inv]
    return alpha


def _scalp_hair(Vc: np.ndarray, Fc: np.ndarray, hair: np.ndarray, sdf, crown: np.ndarray, floor, flow,
                front: Optional[Tuple[float, float]]
                ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, Dict[str, Any]]:
    """``scalp_fill_cards`` with ``flow`` (Ruling A89b — the constants' comment at ``SCALP_HAIR_ON``): short cards
    rooted on the open scalp, growing along the strands' flow, shorter, narrower and fewer towards the cap's edge,
    tips spread over ``SCALP_TIP_SPAN_M`` around it. Same return as ``scalp_fill_cards``; the report carries
    ``alpha`` (per vertex, the root fade) for the caller to pop."""
    from scipy.spatial import cKDTree
    from app.core.garment_fit import _unit
    empty = (np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 2)), np.zeros((0, 3)),
             np.zeros(0, np.int64))
    report: Dict[str, Any] = {"mode": "scalp_hair", "open_points": 0, "cap_tris": int(len(Fc)), "cards": 0,
                              "vertices": 0}
    # candidate roots: a barycentric lattice SCALP_SEED_STEP_M apart on every cap triangle
    pts: List[np.ndarray] = []
    for tri in Vc[Fc]:
        m = int(min(40, max(1, math.ceil(max(np.linalg.norm(tri[1] - tri[0]), np.linalg.norm(tri[2] - tri[0]),
                                                 np.linalg.norm(tri[2] - tri[1])) / SCALP_SEED_STEP_M))))
        i, j = np.meshgrid(np.arange(m + 1), np.arange(m + 1), indexing="ij")
        ok = i + j <= m
        a, b = (i[ok] + 1.0 / 3.0) / (m + 1.0), (j[ok] + 1.0 / 3.0) / (m + 1.0)
        pts.append(tri[0] + a[:, None] * (tri[1] - tri[0]) + b[:, None] * (tri[2] - tri[0]))
    cand = np.concatenate(pts) if pts else np.zeros((0, 3))
    near, _ = cKDTree(hair).query(cand)
    open_ = near > FILL_COVER_M
    if front is not None:
        open_ |= (cand[:, 2] > front[0]) & (cand[:, 1] < floor(cand) + front[1])
    cand = cand[open_]
    report["open_points"] = int(len(cand))
    seeds: List[np.ndarray] = []
    grid: Dict[Tuple[int, int, int], List[int]] = {}
    for c in cand:
        key = tuple(int(x) for x in np.floor(c / SCALP_SPACING_M))
        hit = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for s_i in grid.get((key[0] + dx, key[1] + dy, key[2] + dz), ()):
                        if np.linalg.norm(seeds[s_i] - c) < SCALP_SPACING_M:
                            hit = True
                            break
                    if hit:
                        break
                if hit:
                    break
            if hit:
                break
        if not hit:
            grid.setdefault(key, []).append(len(seeds))
            seeds.append(c)
    cap_tree = cKDTree(Vc)
    crown = np.asarray(crown, np.float64)
    fc, fd, fw = (np.asarray(a, np.float64) for a in flow)
    ftree = cKDTree(fc) if len(fc) else None

    def direction(p: np.ndarray, n: np.ndarray) -> np.ndarray:
        """The unit tangent the hair grows along at ``p`` (normal ``n``): coherent flow + the crown's share."""
        t = (p - crown) - ((p - crown) @ n) * n
        lt = np.linalg.norm(t)
        tc = t / lt if lt > 1e-6 else np.zeros(3)
        d = FLOW_CROWN_SHARE * tc
        if ftree is not None:
            idx = ftree.query_ball_point(p, 3.0 * FLOW_SIGMA_M)
            if idx:
                idx = np.asarray(idx)
                # only hair on this side of the scalp: none behind the point's tangent plane (the far side of
                # the skull, the hair hanging behind the ear)
                idx = idx[(fc[idx] - p) @ n > -FLOW_BEHIND_M]
            if len(idx):
                w = fw[idx] * np.exp(-0.5 * (np.linalg.norm(fc[idx] - p, axis=1) / FLOW_SIGMA_M) ** 2)
                s = (w[:, None] * fd[idx]).sum(0)
                W = float(w.sum())
                ls = float(np.linalg.norm(s))
                if W > 1e-12 and ls > 1e-12:
                    f = s / ls
                    f = f - (f @ n) * n
                    lf = np.linalg.norm(f)
                    if lf > 1e-6:
                        d = d + (ls / W) * f / lf
        ld = np.linalg.norm(d)
        return d / ld if ld > 1e-6 else np.zeros(3)

    def onto(p: np.ndarray, off: float) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        n = _unit(np.asarray(sdf.grad(p[None]), np.float64))[0]
        p = p - (float(sdf.sample(p[None])[0]) - off) * n
        n = _unit(np.asarray(sdf.grad(p[None]), np.float64))[0]
        return p, n, direction(p, n)

    def over_edge(p: np.ndarray) -> float:
        return float(p[1] - floor(p[None])[0] - CAP_TUCK_M)

    V: List[np.ndarray] = []
    UV: List[np.ndarray] = []
    N: List[np.ndarray] = []
    F: List[np.ndarray] = []
    A: List[np.ndarray] = []
    ids: List[np.ndarray] = []
    dropped = 0
    for k, seed in enumerate(seeds):
        h0 = over_edge(seed)
        grow = float(_smoothstep(h0 / SCALP_GROW_M))
        keep = SCALP_KEEP_EDGE + (1.0 - SCALP_KEEP_EDGE) * float(_smoothstep(h0 / SCALP_KEEP_RAMP_M))
        if (k * GOLDEN_2) % 1.0 > keep:
            dropped += 1
            continue
        length = (SCALP_LEN_EDGE_M + (SCALP_LEN_FAR_M - SCALP_LEN_EDGE_M) * grow) \
            * (1.0 + SCALP_LEN_JITTER * (2.0 * ((k * GOLDEN) % 1.0) - 1.0))
        width = SCALP_WIDTH_EDGE_M + (FILL_WIDTH_M - SCALP_WIDTH_EDGE_M) * grow
        stop = SCALP_TIP_SPAN_M[0] + (SCALP_TIP_SPAN_M[1] - SCALP_TIP_SPAN_M[0]) * ((k * GOLDEN_3) % 1.0)
        layer = FILL_OFFSET_M + SCALP_LAYER_M * ((k * GOLDEN) % 1.0)
        lift = SCALP_ROOT_LIFT_M * grow
        n_rows = int(min(SCALP_ROWS_MAX, max(3, math.ceil(length / SCALP_ROW_M) + 1)))
        step = length / (n_rows - 1)
        p, n, t = onto(seed, layer + lift)
        if not np.linalg.norm(t) > 0.5 or over_edge(p) < stop:
            continue
        # the root lies upstream of the seed by SCALP_ROOT_BACK of the length (against the flow, on the cap): the
        # seed's own spot is covered by the card's body, not its faded root, and a seed beside the strands roots
        # under them
        for _ in range(SCALP_BACK_STEPS):
            q, n2, t2 = onto(p - (SCALP_ROOT_BACK * length / SCALP_BACK_STEPS) * t, layer + lift)
            if (cap_tree.query(q)[0] > FILL_CAP_REACH_M or not np.linalg.norm(t2) > 0.5
                    or float(t2 @ t) < FILL_MAX_TURN_COS):
                break
            p, n, t = q, n2, t2
        rows = [(p, n, t)]
        for r in range(1, n_rows):
            off = layer + lift * (1.0 - r / (n_rows - 1))
            q, n2, t2 = onto(p + step * t, off)
            hq, hp = over_edge(q), over_edge(p)
            if hq < stop:
                f = (hp - stop) / max(hp - hq, 1e-12)
                if f > FILL_LAND_MIN:
                    q, n2, t2 = onto(p + f * step * t, off)
                    if np.linalg.norm(t2) > 0.5:
                        rows.append((q, n2, t2))
                break
            if (cap_tree.query(q)[0] > FILL_CAP_REACH_M or not np.linalg.norm(t2) > 0.5
                    or float(t2 @ t) < FILL_MAX_TURN_COS):
                break
            rows.append((q, n2, t2))
            p, t = q, t2
        if len(rows) < 2:
            continue
        centres = np.array([r[0] for r in rows])
        run = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(centres, axis=0), axis=1))]
        if run[-1] < SCALP_MIN_LEN_M:
            continue
        # the vertex alpha runs LINEARLY between rows SCALP_ROW_M apart, so a root faded only on its own row still
        # shows nearly full width 1 mm in (the alpha there is a fifth of row 1's); rows inside the fade at
        # SCALP_ROOT_INSERT of SCALP_ROOT_FADE_M make the interpolated alpha follow the smoothstep, so the root opens
        # from nothing
        extra = [f * SCALP_ROOT_FADE_M for f in SCALP_ROOT_INSERT if f * SCALP_ROOT_FADE_M < run[1] - 1e-4]
        if extra:
            (p0, n0, t0), (p1, n1, t1) = rows[0], rows[1]
            ins = []
            for dist in extra:
                a = dist / run[1]
                ins.append((p0 + a * (p1 - p0), _unit(((1 - a) * n0 + a * n1)[None])[0],
                            _unit(((1 - a) * t0 + a * t1)[None])[0]))
            rows = [rows[0], *ins, *rows[1:]]
            centres = np.array([r[0] for r in rows])
            run = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(centres, axis=0), axis=1))]
        s = run / run[-1]
        wid = width * (SCALP_ROOT_WIDTH + (1.0 - SCALP_ROOT_WIDTH) * _smoothstep(s / 0.25)) \
            * (1.0 - (1.0 - SCALP_TIP_WIDTH) * _smoothstep((s - 0.6) / 0.4))
        alpha = _smoothstep(run / SCALP_ROOT_FADE_M) * _smoothstep((run[-1] - run) / TIP_FADE_M)
        base = sum(len(v) for v in V)
        pts_c, nrm, uv, al = [], [], [], []
        for (q, nq, tq), w, sv, aq in zip(rows, wid, s, alpha):
            b = _unit(np.cross(tq, nq)[None])[0] * (w / 2)
            pts_c += [q - b, q + b]
            nrm += [nq, nq]
            uv += [(0.0, 1.0 - sv), (1.0, 1.0 - sv)]
            al += [aq, aq]
        a_ = base + 2 * np.arange(len(rows) - 1)
        F.append(np.concatenate([np.stack([a_, a_ + 1, a_ + 3], 1), np.stack([a_, a_ + 3, a_ + 2], 1)]))
        V.append(np.asarray(pts_c))
        N.append(np.asarray(nrm))
        UV.append(np.asarray(uv))
        A.append(np.asarray(al))
        ids.append(np.full(len(pts_c), len(ids), np.int64))
    report.update(seeds=len(seeds), dropped_at_edge=dropped)
    if not V:
        return (*empty, report)
    Vf = np.concatenate(V)
    report.update(cards=len(V), vertices=int(len(Vf)), alpha=np.concatenate(A))
    return Vf, np.concatenate(F).astype(np.int64), np.concatenate(UV), np.concatenate(N), np.concatenate(ids), report


def scalp_fill_cards(Vc: np.ndarray, Fc: np.ndarray, hair: np.ndarray, sdf, crown: np.ndarray, floor_y,
                     front: Optional[Tuple[float, float]] = None, land_jitter: float = 0.0, flow=None
                     ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, Dict[str, Any]]:
    """``(V, F, UV, normals, card, report)`` of the flat cards that fill the open scalp (``FILL_COVER_M`` and the
    rest above): ``Vc`` / ``Fc`` the cap, ``hair`` the fitted hair cards' vertices, ``sdf`` the body, ``crown`` the
    head's top point, ``floor_y`` the cap's floor — a height, or per point (``cap_floor``: lifted to the natural
    hairline in the face on a fringe, Ruling A80b) — (a card running down to it ends with a row exactly on it), ``front`` = ``(z_min,
    above_m)``: cap triangles whose centroid lies in front of ``z_min`` and less than ``above_m`` above the floor
    are open whatever hair lies near (the hair ending band, ``CAP_TUCK_M + FILL_EDGE_BAND_M``). Each card is rows
    of two vertices (left, right), root row first; ``card`` numbers the fill cards 0.. in order; ``UV`` u 0 / 1,
    v from 1 at the root row to 0 at the tip row by the distance along the card — the whole strip on every card,
    so a card cut short still ends in the strip's ragged tips, not mid-strand. A card that lands on the floor reaches v
    ``FILL_EDGE_V`` where it crosses the cap's edge (``CAP_TUCK_M`` above the floor) and 0 on the floor: its strands
    end around and below the cap's edge. Empty arrays without an open cap triangle.

    Ruling A89: ``land_jitter``: card ``k`` (in seed order) lands ``land_jitter * frac(k * GOLDEN)`` under the floor,
    so the strands do not end on one line.

    Ruling A89b: with ``flow`` (``hair_flow`` of the fitted hair) the fill is scalp hair instead (``_scalp_hair``;
    ``land_jitter`` unused, the report carries the root fade's ``alpha``). None: the fill above, bit for bit."""
    from scipy.spatial import cKDTree
    from app.core.garment_fit import _unit
    empty = (np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 2)), np.zeros((0, 3)),
             np.zeros(0, np.int64))
    Vc = np.asarray(Vc, np.float64)
    Fc = np.asarray(Fc, np.int64).reshape(-1, 3)
    hair = np.asarray(hair, np.float64).reshape(-1, 3)
    if not len(Fc) or not len(hair):
        return (*empty, {"open_tris": 0, "cards": 0, "vertices": 0})
    if callable(floor_y):
        floor = floor_y
    else:
        def floor(points: np.ndarray) -> np.ndarray:
            return np.full(len(np.asarray(points).reshape(-1, 3)), float(floor_y))
    if flow is not None:
        return _scalp_hair(Vc, Fc, hair, sdf, crown, floor, flow, front)
    centroid = Vc[Fc].mean(1)
    near, _ = cKDTree(hair).query(centroid)
    open_ = near > FILL_COVER_M
    if front is not None:
        open_ |= (centroid[:, 2] > front[0]) & (centroid[:, 1] < floor(centroid) + front[1])
    seeds: List[np.ndarray] = []
    for c in centroid[open_]:
        if not seeds or np.linalg.norm(np.asarray(seeds) - c, axis=1).min() >= FILL_SPACING_M:
            seeds.append(c)
    report: Dict[str, Any] = {"open_tris": int(open_.sum()), "cap_tris": int(len(Fc)), "cards": 0, "vertices": 0}
    cap_tree = cKDTree(Vc)
    crown = np.asarray(crown, np.float64)

    def onto(p: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``p`` moved to ``FILL_OFFSET_M`` above the body, its normal there and the away-from-crown tangent."""
        n = _unit(np.asarray(sdf.grad(p[None]), np.float64))[0]
        p = p - (float(sdf.sample(p[None])[0]) - FILL_OFFSET_M) * n
        n = _unit(np.asarray(sdf.grad(p[None]), np.float64))[0]
        t = (p - crown) - ((p - crown) @ n) * n
        length = np.linalg.norm(t)
        return p, n, (t / length if length > 1e-6 else np.zeros(3))

    step = FILL_LENGTH_M / (FILL_ROWS - 1)
    half = (FILL_ROWS - 1) // 2
    V: List[np.ndarray] = []
    UV: List[np.ndarray] = []
    N: List[np.ndarray] = []
    F: List[np.ndarray] = []
    ids: List[np.ndarray] = []
    for k_seed, seed in enumerate(seeds):
        row0 = onto(seed)
        if not np.linalg.norm(row0[2]) > 0.5:
            continue
        sink = float(land_jitter) * ((k_seed * GOLDEN) % 1.0)
        rows = {0: row0}
        landed = False
        for sign in (1, -1):
            p, _, t = row0
            for k in range(1, half + 1):
                q, n, t2 = onto(p + sign * step * t)
                over_q = q[1] - float(floor(q[None])[0]) + sink
                if over_q < 0:
                    # the last row lands on the floor: the step cut where it crosses the floor
                    over_p = p[1] - float(floor(p[None])[0]) + sink
                    f = over_p / max(over_p - over_q, 1e-12)
                    if f > FILL_LAND_MIN:
                        q, n, t2 = onto(p + f * sign * step * t)
                        if np.linalg.norm(t2) > 0.5:
                            rows[sign * (k - 1 + f)] = (q, n, t2)
                            landed = True
                    break
                if (cap_tree.query(q)[0] > FILL_CAP_REACH_M
                        or not np.linalg.norm(t2) > 0.5 or float(t2 @ t) < FILL_MAX_TURN_COS):
                    break
                rows[sign * k] = (q, n, t2)
                p, t = q, t2
        ks = sorted(rows)   # root (towards the crown, k < 0) first
        if len(ks) < 3:
            continue
        base = sum(len(v) for v in V)
        pts, nrm, uv = [], [], []
        centres = np.array([rows[k][0] for k in ks])
        run = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(centres, axis=0), axis=1))]
        vs = 1.0 - run / run[-1]
        over = centres[:, 1] - (floor(centres) + CAP_TUCK_M)          # height over the cap's edge per row
        if landed and over[0] > 0 and over[-1] < 0:
            i = int(np.flatnonzero(over <= 0)[0])                        # the first row at or below the cap's edge
            s_e = run[i - 1] + over[i - 1] / max(over[i - 1] - over[i], 1e-12) * (run[i] - run[i - 1])
            vs = np.where(run <= s_e, 1.0 - (1.0 - FILL_EDGE_V) * run / max(s_e, 1e-12),
                          FILL_EDGE_V * (run[-1] - run) / max(run[-1] - s_e, 1e-12))
        for k, v in zip(ks, vs):
            p, n, t = rows[k]
            b = _unit(np.cross(t, n)[None])[0] * (FILL_WIDTH_M / 2)   # left -> right; the faces look outward
            pts += [p - b, p + b]
            nrm += [n, n]
            uv += [(0.0, v), (1.0, v)]
        a = base + 2 * np.arange(len(ks) - 1)
        F.append(np.concatenate([np.stack([a, a + 1, a + 3], 1), np.stack([a, a + 3, a + 2], 1)]))
        V.append(np.asarray(pts))
        N.append(np.asarray(nrm))
        UV.append(np.asarray(uv))
        ids.append(np.full(len(pts), len(ids), np.int64))
    if not V:
        return (*empty, report)
    Vf = np.concatenate(V)
    report.update(cards=len(V), vertices=int(len(Vf)))
    return Vf, np.concatenate(F).astype(np.int64), np.concatenate(UV), np.concatenate(N), np.concatenate(ids), report


# --- the fit -------------------------------------------------------------------------------------------------------

def _clamp(P: np.ndarray, disp: np.ndarray, sdf, clear: float, iterations: int) -> np.ndarray:
    """``disp`` plus plain push-out steps along the SDF gradient until ``P + disp`` lies ``clear`` outside."""
    from app.core.garment_fit import _unit
    for _ in range(iterations):
        X = P + disp
        disp = disp + np.clip(clear - sdf.sample(X), 0, None)[:, None] * _unit(sdf.grad(X))
    return disp


def layer_push(P: np.ndarray, sdf, *, clear: float = CARD_CLEAR_M, band: float = LAYER_BAND_M) -> np.ndarray:
    """Layer-keeping displacement of ``P``: the signed distance ``d`` maps to ``clear + band * exp((d - T) / band)``
    below ``T = clear + band`` (continuous at T, increasing, never under ``clear``) and stays above it; moved along
    the SDF gradient, then clamped exactly (``LAYER_CLAMP_ITERATIONS``)."""
    from app.core.garment_fit import _unit
    P = np.asarray(P, np.float64)
    d0 = sdf.sample(P)
    top = clear + band
    target = np.where(d0 < top, clear + band * np.exp(np.minimum(d0 - top, 0.0) / band), d0)
    disp = (target - d0)[:, None] * _unit(sdf.grad(P))
    return _clamp(P, disp, sdf, clear, LAYER_CLAMP_ITERATIONS)


def _cards(Fw: np.ndarray, n: int) -> np.ndarray:
    """The card (connected component of the welded faces) of each of the ``n`` vertices."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    F = np.asarray(Fw, np.int64).reshape(-1, 3)
    A = coo_matrix((np.ones(F.size), (F.ravel(), np.roll(F, 1, 1).ravel())), shape=(n, n))
    return connected_components(A, directed=False)[1]


def drape_back(P: np.ndarray, Fw: np.ndarray, sdf, *, below_y: float, back_z: float,
               clear: float = CARD_CLEAR_M) -> Tuple[np.ndarray, Dict[str, Any]]:
    """``(displacement along -z, report)`` that hangs the back curtain behind the nape (``DRAPE_STEP_M``).

    A back card is one whose highest vertex lies behind ``back_z`` (the head's mid plane). Each of its vertices
    below ``below_y`` (the ear line) with ``sdf < clear`` needs the smallest backward step (multiples of
    ``DRAPE_STEP_M``, at most ``DRAPE_MAX_M``) that puts it ``clear`` outside; none found = 0 (the push decides).
    Along the card a vertex then takes ``max_u need(u) * ramp(y - y_u)`` — ramp 1 at or below u (carried down the
    strand), falling linearly to 0 at ``DRAPE_RAMP_M`` above u — so the strand bends behind the nape instead of
    each vertex jumping to its own nearest surface."""
    P = np.asarray(P, np.float64)
    n = len(P)
    shift = np.zeros(n)
    if not n or not len(Fw):
        return np.zeros_like(P), {"cards": 0, "vertices": 0, "max_m": 0.0}
    card = _cards(Fw, n)
    top = np.full(card.max() + 1, -np.inf)
    np.maximum.at(top, card, P[:, 1])
    order = np.lexsort((-P[:, 1], card))
    root = order[np.r_[0, np.flatnonzero(np.diff(card[order])) + 1]]
    root_z = np.empty(len(top))
    root_z[card[root]] = P[root, 2]
    cand = np.flatnonzero((root_z[card] < back_z) & (P[:, 1] < below_y))
    need = np.zeros(n)
    if len(cand):
        d = sdf.sample(P[cand])
        todo = cand[d < clear]
        steps = np.arange(1, int(round(DRAPE_MAX_M / DRAPE_STEP_M)) + 1) * DRAPE_STEP_M
        open_ = np.ones(len(todo), bool)
        for s in steps:
            if not open_.any():
                break
            idx = todo[open_]
            X = P[idx].copy()
            X[:, 2] -= s
            ok = sdf.sample(X) >= clear
            need[idx[ok]] = s
            open_[np.flatnonzero(open_)[ok]] = False
    for c in np.unique(card[need > 0]):
        members = np.flatnonzero(card == c)
        src = members[need[members] > 0]
        rise = P[members, 1][:, None] - P[src, 1][None, :]        # > 0: the member lies above the source
        ramp = np.clip(1.0 - rise / DRAPE_RAMP_M, 0.0, 1.0)
        shift[members] = (need[src][None, :] * ramp).max(1)
    disp = np.zeros_like(P)
    disp[:, 2] = -shift
    return disp, {"cards": int(len(np.unique(card[shift > 0]))), "vertices": int((need > 0).sum()),
                  "shifted": int((shift > MOVED_EPS_M).sum()), "max_m": round(float(shift.max()), 4)}


def drape_pins(Q: np.ndarray, card: np.ndarray, ear_y: float) -> np.ndarray:
    """The vertices the drape below the ear holds: ``Q[:, 1] >= ear_y``, plus each card's top ``CARD_PIN_TOP_M``
    (from its highest vertex down) when the card has no vertex at or above ``ear_y``."""
    Q = np.asarray(Q, np.float64)
    card = np.asarray(card, np.int64)
    pinned = Q[:, 1] >= ear_y
    if not len(Q):
        return pinned
    top = np.full(card.max() + 1, -np.inf)
    np.maximum.at(top, card, Q[:, 1])
    has_pin = np.zeros(card.max() + 1, bool)
    has_pin[np.unique(card[pinned])] = True
    return pinned | ((~has_pin[card]) & (Q[:, 1] >= top[card] - CARD_PIN_TOP_M))


def drape_below_ear(Pw: np.ndarray, Qf: np.ndarray, Fw: np.ndarray, body, *,
                    ear_y: float) -> Tuple[np.ndarray, Dict[str, Any]]:
    """The fitted hair ``Qf`` (welded, faces ``Fw``; ``Pw`` its placed positions) with everything below the ear
    line draped by XPBD (``HAIR_DRAPE``) -> ``(Q, report)``.

    Pins: ``drape_pins(Qf, cards, ear_y)``; their positions are ``Qf``'s, bit for bit. Start = the pins at ``Qf``,
    every other vertex at ``Pw`` — except the cards held only by their top ``CARD_PIN_TOP_M`` (no vertex at or above
    the ear line), which start whole at ``Qf`` (Ruling B11e); rest = ``Pw``; long-range attachments on; clearance
    ``DRAPE_CLEAR_M`` against
    ``body_sdf`` over the hair's bounds (start and ``Qf``) +- ``SDF_MARGIN_M``, reaching ``DRAPE_FIELD_DROP_M``
    further down. No free vertex: ``Qf`` unchanged, ``{"skipped": "no_free_vertex"}`` (Taichi is not touched)."""
    Pw = np.asarray(Pw, np.float64)
    Qf = np.asarray(Qf, np.float64)
    card = _cards(Fw, len(Qf))
    pinned = drape_pins(Qf, card, ear_y)
    if pinned.all():
        return Qf.copy(), {"skipped": "no_free_vertex"}
    # Ruling B11e: a card held only by its top cm (a lower piece of a split strand) started at its placed position
    # lies inside the shoulder; the growing body pushed it out on whichever side of the shoulder ridge was nearer and
    # it parted from its bundle (Kira 2026-11-13: card 31, 68 mm from any other card, lay alone on the left shoulder).
    # It starts where the fit put it — outside the body, beside its neighbours — and falls from there.
    held = np.zeros(card.max() + 1, bool)
    held[np.unique(card[Qf[:, 1] >= ear_y])] = True
    start_fitted = pinned | ~held[card]
    X0 = np.where(start_fitted[:, None], Qf, Pw)
    both = np.vstack([X0, Qf])
    lo, hi = both.min(0) - SDF_MARGIN_M, both.max(0) + SDF_MARGIN_M
    lo[1] -= DRAPE_FIELD_DROP_M
    field = body_sdf(body.positions, body.faces, vox=VOX_M, bounds=(lo, hi))
    res = drape.run(X0, Fw, Pw, pinned, field, HAIR_DRAPE, clear=DRAPE_CLEAR_M, lra=True)
    Q = res.X
    free = ~pinned
    torn = torn_cards(Q, Pw, Fw, card, free)
    tear: Dict[str, Any] = {"cards": int(torn.sum()), "redraped": 0, "kept_fit": 0}
    if torn.any():
        redo = free & torn[card]
        again = drape.run(np.where(redo[:, None], Qf, Q), Fw, Pw, ~redo, field, HAIR_DRAPE, clear=DRAPE_CLEAR_M,
                          lra=True)
        Q = np.where(redo[:, None], again.X, Q)
        still = torn_cards(Q, Pw, Fw, card, redo)
        back = redo & still[card]
        Q[back] = Qf[back]
        tear.update(redraped=int(torn.sum() - still.sum()), kept_fit=int(still.sum()),
                    substeps_run=again.report.get("substeps_run"))
    d = field.sample(Q[free])
    moved = np.linalg.norm(Q[free] - Qf[free], axis=1)
    info = dict(res.report, ear_y=round(float(ear_y), 5), free=int(free.sum()),
                cards=int(len(np.unique(card[free]))), inside_after=int((d < 0).sum()),
                min_clear_after_m=round(float(d.min()), 5), moved_max_m=round(float(moved.max()), 4),
                moved_p50_m=round(float(np.median(moved)), 4))
    info["pinned_input"] = int(pinned.sum())
    info["started_fitted"] = int((start_fitted & ~pinned).sum())
    info["torn"] = tear
    return Q, info


def torn_cards(Q: np.ndarray, rest: np.ndarray, Fw: np.ndarray, card: np.ndarray, free: np.ndarray) -> np.ndarray:
    """Per card (bool, indexed by ``card``'s ids) whether an edge of ``Fw`` with a ``free`` vertex is longer in ``Q``
    than ``DRAPE_TEAR_STRETCH`` x its length in ``rest``, floored at ``DRAPE_TEAR_FLOOR_M``."""
    card = np.asarray(card, np.int64)
    out = np.zeros(int(card.max()) + 1 if len(card) else 0, bool)
    F = np.asarray(Fw, np.int64).reshape(-1, 3)
    if not len(F):
        return out
    E = np.unique(np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), 1), axis=0)
    E = E[free[E[:, 0]] | free[E[:, 1]]]
    r0 = np.maximum(np.linalg.norm(rest[E[:, 0]] - rest[E[:, 1]], axis=1), DRAPE_TEAR_FLOOR_M)
    long = np.linalg.norm(Q[E[:, 0]] - Q[E[:, 1]], axis=1) > DRAPE_TEAR_STRETCH * r0
    out[np.unique(card[E[long, 0]])] = True
    return out


def _drape_frame(body) -> Optional[Tuple[float, float]]:
    """``(ear line y, head mid-plane z)`` of a skinned body for ``drape_back``; None without a skin (a bare
    test mesh: no drape)."""
    if not getattr(body, "joint_names", None):
        return None
    from app.core.garment_fit import ear_line_height
    head_v = dense_weights(body)[:, joint_index(body, "head")] > 0.5
    return ear_line_height(body), _head_box(body.positions, head_v)[1]


def _push(Q: np.ndarray, F: np.ndarray, U, body) -> Dict[str, Any]:
    """The push-out of the placed hair ``Q`` on the rigged body (welded cards, SDF over the hair's bounds): the back
    curtain first draped behind the nape (``drape_back``, below the ear line, behind the Head-weighted vertices'
    mid plane; only on a skinned body), then on the head (the top ``SPREAD_DEPTH_M``) layer-keeping
    (``layer_push``), below it the smoothed ``push_out`` without its crown spread (the spread's flood would enter
    the blend band as a ring, see ``LAYER_BLEND_M``), blended over ``LAYER_BLEND_M`` and clamped once more."""
    Pw, Fw, inv = weld(Q, F, U)
    frame = _drape_frame(body)
    lo = Pw.min(0) - SDF_MARGIN_M
    if frame is not None:
        lo[2] -= DRAPE_MAX_M  # the drape's backward steps stay inside the field
    sdf = body_sdf(body.positions, body.faces, vox=VOX_M, bounds=(lo, Pw.max(0) + SDF_MARGIN_M))
    d0 = sdf.sample(Pw)
    if frame is None:
        drape, drape_info = np.zeros_like(Pw), None
    else:
        drape, drape_info = drape_back(Pw, Fw, sdf, below_y=frame[0], back_z=frame[1])
    Pd = Pw + drape
    _q, smooth = push_out(Pd, Fw, sdf, clear=CARD_CLEAR_M)
    layered = layer_push(Pd, sdf)
    w = np.clip((Pd[:, 1] - (Pd[:, 1].max() - SPREAD_DEPTH_M)) / LAYER_BLEND_M, 0.0, 1.0)[:, None]
    push = _clamp(Pd, w * layered + (1.0 - w) * smooth, sdf, CARD_CLEAR_M, LAYER_CLAMP_ITERATIONS)
    disp = drape + push
    Qp = Pw + disp
    return {"Pw": Pw, "Fw": Fw, "inv": inv, "sdf": sdf, "d0": d0, "Qp": Qp, "disp": disp, "push": push,
            "drape": drape_info}


def _ring_max(values: np.ndarray, adjacency, falloff: float, rings: int) -> np.ndarray:
    """``values`` (>= 0) spread over the mesh: per ring a vertex takes ``falloff`` x its largest neighbour."""
    A = adjacency[0] if isinstance(adjacency, tuple) else adjacency
    A = A.tocsr().copy()
    A.data[:] = 1.0   # an edge shared by two faces is counted twice; the spread needs only "is a neighbour"
    v = np.asarray(values, np.float64).copy()
    for _ in range(rings):
        nb = A.multiply(v[None, :]).max(axis=1).toarray().ravel()
        v = np.maximum(v, falloff * nb)
    return v


def _clear_face(Fw: np.ndarray, Qp: np.ndarray, sdf, body, head_w: np.ndarray,
                landmarks: Optional[Dict[str, float]], chin: float,
                hairline_y: Optional[float], *, movable: Optional[np.ndarray] = None,
                clear: float = CARD_CLEAR_M) -> Tuple[np.ndarray, Dict[str, Any]]:
    """The pushed hair ``Qp`` (welded, faces ``Fw``) with the face kept clear (``FACE_CLEAR_SHARE``) ->
    ``(Q, report)``. A front hairline at or below the brows (``hairline_y``) is a fringe the image shows: kept.
    ``movable`` (bool per vertex, None = all): only these vertices count as in the box and move — the pass after the
    drape (Ruling B11a) moves the draped vertices only, so the hair the drape pinned stays bit for bit; ``clear``:
    the clearance the moved vertices are clamped to."""
    from app.core.garment_fit import _adjacency
    Q = np.asarray(Qp, np.float64).copy()
    P = body.positions
    head_v = head_w > 0.5
    if landmarks is None:
        return Q, {"skipped": "no_landmarks"}
    brow = float(landmarks["brow_y"])
    if hairline_y is not None and hairline_y <= brow:
        return Q, {"skipped": "fringe", "hairline_y": round(float(hairline_y), 5)}
    band = head_v & (P[:, 1] < brow) & (P[:, 1] > chin)
    if not band.any():
        return Q, {"skipped": "no_face_band"}
    cx = float(np.median(P[head_v, 0]))
    half = 0.5 * float(np.percentile(P[band, 0], 98) - np.percentile(P[band, 0], 2))
    mid_z = float(np.median(P[band, 2]))
    reach = FACE_CLEAR_SHARE * half
    off = Q[:, 0] - cx
    inside = (Q[:, 1] < brow) & (Q[:, 1] > chin) & (Q[:, 2] > mid_z) & (np.abs(off) < reach)
    if movable is not None:
        inside &= movable
    spread = FACE_CLEAR_SPREAD_M * ((_cards(Fw, len(Q)) * GOLDEN) % 1.0)
    need = np.where(inside, reach - np.abs(off) + spread, 0.0)
    adjacency = _adjacency(Fw, len(Q))
    dx = (_ring_max(np.where(off >= 0, need, 0.0), adjacency, FACE_FALLOFF, FACE_FALLOFF_RINGS)
          - _ring_max(np.where(off < 0, need, 0.0), adjacency, FACE_FALLOFF, FACE_FALLOFF_RINGS))
    if movable is not None:
        dx = np.where(movable, dx, 0.0)
    Q[:, 0] += dx
    if inside.any():
        # a strand moved aside may now cut the cheek: out to the clearance again
        if movable is None:
            Q = Q + _clamp(Q, np.zeros_like(Q), sdf, clear, LAYER_CLAMP_ITERATIONS)
        else:
            Q[movable] = Q[movable] + _clamp(Q[movable], np.zeros_like(Q[movable]), sdf, clear,
                                             LAYER_CLAMP_ITERATIONS)
    return Q, {"in_box": int(inside.sum()), "moved": int((np.abs(dx) > MOVED_EPS_M).sum()),
               "max_m": round(float(np.abs(dx).max()), 4) if len(dx) else 0.0,
               "half_width_m": round(half, 4), "mid_z": round(mid_z, 5),
               "in_box_after": int(((Q[:, 1] < brow) & (Q[:, 1] > chin) & (Q[:, 2] > mid_z)
                                    & (np.abs(Q[:, 0] - cx) < reach)).sum())}


def _place_and_push(Q0: np.ndarray, pivot: np.ndarray, F: np.ndarray, U, body, head_v: np.ndarray, chin: float,
                    top: float, forward_m: Optional[float], tilt_deg: Optional[float],
                    gates: Optional[Dict[str, Tuple[str, float, str]]] = None,
                    width_scale: Optional[float] = None,
                    chain_points: Optional[np.ndarray] = None,
                    up_m: Optional[float] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Apply the placement correction to the placed hair ``Q0`` and push it out: ``(push, placement report)``.

    ``forward_m`` None = ``DEFAULT_FORWARD_M``. ``tilt_deg`` None = auto: the hairline target comes from
    ``placement_landmarks`` (the profile's, or the head proportions when that reading is implausible; none = tilt
    0, report ``landmark_source``) and ``solve_tilt`` aims the PLACED hair at it. The push-out then lifts the
    front cards that sat inside the forehead (Kira: by 6-9 mm), so the pushed hairline — the one the scalp cap
    uses — is measured and the aim lowered by the miss, up to ``PLACEMENT_ROUNDS`` push-outs, until it lands
    within ``HAIRLINE_TOL_M`` of the target or the tilt is at a bound of its search range. The hairline only counts
    hair at or above the nasion (``front_hairline``'s floor) when the landmarks are found.

    The push gate comes first: when the automatic tilt leaves a push-out ``gates`` (default ``GATES``) refuse (``max_push_m`` /
    ``moved_share``), the other tilts of [0, AUTO_TILT_MAX_DEG] in ``GATE_TILT_STEP_DEG`` steps are tried, nearest
    first, and the first that passes is taken (``tilt_solve`` gets ``+push_gate``; report ``gate_search``). Kira's
    base ``base20d5701a`` (head ~5 cm further forward over the upper back, pitched back) puts the back curtain 8-9.5
    cm deep into the upper back at tilt 0 (push 0.12-0.15); a forward tilt swings that curtain back out of it.
    A manual tilt is never searched: it is fitted as set, and the gate decides.

    ``width_scale`` narrows or widens the placed hair's sides (``narrow_sides``) after the forward / tilt and before
    the push; the hairline the tilt aims with lies inside the head's width, so it is not moved. None = automatic
    (``auto_width_scale``, report ``width_auto``: 1 unless the hair stands more than ``SIDE_REACH_MAX_M`` off the
    head at the ears).

    ``up_m`` (Ruling A85, None = 0) moves the hair along +y with the forward shift (``adjust_placement``), before
    every hairline measure. The automatic tilt aims at the target moved by ``up_m`` too, so it neither undoes the
    shift nor changes its own correction for it; a manual tilt is fitted as set. The
    report carries ``hairline_image_y`` (a manual tilt other than 0, or up/down): the front hairline of the hair
    placed WITHOUT them (forward and width applied, not pushed) — ``fit_hairdeck``'s face clearing keeps a fringe
    only when that one is at or below the brow, so a front the manual values lower over the eyes is moved off them
    like any strand.

    ``chain_points`` (HairDeck's spring-chain joints, already mapped with the hair's ``s, t`` like ``Q0``) get the
    same correction with the FINAL forward / tilt / up / width (gate search included): returned as
    ``push["chain_points"]``. They take no part in the push or in any decision here."""
    gates = GATES if gates is None else gates
    box = _head_box(body.positions, head_v)
    forward = DEFAULT_FORWARD_M if forward_m is None else float(forward_m)
    up = 0.0 if up_m is None else float(up_m)
    side_v = head_v.copy()
    try:
        side_v |= dense_weights(body)[:, joint_index(body, "neck")] > 0.5
    except (KeyError, AttributeError):   # no Neck joint / a body without a skin (the Head vertices alone)
        pass
    side_profile = _side_profile(body.positions, side_v, box[0])
    width_auto = None
    if width_scale is None:
        from app.core.garment_fit import HAIR_EAR_LINE_FRACTION   # = garment_fit.ear_line_height
        width, width_auto = auto_width_scale(adjust_placement(Q0, pivot, forward, 0.0, up), side_profile,
                                             body.positions[side_v], box[0], box[1], box[3],
                                             chin + HAIR_EAR_LINE_FRACTION * (top - chin))
    else:
        width = float(width_scale)

    def placed_points(X: np.ndarray, tilt: float) -> np.ndarray:
        Q = adjust_placement(X, pivot, forward, tilt, up) if (forward or tilt or up) else X
        return narrow_sides(Q, side_profile, box[0], width) if width != 1.0 else Q

    def placed(tilt: float) -> np.ndarray:
        return placed_points(Q0, tilt)

    landmarks, landmark_source, rejected = placement_landmarks(body.positions, head_v, chin, top)
    target = hairline_target(landmarks["brow_y"], landmarks["crown_y"]) if landmarks else None
    floor = landmarks["nasion_y"] if landmarks else None
    auto = tilt_deg is None and target is not None
    # Ruling A85: with a manual up/down the auto tilt aims at the target moved by the same amount — it keeps its own
    # correction of the hair and never takes the shift back (aimed at the plain target, +2 cm on Lirien turned into
    # a 15 deg tilt and a hairline 0.2 mm higher; aimed here, 2.4 cm higher at her own 0 deg).
    goal = None if target is None else target + up
    aim, rounds = goal, 0
    while True:
        rounds += 1
        if tilt_deg is not None:
            tilt, how = float(tilt_deg), "manual"
        elif target is None:
            tilt, how = 0.0, "no_landmarks"
        else:
            tilt, how = solve_tilt(Q0, pivot, forward, box, aim, floor, up)
        Q = placed(tilt)
        pushed = _push(Q, F, U, body)
        pushed_hl = front_hairline(pushed["Qp"], box, floor)
        if not auto or pushed_hl is None or how == "no_hairline" or rounds >= PLACEMENT_ROUNDS:
            break
        miss = pushed_hl - goal
        if abs(miss) <= HAIRLINE_TOL_M or (miss > 0 and tilt >= AUTO_TILT_MAX_DEG) or (miss < 0 and tilt <= 0):
            break
        aim -= miss

    gate_search = None
    if tilt_deg is None and not _push_passes(pushed, gates):
        tried = [[round(tilt, 3), _push_max(pushed)]]
        grid = np.round(np.arange(0.0, AUTO_TILT_MAX_DEG + 1e-9, GATE_TILT_STEP_DEG), 3)
        picked = None
        for cand in sorted((float(c) for c in grid if abs(c - tilt) > 1e-6), key=lambda c: (abs(c - tilt), c)):
            Qc = placed(cand)
            pc = _push(Qc, F, U, body)
            tried.append([cand, _push_max(pc)])
            if _push_passes(pc, gates):
                picked, tilt, Q, pushed, how = cand, cand, Qc, pc, how + "+push_gate"
                pushed_hl = front_hairline(pushed["Qp"], box, floor)
                break
        gate_search = {"tried": tried, "picked": picked}

    if chain_points is not None:
        cp = np.asarray(chain_points, np.float64).reshape(-1, 3)
        pushed = dict(pushed, chain_points=np.array(placed_points(cp, tilt) if len(cp) else cp, np.float64))

    def r5(v: Optional[float]) -> Optional[float]:
        return None if v is None else round(float(v), 5)

    extra: Dict[str, Any] = {}
    if tilt_deg or up:
        # Ruling A85: what the image put there — the front hairline of the hair placed WITHOUT the manual tilt and
        # up/down (forward and width applied, not pushed) — decides whether the front is a fringe the face clearing
        # keeps (``fit_hairdeck``); a fringe the manual values make is moved off the eyes like any other strand.
        # Not pushed: the pushed hairline exists only for the values fitted (Vallerie: 1.57997 placed at 0 deg,
        # 1.58747 pushed, brow 1.57863). A manual tilt of 0 without up/down has none: the pushed hairline decides,
        # as before, bit for bit.
        image = (narrow_sides(adjust_placement(Q0, pivot, forward, 0.0), side_profile, box[0], width)
                 if width != 1.0 else adjust_placement(Q0, pivot, forward, 0.0))
        extra["hairline_image_y"] = r5(front_hairline(image, box, floor))

    return pushed, {**extra,
        "forward_m": round(forward, 5), "forward_source": "default" if forward_m is None else "manual",
        "up_m": round(up, 5), "up_source": "manual" if up_m is not None else "none",
        "tilt_deg": round(tilt, 3), "tilt_source": "manual" if tilt_deg is not None else "auto",
        "width_scale": round(width, 3), "width_source": "manual" if width_scale is not None else "auto",
        "width_auto": width_auto,
        "tilt_solve": how, "rounds": rounds, "pivot": [round(float(v), 5) for v in pivot], "landmarks": landmarks,
        "landmark_source": landmark_source, "landmarks_rejected": rejected,
        "hairline_ratio": HAIRLINE_BROW_RATIO, "hairline_target_y": r5(target),
        "hairline_aim_y": r5(aim) if auto else None,
        "hairline_floor_y": floor, "hairline_unadjusted_y": r5(front_hairline(Q0, box, floor)),
        "hairline_placed_y": r5(front_hairline(Q, box, floor)), "hairline_pushed_y": r5(pushed_hl),
        "gate_search": gate_search}


def _push_max(pushed: Dict[str, Any]) -> float:
    """The largest push-out after the drape (``drape_back`` is a deliberate move, bounded by ``DRAPE_MAX_M``)."""
    disp = pushed.get("push", pushed["disp"])
    return round(float(np.linalg.norm(disp, axis=1).max()), 4) if len(disp) else 0.0


def _push_passes(pushed: Dict[str, Any], gates: Optional[Dict[str, Tuple[str, float, str]]] = None) -> bool:
    """Whether a push-out passes the push gates (``max_push_m``, ``moved_share`` of ``gates``, default ``GATES``)
    as ``fit_hairdeck`` reports them."""
    gates = GATES if gates is None else gates
    mag = np.linalg.norm(pushed["disp"], axis=1)
    if not len(mag):
        return True
    return (_push_max(pushed) <= gates["max_push_m"][1]
            and round(float((mag > MOVED_EPS_M).mean()), 4) <= gates["moved_share"][1])


def _bind_chains(P: np.ndarray, F: np.ndarray, chains_json: Optional[bytes], cards_json: Optional[bytes]
                 ) -> Tuple[Any, List[Any], Dict[str, Any]]:
    """``(binding, chains, report.chains)`` of the hair ``P`` / ``F`` (HairDeck's space) on the seed's spring
    chains (``hair_chains``): ``(None, [], …)`` — today's fit — without both files, for a card file that does not
    match the mesh (``match`` ``"count"`` / ``"offset"`` / ``"invalid"``), a malformed chains file or no chain that
    binds a card. ``chains``: the loaded chains (``hair_chains.load_chains``), which ``binding.chain`` and
    ``binding.kept`` index."""
    from app.core.hair_chains import SETTLE_TOL_M
    info: Dict[str, Any] = {"count": 0, "dropped": 0, "cards_bound": 0, "cards_rigid": 0, "match": None,
                            "chains": [], "joint_depth_max_m": 0.0, "joint_depth_before_max_m": 0.0,
                            "repair": {"tol_m": SETTLE_TOL_M, "moved_joints": 0, "unbound_chains": [],
                                       "truncated_chains": []}}
    if chains_json is None or cards_json is None:
        return None, [], info
    from app.core import hair_chains
    try:
        loaded = hair_chains.load_chains(chains_json)
        given = hair_chains.chain_count(chains_json)
    except ValueError as e:
        info.update(match="invalid", error=str(e)[:200])
        return None, [], info
    centrelines, match = hair_chains.card_centrelines(cards_json, P, F)
    info["match"] = match["match"]
    if match.get("centroid_max") is not None:
        info["centroid_max"] = match["centroid_max"]
    info["dropped"] = given
    if centrelines is None:
        return None, [], info
    binding = hair_chains.bind(P, F, centrelines, loaded)
    bound, rigid = hair_chains.card_counts(binding)
    info.update(count=len(binding.kept), dropped=given - len(binding.kept), cards_bound=bound, cards_rigid=rigid,
                cards_mismatch=binding.mismatch)
    if not binding.kept:
        return None, [], info
    return binding, loaded, info


def _repair_report(kept: List[Any], unbound: List[int], depth: Dict[str, Any]) -> Dict[str, Any]:
    """``report.chains.repair`` of ``hair_chains.repair_depth`` over the ``kept`` chains: the tolerance, the joints
    moved onto their card-centroid line, the chains unbound (HairDeck index, reason, depth before) and the chains
    truncated (Ruling H9: HairDeck index, the first dropped joint, the joints kept — 0 or 1 for a chain that was
    unbound for it — why, its depth and how far its repair would have moved it)."""
    from app.core.hair_chains import SETTLE_TOL_M
    chains = depth["chains"]
    truncated = []
    for i, d in enumerate(chains):
        at = d.get("truncated_at")
        if at is None:
            continue
        truncated.append({"index": int(kept[i].index), "at": int(at), "kept_joints": int(at),
                          "dropped_joints": int(len(d["depth_before"]) - at), "why": d.get("truncate"),
                          "depth_m": round(float(d["depth_before"][at]), 5),
                          "move_m": round(float(d["move_m"][at]), 5)})
    return {"tol_m": SETTLE_TOL_M, "moved_joints": int(depth["moved_joints"]),
            "unbound_chains": [{"index": int(kept[i].index), "reason": chains[i]["reason"],
                                "depth_before_max_m": round(float(chains[i]["depth_before"].max()), 5)}
                               for i in unbound],
            "truncated_chains": truncated}


def _anchor_blend(chain: Any, body: Any, today: Tuple[List[str], np.ndarray, np.ndarray], binding: Any,
                  position: int) -> Dict[str, Dict[str, float]]:
    """Today's skin at one chain's bones (Ruling H11): per bone (``{bone: {body joint: share}}``, joint names as in
    the body, shares > 0 rounded to 3 decimals) the row R_j that makes the chain skin reproduce ``today`` (=
    ``hair_weights``' ``names, J, W``) when every bone rides its row: a bound vertex is skinned ``(1 - w)`` Head +
    ``w * alpha`` seg + ``w * (1 - alpha)`` seg2 (``hair_chains.chain_weights``), so its rows must satisfy
    ``w * (alpha R_seg + (1 - alpha) R_seg2) = today_v - (1 - w) Head``. Least squares over the chain's bound
    vertices (``position`` = its index in ``binding``) with every share in [0, 1] and each row summing to 1
    (``ANCHOR_BLEND_SUM_WEIGHT``), pulled with ``ANCHOR_BLEND_RIDGE`` towards the row at the bone's segment middle
    (also the row of a bone without vertices), then normalised."""
    from app.core import hair_chains
    from app.core.rig_contract import norm_bone_name
    J = np.asarray(chain.joints, np.float64)
    bones = hair_chains.joint_names(chain)
    if len(J) < 2:
        return {}
    names, tJ, tW = today
    k = len(names)
    head = [i for i, nm in enumerate(names) if norm_bone_name(str(nm)) == "head"]
    mnames, mJ, mW = hair_weights((J[:-1] + J[1:]) / 2, body)
    R0 = np.zeros((len(bones), k))
    for b in range(len(J) - 1):
        for jj, ww in zip(mJ[b], mW[b]):
            R0[b, names.index(mnames[int(jj)])] += ww
    R0[-1] = R0[-2]
    on = np.flatnonzero(np.asarray(binding.chain) == position)
    R = R0
    if len(on) and head:
        T = np.zeros((len(on), k))
        np.add.at(T, (np.repeat(np.arange(len(on)), tJ.shape[1]), np.asarray(tJ)[on].ravel()), np.asarray(tW)[on].ravel())
        w, al = np.asarray(binding.w)[on], np.asarray(binding.alpha)[on]
        T[:, head[0]] -= 1.0 - w
        A = np.zeros((len(on), len(bones)))
        np.add.at(A, (np.arange(len(on)), np.asarray(binding.seg)[on]), w * al)
        np.add.at(A, (np.arange(len(on)), np.asarray(binding.seg2)[on]), w * (1.0 - al))
        from scipy.optimize import lsq_linear
        nb = len(bones)
        lam = ANCHOR_BLEND_RIDGE * max(1.0, float(np.trace(A.T @ A)) / nb)
        # x = vec(R) (row-major); rows: the vertices per joint column, the ridge, each row's sum (weighted hard)
        M = np.vstack([np.kron(A, np.eye(k)), np.sqrt(lam) * np.eye(nb * k),
                       ANCHOR_BLEND_SUM_WEIGHT * np.kron(np.eye(nb), np.ones((1, k)))])
        y = np.concatenate([T.ravel(), np.sqrt(lam) * R0.ravel(), ANCHOR_BLEND_SUM_WEIGHT * np.ones(nb)])
        R = lsq_linear(M, y, bounds=(0.0, 1.0)).x.reshape(nb, k)
        sums = R.sum(axis=1, keepdims=True)
        R = np.where(sums > 1e-9, R / np.where(sums > 1e-9, sums, 1.0), R0)
    out: Dict[str, Dict[str, float]] = {}
    for bone, row in zip(bones[:-1], R[:-1]):
        shares = {str(n): round(float(v), 3) for n, v in zip(names, row) if round(float(v), 3) > 0}
        if shares:
            out[bone] = shares
    return out


def _face_roots(U: np.ndarray, X: np.ndarray, card: np.ndarray, floor, centre_xz: Tuple[float, float],
                chin: float) -> Tuple[np.ndarray, Dict[str, Any]]:
    """``(U, report)``: the hair UVs with the strip turned round on every card rooted on the bare face (Ruling A89).

    HairDeck grows its cards from its proxy sphere, whose scalp reaches over the cheeks of a real face: Vallerie seed
    42 had 23 cards rooted beside her eye (azimuth 43-60 deg, at eye height, 2-7 cm under the cap's floor) running
    back to tips behind her ear (azimuth 123-141 deg, over the cap). The strip's root end is its hard, dense end
    (every strand line starts there), so their roots made a straight line on the skin — hair grown out of the cheek
    (user 2026-11-15). Such a card — root row (``v`` = its largest) within ``FACE_SECTOR_DEG + FACE_SECTOR_FADE_DEG``
    of the front, above ``chin`` and more than ``CAP_TUCK_M`` under ``floor``; tip row (``v`` = its smallest) at or
    over ``floor`` or at least ``FACE_ROOT_BACK_DEG`` of azimuth farther back (swept back past the ear at eye height:
    seed 42 had 35 more of them, tips 1-2 cm under the floor behind the ear) — gets ``v -> 1 - v``: its tapered tips
    lie on the cheek, its root end over the scalp or in the hair behind the ear. A card hanging down the cheek (tip
    under the floor and not farther back) keeps its tips at the bottom. Without a floor nothing changes."""
    report: Dict[str, Any] = {"face_rooted": 0, "flipped": 0}
    if floor is None or not len(X):
        return U, report
    hair = card >= 0
    ids = card[hair]
    n = int(ids.max()) + 1 if len(ids) else 0
    v = U[hair, 1]
    vmax = np.full(n, -np.inf)
    vmin = np.full(n, np.inf)
    np.maximum.at(vmax, ids, v)
    np.minimum.at(vmin, ids, v)
    Xh = np.asarray(X, np.float64)[hair]

    def ends(at: np.ndarray) -> np.ndarray:
        sel = np.abs(v - at[ids]) < 1e-6
        cnt = np.bincount(ids[sel], minlength=n).astype(np.float64)
        pos = np.stack([np.bincount(ids[sel], Xh[sel, k], n) for k in range(3)], 1)
        return pos / np.maximum(cnt, 1.0)[:, None]
    has = vmax - vmin > 1e-6
    root, tip = ends(vmax), ends(vmin)
    azimuth = np.degrees(np.abs(np.arctan2(root[:, 0] - centre_xz[0], root[:, 2] - centre_xz[1])))
    tip_az = np.degrees(np.abs(np.arctan2(tip[:, 0] - centre_xz[0], tip[:, 2] - centre_xz[1])))
    face = (has & (azimuth < FACE_SECTOR_DEG + FACE_SECTOR_FADE_DEG) & (root[:, 1] > chin)
            & (root[:, 1] < floor(root) - CAP_TUCK_M))
    flip = face & ((tip[:, 1] >= floor(tip)) | (tip_az >= azimuth + FACE_ROOT_BACK_DEG))
    report.update(face_rooted=int(face.sum()), flipped=int(flip.sum()))
    if flip.any():
        U = U.copy()
        rows = np.flatnonzero(hair)[flip[ids]]
        U[rows, 1] = 1.0 - U[rows, 1]
    return U, report


def _head_joint(body, rigged_base_glb: Optional[bytes] = None) -> np.ndarray:
    """Bind-space position of the Head joint (``body.joint_positions['head']``, or the joint node's world translation
    when the skin has no inverseBindMatrices)."""
    pos = (getattr(body, "joint_positions", None) or {}).get("head")
    if pos is not None:
        return np.asarray(pos, np.float64).reshape(3)
    if rigged_base_glb is not None:
        from app.core.glb_mesh import _parse, _world_matrix
        gltf = _parse(rigged_base_glb, "Body")["gltf"]
        joints = ((gltf.get("skins") or [{}])[0]).get("joints") or []
        idx = joint_index(body, "head")
        if 0 <= idx < len(joints):
            return _world_matrix(gltf.get("nodes") or [], int(joints[idx]))[:3, 3].copy()
    head_v = dense_weights(body)[:, joint_index(body, "head")] > 0.5
    box = _head_box(body.positions, head_v)
    return np.array([box[0], chin_height(body), box[1]], np.float64)


def neck_cards(X: np.ndarray, F: np.ndarray, body, *, head_joint: Optional[np.ndarray] = None,
               chin: Optional[float] = None, sdf=None) -> Tuple[List[int], int]:
    """Cards of ``(X, F)`` whose Head-carried points enter the body below the chin line (neck and torso, without the
    head) deeper than ``NECK_INSIDE_MM`` under ``NECK_POSES`` about the Head joint -> ``(bad_card_indices, card_count)``.

    The points tested are the ones the Head bone carries: vertices at or above the ear line and those within
    ``PIN_BODY_ARC_M`` of the card's root (raw vertex 0 of the card — ``hair_strands._follow`` skins only the pinned
    rows ``{Head: 1}``); the rest of a card follows Neck / Spine2 (or collides with the strand sim's neck capsule).
    Owner 2026-12-12: only a card rooted at or above the ear line has Head-carried pins; a card rooted below it is not
    rooted on the scalp and follows the neck (``hair_strands._follow``), so none of its points are tested (Kira's
    medium hair, seed 45: 73 of 428 cards refused, every one rooted at chin height beside the neck).
    """
    from app.core.garment_fit import ear_line_height
    from app.core.hair_strands import PIN_BODY_ARC_M
    X = np.asarray(X, np.float64).reshape(-1, 3)
    F = np.asarray(F, np.int64).reshape(-1, 3)
    if not len(X) or not len(F):
        return [], 0
    card = hair_cards.hairdeck_cards(F, len(X), len(X))
    valid = card >= 0
    if not valid.any():
        return [], 0
    n_cards = int(card.max()) + 1
    chin_y = float(chin_height(body) if chin is None else chin)
    ear_y = float(ear_line_height(body))
    pivot = np.asarray(_head_joint(body) if head_joint is None else head_joint, np.float64).reshape(3)

    first = np.full(n_cards, len(X), np.int64)
    np.minimum.at(first, card[valid], np.flatnonzero(valid))
    on_ear = valid & (X[:, 1] >= ear_y)
    near_root = np.zeros(len(X), bool)
    near_root[valid] = np.linalg.norm(X[valid] - X[first[card[valid]]], axis=1) <= PIN_BODY_ARC_M
    near_root[valid] &= X[first[card[valid]], 1] >= ear_y      # only a scalp root rides the Head bone
    test = np.flatnonzero(on_ear | near_root)
    if not len(test):
        return [], n_cards

    D = X[test] - pivot
    test_cards = card[test]
    rotated: List[Tuple[np.ndarray, np.ndarray]] = []
    for pitch_deg, yaw_deg in NECK_POSES:
        ap, ay = math.radians(pitch_deg), math.radians(yaw_deg)
        cp, sp = math.cos(ap), math.sin(ap)
        cy, sy = math.cos(ay), math.sin(ay)
        y1 = cp * D[:, 1] - sp * D[:, 2]
        z1 = sp * D[:, 1] + cp * D[:, 2]
        rot_y = pivot[1] + y1
        below = np.flatnonzero(rot_y < chin_y)
        if not len(below):
            continue
        pts = np.stack([pivot[0] + cy * D[below, 0] + sy * z1[below],
                        rot_y[below],
                        pivot[2] - sy * D[below, 0] + cy * z1[below]], 1)
        rotated.append((pts, test_cards[below]))
    if not rotated:
        return [], n_cards

    all_pts = np.vstack([pts for pts, _ in rotated])
    lo, hi = all_pts.min(0) - SDF_MARGIN_M, all_pts.max(0) + SDF_MARGIN_M
    field = sdf
    if field is not None:
        sdf_lo = np.asarray(field.lo, np.float64)
        sdf_hi = sdf_lo + (np.asarray(field.field.shape, np.float64) - 1.0) * float(field.vox)
        if (all_pts.min(0) < sdf_lo + float(field.vox)).any() or (all_pts.max(0) > sdf_hi - float(field.vox)).any():
            field = None
    if field is None:
        field = body_sdf(body.positions, body.faces, vox=VOX_M, bounds=(lo, hi))
    inside = field.sample(all_pts) < -(NECK_INSIDE_MM / 1000.0)
    if not inside.any():
        return [], n_cards
    all_cards = np.concatenate([c for _, c in rotated])
    return sorted(int(c) for c in np.unique(all_cards[inside])), n_cards


def fit_hairdeck(nohead_glb: bytes, proxy_glb: bytes, rigged_base_glb: bytes, *,
                 colour_target: Optional[Tuple[float, float, float]],
                 forward_m: Optional[float] = None, tilt_deg: Optional[float] = None,
                 colour_profile: Optional[Tuple[float, float, float]] = None,
                 length_class: Optional[str] = None, width_scale: Optional[float] = None,
                 chains_json: Optional[bytes] = None, cards_json: Optional[bytes] = None,
                 swing: bool = False, drape: Optional[bool] = None, up_m: Optional[float] = None) -> FitResult:
    """Fit HairDeck hair onto the rigged base body.

    ``nohead_glb``: the hair (node ``hair_cards``, ``COLOR_0``); ``proxy_glb``: the result file with the
    ``head_proxy`` node (same space); ``colour_target``: sRGB 0..1 the hair's median colour is mapped to, None =
    keep HairDeck's colours — or, with ``colour_profile`` (sRGB 0..1 of the profile's named hair colour), the
    CIELAB transfer onto it (``_transfer_colours``; ``colour_target`` wins). ``length_class`` (the profile's hair
    length class, e.g. ``"short"``) picks the gates (``gates_for``). ``forward_m`` / ``tilt_deg``: the placement correction after ``place_proxy`` (move
    along +z; forward pitch about x through the placed proxy centre), None = automatic (``DEFAULT_FORWARD_M``; the
    tilt that brings the front hairline to the brow line, ``_placement``). ``width_scale``: the sides' reach beyond
    the head scaled (``narrow_sides``), None = automatic (``auto_width_scale``). ``up_m``: the manual up/down shift
    (metres along +y, None = 0; Ruling A85, ``_place_and_push``). ValueError for a manual value beyond
    ``FORWARD_LIMIT_M`` / ``-TILT_BACK_LIMIT_DEG..TILT_FORWARD_LIMIT_DEG`` / ``UP_LIMIT_M`` / ``WIDTH_SCALE_LIMITS``. Returns the hair plus scalp cap as ONE garment (rigged bind space,
    Head -> Spine2 weights, cap all Head, ``COLOR_0``, double-sided, the strip atlas of ``hair_cards`` as base
    colour with each card's UVs in its variant's column and the cap on the opaque patch), the metrics and the gates'
    verdict.

    ``chains_json`` / ``cards_json``: the seed's ``chains_seed<s>.json`` / ``cards_seed<s>.json`` (both or none).
    With both, the cards are bound to HairDeck's spring chains (``hair_chains.bind``, in HairDeck's space before the
    placement), the joints get the hair's placement (``_place_and_push(chain_points=…)``) and follow their cards
    through the push and the face clearing (``hair_chains.follow``); the chain-bound vertices are skinned to Head
    and their chain bones (``hair_chains.chain_weights``), ``garment.joint_parents`` names the chain joints and
    ``report.chains`` summarises them. The positions are those of the fit without chains (Ruling H8: no settle).
    The followed joints get a rest depth check against the body SDF (``hair_chains.repair_depth``): a joint more
    than ``SETTLE_TOL_M`` inside moves onto its card-centroid line at the nearest point outside the body, a chain
    without one is unbound and its cards keep today's rigid weights; a repair that would move a joint too far or
    shrink a segment at it too much truncates the chain there instead (Ruling H9, ``hair_chains.truncate``; fewer
    than two joints left = unbound) — reported in ``report.chains`` (``joint_depth_before_max_m`` /
    ``joint_depth_max_m`` over the chains in the figure, ``repair``, per chain ``depth_before_max_m`` /
    ``depth_max_m`` / ``moved`` / ``truncated_at``), never gated. ``garment.joint_binds`` carries the bind frame of
    every chain joint (``hair_chains.joint_frames`` of the repaired chains), so ``glb_mesh.graft`` appends them as
    real joints. Without the files, a card file that does not match the mesh, no chain that binds a card or every
    chain unbound: today's fit, ``report.chains.count`` 0, no joint binds.

    ``swing`` (Ruling H11, the profile's ``hair_motion.swing_on``): only with Swing on are the chain-bound vertices
    skinned to their chains and the joints written (``joint_parents`` / ``joint_binds``). With Swing off the
    binding is still computed and reported (``report.chains``, ``swing`` False, every chain's ``weighted`` empty —
    no motion group), but the garment is today's: ``hair_weights``' rows byte for byte, no chain joint. With Swing
    on each chain records ``anchor_blend`` = per bone the Head / Neck / Spine2 row that reproduces today's skin
    (``_anchor_blend``): the client puts each bone's swing on top of that blend (secondaryMotion.ts, HAIR CHAINS),
    so the hair at rest is where today's skin puts it and only the swing is added.

    ``drape`` (None = ``HAIR_DRAPE_ON``): after the push and the face clearing, the hair below the ear line is draped
    by XPBD (``drape_below_ear``); the placement, the push and its gates are decided before it, unchanged, and the
    hair at or above the ear line stays today's bit for bit. The chains follow their cards to the draped hair and
    the weights are taken there. ``report.push.drape_xpbd`` records the drape (present only when it was asked for).
    """
    from scipy.spatial import cKDTree
    _check_manual(forward_m, tilt_deg, width_scale, up_m)
    gates = gates_for(length_class)
    P, F, U, C, material = card_arrays(nohead_glb, node="hair_cards")
    if C is None:
        raise ValueError("The HairDeck hair has no vertex colours (COLOR_0)")
    proxy, _, _, _, _ = card_arrays(proxy_glb, node="head_proxy")
    body = body_arrays(rigged_base_glb)
    if not body.joint_names:
        raise ValueError("The rigged base has no skin")
    F = np.asarray(F, np.int64).reshape(-1, 3)

    # cranium
    head_w = dense_weights(body)[:, joint_index(body, "head")]
    head_v = head_w > 0.5
    chin = chin_height(body)
    top = float(body.positions[head_v, 1].max())
    threshold = chin + CRANIUM_FROM * (top - chin)
    cranium = body.positions[head_v & (body.positions[:, 1] > threshold)]

    s, t, icp = place_proxy(proxy, cranium)
    resid = icp.pop("resid")
    pivot = s * (proxy.min(0) + proxy.max(0)) / 2 + t
    # spring chains (HairDeck's space, before the placement)
    binding, chains, chain_info = _bind_chains(P, F, chains_json, cards_json)
    kept = [chains[i] for i in binding.kept] if binding is not None else []
    chain_points = None
    if kept:
        chain_points = s * np.concatenate([c.joints for c in kept]) + t
    # placement correction + push-out on the rigged body
    pushed, placement = _place_and_push(s * np.asarray(P, np.float64) + t, pivot, F, U, body, head_v, chin, top,
                                        forward_m, tilt_deg, gates, width_scale, chain_points=chain_points,
                                        up_m=up_m)
    Pw, inv, sdf, d0, Qp, disp = (pushed[k] for k in ("Pw", "inv", "sdf", "d0", "Qp", "disp"))
    push_mag = np.linalg.norm(pushed["push"], axis=1)
    # the face clearing keeps a fringe the IMAGE has (Ruling A85: not one a manual tilt / up-down makes)
    fringe_y = placement.get("hairline_image_y")
    fringe_y = placement["hairline_pushed_y"] if fringe_y is None else fringe_y
    Qp, face = _clear_face(pushed["Fw"], Qp, sdf, body, head_w, placement["landmarks"], chin, fringe_y)
    drape_xpbd = None
    if HAIR_DRAPE_ON if drape is None else drape:
        from app.core.garment_fit import ear_line_height
        ear_y = ear_line_height(body)
        free = ~drape_pins(Qp, _cards(pushed["Fw"], len(Qp)), ear_y)
        Qp, drape_xpbd = drape_below_ear(Pw, Qp, pushed["Fw"], body, ear_y=ear_y)
        if "skipped" not in drape_xpbd:
            # Ruling B11a: the face once more, on the draped vertices only (the pinned hair stays bit for bit)
            Qp, drape_xpbd["face"] = _clear_face(pushed["Fw"], Qp, sdf, body, head_w, placement["landmarks"], chin,
                                                 fringe_y, movable=free, clear=DRAPE_CLEAR_M)
    d1 = sdf.sample(Qp)
    mag = np.linalg.norm(disp, axis=1)
    X = Qp[inv]
    bad_neck, n_cards = neck_cards(X, F, body, head_joint=_head_joint(body, rigged_base_glb), chin=chin, sdf=sdf)
    neck_share_raw = (len(bad_neck) / n_cards) if n_cards else 0.0
    neck_limit = gates["neck_cards_share"][1]
    neck_cards_removed = 0
    if bad_neck and neck_share_raw <= neck_limit:
        raw_card = hair_cards.hairdeck_cards(F, len(X), len(X))
        drop_set = set(bad_neck)
        keep_raw = np.flatnonzero(np.array([int(c) not in drop_set for c in raw_card], bool))
        remap = np.full(len(X), -1, np.int64)
        remap[keep_raw] = np.arange(len(keep_raw), dtype=np.int64)
        F = remap[F]
        F = F[(F >= 0).all(1)]
        X = X[keep_raw]
        U = np.asarray(U)[keep_raw]
        C = np.asarray(C)[keep_raw]
        used_w, inv = np.unique(inv[keep_raw], return_inverse=True)
        inv = inv.ravel()
        Pw, Qp, d1 = Pw[used_w], Qp[used_w], d1[used_w]
        neck_cards_removed = len(bad_neck)
        if binding is not None:
            from app.core import hair_chains
            ch = binding.chain[keep_raw]
            new_kept = sorted(set(ch[ch >= 0].tolist()))
            if kept and pushed.get("chain_points") is not None:
                sizes = np.cumsum([len(c.joints) for c in kept])[:-1]
                split_pts = dict(zip(binding.kept, np.split(pushed["chain_points"], sizes)))
                pushed = dict(pushed, chain_points=(np.concatenate([split_pts[i] for i in new_kept])
                                                    if new_kept else np.zeros((0, 3))))
            kept = [chains[i] for i in new_kept]
            new_card = hair_cards.hairdeck_cards(F, len(X), len(X))
            binding = hair_chains.Binding(card=new_card, chain=ch, seg=binding.seg[keep_raw], w=binding.w[keep_raw],
                                          seg2=binding.seg2[keep_raw], alpha=binding.alpha[keep_raw], kept=new_kept,
                                          mismatch=binding.mismatch,
                                          cards=int(new_card.max()) + 1 if len(new_card) else 0)
            bound_n, rigid_n = hair_chains.card_counts(binding)
            chain_info.update(count=len(new_kept), cards_bound=bound_n, cards_rigid=rigid_n)
    names, J, W = hair_weights(X, body)
    joint_parents: Dict[str, str] = {}
    joint_binds: Dict[str, np.ndarray] = {}
    if kept:
        # the joints follow their own cards from the placed (welded ``Pw``) to the fitted hair (``Qp``)
        from app.core import hair_chains
        sizes = np.cumsum([len(c.joints) for c in kept])[:-1]
        placed_joints = np.split(pushed["chain_points"], sizes)
        bound = hair_chains.bound_vertices(binding, inv)
        fitted = hair_chains.follow(placed_joints, Pw, Qp, bound)
        # rest depth check against the body surface: a deep joint moves onto its card-centroid line, a chain
        # without an outside point there is unbound (Ruling H8 — a repair, never a refusal; the cards stay)
        fitted, unbound, depth = hair_chains.repair_depth(fitted, Qp, bound, sdf)
        chain_info["repair"] = _repair_report(kept, unbound, depth)
        kept_pos = list(binding.kept)
        chain_info["joint_depth_before_max_m"] = round(float(max(d["depth_before"].max() for d in depth["chains"])),
                                                       5)
        if unbound:
            binding = hair_chains.unbind(binding, [binding.kept[i] for i in unbound])
            bound_n, rigid_n = hair_chains.card_counts(binding)
            chain_info.update(count=len(binding.kept), cards_bound=bound_n, cards_rigid=rigid_n)
        gone = set(unbound)
        keep = [i for i in range(len(kept)) if i not in gone]
        # Ruling H9: a chain truncated by its repair keeps its upper joints; its dropped part's vertices ride the
        # last kept segment bone
        cut = {kept_pos[i]: len(fitted[i]) for i in keep if depth["chains"][i].get("truncated_at") is not None}
        if cut:
            binding = hair_chains.truncate(binding, cut)
        kept = [kept[i] for i in keep]
        placed_chains = [hair_chains.Chain(index=c.index, joints=fitted[i], stiffness=c.stiffness)
                         for c, i in zip(kept, keep)]
        after = [depth["chains"][i] for i in keep]
        chain_info["joint_depth_max_m"] = round(float(max((d["depth_after"].max() for d in after), default=0.0)), 5)
        if kept:
            # the binding's chain positions index ``chains``: the repaired (and truncated) joints replace them
            placed = list(chains)
            for i, c in zip(keep, placed_chains):
                placed[kept_pos[i]] = c
            today = (list(names), np.asarray(J), np.asarray(W))
            if swing:
                names, J, W = hair_chains.chain_weights(names, J, W, binding, placed)
                joint_parents = hair_chains.joint_parents(placed_chains)
                joint_binds = hair_chains.joint_frames(placed_chains)
        chain_info["swing"] = bool(swing)
        chain_info["chains"] = [{"index": c.index, "bones": hair_chains.joint_names(c),
                                 "weighted": hair_chains.weighted_bones(names, J, W, c),
                                 "anchor_blend": _anchor_blend(c, body, today, binding, kept_pos[i])
                                 if swing else None,
                                 "stiffness": round(float(c.stiffness), 4), "rigid": [],
                                 "depth_before_max_m": round(float(d["depth_before"].max()), 5),
                                 "depth_max_m": round(float(d["depth_after"].max()), 5),
                                 "moved": list(d["moved"]), "truncated_at": d.get("truncated_at")}
                                for c, d, i in zip(placed_chains, after, keep)]
    normals = vertex_normals(X, F)

    if colour_target is None and colour_profile is not None:
        colours, colour_info = _transfer_colours(C, colour_profile)
    else:
        colours, colour_info = _correct_colours(C, colour_target)

    # scalp cap
    landmarks = placement.get("landmarks")
    # a MANUAL forward tilt lowers the cap behind the face (Ruling A85, ``tilt_back_drop``); an automatic one never
    cap_tilt = placement["tilt_deg"] if placement["tilt_source"] == "manual" else 0.0
    Vc, Fc, Nc, hairline, cap_info = _scalp_cap(body, head_w, Qp, sdf, placement["hairline_floor_y"], landmarks,
                                                cap_tilt)
    nc = len(Vc)
    cap_colour = np.r_[np.percentile(colours[:, :3], CAP_COLOUR_PERCENTILE, axis=0), 1.0]
    # scalp fill: flat cards over the cap where no hair card lies (after the cap, rigid like it: all Head)
    hair_card = hair_cards.hairdeck_cards(F, len(X), len(X))
    head_box = _head_box(body.positions, head_v)
    floor = None if hairline is None else cap_floor(hairline, fringe_floor(hairline, landmarks),
                                                    (head_box[0], head_box[1]), cap_info.get("back_drop_m", 0.0),
                                                    cap_info.get("shape"))
    # cap triangles under the cap's own floor (the hairline, shaped since Ruling A89, lowered behind the face under a
    # manual tilt): none by construction
    below = int((Vc[Fc].mean(1)[:, 1] < floor(Vc[Fc].mean(1))).sum()) if len(Fc) and floor is not None else 0
    scalp_hair = SCALP_HAIR_ON and floor is not None
    flow = hair_flow(X, F, U) if scalp_hair else None
    # Ruling A89: a card rooted on the bare face (its tip over the scalp or swept back) shows its tips there instead
    U, roots = _face_roots(np.asarray(U, np.float64), X, hair_card, floor, (head_box[0], head_box[1]), chin)
    # Ruling A89b: every hair card's root end fades in vertex alpha (``root_fade``); a faded root covers no scalp
    root = root_fade(X, U, hair_card) if SCALP_HAIR_ON else None
    Vf, Ff, Uf, Nf, fill_card, fill_info = scalp_fill_cards(
        Vc, Fc, X if root is None else X[root >= 0.5], sdf, np.array([head_box[0], top, head_box[1]]),
        hairline if floor is None else floor,
        front=None if hairline is None else (head_box[1] + HAIRLINE_FRONT_DEPTH * head_box[3],
                                             CAP_TUCK_M + FILL_EDGE_BAND_M),
        land_jitter=FILL_LAND_JITTER_M, flow=flow)
    fill_alpha = fill_info.pop("alpha", None)
    nf = len(Vf)
    cap_colours = np.tile(cap_colour, (nc, 1))
    fill_colours = np.tile(cap_colour, (nf, 1))
    if nf:
        near_fill, _ = cKDTree(Vf).query(Vc)
        dark = np.clip((FILL_SHADE_FAR_M - near_fill) / (FILL_SHADE_FAR_M - FILL_SHADE_NEAR_M), 0.0, 1.0)
        shade = FILL_CAP_SHADE
        if SCALP_HAIR_ON and floor is not None:
            # Ruling A89b: root-dark deep under the hair, lighter towards the cap's edge where the tips lie
            over = Vc[:, 1] - (floor(Vc) + CAP_TUCK_M)
            shade = SCALP_DEEP_SHADE + (SCALP_EDGE_SHADE - SCALP_DEEP_SHADE) \
                * (1.0 - _smoothstep(over / SCALP_SHADE_RAMP_M))
        cap_colours[:, :3] *= (1.0 - (1.0 - shade) * dark)[:, None]
        if fill_alpha is not None:
            # Ruling A89b: each fill card in the colour of the hair vertex nearest its root, its root faded
            first = np.r_[0, np.flatnonzero(np.diff(fill_card)) + 1]
            _, nearest = cKDTree(X).query(Vf[first])
            fill_colours = np.asarray(colours, np.float64)[nearest][np.searchsorted(first, np.arange(nf), "right") - 1]
            # and a tone of its own (+-SCALP_TONE_JITTER, the golden-ratio sequence of its number): clumps, not a
            # uniform brush
            tone = 1.0 + SCALP_TONE_JITTER * (2.0 * ((fill_card * GOLDEN_3) % 1.0) - 1.0)
            fill_colours = fill_colours.copy()
            fill_colours[:, :3] = np.clip(fill_colours[:, :3] * tone[:, None], 0.0, 1.0)
            fill_colours[:, 3] = np.asarray(fill_alpha, np.float64)
    if root is not None:
        colours = np.asarray(colours, np.float64).copy()
        colours[:, 3] = colours[:, 3] * root[:len(colours)]
    Jc = np.zeros((nc + nf, 4), np.int64)
    Jc[:, 1] = 1
    Wc = np.zeros((nc + nf, 4))
    Wc[:, 0] = 1.0

    material = copy.deepcopy(material or {})
    material["doubleSided"] = True
    garment = GarmentMesh(positions=np.vstack([X, Vc, Vf]), normals=np.vstack([normals, Nc, Nf]),
                          uvs=np.vstack([np.asarray(U, np.float64), np.zeros((nc, 2)), Uf]),
                          indices=np.vstack([F, Fc + len(X), Ff + len(X) + nc]), joints=np.vstack([J, Jc]),
                          weights=np.vstack([W, Wc]), joint_names=names, image=b"", mime="", material=material,
                          colors=np.vstack([colours, cap_colours, fill_colours]),
                          joint_parents=joint_parents, joint_binds=joint_binds)
    # Alpha cards (strand-hair spec § 6.1): the strip atlas as base colour, each card's UVs in its variant's
    # column, the cap on the opaque patch; the MASK material keys are added by the graft (``_publish_fit``). The
    # fill cards are numbered after the hair's.
    card = hair_cards.hairdeck_cards(F, len(X), len(X) + nc + nf)
    if nf:
        card[len(X) + nc:] = int(hair_card.max()) + 1 + fill_card
    garment = hair_cards.texture_garment(garment, card)

    m = {
        # the push-out after the drape (``_push_max``); the drape is reported in ``report.push.drape``
        "max_push_m": round(float(push_mag.max()) if len(push_mag) else 0.0, 4),
        "moved_share": round(float((mag > MOVED_EPS_M).mean()) if len(mag) else 0.0, 4),
        "icp_scale": round(s, 4),
        "icp_resid_median_m": round(float(np.median(resid)), 5),
        "icp_resid_p95_m": round(float(np.percentile(resid, 95)), 5),
        "cap_tris": int(len(Fc)),
        "cap_tris_below_hairline": below,
        "colour_target": [float(v) for v in colour_target] if colour_target is not None else None,
        # Reported, not gated: the CIE76 distance of the hair's median colour to the target after the recolour
        # (the manual or profile colour; None when HairDeck's own colours are kept without a profile colour).
        "colour_delta_e": colour_info.get("delta_e_after"),
        # Reported, not gated: the placement correction actually applied.
        "forward_m": placement["forward_m"],
        "tilt_deg": placement["tilt_deg"],
        "width_scale": placement["width_scale"],
        "neck_cards_share": (round(neck_share_raw, 6)
                             if neck_share_raw > neck_limit >= round(neck_share_raw, 4)
                             else round(neck_share_raw, 4)),
    }
    kind_n, limit_n, label_n = gates["neck_cards_share"]
    gates_run = {**gates, "neck_cards_share": (kind_n, limit_n, f"{label_n}: {len(bad_neck)} of {n_cards} cards")}
    ok, reasons = _gate_against(m, gates_run)
    near_hair, _ = cKDTree(Qp).query(cranium)
    report = {
        "cranium": {"chin_y": round(chin, 5), "top_y": round(top, 5), "threshold_y": round(threshold, 5),
                    "points": int(len(cranium))},
        "icp": icp,
        "placement": placement,
        "length_class": length_class,
        "push": {"clear_m": CARD_CLEAR_M, "welded_vertices": int(len(Pw)), "drape": pushed.get("drape"),
                 "inside_before": int((d0 < 0).sum()),
                 "closer_than_clear_before": int((d0 < CARD_CLEAR_M).sum()), "inside_after": int((d1 < 0).sum()),
                 "min_clear_after_m": round(float(d1.min()), 5) if len(d1) else None,
                 "p95_push_m": round(float(np.percentile(mag[mag > MOVED_EPS_M], 95)), 4)
                 if (mag > MOVED_EPS_M).any() else 0.0},
        "face": face,
        "weights": {"joints": names, "all_head": int((W[:, 0] == 1).sum()),
                    "blended": int(((W[:, 0] < 1) & (W[:, 0] > 0)).sum()), "all_spine2": int((W[:, 0] == 0).sum())},
        "colour": colour_info,
        "cap": dict(cap_info, hairline_y=None if hairline is None else round(hairline, 5),
                    offset_m=CAP_OFFSET_M, colour_linear=[round(float(v), 4) for v in cap_colour[:3]],
                    cranium_without_hair_within_2cm=round(float((near_hair > 0.02).mean()), 4)
                    if len(near_hair) else None),
        "vertices": {"hair": int(len(X)), "cap": int(nc), "fill": int(nf)},
        "fill": fill_info,
        "roots": roots,
        "root_fade": None if root is None else {"fade_m": ROOT_FADE_M, "share": ROOT_FADE_SHARE,
                                                "vertices_below_1": int((root < 1.0).sum())},
        "chains": chain_info,
        "neck_cards_removed": int(neck_cards_removed),
        "neck_cards": [int(i) for i in bad_neck],
    }
    if drape_xpbd is not None:
        report["push"]["drape_xpbd"] = drape_xpbd
    return FitResult(garment=garment, metrics=m, ok=ok, reasons=reasons, report=report)
