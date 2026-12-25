"""LLM-gateway image-to-mesh backend (gateway generations/jobs API).

3D counterpart of ``OpenAIVideoBackend``: the gateway hosts an image-to-3D
workflow under a generation alias (e.g. ``Trellis2-Low``). Same async
API, but input IMAGES instead of a prompt, plus alias-specific params. Per the
client spec (``llm-gateway/docs/mesh-client-spec.md``, 2026-08-03) and the alias
schema (``GET /v1/generations/{alias}/schema``, which always wins):

    POST {api_url}/v1/generations            JSON:
        {"model": alias,
         "images": {"input_image": <base64|http-URL>},
         "params": {"input_name": …, "input_remove_background": true,
                    "input_face_num": 20000, "input_no_fingers": true},
         "mode": "async"}
        → 202 {"job_id": …}   (429/503 carry Retry-After)
    GET  {api_url}/v1/jobs/{job_id}           queued|running|done|failed
    POST {api_url}/v1/jobs/{job_id}/cancel

How MANY images go out is the alias' decision, read from its schema: a
multi-view workflow declares ``input_image_front``/``_back``/``_left``/
``_right`` and gets every view we rendered, a classic alias declares one
``input_image`` and gets the front view alone. Front is the only mandatory
view — a missing extra view is skipped, not an error.

The SAME class also drives the mesh→mesh aliases (``mesh-shrink``, spec § 3.4,
config ``category: "mesh2mesh"``): there the input is not an image but an
existing mesh, and it travels IN the request under ``files`` — never in
``params``, where the name would mean a file path on the gateway's backend:

    {"model": "mesh-shrink", "mode": "async",
     "params": {"input_name": "prop", "input_face_num": 5000},
     "files": {"input_mesh_path": "data:model/gltf-binary;base64,…"}}

``files`` is deliberately STRICT on the gateway side (unlike ``params``): an
unknown key or an unreadable value is a ``400``, a file over 64 MB a ``413``.
Both are terminal — a silently swallowed input would produce a technically
successful job on the wrong mesh. The size limit is therefore checked here
BEFORE anything is submitted. For the same reason the sha256 of whatever we
upload is kept and compared against the inputs the job view reports, so a
gateway-side mix-up shows up at the job instead of at the finished model.

Every public param name is ``input_*``; an UNKNOWN name is silently ignored by
the gateway (the alias default applies), so a stale name reaches nothing. Only
params the alias declares are sent — except when the schema is unreadable, then
the ``input_*`` names go out blind (worst case they are ignored).

The txt2hair aliases (``HAAR``, config ``category: "txt2hair"``) take no input
at all — a params-only job, neither ``images`` nor ``files``:

    {"model": "HAAR", "mode": "async",
     "params": {"input_name": "<character>_haar_s7-r…", "input_prompt": "…",
                "seed": 7, …extra_params where declared}}

and deliver ``<input_name>_strands.npy``, ``<input_name>_head.obj`` and
``info.json`` (spec docs/superpowers/specs/2026-11-13-strand-hair-design.md
§ 6.3.3; ``app/core/strand_file.py`` reads them).

``input_name`` decides the delivered FILE NAMES for mesh generation; standalone
riggers receive only ``files.input_mesh_path`` and ``input_no_fingers``. For
img2mesh it is always set;
leaving it empty makes the workflow inherit leftovers from a previous run. It
must also be UNIQUE per job (§ 3.2): a run's LOD stages live under that name on
the backend, so a later run with the same name hands the older stages out with
its own result. The caller builds the unique name (see
``service._unique_mesh_name``).
Meshing takes minutes → always ``mode:"async"`` + polling. ``MEDIA_TYPE ==
"mesh"`` keeps it out of image/video matching; the central ``generate()`` skips
image post-processing for it. Returns ALL delivered files as ``List[bytes]``;
their gateway metadata (name/mime/kind — the basis for sorting model, basecolor
and metallic apart) is exposed via ``last_result_files`` (thread-local).
"""
import base64
import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import unquote, urlparse

import requests

from app.core.log import get_logger
from app.imagegen.backends._gateway_job import poll_job, submit_job, stage_kwargs, stage_cancel
from app.imagegen.base import GatewayRejectedError, GatewayInputMismatchError, ImageBackend

logger = get_logger("image_backends")

# Purpose category of a mesh→mesh alias (mesh-shrink): it consumes a MESH, not
# an image, and must never be matched by a normal img2mesh generation.
MESH2MESH_CATEGORY = "mesh2mesh"

# Purpose category of a hair alias (HairDeck): one character image in, hair
# cards out. Kept apart from img2mesh so no mesh occasion ever picks it.
HAIR_CATEGORY = "img2hair"

# Purpose category of a strand alias (HAAR): text in, hair strands out. A
# params-only job — no ``images``, no ``files``; never matched by any other
# occasion than hair_strands.
STRANDS_CATEGORY = "txt2hair"

# Purpose category of an image strand alias (SAFE-Hair): one character image
# in, hair strands out. Never matched by any other occasion than
# hair_strands_image.
STRANDS_IMAGE_CATEGORY = "img2strands"

# Hard size limit of a file sent in ``files`` (mesh-client-spec § 1). The
# gateway answers 413 above it; refusing here keeps a doomed job out of the
# backend channel entirely.
MESH_UPLOAD_MAX_BYTES = 64 * 1024 * 1024

# data-URI mime per extension — the gateway derives the stored extension from
# it (unknown → .glb). Our stores only ever hold GLB/FBX.
_UPLOAD_MIME = {
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".fbx": "model/fbx",
}

# Alias param for the reduced LOD stages of the same job (mesh-client-spec
# § 3.2): a comma-separated list of target triangle counts, sent as a STRING.
# Only the -Object family of the Hunyuan3D chain declares it today — which
# alias that is comes from the SCHEMA, never from a name match in code.
LOD_FACES_PARAM = "input_lod_faces"

# Timeout for GET /v1/generations/<alias>/schema (seconds); /v1/models stays at 10 s.
SCHEMA_TIMEOUT_S = 30

# An input image counts as already cut out when at least this share of its
# pixels is (near) fully transparent — a real alpha cut-out, not a stray
# transparent pixel or an RGBA file that is opaque everywhere.
CUT_OUT_MIN_TRANSPARENT = 0.01
_CUT_OUT_ALPHA_MAX = 8


def image_is_cut_out(raw: bytes) -> bool:
    """True when the image bytes already carry no background: an alpha
    channel (or a palette transparency) with a real transparent area.

    Such an input must go out with ``input_remove_background: false`` — a
    second background removal on the gateway has nothing to remove and eats
    into the subject instead. An unreadable image counts as NOT cut out, so
    the configured removal still applies."""
    import io

    from PIL import Image, UnidentifiedImageError
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except (UnidentifiedImageError, OSError, ValueError):
        return False
    if "A" not in img.getbands() and "transparency" not in img.info:
        return False
    alpha = img.convert("RGBA").getchannel("A")
    total = alpha.width * alpha.height
    if not total:
        return False
    clear = sum(alpha.histogram()[:_CUT_OUT_ALPHA_MAX + 1])
    return clear / total >= CUT_OUT_MIN_TRANSPARENT


def normalize_lod_faces(value: Any) -> List[int]:
    """Requested LOD stages as a clean list of positive ints — accepts one
    number, a list, or an already comma-separated string. Duplicates are
    dropped (the gateway would bake the same stage twice), order is kept."""
    if value is None or isinstance(value, bool):
        return []
    raw: List[Any]
    if isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = str(value).replace(";", ",").split(",")
    out: List[int] = []
    for item in raw:
        try:
            n = int(float(str(item).strip()))
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in out:
            out.append(n)
    return out


class OpenAIMeshBackend(ImageBackend):
    """Gateway image-to-mesh via /v1/generations + /v1/jobs (async)."""

    MEDIA_TYPE = "mesh"
    DEFAULT_REF_SLOT_COUNT = 1

    def __init__(self, name: str, api_url: str, cost: float, env_prefix: str,
                 api_key: str = "", model: str = ""):
        super().__init__(name, api_url, cost, api_type="openai_mesh",
                         env_prefix=env_prefix)
        self.api_key = (api_key or os.environ.get(f"{env_prefix}API_KEY", "")).strip()
        self.model = (model or os.environ.get(f"{env_prefix}MODEL", "")).strip()
        self.timeout = int(os.environ.get(f"{env_prefix}TIMEOUT", "120") or 120)
        self.poll_interval = float(os.environ.get(f"{env_prefix}POLL_INTERVAL", "5.0") or 5.0)
        # max_wait budgets the RUNNING time; queue waiting is capped separately
        # (a queued job means the GPU is busy — being patient is the point of
        # having a queue on both sides).
        self.max_wait = int(os.environ.get(f"{env_prefix}MAX_WAIT", "900") or 900)
        self.max_queue_wait = int(
            os.environ.get(f"{env_prefix}MAX_QUEUE_WAIT", "0") or 0) or (self.max_wait * 4)
        self.mesh_endpoint = (os.environ.get(f"{env_prefix}MESH_ENDPOINT", "")
                              or "/v1/generations").strip().rstrip("/")
        # Alias params (schema: input_remove_background / input_face_num /
        # input_no_fingers)
        self.remove_background = str(
            os.environ.get(f"{env_prefix}REMOVE_BACKGROUND", "true")).strip().lower() \
            not in ("0", "false", "no", "off")
        self.no_fingers = str(
            os.environ.get(f"{env_prefix}NO_FINGERS", "false")).strip().lower() \
            not in ("0", "false", "no", "off")
        # 0 = not configured -> no detail param is sent and the ALIAS default
        # applies (Triposplat has no face param at all; its num_gaussians
        # default is 10000 and must stay reachable).
        self.face_num = int(os.environ.get(f"{env_prefix}FACE_NUM", "") or 0)
        # Hard ceiling for the detail count (0 = none). Config data, not a
        # family name in code: Hunyuan3D FREEZES above 40000 — the job never
        # errors, it hangs until the timeout.
        self.face_num_max = int(os.environ.get(f"{env_prefix}FACE_NUM_MAX", "") or 0)
        # Diffusion steps of the generation (alias param input_steps — the
        # multi-view Trellis2 workflow drives its sparse-structure, shape AND
        # texture sampling from this ONE primitive, default 35). 0 = not
        # configured -> nothing is sent and the alias default stands; sent
        # only where the alias declares the param (the single-view aliases
        # do not expose it).
        self.mesh_steps = int(os.environ.get(f"{env_prefix}MESH_STEPS", "") or 0)
        # Extra alias params (config ``extra_params``, a JSON object) — read
        # only by the img2hair (HairDeck), txt2hair (HAAR) and img2strands
        # (SAFE-Hair) categories
        # (input_steps, input_cfg, …), where every alias param beyond
        # input_name, the prompt and the seed comes from the backend entry,
        # like mesh-unimate's. An unparsable value is
        # ignored with a warning, never sent half.
        self.extra_params: Dict[str, Any] = {}
        raw_extra = (os.environ.get(f"{env_prefix}EXTRA_PARAMS", "") or "").strip()
        if raw_extra:
            try:
                parsed = json.loads(raw_extra)
                if isinstance(parsed, dict):
                    self.extra_params = parsed
                else:
                    logger.warning("%s: extra_params is not a JSON object — ignored", name)
            except ValueError as e:
                logger.warning("%s: extra_params is not valid JSON (%s) — ignored", name, e)
        # Alias self-discovery (image slot names, file slot name, declared
        # param names); safe fallback without schema. A multi-view alias
        # declares SEVERAL image slots (input_image_front/_back/_left/_right);
        # the classic single-view alias declares one (input_image).
        self._image_slots: List[str] = []
        self._file_slot: str = ""
        self._alias_param_names: set = set()
        self._tls = threading.local()
        self._face_schema = (False, (), "", frozenset())

    # -- result metadata ----------------------------------------------------
    @property
    def last_single_view(self) -> bool:
        """Whether this worker's animal mesh used a single-slot alias."""
        return bool(getattr(self._tls, "single_view", False))

    @property
    def last_result_rig(self) -> Optional[str]:
        """The hub job's rig field, captured on the generating worker thread."""
        return getattr(self._tls, "result_rig", None)

    @property
    def last_result_files(self) -> List[Dict[str, str]]:
        """Gateway metadata of the last downloaded results (thread-local), in
        the same order as the returned byte blobs: ``{"name", "mime", "kind"}``
        per file (e.g. ``{"name": "Spoty_articulationxl_00001_.fbx",
        "mime": "application/octet-stream", "kind": "model"}``).

        Name AND mime come from the job view together — they are the ONLY
        source for format/extension (the JPEG re-encode is per FILE, so a
        basecolor may stay PNG while the metallic map of the same job is JPEG).
        The artifact tokens in the name (``_basecolor`` / ``_metallic`` /
        ``_articulationxl``) are what sorts the files apart."""
        return [dict(f) for f in (getattr(self._tls, "result_files", []) or [])]

    @property
    def last_photo_application(self) -> Dict[str, Any]:
        """Photo-control verdict from the exact schema used for this worker's payload."""
        return dict(getattr(self._tls, 'photo_application', {}) or {})

    @property
    def last_job_id(self) -> str:
        """The separate generation job ID, captured on its worker thread."""
        return getattr(self._tls, "job_id", "")

    # -- input identity -----------------------------------------------------
    # The gateway once ran two jobs on the same input file name and delivered
    # one client the other one's mesh. Its fix reports the stored inputs with
    # their sha256 in the job view (``input_images[]``, analogous to
    # ``results[]``); we hash what we upload anyway, so the swap becomes
    # detectable at the job instead of at the finished model. An OLD gateway
    # simply carries no such field — then there is nothing to compare and
    # nothing to warn about.
    INPUT_LIST_KEYS = ("input_images", "inputs", "input_files")

    def _remember_input(self, raw: bytes) -> str:
        """sha256 of the bytes we are about to upload, appended to the run's
        list (thread-local — a multi-view run uploads several images).
        Returns the digest for the job-start log."""
        digest = hashlib.sha256(raw).hexdigest()
        if not isinstance(getattr(self._tls, "input_sha256s", None), list):
            self._tls.input_sha256s = []
        self._tls.input_sha256s.append(digest)
        return digest

    def _check_input_identity(self, sd: Dict[str, Any], job_id: str) -> None:
        """Compare our uploaded inputs against the job view's input list.

        Raises ``GatewayInputMismatchError`` when the gateway reports an input
        hash that is NOT one of ours — the job ran on somebody else's bytes.
        One of ours missing from the report is no mismatch: the gateway lists
        only some input kinds with a digest (a face-retexture job reports its
        reference image under ``input_images`` but the uploaded mesh only as
        ``<upload:… (24.3 MB)>``, without sha256). No list (old gateway), no
        digest (http URLs the gateway fetched itself) or a list without any
        sha256 → no check, no warning.
        """
        want = list(getattr(self._tls, "input_sha256s", None) or [])
        if not want:
            return
        entries: List[Any] = []
        for key in self.INPUT_LIST_KEYS:
            val = sd.get(key)
            if isinstance(val, list) and val:
                entries.extend(val)
        got = [str(e.get("sha256") or "").strip().lower()
               for e in entries if isinstance(e, dict)]
        got = [h for h in got if h]
        if not got:
            return
        foreign = [h for h in got if h not in want]
        if not foreign:
            logger.debug("%s: job %s input confirmed (%d of %d sha256 reported)",
                         self.name, job_id, len(set(got)), len(want))
            return
        raise GatewayInputMismatchError(
            f"{self.name}: job {job_id} ran on a DIFFERENT input than we "
            f"uploaded (the gateway stored sha256 "
            f"{', '.join(h[:12] for h in foreign)}, ours are "
            f"{', '.join(h[:12] for h in want)}) — result discarded")

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def check_availability(self) -> bool:
        if not self.model:
            logger.warning("%s: no model/alias configured", self.name)
            self._mark_unavailable()
            return False
        if not self.api_key:
            # The gateway answers every keyless request with 401: do not ask
            # it (an empty test instance used to send one probe per seeded
            # alias on every service start and filled the hub's call log).
            logger.info("%s: no API key — not probed, unavailable", self.name)
            self._mark_unavailable()
            return False
        try:
            r = requests.get(f"{self.api_url}/v1/models",
                             headers=self._headers(), timeout=10)
            if r.status_code in (401, 403):
                logger.warning("%s: auth refused (HTTP %d)", self.name, r.status_code)
                self._mark_unavailable()
                return False
            if r.status_code != 200:
                self._mark_unavailable()
                return False
        except Exception as e:
            logger.debug("%s: not reachable: %s", self.name, e)
            self._mark_unavailable()
            return False
        # The alias schema at most every DISCOVERY_HOLD_S (base.py); a held
        # read keeps its slots and the face schema as last published.
        if self._discovery_due("schema"):
            self._fetch_alias_schema()
        if self.category == "face_retexture" and not self._face_schema[0]:
            self._mark_unavailable()
            return False
        self._mark_available()
        return True

    def _fetch_alias_schema(self) -> None:
        """Reads the input slots + declared param names from the alias schema
        (e.g. ``input_image`` for img2mesh, ``input_mesh_path`` for shrink).

        ALL image slots are kept, in declaration order: a multi-view alias
        declares ``input_image_front``/``_back``/``_left``/``_right``, the
        classic one a single ``input_image``."""
        # Publish only a fully fetched/validated face schema, never partial fields.
        face_schema = (False, (), "", frozenset())
        try:
            r = requests.get(f"{self.api_url}/v1/generations/{self.model}/schema",
                             headers=self._headers(), timeout=SCHEMA_TIMEOUT_S)
            if r.status_code != 200:
                self._discovery_failed("schema")
                return
            sd = r.json() if r.content else {}
            if not isinstance(sd, dict):
                self._discovery_failed("schema")
                return
            images = sd.get("images") or []
            slots: List[str] = []
            if isinstance(images, list):
                for entry in images:
                    slot = (entry.get("name") if isinstance(entry, dict)
                            else str(entry)) or ""
                    if slot:
                        slots.append(str(slot))
            elif isinstance(images, dict):
                slots = [str(k) for k in images if str(k)]
            file_slot = ""
            # Non-image input slots (mesh→mesh: input_mesh_path). Same shape as
            # the image slots; absent on every img2mesh alias.
            files = sd.get("files") or []
            if isinstance(files, list) and files:
                first = files[0]
                slot = (first.get("name") if isinstance(first, dict) else str(first)) or ""
                if slot:
                    file_slot = slot
            elif isinstance(files, dict) and files:
                file_slot = next(iter(files))
            # Declared param names — optional params (e.g.
            # input_texture_resolution) are only sent when the alias really
            # declares them.
            raw_params = sd.get("params") or []
            names = set()
            if isinstance(raw_params, dict):
                names = {str(k).strip().lower() for k in raw_params}
            elif isinstance(raw_params, list):
                for entry in raw_params:
                    n = (entry.get("name") if isinstance(entry, dict) else entry) or ""
                    if n:
                        names.add(str(n).strip().lower())
            face_schema = (bool(slots and file_slot), tuple(slots), file_slot, frozenset(names))
            if self.category != "face_retexture":
                if slots:
                    self._image_slots = slots
                if file_slot:
                    self._file_slot = file_slot
                self._alias_param_names = names
            self._discovery_done("schema")
            logger.info("%s: Alias-Schema gelesen (image_slots=%s, file_slot=%s, "
                        "params=%s)", self.name,
                        slots or ["input_image"],
                        file_slot or "-", sorted(names) or "?")
        except Exception as e:
            self._discovery_failed("schema")
            logger.debug("%s: alias schema not readable: %s", self.name, e)
        finally:
            if self.category == "face_retexture":
                self._face_schema = face_schema

    @staticmethod
    def _slot_view(slot: str) -> str:
        """The VIEW a slot name asks for: ``back`` / ``left`` / ``right`` when
        the name carries that token, otherwise ``front``.

        So ``input_image_back`` is the back view and the classic single slot
        ``input_image`` is the front view — the same rule maps our reference
        keys and the alias' slot names onto one another."""
        low = str(slot or "").lower()
        for view in ("back", "left", "right"):
            if view in low:
                return view
        return "front"

    @classmethod
    def _input_images(cls, params: Dict[str, Any]) -> Dict[str, str]:
        """The input images of this run as ``{view: local path | URL}``.

        ``reference_images`` is keyed by view (``front``/``back``/…); the token
        rule of ``_slot_view`` also catches the legacy key ``input_image``,
        which lands on ``front``. The first entry per view wins. Only when the
        refs carry no front view does ``source_image_path`` fill it in."""
        views: Dict[str, str] = {}
        refs = params.get("reference_images") or {}
        if isinstance(refs, dict):
            for key, path in refs.items():
                if "face" in str(key).lower():
                    continue  # Texture close-up, never a reconstruction camera.
                if path:
                    views.setdefault(cls._slot_view(key), str(path))
        src = str(params.get("source_image_path") or "")
        if src:
            views.setdefault("front", src)
        return views

    @staticmethod
    def mesh_slot_views(body: str, main: str, views: Dict[str, str],
                        slots: List[str]) -> Dict[str, str]:
        """Choose body-dependent views for the actually selected alias."""
        views = {v: p for v, p in views.items() if v != "face"}
        if body == "animal":
            if len(slots) <= 1:
                return {"front": main}
            return {"front": views.get("front") or main, "left": main,
                    **{v: views[v] for v in ("back", "right") if views.get(v)}}
        return {"front": main,
                **{v: views[v] for v in ("back", "left", "right") if views.get(v)}}

    @classmethod
    def select_slot_images(cls, slots: List[str],
                           view_paths: Dict[str, str]) -> Dict[str, str]:
        """Maps the alias' image slots onto the views we hold: ``{slot: path}``.

        A slot whose view we have no image for is LEFT OUT — a single-slot
        alias thus gets the front view only, a multi-view alias as many views
        as were rendered. The first slot per view wins (a schema declaring two
        slots of the same view would otherwise upload the image twice).

        Public/classmethod so the mapping can be checked without a backend
        instance or a gateway (scripts/smoke_mesh_multiview.py)."""
        view_paths = {v: p for v, p in view_paths.items() if v != "face"}
        out: Dict[str, str] = {}
        used: set = set()
        for slot in (slots or ["input_image"]):
            if "face" in str(slot).lower():
                continue
            view = cls._slot_view(slot)
            if view in used:
                continue
            path = view_paths.get(view)
            if not path:
                continue
            out[str(slot)] = str(path)
            used.add(view)
        return out

    def build_input_files(self, params: Dict[str, Any], *, schema=None) -> Dict[str, str]:
        """The ``files`` block of a mesh→mesh request, or ``{}`` when this run
        has no source mesh (every img2mesh generation).

        Per spec § 3.4 the mesh travels IN the request: base64, a data-URI or
        an http(s) URL the gateway fetches itself. We send a data-URI so the
        gateway can derive the extension from the mime — a bare base64 blob
        would always land as ``.glb``, which is a lie for an FBX. A local path
        that is missing, or a file over 64 MB, raises HERE: the gateway would
        answer 400/413 and both are terminal, so submitting is pointless.

        Public so the payload can be checked without a gateway
        (scripts/smoke_mesh_gateway.py)."""
        src = str(params.get("source_model_path") or "").strip()
        if not src:
            return {}
        slot = (schema or self._face_schema)[2] if self.category == "face_retexture" else self._file_slot
        slot = slot or "input_mesh_path"
        if src.startswith(("http://", "https://")):
            return {slot: src}
        p = Path(src)
        if not p.is_file():
            raise FileNotFoundError(f"source mesh not found: {src}")
        size = p.stat().st_size
        if size > MESH_UPLOAD_MAX_BYTES:
            raise ValueError(
                f"source mesh is {size / 1024 / 1024:.1f} MB — over the "
                f"gateway limit of {MESH_UPLOAD_MAX_BYTES // 1024 // 1024} MB "
                f"(HTTP 413)")
        mime = _UPLOAD_MIME.get(p.suffix.lower(), "application/octet-stream")
        raw = p.read_bytes()
        self._remember_input(raw)
        b64 = base64.b64encode(raw).decode("utf-8")
        return {slot: f"data:{mime};base64,{b64}"}

    def _result_name_from(self, url: str, resp: requests.Response) -> str:
        cd = resp.headers.get("Content-Disposition", "") or ""
        m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
        if m:
            return unquote(m.group(1)).strip()
        return unquote(Path(urlparse(url).path).name or "")

    @property
    def supports_lod_stages(self) -> bool:
        """Whether this ALIAS can bake reduced LOD stages in the same job —
        read from the schema (``input_lod_faces``), never from the alias name.

        Deliberately STRICTER than ``_declares``: an unreadable schema counts
        as "no" here. Sending an unknown param blind is free (the gateway
        ignores it), but OFFERING the admin a control that reaches nothing is
        not."""
        return LOD_FACES_PARAM in self._alias_param_names

    def _declares(self, param: str) -> bool:
        """Whether the alias declares ``param``. An UNREADABLE schema (no names
        at all) counts as "declares everything": the gateway ignores unknown
        names silently, so sending blind costs nothing and keeps a backend
        usable while /schema is down."""
        return not self._alias_param_names or param in self._alias_param_names

    def _effective_faces(self, params: Dict[str, Any]) -> int:
        """Detail count for this run (0 = send none, alias default applies),
        clamped to ``face_num_max``."""
        faces = int(params.get("face_num") or self.face_num or 0)
        if self.face_num_max and faces > self.face_num_max:
            logger.warning("%s: face_num %d above the limit %d — clamped "
                           "(higher values freeze this backend)",
                           self.name, faces, self.face_num_max)
            faces = self.face_num_max
        return max(0, faces)

    def photo_controls_supported(self, *, schema=None) -> bool:
        """Only a verified alias declaring the complete v1.1 control set qualifies."""
        verified, _, _, names = schema or self._face_schema
        return (self.category == "face_retexture" and verified
                and {"light_balance", "tone_match", "brightness"} <= names)

    def skin_recolor_supported(self, *, schema=None) -> bool:
        verified, _, _, names = schema or self._face_schema
        return bool(self.photo_controls_supported(schema=schema) and verified and 'skin_recolor' in names)

    def build_alias_params(self, params: Dict[str, Any], *,
                           inputs_cut_out: bool = False, schema=None) -> Dict[str, Any]:
        """The ``params`` block of the generation request — every key a public
        ``input_*`` name of the alias schema (mesh-client-spec § 1/3).

        ``inputs_cut_out`` = every input image already has no background
        (``image_is_cut_out``): background removal is then switched OFF
        regardless of the config.

        Public so the param mapping can be checked without a gateway
        (scripts/smoke_mesh_gateway.py)."""
        if self.category == "face_retexture":
            verified, _, _, names = schema or self._face_schema
            defaults = {"strength": 1, "feather": 0.18, "render_resolution": 768, "yaw": 0}
            result = {key: params.get(key, value) for key, value in defaults.items()
                      if verified and key in names}
            if self.photo_controls_supported(schema=schema):
                result.update({key: params[key] for key in ("light_balance", "tone_match", "brightness")
                               if key in params})
            if self.skin_recolor_supported(schema=schema) and 'skin_recolor' in params:
                result['skin_recolor'] = params['skin_recolor']
            return result
        if self.category == "mesh2rig":
            return {"input_no_fingers": bool(params.get("no_fingers", self.no_fingers))}
        if self.category == HAIR_CATEGORY:
            return self._hair_alias_params(params)
        if self.category == STRANDS_CATEGORY:
            return self._strand_alias_params(params)
        if self.category == STRANDS_IMAGE_CATEGORY:
            return self._strand_image_alias_params(params)
        # input_name is ALWAYS set: it decides the delivered file names, and an
        # empty one makes the workflow reuse leftovers of a previous run. The
        # alias is the fallback so the files stay attributable.
        alias_params: Dict[str, Any] = {
            "input_name": (str(params.get("mesh_name") or "").strip()
                           or str(self.model or self.name or "mesh").strip()),
        }
        # Background removal is an IMAGE step — the shrink alias does not
        # declare it (and would ignore it), so it goes out only where the
        # schema knows it. Inputs that are already cut out must NOT be cut
        # again: there is no background left, only the subject to damage.
        if self._declares("input_remove_background"):
            alias_params["input_remove_background"] = False if inputs_cut_out \
                else bool(params.get("remove_background", self.remove_background))
        # Detail count: the mesh aliases call it input_face_num, the splat
        # pipeline (Triposplat) has no face param and takes input_num_gaussians
        # instead — SAME value under whichever the alias declares. 0 = send
        # none and let the alias default stand.
        faces = self._effective_faces(params)
        if faces:
            declared = [n for n in ("input_face_num", "input_num_gaussians")
                        if n in self._alias_param_names]
            for pname in (declared or ["input_face_num"]):
                alias_params[pname] = faces
        # input_no_fingers is accepted by ALL img2mesh families but only does
        # something in the Humanoid rig stage — send it whenever it is
        # declared (the shrink alias passes it through without effect).
        if self._declares("input_no_fingers"):
            alias_params["input_no_fingers"] = bool(
                params.get("no_fingers", self.no_fingers))
        # Diffusion steps: config per alias, sent only where declared. Unlike
        # texture_size there is no per-run value — the step count is a
        # property of how the alias is driven, not of one job.
        if self.mesh_steps > 0:
            if self._declares("input_steps"):
                alias_params["input_steps"] = int(self.mesh_steps)
            else:
                logger.info("%s: mesh_steps=%s configured but the alias "
                            "declares no input_steps — dropped",
                            self.name, self.mesh_steps)
        # LOD stages (§ 3.2): reduced versions of the SAME bake, delivered by
        # the same job. Sent as a comma-separated STRING — the contract's type,
        # not a list — and only where the schema declares the param.
        lod = normalize_lod_faces(params.get("lod_faces"))
        if lod:
            if self._declares(LOD_FACES_PARAM):
                alias_params[LOD_FACES_PARAM] = ",".join(str(n) for n in lod)
            else:
                logger.info("%s: lod_faces=%s requested but the alias declares "
                            "no LOD param — dropped", self.name, lod)
        # Texture size: plumbed through the whole chain, sent only when the
        # alias declares it.
        tex = params.get("texture_size")
        if tex:
            if self._declares("input_texture_resolution"):
                alias_params["input_texture_resolution"] = int(tex)
            else:
                logger.info("%s: texture_size=%s requested but the alias "
                            "declares no texture param — dropped", self.name, tex)
        # Material and alpha overrides require explicit schema support; an
        # unreadable schema must keep the alias defaults instead of sending blind.
        for key in ("material", "alpha"):
            value = params.get(key)
            if value:
                pname = f"input_{key}"
                if pname in self._alias_param_names:
                    alias_params[pname] = value
                else:
                    logger.info("%s: %s=%s requested but the alias "
                                "declares no %s — dropped", self.name, key, value, pname)
        return alias_params

    def _hair_alias_params(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """The ``params`` block of an img2hair (HairDeck) job: ``input_name``
        (always, like every mesh job), the backend entry's ``extra_params``
        (the job's own ``extra_params`` instead, when it brings some)
        and the per-job ``seed`` — the last two only where the alias declares
        the name (an unreadable schema sends them blind, the gateway ignores
        unknown names). No image-to-mesh param (background removal, face
        count, fingers) goes out: the hair alias has none of them."""
        alias_params: Dict[str, Any] = {
            "input_name": (str(params.get("mesh_name") or "").strip()
                           or str(self.model or self.name or "hair").strip()),
        }
        extra = params.get("extra_params")
        for key, value in (extra if isinstance(extra, dict) else self.extra_params).items():
            key = str(key).strip()
            if key in ("input_name", "seed"):
                continue
            if self._declares(key.lower()):
                alias_params[key] = value
            else:
                logger.info("%s: extra param %s is not declared by the alias — dropped",
                            self.name, key)
        seed = params.get("seed")
        if seed is not None and not isinstance(seed, bool) and self._declares("seed"):
            alias_params["seed"] = int(seed)
        return alias_params

    def _strand_image_alias_params(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """The ``params`` block of an img2strands (SAFE-Hair) job: the hair
        alias' block (``_hair_alias_params``: ``input_name``, the backend
        entry's ``extra_params``, the per-job ``seed``) plus the per-job
        ``alias_params`` of the caller (the hairstyle's own options and the
        export switch) where the alias declares the name — a hairstyle's
        option wins over the entry's value of the same name."""
        alias_params = self._hair_alias_params(params)
        for key, value in (params.get("alias_params") or {}).items():
            key = str(key).strip()
            if key in ("input_name", "seed"):
                continue
            if self._declares(key.lower()):
                alias_params[key] = value
            else:
                logger.info("%s: job param %s is not declared by the alias — dropped",
                            self.name, key)
        return alias_params

    def _strand_alias_params(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """The ``params`` block of a txt2hair (HAAR) job: ``input_name``
        (always), ``input_prompt`` (the hairstyle's text, as is) and the
        per-job ``seed`` where the alias declares them, plus the backend
        entry's ``extra_params`` where declared (step counts, cfg — never in
        code). An unreadable schema sends them blind; the gateway ignores
        unknown names. ``extra_params`` never override the name, the prompt
        or the seed: those belong to the job."""
        alias_params: Dict[str, Any] = {
            "input_name": (str(params.get("mesh_name") or "").strip()
                           or str(self.model or self.name or "strands").strip()),
        }
        prompt = str(params.get("prompt") or "")
        if prompt and self._declares("input_prompt"):
            alias_params["input_prompt"] = prompt
        seed = params.get("seed")
        if seed is not None and not isinstance(seed, bool) and self._declares("seed"):
            alias_params["seed"] = int(seed)
        for key, value in self.extra_params.items():
            key = str(key).strip()
            if key in ("input_name", "input_prompt", "seed"):
                continue
            if self._declares(key.lower()):
                alias_params[key] = value
            else:
                logger.info("%s: extra param %s is not declared by the alias — dropped",
                            self.name, key)
        return alias_params

    def _generate(self, prompt: str, negative_prompt: str,
                  params: Dict[str, Any]) -> List[bytes]:
        if self.category == STRANDS_CATEGORY:
            return self._generate_strands(prompt, params)
        self._tls.result_files = []
        self._tls.photo_application = {}
        self._tls.result_rig = None
        self._tls.input_sha256s = []
        self._tls.job_id = ""
        self._tls.single_view = False
        # mesh→mesh (shrink) or img2mesh — mutually exclusive: a run either
        # carries a source MESH in `files` or an input IMAGE in `images`.
        try:
            schema = self._face_schema
            input_files = self.build_input_files(params, schema=schema)
        except (OSError, ValueError) as e:
            logger.error("%s: Eingangs-Mesh unbrauchbar: %s", self.name, e)
            return []
        payload: Dict[str, Any] = {
            "model": params.get("model") or self.model,
            "params": {},
            "mode": "async",
        }
        inputs_cut_out = False
        if input_files:
            payload["files"] = input_files
        if self.category == "face_retexture":
            if not schema[0] or not input_files:
                raise GatewayRejectedError("Face retexture requires a verified alias schema and original mesh")
            raw = params.get("reference_image_bytes")
            if not isinstance(raw, bytes) or not raw or len(raw) > MESH_UPLOAD_MAX_BYTES:
                raise GatewayRejectedError("Face retexture requires a reference image of at most 64 MB")
            slots = self.select_slot_images(schema[1], {"front": "reference"})
            if len(slots) != 1:
                raise GatewayRejectedError("Face retexture schema must declare a front reference-image slot")
            self._remember_input(raw)
            payload["images"] = {next(iter(slots)): "data:image/png;base64," + base64.b64encode(raw).decode("ascii")}
        elif not input_files:
            # One slot per view the alias declares: a multi-view alias gets
            # front/back/left/right, the classic single-slot alias only front.
            raw = self._input_images(params)
            main = str(params.get("source_image_path") or "") or raw.get("front", "")
            views = self.mesh_slot_views(
                params.get("view_body", "humanoid"), main, raw, self._image_slots)
            self._tls.single_view = (params.get("view_body") == "animal"
                                     and len(self._image_slots) <= 1)
            slot_paths = self.select_slot_images(self._image_slots, views)
            images: Dict[str, str] = {}
            # A URL is fetched by the gateway — we cannot look at it, so it
            # never counts as cut out.
            cut_out_flags: List[bool] = []
            for slot, src in slot_paths.items():
                is_front = self._slot_view(slot) == "front"
                if src.startswith(("http://", "https://")):
                    images[slot] = src
                    cut_out_flags.append(False)
                    continue
                p = Path(src)
                if not p.exists():
                    if is_front:
                        logger.error("%s: Eingangsbild fehlt: %s", self.name, src)
                        return []
                    # An extra view is a bonus, never a reason to fail the run.
                    logger.warning("%s: Zusatz-Ansicht %s fehlt (%s) — "
                                   "uebersprungen", self.name, slot, src)
                    continue
                raw = p.read_bytes()
                self._remember_input(raw)
                cut_out_flags.append(image_is_cut_out(raw))
                images[slot] = base64.b64encode(raw).decode("utf-8")
            if not any(self._slot_view(s) == "front" for s in images):
                logger.error("%s: no input image for the mesh generation",
                             self.name)
                return []
            payload["images"] = images
            logger.info("%s: mesh views sent: %s", self.name,
                        ", ".join(self._slot_view(slot) for slot in images))
            inputs_cut_out = bool(cut_out_flags) and all(cut_out_flags)

        alias_params = self.build_alias_params(params,
                                               inputs_cut_out=inputs_cut_out, schema=schema)
        payload["params"] = alias_params
        if self.category == "face_retexture" and {'light_balance', 'tone_match', 'brightness'} & params.keys():
            application = ({'applied_on': 'hub'}
                           if {'light_balance', 'tone_match', 'brightness'} <= alias_params.keys()
                           else {'applied_on': 'none', 'reason':
                                 'The running face backend does not declare all hub photo controls.'})
            if 'skin_recolor' not in alias_params:
                from app.core.face_photo_adjust import SKIN_RECOLOR_UNSUPPORTED
                application['skin_recolor'] = {'status': 'unsupported', 'reason': SKIN_RECOLOR_UNSUPPORTED}
            self._tls.photo_application = application
            stage = params.get('hub_stage')
            if stage is not None:
                stage.op.update_state(lambda st: st.update(face_photo_application=application))

        url = f"{self.api_url}{self.mesh_endpoint}"
        # Read the detail count back out of the params: an alias may declare
        # only input_num_gaussians (the splat-based one does) or no detail
        # param at all — a fixed key here used to raise a KeyError and kill
        # the job.
        faces = (alias_params.get("input_face_num")
                 or alias_params.get("input_num_gaussians")
                 or "alias default")
        # Count of what we send vs. the FIRST hash: an http URL counts as an
        # input but carries no hash of ours (the gateway fetches it itself).
        shas = list(getattr(self._tls, "input_sha256s", None) or [])
        n_inputs = len(input_files) if input_files else len(payload.get("images") or {})
        lod = alias_params.get(LOD_FACES_PARAM) or "-"
        logger.info("%s: starting mesh job (alias=%s, faces=%s, lod=%s, "
                    "name='%s', input=%s images=%d cut_out=%s "
                    "remove_background=%s sha256=%s)", self.name,
                    payload["model"], faces, lod, alias_params.get("input_name", "-"),
                    "mesh" if input_files else "image", n_inputs,
                    inputs_cut_out,
                    alias_params.get("input_remove_background", "-"),
                    shas[0][:12] if shas else "-")
        job_id = submit_job(self, url, payload, "Mesh",
                            **stage_kwargs(params, {"input_sha256s": shas,
                                                    "single_view": bool(self._tls.single_view)}))
        if not job_id:
            return []

        self._tls.job_id = job_id
        return self._collect(job_id, should_cancel=stage_cancel(params))

    def _generate_strands(self, prompt: str, params: Dict[str, Any]) -> List[bytes]:
        """A txt2hair (HAAR) job: params only — no ``images``, no ``files``.
        The prompt travels as ``input_prompt``; the alias delivers
        ``<input_name>_strands.npy``, ``<input_name>_head.obj`` and
        ``info.json`` (spec 2026-11-13-strand-hair § 6.3.3)."""
        self._tls.result_files = []
        self._tls.photo_application = {}
        self._tls.result_rig = None
        self._tls.input_sha256s = []
        self._tls.job_id = ""
        self._tls.single_view = False
        alias_params = self._strand_alias_params(
            dict(params, prompt=prompt or str(params.get("prompt") or "")))
        if not alias_params.get("input_prompt") and self._declares("input_prompt"):
            raise GatewayRejectedError("Strand job needs a prompt")
        payload: Dict[str, Any] = {
            "model": params.get("model") or self.model,
            "params": alias_params,
            "mode": "async",
        }
        logger.info("%s: starting strand job (alias=%s, name='%s', seed=%s)", self.name,
                    payload["model"], alias_params.get("input_name", "-"),
                    alias_params.get("seed", "-"))
        job_id = submit_job(self, f"{self.api_url}{self.mesh_endpoint}", payload, "Strands",
                            **stage_kwargs(params, {"input_sha256s": [],
                                                    "single_view": False}))
        if not job_id:
            return []
        self._tls.job_id = job_id
        return self._collect(job_id, should_cancel=stage_cancel(params))

    def _collect(self, job_id: str, *, since: Optional[float] = None,
                 should_cancel=None) -> List[bytes]:
        """The poll + download half of a mesh job — shared by a fresh run
        (``_generate``) and by collecting a recorded job after a restart
        (``attach``, ``since`` = the original submission, SYSTEM epoch)."""
        return poll_job(self, job_id, max_wait=self.max_wait,
                        max_queue_wait=self.max_queue_wait,
                        poll_interval=self.poll_interval,
                        on_done=lambda sd, running_s: self._download_results(
                            sd, job_id, running_s),
                        should_cancel=should_cancel, attach_since=since)

    def attach(self, job_id: str, params: Dict[str, Any], *, since: float,
               should_cancel=None) -> List[bytes]:
        """Collect a job submitted before a restart: no POST, no GPU slot.
        ``params`` are the attach params ``submit_job`` recorded — the sha256
        of what was uploaded, so the input-identity check still guards the
        result. Fills ``last_result_files`` / ``last_result_rig`` /
        ``last_job_id`` on THIS thread like a fresh run."""
        self._tls.result_files = []
        self._tls.photo_application = {}
        self._tls.result_rig = None
        self._tls.input_sha256s = [str(h) for h in (params or {}).get("input_sha256s") or []]
        self._tls.single_view = bool((params or {}).get("single_view"))
        self._tls.job_id = job_id
        return self._collect(job_id, since=since, should_cancel=should_cancel)

    def _download_results(self, sd: Dict[str, Any], job_id: str,
                          running_s: float) -> List[bytes]:
        """Downloads every result file of a FINISHED job and exposes their
        gateway metadata via ``last_result_files``. ``[]`` on a download or
        checksum error."""
        # A job delivers the model plus its *_basecolor* / *_metallic*
        # maps, and with input_lod_faces one self-contained GLB per
        # requested stage. Download them all and hand their gateway
        # metadata (name/mime/kind) up — the caller decides by NAME which
        # ones it must store. The response order is alphabetical by file
        # name (§ 3.2), so position says nothing.
        for warn in (sd.get("warnings") or []):
            logger.warning("%s: Gateway-Warnung: %s", self.name, warn)
        # Did the job run on OUR input? (No-op on a gateway that does not
        # report its stored inputs.)
        self._check_input_identity(sd, job_id)
        _results = [r for r in (sd.get("results") or [])
                    if isinstance(r, dict)]
        if not _results:
            logger.error("%s: Job %s ohne results", self.name, job_id)
            return []
        blobs: List[bytes] = []
        files: List[Dict[str, str]] = []
        for idx, res in enumerate(_results):
            _r_url = res.get("url") or ""
            if _r_url and not _r_url.startswith(("http://", "https://")):
                _r_url = f"{self.api_url}{_r_url}"
            if not _r_url:
                _r_url = (f"{self.api_url}/v1/jobs/{job_id}/result/"
                          f"{res.get('n', idx)}")
            dl = self._download_same_origin(_r_url)
            if dl.status_code != 200 or len(dl.content) < 100:
                logger.error("%s: Result-Download %d HTTP %d (%d bytes)",
                             self.name, idx, dl.status_code, len(dl.content))
                return []
            want = str(res.get("sha256") or "").strip().lower()
            if want:
                got = hashlib.sha256(dl.content).hexdigest()
                if got != want:
                    logger.error("%s: result %d (%s) sha256 mismatch "
                                 "(%s != %s) — job discarded", self.name,
                                 idx, res.get("name", "?"), got[:12],
                                 want[:12])
                    return []
            blobs.append(dl.content)
            files.append({
                "name": str(res.get("name") or "")
                        or self._result_name_from(_r_url, dl),
                "mime": str(res.get("mime") or ""),
                "kind": str(res.get("kind") or ""),
                "url": _r_url,
                "sha256": want or hashlib.sha256(dl.content).hexdigest(),
            })
        self._tls.result_files = files
        self._tls.result_rig = str(sd.get("rig") or "") if "rig" in sd else None
        logger.info("%s: Mesh fertig (%.1fs, rig=%s, %d Datei(en): %s)",
                    self.name, running_s, sd.get("rig") or "undeclared",
                    len(blobs),
                    ", ".join(f"{f['name']} [{f['kind'] or '?'}, {len(b)}B]"
                              for f, b in zip(files, blobs)))
        return blobs


    def _download_same_origin(self, url: str):
        """Use the shared credential-safe gateway downloader."""
        from app.imagegen.backends._gateway_job import download_result
        return download_result(self, url)

    def fetch_job(self, job_id: str) -> Dict[str, Any]:
        """Looks up an EXISTING gateway job once and, if it has finished,
        downloads its result files — the way to collect a mesh whose run
        outlived our own poll (timeout, server restart).

        No polling and no GPU slot: the job was submitted long ago, this only
        reads the job view and the result files. The inputs are not ours to
        compare (we do not know what the job was fed), so the input-identity
        check is skipped; the result checksums are still verified.

        Returns ``{"status", "job_id", "progress", "elapsed_s", "rig", "model",
        "blobs", "files", "error"}`` — ``job_id`` is the full id the job view
        reports. ``status`` is the gateway's (``queued``/``running``/``done``/
        ``failed``), ``unknown`` when the gateway does not know the job,
        ``forbidden`` when it belongs to another gateway user, ``error`` when
        it could not be read or downloaded.
        """
        self._tls.result_files = []
        self._tls.photo_application = {}
        self._tls.result_rig = None
        self._tls.input_sha256s = []
        out: Dict[str, Any] = {"status": "error", "job_id": job_id}
        try:
            r = requests.get(f"{self.api_url}/v1/jobs/{job_id}",
                             headers=self._headers(), timeout=30)
        except requests.RequestException as e:
            out["error"] = f"gateway unreachable: {e}"
            return out
        if r.status_code == 404:
            out["status"] = "unknown"
            out["error"] = f"{self.name}: the gateway does not know job {job_id}"
            return out
        if r.status_code in (401, 403):
            # The job exists but belongs to another gateway user than our key
            # (the gateway checks the owner on every job read) — asking the
            # next gateway would not help, and "unknown" would be a lie.
            try:
                detail = str((r.json() or {}).get("detail") or "")
            except ValueError:
                detail = ""
            out["status"] = "forbidden"
            out["error"] = (f"{self.name}: job {job_id} belongs to another "
                            f"gateway user than this backend's API key"
                            + (f" (gateway: {detail})" if detail else ""))
            return out
        if r.status_code != 200:
            out["error"] = f"{self.name}: job view HTTP {r.status_code}"
            return out
        try:
            sd = r.json() if r.content else {}
        except ValueError:
            sd = {}
        if not isinstance(sd, dict):
            out["error"] = f"{self.name}: unreadable job view"
            return out
        # The view carries the FULL id — what was asked for may be the short
        # form a gateway page shows, if the gateway resolves prefixes.
        job_id = str(sd.get("job_id") or sd.get("id") or job_id)
        out["job_id"] = job_id
        status = str(sd.get("status") or "").lower()
        out.update({"status": status, "progress": sd.get("progress"),
                    "elapsed_s": sd.get("elapsed_s"),
                    "rig": str(sd.get("rig") or "").strip().lower() if "rig" in sd else None,
                    "model": str(sd.get("model") or "").strip()})
        if status in ("failed", "error"):
            out["status"] = "failed"
            out["error"] = str(sd.get("error") or "job failed")[:300]
            return out
        if status not in ("done", "completed"):
            return out
        out["status"] = "done"
        try:
            blobs = self._download_results(
                sd, job_id, float(sd.get("elapsed_s") or 0))
        except (requests.RequestException, ValueError) as e:
            blobs = []
            logger.error("%s: Job %s download failed: %s", self.name, job_id, e)
        if not blobs:
            out["status"] = "error"
            out["error"] = (f"{self.name}: job {job_id} finished, but its "
                            f"results could not be downloaded")
            return out
        out["blobs"] = blobs
        out["files"] = list(self._tls.result_files or [])
        logger.info("%s: job %s fetched (%d file(s))", self.name, job_id,
                    len(blobs))
        return out
