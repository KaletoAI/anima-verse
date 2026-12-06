"""Model capabilities — lookup for model abilities (tool calling, vision, ...).

Reads ``shared/config/model_capabilities.json`` and offers substring matching
(the longest match wins, mirroring ``tool_formats.MODEL_FORMAT_LIBRARY``).

The file is SHARED across every world and tracked in git: what a model can do
and how it scored in the suitability test describes the model plus the hardware
behind it, never the world it was tested from. Old per-world files are folded
in once by ``model_capabilities_migration``.
"""
import json
import threading
from copy import deepcopy
from uuid import uuid4
from typing import Any, Dict, Optional

from app.core.log import get_logger

logger = get_logger("model_capabilities")

from app.core.paths import (
    get_model_capabilities_path as _caps_path,
    get_model_capabilities_outputs_path as _outputs_path,
)

_cache: Optional[Dict[str, Any]] = None
# Serializes read-modify-write on the JSON file — otherwise parallel test jobs
# (different providers) can overwrite each other while saving.
_write_lock = threading.RLock()


def _load() -> Dict[str, Any]:
    """Loads the capabilities file (lazy, cached)."""
    global _cache
    if _cache is not None:
        return _cache
    if not _caps_path().exists():
        _cache = {}
        return _cache
    try:
        with open(_caps_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        _cache = {key: {field: value for field, value in caps.items()
                        if not field.startswith("tested_") or current_suitability(caps)}
                  for key, caps in data.get("models", {}).items()}
    except Exception as e:
        logger.error("Failed to load %s: %s", _caps_path(), e)
        _cache = {}
    return _cache


def _load_full_file() -> Dict[str, Any]:
    """Loads the complete JSON file (including _comment etc.)."""
    if not _caps_path().exists():
        return {"_comment": "Model Capabilities.", "models": {}}
    try:
        with open(_caps_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"_comment": "Model Capabilities.", "models": {}}


def _save_full_file(data: Dict[str, Any]) -> None:
    """Saves the complete JSON file and invalidates the caches."""
    global _cache, _suit_cache
    _caps_path().parent.mkdir(parents=True, exist_ok=True)
    with open(_caps_path(), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    _cache = None
    _suit_cache = None


def invalidate_cache() -> None:
    """Drops the in-process caches — call after writing the file elsewhere."""
    global _cache, _suit_cache
    _cache = None
    _suit_cache = None


# Suitability test results: kept apart from the capability patterns and keyed by
# the full "Provider::Model" (lowercased) — so the same model on different
# hardware keeps separate results (speed above all) and they do NOT overwrite
# each other. Capabilities (tool_calling/vision/notes) stay shared model-wide
# via substring match.
_suit_cache: Optional[Dict[str, Any]] = None


def _load_suit() -> Dict[str, Any]:
    global _suit_cache
    if _suit_cache is not None:
        return _suit_cache
    _suit_cache = _load_full_file().get("suitability", {}) or {}
    return _suit_cache


def get_all_suitability() -> Dict[str, Any]:
    """All suitability results (key = 'provider::model' lowercased)."""
    return {key: value for key, value in _load_suit().items() if current_suitability(value)}


def prefill_from_provider(caps: Dict[str, Any], model: Dict[str, Any]) -> list[str]:
    """Fill vision / tool_calling the admin left unknown (None) from what the
    provider's model list reports; return the fields filled. A stored Yes/No
    always wins; the provider claim is never written back."""
    filled = []
    for field in ("vision", "tool_calling"):
        if caps.get(field) is None and isinstance(model.get(field), bool):
            caps[field] = model[field]
            filled.append(field)
    return filled


def current_suitability(result: Dict[str, Any]) -> bool:
    """Only scorer generation 5 or later is current (earlier ones scored
    stricter than the game: own tool regex, exact names, bare JSON only)."""
    version = (result.get("tested_suitability") or result).get("scorer_version", "")
    prefix, _, number = str(version).rpartition("-")
    return prefix == "suitability" and number.isdigit() and int(number) >= 5


def delete_old_suitability() -> int:
    """Remove obsolete results and diagnostics using fresh, locked disk reads."""
    with _write_lock:
        data = _load_full_file()
        results = data.setdefault("suitability", {})
        obsolete = [key for key, value in results.items() if not current_suitability(value)]
        for key in obsolete:
            del results[key]
        history = data.get("suitability_history", {})
        for key in list(history):
            history[key] = [item for item in history[key] if current_suitability(item)] if key not in obsolete else []
            if not history[key]:
                del history[key]
        # Legacy tests also stored tested_* fields inside capability patterns.
        for value in data.get("models", {}).values():
            if not current_suitability(value):
                for field in list(value):
                    if field.startswith("tested_"):
                        del value[field]
        raw = _load_outputs_file()
        for section in ("outputs", "history"):
            entries = raw.get(section, {})
            for key in list(entries):
                if section == "history":
                    entries[key] = [item for item in entries[key] if current_suitability(item)] if key not in obsolete else []
                    keep = bool(entries[key])
                else:
                    keep = key not in obsolete and current_suitability(entries[key])
                if not keep:
                    del entries[key]
        if _outputs_path().exists():
            with open(_outputs_path(), "w", encoding="utf-8") as stream:
                json.dump(raw, stream, indent=2, ensure_ascii=False)
        _save_full_file(data)
        return len(obsolete)


def delete_suitability(model_full: str) -> bool:
    """Remove a model's tools-test result, its history and its raw answers."""
    with _write_lock:
        data = _load_full_file()
        key = (model_full or "").lower()
        found = data.get("suitability", {}).pop(key, None) is not None
        data.get("suitability_history", {}).pop(key, None)
        _save_full_file(data)
        raw = _load_outputs_file()
        raw.get("outputs", {}).pop(key, None)
        raw.get("history", {}).pop(key, None)
        if _outputs_path().exists():
            with open(_outputs_path(), "w", encoding="utf-8") as f:
                json.dump(raw, f, indent=2, ensure_ascii=False)
        return found


def get_suitability_outputs(model_full: str, run_id: str = "") -> Dict[str, Any]:
    """Look up a run in the local sidecar, including superseded diagnostics."""
    with _write_lock:
        data = _load_outputs_file()
        key = model_full.lower()
        latest = data.get("outputs", {}).get(key, {})
        if not run_id or latest.get("run_id") == run_id:
            return latest
        return next((item for item in reversed(data.get("history", {}).get(key, []))
                     if item.get("run_id") == run_id), {})


def save_suitability(model_full: str, result: Dict[str, Any]) -> None:
    """Saves/updates the suitability result for 'Provider::Model'.

    Lock-protected so parallel test jobs do not overwrite each other.
    """
    with _write_lock:
        data = _load_full_file()
        key = (model_full or "").lower()
        previous = data.setdefault("suitability", {}).get(key)
        if previous is not None:
            data.setdefault("suitability_history", {}).setdefault(key, []).append(previous)
        result = deepcopy(result)
        if isinstance(result.get("tested_suitability"), dict):
            result["tested_suitability"]["diagnostic_run_id"] = (
                _load_outputs_file().get("outputs", {}).get(key, {}).get("run_id"))
        data["suitability"][key] = result
        _save_full_file(data)


# --- Raw test outputs -------------------------------------------------------
# The suitability test replays REAL logged prompts, so a model's raw answer
# quotes characters and plot from the world it ran against. Useful for tuning
# templates, impossible to share — it lives in a gitignored sidecar file next to
# the results, keyed the same way.


def _load_outputs_file() -> Dict[str, Any]:
    path = _outputs_path()
    if not path.exists():
        return {"_comment": "Raw suitability test answers — local only.", "outputs": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"_comment": "Raw suitability test answers — local only.", "outputs": {}}


def save_raw_outputs(model_full: str, outputs: Dict[str, Any]) -> None:
    """Stores the raw answers of one test run in the local sidecar file."""
    if not outputs:
        return
    # Keep prompt text local beside the answers, never in the shared results.
    from app.core.model_suitability import load_cases
    outputs = dict(outputs)
    outputs["run_id"] = uuid4().hex
    fixture = load_cases(auto_build=False)
    outputs["prompts"] = {
        case["id"]: {"system": case.get("system", ""), "user": case.get("user", "")}
        for case in fixture.get("cases", [])
        if fixture.get("fixture_version") == outputs.get("fixture_version") and case["id"] in outputs.get("cases", {})
    }
    with _write_lock:
        data = _load_outputs_file()
        key = (model_full or "").lower()
        previous = data.setdefault("outputs", {}).get(key)
        if previous is not None:
            data.setdefault("history", {}).setdefault(key, []).append(previous)
        data["outputs"][key] = outputs
        _outputs_path().parent.mkdir(parents=True, exist_ok=True)
        with open(_outputs_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)


# --- Roleplay test results ----------------------------------------------------
# A table of its own (rp_results), apart from the tool/helper suitability: the
# two tests answer different questions about a model and are run with
# different settings. Keyed the same way ("provider::model", lowercased).


def current_rp_result(result: Dict[str, Any]) -> bool:
    """Scorer generation rp-1 or later."""
    prefix, _, number = str((result or {}).get("scorer_version", "")).rpartition("-")
    return prefix == "rp" and number.isdigit() and int(number) >= 1


def get_all_rp_results() -> Dict[str, Any]:
    """Current RP results (key = 'provider::model' lowercased), read fresh
    under the lock — the table is small and written by background jobs."""
    with _write_lock:
        results = _load_full_file().get("rp_results", {}) or {}
    return {key: value for key, value in results.items() if current_rp_result(value)}


def save_rp_result(model_full: str, result: Dict[str, Any]) -> None:
    """Store the RP result; the previous one moves to rp_results_history."""
    with _write_lock:
        data = _load_full_file()
        key = (model_full or "").lower()
        previous = data.setdefault("rp_results", {}).get(key)
        if previous is not None:
            data.setdefault("rp_results_history", {}).setdefault(key, []).append(previous)
        data["rp_results"][key] = deepcopy(result)
        _save_full_file(data)


def delete_rp_result(model_full: str) -> bool:
    """Remove a model's RP result, its history and its raw answers."""
    with _write_lock:
        data = _load_full_file()
        key = (model_full or "").lower()
        found = data.get("rp_results", {}).pop(key, None) is not None
        data.get("rp_results_history", {}).pop(key, None)
        _save_full_file(data)
        raw = _load_outputs_file()
        raw.get("rp_outputs", {}).pop(key, None)
        raw.get("rp_history", {}).pop(key, None)
        if _outputs_path().exists():
            with open(_outputs_path(), "w", encoding="utf-8") as f:
                json.dump(raw, f, indent=2, ensure_ascii=False)
        return found


def get_rp_history(model_full: str) -> list:
    """Earlier RP results of this model, oldest first."""
    with _write_lock:
        return list(_load_full_file().get("rp_results_history", {}).get((model_full or "").lower(), []))


def save_rp_outputs(model_full: str, outputs: Dict[str, Any]) -> None:
    """Raw answers + judge answers of one RP run, local sidecar only."""
    outputs = dict(outputs)
    outputs["run_id"] = uuid4().hex
    with _write_lock:
        data = _load_outputs_file()
        key = (model_full or "").lower()
        previous = data.setdefault("rp_outputs", {}).get(key)
        if previous is not None:
            # Keep the last three superseded runs only — every run carries all answers.
            history = data.setdefault("rp_history", {}).setdefault(key, [])
            history.append(previous)
            del history[:-3]
        data["rp_outputs"][key] = outputs
        _outputs_path().parent.mkdir(parents=True, exist_ok=True)
        with open(_outputs_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)


def get_rp_outputs(model_full: str, run_id: str = "") -> Dict[str, Any]:
    with _write_lock:
        data = _load_outputs_file()
        key = (model_full or "").lower()
        latest = data.get("rp_outputs", {}).get(key, {})
        if not run_id or latest.get("run_id") == run_id:
            return latest
        return next((item for item in reversed(data.get("rp_history", {}).get(key, []))
                     if item.get("run_id") == run_id), {})


# --- Sampler presets ----------------------------------------------------------
# Vendor or operator sampling presets per "provider::model" (lowercased key),
# used to prefill the Roleplay test setup instead of falling back to arbitrary
# form defaults.

SAMPLER_PRESET_SOURCES = ("card", "generation_config", "provider_docs", "none", "own")


def _normalize_model_full(model_full: str) -> str:
    if not isinstance(model_full, str) or "::" not in model_full:
        raise ValueError("model_full must be 'provider::model'")
    provider, _, model = model_full.partition("::")
    provider, model = provider.strip(), model.strip()
    if not provider or not model:
        raise ValueError("model_full must be 'provider::model'")
    return f"{provider}::{model}"


def validate_sampler_preset(preset: Any) -> Dict[str, Any]:
    """Validate a per-model sampler preset, reusing rp_test's range checks."""
    from app.core.rp_test import validate_sampler_fields
    defaults = {
        "temperature": None,
        "top_p": None,
        "repetition_penalty": None,
        "thinking_budget": 0,
        "extra_params": {},
        "source": None,
        "note": "",
    }
    if not isinstance(preset, dict) or preset.keys() - defaults.keys():
        raise ValueError("preset must be an object with known keys only")
    result = validate_sampler_fields({**defaults, **deepcopy(preset)})
    if result["source"] not in SAMPLER_PRESET_SOURCES:
        raise ValueError(f"source must be one of {', '.join(SAMPLER_PRESET_SOURCES)}")
    if not isinstance(result["note"], str) or len(result["note"]) > 500:
        raise ValueError("note must be a string of at most 500 characters")
    return result


def get_all_sampler_presets() -> Dict[str, Any]:
    """All sampler presets (key = 'provider::model' lowercased), read fresh under the lock."""
    with _write_lock:
        presets = _load_full_file().get("sampler_presets", {}) or {}
        return deepcopy(presets) if isinstance(presets, dict) else {}


def get_sampler_preset(model_full: str) -> Optional[Dict[str, Any]]:
    """Look up a model's sampler preset (case-insensitive on 'provider::model')."""
    if not isinstance(model_full, str):
        return None
    provider, sep, model = model_full.partition("::")
    key = f"{provider.strip()}::{model.strip()}".lower() if sep else model_full.strip().lower()
    with _write_lock:
        presets = _load_full_file().get("sampler_presets", {}) or {}
        if not isinstance(presets, dict):
            return None
        found = presets.get(key)
        return deepcopy(found) if found is not None else None


def save_sampler_preset(model_full: str, preset: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and store a sampler preset for 'provider::model'; returns the saved record."""
    from app.core.timeutils import utc_now
    canonical = _normalize_model_full(model_full)
    validated = validate_sampler_preset(preset)
    with _write_lock:
        record = {
            "model": canonical,
            **validated,
            "updated_at": utc_now().isoformat(timespec="seconds"),
        }
        data = _load_full_file()
        presets = data.get("sampler_presets")
        if not isinstance(presets, dict):
            presets = {}
            data["sampler_presets"] = presets
        presets[canonical.lower()] = deepcopy(record)
        _save_full_file(data)
        return record


def delete_sampler_preset(model_full: str) -> bool:
    """Remove a model's sampler preset. Returns True if it existed."""
    if not isinstance(model_full, str):
        return False
    provider, sep, model = model_full.partition("::")
    key = f"{provider.strip()}::{model.strip()}".lower() if sep else model_full.strip().lower()
    with _write_lock:
        data = _load_full_file()
        presets = data.get("sampler_presets", {})
        if not isinstance(presets, dict) or key not in presets:
            return False
        del presets[key]
        _save_full_file(data)
        return True


def get_model_capabilities(model_name: str) -> Dict[str, Any]:
    """Resolves the capabilities for a model via substring match.

    The longest match wins. Falls back to the '_default' entry.

    Args:
        model_name: Full model name (e.g. "OllamaChat::mistral:7b",
                     "mistral:7b", "hf.co/Example/Some-Model-GGUF:Q4_K_M")

    Returns:
        Dict of capabilities: tool_calling, vision, notes_de, ...
    """
    models = _load()
    if not model_name or not models:
        return models.get("_default", {})

    # Strip the provider prefix (e.g. "OllamaChat::mistral:7b" -> "mistral:7b")
    if "::" in model_name:
        model_name = model_name.split("::", 1)[1]

    model_lower = model_name.lower()

    # Exact match first
    if model_lower in models:
        return models[model_lower]

    # Substring match (the longest match wins)
    best_match = ""
    best_caps = models.get("_default", {})

    for pattern, caps in models.items():
        if pattern.startswith("_"):
            continue
        if pattern.lower() in model_lower and len(pattern) > len(best_match):
            best_match = pattern
            best_caps = caps

    return best_caps


def get_all_capabilities() -> Dict[str, Any]:
    """Returns every entry (for the admin page)."""
    return dict(_load())


def save_model_capability(pattern: str, capabilities: Dict[str, Any]) -> None:
    """Saves/updates one entry in model_capabilities.json."""
    with _write_lock:
        data = _load_full_file()
        if "models" not in data:
            data["models"] = {}
        data["models"][pattern] = capabilities
        _save_full_file(data)


def delete_model_capability(pattern: str) -> bool:
    """Deletes an entry. Returns True if it existed."""
    with _write_lock:
        data = _load_full_file()
        models = data.get("models", {})
        if pattern in models and not pattern.startswith("_"):
            del models[pattern]
            _save_full_file(data)
            return True
        return False


def is_uncensored(model_name: str) -> Optional[bool]:
    """User-declared capability, using the usual longest substring match."""
    return get_model_capabilities(model_name).get("uncensored")
