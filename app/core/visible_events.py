"""Visible events — what a bystander SEES, not what it hears.

Room reactions used to start only from speech (``dispatch_room_reactions``):
a character who undressed or began an intimate moment in front of others got
no reaction from anybody, and while the player's avatar held the floor not
even a narrated wardrobe line could reach a bystander. This module is the one
entry for such sights:

* ``notice(actor, text, involved=..., kind=...)`` — public (packages call it,
  docs/skill-core-api.md): ONE bystander who can see ``actor`` gets a
  reaction turn with ``text`` as the thing it just saw
  (``AgentLoop.dispatch_visible_event``). Not gated by the avatar's floor,
  because a sight is a new event, not a further hop of a conversation. At
  most one per room and ``kind`` within ``ROOM_COOLDOWN_SECONDS``.
* ``on_outfit_changed(name)`` — called by the inventory's worn-state funnel
  after every outfit change: when the character now shows MORE than the last
  time it was looked at (a new uncovered fragment, or wearing nothing where
  it wore something), that is a sight for ``notice``. The baseline lives in
  memory; after a restart the first exposure counts as new. A
  player-controlled character is skipped here: its wardrobe routes already
  announce every change with a guaranteed reaction (``announce_action``).

Never raises into a caller.
"""
import threading
from typing import Dict, FrozenSet, Sequence, Tuple

from app.core.log import get_logger
from app.core.timeutils import utc_now

logger = get_logger("visible_events")

#: One sight per room and kind within this many real seconds — taking off
#: three pieces in a row is one thing to react to, not three.
ROOM_COOLDOWN_SECONDS = 45.0

_lock = threading.Lock()
_last_event: Dict[Tuple[str, str], object] = {}
_seen_exposure: Dict[str, Tuple[bool, FrozenSet[str]]] = {}


def _place_key(actor: str) -> str:
    """The room the actor stands in (``loc/room``), or its own open-air spot."""
    from app.models.character import (get_character_current_location,
                                      get_character_current_room)
    location_id = get_character_current_location(actor) or ""
    if not location_id:
        return f"open:{actor}"
    return f"{location_id}/{get_character_current_room(actor) or ''}"


def notice(actor: str, text: str, *, involved: Sequence[str] = (),
           kind: str = "event") -> str:
    """Let one bystander react to something visible ``actor`` does.

    ``text`` is what the bystander sees, in English, as one sentence (it is
    shown to the reacting character as the moment's fact). ``involved`` are
    the people taking part (they are not bystanders). Returns the name of the
    character that was given the turn, or ``""`` (nobody could see it, the
    room is in its cooldown for this ``kind``, or anything failed).
    """
    actor = (actor or "").strip()
    text = (text or "").strip()
    if not actor or not text:
        return ""
    try:
        key = (_place_key(actor), kind or "event")
        now = utc_now()
        with _lock:
            last = _last_event.get(key)
            if last is not None and (now - last).total_seconds() < ROOM_COOLDOWN_SECONDS:
                logger.info("visible event %s of %s: room %s in cooldown",
                            key[1], actor, key[0])
                return ""
        from app.core.agent_loop import get_agent_loop
        chosen = get_agent_loop().dispatch_visible_event(
            actor=actor, text=text, involved=list(involved or ()))
        if chosen:
            with _lock:
                _last_event[key] = now
        return chosen
    except Exception as e:  # noqa: BLE001 — a reaction must never break the caller
        logger.debug("visible event of %s failed: %s", actor, e)
        return ""


def _exposure(character_name: str) -> Tuple[bool, FrozenSet[str], str]:
    """``(wears_nothing, uncovered fragments, summary phrase)`` right now."""
    from app.core.outfit_renderer import uncovered_state, uncovered_summary
    nothing, frags = uncovered_state(character_name)
    parts = frozenset(p.strip() for p in (frags or "").split(",") if p.strip())
    return bool(nothing), parts, uncovered_summary(character_name)


def exposure_grew(before: Tuple[bool, FrozenSet[str]],
                  after: Tuple[bool, FrozenSet[str]]) -> bool:
    """Whether ``after`` shows more than ``before``: wearing nothing where
    something was worn, or an uncovered fragment that was not uncovered."""
    return (after[0] and not before[0]) or bool(after[1] - before[1])


def on_outfit_changed(character_name: str) -> str:
    """The worn state of ``character_name`` changed: a bystander reacts when it
    now shows more than before. Returns the reacting character or ``""``."""
    if not character_name:
        return ""
    try:
        nothing, parts, summary = _exposure(character_name)
        with _lock:
            before = _seen_exposure.get(character_name, (False, frozenset()))
            _seen_exposure[character_name] = (nothing, parts)
        if not exposure_grew(before, (nothing, parts)) or not summary:
            return ""
        from app.models.account import is_player_controlled
        if is_player_controlled(character_name):
            return ""
        return notice(character_name,
                      f"{character_name} is now uncovered in front of you: {summary}.",
                      kind="exposure")
    except Exception as e:  # noqa: BLE001
        logger.debug("exposure check of %s failed: %s", character_name, e)
        return ""
