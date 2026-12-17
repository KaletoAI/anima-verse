"""Narrator line and player toast formatting for item consumption."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.core.i18n import localized, t


def consumption_line(actor: str, item: Dict[str, Any],
                     condition_id: Optional[str], lang: str) -> str:
    """Room-visible storyteller sentence when ``actor`` consumes ``item``.

    Internal stat numbers stay out of narration; an applied condition is
    appended when present.
    """
    item_obj = item or {}
    item_name = (localized(item_obj, "name", lang)
                 or item_obj.get("name")
                 or item_obj.get("id")
                 or item_obj.get("item_id")
                 or "")
    line = t("{actor} consumes {item}.", lang).format(
        actor=actor, item=item_name)
    if condition_id:
        cond = str(condition_id).replace("_", " ")
        line += " " + t("Effect: {condition}.", lang).format(condition=cond)
    return line


def effect_summary(result: Dict[str, Any], item_name: str, lang: str) -> str:
    """Player-facing toast message summarising the effects of a consumed item."""
    msg = t("{item} used.", lang).format(item=item_name)
    res = result or {}
    changes = res.get("changes") or {}
    if isinstance(changes, dict) and changes:
        chunks: List[str] = []
        for stat, info in changes.items():
            if isinstance(info, dict):
                delta = info.get("new", 0) - info.get("old", 0)
                if delta:
                    sign = "+" if delta > 0 else ""
                    chunks.append(f"{stat} {sign}{delta}")
        if chunks:
            msg += " " + ", ".join(chunks) + "."
    cond = res.get("condition_applied")
    if cond:
        msg += " " + t("Effect: {condition}.", lang).format(
            condition=str(cond).replace("_", " "))
    return msg
