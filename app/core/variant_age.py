"""The strict adult-age check of world variants.

A follow-up world never holds a character that is not unambiguously an adult. An age counts only when it is a number, or
a text that is nothing but one number, and at least ``ADULT_YEARS``. Everything else is a refusal: "16-17", "18+",
"ca. 20", no age, a profile that cannot be read. There is no switch and no parameter that relaxes it. (The reader of
``body_shape`` is lenient on purpose, it takes "ca. 20" as 20 — never use it here.)

Spec: ``docs/superpowers/specs/2026-12-23-world-variants-design.md``.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, Optional, Set, Tuple

from app.core.log import get_logger

logger = get_logger("variant_age")

#: (name, reason) already logged: the build export asks once a minute.
_told: Set[Tuple[str, str]] = set()

ADULT_YEARS = 18

NO_AGE = "no age"
NOT_PLAIN = "age is not a plain number"
UNDER_AGE = "under 18"
#: Only from ``refusal_of``: there is no sound profile to ask for an age.
UNREADABLE = "profile not readable"


def years_of(raw: Any) -> Optional[float]:
    """The age as a finite number, None for everything that is not unambiguously one."""
    if isinstance(raw, str):
        text = raw.strip()
        if not re.fullmatch(r"\d+(\.\d+)?", text, re.ASCII):
            return None
        years = float(text)
        whole = text.split(".")[0].lstrip("0") or "0"
        if math.isfinite(years) and int(whole) < years == math.floor(years):    # 17.999… with more digits than a float has
            years = math.nextafter(years, 0.0)
    elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
        try:
            years = float(raw)
        except OverflowError:
            return None
    else:
        return None
    return years if math.isfinite(years) else None


def refusal(profile: Dict[str, Any]) -> str:
    """Why the character of this profile is not accepted as an adult, "" when it is.

    A body's profile must carry its leader's age, as ``get_character_profile`` delivers it; by name ask ``refusal_of``.
    """
    raw = profile.get("age") if isinstance(profile, dict) else None
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return NO_AGE
    years = years_of(raw)
    if years is None:
        return NOT_PLAIN
    return "" if years >= ADULT_YEARS else UNDER_AGE


def own_refusal(stored: Dict[str, Any]) -> str:
    """Why the age that the STORED profile of a linked body states is refused, "" when it states none or an accepted one.
    (``get_character_profile`` shows the leader's age instead, so ask with the row itself.)"""
    reason = refusal(stored)
    return "" if reason == NO_AGE else reason


def refusal_of(name: str) -> str:
    """``refusal`` of a stored character; a linked body without an age of its own answers for its leader.

    A body whose own row states an age that is refused is refused, whatever its leader's age is (``own_refusal``).
    Read strictly and from the leader's own row: a missing character or leader, an unreadable profile and a leader that
    is itself linked (chains do not exist, so the data is damaged) are refused, never raised.
    """
    from app.core.db import get_connection
    from app.models.character import get_character_profile
    try:
        profile = get_character_profile(name, strict=True)
        leader = str(profile.get("linked_to") or "").strip()
        if leader:
            row = get_connection().execute("SELECT profile_json FROM characters WHERE name=?", (name,)).fetchone()
            own = own_refusal(json.loads(row[0] or "{}"))
            if own:
                return own
            profile = get_character_profile(leader, strict=True)
            if profile.get("linked_to"):
                raise ValueError(f"the leader {leader} is itself linked")
    except Exception as e:  # noqa: BLE001 — in doubt the answer is a refusal
        if (name, str(e)) not in _told:
            _told.add((name, str(e)))
            logger.warning("Age of %r cannot be checked, refused: %s", name, e)
        return UNREADABLE
    return refusal(profile)
