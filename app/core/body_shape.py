"""The body from sliders of one character: ``profile["body_shape"]``, the second way to a base body.

A base body comes from the picture (reference image, four views, mesh, rig) or from sliders
(``template_fit.shape_body``: local, no hub job). The choice is per character::

    body_shape = {source: "picture" | "sliders", template_id, phenotypes: {key: 0..1}, details: {key: -1..1}}

No key means the picture. The slider values stay stored while the source is the picture, so switching back finds them
again. The height is the profile's own ``height``, never a value here.

A slider body has its own base signature (``identity``: the values and the height, not the profile picture and not the
prompts), so every change of a value or of the height makes the base model step due, and switching the source back
finds the other body's stored model. It has no views; until they exist nothing is dressed on it
(``figure_build.plan`` ends after the base steps).

Both bodies stay stored: the collector judges a character's files as on the picture way (``picture_way``) and keeps the
slider body beside them (``stored_identity``), so trying the sliders never costs the picture's hub jobs again.

**Adults only:** the age slider starts at a young adult, and a character has the slider way only with a profile age of 18
or more — no age, or a text without one, is a refusal too (``refusal``, asked on save, preview and build). A character
whose age is lowered afterwards is back on the picture way at once (``uses_sliders``), its slider body is not shown.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
from pathlib import Path
import re
import tempfile
from typing import Any, Dict, Iterator, Optional

from app.core.log import get_logger
from app.core.template_fit import shape_body

logger = get_logger("body_shape")

PROFILE_KEY = "body_shape"
PICTURE, SLIDERS = "picture", "sliders"
#: Part of the identity: raise it when the same values give another body.
VERSION = 1
#: What the model's sidecar and the tab name as its maker.
BACKEND = "Body sliders"
#: The one step of a slider body in the plans (local, no hub job).
STEP = "body from sliders"
#: sRGB of the plain body (stage 1: one colour, the skin comes later).
PLAIN_COLOUR = (0.72, 0.56, 0.47)
DEFAULT_HEIGHT_CM = 170

UNDER_AGE = "Bodies from sliders are for adult characters only (the profile age is under 18)"
NO_AGE = "Bodies from sliders are for adult characters only — set the age in the profile as a number (18 or more) first"
NO_VIEWS = "This body comes from the sliders — it has no views to render. Switch \"Body from\" to Picture for them"


def stored(profile: Dict[str, Any]) -> Dict[str, Any]:
    value = (profile or {}).get(PROFILE_KEY)
    return value if isinstance(value, dict) else {}


_as_picture: ContextVar[bool] = ContextVar("body_shape_picture_way", default=False)


@contextmanager
def picture_way() -> Iterator[None]:
    """Inside, every character reads as on the picture way — for the collector's judgement (module docstring)."""
    token = _as_picture.set(True)
    try:
        yield
    finally:
        _as_picture.reset(token)


def view_key() -> bool:
    """Part of every memo key whose value depends on ``uses_sliders``."""
    return _as_picture.get()


def uses_sliders(profile: Dict[str, Any]) -> bool:
    return not _as_picture.get() and stored(profile).get("source") == SLIDERS and not refusal(profile)


def _years(profile: Dict[str, Any]) -> Optional[float]:
    """The profile's age; of a text the LOWEST number in it ("16-17" -> 16), None without a number."""
    raw = (profile or {}).get("age")
    if isinstance(raw, bool) or raw is None:
        return None
    text = str(raw).strip().replace(",", ".")
    try:
        years = float(text)
    except ValueError:
        numbers = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]
        return min(numbers) if numbers else None
    return years if years == years else None   # NaN is no age


def refusal(profile: Dict[str, Any]) -> str:
    """Why this character may not have a slider body, "" when it may."""
    years = _years(profile)
    return NO_AGE if years is None else UNDER_AGE if years < shape_body.ADULT_YEARS else ""


def height_cm(profile: Dict[str, Any]) -> int:
    from app.core.height import height_cm as profile_height
    return int(profile_height(profile) or DEFAULT_HEIGHT_CM)


def start_values(profile: Dict[str, Any]) -> Dict[str, Dict[str, float]]:
    """The sliders before anything is saved: gender and age of the profile, the rest at its default."""
    phenotypes, details = shape_body.clean_values(None, None)
    gender = str((profile or {}).get("gender") or "").strip().lower()
    phenotypes["gender"] = {"female": 1.0, "male": 0.0}.get(gender, 0.5)
    years = _years(profile)
    if years is not None:
        phenotypes["age"] = shape_body.age_value(years)
    return {"phenotypes": phenotypes, "details": details}


def values(profile: Dict[str, Any]) -> Dict[str, Dict[str, float]]:
    """The saved slider values, else ``start_values``."""
    saved = stored(profile)
    if "phenotypes" not in saved:
        return start_values(profile)
    try:
        phenotypes, details = shape_body.clean_values(saved.get("phenotypes"), saved.get("details"))
    except shape_body.ShapeValueError as e:
        # Saved by another version of the catalogue: a poll must not fail on it, the tab shows the start values.
        logger.warning("Saved body values are not readable (%s) — the start values count", e)
        return start_values(profile)
    return {"phenotypes": phenotypes, "details": details}


def template_id(profile: Dict[str, Any]) -> str:
    return str(stored(profile).get("template_id") or shape_body.DEFAULT_TEMPLATE)


def info(profile: Dict[str, Any]) -> Dict[str, Any]:
    """What the tab needs: the choice, the values, the catalogue of sliders, the height and a refusal."""
    return {"source": SLIDERS if uses_sliders(profile) else PICTURE, "saved": "phenotypes" in stored(profile),
            **values(profile), "start": start_values(profile), "height_cm": height_cm(profile),
            "height_known": bool((profile or {}).get("height")),
            "refused": refusal(profile), **shape_body.catalog()}


def save(character_name: str, source: str, phenotypes: Any = None, details: Any = None) -> Dict[str, Any]:
    """Store the choice and, when given, the values; starts nothing. ``ValueError`` with the reason when refused."""
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    if source not in (PICTURE, SLIDERS):
        raise ValueError(f"Unknown body source: {source!r}")
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        if source == SLIDERS and refusal(profile):
            raise ValueError(refusal(profile))
        entry = {**stored(profile), "source": source}
        if phenotypes is not None or details is not None:
            clean, clean_details = shape_body.clean_values(phenotypes, details)
            entry.update(phenotypes=clean, details=clean_details)
        elif source == SLIDERS and "phenotypes" not in entry:
            entry.update(start_values(profile))
        entry.setdefault("template_id", shape_body.DEFAULT_TEMPLATE)
        profile[PROFILE_KEY] = entry
        if not save_character_profile(character_name, profile):
            raise RuntimeError("The profile could not be saved")
    return info(profile)


def identity(profile: Dict[str, Any]) -> str:
    """``"base" + 8 hex`` of the slider body — the form of ``base_body.base_identity``, which hands over to it."""
    payload = {"shape_version": VERSION, "template": template_id(profile), "height_cm": height_cm(profile),
               **values(profile)}
    digest = hashlib.md5(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return "base" + digest[:8]


def stored_identity(profile: Dict[str, Any]) -> str:
    """The identity of the character's saved slider body, whichever way is active; "" without one it may have."""
    return identity(profile) if "phenotypes" in stored(profile) and not refusal(profile) else ""


def model_outdated(meta: Dict[str, Any]) -> str:
    """Why a stored slider body (its sidecar ``meta``) is outdated, "" while it is current: the values are in its
    signature, so only a newer body template can outdate it."""
    from app.core.body_templates import get_template
    template = get_template(str(meta.get("template_id") or ""))
    if template is not None and template.version != meta.get("template_version"):
        return f"built with body template {meta.get('template_version')}, current is {template.version}"
    return ""


def build(character_name: str, signature: str, *, force: bool = False) -> Dict[str, Any]:
    """Build and store the slider body of ``signature``: shape and T-pose in a refit worker, export in Blender, then
    the local steps every base model gets. Blocking (seconds); no hub job. ``{ok, path | error}``."""
    from app.core import model3d
    from app.core.body_templates import get_template
    from app.core.template_fit.bake import bake_body
    from app.models.character import get_character_profile
    profile = get_character_profile(character_name) or {}
    if refusal(profile):
        return {"ok": False, "error": refusal(profile)}
    path = model3d.find_model3d(character_name, signature)
    if path is not None and not force:
        return {"ok": True, "path": str(path), "filename": path.name, "cached": True}
    if identity(profile) != signature:
        return {"ok": False, "error": "The body values changed meanwhile — run it again"}
    current, height_m = values(profile), height_cm(profile) / 100.0
    fit = shape_body.shape_body_pooled(height_m, current["phenotypes"], current["details"], template_id(profile))
    crossings = fit.metrics["self_intersections"]["si_tris_rest"]
    if crossings:
        logger.warning("Slider body %s: %d self-intersecting triangles in the T-pose", character_name, crossings)
    template = get_template(fit.template_id)
    record = {"version": VERSION, "height_cm": height_cm(profile), **current}
    metrics = {"template_id": fit.template_id, "template_version": template.version, "topology_id": fit.topology_id,
               "height_m": round(height_m, 4), **{k: fit.metrics[k] for k in (
                   "self_intersections", "volumes_liters", "finger_axis_dev_deg", "timing_s", "compute") if k in fit.metrics}}
    with tempfile.TemporaryDirectory(prefix="av-body-shape-") as tmp:
        glb = Path(tmp) / "body.glb"
        bake_body(None, fit, glb, plain_colour=PLAIN_COLOUR)
        return model3d.store_slider_body(character_name, signature=signature, blob=glb.read_bytes(), record=record,
                                         metrics=metrics, backend=BACKEND)


def preview_bytes(profile: Dict[str, Any], phenotypes: Any, details: Any) -> bytes:
    """The draft's surface as little-endian float32 xyz (metres, y up, facing +z) for ``face_bytes``' triangles."""
    if refusal(profile):
        raise ValueError(refusal(profile))
    clean, clean_details = shape_body.clean_values(phenotypes, details)
    return shape_body.preview(template_id(profile)).positions(clean, clean_details, height_cm(profile) / 100.0) \
        .astype("<f4").tobytes()


def face_bytes(profile: Dict[str, Any]) -> bytes:
    """The preview's triangles as little-endian uint16 vertex numbers."""
    return shape_body.preview(template_id(profile)).tris.astype("<u2").tobytes()
