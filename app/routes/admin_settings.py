"""Admin Settings Routes — JSON-based configuration management."""
import asyncio
import json
import os
import tempfile
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile, File, Query
from fastapi.responses import HTMLResponse
from typing import Any, Dict, List, Tuple
import httpx

from app.core.log import get_logger
from app.core import config, config_admin, config_scope
from app.core.auth_dependency import require_admin

from app.core.timeutils import parse_iso, utc_now, utc_now_iso

logger = get_logger("admin_settings")

router = APIRouter(prefix="/admin", tags=["admin-settings"],
                   dependencies=[Depends(require_admin)])


# ── API Endpoints ──

@router.get("/settings", response_class=HTMLResponse)
def settings_page():
    """Serve the admin settings HTML page."""
    return HTMLResponse(
        content=_build_settings_html(),
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"})


@router.get("/world-name")
def world_name(user=Depends(require_admin)):
    """Return the active world name (= storage dir basename) so the admin
    UI can display which world it's actually configuring. Prevents the
    "I just saved Hotopia data into anima-dome" footgun where a stale
    browser tab carries form state across world boundaries.
    """
    from app.core.paths import get_storage_dir
    return {"world": get_storage_dir().name}


@router.get("/users", response_class=HTMLResponse)
def users_page():
    """Serve the user-management HTML page."""
    return HTMLResponse(
        content=_build_users_html(),
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@router.get("/llm-stats", response_class=HTMLResponse)
def llm_stats_page():
    """Serve the LLM-Stats admin HTML page (read-only report)."""
    return HTMLResponse(
        content=_build_llm_stats_html(),
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@router.get("/llm-stats/data")
def llm_stats_data(
                   request: Request,
                   user=Depends(require_admin)):
    """Aggregated LLM call statistics for the admin statistics tab.

    Query parameters:
        from, to     : ISO timestamps (inclusive). Default: last 24 hours.
        agents       : Comma-separated agent names. Default: all.
        group_by_agent : "1" = per (task, model, provider, agent),
                         otherwise (default) = per (task, model, provider).
        task         : Optional task filter (substring match).

    Response:
        {
            "from": iso, "to": iso,
            "agents": [all distinct agent names in the time range],
            "rows": [{
                task, model, provider, agent_name,
                calls, avg_duration, min_duration, max_duration, p90_duration,
                avg_in_tokens, avg_out_tokens, avg_total_tokens,
                max_in_tokens, max_total_tokens, avg_max_tokens
            }, ...]
        }
    """
    from datetime import datetime, timedelta
    from app.core.db import get_connection

    qp = request.query_params
    to_str = qp.get("to") or ""
    from_str = qp.get("from") or ""
    if not to_str:
        to_str = utc_now_iso()
    if not from_str:
        # Default window: last 24 hours
        try:
            to_dt = parse_iso(to_str)
        except Exception:
            to_dt = utc_now()
        from_str = (to_dt - timedelta(hours=24)).isoformat(timespec="seconds")

    agents_raw = (qp.get("agents") or "").strip()
    selected_agents = [a.strip() for a in agents_raw.split(",") if a.strip()] if agents_raw else []
    group_by_agent = qp.get("group_by_agent") in ("1", "true", "yes", "on")
    task_filter = (qp.get("task") or "").strip().lower()

    conn = get_connection()

    where = ["ts >= ?", "ts <= ?"]
    params: list = [from_str, to_str]
    if selected_agents:
        placeholders = ",".join(["?"] * len(selected_agents))
        where.append(f"agent_name IN ({placeholders})")
        params.extend(selected_agents)

    sql = (
        "SELECT task, model, provider, agent_name, "
        "       in_tokens, out_tokens, max_tokens, duration_s "
        "FROM llm_call_stats "
        f"WHERE {' AND '.join(where)} "
        "ORDER BY ts DESC "
        "LIMIT 100000"
    )
    cur = conn.execute(sql, params)
    raw_rows = cur.fetchall()

    # Read distinct agents in the time range without the other filters,
    # so the dropdown keeps its full list when filters change.
    agents_sql = (
        "SELECT DISTINCT agent_name FROM llm_call_stats "
        "WHERE ts >= ? AND ts <= ? AND agent_name != '' "
        "ORDER BY agent_name COLLATE NOCASE"
    )
    agents_cur = conn.execute(agents_sql, [from_str, to_str])
    agents_list = [r[0] for r in agents_cur.fetchall()]

    # Aggregate in Python for flexibility and p90 without window functions.
    buckets: Dict[tuple, Dict[str, list]] = {}
    for r in raw_rows:
        task, model, provider, agent, in_tok, out_tok, max_tok, dur = r
        if task_filter and task_filter not in (task or "").lower():
            continue
        if group_by_agent:
            key = (task, model, provider or "", agent or "")
        else:
            key = (task, model, provider or "", "")
        b = buckets.setdefault(key, {
            "durations": [], "in_tokens": [], "out_tokens": [],
            "max_tokens": [],
        })
        b["durations"].append(float(dur))
        b["in_tokens"].append(int(in_tok))
        b["out_tokens"].append(int(out_tok))
        if max_tok:
            b["max_tokens"].append(int(max_tok))

    def _p90(vals: list) -> float:
        if not vals:
            return 0.0
        s = sorted(vals)
        idx = max(0, int(len(s) * 0.9) - 1)
        return s[min(idx, len(s) - 1)]

    rows_out = []
    for (task, model, provider, agent), b in buckets.items():
        durs = b["durations"]
        ins = b["in_tokens"]
        outs = b["out_tokens"]
        mxs = b["max_tokens"]
        n = len(durs)
        totals = [a + bb for a, bb in zip(ins, outs)]
        rows_out.append({
            "task": task,
            "model": model,
            "provider": provider,
            "agent_name": agent,
            "calls": n,
            "avg_duration": round(sum(durs) / n, 2) if n else 0.0,
            "min_duration": round(min(durs), 2) if n else 0.0,
            "max_duration": round(max(durs), 2) if n else 0.0,
            "p90_duration": round(_p90(durs), 2),
            "avg_in_tokens": int(sum(ins) / n) if n else 0,
            "avg_out_tokens": int(sum(outs) / n) if n else 0,
            "avg_total_tokens": int(sum(totals) / n) if n else 0,
            "max_in_tokens": max(ins) if ins else 0,
            "max_total_tokens": max(totals) if totals else 0,
            "avg_max_tokens": int(sum(mxs) / len(mxs)) if mxs else 0,
        })

    rows_out.sort(key=lambda x: (-x["calls"], x["task"], x["model"]))

    return {
        "from": from_str,
        "to": to_str,
        "agents": agents_list,
        "group_by_agent": group_by_agent,
        "rows": rows_out,
    }


# Prompt block keys a filter can selectively suppress — matching the
# *_block context keys in app/core/thought_context.py.
_PROMPT_FILTER_BLOCK_KEYS = [
    "inbox_block", "events_block", "assignments_block", "general_task",
    "outfit_decision_block", "quest_block",
    "retrospective_block", "skill_context_blocks", "effects_block",
    "recent_chat_block", "outfit_self_block", "outfit_avatar_block",
    "room_items_block", "inventory_block", "present_people_block",
    "elsewhere_block", "activity_hint_block", "daily_schedule_block",
]


def _prompt_filter_block_keys() -> List[str]:
    """Prompt blocks that states may hide; skills are blocked through rules."""
    return list(_PROMPT_FILTER_BLOCK_KEYS)


def _validate_field_overrides(raw: Any) -> Dict[str, str]:
    """``{key: value}`` of a state's field overrides, checked against the
    overridable template fields and their options — 400 otherwise."""
    from app.models.character_template import state_override_fields
    if not isinstance(raw, dict):
        raise HTTPException(status_code=400, detail="field_overrides must be an object {field: value}")
    fields = {f["key"]: {o["value"] for o in f["options"]} for f in state_override_fields()}
    for key, value in raw.items():
        if key not in fields:
            raise HTTPException(status_code=400, detail=f"field_overrides: {key!r} is no overridable field")
        if not isinstance(value, str) or value not in fields[key]:
            raise HTTPException(status_code=400,
                                detail=f"field_overrides: {value!r} is no option of {key!r}")
    return dict(raw)


_MASKABLE_FILTER_FIELDS = ("icon", "label", "condition", "drop_blocks",
                           "prompt_modifier", "image_modifier", "bone_pose", "stat_boosts",
                           "field_overrides", "locomotion")


def _clip_kinds_or_empty() -> List[str]:
    """The shared clip library's kinds; an unreadable library offers none."""
    try:
        from app.core.animation_clips import clip_kinds
        return clip_kinds()
    except Exception as e:
        logger.debug("clip kinds unavailable: %s", e)
        return []


@router.get("/prompt-filters/data")
def prompt_filters_data(user=Depends(require_admin)):
    """Return merged prompt filters from the shared baseline and world overlay.

    Each entry has a ``source`` field: "shared" / "world". For ids present
    in both layers, the world entry wins with source="world override".

    An override entry also carries ``masked_fields``: the fields the shared
    baseline fills and the world row leaves empty. The overlay REPLACES the
    whole entry by id (no deep merge, deliberately), so such a row silently
    hides shared content — an imported states.zip from before the shared
    icons existed swallows exactly those icons (finding B10). The UI needs to
    see it to offer "Reset to shared".
    """
    from app.core.prompt_filters import _load_shared, _load_world

    shared = {(e.get("id") or "").strip(): e
              for e in _load_shared() if e.get("id")}
    world = {(e.get("id") or "").strip(): e
             for e in _load_world() if e.get("id")}

    # Validate condition references with the SAME resolvers as live evaluation.
    from app.core.activity_engine import validate_condition_references

    out = []
    seen_ids = set()

    def _finish(entry: Dict[str, Any]) -> Dict[str, Any]:
        entry["warnings"] = validate_condition_references(entry.get("condition") or "")
        return entry

    for fid, e in shared.items():
        if fid in world:
            entry = dict(world[fid])
            entry["source"] = "world override"
            entry["masked_fields"] = [f for f in _MASKABLE_FILTER_FIELDS
                                      if e.get(f) and not entry.get(f)]
        else:
            entry = dict(e)
            entry["source"] = "shared"
        seen_ids.add(fid)
        out.append(_finish(entry))
    for fid, e in world.items():
        if fid in seen_ids:
            continue
        entry = dict(e)
        entry["source"] = "world"
        out.append(_finish(entry))

    # Stats and flags are NOT hardcoded — the stat keys come from the world's
    # character templates, the flags from the plugin registry (same sources
    # as the help panel's __STATS__/__FLAGS__ placeholders).
    try:
        from app.core.stat_hints import get_all_stat_keys
        _keys = get_all_stat_keys()
    except Exception:
        _keys = []
    _stats_line = (", ".join(f"{k}>N" for k in _keys[:6])
                   if _keys else "stat>N (from the character template)")
    try:
        from app.plugins.registry import flag_specs
        _flags = sorted({s.flag for s in flag_specs()} | {"is_sleeping"})
    except Exception:
        _flags = ["is_sleeping"]
    _flags_line = ", ".join(_flags[:8])

    from app.models.character_template import state_override_fields
    return {
        "filters": out,
        "stat_keys": _keys,
        # Character fields a state may override (template ``state_override``),
        # with their options — the "Field overrides" editor offers exactly these.
        "override_fields": state_override_fields(),
        # The clip kinds the shared library holds right now — the choices of
        # the "Walk/Run animation override" selects (``locomotion``).
        "clip_kinds": _clip_kinds_or_empty(),
        "block_keys": _prompt_filter_block_keys(),
        "condition_hint": (
            "Filter id ALWAYS triggers when present as a tag in the profile (apply_condition). "
            "condition:<this-id> is therefore redundant here. This expression triggers ADDITIONALLY:\n"
            f"Status: {_stats_line}\n"
            f"State flags: {_flags_line}\n"
            "Time: alone, night, day\n"
            "Presence: present:Name (same room as Name)\n"
            "Relationship: relationship:Name>N, romantic:Name>N (Name or 'any')\n"
            "Mood: mood:happy\n"
            "Other condition: condition:<tag>\n"
            "Current activity: current_activity:cooking\n"
            "Daily schedule: schedule:sleeping, schedule:awake, schedule:<activity>\n"
            "Item: has_item:<item-id> (real id, not the example)\n"
            "Combination: AND / OR / NOT"
        ),
    }


@router.get("/prompt-filters/validate")
def prompt_filters_validate(condition: str = "", user=Depends(require_admin)):
    """Validate an editor condition using the runtime validation function."""
    from app.core.activity_engine import validate_condition_references
    return {"warnings": validate_condition_references(condition or "")}


# Context-sensitive editor help for the Game Admin help panel.
# Each field/context has a topic key selected when the editor focuses it.
_HELP_TOPICS: Dict[str, Dict[str, Any]] = {
    "condition": {
        "title": "Condition syntax",
        "intro": "Filter id triggers via the profile tag (condition:<this-id> is redundant). This expression triggers ADDITIONALLY:",
        "items": [
            # The endpoint fills stat values from character templates.
            {"code": "__STATS__", "text": "Status values (from the character template, e.g. stat>N / <N / =N)"},
            {"code": "__FLAGS__", "text": "State flags (declared by skill packages; true while set)"},
            {"code": "gender=male, template!=human-roleplay", "text": "Profile field equals / differs (string compare, any top-level profile field)"},
            {"code": "is_male, is_female", "text": "Shorthand for gender=male / gender=female"},
            {"code": "alone, night, day", "text": "Time / presence (day/night accept +/-minutes)"},
            {"code": "at_home", "text": "At the configured home; an offmap home requires no location and no metre position"},
            {"code": "offmap", "text": "No current location and no metre position"},
            {"code": "travelling", "text": "A journey is in progress"},
            {"code": "location_danger>N / <N / =N", "text": "Danger level of the character's own current location (0 without one)"},
            {"code": "state:<id>", "text": "Enabled state active by profile tag or expression. Use a block rule with target Skill to disable selected skills"},
            {"code": "present:Name", "text": "Name is in the same room"},
            {"code": "npc_present", "text": "Any non-avatar character is here"},
            {"code": "relationship:Name>N, romantic:Name>N", "text": "Name or 'any'"},
            {"code": "mood:happy", "text": "Current mood"},
            {"code": "condition:<tag>", "text": "Another active condition tag"},
            {"code": "current_activity:cooking", "text": "Current activity"},
            {"code": "schedule:sleeping / awake / <activity>", "text": "Daily schedule"},
            {"code": "has_item:<item-id>", "text": "Character owns the item (real id)"},
            {"code": "room_has_item:<item-id>", "text": "The current room contains the item"},
            {"code": "has_secret", "text": "Character has an unrevealed secret"},
            {"code": "AND / OR / NOT", "text": "Combine expressions"},
        ],
    },
    "image_modifier": {
        "title": "Image modifier",
        "intro": "One directive per line — applied to ordinary scene, character, pose and profile/expression images while the state is active. Mesh-input images remain neutral:",
        "items": [
            {"code": "flushed cheeks, glassy eyes", "text": "Plain text: appended to the description"},
            {"code": "neat hair -> messy tousled hair", "text": "Replacement: rewrites a matching fragment of the description (case-insensitive; '→' works too). Works on body-slot fragments as well"},
        ],
    },
    "romantic_interests": {
        "title": "Romantic interests",
        "intro": "Free text. When the attraction package is installed it is matched against OTHER characters' appearance to gate romantic potential. Understood cues:",
        "items": [
            # Filled dynamically from the attraction package's provider; this
            # fallback shows when no attraction package is installed.
            {"text": "Any free text works. Install the attraction package to enable preference matching against appearance/anatomy."},
        ],
    },
    "prompt_modifier": {
        "title": "Prompt modifier placeholders",
        "intro": "Text added to the character's prompt when the filter triggers. Placeholders:",
        "items": [
            {"code": "{avatar}", "text": "The world avatar (player-controlled character)."},
            {"code": "{giver}", "text": "Who handed over the item that applied this condition (source_character); falls back to the avatar."},
        ],
    },
    "imagegen_target": {
        "title": "Render target (match)",
        "intro": "A match glob resolving to an image backend (by availability + cost):",
        "items": [
            {"code": "LocalAI-Flux", "text": "A specific image backend (exact name or glob)"},
            {"code": "*", "text": "Any available backend"},
        ],
    },
    "image_prompt": {
        "title": "Image prompt",
        "intro": "Describes the scene to render. HOW you phrase it depends on the use-case's image family (not copied — these are styles, not tokens):",
        "items": [
            {"code": "natural", "copy": False, "text": "Flowing prose / full sentences — for Flux / Qwen."},
            {"code": "keywords", "copy": False, "text": "Comma-separated tags — for Z-Image / SD."},
            {"text": "Style and negative prompts come from the use-case, not from this field."},
        ],
    },
    "surface_prompt": {
        "title": "Surface texture prompt",
        "intro": "A surface is a MATERIAL, not a scene — it gets tiled across the ground, so anything that betrays a camera repeats visibly:",
        "items": [
            {"code": "seamless, top-down, even lighting", "copy": False,
             "text": "What every surface prompt needs. Perspective, a vignette, drop shadows or a horizon turn into a visible grid once tiled."},
            {"text": "Description = what the material is. It is composed into the final prompt below and stored, so a new version regenerates from it."},
            {"text": "Final prompt = use-case style + description, complete. Edit it and exactly that is sent — the description stays as it was."},
            {"text": "The id never appears in a prompt. Rename the material freely; the id stays what the terrain field and the stored floor kinds point at."},
        ],
    },
    "effects_syntax": {
        "title": "Effects",
        "intro": "One effect per line. Applied when the item is consumed:",
        "items": [
            {"code": "__STAT_CHANGES__", "text": "Change a template stat by +/- value"},
            {"code": "mood_influence: happy", "text": "Nudge the mood"},
            {"code": "apply_condition: charmed", "text": "Set a condition tag (filter id)"},
            {"code": "condition_duration_hours: 2", "text": "How long that condition lasts before it expires"},
        ],
    },
    "schedule_detail": {
        "title": "Trigger detail",
        "intro": "Meaning depends on the chosen trigger:",
        "items": [
            {"code": "30", "text": "Interval / delay in minutes"},
            {"code": "03:00", "text": "Daily time (HH:MM)"},
        ],
    },
    "llm_task": {
        "title": "LLM task",
        "intro": "Routing key — maps to a provider+model under LLM Routing.",
        "items": [
            {"code": "chat_stream, intent, consolidation, image_recognition",
             "text": "Common task keys (the full list is the Tasks page under LLM Routing)"},
        ],
    },
    "influence": {
        "title": "RP influence",
        "intro": "Multiply a stat change already recognized by the chat LLM; this rule creates no base effect.",
        "items": [
            {"text": "Actor is the person whose delivered action caused the change. Recipient is the person whose stat changes. Any character leaves that role unbound; it does not create an aura or affect passive listeners."},
            {"text": "Stat selects a value declared by a character template. Only eligible recipients with that value can be affected."},
            {"text": "Direction checks the original LLM delta: Increase is positive, Decrease is negative, Both accepts either sign."},
            {"code": "3 × 2 = 6", "text": "Factor must be a finite number from 0.1 to 5. One is neutral; below one dampens the change. The chat-hour budget limits the original base delta first. Matching factors multiply (product limited to 0.1–5) and apply afterward, followed by rounding and the 0–100 clamp. Amplified changes can exceed the base budget."},
            {"text": "Actor condition, recipient condition and every pair condition must all match. No pair condition means no attraction requirement."},
        ],
    },
    "influence_pair": {
        "title": "Influence pair conditions",
        "intro": "These conditions refer to the actual actor and recipient of the same delivered action. All rows must match.",
        "items": [
            {"text": "Pair relationship strength checks only this pair's relationship strength from 0 to 100. Choose >, < or = and a threshold. A missing relationship counts as 0; unreadable or missing stored values cannot grant influence."},
            {"text": "Recipient → actor means the recipient finds the actor attractive. Actor → recipient checks the opposite direction; neither implies the other."},
            {"text": "Directed attraction uses the observer's romantic interests through the optional attraction capability. If that capability is unavailable, the condition does not match. Attraction is not consent."},
            {"text": "Remove a row if it is not required. Encouragement can affect a stat without any romantic condition."},
        ],
    },
}


@router.get("/help-topics")
def help_topics(user=Depends(require_admin)):
    """Return context-sensitive help topics.

    Fill ``__STATS__`` with actual stat keys from the world's character
    templates; these can vary by world and template.
    """
    import copy as _copy
    topics = _copy.deepcopy(_HELP_TOPICS)
    for role in ("actor", "recipient"):
        topics[f"influence_{role}_condition"] = {
            "title": f"Influence: {role} condition",
            "intro": f"Evaluated against the {role}, not the other person. Empty means always. This condition gates the multiplier; it does not generate a stat change.",
            "items": [
                {"text": "Use the profile fields, stat keys, flags and current context of this role. For example, gender=male checks this person's gender. Use the pair-condition rows for the relationship or directed attraction between the two people."},
                {"text": "Actor condition, recipient condition and all pair conditions must match. Unknown expressions, unavailable references, missing values, cyclic state references and read errors never grant influence, including under NOT or OR. Do not use placeholders or parentheses."},
                *topics["condition"]["items"],
            ],
        }
    try:
        from app.core.stat_hints import get_all_stat_keys
        keys = get_all_stat_keys()
        stat_code = ", ".join(f"{k}>N" for k in keys[:6]) if keys else "stat>N (e.g. value>50)"
        change_code = ", ".join(f"{k}_change: +N" for k in keys[:4]) if keys else "stat_change: +/-N"
        repl = {"__STATS__": stat_code, "__STAT_CHANGES__": change_code}
        try:
            from app.plugins.registry import flag_specs
            _flags = sorted({s.flag for s in flag_specs()} | {"is_sleeping"})
            repl["__FLAGS__"] = ", ".join(_flags[:8]) if _flags else "is_sleeping"
        except Exception:
            repl["__FLAGS__"] = "is_sleeping"
        for topic in topics.values():
            for it in topic.get("items", []):
                if it.get("code") in repl:
                    it["code"] = repl[it["code"]]
    except Exception as _se:
        logger.debug("Dynamic stat keys for help topics failed: %s", _se)
    # Romantic-interests help: filled by the attraction package's provider
    # (package-aware — anatomy phrases only when those packages are loaded).
    try:
        from app.core.hooks import get_provider
        fn = get_provider("romantic_interests_help")
        if fn is not None and "romantic_interests" in topics:
            items = fn()
            if items:
                topics["romantic_interests"]["items"] = items
    except Exception as _re:
        logger.debug("romantic_interests help provider failed: %s", _re)
    return {"topics": topics}


@contextmanager
def _prompt_filters_txn():
    """Serializes every writer of the prompt-filter STORE (both halves).

    A filter lives in one of two places — the shared baseline JSON file and
    the per-world overlay table — and ``/prompt-filters/{id}/move`` reads BOTH
    and then writes one and deletes from the other. A save or a delete landing
    inside that window either gets moved along by mistake or resurrects an
    overlay row the move has just removed. Since these bodies run in the
    threadpool (2026-08-24) the event loop no longer keeps them apart.

    ONE key for the whole store (the shared file's path): filter edits are
    rare admin clicks, and a per-id lock would not cover the move's two-store
    read at all.
    """
    from app.core.keyed_lock import keyed_lock
    from app.core.prompt_filters import _SHARED_FILE
    with keyed_lock("prompt_filters", str(_SHARED_FILE)):
        yield


def _write_shared_filters(filters: List[Dict[str, Any]]) -> None:
    """ATOMIC write of the shared baseline — temp file, then rename.

    The previous ``write_text`` truncated the file first, so a crash or a
    concurrent reader could see half a document — and an unreadable baseline
    silently degrades every prompt that relies on a filter. ``os.replace`` is
    atomic within a filesystem, hence the temp file in the SAME directory. Its
    permissions are carried over from the file being replaced — ``mkstemp``
    creates 0600, and the baseline is a tracked repo file whose mode must not
    change under an edit.
    """
    from app.core.prompt_filters import _SHARED_FILE
    _SHARED_FILE.parent.mkdir(parents=True, exist_ok=True)
    mode = _SHARED_FILE.stat().st_mode & 0o777 if _SHARED_FILE.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=str(_SHARED_FILE.parent), suffix=".json.tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"filters": filters}, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, mode)
        os.replace(tmp, str(_SHARED_FILE))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@router.post("/prompt-filters/save")
async def prompt_filters_save(request: Request, user=Depends(require_admin)):
    """Upsert a filter in the world prompt_filters table.

    Body: {id, condition, label, drop_blocks: [...], prompt_modifier,
           icon, image_modifier, bone_pose, stat_boosts, field_overrides,
           locomotion: {walk?, run?} (clip kinds, empty = none), enabled}.
    An id also present in shared/prompt_filters/filters.json creates an
    override; otherwise this creates a new world-only filter.
    """

    body = await request.json()
    return await asyncio.to_thread(_prompt_filters_save_sync, user, body)


def _prompt_filters_save_sync(user, body: Any):
    """The blocking body of ``prompt_filters_save`` — runs in the threadpool.

    Serialized against the move/delete of the same store (``_prompt_filters_txn``).
    """
    import json as _json
    from app.core.db import transaction
    fid = (body.get("id") or "").strip()
    condition = (body.get("condition") or "").strip()
    label = (body.get("label") or "").strip()
    drop_blocks = body.get("drop_blocks") or []
    prompt_modifier = (body.get("prompt_modifier") or "").strip()
    icon = (body.get("icon") or "").strip()
    image_modifier = (body.get("image_modifier") or "").strip()
    from app.core.prompt_filters import validate_bone_pose
    try:
        bone_pose = validate_bone_pose(body.get("bone_pose", {}))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from app.core.stat_hints import get_all_stat_keys
    stat_boosts = body.get("stat_boosts", {})
    known_stats = set(get_all_stat_keys())
    if not isinstance(stat_boosts, dict) or any(
        key not in known_stats or type(amount) is not int or not -200 <= amount <= 200
        for key, amount in stat_boosts.items()
    ):
        raise HTTPException(status_code=400, detail="stat_boosts must map known stats to integers from -200 to 200")
    field_overrides = _validate_field_overrides(body.get("field_overrides", {}))
    from app.core.prompt_filters import validate_locomotion
    try:
        locomotion = validate_locomotion(body.get("locomotion", {}))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    enabled = bool(body.get("enabled", True))

    if not fid:
        raise HTTPException(status_code=400, detail="id required")
    # The profile tag triggers the filter id. A condition is an optional
    # additional stat/composite trigger.
    if not isinstance(drop_blocks, list):
        raise HTTPException(status_code=400,
                             detail="drop_blocks must be a list")
    valid = set(_prompt_filter_block_keys())
    drop_blocks = [b for b in drop_blocks if b in valid]

    with _prompt_filters_txn(), transaction() as conn:
        row = conn.execute("SELECT meta FROM prompt_filters WHERE id=?", (fid,)).fetchone()
        meta = _json.loads(row[0] or "{}") if row else {}
        meta["stat_boosts"] = stat_boosts
        meta["field_overrides"] = field_overrides
        meta["locomotion"] = locomotion
        conn.execute("""
            INSERT INTO prompt_filters (id, condition, label, drop_blocks,
                                        prompt_modifier, enabled, meta,
                                        icon, image_modifier, bone_pose)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                condition=excluded.condition,
                label=excluded.label,
                drop_blocks=excluded.drop_blocks,
                prompt_modifier=excluded.prompt_modifier,
                enabled=excluded.enabled,
                meta=excluded.meta,
                icon=excluded.icon,
                image_modifier=excluded.image_modifier,
                bone_pose=excluded.bone_pose
        """, (fid, condition, label,
              _json.dumps(drop_blocks, ensure_ascii=False),
              prompt_modifier, 1 if enabled else 0, _json.dumps(meta, ensure_ascii=False),
              icon, image_modifier, _json.dumps(bone_pose, ensure_ascii=False)))
    from app.core.prompt_filters import invalidate_filter_snapshot
    invalidate_filter_snapshot()
    return {"status": "ok", "id": fid}


@router.delete("/prompt-filters/{filter_id}")
def prompt_filters_delete(filter_id: str, user=Depends(require_admin)):
    """Remove the world overlay entry for this id.

    A shared baseline entry with the same id becomes active again. A
    world-only entry disappears completely.
    """
    from app.core.db import transaction

    # Same store lock as save/move — a delete landing inside a move's
    # read-write window would be undone by it (or undo it).
    with _prompt_filters_txn(), transaction() as conn:
        conn.execute("DELETE FROM prompt_filters WHERE id=?", (filter_id,))
    from app.core.prompt_filters import invalidate_filter_snapshot
    invalidate_filter_snapshot()
    return {"status": "ok", "id": filter_id}


@router.post("/prompt-filters/{filter_id}/move")
async def prompt_filters_move(filter_id: str, request: Request, user=Depends(require_admin)):
    """Move a prompt-filter between shared baseline and world overlay.

    Body: ``{"target": "shared"|"world"}``.

    target=shared:
      - read the current effective filter (world override wins over shared)
      - write it to ``shared/prompt_filters/filters.json``, replacing the
        existing entry with that id (or appending)
      - delete the world overlay row so the shared entry is now the
        canonical version

    target=world:
      - read the current effective filter (typically from shared)
      - write it as a world overlay row (so it can be edited per-world
        without touching the shared baseline)
      - the shared entry stays put; the world row simply shadows it
    """

    body = await request.json()
    return await asyncio.to_thread(_prompt_filters_move_sync, filter_id, user,
                                   body)


def _prompt_filters_move_sync(filter_id: str, user, body: Any):
    """The blocking body of ``prompt_filters_move`` — runs in the threadpool.

    THE WHOLE MOVE IS ONE TRANSACTION (``_prompt_filters_txn``): it reads both
    stores, writes one of them and deletes from the other, and a save or a
    delete of the same filter landing in between would leave the two halves
    disagreeing. The shared file is written atomically (``_write_shared_filters``).
    """
    import json as _json
    from app.core.db import transaction
    from app.core.prompt_filters import _load_shared, _load_world, _SHARED_FILE
    target = (body.get("target") or "").strip().lower()
    if target not in ("shared", "world"):
        raise HTTPException(status_code=400, detail="target must be 'shared' or 'world'")

    with _prompt_filters_txn():
        # Resolve the canonical filter to move — world override wins over shared.
        world = {(e.get("id") or "").strip(): e for e in _load_world() if e.get("id")}
        shared = {(e.get("id") or "").strip(): e for e in _load_shared() if e.get("id")}
        src = world.get(filter_id) or shared.get(filter_id)
        if not src:
            raise HTTPException(status_code=404, detail="filter not found")

        # Stripping internal-only keys keeps both stores tidy.
        clean = {k: v for k, v in src.items() if k not in ("source", "_origin", "meta")}
        from app.core.prompt_filters import validate_bone_pose
        try:
            clean["bone_pose"] = validate_bone_pose(clean.get("bone_pose", {}))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if target == "shared":
            try:
                existing = _json.loads(_SHARED_FILE.read_text(encoding="utf-8")) if _SHARED_FILE.exists() else {}
            except Exception:
                existing = {}
            filters = list(existing.get("filters") or [])
            replaced = False
            for i, f in enumerate(filters):
                if (f.get("id") or "").strip() == filter_id:
                    filters[i] = clean
                    replaced = True
                    break
            if not replaced:
                filters.append(clean)
            _write_shared_filters(filters)
            with transaction() as conn:
                conn.execute("DELETE FROM prompt_filters WHERE id=?", (filter_id,))
            from app.core.prompt_filters import invalidate_filter_snapshot
            invalidate_filter_snapshot()
            return {"status": "ok", "id": filter_id, "target": "shared"}

        # target == "world": upsert the resolved filter into the world overlay.
        drops = clean.get("drop_blocks") or []
        with transaction() as conn:
            conn.execute(
                """
                INSERT INTO prompt_filters (id, condition, label, drop_blocks,
                                            prompt_modifier, enabled, meta,
                                            icon, image_modifier, bone_pose)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    condition=excluded.condition,
                    label=excluded.label,
                    drop_blocks=excluded.drop_blocks,
                    prompt_modifier=excluded.prompt_modifier,
                    enabled=excluded.enabled,
                    meta=excluded.meta,
                    icon=excluded.icon,
                    image_modifier=excluded.image_modifier,
                    bone_pose=excluded.bone_pose
                """,
                (
                    filter_id,
                    (clean.get("condition") or "").strip(),
                    (clean.get("label") or "").strip(),
                    _json.dumps(drops if isinstance(drops, list) else [], ensure_ascii=False),
                    (clean.get("prompt_modifier") or "").strip(),
                    1 if clean.get("enabled", True) else 0,
                    _json.dumps({"stat_boosts": clean.get("stat_boosts") or {},
                                 "field_overrides": clean.get("field_overrides") or {},
                                 "locomotion": clean.get("locomotion") or {}},
                                ensure_ascii=False),
                    (clean.get("icon") or "").strip(),
                    (clean.get("image_modifier") or "").strip(),
                    _json.dumps(clean.get("bone_pose") or {}, ensure_ascii=False),
                ),
            )
    from app.core.prompt_filters import invalidate_filter_snapshot
    invalidate_filter_snapshot()
    return {"status": "ok", "id": filter_id, "target": "world"}


# ── States (prompt-filters block) Import / Export ──

@router.get("/prompt-filters/export")
def prompt_filters_export(user=Depends(require_admin)):
    """Stream the world-level prompt-filters block as a ZIP."""
    import io as _io
    from fastapi.responses import StreamingResponse
    from app.core.content_io import export_states_to_zip
    zip_bytes = export_states_to_zip()
    return StreamingResponse(
        _io.BytesIO(zip_bytes),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="states.zip"'},
    )


@router.post("/prompt-filters/import")
async def prompt_filters_import(
    file: UploadFile = File(...),
    replace_all: bool = Query(False, description="Wipe existing world filters first"),
    user=Depends(require_admin),
):
    """Import a states ZIP. Default merges; replace_all=true wipes first."""
    from app.core.content_io import import_states_from_zip
    from app.core.upload_limits import max_pack_bytes, read_upload_capped
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Only ZIP files are allowed")
    content = await read_upload_capped(file, max_bytes=max_pack_bytes(),
                                       what="States ZIP")
    try:
        return import_states_from_zip(content, replace_all=replace_all)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/settings/raw")
def settings_raw(response: Response, user=Depends(require_admin)):
    """The instance config, unmasked, with bool/select defaults prefilled.

    World settings are edited in Game-Admin Setup (/admin/world-settings).
    """
    with config._LOCK:
        view = config_admin.layer_view(config_scope.INSTANCE)
        response.headers["X-Config-Revision"] = config_admin.issue_revision(config_scope.INSTANCE)
        return view


@router.get("/settings/media-switch")
def media_switch_get(user=Depends(require_admin)):
    """Return the live instance media master switch."""
    from app.imagegen.base import media_generation_enabled
    return {"enabled": media_generation_enabled()}


def _media_switch_set(body) -> dict:
    """Validate and persist only the media master switch."""
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        raise HTTPException(400, "enabled must be true or false")
    enabled = config_admin.set_media_switch(body["enabled"])
    logger.info("media switch: enabled=%s", enabled)
    return {"enabled": enabled}


@router.post("/settings/media-switch")
async def media_switch_post(request: Request, user=Depends(require_admin)):
    """Save the instance media switch in a worker thread."""
    body = await request.json()
    return await asyncio.to_thread(_media_switch_set, body)


@router.get("/settings/lora-library")
def lora_library_get(user=Depends(require_admin)):
    """Read the instance library independently of settings."""
    from app.core import lora_library
    return {"entries": lora_library.entries()}


def _lora_body(body):
    """Validate entry fields without treating names as filesystem paths."""
    if not isinstance(body, dict):
        raise HTTPException(400, "Expected an entry object")
    for key in ("lora", "rename_to"):
        if key == "lora" or key in body:
            if not isinstance(body.get(key), str) or not body[key].strip():
                raise HTTPException(400, f"{key} must be a non-empty name")
    if "word" in body and not isinstance(body["word"], str):
        raise HTTPException(400, "word must be a string")
    if "backends" in body and (not isinstance(body["backends"], list)
                               or any(not isinstance(b, str) for b in body["backends"])):
        raise HTTPException(400, "backends must be a list of names")
    return body


def _lora_write(action, body):
    """Map store errors to HTTP errors inside the worker thread."""
    from app.core import lora_library
    body = _lora_body(body)
    name = body["lora"]
    try:
        if action == "add":
            return {"entry": lora_library.add_manual_entry(
                name, body.get("word", ""), body.get("backends", []))}
        if action == "update":
            changes = {k: body[k] for k in ("word", "backends", "rename_to") if k in body}
            return {"entry": lora_library.update_entry(name, **changes)}
        return {"deleted": lora_library.delete_entry(name)}
    except lora_library.LoraLibraryConflict as exc:
        raise HTTPException(409, {"code": "duplicate", "message": str(exc)}) from exc
    except KeyError as exc:
        raise HTTPException(404, f"Unknown LoRA: {name}") from exc
    except (lora_library.LoraLibraryUnavailable, ValueError, OSError) as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/settings/lora-library/entry")
async def lora_library_add(request: Request, user=Depends(require_admin)):
    """Add one manual entry immediately."""
    body = await request.json()
    return await asyncio.to_thread(_lora_write, "add", body)


@router.patch("/settings/lora-library/entry")
async def lora_library_update(request: Request, user=Depends(require_admin)):
    """Edit one entry, preserving other entries and concurrent discoveries."""
    body = await request.json()
    return await asyncio.to_thread(_lora_write, "update", body)


@router.post("/settings/lora-library/entry/delete")
async def lora_library_delete(request: Request, user=Depends(require_admin)):
    """Delete by body name, including names containing slashes."""
    body = await request.json()
    return await asyncio.to_thread(_lora_write, "delete", body)


@router.post("/settings/lora-library/clear-discovered")
async def lora_library_clear_discovered(user=Depends(require_admin)):
    """Removes every discovered entry from the LoRA library (manual entries
    stay). Reset helper — e.g. to re-test the per-backend LoRA filter with a
    clean discovery run. Persists server-side so a following sync works on
    the cleared state."""
    from app.core import lora_library
    removed = await asyncio.to_thread(lora_library.clear_discovered)
    items = lora_library.entries()
    return {"removed": removed, "entries": items}


@router.post("/settings/lora-library/sync")
async def lora_library_sync(user=Depends(require_admin)):
    """Runs LoRA discovery against every backend with a LoRA listing and
    reconciles the library (add discovered / flag manual missing / drop
    vanished untouched discoveries). Returns the updated library so the
    editor can refresh in place."""
    import asyncio
    from app.core.lora_library import sync_lora_library
    result = await asyncio.to_thread(sync_lora_library)
    from app.core import lora_library
    result["entries"] = lora_library.entries()
    return result


_MISSING_REVISION = object()


def _require_revision(base_revision):
    if base_revision is _MISSING_REVISION:
        raise HTTPException(428, {"code": "revision_required", "message":
            "base_revision missing — load the settings first (GET /admin/settings/raw, header X-Config-Revision)"})
    if not isinstance(base_revision, str):
        raise HTTPException(400, "base_revision must be a string")
    return base_revision


@router.post("/settings/save")
async def settings_save(request: Request, user=Depends(require_admin)):
    """Save instance settings after validating the final prepared candidate."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "body must be a JSON object")
    values, resets = body.get("values"), body.get("resets")
    if not isinstance(values, dict):
        raise HTTPException(400, "values must be a JSON object")
    if not isinstance(resets, list):
        raise HTTPException(400, "resets must be a list of paths")
    confirm_drop = body.get("confirm_drop", [])
    if not isinstance(confirm_drop, list) or not all(isinstance(p, str) for p in confirm_drop):
        raise HTTPException(400, "confirm_drop must be a list of strings")
    return await asyncio.to_thread(_settings_save_sync, values, resets, confirm_drop,
                                   _require_revision(body.get("base_revision", _MISSING_REVISION)))


def _settings_save_sync(values: dict, resets: list, confirm_drop: list,
                        base_revision=_MISSING_REVISION):
    """Prepare, validate and persist in the worker thread."""
    if not isinstance(confirm_drop, list) or not all(isinstance(p, str) for p in confirm_drop):
        raise HTTPException(400, "confirm_drop must be a list of strings")
    base_revision = _require_revision(base_revision)
    try:
        with config._LOCK:
            merged, current = config_admin.prepare_layer(
                config_scope.INSTANCE, values, resets, confirm_drop, base_revision)
            err = (_validate_llm_routing(merged.get("llm_routing"))
                   or _validate_provider_json(merged.get("providers")))
            if err:
                raise HTTPException(400, err)
            img_err, img_warnings = _validate_image_routing(
                merged.get("image_generation"),
                stored_routing=(current.get("image_generation") or {}).get("routing"))
            if img_err:
                raise HTTPException(400, img_err)
            pose_err = _validate_pose_check(merged.get("image_generation"))
            if pose_err:
                raise HTTPException(400, pose_err)
            magic_err = _validate_magic_prompt(merged.get("image_generation"))
            if magic_err:
                raise HTTPException(400, magic_err)
            _prune_magic_prompt(merged.get("image_generation"))
            result = config_admin._persist_layer(config_scope.INSTANCE, merged, current)
    except config_admin.LayerStale as exc:
        raise HTTPException(409, {"code": "stale", "reason": exc.reason,
                                  "paths": exc.paths, "message": str(exc)}) from exc
    except config_admin.LayerDropRefused as exc:
        raise HTTPException(409, {"code": "would_drop", "paths": exc.paths,
                                  "message": str(exc)}) from exc
    except config_admin.LayerSaveError as exc:
        raise HTTPException(400, str(exc)) from exc
    except config.ConfigWriteRefused as exc:
        raise HTTPException(409, str(exc)) from exc

    # Diagnostics: what actually arrives in llm_routing?
    try:
        _routing_in = merged.get("llm_routing") or []
        _task_log = []
        for _e in _routing_in:
            if not isinstance(_e, dict):
                continue
            for _t in (_e.get("tasks") or []):
                if isinstance(_t, dict) and _t.get("task"):
                    _task_log.append(
                        f"{_t.get('task')}@{_t.get('order','?')}->"
                        f"{_e.get('provider','?')}/{_e.get('model','?')}")
        from app.core.log import get_logger as _gl
        _gl("admin_settings").info(
            "settings_save: llm_routing %d entries, %d task mappings: %s",
            len(_routing_in), len(_task_log), _task_log)
    except Exception:
        pass

    result["reloaded"] = config_admin.apply_section_reloads(
        result["changed_sections"], config_scope.INSTANCE)
    changed_sections = result["changed_sections"]
    reloaded = result["reloaded"]

    msg = "Configuration saved (env updated)."
    if reloaded:
        msg += " Reloaded: " + ", ".join(reloaded) + "."
    if img_warnings:
        msg += " Warnings: " + " ".join(img_warnings)
    return {
        "status": "success",
        "revision": result["revision"],
        "message": msg,
        "warnings": img_warnings,
        "changed_sections": changed_sections,
        "reloaded": reloaded,
        "overrides": config_admin.origin(config_scope.INSTANCE)["overrides"],
    }


@router.get("/settings/llm-tasks")
def settings_llm_tasks(user=Depends(require_admin)):
    """The LLM task catalog for the admin UI: tasks plus the label tables.

    The label tables ride along once (not per task) so the UI can render the
    requirement badges generically — key order in `requirement_labels` is the
    render order, `requirement_badge_labels` supplies the short badge text per
    value, `model_class_labels` the long form for the tooltip.
    A task without a `requirements` profile (pose_embedding) reports
    `requirements: null` — the UI shows no badge block for it.
    `gate` is the config path that switches the whole feature off, `gated_off`
    whether that gate is currently off, `fallback` the task an unrouted task
    borrows its LLM from (the rule lives in llm_router, not here).
    """
    from app.core.llm_tasks import (
        TASK_TYPES, CATEGORY_LABELS, REQUIREMENT_LABELS,
        REQUIREMENT_BADGE_LABELS, MODEL_CLASS_LABELS, is_task_gated_off)
    from app.core.llm_router import fallback_parent
    from app.core.llm_refusal import refusal_counts
    from app.core.model_capabilities import is_uncensored
    counts = refusal_counts()["tasks"]
    cfg = config.get_all()
    # The user's Uncensored flag (/admin/models) of every routed model, for the
    # lock icons on the Tasks page; unset models are left out.
    routed_models = sorted({str(e["model"]) for e in (cfg.get("llm_routing") or [])
                            if isinstance(e, dict) and e.get("model")})
    uncensored_models = {m: flag for m in routed_models
                         if (flag := is_uncensored(m)) is not None}
    return {
        "uncensored_models": uncensored_models,
        "tasks": [
            {
                "id": tid,
                "refusals_48h": counts.get(tid, {"count": 0, "recent": []}),
                "label": t.get("label", tid),
                "category": t.get("category", ""),
                "category_label": CATEGORY_LABELS.get(str(t.get("category", "")), ""),
                "thinking": bool(t.get("thinking")),
                "requirements": t.get("requirements") or None,
                "priority": int(t.get("priority", 0)),
                "gate": t.get("gate") or None,
                "gated_off": is_task_gated_off(tid, cfg),
                "fallback": fallback_parent(tid),
            }
            for tid, t in TASK_TYPES.items()
        ],
        "requirement_labels": REQUIREMENT_LABELS,
        "requirement_badge_labels": REQUIREMENT_BADGE_LABELS,
        "model_class_labels": MODEL_CLASS_LABELS,
    }


@router.get("/settings/decision/points")
def settings_decision_points(user=Depends(require_admin)):
    """Decision points for the admin Points page: every registered point plus
    every id that only exists in the saved config (a plugin not loaded now)."""
    from app.core import decision
    import app.core.decision_points  # noqa: F401 — registers the core points
    configured = config.get("decision.points") or {}
    rows = []
    seen = set()
    for s in decision.registered_points():
        seen.add(s.point_id)
        rows.append({"id": s.point_id, "label": s.label, "description": s.description,
                     "origin": s.origin, "registered": True,
                     "default_min_confidence": s.default_min_confidence,
                     "default_timeout_s": s.default_timeout_s})
    for pid in sorted(k for k in configured if k not in seen):
        rows.append({"id": pid, "label": pid, "description": "", "origin": "",
                     "registered": False, "default_min_confidence": 0.7,
                     "default_timeout_s": 2.0})
    endpoints = [str(e.get("name") or "") for e in (config.get("decision.endpoints") or [])
                 if isinstance(e, dict) and e.get("name")]
    return {"points": rows, "endpoints": endpoints, "status": decision.endpoint_status()}


@router.post("/settings/decision/test")
async def settings_decision_test(request: Request, user=Depends(require_admin)):
    """One fixed probe question to a SAVED endpoint (30-s timeout: a cold
    llama-swap slot loads in 10–20 s)."""
    from app.core import decision
    body = await request.json()
    name = str((body or {}).get("name") or "")
    return await asyncio.to_thread(decision.probe_endpoint, name)


@router.get("/settings/decision/stats")
def settings_decision_stats(days: int = 7, user=Depends(require_admin)):
    from app.core import decision_log
    days = max(1, min(int(days), 90))
    return {"days": days, "rows": decision_log.query_stats(days)}


@router.get("/settings/decision/disagreements")
def settings_decision_disagreements(point: str = "", limit: int = 50, include_unsure: bool = False,
                                    user=Depends(require_admin)):
    """Recent predictions that differ from the usual path, read from the log tail."""
    from app.core import decision_log
    limit = max(1, min(200, int(limit)))
    return {"rows": decision_log.recent_disagreements(point, limit, include_unsure)}


@router.get("/settings/llm-routing/effective")
def settings_llm_routing_effective(user=Depends(require_admin)):
    """What the server would route each task to RIGHT NOW (saved config,
    provider availability, model cooldowns, task-state) — the admin
    Overview page. Read-only; character overrides are not applied."""
    import time
    from app.core.llm_router import explain_routing, _MODEL_COOLDOWN
    from app.core.llm_task_state import disabled_tasks, runtime_disabled_tasks
    from app.core.provider_manager import get_provider_manager
    pm = get_provider_manager()

    def _cooled(prov: str, model: str):
        until = _MODEL_COOLDOWN.get((prov, model))
        if until is None:
            return None
        left = until - time.monotonic()
        return round(left, 1) if left > 0 else None

    # disabled_tasks() reports persistent AND runtime disables together —
    # the UI wants them apart, so the runtime set is subtracted here.
    runtime = set(runtime_disabled_tasks())
    return explain_routing(config.get_all(), provider_lookup=pm.get_provider, cooled_down=_cooled,
                           disabled=set(disabled_tasks()) - runtime, runtime_disabled=runtime)


@router.get("/settings/tts/hub-aliases")
def settings_tts_hub_aliases(user=Depends(require_admin)):
    """Choices of the TTS alias fields: every TTS alias the AI-Hub lists in
    ``/v1/models`` (local and cloud), read with the resolved hub URL/key of the
    TTS service (the saved settings). A plain ``def`` — the HTTP call runs in
    the thread pool, off the event loop."""
    from app.core.tts_ai_hub import list_ai_hub_tts_aliases
    from app.core.tts_service import get_tts_service
    svc = get_tts_service()
    url = svc.ai_hub_url or ""
    reachable, aliases = list_ai_hub_tts_aliases(url, svc.ai_hub_api_key or "")
    return {"reachable": reachable, "url": url, "aliases": aliases}


@router.get("/settings/image-routing/occasions")
def settings_image_routing_occasions(user=Depends(require_admin)):
    """The image routing occasion catalog (Rules + Overview pages)."""
    from app.imagegen.occasions import catalog_payload
    return {"occasions": catalog_payload()}


@router.get("/settings/image-routing/backends")
def settings_image_routing_backends(user=Depends(require_admin)):
    """Datalist source of the Rules page: every INSTANTIATED media backend
    with its kind and runtime state (a backend added since the last restart
    is not instantiated yet and therefore not listed)."""
    try:
        from app.imagegen.service import get_image_service
        svc = get_image_service()
    except Exception as e:
        logger.warning("image-routing/backends: image service unavailable: %s", e)
        return []
    from app.imagegen.magic_prompt import supported
    from app.imagegen.routing import describe_backend
    # Magic Prompt: the hub default when the alias offers it, else None — read
    # here only (the alias schema is a hub request), never in describe_backend,
    # which the route resolution calls per render.
    return [{**describe_backend(b), "magic_prompt": supported(b)} for b in svc.backends]


@router.get("/settings/image-routing/effective")
def settings_image_routing_effective(character: str = "", user=Depends(require_admin)):
    """What each occasion would render on RIGHT NOW (saved config, cached
    availability, cooldowns; optionally for one character). Never probes.

    ``media_generation_enabled`` rides along: with the world's master switch
    off every render is refused at the one hand-off, whatever a chain
    resolves to — the Overview says so instead of looking healthy."""
    from app.imagegen import routing as _routing
    from app.imagegen import base as _base
    out = _routing.explain_image_routing(character=(character or "").strip())
    out["media_generation_enabled"] = bool(_base.media_generation_enabled())
    return out


@router.post("/settings/model-capabilities/lookup")
async def settings_model_capabilities_lookup(request: Request, user=Depends(require_admin)):
    """Resolve capabilities for a batch of "Provider::Model" strings.

    The lookup itself (substring match, longest match wins, provider prefix
    stripped) belongs to app.core.model_capabilities and stays there — the
    routing UI asks this endpoint instead of reimplementing the matching.

    Body:  {"models": ["Provider::Model", ...]}
    Reply: {"models": {"Provider::Model": {"tools": bool|null,
                                           "vision": bool|null,
                                           "known": bool}}}
    `known` is False when no capability entry matches at all (or the matching
    entry is empty `{}`); a field is null when the entry does not state it.
    Only real booleans come back as booleans — everything else is "unknown".
    """
    from app.core.model_capabilities import get_model_capabilities

    # A malformed body is a client mistake -> 400 with a readable reason, not a
    # 500 out of json()/`.get` (empty body and a bare JSON array both hit this).
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="body must be JSON: {\"models\": [...]}")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="body must be a JSON object with a \"models\" list")
    wanted = data.get("models") or []
    if not isinstance(wanted, list):
        raise HTTPException(status_code=400, detail="models must be a list")

    def _flag(caps: Dict[str, Any], key: str):
        val = caps.get(key)
        return val if isinstance(val, bool) else None

    out: Dict[str, Any] = {}
    for raw in wanted[:500]:
        key = str(raw or "")
        if not key or key in out:
            continue
        caps = get_model_capabilities(key) or {}
        out[key] = {
            "tools": _flag(caps, "tool_calling"),
            "vision": _flag(caps, "vision"),
            "known": bool(caps),
        }
    return {"models": out}


@router.get("/settings/llm-task-state")
def llm_task_state_get(user=Depends(require_admin)):
    from app.core.llm_task_state import (
        disabled_tasks, runtime_disabled_tasks, get_presets)
    return {
        "disabled": disabled_tasks(),
        "runtime_disabled": runtime_disabled_tasks(),
        "presets": get_presets(),
    }


@router.post("/settings/llm-task-state/runtime-preset")
async def llm_task_state_runtime_preset(request: Request, user=Depends(require_admin)):
    """Activate a preset as a runtime disable without persisting it."""
    data = await request.json()
    return await asyncio.to_thread(_llm_task_state_runtime_preset_sync, user,
                                   data)


def _llm_task_state_runtime_preset_sync(user, data: Any):
    """The blocking body of ``llm_task_state_runtime_preset`` — runs in the
    threadpool."""
    preset = (data.get("preset") or "").strip()
    from app.core.llm_task_state import activate_preset_runtime, clear_runtime
    if not preset or preset == "none":
        clear_runtime()
        return {"status": "cleared"}
    tasks = activate_preset_runtime(preset)
    return {"status": "ok", "preset": preset, "disabled": tasks}


def _validate_provider_json(providers) -> str:
    """A provider's thinking_off_params must be a JSON object ("" = none)."""
    from app.core.llm_router import parse_extra_params
    for idx, entry in enumerate(providers if isinstance(providers, list) else []):
        if isinstance(entry, dict) and entry.get("thinking_off_params") not in (None, ""):
            try:
                parse_extra_params(entry["thinking_off_params"])
            except ValueError as exc:
                return (f"LLM Providers: {entry.get('name') or '#' + str(idx + 1)}: "
                        f"thinking_off_params: {str(exc).replace('extra_params', 'value')}")
    return ""


def _validate_llm_routing(routing) -> str:
    """Check task order uniqueness and valid per-entry extra_params objects.

    Return an empty string on success, otherwise an error message.
    """
    from app.core.llm_router import parse_extra_params
    if not isinstance(routing, list):
        return ""
    seen: dict = {}  # (task, order) -> entry_index
    for idx, entry in enumerate(routing):
        if not isinstance(entry, dict):
            continue
        if "extra_params" in entry:
            try:
                parse_extra_params(entry["extra_params"])
            except ValueError as exc:
                return f"LLM Routing: entry #{idx+1}: {exc}"
            if not isinstance(entry["extra_params"], dict):
                return (f"LLM Routing: entry #{idx+1}: "
                        "extra_params must be a JSON object")
        # Runtime ignores disabled entries, so their order may overlap.
        if entry.get("enabled") is False:
            continue
        tasks = entry.get("tasks") or []
        if not isinstance(tasks, list):
            continue
        for t in tasks:
            if not isinstance(t, dict):
                continue
            task_id = t.get("task")
            order = t.get("order")
            if not task_id or order is None:
                continue
            key = (task_id, int(order))
            if key in seen:
                return (f"LLM Routing: task '{task_id}' with order {order} "
                        f"is duplicated (entries #{seen[key]+1} and #{idx+1}).")
            seen[key] = idx
    return ""


def _image_chain_key(chain: Any) -> Any:
    """A chain in comparable form: normalised, non-empty, case-folded specs
    (matching is case-insensitive); a malformed chain compares as itself."""
    from app.imagegen.routing import normalize_spec
    if not isinstance(chain, list) or not all(isinstance(s, str) for s in chain):
        return ("raw", repr(chain))
    return tuple(n.lower() for n in (normalize_spec(s) for s in chain) if n)


def _check_image_chain(occasion: Any, chain: Any,
                       kinds: List[Dict[str, Any]]) -> Tuple[str, List[str]]:
    """One occasion's chain -> ``(error, warnings)``; see
    ``_validate_image_routing`` for the rules."""
    import fnmatch
    from app.imagegen.occasions import OCCASIONS, backend_fits
    from app.imagegen.routing import normalize_spec
    if occasion not in OCCASIONS:
        return f"Image routing: unknown occasion '{occasion}'.", []
    if not isinstance(chain, list) or not all(isinstance(s, str) for s in chain):
        return (f"Image routing: the chain of '{occasion}' must be a list "
                f"of patterns.", [])
    warnings: List[str] = []
    seen = set()
    for raw in chain:
        spec = normalize_spec(raw)
        if not spec:
            continue
        key = spec.lower()
        if key in seen:
            return (f"Image routing: '{spec}' is listed twice for "
                    f"'{occasion}'.", [])
        seen.add(key)
        hits = [k for k in kinds if fnmatch.fnmatch(k["name"].lower(), key)]
        if not hits:
            warnings.append(f"Image routing: '{spec}' for '{occasion}' "
                            f"matches no backend.")
            continue
        if not any(backend_fits(occasion, k) for k in hits):
            names = ", ".join(k["name"] for k in hits[:5])
            return (f"Image routing: '{spec}' for '{occasion}' matches only "
                    f"backends of the wrong kind ({names}).", [])
    return "", warnings


def _validate_image_routing(img_cfg: Any,
                            stored_routing: Any = None) -> Tuple[str, List[str]]:
    """``image_generation.routing`` on save (plan-image-routing.md § 6).

    Hard errors (HTTP 400): not an object, an unknown occasion, a chain that
    is not a list of strings, a pattern listed twice in one chain, a pattern
    whose every matching backend is of the wrong kind for the occasion
    (media, inpaint, rig, reference slot). A pattern that matches no backend
    at all is only a WARNING — it may name a backend that is added later.

    ``stored_routing`` is the routing currently saved. Only an EDITED chain
    (a new occasion key, or a chain whose normalised specs differ from the
    stored one) can fail the save: a stored chain that turned invalid later
    (an occasion id removed from the catalog, a backend that changed kind)
    comes back unchanged with every save of any section, and blocking those
    saves would lock the admin out — the runtime skips such entries anyway.
    Its error is reported as a warning, prefixed with the occasion.
    Returns ``(error, warnings)``; ``error`` is "" when the save may go on."""
    from app.imagegen.routing import describe_config_backend
    if not isinstance(img_cfg, dict) or img_cfg.get("routing") is None:
        return "", []
    routing = img_cfg.get("routing")
    stored = stored_routing if isinstance(stored_routing, dict) else {}
    if not isinstance(routing, dict):
        if routing == stored_routing:
            return "", ["Image routing: the stored routing is not an object "
                        "and was kept unchanged."]
        return ("Image routing: 'routing' must be an object "
                "{occasion: [pattern, ...]}.", [])
    kinds = [describe_config_backend(b) for b in (img_cfg.get("backends") or [])
             if isinstance(b, dict) and b.get("name")]
    warnings: List[str] = []
    for occasion, chain in routing.items():
        err, chain_warnings = _check_image_chain(occasion, chain, kinds)
        warnings.extend(chain_warnings)
        if not err:
            continue
        unchanged = (occasion in stored
                     and _image_chain_key(stored[occasion]) == _image_chain_key(chain))
        if not unchanged:
            return err, []
        detail = err[len("Image routing: "):] if err.startswith("Image routing: ") else err
        warnings.append(f"Image routing: stored chain '{occasion}' is invalid "
                        f"and was kept unchanged — {detail}")
    return "", warnings


def _validate_pose_check(img_cfg: Any) -> str:
    """``image_generation.pose_check`` on save: an object {occasion: bool}
    whose keys are occasions that offer the pose check. "" = fine."""
    if not isinstance(img_cfg, dict) or img_cfg.get("pose_check") is None:
        return ""
    flags = img_cfg.get("pose_check")
    if not isinstance(flags, dict):
        return "Pose check: 'pose_check' must be an object {occasion: true|false}."
    from app.imagegen.pose_check import supported
    for occasion, value in flags.items():
        if not isinstance(value, bool):
            return f"Pose check: '{occasion}' must be true or false."
        if not supported(occasion):
            return f"Pose check: '{occasion}' is not an occasion that renders people."
    return ""


def _validate_magic_prompt(img_cfg: Any) -> str:
    """``image_generation.magic_prompt`` on save: {occasion: {entry spec: bool}}
    for image occasions (app/imagegen/magic_prompt.py). "" = fine."""
    if not isinstance(img_cfg, dict) or img_cfg.get("magic_prompt") is None:
        return ""
    table = img_cfg.get("magic_prompt")
    if not isinstance(table, dict):
        return "Magic Prompt: 'magic_prompt' must be an object {occasion: {entry: true|false}}."
    from app.imagegen.occasions import OCCASIONS
    for occasion, row in table.items():
        occ = OCCASIONS.get(occasion)
        if occ is None or (occ.get("media") or "image") != "image":
            return f"Magic Prompt: '{occasion}' is not an image occasion."
        if not isinstance(row, dict):
            return f"Magic Prompt: '{occasion}' must be an object {{entry: true|false}}."
        for spec, value in row.items():
            if not isinstance(value, bool):
                return f"Magic Prompt: '{occasion}' / '{spec}' must be true or false."
    return ""


def _prune_magic_prompt(img_cfg: Any) -> None:
    """Drop switches of entries no longer in their occasion's chain (stored chain,
    else the shipped default chain) — a renamed or removed entry leaves no
    stale switch behind. Empty occasions go too."""
    if not isinstance(img_cfg, dict) or not isinstance(img_cfg.get("magic_prompt"), dict):
        return
    from app.imagegen.occasions import OCCASIONS
    from app.imagegen.routing import normalize_spec
    routing = img_cfg.get("routing") if isinstance(img_cfg.get("routing"), dict) else {}
    table = img_cfg["magic_prompt"]
    for occasion in list(table):
        chain = routing.get(occasion)
        if not isinstance(chain, list):
            chain = list((OCCASIONS.get(occasion) or {}).get("default_chain") or [])
        specs = {normalize_spec(s) for s in chain if isinstance(s, str)}
        row = {k: v for k, v in table[occasion].items() if normalize_spec(k) in specs}
        if row:
            table[occasion] = row
        else:
            del table[occasion]
    if not table:
        del img_cfg["magic_prompt"]


@router.get("/settings/schema")
def settings_schema(user=Depends(require_admin)):
    """The schema of instance-scope settings. The local compute device's description ends with its live status
    (``gpu_compute.status_line``: what a job would run on now, and why)."""
    schema = config_scope.schema_for(config_scope.INSTANCE)
    try:
        from app.core import gpu_compute
        field = schema["server"]["fields"]["gpu_compute_device"]
        field["description"] = f"{field.get('description', '')} Status: {gpu_compute.status_line()}."
    except Exception:  # noqa: BLE001 — a status line never breaks the settings page
        logger.debug("GPU compute status not added to the schema", exc_info=True)
    return schema


@router.get("/settings/origin")
def settings_origin(user=Depends(require_admin)):
    """The instance's own deviations from shipped defaults (dotted paths)."""
    return config_admin.origin(config_scope.INSTANCE)


@router.get("/settings/shipped-defaults")
def settings_shipped_defaults(user=Depends(require_admin)):
    """Shipped instance defaults for the read-only panel and reset actions."""
    return config_scope.shipped_tree(config_scope.INSTANCE)


@router.get("/settings/media-backend-status")
def media_backend_status(user=Depends(require_admin)):
    """Runtime state of every instantiated media backend, keyed by name.

    The backends table on the settings page merges this into its Status
    column: a backend that was flagged offline (mark_unhealthy cooldown) or
    failed its availability probe shows as offline there, with an action to
    bring it back. Backends added to the config but not instantiated yet
    (pending restart) simply have no entry."""
    try:
        from app.imagegen.service import get_image_service
        img = get_image_service()
    except Exception as e:
        return {"backends": {}, "error": str(e)}
    return {"backends": {b.name: b.runtime_status() for b in img.backends}}


@router.post("/settings/media-backend-online")
async def media_backend_online(request: Request, user=Depends(require_admin)):
    """Admin action: lift a backend's offline flag (cooldown) and probe it
    again right away. Returns the fresh runtime state — a backend that is
    truly unreachable stays offline."""
    body = await request.json()
    name = str((body or {}).get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="'name' is required")
    from app.imagegen.service import get_image_service
    img = get_image_service()
    backend = next((b for b in img.backends if b.name == name), None)
    if backend is None:
        raise HTTPException(status_code=404,
                            detail=f"Backend '{name}' is not instantiated "
                                   f"(new backends require a restart)")
    # The probe is a blocking HTTP call (up to ~10s) — keep the loop free.
    available = await asyncio.to_thread(backend.clear_cooldown)
    return {"name": name, "available": available, **backend.runtime_status()}


@router.get("/templates/list")
def templates_list(user=Depends(require_admin)):
    """List all .md files under shared/templates/llm/."""
    from app.core.template_preview import list_templates
    return {"templates": list_templates()}


@router.get("/templates/file")
def templates_read(path: str, user=Depends(require_admin)):
    from app.core.template_preview import read_template
    try:
        return {"path": path, **read_template(path)}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Template not found: {path}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/templates/file")
async def templates_save(request: Request, user=Depends(require_admin)):
    body = await request.json()
    return await asyncio.to_thread(_templates_save_sync, user, body)


def _templates_save_sync(user, body: Any):
    """The blocking body of ``templates_save`` — runs in the threadpool."""
    path = (body.get("path") or "").strip()
    content = body.get("content")
    if not path or content is None:
        raise HTTPException(status_code=400, detail="path + content required")
    from app.core.template_preview import save_template
    try:
        result = save_template(path, content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    from app.core.template_preview import _canonical_name
    if _canonical_name(path).startswith("skills/"):
        result["reloaded"] = config_admin.apply_section_reloads(["skills"], "world")
    return {"status": "saved", "path": path, **result}


@router.delete("/templates/override")
def templates_delete_override(path: str, user=Depends(require_admin)):
    """Drop the world's override so the shipped template applies again."""
    from app.core.template_preview import delete_template_override
    try:
        result = {"removed": delete_template_override(path)}
        from app.core.template_preview import _canonical_name
        if result["removed"] and _canonical_name(path).startswith("skills/"):
            result["reloaded"] = config_admin.apply_section_reloads(["skills"], "world")
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/templates/render")
def templates_render(path: str, agent: str = "", avatar: str = "",
                     user=Depends(require_admin)):
    """Render the template at ``path`` against real production data for
    the given agent + avatar."""
    from app.core.template_preview import render_with_real_data
    return render_with_real_data(path, agent, avatar)


@router.get("/templates", response_class=HTMLResponse)
def templates_page(user=Depends(require_admin)):
    """Template playground: top bar + 2-column editor/preview."""
    return HTMLResponse(
        content=_TEMPLATES_PAGE_HTML,
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


_TEMPLATES_PAGE_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Templates</title>
<link rel="stylesheet" href="/static/admin/base.css">
<link rel="stylesheet" href="/static/admin/templates.css">
</head>
<body>
<div class="toolbar">
  <span id="world">World: …</span>
  <span id="origin"></span>
  <button class="btn" id="btn-delete-override" hidden>Delete override</button>
  <span id="delete-confirm" hidden>
    Delete this world's version? The shipped template applies again, unsaved text is lost.
    <button class="btn btn-danger" id="btn-delete-confirm">Delete</button>
    <button class="btn" id="btn-delete-cancel">Cancel</button>
  </span>
  <label>Template</label>
  <select id="sel-template"></select>
  <label>Avatar</label>
  <select id="sel-avatar"></select>
  <label>Agent</label>
  <select id="sel-agent"></select>
  <button id="btn-save" class="btn btn-primary" disabled>Save</button>
  <span id="unsaved-mark" role="status" class="unsaved" hidden>● Unsaved changes</span>
  <button class="btn" id="btn-discard" disabled>Discard changes</button>
  <button class="btn" id="btn-render">Refresh preview</button>
  <span id="status">—</span>
</div>
<div id="base-warning" class="warn" hidden></div>
<div class="cols">
  <div class="col">
    <div class="col-header">Edit (raw markdown)</div>
    <textarea id="editor" spellcheck="false" placeholder="Pick a template above…"></textarea>
  </div>
  <div class="col">
    <div class="col-header">Preview (real data, what production would build)
      <button class="btn btn-sm" id="btn-view-preview">Preview</button><button class="btn btn-sm" id="btn-view-diff">Diff to shipped</button>
    </div>
    <pre class="preview" id="preview">—</pre>
    <pre class="preview" id="diff" hidden></pre>
    <div class="note" id="note">—</div>
  </div>
</div>

<script src="/static/admin/admin-core.js"></script>
<script src="/static/admin/templates.js"></script>
</body>
</html>
"""


@router.get("/settings/imagegen-backends/{backend_name}/models")
async def imagegen_backend_models(backend_name: str,
                                  api_type: str = "", api_url: str = "", api_key: str = "",
                                  user=Depends(require_admin)):
    """Returns the model list for an image-generation backend (cloud).

    - Together / openai_diffusion / localai / openai_chat: live list via /v1/models
    - CivitAI: currently only the configured backend.model (no API listing)

    Optional query params (api_type/api_url/api_key) override the saved
    config — so the UI can load models right after entering a URL,
    without saving first.
    """
    img_gen = config.get("image_generation", {}) or {}
    backends = img_gen.get("backends", []) or []
    b = next((x for x in backends if x.get("name") == backend_name), None) or {}
    # Live form values take precedence, fallback = saved config.
    api_type = (api_type or b.get("api_type") or "").lower()
    api_key = api_key if api_key else b.get("api_key", "")
    api_url = (api_url or b.get("api_url") or "").rstrip("/")
    cur_model = b.get("model", "")
    if not api_url:
        return {"backend": backend_name, "models": [], "error": "No API URL"}
    models: list = []
    # Each media kind wants its own models (declared type on the gateway).
    if api_type in ("localai_video", "together_video", "openai_video"):
        _want_type = "video"
    elif api_type in ("openai_mesh", "openai_cloth_drape"):
        _want_type = "mesh"
    elif api_type in ("openai_mesh_animation", "openai_motion_transition"):
        _want_type = "animation"
    else:
        _want_type = "image"
    try:
        if api_type in ("together", "openai_diffusion", "localai", "openai_chat",
                        "localai_video", "together_video", "openai_video",
                        "openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition",
                        "openai_upscale", "openai_material"):
            base = api_url if api_url.endswith("/v1") else (api_url + "/v1")
            # api_key optional for localai/localai_video (LocalAI without auth);
            # gateway/Together need it
            _hdrs = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(f"{base}/models", headers=_hdrs)
                if resp.status_code == 200:
                    data = resp.json()
                    items = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
                    for m in items:
                        if not isinstance(m, dict):
                            continue
                        # Keep models with the wanted type (or no declared type).
                        if m.get("type") and m.get("type") != _want_type:
                            continue
                        mid = m.get("id") or m.get("name")
                        if mid:
                            models.append(mid)
            models.sort()
        elif api_type in ("civitai", "civitai_video"):
            # CivitAI has no useful model listing via API — return only the
            # configured AIR URN as the single option.
            if cur_model:
                models = [cur_model]
    except Exception as e:
        return {"backend": backend_name, "models": [], "error": str(e)}
    # Always include cur_model (even if it is not in the list)
    if cur_model and cur_model not in models:
        models.insert(0, cur_model)
    return {"backend": backend_name, "models": models, "current": cur_model}


@router.get("/settings/providers/{provider_name}/models")
async def provider_models(provider_name: str, user=Depends(require_admin)):
    """Fetch available models from a provider (live query).

    Reuses Provider.list_models(), so the SAME serverless/chat/vision filter as
    the rest of the app applies — non-serverless models (which cannot be invoked:
    'Unable to access non-serverless model') are excluded from the list.
    """
    from app.core.provider_manager import get_provider_manager
    # A disabled provider is listed too: the model test may run against it.
    provider = get_provider_manager().provider_for_test(provider_name)
    if not provider:
        raise HTTPException(404, f"Provider '{provider_name}' not found")
    try:
        # list_models() may make a synchronous HTTP call on cache miss/refresh.
        # Run it in a thread to keep the event loop responsive.
        items = await asyncio.to_thread(provider.list_models, True)
        models = sorted({(m.get("name") or "") for m in (items or [])
                         if isinstance(m, dict) and m.get("name")})
        vision = sorted({(m.get("name") or "") for m in (items or [])
                         if isinstance(m, dict) and m.get("name") and m.get("vision")})
        return {"provider": provider_name, "models": models, "vision": vision}
    except Exception as e:
        return {"provider": provider_name, "models": [], "error": str(e)}


@router.get("/settings/providers-list")
def providers_list(user=Depends(require_admin)):
    """Return every configured provider for the suitability test picker,
    enabled or not — a test reaches a disabled one through
    ``ProviderManager.provider_for_test`` without the game seeing it."""
    return {"providers": [p.get("name", "") for p in config.get("providers", [])
                          if p.get("name")],
            "disabled": [p.get("name", "") for p in config.get("providers", [])
                         if p.get("name") and p.get("enabled") is False]}


@router.get("/settings/llm-suitability-cases")
def llm_suitability_cases(user=Depends(require_admin)):
    """Count the cases a test runs, by group."""
    from app.core.model_suitability import cases_info
    return cases_info()


@router.post("/settings/llm-suitability-test/start")
async def llm_suitability_test_start(request: Request, user=Depends(require_admin)):
    """Start a background suitability test for one model and return its status.

    Poll .../status for progress/results. The final result is saved to
    model_capabilities.json.
    """
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "body must be valid JSON") from exc
    return await asyncio.to_thread(_llm_suitability_test_start_sync,
                                   user, body)


def _llm_suitability_test_start_sync(user, body: Any):
    """The blocking body of ``llm_suitability_test_start`` — runs in the
    threadpool."""
    from app.core.model_suitability import enqueue_test, validate_settings
    if not isinstance(body, dict) or body.keys() - {"provider", "model", "settings", "concurrency"}:
        raise HTTPException(400, "body must be an object with known keys only")
    provider, model = body.get("provider"), body.get("model")
    if not isinstance(provider, str) or not provider.strip():
        raise HTTPException(400, "provider required")
    if not isinstance(model, str) or not model.strip():
        raise HTTPException(400, "model required")
    concurrency = body.get("concurrency", 3)
    if not isinstance(concurrency, int) or isinstance(concurrency, bool) or concurrency < 1:
        raise HTTPException(400, "concurrency must be a positive integer")
    try:
        settings = validate_settings(body.get("settings"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return enqueue_test(f"{provider.strip()}::{model.strip()}", settings=settings,
                        concurrency=concurrency)


@router.post("/settings/llm-suitability-test/cancel")
async def llm_suitability_test_cancel(request: Request, user=Depends(require_admin)):
    from app.core.model_suitability import cancel_test
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "body must be valid JSON") from exc
    if not isinstance(body, dict) or not isinstance(body.get("job_id"), str) or not body["job_id"]:
        raise HTTPException(400, "job_id required")
    return {"cancelled": cancel_test(body["job_id"])}


@router.get("/settings/llm-suitability-test/status")
def llm_suitability_test_status(job_id: str = "", user=Depends(require_admin)):
    """Status and progress of a queued, running or completed test."""
    from app.core.model_suitability import get_job
    if not job_id:
        raise HTTPException(400, "job_id required")
    from app.core.model_capabilities import get_all_suitability, get_suitability_outputs
    if job_id.startswith("saved:"):
        model = job_id[6:]
        record = get_all_suitability().get(model.lower())
        summary = dict(record.get("tested_suitability", {})) if record else {}
        job = {"job_id": job_id, "model": model, "status": "done", "summary": summary} if record else None
    else:
        job = get_job(job_id)
    if job is None:
        raise HTTPException(404, "Test job not found")
    from app.core.model_suitability import load_cases
    from copy import deepcopy
    job = deepcopy(job)
    summary = job.get("summary") or {}
    latest = (get_all_suitability().get(job.get("model", "").lower()) or {}).get("tested_suitability") or {}
    job["apply_available"] = bool(
        summary.get("thinking") and summary.get("diagnostic_run_id")
        and summary.get("diagnostic_run_id") == latest.get("diagnostic_run_id"))
    job["max_turn_seconds"] = config.get("model_test.max_turn_seconds", 20)
    # A stored result exists for this model: the detail view offers "Delete result".
    job["result_saved"] = bool(latest)
    fixture = load_cases(auto_build=False)
    cases = {case["id"]: case for case in fixture.get("cases", [])}
    fixture_matches = bool(summary.get("fixture_version") and
                           fixture.get("fixture_version") == summary.get("fixture_version"))
    diagnostics = get_suitability_outputs(job.get("model", ""), summary.get("diagnostic_run_id") or "")
    # The latest sidecar can belong to an unsaved infrastructure-failed rerun.
    matches = bool(summary.get("diagnostic_run_id") and
                   diagnostics.get("run_id") == summary.get("diagnostic_run_id"))
    raw = diagnostics.get("cases", {}) if matches and job_id.startswith("saved:") else {}
    checks = summary.get("checks", job.get("checks", []))
    for check in checks:
        if check.get("ok") is False or "stages" in check:
            case = cases.get(check.get("id"), {}) if fixture_matches else {}
            if "prompt" not in check:
                check["prompt"] = (diagnostics.get("prompts", {}).get(check.get("id")) if matches else None) or {
                    "system": case.get("system", ""), "user": case.get("user", "")}
            check["prompt_source"] = "local test fixtures"
            if "runs" not in check:
                check["runs"] = raw.get(check.get("id"), [])
            if "stages" in check and "recommended_runs" not in check:
                check["recommended_runs"] = (diagnostics.get("recommended_cases", {}).get(check.get("id"), [])
                                             if matches else [])
    return job


@router.get("/settings/llm-suitability-test/jobs")
def llm_suitability_test_jobs(user=Depends(require_admin)):
    """The test queue: waiting, running and interrupted jobs, and every ended
    one (done, error, cancelled) with how it ended, until it is dismissed.
    A test that ended unseen used to drop out after ten minutes — an unsaved
    run then looked as if it had never happened (2026-11-12)."""
    from app.core.model_suitability import list_jobs, paused_providers
    jobs = []
    for j in list_jobs():
        s = j.get("summary") or {}
        kind = j.get("kind", "tools")
        ago = j.get("finished_ago_s")
        jobs.append({
            "job_id": j["job_id"],
            "position": j["position"],
            "model": j.get("model", ""),
            "status": j.get("status", ""),
            "done": j.get("done", 0),
            "total": j.get("total", 0),
            "phase": j.get("phase") if j.get("status") == "running" else None,
            "provider": j.get("provider", j.get("model", "").partition("::")[0]),
            "settings": j.get("settings", {}),
            "concurrency": j.get("concurrency"),
            "finished_ago_s": ago,
            "finished_at": j.get("finished_at"),
            "outcome": j.get("outcome"),
            "saved": j.get("saved"),
            "score": j.get("score") if j.get("score") is not None else (
                s.get("score", "") if kind == "tools" else s.get("overall")),
            "verdict": j.get("verdict") or s.get("verdict") or "",
            "kind": kind,
        })
    return {"jobs": jobs, "paused": paused_providers()}


def _suitability_provider_body(body: Any) -> str:
    if not isinstance(body, dict) or set(body) != {"provider"}:
        raise HTTPException(400, "body must be an object with key 'provider' only")
    provider = body.get("provider")
    if not isinstance(provider, str) or not provider.strip():
        raise HTTPException(400, "provider required")
    return provider.strip()


@router.post("/settings/llm-suitability-test/pause")
async def llm_suitability_pause(request: Request, user=Depends(require_admin)):
    """Pause starting new suitability/RP jobs for one provider."""
    from app.core.model_suitability import pause_provider
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "body must be valid JSON") from exc
    provider = _suitability_provider_body(body)
    await asyncio.to_thread(pause_provider, provider)
    return {"provider": provider, "paused": True}


@router.post("/settings/llm-suitability-test/unpause")
async def llm_suitability_unpause(request: Request, user=Depends(require_admin)):
    """Lift a provider pause so queued suitability/RP jobs start again."""
    from app.core.model_suitability import resume_provider
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "body must be valid JSON") from exc
    provider = _suitability_provider_body(body)
    await asyncio.to_thread(resume_provider, provider)
    return {"provider": provider, "paused": False}


@router.post("/settings/llm-suitability-test/dismiss")
async def llm_suitability_dismiss(request: Request, user=Depends(require_admin)):
    """Remove one ended test (done, error or cancelled) from the queue list."""
    from app.core.model_suitability import dismiss_job
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "body must be valid JSON") from exc
    if not isinstance(body, dict) or not isinstance(body.get("job_id"), str) or not body["job_id"]:
        raise HTTPException(400, "job_id required")
    if not await asyncio.to_thread(dismiss_job, body["job_id"]):
        raise HTTPException(404, "No ended test with this id")
    return {"dismissed": True}


# ── Roleplay test (same queue, kind "rp" / "rp_judge") ─────────────────

@router.get("/settings/llm-rp-test/cases")
def llm_rp_test_cases(user=Depends(require_admin)):
    """The RP test cases: count, label, focus, runs and turns."""
    from app.core.rp_test import cases_info
    return cases_info()


@router.post("/settings/llm-rp-test/start")
async def llm_rp_test_start(request: Request, user=Depends(require_admin)):
    """Queue an RP test (kind "rp") or a re-judge of the stored answers
    (kind "rp_judge"); poll .../llm-rp-test/status for the report."""
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "body must be valid JSON") from exc
    return await asyncio.to_thread(_llm_rp_test_start_sync, body)


def _llm_rp_test_start_sync(body: Any):
    from app.core.model_suitability import enqueue_test
    if not isinstance(body, dict) or body.keys() - {"provider", "model", "settings", "concurrency", "rejudge"}:
        raise HTTPException(400, "body must be an object with known keys only")
    provider, model = body.get("provider"), body.get("model")
    if not isinstance(provider, str) or not provider.strip() or not isinstance(model, str) or not model.strip():
        raise HTTPException(400, "provider and model required")
    concurrency = body.get("concurrency", 3)
    if not isinstance(concurrency, int) or isinstance(concurrency, bool) or concurrency < 1:
        raise HTTPException(400, "concurrency must be a positive integer")
    model_full = f"{provider.strip()}::{model.strip()}"
    kind = "rp_judge" if body.get("rejudge") is True else "rp"
    settings = body.get("settings")
    if isinstance(settings, dict) and isinstance(settings.get("judge"), dict):
        judge = settings["judge"]
        if f"{judge.get('provider', '')}::{judge.get('model', '')}".lower() == model_full.lower():
            raise HTTPException(400, "The judge must be a different model than the one under test")
    from app.core.model_suitability import list_jobs
    # A test and a re-judge of the same model wait in DIFFERENT provider queues;
    # running both would let the older answers overwrite the newer ones.
    if any(j.get("kind") in ("rp", "rp_judge") and j["model"].lower() == model_full.lower()
           and j.get("status") in ("queued", "running") for j in list_jobs()):
        raise HTTPException(409, "A roleplay test or re-judge of this model is already queued or running")
    try:
        return enqueue_test(model_full, settings=settings, concurrency=concurrency, kind=kind)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/settings/llm-rp-test/status")
def llm_rp_test_status(job_id: str = "", prompts: int = 1, user=Depends(require_admin)):
    """A queued/running/finished RP job, or a saved report ("saved:<model>")
    with its raw answers from the local sidecar and the earlier runs.
    ``prompts=0`` leaves out the case prompts (the page polls; it keeps them).
    The JSON is encoded here, in the worker thread, not on the event loop."""
    from fastapi.responses import JSONResponse
    return JSONResponse(_llm_rp_test_status(job_id, bool(prompts)))


def _llm_rp_test_status(job_id: str, prompts: bool) -> Dict[str, Any]:
    from copy import deepcopy
    from app.core.model_capabilities import get_all_rp_results, get_rp_history, get_rp_outputs
    from app.core.model_suitability import get_job
    if not job_id:
        raise HTTPException(400, "job_id required")
    if job_id.startswith("saved:"):
        model = job_id[6:]
        record = get_all_rp_results().get(model.lower())
        if not record:
            raise HTTPException(404, "No RP result for this model")
        job = {"job_id": job_id, "model": record.get("model", model), "status": "done", "kind": "rp",
               "summary": deepcopy(record)}
    else:
        job = get_job(job_id)
        if job is None:
            raise HTTPException(404, "Test job not found")
    summary = job.get("summary") or {}
    if job.get("status") == "done" and summary.get("diagnostic_run_id"):
        raw = get_rp_outputs(job["model"], summary["diagnostic_run_id"])
        job["answers"] = raw.get("results", {}) if raw.get("run_id") == summary["diagnostic_run_id"] else {}
    job["history"] = [{k: item.get(k) for k in ("date", "overall", "verdict", "settings", "judge", "rejudged")}
                      for item in get_rp_history(job.get("model", ""))][-5:]
    from app.core.rp_test import load_rp_cases
    data = load_rp_cases()
    job["fixture_matches"] = summary.get("fixture_version") in (None, data["fixture_version"])
    if prompts:
        job["case_prompts"] = {c["id"]: {"system": c["messages"][0]["content"],
                                     "character": c["character"], "player": c["player"],
                                     "messages": c["messages"][1:], "facts": c.get("facts", []),
                                     "checks": c["checks"]} for c in data["cases"]}
    return job


@router.post("/settings/llm-rp-test/delete")
async def llm_rp_test_delete(request: Request, user=Depends(require_admin)):
    from app.core.model_capabilities import delete_rp_result
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "body must be valid JSON") from exc
    if not isinstance(body, dict) or not isinstance(body.get("model"), str) or not body["model"]:
        raise HTTPException(400, "model required")
    return {"deleted": await asyncio.to_thread(delete_rp_result, body["model"])}


def _sampler_preset_target(body: Any, keys: set) -> str:
    if not isinstance(body, dict) or set(body) != keys:
        raise HTTPException(400, "body must be an object with known keys only")
    provider, model = body.get("provider"), body.get("model")
    if (not isinstance(provider, str) or not provider.strip() or "::" in provider
            or not isinstance(model, str) or not model.strip()):
        raise HTTPException(400, "provider and model required")
    return f"{provider.strip()}::{model.strip()}"


@router.get("/settings/llm-sampler-presets")
def llm_sampler_presets_get(user=Depends(require_admin)):
    """All stored per-model sampler presets."""
    from app.core.model_capabilities import get_all_sampler_presets
    return {"presets": get_all_sampler_presets()}


@router.post("/settings/llm-sampler-presets")
async def llm_sampler_presets_save(request: Request, user=Depends(require_admin)):
    """Validate and save one model's sampler preset."""
    from app.core.model_capabilities import save_sampler_preset
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "body must be valid JSON") from exc
    model_full = _sampler_preset_target(body, {"provider", "model", "preset"})
    try:
        saved = await asyncio.to_thread(save_sampler_preset, model_full, body["preset"])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"preset": saved}


@router.post("/settings/llm-sampler-presets/delete")
async def llm_sampler_presets_delete(request: Request, user=Depends(require_admin)):
    """Delete one model's stored sampler preset."""
    from app.core.model_capabilities import delete_sampler_preset
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "body must be valid JSON") from exc
    model_full = _sampler_preset_target(body, {"provider", "model"})
    return {"deleted": await asyncio.to_thread(delete_sampler_preset, model_full)}


@router.post("/settings/llm-suitability-test/resume")
def llm_suitability_resume(user=Depends(require_admin)):
    from app.core.model_suitability import resume_interrupted
    return {"resumed": resume_interrupted()}


@router.post("/settings/llm-suitability-test/discard-interrupted")
def llm_suitability_discard_interrupted(user=Depends(require_admin)):
    from app.core.model_suitability import discard_interrupted
    return {"discarded": discard_interrupted()}


@router.post("/settings/llm-suitability-test/delete")
async def llm_suitability_delete(request: Request, user=Depends(require_admin)):
    from app.core.model_capabilities import delete_suitability
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "body must be valid JSON") from exc
    if not isinstance(body, dict) or not isinstance(body.get("model"), str) or not body["model"]:
        raise HTTPException(400, "model required")
    return {"deleted": await asyncio.to_thread(delete_suitability, body["model"])}


@router.post("/settings/llm-suitability-test/delete-old")
def llm_suitability_delete_old(user=Depends(require_admin)):
    from app.core.model_capabilities import delete_old_suitability
    return {"deleted": delete_old_suitability()}


@router.post("/settings/validate")
async def settings_validate(request: Request, user=Depends(require_admin)):
    """Validate config and return list of issues."""
    data = await request.json()
    return await asyncio.to_thread(_settings_validate_sync, user, data)


def _settings_validate_sync(user, data: Any):
    """The blocking body of ``settings_validate`` — runs in the threadpool."""
    from app.core.config_validator import validate_config
    issues = validate_config(data)
    return {"issues": issues, "errors": sum(1 for i in issues if i["level"] == "error"), "warnings": sum(1 for i in issues if i["level"] == "warning")}


@router.get("/settings/restart-pending")
def settings_restart_pending(user=Depends(require_admin)):
    """Return fields changed since startup that require a server restart."""
    return {"pending": config.restart_pending_fields()}


# ── Image Post-Processing (Downscale Migration) ───────────────────────

def _format_bytes(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    if n < 1024 * 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    return f"{n / (1024 * 1024 * 1024):.2f} GB"


def _summarize_migrate(result: dict) -> dict:
    """Add human-readable byte sizes to the result for the admin UI."""
    if not result.get("ok"):
        return result
    enriched = dict(result)
    enriched["bytes_before_human"] = _format_bytes(result["bytes_before"])
    enriched["bytes_after_human"] = _format_bytes(result["bytes_after"])
    enriched["bytes_saved_human"] = _format_bytes(result["bytes_saved"])
    if result["bytes_before"]:
        enriched["saved_pct"] = round(
            100 * result["bytes_saved"] / result["bytes_before"], 1)
    else:
        enriched["saved_pct"] = 0
    by_bucket = enriched.get("by_bucket") or {}
    for name, b in by_bucket.items():
        b["bytes_before_human"] = _format_bytes(b["bytes_before"])
        b["bytes_after_human"] = _format_bytes(b["bytes_after"])
        b["bytes_saved"] = b["bytes_before"] - b["bytes_after"]
        b["bytes_saved_human"] = _format_bytes(b["bytes_saved"])
    return enriched


def _parse_world_scope(request: Request) -> str:
    """Read optional ?world_scope=current|all (default current).

    Items ignore this — they live in shared/ and are cross-world by design.
    """
    raw = (request.query_params.get("world_scope") or "current").strip().lower()
    if raw not in ("current", "all"):
        raise HTTPException(
            status_code=400,
            detail="world_scope must be 'current' or 'all'")
    return raw


@router.post("/image-postprocess/dryrun")
def image_postprocess_dryrun(request: Request, user=Depends(require_admin)):
    """Scan item images without writing.

    Query:
      * ``scope=item``              — what to scan
      * ``world_scope=current|all`` — default current world only
    Returns per-bucket and totals: files scanned/resized + estimated bytes saved.
    """
    scope = (request.query_params.get("scope") or "").strip().lower()
    if scope != "item":
        raise HTTPException(status_code=400, detail="scope must be item")
    world_scope = _parse_world_scope(request)
    from app.core.image_postprocess import migrate_tree
    result = migrate_tree(scope, dry_run=True, world_scope=world_scope)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "scan failed"))
    return _summarize_migrate(result)


@router.post("/image-postprocess/migrate")
def image_postprocess_migrate(request: Request, user=Depends(require_admin)):
    """Re-encode images in place. Destructive — originals are not kept.

    Query:
      * ``scope=item``
      * ``world_scope=current|all`` — default current world only
    """
    scope = (request.query_params.get("scope") or "").strip().lower()
    if scope != "item":
        raise HTTPException(status_code=400, detail="scope must be item")
    world_scope = _parse_world_scope(request)
    from app.core.image_postprocess import migrate_tree
    result = migrate_tree(scope, dry_run=False, world_scope=world_scope)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "migration failed"))
    return _summarize_migrate(result)


# ── Agent Loop ────────────────────────────────────────────────────────

@router.get("/agent-loop/status")
def agent_loop_status(user=Depends(require_admin)):
    """Return AgentLoop status for the admin panel.

    Mirrors ``AgentLoop.status()``: running, paused, current agent,
    remaining round, recent turns. Pause source is the task_queue
    'default' pause flag (DB-persistent across restarts).
    """
    from app.core.agent_loop import get_agent_loop
    return get_agent_loop().status()


@router.post("/agent-loop/pause")
def agent_loop_pause(user=Depends(require_admin)):
    """Pause the AgentLoop (and the task_queue 'default' it shares).

    The pause is persistent — survives restart because it lives in the
    world DB via ``TaskQueue.is_paused``.
    """
    from app.core.task_queue import get_task_queue
    tq = get_task_queue()
    if tq:
        tq.pause_queue("default")
    return {"status": "paused"}


@router.post("/agent-loop/resume")
def agent_loop_resume(user=Depends(require_admin)):
    """Resume the AgentLoop."""
    from app.core.task_queue import get_task_queue
    tq = get_task_queue()
    if tq:
        tq.resume_queue("default")
    return {"status": "running"}


@router.get("/agent-loop/lanes")
def agent_loop_lanes(user=Depends(require_admin)):
    """The cache lanes per model (provider/model pool), for the Agent-Loop page.

    Thin adapter: everything is assembled in ``llm_lanes.admin_lane_view()``
    from the live LaneManager, the routing config and the in-memory cache ring
    (``lane_cache_stats``). Nothing here reads a log file — the page polls
    every few seconds.
    """
    from app.core.llm_lanes import admin_lane_view
    return admin_lane_view()


@router.get("/agent-loop", response_class=HTMLResponse)
def agent_loop_page(user=Depends(require_admin)):
    """Minimal HTML panel for the AgentLoop: status + pause toggle + recent turns."""
    from fastapi.responses import HTMLResponse as _HTMLResp
    from app.core.timeutils import clock_body_attrs
    # The clock settings are substituted per request — the constant is built at
    # import time, before a world config exists.
    html = _AGENT_LOOP_HTML.replace("{clock_attrs}", clock_body_attrs())
    return _HTMLResp(html, headers={"Cache-Control": "no-store, no-cache, must-revalidate"})


_AGENT_LOOP_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Agent Loop</title>
<link rel="stylesheet" href="/static/admin/base.css">
<link rel="stylesheet" href="/static/admin/agent-loop.css">
</head>
<body {clock_attrs}>
<h1>Agent Loop</h1>
<div class="bar">
  <button class="btn btn-primary" id="btn-pause" onclick="togglePause()">Pause</button>
  <span id="status-label" class="label">loading…</span>
</div>

<div class="section">
  <h2>Current</h2>
  <div class="data" id="current">—</div>
</div>

<div class="section">
  <h2>Respond lane (parallel)</h2>
  <div id="respond" class="data">—</div>
  <div id="respond-waiting" class="data"></div>
</div>

<div class="section">
  <h2>Cache lanes (per model)</h2>
  <div class="hint">One lane is one serialized slot of a model (provider / model). LLM entries that name the same model — one per temperature, say — share its lanes; they are listed under the model. A lane keeps the prompt beginning of its last call — a new call prefers the lane that already holds its own, so two alternating conversations keep their backend caches. Lane count: LLM Routing › LLMs › Lanes (one number per model).</div>
  <div id="lanes" class="data">—</div>
</div>

<div class="section">
  <h2>Hint bumps (serial, priority)</h2>
  <div id="bumped" class="data">—</div>
</div>

<div class="section">
  <h2>Round (remaining)</h2>
  <div id="round" class="data">—</div>
</div>

<div class="section recent">
  <h2>Recent turns</h2>
  <table id="recent-table"><thead><tr><th>Agent</th><th>Started</th><th>Dur</th><th>Outcome</th><th>Tools / Intents</th><th>Preview</th></tr></thead><tbody></tbody></table>
</div>

<script src="/static/admin/admin-core.js"></script>
<script src="/static/admin/clock-format.js"></script>
<script src="/static/admin/agent-loop.js"></script>
</body>
</html>
"""


def _build_settings_html() -> str:
    """Build the complete admin settings HTML page."""
    return '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Admin Settings</title>
<link rel="stylesheet" href="/static/admin/base.css">
<link rel="stylesheet" href="/static/admin/settings.css">
</head>
<body>

<nav class="sidebar">
    <a class="back" href="/game-admin">← Back to Game-Admin</a>
    <h1>Admin</h1>
    <div class="instance-heading">Instance settings — shared by every world</div>
    <a href="/game-admin#setup">World settings: Game-Admin → Setup</a>
    <div class="nav-section-label">Instance settings</div>
    <div id="nav-links"></div>
    <div class="nav-section-label">Administration</div>
    <a href="#_users" data-section="_users" onclick="event.preventDefault(); activateIframe('_users')"><span class="nav-icon">👥</span> User management</a>
    <a href="#_models" data-section="_models" onclick="event.preventDefault(); activateIframe('_models')"><span class="nav-icon">🧩</span> Model Capabilities</a>
    <a href="#_agent_loop" data-section="_agent_loop" onclick="event.preventDefault(); activateIframe('_agent_loop')"><span class="nav-icon">🔄</span> Agent Loop</a>
    <a href="#_templates" data-section="_templates" onclick="event.preventDefault(); activateIframe('_templates')"><span class="nav-icon">📄</span> LLM Templates</a>
    <div class="nav-section-label">Logs & Monitoring</div>
    <a href="#_dashboard" data-section="_dashboard" onclick="event.preventDefault(); activateIframe('_dashboard')"><span class="nav-icon">📊</span> Dashboard</a>
    <a href="#_llm_stats" data-section="_llm_stats" onclick="event.preventDefault(); activateIframe('_llm_stats')"><span class="nav-icon">📈</span> LLM Stats</a>
    <a href="#_llm_log" data-section="_llm_log" onclick="event.preventDefault(); activateIframe('_llm_log')"><span class="nav-icon">📝</span> LLM Log</a>
    <a href="#_image_log" data-section="_image_log" onclick="event.preventDefault(); activateIframe('_image_log')"><span class="nav-icon">🖼</span> Image Prompt Log</a>
    <a href="#_tool_log" data-section="_tool_log" onclick="event.preventDefault(); activateIframe('_tool_log')"><span class="nav-icon">🔧</span> Tool Call Log</a>
</nav>

<div class="main">
    <div id="restart-banner" class="restart-banner" style="display:none;">
        <strong>Server restart required</strong> — the following settings changed since the server started and only take effect after a restart:
        <span id="restart-banner-fields"></span>
    </div>
    <div class="toolbar" id="settings-toolbar">
        <button class="btn btn-primary" onclick="saveConfig()" id="btn-save" disabled>Save</button>
        <span class="unsaved" id="unsaved-mark" role="status" hidden>● Unsaved changes</span>
        <button class="btn" onclick="discardConfig()" id="btn-discard" disabled>Discard changes</button>
        <button class="btn" onclick="validateConfig()" id="btn-validate" style="border-color:#d29922; color:#d29922;">Validate</button>
        <label class="override-filter"><input type="checkbox" id="only-overrides" onchange="setOnlyOverrides(this.checked)"> Only my overrides</label>
        <span class="spacer"></span>
        <span id="status-msg" style="font-size: 12px; color: #8b949e;"></span>
    </div>
    <div id="providers-hint" class="providers-hint" hidden>No LLM provider configured — add one under Providers.</div>
    <div class="content" id="content">
        <div class="loading"><div class="spinner"></div><p style="margin-top: 12px;">Loading configuration...</p></div>
    </div>
</div>

<script src="/static/admin/admin-core.js"></script>
<script src="/static/admin/model-combobox.js"></script>
<script src="/static/admin/settings.js"></script>
<script src="/static/admin/settings-routing.js"></script>
<script src="/static/admin/settings-image-routing.js"></script>
<script src="/static/admin/settings-decision.js"></script>
</body>
</html>'''


def _build_users_html() -> str:
    """User management page (admin-only)."""
    return '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>User management</title>
<link rel="stylesheet" href="/static/admin/base.css">
<link rel="stylesheet" href="/static/admin/users.css">
</head>
<body>

<h1>User management</h1>
<div class="page-actions">
    <button class="btn btn-primary" onclick="openEdit(null)">+ New user</button>
</div>

<div class="note" id="reset-note"></div>

<table class="table-panel" id="users-table">
    <thead>
        <tr><th>Username</th><th>Role</th><th>Characters</th><th>Last login</th><th></th></tr>
    </thead>
    <tbody id="users-tbody">
        <tr><td colspan="5" style="text-align:center;color:#8b949e;">Loading…</td></tr>
    </tbody>
</table>

<div class="own-password" id="own-password">
    <h2>Change my password</h2>
    <p class="hint">Changes the password of the account you are logged in with. Every
       OTHER session of this account is signed out; this one stays.</p>
    <div class="field">
        <label>Current password</label>
        <input type="password" id="pw-current" autocomplete="current-password">
    </div>
    <div class="field">
        <label>New password</label>
        <input type="password" id="pw-new" autocomplete="new-password">
    </div>
    <div class="field">
        <label>Repeat new password</label>
        <input type="password" id="pw-repeat" autocomplete="new-password">
    </div>
    <div class="pw-actions">
        <button class="btn btn-primary" id="pw-submit" onclick="changeOwnPassword()">Change password</button>
        <span class="pw-msg" id="pw-msg"></span>
    </div>
</div>

<div class="dialog-backdrop modal-bg" id="modal-bg">
    <div class="dialog modal" role="dialog" aria-modal="true" aria-labelledby="modal-title">
        <h2 id="modal-title">Create user</h2>
        <div class="error-msg" id="modal-error"></div>
        <div class="field">
            <label>Username</label>
            <input type="text" id="edit-username" autocomplete="off">
        </div>
        <div class="field">
            <label>Role</label>
            <select id="edit-role">
                <option value="user">User</option>
                <option value="admin">Admin</option>
            </select>
        </div>
        <div class="field">
            <label id="edit-password-label">Password</label>
            <input type="password" id="edit-password" autocomplete="new-password">
        </div>
        <div class="field">
            <label style="display:flex;align-items:center;gap:8px;">
                Assigned characters
                <button type="button" class="btn btn-sm" onclick="toggleAllChars(true)">All</button>
                <button type="button" class="btn btn-sm" onclick="toggleAllChars(false)">None</button>
            </label>
            <div class="chars-box" id="edit-chars-box"></div>
        </div>
        <div class="modal-actions">
            <button class="btn btn-primary" id="edit-save" onclick="saveEdit()">Save</button>
            <span class="unsaved" id="edit-unsaved" role="status" style="align-self:center;" hidden>● Unsaved changes</span>
            <button class="btn" id="edit-discard" onclick="openEdit(EDIT_ID)">Discard changes</button>
            <button class="btn" onclick="leaveEdit()">Cancel</button>
        </div>
    </div>
</div>

<script src="/static/admin/admin-core.js"></script>
<script src="/static/admin/users.js"></script>
</body>
</html>'''


def _build_llm_stats_html() -> str:
    """LLM call statistics — read-only report with time-range/character filter."""
    return '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>LLM Stats</title>
<link rel="stylesheet" href="/static/admin/base.css">
<link rel="stylesheet" href="/static/admin/llm-stats.css">
</head>
<body>

<h1>LLM Call Statistics</h1>
<p class="hint">Aggregated <code>llm_call_stats</code>. Filter by time range and character. Breakdown by task, model and provider, with an optional character breakdown.</p>

<div class="filter-bar">
    <div class="preset-row">
        <button class="btn" data-preset="1h" onclick="applyPreset('1h')">1h</button>
        <button class="btn" data-preset="24h" onclick="applyPreset('24h')">24h</button>
        <button class="btn" data-preset="7d" onclick="applyPreset('7d')">7d</button>
        <button class="btn" data-preset="30d" onclick="applyPreset('30d')">30d</button>
    </div>
    <label>From <input type="datetime-local" id="from-input"></label>
    <label>To <input type="datetime-local" id="to-input"></label>
    <label>Task <input type="text" id="task-filter" placeholder="substring..." style="width:140px;"></label>
    <label>Character
        <select id="agent-select" multiple size="3"></select>
    </label>
    <label><input type="checkbox" id="group-by-agent"> Break down by character</label>
    <button class="btn btn-primary" onclick="loadData()">Apply</button>
</div>

<div class="summary" id="summary"></div>
<div id="error-box"></div>

<table class="table-panel" id="stats-table">
    <thead id="stats-thead"></thead>
    <tbody id="stats-tbody"><tr><td class="empty" colspan="20">Loading…</td></tr></tbody>
</table>

<script src="/static/admin/admin-core.js"></script>
<script src="/static/admin/llm-stats.js"></script>
</body>
</html>'''




_SUITABILITY_GROUPS = ('tools', 'helpers', 'vision')


def _suitability_apply_result(model):
    from copy import deepcopy
    from app.core.model_capabilities import get_all_suitability
    if not isinstance(model, str) or '::' not in model:
        raise HTTPException(400, 'model must include provider::model')
    record = get_all_suitability().get(model.lower()) or {}
    summary = record.get('tested_suitability') or {}
    if not isinstance(summary.get('thinking'), dict) or not summary.get('settings'):
        raise HTTPException(400, 'The latest result has no thinking recommendation')
    return deepcopy(summary)


def _suitability_entry_groups(entry):
    from app.core.llm_tasks import TASK_TYPES
    categories = {'tool': 'tools', 'helper': 'helpers', 'image': 'vision'}
    present = {categories.get((TASK_TYPES.get(task.get('task') if isinstance(task, dict) else task) or {}).get('category'))
               for task in entry.get('tasks', [])}
    return [group for group in _SUITABILITY_GROUPS if group in present]


@router.get('/settings/llm-suitability-test/apply')
def llm_suitability_apply_preview(model: str, user=Depends(require_admin)):
    """Preview the latest stored result and eligible routing destinations."""
    from app.core.model_suitability import group_options
    summary = _suitability_apply_result(model)
    provider, model_name = model.split('::', 1)
    with config._LOCK:
        revision = config_admin.issue_revision(config_scope.INSTANCE)
        routing = config_admin.layer_view(config_scope.INSTANCE).get('llm_routing', [])
        entries = []
        for index, entry in enumerate(routing):
            if entry.get('provider') != provider or entry.get('model') != model_name:
                continue
            groups = _suitability_entry_groups(entry)
            entries.append({'index': index, 'name': entry.get('name') or model_name,
                            'groups': groups, 'warnings': {
                                group: ('This entry also serves tasks in ' + ', '.join(g for g in groups if g != group) + '.')
                                for group in _SUITABILITY_GROUPS if any(g != group for g in groups)}})
    return {'model': model, 'revision': revision, 'entries': entries,
            'settings': summary['settings'], 'thinking': summary['thinking'],
            'vision': summary.get('vision'), 'options': group_options(summary)}


@router.post('/settings/llm-suitability-test/apply')
async def llm_suitability_apply(request: Request, user=Depends(require_admin)):
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, 'body must be valid JSON') from exc
    return await asyncio.to_thread(_llm_suitability_apply_sync, body)


def _llm_suitability_apply_sync(body):
    from copy import deepcopy
    if not isinstance(body, dict) or set(body) != {'model', 'base_revision', 'groups'}:
        raise HTTPException(400, 'body must contain model, base_revision and groups')
    revision = _require_revision(body['base_revision'])
    from app.core.model_suitability import group_options
    summary = _suitability_apply_result(body['model'])
    options = group_options(summary)
    groups = body['groups']
    if not isinstance(groups, dict) or set(groups) - set(_SUITABILITY_GROUPS):
        raise HTTPException(400, 'groups must contain known groups only')
    provider, model_name = body['model'].split('::', 1)
    changed = []
    targets = set()
    with config._LOCK:
        if revision != config_admin.layer_revision(config_scope.INSTANCE):
            raise HTTPException(409, {'code': 'stale', 'message': 'Settings changed meanwhile — reload'})
        current = config_admin.layer_part(config_scope.INSTANCE)
        merged = deepcopy(current)
        routing = merged.setdefault('llm_routing', [])
        for group, choice in groups.items():
            if not isinstance(choice, dict) or choice.get('target') not in ('skip', 'new', 'entry'):
                raise HTTPException(400, 'invalid target')
            target = choice['target']
            if set(choice) - {'setting'} != ({'target', 'index'} if target == 'entry' else {'target'}):
                raise HTTPException(400, 'unknown target fields')
            if target == 'skip':
                continue
            recommendation = (summary['thinking'].get(group) or {}).get('recommended')
            if (not recommendation
                    or (summary['thinking'].get(group) or {}).get('score_off') == '0/0'
                    or (group == 'vision' and summary.get('vision') == 'not_supported')):
                raise HTTPException(400, 'No result for ' + group)
            offered = options.get(group) or {}
            setting = choice.get('setting', offered.get('recommended'))
            if setting is not None or 'setting' in choice:
                if setting not in ('off', 'budget') or setting not in offered:
                    raise HTTPException(400, 'Setting is not offered for ' + group)
                recommendation = offered[setting]
            if target == 'new':
                index = len(routing)
                entry = {'name': model_name + ' · ' + group.title(), 'provider': provider,
                         'model': model_name, 'enabled': True, 'tasks': []}
                defaults = {'llm_routing': [entry]}
                config_admin.apply_schema_defaults(defaults, config_scope.schema_for(config_scope.INSTANCE))
                routing.append(entry)
            else:
                index = choice.get('index')
                if type(index) is not int or not 0 <= index < len(routing):
                    raise HTTPException(400, 'invalid entry index')
                if index in targets:
                    raise HTTPException(400, 'Choose a different entry for each group')
                entry = routing[index]
                if entry.get('provider') != provider or entry.get('model') != model_name:
                    raise HTTPException(400, 'entry provider/model does not match')
            targets.add(index)
            settings = summary['settings']
            entry.update(thinking='on' if recommendation['thinking'] else 'off',
                         thinking_budget=recommendation['thinking_budget'],
                         temperature=settings['temperature'][group])
            entry.update({key: deepcopy(settings[key]) for key in
                          ('max_tokens', 'repetition_penalty', 'chat_template', 'extra_params')})
            changed.append({'group': group, 'index': index, 'entry': deepcopy(entry)})
        error = _validate_llm_routing(routing)
        if error:
            raise HTTPException(400, error)
        try:
            result = config_admin._persist_layer(config_scope.INSTANCE, merged, current)
        except config_admin.LayerSaveError as exc:
            raise HTTPException(400, str(exc)) from exc
        except config.ConfigWriteRefused as exc:
            raise HTTPException(409, str(exc)) from exc
    result['reloaded'] = config_admin.apply_section_reloads(result['changed_sections'], config_scope.INSTANCE)
    result['entries'] = changed
    return result
