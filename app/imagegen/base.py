"""Image Generation Backends - various API types for image generation"""
import base64
import contextvars
import json
import os
import random
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from app.core.log import get_logger

logger = get_logger("image_backends")


class ChannelOverflow(Exception):
    """A queued image render was withdrawn to move to an opaque target."""

    def __init__(self, backend_name: str, waited_s: float, target: Any):
        self.backend_name = backend_name
        self.waited_s = waited_s
        self.target = target
        super().__init__(f"{backend_name}: overflow after {waited_s}s")


@dataclass
class OverflowWatch:
    """Watch one backend's queue; pick may repeatedly return a target or None."""

    backend_name: str
    after_s: float
    pick: Callable[[], Any]


OVERFLOW_WATCH: contextvars.ContextVar[Optional[OverflowWatch]] = contextvars.ContextVar(
    "image_overflow_watch", default=None,
)


class CancelScope:
    """A191: the cancel switch of one piece of work that renders (a garment run, one image render): every GPU task
    submitted while it is the current scope (``CANCEL_SCOPE``) is cancelled once it is set — a waiting one leaves its
    channel, a running one ends as ``GpuTaskCancelled`` (``ProviderQueue``), and a gateway job the backend polls is
    cancelled on the gateway through ``_gateway_job.poll_job``'s cancel path (``stage_cancel``). Scopes nest: a
    scope is set when it or any outer scope is."""

    def __init__(self, parent: Optional["CancelScope"] = None):
        import threading
        self._event = threading.Event()
        self.parent = parent

    def cancel(self) -> None:
        self._event.set()

    def is_set(self) -> bool:
        scope: Optional[CancelScope] = self
        while scope is not None:
            if scope._event.is_set():
                return True
            scope = scope.parent
        return False


CANCEL_SCOPE: contextvars.ContextVar[Optional[CancelScope]] = contextvars.ContextVar(
    "render_cancel_scope", default=None,
)


def cancel_requested() -> bool:
    """A191: whether the current ``CANCEL_SCOPE`` (or one around it) was cancelled."""
    scope = CANCEL_SCOPE.get()
    return scope is not None and scope.is_set()


def image_overflow_after_seconds() -> float:
    """Read the live image overflow threshold; zero disables overflow."""
    from app.core import config

    value = config.get("image_generation.overflow_after_seconds", 90)
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 90.0


class BackendBusyError(Exception):
    """The generation failed because of LOAD, not a defect.

    BUSY IS NOT BROKEN. Both sides of this pipeline queue: anima-verse
    serializes per backend channel, the gateway queues per GPU. So a
    generation that times out, gets a 429, a 503 WITH ``Retry-After`` (queue
    full), a 502 "park timeout", or waits in the gateway's queue says nothing
    about the backend's health — it says the GPU is
    working. Taking it offline for 5 minutes for that is exactly wrong: it
    pushes the load onto another alias of the SAME GPU and, in a busy phase,
    walks the whole pool into cooldown.

    Backends raise this instead of returning an empty result; it is re-raised
    typed and retried on the SAME backend by the retry layer, never re-routed.
    Overflow is a separate mechanism for a render still waiting for a slot. Only
    real defects (connection refused, auth, malformed request, empty result) still
    put a backend to sleep. The signal travels WITH the failure — deliberately
    an exception, not backend state: the provider queue re-raises the worker
    thread's original exception in the caller (see ProviderQueue
    submit_gpu_task), so no flag has to cross the thread boundary.
    """


class GenerationCancelled(RuntimeError):
    """A caller or gateway cancelled a generation; the message is its job ID."""


class MediaGenerationDisabled(RuntimeError):
    """The WORLD has media generation switched off (``image_generation.enabled``).

    Deliberately NOT a :class:`BackendBusyError`: nothing is loaded, nothing is
    broken and nothing will change by retrying — an admin has to turn the
    switch back on. So this exception must never buy a retry and never a
    backend cooldown (``selection.run_on_backend`` re-raises it untouched); the
    persistent queue ends such a task as FAILED with this message, and a
    synchronous route answers 409 with it (handler in ``app/server.py``).
    """


def require_media_character(name: str) -> None:
    """Refuse a job of a character that is retired in a world variant (``app.core.variant_gate``). The error is both a
    ``CharacterRetired`` and a :class:`MediaGenerationDisabled`: like the switch it buys no retry and no cooldown."""
    from app.core import variant_gate

    class CharacterMediaRefused(variant_gate.CharacterRetired, MediaGenerationDisabled):
        pass
    variant_gate.require_active(name, CharacterMediaRefused)


def require_media_inputs(params: Optional[Dict[str, Any]], log_meta: Optional[Dict[str, Any]]) -> None:
    """:func:`require_media_character` for whom a render names (``log_meta["agent_name"]``; a name that is no character
    passes) and for everybody whose folder one of its input files lies in. Outside a world variant one cached lookup."""
    from app.core import variant_gate
    from app.core.paths import StorageNotInitialised
    from app.core.variant import is_variant
    try:
        if not is_variant():
            return
    except StorageNotInitialised:
        return              # a tool without any world: no characters
    require_media_character(str((log_meta or {}).get("agent_name") or ""))
    for owner in sorted(variant_gate.characters_in(params)):
        require_media_character(owner)


def media_generation_enabled() -> bool:
    """The world's master switch for image, video and 3D-mesh generation
    (``image_generation.enabled``, Admin → Settings → Media Generation).

    Read LIVE on every call, never cached in a service instance: the admin
    saves the switch into the running config, and a pool that was built while
    it was on must not keep rendering afterwards.
    """
    from app.core import config
    return bool(config.get("image_generation.enabled", True))


class GatewayRejectedError(RuntimeError):
    """The request could never work — the INPUT was refused, not the backend.

    Two shapes reach this: the gateway rejects the payload outright (HTTP
    400 = unknown ``files`` key / unreadable value, 413 = over the 64 MB cap),
    or a started job dies on a per-node error that can only come from the input
    we uploaded (a mesh without UVs/texture handed to the re-bake step). Both
    are terminal: the service is healthy, retrying changes nothing, and the
    reason has to reach the caller instead of dying in the log.

    The backend runner therefore treats it exactly like a 4xx payload error —
    re-raise, NO cooldown (see ``selection.run_on_backend``).
    """


class HubJobLost(RuntimeError):
    """A hub job recorded before a restart can no longer be collected.

    Raised only on the ATTACH path (``hub_ops`` / ``poll_job(attach_since=…)``):
    the gateway forgot the job (404/410), the job failed or was cancelled on
    the gateway, the recorded backend is gone or points elsewhere, the record
    is older than the gateway's 24 h retention, or the restart fell between
    the POST and storing the job id.

    TERMINAL in every layer: no retry (task queue, improvements), no fallback
    to the next chain entry, no backend cooldown — and never an automatic new
    submission. Re-running the work is a person's decision. ``str()`` always
    starts with ``"Hub job lost: "``.
    """

    PREFIX = "Hub job lost: "

    def __init__(self, reason: str):
        text = str(reason or "unknown reason")
        super().__init__(text if text.startswith(self.PREFIX) else self.PREFIX + text)


class GatewayJobFailed(RuntimeError):
    """A started gateway job FAILED on the backend: the poll answered HTTP 200
    with job status ``failed`` / ``error`` and the error was neither load, nor
    an input verdict, nor a cancel (``_gateway_job.poll_job``). A defect —
    the runner cools the backend down and wraps it into ``BackendFailedError``.

    Classified by this TYPE (the structured job status), never by its text:
    the text is the gateway's own error, kept for display only, and it may
    quote anything ("HTTP 404" of a model download inside a crashed worker is
    still a crashed worker). A real 404 is the poll's own HTTP status and
    raises ``GatewayRejectedError`` instead. ``str()`` = "<backend>: job <id>
    failed: <detail>"; ``job_status`` / ``detail`` / ``job_id`` carry the parts."""

    def __init__(self, backend_name: str, job_id: str, job_status: str, detail: str):
        self.backend_name = str(backend_name or "")
        self.job_id = str(job_id or "")
        self.job_status = str(job_status or "")
        self.detail = str(detail or "")
        super().__init__(f"{self.backend_name}: job {self.job_id} failed: {self.detail}")


class GatewayOutputError(RuntimeError):
    """A completed gateway job delivered invalid output (terminal backend defect)."""


class BackendNotApplicableError(RuntimeError):
    """This healthy backend cannot process the supplied mesh; no cooldown."""

    def __init__(self, backend: Any, reason: str):
        self.backend = backend
        self.backend_name = str(getattr(backend, "name", "") or backend)
        self.reason = str(reason)
        super().__init__(f"{self.backend_name}: {self.reason}")


class BackendFailedError(RuntimeError):
    """A backend FAILED — a defect, not load and not a rejected input.

    Raised by ``selection.BackendPool.run_on_backend`` in exactly the two
    branches that put the backend into cooldown (an exception outside the
    busy/4xx/config classes, and an empty result). It is the ONE signal the
    image routing re-runs an occasion on (``routing.run_routed``). A rig
    delivery mismatch also raises it after the runner, without cooldown,
    because the mismatch is a routing configuration mistake — the
    backend's ``available`` flag is never read as a signal. ``str()`` keeps
    the backend's own words: "<name>: <cause>" — and exactly ONCE: backends
    already prefix their messages with "<name>: ", so a cause that starts
    with it is taken as it is instead of naming the backend twice."""

    def __init__(self, backend: Any, cause: BaseException):
        self.backend = backend
        self.backend_name = str(getattr(backend, "name", "") or backend)
        self.cause = cause
        text = str(cause) or type(cause).__name__
        msg = (text if text.startswith(f"{self.backend_name}:")
               else f"{self.backend_name}: {text}")
        super().__init__(msg)


class GpuTaskTimeout(BackendBusyError):
    """The GPU queue's watchdog outran the job budget. LOAD, not a defect
    (the budget is the backend's own), so a ``BackendBusyError``: no
    cooldown, and no re-run on another backend — the abandoned callable may
    still hold its GPU slot.

    Retrying it on the SAME backend without a cooldown is existing and
    intended behaviour: whoever retries a ``BackendBusyError`` (the
    persistent task queue re-running a failed task within its
    ``max_retries``, the improvements engine keeping its step pending) never
    cools the backend down first, so the retry lands on the same healthy
    backend. Do not "fix" a watchdog timeout into a defect — a
    cooldown here walks a busy GPU's whole pool into cooldown."""


class GpuTaskCancelled(Exception):
    """A user cancelled the GPU task (queue panel). Neither load nor defect:
    ``run_on_backend`` and the image routing never cool the backend down for
    it, never retry it and never re-run it on another backend. (The
    persistent task queue may still re-run a cancelled task within its
    ``max_retries``, as it does any failed task — pre-existing.)"""


# --- Gateway status semantics (shared by every gateway-facing backend) -------
#
# The LLM gateway answers 503 in TWO meanings, told apart by one header:
#   * 503 WITH ``Retry-After``  = its queue is full (async path: video/mesh) —
#     LOAD, so ``BackendBusyError`` after waiting as the header says;
#   * 503 WITHOUT ``Retry-After`` = the alias has no healthy backend at all
#     (``_gen_pick`` found no candidate) — a DEFECT once it outlasts the
#     gateway's own health flap (~30 s, ai-hub/main.py): retried over that
#     window (``GATEWAY_503_FLAP_WAITS_S``), then a plain ``RuntimeError`` so
#     the backend runner puts the backend into cooldown instead of picking it
#     on every render. A shorter window let a saturated GPU walk its sibling
#     aliases into cooldown one after the other.
# A 502 whose body says "park timeout" / "backend busy" means the gateway
# parked the request until its budget ran out — load again, not a defect.

# The waits between the retries of a header-less 503 — together (30 s) they
# cover the gateway's documented health flap. One retry follows each wait;
# a 503 still without Retry-After after the last one is the defect.
GATEWAY_503_FLAP_WAITS_S = (2.0, 8.0, 20.0)

_GATEWAY_BUSY_502 = re.compile(r"park\s*timeout|backend\s+busy", re.IGNORECASE)


def retry_after_seconds(resp: Any) -> Optional[float]:
    """The ``Retry-After`` header of an HTTP answer in seconds, or ``None``
    when the answer carries none (which is what makes a 503 a defect, see
    above). A present but non-numeric value (the HTTP-date form) still means
    "busy" and yields a 10 s default."""
    headers = getattr(resp, "headers", None) or {}
    try:
        raw = headers.get("Retry-After")
        if raw is None:
            raw = headers.get("retry-after")
    except Exception:
        return None
    if raw is None or not str(raw).strip():
        return None
    try:
        return max(0.0, float(str(raw).strip()))
    except (TypeError, ValueError):
        return 10.0


def is_gateway_busy_502(body: str) -> bool:
    """Whether a 502 body is the gateway's "parked too long" answer (load)."""
    return bool(_GATEWAY_BUSY_502.search(body or ""))


class GatewayInputMismatchError(RuntimeError):
    """The job did not run on the input we uploaded.

    The gateway reports the sha256 of each stored input alongside the results;
    when ours is not among them, the delivered mesh belongs to someone else's
    job (this happened once, from a shared input filename on the gateway
    side). Storing that result would silently attach a foreign model to our
    prop — the job counts as failed instead.
    """


class ImageBackend(ABC):
    """
    Base class for image generation backends.

    Each backend implements a specific API protocol
    (e.g. A1111/Forge, Mammouth/OpenAI-compatible).
    """

    # Throttle for "unreachable" warnings — avoid log spam for permanently
    # offline backends. First time WARNING, then reduced to DEBUG for
    # _UNREACHABLE_THROTTLE_SEC seconds. Recovery (avail True after False)
    # is logged as INFO.
    _UNREACHABLE_THROTTLE_SEC = 300

    # How many reference-image slots (params['reference_images']) this backend
    # type can consume. 0 = backend takes no reference images. Overridable per
    # instance via {env_prefix}REF_SLOT_COUNT (config field ref_slot_count).
    DEFAULT_REF_SLOT_COUNT = 0

    # Media kind produced by this backend: "image" (default) or "video".
    # The BackendPool keeps the two apart — an image render never matches a
    # video backend and vice-versa (like the inpaint-category exclusion). Video
    # backends return one MP4 as a single-element List[bytes]; the central
    # generate() skips the image-only downscale post-processing for them.
    REQUIRES_URL = True
    MEDIA_TYPE = "image"

    # Whether this backend type consumes LoRAs (``lora_inputs``) at all. The
    # render dialogs offer LoRA slots only for such backends (the options
    # payload's ``has_loras``); read it through ``supports_loras``, which a
    # backend may narrow per instance (e.g. by engine).
    SUPPORTS_LORAS = False

    def __init__(self, name: str, api_url: str, cost: float, api_type: str, env_prefix: str):
        self.name = name
        self.api_url = api_url.rstrip("/")
        self.cost = cost
        self.api_type = api_type
        self.env_prefix = env_prefix
        #: The settings this backend was built from (ImageService._load_instances).
        self.settings_print: Tuple[Tuple[str, str], ...] = ()
        # None = never probed. Such a backend counts as available until its
        # first probe says otherwise (see `available` and `checked`).
        self._available: Optional[bool] = None
        # Cooldown after an error: keeps `available` hard False temporarily, even
        # when check_availability sees the (reachable) endpoint respond 200 again.
        # This way a gateway that is online but currently cannot serve the model
        # (a 503 WITHOUT ``Retry-After`` = "No healthy backend" for the alias —
        # the backends raise a plain RuntimeError for it, not BackendBusyError)
        # is not retried on every generation — the match selection skips it
        # until the cooldown expires (mirrors provider.mark_unhealthy on the
        # LLM side).
        self._cooldown_until: float = 0.0
        self._cooldown_reason: str = ""
        self._active_jobs = 0
        self._jobs_lock = __import__("threading").Lock()
        # Last time we logged "unreachable" as a WARNING
        self._last_unreachable_warn_ts: float = 0.0
        # Previous availability status — transition False->True triggers "back again"
        self._was_available: Optional[bool] = None

        # Instance-enabled from .env (global default)
        self.instance_enabled = os.environ.get(f"{env_prefix}ENABLED", "true").strip().lower() in ("true", "1", "yes")

        self.accepts_overflow: bool = os.environ.get(
            f"{env_prefix}ACCEPTS_OVERFLOW", "false"
        ).strip().lower() in ("true", "1", "yes")

        # Image family (natural/keywords) — how the model wants its prompts.
        # Style/negative belong to the use cases, not to the backend.
        self.image_family = os.environ.get(f"{env_prefix}IMAGE_FAMILY", "").strip()

        # Does this backend have a negative input at all? Tri-state config
        # field: "auto" (the prompt family decides — natural-family models
        # like Flux/Qwen-Image are guidance-free and have none) / "yes" / "no".
        # The RAW setting is kept; the resolved bool is the property below,
        # so config, handoff and the option payloads share one rule.
        self.negative_prompt_setting = os.environ.get(
            f"{env_prefix}SUPPORTS_NEGATIVE_PROMPT", "").strip()

        # How the model addresses its reference images (config field
        # prompt_dialect: auto / picture_edit / picture_subject / image_tag /
        # ordinal). The RAW setting; app/imagegen/edit_prompt.resolve_dialect
        # owns the rule (auto = its one model table).
        self.prompt_dialect_setting = os.environ.get(
            f"{env_prefix}PROMPT_DIALECT", "").strip()

        # Purpose category (txt2img / img2img / inpaint / img2mesh) — set for
        # EVERY backend type, so an inpaint alias on any api_type is kept out
        # of normal matching and offered as an inpaint target. Backends that
        # need it for routing (openai_diffusion: /v1/images/edits vs
        # /v1/images/generations) read the same attribute.
        self.category = os.environ.get(f"{env_prefix}CATEGORY", "").strip().lower()

        # Reference-image slot budget (see DEFAULT_REF_SLOT_COUNT) — one rule
        # for the live instance and the config view (config_ref_slot_count).
        self.ref_slot_count = self.config_ref_slot_count(
            self.category, os.environ.get(f"{env_prefix}REF_SLOT_COUNT", "").strip())

        # Fallback removed entirely (2026-07-18, user decision): a render
        # runs on exactly the chosen backend — run_on_backend handles busy
        # (typed, no cooldown) vs. defect (cooldown), never switches.

        # NVFP4 architecture: backend requires NVFP4-quantized models (legacy)
        self.nvfp4 = os.environ.get(
            f"{env_prefix}NVFP4", "false"
        ).strip().lower() in ("true", "1", "yes")

        # Per-backend queue/channel settings (supersedes the old gpu_provider
        # mechanism: each backend gets its own channel via the ProviderManager).
        mc_str = os.environ.get(f"{env_prefix}MAX_CONCURRENT", "1").strip()
        try:
            self.max_concurrent = max(1, int(mc_str))
        except ValueError:
            self.max_concurrent = 1
        # Serialize group (metadata only — the channel setup in
        # provider_manager reads the same env directly): channels with the
        # same group share one Semaphore(1), e.g. an LLM provider and this
        # backend on one physical GPU.
        self.serialize_group = os.environ.get(f"{env_prefix}SERIALIZE_GROUP", "").strip()

        # Manual prompt character limit (config field prompt_char_limit,
        # 0/empty = none — then the hub's alias schema decides). Read through
        # app/imagegen/prompt_limit.resolve_limit, which owns the rule.
        try:
            self.prompt_char_limit = max(0, int(
                os.environ.get(f"{env_prefix}PROMPT_CHAR_LIMIT", "").strip() or 0))
        except ValueError:
            self.prompt_char_limit = 0

    @classmethod
    def config_ref_slot_count(cls, category: str, configured: Any) -> int:
        """How many reference slots an entry of this type gets — the ONE rule
        both the live instance (``__init__``) and the config view
        (``routing.describe_config_backend``) use, so the two cannot drift.
        ``category`` arrives trimmed + lower-cased, ``configured`` is the raw
        ``ref_slot_count`` value (empty = the class default). Types whose slot
        budget follows from something else override this (civitai: category)."""
        if configured in (None, ""):
            return cls.DEFAULT_REF_SLOT_COUNT
        try:
            return int(configured)
        except (TypeError, ValueError):
            return cls.DEFAULT_REF_SLOT_COUNT

    @property
    def effective_cost(self) -> float:
        """Semantic cost of the backend. Used by the selector for
        preference (local=0, cloud > 0). No load penalty anymore —
        distribution of equal-cost backends runs via round-robin in the skill.
        """
        return self.cost

    def _log_unreachable(self, reason: str = "") -> None:
        """Throttled logging for 'unreachable' states.

        WARNING the first time and again every 5 minutes, DEBUG in between.
        Prevents a log flood when polling/check_availability runs often.
        """
        msg = f"{self.name} nicht erreichbar: {self.api_url}"
        if reason:
            msg += f" ({reason})"
        # Whatever comes back may be a restarted endpoint with other LoRAs or
        # another alias schema: discover afresh on the next successful check.
        self._forget_discovery()
        now = time.time()
        if now - self._last_unreachable_warn_ts >= self._UNREACHABLE_THROTTLE_SEC:
            logger.warning(msg)
            self._last_unreachable_warn_ts = now
        else:
            logger.debug(msg)

    # ── Discovery hold (LoRA list, alias schema) ─────────────────────────
    #
    # The channel-health poll runs check_availability every 30 s per backend,
    # and the gateway backends re-read their LoRA list and alias schema on
    # every check — ~20-50 extra HTTP calls a minute across all backends
    # (measured 2026-11-07). Both change only when the endpoint is
    # reconfigured, so the poll reuses a successful read for
    # DISCOVERY_HOLD_S. An explicit fetch_loras() (the LoRA library sync)
    # still reads at once; an unreachable endpoint drops the hold.
    #
    # Backends whose discovery endpoint can hang or fail slowly (such as the
    # mesh gateway's alias schema) record failed reads via
    # _discovery_failed(what), suppressing retries for DISCOVERY_FAIL_HOLD_S.
    # _forget_discovery() keeps _discovery_fail_at intact so a subsequent
    # _mark_unavailable() does not clear the fail hold right away; backends
    # that never call _discovery_failed keep retrying on the next check.

    #: How long a successful LoRA-list / alias-schema read is reused by the
    #: availability check (seconds).
    DISCOVERY_HOLD_S = 300.0
    #: How long a failed discovery read recorded via ``_discovery_failed``
    #: holds off retries in ``_discovery_due`` (seconds).
    DISCOVERY_FAIL_HOLD_S = 60.0

    def _discovery_due(self, what: str) -> bool:
        """Whether the availability check should read ``what`` again."""
        now = time.monotonic()
        failed = (getattr(self, "_discovery_fail_at", None) or {}).get(what)
        if failed is not None and now - failed < self.DISCOVERY_FAIL_HOLD_S:
            return False
        last = (getattr(self, "_discovery_at", None) or {}).get(what)
        return last is None or now - last >= self.DISCOVERY_HOLD_S

    def _discovery_done(self, what: str) -> None:
        """Record a SUCCESSFUL read of ``what`` (clears any fail hold for it;
        backends that do not call ``_discovery_failed`` retry on the next check)."""
        if getattr(self, "_discovery_at", None) is None:
            self._discovery_at = {}
        self._discovery_at[what] = time.monotonic()
        fail_at = getattr(self, "_discovery_fail_at", None)
        if fail_at is not None:
            fail_at.pop(what, None)

    def _discovery_failed(self, what: str) -> None:
        """Record a FAILED read of ``what`` so ``_discovery_due`` returns False
        for ``DISCOVERY_FAIL_HOLD_S``."""
        if getattr(self, "_discovery_fail_at", None) is None:
            self._discovery_fail_at = {}
        self._discovery_fail_at[what] = time.monotonic()

    def _forget_discovery(self) -> None:
        self._discovery_at = {}

    def _mark_available(self, info: str = "") -> None:
        """Marks the backend as available; logs INFO on recovery."""
        _was_recovery = (self._was_available is False)
        if _was_recovery:
            logger.info("%s wieder erreichbar%s", self.name, f": {info}" if info else "")
        elif self._was_available is None:
            # First successful check — short INFO, no "again"
            logger.info("%s erreichbar%s", self.name, f": {info}" if info else "")
        self._was_available = True
        # Reset the throttle counter so the next down event warns immediately
        self._last_unreachable_warn_ts = 0.0
        self.available = True
        # Recovery: mark this backend's channel healthy immediately so GPU task
        # routing (find_channel/is_healthy) does not wait for the next 30 s poll.
        # Only this channel — never a poll of every backend on the caller's
        # thread (``note_recovered``).
        if _was_recovery:
            try:
                from app.core.channel_health import get_monitor as _ch_monitor
                _ch_monitor().note_recovered(f"backend:{self.name}")
            except Exception as _ch_err:
                logger.debug("channel_health note_recovered failed: %s", _ch_err)

    def _mark_unavailable(self, reason: str = "") -> None:
        """Marks the backend as unavailable; throttled logging."""
        self._log_unreachable(reason)
        self._was_available = False
        self.available = False

    @property
    def supports_loras(self) -> bool:
        """See ``SUPPORTS_LORAS``."""
        return bool(self.SUPPORTS_LORAS)

    @property
    def available(self) -> bool:
        """Available for backend selection. During a cooldown hard False —
        regardless of what the last availability check set (see
        mark_unhealthy). A backend nobody has probed yet counts as available:
        the pool is built without waiting for probes, and a render checks an
        unprobed backend before it uses it (app/imagegen/probes.py)."""
        if self._cooldown_active():
            return False
        return self._available is not False

    @property
    def checked(self) -> bool:
        """Whether anything is known about the reachability of this backend."""
        return self._available is not None

    @property
    def reachable(self) -> bool:
        """What the last probe said, whether or not a cooldown is running."""
        return self._available is not False

    @available.setter
    def available(self, value: bool) -> None:
        self._available = bool(value)

    def _cooldown_active(self) -> bool:
        if not self._cooldown_until:
            return False
        if time.monotonic() < self._cooldown_until:
            return True
        # Expired — reset, the next check_availability may probe again.
        self._cooldown_until = 0.0
        self._cooldown_reason = ""
        return False

    def runtime_status(self) -> Dict[str, Any]:
        """Runtime state for admin surfaces (independent of the config data
        the settings page edits): current availability, an active cooldown
        with its reason and remaining seconds, and the media kind.
        ``checked`` False = no probe has answered yet."""
        remaining = 0
        if self._cooldown_until:
            remaining = max(0, int(self._cooldown_until - time.monotonic()))
        return {
            "available": self.available,
            "checked": self.checked,
            "enabled": self.instance_enabled,
            "cooldown_seconds": remaining,
            "cooldown_reason": self._cooldown_reason if remaining else "",
            "media": self.MEDIA_TYPE,
        }

    def in_cooldown(self) -> bool:
        """Whether a failure cooldown (``mark_unhealthy``) is running right
        now — the routing tells "cooling down" apart from "offline"."""
        return self._cooldown_active()

    def clear_cooldown(self) -> bool:
        """Admin action: lift an active cooldown and probe the backend again
        immediately. Returns the fresh availability — a backend that is truly
        unreachable stays offline until it answers a probe."""
        if self._cooldown_until:
            logger.info("%s: Cooldown per Admin-Aktion aufgehoben (%s)",
                        self.name, self._cooldown_reason or "?")
        self._cooldown_until = 0.0
        self._cooldown_reason = ""
        return bool(self.check_availability())

    # -- backpressure ------------------------------------------------------
    #
    # BUSY IS NOT BROKEN — see BackendBusyError at module level. Backends
    # raise it for timeouts / 429 / 503 with Retry-After / 502 park timeout /
    # gateway-queue waits; the fallback engine catches it and skips the
    # cooldown. A 503 WITHOUT Retry-After ("no healthy backend") is a defect
    # and takes the cooldown path.

    def mark_unhealthy(self, reason: str = "", cooldown_seconds: float = 300.0) -> None:
        """Puts the backend into cooldown after an error.

        Unlike ``available = False`` this survives the next
        ``check_availability`` probe: while the cooldown runs the
        ``available`` property returns False so the match selection skips this
        backend and picks another. After it expires it is probed normally
        again (retry).
        """
        self._available = False
        self._was_available = False
        self._cooldown_until = time.monotonic() + max(0.0, cooldown_seconds)
        self._cooldown_reason = reason or "unhealthy"
        logger.warning("Backend %s in Cooldown fuer %ds: %s",
                       self.name, int(cooldown_seconds), reason)

    @abstractmethod
    def check_availability(self) -> bool:
        """Checks whether the API is reachable. Sets self.available."""
        pass

    def _inject_lora_triggers(self, prompt: str, params: Dict[str, Any]) -> Tuple[str, List[str]]:
        """Prepends the activation words of the active LoRAs to the prompt
        (from the instance-owned lora_library.json): ``(prompt, words)`` —
        the words go on to the prompt limit, which keeps them in a shortened
        prompt. Cloud backends without LoRAs (lora_inputs popped) get
        nothing."""
        try:
            names = [str(l.get("name")).strip()
                     for l in (params.get("lora_inputs") or params.get("loras") or [])
                     if isinstance(l, dict) and (l.get("name") or "").strip()
                     and l.get("name") != "None"]
            if not names:
                return prompt, []
            from app.core.config import get_lora_trigger_words
            words = get_lora_trigger_words(names)
            if not words:
                return prompt, []
            logger.info("%s: LoRA trigger words added: %s", self.name, ", ".join(words))
            return ", ".join(words) + ", " + prompt, [str(w) for w in words]
        except Exception as e:
            logger.debug("LoRA trigger injection failed: %s", e)
            return prompt, []

    def generate(self, prompt: str, negative_prompt: str, params: Dict[str, Any],
                 log_meta: Optional[Dict[str, Any]] = None) -> List[bytes]:
        """Generates images with automatic job tracking for load balancing.

        CENTRAL final step of image creation: (1) include the LoRA activation
        words in the prompt -> final prompt, (2) hand it to the engine,
        (3) on success write the image-prompt logfile — with EXACTLY the final
        prompt that went to the engine. This keeps log == generation without
        every caller having to maintain it. ``log_meta`` provides the caller's
        context (agent_name, original_prompt, PromptBuilder vars …); the
        engine-/prompt-side fields (final_prompt, backend, model, LoRAs,
        reference images, duration, seed, negative) are set by this function
        itself. ``log_meta=None`` -> no logging (e.g. error logging is done by
        the caller).

        Applies central downscale post-processing when ``params`` contains an
        ``image_use_case`` (item / location). Callers that need full
        resolution (outfit, avatar) do not set the key.
        """
        import time as _time
        # The age gate of a world variant, whatever way the caller came: nobody
        # retired is rendered, and nobody who was retired during the render.
        require_media_inputs(params, log_meta)
        # Include the LoRA activation words (per-world repository) centrally in
        # the prompt — applies to ALL backends/paths as soon as a LoRA is active.
        final_prompt, trigger_words = self._inject_lora_triggers(prompt, params)

        # Every render with reference images passes the edit-prompt
        # normaliser: each mention of a reference (<ref N>, "the first
        # image", <Picture N>, <imageN> ...) in this backend's dialect, a
        # mention of a slot that is not sent never reaches the engine, the
        # P-H3 prefix written out — the ONE place every prompt passes on its
        # way to an engine (app/imagegen/edit_prompt.py). No reference = the
        # prompt stays byte-identical.
        from app.imagegen.edit_prompt import normalise
        final_prompt, edit_meta = normalise(final_prompt, params, self)

        # The negative: sent (a negative input exists), folded into the
        # prompt as negations (no input), or dropped (the engine would ignore
        # it: "ignored", a cfg-1 distillate). A fold never happens on the
        # mesh-input and edit occasions (occasions.folds_negative) — their
        # negatives are hundreds of words and broke the request instead of
        # helping it.
        negative_folded: List[str] = []
        mode = self.negative_mode
        occasion = str((params or {}).get("occasion") or "")
        if negative_prompt and mode != "send":
            from app.imagegen.occasions import folds_negative
            if mode == "fold" and folds_negative(occasion):
                from app.imagegen.negation_fold import fold_negatives
                final_prompt, negative_folded = fold_negatives(
                    final_prompt, negative_prompt, self._prompt_family())
                if negative_folded:
                    logger.info("%s: no negative input — folded %d term(s) into "
                                "the prompt: %s", self.name, len(negative_folded),
                                ", ".join(negative_folded))
            else:
                logger.info("%s: negative prompt dropped (%s; %d term(s))", self.name,
                            "the engine ignores it" if mode == "ignored"
                            else f"no negative input, no fold on occasion {occasion!r}",
                            len([t for t in negative_prompt.split(",") if t.strip()]))
            negative_prompt = ""

        # The backend's prompt character limit (manual field, else the hub's
        # alias schema): an over-limit prompt is shortened here — inside a
        # channel worker only from a decision run_on_backend_channel made
        # BEFORE the submission (app/imagegen/prompt_limit.py). No limit =
        # the prompt stays byte-identical.
        from app.imagegen.prompt_limit import fit_prompt
        fit = fit_prompt(self, final_prompt,
                         character=str((log_meta or {}).get("agent_name") or ""), keep=trigger_words)
        final_prompt = fit.prompt

        _t0 = _time.time()
        with self._jobs_lock:
            self._active_jobs += 1
        try:
            result = self._generate(final_prompt, negative_prompt, params)
        finally:
            with self._jobs_lock:
                self._active_jobs = max(0, self._active_jobs - 1)
        require_media_inputs(params, log_meta)

        # Only downscale a real result list; empty/error results pass through.
        # Video backends return MP4 bytes — never run the image downscale on them.
        use_case = (params or {}).get("image_use_case") or ""
        if self.MEDIA_TYPE == "image" and use_case and isinstance(result, list) and result:
            try:
                from app.core.image_postprocess import downscale_bytes
                result = [
                    downscale_bytes(img, use_case) if isinstance(img, (bytes, bytearray)) else img
                    for img in result
                ]
            except Exception as _exc:
                logger.warning("Downscale-Postprocess fehlgeschlagen: %s", _exc)

        # Central logging only on real success (images produced). The caller's
        # ``log_meta`` also gets the prompt the engine really received
        # (``final_prompt``: LoRA triggers, reference wording, folded
        # negatives) and, with reference images, the normaliser's record
        # (``edit_prompt``) — the image service stores both in the image meta.
        # Magic Prompt (openai_diffusion): whether it was sent and what the hub used.
        magic_sent = (params or {}).pop("_magic_prompt", None) if isinstance(params, dict) else None
        revised = (params or {}).pop("_revised_prompt", None) if isinstance(params, dict) else None
        if log_meta is not None and isinstance(result, list) and result:
            log_meta["final_prompt"] = final_prompt
            if magic_sent is not None:
                log_meta["magic_prompt"] = bool(magic_sent)
            if revised:
                log_meta["revised_prompt"] = revised
            if edit_meta.get("refs"):
                log_meta["edit_prompt"] = edit_meta
            self._log_generation(final_prompt, negative_prompt, params,
                                 _time.time() - _t0, log_meta,
                                 negative_folded=negative_folded, fit=fit)
        return result

    @property
    def supports_negative_prompt(self) -> bool:
        """True when a separate negative prompt reaches this engine.

        Resolves the tri-state ``negative_prompt_setting`` through the ONE
        rule in :func:`app.imagegen.negation_fold.backend_supports_negative`.
        Read lazily (not cached in ``__init__``) because subclasses set
        ``model`` after the base constructor, and ``auto`` depends on it.
        """
        from app.imagegen.negation_fold import backend_supports_negative
        return backend_supports_negative(
            self.negative_prompt_setting, self.image_family,
            getattr(self, "model", "") or "")

    @property
    def negative_mode(self) -> str:
        """``"send"`` / ``"fold"`` / ``"ignored"`` — how this backend treats
        the negative prompt (:func:`app.imagegen.negation_fold.negative_mode`)."""
        from app.imagegen.negation_fold import negative_mode
        return negative_mode(self.negative_prompt_setting, self.image_family,
                             getattr(self, "model", "") or "")

    def _prompt_family(self) -> str:
        """Prompt family of this backend: ``"natural"`` or ``"keywords"``."""
        from app.imagegen.negation_fold import resolve_family
        return resolve_family(self.image_family,
                              getattr(self, "model", "") or "")

    def _log_generation(self, final_prompt: str, negative_prompt: str,
                        params: Dict[str, Any], duration_s: float,
                        log_meta: Dict[str, Any],
                        negative_folded: Optional[List[str]] = None,
                        fit: Any = None) -> None:
        """Writes the image-prompt log line with the FINAL prompt + engine-/
        prompt-side fields; ``log_meta`` contributes the caller context.
        ``negative_folded`` lists the terms this run moved from the negative
        into the prompt (backends without a negative input) — the log has to
        show that the negative did not simply vanish."""
        try:
            from app.utils.image_prompt_logger import log_image_prompt
            _model = (params.get("model") or params.get("unet")
                      or getattr(self, 'last_used_checkpoint', '')
                      or getattr(self, 'model', '') or getattr(self, 'checkpoint', '') or '')
            fields = dict(log_meta or {})
            fields.update(
                final_prompt=final_prompt,
                negative_prompt=negative_prompt,
                backend_name=self.name,
                backend_type=self.api_type,
                model=_model,
                loras=params.get("lora_inputs") or params.get("loras") or [],
                reference_images=params.get("reference_images") or {},
                duration_s=round(float(duration_s), 2),
            )
            if negative_folded:
                fields["negative_folded"] = list(negative_folded)
            if fit is not None:
                # The prompt limit this send ran under and what it did; a
                # shortened prompt keeps its full text beside the sent one.
                fields["prompt_char_limit"] = fit.limit or 0
                fields["shorten_method"] = fit.method
                fields.setdefault("original_prompt", fit.unshortened)
                if fit.method != "none":
                    fields["unshortened_prompt"] = fit.unshortened
            if "seed" not in fields and params.get("seed") is not None:
                fields["seed"] = int(params.get("seed") or 0)
            log_image_prompt(**fields)
        except Exception as _le:
            logger.debug("Zentrales Image-Logging fehlgeschlagen: %s", _le)

    @abstractmethod
    def _generate(self, prompt: str, negative_prompt: str, params: Dict[str, Any]) -> List[bytes]:
        """
        Generates images and returns them as a list of PNG bytes.

        Args:
            prompt: The finished prompt (incl. prefix/suffix)
            negative_prompt: Negative prompt
            params: Additional parameters (guidance_scale, steps, etc.)

        Returns:
            List of PNG images as bytes
        """
        pass

    def __repr__(self):
        status = "verfuegbar" if self.available else "nicht verfuegbar"
        return f"{self.name} ({self.api_type}, cost={self.cost}, {status})"
