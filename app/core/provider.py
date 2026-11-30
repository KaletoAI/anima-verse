"""LLM Provider - represents a single API endpoint (e.g. Ollama server, OpenAI API).

Multiple LLM instances can share one provider. Each provider has its own queue
and concurrency settings.
"""
import re
import time
import requests
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.core.log import get_logger

logger = get_logger("provider")


def _reported_capabilities(entry: Dict[str, Any]) -> Dict[str, Any]:
    """What an OpenAI-style /models entry states about itself.

    llama-swap (and OpenRouter-style catalogs) carry ``capabilities``
    (function_calling / vision), ``architecture.input_modalities`` and
    ``supported_parameters``. ``None`` = the entry says nothing.
    """
    caps = entry.get("capabilities") if isinstance(entry.get("capabilities"), dict) else {}
    arch = entry.get("architecture") if isinstance(entry.get("architecture"), dict) else {}
    inputs = arch.get("input_modalities")
    params = entry.get("supported_parameters")
    vision = caps.get("vision") if isinstance(caps.get("vision"), bool) else None
    if vision is None and isinstance(inputs, list):
        vision = "image" in inputs
    tools = caps.get("function_calling") if isinstance(caps.get("function_calling"), bool) else None
    if tools is None and isinstance(params, list):
        tools = "tools" in params
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    swap = meta.get("llamaswap") if isinstance(meta.get("llamaswap"), dict) else {}
    # Parallel slots the server runs for this model (llama-swap meta, else
    # the "slots=N" token of its description); None = not reported.
    slots = swap.get("max_num_seqs")
    if not (type(slots) is int and slots > 0):
        match = re.search(r"(?:^|[\s|])slots=(\d+)", str(entry.get("description") or ""))
        slots = int(match.group(1)) if match and int(match.group(1)) > 0 else None
    return {"vision": vision, "tool_calling": tools,
            "quantization": str(swap.get("quantization") or ""), "slots": slots}


def _catalog_pricing(pricing: Any) -> tuple:
    """``(listed, input $/1M, output $/1M)`` of one /models entry's ``pricing``.

    Two schemas arrive here. Together: ``input``/``output`` as numbers per 1M
    tokens; an entry with neither above zero is a dedicated (non-serverless)
    model and is NOT listed. OpenRouter (also what the AI-Hub gateway sends for
    every model since 2026-11-04): ``prompt``/``completion`` as STRINGS in USD
    per TOKEN — "0" is a free model, "-1" an unknown price (router models), both
    listed. Reading the second schema with the first one's keys found no price
    on any model and hid every priced one (OpenRouter 429 -> 24, every local
    gateway model gone). No ``pricing`` dict: listed, no price."""
    def num(v: Any) -> float:
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0
    if not isinstance(pricing, dict):
        return True, 0.0, 0.0
    if "prompt" in pricing or "completion" in pricing:
        per_m = lambda v: max(num(v), 0.0) * 1_000_000  # noqa: E731 — negative = unknown -> no price
        return True, per_m(pricing.get("prompt")), per_m(pricing.get("completion"))
    price_in, price_out = num(pricing.get("input")), num(pricing.get("output"))
    return (price_in > 0 or price_out > 0), price_in, price_out


def _parameter_size_from_name(model_id: str) -> str:
    """'gemma-4-26b-a4b-it' -> '26B-A4B', 'granite-4.1-8b' -> '8B'; '' if absent."""
    match = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)b(?:-a(\d+(?:\.\d+)?)b)?(?![a-z0-9])",
                      model_id.lower().rsplit("/", 1)[-1])
    if not match:
        return ""
    return f"{match.group(1)}B" + (f"-A{match.group(2)}B" if match.group(2) else "")


@dataclass
class Provider:
    """Represents a single LLM API endpoint."""
    name: str                           # e.g. "OllamaLocal"
    type: str                           # "ollama", "openai", etc.
    api_base: str                       # e.g. "http://localhost:11434/v1"
    api_key: str
    max_concurrent: int = 1             # Max parallel requests
    timeout: Optional[int] = None       # Request timeout in seconds (None = use global default)
    rate_limit_requests: int = 0
    rate_limit_window_seconds: int = 60
    max_parallel_llm: int = 0
    # Request-body parameters for calls whose thinking is off (config field
    # ``thinking_off_params``; merged by LLMClient._build_kwargs).
    thinking_off_params: Dict[str, Any] = field(default_factory=dict)
    quota: Any = field(default=None, repr=False)
    available: bool = False
    # Cooldown gate set by upstream-failure detector (5xx, connection drop,
    # process-crash). check_availability() respects this without re-probing,
    # so a flaky provider doesn't oscillate available/unavailable across
    # health checks. Auto-clears when the timestamp passes.
    _cooldown_until: float = field(default=0.0, repr=False)
    _cooldown_reason: str = field(default="", repr=False)

    # Model list cache
    _models_cache: List[Dict[str, Any]] = field(default_factory=list, repr=False)
    _models_cache_time: float = field(default=0.0, repr=False)

    def __post_init__(self):
        from app.core.provider_quota import ProviderQuota
        if self.quota is None:
            self.quota = ProviderQuota(self.rate_limit_requests, self.rate_limit_window_seconds)

    def get_native_api_base(self) -> str:
        """Returns API base without /v1 suffix (for native Ollama API calls)."""
        base = self.api_base.rstrip("/")
        if base.endswith("/v1"):
            return base[:-3]
        return base

    def mark_unhealthy(self, reason: str, cooldown_seconds: float = 300.0) -> None:
        """Force the provider into a cooldown after an upstream failure.

        Used when a request mid-flight crashed the backend (e.g. 5xx,
        process exit, connection reset) but the /models probe might still
        report 200. The cooldown blocks scheduling here so the routing
        chain falls through to the next provider until the window expires.

        ONE warning per outage: the same failure reaches this method twice
        (the queue worker sees the task fail, llm_router.llm_call sees the
        re-raised exception). A repeat while the cooldown still runs only
        extends the deadline and logs DEBUG — the second warning said
        nothing the first one had not.
        """
        import time as _time
        already_cooling = self._cooldown_active()
        self.available = False
        self._cooldown_until = _time.monotonic() + max(0.0, cooldown_seconds)
        self._cooldown_reason = reason or "unhealthy"
        if already_cooling:
            logger.debug("Provider %s stays in cooldown for another %ds: %s",
                         self.name, int(cooldown_seconds), reason)
        else:
            logger.warning("Provider %s in cooldown for %ds: %s",
                           self.name, int(cooldown_seconds), reason)

    def _cooldown_active(self) -> bool:
        if not self._cooldown_until:
            return False
        import time as _time
        return _time.monotonic() < self._cooldown_until

    def check_availability(self) -> bool:
        """Checks if this provider endpoint is reachable."""
        if self._cooldown_active():
            self.available = False
            return False
        # Cooldown expired — clear marker before probing.
        if self._cooldown_until:
            self._cooldown_until = 0.0
            self._cooldown_reason = ""
        try:
            headers = {}
            if self.api_key and self.api_key not in ("ollama-local", ""):
                headers["Authorization"] = f"Bearer {self.api_key}"

            if self.type == "ollama":
                # Try OpenAI-compatible /models endpoint
                url = f"{self.api_base.rstrip('/')}/models"
                resp = requests.get(url, headers=headers, timeout=10, allow_redirects=False)
                if resp.status_code == 200:
                    self.available = True
                    logger.info("OK   %s (%s, %s)", self.name, self.type, self.api_base)
                    return True

                # Fallback: native Ollama /api/tags
                native = self.get_native_api_base()
                resp = requests.get(f"{native}/api/tags", headers=headers, timeout=10, allow_redirects=False)
                if resp.status_code == 200:
                    self.available = True
                    logger.info("OK   %s (%s, %s)", self.name, self.type, self.api_base)
                    return True

                logger.warning("FAIL %s (%s): not reachable at %s", self.name, self.type, self.api_base)
                self.available = False
                return False

            elif self.type == "anthropic":
                # Anthropic Claude API: GET /models with an x-api-key header.
                url = f"{self.api_base.rstrip('/')}/models"
                anth_headers = {
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                }
                resp = requests.get(url, headers=anth_headers, timeout=10, allow_redirects=False)
                self.available = resp.status_code == 200
                if self.available:
                    logger.info("OK   %s (anthropic, %s)", self.name, self.api_base)
                else:
                    logger.warning("FAIL %s (anthropic): HTTP %d", self.name, resp.status_code)
                return self.available

            else:
                # OpenAI and other types: GET /models with auth
                url = f"{self.api_base.rstrip('/')}/models"
                resp = requests.get(url, headers=headers, timeout=10, allow_redirects=False)
                self.available = resp.status_code == 200
                if self.available:
                    logger.info("OK   %s (%s, %s)", self.name, self.type, self.api_base)
                else:
                    logger.warning("FAIL %s (%s): HTTP %d", self.name, self.type, resp.status_code)
                return self.available

        except requests.exceptions.ConnectionError:
            logger.warning("FAIL %s (%s): connection refused at %s", self.name, self.type, self.api_base)
            self.available = False
        except Exception as e:
            logger.error("FAIL %s (%s): %s", self.name, self.type, e)
            self.available = False

        return self.available

    def _do_unload(self, timeout: int = 30) -> bool:
        """Unloads all models via the /unload endpoint (used by the GPU-OOM retry)."""
        native = self.get_native_api_base()
        url = f"{native}/unload"
        try:
            logger.info("[%s] Unloading models: GET %s", self.name, url)
            resp = requests.get(url, timeout=timeout, allow_redirects=False)
            if resp.status_code == 200:
                logger.info("[%s] Models unloaded (VRAM freed)", self.name)
                return True
            else:
                logger.warning("[%s] Unload returned HTTP %d", self.name, resp.status_code)
                return False
        except requests.exceptions.ConnectionError:
            logger.warning("[%s] Unload failed: connection refused at %s", self.name, url)
            return False
        except Exception as e:
            logger.error("[%s] Unload failed: %s", self.name, e)
            return False

    def list_models(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Lists available models from this provider.

        Ollama: GET /api/tags -> models[].name, .size, .details
        OpenAI: GET /models -> data[].id
        Results are cached for 60 seconds.
        """
        if not force_refresh and self._models_cache and (time.time() - self._models_cache_time) < 60:
            return self._models_cache

        models: List[Dict[str, Any]] = []
        try:
            headers = {}
            if self.api_key and self.api_key not in ("ollama-local", ""):
                headers["Authorization"] = f"Bearer {self.api_key}"

            if self.type == "ollama":
                native = self.get_native_api_base()
                resp = requests.get(f"{native}/api/tags", headers=headers, timeout=10, allow_redirects=False)
                if resp.status_code == 200:
                    data = resp.json()
                    for m in data.get("models", []):
                        raw_size = m.get("size", 0)
                        models.append({
                            "name": m.get("name", ""),
                            "size": raw_size,
                            "size_gb": round(raw_size / (1024**3), 1) if raw_size else 0,
                            "parameter_size": m.get("details", {}).get("parameter_size", ""),
                            "family": m.get("details", {}).get("family", ""),
                            "quantization": m.get("details", {}).get("quantization_level", ""),
                        })
            elif self.type == "anthropic":
                url = f"{self.api_base.rstrip('/')}/models"
                anth_headers = {
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                }
                resp = requests.get(url, headers=anth_headers, timeout=10, allow_redirects=False)
                if resp.status_code == 200:
                    data = resp.json()
                    for m in data.get("data", []):
                        models.append({
                            "name": m.get("id", ""),
                            "size": 0,
                            "size_gb": 0,
                            "parameter_size": "",
                            "family": "claude",
                            "quantization": "",
                        })
            else:
                url = f"{self.api_base.rstrip('/')}/models"
                resp = requests.get(url, headers=headers, timeout=10, allow_redirects=False)
                if resp.status_code == 200:
                    data = resp.json()
                    raw = data.get("data", []) if isinstance(data, dict) else data
                    for m in raw:
                        # Language catalogs use chat (Together) or text (Venice).
                        # Keep untyped OpenAI entries; exclude image/video/audio.
                        mtype = m.get("type", "")
                        if mtype and mtype not in ("chat", "text"):
                            continue

                        # Serverless filter (Together schema only) + price per 1M
                        # tokens in either schema — see _catalog_pricing.
                        listed, price_in, price_out = _catalog_pricing(m.get("pricing"))
                        if not listed:
                            continue

                        # Keep vision/VL/OCR models for image tasks and flag them
                        # so the UI can mark them as "(vision)". A server that
                        # reports capabilities (llama-swap: capabilities,
                        # architecture.input_modalities, supported_parameters)
                        # decides; otherwise the name can only confirm vision.
                        mid = m.get("id", "").lower()
                        display = m.get("display_name", "").lower()
                        reported = _reported_capabilities(m)
                        is_vision = reported["vision"]
                        if is_vision is None and any(tag in mid or tag in display for tag in
                                                     ("-vl-", "-vl ", "vl-", "/vl-", "-ocr", "vision")):
                            is_vision = True

                        ctx_len = m.get("context_length", 0) or (m.get("meta") or {}).get("n_ctx", 0)
                        display_name = m.get("display_name", "") or m.get("id", "")

                        models.append({
                            "name": m.get("id", ""),
                            "display_name": display_name,
                            "size": 0,
                            "size_gb": 0,
                            "parameter_size": _parameter_size_from_name(m.get("id", "")),
                            "family": m.get("organization", ""),
                            "quantization": reported["quantization"],
                            "context_length": ctx_len,
                            "vision": is_vision,
                            "tool_calling": reported["tool_calling"],
                            "slots": reported["slots"],
                            "pricing": {"input": price_in, "output": price_out},
                        })

        except Exception as e:
            logger.error("list_models failed for %s: %s", self.name, e)

        self._models_cache = models
        self._models_cache_time = time.time()
        return models

    def has_model(self, model_name: str) -> bool:
        """Checks if this provider has the given model available.

        Handles Ollama tag normalization: 'model' matches 'model:latest'.
        """
        for m in self.list_models():
            if m["name"] == model_name:
                return True
            # 'Qwen3-8B' matches 'Qwen3-8B:latest' and vice versa
            if ":" not in model_name and m["name"] == f"{model_name}:latest":
                return True
            if model_name.endswith(":latest") and m["name"] == model_name[:-7]:
                return True
        return False
