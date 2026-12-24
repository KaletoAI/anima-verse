"""Streaming agent: LLM streaming, tool detection, and execution events.

Routes consume structured events. Modes: no_tools (chat only), single (one
LLM), dual (tool and chat LLMs), and rp_first (narrative then tool decisions).
Content tools can trigger a narrative retry with their results."""
import asyncio
import re
import time

from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional, Tuple, Union, TYPE_CHECKING

from app.skills.base import TurnFacts
from app.core.log import get_logger
from app.core.prompt_templates import render as render_template
from app.utils.llm_logger import get_model_name

if TYPE_CHECKING:
    from app.core.tool_step_prompt import ToolStepPrompt

logger = get_logger("agent_loop")

# Match tokenizer artifacts emitted by LLMs.
_SPECIAL_TOKEN_RE = re.compile(r'<SPECIAL_\d+>|<\|[A-Z_]+\|>')

# Intent / EventResolved markers in tool-LLM answers. The intent pattern
# covers all three unified markers ([INTENT:], [INTENT_DONE:],
# [INTENT_PROGRESS:], app/models/intents.py) — the grammar itself is taught by
# shared/templates/llm/chat/intent_markers.md.
_INTENT_RE = re.compile(r'\[INTENT(?:_DONE|_PROGRESS)?:[^\]]+\]')
_EVENT_RESOLVED_RE = re.compile(r'\[EVENT_RESOLVED:\s*([^\]]+)\]')
_MOOD_MARKER_RE = re.compile(r'\*\*I\s+feel\s+(.+?)\*\*', re.IGNORECASE)
_ACTIVITY_MARKER_RE = re.compile(r'\*\*I\s+do\s+(.+?)\*\*', re.IGNORECASE)
_LOCATION_MARKER_RE = re.compile(r'\*\*I\s+am\s+at\s+(.+?)\*\*', re.IGNORECASE)


def intent_marker_help(indent: str = "") -> str:
    """The [INTENT:] marker grammar, rendered from the shared fragment.

    ONE text for both prompts that teach it: the character's own chat prompt
    includes ``chat/intent_markers.md`` directly, the rp_first tool-decision
    prompt (built in Python) renders it here. Without this the two used to
    drift — the tool prompt still asked for a marker syntax nothing parsed.
    """
    body = render_template("chat/intent_markers.md")
    if not indent:
        return body + "\n"
    return "".join(f"{indent}{line}\n" for line in body.splitlines())


def _intent_markers(text: str) -> str:
    """The unified [INTENT*:] marker lines of a text, one per line.

    The chat reply itself is cleaned before it is post-processed
    (``chat_engine.clean_response`` strips every marker), so the character's
    OWN markers have to be harvested from the raw answer before that — this is
    the one place that does it.
    """
    return "\n".join(m.group(0) for m in _INTENT_RE.finditer(text or ""))


def _extract_markers(tool_response: str, rp_response: str = "", *, rp_first: bool = False) -> str:
    """Markers harvested from the tool-LLM answer.

    Takes [INTENT*:...] and [EVENT_RESOLVED:...] as they are, plus the
    fallback markers **I feel**, **I do**, **I am at** — but only when they are
    NOT already in ``rp_response`` (duplicate avoidance). In rp_first,
    mood and pose belong to state extraction, so tool mood/pose are ignored.
    """
    markers = []
    for m in _INTENT_RE.finditer(tool_response):
        markers.append(m.group(0))
    for m in _EVENT_RESOLVED_RE.finditer(tool_response):
        markers.append(m.group(0))
    # Fallback markers apply only when absent from the narrative.
    if not rp_first and not _MOOD_MARKER_RE.search(rp_response):
        mm = _MOOD_MARKER_RE.search(tool_response)
        if mm:
            markers.append(mm.group(0))
    if not rp_first and not _ACTIVITY_MARKER_RE.search(rp_response):
        am = _ACTIVITY_MARKER_RE.search(tool_response)
        if am:
            markers.append(am.group(0))
    if not _LOCATION_MARKER_RE.search(rp_response):
        lm = _LOCATION_MARKER_RE.search(tool_response)
        if lm:
            markers.append(lm.group(0))
    return "\n".join(markers)

# ---------------------------------------------------------------------------
# Search-Intent Keywords (User-Input Detection)
# ---------------------------------------------------------------------------
# Detect requests for current information and add a search hint.

_SEARCH_INTENT_KEYWORDS_DE = [
    "was ist passiert", "was passiert", "was gibt es neues",
    "aktuelle nachrichten", "aktuelle news", "neuigkeiten",
    "letzte 24 stunden", "letzten 24 stunden",
    "was wirklich passiert", "wirklich passiert",
    "echte nachrichten", "echte news", "echte informationen",
    "suche nach", "such mal", "recherchiere", "recherchier mal",
    "google mal", "schau mal nach", "schau nach",
    "was passiert gerade", "was passiert in der welt",
    "informationen aus dem internet", "aus dem netz",
    "gibt es neuigkeiten", "gibt es news",
    "hast du nachrichten", "was sagen die nachrichten",
    "breaking news", "schlagzeilen",
]

_SEARCH_INTENT_KEYWORDS_EN = [
    "what happened", "what's happening", "what is happening",
    "latest news", "recent news", "current events",
    "last 24 hours", "past 24 hours",
    "real information", "real news", "actually happened",
    "search for", "look up", "google",
    "what's going on in the world", "what's new",
    "any news", "news about", "headlines",
    "breaking news", "current situation",
]

_SEARCH_INTENT_KEYWORDS = _SEARCH_INTENT_KEYWORDS_DE + _SEARCH_INTENT_KEYWORDS_EN

# {tool} = the available SEARCH_INTENT-flagged tool (declared by the search
# skill's manifest) — resolved at runtime, no tool name hardcoded here.
_SEARCH_INTENT_HINT = (
    "\n\n[SYSTEM HINT: The user is asking about real-world events or current information. "
    "You MUST use {tool} to find this information. Do NOT answer from memory or make up facts. "
    "Call {tool} with a relevant search query BEFORE giving your response.]"
)

# ---------------------------------------------------------------------------
# Deferred Tool Input Enrichment
# ---------------------------------------------------------------------------

def _inject_rp_context(tool_input: str, rp_response: str, user_input: str = "") -> str:
    """Inject the narrative response and user input into tool input.

    The response describes character changes; the user input supplies avatar
    changes that cannot be inferred from the character response alone."""
    if not rp_response and not user_input:
        return tool_input

    import json as _json
    stripped = tool_input.strip()
    if stripped.startswith("{"):
        try:
            data = _json.loads(stripped)
            if rp_response:
                data["rp_context"] = rp_response
            if user_input:
                data["user_input"] = user_input
            return _json.dumps(data, ensure_ascii=False)
        except Exception:
            pass

    # Fallback: JSON wrapper around the text input
    wrapper: Dict[str, Any] = {"prompt": tool_input}
    if rp_response:
        wrapper["rp_context"] = rp_response
    if user_input:
        wrapper["user_input"] = user_input
    return _json.dumps(wrapper, ensure_ascii=False)


def is_error_result(text: Any) -> bool:
    """Shared failure boundary for legacy prose and structured tool results."""
    if isinstance(text, str):
        stripped = text.strip()
        if stripped.lower().startswith(("error", "fehler")):
            return True
        if not stripped.startswith("{"):
            return False
        import json
        try:
            text = json.loads(stripped)
        except (ValueError, TypeError):
            return False
    return (isinstance(text, dict) and
            (text.get("success") is False or text.get("ok") is False
             or bool(text.get("error")) or text.get("status") in ("refused", "failed", "error")))


def report_deferred_failure(character: str, tool_name: str, result: Any, *,
                            speaker: str = "", notify: bool = True) -> bool:
    """Make a failed DEFERRED tool visible — to the character and the player.

    A deferred tool (a photo, a video, a post) runs after the reply, so its
    answer never reaches the chat model: without this a failed render passed
    in silence and the character went on claiming the picture it never took.
    On an error answer (``is_error_result``) three things happen:

    * a WARNING with the tool's answer in it;
    * a narrator line in the room that names the action: the skill's own
      ``FAILURE_LINE`` (``_failure_line``), else a generic line — the core
      never names a skill (R1). NOT display_only, so the character reads in
      its own transcript that nothing came of it. ``react=False``: a failure
      is no cue for the room to chime in;
    * a notification to the avatar involved (``speaker`` unless that is the
      "user" sentinel, else the active character — and only when that one is
      player-controlled; without an avatar none). ``notify=False`` for
      runs no player took part in (autonomous thought/act/story streams):
      the narrator line is enough there, a banner would be noise.
      The wrapper is translated, the technical reason stays raw.

    The line is written in the avatar's language (``"de"`` when it has none
    set), without an avatar in the character's own. Returns True when the
    result was a failure and was reported. Never raises. Of a character that
    was retired in a world variant meanwhile only the log hears.
    """
    if not is_error_result(result):
        return False
    reason = str(result).strip()
    logger.warning("Deferred tool %s of %s failed: %s", tool_name, character,
                   reason[:300])
    from app.core.variant_gate import inactive_reason
    if inactive_reason(character):
        return True
    try:
        from app.core.i18n import t
        from app.core.perception import announce_action
        from app.models.account import get_active_character, is_player_controlled
        from app.models.character import get_character_language
        who = (speaker or "").strip()
        avatar = "" if not notify else (
            who if who and who.lower() != "user"
            else (get_active_character() or "").strip())
        # Only a REAL avatar gets the notification: a speaking NPC (a
        # character-to-character turn) has no player to tell.
        if avatar == character or (avatar and not is_player_controlled(avatar)):
            avatar = ""
        lang = ((get_character_language(avatar) or "de") if avatar
                else (get_character_language(character) or "de"))
        announce_action(
            character,
            t(_failure_line(tool_name), lang).format(actor=character),
            source="tool_failed", react=False)
        if avatar:
            from app.models.notifications import create_notification
            create_notification(
                character,
                t("{actor} could not complete {tool}: {reason}", lang).format(
                    actor=character, tool=tool_name, reason=reason),
                notification_type="tool_failed",
                metadata={"to": avatar, "tool": tool_name})
    except Exception as e:  # noqa: BLE001 — feedback must never break a turn
        logger.debug("report_deferred_failure(%s, %s) failed: %s",
                     character, tool_name, e)
    return True


def current_pose_text(character_name: str) -> str:
    """The character's current pose as ``<key>`` or ``<key>: <detail>``.

    The same shape the **I do** marker and the extraction write, so a prompt
    can show a writer what it would overwrite. "" when no pose is set.
    """
    if not character_name:
        return ""
    try:
        from app.models.character import (get_character_pose_flavor,
                                          get_effective_pose_key)
        key = (get_effective_pose_key(character_name) or "").strip()
        if not key:
            return ""
        detail = (get_character_pose_flavor(character_name) or "").strip()
        return f"{key}: {detail}" if detail and detail != key else key
    except Exception as e:  # noqa: BLE001 — a prompt line, never a failure
        logger.debug("current_pose_text(%s) failed: %s", character_name, e)
        return ""


def pose_keep_rule(character_name: str) -> str:
    """The per-turn pose note for the **I do** marker: the current pose plus
    the rule that keeps it. Per turn only (it changes) — never part of a
    cached system prompt."""
    cur = current_pose_text(character_name)
    head = f"Current pose: {cur}. " if cur else ""
    return (f"{head}Emit **I do** only when the text shows the body clearly "
            f"changing shape; a glance, a gesture, looking at or holding "
            f"something, or thinking is NOT a new pose — then emit no **I do** "
            f"marker and the current pose stays.")


_GENERIC_FAILURE_LINE = "{actor} tries, but it does not work out — nothing came of it."


def _failure_line(tool_name: str) -> str:
    """The English narrator line for a failed tool: the skill's own
    ``FAILURE_LINE`` declaration (it names the action, e.g. taking a photo),
    else the generic line. Both go through ``t()``; ``{actor}`` is the only
    placeholder. No tool name here (R1)."""
    try:
        from app.core.dependencies import get_skill_manager
        skill = get_skill_manager().get_skill_by_name(tool_name)
        line = str(getattr(skill, "FAILURE_LINE", "") or "") if skill else ""
    except Exception:
        line = ""
    return line if "{actor}" in line else _GENERIC_FAILURE_LINE


def _defers_for_attachment(tool_name: str, tool_input: str) -> bool:
    """True when a tool call must run AFTER the deferred image tools of the
    same turn — its input references an attachment (this turn's generated
    image) that only exists then. The check is the SKILL's own
    ``defer_for_attachment`` declaration (wave 4) — no tool name here."""
    try:
        from app.core.dependencies import get_skill_manager
        skill = get_skill_manager().get_skill_by_name(tool_name)
        return bool(skill and skill.defer_for_attachment(tool_input or ""))
    except Exception:
        return False


def _attachment_sends_last(
    pending: List[Tuple[str, str]]
) -> List[Tuple[str, str]]:
    """Stable sort: calls that wait for this turn's attachment run after the
    image tools that produce it (the skill's own ``defer_for_attachment``)."""
    return sorted(
        pending,
        key=lambda m: 1 if _defers_for_attachment(m[0], m[1]) else 0,
    )


# End-of-stream sentinel for safe_anext.
_STREAM_END = object()


# Singleton tools set state (no append behaviour) — on multiple calls within
# one stream all calls would run in sequence and only the last one would
# stick. We therefore keep only the last call per stream. Which tools are
# singletons is declared by the skills themselves (SINGLETON flag — class
# attribute or plugin.yaml `singleton: true`), never by name here (F7/R1).
def _singleton_tool_names() -> frozenset:
    try:
        from app.core.dependencies import get_skill_manager
        return get_skill_manager().tool_names_with_flag("SINGLETON")
    except Exception:
        return frozenset()


def _suppress_in_person_tool_names() -> frozenset:
    """Tools declared SUPPRESS_IN_PERSON (movement verbs) — hidden while the
    conversation partners share a room."""
    try:
        from app.core.dependencies import get_skill_manager
        return get_skill_manager().tool_names_with_flag("SUPPRESS_IN_PERSON")
    except Exception:
        return frozenset()


def _speech_tool_names() -> frozenset:
    """Tools declared DELIVERS_SPEECH — the verbs through which spoken
    dialogue reaches someone (TalkTo/SendMessage declare it, F7)."""
    try:
        from app.core.dependencies import get_skill_manager
        return get_skill_manager().tool_names_with_flag("DELIVERS_SPEECH")
    except Exception:
        return frozenset()


def _remote_comm_tool_names() -> frozenset:
    """Tools declared REMOTE_COMM — verbs that reach characters NOT present."""
    try:
        from app.core.dependencies import get_skill_manager
        return get_skill_manager().tool_names_with_flag("REMOTE_COMM")
    except Exception:
        return frozenset()


# ----------------------------------------------------------------------
# rp_first tool-decision prompt — ONE source for both paths
# (tool_step_prompt.build_tool_step_prompt, used by every rp_first caller).
# Everything below is derived from the character's ACTUAL tool inventory;
# the core never names a skill (R1).
# ----------------------------------------------------------------------

def decision_tools(tools, *, suppress_in_person: bool):
    """The tools the decision prompt may offer for THIS turn.

    In an in-person conversation the SUPPRESS_IN_PERSON verbs (movement) are
    discarded on execution — whoever answers does not walk away mid-sentence.
    The decision is made per turn by the caller (medium == "in_person") and
    never changes while the turn runs, so offering those verbs in the prompt
    can only produce calls that are thrown away. Same reasoning as the party
    follower who has no movement verb at all: what cannot run is not offered.
    They stay in tools_dict — the execution-side gate is the hard guarantee,
    this is only the prompt.
    """
    if not suppress_in_person:
        return tools
    suppressed = _suppress_in_person_tool_names()
    if isinstance(tools, dict):
        return {k: v for k, v in tools.items() if k not in suppressed}
    return [tool for tool in tools or () if getattr(tool, "name", tool) not in suppressed]


def tool_step_presence(character: str) -> tuple[str, ...]:
    """The shared room + open-air addressability roster for tool availability."""
    from app.core.perception import addressable_for
    from app.models.account import get_active_character
    names = addressable_for(character)
    avatar = get_active_character()
    # Preserve the tool prompt's avatar-first presentation without changing
    # membership or imposing a second presence gate.
    if avatar in names:
        names = [avatar] + [name for name in names if name != avatar]
    return tuple(names)


def turn_tools(tools, facts: TurnFacts, *, rp_first: bool) -> tuple[list, dict[str, str]]:
    """Apply package-declared availability to one turn without changing inventory."""
    from app.core.dependencies import get_skill_manager
    from app.core.flag_lifecycle import inactive_clearing_tools

    candidates = decision_tools(
        tools, suppress_in_person=facts.mode == "respond" and facts.partner in facts.present)
    manager = get_skill_manager()

    def skill_for(tool):
        if hasattr(tool, "available_now"):
            return tool
        return manager.get_skill_by_name(getattr(tool, "name", tool))

    original = list(tools or ())
    candidates = list(candidates or ())
    hidden = {getattr(t, "name", t): "suppressed in person" for t in original if t not in candidates}
    inactive = inactive_clearing_tools(facts.character, candidates)
    offered = []
    for tool in candidates:
        skill = skill_for(tool)
        name = getattr(tool, "name", tool)
        reason = None
        if rp_first and getattr(skill, "POSE_SETTER", False):
            reason = "pose comes from the state extraction"
        elif name in inactive:
            reason = "state not active"
        elif skill is not None:
            reason = skill.available_now(facts)
        if reason is None:
            offered.append(tool)
        else:
            hidden[name] = reason
    return offered, hidden


def _room_speech_tools(tools: Dict[str, Any]) -> List[str]:
    """Available verbs that deliver spoken words to someone in the SAME room
    (DELIVERS_SPEECH without REMOTE_COMM)."""
    speech = _speech_tool_names()
    remote = _remote_comm_tool_names()
    return [n for n in (tools or {}) if n in speech and n not in remote]


def speech_turn_note(tools: Dict[str, Any], is_thought: bool) -> str:
    """Turn-kind note about the room-speech verb ('' when none is available).

    Speech handling differs by turn kind. In a CHAT turn the RP prose IS the
    reply (recorded/streamed to the addressee), so the speech verb is only for
    a THIRD person. In a THOUGHT turn the prose is discarded after this
    decision — spoken dialogue reaches the room ONLY through the speech verb,
    otherwise it is silently dropped (plan-thought-speech-dropped.md).
    """
    verbs = _room_speech_tools(tools)
    if not verbs:
        return ""
    verb = " / ".join(verbs)
    if is_thought:
        return (
            f"   SPEECH IN THIS AUTONOMOUS TURN: the character's prose is NOT delivered to "
            f"anyone — quoted dialogue, a called-out line or a whisper reaches a person in "
            f"the room ONLY through {verb}. Route every line the character speaks through it, "
            f"using the JSON input its tool description specifies (the spoken words verbatim, "
            f"plus the volume when the prose says whispering/shouting). NEVER drop dialogue.\n")
    return (
        f"   SPEECH IN THIS CHAT TURN: the character's prose already reaches the person they "
        f"are talking to — use {verb} ONLY to pass something on to a THIRD person present in "
        f"the room, never for the conversation partner.\n")


def tool_state_note(agent_name: str, tools: Dict[str, Any],
                    indent: str = "   ") -> str:
    """Which package-declared states are running right now ('' when no
    offered verb ends one) — for the tool-decision prompt. The lines come
    from the flag-lifecycle executor, which knows no flag by name. The
    names the offered verbs take (:func:`decision_menu_note`) and the open
    questions to the character (:func:`open_questions_note`) follow."""
    note = ""
    try:
        from app.core.flag_lifecycle import decision_state_lines
        lines = decision_state_lines(agent_name, list(tools or {}))
    except Exception as exc:  # noqa: BLE001 — the prompt works without it
        logger.debug("tool state note failed for %s: %s", agent_name, exc)
        lines = []
    if lines:
        body = "".join(f"{indent}{line}\n" for line in lines)
        note = (f"{indent}CURRENT STATES (as the server has them right now — they decide "
                f"which of these tools can still do anything):\n{body}")
    return note + decision_menu_note(agent_name, tools, indent) + open_questions_note(agent_name, tools, indent)


def decision_menu_note(agent_name: str, tools: Dict[str, Any],
                       indent: str = "   ") -> str:
    """The names each offered verb takes for ``agent_name`` — the skill's
    own ``decision_menu`` (the clothes for the outfit verb, say); ``''``
    when no offered verb declares one. The tool LLM reads the roleplay
    prose, not the character's prompt: without the menu it took a name
    from the prose ("rotes Mieder") that matched no item ("Red Mieder")."""
    try:
        from app.core.dependencies import get_skill_manager
        manager = get_skill_manager()
    except Exception as exc:  # noqa: BLE001 — the prompt works without it
        logger.debug("decision menu note failed for %s: %s", agent_name, exc)
        return ""
    note = ""
    for name in tools or {}:
        skill = manager.get_skill_by_name(name)
        try:
            lines = [str(line) for line in (skill.decision_menu(agent_name) if skill else []) if line]
            heading = getattr(skill, "decision_menu_heading", "")
        except Exception as exc:  # noqa: BLE001 — one skill must not break the prompt
            logger.debug("decision menu of %s failed for %s: %s", name, agent_name, exc)
            continue
        try:
            context_fn = getattr(skill, "tool_decision_context", None)
            context = context_fn(agent_name) if context_fn else ""
        except Exception as exc:  # An optional state line must not hide valid inputs.
            logger.debug("decision context of %s failed for %s: %s", name, agent_name, exc)
            context = ""
        if context:
            # Named, so the line cannot be read as part of the menu above it.
            note += f"{indent}{name}: {context}\n"
        if lines:
            body = "".join(f"{indent}- {line}\n" for line in lines)
            # A menu line may carry a note in brackets (an outfit piece's
            # slots, "worn"); the verb matches the name in front of it.
            hint = (" (a part in brackets is a note, not part of the name)"
                    if any("(" in line for line in lines) else "")
            heading = heading or f"takes these names — copy one exactly{hint}"
            note += f"{indent}{name} {heading}:\n{body}"
    return note


def open_questions_note(agent_name: str, tools: Dict[str, Any],
                        indent: str = "   ") -> str:
    """The questions someone put to ``agent_name`` that one of its offered
    verbs answers — an invitation waiting for yes or no — with the exact
    call for each answer; ``''`` when there is none.

    The lines come from the provider ``tool_decision.open_questions``
    (``fn(agent_name, tool_names) -> list[str]``): the package that owns the
    verb owns the question and its wording (R1). A reader that calls tools
    needs it — the rp_first tool decision, and the chat prompt of a ``single``
    character: the invitation's hint in the roleplay prompt is prose only,
    and "Kai suggests X" alone once made the tool LLM accept a different
    action than the one asked."""
    from app.core.hooks import get_providers
    lines = []
    for provider in get_providers("tool_decision.open_questions"):
        try:
            contribution = [str(line) for line in provider(agent_name, list(tools or {})) or [] if line]
            lines.extend(contribution)
        except Exception as exc:  # One provider must not hide other questions.
            logger.debug("open questions provider failed for %s: %s", agent_name, exc)
    if not lines:
        return ""
    body = "".join(f"{indent}- {line}\n" for line in lines)
    return (f"{indent}OPEN QUESTIONS to {agent_name} — someone is waiting for the answer. "
            f"Decide each from what the character's reply says or does: agreement is the "
            f"yes call with exactly the action asked, refusal the no call, a reply that "
            f"leaves it open no call at all. Answering the question asked is not acting "
            f"on the user's words:\n{body}")


def tool_decision_guardrails(tools: Dict[str, Any],
                             *, with_markers: bool = True) -> str:
    """Anti-hallucination rules for the tool-decision prompt (A3.2b/F2).

    Measured failure modes: whole invented dialogues (the replies of OTHER
    figures turned into own speech calls) and several contradictory
    state-setting calls in one answer. Both are addressed in the prompt, not
    in the parser.
    """
    lines = []
    verbs = _room_speech_tools(tools)
    if verbs:
        lines.append(
            f"  - Only lines the character SPEAKS THEMSELVES in the text above become "
            f"{' / '.join(verbs)} calls — verbatim. Never turn another figure's reply into "
            f"a call of your own, and never continue or invent dialogue beyond the prose.")
    singles = [n for n in (tools or {}) if n in _singleton_tool_names()]
    if singles:
        lines.append(
            f"  - At most ONE call per answer for each of: {', '.join(singles)}. Each of them "
            f"SETS a state the character ends the turn in, so contradicting calls cancel each "
            f"other out — decide on the final state and call it exactly once.")
    if with_markers:
        # Only where the marker may still travel — the caller decides that
        # (streaming: routes/chat._marker_travel_refusal). Naming a marker a
        # character may not use is how it ends up writing one anyway.
        lines.append(
            "  - At most ONE **I am at ...** marker per answer, for the destination the "
            "character actually reaches.")
    if not lines:
        return ""
    return "   HARD RULES:\n" + "\n".join(lines) + "\n"


# Quote pairs recognized by the B-lite speech net: „…“/„…”/„…" · “…” · "…" ·
# «…» · »…« · ‚…‘ — RP models close a German „-quote with a straight " often
# enough that the first pair accepts it too.
_QUOTE_PAIR_RE = re.compile(
    '„([^“”„"\n]+)["“”]'
    '|“([^”\n]+)”'
    '|"([^"\n]+)"'
    '|«([^»\n]+)»'
    '|»([^«\n]+)«'
    '|‚([^‘’\n]+)[‘’]'
)


# A quoted segment that sits in a JSON value position: the key in front of it
# ("detail": "…") is what a tool input looks like, not what a character says.
_JSON_VALUE_BEFORE_RE = re.compile(r'["“„][^"“”„\n]{1,40}["“”]\s*:\s*$')

# Written, not spoken: a writing VERB close in front of the quote turns it into
# a caption, a note or a post. Conjugated forms only, never bare stems — the
# nouns that share those stems are everyday scenery and must not swallow the
# dialogue next to them (Schreibtisch, Schreibblock, Schreibmaschine, Notiz,
# Notizbuch, Notizblock, Notierung, Tipp, Tippfehler, Post, Postkarte, Posten,
# Kritzelei, Skizze, Skizzierung, English note / notes / notebook / type /
# types / writing desk). Every alternative therefore ends on a word boundary,
# so a stem followed by more word characters does not match, and the forms a
# noun happens to share with a verb (notes, types) need the colon of a speech
# introduction to count.
_WRITTEN_CONTEXT_RE = re.compile(
    r"\b(?:"
    # German — schreiben / schrieb / geschrieben (also the separable forms;
    # vorgeschrieben/zugeschrieben/eingeschrieben/festgeschrieben are not
    # about writing at all, so the prefixes are listed instead of \w*)
    r"schreib(?:e|st|t|en|end)?\b"
    r"|schrieb(?:st|t|en)?\b"
    r"|(?:auf|nieder|hin|hinein|daneben|darunter|dazu|voll|mit|an|ab|drauf|"
    r"dran)?geschrieben\b"
    # tippen — "Tipp"/"Tipps"/"Tippfehler" need a conjugation ending to count
    r"|tipp(?:e|st|t|en)\b|getippt\b"
    # notieren — the noun "Notiz"/"Notizen"/"Notierung" is an object on the
    # table, only the conjugated verb is a writing act
    r"|notier(?:e|st|t|en|end|te|test|tet|ten)\b"
    # kritzeln / skizzieren — "Kritzelei"/"Skizze"/"Skizzierung" stay out
    r"|kritzel(?:e|st|t|n|te|ten)\b|kritzl(?:e|st|t|en)\b|gekritzelt\b"
    r"|skizzier(?:e|st|t|en|end|te|test|tet|ten)\b"
    # posten — only the conjugated German forms; the noun "Post"/"Posten" is mail
    r"|poste(?:t|te)?\b|gepostet\b"
    # caption wording is a written frame by itself
    r"|caption\w*|bildunterschrift\w*|untertitel\b"
    # English
    r"|writ(?:e|es)\b|wrote\b|written\b"
    # "noted" is a verb — except attributively ("a noted author")
    r"|(?<!\ba )(?<!\bthe )noted\b"
    r"|writing\b(?!\s+(?:desk|table|paper|pad|room|style|class|classes|"
    r"skill|skills|hand|course|group))"
    r"|typ(?:ed|ing)\b|scribbl(?:e|es|ed|ing)\b|jot(?:s|ted|ting)?\b"
    r"|posted\b|posting\b"
    r"|(?:take|takes|took|taking)\s+notes\b"
    # "notes"/"types" alone are nouns (my notes, two types) — a colon behind
    # them makes them the verb of a written introduction ("She notes: …")
    r"|(?:notes|types)\s*:"
    r")",
    re.IGNORECASE)

# Someone ELSE said it: a speech attribution in the third person behind the
# quote. Thought prose is written in the first person („sage ich"), so
# „…", sagt sie / sagt Tom is another character's line (decision E1).
_FOREIGN_AFTER_RE = re.compile(
    r"^\s*[,;:–—-]?\s*(?:sagt|sagte|fragt|fragte|flüstert|flüsterte|ruft|rief|"
    r"murmelt|murmelte|meint|meinte|erwidert|erwiderte|antwortet|antwortete|"
    r"says|said|asks|asked|whispers|whispered|calls|called|mutters|muttered|"
    r"replies|replied|answers|answered)\b\s+"
    r"(?:(?P<name>[A-ZÄÖÜ][\wäöüß-]*)|(?P<pron>er|sie|es|he|she|they)\b)")

# … or in front of it: `Tom hat gesagt: „…"`.
_FOREIGN_BEFORE_RE = re.compile(
    r"(?P<name>[A-ZÄÖÜ][\wäöüß-]*)\s+"
    r"(?:hat gesagt|hatte gesagt|sagte|sagt|meinte|meint|flüsterte|flüstert|"
    r"fragte|fragt|said|says|asked|asks|whispered|whispers|replied|replies)"
    r"\s*:?\s*$")

# First-person pronouns look like names once a sentence starts with them, and
# they always denote the speaker — never a foreign one.
_FIRST_PERSON_WORDS = {"ich", "i", "wir", "we"}

# A hashtag inside the segment marks it as a social-post caption.
_HASHTAG_RE = re.compile(r"#\w")

# End of a sentence: . ! ? … followed by whitespace, or closing the lookbehind.
# Deliberately simple — the punctuation alone decides, no abbreviation list and
# no capital-letter test. The dot of "z.B." or of a decimal is followed by a
# letter or a digit and therefore never ends a sentence, while "usw." or "Dr."
# do end one here although they should not. That error only ever SHORTENS the
# lookbehind, so it can cost a suppression, never a line of dialogue — the
# cheap direction (§ 5). A colon and a comma are NOT sentence ends: they bind
# the writing verb to the quote behind them („Ich notierte: …").
_SENTENCE_END_RE = re.compile(r"[.!?…](?:\s|$)")

# How far back the context rules look from the opening quote character.
_WRITTEN_LOOKBEHIND = 60
_FOREIGN_LOOKBEHIND = 60


def _lookbehind(before: str, window: int) -> str:
    """The ``window`` characters in front of the quote, cut at the last
    sentence boundary inside them.

    A plain character window runs across sentence borders, so a writing verb
    of the PREVIOUS sentence turned the next sentence's dialogue into written
    text („Ich schreibe den Brief zu Ende. „Komm her", sage ich."). The verb
    only governs the quote while both stand in the same sentence, so the
    lookbehind ends where the sentence does. The window stays on top of it:
    it is the weaker of the two limits, and keeping it makes the cut a pure
    relaxation — every line the filter drops afterwards it dropped before.
    """
    tail = before[-window:]
    cut = 0
    for m in _SENTENCE_END_RE.finditer(tail):
        cut = m.end()
    return tail[cut:]


def _scan_speech_candidates(text: str, speaker: str) -> Tuple[List[str], Dict[str, int]]:
    """The filtered quote scan of the B-lite speech net — segments plus the
    per-rule drop counters (plan-log-befunde-2026-09-11 § 3.8).

    Base rule (unchanged): emphasis/name quotes do not count — a spoken line
    has at least one space or ends in sentence punctuation („Eclipse" stays
    out, „Ja." counts). On top of it three deterministic exclusions, each
    measured against the 2026-09-11 log analysis where 40 of 40 warnings were
    false positives:

    json      the segment is a JSON value: an unclosed ``{`` precedes it on the
              same line, it stands directly behind a ``"<key>":`` or directly
              in front of a ``:``, or an open identifier-followed-by-``(`` call
              shell precedes it on the same line. A tool input, never speech.
    written   a conjugated writing VERB stands in front of the quote WITHIN
              THE SAME SENTENCE (at most 60 characters back, cut at the last
              `.`/`!`/`?`/`…`), or the segment carries a hashtag — a caption,
              a note, a post. Nouns that share a writing stem (Schreibtisch,
              Notizbuch, Notiz, Tipp, Post, note, notes) are scenery and do
              not count, and neither does a writing verb that belongs to the
              sentence before; dropping real dialogue is the worse error. A
              colon or a comma binds the verb to the quote and keeps it in.
    foreign   a third-person speech attribution follows the segment (or a
              ``<Name> hat gesagt:`` precedes it) and names somebody other
              than ``speaker``. A pronoun of the third person counts as
              somebody else, because thought prose is written in the first
              person (decision E1); ``ich``/``I`` and the speaker's OWN name
              keep the line (first person, and a model narrating its character
              in the third person).

    Deliberately NOT filtered: remembered quotes and the inner voice. No
    deterministic rule separates them from real speech — that judgement is
    left to the retry prompt.
    """
    out: List[str] = []
    counts: Dict[str, int] = {"json": 0, "written": 0, "foreign": 0}
    src = text or ""
    who = (speaker or "").strip().lower()
    for m in _QUOTE_PAIR_RE.finditer(src):
        seg = next((g for g in m.groups() if g), "").strip()
        if len(seg) < 2:
            continue
        if " " not in seg and seg[-1] not in ".!?…":
            continue
        line_start = src.rfind("\n", 0, m.start()) + 1
        line_end = src.find("\n", m.end())
        if line_end < 0:
            line_end = len(src)
        before = src[line_start:m.start()]
        after = src[m.end():line_end]

        # 1) JSON / key context
        # An unclosed brace in front of the quote — a stray "{" anywhere on the
        # line would otherwise pull quotes that sit outside the object in.
        in_braces = before.count("{") > before.count("}")
        if in_braces or _JSON_VALUE_BEFORE_RE.search(before) \
                or after.lstrip().startswith(":") \
                or re.search(r"[A-Za-z_]\w*\([^()]*$", before):
            counts["json"] += 1
            continue

        # 2) written / caption context — only the sentence the quote sits in
        if _WRITTEN_CONTEXT_RE.search(_lookbehind(before, _WRITTEN_LOOKBEHIND)) \
                or _HASHTAG_RE.search(seg):
            counts["written"] += 1
            continue

        # 3) foreign speaker
        if _foreign_speaker(before, after, who):
            counts["foreign"] += 1
            continue

        out.append(seg)
    return out, counts


def _foreign_speaker(before: str, after: str, speaker_lower: str) -> bool:
    """True when the quote is attributed to somebody other than the speaker.

    A first-person pronoun is capitalised at the start of a sentence („Ich
    sagte:", "I said:") and therefore looks exactly like a name — it is the
    speaker themselves and never a foreign one (§ 3.8 rule 3). The prose can be
    German or English, so both pronoun sets are excluded on both patterns.

    The BEFORE pattern needs no sentence cut of its own: it is anchored to the
    end of the lookbehind and tolerates nothing but whitespace and a colon
    between the attribution and the quote, so an attribution of the previous
    sentence cannot reach across („Tom sagte etwas. „Komm her", sage ich."
    keeps its line, „Tom sagte: „Komm her."" still drops).
    """
    m = _FOREIGN_AFTER_RE.match(after)
    if m:
        name = m.group("name")
        if name is None:
            return True  # third-person pronoun (E1)
        low = name.lower()
        if low not in _FIRST_PERSON_WORDS and low != speaker_lower:
            return True
    m = _FOREIGN_BEFORE_RE.search(before[-_FOREIGN_LOOKBEHIND:])
    if m:
        low = m.group("name").lower()
        if low not in _FIRST_PERSON_WORDS and low != speaker_lower:
            return True
    return False


def _speech_candidates(text: str, speaker: str) -> List[str]:
    """Quoted segments that can only be SPOKEN dialogue of ``speaker``.
    Applies the deterministic exclusions of the B-lite net
    (plan-log-befunde-2026-09-11 § 3.8)."""
    return _scan_speech_candidates(text, speaker)[0]


def _normalize_quote(text: str) -> str:
    """Whitespace-normalised, case-folded form for substring comparison."""
    return " ".join((text or "").split()).casefold()


def _delivered_by_content_tool(
    quote: str,
    tool_matches: List[Tuple[str, str]],
    content_names: Any,
) -> bool:
    """True when a CONTENT_TOOL call of this turn already carries the quote in
    its caption/message/text/content field — the line has a delivery path, so
    the speech net must not retry for it."""
    import json as _json
    needle = _normalize_quote(quote)
    if not needle:
        return False
    for name, raw in tool_matches or []:
        if name not in (content_names or ()):
            continue
        fields: List[str] = []
        try:
            data = _json.loads(raw or "")
        except Exception:
            data = None
        if isinstance(data, dict):
            for key in ("caption", "message", "text", "content"):
                val = data.get(key)
                if isinstance(val, str):
                    fields.append(val)
        else:
            fields.append(str(raw or ""))
        if any(needle in _normalize_quote(f) for f in fields):
            return True
    return False


def _dedupe_singleton_tools(matches: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """For SINGLETON-flagged tools: keep only the last call per tool name.

    Order of the non-singleton tools stays untouched — singleton entries
    move to their last position.
    """
    _SINGLETON_TOOLS = _singleton_tool_names()
    last_seen: Dict[str, int] = {}
    for i, (name, _) in enumerate(matches):
        if name in _SINGLETON_TOOLS:
            last_seen[name] = i
    if not last_seen:
        return matches
    keep_singleton_indices = set(last_seen.values())
    out: List[Tuple[str, str]] = []
    dropped = 0
    for i, m in enumerate(matches):
        name = m[0]
        if name in _SINGLETON_TOOLS and i not in keep_singleton_indices:
            dropped += 1
            continue
        out.append(m)
    if dropped:
        from app.core.log import get_logger as _gl
        _gl("agent_loop").info(
            "Singleton-Tool-Dedup: %d redundante Call(s) entfernt — Tools: %s",
            dropped, sorted({n for n, _ in matches if n in _SINGLETON_TOOLS}))
    return out


def _retryable_upstream(err: BaseException) -> bool:
    """A stream error the provider fallback acts on: a rate limit or a genuine
    upstream failure (never a user/input error)."""
    from app.core.llm_router import _is_upstream_failure
    from app.core.provider_quota import is_rate_limit_error
    return is_rate_limit_error(err) or _is_upstream_failure(err)


async def _safe_anext(aiter):
    """Wrapper around __anext__ that turns StopAsyncIteration into a sentinel.

    asyncio.create_task cannot propagate StopAsyncIteration (it becomes a
    RuntimeError). This wrapper catches it.
    """
    try:
        return await aiter.__anext__()
    except StopAsyncIteration:
        return _STREAM_END

from app.core.tool_formats import find_tool_calls, find_stream_tool_call


# ---------------------------------------------------------------------------
# Event types
# ---------------------------------------------------------------------------

@dataclass
class ContentEvent:
    """LLM-Text-Chunk."""
    content: str


@dataclass
class ToolStartEvent:
    """Tool-Ausfuehrung beginnt."""
    tool_name: str


@dataclass
class ToolResultEvent:
    """Tool-Ergebnis."""
    tool_name: str
    result: str


@dataclass
class ToolErrorEvent:
    """A tool call failed."""
    tool_name: str
    error: str


@dataclass
class ToolEndEvent:
    """Tool execution finished."""
    tool_name: str


@dataclass
class DeferredToolEvent:
    """A deferred tool will execute after the chat response."""
    tool_name: str


@dataclass
class LoopInfoEvent:
    """Debug-Info pro Iteration."""
    iteration: int
    max_iterations: int
    chunks: int
    response_length: int


@dataclass
class HeartbeatEvent:
    """SSE-Keepalive waehrend stiller Phasen (Tool-LLM, Model-Loading)."""
    pass


@dataclass
class RetryHintEvent:
    """Tell the frontend that the response is discarded and regenerated."""
    reason: str = ""


@dataclass
class ExtractionEvent:
    """Extracted tool-LLM intent and assignment markers appended to the response."""
    markers: str = ""


StreamEvent = Union[
    ContentEvent, ToolStartEvent, ToolResultEvent,
    ToolErrorEvent, ToolEndEvent, LoopInfoEvent, HeartbeatEvent, RetryHintEvent, ExtractionEvent
]


def compose_messages(system_content: str, history: List,
                     user_input: str, user_turn_suffix: str = "") -> List[Dict[str, str]]:
    """The message list as it goes to the provider: system, history, user turn.

    ``user_turn_suffix`` is per-turn context that belongs to the CURRENT
    message and must stay out of the system prompt — the situational memory
    block (``memory_situational``) is the one user today. It is appended to
    the user turn and nowhere else, so the cached system prefix stays
    byte-identical and the tool-decision prompt (which is built from the raw
    ``user_input``) never sees it.

    Its own function so the placement can be checked without a provider:
    ``scripts/smoke_memory_situational.py``.
    """
    content = user_input
    if user_turn_suffix:
        content = f"{user_input}\n\n{user_turn_suffix}" if user_input else user_turn_suffix
    return [{"role": "system", "content": system_content},
            *history,
            {"role": "user", "content": content}]


# ---------------------------------------------------------------------------
# Stream result container
# ---------------------------------------------------------------------------

@dataclass
class _StreamState:
    """Mutable container for _stream_llm_response results."""
    response: str = ""
    tool_matches: list = field(default_factory=list)
    # Tool decision came back empty twice — a failure, NOT "no tools"
    # (the decision template demands at least NONE).
    decision_failed: bool = False


# ---------------------------------------------------------------------------
# Mid-stream loop detection
# ---------------------------------------------------------------------------

class StreamLoopDetector:
    """Cancels a runaway stream: the same SUBSTANTIAL line (>= MIN_LINE_LEN
    chars after strip) appearing MAX_REPEAT+ times within the last WINDOW
    completed lines means the LLM is stuck and would keep emitting until
    max_tokens (the tool-LLM pattern: same <tool>...</tool> back-to-back).

    EVERY completed line fills the window; short lines are spacers that are
    never counted as offender candidates. Structured JSON legitimately
    repeats identical field lines once per array element — and when the
    VARIABLE lines of an element are short ('"at": 0.2779,' is 14 chars),
    skipping them would collapse the window onto the constant lines and a
    legitimate 4-window layout would read as a back-to-back loop (that cut
    the world-dev layout JSON mid-stream, 2026-08-25). A stuck LLM repeats
    the same line densely and still trips through any spacers it emits.

    Feed the full accumulated response after each chunk; only completed
    lines (up to the last newline) are consumed, each exactly once.
    """
    MAX_REPEAT = 4
    MIN_LINE_LEN = 16
    WINDOW = 12

    def __init__(self) -> None:
        from collections import deque
        self._recent = deque(maxlen=self.WINDOW)
        self._pos = 0
        self.offender: Optional[str] = None

    def feed(self, accumulated: str) -> bool:
        """True as soon as a loop is detected (then stop feeding)."""
        last_nl = accumulated.rfind('\n')
        if last_nl > self._pos:
            segment = accumulated[self._pos:last_nl]
            for line in segment.split('\n'):
                key = line.strip()
                if (len(key) >= self.MIN_LINE_LEN
                        and list(self._recent).count(key) >= self.MAX_REPEAT):
                    self.offender = key
                    return True
                self._recent.append(key)  # short lines act as spacers
            self._pos = last_nl + 1
        return False


# ---------------------------------------------------------------------------
# StreamingAgent
# ---------------------------------------------------------------------------

class StreamingAgent:
    """Stream LLM responses with tool detection in the selected mode."""

    def __init__(
        self,
        llm,
        tool_format: str,
        tools_dict: Dict[str, Callable],
        tool_executor: Optional[Callable] = None,
        agent_name: str = "",
        max_iterations: int = 3,
        tool_llm=None,
        log_task: str = "",
        deferred_tools: Optional[set] = None,
        content_tools: Optional[set] = None,
        mode: str = "no_tools",
        constrained_tools: bool = False,
        chat_task_id: str = "",
        suppress_move_in_conversation: bool = False,
        user_turn_suffix: str = "",
        tool_step: Optional["ToolStepPrompt"] = None,
        tool_step_builder: Optional[Callable[..., "ToolStepPrompt"]] = None):
        self.llm = llm
        self.tool_step = tool_step
        self.tool_step_builder = tool_step_builder
        self.tool_llm = tool_llm or llm  # Use the chat LLM when no tool LLM is configured.
        self.tool_format = tool_format
        self.tools_dict = tools_dict
        self.tool_executor = tool_executor
        self.agent_name = agent_name
        self.max_iterations = max_iterations
        # chat_task_id: when set, the agent reports iteration progress back
        # to the LLMQueue so the admin queue panel can show "iter N/M".
        self.chat_task_id = chat_task_id
        self.user_id = ""
        # constrained_tools=True means: tools_dict is deliberately narrowed to a
        # whitelist (e.g. forced_thought with tool_whitelist). The tool decision
        # prompt is then minimal — action→tool mapping only, no EXTRACTION and
        # no FALLBACK MARKER section.
        self.constrained_tools = constrained_tools
        self.log_task = log_task  # e.g. "chat_stream", "thought"
        self.deferred_tools = deferred_tools or set()
        self.content_tools = content_tools or set()
        self.mode = mode
        # A (plan-follow-room-conversation-bug): True → suppress SetLocation
        # coming out of this (in-person) conversation turn. Whoever answers does
        # not walk away in the same turn. Set only for in-person chat, NOT for
        # autonomous thought turns (legitimate movement).
        self.suppress_move_in_conversation = suppress_move_in_conversation
        # Per-turn context appended to the user message only (see
        # compose_messages). Empty for every path that has no such context —
        # thought turns deliberately included.
        self.user_turn_suffix = user_turn_suffix
        # (lane id, cache key) of the last nested tool-decision call. It
        # runs on its own lane while the chat registration's lane is
        # suspended, so its log line cannot read the registration's.
        self._tool_lane: Tuple[Optional[int], str] = (None, "")
        # Raw text of the Tool-LLM decision from the last rp_first run. The
        # Tool-LLM phase suppresses ContentEvents, so callers (e.g. the agent
        # loop's "Recent turns" panel) can only see it through this attribute.
        self.last_tool_response = ""

    # ------------------------------------------------------------------
    # Search-intent detection (user input)
    # ------------------------------------------------------------------

    def _search_intent_tool(self) -> str:
        """Name of an available SEARCH_INTENT-flagged tool (or '')."""
        try:
            from app.core.dependencies import get_skill_manager
            flagged = get_skill_manager().tool_names_with_flag("SEARCH_INTENT")
        except Exception:
            return ""
        for name in self.tools_dict.keys():
            if name in flagged:
                return name
        return ""

    def _detect_search_intent(self, user_input: str) -> bool:
        """Checks whether the user asks for real/current information.

        Only fires when a SEARCH_INTENT-flagged tool (declared by the search
        skill's manifest) is available — no tool names in this code."""
        if not user_input or not self.tools_dict:
            return False
        if not self._search_intent_tool():
            return False
        input_lower = user_input.lower()
        for kw in _SEARCH_INTENT_KEYWORDS:
            if kw in input_lower:
                logger.info("Search-Intent erkannt: Keyword '%s' in User-Input", kw)
                return True
        return False

    # ------------------------------------------------------------------
    # Main streaming method — dispatches to mode-specific method
    # ------------------------------------------------------------------

    async def stream(
        self,
        system_content: str,
        history: List,
        user_input: str) -> AsyncGenerator[StreamEvent, None]:
        """Stream the LLM answer with optional tool detection.

        Dispatches on self.mode to:
        - _stream_chat_only(): plain chat (no_tools)
        - _stream_single(): chat LLM with tools (single)
        - _stream_rp_first(): chat LLM first, tool LLM afterwards (rp_first)
        """
        if self.mode == "rp_first":
            method = self._stream_rp_first
        elif self.mode == "single":
            method = self._stream_single
        else:
            method = self._stream_chat_only

        async for event in method(system_content, history, user_input):
            yield event

    # ------------------------------------------------------------------
    # Mode: no_tools — plain chat with one LLM call
    # ------------------------------------------------------------------

    async def _stream_chat_only(
        self, system_content: str, history: List, user_input: str) -> AsyncGenerator[StreamEvent, None]:
        """Plain chat without tools — one LLM call."""
        _start = time.monotonic()
        state = _StreamState()
        async for event in self._stream_llm_response(
            state, self.llm, system_content, history, user_input,
            llm_label="LLM", detect_tools=False, iteration=1):
            yield event
        logger.info("Beendet: 1 Iteration, %.2fs", time.monotonic() - _start)

    # ------------------------------------------------------------------
    # Mode: single — the chat LLM does everything (1-2 calls)
    # ------------------------------------------------------------------

    async def _stream_single(
        self, system_content: str, history: List, user_input: str) -> AsyncGenerator[StreamEvent, None]:
        """Chat LLM with tool support — at most 2 phases.

        Phase 1: LLM call with tool instructions
          → text only: done (1 call)
          → tool detected: execute it, go on to phase 2
        Phase 2: LLM call with the tool results + the original message
        """
        _start = time.monotonic()
        _search_hint = (_SEARCH_INTENT_HINT.format(tool=self._search_intent_tool())
                        if self._detect_search_intent(user_input) else "")

        # Phase 1: call the LLM with tool instructions.
        state1 = _StreamState()
        async for event in self._stream_llm_response(
            state1, self.llm, system_content + _search_hint, history, user_input,
            llm_label="LLM", detect_tools=True, iteration=1):
            yield event

        if not state1.tool_matches:
            # No tools; finished after one call.
            async for event in self._run_deferred_tools(state1.response, user_input=user_input):
                yield event
            logger.info("Beendet: 1 Iteration (keine Tools), %.2fs", time.monotonic() - _start)
            return

        # Run the tools
        tool_results = []
        pending_deferred = []
        async for event in self._execute_tools(state1.tool_matches, tool_results, pending_deferred):
            yield event

        if not tool_results:
            # Only deferred tools: no second LLM call needed.
            # Use the phase-one response as their narrative context.
            async for event in self._run_deferred_tools(state1.response, pending_deferred, user_input=user_input):
                yield event
            logger.info("Beendet: 1 Iteration (nur deferred), %.2fs", time.monotonic() - _start)
            return

        # At one iteration, tools run without a follow-up response.
        if self.max_iterations <= 1:
            async for event in self._run_deferred_tools(state1.response, pending_deferred, user_input=user_input):
                yield event
            logger.info("Beendet: 1 Iteration (max_iterations=1, Tools ausgefuehrt), %.2fs",
                        time.monotonic() - _start)
            return

        # Phase 2: pass tool results and the original user input to the LLM.
        tool_context = await asyncio.to_thread(
            self._format_tool_context, tool_results)
        enhanced_system = system_content + "\n\n" + tool_context
        state2 = _StreamState()
        async for event in self._stream_llm_response(
            state2, self.llm, enhanced_system, history, user_input,
            llm_label="LLM", detect_tools=False, iteration=2):
            yield event

        # Use the phase-two response as context for deferred tools.
        async for event in self._run_deferred_tools(state2.response, pending_deferred, user_input=user_input):
            yield event
        logger.info("Beendet: 2 Iterationen, %.2fs", time.monotonic() - _start)

    # ------------------------------------------------------------------
    # Mode: rp_first — chat LLM answers, then the tool LLM decides
    # ------------------------------------------------------------------

    async def _stream_rp_first(
        self, system_content: str, history: List, user_input: str) -> AsyncGenerator[StreamEvent, None]:
        """RP first, tools afterwards.

        Phase 1: the chat LLM answers (clean RP, WITHOUT tool instructions)
        Phase 2: the tool LLM gets user input + RP answer → tool decision
        Phase 3 (only for CONTENT_TOOL): chat LLM again, WITH the tool results

        Tool categories:
          DEFERRED (post-RP): run it, append the result (image, video, post)
          CONTENT_TOOL: run it, discard the RP, retry with the chat LLM (search)
          side effect: run it, nothing further (activity, outfit, speech, ...)
        """
        _start = time.monotonic()

        # Phase 1: chat LLM RP (no tools in the prompt)
        state_rp = _StreamState()
        async for event in self._stream_llm_response(
            state_rp, self.llm, system_content, list(history), user_input,
            llm_label="Chat-LLM", detect_tools=False, iteration=1):
            yield event

        rp_response = state_rp.response.strip()
        if not rp_response:
            logger.info("rp_first: empty RP response, done")
            return

        # SKIP (thought mode)
        if rp_response.upper() == "SKIP":
            logger.info("rp_first: SKIP → no action, %.2fs", time.monotonic() - _start)
            return

        # Phase 2: the tool LLM decides + extracts (intent, assignment,
        # fallback markers).
        _is_thought = (self.log_task or "").startswith("thought")
        # Render after narration: prose is known only now. The caller supplies
        # its mode, narrowed tools and presence snapshot through the builder.
        if self.tool_step_builder is not None:
            self.tool_step = await asyncio.to_thread(
                self.tool_step_builder, rp_response=rp_response, user_input=user_input)
        if self.tool_step is None:
            raise ValueError("rp_first requires a ToolStepPrompt")
        tool_decision_input = self.tool_step.user
        tool_system = self.tool_step.system

        state_tool = _StreamState()
        async for event in self._invoke_tool_decision(
                state_tool, tool_system, tool_decision_input):
            yield event
        if _is_thought and not state_tool.decision_failed:
            # B-lite speech net: in a thought turn dropped dialogue is lost
            # for good — catch it deterministically before moving on.
            async for event in self._ensure_speech_mapped(
                    state_tool, rp_response):
                yield event
        # Expose the raw decision text (never streamed to the client).
        self.last_tool_response = state_tool.response.strip()

        # Extracted markers (intent, assignment, fallback mood/activity/location)
        _extracted = _extract_markers(state_tool.response, rp_response, rp_first=True)
        if _extracted:
            yield ExtractionEvent(markers=_extracted)
            logger.info("rp_first: extracted markers: %s", _extracted[:100])

        if state_tool.decision_failed:
            logger.warning(
                "rp_first: tool decision stayed EMPTY — RP text without a "
                "tool evaluation, the turn counts as broken (2 calls, %.2fs)",
                time.monotonic() - _start)
            return

        if not state_tool.tool_matches:
            logger.info("rp_first: no tools → done (2 calls, %.2fs)",
                        time.monotonic() - _start)
            return

        # Classify: post-RP / content / side effect
        post_rp_matches = []
        content_matches = []
        side_fx_matches = []
        for tm in state_tool.tool_matches:
            t_name = tm[0] if isinstance(tm, (list, tuple)) else tm.get("name", "")
            t_input = tm[1] if isinstance(tm, (list, tuple)) else tm.get("input", "")
            # Attachment-referencing calls are deferred too — the attachment
            # (this turn's generated image) only exists after the image tools.
            if t_name in self.deferred_tools or _defers_for_attachment(
                    t_name, str(t_input)):
                post_rp_matches.append(tm)
            elif t_name in self.content_tools:
                content_matches.append(tm)
            else:
                side_fx_matches.append(tm)

        logger.info("rp_first: %d post-rp, %d content, %d side-fx tools",
                     len(post_rp_matches), len(content_matches), len(side_fx_matches))

        # Side-effect tools: run them, nothing further
        if side_fx_matches:
            _dummy_results = []
            _dummy_deferred = []
            async for event in self._execute_tools(side_fx_matches, _dummy_results, _dummy_deferred):
                yield event

        # Execute deferred tools with narrative context.
        if post_rp_matches:
            pending_deferred = []
            for tm in post_rp_matches:
                t_name = tm[0] if isinstance(tm, (list, tuple)) else tm.get("name", "")
                t_input = tm[1] if isinstance(tm, (list, tuple)) else tm.get("input", "")
                pending_deferred.append((t_name, t_input))
            async for event in self._run_deferred_tools(rp_response, pending_deferred, user_input=user_input):
                yield event

        # Content tools (CONTENT_TOOL): run them, discard the RP, chat-LLM retry
        if content_matches:
            logger.info("rp_first: %d Content-Tool(s) → RP wird neu generiert",
                        len(content_matches))

            tool_results = []
            _dummy_deferred = []
            async for event in self._execute_tools(content_matches, tool_results, _dummy_deferred):
                yield event

            if tool_results:
                yield RetryHintEvent(
                    reason="Zusaetzliche Informationen gefunden — Antwort wird aktualisiert...")

                # Phase 3: the chat LLM again WITH the tool results (full prompt)
                tool_context = await asyncio.to_thread(
                    self._format_tool_context, tool_results)
                retry_system = system_content + "\n\n" + tool_context

                state_retry = _StreamState()
                async for event in self._stream_llm_response(
                    state_retry, self.llm, retry_system, list(history), user_input,
                    llm_label="Chat-LLM", detect_tools=False, iteration=3):
                    yield event

                logger.info("rp_first: Retry nach Content-Tools, 3 Calls, %.2fs",
                            time.monotonic() - _start)
                return

        logger.info("rp_first: beendet, %.2fs", time.monotonic() - _start)

    # ------------------------------------------------------------------
    # Core: LLM streaming with heartbeat, retry, buffer, tool detection
    # ------------------------------------------------------------------

    async def _switch_stream_lane(self, client):
        """Move only this HTTP stream's lane; preserve the caller's registration.

        Nested tools still use the original registration ID. The lane context
        suspends and resumes that owner when pools share a capped provider.
        """
        from app.core.provider_manager import get_provider_manager
        from app.core.llm_lanes import cache_key_for
        previous = getattr(self, "_stream_lane_context", None)
        self._stream_lane_context = None
        self._stream_lane_handle = None
        if previous is not None:
            await asyncio.to_thread(previous.__exit__, None, None, None)
        context = get_provider_manager().nested_call_lane(
            self.chat_task_id, client, cache_key_for(self.log_task, self.agent_name),
            label=self.log_task)
        # Shield acquisition so cancellation cannot orphan a late lane handle.
        pending = asyncio.create_task(asyncio.to_thread(context.__enter__))
        try:
            handle = await asyncio.shield(pending)
        except asyncio.CancelledError:
            async def close_late():
                try:
                    await pending
                except Exception:
                    return
                await asyncio.to_thread(context.__exit__, None, None, None)
            asyncio.create_task(close_late())
            raise
        self._stream_lane_context = context
        self._stream_lane_handle = handle

    async def _stream_llm_response(self, state, active_llm, system_content,
                                   history, user_input, **kwargs):
        """Keep a fallback lane through one response, releasing it before tools."""
        self._stream_lane_context = None
        self._stream_lane_handle = None
        try:
            if active_llm is getattr(self, "_fallback_stream_client", None):
                await self._switch_stream_lane(active_llm)
            async for event in self._stream_llm_response_inner(
                    state, active_llm, system_content, history, user_input, **kwargs):
                yield event
        finally:
            context = self._stream_lane_context
            self._stream_lane_context = None
            self._stream_lane_handle = None
            if context is not None:
                await asyncio.to_thread(context.__exit__, None, None, None)

    async def _stream_llm_response_inner(
        self,
        state: _StreamState,
        active_llm,
        system_content: str,
        history: List,
        user_input: str,
        *,
        llm_label: str = "LLM",
        detect_tools: bool = False,
        iteration: int = 1) -> AsyncGenerator[StreamEvent, None]:
        """Core LLM streaming.

        Handles heartbeat, retry (model-loading), buffer management,
        and tool detection. Populates state.response and state.tool_matches.

        Args:
            state: Mutable container populated with response and tool_matches
            active_llm: LLM to use for this call
            system_content: System prompt
            history: Message history (list of dicts)
            user_input: User message (always the original; a configured
                ``user_turn_suffix`` is appended to the turn that goes out,
                not to this value)
            llm_label: Label for logging ("LLM", "Chat-LLM")
            detect_tools: Whether to scan for tool calls in stream
            iteration: Iteration number for LoopInfoEvent
        """
        _active_model = get_model_name(active_llm)
        logger.info("Iteration %d (%s: %s)", iteration, llm_label, _active_model)

        # Push iteration progress to the queue panel (admin sees "iter 2/3").
        if self.chat_task_id:
            try:
                from app.core.llm_queue import get_llm_queue
                get_llm_queue().register_chat_iteration(
                    self.chat_task_id, iteration, self.max_iterations)
            except Exception:
                pass  # Non-fatal — display only.

        # Build the message list
        stream_messages = compose_messages(
            system_content, history, user_input, self.user_turn_suffix)
        # What actually went out as the user turn — the logs and the token
        # estimate below have to show the suffix, not the bare message.
        _logged_user_input = stream_messages[-1]["content"]

        # Configuration
        _HEARTBEAT_INTERVAL = 15  # Seconds
        _EMPTY_RETRIES = 8
        _RETRY_WAIT = 30  # Seconds between retries
        _TOOL_BUFFER_SIZE = 60
        # Mid-stream loop detect: see StreamLoopDetector (module level) for
        # the semantics and the two regressions its rules encode.

        iteration_response = ""
        chunk_count = 0
        # Why the provider stopped ("length" = budget hit, text cut off). Set
        # from the terminal chunk of astream; "" = the provider named no reason.
        finish_reason = ""
        # Provider usage (prompt-cache hits included) from the same terminal
        # chunk; None = the backend reported none, the log then estimates.
        stream_usage = None
        _iter_start = time.monotonic()

        for _attempt in range(_EMPTY_RETRIES + 1):
            if _attempt > 0:
                logger.debug("Leere Antwort — retry %d/%d nach %ds (Model-Loading?)",
                             _attempt, _EMPTY_RETRIES, _RETRY_WAIT)
                # Keep sending heartbeats while waiting.
                _waited = 0
                while _waited < _RETRY_WAIT:
                    _sleep = min(_HEARTBEAT_INTERVAL, _RETRY_WAIT - _waited)
                    await asyncio.sleep(_sleep)
                    _waited += _sleep
                    yield HeartbeatEvent()

            # Per-attempt variables
            iteration_response = ""
            chunk_count = 0
            finish_reason = ""
            stream_usage = None
            tool_call_detected = False
            tool_call_end_pos = -1
            count_sent = 0
            unsent_buffer = ""
            _loop_det = StreamLoopDetector()

            # astream is an async generator; connection errors occur on the first
            # __anext__, not initialization. Provider fallback belongs in the
            # chunk error handler and is safe until the client receives a chunk.
            _tried_models: set = set()  # (provider, model) pairs already failed
            try:
                _aiter = active_llm.astream(stream_messages).__aiter__()
            except Exception as _init_err:
                await self._log_llm_error_off_loop(
                    active_llm, system_content, _logged_user_input, llm_label,
                    _init_err, _iter_start, history=history)
                raise

            _stream_done = False
            _pending_task = None
            while not _stream_done:
                # Create a task only when none is running.
                if _pending_task is None:
                    _pending_task = asyncio.create_task(_safe_anext(_aiter))
                done, _ = await asyncio.wait(
                    {_pending_task}, timeout=_HEARTBEAT_INTERVAL
                )
                if not done:
                    # Timeout: send a heartbeat while the task continues
                    yield HeartbeatEvent()
                    continue
                # Task finished: collect the result
                try:
                    chunk = _pending_task.result()
                except Exception as _chunk_err:
                    _pending_task = None
                    # Stream failed before any output reached the client (e.g. a
                    # gateway 503 "No healthy backend for model X" surfaces on the
                    # first __anext__, not on astream() itself). Nothing has been
                    # emitted yet, so we can cool the provider down, re-resolve to
                    # the next provider in the routing chain and restart the
                    # stream — no duplicate output. Once chunks have flowed we
                    # never restart.
                    if chunk_count == 0 and not iteration_response and count_sent == 0:
                        _cfg = (await self._character_config_off_loop()
                                if self.log_task and _retryable_upstream(_chunk_err)
                                else None)
                        _next_llm = self._fallback_after_upstream_error(
                            active_llm, _chunk_err, _tried_models,
                            character_config=_cfg)
                        if _next_llm is None:
                            from app.core.provider_quota import is_rate_limit_error
                            from app.core.llm_router import quota_wait_seconds, resolve_llm_async
                            if is_rate_limit_error(_chunk_err) and quota_wait_seconds(self.log_task, self.agent_name):
                                instance = await resolve_llm_async(self.log_task, self.agent_name)
                                if instance is not None:
                                    _next_llm = instance.create_llm()
                                    self.llm = _next_llm
                        if _next_llm is not None:
                            await self._switch_stream_lane(_next_llm)
                            self._fallback_stream_client = _next_llm
                            active_llm = _next_llm
                            try:
                                _aiter = active_llm.astream(
                                    stream_messages).__aiter__()
                                continue  # re-enter loop, fetch from new provider
                            except Exception:
                                pass  # re-init failed too — fall through to raise
                    await self._log_llm_error_off_loop(
                        active_llm, system_content, _logged_user_input, llm_label,
                        _chunk_err, _iter_start, partial_response=iteration_response,
                        history=history)
                    raise _chunk_err
                _pending_task = None
                if chunk is _STREAM_END:
                    _stream_done = True
                    continue

                # Terminal marker: astream appends ONE contentless chunk that
                # carries the provider's finish_reason and usage
                # (llm_client.LLMChunk). It is not output — it must not be
                # counted as a chunk and never reaches the client.
                _fr = getattr(chunk, "finish_reason", None)
                _usage = getattr(chunk, "usage", None)
                if _fr or _usage:
                    finish_reason = _fr or finish_reason
                    stream_usage = _usage or stream_usage
                    continue

                chunk_count += 1
                if chunk_count == 1:
                    logger.debug("Erster Chunk (Typ: %s)", type(chunk).__name__)
                    if hasattr(chunk, 'content'):
                        logger.debug("  - content length: %d",
                                     len(chunk.content) if chunk.content else 0)

                if not (hasattr(chunk, 'content') and chunk.content):
                    continue

                iteration_response += chunk.content

                # --- Mid-stream loop detection (see StreamLoopDetector) ---
                if _loop_det.feed(iteration_response):
                    logger.warning(
                        "Mid-stream loop detected (line repeated %d+ times within "
                        "the last %d lines: %r) — cancelling stream",
                        StreamLoopDetector.MAX_REPEAT, StreamLoopDetector.WINDOW,
                        (_loop_det.offender or "")[:80])
                    _stream_done = True
                    break

                if tool_call_detected:
                    # Discard hallucinated content following a tool call.
                    continue

                if detect_tools:
                    # Detect tool calls with an incremental buffer.
                    unsent_buffer += chunk.content

                    # Incremental tool pattern detection.
                    tool_check = find_stream_tool_call(
                        self.tool_format, iteration_response, self.tools_dict
                    )
                    if tool_check:
                        tool_call_detected = True
                        tool_call_end_pos = tool_check.end()
                        # Send only text preceding the tool call.
                        tool_start_in_response = tool_check.start()
                        safe_chars = tool_start_in_response - count_sent
                        if safe_chars > 0:
                            safe_text = _SPECIAL_TOKEN_RE.sub('', unsent_buffer[:safe_chars])
                            if safe_text:
                                count_sent += len(safe_text)
                                yield ContentEvent(content=safe_text)
                        unsent_buffer = ""
                        logger.info("Tool-Pattern im Stream erkannt - stoppe Ausgabe")
                    else:
                        # Keep trailing characters buffered in case they begin a tool call
                        safe_len = max(0, len(unsent_buffer) - _TOOL_BUFFER_SIZE)
                        if safe_len > 0:
                            to_send = _SPECIAL_TOKEN_RE.sub('', unsent_buffer[:safe_len])
                            if to_send:
                                count_sent += len(to_send)
                                yield ContentEvent(content=to_send)
                            unsent_buffer = unsent_buffer[safe_len:]
                else:
                    # --- No tool detection: send content directly ---
                    clean = _SPECIAL_TOKEN_RE.sub('', chunk.content)
                    if clean:
                        yield ContentEvent(content=clean)

            # --- Retry-Check ---
            if iteration_response:
                if iteration_response.strip().upper() != "SKIP":
                    break  # Valid chat response.
                # SKIP is unexpected in chat and may be a model-loading artifact.
                # In thought turns it is an intentional decision; accept it.
                if (self.log_task or "").startswith("thought"):
                    break
                logger.warning("LLM antwortete mit 'SKIP' — retry (%d/%d)",
                               _attempt + 1, _EMPTY_RETRIES)
                continue
            # Retry an empty response while attempts remain

        # --- Stream ended: flush the buffer ---
        if not tool_call_detected and unsent_buffer:
            flush_text = _SPECIAL_TOKEN_RE.sub('', unsent_buffer)
            if flush_text:
                count_sent += len(flush_text)
                yield ContentEvent(content=flush_text)

        # --- Logging ---
        if not iteration_response and chunk_count > 0:
            logger.warning("Stream empfing %d Chunks ohne Content (Model-Loading?)", chunk_count)
        elif not iteration_response:
            logger.warning("Stream leer nach %d Versuchen", _EMPTY_RETRIES + 1)

        if tool_call_detected:
            hallucinated_len = len(iteration_response) - tool_call_end_pos
            logger.debug("Halluzinierter Content verworfen: %d Zeichen", hallucinated_len)

        logger.debug("Empfangene Chunks: %d", chunk_count)
        logger.debug("Response Laenge: %d Zeichen", len(iteration_response))

        yield LoopInfoEvent(
            iteration=iteration,
            max_iterations=self.max_iterations,
            chunks=chunk_count,
            response_length=len(iteration_response))

        # --- LLM logging ---
        await self._log_llm_call_off_loop(
            active_llm, system_content, _logged_user_input, iteration_response,
            llm_label, _iter_start, history=history,
            finish_reason=finish_reason, usage=stream_usage)

        # --- Extract tool matches ---
        if detect_tools and iteration_response:
            state.tool_matches = find_tool_calls(
                self.tool_format, iteration_response, self.tools_dict
            )
            if state.tool_matches:
                # Only the last call for each singleton state setter has an effect.
                state.tool_matches = _dedupe_singleton_tools(state.tool_matches)
                logger.info("%d Tool-Match(es) erkannt", len(state.tool_matches))

        state.response = iteration_response

    async def _invoke_tool_decision(
        self,
        state: _StreamState,
        system_content: str,
        user_input: str,
        *,
        iteration: int = 2) -> AsyncGenerator[StreamEvent, None]:
        """The rp_first tool decision as a NON-streaming call.

        The decision text is short and never reaches the client (its
        ContentEvents were suppressed even when this phase streamed), so
        streaming bought nothing — while a gateway that mishandles a
        reasoning model's stream can deliver ZERO chunks even though the
        non-streaming path keeps working (2026-07: every thought turn
        lost its tools that way). Heartbeats keep the SSE alive while
        the call runs in a thread.

        An empty answer is a FAILURE, not a "no tools" decision — the
        template demands at least NONE. One retry; still empty → the
        caller sees ``state.decision_failed`` and reports the turn as
        broken instead of silently finishing.
        """
        _active_model = get_model_name(self.tool_llm)
        logger.info("Iteration %d (Tool-LLM: %s, non-streaming)",
                    iteration, _active_model)
        if self.chat_task_id:
            try:
                from app.core.llm_queue import get_llm_queue
                get_llm_queue().register_chat_iteration(
                    self.chat_task_id, iteration, self.max_iterations)
            except Exception:
                pass  # Non-fatal — display only.

        from app.core.provider_queue import _strip_thinking
        messages = [{"role": "system", "content": system_content},
                    {"role": "user", "content": user_input}]
        _HEARTBEAT_INTERVAL = 15
        _start = time.monotonic()
        response_text = ""
        finish_reason = ""
        tool_usage = None
        saw_empty = False
        last_error = None
        for _attempt in (1, 2):
            _call = asyncio.create_task(
                asyncio.to_thread(self._invoke_tool_llm_laned, messages))
            while True:
                done, _ = await asyncio.wait({_call},
                                             timeout=_HEARTBEAT_INTERVAL)
                if done:
                    break
                yield HeartbeatEvent()
            try:
                response = _call.result()
            except Exception as err:
                last_error = err
                logger.warning("Tool-Entscheidung fehlgeschlagen "
                               "(Versuch %d/2): %s", _attempt, err)
                continue
            response = _strip_thinking(response)
            response_text = (getattr(response, "content", None) or "").strip()
            # This one call is NOT streamed, so the reason rides on the
            # response object itself (LLMResponse.finish_reason).
            finish_reason = getattr(response, "finish_reason", None) or ""
            tool_usage = getattr(response, "usage", None)
            if response_text:
                break
            saw_empty = True
            logger.warning(
                "Tool-Entscheidung LEER (Versuch %d/2, Modell %s) — leere "
                "Antwort ist keine Entscheidung (Minimum: NONE)",
                _attempt, _active_model)

        if not response_text and last_error is not None and not saw_empty:
            # Both attempts raised — surface the error like the old
            # streaming path did instead of faking a "no tools" result.
            await self._log_llm_error_off_loop(
                self.tool_llm, system_content, user_input,
                "Tool-LLM", last_error, _start)
            raise last_error

        await self._log_llm_call_off_loop(
            self.tool_llm, system_content, user_input,
            response_text, "Tool-LLM", _start,
            finish_reason=finish_reason, usage=tool_usage,
            lane_info=self._tool_lane)
        yield LoopInfoEvent(
            iteration=iteration,
            max_iterations=self.max_iterations,
            chunks=1 if response_text else 0,
            response_length=len(response_text))

        if not response_text:
            state.decision_failed = True
            return
        state.response = response_text
        state.tool_matches = find_tool_calls(
            self.tool_format, response_text, self.tools_dict)
        if state.tool_matches:
            state.tool_matches = _dedupe_singleton_tools(state.tool_matches)
            logger.info("%d Tool-Match(es) erkannt", len(state.tool_matches))
            self._warn_dead_tool_calls(state.tool_matches)

    def _invoke_tool_llm_laned(self, messages):
        from app.core.llm_router import quota_fallback_call
        return quota_fallback_call("intent", self.tool_llm,
            lambda client: self._invoke_tool_client_laned(client, messages),
            agent_name=self.agent_name)

    def _invoke_tool_client_laned(self, client, messages: List[Dict[str, str]]):
        """The tool decision's LLM call, ON A LANE of its own pool.

        Runs in a worker thread (``asyncio.to_thread``), so it may block —
        which it does twice: once for its own lane and once to take the chat
        lane back afterwards. Both waits are covered by the heartbeats of
        ``_invoke_tool_decision``.

        Why at all: this call goes past the queue AND past the lanes. On a
        one-model host it is a second prompt beginning on exactly the pool
        whose cache the running turn just filled, so without a lane it
        displaces it every single rp_first turn. Its key is the TOOL key of
        this character (``tool:<name>``, the key the same decision gets when
        it runs as a queued ``intent`` call), so two turns of the same
        character reuse the tool lane instead of fighting over it.

        The chat registration's lane is handed back for the duration (R6) and
        taken again afterwards — on a one-lane pool the call would otherwise
        wait for itself. That is the ONE reason this is not a plain acquire,
        and ``nested_call_lane`` is where the order lives.

        Each of the two attempts of the tool decision takes its own lane. A
        second attempt is a rare retry after an empty answer; holding a lane
        across the gap would be worse than re-taking it.

        WITHOUT A REGISTRATION ID there is no owner to suspend. The turn may
        still be holding a lane — the registration exists, this agent just was
        not told its id — and asking for a second lane on that same pool would
        be the turn waiting for itself, on a one-lane pool until the stale
        sweep. So that case takes NO lane and says so, loudly: every caller
        that builds an rp_first agent today hands the id along (routes/chat.py,
        core/thoughts.py, routes/group_chat.py), and
        the ones that do not (story.py, story_dev.py, world_dev.py) build their
        agent without tools and never reach this method. A new caller that gets
        it wrong therefore loses the lane of its tool decision — one displaced
        cache per turn — and leaves a WARNING naming the character, instead of
        stalling the turn.
        """
        self.tool_llm = client
        from contextlib import ExitStack

        from app.core.llm_lanes import cache_key_for
        from app.core.llm_queue import get_llm_queue

        cache_key = cache_key_for("intent", self.agent_name)
        if self.mode == "rp_first" and not self.chat_task_id:
            logger.warning(
                "tool decision for %s runs WITHOUT a lane: the rp_first turn "
                "has no chat registration id (agent.chat_task_id is empty), "
                "so its own lane cannot be handed back for this call — see "
                "StreamingAgent._invoke_tool_llm_laned", self.agent_name)
            self._tool_lane = (None, cache_key)
            return self.tool_llm.invoke(messages)
        with ExitStack() as stack:
            handle = None
            try:
                handle = stack.enter_context(get_llm_queue().nested_call_lane(
                    self.chat_task_id, self.tool_llm, cache_key,
                    label="tool_decision"))
            except Exception as e:
                # No provider manager at all (checks, early boot) or a lane
                # that could not be had: the decision still has to happen —
                # an rp_first turn without it loses every tool of the turn.
                # Whatever the context manager already did it has undone
                # itself, so the chat lane is where it was.
                logger.warning("tool decision runs without a lane: %s", e)
            # For the log line of this call — the registration's lane is
            # suspended while we are in here, so asking it would report the
            # wrong one (see _lane_fields).
            self._tool_lane = (getattr(handle, "lane_id", None), cache_key)
            return self.tool_llm.invoke(messages)

    def _warn_dead_tool_calls(self, matches: List[Tuple[str, str]]) -> None:
        """Warn about parsed calls this character has no executor for.

        Same finding as the chat path (chat_engine._run_tool_phase). Without
        it these calls vanish silently: deferred ones are skipped without a
        word in _run_deferred_tools, so 'tool call in the log but never
        executed' had no trace at all. What happens downstream differs per
        bucket (side effect/content: error result + retry hint; deferred:
        skipped), hence the neutral wording. Logging only — no behaviour
        change.
        """
        for name, _ in matches:
            if name in self.tools_dict:
                continue
            logger.warning(
                "Tool-Entscheidung[%s]: Tool-Call '%s' ohne Executor "
                "(nicht verfuegbar/Name-Mismatch) — der Call bewirkt nichts "
                "(verfuegbar: %s)", self.agent_name or "?", name,
                ", ".join(sorted(self.tools_dict.keys())))

    def _present_names(self) -> List[str]:
        """Other characters in the same room right now — the audience the
        speech net can deliver to (same query the decency check uses)."""
        try:
            from app.models.character import get_character_profile
            from app.core.outfit_compliance import _present_other_characters
            profile = get_character_profile(self.agent_name)
            return _present_other_characters(
                self.agent_name, profile.get("current_room", ""),
                profile.get("current_location", ""))
        except Exception as err:
            logger.debug("B-lite: presence lookup failed: %s", err)
            return []

    async def _ensure_speech_mapped(
        self,
        state_tool: _StreamState,
        rp_response: str) -> AsyncGenerator[StreamEvent, None]:
        """B-lite speech net for THOUGHT turns (plan-thought-speech-dropped.md,
        rebuilt after the 2026-09-11 log analysis).

        A thought turn's prose is discarded, so spoken dialogue reaches the
        room ONLY through a speech verb — a decision that dropped a quoted
        line loses it silently. The filtered quote scan
        (``_scan_speech_candidates``) keeps only segments that can be spoken
        dialogue of this character; a line a content tool already carries
        counts as delivered, and with nobody in the room there is nothing to
        deliver. What is left gets ONE retry with its OWN short prompt
        (``tasks/speech_retry.md``) — not appended to the 7.4k-token decision
        prompt, whose closing "respond with NONE" produced byte-identical
        answers. The tool list of that call is narrowed to the
        DELIVERS_SPEECH verbs. Still nothing (or only calls that copied a
        placeholder) → the lines go out deterministically when exactly one
        person is in the room (``_speech_fallback_calls``); otherwise a
        WARNING (observable).
        """
        quotes, dropped = _scan_speech_candidates(rp_response, self.agent_name)
        if any(dropped.values()):
            logger.info(
                "B-lite: dropped %d quote(s) by filter (json=%d, written=%d, "
                "foreign=%d)", sum(dropped.values()), dropped["json"],
                dropped["written"], dropped["foreign"])
        if not quotes:
            return
        speech_names = _speech_tool_names()
        if not speech_names:
            return
        if any(n in speech_names for n, _ in state_tool.tool_matches):
            return
        quotes = [q for q in quotes if not _delivered_by_content_tool(
            q, state_tool.tool_matches, self.content_tools)]
        if not quotes:
            logger.info("B-lite: every spoken line is carried by a content "
                        "tool of this turn — no retry")
            return
        present = await asyncio.to_thread(self._present_names)
        if not present:
            logger.info("B-lite: %d spoken line(s) without a speech verb, "
                        "nobody within earshot — no retry", len(quotes))
            return
        speech_tools = [n for n in self.tools_dict if n in speech_names]
        if not speech_tools:
            return
        logger.info("B-lite: %d spoken line(s) without a speech verb, %d "
                    "listener(s) present — targeted retry", len(quotes),
                    len(present))
        try:
            system, user = await asyncio.to_thread(
                self._render_speech_retry, quotes, present, speech_tools)
        except Exception as err:
            logger.error("B-lite: speech_retry template failed: %s", err)
            return
        state_retry = _StreamState()
        try:
            async for event in self._invoke_tool_decision(
                    state_retry, system, user):
                yield event
        except Exception as err:
            # The retry's own call failed: the lines are still there, the
            # deterministic delivery below does not need the model.
            logger.warning("B-lite: the speech retry call failed: %s", err)
            state_retry.decision_failed = True
        from app.core.skill_gate import placeholder_refusal
        # A call that copied a placeholder would be refused at execution and
        # deliver nothing — it does not count as a delivery.
        added = [(n, i) for n, i in state_retry.tool_matches
                 if n in speech_names and not placeholder_refusal(i)]
        if added:
            state_tool.tool_matches = list(state_tool.tool_matches) + added
            logger.info("B-lite: %d speech call(s) added", len(added))
            return
        direct = await asyncio.to_thread(
            self._speech_fallback_calls, quotes, present, speech_tools)
        if direct:
            state_tool.tool_matches = list(state_tool.tool_matches) + direct
            logger.info(
                "B-lite: the retry delivered no speech verb — %d spoken "
                "line(s) delivered directly via %s to %s", len(direct),
                direct[0][0], present[0] if len(present) == 1 else "the room")
        elif not state_retry.decision_failed:
            # decision_failed has its own loud warning in _invoke_tool_decision.
            logger.warning(
                "B-lite: the RP contains spoken lines (%s) and %s is in the "
                "room, but the retry delivered no speech verb either — the "
                "dialogue is lost",
                " · ".join(f"«{q[:60]}»" for q in quotes),
                ", ".join(present))

    def _speech_inputs(self, tool_name: str, listener: Optional[str],
                       lines: List[str]) -> List[str]:
        """The verb's own input for each line, spoken to ``listener`` (None:
        to the whole room) — from the skill's ``speech_call_input``, so the
        core names no input field (R1). [] when the verb cannot say it so."""
        try:
            from app.core.dependencies import get_skill_manager
            skill = get_skill_manager().get_skill_by_name(tool_name)
            make = getattr(skill, "speech_call_input", None) if skill else None
            inputs = [make(listener, line) if make else "" for line in lines]
        except Exception as err:
            logger.debug("B-lite: speech input of %s failed: %s", tool_name, err)
            return []
        return inputs if inputs and all(inputs) else []

    def _speech_fallback_calls(self, quotes: List[str], present: List[str],
                               speech_tools: List[str]) -> List[Tuple[str, str]]:
        """The deterministic delivery when the retry gave no speech verb.

        Exactly one listener: every line goes to them through the first
        in-room speech verb (DELIVERS_SPEECH without REMOTE_COMM) that can
        phrase it. Several listeners: to the room, if such a verb takes the
        room as addressee — otherwise nothing (the caller warns). Only one
        listener is safe to assume: a line spoken while two people stand
        there may be meant for either, or be the character thinking aloud.
        """
        listener = present[0] if len(present) == 1 else None
        room_verbs = set(_room_speech_tools(self.tools_dict))
        for tool_name in speech_tools:
            if tool_name not in room_verbs:
                continue
            inputs = self._speech_inputs(tool_name, listener, quotes)
            if inputs:
                return [(tool_name, text) for text in inputs]
        return []

    def _render_speech_retry(
        self,
        quotes: List[str],
        present: List[str],
        speech_tools: List[str]) -> Tuple[str, str]:
        """Build the speech-retry prompt from ``tasks/speech_retry.md``.

        The tool descriptions come from the skills themselves — the core names
        no verb and no input field (R1). The example is a FILLED call: the
        first line, said to the first person present, in the verb's own input
        shape (``speech_call_input``). A placeholder example was copied
        verbatim by small tool models (3 of 3 retries on 2026-11-25, every
        line lost); a copied filled example is the real first line. A verb
        set that cannot phrase one gets no example — its description states
        the fields."""
        from app.core import prompt_templates
        from app.core.tool_formats import format_example
        descriptions = []
        try:
            from app.core.dependencies import get_skill_manager
            sm = get_skill_manager()
        except Exception:
            sm = None
        for name in speech_tools:
            skill = sm.get_skill_by_name(name) if sm else None
            descriptions.append({
                "name": name,
                "description": (getattr(skill, "description", "") or "").strip(),
            })
        example = ""
        room_verbs = set(_room_speech_tools(self.tools_dict))
        # In-room verbs first: the people present are who the lines reach.
        for name in sorted(speech_tools, key=lambda n: n not in room_verbs):
            inputs = self._speech_inputs(name, present[0], quotes[:1])
            if inputs:
                example = format_example(self.tool_format, name, inputs[0])
                break
        return prompt_templates.render_task(
            "speech_retry",
            character=self.agent_name or "the character",
            quotes=list(quotes),
            present=list(present),
            tools=descriptions,
            example=example)

    # ------------------------------------------------------------------
    # Tool execution
    # ------------------------------------------------------------------

    async def _execute_tools(
        self,
        tool_matches: List[Tuple[str, str]],
        tool_results: List[Tuple[str, str]],
        pending_deferred: List[Tuple[str, str]]) -> AsyncGenerator[StreamEvent, None]:
        """Execute tools, yielding events and collecting results and deferred calls."""
        # The gate (skill rules + profile) and the log rows of the calls that
        # never run: ONE worker-thread hop for every match, before the loop.
        verdicts = await asyncio.to_thread(self._tool_verdicts, tool_matches)
        for (tool_name, tool_input_text), (verdict, text) in zip(tool_matches, verdicts):
            if verdict == "blocked":
                tool_results.append((tool_name, text))
                yield ToolResultEvent(tool_name=tool_name, result=text)
                continue
            if verdict == "unknown_tool":
                tool_results.append((tool_name, f"[{tool_name} error]: {text}"))
                continue
            if verdict in ("deferred", "suppressed"):
                if verdict == "deferred":
                    pending_deferred.append((tool_name, tool_input_text.strip()))
                continue

            tool_input_text = tool_input_text.strip()
            logger.info("Tool runs: %s", tool_name)
            logger.debug("Input: %s", tool_input_text[:80])

            yield ToolStartEvent(tool_name=tool_name)

            try:
                if self.tool_executor:
                    tool_result = await self.tool_executor(tool_name, tool_input_text)
                else:
                    tool_func = self.tools_dict[tool_name]
                    from app.core.skill_gate import run_tool
                    tool_result = await asyncio.to_thread(
                        run_tool, self.agent_name, tool_name, lambda: tool_func(tool_input_text),
                        tool_input=tool_input_text)

                result_preview = tool_result[:200] if len(tool_result) > 200 else tool_result
                logger.debug("Ergebnis: %s", result_preview)

                yield ToolEndEvent(tool_name=tool_name)
                yield ToolResultEvent(tool_name=tool_name, result=tool_result)
                tool_results.append((tool_name, tool_result))

            except Exception as tool_error:
                error_msg = f"Fehler beim {tool_name}: {str(tool_error)}"
                logger.error("%s", error_msg)
                yield ToolEndEvent(tool_name=tool_name)
                yield ToolErrorEvent(tool_name=tool_name, error=error_msg)
                tool_results.append((tool_name, f"Fehler: {tool_error}"))

    def _tool_verdicts(self, tool_matches: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
        """Thread side of _execute_tools: one (verdict, text) per match, in
        order — "blocked" (text = the error result), "unknown_tool" (text =
        the error message), "deferred", "suppressed" or "run". Reads the skill
        gate once for all matches and writes the log rows of the calls that
        will not run."""
        from app.core.skill_gate import tool_blocked_reasons
        from app.core.tool_call_log import record
        reasons = tool_blocked_reasons(self.agent_name, [n for n, _ in tool_matches])
        suppressed = (_suppress_in_person_tool_names()
                      if self.suppress_move_in_conversation else frozenset())
        out: List[Tuple[str, str]] = []
        for tool_name, tool_input_text in tool_matches:
            reason = reasons.get(tool_name)
            if reason:
                result = f"Error: {reason}"
                record(character=self.agent_name, tool=tool_name, status="blocked",
                       tool_input=tool_input_text, result=result)
                out.append(("blocked", result))
                continue
            if tool_name not in self.tools_dict:
                available = ", ".join(self.tools_dict.keys())
                logger.warning("Tool '%s' hallucinated (available: %s)", tool_name, available)
                error_msg = (
                    f"Tool '{tool_name}' is not available. "
                    f"Available tools: {available}. "
                    f"Please retry using the correct tool name."
                )
                record(character=self.agent_name, tool=tool_name, status="unknown_tool",
                       tool_input=tool_input_text, result=error_msg)
                out.append(("unknown_tool", error_msg))
                continue
            stripped = tool_input_text.strip()
            # Deferred tools: remember instead of executing → chat LLM answers first.
            # Attachment-referencing calls ride along: their attachment (this
            # turn's generated image) only exists after the image tools ran.
            if tool_name in self.deferred_tools or _defers_for_attachment(
                    tool_name, stripped):
                logger.info("Tool DEFERRED: %s (runs after the chat reply)", tool_name)
                out.append(("deferred", ""))
                continue
            # Do not leave while answering an in-person conversation.
            # Packages declare which verbs this suppression applies to.
            if tool_name in suppressed:
                record(character=self.agent_name, tool=tool_name, status="suppressed",
                       tool_input=stripped, result="suppressed: in-person reply turn")
                logger.info("%s suppressed — reply in the same in-person turn "
                            "(nobody walks away while speaking)", tool_name)
                out.append(("suppressed", ""))
                continue
            out.append(("run", ""))
        return out

    # ------------------------------------------------------------------
    # Deferred tool execution (after chat response)
    # ------------------------------------------------------------------

    async def _run_deferred_tools(
        self, rp_response: str, pending_deferred: List[Tuple[str, str]] = None,
        user_input: str = "") -> AsyncGenerator[StreamEvent, None]:
        """Run the deferred tools after the chat response, with RP context
        injected.

        ``user_input`` is injected as well so that tools (image generation,
        for example) can extract avatar changes from the user's input.
        """
        if not pending_deferred:
            return
        # Attachment sends run last: their image is produced by the other
        # deferred tools (the image verbs) of this same batch. Stable sort
        # keeps the remaining order untouched.
        pending_deferred = _attachment_sends_last(pending_deferred)
        rp_text = rp_response.strip() if rp_response else ""
        user_text = user_input.strip() if user_input else ""
        logger.info("DEFERRED TOOLS: %d tool(s) after the chat response (rp_context=%d, user_input=%d chars)",
                     len(pending_deferred), len(rp_text), len(user_text))
        unknown = [(n, i) for n, i in pending_deferred if n not in self.tools_dict]
        if unknown:
            # The log rows of the calls without an executor, in one hop.
            def _record_unknown():
                from app.core.tool_call_log import record
                for name, text in unknown:
                    record(character=self.agent_name, tool=name, status="unknown_tool",
                           tool_input=text, result=f"Tool '{name}' is not available.")
            await asyncio.to_thread(_record_unknown)
        for tool_name, tool_input_text in pending_deferred:
            if tool_name not in self.tools_dict:
                continue
            # Inject RP context and the user's input into the tool input
            enriched_input = _inject_rp_context(tool_input_text, rp_text, user_text)
            logger.info("Running deferred tool: %s", tool_name)
            yield DeferredToolEvent(tool_name=tool_name)
            yield ToolStartEvent(tool_name=tool_name)
            try:
                if self.tool_executor:
                    tool_result = await self.tool_executor(tool_name, enriched_input)
                else:
                    tool_func = self.tools_dict[tool_name]
                    from app.core.skill_gate import run_tool
                    tool_result = await asyncio.to_thread(
                        run_tool, self.agent_name, tool_name, lambda: tool_func(enriched_input),
                        tool_input=enriched_input)
                yield ToolEndEvent(tool_name=tool_name)
                yield ToolResultEvent(tool_name=tool_name, result=tool_result)
                if is_error_result(tool_result):
                    # The failure is reported (warning + narrator line +
                    # notification) — off the event loop, it writes the DB.
                    # notify=False: a streaming run (thought/act/story) has
                    # no player in it; the narrator line is enough.
                    await asyncio.to_thread(
                        report_deferred_failure, self.agent_name, tool_name,
                        tool_result, notify=False)
                else:
                    logger.info("Deferred tool result: %s -> %s", tool_name,
                                str(tool_result)[:100])
            except Exception as def_err:
                logger.error("Deferred tool error: %s: %s", tool_name, def_err)
                yield ToolEndEvent(tool_name=tool_name)
                yield ToolErrorEvent(tool_name=tool_name, error=str(def_err))
                await asyncio.to_thread(
                    report_deferred_failure, self.agent_name, tool_name,
                    f"Error: {def_err}", notify=False)

    # ------------------------------------------------------------------
    # Tool result formatting (system prompt context)
    # ------------------------------------------------------------------

    def _format_tool_context(self, tool_results: List[Tuple[str, str]]) -> str:
        """Formats tool results as system-prompt context.

        Replaces the old tool_exchange/"please continue" system. Reads the
        character template (roleplay or not): call it off the event loop.
        """
        parts = ["[Ausgefuehrte Aktionen:]"]
        for name, result in tool_results:
            parts.append(f"- {name}: {result}")
        parts.append("")
        parts.append("Beziehe diese Ergebnisse natuerlich in deine Antwort ein.")
        parts.append(
            "WICHTIG: Bilder werden GENERIERT und in der Galerie gespeichert — "
            "sie werden NICHT gesendet, geschickt oder verschickt. "
            "Verwende NIEMALS Woerter wie 'gesendet', 'geschickt', 'verschickt', "
            "'gepostet' oder 'hochgeladen' wenn du ueber generierte Bilder sprichst. "
            "Sage stattdessen z.B. 'Ich habe ein Bild gemacht' oder "
            "'Schau mal, das Bild ist in meiner Galerie'."
        )
        parts.append(
            "Falls eine CAPTION enthalten ist, behandle sie NICHT als Beschreibung einer Aktion."
        )
        # Roleplay: handle tool errors while staying in character.
        # Chatbots: tell the user when a tool failed.
        try:
            if self.agent_name:
                from app.models.character_template import is_roleplay_character
                if is_roleplay_character(self.agent_name):
                    parts.append(
                        "Falls ein Tool-Ergebnis 'Fehler' enthaelt: erwaehne den Fehler NICHT, "
                        "entschuldige dich NICHT fuer technische Probleme. "
                        "Antworte einfach normal, als haettest du kein Tool benutzt."
                    )
        except Exception:
            pass
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # LLM Logging helpers
    # ------------------------------------------------------------------

    async def _log_llm_call_off_loop(self, *args, lane_info=None, **kwargs):
        """``_log_llm_call`` in a worker thread: the line goes to a file and
        the stats row to the world DB. Lane and overflow provenance are read
        HERE, on the loop, from the registration's in-memory state, so the
        thread receives finished values (to_thread copies the context, the
        turn trace stays attached)."""
        if not self.log_task:
            return
        await asyncio.to_thread(
            self._log_llm_call, *args, lane_info=lane_info or self._lane_fields(),
            overflow_from=self._overflow_from(), **kwargs)

    async def _log_llm_error_off_loop(self, *args, **kwargs):
        """``_log_llm_error`` in a worker thread, provenance read on the loop."""
        if not self.log_task:
            return
        await asyncio.to_thread(
            self._log_llm_error, *args, overflow_from=self._overflow_from(), **kwargs)

    async def _character_config_off_loop(self) -> Optional[dict]:
        """This character's config, read in a worker thread (None without a
        character) — for a routing call that must stay on the loop."""
        if not self.agent_name:
            return None

        def _read() -> dict:
            try:
                from app.models.character import get_character_config
                return get_character_config(self.agent_name) or {}
            except Exception:
                return {}
        return await asyncio.to_thread(_read)

    def _log_llm_call(self, active_llm, system_content, user_input,
                      response, llm_label, start_time, history=None,
                      finish_reason="", usage=None, lane_info=None,
                      overflow_from=None):
        """Logs a completed LLM call.

        ``usage`` is the provider's report (``LLMResponse.usage`` shape). When
        it is there its token counts replace the character estimate, and its
        ``cached_tokens`` goes to the log line; None keeps the estimate.

        ``finish_reason`` is the provider's stop reason when it is known ("" =
        not reported). Streaming bypasses the queue, so these lines are written
        here instead of in ``provider_queue._log_task_result`` — without the
        argument the four SSE tasks would be the only ones in llm_calls.jsonl
        that cannot say whether the answer was cut off at the token budget.
        The same holds for the cache lane: the registration took one, so it is
        looked up here (``_lane_fields``) instead of by the queue worker.
        ``lane_info`` overrides that lookup for a call that ran on a lane of
        its own — the nested tool decision, whose registration is suspended
        exactly while it runs. ``overflow_from`` likewise overrides
        ``_overflow_from`` (None = look it up).
        """
        if not self.log_task:
            return
        try:
            from app.utils.llm_logger import log_llm_call, estimate_tokens, get_max_tokens
            prov = self._resolve_provider(active_llm)
            _lane, _cache_key = lane_info or self._lane_fields()
            log_llm_call(
                task=self.log_task,
                model=get_model_name(active_llm),
                agent_name=self.agent_name,
                provider=prov,
                system_prompt=system_content,
                user_input=user_input,
                response=response,
                duration_s=time.monotonic() - start_time,
                tokens_input=((usage or {}).get("prompt_tokens")
                              or estimate_tokens(system_content + user_input)),
                tokens_output=((usage or {}).get("completion_tokens")
                               or estimate_tokens(response)),
                max_tokens=get_max_tokens(active_llm),
                tokens_cached=(usage or {}).get("cached_tokens"),
                messages=history or None,
                finish_reason=finish_reason or "",
                lane=_lane,
                cache_key=_cache_key,
                overflow_from=(self._overflow_from() if overflow_from is None
                               else overflow_from),
                llm=active_llm,
                llm_role=llm_label)
        except Exception as e:
            logger.error("LLM log error: %s", e)

    def _overflow_from(self) -> str:
        """The registration owns provenance because it may have changed pools."""
        if self.chat_task_id:
            from app.core.provider_manager import get_provider_manager
            return get_provider_manager().chat_overflow_from(self.chat_task_id)
        return ""

    def _lane_fields(self) -> Tuple[Optional[int], str]:
        """``(lane, cache key)`` of this turn for the log line.

        The lane is the one the streaming registration took — only the
        registration knows it, so it is read back from the provider manager.
        The key is derived even without a registration: it says which prompt
        beginning this call produced, which is worth logging on its own.
        """
        fallback = getattr(self, "_stream_lane_handle", None)
        if fallback is not None:
            return fallback.lane_id, fallback.cache_key
        lane: Optional[int] = None
        cache_key = ""
        try:
            if self.chat_task_id:
                from app.core.provider_manager import get_provider_manager
                lane, cache_key = get_provider_manager().chat_lane_info(
                    self.chat_task_id)
            if not cache_key:
                from app.core.llm_lanes import cache_key_for
                cache_key = cache_key_for(self.log_task, self.agent_name)
        except Exception:
            pass
        return lane, cache_key

    def _log_llm_error(self, active_llm, system_content, user_input,
                       llm_label, error, start_time, partial_response="",
                       history=None, overflow_from=None):
        """Logs a failed LLM call (``overflow_from`` as in _log_llm_call)."""
        if not self.log_task:
            return
        try:
            from app.utils.llm_logger import log_llm_call, estimate_tokens, get_max_tokens
            prov = self._resolve_provider(active_llm)
            log_llm_call(
                task=self.log_task,
                model=get_model_name(active_llm),
                agent_name=self.agent_name,
                provider=prov,
                system_prompt=system_content,
                user_input=user_input,
                response=partial_response,
                duration_s=time.monotonic() - start_time,
                tokens_input=estimate_tokens(system_content + user_input),
                max_tokens=get_max_tokens(active_llm),
                messages=history or None,
                error=str(error),
                overflow_from=(self._overflow_from() if overflow_from is None
                               else overflow_from),
                llm=active_llm,
                llm_role=llm_label)
        except Exception:
            pass

    def _resolve_provider(self, llm) -> str:
        """The provider name of an LLM client, for the log line.

        Asks ``ProviderManager.provider_name_for``, which is the one place
        that answers this: it reads the name the router stamped on the client
        and only falls back to matching the endpoint. Doing the endpoint match
        here as well would give the log a different answer than the lanes for
        two providers sharing one AI-Hub URL.
        """
        try:
            from app.core.provider_manager import get_provider_manager
            return get_provider_manager().provider_name_for(llm)
        except Exception:
            return ""

    def _fallback_after_upstream_error(
            self, failed_llm, err: BaseException, tried: set, *,
            character_config: Optional[dict] = None):
        """On an upstream failure during stream init: take the failed model/
        provider out of rotation and resolve the next provider in the chain.

        Only fires for genuine upstream failures (5xx / connection / gateway
        "No healthy backend"), never for user-/input errors. Returns a fresh LLM
        client, or None when the error is non-retryable or the chain is
        exhausted. Updates self.llm so later iterations use the fallback.

        A "No healthy backend for model X" 503 is MODEL-specific: only that
        (provider, model) is cooled down, the provider stays available for its
        other models. A connection/5xx failure cools the whole provider down.

        Only the main/chat LLM streams through here (the tool decision runs
        non-streaming since 2026-07), so the routing task for the re-resolve
        is reliably ``self.log_task`` ("chat_stream"/"thought").

        Note: per-turn overrides (frequency_penalty / anti-rep temperature) are
        lost on the fallback provider — acceptable in the error path.

        Runs on the event loop (the re-resolve books a quota slot, which must
        not straddle a suspension point); the caller reads the character
        config off the loop and hands it in as ``character_config``.
        """
        from app.core.llm_router import (
            _is_upstream_failure, _cooldown_provider, resolve_llm,
            mark_model_unhealthy)
        from app.core.llm_client import _is_no_backend_error
        from app.core.provider_quota import is_rate_limit_error
        limited = is_rate_limit_error(err)
        if not limited and not _is_upstream_failure(err):
            return None
        prov_name = self._resolve_provider(failed_llm)
        if not prov_name:
            # Can't identify the provider → can't cool it down or safely switch.
            return None
        failed_model = get_model_name(failed_llm)
        tried.add((prov_name, failed_model))
        if limited:
            from app.core.provider_manager import get_provider_manager
            provider = get_provider_manager().get_provider(prov_name)
            if provider:
                provider.quota.exhaust(err)
        elif _is_no_backend_error(err):
            # Model-specific — leave the provider up for its other models.
            mark_model_unhealthy(prov_name, failed_model)
        else:
            _cooldown_provider(prov_name, f"stream upstream-fail: {str(err)[:120]}")
        if not self.log_task:
            return None
        instance = resolve_llm(self.log_task, agent_name=self.agent_name,
                               character_config=character_config)
        if instance is not None and (instance.provider_name, instance.model) in tried:
            # Not sent: its booked quota slot must not sit out the window.
            from app.core.llm_router import release_reservation
            release_reservation(instance)
            instance = None
        if instance is None:
            logger.warning(
                "Stream-Fallback erschoepft (task=%s, fehlgeschlagen=%s/%s): %s",
                self.log_task, prov_name, failed_model, str(err)[:160])
            return None
        new_llm = instance.create_llm()
        logger.warning(
            "Stream upstream-fail auf %s/%s — Fallback auf %s/%s",
            prov_name, failed_model, instance.provider_name, instance.model)
        self.llm = new_llm
        return new_llm
