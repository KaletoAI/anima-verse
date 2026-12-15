"""The admin spectator's room transcript (spectator mode, 2026-12-15).

An admin who controls no character is a spectator: the native client reports
the room the camera is zoomed into (HUD field ``focusRoom``) and the HUD reads
that room's transcript here, read-only, in the ``/play/scene`` line format —
so the chat window, the speech bubbles and the voice queue work unchanged.

It is the OBJECTIVE view (``perception_store.get_room_utterances``): every
speech act of the room as spoken — whispers with their content, private lines
included (user ruling: "the spectator hears everything"). That is admin-only
by construction (``/play/spectate/scene`` in ``_ADMIN_EXACT`` plus
``require_admin``) and never feeds a prompt.
"""
from typing import Any, Dict, List

from app.core.perception import STORYTELLER_SPEAKER


def spectator_lines(location_id: str, room_id: str = "",
                    limit: int = 100) -> List[Dict[str, Any]]:
    """The room's speech acts as scene lines, oldest first.

    An empty ``room_id`` is the whole location. Every line is ``kind
    "in_room"`` (heard in the room) and carries the utterance's ``volume``,
    so a whisper shows as one. ``meta`` is the utterance meta plus the
    ``speaker`` and the ``addressees`` — the fields a perception row carries.
    QUIET lines (``meta.quiet``, a pose's narration) are left out like in
    ``/play/scene``; display-only notes stay (the chat shows them there too).
    The storyteller label is NOT localised here (see ``mark_narrator``).
    """
    from app.models import perception_store
    rows = perception_store.get_room_utterances(
        location_id, room_id or "", max(1, min(int(limit), 300)), include_private=True)
    out: List[Dict[str, Any]] = []
    for u in rows:
        umeta = u.get("meta") if isinstance(u.get("meta"), dict) else {}
        if umeta.get("quiet"):
            continue
        addressees = u.get("addressees") if isinstance(u.get("addressees"), list) else []
        meta = dict(umeta)
        meta["speaker"] = u.get("speaker") or ""
        if addressees:
            meta["addressees"] = addressees
        out.append({
            "id": int(u["id"]),
            "utterance_id": int(u["id"]),
            "ts": u.get("ts") or "",
            "game_ts": u.get("game_ts") or "",
            "kind": "in_room",
            "content": u.get("content") or "",
            "volume": u.get("volume") or "normal",
            "addressees": addressees,
            "meta": meta,
        })
    return out


def mark_narrator(lines: List[Dict[str, Any]], lang: str) -> None:
    """``meta.narrator`` on every storyteller line, then the localised label —
    the same order and rule as ``/play/scene`` (the mark is the speaker KIND,
    the label only a rendering)."""
    from app.core.i18n import t
    label = t("Storyteller", lang)
    for line in lines:
        meta = line.get("meta")
        if isinstance(meta, dict) and meta.get("speaker") == STORYTELLER_SPEAKER:
            meta["narrator"] = True
            meta["speaker"] = label


def room_context(location_id: str, room_id: str = "") -> Dict[str, Any]:
    """Location and room names plus who stands there (``characters_in_room``;
    the whole location for an empty ``room_id``). ``None``-free: an unknown
    location raises ``LookupError``."""
    from app.core.room_entry import characters_in_room
    from app.models.world import get_location_by_id
    loc = get_location_by_id(location_id) if location_id else None
    if not loc:
        raise LookupError(location_id)
    room_name = ""
    if room_id:
        for r in loc.get("rooms") or []:
            if r.get("id") == room_id or r.get("name") == room_id:
                room_name = r.get("name") or ""
                break
    return {
        "location_id": location_id,
        "location_name": loc.get("name") or "",
        "room_id": room_id or "",
        "room_name": room_name,
        "present": characters_in_room(location_id, room_id or ""),
    }
