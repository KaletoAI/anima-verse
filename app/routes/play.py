"""Player routes under ``/play`` (plan-room-conversation phase 2).

Deliberately separate from the Game Admin: the player API is in-world and
user-gated (not admin). It serves the *perceived* current room scene of the
active avatar to the native client; ``GET /play`` itself is a plain hint page
pointing browsers to the native client (the browser 3D scene was deleted in
plan E3).
"""
import json
import math
import threading
import time
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Set

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, StrictStr

from app.core import relief as _relief
from app.core import users
from app.core.auth_dependency import get_current_user, require_admin
from app.core.body_slots import DEFAULT_PIECE_SLOT_LABELS
from app.core.log import get_logger
from app.core.perception import STORYTELLER_SPEAKER

logger = get_logger("play")

def _spectator_lens(user: Dict[str, Any]) -> str:
    """The released character whose knowledge a spectator's map shows: the
    user's default character, if the user may still play it."""
    settings = user.get("settings") or {}
    name = (settings.get("default_character") or "").strip()
    allowed = user.get("allowed_characters") or []
    return name if name and (user.get("role") == "admin" or name in allowed) else ""


def _viewer(user: Dict[str, Any], avatar: str) -> Tuple[str, bool, bool]:
    """How ``user`` looks at the world: ``(lens, unfogged, overseer)``.

    * with an avatar: its own knowledge, fogged (an admin may still lift the
      fog with ``?all=1`` — the caller decides that part);
    * an ADMIN without an avatar is the spectator (user ruling 2026-12-15):
      no lens, no fog, and an overseer of every motion order
      (``motion_orders.for_observer``);
    * a player without an avatar who released one sees through the released
      character's knowledge (``_spectator_lens``), fogged, no overseer.
    """
    if avatar:
        return avatar, False, False
    if user.get("role") == users.ROLE_ADMIN:
        return "", True, True
    released = bool((user.get("settings") or {}).get("avatar_released"))
    return (_spectator_lens(user) if released else ""), False, False


def _avatar_write_guard(request: Request):
    """World inspection stays available; character mutations require control."""
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path not in {
        "/play/bench-result", "/play/scene-preview", "/play/scene/readouts",
    }:
        _require_avatar()


router = APIRouter(dependencies=[Depends(_avatar_write_guard)])


def _expr_version(name: str) -> str:
    """Version of requested expression identity and the actually served bytes.

    Polled (``/play/scene``, ``/play/self``, ``/play/others``), so the mood is
    resolved WITHOUT waiting on embeddings (``wait=False``): with cold alias
    embeddings an unknown mood versions the set's default member, and the
    version moves to the real member once the background resolution is done
    (nothing here caches beyond one request)."""
    import hashlib
    from app.core.expression_regen import expression_snapshot, expression_status
    from app.models.character import get_character_current_feeling
    try:
        request = expression_snapshot(name, get_character_current_feeling(name) or "",
                                      wait=False)
        status = expression_status(request)
        return hashlib.sha256(f"{request.stem}:{status['content_version']}:{status['fallback_version']}".encode()).hexdigest()[:16]
    except (ValueError, OSError):
        return ""


def _renderable_speakers(scene: List[Dict[str, Any]]) -> List[str]:
    """The speakers of ``scene`` that HAVE a face to show, deduplicated, in
    order of first appearance.

    ``meta.speaker`` is always set — ``perception.record_utterance`` is the
    only write path. Three kinds of line have no portrait: narrator prose,
    display-only meta lines (relationship notes) and event verdicts — and all
    three are written with the canonical ``STORYTELLER_SPEAKER``, so one
    comparison drops all three.

    Compared against the CANONICAL constant on purpose: ``play_scene``
    localises the storyteller label further down for display, and a localised
    string must never decide who is renderable (it would let every narrator
    line through in German, and in every other language too).
    """
    out: List[str] = []
    seen: set = set()
    for line in scene or []:
        meta = line.get("meta")
        if not isinstance(meta, dict):
            continue
        name = (meta.get("speaker") or "").strip()
        if not name or name == STORYTELLER_SPEAKER or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def _bg_version(location_id: str, room: str) -> str:
    """Cache-buster token for the background image: it changes when an event
    image becomes active / finishes generating (or the regular background file
    changes)."""
    import hashlib
    import os
    p = None
    try:
        from app.core.event_images import get_effective_background_event
        p = get_effective_background_event(location_id)
    except Exception:
        p = None
    if not p or not p.exists():
        try:
            from app.models.world import get_background_path
            p = get_background_path(location_id, room=room, stable=True)
        except Exception:
            p = None
    if p and p.exists():
        return hashlib.md5(f"{p}:{int(os.path.getmtime(p))}".encode("utf-8")).hexdigest()[:10]
    return ""


def _bg_id(location_id: str, room: str) -> str:
    """File name (``bg_id``) of the currently chosen background image — an
    event image wins, otherwise the regular selection. The HUD scene tile
    pins the ``<img>`` with it (``/background?file=<bg_id>``) to show ONE image
    steadily between polls, without a random pick per request. Time of day
    comes from the GAME calendar inside :func:`get_background_path`, consistent with
    :func:`_bg_version`."""
    try:
        from app.core.event_images import get_effective_background_event
        p = get_effective_background_event(location_id)
        if p and p.exists():
            return p.name
    except Exception:
        pass
    try:
        from app.models.world import get_background_path
        p = get_background_path(location_id, room=room, stable=True)
        if p and p.exists():
            return p.name
    except Exception:
        pass
    return ""


_PLAY_HINT = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Anima Verse</title>
<style>
body { font-family: system-ui, sans-serif; max-width: 40em; margin: 4em auto; padding: 0 1em; line-height: 1.5; }
</style>
</head>
<body>
<h1>Anima Verse</h1>
<p>Anima Verse runs in the native client. Start the native client and log in there with your account
to play.</p>
<p>The browser 3D view has been retired. World administration stays in the browser:
<a href="/game-admin">Game-Admin</a>.</p>
</body>
</html>
"""


@router.get("/play", include_in_schema=False)
def play_page():
    # A plain hint page, served without auth (it contains no secrets): the native client is the
    # only player client, so a browser that lands here (the / redirect, a login redirect of a
    # player route) learns where to play. All data routes remain gated.
    # no-cache: a browser that cached the old 3D shell revalidates and gets this page.
    return HTMLResponse(_PLAY_HINT, headers={"Cache-Control": "no-cache"})


def _player_capabilities(avatar: str) -> list:
    """Skill IDs available to the avatar — per-character enablement plus the
    manager's role filters (party follower etc.). The player UI gates its
    skill-bound surfaces (panels, buttons) on this list, so removing a skill
    package degrades the UI automatically. Generic: only IDs from the skill
    manager, no skill names in this code (F8, plan-skill-plugin-architecture.md)."""
    try:
        from app.core.dependencies import get_skill_manager
        sm = get_skill_manager()
        skills = sm._get_agent_skills(avatar, check_limits=False, apply_gate=False)
        return sorted({getattr(s, "SKILL_ID", "") for s in skills} - {""})
    except Exception as e:
        logger.debug("player capabilities failed for %s: %s", avatar, e)
        return []


def _player_skill_payload(avatar: str) -> dict:
    """Keep capabilities visible and describe transient blocks and costs."""
    from app.core.dependencies import get_skill_manager
    from app.core.skill_gate import blocked_skills, costs
    capabilities = _player_capabilities(avatar)
    return {"capabilities": capabilities,
            "capability_actions": {skill.PLAYER_ACTION: skill.SKILL_ID
                for skill in get_skill_manager().skills
                if getattr(skill, "PLAYER_ACTION", "")},
            "capability_blocks": blocked_skills(avatar, capabilities),
            "capability_costs": {sid: costs(sid) for sid in capabilities if costs(sid)}}


def _player_action_gate(avatar: str, action: str):
    """Resolve the route's skill through its package declaration, then check
    only rule blocks and cost shortfalls. Whether the route is available at
    all stays the route's own business (party follower, capability panels):
    without a declaring package nothing is gated or charged."""
    from app.core.dependencies import get_skill_manager
    from app.core.skill_gate import blocked_reason
    sm = get_skill_manager()
    skill = next((skill for skill in sm.skills
                  if getattr(skill, "PLAYER_ACTION", "") == action), None)
    if skill is None:
        return None
    reason = blocked_reason(avatar, skill.SKILL_ID)
    if reason:
        # Same 403 shape as the route's other refusals: the client reads
        # detail.message.
        raise HTTPException(status_code=403, detail={
            "reason": "skill_blocked", "message": reason})
    return skill


@router.get("/play/scene")
def play_scene(user=Depends(get_current_user), limit: int = 100):
    """The avatar's PERCEIVED room scene plus its movement context (rooms,
    who is around).

    ``speaker_expr_versions`` maps every renderable SPEAKER of the returned
    ``scene[]`` to its expression cache-buster (``{name: version}``, storyteller
    lines excluded — see :func:`_renderable_speakers`). It exists because the
    two older fields only cover the present: ``present_detail[].expr_version``
    and ``avatar_expr_version``. A speaker who has left the room since is still
    in the history, and without a version its portrait would be served
    unversioned — the expression route caches a hit for an hour
    (``Cache-Control: public, max-age=3600``). Every version is computed once
    per NAME per request, whichever of the three fields needs it.

    ``scene[].meta.narrator`` is ``True`` on every storyteller line and on no
    other one — narration, movement traces, direct actions, display-only
    relationship notes and event verdicts alike. It is the SPEAKER KIND, and
    it is the only field that says so: ``kind`` is hearing range, and
    ``meta.display_only`` / ``meta.event_verdict`` cover two of those kinds at
    best. It is written next to ``meta.speaker``, which is a LOCALIZED display
    label (``t("Storyteller", lang)``) and in an English world is the canonical
    value itself — so a client that recognises the narrator by the name reads
    a rendering and gets it wrong in at least one language. The HUD chat column
    needs the mark because the narrator has a picture slot of its own, drawn as
    a silhouette: it has no portrait, which is exactly why it is absent from
    ``speaker_expr_versions`` and cannot be told from a speaker the server
    simply failed to version.

    A PLAIN ``def`` on purpose: nothing here is awaited — it is perception
    reads, character profiles and the journey block, all synchronous SQLite —
    and FastAPI runs a plain handler in the threadpool. As a coroutine it held
    the event loop for the whole build, and this route is POLLED, so the
    watchdog saw it as a recurring stall (2026-08-23).
    """
    from app.core.perception import addressable_for
    from app.models import perception_store
    from app.models.account import get_active_character
    from app.models.character import (get_character_current_location,
                                       get_character_current_room)
    from app.models.world import get_location_by_id

    empty = {"avatar": "", "location_id": "", "location_name": "",
             "room_id": "", "room_name": "", "present": [], "present_detail": [],
             "present_badges": {},
             "scene": [], "rooms": [], "travel": None,
             "speaker_expr_versions": {},
             "avatar_expr_version": "", "bg_version": "",
             "bg_id": "", "capabilities": []}
    avatar = (get_active_character() or "").strip()
    if not avatar:
        return empty

    loc = get_character_current_location(avatar) or ""
    room = get_character_current_room(avatar) or ""
    # THE one addressability rule, and nothing else: the room when the avatar
    # is inside a location, PLUS everybody within the hearing radius out in the
    # open (E6). It never contains the asker itself, so it needs no filter of
    # its own.
    #
    # This list is not decoration — the player UI builds the ADDRESSEE CHIPS
    # from it and clips the selection to it, so anybody missing here cannot be
    # spoken to at all. A room-only answer therefore made the mixed case
    # unreachable: the avatar in the taproom could hear the NPC standing at the
    # gate (``record_utterance`` has always crossed that wall), ``play_say``
    # would have accepted it as an addressee, and ``/play/others`` listed it —
    # but no chip ever offered it. One roster for all three
    # (``perception.addressable_for``), never a second presence rule here.
    present = addressable_for(avatar)
    # Quiet lines (a pose's start/switch/end narration a package marks,
    # ``pose_scene.quiet``) stay in what the characters perceive, not here.
    scene = perception_store.get_character_room_stream(
        avatar, loc, room, limit, include_meta_lines=True, include_quiet=False)

    # Portraits of the present for the environment window
    from app.models.character import get_character_profile_image

    def _portrait(name: str) -> str:
        img = get_character_profile_image(name) or ""
        return f"/characters/{name}/images/{img}" if img else ""

    _expr_seen: Dict[str, str] = {}

    def _expr_v(name: str) -> str:
        """``_expr_version`` memoised for THIS request. It is a pure function
        of the character's state, but not a cheap one (profile, pose, equipped
        items, mtime of the cached variant), and the same name shows up in up
        to three payload fields — present, speaker, avatar."""
        version = _expr_seen.get(name)
        if version is None:
            version = _expr_seen[name] = _expr_version(name)
        return version

    # The FIGURES of the environment window — who stands IN this room, not
    # who is within earshot. Inside a location the earshot half of
    # ``present`` (somebody passing outside the walls) stays addressable but
    # is no figure in the room: drawn there, a stranger walking by the house
    # "appeared" in a locked bedroom. Out in the open there is no room and
    # the circle IS the scene, so the whole list stays. Same room rule as the
    # scene render and the figure placements (``characters_in_room``).
    if loc:
        from app.core.room_entry import characters_in_room
        _in_room = set(characters_in_room(loc, room))
        figures = [c for c in present if c in _in_room]
    else:
        figures = list(present)
    present_detail = [{"name": c, "avatar_url": _portrait(c),
                       "expr_version": _expr_v(c)} for c in figures]
    # Every speaker of the returned history, not just the present (see the
    # docstring). Computed BEFORE the storyteller label is localised below —
    # the selection reads the canonical speaker value.
    speaker_expr_versions = {name: _expr_v(name)
                             for name in _renderable_speakers(scene)}

    # Movement context: the rooms of the location + the current room's name
    loc_obj = get_location_by_id(loc) if loc else None
    location_name = (loc_obj.get("name", "") if loc_obj else "")
    from app.core.worldmap_payload import build_avatar_rooms
    from app.models.character import get_character_language
    lang = get_character_language(avatar) or "de"
    # Icons behind each present name (address chips) — packages contribute
    # them (``name_badges``); a name without any is absent from the map.
    from app.core.name_badges import badges_map
    present_badges = badges_map(present, lang=lang)
    # Each room carries its lock state FOR THIS AVATAR (enterable + reason) —
    # the same check /play/enter-room refuses with, so the UI never offers a
    # room the route would turn away (plan-betreten-und-tueren.md § 5 C).
    rooms_out = build_avatar_rooms(avatar, loc_obj, lang)
    room_name = ""
    for r in rooms_out:
        if room and (r["id"] == room or r["name"] == room):
            room_name = r["name"]

    # C2a: follow suggestions — recently active conversation partners that have
    # just left the room (same location, other room). The avatar follows with
    # one click (/play/enter-room), so a room change does not break off the
    # conversation.
    follow_suggestions = []
    try:
        from datetime import timedelta
        from app.core.timeutils import parse_iso, utc_now as _utc_now
        cutoff = _utc_now() - timedelta(minutes=5)
        present_set = set(present)
        _seen: set = set()
        for ln in (scene or [])[-15:]:
            sp = ((ln.get("meta") or {}).get("speaker") or "").strip()
            if not sp or sp == avatar or sp == STORYTELLER_SPEAKER or sp in present_set or sp in _seen:
                continue
            try:
                if parse_iso(ln.get("ts") or "") < cutoff:
                    continue
            except Exception:
                pass
            c_loc = get_character_current_location(sp) or ""
            c_room = get_character_current_room(sp) or ""
            if c_loc == loc and c_room and c_room != room:
                _seen.add(sp)
                rn = next((r["name"] for r in rooms_out if r["id"] == c_room), c_room)
                follow_suggestions.append({"character": sp, "room_id": c_room, "room_name": rn})
    except Exception as _fe:
        logger.debug("follow_suggestions failed: %s", _fe)

    # Party state (hide the compass for a follower) + the invitations pending
    # for the avatar (a yes/no question in the chat window) + the ones the
    # avatar put to others and nobody answered yet (the action drawer's
    # "Waiting for {name}…" with its "Take back").
    party = _party_block(avatar)
    try:
        from app.core.party_engine import get_pending_invites_for
        party_invites = [{key: i[key] for key in
                          ("invite_id", "inviter", "intent_id", "destination_label", "after_arrival_label", "participants")
                          if key in i} for i in get_pending_invites_for(avatar)]
    except Exception:
        party_invites = []
    try:
        from app.core.party_engine import get_pending_invites_from
        party_invites_sent = [{key: i[key] for key in ("invite_id", "invitee", "created_at")}
                              for i in get_pending_invites_from(avatar)]
    except Exception:
        party_invites_sent = []

    # Pair interactions: the questions waiting for the avatar, the one it is
    # waiting on itself, its latest answer, and its approaching or running pair.
    try:
        from app.core import interaction_engine as _IE
        from app.core.pose_catalog import pose_label
        interaction_invites = [
            {"invite_id": i["invite_id"], "inviter": i["inviter"],
             "pose_key": i["pose_key"], "pose_label": pose_label(i["pose_key"], lang)}
            for i in _IE.pending_invites_for(avatar)]
        _out = _IE.outgoing_invite_of(avatar)
        interaction_pending = ({"invite_id": _out["invite_id"],
                                "invitee": _out["invitee"],
                                "pose_key": _out["pose_key"],
                                "pose_label": pose_label(_out["pose_key"], lang)} if _out else None)
        _answer = _IE.last_answer_of(avatar) if interaction_pending is None else None
        if _answer:
            # The reason is the server's English sentence (an approach's own
            # end — plan E5 — among them); the HUD shows it as it comes.
            from app.core.i18n import t as _tr
            _answer = {**_answer, "reason": _tr(str(_answer.get("reason") or ""), lang)}
        interaction_answered = ({**_answer, "pose_label": pose_label(
            _answer["pose_key"], lang)} if _answer else None)
        # Agreed, not started yet: ``walker_of`` is walking over (its pair
        # order in status approaching, plan E5).
        _app = _IE.approach_of(avatar)
        interaction_approaching = (
            {"invite_id": _app["invite_id"], "pose_key": _app["pose_key"],
             "pose_label": pose_label(_app["pose_key"], lang),
             "partner": (_app["inviter"] if _app["invitee"] == avatar
                         else _app["invitee"]),
             "walking": _IE.walker_of(_app) == avatar} if _app else None)
        _run = _IE.get_interaction(avatar)
        interaction = ({"members": _IE.members_of(_run), "pose_key": _run["pose_key"],
                        "pose_label": pose_label(_run["pose_key"], lang)}
                       if _run else None)
        if interaction is not None:
            # A FREE pair is its own scene (pose_scene): its id for hold/alt,
            # the gauges a package fills and the avatar's alt halves. A pair a
            # furniture run owns shows those on its run row instead.
            from app.core import pose_scene as _scene
            _free = _run.get("execution_kind") != "prop_action"
            interaction["scene_id"] = _run["id"] if _free else ""
            interaction["meters"] = _scene.meters(_run["id"], avatar) if _free else []
            interaction["alt"] = _IE.alt_choices(avatar) if _free else None
        # Who of the present is in a pair WITHOUT the avatar: the action
        # drawer greys their free pair poses (the Others card's "busy").
        present_busy = []
        for _c in present:
            _their = _IE.get_interaction(_c) if _c != avatar else None
            if _their and avatar not in _IE.members_of(_their).values():
                present_busy.append(_c)
    except Exception as _ie:
        logger.debug("interaction block failed: %s", _ie)
        interaction_invites, interaction_pending = [], None
        interaction_answered = None
        interaction_approaching, interaction = None, None
        present_busy = []

    # MARK the storyteller lines, then localise their label — in that order,
    # and the mark UNCONDITIONALLY.
    #
    # ``meta.narrator`` is the speaker KIND; ``meta.speaker`` is a display
    # string. Hanging the mark off the rewrite would mean no line is ever
    # marked in a world that speaks English, because there the translation IS
    # the canonical value and nothing needs rewriting — the same reason a
    # client must never recognise the narrator by its name.
    #
    # The stored value stays the canonical STORYTELLER_SPEAKER; only the
    # display shows the translated name. SceneView renders meta.speaker.
    try:
        from app.core.i18n import t as _t
        _st_label = _t("Storyteller", lang)
        for _ln in scene:
            _m = _ln.get("meta")
            if not isinstance(_m, dict) or _m.get("speaker") != STORYTELLER_SPEAKER:
                continue
            _m["narrator"] = True
            _m["speaker"] = _st_label
    except Exception as _le:
        logger.debug("storyteller label localisation failed: %s", _le)

    # ``meta.llm_usage`` (token usage + prompt-cache hits of the call that
    # produced an NPC line) is a diagnostic for whoever tunes the prompts, not
    # part of the world: only an admin gets it, everyone else never sees it.
    if not (isinstance(user, dict) and user.get("role") == users.ROLE_ADMIN):
        for _ln in scene:
            _m = _ln.get("meta")
            if isinstance(_m, dict):
                _m.pop("llm_usage", None)

    return {
        "avatar": avatar,
        "location_id": loc, "location_name": location_name,
        "room_id": room, "room_name": room_name,
        "present": present, "present_detail": present_detail, "scene": scene,
        "present_badges": present_badges,
        "follow_suggestions": follow_suggestions,
        "party": party, "party_invites": party_invites,
        "party_invites_sent": party_invites_sent,
        "interaction_invites": interaction_invites,
        "interaction_pending": interaction_pending,
        "interaction_answered": interaction_answered,
        "interaction_approaching": interaction_approaching,
        "interaction": interaction,
        "present_busy": present_busy,
        "speaker_expr_versions": speaker_expr_versions,
        "avatar_expr_version": _expr_v(avatar),
        "bg_version": _bg_version(loc, room) if loc else "",
        "bg_id": _bg_id(loc, room) if loc else "",
        "rooms": rooms_out,
        # The avatar's own journey — the travel panel's poll channel (it is
        # already polling this route for the room chips). Null while standing
        # still. The worldmap payload carries the same journey for EVERY
        # character, in metres, for the map to draw (E3 Task 6).
        "travel": _travel_block(avatar, lang),
        **_player_skill_payload(avatar),
    }


@router.get("/play/spectate/scene")
def play_spectate_scene(location_id: str, room_id: str = "", limit: int = 100,
                        lang: str = "", user=Depends(require_admin)):
    """The admin spectator's room transcript (spectator mode, 2026-12-15).

    An admin who controls no character listens to the room the camera is
    zoomed into (the native client's ``focusRoom``); an empty ``room_id`` is
    the whole location. The payload has the ``/play/scene`` shape with an
    empty ``avatar`` (lines: ``spectate_ops.spectator_lines`` — the objective
    view, whispers and private lines included), so the HUD's chat column,
    bubbles and voice queue read it unchanged.

    Admin-only twice (``_ADMIN_EXACT`` + ``require_admin``); 409 ``has_avatar``
    while the admin plays a character — listening in is the spectator's view,
    not a side channel of a playing admin. A GET on purpose: every write under
    ``/play`` needs an avatar (``_avatar_write_guard``).

    Each read also binds the admin's push connections to this location
    (``sync_topics.watch_user``), so a new line there sends ``scene`` to them.

    A PLAIN ``def`` like ``/play/scene``: synchronous SQLite reads, polled.
    """
    from app.core import spectate_ops, sync_topics
    from app.models.account import get_active_character
    from app.models.character import get_character_profile_image
    if (get_active_character() or "").strip():
        raise HTTPException(status_code=409, detail="has_avatar")
    location_id = (location_id or "").strip()
    room_id = (room_id or "").strip()
    try:
        ctx = spectate_ops.room_context(location_id, room_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="unknown location")
    sync_topics.watch_user(str(user.get("id") or ""), location_id)
    scene = spectate_ops.spectator_lines(location_id, room_id, limit)
    # Versions from the CANONICAL speaker names — before the label is localised.
    speaker_expr_versions = {name: _expr_version(name)
                             for name in _renderable_speakers(scene)}
    spectate_ops.mark_narrator(scene, (lang or "").strip() or "en")

    def _portrait(name: str) -> str:
        img = get_character_profile_image(name) or ""
        return f"/characters/{name}/images/{img}" if img else ""

    present = ctx["present"]
    present_detail = [{"name": c, "avatar_url": _portrait(c),
                       "expr_version": speaker_expr_versions.get(c) or _expr_version(c)}
                      for c in present]
    return {
        "avatar": "", "spectating": True,
        "location_id": ctx["location_id"], "location_name": ctx["location_name"],
        "room_id": ctx["room_id"], "room_name": ctx["room_name"],
        "present": present, "present_detail": present_detail,
        "present_badges": {}, "scene": scene, "rooms": [], "travel": None,
        "speaker_expr_versions": speaker_expr_versions,
        "avatar_expr_version": "", "bg_version": "", "bg_id": "",
        "capabilities": [],
    }


@router.post("/play/enter-room")
async def play_enter_room(request: Request, user=Depends(get_current_user)):
    """Changes the room within the current location, subject to room-scoped
    block rules (the entry-room constraint only applies to leaving the
    location). Going onto the ground is an ordinary room change like any
    other and runs through the same check — a rule may lock the ground too.

    Body: ``{"room_id": <id>, "walked": <bool, optional>}``. ``walked: true``
    (the native client after walking through a door) writes the room only;
    without it the avatar also gets a free stand point in the room."""
    import asyncio

    body = await request.json()
    return await asyncio.to_thread(_play_enter_room_sync, user, body)


def _play_enter_room_sync(user, body: Any):
    """The blocking body of ``play_enter_room`` — runs in the threadpool."""
    from app.models.account import get_active_character
    from app.models.character import (get_character_current_location,
                                       get_character_language,
                                       clear_pose_intent,
                                       is_character_sleeping,
                                       save_character_current_room,
                                       set_is_sleeping)
    from app.models.world import GROUND_ROOM_ID, get_location_by_id
    # An empty room_id means "onto the location's ground" — and since the
    # ground is a room of its own it is addressed by its id from here on, so
    # exactly one path exists and the checks below apply to it as well.
    room_id = (str(body.get("room_id") or "").strip()
               if isinstance(body, dict) else "") or GROUND_ROOM_ID
    # ``walked: true`` = the client walked the figure through the door itself
    # (the native room hysteresis) and reports the point on its own. Any other
    # caller — the HUD's "Follow" button moves no figure — keeps the server
    # stand point inside the target room.
    walked = isinstance(body, dict) and body.get("walked") is True
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    # THE SAME LOCK THE POSITION REPORT TAKES (``_pos_lock``, namespace
    # ``avatar_state``): both routes write where this avatar is, and both run
    # in the threadpool since 2026-08-24. Without it a room change can land
    # between a report's read and its write — the report then re-derives the
    # room from its own older reading and the change is gone. Blocking here:
    # this is one deliberate room change, so it waits for a report that is
    # in the handler instead of being dropped.
    with _pos_lock(avatar):
        # A party follower cannot move on its own (not even between rooms) —
        # the leader drags it along. The UI hides the controls; this is the
        # hard backstop. Same sentence as the travel route's refusal,
        # translated the same way: one refusal, one wording.
        from app.core.i18n import t
        from app.core.party_engine import is_party_follower
        if is_party_follower(avatar):
            lang = get_character_language(avatar) or "de"
            raise HTTPException(status_code=403, detail={
                "reason": "party_follower",
                "message": t("You are part of a party and your leader takes "
                             "you along — you cannot move on your own.", lang)})
        loc = (get_character_current_location(avatar) or "").strip()
        loc_obj = get_location_by_id(loc) if loc else None
        valid = {(r.get("id") or "") for r in ((loc_obj.get("rooms") if loc_obj else None) or [])}
        if room_id not in valid:
            raise HTTPException(status_code=409, detail={
                "reason": "not_in_location",
                "location_id": loc,
            })
        # The second of the two gates (plan-betreten-und-tueren.md § 5 A): a
        # block rule may forbid a ROOM, not just a location. The location step
        # has checked this since it was written; the room change never did, so
        # every room rule was bypassed by walking.
        from app.models.rules import check_access
        ok_enter, enter_msg = check_access(avatar, loc, room_id=room_id)
        if not ok_enter:
            raise HTTPException(status_code=403, detail={
                "reason": "block_enter", "message": enter_msg})
        # NO SERVER STAND POINT for a WALKED change (plan E4, decision 5b): the
        # client walked the figure through the door and reports its point
        # itself (``room``); a stand point written here would be a moved
        # position without origin that a poll snaps the figure onto. A change
        # that moved no figure (HUD "Follow", ``walked`` absent) still gets
        # one — otherwise room and point would disagree. Party followers
        # dragged along always get theirs.
        save_character_current_room(avatar, room_id, stand=not walked)
        # Movement interrupts the running pose — otherwise the avatar keeps
        # "cooking" although they just changed rooms.
        clear_pose_intent(avatar)
        # Player-driven movement is the clearest wake signal there is: without
        # this, a sleeping avatar keeps "Sleeping" (flag + sleep expression)
        # after walking to another room. set_is_sleeping(False) also drops the
        # sleep pose/variant. Deliberately ONLY here (player-initiated move) —
        # model-level auto-wake would break offmap-sleep transfers and
        # rule-driven moves of sleeping characters.
        if is_character_sleeping(avatar):
            set_is_sleeping(avatar, False)
            logger.info("enter-room: %s woke up by moving to %s", avatar, room_id)
    return {"ok": True, "room_id": room_id}


def _travel_block(name: str, lang: str = "en"):
    """The character's running journey for the player UI, or None.

    Derived from the STORED journey and the motion clock (``journey_state`` is
    a pure function of it; the calendar arrival is ``journey_eta``'s
    projection) — nothing is recomputed, no route is walked here.

    ONE vocabulary with the worldmap block (§ A11): ``target_id``,
    ``eta_game``, ``eta_hhmm``, ``eta_label``, ``progress_m`` and ``total_m``
    mean the same thing in both payloads. ``eta_game`` is the CANONICAL world
    calendar stamp (``Y0002-D109T14:00:00``) — there is no world timezone any
    more, and no client parses it: ``eta_hhmm`` and ``eta_label`` are the
    ready-made display strings, produced here. ``target_name`` and ``arrived``
    are this block's extras: the single-avatar panel needs a ready-made label,
    the worldmap has ``movement_target_name`` and reports arrival by dropping
    the block.
    """
    try:
        from app.core.timeutils import motion_time
        from app.core.travel_engine import get_journey, journey_eta, journey_state
        from app.models.world import get_location_name
        j = get_journey(name)
        if not j:
            return None
        st = journey_state(j["waypoints"], j["started_at_s"], motion_time())
        target_id = j.get("target") or ""
        eta = journey_eta(st)
        target_name = get_location_name(target_id) or target_id
        return {
            "target_id": target_id,
            "target_name": target_name,
            "eta_game": eta.canonical(),
            "eta_hhmm": eta.time_hhmm(),
            "eta_label": eta.display_label(lang),
            "progress_m": st["progress_m"],
            "total_m": st["total_m"],
            "arrived": st["arrived"],
        }
    except Exception as e:  # noqa: BLE001
        logger.debug("travel block failed for %s: %s", name, e)
        return None


@router.post("/play/travel")
async def play_travel(request: Request, user=Depends(get_current_user)):
    """The avatar sets off for a named location (Seamless World, E3).

    Body: ``{"target_id": "<location-id>"}``. The avatar walks the same
    timed journey an NPC walks — the position is a pure function of the game
    clock and the travel ticker settles the arrival. Nothing moves here.

    The gate sequence is the one the SetLocation skill applies before it
    journeys (its twin: ``plugins/movement/skill_set_location.py``,
    "Leave-Check" → "Restrictions-Check" → "Rules-Engine"), copied rather
    than shared because the skill's gates sit in the middle of its name
    matching and its LLM-facing wording:

      1. a party FOLLOWER owns no movement at all (the hard backstop behind
         the panel's hint — the leader drags it along),
      2. ``rules.check_leave`` — may the avatar leave where it stands,
      3. ``accessible_when`` at the target — the condition the world map
         greys a place out with. A WALL, not a hint (backend-status-3d.md,
         commit bdd8598): no rule engine reads that field, so it is only ever
         as strong as the paths that ask for it, and there are FOUR of them —
         this route, ``POST /play/pos`` (a free walker crossing into a place),
         ``travel_engine._arrival_gate`` (the ticker's arrival, which is what
         makes it bite for NPCs and for conditions that flip while someone is
         on the road) and the SetLocation skill. All four read the same
         ``worldmap_payload.conditions_pass``.
         The SetLocation skill still does not ask before it sets off; the
         arrival gate refuses at the door (ledgered separately),
      4. ``danger_system.check_location_access`` — may it enter the target.
         The skill asks ``rules.check_access`` a second time right after;
         that is the very predicate the danger façade delegates to, so it is
         asked ONCE here.

    A rule refusal is a 403 with the rule's own sentence (like every other
    blocked move in the player UI). The engine's own reasons — the target is
    unknown, unplaced, or no walkable route exists — are ANSWERS, not
    errors: 200 with ``journey: null`` and the reason, which the UI words.
    The ticker's arrival gate stays the second net: rules can change while
    someone is on the road.
    """
    from app.core.i18n import t
    from app.core.travel_engine import start_journey
    from app.models.account import get_active_character
    from app.models.character import (get_character_language,
                                      is_character_sleeping, set_is_sleeping)
    from app.models.world import get_location_by_id

    body = await request.json()
    target_id = (str(body.get("target_id") or "").strip()
                 if isinstance(body, dict) else "")
    if not target_id:
        raise HTTPException(status_code=400, detail="target_id required")
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    # Every player-facing sentence below is translated into the avatar's
    # language — a rule's own message arrives localized from the rule engine,
    # the ones this route words itself go through t().
    lang = get_character_language(avatar) or "de"

    from app.core.party_engine import is_party_follower
    if is_party_follower(avatar):
        raise HTTPException(status_code=403, detail={
            "reason": "party_follower",
            "message": t("You are part of a party and your leader takes you "
                         "along — you cannot move on your own.", lang)})
    skill = _player_action_gate(avatar, "travel")

    target = get_location_by_id(target_id)
    if not target:
        # Reported like an unknown place, not as a 404: from inside the world
        # "there is no such place" and "you were never told about it" are the
        # same statement, and the UI has one sentence for both.
        return {"journey": None, "reason": "unknown_target"}

    from app.models.rules import check_followers_leave, check_leave
    leave_ok, leave_reason = check_leave(avatar, target_location_id=target_id)
    if leave_ok:
        # The party travels with the avatar — a follower held by a leave rule
        # holds the whole party.
        leave_ok, leave_reason = check_followers_leave(
            avatar, target_location_id=target_id)
    if not leave_ok:
        logger.info("Travel refused (leave rule): %s -> %s: %s",
                    avatar, target_id, leave_reason)
        raise HTTPException(status_code=403, detail={
            "reason": "block_leave", "message": leave_reason})

    # ``accessible_when`` — the same field the world map greys a place out
    # with, read by the same reader (``worldmap_payload.conditions_pass``). No rule
    # row backs it, so it is exactly as strong as the movement paths that ask:
    # this route, the free-walker gate in ``play_pos`` below, the ticker's
    # ``travel_engine._arrival_gate`` and the SetLocation skill. Four places,
    # one reader — a missing check in any of them makes the condition
    # decoration for that path.
    from app.core.worldmap_payload import conditions_pass
    if not conditions_pass(target.get("accessible_when") or [],
                           avatar, target_id):
        logger.info("Travel refused (accessible_when): %s -> %s",
                    avatar, target_id)
        raise HTTPException(status_code=403, detail={
            "reason": "not_accessible",
            "message": t("This place is not accessible to you.", lang)})

    from app.core.danger_system import check_location_access
    enter_ok, enter_reason = check_location_access(avatar, target)
    if not enter_ok:
        logger.info("Travel refused (access rule): %s -> %s: %s",
                    avatar, target_id, enter_reason)
        raise HTTPException(status_code=403, detail={
            "reason": "block_enter", "message": enter_reason})

    # The mechanics — OFF the event loop. Measured (E3 Task 5 report): a
    # straight run over open ground is cheap (100 m ≈ 13 ms, 1300 m ≈ 0.5 s),
    # but the A* pays for OBSTACLES, and buildings are obstacles: in a 1 km²
    # world with 30 placed locations the same call took 2.7 s (730 m) and
    # 7.0 s (1290 m). That is CPU work inside an async handler, so run
    # synchronously it would stall every other request of the server, not
    # just this one. No timeout: the thread finishes and writes its journey
    # either way, and a half-started journey is worse than a slow answer.
    import asyncio
    journey, reason = await asyncio.to_thread(start_journey, avatar, target_id)
    if journey is None:
        logger.info("No journey for avatar %s -> %s: %s",
                    avatar, target_id, reason)
        return {"journey": None, "reason": reason}

    # Setting off is player-driven movement, and that is the clearest wake
    # signal there is — the same rule ``/play/enter-room`` applies (a
    # sleeping avatar must not walk a road in its sleep).
    if is_character_sleeping(avatar):
        set_is_sleeping(avatar, False)
        logger.info("travel: %s woke up by setting off for %s",
                    avatar, target_id)
    if skill is not None:
        from app.core.skill_gate import charge
        charge(avatar, skill.SKILL_ID)
    return {"journey": _travel_block(avatar, lang), "reason": ""}


@router.post("/play/travel/cancel")
def play_travel_cancel(user=Depends(get_current_user)):
    """The avatar calls off its journey and stays where it is.

    Idempotent: without a running journey nothing happens and
    ``cancelled`` is false — a double click is not an error.
    """
    from app.core.travel_engine import cancel_journey, get_journey
    from app.models.account import get_active_character
    from app.models.world import get_location_name
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    j = get_journey(avatar)
    if not j:
        return {"ok": True, "cancelled": False, "target_id": "",
                "target_name": ""}
    target_id = j.get("target") or ""
    cancel_journey(avatar)
    logger.info("Travel cancelled by the player: %s (target was %s)",
                avatar, target_id)
    return {"ok": True, "cancelled": True, "target_id": target_id,
            "target_name": get_location_name(target_id) or target_id}


# ── Free walking (Seamless World, E4 task 5) ────────────────────────────────
# The metre world has no cells, so it has no compass step either: the client
# walks freely and REPORTS where it stands. Everything below is the price of
# that freedom — the gates that used to sit on the step have to sit on the
# report, all of them (the E3-C1 lesson: a location change derived from a
# point, without the entry gates, is a hole in every rule the world has).

#: Why a report is sent (plan E4): ``stop`` (the figure came to rest),
#: ``room`` (after a room/storey change the client decided), ``action`` (before
#: a furniture reservation or a takeover of a server journey), ``tick`` (at
#: most every 2 s while walking), ``location`` (the footprint under the
#: figure changed). Required on every report.
POS_REASONS = ("stop", "room", "action", "tick", "location")
#: Minimum real-time distance (seconds) of a ``tick`` to the last ACCEPTED
#: report of the same avatar. The client sends a tick at the earliest 2.0 s
#: after its last send, so 1.5 s is headroom for jitter, not a budget. Read as
#: a module attribute so a smoke can turn wall-clock behaviour off for the
#: cases that are not about it.
_POS_REPORT_INTERVAL_S = 1.5
#: The same for every EVENT reason (``stop``, ``room``, ``action``,
#: ``location``): flood protection only. The client keeps 0.25 s between two
#: sends; 50 ms under that, so an event sent on time is never dropped on clock
#: jitter (second review K4). A client labelling everything an event gets at
#: most five a second.
_POS_EVENT_INTERVAL_S = 0.2
#: Lower clamp of the CLIENT-measured elapsed time the step allowance is built
#: from (seconds). Its own constant, not the throttle interval: clamped at the
#: 1.5 s tick interval every event would buy 3 · 1.5 · 1.5 = 6.75 m.
_POS_ELAPSED_FLOOR_S = 0.25
#: Length of the slope probe at the reported point (metres): exactly the
#: step/slope line of ``relief.slope_blocks``, so only the SLOPE limit applies
#: there — under one metre the step rule would refuse slopes the client's own
#: walk climbs (second review W1).
_POS_SLOPE_PROBE_M = _relief.STEP_DISTANCE_M
#: A report WITHOUT ``dir`` probes along the chord last point → reported point
#: only up to this length (metres). Over a 2 s tick the chord is not the step:
#: a zigzag up a flank has its chord on the fall line although every leg is
#: walkable (closing review E4, Important 1).
_POS_SLOPE_CHORD_MAX_M = 1.5
#: Nobody is refused a step shorter than this, whatever the clock says (metres).
_POS_STEP_FLOOR_M = 5.0
#: How many times the world's travel speed a free walker may make. Generous on
#: purpose: this is an ANTI-TELEPORT bound, not a precision anticheat — the
#: client's own walk is 1.5 m/s (3.5 m/s running with Shift, the native
#: client's ``NpcWalk.RunSpeed``) and every honest report stays below the
#: 3 × 1.5 = 4.5 m/s it buys — times the fastest terrain factor, because the
#: client runs a road faster (``pos_step_allowance``).
_POS_STEP_FACTOR = 3.0
#: The client's own walking pace in REAL metres per second — a mirror of
#: the native client's ``NpcWalk.WalkSpeed`` (1.5 m/s since 2026-12-17, user
#: decision; 1.4 from 2026-12-10, 3.4 before), kept here for one reason:
#: a world whose travel speed is set below the client's walking pace would
#: otherwise refuse an honest free walker with 409s. Both terms count REAL
#: seconds (movement runs in real time since 2026-11-05); the allowance is the
#: LARGEST of the three (floor, travel-speed term, walking term).
_POS_WALK_SPEED_M_S = 1.5
#: When each avatar's last ACCEPTED report came in (``time.monotonic``).
#: Process-local on purpose: it is a rate limit and a plausibility baseline,
#: not world state — a restart simply grants everyone one free first report,
#: which is the same grace a takeover gets.
_pos_report_at: Dict[str, float] = {}
#: Accepted report time basis; session ordering is stored separately.
_pos_client_at: Dict[str, Tuple[str, int, float]] = {}
#: Current and permanently retired sessions, guarded by _pos_lock.
_pos_session_current: Dict[str, str] = {}
_pos_session_retired: Dict[str, Set[str]] = {}
#: Highest accepted number; unstamped reports do not clear session ordering.
_pos_session_seq: Dict[str, int] = {}
_SESSION_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
_SEQ_MAX = 2**31 - 1
#: Upper bound of the CLIENT-measured elapsed time the step allowance is built
#: from (seconds). A client clock is not a trusted clock: without a cap a
#: single report claiming an hour of walking would buy an unbounded jump.
_POS_CLIENT_ELAPSED_CAP_S = 30.0


def pos_step_allowance(name: str, elapsed: float) -> float:
    """How far (metres) ``name`` may have walked in ``elapsed`` REAL seconds.

    An ANTI-TELEPORT bound, never a speed rule: the client decides how fast
    its avatar walks (user decision 2026-12-19 — a run refused with "You
    cannot get there that quickly" kept snapping the avatar back). The
    LARGEST of the floor, the travel-speed term and the walking term; both
    speed terms are multiplied by

    - the character's ``travel_speed`` rule factor
      (``travel_engine.travel_pace_factor``, the worldmap's
      ``travel_speed_factor`` the client multiplies its pace by) — but never
      by LESS than 1: a slowing rule (exhaustion, 0.7) slows the client, and a
      report that arrives before the client has read the new factor must not
      be refused as a jump;
    - the FASTEST terrain of the effective catalog (never below 1): the client
      walks a road at the road's ``speed_factor`` (``WalkGround.TerrainPace``),
      and the report does not say which ground it crossed.

    The floor stays unscaled — it is about no clock at all.
    """
    from app.core.terrain_types import effective_catalog
    from app.core.travel_engine import get_travel_speed_m_s, travel_pace_factor
    pace = max(1.0, travel_pace_factor(name))
    ground = 1.0
    for entry in effective_catalog().values():
        try:
            factor = float(entry.get("speed_factor", 1.0) or 1.0)
        except (TypeError, ValueError):
            continue
        if math.isfinite(factor):
            ground = max(ground, factor)
    return max(_POS_STEP_FLOOR_M,
               # metres per REAL second — movement does not scale with the
               # game clock's factor
               _POS_STEP_FACTOR * get_travel_speed_m_s() * pace * ground * elapsed,
               _POS_STEP_FACTOR * _POS_WALK_SPEED_M_S * pace * ground * elapsed)

#: Namespace of the AVATAR-STATE lock (``app/core/keyed_lock``): everything
#: that writes where one avatar is standing shares it — the position report
#: AND the room change, because both derive the avatar's whereabouts, and a
#: room change landing between a report's read and its write would be lost.
#: The state used to be serialized IMPLICITLY, by running on the event loop;
#: now that these routes run in the threadpool two of them can be in their
#: handlers at once, and they would race the two baselines
#: (``_pos_report_at``/``_pos_client_at``) against the position write: the
#: later report could read the older one's baseline, or be overtaken by it at
#: ``set_character_pos``. Per AVATAR, so two players never wait for each other.
_AVATAR_STATE_NS = "avatar_state"


def _pos_lock(avatar: str) -> threading.Lock:
    """The avatar-state lock of one avatar, created on first ask."""
    from app.core.keyed_lock import keyed_lock
    return keyed_lock(_AVATAR_STATE_NS, avatar)


@router.post("/play/pos")
async def play_pos(request: Request, user=Depends(get_current_user)):
    """The avatar reports where it is standing — the PLAUSIBILITY REPORT
    (plan E4; free walking since E4 task 5 of the seamless world).

    Body: ``{"x": <metres>, "z": <metres>, "reason": <why>}`` plus the OPTIONAL
    ordering triple ``{"session": <token>, "seq": <counter>, "t_ms":
    <client clock>}`` and an optional ``yaw`` and ``dir`` (walking direction). The client walks the figure
    itself and reports on EVENTS — ``stop``, ``room``, ``action``,
    ``location`` — and while walking at most every 2 s (``tick``); this judges
    the reported point and writes it. There is no server-side route
    computation and no per-boundary permission — the answer is the accepted
    point, its location and its room.

    The chain, in order:

      0. SUPERSEDED — the avatar's state lock is taken without waiting; a
         report that finds another one of the SAME avatar in the handler is
         dropped SILENTLY (200 ``{ok: false, superseded: true}``). Waiting
         would park a threadpool worker per report behind a slow write, and
         the point would be stale by the time it got the lock anyway,
      1. a party FOLLOWER owns no movement at all (403 ``party_follower``, the
         same backstop ``/play/travel`` applies),
     1a. a furniture run that OWNS the figure (``pos_report_mode`` "owned":
         arrived or entering) drops the report SILENTLY (200 ``{ok: false,
         server_owned: true}``) right after the number check of 2 — before
         the stamp fields and the reason, so such a report is neither
         reason-checked nor counted; the client sends none there (plan E4,
         decision 6),
      2. the numbers are finite (400): a NaN sails through every comparison
         below and poisons the JSON encoder afterwards,
     2a. the REASON is one of ``POS_REASONS`` (400 otherwise), checked after
         the stamp fields; every report with valid fields is counted per
         reason (``hot_path client_exec_pos_reasons``),
      3. STALE — a report whose ``seq`` is not newer than the last ACCEPTED
         one is dropped SILENTLY (200 ``{ok: false, stale: true}``), see the
         paragraph below,
      4. THROTTLE BY REASON — a ``tick`` within ``_POS_REPORT_INTERVAL_S``
         (1.5 s) of the last ACCEPTED report, any other reason within
         ``_POS_EVENT_INTERVAL_S`` (0.2 s), is dropped SILENTLY (200
         ``{ok: false, throttled: true}``): a client that reports too eagerly
         must not collect error toasts for it, and an event is never held
         back by the tick interval,
      5. plausible step against the elapsed time since the last ACCEPTED
         report, allowance ``max(5 m, 3 × travel_speed × elapsed,
         3 × 1.5 m/s × elapsed)`` — all in REAL seconds (movement runs in real
         time since 2026-11-05, the game factor plays no part); the last term
         covers a free walker faster than the travel pace (409 ``too_far``).
         ``elapsed`` is the CLIENT's own ``t_ms`` difference when the client
         sends the triple, and the server's processing-time difference when
         it does not,
      6. the LOCATION of the point (``location_at_point``) — derived FIRST,
         because it decides whether step 7 applies at all,
      7. terrain ``passability_at`` at the point, ONLY OUT IN THE WILDERNESS
         (409 ``impassable``) — inside a placed footprint the FOOTPRINT WINS
         (decision 2026-08-13), see below. PASSABILITY only: the terrain's
         ``speed_factor`` is not gated anywhere in this chain — it applies
         everywhere, footprint included (finding 3, § A15), and the client
         walks it,
      8. the LOCATION TRANSITION through the FULL gate (below),
      9. the SLOPE AT THE POINT (409 ``too_steep``), only when the last
         point AND the reported one lie in the wilderness: the ground under
         the point against the ground ``_POS_SLOPE_PROBE_M`` (1.0 m) back
         along the walking direction (``core/relief.slope_blocks``, which
         over a full metre applies the slope limit only). The direction is
         the optional ``dir`` (radians, like ``yaw``: where the figure
         stepped over its last 0.25 m); without it the chord from the last
         point, but only up to ``_POS_SLOPE_CHORD_MAX_M`` (1.5 m) — a longer
         chord is not probed. Inside a footprint the navmesh decides; a report
         that did not move (a pure turn) and a report without a previous
         point are not probed.

    Every refusal carries ``{reason, message, pos, location_id}`` where ``pos``
    is the LAST VALID point — the client snaps the figure back onto it, so a
    refusal never leaves the two views disagreeing.

    ORDER AND ELAPSED TIME — THE CLIENT'S REPORT STAMP
    (2026-08-23). This route used to measure the step against its own
    PROCESSING time, and it took whichever report reached the handler as the
    newest one. Both break the moment the event loop stalls for seconds (a
    backend probe blocking it is enough): the client hits its own deadline,
    ABORTS the request and walks on, the stalled server then processes that
    long-abandoned report anyway, sets the baseline point back to where the
    figure stood seconds ago and stamps it NOW — and the next honest report is
    judged as a long stride in no time and refused. The player is snapped
    backwards, over and over, walking a straight line.

    The session, sequence and time stamp close both holes without loosening the speed gate:

      * ``seq`` — a counter the client raises for every report of its session.
        A report that is not newer than the last ACCEPTED one is a leftover of
        exactly that kind and is dropped without writing anything and without
        a correction (``{ok: false, stale: true}``; a correction is what
        snapped the figure back). Ordering never expires within a session.
        A new random session token retires the previous session and resets
        the time basis; retired sessions remain stale until process restart.
      * ``t_ms`` — the client's own duration clock.
        The step allowance is built from ``t_ms − last_t_ms``, the time that
        really passed WHILE WALKING, instead of from the gap between two
        handler runs, which a stall compresses to nothing. Clamped from below
        by ``_POS_ELAPSED_FLOOR_S`` (0.25 s — not the 1.5 s tick interval,
        which would grant every event 3 × 1.5 × 1.5 = 6.75 m) and from above by
        ``_POS_CLIENT_ELAPSED_CAP_S`` — a client clock is not a trusted clock.

    A client that omits all three stamp fields is judged without ordering, on
    the server's clock.

    FOOTPRINT WINS — FOR THE PASSABILITY (decision 2026-08-13, narrowed by
    finding 3). Painted terrain judges whether one MAY STAND out in the
    WILDERNESS, not inside a placed location: a point inside ANY footprint
    skips the terrain check entirely. What it does NOT skip is the pace and
    the movement animation — those belong to the topmost terrain everywhere,
    so a village on a lake is waded through instead of being strolled over
    (§ A15). A location is placed ON the
    world, it does not inherit the ground somebody painted under it — a hall
    on a rock plateau or an island of a village on water would otherwise be a
    place one can never stand in (acceptance finding B1), and entry there is
    gated by openings and rules already, which is the gate that belongs to a
    place. It is also the PREREQUISITE for the E8 heightmap plateau: the
    ground under a footprint is levelled there, and painted rock under that
    levelling must not keep refusing the flattened ground. The slope probe
    (step 9) follows the same rule.

    THE TRANSITION GATE. ``location_at_point`` derives the location of the
    reported point. Same location, or wilderness → wilderness, is accepted as
    it stands. Otherwise:

      * ENTRY (a different, non-empty location): ``boundary_entry.may_enter``
        judges the point against the cached ``worldmap_payload.location_entry_geometry``
        — a fenced plot (non-empty ``boundary_openings``) requires crossing at
        a gate (within ``GATE_TOLERANCE_M``, else 403 ``no_opening``), and
        entering a walled level-0 room requires crossing at one of its outside
        doors (``at_door``, else 403 ``no_door``). The entered room comes from
        the point (``room_at_point``) and replaces the arrival-room default —
        written WITHOUT a server stand point (``stand=False``, plan E4
        decision 5b): the reported point is already judged, and a stand
        point written after it would be a position without origin.
        Then ``accessible_when`` and the access rules apply as before.
      * EXIT: ``boundary_entry.may_leave`` with the room the avatar stands in
        — a fenced plot requires a gate, and leaving a walled room requires one
        of its outside doors (except under the no-trap rule: an unfenced
        location with zero level-0 outside doors lets one leave from any room;
        ``entry_room`` plays no role) — AND ``rules.check_leave``, the same
        rule gate every other movement path asks before it moves anybody.
      * location → location (adjacent or NESTED footprints — a hut on a
        village square) is both: the exit check of the old one, then the
        entry check of the new one.

    ONLY THE REPORTED POINT IS JUDGED, never the way to it. That is by
    design, not an oversight: reconstructing the path server-side would be a
    SECOND movement model beside the one the client walks — the model that
    would then disagree with the picture. The client walks its figure on the
    navmesh and the ground itself; this route checks that the point it
    reports is plausible (the step bound), standable (terrain, slope) and
    allowed (the transition gate).

    A running journey is cancelled by the first accepted report — free walking
    OVERRIDES travel deliberately (``set_character_pos`` does it for every
    position write that is not a travel step; the ticker would otherwise pull
    the figure back onto its baked polyline on the next tick).

    OFF THE EVENT LOOP (2026-08-24). Everything after the body parse is
    blocking work — a dozen DB reads, the terrain and relief lookups, the
    position write. The route therefore only parses the body and resolves what
    is REQUEST-SCOPED (the active character), then hands the whole judgement to
    the threadpool; ``_play_pos_sync`` serializes it per avatar so the loop's
    implicit serialization is not lost.

    Gates hand-derived in ``scripts/smoke_play_pos.py`` and
    ``scripts/smoke_slope_gate.py``.
    """
    import asyncio
    from app.models.account import get_active_character

    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="x/z required")
    # REQUEST-SCOPED — resolved HERE, before the thread hop: the active
    # character comes out of the logged-in user's settings in the request
    # context. The locked writer rechecks fresh ownership to fence release.
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    return await asyncio.to_thread(_play_pos_sync, avatar, body)


def _play_pos_sync(avatar: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """``POST /play/pos`` in the threadpool, SERIALIZED PER AVATAR.

    The lock replaces what the event loop used to give this route for free:
    two reports of the same avatar must not interleave, because each of them
    reads the two baselines, judges against them and writes the position — and
    two reports of DIFFERENT avatars have nothing to say to each other and stay
    parallel. See ``play_pos`` for the gates themselves.

    THE LOCK IS NEVER WAITED FOR. If the holder is stuck in a slow DB write,
    every follow-up report would park a threadpool worker behind it — a
    handful of walkers would drain the shared executor, which is exactly the
    stall this route was moved off the event loop to avoid. And a report that
    waited would be pointless anyway: by the time it got the lock the figure
    has walked on, and the client's next report carries a fresher point. So a
    contended report is DROPPED like the throttle drops one: 200
    ``{ok: false, superseded: true}``, which the client reads as "not taken"
    and reports again.

    The chain itself — reason, throttle by reason, the point-only gates — is
    documented on ``play_pos``.
    """
    lock = _pos_lock(avatar)
    if not lock.acquire(blocking=False):
        return {"ok": False, "superseded": True}
    try:
        from app.core.auth_dependency import get_current_user_from_ctx
        from app.models.account import get_active_character_for_user
        user = get_current_user_from_ctx()
        if user and get_active_character_for_user(user["id"]) != avatar:
            raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
        return _play_pos_report(avatar, body)
    finally:
        lock.release()


def _play_pos_report(avatar: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """The report itself — the chain documented on ``play_pos``. Blocking."""
    import math
    import time
    from app.core.i18n import t
    from app.models.character import (get_character_current_location,
                                      get_character_current_room,
                                      get_character_language,
                                      get_character_pos,
                                      is_character_sleeping,
                                      save_character_current_room,
                                      set_is_sleeping,
                                      set_character_pos, KEEP_YAW)

    lang = get_character_language(avatar) or "de"

    from app.core.party_engine import is_party_follower
    if is_party_follower(avatar):
        raise HTTPException(status_code=403, detail={
            "reason": "party_follower",
            "message": t("You are part of a party and your leader takes you "
                         "along — you cannot move on your own.", lang)})

    try:
        x, z = float(body.get("x")), float(body.get("z"))
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(status_code=400, detail="x/z must be numbers")
    if not (math.isfinite(x) and math.isfinite(z)):
        raise HTTPException(status_code=400, detail="x/z must be finite")
    # Plan E3 Task 7: while a furniture run has the avatar APPROACHING, the
    # player walks its own figure to the access, so a report in the target
    # room is written WITHOUT ending the run ("quiet"). Once it has arrived
    # (POST /play/order/arrived) or the entry plays, the server holds the
    # figure exactly on its access and the report is dropped ("owned"). A
    # report from another room before the arrival ends the run (reason
    # "position") through the ordinary write below.
    from app.core import prop_action_engine as _engine
    _mode = _engine.pos_report_mode(avatar, x, z)
    if not _mode:
        # The same two modes for the walker of a free pair's approach (plan
        # E5 decision 15): at the target quiet, after its arrival owned.
        from app.core import pair_orders as _pair_orders
        _mode = _pair_orders.pos_report_mode(avatar, x, z)
    if _mode == "owned":
        return {"ok": False, "server_owned": True}
    # The facing in radians (view vector (sin, 0, cos) in world x/z), stored
    # with the point so a restart shows the avatar looking the same way. A
    # report without one keeps the stored facing.
    yaw = KEEP_YAW
    if body.get("yaw") is not None:
        raw_yaw = body["yaw"]
        try:
            if isinstance(raw_yaw, bool):
                raise TypeError
            yaw = float(raw_yaw)
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(status_code=400, detail="yaw must be a number")
        if not math.isfinite(yaw):
            raise HTTPException(status_code=400, detail="yaw must be finite")
        yaw = round(math.remainder(yaw, 2 * math.pi), 4)
    # The WALKING direction in radians, the same convention as ``yaw`` (unit
    # vector (sin, cos) in world x/z): where the figure stepped over its last
    # 0.25 m. Only the slope probe (step 9) reads it; it is not stored.
    walk_dir = None
    if body.get("dir") is not None:
        raw_dir = body["dir"]
        try:
            if isinstance(raw_dir, bool):
                raise TypeError
            walk_dir = float(raw_dir)
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(status_code=400, detail="dir must be a number")
        if not math.isfinite(walk_dir):
            raise HTTPException(status_code=400, detail="dir must be finite")

    # PRESENCE is the KEY, not its value: an explicit null is a malformed stamp (400),
    # only a report that omits all three keys is judged unstamped (contract § A15).
    keys = ("seq", "t_ms", "session")
    present = [k for k in keys if k in body]
    raw = {k: body.get(k) for k in keys}
    seq = t_ms = session = None
    if present:
        if len(present) != 3:
            raise HTTPException(400, "seq, t_ms and session come together or not at all")
        s, tm, se = raw["seq"], raw["t_ms"], raw["session"]
        if isinstance(s, bool) or not isinstance(s, int) or not (1 <= s <= _SEQ_MAX):
            raise HTTPException(400, "seq must be an integer in 1..2^31-1")
        if isinstance(tm, bool) or not isinstance(tm, (int, float)):
            raise HTTPException(400, "t_ms must be a finite number >= 0")
        try:
            tm = float(tm)
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, "t_ms must be a finite number >= 0")
        if not math.isfinite(tm) or tm < 0:
            raise HTTPException(400, "t_ms must be a finite number >= 0")
        if not isinstance(se, str) or not _SESSION_RE.fullmatch(se):
            raise HTTPException(400, "session must match [A-Za-z0-9_-]{8,64}")
        seq, t_ms, session = s, tm, se

    # THE REASON (plan E4): why the client sends this report. Required — it
    # decides the throttle interval below. Checked after the stamp fields, so
    # a malformed stamp keeps its own 400; counted for every report whose
    # fields are valid (the measurement's reason rows, flushed by the next
    # ordinary count, never from this threadpool path).
    reason = body.get("reason")
    if not isinstance(reason, str) or reason not in POS_REASONS:
        raise HTTPException(400, "reason must be one of " + ", ".join(POS_REASONS))
    from app.core import hot_path_stats
    hot_path_stats.count("client_exec_pos_reasons", reason, flush=False)

    now = time.monotonic()
    last_at = _pos_report_at.get(avatar)
    client_base = _pos_client_at.get(avatar)   # (session, seq, t_ms) of the last accepted
    if session is not None:
        # A RETIRED session is a tab that was reloaded or taken over: its reports are
        # dropped however late they come (contract § A15).
        if session in _pos_session_retired.get(avatar, ()):
            return {"ok": False, "stale": True}
        cur = _pos_session_current.get(avatar)
        if cur != session:
            # TAKEOVER: the first report of an unknown session. Every baseline goes —
            # the new session is judged "as given" like any fresh one (terrain and
            # transition gate still apply).
            if cur is not None:
                _pos_session_retired.setdefault(avatar, set()).add(cur)
            _pos_session_current[avatar] = session
            _pos_session_seq.pop(avatar, None)
            _pos_client_at.pop(avatar, None)
            _pos_report_at.pop(avatar, None)
            client_base = last_at = None
        # ORDER inside ONE session never expires and survives unstamped reports: the
        # token, not a time window, tells a reload apart, so a late leftover of THIS
        # session stays stale.
        floor = _pos_session_seq.get(avatar)
        if floor is not None and seq <= floor:
            logger.debug("pos stale: %s seq %d <= %d", avatar, seq, floor)
            return {"ok": False, "stale": True}

    # THROTTLE BY REASON (plan E4, decision 2): one interval per reason. A
    # ``tick`` 0.3 s after an event is dropped; an event (a ``stop`` 0.5 s after
    # a tick, the ``action`` before a reservation) never waits for the tick.
    interval = _POS_REPORT_INTERVAL_S if reason == "tick" else _POS_EVENT_INTERVAL_S
    if last_at is not None and now - last_at < interval:
        return {"ok": False, "throttled": True}

    here = get_character_pos(avatar)
    current_id = get_character_current_location(avatar) or ""

    def refuse(status: int, reason: str, message: str):
        """Refuse with the last VALID point — the client snaps back onto it."""
        raise HTTPException(status_code=status, detail={
            "reason": reason, "message": message,
            "pos": here, "location_id": current_id})

    # The step. Measured against the last ACCEPTED report, because that is the
    # last point this route vouched for; without one (a fresh session, a
    # takeover, an admin move) there is no baseline and the point is taken as
    # given — the terrain and the transition gate still judge it.
    if here is not None and last_at is not None:
        # WHOSE CLOCK. The client's, whenever it stamped both reports: what
        # the allowance is about is the time the figure spent WALKING, and a
        # blocked event loop compresses the gap between two handler runs to
        # nothing while the player keeps covering ground (2026-08-23). The
        # server's own gap is the fallback for a client that sends no stamp.
        if session is not None and client_base is not None and client_base[0] == session:
            elapsed = min(_POS_CLIENT_ELAPSED_CAP_S,
                          max(_POS_ELAPSED_FLOOR_S,
                              (t_ms - client_base[2]) / 1000.0))
        else:
            elapsed = max(0.0, now - last_at)
        allowance = pos_step_allowance(avatar, elapsed)
        if math.hypot(x - here["x"], z - here["z"]) > allowance:
            # The clock is NAMED in the line: reading "in 0.40s" without
            # knowing whose 0.40 s that was is what made this refusal so hard
            # to read while the event loop was stalling (2026-08-23).
            logger.info("pos refused (too far): %s %.2f,%.2f -> %.2f,%.2f "
                        "in %.2fs %s (allowance %.2f m)", avatar,
                        here["x"], here["z"], x, z, elapsed,
                        "client" if (t_ms is not None
                                     and client_base is not None)
                        else "server", allowance)
            refuse(409, "too_far",
                   t("You cannot get there that quickly.", lang))

    from app.core.world_geometry import location_at_point
    from app.models.world import get_location_by_id, list_locations
    # ONE snapshot for the whole report — the terrain gate below, the
    # transition gate and the sight discovery at the end ask the same question
    # of the same table. Reading it twice costs a full table read plus the
    # per-row meta parsing every time.
    _locs = list_locations()
    derived = location_at_point(x, z, _locs)
    derived_id = (derived.get("id") or "") if derived else ""
    # The painted areas, IF this report reads them anyway (wilderness branch
    # below). `consider_point` at the end of the report wants the same list,
    # and None there means "use your own cache" — see `npc_spawn._slot_areas`.
    _areas: Optional[List[Dict[str, Any]]] = None

    # TERRAIN — AND ONLY OUT IN THE WILDERNESS (decision 2026-08-13,
    # "footprint wins"). The location is derived FIRST on purpose: painted
    # ground is the surface of the world BETWEEN the places, not the floor of
    # a placed one. Inside a footprint the place brings its own floor and its
    # own gate (openings + rules, below), so a hall on a rock plateau or a
    # village on a lake stays a place one can stand in instead of a spot every
    # single report is refused on (acceptance finding B1). It is also what E8's
    # heightmap plateau needs: the ground under a footprint is levelled there,
    # and the rock painted under that levelling must not veto the flat top.
    if not derived_id:
        # ONE terrain read for the check AND for the answer: ``walk_entry_at``
        # returns both the effective walk kind (overlay rule included) and its
        # catalog entry in one pass, so a barrier over grass or sand is
        # reported and logged as the barrier rather than as the ground under it.
        from app.core.terrain_query import walk_entry_at
        from app.core.terrain_types import effective_catalog
        from app.models.terrain import list_areas
        _areas = list_areas()
        _catalog = effective_catalog()
        kind, entry = walk_entry_at(x, z, areas=_areas, catalog=_catalog)
        if not bool(entry.get("passable", True)):
            # NAME THE BLOCKING KIND. "You cannot walk there." was true and
            # useless: the player gets the catalog's display name (or the kind
            # slug when empty) so an impassable area can be told apart from a
            # rule, a party lock or a missing opening.
            ground = str(entry.get("name") or "").strip() or kind
            # …and it LOGS like every other refusal reason. This was the only
            # one without a line, which is exactly why the finding needed the
            # user to explain the world to us.
            logger.info("pos refused (impassable): %s at %.2f,%.2f on %s",
                        avatar, x, z, kind)
            refuse(409, "impassable",
                   t("You cannot walk there — that is {ground}.", lang)
                   .format(ground=ground))

    entry_room = ""
    if derived_id != current_id:
        from app.core.boundary_entry import (
            at_door, at_gate, fenced, may_enter, may_leave,
            room_at_point, room_is_open, room_level, segment_crosses_door,
        )
        from app.core.worldmap_payload import location_entry_geometry
        from app.models.world import GROUND_ROOM_ID
        if current_id:
            current_loc = get_location_by_id(current_id) or {}
            current_room = get_character_current_room(avatar) or ""
            current_geo = location_entry_geometry(current_id)
            effective_room = current_room
            # Client room-switching has a 1.5 s hold (RoomEntryChannel), so a
            # level-0 avatar who already stepped onto the yard (``here`` is on
            # ``__ground__``) or walked straight through an adjacent level-0
            # room / short yard out an outside door can reach the plot boundary
            # before ``/play/enter-room`` lands. Upper storeys stay strict.
            on_ground_storey = (bool(current_room)
                                and room_level(current_loc, current_room) == 0)
            if (on_ground_storey
                    and not room_is_open(current_loc, current_room)
                    and here is not None
                    and room_at_point(current_geo, here["x"], here["z"]) == GROUND_ROOM_ID):
                effective_room = GROUND_ROOM_ID
            leave_geo_ok, leave_geo_reason = may_leave(
                current_loc, current_geo, effective_room, x, z)
            if (not leave_geo_ok and on_ground_storey
                    and (not fenced(current_loc) or at_gate(current_loc, x, z))):
                doors = ((current_geo.get("doors") or [])
                         if isinstance(current_geo, dict) else [])
                if any(at_door(d, x, z)
                       or (here is not None and segment_crosses_door(
                           d, here["x"], here["z"], x, z))
                       for d in doors):
                    leave_geo_ok, leave_geo_reason = True, ""
            if not leave_geo_ok:
                logger.info("pos refused (leave): %s out of %s from room %r "
                            "at %.2f,%.2f", avatar, current_id, current_room,
                            x, z)
                refuse(403, leave_geo_reason or "leave_blocked",
                       t("You cannot leave here — use a door or a gate.", lang))
            # ``rules.check_leave`` — the RULE side of leaving, and the one
            # every other movement path in this world asks: ``/play/travel``
            # before it sets off, the travel ticker at the arrival, the
            # SetLocation skill, the scheduler, and the grid step that used to
            # sit here. Geometry alone is not the gate: a ``confine`` or
            # danger rule that holds the avatar in place must hold it when it
            # WALKS out too, or the movement channel quietly undoes what
            # ``/play/notices`` is telling the player at that very moment.
            from app.models.rules import check_followers_leave, check_leave
            leave_ok, leave_reason = check_leave(avatar,
                                                 target_location_id=derived_id)
            if leave_ok:
                # Stepping out drags the party along — a confined follower
                # holds it at the boundary like the avatar's own rule would.
                leave_ok, leave_reason = check_followers_leave(
                    avatar, target_location_id=derived_id)
            if not leave_ok:
                logger.info("pos refused (leave rule): %s out of %s: %s",
                            avatar, current_id, leave_reason)
                refuse(403, "block_leave", leave_reason)
        if derived_id:
            enter_geo_ok, enter_geo_reason, entry_room = may_enter(
                derived, location_entry_geometry(derived_id), x, z)
            if not enter_geo_ok:
                logger.info("pos refused (%s): %s into %s at %.2f,%.2f",
                            enter_geo_reason, avatar, derived_id, x, z)
                msg = (t("The fence has no gate here.", lang)
                       if enter_geo_reason == "no_opening"
                       else t("There is no door here.", lang))
                refuse(403, enter_geo_reason, msg)
            from app.core.worldmap_payload import conditions_pass
            if not conditions_pass(derived.get("accessible_when") or [],
                                   avatar, derived_id):
                logger.info("pos refused (accessible_when): %s into %s",
                            avatar, derived_id)
                refuse(403, "not_accessible",
                       t("This place is not accessible to you.", lang))
            from app.core.danger_system import check_location_access
            enter_ok, enter_reason = check_location_access(avatar, derived)
            if not enter_ok:
                logger.info("pos refused (access rule): %s into %s: %s",
                            avatar, derived_id, enter_reason)
                refuse(403, "block_enter", enter_reason)

    # THE GROUND PUSHES BACK — AT THE POINT (E8 task 1, narrowed by plan E4
    # decision 4). Height is a RULE: a slope too steep refuses the report, on
    # the ONE baked world relief. Only the reported POINT is judged: the ground
    # under it against the ground ``_POS_SLOPE_PROBE_M`` back along the walking
    # direction — two lookups, through the ``relief`` module so a smoke can
    # replace the ground. The walking direction is the report's ``dir``; a
    # report without one falls back to the chord from the last point, but only
    # up to ``_POS_SLOPE_CHORD_MAX_M`` — a longer chord is not the step (a
    # zigzag up a flank would be judged on the fall line), so it is not probed. Measuring between the last report and this one (the
    # gate before E4) was a WAY gate, and at one report every 2 s over several
    # metres it said nothing about the ground under the figure.
    #
    # ONLY OUT IN THE WILDERNESS, at both ends: inside a footprint the navmesh
    # decides, like the terrain gate's "footprint wins" — and no stand height
    # or second containment search is needed. Without a previous point (a
    # fresh character) there is no direction, and a report that did not move
    # (a pure turn) has none either: no probe in both cases. It sits AFTER the
    # transition gate as before, which leaves wilderness → wilderness the only
    # case it sees.
    if here is not None and not current_id and not derived_id:
        dx, dz = x - here["x"], z - here["z"]
        dist = math.hypot(dx, dz)
        if walk_dir is not None:
            ux, uz = math.sin(walk_dir), math.cos(walk_dir)
        elif dist <= _POS_SLOPE_CHORD_MAX_M:
            ux, uz = (dx / dist, dz / dist) if dist > 0.0 else (0.0, 0.0)
        else:
            ux = uz = 0.0
        if dist > 0.0 and (ux or uz):
            px = x - _POS_SLOPE_PROBE_M * ux
            pz = z - _POS_SLOPE_PROBE_M * uz
            dh = _relief.ground_at(x, z) - _relief.ground_at(px, pz)
            max_step = _relief.get_max_step_height_m()
            if _relief.slope_blocks(dh, _POS_SLOPE_PROBE_M, max_step,
                                    _relief.get_max_slope_deg()):
                # NAME THE OBSTACLE (the B1 lesson). Over the full probe metre
                # (= relief.STEP_DISTANCE_M) only the slope limit can fire, so
                # the sentence is always the slope one.
                logger.info("pos refused (too steep): %s at %.2f,%.2f "
                            "dh %.2f m over %.2f m", avatar, x, z, dh,
                            _POS_SLOPE_PROBE_M)
                refuse(409, "too_steep",
                       t("That slope is too steep to climb.", lang))

    from contextlib import nullcontext
    with (_engine.quiet_report() if _mode == "quiet" else nullcontext()):
        written = set_character_pos(avatar, x, z,
                                    origin=(session, seq) if session is not None else None, yaw=yaw)
    # THE REPORT STAMP (plan E4, Task 6): only for an accepted, written point,
    # on the TECHNICAL clock — the motion clock stands in a frozen world
    # (decision 10). The world-map row hands it to the other clients.
    from app.core import avatar_reports
    avatar_reports.note(avatar, written["pos"], reason, time.monotonic())
    if entry_room:
        # No server stand point (plan E4, decision 5b): the reported point is
        # already judged, and ``stand_up`` would move it to a point without
        # origin right after this acceptance.
        save_character_current_room(avatar, entry_room, stand=False)
    # A PARTY LEADER'S REPORT WALKS ITS FREE FOLLOWERS (plan E7 Task 7,
    # decision 7): the accepted point goes onto the leader's trail and the
    # followers onto their formation slots behind it (a ``stop`` settles them).
    # Outside every profile lock of the avatar — each follower write takes its
    # own — but INSIDE ``_pos_lock(avatar)``: the leader's reports stay
    # serialized, two threads never write the same followers out of order (a
    # report arriving meanwhile is ``superseded`` and sent again). Lock order
    # avatar_state -> character_profile(<follower>). The heading is the
    # report's walking direction, else its facing — unit vector (sin, cos) in
    # world x/z. A failure is logged, never answered: the leader's report
    # stands accepted.
    try:
        from app.core import party_trail
        _ang = walk_dir if walk_dir is not None else (yaw if yaw is not KEEP_YAW else None)
        party_trail.note_report(
            avatar, written["pos"]["x"], written["pos"]["z"], reason, derived_id,
            heading=(math.sin(_ang), math.cos(_ang)) if _ang is not None else None,
            locations=_locs)
    except Exception as e:  # noqa: BLE001
        logger.warning("party trail of %s failed: %s", avatar, e)
    # DISCOVERY BY SIGHT (E6): walking past a place reveals it, the same rule
    # the travel ticker applies to everybody else. AFTER the gates on purpose
    # — a refused report moved nobody and must reveal nothing, and every
    # refusal above leaves through ``refuse`` before this line. The avatar
    # gets it here rather than from the ticker alone so the map fills in at
    # walking pace instead of at tick pace. It reuses the snapshot the
    # transition gate already read — see ``_locs`` above.
    try:
        from app.core.discovery import discover_in_range
        discover_in_range(avatar, x, z, locations=_locs)
    except Exception as e:
        logger.debug("sight discovery failed for %s: %s", avatar, e)
    # THE EXPLORATION MEMORY (2026-08-16), for the same reason and at the same
    # place: an ACCEPTED point is where the avatar really stood, and that is
    # what the overview veil spares from now on. It costs nothing per report —
    # `mark_explored` returns without a query while the figure stays inside the
    # cell it was last marked in (see app/core/exploration.py).
    from app.core.exploration import mark_explored
    mark_explored(avatar, x, z)
    # NPC SLOTS BY APPROACH (plan-npc-auto-spawn.md § 2), at the same place
    # and for the same reason: an accepted point is where the avatar really
    # is, and coming near a place is what makes it fill its NPC slots. What
    # runs HERE is only the cheap half — distance against the `_locs` snapshot
    # this report already read, plus a per-location GAME-time cooldown; the
    # counting and every LLM turn happen in the queued job it submits. It
    # swallows its own errors: no walker is ever refused over an NPC.
    from app.core.npc_spawn import consider_point
    consider_point(avatar, x, z, locations=_locs, areas=_areas)
    # Walking is player-driven movement, and that is the clearest wake signal
    # there is — the same rule ``/play/enter-room`` and ``/play/travel`` apply
    # (a sleeping avatar must not walk a road in its sleep). It sits AFTER the
    # gates on purpose: a refused report moved nobody, so it wakes nobody.
    if is_character_sleeping(avatar):
        set_is_sleeping(avatar, False)
        logger.info("pos: %s woke up by walking", avatar)
    _pos_report_at[avatar] = now
    # The client baseline follows the accepted report — or is DROPPED when
    # this one came without a stamp, so a stamped and an unstamped client on
    # the same avatar never measure against each other's clock.
    if session is not None:
        _pos_client_at[avatar] = (session, seq, t_ms)
        _pos_session_seq[avatar] = seq
    else:
        _pos_client_at.pop(avatar, None)
    return {"ok": True, "pos": written["pos"],
            "location_id": written["location_id"],
            "room_id": get_character_current_room(avatar) or ""}


def _scene_photo_avatar_gate():
    """(avatar, skill) of the scene-photo routes: both read the world DB, so
    the async routes call this in ONE ``asyncio.to_thread`` hop; the 409/403
    HTTPException raised here reaches the caller unchanged."""
    from app.models.account import get_active_character
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    return avatar, _player_action_gate(avatar, "scene_photo")


@router.post("/play/scene-photo/prepare")
async def play_scene_photo_prepare(request: Request, user=Depends(get_current_user)):
    """📷 step 1: distills the photo prompt from the recent room
    conversation (+ person descriptions) WITHOUT generating — feeds the
    image-gen dialog (model/LoRA/prompt selection)."""
    import asyncio
    from app.core.scene_photo import prepare_scene_photo
    avatar, _skill = await asyncio.to_thread(_scene_photo_avatar_gate)
    from pydantic import ValidationError
    try:
        body = await request.json()
    except Exception:
        body = {}
    view = body.get("view") if isinstance(body, dict) else None
    from app.imagegen import magic_prompt as _magic
    magic = _magic.parse_override(body.get("magic_prompt")) if isinstance(body, dict) else None
    try:
        result = await asyncio.to_thread(prepare_scene_photo, avatar, view=view, magic_prompt=magic)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Invalid photo view")
    if not result.get("ok"):
        raise HTTPException(status_code=502,
                            detail=result.get("error", "prepare failed"))
    return result


@router.post("/play/scene-photo", status_code=202)
async def play_scene_photo(request: Request, user=Depends(get_current_user)):
    """Validate and take the photo now; render and notify in the background."""
    import asyncio
    from fastapi.responses import JSONResponse
    from app.core.scene_photo_jobs import validate_request, accept_photo
    avatar, skill = await asyncio.to_thread(_scene_photo_avatar_gate)
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(422, "Invalid photo request") from exc
    options = validate_request(body)
    accepted = await asyncio.to_thread(accept_photo, avatar, options, user["id"],
                                     skill.SKILL_ID if skill is not None else None)
    return JSONResponse(accepted, status_code=202)


@router.post("/play/scene-render")
async def play_scene_render(request: Request, user=Depends(get_current_user)):
    """Renders the current scene (room background + present characters) as
    one composed image — the environment panel's "Rendered" view. Manual
    trigger only; force=true bypasses the signature cache (fresh seed)."""
    import asyncio
    from app.models.account import get_active_character
    from app.core.scene_render import render_scene
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    force = False
    try:
        body = await request.json()
        force = bool((body or {}).get("force"))
    except Exception:
        pass
    result = await asyncio.to_thread(render_scene, avatar, force)
    if not result.get("ok"):
        raise HTTPException(status_code=503, detail=result.get("error") or "render failed")
    return result


_BENCH_LOG = Path("./logs/bench.jsonl")
_BENCH_MAX_BYTES = 64 * 1024
_bench_lock = threading.Lock()


@router.post("/play/bench-result")
async def play_bench_result(request: Request, user=Depends(get_current_user)):
    """Stores one render-bench summary (browser ``?bench=auto`` or the native
    client's ``--bench``) as a JSON line in ``logs/bench.jsonl``, so runs on
    any player machine can be compared on the server. Diagnostics only: the
    body is one small JSON object, capped at 64 KB, never read back by the
    game."""
    from app.core.timeutils import utc_now_iso
    from app.core.upload_limits import guard_content_length
    guard_content_length(request, max_bytes=_BENCH_MAX_BYTES, what="bench result")
    raw = await request.body()
    if len(raw) > _BENCH_MAX_BYTES:
        raise HTTPException(status_code=413, detail="bench result is too large")
    try:
        result = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="bench result is not JSON")
    if not isinstance(result, dict):
        raise HTTPException(status_code=400, detail="bench result must be an object")
    line = json.dumps({"received": utc_now_iso(),
                       "user": (user or {}).get("username", ""),
                       "result": result}, ensure_ascii=False)
    with _bench_lock:
        _BENCH_LOG.parent.mkdir(parents=True, exist_ok=True)
        with _BENCH_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    return {"ok": True}


@router.get("/play/scene-render/image")
def play_scene_render_image(sig: str, user=Depends(get_current_user)):
    """Serves a rendered scene image by its cache signature."""
    import re as _re
    from app.core.scene_render import get_scene_image_path
    if not _re.fullmatch(r"[0-9a-f]{8,64}", (sig or "").strip()):
        raise HTTPException(status_code=400, detail="invalid sig")
    p = get_scene_image_path(sig.strip())
    if not p.exists():
        raise HTTPException(status_code=404, detail="not rendered")
    return FileResponse(p, media_type="image/png",
                        headers={"Cache-Control": "no-cache"})


# --- Location 3D building model (AV3D-9) — consumed by the 3D map client ---
# Open like the character /model route so the external client can fetch them;
# 404 stays normal (the client keeps rendering the location procedurally).

@router.get("/play/locations/{location_id}/model")
def play_location_model(location_id: str, request: Request, tier: str = ""):
    """Serves the location's 3D building model (GLB bytes) in the requested
    resolution tier (``full`` = default, ``low`` = the distance mesh). A tier
    the location does not have falls back to the best available one; 404 = no
    model at all. ETag/If-None-Match — the file changes rarely.

    A MISSING low variant is not noticed here: every payload lists only the
    tiers a subject has and every renderer picks from that list, so this route
    never sees a request for one that does not exist. The build is asked for
    where the tier list is produced (``location_model3d._demand_low``, i.e. in
    ``get_client_meta``)."""
    from fastapi.responses import Response
    from app.core.location_model3d import find_building_model
    from app.core.http_files import etag_file_response, glb_file_response
    p = find_building_model(location_id, tier=tier)
    if not p:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    if p.suffix.lower() == ".glb":
        return glb_file_response(p, request)
    return etag_file_response(p, request, "application/octet-stream")


@router.get("/play/locations/{location_id}/model/meta")
def play_location_model_meta(location_id: str):
    """Meta of the location's building model ({format, rig, tiers, url}).
    ``tiers`` names the resolution tiers that exist, each with its own
    signature; ``url`` serves the default tier, ``?tier=`` any other.
    404 = none."""
    from urllib.parse import quote
    from app.core.location_model3d import get_client_meta, model_version
    from app.core.model_store import variant_urls
    meta = get_client_meta(location_id)
    if not meta:
        raise HTTPException(status_code=404, detail="No model")
    base = f"/play/locations/{quote(location_id)}/model"
    urls = variant_urls(base, list(meta.get("tiers") or []),
                        version_for_tier=lambda t: model_version(location_id, t))
    version = model_version(location_id)
    return {**meta, "url": f"{base}?v={version}" if version else base,
            "tiers": {t: {**info, "url": urls[t]}
                      for t, info in (meta.get("tiers") or {}).items()}}


def _test_figure_file():
    """The preview reference figure, in priority order: ``default.*`` from
    shared/models/figure/ (THE figure of the project — see the README there),
    then any other model lying there alphabetically, then the first humanoid
    character model as the fallback. Returns (path, format, source) or
    (None, '', '')."""
    import json as _json
    from app.core.paths import get_test_figure_dir
    d = get_test_figure_dir()
    if d.is_dir():
        files = [p for p in sorted(d.iterdir())
                 if p.is_file() and p.suffix.lower() in (".glb", ".gltf", ".fbx")]
        # The named figure wins over the alphabet — dropping a second model in
        # must not silently replace it.
        p = next((q for q in files if q.stem.lower() == "default"), None) \
            or (files[0] if files else None)
        if p is not None:
            fmt = "fbx" if p.suffix.lower() == ".fbx" else "glb"
            return p, fmt, "standard"
    from app.models.character import list_available_characters
    from app.core.model3d import find_model3d
    for name in list_available_characters():
        p = find_model3d(name)
        if not p or p.suffix.lower() not in (".glb", ".gltf"):
            continue
        try:
            meta = _json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))
        except Exception:
            meta = {}
        if (meta.get("rig") or "mixamo") != "mixamo":
            continue
        return p, "glb", "character"
    return None, "", ""


@router.get("/play/test-figure/model")
def play_test_figure_model(request: Request):
    """The preview REFERENCE FIGURE (floor-plan marker/scale figures):
    shared/models/figure/default.* when provided, else the first humanoid
    character model. 404 when neither exists — the preview falls back to
    its mannequin."""
    from fastapi.responses import Response
    from app.core.http_files import etag_file_response, glb_file_response
    p, fmt, _src = _test_figure_file()
    if not p:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    if p.suffix.lower() == ".glb":
        return glb_file_response(p, request)
    return etag_file_response(p, request, "application/octet-stream")


@router.get("/play/test-figure/meta")
def play_test_figure_meta():
    """Format/source of the test figure — the preview picks its loader
    (GLTF vs FBX) from it. 404 = no figure available."""
    p, fmt, src = _test_figure_file()
    if not p:
        raise HTTPException(status_code=404, detail="No test figure")
    return {"format": fmt, "source": src,
            "url": "/play/test-figure/model"}


# --- Room models (AV3D-2) — same contract as the building model. A room id is
# unique within its place only, so the place is named beside it
# (``?location_id=``). The GROUND room has neither a room model nor a room
# layout: its geometry comes from the location's scene recipe.

@router.get("/play/rooms/{room_id}/model")
def play_room_model(room_id: str, request: Request, location_id: str = Query(..., min_length=1), tier: str = ""):
    """Serves the room's 3D model (GLB bytes) in the requested resolution tier
    (``full`` = default), falling back to the best available one. 404 = no
    model (the client keeps rendering the room as a plain slab).
    ETag/If-None-Match. A missing low variant is asked for where the tier list
    is produced — same contract as the building twin above."""
    from fastapi.responses import Response
    from app.core.location_model3d import find_building_model
    from app.core.http_files import etag_file_response, glb_file_response
    p = find_building_model(location_id, room_id=room_id, tier=tier)
    if not p:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    if p.suffix.lower() == ".glb":
        return glb_file_response(p, request)
    return etag_file_response(p, request, "application/octet-stream")


@router.get("/play/rooms/{room_id}/recipe")
def play_room_recipe(room_id: str, location_id: str = Query(..., min_length=1)):
    """The furnished room in ONE payload (plan-room-props.md): hull outline
    in absolute local metres, openings on polygon edge indices — including
    the neighbours' openings on shared walls — prop placements joined with
    their real dims (REAL-SIZE rule) and the object-local markers composed
    into placement-relative world transforms. 404 = the room has no layout
    (client auto-grid as before). Contract:
    shared/backend-note-room-recipe.md."""
    from app.models.world import (
        GROUND_ROOM_ID, get_location_by_id, is_floor_room)
    from app.core.room_recipe import compose_recipe
    # The ground and the corridor of a storey have no recipe of their own: their
    # surface is the location's, GET /play/locations/{id}/scene.
    if room_id == GROUND_ROOM_ID or is_floor_room(room_id):
        raise HTTPException(
            status_code=400,
            detail="Reserved rooms (ground, corridors) have no recipe of their "
                   "own — read them from "
                   "GET /play/locations/{id}/scene")
    loc = get_location_by_id(location_id)
    room = None
    siblings = []
    if loc:
        rooms = loc.get("rooms") or []
        room = next((r for r in rooms if r.get("id") == room_id), None)
        siblings = [r for r in rooms if r.get("id") != room_id]
    # No scale input any more (contract v6 Nr. 2): a layout carries its own
    # metres, so the recipe needs nothing but the room and its siblings — plus
    # the location's map data, which only the GROUND room reads (§ A13a: its
    # frame and its scatter area are the drawn boundary).
    recipe = compose_recipe(room, siblings,
                            map3d=(loc or {}).get("map3d")) if room else None
    if not recipe:
        raise HTTPException(status_code=404, detail="No layout")
    return recipe


@router.get("/play/rooms/{room_id}/model/meta")
def play_room_model_meta(room_id: str, location_id: str = Query(..., min_length=1)):
    """Meta of the room's 3D model ({format, rig, rotation, tiers, url}) —
    same tier contract as the building model. 404 = none.

    ``surface_status`` says whether the model's walking surface is baked,
    stale or missing (spec-surface-height § 6.1). The LATTICE itself does not
    travel this route — it is a few hundred kilobytes and belongs to the scene
    recipe, which asks for it with ``with_surface``."""
    from urllib.parse import quote
    from app.core.location_model3d import find_building_model, get_client_meta, model_version
    from app.core.model_store import read_sidecar, variant_urls
    from app.core.model_surface import surface_status
    meta = get_client_meta(location_id, room_id=room_id)
    if not meta:
        raise HTTPException(status_code=404, detail="No model")
    p = find_building_model(location_id, room_id)
    meta["surface_status"] = surface_status(
        p, (read_sidecar(p) if p else {}).get("rotation"))
    base = f"/play/rooms/{quote(room_id)}/model?location_id={quote(location_id)}"
    urls = variant_urls(base, list(meta.get("tiers") or []), version_for_tier=lambda t:
                        model_version(location_id, t, room_id=room_id))
    version = model_version(location_id, room_id=room_id)
    return {**meta, "url": f"{base}&v={version}" if version else base,
            "tiers": {t: {**info, "url": urls[t]}
                      for t, info in (meta.get("tiers") or {}).items()}}


# --- Scene recipe (shared/schnittstellen-3d.md part B) — the COMPLETE scene
# of a location as finished primitives + placement specs, so the renderers
# own no geometry decision of their own (app/core/scene_recipe.py).
# ⚠ Not to be confused with GET /play/scene above: that is the avatar's CHAT
# perception and has nothing to do with 3D.

@router.get("/play/locations/{location_id}/scene")
def play_location_scene(location_id: str, request: Request):
    """The whole location as a ready-to-render scene: plates, floor plan,
    walls, extras, model placement specs, figures, markers, doorways and
    problems — all in world metres around the tile centre (contract § B1).
    Poll ``signature`` for changes.

    THE POLL IS CHEAP NOW (§ B1a, review finding IMG-10). The ``ETag`` is the
    INPUT fingerprint (``scene_recipe.scene_etag``), not the payload's
    ``signature``: it is known before anything is composed, so a client that
    sends it back as ``If-None-Match`` is answered ``304 Not Modified``
    without a composition and without a body. It is also the stricter of the
    two — the fingerprint moves with every input, so a ``304`` can never hide
    a payload change that ``signature`` happens not to cover. Behind it the
    composed payload is held per location under the same fingerprint, so a
    first-time fetch of an unchanged location does not recompose either.
    The props enter it as the ones this location's composer really read, not
    as the whole library: a prop created or re-imaged elsewhere leaves this
    tag alone. A 200 carries the tag its payload was stored under.
    ``Cache-Control: no-cache`` — always revalidate, never serve a scene from
    the browser cache without asking.

    ``plates`` covers the DECLARED storeys only since "Ein Boden" E5a. Storey 0
    is the terrain: its height is ``h_final`` and its material is the layer
    bake (``GET /play/terrain-layers``), so what travels here for it is
    ``floor_plan`` — one entry per level-0 room with its polygon, its floor
    kind and, for a room that stands on painted water, a ``map_water``
    REFERENCE (``{area_id, kind}``, derived by containment, never stored — a
    room owns no water since W1).

    404 = nothing to compose (no building outline, no room with a layout and
    no building model) — that is the legacy auto-grid case, the client keeps
    rendering the location procedurally as before."""
    from fastapi.responses import JSONResponse, Response
    from app.models.world import get_location_by_id
    from app.core.scene_recipe import scene_and_etag, scene_etag
    from app.core.http_files import etag_matches
    loc = get_location_by_id(location_id)
    if not loc:
        raise HTTPException(status_code=404, detail="Location not found")
    # The same spelling as the file routes (``http_files.etag_file_response``):
    # a quoted tag, ``no-cache`` on both answers, and a plain comparison —
    # nothing here issues a weak tag, so nothing has to parse one.
    fingerprint = scene_etag(loc, location_id)
    etag = f'"{fingerprint}"'
    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers={"ETag": etag,
                                                  "Cache-Control": "no-cache"})
    payload, fingerprint = scene_and_etag(loc, location_id, fingerprint)
    if payload is None:
        raise HTTPException(status_code=404, detail="No scene")
    return JSONResponse(payload, headers={"ETag": f'"{fingerprint}"',
                                          "Cache-Control": "no-cache"})


@router.get("/play/locations/{location_id}/items")
def play_location_items(location_id: str, request: Request, user=Depends(get_current_user)):
    """Per-viewer world-placeable items lying at ``location_id`` (pure read).

    Returns only placeable entries with a stored anchor that are visible to the
    active avatar via ``placement_seen_by`` (never writes discovery rows).
    """
    from fastapi.responses import Response
    from app.core.http_files import etag_matches
    from app.core.item_world import build_items_payload, items_etag
    from app.models.account import get_active_character
    from app.models.character import get_character_language
    from app.models.world import get_location_by_id

    loc = get_location_by_id(location_id)
    if not loc:
        raise HTTPException(status_code=404, detail="Location not found")
    viewer = (get_active_character() or "").strip()
    lang = (get_character_language(viewer) or "de") if viewer else "de"
    etag = f'"{items_etag(loc, viewer, lang)}"'
    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers={"ETag": etag,
                                                  "Cache-Control": "no-cache"})
    payload = build_items_payload(loc, viewer, lang)
    resp = _json_off_loop(payload)
    resp.headers["ETag"] = etag
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@router.get("/play/section-art")
def play_section_art(request: Request, _user=Depends(get_current_user)):
    """The section view's drawings packages ship (capability ``section_view.art``,
    contract § A1.10): ``{"version", "channels", "parts"}``, cleaned to the schema.
    Any signed-in user may read it; ETag = content hash, 304 when unchanged."""
    from fastapi.responses import JSONResponse, Response
    from app.core.http_files import etag_matches
    from app.core.section_art import etag as _art_etag, payload as _art_payload

    body = _art_payload()
    tag = f'"{_art_etag(body)}"'
    if etag_matches(request.headers.get("if-none-match"), tag):
        return Response(status_code=304, headers={"ETag": tag, "Cache-Control": "no-cache"})
    return JSONResponse(body, headers={"ETag": tag, "Cache-Control": "no-cache"})


@router.post("/play/scene-preview")
async def play_scene_preview(request: Request, _=Depends(require_admin)):
    """The same payload for an UNSAVED location draft (contract § B3) — the
    Game-Admin floor-plan preview renders from the same composer as the 3D
    client instead of reimplementing the geometry. Body = a location entry
    ({id?, map3d, rooms:[{id, name, layout}], building_model_file?,
    model_placements?}); nothing is persisted.

    The draft runs through the world editor's own sanitizers first — no
    unchecked user payload reaches the composer. With a known ``id`` the
    stored model metas (scale anchor, orientation fixes, width_m) are pulled
    in, so the preview matches what the client will see."""
    import asyncio
    data = await request.json()
    return await asyncio.to_thread(_play_scene_preview_sync, _, data)


def _play_scene_preview_sync(_, data: Any):
    """The blocking body of ``play_scene_preview`` — runs in the threadpool."""
    from app.models.world import get_location_by_id
    from app.core.scene_recipe import compose_scene, scene_inputs
    from app.core.surface_textures import library_kinds
    from app.core.map3d_sanitize import _sanitize_map3d, _sanitize_rooms_layout
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    rooms = [{"id": str(r.get("id") or ""),
              "name": r.get("name") or "",
              "layout": r.get("layout")}
             for r in (data.get("rooms") or []) if isinstance(r, dict)]
    draft = {
        "id": str(data.get("id") or ""),
        # The ground outside is part of the draft: an edited terrain must
        # change the preview's ground plate, or the editor would show one
        # ground and the client another — the very split § 5 closes.
        "terrain": str(data.get("terrain") or "").strip(),
        "map3d": _sanitize_map3d(data.get("map3d")),
        "rooms": _sanitize_rooms_layout(rooms),
    }
    known = bool(draft["id"] and get_location_by_id(draft["id"]))
    plan_width_m, building_meta, room_metas = scene_inputs(
        draft, draft["id"] if known else "",
        building_model_file=str(data.get("building_model_file") or "").strip(),
        # The preview DRAWS and never walks (Minor 10): nothing on this route
        # samples a lattice, so the hundreds of kilobytes per room stay on
        # disk. The 3D client's scene route keeps them — that one is walked.
        with_surface=False)
    # The unsaved placement of the shown models: {"": the building's fields, "<room id>": a room's}.
    placements = data.get("model_placements") or {}
    if not isinstance(placements, dict):
        raise HTTPException(status_code=400, detail="model_placements must be an object")
    from app.core.location_model3d import PlacementError, placed_meta
    try:
        for room_id, fields in placements.items():
            meta = room_metas.get(room_id) if room_id else building_meta
            if not meta:
                continue
            placed = placed_meta(meta, fields, room=bool(room_id))
            if placed.get("rotation") != meta.get("rotation"):
                placed.pop("water", None)       # it was found on the model as it stood
            if room_id:
                room_metas[room_id] = placed
            else:
                building_meta = placed
    except PlacementError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return compose_scene(draft, plan_width_m=plan_width_m,
                         building_meta=building_meta, room_metas=room_metas,
                         surface_kinds=library_kinds())


def _party_block(avatar: str):
    """The avatar's party status for the UI (None when outside a party)."""
    try:
        from app.core.party_engine import get_party_of
        p = get_party_of(avatar)
        if not p:
            return None
        return {"role": p["role"], "leader": p["leader"], "members": p["members"]}
    except Exception:
        return None


@router.post("/play/party/respond")
async def play_party_respond(request: Request, user=Depends(get_current_user)):
    """The avatar explicitly accepts or declines a party invitation."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_party_respond_sync, user, body)


def _play_party_respond_sync(user, body: Any):
    """The blocking body of ``play_party_respond`` — runs in the threadpool."""
    from app.models.account import get_active_character
    from app.core.party_engine import get_invite, resolve_pending_invite
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    invite_id = str(body.get("invite_id") or "").strip() if isinstance(body, dict) else ""
    accept = body.get("accept") if isinstance(body, dict) else None
    if not isinstance(accept, bool):
        raise HTTPException(status_code=400, detail="accept must be a boolean")
    if not invite_id:
        raise HTTPException(status_code=400, detail="invite_id required")
    inv = get_invite(invite_id)
    # Only the invitation's own recipient may answer it.
    if not inv or inv.get("invitee") != avatar:
        raise HTTPException(status_code=404, detail="invite not found")
    res = resolve_pending_invite(invite_id, accept)
    return {"ok": res.get("status") in ("accepted", "declined"), **res}


@router.post("/play/party/leave")
def play_party_leave(user=Depends(get_current_user)):
    """Leave the avatar's party; a leader leaving disbands it."""
    from app.models.account import get_active_character
    from app.core.party_engine import leave_party, clear_invites_for
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    res = leave_party(avatar)
    try:
        clear_invites_for(avatar)
    except Exception:
        pass
    return {"ok": res.get("status") == "ok", **res}


@router.post("/play/party/invite")
async def play_party_invite(request: Request, user=Depends(get_current_user)):
    """The avatar invites a present character into its party."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_party_invite_sync, body)


def _play_party_invite_sync(body: Any) -> Dict[str, Any]:
    """The blocking body of ``play_party_invite`` — runs in the threadpool.

    The invitation rules are the party package's (provider
    ``play.party_invite``, docs/skill-core-api.md): the same ones its
    InviteToParty verb applies. The skill gate (block rules, costs) is the
    skill behind the player action ``party_invite``, like ``/play/interact``.
    Answers ``{"ok", "status", "invite_id"}`` — status "pending" while the
    invitee decides (an NPC is asked at once, a player sees the question),
    "accepted"/"declined" when it was settled immediately. 404 without the
    package, 409 with a readable reason for every refusal.
    """
    from app.core.dependencies import get_skill_manager
    from app.core.hooks import get_provider
    from app.core.i18n import t
    from app.core.skill_gate import blocked_reason, charge
    from app.models.character import get_character_language
    avatar = _require_avatar()
    target = str(body.get("target") or "").strip() if isinstance(body, dict) else ""
    if not target:
        raise HTTPException(status_code=400, detail="target required")
    lang = get_character_language(avatar) or "de"
    invite = get_provider("play.party_invite")
    skill = next((s for s in get_skill_manager().skills
                  if getattr(s, "PLAYER_ACTION", "") == "party_invite"), None)
    if invite is None or skill is None:
        raise HTTPException(status_code=404,
                            detail=t("Party invitations are not available.", lang))
    gated = blocked_reason(avatar, skill.SKILL_ID)
    if gated:
        raise HTTPException(status_code=409, detail=gated)
    res = invite(avatar, target) or {}
    if res.get("status") == "refused" or not res.get("invite_id"):
        message = res.get("message") or "The invitation could not be saved."
        raise HTTPException(status_code=409,
                            detail=t(message, lang).replace("{name}", target))
    charge(avatar, skill.SKILL_ID)
    return {"ok": True, "status": res["status"], "invite_id": res["invite_id"]}


@router.post("/play/party/cancel")
async def play_party_cancel(request: Request, user=Depends(get_current_user)):
    """The avatar takes back its own open party invitation."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_party_cancel_sync, body)


def _play_party_cancel_sync(body: Any) -> Dict[str, Any]:
    """The blocking body of ``play_party_cancel`` — only the invitation's
    own inviter may take it back (someone else's invitation is a 404, like
    ``/play/interact/cancel``). Answers ``{"ok", "status"}``: ``ok`` with
    status "withdrawn"; otherwise the invitation's status when it was
    answered or closed in the meantime."""
    from app.core.party_engine import get_invite, withdraw_invite
    avatar = _require_avatar()
    invite_id = str(body.get("invite_id") or "").strip() if isinstance(body, dict) else ""
    if not invite_id:
        raise HTTPException(status_code=400, detail="invite_id required")
    inv = get_invite(invite_id)
    if not inv or inv.get("inviter") != avatar:
        raise HTTPException(status_code=404, detail="invite not found")
    res = withdraw_invite(invite_id, avatar)
    return {"ok": res.get("status") == "withdrawn", **res}


# ── pair interactions (app/core/interaction_engine.py) ──────────────────
# The avatar's half of the invite/answer shape: it can propose a shared
# action, answer one it was offered, take back its own, and step out of a
# running pair. Everything an NPC does through the InteractWith verb.

@router.get("/play/intents")
def play_intents(user=Depends(get_current_user)):
    """The open plans of the REQUESTING player's avatar for the 3D HUD box.

    Only the avatar the session controls — never another character, and no
    character name in the path to pick one. A spectator (no avatar) gets an
    empty list, the same shape ``/play/scene`` answers with. Labels are built
    server-side in the avatar's language (the server owns the calendar); see
    :func:`app.models.intents.player_plans` for the match, the hidden
    descriptions of foreign plans and the order.
    """
    from app.models.account import get_active_character
    from app.models.character import get_character_language
    from app.models.intents import player_plans
    avatar = (get_active_character() or "").strip()
    if not avatar:
        return {"avatar": "", "intents": []}
    lang = get_character_language(avatar) or "de"
    return {"avatar": avatar, "intents": player_plans(avatar, lang)}


@router.get("/play/interact/options")
def play_interact_options(user=Depends(get_current_user)):
    """The two-person actions this world can actually play — the catalog
    poses that have a complete pair clip. Empty list = the UI offers nothing.

    Also empty when no package supplies the ``pair_verb_name`` capability:
    without the verb an NPC has no way to agree, so proposing a pair would
    be an offer nobody could ever accept.

    ``blocked`` is why the avatar cannot propose any of them right now — a
    block rule or a cost shortfall on the pair verb (``skill_gate``), the
    same check ``/play/interact`` refuses with; "" = free to ask.
    """
    from app.core.hooks import get_provider
    from app.core.interaction_engine import offered_partner_poses
    if not get_provider("pair_verb_name"):
        return {"poses": []}
    from app.core.pose_catalog import pose_label
    from app.models.character import get_character_language
    from app.models.account import get_active_character
    avatar = get_active_character() or ""
    lang = get_character_language(avatar)
    poses = offered_partner_poses(avatar)
    partners = _pair_partners(avatar) if avatar else []
    return {"poses": [{"key": k, "kind": kind, "label": pose_label(k, lang)}
                      for k, kind in poses],
            "blocked": _interact_blocked(avatar) if avatar else "",
            # Per present character and pose: the clothes still in the way of the clip's contact, worded for
            # the player ({partner: {pose key: text}}; only blocked pairs are listed).
            "clothing": _pair_clothing(avatar, partners, poses, lang),
            # {partner: [pose key]}: what a package rules out for that character entirely; the UI leaves it out.
            "not_offered": _pair_not_offered(avatar, partners, poses)}


def _pair_partners(avatar: str) -> List[str]:
    """Every other character in the avatar's room ([] out in the open)."""
    from app.models.character import (get_character_current_location, get_character_current_room,
                                      list_available_characters)
    loc = get_character_current_location(avatar) or ""
    if not loc:
        return []
    room = get_character_current_room(avatar) or ""
    return [name for name in list_available_characters()
            if name != avatar and get_character_current_location(name) == loc
            and (get_character_current_room(name) or "") == room]


def _pair_not_offered(avatar: str, partners: List[str], poses) -> Dict[str, List[str]]:
    """``{partner: [pose key]}`` of the free pair poses a package does not offer with that partner
    (``participation.offered``); partners without one are left out."""
    from app.core.participation import offered
    out = {name: [key for key, _kind in poses if not offered("pose", key, [avatar, name])] for name in partners}
    return {name: keys for name, keys in out.items() if keys}


def _pair_clothing(avatar: str, partners: List[str], poses, lang: str) -> Dict[str, Dict[str, str]]:
    """``{partner: {pose key: reason}}`` of the free pair poses the clothes in the way of their contact clip
    block (``contact_clothing.refusal``, roles as the start assigns them) for every one of ``partners``.
    Read only."""
    from app.core import contact_clothing
    from app.models.character import get_character_profile
    out: Dict[str, Dict[str, str]] = {}
    profiles = {avatar: get_character_profile(avatar) or {}}
    for name in partners:
        profiles[name] = get_character_profile(name) or {}
        for key, kind in poses:
            refused = contact_clothing.refusal(key, kind=kind, names=[avatar, name], profiles=profiles)
            if refused:
                out.setdefault(name, {})[key] = contact_clothing.player_text(refused["blockers"], lang)
    return out


def _pair_refusal_text(first: str, second: str, pose: str, fallback: str, lang_of: str) -> str:
    """A free pair's refusal for the player: the clothes in the way worded in ``lang_of``'s language when that
    is the reason (``first`` = the initiator, whose clip role assignment the start uses), else ``fallback``."""
    from app.core import contact_clothing
    from app.models.character import get_character_language
    refused = contact_clothing.refusal(pose, [first, second])
    if not refused or refused["message"] != fallback:
        return fallback
    return contact_clothing.player_text(refused["blockers"], get_character_language(lang_of))


def _interact_blocked(avatar: str) -> str:
    """The pair verb's block rule or cost shortfall for the avatar ("" =
    allowed, or no package declares the route)."""
    from app.core.dependencies import get_skill_manager
    from app.core.skill_gate import blocked_reason
    skill = next((s for s in get_skill_manager().skills
                  if getattr(s, "PLAYER_ACTION", "") == "interact"), None)
    return blocked_reason(avatar, skill.SKILL_ID) if skill is not None else ""


def _interact_charge(avatar: str) -> None:
    """Book the pair verb's costs once the avatar's ask or yes went through
    — like the NPC verb, whose successful call pays (``skill_gate.run_tool``)."""
    from app.core.dependencies import get_skill_manager
    from app.core.skill_gate import charge
    skill = next((s for s in get_skill_manager().skills
                  if getattr(s, "PLAYER_ACTION", "") == "interact"), None)
    if skill is not None:
        charge(avatar, skill.SKILL_ID)


@router.post("/play/interact")
async def play_interact(request: Request, user=Depends(get_current_user)):
    """The avatar proposes a shared action to a present character — or
    starts it without asking (``consent`` "react")."""
    import asyncio
    body = await request.json() or {}
    return await asyncio.to_thread(_play_interact_sync, body)


def _play_interact_sync(body: Dict[str, Any]) -> Dict[str, Any]:
    """The blocking body of ``play_interact`` — runs in the threadpool.

    Answers ``{"ok", "status"}``: "started" when the partner had already
    asked for the same thing (the avatar's proposal is then its consent),
    otherwise "asked". 400 on an unknown pose or ``consent``, 409 with the
    engine's reason when the two cannot pair up at all.

    ``consent`` (``interaction_engine.CONSENTS``, default "ask") is how the
    pair begins, like a furniture pair run: "ask" puts the question below;
    "react" starts it without one (``interaction_engine.start_without_asking``)
    and answers "reacting" while the partner's reaction is out, else
    "started" / "approaching" — a pair that cannot start is a 409.

    An "asked" carries how the question stands the moment it was recorded:
    a temporary NPC answers SYNCHRONOUSLY inside ``create_invite`` (the
    interact package's hook), so the row can already be accepted or dead
    before this returns. ``invite_status`` is that row's own status and
    ``answered`` says the question is no longer open — without them the UI
    would keep waiting for an answer that was given.
    """
    from app.core import interaction_engine as IE
    avatar = _require_avatar()
    partner = str(body.get("partner") or "").strip()
    pose = str(body.get("pose") or body.get("action") or "").strip().lower()
    if not partner or not pose:
        raise HTTPException(status_code=400, detail="partner and pose required")
    if pose not in dict(IE.partner_poses()):
        raise HTTPException(status_code=400, detail="not a two-person action")
    consent = body.get("consent", "ask")
    if consent not in IE.CONSENTS:
        raise HTTPException(status_code=400, detail="consent must be 'ask' or 'react'")
    # The NPC's verb runs through the skill gate; the avatar's route does too
    # (block rules, costs — asking and answering alike). A plain string
    # detail: the panel shows it as it is.
    gated = _interact_blocked(avatar)
    if gated:
        raise HTTPException(status_code=409, detail=gated)
    # The partner asked first: the avatar's proposal IS its acceptance —
    # the same brake the verb applies between two NPCs.
    open_ask = IE.find_pending_invite(partner, avatar, pose)
    if open_ask:
        res = IE.resolve_invite(open_ask["invite_id"], True)
        if res.get("status") not in ("started", "approaching"):
            raise HTTPException(status_code=409, detail=_pair_refusal_text(
                partner, avatar, pose, res.get("reason") or res.get("status"), avatar))
        _interact_charge(avatar)
        return {"ok": True, "status": res["status"], "partner": partner,
                "pose": pose}
    if consent == "react":
        res = IE.start_without_asking(avatar, partner, pose)
        if res["status"] not in ("reacting", "started", "approaching"):
            raise HTTPException(status_code=409, detail=_pair_refusal_text(
                avatar, partner, pose, res.get("reason") or res["status"], avatar))
        _interact_charge(avatar)
        return {"ok": True, "status": res["status"], "partner": partner, "pose": pose,
                "invite_id": res.get("invite_id", "")}
    blocked = IE.check_can_pair(avatar, partner, pose)
    if blocked:
        raise HTTPException(status_code=409, detail=_pair_refusal_text(avatar, partner, pose, blocked, avatar))
    # Another pose for the free pair the two already play with consent: the
    # consent carries and it switches in place without a question — the
    # free-pose twin of the furniture switch (switch_consent_carries).
    if IE.switch_consent_carries(avatar, partner, pose):
        try:
            IE.start_interaction(avatar, partner, pose)
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e))
        _interact_charge(avatar)
        return {"ok": True, "status": "started", "partner": partner, "pose": pose,
                "consent_carried": True}
    # create_invite emits ``interaction.invited``; the package that owns the
    # pair verb gives an NPC invitee its turn. Nothing to do here.
    invite_id = IE.create_invite(avatar, partner, pose)
    if not invite_id:
        raise HTTPException(status_code=409, detail="could not ask")
    _interact_charge(avatar)
    row = IE.get_invite(invite_id) or {}
    invite_status = str(row.get("status") or "")
    out = {"ok": True, "status": "asked", "partner": partner, "pose": pose,
           "invite_status": invite_status}
    if invite_status and invite_status != "pending":
        out["answered"] = True
    return out


@router.post("/play/interact/respond")
async def play_interact_respond(request: Request, user=Depends(get_current_user)):
    """The avatar answers a shared action it was offered."""
    import asyncio
    body = await request.json() or {}
    return await asyncio.to_thread(_play_interact_respond_sync, body)


def _play_interact_respond_sync(body: Dict[str, Any]) -> Dict[str, Any]:
    """The blocking body of ``play_interact_respond``.

    A "no" is an answer, not an error: the inviter is bumped so it reacts in
    character. A "yes" that the geometry refuses comes back as 409 with the
    engine's own reason — "Kira is too far away" is a sentence the player
    can act on.
    """
    from app.core import interaction_engine as IE
    from app.core.agent_loop import get_agent_loop
    avatar = _require_avatar()
    invite_id = str(body.get("invite_id") or "").strip()
    accept = bool(body.get("accept"))
    if not invite_id:
        raise HTTPException(status_code=400, detail="invite_id required")
    inv = IE.get_invite(invite_id)
    if not inv or inv.get("invitee") != avatar:
        raise HTTPException(status_code=404, detail="invite not found")
    # A yes uses the pair verb (block rules, costs); a no is always possible.
    gated = _interact_blocked(avatar) if accept else ""
    if gated:
        raise HTTPException(status_code=409, detail=gated)
    res = IE.resolve_invite(invite_id, accept)
    if res["status"] == "not_found":
        raise HTTPException(status_code=404, detail="invite not found")
    if res["status"] == "cannot":
        raise HTTPException(status_code=409, detail=_pair_refusal_text(
            inv["inviter"], avatar, inv["pose_key"], res.get("reason") or "cannot", avatar))
    if accept and res["status"] in ("started", "approaching"):
        _interact_charge(avatar)
    if res["status"] == "approaching":
        # Yes was said and the walk has begun — not a refusal, so not a 409.
        return {"ok": True, "status": "approaching", "partner": inv["inviter"],
                "pose": inv["pose_key"]}
    if res["status"] == "declined":
        try:
            from app.core.pose_catalog import pose_label
            from app.models.character import get_character_language
            label = pose_label(inv["pose_key"], get_character_language(avatar))
            get_agent_loop().bump(
                inv["inviter"],
                hint=(f"{avatar} does not feel like {label} with you "
                      f"right now. React in character."))
        except Exception as e:
            logger.debug("decline bump failed: %s", e)
    return {"ok": True, "status": res["status"], "partner": inv["inviter"],
            "pose": inv["pose_key"]}


@router.post("/play/interact/cancel")
async def play_interact_cancel(request: Request, user=Depends(get_current_user)):
    """The avatar takes back its own open proposal."""
    import asyncio
    body = await request.json() or {}
    return await asyncio.to_thread(_play_interact_cancel_sync, body)


def _play_interact_cancel_sync(body: Dict[str, Any]) -> Dict[str, Any]:
    """The blocking body of ``play_interact_cancel`` — the avatar's own
    proposal, or an agreed approach it is part of (the NPC walking over to
    it); never someone else's open question. The walking avatar's client
    names its approach by ``order_id`` instead (it gives the approach up
    by walking off; the invitation id never reaches it, plan E5)."""
    from app.core import interaction_engine as IE
    avatar = _require_avatar()
    invite_id = str(body.get("invite_id") or "").strip()
    order_id = str(body.get("order_id") or "").strip()
    if not invite_id and order_id:
        from app.core import pair_orders
        invite_id = pair_orders.walk_invite_of(avatar, order_id)
        if not invite_id:
            raise HTTPException(status_code=404, detail="invite not found")
    if not invite_id:
        raise HTTPException(status_code=400, detail="invite_id required")
    inv = IE.get_invite(invite_id)
    if not inv or not (inv.get("inviter") == avatar
                       or (inv.get("invitee") == avatar and inv.get("status") == "approaching")):
        raise HTTPException(status_code=404, detail="invite not found")
    return {"ok": IE.cancel_invite(invite_id) or IE.dismiss_answer(invite_id, avatar)}


@router.post("/play/interact/end")
def play_interact_end(user=Depends(get_current_user)):
    """The avatar steps out of the pair it is in (both are released)."""
    from app.core.interaction_engine import end_interaction
    avatar = _require_avatar()
    return {"ok": end_interaction(avatar, reason="avatar")}


def _scene_answer(result: Dict[str, Any]) -> Dict[str, Any]:
    """``{ok, reason}`` of a pose_scene call as HTTP: a refusal is 403 for an
    outsider, 409 otherwise — the same mapping as the furniture run routes."""
    if not result.get("ok"):
        raise HTTPException(status_code=403 if result.get("reason") == "not_participant" else 409,
                            detail=result)
    return result


@router.post("/play/interact/hold")
async def play_interact_hold(request: Request, user=Depends(get_current_user)):
    """The avatar holds its own gauge back in its free pair scene (or lets
    go) — ``{scene_id, hold}`` (schnittstellen-3d § A8c, pose_scene.hold)."""
    import asyncio
    from app.core import pose_scene
    body = await request.json() or {}
    scene_id, hold = body.get("scene_id"), body.get("hold")
    if not isinstance(scene_id, str) or not scene_id or not isinstance(hold, bool):
        raise HTTPException(status_code=400, detail="scene_id (string) and hold (boolean) required")
    avatar = _require_avatar()
    return _scene_answer(await asyncio.to_thread(pose_scene.hold, scene_id, avatar, hold))


@router.post("/play/interact/alt")
async def play_interact_alt(request: Request, user=Depends(get_current_user)):
    """The avatar plays an alt half of its role in its free pair scene
    (``""`` = its own half) — ``{scene_id, alt}`` (§ A8a, pose_scene.set_alt)."""
    import asyncio
    from app.core import pose_scene
    body = await request.json() or {}
    scene_id, alt = body.get("scene_id"), body.get("alt")
    if not isinstance(scene_id, str) or not scene_id or not isinstance(alt, str):
        raise HTTPException(status_code=400, detail="scene_id and alt (strings) required")
    avatar = _require_avatar()
    result = await asyncio.to_thread(pose_scene.set_alt, scene_id, avatar, alt)
    if result.get("blockers"):
        # The clothes in the way of the alt half's contact, worded for the player.
        from app.core.contact_clothing import player_text
        from app.models.character import get_character_language
        result = dict(result, reason_text=player_text(result["blockers"], get_character_language(avatar)))
    return _scene_answer(result)


@router.post("/play/scene/readouts")
async def play_scene_readouts(request: Request, user=Depends(get_current_user)):
    """A 3D client's channel readouts of a running scene (§ A8a,
    ``pose_scene.report_readouts``): ``{scene_id, readouts: [{receiver,
    channel, entering, insertion_of_depth, part_radius_m, rest_radius_m,
    depth_m, reaches}]}`` -> ``{accepted: n}``. A report the user may not
    make (its avatar does not watch the scene, and it is no admin), of a scene
    that does not run, or too soon after the last one of a key is dropped
    silently — 200 with ``accepted`` 0, never 403. Measurements, not a
    character mutation: a spectator without an avatar (an admin) reports too."""
    import asyncio
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="JSON body required")
    return await asyncio.to_thread(_play_scene_readouts_sync, user, body)


def _play_scene_readouts_sync(user: Dict[str, Any], body: Any) -> Dict[str, Any]:
    from app.core import pose_scene
    from app.models.account import get_active_character
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="JSON object required")
    scene_id, rows = body.get("scene_id"), body.get("readouts")
    if not isinstance(scene_id, str) or not scene_id or not isinstance(rows, list):
        raise HTTPException(status_code=400, detail="scene_id (string) and readouts (list) required")
    viewer = (get_active_character() or "").strip()
    admin = (user or {}).get("role") == "admin"
    return {"accepted": pose_scene.report_readouts(scene_id, rows, viewer=viewer, admin=admin)}


# How long the delayed silence check waits for the room's respond turns
# (SYSTEM seconds). Long enough for a slow chat model plus a queued chime,
# short enough that the narration still belongs to the same beat.
_SILENCE_CHECK_TIMEOUT_S = 90.0


async def _storyteller_fallback(actor: str, text: str, location_id: str,
                                room_id: str, volume: str) -> None:
    """Storyteller fallback (plan-room-conversation, option 3): if no present
    character reacts to an avatar utterance (e.g. alone with a bear), the
    storyteller steps in and narrates the surroundings/consequence. The narration
    lands as a storyteller perception in the stream (appears in the next /play/scene).

    Volume determines reach: shouting narrates location-wide (scope=location),
    otherwise in the current room (scope=here), matching utterance hearing.
    """
    try:
        from app.core.act_engine import perform_act
        # perform_act writes narration + event verdict ITSELF as the
        # storyteller line into the stream (act_engine._record_act_to_stream)
        # — no second record_utterance here or entries duplicate.
        scope = "location" if volume == "shout" else "here"
        await perform_act(actor, text, scope)
        logger.info("Storyteller fallback narrated for %s (scope=%s)", actor, scope)
    except Exception as e:  # noqa: BLE001
        logger.warning("storyteller fallback failed: %s", e)


async def _storyteller_after_silence(actor: str, text: str, location_id: str,
                                     room_id: str, volume: str,
                                     after_utterance_id: int,
                                     watch: "list | None" = None) -> None:
    """Delayed storyteller fallback (R1 / A9-rest): characters WERE present,
    but did every one of them stay silent?

    A respond turn that answers ``SKIP`` records no utterance at all, so an
    avatar line into a room full of silent characters used to vanish. This
    waits until the room's respond turns have settled, then asks the pure
    rule in ``silence_check`` whether the room really stayed silent — and only
    then lets the storyteller narrate.

    On timeout NOTHING is narrated: a turn still running may yet answer, and a
    late storyteller line on top of it reads as a double reaction. Silence is
    the cheaper mistake. Fire-and-forget like the immediate fallback — every
    error is logged, none is raised.
    """
    import asyncio
    try:
        from app.core.agent_loop import get_agent_loop
        from app.core.silence_check import should_narrate_silence
        from app.models import perception_store
        loop = get_agent_loop()
        # room_key reads the actor's position when there is no location.
        key = await asyncio.to_thread(loop.room_key, location_id, room_id, actor)
        settled = await loop.wait_room_responds_settled(
            key, timeout_s=_SILENCE_CHECK_TIMEOUT_S, names=watch)
        if not settled:
            logger.debug("silence check for %s skipped — responds still pending", actor)
            return
        rows = await asyncio.to_thread(perception_store.get_room_utterances_since,
                                       location_id, room_id, after_utterance_id)
        if not should_narrate_silence(rows, actor, STORYTELLER_SPEAKER):
            return
        logger.info("Storyteller silence check: nobody answered %s in %s/%s",
                    actor, location_id, room_id)
        await _storyteller_fallback(actor, text, location_id, room_id, volume)
    except Exception as e:  # noqa: BLE001
        logger.warning("storyteller silence check failed: %s", e)


SAY_INTERCEPT_CAPABILITY = "play.say_intercept"


def _run_say_intercepts(*, avatar: str, content: str, volume: str,
                        addressees: List[str], location_id: str,
                        room_id: str) -> Optional[Dict[str, Any]]:
    """Offer the avatar's message to every ``play.say_intercept`` provider.

    Providers run in registration order with the same keywords; the first
    answer ``{"consumed": True, "result": {...}}`` wins and its ``result``
    (``{}`` when missing) is returned. ``None`` = nobody consumed it, the
    message goes the ordinary way. A raising provider is logged and skipped.
    Blocking — the async route calls it through ``asyncio.to_thread``.
    """
    from app.core import hooks
    for fn in hooks.get_providers(SAY_INTERCEPT_CAPABILITY):
        try:
            answer = fn(avatar=avatar, content=content, volume=volume,
                        addressees=list(addressees), location_id=location_id,
                        room_id=room_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("say intercept provider %s failed: %s",
                           getattr(fn, "__qualname__", fn), e)
            continue
        if isinstance(answer, dict) and answer.get("consumed"):
            result = answer.get("result")
            return dict(result) if isinstance(result, dict) else {}
    return None


@router.post("/play/say")
async def play_say(request: Request, user=Depends(get_current_user)):
    """Record the avatar's room utterance immediately.

    Addressed characters answer asynchronously through the AgentLoop.
    The POST does not wait for their LLM calls; replies appear on scene polls.
    """
    from app.core.perception import VOLUME_NORMAL, record_utterance
    from app.models.account import get_active_character

    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="body must be a JSON object")
    content = str(body.get("content") or "")
    # Attached image (uploaded id or character-library url). An image alone is a
    # valid message — the avatar can "show" something without saying a word.
    image_id = str(body.get("image_id") or "")
    image_url = str(body.get("image_url") or "")
    photo_filename = str(body.get("photo_filename") or "")
    has_image = bool(image_id or image_url or photo_filename)
    if not content.strip() and not has_image:
        raise HTTPException(status_code=400, detail="content is required")

    # Every read and write of this handler runs in a worker thread: the event
    # loop never opens the world DB (app/core/loop_guard.py). to_thread copies
    # the request context, so the session's active character resolves there.
    import asyncio

    def _resolve_speaker():
        avatar = (get_active_character() or "").strip()
        if not avatar:
            raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
        photo_url = None
        if photo_filename:
            from app.core.scene_photo import resolve_scene_photo
            photo_url = resolve_scene_photo(avatar, photo_filename)
        # Resolve the current place/room + who is reachable once (for the
        # addressee filter, the reaction dispatch and the storyteller fallback).
        loc = room = ""
        present: set = set()
        try:
            from app.core.perception import addressable_for
            from app.models.character import (get_character_current_location,
                                               get_character_current_room)
            loc = get_character_current_location(avatar) or ""
            room = get_character_current_room(avatar) or ""
            # THE one addressability rule: the room when there is one, plus
            # whoever stands within earshot out in the open. Without the second
            # half an avatar on the road could address nobody at all.
            present = set(addressable_for(avatar))
        except Exception as e:  # noqa: BLE001
            logger.debug("play_say location/presence lookup failed: %s", e)
        return avatar, photo_url, loc, room, present

    avatar, _photo_url, loc, room, present = await asyncio.to_thread(_resolve_speaker)
    if photo_filename:
        image_url = _photo_url
        image_id = ""

    raw_addr = body.get("addressees") or []
    addressees = [str(a) for a in raw_addr] if isinstance(raw_addr, list) else []
    volume = str(body.get("volume") or VOLUME_NORMAL).strip()

    # Restrict addressees to who is ACTUALLY reachable: after a location/room
    # change the UI may still send an old selection (characters from the
    # village square while the avatar is long gone into the forest).
    # Addressing the absent is pointless (that is what Phone/TalkTo are for)
    # and produces wrong data.
    _dropped = [a for a in addressees if a and a != avatar and a not in present]
    if _dropped:
        logger.info("play_say: out-of-reach addressees dropped: %s", _dropped)
    addressees = [a for a in addressees if a in present and a != avatar]

    # A package may consume the message before anything is recorded (e.g. a
    # spoken trigger phrase). A consumed message is not broadcast: no
    # utterance, no spell detection, no room reactions.
    if content.strip():
        intercepted = await asyncio.to_thread(
            _run_say_intercepts, avatar=avatar, content=content, volume=volume,
            addressees=addressees, location_id=loc, room_id=room)
        if intercepted is not None:
            return {"ok": True, "intercepted": intercepted}

    # Analyze an attached image before fan-out so listeners see its description.
    # Keep the visible utterance text clean: the thumbnail travels in
    # perception_meta, and only reaction context contains the description.
    # Only an actual image attachment makes this POST wait for analysis.
    img_display_url = ""
    img_block = ""
    if has_image:
        from app.core.chat_prompt import resolve_chat_image, analyze_chat_image_blocking

        def _resolve_image():
            path, display_url = resolve_chat_image(image_id, image_url)
            own_name = ""
            if path:
                # Library picks share the same disclosure semantics as Show in chat.
                from app.models.character import get_character_images_dir
                own_images = get_character_images_dir(avatar).resolve()
                attached = Path(path).resolve()
                if attached.parent == own_images:
                    own_name = attached.name
            return path, display_url, own_name

        img_path, img_display_url, _own_name = await asyncio.to_thread(_resolve_image)
        if img_path:
            if _own_name:
                photo_filename = _own_name
            _vision_agent = next((a for a in addressees if a and a != avatar), "") or avatar
            try:
                _desc = await asyncio.wait_for(
                    asyncio.to_thread(analyze_chat_image_blocking,
                                      img_path, _vision_agent, content),
                    timeout=15) or ""
            except asyncio.TimeoutError:
                logger.warning("play_say: Bild-Analyse Timeout (15s) — fahre ohne Beschreibung fort")
                _desc = ""
            except Exception as _ie:  # noqa: BLE001
                logger.error("play_say: Bild-Analyse fehlgeschlagen: %s", _ie)
                _desc = ""
            img_block = (f"[Bildbeschreibung: {_desc.strip()}]" if _desc.strip()
                         else "[Der Avatar zeigt ein Bild.]")
        else:
            logger.info("play_say: Bild-Anhang nicht auflösbar (id=%s url=%s)", image_id, image_url)
            img_display_url = ""

    # Detect a spell directed at the first addressee, execute its effects and
    # give the target a narrative hint for its response.
    spell = None
    # Spell detection has NO model routed while the avatar carries spell items:
    # `detect_and_cast` then fails silently (`resolve_llm` returns None, the
    # except below swallows it) and the incantation lands in the room as plain
    # words. Without this flag the player is left guessing why nothing happens
    # — the 1:1 chat path has warned about it since `chat.py:794`, /play did not
    # (A3 of plan-room-conversation-ergaenzungsplan.md).
    spell_routing_missing = False
    spell_target = next((a for a in addressees if a and a != avatar), "")
    if spell_target and content.strip():
        try:
            from app.core.spell_engine import (
                build_spell_catalog, detect_and_cast, has_spell_detect_routing)
            if await asyncio.to_thread(
                    lambda: bool(build_spell_catalog(avatar))
                    and not has_spell_detect_routing(avatar)):
                spell_routing_missing = True
                logger.warning(
                    "play_say: no LLM routed for spell_detect — %s carries spell "
                    "items, no cast can run", avatar)
            spell = await asyncio.to_thread(detect_and_cast, avatar, spell_target, content, volume)
            if spell and spell.get("hint"):
                logger.info("play_say: spell %s by %s on %s — %s",
                            spell.get("spell_id"), avatar, spell_target,
                            "SUCCESS" if spell.get("success") else "FAIL")
        except Exception as e:  # noqa: BLE001
            logger.debug("play_say spell detect failed: %s", e)

    # Replace raw spell words with chat_substitute so the target reacts to the
    # effect rather than the incantation. Show the result as a storyteller line
    # and pass its hint to the target. detect_and_cast already applied effects,
    # teleport anchors, items, mode and cast_activity.
    _is_spell = bool(spell and spell.get("hint"))
    say_content = ((spell.get("chat_substitute") or "").strip() or content) if _is_spell else content

    # Record the avatar utterance, or the spell's narrative substitute.
    # Carry an image URL in perception_meta for the scene thumbnail;
    # the visible text remains unchanged.
    _pmeta = {"image_url": img_display_url} if img_display_url else None
    _hint = (spell.get("hint") or "").strip() if _is_spell else ""

    def _record():
        uid = record_utterance(speaker=avatar, content=say_content, volume=volume,
                               addressees=addressees, source="play",
                               perception_meta=_pmeta)
        if uid and photo_filename:
            from app.core.scene_photo_watch import reveal_photo
            reveal_photo(avatar, photo_filename)
        # Make the spell result (success_/fail_text) visible as a storyteller
        # line. location_id explicit — the storyteller has no own location;
        # the anchor gives it the caster's point, without which the line
        # reaches nobody out in the open (it has no circle of its own).
        if _hint:
            record_utterance(speaker=STORYTELLER_SPEAKER, content=_hint, volume=VOLUME_NORMAL,
                             location_id=loc, room_id=room, source="spell",
                             anchor=avatar)
        return uid

    uid = await asyncio.to_thread(_record)

    # Dispatch addressed mandatory replies and optional bystander chimes.
    # Spell targets react to chat_substitute plus the effect hint, not raw
    # incantations. An ordinary spoken party invitation is answered through
    # the normal NPC turn with a JoinParty tool call on explicit acceptance.
    reactions = {"obligatory": [], "chime": []}
    try:
        from app.core.agent_loop import get_agent_loop
        hints = {spell_target: spell["hint"]} if (_is_spell and spell_target) else None
        # Prepend the image description for agent reactions while preserving
        # the recorded clean text and thumbnail.
        _react_content = f"{img_block}\n\n{say_content}".strip() if img_block else say_content
        # The awaitable variant: the roster and eligibility reads run in the
        # agent loop's own pool, and everything it bumps is queued on return.
        reactions = await get_agent_loop().dispatch_room_reactions_async(
            speaker=avatar, content=_react_content, volume=volume,
            location_id=loc, room_id=room, addressees=addressees,
            is_avatar=True, hints=hints, utterance_id=uid)
    except Exception as e:  # noqa: BLE001
        logger.warning("play_say dispatch_room_reactions failed: %s", e)

    # If no character answers, the storyteller reacts in the background
    # without blocking POST. Shouting uses location-wide scope.
    #    A wind-down closer counts as a speaker too: the dispatcher hands the
    #    room to ONE character for a farewell beat, so the immediate fallback
    #    must not narrate over it — that case goes through the delayed check.
    _speakers = list(reactions.get("obligatory") or []) + \
        list(reactions.get("chime") or []) + \
        list(reactions.get("winddown") or [])
    if not _speakers:
        try:
            asyncio.create_task(_storyteller_fallback(avatar, content, loc, room, volume))
        except Exception as e:  # noqa: BLE001
            logger.debug("play_say storyteller fallback schedule failed: %s", e)
    elif uid:
        # 4b) Characters ARE present (R1): they may still all stay silent —
        #     a respond turn answering SKIP records no utterance. The check
        #     runs DELAYED, after the room's respond turns settled; only then
        #     is silence real. Needs the utterance id as the marker of "since
        #     when", so without one there is nothing to compare against.
        try:
            _watch = _speakers
            asyncio.create_task(_storyteller_after_silence(
                avatar, content, loc, room, volume, uid, _watch))
        except Exception as e:  # noqa: BLE001
            logger.debug("play_say silence check schedule failed: %s", e)

    return {"ok": uid is not None, "utterance_id": uid,
            "bumped": reactions.get("obligatory", []),
            "chimed": reactions.get("chime", []),
            "spell_routing_missing": spell_routing_missing,
            "spell": {
                "spell_id": spell.get("spell_id") or "",
                "spell_name": spell.get("spell_name") or spell.get("spell_id") or "",
                "target": spell_target,
                "success": bool(spell.get("success")),
                "delivered_item_name": spell.get("delivered_item_name") or "",
                "teleport": spell.get("teleport") or {},
            } if _is_spell else None}


@router.get("/play/self")
def play_self(user=Depends(get_current_user)):
    """Avatar state (B tier 1): mood, activity, stat bars, conditions,
    current outfit and control options in one call."""
    from app.models.account import get_active_character
    empty = {"avatar": "", "mood": "", "activity": "", "status_effects": {},
             "stat_boosts": {}, "bar_meta": {}, "conditions": [], "outfit": "", "profile_image": "",
             "outfit_sets": [], "stat_changes": [], "stat_bands": {}}
    avatar = (get_active_character() or "").strip()
    if not avatar:
        return empty
    from app.models.character import (get_character_current_feeling,
                                      get_effective_activity,
                                      get_character_outfits,
                                      get_character_profile_image)
    out = dict(empty, avatar=avatar)
    out["mood"] = get_character_current_feeling(avatar) or ""
    out["activity"] = get_effective_activity(avatar) or ""
    out["profile_image"] = get_character_profile_image(avatar) or ""
    out["expression_version"] = _expr_version(avatar)
    # The HUD's "end" offer: where the free pose goes when it is finished
    # (``POST /play/self/activity`` with ``finish``) — null without one.
    try:
        from app.core.pose_catalog import pose_label
        from app.models.character import get_character_language
        follow = _free_pose_follow(avatar)
        out["follow"] = ({"pose_key": follow,
                          "pose_label": pose_label(follow, get_character_language(avatar))}
                         if follow else None)
    except Exception as e:
        logger.debug("play_self follow offer failed: %s", e)
    try:
        from app.routes.characters import get_status_effects_route
        s = get_status_effects_route(avatar)
        out["status_effects"] = s.get("status_effects", {}) or {}
        out["bar_meta"] = s.get("bar_meta", {}) or {}
        out["stat_boosts"] = s.get("stat_boosts", {}) or {}
    except Exception as e:
        logger.debug("play_self status-effects failed: %s", e)
    try:
        from app.core.character_ops import build_stat_history
        from app.core.stat_hints import stat_bands
        out["stat_changes"] = [
            {key: row[key] for key in ("id", "game_ts", "label", "stat_labels", "changes", "cause") if key in row}
            for row in build_stat_history(avatar, limit=10)["rows"]
        ]
        out["stat_bands"] = {band["key"]: band["label"] for band in stat_bands(avatar)}
    except Exception as e:
        logger.debug("play_self stat feedback failed: %s", e)
    try:
        from app.core.character_ops import build_active_conditions
        out["conditions"] = build_active_conditions(avatar).get("conditions", []) or []
    except Exception as e:
        logger.debug("play_self conditions failed: %s", e)
    try:
        from app.core.outfit_renderer import render_outfit
        out["outfit"] = render_outfit(character_name=avatar).get("full", "") or ""
    except Exception as e:
        logger.debug("play_self outfit render failed: %s", e)
    try:
        out["outfit_sets"] = [{"id": o.get("id", ""), "name": o.get("name", "")}
                              for o in (get_character_outfits(avatar) or [])
                              if o.get("name")]
    except Exception as e:
        logger.debug("play_self outfit_sets failed: %s", e)
    return out


def _state_block(name: str, lang: str = "en") -> dict:
    """Mood + status bars + conditions + profile image of a character (shared
    with the /play/self logic, used by /play/others) — plus the place it holds
    (plan-posen-plaetze.md § 7: the presence list shows "on the armchair"):
    ``place_label`` is the bare label, ``place_phrase`` the finished phrase
    the card prints ("on the sofa" — the server owns the preposition, so no
    client keeps a second table of them) and ``place_group`` the place type;
    all three "" when nothing is held. A place of a group that needs none
    (``needs_place: false``) is not named — "standing on the standing spot"
    tells a card nothing.

    ``interaction`` names the partner of a running pair, so the card can say
    "dancing together with Kira" instead of a pose that reads as a solo one.
    """
    from app.core import places
    from app.models.character import (get_effective_activity,
                                      get_character_current_feeling,
                                      get_character_profile_image)
    blk = {"name": name, "mood": "", "activity": "", "status_effects": {},
           "stat_boosts": {}, "bar_meta": {}, "conditions": [], "profile_image": "",
           "place_label": "", "place_group": "", "place_phrase": "",
           "interaction": None}
    blk["expression_version"] = _expr_version(name)
    try:
        blk["mood"] = get_character_current_feeling(name) or ""
    except Exception:
        pass
    try:
        blk["activity"] = get_effective_activity(name) or ""
    except Exception:
        pass
    try:
        from app.core.pose_catalog import needs_place
        held = places.place_of(name)
        if held and needs_place(held["group"]):
            blk["place_label"] = held["label"]
            blk["place_group"] = held["group"]
            blk["place_phrase"] = places.phrase_for(held)
    except Exception:
        pass
    try:
        from app.core.interaction_engine import get_interaction, members_of
        from app.core.pose_catalog import pose_label
        run = get_interaction(name)
        if run:
            from app.core import pose_scene
            blk["interaction"] = {"members": members_of(run),
                                  "pose_key": run["pose_key"],
                                  "pose_label": pose_label(run["pose_key"], lang),
                                  # the free pair's gauges (pose_scene); a
                                  # furniture run's are on its run row
                                  "meters": (pose_scene.meters(run["id"], name)
                                             if run.get("execution_kind") != "prop_action" else [])}
    except Exception:
        pass
    try:
        blk["profile_image"] = get_character_profile_image(name) or ""
    except Exception:
        pass
    try:
        from app.routes.characters import get_status_effects_route
        s = get_status_effects_route(name)
        blk["status_effects"] = s.get("status_effects", {}) or {}
        blk["bar_meta"] = s.get("bar_meta", {}) or {}
        blk["stat_boosts"] = s.get("stat_boosts", {}) or {}
    except Exception:
        pass
    try:
        from app.core.character_ops import build_active_conditions
        blk["conditions"] = build_active_conditions(name).get("conditions", []) or []
    except Exception:
        pass
    return blk


def _present_characters(avatar: str) -> list:
    """Names of the OTHER characters the avatar can reach right now.

    The ONE presence source of the player surface: /play/others lists them,
    and the give/cast target gate accepts exactly these names. It is
    ``perception.addressable_for`` and nothing else — the room when the avatar
    is inside a location, plus everybody within earshot out in the open, so an
    avatar on the road has a roster instead of an empty panel."""
    if not avatar:
        return []
    from app.core.perception import addressable_for
    return addressable_for(avatar)


def _require_present_target(avatar: str, raw_target) -> str:
    """Gate for every targeted player action: the target must be a character
    the avatar can reach — in its room, or standing within earshot out in the
    open. Exact name match only — no first-/last-name resolution (house
    rule)."""
    target = str(raw_target or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="target required")
    present = _present_characters(avatar)
    if target not in present:
        detail = (f"{target} is not here. You can only reach characters within reach"
                  + (f": {', '.join(present)}." if present else " — and nobody else is here."))
        raise HTTPException(status_code=400, detail=detail)
    return target


@router.get("/play/others")
def play_others(user=Depends(get_current_user)):
    """Read-only state of every other present character, as in /play/self,
    for the Others panel."""
    from app.models.account import get_active_character
    out = {"avatar": "", "characters": []}
    avatar = (get_active_character() or "").strip()
    if not avatar:
        return out
    out["avatar"] = avatar
    try:
        from app.models.character import get_character_language
        lang = get_character_language(avatar)
        out["characters"] = [_state_block(c, lang) for c in _present_characters(avatar)]
        # Relationship of the avatar TO each present character. Built ONCE
        # per request, then looked up per character.
        try:
            from app.core.world_ops import build_relation_map
            relations = build_relation_map(avatar)
            for blk in out["characters"]:
                blk["relation"] = relations.get(blk["name"])
        except Exception as e:
            logger.debug("play_others relations failed: %s", e)
            for blk in out["characters"]:
                blk.setdefault("relation", None)
        # Highlight present members of the avatar's party.
        try:
            from app.core.party_engine import get_party_of
            p = get_party_of(avatar)
            members = {p["leader"], *p["members"]} if p else set()
            for blk in out["characters"]:
                blk["in_party"] = blk["name"] in members
        except Exception:
            pass
    except Exception as e:
        logger.debug("play_others failed: %s", e)
    return out


@router.get("/play/quests")
def play_quests(user=Depends(get_current_user)):
    """The avatar's quest book (quest stage 1, D14): open quests first, then the last ended ones.
    Spoiler-free by construction — see ``app/core/quest_book.py``. Labels are in the avatar's language,
    as ``/play/news`` builds them; without an avatar ``{"avatar": "", "quests": []}``."""
    from app.core.quest_book import build_player_quests
    from app.models.account import get_active_character
    from app.models.character import get_character_language
    avatar = (get_active_character() or "").strip()
    lang = get_character_language(avatar) if avatar else "en"
    return _json_off_loop(build_player_quests(avatar, lang))


@router.get("/play/notices")
def play_notices(user=Depends(get_current_user)):
    """Avatar banner hints (B tier 1): critical local events, active
    movement restrictions and unread notifications."""
    from app.models.account import get_active_character
    out = {"avatar": "", "events": [], "leave_blocked": None,
           "force_warning": None, "notifications": [], "unread_count": 0}
    avatar = (get_active_character() or "").strip()
    if not avatar:
        return out
    out["avatar"] = avatar
    # An active force rule is a hint with an Apply action for the avatar,
    # never an automatically executed command.
    try:
        from app.models.rules import check_force_rules, resolve_force_destination
        force = check_force_rules(avatar)
        if force and force.get("message"):
            go_loc, go_room = resolve_force_destination(avatar, force.get("go_to", "stay"))
            out["force_warning"] = {
                "rule_id": force.get("rule_id", ""),
                "rule_name": force.get("rule_name", ""),
                "message": force.get("message", ""),
                "go_to": force.get("go_to", "stay"),
                "go_to_location_id": go_loc,
                "go_to_room_id": go_room,
                "set_activity": force.get("set_activity", ""),
            }
    except Exception as ex:
        logger.debug("play_notices force failed: %s", ex)
    from app.models.character import (get_character_current_location,
                                      get_character_current_room)
    loc = get_character_current_location(avatar) or ""
    room = get_character_current_room(avatar) or ""
    try:
        from app.models.events import list_events
        crit = []
        for e in (list_events(location_id=loc) or []):
            if e.get("resolved"):
                continue
            cat = (e.get("category") or "").lower()
            if cat in ("danger", "disruption"):
                crit.append({"id": e.get("id", ""), "category": cat,
                             "text": e.get("text", "") or ""})
        out["events"] = crit
    except Exception as ex:
        logger.debug("play_notices events failed: %s", ex)
    try:
        from app.models.rules import check_leave
        ok, reason = check_leave(avatar)
        if not ok:
            out["leave_blocked"] = reason or "blocked"
    except Exception as ex:
        logger.debug("play_notices leave failed: %s", ex)
    try:
        from app.models.notifications import get_notifications, get_unread_count
        items = get_notifications(limit=10, unread_only=True,
                                  character_whitelist=[avatar]) or []
        # _row_to_notification supplies content/type/character, not
        # body/kind/title; the wrong fields leave banners empty.
        out["notifications"] = [{"id": n.get("id"), "kind": n.get("type", ""),
                                 "body": n.get("content", ""),
                                 **({"photo": n.get("metadata", {})}
                                    if n.get("type") == "scene_photo" else {})}
                                for n in items]
        out["unread_count"] = get_unread_count(character_whitelist=[avatar])
    except Exception as ex:
        logger.debug("play_notices notifications failed: %s", ex)
    return out


@router.get("/play/news")
def play_news(user=Depends(get_current_user)):
    """News channel for the avatar: active (unresolved) events at its own
    location + global events, newest first. danger/disruption = "breaking".
    Also ships the world-configured presentation style (modern/newspaper/flyer).

    Each item carries the finished WORLD-time label (``game_label``); an event
    without a game stamp yields "" and is shown without a time. ``created_at``
    stays SYSTEM time and is used for ordering only. ``edition_label`` is the
    current WORLD time for the masthead — the reader lives in the world, so no
    real-world clock appears in this panel.
    """
    from app.models.account import get_active_character
    from app.models.world import get_world_setting
    out = {"avatar": "", "style": get_world_setting("news.style", "modern") or "modern",
           "title": get_world_setting("news.title", "") or "",
           "edition_label": "", "items": []}
    avatar = (get_active_character() or "").strip()
    if not avatar:
        return out
    out["avatar"] = avatar
    try:
        from app.models.character import (get_character_current_location,
                                          get_character_language)
        from app.core.timeutils import game_time
        from app.models.events import event_game_label, list_events
        loc = get_character_current_location(avatar) or ""
        lang = get_character_language(avatar) or "de"
        out["edition_label"] = game_time().display_label(lang)
        items = []
        for e in (list_events(location_id=loc) or []):
            if e.get("resolved"):
                continue
            cat = (e.get("category") or "").lower()
            items.append({
                "id": e.get("id", ""),
                "text": e.get("text", "") or "",
                "category": cat,
                "created_at": e.get("created_at", "") or "",
                "game_label": event_game_label(e, lang),
                "location_id": e.get("location_id") or "",
                "global": e.get("location_id") is None,
                "breaking": cat in ("danger", "disruption"),
            })
        items.sort(key=lambda x: x["created_at"], reverse=True)
        out["items"] = items
    except Exception as ex:
        logger.debug("play_news failed: %s", ex)
    return out


# Core default display order + labels (English source; the UI localizes).
# A species package's `piece_slots` declaration replaces both (F2 —
# plan-body-slots.md): topology, order and labels then come from the package.
_SLOT_ORDER = ["head", "face", "neck", "outer", "top", "underwear_top",
               "bottom", "underwear_bottom", "legs", "feet", "hands"]
_SLOT_LABELS = DEFAULT_PIECE_SLOT_LABELS


def build_belongings(character_name: str) -> dict:
    """Character inventory and outfit: one source for the avatar panel and
    Game-Admin wardrobe. Return equipped pieces by slot and the full item
    list with category, slot, outfit type and spell filter attributes."""
    avatar = (character_name or "").strip()
    out = {"avatar": "", "slot_order": _SLOT_ORDER, "slot_labels": _SLOT_LABELS,
           "equipped": {}, "items": [], "outfit_sets": [], "max_slots": 0,
           "silhouette_url": "", "slot_anchors": {}}
    if not avatar:
        return out
    out["avatar"] = avatar
    # Species topology + silhouette (body-slot core). Without a species
    # package the core defaults above stay in effect.
    try:
        from app.core.body_slots import declared_piece_slots, silhouette_for_character
        declared = declared_piece_slots(avatar)
        if declared:
            slots, labels = declared
            out["slot_order"] = list(slots)
            out["slot_labels"] = {s: labels.get(s, s) for s in slots}
        sil = silhouette_for_character(avatar)
        if sil:
            out["silhouette_url"] = f"/characters/{avatar}/silhouette"
            anchors = sil.get("anchors")
            if isinstance(anchors, dict):
                out["slot_anchors"] = anchors
    except Exception as e:
        logger.debug("belongings species topology failed: %s", e)
    from app.models.inventory import (get_character_inventory, get_equipped_pieces,
                                      get_item)
    from app.models.character import get_character_outfits
    from app.core.spell_engine import cast_blocked_reason
    from app.models.character import get_character_profile
    caster_profile = get_character_profile(avatar) or {}
    spells = {}
    try:
        from app.core.spell_engine import build_spell_catalog
        for s in (build_spell_catalog(avatar) or []):
            spells[s.get("id")] = s
    except Exception as e:
        logger.debug("belongings spell catalog failed: %s", e)
    try:
        for slot, iid in (get_equipped_pieces(avatar) or {}).items():
            it = get_item(iid) or {}
            out["equipped"][slot] = {"item_id": iid, "name": it.get("name", "") or iid,
                                     "image": bool(it.get("image"))}
    except Exception as e:
        logger.debug("belongings equipped failed: %s", e)
    try:
        inv = get_character_inventory(avatar) or {}
        out["max_slots"] = inv.get("max_slots", 0) or 0
        for entry in (inv.get("inventory") or []):
            iid = entry.get("item_id")
            it = get_item(iid) or {}
            op = it.get("outfit_piece") or {}
            sp = spells.get(iid)
            out["items"].append({
                "item_id": iid, "name": it.get("name", "") or iid,
                "description": (it.get("description") or "").strip(),
                "quantity": entry.get("quantity", 1),
                "category": (it.get("category") or ""),
                "consumable": bool(it.get("consumable")),
                "equipped": bool(entry.get("equipped")),
                "is_outfit": bool(op), "slots": op.get("slots") or [],
                "outfit_types": op.get("outfit_types") or [],
                "is_spell": bool(sp),
                "cast_blocked": cast_blocked_reason(caster_profile, sp) if sp else "",
                "incantation": (sp or {}).get("incantation", "") if sp else "",
                "image": bool(it.get("image")), "rarity": (it.get("rarity") or ""),
            })
    except Exception as e:
        logger.debug("belongings inventory failed: %s", e)
    try:
        out["outfit_sets"] = [{"id": o.get("id", ""), "name": o.get("name", "")}
                              for o in (get_character_outfits(avatar) or []) if o.get("name")]
    except Exception as e:
        logger.debug("belongings outfit_sets failed: %s", e)
    return out


def _items_here(avatar: str) -> list:
    """The VISIBLE items lying in the avatar's current room.

    Hidden entries use the avatar's discovery stat and remembered finds,
    the same visibility rule used by NPC prompts and pickup.

    ``image`` is the same boolean flag the inventory rows carry; the picture
    itself is ``/inventory/items/<id>/image``, which the panel puts through
    ``thumbUrl()`` like every other item icon.
    """
    if not avatar:
        return []
    out: list = []
    try:
        from app.core.i18n import localized
        from app.models.character import (get_character_current_location,
                                          get_character_current_room,
                                          get_character_language)
        from app.models.inventory import get_item, get_room_items, placement_visible_to
        from app.core.item_reading import has_pages
        loc = get_character_current_location(avatar) or ""
        if not loc:
            return []
        room = get_character_current_room(avatar) or ""
        lang = get_character_language(avatar) or "de"
        for ri in (get_room_items(loc, room) or []):
            if not placement_visible_to(avatar, loc, room, ri):
                continue
            iid = (ri.get("item_id") or "").strip()
            it = get_item(iid) if iid else None
            if not it:
                continue
            out.append({
                "item_id": iid,
                "discovered": bool(ri.get("hidden")),
                "readable": has_pages(it),
                "portable": it.get("portable", True),
                "name": localized(it, "name", lang) or iid,
                "description": (localized(it, "description", lang) or "").strip(),
                "quantity": int(ri.get("quantity", 1) or 1),
                "image": bool(it.get("image")),
            })
    except Exception as e:  # noqa: BLE001
        logger.debug("items_here failed: %s", e)
    return out


@router.get("/play/belongings")
def play_belongings(user=Depends(get_current_user)):
    """Belongings of the active avatar, plus what lies in its room.

    ``items_here`` rides along on THIS payload rather than on a poll of its
    own: the Belongings panel already fetches this route every 5 s, and the
    room's loose items belong to the same picture as the carried ones.
    The Game-Admin wardrobe tab reads :func:`build_belongings` directly and
    therefore does not get the field — it shows a character's belongings, not
    a room.
    """
    from app.models.account import get_active_character
    avatar = (get_active_character() or "").strip()
    out = build_belongings(avatar)
    out["items_here"] = _items_here(avatar)
    return out


@router.post("/play/read")
async def play_read(request: Request, user=Depends(get_current_user)):
    """Read a visible room item as the active avatar, without narration."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_read_sync, body)


def _play_read_sync(body: Any):
    from app.models.account import get_active_character
    from app.core.item_reading import read_page
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="object required")
    try:
        index = int(body.get("index", 0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid index")
    return read_page(avatar, str(body.get("item_id") or ""), index,
                     opening=bool(body.get("opening", False)))


@router.post("/play/read/speak")
async def play_read_speak(request: Request, user=Depends(get_current_user)):
    """Generate TTS audio for the current readable page in its owner's voice."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_read_speak_sync, body)


def _play_read_speak_sync(body: Any):
    from app.models.account import get_active_character
    from app.core.item_reading import speak_page
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="object required")
    try:
        index = int(body.get("index", 0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid index")
    raw_chunk = body.get("chunk_index")
    chunk_index = None
    if raw_chunk is not None:
        if isinstance(raw_chunk, bool):
            raise HTTPException(status_code=400, detail="invalid chunk_index")
        try:
            chunk_index = int(raw_chunk)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="invalid chunk_index")
    return speak_page(avatar, str(body.get("item_id") or ""), index, chunk_index=chunk_index)


@router.post("/play/read/image-prepare")
async def play_read_image_prepare(request: Request, user=Depends(get_current_user)):
    """Prepare only an authorized selected page's existing image scene."""
    import asyncio
    return await asyncio.to_thread(_play_read_image_sync, await request.json())


@router.post("/play/read/image-regenerate")
async def play_read_image_regenerate(request: Request, user=Depends(get_current_user)):
    """Admit a persistent image replacement without waiting for rendering."""
    import asyncio
    result = await asyncio.to_thread(_play_read_image_sync, await request.json(), action="regenerate")
    if result.get("status") == "queued":
        return JSONResponse(result, status_code=202)
    return result


@router.post("/play/read/image-status")
async def play_read_image_status(request: Request, user=Depends(get_current_user)):
    """Poll only the active reader's matching, currently authorized page job."""
    import asyncio
    return await asyncio.to_thread(_play_read_image_sync, await request.json(), action="status")


def _play_read_image_sync(body: Any, *, action: str = "prepare"):
    from app.models.account import get_active_character
    from app.core.item_reading import prepare_page_image, enqueue_page_image, page_image_status
    from app.core.lora_library import LoraNotAllowedError
    from app.imagegen.base import (BackendBusyError, GenerationCancelled,
                                  GpuTaskCancelled, MediaGenerationDisabled)
    from app.imagegen.routing import NoRouteError
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="object required")
    item_id, index = body.get("item_id"), body.get("index")
    if not isinstance(item_id, str) or not item_id or type(index) is not int or index < 0:
        raise HTTPException(status_code=400, detail="item_id and a nonnegative integer index required")
    page_ref = body.get("page_ref")
    if not isinstance(page_ref, str) or not page_ref:
        raise HTTPException(status_code=400, detail="page_ref required")
    if action == "prepare":
        return prepare_page_image(avatar, item_id, index, page_ref=page_ref)
    if action == "status":
        task_id = body.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise HTTPException(status_code=400, detail="task_id required")
        return page_image_status(avatar, item_id, index, page_ref=page_ref, task_id=task_id)
    prompt = body.get("prompt")
    backend, negative = body.get("backend", ""), body.get("negative_prompt", "")
    loras = body.get("loras")
    if not isinstance(prompt, str) or not prompt.strip():
        raise HTTPException(status_code=400, detail="a nonempty prompt required")
    if not isinstance(backend, str) or not isinstance(negative, str):
        raise HTTPException(status_code=400, detail="backend and negative_prompt must be strings")
    if loras is not None:
        import math
        if not isinstance(loras, list) or any(
                not isinstance(v, dict) or not isinstance(v.get("name"), str)
                or isinstance(v.get("strength", 1), bool)
                or not isinstance(v.get("strength", 1), (int, float))
                or not math.isfinite(v.get("strength", 1)) for v in loras):
            raise HTTPException(status_code=400, detail="loras must contain names and finite numeric strengths")
    try:
        from app.imagegen.pose_check import parse_override
        return enqueue_page_image(avatar, item_id, index, page_ref=page_ref,
            prompt=prompt.strip(), backend=backend.strip(), loras=loras, negative_prompt=negative,
            pose_check=parse_override(body.get("pose_check")))
    except (HTTPException, MediaGenerationDisabled):
        raise
    except LoraNotAllowedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (BackendBusyError, NoRouteError) as exc:
        raise HTTPException(status_code=503, detail=str(exc) or "The image backend is busy.") from exc
    except (GenerationCancelled, GpuTaskCancelled) as exc:
        raise HTTPException(status_code=409, detail=str(exc) or "Image generation was cancelled.") from exc
    except Exception as exc:
        logger.exception("Private page image admission failed")
        raise HTTPException(status_code=502, detail="Image generation could not be queued.") from exc


@router.post("/play/read/heartbeat")
async def play_read_heartbeat(request: Request, user=Depends(get_current_user)):
    """Keep the active avatar's matching reading session alive."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_read_session_sync, body)


@router.post("/play/read/close")
async def play_read_close(request: Request, user=Depends(get_current_user)):
    """Close the active avatar's matching reading session."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_read_session_sync, body, close=True)


def _play_read_session_sync(body: Any, *, close: bool = False):
    from app.models.account import get_active_character
    from app.core import item_reading
    from app.core.keyed_lock import keyed_lock
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="object required")
    item_id = str(body.get("item_id") or "")
    if close:
        with keyed_lock("reading_session", avatar):
            session = item_reading.active_session(avatar)
            if session and session["item_id"] == item_id:
                item_reading.end_session(avatar, "closed")
        return {"ok": True}
    return item_reading.heartbeat(avatar, item_id)


@router.post("/play/equip")
async def play_equip(request: Request, user=Depends(get_current_user)):
    """Equip one piece, replacing only conflicts in its slots, including
    multi-slot pieces. Whole-set replacement belongs to apply-outfit-set."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_equip_sync, user, body)


def _play_equip_sync(user, body: Any):
    """The blocking body of ``play_equip`` — runs in the threadpool.

    SERIALIZED PER CHARACTER (``character_profile``): ``equip_piece`` reads
    the profile, changes the equipped slots and writes the whole profile back.
    Two equips of the same avatar at once (a double click, two open tabs) each
    read the pre-state and the later write drops the earlier piece.
    """
    from app.core.keyed_lock import keyed_lock
    from app.models.inventory import equip_piece
    avatar = _require_avatar()
    item_id = str((body or {}).get("item_id") or "").strip()
    if not item_id:
        raise HTTPException(status_code=400, detail="item_id required")
    with keyed_lock("character_profile", avatar):
        res = equip_piece(avatar, item_id, source="avatar")
    if res.get("status") != "ok":
        raise HTTPException(status_code=400, detail=res.get("reason", "equip failed"))
    # Direct action is world-visible: narrator line -> NPCs can react.
    try:
        from app.models.inventory import get_item
        from app.core.perception import announce_action
        _nm = (get_item(item_id) or {}).get("name") or "etwas"
        announce_action(avatar, f"{avatar} zieht {_nm} an.", source="wardrobe")
    except Exception:
        pass
    return {"ok": True, "item_id": item_id, "slots": res.get("slots", [])}


@router.post("/play/unequip")
async def play_unequip(request: Request, user=Depends(get_current_user)):
    """Unequip a slot's piece, including every mirrored slot of that piece."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_unequip_sync, user, body)


def _play_unequip_sync(user, body: Any):
    """The blocking body of ``play_unequip`` — runs in the threadpool.

    SERIALIZED PER CHARACTER (``character_profile``), same read-modify-write
    on the profile as ``_play_equip_sync``.
    """
    from app.core.keyed_lock import keyed_lock
    from app.models.inventory import unequip_piece
    avatar = _require_avatar()
    slot = str((body or {}).get("slot") or "").strip()
    item_id = str((body or {}).get("item_id") or "").strip()
    if not slot and not item_id:
        raise HTTPException(status_code=400, detail="slot or item_id required")
    with keyed_lock("character_profile", avatar):
        res = unequip_piece(avatar, slot=slot, item_id=item_id, source="avatar")
    if res.get("status") != "ok":
        raise HTTPException(status_code=400, detail=res.get("reason", "unequip failed"))
    # Direct action is world-visible: narrator line -> NPCs can react.
    try:
        from app.models.inventory import get_item
        from app.core.perception import announce_action
        # Name the removed PIECE (the shoes), never the slot ("feet"). The
        # unequip result carries the removed item id — the request may only
        # have passed a slot.
        _removed_id = res.get("item_id") or item_id
        _nm = ((get_item(_removed_id) or {}).get("name") if _removed_id else "") or slot
        announce_action(avatar, f"{avatar} legt {_nm} ab.", source="wardrobe")
    except Exception:
        pass
    return {"ok": True, "slot": slot}


@router.post("/play/use-item")
async def play_use_item(request: Request, user=Depends(get_current_user)):
    """Use or consume an item."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_use_item_sync, user, body)


def _play_use_item_sync(user, body: Any):
    """The blocking body of ``play_use_item`` — runs in the threadpool."""
    from app.core.consume_feedback import consumption_line, effect_summary
    from app.core.i18n import localized, t
    from app.models.character import get_character_language
    from app.models.inventory import consume_item, get_item
    avatar = _require_avatar()
    item_id = str((body or {}).get("item_id") or "").strip()
    if not item_id:
        raise HTTPException(status_code=400, detail="item_id required")
    lang = get_character_language(avatar) or "de"
    item = get_item(item_id) or {}
    res = consume_item(avatar, item_id)
    if not res.get("success"):
        raise HTTPException(status_code=400,
                            detail=t("Could not use this item.", lang))
    item_label = localized(item, "name", lang) or item.get("name") or item_id
    try:
        from app.core.perception import announce_action
        announce_action(
            avatar,
            consumption_line(avatar, item or {"name": item_label},
                             res.get("condition_applied"), lang),
            source="inventory",
            react=False,
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("use-item narration failed: %s", e)
    return {
        "ok": True,
        "result": res,
        "message": effect_summary(res, item_label, lang),
    }


async def _cast_from_inventory(avatar: str, target: str, item_id: str) -> dict:
    """Cast a spell item of the avatar on ``target`` — the ONE cast path behind
    /play/cast.

    Runs through spell_engine.execute_cast (honours copy_on_give, effect-item
    handover, cast activity). NOT consume_item (the spell would vanish despite
    copy_on_give)."""
    import asyncio
    from app.core.spell_engine import build_spell_catalog, execute_cast
    spell = next((s for s in build_spell_catalog(avatar) if s.get("id") == item_id), None)
    if not spell:
        raise HTTPException(status_code=404, detail="not a spell or not in inventory")
    # Off the event loop: execute_cast sets the spell's cast activity via
    # set_pose_intent, which resolves it against the pose catalog and may
    # block on an embedding call. The result is used below, so it is awaited.
    res = await asyncio.to_thread(execute_cast, avatar, target, spell)
    # Make the effect visible as a storyteller line (location_id explicit — the
    # storyteller has no own location, otherwise the fan-out goes nowhere; the
    # anchor gives it the caster's point out in the open, where an empty
    # location is a place and not a missing value).
    try:
        from app.core.perception import record_utterance, VOLUME_NORMAL
        from app.models.character import (get_character_current_location,
                                          get_character_current_room)
        _loc = get_character_current_location(avatar) or ""
        _room = get_character_current_room(avatar) or ""
        _hint = (res.get("hint") or "").strip()
        if _hint:
            record_utterance(speaker=STORYTELLER_SPEAKER, content=_hint,
                             volume=VOLUME_NORMAL, location_id=_loc, room_id=_room,
                             source="spell", anchor=avatar)
    except Exception as _e:  # noqa: BLE001
        logger.debug("cast narration failed: %s", _e)
    return {"ok": True, "spell_name": spell.get("name") or item_id,
            "target": target,
            "success": bool(res.get("success")),
            "chance": int(res.get("chance") or 0), "roll": int(res.get("roll") or 0),
            "delivered_item_name": res.get("delivered_item_name") or "",
            "hint": res.get("hint") or "",
            **({"reason": res["reason"]} if res.get("reason") else {})}


@router.post("/play/cast")
async def play_cast(request: Request, user=Depends(get_current_user)):
    """Cast a spell from the inventory on a chosen target.

    Body: {item_id, target?} — an empty/own target is the self-cast. Any other
    target must be present in the avatar's room (same source as /play/others)."""
    avatar = _require_avatar()
    body = await request.json()
    item_id = str((body or {}).get("item_id") or "").strip()
    target = str((body or {}).get("target") or "").strip() or avatar
    if target != avatar:
        target = _require_present_target(avatar, target)
    return await _cast_from_inventory(avatar, target, item_id)


@router.post("/play/give")
async def play_give(request: Request, user=Depends(get_current_user)):
    """Give an inventory item to a character present in the room.

    Uses gift_item — the same transfer path as the chat composer's gift: it
    moves the piece (instead of copying it), refuses non-transferable items and
    records the relationship boost."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_give_sync, user, body)


def _play_give_sync(user, body: Any):
    """The blocking body of ``play_give`` — runs in the threadpool."""
    from app.models.inventory import gift_item, get_item, get_equipped_item_ids
    avatar = _require_avatar()
    item_id = str((body or {}).get("item_id") or "").strip()
    if not item_id:
        raise HTTPException(status_code=400, detail="item_id required")
    target = _require_present_target(avatar, (body or {}).get("target"))
    # A worn piece is refused rather than silently taken off: unequipping is a
    # separate, visible act, and the paper doll offers it one click away.
    try:
        worn = item_id in set(get_equipped_item_ids(avatar) or [])
    except Exception:
        worn = False
    if worn:
        raise HTTPException(status_code=400,
                            detail="You are wearing this — take it off first.")
    res = gift_item(avatar, target, item_id)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error") or "give failed")
    # Direct action is world-visible: narrator line -> NPCs can react.
    try:
        from app.core.i18n import t
        from app.core.perception import announce_action
        from app.models.character import get_character_language
        lang = get_character_language(avatar) or "de"
        _nm = res.get("item_name") or (get_item(item_id) or {}).get("name") or item_id
        announce_action(avatar, t("{actor} hands {item} to {target}.", lang).format(
            actor=avatar, item=_nm, target=target), source="inventory",
            addressees=[target])
    except Exception as e:  # noqa: BLE001
        logger.debug("give narration failed: %s", e)
    return {"ok": True, "target": target, **res}


@router.post("/play/drop")
async def play_drop(request: Request, user=Depends(get_current_user)):
    """Put an inventory item down in the avatar's current room."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_drop_sync, user, body)


def _play_drop_sync(user, body: Any):
    """The blocking body of ``play_drop`` — runs in the threadpool."""
    from app.models.inventory import drop_item
    from app.models.character import (get_character_current_location,
                                      get_character_current_room)
    avatar = _require_avatar()
    item_id = str((body or {}).get("item_id") or "").strip()
    if not item_id:
        raise HTTPException(status_code=400, detail="item_id required")
    loc = get_character_current_location(avatar) or ""
    room = get_character_current_room(avatar) or ""
    if not loc:
        raise HTTPException(status_code=400, detail="You are nowhere to put this down.")
    res = drop_item(avatar, loc, room, item_id)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error") or "drop failed")
    # Direct action is world-visible: narrator line -> NPCs can react.
    try:
        from app.core.i18n import t
        from app.core.perception import announce_action
        from app.models.character import get_character_language
        lang = get_character_language(avatar) or "de"
        announce_action(avatar, t("{actor} puts {item} down.", lang).format(
            actor=avatar, item=res.get("item_name") or item_id), source="inventory")
    except Exception as e:  # noqa: BLE001
        logger.debug("drop narration failed: %s", e)
    return {"ok": True, **res}


def _body_unit(body: Any) -> Optional[int]:
    """The optional ``unit`` of an item request body: which piece of a stack
    (an index into the room entry's anchors, § A21) the player clicked.
    Missing or unusable → ``None`` (any piece)."""
    raw = (body or {}).get("unit") if isinstance(body, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return None
    return raw


@router.post("/play/pickup")
async def play_pickup(request: Request, user=Depends(get_current_user)):
    """Pick an item up that lies in the avatar's current room."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_pickup_sync, user, body)


def _play_pickup_sync(user, body: Any):
    """The blocking body of ``play_pickup`` — runs in the threadpool.

    The counterpart of :func:`_play_drop_sync`, and built exactly like it: the
    SERVER derives location and room from the avatar's own state, the client
    sends nothing but the item (optionally how many, and which piece of a stack
    it clicked — ``unit``, § A21). Whether the item may
    be taken at all — present, visible, enough of it, room in the inventory —
    is :func:`app.models.inventory.pick_up_item`'s decision, taken under the
    world write lock.
    """
    from app.models.inventory import pick_up_item
    from app.models.character import (get_character_current_location,
                                      get_character_current_room)
    avatar = _require_avatar()
    item_id = str((body or {}).get("item_id") or "").strip()
    if not item_id:
        raise HTTPException(status_code=400, detail="item_id required")
    raw_qty = (body or {}).get("quantity", 1)
    try:
        quantity = int(raw_qty if raw_qty not in (None, "") else 1)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="quantity must be a number")
    if quantity < 1:
        raise HTTPException(status_code=400, detail="quantity must be at least 1")
    loc = get_character_current_location(avatar) or ""
    room = get_character_current_room(avatar) or ""
    if not loc:
        raise HTTPException(status_code=400, detail="You are nowhere to pick anything up.")
    res = pick_up_item(avatar, loc, room, item_id, quantity=quantity, unit=_body_unit(body))
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error") or "pickup failed")
    # Direct action is world-visible: narrator line -> NPCs can react. Exactly
    # what /play/drop does for the opposite move, no more.
    from app.core.i18n import localized, t
    from app.models.character import get_character_language
    from app.models.inventory import get_item
    lang = get_character_language(avatar) or "de"
    item_label = (localized(get_item(item_id), "name", lang)
                  or res.get("item_name")
                  or item_id)
    try:
        from app.core.perception import announce_action
        announce_action(avatar, t("{actor} picks {item} up.", lang).format(
            actor=avatar, item=res.get("item_name") or item_id), source="inventory")
    except Exception as e:  # noqa: BLE001
        logger.debug("pickup narration failed: %s", e)
    return {
        "ok": True,
        **res,
        "message": t("{item} picked up.", lang).format(item=item_label),
    }


@router.get("/play/item/{item_id}")
def play_item_detail(item_id: str, user=Depends(get_current_user)):
    """Detail of ONE item the avatar owns — description, category/slots,
    effects, rarity and the image URL. Anything not in the avatar's inventory
    is a 404: the player surface never browses the world item catalogue."""
    from app.core.spell_engine import cast_blocked_reason
    from app.models.character import get_character_profile
    from app.core.i18n import localized
    from app.models.account import get_active_character
    from app.models.character import get_character_language
    from app.models.inventory import get_character_inventory, get_item
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    inv = (get_character_inventory(avatar) or {}).get("inventory") or []
    entry = next((e for e in inv if e.get("item_id") == item_id), None)
    if not entry:
        raise HTTPException(status_code=404, detail="not in your inventory")
    item = get_item(item_id) or {}
    lang = get_character_language(avatar) or "de"
    op = item.get("outfit_piece") or {}
    spell = None
    try:
        from app.core.spell_engine import build_spell_catalog
        # Keyed by the spell item's own id — the same key the cast path uses,
        # NOT clone_item_id (that is the item a spell hands over).
        spell = next((s for s in (build_spell_catalog(avatar) or [])
                      if s.get("id") == item_id), None)
    except Exception as e:  # noqa: BLE001
        logger.debug("item detail spell catalog failed: %s", e)
    return {
        "item_id": item_id,
        "name": localized(item, "name", lang) or item_id,
        "description": (localized(item, "description", lang) or "").strip(),
        "category": item.get("category") or "",
        "rarity": item.get("rarity") or "",
        "quantity": entry.get("quantity", 1),
        "equipped": bool(entry.get("equipped")),
        "consumable": bool(item.get("consumable")),
        "transferable": bool(item.get("transferable", True)),
        "is_outfit": bool(op),
        "slots": op.get("slots") or [],
        "outfit_types": op.get("outfit_types") or [],
        "covers": op.get("covers") or [],
        "is_spell": bool(spell),
        "cast_blocked": cast_blocked_reason(get_character_profile(avatar) or {}, spell) if spell else "",
        "incantation": (spell or {}).get("incantation", "") if spell else "",
        "effects": item.get("effects") or {},
        "image_url": (f"/inventory/items/{item_id}/image" if item.get("image") else ""),
    }


def _find_visible_room_item(avatar: str, item_id: str):
    """Find ``item_id`` visibly lying in ``avatar``'s current room, else 404."""
    from app.models.character import (
        get_character_current_location,
        get_character_current_room,
    )
    from app.models.inventory import get_item, get_room_items, placement_seen_by

    loc_id = get_character_current_location(avatar) or ""
    room_id = get_character_current_room(avatar) or ""
    if not loc_id:
        raise HTTPException(status_code=404, detail="Item not here")
    entries = get_room_items(loc_id, room_id)
    entry = next(
        (
            e for e in entries
            if isinstance(e, dict)
            and str(e.get("item_id") or "") == item_id
            and placement_seen_by(avatar, loc_id, room_id, e)
        ),
        None,
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="Item not here")
    item = get_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not here")
    return loc_id, room_id, entry, item


@router.get("/play/room-item/{item_id}")
async def play_room_item_detail(item_id: str, user=Depends(get_current_user)):
    """Look at an item visibly lying in the avatar's current room."""
    import asyncio
    return await asyncio.to_thread(_play_room_item_detail_sync, user, item_id)


def _play_room_item_detail_sync(user, item_id: str):
    """Blocking body of ``play_room_item_detail`` — runs in the threadpool."""
    from urllib.parse import quote
    from app.core.i18n import localized
    from app.models.character import get_character_language

    avatar = _require_avatar()
    iid = str(item_id or "").strip()
    if not iid:
        raise HTTPException(status_code=400, detail="item_id required")
    _, _, entry, item = _find_visible_room_item(avatar, iid)
    lang = get_character_language(avatar) or "de"
    quoted_id = quote(iid, safe="")
    return {
        "item_id": iid,
        "name": localized(item, "name", lang) or iid,
        "description": (localized(item, "description", lang) or "").strip(),
        "image_url": f"/inventory/items/{quoted_id}/image" if item.get("image") else None,
        "quantity": int(entry.get("quantity", 1) or 1),
    }


@router.post("/play/room-item/action")
async def play_room_item_action(request: Request, user=Depends(get_current_user)):
    """Run a package-contributed action on an item in the avatar's current room."""
    import asyncio
    try:
        body = await request.json()
    except Exception:
        body = None
    return await asyncio.to_thread(_play_room_item_action_sync, user, body)


def _play_room_item_action_sync(user, body: Any):
    """Blocking body of ``play_room_item_action`` — runs in the threadpool."""
    from app.core.item_actions import run_action

    avatar = _require_avatar()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    item_id = str(body.get("item_id") or "").strip()
    action_id = str(body.get("action_id") or "").strip()
    if not item_id or not action_id:
        raise HTTPException(status_code=400, detail="item_id and action_id required")
    loc_id, room_id, entry, item = _find_visible_room_item(avatar, item_id)
    try:
        result = run_action(avatar, item, entry, action_id, loc_id, room_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Use the core route")
    except LookupError:
        raise HTTPException(status_code=400, detail="Unknown action")
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc) or "Action failed")
    return {"ok": True, **result}


@router.post("/play/room-item/approach")
async def play_room_item_approach(request: Request, user=Depends(get_current_user)):
    """Compute a standing point next to an anchored item in the avatar's room."""
    import asyncio
    try:
        body = await request.json()
    except Exception:
        body = None
    return await asyncio.to_thread(_play_room_item_approach_sync, user, body)


def _play_room_item_approach_sync(user, body: Any):
    """Blocking body of ``play_room_item_approach`` — runs in the threadpool."""
    from app.core.i18n import t
    from app.core.item_actions import approach_point
    from app.models.character import get_character_language
    from app.models.inventory import item_world_size
    from app.models.world import get_location_by_id

    avatar = _require_avatar()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    item_id = str(body.get("item_id") or "").strip()
    if not item_id:
        raise HTTPException(status_code=400, detail="item_id required")
    loc_id, room_id, entry, item = _find_visible_room_item(avatar, item_id)
    from app.core.item_placement import entry_anchors
    anchors = entry_anchors(entry)
    if not anchors:
        raise HTTPException(status_code=409, detail="Item has no place")
    unit = _body_unit(body)
    # A unit that is gone meanwhile (another hand took it) falls back to the
    # first piece still lying there.
    anchor = anchors[unit] if unit is not None and unit < len(anchors) else anchors[0]
    location = get_location_by_id(loc_id)
    point = approach_point(location, room_id, item_id, anchor, item_world_size(item)) if location else None
    if point is None:
        lang = get_character_language(avatar) or "de"
        raise HTTPException(status_code=409, detail=t("No free spot next to the item", lang))
    return {"point": point, "room_id": room_id}


def _build_gallery_payload(character: str) -> dict:
    """Build character gallery images and metadata.

    Match /play/gallery (images[], profile_image). Access checks belong to
    the calling route."""
    out = {"character": character, "images": [], "profile_image": ""}
    if not character:
        return out
    try:
        from app.routes.characters import get_character_images_list
        d = get_character_images_list(character)
        prof = d.get("profile_image") or ""
        vids = d.get("image_videos") or {}
        meta_all = d.get("image_metadata") or {}
        prompts = d.get("image_prompts") or {}
        comments = d.get("image_comments") or {}
        out["profile_image"] = prof
        imgs = []
        for n in (d.get("images") or []):
            m = meta_all.get(n) or {}
            imgs.append({
                "name": n,
                "url": f"/characters/{character}/images/{n}",
                "is_profile": n == prof,
                "video": (f"/characters/{character}/images/{vids[n]}" if vids.get(n) else ""),
                "postprocessed": bool(m.get("postprocessed")),
                "info": {
                    "prompt": (prompts.get(n) or m.get("prompt") or ""),
                    "model": (m.get("model") or ""),
                    "backend": (m.get("backend") or ""),
                    "from_character": (m.get("from_character") or ""),
                    "created_at": (m.get("created_at") or ""),
                    "postprocessed_at": (m.get("postprocessed_at") or ""),
                    "analysis": (m.get("image_analysis") or ""),
                    "comment": (comments.get(n) or ""),
                    # Magic Prompt: whether it was sent, and the prompt the hub really used.
                    "magic_prompt": (m.get("magic_prompt") if isinstance(m.get("magic_prompt"), bool) else None),
                    "revised_prompt": (m.get("revised_prompt") or ""),
                },
            })
        out["images"] = imgs
    except Exception as e:
        logger.debug("gallery payload failed for %s: %s", character, e)
    return out


@router.get("/play/gallery")
def play_gallery(user=Depends(get_current_user)):
    """Read-only gallery of the user's own server-resolved avatar (tier 2)."""
    from app.models.account import get_active_character
    avatar = (get_active_character() or "").strip()
    out = _build_gallery_payload(avatar)
    out["avatar"] = avatar
    return out


@router.get("/play/galleries")
def play_galleries(user=Depends(get_current_user)):
    """List galleries the active avatar may browse: its own first,
    then galleries shared with it."""
    from app.models.account import get_active_character
    from app.models.character import (
        list_available_characters, can_view_gallery, get_character_profile_image,
    )
    avatar = (get_active_character() or "").strip()
    out = {"avatar": avatar, "galleries": []}
    if not avatar:
        return out
    for name in list_available_characters():
        if not can_view_gallery(avatar, name):
            continue
        prof = get_character_profile_image(name) or ""
        out["galleries"].append({
            "character": name,
            "is_self": name == avatar,
            "profile_url": (f"/characters/{name}/images/{prof}" if prof else ""),
        })
    # Own gallery comes first.
    out["galleries"].sort(key=lambda g: (not g["is_self"], g["character"].lower()))
    return out


@router.get("/play/gallery/{character}")
def play_gallery_of(character: str, user=Depends(get_current_user)):
    """Read a gallery only when it belongs to the active avatar or
    its sharing list includes that avatar."""
    from app.models.account import get_active_character
    from app.models.character import can_view_gallery
    avatar = (get_active_character() or "").strip()
    if not avatar or not can_view_gallery(avatar, character):
        raise HTTPException(status_code=403, detail="Gallery not accessible")
    out = _build_gallery_payload(character)
    out["avatar"] = avatar
    return out


@router.delete("/play/gallery/{character}/image/{filename}")
def play_gallery_delete_image(character: str, filename: str, user=Depends(get_current_user)):
    """Delete an image only from the active avatar's own gallery.

    Reject access to another character's gallery to prevent IDOR."""
    from app.models.account import get_active_character
    from app.models.character import delete_character_image

    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")
    if not character.strip():
        raise HTTPException(status_code=400, detail="character required")
    avatar = (get_active_character() or "").strip()
    if not avatar or character.strip() != avatar:
        # Structured game-block detail: the frontend api layer treats a bare
        # 403 as an auth failure and kicks the user to the login screen —
        # this is a game rule, not an auth problem.
        raise HTTPException(status_code=403, detail={
            "reason": "block_foreign_gallery",
            "message": "Only images of your own gallery can be deleted."})
    if not delete_character_image(character, filename):
        raise HTTPException(status_code=404, detail="Image not found")
    return {"ok": True}


def _json_off_loop(payload: Any) -> JSONResponse:
    """Keep FastAPI's encoding and rendering in the endpoint's worker thread.

    The 2026-10-19 watchdog line exposed serialization on the event loop:
    returning a dict makes FastAPI encode and render there even for plain def.
    jsonable_encoder preserves non-native values; its Python walk can yield
    the GIL in the worker. Unlike _json_in_slices, these payloads have no
    single bulk key, and their one C dump is small next to that Python walk.
    """
    return JSONResponse(jsonable_encoder(payload))


def _encode_default(obj: Any) -> Any:
    """``json.dumps`` hook for a value that is not a JSON type (set, Path,
    Enum, datetime, ...): FastAPI's own conversion of that one value."""
    return jsonable_encoder(obj)


def _json_fast(payload: Any) -> Response:
    """Encode a payload of mostly native values in ONE C pass.

    The same bytes as ``_json_off_loop`` (the options are those of
    starlette's ``JSONResponse.render``), without the Python walk of
    ``jsonable_encoder`` over the whole tree: only a value json cannot
    write itself goes through ``_encode_default``. A ``TypeError`` from
    the dump (e.g. a non-string dict key) falls back to ``_json_off_loop``,
    which raises the same error type as before when the payload is really
    unencodable; NaN stays a ``ValueError`` like the old path.

    One deliberate difference: ``jsonable_encoder`` drops dict keys with the
    SQLAlchemy prefix ``_sa``, this path keeps them. The worldmap payload
    carries no SQLAlchemy objects, so such a key could only come from author
    data and is now delivered instead of silently dropped
    (``scripts/smoke_worldmap_encode.py`` [J7]).
    """
    try:
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":"),
                          default=_encode_default).encode("utf-8")
    except TypeError:
        # Counted, so a key that ALWAYS falls back (both ways run on every
        # poll) shows up in the minute line instead of staying silent.
        try:
            from app.core import hot_path_stats
            hot_path_stats.count("worldmap_encode", "fallback")
        except Exception:  # noqa: BLE001 — statistics never break a response
            pass
        return _json_off_loop(payload)
    return Response(content=body, media_type="application/json")


@router.get("/play/worldmap")
def play_worldmap(user=Depends(get_current_user),
                  show_all: int = Query(0, alias="all")):
    """Aggregated 2D world map — fog of war by default (§ A12).

    Default: only what the active avatar knows (`known_locations`, strict).
    `?all=1` lifts the fog and is reserved for admins (403 otherwise) — the
    unfiltered view for world building and debugging. An admin WITHOUT an
    avatar is the spectator and always gets the unfogged view (``_viewer``).

    A PLAIN ``def`` for the same reason as ``/play/scene``: the payload is
    built synchronously (every character, inventory, prop sidecars, model
    store) and this is the 3-second poll every client runs.
    ``_json_fast`` encodes the payload in the worker thread, in one C pass
    (the shared world-prop rows are serialized, never copied).

    Every call feeds the hot-path statistics (``core/hot_path_stats``): one
    log line per minute, ``hot_path worldmap n=<n> <key>_p50=… <key>_p95=…``
    over ``build_ms`` (whole build), ``encode_ms`` (JSON encoding),
    ``bytes`` (response body) and the build phases ``characters``,
    ``locations``, ``locations_read``, ``model_sig``, ``motion``,
    ``world_props`` (see ``build_worldmap_payload``).
    """
    t0 = time.monotonic()
    from app.models.account import get_active_character
    from app.core import hot_path_stats
    from app.core.worldmap_payload import build_worldmap_payload

    is_admin = (user.get("role") == users.ROLE_ADMIN)
    if show_all and not is_admin:
        raise HTTPException(status_code=403,
                            detail="all=1 is reserved for admins")
    avatar = (get_active_character() or "").strip()
    released = bool((user.get("settings") or {}).get("avatar_released"))
    # A player spectator (released avatar) sees the world through what the
    # released character knows; an ADMIN spectator sees it unfogged and
    # oversees every motion order (``_viewer``). Nobody in the payload is
    # marked as the spectator's own avatar.
    lens, unfogged, overseer = _viewer(user, avatar)
    timings: Dict[str, float] = {}
    payload = build_worldmap_payload(lens, show_all=unfogged or (bool(show_all) and is_admin),
                                     timings=timings, overseer=overseer)
    if not avatar:
        payload["avatar"] = ""
    payload["avatar_released"] = released
    # "admin" = the unfogged admin spectator, "lens" = a player looking through
    # a released character, "" = playing (or a player with nothing released).
    payload["spectator"] = "" if avatar else ("admin" if overseer else ("lens" if lens else ""))
    build_ms = (time.monotonic() - t0) * 1000
    payload["sync"]["build_ms"] = round(build_ms, 1)
    t_enc = time.perf_counter()
    response = _json_fast(payload)
    hot_path_stats.record("worldmap", {
        "build_ms": build_ms,
        "encode_ms": (time.perf_counter() - t_enc) * 1000,
        "bytes": len(response.body),
        **timings,
    })
    return response


@router.get("/play/orders")
def play_orders(user=Depends(get_current_user), since: int = Query(0),
                windows: int = Query(0)):
    """Motion orders published after ``since`` (plan E3, contract § "Order").

    Read-only and default-deny like every play route (no admin prefix). The
    lens is the worldmap's (``_viewer``): the active avatar, else a released
    avatar's character; without one there is nothing to see — except for an
    admin, who then is the spectator and oversees every order: the window of
    a travel order, the movement fields of every other kind (spectator mode,
    2026-12-15; it widened plan E7 decision 5). Every order passes ``motion_orders.visible`` — the
    same row gates as the worldmap — and a non-participant gets the movement
    fields only. ``windows=1`` (plan E7 decision 4) adds the current window
    of every visible journey the asker does not take part in, whatever its
    seq, ended ones left out. Answers ``{orders, seq, motion_now}``; the
    client asks again with ``since=seq`` after the next ``orders`` push.
    Counted per kind of read under ``client_exec_orders_reads``.
    """
    from app.models.account import get_active_character
    from app.core import hot_path_stats, motion_orders
    avatar = (get_active_character() or "").strip()
    lens, _unfogged, overseer = _viewer(user, avatar)
    hot_path_stats.count("client_exec_orders_reads", "windows" if windows else "since", flush=False)
    return _json_off_loop(motion_orders.orders_since(lens, int(since), windows=bool(windows),
                                                     overseer=overseer))


class OrderArrivedBody(BaseModel):
    order_id: StrictStr
    x: float
    z: float
    yaw: float = 0.0
    room_id: StrictStr


@router.post("/play/order/arrived")
def play_order_arrived(body: OrderArrivedBody, user=Depends(get_current_user)):
    """The avatar's figure reports that it stands at its access (plan E3
    Task 7): ``{"ok": true}``, or 409 with ``{status: "refused", reason}`` —
    ``order_unknown``, ``arrive_too_far``, ``room_mismatch`` or the run's own
    check (``prop_action_engine.arrived``, then ``pair_orders.arrived`` for a free
    pair's approach). The actor is the session's avatar
    (409 ``no_avatar`` without one)."""
    from app.core import prop_action_engine
    from app.models.account import get_active_character_for_user
    avatar = get_active_character_for_user(user["id"])
    if not avatar:
        raise HTTPException(status_code=409, detail={"status": "refused", "reason": "no_avatar"})
    result = prop_action_engine.arrived(avatar, body.order_id, body.x, body.z, body.yaw, body.room_id)
    if result.get("reason") == "order_unknown":
        # Not a furniture run's order: the approach of a free pair (plan E5
        # decision 15) answers the same way.
        from app.core import pair_orders
        result = pair_orders.arrived(avatar, body.order_id, body.x, body.z, body.yaw, body.room_id)
    if not result.get("ok"):
        from app.core.prop_actions import worded
        from app.models.character import get_character_language
        raise HTTPException(status_code=409, detail=worded(result, get_character_language(avatar)))
    return result


@router.get("/play/terrain")
def get_terrain_route(user=Depends(get_current_user)):
    """Painted terrain for map clients: areas + effective type catalog.

    Never fogged by design — terrain is always visible, only locations
    hide. Clients poll /play/worldmap and refetch this when terrain_sig
    changes.

    The scatter entries are enriched with what their prop knows on the way out
    (`variants` = the resolution tiers it HAS, `model_variants` = one such map
    per ACTIVE model variant when the prop has more than one, `prop_height_m` =
    its real height, `sway_factor` = how much of its ground's wind it takes
    part in, § A9) — derived here, not stored, so a low variant generated later
    or a corrected height reaches the clients with the next refetch.

    ``prop_boxes`` rides along (§ A9b): the ground box of every deliberately
    placed world prop, which the scatter is sampled AROUND exactly like a
    location's outline. It travels with the terrain rather than with the
    worldmap block because the scatter is what needs it, and ``terrain_sig``
    covers it — a bench moved one metre re-samples the wood around it.

    ``blockers`` rides beside it (§ A1.5 / § A9b): ``{boxes, barriers,
    walk_bounds}`` — exact walk-blocking rotated boxes (without the scatter
    margin, places included, plus blocking along-stroke stations), impassable
    overlay polygons, and the optional outer world polygon. Also covered by
    ``terrain_sig``.
    """
    from app.core import walk_blockers
    from app.core.heightfield import with_effective_water_level
    from app.core.terrain_query import default_kind
    from app.core.terrain_types import effective_catalog
    from app.models import terrain
    from app.models.world_props import prop_boxes
    return {
        # ONE source of truth for the unpainted ground: the same resolver the
        # point queries use, so the map never paints a different default than
        # the walk rules apply.
        "default_kind": default_kind(),
        "types": sorted(effective_catalog().values(),
                        key=lambda t: t["kind"]),
        # A water area additionally carries ``meta.water_level_effective`` —
        # the mirror a FLAT consumer draws one plane at, derived where the
        # author left ``water_level`` on "auto" — and ``meta.water_profile``,
        # the whole tilted mirror of a flowing water as nine numbers
        # (§ A16.3, W1). Output only; the authored fields are untouched.
        "areas": with_effective_water_level(
            terrain.with_scatter_props(terrain.list_areas())),
        # The placed props' ground boxes — the SECOND source of scatter
        # exclusions next to the location outlines. Derived here, never
        # stored (`world_props.prop_boxes`): a corrected prop size reaches the
        # clients with the next refetch, like the scatter enrichment above.
        "prop_boxes": prop_boxes(),
        # Walk blockers (§ A1.5 / § A9b): rotated prop/along boxes without
        # scatter margin (places included), impassable overlay areas
        # (`barriers`), and the optional outer world ring (`walk_bounds`).
        # Separate from `prop_boxes` above (different rule: exact walk bounds
        # vs. scatter clearance with margin) and delivered as a fresh deep copy.
        "blockers": walk_blockers.payload_block(),
        "sig": terrain.terrain_sig(),
        # ``{id: updated_at}`` — the VERSION TOKEN of every area. This is the
        # payload the MAP EDITOR reads its ground from (it needs the scatter
        # enrichment above, which the /world route does not do), and since the
        # editor writes a local draft in one batch, every buffered change has
        # to carry the stamp it was loaded with — that is what lets the batch
        # refuse exactly the areas somebody else painted over in the meantime
        # (``core.bulk_edit``). Game clients ignore it. It rides beside the
        # areas and not inside them so ``terrain_sig`` never sees it: a re-save
        # that changes no shape must not re-bake every client's ground.
        "stamps": terrain.area_stamps(),
    }


#: One-shot state of the layer route's warning — a client fetch path, so a
#: warning per request would drown the log (the ``backdrop.py`` pattern).
_LAYER_KEY_WARNED: Dict[str, bool] = {}


@router.get("/play/terrain-layers")
def get_terrain_layers_route(keys: str = "", user=Depends(get_current_user)):
    """The BAKED LAYER CUT of the ground — id + sd masks (E3, § G3).

    Auth and fog exactly like ``/play/terrain``: any logged-in user, never
    fogged. Which ground lies where is not local knowledge — it is the picture
    of the world, and hiding it would only make the ground disagree with itself.

    TWO MODES, ONE ENDPOINT, because the two answers are two halves of the same
    window and a client asks for them in the same breath:

    * **without ``keys``** — the INDEX: the layer table, the world-wide COARSE
      id mask (``overview``, what the ground wears beyond the fine tiles),
      and ``tile_keys`` — every 256 m tile a painted shape or a LOCATION FLOOR
      reaches into. Everything not listed is bare ground and costs no request.
      THE ``waters`` LIST IS GONE (W1): a room floor cannot be water any more,
      so there are no zone waters to list. Painted water travels where it
      always did, on the areas of ``GET /play/terrain``, now with its full
      ``meta.water_profile`` beside ``meta.water_level_effective``.
    * **with ``keys=tx:tz,tx:tz``** — the BATCH: the fine masks of those tiles,
      at most ``terrain_layers.BATCH_MAX`` per request. The keys are the height
      tiles' own (``heightfield.tile_key``), so one want-set steers both
      windows.

    THE BYTES. ``id`` is ``id_size²`` texels of TWO bytes — layer A (painted on
    top at the nearest boundary) and layer B (the one under it) — base64 of the
    raw buffer, row-major from the tile origin, read with NEAREST. ``sd`` is
    ``sd_size²`` single bytes, the signed distance to that boundary in the
    quantisation the payload states (``sd_zero``, ``sd_codes_per_m``), read
    LINEARLY. A tile that carries no boundary at all answers ``uniform`` and no
    arrays.

    Tiles the index does not know are LEFT OUT rather than answered empty — the
    client already knows they are bare ground, the same bargain
    ``/play/heightfield/tiles`` strikes.
    ``_json_off_loop`` keeps JSON encoding and rendering off the event loop.
    """
    from app.core import terrain_layers
    if not (keys or "").strip():
        return _json_off_loop(terrain_layers.index_payload())
    from app.core.heightfield import overflow_tile_keys, unusable_tile_tokens
    junk = unusable_tile_tokens(keys)
    if junk and not _LAYER_KEY_WARNED.get("junk"):
        _LAYER_KEY_WARNED["junk"] = True
        logger.warning(
            "/play/terrain-layers: unreadable key%s '%s' skipped — the query "
            "is keys=tx:tz,tx:tz with integer tile indices",
            "s" if len(junk) > 1 else "", "', '".join(junk))
    dropped = overflow_tile_keys(keys, cap=terrain_layers.BATCH_MAX)
    if dropped and not _LAYER_KEY_WARNED.get("overflow"):
        _LAYER_KEY_WARNED["overflow"] = True
        logger.warning(
            "/play/terrain-layers: %d key%s past the cap of %d dropped (first "
            "%s) — ask in several batches; the missing tiles read as bare "
            "ground on the client",
            len(dropped), "s" if len(dropped) > 1 else "",
            terrain_layers.BATCH_MAX,
            ",".join(f"{tx}:{tz}" for tx, tz in dropped[:3]))
    return _json_off_loop(terrain_layers.batch_payload(terrain_layers.parse_keys(keys)))


@router.get("/play/explored")
def get_explored_route(user=Depends(get_current_user)):
    """The avatar's EXPLORATION MEMORY — the ground it has already been on.

    ``{"cells": ["cx,cz", ...], "sig": "<count>"}``, where a cell is the
    ``EXPLORED_CELL_M`` (64 m) square anchored at the world origin
    (``app/core/exploration.py``). The overview veil spares these in addition
    to the footprints of the known locations (§ A12) — while there IS one: the
    3D client has drawn no veil since 2026-08-19 (v6 Nr. 8 / E1.3), so this
    route has no caller at the moment. It keeps answering on purpose, because
    the memory behind it keeps being written (see the module).

    Auth exactly like ``/play/terrain``: any logged-in user, no ``all`` flag.
    It is not FOGGED — it IS the fog's own record — but it is strictly PER
    AVATAR: the answer is the taken-over character's memory and nobody else's.
    WITHOUT an avatar the answer is EMPTY (``cells: []``, ``sig: ""``), never
    somebody else's map: an unembodied session has explored nothing.

    Refetched on ``explored_sig`` of the worldmap poll, never polled itself —
    the same bargain as ``/play/heightfield``, and for the same reason. The
    list is FLAT and complete: a long-lived world can reach tens of thousands
    of cells (60 000 cells = 245 km² of walked ground ≈ 600 kB of JSON), which
    is affordable a few times per session and would not be on a 3-second poll.
    ``_json_off_loop`` keeps JSON encoding and rendering off the event loop.
    """
    from app.core.exploration import explored_cells, explored_sig
    from app.models.account import get_active_character
    avatar = (get_active_character() or "").strip()
    if not avatar:
        return _json_off_loop({"cells": [], "sig": ""})
    return _json_off_loop({"cells": explored_cells(avatar), "sig": explored_sig(avatar)})


def _json_in_slices(payload: Dict[str, Any], bulk: str) -> Response:
    """Encode bulk tiles/rows separately so the event loop keeps running.

    The 2026-10-19 watchdog line exposed heightfield serialization stalls:
    64 tiles of 129x129 (7.2 MB) measured 459-473 ms worst loop lag with a
    dict return, 116-122 ms with one JSONResponse dump, and 7-12 ms with
    per-tile dumps, at roughly the same 130 ms total request time. Between
    dumps calls the interpreter can release the GIL to the event loop;
    a single C json.dumps holds it for the whole payload in the worker.

    The result parses to exactly the same object as JSONResponse(payload).
    Object key order is not part of the contract: bulk goes last. Starlette's
    settings are preserved, including NaN raising with allow_nan=False.
    A bulk value other than a dict or list is a programming error.
    """
    def dumps(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":"))

    value = payload[bulk]
    if isinstance(value, dict):
        encoded_bulk = "{" + ",".join(
            dumps(key) + ":" + dumps(item) for key, item in value.items()) + "}"
    elif isinstance(value, list):
        encoded_bulk = "[" + ",".join(dumps(item) for item in value) + "]"
    else:
        raise TypeError("JSON bulk must be a dict or list")
    head = dumps({key: item for key, item in payload.items() if key != bulk})
    body = head[:-1] + ("," if len(payload) > 1 else "")
    body += dumps(bulk) + ":" + encoded_bulk + "}"
    return Response(body, media_type="application/json")


@router.get("/play/heightfield")
def get_heightfield_route(user=Depends(get_current_user)):
    """The world relief as a grid of support points (§ A16).

    Auth and fog exactly like ``/play/terrain``: any logged-in user, never
    fogged. A relief is not local knowledge — the ridge on the horizon is
    visible from far outside anything the avatar has discovered, and hiding it
    would only make the ground disagree with the picture.

    Its own endpoint (not a block in the worldmap poll) because it is by far
    the largest thing the map has: the payload is refetched when the worldmap's
    ``height_sig`` changes, and never otherwise.

    ``heights[j][i]`` is the height in metres at
    ``(origin_x + i·step_m, origin_z + j·step_m)``; between the points the
    field is BILINEAR (``@anima/scene-render`` ``sampleWorldHeight``, the twin
    of ``app/core/heightfield.sample_height``). An empty world answers
    ``rows``/``cols`` 0 and an empty ``heights`` — a flat world, not an error.

    IT IS THE DISTANT VIEW SINCE v2 (§ A16.3): this grid may stand at a
    coarsened ``step_m``, and the near ground plus every rule reads the TILES
    instead. ``tiles`` is the index — every tile the world has a ground in —
    and a client fetches those from ``/play/heightfield/tiles``. The two are
    never mixed: a reader takes either the tiles or the overview.

    A PLAIN ``def``, and it has to be: ``index_stats_payload`` may raster up to
    ``TILE_STATS_MAX`` cold tiles at ~80 ms each, so a cold call is seconds of
    pure arithmetic. In the threadpool that delays only this request; the
    tile-level locks in ``heightfield`` keep two callers from rastering the
    same tile twice.

    RETURNS A Response: a dict runs through FastAPI's ``jsonable_encoder``
    on the EVENT LOOP even for a plain ``def`` (2026-10-19 watchdog).
    One JSONResponse dump in the worker still held the GIL for ~120 ms;
    sliced dumps keep the loop free, encoding overview rows one at a time.
    """
    from app.core.heightfield import (TILE_M, TILE_STEP_M, get_field,
                                      index_stats_payload, tile_index_keys)
    field = get_field()
    payload = {
        "origin_x": field.get("origin_x", 0.0),
        "origin_z": field.get("origin_z", 0.0),
        "step_m": field.get("step_m", 0.0),
        "rows": field.get("rows", 0),
        "cols": field.get("cols", 0),
        "heights": field.get("heights", []),
        "sig": field.get("sig", ""),
        "tile_m": TILE_M,
        "tile_step_m": TILE_STEP_M,
        "tiles": tile_index_keys(),
        # THE PYRAMID (E1, § G2), additive: per mip level in
        # ``mip_levels_m``, how many metres a renderer buys by drawing a tile
        # at that level instead of at the 2 m base, plus the tile's own
        # min/max. Nothing above it changed shape — a client that only reads
        # the overview grid sees exactly the fields it always saw.
        **index_stats_payload(),
    }
    return _json_in_slices(payload, "heights")


#: One-shot state of the two warnings below, one flag per channel — the route
#: is a client fetch path, so a warning per request would drown the log (the
#: ``backdrop.py`` pattern).
_TILE_KEY_WARNED: Dict[str, bool] = {}


@router.get("/play/heightfield/tiles")
def get_heightfield_tiles_route(keys: str = "", user=Depends(get_current_user)):
    """A batch of FINE height tiles — the ground the rules read (§ A16.3).

    Auth and fog exactly like ``/play/heightfield``: any logged-in user, never
    fogged. ``keys`` is ``tx:tz,tx:tz`` (colon inside a key, comma between
    them), at most ``TILE_BATCH_MAX`` keys per request.

    Since E1 every shipped tile carries its ``stats`` — ``min``/``max`` and one
    ``max_vertical_error`` per entry of the payload's ``mip_levels_m`` (§ G2).
    They ride HERE because the tile is already rastered; asking for the
    statistics of a tile nobody loaded is what costs.

    Tiles the index does not know are LEFT OUT — the client already has the
    index from ``/play/heightfield`` and treats a missing tile as flat ground,
    so there is nothing to report and nothing to ship. Unreadable tokens and
    keys past the cap are dropped for the same reason, and BOTH are said once
    here: a dropped tile is indistinguishable from flat ground on the other
    side, so the only place it can still be noticed is the log.

    RETURNS A Response: a dict runs through FastAPI's ``jsonable_encoder``
    on the EVENT LOOP even for a plain ``def`` (2026-10-19 watchdog).
    One JSONResponse dump in the worker still held the GIL for ~120 ms;
    sliced dumps keep the loop free, encoding tiles one at a time.
    """
    from app.core.heightfield import (TILE_BATCH_MAX, overflow_tile_keys,
                                      parse_tile_keys, tiles_payload,
                                      unusable_tile_tokens)
    junk = unusable_tile_tokens(keys)
    if junk and not _TILE_KEY_WARNED.get("junk"):
        _TILE_KEY_WARNED["junk"] = True
        logger.warning(
            "/play/heightfield/tiles: unreadable key%s '%s' skipped — the "
            "query is keys=tx:tz,tx:tz with integer tile indices",
            "s" if len(junk) > 1 else "", "', '".join(junk))
    dropped = overflow_tile_keys(keys)
    if dropped and not _TILE_KEY_WARNED.get("overflow"):
        _TILE_KEY_WARNED["overflow"] = True
        logger.warning(
            "/play/heightfield/tiles: %d key%s past the cap of %d dropped "
            "(first %s) — ask in several batches; the missing tiles read as "
            "flat ground on the client",
            len(dropped), "s" if len(dropped) > 1 else "", TILE_BATCH_MAX,
            ",".join(f"{tx}:{tz}" for tx, tz in dropped[:3]))
    payload = tiles_payload(parse_tile_keys(keys))
    return _json_in_slices(payload, "tiles")


@router.get("/play/heightfield/stats")
def get_heightfield_stats_route(keys: str = "", user=Depends(get_current_user)):
    """The per-tile STATISTICS of the named tiles, without their grids (§ G2).

    Auth and fog exactly like ``/play/heightfield``: any logged-in user, never
    fogged. ``keys`` is the same ``tx:tz,tx:tz`` query the tile batch uses, and
    the answer keys them the way the index does (``"tx,tz"``).

    WHY IT EXISTS. ``GET /play/heightfield`` carries at most
    ``TILE_STATS_MAX`` = 64 tiles' statistics and sets
    ``tile_stats_complete: false`` past that. A CDLOD client takes its worst
    vertical error PER LEVEL over every tile it knows a statistic for, so on a
    world with more than 64 tiles that maximum was too small and the distant
    ground was drawn too coarse until the missing tiles happened to be loaded.
    Statistics are a few dozen bytes per tile — the grids are what is heavy —
    so the rest can simply be fetched.

    The batch is CAPPED HARD instead of trimmed: unlike the tile batch, a
    silently missing statistic is not "flat ground there" but a level error the
    client believes is complete while it is not. Over the cap the request is a
    400 and the client splits, which it does anyway.
    """
    from app.core.heightfield import (TILE_BATCH_MAX, parse_tile_keys,
                                      stats_payload)
    wanted = parse_tile_keys(keys, cap=0)
    if len(wanted) > TILE_BATCH_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"at most {TILE_BATCH_MAX} tile keys per request, "
                   f"got {len(wanted)}")
    return stats_payload(wanted)


@router.get("/play/scenes")
def play_scenes(user=Depends(get_current_user), limit: int = 5):
    """Recent consolidated scenes involving the avatar, newest first:
    time, location/room, fellow participants and summary for the chat recap."""
    from app.models.account import get_active_character
    from app.models import scene_store
    from app.models.world import get_location_by_id
    out = {"avatar": "", "scenes": []}
    avatar = (get_active_character() or "").strip()
    if not avatar:
        return out
    out["avatar"] = avatar
    for sc in scene_store.get_recent_scenes_for(avatar, limit=limit):
        loc = get_location_by_id(sc.get("location_id", "")) or {}
        loc_name = loc.get("name", "") or sc.get("location_id", "")
        room_name = ""
        for r in (loc.get("rooms") or []):
            if (r.get("id") or "") == sc.get("room_id", ""):
                room_name = r.get("name", "") or ""
                break
        others = [p for p in (sc.get("participants") or [])
                  if p and p != avatar and p != STORYTELLER_SPEAKER]
        out["scenes"].append({
            "ts": sc.get("last_activity_ts", ""),
            "location_name": loc_name, "room_name": room_name,
            "participants": others, "summary": sc.get("summary", ""),
        })
    return out


@router.get("/play/schedule")
def play_schedule(user=Depends(get_current_user)):
    """Daily schedule of the avatar (read-only, R5). Same data as the admin
    scheduler route, but avatar-resolved server-side and with the location id
    already resolved to its name."""
    from app.core.i18n import localized
    from app.models.account import get_active_character
    out = {"avatar": "", "enabled": False, "slots": []}
    avatar = (get_active_character() or "").strip()
    if not avatar:
        return out
    out["avatar"] = avatar
    try:
        from app.models.character import (get_character_daily_schedule,
                                          get_character_language)
        lang = get_character_language(avatar) or "de"
        sched = get_character_daily_schedule(avatar) or {}
        out["enabled"] = bool(sched.get("enabled"))
        names = {}
        try:
            from app.models.world import list_locations
            for loc in list_locations() or []:
                lid = (loc.get("id") or loc.get("name") or "").strip()
                if lid:
                    names[lid] = localized(loc, "name", lang) or lid
        except Exception as e:  # noqa: BLE001
            logger.debug("play_schedule locations failed: %s", e)
        slots = []
        for s in (sched.get("slots") or []):
            try:
                hour = int(s.get("hour"))
            except (TypeError, ValueError):
                continue
            lid = (s.get("location") or "").strip()
            slots.append({"hour": hour, "location": lid,
                          "location_name": names.get(lid, lid),
                          "role": (s.get("role") or "").strip(),
                          "sleep": bool(s.get("sleep"))})
        out["slots"] = sorted(slots, key=lambda x: x["hour"])
    except Exception as e:  # noqa: BLE001
        logger.debug("play_schedule failed: %s", e)
    return out


def _require_avatar() -> str:
    from app.models.account import get_active_character
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    return avatar


@router.post("/play/self/mood")
async def play_set_mood(request: Request, user=Depends(get_current_user)):
    """Set the avatar's own mood."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_set_mood_sync, user, body)


def _play_set_mood_sync(user, body: Any):
    """The blocking body of ``play_set_mood`` — runs in the threadpool."""
    from app.models.character import save_character_current_feeling
    avatar = _require_avatar()
    feeling = str((body or {}).get("mood") or "").strip()
    save_character_current_feeling(avatar, feeling)
    return {"ok": True, "mood": feeling}


@router.post("/play/self/activity")
async def play_set_activity(request: Request, user=Depends(get_current_user)):
    """The avatar sets its own pose/activity — free text, empty = clear, or
    a CLICKED place (``place_id`` + ``pose``, plan-posen-plaetze.md § 4).

    Off the event loop: set_pose_intent resolves the text against the pose
    catalog, which may embed it (a routed external embedding endpoint is a
    blocking HTTP call) and writes the DB — that would stall every SSE stream.
    """
    import asyncio
    body = await request.json() or {}
    return await asyncio.to_thread(_play_set_activity_sync, body)


def _play_set_activity_sync(body: Dict[str, Any]) -> Dict[str, Any]:
    """The blocking body of ``play_set_activity`` — runs in the threadpool.

    Four shapes: ``{"activity": "<text>"}`` sets the pose (the setter seats
    the avatar on SOME free place of the group), ``{"activity": ""}`` clears
    pose and place (with ``"finish": true`` — the HUD's "end" — it goes into
    the pose's follow pose instead, when there is one), ``{"place_id", "pose"}`` insists on the clicked place —
    400 unknown pose / pose not of the place's group, 404 no such place in
    the avatar's room, 409 place taken. ``{"pose_key": "<catalog key>"}`` is
    a CLICKED catalog pose (the chat's action tree, ``GET /play/solo-poses``):
    400 unknown key, 409 ``pair_pose`` for a pose of more than one person,
    409 ``no_free_place`` when the setter wrote nothing for lack of a place;
    otherwise the same setter the free text goes through. A pose of a package
    that is not active is a 400 in every shape. Validated before
    anything is touched, so a refusal does not wake the avatar either.
    Answer ``{"ok", "activity", "place"}``.
    """
    from app.core import places
    from app.core.pose_catalog import (PairPoseWithoutPartner, get_catalog,
                                       group_of, package_active, split_key_detail)
    from app.models.character import (clear_pose_intent, get_character_profile,
                                      is_character_sleeping, set_is_sleeping,
                                      set_pose_intent, wake_from_offmap)
    avatar = _require_avatar()
    place_id = str(body.get("place_id") or "").strip()
    pose = str(body.get("pose") or "").strip().lower()
    activity = str(body.get("activity") or "").strip()
    pose_key = str(body.get("pose_key") or "").strip().lower()
    wanted = pose if place_id else pose_key or split_key_detail(activity)[0]
    if wanted and not package_active(wanted):
        raise HTTPException(status_code=400, detail=f"'{wanted}' is not available in this world")
    if pose_key and not place_id:
        from app.core.pose_catalog import activity_catalog, pose_participants
        if pose_key not in activity_catalog():
            raise HTTPException(status_code=400, detail="unknown pose")
        if pose_participants(pose_key) != 1:
            raise HTTPException(status_code=409, detail="pair_pose")
    if place_id:
        loc, room = places.where(avatar)
        target = next((p for p in places.room_places(loc, room) if p["id"] == place_id), None)
        if target and target.get("source") == "prop":
            raise HTTPException(status_code=409, detail={"reason": "prop_action_required"})
    # Every shape of this endpoint is the avatar acting on its own body, and
    # that wakes it — the same rule ``/play/enter-room`` and the journey start
    # apply. CLEARING the pose is the case that matters most: it IS the
    # stand-up (the 3D client posts it on the first steering key), and while
    # the flag stood the avatar kept its "Sleeping" activity, so
    # ``get_effective_pose_key`` went on answering ``sleeping`` and the
    # worldmap went on sending the sleeping clip. The client overrides that
    # for as long as a key is held; the moment it is let go, the sleeping clip
    # came back down on a figure that was standing up.
    if is_character_sleeping(avatar):
        set_is_sleeping(avatar, False)
        try:
            wake_from_offmap(avatar)
        except Exception:
            pass
    if place_id:
        if pose not in get_catalog("pose"):
            raise HTTPException(status_code=400, detail="unknown pose")
        loc, room = places.where(avatar)
        target = next((p for p in places.room_places(loc, room) if p["id"] == place_id), None)
        if not target:
            raise HTTPException(status_code=404, detail="no such place here")
        if group_of(pose) != target["group"]:
            raise HTTPException(status_code=400, detail="pose does not fit this place")
        # ONE path: the setter seats on the insisted place (before it writes
        # the pose — a taken place raises with nothing changed) and publishes
        # that seat, also when only the seat changes under the same pose.
        try:
            set_pose_intent(avatar, pose, prefer=place_id)
        except places.PlaceUnavailable:
            raise HTTPException(status_code=409, detail="place is taken")
        except PairPoseWithoutPartner:
            raise HTTPException(status_code=409, detail="pair_pose")
        activity = pose
    elif pose_key:
        # The key goes through the free-text setter: an exact key is its own
        # alias there, so the clicked pose and the typed one end up identical.
        try:
            written = set_pose_intent(avatar, pose_key)
        except PairPoseWithoutPartner:
            raise HTTPException(status_code=409, detail="pair_pose")
        if not written:
            raise HTTPException(status_code=409, detail="no_free_place")
        activity = pose_key
    elif activity:
        # A two-person pose is not something the avatar puts on alone — it is
        # asked for (POST /play/interact) and started when the other agrees.
        try:
            set_pose_intent(avatar, activity)
        except PairPoseWithoutPartner:
            raise HTTPException(status_code=409, detail="pair_pose")
    elif body.get("finish") and _finish_into_follow(avatar):
        activity = (get_character_profile(avatar) or {}).get("pose_key") or ""
    else:
        clear_pose_intent(avatar)
    return {"ok": True, "activity": activity,
            "place": (get_character_profile(avatar) or {}).get("place")}


def _free_pose_follow(avatar: str, profile: Optional[Dict[str, Any]] = None) -> str:
    """The follow pose the avatar's FREE pose goes into when it is finished,
    "" without one. A pair or a furniture action ends through its own path
    (which follows on its own), so neither offers this."""
    from app.core.pose_catalog import follow_pose_for
    from app.core.prop_action_engine import has_semantic_action
    from app.models.character import get_character_profile
    profile = profile if profile is not None else (get_character_profile(avatar) or {})
    if profile.get("interaction") or has_semantic_action(avatar):
        return ""
    return follow_pose_for(profile.get("pose_key") or "")


def _finish_into_follow(avatar: str) -> bool:
    """``{"activity": "", "finish": true}`` — the HUD's "end", not the first
    steering key: the avatar goes from its free pose into the pose's follow
    pose (``pose_catalog.follow_pose_for``) on the place it holds when that
    fits, else on any free place of the follow's type. False = no follow
    pose, or nowhere to take it — the caller clears the pose as before."""
    from app.core import places
    from app.core.pose_catalog import group_of
    from app.models.character import get_character_profile, set_pose_intent
    profile = get_character_profile(avatar) or {}
    follow = _free_pose_follow(avatar, profile)
    if not follow:
        return False
    seat = profile.get("place") if isinstance(profile.get("place"), dict) else {}
    loc, room = places.where(avatar, profile=profile)
    held = next((p for p in places.room_places(loc, room) if p["id"] == seat.get("id")), None)
    try:
        if held and held.get("group") == group_of(follow) and held.get("source") != "prop":
            try:
                if set_pose_intent(avatar, follow, prefer=held["id"]):
                    return True
            except places.PlaceUnavailable:
                pass
        return bool(set_pose_intent(avatar, follow))
    except places.PlaceUnavailable:
        return False


@router.get("/play/solo-poses")
def play_solo_poses(user=Depends(get_current_user)):
    """The poses the avatar can strike alone and anywhere — the
    "Independent actions" of the chat's action tree. Clicking one posts
    ``{"pose_key"}`` to ``/play/self/activity``. See :func:`solo_poses_payload`."""
    return solo_poses_payload()


def solo_poses_payload() -> Dict[str, Any]:
    """``{"avatar", "poses": [{key, label}]}``: every catalog pose that needs
    no place (``pose_catalog.poses_without_place``) and takes exactly one
    person, labelled in the avatar's language, sorted by label (then key).
    A spectator (no active character) gets ``{"avatar": "", "poses": []}``."""
    from app.core.pose_catalog import pose_label, pose_participants, poses_without_place
    from app.models.account import get_active_character
    from app.models.character import get_character_language
    avatar = (get_active_character() or "").strip()
    if not avatar:
        return {"avatar": "", "poses": []}
    lang = get_character_language(avatar) or "de"
    poses = [{"key": key, "label": pose_label(key, lang)}
             for key in poses_without_place() if pose_participants(key) == 1]
    poses.sort(key=lambda p: (p["label"].casefold(), p["key"]))
    return {"avatar": avatar, "poses": poses}


@router.get("/play/places")
async def play_places(user=Depends(get_current_user)):
    """The places of the avatar's current room, the way the 3D client's
    click-UI reads them (plan-posen-plaetze.md § 4, Task 13): which slots are
    free and which poses a click may pick. Off the event loop like the
    setter — a cache miss composes the location."""
    import asyncio
    return await asyncio.to_thread(_play_places_sync)


def _play_places_sync() -> Dict[str, Any]:
    """The blocking body of ``play_places`` — runs in the threadpool.

    ``{"room_id", "places": [{id, label, group, capacity, free, free_slots,
    poses: [{key, label}]}]}``. The avatar itself is EXCLUDED from the
    occupancy: its own seat stays clickable with another pose of the group
    (the setter keeps the seat). ``poses`` are the group's SOLO poses, the
    group's default first — a pair pose is nothing one sits down into alone;
    ``label`` is the key, the catalog carries no display label of its own.
    No location or room → ``{"room_id": "", "places": []}``.
    """
    from app.core import places
    from app.core.pose_catalog import get_catalog, package_active, poses_in_group
    from app.models.account import get_active_character
    avatar = get_active_character()
    if not avatar:
        return {"room_id": "", "places": []}
    loc, room = places.where(avatar)
    if not loc or not room:
        return {"room_id": "", "places": []}
    occ = places.occupancy(loc, room, exclude=avatar)
    catalog = get_catalog("pose")
    out: List[Dict[str, Any]] = []
    for p in places.room_places(loc, room):
        free = places.free_slots(p, occ.get(p["id"], []))
        poses = ([] if p.get("source") == "prop" else
                 [k for k in poses_in_group(p["group"])
                  if catalog.get(k, {}).get("participants", 1) == 1 and package_active(k)])
        if not poses and p.get("source") != "prop":
            continue  # every pose of the group belongs to a package that is not active
        out.append({"id": p["id"], "label": p["label"], "group": p["group"],
                    "capacity": p["capacity"], "free": len(free), "free_slots": free,
                    "poses": [{"key": k, "label": k} for k in poses]})
    return {"room_id": room, "places": out}


@router.post("/play/self/outfit")
async def play_set_outfit(request: Request, user=Depends(get_current_user)):
    """Equip a saved avatar outfit set through apply_equipped_pieces."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_set_outfit_sync, user, body)


def _play_set_outfit_sync(user, body: Any):
    """The blocking body of ``play_set_outfit`` — runs in the threadpool.

    SERIALIZED PER CHARACTER (``character_profile``): ``apply_equipped_pieces``
    is one read-modify-write over the whole equipped state, and it races both
    the single-piece equips above and a second outfit apply.
    """
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_outfits
    from app.models.inventory import apply_equipped_pieces, get_item
    avatar = _require_avatar()
    outfit_id = str((body or {}).get("outfit_id") or "").strip()
    name = str((body or {}).get("name") or "").strip()
    if not outfit_id and not name:
        raise HTTPException(status_code=400, detail="outfit_id or name required")
    target = None
    for o in (get_character_outfits(avatar) or []):
        if (outfit_id and o.get("id") == outfit_id) or \
           (name and (o.get("name") or "").lower() == name.lower()):
            target = o
            break
    if not target:
        raise HTTPException(status_code=404, detail="outfit not found")
    pieces_by_slot = {}
    for pid in (target.get("pieces") or []):
        slots = (((get_item(pid) or {}).get("outfit_piece") or {}).get("slots") or [])
        if slots:
            pieces_by_slot[slots[0]] = pid
    with keyed_lock("character_profile", avatar):
        apply_equipped_pieces(avatar, pieces=pieces_by_slot,
                              remove_slots=list(target.get("remove_slots") or []),
                              source="play_outfit")
        from app.core.outfit_options import apply_saved_options
        apply_saved_options(avatar, target)   # the set's boot hem (boots plan Task 10)
        # The set's hairstyle (hairstyles plan Task 13 / D5) — an outfit change: ONE Build request below.
        from app.core.garment_hair import wear_outfit_hairstyle
        hair_changed = wear_outfit_hairstyle(avatar, target)
    if hair_changed:
        from app.core.garment_hair import request_outfit_build
        request_outfit_build(avatar)
    # Direct action is world-visible: narrator line -> NPCs can react.
    try:
        from app.core.perception import announce_action
        _onm = target.get("name") or ""
        announce_action(avatar,
                        f"{avatar} zieht sich um" + (f" — {_onm}." if _onm else "."),
                        source="wardrobe")
    except Exception:
        pass
    return {"ok": True, "name": target.get("name", "")}


# ---- Phone / Messaging (pillar B: explicit DMs, medium="messaging") ----
# An avatar DM enters the recipient's inbox and bumps its next turn.
# Replying requires an explicit SendMessage call and remains optional.
# The panel polls messaging history/status; read cursors live in world_kv.

# How many of a conversation's most recent messages the phone reads. The panel
# renders the whole thread at once and does not page (packages/player-ui/src/
# PhonePanel.tsx), so this is both the SQL cap and what a thread shows; the
# unread badge counts inside the same window. 200 is well above what the panel
# can usefully display and keeps a months-long conversation from being read,
# parsed and object-ified on every poll (DATA-12).
_PHONE_HISTORY_LIMIT = 200


def _msg_portrait(name: str) -> str:
    from app.models.character import get_character_profile_image
    img = get_character_profile_image(name) or ""
    return f"/characters/{name}/images/{img}" if img else ""


def _messaging_partners(avatar: str) -> list:
    """The avatar's distinct 1:1 conversation partners (both storage directions).

    BOUNDED BY TIME, on purpose. The contact list is polled by the phone panel,
    and without a ``ts`` filter each half of the UNION reads every row it can
    reach: ``character_name=?`` uses only the first column of
    ``idx_chat_char_partner_ts`` and then walks the character's whole history,
    and ``partner=?`` has no index at all and scans the entire table — the
    largest one in the world DB (DATA-12).

    The horizon is the SAME one the retention job prunes by
    (``memory.chat_retention_days``, SYSTEM days): a conversation whose rows
    that job may already have deleted has no business in the contact list
    either. With the cutoff both halves become range scans —
    ``(character_name, ts)`` for the first, ``(ts)`` for the second. ``0``
    means "keep forever" there, so it means "no cutoff" here as well.
    The wire shape is unchanged: the same distinct partner names.
    """
    from datetime import timedelta
    # The ONE place that resolves the horizon (including its default) — a
    # second copy of the number here would drift away from the pruner.
    from app.core.chat_retention import _configured_days
    from app.core.db import get_connection
    from app.core.timeutils import utc_now
    days = _configured_days()
    sql = ("SELECT partner AS other FROM chat_messages "
           "WHERE character_name=? AND partner!='' AND CASE WHEN json_valid(metadata) "
           "THEN json_extract(metadata, '$.medium') END='messaging'{cut} "
           "UNION "
           "SELECT character_name AS other FROM chat_messages "
           "WHERE partner=? AND character_name!='' AND CASE WHEN json_valid(metadata) "
           "THEN json_extract(metadata, '$.medium') END='messaging'{cut}")
    if days > 0:
        cutoff = (utc_now() - timedelta(days=days)).isoformat(timespec="seconds")
        params = (avatar, cutoff, avatar, cutoff)
        sql = sql.format(cut=" AND ts>=?")
    else:
        params = (avatar, avatar)
        sql = sql.format(cut="")
    try:
        rows = get_connection().execute(sql, params).fetchall()
    except Exception as e:
        logger.debug("messaging partners query failed: %s", e)
        return []
    return [r[0] for r in rows if r[0] and r[0] != avatar]


def _phone_read_key(avatar: str, partner: str) -> str:
    return f"phone_read:{avatar}:{partner}"


def _phone_read_ts(avatar: str, partner: str) -> str:
    from app.core.db import get_connection
    try:
        row = get_connection().execute(
            "SELECT value FROM world_kv WHERE key=?",
            (_phone_read_key(avatar, partner),)).fetchone()
        return (row[0] or "") if row else ""
    except Exception:
        return ""


def _phone_set_read(avatar: str, partner: str, ts: str) -> None:
    from app.core.db import transaction
    try:
        with transaction() as conn:
            conn.execute(
                "INSERT INTO world_kv (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (_phone_read_key(avatar, partner), ts or ""))
    except Exception as e:
        logger.debug("phone read marker write failed: %s", e)
        return
    from app.core import sync_topics
    sync_topics.avatars([avatar], "notices")


@router.get("/play/messages")
def play_messages_list(user=Depends(get_current_user)):
    """Phone contacts with preview, unread count and availability."""
    from app.models.account import get_active_character
    from app.models.chat import get_chat_history
    from app.models.character import (is_character_sleeping,
                                      get_character_current_location,
                                      list_available_characters)
    from app.models.world import get_location_by_id
    avatar = (get_active_character() or "").strip()
    if not avatar:
        return {"avatar": "", "conversations": [], "available": []}
    convs = []
    for partner in _messaging_partners(avatar):
        hist = [m for m in (get_chat_history(avatar, partner_name=partner,
                                            limit=_PHONE_HISTORY_LIMIT, medium="messaging") or [])
                if (m.get("content") or "").strip()]
        if not hist:
            continue
        last = hist[-1]
        read_ts = _phone_read_ts(avatar, partner)
        unread = sum(1 for m in hist if m.get("role") == "user"
                     and (m.get("timestamp") or "") > read_ts)
        loc_id = get_character_current_location(partner) or ""
        loc = (get_location_by_id(loc_id) or {}) if loc_id else {}
        convs.append({
            "partner": partner,
            "avatar_url": _msg_portrait(partner),
            "last": (last.get("content") or "")[:80],
            "last_ts": last.get("timestamp") or "",
            "mine_last": last.get("role") == "assistant",
            "unread": unread,
            "status": "sleeping" if is_character_sleeping(partner) else "awake",
            "location": loc.get("name", ""),
        })
    convs.sort(key=lambda c: c.get("last_ts") or "", reverse=True)
    # Every other character is available for a new conversation.
    try:
        available = sorted(c for c in (list_available_characters() or [])
                           if c and c != avatar)
    except Exception:
        available = []
    return {"avatar": avatar, "conversations": convs, "available": available}


@router.post("/play/messages/read-all")
def play_messages_read_all(user=Depends(get_current_user)):
    """Mark all phone conversations as read."""
    from app.models.account import get_active_character
    from app.models.chat import get_chat_history
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    count = 0
    for partner in _messaging_partners(avatar):
        hist = [m for m in (get_chat_history(avatar, partner_name=partner,
                                            limit=_PHONE_HISTORY_LIMIT, medium="messaging") or [])
                if (m.get("content") or "").strip()]
        if not hist:
            continue
        _phone_set_read(avatar, partner, hist[-1].get("timestamp") or "")
        count += 1
    return {"ok": True, "conversations": count}


@router.get("/play/messages/thread")
def play_messages_thread(partner: str, user=Depends(get_current_user)):
    """Phone thread with one partner; marks only its messages as read."""
    from app.models.account import get_active_character
    from app.models.chat import get_chat_history
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    partner = (partner or "").strip()
    if not partner:
        raise HTTPException(status_code=400, detail="partner required")
    hist = [m for m in (get_chat_history(avatar, partner_name=partner,
                                        limit=_PHONE_HISTORY_LIMIT, medium="messaging") or [])
            if (m.get("content") or "").strip()
            or (m.get("metadata") or {}).get("image")]
    msgs = [{"mine": m.get("role") == "assistant",
             "content": m.get("content") or "",
             "ts": m.get("timestamp") or "",
             "image": (m.get("metadata") or {}).get("image") or ""} for m in hist]
    if hist:
        _phone_set_read(avatar, partner, hist[-1].get("timestamp") or "")
    return {"avatar": avatar, "partner": partner, "messages": msgs}


@router.post("/play/messages/send")
async def play_messages_send(request: Request, user=Depends(get_current_user)):
    """Send an avatar DM to both histories and bump the recipient, who may ignore it."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_play_messages_send_sync, user, body)


def _play_messages_send_sync(user, body: Any):
    """The blocking body of ``play_messages_send`` — runs in the threadpool."""
    from app.models.account import get_active_character
    from app.models.chat import save_direct_message
    from app.core.timeutils import utc_now_iso
    avatar = (get_active_character() or "").strip()
    if not avatar:
        raise HTTPException(status_code=409, detail={"reason": "no_avatar"})
    partner = (body.get("partner") or "").strip()
    content = (body.get("content") or "").strip()
    if not partner or not content:
        raise HTTPException(status_code=400, detail="partner + content required")
    if partner == avatar:
        raise HTTPException(status_code=400, detail="Cannot message yourself")
    ts = utc_now_iso()
    event_id = save_direct_message(avatar, partner, content)
    if event_id is None:
        # A message that did not reach the DB must not be marked read, must not
        # bump the recipient and must not be reported as sent.
        raise HTTPException(status_code=500, detail="message not stored")
    _phone_set_read(avatar, partner, ts)
    # Prioritise the recipient; an explicit reply remains optional.
    try:
        from app.core.agent_loop import get_agent_loop
        get_agent_loop().bump(
            partner,
            hint=f'{avatar} just sent you a phone message '
                 f'(messaging, not in person): "{content[:300]}". You may '
                 f'reply to {avatar} with SendMessage or leave it unanswered.')
    except Exception as e:
        logger.debug("bump after phone send failed: %s", e)
    return {"ok": True, "ts": ts}
