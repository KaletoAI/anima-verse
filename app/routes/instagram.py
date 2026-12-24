"""Instagram Feed Routes - Unified Feed API"""
import mimetypes
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response
from typing import Dict, Any

from fastapi import Request
from app.core import users
from app.core.auth_dependency import get_current_user
from app.core.log import get_logger
from app.core.explicit_backend import require_explicit_backend
from app.core.variant_gate import require_active

logger = get_logger("instagram")

from app.models.instagram import load_feed, save_feed, get_post, delete_post, toggle_like, add_comment, add_character_like, get_instagram_dir, load_image_meta, save_image_meta
from app.models.memory import upsert_relationship_memory as upsert_character_relationship

from app.core.timeutils import utc_now_iso

router = APIRouter(prefix="/instagram", tags=["instagram"])


def _require_actor_allowed(request: Request, actor_name: str) -> None:
    """Ensure a non-admin caller can act as ``actor_name``."""
    user = get_current_user(request)
    if user.get("role") == users.ROLE_ADMIN:
        return
    allowed = set(user.get("allowed_characters") or [])
    if not actor_name or actor_name not in allowed:
        raise HTTPException(status_code=403, detail="No access to this character")


def _require_post_owner_or_admin(request: Request, post: Dict[str, Any]) -> None:
    """Ensure a non-admin caller owns the character who authored ``post``."""
    _require_actor_allowed(request, str(post.get("agent_name") or ""))


@router.get("/feed")
def get_feed(character_name: str = "", limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    """Gibt den unified Instagram-Feed zurueck. Optional nach character_name filtern."""
    try:
        feed = load_feed()

        # Optional nach Character filtern
        if character_name:
            feed = [p for p in feed if p.get("agent_name") == character_name]

        total = len(feed)
        paginated = feed[offset:offset + limit]

        # Bild-URL + Metadaten fuer jeden Post ergaenzen
        for post in paginated:
            post["image_url"] = f"/instagram/images/{post['image_filename']}"
            # Multi-Image URLs (Carousel)
            if post.get("image_filenames"):
                post["image_urls"] = [
                    f"/instagram/images/{fn}"
                    for fn in post["image_filenames"]
                ]
            # Video-URL ergaenzen falls vorhanden
            if post.get("video_filename"):
                post["video_url"] = f"/instagram/images/{post['video_filename']}"
            # Bild-Metadaten aus separater JSON-Datei laden
            post["image_meta"] = load_image_meta(post.get("image_filename", ""))

        return {
            "total": total,
            "offset": offset,
            "limit": limit,
            "posts": paginated,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/post/{post_id}")
def get_single_post(post_id: str) -> Dict[str, Any]:
    """Gibt einen einzelnen Post zurueck."""
    post = get_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post nicht gefunden")
    post["image_url"] = f"/instagram/images/{post['image_filename']}"
    return {"post": post}


@router.delete("/post/{post_id}")
def delete_single_post(post_id: str, request: Request) -> Dict[str, Any]:
    """Delete a post together with its images, metas and videos."""
    post = get_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    _require_post_owner_or_admin(request, post)
    if delete_post(post_id):
        return {"status": "success", "message": f"Post {post_id} deleted"}
    raise HTTPException(status_code=404, detail="Post not found")


@router.delete("/post/{post_id}/image/{image_filename}")
def delete_post_image(post_id: str, image_filename: str, request: Request) -> Dict[str, Any]:
    """Loescht ein einzelnes Bild aus einem Carousel-Post."""
    if ".." in image_filename or "/" in image_filename or "\\" in image_filename:
        raise HTTPException(status_code=400, detail="Ungueltiger Dateiname")
    post = get_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post nicht gefunden")
    _require_post_owner_or_admin(request, post)
    from app.models.instagram import remove_post_image
    if remove_post_image(post_id, image_filename):
        return {"status": "success", "deleted_image": image_filename}
    raise HTTPException(status_code=404, detail="Bild nicht im Post gefunden")


@router.post("/post/{post_id}/like")
def like_post(post_id: str, request: Request, liker_name: str = "") -> Dict[str, Any]:
    """Erhoeht den Like-Zaehler eines Posts."""
    liker_name = (liker_name or "").strip()
    if liker_name:
        _require_actor_allowed(request, liker_name)
    else:
        from app.models.account import get_active_character
        liker_name = (get_active_character() or "").strip()
        if not liker_name:
            # Ohne aktiven Avatar gibt es keinen Charakter, der "liked".
            # Frueher wurde "Player" eingesetzt — landete dann als
            # Pseudo-Charakter in character_relationships.
            raise HTTPException(
                status_code=400,
                detail="No active avatar — set one before liking posts."
            )
        _require_actor_allowed(request, liker_name)
    # Nutze add_character_like fuer named tracking, Fallback auf toggle_like
    liked = add_character_like(post_id, liker_name)
    if not liked:
        # Bereits geliked oder nicht gefunden — trotzdem toggle_like als Fallback
        toggle_like(post_id)
    post_after = get_post(post_id)
    new_count = post_after.get("likes", 0) if post_after else None
    if new_count is not None:
        # Beziehungsfakt: Character merkt sich, dass jemand den Post geliked hat
        post = get_post(post_id)
        if post:
            character_name = post.get("agent_name", "")
            caption_preview = (post.get("caption") or "")[:60]
            if character_name and liker_name:
                upsert_character_relationship(
                    character_name=character_name,
                    related_character=liker_name,
                    new_fact=f'{liker_name} liked my Instagram post: "{caption_preview}"',
                    replace_prefix=f"{liker_name} liked my Instagram post:")
        return {"status": "success", "likes": new_count}
    raise HTTPException(status_code=404, detail="Post nicht gefunden")


@router.post("/post/{post_id}/comment")
async def comment_post(post_id: str, request: Request) -> Dict[str, Any]:
    """Fuegt einen Kommentar zu einem Post hinzu."""
    import asyncio
    data = await request.json()
    explicit_commenter = (data.get("commenter_name") or "").strip() if isinstance(data, dict) else ""
    if explicit_commenter:
        _require_actor_allowed(request, explicit_commenter)
    user = get_current_user(request)
    return await asyncio.to_thread(_comment_post_sync, post_id, data, user)


def _comment_post_sync(post_id: str, data: Any, user: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """The blocking body of ``comment_post`` — runs in the threadpool."""
    user_id = data.get("user_id", "")
    commenter_name = data.get("commenter_name", "").strip()
    text = data.get("text", "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Kommentartext erforderlich")
    if not commenter_name:
        from app.models.account import get_active_character
        commenter_name = (get_active_character() or "").strip()
        if not commenter_name:
            raise HTTPException(
                status_code=400,
                detail="No active avatar — set one before commenting."
            )
    if user is not None and user.get("role") != users.ROLE_ADMIN:
        if commenter_name not in set(user.get("allowed_characters") or []):
            raise HTTPException(status_code=403, detail="No access to this character")

    comment = add_comment(post_id, commenter_name, text)
    if comment:
        # character_name aus dem Post holen fuer Knowledge + Reaktion
        post = get_post(post_id)
        character_name = post.get("agent_name", "") if post else ""
        if character_name:
            try:
                upsert_character_relationship(
                    character_name=character_name,
                    related_character=commenter_name,
                    new_fact=f'{commenter_name} commented on my Instagram: "{text[:120]}"',
                    replace_prefix=f"{commenter_name} commented on my Instagram:")
            except Exception as e:
                logger.error("Knowledge-Eintrag fehlgeschlagen: %s", e)

            # Character reaction to a user comment via generic hook (F5) —
            # the instagram package listens (only when the commenter is not
            # the character itself).
            if commenter_name != character_name:
                try:
                    from app.core.hooks import emit
                    emit("instagram.user_comment",
                         character_name=character_name,
                         post_id=post_id,
                         commenter_name=commenter_name,
                         comment_text=text,
                         comment_id=comment.get("id", ""),
                         post=post)
                except Exception as e:
                    logger.error("Character-Reaktion Trigger fehlgeschlagen: %s", e)

        return {"status": "success", "comment": comment}
    raise HTTPException(status_code=404, detail="Post nicht gefunden")


@router.post("/post/{post_id}/detect-characters")
async def detect_post_characters(post_id: str, request: Request) -> Dict[str, Any]:
    """Erkennt im Post verwendete Characters aus reference_images Metadaten."""
    import asyncio

    data = await request.json()
    return await asyncio.to_thread(_detect_post_characters_sync, post_id, data)


def _detect_post_characters_sync(post_id: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``detect_post_characters`` — runs in the
    threadpool."""
    from app.models.character import list_available_characters
    from app.models.account import get_active_character
    user_id = data.get("user_id", "")

    post = get_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post nicht gefunden")

    character_name = post.get("agent_name", "")
    all_chars = list_available_characters()
    # Avatar = vom User gesteuerter Character (kein Login-Name).
    avatar_name = get_active_character() or ""

    def _match_char(filename: str) -> str:
        """Match a reference filename to a known character. Filenames typically
        replace spaces with underscores, so check both forms."""
        for c in all_chars:
            for prefix in (c + "_", c.replace(" ", "_") + "_"):
                if filename.startswith(prefix):
                    return c
        return ""

    # 1. Primaer: explizit gespeicherte character_names
    img_meta = load_image_meta(post.get("image_filename", ""))
    saved_names = (img_meta or {}).get("character_names")
    if saved_names and isinstance(saved_names, list):
        detected_names = saved_names
    else:
        # 2. Fallback: aus reference_images ableiten
        #    Slot 4 ist Location-Hintergrund, keine Person
        detected_names = []
        ref_images = (img_meta or {}).get("reference_images", {})
        for _slot, ref_filename in ref_images.items():
            if _slot == "input_reference_image_4":
                continue  # Location-Slot
            matched = _match_char(ref_filename)
            if matched and matched not in detected_names:
                detected_names.append(matched)

        # 3. Fallback: Prompt-basierte Erkennung
        if not detected_names:
            image_prompt = (img_meta or {}).get("prompt", "") or post.get("image_prompt", "")
            if image_prompt and character_name:
                from app.core.prompt_builder import PromptBuilder
                _pb = PromptBuilder(character_name)
                _persons = _pb.detect_persons(image_prompt)
                appearances = [{"name": p.name, "appearance": p.appearance} for p in _persons]
                detected_names = [p["name"] for p in appearances]

    available = []
    if character_name in all_chars:
        available.append({"name": character_name, "type": "agent"})
    if avatar_name and avatar_name in all_chars and avatar_name != character_name:
        available.append({"name": avatar_name, "type": "user"})
    for c in all_chars:
        if c != character_name and c != avatar_name:
            available.append({"name": c, "type": "character"})

    return {"detected": detected_names, "available": available}


@router.post("/post/{post_id}/regenerate")
async def regenerate_post_image(post_id: str, request: Request):
    """Regenerates a post image via the core image-service pipeline."""
    import asyncio

    post = get_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    _require_post_owner_or_admin(request, post)
    require_active(post.get("agent_name", ""))
    data = await request.json()
    return await asyncio.to_thread(_regenerate_post_image_sync, post_id, data)


def _regenerate_post_image_sync(post_id: str, data: Any):
    """The blocking body of ``regenerate_post_image`` — runs in the
    threadpool."""
    from app.skills.image_regenerate import regenerate_image
    from app.models.character import get_character_config
    user_id = data.get("user_id", "")

    post = get_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    character_name = post.get("agent_name", "")
    image_filename = post.get("image_filename", "")
    instagram_dir = get_instagram_dir()
    image_path = instagram_dir / image_filename
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Image file not found")

    # The prompt from the image meta, else the one of the feed entry
    img_meta = load_image_meta(image_filename)
    image_prompt = (img_meta or {}).get("prompt", "") or post.get("image_prompt", "")
    if not image_prompt:
        raise HTTPException(status_code=422, detail="No prompt stored for this image.")

    # A custom prompt from the dialog replaces the stored one
    custom_prompt = data.get("custom_prompt", "").strip()
    if custom_prompt:
        image_prompt = custom_prompt

    improvement_request = data.get("improvement_request", "").strip()
    backend_name = data.get("backend", "").strip()
    loras = data.get("loras")  # Optional: [{name, strength}, ...]
    model_override = data.get("model_override", "").strip()
    character_names = data.get("character_names")  # Optional: explicit character selection
    room_id = data.get("room_id", "").strip()
    negative_prompt_override = data.get("negative_prompt", "").strip()
    create_new = data.get("create_new", False)
    use_room = data.get("use_room", True)
    use_source_as_reference = bool(data.get("use_source_as_reference", False))
    from app.imagegen.pose_check import parse_override
    pose_check = parse_override(data.get("pose_check"))  # None = routing switch
    from app.imagegen import magic_prompt as _magic
    magic_prompt = _magic.stored_or(_magic.parse_override(data.get("magic_prompt")), img_meta)
    # The original location from the image meta
    original_location_id = (img_meta or {}).get("location", "")
    original_room_id = (img_meta or {}).get("room_id", "")
    agent_config = get_character_config(character_name)
    if backend_name:
        # A dead explicit pick is the caller's answer (503), not a track
        # that fails in the background thread.
        require_explicit_backend(backend_name)

    from app.core.task_queue import get_task_queue
    from app.core.task_router import resolve_queue
    _tq = get_task_queue()
    _queue = resolve_queue("image_regenerate", {}, agent_name=character_name)
    _track_id = _tq.track_start(
        "image_regenerate", "Instagram Bild regenerieren", agent_name=character_name,
        provider=backend_name or "",
        queue_name=_queue,
        start_running=False)

    def _run_regen():
        try:
            _success, final_prompt, actual_path = regenerate_image(
                character_name, str(image_path), image_prompt,
                improvement_request=improvement_request, backend_name=backend_name,
                agent_config=agent_config, loras=loras, model_override=model_override,
                character_names=character_names, room_id=room_id,
                location_id=original_location_id, source_room_id=original_room_id,
                negative_prompt_override=negative_prompt_override, track_id=_track_id,
                create_new=bool(create_new), use_room=bool(use_room),
                use_source_as_reference=use_source_as_reference,
                source_image_path=str(image_path), pose_check=pose_check,
                keep_source_references=True, magic_prompt=magic_prompt)
            from pathlib import Path as _Path
            _actual_filename = _Path(actual_path).name
            if final_prompt != image_prompt:
                meta = load_image_meta(_actual_filename) or {}
                meta["prompt"] = final_prompt
                save_image_meta(_actual_filename, meta)
            # create_new: add the new image to the post (carousel)
            if create_new and _actual_filename != image_filename:
                from app.models.instagram import add_post_image
                add_post_image(post_id, _actual_filename)
            _tq.track_finish(_track_id)
        except Exception as e:
            logger.error("Instagram regeneration failed: %s", e)
            _tq.track_finish(_track_id, error=str(e))

    import threading
    threading.Thread(target=_run_regen, daemon=True).start()
    return {"status": "started", "post_id": post_id, "track_id": _track_id}


@router.get("/images/{image_filename}")
def get_instagram_image(image_filename: str):
    """Liefert ein Instagram-Bild aus dem unified Instagram-Ordner."""
    try:
        # Sicherheit: Path Traversal verhindern
        if ".." in image_filename or "/" in image_filename:
            raise HTTPException(status_code=400, detail="Ungueltiger Dateiname")

        instagram_dir = get_instagram_dir()
        image_path = instagram_dir / image_filename

        if not image_path.exists():
            return Response(status_code=204)

        media_type, _ = mimetypes.guess_type(str(image_path))
        return FileResponse(
            image_path,
            media_type=media_type or "application/octet-stream",
            headers={"Cache-Control": "no-cache"}
        )
    except HTTPException as e:
        raise e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/images/{video_filename}/webm")
def get_instagram_video_webm(video_filename: str, request: Request):
    """WebM (VP9) companion of an Instagram MP4 (see the character route)."""
    from app.core.http_files import etag_file_response
    from app.core.video_webm import WEBM_MEDIA_TYPE, ensure_webm
    if ".." in video_filename or "/" in video_filename or "\\" in video_filename:
        raise HTTPException(status_code=400, detail="Ungueltiger Dateiname")
    video = get_instagram_dir() / video_filename
    if video.suffix.lower() != ".mp4" or not video.is_file():
        return Response(status_code=404)
    webm = ensure_webm(video, wait=30.0)
    if webm is None:
        return Response(status_code=503, headers={"Retry-After": "10"})
    return etag_file_response(webm, request, WEBM_MEDIA_TYPE)


@router.post("/post/{post_id}/suggest-animate-prompt")
async def suggest_instagram_animate_prompt(post_id: str, request: Request) -> Dict[str, str]:
    """A motion prompt for one Instagram image (the animate dialog's
    "Suggest"), from its image analysis through the ``animation_prompt``
    template. Body: { system_prompt? } — it replaces the template's system
    part; the LLM is the one the routing gives the task."""
    import asyncio

    data = await request.json()
    user_id = data.get("user_id", "")
    custom_system_prompt = data.get("system_prompt", "")

    post = get_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    _require_post_owner_or_admin(request, post)
    require_active(post.get("agent_name", ""))

    character_name = post.get("agent_name", "")
    image_filename = post.get("image_filename", "")
    instagram_dir = get_instagram_dir()
    image_path = instagram_dir / image_filename
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Image file not found")

    def _generate_prompt() -> str:
        meta = load_image_meta(image_filename) or {}

        # Image analysis from the metadata, or generated (and stored) when missing
        image_analysis = meta.get("image_analysis", "")
        if not image_analysis:
            logger.info("[suggest-animate] Instagram: no image analysis, generating one...")
            try:
                from app.imagegen.service import get_image_service
                skill = get_image_service()
                image_analysis = skill._generate_image_analysis(str(image_path), character_name)
                if image_analysis:
                    meta["image_analysis"] = image_analysis
                    save_image_meta(image_filename, meta)
            except Exception as e:
                logger.warning("[suggest-animate] image analysis failed: %s", e)

        if not image_analysis:
            raise ValueError("No image analysis available")

        logger.info("[suggest-animate] Instagram: image analysis present, calling the LLM...")

        from app.core.llm_router import llm_call
        from app.core.prompt_templates import render_task
        default_system, user_prompt = render_task(
            "animation_prompt", image_analysis=image_analysis)
        system_content = custom_system_prompt or default_system
        response = llm_call(
            task="instagram_caption",
            system_prompt=system_content,
            user_prompt=user_prompt,
            agent_name=character_name)
        result = (response.content or "").strip().strip('"').strip("'")
        logger.info("[suggest-animate] Instagram Prompt: %s", result[:100])
        return result

    try:
        prompt = await asyncio.get_event_loop().run_in_executor(None, _generate_prompt)
        return {"prompt": prompt}
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        logger.error("[suggest-animate] Instagram failed: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/post/{post_id}/animate")
async def animate_instagram_post(post_id: str, request: Request) -> Dict[str, Any]:
    """Animates an Instagram image as a video."""
    import asyncio
    post = get_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    _require_post_owner_or_admin(request, post)
    require_active(post.get("agent_name", ""))
    data = await request.json()
    return await asyncio.to_thread(_animate_instagram_post_sync, post_id, data)


def _animate_instagram_post_sync(post_id: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``animate_instagram_post`` — runs in the
    threadpool.

    ``service`` in the body is an explicit pick (the animate dialog's
    backend): exactly that video backend, never another one. Without it the
    "video" chain of the image routing picks the backend. An explicit pick
    that is not available is a 503 and a dialog LoRA it does not know a 400
    BEFORE anything starts — the background thread could only log it. (The
    render checks both again: the backend may drop out in between.)"""
    user_id = data.get("user_id", "")

    post = get_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    character_name = post.get("agent_name", "")
    image_filename = post.get("image_filename", "")
    instagram_dir = get_instagram_dir()
    image_path = instagram_dir / image_filename
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Image file not found")

    prompt = data.get("prompt", "").strip()
    if not prompt:
        img_meta = load_image_meta(image_filename)
        prompt = (img_meta or {}).get("prompt", "") or post.get("image_prompt", "")
    if not prompt:
        raise HTTPException(status_code=422, detail="No prompt given")

    # A JSON null service means "Auto" (routed), like an absent one.
    service = (data.get("service") or "").strip()
    try:
        seconds = int(data.get("seconds") or 0)
    except (TypeError, ValueError):
        seconds = 0
    # Optional LoRA slots from the animate dialog (gateway video aliases).
    loras = []
    for _l in (data.get("loras") or []):
        if isinstance(_l, dict) and (_l.get("name") or "").strip() not in ("", "None"):
            try:
                _s = float(_l.get("strength", 1.0))
            except (TypeError, ValueError):
                _s = 1.0
            loras.append({"name": _l["name"].strip(), "strength": _s})

    if service:
        from app.core.lora_library import LoraNotAllowedError, assert_loras_allowed
        _picked = require_explicit_backend(service, media="video")
        try:
            assert_loras_allowed(_picked, loras)
        except LoraNotAllowedError as e:
            raise HTTPException(status_code=400, detail=str(e))

    from app.core.task_queue import get_task_queue
    _tq = get_task_queue()
    _track_id = _tq.track_start(
        "image_animate", "Instagram Bild animieren", agent_name=character_name,
        start_running=False)

    def _run_animate():
        _tq.track_activate(_track_id)
        try:
            from app.skills.animate import run_video_op
            from pathlib import Path as _Path

            stem = _Path(image_filename).stem
            video_name = f"{stem}.mp4"
            output_path = str(instagram_dir / video_name)

            # EXACTLY ONE queue entry, and it is not made here: animate_image
            # -> ImageService.generate_video submits onto the video backend's
            # own channel. Submitting here as well put that submission INSIDE a
            # GPU worker, and a nested submit onto a single-slot channel
            # deadlocks (CLAUDE.md). This call runs on its own daemon thread,
            # the tracked task above is what the queue panel shows — the same
            # shape app/skills/video_generation_skill.py has always used.
            # As a hub operation (docs/hub-job-resume.md) the video is still
            # collected and published after a restart of Anima.
            result = run_video_op(
                "video_instagram", f"video:instagram:{post_id}",
                {"source": str(image_path), "prompt": prompt, "service": service,
                 "loras": loras, "seconds": seconds or None, "character": character_name,
                 "post_id": post_id, "image_filename": image_filename,
                 "video_name": video_name, "output_path": output_path,
                 "fail_message": (f"Animation failed on '{service}' (no automatic fallback)"
                                  if service else
                                  "Animation failed — no backend of the video chain rendered")},
                label="Instagram Bild animieren", track_id=_track_id)
            _tq.track_finish(_track_id, error="" if result.get("ok")
                             else str(result.get("error") or "Animation failed"))
        except Exception as e:
            logger.error("Instagram animation failed: %s", e)
            _tq.track_finish(_track_id, error=str(e))

    import threading
    threading.Thread(target=_run_animate, daemon=True).start()
    return {"status": "started", "post_id": post_id, "track_id": _track_id}


@router.delete("/post/{post_id}/animation")
def delete_instagram_animation(post_id: str, request: Request) -> Dict[str, Any]:
    """Deletes only a post's animation (video), not the image or the post."""
    post = get_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post nicht gefunden")
    _require_post_owner_or_admin(request, post)
    instagram_dir = get_instagram_dir()
    video_name = (post.get("video_filename") or "").strip()
    if not video_name:
        from pathlib import Path as _Path
        video_name = _Path(post.get("image_filename", "")).stem + ".mp4"
    if ".." in video_name or "/" in video_name:
        raise HTTPException(status_code=400, detail="Ungueltiger Dateiname")
    video_path = instagram_dir / video_name
    if not video_path.exists() and not post.get("video_filename"):
        raise HTTPException(status_code=404, detail="Keine Animation vorhanden")
    if video_path.exists():
        video_path.unlink()
        from app.core.video_webm import remove_companion
        remove_companion(video_path)
        logger.info("Instagram-Animation geloescht: %s", video_name)

    # Remove video_filename from the post
    feed = load_feed()
    for p in feed:
        if p.get("id") == post_id:
            p.pop("video_filename", None)
            break
    save_feed(feed)

    # Scrub the animation's meta from the image (incl. its video routing).
    from app.models.character import ANIMATE_META_KEYS
    image_filename = post.get("image_filename", "")
    meta = load_image_meta(image_filename) or {}
    changed = False
    for key in ANIMATE_META_KEYS:
        if key in meta:
            del meta[key]
            changed = True
    if changed:
        save_image_meta(image_filename, meta)

    return {"status": "success", "deleted_video": video_name}


def _publish_instagram_video(op, video_file, route: Dict[str, Any],
                             duration_s: float = 0.0) -> Dict[str, Any]:
    """Put a finished post animation in place — the publish step of the
    ``video_instagram`` hub operation, after a fresh render or after a
    restart: the MP4 next to the image, ``video_filename`` on the post, the
    video's own backend/routing keys on the image meta."""
    from pathlib import Path as _Path
    inputs = op.inputs
    post_id = inputs["post_id"]
    target = _Path(inputs["output_path"])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(_Path(video_file).read_bytes())
    from app.core.video_webm import schedule_webm
    schedule_webm(target)
    feed = load_feed()
    for p in feed:
        if p.get("id") == post_id:
            p["video_filename"] = inputs["video_name"]
            break
    save_feed(feed)
    meta = load_image_meta(inputs["image_filename"]) or {}
    meta["animate_prompt"] = inputs.get("prompt", "")
    meta["animate_created_at"] = utc_now_iso()
    # The video's own backend/routing keys — the IMAGE's routing
    # fields stay untouched. An explicit pick writes no routing, and
    # a re-animation must not keep the marks of the previous video.
    meta["animate_backend"] = route.get("backend", "")
    meta["animate_routing"] = route.get("routing")
    meta["animate_fallback_from"] = route.get("fallback_from")
    save_image_meta(inputs["image_filename"], meta)
    return {"ok": True}


def _register_hub_kinds() -> None:
    from app.skills.animate import register_video_kind
    register_video_kind("video_instagram", _publish_instagram_video, "image_animate")


_register_hub_kinds()
