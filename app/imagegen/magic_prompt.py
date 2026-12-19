"""Magic Prompt — the AI hub's in-graph prompt enhancer, switched per render.

Some hub aliases (Qwen2.1*, Flux2-9B*, Ideogram-4.6-dev) take the request
parameter ``use_magic_prompt``: an enhancer model inside the ComfyUI graph
rewrites the prompt (seeing the reference images) before the diffusion model
encodes it. The hub returns the prompt it really used as ``revised_prompt``
in each ``data[]`` element of the OpenAI images response.

Where the value comes from (spec docs/superpowers/specs/2026-12-19-magic-prompt-design.md):
  * the routing switch of the chain ENTRY a render runs on:
    ``image_generation.magic_prompt = {occasion: {entry_spec: bool}}``
    (edited on /admin/settings → Media Generation → Routing);
  * a dialog's explicit choice, set around the render with ``override()`` —
    it wins over the entry switch.
``routing.run_routed`` resolves it per route into ``CURRENT``;
``ImageService.run_on_backend_channel`` carries it into the GPU worker; the
backend reads it through ``value_for(backend)``.

The key is sent ONLY when a value was set explicitly and the backend's alias
schema declares ``use_magic_prompt``. No value = nothing sent = the hub's own
default (Ideogram keeps running with it on, the others with it off).
"""
from __future__ import annotations

import contextlib
import contextvars
from typing import Any, Dict, Iterator, Optional

from app.core.log import get_logger

logger = get_logger("magic_prompt")

#: The request parameter and the schema param name of the hub contract.
PARAM = "use_magic_prompt"
#: The response field of the OpenAI images path carrying the used prompt.
REVISED_FIELD = "revised_prompt"
#: Where a backend hands the revised prompt to ``ImageBackend.generate``.
PARAMS_KEY = "_revised_prompt"

#: Backend types that talk to the hub's OpenAI images path.
_HUB_TYPES = frozenset({"openai_diffusion"})

#: The resolved value of the render running in this context (None = send nothing).
CURRENT: contextvars.ContextVar[Optional[bool]] = contextvars.ContextVar(
    "magic_prompt_current", default=None)
#: A dialog's explicit choice for the renders inside ``override()``.
OVERRIDE: contextvars.ContextVar[Optional[bool]] = contextvars.ContextVar(
    "magic_prompt_override", default=None)


def schema_default(schema: Any) -> Optional[bool]:
    """The default of ``use_magic_prompt`` in an alias schema, or None when the
    alias does not declare the parameter."""
    if not isinstance(schema, dict):
        return None
    for param in schema.get("params") or []:
        if isinstance(param, dict) and param.get("name") == PARAM:
            return bool(param.get("default"))
    return None


def supported(backend: Any) -> Optional[bool]:
    """The hub default of Magic Prompt for ``backend`` when its alias offers it,
    else None. Never raises: an unreadable schema counts as unsupported."""
    if backend is None or getattr(backend, "api_type", "") not in _HUB_TYPES:
        return None
    try:
        from app.imagegen.prompt_limit import hub_schema
        schema = hub_schema(getattr(backend, "api_url", "") or "",
                            getattr(backend, "model", "") or "",
                            getattr(backend, "api_key", "") or "")
    except Exception as exc:  # noqa: BLE001 — capability must never break a render
        logger.debug("Magic Prompt capability of %s unreadable: %s", getattr(backend, "name", "?"), exc)
        return None
    return schema_default(schema)


def entry_value(occasion: str, spec: str) -> Optional[bool]:
    """The stored switch of chain entry ``spec`` in ``occasion``, or None."""
    from app.core import config
    table = config.get("image_generation.magic_prompt", {}) or {}
    if not isinstance(table, dict):
        return None
    row = table.get(str(occasion or "").strip())
    if not isinstance(row, dict):
        return None
    from app.imagegen.routing import normalize_spec
    want = normalize_spec(spec)
    for key, value in row.items():
        if isinstance(value, bool) and normalize_spec(key) == want:
            return value
    return None


def resolve(occasion: str, spec: str) -> Optional[bool]:
    """The value a routed render on entry ``spec`` runs with: the dialog's
    override when one is set, else the entry switch."""
    forced = OVERRIDE.get()
    if forced is not None:
        return forced
    return entry_value(occasion, spec)


@contextlib.contextmanager
def override(value: Optional[bool]) -> Iterator[None]:
    """A dialog's explicit choice for every render inside the block (None =
    no choice: the entry switch decides). Also sets ``CURRENT`` so an
    explicit backend pick outside ``run_routed`` sends it too."""
    t_override = OVERRIDE.set(value)
    t_current = CURRENT.set(value) if value is not None else None
    try:
        yield
    finally:
        if t_current is not None:
            CURRENT.reset(t_current)
        OVERRIDE.reset(t_override)


@contextlib.contextmanager
def current(value: Optional[bool]) -> Iterator[None]:
    """Run the block with ``CURRENT`` = ``value`` (routing and the channel worker)."""
    token = CURRENT.set(value)
    try:
        yield
    finally:
        CURRENT.reset(token)


def value_for(backend: Any) -> Optional[bool]:
    """What ``backend`` sends as ``use_magic_prompt`` right now: the current
    value when one is set and the backend supports it, else None (send nothing)."""
    value = CURRENT.get()
    if value is None:
        return None
    if supported(backend) is None:
        return None
    return value


def parse_override(value: Any) -> Optional[bool]:
    """A request's ``magic_prompt`` field: a bool, or None when absent/unclear."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


def stored_or(value: Optional[bool], meta: Any) -> Optional[bool]:
    """A regenerate's value: the request's explicit choice, else what the source
    image was rendered with (its meta ``magic_prompt``), else None."""
    if value is not None:
        return value
    stored = (meta or {}).get("magic_prompt") if isinstance(meta, dict) else None
    return stored if isinstance(stored, bool) else None


def revised_from_response(body: Any) -> str:
    """The first non-empty ``revised_prompt`` of an OpenAI images response, or ""."""
    if not isinstance(body, dict):
        return ""
    for item in body.get("data") or []:
        if isinstance(item, dict):
            text = item.get(REVISED_FIELD)
            if isinstance(text, str) and text.strip():
                return text.strip()
    return ""


def preset_of(row: Dict[str, Any]) -> Dict[str, bool]:
    """The Magic Prompt preset of "Auto (routing)" from an ``explain_occasion``
    row: ``{supported, default}`` of the entry the occasion resolves to (its
    stored switch, else the hub default). Unsupported or nothing resolved ->
    ``{"supported": False, "default": False}``."""
    for entry in (row or {}).get("chain") or []:
        if entry.get("position") == row.get("position") and entry.get("backend") == row.get("resolved"):
            m = entry.get("magic_prompt") or {}
            if m.get("supported") is None:
                break
            value = m.get("value")
            return {"supported": True, "default": bool(m["supported"] if value is None else value)}
    return {"supported": False, "default": False}
