"""The picture body as slider values: a starting point for the sliders, nearer to the character than an average body.

The unrigged mesh of the character's picture body is fitted onto the body template (``template_fit.api.fit_body``) and
the sliders are solved for the result (``template_fit.shape_solve``). The tab takes ONE group of them at a time, all others
stay where the draft has them; fit and solution are remembered, so only the first group takes its time; the skin tone is read off the body's front view. The head of the same fit can be taken as it is, shape
and texture (``template_fit.head``). All of it runs locally, no hub job. The sliders are an approximation: they span far
fewer shapes than a mesh.

A run changes nothing about the character: its values wait in this process (``state``) until the tab puts them into its
draft, and only Save stores them; a head is a file nobody uses before that. Gender and age are never taken.
"""
from __future__ import annotations

from pathlib import Path
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple
import uuid

from app.core import body_shape
from app.core.log import get_logger
from app.core.template_fit import shape_body, skin as skin_mod

from app.core.variant_gate import needs_active

logger = get_logger("body_from_picture")

NO_BODY = "There is no body from the picture yet — switch to Picture and build the base model first"
RUNNING = "The picture body is being converted already"
TRACK_TYPE = "cpu_refit"
#: The parts beside the slider groups.
SKIN, OWN_HEAD, OWN_TEXTURE = "skin", "own_head", "own_texture"
#: The groups that shape the face: "Head" and the picture's own head bring all of them, the finer ones only their own.
WHOLE_HEAD = ("head", "eyes", "nose", "mouth")
NO_SKIN = "The front view of the picture body shows no skin to read"
#: Fits and solutions kept in memory (two per body).
MADE_KEPT = 4

_lock = threading.Lock()
#: character -> its last run: {id, running, error, result}
_runs: Dict[str, Dict[str, Any]] = {}
_made: Dict[Tuple[Any, ...], Any] = {}


def picture_body(character_name: str) -> Optional[Tuple[str, Path]]:
    """(signature, unrigged mesh) of the stored picture body, whichever way is active."""
    from app.core import base_body, model3d
    with body_shape.forced(body_shape.PICTURE):
        signature = base_body.base_signature(character_name)
        path = model3d.find_model3d(character_name, signature) if signature else None
        if path is None or model3d.is_slider_body(path):
            return None
        # the mesh with the face from the photo, when there is one
        sources = (path.parent / folder / f"{path.stem}.glb" for folder in ("facefix", "unrigged"))
        source = next((s for s in sources if s.is_file()), None)
        return (signature, source) if source is not None else None


def state(character_name: str) -> Dict[str, Any]:
    with _lock:
        run = _runs.get(character_name)
        return dict(run) if run else {"id": "", "part": "", "running": False, "error": "", "result": None}


@needs_active
def start(character_name: str, part: str, gender: Optional[float] = None, age: Optional[float] = None) -> Dict[str, Any]:
    """Start a conversion in the background. ``part``: a slider group (``shape_body.GROUPS``), ``SKIN`` = the skin tone,
    ``OWN_HEAD`` = the picture body's head itself, ``OWN_TEXTURE`` = its texture alone (no slider moves). ``gender`` / ``age``: where the draft's sliders stand (None = the profile's);
    the others are solved around them. ValueError for an unknown part, a value out of range or a character that may not have a slider
    body, LookupError without a picture body, RuntimeError while one runs."""
    from app.models.character import get_character_profile
    if part not in (SKIN, OWN_HEAD, OWN_TEXTURE, *(g for g, _label in shape_body.GROUPS)):
        raise ValueError(f"Unknown part: {part!r}")
    profile = get_character_profile(character_name) or {}
    if body_shape.refusal(profile):
        raise ValueError(body_shape.refusal(profile))
    begin = body_shape.start_values(profile)["phenotypes"]
    given = {k: v for k, v in (("gender", gender), ("age", age)) if v is not None}
    shape_body.clean_values(given, {})
    begin = {"gender": begin["gender"], "age": begin["age"], **given}
    body = picture_body(character_name)
    if body is None:
        raise LookupError(NO_BODY)
    run = {"id": uuid.uuid4().hex[:12], "part": part, "running": True, "error": "", "result": None}
    with _lock:
        if (_runs.get(character_name) or {}).get("running"):
            raise RuntimeError(RUNNING)
        _runs[character_name] = run
    threading.Thread(target=_work, args=(character_name, run["id"], profile, *body, part, begin), daemon=True,
                     name=f"body-from-picture-{character_name}").start()
    return dict(run)


def _work(character_name: str, run_id: str, profile: Dict[str, Any], signature: str, mesh: Path, part: str,
          begin: Dict[str, float]) -> None:
    from app.core.task_queue import get_task_queue
    queue, task_id, error, result = None, "", "", None
    try:
        try:
            queue = get_task_queue()
            task_id = queue.track_start(TRACK_TYPE, f"From the picture body ({part}): {character_name}",
                                        agent_name=character_name, provider="CPU", queue_name="cpu")
        except Exception as e:  # noqa: BLE001 — the display row is no reason to lose the run
            logger.warning("No display row for %s: %s", character_name, e)
        result = convert(character_name, profile, signature, mesh, part, begin)
    except Exception as e:  # noqa: BLE001 — reported to the tab
        logger.exception("%s from the picture body of %s failed", part, character_name)
        error = str(e) or type(e).__name__
    finally:
        with _lock:
            _runs[character_name] = {"id": run_id, "part": part, "running": False, "error": error, "result": result}
        if queue is not None and task_id:
            queue.track_finish(task_id, error=error)


def convert(character_name: str, profile: Dict[str, Any], signature: str, mesh: Path, part: str,
            begin: Dict[str, float]) -> Dict[str, Any]:
    """What ``part`` takes from the mesh, solved around the gender and age of ``begin``, blocking: ``{skin}`` (tone and warmth) or ``{phenotypes, details}``
    with every slider of the group ("Head" = the whole face, ``WHOLE_HEAD``), with ``head`` for the picture's own head — and ``skin`` (eye and brow colour as the profile describes them) for the eyes while no
    skin was saved."""
    from app.core import body_from_text, garment_hair, refit_pool
    from app.core.template_fit.shape_solve import FIXED
    if part == SKIN:
        found = _skin_of(character_name, signature)
        if not found:
            raise ValueError(NO_SKIN)
        return {"skin": found}
    t0 = time.monotonic()
    with body_shape.forced(body_shape.PICTURE):
        hair = garment_hair.body_hair_text(character_name, profile)   # the picture body's mesh wears it
    height_m, template_id = body_shape.height_cm(profile) / 100.0, body_shape.template_id(profile)
    key: Tuple[Any, ...] = (str(mesh), mesh.stat().st_mtime_ns, mesh.stat().st_size, height_m, template_id)
    fit = _kept(key, lambda: refit_pool.run(_fit_job, str(mesh), height_m, template_id, _templates()))
    if part == OWN_TEXTURE:
        return {"head": _head(character_name, profile, mesh, fit, hair, texture_only=True)}
    # All sliders are always found together and only the group's own are handed over: a group solved alone would also make
    # up for what the others miss (measured: weight 0.19 instead of 0.57, limb lengths 19 mm off instead of 4).
    solved = _kept((*key, begin["gender"], begin["age"], bool(hair)), lambda: refit_pool.run(
        _solve_job, fit.vertices_rest, height_m, begin["gender"], begin["age"], template_id, _templates(), bool(hair)))
    logger.info("%s from the picture body of %s: %s in %.0f s", part, character_name, solved["accuracy"],
                time.monotonic() - t0)
    out: Dict[str, Any] = {"phenotypes": {}, "details": {}}
    groups = WHOLE_HEAD if part in ("head", OWN_HEAD) else (part,)
    if part == OWN_HEAD:
        out["head"] = _head(character_name, profile, mesh, fit, hair)
    for s in shape_body.SLIDERS:
        if s.group in groups and s.key not in FIXED:
            kind = "phenotypes" if s.kind == shape_body.PHENOTYPE else "details"
            out[kind][s.key] = solved[kind].get(s.key, s.default)
    if "eyes" in groups and not body_shape.stored(profile).get("skin"):
        told = body_from_text.describe(profile)["skin"]
        out["skin"] = {k: told[k] for k in ("eyes", "brows") if k in told}
    return out


def _templates() -> str:
    """The instance's template folder, for the workers."""
    from app.core.paths import get_body_templates_dirs
    dirs = get_body_templates_dirs()
    return str(dirs[1]) if len(dirs) > 1 else ""


def _kept(key: Tuple[Any, ...], make: Callable[[], Any]) -> Any:
    """``make()``, remembered for the last bodies: the next group of the same body is there at once."""
    with _lock:
        if key in _made:
            return _made[key]
    made = make()
    with _lock:
        _made[key] = made
        while len(_made) > MADE_KEPT:
            _made.pop(next(iter(_made)))
    return made


def _head(character_name: str, profile: Dict[str, Any], mesh: Path, fit: Any, hair: str,
          texture_only: bool = False) -> Dict[str, Any]:
    """The picture body's head as a stored file (``template_fit.head``): its texture is baked onto the template first."""
    import tempfile

    from app.core import refit_pool
    from app.core.template_fit import head as head_mod
    from app.core.template_fit.bake import bake_body
    with tempfile.TemporaryDirectory(prefix="av-body-head-") as tmp:
        baked = Path(tmp) / "baked.glb"
        bake_body(mesh, fit, baked, atlas=True)
        blob = refit_pool.run(head_mod.make_job, fit, str(baked), hair, _templates())
    return body_shape.store_head(character_name, blob, keep=(body_shape.head(profile) or {}).get("id", ""),
                                 texture_only=texture_only)


def _in_worker(instance_templates: str) -> None:
    import os

    from app.core import refit_pool
    if refit_pool._IN_WORKER and instance_templates:
        os.environ["BODY_TEMPLATES_DIR"] = instance_templates


def _fit_job(mesh: str, height_m: float, template_id: str, instance_templates: str) -> Any:
    from app.core.template_fit.api import fit_body
    _in_worker(instance_templates)
    return fit_body(Path(mesh), height_m, template_id)


def _solve_job(target: Any, height_m: float, gender: float, age: float, template_id: str, instance_templates: str,
               hair: bool) -> Dict[str, Any]:
    from app.core.template_fit.shape_solve import solve_sliders
    _in_worker(instance_templates)
    return solve_sliders(target, height_m, gender, age, template_id, hair=hair)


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
