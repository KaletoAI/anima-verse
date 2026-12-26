"""Per-user character profile management

Renamed from agent.py. All functions use character_name instead of agent_name,
and directories are stored under characters/ instead of agents/.

Storage: world.db — characters and character_state tables
"""
from datetime import datetime

from app.core.timeutils import parse_iso, utc_now, utc_now_iso, game_time
from app.core import read_scope
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
import contextlib
import contextvars
import copy
import json
import math
import threading
import uuid

from app.core.log import get_logger, swallowed
from app.core.character_name import (JS_NULL_NAMES, LEGACY_PLACEHOLDER_NAME,
                                     RESERVED_NAMES as _RESERVED_NAMES,
                                     character_name_problem)
from app.core.db import get_connection, transaction

logger = get_logger("character_model")

from app.core.paths import get_storage_dir

# ISO 639-1 language code → full language name mapping
LANGUAGE_MAP = {
    "de": "German",
    "en": "English",
    "fr": "French",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "nl": "Dutch",
    "pl": "Polish",
    "ru": "Russian",
    "ja": "Japanese",
    "zh": "Chinese",
    "ko": "Korean",
    "ar": "Arabic",
    "tr": "Turkish",
    "sv": "Swedish",
    "da": "Danish",
    "no": "Norwegian",
    "fi": "Finnish",
    "cs": "Czech",
    "uk": "Ukrainian",
    "hi": "Hindi",
}


def get_user_characters_dir() -> Path:
    """Return the user character directory.

    Supports both characters/ (new) and agents/ (legacy) directories.
    Single-world model: characters live directly under the storage root."""
    characters_dir = get_storage_dir() / "characters"
    if characters_dir.exists():
        return characters_dir
    # Fallback to old agents/ dir if it still exists
    agents_dir = get_storage_dir() / "agents"
    if agents_dir.exists():
        return agents_dir
    # New user - create characters/
    characters_dir.mkdir(parents=True, exist_ok=True)
    return characters_dir


def get_character_dir(character_name: str, *, create: bool = False) -> Path:
    """Returns the directory of one specific character.

    create: when True the directory is created on demand. Default False —
    read paths (frontend polls for current-location, images, soul MDs) must
    not create a directory for a character that does not exist. Otherwise an
    orphaned localStorage character (from an older world) slips into every new
    world as an empty directory.

    Callers that really want to create (character creation, the
    save_character_* paths) have to pass create=True explicitly.

    This is NOT the name rule — an existing character is never re-validated
    here. The rule for NEW names lives in ``app.core.character_name``; this
    guard only keeps two never-real names out of the filesystem.
    """
    if not character_name or character_name == LEGACY_PLACEHOLDER_NAME:
        raise ValueError(f"Invalid character name: '{character_name}'")
    # Catch JS-stringified null values — they appear when a frontend path
    # interpolates ``${value}`` although value is undefined/null/NaN.
    # Otherwise a get_character_skills_dir("undefined") silently creates a
    # directory that then shows up in the roster/sidebar as a ghost character.
    if character_name.lower() in JS_NULL_NAMES:
        raise ValueError(f"Invalid character name (JS null): '{character_name}'")
    character_dir = get_user_characters_dir() / character_name
    if create:
        character_dir.mkdir(parents=True, exist_ok=True)
    return character_dir


def insert_state_history_row(conn, character_name: str, change_type: str,
                             value: str, *, ts: str, game_ts: str,
                             metadata: dict | None = None) -> None:
    """Insert one history row without committing, trimming or publishing."""
    state_entry = {"timestamp": ts, "type": change_type, "value": value}
    if metadata:
        state_entry["metadata"] = metadata
    conn.execute("""
        INSERT INTO state_history (character_name, ts, game_ts, state_json)
        VALUES (?, ?, ?, ?)
    """, (character_name, ts, game_ts,
          json.dumps(state_entry, ensure_ascii=False)))


def trim_state_history_rows(conn, character_name: str) -> None:
    """Keep the latest 200 history rows; the caller owns the transaction."""
    total = conn.execute(
        "SELECT COUNT(*) FROM state_history WHERE character_name=?",
        (character_name,),
    ).fetchone()[0]
    if total > 200:
        conn.execute("""
            DELETE FROM state_history WHERE id IN (
                SELECT id FROM state_history
                WHERE character_name=?
                ORDER BY ts ASC, id ASC LIMIT ?
            )
        """, (character_name, total - 200))


def record_state_change(character_name: str, change_type: str, value: str,
                        metadata: dict = None) -> bool:
    """Append a state change (location/activity) to state_history DB table.

    Lightweight log used by the Diary to show location/activity changes.
    Max 200 entries per character (oldest trimmed).
    Optional metadata dict is stored alongside (e.g. effect changes).

    Two stamps: ``ts`` is SYSTEM time (ordering, ring-buffer trimming),
    ``game_ts`` the canonical GAME time. Everything the world sees — the hour
    in the character's "Recently experienced" block, the diary day — is read
    off ``game_ts``; it cannot be derived from ``ts`` afterwards, because the
    clock re-anchors on set/factor/freeze.

    Returns True when the entry was written, False when it was not (DATA-13).
    A lost entry used to be a ``logger.debug`` line: the diary silently missed
    the move and nothing in the log said why. The TRIM is guarded separately —
    it is housekeeping, and its failure does not make the entry unwritten.
    """
    ts = utc_now_iso()
    game_ts = game_time().canonical()
    # Share only the non-committing row leaf with atomic event evaluations.
    try:
        with transaction() as conn:
            insert_state_history_row(
                conn, character_name, change_type, value, ts=ts,
                game_ts=game_ts, metadata=metadata)
    except Exception as e:
        logger.error("record_state_change DB error for %s (%s): %s",
                     character_name, change_type, e, exc_info=True)
        return False

    from app.core import sync_topics
    sync_topics.avatars([character_name], "self")

    # Trim: max 200 entries per character. Housekeeping only — a failure here
    # leaves the entry written, so it must not turn into a False.
    try:
        with transaction() as conn:
            trim_state_history_rows(conn, character_name)
    except Exception as e:
        logger.warning("record_state_change trim failed for %s: %s",
                       character_name, e)
    return True


def record_access_denied(character_name: str,
    location_id: str,
    location_name: str,
    reason: str,
    rule_name: str = "",
    action: str = "enter") -> None:
    """Record a denied location change for the diary.

    ``action`` separates entry ("enter") from exit ("leave") blocks. It goes
    into the metadata dict so the diary renderer and the recent-activity view
    can show the direction.
    """
    metadata = {
        "location_id": location_id,
        "location_name": location_name,
        "reason": reason,
        "action": action,
    }
    if rule_name:
        metadata["rule_name"] = rule_name
    record_state_change(character_name, "access_denied", location_name or location_id, metadata
    )


def _replace_last_state_entry(character_name: str, change_type: str, value: str, metadata: dict = None):
    """Replace the last state_history entry of the given type (used for reclassification).

    Existing metadata keys are preserved unless overridden by the new metadata dict.
    Reclassification only renames the activity — partner/detail/etc. that were
    already attached to the prior entry must survive the rename.
    """
    try:
        conn = get_connection()
        # Find the most recent row of the given type
        rows = conn.execute(
            "SELECT id, state_json FROM state_history "
            "WHERE character_name=? ORDER BY ts DESC LIMIT 50",
            (character_name,),
        ).fetchall()
        for db_id, state_json_str in rows:
            state = {}
            try:
                state = json.loads(state_json_str or "{}")
            except Exception:
                pass
            if state.get("type") == change_type:
                state["value"] = value
                existing_meta = state.get("metadata") or {}
                if not isinstance(existing_meta, dict):
                    existing_meta = {}
                if metadata:
                    existing_meta.update(metadata)
                if existing_meta:
                    state["metadata"] = existing_meta
                elif "metadata" in state:
                    del state["metadata"]
                with transaction() as wconn:
                    wconn.execute(
                        "UPDATE state_history SET state_json=? WHERE id=?",
                        (json.dumps(state, ensure_ascii=False), db_id),
                    )
                return
    except Exception as e:
        logger.debug("_replace_last_state_entry DB error for %s: %s", character_name, e)
    # No existing entry found — add new
    record_state_change(character_name, change_type, value, metadata)


# Runtime keys live in character_state, never in profile_json.
# get_character_profile injects them into its returned dictionary;
# save_character_profile extracts them before persisting profile_json.
_STATE_COLS = ("current_location", "current_room", "current_activity",
               "current_feeling", "location_changed_at", "activity_changed_at")

# Typed state columns — persisted separately (own casts).
# (name, sql_type, cast_for_read, cast_for_write)
# Step 5/6 (May 2026): pose fields + three boolean flags.
# Pose catalog (Aug 2026): pose_key = catalog key (the ONE render key),
# pose_flavor = sanitized free text next to it. (pose_variant_id is gone with
# the pose-variant cache — the column survives as a retired schema leftover.)
_STATE_TYPED_COLS = (
    ("pose_key",        "TEXT",    lambda v: v or "",             lambda v: (v or "") if isinstance(v, str) else ""),
    ("pose_flavor",     "TEXT",    lambda v: v or "",             lambda v: (v or "") if isinstance(v, str) else ""),
    ("is_sleeping",     "INTEGER", lambda v: bool(v),             lambda v: 1 if v else 0),
    ("is_wet",          "INTEGER", lambda v: bool(v),             lambda v: 1 if v else 0),
    ("is_intimate",     "INTEGER", lambda v: bool(v),             lambda v: 1 if v else 0),
    ("decency_exempt",  "INTEGER", lambda v: bool(v),             lambda v: 1 if v else 0),
)

#: The state flags among them (true / false).
STATE_FLAG_COLUMNS = ("is_sleeping", "is_wet", "is_intimate", "decency_exempt")

# Further runtime keys — stored in character_state.meta (JSON blob) instead
# of profile_json. Inject/extract analogous to _STATE_COLS.
_STATE_META_KEYS = ("equipped_pieces", "equipped_items",
                    "equipped_mesh_pieces",  # mesh-only garments, e.g. hair (never 2D)
                    "active_conditions", "status_effects", "activity_cooldowns",
                    "outfit_intent",        # intent container (May 2026)
                    "current_activity_detail",
                    "movement_target",
                    "state_flag_since")     # flag -> canonical GameTime (lifecycle)
# Removed in step 8 (cleanup, May 2026):
# - runtime_outfit_skip → outfit_intent.forbidden_slots

# Per-character user configuration belongs in config_json, not profile_json.
# Injected into profiles for existing consumers on read; extracted on save.
_CONFIG_KEYS_IN_PROFILE = ("outfit_exceptions", "outfit_imagegen",
                           )


# ---------------------------------------------------------------------------
# Shared row helpers — one place per duplicated SQL statement. Callers keep
# their own connection/transaction context and result interpretation.
# ---------------------------------------------------------------------------

def _character_row_exists(conn, character_name: str) -> bool:
    """True when a row for this character exists in the characters table."""
    row = conn.execute(
        "SELECT 1 FROM characters WHERE name=? LIMIT 1",
        (character_name,)).fetchone()
    return bool(row)


def character_row_exists(character_name: str) -> bool:
    """Whether a ``characters`` row with exactly this name exists. Read-only;
    a read error propagates (it is NOT reported as "absent")."""
    if not character_name:
        return False
    return _character_row_exists(get_connection(), character_name)


def _read_config_json_row(conn, character_name: str):
    """Raw config_json row for a character (or None)."""
    return conn.execute(
        "SELECT config_json FROM characters WHERE name=?",
        (character_name,)).fetchone()


def _room_name_row(conn, room_id: str, location_id: str = ""):
    """Raw name row for a room id (or None).

    Room ids are unique per LOCATION, not globally — every location owns a
    room with the reserved ground id — so the location has to be part of the
    lookup. Without it the query would answer with an arbitrary location's
    ground name. The bare-id form is the last resort for a caller that
    genuinely has no location; no caller here needs it.
    """
    if location_id:
        return conn.execute(
            "SELECT name FROM rooms WHERE id=? AND location_id=?",
            (room_id, location_id)).fetchone()
    return conn.execute(
        "SELECT name FROM rooms WHERE id=?", (room_id,)).fetchone()


def _read_scheduler_job_ids(conn, character_name: str) -> List[str]:
    """All scheduler job ids for a character."""
    return [r[0] for r in conn.execute(
        "SELECT id FROM scheduler_jobs WHERE character_name=?",
        (character_name,)).fetchall()]


def _load_character_state(character_name: str, *, strict: bool = False) -> Dict[str, Any]:
    """Load character_state columns (current_*, *_changed_at, pose_*, is_*) and meta keys."""
    result: Dict[str, Any] = {k: "" for k in _STATE_COLS}
    for k in _STATE_META_KEYS:
        result[k] = None
    try:
        conn = get_connection()
        row = conn.execute(
            "SELECT current_location, current_room, current_activity, "
            "current_feeling, location_changed_at, activity_changed_at, meta, "
            "pose_key, pose_flavor, "
            "is_sleeping, is_wet, is_intimate, decency_exempt "
            "FROM character_state WHERE character_name=?",
            (character_name,),
        ).fetchone()
        # No row is legitimate absence, not a read failure: a reset drops the
        # row on purpose and the profile's own values take over (default state).
        if row:
            result.update({
                "current_location": row[0] or "",
                "current_room": row[1] or "",
                "current_activity": row[2] or "",
                "current_feeling": row[3] or "",
                "location_changed_at": row[4] or "",
                "activity_changed_at": row[5] or "",
                "pose_key": row[7] or "",
                "pose_flavor": row[8] or "",
                "is_sleeping": bool(row[9]),
                "is_wet": bool(row[10]),
                "is_intimate": bool(row[11]),
                "decency_exempt": bool(row[12]),
            })
            try:
                meta = json.loads(row[6] or "{}")
                if strict and not isinstance(meta, dict):
                    raise ValueError(f"Character state metadata is not an object: {character_name}")
            except Exception:
                if strict:
                    raise
                swallowed(logger, "character._load_character_state: meta")
                meta = {}
            for k in _STATE_META_KEYS:
                if k in meta:
                    result[k] = meta[k]
    except Exception:
        if strict:
            raise
        swallowed(logger, "character._load_character_state: row")
    # Remove None placeholders so profile.get(k) reports missing keys.
    return {k: v for k, v in result.items() if v is not None}


def get_character_profile(character_name: str, *, strict: bool = False) -> Dict[str, Any]:
    """``_load_character_profile`` memoised per read scope (read_scope), a copy per call: keyed by
    ``(character_name, strict)``; ``save_character_profile`` clears the scope (plan 2026-11-24-figure-poll-caches,
    Task 5)."""
    if not read_scope.active():
        return _load_character_profile(character_name, strict=strict)
    return read_scope.memo("profile", (character_name, strict),
                           lambda: _load_character_profile(character_name, strict=strict))


def _load_character_profile(character_name: str, *, strict: bool = False) -> Dict[str, Any]:
    """Load a character profile from the DB.

    Runtime state (current_location/room/activity/feeling + *_changed_at)
    comes from character_state, not profile_json. Soul Markdown files
    (tasks.md, personality.md, etc.) are read by _inject_soul_md_values.
    Their fields are removed from profile_json on save, so reads must inject
    them again or the ThoughtLoop would lack fields such as character_task.

    There is no JSON fallback (DATA-17): world data is DB-only, nothing has
    written ``character_profile.json`` since the migration, and the fallback
    turned a DB error into "a character without a personality" instead of a
    visible failure. A DB error is logged at ERROR with its traceback; an
    unknown character yields the empty default profile the callers expect.

    ``strict=True`` propagates storage/decoding errors and missing rows instead
    of returning a replacement profile. Existing callers retain their defaults.
    """
    try:
        read_scope.tally("profile")
    except Exception:  # noqa: BLE001 — statistics never disturb a read
        pass
    try:
        conn = get_connection()
        row = conn.execute(
            "SELECT profile_json, config_json, template FROM characters WHERE name=?",
            (character_name,),
        ).fetchone()
        if row:
            profile = json.loads(row[0] or "{}")
            if strict and not isinstance(profile, dict):
                raise ValueError(f"Character profile is not an object: {character_name}")
            profile.setdefault("character_name", character_name)
            profile.update(_load_character_state(character_name, strict=strict))
            # Inject per-character configuration from config_json for consumers.
            try:
                cfg = json.loads(row[1] or "{}")
                if strict and not isinstance(cfg, dict):
                    raise ValueError(f"Character config is not an object: {character_name}")
                for k in _CONFIG_KEYS_IN_PROFILE:
                    if k in cfg and k not in profile:
                        profile[k] = cfg[k]
            except Exception:
                if strict:
                    raise
                swallowed(logger, "character._load_character_profile: config")
            # Inject the template name from its column: is_feature_enabled()
            # reads profile["template"] to resolve feature defaults. Without
            # it every character would use human-default with features off.
            tmpl_name = (row[2] or "").strip()
            if tmpl_name and "template" not in profile:
                profile["template"] = tmpl_name
            _overlay_locked_fields(conn, profile)
            _inject_soul_md_values(character_name, profile, strict=strict)
            return profile
    except Exception as e:
        if strict:
            raise
        logger.error("get_character_profile DB error for %s: %s",
                     character_name, e, exc_info=True)

    if strict:
        raise LookupError(f"Character not found: {character_name}")
    return {
        "character_name": character_name,
        "character_personality": "",
        "character_appearance": "",
        "created_by": ""
    }


def _overlay_locked_fields(conn, profile: Dict[str, Any]) -> None:
    """A linked character reads its LOCKED fields live from its leader.

    ``linked_characters.LOCKED_PROFILE_FIELDS`` (gender, age) are never stored
    on a body (``save_character_profile`` strips them); the leader's current
    value is put in on every read — ONE extra query, only for a body. A value
    the leader does not have is absent on the body too.
    """
    leader = str(profile.get("linked_to") or "").strip()
    if not leader:
        return
    from app.core.linked_characters import LOCKED_PROFILE_FIELDS
    cols = ", ".join(f"json_extract(profile_json, '$.{k}')" for k in LOCKED_PROFILE_FIELDS)
    row = conn.execute(
        f"SELECT {cols} FROM characters WHERE name=? AND json_valid(profile_json)",
        (leader,)).fetchone()
    for i, key in enumerate(LOCKED_PROFILE_FIELDS):
        value = row[i] if row else None
        if value is None:
            profile.pop(key, None)
        else:
            profile[key] = value


def _inject_soul_md_values(character_name: str, profile: Dict[str, Any], *,
                           strict: bool = False) -> None:
    """Inject the values of the soul/*.md files into the profile dict.

    ``source_file`` fields are stripped from profile_json on save (the MD file
    is the source of truth). On load the value has to be injected again, or
    consumers such as the ThoughtLoop (character_task) or the prompt builder
    (personality, beliefs, ...) would see empty strings.

    The FILE always wins — a value still sitting in the blob (from before the
    strip landed, or from an import of an older export) is overwritten, and an
    empty file clears it. Anything else resurrects a stale value that no UI
    shows and no reset can reach.
    """
    try:
        template_id = profile.get("template", "")
        if not template_id:
            return
        from app.core.linked_characters import soul_owner
        from app.models.character_template import load_source_file, soul_source_fields
        # The template's (key, source_file) pairs, cached with the template —
        # never a deep copy of the whole template on every profile load.
        for key, source_file in soul_source_fields(template_id):
            # ONE reader for everybody: load_source_file is what the
            # prompt builder uses, and it drops empty `## Section`
            # headings. A scaffold file is therefore empty here too —
            # otherwise consumers would receive bare headings as if they
            # were a personality.
            # A linked character's SHARED sections are its leader's file.
            profile[key] = load_source_file(
                soul_owner(character_name, source_file), source_file)
    except Exception as e:
        if strict:
            raise
        logger.debug("_inject_soul_md_values for %s: %s", character_name, e)


def get_character_language(character_name: str, *,
                           profile: Optional[Dict[str, Any]] = None) -> str:
    """Return the character language code (e.g. 'de', 'en'); default: 'de'.

    ``profile``: an already-loaded profile to read from (see
    ``get_character_current_location``)."""
    if profile is None:
        profile = get_character_profile(character_name)
    return profile.get("language", "") or "de"


def get_character_language_instruction(character_name: str) -> str:
    """Build the system-prompt language instruction from the character profile.

    The language field yields an instruction such as 'Always respond in German.'
    If absent, use the user-level language_instruction.
    """
    profile = get_character_profile(character_name)
    lang_code = profile.get("language", "")

    if lang_code:
        lang_name = LANGUAGE_MAP.get(lang_code, lang_code)
        return f"Always respond in {lang_name}."

    # Fallback: user-level language_instruction
    from app.models.account import get_user_language_instruction
    return get_user_language_instruction()


#: ``characters.status`` of a recycled temporary NPC — kept as a profile,
#: standing nowhere (plan-npc-auto-spawn.md § 3). The pool's own semantics
#: (wipe at boot, cap, recycle) are bound to this value only.
POOLED_STATUS = "pooled"

#: ``characters.status`` of a linked character's family member that stands
#: nowhere right now (``app.core.linked_characters``): it exists — its
#: relationships and memories stay visible — but it is in no roster, no
#: payload, no earshot list and never recycled, wiped or capped.
DORMANT_STATUS = "dormant"

#: ``characters.status`` of a character without an accepted age in a world
#: variant (``app.core.variant_gate``, the only writer): it exists with its
#: chats, memories and things, but is out of every roster until its age is valid.
RETIRED_STATUS = "retired"

#: Every status that means "exists, but stands nowhere in the world". A
#: character in the world has the empty status.
OUT_OF_WORLD_STATUSES = frozenset((POOLED_STATUS, DORMANT_STATUS, RETIRED_STATUS))


def is_out_of_world(status: str) -> bool:
    """Whether a ``characters.status`` value keeps the character out of the world."""
    return (status or "") in OUT_OF_WORLD_STATUSES


def _is_real_character(name: str) -> bool:
    """The ONE roster rule: is this name a playable character?

    Excluded are names with a leading underscore (internal system characters
    like _messaging_frame) and the reserved names (login accounts, sentinels).
    Module-level on purpose — every presence path has to answer this the same
    way, otherwise a system row shows up in one earshot list and not in the
    other.
    """
    if not name or name.startswith("_"):
        return False
    if name.lower() in _RESERVED_NAMES:
        return False
    return True


def _expression_profile_write(save):
    """Serialize explicit set selection with catalog deletion and profile writes."""
    from functools import wraps
    @wraps(save)
    def guarded(character_name, profile, *args, **kwargs):
        import sqlite3
        from contextlib import nullcontext
        from app.core.keyed_lock import keyed_lock
        from app.core.pose_catalog_edit import catalog_txn, CatalogEditError
        from app.core.expression_sets import catalog_snapshot
        from app.core.paths import StorageNotInitialised
        with keyed_lock("character_profile", character_name):
            try:
                row = get_connection().execute("SELECT profile_json FROM characters WHERE name=?", (character_name,)).fetchone()
                old = json.loads(row[0] or "{}") if row else {}
                from app.core import variant_gate
                refused = variant_gate.refuses_change(character_name, old if row else None, profile)
                if refused:
                    logger.error("Profile not stored: %s", variant_gate.refusal_text(character_name, refused))
                    return False
                selected = str(profile.get("expression_set") or "")
                changed = row is None or selected != str(old.get("expression_set") or "")
                with catalog_txn("expression") if changed and selected else nullcontext():
                    if changed and selected and selected not in catalog_snapshot().sets:
                        logger.error("Profile not stored: unknown expression set %r for %s", selected, character_name)
                        return False
                    return save(character_name, profile, *args, **kwargs)
            except (sqlite3.Error, OSError, StorageNotInitialised, json.JSONDecodeError, CatalogEditError) as exc:
                logger.error("Profile not stored for %s: %s", character_name, exc)
                return False
    return guarded


@_expression_profile_write
def save_character_profile(character_name: str, profile: Dict[str, Any],
                           create_new: bool = False) -> bool:
    """Stores a character's profile in the DB.

    Makes sure the soul MD files required by the template exist (missing ones
    are created from shared/templates/soul/).

    ``create_new``: only the explicit character creation (POST
    /characters/create) may create new characters. Every other call site is an
    update of an EXISTING character — an unknown name there is treated as a bug
    (e.g. an LLM handed through "Marren" instead of "Marren Edwinsdottir") and
    the write is dropped. With ``create_new`` the name also has to satisfy the
    shared name rule (``app.core.character_name``).

    Returns True when the row was committed, False when NOTHING was stored —
    a reserved, invalid or unknown name, or a failed write (DATA-13). The
    failure used to be a log line the caller could not see: ``POST
    /characters/{name}/profile`` answered ``{"status": "success"}``, the UI
    showed the new value (it is in the returned dict) and it was gone after
    the next reload.
    The function does NOT raise: of its ~230 call sites almost none sits in a
    try that expects an exception, and a good many sit in a broad
    ``except Exception: logger.debug(...)`` — raising would make the failure
    LESS visible, not more. It is logged at ERROR with its traceback instead,
    and the boolean lets a caller that reports success check.
    """
    if character_name.lower() in _RESERVED_NAMES:
        logger.warning("save_character_profile: reserved name '%s' skipped",
                       character_name)
        return False

    # THE LAST LINE OF DEFENCE for the name rule (app/core/character_name.py).
    # Only on creation: an existing character is never re-validated, so a name
    # from an older world keeps loading and saving. Every creator checks the
    # name itself first — that is where the user gets a real message; this one
    # exists so a creator nobody thought of cannot slip a name past the rule.
    # Consistent with the never-raise contract: False plus a WARNING line.
    if create_new:
        _name_problem = character_name_problem(character_name)
        if _name_problem is not None:
            logger.warning(
                "save_character_profile: '%s' is not a valid character name "
                "(%s) — nothing created", character_name, _name_problem.code)
            return False

    # Unless create_new is set, the character must already exist.
    if not create_new:
        _exists = False
        try:
            _exists = _character_row_exists(get_connection(), character_name)
        except Exception:
            pass
        if not _exists:
            try:
                _exists = (get_user_characters_dir() / character_name).is_dir()
            except Exception:
                pass
        if not _exists:
            logger.warning(
                "save_character_profile: Character '%s' existiert nicht — "
                "kein Save (Geister-Character verhindert). Wenn das ein "
                "neuer Charakter sein soll, ueber POST /characters/create "
                "anlegen.", character_name)
            return False

    # The outfit text a temporary NPC WEARS and its hair field (npc_assets.figure_inputs), read before they are
    # overwritten —
    # every asset of such an NPC (portrait, T-pose, mesh signature, default
    # expression variant) is keyed by it, so a change has to re-queue the
    # finishing job. The WORN text, not the description alone: undressed
    # (`outfit_worn` off) signs as "no clothes" and is a cache entry of its
    # own. Only for an EXISTING temporary NPC: a creation has no old
    # value, and a full character's wardrobe is the structured outfit system.
    _old_outfit: Optional[str] = None
    try:
        if not create_new and is_temporary_npc(character_name):
            from app.core.npc_assets import figure_inputs
            _old_outfit = figure_inputs(get_character_profile(character_name) or {})
    except Exception as _oe:  # noqa: BLE001 — a save must never fail for this
        logger.debug("outfit-edit hook: reading the old outfit of %s failed: %s",
                     character_name, _oe)

    # Materialize the character directory — the soul MD files below live in
    # it, and the existence heuristics of the other save paths read it.
    get_character_dir(character_name, create=True)

    profile["character_name"] = character_name
    profile["created_by"] = ""
    # Remove unused fields from the retired outfit system.
    for _legacy in ("current_outfit", "outfit_last_changed", "outfit_last_location"):
        profile.pop(_legacy, None)

    # Extract runtime state into character_state, not profile_json.
    # Only supplied keys are transferred; missing keys leave existing state intact.
    state_values: Dict[str, str] = {}
    for k in _STATE_COLS:
        if k in profile:
            state_values[k] = profile.pop(k) or ""
    # A dormant linked member stands nowhere — the family's one place is the
    # present member's (linked_characters.placement_owner): a profile save
    # never gives it a location or room of its own.
    if (state_values.get("current_location") or state_values.get("current_room")):
        from app.core.linked_characters import placement_owner
        if placement_owner(character_name) != character_name:
            state_values.pop("current_location", None)
            state_values.pop("current_room", None)
    # Typed state columns (pose_*, is_*) need their own casts.
    state_typed: Dict[str, Any] = {}
    for name, _sql_type, _read_cast, write_cast in _STATE_TYPED_COLS:
        if name in profile:
            state_typed[name] = write_cast(profile.pop(name))
    state_meta: Dict[str, Any] = {}
    for k in _STATE_META_KEYS:
        if k in profile:
            state_meta[k] = profile.pop(k)
    # Extract per-character user configuration into config_json.
    config_patch: Dict[str, Any] = {}
    for k in _CONFIG_KEYS_IN_PROFILE:
        if k in profile:
            config_patch[k] = profile.pop(k)

    # Soul files (`source_file` fields): the MD file is the source of truth, so
    # those keys must never reach profile_json. A creation path (World Dev, the
    # create form) may still HAND US a value — it is written into the empty MD
    # file first, then dropped from the profile. Both steps run BEFORE the DB
    # write: stripping afterwards would leave the value in the blob, where no
    # UI shows it and no reset reaches it, and it would outlive the file.
    try:
        ensure_soul_files(character_name, profile=profile)
        populate_soul_files_from_profile(character_name, profile=profile)
        from app.models.character_template import get_template as _gt, source_file_keys
        _tmpl = _gt(profile.get("template", ""))
        if _tmpl:
            for _key in source_file_keys(_tmpl):
                profile.pop(_key, None)
    except Exception as _se:
        logger.debug("ensure/populate soul files failed for %s: %s", character_name, _se)

    # A LINKED character never stores its locked fields: they are read live
    # from the leader (``_overlay_locked_fields``), so a read-modify-write of
    # the body must not copy the leader's value into the body's blob.
    _linked_to = str(profile.get("linked_to") or "").strip()
    if _linked_to:
        from app.core.linked_characters import LOCKED_PROFILE_FIELDS
        for _key in LOCKED_PROFILE_FIELDS:
            profile.pop(_key, None)

    # Store the stripped profile in the DB blob.
    profile_to_store = profile
    from app.core import variant_gate
    _own_age = variant_gate.own_refused_age(character_name) if _linked_to else None
    if _own_age is not None:
        profile_to_store = {**profile, "age": _own_age}

    # Write to the DB.
    now = utc_now_iso()
    _stored = True
    _settled: list = []
    try:
        with transaction() as conn:
            _status = variant_gate.status_on(conn, character_name)
            # Read existing config_json so the config patch can be merged
            existing_config: Dict[str, Any] = {}
            _crow = _read_config_json_row(conn, character_name)
            if _crow:
                try:
                    existing_config = json.loads(_crow[0] or "{}")
                except Exception:
                    existing_config = {}
            if config_patch:
                existing_config.update(config_patch)
            conn.execute("""
                INSERT INTO characters (name, template, profile_json, config_json,
                    created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    template=excluded.template,
                    profile_json=excluded.profile_json,
                    config_json=excluded.config_json,
                    updated_at=excluded.updated_at
            """, (
                character_name,
                profile_to_store.get("template", ""),
                json.dumps(profile_to_store, ensure_ascii=False),
                json.dumps(existing_config, ensure_ascii=False),
                now,
                now,
            ))
            # Load existing state; update only supplied columns so a profile-only
            # save without runtime keys does not accidentally clear the state.
            existing_state = {c: "" for c in _STATE_COLS}
            existing_meta: Dict[str, Any] = {}
            _srow = conn.execute(
                "SELECT current_location, current_room, current_activity, "
                "current_feeling, location_changed_at, activity_changed_at, meta "
                "FROM character_state WHERE character_name=?",
                (character_name,),
            ).fetchone()
            if _srow:
                existing_state = {
                    "current_location": _srow[0] or "",
                    "current_room": _srow[1] or "",
                    "current_activity": _srow[2] or "",
                    "current_feeling": _srow[3] or "",
                    "location_changed_at": _srow[4] or "",
                    "activity_changed_at": _srow[5] or "",
                }
                try:
                    existing_meta = json.loads(_srow[6] or "{}")
                except Exception:
                    existing_meta = {}
            merged_state = dict(existing_state)
            merged_state.update(state_values)
            existing_meta.update(state_meta)
            meta_json = json.dumps(existing_meta, ensure_ascii=False)
            # Insert core columns; update typed columns separately because their
            # values are optional and supplied only when explicitly set.
            conn.execute("""
                INSERT INTO character_state
                (character_name, current_location, current_room,
                 current_activity, current_feeling,
                 location_changed_at, activity_changed_at, meta)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(character_name) DO UPDATE SET
                    current_location=excluded.current_location,
                    current_room=excluded.current_room,
                    current_activity=excluded.current_activity,
                    current_feeling=excluded.current_feeling,
                    location_changed_at=excluded.location_changed_at,
                    activity_changed_at=excluded.activity_changed_at,
                    meta=excluded.meta
            """, (
                character_name,
                merged_state["current_location"],
                merged_state["current_room"],
                merged_state["current_activity"],
                merged_state["current_feeling"],
                merged_state["location_changed_at"],
                merged_state["activity_changed_at"],
                meta_json,
            ))
            # Update typed fields only when supplied by the caller.
            if state_typed:
                set_parts = []
                values: List[Any] = []
                for name, value in state_typed.items():
                    set_parts.append(f"{name}=?")
                    values.append(value)
                values.append(character_name)
                conn.execute(
                    f"UPDATE character_state SET {', '.join(set_parts)} "
                    f"WHERE character_name=?",
                    values,
                )
            _settled = variant_gate.settle_saved(conn, character_name, profile_to_store, _status)
    except Exception as e:
        logger.error("save_character_profile DB error for %s: %s",
                     character_name, e, exc_info=True)
        _stored = False
    # The profile may have changed: a read scope of this context must not serve the old one (read_scope).
    read_scope.clear()

    # Restore popped runtime keys to the caller's dictionary, including
    # after a failed save; callers expect their supplied keys to remain.
    profile.update(state_values)
    for k, v in state_meta.items():
        profile[k] = v
    for name, value in state_typed.items():
        # Read cast: restore the same bool/int types used on reload.
        read_cast = next((rc for n, _t, rc, _wc in _STATE_TYPED_COLS if n == name),
                         lambda v: v)
        profile[name] = read_cast(value)

    # The cached link map follows a changed link or shared-section list.
    if _stored:
        from app.core.linked_characters import note_saved
        note_saved(character_name, _linked_to, profile_to_store.get("shared_soul_sections"))
        variant_gate.finish(_settled)

    # A re-dressed temporary NPC needs its pictures again — see
    # npc_assets.on_outfit_description_changed for the rule (and for why the
    # NPC is NOT pooled for it). Swallowed on purpose: no profile save may
    # fail because a queue submit did.
    # ONLY after a stored write: re-rendering an NPC for an outfit that never
    # reached the DB is exactly the "as if it had been saved" the review
    # asked for (DATA-13) — the picture would then contradict the profile.
    if _stored and _old_outfit is not None:
        try:
            from app.core.npc_assets import figure_inputs, on_outfit_description_changed
            on_outfit_description_changed(character_name, _old_outfit, figure_inputs(profile))
        except Exception as _he:  # noqa: BLE001
            logger.debug("outfit-edit hook failed for %s: %s",
                         character_name, _he)

    return _stored


def is_temporary_npc(character_name: str, *, profile: Optional[Dict[str, Any]] = None) -> bool:
    """True when this character's TEMPLATE marks it as a temporary NPC.

    The template is the single source of truth (feature ``temporary_npc``), so
    a second NPC kind is another template JSON and not another code path. The
    lookup fails CLOSED — see ``character_template.template_feature``.
    ``profile``: the caller's already loaded profile (no second read).
    """
    if not character_name:
        return False
    from app.models.character_template import template_feature
    return template_feature(character_name, "temporary_npc", profile=profile)


def list_temporary_npcs() -> List[str]:
    """All LIVING characters whose template marks them as temporary NPCs.

    Pooled NPCs are not in the world (see ``list_available_characters``), so
    they are not here either — the TTL sweep, the slot count and the hard cap
    all ask this question about the living.
    """
    return [n for n in list_available_characters() if is_temporary_npc(n)]


def get_character_status(character_name: str, *, strict: bool = False) -> str:
    """Lifecycle status of the character row: '' (in the world), 'pooled',
    'dormant' or 'retired' (see ``OUT_OF_WORLD_STATUSES``). A read error answers '' as well — or raises with
    ``strict``, for a caller that must not take "unreadable" for "in the world"."""
    if not character_name:
        return ""
    try:
        row = get_connection().execute(
            "SELECT COALESCE(status,'') FROM characters WHERE name=?",
            (character_name,)).fetchone()
        return (row[0] or "") if row else ""
    except Exception:
        if strict:
            raise
        swallowed(logger, "character.get_character_status")
        return ""


def _interrupt_prop_action(character_name: str, reason: str) -> None:
    """A setter changed ``character_name``: its furniture run (only an
    explicitly loaded internal executor participates before cutover) and its
    free pair's approach are interrupted.

    Call before profile/place locks: owner callbacks acquire their own run
    locks and may remove the exact owned journey/partner interaction.
    """
    import sys
    engine = sys.modules.get("app.core.prop_action_engine")
    if engine is not None:
        engine.interrupt_after_locks(character_name, reason)
    # The same change ends a free pair's approach the character walks or
    # waits in (plan E5 decision 14b; index only, cancelled after the locks).
    from app.core import pair_orders
    pair_orders.cancel_for_actor(character_name, reason)


def _notify_prop_presence(location_id: str, room_id: str) -> None:
    import sys
    engine = sys.modules.get("app.core.prop_action_engine")
    if engine is not None and location_id and room_id:
        from app.core.keyed_lock import _after_locks
        _after_locks(lambda: engine.presence_changed(location_id, room_id))


def set_character_status(character_name: str, status: str) -> bool:
    """Set the row's lifecycle status. '' puts a character back in the world.

    In a world variant a character without an accepted age stays (or becomes)
    retired: the status asked for is only remembered, and the answer is False."""
    if not character_name:
        return False
    from app.core import variant_gate
    if variant_gate.is_variant() and character_row_exists(character_name):
        return _set_status_in_variant(character_name, (status or "").strip())
    if status:
        _interrupt_prop_action(character_name, "pooled")
    old_presence = (get_character_current_location(character_name), get_character_current_room(character_name))
    try:
        with transaction() as conn:
            cur = conn.execute(
                "UPDATE characters SET status=?, updated_at=? WHERE name=?",
                ((status or "").strip(), utc_now_iso(), character_name))
        if cur.rowcount:
            _notify_prop_presence(*old_presence)
        return bool(cur.rowcount)
    except Exception as e:
        logger.error("set_character_status(%s, %r): %s", character_name, status, e)
        return False


def _set_status_in_variant(character_name: str, status: str) -> bool:
    """:func:`set_character_status` behind the age gate."""
    from app.core import variant_gate
    if status:
        _interrupt_prop_action(character_name, "pooled")
    old_presence = (get_character_current_location(character_name), get_character_current_room(character_name))
    try:
        with transaction() as conn:
            changes = variant_gate.write_status(conn, character_name, status)
    except Exception as e:
        logger.error("set_character_status(%s, %r): %s", character_name, status, e)
        return False
    variant_gate.finish(changes)
    if variant_gate.is_retired(character_name):
        logger.warning("set_character_status(%s, %r): retired, it has no accepted age", character_name, status)
        return False
    _notify_prop_presence(*old_presence)
    return True


def list_pooled_characters() -> List[str]:
    """Every pooled character row, oldest ``updated_at`` first.

    The order IS the recycling order: the pool is a FIFO, so the NPC that has
    been out of the world longest is the one a spawn re-uses and the one the
    pool cap drops.
    """
    try:
        rows = get_connection().execute(
            "SELECT name FROM characters WHERE COALESCE(status,'')=? "
            "ORDER BY updated_at ASC, name ASC", (POOLED_STATUS,)).fetchall()
        return [r[0] for r in rows if _is_real_character(r[0])]
    except Exception as e:
        logger.debug("list_pooled_characters: %s", e)
        return []


def _prune_party_memberships(conn, character_name: str) -> None:
    """Take a deleted character out of the JSON member/participant lists.

    ``parties.members`` and ``intents.participants`` name characters inside a
    JSON value, so no DELETE reaches them. A leftover member makes the travel
    ticker write a position for a name that no longer exists on every single
    tick (``_move_party_followers``), and a party whose last real follower is
    gone would keep its survivor in a one-person party. Rows that are left
    with nobody but the deleted character go entirely.
    """
    lowered = (character_name or "").strip().lower()
    if not lowered:
        return
    # (table, id column, json column) — the JSON is a list for parties and a
    # {role: name} dict for intents (same shapes character_reset prunes).
    for table, id_col, json_col in (("parties", "party_id", "members"),
                                    ("intents", "id", "participants")):
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name=?",
                            (table,)).fetchone():
            continue
        for row_id, raw in conn.execute(
                f"SELECT {id_col}, {json_col} FROM {table}").fetchall():
            try:
                members = json.loads(raw or "[]")
            except Exception:
                continue
            if isinstance(members, dict):
                kept: Any = {k: v for k, v in members.items()
                             if str(v).strip().lower() != lowered}
                changed = len(kept) != len(members)
                empty = not kept
            elif isinstance(members, list):
                kept = [m for m in members
                        if str(m).strip().lower() != lowered]
                changed = len(kept) != len(members)
                empty = not kept
            else:
                continue
            if not changed:
                continue
            if empty:
                conn.execute(f"DELETE FROM {table} WHERE {id_col}=?", (row_id,))
            else:
                conn.execute(f"UPDATE {table} SET {json_col}=? WHERE {id_col}=?",
                             (json.dumps(kept, ensure_ascii=False), row_id))


def delete_character(character_name: str) -> bool:
    """Remove a character completely: database rows and storage directory.

    Sweep tables with a character_name column and special references
    (relationships.from_char/to_char, llm_call_stats.agent_name,
    chat_messages.partner), then delete characters/<name>/.

    For a temporary NPC the OTHER characters' traces of it go too — a
    disposable NPC must not leave memory rows behind in the characters that
    met it. Own rows are covered by the sweep below; foreign ones are not,
    which is why the trace cleanup runs first (it needs the name to still
    resolve to a profile).

    Step 2b deletes the hairstyle items the character owns
    (``hairstyle_delete.delete_owned_items``).

    Step 0b detaches the character from the running mechanics that key on
    OTHER columns than ``character_name`` — the same sequence
    ``npc_pool.pool_npc`` runs when it retires an NPC. It has to happen
    BEFORE the sweep, because the engines need the profile (and the
    survivors') to still be readable: a leader that is only deleted from the
    ``characters`` table leaves its ``parties`` row behind, and every
    follower keeps reading ``role="follower"`` — losing the SetLocation verb
    (the avatar: its compass) for good, with no leader left to disband.
    """
    if not character_name or character_name.lower() in _RESERVED_NAMES:
        return False
    if (
        "/" in character_name
        or "\\" in character_name
        or "\x00" in character_name
        or character_name in (".", "..")
        or Path(character_name).name != character_name
    ):
        raise ValueError(f"Unsafe character_name for deletion: {character_name!r}")
    # A leader with linked bodies, or a present body standing in for its
    # dormant leader, is not deleted (``linked_characters.delete_refusal``).
    from app.core import linked_characters
    _refusal = linked_characters.delete_refusal(character_name)
    if _refusal:
        logger.warning("delete_character refused: %s", _refusal)
        return False
    _interrupt_prop_action(character_name, "deleted")

    from app.core import sync_topics
    old_loc = get_character_current_location(character_name) or ""
    old_room = get_character_current_room(character_name) or ""
    old_party = sync_topics.party_of(character_name).names

    # 0) Foreign traces — only for temporary NPCs (template-gated)
    try:
        if is_temporary_npc(character_name):
            from app.core.memory_service import cleanup_npc_traces
            cleanup_npc_traces(character_name)
    except Exception as e:
        logger.warning("delete_character: trace cleanup for %s failed: %s",
                       character_name, e)

    # 0b) Out of every running mechanic that assumes a present character —
    # party, pair interaction, journey. Each step is the engine's OWN public
    # entry, so the survivors get the full treatment (followers freed, the
    # partner stood up, the pair anchor released) instead of a bare DELETE.
    # Best effort per step: a failing detach must not stop the deletion, the
    # DB sweep below removes the rows either way.
    def _detach_party() -> None:
        from app.core.party_engine import (clear_invites_for, is_in_party,
                                           leave_party)
        if is_in_party(character_name):
            leave_party(character_name)
        clear_invites_for(character_name)

    def _detach_interaction() -> None:
        from app.core.interaction_engine import (clear_invites_for,
                                                 end_interaction)
        end_interaction(character_name, reason="deleted")
        clear_invites_for(character_name)

    def _detach_journey() -> None:
        # The figure is about to vanish: no position write, no cancel order,
        # and its travel order leaves the index at once (plan E6, review R3
        # W2 / R4 #2).
        from app.core.travel_engine import cancel_journey
        cancel_journey(character_name, write_pos=False, quiet=True, drop_now=True)

    for _step in (_detach_party, _detach_journey, _detach_interaction):
        try:
            _step()
        except Exception as e:  # noqa: BLE001
            logger.warning("delete_character: detach step %s for %s failed: %s",
                           _step.__name__, character_name, e)

    # 1) DB sweep
    from app.core.expression_regen import publication_lock, invalidate_publication
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name), publication_lock(character_name):
        invalidate_publication(character_name)
        try:
            stored_tx_1 = False
            with transaction() as conn:
                tables = [r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()]
                for tbl in tables:
                    cols = {c[1] for c in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                    if "character_name" in cols:
                        conn.execute(f"DELETE FROM {tbl} WHERE character_name=?", (character_name,))
                # Special columns: tables whose character reference has another name:
                # characters.name, relationships.from_char/to_char,
                # llm_call_stats.agent_name, chat_messages.partner.
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='characters'").fetchone():
                    conn.execute("DELETE FROM characters WHERE name=?", (character_name,))
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='relationships'").fetchone():
                    conn.execute("DELETE FROM relationships WHERE from_char=? OR to_char=?",
                                 (character_name, character_name))
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='llm_call_stats'").fetchone():
                    conn.execute("DELETE FROM llm_call_stats WHERE agent_name=?", (character_name,))
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='chat_messages'").fetchone():
                    conn.execute("DELETE FROM chat_messages WHERE partner=?", (character_name,))
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='chat_stat_evaluations'").fetchone():
                    conn.execute("DELETE FROM chat_stat_evaluations WHERE recipient=?", (character_name,))
                # Tables that reference a character through OTHER columns than
                # character_name — column names read off world_db_schema.py:
                # parties(party_id, leader, members), party_invites(inviter,
                # invitee), interaction_invites(inviter, invitee),
                # intents(owner, participants). Step 0b already ended the live
                # ones through the engines; this is the belt for rows whose
                # counterpart never got that far (a stale invitation, a party
                # row an earlier crash left behind).
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='parties'").fetchone():
                    conn.execute("DELETE FROM parties WHERE leader=?", (character_name,))
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='party_invites'").fetchone():
                    conn.execute("DELETE FROM party_invites WHERE inviter=? OR invitee=?",
                                 (character_name, character_name))
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='interaction_invites'").fetchone():
                    conn.execute("DELETE FROM interaction_invites WHERE inviter=? OR invitee=?",
                                 (character_name, character_name))
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='intents'").fetchone():
                    conn.execute("DELETE FROM intents WHERE owner=?", (character_name,))
                # quest_facts(mind, subject): what this character did for
                # quests and what others did with it (quests.delete_facts_about,
                # as raw SQL in this transaction). quest_runs stay: a run whose
                # bindings name the character is the quest engine's to break.
                # notifications(title = the character the notice is about):
                # a deleted character's notices point at nobody. room_furnish
                # stores the ROOM label in title — a room named like the
                # character keeps its notices.
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='notifications'").fetchone():
                    conn.execute("DELETE FROM notifications WHERE title=? AND kind<>'room_furnish'",
                                 (character_name,))
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='quest_facts'").fetchone():
                    conn.execute("DELETE FROM quest_facts WHERE mind=? OR subject=?",
                                 (character_name, character_name))
                _prune_party_memberships(conn, character_name)
                stored_tx_1 = True
        except Exception as e:
            logger.error("delete_character: DB error for %s: %s", character_name, e)
            return False

        from app.core import sync_topics
        if stored_tx_1:
            # A debounced outfit render / Build of the deleted character
            # must not fire (it would spend a render no undo takes back).
            try:
                from app.core.model_refs import cancel_character_timers
                cancel_character_timers(character_name)
            except Exception as e:  # noqa: BLE001
                logger.warning("delete_character: render timers of %s not "
                               "cancelled: %s", character_name, e)
            try:
                from app.core import figure_build
                figure_build.forget(character_name)
            except Exception as e:  # noqa: BLE001
                logger.warning("delete_character: Build state of %s not "
                               "dropped: %s", character_name, e)
            linked_characters.invalidate()
            _notify_prop_presence(old_loc, old_room)
            sync_topics.moved(character_name, old_loc, "")
        if stored_tx_1:
            sync_topics.avatars(old_party, ("presence", "notices"))
        # 2) Remove the storage directory — after the DB sweep. The cached
        #    thumbnails of its images go first (their key needs the live path).
        try:
            chars_base = get_user_characters_dir().resolve()
            if (
                not character_name
                or "/" in character_name
                or "\\" in character_name
                or "\x00" in character_name
                or character_name in (".", "..")
                or Path(character_name).name != character_name
            ):
                raise ValueError(f"Unsafe character_name for directory removal: {character_name!r}")
            char_dir = get_user_characters_dir() / character_name
            if char_dir.is_symlink() or char_dir.resolve().parent != chars_base:
                raise ValueError(f"Refusing rmtree outside characters dir: {char_dir}")
            images_dir = char_dir / "images"
            if images_dir.is_dir() and not images_dir.is_symlink():
                from app.core.thumbnails import forget_sources
                forget_sources(f for f in images_dir.iterdir() if f.is_file())
            if char_dir.exists():
                from app.models.character_template import invalidate_source_file
                for src_f in char_dir.rglob("*"):
                    if src_f.is_file() and src_f.suffix.lower() in (".md", ".txt"):
                        invalidate_source_file(src_f)
                import shutil
                shutil.rmtree(char_dir)
        except ValueError:
            raise
        except Exception as e:
            logger.warning("delete_character: directory of %s not removable: %s",
                           character_name, e)

        logger.info("Character '%s' deleted (DB + storage)", character_name)

    # 2b) Its hairstyles: items (garment of kind hair, owner = the character) that no item list shows and nothing
    #     else removes — their references and files went with the rows and the directory above. Only after the
    #     sweep stored (a failed delete keeps the character AND its hairstyles), outside the profile and publication
    #     locks.
    try:
        from app.core import hairstyle_delete
        hairstyle_delete.delete_owned_items(character_name)
    except Exception as e:  # noqa: BLE001 — what is left is an orphan for Characters → "Clean up hairstyles"
        logger.warning("delete_character: hairstyles of %s not deleted: %s", character_name, e)

    # 3) A quest run that binds this character can never be fulfilled: broken now, not at the next tick. Only
    #    after the DB sweep stored (a failed delete keeps the character AND its runs) and outside the profile and
    #    publication locks (it writes runs, deletes a news event and pushes notices). Best effort: the tick's
    #    reference check is the fallback.
    try:
        from app.core.quest_engine import on_character_deleted
        on_character_deleted(character_name)
    except Exception as e:  # noqa: BLE001
        logger.warning("delete_character: detaching the quest runs of %s failed: %s", character_name, e)
    return True


def get_character_personality(character_name: str) -> str:
    """Return a character's personality — the content of soul/personality.md.

    The profile carries it only as an injected value (_inject_soul_md_values);
    the file is the source of truth and the soul editor writes it.
    """
    if not character_name:
        return ""
    profile = get_character_profile(character_name)
    return profile.get("character_personality", "")


def _get_character_defaults() -> Dict[str, Any]:
    """Character default config. LLM selection is handled centrally by the router."""
    return {
        "tts_enabled": True,
        "tts_auto": False,
        "tts_model": "",
        "tts_voice": "",
        "tts_param": "",
        "tts_speaker_wav": "",
        "tool_format": "auto",
        # Agent-Loop scheduling weight: 1=Low, 2=Medium, 3=High. High agents
        # get picked 3x as often as Low. See app/core/agent_loop.py.
        "importance": 1,
        # Chat-LLM writes the RP, the Tool-LLM decides on tools afterwards;
        # mood is tracked from the first turn (template feature permitting).
        "chat_mode": "rp_first",
        "mood_tracking": True,
    }


#: True inside ``no_config_auto_create()`` (per context: a thread starts with
#: the default, False).
_NO_CONFIG_AUTO_CREATE: "contextvars.ContextVar[bool]" = contextvars.ContextVar(
    "no_config_auto_create", default=False)


@contextlib.contextmanager
def no_config_auto_create():
    """Inside this block ``get_character_config`` returns the defaults of a
    character without a stored config IN MEMORY instead of saving them — for a
    pure read that must leave no write behind (the World Dev media baseline is
    read before a journaled write, and a Discard could not undo a config the
    read itself created)."""
    token = _NO_CONFIG_AUTO_CREATE.set(True)
    try:
        yield
    finally:
        _NO_CONFIG_AUTO_CREATE.reset(token)


def get_character_config(character_name: str, *, profile=None,
                         strict: bool = False) -> Dict[str, Any]:
    """Return per-character configuration (LLM, Vision, TTS, etc.).

    The profile's 'language' field is injected as 'tts_language' so the
    TTS pipeline uses the correct language.

    There is no JSON fallback (DATA-17): world data is DB-only and nothing has
    written ``character_config.json`` since the migration — the reader only
    masked DB errors, which then looked like "this character has no config"
    and silently produced the defaults.

    Strict reads propagate storage/decoding failures and never auto-create config.
    """
    if not character_name:
        return {}

    # Reserved names (system, admin, user, ...) are not real characters;
    # return defaults without writing anything to disk. Without this guard
    # the auto-create branch below would call save_character_config which
    # rightly skips and emits a warning per call.
    if character_name.lower() in _RESERVED_NAMES:
        return dict(_get_character_defaults(), name=character_name)

    config = None

    # Read from the database
    try:
        row = _read_config_json_row(get_connection(), character_name)
        if row and row[0] and row[0] != "{}":
            config = json.loads(row[0])
        if strict:
            if row is None:
                raise LookupError(f"Character config not found: {character_name}")
            if row[0] and row[0] != "{}" and not isinstance(config, dict):
                raise ValueError(f"Character config is not an object: {character_name}")
            if config is None:
                config = _get_character_defaults()
    except Exception as e:
        if strict:
            raise
        logger.error("get_character_config DB error for %s: %s",
                     character_name, e, exc_info=True)

    if config is None:
        # Auto-create only when the character exists (a profile row or
        # character directory). Otherwise a call with an abbreviated name
        # from the LLM would create a ghost row.
        config = _get_character_defaults()
        _exists = False
        try:
            _exists = _character_row_exists(get_connection(), character_name)
        except Exception:
            pass
        if not _exists:
            try:
                _exists = (get_user_characters_dir() / character_name).is_dir()
            except Exception:
                pass
        if _exists and not _NO_CONFIG_AUTO_CREATE.get():
            # A mere read holds no lock, so the defaults go in only while the
            # row is still empty; what a writer stored meanwhile is the config.
            save_character_config(character_name, config, only_if_empty=True)
            try:
                config = {**config, **_stored_config_dict(get_connection(), character_name)}
            except Exception as e:
                logger.warning("get_character_config: re-reading %s failed: %s", character_name, e)
            logger.info("Default config stored for %s", character_name)
        else:
            logger.debug("get_character_config: '%s' existiert nicht — "
                         "Defaults nur in-memory zurueck (kein DB-Write)",
                         character_name)
    else:
        # Fill in fields that have a default but are missing in the stored
        # config — keeps existing characters in sync when new fields ship.
        for _key, _default in _get_character_defaults().items():
            config.setdefault(_key, _default)

    # Inject the name (for TTS, etc.)
    config["name"] = character_name

    # ONE profile load for both profile-derived fields below. They used to
    # take one each (``get_character_language`` plus the decency read), and
    # this function sits on hot loops — the travel ticker asks it per
    # character per tick through ``get_known_locations``.
    try:
        if profile is not None:
            _prof = profile
        elif strict:
            _prof = get_character_profile(character_name, strict=True)
        else:
            _prof = get_character_profile(character_name) or {}
    except Exception:
        if strict:
            raise
        swallowed(logger, "character.get_character_config: profile")
        _prof = {}

    # Inject the profile language as tts_language (profile takes precedence).
    # Same rule as ``get_character_language``: the profile's code, else 'de'.
    profile_lang = (_prof.get("language", "") or "") or "de"
    if profile_lang:
        config["tts_language"] = profile_lang

    # Load the profile decency_preference for the character editor —
    # a free-text style hint for outfit creation (replaces outfit_exceptions).
    config["decency_preference"] = _prof.get("decency_preference", "") or ""

    return config


def save_character_config(character_name: str, config: Dict[str, Any], *,
                          only_if_empty: bool = False) -> bool:
    """Save per-character configuration to the DB.

    This replaces the WHOLE stored config, so a caller that read it first holds
    ``keyed_lock("character_profile", name)`` around the read AND this write
    (``scripts/smoke_profile_rmw_lock.py`` guards it). ``only_if_empty`` stores
    nothing over a config that already exists (the defaults of a first read).

    Only update characters already created by save_character_profile or with an
    existing directory. An accidental partial name from LLM output must not create
    a ghost character.

    Return True on commit, False for reserved/unknown names or failed writes
    (DATA-13). Like save_character_profile, log errors with traceback, never raise."""
    if character_name.lower() in _RESERVED_NAMES:
        logger.warning("save_character_config: reservierter Name '%s' uebersprungen",
                       character_name)
        return False

    # Existence check: row in the characters table OR directory present
    try:
        _exists = _character_row_exists(get_connection(), character_name)
    except Exception:
        _exists = False
    if not _exists:
        try:
            _exists = (get_user_characters_dir() / character_name).is_dir()
        except Exception:
            pass
    if not _exists:
        logger.warning("save_character_config: Character '%s' existiert nicht — "
                       "kein DB-Insert (Geister-Character verhindert)",
                       character_name)
        return False

    now = utc_now_iso()
    try:
        with transaction() as conn:
            conn.execute("""
                INSERT INTO characters (name, template, profile_json, config_json,
                    created_at, updated_at)
                VALUES (?, '', '{}', ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    config_json=excluded.config_json,
                    updated_at=excluded.updated_at
                WHERE NOT ? OR COALESCE(characters.config_json, '') IN ('', '{}')
            """, (
                character_name,
                json.dumps(config, ensure_ascii=False),
                now,
                now,
                only_if_empty,
            ))
            from app.core import variant_gate
            _settled = variant_gate.settle_row(conn, character_name)
        variant_gate.finish(_settled)
        return True
    except Exception as e:
        logger.error("save_character_config DB error for %s: %s",
                     character_name, e, exc_info=True)
        return False


def get_character_appearance(character_name: str) -> str:
    """Return the character appearance with placeholders resolved."""
    if not character_name:
        return ""
    profile = get_character_profile(character_name)
    appearance = profile.get("character_appearance", "")
    if appearance and '{' in appearance:
        appearance = resolve_outfit_placeholders(appearance, character_name)
    return appearance


def get_character_current_location(character_name: str = "",
                                   profile: Optional[Dict[str, Any]] = None) -> str:
    """Return the character's current location.

    ``profile`` is an already-loaded profile: callers such as the worldmap loop
    pass it to avoid another DB read (like travel_engine.get_journey). The value
    comes from character_state and is injected by get_character_profile."""
    if not character_name:
        return ""
    if profile is None:
        profile = get_character_profile(character_name)
    return profile.get("current_location", "")


def get_known_locations(character_name: str) -> List[str]:
    """Return the character's known_locations list (always a list).

    Strict membership in location_visible_to_character: an empty list means
    no known places. Entry discovery and Discover rules extend it gradually.
    """
    if not character_name:
        return []
    cfg = get_character_config(character_name) or {}
    val = cfg.get("known_locations")
    if isinstance(val, list):
        return [str(v) for v in val if v]
    return []


def get_gallery_viewers(character_name: str) -> List[str]:
    """Return the character gallery access list.

    gallery_allowed_viewers lists avatars/characters allowed to browse this
    gallery in the player UI. An empty list permits only the owner.
    """
    if not character_name:
        return []
    cfg = get_character_config(character_name) or {}
    val = cfg.get("gallery_allowed_viewers")
    if isinstance(val, list):
        return [str(v) for v in val if v]
    return []


def can_view_gallery(viewer: str, owner: str) -> bool:
    """Whether viewer may see owner's gallery.

    Owners always see their own gallery; otherwise the owner's
    gallery_allowed_viewers list decides.
    """
    viewer = (viewer or "").strip()
    owner = (owner or "").strip()
    if not viewer or not owner:
        return False
    if viewer == owner:
        return True
    return viewer in get_gallery_viewers(owner)


def add_known_location(character_name: str, location_id: str) -> List[str]:
    """Add a location ID to known_locations idempotently and return the stored list.

    An already-known ID writes nothing. A failed save is logged and returns
    the list as it was before (what is actually stored).
    Create the field if absent, enabling strict mode for this character.
    The read-modify-write runs under ``keyed_lock("character_profile", name)``
    (re-entrant, so a caller may already hold it; a caller holding a places
    lock keeps the order places -> profile): discovery, rules and the World
    Dev known-places tool write the same list from different threads."""
    if not character_name or not location_id:
        return []
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        cfg = get_character_config(character_name) or {}
        existing = cfg.get("known_locations")
        if not isinstance(existing, list):
            existing = []
        stored = [str(v) for v in existing if v]
        if location_id in stored:
            return stored
        known = stored + [location_id]
        cfg["known_locations"] = known
        if not save_character_config(character_name, cfg):
            logger.warning("add_known_location: saving %r for %s failed",
                           location_id, character_name)
            return stored
    return known


def set_known_locations(character_name: str, location_ids: List[str]) -> List[str]:
    """Replace the entire known_locations list with the editor's desired state.

    Unlike add_known_location, this also removes entries. An empty list means
    no known locations; strict mode remains active because the field exists.
    Deduplicate while preserving order. Raises RuntimeError when the list was
    not stored.
    """
    if not character_name:
        return []
    seen: set = set()
    known: List[str] = []
    for v in (location_ids or []):
        s = str(v).strip()
        if s and s not in seen:
            seen.add(s)
            known.append(s)
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        cfg = get_character_config(character_name) or {}
        cfg["known_locations"] = known
        if not save_character_config(character_name, cfg):
            raise RuntimeError(f"The known places of '{character_name}' were not stored")
    return known


def _stored_config_dict(conn, character_name: str) -> Dict[str, Any]:
    """The stored ``config_json`` of a character as it is — no defaults, no
    injected fields, no auto-create. ``""``/NULL/``"{}"`` read as ``{}``; a
    missing row is a LookupError, a blob that is no JSON object a ValueError."""
    row = _read_config_json_row(conn, character_name)
    if row is None:
        raise LookupError(f"no character {character_name!r}")
    cfg = json.loads(row[0]) if row[0] else {}
    if not isinstance(cfg, dict):
        raise ValueError(f"the config of {character_name} is not an object")
    return cfg


def stored_known_locations(character_name: str) -> Tuple[bool, Any]:
    """``(key present, value as stored)`` of the ``known_locations`` key in
    the STORED config — read without :func:`get_character_config`, which
    fills in the defaults and auto-creates a whole default config for an
    empty one (a write a mere read must not do where the caller journals
    exact inverses: World Dev). The value is returned as it is stored (a
    list normally; ``None`` when the key is missing) — the caller decides
    what a value that is no list means. A read error propagates."""
    cfg = _stored_config_dict(get_connection(), character_name)
    if "known_locations" not in cfg:
        return False, None
    return True, copy.deepcopy(cfg["known_locations"])


def write_known_locations(character_name: str, value: Optional[List[Any]]) -> bool:
    """Patch ONLY the ``known_locations`` key of the stored config (``None``
    removes the key) — every other key, the defaults NOT stored and
    ``updated_at`` stay as they are, so the World Dev undo of an add gives
    back the same bytes (the config is re-serialised the way
    :func:`save_character_config` writes it; an empty object is ``"{}"``,
    the column default). Under ``keyed_lock("character_profile", name)``
    (the caller may already hold it). Returns False when nothing was stored
    (unknown character, a blob that is no object, a failed write)."""
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        try:
            with transaction() as conn:
                cfg = _stored_config_dict(conn, character_name)
                if value is None:
                    cfg.pop("known_locations", None)
                else:
                    cfg["known_locations"] = list(value)
                conn.execute("UPDATE characters SET config_json=? WHERE name=?",
                             (json.dumps(cfg, ensure_ascii=False) if cfg else "{}",
                              character_name))
                from app.core import variant_gate
                settled = variant_gate.settle_row(conn, character_name)
            variant_gate.finish(settled)
            return True
        except Exception as e:
            logger.error("write_known_locations failed for %s: %s", character_name, e,
                         exc_info=True)
            return False


def _schedule_background_variant(character_name: str) -> None:
    """Warm the worn outfit's set-local expression without activity variants."""
    if not character_name:
        return
    try:
        from app.core.expression_regen import trigger_expression_generation, expression_snapshot
        profile = get_character_profile(character_name) or {}
        mood = profile.get("current_feeling", "") or ""
        trigger_expression_generation(expression_snapshot(character_name, mood))
    except Exception as _e:
        logger.debug("Background variant trigger for %s failed: %s",
                     character_name, _e)


def get_movement_target(character_name: str,
                        profile: Optional[Dict[str, Any]] = None) -> str:
    """Returns the currently targeted travel destination location id (or '').

    ``profile``: an already-loaded profile to read from (see
    ``get_character_current_location``). ``movement_target`` is a
    ``character_state.meta`` key, injected on load like the state columns.
    """
    if not character_name:
        return ""
    if profile is None:
        profile = get_character_profile(character_name) or {}
    return (profile.get("movement_target") or "").strip()


def set_movement_target(character_name: str, location_id: str) -> bool:
    """Sets the travel target id. Clearing it (empty id) or pointing it at a
    different target than the stored journey's drops the journey dict —
    target and journey always live and die together. Returns persistence success."""
    if not character_name:
        return False
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3): ``journey``
    # is a profile_json key and the save writes the whole blob, so a stale read
    # here revives a cancelled journey or drops a running one. Leaf block — it
    # calls nothing that takes this lock again (keyed_lock is re-entrant anyway).
    dropped = None
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        new_target = (location_id or "").strip()
        profile["movement_target"] = new_target
        j = profile.get("journey")
        if not new_target or (isinstance(j, dict) and j.get("target") != new_target):
            dropped = profile.pop("journey", None)
        saved = save_character_profile(character_name, profile)
    if saved and isinstance(dropped, dict):
        # The journey ends here, not through cancel_journey: its order ends
        # through the same exit (plan E6 decision 8) — the pure point
        # written, the order retired, a cancel order published.
        from app.core import travel_orders
        travel_orders.dropped(character_name, dropped)
    return saved


def clear_movement_target(character_name: str) -> bool:
    """Clears the travel target — e.g. after arrival, a teleport override, or
    when the path suddenly stops being walkable. Returns persistence success."""
    return set_movement_target(character_name, "")


def _room_name_for(room_id: str, location_id: str = "",
                   lang: str = "") -> str:
    """Display name of a room (or the id as fallback).

    ``location_id`` is what makes the answer unambiguous — room ids repeat
    across locations (every one of them owns the reserved ground room). The
    ground's reserved id is never returned: unnamed, it answers with the
    translated default, which ``world.get_ground_name`` owns.
    """
    if not room_id:
        return ""
    try:
        row = _room_name_row(get_connection(), room_id, location_id)
        if row and row[0]:
            return row[0]
    except Exception:
        pass
    # Lazy, like every other world import in this module.
    from app.models.world import GROUND_ROOM_ID, get_ground_name
    if room_id == GROUND_ROOM_ID:
        return get_ground_name(location_id, lang)
    return room_id


def _drag_party_followers_to_location(character_name: str, location: str) -> None:
    """Party drag: when the moved character leads a party, every follower is
    pulled to the same location. ``_party_drag=True`` on the recursive call
    keeps a dragged follower from triggering another drag. Followers are never
    leaders themselves (party_followers then returns []), the kwarg is the
    extra safety brake."""
    try:
        from app.core.party_engine import party_followers
        for _follower in party_followers(character_name):
            if _follower and _follower != character_name:
                save_character_current_location(_follower, location,
                                                _party_drag=True)
    except Exception as _pe:
        from app.core.log import get_logger
        get_logger("character_model").debug(
            "Party-Drag (location) fehlgeschlagen: %s", _pe)


def _drag_party_followers_to_room(character_name: str, room_id: str) -> None:
    """Party drag (room): when the leader changes rooms, every follower is
    pulled into the same room. ``_party_drag`` prevents recursion."""
    try:
        from app.core.party_engine import party_followers
        leader_location = get_character_current_location(character_name)
        for _follower in party_followers(character_name):
            if _follower and _follower != character_name:
                if get_character_current_location(_follower) != leader_location:
                    logger.debug("Party room drag: skipping %s outside leader %s's location %s",
                                 _follower, character_name, leader_location)
                    continue
                save_character_current_room(_follower, room_id,
                                            _party_drag=True)
    except Exception as _pe:
        from app.core.log import get_logger
        get_logger("character_model").debug(
            "Party-Drag (room) fehlgeschlagen: %s", _pe)


def _movement_trace(character_name: str, location_id: str, room_id: str,
                    content: str, *, sync_stored: bool = True) -> None:
    """C1: movement trace as a storyteller line in the perception stream, so
    that room changes are visible in the /play chat + observer (gold/italic) —
    instead of a silent exit that mutes the conversation.

    No narration anchor here (unlike the other storyteller lines): a trace is
    always ABOUT a location — leaving/entering a named place or changing rooms
    inside one — and the guard below drops anything without one. The open road
    between two places produces no trace at all."""
    if not (character_name and location_id and content):
        return
    try:
        from app.core.perception import record_utterance, STORYTELLER_SPEAKER
        record_utterance(speaker=STORYTELLER_SPEAKER, content=content, volume="normal",
                         location_id=location_id, room_id=room_id or "",
                         addressees=[], source="movement", sync_stored=sync_stored)
    except Exception as _e:
        from app.core.log import get_logger
        get_logger("character_model").debug("movement trace failed: %s", _e)


def _room_in_location(room_id: str, location_id: str) -> bool:
    """Whether room_id belongs to location_id (room-change guard)."""
    if not (room_id and location_id):
        return False
    try:
        from app.models.world import get_location_by_id
        loc = get_location_by_id(location_id) or {}
        return any((r.get("id") or "") == room_id for r in (loc.get("rooms") or []))
    except Exception:
        swallowed(logger, "character._room_in_location")
        return False


def _suggest_follow_after_move(leaver: str, from_loc: str, from_room: str,
                               to_loc: str, to_room: str, to_label: str) -> None:
    """C2b: After a room/location change, prompt engaged NPCs in the old room
    to decide whether to follow (loop-side gate and cooldown). Import lazily
    to avoid the character/agent_loop cycle."""
    try:
        from app.core.agent_loop import get_agent_loop
        get_agent_loop().suggest_follow(leaver, from_loc, from_room,
                                        to_loc, to_room, to_label)
    except Exception:
        pass


def save_character_current_location(character_name: str = "", location: str = "",
                                    _skip_compliance: bool = False,
                                    _preserve_movement_target: bool = False,
                                    _party_drag: bool = False,
                                    sync_pos: bool = True):
    """Persists the character's current location.

    sync_pos: True (default) drags the metre position along to the target
    location's centre — a teleport (skill, admin, scheduler, drag&drop)
    must not leave the character's point standing at the old place.
    ``set_character_pos`` passes False: there the POINT is the given truth
    and the location is derived from it, so a sync would snap the character
    back to the centre.
    _skip_compliance: if True, skips outfit-type compliance
    (e.g. for the avatar, which keeps its manual outfit choice).
    _preserve_movement_target: True only for a programmed travel step.
    Default False = a manual teleport (drag&drop, admin, scheduler force,
    rule force) clears the target — and the stored ``journey`` dict with
    it — automatically: the user/system just overrode the trip. With True
    and ``location == movement_target`` the target + journey are cleared
    as well (arrival).
    _party_drag: True only for a dragged-along party follower — prevents the
    dragged follower from triggering a party drag of its own (recursion).
    """
    # A linked family has ONE place: a dormant member's place is the place of
    # the member standing in the world (linked_characters.placement_owner).
    from app.core.linked_characters import placement_owner
    _owner = placement_owner(character_name)
    if _owner != character_name:
        if not _owner:
            logger.warning("%s: nobody of the linked family stands in the world — "
                           "%s not stored", character_name, location)
            return
        character_name = _owner
    from datetime import datetime
    from app.core.keyed_lock import keyed_lock
    # A pair clip holds two figures at ONE anchor. Leaving the place ends
    # it for both — the journey and the teleport already do this on their
    # own paths, but a plot/admin override (force_set_status, a scheduler
    # rule) reaches this function directly. The engine writes both
    # profiles itself, so ours is read fresh under the lock afterwards.
    #
    # BEFORE THE LOCK, on purpose — the same placement ``travel_engine``
    # already uses: ``end_interaction`` takes BOTH partners' profile locks
    # in sorted-name order, so calling it while holding ours would ask for
    # the partner's lock out of order whenever our name sorts later. Two
    # partners leaving a room at the same moment would deadlock on that.
    # The decision needs the current location only, which is one cheap
    # read of its own.
    if location and location != (get_character_current_location(character_name) or ""):
        _interrupt_prop_action(character_name, "location")
        from app.core.interaction_engine import end_interaction
        end_interaction(character_name, reason="location")
        # A live walk order ends with every location change that is not the
        # walk's own flip (plan E3 decision 20): its flip would write the old
        # target — and with it the old location — back over this one. The
        # flip itself writes with _preserve_movement_target and must not
        # cancel itself; a decision point publishes its new walk only after
        # this setter returns.
        if not _preserve_movement_target:
            from app.core.motion_orders import cancel_for
            cancel_for(character_name, reason="location")
    # Read AND write under the per-character profile lock (DATA-3): the save
    # writes the WHOLE profile_json blob, so a stale read drops every field
    # a concurrent writer (an equip route, the seat assignment) stored in
    # between. The span ends AT the save — everything below it (position
    # sync, ``stand_up``, compliance, the party drag) writes profiles of its
    # own, and the party drag writes ANOTHER character's.
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        old_location = profile.get("current_location", "")
        old_room = profile.get("current_room", "")
        target = (profile.get("movement_target") or "").strip()
        location_changed = bool(location) and location != old_location
        teleported_journey = None
        if location_changed and target:
            # A manual teleport (no _preserve_movement_target) aborts the trip —
            # the caller just overrode the journey. A programmed travel step only
            # clears target + journey on arrival (whose order ends through
            # _settle_arrival -> travel_orders.ended).
            if not _preserve_movement_target:
                profile["movement_target"] = ""
                teleported_journey = profile.pop("journey", None)
            elif location == target:
                profile["movement_target"] = ""
                profile.pop("journey", None)
        profile["current_location"] = location
        profile["location_changed_at"] = utc_now_iso()
        # On a location change, set current_room directly to the ARRIVAL room of
        # the NEW location (instead of just clearing it): the declared entry room
        # when there is one, otherwise the ground (plan-grundflaeche.md § 6).
        # Otherwise every caller that sets no room explicitly afterwards (avatar
        # move, teleport, scheduler) leaves a roomless character — its utterances
        # get room_id='' and drop out of the room-filtered chat window. A caller
        # can still set a specific room at the new place afterwards (wins, because
        # later). Off-map sentinel / unknown location -> empty: no location, no
        # ground to stand on.
        if location and location != old_location:
            from app.models.world import get_location_by_id, get_arrival_room_id
            _new_loc = get_location_by_id(location)
            profile["current_room"] = get_arrival_room_id(_new_loc) if _new_loc else ""
        # Clear the pose on a real location change — it belongs to the old place
        # and would go stale otherwise ("casting a spell" stays stuck after
        # walking away). Central for ALL movement paths: Move skill, SetLocation,
        # teleport spell, scheduler, drag&drop. A teleport deliberately does NOT
        # become "walking" — nobody walked, so just clear it.
        old_pose = (profile.get("pose_flavor") or profile.get("pose_key") or "")
        if location_changed:
            profile["pose_key"] = ""
            profile["pose_flavor"] = ""
        # Reset intent.forbidden_slots on a real location change: the
        # deliberately empty slots from the chat ("undresses") applied to the OLD
        # location. At the new place the ordinary decency rule takes over again.
        # (Lifecycle per plan-outfit-system-rethink.md § 3)
        stored = save_character_profile(character_name, profile)
        entered_room = profile.get("current_room") or ""
        if stored and location_changed and entered_room:
            from app.core.hooks import emit
            from app.core.keyed_lock import _after_locks
            # Queue with the durable write, before fallible side effects.
            # Delivery waits for this AND every caller-held lock to release.
            _after_locks(lambda: emit("character.entered_room", character=character_name,
                                      location_id=location, room_id=entered_room))
    # Party callbacks can write other profiles. Leave after releasing our
    # profile lock, like the deletion path's _detach_party.
    if stored and location != old_location and not _party_drag:
        from app.core.party_engine import is_in_party, is_party_follower, leave_party
        if is_in_party(character_name) and is_party_follower(character_name):
            leave_party(character_name)
    if stored and location_changed:
        _notify_prop_presence(old_location, old_room)
        _notify_prop_presence(location, entered_room)
    # Seamless world (Aug 2026): the metre position is the truth for WHERE a
    # character stands, so a REAL location change drags it along — the
    # character lands at the centre of the target location. A target location
    # without a metre position (never placed, unknown id) has no centre to
    # stand on: both columns go NULL.
    # Gated on location_changed like every other effect here, for two reasons:
    # a room-/status-only update re-saves the SAME location and must not
    # re-centre a freely positioned character, and the off-map sleep path
    # (periodic_jobs) resolves the sentinel to an EMPTY location — clearing
    # the free point there would lose it irrecoverably. Empty or unchanged
    # location therefore leaves the position untouched.
    if sync_pos and location_changed:
        _cx = _cz = None
        from app.models.world import get_location_by_id as _glbi
        _tloc = _glbi(location) or {}
        _px, _pz = _tloc.get("pos_x"), _tloc.get("pos_z")
        if _px is not None and _pz is not None:
            _cx, _cz = float(_px), float(_pz)
        _write_character_pos(character_name, _cx, _cz)
    # ENTERING A LOCATION IS ENTERING A ROOM: the arrival room was written into
    # the profile a few lines up, so this IS one of the two write paths the
    # standing-point rule covers (T4) — a teleport (drag & drop, admin, a
    # scheduler force, the teleport spell) would otherwise leave the figure
    # standing on the location's centre, which is a point nobody checked
    # against walls, furniture or the others in that room.
    #
    # ONLY WITH sync_pos: False means the POINT is the caller's truth and the
    # caller writes it AFTER this function returns (`set_character_pos`, the
    # travel arrival) — placing from the position still stored here would
    # measure from where the character came FROM and be overwritten a moment
    # later. Those callers place from their own point.
    if location_changed and sync_pos and (profile.get("current_room") or ""):
        try:
            from app.core.room_stand import stand_up
            stand_up(character_name)
        except Exception as _rse:
            logger.debug("arrival stand point failed for %s: %s",
                         character_name, _rse)
    if stored and isinstance(teleported_journey, dict):
        # The teleport ended a journey (plan E6 decision 8): its order ends
        # with a snapping cancel on the point this setter has just written.
        from app.core import travel_orders
        _stand = get_character_pos(character_name)
        travel_orders.dropped(character_name, teleported_journey,
                              stand=(_stand["x"], _stand["z"]) if _stand else None,
                              snap=True, write_pos=False)
    # AV3D-3: push the movement to connected map clients (SSE state stream) —
    # polling /play/worldmap stays the baseline, the event just arrives
    # instantly. The location-change pose reset above is pushed too, so a
    # streaming client drops the stale activity without waiting for a poll.
    if location_changed:
        try:
            from app.core.state_events import publish as _publish_state
            _publish_state("location_changed", character_name,
                           from_id=old_location, to_id=location,
                           room_id=profile.get("current_room", "") or "")
            if old_pose:
                _publish_state("activity_changed", character_name,
                               activity="", animation="")
        except Exception:
            pass
    if location_changed:
        from app.core import sync_topics
        if stored:
            sync_topics.moved(character_name, old_location, location)
    # C1: movement trace (storyteller) on a real location change — make the exit
    # from the old place + arrival in the new one visible. Off-map (sleep sentinel) excluded.
    if location_changed and old_location and old_location != OFFMAP_SLEEP_SENTINEL \
            and location != OFFMAP_SLEEP_SENTINEL:
        try:
            from app.models.world import get_location_name as _gln
            _ol = _gln(old_location) or old_location
            _nl = _gln(location) or location
            from app.core.i18n import t as _t
            _lang = get_character_language(character_name) or "de"
            _movement_trace(character_name, old_location, old_room,
                            _t("{name} leaves {old} (towards {new}).", _lang).format(
                                name=character_name, old=_ol, new=_nl),
                            sync_stored=stored)
            _movement_trace(character_name, location, "",
                            _t("{name} enters {place}.", _lang).format(
                                name=character_name, place=_nl),
                            sync_stored=stored)
            _suggest_follow_after_move(character_name, old_location, old_room,
                                       location, "", _nl)
            # at_location intents (plan-intents-unified.md): fire the
            # character's plans that match the new place.
            try:
                from app.models.intents import fire_location_intents
                fire_location_intents(character_name, location)
            except Exception:
                pass
        except Exception:
            pass
    if location and location != old_location:
        try:
            clear_forbidden_slots(character_name)
        except Exception as _e:
            from app.core.log import get_logger
            get_logger("character_model").debug(
                "clear_forbidden_slots on a location change failed: %s",
                _e)
    # Record the location history (only on a real change)
    if location and location != old_location:
        record_state_change(character_name, "location", location)
        # Auto-discovery: whoever actually ENTERS a place knows it from now
        # on — otherwise they could not go back (visibility-restricted travel
        # would see their own position as unknown). Safely idempotent;
        # add_known_location creates the field when it does not exist yet.
        try:
            add_known_location(character_name, location)
        except Exception:
            pass
        # …and everything ELSE within sight of where it now stands. Discovery
        # by sight otherwise only ever ran off a MOVING point (the travel
        # ticker, the avatar's own position report), which closes a circle a
        # character cannot get out of on its own: travelling needs a known
        # target, and learning a target needs travelling. A character that is
        # placed — created, dragged, sent by a rule, teleported — has moved
        # in every sense that matters to what it can see, so the same sight
        # rule applies. Range 0 switches it off (see discovery module).
        try:
            from app.core.discovery import discover_in_range
            _pos = get_character_pos(character_name)
            if _pos:
                discover_in_range(character_name, _pos["x"], _pos["z"])
        except Exception:
            logger.debug("sight discovery after placing %s failed",
                         character_name, exc_info=True)
    # Decency compliance: reads decency/style_hint of the current room (or
    # the location as a fallback) and reconciles equipped_pieces with it.
    # Only on a real location change and not with _skip_compliance.
    if not _skip_compliance and location and location != old_location:
        try:
            from app.core.outfit_compliance import apply_outfit_compliance
            apply_outfit_compliance(character_name)
        except Exception as _e:
            from app.core.log import get_logger
            get_logger("character_model").debug(
                "outfit compliance on a location change failed: %s", _e)

    # Pre-generate the background variant for the new place
    if location and location != old_location:
        _schedule_background_variant(character_name)

    # Flag lifecycle: flags declared with reset_on_location_change end here
    # (generic — the executor invokes the declaring package's clear verb).
    if location_changed:
        try:
            from app.core.flag_lifecycle import on_location_change
            on_location_change(character_name)
        except Exception as _e:
            from app.core.log import get_logger
            get_logger("character_model").debug(
                "flag lifecycle on location change failed: %s", _e)

    # Party drag: if the moved character leads a party, every follower is
    # pulled to the same place. _party_drag=True on the recursive call keeps a
    # dragged follower from triggering a drag of its own. Followers are no
    # leaders anyway (party_followers then answers []) — the kwarg is the extra
    # safe brake. Only on a real location change.
    if location_changed and not _party_drag:
        _drag_party_followers_to_location(character_name, location)


#: The profile keys of a setup placement (World Dev ``place_character``) —
#: all of them ``character_state`` columns.
PLACEMENT_KEYS = ("current_location", "current_room", "location_changed_at",
                  "pose_key", "pose_flavor")
#: The marker of a placement value that is not stored (the column is NULL or
#: the character has no ``character_state`` row) — the plain dict
#: ``world_dev_undo.ABSENT`` is.
_PLACEMENT_ABSENT = {"$absent": True}


def read_placement(character_name: str) -> Dict[str, Any]:
    """The stored placement of a character, read in ONE query:
    ``{"profile": {key: value or {"$absent": True}}, "pos": {"x", "z", "yaw",
    "session", "seq"} | None, "row": bool}`` — the five :data:`PLACEMENT_KEYS`
    and the five position columns of ``character_state``, stored raw (a
    NULL column is None) so that writing them back is exact. ``pos`` is None
    only when ALL five position columns are NULL. ``row`` says whether the
    character has a ``character_state`` row at all (write_placement inserts
    one; :func:`drop_bare_placement_row` removes it again). A read error
    propagates — it is never read as "absent"."""
    row = get_connection().execute(
        "SELECT current_location, current_room, location_changed_at, pose_key, "
        "pose_flavor, pos_x, pos_z, pos_yaw, pos_session, pos_seq "
        "FROM character_state WHERE character_name=?", (character_name,)).fetchone()
    if row is None:
        return {"profile": {k: dict(_PLACEMENT_ABSENT) for k in PLACEMENT_KEYS},
                "pos": None, "row": False}
    profile = {k: (dict(_PLACEMENT_ABSENT) if row[i] is None else row[i])
               for i, k in enumerate(PLACEMENT_KEYS)}
    x, z, yaw, session, seq = row[5:10]
    pos = (None if all(v is None for v in (x, z, yaw, session, seq)) else
           {"x": None if x is None else float(x), "z": None if z is None else float(z),
            "yaw": None if yaw is None else float(yaw),
            "session": session, "seq": seq})
    return {"profile": profile, "pos": pos, "row": True}


#: The character_state columns a setup placement owns (write_placement).
_PLACEMENT_COLUMNS = PLACEMENT_KEYS + ("pos_x", "pos_z", "pos_yaw", "pos_session", "pos_seq")


def _sql_default(text: Optional[str]) -> Any:
    """The value of a column default as PRAGMA table_info names it (only the
    literal forms the schema uses: NULL, a quoted string, a number)."""
    if text is None or text.upper() == "NULL":
        return None
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    try:
        return int(text)
    except ValueError:
        try:
            return float(text)
        except ValueError:
            return text


def drop_bare_placement_row(character_name: str) -> bool:
    """The inverse of the row INSERT of :func:`write_placement`: deletes the
    character's ``character_state`` row ONLY while it holds nothing — every
    placement column NULL and every other column still at its schema default
    (what that INSERT left). A row someone else has written into meanwhile is
    kept (its NULL placement reads as "absent", like no row). Runs under
    ``keyed_lock("character_profile", name)``. True = no row is left."""
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        conn = get_connection()
        info = conn.execute("PRAGMA table_info(character_state)").fetchall()
        cols = [str(c[1]) for c in info if str(c[1]) != "character_name"]
        row = conn.execute(
            "SELECT " + ", ".join(cols) + " FROM character_state WHERE character_name=?",
            (character_name,)).fetchone()
        if row is None:
            return True
        defaults = {str(c[1]): _sql_default(c[4]) for c in info}
        for i, col in enumerate(cols):
            want = None if col in _PLACEMENT_COLUMNS else defaults.get(col)
            if row[i] != want:
                return False
        try:
            with transaction() as tx:
                tx.execute("DELETE FROM character_state WHERE character_name=?",
                           (character_name,))
        finally:
            # The placement is part of the profile read (read_scope).
            read_scope.clear()
        return True


def write_placement(character_name: str, profile_values: Dict[str, Any],
                    pos: Optional[Dict[str, Any]]) -> bool:
    """The setup placement of World Dev — NOT an arrival; see
    :func:`save_character_current_location` for one.

    Writes only the given :data:`PLACEMENT_KEYS` (a value
    ``{"$absent": True}`` makes the column NULL again) and the five position
    columns (``pos`` None clears them all) — ONE UPDATE (an INSERT when the
    character has no ``character_state`` row) in ONE transaction, so the
    placement is stored whole or not at all. Nothing else: no profile blob
    or config rewrite, no movement trace, no state history, no discovery, no
    outfit compliance, no flag lifecycle, no party drag, no background-variant
    job, no journey change. The values take the casts of the profile save
    (``pose_key``/``pose_flavor`` a string, the text columns ``value or ""``).
    A dormant linked member (not its family's placement owner, see
    ``linked_characters.placement_owner``) never gets a location or room of
    its own: such a write is refused (False). Runs under
    ``keyed_lock("character_profile", name)``; the pushes (``sync_topics``
    and the prop-presence push) are queued with ``_after_locks``, so they
    fire after the OUTERMOST lock — also when the World Dev undo calls this
    inside its own profile lock. Returns False when nothing was stored
    (unknown character, the dormant rule, a failed write)."""
    from app.core import sync_topics
    from app.core.keyed_lock import _after_locks, keyed_lock
    unknown = set(profile_values) - set(PLACEMENT_KEYS)
    if unknown:
        raise ValueError(f"write_placement: not a placement key: {sorted(unknown)}")
    with keyed_lock("character_profile", character_name):
        if not character_row_exists(character_name):
            logger.warning("write_placement: no character %r — nothing stored",
                           character_name)
            return False
        sets: Dict[str, Any] = {}
        for key in PLACEMENT_KEYS:  # fixed column order; names from PLACEMENT_KEYS only
            if key not in profile_values:
                continue
            value = profile_values[key]
            if value == _PLACEMENT_ABSENT:
                sets[key] = None
            elif key in ("pose_key", "pose_flavor"):
                sets[key] = value if isinstance(value, str) else ""
            else:
                sets[key] = value or ""
        if sets.get("current_location") or sets.get("current_room"):
            from app.core.linked_characters import placement_owner
            if placement_owner(character_name) != character_name:
                logger.warning("write_placement: %s is a dormant linked member — "
                               "it stands nowhere of its own", character_name)
                return False
        old = read_placement(character_name)["profile"]
        pos = pos or {}
        cols = list(sets) + ["pos_x", "pos_z", "pos_yaw", "pos_session", "pos_seq"]
        vals = list(sets.values()) + [pos.get("x"), pos.get("z"), pos.get("yaw"),
                                      pos.get("session"), pos.get("seq")]
        try:
            with transaction() as conn:
                cur = conn.execute(
                    "UPDATE character_state SET " + ", ".join(f"{c}=?" for c in cols)
                    + " WHERE character_name=?", (*vals, character_name))
                if cur.rowcount == 0:
                    conn.execute(
                        "INSERT INTO character_state (character_name, " + ", ".join(cols)
                        + ") VALUES (?" + ", ?" * len(cols) + ")",
                        (character_name, *vals))
        except Exception as e:
            logger.error("write_placement DB error for %s: %s", character_name, e,
                         exc_info=True)
            return False
        finally:
            # The placement is part of the profile read: a read scope of this
            # context must not serve the old one (read_scope).
            read_scope.clear()
        new = read_placement(character_name)["profile"]

    def _text(values: Dict[str, Any], key: str) -> str:
        value = values.get(key)
        return value if isinstance(value, str) else ""

    old_loc, new_loc = _text(old, "current_location"), _text(new, "current_location")
    old_room, new_room = _text(old, "current_room"), _text(new, "current_room")
    if old_loc != new_loc:
        _after_locks(lambda: sync_topics.moved(character_name, old_loc, new_loc))
    else:
        _after_locks(lambda: sync_topics.changed_at(character_name, new_loc))
    if (old_loc, old_room) != (new_loc, new_room):
        _notify_prop_presence(old_loc, old_room)
        _notify_prop_presence(new_loc, new_room)
    return True


def get_character_pos(character_name: str = "", *, strict: bool = False) -> Optional[Dict[str, float]]:
    """Free metre position of a character — ``{"x": ..., "z": ...}`` or None.

    None means the character has no point on the map: never positioned, or
    standing in a location that itself is unplaced. Both columns are always
    written together, so a half-filled row counts as "no position".
    """
    if not character_name:
        return None
    try:
        row = get_connection().execute(
            "SELECT pos_x, pos_z FROM character_state WHERE character_name=?",
            (character_name,)).fetchone()
    except Exception as e:
        if strict:
            raise
        logger.error("get_character_pos DB error for %s: %s", character_name, e)
        return None
    # No row = no metre point (legitimate after a reset), not a read failure.
    if not row or row[0] is None or row[1] is None:
        return None
    return {"x": float(row[0]), "z": float(row[1])}


def json_or_null_sql(column: str) -> str:
    """SQL for ``column`` when it holds parsable JSON text, else ``NULL``.

    ``json_extract`` RAISES on malformed JSON, and a raising row aborts the
    whole statement — one broken ``profile_json`` used to stop every journey
    on the map, because the travel ticker's one query failed for the whole
    cast. Wrapping the column makes that row read as "no JSON" (the empty
    default profile ``get_character_profile`` falls back to), the others
    unaffected. JSON5 (flag 2) is the superset that, like Python's ``json``,
    accepts the ``NaN``/``Infinity`` that ``json.dumps`` writes."""
    return f"(CASE WHEN json_valid({column}, 2) THEN {column} END)"


_PROFILE_JSON = json_or_null_sql("c.profile_json")
_STATE_META = json_or_null_sql("s.meta")


def get_avatar_sync_snapshot(character_name: str) -> Dict[str, Any]:
    """Read position, report origin and validated journey in one SQL snapshot.

    Movement target uses the same meta-first source as list_active_journeys.
    Other profile fields remain the caller's responsibility.
    """
    from app.core.travel_engine import get_journey

    row = get_connection().execute(
        "SELECT s.pos_x, s.pos_z, s.pos_session, s.pos_seq, s.pos_yaw, "
        f"json_extract({_PROFILE_JSON}, '$.journey'), "
        f"COALESCE(json_extract({_STATE_META}, '$.movement_target'), "
        f"json_extract({_PROFILE_JSON}, '$.movement_target'), '') "
        "FROM characters c LEFT JOIN character_state s ON s.character_name = c.name "
        "WHERE c.name = ?", (character_name,)).fetchone()
    if not row:
        return {"pos": None, "origin": None, "yaw": None, "journey": None, "movement_target": ""}
    x, z, session, seq, yaw, raw, target = row
    pos = {"x": float(x), "z": float(z)} if x is not None and z is not None else None
    origin = {"session": session, "seq": seq} if pos is not None and session is not None and seq is not None else None
    try:
        journey = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        journey = None
    journey = get_journey(character_name, profile={"journey": journey, "movement_target": target})
    return {"pos": pos, "origin": origin, "yaw": float(yaw) if pos is not None and yaw is not None else None,
            "journey": journey, "movement_target": target}


def list_wilderness_positions() -> List[Dict[str, Any]]:
    """Everyone standing OUTSIDE every location, with their metre point —
    ``[{"name": ..., "x": ..., "z": ...}, ...]``.

    ONE SELECT for the whole wilderness, deliberately: the hearing radius asks
    this per spoken line, and ``get_character_pos`` is a query per character
    (see its note). Rows without both coordinates are dropped — a half-filled
    row counts as "no position" here exactly as it does there, and someone
    without a point cannot be within any radius.

    Filtered through ``_is_real_character``, the same roster rule the room
    presence path uses via ``list_available_characters`` — a system row with a
    stray position must not turn up in one earshot list and not in the other.
    """
    try:
        rows = get_connection().execute(
            "SELECT character_name, pos_x, pos_z FROM character_state "
            "WHERE (current_location IS NULL OR current_location='') "
            "AND pos_x IS NOT NULL AND pos_z IS NOT NULL").fetchall()
    except Exception as e:
        logger.error("list_wilderness_positions DB error: %s", e)
        return []
    return [{"name": r[0], "x": float(r[1]), "z": float(r[2])}
            for r in rows if _is_real_character(r[0])]


def list_open_air_positions() -> List[Dict[str, Any]]:
    """Placed characters in the open: wilderness, ground, or outdoor rooms.

    One positions/state SELECT, no profile loads. Location rows come from the
    generation-invalidated world cache and are resolved once per location in
    this call. Room names are accepted just like ``characters_in_room``.
    Corridors stay enclosed even if their metadata says otherwise; an unset
    room flag does not inherit an outdoor location's flag.
    """
    from app.models.world import (GROUND_ROOM_ID, get_location_by_id,
                                  is_floor_room, resolve_indoor_flag)

    rows = get_connection().execute(
        "SELECT character_name, pos_x, pos_z, current_location, current_room "
        "FROM character_state WHERE pos_x IS NOT NULL AND pos_z IS NOT NULL"
    ).fetchall()
    rooms_by_location: Dict[str, Dict[str, Dict[str, Any]]] = {}
    out: List[Dict[str, Any]] = []
    for name, x, z, location_id, room_id in rows:
        if not _is_real_character(name):
            continue
        room_id = (room_id or "").strip()
        if location_id and room_id != GROUND_ROOM_ID:
            if is_floor_room(room_id):
                continue
            if location_id not in rooms_by_location:
                location = get_location_by_id(location_id) or {}
                rooms = location.get("rooms") or []
                # IDs take precedence over historical display names.
                index = {r["name"]: r for r in rooms if r.get("name")}
                index.update({r["id"]: r for r in rooms if r.get("id")})
                rooms_by_location[location_id] = index
            room = rooms_by_location[location_id].get(room_id)
            if not room:
                continue
            if is_floor_room(room.get("id", "")):
                continue
            if (room.get("id") != GROUND_ROOM_ID
                    and resolve_indoor_flag(None, room) != "outdoor"):
                continue
        out.append({"name": name, "x": float(x), "z": float(z)})
    return out


def list_character_positions() -> List[Dict[str, Any]]:
    """EVERYONE with a metre point, inside a location or not —
    ``[{"name": ..., "x": ..., "z": ...}, ...]``.

    The unrestricted sibling of ``list_wilderness_positions`` and ONE SELECT
    for the same reason: the travel ticker asks for every character's point on
    every tick (5 s), and ``get_character_pos`` is a query per character. Same
    rules otherwise — a half-filled row counts as "no position", and the
    roster filter is ``_is_real_character``, so a system row with a stray
    position stays out of this list exactly as it does out of the earshot one.
    """
    try:
        rows = get_connection().execute(
            "SELECT character_name, pos_x, pos_z FROM character_state "
            "WHERE pos_x IS NOT NULL AND pos_z IS NOT NULL").fetchall()
    except Exception as e:
        logger.error("list_character_positions DB error: %s", e)
        return []
    return [{"name": r[0], "x": float(r[1]), "z": float(r[2])}
            for r in rows if _is_real_character(r[0])]


#: ``yaw`` of :func:`_write_character_pos`: leave the stored facing as it is.
KEEP_YAW = object()


def _write_character_pos(character_name: str, x: Optional[float], z: Optional[float],
                         *, origin: Optional[Tuple[str, int]] = None,
                         yaw: Any = None) -> None:
    """Raw write of the position columns AND their origin (None/None clears the position).

    ``origin`` is ``(session, seq)`` of the ``POST /play/pos`` report that produced this
    point; every other writer passes nothing and the origin is cleared — that is what lets a
    client tell its own echo from a server move (§ A15).

    ``yaw`` is the facing in radians that belongs to this point. Position
    reports and measured bridge endpoints supply one; ``None`` clears it,
    so a figure put somewhere else never
    looks the way it once looked at its old place. ``KEEP_YAW`` — a report without a facing —
    leaves the stored one alone."""
    if not character_name:
        return
    if x is not None:
        from app.core.variant_gate import is_retired
        if is_retired(character_name):
            return      # stands nowhere; a report or a step still on its way does not put it back
    sess, seq = (origin if origin else (None, None))
    keep = yaw is KEEP_YAW
    try:
        with transaction() as conn:
            cur = conn.execute(
                "UPDATE character_state SET pos_x=?, pos_z=?, pos_session=?, pos_seq=?, "
                "pos_yaw=CASE WHEN ? THEN pos_yaw ELSE ? END "
                "WHERE character_name=?",
                (x, z, sess, seq, int(keep), None if keep else yaw, character_name))
            if cur.rowcount == 0:
                conn.execute(
                    "INSERT INTO character_state (character_name, pos_x, pos_z, "
                    "pos_session, pos_seq, pos_yaw) VALUES (?, ?, ?, ?, ?, ?)",
                    (character_name, x, z, sess, seq, None if keep else yaw))
    except Exception as e:
        logger.error("_write_character_pos DB error for %s: %s", character_name, e)

def _shift_location_occupants(location_id: str,
                              old_cx: Optional[float], old_cz: Optional[float],
                              old_yaw: Optional[float],
                              new_cx: Optional[float], new_cz: Optional[float],
                              new_yaw: Optional[float]) -> None:
    """Re-placing a location in the editor takes its occupants along (E2).

    Every character whose ``current_location`` is this location keeps the
    place it had INSIDE the location: its point is read back into the old
    local frame (``world_to_local`` around the old centre and the old yaw)
    and re-emitted from the new one (``local_to_world``). That one path
    covers moving, turning and both at once — occupants rotate WITH the
    location, so the scene really keeps its shape instead of being left
    behind outside a location boundary it was recorded in.

    Two cases have no old frame to read and land the character on the new
    centre instead: it has no point at all, or the location was unplaced
    before (no old centre existed). The first one also applies to a
    yaw-ONLY edit — a point-less occupant has nothing to turn, so it lands
    on the centre.

    Unplacing (``new_*`` None) leaves every point untouched — the occupants
    then stand in the open wilderness, which is deliberate: the editor
    unplaces, gameplay cleanup is not its job.

    A running journey of a shifted occupant is cancelled: this is a pure
    position shift, no location changes, so the movement-target lifecycle in
    ``save_character_current_location`` never fires — and the travel ticker
    would put the character straight back onto its (pre-shift) polyline on
    the next tick.
    """
    if not location_id or new_cx is None or new_cz is None:
        return
    try:
        rows = get_connection().execute(
            "SELECT character_name FROM character_state WHERE current_location=?",
            (location_id,)).fetchall()
    except Exception as e:
        logger.error("_shift_location_occupants DB error for %s: %s",
                     location_id, e)
        return
    from app.core.world_geometry import local_to_world, world_to_local
    has_old = old_cx is not None and old_cz is not None
    for row in rows:
        name = row[0]
        if not name:
            continue
        # The new point FIRST, then the journey's end on it (plan E6 decision
        # 8): the cancel order stands where this shift writes the figure.
        pos = get_character_pos(name)
        if pos is None or not has_old:
            _cancel_journey_for_manual_write(name, at=(new_cx, new_cz))
            _write_character_pos(name, new_cx, new_cz)
            continue
        lx, lz = world_to_local(pos["x"], pos["z"], old_cx, old_cz,
                                old_yaw or 0.0)
        nx, nz = local_to_world(lx, lz, new_cx, new_cz, new_yaw or 0.0)
        _cancel_journey_for_manual_write(name, at=(round(nx, 2), round(nz, 2)))
        _write_character_pos(name, round(nx, 2), round(nz, 2))


def _cancel_journey_for_manual_write(character_name: str,
                                     at: Optional[Tuple[float, float]] = None) -> None:
    """A position write that is NOT a travel step ends a running journey.

    The travel ticker derives the position from the journey's baked polyline,
    so a surviving journey would drag the character back onto its route on the
    very next tick — an editor re-place, a teleport spell or an admin move
    would visibly undo itself. ``save_character_current_location`` already
    cancels on a real location CHANGE; this covers the writes that change no
    location at all (a shift inside the same boundary, a step in the open).
    ``at``: the point the write is about to store, for the cancel order of a
    walk and of a journey (plan E6 decision 8); the caller writes it itself
    (``write_pos=False``).
    """
    if not character_name:
        return
    _interrupt_prop_action(character_name, "position")
    # Same rule for a pair interaction: its anchor holds the figure, so a
    # manual move has to release it (and the partner).
    from app.core.interaction_engine import end_interaction
    end_interaction(character_name, reason="moved")
    # And for a walk order (plan E3 decision 20): its flip must not write the
    # target over this position later.
    from app.core.motion_orders import cancel_for
    cancel_for(character_name, reason="position", at=at)
    profile = get_character_profile(character_name) or {}
    if not ((profile.get("movement_target") or "").strip()
            or isinstance(profile.get("journey"), dict)):
        return
    try:
        from app.core.travel_engine import cancel_journey
        cancel_journey(character_name, at=at, write_pos=False)
    except Exception as e:
        logger.debug("cancel journey on manual position write failed for %s: %s",
                     character_name, e)


def _clear_location_and_room(character_name: str) -> None:
    """Put a character nowhere: current_location AND current_room empty.

    The wilderness counterpart of the location setter — outside every
    boundary there is no place and no room to be in. A direct state write,
    because the setter's machinery is keyed on a non-empty location.
    """
    if not character_name:
        return
    try:
        old_loc = get_character_current_location(character_name) or ""
        stored_tx_1 = False
        with transaction() as conn:
            conn.execute(
                "UPDATE character_state SET current_location='', "
                "current_room='', location_changed_at=? WHERE character_name=?",
                (utc_now_iso(), character_name))
            stored_tx_1 = True
        from app.core import sync_topics
        if stored_tx_1:
            sync_topics.moved(character_name, old_loc, "")
    except Exception as e:
        logger.error("_clear_location_and_room DB error for %s: %s",
                     character_name, e)


def set_character_pos(character_name: str, x: float, z: float,
                      preserve_movement_target: bool = False, *,
                      origin: Optional[Tuple[str, int]] = None,
                      yaw: Any = None) -> Dict[str, Any]:
    """Put a character at a free metre point; the location is DERIVED from it.

    The point is the truth — ``current_location`` follows from
    ``location_at_point`` (inside a boundary: its id, outside: ""), which
    makes wilderness a legal state instead of an error. The location is only
    re-written when it actually differs, so stepping around WITHIN a location
    does not fire the location-change side effects (events, history,
    compliance, party drag) on every step.

    ``preserve_movement_target``: only a programmed TRAVEL step (the journey
    ticker, and the party followers it drags along) passes True. A derived
    location change would otherwise run the manual-teleport branch of
    ``save_character_current_location``, which pops ``movement_target`` and
    the stored journey with it — a journey would kill itself on the first
    tick its interpolated point touches a boundary.
    False, the default, is the honest opposite: an editor re-place, a teleport
    spell or an admin move ENDS a running journey, because the ticker would
    pull the character back onto its baked polyline on the next tick.

    ``yaw``: the facing that goes with the point (see ``_write_character_pos``);
    the default clears it.
    """
    if not character_name:
        raise ValueError("character_name is required")
    try:
        fx, fz = float(x), float(z)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"position must be numeric, got {x!r}/{z!r}")
    if not (math.isfinite(fx) and math.isfinite(fz)):
        # A NaN would sail through any range check (every NaN comparison is
        # False) and poison every later JSON response (allow_nan=False).
        raise ValueError(f"position must be finite, got {x!r}/{z!r}")
    fx, fz = round(fx, 2), round(fz, 2)
    if not preserve_movement_target:
        # Cancel BEFORE the location write: the setter only ends a journey on
        # a real location change, and this write may well change none at all
        # (a shift inside the same boundary, a step in the open).
        _cancel_journey_for_manual_write(character_name, at=(fx, fz))
    from app.core.world_geometry import location_at_point
    from app.models.world import list_locations
    loc = location_at_point(fx, fz, list_locations())
    location_id = (loc.get("id") or "") if loc else ""
    if location_id != get_character_current_location(character_name):
        if location_id:
            # sync_pos=False — the location setter would otherwise snap the
            # character back to the location centre and undo this very move.
            save_character_current_location(
                character_name, location_id, sync_pos=False,
                _preserve_movement_target=preserve_movement_target)
        else:
            # Stepping OUT of every boundary. The normal setter cannot do
            # this: its location_changed is False for an empty location
            # (bool("") is False), so it would leave current_room pointing at
            # the room just left — and room-filtered perception/chat would
            # keep the character in there. Outside means no location AND no
            # room, so this writes the two state columns directly.
            # Deliberately minimal for E1: the heavy departure side effects
            # (pose reset, SSE push, movement traces, compliance) stay out of
            # scope here — the reverse step back INTO a location still runs
            # through the normal setter and gets all of them.
            _clear_location_and_room(character_name)
    _write_character_pos(character_name, fx, fz, origin=origin, yaw=yaw)
    return {"pos": {"x": fx, "z": fz}, "location_id": location_id}


def get_character_pose_key(character_name: str,
                           profile: Optional[Dict[str, Any]] = None) -> str:
    """Current pose CATALOG KEY — the one render/animation key.

    Written by ``set_pose_intent`` only; every image/animation lookup keys off
    this value, never off free text. For the display text (incl. the sleep
    state) use ``get_effective_activity``.

    ``profile``: an already-loaded profile to read from (see
    ``get_character_current_location``).
    """
    if not character_name:
        return ""
    if profile is None:
        profile = get_character_profile(character_name)
    return (profile.get("pose_key") or "") if profile else ""


def get_character_pose_flavor(character_name: str) -> str:
    """Sanitized free-text flavor next to the pose key (may be empty).

    Prompt spice only — never a cache key, never an animation lookup.
    """
    if not character_name:
        return ""
    profile = get_character_profile(character_name)
    return (profile.get("pose_flavor") or "") if profile else ""


def set_pose_intent(character_name: str, pose: str, prefer: str = "",
                    flavor: Optional[str] = None, *, arriving: bool = False) -> bool:
    """Canonical setter for 'character does X now'. Resolves the free text to
    a catalog key (the ONLY render key) + sanitized flavor. Empty pose resets.

    ``flavor`` is for a caller that already holds the KEY and a separate
    display sentence (the NPC director answers both): ``pose`` is then the
    key and ``flavor`` the sentence that becomes the display text, run
    through the same ``sanitize_flavor`` as a free text would be. None keeps
    today's rule — the flavor is the sanitized ``pose`` text itself.

    The key also SEATS the character (plan-posen-plaetze.md § 4):
    ``places.assign`` gives it a free place of the pose's group in its room
    and moves it onto the slot — or releases the place it held when the
    group has none here (a standing pose, no marker). ``prefer`` names the
    ONE place that will do (a clicked seat): it is seated BEFORE the pose is
    written, so a taken place raises ``places.PlaceUnavailable`` with
    nothing changed, and a mere seat change under an unchanged pose is
    still carried out and published. Without ``prefer`` an identical repeat
    returns early and never re-assigns. Any other seat failure degrades to
    "pose without place" — never into a lost pose.

    A solo pose whose group needs a place (sitting, lying) is NOT written
    when the room has no free place of that group (``places.seat_missing``):
    it would be played in mid-air. Nothing changes then — not the pose, not
    the place — and the call returns False; a furniture piece is reached
    through its furniture action (``prop_action_engine.take_furniture_for_pose``).
    Checked BEFORE the place step, which would otherwise already have stood
    the character up from the seat its current pose needs.

    Raises ``PairPoseWithoutPartner`` when the text resolves to a two-person
    key (catalog ``participants`` >= 2) and no running interaction names that key:
    such a pose on a single profile is an invalid state, and the caller is
    meant to redirect to the pair verb instead of writing it.

    ``arriving``: the pose a journey's arrival strikes — the figure comes
    out of walking, not out of the pose it held (``transition_misses``).

    Returns False when nothing was written: for lack of a place, for a solo
    pose whose package is not active (``pose_catalog.package_active``; one
    already held stays), or without a name. True otherwise."""
    if not character_name:
        return False
    raw = (pose or "").strip()
    display = flavor          # the caller's own sentence, or None
    key, flavor = "", ""
    if raw:
        from app.core.pose_catalog import resolve_to_catalog, sanitize_flavor
        key, _how = resolve_to_catalog(raw, "pose")
        flavor = sanitize_flavor(raw if display is None else display)
        if flavor.lower() == key.lower():
            flavor = ""          # flavor that adds nothing is noise
    profile = get_character_profile(character_name) or {}
    if prefer:
        from app.core import places
        loc, room = places.where(character_name, profile=profile)
        target = next((p for p in places.room_places(loc, room) if p["id"] == prefer), None)
        if target and target.get("source") == "prop":
            raise places.PlaceUnavailable("prop_action_required")
    # A two-person pose belongs to a BOUND pair, never to a lone profile.
    # ``interaction_engine.start_interaction`` writes the interaction first
    # and only then calls this setter, so the running interaction naming the
    # same key is the one thing that makes such a key legal here. The check
    # sits before the interaction block below: a rejected pose must not first
    # tear down the pair the character is currently in.
    if key:
        from app.core.expression_pose_maps import is_partner_activity
        if is_partner_activity(key):
            from app.core.pose_catalog import PairPoseWithoutPartner
            running = profile.get("interaction")
            bound = (isinstance(running, dict)
                     and running.get("pose_key") == key)
            if not bound:
                raise PairPoseWithoutPartner(key)
        elif key != (profile.get("pose_key") or ""):
            from app.core.pose_catalog import package_active
            if not package_active(key):
                logger.info("pose %r for %s not written: its package is not active", key, character_name)
                return False
    unchanged = ((profile.get("pose_key") or "") == key
                 and (profile.get("pose_flavor") or "") == flavor)
    if unchanged and not prefer:
        return True
    if key and not prefer:
        from app.core import places
        if places.seat_missing(character_name, key):
            logger.info("pose %r for %s not written: no free place of its group here",
                        key, character_name)
            return False
    running = profile.get("interaction")
    if isinstance(running, dict) and running.get("pose_key") != key:
        from app.core.interaction_engine import StaleDecision, stale_against_pair
        stale = stale_against_pair(character_name, profile)
        if stale:
            raise StaleDecision(stale)
    _interrupt_prop_action(character_name, "pose")
    old_display = profile.get("pose_flavor") or profile.get("pose_key") or ""
    old_place = profile.get("place") if isinstance(profile.get("place"), dict) else None
    old_pose_key = ("walking" if arriving
                    else get_effective_pose_key(character_name, profile=profile) or "standing")
    inter = profile.get("interaction")
    if isinstance(inter, dict) and inter.get("pose_key") != key:
        if prefer and key:
            # Advisory pre-check: an insisted place that is taken must be
            # refused with NOTHING changed — ending the interaction first
            # and learning it afterwards would be a 409 after side effects.
            # The pair's own place does not count against its two partners
            # (both stand up with the interaction). The authoritative check
            # is assign's, under the lock.
            from app.core import places
            from app.core.interaction_engine import members_of
            if not places.can_take(character_name, key, prefer,
                                   ignore=(character_name, *members_of(inter).values())):
                raise places.PlaceUnavailable(f"{prefer} has no free slot")
        # A new pose mid-interaction releases both partners (the engine
        # re-reads and saves the profiles itself).
        from app.core.interaction_engine import end_interaction
        end_interaction(character_name, reason="pose")
    # Seat FIRST: an insisted place that is taken raises here, before any
    # pose write. assign/release load and save the profile themselves, so
    # the pose is written into a fresh copy afterwards — never over the
    # place they just stored.
    place = _seat_for_pose(character_name, key, prefer)
    stored = (get_character_profile(character_name) or {}).get("place") == place
    if not unchanged:
        # Read AND write under the per-character profile lock (DATA-3). The
        # copy read at the top of this function is the DECISION read only —
        # the write re-reads here, because ``_seat_for_pose`` (places.assign)
        # and a possible ``end_interaction`` have written the profile since,
        # and the save puts the whole blob back.
        #
        # Only this pair is locked. ``_seat_for_pose`` above takes the
        # places-lock BEFORE this one (the documented order) and
        # ``end_interaction`` takes two profile locks — both must stay
        # outside, or the order would be inverted.
        from app.core.keyed_lock import keyed_lock
        with keyed_lock("character_profile", character_name):
            profile = get_character_profile(character_name) or {}
            profile["pose_key"] = key
            profile["pose_flavor"] = flavor
            stored = save_character_profile(character_name, profile)
        if stored:
            from app.core.transition_misses import note_switch
            note_switch(character_name, old_pose_key, key or "standing", profile=profile)
    _publish_activity_changed(character_name, flavor or key, old_display, key,
                              place, old_place, stored=stored)
    return True


def set_pose_key_detail(character_name: str, key: str, detail: str, *,
                        unknown: str = "resolve") -> str:
    """Pose from a (key, detail) pair — the shape every LLM producer hands
    over (plan-pose-key-detail.md). Returns the key written, ``""`` when
    nothing was written.

    ``key`` names a catalog alias → written exactly, ``detail`` becomes the
    display flavor. An empty or unknown key follows ``unknown``:

    * ``"resolve"`` — the net: the whole text goes through ``set_pose_intent``
      and its resolver, a miss records a candidate. For the marker and the
      SetActivity tool, where a silently dropped pose is worse than a
      candidate row.
    * ``"keep"`` — the current key stays; a non-empty detail only refreshes
      the flavor. For the chat-state extraction, where a gesture must never
      overturn the pose. Nothing is written without a current key.

    ``PairPoseWithoutPartner`` propagates unchanged."""
    if not character_name:
        return ""
    from app.core.pose_catalog import split_key_detail
    # The key field itself may carry "<alias>: <detail>" (a model that
    # ignored the second field) — the split canonicalises the alias and
    # salvages that detail when the detail field is empty.
    canonical, extra = split_key_detail(key or "")
    text_detail = (detail or "").strip() or extra
    if canonical:
        # Not written for lack of a place: nothing was written.
        return canonical if set_pose_intent(character_name, canonical, flavor=text_detail) else ""
    if unknown == "keep":
        current = get_character_pose_key(character_name) or ""
        # A detail the sanitizer drops (first person, speech only) must not
        # wipe the flavor already there — "keep" means keep.
        from app.core.pose_catalog import sanitize_flavor
        if current and text_detail and sanitize_flavor(text_detail):
            return current if set_pose_intent(character_name, current, flavor=text_detail) else ""
        return ""
    # The ORIGINAL fields, not text_detail: with no canonical key the split
    # handed the whole key text back as the detail, and joining it to itself
    # would resolve (and display) the text twice.
    text = " ".join(p for p in ((key or "").strip(), (detail or "").strip()) if p)
    if not text:
        return ""
    set_pose_intent(character_name, text)
    return get_character_pose_key(character_name) or ""


def _seat_for_pose(character_name: str, key: str, prefer: str = "") -> Optional[dict]:
    """The place step of the setter: assign for a key, release for none.
    ``PlaceUnavailable`` (an insisted, taken place) propagates — it is the
    caller's answer. Anything else (a layout whose slot is not finite, a
    composer that chokes) is a seat problem, not a pose problem: log it,
    release whatever half-written place there may be and report None."""
    from app.core import places
    try:
        if key:
            return places.assign(character_name, key, prefer=prefer)
        places.release(character_name)
        return None
    except places.PlaceUnavailable:
        raise
    except Exception as e:
        logger.warning("place step failed for %s (%s): %s — pose kept without a place",
                       character_name, key or "clear", e)
        try:
            places.release(character_name)
        except Exception:
            pass
        return None


def clear_pose_intent(character_name: str, *, arriving: bool = False) -> None:
    """Clears the pose (e.g. after a location/room change — it goes stale).

    ``arriving``: a journey's arrival clears it — the figure left the pose
    when it set off (``travel_engine.departure_bridge``), so standing up is
    not a switch the clients play (``transition_misses``).

    Giving up a PLACE means standing up, and where the character stands then is
    the server's word since T4: ``room_stand.stand_up`` puts it on the free
    point nearest the seat it held — or nearest where the pose's exit clip
    sets it down, when that clip carries it off. Without a place nothing moves — the pose it
    struck there needed no marker and no space of its own.
    """
    if not character_name:
        return
    _interrupt_prop_action(character_name, "pose")
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3): the save
    # writes the whole profile_json blob out. ``stand_up`` stays OUTSIDE — it
    # does its own profile read-modify-write and composes room geometry;
    # keyed_lock is re-entrant, so nesting would not deadlock, but the held
    # block stays short.
    stored = False
    changed = False
    old_display = ""
    old_place = None
    old_pose_key = ""
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        if profile.get("pose_key") or profile.get("pose_flavor") or profile.get("place"):
            changed = True
            old_display = profile.get("pose_flavor") or profile.get("pose_key") or ""
            old_place = profile.get("place") if isinstance(profile.get("place"), dict) else None
            # The EFFECTIVE key (a sleeper is `sleeping`) — what journeys, the
            # payload and the client resolve the exit clip from. Read off the
            # held profile: a pure dict lookup, no second read, no lock.
            old_pose_key = get_effective_pose_key(character_name, profile=profile)
            profile["pose_key"] = ""
            profile["pose_flavor"] = ""
            profile["place"] = None          # the character stands up (§ 3.5)
            stored = save_character_profile(character_name, profile)
    if changed and stored and old_pose_key and not arriving:
        from app.core.transition_misses import note_switch
        note_switch(character_name, old_pose_key, "standing", profile=profile)
    if changed:
        if old_place:
            # The seat and the pose it was held for: the pose's exit clip may
            # carry the figure off the seat, and the stand point starts where
            # it sets the figure down.
            from app.core.room_stand import stand_up
            stand_up(character_name, from_place=old_place, from_pose_key=old_pose_key)
        _publish_activity_changed(character_name, "", old_display, "", None, old_place, stored=stored)


def _publish_activity_changed(character_name: str, pose: str, old_pose: str,
                              pose_key: str, place: Optional[dict] = None,
                              old_place: Optional[dict] = None, *,
                              stored: bool = True) -> None:
    """AV3D-3: push an activity change to the SSE state stream — carries the
    animation kind the worldmap would deliver, so a streaming client swaps
    the figure's clip without waiting for its next poll. No-op when neither
    the activity nor the place actually changed. ``pose`` is the display
    text, ``pose_key`` the catalog key the animation is resolved from,
    ``place`` the profile field the setter just assigned (``{"id", "slot",
    "room_id"}``) or None — the client seats the figure from it, so a seat
    change under an unchanged pose is an event too."""
    if pose == old_pose and place == old_place:
        return
    try:
        from app.core.state_events import publish as _publish_state
        from app.core.expression_pose_maps import resolve_pose_animation
        _publish_state("activity_changed", character_name,
                       activity=pose, animation=resolve_pose_animation(pose_key),
                       place=place)
    except Exception:
        pass

    from app.core import sync_topics
    if stored:
        sync_topics.changed_at(character_name, topics=("presence", "self"))


def get_effective_activity(character_name: str,
                           profile: Optional[Dict[str, Any]] = None) -> str:
    """Display activity — mirrors the ``is_sleeping`` flag (B1).

    The flag is the authority for the sleep state; the stored pose stays
    decoupled from it. ONE read-side resolution used by the player display and
    the expression-image generation alike → "Sleeping" shows up consistently
    everywhere without coupling the pose fields to the flag.
    """
    if not character_name:
        return ""
    if profile is None:
        profile = get_character_profile(character_name) or {}
    try:
        if is_character_sleeping(character_name, profile=profile):
            return "Sleeping"
    except Exception:
        swallowed(logger, "character.get_effective_activity")
    return profile.get("pose_flavor") or profile.get("pose_key") or ""


def get_effective_pose_key(character_name: str,
                           profile: Optional[Dict[str, Any]] = None) -> str:
    """Render/animation key — mirrors the ``is_sleeping`` flag like
    ``get_effective_activity`` does for the display text.

    Sleeping resolves to the catalog key ``sleeping`` (its animation is the
    lying clip), otherwise the stored ``pose_key``.
    """
    if not character_name:
        return ""
    try:
        if is_character_sleeping(character_name, profile=profile):
            return "sleeping"
    except Exception:
        swallowed(logger, "character.get_effective_pose_key")
    return get_character_pose_key(character_name, profile=profile)


def get_character_current_room(character_name: str,
                               profile: Optional[Dict[str, Any]] = None) -> str:
    """The current room id ("" when none).

    ``profile``: an already-loaded profile to read from (see
    ``get_character_current_location``).
    """
    if not character_name:
        return ""
    if profile is None:
        profile = get_character_profile(character_name)
    return profile.get("current_room", "")


def save_character_current_room(character_name: str, room_id: str,
                                _party_drag: bool = False,
                                _initial_placement: bool = False,
                                stand: bool = True):
    """Store the current room (room id) and check the outfit-type compliance
    for the room (overrides the location's requirement).

    stand: False skips the server STAND POINT (``room_stand.stand_up``) for
    the named character only. The avatar's room changes pass it (plan E4,
    decision 5b — ``/play/pos`` with ``entry_room`` and ``/play/enter-room``):
    the client walked the figure there and its reported point is already
    judged, so a stand point written here would be a moved position without
    origin that the next poll snaps the figure onto. Party followers dragged
    along still get their stand point (the drag calls this with the default).

    _party_drag: True only for a party follower dragged along (recursion
    guard, like save_character_current_location).
    _initial_placement: True only for the first placement of a just-created
    character — it did not walk in from anywhere, so no movement narration
    (storyteller lines other characters perceive), no follow suggestion and
    no compliance run (the creator runs it once when the character is
    dressed)."""
    # A linked family has ONE place: a dormant member's place is the place of
    # the member standing in the world (linked_characters.placement_owner).
    from app.core.linked_characters import placement_owner
    _owner = placement_owner(character_name)
    if _owner != character_name:
        if not _owner:
            logger.warning("%s: nobody of the linked family stands in the world — "
                           "%s not stored", character_name, room_id)
            return
        character_name = _owner
    from app.core.keyed_lock import keyed_lock
    # Refuse before interrupting an interaction, which writes both profiles.
    # Recheck under the write lock in case a concurrent location move intervenes.
    cur_loc = get_character_current_location(character_name)
    if room_id and not _room_in_location(room_id, cur_loc):
        logger.warning("%s: room %s is not part of location %s — not stored",
                       character_name, room_id, cur_loc)
        return
    # A pair clip holds two figures at ONE anchor in one room. Walking out of
    # that room ends it for both — the same rule a journey, a teleport and a
    # new pose already follow; without it the partner keeps playing a duet
    # with someone who left.
    #
    # BEFORE THE LOCK, exactly as in ``save_character_current_location``:
    # ``end_interaction`` takes both partners' profile locks in sorted-name
    # order, and holding ours while asking for the partner's would invert that
    # order for half the name pairs. The profile is read fresh under the lock
    # afterwards, so the room is written into a copy that already has whatever
    # the interaction end stored.
    if room_id != (get_character_current_room(character_name) or ""):
        _interrupt_prop_action(character_name, "room")
        from app.core.interaction_engine import end_interaction
        end_interaction(character_name, reason="room")
        # And a live walk order (plan E3 decision 20): its flip would put the
        # figure back onto a point of the room it just left. A decision point
        # publishes its room-change walk only after this setter returns.
        from app.core.motion_orders import cancel_for
        cancel_for(character_name, reason="room")
    # Read AND write under the per-character profile lock (DATA-3): the save
    # writes the whole profile_json blob. The span ends at the save —
    # ``stand_up``, the party drag (another character's profile) and the
    # compliance run below all write profiles of their own.
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        old_room = profile.get("current_room", "")
        cur_loc = profile.get("current_location", "")
        if room_id and not _room_in_location(room_id, cur_loc):
            logger.warning("%s: room %s is not part of location %s — not stored",
                           character_name, room_id, cur_loc)
            return
        profile["current_room"] = room_id
        if room_id != old_room:
            # A place is per room (plan-posen-plaetze.md § 3.5): whoever leaves
            # the room stands up from its seat — in the SAME profile write, so
            # no reader ever sees the lounge's armchair held from the kitchen.
            profile["place"] = None
        stored = save_character_profile(character_name, profile)
        if stored and cur_loc and room_id and room_id != old_room:
            from app.core.hooks import emit
            from app.core.keyed_lock import _after_locks
            # Queue once with the write; callbacks run after all lock exits.
            _after_locks(lambda: emit("character.entered_room", character=character_name,
                                      location_id=cur_loc, room_id=room_id))
    if stored and room_id != old_room:
        _notify_prop_presence(cur_loc, old_room)
        _notify_prop_presence(cur_loc, room_id)

    # WHERE IN THE ROOM the character now stands is the server's word (T4):
    # the free point nearest the one it arrived on — the doorstep of a walk,
    # the spot it was standing on when it stepped through. A room that offers
    # none leaves the position alone. Party followers come through here too
    # (`_drag_party_followers_to_room` below calls this very function), and the
    # leader is placed first, so a follower keeps its distance from it.
    if stand and room_id and room_id != old_room:
        try:
            from app.core.room_stand import stand_up
            stand_up(character_name)
        except Exception as _rse:
            logger.debug("room stand point failed for %s: %s",
                         character_name, _rse)

    # AV3D-3: room-change push (within-location moves; cross-location moves
    # publish via save_character_current_location). Clearing counts too —
    # the map client moves the figure back to the location default.
    if room_id != old_room:
        try:
            from app.core.state_events import publish as _publish_state
            _publish_state("room_changed", character_name,
                           location_id=cur_loc, room_id=room_id or "")
        except Exception:
            pass

    if room_id != old_room:
        from app.core import sync_topics
        if stored:
            sync_topics.changed_at(character_name, cur_loc)
            sync_topics.avatars([character_name], "notices")
    # state_history event on a real room change — otherwise room changes stay
    # invisible to the diary/activity evaluation (only the location used to be tracked).
    if room_id and room_id != old_room:
        # The character's own language — these lines are narrated about it and
        # stored in its history, and the ground's default word is translated.
        _lang = get_character_language(character_name) or "de"
        room_name = _room_name_for(room_id, cur_loc, _lang)
        record_state_change(character_name, "room", room_id,
                             metadata={"name": room_name, "old": old_room})
        # C1: movement trace (storyteller) on a room change WITHIN the same
        # location. Guard: both rooms belong to the current location, so the
        # room reset during a cross-location move (the old room belongs to the
        # old location then) is NOT mistaken for a room change.
        if not _initial_placement and old_room \
                and _room_in_location(old_room, cur_loc) \
                and _room_in_location(room_id, cur_loc):
            _old_rn = _room_name_for(old_room, cur_loc, _lang)
            from app.core.i18n import t as _t
            _movement_trace(character_name, cur_loc, old_room,
                            _t("{name} leaves {old} (towards {new}).", _lang).format(
                                name=character_name, old=_old_rn, new=room_name),
                            sync_stored=stored)
            _movement_trace(character_name, cur_loc, room_id,
                            _t("{name} enters {place}.", _lang).format(
                                name=character_name, place=room_name),
                            sync_stored=stored)
            _suggest_follow_after_move(character_name, cur_loc, old_room,
                                       cur_loc, room_id, room_name)

        # Party drag (room): when the leader changes room, every follower is
        # pulled into the same room. _party_drag prevents recursion.
        if not _party_drag:
            _drag_party_followers_to_room(character_name, room_id)

    # Decency compliance only on a real room change, and never for the avatar
    if not room_id or room_id == old_room or _initial_placement:
        return
    try:
        from app.models.account import is_player_controlled
        if is_player_controlled(character_name):
            return
        from app.core.outfit_compliance import apply_outfit_compliance
        apply_outfit_compliance(character_name)
    except Exception as _e:
        from app.core.log import get_logger
        get_logger("character_model").debug(
            "outfit compliance on room change failed: %s", _e)


def get_character_current_feeling(character_name: str, *, profile=None) -> str:
    """The character's current feeling ("" when it has none)."""
    if not character_name:
        return ""
    profile = profile if profile is not None else get_character_profile(character_name)
    return profile.get("current_feeling", "")


def save_character_current_feeling(character_name: str, feeling: str):
    """Stores the current feeling."""
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3).
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        old_feeling = profile.get("current_feeling", "")
        profile["current_feeling"] = feeling
        stored = save_character_profile(character_name, profile)
    if feeling != old_feeling:
        from app.core import sync_topics
        if stored:
            sync_topics.changed_at(character_name, topics=("presence", "self"))
    # Generate the background variant for the new mood so a current image is
    # ready by the time the character is switched to. Low-priority GPU task.
    if feeling and feeling != old_feeling:
        _schedule_background_variant(character_name)


def force_set_status(character_name: str,
                     location: Optional[str] = None,
                     room: Optional[str] = None,
                     activity: Optional[str] = None,
                     feeling: Optional[str] = None,
                     pose: Optional[str] = None) -> Dict[str, Any]:
    """Direct write of character state — no LLM, no AgentLoop, no guards.

    For plot/admin overrides where the story or world needs to put a
    character somewhere/in some state regardless of in-progress activities,
    chat sessions, or partner locks. Use sparingly — bypasses every safety
    that the scheduler-driven ``_action_set_status`` and the AgentLoop
    bump+hint pattern provide.

    ``pose`` names the catalog KEY outright (the NPC director picks it from
    the list it was shown): the key is set exactly and ``activity`` becomes
    the display text. Without it ``activity`` is resolved to a key as today.

    Returns a dict with the keys that were actually written.
    """
    if not character_name:
        return {}
    written: Dict[str, Any] = {}
    if location is not None:
        save_character_current_location(character_name, location=location)
        written["location"] = location
    if room is not None:
        save_character_current_room(character_name, room)
        written["room"] = room
    if activity is not None:
        # A two-person pose has no meaning for a single character; an
        # override that names one keeps the previous pose rather than
        # failing the whole write. So does a turn older than the pair the
        # character has entered since (``StaleDecision``).
        from app.core.interaction_engine import StaleDecision
        from app.core.pose_catalog import PairPoseWithoutPartner
        try:
            if pose:
                set_pose_intent(character_name, pose, flavor=activity)
                written["pose"] = pose
            else:
                set_pose_intent(character_name, activity)
            written["activity"] = activity
        except PairPoseWithoutPartner as e:
            logger.info("force_set_status(%s): '%s' is a two-person pose (%s) "
                        "— activity not written", character_name, activity, e)
        except StaleDecision as e:
            logger.info("force_set_status(%s): activity '%s' not written — %s",
                        character_name, activity, e)
    if feeling is not None:
        save_character_current_feeling(character_name, feeling)
        written["feeling"] = feeling
    return written


# === Outfit-Intent (Runtime, in character_state.meta) ====================
# Plan: development_instructions/plan-outfit-system-rethink.md §3
# Replaces runtime_outfit_skip, outfit_locked and parts of outfit_exceptions.
# forbidden_slots expires on location changes and sleep
# (see save_character_current_location).

OUTFIT_INTENT_DEFAULT = {
    "forced_pieces": {},        # {slot: item_id} — explicitly set
    "forbidden_slots": [],      # slots explicitly kept empty
    "target_outfit_type": None, # optional style hint for auto-fill
    "locked": False,            # global hands-off switch
}


def get_outfit_intent(character_name: str) -> Dict[str, Any]:
    """Return the outfit intent dictionary with defaults.

    Read character_state.meta and fill missing fields with defaults,
    always returning a complete dictionary.
    """
    if not character_name:
        return dict(OUTFIT_INTENT_DEFAULT, forced_pieces={}, forbidden_slots=[])
    profile = get_character_profile(character_name)
    raw = profile.get("outfit_intent") or {}
    if not isinstance(raw, dict):
        raw = {}
    return {
        "forced_pieces": dict(raw.get("forced_pieces") or {}),
        "forbidden_slots": list(raw.get("forbidden_slots") or []),
        "target_outfit_type": raw.get("target_outfit_type") or None,
        "locked": bool(raw.get("locked", False)),
    }


def set_outfit_intent(character_name: str, intent: Dict[str, Any]) -> None:
    """Write the complete intent dictionary into character_state.meta."""
    if not character_name:
        return
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3).
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        profile["outfit_intent"] = {
            "forced_pieces": dict(intent.get("forced_pieces") or {}),
            "forbidden_slots": list(intent.get("forbidden_slots") or []),
            "target_outfit_type": intent.get("target_outfit_type") or None,
            "locked": bool(intent.get("locked", False)),
        }
        save_character_profile(character_name, profile)


def _update_outfit_intent(character_name: str, **changes) -> Dict[str, Any]:
    """Helper: read the intent, merge fields, write it back. Returns the new
    intent.

    READ AND WRITE under the per-character profile lock (DATA-3): this is a
    read-modify-write of ONE key of the profile, so without the span two
    concurrent field changes (the lock switch and a forced piece, say) would
    each write the other's pre-state back. ``keyed_lock`` is an RLock, so the
    same lock taken again inside ``set_outfit_intent`` just nests.
    """
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        intent = get_outfit_intent(character_name)
        intent.update(changes)
        set_outfit_intent(character_name, intent)
        return intent


def add_forbidden_slot(character_name: str, slot: str) -> None:
    """Mark a slot intentionally empty."""
    if not (character_name and slot):
        return
    intent = get_outfit_intent(character_name)
    if slot not in intent["forbidden_slots"]:
        intent["forbidden_slots"].append(slot)
        intent["forbidden_slots"].sort()
        set_outfit_intent(character_name, intent)


def clear_forbidden_slots(character_name: str) -> None:
    """Clear the entire list, for example on a location change."""
    if not character_name:
        return
    intent = get_outfit_intent(character_name)
    if intent["forbidden_slots"]:
        intent["forbidden_slots"] = []
        set_outfit_intent(character_name, intent)


def is_outfit_locked(character_name: str) -> bool:
    """Whether the character outfit is locked against automatic changes.

    Read outfit_intent.locked, replacing the retired profile.outfit_locked.
    """
    if not character_name:
        return False
    return get_outfit_intent(character_name)["locked"]


def set_outfit_locked(character_name: str, locked: bool) -> None:
    """Set or clear the outfit lock through intent.locked."""
    if not character_name:
        return
    _update_outfit_intent(character_name, locked=bool(locked))


# === Special activities (per character, in character_config.json) ===

# === Allowed locations: deprecated =========================================
# allowed_locations was removed. Block rules control access; knowledge and
# visibility use knowledge_item_id on locations/rooms. The getter remains
# a no-op for external callers.

def _migrate_outfits(outfits: list) -> list:
    """Convert location/activity to locations/activities idempotently.

    Already migrated entries remain unchanged."""
    migrated = []
    for o in outfits:
        if "locations" in o:
            # Already migrated: ensure id, image, excluded_locations and options exist.
            if not o.get("id"):
                o["id"] = uuid.uuid4().hex[:8]
            if "image" not in o:
                o["image"] = ""
            if "excluded_locations" not in o:
                o["excluded_locations"] = []
            if not isinstance(o.get("options"), dict):
                o["options"] = {}   # a row from before the per-outfit options (boots plan Task 10)
            migrated.append(o)
            continue
        # Old format: {location, activity, outfit}. A stored row keeps its id:
        # saves upsert by id, so a fresh one per read would add a copy instead
        # of replacing the row.
        migrated.append({
            "id": o.get("id") or uuid.uuid4().hex[:8],
            "name": "",
            "outfit": o.get("outfit", ""),
            "locations": [o["location"]] if o.get("location") else [],
            "activities": [o["activity"]] if o.get("activity") else [],
            "excluded_locations": [],
            "image": "",
            "options": {},
        })
    return migrated


# ---------------------------------------------------------------------------
# Soul files: template-driven creation
# ---------------------------------------------------------------------------

# Map template feature to soul file. None means always enabled.
_SOUL_FILE_FEATURES = {
    "personality.md":    None,                  # always
    "tasks.md":          None,                  # always
    "presence.md":       None,                  # always — outward presence
    "roleplay_rules.md": "roleplay_rules_enabled",
    "beliefs.md":        "beliefs_enabled",
    "lessons.md":        "lessons_enabled",
    "goals.md":          "goals_enabled",
    "soul.md":           "soul_enabled",
}


def _soul_template_dir() -> Path:
    """The shared/templates/soul/ directory at repository root."""
    return Path(__file__).resolve().parents[2] / "shared" / "templates" / "soul"


def populate_soul_files_from_profile(character_name: str,
                                     profile: Optional[Dict[str, Any]] = None) -> int:
    """Write profile values into the MD files, under the first ## section.

    Called from save_character_profile after ensure_soul_files. Only takes
    effect when:
      - the template has a field with source_file
      - the profile carries a value for that field key
      - the MD file exists AND its first section is empty
    Never overwrites an MD file that already has content.

    ``profile``: the profile being saved — pass it, because the value to be
    rescued only exists in that dict; reading it back from the DB would come
    up empty (the key never reaches the blob any more).

    Returns: number of files populated.
    """
    if not character_name:
        return 0
    if profile is None:
        profile = get_character_profile(character_name)
    template_id = profile.get("template", "")
    if not template_id:
        return 0
    try:
        from app.models.character_template import get_template
        tmpl = get_template(template_id)
    except Exception:
        return 0
    if not tmpl:
        return 0

    char_dir = get_character_dir(character_name)
    populated = 0
    for section in tmpl.get("sections", []):
        for field in section.get("fields", []):
            source_file = field.get("source_file")
            if not source_file:
                continue
            key = field.get("key", "")
            if not key:
                continue
            value = profile.get(key)
            if not value or not isinstance(value, str) or not value.strip():
                continue
            # A linked character's SHARED section is its leader's file (the
            # value was injected from there) — never copied into its own.
            from app.core.linked_characters import soul_owner
            if soul_owner(character_name, source_file) != character_name:
                continue
            md_path = char_dir / source_file
            if not md_path.exists():
                continue
            # Round-trip guard: _inject_soul_md_values puts the full MD body
            # (incl. "## " sub-headings) back into profile[key] on read. If
            # the user saves without editing, that value comes back here. We
            # must not inject structured markdown as a section body —
            # otherwise the "## " lines duplicate as new headings on each save.
            if any(line.strip().startswith("## ")
                   for line in value.splitlines()):
                continue
            existing = md_path.read_text(encoding="utf-8")
            new_text = _inject_into_first_empty_section(existing, value.strip())
            if new_text and new_text != existing:
                from app.models.character_template import invalidate_source_file
                try:
                    md_path.write_text(new_text, encoding="utf-8")
                finally:
                    invalidate_source_file(md_path)
                populated += 1
    if populated:
        logger.info("Soul-Files befuellt aus Profil fuer %s: %d", character_name, populated)
    return populated


def _inject_into_first_empty_section(md_text: str, content: str) -> str:
    """Write content under the first empty ## section.

    Return unchanged text if no empty section exists or content is already present."""
    if not md_text:
        return md_text
    lines = md_text.splitlines()
    out_lines = []
    injected = False
    i = 0
    while i < len(lines):
        line = lines[i]
        out_lines.append(line)
        if not injected and line.startswith("## "):
            # Check whether this section is empty until the next ## or EOF.
            j = i + 1
            section_body = []
            while j < len(lines) and not lines[j].startswith("## ") and not lines[j].startswith("# "):
                section_body.append(lines[j])
                j += 1
            body_text = "\n".join(section_body).strip()
            if not body_text:
                # Leere Section → content einsetzen
                out_lines.append(content)
                if section_body and section_body[-1] == "":
                    out_lines.append("")  # behalte trenner
                injected = True
                i = j
                continue
        i += 1
    if injected:
        return "\n".join(out_lines).rstrip() + "\n"
    return md_text


def ensure_soul_files(character_name: str,
                      profile: Optional[Dict[str, Any]] = None) -> int:
    """Create missing soul MD files from shared/templates/soul/.

    Honors the character's template features: a field gated by a feature is
    only created when that feature is on in the active template (ungated ->
    always).

    ``profile``: the profile to take the template from. Pass it when the
    character row is not written yet (creation) — otherwise it is read from
    the DB.

    Returns: number of newly created files.
    """
    if not character_name:
        return 0

    char_dir = get_character_dir(character_name)
    soul_dir = char_dir / "soul"

    # Determine the active template + features
    if profile is None:
        profile = get_character_profile(character_name)
    template_id = profile.get("template", "")
    features = {}
    if template_id:
        try:
            from app.models.character_template import get_template
            tmpl = get_template(template_id)
            features = (tmpl or {}).get("features", {}) or {}
        except Exception:
            features = {}

    tpl_dir = _soul_template_dir()
    created = 0
    for fname, feature in _SOUL_FILE_FEATURES.items():
        # Check the feature (always create ungated files)
        if feature and not features.get(feature, False):
            continue
        target = soul_dir / fname
        if target.exists():
            continue
        src = tpl_dir / fname
        if not src.exists():
            continue
        soul_dir.mkdir(parents=True, exist_ok=True)
        from app.models.character_template import invalidate_source_file
        try:
            target.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        finally:
            invalidate_source_file(target)
        created += 1
    if created:
        logger.info("Soul-Files angelegt fuer %s: %d", character_name, created)
    return created


_OUTFIT_COLUMNS = ("id", "name", "pieces", "image", "created_at")


def _load_outfits_file(character_name: str) -> List[Dict]:
    """Load outfit definitions from outfits_sets."""
    try:
        conn = get_connection()
        rows = conn.execute(
            "SELECT id, name, pieces, image, meta, created_at FROM outfits_sets "
            "WHERE character_name=? ORDER BY created_at ASC",
            (character_name,),
        ).fetchall()
    except Exception as e:
        logger.warning("_load_outfits_file DB-Fehler fuer %s: %s", character_name, e)
        return []
    outfits = []
    for r in rows:
        try:
            pieces = json.loads(r[2] or "[]")
        except Exception:
            swallowed(logger, "character._load_outfits_file: pieces")
            pieces = []
        try:
            meta = json.loads(r[4] or "{}")
        except Exception:
            swallowed(logger, "character._load_outfits_file: meta")
            meta = {}
        outfit = {
            "id": r[0],
            "name": r[1] or "",
            "image": r[3] or "",
            "created_at": r[5] or "",
            "pieces": pieces,
        }
        outfit.update(meta)
        outfits.append(outfit)
    return outfits


def _upsert_outfit_rows(character_name: str, outfits: List[Dict]) -> bool:
    """Insert or update the named outfit sets in outfits_sets, excluding
    image_meta. True when the write landed.

    UPSERT ONLY: a set of the character that is missing from ``outfits`` stays
    untouched — removing one is ``delete_character_outfit``. Deleting by
    absence used to drop a set another writer had added after this caller
    read its list."""
    now = utc_now_iso()
    try:
        with transaction() as conn:
            for outfit in outfits:
                oid = outfit.get("id")
                if not oid:
                    continue
                pieces = outfit.get("pieces", [])
                meta = {k: v for k, v in outfit.items()
                        if k not in _OUTFIT_COLUMNS and k != "image_meta"}
                conn.execute("""
                    INSERT INTO outfits_sets (id, character_name, name, pieces,
                        image, meta, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name=excluded.name,
                        pieces=excluded.pieces,
                        image=excluded.image,
                        meta=excluded.meta
                """, (
                    oid,
                    character_name,
                    outfit.get("name", ""),
                    json.dumps(pieces, ensure_ascii=False),
                    outfit.get("image", ""),
                    json.dumps(meta, ensure_ascii=False),
                    outfit.get("created_at", now),
                ))
    except Exception as e:
        logger.error("Outfit sets of %s not written: %s", character_name, e)
        return False
    return True


def _get_outfit_sidecar_path(character_name: str, image_filename: str) -> Path:
    """Path of an outfit image sidecar (same stem, .json extension)."""
    stem = Path(image_filename).stem
    return get_character_outfits_dir(character_name) / f"{stem}.json"


def save_outfit_image_meta(character_name: str, image_filename: str, meta: Dict[str, Any]):
    """Write the sidecar metadata of an outfit image. Never creates the
    character dir: for a deleted character the write is skipped (logged)."""
    p = _get_outfit_sidecar_path(character_name, image_filename)
    try:
        p.parent.mkdir(exist_ok=True)
        p.write_text(
            json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
    except OSError as e:
        logger.warning("Outfit image meta %s/%s not written: %s",
                       character_name, image_filename, e)


def get_character_outfits(character_name: str) -> List[Dict]:
    """Return all defined outfits from outfits_sets.

    Automatically migrate old fields (locations: str to list).
    Ignore embedded image_meta from old profiles; the sidecar is authoritative."""
    if not character_name:
        return []
    raw = _load_outfits_file(character_name)
    return _migrate_outfits(raw)


def find_outfit_by_image(character_name: str, image_filename: str) -> Optional[Dict]:
    """Find an outfit by its image filename.

    The recreation dialog uses reference_images[input_reference_image_1] to
    reconstruct the outfit at creation, including old images without canonical.outfits.
    """
    if not character_name or not image_filename:
        return None
    fn = image_filename.strip()
    for o in get_character_outfits(character_name):
        if (o.get("image") or "").strip() == fn:
            return o
    return None


def save_character_outfits(character_name: str, outfits: List[Dict]) -> bool:
    """Insert or update the given outfit sets, excluding image_meta. True when
    the write landed.

    Only the sets in ``outfits`` are written; every other set of the character
    stays as it is (no delete by absence — ``delete_character_outfit`` removes
    a set). A set without a name gets the next free ``OutfitN`` among the
    stored sets and the given ones. image_meta belongs in the JSON sidecar
    beside the PNG, not the DB."""
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        taken = None
        for outfit in outfits:
            if not outfit.get("name", "").strip():
                if taken is None:
                    taken = get_character_outfits(character_name) + list(outfits)
                outfit["name"] = _next_outfit_name(taken)
        return _upsert_outfit_rows(character_name, outfits)


def _next_outfit_name(outfits: List[Dict]) -> str:
    """Generate next auto-name like Outfit1, Outfit2, ... that is not yet taken."""
    existing_names = {o.get("name", "") for o in outfits}
    idx = 1
    while f"Outfit{idx}" in existing_names:
        idx += 1
    return f"Outfit{idx}"


def _outfit_options(outfit_data: Dict, character_name: str, *, live: bool) -> Dict[str, Any]:
    """The per-outfit ``options`` of a saved set (``app.core.outfit_options``): what ``outfit_data`` carries
    (only the known keys — the boot hem and the open / closed map ``piece_state``), else — for a new set, ``live``
    — the character's live values, so a saved outfit reproduces the hem and the open pieces it was saved with."""
    from app.core.outfit_options import (BOOT_HEM_KEY, PIECE_STATE_KEY, boot_hem, clean_piece_state_map,
                                         normalise_hem, piece_states)
    given = outfit_data.get("options")
    if isinstance(given, dict):
        try:
            hem = normalise_hem(given.get(BOOT_HEM_KEY))
        except ValueError:
            hem = None
        return {BOOT_HEM_KEY: hem, PIECE_STATE_KEY: clean_piece_state_map(given.get(PIECE_STATE_KEY))}
    if live:
        profile = get_character_profile(character_name) or {}
        return {BOOT_HEM_KEY: boot_hem(profile), PIECE_STATE_KEY: piece_states(profile)}
    return {}


def add_character_outfit(character_name: str, outfit_data: Dict) -> str:
    """Add or update an outfit.

    outfit_data: {id?, name, outfit, locations[], activities[], pieces[], remove_slots[], options{boot_hem, piece_state},
    hairstyle?}
    (``options``: the per-outfit options of ``app.core.outfit_options``; a new set without them stores the
    character's live value. ``hairstyle``: the id of the character's hairstyle the set wears — plan
    2026-11-12-unified-worn-pieces Task 13 / D5 — "" = the set leaves the hair as it is). Return the outfit ID.

    Read and write sit under ``keyed_lock("character_profile", name)`` (the lock ``delete_character_outfit``
    takes), and only THIS set is written: the other sets of the list read here are never written back, so a
    set another writer added or changed meanwhile survives."""
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        return _add_character_outfit_locked(character_name, outfit_data)


def _add_character_outfit_locked(character_name: str, outfit_data: Dict) -> str:
    """The body of ``add_character_outfit``; the caller holds the character's profile lock."""
    outfits = get_character_outfits(character_name)
    outfit_id = outfit_data.get("id", "")

    if outfit_id:
        # Update an existing set
        for existing in outfits:
            if existing.get("id") == outfit_id:
                name = outfit_data.get("name", existing.get("name", ""))
                if not name or not name.strip():
                    name = _next_outfit_name(outfits)
                existing["name"] = name
                existing["outfit"] = outfit_data.get("outfit", existing.get("outfit", ""))
                existing["locations"] = outfit_data.get("locations", existing.get("locations", []))
                existing["activities"] = outfit_data.get("activities", existing.get("activities", []))
                existing["excluded_locations"] = outfit_data.get("excluded_locations", existing.get("excluded_locations", []))
                if "image" in outfit_data:
                    existing["image"] = outfit_data["image"]
                if "pieces" in outfit_data:
                    existing["pieces"] = list(outfit_data["pieces"] or [])
                if "remove_slots" in outfit_data:
                    existing["remove_slots"] = list(outfit_data["remove_slots"] or [])
                if "options" in outfit_data:
                    existing["options"] = _outfit_options(outfit_data, character_name, live=False)
                if "hairstyle" in outfit_data:
                    existing["hairstyle"] = str(outfit_data.get("hairstyle") or "").strip()
                # Dead key of the abolished per-slot colour override.
                existing.pop("pieces_colors", None)
                save_character_outfits(character_name, [existing])
                return outfit_id

    # New outfit
    outfit_id = uuid.uuid4().hex[:8]
    name = outfit_data.get("name", "")
    if not name or not name.strip():
        name = _next_outfit_name(outfits)
    new_outfit = {
        "id": outfit_id,
        "name": name,
        "outfit": outfit_data.get("outfit", ""),
        "pieces": list(outfit_data.get("pieces", []) or []),
        "remove_slots": list(outfit_data.get("remove_slots", []) or []),
        "locations": outfit_data.get("locations", []),
        "activities": outfit_data.get("activities", []),
        "excluded_locations": outfit_data.get("excluded_locations", []),
        "image": outfit_data.get("image", ""),
        "options": _outfit_options(outfit_data, character_name, live=True),
        "hairstyle": str(outfit_data.get("hairstyle") or "").strip(),
        "created_at": outfit_data.get("created_at", utc_now_iso()),
    }
    save_character_outfits(character_name, [new_outfit])
    return outfit_id


_REMBG_SESSIONS: dict = {}
#: The thread count each cached session was made for (None = onnxruntime's from OMP_NUM_THREADS).
_REMBG_THREADS: dict = {}
_REMBG_SESSION_LOCK = None


def preload_rembg_session() -> None:
    """Load the rembg/u2net session in a background thread at server startup.

    Without preload, the first outfit postprocessing request blocks the event
    loop for about 5 s (170 MB ONNX model load, intermittently holding the GIL)."""
    import threading as _t
    def _worker():
        try:
            _get_rembg_session()
            logger.info("rembg-Preload abgeschlossen")
        except Exception as e:
            logger.warning("rembg-Preload fehlgeschlagen: %s", e)
    t = _t.Thread(target=_worker, daemon=True, name="rembg-preload")
    t.start()


def _get_rembg_session(model: str = "u2net"):
    """Lazily initialize and cache one rembg session per model.

    Reusing a session avoids repeated model loads and onnxruntime's
    pthread_setaffinity_np error on new InferenceSessions without explicit
    intra_op_num_threads in SessionOptions. A missing model file is
    downloaded into U2NET_HOME by rembg on first use.

    In a refit worker the session runs on the fit's live thread budget
    (``fit_kernels.explicit_threads``) instead of the worker's
    OMP_NUM_THREADS: a lone fit gets up to 16 threads, fits side by side
    share the cores (BiRefNet-DIS, 2026-11-18: 22 s per image on the old
    single thread, 6.3 s on 16, 7.8 s on 6). onnxruntime fixes its thread
    count per session, so a session made for a budget more than 1.5x off the
    current one is rebuilt (~5-6 s); elsewhere the count is None and nothing
    changes."""
    global _REMBG_SESSION_LOCK
    from app.core import fit_kernels
    threads = fit_kernels.explicit_threads()

    def _fits(made_for) -> bool:
        if threads is None or made_for is None:
            return threads == made_for
        return max(threads, made_for) <= 1.5 * min(threads, made_for)

    if model in _REMBG_SESSIONS and _fits(_REMBG_THREADS.get(model)):
        return _REMBG_SESSIONS[model]
    if _REMBG_SESSION_LOCK is None:
        import threading as _t
        _REMBG_SESSION_LOCK = _t.Lock()
    with _REMBG_SESSION_LOCK:
        if model in _REMBG_SESSIONS and _fits(_REMBG_THREADS.get(model)):
            return _REMBG_SESSIONS[model]
        _REMBG_SESSIONS.pop(model, None)        # the old one's memory goes before the new one loads
        # Set OMP_NUM_THREADS before importing rembg to keep onnxruntime
        # from attempting CPU affinity changes that fail inside containers.
        import os
        os.environ.setdefault("OMP_NUM_THREADS",
            os.environ.get("REMBG_OMP_NUM_THREADS", "4"))
        import onnxruntime as ort
        from rembg import new_session
        # No CPU memory arena: the arena keeps the peak of the largest run
        # forever — BiRefNet held ~11 GB of an idle server (measured
        # 2026-11-07). Without it the run's buffers go back after the matte.
        # rembg still fills the thread counts from OMP_NUM_THREADS.
        opts = ort.SessionOptions()
        opts.enable_cpu_mem_arena = False
        if threads:
            # set: rembg then leaves them alone
            opts.intra_op_num_threads = int(threads)
            opts.inter_op_num_threads = 1
        _REMBG_SESSIONS[model] = new_session(model, sess_opts=opts)
        _REMBG_THREADS[model] = threads
        logger.info("rembg session initialised (%s, %s)", model,
                    f"{threads} threads (fit budget)" if threads
                    else f"OMP_NUM_THREADS={os.environ.get('OMP_NUM_THREADS')}")
    return _REMBG_SESSIONS[model]


# The matte of expression images (since 2026-11-06; u2net cut hair and
# shoulders poorly): BiRefNet keeps hair edges where u2net leaves a soft halo
# and background between strands (measured 2026-10-25, ~5 s CPU per 1024 px
# render against a 30-170 s render).
PORTRAIT_REMBG_MODEL = "birefnet-portrait"

# Mesh inputs use BiRefNet-DIS instead: the portrait model leaves background
# between spread fingers, which image-to-3D turns into webbed or fused fingers;
# DIS cuts them cleanly (measured 2026-11-08 on T-pose fronts/backs, UniForge
# meshes with five separate fingers). DIS is too hard on loose hair strands
# (bright rims), so expression images stay on the portrait model.
MESH_INPUT_REMBG_MODEL = "birefnet-dis"

# ONE matte at a time per process. A BiRefNet run peaked at ~9.5 GB RSS
# (measured 2026-11-07, 768 px); two expression renders finishing seconds
# apart ran two mattes at once and the server was OOM-killed without a
# traceback. A matte takes seconds against a render of 10-60 s, so the
# wait is small. Every rembg call in the server goes through run_rembg.
_REMBG_RUN_LOCK = threading.Lock()


def run_rembg(data: bytes, model: str = "u2net", **kwargs) -> bytes:
    """rembg ``remove`` on the cached session of ``model``, one call at a
    time per process (see _REMBG_RUN_LOCK)."""
    from rembg import remove
    session = _get_rembg_session(model)
    with _REMBG_RUN_LOCK:
        try:
            return remove(data, session=session, **kwargs)
        finally:
            _malloc_trim()


def _malloc_trim() -> None:
    """Hand freed heap pages back to the OS after a matte: glibc keeps the
    freed buffers of a multi-GB run in its arenas otherwise. No-op off glibc."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:   # noqa: BLE001 — not glibc / not Linux
        pass


# rembg/u2net leaves near-transparent background specks; ignore alpha <= 16 (~6%).
OUTFIT_TRIM_ALPHA_THRESHOLD = 16


def trim_transparent_sides(img):
    """Crop horizontal alpha bounds while preserving original pixels and height."""
    if img.mode != "RGBA":
        return img
    alpha = img.getchannel("A")
    bbox = alpha.point(lambda value: 255 if value > OUTFIT_TRIM_ALPHA_THRESHOLD else 0).getbbox()
    if bbox:
        return img.crop((bbox[0], 0, bbox[2], img.height))
    return img


def postprocess_outfit_image(image_path: Path, mesh_input: bool = False,
                             portrait_matte: bool = False) -> Path:
    """Remove the background (rembg) and trim transparent margins on the sides.

    Args:
        image_path: Path to the outfit image.
        mesh_input: A T-pose render for image-to-3D: the BiRefNet-DIS mask
            (MESH_INPUT_REMBG_MODEL) is put on the ORIGINAL colours. rembg's
            own cutout blends edge pixels toward black, which reads as a dark
            rim around hair and limbs.
        portrait_matte: the BiRefNet portrait matte (PORTRAIT_REMBG_MODEL),
            also on the original colours, for an expression image.

    Returns:
        Path to the processed image (possibly renamed to .png).
    """
    try:
        from PIL import Image

        img_data = image_path.read_bytes()
        png_path = image_path.with_suffix(".png")
        if mesh_input or portrait_matte:
            import io as _io
            mask = run_rembg(img_data, MESH_INPUT_REMBG_MODEL if mesh_input
                             else PORTRAIT_REMBG_MODEL, only_mask=True)
            with Image.open(_io.BytesIO(img_data)) as _src:
                cut = _src.convert("RGB")
            cut.putalpha(Image.open(_io.BytesIO(mask)).convert("L").resize(cut.size))
            cut.save(png_path)
        else:
            result_data = run_rembg(img_data)
            # Save as PNG
            png_path.write_bytes(result_data)

        # Trim transparent margins on the sides
        try:
            _img = Image.open(png_path)
            _cropped = trim_transparent_sides(_img)
            if _cropped is not _img:
                _orig_w, _orig_h = _img.size
                _cropped.save(png_path)
                logger.info("Outfit-Bild gecroppt: %dx%d -> %dx%d",
                            _orig_w, _orig_h, _cropped.size[0], _cropped.size[1])
        except Exception as _crop_err:
            logger.warning("Outfit-Crop fehlgeschlagen: %s", _crop_err)

        # Delete the original if the name changed
        if image_path != png_path and image_path.exists():
            image_path.unlink()

        return png_path

    except Exception as e:
        logger.warning("Hintergrundentfernung fehlgeschlagen: %s", e)
        return image_path


def update_outfit_image(character_name: str, outfit_id: str, image: str,
                        image_meta: dict | None = None) -> bool:
    """Update an outfit's image field.

    Write image_meta as outfits/<image>.json, never embedded in outfits.json.
    Automatically delete this outfit's expression variants based on the old image.
    Only this set is written, under the character's profile lock (see ``add_character_outfit``)."""
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        found = next((o for o in get_character_outfits(character_name) if o.get("id") == outfit_id), None)
        if found is None:
            return False
        old_image = found.get("image", "")
        found["image"] = image
        if not save_character_outfits(character_name, [found]):
            return False

        # Write the new image sidecar if metadata is available.
        if image and image_meta:
            try:
                save_outfit_image_meta(character_name, image, image_meta)
            except Exception as _se:
                logger.warning("Sidecar write failed for %s: %s", image, _se)

        # Delete the old PNG and sidecar when replaced.
        if old_image and old_image != image:
            _delete_outfit_files(character_name, old_image)

        # Expression variants now depend on character, equipment, mood and
        # activity. Outfit image changes no longer invalidate the cache;
        # retain this no-op note for readability.
    return True


def _delete_outfit_files(character_name: str, image_filename: str) -> None:
    """Delete an outfit PNG and JSON sidecar from outfits/."""
    if not image_filename:
        return
    outfits_dir = get_character_outfits_dir(character_name)
    png = outfits_dir / image_filename
    sidecar = _get_outfit_sidecar_path(character_name, image_filename)
    for p in (png, sidecar):
        try:
            if p.exists():
                p.unlink()
        except Exception as _de:
            logger.warning("Outfit-Datei loeschen fehlgeschlagen %s: %s", p.name, _de)


def delete_character_outfit(character_name: str, outfit_id: str) -> bool:
    """Delete one owned preset, never its pieces, inventory or worn outfit.

    Delete the row directly: saving a filtered snapshot would rewrite other
    presets and could report success after a swallowed database error.
    """
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        with transaction() as conn:
            deleted = conn.execute(
                "DELETE FROM outfits_sets WHERE character_name=? AND id=? RETURNING image",
                (character_name, outfit_id),
            ).fetchone()
        if deleted is None:
            return False
        _delete_outfit_files(character_name, deleted["image"] or "")
    return True


def resolve_outfit_placeholders(outfit_text: str, character_name: str) -> str:
    """Replace outfit-text placeholders with direct character profile fields.

    Supported examples: {size}, {body_type}, {breast_size}, {butt_size},
    {hair_color}, {hair_length}, {eye_color}, {skin_color}, {gender}.
    Unknown placeholders remain unchanged.
    """
    if not outfit_text or '{' not in outfit_text:
        return outfit_text
    profile = get_character_profile(character_name)
    import re
    def _replace(match):
        key = match.group(1)
        val = profile.get(key)
        if val is not None and str(val) != "__custom__":
            return str(val)
        return match.group(0)
    return re.sub(r'\{([\w-]+)\}', _replace, outfit_text)



def save_character_default_outfit(character_name: str, outfit: str):
    """Save the default outfit."""
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3).
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        profile["default_outfit"] = outfit
        save_character_profile(character_name, profile)


def get_character_default_outfit(character_name: str) -> str:
    """Return the default outfit."""
    if not character_name:
        return ""
    return get_character_profile(character_name).get("default_outfit", "")


def character_exists(name: str) -> bool:
    """Whether a character with this exact name exists in the world.

    Case-insensitive, without resolving partial names. The dangling-reference
    filter excludes relationships, memories and commitments to absent characters
    from prompts. Data stays in the DB and reappears on import; see
    plan-character-import-fresh-start.md.

    A DORMANT character exists (it stands nowhere, but everybody's
    relationships with and memories of it stay), a RETIRED one as well; a
    pooled NPC does not.
    """
    n = (name or "").strip().lower()
    if not n:
        return False
    try:
        return n in {c.lower() for c in list_existing_characters()}
    except Exception:
        swallowed(logger, "character.character_exists")
        return False


def list_available_characters(include_pooled: bool = False, *, include_dormant: bool = False,
                              strict: bool = False) -> List[str]:
    """List available characters from the DB.

    Filtering:
      - Leading underscores (_messaging_frame, _system) mark internal characters.
      - Reserved names (admin, user, system, default, player, "") represent login
        accounts or sentinels. They must never appear in galleries, rosters or
        chat pickers, even if accidentally stored in characters.
      - POOLED temporary NPCs (``status='pooled'``, plan-npc-auto-spawn.md
        § 3) stand nowhere in the world: their profile is only kept so a later
        spawn can re-use it. This is THE roster gate, so filtering here is what
        keeps them out of the worldmap payload, the earshot lists, the agent
        loop and every character picker at once. ``include_pooled=True`` is for
        the pool's own bookkeeping and for the name-collision check — a pooled
        name is still taken. It returns EVERY row, dormant ones included.
      - DORMANT characters (``status='dormant'``, a linked family member that
        stands nowhere right now) are out of the roster the same way
        (``is_out_of_world``). ``include_dormant=True`` adds them back — the
        existence question (``character_exists``) and the admin editor.

    The roster IS the DB table (DATA-17): the filesystem fallback that used to
    run for a world without rows read ``character_profile.json`` files that
    nothing writes any more, and it hid a failing query behind a world that
    merely looked empty. A DB error is logged at ERROR and answers "nobody".
    """
    try:
        conn = get_connection()
        rows = conn.execute(
            "SELECT name, COALESCE(status,'') FROM characters ORDER BY name ASC"
        ).fetchall()
    except Exception as e:
        if strict:
            raise
        logger.error("list_available_characters DB error: %s", e, exc_info=True)
        return []
    return [r[0] for r in rows if _is_real_character(r[0])
            and (include_pooled or not is_out_of_world(r[1])
                 or (include_dormant and r[1] == DORMANT_STATUS))]


def list_existing_characters(*, strict: bool = False) -> List[str]:
    """Everybody the admin may know and edit: the roster plus the dormant and
    the retired. For the question whether a character exists, never for who
    may act or be rendered — a retired one may not."""
    out_of_world = OUT_OF_WORLD_STATUSES - {DORMANT_STATUS, RETIRED_STATUS}
    try:
        rows = get_connection().execute(
            "SELECT name, COALESCE(status,'') FROM characters ORDER BY name ASC").fetchall()
    except Exception as e:
        if strict:
            raise
        logger.error("list_existing_characters DB error: %s", e, exc_info=True)
        return []
    return [r[0] for r in rows if _is_real_character(r[0]) and r[1] not in out_of_world]


def list_character_places() -> Dict[str, Tuple[str, str]]:
    """Where the whole roster stands — ``{name: (location_id, room)}``, ONE query.

    The bulk twin of asking :func:`get_character_current_location` and
    :func:`get_character_current_room` for every name of
    :func:`list_available_characters` (``room_entry.characters_in_room``
    asks exactly that on every room roster, and the worldmap payload asks it
    on every 3-second poll). Those two readers load the FULL profile — JSON
    parse, config overlay, linked-character overlay, soul files — only to read
    two values that live in ``character_state`` anyway.

    Same answer, value for value (``scripts/smoke_room_occupancy_bulk.py``):

    * roster: the default filter of ``list_available_characters`` — real
      names only, no pooled and no dormant row, ordered by name;
    * values: ``get_character_profile`` overwrites the profile's own
      ``current_location``/``current_room`` with the ``character_state`` row,
      or with ``""`` when there is no row — so ``profile_json`` never decides
      them, and neither do the config, linked-character or soul overlays;
    * a ``profile_json`` that does not parse to an object makes
      ``get_character_profile`` fall back to its empty default profile, which
      has no place at all — the CASE below answers ``""`` for that row too.
      JSON5 parsing (flag 2) is the superset that, like Python's ``json``,
      accepts ``NaN``/``Infinity``, which ``json.dumps`` writes.

    The room is returned raw, exactly as the reader returns it (no strip).
    A traveller's place is whatever the travel ticker stored as its nearest
    cell — the readers compute nothing from the journey, and neither does this.
    A DB error is logged at ERROR and answers "nobody", like the roster.
    """
    profile_ok = ("CASE WHEN COALESCE(c.profile_json, '') = '' THEN 1 "
                  "WHEN json_valid(c.profile_json, 2) "
                  "THEN json_type(c.profile_json) = 'object' ELSE 0 END")
    try:
        rows = get_connection().execute(
            "SELECT c.name, COALESCE(c.status, ''), "
            f"       CASE WHEN {profile_ok} THEN COALESCE(s.current_location, '') ELSE '' END, "
            f"       CASE WHEN {profile_ok} THEN COALESCE(s.current_room, '') ELSE '' END "
            "FROM characters c "
            "LEFT JOIN character_state s ON s.character_name = c.name "
            "ORDER BY c.name ASC"
        ).fetchall()
    except Exception as e:
        logger.error("list_character_places DB error: %s", e, exc_info=True)
        return {}
    return {name: (location or "", room or "")
            for name, status, location, room in rows
            if _is_real_character(name) and not is_out_of_world(status)}


def get_character_place(character_name: str
                        ) -> Tuple[str, str, Optional[Dict[str, float]]]:
    """``(location_id, room, pos)`` of ONE character — one query.

    The single-character twin of :func:`list_character_places`, plus the
    metre point: the same answer as :func:`get_character_current_location`,
    :func:`get_character_current_room` and :func:`get_character_pos` asked
    one after the other, value for value (``smoke_room_occupancy_bulk.py``
    [4]) — without the two full profile loads the first two cost. Same rules
    as the bulk reader: the ``character_state`` row decides, a
    ``profile_json`` that is not a JSON object answers no place. No roster
    filter: like the per-character readers it answers for any name.

    A name without a ``characters`` row reads its point straight from
    ``character_state``, as :func:`get_character_pos` does. A DB error is
    logged at ERROR and answers "nowhere".
    """
    if not character_name:
        return "", "", None
    profile_ok = ("CASE WHEN COALESCE(c.profile_json, '') = '' THEN 1 "
                  "WHEN json_valid(c.profile_json, 2) "
                  "THEN json_type(c.profile_json) = 'object' ELSE 0 END")
    try:
        row = get_connection().execute(
            f"SELECT CASE WHEN {profile_ok} THEN COALESCE(s.current_location, '') ELSE '' END, "
            f"       CASE WHEN {profile_ok} THEN COALESCE(s.current_room, '') ELSE '' END, "
            "       s.pos_x, s.pos_z "
            "FROM characters c "
            "LEFT JOIN character_state s ON s.character_name = c.name "
            "WHERE c.name = ?", (character_name,)).fetchone()
    except Exception as e:
        logger.error("get_character_place DB error for %s: %s", character_name, e,
                     exc_info=True)
        return "", "", None
    if not row:
        return "", "", get_character_pos(character_name)
    location, room, x, z = row
    pos = {"x": float(x), "z": float(z)} if x is not None and z is not None else None
    return location or "", room or "", pos


def list_profile_orders(*, out_of_world: bool = False) -> List[str]:
    """The names whose profile carries a walk order (field ``order``, plan E3
    Task 9) — ONE query, for ``motion_orders.boot``; the roster gate of
    :func:`list_available_characters` applies as in :func:`list_active_journeys`.
    ``out_of_world=True`` answers the OTHER side of that gate: the real
    characters out of the world (dormant bodies) whose profile still carries one."""
    try:
        rows = get_connection().execute(
            "SELECT c.name, COALESCE(c.status, '') FROM characters c "
            f"WHERE json_extract({_PROFILE_JSON}, '$.order') IS NOT NULL "
            "ORDER BY c.name ASC").fetchall()
    except Exception as e:
        logger.error("list_profile_orders DB error: %s", e, exc_info=True)
        return []
    return [name for name, status in rows
            if _is_real_character(name) and is_out_of_world(status) == out_of_world]


def list_active_journeys() -> List[Dict[str, Any]]:
    """Who is on the road right now — ONE query for the whole cast.

    Answers "who has a ``journey`` or a ``movement_target``?" without loading
    a single full profile. The travel ticker asks this at least every 10 s, and
    the honest answer is almost always "nobody": a full
    ``get_character_profile`` per character (2 SELECTs + a template deepcopy
    + the soul files) for that is the most expensive idle loop in the app.

    The two fields live in DIFFERENT places, which is why this needs a join:
    ``journey`` is an ordinary ``profile_json`` key, ``movement_target`` is a
    ``character_state.meta`` key (see ``_STATE_META_KEYS``). Both are read
    with ``json_extract`` so SQLite does the parsing — each through
    :func:`json_or_null_sql`, so one unparsable row cannot fail the query for
    the whole cast.

    Each hit is ``{"name", "journey", "movement_target", "current_location"}``
    — enough for ``travel_engine.get_journey(name, profile=…)``, which reads
    exactly ``journey`` and ``movement_target``.

    The roster gate of :func:`list_available_characters` applies: a pooled,
    dormant or reserved name is not on the map and therefore does not travel.
    """
    try:
        rows = get_connection().execute(
            "SELECT c.name, "
            f"       json_extract({_PROFILE_JSON}, '$.journey'), "
            f"       COALESCE(json_extract({_STATE_META}, '$.movement_target'), "
            f"                json_extract({_PROFILE_JSON}, '$.movement_target')), "
            "       COALESCE(s.current_location, ''), "
            "       COALESCE(c.status, '') "
            "FROM characters c "
            "LEFT JOIN character_state s ON s.character_name = c.name "
            f"WHERE json_extract({_PROFILE_JSON}, '$.journey') IS NOT NULL "
            f"   OR COALESCE(json_extract({_STATE_META}, '$.movement_target'), '') <> '' "
            f"   OR COALESCE(json_extract({_PROFILE_JSON}, '$.movement_target'), '') <> '' "
            "ORDER BY c.name ASC"
        ).fetchall()
    except Exception as e:
        # Nobody moves while this fails — never a quiet debug line.
        logger.error("list_active_journeys DB error: %s", e, exc_info=True)
        return []
    out: List[Dict[str, Any]] = []
    for name, journey_raw, target_raw, current_location, status in rows:
        if not _is_real_character(name) or is_out_of_world(status):
            continue
        journey: Any = None
        if journey_raw:
            try:
                journey = json.loads(journey_raw)
            except Exception:
                swallowed(logger, "character.list_active_journeys: journey")
                journey = None
        out.append({
            "name": name,
            "journey": journey if isinstance(journey, dict) else None,
            "movement_target": (target_raw or "").strip(),
            "current_location": current_location or "",
        })
    return out


# --- Character Images ---

def get_character_images_dir(character_name: str) -> Path:
    """Returns the images directory for a character.

    Only materializes the subdir when the character's base dir already exists
    (= real character). A bare call on a read path must NOT create ghost dirs
    (see get_character_dir's create=False rationale); real writes always follow
    a create=True base-dir creation.
    """
    base = get_character_dir(character_name)
    images_dir = base / "images"
    if base.exists():
        images_dir.mkdir(parents=True, exist_ok=True)
    return images_dir


def get_character_outfits_dir(character_name: str) -> Path:
    """Returns the outfit-image directory for a character (see
    get_character_images_dir for the base-dir existence gate)."""
    base = get_character_dir(character_name)
    outfits_dir = base / "outfits"
    if base.exists():
        outfits_dir.mkdir(parents=True, exist_ok=True)
    return outfits_dir


# The character's 3D model lives in the per-outfit v2 store
# (app/core/model3d.py). MODEL_RIG_VALUES stays here because it is the shared
# rig vocabulary: `rig` (mixamo = the shared animation clips apply, generic =
# they do not) is validated on upload and reused by the legacy-store migration.
# The pre-per-outfit global store (characters/<name>/model/) was retired — its
# management functions had no callers and its serving fallback was migrated away
# (see migrate_legacy_model_store_once).
MODEL_RIG_VALUES = ("mixamo", "generic")


def get_character_images(character_name: str) -> List[str]:
    """Return gallery image filenames by scanning images/.

    Sort newest first by metadata created_at, falling back to mtime."""
    images_dir = get_character_images_dir(character_name)
    files = []
    for f in images_dir.iterdir():
        if f.is_file() and f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            # Read created_at from JSON (ISO lexical order is chronological).
            sort_key = None
            meta_path = images_dir / f"{f.stem}.json"
            if meta_path.exists():
                try:
                    m = json.loads(meta_path.read_text(encoding="utf-8"))
                    sort_key = m.get("created_at")
                except Exception:
                    pass
            if not sort_key:
                sort_key = datetime.fromtimestamp(
                    f.stat().st_mtime
                ).strftime("%Y-%m-%dT%H:%M:%S")
            files.append((sort_key, f))
    files.sort(key=lambda x: x[0], reverse=True)
    return [f.name for _, f in files]


def get_character_profile_image(character_name: str,
                                profile: Optional[Dict[str, Any]] = None) -> str:
    """Return the profile image filename.

    ``profile``: an already-loaded profile to read from (see
    ``get_character_current_location``).
    """
    if profile is None:
        profile = get_character_profile(character_name)
    return profile.get("profile_image", "")


def add_character_image(character_name: str, image_filename: str) -> bool:
    """Set the initial profile image if none exists.

    Gallery membership is managed by the filesystem: an image belongs to
    the gallery as soon as it is in images/. This only sets the initial image.
    """
    changed = False
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3).
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        if not profile.get("profile_image"):
            profile["profile_image"] = image_filename
            changed = save_character_profile(character_name, profile)
    if changed:
        from app.core import sync_topics
        sync_topics.changed_at(character_name, topics=("presence", "self"))
    return True


def set_character_profile_image(character_name: str, image_filename: str) -> bool:
    """Set the profile image."""
    from app.core.keyed_lock import keyed_lock
    images_dir = get_character_images_dir(character_name)
    if (images_dir / image_filename).exists():
        # Read AND write under the per-character profile lock (DATA-3).
        with keyed_lock("character_profile", character_name):
            profile = get_character_profile(character_name)
            profile["profile_image"] = image_filename
            stored = save_character_profile(character_name, profile)
        from app.core import sync_topics
        if stored:
            sync_topics.changed_at(character_name, topics=("presence", "self"))
        return True
    return False


def _get_image_meta_path(character_name: str, image_filename: str) -> Path:
    """Return an image metadata path (same name as image, with .json suffix)."""
    stem = Path(image_filename).stem
    return get_character_images_dir(character_name) / f"{stem}.json"


def _load_single_image_meta(character_name: str, image_filename: str) -> Dict[str, Any]:
    """Load metadata for one image."""
    meta_path = _get_image_meta_path(character_name, image_filename)
    if meta_path.exists():
        try:
            return json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_single_image_meta(character_name: str, image_filename: str, meta: Dict[str, Any]):
    """Save metadata for one image."""
    meta_path = _get_image_meta_path(character_name, image_filename)
    meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


#: Meta keys an animation writes onto its IMAGE (video skill + animate
#: routes) — scrubbed together when the video is deleted.
ANIMATE_META_KEYS = ("animate_prompt", "animate_created_at", "animate_duration_s",
                     "animate_backend", "animate_routing", "animate_fallback_from")


def remove_image_animation(character_name: str, image_filename: str) -> Optional[str]:
    """Deletes an image's animation (video) and scrubs its animate metadata.

    Returns the name of the deleted mp4 file, or None when there was no
    animation (the route maps None to 404)."""
    images_dir = get_character_images_dir(character_name)
    stem = Path(image_filename).stem
    video_path = images_dir / f"{stem}.mp4"

    if not video_path.exists():
        return None

    video_path.unlink()
    from app.core.video_webm import remove_companion
    remove_companion(video_path)
    logger.info("Animation deleted: %s", video_path.name)

    # Scrub the animation's meta — incl. its video routing, so a deleted
    # video leaves no backend or fallback mark behind on the image.
    meta = _load_single_image_meta(character_name, image_filename)
    changed = False
    for key in ANIMATE_META_KEYS:
        if key in meta:
            del meta[key]
            changed = True
    if changed:
        _save_single_image_meta(character_name, image_filename, meta)

    return f"{stem}.mp4"


def _load_all_image_meta(character_name: str) -> Dict[str, Dict[str, Any]]:
    """Load all image metadata as {filename: meta}."""
    images_dir = get_character_images_dir(character_name)
    result = {}
    for meta_file in images_dir.glob("*.json"):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            fn = meta.get("image_filename", meta_file.stem + ".png")
            result[fn] = meta
        except Exception:
            continue
    return result


def add_character_image_comment(character_name: str, image_filename: str, comment: str) -> None:
    """Save an image comment in the separate metadata file."""
    meta = _load_single_image_meta(character_name, image_filename)
    meta["image_filename"] = image_filename
    meta["comment"] = comment
    _save_single_image_meta(character_name, image_filename, meta)


def get_character_image_comments(character_name: str) -> Dict[str, str]:
    """Return all image comments as {filename: comment}."""
    all_meta = _load_all_image_meta(character_name)
    return {fn: m.get("comment", "") for fn, m in all_meta.items() if m.get("comment")}


def add_character_image_prompt(character_name: str, image_filename: str, prompt: str) -> None:
    """Save the generation prompt in the separate metadata file."""
    meta = _load_single_image_meta(character_name, image_filename)
    meta["image_filename"] = image_filename
    meta["prompt"] = prompt
    _save_single_image_meta(character_name, image_filename, meta)


def get_character_image_prompts(character_name: str) -> Dict[str, str]:
    """Return saved image prompts as {filename: prompt}."""
    all_meta = _load_all_image_meta(character_name)
    return {fn: m.get("prompt", "") for fn, m in all_meta.items() if m.get("prompt")}


def add_character_image_metadata(character_name: str, image_filename: str, metadata: Dict[str, Any]
) -> None:
    """Save image generation metadata (backend, model, duration, etc.)."""
    meta = _load_single_image_meta(character_name, image_filename)
    meta["image_filename"] = image_filename
    meta.update(metadata)
    # Set created_at if absent, falling back to file mtime.
    if not meta.get("created_at"):
        img_path = get_character_images_dir(character_name) / image_filename
        try:
            mtime = img_path.stat().st_mtime
            meta["created_at"] = datetime.fromtimestamp(mtime).strftime("%Y-%m-%dT%H:%M:%S")
        except Exception:
            meta["created_at"] = utc_now_iso()
    _save_single_image_meta(character_name, image_filename, meta)


def get_character_image_metadata(character_name: str) -> Dict[str, Any]:
    """Return all image metadata as {filename: {backend, workflow, ...}}."""
    from app.models.world import get_location_name as _get_loc_name
    all_meta = _load_all_image_meta(character_name)
    result = {}
    meta_keys = {
        "backend", "backend_type", "workflow", "duration_s",
        "created_at", "model", "loras", "seed", "image_analysis", "location",
        "animate_prompt", "prompt", "character_names", "room_id",
        "reference_images", "negative_prompt",
        # Adapter pipeline (re-creation dialog column 3 + rebuild button)
        "canonical", "canonical_source", "target_model",
        "template_prompt", "prompt_method",
        # Items (props) passed in at generation time — regenerate uses them
        "items_used",
        # Origin: who created the image when it lies in a foreign gallery
        # (e.g. an NPC sends a photo to the avatar -> from_character=NPC)
        "from_character",
        # Generation parameters for the image info panel
        "guidance_scale", "num_inference_steps",
        # Regeneration timestamp: the frontend uses it as a cache-bust key
        # (?v=...) so a regenerated image shows without a browser refresh.
        "regenerated_at",
        # Post-processing: edited externally (written back by the PP service).
        # The UI shows "edited externally".
        "postprocessed", "postprocessed_at",
        # Image routing (plan-image-routing.md): the occasion/position a render
        # came from, the intended backend spec of a fallback render, and — for
        # a re-render — the image it replaces.
        "routing", "fallback_from", "passed_over", "source_file",
        # Video routing of the image's animation — own keys, so the IMAGE's
        # routing fields above are never overwritten by its video.
        "animate_backend", "animate_routing", "animate_fallback_from",
    }
    images_dir = get_character_images_dir(character_name)
    for fn, m in all_meta.items():
        entry = {k: m[k] for k in meta_keys if k in m}
        # Fallback: extract timestamp from filename (e.g. Kira_1771187718_xxx.png)
        if "created_at" not in entry:
            import re
            from datetime import datetime
            ts_match = re.search(r'_(\d{10})(?:_|\.)', fn)
            if ts_match:
                try:
                    ts = int(ts_match.group(1))
                    entry["created_at"] = datetime.fromtimestamp(ts).strftime("%Y-%m-%dT%H:%M:%S")
                except (ValueError, OSError):
                    pass
        # Resolve the location id to its name
        if "location" in entry and entry["location"]:
            loc_name = _get_loc_name(entry["location"])
            entry["location_name"] = loc_name if loc_name else entry["location"]
        if entry:
            result[fn] = entry
    return result


def get_single_image_meta(character_name: str, image_filename: str) -> Dict[str, Any]:
    """Return the complete metadata of one image."""
    return _load_single_image_meta(character_name, image_filename)



# --- Character Skill Config ---

def get_character_skills_dir(character_name: str) -> Path:
    """Returns the skills directory for a character (see
    get_character_images_dir for the base-dir existence gate)."""
    base = get_character_dir(character_name)
    skills_dir = base / "skills"
    if base.exists():
        skills_dir.mkdir(parents=True, exist_ok=True)
    return skills_dir


def get_character_skill_config(character_name: str, skill_name: str) -> Dict[str, Any]:
    """Load per-character skill configuration (``{}`` for an absent or
    unparsable file). Side-effect free: a read never creates the
    ``skills/`` directory."""
    config_path = _skill_config_path(character_name, skill_name)

    if config_path.exists():
        try:
            return json.loads(config_path.read_text())
        except:
            swallowed(logger, "character.get_character_skill_config")

    return {}


def save_character_skill_config(character_name: str, skill_name: str, config: Dict[str, Any]):
    """Save per-character skill configuration.

    Only existing characters may own skill configuration. Treat an unknown or
    partial LLM-generated name as a bug: discard the write instead of creating
    a ghost directory."""
    if character_name.lower() in _RESERVED_NAMES:
        logger.warning("save_character_skill_config: reservierter Name '%s' uebersprungen",
                       character_name)
        return
    _exists = False
    try:
        _exists = _character_row_exists(get_connection(), character_name)
    except Exception:
        pass
    if not _exists:
        try:
            _exists = (get_user_characters_dir() / character_name).is_dir()
        except Exception:
            pass
    if not _exists:
        logger.warning("save_character_skill_config: Character '%s' existiert nicht — "
                       "kein Skill-Config-Save", character_name)
        return
    # Every writer of a skill config file serializes on this key (RLock:
    # callers that already hold it — the skill routes, world-dev set_skill —
    # nest freely).
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("skill_config", character_name):
        skills_dir = get_character_skills_dir(character_name)
        config_path = skills_dir / f"{skill_name}.json"
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2))


def _skill_config_path(character_name: str, skill_name: str) -> Path:
    """The path of one skill config file — no directory is created."""
    return get_character_dir(character_name) / "skills" / f"{skill_name}.json"


def character_skills_dir_exists(character_name: str) -> bool:
    """Whether the character's ``skills/`` directory exists (side-effect free)."""
    return (get_character_dir(character_name) / "skills").is_dir()


def read_character_skill_config_text(character_name: str, skill_name: str) -> Optional[str]:
    """The RAW text of a character's skill config file; None = no file.

    Side-effect free, like :func:`get_character_skill_config`, which
    however answers ``{}`` for an absent AND an unparsable file. Read as bytes and decoded as UTF-8, so the
    text is exact (no newline translation); a file that is no UTF-8 raises
    ``UnicodeDecodeError``, any other read error propagates — never read as
    "absent"."""
    try:
        data = _skill_config_path(character_name, skill_name).read_bytes()
    except FileNotFoundError:
        return None
    return data.decode("utf-8")


def write_character_skill_config_text(character_name: str, skill_name: str,
                                      text: str) -> bool:
    """Write TEXT verbatim as the character's skill config file (atomic:
    temp file + rename in the same directory). Only for an existing character
    directory; the ``skills/`` directory is created when missing. Callers
    hold ``keyed_lock("skill_config", name)``. Returns True when written."""
    import os
    import tempfile
    base = get_character_dir(character_name)
    if not base.is_dir():
        logger.warning("write_character_skill_config_text: no directory for '%s'",
                       character_name)
        return False
    skills_dir = base / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(skills_dir), prefix=f".{skill_name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(text.encode("utf-8"))
        os.replace(tmp, skills_dir / f"{skill_name}.json")
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True


def remove_character_skill_config(character_name: str, skill_name: str,
                                  drop_empty_dir: bool = False) -> bool:
    """Remove the character's ``skills/<skill>.json`` when present; with
    DROP_EMPTY_DIR also the ``skills/`` directory when it is empty
    afterwards. Callers hold ``keyed_lock("skill_config", name)``. True
    when the file is gone afterwards."""
    path = _skill_config_path(character_name, skill_name)
    path.unlink(missing_ok=True)
    if drop_empty_dir:
        skills_dir = path.parent
        try:
            if skills_dir.is_dir() and not any(skills_dir.iterdir()):
                skills_dir.rmdir()
        except OSError as e:
            logger.warning("remove_character_skill_config: %s kept: %s", skills_dir, e)
    return not path.exists()


# --- Per-Character Scheduler Storage ---

def get_character_scheduler_dir(character_name: str) -> Path:
    """Returns the scheduler directory for a character (see
    get_character_images_dir for the base-dir existence gate)."""
    base = get_character_dir(character_name)
    scheduler_dir = base / "scheduler"
    if base.exists():
        scheduler_dir.mkdir(parents=True, exist_ok=True)
    return scheduler_dir


def get_character_scheduler_jobs(character_name: str) -> List[Dict[str, Any]]:
    """Load scheduler jobs for a character from the DB."""
    try:
        conn = get_connection()
        rows = conn.execute(
            "SELECT id, action, trigger, source, meta, created_at FROM scheduler_jobs "
            "WHERE character_name=? ORDER BY created_at ASC",
            (character_name,),
        ).fetchall()
        jobs = []
        for r in rows:
            meta = {}
            try:
                meta = json.loads(r[4] or "{}")
            except Exception:
                pass
            job = meta if "id" in meta else {
                "id": r[0],
                "character": character_name,
                "source": r[3] or "",
                "created_at": r[5] or "",
            }
            try:
                job["action"] = json.loads(r[1]) if r[1] else {}
            except Exception:
                job["action"] = {"type": r[1] or ""}
            try:
                job["trigger"] = json.loads(r[2]) if r[2] else {}
            except Exception:
                job["trigger"] = {}
            jobs.append(job)
        return jobs
    except Exception as e:
        get_logger("character").warning("get_character_scheduler_jobs DB-Fehler fuer %s: %s", character_name, e)
    # Fallback: JSON file
    scheduler_dir = get_character_scheduler_dir(character_name)
    jobs_path = scheduler_dir / "jobs.json"
    if jobs_path.exists():
        try:
            data = json.loads(jobs_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data.get("jobs", [])
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def save_character_scheduler_jobs(character_name: str, jobs: List[Dict[str, Any]]):
    """Upsert scheduler jobs for a character into the DB."""
    now = utc_now_iso()
    try:
        with transaction() as conn:
            existing_ids = set(_read_scheduler_job_ids(conn, character_name))
            new_ids = {j.get("id") for j in jobs if j.get("id")}

            for jid in existing_ids - new_ids:
                conn.execute("DELETE FROM scheduler_jobs WHERE id=?", (jid,))

            for job in jobs:
                jid = job.get("id")
                if not jid:
                    continue
                action = job.get("action", {})
                trigger = job.get("trigger", {})
                conn.execute("""
                    INSERT INTO scheduler_jobs
                        (id, character_name, action, trigger, source, meta, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        character_name=excluded.character_name,
                        action=excluded.action,
                        trigger=excluded.trigger,
                        source=excluded.source,
                        meta=excluded.meta
                """, (
                    jid,
                    character_name,
                    json.dumps(action, ensure_ascii=False) if isinstance(action, dict) else str(action),
                    json.dumps(trigger, ensure_ascii=False) if isinstance(trigger, dict) else str(trigger),
                    job.get("source", ""),
                    json.dumps(job, ensure_ascii=False),
                    job.get("created_at", now),
                ))
    except Exception as e:
        get_logger("character").error("save_character_scheduler_jobs DB-Fehler fuer %s: %s", character_name, e)


def get_character_scheduler_logs(character_name: str) -> List[Dict[str, Any]]:
    """Load scheduler logs for a character from the DB."""
    try:
        conn = get_connection()
        # All job ids of this character
        job_ids = _read_scheduler_job_ids(conn, character_name)
        if not job_ids:
            return []
        placeholders = ",".join("?" * len(job_ids))
        rows = conn.execute(
            f"SELECT job_id, ts, game_ts, status, manual, result FROM scheduler_logs "
            f"WHERE job_id IN ({placeholders}) ORDER BY ts DESC LIMIT 500",
            job_ids,
        ).fetchall()
        # ``timestamp`` is the SYSTEM stamp the rows are ordered by,
        # ``game_ts`` the canonical WORLD stamp the run happened at (empty for
        # rows written before the column existed).
        return [{"job_id": r[0], "timestamp": r[1], "game_ts": r[2] or "",
                 "status": r[3], "manual": bool(r[4]), "result": r[5] or ""}
                for r in rows]
    except Exception as e:
        get_logger("character").warning("get_character_scheduler_logs DB-Fehler fuer %s: %s", character_name, e)
    # Fallback: JSON file
    scheduler_dir = get_character_scheduler_dir(character_name)
    logs_path = scheduler_dir / "job_logs.json"
    if logs_path.exists():
        try:
            return json.loads(logs_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []


def save_character_scheduler_logs(character_name: str, logs: List[Dict[str, Any]]):
    """Save scheduler logs for a character to the DB."""
    try:
        with transaction() as conn:
            for log_entry in logs:
                job_id = log_entry.get("job_id", "")
                if not job_id:
                    continue
                _result = log_entry.get("result", "")
                # Serialize dictionaries/lists; SQLite accepts str/int/float/bytes/None.
                # binden. Manche Jobs liefern strukturierte Ergebnisse.
                if isinstance(_result, (dict, list)):
                    try:
                        _result = json.dumps(_result, ensure_ascii=False)
                    except Exception:
                        _result = str(_result)
                elif _result is None:
                    _result = ""
                conn.execute(
                    "INSERT INTO scheduler_logs "
                    "(job_id, ts, game_ts, status, manual, result) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        job_id,
                        log_entry.get("timestamp", utc_now_iso()),
                        log_entry.get("game_ts", "") or "",
                        log_entry.get("status", ""),
                        1 if log_entry.get("manual") else 0,
                        _result,
                    )
                )
    except Exception as e:
        get_logger("character").error("save_character_scheduler_logs DB-Fehler fuer %s: %s", character_name, e)


def _normalize_schedule_slots(raw_slots: Any) -> List[Dict[str, Any]]:
    """Normalize slots to {hour, location, role, sleep} without data migration.

    Discard the old activity field; __sleep__ in activity or location becomes
    sleep: True. Drop hours with __llm_choice__ locations: empty hours now
    implicitly let the AI choose."""
    out: List[Dict[str, Any]] = []
    if not isinstance(raw_slots, list):
        return out
    for s in raw_slots:
        if not isinstance(s, dict):
            continue
        try:
            hour = int(s.get("hour"))
        except (TypeError, ValueError):
            continue
        if hour < 0 or hour > 23:
            continue
        # Detect sleep through the explicit flag or the legacy sentinel.
        legacy_loc = (s.get("location") or "").strip()
        legacy_act = (s.get("activity") or "").strip()
        is_sleep = bool(s.get("sleep")) or legacy_loc == "__sleep__" or legacy_act == "__sleep__"
        if is_sleep:
            out.append({"hour": hour, "sleep": True, "location": "", "role": ""})
            continue
        # Drop the legacy location-independent sentinel; empty means AI choice.
        if legacy_loc == "__llm_choice__":
            continue
        location = legacy_loc
        role = (s.get("role") or "").strip()
        if not location and not role:
            continue
        out.append({"hour": hour, "location": location, "role": role, "sleep": False})
    return out


def get_character_daily_schedule(character_name: str, *, strict: bool = False) -> Dict[str, Any]:
    """Load a character's daily schedule from the DB."""
    schedule: Dict[str, Any] = {"enabled": False, "slots": []}
    try:
        conn = get_connection()
        row = conn.execute(
            "SELECT enabled, slots, meta FROM daily_schedules WHERE character_name=?",
            (character_name,),
        ).fetchone()
        if row:
            meta = {}
            try:
                meta = json.loads(row[2] or "{}")
                if strict and not isinstance(meta, dict):
                    raise ValueError(f"Schedule metadata is not an object: {character_name}")
            except Exception:
                if strict:
                    raise
                swallowed(logger, "character.get_character_daily_schedule: json file")
            schedule = meta if isinstance(meta, dict) and "slots" in meta else {"character": character_name}
            schedule["enabled"] = bool(row[0])
            try:
                schedule["slots"] = json.loads(row[1] or "[]")
                if strict and not isinstance(schedule["slots"], list):
                    raise ValueError(f"Schedule slots are not a list: {character_name}")
            except Exception:
                if strict:
                    raise
                swallowed(logger, "character.get_character_daily_schedule: slots")
                schedule["slots"] = []
    except Exception as e:
        if strict:
            raise
        get_logger("character").warning("get_character_daily_schedule DB-Fehler fuer %s: %s", character_name, e)
        # Fallback: JSON file predating the DB migration.
        path = get_character_scheduler_dir(character_name) / "daily_schedule.json"
        if path.exists():
            try:
                schedule = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                swallowed(logger, "character.get_character_daily_schedule: json file")
    schedule["slots"] = _normalize_schedule_slots(schedule.get("slots"))
    schedule.setdefault("enabled", False)
    return schedule


def save_character_daily_schedule(character_name: str,
                                  schedule: Dict[str, Any]) -> bool:
    """Store one character's daily schedule. False = refused, nothing written.

    THE ``activity_home_enabled`` FEATURE GATE LIVES HERE, not in the route
    (spec-npc-heimat-zeitfenster § E2). A temporary NPC gets its timing from
    its slot's window and its whereabouts from its home area; a per-character
    daily schedule is a second, contradicting source of both. Gating the ONE
    write function closes every surface at once — the POST route, the DELETE
    asymmetry, and the ``schedule:`` rule condition that reads these rows
    (``activity_engine``) — instead of one guard per caller.

    Fail-open, like every other feature gate: an unreadable template or config
    leaves the schedule writable, because the alternative is a character whose
    daily plan silently stops being saved.
    """
    try:
        from app.models.character_template import is_feature_enabled
        allowed = is_feature_enabled(character_name, "activity_home_enabled")
    except Exception as e:  # noqa: BLE001
        get_logger("character").debug(
            "activity_home_enabled check failed for %s: %s — writing anyway",
            character_name, e)
        allowed = True
    if not allowed:
        get_logger("character").info(
            "daily schedule for '%s' refused — its template switches "
            "'activity_home_enabled' off", character_name)
        return False
    now = utc_now_iso()
    schedule["last_updated"] = now
    try:
        with transaction() as conn:
            conn.execute("""
                INSERT INTO daily_schedules (character_name, enabled, slots, meta)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(character_name) DO UPDATE SET
                    enabled=excluded.enabled,
                    slots=excluded.slots,
                    meta=excluded.meta
            """, (
                character_name,
                1 if schedule.get("enabled") else 0,
                json.dumps(schedule.get("slots", []), ensure_ascii=False),
                json.dumps(schedule, ensure_ascii=False),
            ))
    except Exception as e:
        get_logger("character").error(
            "save_character_daily_schedule DB error for %s: %s",
            character_name, e)
        return False
    return True


OFFMAP_SLEEP_SENTINEL = "__offmap__"


def enter_offmap_sleep(character_name: str) -> bool:
    """The character vanishes from the map (off-map sleeping quarters).

    Stores the current location/room as ``_offmap_return_location`` /
    ``_offmap_return_room`` in the profile, so waking up via
    :func:`wake_from_offmap` restores the previous whereabouts. Sets the
    current location/room to "" and clears the metre position — the character
    is no longer on the map (it lands in the "no location" tray) and the
    pathfinder has nothing left to route.

    Out in the open (a metre point, no location) there is no place to come
    back to, so the return goes to the home, else to a free bed
    (``belonging.find_free_bed``) — an empty marker would leave the character
    off the map for good, because waking needs a location.

    Returns True when something changed.
    """
    from app.core.keyed_lock import keyed_lock
    # Picked BEFORE the lock: the bed search composes scenes and reads other
    # characters, the span below is a leaf.
    fallback = ("", "")
    if not (get_character_current_location(character_name) or "").strip():
        fallback = _offmap_fallback_return(character_name)
    # Read AND write under the per-character profile lock (DATA-3): the save
    # writes the whole profile_json blob. Leaf span — nothing inside it takes
    # another lock; the position write and the state event follow outside.
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        current_loc = (profile.get("current_location") or "").strip()
        current_room = (profile.get("current_room") or "").strip()
        if not current_loc and not current_room and get_character_pos(character_name) is None:
            # Already off-map (or never assigned) — nothing to store.
            return False
        if not current_loc:
            current_loc, current_room = fallback
        profile["_offmap_return_location"] = current_loc
        profile["_offmap_return_room"] = current_room
        profile["current_location"] = ""
        profile["current_room"] = ""
        stored = save_character_profile(character_name, profile)
    # Seamless world (§ A1.4): the worldmap reads "no location + a metre
    # point" as WILDERNESS. Leaving the old point behind would therefore put
    # the sleeper in the open field instead of off the map — so the point goes
    # with the location. Direct state write like _clear_location_and_room,
    # because this path deliberately bypasses the location setter.
    _write_character_pos(character_name, None, None)
    # AV3D-3: this path intentionally bypasses save_character_current_location
    # — publish the disappearance explicitly (empty to_id = off the map).
    try:
        from app.core.state_events import publish as _publish_state
        _publish_state("location_changed", character_name,
                       from_id=current_loc, to_id="", room_id="")
    except Exception:
        pass
    from app.core import sync_topics
    if stored:
        sync_topics.moved(character_name, current_loc, "")
    get_logger("character").info(
        "Offmap sleep: %s -> gone from the map (return: %s/%s)",
        character_name, current_loc or "-", current_room or "-")
    return True


def _offmap_fallback_return(character_name: str) -> Tuple[str, str]:
    """Where a character leaving the map from the open comes back: its home
    (with its home room, else the arrival room), else a free bed."""
    try:
        from app.models.world import get_arrival_room_id, get_location
        cfg = get_character_config(character_name) or {}
        home = (cfg.get("home_location") or "").strip()
        loc = get_location(home) if home and home != OFFMAP_SLEEP_SENTINEL else None
        if loc:
            return loc["id"], ((cfg.get("home_room") or "").strip()
                               or get_arrival_room_id(loc))
        from app.core.belonging import find_free_bed
        return find_free_bed(character_name) or ("", "")
    except Exception as e:
        get_logger("character").warning(
            "Offmap return for %s could not be picked: %s", character_name, e)
        return "", ""


def wake_from_offmap(character_name: str) -> bool:
    """Restores the whereabouts stored before the off-map sleep.

    Only acts when the character IS off the map right now (empty
    ``current_location``) AND ``_offmap_return_location`` is set in the
    profile. Idempotent — a later call without the return marker is a no-op.

    A character that stands nowhere by status (pooled, dormant) is never
    brought back here — its presence belongs to the pool or the linked swap.

    Returns True when the character was brought back.
    """
    if is_out_of_world(get_character_status(character_name)):
        return False
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3), same leaf
    # span as ``enter_offmap_sleep``: the location lookup, the position write
    # and the state event all come after the save, outside the lock.
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        if (profile.get("current_location") or "").strip():
            # Standing somewhere already — nothing to do.
            return False
        return_loc = (profile.get("_offmap_return_location") or "").strip()
        if not return_loc:
            return False
        return_room = (profile.get("_offmap_return_room") or "").strip()
        profile["current_location"] = return_loc
        if return_room:
            profile["current_room"] = return_room
        profile.pop("_offmap_return_location", None)
        profile.pop("_offmap_return_room", None)
        # Reset the pose on waking — otherwise the expression image keeps
        # showing the sleep/old pose (wake writes the profile directly, i.e.
        # without the pose reset of save_character_current_location).
        profile["pose_key"] = ""
        profile["pose_flavor"] = ""
        stored = save_character_profile(character_name, profile)
    # Seamless world: enter_offmap_sleep cleared the metre point, so waking has
    # to put one back — a character with a location but no point has no place
    # on the map. Replicated here instead of routing through
    # save_character_current_location, in the style of the rest of this
    # function: it writes the profile directly (pose reset, return markers) and
    # must NOT fire the setter's location-change machinery (compliance, party
    # drag, history, journey abort) for what is only a return from sleep.
    _place_on_return(character_name, return_loc, return_room)
    # AV3D-3: bypass path — publish the reappearance explicitly.
    try:
        from app.core.state_events import publish as _publish_state
        _publish_state("location_changed", character_name,
                       from_id="", to_id=return_loc,
                       room_id=return_room or "")
    except Exception:
        pass
    from app.core import sync_topics
    if stored:
        sync_topics.moved(character_name, "", return_loc)
    get_logger("character").info(
        "Offmap-Wake: %s -> zurueck nach %s/%s",
        character_name, return_loc, return_room or "-")
    return True


def _place_on_return(character_name: str, location_id: str, room_id: str) -> None:
    """The metre point of a character put back on the map by a direct profile
    write (waking from the off-map sleep, appearing on takeover): the centre
    of ``location_id`` — an unplaced location has none, both columns go NULL —
    and then, with a room, the free standing point IN that room. The centre
    alone lies in whichever room the plan puts there (a bathroom upstairs),
    not in the room the character returns to."""
    from app.models.world import get_location_by_id
    loc = get_location_by_id(location_id) or {}
    x, z = loc.get("pos_x"), loc.get("pos_z")
    _write_character_pos(character_name,
                         float(x) if x is not None else None,
                         float(z) if z is not None else None)
    if room_id and x is not None and z is not None:
        try:
            from app.core.room_stand import stand_up
            stand_up(character_name)
        except Exception as e:
            logger.debug("return stand point failed for %s: %s", character_name, e)


def appear_in_world(character_name: str) -> bool:
    """Bring an off-map character back into the world on avatar takeover.

    Try the last location via :func:`wake_from_offmap`, then the configured
    home_location, then the first world location. A character already placed
    is left alone, and so is one out of the world by status (pooled, dormant).
    Return True when the character was placed.
    """
    if is_out_of_world(get_character_status(character_name)):
        return False
    if wake_from_offmap(character_name):
        return True
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3). The whole
    # decision runs inside it, because the fallback chain reads the profile's
    # own home location: the world lookups are cached reads and take no lock
    # of their own, and ``wake_from_offmap`` (which takes this very lock) has
    # already returned above.
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        if (profile.get("current_location") or "").strip():
            return False  # Already placed.
        target = None
        try:
            from app.models.world import get_location, get_arrival_room_id, list_locations
            cfg = get_character_config(character_name) or {}
            home = (cfg.get("home_location") or "").strip()
            if home and home != OFFMAP_SLEEP_SENTINEL:
                target = get_location(home)
            if target is None:
                locs = list_locations()
                target = locs[0] if locs else None
            if not target:
                return False
            loc_id = target.get("id") or ""
            if not loc_id:
                return False
            room_id = get_arrival_room_id(target)
        except Exception as e:
            get_logger("character").error("appear_in_world fuer %s fehlgeschlagen: %s", character_name, e)
            return False
        profile["current_location"] = loc_id
        if room_id:
            profile["current_room"] = room_id
        profile.pop("_offmap_return_location", None)
        profile.pop("_offmap_return_room", None)
        stored = save_character_profile(character_name, profile)
    if stored:
        _place_on_return(character_name, loc_id, room_id or "")
    # AV3D-3: bypass path — publish the placement explicitly.
    try:
        from app.core.state_events import publish as _publish_state
        _publish_state("location_changed", character_name,
                       from_id="", to_id=loc_id, room_id=room_id or "")
    except Exception:
        pass
    from app.core import sync_topics
    if stored:
        sync_topics.moved(character_name, "", loc_id)
    get_logger("character").info(
        "Appear-in-world: %s -> %s/%s", character_name, loc_id, room_id or "-")
    return True


def is_character_sleeping(character_name: str,
                          profile: Optional[Dict[str, Any]] = None) -> bool:
    """Whether the character is actually sleeping.

    Step 6 (May 2026): read is_sleeping from character_state. For old saves with
    an unmigrated flag, current_activity == "sleeping" also counts.

    ``profile`` is an already-loaded profile (see get_character_current_location)."""
    try:
        if profile is None:
            profile = get_character_profile(character_name) or {}
        return bool(profile.get("is_sleeping"))
    except Exception:
        swallowed(logger, "character.is_character_sleeping")
        return False


def read_effect_profile(conn, character_name: str) -> dict:
    """Read runtime effect inputs on the caller's connection, without I/O helpers.

    Caller holds the profile lock before acquiring DB write authority. Soul,
    config and catalog consumers are deliberately not part of this bounded read.
    """
    row = conn.execute("SELECT profile_json,template FROM characters WHERE name=?",
                       (character_name,)).fetchone()
    if row is None:
        raise ValueError("participant_unavailable")
    profile = json.loads(row[0] or "{}")
    profile.update(character_name=character_name, template=row[1] or profile.get("template", ""))
    state = conn.execute("SELECT * FROM character_state WHERE character_name=?",
                         (character_name,)).fetchone()
    if state is None:
        raise ValueError("participant_state_missing")
    profile.update({key: state[key] for key in _STATE_COLS})
    profile.update({name: read_cast(state[name]) for name, _, read_cast, _ in _STATE_TYPED_COLS})
    profile.update(json.loads(state["meta"] or "{}"))
    return profile


def remove_state_meta_key(character_name: str, key: str) -> bool:
    """Remove one runtime key (``_STATE_META_KEYS``) from the character's
    ``character_state.meta`` — the only way to take such a key away again:
    ``save_character_profile`` merges the meta and never drops a key the
    profile leaves out. The caller holds ``keyed_lock("character_profile",
    name)``. True when stored (or there was nothing to remove), False on a
    DB error."""
    if key not in _STATE_META_KEYS:
        raise ValueError(f"{key!r} is not a character_state meta key")
    try:
        with transaction() as conn:
            row = conn.execute("SELECT meta FROM character_state WHERE character_name=?",
                               (character_name,)).fetchone()
            meta = json.loads((row[0] if row else None) or "{}")
            if key in meta:
                meta.pop(key)
                conn.execute("UPDATE character_state SET meta=? WHERE character_name=?",
                             (json.dumps(meta, ensure_ascii=False), character_name))
    except Exception as e:
        logger.error("remove_state_meta_key DB error for %s: %s", character_name, e,
                     exc_info=True)
        return False
    finally:
        read_scope.clear()
    return True


def write_effect_profile(conn, character_name: str, profile: dict, *, runtime: dict | None = None) -> None:
    """Bounded same-connection write; never commits or publishes.

    Only effects and explicitly supplied owned-runtime keys are changed. A raw
    position writer or unrelated profile key is never overwritten by a snapshot.
    """
    row = conn.execute("SELECT meta FROM character_state WHERE character_name=?",
                       (character_name,)).fetchone()
    if row is None:
        raise ValueError("participant_state_missing")
    meta = json.loads(row[0] or "{}")
    for key in ("status_effects", "active_conditions"):
        if key in profile:
            meta[key] = profile[key]
    patch = dict(runtime or {})
    for key in ("state_flag_since",):
        if key in patch:
            meta[key] = patch.pop(key)
    columns = {"meta": json.dumps(meta, ensure_ascii=False),
               "current_feeling": profile.get("current_feeling", "")}
    for key in ("pose_key", "pose_flavor", "current_activity", "is_sleeping", "pos_x", "pos_z", "pos_session", "pos_seq"):
        if key in patch:
            columns[key] = patch.pop(key)
    if "pos_x" in columns:
        # A server-placed point has no reported facing (``_write_character_pos``).
        columns["pos_yaw"] = None
    conn.execute("UPDATE character_state SET " + ",".join(key + "=?" for key in columns) +
                 " WHERE character_name=?", (*columns.values(), character_name))
    if patch:
        # Owned place/pair fields live in profile_json, not a second state store.
        row = conn.execute("SELECT profile_json FROM characters WHERE name=?", (character_name,)).fetchone()
        body = json.loads(row[0] or "{}")
        for key, value in patch.items():
            if key not in ("place", "interaction"):
                raise ValueError("unsupported_owned_runtime_patch")
            if value is None:
                body.pop(key, None)
            else:
                body[key] = value
        conn.execute("UPDATE characters SET profile_json=?,updated_at=? WHERE name=?",
                     (json.dumps(body, ensure_ascii=False), utc_now_iso(), character_name))
        from app.core import variant_gate
        variant_gate.finish(variant_gate.settle_row(conn, character_name))


def adjust_status_effects(character_name: str, deltas: Dict[str, int],
                          source: str = "") -> Dict[str, Any]:
    """Apply integer deltas to existing status_effects, clamped to 0-100.

    Unknown keys are ignored; the character template defines the stats.
    Return the applied changes as ``{stat: {"old": x, "new": y}}`` and
    record their state history after a successful profile save.
    """
    if not deltas:
        return {}
    from app.core.keyed_lock import keyed_lock
    changes: Dict[str, Any] = {}
    # Read AND write under the per-character profile lock (DATA-3): a
    # read-modify-write of ``status_effects`` whose save rewrites the whole
    # profile_json blob. Leaf block — nothing inside takes the lock again;
    # the history write below runs outside it.
    with keyed_lock("character_profile", character_name):
        try:
            profile = get_character_profile(character_name) or {}
        except Exception:
            return {}
        status = profile.get("status_effects", {}) or {}
        if source == "activity":
            from app.core.stat_effects import declared_action_stats
            excluded = declared_action_stats(character_name)
            deltas = {key: delta for key, delta in deltas.items() if key not in excluded}
        if not status:
            return {}
        for key, delta in deltas.items():
            if key not in status:
                continue
            try:
                d = int(delta)
            except (ValueError, TypeError):
                continue
            if d == 0:
                continue
            try:
                old = int(status[key])
            except (ValueError, TypeError):
                continue
            new = max(0, min(100, old + d))
            if new != old:
                status[key] = new
                changes[key] = {"old": old, "new": new}
        if changes:
            profile["status_effects"] = status
            stored = save_character_profile(character_name, profile)
    if changes and stored:
        from app.core import sync_topics
        sync_topics.changed_at(character_name, topics=("presence", "self"))
        try:
            record_state_change(character_name, "effects", source or "chat",
                                metadata={"changes": changes, "source": source})
        except Exception:
            pass
    return changes


# === State-flag setters (step 6, May 2026) =============================
# Plan: development_instructions/plan-outfit-system-rethink.md §1.4
# Three orthogonal flags replace activity effects:
#   is_sleeping  → compliance skip + AgentLoop skip + off-map
#   is_wet       → swim exemption in a swim_allowed room
#   is_intimate  → decency override to nude_ok

def _set_sleep_flag(profile: dict, value: bool) -> bool:
    """Canonical flag/pose bookkeeping, shared by normal sleep and owned exit."""
    was = bool(profile.get("is_sleeping"))
    profile["is_sleeping"] = bool(value)
    if value != was:
        profile["current_activity"] = "sleeping" if value else ""
    since = dict(profile.get("state_flag_since") or {})
    if value:
        since["is_sleeping"] = game_time().canonical()
    else:
        since.pop("is_sleeping", None)
    profile["state_flag_since"] = since
    if was and not value:
        profile["pose_key"] = ""
        profile["pose_flavor"] = ""
        profile["place"] = None
    return was


def _note_sleep_transition(character_name: str, value: bool) -> None:
    try:
        from app.core import day_consolidation as dc
        (dc.note_sleep_start if value else dc.note_wake)(character_name)
    except Exception:
        pass


def release_prop_action_state(character_name: str, execution_id: str) -> bool:
    """Compare/remove only this execution, atomically waking and standing.

    There is no unlocked ownership decision followed by a generic setter.
    Place/pose/flag and an unchanged position/origin commit together. A newer
    manual position wins even while the old owned place is still present.

    Ownership is the held ``place`` of this execution only. A run that ends in
    its entry (its order's status ``entering``) holds no place yet and nothing
    of it lives in the profile: _start already cleared the old seat and pose,
    and its members stand on their access, which the run's cancel order names
    (prop_action_engine._finish) — so it answers False here.
    """
    from app.core import places
    from app.core.keyed_lock import keyed_lock, _after_locks
    from app.core.room_stand import ACCESS_BODY_R_M, SEAT_MATCH_M, bridge_stand_point, bridge_stand_yaw, free_stand_point
    initial = get_character_profile(character_name)
    location, room = places.where(character_name, profile=initial)
    with keyed_lock("places", location), keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        field = profile.get("place") or {}
        if field.get("execution_id") != execution_id:
            return False
        old_pose = get_effective_pose_key(character_name, profile=profile)
        old_place = dict(field)
        point = None
        position_authority = None
        stand_yaw = None
        if places.where(character_name, profile=profile) == (location, room):
            row = get_connection().execute(
                "SELECT pos_x,pos_z,pos_session,pos_seq FROM character_state WHERE character_name=?",
                (character_name,)).fetchone()
            position_authority = tuple(row) if row is not None else None
            seat = places.resolve_place(character_name, field, profile=profile)
            if row is not None and row[0] is not None and row[1] is not None:
                here = (float(row[0]), float(row[1]))
                bridge_point = (bridge_stand_point(character_name, seat, old_pose, profile=profile, at=here)
                                if seat else None)
                if seat and math.dist(here, (float(seat["x"]), float(seat["z"]))) <= SEAT_MATCH_M:
                    from app.core.animation_clips import clip_turn_deg
                    from app.core.travel_engine import exit_bridge_for_pose
                    kind, _seconds = exit_bridge_for_pose(old_pose)
                    stand_yaw = math.radians(bridge_stand_yaw(float(seat.get("facing") or 0), clip_turn_deg(kind)))
                if bridge_point is not None:
                    candidate = free_stand_point(location, room, bridge_point, exclude=character_name,
                                                 furniture_r=ACCESS_BODY_R_M)
                else:
                    candidate = free_stand_point(location, room, here, exclude=character_name)
                if candidate is not None and places.inside(location, *candidate):
                    point = candidate
        woke = False
        # A bounded state transition, not a whole-profile save: JSON operations
        # preserve unrelated concurrent fields, with a final DB ownership CAS.
        with transaction() as conn:
            changed = conn.execute(
                "UPDATE characters SET profile_json=json_remove(profile_json,'$.place'),updated_at=? "
                "WHERE name=? AND json_extract(profile_json,'$.place.execution_id')=?",
                (utc_now_iso(), character_name, execution_id)).rowcount
            if not changed:
                return False
            state = conn.execute("SELECT meta,is_sleeping,current_activity,pos_x,pos_z,pos_session,pos_seq "
                                 "FROM character_state WHERE character_name=?",
                                 (character_name,)).fetchone()
            meta = json.loads(state[0] or "{}")
            profile["is_sleeping"] = bool(state[1])
            profile["current_activity"] = state[2]
            profile["state_flag_since"] = dict(meta.get("state_flag_since") or {})
            woke = _set_sleep_flag(profile, False)
            meta["state_flag_since"] = profile["state_flag_since"]
            sql = "UPDATE character_state SET pose_key='',pose_flavor='',is_sleeping=?,current_activity=?,meta=?"
            args = [int(profile["is_sleeping"]), profile["current_activity"], json.dumps(meta)]
            # The first owned-state UPDATE holds SQLite write authority.
            # A raw/manual writer may have won during stand calculation,
            # without changing this solo place; preserve all four columns
            # in that case (including same-XZ reports with a newer origin).
            if point is not None and tuple(state)[3:] == position_authority:
                # The heading the exit clip ends with (radians) commits with
                # the point; None clears it as before.
                sql += ",pos_x=?,pos_z=?,pos_session=NULL,pos_seq=NULL,pos_yaw=?"
                args.extend((round(point[0], 2), round(point[1], 2), stand_yaw))
            conn.execute(sql + " WHERE character_name=?", (*args, character_name))
            from app.core import variant_gate
            _settled = variant_gate.settle_row(conn, character_name)
        variant_gate.finish(_settled)
        if woke:
            # Existing canonical lifecycle is DB-only; finish it before another
            # sleeper can replace this generation's sleep_start bookkeeping.
            _note_sleep_transition(character_name, False)
        _after_locks(lambda: _publish_activity_changed(character_name, "", old_pose, "",
                                                       None, old_place, stored=True))
    return True


def set_is_sleeping(character_name: str, value: bool, *, _prop_execution: str = "") -> None:
    """Set the is_sleeping flag. True may send the character off-map — that
    is the caller's job (the sleep skill calls go_offmap).

    The ACTIVITY follows along: whoever sleeps is doing nothing else. The old
    text used to survive, so a character asleep in the cellar still read as
    "fighting" (user finding 2026-07-28). More than the display hangs on it —
    pose presets, prompt building and the world map's animation all read the
    activity. Waking CLEARS it instead of restoring the old one: what held
    eight hours ago no longer holds, and the next thought turn sets a new one.

    So does the PLACE, on the way in: ``get_effective_pose_key`` answers
    ``sleeping`` the moment this flag is set, and ``sleeping`` is a ``lie``
    pose. A sitter who nods off used to keep the ``seat`` place and get the
    lying figure's root drop on it — he sank into the upholstery. Falling
    asleep therefore hands the place out again (``places.assign``): the
    character finds a ``lie`` place in the room, or gives up the one it held.
    Whoever sleeps lies down.

    Beds are furniture, and furniture is never handed out by ``assign``: a
    character falling asleep in a room without a free room-owned ``lie``
    place goes to bed instead (``prop_action_engine.take_bed_to_sleep``) —
    the flag is NOT set here then, the sleep action sets it when the figure
    lies in the bed. Asked again while on its way (a rule tick), nothing
    happens. Without a bed in the room it sleeps where it is.
    """
    if not character_name:
        return
    if value and not _prop_execution and _goes_to_bed(character_name):
        return
    if not _prop_execution:
        _interrupt_prop_action(character_name, "sleep" if value else "awake")
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3): the save
    # writes the whole profile_json blob. The span ends at the save —
    # ``end_interaction`` (two profile locks) and ``places.assign`` (the
    # places-lock, which by the documented order comes BEFORE this one) both
    # run below it and must not be reached while this lock is held.
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        was = _set_sleep_flag(profile, value)
        stored = save_character_profile(character_name, profile)
    if value != was:
        from app.core import sync_topics
        if stored:
            sync_topics.changed_at(character_name)
    # Only on the transition awake -> asleep, and AFTER the save above:
    # places.assign writes profile["place"] itself, so an earlier call would
    # be overwritten by our own write. A failure here must not keep anyone
    # awake — the flag is already stored, the place is bookkeeping.
    if value and not was:
        owned_bed = bool(_prop_execution and
                         (get_character_profile(character_name).get("place") or {}).get("execution_id") == _prop_execution)
        try:
            # A pair clip holds two figures at one anchor and cannot survive
            # one of them lying down elsewhere — the partner would keep
            # playing a duet alone and hold the seat for it.
            from app.core.interaction_engine import end_interaction
            end_interaction(character_name, reason="sleep")
        except Exception as e:
            logger.warning("%s fell asleep during an interaction that could "
                           "not be ended: %s", character_name, e)
        try:
            from app.core import places
            if not owned_bed:
                places.assign(character_name, "sleeping")
        except Exception as e:
            logger.warning("%s fell asleep, but the place could not be "
                           "reassigned: %s", character_name, e)
    # Sleep-length measurement for the daily consolidation (plan-history-
    # consolidation-cleanup.md, phase 2): falling asleep records the start
    # time, waking up checks whether it was the main sleep (>= threshold)
    # -> daily entry.
    if value != was:
        _note_sleep_transition(character_name, value)


def _goes_to_bed(character_name: str) -> bool:
    """True when falling asleep is handed to a bed's sleep action: already
    on its way, or one was just started. Only for an awake character whose
    room has no free room-owned lying place. Never raises."""
    try:
        if is_character_sleeping(character_name):
            return False
        from app.core import places, prop_action_engine
        if prop_action_engine.going_to_bed(character_name):
            return True
        if not places.seat_missing(character_name, "sleeping"):
            return False
        return prop_action_engine.take_bed_to_sleep(character_name) is not None
    except Exception as e:  # noqa: BLE001 — sleeping in place beats not sleeping
        logger.warning("%s: no bed taken for sleep: %s", character_name, e)
        return False


def set_state_flag(character_name: str, flag: str, value) -> None:
    """Generic state-flag setter with change tracking.

    Values may be bool OR a short string (value-carrying flags, e.g.
    ``body_reaction = "shivering"`` set by a rule) — a falsy value ("",
    False, None) clears the flag. Stamps ``state_flag_since[flag]`` on
    set and drops the stamp on clear — the flag-lifecycle executor
    (app/core/flag_lifecycle.py) uses the stamp for TTL decay. The
    flag-specific setters delegate here.
    """
    if not character_name or not flag:
        return
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3).
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        profile[flag] = value if isinstance(value, str) and value else bool(value)
        since = dict(profile.get("state_flag_since") or {})
        if value:
            # in-world duration stamp -> canonical GAME time
            since[flag] = game_time().canonical()
        else:
            since.pop(flag, None)
        profile["state_flag_since"] = since
        stored = save_character_profile(character_name, profile)
    if stored:
        from app.core import sync_topics
        sync_topics.changed_at(character_name, topics=("presence", "self"))


def stamp_state_flag_since(character_name: str, flag: str) -> None:
    """Baseline timestamp for an already-set flag without a stamp (flags
    set before the lifecycle executor existed, or after data edits)."""
    if not character_name or not flag:
        return
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3).
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        since = dict(profile.get("state_flag_since") or {})
        # in-world duration stamp -> canonical GAME time
        since[flag] = game_time().canonical()
        profile["state_flag_since"] = since
        save_character_profile(character_name, profile)


def set_is_wet(character_name: str, value: bool) -> None:
    set_state_flag(character_name, "is_wet", value)


def set_is_intimate(character_name: str, value: bool) -> None:
    set_state_flag(character_name, "is_intimate", value)


def set_decency_exempt(character_name: str, value: bool) -> None:
    """Sets decency_exempt — decency override to nude_ok (like is_intimate,
    but meant as a deliberately/rule-set persistent state)."""
    set_state_flag(character_name, "decency_exempt", value)


def get_state_flags(character_name: str) -> Dict[str, bool]:
    """Returns all state flags as a dict. Convenient for compliance
    calls and prompt builders.
    """
    profile = get_character_profile(character_name) or {}
    return {
        "is_sleeping":    bool(profile.get("is_sleeping")),
        "is_wet":         bool(profile.get("is_wet")),
        "is_intimate":    bool(profile.get("is_intimate")),
        "decency_exempt": bool(profile.get("decency_exempt")),
    }


def delete_character_daily_schedule(character_name: str) -> bool:
    """Delete a character's daily schedule."""
    path = get_character_scheduler_dir(character_name) / "daily_schedule.json"
    if path.exists():
        path.unlink()
        return True
    return False


def delete_character_image(character_name: str, image_filename: str) -> bool:
    """Delete an image and its metadata, and clean up chat references."""
    from app.core.portrait_images import character_image_path
    from app.core.screenshot_sources import resolve_screenshot_source
    try:
        character_image_path(character_name, image_filename)
    except (ValueError, FileNotFoundError):
        return False
    images_dir = get_character_images_dir(character_name)
    image_path = images_dir / image_filename
    companion = resolve_screenshot_source(
        character_name, image_filename, _load_single_image_meta(character_name, image_filename))

    image_path.unlink()
    if companion:
        from app.core.media_cleanup import remove_files
        remove_files([companion])

    changed = False
    # Reset the profile image if needed.
    from app.core.keyed_lock import keyed_lock
    # Read AND write under the per-character profile lock (DATA-3).
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        if profile.get("profile_image") == image_filename:
            remaining = get_character_images(character_name)
            profile["profile_image"] = remaining[0] if remaining else ""
            changed = save_character_profile(character_name, profile)

    if changed:
        from app.core import sync_topics
        sync_topics.changed_at(character_name, topics=("presence", "self"))
    # Delete the metadata file.
    meta_path = _get_image_meta_path(character_name, image_filename)
    if meta_path.exists():
        try:
            meta_path.unlink()
        except Exception:
            pass

    # Delete the associated video with the same stem.
    stem = Path(image_filename).stem
    from app.core.video_webm import remove_companion
    for video_ext in (".mp4", ".webm"):
        video_path = images_dir / f"{stem}{video_ext}"
        if video_ext == ".mp4":
            remove_companion(video_path)
        if video_path.exists():
            try:
                video_path.unlink()
            except Exception:
                pass
        # Also check variants with a _variant suffix.
        for variant in images_dir.glob(f"{stem}_*{video_ext}"):
            try:
                if video_ext == ".mp4":
                    remove_companion(variant)
                variant.unlink()
            except Exception:
                pass

    _cleanup_image_from_chats(character_name, image_filename)
    return True


def _cleanup_image_from_chats(character_name: str, image_filename: str):
    """Remove image references from all chat files."""
    import re
    chat_dir = get_character_dir(character_name) / "chats"
    if not chat_dir.exists():
        return

    # Match both old /agents/ and new /characters/ URL patterns
    pattern = re.compile(
        r'!\[[^\]]*\]\([^)]*' + re.escape(image_filename) + r'[^)]*\)\s*'
    )

    for chat_file in chat_dir.glob("*.json"):
        try:
            messages = json.loads(chat_file.read_text())
            if not isinstance(messages, list):
                continue

            changed = False
            for msg in messages:
                if not isinstance(msg, dict) or "content" not in msg:
                    continue
                cleaned = pattern.sub('', msg["content"])
                if cleaned != msg["content"]:
                    msg["content"] = cleaned
                    changed = True

            if changed:
                chat_file.write_text(json.dumps(messages, ensure_ascii=False, indent=2))
        except Exception:
            pass
