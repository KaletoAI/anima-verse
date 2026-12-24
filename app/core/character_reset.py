"""Character reset — the ONE place that erases a character's own past.

Two callers, two scopes, one implementation and one declarative store list:

``memory``
    The Game-Admin "Wipe memory" button. Erases everything the character
    *derived* about its own past in THIS world — memories, summaries, diary,
    the whole day timeline (mood/state history, thoughts, action log) and the
    consolidation cursor, plus derived beliefs/lessons/goals and the Retrospect
    stamp. Correspondence (``chat_messages``) and the shared
    room record (``utterances``/``scenes``) stay: they are not derived, and
    the room stream is other minds' truth as much as this character's.

``reinit``
    "Fresh start" (re-initialize) — the character import's fresh mode and the
    Game-Admin "Fresh start" button. Everything ``memory`` erases PLUS every
    other world-bound store: correspondence, knowledge, relationships in BOTH
    directions, obligations, schedules, party/group/story membership, the
    explored map, notifications, reading history, the room record of the
    character's conversations (speech acts spoken by or addressed to them and
    the scenes they took part in) — and the mechanical state, after which the
    character is put where it belongs (``belonging.place_where_they_belong``).

Doctrine (why a store is on a list or not)
------------------------------------------
Re-init means "this character starts fresh in THIS world".

* Their OWN memory, relations and history go. A relationship edge is the
  character's own record of a bond, so a re-init drops it in both directions —
  the fixation on a rival from the previous world is exactly what must not
  survive.
* WORLD facts about them held by OTHERS stay. Another character's memories and
  another character's daily summary about them (``summaries.partner``) — other
  minds are not this character's state, and erasing them would rewrite
  somebody else's past.
* The ROOM RECORD of their conversations does not stay (user decision
  2026-11-04: a fresh start keeps no room protocols). Utterances they spoke or
  that were addressed to them go, and with them — ``ON DELETE CASCADE`` — the
  perceptions every listener held of exactly those lines; scenes they took
  part in go as a whole. Otherwise the room stream (``recent_room_utterances``,
  scene summaries) would hand the old conversations straight back.
* Mechanical state (position, room, activity, pose) resets to the imported
  profile's values instead of being carried over.
* Identity stays: profile, authored soul/personality, outfits, inventory, manual secrets,
  daily routine, gallery.

Linked characters (ruling R3 of the linked-characters design)
-------------------------------------------------------------
A linked BODY shares its leader's MIND. A reset of a body touches only BODY
stores — the stores marked ``mind`` (memories, the mind's day/week/season
summaries, diary, thoughts, learned-secret visibility, and any package store
registered with ``mind=True``), the shared soul sections and the consolidation
cursor stay, and the result says whose mind it is. A reset of a LEADER acts on
the mind as for anybody else, rows a body marked included. A re-init of a
DORMANT leader is refused ("revert first"): it would put the leader back into
the world next to its present body. A dormant body keeps its (empty)
placement — the swap that brings it back copies a full one.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
from threading import RLock
from typing import Any, Callable, Dict, List, Tuple

from app.core.log import get_logger

logger = get_logger("character_reset")

#: The two scopes, widest last.
SCOPE_MEMORY = "memory"
SCOPE_REINIT = "reinit"
SCOPES: Tuple[str, ...] = (SCOPE_MEMORY, SCOPE_REINIT)

#: Retrospect writes these three soul files from lived experience — they are
#: accumulated world history in file form, not authored identity, and they are
#: the one carrier the read-side dangling filter can never see (free prose, no
#: character reference to match on). Either reset scope resets them to an empty
#: scaffold; ``personality``/``presence``/``roleplay_rules``/``soul``/``tasks``
#: are authored and stay untouched.
RETROSPECT_SOUL_FILES: Tuple[str, ...] = ("beliefs", "lessons", "goals")


@dataclass(frozen=True)
class Store:
    """One erasable per-character store.

    ``where`` is a WHERE clause over ``table`` and ``params`` names how often
    the character name is bound into it. ``json_column`` marks the stores whose
    character link lives inside a JSON list — those cannot be deleted by a
    plain column match and are handled by their own pruner. ``mind`` marks a
    MIND store: a reset of a linked body leaves it alone.
    """
    key: str
    table: str
    where: str
    scopes: Tuple[str, ...]
    what: str
    params: int = 1
    json_column: str = ""
    mind: bool = False


@dataclass(frozen=True)
class ResetHandler:
    key: str
    fn: Callable
    scopes: Tuple[str, ...]
    what: str
    lock: Callable | None = None
    mind: bool = False


_HANDLERS: Dict[str, ResetHandler] = {}
_REGISTRY_LOCK = RLock()


def register_reset_store(key: str, fn: Callable, scopes=SCOPES, *,
                         what: str, lock: Callable | None = None,
                         mind: bool = False) -> None:
    """Register a reload-safe package handler fn(conn, character_name) -> int.

    The handler runs in its own transaction. Exceptions roll back that handler
    and are returned in errors; filesystem effects must be idempotent.
    Optional lock(name) supplies the ordinary writer lock, held through commit.
    ``mind=True`` marks a MIND store (linked characters): a reset of a linked
    body skips it.
    """
    scopes = tuple(scopes)
    if not key or key in {s.key for s in STORES} or key in {
            "character", "scope", "errors", "kept", "day_cursor", "soul_files", "character_state"}:
        raise ValueError(f"reserved or empty reset key: {key!r}")
    if not callable(fn) or not scopes or set(scopes) - set(SCOPES):
        raise ValueError("callable handler and valid reset scopes required")
    with _REGISTRY_LOCK:
        _HANDLERS[key] = ResetHandler(key, fn, scopes, what, lock, bool(mind))


def _handlers_for(scope):
    with _REGISTRY_LOCK:
        return [h for h in _HANDLERS.values() if scope in h.scopes]


#: Core table stores. Package stores use register_reset_store; both scopes
#: share the same execution and error-reporting path.
STORES: Tuple[Store, ...] = (
    # ── derived memory ────────────────────────────────────────────────────
    Store("memories", "memories", "character_name=?", SCOPES,
          "tiered memories (episodic/daily/weekly/relationship)", mind=True),
    Store("summaries", "summaries",
          "character_name=? AND NOT (kind='history' OR (kind='daily' AND partner<>''))",
          SCOPES,
          "own day/week/season entries — rows where this character is "
          "another one's `partner` are that character's summary and stay",
          mind=True),
    Store("chat_summaries", "summaries",
          "character_name=? AND (kind='history' OR (kind='daily' AND partner<>''))",
          SCOPES, "own per-partner chat summaries (daily + conversation history)"),
    Store("diary_entries", "diary_entries", "character_name=?", SCOPES,
          "persisted daily recaps (the diary timeline)", mind=True),
    Store("thoughts", "thoughts", "character_name=?", SCOPES,
          "private thought journal", mind=True),
    Store("mood_history", "mood_history", "character_name=?", SCOPES,
          "mood time series (diary lane)"),
    Store("state_history", "state_history", "character_name=?", SCOPES,
          "location/activity/outfit changes — the day timeline itself"),
    Store("evolution_history", "evolution_history", "character_name=?", SCOPES,
          "personality/soul snapshots and diffs"),
    Store("character_action_log", "character_action_log", "character_name=?", SCOPES,
          "storyteller action log"),
    # ── world-bound state, re-init only ───────────────────────────────────
    Store("chat_messages", "chat_messages", "character_name=? OR partner=?",
          (SCOPE_REINIT,), "1:1 correspondence, both as owner and as partner",
          params=2),
    Store("perceptions", "perceptions", "perceiver=?", (SCOPE_REINIT,),
          "what this character heard"),
    # Room record. ``addressees``/``participants`` are JSON lists; a malformed
    # value counts as an empty list instead of failing the whole store.
    Store("utterances", "utterances",
          "speaker=? OR EXISTS (SELECT 1 FROM json_each(CASE WHEN "
          "json_valid(utterances.addressees) THEN utterances.addressees "
          "ELSE '[]' END) WHERE value=?)", (SCOPE_REINIT,),
          "speech acts spoken by or addressed to this character — the "
          "listeners' perceptions of those lines go with them (cascade)",
          params=2),
    Store("scenes", "scenes",
          "EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid("
          "scenes.participants) THEN scenes.participants ELSE '[]' END) "
          "WHERE value=?)", (SCOPE_REINIT,),
          "room scenes this character took part in, with their summaries"),
    Store("knowledge", "knowledge", "character_name=?", (SCOPE_REINIT,),
          "facts learned in the previous world"),
    Store("relationships", "relationships", "from_char=? OR to_char=?",
          (SCOPE_REINIT,),
          "relationship edges in BOTH directions — a rival from the previous "
          "world lives here", params=2),
    Store("assignments", "assignments", "character_name=?", (SCOPE_REINIT,),
          "open tasks"),
    Store("scheduler_jobs", "scheduler_jobs", "character_name=?", (SCOPE_REINIT,),
          "scheduled actions bound to old places/times"),
    Store("stories", "stories", "character_name=?", (SCOPE_REINIT,),
          "generated stories"),
    Store("events", "events", "character_name=?", (SCOPE_REINIT,),
          "world events anchored on this character"),
    Store("party_invites", "party_invites", "inviter=? OR invitee=?",
          (SCOPE_REINIT,), "pending party invitations", params=2),
    Store("explored_cells", "explored_cells", "character_id=?", (SCOPE_REINIT,),
          "fog-of-war cells of the previous world"),
    Store("item_reading_sessions", "item_reading_sessions", "reader=?", (SCOPE_REINIT,), "active reading sessions"),
    Store("item_reads", "item_reads", "reader=?", (SCOPE_REINIT,), "reading memory"),
    Store("item_caught_today", "item_caught_today", "reader=?", (SCOPE_REINIT,), "reading catches"),
    Store("item_discoveries", "item_discoveries", "character_name=?", (SCOPE_REINIT,), "discovered items"),
    Store("quest_facts", "quest_facts", "mind=? OR subject=?", (SCOPE_REINIT,),
          "what this character did for quests, and what others did with it",
          params=2),
    # ── JSON-participant stores: pruned, not deleted ──────────────────────
    Store("intents", "intents", "", (SCOPE_REINIT,),
          "intents owned by or naming this character", json_column="participants"),
    Store("group_chats", "group_chats", "", (SCOPE_REINIT,),
          "membership in group chats", json_column="participants"),
    Store("parties", "parties", "", (SCOPE_REINIT,),
          "party membership / leadership", json_column="members"),
    Store("notifications", "notifications", "", (SCOPE_REINIT,),
          "notifications about this character", json_column="meta"),
)

#: Stores a scope deliberately leaves alone, with the reason. Reported back so
#: the caller (and the import result) can SAY what survived.
KEPT: Dict[str, Tuple[str, ...]] = {
    SCOPE_MEMORY: (
        "chat_messages — correspondence, not derived memory",
        "utterances / scenes — the room's shared record",
        "knowledge, relationships, manual secrets — identity, not day history",
        "inventory, outfits, gallery, daily routine",
    ),
    SCOPE_REINIT: (
        "summaries where this character is another one's `partner` — that is "
        "the other character's memory of them",
        "other characters' memories mentioning them — other minds are not "
        "this character's state",
        "profile, authored soul/personality, manual secrets, daily routine — identity",
        "inventory, equipped pieces, outfit sets, gallery metadata",
    ),
}


def stores_for(scope: str) -> List[Store]:
    """Every store the given scope erases, in table order."""
    if scope not in SCOPES:
        raise ValueError(f"unknown reset scope: {scope!r} (expected one of {SCOPES})")
    return [s for s in STORES if scope in s.scopes]


def restore_skip_tables() -> frozenset:
    """Exported tables a re-init import must NOT restore from the pack.

    Derived from the same store table the wipe uses, so a pack can never
    re-seed what a re-init just decided to drop — the failure mode that let an
    old rival ride back in on the character's own export.
    """
    skip = {s.table for s in STORES if SCOPE_REINIT in s.scopes and not s.json_column}
    # Mechanical state resets to the profile's values instead of the pack's.
    skip.add("character_state")
    return frozenset(skip)


# ---------------------------------------------------------------------------
# Pruners for the JSON-participant stores
# ---------------------------------------------------------------------------

def _prune_json_members(conn, store: Store, character_name: str) -> int:
    """Drop the character from a JSON participant list; delete rows that are
    only about them. Returns the number of rows changed or removed."""
    import json as _json

    id_col = {
        "intents": "id",
        "group_chats": "id",
        "parties": "party_id",
        "notifications": "id",
    }[store.table]

    if store.table == "notifications":
        return _prune_notifications(conn, character_name)

    extra = ", owner" if store.table == "intents" else (
        ", leader" if store.table == "parties" else "")
    rows = conn.execute(
        f"SELECT {id_col}, {store.json_column}{extra} FROM {store.table}"
    ).fetchall()
    lowered = character_name.strip().lower()
    touched = 0
    for row in rows:
        row_id, raw = row[0], row[1]
        owner = (row[2] or "").strip().lower() if extra else ""
        try:
            members = _json.loads(raw or "[]")
        except Exception:
            members = []
        # `intents.participants` is a dict keyed by participant NAME
        # ({name: {"role", "progress"}}, `app/models/intents.py`); everything
        # else a list of names.
        if isinstance(members, dict):
            names = [str(k) for k in members.keys()]
        elif isinstance(members, list):
            names = [str(v) for v in members]
        else:
            names = []
        involved = lowered in {n.strip().lower() for n in names}
        if not involved and owner != lowered:
            continue
        # Owner/leader is this character, or nobody else is left → the row is
        # only about them.
        rest = [n for n in names if n.strip().lower() != lowered]
        if owner == lowered or not rest:
            conn.execute(f"DELETE FROM {store.table} WHERE {id_col}=?", (row_id,))
            touched += 1
            continue
        if isinstance(members, dict):
            new_members: Any = {k: v for k, v in members.items()
                                if str(k).strip().lower() != lowered}
        else:
            new_members = rest
        conn.execute(
            f"UPDATE {store.table} SET {store.json_column}=? WHERE {id_col}=?",
            (_json.dumps(new_members, ensure_ascii=False), row_id))
        touched += 1
    return touched


def _prune_notifications(conn, character_name: str) -> int:
    """Notifications name their character in `title` and in `meta.character`
    — neither is a column a plain sweep can see."""
    import json as _json

    lowered = character_name.strip().lower()
    rows = conn.execute("SELECT id, title, meta FROM notifications").fetchall()
    removed = 0
    for row_id, title, meta in rows:
        hit = (title or "").strip().lower() == lowered
        if not hit:
            try:
                hit = str((_json.loads(meta or "{}") or {}).get("character") or
                          "").strip().lower() == lowered
            except Exception:
                hit = False
        if hit:
            conn.execute("DELETE FROM notifications WHERE id=?", (row_id,))
            removed += 1
    return removed


# ---------------------------------------------------------------------------
# Non-table steps
# ---------------------------------------------------------------------------

def _reset_day_cursor(character_name: str, body: bool = False) -> str:
    """Cursor to NOW + clear the sleep flags, so already-collapsed old scenes
    are not re-consolidated into fresh day entries after the wipe.

    ``body``: a linked body sleeps on its own but has no cursor — the cursor
    is its mind's — so only its sleep flags are cleared."""
    from app.core.db import transaction
    from app.core.timeutils import utc_now
    keys = (() if body else (("day_cursor", utc_now().isoformat(timespec="seconds")),)) \
        + (("sleep_start", ""), ("woke_main_sleep", ""))
    with transaction() as conn:
        for key, value in keys:
            conn.execute("INSERT INTO world_kv(key,value) VALUES (?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (f"{key}:{character_name}", value))
    return "reset"


def _reset_retrospect_soul_files(character_name: str, errors: list) -> int:
    """Rewrite beliefs/lessons/goals as an empty scaffold and forget the last
    retrospect stamp. These files ARE the fixation carrier: Retrospect writes
    lines like "About others: …" from lived experience, the export ships them
    verbatim under ``files/soul/``, and nothing downstream can filter free
    prose the way the dangling filter filters a relationship row."""
    from app.core.linked_characters import soul_owner
    from app.core.soul_writer import rewrite_file
    from app.models.character import get_character_language

    try:
        language = get_character_language(character_name)
    except Exception as e:
        errors.append({"store": "soul_files.language", "error": str(e)})
        language = "en"
    done = 0
    for file_id in RETROSPECT_SOUL_FILES:
        if soul_owner(character_name, file_id) != character_name:
            continue  # a linked body's SHARED section is its leader's file
        try:
            rewrite_file(character_name, file_id, [], language=language)
            done += 1
        except Exception as e:
            errors.append({"store": f"soul_files.{file_id}", "error": str(e)})
            logger.error("reset [%s]: soul/%s rewrite failed: %s",
                         character_name, file_id, e)
    try:
        from app.core.db import transaction
        with transaction() as conn:
            conn.execute("DELETE FROM world_kv WHERE key=?",
                         (f"retrospect.last_at:{character_name}",))
    except Exception as e:
        errors.append({"store": "retrospect.last_at", "error": str(e)})
    # Clearing the FILE is only half a reset while a copy can sit in the
    # profile blob — that copy is what the character would keep speaking from.
    # Saves no longer create one; this covers a row that an import of an older
    # export put back. Same sweep as on boot, so authored prose is rescued and
    # dropped Retrospect text is backed up.
    try:
        from app.core.soul_blob_migration import migrate_soul_blobs_once
        import json
        from app.core.db import get_connection
        from app.core.keyed_lock import keyed_lock
        from app.models.character_template import get_template, source_file_keys
        with keyed_lock("character_profile", character_name):
            _sb = migrate_soul_blobs_once(only=character_name)
            # Migration logs some write failures itself. Verify its persisted
            # postcondition so a failed strip cannot look like a clean reset.
            row = get_connection().execute(
                "SELECT template, profile_json FROM characters WHERE name=?",
                (character_name,)).fetchone()
            if row:
                profile = json.loads(row[1] or "{}")
                template = get_template(profile.get("template") or row[0] or "")
                keys = source_file_keys(template) if template else {}
                remaining = [key for key in keys if key in profile]
                if remaining:
                    raise RuntimeError(f"Soul profile cleanup incomplete: {remaining}")
            if _sb.get("dropped") or _sb.get("rescued"):
                logger.info("reset [%s]: soul values stripped from the profile: %s",
                            character_name, _sb)
    except Exception as e:
        errors.append({"store": "soul_blobs", "error": str(e)})
    return done


def _reset_mechanical_state(character_name: str) -> str:
    """Drop the character_state row, then put the character where it belongs.

    The row holds the place too, and the profile carries none of its own any
    more, so dropping it leaves the character standing nowhere — off the map
    with nothing that ever brings it back (2026-11-05: five NPCs vanished this
    way). ``belonging.place_where_they_belong`` puts it back at once: its slot,
    its home, its schedule hour or a free bed. Answers ``"reset"``, or
    ``"reset, placed: <how>"``."""
    try:
        from app.core.db import transaction
        with transaction() as conn:
            conn.execute("DELETE FROM character_state WHERE character_name=?",
                         (character_name,))
    except Exception as e:
        logger.error("reset [%s]: character_state failed: %s", character_name, e)
        raise
    from app.core.belonging import place_where_they_belong
    how = place_where_they_belong(character_name)
    return f"reset, placed: {how}" if how else "reset"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def reset_character(character_name: str, scope: str = SCOPE_MEMORY) -> Dict[str, Any]:
    """Erase the character's own past at the given scope.

    Returns a per-store count dict plus ``scope`` and ``kept`` (what the scope
    deliberately left alone, in plain words). Never raises for a single failing
    store — one broken table must not leave the rest of the wipe undone.
    """
    if scope not in SCOPES:
        raise ValueError(f"unknown reset scope: {scope!r} (expected one of {SCOPES})")
    name = (character_name or "").strip()
    if not name:
        raise ValueError("character_name required")

    from app.core.db import transaction
    from app.core.linked_characters import leader_of
    from app.models.character import DORMANT_STATUS, get_character_status

    leader = leader_of(name) or ""
    dormant = get_character_status(name) == DORMANT_STATUS
    if scope == SCOPE_REINIT and dormant and not leader:
        raise ValueError(f"{name} is dormant — revert first (a fresh start would "
                         f"place {name} in the world).")

    result: Dict[str, Any] = {"character": name, "scope": scope, "errors": []}
    if leader:
        result["mind_owner"] = leader

    for store in stores_for(scope):
        if leader and store.mind:
            continue
        try:
            with transaction() as conn:
                if store.json_column:
                    result[store.key] = _prune_json_members(conn, store, name)
                else:
                    cur = conn.execute(
                        f"DELETE FROM {store.table} WHERE {store.where}",
                        tuple([name] * store.params))
                    result[store.key] = cur.rowcount if cur.rowcount is not None else 0
        except Exception as e:
            logger.error("reset [%s]: %s failed: %s", name, store.table, e)
            result[store.key] = None
            result["errors"].append({"store": store.key, "error": str(e)})

    for handler in _handlers_for(scope):
        if leader and handler.mind:
            continue
        try:
            guard = handler.lock(name) if handler.lock else nullcontext()
            with guard, transaction() as conn:
                result[handler.key] = int(handler.fn(conn, name))
        except Exception as e:
            result[handler.key] = None
            result["errors"].append({"store": handler.key, "error": str(e)})

    for key, fn in (("day_cursor", lambda n: _reset_day_cursor(n, body=bool(leader))),
                    ("soul_files", lambda n: _reset_retrospect_soul_files(n, result["errors"]))):
        try:
            result[key] = fn(name)
        except Exception as e:
            result[key] = None
            result["errors"].append({"store": key, "error": str(e)})
    if scope == SCOPE_REINIT:
        if dormant:
            # A dormant body stands nowhere and stays so: the swap that brings
            # it back copies a complete placement, the profile's start values
            # must not resurface on it.
            result["character_state"] = "kept (dormant)"
        else:
            from app.core import variant_gate
            try:
                came_from = variant_gate.retired_from(name)
                try:
                    result["character_state"] = _reset_mechanical_state(name)
                finally:
                    if came_from is not None:       # a retired one stands nowhere and stays so
                        variant_gate.remember(name, came_from)
            except Exception as e:
                result["character_state"] = None
                result["errors"].append({"store": "character_state", "error": str(e)})

    result["kept"] = list(KEPT[scope])
    if leader:
        result["kept"].append(
            "memories, thoughts, day/week/season summaries, diary, learned secrets "
            f"and shared soul sections — the mind belongs to {leader}")
    logger.info("Character reset [%s] scope=%s: %s", name, scope,
                {k: v for k, v in result.items() if k not in ("kept", "character")})
    return result


def seed_intro_memory(character_name: str, intro_text: str) -> int:
    """Seed the ONE memory a fresh start begins with. Returns 1 when a memory
    was written, 0 for an empty text. Raises on a failed write — the caller
    decides whether that is fatal.

    A linked body gets none (0): its memories are its leader's mind, which a
    fresh start of the body leaves untouched (ruling R3)."""
    text = (intro_text or "").strip()
    if not text:
        return 0
    from app.core.linked_characters import is_linked
    if is_linked(character_name):
        return 0
    from app.core.db import get_connection
    from app.models.memory import add_memory
    add_memory(character_name, text, memory_type="semantic", importance=4,
               tags=["intro", "fresh_start"])
    # add_memory logs and swallows a DB error — check the row really landed,
    # or a failed seed would be reported as a fresh start with an intro.
    if not get_connection().execute(
            "SELECT 1 FROM memories WHERE character_name=? AND content=? LIMIT 1",
            (character_name, text)).fetchone():
        raise RuntimeError("intro memory was not written")
    return 1


def describe_scope(scope: str) -> Dict[str, Any]:
    """Machine-readable description of what a scope does — used by the import
    result so a caller can SAY which of the two modes ran and what it meant."""
    if scope not in SCOPES:
        raise ValueError(f"unknown reset scope: {scope!r}")
    return {
        "scope": scope,
        "cleared": [{"store": s.key, "what": s.what} for s in stores_for(scope)]
                   + [{"store": h.key, "what": h.what} for h in _handlers_for(scope)]
                   + [{"store": "soul_files", "what": "derived beliefs, lessons, goals and Retrospect stamp"}],
        "kept": list(KEPT[scope]),
    }


def _reset_reading_secret_membership(conn, name):
    """Remove learned-secret visibility while preserving the owners' records."""
    import json
    touched = 0
    for row in conn.execute("SELECT id, character_name, meta, visibility FROM secrets").fetchall():
        if row[1] == name:
            continue
        changed = False
        values = []
        for raw in (row[2], row[3]):
            value = json.loads(raw or "{}")
            for key in ("known_by", "discovered_by"):
                if name in value.get(key, []):
                    value[key] = [n for n in value[key] if n != name]
                    changed = True
            values.append(json.dumps(value, ensure_ascii=False))
        if changed:
            conn.execute("UPDATE secrets SET meta=?, visibility=? WHERE id=?", (*values, row[0]))
            touched += 1
    return touched


@contextmanager
def _reading_secret_locks(name):
    """Lock owners before SQLite, matching the secrets read-modify-write order."""
    from app.core.db import get_connection
    from app.core.keyed_lock import keyed_lock
    owners = sorted({r[0] for r in get_connection().execute(
        "SELECT DISTINCT character_name FROM secrets") if r[0] != name})
    with ExitStack() as stack:
        for owner in owners:
            stack.enter_context(keyed_lock("secrets", owner))
        yield


register_reset_store("reading_secret_membership", _reset_reading_secret_membership,
                     (SCOPE_REINIT,), what="learned-secret visibility in other owners' rows",
                     lock=_reading_secret_locks, mind=True)
