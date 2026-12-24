"""The body from sliders of one character: ``profile["body_shape"]``, the second way to a base body.

A base body comes from the picture (reference image, four views, mesh, rig) or from sliders
(``template_fit.shape_body``: local, no hub job). The choice is per character::

    body_shape = {source: "picture" | "sliders", template_id, phenotypes: {key: 0..1}, details: {key: -1..1},
                  skin: {tone, warmth, eyes, brows, face?}, head: {id, colour, hair, texture_only? | shape_only?}}

``head`` (left out = the sliders' own head) is the head of the character's picture body, shape and texture
(``template_fit.head``, made by ``body_from_picture``, file ``<character>/body_heads/<id>.npz``): the sliders of the head and the
face and the skin colours then count for nothing, the body takes the colour of the head's neck. With ``texture_only`` the
sliders keep shaping the head and only the picture's texture lies on it, but for the eyes, which stay painted.

No key means the picture. The slider values stay stored while the source is the picture, so switching back finds them
again. The height is the profile's own ``height``, never a value here.

A slider body has its own base signature (``identity``: the values, the skin and the height, not the profile picture and
not the prompts), so every change of a value or of the height makes the base model step due, and switching the source
back finds the other body's stored model.

The build leaves everything a picture body has: the rigged model, the same body unrigged in the A-pose, and its four
views (``model_refs/tpose[_<view>]_<bsig>.png``) — pictures taken of the finished body instead of the body being made from
pictures. Clothing is therefore built on it by the same steps. The views are never rendered on their own
(``NO_VIEWS``), and the unrigged body is no rigger's input (``model3d.is_slider_body``: no re-rig, no face retexture).

Both ways stay stored: the collector judges a character's files on the picture way AND on the slider way (``forced``) and
keeps what either needs, so trying the sliders never costs the picture's hub jobs again, nor the other way round.

**Adults only:** the age slider starts at a young adult, and a character has the slider way only with a profile age of 18
or more — no age, or a text without one, is a refusal too (``refusal``, asked on save, preview and build). A character
whose age is lowered afterwards is back on the picture way at once (``uses_sliders``), its slider body is not shown.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import functools
import hashlib
import io
import json
from pathlib import Path
import re
import tempfile
import time
from typing import Any, Dict, Iterator, Optional, Tuple

import numpy as np

from app.core import body_presets
from app.core.log import get_logger
from app.core.template_fit import shape_body, skin as skin_mod

logger = get_logger("body_shape")

PROFILE_KEY = "body_shape"
PICTURE, SLIDERS = "picture", "sliders"
#: Part of the identity: raise it when the same values give another body.
VERSION = 6
#: What the model's sidecar and the tab name as its maker.
BACKEND = "Body sliders"
#: The one step of a slider body in the plans (local, no hub job).
STEP = "body from sliders"
DEFAULT_HEIGHT_CM = 170

UNDER_AGE = "Bodies from sliders are for adult characters only (the profile age is under 18)"
NO_AGE = "Bodies from sliders are for adult characters only — set the age in the profile as a number (18 or more) first"
NO_HEAD = "This head is not stored any more — take it from the picture again"
NO_VIEWS = "This body comes from the sliders — its views are taken from the finished body. Run the base model step for them"


def stored(profile: Dict[str, Any]) -> Dict[str, Any]:
    value = (profile or {}).get(PROFILE_KEY)
    return value if isinstance(value, dict) else {}


_forced: ContextVar[str] = ContextVar("body_shape_forced", default="")


@contextmanager
def forced(source: str) -> Iterator[None]:
    """Inside, every character reads as on the way ``source`` (``SLIDERS``: those with saved values) — for the
    collector's judgement (module docstring)."""
    token = _forced.set(source)
    try:
        yield
    finally:
        _forced.reset(token)


def view_key() -> str:
    """Part of every memo key whose value depends on ``uses_sliders``."""
    return _forced.get()


def uses_sliders(profile: Dict[str, Any]) -> bool:
    way, entry = _forced.get(), stored(profile)
    if way == PICTURE:
        return False
    return ("phenotypes" in entry if way == SLIDERS else entry.get("source") == SLIDERS) and not refusal(profile)


def age_years(profile: Dict[str, Any]) -> Optional[float]:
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
    years = age_years(profile)
    return NO_AGE if years is None else UNDER_AGE if years < shape_body.ADULT_YEARS else ""


def height_cm(profile: Dict[str, Any]) -> int:
    from app.core.height import height_cm as profile_height
    return int(profile_height(profile) or DEFAULT_HEIGHT_CM)


def start_values(profile: Dict[str, Any]) -> Dict[str, Dict[str, float]]:
    """The sliders before anything is saved: gender and age of the profile, the rest at its default."""
    phenotypes, details = shape_body.clean_values(None, None)
    gender = str((profile or {}).get("gender") or "").strip().lower()
    phenotypes["gender"] = {"female": 1.0, "male": 0.0}.get(gender, 0.5)
    years = age_years(profile)
    if years is not None:
        phenotypes["age"] = shape_body.age_value(years)
    return {"phenotypes": phenotypes, "details": details}


def values(profile: Dict[str, Any]) -> Dict[str, Dict[str, float]]:
    """The saved slider values, else ``start_values``."""
    saved = stored(profile)
    if "phenotypes" not in saved:
        return start_values(profile)
    try:
        phenotypes, details = shape_body.clean_values(saved.get("phenotypes"), saved.get("details"), saved=True)
    except shape_body.ShapeValueError as e:
        # Saved by another version of the catalogue: a poll must not fail on it, the tab shows the start values.
        logger.warning("Saved body values are not readable (%s) — the start values count", e)
        return start_values(profile)
    return {"phenotypes": phenotypes, "details": details}


def skin(profile: Dict[str, Any]) -> Dict[str, Any]:
    """The saved skin values, else the defaults."""
    saved = stored(profile).get("skin")
    for key, there in (("face", skin_mod.faces), ("body", skin_mod.bodies)):
        if isinstance(saved, dict) and saved.get(key) and saved[key] not in there(skin_mod.FACES_OF):
            logger.warning("The saved %s skin %r is not there any more — the painted one counts", key, saved[key])
            saved = {k: v for k, v in saved.items() if k != key}
    try:
        return skin_mod.clean(saved)
    except skin_mod.SkinValueError as e:
        logger.warning("Saved skin values are not readable (%s) — the defaults count", e)
        return skin_mod.clean(None)


def head(profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The picture head the body wears: ``{id, colour, hair, texture_only? | shape_only?}`` (``hair`` = the hair in its mesh, as words),
    None without."""
    entry = stored(profile).get("head")
    return dict(entry) if isinstance(entry, dict) and entry.get("id") else None


def head_path(character_name: str, head_id: str) -> Path:
    from app.models.character import get_character_dir
    if not re.fullmatch(r"[0-9a-f]{12}", str(head_id)):
        raise ValueError(NO_HEAD)
    return get_character_dir(character_name) / "body_heads" / f"{head_id}.npz"


def _known_head(character_name: str, value: Any) -> Dict[str, Any]:
    """``value`` ({id, texture_only? | shape_only?}) as it is stored, read from the head's own file. ValueError for a head that is not
    there. A texture alone brings no hair along."""
    from app.core.template_fit import head as head_mod
    path = head_path(character_name, value.get("id") if isinstance(value, dict) else "")
    if not path.is_file():
        raise ValueError(NO_HEAD)
    known = head_mod.record(str(path))
    if value.get("texture_only") is True:
        return {**known, "hair": "", "texture_only": True}
    return {**known, "shape_only": True} if value.get("shape_only") is True else known


def store_head(character_name: str, blob: bytes, keep: str = "", texture_only: bool = False) -> Dict[str, Any]:
    """Write a head file; heads nobody saved within a week go (``keep`` = the saved one)."""
    name = hashlib.md5(blob).hexdigest()[:12]
    path = head_path(character_name, name)
    path.parent.mkdir(exist_ok=True)
    staged = path.with_name(f".{path.name}.tmp")
    staged.write_bytes(blob)
    staged.replace(path)
    for old in path.parent.glob("*.npz"):
        if old.stem not in (name, keep) and time.time() - old.stat().st_mtime > 7 * 86400:
            old.unlink(missing_ok=True)
    return _known_head(character_name, {"id": name, "texture_only": texture_only})


def template_id(profile: Dict[str, Any]) -> str:
    return str(stored(profile).get("template_id") or shape_body.DEFAULT_TEMPLATE)


def info(profile: Dict[str, Any]) -> Dict[str, Any]:
    """What the tab needs: the choice, the values, the catalogue of sliders, the height and a refusal."""
    return {"source": SLIDERS if uses_sliders(profile) else PICTURE, "saved": "phenotypes" in stored(profile),
            **values(profile), "head": head(profile), "height_cm": height_cm(profile),
            "start": {**start_values(profile), "skin": skin_mod.clean(None), "head": None},
            "height_known": bool((profile or {}).get("height")),
            "refused": refusal(profile), "skin": skin(profile), "skin_catalog": skin_mod.catalog(),
            "own_presets": body_presets.list_presets(),
            **shape_body.catalog()}


def save(character_name: str, source: str, phenotypes: Any = None, details: Any = None,
         skin_values: Any = None, head_value: Any = False) -> Dict[str, Any]:
    """Store the choice and, when given, the values (``head_value``: False = as it is, None = the sliders' own); starts
    nothing. ``ValueError`` with the reason when refused."""
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    if source not in (PICTURE, SLIDERS):
        raise ValueError(f"Unknown body source: {source!r}")
    known = _known_head(character_name, head_value) if head_value else None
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
        if skin_values is not None:
            entry["skin"] = skin_mod.clean(skin_values)
        if known:
            entry["head"] = known
        elif head_value is None:
            entry.pop("head", None)
        entry.setdefault("template_id", shape_body.DEFAULT_TEMPLATE)
        profile[PROFILE_KEY] = entry
        if not save_character_profile(character_name, profile):
            raise RuntimeError("The profile could not be saved")
    return info(profile)


def identity(profile: Dict[str, Any]) -> str:
    """``"base" + 8 hex`` of the slider body — the form of ``base_body.base_identity``, which hands over to it."""
    payload = {"shape_version": VERSION, "template": template_id(profile), "height_cm": height_cm(profile),
               **values(profile), "skin": skin(profile)}
    wears = head(profile)
    if wears:
        payload["head_texture" if wears.get("texture_only") else "head_shape" if wears.get("shape_only") else "head"] = wears["id"]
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
    the local steps every base model gets; its views last (``_publish_views``). Blocking (under a minute); no hub job.
    ``{ok, path | error}``."""
    from app.core import model3d
    from app.core.body_templates import get_template
    from app.core.template_fit.bake import bake_body
    from app.models.character import get_character_profile
    profile = get_character_profile(character_name) or {}
    if refusal(profile):
        return {"ok": False, "error": refusal(profile)}
    path = model3d.find_model3d(character_name, signature)
    if path is not None and not force and views_stored(character_name, signature):
        return {"ok": True, "path": str(path), "filename": path.name, "cached": True}
    if identity(profile) != signature:
        return {"ok": False, "error": "The body values changed meanwhile — run it again"}
    current, height_m = values(profile), height_cm(profile) / 100.0
    fit = shape_body.shape_body_pooled(height_m, current["phenotypes"], current["details"], template_id(profile))
    wears, head_file = head(profile), ""
    if wears:
        from app.core.template_fit import head as head_mod
        head_file = str(head_path(character_name, wears["id"]))
        if not Path(head_file).is_file():
            return {"ok": False, "error": NO_HEAD}
        if not wears.get("texture_only"):
            fit = head_mod.apply(fit, head_file)
    crossings = fit.metrics["self_intersections"]["si_tris_rest"]
    if crossings:
        logger.warning("Slider body %s: %d self-intersecting triangles in the T-pose", character_name, crossings)
    template = get_template(fit.template_id)
    skin_now = skin(profile)
    record = {"version": VERSION, "height_cm": height_cm(profile), **current, "skin": skin_now,
              **({"head": wears} if wears else {})}
    metrics = {"template_id": fit.template_id, "template_version": template.version, "topology_id": fit.topology_id,
               "height_m": round(height_m, 4), **{k: fit.metrics[k] for k in (
                   "self_intersections", "volumes_liters", "finger_axis_dev_deg", "timing_s", "compute") if k in fit.metrics}}
    with tempfile.TemporaryDirectory(prefix="av-body-shape-") as tmp:
        glb = Path(tmp) / "body.glb"
        extras = bake_body(None, fit, glb, skin=skin_now, extras_dir=tmp, head=head_file,
                           painted_eyes=bool((wears or {}).get("texture_only")),
                           painted_face=bool((wears or {}).get("shape_only")))["extras"]
        result = model3d.store_slider_body(character_name, signature=signature, blob=glb.read_bytes(), record=record,
                                           metrics=metrics, backend=BACKEND, unrigged=Path(extras["unrigged"]).read_bytes())
        if result.get("ok"):
            _publish_views(character_name, signature, {v: Path(extras[f"view_{v}"]) for v in VIEWS})
        return result


VIEWS = ("front", "back", "left", "right")


def views_stored(character_name: str, signature: str) -> bool:
    from app.core.base_body import _kind
    from app.core.model_refs import find_ref_image
    return all(find_ref_image(character_name, _kind(v), signature) is not None for v in VIEWS)


def _publish_views(character_name: str, signature: str, pictures: Dict[str, Path]) -> None:
    """The body's four views as its base images, each with the sidecar the readers of a base view expect."""
    from app.core.base_body import _kind
    from app.core.model_refs import get_model_refs_dir
    from app.core.timeutils import utc_now_iso
    refs = get_model_refs_dir(character_name)
    if not refs.is_dir():
        return   # the character was deleted meanwhile
    for view, picture in pictures.items():
        target = refs / f"{_kind(view)}_{signature}.png"
        meta = {"model": BACKEND, "service": BACKEND, "characters": [character_name], "created_at": utc_now_iso(),
                "base_signature": signature, "base_identity": signature, "source": SLIDERS, "equipped_pieces": {},
                "equipped_items": []}
        for path, data in ((target, picture.read_bytes()),
                           (target.with_suffix(".json"), json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"))):
            staged = path.with_name(f".{path.name}.tmp")
            staged.write_bytes(data)
            staged.replace(path)


def preview_bytes(profile: Dict[str, Any], phenotypes: Any, details: Any) -> bytes:
    """The draft's surface as little-endian float32 xyz (metres, y up, facing +z) for ``face_bytes``' triangles; the
    last three rows are the eyeballs (``ShapePreview.positions``)."""
    if refusal(profile):
        raise ValueError(refusal(profile))
    clean, clean_details = shape_body.clean_values(phenotypes, details)
    seen = shape_body.preview(template_id(profile)).positions(clean, clean_details, height_cm(profile) / 100.0)
    return seen.astype("<f4").tobytes()


def textured_mesh_bytes(profile: Dict[str, Any]) -> bytes:
    """What the textured preview draws, once per template: two uint32 (vertices, triangles), the triangles as uint16
    vertex numbers and the vertices' places in the atlas as float32 (v up). A vertex on a seam of the atlas stands there once
    for each side."""
    _of, faces, uv = _textured_mesh(template_id(profile))
    return np.array([len(uv), len(faces)], "<u4").tobytes() + faces.astype("<u2").tobytes() + uv.astype("<f4").tobytes()


@functools.lru_cache(maxsize=1)
def _textured_mesh(template: str) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(template vertex of every drawn vertex, triangles, atlas places)``."""
    from app.core import body_templates as bt
    faces = np.asarray(bt.load_arrays(bt.get_template(template))["F"], dtype=np.int64)
    corners = skin_mod.atlas(template).reshape(-1, 2)
    keys = np.column_stack([faces.ravel(), np.rint(corners * (1 << 20)).astype(np.int64)])
    _keys, first, back = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    if len(first) > 1 << 16:
        raise ValueError(f"Body template {template!r} has too many vertices for the preview")
    return faces.ravel()[first], back.reshape(-1, 3), corners[first]


def textured_preview_bytes(character_name: str, profile: Dict[str, Any], phenotypes: Any, details: Any,
                           wears: Optional[Dict[str, Any]] = None) -> bytes:
    """``preview_bytes`` for the vertices of ``textured_mesh_bytes``, with the picture head ``wears`` ({id, texture_only? | shape_only?})
    if any; no eyeball rows: the eyes are in the texture."""
    from app.core.template_fit import head as head_mod
    if refusal(profile):
        raise ValueError(refusal(profile))
    clean, clean_details = shape_body.clean_values(phenotypes, details)
    template = template_id(profile)
    seen = shape_body.preview(template).surface(clean, clean_details, height_cm(profile) / 100.0)
    if wears and not wears.get("texture_only"):
        seen = head_mod.on_surface(seen, _head_file(character_name, wears), template)
    seen = seen[_textured_mesh(template)[0]]
    return np.column_stack([seen[:, 0], seen[:, 2], -seen[:, 1]]).astype("<f4").tobytes()


def texture_bytes(character_name: str, profile: Dict[str, Any], phenotypes: Any, details: Any, skin_values: Any,
                  wears: Optional[Dict[str, Any]] = None) -> bytes:
    """The atlas a draft is painted with (JPEG), with the picture head ``wears`` if any; painted eyes fit the draft's."""
    if refusal(profile):
        raise ValueError(refusal(profile))
    file, eyes, template = _head_file(character_name, wears) if wears else "", None, template_id(profile)
    if not wears or wears.get("texture_only"):
        clean, clean_details = shape_body.clean_values(phenotypes, details)
        eyes = skin_mod.eye_stretch(shape_body.preview(template).surface(clean, clean_details, height_cm(profile) / 100.0), template)
    return _texture(tuple(sorted(skin_mod.clean(skin_values).items())), template, file, eyes, bool((wears or {}).get("shape_only")))


@functools.lru_cache(maxsize=4)
def _texture(skin_items: Tuple[Tuple[str, Any], ...], template: str, file: str, eyes: Any, painted: bool) -> bytes:
    from PIL import Image
    from app.core.template_fit import head as head_mod
    out = io.BytesIO()
    if painted:
        atlas = head_mod.painted_albedo(dict(skin_items), file)
    else:
        atlas = head_mod.albedo(dict(skin_items), file, eyes) if file else skin_mod.albedo(dict(skin_items), template, eyes=eyes)
    Image.fromarray(atlas).save(out, format="JPEG", quality=92)
    return out.getvalue()


def _head_file(character_name: str, wears: Dict[str, Any]) -> str:
    path = head_path(character_name, wears.get("id", ""))
    if not path.is_file():
        raise ValueError(NO_HEAD)
    return str(path)


def face_bytes(profile: Dict[str, Any]) -> bytes:
    """The preview's triangles as little-endian uint16 vertex numbers."""
    return shape_body.preview(template_id(profile)).faces.astype("<u2").tobytes()
