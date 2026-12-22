"""The picture body as slider values: a starting point for the sliders, nearer to the character than an average body.

The unrigged mesh of the character's picture body is fitted onto the body template (``template_fit.api.fit_body``) and the
sliders are solved for the result (``template_fit.shape_solve``); the skin tone is read off the body's front view. All of
it runs in a refit worker on the CPU, no hub job. It is an approximation: the sliders span far fewer shapes than a mesh.

A run changes nothing: its values wait in this process (``state``) until the tab puts them into its draft, and only Save
stores them. Gender and age come from the profile.
"""
from __future__ import annotations

from pathlib import Path
import threading
import time
from typing import Any, Dict, Optional, Tuple
import uuid

from app.core import body_shape
from app.core.log import get_logger
from app.core.template_fit import skin as skin_mod

logger = get_logger("body_from_picture")

NO_BODY = "There is no body from the picture yet — switch to Picture and build the base model first"
RUNNING = "The picture body is being converted already"
TRACK_TYPE = "cpu_refit"

_lock = threading.Lock()
#: character -> its last run: {id, running, error, result}
_runs: Dict[str, Dict[str, Any]] = {}


def picture_body(character_name: str) -> Optional[Tuple[str, Path]]:
    """(signature, unrigged mesh) of the stored picture body, whichever way is active."""
    from app.core import base_body, model3d
    with body_shape.forced(body_shape.PICTURE):
        signature = base_body.base_signature(character_name)
        path = model3d.find_model3d(character_name, signature) if signature else None
        if path is None or model3d.is_slider_body(path):
            return None
        source = path.parent / "unrigged" / f"{path.stem}.glb"
        return (signature, source) if source.is_file() else None


def state(character_name: str) -> Dict[str, Any]:
    with _lock:
        run = _runs.get(character_name)
        return dict(run) if run else {"id": "", "running": False, "error": "", "result": None}


def start(character_name: str) -> Dict[str, Any]:
    """Start the conversion in the background. ValueError when the character may not have a slider body, LookupError
    without a picture body, RuntimeError while one runs."""
    from app.models.character import get_character_profile
    profile = get_character_profile(character_name) or {}
    if body_shape.refusal(profile):
        raise ValueError(body_shape.refusal(profile))
    body = picture_body(character_name)
    if body is None:
        raise LookupError(NO_BODY)
    run = {"id": uuid.uuid4().hex[:12], "running": True, "error": "", "result": None}
    with _lock:
        if (_runs.get(character_name) or {}).get("running"):
            raise RuntimeError(RUNNING)
        _runs[character_name] = run
    threading.Thread(target=_work, args=(character_name, run["id"], profile, *body), daemon=True,
                     name=f"body-from-picture-{character_name}").start()
    return dict(run)


def _work(character_name: str, run_id: str, profile: Dict[str, Any], signature: str, mesh: Path) -> None:
    from app.core.task_queue import get_task_queue
    queue, task_id, error, result = None, "", "", None
    try:
        try:
            queue = get_task_queue()
            task_id = queue.track_start(TRACK_TYPE, f"Sliders from the picture body: {character_name}",
                                        agent_name=character_name, provider="CPU", queue_name="cpu")
        except Exception as e:  # noqa: BLE001 — the display row is no reason to lose the run
            logger.warning("No display row for %s: %s", character_name, e)
        result = convert(character_name, profile, signature, mesh)
    except Exception as e:  # noqa: BLE001 — reported to the tab
        logger.exception("Sliders from the picture body of %s failed", character_name)
        error = str(e) or type(e).__name__
    finally:
        with _lock:
            _runs[character_name] = {"id": run_id, "running": False, "error": error, "result": result}
        if queue is not None and task_id:
            queue.track_finish(task_id, error=error)


def convert(character_name: str, profile: Dict[str, Any], signature: str, mesh: Path) -> Dict[str, Any]:
    """``{phenotypes, details, skin, accuracy}`` for the mesh. Blocking."""
    from app.core import body_from_text, garment_hair, refit_pool
    from app.core.paths import get_body_templates_dirs
    t0 = time.monotonic()
    begin = body_shape.start_values(profile)["phenotypes"]
    with body_shape.forced(body_shape.PICTURE):
        hair = bool(garment_hair.body_hair_text(character_name, profile))   # the picture body's mesh wears it
    dirs = get_body_templates_dirs()
    solved = refit_pool.run(_job, str(mesh), body_shape.height_cm(profile) / 100.0, begin["gender"], begin["age"],
                            body_shape.template_id(profile), str(dirs[1]) if len(dirs) > 1 else "", hair)
    logger.info("Sliders from the picture body of %s: %s in %.0f s (%d steps)", character_name, solved["accuracy"],
                time.monotonic() - t0, solved["steps"])
    # eyes and brows as chosen before, else as the profile describes them
    looks = {} if body_shape.stored(profile).get("skin") else body_from_text.describe(profile)["skin"]
    return {"phenotypes": solved["phenotypes"], "details": solved["details"], "accuracy": solved["accuracy"],
            "skin": {**body_shape.skin(profile), **looks, **_skin_of(character_name, signature)}}


def _job(mesh: str, height_m: float, gender: float, age: float, template_id: str, instance_templates: str, hair: bool) -> Dict[str, Any]:
    import os

    from app.core import refit_pool
    from app.core.template_fit.api import fit_body
    from app.core.template_fit.shape_solve import solve_sliders
    if refit_pool._IN_WORKER and instance_templates:
        os.environ["BODY_TEMPLATES_DIR"] = instance_templates
    return solve_sliders(fit_body(Path(mesh), height_m, template_id).vertices_rest, height_m, gender, age, template_id,
                         hair=hair)


def _skin_of(character_name: str, signature: str) -> Dict[str, float]:
    """Tone and warmth nearest to the skin in the body's front view; {} when it shows none."""
    from PIL import Image

    from app.core.base_body import _kind
    from app.core.model_refs import find_ref_image
    picture = find_ref_image(character_name, _kind("front"), signature)
    if picture is None:
        return {}
    try:
        with Image.open(picture) as image:
            image.thumbnail((512, 512))
            return skin_mod.nearest(image.convert("RGBA"))
    except OSError as e:
        logger.warning("The front view of %s is not readable: %s", character_name, e)
        return {}
