"""Synchronous item image generation and storage.

Renders item product images through the image-service facade and stores them
with rembg post-processing under the item's storage directory. The render call
is blocking and belongs on a background thread or queue task, never on the
event loop; ``MediaGenerationDisabled`` (and other generation errors) are
swallowed and return ``False`` unless ``raise_errors=True``.
"""
from __future__ import annotations

import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Tuple

from app.core import write_gate
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.models.inventory import get_item, get_item_image_path, replace_item_image, set_item_image_meta

logger = get_logger("item_images")


def _alpha_coverage_too_low(image_path: Path, threshold_pct: float = 5.0) -> bool:
    """True when fewer than threshold_pct pixels are visible (alpha > 32).

    Guard against rembg/u2net failing to recognize the subject and returning
    a fully transparent image.
    """
    try:
        from PIL import Image
        img = Image.open(image_path)
        if img.mode != "RGBA":
            return False  # No alpha channel to check.
        alpha = img.getchannel("A")
        total = alpha.size[0] * alpha.size[1]
        if total == 0:
            return True
        # Histogram: pixel count per alpha value (0..255).
        hist = alpha.histogram()
        visible = sum(hist[33:])  # alpha > 32 is visible.
        return (visible / total) * 100 < threshold_pct
    except Exception:
        return False


def _image_now(item_id: str) -> Tuple[str, str]:
    """The name and content of the item's image as it is now."""
    name = str((get_item(item_id) or {}).get("image") or "")
    path = get_item_image_path(item_id) if name else None
    return name, write_gate.fingerprint(path) if path else ""


def store_item_image(item_id: str, blob: bytes, meta: Dict[str, Any] | None = None,
                     changed: Callable[[], bool] = lambda: False) -> str:
    """Store a finished item render and make it the item's image, with its
    caption data ``meta``; returns the stored file name, '' when the item is
    gone or not writable.

    Runs after a render of minutes: the item is looked up FRESH before its
    directory is created, so a deleted item does not come back as an empty
    ``items/<id>/``. ``changed`` (``write_gate.watch``) says whether a sync
    brought another image meanwhile: that one stays, the render is dropped."""
    if not get_item(item_id):
        logger.warning("Item image [%s]: item deleted during the render — "
                       "result discarded", item_id)
        return ""
    image_name = f"{int(time.time())}.png"
    # rembg post-process: the green prompt background + u2net cut the subject
    # out reliably on a high-contrast backdrop. Sanity check on the alpha
    # coverage — when rembg removed the subject along with the background
    # (typical for non-person subjects), the original is kept.
    with tempfile.TemporaryDirectory(prefix="av-item-image-") as work:
        rendered = Path(work) / image_name
        rendered.write_bytes(blob)
        try:
            from app.models.character import postprocess_outfit_image
            processed = postprocess_outfit_image(rendered)
            if processed.exists() and _alpha_coverage_too_low(processed):
                logger.warning("Item image [%s]: rembg coverage too low — keeping "
                               "the original with the green background", item_id)
            elif processed.exists():
                image_name, blob = processed.name, processed.read_bytes()
        except Exception:
            pass
    # Switch to the new image and drop the one the item points at NOW (read
    # fresh under a lock — a second queued render may have replaced it).
    with write_gate.writing():
        item = get_item(item_id)
        if not item or changed():
            logger.warning("Item image [%s]: item gone or its image replaced by a sync — "
                           "render discarded", item_id)
            return ""
        if item.get("_shared"):
            from app.core.paths import get_shared_dir
            item_dir = get_shared_dir() / "items" / item_id
        else:
            item_dir = get_storage_dir() / "items" / item_id
        item_dir.mkdir(parents=True, exist_ok=True)
        (item_dir / image_name).write_bytes(blob)
        if not replace_item_image(item_id, image_name):
            logger.warning("Item image [%s]: item gone or not writable — "
                           "discarding %s", item_id, image_name)
            (item_dir / image_name).unlink(missing_ok=True)
            try:
                item_dir.rmdir()          # only when it is empty now
            except OSError:
                pass
            return ""
        if meta is not None:
            set_item_image_meta(item_id, meta)
        return image_name


def item_subject(item: Dict[str, Any], item_id: str) -> str:
    """The item's own subject: image_prompt > prompt_fragment > name. A green background + product-photo style gives
    rembg a high-contrast backdrop to cut the subject out cleanly. A shoe's picture is the source of its mesh
    (``footwear_source``), which wants ONE shoe: "worn leather shoes" drew a pair, one shoe in front of the other, and
    the empty-shoe edit kept both (Liv, 2026-12-14) — footwear without a written ``image_prompt`` asks for one shoe."""
    from app.core.garment_set import FOOTWEAR, garment_kind_of
    base = (item.get("image_prompt") or "").strip()
    written = bool(base)
    if not base:
        base = (item.get("prompt_fragment") or "").strip()
    if not base:
        base = (item.get("name") or item_id).strip()
    if not written and garment_kind_of(item) == FOOTWEAR:
        base = f"{base}, only one shoe, seen from the side"
    return f"{base}, isolated object on green background, product photography, sharp focus, realistic"


def _makes(item_id: str) -> Tuple[str, str]:
    """What a task that renders the picture of this item makes (``TaskQueue.is_making``)."""
    return "item image", str(item_id)


def start_task(item: Dict[str, Any], *, alone: bool = False) -> str:
    """Register the tracked task of one item picture. With ``alone`` "" while a
    picture of this item is being made already."""
    from app.core.task_queue import get_task_queue
    name = str(item.get("name") or item["id"])
    return get_task_queue().track_start("image_gen", f"Item image: {name}", agent_name=name,
                                        makes=_makes(item["id"]), alone=alone)


def _finish(task_id: str, error: str = "") -> None:
    """Close the task and push "generation" to the admins — AFTER the close, so that a tab which reads the queue on
    the push finds the outcome there."""
    from app.core import sync_topics
    if task_id:
        try:
            from app.core.task_queue import get_task_queue
            get_task_queue().track_finish(task_id, error=error)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Item image: track_finish %s failed: %s", task_id, exc)
    sync_topics.notify("generation", to=sync_topics.Admins())


def generate_item_image_sync(
    item_id: str,
    overrides: Dict[str, Any] | None = None, *,
    raise_errors: bool = False,
    track: bool = True,
    task_id: str = "") -> bool:
    """Synchronous item-image generation (for background threads).

    Without a ``backend`` override the render is the ``item`` occasion of the
    image routing (chain + re-run on the next entry after a failure); the
    item meta then carries ``routing`` (+ ``fallback_from``). A ``backend``
    override is an explicit pick: exactly that backend or nothing — False
    when it is not available (it used to fall back to the automatic pick).
    ``overrides`` comes from the Game-Admin generate-image dialog and may
    contain:
        - backend:         name/glob of an image backend (explicit pick)
        - model_override:  model name (overrides the backend default)
        - loras:           list of {name, strength} dicts
        - prompt:          full prompt (overrides the auto variant)
        - negative_prompt: negative prompt (overrides the backend default)

    The dialog's prompt and model belong to the backend the dialog showed:
    the explicit pick, or the chain's FIRST attempt. A re-run on another
    backend composes the item's own subject for that backend and drops the
    model name; dialog LoRAs not associated with that backend are dropped
    with a warning (on an explicit pick they refuse the render instead).

    ``raise_errors`` preserves generation exceptions for synchronous queue
    consumers: load must remain typed, and failures must not look successful.
    ``track`` registers a tracked ``image_gen`` task in the task queue unless
    the caller already runs inside a tracked queue task (e.g. Improvements),
    which then says that it makes this picture;
    ``task_id`` is one the caller has started with :func:`start_task`.
    """
    from app.imagegen import magic_prompt as _magic
    # The dialog's Magic Prompt checkbox (off by default there); absent = the routing entry decides.
    with _magic.override(_magic.parse_override((overrides or {}).get("magic_prompt"))):
        return _generate_item_image(item_id, overrides, raise_errors=raise_errors, track=track, task_id=task_id)


def _generate_item_image(item_id: str, overrides: Dict[str, Any] | None, *,
                         raise_errors: bool, track: bool, task_id: str) -> bool:
    """The body of ``generate_item_image_sync``."""
    overrides = overrides or {}
    item = get_item(item_id)
    if not item:
        _finish(task_id, "the item is gone")
        return False

    if track and not task_id:
        try:
            task_id = start_task({**item, "id": item_id})
        except Exception as exc:  # noqa: BLE001
            logger.debug("Item image [%s]: track_start failed: %s", item_id, exc)
            task_id = ""
    elif not track:
        from app.core.task_queue import current_task_id, get_task_queue
        if current_task_id():
            try:
                get_task_queue().now_making(current_task_id(), _makes(item_id))
            except sqlite3.Error as exc:        # only a note for the page "Own media": the render goes on without it
                logger.warning("Item image [%s]: the task does not say what it makes: %s", item_id, exc)

    ok = False
    track_error = ""
    try:
        changed = write_gate.watch(lambda: _image_now(item_id))
        own_subject = item_subject(item, item_id)
        # A custom prompt from the dialog is LITERAL (settings_applied
        # equivalent): the style is already in it, so the composer stays out.
        custom_prompt = (overrides.get("prompt") or "").strip()
        negative_override = (overrides.get("negative_prompt") or "").strip()

        # Backend selection goes through the image-service façade — the LAST
        # holdout that fished the skill out of the skill manager broke when the
        # take_photo plugin took over SKILL_ID "image_generation" without the
        # old class API (world_ops has used get_image_service() all along).
        from app.imagegen.service import get_image_service
        from app.imagegen.routing import route_meta, run_routed
        from app.core.lora_library import LoraNotAllowedError
        img_service = get_image_service()

        # An explicit dialog pick renders there or nowhere; no pick = the "item"
        # occasion of the image routing.
        backend = None
        backend_name = (overrides.get("backend") or "").strip()
        if backend_name:
            backend = img_service._wait_for_explicit_backend(backend_name)
            if not backend:
                track_error = f"backend '{backend_name}' is not available"
                logger.warning("Item image [%s]: backend '%s' is not available — "
                               "no automatic fallback", item_id, backend_name)
                return False
        explicit = backend is not None
        _attempt = {"n": 0}

        def _render(b):
            """Everything backend-dependent, built FOR ``b`` — the routing calls
            it again with the next backend after a failure."""
            first = _attempt["n"] == 0
            _attempt["n"] += 1
            from app.core import config as _cfg
            _ucp = _cfg.resolve_use_case_style(
                "item", getattr(b, "image_family", "") or "",
                backend_model=getattr(b, "model", "") or "")
            compose_meta: Dict[str, Any] = {}
            if custom_prompt and (explicit or first):
                p = custom_prompt
                n = negative_override or _ucp.get("prompt_negative", "")
            else:
                from app.core.prompt_compose import compose as _compose
                composed = _compose(use_case="item", subject=own_subject, backend=b)
                p = composed.prompt
                # A dialog negative next to a dialog prompt belongs to that
                # prompt; alone it is the user's wish for any backend.
                n = (negative_override if not custom_prompt else "") or composed.negative
                compose_meta = composed.meta
                for _w in composed.warnings:
                    logger.info("Prompt composer (item): %s", _w)
            # Items are generated at the backend's default resolution. The later
            # downscale pipeline shrinks the result to ui.downscale_item_max_dim.
            params: Dict[str, Any] = {"image_use_case": "item"}
            # A dialog's model name belongs to the backend it was picked for
            # (backends read params["model"]).
            _model_val = (overrides.get("model_override") or "").strip()
            if _model_val and (explicit or first):
                params["model"] = _model_val
            # LoRA overrides: list of {name|file, strength} dicts from the dialog.
            _loras = overrides.get("loras")
            if isinstance(_loras, list) and _loras:
                clean = []
                for l in _loras:
                    if isinstance(l, dict):
                        _f = (l.get("name") or l.get("file") or "").strip()
                        if _f:
                            clean.append({"name": _f, "strength": float(l.get("strength") or 1.0)})
                if clean and explicit:
                    # The hard gate of an explicit pick: a LoRA the library does
                    # not associate with this backend refuses the render.
                    from app.core.lora_library import assert_loras_allowed
                    assert_loras_allowed(b, clean)
                elif clean:
                    # A routed render may land on a backend the dialog did not
                    # scope for: foreign entries are dropped, with one warning.
                    from app.core.lora_library import (filter_allowed_loras,
                                                       warn_dropped_loras)
                    clean, dropped = filter_allowed_loras(b, clean)
                    if dropped:
                        warn_dropped_loras(b.name, dropped, "")
                if clean:
                    params["lora_inputs"] = clean
            _log_meta = {"agent_name": item.get("name", item_id),
                         "original_prompt": p, "auto_enhance": False,
                         "compose": compose_meta or {"use_case": "item", "settings_applied": True}}

            def _op(bb):
                # EVERY backend goes through the backend's GPU channel — two
                # generations must never run in parallel on one backend.
                return img_service.run_on_backend_channel(
                    bb, lambda: bb.generate(p, n, params, log_meta=_log_meta),
                    task_type="item_image", agent_name=item.get("name", item_id),
                    label=f"Item: {item.get('name', item_id)}")
            return img_service.run_on_backend(b, op=_op)

        try:
            if explicit:
                (images, backend), route = _render(backend), None
            else:
                (images, backend), route = run_routed("item", _render,
                                                      pool=img_service.pool)
        except LoraNotAllowedError as e:
            track_error = str(e) or type(e).__name__
            logger.warning("Item image [%s]: %s", item_id, e)
            return False
        except Exception as e:
            track_error = str(e) or type(e).__name__
            logger.error("Item image [%s] failed: %s", item_id, e)
            if raise_errors:
                raise
            return False

        if not images:
            return False
        # Caption data (backend + model) — like the location galleries, shown in
        # the Game-Admin as the caption under the item image — plus the routing
        # marks of a routed render.
        _model_used = (getattr(backend, 'last_used_checkpoint', '')
                       or getattr(backend, 'model', '')
                       or getattr(backend, 'checkpoint', '') or '')
        image_name = store_item_image(item_id, images[0], {
            "backend": backend.name,
            "backend_type": backend.api_type,
            "model": _model_used,
            **route_meta(route),
        }, changed)
        if not image_name:
            return False
        logger.info("Item image [%s] generated: %s", item_id, image_name)
        ok = True
        return True
    except BaseException as exc:
        if not track_error:
            track_error = str(exc) or type(exc).__name__
        raise
    finally:
        _finish(task_id, "" if ok else (track_error or "no image produced"))
