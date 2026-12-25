"""The pictures of a location: gallery, background, prompt preview, day/night variants.

The logic behind the gallery routes of ``app/routes/world.py``, with the options the image dialogs offer.
HTTPExceptions carry the answer of the route.
"""
import asyncio
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, TYPE_CHECKING

from fastapi import HTTPException

from app.core import variant_pictures, write_gate
from app.core.log import get_logger
from app.imagegen.base import BackendBusyError, MediaGenerationDisabled
from app.imagegen.edit_prompt import with_role_sentence
from app.imagegen.selection import is_generator_backend
from app.models.world import (
    clear_location_prompt_changed, clear_room_prompt_changed, get_all_gallery_prompts, get_background_file_path,
    get_background_images, get_background_path, get_gallery_dir, get_gallery_image_metas, get_gallery_image_rooms,
    get_gallery_image_types, get_room_by_id, list_gallery_images, prompts_of, remove_background_image,
    remove_gallery_image_room, remove_gallery_image_type, resolve_location, save_gallery_prompt,
    set_gallery_image_meta, set_gallery_image_room, set_gallery_image_type, toggle_background_image)

if TYPE_CHECKING:  # type-only — the composer is imported where it is used
    from app.core.prompt_compose import ShapeHint

logger = get_logger("world")


_LOCATION_GONE = "The location was removed while the image was rendered"


def _new_image_name() -> str:
    """Time and a random part: writers that waited at the write gate together store in the same second."""
    return f"{int(time.time())}_{uuid.uuid4().hex[:6]}.png"


# === Location gallery ===

def build_gallery_payload(location_name: str) -> Dict[str, Any]:
    """List all gallery images of a location (with background status)."""
    loc = resolve_location(location_name)
    loc_id = loc["id"] if loc and loc.get("id") else location_name
    images = list_gallery_images(location_name)
    bg_images = get_background_images(loc_id)
    image_rooms = get_gallery_image_rooms(loc_id)
    image_types = get_gallery_image_types(loc_id)
    image_metas = get_gallery_image_metas(loc_id)
    prompts = get_all_gallery_prompts(loc_id)
    # Rooms for the dropdown in the frontend
    location_rooms = []
    if loc:
        for room in loc.get("rooms", []):
            location_rooms.append({
                "id": room.get("id", ""),
                "name": room.get("name", ""),
            })
    return {
        "images": images,
        "background_images": bg_images,
        "image_prompts": prompts,
        "image_rooms": image_rooms,
        "image_types": image_types,
        "image_metas": image_metas,
        "location_rooms": location_rooms,
        "location": location_name,
    }


def _add_lora_options(opt: Dict[str, Any], backend: Any) -> None:
    """``has_loras`` + this backend's LoRA-library entries ([{name, missing}],
    backend-scoped) on an options row — only for a backend that consumes
    LoRAs at all (``supports_loras``)."""
    if not getattr(backend, "supports_loras", False):
        return
    from app.core.config import get_lora_options
    opt["has_loras"] = True
    opt["lora_options"] = get_lora_options(
        backend.name, lora_filter=getattr(backend, "lora_filter", "") or "")


def _video_backend_option(backend: Any) -> Dict[str, Any]:
    """One options row of a VIDEO backend (the animate dialog's picker): the
    image-only fields (styles, family, negative prompt, target model) do not
    apply to an image-to-video render."""
    opt: Dict[str, Any] = {
        "type": "backend",
        "name": backend.name,
        "label": backend.name if backend.available else f"{backend.name} (offline?)",
        "available": backend.available,
        "media": "video",
        "category": getattr(backend, "category", "") or "",
        "ref_slot_count": int(getattr(backend, "ref_slot_count", 0) or 0),
    }
    _add_lora_options(opt, backend)
    return opt


def _magic_option(backend: Any, occasion: str) -> Optional[bool]:
    """The Magic Prompt preset of an explicit pick of ``backend`` in a dialog of
    ``occasion``: the switch of the first chain entry whose glob names it, else
    the hub default; None when the alias does not offer Magic Prompt."""
    from app.imagegen import magic_prompt
    hub_default = magic_prompt.supported(backend)
    if hub_default is None:
        return None
    if occasion:
        import fnmatch
        from app.imagegen.routing import chain_for
        try:
            entries = chain_for(occasion)
        except Exception:  # noqa: BLE001 — an unknown occasion has no entries
            entries = []
        for spec, _source, _pos in entries:
            if fnmatch.fnmatch(backend.name.lower(), str(spec).lower()):
                stored = magic_prompt.entry_value(occasion, spec)
                if stored is not None:
                    return stored
                break
    return hub_default


def build_imagegen_options(occasion: str = "", character: str = "", *,
                           use_source_as_reference: bool = False,
                           has_reference: Optional[bool] = None) -> Dict[str, Any]:
    """Returns the available image-generation backends (the dialogs' backend
    list).

    With ``occasion``, the answer also says what the image routing resolves
    that occasion to right now (``routing.explain_occasion`` — never probes):
    ``occasion``, ``resolved`` (backend name or None), ``via``, ``reason`` and
    the evaluated ``chain``. ``character`` puts that character's own match in
    front of a character-scoped chain (position 0), applies its backend
    switches and — like the render façade — the img2img preference of a
    render that slots the character's profile image. A profile render does
    this only with ``use_source_as_reference``. ``has_reference`` overrides
    that inference for callers with an already resolved reference context.
    The caller decides whether the requesting user may see that character's
    routing. An unknown occasion raises ``UnknownOccasionError`` (the route
    answers 400).

    The ``video`` occasion (media "video", the animate dialog) lists the
    VIDEO backends instead of the image generators, ``resolved`` being what
    its "video" chain picks; ``has_loras``/``lora_options`` appear on every
    row whose backend consumes LoRAs (``supports_loras``).
    """
    from app.core.prompt_adapters import get_target_model

    from app.imagegen.base import media_generation_enabled
    from app.imagegen.service import get_image_service
    # The world's master switch travels with every options answer: the render
    # dialogs disable their Generate button on it instead of letting the user
    # compose a prompt that the server will only refuse (409).
    media_on = media_generation_enabled()
    # The occasion's media kind decides WHICH backends are listed: a video
    # occasion (the animate dialog) lists the video backends, every other
    # occasion the ordinary image generators.
    occasion_media = "image"
    if occasion:
        from app.imagegen.occasions import get_occasion
        # UnknownOccasionError before anything else
        occasion_media = get_occasion(occasion).get("media") or "image"
    imagegen = get_image_service()
    if not imagegen.enabled:
        result: Dict[str, Any] = {"options": [], "media_generation_enabled": media_on}
        if occasion:
            # No image service = nothing a render could run on; the same keys
            # as below so the dialog reads one shape.
            result.update({"occasion": occasion, "resolved": None, "via": "none",
                           "reason": "image generation is not available",
                           "chain": []})
        return result

    options = []
    # Backends (CivitAI, Together, LocalAI, …). Every ENABLED backend is
    # offered — availability is resolved by the server at generation time via
    # match_backend. Do NOT pre-filter on b.available, otherwise a freshly
    # configured / not-yet-probed cloud backend disappears from the
    # "Service (match)" selection.
    for b in imagegen.backends:
        if not b.instance_enabled:
            continue
        if occasion_media == "video":
            if getattr(b, "MEDIA_TYPE", "image") == "video":
                options.append(_video_backend_option(b))
            continue
        # IMAGE options only — video backends appear only for the video
        # occasion and must not appear as image targets.
        if not is_generator_backend(b):
            continue
        opt = {
            "type": "backend",
            "name": b.name,
            "label": b.name if b.available else f"{b.name} (offline?)",
            "available": b.available,
            # Purpose category (e.g. "inpaint") + default prompt — the render
            # dialogs filter on the category and prefill the prompt from it.
            "category": getattr(b, "category", "") or "",
            "image_family": getattr(b, "image_family", "") or "",
            "prompt": getattr(b, "default_prompt", "") or "",
            "ref_slot_count": int(getattr(b, "ref_slot_count", 0) or 0),
            # RESOLVED tri-state (auto/yes/no -> bool, one rule in
            # negation_fold.backend_supports_negative, read off the backend
            # instance). False = no negative input: the dialog hides the
            # field and the composer folds the negative into the prompt.
            "supports_negative_prompt": bool(
                getattr(b, "supports_negative_prompt", True)),
            "target_model": get_target_model(
                getattr(b, "image_family", "") or "", getattr(b, "model", "") or ""),
            # Magic Prompt preset for an explicit pick of this backend: the
            # switch of the occasion's chain entry naming it, else the hub
            # default; None = the alias does not offer it (no checkbox).
            "magic_prompt": _magic_option(b, occasion),
        }
        # Use-case styles resolved for THIS backend (family + model): the
        # dialogs show the style as an editable prompt part, so the FINAL
        # prompt is fully visible before generating (house rule) — submit
        # sets settings_applied and the server prepends nothing.
        from app.core.config import resolve_use_case_style as _rucs
        _styles = {}
        for _uc in ("location", "building", "building_outdoor",
                    "room_model", "room_model_outdoor",
                    "building_back", "building_side",
                    "building_outdoor_back", "building_outdoor_side",
                    "room_model_back", "room_model_side",
                    "room_model_outdoor_back", "room_model_outdoor_side"):
            try:
                _styles[_uc] = _rucs(
                    _uc, opt["image_family"],
                    backend_model=getattr(b, "model", "") or "").get("prompt_style", "")
            except Exception:
                _styles[_uc] = ""
        opt["prompt_styles"] = _styles
        # Backend with a model list (e.g. Together.ai) — offer as a selection.
        backend_models = getattr(b, 'available_models', [])
        if backend_models:
            opt["models"] = backend_models
            opt["default_model"] = getattr(b, 'model', backend_models[0])
        # LoRA selection in the image-gen dialog — fed from the consolidated
        # LoRA library, the single source (the endpoint's live listing only
        # feeds the discovery sync). Backend-scoped (user decision 2026-07-16):
        # only THIS backend's LoRAs are offered, as [{name, missing}] — manual
        # entries whose LoRA vanished stay offered, marked missing. Transfer:
        # localai as <lora:> prompt tag, openai_diffusion as
        # lora_NN/strength_NN params (the backend's ``supports_loras``).
        _add_lora_options(opt, b)
        options.append(opt)
    result = {"options": options, "media_generation_enabled": media_on}
    # What the occasion's chain resolves to right now (image routing) — the
    # dialogs show it as "Auto (routing) → <backend>" and scope LoRAs/slots on it.
    if occasion:
        from app.imagegen.routing import explain_occasion
        from app.imagegen.service import render_has_reference_image
        # The same reference preference as the render: portraits opt in,
        # other character renders use their ordinary identity reference.
        has_ref = (bool(character) and render_has_reference_image(
            character, set_profile=occasion == "profile" and not use_source_as_reference)
            if has_reference is None else bool(has_reference))
        row = explain_occasion(occasion, character=character, has_ref=has_ref)
        result.update({"occasion": occasion, "resolved": row["resolved"],
                       "via": row["via"], "reason": row["reason"],
                       "chain": row["chain"]})
        # The dialogs' pose-check controls: offered for occasions with
        # people, the checkbox preset from the occasion's routing switch.
        from app.imagegen import pose_check as _pose_check
        result["pose_check"] = {"supported": _pose_check.supported(occasion),
                                "default": _pose_check.enabled_for(occasion)}
        # The Magic Prompt preset of "Auto (routing)": the resolved entry's
        # switch, else the hub default of the resolved backend.
        from app.imagegen import magic_prompt as _magic
        result["magic_prompt"] = _magic.preset_of(row)
    return result


def delete_gallery_image(location_name: str, image_name: str) -> Dict[str, Any]:
    """Delete a gallery image (by id or name); the route checks path traversal."""
    loc = resolve_location(location_name)
    loc_id = loc["id"] if loc and loc.get("id") else location_name

    gallery_dir = get_gallery_dir(loc_id)
    image_path = gallery_dir / image_name
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Bild nicht gefunden")

    before = variant_pictures.kind_here(loc_id, image_name)
    image_path.unlink()

    # If the image was marked as a background, remove the marker
    remove_background_image(loc_id, image_name)
    remove_gallery_image_room(loc_id, image_name)
    remove_gallery_image_type(loc_id, image_name)
    variant_pictures.show_own(loc_id, image_name, before)

    return {"status": "success", "deleted": image_name}


def assign_gallery_image_room(location_name: str, image_name: str,
                              room_id: str) -> Dict[str, Any]:
    """Set the room of a gallery image."""
    loc = resolve_location(location_name)
    loc_id = loc["id"] if loc and loc.get("id") else location_name

    gallery_dir = get_gallery_dir(loc_id)
    image_path = gallery_dir / image_name
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Bild nicht gefunden")

    before = variant_pictures.kind_here(loc_id, image_name)
    variant_pictures.said_by_hand(loc_id, image_name)
    set_gallery_image_room(loc_id, image_name, room_id)
    variant_pictures.show_own(loc_id, image_name, before)
    return {"status": "success", "image": image_name, "room": room_id}


def assign_gallery_image_type(location_name: str, image_name: str,
                              image_type: str) -> Dict[str, Any]:
    """Set the type of a gallery image (day/night/building-<view> or
    empty)."""
    from app.core.view_prompts import BUILDING_TYPES
    if image_type and image_type not in ("day", "night", *BUILDING_TYPES):
        raise HTTPException(
            status_code=400,
            detail="Type must be 'day', 'night', one of "
                   + ", ".join(f"'{t}'" for t in BUILDING_TYPES) + " or empty")

    loc = resolve_location(location_name)
    loc_id = loc["id"] if loc and loc.get("id") else location_name

    gallery_dir = get_gallery_dir(loc_id)
    image_path = gallery_dir / image_name
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Bild nicht gefunden")

    before = variant_pictures.kind_here(loc_id, image_name)
    variant_pictures.said_by_hand(loc_id, image_name)
    set_gallery_image_type(loc_id, image_name, image_type)
    variant_pictures.show_own(loc_id, image_name, before)
    return {"status": "success", "image": image_name, "type": image_type}


# === Background images ===

def _location_image_width() -> int:
    try:
        return int(os.environ.get("LOCATION_IMAGE_WIDTH", "1280"))
    except (TypeError, ValueError):
        return 1280


def _location_image_height() -> int:
    try:
        return int(os.environ.get("LOCATION_IMAGE_HEIGHT", "720"))
    except (TypeError, ValueError):
        return 720


# Free image resolution + floor-plan proportions (2026-07-25). A 2 x 5 m room
# rendered at 1024² becomes an unusably square diorama — the fix pulls on two
# ropes at once: the caller may pick the pixel size, and the prompt states the
# footprint the floor plan actually has.
IMAGE_DIM_MIN = 256
IMAGE_DIM_MAX = 2048
IMAGE_DIM_GRID = 64
# Up to this ratio a room is called "square", above it "rectangular". The
# threshold for the length CLAUSE lives in prompt_compose (RATIO_MIN) — this
# one only picks the shape word.
ROOM_SQUARE_MAX_RATIO = 1.05


def _clamp_image_dim(value: Any) -> int:
    """A caller-supplied image edge in pixels, rounded to the 64-px grid every
    diffusion backend expects and clamped to 256..2048. 0 = nothing usable was
    passed (the use-case/backend default stays)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0
    if v <= 0:
        return 0
    v = round(v / IMAGE_DIM_GRID) * IMAGE_DIM_GRID
    return int(max(IMAGE_DIM_MIN, min(IMAGE_DIM_MAX, v)))


def room_shape_hint(location: Optional[Dict[str, Any]],
                    room: Optional[Dict[str, Any]],
                    outdoor: bool = False) -> Optional["ShapeHint"]:
    """The room's footprint as a :class:`ShapeHint`, or None when there is
    nothing worth saying (no layout rectangle, or square without a scale
    anchor).

    This is a BUILDER, not a renderer: the wording per prompt family lives in
    ``prompt_compose.render_hint``. The rectangle (``layout.w`` x ``layout.d``)
    is the only place that knows a room is long and narrow — without the hint
    the generator answers every room with the same square box. The real
    metres come from ``scene_recipe.room_size_m`` (geometry lives in exactly
    one place); a location without a scale anchor keeps the bare proportion.
    """
    from app.core.prompt_compose import RATIO_MIN, ShapeHint
    lay = (room or {}).get("layout") or {}
    try:
        w = float(lay.get("w") or 0)
        d = float(lay.get("d") or 0)
    except (TypeError, ValueError):
        return None
    lo, hi = min(w, d), max(w, d)
    if lo <= 0:
        return None
    ratio = hi / lo
    from app.core.scene_recipe import room_size_m
    size = room_size_m(location or {}, room or {})
    if not size and ratio < RATIO_MIN:
        return None  # square-ish and sizeless — the style says it all
    long_m = short_m = None
    if size:
        long_m, short_m = max(size), min(size)
    return ShapeHint(
        shape="square" if ratio < ROOM_SQUARE_MAX_RATIO else "rectangular",
        long_m=long_m, short_m=short_m,
        surface="ground base" if outdoor else "floor slab",
        ratio=ratio)


def resolve_background_path(location_name: str, room: str = "",
                            file: str = "") -> Optional[Path]:
    """Resolve the background image of a location (by id or name).

    With an active disruption/danger event that has a rendered image_path,
    the event image is served. Within the resolve-linger window the
    resolved_image_path. Otherwise the normal location background.
    Multi-room: the swap applies to all rooms of the location (consistent
    with the location-wide block rule).

    ``file`` pins a concrete background image so the HUD scene tile shows
    ONE image steadily between polls, without a random pick per request.
    An active event image takes precedence and ignores ``file``.

    Day/night is NOT a parameter: ``get_background_path`` asks the game
    calendar itself, so no caller (least of all a browser) can decide what
    time of day the world is in.
    """
    # location_name can be an id or a name — the event swap needs the id.
    bg_path: Optional[Path] = None
    try:
        from app.core.event_images import get_effective_background_event
        from app.models.world import resolve_location
        _loc = resolve_location(location_name)
        _loc_id = _loc.get("id", "") if _loc else ""
        if _loc_id:
            bg_path = get_effective_background_event(_loc_id)
    except Exception as _e:
        logger.debug("event-bg lookup failed: %s", _e)

    if (not bg_path or not bg_path.exists()) and file:
        bg_path = get_background_file_path(location_name, file)
    if not bg_path or not bg_path.exists():
        bg_path = get_background_path(location_name, room=room)
    return bg_path


def save_uploaded_background(location_name: str, filename: str, content: bytes,
                             room_id: str) -> Dict[str, Any]:
    """Store an uploaded background image for a location (optional room).

    Saves into the location's gallery, registers it as a background and maps
    it to the room if given — the same save/register path as generation.
    """
    from app.models.world import (get_gallery_dir, toggle_background_image,
                                   set_gallery_image_room)
    from app.core.timeutils import utc_now
    from pathlib import Path as _Path

    location = resolve_location(location_name)
    if not location:
        raise HTTPException(status_code=404, detail=f"Ort '{location_name}' nicht gefunden")
    loc_id = location.get("id") or location_name

    fname = (filename or "").lower()
    ext = _Path(fname).suffix or ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(status_code=400, detail="Format nicht unterstützt")

    gallery_dir = get_gallery_dir(loc_id)
    gallery_dir.mkdir(parents=True, exist_ok=True)
    image_name = f"{loc_id}_{utc_now().strftime('%Y%m%d%H%M%S')}{ext}"
    (gallery_dir / image_name).write_bytes(content)

    toggle_background_image(loc_id, image_name)
    if room_id:
        try:
            set_gallery_image_room(location_name, image_name, room_id)
        except Exception as e:
            logger.debug("set_gallery_image_room beim Upload fehlgeschlagen: %s", e)
    variant_pictures.show_own(loc_id, image_name)
    return {"status": "success", "image": image_name, "room_id": room_id}


async def generate_location_background(location_name: str,
                                       custom_prompt: str) -> Dict[str, Any]:
    """Generate a background image for a location (by id or name) on the
    "location" chain of the image routing."""
    # Resolve the location by id or name
    location = resolve_location(location_name)
    if not location:
        raise HTTPException(status_code=404, detail=f"Location '{location_name}' not found")

    description = location.get("description", location_name)

    # SUBJECT only — the framing tail ("wide angle establishing shot, no
    # people, … 16:9 aspect ratio") is what the location style already says;
    # as a second copy it fought the real canvas size (legacy tail, N7).
    prompt = custom_prompt or description

    # Core image SERVICE (wave-6 split) — NOT the skill-manager lookup: the
    # TakePhoto VERB kept SKILL_ID "image_generation" for its per-character
    # config, but has no backends/pool (crashed with AttributeError and left
    # the location-image track pending forever).
    from app.imagegen.service import get_image_service
    img_skill = get_image_service()
    if not img_skill or not img_skill.enabled:
        raise HTTPException(status_code=503, detail="Image service not available")

    # New locations render on the "location" chain of the image routing
    # (this path read no default before — a deliberate change, see the spec).
    from app.core.atmosphere_zones import location_point
    from app.core.prompt_compose import compose as _compose
    from app.core.prompt_compose import outdoor_conditions as _conditions
    from app.imagegen.routing import NoRouteError, route_meta, run_routed
    _agent = location.get("name", location_name)

    def _render(b):
        """Style/negative for ``b`` — a re-run after a failure composes for
        the next backend of the chain."""
        # An open-air location is painted in TODAY's weather; an interior is
        # not (its light comes from the use-case style, and there is no snow
        # indoors).
        composed = _compose(use_case="location", subject=prompt, backend=b,
                            conditions=_conditions(is_outdoor_room(location, ""),
                                                   at=location_point(location)))
        for _w in composed.warnings:
            logger.info("Prompt composer (location/background): %s", _w)
        # Location background: full resolution — used as a background scene
        # image, no downscale. Fresh seed per call — avoids backend-side cache
        # hits (memory: feedback_no_new_image_sentinel).
        import random as _rnd
        params = {"width": _location_image_width(), "height": _location_image_height(),
                  "seed": _rnd.randint(1, 2**31 - 1)}
        _log_meta = {"agent_name": _agent, "original_prompt": prompt,
                     "auto_enhance": False, "compose": composed.meta}

        # EVERY backend goes through its per-backend GPU queue channel —
        # never two renders in parallel on one backend.
        def _op(bb):
            return img_skill.run_on_backend_channel(
                bb, lambda: bb.generate(composed.prompt, composed.negative, params,
                                        log_meta=_log_meta),
                task_type="image_gen", agent_name=_agent)
        images, used = img_skill.run_on_backend(b, op=_op)
        return images, used

    try:
        (images, backend), route = await asyncio.to_thread(
            run_routed, "location", _render, pool=img_skill.pool)
    except MediaGenerationDisabled:
        raise
    except BackendBusyError as _busy:
        raise HTTPException(status_code=503,
                            detail=f"The image backend is busy — please try again later ({_busy})")
    except NoRouteError as _nr:
        raise HTTPException(status_code=503, detail=str(_nr))
    except RuntimeError as _err:
        raise HTTPException(status_code=500, detail=str(_err))

    # Save into the gallery + reference as background
    loc_id = location.get("id", location_name)
    async with write_gate.writing_async():
        if not resolve_location(loc_id):
            raise HTTPException(status_code=404, detail=_LOCATION_GONE)
        gallery_dir = get_gallery_dir(loc_id)
        gallery_dir.mkdir(parents=True, exist_ok=True)
        image_name = _new_image_name()
        image_path = gallery_dir / image_name
        image_path.write_bytes(images[0])

        # Automatically mark as background
        toggle_background_image(loc_id, image_name)
        set_gallery_image_meta(loc_id, image_name, {
            "backend": backend.name, "backend_type": backend.api_type,
            "model": getattr(backend, "model", "") or "", "loras": [],
            **route_meta(route)})
    await asyncio.to_thread(variant_pictures.show_own, loc_id, image_name)

    logger.info("Image generated + marked as background: %s (%s) -> gallery/%s/%s",
                location['name'], loc_id, loc_id, image_name)
    return {"status": "success", "location": location["name"], "location_id": loc_id}


def clear_location_backgrounds(location_name: str) -> Dict[str, Any]:
    """Delete the background-image references of a location (by id or name)."""
    loc = resolve_location(location_name)
    loc_id = loc["id"] if loc and loc.get("id") else location_name
    # Remove all background markers
    for img in get_background_images(loc_id):
        toggle_background_image(loc_id, img)
    variant_pictures.said_by_hand(loc_id)
    return {"status": "success", "location": location_name}


# === prompt-changed flag ===

def set_location_prompt_changed(location_id: str, room_id: str,
                                value: Any) -> Dict[str, Any]:
    """Sets or removes the prompt_changed flag for a location or a room.

    Without ``room_id`` the flag is set/removed at location level.
    """
    from app.models.world import (_load_world_data, upsert_location,
                                  world_write_lock)

    if not value:
        # Remove the flag
        if room_id:
            ok = clear_room_prompt_changed(location_id, room_id)
        else:
            ok = clear_location_prompt_changed(location_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Location/Raum nicht gefunden")
        return {"status": "success", "prompt_changed": False}
    else:
        # Set the flag — fresh read under the write lock, one location back.
        with world_write_lock:
            data = _load_world_data()
            for loc in data.get("locations", []):
                if loc.get("id") == location_id:
                    if room_id:
                        for room in loc.get("rooms", []):
                            if room.get("id") == room_id:
                                room["prompt_changed"] = True
                                upsert_location(loc, sync_world=False)
                                return {"status": "success", "prompt_changed": True}
                        raise HTTPException(status_code=404, detail="Raum nicht gefunden")
                    else:
                        loc["prompt_changed"] = True
                        upsert_location(loc, sync_world=False)
                        return {"status": "success", "prompt_changed": True}
            raise HTTPException(status_code=404, detail="Location nicht gefunden")


# === Gallery image generation ===

def resolve_gallery_subject(location: Dict[str, Any], room_id: str,
                            prompt_type: str, fallback: str = "") -> str:
    """The SUBJECT text of a gallery render — room+type > room > location+type
    > location description. One chain, used by the generate path and by the
    compose preview, so the dialog never has to guess it client-side.
    """
    from app.core.view_prompts import building_view
    description = ""
    if room_id:
        room = get_room_by_id(location, room_id)
        if room:
            # Room with prompt type: prefer the room's day/night prompt
            if prompt_type == "day":
                description = (room.get("image_prompt_day", "") or "").strip()
            elif prompt_type == "night":
                description = (room.get("image_prompt_night", "") or "").strip()
            elif building_view(prompt_type):
                # Room-model source image: dedicated per-room prompt,
                # else the room text (mirrors the gallery dialog).
                description = ((room.get("image_prompt_building", "") or "").strip()
                               or (room.get("description", "") or "").strip())
            if not description:
                description = room.get("image_prompt_day", "") or room.get("description", "")
    if not description and prompt_type == "day":
        description = location.get("image_prompt_day", "").strip()
    elif not description and prompt_type == "night":
        description = location.get("image_prompt_night", "").strip()
    elif not description and building_view(prompt_type):
        description = location.get("image_prompt_building", "").strip()
    if not description:
        description = location.get("description", location.get("name", fallback))
    return description


def gallery_use_case(location: Dict[str, Any], room_id: str,
                     prompt_type: str) -> str:
    """The use case a gallery render belongs to.

    A building-view render FOR A ROOM is the room-model source — its own use
    case (open cutaway); the building exterior style would demand a "single
    building" even for a park room. Both split further on the indoor/outdoor
    flag (room overrides location): an outdoor location's building is a
    scene diorama, an outdoor room an open-air area. The VIEW the type names
    (``building-back`` …) then picks the base's back/side sibling
    (``view_prompts.view_use_case``); the front keeps the base.
    """
    from app.core.view_prompts import building_view, view_use_case
    view = building_view(prompt_type)
    if view:
        base = (("room_model_outdoor" if is_outdoor_room(location, room_id)
                 else "room_model") if room_id
                else ("building_outdoor" if is_outdoor_room(location, "")
                      else "building"))
        return view_use_case(base, view)
    return "location"


#: What a building-view use case shows, for the role sentence of its slotted front
#: (``view_prompts.view_reference_sentence``) — longest prefix first.
_VIEW_NOUNS = (("room_model_outdoor", "open-air area"), ("room_model", "set piece"),
               ("building_outdoor", "outdoor scene"), ("building", "building"))


def _view_noun(use_case: str) -> str:
    """The noun of ``use_case`` in ``_VIEW_NOUNS`` ("subject" for any other)."""
    return next((noun for prefix, noun in _VIEW_NOUNS if (use_case or "").startswith(prefix)), "subject")


def is_outdoor_room(location: Dict[str, Any], room_id: str) -> bool:
    """Indoor/outdoor of a room (falls back to the location's own flag)."""
    from app.models.world import resolve_indoor_flag
    room = get_room_by_id(location, room_id) if room_id else None
    return resolve_indoor_flag(location, room) == "outdoor"


def gallery_conditions(location: Dict[str, Any], room_id: str,
                       use_case: str) -> str:
    """The outdoor weather clause for a gallery render — ``""`` when none.

    Two conditions have to hold. The render must be a PICTURE OF THE WORLD
    (use case ``location``): the ``room_model*``/``building*`` cases
    are isolated 3D-asset renders on a plain ground with deliberately flat,
    shadowless lighting, and a snowstorm would wreck exactly that. And the
    place has to be open air — the room's flag wins over the location's.
    """
    from app.core.atmosphere_zones import location_point
    from app.core.prompt_compose import outdoor_conditions
    return outdoor_conditions(use_case == "location"
                              and is_outdoor_room(location, room_id),
                              at=location_point(location))


def compose_preview_core(data: Dict[str, Any]) -> Dict[str, Any]:
    """The finished prompt for a render occasion, without generating it.

    Feeds the render dialog's prefill so dialog and batch go through the SAME
    composer (the dialog used to concatenate style + subject itself and
    guessed the use case client-side). Request:
    ``{use_case?, subject?, location_id, room_id?, backend}``.
    """
    location_id = (data.get("location_id") or "").strip()
    location = resolve_location(location_id)
    if not location:
        raise HTTPException(status_code=404,
                            detail=f"Location '{location_id}' not found")
    room_id = (data.get("room_id") or "").strip()
    prompt_type = (data.get("prompt_type") or "building-front").strip()
    # A day/night variant of a gallery image: the subject the variant renders without a prompt of its own.
    variant_of = (data.get("variant_of") or "").strip()
    if variant_of:
        if prompt_type not in ("day", "night"):
            raise HTTPException(status_code=400, detail="A variant is of type 'day' or 'night'")
        return {"prompt": time_variant_subject(location, variant_of, prompt_type), "negative": "",
                "warnings": [], "use_case": "location", "llm_composed": False,
                "cache_hit": False, "supports_negative_prompt": True,
                "negative_folded": []}
    use_case = ((data.get("use_case") or "").strip()
                or gallery_use_case(location, room_id, prompt_type))
    subject = (data.get("subject") or "").strip() or resolve_gallery_subject(
        location, room_id, prompt_type, location_id)

    # A back/side view says so at the head of the subject (the use case only
    # knows "back" or "side"; left vs right is this phrase).
    #
    # DELIBERATELY BEFORE the `subject_only` early return: a regenerate of a
    # building-view image asks for the BARE subject, and that bare subject has
    # to keep saying which view it is — the self-reference (the image itself,
    # slotted as reference) plus this phrase are the only two things that hold
    # the view there. No double prefix can result: the regenerate sends its
    # text back as `custom_prompt`, which never runs through this chain again.
    from app.core.view_prompts import building_view, view_subject
    _view = building_view(prompt_type)
    if _view:
        subject = view_subject(_view, subject)

    # The regenerate dialog needs the bare SUBJECT: its prompt is a literal
    # adjustment order, so it gets no style, no hint and no guard — but the
    # resolution chain must still live in exactly one place.
    if data.get("subject_only"):
        return {"prompt": subject, "negative": "", "warnings": [],
                "use_case": use_case, "llm_composed": False,
                "cache_hit": False, "supports_negative_prompt": True,
                "negative_folded": []}

    # The backend only supplies the family (image_family/model) — availability
    # does not matter for a text preview, so take the configured instance by
    # name instead of probing it.
    backend = None
    backend_name = (data.get("backend") or "").strip()
    if backend_name:
        from app.imagegen.service import get_image_service
        _svc = get_image_service()
        backend = next((b for b in (getattr(_svc, "backends", None) or [])
                        if b.name == backend_name), None)

    hints = []
    if room_id:
        _sh = room_shape_hint(location, get_room_by_id(location, room_id),
                              outdoor=is_outdoor_room(location, room_id))
        if _sh:
            hints.append(_sh)
    from app.core.prompt_compose import compose as _compose
    composed = _compose(use_case=use_case, subject=subject, backend=backend,
                        hints=hints,
                        conditions=gallery_conditions(location, room_id,
                                                      use_case))

    # LLM stage: explicit request from the dialog button wins; without the
    # field the use-case flag decides (auto-prefill). Explicit false = off.
    from app.core import config as _cfg
    _want = data.get("llm")
    if (bool(_want) if _want is not None
            else _cfg.use_case_llm_compose(use_case)):
        from app.core.prompt_compose_llm import llm_compose
        composed = llm_compose(composed, use_case=use_case, subject=subject,
                               family=composed.meta.get("family", "keywords"),
                               force=bool(data.get("recompose")))

    # Backends without a negative input: the preview must show what the
    # engine will really see (final-prompt rule) — fold here, exactly like
    # the handoff does. The dialog then hides the negative field. Folding
    # twice is a no-op: the handoff skips every item the prompt already
    # negates, so the same terms are never appended a second time.
    prompt_out, negative_out = composed.prompt, composed.negative
    folded: List[str] = []
    supports_negative = True
    mode = "send"
    if backend is not None:
        mode = str(getattr(backend, "negative_mode", "send") or "send")
        supports_negative = mode == "send"
    if negative_out and mode != "send":
        # The same rule as the handoff (ImageBackend.generate): fold on a
        # backend without a negative input, drop on one that ignores it.
        if mode == "fold":
            from app.imagegen.negation_fold import fold_negatives
            prompt_out, folded = fold_negatives(
                prompt_out, negative_out, composed.meta.get("family", "keywords"))
        negative_out = ""

    return {"prompt": prompt_out, "negative": negative_out,
            "warnings": composed.warnings, "use_case": use_case,
            "llm_composed": bool(composed.meta.get("llm_composed")),
            "cache_hit": bool(composed.meta.get("cache_hit")),
            "supports_negative_prompt": supports_negative,
            "negative_folded": folded}


def gallery_makes(location: Dict[str, Any], data: Dict[str, Any]) -> List[str]:
    """What a gallery request makes, as its task says it (``track_start(makes=…)``): the type of picture of this place or room."""
    place, room = str(location.get("id") or ""), str(data.get("room_id") or "").strip()
    source = str(data.get("reference_image") or "").strip()
    if not room and source:         # an adjusted picture stays in the room of its source
        room = get_gallery_image_rooms(place).get(source, "")
    return ["gallery", place, room, str(data.get("prompt_type") or "").strip()]


async def generate_gallery_image_core(location_name: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Actual generation logic — fired by the single mode as a background
    task and awaited directly by the batch mode (dispatchers in
    app/routes/world.py).
    """
    import time

    try:
        custom_prompt = data.get("prompt", "").strip()
        room_id = data.get("room_id", "").strip()
        # A regenerate/adjust is a VARIANT of its source image: without an
        # explicit room_id it inherits the source's room assignment — the
        # adjust dialog never sends one, and the result silently landed as a
        # location-level image (finding 2026-07-26, "Adjust image — kitchen").
        if not room_id and (data.get("reference_image") or "").strip():
            from app.models.world import get_gallery_image_rooms
            room_id = get_gallery_image_rooms(location_name).get(
                (data.get("reference_image") or "").strip(), "")
        prompt_type = data.get("prompt_type", "").strip()  # day/night/building-<view>
        backend_name = data.get("backend", "").strip()
        loras_override = data.get("loras")
        model_override = data.get("model_override", "").strip()
        batch_track_id = data.get("_batch_track_id", "")

        location = resolve_location(location_name)
        if not location:
            raise HTTPException(status_code=404, detail=f"Location '{location_name}' not found")
        # What the render starts from; compared again when its result is stored.
        _location_prompts = prompts_of(location)
        _room_prompts = prompts_of(get_room_by_id(location, room_id)) if room_id else {}
        _replace_src = (data.get("reference_image") or "").strip() if data.get("replace_source") else ""
        _replaced = (write_gate.fingerprint(get_gallery_dir(location.get("id", location_name)) / _replace_src)
                     if _replace_src and "/" not in _replace_src and ".." not in _replace_src else "")

        # Prompt source: custom_prompt > room+type > room > prompt type > location description.
        # Subject only — framing/style come from the use case.
        prompt = custom_prompt or resolve_gallery_subject(
            location, room_id, prompt_type, location_name)
        from app.core.view_prompts import building_view, view_subject
        _view = building_view(prompt_type)
        # Composed subjects get the view phrase; a dialog prompt arrives final
        # (settings_applied) and already carries it from the preview.
        if _view and not custom_prompt:
            prompt = view_subject(_view, prompt)

        # Core image SERVICE — not the skill-manager lookup (see the
        # generate_location_image comment; TakePhoto has no backends).
        from app.imagegen.service import get_image_service
        img_skill = get_image_service()
        if not img_skill or not img_skill.enabled:
            raise HTTPException(status_code=503, detail="Image service not available")

        # An explicit dialog pick renders on exactly that backend — no
        # routing, no fallback (503 when it is not available; the single-mode
        # route checked it already, this catches a backend that dropped out
        # since). No pick = the "location" occasion of the image routing
        # (chain + re-run on the next entry after a failure). Neither path
        # probes every backend here: the explicit check probes the matching
        # ones (off the event loop), the routing its intended entry.
        backend = None
        if backend_name:
            from app.core.explicit_backend import require_explicit_backend_async
            backend = await require_explicit_backend_async(backend_name)
        explicit = backend is not None
        _attempt = {"n": 0}

        # Regenerate (self-reference): the prompt is a literal adjustment
        # instruction — no use-case prefix, no use-case negative.
        _is_regen = bool(data.get("use_source_as_reference"))
        _improve = (data.get("improvement_request") or "").strip()
        if _is_regen and _improve:
            from app.skills.image_regenerate import enhance_prompt
            prompt = await asyncio.to_thread(enhance_prompt, prompt, _improve, None)
            logger.info("Regenerate prompt rewritten via enhance_prompt: %s", prompt[:120])
        from app.core import config as _cfg
        _uc_name = gallery_use_case(location, room_id, prompt_type)
        _front_ref = (data.get("front_reference") or "").strip()
        _has_ref = ((_is_regen and bool((data.get("reference_image") or "").strip()))
                    or bool(_view and _view != "front" and _front_ref))
        _agent = location.get("name", location_name)

        from app.core.task_queue import get_task_queue
        _tq = get_task_queue()
        if batch_track_id:
            _track_id = batch_track_id
        else:
            _track_id = _tq.track_start(
                "image_gen", "Location image", agent_name=_agent,
                provider=(backend.name if explicit else ""), start_running=False,
                makes=gallery_makes(location, {"room_id": room_id, "prompt_type": prompt_type}))

        def _render(b) -> Dict[str, Any]:
            """Everything backend-dependent, built FOR ``b`` — the routing
            calls it again with the next backend after a failure."""
            first = _attempt["n"] == 0
            _attempt["n"] += 1
            _ucp = _cfg.resolve_use_case_style(
                _uc_name, getattr(b, "image_family", "") or "",
                backend_model=getattr(b, "model", "") or "")
            compose_meta: Dict[str, Any] = {}
            warnings: List[str] = []
            # A dialog-final prompt belongs to the backend it was composed
            # for: the explicit pick, or under "Auto (routing)" the backend
            # the chain resolves FIRST (the one the dialog showed). A re-run
            # on another backend composes for that backend instead.
            verbatim = bool(data.get("settings_applied")) and (explicit or first)
            if _is_regen:
                full_prompt, negative = prompt, ""
            elif verbatim:
                full_prompt = prompt
                negative = ((data.get("negative_prompt") or "").strip()
                            or _ucp.get("prompt_negative", ""))
                compose_meta = {"use_case": _uc_name, "settings_applied": True,
                                "llm_composed": bool(data.get("llm_composed")),
                                "cache_hit": bool(data.get("cache_hit"))}
            else:
                subject = prompt
                if data.get("settings_applied"):
                    # The dialog's final prompt was built for another backend:
                    # render the gallery's own subject for THIS one.
                    subject = resolve_gallery_subject(location, room_id, prompt_type,
                                                      location_name)
                    if _view:
                        subject = view_subject(_view, subject)
                from app.core.prompt_compose import compose as _compose
                _hints = []
                if room_id:
                    _sh = room_shape_hint(location, get_room_by_id(location, room_id),
                                          outdoor=is_outdoor_room(location, room_id))
                    if _sh:
                        _hints.append(_sh)
                _composed = _compose(use_case=_uc_name, subject=subject, backend=b,
                                     hints=_hints,
                                     conditions=gallery_conditions(location, room_id, _uc_name))
                if _cfg.use_case_llm_compose(_uc_name):
                    from app.core.prompt_compose_llm import llm_compose
                    _composed = llm_compose(_composed, use_case=_uc_name, subject=subject,
                                            family=_composed.meta.get("family", "keywords"))
                full_prompt, negative = _composed.prompt, _composed.negative
                compose_meta, warnings = _composed.meta, list(_composed.warnings)
                for _w in warnings:
                    logger.info("Prompt composer (%s): %s", _uc_name, _w)

            params: Dict[str, Any] = {"width": _location_image_width(),
                                      "height": _location_image_height()}
            if _view:
                # Square so the whole subject fits with a margin — every
                # building view feeds the image-to-3D pass (like the T-pose
                # reference), which needs the full silhouette in frame, not a
                # 16:9 crop.
                params["image_use_case"] = _uc_name
                params["width"] = 1024
                params["height"] = 1024
            # Caller-picked resolution beats every use-case default
            # (2026-07-25): a 2 x 5 room needs a 2 x 5 image, not the square
            # building format. Rounded/clamped by _clamp_image_dim; unset keeps
            # the default. Backends without a free size ignore the values —
            # best effort, never an error.
            _req_w = _clamp_image_dim(data.get("width"))
            _req_h = _clamp_image_dim(data.get("height"))
            if _req_w:
                params["width"] = _req_w
            if _req_h:
                params["height"] = _req_h
            if _req_w or _req_h:
                logger.info("Caller-picked image size: %sx%s",
                            params["width"], params["height"])
            # A dialog's model name belongs to the backend it was picked for
            # (backends read params["model"]).
            if model_override and (explicit or first):
                params["model"] = model_override
            # LoRA selection from the dialog. The dialog is backend-scoped
            # (LoRA library entries of the chosen backend only); the hard gate
            # is the server-side safety net for direct API calls on an explicit
            # pick. Library entries flagged missing pass — the flag can be
            # stale, a wrong pick fails visibly in the render result. A routed
            # render may land on a backend the dialog did not scope for, so
            # there the foreign entries are dropped (with one warning) instead.
            if loras_override is not None:
                if explicit:
                    from app.core.lora_library import (LoraNotAllowedError,
                                                       assert_loras_allowed)
                    try:
                        assert_loras_allowed(b, loras_override)
                    except LoraNotAllowedError as _lora_err:
                        raise HTTPException(status_code=400, detail=str(_lora_err))
                    params["lora_inputs"] = loras_override
                else:
                    from app.core.lora_library import (filter_allowed_loras,
                                                       warn_dropped_loras)
                    _kept, _dropped = filter_allowed_loras(b, loras_override)
                    if _dropped:
                        warn_dropped_loras(b.name, _dropped, "")
                    params["lora_inputs"] = _kept
            # Fresh seed per call so a regenerate produces a new image.
            import random as _rnd
            params["seed"] = _rnd.randint(1, 2**31 - 1)
            _slots = int(getattr(b, "ref_slot_count", 0) or 0)
            # Self-reference: the existing image as reference in slot 1 — for
            # "regenerate with current image". Only if the backend has
            # reference slots.
            if _is_regen and data.get("reference_image") and _slots >= 1:
                _ref_name = (data.get("reference_image") or "").strip()
                if _ref_name and "/" not in _ref_name and ".." not in _ref_name:
                    # get_gallery_dir is imported module-wide (top). NO local
                    # import here — it would turn get_gallery_dir into a
                    # function-wide local variable and blow up the save path
                    # with an UnboundLocalError as soon as this block does not
                    # run.
                    _ref_path = get_gallery_dir(location_name) / _ref_name
                    if _ref_path.exists():
                        params["reference_images"] = {"input_reference_image_1": str(_ref_path)}
                        logger.info("Gallery self reference in slot 1: %s", _ref_name)
            # A back/side view may take the FRONT render as its appearance
            # reference (design 2026-09-02) — style stays, unlike the
            # regenerate self-reference above. Only where the backend has a
            # slot and the file exists; otherwise the view renders from text
            # alone. A regenerate keeps ITS slot: the self-reference wins, so
            # the two can never overwrite each other's slot 1.
            if _view and _view != "front" and _front_ref and not _is_regen:
                if "/" in _front_ref or ".." in _front_ref:
                    logger.warning("front_reference rejected (path): %s", _front_ref)
                elif _slots < 1:
                    logger.info("front_reference ignored: backend %s has no "
                                "reference slot", b.name)
                else:
                    _front_path = get_gallery_dir(location_name) / _front_ref
                    if _front_path.exists():
                        params["reference_images"] = {
                            "input_reference_image_1": str(_front_path)}
                        params["reference_roles"] = {"input_reference_image_1": {
                            "role": "view_source", "label": "the front"}}
                        logger.info("Front reference in slot 1 for %s view: %s",
                                    _view, _front_ref)
                    else:
                        logger.warning("front_reference missing: %s", _front_ref)
            # The slotted front gets its role sentence (edit-prompt C25) — on
            # the SENT prompt only; the stored gallery prompt stays without it.
            sent_prompt = full_prompt
            if (params.get("reference_roles") or {}).get("input_reference_image_1", {}).get("role") == "view_source":
                from app.core.view_prompts import view_reference_sentence
                sent_prompt = with_role_sentence(full_prompt, view_reference_sentence(_view_noun(_uc_name)))
            # Context for the CENTRAL logging in backend.generate() (final
            # prompt, backend, model, LoRAs, refs and duration are set there).
            _log_meta = {"agent_name": _agent, "original_prompt": prompt,
                         "auto_enhance": False}
            if compose_meta:
                # Numeric verification runs over logs/image_prompts.jsonl —
                # the composer states which family, slot and hint produced
                # the final prompt.
                _log_meta["compose"] = compose_meta

            def _op(bb):
                def _gen():
                    try:
                        from app.core.task_router import match_queue_name
                        _tq.track_activate(_track_id, queue_name=match_queue_name(bb.name) or "",
                                           provider=bb.name)
                    except Exception:
                        pass
                    return bb.generate(sent_prompt, negative, params, log_meta=_log_meta)
                return img_skill.run_on_backend_channel(bb, _gen, task_type="image_gen",
                                                        agent_name=_agent)
            images, used = img_skill.run_on_backend(b, op=_op)
            return {"images": images, "backend": used, "full_prompt": full_prompt,
                    "params": params, "warnings": warnings, "log_meta": _log_meta}

        from app.imagegen.routing import NoRouteError, route_meta, run_routed
        from app.imagegen import magic_prompt as _magic
        _gen_start = time.time()
        try:
            try:
                # The dialog's Magic Prompt choice (None = the entry switch);
                # asyncio.to_thread copies the context into the worker thread.
                with _magic.override(_magic.parse_override(data.get("magic_prompt"))):
                    if explicit:
                        out, route = await asyncio.to_thread(_render, backend), None
                    else:
                        out, route = await asyncio.to_thread(
                            run_routed, "location", _render, has_ref=_has_ref,
                            pool=img_skill.pool)
            except (HTTPException, MediaGenerationDisabled) as _refused:
                _tq.track_finish(_track_id, error=str(
                    getattr(_refused, "detail", "") or _refused)[:200])
                raise
            except BackendBusyError as _busy:
                _tq.track_finish(_track_id, error="backend busy")
                raise HTTPException(status_code=503,
                                    detail=f"The image backend is busy — please try again later ({_busy})")
            except NoRouteError as _nr:
                _tq.track_finish(_track_id, error=str(_nr)[:200])
                raise HTTPException(status_code=503, detail=str(_nr))
            except RuntimeError as _err:
                _tq.track_finish(_track_id, error=str(_err)[:200])
                raise HTTPException(status_code=500, detail=str(_err))
            images, backend = out["images"], out["backend"]
            full_prompt, params, _warnings = out["full_prompt"], out["params"], out["warnings"]
            logger.info("Gallery render on backend %s%s", backend.name,
                        "" if route is None else
                        f" (routing {route.occasion}, position {route.position})")

            loc_id = location.get("id", location_name)
            async with write_gate.writing_async():
                now = resolve_location(loc_id)
                if not now:
                    _tq.track_finish(_track_id, error=_LOCATION_GONE)
                    raise HTTPException(status_code=404, detail=_LOCATION_GONE)
                gallery_dir = get_gallery_dir(loc_id)
                gallery_dir.mkdir(parents=True, exist_ok=True)
                # Replace ("new image" checkbox off): overwrite the source image
                # in place — keeps the file name and thus the room/type/map assignment
                # and the background flag. Otherwise a new image with a timestamp;
                # also when the source is no longer the image that was replaced.
                _is_replace = bool(
                    _replaced and write_gate.fingerprint(gallery_dir / _replace_src) == _replaced)
                image_name = _replace_src if _is_replace else _new_image_name()
                image_path = gallery_dir / image_name
                image_path.write_bytes(images[0])

                # Save the prompt for a later upgrade
                save_gallery_prompt(loc_id, image_name, full_prompt)

                # Mark the new image as background by default — do NOT toggle on an
                # in-place replace (otherwise an already-set flag flips over), and
                # NOT for building renders: those are mesh art, never a room
                # background.
                if not _is_replace and not _view:
                    toggle_background_image(loc_id, image_name)

                # Set the room assignment when room_id is given
                if room_id:
                    set_gallery_image_room(loc_id, image_name, room_id)
                    # Remove the prompt_changed flag — the image was created from the prompt
                    if prompts_of(get_room_by_id(now, room_id)) == _room_prompts:
                        clear_room_prompt_changed(loc_id, room_id)
                elif not custom_prompt:
                    # Location-level prompt was used — remove the flag there
                    if prompts_of(now) == _location_prompts:
                        clear_location_prompt_changed(loc_id)

                # Save generation metadata (service + model + LoRAs)
                _model_used = (getattr(backend, 'last_used_checkpoint', '')
                               or getattr(backend, 'model', '')
                               or getattr(backend, 'checkpoint', '') or '')
                _loras_used = [str(l.get("name")).strip()
                               for l in (params.get("lora_inputs") or params.get("loras") or [])
                               if isinstance(l, dict) and (l.get("name") or "").strip()
                               and l.get("name") != "None"]
                _gallery_meta = {
                    "backend": backend.name,
                    "backend_type": backend.api_type,
                    "model": _model_used,
                    "loras": _loras_used,
                    **route_meta(route),
                }
                # Magic Prompt: whether it was sent and the prompt the hub really used.
                for _k in ("magic_prompt", "revised_prompt"):
                    if _k in (out.get("log_meta") or {}):
                        _gallery_meta[_k] = out["log_meta"][_k]
                # A re-render names the picture it replaces (fallback_rerender) in
                # the SAME write — a crash in between would leave a replacement
                # nobody recognises as one, and the original would be rendered again.
                _source_file = str(data.get("source_file") or "").strip()
                if _source_file:
                    _gallery_meta["source_file"] = _source_file
                set_gallery_image_meta(loc_id, image_name, _gallery_meta)

                # Set the image type when prompt_type is given
                # (day/night/building-<view>)
                if prompt_type in ("day", "night") or _view:
                    set_gallery_image_type(loc_id, image_name, prompt_type)

            await asyncio.to_thread(variant_pictures.show_own, loc_id, image_name)
            _tq.track_finish(_track_id)
            _gen_duration = time.time() - _gen_start
            logger.info("Image generated: %s (%s)/%s%s", location['name'], loc_id, image_name,
                        f" room={room_id}" if room_id else "")

            # Image-prompt logging now happens CENTRALLY in backend.generate()
            # (with the final, trigger-injected prompt) — via log_meta below.
            return {"status": "success", "location": location["name"],
                    "location_id": loc_id, "image": image_name,
                    "warnings": _warnings}
        except (HTTPException, MediaGenerationDisabled):
            # Already finished (refused) above — never a second track_finish.
            raise
        except Exception as e:
            _tq.track_finish(_track_id, error=str(e))
            raise

    except (HTTPException, MediaGenerationDisabled):
        # The media master switch reaches the server's 409 handler untouched.
        raise
    except Exception as e:
        logger.error("Gallery error: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


# Time-of-day clauses for the day/night variant, keyed (is_room, is_night).
# Interiors get no sky or stars — their light changes, not the weather.
_TIME_VARIANT_CLAUSES = {
    (True, True): ("at night, dim warm lamp light, evening atmosphere, "
                   "cozy shadows, dark sky outside the windows"),
    (True, False): ("in daytime, bright natural light, sunlight through the "
                    "windows, warm daylight atmosphere"),
    (False, True): ("at night, dark sky, moonlight, stars, dim lighting, "
                    "evening mood"),
    (False, False): ("in daytime, bright sunlight, clear sky, natural "
                     "lighting, warm daylight atmosphere"),
}


#: The role sentence of the day/night variant's source image (edit-prompt C25):
#: the picture is the edit's canvas, only the light changes.
TIME_VARIANT_KEEP = ("Keep the layout, every building and object, and the camera angle of <ref 1> exactly as "
                     "they are; change only the time of day and the light.")


def time_variant_subject(location: Dict[str, Any], image_name: str, target_type: str) -> str:
    """What a day/night variant of a gallery image renders by itself: the day/night prompt (or the description) of the
    image's room, else of the place, plus the time-of-day clause and, in the open air, the weather."""
    prompt_field = f"image_prompt_{target_type}"
    # Check the room assignment of the source image
    source_room_id = get_gallery_image_rooms(location.get("id", "")).get(image_name, "")
    description = ""
    is_room = False
    if source_room_id:
        room = get_room_by_id(location, source_room_id)
        if room:
            is_room = True
            description = room.get(prompt_field, "") or room.get("description", "")
    if not description:
        description = location.get(prompt_field, "") or location.get("description", location.get("name", ""))

    # SUBJECT + time-of-day clause only. Framing, "no people" and the
    # photographic tail come from the location use-case style (composed
    # by the render) — repeating them here doubled the frame, and the literal
    # "16:9 aspect ratio" fought the real canvas from params.width/height.
    prompt = f"{description}, {_TIME_VARIANT_CLAUSES[(is_room, target_type == 'night')]}"

    # Weather of the current season on top — but ONLY outdoors and ONLY
    # the weather. The time of day is the one thing the user picked here
    # (target_type), so the clock's own day bucket must stay out of it or
    # a "night" variant would arrive carrying "morning".
    if is_outdoor_room(location, source_room_id):
        from app.core.atmosphere_zones import location_point
        from app.core.timeutils import game_time as _gt
        prompt += f", {_gt().atmosphere(at=location_point(location))['label']}"
    return prompt


async def generate_time_variant_core(location_name: str, image_name: str,
                                     target_type: str, backend_name: str,
                                     custom_prompt: str,
                                     loras: List[Dict[str, Any]] | None = None) -> Dict[str, Any]:
    """Logic core of the day/night time variant (img2img with the source
    image as the reference). The route keeps parsing/traversal/HTTP mapping;
    the 404 guards for location/source image sit mid-logic here.

    No ``backend_name`` = the "timevariant" occasion of the image routing
    (backends with at least one reference slot; a failure re-runs on the
    next chain entry). An explicit pick renders on exactly that backend —
    no routing, no fallback. ``loras`` (the dialog's pick): one the explicit
    backend must not use is a 400, a routed render drops it with a warning.
    """
    import time

    location = resolve_location(location_name)
    if not location:
        raise HTTPException(status_code=404, detail=f"Location '{location_name}' not found")

    loc_id = location.get("id", location_name)
    gallery_dir = get_gallery_dir(loc_id)
    source_path = gallery_dir / image_name
    if not source_path.exists():
        raise HTTPException(status_code=404, detail="Source image not found")

    # Prompt: custom or automatically from the day/night prompt / description
    prompt = custom_prompt or time_variant_subject(location, image_name, target_type)

    # Core image SERVICE (wave-6 split) — NOT the skill-manager lookup: the
    # TakePhoto VERB kept SKILL_ID "image_generation" for its per-character
    # config, but has no backends/pool (crashed with AttributeError and left
    # the track pending forever).
    from app.imagegen.service import get_image_service
    img_skill = get_image_service()
    if not img_skill or not img_skill.enabled:
        raise HTTPException(status_code=503, detail="Image service not available")

    # The time variant needs an edit backend with a reference-image slot (the
    # source image is the image being edited). An inpaint backend does NOT
    # fit — it expects a mask, which the day/night convert does not provide.
    def _suits(b) -> bool:
        return (is_generator_backend(b)
                and int(getattr(b, "ref_slot_count", 0) or 0) >= 1)

    backend = None
    if backend_name:
        # The explicit check probes the matching backends fresh, off the
        # event loop (the routed path: the routing probes its intended
        # entry); 503 when the pick is not available.
        from app.core.explicit_backend import require_explicit_backend_async
        backend = await require_explicit_backend_async(backend_name,
                                                       has_input_image=True)
        if not _suits(backend):
            raise HTTPException(
                status_code=400,
                detail=(f"Backend '{backend.name}' cannot render day/night variants "
                        "(inpaint, or no reference-image slot)."))
        if loras:
            from app.core.lora_library import LoraNotAllowedError, assert_loras_allowed
            try:
                assert_loras_allowed(backend, loras)
            except LoraNotAllowedError as _lora_err:
                raise HTTPException(status_code=400, detail=str(_lora_err))

    from app.core.prompt_compose import compose as _compose
    from app.imagegen.routing import NoRouteError, route_meta, run_routed
    from app.core.task_queue import get_task_queue
    _tq = get_task_queue()
    _variant_label = "Night view" if target_type == "night" else "Day view"
    _agent = location.get("name", location_name)
    _track_id = _tq.track_start("image_gen", _variant_label, agent_name=_agent,
                                provider=(backend.name if backend else ""),
                                start_running=False,
                                makes=gallery_makes(location, {"room_id": get_gallery_image_rooms(loc_id).get(image_name, ""), "prompt_type": target_type}))

    def _render(b):
        """Style/negative for ``b`` — a re-run after a failure composes for
        the next backend of the chain."""
        composed = _compose(use_case="location", subject=prompt, backend=b)
        for _w in composed.warnings:
            logger.info("Prompt composer (location/time-variant): %s", _w)
        # Day/night variants are background images — full size, no
        # downscale. Fresh seed per call: the variant should always produce a
        # new image instead of hitting a backend-side prompt+seed cache. The
        # source image is the primary edit reference in slot 1.
        import random as _rnd
        params = {"width": _location_image_width(), "height": _location_image_height(),
                  "seed": _rnd.randint(1, 2**31 - 1),
                  "reference_images": {"input_reference_image_1": str(source_path)}}
        params["reference_roles"] = {"input_reference_image_1": {"role": "canvas",
                                                                 "label": "the place"}}
        if loras:
            from app.core.lora_library import filter_allowed_loras, warn_dropped_loras
            kept, dropped = filter_allowed_loras(b, loras)
            if dropped:
                warn_dropped_loras(b.name, dropped, "")
            if kept:
                params["lora_inputs"] = kept
        # The source image's role sentence (edit-prompt C25) — on the SENT
        # prompt only; the stored gallery prompt stays without it.
        sent_prompt = with_role_sentence(composed.prompt, TIME_VARIANT_KEEP)
        _log_meta = {"agent_name": _agent, "original_prompt": prompt,
                     "auto_enhance": False, "compose": composed.meta}

        # GPU provider queue: serialized per backend; the track turns active
        # only once the channel picks up the work (waiting ones stay pending).
        def _op(bb):
            def _gen():
                try:
                    from app.core.task_router import match_queue_name
                    _tq.track_activate(_track_id, queue_name=match_queue_name(bb.name) or "",
                                       provider=bb.name)
                except Exception:
                    pass
                return bb.generate(sent_prompt, composed.negative, params,
                                   log_meta=_log_meta)
            return img_skill.run_on_backend_channel(bb, _gen, task_type="image_gen",
                                                    agent_name=_agent)
        images, used = img_skill.run_on_backend(b, op=_op)
        return {"images": images, "backend": used, "full_prompt": composed.prompt,
                "params": params}

    _gen_start = time.time()
    try:
        try:
            if backend is not None:
                out, route = await asyncio.to_thread(_render, backend), None
            else:
                out, route = await asyncio.to_thread(
                    run_routed, "timevariant", _render, has_ref=True, pool=img_skill.pool)
        except MediaGenerationDisabled:
            _tq.track_finish(_track_id, error="media generation disabled")
            raise
        except BackendBusyError as _busy:
            _tq.track_finish(_track_id, error="backend busy")
            raise HTTPException(status_code=503,
                                detail=f"The image backend is busy — please try again later ({_busy})")
        except NoRouteError as _nr:
            _tq.track_finish(_track_id, error=str(_nr)[:200])
            raise HTTPException(status_code=503, detail=str(_nr))
        except RuntimeError as _err:
            _tq.track_finish(_track_id, error=str(_err)[:200])
            raise HTTPException(status_code=500, detail=str(_err))
        images, backend = out["images"], out["backend"]
        full_prompt, params = out["full_prompt"], out["params"]

        async with write_gate.writing_async():
            if not resolve_location(loc_id):
                _tq.track_finish(_track_id, error=_LOCATION_GONE)
                raise HTTPException(status_code=404, detail=_LOCATION_GONE)
            gallery_dir.mkdir(parents=True, exist_ok=True)
            new_image_name = _new_image_name()
            new_image_path = gallery_dir / new_image_name
            new_image_path.write_bytes(images[0])

            # Save the prompt
            save_gallery_prompt(loc_id, new_image_name, full_prompt)

            # Mark as background
            toggle_background_image(loc_id, new_image_name)

            # Set the type (day/night)
            set_gallery_image_type(loc_id, new_image_name, target_type)

            # Take over the room assignment from the source image
            image_rooms = get_gallery_image_rooms(loc_id)
            source_room = image_rooms.get(image_name, "")
            if source_room:
                set_gallery_image_room(loc_id, new_image_name, source_room)

            # Save the meta
            _model_used = (getattr(backend, 'last_used_checkpoint', '')
                           or getattr(backend, 'model', '')
                           or getattr(backend, 'checkpoint', '') or '')
            _loras_used = [str(l.get("name")).strip()
                           for l in (params.get("lora_inputs") or params.get("loras") or [])
                           if isinstance(l, dict) and (l.get("name") or "").strip()
                           and l.get("name") != "None"]
            set_gallery_image_meta(loc_id, new_image_name, {
                "backend": backend.name,
                "backend_type": backend.api_type,
                "model": _model_used,
                "loras": _loras_used,
                "source": image_name,
                **route_meta(route),
            })
        await asyncio.to_thread(variant_pictures.show_own, loc_id, new_image_name)

        _tq.track_finish(_track_id)
        _gen_duration = time.time() - _gen_start
        logger.info("%s generated: %s (%s)/%s -> %s", _variant_label, location['name'],
                    loc_id, image_name, new_image_name)

        # Image-prompt logging now happens CENTRALLY in backend.generate()
        # (final, trigger-injected) — via log_meta on the generate call.
        return {"status": "success", "location_id": loc_id, "image": new_image_name, "source": image_name}
    except (HTTPException, MediaGenerationDisabled):
        # Already finished above — never a second track_finish.
        raise
    except Exception as e:
        _tq.track_finish(_track_id, error=str(e))
        raise
