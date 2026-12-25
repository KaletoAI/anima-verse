"""Temporary NPCs — generate / validate / repair / apply, plus the TTL sweep.

A temporary NPC is an ordinary character with the ``npc-temporary`` template.
Everything that makes it "temporary" is template content, not code:

* the ``temporary_npc`` feature flag marks the kind (fails CLOSED, see
  ``character_template.template_feature``) — a SECOND kind of NPC is another
  template JSON with the same flag, not another code path here;
* every expensive subsystem (memory, relationships, thoughts, intents, moods,
  random events, wardrobe) is switched off in that template's ``features``, and
  the gates that read them live at the central write/call points, so nothing in
  the core has to know what an NPC is;
* the NPC's one standing task and its one free-text outfit are template FIELDS,
  which is why the chat prompt and the image prompt pick them up without a line
  of code here.

The generation pipeline reuses the World-Dev machinery unchanged: the same
schema-markdown loader, the same ```json:<type>``` fence extractor, the same
``world_dev_apply.apply_character``. What this module adds is the sequencing —
generate → validate → repair → apply — with no human in the loop.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from app.core.game_time import GameDuration, GameTime
from app.core.log import get_logger
from app.core.timeutils import game_time

logger = get_logger("npc_ops")

#: The template that defines a temporary NPC. Fixed here, never chosen by the
#: LLM — the schema tells the model not to emit a `template` field at all.
NPC_TEMPLATE = "npc-temporary"

#: Schema markdown under shared/world_dev_schemas/.
NPC_SCHEMA = "npc_character"

#: The fence marker the generator must produce.
NPC_FENCE = "npc"

#: Cap for the repair turn's gap list — the validator is told to stay under 30.
MAX_GAP_LINES = 30


# ---------------------------------------------------------------------------
# Prompt assembly
# ---------------------------------------------------------------------------

def npc_template_name(template: str = "") -> str:
    """Resolve a requested NPC template to a usable one.

    A location slot may name its OWN template (plan-npc-auto-spawn.md § 1) —
    that is how a second NPC kind stays a JSON file instead of a code path.
    The only condition is that the template actually marks its characters as
    temporary NPCs; anything else would put a full character with memories,
    relationships and thoughts on a disposable slot, so it falls back to the
    canonical one and says so.
    """
    from app.models.character_template import get_template

    wanted = (template or "").strip()
    if not wanted or wanted == NPC_TEMPLATE:
        return NPC_TEMPLATE
    tmpl = get_template(wanted)
    if tmpl and (tmpl.get("features") or {}).get("temporary_npc") is True:
        return wanted
    logger.warning("NPC template %r is not a temporary-NPC template — using %s",
                   wanted, NPC_TEMPLATE)
    return NPC_TEMPLATE


def npc_generable_fields(template: str = "") -> str:
    """Markdown field list for the schema's ``{generable_fields}`` slot.

    Derived from the NPC template, so adding a field to the template JSON adds
    it to the generation prompt — no code change, which is the point of making
    a second NPC kind a template variant.
    """
    from app.models.character_template import get_template

    tmpl = get_template(npc_template_name(template)) or {}
    lines: List[str] = []
    for section in tmpl.get("sections", []):
        for field in section.get("fields", []):
            if not field.get("llm_generable"):
                continue
            key = field.get("key", "")
            if not key:
                continue
            label = field.get("label", key)
            ftype = field.get("type", "text")
            if ftype == "select" and field.get("options"):
                type_info = "one of: " + " | ".join(
                    str(o.get("value")) for o in field["options"])
            elif ftype == "number":
                type_info = "number"
            else:
                type_info = "text"
            required = " (REQUIRED)" if field.get("required") else ""
            store = " [config]" if field.get("store") == "config" else ""
            hint = (field.get("hint") or "").strip()
            lines.append(f"- `{key}` — {label}{required}{store}: {type_info}."
                         + (f" {hint}" if hint else ""))
    if not lines:
        # A template without generable fields cannot produce an NPC; say so
        # loudly in the prompt rather than sending an empty section.
        return "(no generable fields — the NPC template is broken)"
    # The species body slots: not template fields, so the loop above cannot
    # see them. The apply (``world_dev_apply.apply_character``) stores them.
    from app.core.body_slots import llm_slot_block
    body_slots = llm_slot_block(npc_template_name(template))
    return "\n".join(lines) + (f"\n\n{body_slots}" if body_slots else "")


#: `render_task` renders FIRST and splits on `## system` / `## user` AFTERWARDS,
#: so a markdown heading of exactly that name inside the INJECTED schema tears
#: the prompt in half — the real user turn would replace the schema's tail and
#: everything before the stray heading would be dropped. The schema is a file an
#: author edits, so the guard belongs at the injection point, not in the file's
#: review checklist.
_MARKER_RE = re.compile(r"^(##\s+)(system|user)(\s*)$",
                        re.IGNORECASE | re.MULTILINE)


def sanitize_injected_markdown(text: str) -> str:
    """Demote `## system` / `## user` headings so they cannot split a prompt."""
    return _MARKER_RE.sub(r"#\1\2\3", text or "")


def _location_labels(location_id: str, room_id: str = "") -> Tuple[str, str]:
    """Human names for the schema header. Unknown ids fall back to the id."""
    from app.models.world import get_location_by_id
    loc = get_location_by_id(location_id) or {}
    loc_name = loc.get("name") or location_id or "(unspecified)"
    room_name = ""
    for room in loc.get("rooms") or []:
        if (room.get("id") or "") == room_id:
            room_name = room.get("name") or ""
            break
    return loc_name, (room_name or room_id or "(any room)")


def _adult_line() -> str:
    """What the prompt says about the age in a world variant, "" everywhere else."""
    from app.core.variant import is_variant
    return "\n\nEvery character of this world is an adult: `age` is one plain number, 18 or more." if is_variant() else ""


def build_npc_schema_text(location_id: str, room_id: str = "",
                          template: str = "",
                          place_labels: Optional[Tuple[str, str]] = None) -> str:
    """The NPC schema markdown with every placeholder filled.

    ``place_labels`` overrides the two "where this NPC belongs" lines with a
    ready (place, room) pair. That is what an NPC anchored on a painted AREA
    needs (spec § E3.2): it has no location id and no room, and the header
    must still say where it lives — the area's label and an explicit "no
    room" (``npc_spawn._area_place_labels``).
    """
    from app.models.character import list_available_characters
    from app.models.world_setup import get_world_setup_text
    from app.core.layout_prompt import load_schema

    setup = (get_world_setup_text() or "").strip()
    setup_block = f"## World setup\n\n{setup}\n\n" if setup else ""
    # Pooled NPCs count as existing names here: their profile is still there
    # and a generated twin would collide with it on apply.
    existing = ", ".join(list_available_characters(include_pooled=True)) or "(none yet)"
    loc_name, room_name = (place_labels if place_labels
                           else _location_labels(location_id, room_id))

    return sanitize_injected_markdown(load_schema(
        NPC_SCHEMA,
        world_setup_block=setup_block,
        generable_fields=npc_generable_fields(template) + _adult_line(),
        existing_characters=existing,
        location_name=loc_name,
        room_name=room_name,
    ))


# ---------------------------------------------------------------------------
# Local validation (no LLM) — the cheap half of the validate stage
# ---------------------------------------------------------------------------

def validate_npc_fields(data: Dict[str, Any], template: str = "") -> List[str]:
    """Missing/empty required fields, as `key — reason` lines.

    Required = the template's own ``required`` flags plus the name. Unlike the
    world-dev character check this does NOT demand outfits: a temporary NPC has
    none by design, its wardrobe is the ``outfit_description`` prompt text.
    """
    from app.models.character_template import get_template

    gaps: List[str] = []
    name = str(data.get("character_name") or "").strip()
    if not name:
        gaps.append("character_name — missing, every NPC needs an in-world name")
    else:
        # THE name rule (app/core/character_name.py). A gap, not a rewrite: the
        # repair turn asks the LLM for a different name, and a draft that is
        # still invalid afterwards fails the spawn. Nothing here ever sanitizes
        # a proposed name — names are never altered automatically.
        from app.core.character_name import character_name_problem
        _name_err = character_name_problem(name)
        if _name_err is not None:
            logger.warning("NPC draft name %r rejected (%s)", name, _name_err.code)
            gaps.append(f"character_name — {_name_err.message} Pick a plain "
                        f"in-world name of letters, digits, spaces, - ' and .")

    tmpl = get_template(npc_template_name(template)) or {}
    for section in tmpl.get("sections", []):
        for field in section.get("fields", []):
            key = field.get("key", "")
            if not key or key == "character_name":
                continue
            if not field.get("llm_generable") or not field.get("required"):
                continue
            if not str(data.get(key) or "").strip():
                label = field.get("label", key)
                gaps.append(f"{key} — missing, {label} is required")

    # A world variant takes nobody without an unambiguous adult age.
    from app.core.variant_gate import age_gap
    refused = age_gap(data)
    if refused:
        gaps = [g for g in gaps if not g.startswith("age —")]
        gaps.append(f"age — {refused}; every character of this world is 18 or older, give one plain number")

    # Things the schema explicitly forbids: they cost tokens downstream and
    # would drag the NPC back into the systems it is supposed to stay out of.
    if data.get("outfits"):
        gaps.append("outfits — must not be set, a temporary NPC has no wardrobe "
                    "pieces; put the clothing into outfit_description instead")
    for soul_key in ("character_soul", "character_beliefs", "character_lessons",
                     "character_goals", "character_presence", "character_task",
                     "roleplay_instructions"):
        if data.get(soul_key):
            gaps.append(f"{soul_key} — must not be set, a temporary NPC has no "
                        "soul documents")
    personality = str(data.get("character_personality") or "")
    if personality.lstrip().startswith("#"):
        gaps.append("character_personality — must be plain prose, not a markdown "
                    "document with headings")
    return gaps


def name_is_taken(name: str) -> bool:
    """True when a character of that name already exists (case-insensitive).

    Pooled NPCs count: their profile, their storage directory and their row
    are all still there, so the name is not free even though nobody in the
    world carries it right now.
    """
    from app.models.character import list_available_characters
    wanted = (name or "").strip().lower()
    if not wanted:
        return True
    return any(wanted == (c or "").strip().lower()
               for c in list_available_characters(include_pooled=True))


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------

def activate_default_skills(name: str, template: str = "",
                            tmpl: Optional[Dict[str, Any]] = None) -> List[str]:
    """Make the template's ``default_skills`` the NPC's WHOLE repertoire.

    The set is TEMPLATE DATA plus what a package declares for that template
    (``default_for`` of its verb), never a list in the core — which is what
    keeps plugin rule R1 intact here: this function knows that a template may
    name skills, not which ones.

    It is a CLOSED list, not an addition, and that follows from how the skill
    manager resolves a character's verbs (``_get_agent_skills``,
    ``app/skills/skill_manager.py:173-179``): a per-character config decides
    when it carries an ``enabled`` key, an ``ALWAYS_LOAD`` skill without one
    is off, and every OTHER skill without one is **on**. Enabling the list
    alone would therefore leave every unlisted ordinary verb switched on
    (searx among them) — so the unlisted ones are written off explicitly.

    Three deliberate details:

    * an id the running skill manager does not know is skipped SILENTLY. The
      list is written for a full installation, and packages that ship in a
      separate repo (or one an admin removed) must not make an NPC spawn
      fail — the NPC simply gets the verbs this installation has;
    * ``ALWAYS_LOAD`` skills are not written at all, in either direction.
      They are off by default already, their own lifecycles switch them on
      (that is what keeps sleep/wakeup off a temporary NPC), and a config
      file here would override that mechanism instead of using it;
    * a template WITHOUT a ``default_skills`` key changes nothing — no list,
      no opinion, the character-creation defaults stand.

    Returns the ids actually enabled — the apply result reports them.
    """
    from app.models.character import save_character_skill_config
    from app.models.character_template import get_template

    # ``tmpl`` given = an already resolved template (a full character's own,
    # see ``character_ops.create_character_core``); otherwise the NPC rule.
    if tmpl is None:
        template = npc_template_name(template)
        tmpl = get_template(template) or {}
    wanted = [str(s).strip() for s in (tmpl.get("default_skills") or [])
              if str(s).strip()]
    if not wanted:
        return []
    from app.plugins.registry import default_skill_ids_for
    wanted += [sid for sid in default_skill_ids_for(template) if sid not in wanted]
    try:
        from app.core.dependencies import get_skill_manager
        installed: Dict[str, Any] = {}
        for skill in get_skill_manager().skills:
            sid = getattr(skill, "SKILL_ID", "")
            if sid:
                installed[sid] = skill
    except Exception as e:  # noqa: BLE001
        logger.warning("default skills for %s: no skill manager (%s)", name, e)
        return []

    def _write(sid: str, on: bool) -> bool:
        try:
            save_character_skill_config(name, sid, {"enabled": on})
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("default skill '%s' not set for %s: %s", sid, name, e)
            return False

    enabled = [sid for sid in wanted
               if sid in installed and _write(sid, True)]
    disabled = [sid for sid, skill in installed.items()
                if sid not in wanted
                and not getattr(skill, "ALWAYS_LOAD", False)
                and _write(sid, False)]
    logger.info("NPC '%s': %d of %d default skills enabled, %d others "
                "switched off (%s)", name, len(enabled), len(wanted),
                len(disabled), ", ".join(sorted(disabled)) or "none")
    return enabled


def is_permanent_npc(profile: Dict[str, Any]) -> bool:
    """True when this sheet is KEPT — the one question every reader asks.

    The MODE is the admin's decision: ``lifetime`` is what was picked in the
    config form (Character config → Temporary NPC → Lifetime), and
    ``npc_permanent`` is merely derived from it
    (``character_ops._lifetime_fields`` writes both together). So a sheet that
    carries the mode WITHOUT the flag — made permanent before the flag
    existed, or imported from a content pack that only knows the mode — is
    permanent all the same, and asking for the flag alone would restamp it
    with a fresh TTL on the next revive.

    Readers ask this, writers keep writing both keys: the flag stays the fast
    field on the profile, this is the honest reading of it.
    """
    if bool(profile.get("npc_permanent")):
        return True
    return str(profile.get("lifetime") or "").strip().lower() == "permanent"


def expiry_stamp(ttl_hours: Optional[float]) -> str:
    """Canonical GAME stamp ``ttl_hours`` of game time from now, or "".

    Empty means "no TTL" — the NPC lives until an admin deletes it. Game time,
    not system time: a frozen world must freeze the NPC's lifetime with it.
    """
    try:
        hours = float(ttl_hours) if ttl_hours is not None else 0.0
    except (TypeError, ValueError):
        return ""
    if hours <= 0:
        return ""
    return (game_time() + GameDuration.of(hours=hours)).canonical()


def apply_npc(data: Dict[str, Any], location_id: str, room_id: str = "",
              briefing: str = "", ttl_hours: Optional[float] = None,
              created_by: str = "", template: str = "",
              slot_role: str = "", wanderer: bool = False,
              wander_target: str = "", radius_m: float = 0,
              home: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Create the character, then stamp the NPC-only bookkeeping onto it.

    The heavy lifting is ``world_dev_apply.apply_character`` — the very same call the
    World-Dev apply uses, with the template pinned. Everything after it is the
    handful of fields the LLM must NOT write: where the NPC stands, what it was
    generated from, and when it dies.

    ``radius_m`` is the slot's home area (spec § E3.1): above 0 the NPC is
    placed at a free point around the place instead of into ``room_id``.
    ``home`` is the other home shape (§ E3.2) — a ready ``npc_home`` dict for
    a slot authored on a painted area, which comes without a location at all.
    """
    from app.models.character import (get_character_profile,
                                      save_character_profile)
    from app.core.world_dev_apply import apply_character

    tmpl_name = npc_template_name(template)
    payload = dict(data)
    payload.pop("outfits", None)          # never a wardrobe (see validate)
    payload["template"] = tmpl_name       # fixed, never LLM-chosen
    name = str(payload.get("character_name") or "").strip()
    if not name:
        raise ValueError("character_name missing")

    from app.core import variant_gate
    refused = variant_gate.age_gap(payload)
    if refused:
        raise variant_gate.AgeRefused.about(name, refused)

    result = apply_character(payload, selected_template=tmpl_name,
                             created_by=created_by or "npc_generator")

    # Bookkeeping the generator is not allowed to set.
    # Read AND write under the per-character profile lock (DATA-3): the save
    # rewrites the whole profile_json blob, and ``apply_character``
    # above has just written this very profile. Leaf span — the skill set, the
    # finish gate and the placement all follow outside it.
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", name):
        profile = get_character_profile(name) or {}
        profile["npc_briefing"] = (briefing or "").strip()
        profile["expires_at"] = expiry_stamp(ttl_hours)
        profile["outfit_worn"] = True
        # THE SLOT TAG. What makes an NPC count towards a location's slot is this
        # pair on its profile — never its name, never its role text in prose
        # (feedback_no_name_resolution). An NPC without a slot (manual, wanderer)
        # simply carries empty ones.
        # A slot lives EITHER at a place or on a painted area (spec § E3.2), never
        # at both — the two stamps are what the two counts read, and writing both
        # (one of them empty) is what keeps them from ever describing one NPC
        # twice.
        profile["npc_slot_role"] = (slot_role or "").strip()
        profile["npc_slot_location"] = (location_id or "").strip() if slot_role else ""
        profile["npc_slot_area"] = (str((home or {}).get("area_id") or "").strip()
                                    if slot_role else "")
        profile["npc_wanderer"] = bool(wanderer)
        # THE ROAD IS STAMPED BEFORE THE PLACEMENT. The finish gate may hold this
        # NPC back, and the job it queues is what sends the wanderer off later —
        # so where it is going has to be on the profile (and in that payload)
        # before anybody asks for a placement, not one line afterwards.
        if wanderer and wander_target:
            profile["wander_origin"] = location_id
            profile["wander_target"] = wander_target
        # The standing task IS the activity baseline — one field, two consumers:
        # the chat prompt renders it (in_prompt), the world shows it as what the
        # NPC is doing.
        task = str(profile.get("standing_task") or "").strip()
        if task:
            profile["current_activity"] = task
        # Before the finish gate, whose job builds the figure: where its plain body comes from (world setting).
        from app.core import body_from_text
        shape = body_from_text.entry_for_npc(profile)
        if shape:
            profile["body_shape"] = shape
        save_character_profile(name, profile)

    # THE STANDARD SKILL SET, before the gate: a held-back NPC is a finished
    # character sheet waiting for its pictures, and its verbs are part of that
    # sheet — the asset job places it, it does not configure it. The template's
    # list is the WHOLE repertoire: unlisted ordinary verbs are switched off,
    # because a skill without a per-character config counts as ON.
    default_skills = activate_default_skills(name, tmpl_name)

    # THE FINISH GATE (plan-npc-leben § 0 A). An NPC with no portrait, no mesh
    # and no outfit text is not put on the map at all: it stays pooled and one
    # `npc_assets` job renders what is missing and places it afterwards. The
    # character SHEET is written either way — the gate decides where the NPC
    # stands, not whether it exists.
    from app.core.npc_assets import gate_placement
    held = gate_placement(name, location_id, room_id, wanderer=wanderer,
                          wander_target=wander_target, radius_m=radius_m,
                          home=home)

    # Placement, not movement: the NPC is CREATED standing there. THE one
    # helper all three placement paths share (``npc_home.place_npc``): a slot
    # with a home area stands at a free point, everything else in its room.
    if (location_id or home) and not held:
        from app.core.npc_home import place_npc
        place_npc(name, location_id, room_id, radius_m, home)

    result["expires_at"] = profile["expires_at"]
    result["default_skills"] = default_skills
    result["held_for_assets"] = held
    result["location_id"] = location_id
    result["room_id"] = room_id
    logger.info("Temporary NPC '%s' created at %s (expires %s)%s",
                name, location_id or "(nowhere)",
                profile["expires_at"] or "never",
                " — held back until its assets exist" if held else "")
    return result


# ---------------------------------------------------------------------------
# Listing + sweep
# ---------------------------------------------------------------------------

def npc_summary(name: str) -> Dict[str, Any]:
    """One row for the Game-Admin NPC list.

    ``home`` is the ONE field that makes a roaming NPC readable at all
    (spec § E3): a circle or area NPC stands out in the open, so its
    ``location_id``, ``location_name`` and ``room_id`` are all empty and the
    row would otherwise say nothing about where that NPC is. It is
    ``npc_home.describe`` — "within 60 m of Old Mill" for a circle, the
    painted label for an area — and "" for an NPC that has no home area at
    all (a room NPC, and every NPC before § E3).
    """
    from app.core.npc_home import describe
    from app.models.character import (get_character_current_location,
                                      get_character_current_room,
                                      get_character_profile)
    from app.models.world import get_location_name

    profile = get_character_profile(name) or {}
    expires_at = str(profile.get("expires_at") or "")
    remaining = remaining_span(expires_at)
    location_id = get_character_current_location(name) or ""
    home = profile.get("npc_home")
    return {
        "name": name,
        "template": profile.get("template") or NPC_TEMPLATE,
        "standing_task": profile.get("standing_task") or "",
        "dialogue_style": profile.get("dialogue_style") or "",
        "arrival_reason": profile.get("arrival_reason") or "",
        "goals": profile.get("npc_goals") or "",
        "briefing": profile.get("npc_briefing") or "",
        "outfit_description": profile.get("outfit_description") or "",
        "slot_role": profile.get("npc_slot_role") or "",
        "slot_location": profile.get("npc_slot_location") or "",
        "slot_area": profile.get("npc_slot_area") or "",
        "home": describe(home) if isinstance(home, dict) else "",
        "wanderer": bool(profile.get("npc_wanderer")),
        "location_id": location_id,
        "location_name": get_location_name(location_id) if location_id else "",
        "room_id": get_character_current_room(name) or "",
        "expires_at": expires_at,
        "expires_label": (GameTime.parse(expires_at).display_label()
                          if _is_stamp(expires_at) else ""),
        # WHEN it ends is not HOW LONG is left. The stamp answers a question
        # nobody asks about an NPC that was spawned for two hours — the list
        # wants the span, and the span is game-clock arithmetic, which is the
        # server's job alone (the client has no game clock to subtract from).
        "remaining_hours": remaining[0],
        "remaining_label": remaining[1],
        "expired": is_expired(expires_at),
        # PERMANENT is a decision, not a missing stamp. An NPC that never got
        # a TTL and one an admin explicitly made permanent both carry
        # ``expires_at ""`` — only the lifetime decision tells the list which
        # of the two it is showing, and it is what keeps a revive from
        # re-stamping the sheet.
        "permanent": is_permanent_npc(profile),
    }


def _is_stamp(value: str) -> bool:
    try:
        GameTime.parse(value)
        return True
    except (ValueError, TypeError):
        return False


def remaining_span(expires_at: str) -> Tuple[Optional[float], str]:
    """How much GAME time is left on a TTL stamp: ``(hours, label)``.

    The SERVER computes the span, never the client: the remaining time is
    ``stamp - game_time()``, and the game clock is the server's — a browser
    subtracting its own wall clock from a world stamp would answer nonsense in
    a frozen or fast-running world.

    ``hours`` is the signed span rounded to two decimals, ``label`` the English
    text the Game-Admin list renders behind the hourglass ("2h 30m", "18m",
    "2h" — never "2h 0m"). No stamp at all answers ``(None, "")``: an NPC
    without a TTL lives until an admin deletes it, which is not the same state
    as an expired one.

    A NEGATIVE span is a real state, not an error — the sweep runs on a tick,
    so an NPC can be past its stamp and still standing; it reads "expired". The
    boundary follows :func:`is_expired` (``>=``), so a span of exactly zero is
    expired too and the label can never contradict the row's ``expired`` flag.
    """
    if not _is_stamp(expires_at):
        return None, ""
    left = GameTime.parse(expires_at) - game_time()
    hours = round(left.total_seconds / 3600.0, 2)
    if left.total_seconds <= 0:
        return hours, "expired"
    whole_hours, rest = divmod(left.total_seconds, 3600)
    minutes = rest // 60
    if whole_hours:
        return hours, f"{whole_hours}h {minutes}m" if minutes else f"{whole_hours}h"
    return hours, f"{minutes}m"


def is_expired(expires_at: str) -> bool:
    """True when the stamp is set AND the game clock has passed it."""
    if not _is_stamp(expires_at):
        return False
    return game_time() >= GameTime.parse(expires_at)


def list_npcs() -> List[Dict[str, Any]]:
    from app.models.character import list_temporary_npcs
    return [npc_summary(n) for n in list_temporary_npcs()]


def sweep_expired_npcs() -> int:
    """POOL every temporary NPC whose game-time TTL has run out.

    Since plan-npc-auto-spawn.md § 3 the sweep no longer deletes: the profile
    is kept and the row is marked pooled, so the next spawn of that role can
    re-use a finished character sheet instead of paying for three LLM turns.
    What the other characters remembered about the NPC still goes — pooling
    changes the NPC's fate, not the memory decision (§ 10.4 of the temp-NPC
    plan). An NPC without ``expires_at`` is never swept; it lives until an
    admin deletes it.

    A PERMANENT sheet (:func:`is_permanent_npc`) is never swept EITHER, stamp
    or no stamp — the lifetime decision outranks the stamp, and a sheet made
    permanent before ``npc_permanent`` existed may still carry a stale one
    that an older revive wrote onto it. Pooling it would be a one-way door
    (``npc_pool.take_from_pool`` skips a permanent sheet), so the kept
    character would quietly leave the world. The stale stamp is HEALED here
    instead, the same way ``npc_pool.revive_from_pool`` heals it: the flag is
    written and the stamp cleared, so the admin list stops showing
    "expires in …" beside "permanent".

    ONE NPC IS LEFT ALONE: the one an avatar is talking to right now — the
    same rule ``sweep_closed_windows`` uses (``npc_actions._in_chat``, the
    AgentLoop's HOT window), so a lifetime never runs out mid-sentence. It
    goes on the next sweep, once the conversation has cooled.
    """
    from app.core.npc_actions import _in_chat
    from app.core.npc_pool import pool_npc
    from app.models.character import (get_character_profile,
                                      list_temporary_npcs,
                                      save_character_profile)

    removed = 0
    for name in list_temporary_npcs():
        try:
            profile = get_character_profile(name) or {}
            if is_permanent_npc(profile):
                if (profile.get("expires_at")
                        or not profile.get("npc_permanent")):
                    # Read AGAIN under the per-character profile lock and heal
                    # only OUR two keys (DATA-3): the copy above was read for
                    # the decision, and writing it back would drop whatever a
                    # concurrent writer stored. ``pool_npc`` below stays
                    # outside — it takes this lock itself and reaches
                    # ``end_interaction`` (two profile locks).
                    from app.core.keyed_lock import keyed_lock
                    with keyed_lock("character_profile", name):
                        profile = get_character_profile(name) or {}
                        profile["npc_permanent"] = True
                        profile["expires_at"] = ""
                        save_character_profile(name, profile)
                    logger.info("Sweep: '%s' is permanent — the stale TTL is "
                                "cleared and the flag written, not pooled",
                                name)
                continue
            if not is_expired(str(profile.get("expires_at") or "")):
                continue
            if _in_chat(name):
                continue
            if pool_npc(name, reason="ttl"):
                removed += 1
        except Exception as e:  # noqa: BLE001
            logger.debug("npc sweep(%s) error: %s", name, e)
    return removed


def sweep_closed_windows() -> int:
    """POOL every living slot NPC whose slot's TIME WINDOW has closed.

    The counterpart of the spawn side (spec § E2): ``missing_slots`` stops
    wanting a role once its window is shut, and this puts the ones already
    standing there away again — the forest's robbers are gone by daylight and
    the same character sheets come back at nightfall, because pooling keeps
    them.

    The SLOT TAG resolves the window, never a name (feedback_no_name_resolution):
    ``npc_slot_location`` + ``npc_slot_role`` on the profile point at the
    location's slot list, and its ``when`` is the answer. An NPC of a PAINTED
    AREA (spec § E3.2) is resolved exactly the same way over
    ``npc_slot_area`` + the area's ``meta.npc_slots`` — one mechanic, two
    places a slot may be authored. Two NPCs are left alone:

    * one an avatar is talking to right now — the same rule the action tick
      uses (``npc_actions._in_chat``), so a window never closes mid-sentence.
      It goes on the next sweep, once the conversation has cooled;
    * a WANDERER. It carries a slot stamp from wherever it was generated, but
      it does not live there — its lifetime is the TTL sweep's business.

    A pooled NPC is not in ``list_temporary_npcs`` at all, so an NPC the
    finish gate still holds back is nothing this has to skip.

    Called by the ``npc_windows`` tick (``periodic_jobs._sub_npc_windows``,
    every 120 real seconds) — deliberately NOT by the hourly TTL sweep: a
    window closes at a named minute of the game day, and an hourly cadence
    would leave the night NPCs standing around all morning.
    """
    from app.core.npc_pool import pool_npc
    from app.core.npc_spawn import area_slots, normalize_slots
    from app.core.npc_windows import slot_window_open
    from app.models.character import get_character_profile, list_temporary_npcs
    from app.models.terrain import get_area
    from app.models.world import get_location_by_id

    now = game_time()
    pooled = 0
    for name in list_temporary_npcs():
        try:
            profile = get_character_profile(name) or {}
            if profile.get("npc_wanderer"):
                continue
            location_id = str(profile.get("npc_slot_location") or "").strip()
            area_id = str(profile.get("npc_slot_area") or "").strip()
            role = str(profile.get("npc_slot_role") or "").strip()
            if not role or not (location_id or area_id):
                continue
            if area_id:
                slots = area_slots(get_area(area_id) or {})
            else:
                slots = normalize_slots(
                    (get_location_by_id(location_id) or {}).get("npc_slots"))
            slot = next((s for s in slots
                         if s["role"].lower() == role.lower()), None)
            if slot is None or slot_window_open(slot["when"], now):
                continue
            from app.core.npc_actions import _in_chat
            if _in_chat(name):
                continue
            if pool_npc(name, reason="window closed"):
                pooled += 1
        except Exception as e:  # noqa: BLE001
            logger.debug("npc window sweep(%s) error: %s", name, e)
    return pooled


# ---------------------------------------------------------------------------
# The blocking pipeline — the one the automatic spawns use
# ---------------------------------------------------------------------------

#: The routed LLM task of an automatic NPC generation. The manual dialog picks
#: a model by hand (there is a human at the browser); an automatic spawn has
#: nobody to ask, so it goes through the ordinary routing table like every
#: other background LLM job (/admin/settings → LLM Routing).
NPC_TASK = "npc_generate"

#: Completion cap for one generation turn. An NPC sheet is a small flat JSON
#: object; a model that runs past this is looping, not writing.
NPC_MAX_TOKENS = 2500


def generate_npc_blocking(briefing: str, location_id: str, room_id: str = "",
                          ttl_hours: Optional[float] = None,
                          template: str = "", slot_role: str = "",
                          wanderer: bool = False, wander_target: str = "",
                          created_by: str = "npc_auto",
                          radius_m: float = 0,
                          home: Optional[Dict[str, Any]] = None,
                          place_labels: Optional[Tuple[str, str]] = None
                          ) -> Dict[str, Any]:
    """generate → validate → repair → apply, synchronously. For queue workers.

    Same four stages and the same helpers as the SSE pipeline, with two
    deliberate differences, both of which come from there being no human at
    the other end:

    * the LLM goes through ``llm_call`` (routing table + provider queue)
      instead of a model picked in a dialog — an automatic spawn cannot ask
      anyone which model to use;
    * the LLM VALIDATOR stage is skipped. Its value is a second opinion for a
      person watching the stream; here it would double the cost of every
      spawn, and the local field check is what the apply stage enforces
      anyway. So: one generate turn, and one repair turn only when the local
      check found gaps.

    ``home`` + ``place_labels`` are the AREA-anchored spawn (spec § E3.2): no
    location id, no room, the painted polygon as the NPC's home and its label
    as what the schema header calls the place. Everything else — the two
    turns, the local check, the apply — is identical, which is the point.

    Returns ``{"ok": bool, "character": str, "error": str, "gaps": [...],
    "held_for_assets": bool}`` — the last one says the NPC was created but is
    NOT in the world yet (the finish gate, see ``npc_assets``).
    """
    import json as _json

    from app.core.llm_router import llm_call
    from app.core.prompt_templates import render_task
    from app.core.layout_prompt import extract_json_block

    if not briefing.strip():
        return {"ok": False, "error": "briefing required"}

    tmpl = npc_template_name(template)
    schema_text = build_npc_schema_text(location_id, room_id, tmpl,
                                        place_labels=place_labels)

    def _turn(task_template: str, **vars_: Any) -> Optional[Dict[str, Any]]:
        system_prompt, user_prompt = render_task(task_template, **vars_)
        response = llm_call(NPC_TASK, system_prompt, user_prompt,
                            agent_name="NpcGenerator",
                            label=f"NPC spawn ({slot_role or 'wanderer'})",
                            max_tokens=NPC_MAX_TOKENS)
        return extract_json_block(getattr(response, "content", "") or "",
                                  NPC_FENCE)

    try:
        data = _turn("npc_generate", schema_text=schema_text,
                     briefing=briefing.strip())
    except Exception as e:  # noqa: BLE001
        logger.warning("NPC auto-generate failed: %s", e)
        return {"ok": False, "error": str(e)}
    if not data:
        return {"ok": False, "error": "no ```json:npc block in the answer"}

    gaps = validate_npc_fields(data, tmpl)
    name = str(data.get("character_name") or "").strip()
    if name and name_is_taken(name):
        gaps.append(f"character_name — '{name}' already exists in this world, "
                    "pick a different in-world name")
    if gaps:
        try:
            repaired = _turn("npc_repair", schema_text=schema_text,
                             draft_json=_json.dumps(data, ensure_ascii=False,
                                                    indent=2),
                             gaps="\n".join(f"- {g}" for g in gaps[:MAX_GAP_LINES]))
            if repaired:
                data = repaired
        except Exception as e:  # noqa: BLE001
            logger.warning("NPC auto-repair failed, keeping the draft: %s", e)

    blocking = validate_npc_fields(data, tmpl)
    if blocking:
        return {"ok": False, "error": "still incomplete after repair",
                "gaps": blocking}
    name = str(data.get("character_name") or "").strip()
    if name_is_taken(name):
        return {"ok": False, "error": f"a character named '{name}' already exists"}
    try:
        applied = apply_npc(data, location_id, room_id, briefing, ttl_hours,
                            created_by, template=tmpl, slot_role=slot_role,
                            wanderer=wanderer, wander_target=wander_target,
                            radius_m=radius_m, home=home)
    except Exception as e:  # noqa: BLE001
        logger.error("NPC auto-apply failed: %s", e)
        return {"ok": False, "error": f"apply failed: {e}"}
    return {"ok": True, "character": applied.get("character") or name,
            "expires_at": applied.get("expires_at", ""),
            "held_for_assets": bool(applied.get("held_for_assets"))}


# ---------------------------------------------------------------------------
# The three-stage pipeline
# ---------------------------------------------------------------------------

def _make_llm(model: str, provider: str, max_tokens: Optional[int]):
    """One LLM handle for one stage. Same routing as the World-Dev chat."""
    from app.core.llm_router import create_llm_instance
    instance = create_llm_instance(task="chat", model=model,
                                   provider_name=provider,
                                   max_tokens=max_tokens)
    if not instance:
        return None, None
    llm = instance.create_llm() if hasattr(instance, "create_llm") else instance
    return llm, instance


async def _collect(llm, system_prompt: str, user_prompt: str,
                   max_lines: int = 400) -> str:
    """Stream one completion into a string, with a runaway guard.

    Same guard as the world-dev validator: a looping model repeats one line
    forever, which would otherwise hold the SSE stream open indefinitely.
    """
    messages = [{"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}]
    full = ""
    async for chunk in llm.astream(messages):
        content = getattr(chunk, "content", None)
        if not content:
            continue
        full += content
        if full.count("\n") > max_lines:
            logger.info("npc pipeline: cancelling stream — output too long")
            break
    return full


async def generate_npc(briefing: str, location_id: str, room_id: str = "",
                       ttl_hours: Optional[float] = None,
                       model: str = "", provider: str = "",
                       validator_model: str = "", validator_provider: str = "",
                       max_tokens: Optional[int] = None,
                       created_by: str = "") -> AsyncGenerator[Dict[str, Any], None]:
    """Run generate → validate → repair → apply, yielding one dict per step.

    Yielded frames (the route turns each into one SSE ``data:`` line):
      ``{"stage": "generate"|"validate"|"repair"|"apply", "status": ...}``
      plus stage-specific keys (``gaps``, ``character_data``, ``applied``).
    A frame with ``"error"`` ends the run.
    """
    from app.core.prompt_templates import render_task
    from app.core.layout_prompt import extract_json_block

    if not briefing.strip():
        yield {"stage": "generate", "error": "briefing required"}
        return
    if not model:
        yield {"stage": "generate", "error": "model required"}
        return

    schema_text = build_npc_schema_text(location_id, room_id)

    # --- 1) generate -------------------------------------------------------
    yield {"stage": "generate", "status": "running"}
    llm, instance = _make_llm(model, provider, max_tokens)
    if not llm:
        yield {"stage": "generate",
               "error": f"no LLM for {provider or '?'}/{model}"}
        return
    # Queue bookkeeping happens HERE and not in the route, because this is
    # where the provider instance exists: registering without it would pause
    # whichever channel happens to come first instead of the one this run
    # actually occupies.
    # Bookkeeping only, so a failure here must not abort the run: a world with
    # no provider channel configured raises out of the registration, and the
    # honest error for that is whatever the LLM call itself reports, not an
    # opaque "No channel available for chat registration".
    from app.core.llm_queue import get_llm_queue
    queue = get_llm_queue()
    task_id = ""
    try:
        task_id = await queue.register_chat_active_async(
            "NpcGenerator", llm_instance=instance, task_type="npc_generate",
            label="Temporary NPC")
    except Exception as e:  # noqa: BLE001
        logger.warning("NPC run not registered with the LLM queue: %s", e)
    try:
        async for frame in _run_pipeline(
                llm, schema_text, briefing, location_id, room_id, ttl_hours,
                validator_model or model, validator_provider or provider,
                created_by, render_task, extract_json_block):
            yield frame
    finally:
        if task_id:
            queue.register_chat_done(task_id)


async def _run_pipeline(llm, schema_text, briefing, location_id, room_id,
                        ttl_hours, v_model, v_provider, created_by,
                        render_task, extract_json_block
                        ) -> AsyncGenerator[Dict[str, Any], None]:
    """The four stages themselves — split out so the queue registration in
    ``generate_npc`` gets a single try/finally around all of them."""
    system_prompt, user_prompt = await asyncio.to_thread(render_task,
        "npc_generate", schema_text=schema_text, briefing=briefing.strip())
    try:
        raw = await _collect(llm, system_prompt, user_prompt)
    except Exception as e:  # noqa: BLE001
        yield {"stage": "generate", "error": f"LLM error: {e}"}
        return
    data = extract_json_block(raw, NPC_FENCE)
    if not data:
        yield {"stage": "generate",
               "error": "no ```json:npc block in the answer"}
        return
    yield {"stage": "generate", "status": "done", "character_data": data}

    # --- 2) validate -------------------------------------------------------
    # Local field check first (free), then the LLM validator against the very
    # schema the generator saw. Both feed ONE gap list into the repair turn.
    yield {"stage": "validate", "status": "running"}
    gaps = validate_npc_fields(data)
    name = str(data.get("character_name") or "").strip()
    if name and name_is_taken(name):
        gaps.append(f"character_name — '{name}' already exists in this world, "
                    "pick a different in-world name")
    if v_model:
        v_llm, v_instance = _make_llm(v_model, v_provider, 1024)
        if v_llm:
            v_task_id = ""
            if (
                v_instance is not None
                and getattr(v_instance, "provider_name", "")
                and getattr(v_instance, "provider_name", "") != getattr(llm, "provider_name", "")
            ):
                try:
                    from app.core.llm_queue import get_llm_queue
                    v_task_id = await get_llm_queue().register_chat_active_async(
                        "NpcValidator", llm_instance=v_instance,
                        task_type="world_dev_validate", label="NPC Validator")
                except Exception:
                    v_task_id = ""
            try:
                v_system, v_user = await asyncio.to_thread(render_task,
                    "world_dev_validate", schema_text=schema_text,
                    draft_json=json.dumps(data, ensure_ascii=False, indent=2))
                verdict = await _collect(v_llm, v_system, v_user, max_lines=80)
                for line in verdict.splitlines():
                    line = line.strip()
                    if not line or line.upper() == "OK" or not line.startswith("-"):
                        continue
                    if line not in gaps:
                        gaps.append(line.lstrip("- ").strip())
            except Exception as e:  # noqa: BLE001
                logger.warning("NPC validator failed, continuing: %s", e)
            finally:
                if v_task_id:
                    from app.core.llm_queue import get_llm_queue
                    get_llm_queue().register_chat_done(v_task_id)
    gaps = gaps[:MAX_GAP_LINES]
    yield {"stage": "validate", "status": "done", "gaps": gaps}

    # --- 3) repair ---------------------------------------------------------
    if gaps:
        yield {"stage": "repair", "status": "running"}
        r_system, r_user = await asyncio.to_thread(render_task,
            "npc_repair", schema_text=schema_text,
            draft_json=json.dumps(data, ensure_ascii=False, indent=2),
            gaps="\n".join(f"- {g}" for g in gaps))
        try:
            raw2 = await _collect(llm, r_system, r_user)
            repaired = extract_json_block(raw2, NPC_FENCE)
        except Exception as e:  # noqa: BLE001
            logger.warning("NPC repair turn failed, keeping the draft: %s", e)
            repaired = None
        if repaired:
            data = repaired
            yield {"stage": "repair", "status": "done", "character_data": data}
        else:
            # A failed repair is not fatal — the draft may still be usable.
            yield {"stage": "repair", "status": "skipped"}
    else:
        yield {"stage": "repair", "status": "skipped"}

    # --- 4) apply ----------------------------------------------------------
    yield {"stage": "apply", "status": "running"}
    blocking = validate_npc_fields(data)
    if blocking:
        yield {"stage": "apply", "error": "still incomplete after repair",
               "gaps": blocking}
        return
    name = str(data.get("character_name") or "").strip()
    if name_is_taken(name):
        yield {"stage": "apply",
               "error": f"a character named '{name}' already exists"}
        return
    try:
        applied = await asyncio.to_thread(
            apply_npc, data, location_id, room_id, briefing, ttl_hours,
            created_by)
    except Exception as e:  # noqa: BLE001
        logger.error("NPC apply failed: %s", e)
        yield {"stage": "apply", "error": f"apply failed: {e}"}
        return
    yield {"stage": "apply", "status": "done", "applied": applied}
