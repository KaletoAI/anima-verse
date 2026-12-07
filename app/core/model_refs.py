"""Character reference renders for the 3D pipeline (mesh-input pose + default pose).

After every outfit change (equip/unequip of a piece, outfit switch) a
DEBOUNCED trigger renders two full-body reference images of the character in
the CURRENT outfit: one in the mesh-input pose — an A-pose for humanoids —
(the input for image->3D/rigging chains; kind "tpose" for historical reasons)
and one in the default pose. Both live under characters/<name>/model_refs/,
deliberately separate from the expression-variant cache.

Debounce: getting fully dressed equips several pieces in quick succession —
each mutation resets a timer per (character, kind) (trailing edge, latest
state wins), so one render per kind fires at the end instead of one per
piece. The window and the on/off switch are admin config (image_generation.*),
read fresh on every call. Rendering itself uses render_character_image()
(appearance + current outfit composer, profile-image identity reference,
image queue with per-backend serialization).

Status for the UI (``get_model_refs_info()["status"]``) keeps "is rendering
right now" and "is merely scheduled" apart — a scheduled debounce timer is
NOT a render in progress, and the UI must not claim one.
"""

import contextlib
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional, Set

from app.core.log import get_logger

logger = get_logger(__name__)

# Prompt layering: these defaults are PURE POSE — framing, lighting and
# background come from the use-case style ("tpose" / "tpose_animal"), the
# face from the expression layer (REF_EXPRESSION_PROMPT below).
#
# A-POSE, not T-pose (user decision 2026-11-08, base-body programme): the
# humanoid mesh input shows the arms straight and angled about 45 degrees
# down and away from the body. The rig_humanoid chain binds an A-pose mesh
# into the T-pose rig unchanged (proven on a rigged A-pose body), and the
# A-pose wording is the one the hub image model delivered in the base-body
# spike. The internal identifiers (use cases "tpose*", config keys
# image_generation.tpose_*_prompt, file kind "tpose") keep their names.
# The old T-pose ("T-pose, arms raised to shoulder height") now sits in the
# NEGATIVE so it cannot return, together with arms touching the body and
# hands on the hips — the A-pose needs the arms CLEAR of the body, or the
# mesher fuses arm and torso.
#
# Kept deliberately SHORT — every extra clause dilutes the load-bearing ones.
# What stays is load-bearing:
# - "A-pose" plus the explicit angle ("about 45 degrees down and away from
#   the body, not touching the body"): the bare token is not enough on its
#   own, and an arm that rests on the body bakes into the torso.
# - Palms face the THIGHS (inward) in an A-pose. "palms facing the camera /
#   up" stay in the negative: a mesh generated with turned palms can get its
#   hand bones bound 90 degrees off, twisting the hands in animation clips.
# - Fingers straight, relaxed and SLIGHTLY apart, each one separated (user
#   decision 2026-09-24, reworded by the spike). "slightly" is load-bearing —
#   a widely fanned hand is a thin splayed surface the img2mesh bake inflates
#   into an oversized paddle, so "splayed/fanned fingers" stay in the
#   negative, and "fingers pressed together"/"fused fingers" keep them from
#   closing.
# - Hands "in natural proportion to the body" (2026-09-26, user report: the
#   meshes came out with oversized hands and thick fingers). The bake adds
#   thickness of its own: the Trellis2 multi-view workflow (ai-hub/
#   sample_comfyui_workflows/img2mesh-trellis2_multiview_api.json, node 34)
#   decides occupancy at sparse_structure_resolution 32 over the WHOLE
#   bounding box before the 1024 cascade and the 1024 dual contouring refine
#   the shape inside the occupied cells; a 1.5–2 cm finger sits far below
#   one cell, so a thin hand blurs into a thicker one. An image model's habit
#   of drawing hands a size too big lands on top of that, and nothing takes
#   it back afterwards — the Blender pass scales the whole figure uniformly,
#   never a body part. So the render has to deliver the hand size the mesh
#   should END with, and the failure modes (large hands, thick/chunky/
#   swollen/fused fingers) sit in the negative — that is where "slender
#   fingers" lives now. Neither the render resolution nor face_num is a lever
#   here: the img2mesh conditioner downsamples its input, and face_num only
#   decimates the same structure.
# - Legs CLEARLY APART with open space between them (user decision
#   2026-09-03): a clean separation, not a straddle. What the mesher needs is
#   the GAP, not the width — with the legs touching it fuses both into one
#   column. The over-ask (touching legs/ankles, narrow stance) sits in the
#   NEGATIVE, so the positive text says what the picture should show.
# - Hair CLEAR of the chest (user decision 2026-09-27, strengthened
#   2026-10-25): hair over the chest bakes into the torso geometry. The text
#   names the OUTCOME (chest, collarbones and front of the shoulders
#   uncovered), never a direction such as "behind the shoulders" — that
#   presupposes hair long enough to push somewhere and tempts the model into
#   growing short hair. The failure images (hair/braid/ponytail over the
#   shoulder or chest) sit in the negative.
# The admin override image_generation.tpose_prompt stays untouched — whoever
# replaces this text takes the responsibility with it.
#
# The hair clauses are named constants so the base body (app/core/base_body.py,
# a bald figure) can take them out of the SAME pose texts instead of keeping a
# second copy of each pose.
TPOSE_FRONT_HAIR_CLAUSE = (
    "no hair on the chest or in front of the shoulders, chest, collarbones "
    "and front of the shoulders fully uncovered"
)
TPOSE_CHEST_HAIR_CLAUSE = "no hair on the chest or in front of the shoulders"
TPOSE_REFERENCE_HAIR_CLAUSE = (
    "the same hairstyle, hair length and hair volume as the reference"
)
# Longest first: the front clause contains the chest clause.
TPOSE_HAIR_CLAUSES = (TPOSE_FRONT_HAIR_CLAUSE, TPOSE_REFERENCE_HAIR_CLAUSE,
                      TPOSE_CHEST_HAIR_CLAUSE)
TPOSE_PROMPT_DEFAULT = (
    "standing upright facing the camera, A-pose, arms straight and angled "
    "about 45 degrees down and away from the body, not touching the body, "
    "palms facing the thighs, all five fingers straight, relaxed and slightly "
    "apart, each finger clearly separated and visible, hands in natural "
    "proportion to the body, legs clearly apart with open space visible "
    "between them, " + TPOSE_FRONT_HAIR_CLAUSE
)
# The base body's front pose (app/core/base_body.py; the old whole-body path
# keeps TPOSE_PROMPT_DEFAULT). The user's shortened front (2026-11-09) drops
# "palms facing the thighs" — the base front's hand gate re-renders a front
# whose palms face the camera — and the hair clause: the figure is bald.
BASE_FRONT_POSE_PROMPT = (
    "standing upright facing the camera, A-pose, arms straight and angled "
    "about 45 degrees down and away from the body, not touching the body, "
    "all five fingers straight, relaxed and slightly apart, legs clearly "
    "apart with open space visible between them"
)

# Animals use a strict profile, not a three-quarter view, to keep the mesh
# axis aligned. Facing LEFT makes the main image the left view for a
# multi-view mesher. Vertical legs preserve natural joints: the old "legs
# straight" wording made riggers bake unfoldable legs into the mesh.
# Framing/background come from "tpose_animal"; identity supplies the species.
ANIMAL_POSE_PROMPT_DEFAULT = (
    "full side view in profile facing the left edge of the frame, left flank facing the camera, standing square on all four legs, front paws side by side, hind paws side by side, legs vertical under the body, head in profile in line with the body, tail extended away from the body, mouth closed"
)

ANIMAL_VIEW_PROMPT_DEFAULTS = {
    "front": "the same animal turned to face the camera, seen directly from the front, head-on view, face and chest facing the camera, standing square on all four legs, legs vertical under the body, mouth closed, front paws side by side, head level, gaze straight ahead",
    "back": "the same animal turned around, seen directly from behind, rear view, hindquarters and tail facing the camera, head pointing straight away from the camera, standing square on all four legs, legs vertical under the body, mouth closed, hind paws side by side",
    "right": "the same animal turned to face the other way, full side view in profile facing the right edge of the frame, right flank facing the camera, standing square on all four legs, legs vertical under the body, mouth closed, front paws side by side, hind paws side by side, head in profile in line with the body, tail extended away from the body",
}

# OPTIONAL extra views of the T-pose reference render (per character, default
# off for humanoids and on for animals). They exist for multi-view img2mesh backends:
# a single main image leaves the mesher to HALLUCINATE the back of the head,
# the back of the outfit and the body depth — a back view replaces that guess
# with a rendered surface, the two profiles pin the depth.
#
# Like the main pose these are PURE POSE text; framing, lighting and
# background come from the use-case styles ("tpose_back" / "tpose_side").
# A view never names the clothing (Ruling A29, user 2026-11-13): the render
# leaves the outfit layer out (``render_character_image(name_outfit=False)``)
# and the slotted main render shows what the figure wears.
#
# The back view deliberately carries NO face token (and gets an EMPTY
# expression layer, and its appearance loses every facial segment via
# prompt_builder.strip_face_terms): every facial word pulls a face into the
# render, and the model then turns the head — observed 2026-09-24: the whole
# upper body — back toward the camera. So the text says what the camera DOES
# see (back of the head, upper back, shoulder blades) and where the head
# points, instead of the old "face not visible", which named the face itself.
# "the same figure as in <ref 1>, turned around" names the reference: every extra view
# slots the main T-pose render (not the frontal profile portrait), so an
# edit-capable backend turns THAT figure around. The hair follows the
# reference (2026-10-25, user report): the old "hair clear of the back" made
# the model bring long hair forward over the shoulders, contradicting a front
# view where it lies behind them, and a back view showed less hair than the
# front (no strands at the sides). Long hair has to be somewhere; the mesher
# needs it in the same place in every view. The hair slot's back_values say
# where (body slot mesh_input_prompt).
TPOSE_BACK_PROMPT_DEFAULT = (
    "the same figure as in <ref 1>, turned around, back view, seen directly "
    "from behind, "
    "the back of the head, the upper back and the shoulder blades facing the "
    "camera, the head facing straight away from the camera in the same "
    "direction as the body, standing upright in A-pose, arms straight and "
    "angled about 45 degrees down and away from the body, not touching the "
    "body, palms facing the thighs, hands in natural proportion to the body, "
    "all five fingers straight, relaxed and slightly apart, legs clearly apart "
    "with open space visible between them, " + TPOSE_REFERENCE_HAIR_CLAUSE
)

# Both profiles share one text — the side is the only difference, so they
# cannot drift apart. In an A-pose profile the near arm hangs angled down and
# away from the body (toward the rear edge of the frame is wrong as much as
# forward): the text says what the picture SHOWS — the far arm partly hidden
# behind the body, the near arm clear of the torso and NOT foreshortened
# toward the camera (that was the T-pose profile, whose arm pointed at the
# lens). The forward failure modes are pushed away in _NEG_TPOSE_SIDE.
# "the same figure as in <ref 1>, turned sideways" names the reference — like the back
# view, a profile slots the main pose render.
TPOSE_SIDE_PROMPT_TEMPLATE = (
    "the same figure as in <ref 1>, turned sideways, strict {side} side "
    "profile view, the "
    "whole body in profile facing the {side} edge of the frame, standing "
    "upright in A-pose, the far arm partly hidden behind the body, the near "
    "arm straight and angled down and away from the body, not touching the "
    "body, not foreshortened toward the camera, palms facing the thighs, "
    "hands in natural proportion to the body, all five fingers straight, "
    "relaxed and slightly apart, legs clearly apart, "
    + TPOSE_REFERENCE_HAIR_CLAUSE + ", " + TPOSE_CHEST_HAIR_CLAUSE
)
TPOSE_LEFT_PROMPT_DEFAULT = TPOSE_SIDE_PROMPT_TEMPLATE.format(side="left")
TPOSE_RIGHT_PROMPT_DEFAULT = TPOSE_SIDE_PROMPT_TEMPLATE.format(side="right")

# The WHOLE face-view prompt (its use-case style is empty since the review of
# 2026-11-11: style and prompt had said framing, light and skin tone twice,
# 208 words). Order: subject, identity (bald, the reference's face), view,
# frame, background, light — everything once.
FACE_VIEW_PROMPT_DEFAULT = (
    "a realistic 3D portrait of the head only of the same person as in <ref 1>, completely bald with a "
    "smooth bare scalp, the same eyebrows, eyelashes, skin tone, complexion and makeup as <ref 1>, seen "
    "straight from the front, looking into the camera, eyes open, mouth closed, neutral relaxed "
    "expression, the face filling most of the frame and the image ending just below the chin, plain neutral "
    "background, relit by soft perfectly uniform colour-neutral ambient light with both halves of the face "
    "equally bright, natural colour saturation, sharp focus"
)

# The face view of a base on the hair method ``body`` (spec
# 2026-11-11-hair-from-body § Design 1): the mesh carries the hair, so the
# face view keeps it — Face Retexture's skin mask then leaves the bangs out
# instead of painting them as skin. A put-on hairstyle (HairDeck / HAAR;
# owner decision 2026-12-07) gets the base body's 3 mm buzz cut in its hair
# colour (``base_body.buzz_head``) and drops bare ``"hair"`` from the
# negative; a truly bald character (no hairstyle, or off the pipeline) keeps
# ``FACE_VIEW_BALD``. ``FACE_VIEW_BALD`` is the bald clause of the shipped
# prompt (an admin override without it is used as it is); the negative loses
# its hair terms (``face_view_drop_negative``).
FACE_VIEW_BALD = "completely bald with a smooth bare scalp"
FACE_VIEW_HAIR = "the same hairstyle, hair length and hair colour as <ref 1>"
FACE_VIEW_HAIR_NEGATIVE = ("hair", "bangs", "fringe", "hair strands", "ponytail")
FACE_VIEW_BUZZ_NEGATIVE = ("hair",)

TPOSE_VIEW_PROMPT_DEFAULTS = {
    "back": TPOSE_BACK_PROMPT_DEFAULT,
    "left": TPOSE_LEFT_PROMPT_DEFAULT,
    "right": TPOSE_RIGHT_PROMPT_DEFAULT,
}
TPOSE_VIEWS_BY_BODY = {
    "humanoid": ("back", "left", "right"),
    "animal": ("front", "back", "right"),
}
# Extra views have per-character toggles and tiles, but share the T-pose
# status and debounce lane. They render inside its pass, outside REF_KINDS.
VIEW_KINDS = tuple(f"tpose_{v}" for v in dict.fromkeys(
    view for views in TPOSE_VIEWS_BY_BODY.values() for view in views))
# Framing/lighting/negatives per view. Both profiles share one use case: the
# framing question ("does the arm span fit") is identical for left and right.
TPOSE_VIEW_USE_CASES = {
    "back": "tpose_back",
    "left": "tpose_side",
    "right": "tpose_side",
}

# Expression layer of both reference renders: deliberately neutral (the
# character presets default to expressive looks, which would bake into 3D
# textures). Verbatim expression content, no style fragments.
REF_EXPRESSION_PROMPT = "neutral relaxed facial expression"

REF_KINDS = ("tpose", "pose")
_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")

_lock = threading.Lock()


@dataclass
class _Scheduled:
    """One armed debounce timer: when it was (re)armed and when it fires.
    Both are SYSTEM time (technical stamps) — the UI measures how long the
    state has persisted against them."""
    timer: threading.Timer
    scheduled_at: datetime
    due_at: datetime


# Debounce timers PER (character, kind): a kind whose auto toggle is off never
# gets a timer, and a manual trigger of one kind cancels exactly that kind's
# timer — so "scheduled" in the status is exact per image.
_pending_timers: Dict[tuple, _Scheduled] = {}
# Serialization and progress tracking are PER (character, kind): the wardrobe
# tab (default pose) and the 3D tab (T-pose) generate independently — with
# several backends the two renders genuinely run in parallel (the same backend
# still serializes in the provider queue). A second trigger for the SAME image
# queues on its lock; the equipped state is read at run time, latest wins.
_char_locks: Dict[tuple, threading.Lock] = {}
# (character, kind) -> start stamp of the render thread currently running
# (a thread queued on its kind lock counts as running: it WILL render). This
# is the ONE source of "generation in progress" — the UI polls until it
# clears instead of holding the button for a fixed timeout.
_running: Dict[tuple, datetime] = {}
# Reserve before starting a face thread, including while it waits on its lock.
_face_workers: Dict[str, int] = {}


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") if dt else None


def _cfg(key: str, default: Any = None) -> Any:
    from app.core import config
    return config.get(f"image_generation.{key}", default)


def get_tpose_prompt() -> str:
    """Humanoid mesh-input pose (A-pose): admin override
    (image_generation.tpose_prompt) or built-in."""
    override = str(_cfg("tpose_prompt", "") or "").strip()
    return override or TPOSE_PROMPT_DEFAULT


def get_face_view_prompt(character_name: Optional[str] = None) -> str:
    """Face view prompt: admin override (image_generation.face_view_prompt) or built-in.
    For a character whose face view keeps its hair (``face_keeps_hair``) the
    bald clause becomes ``FACE_VIEW_HAIR``; for one with put-on hair
    (``face_uses_buzz``) it becomes ``base_body.buzz_head``."""
    text = str(_cfg("face_view_prompt", "") or "").strip() or FACE_VIEW_PROMPT_DEFAULT
    if character_name:
        if face_keeps_hair(character_name):
            text = text.replace(FACE_VIEW_BALD, FACE_VIEW_HAIR)
        elif face_uses_buzz(character_name):
            from app.core.base_body import buzz_head
            text = text.replace(FACE_VIEW_BALD, buzz_head(character_name))
    return text


def face_keeps_hair(character_name: str, *, profile: Optional[dict] = None) -> bool:
    """Whether the face view keeps the hair: a character on the base-body
    pipeline whose hair is in the body mesh (``garment_hair.hair_in_body``)."""
    from app.core.base_body import is_base_pipeline
    from app.core.garment_hair import hair_in_body
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    return is_base_pipeline(character_name, profile=profile) and hair_in_body(character_name, profile)


def face_uses_buzz(character_name: str, *, profile: Optional[dict] = None) -> bool:
    """Whether the face view gets the base body's 3 mm buzz cut: a character
    on the base-body pipeline who wears a put-on hairstyle (HairDeck / HAAR).
    A truly bald character (no worn hairstyle, or off the pipeline) stays bald."""
    from app.core.base_body import _uses_buzz_head, is_base_pipeline
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    return is_base_pipeline(character_name, profile=profile) and _uses_buzz_head(character_name, profile)


def face_view_drop_negative(character_name: str) -> tuple:
    """The terms the face view's use-case negative loses for this character:
    ``FACE_VIEW_HAIR_NEGATIVE`` when it keeps its hair,
    ``FACE_VIEW_BUZZ_NEGATIVE`` when it uses the buzz cut, else none."""
    if face_keeps_hair(character_name):
        return FACE_VIEW_HAIR_NEGATIVE
    if face_uses_buzz(character_name):
        return FACE_VIEW_BUZZ_NEGATIVE
    return ()


def get_animal_pose_prompt() -> str:
    """Mesh-input pose for NON-humanoid characters: admin override
    (image_generation.animal_pose_prompt) or built-in."""
    override = str(_cfg("animal_pose_prompt", "") or "").strip()
    return override or ANIMAL_POSE_PROMPT_DEFAULT


def get_tpose_view_prompt(view: str) -> str:
    """Pose prompt of one extra mesh-input view: admin override
    (image_generation.tpose_<view>_prompt) or built-in."""
    override = str(_cfg(f"tpose_{view}_prompt", "") or "").strip()
    return override or TPOSE_VIEW_PROMPT_DEFAULTS.get(view, "")


def tpose_views_for_character(character_name: str) -> tuple:
    """Allowed extra views in display/render order for the body form."""
    if is_humanoid(character_name):
        return (*TPOSE_VIEWS_BY_BODY["humanoid"], "face")
    return TPOSE_VIEWS_BY_BODY["animal"]


def get_animal_view_prompt(view: str) -> str:
    """Animal view pose: admin override or built-in default."""
    override = str(_cfg(f"animal_{view}_prompt", "") or "").strip()
    return override or ANIMAL_VIEW_PROMPT_DEFAULTS.get(view, "")


def enabled_tpose_views(character_name: str) -> tuple:
    """Enabled body-form views: animals default on, humanoids default off."""
    enabled = get_view_kinds(character_name)
    return tuple(v for v in tpose_views_for_character(character_name) if enabled.get(v))


def is_humanoid(character_name: str, *, profile=None, config=None) -> bool:
    """Template feature flag; unknown characters count as humanoid."""
    try:
        from app.models.character_template import is_feature_enabled
        return bool(is_feature_enabled(character_name, "humanoid", profile=profile, config=config))
    except Exception:
        return True


def _enabled() -> bool:
    val = _cfg("model_ref_renders_enabled", True)
    return bool(True if val is None else val)


def auto_renders_enabled() -> bool:
    """The world switch of the automatic outfit renders
    (``model_ref_renders_enabled``, absent = on) — the public reader for
    callers outside this module (the World Dev media gate)."""
    return _enabled()


def _tpose_size() -> tuple:
    """(width, height) of the mesh-input pose render — square by default. The
    arms held away from the body widen the figure, and the portrait outfit
    format used to crop the hands of the former T-pose."""
    def _px(key: str, fallback: int) -> int:
        try:
            val = int(_cfg(key, 0) or 0)
        except (TypeError, ValueError):
            val = 0
        return val if val > 0 else fallback
    return _px("tpose_image_width", 1024), _px("tpose_image_height", 1024)


def _debounce_seconds() -> float:
    try:
        val = int(_cfg("model_ref_debounce_seconds", 0) or 0)
    except (TypeError, ValueError):
        val = 0
    return float(val) if val > 0 else 60.0


def get_auto_kinds(character_name: str) -> Dict[str, bool]:
    """Per-character, per-image toggles for the automatic outfit-change
    render (profile field ``model_ref_auto``; missing key = enabled)."""
    from app.models.character import get_character_profile
    try:
        raw = (get_character_profile(character_name) or {}).get("model_ref_auto") or {}
    except Exception:
        raw = {}
    return {k: bool(raw.get(k, True)) for k in REF_KINDS}


def set_auto_kinds(character_name: str, updates: Dict[str, Any]) -> Dict[str, bool]:
    """Merges per-image auto-render toggles into the character profile."""
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    # Read AND write under the per-character profile lock (DATA-3): the save
    # rewrites the whole profile_json blob. Leaf span.
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        current = profile.get("model_ref_auto") or {}
        merged = {k: bool(current.get(k, True)) for k in REF_KINDS}
        for key, val in (updates or {}).items():
            if key in REF_KINDS:
                merged[key] = bool(val)
        profile["model_ref_auto"] = merged
        save_character_profile(character_name, profile)
    return merged


def get_view_kinds(character_name: str) -> Dict[str, bool]:
    """Per-character, per-view toggles for the extra T-pose renders that feed
    multi-view img2mesh (profile field ``model_ref_views``; missing key =
    on for animals, off for humanoids)."""
    from app.models.character import get_character_profile
    try:
        raw = (get_character_profile(character_name) or {}).get("model_ref_views") or {}
    except Exception:
        raw = {}
    default = not is_humanoid(character_name)
    return {k: bool(raw.get(k, default)) for k in tpose_views_for_character(character_name)}


def set_view_kinds(character_name: str, updates: Dict[str, Any]) -> Dict[str, bool]:
    """Merges per-view toggles for the extra T-pose renders into the character
    profile."""
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    # Read AND write under the per-character profile lock (DATA-3), same leaf
    # span as ``set_auto_kinds``.
    views = tpose_views_for_character(character_name)
    if any(key not in views for key in (updates or {})):
        raise ValueError("Unknown T-pose view for character body form")
    default = not is_humanoid(character_name)
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        current = profile.get("model_ref_views") or {}
        merged = {k: bool(current.get(k, default)) for k in views}
        for key, val in (updates or {}).items():
            if key in views:
                merged[key] = bool(val)
        profile["model_ref_views"] = merged
        save_character_profile(character_name, profile)
    return merged


def get_model_refs_dir(character_name: str) -> Path:
    """Reference-render directory (see get_character_images_dir for the
    base-dir existence gate that avoids ghost dirs on read paths)."""
    from app.models.character import get_character_dir
    base = get_character_dir(character_name)
    refs_dir = base / "model_refs"
    if base.exists():
        refs_dir.mkdir(parents=True, exist_ok=True)
    return refs_dir


def checked_reference_override(character_name: str, raw: str) -> str:
    """``raw`` as an absolute path when it names an existing file inside the
    character's model_refs directory, its garment images
    (``garments/images/`` — the ghost edit references the haired image) or
    its current profile, else "" (logged). The image service takes a
    reference override only through this gate — the value arrives in a JSON
    tool input, and a path outside would upload any server file to a
    backend."""
    from app.models.character import get_character_dir
    try:
        root = get_character_dir(character_name).resolve()
        refs_dir = root / "model_refs"
        garment_images = root / "garments" / "images"
        path = Path(raw).resolve()
        if path.is_file() and (path.is_relative_to(refs_dir) or path.is_relative_to(garment_images) or (
                path.is_relative_to(root / "images") and path == current_profile_image(character_name))):
            return str(path)
    except (OSError, ValueError):
        pass
    logger.warning("Reference override for %s ignored (not a model ref or current profile): %s",
                   character_name, raw)
    return ""


def state_fingerprint(character_name: str) -> str:
    """8-hex fingerprint of the triggered image-modifier state, "" when no
    ``image_modifier`` directive is active.

    Used by ordinary pose references, not neutral mesh inputs or expressions.
    Sorting directives makes their fingerprint independent of trigger order.
    """
    import hashlib
    try:
        from app.core.prompt_filters import collect_image_modifiers
        replacements, additive = collect_image_modifiers(character_name)
        lines = sorted([f"{a}->{b}" for a, b in replacements] + list(additive))
        if not lines:
            return ""
        return hashlib.md5("\n".join(lines).encode()).hexdigest()[:8]
    except Exception:  # noqa: BLE001
        return ""


def neutral_signature(signature: str) -> str:
    """Outfit-only base of a signature (state suffix stripped, if any)."""
    return (signature or "").split("-s", 1)[0].split("-p", 1)[0]


def outfit_signature_raw(equipped_pieces: Optional[Dict[str, str]],
                         equipped_items: Optional[list],
                         character_name: str = "", *, profile: Optional[Dict[str, Any]] = None,
                         piece_state: Optional[Dict[str, str]] = None) -> str:
    """The RAW string that identifies one worn outfit — what
    :func:`outfit_signature` hashes, and the ONE description of "the same
    outfit combination" in this codebase.

    The stably sorted equipped state
    (``expression_regen._equipped_signature``). When NOTHING structured is
    worn the character can still be dressed: a template without an outfit
    system (a temporary NPC) renders the profile's free-text
    ``outfit_description``, so that text has to identify the outfit too —
    otherwise every such character in the world shares one signature and the
    first one's T-pose render and mesh get served to all of them.

    The free-text branch returns ``render_outfit(...)["full"]``, EXACTLY what
    the image prompt is built from: ``outfit_renderer.undressed_text`` for an undressed
    character (``outfit_worn`` false) and "" when no text is set. Undressed
    therefore has a signature of its own — it renders a different picture
    than the dressed one and must not share its cache entry.

    Expression snapshots use this same raw outfit identity together with their
    selected set/member and fixed render contract.

    ``piece_state`` (``{item_id: "open"}``): the open pieces of the outfit
    (plan 2026-11-12-unified-worn-pieces D-A1) — None = all closed, never read
    from a profile here; callers pass ``outfit_options.piece_states(profile,
    pieces)``. Only an open piece changes the string (``open:<ids>``).
    """
    from app.core.expression_regen import _equipped_signature
    raw = _equipped_signature(equipped_pieces, equipped_items, piece_state)
    if raw and (profile is not None or character_name):
        # A temporary NPC's free-text wardrobe renders its text and never its structured leftovers
        # (``render_outfit`` drops them), so they must not sign either — else dressed and undressed share one key.
        try:
            from app.core.outfit_renderer import is_free_text_npc
            if profile is None:
                from app.models.character import get_character_profile
                profile = get_character_profile(character_name) or {}
            if is_free_text_npc(profile):
                raw = ""
        except Exception:  # noqa: BLE001 — an unreadable profile keeps the structured key
            pass
    if not raw and character_name:
        try:
            from app.core.outfit_renderer import render_outfit
            raw = render_outfit(profile=profile, character_name=character_name if profile is None else "",
                                equipped_pieces={},
                                equipped_items=[]).get("full", "") or ""
        except Exception:  # noqa: BLE001 — an unreadable profile must not
            raw = ""       # break signing; the bare key still renders
    return raw


def outfit_signature(equipped_pieces: Optional[Dict[str, str]],
                     equipped_items: Optional[list],
                     character_name: str = "",
                     piece_state: Optional[Dict[str, str]] = None) -> str:
    """The 12-hex outfit key of the per-outfit render caches — the ONE rule
    both caches (``model_refs/``, ``model3d/``) and the cache GC judge an
    entry by.

    md5[:12] of :func:`outfit_signature_raw`, and nothing else: the bare case
    keeps its historical md5("") key. ``piece_state`` as in
    :func:`outfit_signature_raw` (None = all closed).
    """
    import hashlib
    raw = outfit_signature_raw(equipped_pieces, equipped_items, character_name, piece_state=piece_state)
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def mesh_variant(character_name, pieces=None, profile=None):
    """Stable token for exposed, active slot parts; empty preserves historical keys."""
    from app.core.body_slots import slots_for_character, mesh_part_active, is_slot_exposed, mesh_variant_token
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    profile = dict(profile)
    if pieces is not None:
        profile["equipped_pieces"] = pieces
    return "".join(mesh_variant_token(slot) for slot in sorted(
        slots_for_character(character_name, profile=profile), key=lambda slot: (slot.package_id, slot.id))
        if mesh_part_active(slot, profile) and is_slot_exposed(slot, profile))


#: Opens the mesh-items token (``mesh_items_token``).
MESH_ITEMS_PREFIX = "|meshitems:"


def mesh_items_token(character_name, pieces=None, profile=None) -> str:
    """The mesh-input token of the own-mesh outfit pieces worn in ``pieces``
    (``{slot: item id}``, default: the profile's ``equipped_pieces``; plan
    ``2026-11-09-base-body-phase5-mesh-items.md`` Task 4) — a sibling of
    ``mesh_variant``, hashed after it by ``mesh_signature`` and recorded in
    the mesh-input sidecars as ``mesh_token``.

    ``""`` — the signature stays byte-identical to the one before own-mesh
    pieces — unless the character is on the base-body pipeline and at least
    one worn piece has the item mode ``own_mesh``
    (``outfit_piece.mesh_mode``, ``garment_set.mesh_mode_of``). Then
    ``|meshitems:<sorted own-mesh ids>|worn:<slot>=<id>;…`` over the FULL
    pieces: a piece hidden under a mesh dress (``covers``) shows as texture
    once the dress is a mesh, so it must count even though the outfit
    signature's visibility normalisation drops it. A mode change to or from
    ``own_mesh`` changes the token, so the mesh-input images and the outfit
    model of the new state get keys of their own (never a painted dress
    under a mesh dress).

    Cheap first pass: without an own-mesh piece (item definitions from the
    cached snapshot) no profile is read."""
    from app.core.garment_set import ACCESSORY, OWN_MESH_PIECE_KINDS, garment_kind_of, mesh_mode_of
    from app.core.motion_item_cache import item_snapshot
    if pieces is None:
        if profile is None:
            from app.models.character import get_character_profile
            profile = get_character_profile(character_name) or {}
        pieces = profile.get("equipped_pieces") or {}
    worn = {str(slot): str(iid).strip() for slot, iid in (pieces or {}).items() if iid and str(iid).strip()}
    if not worn:
        return ""
    items = item_snapshot() or {}
    # An accessory (Ruling A118) is left out of the texture like an own-mesh piece: same token, so switching a
    # piece between own mesh and accessory keeps the outfit's signature (0 hub jobs).
    flagged = sorted({iid for iid in worn.values() if garment_kind_of(items.get(iid)) in OWN_MESH_PIECE_KINDS
                      or mesh_mode_of(items.get(iid)) == ACCESSORY})
    if not flagged:
        return ""
    from app.core.base_body import is_base_pipeline
    if not is_base_pipeline(character_name, profile=profile):
        return ""
    return (MESH_ITEMS_PREFIX + ",".join(flagged) + "|worn:"
            + ";".join(f"{slot}={worn[slot]}" for slot in sorted(worn)))


def mesh_signature(pieces, items, character_name, variant, mesh_items="", piece_state=None, profile=None):
    """Hash the ordinary outfit plus a recorded mesh variant and mesh-items
    token (``mesh_items_token``; "" keeps every key from before own-mesh
    pieces), including for cache GC. ``piece_state`` as in
    :func:`outfit_signature_raw` (None = all closed); ``profile`` None = the stored one."""
    import hashlib
    raw = (outfit_signature_raw(pieces, items, character_name, profile=profile, piece_state=piece_state)
           + variant + (mesh_items or ""))
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def current_outfit_state(character_name: str) -> tuple:
    """THE mesh-input signature: worn outfit plus exposed procedural part
    variant plus the own-mesh pieces' token (``mesh_items_token``).

    Expression, preview and ordinary pose keys use outfit_signature instead.
    """
    from app.models.inventory import get_equipped_pieces, get_equipped_items
    pieces = get_equipped_pieces(character_name)
    items = get_equipped_items(character_name)
    if pieces or items:
        # Ruling A13b: a free-text wardrobe wears its text only — structured leftovers neither render nor sign.
        from app.core.outfit_renderer import is_free_text_npc
        from app.models.character import get_character_profile
        if is_free_text_npc(get_character_profile(character_name) or {}):
            pieces, items = {}, []
    sig = mesh_signature(pieces, items, character_name, mesh_variant(character_name, pieces),
                         mesh_items_token(character_name, pieces),
                         piece_state=live_piece_state(character_name, pieces))
    return pieces, items, sig


def free_text_dressed_profile(profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A copy of a temporary NPC's free-text profile (``outfit_renderer.is_free_text_npc``) wearing its outfit
    text (``outfit_worn`` True, nothing structured worn) — None for any other profile or without an outfit text.
    Ruling A13b: an undressed temporary NPC still owns its DRESSED figure; the artefact GC keeps it by this."""
    from app.core.outfit_renderer import is_free_text_npc
    if not is_free_text_npc(profile) or not str((profile or {}).get("outfit_description") or "").strip():
        return None
    dressed = dict(profile)
    dressed["outfit_worn"] = True
    dressed["equipped_pieces"] = {}
    dressed["equipped_items"] = []
    return dressed


def free_text_dressed_signature(character_name: str, profile: Dict[str, Any]) -> str:
    """The mesh-input signature (``current_outfit_state``'s rule) of a free-text wardrobe's DRESSED state
    (``free_text_dressed_profile``), "" when the profile is no free-text wardrobe with an outfit text."""
    import hashlib
    dressed = free_text_dressed_profile(profile)
    if dressed is None:
        return ""
    raw = (outfit_signature_raw({}, [], character_name, profile=dressed)
           + mesh_variant(character_name, {}, dressed))
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def live_piece_state(character_name: str, pieces: Optional[Dict[str, str]] = None,
                     profile: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """The character's open pieces among ``pieces`` (default: the worn ones) — what the signers take as
    ``piece_state`` for the LIVE outfit (``outfit_options.piece_states``)."""
    from app.core.outfit_options import piece_states
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    return piece_states(profile, pieces)


def pose_reference_signature(character_name: str, signature: str) -> str:
    """Ordinary pose references retain state identity, separate from mesh inputs."""
    fp = state_fingerprint(character_name)
    return f"{neutral_signature(signature)}-p{fp}" if fp else neutral_signature(signature)


def is_state_fork(signature: str) -> bool:
    """Retired mesh/T-pose fork; read only for rejection and garbage collection."""
    return "-s" in (signature or "")


def find_ref_image(character_name: str, kind: str,
                   signature: Optional[str] = None) -> Optional[Path]:
    """Path of the stored render of this kind for the given outfit
    combination (default: the currently worn one), or None.

    ``signature=None`` means "what should be shown right now" and falls
    back to the neutral entry of the same outfit when the state variant is
    not rendered yet. An EXPLICIT signature is matched exactly — the
    generation skip-check must not mistake the neutral render for the
    state variant it is about to produce."""
    if kind == "face_view":
        path = get_model_refs_dir(character_name) / "face_view.png"
        return path if path.is_file() else None
    if kind not in REF_KINDS and kind not in VIEW_KINDS:
        return None
    if kind != "pose" and (is_state_fork(signature) or "-p" in (signature or "")):
        return None
    candidates = [signature]
    if signature is None:
        try:
            pieces, items, sig = current_outfit_state(character_name)
            if kind == "pose":
                sig = outfit_signature(pieces, items, character_name,
                                       piece_state=live_piece_state(character_name, pieces))
        except Exception:
            return None
        candidates = [pose_reference_signature(character_name, sig), sig] if kind == "pose" else [sig]
    from app.models.character import get_character_dir
    refs_dir = get_character_dir(character_name) / "model_refs"
    for sig in candidates:
        for ext in _IMAGE_EXTS:
            p = refs_dir / f"{kind}_{sig}{ext}"
            if p.exists():
                return p
    return None


def _cleanup_legacy(refs_dir: Path, kind: str) -> None:
    """Drops leftovers of the retired fixed-name scheme ({kind}.ext). The
    per-combination cache itself is NOT pruned — its size is naturally
    bounded by the number of outfit combinations actually worn."""
    for ext in _IMAGE_EXTS + (".json",):
        legacy = refs_dir / f"{kind}{ext}"
        if legacy.exists():
            legacy.unlink()


def invalidate_refs_for_item(character_name: str, item_id: str) -> Set[str]:
    """Drops every reference render whose manifest contains this item.

    The outfit signature is built from the item IDs, not from what they
    LOOK like (``outfit_signature_raw``) — deliberately, so that editing a
    piece's name or price costs no GPU minute and every existing cache entry
    of every world stays valid. The price of that rule is this function: when
    a field that DOES reach the render changes (``prompt_fragment`` — the one
    item field the outfit prompt is built from, see
    ``outfit_renderer.render_outfit``), the entries have to be dropped
    actively, because the signature cannot notice it and the cache GC judges
    them valid (their pieces still exist and still re-sign to the same hash).

    Returns the signatures purged — ordinary pose state variants count
    as their own entry, exactly as they are stored.
    """
    out: Set[str] = set()
    if not item_id:
        return out
    from app.core.outfit_cache_gc import REF_PREFIXES, read_manifest
    refs_dir = get_model_refs_dir(character_name)
    if not refs_dir.exists():
        return out
    # The base-body back drafts (base_body.DRAFT_DIR) record their outfit too.
    for sidecar in sorted(refs_dir.glob("*.json")) + sorted((refs_dir / "drafts").glob("*.json")):
        if sidecar.stem == "face_view":
            continue
        manifest = read_manifest(sidecar)
        if manifest is None:
            continue  # nothing recorded — never delete on a guess
        if item_id not in (set(manifest["pieces"].values())
                           | set(manifest["items"])):
            continue
        stem = sidecar.stem
        for prefix in REF_PREFIXES:
            if stem.startswith(prefix):
                out.add(stem[len(prefix):])
                break
        for ext in _IMAGE_EXTS:
            img = sidecar.with_suffix(ext)
            if img.exists():
                try:
                    img.unlink()
                except OSError as e:
                    logger.warning("Ref invalidation %s: %s not removed: %s",
                                   character_name, img.name, e)
        try:
            sidecar.unlink()
        except OSError as e:
            logger.warning("Ref invalidation %s: %s not removed: %s",
                           character_name, sidecar.name, e)
    if out:
        logger.info("Ref invalidation %s: item %s -> %d combination(s) dropped",
                    character_name, item_id, len(out))
    return out


def _read_sidecar(path: Path) -> Dict[str, Any]:
    import json
    try:
        meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def image_tile_meta(path: Optional[Path], meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """What an image tile of the character tabs shows beside the picture:
    ``model`` — the sidecar's ``model``, else its ``service``; left out when
    neither is there (an older render) — and ``created_at`` — the sidecar's
    stamp, else the file's mtime as an aware UTC ISO stamp; left out when
    the file is gone. ``meta``: the sidecar when the caller already read it.
    The pixel size is not here: the tile reads it off the loaded bitmap."""
    if path is None:
        return {}
    if meta is None:
        meta = _read_sidecar(path)
    out: Dict[str, Any] = {}
    model = str(meta.get("model") or meta.get("service") or "").strip()
    if model:
        out["model"] = model
    created = str(meta.get("created_at") or "").strip()
    if not created:
        try:
            from datetime import timezone
            created = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds")
        except OSError:
            created = ""
    if created:
        out["created_at"] = created
    return out


def _ref_info(path: Optional[Path], view: str = "") -> Optional[Dict[str, Any]]:
    """UI info for one stored render: filename, what its sidecar knows and
    the tile meta (``image_tile_meta``: model, creation time). A side
    ``view`` (left / right) also carries ``facing`` (``view_facing.tile_state``,
    Ruling A91)."""
    if not path:
        return None
    meta = _read_sidecar(path)
    info: Dict[str, Any] = {"filename": path.name, "created_at": "",
                            "prompt": meta.get("prompt", ""), "backend": meta.get("service", "")}
    info.update(image_tile_meta(path, meta))
    # A base-body dressed back kept although its fit checks failed.
    warning = (meta.get("fit_gate") or {}).get("warning") if isinstance(meta.get("fit_gate"), dict) else None
    if warning:
        info["warning"] = warning
    if view in ("left", "right"):
        try:
            from app.core import view_facing
            info["facing"] = view_facing.tile_state(view, path)
        except Exception:  # noqa: BLE001 — the info stays served
            logger.exception("Facing of %s failed", path)
    return info


def get_model_refs_info(character_name: str) -> Dict[str, Any]:
    """Per-kind info for the UI — always for the CURRENTLY worn outfit
    combination (filename + sidecar meta, or None if not rendered yet).

    ``views`` carries ALL extra T-pose views of the character body form as
    ``{"enabled": bool, "info": <info|None>}``: the
    UI needs every view to render its checkbox, the switched-off ones
    included. Mesh views ride with "tpose"; the profile-based face view has
    its own status lane and the outfit-independent ``face_view`` payload.

    A humanoid on the base-body pipeline (``pipeline: true``) has only the
    dressed back — plus left and right with the world setting
    ``base_body.dressed_side_views`` — as extra outfit views
    (``base_body.dressed_views()``; always enabled, no toggle),
    ``drafts``: ``{view: info of its draft | None}`` for each of those views
    (served as kind ``tpose_<view>_draft``), ``build``: ``{running, step}``
    of the character's Build (``figure_build.state``; ruling F16) and
    ``dressed_source``: where a view's render comes from now
    (``base_body.dressed_view_source`` — an edit or a copy of the shape's
    view; Ruling A70), None when it could not be judged."""
    try:
        _, _, signature = current_outfit_state(character_name)
    except Exception:
        signature = ""
    out: Dict[str, Any] = {"signature": signature}
    for kind in REF_KINDS:
        path = find_ref_image(character_name, kind) if signature else None
        out[kind] = _ref_info(path)
    views: Dict[str, Any] = {}
    enabled = set(enabled_tpose_views(character_name))
    from app.core import base_body
    pipeline = base_body.is_base_pipeline(character_name)
    out["pipeline"] = pipeline
    dressed = base_body.dressed_views() if pipeline else ()
    for view in tpose_views_for_character(character_name):
        if view == "face" or (pipeline and view not in dressed):
            continue
        path = (find_ref_image(character_name, f"tpose_{view}", signature)
                if signature else None)
        views[view] = {"enabled": pipeline or view in enabled, "info": _ref_info(path, view)}
    if pipeline:
        out["drafts"] = {view: _ref_info(base_body.draft_path(character_name, view, signature)
                                         if signature else None)
                         for view in dressed if view in base_body.DRAFT_VIEWS}
        # Ruling F16: the Figure tab's Dressed views show a running Build (it renders these views; a manual render
        # is refused).
        from app.core import figure_build
        build = figure_build.state(character_name)
        out["build"] = {"running": bool(build.get("running")),
                        "step": str((build.get("step") or {}).get("label") or "")}
        # Ruling A70: what a view's Regenerate does now — an edit (1 image job) or a copy of the shape's view (none).
        try:
            out["dressed_source"] = base_body.dressed_view_source(character_name)
        except Exception as e:  # noqa: BLE001 — the info stays served; the buttons then name no source
            logger.warning("Dressed view source of %s unknown: %s", character_name, e)
            out["dressed_source"] = None
    # Ruling A91: both side views facing the same edge — one of them is wrong; what a Mirror makes due.
    from app.core import view_facing
    sides = {v: (find_ref_image(character_name, f"tpose_{v}", signature) if signature and v in views else None)
             for v in view_facing.SIDE_VIEWS}   # only the side views the tab shows
    out["facing_pair"] = view_facing.pair_state(sides["left"], sides["right"])
    out["mirror_followup"] = (outfit_mirror_followup(character_name, signature, pipeline=pipeline,
                                                     source=out.get("dressed_source"))
                              if any(sides.values()) else None)
    if is_humanoid(character_name):
        face = face_view_info(character_name)
        out["face_view"] = face
        views["face"] = {"enabled": "face" in enabled,
                         "info": _ref_info(find_ref_image(character_name, "face_view"))}
    out["views"] = views
    out["auto"] = get_auto_kinds(character_name)
    out["status"] = get_render_status(character_name)
    # The server clock the stamps in ``status`` were taken on — the UI
    # measures state ages against THIS, not against the browser's clock.
    from app.core.timeutils import utc_now
    out["now"] = _iso(utc_now())
    return out


#: ``outfit_mirror_followup`` kinds (Ruling A91): what a Mirror of a dressed side view makes due.
MIRROR_COPY = "copy"              # on the pipeline: a copy of the body's view (A224) — mirror that view
MIRROR_MODEL = "model"            # off the pipeline: the stored 3D model keeps the old view until made again
MIRROR_NO_MODEL = "no_model"      # off the pipeline, no 3D model of this outfit yet
MIRROR_COPY_REFUSED = "This view is a copy of the body's view — mirror the body's view instead"
MIRROR_BUSY = "This outfit's views or 3D model are being made right now — mirror when that is done"


def outfit_mirror_followup(character_name: str, signature: str, *, pipeline: bool,
                           source: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """``{kind, jobs}`` of a dressed side view's Mirror (one answer for both sides; the mirror itself costs
    no image job). On the pipeline: ``copy`` — the views are copies of the body's views (A224,
    ``base_body.dressed_view_source``). Off it: ``model`` with the hub jobs of making the outfit's 3D model
    again (``model3d.mesh_hub_stages``), ``no_model`` without one. Never raises."""
    if pipeline:
        return {"kind": MIRROR_COPY, "jobs": 0}
    try:
        from app.core import model3d
        if not signature or model3d.find_model3d(character_name, signature) is None:
            return {"kind": MIRROR_NO_MODEL, "jobs": 0}
        return {"kind": MIRROR_MODEL, "jobs": len(model3d.mesh_hub_stages(character_name, signature))}
    except Exception:  # noqa: BLE001 — an estimate, never a failure
        logger.debug("Mirror follow-up of %s unknown", character_name, exc_info=True)
        return {"kind": MIRROR_MODEL, "jobs": None}


def mirror_outfit_view(character_name: str, view: str) -> Dict[str, Any]:
    """The Figure tab's Dressed views "Mirror" of a side view of the outfit worn now (Ruling A91):
    ``view_facing.toggle_mirror`` of ``tpose_<view>_<signature>`` — mirrored, or turned back to its original.
    Returns ``{mirrored, info}`` (``info`` = the tile's new ``_ref_info``). Raises ``ValueError`` for another
    view or a view that is a copy of the body's view (``MIRROR_COPY_REFUSED``), ``FileNotFoundError``
    without a stored view, ``base_body.MirrorRefused`` while the outfit's views render, its Build or a 3D run
    of the character goes."""
    from app.core import base_body, figure_build, model3d, view_facing
    if view not in view_facing.SIDE_VIEWS:
        raise ValueError(base_body.MIRROR_SIDES_ONLY)
    status = get_render_status(character_name).get("tpose") or {}   # the extra views render in the T-pose pass
    if (status.get("running") or figure_build.running(character_name)
            or model3d.generation_running(character_name)):
        raise base_body.MirrorRefused(MIRROR_BUSY)
    _, _, signature = current_outfit_state(character_name)
    if base_body.is_base_pipeline(character_name):
        source = base_body.dressed_view_source(character_name)
        if isinstance(source, dict) and source.get("source") in ("shape", "plain"):
            raise ValueError(MIRROR_COPY_REFUSED)
    path = find_ref_image(character_name, f"tpose_{view}", signature) if signature else None
    if path is None:
        raise FileNotFoundError(f"No stored {view} view of this outfit")
    result = view_facing.toggle_mirror(path)
    return {"mirrored": result["mirrored"], "info": _ref_info(path, view)}


def get_render_status(character_name: str) -> Dict[str, Dict[str, Any]]:
    """Per kind, what is happening to its render RIGHT NOW::

        {"running": bool,      # a render thread exists for this kind
         "started_at": iso,    # ... since when (None when not running)
         "scheduled": bool,    # a debounce timer is armed for this kind
         "scheduled_at": iso,  # ... since when (re-armed by every mutation)
         "due_at": iso}        # ... and when it fires

    Running and scheduled may both be true (outfit changed during a render).
    All stamps are SYSTEM time via ``utc_now``. A running render of one image
    must not lock the other tab's button, hence per kind."""
    status: Dict[str, Dict[str, Any]] = {}
    with _lock:
        for kind in (*REF_KINDS, "face_view"):
            key = (character_name, kind)
            started = _running.get(key)
            sched = _pending_timers.get(key)
            status[kind] = {
                "running": started is not None,
                "started_at": _iso(started),
                "scheduled": sched is not None,
                "scheduled_at": _iso(sched.scheduled_at) if sched else None,
                "due_at": _iso(sched.due_at) if sched else None,
            }
    return status


def generate_model_ref_images(character_name: str,
                              kinds: Optional[tuple] = None,
                              force: bool = False, *,
                              pieces: Optional[Dict[str, str]] = None,
                              items: Optional[list] = None,
                              signature: Optional[str] = None,
                              tpose_view: Optional[str] = None,
                              raise_load: bool = False
                              ) -> Dict[str, Optional[str]]:
    """Render the reference images sequentially (the image queue serializes
    per backend anyway). Blocking — call from a worker thread.

    Cached per outfit combination: kinds whose render for the CURRENT
    combination already exists are skipped unless ``force`` — switching
    back to a known outfit costs no GPU run. ``kinds`` None = exactly what
    the automatic outfit-change trigger would render (per-character
    toggles).

    ``pieces``/``items``/``signature`` render a GIVEN combination instead of
    the worn one (the outfit batch pre-warms combinations without dressing
    the character). All three or none — a partial override would key the
    cache on a signature that does not describe the rendered pieces.
    Everything downstream (cache skip, output stem, prompt chain) is
    identical, so an overridden run is indistinguishable from a worn one.

    The "tpose" kind additionally renders the extra views switched on for
    this character (views depend on its body form) as
    ``tpose_<view>_<signature>``: multi-view mesh inputs. The optional
    face view uses its own per-character profile-based lane.
    They ride along with the main render — the kind counts as cached only
    once every enabled view exists too, and an already rendered main image
    is then reused instead of being generated again. A failing view is
    logged and skipped; only the main render is essential.

    ``tpose_view`` selects main or one body-form view for a manual render.
    An extra view reuses the cached main even with ``force=True``; it never
    regenerates another view. Without a cached main it raises ValueError.

    A humanoid on the base-body pipeline gets its "tpose" kind from
    ``base_body.generate_dressed_images`` instead: the dressed front and
    back (and the sides with ``base_body.dressed_side_views``) into the same
    files (``tpose_view`` "main" = front, "back" = the back alone; a side
    view while the sides are off is a ValueError there). ``raise_load`` is
    handed to that call only (``generate_dressed_images``: load raised, not
    recorded as a failure); every other render keeps None on failure."""
    from app.core.expression_regen import render_character_image
    from app.core.expression_pose_maps import default_pose_prompt

    if tpose_view is not None and tpose_view not in ("main", *tpose_views_for_character(character_name)):
        raise ValueError("Unknown T-pose view")
    override = (pieces, items, signature)
    if any(o is not None for o in override) and any(o is None for o in override):
        raise ValueError(
            "generate_model_ref_images: pieces, items and signature must be "
            "given together (or none of them)")
    # Mesh inputs remain neutral; ordinary pose references retain state identity.

    if kinds is None:
        auto = get_auto_kinds(character_name)
        kinds = tuple(k for k in REF_KINDS if auto.get(k))
    else:
        kinds = tuple(k for k in kinds if k in REF_KINDS)
    if not kinds:
        return {}

    if signature is None:
        pieces, items, signature = current_outfit_state(character_name)
    if is_state_fork(signature) or "-p" in signature:
        raise ValueError("Mesh-input signatures must be neutral outfit signatures")
    from app.models.character import get_character_profile
    from copy import deepcopy
    mesh_profile = deepcopy(get_character_profile(character_name) or {})
    mesh_profile["equipped_pieces"] = dict(pieces or {})
    from app.core.body_slots import slots_for_character
    if (any(slot.mesh_part for slot in slots_for_character(character_name, profile=mesh_profile))
            and mesh_signature(pieces, items, character_name,
                               mesh_variant(character_name, pieces, mesh_profile),
                               mesh_items_token(character_name, pieces, mesh_profile),
                               piece_state=live_piece_state(character_name, pieces, mesh_profile)) != signature):
        logger.info("Skipping superseded mesh input for %s (%s)", character_name, signature)
        return {}
    neutral = signature
    signatures = {"tpose": signature, "pose": signature}
    # Non-humanoid characters get their own mesh-input pose (a T-pose makes no
    # sense on four legs) and their own framing use case. Their default-pose
    # ref carries NO human pose template either — the empty override lets the
    # renderer fall back to the animal's own anatomy. Read BEFORE the cache
    # skip: it decides whether the extra views count into it.
    humanoid = is_humanoid(character_name)
    if tpose_view == "face":
        face_path = generate_face_view(character_name, force=force)
        return {"face_view": str(face_path) if face_path else None}
    if "tpose" in kinds and humanoid and tpose_view is None and get_view_kinds(character_name).get("face"):
        # Independent lane: queued GPU work or a face failure cannot delay the T-pose.
        _start_face_view(character_name, force=False)
    # Base-body pipeline: the outfit's mesh inputs are the dressed front and
    # back made from the base-body views (independent of the view toggles),
    # not fresh renders.
    # The default-pose ref ("pose") keeps its own path below.
    base_results: Dict[str, Optional[str]] = {}
    if "tpose" in kinds and humanoid:
        from app.core.base_body import generate_dressed_images, is_base_pipeline
        if is_base_pipeline(character_name):
            base_results = generate_dressed_images(
                character_name, pieces=pieces, items=items, signature=signature, force=force,
                view=None if tpose_view is None else "front" if tpose_view == "main" else tpose_view,
                **({"raise_load": True} if raise_load else {}))
            kinds = tuple(k for k in kinds if k != "tpose")
            if not kinds:
                return base_results
    views = tuple(v for v in enabled_tpose_views(character_name) if v != "face")
    if tpose_view is not None:
        views = () if tpose_view == "main" else (tpose_view,)
        if tpose_view != "main" and (
                not find_ref_image(character_name, "tpose", signature)):
            raise ValueError("An extra T-pose view requires an existing main render")
    if not force:
        cached = tuple(k for k in kinds
                       if k != "pose" and find_ref_image(character_name, k, signatures[k])
                       and (k != "tpose"
                            or all(find_ref_image(character_name,
                                                  f"tpose_{v}", signature)
                                   for v in views)))
        if cached:
            logger.info("Model refs for %s: combination %s already rendered (%s)",
                        character_name, signature, ", ".join(cached))
        kinds = tuple(k for k in kinds if k not in cached)
    if not kinds:
        return base_results

    refs_dir = get_model_refs_dir(character_name)
    prompts = {
        "tpose": get_tpose_prompt() if humanoid else get_animal_pose_prompt(),
        "pose": default_pose_prompt() if humanoid else "",
    }
    results: Dict[str, Optional[str]] = dict(base_results)

    from contextlib import ExitStack
    from app.core.prompt_filters import image_modifier_snapshot
    modifier_scope = ExitStack()

    # No own task tracking here: the image service tracks every render as its
    # own queue task already — a wrapper would show a SECOND header task for
    # one image. Progress for the UI comes from the per-kind running stamp.
    try:
        for kind in kinds:
            modifier_scope.close()
            if kind == "pose":
                modifier_scope.enter_context(image_modifier_snapshot(character_name))
            signature = (pose_reference_signature(
                character_name, outfit_signature(pieces, items, character_name,
                                                 piece_state=live_piece_state(character_name, pieces, mesh_profile)))
                         if kind == "pose" else neutral)
            if kind == "pose" and not force and find_ref_image(character_name, kind, signature):
                continue
            # T-pose: the pose leads the prompt (prompt_prefix) instead of
            # trailing a long outfit description — trailing pose text gets
            # too little weight and the render drifts into an A-pose. The
            # default-pose ref keeps the canonical content order.
            _tpose = kind == "tpose"
            _w, _h = _tpose_size() if _tpose else (None, None)
            # A kind only reaches this loop when something is missing — for
            # "tpose" that may be an extra view alone, and then the existing
            # main render is reused instead of burning a second GPU run.
            path: Optional[Path] = (
                None if force and tpose_view in (None, "main")
                else find_ref_image(character_name, kind, signature))
            if path is None:
                path = render_character_image(
                    character_name,
                    equipped_pieces=pieces, equipped_items=items,
                    prompt_prefix=prompts[kind] if _tpose else "",
                    pose_prompt="" if _tpose else prompts[kind],
                    expression_prompt=REF_EXPRESSION_PROMPT,
                    # The mesh-input render has its own style (flat shadowless
                    # light, full-body framing) — humanoid vs animal framing
                    # differ; the default-pose ref shares "outfit".
                    image_use_case=("tpose" if humanoid else "tpose_animal") if _tpose else "outfit",
                    # ... and its own aspect: the portrait outfit format cuts the
                    # outstretched hands off at the edges.
                    override_width=_w, override_height=_h,
                    output_stem=refs_dir / f"{kind}_{signature}",
                    apply_state_modifiers=not _tpose,
                    # Wardrobe previews use the normal character match;
                    # only mesh-input references use the T-pose match.
                    occasion="tpose" if _tpose else "expression",
                    mesh_input_profile=mesh_profile if _tpose else None)
            if tpose_view in (None, "main"):
                results[kind] = str(path) if path else None
            if path is None:
                logger.warning("Model ref %s for %s (%s): render failed",
                               kind, character_name, signature)
            else:
                _cleanup_legacy(refs_dir, kind)
            # Extra views for multi-view img2mesh — same outfit, same size,
            # same signature, only the pose/use-case layer differs; the outfit
            # itself is never named (Ruling A29 — the reference shows it). Missing
            # views are never fatal: the mesh runs off the main render.
            if _tpose and path is not None:
                view_reference = modifier_scope.enter_context(neutral_view_reference(path, refs_dir))
                for view in views:
                    view_kind = f"tpose_{view}"
                    if not force and find_ref_image(character_name, view_kind,
                                                    signature):
                        continue
                    try:
                        view_path = render_character_image(
                            character_name,
                            equipped_pieces=pieces, equipped_items=items,
                            prompt_prefix=(get_tpose_view_prompt(view) if humanoid
                                           else get_animal_view_prompt(view)),
                            pose_prompt="",
                            # No face is visible from behind — an expression
                            # layer there only tempts the model to turn the
                            # character around or paint a face on the back.
                            expression_prompt=(
                                "" if view == "back" else REF_EXPRESSION_PROMPT),
                            image_use_case=(TPOSE_VIEW_USE_CASES[view] if humanoid
                                            else "tpose_animal_view"),
                            override_width=_w, override_height=_h,
                            output_stem=refs_dir / f"{view_kind}_{signature}",
                            apply_state_modifiers=False,
                            occasion="tpose_view",
                            mesh_input_profile=mesh_profile,
                            # Seen from behind, the species package decides
                            # which exposed anatomy still shows (body slot
                            # `back: true`); front-only fragments and their
                            # LoRAs drag the figure around toward the
                            # camera, which is what this view must not do.
                            back_view=view == "back",
                            # Every extra view slots the main render of THIS
                            # outfit, not the frontal profile portrait: a face
                            # in the reference drags the figure toward the
                            # camera, and the main render carries exactly the
                            # figure, outfit and proportions the views must
                            # match for multi-view img2mesh. It is sent on
                            # neutral grey (see neutral_view_reference).
                            reference_image=view_reference,
                            # Ruling A29: the view changes, the clothing is
                            # the reference's — the prompt never names it.
                            name_outfit=False)
                    except Exception as e:
                        view_path = None
                        logger.warning(
                            "Model ref %s for %s (%s) failed: %s",
                            view_kind, character_name, signature, e)
                    if view_path is not None and view in ("left", "right"):
                        # Ruling A91: a side view the detector is sure faces the wrong way is mirrored on the CPU.
                        from app.core import view_facing
                        view_facing.auto_correct(view, Path(view_path))
                    results[view_kind] = str(view_path) if view_path else None
                    if view_path is None:
                        logger.warning(
                            "Model ref %s for %s (%s): render failed",
                            view_kind, character_name, signature)
    finally:
        modifier_scope.close()
        logger.info("Model refs for %s (%s): %s", character_name, signature,
                    {k: bool(v) for k, v in results.items()})
    return results


# Grey the views' reference stands on. The cut-out main render is RGBA; the
# image backends drop the alpha and the transparent area turns BLACK, so every
# view came back on black with a dark rim (measured 2026-10-25). The style asks
# for a "plain neutral background" — this is that background.
VIEW_REFERENCE_BACKGROUND = (128, 128, 128)


@contextlib.contextmanager
def neutral_view_reference(path: Path, refs_dir: Path):
    """The main render on neutral grey, for slotting into its extra views.

    The copy keeps the file name (the view's sidecar records the reference by
    name) and lives in a private temp dir inside ``refs_dir``, where the
    reference containment gate accepts it. An opaque or unreadable image is
    used as is — the backend gets what it got before."""
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(path) as im:
            rgba = (im.convert("RGBA") if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
                    else None)
    except (OSError, UnidentifiedImageError):
        rgba = None
    if rgba is None:
        yield path
        return
    with tempfile.TemporaryDirectory(prefix=".viewref_", dir=refs_dir) as tmp:
        flat = Image.new("RGBA", rgba.size, VIEW_REFERENCE_BACKGROUND + (255,))
        flat.alpha_composite(rgba)
        out = Path(tmp) / path.name
        flat.convert("RGB").save(out)
        yield out


def _kind_lock(key: tuple) -> threading.Lock:
    with _lock:
        return _char_locks.setdefault(key, threading.Lock())


def _run_generation(character_name: str, kind: str, force: bool = False,
                    tpose_view: Optional[str] = None) -> None:
    # Serial per (character, kind); the equipped state is read at run time,
    # so the latest outfit always wins. A character deleted since the render
    # was requested (a World Dev undo of the create included) gets nothing —
    # neither the render nor the T-pose auto-mesh hook below.
    from app.core.timeutils import utc_now
    if not _character_still_exists(character_name):
        logger.info("Model ref render for %s (%s): character deleted — skipped",
                    character_name, kind)
        return
    key = (character_name, kind)
    with _lock:
        _running[key] = utc_now()
    try:
        with _kind_lock(key):
            generate_model_ref_images(character_name, kinds=(kind,), force=force,
                                      tpose_view=tpose_view)
    except Exception as e:
        logger.error("Model ref render for %s (%s) failed: %s",
                     character_name, kind, e)
    finally:
        with _lock:
            _running.pop(key, None)
    # Auto-mesh (opt-in per character): ONLY after the T-pose pass, and the
    # hook itself verifies the T-pose file exists for the current
    # combination — a mesh run never starts before its input succeeded.
    # Spawns its own worker; the tpose kind lock is released here.
    if kind == "tpose" and _character_still_exists(character_name):
        try:
            from app.core.model3d import maybe_auto_generate_for_outfit
            maybe_auto_generate_for_outfit(character_name)
        except Exception as e:
            logger.debug("Model3D auto hook for %s failed: %s",
                         character_name, e)


def _fire_kinds(character_name: str, kinds: tuple, force: bool = False,
                tpose_view: Optional[str] = None) -> None:
    """One worker thread per kind: the images generate independently — with
    several backends they run in parallel; the same backend serializes in the
    provider queue."""
    for kind in kinds:
        threading.Thread(target=_run_generation,
                         args=[character_name, kind, force, tpose_view],
                         daemon=True).start()


def _cancel_timers(character_name: str, kinds: tuple) -> None:
    """Disarms the debounce timers of these kinds (caller holds no lock)."""
    with _lock:
        for kind in kinds:
            old = _pending_timers.pop((character_name, kind), None)
            if old:
                old.timer.cancel()


#: The debounce timer of a pipeline character's Build (``_pending_timers`` key
#: ``(character, BUILD_TIMER)``): it fires ``figure_build.request(name,
#: "outfit_change")`` instead of a render.
BUILD_TIMER = "figure_build"


def cancel_build_timer(character_name: str) -> None:
    """Disarm the character's debounced Build request (``BUILD_TIMER``) — for
    a caller that requests the Build itself right away, so a change that
    also armed the timer (an outfit set's pieces and its hairstyle) asks
    the Build once."""
    _cancel_timers(character_name, (BUILD_TIMER,))


def cancel_character_timers(character_name: str) -> None:
    """Disarm EVERY debounce timer of the character (every reference kind and
    the Build timer) — for ``delete_character``: a character that is gone
    must not get a render its deletion (or a World Dev undo) cannot take
    back. ``_fire_kind`` also re-checks the row, for a timer whose body had
    already started."""
    with _lock:
        for key in [k for k in _pending_timers if k[0] == character_name]:
            old = _pending_timers.pop(key, None)
            if old:
                old.timer.cancel()


def _character_still_exists(character_name: str) -> bool:
    """Whether the character's row still exists. Only a CONFIRMED missing row
    means gone: a read error (a transiently locked DB, say) fires as before —
    the popped timer is not re-armed, so treating it as gone would drop the
    render of a character that exists."""
    try:
        from app.models.character import character_row_exists
        return character_row_exists(character_name)
    except Exception as e:  # noqa: BLE001
        logger.warning("Model ref timer for %s: row check failed, firing anyway: %s",
                       character_name, e)
        return True


def _fire_kind(character_name: str, kind: str) -> None:
    """Timer body. Fires only if THIS timer is still the armed one: a timer
    cancelled a moment too late (its body already started) must not render —
    the newer timer, or the manual trigger that cancelled it, covers the
    latest state. A character deleted since arming (an undo of the create
    included) gets nothing. The auto toggle is re-read: switched off since
    arming means nothing to render. The Build timer asks the Build
    (``figure_build.request`` re-reads "Build automatically" itself). While
    the character's automatic generation is paused the render is held
    (Ruling A42, ``generation_pause``)."""
    key = (character_name, kind)
    with _lock:
        entry = _pending_timers.get(key)
        if entry is None or entry.timer is not threading.current_thread():
            return
        _pending_timers.pop(key, None)
    if not _character_still_exists(character_name):
        return
    from app.core import world_dev_media
    if world_dev_media.suppress_if_deferred(character_name, f"model_refs._fire_kind:{kind}"):
        return   # a World Dev turn holds the character's renders; the release re-arms THIS kind
    if kind == BUILD_TIMER:
        from app.core import figure_build
        figure_build.request(character_name, "outfit_change")
        return
    if not get_auto_kinds(character_name).get(kind):
        return
    from app.core import generation_pause
    if generation_pause.hold(character_name, f"model_refs:{kind}",
                             f"Outfit reference render · {_KIND_LABELS.get(kind, kind)} (automatic)", {"kind": kind}):
        return   # Ruling A42: paused — Resume renders it
    _fire_kinds(character_name, (kind,))


#: How a held automatic reference render is named in the Figure tab's waiting list (Ruling A42).
_KIND_LABELS = {"tpose": "T-pose", "pose": "pose"}


def schedule_outfit_render(character_name: str) -> None:
    """Debounced trigger after an outfit mutation (trailing edge, latest
    state wins): one timer per auto-enabled kind, re-armed by every
    mutation. No-op when disabled in config or when every per-image toggle
    of this character is off.

    On the base-body pipeline the ``tpose`` kind is not scheduled: its
    dressed views are a step of the character's Build, and the Build has
    its own timer (``BUILD_TIMER`` → ``figure_build.request(name,
    "outfit_change")``; "Build automatically" decides, plan
    2026-11-12-unified-worn-pieces Task 8).

    While a World Dev turn defers the character (``world_dev_media``) nothing
    is armed; the call is recorded for the turn's end."""
    from app.core import world_dev_media
    if world_dev_media.suppress_if_deferred(character_name, "model_refs.schedule_outfit_render"):
        return
    if not _enabled():
        return
    from app.core.base_body import is_base_pipeline
    auto = get_auto_kinds(character_name)
    pipeline = is_base_pipeline(character_name)
    kinds = tuple(k for k in REF_KINDS if auto.get(k) and not (pipeline and k == "tpose"))
    if pipeline:
        kinds += (BUILD_TIMER,)
    _arm(character_name, kinds)


def rearm_timer(character_name: str, kind: str) -> None:
    """Arm the debounce timer of ONE kind (a reference kind or ``BUILD_TIMER``)
    again — the replay of a timer body a World Dev turn swallowed
    (``world_dev_media``), so the release re-arms only the kind that was
    pending, not every enabled one. The body re-checks the row, the auto
    toggle and the pause as for any timer."""
    _arm(character_name, (kind,))


def _arm(character_name: str, kinds: tuple) -> None:
    """(Re-)arm one debounce timer per kind; an armed timer of the same kind
    is cancelled first (trailing edge, latest state wins)."""
    if not kinds:
        return
    from app.core.timeutils import utc_now
    delay = _debounce_seconds()
    now = utc_now()
    with _lock:
        for kind in kinds:
            key = (character_name, kind)
            old = _pending_timers.pop(key, None)
            if old:
                old.timer.cancel()
            timer = threading.Timer(delay, _fire_kind, args=[character_name, kind])
            timer.daemon = True
            _pending_timers[key] = _Scheduled(
                timer=timer, scheduled_at=now,
                due_at=now + timedelta(seconds=delay))
            timer.start()


def trigger_now(character_name: str, kinds: Optional[tuple] = None, *,
                tpose_view: Optional[str] = None, force: bool = True,
                blocking: bool = False, pieces=None, items=None, signature=None,
                face_render: Optional[dict] = None, raise_load: bool = False) -> None:
    """Manual trigger (UI button): fires the render immediately — no debounce,
    force=True so a fresh render replaces the cached one of the current
    combination. ``kinds`` narrows to specific images (each tab passes its
    own, so wardrobe and 3D generate independently); None = the per-image
    auto toggles decide, like the automatic trigger. ``tpose_view`` narrows
    the T-pose pass to one view while retaining its lock and status lane.
    ``blocking=True`` waits in the T-pose lane for a switch-triggered input
    pass; ``force=False`` then reuses cached views. The optional outfit triple
    captures its intended signature and superseded requests are skipped.
    ``face_render`` (only with ``tpose_view="face"``) carries the image
    dialog's one-off choices for this run — see ``generate_face_view``.
    ``raise_load`` (blocking only): load during the base-body dressed views
    is raised to the caller (``generate_model_ref_images``)."""
    if blocking:
        selected = tuple(kinds) if kinds is not None else tuple(
            k for k, enabled in get_auto_kinds(character_name).items() if enabled)
        _cancel_timers(character_name, selected)
        # Used by the switch worker: complete cached/missing inputs before mesh scheduling.
        key = (character_name, "tpose")
        with _kind_lock(key):
            if signature is not None and current_outfit_state(character_name)[2] != signature:
                return
            from app.core.timeutils import utc_now
            with _lock:
                _running[key] = utc_now()
            try:
                generate_model_ref_images(character_name, kinds=selected, force=force,
                                          tpose_view=tpose_view, pieces=pieces, items=items,
                                          signature=signature,
                                          **({"raise_load": True} if raise_load else {}))
            finally:
                with _lock:
                    _running.pop(key, None)
        return
    if tpose_view == "face":
        _start_face_view(character_name, force=force, render=face_render)
        return
    auto = get_auto_kinds(character_name)
    auto_kinds = tuple(k for k in REF_KINDS if auto.get(k))
    if kinds is None:
        kinds = auto_kinds
    else:
        kinds = tuple(k for k in kinds if k in REF_KINDS)
    if not kinds:
        return
    # An armed debounce timer would re-render the same kind right after the
    # manual run — the manual run supersedes it, for exactly these kinds.
    _cancel_timers(character_name, kinds)
    if tpose_view is None:
        _fire_kinds(character_name, kinds, force=force)
    else:
        _fire_kinds(character_name, kinds, force=force, tpose_view=tpose_view)


def current_profile_image(character_name: str, *, profile: Optional[dict] = None) -> Optional[Path]:
    """Resolve only the current profile file inside this character's images.
    ``profile``: an already-loaded profile to read the file name from."""
    from app.models.character import get_character_dir, get_character_profile_image
    filename = get_character_profile_image(character_name, profile=profile)
    if not isinstance(filename, str) or not filename or Path(filename).name != filename:
        return None
    try:
        character_dir = get_character_dir(character_name).resolve()
        root = (character_dir / "images").resolve()
        path = root / filename
        if root.is_relative_to(character_dir) and path.resolve().is_relative_to(root) and path.is_file():
            return path
    except (OSError, RuntimeError):
        pass
    return None


def face_view_info(character_name: str) -> dict:
    import hashlib
    from urllib.parse import quote
    from PIL import Image
    from app.core.face_retexture import read_meta
    path = find_ref_image(character_name, "face_view")
    profile = current_profile_image(character_name)
    meta = read_meta(path) if path else {}
    try:
        profile_hash = hashlib.sha256(profile.read_bytes()).hexdigest() if profile else ""
    except OSError:
        profile_hash = ""
    info = {"exists": path is not None,
            "stale": bool(path and (not profile_hash or meta.get("reference_sha256") != profile_hash)),
            "rendering": get_render_status(character_name)["face_view"]["running"],
            "created_at": "", "width": None, "height": None,
            "url": f"/characters/{quote(character_name, safe='')}/model-refs/face_view",
            # Prefill of the image dialog: the prompt a render would use and
            # the reference it slots.
            "prompt": get_face_view_prompt(character_name),
            "profile_url": (f"/characters/{quote(character_name, safe='')}/images/"
                            f"{quote(profile.name, safe='')}" if profile else "")}
    if path:
        info.update(image_tile_meta(path, meta))
        try:
            with Image.open(path) as image:
                info["width"], info["height"] = image.size
        except OSError:
            pass
    return info


def generate_face_view(character_name: str, force: bool = False,
                       render: Optional[dict] = None) -> Optional[Path]:
    """One profile-based, bare head render per character, serialized independently.

    ``render`` = the image dialog's choices for THIS run only (nothing is
    stored): ``prompt`` replaces the configured face prompt, ``backend`` is an
    explicit pick (no fallback), ``loras`` / ``negative_prompt`` go to the
    service as picked. Absent = the automatic render (routing, no LoRAs)."""
    import hashlib
    from app.core.expression_regen import render_character_image
    from app.core.face_retexture import read_meta
    from app.core.timeutils import utc_now
    key = (character_name, "face_view")
    with _kind_lock(key):
        profile = current_profile_image(character_name)
        if profile is None:
            logger.warning("Face view for %s: No profile picture.", character_name)
            return None
        path = find_ref_image(character_name, "face_view")
        if (not force and path and read_meta(path).get("reference_sha256") ==
                hashlib.sha256(profile.read_bytes()).hexdigest()):
            return path
        with _lock:
            _running[key] = utc_now()
        render = render or {}
        try:
            return render_character_image(
                character_name, equipped_pieces={}, equipped_items=[], pose_prompt="", expression_prompt="",
                bare_prompt=str(render.get("prompt") or "").strip() or get_face_view_prompt(character_name),
                drop_negative=face_view_drop_negative(character_name),
                image_use_case="face_view", occasion="tpose_view",
                override_width=1024, override_height=1024,
                output_stem=get_model_refs_dir(character_name) / "face_view",
                apply_state_modifiers=False, reference_image=profile, record_provenance=True,
                backend=str(render.get("backend") or "").strip(),
                dialog_loras=render.get("loras"),
                negative_prompt=str(render.get("negative_prompt") or "").strip())
        finally:
            with _lock:
                _running.pop(key, None)


def _start_face_view(character_name: str, force: bool, render: Optional[dict] = None) -> None:
    with _lock:
        if not force and (_face_workers.get(character_name, 0) or
                          (character_name, "face_view") in _running):
            return
        _face_workers[character_name] = _face_workers.get(character_name, 0) + 1

    def release():
        with _lock:
            remaining = _face_workers[character_name] - 1
            if remaining:
                _face_workers[character_name] = remaining
            else:
                _face_workers.pop(character_name)

    def run():
        try:
            generate_face_view(character_name, force, render)
        except Exception as exc:
            logger.warning("Face view for %s failed: %s", character_name, exc)
        finally:
            release()
    try:
        threading.Thread(target=run, daemon=True).start()
    except Exception as exc:
        release()
        logger.warning("Face view for %s could not be scheduled: %s", character_name, exc)
