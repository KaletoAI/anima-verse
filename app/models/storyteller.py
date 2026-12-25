"""Storyteller configuration per world.

Configures the storyteller pipeline (act engine): which skills may fire,
which chat mode the agent runs in (rp_first / single / no_tools), which
LLM task is routed.

Storage: ``storage/<world>/storyteller.json`` — single JSON object,
filled with defaults on first read.

The offerable skill list is DYNAMIC — every loaded skill can be toggled
for the storyteller (no hardcoded skill ids here, R1). Defaults keep the
whitelist deliberately small: the storyteller is a GM tool, not a full
chat partner — only a "world action" verb that declares it starts enabled, and
communication/movement verbs stay off (the avatar moves via UI, dialogue
runs through regular chat sessions)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict

from app.core.log import get_logger
from app.core.paths import get_storage_dir

logger = get_logger("storyteller")


def _loaded_skills() -> list:
    """The currently loaded skills, by id, each id once — the storyteller whitelist offers exactly the world's
    skills (packages included) instead of a hardcoded list."""
    try:
        from app.core.dependencies import get_skill_manager
        by_id: Dict[str, Any] = {}
        for skill in get_skill_manager().skills:
            if getattr(skill, "SKILL_ID", ""):
                by_id.setdefault(skill.SKILL_ID, skill)
        return [by_id[key] for key in sorted(by_id)]
    except Exception as e:
        logger.debug("storyteller: skill enumeration failed: %s", e)
        return []


_DEFAULTS: Dict[str, Any] = {
    "chat_mode": "rp_first",
    "llm_task": "storyteller",
}

_VALID_MODES = {"rp_first", "single", "no_tools"}


def _path() -> Path:
    sd = get_storage_dir()
    sd.mkdir(parents=True, exist_ok=True)
    return sd / "storyteller.json"


def _normalize(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Merge with the defaults and validate."""
    out: Dict[str, Any] = {
        "chat_mode": _DEFAULTS["chat_mode"],
        "llm_task": _DEFAULTS["llm_task"],
        # Only a verb that says so itself (``BaseSkill.STORYTELLER``) starts enabled.
        "enabled_skills": {s.SKILL_ID: bool(s.STORYTELLER.get("enabled")) for s in _loaded_skills()},
    }
    if not isinstance(cfg, dict):
        return out

    mode = str(cfg.get("chat_mode") or "").strip().lower()
    if mode in _VALID_MODES:
        out["chat_mode"] = mode

    task = str(cfg.get("llm_task") or "").strip()
    if task:
        out["llm_task"] = task

    skills = cfg.get("enabled_skills") or {}
    if isinstance(skills, dict):
        for k in out["enabled_skills"]:
            if k in skills:
                out["enabled_skills"][k] = bool(skills[k])
    return out


def get_storyteller_config() -> Dict[str, Any]:
    """The storyteller config of the current world. Missing fields are
    filled with the defaults, so callers need no null checks."""
    p = _path()
    if not p.exists():
        return _normalize({})
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return _normalize(data if isinstance(data, dict) else {})
    except Exception as e:
        logger.warning("storyteller load failed: %s", e)
        return _normalize({})


def save_storyteller_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Store the storyteller config of the current world, reduced to known
    fields and normalised to valid modes and skills."""
    cleaned = _normalize(cfg or {})
    p = _path()
    p.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return cleaned


def list_skills() -> list:
    """Every offerable skill in stable order, with its own words for the UI: ``[{id, label, hint}]``."""
    return [{"id": s.SKILL_ID,
             "label": s.LABEL or re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", s.name),
             "hint": str(s.STORYTELLER.get("hint") or "")} for s in _loaded_skills()]
