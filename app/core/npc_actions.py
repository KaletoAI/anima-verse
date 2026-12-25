"""The action tick for temporary NPCs (plan-npc-leben § 0 B).

A temporary NPC is placed once and would otherwise stand in that one spot for
its whole life. This module gives it a cheap heartbeat: every so often a few
of them get ONE small JSON turn about what happens next.

THERE ARE TWO VARIANTS OF THAT TURN, and the NPC's own placement decides
which one it gets (spec-npc-heimat-zeitfenster § E3):

* **In a house** — the ordinary case. The turn answers two questions: which
  room of its OWN location the NPC is in now, and what it is doing there.
  Applied through ``force_set_status``.
* **In a home area** — an NPC placed by a slot with a ``radius_m`` carries
  ``npc_home`` and stands at a free metre point, usually outside every
  location. There is no room to pick, so the turn answers ONE question: what
  it is doing. The MOVEMENT is not asked at all — the tick draws the next
  point of the home area itself (``npc_home.random_point``) and issues a
  walk order to it (``motion_orders.issue_walk``, plan E3 Task 9). Asking a model for coordinates would only
  invite hallucinated ones.

Three properties make it cheap enough to run forever:

* **The clock is the GAME clock.** The sub-task is checked every 60 s, but
  what actually gates a turn is a per-NPC cooldown of
  ``npc.action_interval_game_minutes`` GAME minutes. A frozen world freezes
  the cooldowns with everything else (the tick loop is paused then anyway),
  and a fast game clock buys a livelier place without a config change.
  The stamps live in a module dict — losing them on a restart only means
  every NPC gets one turn early, which is harmless.
* **The batch caps the cost.** At most ``npc.action_batch`` NPCs per check,
  so the worst case per minute is a known number of small turns.
* **Nothing crosses a location border.** Wandering between places is the
  wanderer tick's job (``npc_spawn.wanderer_tick``); this one only ever picks
  a room of the location the NPC already stands in — or a point of the home
  area the NPC was placed in, which is bounded by its own radius.

The answer is applied through ``force_set_status``, which is what makes this
module short: the room change publishes the state event, writes the state
history and the movement trace, and the activity goes through the pose
catalog — perception, events and the 3D client's ``room_id`` all follow from
that setter, not from anything here.

TWO RULES SIT BETWEEN THE ANSWER AND THAT SETTER (2026-09-08):

* **The director names the pose key.** The turn is shown the catalog's solo
  pose keys and answers a third field ``pose``. A key that is on that list is
  written EXACTLY (:func:`_pose_from_answer`) — no embedding, no threshold.
  Anything else (empty, unknown, a pair key) falls back to today's path: the
  sentence alone goes through ``set_pose_intent`` and its resolver.
* **The sentence starts with the verb.** :func:`strip_subject` cuts the NPC's
  own name and a pronoun off the sentence start before ANY write. The
  resolver measured "Luisa wischt die Theke ab." closer to "Luisa liegt im
  Bett." than to its own alias "wischt die Theke ab" — the name dominates the
  vector. The prompt asks for verb-first sentences; the cut is the net under
  it.
"""
import json
import math
import re
from typing import Any, Callable, Dict, List, Optional

from app.core import places
from app.core.game_time import GameDuration, GameTime
from app.core.hooks import emit, get_provider
from app.core.log import get_logger
from app.core.timeutils import game_time

logger = get_logger("npc_actions")

TASK = "npc_action"

# Per-NPC cooldown stamps: name -> GAME time of its last action turn.
_last_action: Dict[str, GameTime] = {}

# Defaults mirror config_schema's `npc` section — a world whose config predates
# the section still ticks at the documented rate.
_DEFAULT_INTERVAL_MIN = 30
_DEFAULT_BATCH = 2

# The longest activity sentence we accept. `set_pose_intent` cuts the flavor
# to 120 chars anyway; this only keeps a runaway answer out of the write.
_MAX_ACTIVITY_CHARS = 200

# Completion budget of one turn. The answer is three short fields (a room id,
# one sentence, a pose key) plus an optional opening line — well under 100
# tokens — so this is a generous cap and still an upper bound on what a
# babbling model can cost per NPC per interval.
_MAX_ANSWER_TOKENS = 320

# The longest opening line (`say.line`) we put into the perception stream.
_MAX_LINE_CHARS = 300

# Match the scene director's bounded spoken-history window.
_RECENT_LINES = 6
_RECENT_FETCH = 24


# Pronouns a director sentence may open with — German and English, the two
# languages the standing tasks are written in. Whole words only.
_LEADING_PRONOUNS = ("er", "sie", "es", "he", "she", "it")


def strip_subject(text: str, npc_name: str) -> str:
    """The activity sentence without its subject at the START: the NPC's own
    name (whole, or any single part of it), then a pronoun of
    :data:`_LEADING_PRONOUNS`, a comma between them tolerated; when something
    was cut, the first letter left standing is upper-cased. Nothing after the
    subject changes. A sentence that was verb-first already comes back
    exactly as it was (casing included); one that consisted of the subject
    alone comes back empty (no activity).
    """
    rest = (text or "").strip()
    if not rest:
        return ""
    before = rest
    parts = [p for p in re.split(r"\s+", (npc_name or "").strip()) if p]
    names = sorted({(npc_name or "").strip(), *parts}, key=len, reverse=True)
    names = [n for n in names if n]
    if names:
        alt = "|".join(re.escape(n) for n in names)
        rest = re.sub(rf"^(?:{alt})\b[,\s]*", "", rest, count=1, flags=re.IGNORECASE)
    alt = "|".join(_LEADING_PRONOUNS)
    rest = re.sub(rf"^(?:{alt})\b[,\s]*", "", rest, count=1, flags=re.IGNORECASE)
    rest = rest.strip()
    if rest == before or not rest:
        return rest
    return rest[0].upper() + rest[1:]


def _solo_pose_keys() -> List[str]:
    """The catalog's solo pose keys, in catalog order — the menu the director
    picks from. Pair poses are left out: a lone NPC has nobody to bind; so are
    the poses of a package that is not active."""
    from app.core.pose_catalog import activity_catalog, package_active
    return [k for k, e in activity_catalog().items() if e.get("participants", 1) == 1 and package_active(k)]


def _pose_from_answer(answer: Dict[str, Any], pose_keys: List[str]) -> str:
    """The answer's ``pose`` when it names a key of ``pose_keys`` (case and
    padding tolerated, like a room id), else ``""`` — the fallback signal."""
    raw = str(answer.get("pose") or "").strip().lower()
    if not raw:
        return ""
    return next((k for k in pose_keys if k.lower() == raw), "")


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def _enabled() -> bool:
    from app.core import config
    return bool(config.get("npc.action_tick_enabled", True))


def _interval() -> GameDuration:
    from app.core import config
    try:
        minutes = int(config.get("npc.action_interval_game_minutes",
                                 _DEFAULT_INTERVAL_MIN))
    except (TypeError, ValueError):
        minutes = _DEFAULT_INTERVAL_MIN
    return GameDuration.of(minutes=max(1, minutes))


def _batch() -> int:
    from app.core import config
    try:
        return max(1, int(config.get("npc.action_batch", _DEFAULT_BATCH)))
    except (TypeError, ValueError):
        return _DEFAULT_BATCH


# ---------------------------------------------------------------------------
# Candidate selection
# ---------------------------------------------------------------------------

def _is_busy(name: str, profile: Dict[str, Any]) -> bool:
    """True while the NPC is tied up in a running pair interaction.

    ``interaction_engine.get_interaction`` is the one existing predicate for
    "currently interacting" — a validated interaction record on the profile.
    Moving such an NPC would tear its partner out of a clip that is still
    playing (``set_pose_intent`` ends the interaction for BOTH of them), so
    the tick simply waits for the next round.
    """
    try:
        from app.core.interaction_engine import get_interaction
        return get_interaction(name, profile) is not None
    except Exception as e:  # noqa: BLE001 — a broken record is not a reason to move
        logger.debug("interaction check for %s failed: %s", name, e)
        return True


def _in_chat(name: str) -> bool:
    """True while an avatar is talking to this NPC right now.

    THE SAME RULE the AgentLoop gates its own turns on, not a second
    definition of "in chat": ``_minutes_since_last_chat_with_avatar`` against
    its HOT window (``_IN_CHAT_HOT_MIN``). Every temporary NPC carries
    ``talk_to``, so without this the tick could walk the innkeeper down to
    the cellar and overwrite her activity while the player is still writing
    to her.

    The import is lazy because everything in this module is: ``agent_loop``
    pulls in the perception layer at module load, and this module is reached
    from the world tick.

    An unreadable answer counts as "not in chat" — that is what the helper
    itself does with a broken row (it returns None), and a chat check that
    cannot be made must not silence the whole tick.
    """
    try:
        from app.core.agent_loop import (_IN_CHAT_HOT_MIN,
                                         _minutes_since_last_chat_with_avatar)
        minutes = _minutes_since_last_chat_with_avatar(name)
        return minutes is not None and minutes < _IN_CHAT_HOT_MIN
    except Exception as e:  # noqa: BLE001
        logger.debug("in-chat check for %s failed: %s", name, e)
        return False


def _in_party(name: str) -> bool:
    """True while a party makes this NPC's roaming turn a bad idea — EITHER role.

    A FOLLOWER has lost SetLocation and Move, and the party engine cancels its
    journey at the join: the leader's move is what carries it. So a roaming
    turn for a follower can only produce a journey somebody else deletes —
    and, until it is deleted, one walking away from the party it just joined.

    A LEADER is the other half of the same problem. Followers are dragged
    along by a LOCATION change only; a roaming journey to a free point inside
    the home area moves the leader and nobody else, so the party would be
    stranded at the place it set out from while its leader wanders the wood.
    """
    try:
        from app.core.party_engine import is_party_follower, is_party_leader
        return is_party_follower(name) or is_party_leader(name)
    except Exception as e:  # noqa: BLE001 — a broken party row is not a bar
        logger.debug("party check for %s failed: %s", name, e)
        return False


# ---------------------------------------------------------------------------
# Conversations (spec-npc-conversation § 3)
# ---------------------------------------------------------------------------

_MODES = ("off", "turns", "scene")


def conversation_mode() -> str:
    """``npc.conversation_mode`` — ``off``, ``turns`` or ``scene``; an unknown
    value reads as the default ``turns``."""
    from app.core import config
    mode = str(config.get("npc.conversation_mode", "turns") or "turns").strip().lower()
    return mode if mode in _MODES else "turns"


def avatar_at_place(name: str) -> bool:
    """True when a player-controlled avatar is at this NPC's place.

    Inside a location "the place" is the LOCATION — any room of it, so a
    conversation may already be running next door when the player walks in.
    For a location-less NPC (a home area) it is the circle of
    ``npc.spawn_radius_m`` around its point: the same radius that made the
    NPC exist. No avatar in the world at all → False.
    """
    from app.models.account import get_all_avatars
    from app.models.character import (get_character_current_location,
                                      get_character_pos)
    avatars = [a for a in get_all_avatars() if a]
    if not avatars:
        return False
    loc = get_character_current_location(name) or ""
    if loc:
        return any((get_character_current_location(a) or "") == loc
                   for a in avatars)
    pos = get_character_pos(name)
    if not pos:
        return False
    from app.core.npc_spawn import spawn_radius_m
    radius = spawn_radius_m()
    for a in avatars:
        apos = get_character_pos(a)
        if apos and math.hypot(apos["x"] - pos["x"], apos["z"] - pos["z"]) <= radius:
            return True
    return False


def present_partners(name: str) -> List[Dict[str, str]]:
    """The OTHER temporary NPCs this one could address right now:
    ``{name, role, task, activity}`` each.

    Earshot follows ``perception.addressable_for`` — the room plus the
    open-air hearing circle. Only temporary NPCs: avatars and
    ordinary characters are never offered (spec § 8). Asleep, travelling or
    mid-interaction ones are left out — they could not answer.
    """
    from app.models.character import (get_character_profile,
                                      get_effective_activity,
                                      is_character_sleeping, is_temporary_npc)
    from app.core.motion_orders import walking
    from app.core.perception import addressable_for
    names = addressable_for(name)
    out: List[Dict[str, str]] = []
    for other in names:
        if other == name or not is_temporary_npc(other):
            continue
        prof = get_character_profile(other) or {}
        if (is_character_sleeping(other) or prof.get("journey") or walking(other, profile=prof)
                or _is_busy(other, prof) or not action_available(other)):
            continue
        out.append({"name": other,
                    "role": str(prof.get("npc_slot_role") or "").strip(),
                    "task": str(prof.get("standing_task") or "").strip(),
                    "activity": get_effective_activity(other) or ""})
    return out


def _recent_conversation(name: str) -> List[Dict[str, str]]:
    """Recent spoken lines at the current place, oldest first.

    Use the bounded subjective room stream, including already-perceived
    addressed lines. Historical earshot is retained: moving away does not
    erase words that were already heard.
    """
    from app.core.perception import STORYTELLER_SPEAKER
    from app.models import perception_store
    from app.models.character import (get_character_current_location,
                                      get_character_current_room)

    location_id = get_character_current_location(name) or ""
    room_id = get_character_current_room(name) or ""
    rows = perception_store.get_character_room_stream(
        name, location_id, room_id, limit=_RECENT_FETCH, include_source=True)
    recent = []
    for row in rows:
        if row.get("source") == "movement":
            continue
        speaker = (row.get("meta") or {}).get("speaker") or ""
        line = row.get("content") or ""
        if not line.strip():
            continue
        recent.append({
            "speaker": "Narrator" if speaker == STORYTELLER_SPEAKER else speaker,
            "line": line,
        })
    return recent[-_RECENT_LINES:]


def talk_allowed(name: str, profile: Dict[str, Any]) -> bool:
    """May THIS turn open a conversation? Mode ``turns`` everywhere; mode
    ``scene`` only for an NPC with a home area (the director scene knows
    rooms only, § 4); ``off`` never — and always only with an avatar at the
    place.
    """
    mode = conversation_mode()
    if mode == "off":
        return False
    home = profile.get("npc_home")
    if mode == "scene" and not (isinstance(home, dict) and home):
        return False
    return avatar_at_place(name)


def _pair_pose_keys(names: List[str]) -> List[str]:
    """Catalog keys that have a complete pair clip — the menu for ``pair``.
    One name: what may be offered to it. Several (a scene): what may be
    offered to at least two of them."""
    try:
        from app.core.interaction_engine import offered_partner_poses
        offered = [[key for key, _kind in offered_partner_poses(name)] for name in names]
        need = min(2, len(names))
        return [key for key in dict.fromkeys(k for keys in offered for k in keys)
                if sum(key in keys for keys in offered) >= need]
    except Exception as e:  # noqa: BLE001
        logger.debug("pair pose keys unavailable: %s", e)
        return []


def _apply_talk(name: str, answer: Dict[str, Any],
                variables: Dict[str, Any], *, moved: bool) -> Dict[str, str]:
    """Apply the answer's ``say`` or ``pair`` — ``{"said_to": …}``,
    ``{"invited": …}`` or ``{}``.

    ``say`` wins over ``pair`` (one turn, one act). A turn that changes room
    does NEITHER: one does not walk out while opening a conversation, and a
    partner left behind in the old room could never bind the pair. A line is
    dropped as well when the addressee is not among the partners the prompt
    offered. The line goes into the perception stream like any spoken line,
    the room's energy starts over, and the ordinary cascade takes it from
    there — the addressee answers through the respond lane (task
    ``npc_talk``). ``pair`` records an invitation; the interact package's
    hook answers it for a temporary NPC.
    """
    if not variables.get("talk_allowed"):
        return {}
    if moved:
        logger.info("npc_action(%s): changes room this turn — nothing is said "
                    "or proposed", name)
        return {}
    if answer.get("action") is not None:
        provider = get_provider("npc_action_execute")
        if not provider:
            return {}
        try:
            result = provider(name, answer["action"], variables, moved=moved)
        except ValueError as error:
            logger.info("npc_action(%s): structured proposal rejected: %s", name, error)
            return {}
        return result if isinstance(result, dict) else {}
    present = {p["name"].casefold(): p["name"] for p in variables.get("present") or []
               if action_available(p["name"])}
    say = answer.get("say")
    if isinstance(say, dict) and str(say.get("line") or "").strip():
        to = present.get(str(say.get("to") or "").strip().casefold(), "")
        if not to:
            logger.info("npc_action(%s): say to %r, who is not here — dropped",
                        name, say.get("to"))
            return {}
        line = str(say["line"]).strip()[:_MAX_LINE_CHARS]
        from app.core.perception import record_utterance
        from app.models.character import (get_character_current_location,
                                          get_character_current_room)
        loc = get_character_current_location(name) or ""
        room = get_character_current_room(name) or ""
        uid = record_utterance(speaker=name, content=line, volume="normal",
                               addressees=[to], location_id=loc, room_id=room,
                               source="npc_action")
        if uid is None:
            logger.info("npc_action(%s): line to %s not recorded — nothing was "
                        "said this turn", name, to)
            return {}
        try:
            from app.core.agent_loop import get_agent_loop
            loop = get_agent_loop()
            loop.reset_room_energy(loc, room, name)
            loop.dispatch_room_reactions(speaker=name, content=line,
                                         volume="normal", location_id=loc,
                                         room_id=room, addressees=[to],
                                         is_avatar=False, utterance_id=uid)
        except Exception as e:  # noqa: BLE001 — the line is recorded either way
            logger.warning("npc_action(%s): cascade failed: %s", name, e)
        logger.info("npc_action(%s): opens a conversation with %s", name, to)
        return {"said_to": to}
    pair = answer.get("pair")
    if isinstance(pair, dict):
        partner = present.get(str(pair.get("with") or "").strip().casefold(), "")
        pose = _pose_from_answer({"pose": pair.get("pose")},
                                 variables.get("pair_keys") or [])
        if not partner or not pose:
            logger.info("npc_action(%s): pair %r/%r unusable — dropped",
                        name, pair.get("with"), pair.get("pose"))
            return {}
        from app.core.interaction_engine import create_invite
        if create_invite(name, partner, pose):
            logger.info("npc_action(%s): invites %s to %s", name, partner, pose)
            return {"invited": partner}
        logger.info("npc_action(%s): invitation to %s for %s not recorded — "
                    "nothing was proposed this turn", name, partner, pose)
    return {}


def action_available(name: str) -> bool:
    """Whether an optional package permits an unrelated background action."""
    provider = get_provider("npc_action_available")
    return not provider or bool(provider(name))


def candidates() -> List[str]:
    """The NPCs that get an action turn in THIS check, at most ``action_batch``.

    Living temporary NPCs (``list_temporary_npcs`` is living-only, so a pooled
    NPC waiting for its assets is already out), standing somewhere OR carrying
    a home area, awake, not mid-interaction, not mid-conversation with an
    avatar, cooldown elapsed.
    """
    if not _enabled():
        return []
    from app.core.motion_orders import walking
    from app.models.character import (get_character_current_location,
                                      get_character_profile,
                                      get_character_status,
                                      list_temporary_npcs)

    now = game_time()
    interval = _interval()
    batch = _batch()
    picked: List[str] = []
    for name in list_temporary_npcs():
        if len(picked) >= batch:
            break
        try:
            if get_character_status(name):
                continue          # pooled or otherwise not in the world
            last = _last_action.get(name)
            if last is not None:
                _delta = now - last
                if _delta < GameDuration.ZERO:
                    # Game clock set backwards -> re-anchor to now instead of
                    # standing still until the clock has caught up again
                    # (same treatment as random_events.check_and_generate).
                    _last_action[name] = now
                    continue
                if _delta < interval:
                    continue
            profile = get_character_profile(name) or {}
            home = profile.get("npc_home")
            if not (get_character_current_location(name) or "") and not home:
                # NOWHERE AT ALL. An NPC with a home area is allowed to stand
                # out in the open (that is the point of it); one without is
                # simply not in the world.
                continue
            if profile.get("is_sleeping"):
                continue
            if profile.get("journey") or walking(name, profile=profile):
                # ON THE ROAD (a journey, or a walk order until its flip —
                # plan E3 decision 20: no new stroll or room change before). During a journey `current_location` is whatever
                # transit cell the travel ticker last wrote, so this NPC would
                # be asked to pick a room of a place it is only passing
                # through — and the write would land on a character the ticker
                # is still moving. Same guard the wanderer tick uses
                # (`npc_spawn._settle_wanderer`: "still walking = nothing to
                # do"); arriving makes it a candidate again.
                continue
            if home and _in_party(name):
                continue
            if not action_available(name):
                continue
            if _is_busy(name, profile):
                continue
            if _in_chat(name):
                continue
        except Exception as e:  # noqa: BLE001
            logger.debug("candidate check for %s failed: %s", name, e)
            continue
        picked.append(name)
    return picked


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

def _with_action_context(name: str, variables: Dict[str, Any]) -> Dict[str, Any]:
    variables["extension_prompt"] = ""
    provider = get_provider("npc_action_context")
    if provider:
        variables["extension_prompt"] = provider(name, variables) or ""
    blocks = [variables["extension_prompt"]] if variables["extension_prompt"] else []
    emit("character.prompt_context", character_name=name, mode=TASK, blocks=blocks)
    variables["extension_prompt"] = "\n\n".join(blocks)
    from app.core.quest_prompt import block_for
    variables["quest_block"] = block_for(name)
    from app.core.prop_actions import prompt_block
    variables["prop_actions_block"] = prompt_block(name)
    return variables


def _apply_solo_action(name: str, answer: Dict[str, Any],
                       variables: Dict[str, Any]) -> Dict[str, Any]:
    """Packages handle explicit solo actions independently of room speech."""
    from app.core import motion_orders
    from app.core.keyed_lock import keyed_lock
    from app.models.character import (get_character_profile, get_character_status,
                                      get_character_current_location,
                                      get_character_current_room)
    action = answer.get("action")
    result: Dict[str, Any] = {}
    if isinstance(action, dict):
        with keyed_lock("character_profile", name):
            profile = get_character_profile(name) or {}
            if (not profile or get_character_status(name) or profile.get("journey")
                    or motion_orders.walking(name, profile=profile)
                    or (get_character_current_location(name, profile=profile) or "") != variables["location_id"]
                    or (get_character_current_room(name, profile=profile) or "") != variables["current_room_id"]
                    or profile.get("npc_home") != variables["_home_origin"]):
                result.update(handled=True, success=False,
                              text="The action's placement is no longer current.")
            else:
                emit("npc.action_execute", character_name=name, action=action, result=result)
    return result


def prompt_vars(name: str) -> Dict[str, Any]:
    """Every variable ``tasks/npc_action.md`` needs, or ``{}`` when this NPC
    cannot be asked at all (no home area AND no location, or a location
    without rooms).

    Public because the smoke renders the template with exactly this set — a
    placeholder the module forgets is a StrictUndefined crash in production.

    BOTH variants always fill the SAME key set, the unused half empty:
    ``home`` is the switch the template branches on, and a key that exists in
    only one branch is a crash waiting for the other one. The conversation
    keys (``npc_goals``, ``arrival_reason``, ``dialogue_style``,
    ``talk_allowed``, ``present``, ``pair_keys``, ``recent``) are part of that set:
    ``talk_allowed`` is the switch for the talk block, and it is only True
    when there is somebody to talk to (``present`` non-empty).

    ``location_id`` rides along as bookkeeping the template ignores: it is the
    place the room list was taken from, and :func:`run_action_for` compares it
    against the character's location again before it writes anything. Both
    variants carry the real location/room; a home area only changes presentation.
    """
    from app.models.character import (get_character_current_location,
                                      get_character_current_room,
                                      get_character_profile,
                                      get_effective_activity)
    from app.models.world import (get_location_by_id, get_location_name,
                                  get_room_activity_hint, get_room_name)

    profile = get_character_profile(name) or {}
    talk = talk_allowed(name, profile)
    present = present_partners(name) if talk else []
    talk = talk and bool(present)
    extra = {
        "npc_goals": str(profile.get("npc_goals") or "").strip(),
        "arrival_reason": str(profile.get("arrival_reason") or "").strip(),
        "dialogue_style": str(profile.get("dialogue_style") or "").strip(),
        "talk_allowed": talk,
        "present": present,
        "pair_keys": _pair_pose_keys([name]) if talk else [],
        "recent": _recent_conversation(name) if talk else [],
    }
    home = profile.get("npc_home")
    if isinstance(home, dict) and home:
        from app.core.npc_home import describe
        label = describe(home)
        if label:
            return _with_action_context(name, {
                "location_id": get_character_current_location(name) or "",
                "npc_name": name,
                "npc_role": str(profile.get("npc_slot_role") or "").strip(),
                "standing_task": str(profile.get("standing_task") or "").strip(),
                "location_name": "",
                "current_room_id": get_character_current_room(name) or "",
                "current_room_name": "",
                "current_activity": get_effective_activity(name),
                "game_time_label": game_time().label(),
                "rooms": [],
                "home": label,
                "pose_keys": _solo_pose_keys(),
                **extra,
            })
        logger.warning("npc_action(%s): unreadable npc_home %r — asked as an "
                       "ordinary room NPC", name, home)

    location_id = get_character_current_location(name) or ""
    if not location_id:
        return {}
    location = get_location_by_id(location_id) or {}
    loc_occ = places.location_occupancy(location_id)     # ONE roster pass for all rooms
    rooms = []
    for room in (location.get("rooms") or []):
        room_id = str((room or {}).get("id") or "").strip()
        if not room_id:
            continue
        rooms.append({"id": room_id,
                      "name": get_room_name(location_id, room_id),
                      "hint": get_room_activity_hint(location_id, room_id),
                      "places": places.room_offer_short(location_id, room_id,
                                                        occ=loc_occ.get(room_id, {}))})
    if not rooms:
        return {}

    current_room = get_character_current_room(name) or ""
    return _with_action_context(name, {
        "location_id": location_id,
        "npc_name": name,
        "npc_role": str(profile.get("npc_slot_role") or "").strip(),
        "standing_task": str(profile.get("standing_task") or "").strip(),
        "location_name": get_location_name(location_id) or location_id,
        "current_room_id": current_room,
        "current_room_name": (get_room_name(location_id, current_room)
                              if current_room else ""),
        "current_activity": get_effective_activity(name),
        "game_time_label": game_time().label(),
        "rooms": rooms,
        "home": "",
        "pose_keys": _solo_pose_keys(),
        **extra,
    })


# ---------------------------------------------------------------------------
# LLM turn
# ---------------------------------------------------------------------------

def _parse_json(raw: str) -> Optional[Dict[str, Any]]:
    """The one JSON object in the answer; code fences and stray prose around
    it are tolerated, anything else is a parse failure."""
    from app.core.llm_json import loads_object
    return loads_object(raw)


def _ask(llm: Callable[..., Any], name: str, system_prompt: str,
         user_prompt: str, *, task: str = TASK, label: str = "NPC action",
         max_tokens: int = _MAX_ANSWER_TOKENS) -> Optional[Dict[str, Any]]:
    """One turn plus EXACTLY one repair attempt (the model gets its own broken
    answer back and is asked for valid JSON). ``None`` after that.

    Both turns are capped at ``max_tokens``: the answer is a few short
    fields, and an uncapped budget is what lets a chatty model write an essay
    per NPC per interval (feedback_validate_llm_guards).

    Shared with the director scene (``npc_scenes``), which passes its own
    ``task``, ``label`` and budget — the JSON-or-repair rule is the same. It
    also passes an EMPTY ``name``: the scene is about the room, not about one
    participant, so no character override may apply and the label carries no
    name in brackets.
    """
    suffix = f" ({name})" if name else ""
    response = llm(task=task, system_prompt=system_prompt,
                   user_prompt=user_prompt, agent_name=name,
                   label=f"{label}{suffix}",
                   max_tokens=max_tokens)
    raw = str(getattr(response, "content", "") or "")
    obj = _parse_json(raw)
    if obj is not None:
        return obj
    logger.info("%s(%s): unparsable answer, one repair attempt", task, name)
    repair = (f"{raw[:2000]}\n\n"
              "That was not valid JSON. Return the SAME content as a single "
              "valid JSON object — no markdown, no code fence, no explanation.")
    repair_suffix = f" ({name}, repair)" if name else " (repair)"
    response = llm(task=task, system_prompt=system_prompt, user_prompt=repair,
                   agent_name=name, label=f"{label}{repair_suffix}",
                   max_tokens=max_tokens)
    return _parse_json(str(getattr(response, "content", "") or ""))


def _resolve_room(raw: Any, rooms: List[Dict[str, Any]]) -> str:
    """The room id the answer means, or ``""``.

    Exact match first, then case-insensitive — a model that shouts an id back
    has not hallucinated one. A room the location does not have is never
    guessed at: the answer is discarded whole by the caller.
    """
    wanted = str(raw or "").strip()
    if not wanted:
        return ""
    ids = [r["id"] for r in rooms]
    if wanted in ids:
        return wanted
    folded = wanted.casefold()
    for room_id in ids:
        if room_id.casefold() == folded:
            return room_id
    return ""


def _apply_home_answer(name: str, answer: Dict[str, Any],
                       variables: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Apply the ROAMING variant's answer: the activity, then a talk or a walk.

    The answer carries one field. The destination is drawn here, not asked:
    ``npc_home.random_point`` knows the shape, the painted terrain and the
    neighbouring places, and a model asked for coordinates would invent them.

    THE ACTIVITY IS WRITTEN FIRST. ``set_pose_intent`` ends a running pair
    interaction, and it must not do that to a journey this function has just
    started; the other way round there is nothing to lose — the sentence
    describes what the NPC does on its way, and a walk that cannot start
    leaves an NPC that at least does something new where it stands.

    ``None`` when the answer names no activity at all: it is the only field,
    so an empty one is an unusable answer, not a silent walk.

    A turn that names no pose key and no ``say`` is written with the key
    ``walking``: such a turn ends in the walk below, so the walker is walking
    by construction and its sentence is never handed to the resolver.
    """
    from app.core.motion_orders import issue_walk
    from app.core.npc_home import random_point
    from app.models.character import (force_set_status, get_character_pos,
                                      get_character_profile)

    activity = strip_subject(str(answer.get("activity") or ""), name)[:_MAX_ACTIVITY_CHARS]
    if not activity:
        logger.info("npc_action(%s): the roaming answer names no activity — "
                    "discarded", name)
        return None
    profile = get_character_profile(name) or {}
    home = profile.get("npc_home") or {}
    solo = _apply_solo_action(name, answer, variables)
    if solo.get("handled"):
        if not solo.get("success"):
            return None
        pose = _pose_from_answer(answer, _solo_pose_keys())
        if not force_set_status(name, activity=activity, pose=pose or None):
            return None
        return {"name": name, "room": "", "activity": activity, "moved": False,
                "said_to": "", "invited": "", "action_result": solo}
    pose = _pose_from_answer(answer, _solo_pose_keys())
    from app.core.party_engine import is_party_follower
    follower = is_party_follower(name)
    if not pose and not answer.get("say") and not follower:
        # A silent roaming turn ends in a walk (below): the walker is
        # walking by construction, so the sentence never has to go through
        # the resolver — the "geht den Waldweg entlang" candidates came
        # from exactly this path (plan-pose-key-detail.md A4).
        pose = "walking"
    if not force_set_status(name, activity=activity, pose=pose or None):
        # The sentence named a two-person pose (nobody to share it with out
        # here) — the NPC keeps its old activity but still takes its walk.
        # Losing the whole tick over the wording would freeze it in place.
        logger.info("npc_action(%s): the roaming activity %r was not written "
                    "— walking anyway", name, activity[:60])

    talk = _apply_talk(name, answer, variables, moved=False)
    if talk.get("said_to") or talk.get("intent_id"):
        # Opening a conversation and walking off are two acts; this turn is
        # the conversation. The next turn draws the walk as usual.
        return {"name": name, "room": "", "activity": activity, "moved": False,
                "said_to": talk.get("said_to", ""),
                "invited": talk.get("invited", ""),
                **({"intent_id": talk["intent_id"]} if talk.get("intent_id") else {})}
    if follower:
        return {"name": name, "room": "", "activity": activity, "moved": False,
                "said_to": "", "invited": talk.get("invited", "")}

    pos = get_character_pos(name)
    here = (pos["x"], pos["z"]) if pos else None
    point = random_point(home, min_dist_from=here)
    moved = False
    if point is None:
        logger.info("npc_action(%s): nowhere to walk in its home area right "
                    "now — it stays where it is", name)
    else:
        # A walk order, not a journey (plan E3 decision 11): the server
        # estimates and flips, the clients walk it.
        _order, reason = issue_walk(name, point[0], point[1], reason="npc_roam")
        moved = reason == "ok"
        if not moved:
            logger.info("npc_action(%s): cannot walk to %s (%s)", name, point,
                        reason)
    logger.debug("npc_action(%s): %s%s", name, "roams " if moved else "",
                 activity)
    return {"name": name, "room": "", "activity": activity, "moved": moved,
            "said_to": "", "invited": talk.get("invited", "")}


def run_action_for(name: str, *,
                   llm: Optional[Callable[..., Any]] = None
                   ) -> Optional[Dict[str, Any]]:
    """Give ONE NPC its action turn and apply the answer.

    Returns what was written (``name``/``room``/``activity``/``moved``/``pose``,
    plus ``said_to``/``invited`` — the partner a conversation was opened with
    or a pair pose proposed to, empty when nothing of the kind happened), or
    ``None`` when the answer was unusable — unparsable twice, a room the
    location does not have, or a move the block rules deny. An unusable answer
    writes NOTHING, the activity included: it was composed for a room that
    does not exist or cannot be entered, so it describes nothing.

    An NPC with a home area takes the roaming branch instead
    (:func:`_apply_home_answer`): one field, no room, and the walk is drawn
    rather than asked.

    There is deliberately NO retry for transport failures here: ``llm_call``
    already makes up to three attempts along the routing fallback chain and
    puts a provider that refuses the connection into a 300 s cooldown. A retry
    on this level would run into exactly that cooldown and gain nothing — the
    turn it costs is the "one interval of quiet" the stamp below buys
    (2026-09-11 log analysis, finding B9).

    ``llm`` is injectable for the smoke; it has ``llm_call``'s call shape.
    """
    if not action_available(name):
        return None
    if llm is None:
        from app.core.llm_router import llm_call
        llm = llm_call

    variables = prompt_vars(name)
    if not variables:
        logger.debug("npc_action(%s): nowhere to act", name)
        return None
    from app.models.character import get_character_profile
    variables["_home_origin"] = (get_character_profile(name) or {}).get("npc_home")

    # The turn is spent from here on: the cooldown is stamped BEFORE the call,
    # so a model that errors or babbles costs one interval of quiet instead of
    # a retry on every single check.
    _last_action[name] = game_time()

    from app.core.prompt_templates import render_task
    system_prompt, user_prompt = render_task(TASK, **variables)
    answer = _ask(llm, name, system_prompt, user_prompt)
    from app.core.tool_call_log import record
    def _record_outcome(status, result):
        record(character=name, tool="npc_action", source="npc_action",
               tool_input=answer if answer is not None else "", status=status, result=result)
    if answer is None:
        logger.info("npc_action(%s): no usable answer", name)
        _record_outcome("discarded", "no usable answer")
        return None
    if not action_available(name):
        logger.info("npc_action(%s): execution became unavailable during the turn", name)
        _record_outcome("discarded", "execution became unavailable during the turn")
        return None

    if "prop_action" in answer:
        # Structured action wins over implicit status adoption in this turn.
        # The installed skill uses the same Core/consent as player requests.
        if (answer.get("room", variables["current_room_id"]) != variables["current_room_id"]
                or any(answer.get(key) for key in ("pose", "say", "pair", "action"))):
            _record_outcome("discarded", "prop action room or pose mismatch")
            return None
        from app.core.dependencies import get_skill_manager
        manager = get_skill_manager()
        skill = manager.get_skill("prop_action")
        available = manager.get_agent_tools(name)
        tool = next((tool for tool in available if skill and tool.name == skill.name), None)
        if not tool:
            _record_outcome("discarded", "prop action tool unavailable")
            return None
        from app.core.skill_gate import run_tool
        raw = run_tool(name, tool.name, lambda: tool.func(json.dumps(answer["prop_action"])),
                       tool_input=answer["prop_action"], source="npc_action")
        try:
            outcome = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return dict(name=name, room=variables["current_room_id"], moved=False,
                    action_result=outcome, said_to="", invited="") if outcome["status"] != "refused" else None
    if variables["home"]:
        # The solo-action guard rechecks placement and home before writing;
        # pooling or an admin move may have happened during the model call.
        result = _apply_home_answer(name, answer, variables)
        _record_outcome("ok" if isinstance(result, dict) else "discarded",
                result if isinstance(result, dict) else "home answer unusable")
        return result

    # THE PLACE MUST STILL BE THE PLACE. A turn takes seconds and the world
    # keeps running through it — a journey settling, an admin move, a party
    # pulling the NPC along. The room list came from ONE location; writing an
    # id from it into a location that does not have that room would leave an
    # invalid `room_id` behind for perception and the 3D client. The next tick
    # asks again, with the new place's rooms.
    from app.models.character import get_character_current_location
    location_id = variables["location_id"]
    location_now = get_character_current_location(name) or ""
    if location_now != location_id:
        logger.info("npc_action(%s): moved from %s to %s during the turn — "
                    "answer discarded", name, location_id, location_now)
        _record_outcome("discarded", "moved during the turn")
        return None

    rooms = variables["rooms"]
    room = _resolve_room(answer.get("room"), rooms)
    if not room:
        logger.info("npc_action(%s): answer names room %r, which this place "
                    "does not have — discarded", name, answer.get("room"))
        _record_outcome("discarded", f"room {answer.get('room')!r} not on this place")
        return None

    activity = strip_subject(str(answer.get("activity") or ""), name)[:_MAX_ACTIVITY_CHARS]
    pose = _pose_from_answer(answer, variables["pose_keys"])
    current_room = variables["current_room_id"]
    moved = room != current_room
    from app.core.party_engine import is_party_follower
    if is_party_follower(name):
        room, moved = current_room, False
    if moved and answer.get("action") is not None:
        logger.info("npc_action(%s): cannot leave while making a structured proposal", name)
        _record_outcome("discarded", "cannot leave while making a structured proposal")
        return None

    if moved:
        from app.models.rules import check_access
        allowed, reason = check_access(name, location_id, room_id=room)
        if not allowed:
            logger.info("npc_action(%s): move to %s blocked (%s)",
                        name, room, reason)
            _record_outcome("blocked", reason)
            return None

    solo = _apply_solo_action(name, answer, variables)
    if solo.get("handled") and not solo.get("success"):
        _record_outcome("error", solo)
        return None

    from app.core import motion_orders
    from app.models.character import force_set_status
    # A room change is a walk order (plan E3 decision 10): the start is read
    # BEFORE the setter writes the new room and its stand point.
    walk_start = motion_orders.start_of(name) if moved else None
    written = force_set_status(name, room=room if moved else None,
                               activity=activity or None,
                               pose=pose or None)
    if not written:
        _record_outcome("error", "status write failed")
        return None
    if moved:
        motion_orders.walk_room_change(name, walk_start, reason="npc_action")
    talk = {} if solo.get("handled") else _apply_talk(name, answer, variables, moved=moved)
    logger.debug("npc_action(%s): %s%s%s", name,
                 f"-> {room} " if moved else "",
                 f"[{pose}] " if pose else "", activity)
    result = {"name": name, "room": room, "activity": activity, "moved": moved,
            "pose": pose, "said_to": talk.get("said_to", ""),
            "invited": talk.get("invited", ""),
            **({"intent_id": talk["intent_id"]} if talk.get("intent_id") else {}),
            **({"action_result": solo} if solo.get("handled") else {})}

    _record_outcome("ok", result)
    return result


# ---------------------------------------------------------------------------
# The sub-task
# ---------------------------------------------------------------------------

def _sub_npc_actions() -> None:
    """World-Admin-Tick sub-task: give the due NPCs their action turn.

    The 60 s in ``_SUB_TASKS`` are only how often this LOOKS; the real rhythm
    is the per-NPC GAME cooldown checked in :func:`candidates`.
    """
    try:
        acted = 0
        for name in candidates():
            try:
                if run_action_for(name):
                    acted += 1
            except Exception as e:  # noqa: BLE001 — one NPC must not stop the rest
                # WARNING, not debug: a provider that is down or a template
                # that no longer renders makes every NPC stand still, and at
                # debug level the world just looks lifeless for no reason.
                logger.warning("npc_action(%s) failed: %s", name, e)
        if acted:
            logger.info("npc_actions: %d NPC(s) acted", acted)
    except Exception as e:  # noqa: BLE001
        logger.debug("npc_actions sub error: %s", e)
