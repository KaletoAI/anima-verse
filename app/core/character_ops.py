"""Character-domain operations behind app/routes/characters.py.

Logic moved 1:1 out of the route handlers (code-review section 5a); the
routes remain thin HTTP adapters (auth, request parsing, response types).
HTTPExceptions that were embedded mid-logic moved along unchanged.
"""
from app.imagegen.selection import is_generator_backend

from fastapi import HTTPException
from typing import Any, Dict, List, Optional
from app.core.log import get_logger

logger = get_logger("characters")

from app.core.timeutils import parse_iso, utc_now

# File-default whitelist (single source of truth for the soul editor UI)
from app.core.soul_sections import (
    EDITABLE_SECTIONS as _SOUL_EDITABLE,
    LOCKED_SECTIONS as _SOUL_LOCKED,
    SECTION_FILE_MAP as _SOUL_FILE_MAP,
    EDITABLE_MARKER as _SOUL_EDITABLE_MARKER)

DEFAULT_NEW_CHARACTER_SKILLS = (
    # Skill IDs from app/skills/skill_manager.py:SKILL_REGISTRY — the
    # UNMIGRATED built-ins only. Migrated skill packages declare
    # `default_enabled: true` in their plugin.yaml instead; the combined
    # list comes from default_new_character_skills().
    # Defaults for newly created characters -- the list matches the ticks in
    # the Skills tab for a "freshly born" character (everything essential on,
    # special/niche skills like OutfitCreation, VideoGenerator, Retrospect,
    # MarkdownWriter, KnowledgeExtract stay off because they cost tokens/setup
    # and not every NPC needs them).
    "outfit_change",
)


def default_new_character_skills() -> tuple:
    """Skill IDs enabled by default for newly created characters:
    the built-in list plus package-declared defaults (default_enabled)."""
    try:
        from app.plugins.registry import default_enabled_skill_ids
        extra = tuple(sid for sid in default_enabled_skill_ids()
                      if sid not in DEFAULT_NEW_CHARACTER_SKILLS)
    except Exception:
        extra = ()
    return DEFAULT_NEW_CHARACTER_SKILLS + extra


def seed_default_skills(character_name: str) -> None:
    """Write the default skill set for a NEW character.

    Without these files the ALWAYS_LOAD filter logic
    (skill_manager._get_agent_skills) turns every always-load skill off, so
    the fresh character would lack its usual repertoire."""
    from app.models.character import save_character_skill_config
    for sid in default_new_character_skills():
        try:
            save_character_skill_config(character_name, sid, {"enabled": True})
        except Exception as e:
            logger.warning("skill default '%s' not set for %s: %s",
                           sid, character_name, e)


# === Pure helpers ===

def resolve_face_prompt(profile: dict, character_name: str, tmpl, *,
                         apply_modifiers: bool = True) -> str:
    """Profile-image prompt = face prompt (face_appearance), tokens resolved
    (target_key 'character_appearance' — this resolves both appearance fields).
    Falls back to the body appearance when face_appearance is empty.

    Face-relevant body-slot fragments (``face: true`` in the species
    manifest — hair/eyes/skin) are appended: after the body-slot migration
    those attributes live in slots, not in the text anymore.

    ``apply_modifiers=False`` leaves out the active states' image modifiers —
    for renders made in the neutral state (expression images)."""
    from app.models.character import get_character_appearance
    from app.models.character_template import resolve_profile_tokens
    face = ((profile or {}).get("face_appearance") or "").strip()
    if face and "{" in face:
        face = resolve_profile_tokens(face, profile, template=tmpl,
                                      target_key="character_appearance")
    if not face:
        face = (get_character_appearance(character_name) or "").strip()
    try:
        from app.core.body_slots import appearance_suffix
        suffix = appearance_suffix(character_name, face_only=True,
                                   profile=profile)
    except Exception:
        suffix = ""
    if suffix:
        face = f"{face}, {suffix}" if face else suffix
    if apply_modifiers:
        try:
            from app.core.prompt_filters import apply_image_modifiers
            face = apply_image_modifiers(character_name, face)
        except Exception:
            pass
    return face.strip()


def _soul_field_keys(template_id: str) -> set:
    """Set of profile keys whose content comes from an MD file (source_file)."""
    if not template_id:
        return set()
    try:
        from app.models.character_template import get_template
        tmpl = get_template(template_id)
    except Exception:
        return set()
    if not tmpl:
        return set()
    keys = set()
    for section in tmpl.get("sections", []):
        for field in section.get("fields", []):
            if field.get("source_file") and field.get("key"):
                keys.add(field["key"])
    return keys


# ---------------------------------------------------------------------------
# Memory modal v2 — tab-specific logic cores
# Plan: development_instructions/plan-memory-window-redesign.md
# ---------------------------------------------------------------------------

def _score_memory_no_mutate(entry: Dict[str, Any], current_message: str = "") -> float:
    """retrieve_relevant_memories without side effects (no access_count bump).

    Mirrors the score formula from app/models/memory.py:retrieve_relevant_memories
    for the read-only display in the "Today" tab.

    Stamps are SYSTEM time and aware (``utc_now_iso()``); they must be read with
    ``parse_iso`` and compared against ``utc_now()``. A naive comparison raised a
    TypeError inside the try below, so ``age_days`` silently fell back to 30.0
    and the recency boost was permanently off.
    """
    from app.models.memory import _compute_decay, _keyword_overlap, _recency_boost

    decay = _compute_decay(entry)
    importance = entry.get("importance", 3)
    search_text = entry.get("content", "") + " " + " ".join(entry.get("tags", []))
    relevance = _keyword_overlap(search_text, current_message) if current_message else 0.0
    type_bonus = 0.0
    mtype = entry.get("memory_type")
    if mtype == "episodic":
        type_bonus = 0.1
    try:
        ts = parse_iso(entry.get("timestamp", ""))
        age_days = max(0, (utc_now() - ts).total_seconds() / 86400)
    except (ValueError, TypeError):
        age_days = 30.0
    recency = _recency_boost(age_days)
    return importance * decay * recency * (1.0 + relevance * 2.0 + type_bonus)


def _bucket_state_lane(events: List[Dict[str, Any]],
                       max_unbucketed: int = 50) -> Dict[str, Any]:
    """Hybrid compaction: above `max_unbucketed` events, group per hour.

    Expects events sorted (oldest first). Returns
    {bucketed: bool, points: [{ts, value, count?}], buckets?: [{hour, dominant, items}]}.
    """
    if len(events) <= max_unbucketed:
        return {"bucketed": False, "points": events}
    # Hour bucketing: per hour slot the dominant value (most frequent)
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for ev in events:
        ts = ev.get("ts") or ev.get("timestamp") or ""
        hour = ts[:13]  # 'YYYY-MM-DDTHH'
        buckets.setdefault(hour, []).append(ev)
    out_points = []
    out_buckets = []
    for hour in sorted(buckets.keys()):
        items = buckets[hour]
        # dominant = most frequent value
        from collections import Counter
        cnt = Counter(it.get("value", "") for it in items)
        dominant, _ = cnt.most_common(1)[0]
        # Representative ts = last event in this hour
        out_points.append({
            "ts": items[-1].get("ts") or items[-1].get("timestamp"),
            "value": dominant,
            "count": len(items),
        })
        out_buckets.append({
            "hour": hour,
            "dominant": dominant,
            "items": items,
        })
    return {"bucketed": True, "points": out_points, "buckets": out_buckets}


def build_memory_today(character_name: str) -> Dict[str, Any]:
    """Tab "Today": status, 24h lanes, top-K currently relevant memories.

    Read-only — no access_count bump on display.
    """
    from datetime import datetime, timedelta
    from app.core.db import get_connection
    from app.models.memory import load_memories, load_mood_history
    from app.models.character import get_character_profile, get_known_locations
    from app.models.world import (get_location_name, resolve_location,
                                   get_room_by_id, _load_world_data)

    profile = get_character_profile(character_name)
    now = utc_now()
    cutoff = (now - timedelta(hours=24)).isoformat()

    conn = get_connection()
    import json as _json

    # Activity durations (lane band caps) no longer exist — the activity
    # library was removed, poses have no fixed duration.
    activity_durations: Dict[str, Optional[int]] = {}

    # --- 24h state history (all types) — for the lanes ---
    rows = conn.execute(
        "SELECT ts, state_json FROM state_history "
        "WHERE character_name=? AND ts>=? ORDER BY ts ASC",
        (character_name, cutoff),
    ).fetchall()
    activity_lane: List[Dict[str, Any]] = []
    location_lane: List[Dict[str, Any]] = []
    effects_lane: List[Dict[str, Any]] = []
    last_warning: Optional[Dict[str, Any]] = None
    for ts, state_json in rows:
        try:
            s = _json.loads(state_json or "{}")
        except Exception:
            continue
        t = s.get("type", "")
        v = s.get("value", "")
        ev = {"ts": s.get("timestamp", ts), "value": v}
        if t == "activity":
            ev["duration_min"] = activity_durations.get(v)
            activity_lane.append(ev)
        elif t == "location":
            # Resolve location ids into readable names — for the UI display.
            ev["value"] = get_location_name(v) or v
            location_lane.append(ev)
        elif t == "effects":
            effects_lane.append(ev)
        elif t in ("access_denied", "forced_action"):
            last_warning = {"type": t, "value": v, "ts": ev["ts"]}

    # --- 24h mood history ---
    full_mood = load_mood_history(character_name)
    mood_lane = [m for m in full_mood if m.get("timestamp", "") >= cutoff]

    # --- "Since" timestamps of the current state ---
    def _last_change_ts(lane: List[Dict[str, Any]], current: str) -> Optional[str]:
        # Last change TO the current value (scan from oldest to newest).
        last_ts = None
        prev = None
        for ev in lane:
            if ev.get("value") != prev and ev.get("value") == current:
                last_ts = ev.get("ts")
            prev = ev.get("value")
        return last_ts

    current_activity = profile.get("pose_flavor") or profile.get("pose_key") or ""
    current_location_id = profile.get("current_location") or ""
    current_room_id = profile.get("current_room") or ""
    current_mood = profile.get("current_feeling") or profile.get("current_mood") or ""

    # Resolve names (location/room are often UUIDs in the DB)
    location_name = get_location_name(current_location_id) if current_location_id else ""
    room_name = ""
    if current_location_id and current_room_id:
        loc = resolve_location(current_location_id)
        if loc:
            room = get_room_by_id(loc, current_room_id)
            if room:
                room_name = room.get("name", "")

    # "Since" fallback: when the 24h lane is empty, oldest matching state_history entry
    def _since_fallback(state_type: str, current_value: str) -> Optional[str]:
        if not current_value:
            return None
        row = conn.execute(
            "SELECT ts FROM state_history WHERE character_name=? "
            "AND json_extract(state_json,'$.type')=? "
            "AND json_extract(state_json,'$.value')=? "
            "ORDER BY ts DESC LIMIT 1",
            (character_name, state_type, current_value),
        ).fetchone()
        return row[0] if row else None

    # --- Top-K active memories (score-based, without mutation) ---
    all_mem = load_memories(character_name)
    visible = [m for m in all_mem if "completed" not in (m.get("tags") or [])]
    scored = [(_score_memory_no_mutate(m), m) for m in visible]
    scored.sort(key=lambda x: x[0], reverse=True)
    top = []
    for score, m in scored[:12]:
        top.append({
            "id": m.get("id"),
            "memory_type": m.get("memory_type", "semantic"),
            "ts": m.get("timestamp", ""),
            "content": m.get("content", ""),
            "importance": m.get("importance", 3),
            "decay_factor": round(m.get("decay_factor", 1.0), 3),
            "related_character": m.get("related_character", ""),
            "score": round(score, 3),
            "tags": m.get("tags", []),
        })

    # known_locations now live in their own tab via /memory/locations.

    since_activity = (_last_change_ts(activity_lane, current_activity)
                      or _since_fallback("activity", current_activity))
    # The location lane is post name resolution — compare directly against
    # the raw DB instead of against the resolved lane.
    since_location = _since_fallback("location", current_location_id)
    since_mood = (mood_lane[-1].get("timestamp") if mood_lane
                  else (full_mood[-1].get("timestamp") if full_mood else None))

    # --- Stats (status_effects) — generic from the template, hardcode nothing.
    # Order + labels from the template fields with store=status_effects;
    # additional keys not defined in the template are appended at the end.
    stat_items: List[Dict[str, Any]] = []
    try:
        from app.models.character_template import is_feature_enabled, get_template
        if is_feature_enabled(character_name, "status_effects_enabled"):
            cur_stats = profile.get("status_effects", {}) or {}
            tmpl = get_template(profile.get("template", "")) if profile.get("template") else None
            seen: set = set()
            if tmpl:
                for section in tmpl.get("sections", []):
                    for fld in section.get("fields", []):
                        if fld.get("store") != "status_effects":
                            continue
                        k = fld.get("key")
                        if not k or k not in cur_stats:
                            continue
                        stat_items.append({"key": k, "label": fld.get("label") or k,
                                           "value": cur_stats.get(k)})
                        seen.add(k)
            for k, v in cur_stats.items():
                if k not in seen:
                    stat_items.append({"key": k, "label": k, "value": v})
    except Exception:
        pass

    return {
        "character": character_name,
        "now": now.isoformat(),
        "stats": stat_items,
        "status": {
            "location": location_name or current_location_id,
            "location_id": current_location_id,
            "room": room_name,
            "room_id": current_room_id,
            "activity": current_activity,
            "mood": current_mood,
            "since": {
                "activity": since_activity,
                "location": since_location,
                "mood": since_mood,
            },
            "last_warning": last_warning,
        },
        "lanes_24h": {
            "activity": _bucket_state_lane(activity_lane),
            "location": _bucket_state_lane(location_lane),
            "mood": _bucket_state_lane(
                [{"ts": m.get("timestamp"), "value": m.get("mood")} for m in mood_lane]
            ),
            "effects": _bucket_state_lane(effects_lane),
        },
        "active_memories": top,
    }


def game_label(game_ts: Any, lang: str = "en") -> str:
    """Ready-made world-calendar label for a persisted GAME stamp.

    ``""`` for an empty stamp (rows written before the column existed) and
    for anything that is not a canonical ``Y0002-D109T14:00:00`` string. The
    SERVER renders the label — clients never parse a game stamp themselves,
    and the clock part already carries the configured display format.
    """
    from app.core.game_time import GameTime
    try:
        return GameTime.parse(game_ts).display_label(lang)
    except (ValueError, TypeError):
        return ""


def build_debug_activity(character_name: str, *, include_rule_details: bool = False) -> Dict[str, Any]:
    """Game-Admin debug: why is a (non-avatar) character behaving this way?

    Aggregates read-only: current feeling + source, most recent mood/state/
    thought activity and active block/force rules into a "why" reasoning. No
    avatar binding — the name comes from the path.
    """
    from app.core.db import get_connection
    from app.models.memory import load_mood_history
    from app.models.character import (get_character_profile,
                                      get_character_current_feeling, get_state_flags)
    import json as _json
    from app.core.stat_influence import project_stat_metadata

    profile = get_character_profile(character_name) or {}
    feeling = (get_character_current_feeling(character_name) or "").strip()
    status_effects = profile.get("status_effects", {}) or {}
    try:
        flags = get_state_flags(character_name)
    except Exception:
        flags = {}

    # Last thought time + this character's most recent (global) thought turns.
    last_thought_at = ""
    try:
        from app.core.agent_inbox import get_last_thought_at
        last_thought_at = get_last_thought_at(character_name) or ""
    except Exception:
        pass
    thoughts_recent: List[Dict[str, Any]] = []
    try:
        from app.core.agent_loop import get_agent_loop
        recent = (get_agent_loop().status() or {}).get("recent", []) or []
        # The ring-buffer entries are keyed agent/started_at/outcome
        # (agent_loop._record_turn) — not name/ts/action.
        thoughts_recent = [
            {"ts": r.get("started_at", ""),
             # Both clocks side by side: `ts` is SYSTEM time, `game_ts` the
             # canonical world stamp, `game_label` its rendered form.
             "game_ts": r.get("game_ts", ""),
             "game_label": game_label(r.get("game_ts", "")),
             "action": (r.get("outcome", "")
                        + (f" — {r['preview']}" if r.get("preview") else ""))}
            for r in recent if r.get("agent") == character_name
        ][-12:]
    except Exception:
        pass

    # Mood history (most recent first).
    mood_all = load_mood_history(character_name) or []
    mood_recent = list(reversed(mood_all))[:8]
    latest_mood = mood_recent[0] if mood_recent else None

    # Read the state history directly (no public reader) — most recent first.
    state_recent: List[Dict[str, Any]] = []
    last_warning: Optional[Dict[str, Any]] = None

    # id→name for location/room entries (otherwise the UI shows raw hex ids).
    def _resolve_state_value(stype: str, value: str) -> str:
        if not value:
            return value
        try:
            from app.models.world import get_location_name, list_locations, get_location_rooms
            if stype == "location":
                return get_location_name(value) or value
            if stype == "room":
                for _loc in list_locations():
                    for _rm in get_location_rooms(_loc):
                        if _rm.get("id") == value:
                            return _rm.get("name") or value
        except Exception:
            pass
        return value

    try:
        conn = get_connection()
        rows = conn.execute(
            "SELECT ts, state_json FROM state_history WHERE character_name=? "
            "ORDER BY ts DESC LIMIT 25", (character_name,),
        ).fetchall()
        for ts, state_json in rows:
            try:
                s = _json.loads(state_json or "{}")
            except Exception:
                continue
            _stype = s.get("type", "")
            ev = {"ts": s.get("timestamp", ts), "type": _stype,
                  "value": _resolve_state_value(_stype, s.get("value", "")),
                  "metadata": project_stat_metadata(
                      s.get("metadata", {}), include_rule_details=include_rule_details)}
            state_recent.append(ev)
            if last_warning is None and ev["type"] in ("access_denied", "forced_action"):
                last_warning = ev
    except Exception:
        pass

    # Active block rules for this character (character empty/"all" = applies
    # to everyone) + the active force rule.
    block_rules: List[Dict[str, Any]] = []
    force_rule: Optional[Dict[str, Any]] = None
    try:
        from app.models.rules import load_rules, check_force_rules, rule_action
        from app.core.activity_engine import evaluate_condition
        for r in (load_rules() or []):
            if (r.get("type") or "") != "block":
                continue
            who = (r.get("character") or "").strip().lower()
            if who and who not in ("all", "*", "any", character_name.lower()):
                continue
            target = r.get("target", {}) or {}
            cond = (r.get("condition") or "").strip()
            # Evaluate the condition against the character + the TARGET of the
            # rule so the Mind panel shows whether the rule applies NOW. Block
            # semantics (see rules.check_access): condition true → blocked; a
            # rule WITHOUT a condition does not block in the location/room scope.
            t_loc, t_room = "", ""
            if isinstance(target, dict):
                t_loc = (target.get("location_id") or target.get("location") or "").strip()
                _rooms = target.get("room_ids") or target.get("rooms") or []
                if isinstance(_rooms, list) and _rooms:
                    t_room = _rooms[0]
            cond_met = False
            if cond:
                try:
                    cond_met, _ = evaluate_condition(cond, character_name, t_loc, t_room)
                except Exception:
                    cond_met = False
            block_rules.append({
                "id": r.get("id", ""), "name": r.get("name", ""),
                "action": rule_action(r), "target": target,
                "message": r.get("message", ""), "event_id": r.get("event_id", ""),
                "condition": cond,
                "condition_met": bool(cond_met),
                "blocking": bool(cond and cond_met),
            })
        force_rule = check_force_rules(character_name)
    except Exception:
        pass

    # "Why" — human-readable reasoning building blocks, most important first.
    reasons: List[str] = []
    if feeling:
        if latest_mood and (latest_mood.get("source") or "").strip():
            reasons.append(f"Feeling “{feeling}” (last set via {latest_mood['source']})")
        else:
            reasons.append(f"Feeling “{feeling}”")
    if force_rule:
        reasons.append(
            f"Forced by rule “{force_rule.get('rule_name', force_rule.get('rule_id',''))}”"
            + (f" → {force_rule.get('go_to')}" if force_rule.get("go_to") else ""))
    for br in block_rules:
        if (br.get("action") or "") == "leave":
            reasons.append(f"Must leave (rule “{br.get('name') or br.get('id')}”)"
                           + (f": {br['message']}" if br.get("message") else ""))
    if last_warning:
        kind = "Blocked" if last_warning["type"] == "access_denied" else "Forced action"
        reasons.append(f"{kind}: {last_warning.get('value','')}".strip())
    # Report conspicuous stat extremes generically (no hardcoded stat names).
    for k, v in status_effects.items():
        try:
            iv = int(v)
        except (TypeError, ValueError):
            continue
        if iv <= 20:
            reasons.append(f"Low {k}: {iv}")
        elif iv >= 80:
            reasons.append(f"High {k}: {iv}")

    # Active prompt_filter effects (exactly the effects_block modifiers that go
    # into the system prompt) + the raw active_conditions (with cooldown), so
    # Mind stays consistent with the prompt.
    active_effects: List[str] = []
    try:
        from app.core.prompt_filters import active_modifiers
        active_effects = active_modifiers(character_name, profile.get("current_location") or "")
    except Exception as _ae:
        logger.debug("active_modifiers fuer %s fehlgeschlagen: %s", character_name, _ae)
    condition_details = {c["name"].lower(): c for c in
                         build_active_conditions(character_name)["conditions"]}
    active_conditions = [dict(c, boosts=condition_details.get(
        (c.get("name") or "").lower(), {}).get("boosts", []))
        for c in (profile.get("active_conditions", []) or [])]

    return {
        "character": character_name,
        "current_feeling": feeling,
        "state_flags": flags,
        "status_effects": status_effects,
        "active_effects": active_effects,
        "active_conditions": active_conditions,
        "last_thought_at": last_thought_at,
        "last_warning": last_warning,
        "reasons": reasons,
        "mood_recent": mood_recent,
        "state_recent": state_recent[:20],
        "thoughts_recent": list(reversed(thoughts_recent)),
        "block_rules": block_rules,
        "force_rule": force_rule,
    }


def build_memory_locations(character_name: str) -> Dict[str, Any]:
    """Tab "Known places": map with all world locations + known/current/visit counts.

    Delivers both all world locations (for layout context) and the subset
    the character knows according to `known_locations`. The frontend decides
    whether it shows only the known ones or everything.
    """
    from app.models.character import get_character_profile, get_known_locations
    from app.models.world import list_locations
    from app.core.db import get_connection

    profile = get_character_profile(character_name)
    current_id = profile.get("current_location") or ""
    known_ids = get_known_locations(character_name)
    known_set = set(known_ids)

    # Visit counts from state_history (ring buffer ~200 entries)
    conn = get_connection()
    visits: Dict[str, Dict[str, Any]] = {}
    for loc_id, n, last_ts in conn.execute(
        "SELECT json_extract(state_json,'$.value') AS loc_id, COUNT(*) AS n, "
        "MAX(ts) AS last_ts FROM state_history WHERE character_name=? "
        "AND json_extract(state_json,'$.type')='location' GROUP BY loc_id",
        (character_name,),
    ).fetchall():
        if loc_id:
            visits[loc_id] = {"count": n, "last": last_ts}

    items: List[Dict[str, Any]] = []
    for loc in list_locations() or []:
        lid = loc.get("id", "")
        if not lid:
            continue
        is_known = lid in known_set
        v = visits.get(lid, {})
        items.append({
            "id": lid,
            "name": loc.get("name", ""),
            "pos_x": loc.get("pos_x"),
            "pos_z": loc.get("pos_z"),
            "danger_level": loc.get("danger_level"),
            "is_known": is_known,
            "is_current": (lid == current_id),
            "visit_count": v.get("count", 0),
            "last_visit": v.get("last"),
        })
    return {
        "character": character_name,
        "current_location_id": current_id,
        "items": items,
    }


def build_memory_list(character_name: str,
                      limit: int = 50,
                      offset: int = 0,
                      tier: str = "",
                      min_importance: int = 0,
                      q: str = "",
                      related: str = "",
                      source: str = "",
                      sort: str = "recent",
                      include_completed: bool = False) -> Dict[str, Any]:
    """Tab "Memories": filtered, paginated memory list + facets.

    Sort: 'recent' (default) | 'importance' | 'access' | 'score'
    """
    from app.models.memory import load_memories
    from collections import Counter

    all_mem = load_memories(character_name)
    total_unfiltered = len(all_mem)

    # --- Facets from the unfiltered stock (for toolbar counts) ---
    tier_counts = Counter(m.get("memory_type", "semantic") for m in all_mem)
    src_counts: Counter = Counter()
    rel_counts: Counter = Counter()
    for m in all_mem:
        # Source: derived from meta — the agent loop writes 'thought'/'intent',
        # the extraction path leaves it empty.
        src = "thought" if "thought" in (m.get("tags") or []) else (
            "intent" if "intent" in (m.get("tags") or []) else "extraction"
        )
        # If stored explicitly (newer code): use meta.source
        # via load_memories it sits flat in the entry dict
        if m.get("source"):
            src = m["source"]
        src_counts[src] += 1
        rc = (m.get("related_character") or "").strip()
        if rc:
            rel_counts[rc] += 1

    # --- Filter ---
    items = all_mem
    if not include_completed:
        items = [m for m in items if "completed" not in (m.get("tags") or [])]
    if tier:
        items = [m for m in items if m.get("memory_type") == tier]
    if min_importance > 0:
        items = [m for m in items if m.get("importance", 3) >= min_importance]
    if related:
        items = [m for m in items if (m.get("related_character") or "") == related]
    if source:
        def _src(m):
            if m.get("source"): return m["source"]
            tags = m.get("tags") or []
            if "thought" in tags: return "thought"
            if "intent" in tags: return "intent"
            return "extraction"
        items = [m for m in items if _src(m) == source]
    if q:
        ql = q.lower()
        items = [m for m in items
                 if ql in (m.get("content") or "").lower()
                 or any(ql in (t or "").lower() for t in (m.get("tags") or []))]

    total = len(items)

    # --- Sort ---
    if sort == "importance":
        items.sort(key=lambda m: (m.get("importance", 3), m.get("timestamp", "")), reverse=True)
    elif sort == "access":
        items.sort(key=lambda m: (m.get("access_count", 0), m.get("timestamp", "")), reverse=True)
    elif sort == "score":
        scored = [(_score_memory_no_mutate(m), m) for m in items]
        scored.sort(key=lambda x: x[0], reverse=True)
        items = [m for _, m in scored]
    else:  # recent
        items.sort(key=lambda m: m.get("timestamp", ""), reverse=True)

    # --- Paginate ---
    page = items[offset:offset + max(1, min(200, limit))]

    return {
        "character": character_name,
        "total": total,
        "total_unfiltered": total_unfiltered,
        "limit": limit,
        "offset": offset,
        "items": page,
        "facets": {
            "tiers": dict(tier_counts),
            "sources": dict(src_counts),
            "related_characters": [
                {"name": n, "count": c}
                for n, c in rel_counts.most_common()
            ],
        },
    }


def build_memory_relationships(character_name: str,
                               history_limit: int = 10,
                               lang: str = "en") -> Dict[str, Any]:
    """Tab "Relationships": sentiment, strength, tension + last N events.

    `memories_count` = how many memories have this partner set as
    related_character — a click in the frontend filters tab 2.

    "Last met" is WORLD time: `last_interaction_game` is the canonical game
    stamp and `last_interaction_label` the label the server renders for it —
    the client never formats a game stamp itself. The system stamp is not in
    the payload; nothing here sorts or filters by it.
    """
    from app.models.relationship import (get_character_relationships,
                                         own_sentiment, visible_to)
    from app.models.memory import load_memories
    from collections import Counter

    rels = get_character_relationships(character_name)
    mem = load_memories(character_name)
    rel_count_by_partner: Counter = Counter(
        (m.get("related_character") or "").strip()
        for m in mem if (m.get("related_character") or "").strip()
    )

    # Ghost filter: relationships whose partner no longer exists in the
    # world (character deleted) stay in the DB but must not show in the
    # Mind panel. A DORMANT partner exists (a linked family member that
    # stands nowhere right now) and stays listed.
    try:
        from app.models.character import list_existing_characters
        existing = set(list_existing_characters())
    except Exception:
        existing = set()

    items = []
    for r in rels:
        # Partner = the other side. _row_to_rel fills character_a/b with
        # from_char/to_char (DB order); we want the non-self name.
        a = r.get("character_a") or ""
        b = r.get("character_b") or ""
        partner = b if a == character_name else a
        if existing and partner not in existing:
            continue
        # A leader row that only carries another mind's side: never met.
        if not visible_to(r, character_name):
            continue
        # The own feeling — a linked body's comes from its mind (ruling R1);
        # the partner's feeling is the stored other direction of this row.
        self_sent = own_sentiment(character_name, partner, rel=r)
        other_sent = (r.get("sentiment_b_to_a", 0.0) if a == character_name
                      else r.get("sentiment_a_to_b", 0.0))
        history = r.get("history") or []
        # Most recent N events
        recent = history[-history_limit:][::-1] if history else []
        items.append({
            "partner": partner,
            "type": r.get("type", "neutral"),
            "strength": r.get("strength", 10),
            "sentiment_self_to_other": round(self_sent, 3),
            "sentiment_other_to_self": round(other_sent, 3),
            "romantic_tension": round(r.get("romantic_tension", 0.0), 3),
            "interaction_count": r.get("interaction_count", 0),
            "last_interaction_game": r.get("last_interaction_game", ""),
            "last_interaction_label": game_label(
                r.get("last_interaction_game", ""), lang),
            "memories_count": rel_count_by_partner.get(partner, 0),
            "history_recent": recent,
        })
    # Sort: most interactions first
    items.sort(key=lambda x: x["interaction_count"], reverse=True)
    return {"character": character_name, "items": items}


# ---------------------------------------------------------------------------
# Form of address per pair (world authoring — admin only)
# ---------------------------------------------------------------------------

def _known_character_or_404(name: str) -> str:
    """Return *name* if it is an existing character, else raise 404.

    A DORMANT character (a linked family member standing nowhere) exists.
    """
    from app.models.character import list_existing_characters
    if name not in list_existing_characters():
        raise HTTPException(status_code=404,
                            detail=f"Character '{name}' not found")
    return name


def build_relationship_addresses(character_name: str) -> Dict[str, Any]:
    """Every known pair of *character_name* with both address directions.

    ``outgoing`` = how *character_name* addresses the other one, ``incoming``
    = how the other one addresses *character_name*. Pairs whose other side no
    longer exists in the world are skipped (the rows stay in the DB and come
    back with a re-import, exactly like the Mind panel does it).

    A linked body lists its own (body) rows, but its outgoing address is its
    mind's — read from and written to the leader row; ``outgoing_from`` names
    that leader ("" otherwise). ``family`` lists the members of the
    character's family (leader first): they never get a pair with each other.
    """
    from app.core.linked_characters import family_of, leader_of
    from app.models.character import list_existing_characters
    from app.models.relationship import (get_address, get_character_relationships,
                                         visible_to)

    _known_character_or_404(character_name)
    existing = set(list_existing_characters())
    family = family_of(character_name)
    outgoing_from = leader_of(character_name) or ""
    items: List[Dict[str, Any]] = []
    for r in get_character_relationships(character_name):
        a = r.get("character_a") or ""
        b = r.get("character_b") or ""
        other = b if a.lower() == character_name.lower() else a
        if (not other or other == character_name or other not in existing
                or other in family or not visible_to(r, character_name)):
            continue
        items.append({
            "other": other,
            "outgoing": get_address(character_name, other),
            "outgoing_from": outgoing_from,
            "incoming": get_address(other, character_name),
            "type": r.get("type", "neutral"),
            "strength": r.get("strength", 10),
        })
    items.sort(key=lambda x: x["other"].lower())
    return {"character": character_name, "family": family, "items": items}


def set_relationship_address(character_name: str, other: str, *,
                             outgoing: Optional[str] = None,
                             incoming: Optional[str] = None) -> Dict[str, Any]:
    """Write one or both address directions of the pair (character, other).

    Creates the pair when it does not exist yet — that is how the admin panel
    adds a new one. ``None`` leaves a direction untouched, an empty string
    clears it.
    """
    from app.core.linked_characters import leader_of, mind_of
    from app.models.relationship import (AddressTextError, get_address,
                                         set_address)

    _known_character_or_404(character_name)
    _known_character_or_404(other)
    if other == character_name:
        raise HTTPException(status_code=400,
                            detail="a character has no form of address for itself")
    if mind_of(other) == mind_of(character_name):
        raise HTTPException(status_code=400,
                            detail="one mind in two bodies has no form of address "
                                   "for itself")
    if outgoing is None and incoming is None:
        raise HTTPException(status_code=400,
                            detail="outgoing or incoming is required")
    try:
        if outgoing is not None:
            set_address(character_name, other, outgoing)
        if incoming is not None:
            set_address(other, character_name, incoming)
    except AddressTextError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "success": True,
        "character": character_name,
        "other": other,
        "outgoing": get_address(character_name, other),
        "outgoing_from": leader_of(character_name) or "",
        "incoming": get_address(other, character_name),
    }


def _evolution_diff(prev: Dict[str, Any], curr: Dict[str, Any]) -> Dict[str, Any]:
    """Line-based diff (sentence-granular) over beliefs/lessons/goals.

    Splits each field at sentence boundaries (`. `, `! `, `? `) and returns
    per field {removed: [str,...], added: [str,...]}.
    """
    import re as _re

    def _split(text: str) -> List[str]:
        if not text: return []
        # Split at sentence boundaries, but keep non-empty pieces.
        parts = _re.split(r"(?<=[\.!?])\s+", text.strip())
        return [p.strip() for p in parts if p.strip()]

    out = {}
    for field in ("beliefs", "lessons", "goals"):
        a = set(_split(prev.get(field, "")))
        b = set(_split(curr.get(field, "")))
        out[field] = {
            "removed": sorted(list(a - b)),
            "added": sorted(list(b - a)),
        }
    return out


def _day_key_label(day_key: str, lang: str = "en") -> str:
    """Readable world date of a game day key ("" when it is not one)."""
    from app.core.game_time import GameTime
    try:
        return GameTime.parse(f"{day_key}T00:00:00").date_label(lang)
    except (ValueError, TypeError):
        return ""


def _week_key_label(week_key: str, lang: str = "en") -> str:
    """Readable label of a game week key ("" when it is not one)."""
    from app.core.memory_service import _week_start
    start = _week_start(week_key)
    return start.date_label(lang) if start is not None else ""


def build_memory_history(character_name: str,
                         kind: str = "daily",
                         limit: int = 60,
                         offset: int = 0,
                         lang: str = "en") -> Dict[str, Any]:
    """Tab "History": daily | weekly | monthly | history | diary | evolution.

    Default: `daily` (last 60 entries across all partners).

    Every date key here is a GAME calendar key (``Y0002-D109`` /
    ``Y0002-W016`` / ``Y0002-S01``); the server ships the readable ``label``
    alongside it so the client never has to know the world calendar.

    A linked body shows its MIND's stores like every other reader: the general
    day entries (partner ''), the rollups and the diary are its leader's, the
    per-partner day summaries and the conversation history its own.
    """
    from app.core.db import get_connection
    from app.core.linked_characters import mind_of
    import json as _json

    conn = get_connection()
    mind = mind_of(character_name)

    if kind == "daily":
        daily_where = ("kind='daily' AND ((character_name=? AND partner<>'') "
                       "OR (character_name=? AND partner=''))")
        rows = conn.execute(f"""
            SELECT date_key, partner, content
            FROM summaries
            WHERE {daily_where}
            ORDER BY date_key DESC, partner ASC
            LIMIT ? OFFSET ?
        """, (character_name, mind, limit, offset)).fetchall()
        items = [{"date": r[0], "label": _day_key_label(r[0], lang),
                  "partner": r[1] or "", "content": r[2]} for r in rows]
        total = conn.execute(
            f"SELECT COUNT(*) FROM summaries WHERE {daily_where}",
            (character_name, mind),
        ).fetchone()[0]
        return {"character": character_name, "kind": kind,
                "total": total, "limit": limit, "offset": offset, "items": items}

    if kind == "weekly":
        from app.core.memory_service import load_weekly_summaries
        weekly = load_weekly_summaries(character_name)
        items = [{"week": k, "label": _week_key_label(k, lang), "content": v}
                 for k, v in sorted(weekly.items(), reverse=True)]
        return {"character": character_name, "kind": kind, "items": items}

    if kind == "monthly":
        from app.core.memory_service import load_monthly_summaries
        monthly = load_monthly_summaries(character_name)
        from app.core.memory_service import season_label
        items = [{"month": k, "label": season_label(k, lang), "content": v}
                 for k, v in sorted(monthly.items(), reverse=True)]
        return {"character": character_name, "kind": kind, "items": items}

    if kind == "history":
        from app.utils.history_manager import get_cached_summary
        return {"character": character_name, "kind": kind,
                "content": get_cached_summary(character_name) or ""}

    if kind == "diary":
        rows = conn.execute("""
            SELECT id, ts, game_ts, content, tags
            FROM diary_entries
            WHERE character_name=?
            ORDER BY game_ts DESC, ts DESC
            LIMIT ? OFFSET ?
        """, (mind, limit, offset)).fetchall()
        items = []
        for r in rows:
            try: tags = _json.loads(r[4] or "[]")
            except Exception: tags = []
            day_key = (r[2] or "")[:10]
            items.append({"id": r[0], "ts": r[1], "game_ts": r[2] or "",
                          "date": day_key,
                          "label": _day_key_label(day_key, lang),
                          "content": r[3], "tags": tags})
        total = conn.execute(
            "SELECT COUNT(*) FROM diary_entries WHERE character_name=?",
            (mind,),
        ).fetchone()[0]
        return {"character": character_name, "kind": kind,
                "total": total, "limit": limit, "offset": offset, "items": items}

    if kind == "evolution":
        rows = conn.execute("""
            SELECT ts, new_value, reason
            FROM evolution_history
            WHERE character_name=? AND field='snapshot'
            ORDER BY ts ASC
        """, (character_name,)).fetchall()
        snaps = []
        for ts, new_value, reason in rows:
            try: payload = _json.loads(new_value or "{}")
            except Exception: payload = {}
            snaps.append({
                "ts": ts,
                "trigger": payload.get("trigger") or reason or "",
                "beliefs": payload.get("beliefs", ""),
                "lessons": payload.get("lessons", ""),
                "goals": payload.get("goals", ""),
            })
        # Diff each against the previous snapshot
        items = []
        prev = None
        for s in snaps:
            diff = _evolution_diff(prev, s) if prev else None
            items.append({**s, "diff": diff})
            prev = s
        # Most recent on top
        items.reverse()
        return {"character": character_name, "kind": kind, "items": items}

    raise HTTPException(status_code=400, detail=f"unknown kind: {kind}")


# ===========================================================================
# 5a Round B — simple-domain + soul/status/template/create logic cores
# Moved 1:1 out of app/routes/characters.py; routes remain thin adapters.
# ===========================================================================

def build_available_models() -> Dict[str, Any]:
    """List available models from all configured providers.

    Returns model lists grouped by provider, plus current task defaults.
    Used by the frontend for per-character model selection dropdowns.
    """
    from app.core.provider_manager import get_provider_manager
    from app.core.model_capabilities import (get_model_capabilities,
                                             get_all_suitability)

    pm = get_provider_manager()
    providers = pm.list_all_models()
    suit_all = get_all_suitability()  # Key: "provider::model" (lowercased)

    # Attach capabilities to each model. Vision / tool calling left unknown
    # (None) are pre-filled from what the provider reports (a name heuristic
    # can only confirm vision). COPY the caps, otherwise the
    # cached _default/substring entry would be mutated.
    # The suitability test (HW-dependent) is merged EXACTLY per full
    # provider::model -> the same model on different hardware gets its own values.
    for provider_name, provider_data in providers.items():
        for model in provider_data.get("models", []):
            caps = dict(get_model_capabilities(model.get("name", "")))
            from app.core.model_capabilities import prefill_from_provider
            prefill_from_provider(caps, model)
            sd = suit_all.get(f"{provider_name}::{model.get('name', '')}".lower())
            if sd:
                caps.update(sd)
            model["capabilities"] = caps

    return {
        "providers": providers,
        "task_defaults": {},
    }


def build_characters_at_location(location: str, room: str = "") -> Dict[str, Any]:
    """Returns all characters located at the given place.

    - `location`: ID or name of the location.
    - `room` (optional): when set, characters get a `same_room` flag (true
      when they are in exactly this room). No filtering happens -- the
      frontend can grey out who is in a different room of the same location.

    The roster is ``perception.addressable_at_location``, THE addressability
    rule -- everybody inside the location plus whoever stands within earshot
    of its map anchor out in the open. Somebody waiting in front of the gate
    belongs on the list of people one can speak to here; they carry
    ``same_room`` False and an empty ``room``, because they are in none.
    """
    from app.core.perception import addressable_at_location
    from app.models.world import resolve_location, get_room_by_id
    from app.models.character import get_character_current_room
    from app.models.character import (get_character_current_location,
                                      get_character_profile_image)
    loc = resolve_location(location)
    loc_id = loc.get("id", "") if loc else ""
    loc_name = loc.get("name", location) if loc else location

    # Resolve the avatar room to {id, name} -- char_room can historically be
    # either an ID or a name, so we match against both.
    room_norm = (room or "").strip()
    avatar_room_id = ""
    avatar_room_name = ""
    if room_norm and loc:
        _r = get_room_by_id(loc, room_norm)
        if _r:
            avatar_room_id = _r.get("id", "") or room_norm
            avatar_room_name = _r.get("name", "")
        else:
            for _r in (loc.get("rooms") or []):
                if _r.get("name") == room_norm:
                    avatar_room_id = _r.get("id", "")
                    avatar_room_name = room_norm
                    break
            else:
                avatar_room_name = room_norm
                avatar_room_id = room_norm

    result = []
    for name in addressable_at_location(loc_id or location):
        char_loc = get_character_current_location(name) or ""
        char_room = (get_character_current_room(name) or "").strip()
        if not char_loc:
            # Within earshot but inside no wall of this location: never in
            # "the" room, and its stored room (if any) belongs elsewhere.
            same_room = False
            char_room = ""
        elif room_norm and char_room:
            # Default same_room=True; only when the avatar is in a room AND
            # the character is explicitly in ANOTHER room does it count as
            # "elsewhere". A character without a room is present everywhere
            # in the location.
            same_room = char_room in (avatar_room_id, avatar_room_name)
        else:
            same_room = True
        profile_img = get_character_profile_image(name)
        result.append({
            "name": name,
            "profile_image": profile_img or "",
            "avatar_url": f"/characters/{name}/images/{profile_img}" if profile_img else "",
            "same_room": same_room,
            "room": char_room,
        })
    return {"characters": result, "location": loc_name, "location_id": loc_id, "room": room_norm}


def build_chatbots_list() -> Dict[str, Any]:
    """Lists all chatbots (characters without a location system).

    A chatbot is a character whose template has `locations_enabled: false` --
    it has no world position and is always addressable.
    """
    from app.models.character_template import is_feature_enabled
    from app.models.character import (list_available_characters,
                                      get_character_profile_image)
    all_chars = list_available_characters()
    result = []
    for name in all_chars:
        # No location system = chatbot
        if is_feature_enabled(name, "locations_enabled"):
            continue
        profile_img = get_character_profile_image(name)
        result.append({
            "name": name,
            "profile_image": profile_img or "",
            "avatar_url": f"/characters/{name}/images/{profile_img}" if profile_img else "",
        })
    return {"characters": result}


def build_character_notice(character_name: str) -> Dict[str, Any]:
    """Returns the persistent notices for the avatar header banner.

    - ``force_warning``: active force rule (rule_name + message + go_to +
      set_activity) OR ``None``. For the avatar the rule is NOT executed
      automatically.
    - ``critical_events``: unresolved events of the ``disruption``/``danger``
      categories at the current avatar location, newest first.
    """
    out: Dict[str, Any] = {"force_warning": None, "critical_events": []}
    try:
        from app.models.rules import check_force_rules, resolve_force_destination
        force = check_force_rules(character_name)
        if force:
            go_loc, go_room = resolve_force_destination(character_name,
                                                        force.get("go_to", "stay"))
            out["force_warning"] = {
                "rule_id": force.get("rule_id", ""),
                "rule_name": force.get("rule_name", ""),
                "message": force.get("message", ""),
                "go_to": force.get("go_to", "stay"),
                "go_to_location_id": go_loc,
                "go_to_room_id": go_room,
                "set_activity": force.get("set_activity", ""),
            }
    except Exception as e:
        logger.debug("notice: force_rules failed for %s: %s", character_name, e)

    try:
        from app.models.character import get_character_current_location
        from app.models.events import list_events
        loc_id = (get_character_current_location(character_name) or "").strip()
        if loc_id:
            for ev in list_events(location_id=loc_id) or []:
                cat = (ev.get("category") or "").lower()
                if cat not in ("disruption", "danger"):
                    continue
                if ev.get("resolved"):
                    continue
                out["critical_events"].append({
                    "id": ev.get("id", ""),
                    "category": cat,
                    "text": ev.get("text", ""),
                    "created_at": ev.get("created_at", ""),
                })
            out["critical_events"].sort(key=lambda e: e.get("created_at", ""), reverse=True)
    except Exception as e:
        logger.debug("notice: critical_events failed for %s: %s", character_name, e)

    return out


def build_profile_payload(character_name: str) -> Dict[str, Any]:
    """Returns the complete character profile."""
    from app.models.character import get_character_profile
    profile = get_character_profile(character_name)

    # Attach token-resolved variants of the appearance fields so the frontend
    # (e.g. profile-image generation) gets the finished text without parsing
    # tokens itself.
    try:
        from app.models.character_template import (
            get_template, resolve_profile_tokens)
        _tmpl_id = profile.get("template", "") or ""
        _tmpl = get_template(_tmpl_id) if _tmpl_id else None
        for _key in ("character_appearance", "face_appearance"):
            _raw = (profile.get(_key) or "").strip()
            if not _raw or "{" not in _raw:
                continue
            _resolved = resolve_profile_tokens(
                _raw, profile, template=_tmpl, target_key="character_appearance")
            if _resolved and _resolved != _raw:
                if not isinstance(profile, dict):
                    profile = dict(profile)
                profile[f"{_key}_resolved"] = _resolved
    except Exception:
        pass

    # Resolve the location name so the editor shows the name instead of the ID
    loc_id = profile.get("current_location", "")
    if loc_id:
        try:
            from app.models.world import get_location_name as _get_loc_name
            resolved = _get_loc_name(loc_id)
            if resolved:
                profile = dict(profile)
                profile["current_location"] = resolved
        except Exception:
            pass
    # Resolve the room name (room ID -> name)
    room_id = profile.get("current_room", "")
    if room_id and loc_id:
        try:
            from app.models.world import get_location, get_room_by_id
            loc_data = get_location(loc_id)
            if loc_data:
                room = get_room_by_id(loc_data, room_id)
                if room and room.get("name"):
                    if not isinstance(profile, dict):
                        profile = dict(profile)
                    profile["current_room"] = room["name"]
        except Exception:
            pass
    # Fields an active state overrides right now — the editor shows the stored
    # value as the control and the one in effect next to it.
    from app.core.field_overrides import active_overrides
    overrides = active_overrides(profile)
    # A linked character's LOCKED fields come from its leader: the same note
    # path, marked ``linked_from`` so the editor renders them read-only with
    # "from <leader>".
    from app.core.linked_characters import LOCKED_PROFILE_FIELDS, leader_of
    _leader = leader_of(character_name)
    if _leader:
        for _key in LOCKED_PROFILE_FIELDS:
            _val = profile.get(_key)
            overrides[_key] = {"value": "" if _val is None else str(_val),
                               "label": _leader, "linked_from": _leader}
    return {"character": character_name, "profile": profile,
            "field_overrides": overrides}


def _lifetime_fields(profile: Dict[str, Any],
                     fields: Dict[str, Any]) -> Dict[str, Any]:
    """The profile keys a temporary NPC's lifetime edit really writes.

    Three modes, one stamp (plan-npc-leben-bugs § Lifetime):

    * ``permanent`` — no stamp at all (``""`` is what ``sweep_expired_npcs``
      reads as "never") plus ``npc_permanent``, the flag DERIVED from the mode
      that survives pooling and stops ``npc_pool.revive_from_pool`` from
      handing the NPC a new TTL. The mode is the decision, the flag follows
      it — readers ask ``npc_ops.is_permanent_npc``, which accepts either, so
      a sheet written before the flag existed is permanent all the same;
    * ``custom`` — ``lifetime_hours`` GAME hours from now;
    * ``default`` — the world's own TTL for this kind of NPC: the wanderer TTL
      for a wanderer, the slot TTL for everyone else.

    Only the mode is read from ``fields`` first and from the stored profile
    second, so a save that carries the HOURS alone still restamps a custom
    lifetime.

    THE MODE OUTLIVES A MISSING NUMBER. The config form saves ONE field per
    request, so picking "custom" always arrives without any hours — the mode is
    stored as picked and only the STAMP falls back to the default TTL until the
    hours arrive in the next save. Writing ``default`` back here instead would
    snap the dropdown shut, hide the hours field before it could be typed into,
    and make the hours-only save that follows read the wrong stored mode.
    """
    from app.core.npc_ops import expiry_stamp
    from app.core.npc_spawn import slot_ttl_hours, wanderer_ttl_hours

    mode = str(fields.get("lifetime", profile.get("lifetime"))
               or "default").strip().lower()
    if mode == "permanent":
        return {"lifetime": "permanent", "expires_at": "",
                "npc_permanent": True}
    if mode == "custom":
        try:
            hours = float(fields.get("lifetime_hours",
                                     profile.get("lifetime_hours")))
        except (TypeError, ValueError):
            hours = 0.0
        if hours > 0:
            return {"lifetime": "custom", "lifetime_hours": hours,
                    "expires_at": expiry_stamp(hours), "npc_permanent": False}
    ttl = (wanderer_ttl_hours() if profile.get("npc_wanderer")
           else slot_ttl_hours())
    return {"lifetime": "custom" if mode == "custom" else "default",
            "expires_at": expiry_stamp(ttl), "npc_permanent": False}


def build_active_conditions(character_name: str) -> Dict[str, Any]:
    """Returns active conditions with icon/label/remaining duration.

    Expired conditions are filtered out. Icons/labels come from the prompt
    filters (Game Admin -> Conditions).

    A condition's lifetime is a WORLD duration ("drunk for 3 hours" means three
    in-world hours), so ``started_at`` is a canonical GameTime and the
    remaining time is counted on the game clock.
    """
    from app.core.game_time import GameDuration, GameTime
    from app.core.timeutils import game_time
    from app.core.prompt_filters import load_filters
    from app.models.character import get_character_profile

    profile = get_character_profile(character_name)
    active = profile.get("active_conditions", []) or []

    # Index: condition_name (lowercased) -> {icon, label, image_modifier}.
    # The filter `id` is the canonical condition name (new model): when the
    # tag shows up in active_conditions, the filter triggers implicitly. We
    # build the lookup primarily via id; legacy filters with a
    # `condition:<name>` expression are additionally indexed as an alias so
    # old data still gets an icon.
    meta_by_name: Dict[str, Dict[str, str]] = {}
    for f in load_filters():
        meta = {
            "icon": f.get("icon", "") or "",
            "label": f.get("label", "") or "",
            "image_modifier": f.get("image_modifier", "") or "",
        }
        fid = (f.get("id") or "").strip().lower()
        if fid:
            meta_by_name.setdefault(fid, dict(meta, label=meta["label"] or fid))
        cond_str = (f.get("condition") or "").strip()
        if cond_str.lower().startswith("condition:"):
            name = cond_str[10:].strip().lower()
            if name:
                meta_by_name.setdefault(name, dict(meta, label=meta["label"] or name))

    from app.core.stat_boosts import active_boosts
    boosts = active_boosts(profile)
    now_game = game_time()
    result = []
    for cond in active:
        name = (cond.get("name") or "").strip()
        if not name:
            continue
        # Expired?
        duration_h = cond.get("duration_hours", 0) or 0
        remaining_h = None
        if duration_h:
            try:
                started = GameTime.parse(cond["started_at"])
                elapsed = now_game - started
                total = GameDuration.of(hours=duration_h)
                if elapsed > total:
                    continue
                remaining_h = round((total - elapsed).hours, 1)
            except (ValueError, KeyError, TypeError):
                pass
        meta = meta_by_name.get(name.lower(), {})
        result.append({
            "name": name,
            "label": meta.get("label") or name,
            "icon": meta.get("icon", ""),
            "remaining_hours": remaining_h,
            "boosts": [{"stat": key, "amount": boost["amount"]}
                       for key, entries in boosts.items() for boost in entries
                       if boost["condition"].lower() == name.lower()],
            "source": cond.get("source", ""),
        })
    return {"character": character_name, "conditions": result}


def _require_accepted_age(character_name: str, profile: Dict[str, Any]) -> None:
    """AgeRefused (422 with the reason) when the age gate of a world variant refuses ``profile``."""
    from app.core import variant_gate
    refused = variant_gate.refuses(character_name, profile)
    if refused:
        raise variant_gate.AgeRefused.about(character_name, refused)


def apply_profile_update(character_name: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Updates character profile fields (bulk update)."""
    from app.models.character import get_character_profile, save_character_profile
    user_id = data.get("user_id", "")
    fields = data.get("fields", {})
    if not fields:
        raise HTTPException(status_code=400, detail="fields fehlt")

    # Read AND write under the per-character profile lock (DATA-3): the bulk
    # update writes the whole profile_json blob back, so a stale read drops
    # every field a concurrent writer stored. Everything inside the span is a
    # cached world/template read — no LLM, no image, no HTTP.
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)

        # current_location: resolve the name back to an ID so the world map keeps
        # finding the character (GET returns the resolved name, POST gets it back).
        if "current_location" in fields:
            loc_val = fields["current_location"]
            if loc_val:
                from app.models.world import resolve_location, get_location_id
                loc_id = get_location_id(loc_val)
                if loc_id:
                    fields["current_location"] = loc_id
                else:
                    loc_obj = resolve_location(loc_val)
                    if loc_obj and loc_obj.get("id"):
                        fields["current_location"] = loc_obj["id"]

        from app.models.character_template import get_template
        template = get_template(profile.get("template", "")) or {}
        for section in template.get("sections", []):
            for field in section.get("fields", []):
                if field.get("key") == "tail_motion" and "tail_motion" in fields:
                    allowed = [option["value"] for option in field.get("options", [])]
                    if fields["tail_motion"] not in allowed:
                        raise HTTPException(status_code=400, detail="unknown tail_motion")

        # Filter out __custom__ sentinel values (UI placeholder for custom input)
        for k, v in list(fields.items()):
            if v == "__custom__":
                fields[k] = ""

        # Fields with source_file belong in MD files, NOT in the JSON profile.
        # If someone sends them here, ignore them -- the soul editor is
        # responsible (see /characters/{char}/soul/*).
        _sf_keys = _soul_field_keys(profile.get("template", ""))
        for k in list(fields.keys()):
            if k in _sf_keys:
                fields.pop(k, None)

        # LIFETIME is derived, never typed. `expires_at` is a canonical GAME stamp
        # and only the server owns that clock, so the temp-NPC form offers the
        # DECISION (`lifetime` + `lifetime_hours`) and the stamp is recomputed
        # here. Every other save leaves `expires_at` exactly as it was — otherwise
        # editing a briefing would quietly hand the NPC a fresh day.
        from app.models.character import is_temporary_npc
        if ("lifetime" in fields or "lifetime_hours" in fields) \
                and is_temporary_npc(character_name):
            fields.update(_lifetime_fields(profile, fields))

        # Numeric bounds belong to the template, shared with its generic editor.
        import math
        from app.models.character_template import get_template
        template = get_template(profile.get("template", "")) or {}
        for section in template.get("sections", []):
            for field in section.get("fields", []):
                key = field.get("key")
                if (key not in fields or field.get("type") != "number"
                        or not any(bound in field for bound in ("min", "max"))):
                    continue
                value = fields[key]
                if value == "":
                    continue  # Empty fields retain template/default fallback semantics.
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not math.isfinite(value)
                        or value < field.get("min", -math.inf)
                        or value > field.get("max", math.inf)):
                    raise HTTPException(status_code=400, detail=f"{key} outside allowed range")
        if "expression_set" in fields and fields["expression_set"]:
            from app.core.expression_sets import catalog_snapshot
            if fields["expression_set"] not in catalog_snapshot().sets:
                raise HTTPException(400, "Unknown expression set")
        before = {k: profile.get(k) for k in fields}
        profile.update(fields)
        _require_accepted_age(character_name, profile)
        stored = save_character_profile(character_name, profile)
    if not stored:
        if fields.get("expression_set"):
            from app.core.expression_sets import catalog_snapshot
            if fields["expression_set"] not in catalog_snapshot().sets:
                raise HTTPException(409, "Expression set changed before the profile was saved")
        # The admin form must not answer "saved" for a value that is gone
        # after the next reload.
        raise HTTPException(status_code=500, detail="profile not stored")
    if "expression_set" in fields:
        _drop_expressions_on_set_switch(character_name, profile, before.get("expression_set"))
    from app.core import sync_topics
    sync_topics.profile_patched(character_name, before, {k: profile.get(k) for k in fields})
    return {"status": "success", "character": character_name,
            "updated_fields": list(fields.keys())}


def _drop_expressions_on_set_switch(character_name: str, profile: Dict[str, Any],
                                    previous: Any) -> None:
    """Switching the EFFECTIVE expression set drops the expression cache: the
    old set's images are never shown again. "Automatic" and the set it
    resolves to are the same set, so that switch keeps the images."""
    from app.core.expression_sets import set_for_character, ExpressionSetError
    from app.core.expression_regen import clear_expression_cache
    try:
        old = set_for_character(character_name, profile={**profile, "expression_set": previous or ""}).id
    except ExpressionSetError:
        old = ""   # the previous set no longer exists: its images are stale anyway
    new = set_for_character(character_name, profile=profile).id
    if old != new:
        removed = clear_expression_cache(character_name)
        logger.info("Expression set of %s: %s -> %s, %d cached file(s) dropped",
                    character_name, old or "?", new, removed)


def apply_config_update(character_name: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Updates character config fields (bulk update)."""
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_config, save_character_config
    user_id = data.get("user_id", "")
    fields = data.get("fields", {})
    if not fields:
        raise HTTPException(status_code=400, detail="fields fehlt")

    # The same lock as every other config writer: the character sheet sends
    # its stores (this one, the home, the known places) at the same time.
    with keyed_lock("character_profile", character_name):
        config = get_character_config(character_name)
        config.update(fields)
        saved_ok = save_character_config(character_name, config)
    if not saved_ok:
        raise HTTPException(status_code=500, detail=f"Failed to save the config of '{character_name}'")

    # Immediate effect of the avatar_only_presence flag: on + uncontrolled ->
    # disappear; off -> reappear (idempotent).
    if "avatar_only_presence" in fields:
        try:
            from app.models.account import is_player_controlled
            from app.models.character import enter_offmap_sleep, appear_in_world
            on = str(fields.get("avatar_only_presence")).strip().lower() == "true"
            if on:
                if not is_player_controlled(character_name):
                    enter_offmap_sleep(character_name)
            else:
                appear_in_world(character_name)
        except Exception:
            pass

    return {"status": "success", "character": character_name, "updated_fields": list(fields.keys())}


def build_prompt_preview(character_name: str) -> Dict[str, str]:
    """Effective prompt preview for the admin (Appearance/Wardrobe UI):
    how the person description, face prompt and outfit line actually
    render right now — including body-slot fragments and how the worn
    outfit (coverage) suppresses or exposes them."""
    from app.models.character import get_character_profile, get_character_appearance
    from app.models.character_template import get_template
    from app.core.body_slots import appearance_suffix
    from app.core.outfit_renderer import render_outfit
    profile = get_character_profile(character_name) or {}
    tmpl = get_template(profile.get("template", "")) if profile.get("template") else None
    # SAME production functions as the renderers — no re-implementation
    # (preview principle): the scene line IS scene_render's text-person
    # description; face IS the profile-image prompt resolver.
    from app.core.scene_render import _appearance_text
    return {
        "scene": _appearance_text(character_name),
        "face": resolve_face_prompt(profile, character_name, tmpl),
        "outfit": (render_outfit(character_name=character_name).get("full", "") or ""),
    }


def build_body_slots(character_name: str) -> Dict[str, Any]:
    """Body-slot editor payload (species packages, plan-body-slots.md):
    applicable slots with attribute declarations + current values, plus the
    silhouette declaration. Generic — everything comes from the packages."""
    from app.core.body_slots import (attribute_default, is_slot_exposed,
                                     silhouette_for_character,
                                     slot_values, slots_for_character)
    from app.models.character import get_character_profile
    profile = get_character_profile(character_name) or {}
    values = slot_values(character_name)
    slots = []
    for spec in slots_for_character(character_name):
        exposed = is_slot_exposed(spec, profile)
        attrs = []
        for key, decl in spec.attributes.items():
            attr = {
                "key": key,
                "type": decl.get("type", "select"),
                "options": list(decl.get("options") or []),
                "allow_custom": bool(decl.get("allow_custom")),
                "applies_to": dict(decl.get("applies_to") or {}),
                "label": decl.get("label", key.replace("_", " ").title()),
                "value": (values.get(spec.id) or {}).get(key, ""),
                # Template-scoped fallback the exposed prompt uses while the
                # value is unset (shown greyed, never materialized); None = none.
                "default": attribute_default(decl, profile),
            }
            if attr["type"] == "lora_select":
                try:
                    attr["strength"] = float(
                        (values.get(spec.id) or {}).get(f"{key}_strength") or 1.0)
                except (TypeError, ValueError):
                    attr["strength"] = 1.0
            attrs.append(attr)
        entry = {
            "id": spec.id,
            "package_id": spec.package_id,
            "condition_profile": {key: profile.get(key) for decl in spec.attributes.values()
                                  for key in (decl.get("applies_to") or {})
                                  if not key.startswith("attributes.")},
            "covered_by": list(spec.covered_by),
            "exposed": exposed,
            "attributes": attrs,
        }
        exposed_tpl = spec.prompt.get("exposed", "")
        if exposed_tpl:
            from app.core.body_slots import _format_if_complete
            vals_map = {k: str((values.get(spec.id) or {}).get(k, "") or "")
                        for k in spec.attributes}
            entry["exposed_prompt"] = str(
                (values.get(spec.id) or {}).get("exposed_prompt", "") or "")
            entry["exposed_always"] = bool(
                (values.get(spec.id) or {}).get("exposed_always"))
            # Grey placeholder: the resolved manifest default (raw template
            # when values are still missing) — never materialized as value.
            entry["exposed_default"] = (_format_if_complete(exposed_tpl, vals_map)
                                        or exposed_tpl)
        slots.append(entry)
    sil = silhouette_for_character(character_name)
    # Clothing topology of the species — consumers like the image
    # slot-overrides editor render per-slot UI from this instead of a
    # hardcoded human list.
    from app.core.body_slots import declared_piece_slots
    _declared = declared_piece_slots(character_name)
    if _declared:
        piece_ids, piece_labels = _declared
    else:
        from app.models.inventory import VALID_PIECE_SLOTS
        piece_ids, piece_labels = tuple(VALID_PIECE_SLOTS), {}
    return {
        "slots": slots,
        "piece_slots": [{"id": pid, "label": piece_labels.get(pid, pid.replace("_", " ").title())}
                        for pid in piece_ids],
        "silhouette_url": f"/characters/{character_name}/silhouette" if sil else "",
    }


def _regenerate_mesh_part(character_name):
    """Render missing neutral inputs, then request the missing mesh outside profile locks. Off the figure
    pipeline only (a non-humanoid's whole-body model): on it a switch change marks the figure due and nothing
    more (Ruling FR-I5, ``apply_body_slot_values``). Held while the character's automatic generation is paused
    (Ruling A42, ``generation_pause``: Resume schedules it again)."""
    from app.core import generation_pause, model_refs, model3d
    from app.imagegen.base import MediaGenerationDisabled
    if generation_pause.hold(character_name, "mesh_part", "3D model after a body part change (automatic)"):
        return
    try:
        pieces, items, signature = model_refs.current_outfit_state(character_name)
        if model3d.find_model3d(character_name, signature):
            return
        model_refs.trigger_now(character_name, kinds=("tpose",), force=False, blocking=True,
                                             pieces=pieces, items=items, signature=signature)
        # A later edit must not generate a mesh from a superseded input variant.
        if model_refs.current_outfit_state(character_name)[2] != signature:
            return
        if model_refs.find_ref_image(character_name, "tpose", signature):
            while model_refs.current_outfit_state(character_name)[2] == signature:
                if model3d.find_model3d(character_name, signature):
                    break
                if model3d.trigger_generation(character_name) is not False:
                    break
                # A busy mesh lane must not discard an explicit switch request.
                import time
                time.sleep(2.0)
    except MediaGenerationDisabled as exc:
        logger.info("Part generation disabled for %s: %s", character_name, exc)
    except Exception:
        logger.exception("Part generation failed for %s", character_name)


def _schedule_mesh_part_regeneration(character_name):
    import threading
    threading.Thread(target=_regenerate_mesh_part, args=(character_name,), daemon=True).start()


def apply_body_slot_values(character_name: str,
                           slot_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """Editor setter: store attribute values for one declared slot.
    Unknown slots/attributes are rejected (declarations are the schema)."""
    from app.core.body_slots import set_slot_value, slots_for_character
    spec = next((s for s in slots_for_character(character_name)
                 if s.id == slot_id), None)
    if spec is None:
        raise HTTPException(status_code=404,
                            detail=f"Unknown body slot '{slot_id}'")
    # lora_select attributes implicitly carry a companion '<key>_strength'
    # value (generic rule bound to the type — no manifest boilerplate).
    allowed = set(spec.attributes)
    for k, decl in spec.attributes.items():
        if str(decl.get("type", "")) == "lora_select":
            allowed.add(f"{k}_strength")
    if spec.prompt.get("exposed"):
        # Reserved: per-character override of the exposed prompt fragment +
        # the 'emit even without attribute values' flag.
        allowed.add("exposed_prompt")
        allowed.add("exposed_always")
    unknown = [k for k in values if k not in allowed]
    if unknown:
        raise HTTPException(status_code=400,
                            detail=f"Unknown attribute(s): {', '.join(unknown)}")
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile
    switch_changed = False
    with keyed_lock("character_profile", character_name):
        before = get_character_profile(character_name) or {}
        old_switch = ((before.get("body_slots") or {}).get(slot_id) or {}).get(spec.mesh_part.switch) if spec.mesh_part else None
        for key, value in values.items():
            if key == "exposed_always":
                value = True if str(value).strip().lower() in ("true", "1") else ""
            if set_slot_value(character_name, slot_id, key, value) is False:
                raise HTTPException(status_code=500, detail="Failed to save body slot")
        after = get_character_profile(character_name) or {}
        if spec.mesh_part and spec.mesh_part.switch in values:
            new_switch = ((after.get("body_slots") or {}).get(slot_id) or {}).get(spec.mesh_part.switch)
            switch_changed = old_switch != new_switch
    if switch_changed:
        from app.core import base_body
        if base_body.is_base_pipeline(character_name):
            # Ruling FR-I5: on the figure pipeline a mesh-part switch only saves and marks the figure due —
            # the Figure tab's Build builds it (no render, no mesh, no Build started from here).
            from app.core import figure
            figure.invalidate()
        else:
            _schedule_mesh_part_regeneration(character_name)
    return {"status": "success", "slot": slot_id}


def _package_active_for(character_name: str, pkg) -> bool:
    """Whether a package counts as ACTIVE on a character (F9 dependencies).

    Verb packages: any of their skills is enabled for the character
    (mirrors skill_manager._get_agent_skills semantics — missing per-char
    config counts as enabled unless the skill is ALWAYS_LOAD).
    Content-only packages: one of their template fragments applies to the
    character's template.
    """
    from app.models.character import (get_character_profile,
                                      get_character_skill_config)
    if pkg.skills:
        for s in pkg.skills:
            cfg = get_character_skill_config(character_name, s.skill_id) or {}
            if "enabled" in cfg:
                if bool(cfg["enabled"]):
                    return True
            elif not s.always_load:
                return True
        return False
    profile = get_character_profile(character_name) or {}
    tmpl_name = (profile.get("template") or "").strip()
    if not tmpl_name:
        return False
    from app.models.character_template import fragment_applies, get_template
    tmpl = get_template(tmpl_name) or {}
    return any(fragment_applies(f, tmpl_name, tmpl)
               for f in pkg.character_fragments)


def skill_dependency_block(character_name: str, skill_id: str) -> str:
    """Why this skill cannot be enabled for the character (empty = allowed).

    Evaluates the providing package's requires/conflicts declarations (F9)
    against the character's active packages — including reverse conflicts
    (an active package declaring a conflict with this one). Built-in skills
    (no package) are never blocked.
    """
    try:
        from app.plugins import registry as _reg
        pkg = _reg.package_of_skill(skill_id)
        if pkg is None:
            return ""
        reasons = []
        for req in pkg.requires:
            rp = _reg.get_package(req)
            if rp is None or not _package_active_for(character_name, rp):
                reasons.append(f"requires package '{req}'")
        for con in pkg.conflicts:
            cp = _reg.get_package(con)
            if cp is not None and _package_active_for(character_name, cp):
                reasons.append(f"conflicts with active package '{con}'")
        for other in _reg.packages():
            if (other.id != pkg.id and pkg.id in other.conflicts
                    and _package_active_for(character_name, other)):
                reasons.append(f"active package '{other.id}' conflicts with it")
        return "; ".join(reasons)
    except Exception as e:
        logger.debug("dependency check failed for %s/%s: %s",
                     character_name, skill_id, e)
        return ""


def _media_backend_options(media: str) -> List[Dict[str, str]]:
    """Enabled AND currently available backends of one media kind as
    ``{value, label}``, cheapest first.

    Reads the in-memory pool only — no ``check_availability()`` re-probe: this
    runs on every load of the Skills tab, and probing a dead endpoint there
    would stall the page for its timeout.
    """
    try:
        from app.imagegen.service import get_image_service
        svc = get_image_service()
    except Exception as e:
        logger.debug("backend options (%s): %s", media, e)
        return []
    if not getattr(svc, "enabled", False):
        return []
    picked = [b for b in svc.backends
              if getattr(b, "MEDIA_TYPE", "image") == media
              and (media != "image" or is_generator_backend(b))
              and getattr(b, "instance_enabled", False) and b.available]
    picked.sort(key=lambda b: (b.cost if b.cost is not None else 999999, b.name))
    return [{"value": b.name, "label": b.name} for b in picked]


def skill_option_source(source: str) -> List[Dict[str, str]]:
    """Options for a skill config field of type ``choice``.

    A field declares ``"options_source": "<name>"``; this is the ONE place
    that maps such a name to its option list, so no skill id is named in the
    UI or the route. Every source reads in-memory state only.

    Known sources:
      ``image_backends`` — backends with ``MEDIA_TYPE == "image"``
      ``video_backends`` — backends with ``MEDIA_TYPE == "video"``

    An unknown name yields an empty list: the field then still renders (empty
    entry = world default, plus a stored value marked unavailable).
    """
    if source == "image_backends":
        return _media_backend_options("image")
    if source == "video_backends":
        return _media_backend_options("video")
    logger.warning("Unknown skill config option source '%s'", source)
    return []


def skill_effective_enabled(skill: Any, character_name: str,
                            config: Optional[Dict[str, Any]]) -> bool:
    """The on/off state the Skills tab shows for one loaded skill: the stored
    ``enabled`` of the character's skill config, else the default — the SAME
    rule the runtime filter applies (skill_manager): the skill's own
    ``default_enabled_for`` when it has one, else ALWAYS_LOAD skills start
    disabled, others on."""
    if config and "enabled" in config:
        return bool(config["enabled"])
    default_for = getattr(skill, "default_enabled_for", None)
    try:
        return (bool(default_for(character_name)) if default_for
                else not getattr(skill, 'ALWAYS_LOAD', False))
    except Exception:
        return not getattr(skill, 'ALWAYS_LOAD', False)


def build_available_skills(character_name: str) -> Dict[str, Any]:
    """Returns all globally loaded skills with per-character enabled state and config fields."""
    from app.core.dependencies import get_skill_manager
    from app.models.character import get_character_skill_config
    from app.core.character_panels import has_panel
    skill_manager = get_skill_manager()
    try:
        from app.plugins.registry import package_of_skill
    except Exception:
        package_of_skill = None
    skills = []
    # Option lists for "choice" fields, keyed by their options_source name.
    # Filled lazily: a source is computed at most ONCE per request, and only
    # when a loaded skill actually declares it.
    option_sources: Dict[str, List[Dict[str, str]]] = {}
    for skill in skill_manager.skills:
        skill_id = skill.SKILL_ID
        if not skill_id:
            continue
        config = get_character_skill_config(character_name, skill_id)
        enabled = skill_effective_enabled(skill, character_name, config)

        # Config fields with defaults, types, and current values
        config_fields = skill.get_config_fields()
        if config_fields:
            for field_name, field_info in config_fields.items():
                if config and field_name in config:
                    field_info["value"] = config[field_name]
                else:
                    field_info["value"] = field_info["default"]
                # "choice" field: resolve its option list and flag a stored
                # value the source does not offer any more (a backend that was
                # removed or is offline). It stays selectable and marked —
                # same spirit as the LoRA library's "(missing)" entries.
                src = field_info.get("options_source")
                if src:
                    if src not in option_sources:
                        option_sources[src] = skill_option_source(src)
                    val = str(field_info.get("value") or "").strip()
                    field_info["value_unavailable"] = bool(val) and val not in {
                        o["value"] for o in option_sources[src]}

        _cap_pkg = None
        _panel_pkg = ""
        if package_of_skill is not None:
            try:
                _p = package_of_skill(skill_id)
                if _p is not None and _p.capability_label:
                    _cap_pkg = _p
                # Package character panel (app/core/character_panels.py):
                # every verb of a package that registered one carries the
                # package id, so the tab shows the panel for the group.
                if _p is not None and has_panel(_p.id):
                    _panel_pkg = _p.id
            except Exception:
                pass
        skills.append({
            "skill_id": skill_id,
            "name": skill.name,
            "description": skill.description,
            "enabled": enabled,
            # Capability group (plugin.yaml capability_label): the UI
            # renders ONE toggle for all verbs of the package — e.g.
            # 'Party' for invite/join/leave.
            "capability_id": _cap_pkg.id if _cap_pkg else "",
            "capability_label": _cap_pkg.capability_label if _cap_pkg else "",
            # Human-facing group text — the per-verb descriptions are
            # LLM tool prose ("call FollowDressCode") and stay LLM-only.
            "capability_description": _cap_pkg.capability_description if _cap_pkg else "",
            # F9 dependencies: non-empty = enabling is blocked (UI disables
            # the toggle and shows why); the PUT route enforces it too.
            "blocked_reason": skill_dependency_block(character_name, skill_id),
            "config_fields": config_fields if config_fields else None,
            # Package id whose character panel the tab renders, "" = none.
            "panel_package": _panel_pkg,
        })

    # Location list for skill config fields of type "locations"
    from app.models.world import list_locations
    all_locations = [{"id": loc.get("id", ""), "name": loc.get("name", "")}
                     for loc in list_locations() if loc.get("id")]

    return {"skills": skills, "locations": all_locations,
            # {source_name: [{value, label}, ...]} for the "choice" fields
            # above — one list per source, not per field.
            "option_sources": option_sources}


def _clean_lora_list(raw: Any) -> List[Dict[str, Any]]:
    """Normalizes a submitted LoRA list to [{name, strength}] entries.
    Drops non-dicts, empty names and the 'None' placeholder; a non-numeric
    strength falls back to 1.0."""
    if not isinstance(raw, list):
        return []
    clean: List[Dict[str, Any]] = []
    for l in raw:
        if not isinstance(l, dict):
            continue
        nm = (l.get("name") or "").strip()
        if not nm or nm == "None":
            continue
        try:
            st = float(l.get("strength", 1.0))
        except Exception:
            st = 1.0
        clean.append({"name": nm, "strength": st})
    return clean


#: The per-character backend globs of the base-body pipeline steps — the
#: ``char_spec_field`` of the occasions base_front … outfit_side_draft.
BASE_BODY_MATCH_FIELDS = ("base_front_workflow", "base_view_workflow", "outfit_front_workflow",
                          "outfit_back_draft_workflow", "outfit_side_draft_workflow")


#: Every backend-glob key of the override record (``profile.outfit_imagegen``),
#: in the order the GET route answers them.
IMAGEGEN_MATCH_FIELDS = ("workflow", "profile_workflow", "tpose_workflow", "tpose_view_workflow",
                         *BASE_BODY_MATCH_FIELDS, "mesh_workflow", "rig_workflow", "hair_mesh_workflow", "hair_strands_workflow")
#: The two LoRA lists of the record.
IMAGEGEN_LORA_FIELDS = ("loras", "tpose_loras")


def apply_outfit_imagegen(character_name: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """Saves the per-character image-generation override record (backend
    globs + LoRA lists, ``profile.outfit_imagegen``).

    A PARTIAL update: a key the body names replaces the stored value, a key it
    leaves out keeps it — the editor shows these keys on several tabs (Image,
    Pose, Base body, Hair, 3D) and sends only what was edited. The record
    turns into ``{}`` when every glob is empty and both LoRA lists are.

    What each key steers: ``workflow`` is position 0 of every render occasion
    of the character (photo, Instagram, variants, regenerate),
    ``profile_workflow`` of the portrait, ``tpose_workflow`` /
    ``tpose_view_workflow`` of the T-pose renders, the
    ``BASE_BODY_MATCH_FIELDS`` of the base-body steps, ``mesh_workflow`` of
    the character mesh chain its rig selects, ``rig_workflow`` of the
    humanoid rig chain (the Rigger of the base body's settings), ``hair_mesh_workflow`` of the
    hair_mesh chain, ``hair_strands_workflow`` of the hair_strands (HAAR) chain (app/imagegen/occasions.py). A stored key of a removed
    occasion is dropped by the next save. ``loras`` go onto the
    character's renders, ``tpose_loras`` REPLACE them on the mesh-input
    renders (different backend, different LoRA ecosystem — no merge)."""
    from app.models.character import get_character_profile, save_character_profile
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    # Read AND write under the per-character profile lock (DATA-3): the save
    # rewrites the whole profile_json blob, and the merge reads the stored
    # record. No image is generated here, so the span holds no lock across a
    # backend call.
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        prof = get_character_profile(character_name) or {}
        current = prof.get("outfit_imagegen")
        if not isinstance(current, dict):
            current = {}

        def _pick(key: str) -> Any:
            return body[key] if key in body else current.get(key)

        globs = {key: str(_pick(key) or "").strip() for key in IMAGEGEN_MATCH_FIELDS}
        lora_lists = {key: _clean_lora_list(_pick(key)) for key in IMAGEGEN_LORA_FIELDS}
        # Always write (even empty) -- otherwise a clear does not persist:
        # outfit_imagegen lives in config_json and is only transferred on save
        # when the key is PRESENT in the profile. ``model`` is dropped (the
        # model comes from the backend).
        if any(globs.values()) or any(lora_lists.values()):
            prof["outfit_imagegen"] = {**globs, **lora_lists}
        else:
            prof["outfit_imagegen"] = {}
        if not save_character_profile(character_name, prof):
            raise HTTPException(status_code=500, detail="Failed to save image-generation overrides")
    return {"status": "ok", **globs, **lora_lists}


def status_payload(character_name: str) -> Dict[str, Any]:
    """What a card or panel shows of the status: ``build_status_effects`` plus ``stat_boosts``, the stats that
    something raises or lowers right now."""
    from app.core.stat_boosts import effective_stats
    from app.models.character import get_character_profile
    out = build_status_effects(character_name)
    profile = dict(get_character_profile(character_name), status_effects=out.get("status_effects", {}))
    out["stat_boosts"] = {key: stat for key, stat in effective_stats(profile).items() if stat["boost"] != 0}
    return out


def image_listing(character_name: str) -> Dict[str, Any]:
    """The gallery of a character: its images with comments, prompts, metadata and the video of each."""
    from pathlib import Path
    from app.models.character import (get_character_image_comments, get_character_image_metadata,
                                      get_character_image_prompts, get_character_images,
                                      get_character_images_dir, get_character_profile_image)
    images = get_character_images(character_name)
    profile_image = get_character_profile_image(character_name)
    comments = get_character_image_comments(character_name)
    prompts = get_character_image_prompts(character_name)
    metadata = get_character_image_metadata(character_name)

    # Find images with an accompanying video ({stem}.mp4).
    images_dir = get_character_images_dir(character_name)
    image_videos = {}
    for img_name in images:
        video_path = images_dir / (Path(img_name).stem + ".mp4")
        if video_path.exists():
            image_videos[img_name] = video_path.name

    return {
        "character": character_name,
        "images": images,
        "profile_image": profile_image,
        "urls": [f"/characters/{character_name}/images/{img}" for img in images],
        "image_comments": comments,
        "image_prompts": prompts,
        "image_metadata": metadata,
        "image_videos": image_videos,
    }


def build_status_effects(character_name: str) -> Dict[str, Any]:
    """Returns the current status values of a character.

    On the first call: initializes status_effects from trait defaults and
    persists them in the profile. Afterwards the stored values are always
    returned.
    """
    from app.models.character_template import is_feature_enabled
    if not is_feature_enabled(character_name, "status_effects_enabled"):
        return {"status_effects": {}, "traits": {}, "bar_meta": {}}
    from app.models.character import get_character_profile, get_character_config, save_character_profile
    profile = get_character_profile(character_name)
    config = get_character_config(character_name)
    status = profile.get("status_effects", {})

    # Load the template -- source for stat defaults and bar metadata
    bar_meta = {}
    stat_defaults = {}  # stat_key -> default_value from the template
    stat_order: List[str] = []  # template order of the stats
    try:
        from app.models.character_template import get_template
        template_name = profile.get("template", "human-default")
        template = get_template(template_name)
        if template:
            for section in template.get("sections", []):
                for field in section.get("fields", []):
                    if field.get("store") != "status_effects":
                        continue
                    stat_key = field.get("key", "")
                    if not stat_key:
                        continue
                    if stat_key not in stat_order:
                        stat_order.append(stat_key)
                    # Default from the template
                    if field.get("default") is not None:
                        try:
                            stat_defaults[stat_key] = int(field["default"])
                        except (ValueError, TypeError):
                            pass
                    # Bar metadata
                    meta = {}
                    if field.get("bar_color"):
                        meta["color"] = field["bar_color"]
                    if field.get("bar_label"):
                        meta["label"] = field["bar_label"]
                    if field.get("label"):
                        meta["name"] = field["label"]
                    if field.get("label_de"):
                        meta["name_de"] = field["label_de"]
                    if meta:
                        bar_meta[stat_key] = meta
    except Exception:
        pass

    # Initialize and persist missing status_effects from template defaults
    status_changed = False
    for stat_key, stat_default in stat_defaults.items():
        if stat_key not in status:
            status[stat_key] = stat_default
            status_changed = True

    if status_changed:
        # Read AGAIN under the per-character profile lock and re-apply only
        # OUR keys (DATA-3, the pattern ``places.assign`` uses): the copy read
        # at the top of this function was read for the template walk above,
        # and writing it back would drop everything a concurrent writer stored
        # since. Only the missing defaults are filled in, never overwritten —
        # a value another thread just wrote wins.
        from app.core.keyed_lock import keyed_lock
        with keyed_lock("character_profile", character_name):
            profile = get_character_profile(character_name) or {}
            status = dict(profile.get("status_effects") or {})
            for stat_key, stat_default in stat_defaults.items():
                status.setdefault(stat_key, stat_default)
            profile["status_effects"] = status
            save_character_profile(character_name, profile)

    # Return in template order -- otherwise Self/Others panels show the same
    # stats in different (stored) orders.
    ordered_status = {k: status[k] for k in stat_order if k in status}
    for k, v in status.items():  # append keys not defined in the template
        if k not in ordered_status:
            ordered_status[k] = v

    return {"status_effects": ordered_status, "bar_meta": bar_meta}


def apply_template_switch(character_name: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Template switch with diff: shows new/dropped fields and runs migration.

    mode="diff": returns only the diff (no change)
    mode="apply": performs the switch (set new defaults, delete old fields)
    """
    user_id = data.get("user_id", "").strip()
    new_template_name = data.get("new_template", "").strip()
    mode = data.get("mode", "diff")

    if not new_template_name:
        raise HTTPException(status_code=400, detail="user_id und new_template erforderlich")

    from app.models.character import get_character_profile, get_character_config, save_character_profile, save_character_config
    from app.models.character_template import get_template

    profile = get_character_profile(character_name)
    config = get_character_config(character_name)
    old_template_name = profile.get("template", "")
    old_template = get_template(old_template_name) if old_template_name else None
    new_template = get_template(new_template_name)

    # A temporary NPC stays a temporary NPC: converting it to a full template
    # would grant wardrobe/memory/… the throwaway design excludes (and the UI
    # hides the selector for it — this is the API-side backstop).
    if old_template and (old_template.get("features") or {}).get("temporary_npc"):
        raise HTTPException(status_code=409, detail=(
            f"'{character_name}' is a temporary NPC — template switching is "
            "not supported for temporary NPCs"))

    if not new_template:
        raise HTTPException(status_code=404, detail=f"Template '{new_template_name}' nicht gefunden")

    # Collect ALL fields from old and new template (not just traits)
    def _collect_all_fields(tmpl):
        fields = {}
        if not tmpl:
            return fields
        for section in tmpl.get("sections", []):
            for field in section.get("fields", []):
                fkey = field.get("key", "")
                if fkey:
                    fields[fkey] = field
        return fields

    old_fields = _collect_all_fields(old_template)
    new_fields = _collect_all_fields(new_template)

    # Compute the diff
    added = []
    for key, field in new_fields.items():
        if key not in old_fields:
            added.append({
                "key": key,
                "label": field.get("label", key),
                "label_de": field.get("label_de", ""),
                "default": field.get("default"),
                "store": field.get("store", ""),
                "is_stat": field.get("store") == "status_effects",
            })

    removed = []
    for key, field in old_fields.items():
        if key not in new_fields:
            store = field.get("store", "")
            # Read the current value from the correct store
            if store == "status_effects":
                current_val = profile.get("status_effects", {}).get(key, "")
            elif store == "config":
                current_val = config.get(key, "")
            else:
                current_val = profile.get(key, "")
            removed.append({
                "key": key,
                "label": field.get("label", key),
                "label_de": field.get("label_de", ""),
                "current_value": current_val,
                "store": store,
                "is_stat": store == "status_effects",
            })

    if mode == "diff":
        return {
            "old_template": old_template_name,
            "new_template": new_template_name,
            "added": added,
            "removed": removed,
        }

    # mode == "apply": run the migration.
    # Read AGAIN under the per-character profile lock and apply the migration
    # to THAT copy (DATA-3): the read at the top of this function fed the diff
    # above, which may have been computed a while ago, and the save below
    # rewrites the whole profile_json blob. The template lookups all happened
    # outside the lock; nothing inside it takes another lock.
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        config = get_character_config(character_name)

        # 1. Fill new fields with defaults
        status = profile.get("status_effects", {})
        for item in added:
            default_val = item.get("default")
            key = item["key"]
            store = item.get("store", "")
            if store == "status_effects":
                if default_val is not None and key not in status:
                    status[key] = default_val
            elif store == "config":
                config[key] = default_val if default_val is not None else ""
            else:
                profile[key] = default_val if default_val is not None else ""

        # 2. Remove old fields
        for item in removed:
            key = item["key"]
            store = item.get("store", "")
            if store == "status_effects":
                status.pop(key, None)
                config.pop(key + "_hourly", None)
                config.pop(key + "_baseline", None)
            elif store == "config":
                config.pop(key, None)
            else:
                profile.pop(key, None)

        profile["status_effects"] = status

        # 4. Set the template in the profile
        profile["template"] = new_template_name

        # 5. Save
        _require_accepted_age(character_name, profile)
        if not save_character_profile(character_name, profile):
            raise HTTPException(status_code=500, detail=(
                f"The template of '{character_name}' was not switched: the profile could not be stored"))
        if not save_character_config(character_name, config):
            raise HTTPException(status_code=500, detail=(
                f"The template of '{character_name}' was switched, but its settings could not be stored"))

    return {
        "ok": True,
        "old_template": old_template_name,
        "new_template": new_template_name,
        "added": added,
        "removed": removed,
    }


def _cleanup_failed_character_dir(character_name: str) -> None:
    """Remove the folder a failed creation left behind.

    ``save_character_profile`` materializes ``characters/<Name>/`` (with the
    soul MD files) before it writes the row, so a failed write leaves a folder
    that makes the half-created character look like an existing one to every
    directory-based existence heuristic. Only ever called right after a failed
    CREATION, so the folder cannot hold anything worth keeping.
    """
    import shutil
    from app.models.character import get_user_characters_dir
    try:
        base = get_user_characters_dir().resolve()
        target = (base / character_name).resolve()
        # Containment check before an rmtree -- the name is validated, this is
        # the belt for it (CLAUDE.md, "Security model").
        if target == base or base not in target.parents:
            logger.error("create_character: refusing to remove %s", target)
            return
        if target.is_dir():
            shutil.rmtree(target)
    except Exception as e:  # noqa: BLE001 -- cleanup must not mask the 500
        logger.warning("create_character: could not remove the folder of "
                       "'%s' after a failed save: %s", character_name, e)


def _grant_to_creator(creator: Dict[str, Any], character_name: str) -> None:
    """Add ``character_name`` to the creator's ``allowed_characters``.

    Under ``keyed_lock("user_settings", <id>)`` with the list re-read inside
    it (like ``linked_characters._grant_like_leader``): ``creator`` is the
    request's user, read at authentication, and appending to that copy would
    drop a grant or an avatar switch that landed since. The lock is a leaf
    (two users-table statements) and is held only for those.
    """
    from app.core.keyed_lock import keyed_lock
    from app.core.users import get_user_by_id, update_user
    user_id = str(creator["id"])
    try:
        with keyed_lock("user_settings", user_id):
            fresh = get_user_by_id(user_id)
            if not fresh:
                return
            allowed = list(fresh.get("allowed_characters") or [])
            if character_name not in allowed:
                update_user(user_id, allowed_characters=allowed + [character_name])
    except Exception as e:
        logger.warning(
            "create_character: could not update allowed_characters "
            "for user=%s: %s",
            creator.get("username"), e,
        )


async def create_character_core(request) -> Dict[str, Any]:
    """Creates a new character with an empty profile and an assigned template."""
    from app.models.account import get_language_settings, set_current_character
    from app.models.character import (list_available_characters,
                                      save_character_profile, get_character_config,
                                      save_character_config)
    from app.core.character_name import (CharacterNameError, localized_message,
                                         validate_character_name)
    from app.core.i18n import t
    data = await request.json()
    template_name = data.get("template", "human-default")
    lang = get_language_settings().get("system_language") or "en"
    # THE name rule (app/core/character_name.py) — one rule for every creator.
    # It also catches the JS nulls ("undefined", "null") that appear when some
    # frontend path string-converts an uninitialized value; those must never
    # create a character folder.
    try:
        character_name = validate_character_name(data.get("character_name", ""))
    except CharacterNameError as err:
        raise HTTPException(status_code=400,
                            detail=localized_message(err, lang))

    # Check if character already exists — EVERY row counts, a dormant or a
    # pooled character still owns its name.
    existing = list_available_characters(include_pooled=True)
    if character_name in existing:
        raise HTTPException(status_code=409, detail=t(
            "A character named \"{name}\" already exists.", lang
        ).format(name=character_name))

    from app.core import variant_gate
    variant_gate.check_new_name(character_name)     # AgeRefused: 422 with a sentence

    # Create character with initial profile + template reference
    initial_profile = {
        "character_name": character_name,
        "template": template_name,
    }
    # Explicit creation -- save_character_profile otherwise blocks unknown
    # names (protection against ghost characters from LLM output).
    # It returns False (it never raises) when NOTHING was stored. Everything
    # below -- known_locations, the skill defaults, allowed_characters, the
    # current-character switch -- builds on a character row that then does not
    # exist, and the answer used to be {"status": "success"} all the same.
    # The directory is materialized BEFORE the DB write, so a failed save
    # leaves an empty character folder behind: remove it, then fail loudly.
    if not save_character_profile(character_name, initial_profile, create_new=True):
        _cleanup_failed_character_dir(character_name)
        raise HTTPException(status_code=500, detail=t(
            "Character could not be saved.", lang))

    # Initialize known_locations explicitly as an empty list. Without this
    # field the legacy bypass in the SetLocation skill kicks in and the char
    # may teleport to arbitrary places (path validation is skipped). Fresh
    # chars should not be able to go anywhere until they are actively placed
    # or led -- auto-discovery in save_character_current_location fills the
    # list afterwards automatically.
    try:
        from app.core.keyed_lock import keyed_lock
        with keyed_lock("character_profile", character_name):
            cfg = get_character_config(character_name) or {}
            if "known_locations" not in cfg:
                cfg["known_locations"] = []
                save_character_config(character_name, cfg)
    except Exception as _e:
        logger.warning("create_character: known_locations init failed: %s", _e)

    seed_default_skills(character_name)
    # A template that names its own skill set (``default_skills``) makes it the
    # WHOLE repertoire — the same closed-list rule temporary NPCs follow.
    try:
        from app.core.npc_ops import activate_default_skills
        from app.models.character_template import get_template
        _tmpl = get_template(template_name) or {}
        if _tmpl.get("default_skills"):
            activate_default_skills(character_name, template_name, tmpl=_tmpl)
    except Exception as _e:
        logger.warning("create_character: template skills for %s failed: %s",
                       character_name, _e)

    # Auto-assign the new character to the creator's allowed_characters list
    # so they can immediately see and use it without a separate admin step.
    from app.core.auth_dependency import get_current_user_optional
    creator = get_current_user_optional(request)
    if creator and creator.get("id"):
        _grant_to_creator(creator, character_name)

    # Set as current character — not while the age gate of a world variant
    # keeps it retired (a new character has no age yet).
    from app.core import variant_gate
    retired = variant_gate.inactive_reason(character_name)
    if not retired:
        set_current_character(character_name)

    return {
        "status": "success",
        "character": character_name,
        "template": template_name,
        "message": t("Character \"{name}\" created.", lang).format(
            name=character_name),
        **({"retired": retired} if retired else {}),
    }


# ---------------------------------------------------------------------------
# Soul Editor -- MD files under characters/{Char}/soul/
# ---------------------------------------------------------------------------

def _parse_soul_sections(text: str) -> List[Dict[str, Any]]:
    """Splits MD text into {heading, body, has_editable_marker} sections.

    A top-level `# Heading` is marked as a 'top' section. Body is raw content
    WITHOUT the EDITABLE marker (the UI renders the status indicator separately).
    """
    sections = []
    cur_h = None
    cur_lvl = 0
    cur_body: List[str] = []

    def _flush():
        if cur_h is None and not cur_body:
            return
        body_lines = list(cur_body)
        # Detect the EDITABLE marker + remove it from the body
        has_marker = any(_SOUL_EDITABLE_MARKER in ln for ln in body_lines)
        clean_body = [ln for ln in body_lines if _SOUL_EDITABLE_MARKER not in ln]
        body_text = "\n".join(clean_body).strip()
        sections.append({
            "level": cur_lvl,
            "heading": cur_h or "",
            "body": body_text,
            "editable_marker": has_marker,
        })

    for line in text.splitlines():
        if line.startswith("# ") and not line.startswith("## "):
            _flush()
            cur_h = line[2:].strip()
            cur_lvl = 1
            cur_body = []
        elif line.startswith("## "):
            _flush()
            cur_h = line[3:].strip()
            cur_lvl = 2
            cur_body = []
        else:
            cur_body.append(line)
    _flush()
    return sections


def _soul_file_meta(section_id: str) -> Dict[str, Any]:
    """Returns meta for a soul file: file-default lock status + path."""
    if section_id in _SOUL_EDITABLE:
        default = "editable"
    elif section_id in _SOUL_LOCKED:
        default = "locked"
    else:
        default = "unknown"
    return {
        "section": section_id,
        "file_default": default,
        "path": _SOUL_FILE_MAP.get(section_id, ""),
    }


def _is_soul_section_enabled(character_name: str, section_id: str) -> bool:
    """Checks whether the soul section is enabled via a template feature.

    'personality' / 'tasks' / 'presence' are ungated -> always on. Others via
    a template feature. beliefs/lessons/goals are additionally coupled to the
    Retrospect master switch -- when the char has disabled Retrospect via the
    UI, those three sections drop out of the soul tab regardless of what the
    template says for beliefs/lessons/goals.
    """
    if section_id in ("personality", "tasks", "presence"):
        return True
    feature_map = {
        "roleplay_rules": "roleplay_rules_enabled",
        "beliefs":        "beliefs_enabled",
        "lessons":        "lessons_enabled",
        "goals":          "goals_enabled",
        "soul":           "soul_enabled",
    }
    feature = feature_map.get(section_id)
    if not feature:
        return False
    try:
        from app.models.character_template import is_feature_enabled
        # Retrospect master switch: disables the three output sections
        # together.
        if section_id in ("beliefs", "lessons", "goals"):
            if not is_feature_enabled(character_name, "retrospect_enabled"):
                return False
        return is_feature_enabled(character_name, feature)
    except Exception:
        return True


def build_soul_files(character_name: str) -> Dict[str, Any]:
    """Lists the soul MD files available for this character.

    Honors template feature gates. Returns per file: section id, file-default
    lock status, whether the file exists, and ``shared_from`` — the leader
    whose file a linked character's shared section is ("" otherwise).
    """
    from app.models.character import get_character_dir, get_character_profile

    # Friendly labels from the template: source_file basename (= section id) ->
    # field label/label_de. So the soul tab shows "Roleplay Rules" instead of
    # "Roleplay_rules".
    import os as _os
    label_map: Dict[str, Dict[str, str]] = {}
    try:
        from app.models.character_template import get_template
        _prof = get_character_profile(character_name) or {}
        _tmpl = get_template(_prof.get("template", "")) if _prof.get("template") else None
        for _sec in (_tmpl or {}).get("sections", []):
            for _f in _sec.get("fields", []):
                _sf = _f.get("source_file") or ""
                if not _sf:
                    continue
                _sid = _os.path.basename(_sf)
                if _sid.endswith(".md"):
                    _sid = _sid[:-3]
                label_map[_sid] = {
                    "label": _f.get("label") or "",
                    "label_de": _f.get("label_de") or "",
                }
    except Exception:
        pass

    from app.core.linked_characters import soul_owner
    files = []
    for section_id in ("personality", "tasks", "presence", "roleplay_rules",
                        "beliefs", "lessons", "goals", "soul"):
        if not _is_soul_section_enabled(character_name, section_id):
            continue
        meta = _soul_file_meta(section_id)
        # A linked character's SHARED section is its leader's file.
        owner = soul_owner(character_name, section_id)
        meta["shared_from"] = owner if owner != character_name else ""
        meta["exists"] = (get_character_dir(owner) / meta["path"]).exists()
        _lbl = label_map.get(section_id, {})
        meta["label"] = _lbl.get("label", "")
        meta["label_de"] = _lbl.get("label_de", "")
        files.append(meta)
    return {"character": character_name, "files": files}


def read_soul_file(character_name: str, section_id: str) -> Dict[str, Any]:
    """Returns content + parsed sections of a soul MD file."""
    if section_id not in _SOUL_FILE_MAP:
        raise HTTPException(status_code=404, detail=f"Unknown section: {section_id}")
    if not _is_soul_section_enabled(character_name, section_id):
        raise HTTPException(status_code=403, detail=f"Section '{section_id}' nicht im Template aktiv")

    from app.core.linked_characters import soul_owner
    from app.models.character import get_character_dir
    # A linked character's SHARED section is read from its leader's file.
    owner = soul_owner(character_name, section_id)
    md_path = get_character_dir(owner) / _SOUL_FILE_MAP[section_id]

    raw = md_path.read_text(encoding="utf-8") if md_path.exists() else ""
    sections = _parse_soul_sections(raw)
    meta = _soul_file_meta(section_id)
    return {
        "character": character_name,
        "section": section_id,
        "shared_from": owner if owner != character_name else "",
        "path": meta["path"],
        "file_default": meta["file_default"],
        "raw": raw,
        "sections": sections,
        "editable_marker_token": _SOUL_EDITABLE_MARKER,
    }


def _soul_path_is_safe(char_dir, md_path) -> bool:
    """True when the resolved soul file lies inside the character folder
    (sub-folders such as ``soul/`` included) and is not the folder itself."""
    base = char_dir.resolve()
    target = md_path.resolve()
    return target != base and target.is_relative_to(base)

async def write_soul_file(character_name: str, section_id: str, request) -> Dict[str, Any]:
    """Writes a complete soul MD file.

    Body: {"user_id": "...", "content": "...full MD text..."}
    """
    if section_id not in _SOUL_FILE_MAP:
        raise HTTPException(status_code=404, detail=f"Unknown section: {section_id}")
    data = await request.json()
    user_id = data.get("user_id", "")
    content = data.get("content", "")
    if not _is_soul_section_enabled(character_name, section_id):
        raise HTTPException(status_code=403, detail=f"Section '{section_id}' nicht im Template aktiv")
    # A linked character's SHARED section belongs to its leader: edited there.
    from app.core.linked_characters import soul_owner
    owner = soul_owner(character_name, section_id)
    if owner != character_name:
        raise HTTPException(status_code=409, detail=(
            f"This section is shared with {owner} — edit it on {owner}."))

    from app.models.character import get_character_dir
    from app.core.keyed_lock import keyed_lock
    from app.models.character_template import invalidate_source_file
    import os
    import tempfile
    char_dir = get_character_dir(character_name)
    md_path = (char_dir / _SOUL_FILE_MAP[section_id]).resolve()
    if not _soul_path_is_safe(char_dir, md_path):
        raise HTTPException(status_code=400, detail="Unsafe soul file path")
    md_path.parent.mkdir(parents=True, exist_ok=True)
    # Atomic write under keyed_lock("soul_file", path) + invalidate in finally.
    payload = content.rstrip() + "\n"
    with keyed_lock("soul_file", str(md_path)):
        fd, tmp_name = tempfile.mkstemp(prefix=".soul-", suffix=".tmp", dir=str(md_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_name, md_path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        finally:
            invalidate_source_file(md_path)
    return {"status": "success", "section": section_id, "size": len(content)}


# === Round C: movement + imagegen AI-ops (moved 1:1 from routes) ===


def build_current_location_payload(character_name: str) -> Dict[str, Any]:
    """Return the current virtual location.

    A dormant linked member shows its family's ONE place — the place of the
    member standing in the world, named in ``synced_with`` ("" otherwise).
    """
    from app.core.linked_characters import placement_owner
    _owner = placement_owner(character_name)
    synced_with = _owner if _owner and _owner != character_name else ""
    place_of = synced_with or character_name
    from app.models.character import get_character_current_location
    from app.models.world import get_location_name as _get_loc_name, get_room_by_id, _load_world_data
    from app.models.character_template import is_feature_enabled
    locations_on = is_feature_enabled(character_name, "locations_enabled")
    activities_on = is_feature_enabled(character_name, "activities_enabled")
    location_id = get_character_current_location(place_of) if locations_on else ""
    location_name = _get_loc_name(location_id) if location_id else ""
    from app.models.character import get_effective_activity
    activity = get_effective_activity(place_of) if activities_on else ""
    from app.models.character import get_character_current_room
    current_room = get_character_current_room(place_of) if locations_on else ""
    # Resolve room: could be an ID or a name — normalize to ID + name
    current_room_id = ""
    current_room_name = ""
    if current_room and location_id:
        world_data = _load_world_data()
        for loc in world_data.get("locations", []):
            if loc.get("id") == location_id:
                # Try by ID first
                room = get_room_by_id(loc, current_room)
                if room:
                    current_room_id = room.get("id", current_room)
                    current_room_name = room.get("name", "")
                else:
                    # Fallback: match by name
                    for r in loc.get("rooms", []):
                        if r.get("name", "").lower() == current_room.lower():
                            current_room_id = r.get("id", "")
                            current_room_name = r.get("name", "")
                            break
                break
    # Detailed activity description
    from app.models.character import get_character_profile, get_movement_target
    profile = get_character_profile(place_of)
    activity_detail = ""  # current_activity_detail was removed with the pose-model cutover.
    movement_target_id = get_movement_target(place_of) if locations_on else ""
    movement_target_name = _get_loc_name(movement_target_id) if movement_target_id else ""
    return {
        "character": character_name,
        "current_location": location_name or location_id or "",
        "current_location_id": location_id or "",
        "current_activity": activity or "",
        "current_activity_detail": activity_detail,
        "current_room": current_room_id or current_room or "",
        "current_room_name": current_room_name or current_room or "",
        "movement_target_id": movement_target_id,
        "movement_target_name": movement_target_name,
        "synced_with": synced_with,
    }


def _wake_avatar_on_manual_move(character_name: str, moved: bool) -> None:
    """Player/admin-driven movement is a wake signal: without this a sleeping
    avatar keeps its Sleeping state (flag + sleep expression) after being
    moved to another location/room. Deliberately avatar-only — NPC sleep is
    managed by the agent loop/rules (sleep-walk moves sleeping characters on
    purpose). Counterpart of the same wake in /play/enter-room."""
    if not moved:
        return
    from app.models.character import is_character_sleeping, set_is_sleeping
    if is_character_sleeping(character_name):
        set_is_sleeping(character_name, False)
        logger.info("manual move: %s woke up (location/room change)", character_name)


def _placement_subject(character_name: str) -> str:
    """The character a location write for ``character_name`` moves: itself,
    or for a dormant linked member the family member standing in the world.
    409 while nobody of that family stands anywhere."""
    from app.core.linked_characters import placement_owner
    owner = placement_owner(character_name)
    if not owner:
        raise HTTPException(status_code=409, detail=(
            f"Nobody of {character_name}'s linked family stands in the world."))
    return owner


async def apply_current_location(character_name: str, request) -> Dict[str, Any]:
    """Update the current virtual location (of the family's present member
    for a dormant linked character)."""
    from app.models.character import save_character_current_location
    # A linked family has ONE place: placing a dormant member places the
    # member standing in the world (linked_characters.placement_owner).
    character_name = _placement_subject(character_name)
    data = await request.json()
    user_id = data.get("user_id", "")
    location = data.get("current_location", "")
    room = data.get("current_room", "")

    # Resolve a name to an ID when needed.
    from app.models.world import resolve_location as _resolve_loc, get_arrival_room_id
    from app.models.character import get_character_current_location, get_character_current_room, save_character_current_room, clear_pose_intent
    loc_obj = _resolve_loc(location)
    location_to_save = loc_obj["id"] if loc_obj and loc_obj.get("id") else location
    location_name_resp = loc_obj.get("name", location) if loc_obj else location
    old_loc = get_character_current_location(character_name)
    old_room = get_character_current_room(character_name) or ""
    # Default room for a cross-location move: where one arrives at the target
    # — its entry room, or the ground when none is declared.
    if not room and loc_obj and location_to_save != old_loc:
        room = get_arrival_room_id(loc_obj)
    # Avatar: preserve the manually chosen outfit instead of changing it automatically.
    from app.models.account import get_active_character
    _is_avatar = (get_active_character() == character_name)

    # Block rules: the avatar cannot enter blocked locations or rooms.
    # Use the same gates as the NPC SetLocation skill.
    if _is_avatar and (location_to_save != old_loc or (room and room != old_room)):
        from app.models.rules import check_access, check_followers_leave, check_leave
        if old_loc and location_to_save != old_loc:
            ok_leave, leave_msg = check_leave(character_name)
            if ok_leave:
                # The location write drags the party along (party drag).
                ok_leave, leave_msg = check_followers_leave(
                    character_name, target_location_id=location_to_save)
            if not ok_leave:
                raise HTTPException(status_code=403,
                    detail={"reason": "block_leave", "message": leave_msg})
        ok_enter, enter_msg = check_access(character_name, location_to_save,
                                           room_id=room or "")
        if not ok_enter:
            raise HTTPException(status_code=403,
                detail={"reason": "block_enter", "message": enter_msg})
    # Off the event loop: the arrival triggers an expression variant, whose
    # cache key resolves the mood through the catalog resolver — which may ask
    # the expression_match decision point (blocking up to its timeout).
    import asyncio as _asyncio
    await _asyncio.to_thread(save_character_current_location, character_name,
                             location_to_save, _skip_compliance=_is_avatar)
    # Room and activity: cleared on a location change unless a room was given
    if location_to_save != old_loc:
        save_character_current_room(character_name, room or '')
        if not room:
            clear_pose_intent(character_name)
    elif room:
        save_character_current_room(character_name, room)
    if _is_avatar:
        _wake_avatar_on_manual_move(
            character_name,
            location_to_save != old_loc or bool(room and room != old_room))

    # Avatar entry hook: characters in the new room notice the arrival
    # and may react (forced_thought + TalkTo). Requires an avatar move
    # and an actual room or location change, rather than a repeated save.
    new_room = room or ''
    room_changed = (location_to_save != old_loc) or (new_room and new_room != old_room)
    from app.core.log import get_logger as _gl_route
    _gl_route("characters_route").info(
        "current-location POST: char=%s is_avatar=%s old_loc=%s -> new_loc=%s old_room=%s -> new_room=%s room_changed=%s",
        character_name, _is_avatar, old_loc, location_to_save, old_room, new_room, room_changed)
    room_entry_result = {"reactor": "", "silent_noticers": []}
    # Roll on entry after an actual location change by the avatar.
    # NPC moves do not roll avatar events.
    if _is_avatar and location_to_save != old_loc and loc_obj:
        try:
            from app.core.random_events import try_roll_on_entry
            try_roll_on_entry(character_name, location_to_save, loc_obj)
        except Exception as _re:
            logger.debug("try_roll_on_entry fehlgeschlagen: %s", _re)
    if _is_avatar and room_changed:
        try:
            from app.core.room_entry import on_avatar_room_entry
            # Resolve the room label.
            _room_label = ""
            if new_room and loc_obj:
                from app.models.world import get_room_by_id
                _r = get_room_by_id(loc_obj, new_room)
                if _r and _r.get("name"):
                    _room_label = _r["name"]
            import asyncio as _asyncio
            room_entry_result = await _asyncio.to_thread(
                on_avatar_room_entry,
                avatar_name=character_name,
                location_id=location_to_save,
                room_id=new_room,
                location_label=location_name_resp,
                room_label=_room_label,
            ) or room_entry_result
        except Exception as _re:
            from app.core.log import get_logger as _gl
            _gl("characters_route").debug("avatar_room_entry hook failed: %s", _re)

    return {
        "status": "success",
        "character": character_name,
        "current_location": location_name_resp,
        "reactor": room_entry_result.get("reactor", ""),
        "silent_noticers": room_entry_result.get("silent_noticers", []),
    }


async def apply_place_on_map(character_name: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """ADMIN placement: put a character at a location + room by hand.

    This is a TELEPORT, not a move the character decided on. Everything an
    arrival entails therefore happens through the PUBLIC setters the engines
    use, never by writing the profile here:

    * ``travel_engine.cancel_journey`` first — a running journey would keep
      walking the figure away from where it was just put, and the journey is
      only dropped by ``save_character_current_location`` when the location
      really changes (placing inside the location one is currently nearest to
      would leave it running),
    * ``save_character_current_location`` does the rest of the arrival: it
      ends a pair interaction, clears the pose (= the activity, see
      ``get_effective_activity``), drags the metre position to the target,
      discovers the place (``known_locations`` + sight), runs the outfit
      compliance and PULLS THE PARTY along when this character leads one,
    * ``save_character_current_room`` releases the held place, sets the room
      and puts the figure on a free standing point (``room_stand.stand_up``).

    Body: ``{"location_id": ..., "current_room": ... (optional, default the
    target's entry room), "leave_party": true (optional, see below)}``.

    Gates:

    * unknown location or unknown room -> 400. A raw id written through would
      leave the character standing nowhere,
    * a party FOLLOWER owns no movement of its own (only the leader moves,
      followers are pulled) -> 409 ``party_follower``. Placing one alone is a
      state the party engine never produces; the admin either places the
      LEADER (which pulls everyone) or says so explicitly with
      ``leave_party: true``, which leaves the party first — leaving is always
      allowed,
    * a SLEEPING character is placed and stays asleep — no wake-up here: an
      admin moving a figure on the map is not the character's own manual move,
    * the ACTIVE AVATAR is allowed. Its client keeps reporting positions
      (``POST /play/pos``), but a report that is suddenly far away from the
      stored point is refused with the server's point in the body, which the
      client snaps onto — the same correction path a party pull uses.

    The avatar's block rules are checked as on every avatar move. A dormant
    linked member places its family's present member (one place per family).
    """
    # A linked family has ONE place: placing a dormant member places the
    # member standing in the world (linked_characters.placement_owner).
    character_name = _placement_subject(character_name)
    from app.models.character import (get_character_current_location,
                                      save_character_current_location)
    location = (data.get("location_id") or data.get("current_location") or "").strip()
    room = (data.get("current_room") or "").strip()
    if not location:
        raise HTTPException(status_code=400, detail="location_id is required")

    from app.models.world import (get_arrival_room_id, get_room_by_id,
                                  resolve_location as _resolve_loc)
    from app.models.character import (
        add_known_location, get_character_current_room,
        save_character_current_room, clear_pose_intent)

    loc_obj = _resolve_loc(location)
    if not loc_obj or not loc_obj.get("id"):
        raise HTTPException(status_code=400,
                            detail=f"Unknown location '{location}'")
    location_to_save = loc_obj["id"]
    location_name_resp = loc_obj.get("name", location_to_save)

    # A named room has to BE a room of that place — the id goes straight into
    # the profile and a typo would leave the character in a room nobody can
    # render. No room handed in -> the target's arrival room (entry room, or
    # the ground when none is declared).
    if room:
        if not get_room_by_id(loc_obj, room):
            raise HTTPException(
                status_code=400,
                detail=f"Unknown room '{room}' in '{location_name_resp}'")
    else:
        room = get_arrival_room_id(loc_obj)

    # A follower is carried by its leader; it has no move of its own.
    from app.core.party_engine import get_party_of, is_party_follower, leave_party
    if is_party_follower(character_name):
        if not data.get("leave_party"):
            from app.core.i18n import t as _t
            from app.models.character import get_character_language
            _party = get_party_of(character_name) or {}
            _lang = get_character_language(character_name) or "de"
            raise HTTPException(status_code=409, detail={
                "reason": "party_follower",
                "leader": _party.get("leader", ""),
                "message": _t(
                    "{name} travels with {leader} and is taken along by them. "
                    "Place {leader} instead, or let {name} leave the party "
                    "first.", _lang).format(
                        name=character_name,
                        leader=_party.get("leader", "") or "the leader")})
        leave_party(character_name)

    old_loc = get_character_current_location(character_name)
    old_room = get_character_current_room(character_name) or ""
    from app.models.account import get_active_character
    _is_avatar = (get_active_character() == character_name)

    # Block rules: the avatar may not be put into a blocked location/room —
    # the same gates its own move walks through.
    if _is_avatar and (location_to_save != old_loc or (room and room != old_room)):
        from app.models.rules import check_access, check_followers_leave, check_leave
        if old_loc and location_to_save != old_loc:
            ok_leave, leave_msg = check_leave(character_name)
            if ok_leave:
                # The location write drags the party along (party drag).
                ok_leave, leave_msg = check_followers_leave(
                    character_name, target_location_id=location_to_save)
            if not ok_leave:
                raise HTTPException(status_code=403,
                    detail={"reason": "block_leave", "message": leave_msg})
        ok_enter, enter_msg = check_access(character_name, location_to_save,
                                           room_id=room or "")
        if not ok_enter:
            raise HTTPException(status_code=403,
                detail={"reason": "block_enter", "message": enter_msg})

    # The trip is over before the teleport, not because of it. The teleport
    # below writes the figure: no stand point here, no cancel order, and the
    # travel order leaves the index at once (plan E6, review R3 W2 / R4 #2).
    from app.core.travel_engine import cancel_journey
    cancel_journey(character_name, write_pos=False, quiet=True, drop_now=True)

    add_known_location(character_name, location_to_save)
    # Off the event loop: the arrival triggers an expression variant, whose
    # cache key resolves the mood through the catalog resolver — which may ask
    # the expression_match decision point (blocking up to its timeout).
    import asyncio as _asyncio
    await _asyncio.to_thread(save_character_current_location, character_name,
                             location_to_save, _skip_compliance=_is_avatar)
    if location_to_save != old_loc:
        save_character_current_room(character_name, room or '')
        if not room:
            clear_pose_intent(character_name)
    elif room:
        save_character_current_room(character_name, room)

    new_room = room or ''
    room_changed = (location_to_save != old_loc) or (new_room and new_room != old_room)
    room_entry_result = {"reactor": "", "silent_noticers": []}
    # Roll-on-entry: a cross-location placement of the avatar rolls at once.
    if _is_avatar and location_to_save != old_loc:
        try:
            from app.core.random_events import try_roll_on_entry
            try_roll_on_entry(character_name, location_to_save, loc_obj)
        except Exception as _re:
            logger.debug("try_roll_on_entry failed: %s", _re)
    if _is_avatar and room_changed:
        try:
            from app.core.room_entry import on_avatar_room_entry
            _room_label = ""
            if new_room:
                _r = get_room_by_id(loc_obj, new_room)
                if _r and _r.get("name"):
                    _room_label = _r["name"]
            import asyncio as _asyncio
            room_entry_result = await _asyncio.to_thread(
                on_avatar_room_entry,
                avatar_name=character_name,
                location_id=location_to_save,
                room_id=new_room,
                location_label=location_name_resp,
                room_label=_room_label,
            ) or room_entry_result
        except Exception as _re:
            logger.debug("avatar_room_entry hook failed: %s", _re)

    return {
        "status": "success",
        "character": character_name,
        "current_location": location_name_resp,
        "current_location_id": location_to_save,
        "current_room": new_room,
        "reactor": room_entry_result.get("reactor", ""),
        "silent_noticers": room_entry_result.get("silent_noticers", []),
    }


async def detect_characters_core(character_name: str, image_name: str, request) -> Dict[str, Any]:
    """Detect characters in an image from reference_images metadata.

    Everything after reading the body is world-DB and file work, so it runs
    in ONE ``asyncio.to_thread`` hop, never on the event loop."""
    import asyncio
    await request.json()
    return await asyncio.to_thread(_detect_characters_sync, character_name, image_name)


def _detect_characters_sync(character_name: str, image_name: str) -> Dict[str, Any]:
    """The blocking part of :func:`detect_characters_core`."""
    from app.models.character import (list_available_characters, get_character_images_dir,
        get_character_outfits_dir, get_character_image_prompts, get_character_current_location)
    from app.models.account import get_user_profile, get_active_character
    from app.models.character import get_single_image_meta

    all_chars = list_available_characters()
    user_profile = get_user_profile()
    # A login name is not a person that can appear in an image.
    # The avatar is the character controlled by the user.
    avatar_name = (get_active_character() or "").strip()
    user_name = avatar_name  # Use the avatar for detection and filename matching

    # 1. Prefer character_names explicitly stored by an earlier selection
    meta = get_single_image_meta(character_name, image_name)
    saved_names = (meta or {}).get("character_names")
    detected_names = []
    if saved_names and isinstance(saved_names, list):
        detected_names = saved_names
    else:
        # 2. Use canonical.persons from generation time: these are exactly
        #    the visible people included by the prompt builder, excluding
        #    the photographer avatar.
        canonical = (meta or {}).get("canonical") or {}
        canon_persons = canonical.get("persons") or []
        if isinstance(canon_persons, list):
            for p in canon_persons:
                if not isinstance(p, dict):
                    continue
                _n = (p.get("name") or "").strip()
                if _n and _n not in detected_names:
                    detected_names.append(_n)

        # 3. Derive names from person slots in reference_images. Exclude
        #    background/location references: a background stored in the user
        #    image directory must not be mistaken for the avatar.
        if not detected_names:
            ref_images = meta.get("reference_images", {}) if meta else {}
            _BG_SLOT_HINTS = ("background", "location", "scene", "_4", "room")
            for _slot, ref_filename in ref_images.items():
                _slot_lower = (_slot or "").lower()
                if any(h in _slot_lower for h in _BG_SLOT_HINTS):
                    continue  # Background/location slot, not a person
                matched = False
                # a) Filename starts with a character name
                for c in all_chars:
                    if ref_filename.startswith(c + "_"):
                        if c not in detected_names:
                            detected_names.append(c)
                        matched = True
                        break
                if matched:
                    continue
                # b) Search character directories (images, outfits, variants)
                for c in all_chars:
                    _imgs_dir = get_character_images_dir(c)
                    _outfits_dir = get_character_outfits_dir(c)
                    _variants_dir = _outfits_dir / "variants"
                    if ((_imgs_dir / ref_filename).exists()
                            or (_outfits_dir / ref_filename).exists()
                            or (_variants_dir / ref_filename).exists()):
                        if c not in detected_names:
                            detected_names.append(c)
                        matched = True
                        break
                # c) User profile image, only for slots not identified as backgrounds above
                if not matched and user_name and user_name not in detected_names:
                    from app.models.account import get_user_images_dir
                    _user_imgs = get_user_images_dir()
                    if (_user_imgs / ref_filename).exists():
                        detected_names.append(user_name)

        # 4. Last fallback: detect names in the prompt
        if not detected_names:
            prompts = get_character_image_prompts(character_name)
            prompt = prompts.get(image_name, "")
            if prompt:
                from app.core.prompt_builder import PromptBuilder
                _pb = PromptBuilder(character_name)
                _persons = _pb.detect_persons(prompt)
                appearances = [{"name": p.name, "appearance": p.appearance} for p in _persons]
                detected_names = [p["name"] for p in appearances]

    # Exclude underscore-prefixed system characters such as _messaging_frame,
    # even if list_available_characters returned a cached list.
    all_chars = [c for c in all_chars if not c.startswith("_")]

    # The agent is the character that created the image. For an image sent
    # by an NPC to the avatar, meta.from_character identifies its creator;
    # otherwise the creator is the gallery owner.
    agent_name = (meta or {}).get("from_character") or character_name
    available = []
    if agent_name and agent_name in all_chars:
        available.append({"name": agent_name, "type": "agent"})
    if user_name and user_name != agent_name:
        available.append({"name": user_name, "type": "user"})
    for c in all_chars:
        if c != agent_name and c != user_name:
            available.append({"name": c, "type": "character"})

    # Rooms at the current location for the dialog room selector
    rooms = []
    current_room_id = ""
    location_id = (meta or {}).get("location", "")
    if not location_id:
        location_id = get_character_current_location(character_name) or ""
    if location_id:
        from app.models.world import get_location
        loc_data = get_location(location_id)
        if loc_data:
            for room in loc_data.get("rooms", []):
                rooms.append({"id": room.get("id", ""), "name": room.get("name", "")})
        current_room_id = (meta or {}).get("room_id", "")
        # Derive the room from the slot-four background unless explicitly stored
        if not current_room_id:
            ref_images = meta.get("reference_images", {}) if meta else {}
            slot4_filename = ref_images.get("input_reference_image_4", "")
            if slot4_filename and loc_data:
                from app.models.world import get_gallery_image_rooms
                _img_rooms = get_gallery_image_rooms(location_id)
                _matched_room = _img_rooms.get(slot4_filename, "")
                if _matched_room:
                    current_room_id = _matched_room
        # Leave an unknown room empty instead of using the current room

    return {
        "detected": detected_names,
        "available": available,
        "rooms": rooms,
        "current_room_id": current_room_id,
        "location_id": location_id,
    }


# === Image-generation endpoint cores + thread workers (5a-7) ===
# Routes keep auth/parsing/HTTP-mapping + the thread-spawn scaffold; the
# logic cores and worker bodies moved here 1:1.

def facade_error_status(reason: str) -> int:
    """HTTP status for the text of an ``Error: …`` answer of the image
    façade (``ImageService.generate_from_input``, whose contract is a string):
    409 media switch off, 503 nothing available right now (an unavailable
    explicit backend, no chain entry usable, a busy backend, no service),
    400 a bad request, 500 a render that failed."""
    low = reason.lower()
    if "media generation is disabled" in low:
        return 409
    if ("is not available" in low or "no backend available" in low
            or "is busy" in low):
        return 503
    if ("no image description" in low or "unknown image occasion" in low
            or "character name missing" in low):
        return 400
    return 500


async def generate_profile_image_core(character_name: str, request) -> Dict[str, Any]:
    """Generates a new profile image via the core image service."""
    import json as _json
    data = await request.json()

    # Load the character profile. Profile-image prompt = FACE PROMPT
    # (face_appearance), NOT the body appearance; falls back to the body
    # appearance when empty.
    from app.models.character import get_character_profile, set_character_profile_image
    from app.models.character_template import get_template
    profile = get_character_profile(character_name)
    tmpl = get_template(profile.get("template", "")) if profile.get("template") else None
    appearance = resolve_face_prompt(profile, character_name, tmpl)

    # Prompt from the dialog or the face prompt (the style comes from the
    # "profile" use case).
    prompt_text = data.get("prompt", "").strip() or (appearance or "").strip()

    # Image service (core engine — wave-6 split)
    from app.imagegen.service import get_image_service, PortraitReferenceError
    from app.core.lora_library import LoraNotAllowedError
    image_skill = get_image_service()
    if not image_skill.enabled:
        raise HTTPException(status_code=503, detail="Image service not available")

    loras_override = data.get("loras")
    model_override = data.get("model_override", "").strip()
    backend_pick = (data.get("backend") or "").strip()
    if backend_pick:
        # A dead explicit pick is a 503 with the no-fallback text (the one
        # helper every render route uses), not a failed render.
        from app.core.explicit_backend import require_explicit_backend_async
        await require_explicit_backend_async(backend_pick)

    payload = {
        # The description is the CHARACTER BLOCK of the profile style
        # (config.get_use_case_prompts: subject sentence, then the block,
        # then the portrait rules — review 2026-11-11); the prompt stays
        # empty so nothing follows the rules.
        "prompt": "",
        "style_character": prompt_text,
        "agent_name": character_name,
        "user_id": "",
        "auto_enhance": False,
        "set_profile": True,
        "use_source_as_reference": bool(data.get("use_source_as_reference", False)),
        "negative_prompt": (data.get("negative_prompt") or "").strip(),
        "image_use_case": "profile",
        # The "profile" occasion of the image routing (the character's own
        # match first, then the profile chain). A dialog pick is explicit:
        # exactly that backend, no fallback.
        "occasion": "profile",
        "backend": backend_pick,
    }
    if loras_override is not None:
        payload["loras"] = loras_override
        # Picked in THIS request (the profile-image dialog), so the gate
        # rejects an unassociated LoRA with a 400 instead of quietly
        # dropping it the way a stored one is dropped.
        payload["loras_explicit"] = True
    if model_override:
        payload["model_override"] = model_override
    input_data = _json.dumps(payload)

    try:
        import asyncio
        from app.imagegen import magic_prompt as _magic
        # The dialog's Magic Prompt checkbox (off by default there); to_thread
        # copies the context, so the choice reaches the render.
        with _magic.override(_magic.parse_override(data.get("magic_prompt"))):
            result = await asyncio.to_thread(image_skill.generate_from_input, input_data)
    except (LoraNotAllowedError, PortraitReferenceError) as e:
        # Invalid explicit LoRA or portrait-reference input is a client error,
        # not a generation failure.
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Image generation failed: {str(e)}")

    # The façade answers a refusal or failure as "Error: …" — map it to its
    # status instead of reporting a missing image.
    if result.startswith("Error:"):
        reason = result[len("Error:"):].strip()
        raise HTTPException(status_code=facade_error_status(reason),
                            detail=reason[:300])

    # Extract the file name from the result
    import re
    image_match = re.search(r'/characters/[^/]+/images/([^?)\n]+)', result)
    if not image_match:
        raise HTTPException(status_code=500, detail=f"No image in the result: {result[:200]}")

    image_filename = image_match.group(1)

    # Set it as the profile image
    set_character_profile_image(character_name, image_filename)

    image_url = f"/characters/{character_name}/images/{image_filename}"
    return {"status": "success", "image": image_filename, "image_url": image_url}


def regenerate_image_worker(character_name, image_path, prompt, improvement_request, backend_name, agent_config, loras, model_override, character_names, room_id, original_location_id, original_room_id, negative_prompt_override, _track_id, create_new, use_room, use_source_as_reference, _tq, pose_check=None, magic_prompt=None):
    from app.skills.image_regenerate import regenerate_image
    from app.models.character import add_character_image_prompt, get_single_image_meta
    from app.core.scene_photo import with_photo_subjects
    from pathlib import Path
    try:
        # A scene photo keeps its people whatever the stored or dialog prompt lost on the way (2026-11-25: an
        # LLM refusal rewritten into an interior description named no one) — the same net as take_scene_photo.
        prompt = with_photo_subjects(
            prompt, get_single_image_meta(character_name, Path(image_path).name) or {}, character_names)
        _success, final_prompt, actual_path = regenerate_image(
            character_name, str(image_path), prompt,
            improvement_request=improvement_request, backend_name=backend_name,
            agent_config=agent_config, loras=loras, model_override=model_override,
            character_names=character_names, room_id=room_id,
            location_id=original_location_id, source_room_id=original_room_id,
            negative_prompt_override=negative_prompt_override, track_id=_track_id,
            create_new=bool(create_new), use_room=bool(use_room),
            use_source_as_reference=use_source_as_reference,
            source_image_path=str(image_path), pose_check=pose_check,
            keep_source_references=True, magic_prompt=magic_prompt)
        _actual_filename = Path(actual_path).name
        if final_prompt != prompt:
            add_character_image_prompt(character_name, _actual_filename, final_prompt)
        _tq.track_finish(_track_id)
    except Exception as e:
        logger.error("Image regeneration failed: %s", e)
        _tq.track_finish(_track_id, error=str(e))


# ═══════════════════════════════════════════════════════════════════════════
# Memory wipe — admin test tool (plan-memory-consolidation-npc-specific.md)
# ═══════════════════════════════════════════════════════════════════════════

def wipe_character_memory(character_name: str) -> Dict[str, Any]:
    """Wipes ALL derived memory artifacts of one character — the admin test
    tool for the consolidation pipeline (watch it rebuild from a clean slate).

    Thin adapter: the wipe itself is ``character_reset.reset_character`` at
    scope ``memory``, the SAME implementation the import's re-init uses at
    scope ``reinit``. There is exactly one store list (``character_reset.STORES``);
    a new per-character table is added there, not in two divergent wipes.

    Scope ``memory`` covers the whole day timeline the character page shows —
    memories, summaries (dailies + weekly/season rollups), diary entries,
    thoughts, mood/state/evolution history, the storyteller action log — plus
    the day-consolidation cursor + sleep flags. Correspondence
    (``chat_messages``) and the shared room record (``utterances``/``scenes``)
    stay; see ``character_reset.KEPT``.

    A dormant character exists and can be wiped (a dormant leader's mind is
    its body's memory too); on a linked body the mind stays (ruling R3).
    """
    # Existence check via the character LIST — get_character_profile returns
    # a default profile for unknown names (ghost-character pitfall).
    from app.models.character import list_existing_characters
    if character_name not in list_existing_characters():
        raise HTTPException(status_code=404,
                            detail=f"Character '{character_name}' not found")

    from app.core.character_reset import SCOPE_MEMORY, reset_character
    return reset_character(character_name, scope=SCOPE_MEMORY)


def fresh_start_character(character_name: str, intro_text: str = "") -> Dict[str, Any]:
    """Game-Admin "Fresh start" for an EXISTING character: the same re-init the
    character import runs in fresh mode, in place, plus the one intro memory.

    Identity stays (profile, authored soul files, outfits, inventory, manual
    secrets, routine, gallery); everything the character lived through in this
    world goes — see ``character_reset`` scope ``reinit``. The result carries
    the per-store counts, ``errors`` and the scope description (``mode_doc``).

    A dormant LEADER is refused with 409 ("revert first"); a linked body
    keeps its leader's mind and gets no intro memory (ruling R3).
    """
    from app.models.character import list_existing_characters
    if character_name not in list_existing_characters():
        raise HTTPException(status_code=404,
                            detail=f"Character '{character_name}' not found")

    from app.core.character_reset import (SCOPE_REINIT, describe_scope,
                                          reset_character, seed_intro_memory)
    try:
        result = reset_character(character_name, scope=SCOPE_REINIT)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    try:
        result["intro_memory"] = seed_intro_memory(character_name, intro_text)
    except Exception as e:
        result["intro_memory"] = None
        result["errors"].append({"store": "intro_memory", "error": str(e)})
    result["mode_doc"] = describe_scope(SCOPE_REINIT)
    return result


def build_stat_history(character_name: str, limit: int = 50, *,
                       include_rule_details: bool = False) -> dict:
    """Return the newest effects rows with recorded causes, game stamps and labels."""
    import json
    from app.core.db import get_connection
    from app.core.stat_rules import describe_source
    from app.core.stat_influence import project_stat_metadata
    rows = get_connection().execute(
        "SELECT id, ts, game_ts, state_json FROM state_history "
        "WHERE character_name=? AND json_valid(state_json) "
        "AND json_extract(state_json, '$.type')='effects' "
        "ORDER BY ts DESC, id DESC LIMIT ?", (character_name, limit)).fetchall()
    result = []
    for row in rows:
        state = json.loads(row['state_json'])
        metadata = project_stat_metadata(
            state.get('metadata') or {}, include_rule_details=include_rule_details)
        source = metadata.get('source') or state.get('value') or ''
        entry = {'id': row['id'], 'ts': row['ts'], 'game_ts': row['game_ts'],
                 'game_label': game_label(row['game_ts'] or ''),
                 'source': source, 'label': describe_source(source, metadata),
                 'changes': metadata.get('changes') or {}}
        if 'parts' in metadata:
            entry['parts'] = metadata['parts']
            entry['stat_labels'] = {
                key: describe_source(source, metadata, stat=key)
                for key in entry['changes']
            }
        if 'cause' in metadata:
            entry['cause'] = metadata['cause']
        if include_rule_details and 'event_id' in metadata:
            entry['event_id'] = metadata['event_id']
        result.append(entry)
    return {'rows': result}


# ---------------------------------------------------------------------------
# Gallery image -> video (Game-Admin gallery "Generate video")
# ---------------------------------------------------------------------------

_STILL_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")


def gallery_still_path(character_name: str, image_name: str):
    """The resolved path of one still in a character's gallery — a plain file
    name (no directory part, no hidden file), an image suffix, inside the
    character's images directory, and present. 400 for a name that is not
    one, 404 when the file is missing."""
    from pathlib import Path
    from app.models.character import get_character_images_dir, get_user_characters_dir
    name = (image_name or "").strip()
    if (not name or name != Path(name).name or name.startswith(".")
            or "\\" in name or Path(name).suffix.lower() not in _STILL_SUFFIXES):
        raise HTTPException(status_code=400, detail=f"Invalid image name: {image_name}")
    try:
        images_dir = get_character_images_dir(character_name).resolve()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    root = get_user_characters_dir().resolve()
    path = (images_dir / name).resolve()
    if root not in images_dir.parents or path.parent != images_dir:
        raise HTTPException(status_code=400, detail=f"Invalid image name: {image_name}")
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"Image not found: {image_name}")
    return path


def _parse_dialog_loras(raw: Any) -> List[Dict[str, Any]]:
    """The dialog's LoRA slots as [{name, strength}] — empty/"None" slots
    dropped, a strength that is no number becomes 1.0."""
    loras: List[Dict[str, Any]] = []
    for entry in (raw or []) if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name or name == "None":
            continue
        try:
            strength = float(entry.get("strength", 1.0))
        except (TypeError, ValueError):
            strength = 1.0
        loras.append({"name": name, "strength": strength})
    return loras


def start_gallery_animation(character_name: str, image_name: str,
                            data: Dict[str, Any]) -> Dict[str, Any]:
    """Animate one still of a character's gallery into a video — the
    Game-Admin gallery's "Generate video".

    Body: ``prompt`` (motion prompt, required), optional ``service`` (an
    explicit video backend: exactly that one, no fallback; absent = the
    "video" chain of the image routing), ``loras`` ([{name, strength}]) and
    ``seconds``. Everything that can be refused is refused HERE, before a
    track or a thread exists: the world's media switch
    (``MediaGenerationDisabled`` -> 409), the image name (400/404), an empty
    prompt (422), an unavailable explicit backend (503) and a LoRA the
    library does not associate with it (400).

    The render is the ``video_character`` hub operation of the video skill,
    so the MP4 lands exactly where the skill puts it: ``{stem}.mp4`` next to
    the still (the gallery's ``image_videos``), with ``animate_*`` meta on
    the image. Returns ``{status, image, video, track_id}``.
    """
    from app.imagegen.base import MediaGenerationDisabled, media_generation_enabled
    from app.core.explicit_backend import require_explicit_backend
    if not media_generation_enabled():
        raise MediaGenerationDisabled("Media generation is disabled for this world")
    from app.core.variant_gate import require_active
    require_active(character_name)
    image_path = gallery_still_path(character_name, image_name)
    prompt = str(data.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(status_code=422, detail="No prompt given")
    # A JSON null service means "Auto" (routed), like an absent one.
    service = str(data.get("service") or "").strip()
    try:
        seconds = int(data.get("seconds") or 0)
    except (TypeError, ValueError):
        seconds = 0
    loras = _parse_dialog_loras(data.get("loras"))
    if service:
        from app.core.lora_library import LoraNotAllowedError, assert_loras_allowed
        picked = require_explicit_backend(service, media="video")
        try:
            assert_loras_allowed(picked, loras)
        except LoraNotAllowedError as e:
            raise HTTPException(status_code=400, detail=str(e))

    from app.core.task_queue import get_task_queue
    tq = get_task_queue()
    track_id = tq.track_start("image_animate", "Animate gallery image",
                              agent_name=character_name, provider=service,
                              start_running=False)
    video_filename = f"{image_path.stem}.mp4"
    inputs = {
        "source": str(image_path), "prompt": prompt, "service": service,
        "loras": loras, "seconds": seconds or None, "character": character_name,
        "image_filename": image_path.name, "video_filename": video_filename,
        "fail_message": (f"Animation failed on '{service}' (no automatic fallback)"
                         if service else
                         "Animation failed — no backend of the video chain rendered"),
    }

    def _run() -> None:
        tq.track_activate(track_id)
        try:
            # EXACTLY ONE queue entry, made by generate_video on the video
            # backend's own channel — this thread only waits for it (a submit
            # from here would nest inside a GPU worker and deadlock).
            from app.skills.animate import run_video_op
            result = run_video_op(
                "video_character", f"video:character:{character_name}:{video_filename}",
                inputs, label="Animate gallery image", track_id=track_id)
            tq.track_finish(track_id, error="" if result.get("ok")
                            else str(result.get("error") or "Animation failed"))
        except Exception as e:
            logger.error("Gallery animation of %s/%s failed: %s",
                         character_name, image_path.name, e)
            tq.track_finish(track_id, error=str(e))

    import threading
    threading.Thread(target=_run, daemon=True).start()
    return {"status": "started", "image": image_path.name, "video": video_filename,
            "track_id": track_id}


def suggest_gallery_animate_prompt(character_name: str, image_name: str,
                                   data: Dict[str, Any]) -> str:
    """A motion prompt for one gallery still (the animate dialog's
    "Suggest"): the image analysis stored on the image — produced by the
    vision LLM and stored when missing — through the ``animation_prompt``
    template. ``system_prompt`` in the body replaces the template's system
    part. Raises ``ValueError`` when no image analysis can be had."""
    from app.models.character import add_character_image_metadata, get_single_image_meta
    image_path = gallery_still_path(character_name, image_name)
    analysis = str((get_single_image_meta(character_name, image_path.name) or {})
                   .get("image_analysis") or "").strip()
    if not analysis:
        from app.imagegen.service import get_image_service
        analysis = (get_image_service()._generate_image_analysis(
            str(image_path), character_name) or "").strip()
        if analysis:
            add_character_image_metadata(character_name, image_path.name,
                                         {"image_analysis": analysis})
    if not analysis:
        raise ValueError("No image analysis available")
    from app.core.llm_router import llm_call
    from app.core.prompt_templates import render_task
    default_system, user_prompt = render_task("animation_prompt", image_analysis=analysis)
    response = llm_call(
        task="instagram_caption",
        system_prompt=str(data.get("system_prompt") or "").strip() or default_system,
        user_prompt=user_prompt, agent_name=character_name)
    return (response.content or "").strip().strip('"').strip("'")
