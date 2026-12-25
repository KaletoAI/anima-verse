"""Shared 3D assets — animation clips + surface textures.

Reading is public, editing is not: everything a client plays is served
unauthenticated, while the import sources, the two library edit routes
(``DELETE`` / ``PATCH /assets/animation-clips/{library}/{rel}``, and
``POST …/orient``, which turns a clip in the file) are admin-only.

Clips live in ``shared/models/clips`` (see the README there for the hard file
requirements: Mixamo FBX "Without Skin", one rig source, 52-bone rig). They
belong to the RIG, not to a character or a world, so every client — the
Game-Admin 3D preview and the external 3D map client — reads them from here.
Surface textures (AV3D-13) are the second asset family: tileable ground
materials in ``shared/surface_textures``, managed via /world/surface-textures,
served here because the 3D client consumes them exactly like the clip library.
They are shared across worlds for the same reason the clips are — a ground
material belongs to no single world (E5 Task 4).

``kind`` (idle / walk / run / sit / dance / wave / …) is derived from the file
name, ``set`` from the subdirectory the clip lies in; both vocabularies are
OPEN — no list exists in the code, a new kind is just a new file and a new set
just a new directory. Clips are served with an ETag and ``no-cache``, i.e.
stored but revalidated — they are rewritten in place by
``scripts/repair_clip_roll.py`` and by the orient route, so a long ``max-age``
would hide the change for a day.

On top of the two libraries sits the CMU TRIAL archive (``clip_catalog``):
``/assets/clip-catalog`` hands out the measured catalog of the whole database
plus the reviewer's own state, ``/assets/animation-clips/trial/{rel}`` serves a
converted take for preview, and ``/assets/clip-catalog/{take}/import`` turns
one into a real clip of the free library. Those three are ADMIN-only and none
of them touches the listing above — a trial clip is review material, not game
content.

The second import source is the INBOX (``fbx_import``): foreign FBX files an
admin drops into ``shared/models/clips-inbox`` or uploads through
``/assets/clips-inbox/upload``. ``GET /assets/clips-inbox`` lists them with the
skeleton probe, ``POST /assets/clips-inbox/import`` retargets one (or a pair)
onto the library rig. Same rule as the trial archive: the inbox is no library,
and it is admin-only.
"""
import mimetypes
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from app.blender import runner as blender_runner
from app.core import clip_catalog, clip_pack, fbx_import
from app.core.animation_clips import (CLIP_EXTS, CLIP_ROLES, ClipExists,
                                      ClipLibraryError, ClipNotFound,
                                      alt_entries, clip_alts, clip_entries, clip_meta,
                                      clip_role_gender, clip_view, delete_clip,
                                      annotated_transitions, client_transition_rules,
                                      orient_clip, pair_kinds, pose_rule_groups, client_pose_rules,
                                      rename_clip, role_counts,
                                      library_revision, save_transitions,
                                      set_clip_height_offsets, set_clip_loop,
                                      set_clip_loop_count, valid_loop_count,
                                      set_clip_channel_profile, valid_channel_profile,
                                      set_clip_role_gender, validate_height_offsets)
from app.core.movement import movement_pose_kinds
from app.core.auth_dependency import require_admin
from app.core.cmu_import import ClipImportError, validate_root_motion
from app.core.http_files import etag_file_response, glb_file_response, snapshot_response
from app.core.log import get_logger
from app.core.paths import (get_animation_clips_dir, get_licensed_clips_dir,
                            get_rig_file)

logger = get_logger(__name__)

router = APIRouter(prefix="/assets", tags=["assets"])


@router.get("/contact-anchors")
def get_contact_anchors(_: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """The declared contact anchors of the loaded packages (``collision_channels.declared_contact_anchors``): where
    the attached part and the channels sit on the skeleton alone — the opening a renderer without built channels
    samples a pair loop against (packages/scene-render/src/pairHeight.ts). No renderer reads it yet (the native
    client's loop sampler is not built); admin-only until one does."""
    from app.core.collision_channels import declared_contact_anchors
    return declared_contact_anchors()


@router.get("/animation-sets")
def list_animation_sets() -> Dict[str, Any]:
    """The names of the clip sets alone: ``{"sets": [...]}``, as in the clip listing."""
    from app.core.animation_sets import available_sets
    return {"sets": available_sets()}


@router.get("/animation-clips")
def list_animation_clips() -> Dict[str, Any]:
    """Lists the shared animation clips.

    Per clip: ``kind`` (the activity category), ``role`` (``a``/``b`` for the
    half of a pair clip, empty for a solo clip), ``set`` (the figure it was
    made for — empty = the neutral figure), plus name/url/size. ``kinds`` and
    ``sets`` list the vocabularies actually present; both are OPEN — a new one
    is just a new file or directory, nothing is hardcoded. ``pairs`` maps every
    complete pair kind to its sidecar (duration, fps, anchor geometry) — the
    data a client needs to play both halves at one anchor (§ A8a).
    ``alt_clips`` are the ALT halves of pairs and groups (G6), each a clip
    view plus ``alt`` — a client indexes one as ``<kind>__<role>~<alt>``, the
    name an interaction's ``alt`` asks for; ``pairs``/``groups`` name them per
    role in ``alts``. They are not in ``clips``: no other reader sees them.

    For the library view every clip also carries what its sidecar knows —
    ``duration_s`` / ``fps`` / ``frames`` (``null`` without a sidecar),
    ``loop``, ``origin`` (``cmu`` / a generator / ``studio`` / the skeleton family /
    ``unknown``), ``height_offsets_cm`` (absolute ground/seat/lie corrections
    for a 1.70 m figure; empty without corrections) and ``has_sidecar`` —
    plus ``library`` (= ``source``) and ``rel``, the
    library-relative ``[<set>/]<file>`` the edit routes address it by.

    ``pack`` is ``{url, size}`` of one file with every clip of ``clips`` and
    ``alt_clips``, for a client that has none of them.

    A set clip's ``url`` carries its directory segment. Clients take the URL
    from this listing opaquely — they never build it from name + set.

    ``movement_poses`` maps fixed poses to played and shipped clip kinds;
    ``pose_groups`` maps every pose key to its place group (stand/seat/ground/
    lie), which with the RUNTIME pose rules in ``pose_rules``
    (``effective_transitions``; ``transitions`` is the editor's full table,
    unavailable world bridges included) lets a client resolve entry and exit
    bridges exactly like ``resolve_pose_transition``.
    """
    clips = [clip_view(entry) for entry in clip_entries()]
    from app.core.animation_sets import available_sets
    pairs = {}
    for kind in pair_kinds():
        meta = clip_meta(kind) or {}
        pairs[kind] = {
            "duration_s": meta.get("duration_s"),
            "fps": meta.get("fps"),
            "frames": meta.get("frames"),
            "geometry": meta.get("geometry") or {},
            # Which gender plays which half ({} = the initiator plays A).
            "role_gender": clip_role_gender(meta),
            "alts": clip_alts(kind),
        }
    # Group clips (three to five roles, plan-gruppen-animationen.md): the
    # same facts plus how many roles play.
    groups = {}
    for kind, n in role_counts().items():
        if n < 3:
            continue
        meta = clip_meta(kind) or {}
        groups[kind] = {
            "roles": list(CLIP_ROLES[:n]),
            "duration_s": meta.get("duration_s"),
            "fps": meta.get("fps"),
            "frames": meta.get("frames"),
            "geometry": meta.get("geometry") or {},
            "role_gender": clip_role_gender(meta),
            "alts": clip_alts(kind),
        }
    alt_clips = [clip_view(e) | {"alt": e["alt"]} for e in alt_entries()]
    return {"clips": clips, "revision": library_revision(),
            # Every clip above and below in one file (core/clip_pack.py), None without clips.
            "pack": clip_pack.pack_view(),
            "alt_clips": alt_clips,
            "kinds": sorted({c["kind"] for c in clips}),
            "pair_kinds": sorted(pairs),
            "pairs": pairs,
            "groups": groups,
            # Sets that HAVE clips …
            "clip_sets": sorted({c["set"] for c in clips if c["set"]}),
            # … and everything selectable on a character: the base sets
            # (female/male/animal, which follow from gender + the humanoid
            # feature) plus any further set found in the files.
            "sets": available_sets(),
            "movement_poses": movement_pose_kinds(),
            # The clip that has to play BETWEEN two clips — an exit ("stand up
            # before walking"), an enter, or the pair of exactly two states.
            "transitions": annotated_transitions(),
            # The pose rules the server resolves on (effective_transitions:
            # an unavailable world bridge falls back to the shared rule) and
            # pose key -> its place group (stand/seat/ground/lie): together the
            # whole input of ``resolve_pose_transition`` (the native client's
            # PoseTransitions).
            "pose_rules": client_pose_rules(),
            "pose_groups": pose_rule_groups(),
            "transition_clips": client_transition_rules()}


# ── Editing the libraries (the Poses tab's "Library" view) ───────────────
#
# Both routes address a clip as ``{library}/{rel}`` — the library it lives in
# plus its library-relative ``[<set>/]<file>``, exactly the ``library`` /
# ``rel`` pair of the listing. They are ADMIN-only (same gate as the inbox)
# and they are thin: every rule lives in ``animation_clips``, so the smoke
# check can exercise it without HTTP.

def _clip_edit_error(e: ClipLibraryError) -> HTTPException:
    """The one mapping of the core's errors onto status codes."""
    if isinstance(e, ClipNotFound):
        return HTTPException(status_code=404, detail=str(e))
    if isinstance(e, ClipExists):
        return HTTPException(status_code=409, detail=str(e))
    return HTTPException(status_code=400, detail=str(e))


@router.delete("/animation-clips/{library}/{rel:path}")
def delete_animation_clip(library: str, rel: str,
                          _: Dict[str, Any] = Depends(require_admin)
                          ) -> Dict[str, Any]:
    """Deletes one clip — both halves when it is a pair, and the ``<kind>.json``
    sidecar once no file of that kind is left beside it."""
    try:
        return delete_clip(library, rel)
    except ClipLibraryError as e:
        raise _clip_edit_error(e)


@router.patch("/animation-clips/{library}/{rel:path}")
async def patch_animation_clip(library: str, rel: str, request: Request,
                               _: Dict[str, Any] = Depends(require_admin)
                               ) -> Dict[str, Any]:
    """Renames or moves a clip and/or edits its playback metadata.

    Body ``{kind?, set?, library?, loop?, loop_count?, role_gender?,
    height_offsets_cm?, contact_target?, bend_limits?, root_angle?, align_range_cm?, align_turn_deg?, align_applied?,
    align_status?, pair_pivot_cm?, channel_profile?, overwrite?}``, at least one edit field.
    ``align_turn_deg`` (owner decision 2026-11-23) is how far Auto-align may turn the moved role (tilt, roll and yaw,
    each 0..180 degrees from the base arrangement), ``null`` = the default. ``align_status`` is the clip's alignment
    status ``{relations?: {key: {state, reason?, depth_mm?, axis_mm?, root_mm?, support_mm?, mover?, turn_deg?} |
    null}, done?: bool}`` (``set_clip_align_status``; the named relations are replaced, ``done`` is the "manual: done"
    tick), ``null`` = cleared.
    ``channel_profile`` (pair scene) is the clip's measured channel profile ``{channel: {share_max: 0..1,
    reaches_per_cycle: 0..99}}`` the readout estimate reads, stored in the ``<kind>.json``; ``null`` / ``{}`` = none
    (a 400 for anything else).
    ``bend_limits`` (Ruling A145) is how far the attached part may bend toward its
    target per state, ``{raised: {total_deg}, resting: {total_deg}}`` (partial =
    completed from the inherited value), ``null`` = inherit.
    ``root_angle`` (Ruling A158) is the attached part's direct root angle ``{pitch_deg: −60..60,
    yaw_deg: −30..30}`` (pitch + = up toward the belly, yaw + = the figure's right); ``null`` / 0 = none. The clip's finales follow.
    ``align_range_cm`` (Ruling A212) is how far Auto-align may move the part's role forward/back and
    up/down around the base arrangement (1..40 cm), ``null`` = none of its own: Auto-align widens 8 → 15 → 25 → 40 cm
    while its result ends on the limit; an own value is the widest step. ``align_applied`` (A212) is what
    "Also align end clips" has applied so far ``{role_shift_cm: {role: [3]}, role_turn_deg: {role: [3]}}``,
    ``null`` = none.
    ``pair_pivot_cm`` (owner decision 2026-11-20, § A8a) is the clip's contact pivot ``[side, forward]`` cm of the clip
    frame (each within ±300) that real figure heights are scaled about, ``null`` = the clip frame's origin. The clip's finales follow.
    ``contact_target`` (Ruling A139) is the clip's contact relations
    ``[{part, at, target}]`` (target ``channel`` / ``mouth`` / ``hand_left`` /
    ``hand_right`` / ``none``; a bare word = B → A), ``null`` = inherit the package
    default (stored in the ``<kind>.json``). ``height_offsets_cm`` is a partial
    map of ground/seat/lie to finite numbers from -50 to 50 cm; zero removes
    only that surface. Corrections are absolute for a 1.70 m figure, shared
    by pair halves and applied by the renderer, never baked into the clip.
    ``role_gender`` is ``{"a": "male", "b": "female"}`` (or reversed; a group
    names every role) or ``null`` to clear it — pair/group clips only, stored in the ``<kind>.json``
    like ``loop`` (§ A8a). ``set: ""``
    moves the clip to the neutral root — the ONE empty value with a meaning;
    ``library: ""`` is a bad request, not a silent no-op. ``loop`` is the
    admin's "repeat this clip / hold its last frame" and is written into the
    ``<kind>.json`` beside the clip, so it holds for both halves of a pair and
    every variant of the kind in that set. ``loop_count`` beside it is how
    many cycles a looped clip plays before it holds its last frame — an
    integer 1..99, ``null`` = endless (a 400 for anything else).
    ``overwrite`` is the answer to the
    409 a taken name earns: the file at the target is replaced instead of the
    move being refused. The answer carries the touched clips in the shape of
    the listing.
    """
    import asyncio
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="invalid JSON body")
    # The writers take the clip-library lock, which an import holds for its
    # whole Blender run: waiting for it must not stall the event loop.
    return await asyncio.to_thread(_patch_animation_clip_sync, library, rel, body)


def _patch_animation_clip_sync(library: str, rel: str, body: Any) -> Dict[str, Any]:
    """The blocking body of ``patch_animation_clip`` — runs in the
    threadpool."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="object expected")
    if not any(k in body for k in
               ("kind", "set", "library", "loop", "loop_count", "role_gender",
                "height_offsets_cm", "contact_target", "bend_limits", "root_angle", "align_range_cm", "align_turn_deg",
                "align_applied", "align_status", "pair_pivot_cm", "channel_profile")):
        raise HTTPException(
            status_code=400,
            detail="one of kind, set, library, loop, loop_count, role_gender, "
                   "height_offsets_cm, contact_target, bend_limits, root_angle, align_range_cm, align_turn_deg, "
                   "align_applied, align_status, pair_pivot_cm, channel_profile is required")
    if "role_gender" in body and not (body["role_gender"] is None
                                      or isinstance(body["role_gender"], dict)):
        raise HTTPException(status_code=400,
                            detail="role_gender must be an object {a, b, …} or null")
    if "library" in body and not str(body["library"] or "").strip():
        raise HTTPException(status_code=400,
                            detail="library must be 'free' or 'licensed'")
    if "loop" in body and not isinstance(body["loop"], bool):
        raise HTTPException(status_code=400, detail="loop must be true or false")
    if "loop_count" in body:
        try:
            valid_loop_count(body["loop_count"])
        except ClipLibraryError as error:
            raise HTTPException(status_code=400, detail=str(error))
    if "channel_profile" in body:
        try:
            valid_channel_profile(body["channel_profile"])
        except ClipLibraryError as error:
            raise HTTPException(status_code=400, detail=str(error))
    if "overwrite" in body and not isinstance(body["overwrite"], bool):
        raise HTTPException(status_code=400,
                            detail="overwrite must be true or false")
    if "height_offsets_cm" in body:
        try:
            body["height_offsets_cm"] = validate_height_offsets(body["height_offsets_cm"])
        except ClipLibraryError as error:
            raise _clip_edit_error(error)
    try:
        clips: List[Dict[str, Any]] = []
        if any(k in body for k in ("kind", "set", "library")):
            clips = rename_clip(library, rel,
                                kind=body["kind"] if "kind" in body else None,
                                cset=body["set"] if "set" in body else None,
                                to_library=body["library"] if "library" in body
                                else None,
                                overwrite=bool(body.get("overwrite")))
            # Only a move changes the addressed identity. Kind-wide metadata
            # writers return siblings too; their first result is not our target.
            if clips:
                library = str(clips[0].get("library") or library)
                rel = str(clips[0].get("rel") or rel)
        if "loop" in body:
            clips = set_clip_loop(library, rel, bool(body["loop"]))
        if "loop_count" in body:
            clips = set_clip_loop_count(library, rel, body["loop_count"])
        if "role_gender" in body:
            clips = set_clip_role_gender(library, rel, body["role_gender"])
        if "height_offsets_cm" in body:
            clips = set_clip_height_offsets(library, rel, body["height_offsets_cm"])
        if "contact_target" in body:
            from app.core.animation_clips import set_clip_contact_target
            clips = set_clip_contact_target(library, rel, body["contact_target"])
        if "bend_limits" in body:
            from app.core.animation_clips import set_clip_bend_limits
            clips = set_clip_bend_limits(library, rel, body["bend_limits"])
        if "align_applied" in body:
            from app.core.animation_clips import set_clip_align_applied
            clips = set_clip_align_applied(library, rel, body["align_applied"])
        if "align_range_cm" in body:
            from app.core.animation_clips import set_clip_align_range
            clips = set_clip_align_range(library, rel, body["align_range_cm"])
        if "align_turn_deg" in body:
            from app.core.animation_clips import set_clip_align_turn
            clips = set_clip_align_turn(library, rel, body["align_turn_deg"])
        if "align_status" in body:
            from app.core.animation_clips import set_clip_align_status
            clips = set_clip_align_status(library, rel, body["align_status"])
        if "root_angle" in body:
            from app.core.animation_clips import set_clip_root_angle
            clips = set_clip_root_angle(library, rel, body["root_angle"])
        if "pair_pivot_cm" in body:
            from app.core.animation_clips import set_clip_pair_pivot
            clips = set_clip_pair_pivot(library, rel, body["pair_pivot_cm"])
        if "channel_profile" in body:
            clips = set_clip_channel_profile(library, rel, body["channel_profile"])
    except ClipLibraryError as e:
        raise _clip_edit_error(e)
    return {"clips": clips}


@router.post("/animation-clips/{library}/{rel:path}/orient")
async def post_animation_clip_orient(library: str, rel: str, request: Request,
                                     _: Dict[str, Any] = Depends(require_admin)
                                     ) -> Dict[str, Any]:
    """Turns an already imported clip — the import's orientation dial,
    applied to the FILE.

    Body ``{yaw_deg?, tilt_deg?, roll_deg?, role_shift_cm?, shift_cm?, role_turn_deg?}``,
    at least
    one of them non-zero: the rigid rotation ``Ry(yaw) · Rx(tilt) · Rz(roll)``
    about the origin of the clip frame on the floor. ``role_shift_cm`` is
    ``{role: [side, up, forward]}`` centimetres (clip frame, −100..100) for a
    PAIR or a GROUP — every named role moves before the turn, with its alt
    halves (``orient_clip``); a solo clip answers 400. The former
    ``partner_shift_cm`` is refused (a pair's B shift is ``role_shift_cm.b``). Surface heights use the PATCH route's
    ``height_offsets_cm`` instead. ``shift_cm`` is the renderer-only cumulative
    [side, forward] correction in cm (-200..200 per edit), shared by both halves.
    ``role_turn_deg`` (owner decision 2026-11-23) is the renderer-only cumulative turn of the roles of a pair or a
    group, ``{role: [tilt, roll, yaw]}`` degrees (-180..180 per edit), turned about each role's bind hips at
    placement (yaw first); the former ``partner_turn_deg`` / ``partner_yaw_deg`` are refused (B's turn is
    ``role_turn_deg.b``). Shift-only and turn-only edits do
    not require Blender. Both halves of a pair are turned in ONE
    Blender run, the sidecar's angles add up and a
    pair's root geometry is re-measured on the written file. Needs Blender
    (503 when the host has none), answers the touched clips plus the run time.
    The clip's finale clips get the same edit (``orient_clip``'s
    ``with_finales``) and are among the touched clips.

    ``checked`` ``{prop, place, dyaw, dpos}`` (Ruling A110 D3) is the place
    check of the Library preview with every figure green: stored as the
    sidecar's ``orientation.checked`` (with ``at``) by this edit, alone when
    every dial is 0; a check that is not green is a 400. Every bake without
    it clears the old one.
    """
    import asyncio
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="invalid JSON body")
    # Blender (its availability probe included) and the clip-library lock
    # run in the threadpool, never on the event loop.
    return await asyncio.to_thread(_post_animation_clip_orient_sync, library, rel, body)


def _post_animation_clip_orient_sync(library: str, rel: str, body: Any) -> Dict[str, Any]:
    """The blocking body of ``post_animation_clip_orient`` — runs in the
    threadpool."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="object expected")
    if "height_cm" in body:
        raise HTTPException(
            status_code=400,
            detail="height_cm is not an orientation; PATCH height_offsets_cm for ground, seat or lie")
    dials: Dict[str, float] = {}
    for field in ("yaw_deg", "tilt_deg", "roll_deg"):
        raw = body.get(field, 0)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise HTTPException(status_code=400, detail=f"{field} must be a number")
        dials[field] = float(raw)
    if "partner_shift_cm" in body:
        raise HTTPException(status_code=400,
                            detail="partner_shift_cm is gone: a pair moves its roles with role_shift_cm {a|b: [side, up, forward]}")
    role_shift = body.get("role_shift_cm")
    if role_shift is not None:
        if (not isinstance(role_shift, dict) or any(
                not isinstance(v, list) or len(v) != 3
                or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in v)
                for v in role_shift.values())):
            raise HTTPException(status_code=400,
                                detail="role_shift_cm must be {role: [side, up, forward] numbers}")
        role_shift = {str(r): [float(x) for x in v] for r, v in role_shift.items()}
    role_moves = [x for v in (role_shift or {}).values() for x in v]
    if "partner_turn_deg" in body or "partner_yaw_deg" in body:
        raise HTTPException(status_code=400,
                            detail="partner_turn_deg / partner_yaw_deg are gone: every role turns with "
                                   "role_turn_deg {a..e: [tilt, roll, yaw]}")
    from app.core.animation_clips import validate_clip_shift, validate_role_turn
    try:
        horizontal = validate_clip_shift(body.get("shift_cm"))
        turns = validate_role_turn(body.get("role_turn_deg"))
        turn = [x for v in turns.values() for x in v]
    except ClipLibraryError as e:
        raise _clip_edit_error(e)
    checked = None
    if body.get("checked") is not None:
        from app.core.animation_clips import mark_clip_checked, validate_orientation_check
        try:
            checked = validate_orientation_check(body["checked"])
        except ClipLibraryError as e:
            raise _clip_edit_error(e)
        if not any(abs(v) > 1e-9 for v in (*dials.values(), *role_moves, *horizontal, *turn)):
            # Nothing to bake: the admin saved a place check that already reads green.
            try:
                return {"clips": mark_clip_checked(library, rel, checked), "seconds": 0}
            except ClipLibraryError as e:
                raise _clip_edit_error(e)
    if not any(abs(v) > 1e-9 for v in (*dials.values(), *role_moves, *horizontal, *turn)):
        raise HTTPException(
            status_code=400,
            detail="one of yaw_deg, tilt_deg, roll_deg, role_shift_cm, shift_cm, role_turn_deg "
                   "must be non-zero")
    if any(abs(v) > 1e-9 for v in (*dials.values(), *role_moves)) and not blender_runner.is_available():
        raise HTTPException(status_code=503,
                            detail="Blender is not available on this server")
    started = time.monotonic()
    try:
        clips = orient_clip(library, rel, **dials,
                            role_shift_cm=role_shift, shift_cm=horizontal, role_turn_deg=turns or None,
                            checked=checked)
    except ClipLibraryError as e:
        raise _clip_edit_error(e)
    return {"clips": clips, "seconds": round(time.monotonic() - started, 2)}


@router.put("/animation-clips/transitions")
async def put_clip_transitions(request: Request,
                               _: Dict[str, Any] = Depends(require_admin)
                               ) -> Dict[str, Any]:
    """Sets pose transition rules — which bridge clip plays between two poses.

    Body ``{transitions: [{from, to, kind, accel, store}]}`` (a bare list is accepted too),
    and it replaces the WHOLE list: the rules are few and the editor shows all
    of them. ``"*"`` on the ``to`` side is an exit clip ("stand up, whatever
    comes next"), on the ``from`` side an enter clip; both sides at once is
    refused. ``kind`` must exist as a solo clip (400 otherwise). Answers the
    stored list, in the shape the listing carries under ``transitions``.
    """
    import asyncio
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="invalid JSON body")
    return await asyncio.to_thread(_put_clip_transitions_sync, body)


def _put_clip_transitions_sync(body: Any) -> Dict[str, Any]:
    """The blocking body of ``put_clip_transitions`` — runs in the threadpool
    (``save_transitions`` waits for the clip-library lock)."""
    rules = body.get("transitions") if isinstance(body, dict) else body
    try:
        save_transitions(rules)
        return {"transitions": annotated_transitions()}
    except ClipLibraryError as e:
        raise _clip_edit_error(e)


# ── The CMU trial archive (plan-clip-import.md step 1) ───────────────────
#
# The trial pool is NOT a clip library: nothing here is scanned by
# animation_clips, nothing shows up in the listing above, and no character ever
# plays one. It exists so an admin can WATCH a take before deciding to import
# it. Hence its own route — and it has to be registered BEFORE the
# ``{rel:path}`` catch-all below, which would otherwise swallow every
# ``trial/…`` request and answer 404 from inside the free library.

@router.get("/animation-clips/trial/{rel:path}")
def get_trial_clip(rel: str, request: Request,
                   _: Dict[str, Any] = Depends(require_admin)):
    """Serves ONE converted trial clip, ``<main>/<sub>/<file>.fbx``.

    Admin-only, like the whole catalog browser: this is review material, not
    game content. Path validation is ``clip_catalog.resolve_trial_path``.
    """
    path = clip_catalog.resolve_trial_path(rel)
    if path is None:
        raise HTTPException(status_code=400, detail="Invalid trial clip path")
    if not path.is_file():
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    media_type, _mt = mimetypes.guess_type(str(path))
    return etag_file_response(path, request,
                              media_type or "application/octet-stream",
                              cache_control="public, max-age=3600")


@router.get("/clip-catalog")
def get_clip_catalog(_: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """The whole CMU catalog with the review state merged in.

    One request, everything the browser needs: ``takes`` (each with its
    metrics, sparkline, tags, group, its ``status`` and the ``clip_urls`` its
    preview plays) plus the ``tags``/``facets``/``groups`` vocabularies.

    PARTIAL is the normal state. The enrich run and the bulk conversion both
    fill this file in the background: a take may have no ``clip`` yet (not
    converted), and takes may be missing entirely (not measured yet). Neither
    is an error — only a completely absent catalog is a 404.
    """
    data = clip_catalog.catalog_with_status()
    if data is None:
        raise HTTPException(
            status_code=404,
            detail=f"no trial catalog at {clip_catalog.catalog_path()} — build it "
                   "with scripts/cmu_fetch_all.py + scripts/cmu_enrich_index.py")
    for take in data["takes"]:
        take["clip_urls"] = clip_catalog.trial_clip_urls(take)
    return data


@router.put("/clip-catalog/{take_id}/status")
async def put_clip_catalog_status(take_id: str, request: Request,
                                  _: Dict[str, Any] = Depends(require_admin)
                                  ) -> Dict[str, Any]:
    """Sets ``favorite`` / ``rejected`` on one take. Only the fields present in
    the body are touched, so a favorite click never clears a rejection."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_put_clip_catalog_status_sync, take_id, _,
                                   body)


def _put_clip_catalog_status_sync(take_id: str, _: Dict[str, Any],
                                  body: Any) -> Dict[str, Any]:
    """The blocking body of ``put_clip_catalog_status`` — runs in the
    threadpool."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="object expected")
    fav = body.get("favorite")
    rej = body.get("rejected")
    status = clip_catalog.set_status(
        take_id.strip(),
        favorite=None if fav is None else bool(fav),
        rejected=None if rej is None else bool(rej))
    return {"take_id": take_id, "status": status}


@router.get("/clip-catalog/{take_id}/loop-window")
def get_clip_catalog_loop_window(take_id: str, start_s: float = 0.0,
                                 end_s: Optional[float] = None, min_s: float = 1.0,
                                 _: Dict[str, Any] = Depends(require_admin)
                                 ) -> Dict[str, Any]:
    """The loop window an import with these settings would cut — start/end in
    take seconds — so the preview plays the very clip the converter writes
    (same resampling, same seam metric; a second of CPU, no Blender)."""
    from app.core.cmu_import import loop_window
    take = clip_catalog.find_take(take_id.strip())
    if not take:
        raise HTTPException(status_code=404, detail=f"unknown take {take_id}")
    try:
        return loop_window(take_id.strip(), start_s=max(0.0, start_s), end_s=end_s,
                           min_s=max(0.1, min_s))
    except FileNotFoundError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/clip-catalog/{take_id}/import")
async def post_clip_catalog_import(take_id: str, request: Request,
                                   _: Dict[str, Any] = Depends(require_admin)
                                   ) -> Dict[str, Any]:
    """Imports one take into the FREE clip library — synchronously.

    Body: ``{kind, set?, start_s?, end_s?, loop_s?, root_motion?, overwrite?,
    target?, yaw_deg?}``. ``root_motion`` is checked by
    ``cmu_import.validate_root_motion`` — one of ``ROOT_MOTION_MODES``
    (default ``strip``, 400 otherwise), and 400 together with ``loop_s``
    unless it is ``strip``, for a SOLO take only: a pair's converter gets
    ``strip`` anyway and keeps its loop cut. ``yaw_deg`` turns the finished
    clip about the vertical — the orientation the import preview was dialled to. The conversion is a Blender run of a few seconds, so it answers
    directly instead of going through the queue; the caller sees either the new
    clip or the converter's own message.

    ``target`` accepts only ``free``: CMU data is redistributable and that is
    the whole reason its clips may live in the tracked library. Anything else
    belongs to the (later) generic importer, not here.
    """
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_post_clip_catalog_import_sync, take_id, _,
                                   body)


def _post_clip_catalog_import_sync(take_id: str, _: Dict[str, Any],
                                   body: Any) -> Dict[str, Any]:
    """The blocking body of ``post_clip_catalog_import`` — runs in the
    threadpool."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="object expected")
    target = str(body.get("target") or "free").strip().lower()
    if target != "free":
        raise HTTPException(status_code=400,
                            detail="CMU clips are redistributable — target must be 'free'")

    def _num(key: str) -> Optional[float]:
        raw = body.get(key)
        if raw is None or raw == "":
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"{key} must be a number")

    # A pair take hands "strip" to the converter whatever was asked, so its
    # loop cut is checked against no mode — the pair test import_take uses.
    take = clip_catalog.find_take(take_id.strip())
    pair = bool(take and clip_catalog.pair_takes(take)[1])
    try:
        mode = validate_root_motion(body.get("root_motion"),
                                    None if pair else _num("loop_s"))
    except ClipImportError as e:
        raise HTTPException(status_code=400, detail=str(e))

    try:
        return clip_catalog.import_take(
            take_id.strip(), body.get("kind"),
            clip_set=str(body.get("set") or ""),
            start_s=_num("start_s") or 0.0, end_s=_num("end_s"),
            loop_s=_num("loop_s"),
            root_motion=mode,
            overwrite=bool(body.get("overwrite")),
            speed=_num("speed") or 1.0, yaw_deg=_num("yaw_deg") or 0.0)
    except clip_catalog.ClipKindExists as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ClipImportError as e:
        raise HTTPException(status_code=422, detail=str(e))


# ── The import inbox for foreign FBX files (plan-clip-import.md steps 1+3) ──
#
# Same separation as the trial archive: the inbox is NOT a library. Nothing in
# it is listed by /assets/animation-clips and no character can play it; a file
# becomes a clip only through the import below, which retargets it onto the
# library rig. Admin-only, and every route talks in RELATIVE INBOX PATHS
# (``walk.fbx``, ``pack/female/walk.fbx``) — the path gate is
# fbx_import.safe_inbox_name; subfolders are listed, dot-entries never.

#: One uploaded file may be this large. A mocap FBX is a few MB; 200 MB is
#: generous enough for a long, finger-carrying take and small enough that a
#: mis-drop (a whole model pack) is refused instead of filling the disk.
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

#: What the multipart framing (boundary lines, part headers) may add to a
#: request on top of the file bytes it carries.
_MULTIPART_SLACK_BYTES = 1024 * 1024

#: Everything an upload's file name may consist of — the name is rebuilt from
#: this class, so nothing a browser sends can leave the inbox.
_UPLOAD_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@router.get("/clips-inbox")
def get_clips_inbox(_: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """What is waiting to be imported.

    Per file: ``name`` (the path relative to the inbox — ``walk.fbx`` or
    ``pack/female/walk.fbx``; subfolders are read recursively, root files
    first), size/mtime, the ``probe`` (skeleton family, bone count, fingers,
    reference-pose candidate — read from the bytes, no Blender) and the
    ``pair`` partner suggested by the file names within the same folder.
    ``rest_suggestion`` is the reference-pose file the whole inbox agrees on.
    An empty inbox (or none at all) is the normal state, not an error.
    """
    entries = fbx_import.inbox_entries()
    for entry in entries:
        entry["pair"] = fbx_import.pair_suggestion(entry["name"])
    return {"dir": str(fbx_import.get_clips_inbox_dir()),
            "entries": entries,
            "rest_suggestion": fbx_import.rest_suggestion(),
            "families": sorted(fbx_import.SIGNATURES)}


@router.post("/clips-inbox/upload")
async def post_clips_inbox_upload(request: Request,
                                  _: Dict[str, Any] = Depends(require_admin)
                                  ) -> Dict[str, Any]:
    """Uploads one or more FBX files into the inbox (multipart, field
    ``files``; the Poses tab sends one file per request).

    The stored name is REBUILT from the upload's base name (directory parts
    dropped, everything outside ``[A-Za-z0-9._-]`` replaced), so the browser
    never decides where a byte lands. A request whose declared length is past
    ``MAX_UPLOAD_BYTES`` (plus the multipart framing) is refused before its
    body is parsed; a file above ``MAX_UPLOAD_BYTES`` is refused with 413
    while it streams. Each file is written into a hidden sibling stage and
    renamed over the inbox file only once it is complete, so a refused upload
    leaves a same-named inbox file (perhaps a scene source a pair sidecar
    names) exactly as it was.
    """
    from app.core.http_files import atomic_replace, sibling_stage
    from app.core.upload_limits import guard_content_length
    guard_content_length(request, max_bytes=MAX_UPLOAD_BYTES + _MULTIPART_SLACK_BYTES,
                         what="Clip upload")
    form = await request.form()
    files = [f for f in form.getlist("files") if not isinstance(f, str)]
    if not files:
        raise HTTPException(status_code=400, detail="No file uploaded")
    root = fbx_import.get_clips_inbox_dir()
    root.mkdir(parents=True, exist_ok=True)
    stored: List[Dict[str, Any]] = []
    try:
        for upload in files:
            base = Path(str(upload.filename or "")).name
            name = _UPLOAD_NAME_RE.sub("_", base).lstrip(".")
            if Path(name).suffix.lower() not in fbx_import.INBOX_EXTS:
                raise HTTPException(status_code=400,
                                    detail=f"{base or 'file'}: only "
                                           f"{', '.join(fbx_import.INBOX_EXTS)} files")
            dest = root / fbx_import.safe_inbox_name(name)
            size = 0
            with sibling_stage(dest) as stage:
                with stage.open("wb") as fh:
                    while True:
                        chunk = await upload.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_UPLOAD_BYTES:
                            raise HTTPException(
                                status_code=413,
                                detail=f"{name} is larger than "
                                       f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
                        fh.write(chunk)
                stage.chmod(0o644)
                atomic_replace(stage, dest)
            stored.append({"name": dest.name, "size": size})
    finally:
        for upload in files:
            await upload.close()
    logger.info("clip inbox upload: %s", ", ".join(s["name"] for s in stored))
    return {"stored": stored, **get_clips_inbox(None)}


@router.delete("/clips-inbox/{name:path}")
def delete_clips_inbox(name: str,
                       _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Removes one inbox file by its relative path (``pack/walk.fbx``).
    Deleting a file that is already gone is fine."""
    try:
        removed = fbx_import.delete_inbox(name)
    except ClipImportError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"name": name, "removed": removed}


@router.get("/clips-inbox/takes/{name:path}")
def get_clips_inbox_takes(name: str,
                          _: Dict[str, Any] = Depends(require_admin)
                          ) -> Dict[str, Any]:
    """The animation takes of one inbox file — ``[{index, name, duration_s}]``
    in file order.

    A single-take export answers with one entry, a pack file with all of them.
    The ``index`` is what the import body carries; the name is for the user to
    read (see ``fbx_import.fbx_takes``). Read straight from the bytes, so this
    costs no Blender run.
    """
    try:
        takes = fbx_import.inbox_takes(name)
    except ClipImportError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"name": name, "takes": takes}


@router.post("/clips-inbox/preview")
async def post_clips_inbox_preview(request: Request,
                                   _: Dict[str, Any] = Depends(require_admin)
                                   ) -> Dict[str, Any]:
    """Probe conversion with the import form's values — same body as
    ``/clips-inbox/import`` — into the inbox's hidden preview folder; answers
    the URLs the preview plays. Nothing enters a library."""
    return await _clips_inbox_convert(request, preview=True)


@router.get("/clips-inbox/preview-clip/{name}")
def get_clips_inbox_preview_clip(name: str, request: Request,
                                 _: Dict[str, Any] = Depends(require_admin)):
    from app.core import fbx_import
    path = fbx_import.preview_clip_path(name)
    if path is None:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    return etag_file_response(path, request, "application/octet-stream",
                              cache_control="no-cache")


@router.post("/clips-inbox/import")
async def post_clips_inbox_import(request: Request,
                                  _: Dict[str, Any] = Depends(require_admin)
                                  ) -> Dict[str, Any]:
    """Imports one inbox file — or a pair or group — into a clip library, synchronously."""
    return await _clips_inbox_convert(request, preview=False)


async def _clips_inbox_convert(request: Request, preview: bool) -> Dict[str, Any]:
    """Imports one inbox file — or a pair or group — into a clip library, synchronously.

    Body: ``{kind, files: [src] | [src_a, src_b, …up to src_e], rest_file?,
    set?, start_s?, end_s?, loop_s?, root_motion?, overwrite?, target?,
    redistributable?, yaw_deg?, level_head?, offsets_m?}``; ``offsets_m`` is
    ``{role: [side, up, forward]}`` metres for a pack whose roles were not
    recorded in one space. ``root_motion`` is validated exactly as in the
    CMU import (``cmu_import.validate_root_motion``: default ``strip``, never
    with a loop on a single source; a pair converts with ``strip`` anyway).
    ``yaw_deg`` is the orientation dial — the angle
    the preview was turned to before the import was accepted; ``level_head``
    puts a source's mis-placed head upright on the neck.

    A SOURCE is ``{name, take}``: ``name`` a path relative to the inbox
    (``pack/walk.fbx``), ``take`` the index of the animation inside it —
    null, or absent, for a file that holds only one. ``rest_file`` is a source
    too, because a pack ships its reference pose as one take among the
    movements. ``GET /clips-inbox/takes/{name}`` lists what a file offers.
    The Blender run takes a second or two, so the answer carries the finished
    clip. It is a ``subprocess.run`` and goes into the threadpool — the
    conversion stalled the event loop for 1.25 s per import.

    ``target`` defaults to ``licensed``: a foreign file is licensed material
    until its owner says otherwise. ``free`` (the tracked, redistributable
    library) needs ``redistributable: true`` — 400 without it.
    """
    import asyncio
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="object expected")

    def _num(key: str) -> Optional[float]:
        raw = body.get(key)
        if raw is None or raw == "":
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"{key} must be a number")

    files = body.get("files")
    if not isinstance(files, list):
        raise HTTPException(status_code=400,
                            detail="files must be a list of {name, take}")
    # A pair's converter gets "strip" whatever was asked — only a solo
    # source's loop cut can clash with the mode (fbx_import.import_fbx).
    try:
        mode = validate_root_motion(body.get("root_motion"),
                                    _num("loop_s") if len(files) == 1 else None)
    except ClipImportError as e:
        raise HTTPException(status_code=400, detail=str(e))
    offsets = body.get("offsets_m")
    if offsets is not None and not isinstance(offsets, dict):
        raise HTTPException(status_code=400,
                            detail="offsets_m must be an object {role: [side, up, forward]}")
    target = str(body.get("target") or "licensed").strip().lower()
    redistributable = bool(body.get("redistributable"))
    if preview:
        target, redistributable = "licensed", False      # a probe enters no library
    if target == "free" and not redistributable:
        raise HTTPException(
            status_code=400,
            detail="the free library is redistributable — confirm the licence "
                   "allows it, or import into the licensed library")
    try:
        return await asyncio.to_thread(
            fbx_import.import_fbx,
            body.get("kind"), files,
            rest_file=body.get("rest_file") or None,
            clip_set=str(body.get("set") or ""),
            start_s=_num("start_s") or 0.0, end_s=_num("end_s"),
            loop_s=_num("loop_s"),
            root_motion=mode,
            overwrite=bool(body.get("overwrite")),
            offsets_m=offsets,
            loops=None if body.get("loops") is None else bool(body.get("loops")),
            speed=_num("speed") or 1.0, yaw_deg=_num("yaw_deg") or 0.0,
            level_head=bool(body.get("level_head")),
            target=target, redistributable=redistributable, preview=preview)
    except fbx_import.ClipKindExists as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ClipImportError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/clips-inbox/import-alt")
async def post_clips_inbox_import_alt(request: Request,
                                      _: Dict[str, Any] = Depends(require_admin)
                                      ) -> Dict[str, Any]:
    """Imports one inbox take as an ALT half of a pair or group already in the
    library (schnittstellen-3d.md § A8a, G6): ``{kind, role, alt, file: {name,
    take}, set?, target?}``. The scene is converted again from the sources its
    sidecar names and only ``<kind>__<role>~<alt>.fbx`` is written — refused
    (422) when the scene's frame does not come back to within 5 mm
    (``fbx_import.import_alt``)."""
    import asyncio
    from app.core import fbx_import
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="object expected")
    try:
        return await asyncio.to_thread(
            fbx_import.import_alt, str(body.get("kind") or ""), str(body.get("role") or ""),
            str(body.get("alt") or ""), body.get("file"),
            clip_set=str(body.get("set") or ""), target=str(body.get("target") or "licensed"))
    except ClipImportError as e:
        raise HTTPException(status_code=422, detail=str(e))


def resolve_clip_path(rel: str) -> Optional[Path]:
    """``[licensed/][<set>/]<file>`` → the clip file, or None when the request
    is not a legal clip reference.

    The leading ``licensed/`` segment selects the licensed library; without
    it the free one is meant. At most one set segment. Every segment must be
    a plain name — no empty segment, no ``.``/``..``, no backslash — and the
    resolved path must stay inside its library (a symlink pointing out is
    refused too, hence ``resolve()`` on both sides). Only clip extensions.
    """
    segments = rel.split("/")
    base = get_animation_clips_dir()
    if segments and segments[0] == "licensed":
        base = get_licensed_clips_dir()
        segments = segments[1:]
    if not 1 <= len(segments) <= 2:
        return None
    for seg in segments:
        if not seg or seg in (".", "..") or "\\" in seg:
            return None
    base = base.resolve()
    path = base.joinpath(*segments).resolve()
    if not path.is_relative_to(base):
        return None
    if path.suffix.lower() not in CLIP_EXTS:
        return None
    return path


@router.get("/animation-rig")
def get_animation_rig(request: Request):
    """The RETARGET REFERENCE skeleton (``shared/models/rig/reference.fbx``).

    Every library clip is converted onto this rig, so its rest pose is the
    frame the clips' rotation tracks are written in. A renderer needs it to
    read a clip as a rotation AWAY FROM REST and transplant that onto a
    character rig with a bind pose of its own
    (``@anima/scene-render``'s ``restCorrections``). Without it a renderer can
    only copy tracks 1:1, which overwrites the character's own stance.

    404 while the rig is absent is a normal state — the consumer then falls
    back to the 1:1 copy.
    """
    path = get_rig_file()
    if not path.is_file():
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    return etag_file_response(path, request, "application/octet-stream",
                              cache_control="public, max-age=86400")


@router.get("/animation-pack")
def get_animation_pack(request: Request):
    """All clips of the listing in one file (layout: ``core/clip_pack.py``). Immutable under its own version only: an
    old address answers with the pack of today, which must not be kept under it."""
    try:
        path, version = clip_pack.pack_file()
    except OSError as e:
        logger.warning("Clip pack not available: %s", e)
        return Response(status_code=503, headers={"Cache-Control": "no-store"})
    if path is None:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    same = request.query_params.get("v") == version
    return etag_file_response(path, request, "application/octet-stream", etag=f'"{version}"',
                              cache_control="public, max-age=31536000, immutable" if same else "no-cache")


@router.get("/animation-clips/{rel:path}")
def get_animation_clip(rel: str, request: Request):
    """Serve a descriptor snapshot; only a matching content v is immutable."""
    path = resolve_clip_path(rel)
    if path is None:
        raise HTTPException(status_code=400, detail="Invalid clip path")
    if not path.is_file():
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    media_type, _ = mimetypes.guess_type(str(path))
    return snapshot_response(path, request,
                             media_type=media_type or "application/octet-stream",
                             version=request.query_params.get("v"))


@router.get("/surface-textures")
def list_surface_textures():
    """Global surface-texture library (AV3D-13) — contract shape: a BARE
    array ``[{kind, name, url, size_m, material?}, …]`` (compositions carry
    ``blend`` instead of url/size_m). ``kind`` is the ID and the open
    vocabulary matching the location ``terrain`` field, ``name`` what a picker
    shows, ``material`` HOW the kind is lit (§ A9); an empty list is the
    normal state (the client falls back to its procedural materials).

    The whitelist is explicit ON PURPOSE — this is a contract surface, and a
    field reaches a client only by being named here. It is also the trap it
    sounds like: ``name`` and ``material`` were added to ``list_textures``
    and silently dropped right here, so the lake rendered its texture and not
    a drop of water (2026-07-29). A new field needs BOTH ends.
    """
    from app.core.surface_textures import list_textures
    out = []
    for t in list_textures():
        entry = {"kind": t["kind"], "name": t.get("name", "")}
        if "blend" in t:
            # Composition entry (AV3D-13 v2) — no url/size_m.
            entry["blend"] = t["blend"]
        else:
            entry["url"] = t["url"]
            entry["size_m"] = t["size_m"]
            if t.get("maps"):
                entry["maps"] = t["maps"]
            if t.get("pbr"):
                entry["pbr"] = t["pbr"]
        if t.get("material"):
            entry["material"] = t["material"]
        out.append(entry)
    return out


@router.get("/surface-textures/maps/{stem}/{name}")
def get_surface_texture_map(stem: str, name: str, request: Request):
    """Serves one normalized PBR map PNG (basecolor, normal, orm, height) for a
    stored surface-texture version. 404 on anything ``maps_file`` refuses."""
    from app.core.surface_textures import maps_file
    path = maps_file(stem, name)
    if not path:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    return etag_file_response(path, request, "image/png",
                              cache_control="no-cache")


@router.get("/surface-textures/{filename}")
def get_surface_texture(filename: str, request: Request):
    """Serves a texture image. ETag + If-None-Match; textures can be
    regenerated, so revalidation stays cheap but caching moderate."""
    from app.core.surface_textures import file_by_name
    path = file_by_name(filename)
    if not path:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    media_type, _ = mimetypes.guess_type(str(path))
    return etag_file_response(path, request, media_type or "image/jpeg",
                              cache_control="public, max-age=3600")


# ── Props (plan-room-props.md) ──
# Global per-world prop library — single furnishing objects (chair, table, …)
# as their own GLB meshes + object-local markers. Managed via /world/props;
# served here because the 3D client consumes them like the other asset
# families. A prop's placement in a room is NOT here (that is the room recipe,
# Fable's part) — this is the raw library.

@router.get("/props")
def list_props():
    """Prop library — the lean client shape: a bare array
    ``[{id, name, category, width_m, depth_m, height_m, tags, marker_count,
    marker_groups, has_model, model_tiers, variant_tiers}, …]``. The three dims are the
    object's REAL extent in metres after its orientation fix (x/y/z =
    width/height/depth) — of the PRIMARY variant, which is what every read
    without a variant in hand answers. ``variant_tiers`` lists the prop's
    ACTIVE model variants (E2.3) as ``{variant, tiers, dims,
    ground_offset_m?}`` — element 0 is the primary one, whose ``tiers`` IS
    ``model_tiers``; size and sink belong to the VARIANT (2026-08-25), so a
    consumer that draws one reads them off its entry. ``marker_count`` is the
    primary variant's, ``marker_groups`` its markers' place types (each once, ``marker_capacities`` the most slots one marker per type has,
    in marker order); the marker LISTS ride only on the admin record. An
    empty list is the normal starting state."""
    from app.core.props import list_props as _list
    return [p for p in _list() if not p.get("building")]


@router.get("/doors/{sig}/model")
def get_door_model(sig: str, request: Request):
    """Serve contained door meshes, with retryable cache misses."""
    from app.core.door_models import model_path
    path = model_path(sig)
    if path is None:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    return glb_file_response(path, request, cache_control="public, max-age=3600")


@router.get("/props/{prop_id}/model")
def get_prop_model(prop_id: str, request: Request, tier: str = "",
                   variant: str = ""):
    """Serves a prop's GLB mesh in the requested resolution tier (``full`` =
    default, ``low`` = overview mesh). A tier the prop does not have falls
    back to the best available one — a missing low variant must never make an
    object disappear. ETag + If-None-Match; a 404 is the normal "no model yet"
    state (the record may exist before the mesh does).

    ``variant`` picks one of the prop's MODEL variants (E2.3) — several
    meshes of the same object, so a scattered wood is not one tree twenty
    times. Absent = the PRIMARY variant, which is what every payload's
    ``variants`` map points at and therefore what every consumer that knows
    nothing about variants keeps getting. An index the prop has no variant for
    is a 404, never a silent other mesh.

    A MISSING low variant is not noticed here: every payload lists only the
    tiers a prop has and every renderer picks from that list, so this route
    never sees a request for one that does not exist. The build is asked for
    where the tier list is produced (``props._demand_low``)."""
    from app.core.props import BAD_VARIANT, model_path, variant_param
    idx = variant_param(variant)
    if idx is BAD_VARIANT:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    path = model_path(prop_id, tier, variant=idx)
    if not path:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    return glb_file_response(path, request,
                              cache_control="public, max-age=3600")


@router.get("/props/{prop_id}/source")
def get_prop_source(prop_id: str, request: Request, variant: str = "",
                    view: str = "front"):
    """Serves the product-shot render a prop's mesh was made from (the
    library thumbnail). 404 when the prop was uploaded without a source.

    ``variant`` picks one of the prop's MODEL variants — the image belongs to
    the variant, not to the prop, because a variant is a whole version of the
    object and its mesh was made from THIS picture. Absent = the PRIMARY
    variant, which is the historic ``source.png`` and therefore exactly the
    file this URL has always served. An index the prop has no variant for is
    a 404, never another variant's image.

    ``view`` serves one of the extra views (``back``/``left``/``right``);
    default front."""
    from app.core.props import BAD_VARIANT, source_path, variant_param
    from app.core.view_prompts import is_view
    idx = variant_param(variant)
    if idx is BAD_VARIANT or not is_view(view):
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    path = source_path(prop_id, variant=idx, view=view)
    if not path:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    return etag_file_response(path, request, "image/png",
                              cache_control="public, max-age=3600")
