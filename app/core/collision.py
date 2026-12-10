"""Collision capsules — one body collider set per character model (spec
``docs/superpowers/specs/2026-11-08-collision-capsules-design.md``).

Garment and hair meshes skinned to the body's skeleton, and the spring-driven extension bones, pass through
the body once the pose leaves the bind pose. A small set of capsules around the body's bones, computed here
once per model and applied by both renderers every frame (``@anima/scene-render``), keeps them outside.

PAYLOAD (sidecar key ``collision``, delivered next to ``extension_rig``)::

    {"version": 9,
     "capsules": [{"id": "left_thigh", "a": "mixamorig:LeftUpLeg", "b": "mixamorig:LeftLeg",
                   "r": 0.1, "region": "leg"},
                  {"id": "head", "a": "mixamorig:Head", "b": "mixamorig:Head",
                   "b_pos": [0.0, 1.62, 0.13], "r": 0.075, "region": "head"}, ...,
                  {"id": "<group>:<bone>", "a": "<chain bone>", "b": "<chain bone>",
                   "b_pos": [...], "r": 0.018, "r_surface": 0.021, "region": "chest"}, ...],
     "skipped":  [{"id": "left_shin", "a": "mixamorig:LeftLeg", "b": "LeftFoot",
                   "reason": "joint LeftFoot missing"}],
     "scales":   {"leg": 1.0, "arm": 1.0, "torso": 1.0, "head": 1.0, "shoulder_hair": 1.0, "chest": 1.0,
                 "chest_hair": 1.0, "attached_part": 1.0, "appendage": 1.0, "outer_trunk": 1.0},
     "channels": [{"id": "<package>:<region>", "kind": "channel", "a": "mixamorig:Hips", "b": "mixamorig:Hips",
                   "a_pos": [...], "b_pos": [...], "r": 0.02, "cone_deg": 30.0, "funnel": 0.03,
                   "accepts": ["appendage_chain"], "min_length": 1.0, "compress_min": 1.0,
                   "suppress": ["hips", "outer_hips", "outer_waist"],
                   "frame": {"side": [...], "up": [...], "front": [...]}, "placement": "declared", "applied": None}],
     "channels_skipped": [{"id": "<package>:<region>", "reason": "Covered by the worn outfit"}],
     "channels_sig": "<sha256 of the wanted channels>",
     "source":   "own" | "base",       # fitted on this file / the base body it was built on
     "base_signature": "<bsig>",       # only with source "base"
     "sha256":   "<file the set describes>",
     "extension_groups": ["<group>", ...],   # the model's extension groups the capsules were built for (sorted)
     "computed_at": "<ISO>"}

``a``/``b`` are the joint names AS IN THE MODEL (matched through ``rig_contract.norm_bone_name``), ``r`` in
metres of the model's bind space. A capsule whose joint is missing (or whose start bone owns too few vertices)
is not in ``capsules`` but in ``skipped`` with the reason — never a crash.

ENDPOINT RULE. Each endpoint may carry an optional bind-space position, ``a_pos`` / ``b_pos`` (``[x, y, z]``
in the space of the body's POSITION accessor). Absent → the joint's own bind position (inverse bind matrix).
Present → a point FIXED TO THAT JOINT: it moves exactly like a body vertex skinned 100 % to the joint,
``p_now = boneWorld · inverse(boneBindWorld) · p_bind`` (three.js: the joint's ``matrixWorld`` times its
``skeleton.boneInverses`` entry, inside the skinned mesh's bind frame). The head capsule uses it: ``a`` = ``b``
= Head, ``b_pos`` = a point above the Head joint (the rig contract has no crown joint).

WHICH MODEL GETS WHICH SET. Humanoid (``rig "mixamo"``) GLB models only. A model of its own (generated,
uploaded, the base body itself) is fitted on its own file (``source "own"``, ``sha256`` = the file). An outfit
model on the base-body pipeline (sidecar ``source "base_body"``, ``base_model_sha256``) carries the set of the
base body it was BUILT ON (``source "base"``, ``sha256`` = that base model's sha): its outfit is painted onto a
copy of that body, so the base's set is its set — the base sidecar's record is copied with the rest of the base
meta (``base_body.build_outfit_model``), and when it is missing or outdated the outfit's own file is fitted
under the same identity (body nodes only — ``glb_mesh.body_arrays`` skips grafted garments). A rebuilt or
retextured base never leaves a stale set on the outfit served: the outfit's record names the base sha it was
built on, so it always describes the body actually in the file. The inherited set leaves out the extension
capsules of every group the outfit does not carry built (a part the base shows and the outfit covers). An outfit
model on a MESHED SHAPE (an outfit body, sidecar ``body_id`` = ``ob…``) carries that body's set the same way
(``source "body"``, ``sha256`` = its ``body_sha256``).

A record's CAPSULES are current when ``version``, ``sha256`` (the identity above), ``scales`` (the character's
region scales, ``model3d_opts.collision_scales``) and ``extension_groups`` (the groups of ``extension_chains`` — of
THIS model's sidecar, which under an inherited identity can change while the identity stays: an outfit's extension
rig applied on a later pass, an override switching a group) all match (``is_current``); its CHANNELS are current
when its ``channels_sig`` matches as well (``channels_current``, version 7). ``ensure`` / ``ensure_path`` refit and store a
record whose capsules are not current — every refit resolves the channels too; the post-rig chain
(``model3d._auto_collision``) refreshes it right after the extension rig. A record whose capsules are current but
whose ``channels_sig`` differs is returned UNCHANGED (ruling R4, Save never executes: the Channels panel only stores
the override and the step shows "due") unless ``apply_channels`` or ``force`` is set — the explicit recompute
(``POST /characters/{c}/model3d/collision``), the Improvements queue and the Figure tab's whole flow apply it.

EXTENSION CAPSULES (version 2). The spring-driven extension bones a package declares get capsules too — one per
chain bone of every group whose OP is in ``EXTENSION_CAPSULES`` (never by group or bone name), region by op
(``chest`` for ``pair_protrusion``, ``attached_part`` for ``attached_part``, ``appendage`` for ``appendage_chain``
since version 5), each with its own region scale. They
follow the table's capsules in the payload. Version 3 adds the hair-only ``chest_hair`` set on ``pair_protrusion``
(out to the skin plus the hair clearance; its own scale). Version 4 adds the hair-only ``shoulder_hair`` pair of the
table (``left_shoulder_hair`` / ``right_shoulder_hair``, shoulder → upper arm joint, SHOULDER_MEASURED): the gap
between the thin chest capsule and the upper arm where swinging HairDeck chains and the hair lying on the shoulders
sank in. Version 5 gives the ``appendage_chain`` op its own extension capsules, region ``appendage`` with its own
scale: ``attached_part`` covers only a part BUILT onto the body, and a chain the generator drew into the mesh had no
capsule at all — partner contact and the declared channels need one on every chain. Fitted like every extension set
(the body vertices whose dominant weight is the chain bone; EXTENSION_MEASURED has the quantile). Which renderer
pushes what out of them is the renderers' call (``garmentCollision.ts`` ``garmentCapsules``; ``secondaryMotion.ts``
never pushes a chain out of its own).

VERSION 6 — OUTER TRUNK (partners only). The table's ``outer_hips`` / ``outer_waist`` / ``outer_spine`` /
``outer_chest`` (region ``outer_trunk``, end rules ``"outer"`` / ``"outer_capped"``, own scale) cover the same three
segments as the inside-skin torso set (the Hips segment in two halves), but follow the trunk's CROSS-SECTION: the
torso capsules sit around the spine joints, which lie close to the back, so they reach 4–8 cm while the front
surface lies 11–15 cm from the bone — another person's hair or extension chain would stop only after sinking several
centimetres into the front. The outer capsule's axis runs through the middle of the body's front-to-back profile
(``a_pos`` / ``b_pos``, fixed to the segment's start joint), its radius is a low quantile of the half-depth along
that axis, and the chest's top cap ends at the Neck joint (the rule at ``CAPSULES``). Only the PARTNER contact of
another figure reads them (``collision.ts`` ``PARTNER_ONLY_REGIONS``): the figure's own hair, cloth and
extension-bone contact never do — the circle reaches past the trunk sides of its own body. OUTER_MEASURED has the
numbers.

PARTNER CONTACT (cross-person collision, spec ``2026-11-13-cross-person-collision-design.md`` Parts 1–3; no
payload change of its own). Another figure's hair and extension chains read this same set as a push-only collider
(``partnerContact.ts`` ``partnerCapsules``: hair every region, extension chains all but the hair-only ones, both
without ``torso`` where the set has the ``outer_trunk`` capsules of version 6; nearest first under each consumer's
cap). A partner record of another version is skipped for that frame — both renderers bind only
``COLLISION_VERSION``.

SURFACE RADIUS (version 8, Ruling A159). Every extension capsule also carries ``r_surface``: the same fit with the
quantile ``SURFACE_QUANTILE`` (0.95) instead of the region's — where the part's SURFACE lies, not the core the
contact pushes with. Only the opening of a channel (``channelOpening.ts``) reads it: the receiving body opens to the
part's actual thickness, so a part whose surface lies beyond its p75 core no longer pokes through the opened wall
(measured on a thick attached part: p75 27–31 mm, p95 28–36 mm per link). Table capsules have no ``r_surface``.

MOUTH (version 9, Ruling A193; ``mouth_landmark.py``). ``mouth`` = ``{a, a_pos, b_pos}``: the mouth opening
measured on the body's face outline (``a_pos``, bind space) and a point toward the throat (``b_pos``, the Neck
joint's direction), both fixed to the head joint ``a``. The renderers' mouth channel takes its opening and axis from
it; without it (``mouth_skipped`` gives the reason) they keep the head-bone formula. Version 9 also re-reads every
``from_rig`` channel's axis in the pelvis frame (``collision_channels.pelvis_frame``) and adds the ``tilt_deg``
override.

CHANNELS (version 7; ``collision_channels.py``). A package may declare ``channel`` regions on a body slot
(``extension_rig.region_declarations_for``): an inside capsule another figure's accepted chain may slide into instead
of being pushed out. Each applicable, exposed channel is resolved into this record's bind space (``channels``):
``a`` = ``b`` = the owning joint as in the model, ``a_pos`` = the opening centre, ``b_pos`` = the bottom (opening +
axis · depth), both fixed to that joint (the ENDPOINT RULE); ``r`` the channel radius, ``cone_deg`` / ``funnel`` the
entry funnel, ``accepts`` the ops whose chains may enter, ``min_length`` / ``compress_min`` / ``interaction_kinds``
the declaration's gates, ``suppress`` the ids of this set's capsules an engaged link tip inside the channel skips
(bind-pose overlap with the channel cylinder, plus every capsule starting at the owning joint), ``frame`` the body
frame the offsets were read in, ``placement`` ``declared`` (joint + offset) or ``rig`` (the ``opening`` the
``from_rig`` op reports), ``applied`` the per-character override (``model3d_opts.collision_channels``). A channel the
model does not carry is listed in ``channels_skipped`` with its reason (covered by the worn outfit — an
``exposed_only`` channel never exists under clothing; a missing joint; a ``from_rig`` rig that reports no opening).
``channels_sig`` hashes the wanted declarations, their resolved attribute values, the overrides and the opening —
not the exposure, which is identity: applied at every fit, relabel and apply. An inherited record (the relabel path)
re-filters the base's channels by THIS model's exposure.

FITTING (``fit_capsules``) — the S1 spike's method: for each capsule the body vertices whose DOMINANT skin
weight is the capsule's start bone, their distances to the bone segment ``a→b`` (bind pose; joint positions =
inverse bind matrices), radius = quantile of those distances + margin, times the region scale. No normals: the
UniForge/Trellis body is a double-walled shell with mixed winding.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.core.log import get_logger

logger = get_logger("collision")

VERSION = 9
#: The fixed table's regions, then the extension regions (``EXTENSION_CAPSULES``), then the partner-only table
#: region (version 6).
REGIONS = ("leg", "arm", "torso", "head", "shoulder_hair", "chest", "chest_hair", "attached_part", "appendage",
           "outer_trunk")
SCALE_MIN, SCALE_MAX = 0.5, 1.5
#: A start bone owning fewer body vertices than this gives no capsule (a quantile of a handful is noise).
MIN_VERTICES = 16

#: THE capsule table: ``(id, start joint, end joint, region, quantile, margin m, end rule)``. Joint names are the
#: Mixamo base names (compared after ``norm_bone_name``). End rule ``"joint"``: the segment ends at the end
#: joint. ``"crown"`` (head): the end is a ``b_pos`` fixed to the end joint (module docstring, ENDPOINT RULE):
#: body axis ``u`` = Hips→Head; crown = the highest vertex owned by the start bone along ``u``; radius =
#: quantile of the distances of those vertices to Head→crown (+ margin, × scale); ``b_pos`` = crown − r·u, so the
#: capsule's cap ends AT the crown instead of r above it (never below the Head joint — then it is a sphere).
#:
#: Limbs — p95 + 6 mm: the S1 spike's leg capsules at that radius cut garment penetration to ≤ 0.6 % on walk
#: and run without ballooning the skirt (p100 did).
#:
#: Torso — measured 2026-11-09 on Kira's three base bodies (read-only copies of
#: ``characters/Kira/model3d/base{20d5701a,233fdd2a,5c5f3624}.glb``) and the two S1 spike bodies
#: (``s1ap``, ``s1pf``). The spine joints sit close to the BACK of the trunk: per 1-cm slice along each segment the
#: side-view (profile) limit is min(front, back distance of the trunk surface from the bone axis), median over
#: the inner slices: hips→spine1 4.1 / 4.1 / 4.2 / 6.9 / 5.5 cm (the back; the front is 11.5–15.2 cm),
#: spine1→spine2 6.8 / 5.8 / 5.6 / 6.4 / 6.2 cm, spine2→neck 8.1 / 8.3 / 7.8 / 8.0 / 7.6 cm (the neck in front).
#: The trunk's half-width is 11.8–13.9 cm — the ellipse the spec warns about. A round p95 capsule (hips 15.5–17.5,
#: spine 12.2–14.8, chest 14.1–18.1 cm) sticks 6–10 cm out of the back. Quantiles of the start bone's vertex
#: distances (same five bodies):
#:   hips→spine1   p2 4.4–6.7  p5 5.9–9.7  p10 8.1–10.8 cm  → p2 is the largest that stays within the
#:                 profile (two bodies 3–4 mm over: the 5-mm penetration threshold); the hips vertices are the
#:                 whole pelvis, buttocks and hip sides, so any higher quantile leaves the lower back;
#:   spine1→spine2 p10 4.9–6.4  p15 5.4–7.1 cm → p10 (inside on all five; p15 over on four by ≤ 8 mm);
#:   spine2→neck   p10 5.4–7.7  p15 5.8–8.2 cm → p10 (inside on all five);
#:   neck→head     p50: the neck's half-width around Neck→Head (p95 flares onto the collar/trapezius at the base).
#: Margin 0: a torso capsule protects hair and extension bones from sinking DEEP, it must never float them.
#:
#: Head — ``HeadTop_End`` is not part of the 52-joint rig contract (``shared/models/rig/joints.json``), so the
#: head capsule uses the crown rule. p50, margin 0: hair lies on the scalp, a fatter head capsule floats it
#: (HEAD_MEASURED below; p95 is 2–4 cm larger — the face and jaw widen the tail).
#:
#: Shoulders (hair only, version 4; ``collision.ts`` ``HAIR_ONLY_REGIONS``) — the clavicle bone (``*Shoulder``)
#: to the upper-arm joint, p95 + 6 mm like the limbs: the top of the shoulder between the chest capsule (p10
#: around Spine2→Neck) and the upper arm, where hair lies. Cloth and the extension-bone contact never use it
#: (it reaches out of the skin like ``chest_hair``). SHOULDER_MEASURED below.
#:
#: Outer trunk (partners only, version 6; module docstring) — end rules ``"outer"`` / ``"outer_capped"``, per joint
#: segment ``a→b`` of length L: axis ``e`` = unit(b − a); front ``f`` = the feet's direction across the axis,
#: unit(t − (t·e)·e) with t = the sum of (toe − foot) over the ``FRONT`` pairs; lateral ``l`` = e × f. Over EVERY
#: body vertex v (``body_arrays``: no garment, no attached part): s = (v − a)·e, z = (v − a)·f, l = (v − a)·l.
#:   centre at height h: the midpoint (max z + min z)/2 of the vertices with |l| < ``OUTER_PROFILE_HALF_WIDTH_M`` in
#:     the ``OUTER_SLICE_M`` slice around h, moved inside [0, L] (at a joint: the slice just inside the segment);
#:   profile: per ``OUTER_SLICE_M`` slice [s0, s0 + slice) for s0 = 0, slice, … < L − slice/2, with at least
#:     ``OUTER_MIN_SLICE_VERTICES`` vertices of |l| < ``OUTER_MIDLINE_HALF_WIDTH_M``: front = max z, back = min z at
#:     the slice middle s.
#: A capsule covers the part [lo·L, hi·L] of its segment (``OUTER_SPAN``, default the whole): centres c0 / c1 at its
#: two ends, c(s) linear between them; per profile slice inside the part the need n = max(front − c(s), c(s) − back);
#: ``"outer_capped"`` (the cap ends at ``b``): with t = hi·L − s, a slice whose n exceeds t needs (n² + t²)/(2t) (the
#: sphere around the axis end that reaches it); radius r = (quantile(n, q) · unit + margin) · scale;
#: ``a_pos`` = a + lo·(b − a) + c0·f, ``b_pos`` = a + hi·(b − a) + c1·f — and for ``"outer_capped"`` ``b_pos`` moves back
#: towards ``a_pos`` until it lies r/unit below the end along ``e`` (never past ``a_pos``) — bind space, fixed to ``a``
#: (the ENDPOINT RULE). A missing foot or toe joint skips all four ("joint … missing"), a part without a centre or a
#: profile slice "no trunk profile". OUTER_MEASURED below has the variants and the quantile.
CAPSULES: Tuple[Tuple[str, str, str, str, float, float, str], ...] = (
    ("left_thigh", "LeftUpLeg", "LeftLeg", "leg", 0.95, 0.006, "joint"),
    ("left_shin", "LeftLeg", "LeftFoot", "leg", 0.95, 0.006, "joint"),
    ("right_thigh", "RightUpLeg", "RightLeg", "leg", 0.95, 0.006, "joint"),
    ("right_shin", "RightLeg", "RightFoot", "leg", 0.95, 0.006, "joint"),
    ("left_upper_arm", "LeftArm", "LeftForeArm", "arm", 0.95, 0.006, "joint"),
    ("left_forearm", "LeftForeArm", "LeftHand", "arm", 0.95, 0.006, "joint"),
    ("right_upper_arm", "RightArm", "RightForeArm", "arm", 0.95, 0.006, "joint"),
    ("right_forearm", "RightForeArm", "RightHand", "arm", 0.95, 0.006, "joint"),
    ("hips", "Hips", "Spine1", "torso", 0.02, 0.0, "joint"),
    ("spine", "Spine1", "Spine2", "torso", 0.10, 0.0, "joint"),
    ("chest", "Spine2", "Neck", "torso", 0.10, 0.0, "joint"),
    ("neck", "Neck", "Head", "torso", 0.50, 0.0, "joint"),
    ("head", "Head", "Head", "head", 0.50, 0.0, "crown"),
    ("left_shoulder_hair", "LeftShoulder", "LeftArm", "shoulder_hair", 0.95, 0.006, "joint"),
    ("right_shoulder_hair", "RightShoulder", "RightArm", "shoulder_hair", 0.95, 0.006, "joint"),
    ("outer_hips", "Hips", "Spine1", "outer_trunk", 0.25, 0.0, "outer"),
    ("outer_waist", "Hips", "Spine1", "outer_trunk", 0.25, 0.0, "outer"),
    ("outer_spine", "Spine1", "Spine2", "outer_trunk", 0.25, 0.0, "outer"),
    ("outer_chest", "Spine2", "Neck", "outer_trunk", 0.25, 0.0, "outer_capped"),
)
#: The joint that, with the start bone, gives the body axis of the crown rule.
CROWN_AXIS_FROM = "Hips"
#: The joint pairs whose summed bind direction (foot → toe, across the segment axis) is the body's FRONT for the outer
#: rule — the rig contract has no front joint; the feet point forward in the bind pose, and the two together cancel
#: their toe-out (OUTER_MEASURED: one foot alone is 6–15° off and misses the target).
FRONT: Tuple[Tuple[str, str], ...] = (("LeftFoot", "LeftToeBase"), ("RightFoot", "RightToeBase"))
#: The outer rule's part of its joint segment (fractions of L) per capsule id; an id not listed covers the whole.
OUTER_SPAN: Dict[str, Tuple[float, float]] = {"outer_hips": (0.0, 0.5), "outer_waist": (0.5, 1.0)}
#: The outer rule's profile: slice height, the half-width of the slices that give the centre, the half-width of the
#: midline slices that give the front and back, and the fewest midline vertices a slice needs (metres at rest).
OUTER_SLICE_M = 0.01
OUTER_PROFILE_HALF_WIDTH_M = 0.10
OUTER_MIDLINE_HALF_WIDTH_M = 0.02
OUTER_MIN_SLICE_VERTICES = 4

#: HEAD_MEASURED (crown rule, 2026-11-09, same five bodies as the torso; body axis Hips→Head): crown above the
#: Head joint 18.9 / 20.3 / 19.4 / 16.1 / 18.7 cm; p50 radius 7.1 / 7.8 / 7.5 / 6.9 / 8.1 cm; ``b_pos`` 11.7 /
#: 12.5 / 11.9 / 9.3 / 10.6 cm above the Head joint; the capsule's top lands within 6 mm of the body's top
#: (1.694–1.701 m on 1.700-m bodies).

#: OUTER_MEASURED (2026-11-14, collision v6, cross-person plan Task 2 fix round 1; read-only copies of the TORSO
#: block's five bodies, in its order; margin 0, scale 1). Per segment: "out" = the share of the bind-pose capsule
#: surface (caps and sides) more than 5 mm outside the body volume (voxelised as EXTENSION_MEASURED); "sink" = how far
#: a point coming straight in along ``f`` from the skin's front (F) or back (B) on the midline (|l| ≤ 2 cm, every 1-cm
#: slice) travels before it is inside ANY of the partner's capsules (outer set, head, arms, legs); "band" = the same
#: at |l| ≤ 8 cm. Target: out ≤ 10 % and sink ≤ 3 cm on every segment and body.
#:   The first rule (the start bone's vertices, F/B = quantile 0.98 of z, axis at the joints ± o) floated the partner
#:   6–9 cm off the lower back and 1–6 cm ahead of the front: out hips 33–44 %, chest 34–44 %.
#:   Variants, worst body per segment (out % / sink F/B cm), one capsule per segment unless stated:
#:     axis through the profile's median centre, r = quantile of the vertex distance: q 0.9 hips 70 / 0.0/1.0,
#:       spine 47, chest 65 % (q 0.3: hips 24 % / 1.0/6.0, chest 34 %) — no quantile meets both;
#:     the same per lateral half (2 per segment, 6 in all): q 0.3 hips 25 %, q 0.9 hips 61 % — worse;
#:     + the chest cap ending at Neck: chest 13 % at q 0.3, 48 % at q 0.9 — the hips still miss;
#:     axis fitted to the per-slice centres (tilted), r = vertex distance: spine 42–62 % (the fit tilts off the
#:       front bulge) — out;
#:     axis from the end centres, r = quantile of the half-depth need (one per segment, capped chest): q 0.2 hips
#:       14.4 % / 3.8/3.0, spine 4.2 %, chest 5.1 % / 1.4/3.0 — the hips miss (the back of the hips bulges below the
#:       segment's middle: the back side alone 63–67 % out);
#:     THE RULE (the same, Hips segment in two halves, 4 capsules): q 0.2 hips 6.4 % / 2.2/2.6, spine 4.2 % / 2.2/2.0,
#:       chest 5.1 % / 1.4/3.0; q 0.3 hips 9.2 % / 1.6/2.0, spine 5.4 %, chest 6.7 % / 1.2/3.0; q 0.4 hips 11.4 %.
#:   q 0.25 (the table), per body:
#:     outer_hips + outer_waist  r 9.6+8.2 / 8.8+8.4 / 8.2+7.8 / 11.6+9.1 / 9.7+8.6 cm; out 4.8 / 3.2 / 3.0 / 7.5 /
#:                5.7 %, max 19.7 / 19.7 / 17.2 / 34.3 / 24.4 mm (the back side 21–42 %); sink F/B 1.0/1.4 /
#:                1.6/2.0 / 1.6/2.0 / 1.0/1.8 / 1.8/2.4 cm;
#:     outer_spine  r 9.1 / 9.0 / 8.5 / 9.4 / 9.5 cm; out 2.2 / 0.9 / 1.0 / 4.9 / 1.5 %, max 10.8–15.0 mm; sink
#:                1.4/1.6 / 1.8/1.2 / 1.6/1.6 / 1.4/1.4 / 2.2/1.8 cm;
#:     outer_chest  r 8.7 / 8.9 / 8.1 / 9.1 / 9.1 cm; out 1.3 / 2.0 / 1.2 / 2.7 / 5.9 %, max 9.9–19.9 mm; sink
#:                0.8/2.8 / 1.0/3.0 / 1.4/2.0 / 1.2/2.8 / 1.2/2.6 cm.
#:   Not in the target: the top 2 cm below Neck (the chest cap narrows there; midline sink 4.6–7.2 cm, on the fourth
#:   body nothing covers it), and the band — at |l| 8 cm a circle's chord is thin, sinks 3.4–8.4 cm, and on some
#:   bodies a ray at the hips or chest sides passes between the capsules (30 cm, nothing hit).
#:   Front: both feet (``FRONT``); the left foot alone (yawed 6–15° by its toe-out) gives out 15 / 13 / 21 % and a
#:   chest sink of 4.0 cm at q 0.3 — the target missed. GPU partner budget 8 capsules: the set takes 4. Scripts and
#:   raw numbers: the CX2 ledger (task-2 report).

#: SHOULDER_MEASURED (2026-11-12, plan 2026-11-12-hairdeck-spring-chains Task 6, Ruling H3 revised; read-only copies
#: of Kira's base 20d5701a and Rosi's base ed6cab12 with their HairDeck fits — Kira seeds 42/44, Rosi 42 — and the
#: chains' motion payload, ``scripts/check_garment_collision.mjs --motion … --area LeftShoulder,RightShoulder`` (historical; the tool was
#: deleted with the browser scene in E3, last version at f4ee783af),
#: 8 samples, hair ``excess`` after the push = share > 5 mm inside beyond the bind depth, worst sample; the AREA =
#: the hair over shoulder-dominated body vertices): Shoulder-dominant vertices 418–453, distance to the segment
#: p50 4.2–4.5, p75 5.2–5.5, p95 6.2–6.9 cm (segment 10.7–11.1 cm) → r 6.8–7.5 cm. Without → with the pair,
#: Swing on (+motion): Kira 42 sit/celebrating/walk 6.34/4.93/8.52 → 3.75/4.25/4.19 % (shoulder area 7.8/12.9/
#: 25.5 → 5.0/9.4/8.7 %); Kira 44 7.08/4.70/9.12 → 3.62/3.63/7.90 % (area 32.3/39.8/40.3 → 12.8/35.0/18.3 %);
#: Rosi 42 5.66/7.02/6.12 → 3.18/4.64/3.46 % (area 28.3/48.0/25.6 → 21.5/32.7/22.4 %). Swing off (−motion): Kira 42
#: 5.78/5.01/3.83 → 4.49/3.90/2.92 %, Kira 44 4.68/2.57/3.21 → 3.53/2.13/2.55 %, Rosi 3.39/3.66/1.89 →
#: 1.42/2.06/1.21 %. Bind lift > 1 mm 0.00 % with the pair (the bind rule).

#: EXTENSION CAPSULES — one per chain bone of an extension group whose OP is a key here (never by group or bone
#: name): ``op → ((region, quantile, margin m), …)`` — one capsule per chain bone and entry. The groups come from the model's sidecar (``extension_rig``:
#: ``groups``/``group_ops``, status ``applied``), their chains from the package declarations
#: (``extension_chains``). No such group → no capsule. Per chain bone ``L`` (``a`` = ``L``):
#:  - the chain continues → the segment ends at the next link's joint (``b`` = that joint);
#:  - the chain's last link → the TIP rule (the crown rule with a local axis): axis ``u`` = previous link's joint →
#:    ``L`` (a one-link chain: ``L`` → the centroid of its own vertices); tip = the farthest own vertex along ``u``;
#:    radius from the segment ``L``→tip; ``b`` = ``L`` with ``b_pos`` = tip + m·s·u − r·u, so the cap ends at the
#:    tip pushed out by the scaled margin (``m`` the margin, ``s`` the region scale; AT the tip for margin 0).
#: Radius = quantile of the distances of the vertices whose dominant weight is ``L``, + margin, × the region scale.
#: Both endpoints ride ``L`` (or its child joint), so the capsule follows the spring-driven bone every frame.
#: The first entry's id is ``"<group>:<bone>"``, a further entry's ``"<group>:<bone>:<region>"``.
#: ``chest_hair`` is a HAIR-ONLY set (version 3): the protrusion out to the skin plus the hair fit's clearance
#: (``HAIR_CLEARANCE_M``), so long hair lying in front is held where the fit put it; cloth keeps the inside-skin
#: ``chest`` set, and the extension-bone contact ignores it (``collision.ts`` ``HAIR_ONLY_REGIONS``).
#: EXTENSION_MEASURED below has the numbers the quantiles were chosen on.
#: The hair fit's clearance (``garment_fit.HAIR_CLEAR_M``; ``scripts/smoke_collision_capsules.py`` pins the
#: equality) — the ``chest_hair`` margin.
HAIR_CLEARANCE_M = 0.006
EXTENSION_CAPSULES: Dict[str, Tuple[Tuple[str, float, float], ...]] = {
    "pair_protrusion": (("chest", 0.50, 0.0), ("chest_hair", 0.95, HAIR_CLEARANCE_M)),
    "attached_part": (("attached_part", 0.75, 0.0),),
    "appendage_chain": (("appendage", 0.50, 0.0),),
}

#: The quantile of an extension capsule's ``r_surface`` (SURFACE RADIUS in the module docstring).
SURFACE_QUANTILE = 0.95

#: Share of a last link's own vertices (farthest along its axis) whose mean is its tip.
TIP_SHARE = 0.01

#: EXTENSION_MEASURED (2026-11-10, read-only copies of stored models; the bind-pose capsule surface sampled, each
#: sample's distance OUTSIDE the body volume — body + part meshes voxelised at 3 mm, dilated once, holes filled;
#: "max" is the worst sample, "%" the share of samples more than 3 mm outside; a body whose volume does not close
#: is left out — Rosi, Rurik, both Kai models):
#:   pair_protrusion, six bodies (Kira's and Lirien's base bodies, Gelina, Tilda, Vallerie, Ylva), left/right:
#:     p50 r 1.8/1.9, 3.8/3.6, 3.0/3.2, 2.8/2.9, 4.4/4.1, 4.0/3.1 cm; max outside 0 / 4.2 / 9.5 / 3.0–6.0 /
#:         6.7–3.0 / 0 mm; > 3 mm 0 / ≤ 0.3 / ≤ 2.4 / ≤ 0.3 / ≤ 1.4 / 0 %   → p50
#:     p40 the same bodies ≤ 1.8 % (Gelina keeps its 9 mm: a local dent, not the radius); p60 ≤ 3.1 %, max 11.2 mm;
#:     p75 ≤ 9.7 % (Gelina), max 15.3 mm; p90 ≤ 28.7 %, max 21.4 mm. The own vertices are the double-walled
#:     surface of the whole protrusion down to its base, so the distances spread (Kira p50 1.8 cm, p90 5.1 cm) —
#:     p50 is the largest that keeps every closed body within the 5-mm penetration threshold but two (Gelina
#:     2.4 %, Vallerie 1.4 % of the surface, ≤ 9.5 mm).
#:   attached_part, three bodies (Dario, Hannibal Krumb, Stefan Grahl), five links each: the links are tubes, the
#:     distances tight (p50…p90 within 2 mm, the base link ≤ 7 mm): p75 r 2.4–2.6 / 1.7–1.8 / 2.4–2.6 cm, max
#:     outside ≤ 3.0 mm (one voxel) on every link → p75; p85 the base link 3.6 % > 3 mm, p90 37 %.
#:   appendage_chain (2026-11-14, collision v5; every stored full-tier model of the test world whose ``extension_rig``
#:     is ``applied`` with an ``appendage_chain`` group — four models of three characters, five-link chains;
#:     read-only copies): a part the generator drew is sparse in the mesh, 12–137 own vertices per link (a built
#:     ``attached_part`` link has 640–1600), so a link under ``MIN_VERTICES`` is skipped (one to three of five on
#:     three models). Two bodies close. Model A, all five links fitted: the chain axis leaves the volume from the
#:     second link on (axis depth inside median 0–6 mm), so no radius stays inside — p50 max outside 13–35 mm,
#:     > 5 mm 3.6–45 % per link; p75 max 18–49 mm; p90 26–56 mm. Model B, three links fitted, axis 5–12 mm inside:
#:     p50 the inner links r 0.83 / 0.54 cm, max outside 3.0 / 4.2 mm, > 3 mm 0 / 0.13 %; the last link (tip rule)
#:     r 1.17 cm, max 9.0 mm, 13.9 % > 5 mm; p75 r 1.43 / 0.88 / 1.78 cm, max 7.3 / 7.3 / 15.6 mm, > 5 mm 3.9 /
#:     2.4 / 44 %; p90 max 10.4–22.6 mm, > 5 mm 19–59 %. The open bodies (left out): p50 max 3.0–9.5 mm, > 5 mm
#:     0–21 %; p75 max 6.7–17.5 mm. → p50, the largest quantile that keeps model B's inner links within the 5-mm
#:     threshold. No quantile keeps model A, or model B's last link, there: the last link's own vertices lie
#:     0.9–2.0 cm from an axis only 5 mm deep (its p10 already exceeds the depth) — the drawn mesh, not the radius.
#:     The method reproduces the attached_part numbers below (Dario / Hannibal Krumb p75 r 2.4–2.6 / 1.7–1.8 cm,
#:     max outside 3.0 / 0 mm). Script and per-link numbers: the CX1 ledger.
#:   Margin 0 for all three: like the torso, an extension capsule keeps hair and cloth from sinking DEEP, it must
#:   never float them (the renderers' bind rule also caps each push at the bind-pose distance).
#:   chest_hair (2026-11-11, the same six bodies, outside distance of the capsule surface; clearance 6 mm, so
#:     "> 9 mm" = more than the clearance + one voxel out): p95 + 6 mm r 6.4 / 5.6–5.9 / 5.4–5.7 / 4.6–4.7 /
#:     6.0–6.1 / 6.5–6.7 cm; outside p95 6.7 / 8.5–10.8 / 17–19 / 6.7–7.3 / 9.0–12.4 / 6.7–9.5 mm, > 9 mm
#:     3.0–3.8 / 4.8–9.5 / 21–22 / 3.8–4.1 / 6.5–10.1 / 2.0–7.3 % (Gelina's local dent again) → p95: on Kira its
#:     outer surface lies at the skin plus the clearance (6.7 mm). p90 + 6 mm: Kira outside p95 5.2–6.0 mm; p99 + 6 mm
#:     8.5–9.0 mm, Gelina 44 mm. The hair numbers per quantile and scale: ``garmentCollision.ts`` CHEST_MEASURED.


# --- region scales (per character) ---------------------------------------------------------------------------------

def default_scales() -> Dict[str, float]:
    return {region: 1.0 for region in REGIONS}


def validate_scales(raw: Any) -> Dict[str, float]:
    """The full region-scale map of ``raw`` (missing regions = 1.0). ValueError on an unknown region, a
    non-number or a value outside ``[SCALE_MIN, SCALE_MAX]``."""
    if raw is None:
        return default_scales()
    if not isinstance(raw, dict):
        raise ValueError("collision scales must be a region -> number map")
    out = default_scales()
    for region, value in raw.items():
        if region not in REGIONS:
            raise ValueError(f"unknown collision region '{region}'")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"collision scale of '{region}' must be a number")
        if not SCALE_MIN <= float(value) <= SCALE_MAX:
            raise ValueError(f"collision scale of '{region}' must be between {SCALE_MIN} and {SCALE_MAX}")
        out[region] = round(float(value), 3)
    return out


def character_scales(character_name: str, *, profile: Optional[Dict[str, Any]] = None) -> Dict[str, float]:
    """The character's region scales (``model3d_opts.collision_scales``); an unreadable profile or an invalid
    stored value counts as the defaults."""
    if profile is None:
        try:
            from app.models.character import get_character_profile
            profile = get_character_profile(character_name) or {}
        except Exception:  # noqa: BLE001 — defaults rather than no capsules
            profile = {}
    try:
        return validate_scales((profile.get("model3d_opts") or {}).get("collision_scales"))
    except ValueError as exc:
        logger.warning("Collision scales of %s ignored: %s", character_name, exc)
        return default_scales()


# --- fitting -------------------------------------------------------------------------------------------------------

def _matrices(parsed: dict, index: int) -> np.ndarray:
    """A MAT4 float accessor as ``(n, 4, 4)`` row-major matrices (glTF stores column-major)."""
    gltf, binary = parsed["gltf"], parsed["bin"]
    accessor = gltf["accessors"][index]
    if accessor.get("type") != "MAT4" or accessor.get("componentType") != 5126 or accessor.get("sparse"):
        raise ValueError("inverseBindMatrices must be a dense float MAT4 accessor")
    view = gltf["bufferViews"][accessor["bufferView"]]
    count = int(accessor["count"])
    stride = int(view.get("byteStride", 64))
    start = int(view.get("byteOffset", 0)) + int(accessor.get("byteOffset", 0))
    if view.get("buffer", 0) != 0 or stride < 64 or start + (count - 1) * stride + 64 > len(binary):
        raise ValueError("inverseBindMatrices accessor is truncated")
    array = np.ndarray((count, 16), dtype="<f4", buffer=binary, offset=start, strides=(stride, 4))
    return np.asarray(array, np.float64).reshape(count, 4, 4).transpose(0, 2, 1)


def _world_matrix(nodes: List[dict], index: int, parents: Dict[int, int]) -> np.ndarray:
    from app.core.glb_mesh import _local_matrix
    matrix = _local_matrix(nodes[index])
    seen = {index}
    while index in parents:
        index = parents[index]
        if index in seen:
            raise ValueError("node hierarchy has a cycle")
        seen.add(index)
        matrix = _local_matrix(nodes[index]) @ matrix
    return matrix


def _segment_distances(points: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    t = np.clip(((points - a) @ ab) / float(ab @ ab), 0.0, 1.0)
    return np.linalg.norm(points - (a + t[:, None] * ab), axis=1)


def fit_capsules(rigged_glb: bytes, *, scales: Optional[Dict[str, Any]] = None,
                 extension: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """The capsule set of a rigged humanoid GLB: ``{version, capsules, skipped, scales}`` (pure; module
    docstring). ``extension`` = the model's extension groups (``extension_chains``): their capsules follow the
    table's, in that order. ValueError for a file without a skinned body."""
    from app.core import glb_mesh
    from app.core.rig_contract import norm_bone_name
    scales = validate_scales(scales)
    parsed = glb_mesh._parse(rigged_glb, "Model")
    gltf = parsed["gltf"]
    skins, nodes = gltf.get("skins") or [], gltf.get("nodes") or []
    if not skins or "inverseBindMatrices" not in skins[0]:
        raise ValueError("The model has no skin with inverse bind matrices")
    joints = skins[0].get("joints") or []
    ibm = _matrices(parsed, skins[0]["inverseBindMatrices"])
    if len(ibm) != len(joints) or not joints:
        raise ValueError("The skin's inverse bind matrices do not match its joints")
    body = glb_mesh.body_arrays(rigged_glb)
    if not body.joint_names or not np.any(body.weights):
        raise ValueError("The body mesh is not skinned")
    names = [str(nodes[j].get("name") or "") for j in joints]
    keys = [norm_bone_name(n) for n in names]
    index_of: Dict[str, int] = {}
    for i, key in enumerate(keys):
        index_of.setdefault(key, i)
    positions = np.linalg.inv(ibm)[:, :3, 3]
    # Bind space -> metres at rest: the root joint's world matrix times its inverse bind matrix (identity for
    # every normalised model; an FBX-style armature scale would show here).
    parents = {c: i for i, n in enumerate(nodes) for c in n.get("children") or []}
    rest = _world_matrix(nodes, joints[0], parents) @ ibm[0]
    unit = abs(float(np.linalg.det(rest[:3, :3]))) ** (1.0 / 3.0)
    if not math.isfinite(unit) or unit <= 0:
        unit = 1.0
    rows = np.arange(len(body.weights))
    strongest = body.weights.argmax(axis=1)
    dominant = body.joints[rows, strongest]
    dominant = np.where(body.weights[rows, strongest] > 0, dominant, -1)
    capsules: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    for capsule_id, start, end, region, quantile, margin, end_rule in CAPSULES:
        a_index, b_index = index_of.get(norm_bone_name(start)), index_of.get(norm_bone_name(end))
        a_name = names[a_index] if a_index is not None else start
        b_name = names[b_index] if b_index is not None else end
        needed = [(start, a_index), (end, b_index)]
        if end_rule == "crown":
            needed.append((CROWN_AXIS_FROM, index_of.get(norm_bone_name(CROWN_AXIS_FROM))))
        elif end_rule in ("outer", "outer_capped"):
            needed += [(joint, index_of.get(norm_bone_name(joint))) for pair in FRONT for joint in pair]
        missing = list(dict.fromkeys(n for n, i in needed if i is None))
        if missing:
            skipped.append({"id": capsule_id, "a": a_name, "b": b_name,
                            "reason": "joint " + " and ".join(missing) + " missing"})
            continue
        # The body's skin indexes ITS joint list (skin 0 = the same list as above).
        owned = body.positions[dominant == a_index]
        if len(owned) < MIN_VERTICES:
            skipped.append({"id": capsule_id, "a": a_name, "b": b_name,
                            "reason": f"too few vertices on {start} ({len(owned)})"})
            continue
        a = positions[a_index]
        if end_rule == "crown":
            axis = a - positions[index_of[norm_bone_name(CROWN_AXIS_FROM)]]
            if float(np.linalg.norm(axis)) < 1e-4:
                skipped.append({"id": capsule_id, "a": a_name, "b": b_name, "reason": "no body axis"})
                continue
            axis = axis / np.linalg.norm(axis)
            height = float(((owned - a) @ axis).max())
            if height < 1e-3:
                skipped.append({"id": capsule_id, "a": a_name, "b": b_name,
                                "reason": f"no vertices above {start}"})
                continue
            b = a + axis * height
        else:
            b = positions[b_index]
        if float(np.linalg.norm(b - a)) < 1e-4:
            skipped.append({"id": capsule_id, "a": a_name, "b": b_name, "reason": "degenerate segment"})
            continue
        if end_rule in ("outer", "outer_capped"):
            toe = sum((positions[index_of[norm_bone_name(to)]] - positions[index_of[norm_bone_name(frm)]]
                       for frm, to in FRONT), np.zeros(3))
            fitted = _fit_outer(body.positions, a, b, toe, OUTER_SPAN.get(capsule_id, (0.0, 1.0)),
                                capped=end_rule == "outer_capped", quantile=quantile, margin=margin,
                                scale=scales[region], unit=unit)
            if isinstance(fitted, str):
                skipped.append({"id": capsule_id, "a": a_name, "b": b_name, "reason": fitted})
                continue
            radius, a_pos, b_pos = fitted
            capsules.append({"id": capsule_id, "a": a_name, "b": b_name, "r": round(radius, 4), "region": region,
                             "a_pos": [round(float(v), 4) for v in a_pos],
                             "b_pos": [round(float(v), 4) for v in b_pos]})
            continue
        distance = float(np.quantile(_segment_distances(owned, a, b), quantile))
        radius = (distance * unit + margin) * scales[region]
        capsule = {"id": capsule_id, "a": a_name, "b": b_name, "r": round(radius, 4), "region": region}
        if end_rule == "crown":
            # The cap ends at the crown: the segment end lies r below it (never below the Head joint).
            capsule["b_pos"] = [round(float(v), 4) for v in a + axis * max(height - radius / unit, 0.0)]
        capsules.append(capsule)
    if any(str(group.get("op") or "") in EXTENSION_CAPSULES for group in extension or []):
        figure_positions, figure_dominant = _figure_vertices(parsed, names)
        _fit_extension_capsules(extension, index_of=index_of, names=names, positions=positions,
                                body_positions=figure_positions, dominant=figure_dominant, unit=unit,
                                scales=scales, capsules=capsules, skipped=skipped)
    from app.core.mouth_landmark import locate_mouth
    mouth = locate_mouth(names, index_of, positions, body.positions, unit)
    located = {"mouth": mouth} if isinstance(mouth, dict) else {"mouth_skipped": mouth}
    return {"version": VERSION, "capsules": capsules, "skipped": skipped, "scales": scales, **located}


def _fit_outer(points: np.ndarray, a: np.ndarray, b: np.ndarray, toe: np.ndarray, span: Tuple[float, float], *,
               capped: bool, quantile: float, margin: float, scale: float,
               unit: float) -> "Tuple[float, np.ndarray, np.ndarray] | str":
    """One outer-trunk capsule (the rule at ``CAPSULES``): ``(radius, a_pos, b_pos)``, or the skip reason."""
    length = float(np.linalg.norm(b - a))
    axis = (b - a) / length
    front = toe - (toe @ axis) * axis
    if float(np.linalg.norm(front)) < 1e-4:
        return "no front direction"
    front = front / np.linalg.norm(front)
    rel = points - a
    s, z, lateral = rel @ axis, rel @ front, np.abs(rel @ np.cross(axis, front))
    slice_h = OUTER_SLICE_M / unit
    wide = lateral < OUTER_PROFILE_HALF_WIDTH_M / unit
    midline = lateral < OUTER_MIDLINE_HALF_WIDTH_M / unit

    def centre(height: float) -> Optional[float]:
        lo = min(max(height - slice_h / 2, 0.0), length - slice_h)
        m = wide & (s >= lo) & (s < lo + slice_h)
        return float((z[m].max() + z[m].min()) / 2) if m.any() else None

    s_lo, s_hi = span[0] * length, span[1] * length
    c0, c1 = centre(s_lo), centre(s_hi)
    needs = []
    for s0 in np.arange(0.0, length - slice_h / 2, slice_h):
        middle = float(s0 + slice_h / 2)
        if not s_lo <= middle <= s_hi:
            continue
        m = midline & (s >= s0) & (s < s0 + slice_h)
        if int(m.sum()) < OUTER_MIN_SLICE_VERTICES or c0 is None or c1 is None:
            continue
        c = c0 + (c1 - c0) * (middle - s_lo) / (s_hi - s_lo)
        need = max(float(z[m].max()) - c, c - float(z[m].min()))
        if capped:
            t = max(s_hi - middle, 1e-4)
            if need > t:
                need = (need * need + t * t) / (2 * t)
        needs.append(need)
    if not needs:
        return "no trunk profile"
    radius = (float(np.quantile(needs, quantile)) * unit + margin) * scale
    a_pos = a + (b - a) * span[0] + front * c0
    b_pos = a + (b - a) * span[1] + front * c1
    if capped:
        b_pos = a_pos + (b_pos - a_pos) * max(1.0 - radius / unit / (s_hi - s_lo), 0.0)
    return radius, a_pos, b_pos


def _fit_extension_capsules(extension: Optional[List[Dict[str, Any]]], *, index_of: Dict[str, int],
                            names: List[str], positions: np.ndarray, body_positions: np.ndarray,
                            dominant: np.ndarray, unit: float, scales: Dict[str, float],
                            capsules: List[Dict[str, Any]], skipped: List[Dict[str, Any]]) -> None:
    """The capsules of the extension groups (``EXTENSION_CAPSULES``), appended in group then chain order."""
    from app.core.rig_contract import norm_bone_name
    seen = {c["id"] for c in capsules} | {c["id"] for c in skipped}
    for group, (spec_index, (region, quantile, margin)) in (
            (group, spec) for group in extension or []
            for spec in enumerate(EXTENSION_CAPSULES.get(str(group.get("op") or ""), ()))):
        group_id = str(group.get("group") or "")
        for chain in group.get("chains") or []:
            chain = [str(bone) for bone in chain if bone]
            for k, bone in enumerate(chain):
                key = norm_bone_name(bone)
                capsule_id = f"{group_id}:{key}" if spec_index == 0 else f"{group_id}:{key}:{region}"
                if capsule_id in seen:
                    continue
                seen.add(capsule_id)
                a_index = index_of.get(key)
                a_name = names[a_index] if a_index is not None else bone
                next_index = index_of.get(norm_bone_name(chain[k + 1])) if k + 1 < len(chain) else None
                if a_index is None:
                    skipped.append({"id": capsule_id, "a": a_name, "b": a_name, "reason": f"joint {bone} missing"})
                    continue
                owned = body_positions[dominant == a_index]
                if len(owned) < MIN_VERTICES:
                    skipped.append({"id": capsule_id, "a": a_name, "b": a_name,
                                    "reason": f"too few vertices on {bone} ({len(owned)})"})
                    continue
                a = positions[a_index]
                if next_index is not None:
                    b, axis, height = positions[next_index], None, 0.0
                else:
                    previous = index_of.get(norm_bone_name(chain[k - 1])) if k > 0 else None
                    axis = a - positions[previous] if previous is not None else owned.mean(axis=0) - a
                    if float(np.linalg.norm(axis)) < 1e-4:
                        skipped.append({"id": capsule_id, "a": a_name, "b": a_name, "reason": "no bone axis"})
                        continue
                    along = (owned - a) @ (axis / np.linalg.norm(axis))
                    # The tip: the mean of the own vertices reaching farthest along the axis (top TIP_SHARE) — the
                    # apex region, not one stray vertex; the axis is re-aimed at it, so the cap ends there even
                    # where the tissue leans off the first guess.
                    tip = owned[along >= np.quantile(along, 1.0 - TIP_SHARE)].mean(axis=0)
                    height = float(np.linalg.norm(tip - a))
                    if height < 1e-3 or float(along.max()) < 1e-3:
                        skipped.append({"id": capsule_id, "a": a_name, "b": a_name,
                                        "reason": f"no vertices beyond {bone}"})
                        continue
                    axis = (tip - a) / height
                    b = tip
                if float(np.linalg.norm(b - a)) < 1e-4:
                    skipped.append({"id": capsule_id, "a": a_name, "b": a_name, "reason": "degenerate segment"})
                    continue
                distances = _segment_distances(owned, a, b)
                distance = float(np.quantile(distances, quantile))
                radius = (distance * unit + margin) * scales[region]
                surface = (float(np.quantile(distances, max(quantile, SURFACE_QUANTILE))) * unit + margin) * scales[region]
                if axis is None:
                    capsules.append({"id": capsule_id, "a": a_name, "b": names[next_index], "r": round(radius, 4),
                                     "r_surface": round(surface, 4), "region": region})
                else:
                    # The cap ends at the tip pushed out by the scaled margin (at the tip for margin 0).
                    end = a + axis * max(height + (margin * scales[region] - radius) / unit, 0.0)
                    capsules.append({"id": capsule_id, "a": a_name, "b": a_name, "r": round(radius, 4),
                                     "r_surface": round(surface, 4), "region": region,
                                     "b_pos": [round(float(v), 4) for v in end]})


def _figure_vertices(parsed: dict, joint_names: List[str]) -> Tuple[np.ndarray, np.ndarray]:
    """Every vertex of every skinned NON-garment mesh node — the body plus the meshes built onto it (an attached
    part is its own node, which ``glb_mesh.body_arrays`` leaves out) — as ``(positions, dominant joint)``; the
    dominant joint indexes ``joint_names`` (skin 0's list; another skin's joints are matched by name, −1 when
    absent or unweighted). Raw accessor values: bind space, like ``body_arrays``."""
    from app.core import glb_mesh
    from app.core.rig_contract import norm_bone_name
    gltf = parsed["gltf"]
    lookup: Dict[str, int] = {}
    for i, name in enumerate(joint_names):
        lookup.setdefault(norm_bone_name(name), i)
    positions, dominant = [], []
    for node in gltf.get("nodes") or []:
        if "mesh" not in node or "skin" not in node or glb_mesh._is_garment_node(node):
            continue
        skin_names = glb_mesh._skin_joint_names(gltf, node["skin"])
        remap = np.array([lookup.get(norm_bone_name(n), -1) for n in skin_names] + [-1], np.int64)
        for prim in gltf["meshes"][node["mesh"]].get("primitives") or []:
            attributes = prim.get("attributes") or {}
            if not {"POSITION", "JOINTS_0", "WEIGHTS_0"} <= set(attributes):
                continue
            pos = np.asarray(glb_mesh.accessor_array(parsed, attributes["POSITION"]), np.float64)
            n = len(pos)
            joints = glb_mesh._vertex_attr(parsed, prim, "JOINTS_0", n, 4, np.int64)
            weights = glb_mesh._vertex_attr(parsed, prim, "WEIGHTS_0", n, 4, np.float64)
            rows = np.arange(n)
            strongest = weights.argmax(axis=1)
            local = np.clip(joints[rows, strongest], 0, len(skin_names))
            positions.append(pos)
            dominant.append(np.where(weights[rows, strongest] > 0, remap[local], -1))
    if not positions:
        return np.zeros((0, 3)), np.zeros(0, np.int64)
    return np.concatenate(positions), np.concatenate(dominant)


def extension_chains(meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The extension groups of a model that get capsules: ``[{"group", "op", "chains": [[bone, …], …]}]`` in
    group-id order — every group the sidecar's ``extension_rig`` lists as built (status ``applied``) whose op is in
    ``EXTENSION_CAPSULES``, with its chains as the package declares them (``loader.declared_packages`` — the
    sidecar records groups, not bones). A group no loaded package declares has no chains (no capsule)."""
    record = meta.get("extension_rig")
    if not isinstance(record, dict) or record.get("status") != "applied":
        return []
    ops = record.get("group_ops") or {}
    wanted = {str(g): str(ops.get(g)) for g in record.get("groups") or [] if ops.get(g) in EXTENSION_CAPSULES}
    if not wanted:
        return []
    from app.plugins.loader import declared_packages
    declared: Dict[str, List[List[str]]] = {}
    for package in declared_packages():
        for slot in package.body_slots:
            for rig in slot.rigs:
                declared.setdefault(rig.id, [[str(link.get("bone") or "") for link in chain]
                                             for chain in rig.chains])
    return [{"group": g, "op": wanted[g], "chains": declared.get(g, [])} for g in sorted(wanted)]


# --- the stored record ---------------------------------------------------------------------------------------------

def _file_sha256(path: Path) -> str:
    from app.core.base_body import file_sha256
    return file_sha256(path)


def identity(path: Path, meta: Dict[str, Any]) -> Tuple[str, str]:
    """``(source, sha256)`` the record of the model ``path`` must carry (module docstring). An outfit model on
    a MESHED SHAPE (sidecar ``body_id`` an outfit body id, ``base_body.build_outfit_model``) carries the set
    of that body (``source "body"``, ``sha256`` = the body file it copied or painted, ``body_sha256``) — the
    body's own set comes along with its meta."""
    from app.core.base_body import is_outfit_body_signature
    if (meta.get("source") == "base_body" and is_outfit_body_signature(meta.get("body_id"))
            and meta.get("body_sha256")):
        return "body", str(meta["body_sha256"])
    if meta.get("source") == "base_body" and not meta.get("base") and meta.get("base_model_sha256"):
        return "base", str(meta["base_model_sha256"])
    return "own", _file_sha256(path)


def is_current(record: Any, sha256: str, scales: Dict[str, float],
               extension_groups: Optional[List[str]] = None) -> bool:
    """Whether a record's CAPSULES describe the file of identity ``sha256`` at ``scales`` (module docstring) and, given
    ``extension_groups`` (``extension_chains``' group ids, sorted), were built for exactly those groups."""
    return (isinstance(record, dict) and record.get("version") == VERSION and bool(sha256)
            and record.get("sha256") == sha256 and record.get("scales") == scales
            and (extension_groups is None or record.get("extension_groups") == extension_groups))


def channels_current(record: Any, channels_sig: str) -> bool:
    """Whether a record's CHANNELS were resolved from the wanted channels of signature ``channels_sig``
    (``collision_channels.wanted_channels``)."""
    return isinstance(record, dict) and bool(channels_sig) and record.get("channels_sig") == channels_sig


def covered_channel_ids(record: Any) -> List[str]:
    """The ids a record lists in ``channels_skipped`` as covered (``collision_channels.COVERED``), sorted — the
    exposure of the record's last write."""
    from app.core.collision_channels import COVERED
    if not isinstance(record, dict):
        return []
    return sorted(str(s.get("id")) for s in record.get("channels_skipped") or []
                  if isinstance(s, dict) and s.get("reason") == COVERED)


def exposure_current(record: Any, wanted: List[Dict[str, Any]], exposed) -> bool:
    """Whether a record's covered channels are the ones ``exposed`` (``collision_channels.exposure``) covers now.
    A channel the record skipped for another reason (no capsule set, no opening) has no channel either way and is
    left out, so it never keeps the record due."""
    from app.core.collision_channels import COVERED
    if not isinstance(record, dict):
        return False
    other = {str(s.get("id")) for s in record.get("channels_skipped") or []
             if isinstance(s, dict) and s.get("reason") != COVERED}
    return covered_channel_ids(record) == sorted(str(entry["id"]) for entry in wanted
                                                 if not exposed(entry) and str(entry["id"]) not in other)


def record_state(character_name: str, path: Path, meta: Dict[str, Any], *,
                 profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """``{current, channels_current, exposure_current}`` of the stored record of the model ``path`` (sidecar
    ``meta``) — the capsules (``is_current``), the channels (``channels_current``) and their exposure
    (``exposure_current``) separately, for the model overview and the Improvements queue. All False without a
    record. Reads only."""
    from app.core import collision_channels
    profile = collision_channels._profile(character_name, profile)
    record = meta.get("collision")
    current = is_current(record, identity(path, meta)[1], character_scales(character_name, profile=profile),
                         [entry["group"] for entry in extension_chains(meta)])
    wanted, sig = collision_channels.wanted_channels(character_name, path, meta, profile=profile)
    return {"current": current, "channels_current": channels_current(record, sig),
            "exposure_current": exposure_current(record, wanted, collision_channels.exposure(meta))}


def applies(path: Optional[Path], meta: Dict[str, Any]) -> bool:
    """Whether a model gets a capsule set: a humanoid GLB."""
    return (path is not None and path.suffix.lower() == ".glb"
            and (meta.get("rig") or "mixamo") == "mixamo")


def _record(fitted: Dict[str, Any], *, source: str, sha256: str, meta: Dict[str, Any],
            extension_groups: List[str]) -> Dict[str, Any]:
    from app.core.timeutils import utc_now_iso
    record = {**fitted, "source": source, "sha256": sha256, "extension_groups": list(extension_groups),
              "computed_at": utc_now_iso()}
    if source == "base":
        record["base_signature"] = str(meta.get("base_signature") or "")
    return record


def _with_channels(record: Dict[str, Any], data: bytes, wanted: List[Dict[str, Any]], sig: str,
                   exposed) -> Dict[str, Any]:
    """``record`` with its channels resolved on the model bytes ``data`` (``collision_channels.resolve_channels``
    over the record's capsules) and ``channels_sig``. A record with an ``error`` or a file the resolver cannot read
    gets no channels (every wanted one in ``channels_skipped`` with the reason)."""
    from app.core import collision_channels
    channels: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    if record.get("error"):
        skipped = [{"id": str(entry["id"]), "reason": "No capsule set"} for entry in wanted]
    elif wanted:
        try:
            channels, skipped = collision_channels.resolve_channels(data, record.get("capsules") or [], wanted,
                                                                    exposed=exposed)
        except Exception as exc:  # noqa: BLE001 — a model without channels is still a model
            logger.warning("Collision channels failed: %s", exc)
            skipped = [{"id": str(entry["id"]), "reason": str(exc)} for entry in wanted]
    return {**record, "channels": channels, "channels_skipped": skipped, "channels_sig": sig}


def refresh(character_name: str, path: Path, meta: Dict[str, Any], *,
            scales: Optional[Dict[str, float]] = None, force: bool = False, apply_channels: bool = False,
            profile: Optional[Dict[str, Any]] = None) -> bool:
    """Bring ``meta["collision"]`` of the model file ``path`` up to date IN MEMORY (the caller publishes the
    sidecar — the post-rig chain). Returns True when the record changed. Never raises: a failed fit is stored
    as a record with ``error`` and no capsules (so a poll does not refit it), a non-humanoid model drops it.
    Capsules current but ``channels_sig`` changed: unchanged unless ``apply_channels`` (ruling R4; module
    docstring); ``force`` refits everything."""
    if not applies(path, meta):
        return meta.pop("collision", None) is not None
    from app.core import collision_channels
    profile = collision_channels._profile(character_name, profile)
    if scales is None:
        scales = character_scales(character_name, profile=profile)
    source, sha = identity(path, meta)
    wanted, sig = collision_channels.wanted_channels(character_name, path, meta, profile=profile)
    exposed = collision_channels.exposure(meta)
    chains = extension_chains(meta)
    groups = [entry["group"] for entry in chains]
    record = meta.get("collision")
    labelled = isinstance(record, dict) and record.get("source") == source and (
        source != "base" or record.get("base_signature") == meta.get("base_signature"))
    # The extension groups the record's capsules were built for: an inherited (not yet labelled) set keeps, under the
    # base identity, only the groups this model carries (the filter below). A record whose groups differ from the
    # model's — the outfit's extension rig applied after its first pass failed, an override switched a group — is
    # refitted on this file under the same identity: the inherited copy lacks those capsules for good.
    built = record.get("extension_groups") if isinstance(record, dict) else None
    if not labelled and isinstance(built, list) and source == "base":
        built = [g for g in built if g in groups]
    if not force and is_current(record, sha, scales) and built == groups:
        if labelled:
            if channels_current(record, sig) and not exposure_current(record, wanted, exposed):
                # Exposure is identity, never deferred: a covered set that differs from the worn pieces' now is
                # brought in line without ``apply_channels`` — a newly exposed channel is resolved on the file,
                # newly covered ones only move to ``channels_skipped``.
                if any(exposed(entry) for entry in wanted if str(entry["id"]) in covered_channel_ids(record)):
                    try:
                        meta["collision"] = _with_channels(record, path.read_bytes(), wanted, sig, exposed)
                        return True
                    except OSError as exc:
                        logger.warning("Collision channels of %s (%s) not re-exposed: %s", character_name,
                                       path.name, exc)
                channels, skipped = collision_channels.filter_exposed(record, wanted, exposed)
                meta["collision"] = {**record, "channels": channels, "channels_skipped": skipped}
                return True
            if channels_current(record, sig) or not apply_channels:
                return False
            try:
                data = path.read_bytes()
            except OSError as exc:
                logger.warning("Collision channels of %s (%s) not applied: %s", character_name, path.name, exc)
                return False
            meta["collision"] = _with_channels(record, data, wanted, sig, exposed)
            return True
        # The base body's record copied with the base meta: the same set, labelled as inherited — without the
        # capsules of extension groups this model does not carry built (Ruling A49: the base shows the part an
        # outfit covering the slot leaves out, so its bones are not in the outfit's file) and without the channels
        # THIS model's worn pieces cover (exposure is identity, never deferred).
        relabelled = {k: v for k, v in record.items() if k != "base_signature"}
        relabelled["source"] = source
        relabelled["extension_groups"] = groups
        if source == "base":
            relabelled["base_signature"] = str(meta.get("base_signature") or "")
            carried = set(groups)
            relabelled["capsules"] = [c for c in record.get("capsules") or []
                                      if ":" not in str(c.get("id") or "")
                                      or str(c.get("id")).split(":", 1)[0] in carried]
        resolved = False
        if apply_channels and not channels_current(record, sig):
            try:
                relabelled = _with_channels(relabelled, path.read_bytes(), wanted, sig, exposed)
                resolved = True
            except OSError as exc:
                logger.warning("Collision channels of %s (%s) not applied: %s", character_name, path.name, exc)
        if not resolved:
            # The inherited channels (their sig kept: a changed one stays due until applied), re-filtered.
            relabelled["channels"], relabelled["channels_skipped"] = collision_channels.filter_exposed(
                relabelled, wanted, exposed)
        meta["collision"] = relabelled
        return True
    try:
        data = path.read_bytes()
        fitted = fit_capsules(data, scales=scales, extension=chains)
    except Exception as exc:  # noqa: BLE001 — a model without capsules is still a model
        logger.warning("Collision capsules of %s (%s) failed: %s", character_name, path.name, exc)
        data = b""
        fitted = {"version": VERSION, "capsules": [], "skipped": [], "scales": scales, "error": str(exc)}
    meta["collision"] = _with_channels(_record(fitted, source=source, sha256=sha, meta=meta, extension_groups=groups),
                                       data, wanted, sig, exposed)
    return True


def ensure_path(character_name: str, path: Optional[Path], *, scales: Optional[Dict[str, float]] = None,
                force: bool = False, apply_channels: bool = False) -> Optional[Dict[str, Any]]:
    """The current capsule record of the stored model file ``path`` — computed and written into its sidecar
    when missing or stale (``force``: always). A record whose capsules are current but whose channels are not is
    returned UNCHANGED unless ``apply_channels`` (``refresh``). None for a model that gets none (``applies``) or one
    replaced while it was being fitted (the next call fits the new file)."""
    from app.core.keyed_lock import keyed_lock
    from app.core.model3d import _publish_sidecar, _read_sidecar
    if path is None or not path.is_file():
        return None
    meta = _read_sidecar(path)
    if not applies(path, meta):
        return None
    from app.core.collision_channels import _profile
    profile = _profile(character_name, None)
    if scales is None:
        scales = character_scales(character_name, profile=profile)
    before = meta.get("collision")
    sha_before = _file_sha256(path)
    if not refresh(character_name, path, meta, scales=scales, force=force, apply_channels=apply_channels,
                   profile=profile):
        return before
    record = meta["collision"]
    with keyed_lock("model3d_publication", str(path.parent)):
        if _file_sha256(path) != sha_before:
            return None
        current = _read_sidecar(path)
        if identity(path, current) != (record["source"], record["sha256"]):
            return None
        current["collision"] = record
        # The set is no assembly input: a garment assembly current before this write stays current.
        from app.core.garment_assembly import bare_revision, carry_sidecar_keys
        before_revision = bare_revision(path)
        _publish_sidecar(path, current)
        carry_sidecar_keys(path, before_revision, {"collision": record})
    logger.info("Collision capsules %s (%s): %d capsules, %d skipped, %d channels, source %s", character_name,
                path.name, len(record.get("capsules") or []), len(record.get("skipped") or []),
                len(record.get("channels") or []), record["source"])
    return record


def ensure(character_name: str, signature: str, *, force: bool = False,
           apply_channels: bool = False) -> Optional[Dict[str, Any]]:
    """``ensure_path`` for the stored full-tier model ``model3d/<signature>.glb`` of a character."""
    from app.core.face_retexture import safe_signature
    from app.core.model3d import get_model3d_dir
    signature = safe_signature(signature)
    return ensure_path(character_name, get_model3d_dir(character_name) / f"{signature}.glb", force=force,
                       apply_channels=apply_channels)


def _character_models(character_name: str) -> List[Path]:
    """Every stored full-tier model of the character (``model3d/*.glb``; retired state forks, the distance tier and
    the covered variant carry no set), the CURRENT base model first — it owns the set its outfits inherit."""
    from app.core.model3d import _current_base, get_model3d_dir
    from app.core.model_refs import is_state_fork
    current = _current_base(character_name)
    directory = get_model3d_dir(character_name)
    return sorted((path for path in directory.glob("*.glb") if not is_state_fork(path.stem)),
                  key=lambda path: (not current or path.stem != current[0], path.stem))


def recompute_character(character_name: str, *, apply_channels: bool = False) -> Dict[str, Any]:
    """After a region-scale change (``model3d_opts.collision_scales``): bring the capsule set of every stored
    full-tier model of the character (``_character_models``) up to date with the character's scales. On the
    base-body pipeline the CURRENT base model goes first — it owns the set — then every outfit model, whose inherited
    set is refitted under the base identity (``refresh``: body nodes only = the base body it was built on). Every
    refit resolves the channels too; ``apply_channels`` also applies changed channels on a current set. Only the
    sidecar key ``collision`` is written; the model files, renders and every other sidecar key stay as they are.

    Returns ``{"scales": {...}, "models": {signature: {"ok", "count", "skipped", "channels", "source"} | {"ok",
    "error"}}}``; a model that gets no set (not a humanoid GLB) reports ``{"ok": True, "count": 0, "none": True}``."""
    scales = character_scales(character_name)
    models: Dict[str, Any] = {}
    for path in _character_models(character_name):
        try:
            record = ensure_path(character_name, path, scales=scales, apply_channels=apply_channels)
        except Exception as exc:  # noqa: BLE001 — one unreadable model does not stop the others
            logger.warning("Collision capsules of %s (%s) not recomputed: %s", character_name, path.name, exc)
            models[path.stem] = {"ok": False, "error": str(exc)}
            continue
        if record is None:
            models[path.stem] = {"ok": True, "count": 0, "none": True}
        elif record.get("error"):
            models[path.stem] = {"ok": False, "error": str(record["error"])}
        else:
            models[path.stem] = {"ok": True, "count": len(record.get("capsules") or []),
                                 "skipped": len(record.get("skipped") or []),
                                 "channels": len(record.get("channels") or []), "source": record.get("source")}
    return {"scales": scales, "models": models}


def channels_due(character_name: str) -> bool:
    """Whether a stored model of the character carries a record whose channels are not current
    (``channels_current``) — after a Channels save, what the explicit recompute then applies. Reads only."""
    from app.core import collision_channels
    from app.core.model3d import _read_sidecar
    profile = collision_channels._profile(character_name, None)
    for path in _character_models(character_name):
        try:
            meta = _read_sidecar(path)
            record = meta.get("collision")
            if not applies(path, meta) or not isinstance(record, dict) or record.get("error"):
                continue
            _wanted, sig = collision_channels.wanted_channels(character_name, path, meta, profile=profile)
        except Exception as exc:  # noqa: BLE001 — one unreadable model does not decide the answer
            logger.warning("Collision channels of %s (%s) not read: %s", character_name, path.name, exc)
            continue
        if not channels_current(record, sig):
            return True
    return False


def summary(record: Any) -> Dict[str, Any]:
    """Display numbers of a record: ``{count, skipped, channels, radii: {region: [min, max] cm}}``."""
    if not isinstance(record, dict):
        return {}
    radii: Dict[str, List[float]] = {}
    for capsule in record.get("capsules") or []:
        r = float(capsule.get("r") or 0) * 100
        low, high = radii.get(capsule.get("region"), [r, r])
        radii[capsule.get("region")] = [min(low, r), max(high, r)]
    return {"count": len(record.get("capsules") or []), "skipped": len(record.get("skipped") or []),
            "channels": len(record.get("channels") or []),
            "radii": {k: [round(v[0], 1), round(v[1], 1)] for k, v in radii.items()}}


def bind_joints(rigged_glb: bytes) -> Tuple[List[str], Dict[str, int], np.ndarray]:
    """The bind skeleton of a rigged GLB: ``(names, index_of, positions)`` — the joint names as in the model (skin 0),
    the first index per ``norm_bone_name`` key, and each joint's bind position (the inverse of its inverse bind
    matrix), in the space of the body's POSITION accessor. ValueError for a file without a skin."""
    from app.core import glb_mesh
    from app.core.rig_contract import norm_bone_name
    parsed = glb_mesh._parse(rigged_glb, "Model")
    gltf = parsed["gltf"]
    skins, nodes = gltf.get("skins") or [], gltf.get("nodes") or []
    if not skins or "inverseBindMatrices" not in skins[0]:
        raise ValueError("The model has no skin with inverse bind matrices")
    joints = skins[0].get("joints") or []
    ibm = _matrices(parsed, skins[0]["inverseBindMatrices"])
    if len(ibm) != len(joints) or not joints:
        raise ValueError("The skin's inverse bind matrices do not match its joints")
    names = [str(nodes[joint].get("name") or "") for joint in joints]
    index_of: Dict[str, int] = {}
    for i, name in enumerate(names):
        index_of.setdefault(norm_bone_name(name), i)
    return names, index_of, np.linalg.inv(ibm)[:, :3, 3]


def capsule_segment(capsule: Dict[str, Any], index_of: Dict[str, int],
                    positions: np.ndarray) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """A capsule's segment in the bind pose (the ENDPOINT RULE at rest): an endpoint without ``a_pos`` / ``b_pos`` is
    its joint's bind position, one with a position is that position as given. None when the file lacks a joint."""
    from app.core.rig_contract import norm_bone_name
    ends = []
    for end in ("a", "b"):
        index = index_of.get(norm_bone_name(str(capsule.get(end) or "")))
        if index is None:
            return None
        given = capsule.get(f"{end}_pos")
        ends.append(np.asarray([float(v) for v in given], np.float64)
                    if isinstance(given, (list, tuple)) and len(given) == 3 else positions[index])
    return ends[0], ends[1]


def bind_pose_capsules(rigged_glb: bytes, record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A stored set in the BIND POSE of its model (the admin viewer's partner probe, "Another character"):
    ``[{id, region, a: [x, y, z], b: [x, y, z], r}]`` in payload order, in the space of the body's POSITION accessor
    (``capsule_segment``; a joint position is rounded to 0.01 mm, a given position is passed as given). A capsule
    whose joint the file lacks is left out, as ``bindCollision`` leaves it out. Pure; ValueError for a file without a
    skin."""
    _names, index_of, positions = bind_joints(rigged_glb)
    out: List[Dict[str, Any]] = []
    for capsule in (record or {}).get("capsules") or []:
        segment = capsule_segment(capsule, index_of, positions)
        if segment is None or not float(capsule.get("r") or 0) > 0:
            continue
        a, b = ([float(v) for v in capsule[f"{end}_pos"]]
                if isinstance(capsule.get(f"{end}_pos"), (list, tuple)) and len(capsule[f"{end}_pos"]) == 3
                else [round(float(v), 5) for v in point] for end, point in zip(("a", "b"), segment))
        out.append({"id": str(capsule.get("id") or ""), "region": str(capsule.get("region") or ""),
                    "a": a, "b": b, "r": float(capsule["r"])})
    return out
