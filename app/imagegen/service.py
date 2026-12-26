"""Image generation service with cost-based backend selection"""
import threading
import hashlib
import base64
import functools
import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from datetime import datetime

from app.core.timeutils import utc_now_iso
from typing import Any, Callable, Dict, List, Optional, Tuple


from app.imagegen import ImageBackend, BACKEND_REGISTRY, probes
from app.imagegen.backends.openai_mesh import (HAIR_CATEGORY, MESH2MESH_CATEGORY,
                                               MESH_UPLOAD_MAX_BYTES, STRANDS_CATEGORY,
                                               STRANDS_IMAGE_CATEGORY)
from app.imagegen.base import (BackendBusyError, GenerationCancelled, GpuTaskCancelled, HubJobLost,
                               MediaGenerationDisabled, media_generation_enabled, require_media_character)
from app.imagegen.selection import BackendPool

from app.core.config import MAX_IMAGE_BACKENDS
from app.core.config_schema import field_default
from app.core.log import get_logger
from app.core.task_queue import get_task_queue
from app.models.character import (
    get_character_images_dir,
    add_character_image,
    add_character_image_comment,
    add_character_image_prompt,
    set_character_profile_image,
    get_character_profile_image,
    get_character_config,
    get_character_skill_config,
    get_character_current_location,
    get_effective_activity,
    get_character_current_feeling,
    get_character_current_room)
from app.core.outfit_renderer import render_outfit
from app.models.account import (
    get_user_profile,
    get_user_gender,
    get_user_profile_image,
    get_user_images_dir)
from app.models.world import get_background_path
from app.utils.image_prompt_logger import log_image_prompt

logger = get_logger("image_gen")


def _name_once(name: str, text: str) -> str:
    """``"<name>: <text>"`` — unless ``text`` already starts with
    ``"<name>:"`` (a ``BackendFailedError`` and most backend messages carry
    their backend's name already). The same rule as
    ``base.BackendFailedError``, so a failure names its backend exactly once."""
    if not name or text.startswith(f"{name}:"):
        return text
    return f"{name}: {text}"


def resolve_negative_prompt(input_data: Dict[str, Any], use_case_negative: str) -> str:
    """The negative a render runs with. An explicit ``negative_prompt``
    REPLACES the use case's (the image dialog shows and edits the effective
    one); ``negative_prompt_extra`` is APPENDED to whichever applies — a
    caller that brings its own subject negatives (the base-body views) keeps
    the use case's framing and lighting negatives. ``negative_prompt_drop``
    (a list of comma terms) is taken out of the USE CASE's negative only —
    the face view of a character whose hair is in its body mesh keeps the
    hair (``model_refs.face_view_drop_negative``)."""
    negative = input_data.get("negative_prompt") or ""
    if not negative:
        drop = {str(t).strip().casefold() for t in input_data.get("negative_prompt_drop") or ()}
        negative = ", ".join(term for term in (part.strip() for part in (use_case_negative or "").split(","))
                             if term and term.casefold() not in drop) if drop else (use_case_negative or "")
    extra = str(input_data.get("negative_prompt_extra") or "").strip()
    return ", ".join(part for part in (negative, extra) if part)


def _log_image_failure(lv: dict, error_msg: str) -> None:
    """Write a failed image generation to the image log. ``lv`` contains
    caller locals; optional values are read defensively with .get()."""
    try:
        _bk = lv.get("backend")
        log_image_prompt(
            agent_name=lv.get("character_name") or "",
            original_prompt=lv.get("prompt_text") or "",
            final_prompt=lv.get("enhanced_prompt") or "",
            negative_prompt=lv.get("negative_prompt") or "",
            backend_name=getattr(_bk, "name", "") or "",
            backend_type=getattr(_bk, "api_type", "") or "",
            error=error_msg)
    except Exception as _le:
        logger.debug("Fehler-Logging (Image) fehlgeschlagen: %s", _le)


# Artifact tokens in the delivered file names (mesh-client-spec § 2, rule 1):
# assignment is by TOKEN SUBSTRING, never by position or extension. The FBX of
# a UniRig chain carries _articulationxl, the maps _basecolor / _metallic.
_MESH_TOKEN_BASECOLOR = "_basecolor"
_MESH_TOKEN_METALLIC = "_metallic"
_MESH_TOKEN_RIGGED_FBX = "_articulationxl"
_MESH_TOKEN_RIGGED_GLB = "_rigged"

# The ComfyUI export counter the gateway appends to the MAIN result, directly
# before the extension (``<name>_00001_.glb``, spec § 2/§ 3.2). It is what
# tells the main mesh apart from a LOD stage of the same job — the stage ends
# on ``_<digits>`` WITHOUT the trailing underscore.
_MESH_TOKEN_MAIN = "_00001_"

# A LOD stage file: digits directly before the extension (spec § 3.2). The
# number is the REQUESTED triangle count, not the delivered one.
_MESH_LOD_STAGE_RE = re.compile(r"_(\d+)$")

# A hair-job result name as stored on disk: a plain file name, nothing that
# could step out of the output directory (generate_hair, generate_strands).
_SAFE_RESULT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

# Extension for a delivered file whose NAME has none — the mime is the second
# half of the same source (rule 2: name and mime always travel together).
_MESH_MIME_SUFFIX = {
    "model/gltf-binary": ".glb",
    "model/fbx": ".fbx",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
}


def _delivered_mesh_rig(files: List[Dict[str, Any]], declared: Optional[str] = None) -> str:
    """Read the hub job rig, otherwise detect from the delivered artifacts.

    Mixamo requires one skin carrying the entire base joint set. Names in
    other skins or unattached nodes cannot declare a Mixamo delivery.
    """
    if declared is not None:
        return str(declared).strip().lower()
    from app.core.model_validate import parse_glb
    from app.core.rig_contract import BASE_JOINT_KEYS, norm_bone_name
    unrigged = False
    for artifact in files:
        suffix = _mesh_file_suffix(artifact)
        if suffix == ".fbx" and _MESH_TOKEN_RIGGED_FBX in _mesh_file_stem(artifact):
            return "generic"
        if suffix != ".glb":
            continue
        try:
            doc = parse_glb(artifact["blob"])["gltf"]
            skins = doc.get("skins") or []
            nodes = doc.get("nodes") or []
            for skin in skins:
                joints = {norm_bone_name(nodes[i].get("name") or "") for i in skin.get("joints", [])}
                if BASE_JOINT_KEYS <= joints:
                    return "mixamo"
            if not skins:
                unrigged = True
        except (ValueError, KeyError, IndexError, TypeError):
            continue
    return "none" if unrigged else ""


def _mesh_file_kind(f: Dict[str, str]) -> str:
    """"model" / "image" / "" for one delivered file — ``kind`` from the job
    view, the mime as the second opinion."""
    kind = str(f.get("kind") or "").strip().lower()
    if kind in ("model", "image"):
        return kind
    if kind == "file" and Path(str(f.get("name") or "")).suffix.lower() in (".glb", ".fbx", ".gltf"):
        return "model"
    mime = str(f.get("mime") or "").strip().lower()
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("model/"):
        return "model"
    return ""


def _mesh_file_suffix(f: Dict[str, str]) -> str:
    """Extension a delivered file must be STORED with — from its name, with
    the mime as fallback. Never sniffed: the JPEG re-encode is per file, so
    only the response knows whether this map is .png or .jpg."""
    from pathlib import Path as _P
    suf = _P(str(f.get("name") or "")).suffix.lower()
    if suf:
        return suf
    return _MESH_MIME_SUFFIX.get(str(f.get("mime") or "").strip().lower(), "")


def _mesh_file_stem(f: Dict[str, Any]) -> str:
    """Lower-cased delivered file name without its extension."""
    from pathlib import Path as _P
    return _P(str(f.get("name") or "")).stem.lower()


def mesh_lod_stage_faces(f: Dict[str, Any]) -> int:
    """Requested triangle count of a LOD stage file, 0 when the name is not a
    stage (mesh-client-spec § 3.2).

    A stage is ``<name>_<digits>.glb`` — digits DIRECTLY before the extension.
    The main result ends on the ComfyUI counter ``_00001_`` (trailing
    underscore), so it can never be read as a stage. The number is what was
    REQUESTED; the real triangle count is only in the GLB itself (a stage above
    the source size silently returns a copy at original size)."""
    stem = _mesh_file_stem(f)
    if stem.endswith(_MESH_TOKEN_MAIN):
        return 0
    m = _MESH_LOD_STAGE_RE.search(stem)
    return int(m.group(1)) if m else 0


def _pick_main_model(models: List[Dict[str, Any]], rig: str):
    """The ONE delivered file that is this job's main mesh — chosen by NAME
    (mesh-client-spec § 2, rule 1), never by position.

    Preference: the rig's own artifact token (``_articulationxl`` for a UniRig
    FBX, ``_rigged`` for a Make-It-Animatable GLB), then the ComfyUI main
    counter ``_00001_``, then — when no name matches at all — the single
    delivered model. Only several INDISTINGUISHABLE files fall back to the
    first one, and that is logged: position is a guess, not a rule."""
    if not models:
        return None
    token = {"generic": _MESH_TOKEN_RIGGED_FBX,
             "mixamo": _MESH_TOKEN_RIGGED_GLB}.get((rig or "").strip().lower())
    if token:
        tagged = [f for f in models if token in _mesh_file_stem(f)]
        if tagged:
            return tagged[0]
    main = [f for f in models if _mesh_file_stem(f).endswith(_MESH_TOKEN_MAIN)]
    if main:
        if len(main) > 1:
            logger.warning(
                "mesh result: %d files carry the main token %s — taking the "
                "first (%s)", len(main), _MESH_TOKEN_MAIN, main[0].get("name"))
        return main[0]
    if len(models) == 1:
        return models[0]
    logger.warning("mesh result: no file carries a main token, %d candidates "
                   "(%s) — taking the first", len(models),
                   ", ".join(str(f.get("name") or "?") for f in models))
    return models[0]


#: The error of a mesh job whose target directory vanished while it ran.
_TARGET_GONE = "target directory is gone (subject deleted during generation)"


def _split_mesh_files(files: List[Dict[str, Any]], rig: str):
    """Picks the files a mesh job's result must be STORED as, per
    mesh-client-spec § 2 + § 3.1/3.2. Returns ``(model, texture, stages)`` —
    ``model``/``texture`` each one of the given file dicts
    (``blob``/``name``/``mime``/``kind``) or None, ``stages`` a list of stage
    files carrying an extra ``lod_faces`` key, smallest first.

    * rig ``mixamo`` / ``none`` → ONLY the model GLB; its texture is embedded,
      so every delivered map is auxiliary and dropped.
    * rig ``generic`` → the rigged FBX **and** its ``*_basecolor*`` image, an
      inseparable pair (the FBX references its texture through a temp path
      that is dead on our side, so it is re-bound via the stored file name).
      ``*_metallic*`` is dropped.
    * LOD stages (``input_lod_faces``, § 3.2) exist for UNRIGGED results only.
      A rigged job that ever delivered one would deliver a reduced mesh WITHOUT
      the rig, so stages are ignored there instead of stored.

    Which file is which is decided by the NAME in every case — the response
    order is alphabetical by file name, not the order anything was requested
    in, so a positional pick would take a stage for the main mesh."""
    models = [f for f in files if _mesh_file_kind(f) == "model"]
    images = [f for f in files if _mesh_file_kind(f) == "image"]
    if not models:
        return None, None, []
    rig = (rig or "").strip().lower()
    stages: List[Dict[str, Any]] = []
    if rig not in ("generic", "mixamo"):
        staged = [(mesh_lod_stage_faces(f), f) for f in models]
        stages = [dict(f, lod_faces=n) for n, f in sorted(
            (e for e in staged if e[0]), key=lambda e: e[0])]
        models = [f for n, f in staged if not n] or models
    model = _pick_main_model(models, rig)
    if rig != "generic":
        # A delivery that is NOTHING but stages (no main token at all) has one
        # of them promoted to the main mesh above — it must not be stored a
        # second time as its own stage.
        stages = [s for s in stages
                  if model is None or s.get("name") != model.get("name")]
        return model, None, stages
    texture = next(
        (f for f in images
         if _MESH_TOKEN_BASECOLOR in str(f.get("name") or "").lower()
         and _MESH_TOKEN_METALLIC not in str(f.get("name") or "").lower()),
        None)
    return model, texture, []


def _unique_mesh_name(base: str) -> str:
    """``input_name`` for ONE mesh job: the subject id plus a short run token.

    Per mesh-client-spec § 3.2 the name must be UNIQUE per job. The LOD stages
    of a run live under that name on the backend, so a second run with the same
    name and fewer stages hands the OLDER stages out again — files that look
    like this run's result and are not. The subject id stays the prefix so the
    delivered names remain attributable in the gateway's job view.

    The token starts with a letter on purpose: a name ending in ``_<digits>``
    would read as a LOD stage of itself (see ``mesh_lod_stage_faces``)."""
    stem = re.sub(r"[^A-Za-z0-9_-]", "", (base or "").strip()) or "mesh"
    return f"{stem}-r{uuid.uuid4().hex[:6]}"


def prompt_for_backend(prompt: str, by_family: Any, backend: Any) -> str:
    """The prompt ``backend`` renders: the caller's own prompt for the
    backend's image family (``by_family`` = ``{"natural"|"keywords": str}``,
    payload ``prompt_by_family``) when it names one, else ``prompt``."""
    if isinstance(by_family, dict) and by_family:
        from app.imagegen.negation_fold import resolve_family
        own = by_family.get(resolve_family(getattr(backend, "image_family", "") or "",
                                           getattr(backend, "model", "") or ""))
        if isinstance(own, str) and own.strip():
            return own.strip()
    return prompt


#: The payload fields a ``backend_variants`` entry may replace (Ruling A103).
BACKEND_VARIANT_FIELDS = ("style_character", "negative_prompt_extra")


def backend_matches(glob: str, backend: Any) -> bool:
    """Whether ``glob`` (case-insensitive fnmatch) matches ``backend``'s name or its model id."""
    import fnmatch
    spec = (glob or "").strip().lower()
    return bool(spec) and any(fnmatch.fnmatch(str(value or "").lower(), spec)
                              for value in (getattr(backend, "name", ""), getattr(backend, "model", "")))


def backend_choice(keys: Any, backend: Any) -> List[int]:
    """Per key of a payload's ``backend_variants`` (``{match: [glob, ...]}``) the index of the first glob that
    matches ``backend``, -1 for none."""
    return [next((i for i, glob in enumerate(key.get("match") or []) if backend_matches(glob, backend)), -1)
            for key in keys or []]


def apply_backend_variant(input_data: Dict[str, Any], backend: Any) -> Dict[str, Any]:
    """``input_data`` as ``backend`` renders it (Ruling A103): with a ``backend_variants`` payload
    (``{keys: [{match: [glob, ...]}, ...], variants: [{choice: [index per key], style_character,
    negative_prompt_extra}, ...]}``, computed by the caller before any backend is resolved) a COPY whose
    ``BACKEND_VARIANT_FIELDS`` are the variant's whose choice equals ``backend_choice`` for this backend; the
    payload itself when there is none or no variant fits (the caller's base fields)."""
    spec = input_data.get("backend_variants")
    if not isinstance(spec, dict):
        return input_data
    choice = backend_choice(spec.get("keys"), backend)
    for variant in spec.get("variants") or []:
        if isinstance(variant, dict) and list(variant.get("choice") or []) == choice:
            picked = dict(input_data)
            for field in BACKEND_VARIANT_FIELDS:
                if field in variant:
                    picked[field] = variant[field]
            return picked
    return input_data


def _plan_slots(builder: Any, pv: Any, backend: Any, *, set_profile: bool, profile_reference: str,
                active: bool = True) -> None:
    """Plan ``backend``'s reference slots on ``pv`` before the prompt is rendered (``PromptBuilder.apply_slot_plan``);
    the portrait's explicit reference is set first, because it IS the plan of a profile render. ``active`` False (no
    person and no portrait reference: no slot is sent) plans nothing."""
    if set_profile:
        pv.profile_reference = profile_reference
    builder.apply_slot_plan(pv, int(getattr(backend, "ref_slot_count", 0) or 0) if active else 0)


def _portrait_character(pv: Any, character: Optional[str]) -> Optional[str]:
    """The portrait's character block, led by the reference it is drawn from when that picture sits in a slot
    (``"the same person as in <ref 1>, …"``); unchanged otherwise."""
    slot = (getattr(pv, "person_slot", None) or {}).get(1)
    if not getattr(pv, "set_profile", False) or not slot or character is None:
        return character
    lead = f"the same person as in <ref {slot}>"
    return f"{lead}, {character}" if character.strip() else lead


def _keep_reference_tokens(template: str, enhanced: str, method: str) -> Tuple[str, str]:
    """The LLM enhancer's answer only when it kept every ``<ref N>`` of the template — a lost token unbinds a face
    from its name, so the template is the safer render then."""
    from app.imagegen.edit_prompt import CANONICAL_REF
    wanted = sorted(set(m.group(0).replace(" ", "").lower() for m in CANONICAL_REF.finditer(template)))
    if not wanted or enhanced == template:
        return enhanced, method
    got = set(m.group(0).replace(" ", "").lower() for m in CANONICAL_REF.finditer(enhanced))
    missing = [t for t in wanted if t not in got]
    if missing:
        logger.info("prompt_enhance dropped reference token(s) %s — the template prompt renders", missing)
        return template, "template"
    return enhanced, method


def _with_extra_reference_prompt(prompt: str, input_data: Dict[str, Any], pv: Any,
                                 reference_images: Dict[str, Any], backend: Any) -> str:
    """``prompt`` with the payload's ``extra_reference_prompt`` appended when
    every requested extra reference (``extra_reference_images``, Ruling
    A125) sits in a slot of THIS backend; else unchanged — a backend that
    takes one picture renders the edit from it and the text alone."""
    wanted = list(getattr(pv, "extra_ref_images", None) or [])
    sentence = str(input_data.get("extra_reference_prompt") or "").strip()
    if not input_data.get("extra_reference_images"):
        return prompt
    slotted = {str(v) for v in (reference_images or {}).values()}
    if wanted and len(wanted) == len(input_data["extra_reference_images"]) and all(w in slotted for w in wanted):
        return f"{prompt} {sentence}".strip() if sentence else prompt
    logger.info("%s: the extra reference picture(s) not slotted (%s slots) — the edit goes without them",
                getattr(backend, "name", "?"), getattr(backend, "ref_slot_count", 0))
    return prompt


@dataclass
class GenerationResult:
    """One finished string-path generation (``ImageService.generate_on_backend``).

    ``text`` is the tool/service answer every string caller parses (image
    links + caption); ``meta`` is THE dict stored as ``last_image_meta`` — the
    routing fields the façade adds land in it, so a caller that copies the
    meta after the call (expression variants) sees them."""
    text: str
    meta: Dict[str, Any]
    gallery_character: str
    files: List[str] = field(default_factory=list)
    skip_gallery: bool = False
    # The post-render step (situation comment + vision analysis, seconds of
    # LLM time) of a gallery render — NOT run by generate_on_backend, so the
    # façade can store the routing marks first (``ImageService._finish``).
    # Returns the final answer text and finishes the render's tracked task;
    # None = nothing left to do (skip_gallery, or a test double).
    after: Optional[Callable[[], str]] = field(default=None, repr=False,
                                               compare=False)


class ImageSaveError(RuntimeError):
    """The images came back but could not be written to the gallery."""


def _result_text(gallery_character: str, files: List[str],
                 comment: Optional[str]) -> str:
    """The answer text of a gallery render every string caller parses: the
    action line, one image link per file and the caption, if any."""
    lines = [f"AKTION: Bild wurde GENERIERT und in der Galerie von {gallery_character} gespeichert. "
             f"Das Bild wurde NICHT gesendet oder verschickt — es liegt in der Galerie."]
    for i, file_name in enumerate(files, 1):
        lines.append(f"![Generated Image {i}](/characters/{gallery_character}/images/{file_name})")
    if comment:
        lines.append(f"CAPTION (nur zur Anzeige, NICHT als Fakt behandeln): {comment}")
    return "\n\n".join(lines)


class PortraitReferenceError(ValueError):
    """A requested portrait reference is missing or unsupported by the backend."""


def render_has_reference_image(character_name: str, *,
                               set_profile: bool = False) -> bool:
    """Whether this render will slot an identity reference image — the signal
    that steers backend matching toward an img2img backend (see
    ``BackendPool._prefer_img2img``).

    This is the default identity-reference rule: profile creation starts without
    a reference, other renders of a character with a portrait prefer img2img.
    An explicitly requested portrait reference is captured separately by the
    façade and takes precedence over this default. The signal is resolved
    before the backend (and its slot budget) is chosen; outfit LoRA options and
    variant renders reuse the same rule.
    """
    if set_profile or not character_name:
        return False
    try:
        from app.models.character import get_character_profile_image
        return bool(get_character_profile_image(character_name))
    except Exception:
        return False


class ImageService:
    """Multi-instance image generation SERVICE (core engine, R5).

    Owns the backend pool (A1111/Forge, OpenAI-compatible, ...), instance
    selection and the full generation pipeline. Split out of the former
    ImageGenerationSkill (wave 6): every consumer (scene photo, outfits,
    profile images, instagram, video, events, regenerate) talks to this
    service via ``get_image_service()`` — the TakePhoto VERB in
    plugins/take_photo is just the LLM tool surface on top.

    Configuration:
        Numbered instance blocks SKILL_IMAGEGEN_{N}_* (env bridge)
        Per character: skills/image_generation.json (SKILL_ID kept as the
        per-character config key)
    """

    SKILL_ID = "image_generation"

    def __init__(self, config: Optional[Dict[str, Any]] = None,
                 previous: Optional["ImageService"] = None):
        """Build the pool; nothing is probed here. ``previous``: the service
        this one replaces — see ``_keep_known``."""
        self.config = config or {}
        self._enabled = bool(self.config.get("enabled", True))

        # Last used enhanced_prompt (for callers like Instagram)
        self.last_enhanced_prompt: str = ""

        # Thread-local metadata prevents concurrent character renders from
        # overwriting one another's result metadata.
        import threading as _th
        self._meta_tls = _th.local()

        # Load all configured instances and build the backend pool.
        # Round-robin state + all selection logic live in BackendPool now.
        backends = self._load_instances()
        if previous is not None:
            backends = self._keep_known(backends, previous.backends)
        self._pool = BackendPool(backends)

        if not self.backends:
            logger.warning("Keine Image-Generation Instanzen konfiguriert")
            self._enabled = False
            return

        # The character editor uses profile.outfit_imagegen for backend matches.
        self._defaults = {}

    @property
    def enabled(self) -> bool:
        """Whether a render has anything to run on: False without a
        configured backend, and while every enabled one is known to be
        unreachable. A cooldown passes by itself and does not count."""
        return self._enabled and (not self.backends or any(
            b.available or b.in_cooldown() for b in self.backends if b.instance_enabled))

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self._enabled = bool(value)

    @staticmethod
    def _keep_known(new: List[ImageBackend], old: List[ImageBackend]) -> List[ImageBackend]:
        """``new`` with every backend whose settings did not change replaced by
        its OLD object, wherever it stands in the list now. The object is the
        last known state: reachability, a running cooldown, the alias schema
        and LoRA list it discovered, its active jobs. A changed entry starts
        unchecked."""
        def same(a: ImageBackend, b: ImageBackend) -> bool:
            return (type(a) is type(b) and a.settings_print == b.settings_print
                    and getattr(a, "api_key", "") == getattr(b, "api_key", ""))

        rest = list(old)
        out: List[ImageBackend] = []
        for b in new:
            kept = next((o for o in rest if same(o, b)), None)
            if kept is None:
                out.append(b)
                continue
            rest = [o for o in rest if o is not kept]
            kept.env_prefix = b.env_prefix
            out.append(kept)
        return out

    @property
    def backends(self) -> List[ImageBackend]:
        """Backends live in the pool now; exposed as a property for the many
        external readers (``img.backends``) and internal skill helpers."""
        return self._pool.backends

    @property
    def pool(self) -> BackendPool:
        """The backend pool — the image routing resolves chains on it."""
        return self._pool

    def get_config_fields(self) -> Dict[str, Dict[str, Any]]:
        """Top-level fields for the character editor.

        Postprocessing runs separately, so this service declares no fields."""
        return {}

    # Upper bound of the SKILL_IMAGEGEN_{N}_* scan — shared with the provider
    # manager's channel loader (app/core/config.py::MAX_IMAGE_BACKENDS) so the
    # two never drift and drop backends silently.
    MAX_INSTANCES = MAX_IMAGE_BACKENDS

    def _load_instances(self) -> List[ImageBackend]:
        """Build backends from the SKILL_IMAGEGEN_{N}_ config bridge."""
        instances = []

        try:
            from app.core import config as _cfg
            configured = len(_cfg.get("image_generation.backends") or [])
            if configured > self.MAX_INSTANCES:
                logger.error(
                    "%d Backends konfiguriert, aber nur %d werden geladen — "
                    "MAX_INSTANCES erhoehen!", configured, self.MAX_INSTANCES)
        except Exception:
            configured = 0

        for n in range(1, self.MAX_INSTANCES + 1):
            prefix = f"SKILL_IMAGEGEN_{n}_"
            api_type = os.environ.get(f"{prefix}API_TYPE", "").strip().lower()
            if not api_type:
                continue

            name = os.environ.get(f"{prefix}NAME", f"Instance_{n}")
            api_url = os.environ.get(f"{prefix}API_URL", "").strip()
            cost = float(os.environ.get(f"{prefix}COST", "0"))

            backend_class = BACKEND_REGISTRY.get(api_type)
            if not api_url and getattr(backend_class, "REQUIRES_URL", True):
                logger.warning("Instanz %d (%s): Keine API_URL konfiguriert, ueberspringe", n, name)
                continue

            backend_class = BACKEND_REGISTRY.get(api_type)
            if not backend_class:
                logger.warning("Instanz %d (%s): Unbekannter API-Typ '%s'", n, name, api_type)
                logger.info("Verfuegbare Typen: %s", ", ".join(BACKEND_REGISTRY.keys()))
                continue

            try:
                if api_type in ("openai_upscale", "local_upscale"):
                    backend = backend_class(
                        name=name, api_url=api_url, cost=cost, env_prefix=prefix,
                        upscale_scale=float(os.environ.get(f"{prefix}UPSCALE_SCALE", "") or 2),
                        color_fix=(os.environ.get(f"{prefix}COLOR_FIX", "true").lower() not in ("false", "0", "no", "off")),
                        max_side=int(os.environ.get(f"{prefix}MAX_SIDE", "") or 4096))
                elif api_type == "openai_material":
                    backend = backend_class(
                        name=name, api_url=api_url, cost=cost, env_prefix=prefix,
                        normal_convention=(os.environ.get(f"{prefix}NORMAL_CONVENTION", "") or "opengl"),
                        material_resolution=int(os.environ.get(f"{prefix}MATERIAL_RESOLUTION", "") or 1024))
                elif api_type in ("openai_chat", "civitai"):
                    api_key = os.environ.get(f"{prefix}API_KEY", "")
                    model = os.environ.get(f"{prefix}MODEL", "")
                    backend = backend_class(
                        name=name, api_url=api_url, cost=cost,
                        env_prefix=prefix, api_key=api_key, model=model
                    )
                else:
                    backend = backend_class(
                        name=name, api_url=api_url, cost=cost, env_prefix=prefix
                    )

                backend.settings_print = tuple(sorted(
                    (k[len(prefix):], v) for k, v in os.environ.items() if k.startswith(prefix)))
                instances.append(backend)
                enabled_str = "enabled" if backend.instance_enabled else "DISABLED"
                logger.info("Instanz geladen: %s (Typ=%s, Cost=%s, %s)", name, api_type, cost, enabled_str)

            except Exception as e:
                logger.error("Fehler beim Laden von Instanz %d (%s): %s", n, name, e)

        if configured and len(instances) < configured:
            logger.warning(
                "%d von %d konfigurierten Backends geladen — %d fehlen "
                "(fehlende API_URL / unbekannter Typ?)",
                len(instances), configured, configured - len(instances))
        return instances

    # ------------------------------------------------------------------
    # BackendPool facade — thin delegators to self._pool (public API)
    # ------------------------------------------------------------------

    def pick_lowest_cost(self, candidates: List[ImageBackend],
                         rotation_key: str = "default") -> Optional[ImageBackend]:
        return self._pool.pick_lowest_cost(candidates, rotation_key)

    def _select_backend(self) -> Optional[ImageBackend]:
        return self._pool._select_backend()

    def _select_backend_for_agent(self, character_name: str,
                                  has_input_image: bool = False) -> Optional[ImageBackend]:
        return self._pool._select_backend_for_agent(character_name, has_input_image)

    def resolve_imagegen_target(self, spec: str,
                                preferred_backend: str = "",
                                media: str = "image"
                                ) -> Optional[ImageBackend]:
        return self._pool.resolve_imagegen_target(spec, preferred_backend, media)

    def match_backend(self, pattern: str, media: str = "image",
                      has_input_image: bool = False) -> Optional[ImageBackend]:
        return self._pool.match_backend(pattern, media=media,
                                        has_input_image=has_input_image)

    def list_available_backends(self, character_name: str = "",
                                media: str = "image") -> List[ImageBackend]:
        return self._pool.list_available_backends(character_name, media=media)

    def run_on_backend(self, backend, op, character_name=""):
        return self._pool.run_on_backend(backend, op, character_name)

    def _wait_for_backend(self, character_name, has_input_image: bool = False):
        return self._pool._wait_for_backend(character_name, has_input_image)

    def _wait_for_explicit_backend(self, backend_name, media: str = "image",
                                   has_input_image: bool = False,
                                   log_missing: bool = True):
        return self._pool._wait_for_explicit_backend(
            backend_name, media=media, has_input_image=has_input_image,
            log_missing=log_missing)

    @staticmethod
    def run_on_backend_channel(backend: ImageBackend, gen_fn, *,
                               task_type: str, agent_name: str = "",
                               label: str = "", priority: int = -1, character: str = ""):
        """Run ``gen_fn()`` on the backend's per-backend GPU queue channel — the
        same serialization every image render uses, so two generations never run
        in parallel on one backend (video and mesh used to run straight off a
        daemon thread, past the channel). Blocks until the channel worker returns
        the result; busy/defect exceptions propagate typed for the fallback
        engine.

        Public on the façade: every render occasion in the app goes through here,
        not only the ones inside this module. ``label`` defaults to the backend
        name (that is what the queue panel shows); ``priority`` defaults to
        ``Priority.IMAGE_GEN``. ``character``: whose job it is, when
        ``agent_name`` does not say it (the gate below only).

        Must NOT be called from inside a channel worker of the SAME backend: the
        worker holds one of the channel's permits while it blocks on the nested
        task, so a nested submission onto a single-slot channel deadlocks. Every
        caller today runs on an HTTP threadpool thread, its own daemon thread or
        a TaskQueue worker — none of them is a ProviderQueue worker.

        This is also THE gate of the world's media master switch: because every
        image, video and mesh generation crosses this one handoff, the switch is
        checked here — BEFORE the task is queued and before a GPU slot is taken,
        so a world with media generation off does not collect a queue full of
        jobs that fail one by one in a worker.

        It is also where an over-limit prompt gets shortened
        (app/imagegen/prompt_limit.py): the backend's prompt limit is resolved
        HERE, before the submission; ``generate()`` inside the worker only
        measures and, for an over-limit prompt without a decision, bounces
        before sending anything. The shortening (LLM + cut) then runs on THIS
        thread — no GPU slot held — and the job is submitted once more with
        the decision attached, one priority step ahead so it does not queue
        behind the jobs it already waited for."""
        if not media_generation_enabled():
            raise MediaGenerationDisabled(
                "Media generation is disabled for this world")
        # The second gate at this handoff: a character retired in a world variant gets no job, and the result of
        # one that was running when it was retired is dropped (below).
        character = character or agent_name
        require_media_character(character)
        from app.core.llm_queue import get_llm_queue, Priority
        from app.imagegen import prompt_limit
        # Nobody has asked this backend anything yet (a pick that did not go
        # through a probing selection): its schema is read before the job.
        probes.ensure_checked([backend])
        prio = Priority.IMAGE_GEN if priority < 0 else priority
        ctx = prompt_limit.ChannelContext(limit=prompt_limit.resolve_limit(backend))
        # The caller's Magic Prompt value (routing entry or dialog override)
        # crosses into the worker thread like the prompt-limit context.
        from app.imagegen import magic_prompt as _magic
        magic_value = _magic.CURRENT.get()

        def _in_channel(ctx=ctx, magic_value=magic_value):
            token = prompt_limit.CHANNEL.set(ctx)
            magic_token = _magic.CURRENT.set(magic_value)
            try:
                return gen_fn()
            except prompt_limit.PromptOverLimit as over:
                return over  # a result, not a failure: nothing was sent
            finally:
                _magic.CURRENT.reset(magic_token)
                prompt_limit.CHANNEL.reset(token)

        for _pass in range(2):
            result = get_llm_queue().submit_gpu_task(
                provider_name=backend.name,
                task_type=task_type,
                priority=prio,
                callable_fn=_in_channel,
                agent_name=agent_name, label=(label or backend.name),
                gpu_type=backend.api_type)
            require_media_character(character)
            if not isinstance(result, prompt_limit.PromptOverLimit):
                return result
            ctx.decisions[result.key] = prompt_limit.shorten(
                result.prompt, result.limit, character=result.character)
            ctx.may_bounce = False
            prio = max(0, prio - 1)
        # Unreachable: the second pass cuts in place instead of bouncing.
        raise RuntimeError(f"{backend.name}: prompt shortening did not settle")

    # -- hub operations (app/core/hub_ops.py) --------------------------------
    @staticmethod
    def _hub_attached(hub_stage) -> Optional[Dict[str, Any]]:
        """The collected result of a stage whose job was recorded before a
        restart, or None when the stage has to be submitted normally.

        ``prepare`` is the stage's atomic claim: a recorded job id means
        ATTACH (no routing, no POST, no GPU slot, no master switch — the job
        already ran), a stage the restart caught mid-POST raises
        ``HubJobLost`` (the submission gap). The returned dict carries
        ``blobs`` plus the backend metadata of the job (``files``, ``rig``,
        ``results``, ``backend`` name, ``job_id``, ``route`` meta)."""
        if hub_stage is None:
            return None
        # A job recorded for a character that is retired now is neither collected nor submitted.
        inputs = getattr(getattr(hub_stage, "op", None), "inputs", None) or {}
        require_media_character(str(inputs.get("character") or ""))
        if hub_stage.prepare() != "attach":
            return None
        return hub_stage.collected() or hub_stage.collect()

    @staticmethod
    def _hub_backend(attached: Dict[str, Any]) -> Any:
        """The backend object a collected job ran on (looked up by name)."""
        from app.core.hub_ops import find_backend
        backend = find_backend(attached.get("backend") or "")
        if backend is None:
            raise HubJobLost(f"backend '{attached.get('backend')}' is no longer configured")
        return backend

    @staticmethod
    def _hub_route_hook(hub_stage):
        """``run_routed(on_route=…)`` for a staged run: the routing meta goes
        into the stage record with the job it submits, and the backend about
        to run it right away."""
        if hub_stage is None:
            return None
        from app.imagegen.routing import route_meta
        return lambda route: hub_stage.note_route(route_meta(route), route.backend.name)

    @staticmethod
    def _hub_note_backend(hub_stage, backend) -> None:
        """An explicit pick runs without routing meta — the stage still learns
        which backend runs it."""
        if hub_stage is not None and backend is not None:
            hub_stage.note_route({}, backend.name)

    def generate_video(self, source_image_path: str, action_prompt: str,
                       output_path: str, backend_glob: str = "",
                       character_name: str = "", loras=None,
                       seconds=None, occasion: str = "video",
                       route_out: Optional[Dict[str, Any]] = None,
                       hub_stage=None) -> bool:
        """Renders a video from a still via a MEDIA_TYPE=="video" backend and
        writes the returned MP4 to ``output_path``. Returns True on success.

        Backend: ``backend_glob`` (explicit — exactly that backend, never
        another one, not even when it is cooling down or fails) → otherwise
        the chain of ``occasion`` (image routing, default "video"): a render
        that fails on a chain entry is re-run on the next one
        (``routing.run_routed``).

        ``route_out`` (optional) is filled with ``{"backend", "routing"?,
        "fallback_from"?}`` — ``routing``/``fallback_from`` only for a routed
        render (the meta contract: an explicit pick writes neither).

        LoRAs: with an explicit pick every ``loras`` entry is a pick of the
        animate dialog, so a LoRA the library does not associate with that
        backend raises ``LoraNotAllowedError`` (a bad request, not a failed
        render — it does not collapse into ``False``). A routed render filters
        the list per backend instead (soft half of the gate), so a fallback
        backend never receives a LoRA it does not know.

        ``hub_stage`` (app/core/hub_ops.py): the operation stage this render
        belongs to — its job is recorded on submission, and a job recorded
        before a restart is collected instead of rendered again.
        """
        base_params: Dict[str, Any] = {"source_image_path": source_image_path,
                                       "reference_images": {"frame": source_image_path}}
        if seconds:
            base_params["seconds"] = int(seconds)
        if hub_stage is not None:
            base_params["hub_stage"] = hub_stage

        from app.core.lora_library import (assert_loras_allowed, filter_allowed_loras,
                                           warn_dropped_loras)
        from app.imagegen.routing import NoRouteError, route_meta, run_routed
        attached = self._hub_attached(hub_stage)
        if attached is not None:
            if not attached.get("blobs"):
                return False
            if route_out is not None:
                route_out.update({"backend": attached.get("backend", ""),
                                  **(attached.get("route") or {})})
            from pathlib import Path as _P
            _P(output_path).parent.mkdir(parents=True, exist_ok=True)
            _P(output_path).write_bytes(attached["blobs"][0])
            return True
        primary = None
        if backend_glob.strip():
            primary = self._wait_for_explicit_backend(backend_glob, media="video")
            if not primary:
                logger.warning("generate_video: backend '%s' unavailable — no "
                               "automatic fallback", backend_glob)
                return False
            # An explicit pick with dialog LoRAs: a mismatch is a bad request.
            assert_loras_allowed(primary, loras)

        def _render(b):
            params = dict(base_params)
            if loras:
                if primary is not None:
                    params["lora_inputs"] = loras
                else:
                    kept, dropped = filter_allowed_loras(b, loras)
                    if dropped:
                        warn_dropped_loras(b.name, dropped, character_name)
                    if kept:
                        params["lora_inputs"] = kept

            def _op(bb):
                def _gen():
                    return bb.generate(action_prompt, "", params,
                                       log_meta={"agent_name": character_name,
                                                 "original_prompt": action_prompt,
                                                 "media": "video"})
                return self.run_on_backend_channel(bb, _gen, task_type="video_generation",
                                                   agent_name=character_name)
            return self.run_on_backend(b, _op, character_name=character_name)

        try:
            if primary is not None:
                self._hub_note_backend(hub_stage, primary)
                (result, used), route = _render(primary), None
            else:
                (result, used), route = run_routed(occasion, _render,
                                                   character=character_name, pool=self.pool,
                                                   on_route=self._hub_route_hook(hub_stage))
        except (MediaGenerationDisabled, HubJobLost, BackendBusyError, NoRouteError, GenerationCancelled):
            # Master switch off, lost hub job, load (BackendBusyError), missing
            # route, or cancellation must reach the caller typed instead of
            # collapsing into a generic False.
            raise
        except Exception as e:
            logger.error("generate_video failed: %s", e)
            return False
        if route_out is not None:
            route_out.update({"backend": used.name, **route_meta(route)})
        try:
            from pathlib import Path as _P
            _P(output_path).parent.mkdir(parents=True, exist_ok=True)
            _P(output_path).write_bytes(result[0])
            return True
        except Exception as e:
            logger.error("generate_video: write failed: %s", e)
            return False

    def list_mesh_backends(self) -> List[ImageBackend]:
        """Available img2mesh backends; all produce unrigged source meshes."""
        return [b for b in self.list_available_backends(media="mesh")
                if getattr(b, "category", "") == "img2mesh"]

    def list_shrink_backends(self) -> List[ImageBackend]:
        """Available mesh→mesh backends (``category == "mesh2mesh"``) — the
        reduction aliases behind "Create low variant". The complement of
        ``list_mesh_backends``: the two lists never overlap."""
        return [b for b in self.list_available_backends(media="mesh")
                if getattr(b, "category", "") == MESH2MESH_CATEGORY]

    def list_upscale_backends(self) -> List[ImageBackend]:
        """Dedicated options; ordinary image availability lists exclude these."""
        return [b for b in self.backends if b.instance_enabled and b.available
                and getattr(b, "MEDIA_TYPE", "image") == "image"
                and b.category == "upscale"]

    def upscale_image(self, image_bytes: bytes, *, backend_glob: str = "",
                      character_name: str = "", cache_path=None,
                      hub_stage=None) -> Dict[str, Any]:
        """Run the upscale occasion with optional verified, atomic reference caching.

        ``hub_stage``: the operation stage (app/core/hub_ops.py) — a job
        recorded before a restart is collected and then normalised and cached
        exactly like a fresh result."""
        import io
        import tempfile
        from PIL import Image
        from app.core.timeutils import utc_now_iso
        from app.imagegen.upscale import cache_identity, normalize_output
        from app.imagegen.routing import NoRouteError, route_meta, run_routed, resolve_spec
        if hub_stage is None and not media_generation_enabled():
            raise MediaGenerationDisabled("Media generation is disabled for this world")
        with Image.open(io.BytesIO(image_bytes)) as decoded:
            decoded.load()
            input_size = list(decoded.size)

        def finish(blobs, bb):
            if len(blobs or []) != 1:
                raise ValueError('Upscale must return exactly one image')
            raw, size = normalize_output(blobs[0], bb.max_side)
            if max(size) <= max(input_size):
                raise ValueError('Upscale result is not larger than the input')
            return {'bytes': raw, 'backend': bb.name, 'scale': bb.upscale_scale,
                    'in': input_size, 'out': size, 'cached': False, 'status': 'applied'}

        def store_cache(result, identity):
            image_path = Path(cache_path) if cache_path else None
            if not image_path:
                return
            meta_path = image_path.with_suffix('.json')
            image_path.parent.mkdir(parents=True, exist_ok=True)
            meta = {'identity': identity, 'sha256': hashlib.sha256(result['bytes']).hexdigest(),
                    'in': input_size, 'out': result['out'], 'created_at': utc_now_iso(),
                    'upscale': {k: v for k, v in result.items() if k != 'bytes'}}
            for target, raw in ((image_path, result['bytes']),
                                (meta_path, json.dumps(meta, indent=2).encode())):
                temporary = None
                try:
                    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
                        temporary = Path(handle.name)
                        handle.write(raw)
                    os.replace(temporary, target)
                finally:
                    if temporary is not None:
                        temporary.unlink(missing_ok=True)

        attached = self._hub_attached(hub_stage)
        if attached is not None:
            bb = self._hub_backend(attached)
            result = finish(attached.get("blobs"), bb)
            store_cache(result, cache_identity(image_bytes, bb))
            return {**result, **(attached.get("route") or {})}
        if not media_generation_enabled():
            raise MediaGenerationDisabled("Media generation is disabled for this world")
        primary = None
        if backend_glob.strip():
            _, primary = resolve_spec("upscale", backend_glob, character=character_name, pool=self.pool)
            if primary is None:
                raise ValueError("Selected upscale backend is unavailable — no automatic fallback")

        def render(b):
            identity = cache_identity(image_bytes, b)
            image_path = Path(cache_path) if cache_path else None
            meta_path = image_path.with_suffix('.json') if image_path else None
            if image_path:
                try:
                    meta = json.loads(meta_path.read_text())
                    raw = image_path.read_bytes()
                    with Image.open(io.BytesIO(raw)) as cached:
                        cached.load()
                        valid = cached.format == 'PNG' and cached.mode == 'RGB' and list(cached.size) == meta['out']
                    if (valid and meta.get('identity') == identity and
                            meta.get('sha256') == hashlib.sha256(raw).hexdigest()):
                        return {'bytes': raw, **meta['upscale'], 'cached': True}, b
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            if min(max(input_size) * b.upscale_scale, b.max_side) <= max(input_size):
                return {'bytes': image_bytes, 'backend': b.name, 'scale': b.upscale_scale,
                        'in': input_size, 'out': input_size, 'cached': False,
                        'status': 'skipped', 'reason': 'already large enough'}, b

            params = {'image_bytes': image_bytes}
            if hub_stage is not None:
                params['hub_stage'] = hub_stage

            def op(bb):
                def generate():
                    return finish(bb.generate('', '', params), bb)
                return self.run_on_backend_channel(bb, generate, task_type='image_upscale', agent_name=character_name)
            result, used = self.run_on_backend(b, op, character_name=character_name)
            store_cache(result, identity)
            return result, used

        if primary is not None:
            self._hub_note_backend(hub_stage, primary)
            (result, used), route = render(primary), None
        else:
            (result, used), route = run_routed('upscale', render, character=character_name, pool=self.pool,
                                               on_route=self._hub_route_hook(hub_stage))
        return {**result, **route_meta(route)}

    def estimate_material(self, image_bytes: bytes, *, backend_glob: str = ""
                          ) -> Tuple[List[bytes], ImageBackend]:
        """Estimate PBR material maps (basecolor, normal, height, roughness, ao)
        from one input image via the ``surface_material`` occasion."""
        import io
        from PIL import Image
        from app.imagegen.routing import resolve_spec, run_routed
        if not media_generation_enabled():
            raise MediaGenerationDisabled("Media generation is disabled for this world")
        if not image_bytes:
            raise ValueError("Material estimation requires non-empty image bytes")
        if image_bytes[:8] != b"\x89PNG\r\n\x1a\n":
            with Image.open(io.BytesIO(image_bytes)) as decoded:
                buf = io.BytesIO()
                decoded.convert("RGB").save(buf, format="PNG")
                png_bytes = buf.getvalue()
        else:
            png_bytes = image_bytes

        primary = None
        if backend_glob.strip():
            _, primary = resolve_spec("surface_material", backend_glob, pool=self.pool)
            if primary is None:
                raise ValueError("Selected surface material backend is unavailable — no automatic fallback")

        def render(b):
            params = {"image_bytes": png_bytes}

            def op(bb):
                def generate():
                    blobs = bb.generate("", "", params)
                    if len(blobs or []) != 5:
                        raise ValueError(f"Material backend must return 5 maps, got {len(blobs or [])}")
                    return list(blobs)
                return self.run_on_backend_channel(
                    bb, generate, task_type="surface_material",
                    label=f"Surface material ({bb.name})")
            return self.run_on_backend(b, op)

        if primary is not None:
            result, used = render(primary)
            return result, used
        (result, used), _route = run_routed("surface_material", render, pool=self.pool)
        return result, used

    def list_face_retexture_backends(self) -> List[ImageBackend]:
        """Available projection backends, separate from generation/reduction."""
        return [b for b in self.list_available_backends(media="mesh")
                if getattr(b, "category", "") == "face_retexture"]

    @staticmethod
    def _select_face_retexture_results(files):
        """Accept exactly one corrected GLB and at most one comparison PNG."""
        models = [f for f in files if f.get("mime") == "model/gltf-binary" or
                  (f.get("kind") == "model" and str(f.get("name", "")).lower().endswith(".glb"))]
        images = [f for f in files if f.get("mime") == "image/png"]
        if len(models) != 1:
            raise ValueError("Face retexture must deliver exactly one GLB")
        if len(images) > 1:
            raise ValueError("Face retexture delivered multiple comparison images")
        return models[0], images[0] if images else None

    def generate_face_retexture(self, mesh_path: str, image_bytes: bytes,
                               output_dir: str, params=None, backend_glob: str = "",
                               character_name: str = "", hub_stage=None) -> Dict[str, Any]:
        """Submit projection on its own channel, capturing worker-local provenance.

        ``hub_stage``: the operation stage (app/core/hub_ops.py) — a job
        recorded before a restart is collected instead of submitted."""
        from app.imagegen.routing import NoRouteError, route_meta, run_routed, resolve_spec
        from app.imagegen.base import GatewayRejectedError
        request = dict(params or {})
        request.update(source_model_path=mesh_path, reference_image_bytes=image_bytes)
        if hub_stage is not None:
            request["hub_stage"] = hub_stage
        attached = self._hub_attached(hub_stage)
        if attached is not None:
            files, blobs = list(attached.get("files") or []), list(attached.get("blobs") or [])
            if not blobs:
                raise GatewayRejectedError("Face retexture job returned no corrected mesh")
            if len(files) != len(blobs):
                raise GatewayRejectedError("Face retexture results have incomplete metadata")
            result = {"files": [dict(f, blob=raw) for f, raw in zip(files, blobs)],
                      "job_id": attached.get("job_id", "")}
            stored = self._store_face_retexture(result, output_dir, attached.get("backend", ""),
                                               attached.get("route") or {})
            if hub_stage is not None:
                stored['photo_application'] = hub_stage.op.state.get('face_photo_application') or {}
            return stored
        primary = None
        if backend_glob.strip():
            _, primary = resolve_spec("face_retexture", backend_glob,
                                      character=character_name, pool=self.pool)
            if primary is None:
                raise ValueError("Selected face retexture backend is unavailable — no automatic fallback")

        def render(b):
            def op(bb):
                def generate():
                    actual_request = dict(request)
                    photo_keys = {'light_balance', 'tone_match', 'brightness'}
                    application = {}
                    if photo_keys & request.keys():
                        supports = getattr(bb, 'photo_controls_supported', None)
                        if callable(supports) and supports():
                            application = {'applied_on': 'hub'}
                        else:
                            for key in photo_keys:
                                actual_request.pop(key, None)
                            application = {'applied_on': 'none', 'reason':
                                           'The running face backend does not declare all hub photo controls.'}
                        if hub_stage is not None:
                            hub_stage.op.update_state(lambda st: st.update(face_photo_application=application))
                    if 'skin_recolor' in actual_request:
                        supports_skin = getattr(bb, 'skin_recolor_supported', None)
                        if not (application.get('applied_on') == 'hub' and callable(supports_skin) and supports_skin()):
                            from app.core.face_photo_adjust import SKIN_RECOLOR_UNSUPPORTED
                            actual_request.pop('skin_recolor', None)
                            application['skin_recolor'] = {'status': 'unsupported', 'reason': SKIN_RECOLOR_UNSUPPORTED}
                        if hub_stage is not None:
                            hub_stage.op.update_state(lambda st: st.update(face_photo_application=application))
                    from app.imagegen.base import GatewayJobFailed
                    try:
                        blobs = bb.generate("", "", actual_request,
                                            log_meta={"agent_name": character_name, "media": "mesh"})
                    except GatewayJobFailed as e:
                        # A failed job stays what an empty one always was here (no cooldown), with its cause.
                        raise GatewayRejectedError(f"Face retexture job returned no corrected mesh: {e}") from e
                    if not blobs:
                        raise GatewayRejectedError("Face retexture job returned no corrected mesh")
                    files = list(getattr(bb, "last_result_files", []) or [])
                    if len(files) != len(blobs):
                        raise GatewayRejectedError("Face retexture results have incomplete metadata")
                    return {"files": [dict(f, blob=raw) for f, raw in zip(files, blobs)],
                            "job_id": getattr(bb, "last_job_id", ""),
                            'photo_application': getattr(bb, 'last_photo_application', {}) or application}
                return self.run_on_backend_channel(bb, generate, task_type="mesh_generation",
                                                   agent_name=character_name)
            return self.run_on_backend(b, op, character_name=character_name)
        if primary is not None:
            self._hub_note_backend(hub_stage, primary)
            (result, used), route = render(primary), None
        else:
            (result, used), route = run_routed("face_retexture", render,
                                              character=character_name, pool=self.pool,
                                              on_route=self._hub_route_hook(hub_stage))
        stored = self._store_face_retexture(result, output_dir, used.name, route_meta(route))
        stored['photo_application'] = result.get('photo_application') or {}
        return stored

    def _store_face_retexture(self, result: Dict[str, Any], output_dir: str,
                              backend_name: str, route: Dict[str, Any]) -> Dict[str, Any]:
        """Write the corrected GLB (+ comparison PNG) of a projection job —
        shared by a fresh run and a job collected after a restart."""
        model, compare = self._select_face_retexture_results(result["files"])
        directory = Path(output_dir)
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / "corrected.glb"
        target.write_bytes(model["blob"])
        compare_path = directory / "comparison.png" if compare else None
        if compare_path:
            compare_path.write_bytes(compare["blob"])
        return {"ok": True, "path": str(target),
                "compare_path": str(compare_path) if compare_path else "",
                "backend": backend_name, "job_id": result["job_id"],
                "result_sha256": model.get("sha256") or hashlib.sha256(model["blob"]).hexdigest(),
                "result_url": model.get("url", ""), **route}

    def list_hair_backends(self) -> List[ImageBackend]:
        """Available img2hair backends (HairDeck) — the complement of
        ``list_mesh_backends``: the two lists never overlap."""
        return [b for b in self.list_available_backends(media="mesh")
                if getattr(b, "category", "") == HAIR_CATEGORY]

    def generate_hair(self, image_path: str, output_dir: str, *,
                      backend_glob: str = "", character_name: str = "",
                      params: Optional[Dict[str, Any]] = None,
                      hub_stage=None) -> Dict[str, Any]:
        """Hair cards from ONE character image on the ``hair_mesh`` occasion
        (an img2hair backend, e.g. the HairDeck alias), on its backend channel.

        ``params``: per-job values for the backend — ``seed`` (sent as the
        alias param ``seed``) and optionally ``mesh_name`` (the subject prefix
        of the unique ``input_name``; default ``<character>_hair``). Every
        other alias param comes from the backend entry's ``extra_params`` —
        or from ``extra_params`` of the job, which then stand in their place
        (another seed of a job made with other settings).

        Every delivered file is written as ``<output_dir>/<gateway name>``;
        a name that is not a plain file name is refused (ValueError) before
        anything is written. Returns ``{"files": [{"name", "mime", "path"}],
        "backend", "route", "job_id"}`` with the files in the gateway's order.

        An explicit ``backend_glob`` never falls back. ``hub_stage``
        (app/core/hub_ops.py): a job recorded before a restart is collected
        and stored exactly like a fresh one, without a new submission."""
        from app.imagegen.routing import run_routed
        return self._image_hair_job("hair_mesh", "Hair", "hair", image_path, output_dir,
                                    lambda render, **kw: run_routed("hair_mesh", render, **kw),
                                    backend_glob=backend_glob, character_name=character_name,
                                    params=params, hub_stage=hub_stage)

    def list_strand_image_backends(self) -> List[ImageBackend]:
        """Available img2strands backends (SAFE-Hair) — disjoint from every
        other mesh list."""
        return [b for b in self.list_available_backends(media="mesh")
                if getattr(b, "category", "") == STRANDS_IMAGE_CATEGORY]

    def generate_strands_from_image(self, image_path: str, output_dir: str, *,
                                    backend_glob: str = "", character_name: str = "",
                                    params: Optional[Dict[str, Any]] = None,
                                    hub_stage=None) -> Dict[str, Any]:
        """Hair strands from ONE character image on the ``hair_strands_image``
        occasion (an img2strands backend, e.g. the SAFE-Hair alias), on its
        backend channel — the image counterpart of ``generate_strands``.

        ``params``: per-job values — ``seed``, ``alias_params`` (a dict of
        alias params of THIS job, e.g. the hairstyle's own options; sent where
        the alias declares the name, over the backend entry's ``extra_params``)
        and optionally ``mesh_name`` (default ``<character>_safehair``).

        The alias delivers ``<input_name>.npz`` (the strands, no head file),
        ``info.json`` and a few companions; files, return value, the explicit
        ``backend_glob`` and ``hub_stage`` are those of ``generate_hair``.
        ``app/core/strand_file.py`` reads them."""
        from app.imagegen.routing import run_routed
        return self._image_hair_job("hair_strands_image", "Strand", "safehair", image_path, output_dir,
                                    lambda render, **kw: run_routed("hair_strands_image", render, **kw),
                                    backend_glob=backend_glob, character_name=character_name,
                                    params=params, hub_stage=hub_stage)

    def _image_hair_job(self, occasion: str, label: str, subject: str, image_path: str,
                        output_dir: str, routed, *, backend_glob: str, character_name: str,
                        params: Optional[Dict[str, Any]], hub_stage) -> Dict[str, Any]:
        """One image-in hair job on ``occasion`` (``generate_hair``,
        ``generate_strands_from_image``): ``label`` names the job kind in
        errors, ``subject`` the default ``input_name`` suffix, ``routed(render,
        **kw)`` the caller's ``run_routed`` on its occasion (the occasion stays
        a literal at each public method)."""
        from app.imagegen.base import GatewayRejectedError
        from app.imagegen.routing import resolve_spec, route_meta
        attached = self._hub_attached(hub_stage)
        if attached is not None:
            files, blobs = list(attached.get("files") or []), list(attached.get("blobs") or [])
            if not blobs:
                raise GatewayRejectedError(f"{label} job returned no files")
            if len(files) != len(blobs):
                raise GatewayRejectedError(f"{label} job results have incomplete metadata")
            return self._store_hair_files([dict(f, blob=raw) for f, raw in zip(files, blobs)],
                                          output_dir, attached.get("backend", ""),
                                          dict(attached.get("route") or {}),
                                          attached.get("job_id", ""), label=label.lower())
        if not Path(image_path).is_file():
            raise FileNotFoundError(f"{label.lower()} input image not found: {image_path}")
        request: Dict[str, Any] = dict(params or {})
        subject = str(request.pop("mesh_name", "") or "").strip() \
            or (f"{character_name}_{subject}" if character_name else subject)
        request.update(source_image_path=str(image_path),
                       mesh_name=_unique_mesh_name(subject))
        if hub_stage is not None:
            request["hub_stage"] = hub_stage
        primary = None
        if backend_glob.strip():
            _, primary = resolve_spec(occasion, backend_glob,
                                      character=character_name, pool=self.pool)
            if primary is None:
                raise ValueError(f"Selected {label.lower()} backend is unavailable — no automatic fallback")

        def render(b):
            def op(bb):
                def generate():
                    from app.imagegen.base import GatewayJobFailed
                    try:
                        blobs = bb.generate("", "", dict(request),
                                            log_meta={"agent_name": character_name, "media": "mesh"})
                    except GatewayJobFailed as e:
                        # A failed job stays what an empty one always was here (no cooldown), with its cause.
                        raise GatewayRejectedError(f"{label} job returned no files: {e}") from e
                    if not blobs:
                        raise GatewayRejectedError(f"{label} job returned no files")
                    # Read on THIS (channel worker) thread: last_result_files is
                    # thread-local, see generate_mesh.
                    files = list(getattr(bb, "last_result_files", []) or [])
                    if len(files) != len(blobs):
                        raise GatewayRejectedError(f"{label} job results have incomplete metadata")
                    return {"files": [dict(f, blob=raw) for f, raw in zip(files, blobs)],
                            "job_id": getattr(bb, "last_job_id", "")}
                return self.run_on_backend_channel(bb, generate, task_type="mesh_generation",
                                                   agent_name=character_name)
            return self.run_on_backend(b, op, character_name=character_name)

        if primary is not None:
            self._hub_note_backend(hub_stage, primary)
            (result, used), route = render(primary), None
        else:
            (result, used), route = routed(render,
                                               character=character_name, pool=self.pool,
                                               on_route=self._hub_route_hook(hub_stage))
        return self._store_hair_files(result["files"], output_dir, used.name,
                                      route_meta(route), result.get("job_id", ""), label=label.lower())

    def list_strand_backends(self) -> List[ImageBackend]:
        """Available txt2hair backends (HAAR) — disjoint from both
        ``list_mesh_backends`` and ``list_hair_backends``."""
        return [b for b in self.list_available_backends(media="mesh")
                if getattr(b, "category", "") == STRANDS_CATEGORY]

    def generate_strands(self, prompt: str, output_dir: str, *,
                         backend_glob: str = "", character_name: str = "",
                         params: Optional[Dict[str, Any]] = None,
                         hub_stage=None) -> Dict[str, Any]:
        """Hair strands from TEXT on the ``hair_strands`` occasion (a txt2hair
        backend, e.g. the HAAR alias), on its backend channel — the text
        counterpart of ``generate_hair``. A params-only job: the prompt goes
        out as ``input_prompt``, no image and no file is sent.

        ``params``: per-job values — ``seed`` and optionally ``mesh_name``
        (the subject prefix of the unique ``input_name``; default
        ``<character>_haar``). Every other alias param comes from the backend
        entry's ``extra_params``.

        The alias delivers ``<input_name>_strands.npy``,
        ``<input_name>_head.obj`` and ``info.json`` (spec 2026-11-13-strand-hair
        § 6.3.3); each is written as ``<output_dir>/<gateway name>``, and a
        name that is not a plain file name is refused (ValueError) before
        anything is written. Returns ``{"files": [{"name", "mime", "path"}],
        "backend", "route", "job_id"}`` in the gateway's order.
        ``app/core/strand_file.py`` reads them.

        An explicit ``backend_glob`` never falls back. ``hub_stage``
        (app/core/hub_ops.py): a job recorded before a restart is collected
        and stored exactly like a fresh one, without a new submission."""
        from app.imagegen.base import GatewayRejectedError
        from app.imagegen.routing import resolve_spec, route_meta, run_routed
        attached = self._hub_attached(hub_stage)
        if attached is not None:
            files, blobs = list(attached.get("files") or []), list(attached.get("blobs") or [])
            if not blobs:
                raise GatewayRejectedError("Strand job returned no files")
            if len(files) != len(blobs):
                raise GatewayRejectedError("Strand job results have incomplete metadata")
            return self._store_hair_files([dict(f, blob=raw) for f, raw in zip(files, blobs)],
                                          output_dir, attached.get("backend", ""),
                                          dict(attached.get("route") or {}),
                                          attached.get("job_id", ""), label="strand")
        if not media_generation_enabled():
            raise MediaGenerationDisabled("Media generation is disabled for this world")
        prompt = str(prompt or "").strip()
        if not prompt:
            raise ValueError("A strand job needs the hairstyle's text")
        request: Dict[str, Any] = dict(params or {})
        subject = str(request.pop("mesh_name", "") or "").strip() \
            or (f"{character_name}_haar" if character_name else "haar")
        request.update(prompt=prompt, mesh_name=_unique_mesh_name(subject))
        if hub_stage is not None:
            request["hub_stage"] = hub_stage
        primary = None
        if backend_glob.strip():
            _, primary = resolve_spec("hair_strands", backend_glob,
                                      character=character_name, pool=self.pool)
            if primary is None:
                raise ValueError("Selected strand backend is unavailable — no automatic fallback")

        def render(b):
            def op(bb):
                def generate():
                    from app.imagegen.base import GatewayJobFailed
                    try:
                        blobs = bb.generate(prompt, "", dict(request),
                                            log_meta={"agent_name": character_name, "media": "mesh"})
                    except GatewayJobFailed as e:
                        # A failed job stays what an empty one is here (no cooldown), with its cause.
                        raise GatewayRejectedError(f"Strand job returned no files: {e}") from e
                    if not blobs:
                        raise GatewayRejectedError("Strand job returned no files")
                    # Read on THIS (channel worker) thread: last_result_files is
                    # thread-local, see generate_mesh.
                    files = list(getattr(bb, "last_result_files", []) or [])
                    if len(files) != len(blobs):
                        raise GatewayRejectedError("Strand job results have incomplete metadata")
                    return {"files": [dict(f, blob=raw) for f, raw in zip(files, blobs)],
                            "job_id": getattr(bb, "last_job_id", "")}
                return self.run_on_backend_channel(bb, generate, task_type="mesh_generation",
                                                   agent_name=character_name)
            return self.run_on_backend(b, op, character_name=character_name)

        if primary is not None:
            self._hub_note_backend(hub_stage, primary)
            (result, used), route = render(primary), None
        else:
            (result, used), route = run_routed("hair_strands", render,
                                               character=character_name, pool=self.pool,
                                               on_route=self._hub_route_hook(hub_stage))
        return self._store_hair_files(result["files"], output_dir, used.name,
                                      route_meta(route), result.get("job_id", ""),
                                      label="strand")

    @staticmethod
    def _store_hair_files(files: List[Dict[str, Any]], output_dir: str, backend_name: str,
                          route: Dict[str, Any], job_id: str, *,
                          label: str = "hair") -> Dict[str, Any]:
        """Write every file of a hair (or strand) job under its gateway name —
        shared by a fresh run and a job collected after a restart. The names
        are checked first (plain file name, no duplicates, resolved inside
        ``output_dir``) so a hostile or broken name writes nothing at all.
        ``label`` names the job kind in the error."""
        directory = Path(output_dir)
        root = directory.resolve()
        targets: List[Path] = []
        for f in files:
            name = str(f.get("name") or "")
            if (not _SAFE_RESULT_NAME.fullmatch(name) or name in (".", "..")
                    or Path(name).name != name):
                raise ValueError(f"{label} job delivered an unusable file name: {name!r}")
            target = directory / name
            if target.resolve().parent != root or target in targets:
                raise ValueError(f"{label} job delivered an unusable file name: {name!r}")
            targets.append(target)
        directory.mkdir(parents=True, exist_ok=True)
        out: List[Dict[str, str]] = []
        for f, target in zip(files, targets):
            tmp = target.with_name(f".{target.name}.part")
            tmp.write_bytes(f["blob"])
            os.replace(tmp, target)
            out.append({"name": target.name, "mime": str(f.get("mime") or ""),
                        "path": str(target)})
        return {"files": out, "backend": backend_name, "route": route, "job_id": job_id}

    def generate_mesh(self, source_image_path: str, output_path: str,
                      backend_glob: str = "", character_name: str = "",
                      mesh_name: str = "", face_num=None, texture_size=None,
                      view_images: Optional[Dict[str, str]] = None,
                      lod_faces=None, occasion: str = "", *,
                      view_body: str = "humanoid",
                      material: str = "", alpha: str = "",
                      hub_stage=None) -> Dict[str, Any]:
        """Generates a 3D model from one or more views via a MEDIA_TYPE=="mesh"
        backend.

        ``material`` and ``alpha`` request material and basecolor-alpha modes
        only from aliases declaring those params; empty means the alias default.

        ``source_image_path`` is the required main image: front for a
        humanoid, left profile for an animal (``view_body``). ``view_images``
        carries raw optional front/back/left/right paths. The actually chosen
        alias decides which views travel: multi-slot animals use head-on as
        front (or main when missing) and main as left; single-slot animals
        use main alone and return ``single_view: true``. Humanoids keep main
        as front, with optional back/left/right views.

        Characters select mesh_humanoid or mesh_creature explicitly and
        submit their required rig in a second job.
        Combined image-to-rig aliases are rejected.

        An explicit ``backend_glob`` never falls back and must fit the
        occasion. Otherwise the central occasion resolver picks the backend
        before rendering; only BackendFailedError retries its configured chain.
        BackendBusyError and NoRouteError propagate unchanged.

        The main GLB is retained. Character mesh occasions also retain a
        delivered basecolor as PNG for the standalone generic rig stage.
        Embedded basecolor extraction is handled by generate_rig when needed.

        ``lod_faces`` (one target triangle count or several) additionally asks
        for reduced STAGES of the same model, baked from the same views in the
        SAME job (mesh-client-spec § 3.2) — only aliases that declare the param
        get it. The stages are handed back as BYTES in ``stages`` (each with
        the requested ``faces`` from its file name) because they belong into
        the caller's gallery, not next to the main file: one generation can
        thus fill a full+low pair.

        Returns {"ok", "path", "texture_path", "format", "rig", "filename",
        "backend", "stages"} plus, for a routed render, ``routing`` and (when
        it ran behind the intended chain entry) ``fallback_from``
        (``routing.route_meta``); ``{"ok": False, "error"}`` on a failure.

        ``hub_stage`` (app/core/hub_ops.py): the operation stage of this run —
        its job is recorded on submission, and a job recorded before a
        restart is collected and stored exactly like a fresh one.
        """
        # Preserve raw views until the chosen backend knows its alias slots.
        refs = {v: str(p).strip() for v, p in (view_images or {}).items()
                if p and str(p).strip()}
        params: Dict[str, Any] = {
            "source_image_path": source_image_path,
            "reference_images": refs,
            "view_body": view_body,
            # NEVER the bare subject id: the stages of a run live under this
            # name on the backend and a repeat would drag the older ones along
            # (§ 3.2). The subject stays the prefix, so the delivered file
            # names still say what they belong to.
            "mesh_name": _unique_mesh_name(mesh_name or character_name),
        }
        if face_num:
            params["face_num"] = int(face_num)
        if lod_faces:
            params["lod_faces"] = lod_faces
        # Forwarded to the alias ONLY when it declares a texture-size param
        # (see openai_mesh) — plumbed through now, live once the gateway
        # chains expose it.
        if texture_size:
            params["texture_size"] = int(texture_size)
        if material:
            params["material"] = material
        if alpha:
            params["alpha"] = alpha
        if hub_stage is not None:
            params["hub_stage"] = hub_stage

        from app.imagegen.routing import NoRouteError, route_meta, run_routed
        attached = self._hub_attached(hub_stage)
        primary = None
        if attached is None and backend_glob.strip():
            primary = self._wait_for_explicit_backend(backend_glob, media="mesh")
            if not primary:
                # An explicit pick is never routed elsewhere: a wrong alias
                # binds unusably (splat aliases have no UVs), and a multi-view
                # request would silently lose its extra views. Say so instead
                # of rendering somewhere else (generate_video does the same).
                logger.warning("generate_mesh: backend '%s' unavailable — no "
                               "automatic fallback", backend_glob)
                return {"ok": False, "error": f"mesh backend '{backend_glob}' unavailable"}
            from app.imagegen.occasions import backend_fits
            from app.imagegen.routing import describe_backend
            occ = occasion or "mesh_object"
            if not backend_fits(occ, describe_backend(primary)):
                return {"ok": False, "error": f"mesh backend '{primary.name}' has the wrong category"}

        def _render(b):
            def _op(bb):
                def _gen():
                    blobs = bb.generate("", "", params,
                                        log_meta={"agent_name": character_name,
                                                  "original_prompt": "",
                                                  "media": "mesh"})
                    # Capture the delivered file metadata ON THIS THREAD: the
                    # channel runs _gen on a queue worker and last_result_files
                    # is thread-local — read later from the caller thread it
                    # is empty (that once mislabeled a delivered GLB as .fbx
                    # and the viewer's FBXLoader died on "cannot find the
                    # version number").
                    meta = list(getattr(bb, "last_result_files", []) or [])
                    return {"blobs": blobs, "files": meta,
                            "single_view": bool(getattr(bb, "last_single_view", False))} if blobs else []
                return self.run_on_backend_channel(bb, _gen, task_type="mesh_generation",
                                                   agent_name=character_name)
            # Busy (no cooldown) vs. defect (cooldown + BackendFailedError,
            # which run_routed re-runs on the next chain entry) is decided by
            # the runner.
            return self.run_on_backend(b, _op, character_name=character_name)

        if attached is not None:
            result = {"blobs": attached.get("blobs") or [], "files": attached.get("files") or [],
                      "single_view": bool(attached.get("single_view"))}
            used_name, routed = attached.get("backend", ""), dict(attached.get("route") or {})
        else:
            try:
                if primary is not None:
                    self._hub_note_backend(hub_stage, primary)
                    (result, used), route = _render(primary), None
                else:
                    occ = occasion or "mesh_object"
                    (result, used), route = run_routed(occ, _render, character=character_name,
                                                       pool=self.pool,
                                                       on_route=self._hub_route_hook(hub_stage))
            except (MediaGenerationDisabled, BackendBusyError, NoRouteError, HubJobLost):
                # Master switch, not a failed generation — see generate_video.
                raise
            except Exception as e:
                logger.error("generate_mesh failed: %s", e)
                return {"ok": False, "error": str(e)}
            used_name, routed = getattr(used, "name", ""), route_meta(route)
        files: List[Dict[str, Any]] = [dict(f, blob=b) for f, b
                                       in zip(result["files"], result["blobs"])]
        out = self._store_mesh_files(files, "none", output_path, used_name)
        # Retain the mesh-stage basecolor when provided: a standalone generic
        # rigger returns only FBX, so its texture must come from this stage.
        if out.get("ok") and occasion in ("mesh_humanoid", "mesh_creature"):
            _, texture, _ = _split_mesh_files(files, "generic")
            if texture is not None:
                from app.core.mesh_source import png_basecolor
                tex_path = Path(out["path"]).with_suffix(".png")
                tex_path.write_bytes(png_basecolor(texture["blob"]))
                out["texture_path"] = str(tex_path)
        if out.get("ok"):
            if result.get("single_view"):
                out["single_view"] = True
            out.update(routed)
        return out

    def transition_backends(self) -> List[Dict[str, Any]]:
        """The models the Poses dialog offers: every backend of the
        ``pose_transition`` chain, in chain order, with its live state."""
        from app.imagegen.routing import chain_candidates
        return [{"name": b.name, "available": bool(b.available) and not b.in_cooldown(),
                 "motion_meta": dict(getattr(b, "motion_meta", {}) or {})}
                for b, _pos, _spec in chain_candidates("pose_transition", pool=self.pool)]

    def resolve_transition_backend(self, name: str = ""):
        """The ``Route`` one transition job runs on. Empty = Auto (the
        routed chain); a name = exactly that backend, which must be a usable
        member of the ``pose_transition`` chain — no fallback to Auto
        (``ValueError`` with the reason)."""
        from app.imagegen.routing import Route, chain_candidates, resolve_image_route
        name = (name or "").strip()
        if not name:
            return resolve_image_route("pose_transition", probe=True, pool=self.pool)
        for b, pos, spec in chain_candidates("pose_transition", pool=self.pool):
            if b.name != name:
                continue
            probes.ensure_checked([b])
            if b.in_cooldown() or not (b.available or b.check_availability()):
                raise ValueError(f"animation backend '{name}' is unavailable right now")
            return Route("pose_transition", b, pos, spec, spec, pos, [])
        raise ValueError(f"'{name}' is not an animation backend of the pose_transition chain")

    @staticmethod
    def _transition_variants(blobs):
        import json
        values = [json.loads(b) for b in blobs]
        for value in values:
            if "bvh" in value:
                value["bvh"] = value["bvh"].encode("utf-8")
        return values

    def generate_motion_transition(self, files, params_json, *, route, should_cancel=None,
                                   on_job_id=None, label="", hub_stage=None):
        """Run once on the backend channel, or collect the recorded hub job."""
        attached = self._hub_attached(hub_stage)
        if attached is not None:
            return {"variants": self._transition_variants(attached["blobs"]),
                    "backend": attached.get("backend", ""), "job_id": attached.get("job_id", "")}
        if route is None:
            raise ValueError("a transition run needs a route")
        backend = route.backend
        params = {"files": files, "params_json": params_json, "should_cancel": should_cancel,
                  "on_job_id": (lambda jid: on_job_id(jid, backend.name)) if on_job_id else None}
        if hub_stage is not None:
            from app.imagegen.routing import route_meta
            params["hub_stage"] = hub_stage
            hub_stage.note_route(route_meta(route), backend.name)
        def operation(bb):
            def generate():
                if should_cancel and should_cancel():
                    return {"cancelled": GenerationCancelled("cancelled before submission")}
                try:
                    blobs = bb.generate("", "", params, log_meta=None)
                except GenerationCancelled as exc:
                    return {"cancelled": exc}
                return {"variants": self._transition_variants(blobs),
                        "backend": bb.name, "job_id": bb.last_job_id}
            return self.run_on_backend_channel(bb, generate, task_type="pose_transition",
                                               label=label or backend.name)
        result, _used = self.run_on_backend(backend, operation)
        if "cancelled" in result:
            raise result["cancelled"]
        return result

    def resolve_cloth_drape_backend(self):
        """Resolve the optional ``cloth_drape`` route (returns None when unrouted or unavailable)."""
        from app.imagegen.routing import NoRouteError, resolve_image_route
        try:
            return resolve_image_route("cloth_drape", probe=True, pool=self.pool)
        except NoRouteError:
            return None

    def generate_cloth_drape(self, scene_bytes: bytes, params_json: str, *, route=None,
                             should_cancel=None, on_job_id=None, label: str = ""):
        """Run one neural cloth-drape job on the routed backend channel.

        Returns ``{"positions": np.ndarray, "metrics": dict, "backend": str, "job_id": str}``.
        """
        from app.imagegen.backends.openai_cloth_drape import decode_drape_positions
        if route is None:
            route = self.resolve_cloth_drape_backend()
        if route is None:
            from app.imagegen.routing import NoRouteError
            raise NoRouteError("cloth_drape", "no cloth_drape backend configured")
        backend = route.backend
        params = {
            "scene_bytes": scene_bytes,
            "params_json": params_json,
            "should_cancel": should_cancel,
            "on_job_id": (lambda jid: on_job_id(jid, backend.name)) if on_job_id else None,
        }

        def operation(bb):
            def generate():
                if should_cancel and should_cancel():
                    return {"cancelled": GenerationCancelled("cancelled before submission")}
                try:
                    blobs = bb.generate("", "", params, log_meta=None)
                except GenerationCancelled as exc:
                    return {"cancelled": exc}
                if not blobs:
                    raise RuntimeError("cloth drape backend returned empty result")
                payload = json.loads(blobs[0])
                return {
                    "positions": decode_drape_positions(payload),
                    "metrics": payload.get("metrics") or {},
                    "payload": payload,
                    "backend": bb.name,
                    "job_id": bb.last_job_id,
                }
            return self.run_on_backend_channel(bb, generate, task_type="cloth_drape",
                                               label=label or backend.name)

        result, _used = self.run_on_backend(backend, operation)
        if "cancelled" in result:
            raise result["cancelled"]
        return result

    def animation_backends(self) -> List[Dict[str, Any]]:
        """The models the Poses dialog offers: every backend of the
        ``pose_animation`` chain, in chain order, with its live state."""
        from app.imagegen.routing import chain_candidates
        return [{"name": b.name, "available": bool(b.available) and not b.in_cooldown(),
                 "motion_meta": dict(getattr(b, "motion_meta", {}) or {})}
                for b, _pos, _spec in chain_candidates("pose_animation", pool=self.pool)]

    def resolve_animation_backend(self, name: str = ""):
        """The ``Route`` one pose-animation job runs on. Empty = Auto (the
        routed chain); a name = exactly that backend, which must be a usable
        member of the ``pose_animation`` chain — no fallback to Auto
        (``ValueError`` with the reason)."""
        from app.imagegen.routing import Route, chain_candidates, resolve_image_route
        name = (name or "").strip()
        if not name:
            return resolve_image_route("pose_animation", probe=True, pool=self.pool)
        for b, pos, spec in chain_candidates("pose_animation", pool=self.pool):
            if b.name != name:
                continue
            probes.ensure_checked([b])
            if b.in_cooldown() or not (b.available or b.check_availability()):
                raise ValueError(f"animation backend '{name}' is unavailable right now")
            return Route("pose_animation", b, pos, spec, spec, pos, [])
        raise ValueError(f"'{name}' is not an animation backend of the pose_animation chain")

    def generate_mesh_animation(self, source_model_path: str, captions: List[str], seed: int, *,
                                route, variants: int = 1,
                                should_cancel: Optional[Callable[[], bool]] = None,
                                on_job_id: Optional[Callable[[str, str], None]] = None,
                                label: str = "", hub_stage=None) -> Dict[str, Any]:
        """One motion run on ``route`` (from ``resolve_animation_backend``). No
        re-run on another chain entry: a second run would be a second GPU job
        (spec §6). ``blobs`` are the verified variants, ``results`` the
        backend's verdict per delivered result (failed ones with a reason).

        ``hub_stage`` (app/core/hub_ops.py): a job recorded before a restart
        is collected instead — then ``route`` may be None.
        """
        from app.imagegen.routing import route_meta
        # A motion job recorded before a restart is collected FIRST — no route
        # is needed (``route`` may be None then) and no availability check
        # may throw away a result the hub still holds.
        attached = self._hub_attached(hub_stage)
        if attached is not None:
            blobs = list(attached.get("blobs") or [])
            results = list(attached.get("results") or [])
            if not blobs:
                return {"ok": False, "error": "animation backend returned no usable variant",
                        "results": results}
            return {"ok": True, "blobs": blobs, "results": results,
                    "backend": attached.get("backend", ""), "job_id": attached.get("job_id", ""),
                    **(attached.get("route") or {})}
        if route is None:
            raise ValueError("an animation run needs a route")
        backend = route.backend
        # Checked before the channel handoff: an invalid request is the caller's
        # error and must never put a healthy backend on cooldown.
        limit = int((getattr(backend, "motion_meta", None) or {}).get("max_variants", 4))
        if isinstance(variants, bool) or not isinstance(variants, int) or not 1 <= variants <= limit:
            raise ValueError(f"variants must be an integer 1..{limit}")
        params = {"source_model_path": source_model_path, "captions": list(captions),
                  "seed": int(seed), "variants": variants, "should_cancel": should_cancel,
                  "on_job_id": (lambda job_id: on_job_id(job_id, backend.name)) if on_job_id else None}
        if hub_stage is not None:
            params["hub_stage"] = hub_stage
            hub_stage.note_route(route_meta(route), backend.name)

        def _op(bb):
            def _gen():
                # The pool treats exceptions and empty results as defects. Carry
                # cancellation and empty blobs through it without a cooldown.
                # The verdicts and job ID are thread-local on the backend, so they
                # are read here, on the channel worker that ran the job.
                from app.imagegen.base import GatewayJobFailed
                try:
                    if should_cancel and should_cancel():
                        raise GenerationCancelled("cancelled before submission")
                    blobs = bb.generate("", "", params, log_meta=None)
                    return {"blobs": blobs, "results": list(getattr(bb, "last_result_meta", []) or []),
                            "job_id": getattr(bb, "last_job_id", "")}
                except GenerationCancelled as e:
                    return {"cancelled": e}
                except GatewayJobFailed as e:
                    # A failed job is carried like empty blobs (no cooldown), with the gateway's words.
                    return {"blobs": [], "results": list(getattr(bb, "last_result_meta", []) or []),
                            "job_id": getattr(bb, "last_job_id", ""), "error": str(e)}
            return self.run_on_backend_channel(bb, _gen, task_type="pose_animation",
                                               label=label or bb.name)
        try:
            result, used = self.run_on_backend(backend, _op)
            if "cancelled" in result:
                raise result["cancelled"]
        except (MediaGenerationDisabled, BackendBusyError, GenerationCancelled, HubJobLost):
            raise
        except Exception as e:
            logger.error("generate_mesh_animation failed: %s", e)
            return {"ok": False, "error": str(e), "results": []}
        if not result["blobs"]:
            return {"ok": False, "error": result.get("error") or "animation backend returned no usable variant",
                    "results": result["results"]}
        return {"ok": True, "blobs": list(result["blobs"]), "results": result["results"],
                "backend": used.name, "job_id": result["job_id"], **route_meta(route)}

    def generate_rig(self, mesh_path: str, output_path: str, rig: str,
                     backend_glob: str = "", character_name: str = "",
                     basecolor_path: str = "", rig_options: Optional[dict] = None,
                     hub_stage=None) -> Dict[str, Any]:
        """Run a standalone rigger after the caller's mesh channel job ended.

        ``hub_stage`` (app/core/hub_ops.py): a rig job recorded before a
        restart is collected, checked for the required rig and stored like a
        fresh one; a wrong rig is then a plain failure, never a re-run."""
        from app.imagegen.occasions import backend_fits
        from app.imagegen.routing import describe_backend, route_meta, run_routed
        from app.core.mesh_source import source_basecolor, fbx_basecolor, validate_source
        occasion = {"mixamo": "rig_humanoid", "generic": "rig_creature"}.get(rig)
        if not occasion:
            raise ValueError(f"unsupported rig '{rig}'")
        source = Path(mesh_path)
        size = source.stat().st_size
        if size > MESH_UPLOAD_MAX_BYTES:
            return {"ok": False, "error": "source mesh exceeds the 64 MB upload limit (HTTP 413); no rig job submitted"}
        source_bytes = source.read_bytes()
        verdict = validate_source(source_bytes)
        source_error = "; ".join(verdict.get("errors") or []) if not verdict.get("ok") else ""
        if source_error and (rig != "generic" or not validate_source(
                source_bytes, require_texture=False).get("ok")):
            return {"ok": False, "error": source_error}
        texture = None
        source_texture = None
        texture_error = ""
        texture_io_error = None
        if rig == "generic":
            try:
                source_texture = source_basecolor(source, basecolor_path)
                texture = fbx_basecolor(source_texture)
            except ValueError as exc:
                texture_error = str(exc)
            except FileNotFoundError as exc:
                # Only a missing separate color map is inapplicable; losing
                # the source mesh itself remains a genuine I/O failure.
                if not basecolor_path or Path(exc.filename or "") != Path(basecolor_path):
                    raise
                texture_io_error = exc
        params = {"source_model_path": str(source), "rig_options": dict(rig_options or {})}
        if hub_stage is not None:
            params["hub_stage"] = hub_stage
        attached = self._hub_attached(hub_stage)
        if attached is not None:
            files = [dict(f, blob=b) for f, b in zip(attached.get("files") or [],
                                                     attached.get("blobs") or [])]
            delivered = _delivered_mesh_rig(files, attached.get("rig"))
            if delivered != rig:
                return {"ok": False, "error": f"delivered rig '{delivered or 'unknown'}', "
                                              f"'{rig}' required for {occasion}"}
            if texture is not None and not any("_basecolor" in str(f.get("name")) for f in files):
                files.append({"name": "source_basecolor.png", "mime": "image/png",
                              "kind": "image", "blob": texture})
            out = self._store_mesh_files(files, rig, output_path, attached.get("backend", ""))
            if out.get("ok"):
                out.update(attached.get("route") or {})
                out["meta"] = {}
            return out
        primary = None
        if backend_glob.strip():
            primary = self._wait_for_explicit_backend(backend_glob, media="mesh")
            if not primary:
                return {"ok": False, "error": f"rig backend '{backend_glob}' unavailable"}
            if not backend_fits(occasion, describe_backend(primary)):
                return {"ok": False, "error": f"rig backend '{primary.name}' has the wrong category"}

        def render(b):
            if b.api_type != "local_quadruped_rig":
                if source_error:
                    return {"error": source_error}, b
                if texture_io_error is not None:
                    raise texture_io_error
            def op(bb):
                def generate():
                    from app.imagegen.base import BackendNotApplicableError
                    if bb.api_type == "local_quadruped_rig" and (source_error or texture_error or texture_io_error):
                        raise BackendNotApplicableError(bb, "no basecolor texture: " +
                                                        (source_error or texture_error or str(texture_io_error)))
                    if texture_error:
                        raise BackendNotApplicableError(bb, texture_error)
                    import tempfile
                    with tempfile.TemporaryDirectory(prefix="av-rig-texture-") as tmp:
                        backend_params = dict(params)
                        if character_name:
                            backend_params["character_name"] = character_name
                        if texture is not None:
                            png = Path(tmp) / "source_basecolor.png"
                            png.write_bytes(source_texture if bb.api_type == "local_quadruped_rig" else texture)
                            backend_params["basecolor_path"] = str(png)
                        elif basecolor_path:
                            backend_params["basecolor_path"] = basecolor_path
                        options = dict(backend_params["rig_options"])
                        options.setdefault("clips", getattr(bb, "clips", []))
                        options.setdefault("tail_motion", getattr(bb, "tail_mode_default", "calm"))
                        backend_params["rig_options"] = options
                        blobs = bb.generate("", "", backend_params, log_meta={"agent_name": character_name, "media": "mesh"})
                    return {"blobs": blobs, "files": list(getattr(bb, "last_result_files", []) or []),
                            "rig": getattr(bb, "last_result_rig", None),
                            "meta": dict(getattr(bb, "last_result_meta", {}) or {})} if blobs else []
                return self.run_on_backend_channel(bb, generate, task_type="mesh_generation", agent_name=character_name)
            result, used = self.run_on_backend(b, op, character_name=character_name)
            files = [dict(f, blob=blob) for f, blob in zip(result["files"], result["blobs"])]
            delivered = _delivered_mesh_rig(files, result.get("rig"))
            if delivered != rig:
                error = ValueError(f"delivered rig '{delivered or 'unknown'}', '{rig}' required for {occasion}; check the rig chain in /admin/settings → Media Generation → Routing")
                # Validate AFTER the runner: a configuration mismatch must never
                # put a healthy rigger on cooldown. run_routed logs one line.
                if primary is not None:
                    logger.warning("Rig backend %s: %s", used.name, error)
                    return {"error": str(error)}, used
                from app.imagegen.base import BackendFailedError
                raise BackendFailedError(used, error)
            return result, used

        if primary is not None:
            self._hub_note_backend(hub_stage, primary)
            (result, used), route = render(primary), None
        else:
            (result, used), route = run_routed(occasion, render, character=character_name, pool=self.pool,
                                               on_route=self._hub_route_hook(hub_stage))
        if result.get("error"):
            return {"ok": False, "error": result["error"]}
        files = [dict(f, blob=b) for f, b in zip(result["files"], result["blobs"])]
        if texture is not None and not any("_basecolor" in str(f.get("name")) for f in files):
            files.append({"name": "source_basecolor.png", "mime": "image/png", "kind": "image", "blob": texture})
        out = self._store_mesh_files(files, rig, output_path, used.name)
        if out.get("ok"):
            out.update(route_meta(route))
            out["meta"] = result.get("meta") or {}
        return out

    @staticmethod
    def _store_mesh_files(files: List[Dict[str, Any]], used_rig: str,
                          output_path: str, backend_name: str) -> Dict[str, Any]:
        """Stores a mesh job's delivered files (``blob``/``name``/``mime``/
        ``kind`` each) the way ``generate_mesh`` documents it — shared with
        ``fetch_mesh_job``, so a fetched job is stored exactly like a fresh
        one."""
        from pathlib import Path as _P

        # Which of the delivered files this rig must STORE — decided by the
        # artifact token in the gateway file name, never by position/extension.
        model, texture, stages = _split_mesh_files(files, used_rig)
        if model is None:
            logger.error("generate_mesh: kein Modell in der Auslieferung (%s)",
                         ", ".join(str(f.get("name") or "?") for f in files))
            return {"ok": False, "error": "no model file delivered"}
        if used_rig == "generic" and texture is None:
            # The FBX + basecolor pair is INSEPARABLE: the FBX only references
            # its texture through a gateway temp path, so an FBX without the
            # image is unusable and not repairable later. Hard error, not a
            # warning — storing it would fill the gallery with dead assets.
            logger.error("generate_mesh: FBX ohne *_basecolor* geliefert (%s)",
                         ", ".join(str(f.get("name") or "?") for f in files))
            return {"ok": False, "error": "no basecolor delivered for the FBX"}

        model_name = str(model.get("name") or "")
        out = _P(output_path)
        suffix = _mesh_file_suffix(model)
        if suffix and suffix != out.suffix.lower():
            out = out.with_suffix(suffix)
        texture_path = ""
        # The caller created the target dir at job start. Gone now = its
        # subject was deleted during the generation: the result is dropped,
        # never written into a recreated ghost directory.
        if not out.parent.is_dir():
            logger.warning("generate_mesh: %s is gone, result discarded",
                           out.parent)
            return {"ok": False, "error": _TARGET_GONE}
        if used_rig == "none":
            from app.core.mesh_source import validate_source
            from app.core.model_validate import parse_glb
            # A combined alias can deliver its source before its rig or LODs.
            # Refuse skins anywhere in the delivery, never silently discard
            # the skinned file and publish only its unrigged sibling.
            for artifact in files:
                if _mesh_file_suffix(artifact) != ".glb":
                    continue
                try:
                    skinned = bool(parse_glb(artifact["blob"])["gltf"].get("skins"))
                except (ValueError, KeyError, IndexError, TypeError):
                    continue
                if skinned:
                    return {"ok": False, "error": "source mesh must be unrigged (no skins); combined mesh+rig aliases are not supported"}
            verdict = validate_source(model["blob"])
            if not verdict.get("ok"):
                return {"ok": False, "error": "; ".join(verdict.get("errors") or ["invalid unrigged source"])}
        try:
            out.write_bytes(model["blob"])
            if texture is not None:
                # PNG or JPEG — per FILE, so the delivered extension is the
                # only truthful one.
                tex = out.with_suffix(_mesh_file_suffix(texture) or ".png")
                tex.write_bytes(texture["blob"])
                texture_path = str(tex)
        except Exception as e:
            logger.error("generate_mesh: Schreiben fehlgeschlagen: %s", e)
            return {"ok": False, "error": str(e)}

        fmt = out.suffix.lstrip(".").lower()
        # The stages travel as bytes: they are gallery files of the caller's
        # subject, and only the caller knows how its gallery names files.
        stage_out = [{"faces": int(s.get("lod_faces") or 0),
                      "blob": s["blob"],
                      "filename": str(s.get("name") or ""),
                      "format": (_mesh_file_suffix(s) or ".glb").lstrip(".")}
                     for s in stages]
        if stage_out:
            logger.info("generate_mesh: %d LOD-Stufe(n) geliefert (%s)",
                        len(stage_out),
                        ", ".join(f"{s['faces']}" for s in stage_out))
        return {"ok": True, "path": str(out), "texture_path": texture_path,
                "format": fmt, "rig": used_rig,
                "filename": model_name or out.name,
                "backend": backend_name,
                "stages": stage_out}

    def fetch_mesh_job(self, job_id: str, output_path: str,
                       rig: str = "") -> Dict[str, Any]:
        """Collects the result of an EXISTING gateway mesh job by its id — for
        a mesh whose run outlived our own poll (timeout, server restart) but
        finished on the gateway.

        Every available mesh backend is asked in cost order, each gateway
        once. ``rig`` is what the caller
        needs: a job that reports another skeleton is refused, because a
        wrong-rig mesh binds unusably.

        Reads only — no GPU slot, no queue channel (nothing is generated), and
        therefore not behind the media master switch. Stores exactly like
        ``generate_mesh`` (``_store_mesh_files``).

        Returns ``{"status", ...}``: ``stored`` (+ the ``generate_mesh`` result
        keys and the full ``job_id``), ``queued``/``running`` (+ ``progress``/
        ``elapsed_s``) when the job is not finished yet, else ``unknown``/
        ``forbidden``/``failed``/``rig_mismatch``/``error`` with an ``error``
        text. ``forbidden`` (another gateway user's job) ends the search like
        a hit: the job exists on that gateway.
        """
        candidates = self.list_available_backends(media="mesh")
        # Each gateway is asked once — several aliases usually share one.
        seen = set()
        tried: List[ImageBackend] = []
        for b in candidates:
            key = (getattr(b, "api_url", ""), getattr(b, "api_key", ""))
            if key in seen or not hasattr(b, "fetch_job"):
                continue
            seen.add(key)
            tried.append(b)
        if not tried:
            return {"status": "error", "error": "no mesh backend available"}

        res: Dict[str, Any] = {}
        used: Optional[ImageBackend] = None
        for b in tried:
            res = b.fetch_job(job_id)
            used = b
            if res.get("status") not in ("unknown", "error"):
                break
        if res.get("status") != "done":
            res.pop("blobs", None)
            res.pop("files", None)
            return res

        # The job view names the alias it ran on — label comes from
        # THAT backend when we have it configured, not from whichever
        # sibling alias on the same gateway happened to answer.
        alias = str(res.get("model") or "")
        for b in self.list_available_backends(media="mesh"):
            if alias and getattr(b, "model", "") == alias:
                used = b
                break
        files: List[Dict[str, Any]] = [dict(f, blob=b) for f, b
                                       in zip(res.get("files") or [], res.get("blobs") or [])]
        used_rig = _delivered_mesh_rig(files, res.get("rig"))
        if used_rig not in ("mixamo", "generic", "none") or (rig and used_rig != rig):
            return {"status": "rig_mismatch",
                    "error": (f"job {job_id} delivered a '{used_rig or 'unknown'}' mesh, "
                              f"'{rig}' is needed here")}
        stored = self._store_mesh_files(files, used_rig, output_path,
                                        getattr(used, "name", ""))
        if not stored.get("ok"):
            return {"status": "error",
                    "error": str(stored.get("error") or "store failed")}
        return {"status": "stored", "job_id": res.get("job_id") or job_id,
                **stored}

    def generate_mesh_variant(self, source_model_path: str, output_path: str,
                              backend_glob: str = "", mesh_name: str = "",
                              face_num=None, texture_size=None,
                              hub_stage=None) -> Dict[str, Any]:
        """Reduces an EXISTING mesh to a coarser one via a mesh→mesh backend
        (``mesh-shrink``, mesh-client-spec § 3.4) — the "low variant" of a
        stored model.

        The source mesh travels IN the request (``files.input_mesh_path``), so
        any stored GLB works, including ones that never came from this
        gateway. The rig is always ``none``: a shrink result is an unrigged
        GLB with re-baked, embedded textures, and low variants exist for
        props/rooms/buildings only — never for a character, whose skeleton the
        reduction would destroy.

        Runs on the backend's queue channel like every mesh job. Because a low
        variant must render on its own, the downloaded GLB is validated for an
        EMBEDDED texture — a shrink that lost it is a failed job, not a stored
        file nobody notices until the distance view turns grey.

        Returns {"ok", "path", "format", "rig", "filename", "backend"}.

        ``hub_stage`` (app/core/hub_ops.py): a shrink job recorded before a
        restart is collected and validated like a fresh one.
        """
        from pathlib import Path as _P
        attached = self._hub_attached(hub_stage)
        if attached is not None:
            return self._store_mesh_variant(
                {"blobs": attached.get("blobs") or [], "files": attached.get("files") or []},
                output_path, attached.get("backend", ""))
        src = _P(source_model_path)
        if not src.is_file():
            return {"ok": False, "error": "source model not found"}
        size = src.stat().st_size
        if size > MESH_UPLOAD_MAX_BYTES:
            # Refused BEFORE the queue: the gateway would answer 413 and that
            # is terminal, so a channel slot for it is pure waste.
            return {"ok": False,
                    "error": (f"source mesh is {size / 1024 / 1024:.1f} MB — "
                              f"over the gateway limit of "
                              f"{MESH_UPLOAD_MAX_BYTES // 1024 // 1024} MB")}

        params: Dict[str, Any] = {
            "source_model_path": str(src),
            "mesh_name": mesh_name or src.stem,
        }
        if face_num:
            params["face_num"] = int(face_num)
        if texture_size:
            params["texture_size"] = int(texture_size)
        if hub_stage is not None:
            params["hub_stage"] = hub_stage

        shrinks = self.list_shrink_backends()
        primary = None
        if backend_glob.strip():
            primary = self._wait_for_explicit_backend(backend_glob, media="mesh")
            if primary and getattr(primary, "category", "") != MESH2MESH_CATEGORY:
                logger.warning("generate_mesh_variant: Backend '%s' ist kein "
                               "mesh2mesh-Backend — abgelehnt", primary.name)
                primary = None
        if not primary:
            primary = shrinks[0] if shrinks else None
        if not primary:
            logger.warning("generate_mesh_variant: kein mesh2mesh-Backend "
                           "verfuegbar (glob=%r)", backend_glob)
            return {"ok": False, "error": "no mesh2mesh backend available"}

        def _op(backend: ImageBackend):
            def _gen():
                blobs = backend.generate("", "", params,
                                         log_meta={"agent_name": "",
                                                   "original_prompt": "",
                                                   "media": "mesh"})
                meta = list(getattr(backend, "last_result_files", []) or [])
                return {"blobs": blobs, "files": meta} if blobs else []
            return self.run_on_backend_channel(
                backend, _gen, task_type="mesh_generation", agent_name="system")
        try:
            self._hub_note_backend(hub_stage, primary)
            result, used = self.run_on_backend(primary, _op)
        except (MediaGenerationDisabled, HubJobLost):
            # Master switch, not a failed generation — see generate_video.
            raise
        except Exception as e:
            logger.error("generate_mesh_variant fehlgeschlagen: %s", e)
            return {"ok": False, "error": str(e)}
        if not result:
            return {"ok": False, "error": "generation failed"}
        return self._store_mesh_variant(result, output_path, getattr(used, "name", ""))

    @staticmethod
    def _store_mesh_variant(result: Dict[str, Any], output_path: str,
                            backend_name: str) -> Dict[str, Any]:
        """Validate and store a shrink job's GLB — shared by a fresh run and a
        job collected after a restart."""
        from pathlib import Path as _P
        files: List[Dict[str, Any]] = [dict(f, blob=b) for f, b
                                       in zip(result["files"], result["blobs"])]
        # rig "none": the GLB is the whole delivery — the *_basecolor* /
        # *_metallic* PNGs the shrink alias also returns are auxiliary maps of
        # the same bake and are dropped. A shrink never produces LOD stages
        # (that is what this whole job IS), so the third value is empty.
        model, _tex, _stages = _split_mesh_files(files, "none")
        if model is None:
            logger.error("generate_mesh_variant: kein Modell in der "
                         "Auslieferung (%s)",
                         ", ".join(str(f.get("name") or "?") for f in files))
            return {"ok": False, "error": "no model file delivered"}

        from app.core.model_validate import validate_static_glb
        check = validate_static_glb(model["blob"])
        if not check["ok"]:
            logger.error("generate_mesh_variant: Ergebnis ungueltig — %s",
                         "; ".join(check["errors"]))
            return {"ok": False,
                    "error": "invalid low variant: " + "; ".join(check["errors"])}
        for warn in check["warnings"]:
            logger.warning("generate_mesh_variant: %s", warn)

        out = _P(output_path)
        suffix = _mesh_file_suffix(model)
        if suffix and suffix != out.suffix.lower():
            out = out.with_suffix(suffix)
        if not out.parent.is_dir():   # see _store_mesh_files
            logger.warning("generate_mesh_variant: %s is gone, result "
                           "discarded", out.parent)
            return {"ok": False, "error": _TARGET_GONE}
        try:
            out.write_bytes(model["blob"])
        except OSError as e:
            logger.error("generate_mesh_variant: write failed: %s", e)
            return {"ok": False, "error": str(e)}
        return {"ok": True, "path": str(out),
                "format": out.suffix.lstrip(".").lower(), "rig": "none",
                "filename": str(model.get("name") or out.name),
                "backend": backend_name}

    def _get_backend_defaults(self, backend: ImageBackend) -> Dict[str, Any]:
        """Read instance defaults for character overrides. Technical generation
        parameters stay on the backend and are not copied into character settings."""
        defaults = {}
        if hasattr(backend, 'width'):
            defaults["width"] = backend.width
        if hasattr(backend, 'height'):
            defaults["height"] = backend.height
        # workflow_file is a technical backend parameter, not a character override.
        return defaults

    def _get_instance_config(self, character_name: str, backend: ImageBackend) -> Dict[str, Any]:
        """Read sizing overrides without persisting backend enable snapshots."""
        backend_defaults = self._get_backend_defaults(backend)

        if not character_name or not self.SKILL_ID:
            return backend_defaults

        agent_config = get_character_skill_config(character_name, self.SKILL_ID)
        instance_overrides = (agent_config.get("instances") or {}).get(backend.name) or {}
        result = dict(backend_defaults)
        for key, default_val in result.items():
            if key not in instance_overrides:
                continue
            val = instance_overrides[key]
            if isinstance(default_val, bool):
                result[key] = bool(val)
            elif isinstance(default_val, float):
                result[key] = float(val)
            elif isinstance(default_val, int):
                result[key] = int(val)
            else:
                result[key] = str(val).strip()
        return result

    @staticmethod
    def _detect_media_extension(data: bytes) -> str:
        """Identify the media type from its magic bytes."""
        if len(data) >= 12:
            if data[:4] == b'\x89PNG':
                return '.png'
            if data[:3] == b'\xff\xd8\xff':
                return '.jpg'
            if data[:4] == b'GIF8':
                return '.gif'
            if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
                return '.webp'
            if data[4:8] == b'ftyp':
                return '.mp4'
        return '.png'

    def _get_vision_llm_config(self, character_name: str) -> Dict[str, Any]:
        """Loads Vision LLM config via Router (Task: image_recognition)."""
        from app.core.llm_router import resolve_llm
        instance = resolve_llm("image_recognition", agent_name=character_name)
        if instance:
            return {
                "model": instance.model,
                "api_base": instance.api_base,
                "api_key": instance.api_key,
                "temperature": instance.temperature,
                "max_tokens": instance.max_tokens,
                "instance": instance,
                "extra_params": instance.extra_params,
            }
        logger.warning("No LLM available for task=image_recognition (check LLM Routing)")
        return None

    def _generate_image_analysis(self, image_path: str, character_name: str) -> Optional[str]:
        """Describe the image objectively through the vision LLM."""
        if not os.path.exists(image_path):
            return None

        try:
            from app.core.vision_message import image_user_content
            content = image_user_content("", image_path)
        except Exception as e:
            logger.error("Fehler beim Laden des Bildes fuer Analyse: %s", e)
            return None

        # One source: the schema default is both the bridge's value for an
        # absent field and the fallback for an empty one.
        default_prompt = field_default("image_generation", "image_analysis_prompt")
        prompt_text = (os.environ.get("IMAGE_ANALYSIS_PROMPT", default_prompt).strip()
                       or default_prompt)

        # Language from env (default: German)
        analysis_lang = os.environ.get("IMAGE_ANALYSIS_LANGUAGE", "de").strip()
        lang_name = "German" if analysis_lang == "de" else "English"

        try:
            vcfg = self._get_vision_llm_config(character_name)
            if not vcfg:
                return None

            llm = vcfg["instance"].create_llm(temperature=0.3, max_tokens=500)

            content[0]["text"] = prompt_text
            messages = [
                {"role": "system", "content": f"You MUST answer in {lang_name}. This is mandatory."},
                {"role": "user", "content": content},
            ]

            from app.core.llm_queue import get_llm_queue, Priority
            response = get_llm_queue().submit(
                task_type="image_analysis",
                routing_task="image_recognition",
                priority=Priority.NORMAL,
                llm=llm,
                messages_or_prompt=messages,
                agent_name=character_name)
            analysis = response.content.strip()
            if analysis.startswith('"') and analysis.endswith('"'):
                analysis = analysis[1:-1]
            if analysis.startswith("'") and analysis.endswith("'"):
                analysis = analysis[1:-1]
            return analysis
        except Exception as e:
            logger.error("Objektive Bildanalyse fehlgeschlagen: %s", e)
            return None

    def _generate_comment(self, character_name: str, rp_context: str = "",
                          photographer_subjects: Optional[List[str]] = None) -> Optional[str]:
        """Create a short gallery caption describing the situation that led to
        the photo from its conversation context. ``rp_context`` is the triggering
        chat reply; ``photographer_subjects`` lists the depicted subjects."""
        if not rp_context or len(rp_context.strip()) < 15:
            logger.debug("Kein RP-Kontext fuer Situations-Kommentar vorhanden")
            return None

        # Extract actions between *...* and discard dialogue.
        action_chunks = re.findall(r'\*([^*]+)\*', rp_context)
        if action_chunks:
            clean = " ".join(action_chunks)
        else:
            clean = rp_context
        # Remove metadata and Markdown.
        clean = re.sub(r'"[^"]*"', '', clean)
        clean = re.sub(r'\([^)]*\)', '', clean)
        clean = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', clean)
        clean = re.sub(r'\s+', ' ', clean).strip()

        if not clean or len(clean) < 15:
            return None

        try:
            from app.core.llm_queue import get_llm_queue, Priority

            vcfg = self._get_vision_llm_config(character_name)
            if not vcfg:
                # Use the shortened raw text if extraction fails.
                return clean[:200]

            llm = vcfg["instance"].create_llm(temperature=0.5, max_tokens=100,
                                               request_timeout=30)

            if photographer_subjects:
                subject_names = ", ".join(photographer_subjects)
                who = f"{character_name} hat ein Foto von {subject_names} gemacht."
            else:
                who = f"Ein Foto von {character_name} ist entstanden."

            system = (
                "Fasse die Situation, die zu einem Foto gefuehrt hat, in 1 kurzen Satz zusammen "
                "(maximal 150 Zeichen, deutsch). "
                "Beschreibe WAS passiert ist und WARUM das Foto entstanden ist. "
                "Schreibe in der dritten Person. "
                "Antworte NUR mit dem Satz. Keine Anfuehrungszeichen, kein Markdown."
            )
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": f"{who}\n\nKontext:\n{clean[:500]}"},
            ]

            response = get_llm_queue().submit(
                task_type="image_comment",
                routing_task="image_recognition",
                priority=Priority.NORMAL,
                llm=llm,
                messages_or_prompt=messages,
                agent_name=character_name)
            comment = response.content.strip()

            if comment.startswith('"') and comment.endswith('"'):
                comment = comment[1:-1]
            if comment.startswith("'") and comment.endswith("'"):
                comment = comment[1:-1]

            # Zeichenbegrenzung: max 200 Zeichen, am letzten Satzende abschneiden
            if len(comment) > 200:
                truncated = comment[:200]
                for sep in ['. ', '! ', '? ']:
                    idx = truncated.rfind(sep)
                    if idx > 50:
                        truncated = truncated[:idx + 1]
                        break
                comment = truncated

            logger.info("Situations-Kommentar generiert: %s", comment[:200])
            return comment
        except Exception as e:
            logger.error("Situations-Kommentar fehlgeschlagen: %s", e)
            logger.debug("Traceback:", exc_info=True)
            # Use the shortened raw text if extraction fails.
            return clean[:200] if clean else None

    # _detect_mentioned_appearances() wurde durch PromptBuilder.detect_persons() ersetzt.

    def _extract_rp_scene_context(
        self, rp_text: str, character_name: str) -> str:
        """Extract the pose from a character reply through the vision LLM
        and return its text for the enhanced prompt."""
        from app.models.character import is_outfit_locked

        # Outfit-Lock spart den kompletten Pose-Call (Pose ist an Agent-Call gekoppelt).
        agent_locked = is_outfit_locked(character_name)

        rp_text = (rp_text or "").strip()
        if not rp_text or agent_locked:
            return ""

        # Character-Quelle: nur Aktionen zwischen *...*, Dialog + Noise raus
        clean_rp = ""
        if rp_text:
            action_chunks = re.findall(r'\*([^*]+)\*', rp_text)
            clean_rp = " ".join(action_chunks) if action_chunks else rp_text
            clean_rp = re.sub(r'"[^"]*"', '', clean_rp)
            clean_rp = re.sub(r'\([^)]*\)', '', clean_rp)
            clean_rp = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', clean_rp)
            clean_rp = re.sub(r'\s+', ' ', clean_rp).strip()

        _instruction_fragments = [
            "description of body pose",
            "short english description",
        ]

        def _strip_instruction_echo(value: str, label: str) -> str:
            for frag in _instruction_fragments:
                if frag in value.lower():
                    logger.warning("RP-Scene: %s ist Echo der Instruktion, verworfen: '%s'",
                                   label, value)
                    return ""
            return value

        def _run_llm(vcfg: Dict[str, Any], system: str, source: str):
            try:
                from app.core.llm_queue import get_llm_queue, Priority
                llm = vcfg["instance"].create_llm(temperature=0.1, max_tokens=200,
                                                   request_timeout=30)
                response = get_llm_queue().submit(
                    task_type="tool",
                    routing_task="image_recognition",
                    priority=Priority.HIGH,
                    llm=llm,
                    messages_or_prompt=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": f"/no_think\n{source[:500]}"},
                    ],
                    agent_name=vcfg.get("_target_name", character_name))
                raw = response.content.strip()
                from app.core.llm_json import loads_object
                parsed = loads_object(raw)
                if parsed is None:
                    logger.debug("RP scene: no JSON object: %s", raw[:100])
                    return {}
                return parsed
            except Exception as e:
                logger.warning("RP-scene LLM call failed: %s", e)
                return {}

        pose = ""

        # Extract a pose from the character reply for the image prompt.
        if clean_rp and len(clean_rp) >= 15:
            vcfg_agent = self._get_vision_llm_config(character_name)
            if vcfg_agent:
                vcfg_agent["_target_name"] = character_name
                sys_agent = (
                    f"The following is {character_name}'s roleplay action. "
                    "Extract a short English description of the character's "
                    "body pose and action.\n\n"
                    "Respond ONLY with JSON:\n"
                    '{"pose": "<pose or empty>"}'
                )
                data = _run_llm(vcfg_agent, sys_agent, clean_rp)
                pose = _strip_instruction_echo((data.get("pose") or "").strip(), "Pose")
                if pose:
                    logger.info("RP-Scene LLM: Pose -> '%s'", pose)
            else:
                logger.debug("RP-Scene: Kein Vision-LLM fuer Agent %s", character_name)

        return pose

    @staticmethod
    def _parse_base_input(raw_input: str) -> Dict[str, Any]:
        """Standard context extraction from a JSON tool/service input
        (self-contained copy of the BaseSkill helper — the service has no
        skill base class)."""
        data: Dict[str, Any] = {"input": raw_input, "agent_name": "", "user_id": ""}
        if isinstance(raw_input, str) and raw_input.strip().startswith("{"):
            try:
                parsed = json.loads(raw_input)
                if isinstance(parsed, dict):
                    data.update(parsed)
            except Exception:
                try:
                    parsed, _ = json.JSONDecoder().raw_decode(raw_input.strip())
                    if isinstance(parsed, dict):
                        data.update(parsed)
                except Exception:
                    pass
        return data

    def _parse_input(self, prompt_input: str) -> Dict[str, Any]:
        """Parses the optional JSON input format of tool/service calls."""
        ctx = self._parse_base_input(prompt_input)

        data: Dict[str, Any] = {
            "prompt": ctx.get("prompt", ctx.get("input", prompt_input)),
            "agent_name": ctx.get("agent_name", ""),
            "set_profile": ctx.get("set_profile", False),
            "use_source_as_reference": bool(ctx.get("use_source_as_reference", False)),
            "negative_prompt": ctx.get("negative_prompt", ""),
            # Appended to the effective negative (resolve_negative_prompt).
            "negative_prompt_extra": ctx.get("negative_prompt_extra", ""),
            # Comma terms the use case's negative loses (resolve_negative_prompt).
            "negative_prompt_drop": ctx.get("negative_prompt_drop") or [],
            "skip_gallery": ctx.get("skip_gallery", False),
            "appearances": ctx.get("appearances", None),
            "auto_enhance": ctx.get("auto_enhance", True),
            # The render OCCASION (app/imagegen/occasions.py) — routed through
            # its chain unless `backend` names an explicit backend.
            "occasion": ctx.get("occasion", ""),
            # A dialog's LoRA pick (asserted on an explicit backend, filtered
            # otherwise). Was read by the LoRA gate but never whitelisted.
            "loras_explicit": bool(ctx.get("loras_explicit", False)),
            "backend": ctx.get("backend", ""),
            "override_width": ctx.get("override_width"),
            "override_height": ctx.get("override_height"),
            "model_override": ctx.get("model_override", ""),
            "loras": ctx.get("loras", None),
            "character_prompt": ctx.get("character_prompt", ""),
            "pose_prompt": ctx.get("pose_prompt", ""),
            "expression_prompt": ctx.get("expression_prompt", ""),
            "rp_context": ctx.get("rp_context", ""),
            "user_input": ctx.get("user_input", ""),
            "profile_only": ctx.get("profile_only", False),
            # An explicit identity reference for the rendered character (the
            # extra T-pose views slot their own front render). Honoured only
            # inside that character's model_refs directory — see the
            # reference loop in generate_from_input.
            "reference_image_override": ctx.get("reference_image_override", ""),
            "record_provenance": bool(ctx.get("record_provenance", False)),
            # The render EDITS its reference image (the base front from the
            # profile image, an outfit's front from its reference — Ruling
            # A74b): a routed backend that cannot slot it is not applicable.
            "require_reference": bool(ctx.get("require_reference", False)),
            # Further pictures of that edit (Ruling A125: an outfit's reference
            # beside the base view), slotted right after the reference when the
            # backend takes them; the prompt sentence naming them is appended
            # only on a backend that slotted every one.
            "extra_reference_images": [str(p) for p in (ctx.get("extra_reference_images") or []) if p],
            "extra_reference_prompt": str(ctx.get("extra_reference_prompt") or ""),
            "to_avatar_gallery": ctx.get("to_avatar_gallery", False),
            "gallery_character": ctx.get("gallery_character", ""),
            "image_use_case": ctx.get("image_use_case", ""),
            # Whether any fabric is on the figure (`{fabric}` in the use-case
            # style). THIS DICT IS A WHITELIST: a key the caller sends and
            # this list does not name is dropped without a word, which is
            # what silently defeated the flag when it was introduced — the
            # reader in `generate` saw its `True` default on every render,
            # undressed ones included. Anything a caller passes has to be
            # picked up here.
            "clothed": ctx.get("clothed", True),
            # The character block of a style with a `{character}` slot (the
            # base-body views); None = no block (config.fill_character_slot).
            "style_character": ctx.get("style_character"),
            # The dialog's pose-check override (True/False); absent = the
            # occasion's routing switch decides (app/imagegen/pose_check.py).
            "pose_check": ctx.get("pose_check"),
            # A caller's own prompt per image family ({"keywords": ...}),
            # picked per backend in generate_on_backend.
            "prompt_by_family": ctx.get("prompt_by_family"),
            # Per-backend replacements of the fields above (Ruling A103),
            # picked per backend in generate_on_backend.
            "backend_variants": ctx.get("backend_variants"),
        }

        if "prompt" not in ctx and self._json_keys(data.get("prompt")):
            # No "prompt" key, and "input" is a JSON object (the raw tool
            # input, or TakePhoto's copy of it): a tool-calling LLM named the
            # picture argument itself (image_prompt, description, ...).
            # Without this the whole JSON — with the injected
            # rp_context/user_input — became the prompt text.
            free_text = self._free_text_value(ctx, data)
            if free_text is None:
                free_text = self._free_text_value(
                    self._parse_base_input(data["prompt"]), data)
            data["prompt"] = free_text or ""

        if isinstance(data.get("prompt"), str):
            data["prompt"] = data["prompt"].strip()
        else:
            data["prompt"] = ""

        return data

    @staticmethod
    def _json_keys(raw_input: Any) -> set:
        """The keys of a JSON-object input (empty for plain text)."""
        if not isinstance(raw_input, str) or not raw_input.strip().startswith("{"):
            return set()
        try:
            parsed, _ = json.JSONDecoder().raw_decode(raw_input.strip())
        except ValueError:
            return set()
        return set(parsed) if isinstance(parsed, dict) else set()

    @staticmethod
    def _free_text_value(ctx: Dict[str, Any], known: Dict[str, Any]):
        """The longest non-empty string under a key the payload whitelist does
        not name — the picture text of a tool call whose argument name the
        LLM chose. None when there is none (or the input was no JSON)."""
        skip = set(known) | {"input", "agent_name", "user_id"}
        texts = [v.strip() for k, v in ctx.items()
                 if k not in skip and isinstance(v, str) and v.strip()]
        return max(texts, key=len) if texts else None

    def _resolve_gallery_character(self, character_name: str, prompt_text: str,
                                   rp_context: str, input_data: Dict[str, Any],
                                   *, skip_gallery: bool = False,
                                   set_profile: bool = False) -> str:
        """WHOSE gallery does this render belong to? Priority, high to low:

          (a0) ``gallery_character`` names the owner outright — the caller
               knows who the picture is FOR (a temporary NPC shooting for the
               avatar it talks to). Validated against the living cast so a
               stray name cannot mint a ghost directory.
          (a)  ``to_avatar_gallery`` -> the avatar (e.g. the SendImage intent).
          (b)  a recipient named in the prompt ("for Diego", "to Enzo") -> that
               recipient's gallery. Works for background thoughts too.
          (c)  the avatar is HERE with the creating NPC (same room, or within
               earshot out in the open — ``perception.addressable_for``) ->
               the avatar's gallery. That is what "we are in a conversation"
               means since the room perception stream replaced the 1:1 chat.
          (d)  otherwise the creator keeps the picture (a background thought
               with no clear recipient).

        ``agent_name`` (= *character_name*) alone builds the prompt, so moving
        the gallery never moves the subject of the photo. A profile render
        stays with the agent — otherwise the portrait lands in the wrong
        gallery.
        """
        if skip_gallery or set_profile:
            return character_name
        try:
            from app.models.account import get_active_character
            from app.models.character import list_available_characters
            _avatar = (get_active_character() or "").strip()
            _all_chars = [c for c in list_available_characters()
                          if not c.startswith("_")]

            _named = str(input_data.get("gallery_character") or "").strip()
            if _named and _named in _all_chars:
                logger.info("Image goes to the gallery of '%s' "
                            "(agent=%s, source=named)", _named, character_name)
                return _named
            if (bool(input_data.get("to_avatar_gallery")) and _avatar
                    and _avatar != character_name):
                logger.info("Image goes to the avatar's gallery "
                            "(agent=%s -> avatar=%s, source=explicit)",
                            character_name, _avatar)
                return _avatar
            if rp_context:
                recipient = self._detect_recipient_from_prompt(
                    prompt_text, character_name, _all_chars)
                if recipient:
                    logger.info("Image routed to recipient '%s' (agent=%s, "
                                "the prompt names it as the addressee)",
                                recipient, character_name)
                    return recipient
                _with_avatar = False
                if _avatar and _avatar != character_name:
                    try:
                        from app.core.perception import addressable_for
                        _with_avatar = character_name in addressable_for(_avatar)
                    except Exception as _pe:  # noqa: BLE001
                        logger.debug("co-presence check failed: %s", _pe)
                if _with_avatar:
                    logger.info("Image goes to the avatar's gallery "
                                "(agent=%s -> avatar=%s, source=co_present)",
                                character_name, _avatar)
                    return _avatar
                logger.info("Image stays with its creator '%s' (rp_context=True, "
                            "no recipient detected, the avatar is not here)",
                            character_name)
        except Exception as _gt_err:  # noqa: BLE001
            logger.debug("Gallery target resolve failed: %s", _gt_err)
        return character_name

    def generate_on_backend(self, backend: ImageBackend, input_data: Dict[str, Any],
                            *, explicit: bool) -> "GenerationResult":
        """Render ONE string-path request on exactly ``backend`` — no backend
        selection here (``generate_from_input`` resolves it, explicit or via
        the image routing). Everything backend-dependent is built for THIS
        backend: use-case style x image family, negative (folded by the
        backend's own generate()), reference-slot budget, model, LoRAs.

        LoRAs: a dialog pick (``loras_explicit``) on an EXPLICIT backend is
        asserted (``LoraNotAllowedError``); every other list is filtered for
        this backend. Errors are RAISED, never returned as text:
        BackendBusyError, BackendFailedError (cooled down — the routing re-runs
        on it), 4xx/GatewayRejectedError, MediaGenerationDisabled,
        GpuTaskCancelled, TooManyJobsError, ImageSaveError.

        ``prompt_by_family`` (``{"keywords": ...}``): a caller's own prompt
        for one image family — it replaces ``prompt`` on a backend of that
        family (a bare edit instruction in tag form)."""
        # A caller's per-backend fields (``backend_variants``, Ruling A103) for THIS backend — a copy, so a
        # routing re-run on the next chain entry picks again from the caller's payload.
        input_data = apply_backend_variant(input_data, backend)
        prompt_text = prompt_for_backend(input_data.get("prompt", ""), input_data.get("prompt_by_family"),
                                         backend)
        character_name = (input_data.get("agent_name") or "").strip()
        set_profile = bool(input_data.get("set_profile"))
        skip_gallery = bool(input_data.get("skip_gallery"))
        profile_reference = input_data.get("_profile_reference", "")
        if profile_reference and backend.ref_slot_count < 1:
            raise PortraitReferenceError(
                f"Backend '{backend.name}' has no reference-image slots. "
                "Choose a reference-capable backend or disable the portrait reference.")

        # The LoRA gate, for the backend this render actually resolved to
        # (app/core/lora_library.py holds the rule). TWO halves, because the
        # two sources of a LoRA list are not the same kind of thing:
        # - an EXPLICIT pick of the current request (a dialog selection; the
        #   caller sets "loras_explicit") is rejected hard — the dialogs are
        #   backend-scoped, so a mismatch is a direct API call or a stale
        #   client, and a 400 says exactly what was chosen wrongly. Only on an
        #   EXPLICIT backend: a routed render may land on another chain entry
        #   than the one the dialog showed, so there the pick is filtered;
        # - STORED configuration (per-character image settings, slot LoRAs of
        #   a body-slot package, use-case defaults) is filtered: an admin who
        #   re-points a character at another backend would otherwise break
        #   every automatic render of that character — expression variants,
        #   outfit/T-pose references, the agent loop's scene images — for
        #   good. The render proceeds without the unassociated entries and
        #   the admin is warned once per (character, backend, LoRA).
        if isinstance(input_data, dict) and input_data.get("loras"):
            from app.core.lora_library import (assert_loras_allowed,
                                               filter_allowed_loras,
                                               warn_dropped_loras)
            if explicit and input_data.get("loras_explicit"):
                assert_loras_allowed(backend, input_data.get("loras"))
            else:
                _kept, _dropped = filter_allowed_loras(
                    backend, input_data.get("loras"))
                if _dropped:
                    input_data["loras"] = _kept
                    warn_dropped_loras(backend.name, _dropped, character_name)

        # Per-agent, per-instance config
        cfg = self._get_instance_config(character_name, backend)

        # Style/negative/instruction come EXCLUSIVELY from the use case (admin
        # override or built-in default). No workflow/backend fallback any more —
        # the style belongs to the OCCASION of the generation, not to the model.
        # The family (natural/keywords) is derived from the resolved workflow's
        # "target prompt style" (image_model).
        # Default use case "character": un-wired generation paths get the
        # photoreal character style instead of an empty one.
        from app.core import config as _cfg_mod
        _uc_name = (input_data.get("image_use_case") or "character").strip()
        _uc_img_model = getattr(backend, "image_family", "") if backend else ""
        # "clothed": the caller that BUILT the outfit text says whether any
        # fabric is on the figure — it is the only place that knows. Absent
        # (every path that never asked) keeps the style's fabric clause.
        # "style_character": the caller's character block for the style's
        # `{character}` slot (None = the caller sent none).
        _style_character = input_data.get("style_character")
        if _style_character is not None:
            _style_character = str(_style_character)
        _ucp = _cfg_mod.get_use_case_prompts(
            _uc_name, _uc_img_model,
            clothed=bool(input_data.get("clothed", True)),
            character=_style_character)
        prompt_style = _ucp.get("prompt_style", "")
        negative_prompt = resolve_negative_prompt(input_data, _ucp.get("prompt_negative", ""))

        # Register the task in the queue system for uniform visibility.
        # start_running=False: prompt build (LLM calls) + GPU channel wait time
        # do not count as running — track_activate() happens in the GPU callable
        # once the channel worker really starts the generation.
        _tq = get_task_queue()
        _track_id = _tq.track_start(
            "image_generation", "Bild generieren", agent_name=character_name,
            provider=backend.name, start_running=False)

        try:
            logger.info("=" * 80)
            logger.info("IMAGE GENERATION STARTED")
            logger.info("=" * 80)
            logger.info("Instance: %s (type=%s, cost=%s)", backend.name, backend.api_type, backend.cost)
            logger.debug("Agent: %s, set as profile: %s", character_name, set_profile)
            logger.info("Original Prompt: %s", prompt_text)

            # Profile-image detection
            if not set_profile:
                lowered = prompt_text.lower()
                set_profile = "profilbild" in lowered or "profile image" in lowered or "avatar" in lowered

            # --- Process the RP context (deferred execution) ---
            rp_context = input_data.get("rp_context", "").strip()
            user_text = input_data.get("user_input", "").strip()
            rp_scene_context = ""
            if rp_context and character_name:
                rp_scene_context = self._extract_rp_scene_context(
                    rp_context, character_name)

            # --- Collect context data via PromptBuilder ---
            from app.core.prompt_builder import (
                PromptBuilder, EntryPointConfig,
                is_photographer_mode, detect_selfie)

            auto_enhance = input_data.get("auto_enhance", True)
            photographer_mode = is_photographer_mode(character_name)
            is_selfie = detect_selfie(prompt_text)
            if photographer_mode:
                logger.info("PHOTOGRAPHER MODE active for %s", character_name)

            # A profile image shows the normal look: no active state in the
            # person description its metadata keeps either.
            builder = PromptBuilder(character_name, apply_state_modifiers=not set_profile)

            # Set by the simple photo form (Magic Prompt on) below; None = the usual composition.
            _simple_subject = None
            if auto_enhance:
                config = EntryPointConfig.chat()

                # Person detection: ONLY from the explicit image_prompt, not
                # from the RP scene context. Otherwise every character that is
                # merely mentioned in a task's RP context (e.g. "logs about
                # someone's activity") is pushed into the picture as a person
                # with its reference image — even when it should not be in it.
                # The user avatar is added separately for rp_context (block
                # below), so nothing is lost.
                input_appearances = input_data.get("appearances")
                persons = builder.detect_persons(
                    prompt_text,
                    explicit_appearances=input_appearances)

                # Apply the photographer filter idempotently (chat.py:visualize
                # already called it, other entry points like the tool call /
                # Instagram have not).
                persons = builder.apply_photographer_filter(
                    persons,
                    photographer_mode=photographer_mode,
                    is_selfie=is_selfie,
                    set_profile=set_profile)

                # Avatar augmentation removed: if the user avatar should be in
                # the picture, the tool LLM has to mention it by name or via a
                # second-person pronoun. detect_persons() already catches that.
                # Appending it automatically was a wrong assumption from the
                # 1:1-chat days and put avatars into scenes they were not in
                # (e.g. a character taking a selfie while the avatar sleeps).

                # Item IDs from the input (from the room-items panel) — placed
                # into free reference slots as props and described in the scene prompt.
                _item_ids = input_data.get("item_ids") or []
                if isinstance(_item_ids, str):
                    _item_ids = [x.strip() for x in _item_ids.split(",") if x.strip()]

                # Collect the context
                pv = builder.collect_context(
                    persons, config,
                    prompt_text=prompt_text,
                    photographer_mode=photographer_mode,
                    set_profile=set_profile,
                    item_ids=_item_ids)

                # Exclusion rules: only the location leaves the text, and only
                # when a room ref actually gets a slot (priority plan,
                # max_slots). Outfit + activity always stay in the text.
                builder.apply_exclusion_rules(pv, max_slots=backend.ref_slot_count)

                # The slot plan of THIS backend, before the prompt is rendered:
                # the text names each slotted person / room / item by its slot
                # (<ref N>) and resolve_reference_slots below sends exactly
                # that plan (docs/edit-prompts.md §4).
                _plan_slots(builder, pv, backend, set_profile=set_profile,
                            profile_reference=profile_reference,
                            active=not pv.no_person_detected or bool(profile_reference))

                # Append the RP scene context to the scene prompt
                pv.scene_prompt = prompt_text
                if rp_scene_context:
                    pv.scene_prompt += f", {rp_scene_context}"
                    logger.info("RP scene context appended: %s", rp_scene_context[:120])

                # Items (props) as a scene addition. The slot position is
                # assigned in the resolve_reference_slots step; here only the
                # text description is appended.
                if pv.items:
                    _item_bits = []
                    for _it in pv.items:
                        _n = _it.get("name", "")
                        _d = _it.get("description", "")
                        if _n and _d:
                            _item_bits.append(f"{_n} ({_d})")
                        elif _n:
                            _item_bits.append(_n)
                    if _item_bits:
                        pv.scene_prompt += f", scene includes props: {', '.join(_item_bits)}"
                        logger.info("Item props appended: %s", ", ".join(_item_bits))

                # Clean scene_prompt (defense in depth, plan 4.2.1b)
                pv.scene_prompt = builder.sanitize_scene_prompt(pv.scene_prompt, pv)

                # Set style and negative prompt
                pv.prompt_style = prompt_style
                pv.negative_prompt = negative_prompt

                if set_profile:
                    logger.info("PROFILE IMAGE MODE ACTIVE")

                # Assemble the prompt via the target-model adapter
                from app.core.prompt_adapters import (
                    get_target_model, render as adapter_render,
                    canonical_to_dict, maybe_enhance_via_llm)
                _backend_model = getattr(backend, "model", "") if backend else ""
                _target_model = get_target_model(
                    getattr(backend, "image_family", "") if backend else "",
                    _backend_model)
                assembled = adapter_render(pv, _target_model)
                template_prompt = assembled["input_prompt_positiv"]
                prompt_without_style = assembled["prompt_without_style"]

                # A photo the hub's Magic Prompt renders gets the simple form: the
                # tool's words + "X is wearing …" per person, the reference
                # sentences after the slot plan below — no LLM rewrite here.
                from app.imagegen import magic_prompt as _magic_sp
                if (not set_profile and (input_data.get("occasion") or "").strip() == "photo"
                        and _magic_sp.value_for(backend) is True):
                    from app.core.scene_photo import simple_tool_prompt
                    _simple_subject = simple_tool_prompt(prompt_text, [p.name for p in pv.persons])
                    enhanced_prompt = _cfg_mod.join_style_prompt(prompt_style, _simple_subject)
                    _prompt_method = "simple_magic_prompt"
                    logger.info("Photo with Magic Prompt: simple form, no LLM rewrite")
                else:
                    # Optional LLM enhancement: the use-case instruction takes
                    # precedence (central, not per character) — it comes from the use case.
                    _wf_instruction = _ucp.get("prompt_instruction", "")
                    enhanced_prompt, _prompt_method = maybe_enhance_via_llm(
                        template_prompt, pv,
                        target_model=_target_model,
                        prompt_instruction=_wf_instruction)
                    enhanced_prompt, _prompt_method = _keep_reference_tokens(
                        template_prompt, enhanced_prompt, _prompt_method)
                _canonical_dict = canonical_to_dict(pv)

                # Variables the rest of this function still reads
                appearances = [{"name": p.name, "appearance": p.appearance} for p in pv.persons]
                agent_mentioned = any(p.is_agent for p in pv.persons)
                no_person_detected = pv.no_person_detected
            else:
                # auto_enhance=False: the caller already enriched the prompt
                input_appearances = input_data.get("appearances")
                if input_appearances is not None:
                    persons = builder.detect_persons(
                        prompt_text, explicit_appearances=input_appearances)
                else:
                    persons = builder.detect_persons(
                        "", character_names=[character_name] if character_name else [])

                from app.core.prompt_builder import PromptVariables
                pv = PromptVariables()
                pv.persons = persons
                pv.negative_prompt = negative_prompt
                # The portrait slot planner excludes room, other people and
                # items. Only the explicitly requested current portrait can
                # fill the creating character's reference slot.
                pv.set_profile = set_profile

                # Resolve the reference images (style conditioning of the render).
                # profile_only: profile image instead of the outfit image (e.g.
                # outfit creation). Profile creation has no implicit references.
                # reference_image_override replaces the rendered character's
                # own reference, but only with a file from its model_refs
                # directory — anything else is ignored with a warning.
                _profile_only = bool(input_data.get("profile_only", False))
                _ref_override = str(input_data.get("reference_image_override") or "").strip()
                if not set_profile:
                    for idx, p in enumerate(persons, 1):
                        ref = ""
                        if _ref_override and p.name == character_name:
                            from app.core.model_refs import checked_reference_override
                            ref = checked_reference_override(p.name, _ref_override)
                        if not ref:
                            ref = builder._resolve_person_ref_image(p, profile_only=_profile_only)
                        if ref:
                            pv.ref_images[idx] = ref
                    if _ref_override:
                        from app.core.model_refs import checked_reference_override
                        for _extra in input_data.get("extra_reference_images") or []:
                            _checked = checked_reference_override(character_name, str(_extra))
                            if _checked:
                                pv.extra_ref_images.append(_checked)
                # profile_only = variant/outfit portrait: no location (neither
                # location prompt nor ref_image_room). Otherwise, with FLUX_BG,
                # the location image would push out the profile reference slot.
                if not _profile_only:
                    builder._collect_location(pv)
                _plan_slots(builder, pv, backend, set_profile=set_profile,
                            profile_reference=profile_reference)

                appearances = [{"name": p.name, "appearance": p.appearance} for p in persons]
                agent_mentioned = any(p.is_agent for p in persons)
                no_person_detected = False

                # A portrait drawn from a slotted reference names it at the
                # head of its character block (the style's {character} slot).
                _portrait = _portrait_character(pv, _style_character)
                if _portrait != _style_character:
                    prompt_style = _cfg_mod.get_use_case_prompts(
                        _uc_name, _uc_img_model,
                        clothed=bool(input_data.get("clothed", True)),
                        character=_portrait).get("prompt_style", "")
                enhanced_prompt = prompt_text
                prompt_without_style = prompt_text
                if prompt_style:
                    enhanced_prompt = _cfg_mod.join_style_prompt(
                        prompt_style, enhanced_prompt, _style_character)
                logger.info("Auto-enhance disabled (prompt enriched by the caller)")

                # Canonical metadata for re-creation also on the auto_enhance=False
                # path (e.g. Instagram). The original prompt goes to the backend
                # 1:1, but the canonical form is stored so "rebuild prompt" can
                # later render it through the adapter.
                from app.core.prompt_adapters import (
                    get_target_model, canonical_to_dict)
                _backend_model = getattr(backend, "model", "") if backend else ""
                _target_model = get_target_model(
                    getattr(backend, "image_family", "") if backend else "",
                    _backend_model)
                appearances = [{"name": p.name, "appearance": p.appearance} for p in pv.persons]
                # Stored canonical form: without the portrait's slot token.
                from app.imagegen.edit_prompt import strip_refs as _strip_style_refs
                pv.prompt_style = _strip_style_refs(prompt_style) or "photorealistic"
                pv.scene_prompt = prompt_text
                # Mood/activity/outfit from the current character state for the rebuild context
                try:
                    from app.models.character import (
                        get_character_current_feeling,
                        get_effective_activity)
                    if character_name:
                        _mood = get_character_current_feeling(character_name) or ""
                        if _mood:
                            pv.prompt_mood = _mood
                        _act = get_effective_activity(character_name) or ""
                        if _act:
                            pv.prompt_activity = _act
                        _outfit = render_outfit(character_name=character_name).get("full", "") or ""
                        if _outfit and persons:
                            pv.prompt_outfits[1] = f"{persons[0].actor_label or persons[0].name} is wearing {_outfit}"
                except Exception:
                    pass
                template_prompt = enhanced_prompt
                _prompt_method = "caller_provided"
                _canonical_dict = canonical_to_dict(pv)

            # Make the enhanced prompt available to the caller — thread-local
            # first, so parallel generations do not overwrite each other (race
            # between an Instagram post and expression regen).
            # self.last_enhanced_prompt stays for non-threaded callers.
            # Stored without the slot tokens: a re-render (regenerate,
            # Instagram, Improvements) plans its own slots.
            from app.imagegen.edit_prompt import strip_refs as _strip_refs
            self._meta_tls.last_enhanced_prompt = _strip_refs(enhanced_prompt)
            self.last_enhanced_prompt = self._meta_tls.last_enhanced_prompt
            prompt_without_style = _strip_refs(prompt_without_style)
            template_prompt = _strip_refs(template_prompt)

            # Remember the start time for logging
            _gen_start = time.time()

            # Generation via backend — the model comes from the backend attribute.
            workflow_model = getattr(backend, 'model', "")

            _ow = input_data.get("override_width")
            _oh = input_data.get("override_height")
            # Priority: override > per-agent config > backend > 1024
            params = {
                "width": _ow or cfg.get("width", getattr(backend, 'width', 1024)),
                "height": _oh or cfg.get("height", getattr(backend, 'height', 1024)),
                # The handoff (ImageBackend.generate) reads the occasion to
                # decide whether a backend without a negative input folds the
                # negative into the prompt (occasions.folds_negative).
                "occasion": (input_data.get("occasion") or "").strip(),
            }
            logger.info("Size: %sx%s (override_w=%s, override_h=%s)", params["width"], params["height"], _ow, _oh)
            _model_key = "model"
            if workflow_model:
                params[_model_key] = workflow_model
            # Model override from the dialog selection (highest priority)
            model_override = input_data.get("model_override", "").strip()
            if model_override:
                params[_model_key] = model_override

            # Sampling params (read by A1111-style backends)
            if hasattr(backend, 'guidance_scale'):
                params["guidance_scale"] = backend.guidance_scale
            if hasattr(backend, 'num_inference_steps'):
                params["num_inference_steps"] = backend.num_inference_steps
            if hasattr(backend, 'checkpoint'):
                params["checkpoint"] = backend.checkpoint
            if hasattr(backend, 'sampler'):
                params["sampler"] = backend.sampler
            if hasattr(backend, 'scheduler'):
                params["scheduler"] = backend.scheduler
            if hasattr(backend, 'sampling_method'):
                params["sampling_method"] = backend.sampling_method
            if hasattr(backend, 'schedule_type'):
                params["schedule_type"] = backend.schedule_type

            # LoRAs: dialog selection (from the endpoint-filtered per-world LoRA
            # library) goes straight into lora_inputs — localai builds <lora:>
            # prompt tags from it, openai_diffusion lora_NN/strength_NN params.
            if backend.api_type in ("localai", "openai_diffusion"):
                _dialog_loras = input_data.get("loras")
                if _dialog_loras:
                    params["lora_inputs"] = [
                        l for l in _dialog_loras
                        if isinstance(l, dict) and (l.get("name") or "None") != "None"
                    ]

            # Resolve the reference slots for the generation (conditioning).
            # Workflows with reference slots (e.g. QWEN_STYLE) get the resolved
            # reference images injected directly into the generation.
            if set_profile:
                pv.profile_reference = profile_reference
            if (not no_person_detected or profile_reference) and pv:
                face_refs = builder.resolve_reference_slots(
                    pv, max_slots=backend.ref_slot_count)
                params["reference_images"] = face_refs["reference_images"]
                if face_refs.get("reference_roles"):
                    params["reference_roles"] = face_refs["reference_roles"]
                if _simple_subject is not None:
                    # One sentence per slotted picture, saying what to take from it.
                    from app.core.scene_photo import with_ref_sentences
                    _slotted = params.get("reference_images") or {}
                    _roles = {k: v for k, v in (face_refs.get("reference_roles") or {}).items() if _slotted.get(k)}
                    enhanced_prompt = _cfg_mod.join_style_prompt(
                        prompt_style, with_ref_sentences(_simple_subject, _roles))
                enhanced_prompt = _with_extra_reference_prompt(
                    enhanced_prompt, input_data, pv, params["reference_images"], backend)
            else:
                logger.info("No person detected -> no reference images")
                face_refs = {"reference_images": {}, "has_reference_slots": False}

            # Certification is valid only when the explicit, frozen reference
            # actually conditions THIS attempt, including routed re-runs. An
            # edit of a reference image (``require_reference``) needs the
            # same: a backend without a reference slot would draw from the
            # text alone — never silently (Ruling A74b); routing moves on to
            # the next chain entry without a cooldown.
            if input_data.get("record_provenance") or input_data.get("require_reference"):
                reference = str(input_data.get("reference_image_override") or "").strip()
                # The slot holds the containment gate's RESOLVED path; compare
                # resolved forms so a relative or symlinked storage dir matches.
                slotted = set()
                for _slot_path in (params.get("reference_images") or {}).values():
                    try:
                        slotted.add(Path(str(_slot_path)).resolve())
                    except (OSError, RuntimeError, ValueError):
                        pass
                if (backend.ref_slot_count < 1 or not reference or
                        Path(reference).resolve() not in slotted):
                    from app.imagegen.base import BackendNotApplicableError
                    raise BackendNotApplicableError(
                        backend, "The routed backend takes no reference image; the face view needs one"
                        if input_data.get("record_provenance") else
                        "The routed backend takes no reference image; this render is an edit of one")

            # Post-processing happens externally (pull model, see
            # postprocess_trigger.py + /api/images). The generation itself
            # (incl. reference_images for conditioning above) is unaffected.

            _display_model = params.get("model") or getattr(backend, 'model', 'N/A')
            logger.info("Starting image generation on %s (%s)", backend.name, backend.api_url)
            logger.info("Model: %s", _display_model)
            logger.debug("Params: %s", params)

            # Context for the CENTRAL logging in backend.generate() (final_prompt,
            # backend, model, LoRAs, refs, duration and seed are set by generate() itself).
            _log_meta = {
                "agent_name": character_name,
                "original_prompt": prompt_text,
                "appearances": appearances,
                "agent_mentioned": agent_mentioned,
                "auto_enhance": auto_enhance,
                "context": {k: v for k, v in {
                    "mood": pv.prompt_mood if pv else "",
                    "activity": pv.prompt_activity if pv else "",
                    "location": pv.prompt_location if pv else "",
                }.items() if v},
                "pose_prompt": params.get("pose_prompt", ""),
                "expression_prompt": params.get("expression_prompt", ""),
                "pose_checked_from": input_data.get("_pose_checked_from", ""),
            }
            def _op(b):
                def _gen():
                    # Activate the tracker only here: this runs in the channel
                    # worker, i.e. exactly when the GPU work starts — queue time
                    # shows up in the panel as pending, not as running.
                    try:
                        from app.core.task_router import match_queue_name
                        _tq.track_activate(
                            _track_id,
                            queue_name=match_queue_name(b.name) or "",
                            provider=b.name)
                    except Exception:
                        pass
                    return b.generate(enhanced_prompt, negative_prompt, params,
                                      log_meta=_log_meta)

                # EVERY backend runs over the channel-limited GPU queue: the
                # channel matches backend:<name> with its own max_concurrent,
                # so a job waits once that backend's limit is reached (as with
                # ComfyUI/A1111). Cloud/OpenAI backends used to run directly
                # (return _gen()) → unlimited parallelism. It is also the ONE
                # handoff that checks the world's media master switch.
                return self.run_on_backend_channel(
                    b, _gen, task_type="image_generation",
                    agent_name=character_name)

            # A191: the queue panel's Cancel of this render's track stops the render (its GPU task, a polled
            # gateway job) — before, it only marked the row while the render went on.
            from app.imagegen.base import CANCEL_SCOPE, CancelScope
            _scope = CancelScope(parent=CANCEL_SCOPE.get())
            _tq.on_track_cancel(_track_id, _scope.cancel)
            _scope_token = CANCEL_SCOPE.set(_scope)
            try:
                images, backend = self.run_on_backend(
                    backend, op=_op, character_name=character_name)
            finally:
                CANCEL_SCOPE.reset(_scope_token)
                _tq.drop_track_cancel(_track_id)

            _gen_duration = time.time() - _gen_start
            logger.info("SUCCESS - %d image(s) generated via %s (%.1fs)", len(images), backend.name, _gen_duration)

            # Image prompt logging now happens CENTRALLY in backend.generate()
            # (with the final, trigger-injected prompt) — via log_meta above.

            # 1. Save the images/videos to disk first.
            gallery_character = self._resolve_gallery_character(
                character_name, prompt_text, rp_context, input_data,
                skip_gallery=skip_gallery, set_profile=set_profile)

            images_dir = get_character_images_dir(gallery_character)
            saved_files = []
            timestamp = int(time.time())

            for i, image_bytes in enumerate(images, 1):
                ext = self._detect_media_extension(image_bytes)
                # The file name keeps the agent's name (origin hint) but lives
                # under gallery_character/images/.
                file_name = f"{character_name}_{timestamp}_{uuid.uuid4().hex[:8]}_{i}{ext}"
                image_path = images_dir / file_name
                image_path.write_bytes(image_bytes)
                if not skip_gallery:
                    add_character_image(gallery_character, file_name)
                    add_character_image_prompt(gallery_character, file_name, prompt_without_style)
                saved_files.append(file_name)

            if not saved_files:
                # track_finish happens in the handler below.
                raise ImageSaveError("the images could not be saved")

            logger.info("Saved images: %s", ", ".join(saved_files))

            if not set_profile:
                lowered = prompt_text.lower()
                set_profile = "profilbild" in lowered or "profile image" in lowered or "avatar" in lowered

            if set_profile:
                set_character_profile_image(character_name, saved_files[0])
                logger.info("Set as profile image: %s", saved_files[0])

            # Post-processing happens externally (pull model): after saving, a
            # trigger is sent to the external service (see postprocess_trigger),
            # which pulls the finished image, edits it and writes it back via
            # /api/images.

            # Save image metadata (skill, backend, duration)
            _location = get_character_current_location(character_name) or ""
            _room_id = get_character_current_room(character_name) or ""
            _lora_meta = [
                {"name": l.get("name", "None"), "strength": l.get("strength", 1.0)}
                for l in params.get("lora_inputs", [])
                if l.get("name") and l["name"] != "None"
            ]
            # Reference image names for the metadata
            # Depending on the workflow the references live in face_refs instead of params
            from app.imagegen.source_refs import meta_paths as _source_ref_paths
            _ref_source = params.get("reference_images") or face_refs.get("reference_images") or {}
            _ref_meta = {}
            for _rk, _rv in _ref_source.items():
                _ref_meta[_rk] = os.path.basename(_rv) if _rv else ""
            # Origin: when the image lands in a FOREIGN gallery (a character
            # other than the creator), the creator is noted in `from_character`.
            # The frontend then shows a marker on the image and the image info
            # names explicitly who it came from.
            _from_character = character_name if gallery_character != character_name else ""
            _meta = {
                "backend": backend.name,
                "backend_type": backend.api_type,
                "negative_prompt": negative_prompt,
                "from_character": _from_character,
                "guidance_scale": params.get("guidance_scale"),
                "num_inference_steps": params.get("num_inference_steps") or params.get("steps"),
                "duration_s": round(_gen_duration, 1),
                "created_at": utc_now_iso(),
                "location": _location,
                "room_id": _room_id,
                "seed": params.get("seed", 0),
                "loras": _lora_meta,
                # Model: priority params (dialog override / workflow default) >
                # backend.model > backend.last_used_checkpoint > backend.checkpoint,
                # so that cloud backends without a workflow (Together/CivitAI)
                # also show a model name in the image info.
                "model": (
                    params.get("model")
                    or params.get("unet")
                    or getattr(backend, "model", "")
                    or getattr(backend, "last_used_checkpoint", "")
                    or getattr(backend, "checkpoint", "")
                    or ""),
                "reference_images": _ref_meta,
                # The exact files, so a regenerate renders with them again
                # (app/imagegen/source_refs.py).
                "reference_paths": _source_ref_paths(_ref_source),
                "target_model": locals().get("_target_model", ""),
                "canonical": locals().get("_canonical_dict", {}),
                "template_prompt": locals().get("template_prompt", ""),
                "prompt_method": locals().get("_prompt_method", "template"),
                "items_used": list(locals().get("_item_ids") or []),
                # Owner + files of this generation — lets same-turn consumers
                # (e.g. SendMessage attach_image) reference the image without
                # rescanning the gallery.
                "gallery_character": gallery_character,
                "filenames": list(saved_files),
                # The prompt the engine really received (ImageBackend.generate
                # writes it into the log meta of the successful attempt).
                "final_prompt": _log_meta.get("final_prompt", "") if isinstance(_log_meta, dict) else "",
            }
            # What the edit-prompt normaliser did (reference images only).
            if isinstance(_log_meta, dict) and _log_meta.get("edit_prompt"):
                _meta["edit_prompt"] = _log_meta["edit_prompt"]
            # Magic Prompt: whether it was sent and the prompt the hub really used.
            if isinstance(_log_meta, dict):
                for _k in ("magic_prompt", "revised_prompt"):
                    if _k in _log_meta:
                        _meta[_k] = _log_meta[_k]
            # Store thread-local (for parallel callers)
            # + mirror on the instance (backward compat for non-threaded callers)
            self._meta_tls.last_image_meta = _meta
            self.last_image_meta = _meta

            if not skip_gallery:
                from app.models.character import add_character_image_metadata
                for fn in saved_files:
                    add_character_image_metadata(gallery_character, fn, _meta)

            # Post-processing hand-off (pull model): notify an external service
            # about scene/chat images. Avatar/profile images are excluded
            # (set_profile) — they are the reference sources, not PP targets.
            # Fire-and-forget; no image bytes are sent.
            if not skip_gallery and not set_profile:
                try:
                    from app.core import postprocess_trigger
                    for fn in saved_files:
                        postprocess_trigger.trigger(images_dir / fn, "scene")
                except Exception as _pp_err:  # noqa: BLE001
                    logger.debug("postprocess trigger skipped: %s", _pp_err)

            logger.info("=" * 80)
            logger.info("IMAGE GENERATION FINISHED (via %s)", backend.name)
            logger.info("=" * 80)

            # The situation comment + image analysis (seconds of LLM time) are
            # NOT run here: the façade first stores the routing marks, then
            # runs this step (``_finish``) — so an Improvements scan never sees
            # a fallback image unmarked while the vision LLM works, and a
            # failing analysis cannot lose the marks. The tracked task stays
            # open until the step has run.
            after = None
            if skip_gallery:
                logger.debug("Image analysis skipped (skip_gallery=True)")
                _tq.track_finish(_track_id)
            else:
                _subjects = ([p["name"] for p in appearances]
                             if photographer_mode and appearances else None)
                after = functools.partial(
                    self._post_render, track_id=_track_id,
                    character_name=character_name,
                    gallery_character=gallery_character,
                    image_path=images_dir / saved_files[0],
                    files=list(saved_files), rp_context=rp_context,
                    photographer_subjects=_subjects)
            return GenerationResult(text=_result_text(gallery_character, saved_files, None),
                                    meta=_meta,
                                    gallery_character=gallery_character,
                                    files=list(saved_files),
                                    skip_gallery=skip_gallery,
                                    after=after)

        except Exception as e:
            _tq.track_finish(_track_id, error=str(e)[:200])
            _log_image_failure(locals(), _name_once(backend.name, str(e)))
            raise

    def generate_from_input(self, prompt: str, *, raise_load: bool = False) -> str:
        """String façade of the image pipeline — the TakePhoto tool, Instagram,
        story images, frames, portraits and variants call it with a JSON
        payload (keys: ``_parse_input``).

        ``raise_load`` (opt-in; the garment image steps): load, the media
        switch and a user's cancel — ``BackendBusyError`` /
        ``MediaGenerationDisabled`` / ``GenerationCancelled`` /
        ``GpuTaskCancelled`` — are RAISED instead of answered as an ``Error: …`` string, so a caller
        that must tell load from a defect (a chain that persists refusals)
        can. Every other caller keeps the string contract.

        ``backend`` = an EXPLICIT backend: exactly that one renders, no
        routing, no fallback ("switching behind a chosen backend is worse than
        failing"). Otherwise the payload's ``occasion`` (default ``"photo"``)
        is routed (``app.imagegen.routing.run_routed``): the character's own
        match first, then the occasion chain; a backend FAILURE re-runs the
        whole render on the next entry, and the image meta records
        ``routing`` (+ ``fallback_from`` when it was not the first position).

        Returns the success text or an ``Error: …`` string (the prefix every
        string caller recognises). A failure names its backend exactly once:
        ``BackendFailedError`` already reads "<name>: <cause>", any other
        error of a render gets that prefix here unless its text starts with
        it. Raises ``LoraNotAllowedError`` for an explicitly picked LoRA that
        the library does not associate with the EXPLICIT backend (a route
        maps it to 400)."""
        if not media_generation_enabled():
            logger.info("Image generation refused: media generation is "
                        "disabled for this world")
            if raise_load:
                raise MediaGenerationDisabled("Media generation is disabled for this world")
            return "Error: Media generation is disabled for this world"
        if not self.enabled:
            return "Error: Image generation is not available. No instance configured or reachable."

        input_data = self._parse_input(prompt)
        prompt_text = input_data.get("prompt", "")
        character_name = (input_data.get("agent_name") or "").strip()
        require_media_character(character_name)
        # A render whose whole description is the character block of the
        # use-case style (the profile portrait) carries an empty prompt.
        if not (prompt_text or "").strip() and not str(input_data.get("style_character") or "").strip():
            return "Error: No image description given."
        if not character_name:
            return "Error: Character name missing for storing the image."

        # Optional LLM pose check of the subject prompt (routing switch of the
        # occasion, or the dialog's override) — here, before routing, so the
        # LLM wait never holds a backend slot and every re-run renders the
        # same checked prompt.
        from app.imagegen import pose_check as _pose_check
        _checked, _did = _pose_check.apply(
            (input_data.get("occasion") or "photo").strip(), prompt_text,
            override=_pose_check.parse_override(input_data.get("pose_check")),
            character=character_name)
        if _did:
            input_data["_pose_checked_from"] = prompt_text
            input_data["prompt"] = prompt_text = _checked

        # Resolve only the server's current portrait, never a caller-supplied
        # path. Capture it once before routing so every re-run uses the same
        # identity source even if another render changes the profile meanwhile.
        if input_data.get("set_profile") and input_data.get("use_source_as_reference"):
            filename = get_character_profile_image(character_name)
            root = get_character_images_dir(character_name).resolve()
            reference = (root / filename).resolve()
            if (not filename or not reference.is_relative_to(root)
                    or not reference.is_file()):
                raise PortraitReferenceError("No current portrait is available as a reference.")
            input_data["_profile_reference"] = str(reference)

        from app.core.lora_library import LoraNotAllowedError
        from app.imagegen.base import BackendFailedError
        from app.imagegen.occasions import UnknownOccasionError
        from app.imagegen.routing import (NoRouteError, is_character_match,
                                          route_meta, run_routed)
        # Will the render slot an identity reference? Decided from the request
        # (the slot budget is the backend's, known only after resolution): an
        # explicit reference override, or a character with a profile image.
        has_ref = (bool(input_data.get("_profile_reference"))
                   or bool(input_data.get("reference_image_override"))
                   or render_has_reference_image(
                       character_name, set_profile=bool(input_data.get("set_profile"))))
        explicit = (input_data.get("backend") or "").strip()
        # The backend the render currently runs on — names the backend in the
        # error text of a failure that does not carry it itself.
        rendering = {"name": ""}
        try:
            if explicit:
                backend = self._wait_for_explicit_backend(explicit, has_input_image=has_ref)
                if not backend:
                    return (f"Error: backend '{explicit}' is not available "
                            f"(disabled, offline, or cooling down).")
                logger.info("Explicit backend: %s", explicit)
                rendering["name"] = backend.name
                return self._finish(
                    self.generate_on_backend(backend, input_data, explicit=True), {})

            occasion = (input_data.get("occasion") or "photo").strip()

            def _render(b: ImageBackend) -> GenerationResult:
                rendering["name"] = b.name
                data = dict(input_data)
                # A stored model name belongs to the character's OWN backend
                # match; on any other chain entry it would name a model that
                # backend does not have.
                if (data.get("model_override")
                        and not is_character_match(occasion, character_name, b.name)):
                    logger.info("Model override %r dropped: %s is not the "
                                "character's own match", data["model_override"], b.name)
                    data["model_override"] = ""
                return self.generate_on_backend(b, data, explicit=False)

            result, route = run_routed(occasion, _render, character=character_name,
                                       has_ref=has_ref, pool=self.pool)
            return self._finish(result, route_meta(route))
        except (LoraNotAllowedError, PortraitReferenceError):
            raise
        except MediaGenerationDisabled:
            if raise_load:
                raise
            return "Error: Media generation is disabled for this world"
        except (UnknownOccasionError, NoRouteError) as e:
            logger.warning("Image generation refused: %s", e)
            return f"Error: {e}"
        except BackendBusyError as e:
            logger.warning("Image generation: backend busy (%s)", e)
            if raise_load:
                raise
            return ("Error: the image backend is busy right now — please try "
                    f"again later ({e}).")
        except Exception as e:  # noqa: BLE001 — the contract is a string
            if raise_load and isinstance(e, (GenerationCancelled, GpuTaskCancelled)):
                raise
            logger.error("Image generation failed: %s", e)
            text = str(e) or type(e).__name__
            name = rendering["name"]
            # BackendFailedError already starts with "<name>: " (exactly once);
            # a save failure is not the backend's.
            if not isinstance(e, (BackendFailedError, ImageSaveError)):
                text = _name_once(name, text)
            return f"Error: {text[:300]}"

    def _finish(self, result: "GenerationResult", rmeta: Dict[str, Any]) -> str:
        """Complete a finished render: store the routing marks FIRST, then run
        the post-render step (comment + image analysis) and answer with its
        text. The marks land milliseconds after the image instead of after
        the vision LLM, and a post-render step that fails cannot lose them;
        a failing store still runs the step (it finishes the tracked task)."""
        try:
            self._store_route_meta(result, rmeta)
        finally:
            text = self._run_after(result)
        return text

    @staticmethod
    def _run_after(result: "GenerationResult") -> str:
        """The post-render step of ``result``; its failure costs the caption,
        never the render (the image is saved and marked)."""
        if result.after is None:
            return result.text
        try:
            return result.after()
        except Exception as e:  # noqa: BLE001 — the image stands
            logger.error("Post-render step (comment/analysis) failed: %s", e)
            return result.text

    def _post_render(self, *, track_id: str, character_name: str,
                     gallery_character: str, image_path: Path, files: List[str],
                     rp_context: str,
                     photographer_subjects: Optional[List[str]]) -> str:
        """The situation comment + objective image analysis of a saved
        gallery render; returns the answer text (with the caption). Always
        finishes the render's tracked task."""
        _tq = get_task_queue()
        try:
            _tq.track_update_label(track_id, "Bildanalyse")
            logger.info("Starting image analysis + situation comment...")
            logger.debug("Image file: %s, exists: %s", image_path, image_path.exists())
            # The comment is generated from the AGENT's point of view (it took
            # the picture) but attached to the gallery_character's image.
            comment = self._generate_comment(
                character_name, rp_context=rp_context,
                photographer_subjects=photographer_subjects)
            if comment:
                logger.info("Situation comment saved")
                add_character_image_comment(gallery_character, files[0], comment)
            else:
                logger.debug("No situation comment generated (no RP context)")
            # Objective image analysis: the vision-LLM call uses the agent
            # profile (language/personality); the result is attached to the
            # image in the gallery character.
            analysis = self._generate_image_analysis(str(image_path), character_name)
            if analysis:
                from app.models.character import add_character_image_metadata
                add_character_image_metadata(gallery_character, files[0],
                                             {"image_analysis": analysis})
                logger.info("Objective image analysis saved")
            return _result_text(gallery_character, files, comment)
        finally:
            _tq.track_finish(track_id)

    def _store_route_meta(self, result: "GenerationResult", rmeta: Dict[str, Any]) -> None:
        """Add the routing fields to a finished generation: into the returned
        meta (the very dict ``last_image_meta`` holds) and into the stored
        meta of every gallery image of this run."""
        if not rmeta:
            return
        result.meta.update(rmeta)
        if result.skip_gallery:
            return
        from app.models.character import add_character_image_metadata
        for fn in result.files:
            add_character_image_metadata(result.gallery_character, fn, rmeta)


# ---------------------------------------------------------------------------
# Singleton access — consumers use this instead of fetching a skill
# ---------------------------------------------------------------------------

_service: Optional[ImageService] = None
#: The service a reset dropped: the next one takes over what it knew.
_previous: Optional[ImageService] = None


_service_lock = threading.Lock()


def get_image_service() -> ImageService:
    """Lazy singleton. Rebuilt after reset_image_service() (config reload).
    Building asks no backend anything, so no caller waits for the network: the
    probes run in the background, and until they answer the last known state
    is served. Built under a lock: hub-job resume threads may ask for it at the same
    moment right after a restart, and two pools would mean two sets of
    backend objects."""
    global _service, _previous
    service = _service
    if service is not None:
        return service
    with _service_lock:
        service = _service
        if service is not None:
            return service
        service = _service = ImageService(previous=_previous)
        _previous = None
    probes.start_round(service.backends)
    return service


def reset_image_service() -> None:
    """Drop the cached service so the next access reloads the backend pool
    (called from skill reload / admin settings save)."""
    global _service, _previous
    with _service_lock:
        _previous = _service or _previous
        _service = None
