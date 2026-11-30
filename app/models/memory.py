"""Character memory system — long-term memory per character.

Replaces the old knowledge system with context-based retrieval, natural decay
and memory types (episodic, semantic).

Storage: world.db — tables ``memories``, ``mood_history``.

**Memories belong to the MIND** (linked characters,
``app.core.linked_characters``): every public memory function resolves the
name it is given through ``mind_of`` first, so a body reads and writes its
leader's memories. A memory a body writes carries ``meta.body = <body>``
(:func:`memory_body`), and a prompt renders it "(as <body>)" — "I kissed Luna"
means something else in the leader's head than "(as Glut) I kissed Luna". The
mood history stays with the BODY.

**Two stamps per memory, and they are not interchangeable** (plan-game-calendar
.md §1): ``ts`` is SYSTEM time (ordering, decay, access bookkeeping), while
``game_ts`` is the canonical GAME time the memory was formed at. Everything the
character reads about WHEN something happened comes off ``game_ts`` — a real
date has no business inside the world. A row without a game stamp gets no time
prefix at all rather than falling back to the system stamp.
"""
import json
import math
import os
import re
import uuid

from app.core.game_time import GameTime
from app.core.timeutils import game_time, parse_iso, utc_now, utc_now_iso
from typing import Any, Dict, List, Optional

from app.core.i18n import t
from app.core.log import get_logger
from app.core.db import get_connection, transaction
from app.core.linked_characters import family_of, mind_of

logger = get_logger("memory")


# ---------------------------------------------------------------------------
# Per-NPC amount caps (plan-memory-consolidation-npc-specific.md §4a)
# ---------------------------------------------------------------------------

def memory_amount(character_name: str, config_key: str,
                  global_key: str, default: int) -> int:
    """Amount-cap resolution: per-character config (>0) → global ``memory.*``
    → built-in default. The ONE read path for all memory amount caps
    (semantic/episodic counts, prompt top-K). Cadences and age
    thresholds stay global by design — only AMOUNTS are per NPC."""
    try:
        from app.models.character import get_character_config
        raw = (get_character_config(character_name) or {}).get(config_key)
        if raw not in (None, ""):
            v = int(raw)
            if v > 0:
                return v
    except Exception:
        pass
    try:
        from app.core import config as _cfg
        raw = _cfg.get(global_key)
        if raw not in (None, ""):
            v = int(raw)
            if v > 0:
                return v
    except Exception:
        pass
    return default


# ---------------------------------------------------------------------------
# MemoryEntry helpers
# ---------------------------------------------------------------------------

def _new_id() -> str:
    return f"mem_{uuid.uuid4().hex[:12]}"


def _now_iso() -> str:
    return utc_now_iso()


def _row_to_entry(row) -> Dict[str, Any]:
    """Converts a DB row into the entry dict format."""
    d = dict(row)
    # Restore the fields that live in the meta JSON column
    meta = {}
    try:
        meta = json.loads(d.get("meta") or "{}")
    except Exception:
        pass
    entry = {
        "id": d.get("id", ""),
        "timestamp": d.get("ts", ""),
        "game_ts": d.get("game_ts", "") or "",
        "memory_type": d.get("tier", "semantic"),
        "content": d.get("content", ""),
        "tags": [],
        "source_ids": [],
        **meta,  # all meta fields (context, importance, access_count, ...)
    }
    try:
        entry["tags"] = json.loads(d.get("tags") or "[]")
    except Exception:
        pass
    try:
        entry["source_ids"] = json.loads(d.get("source_ids") or "[]")
    except Exception:
        pass
    # Use the row id as the fallback id
    if not entry.get("id"):
        entry["id"] = f"mem_{d.get('id', '')}"
    return entry


# Everything an entry may carry into the `meta` JSON column. The list is a
# whitelist on purpose — a memory row must not become a dumping ground — but it
# used to be written out twice, and a key that was not in it vanished WITHOUT a
# trace. Unknown fields are therefore reported instead of silently dropped.
#
# The PROVENANCE fields below belong here too. ``add_memory`` takes them
# through its ``extra_meta`` door and merges them into the column, so the
# insert is complete — but every later write-back runs through the builder,
# and ``retrieve_relevant_memories`` writes every entry back to bump
# access_count/last_accessed/decay_factor. Without the keys on this list a
# field therefore survived exactly until the character's first retrieval.
# Their producers: scene_manager.py (scene_id, location_id, room_id,
# participants), day_consolidation.py (date_key), memory_service.py and
# intent_engine.py (source, event_id), interaction_engine.py
# _remember_together (interaction_id, pose_key, location_id, room_id,
# started_at_game, ended_at_game, reason) and item_reading.py (item_id,
# owner, secret_id, ref).
# A NEW extra_meta producer adds its keys here in the same change —
# scripts/smoke_memory_meta_keys.py finds every add_memory(extra_meta=...)
# caller and fails on a key that is missing from this list.
# ``body`` is the linked body that formed the memory (see the module header).
META_KEYS = ("context", "importance", "access_count", "last_accessed",
             "decay_factor", "related_character", "delay_minutes",
             "source", "event_id", "scene_id", "location_id", "room_id",
             "participants", "date_key", "body",
             "interaction_id", "pose_key", "started_at_game", "ended_at_game",
             "reason", "item_id", "owner", "secret_id", "ref")

# Entry fields that are stored in their own columns, not in `meta` — knowing
# them is what lets the builder below tell "belongs elsewhere" from "typo".
_ROW_KEYS = ("id", "memory_type", "tier", "content", "timestamp", "ts",
             "game_ts", "tags", "source_ids")


def _build_meta(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Picks the meta fields out of an entry and complains about the rest.

    A silent drop is the worst outcome: the caller sees a successful save and
    the field is simply gone. Unknown keys are still not stored — but they now
    say so.
    """
    meta = {k: entry[k] for k in META_KEYS if k in entry}
    unknown = [k for k in entry
               if k not in META_KEYS and k not in _ROW_KEYS]
    if unknown:
        logger.warning(
            "memory entry carries unknown field(s) %s — not stored. Add them to "
            "META_KEYS in app/models/memory.py if they belong in meta.",
            ", ".join(sorted(unknown)))
    return meta


def _entry_to_row(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Converts an entry dict into DB fields."""
    meta = _build_meta(entry)
    return {
        "tier": entry.get("memory_type", "semantic"),
        "ts": entry.get("timestamp", _now_iso()),
        "game_ts": entry.get("game_ts", "") or "",
        "content": entry.get("content", ""),
        "source_ids": json.dumps(entry.get("source_ids", []), ensure_ascii=False),
        "tags": json.dumps(entry.get("tags", []), ensure_ascii=False),
        "meta": json.dumps(meta, ensure_ascii=False),
    }


def memory_body(mem: Dict[str, Any]) -> str:
    """The linked body that formed a memory (its ``meta.body``), else "".

    A renderer puts "(as <body>)" in front of such a memory; the mind's own
    memories carry no body.
    """
    return str((mem or {}).get("body") or "").strip()


def _as_body(mem: Dict[str, Any]) -> str:
    body = memory_body(mem)
    return f"(as {body}) " if body else ""


# ---------------------------------------------------------------------------
# Memory CRUD
# ---------------------------------------------------------------------------

def load_memories(character_name: str) -> List[Dict[str, Any]]:
    """Loads all memory entries of a character's MIND from the DB."""
    character_name = mind_of(character_name)
    try:
        conn = get_connection()
        rows = conn.execute(
            "SELECT * FROM memories WHERE character_name=? ORDER BY ts DESC",
            (character_name,),
        ).fetchall()
        return [_row_to_entry(r) for r in rows]
    except Exception as e:
        logger.error("load_memories error for %s: %s", character_name, e)
        return []


def save_memories(character_name: str, entries: List[Dict[str, Any]]):
    """Replaces all memories of a character in the DB.

    Called whenever one or more memories changed (access_count,
    decay_factor, removed entries, ...). Every entry goes through
    ``_entry_to_row`` → ``_build_meta``, so anything not on META_KEYS is
    dropped here — which is why provenance fields have to be on that list.
    """
    character_name = mind_of(character_name)
    try:
        # Determine which entries are new/changed by comparing ids
        conn = get_connection()
        existing_ids = {
            str(r[0])
            for r in conn.execute(
                "SELECT id FROM memories WHERE character_name=?", (character_name,)
            ).fetchall()
        }
        with transaction() as conn:
            entry_ids_seen = set()
            for entry in entries:
                row = _entry_to_row(entry)
                raw_id = entry.get("id", "")
                # Numeric row id out of "mem_N" or a plain int id
                row_id = None
                if raw_id and str(raw_id).isdigit():
                    row_id = int(raw_id)
                elif raw_id and raw_id.startswith("mem_") and raw_id[4:].isdigit():
                    row_id = int(raw_id[4:])

                if row_id and str(row_id) in existing_ids:
                    # Update of an existing row
                    conn.execute("""
                        UPDATE memories
                        SET tier=?, ts=?, game_ts=?, content=?, source_ids=?,
                            tags=?, meta=?
                        WHERE id=? AND character_name=?
                    """, (
                        row["tier"], row["ts"], row["game_ts"], row["content"],
                        row["source_ids"], row["tags"], row["meta"],
                        row_id, character_name,
                    ))
                    entry_ids_seen.add(str(row_id))
                elif not raw_id or raw_id.startswith("mem_") and not (raw_id[4:].isdigit()):
                    # New entry (hex id from the old system)
                    cur = conn.execute("""
                        INSERT INTO memories
                        (character_name, tier, ts, game_ts, content, source_ids, tags, meta)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (character_name, row["tier"], row["ts"], row["game_ts"],
                          row["content"], row["source_ids"], row["tags"], row["meta"]))
                    entry_ids_seen.add(str(cur.lastrowid))
                else:
                    # Unknown or new entry
                    cur = conn.execute("""
                        INSERT INTO memories
                        (character_name, tier, ts, game_ts, content, source_ids, tags, meta)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (character_name, row["tier"], row["ts"], row["game_ts"],
                          row["content"], row["source_ids"], row["tags"], row["meta"]))
                    entry_ids_seen.add(str(cur.lastrowid))

            # Remove deleted entries
            to_delete = existing_ids - entry_ids_seen
            for del_id in to_delete:
                conn.execute(
                    "DELETE FROM memories WHERE id=? AND character_name=?",
                    (del_id, character_name)
                )
    except Exception as e:
        logger.error("save_memories error for %s: %s", character_name, e)
        return
    from app.core import sync_topics  # every family member shows the mind's memories
    sync_topics.avatars(family_of(character_name), "self")


def count_other_memories_naming(name: str) -> int:
    """Number of memory rows of OTHER characters whose content contains
    ``name`` as a literal substring (SQLite LIKE, so ASCII case-insensitive;
    ``%`` and ``_`` in the name are escaped, never wildcards). Read-only;
    a read error propagates."""
    if not name:
        return 0
    pattern = "%" + (name.replace("\\", "\\\\").replace("%", "\\%")
                     .replace("_", "\\_")) + "%"
    row = get_connection().execute(
        "SELECT COUNT(*) FROM memories WHERE character_name<>? "
        "AND content LIKE ? ESCAPE '\\'", (name, pattern)).fetchone()
    return int(row[0] or 0) if row else 0


def add_memory(character_name: str,
    content: str,
    memory_type: str = "semantic",
    importance: int = 3,
    tags: Optional[List[str]] = None,
    context: str = "",
    related_character: str = "",
    timestamp: str = "",
    game_ts: str = "",
    extra_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Adds a new memory.

    Cap enforcement (MEMORY_MAX_SEMANTIC) happens exclusively in the background
    consolidation job (memory_service._cleanup_phase) — never synchronously on
    write, so callers (chat, room entry, ...) never block.

    ``timestamp`` is the SYSTEM stamp, ``game_ts`` the canonical GAME stamp;
    both default to "now" on their own clock. A caller that back-dates one
    should back-date the other too — they describe the same instant.

    A character whose template turns ``memory_enabled`` off remembers nothing.
    The gate sits HERE, on the single write point, so no caller — scene
    consolidation, extraction, intro memory, a skill — has to know about it.
    ``feature_disabled`` and not ``is_feature_enabled``: the latter answers
    "human-default" (everything off) for a profile without a template, which
    on a write path would be silent data loss.

    ``character_name`` is the ACTING character. The row is stored under its
    mind; when that is a leader, the actor is recorded as ``meta.body`` (and
    the gate reads the MIND's ``memory_enabled``, the store's owner).
    """
    content = re.sub(r'<SPECIAL_\d+>|<\|[A-Z_]+\|>', '', content).strip()
    if not content:
        return {}
    actor = character_name
    character_name = mind_of(actor)

    try:
        from app.models.character_template import feature_disabled
        if feature_disabled(character_name, "memory_enabled"):
            logger.debug("memory skipped for %s (memory_enabled=false)",
                         character_name)
            return {}
    except Exception:
        pass

    entry = {
        "id": _new_id(),
        "timestamp": timestamp or _now_iso(),
        "game_ts": game_ts or game_time().canonical(),
        "memory_type": memory_type,
        "content": content,
        "context": context,
        "importance": importance,
        "access_count": 0,
        "last_accessed": "",
        "decay_factor": 1.0,
        "tags": tags or [],
        "related_character": related_character,
    }
    if actor != character_name:
        entry["body"] = actor
    row_id = 0
    try:
        meta = _build_meta(entry)
        if extra_meta:
            meta.update(extra_meta)
        with transaction() as conn:
            cur = conn.execute("""
                INSERT INTO memories
                (character_name, tier, ts, game_ts, content, source_ids, tags, meta)
                VALUES (?, ?, ?, ?, ?, '[]', ?, ?)
            """, (
                character_name,
                memory_type,
                entry["timestamp"],
                entry["game_ts"],
                content,
                json.dumps(tags or [], ensure_ascii=False),
                json.dumps(meta, ensure_ascii=False),
            ))
            row_id = int(cur.lastrowid or 0)
    except Exception as e:
        logger.error("add_memory DB error for %s: %s", character_name, e)
        row_id = 0

    if row_id:
        from app.core import sync_topics  # every family member shows the mind's memories
        sync_topics.avatars(family_of(character_name), "self")

    # Keep the situational-memory vector cache warm. Fire-and-forget: the
    # first internal embedding loads an ONNX model, and add_memory runs inside
    # chat, thought and skill turns — none of them may wait for it. Only the
    # types the situational block considers are worth a vector.
    if row_id and memory_type == "semantic":
        try:
            from app.core.memory_situational import schedule_embedding
            schedule_embedding(row_id, content)
        except Exception as e:
            logger.debug("scheduling memory embedding failed: %s", e)
    logger.debug("+1 memory [%s] for %s: %s", memory_type, character_name, content[:80])
    return entry


def delete_memory(character_name: str, entry_id: str) -> bool:
    """Delete one memory of the character's mind."""
    character_name = mind_of(character_name)
    conn = None
    try:
        # entry_id may be a hex string (mem_xxx) or numeric.
        conn = get_connection()
        # Try a numeric row ID first.
        if str(entry_id).isdigit():
            cur = conn.execute(
                "DELETE FROM memories WHERE id=? AND character_name=?",
                (int(entry_id), character_name),
            )
        elif entry_id.startswith("mem_") and entry_id[4:].isdigit():
            cur = conn.execute(
                "DELETE FROM memories WHERE id=? AND character_name=?",
                (int(entry_id[4:]), character_name),
            )
        else:
            # Hex ID: search metadata as a legacy fallback.
            rows = conn.execute(
                "SELECT id FROM memories WHERE character_name=? AND meta LIKE ?",
                (character_name, f'%"{entry_id}"%'),
            ).fetchall()
            if not rows:
                return False
            cur = conn.execute(
                "DELETE FROM memories WHERE id=? AND character_name=?",
                (rows[0][0], character_name),
            )
        conn.commit()
        if cur.rowcount > 0:
            from app.core import sync_topics  # every family member shows the mind's memories
            sync_topics.avatars(family_of(character_name), "self")
        return cur.rowcount > 0
    except Exception as e:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        logger.error("delete_memory failed for %s id=%s: %s", character_name, entry_id, e)
        return False


def clear_memories(character_name: str) -> int:
    """Delete all memories and return their count.

    Refused for a linked body (``ValueError``): its memories ARE its leader's
    mind, and clearing them is the leader's business (ruling R3).
    """
    mind = mind_of(character_name)
    if mind != character_name:
        raise ValueError(f"The mind of {character_name} belongs to {mind} — "
                         f"clear it on {mind}.")
    conn = None
    try:
        conn = get_connection()
        count = conn.execute(
            "SELECT COUNT(*) FROM memories WHERE character_name=?", (character_name,)
        ).fetchone()[0]
        if count > 0:
            conn.execute(
                "DELETE FROM memories WHERE character_name=?", (character_name,)
            )
            conn.commit()
            from app.core import sync_topics  # every family member shows the mind's memories
            sync_topics.avatars(family_of(character_name), "self")
        return count
    except Exception as e:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        logger.error("clear_memories failed for %s: %s", character_name, e)
        return 0


def upsert_relationship_memory(character_name: str,
    related_character: str,
    new_fact: str,
    max_facts: int = 5,
    replace_prefix: str = "") -> Dict[str, Any]:
    """Update the mind's relationship entry about another character.

    There is exactly ONE entry per related_character (memory_type="semantic",
    tag="relationship"). A new entry goes through ``add_memory`` with the
    acting character's name, so a body's first fact is marked with it.
    """
    new_fact = re.sub(r'<SPECIAL_\d+>|<\|[A-Z_]+\|>', '', new_fact).strip()
    if not new_fact:
        return {}

    entries = load_memories(character_name)

    # Find the existing relationship entry
    existing = None
    for e in entries:
        if (
            "relationship" in e.get("tags", [])
            and e.get("related_character") == related_character
        ):
            existing = e
            break

    if existing:
        facts = [f.strip() for f in existing.get("content", "").split("\n") if f.strip()]
        if replace_prefix:
            facts = [f for f in facts if not f.startswith(replace_prefix)]
        if new_fact not in facts:
            facts.append(new_fact)
        if len(facts) > max_facts:
            facts = facts[-max_facts:]
        existing["content"] = "\n".join(facts)
        existing["timestamp"] = _now_iso()
        existing["game_ts"] = game_time().canonical()
        save_memories(character_name, entries)
        return existing
    else:
        return add_memory(
            character_name=character_name,
            content=new_fact,
            memory_type="semantic",
            importance=2,
            tags=["relationship"],
            related_character=related_character)


def delete_memories_by_source(character_name: str, tag: str, context: str = ""
) -> int:
    """Delete the mind's memories matching a tag and optional context."""
    character_name = mind_of(character_name)
    conn = None
    try:
        conn = get_connection()
        if context:
            # Context is stored in meta; load and filter it
            rows = conn.execute(
                "SELECT id, tags, meta FROM memories WHERE character_name=?",
                (character_name,),
            ).fetchall()
            to_del = []
            for r in rows:
                try:
                    tags_list = json.loads(r[1] or "[]")
                    meta_d = json.loads(r[2] or "{}")
                    if tag in tags_list and meta_d.get("context") == context:
                        to_del.append(r[0])
                except Exception:
                    pass
            if to_del:
                conn.execute(
                    f"DELETE FROM memories WHERE id IN ({','.join('?'*len(to_del))})",
                    to_del,
                )
                conn.commit()
            removed = len(to_del)
        else:
            # Tag-Match via JSON — SQLite json_each
            rows = conn.execute(
                "SELECT id, tags FROM memories WHERE character_name=?",
                (character_name,),
            ).fetchall()
            to_del = []
            for r in rows:
                try:
                    if tag in json.loads(r[1] or "[]"):
                        to_del.append(r[0])
                except Exception:
                    pass
            if to_del:
                conn.execute(
                    f"DELETE FROM memories WHERE id IN ({','.join('?'*len(to_del))})",
                    to_del,
                )
                conn.commit()
            removed = len(to_del)
        if removed > 0:
            logger.info("%d memories (tag=%s) deleted for %s", removed, tag, character_name)
        return removed
    except Exception as e:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        logger.error("delete_memories_by_source failed for %s: %s", character_name, e)
        return 0


def get_memories_by_tag(character_name: str,
    tag: str,
    related_character: str = "",
    limit: int = 0) -> List[Dict[str, Any]]:
    """The mind's memories carrying a tag (optionally about one character)."""
    entries = load_memories(character_name)
    filtered = [e for e in entries if tag in e.get("tags", [])]
    if related_character:
        meta_key = "related_character"
        filtered = [e for e in filtered if e.get(meta_key) == related_character]
    if limit:
        filtered = filtered[-limit:]
    return filtered


# ---------------------------------------------------------------------------
# Scoring & Retrieval
# ---------------------------------------------------------------------------

def _recency_boost(age_days: float) -> float:
    """Return a multiplier for very recent memories.

    Recent data (< 2 days) receives a strong boost to outrank older entries.

    Curve:
      0-1   days  ->  2.0  (double weight)
      1-2   days  ->  1.5-2.0  (linearly decreasing)
      2-3   days  ->  1.0-1.5  (linearly decreasing)
      3+    days  ->  1.0  (no boost)
    """
    if age_days <= 1.0:
        return 2.0
    elif age_days <= 2.0:
        # Linear from 2.0 to 1.5
        return 2.0 - 0.5 * (age_days - 1.0)
    elif age_days <= 3.0:
        # Linear from 1.5 to 1.0
        return 1.5 - 0.5 * (age_days - 2.0)
    else:
        return 1.0


def _compute_decay(entry: Dict[str, Any]) -> float:
    """Compute current decay from age and access count."""
    try:
        ts = parse_iso(entry.get("timestamp", ""))
    except (ValueError, TypeError):
        return 0.5
    age_days = max(0, (utc_now() - ts).total_seconds() / 86400)
    # Base decay: half-life of 30 days
    base_decay = math.exp(-0.023 * age_days)
    # Access bonus: frequently retrieved memories decay more slowly
    access_bonus = min(0.3, entry.get("access_count", 0) * 0.05)
    return min(1.0, max(0.05, base_decay + access_bonus))


def _keyword_overlap(text: str, query: str) -> float:
    """Simple keyword overlap score between text and query."""
    if not text or not query:
        return 0.0
    text_words = set(text.lower().split())
    query_words = set(query.lower().split())
    # Stoppwoerter ignorieren
    stop = {"ich", "du", "er", "sie", "es", "wir", "ihr", "und", "oder", "der",
            "die", "das", "ein", "eine", "ist", "hat", "war", "wird", "the",
            "a", "an", "is", "was", "are", "i", "you", "he", "she", "it",
            "we", "they", "and", "or", "in", "on", "at", "to", "for", "of",
            "with", "nicht", "nicht", "aber", "auch", "dann", "wenn", "so",
            "ja", "nein", "mein", "dein", "sein", "ihr", "have", "had",
            "been", "be", "do", "did", "will", "would", "can", "could",
            "that", "this", "what", "how", "my", "your", "his", "her"}
    text_words -= stop
    query_words -= stop
    if not query_words:
        return 0.0
    overlap = text_words & query_words
    return len(overlap) / len(query_words)


def retrieve_relevant_memories(character_name: str,
    current_message: str = "",
    max_results: int = 0) -> List[Dict[str, Any]]:
    """Retrieves the most relevant memories, scored by context.

    Score = importance * decay * recency * (1 + keyword_relevance + type_bonus)

    The retrieved entries are written BACK (access_count, last_accessed,
    decay_factor), so every retrieval sends the whole entry through
    ``save_memories`` → ``_build_meta``. A meta field missing from META_KEYS
    therefore dies here, on the first retrieval, not on the write.

    Reads the MIND's memories (and its per-NPC prompt budget).
    """
    character_name = mind_of(character_name)
    if max_results <= 0:
        # Per-NPC prompt budget (empty = global memory.max_prompt_entries).
        max_results = memory_amount(character_name, "memory_max_prompt_entries",
                                    "memory.max_prompt_entries", 20)

    entries = load_memories(character_name)
    if not entries:
        return []

    scored = []
    for entry in entries:
        decay = _compute_decay(entry)
        importance = entry.get("importance", 3)

        # Keyword relevance
        search_text = entry.get("content", "") + " " + " ".join(entry.get("tags", []))
        relevance = _keyword_overlap(search_text, current_message) if current_message else 0.0

        # Episodic memories receive a small type bonus.
        type_bonus = 0.0
        if entry.get("memory_type") == "episodic":
            type_bonus = 0.1

        # Recency boost: clearly prefer recent entries (< 2 days)
        try:
            ts = parse_iso(entry.get("timestamp", ""))
            age_days = max(0, (utc_now() - ts).total_seconds() / 86400)
        except (ValueError, TypeError):
            age_days = 30.0  # Unknown age = no boost
        recency = _recency_boost(age_days)

        score = importance * decay * recency * (1.0 + relevance * 2.0 + type_bonus)
        scored.append((score, entry, decay))

    # Sort by score
    scored.sort(key=lambda x: x[0], reverse=True)

    # Return the top N and update the access count
    result = []
    changed = False
    for score, entry, decay in scored[:max_results]:
        entry["access_count"] = entry.get("access_count", 0) + 1
        entry["last_accessed"] = _now_iso()
        entry["decay_factor"] = round(decay, 3)
        result.append(entry)
        changed = True

    if changed:
        save_memories(character_name, entries)

    return result


# ---------------------------------------------------------------------------
# Prompt-Section Builder (ersetzt build_knowledge_prompt_section)
# ---------------------------------------------------------------------------

# Recency thresholds in GAME days — the difference of two ``day_index``
# values, so "1" means "yesterday or later", not "within 24 h".
_MARK_CURRENT_DAYS = 1
_MARK_RECENT_DAYS = 2
_RELATIVE_DAYS_LIMIT = 7   # beyond that the world date is more useful

# The two markers, as ONE definition — the header explains them and the entry
# lines carry them, and the two must never drift apart.
MARK_CURRENT = "[CURRENT]"
MARK_RECENT = "[RECENT]"


def _game_days_ago(game_ts: str) -> Optional[int]:
    """Whole GAME days between a canonical stamp and now (None if unusable)."""
    try:
        return game_time().day_index - GameTime.parse(game_ts).day_index
    except (ValueError, TypeError):
        return None


def _format_memory_timestamp(game_ts: str, lang: str = "en") -> str:
    """Compact, LLM-readable WORLD date of a memory.

    Reads the GAME stamp only. A row without one (pre-migration, or unparsable)
    yields "" and the entry goes into the prompt without a time prefix — the
    system stamp is deliberately NOT used as a fallback, because a real date
    inside the world is worse than no date at all.
    """
    try:
        gt = GameTime.parse(game_ts)
    except (ValueError, TypeError):
        return ""
    days = game_time().day_index - gt.day_index
    time_str = gt.time_hhmm()
    if days <= 0:
        return t("today {time}", lang).format(time=time_str)
    if days == 1:
        return t("yesterday {time}", lang).format(time=time_str)
    if days < _RELATIVE_DAYS_LIMIT:
        return t("{days} days ago", lang).format(days=days)
    return f"{gt.date_label(lang)} {time_str}"


def build_memory_prompt_section(character_name: str,
    partner_name: str = "",
    current_message: str = "") -> str:
    """Builds the memory section of the system prompt.

    Grouped by type: episodic, semantic, relationships. Retrieved
    by context instead of a static top-N.

    ``partner_name`` is the current conversation partner (a character name).
    When set, the header adds a disambiguation hint so the LLM does not read
    the wrong addressee as "the user" during a TalkTo.

    Every time reference is WORLD time (``game_ts``); entries without a game
    stamp appear undated rather than carrying a real-world date. A memory a
    linked body formed reads "(as <body>) …".
    """
    memories = retrieve_relevant_memories(character_name,
        current_message=current_message)
    if not memories:
        return ""

    try:
        from app.models.character import get_character_language
        lang = (get_character_language(character_name) or "en").strip() or "en"
    except Exception:
        lang = "en"
    mark_current = t(MARK_CURRENT, lang)
    mark_recent = t(MARK_RECENT, lang)

    # Group by memory_type
    episodic = []
    semantic = []
    relationships = []

    try:
        from app.models.character import character_exists
    except Exception:
        character_exists = None  # type: ignore

    for mem in memories:
        ts = _format_memory_timestamp(mem.get("game_ts", ""), lang)
        ts_prefix = f"({ts}) " if ts else ""
        related = mem.get("related_character", "")
        content = _as_body(mem) + mem.get("content", "")

        # Dangling filter: a memory referencing a character that
        # does not (or no longer) exists in the world is kept in storage but
        # not pulled into the prompt. Only applies with related_character set.
        if related and character_exists is not None and not character_exists(related):
            continue

        # Recency marker for very fresh entries — counted in GAME days.
        recency_marker = ""
        days_ago = _game_days_ago(mem.get("game_ts", ""))
        if days_ago is not None:
            if days_ago <= _MARK_CURRENT_DAYS:
                recency_marker = f"{mark_current} "
            elif days_ago <= _MARK_RECENT_DAYS:
                recency_marker = f"{mark_recent} "

        mtype = mem.get("memory_type", "semantic")
        if mtype == "episodic":
            episodic.append(f"- {recency_marker}{ts_prefix}{content}")
        elif related:
            relationships.append(f"- {recency_marker}{ts_prefix}(about {related}) {content}")
        else:
            semantic.append(f"- {recency_marker}{ts_prefix}{content}")

    parts = []
    header = "\nYour memories"
    if partner_name:
        header += (
            f" (you are currently talking with {partner_name} — other names "
            f"are other characters you have met)"
        )
    header += (
        ". Only state what you actually know, never invent details.\n"
        f"Entries marked {mark_current} or {mark_recent} are very recent — "
        "prioritize them over older entries when relevant:"
    )
    parts.append(header)

    if episodic:
        parts.append("\nWhat you've experienced together:")
        parts.extend(episodic)

    if semantic:
        parts.append("\nFacts you remember:")
        parts.extend(semantic)

    if relationships:
        parts.append("\nAbout other characters:")
        parts.extend(relationships)

    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Mood History
# ---------------------------------------------------------------------------

def load_mood_history(character_name: str) -> List[Dict[str, Any]]:
    """Load a character's mood history from the DB."""
    try:
        conn = get_connection()
        rows = conn.execute(
            "SELECT ts, mood, source FROM mood_history "
            "WHERE character_name=? ORDER BY ts ASC",
            (character_name,),
        ).fetchall()
        return [{"timestamp": r[0], "mood": r[1], "source": r[2]} for r in rows]
    except Exception as e:
        logger.error("load_mood_history failed for %s: %s", character_name, e)
        return []


def save_mood_history(character_name: str, entries: List[Dict[str, Any]]):
    """Replace mood history in the DB (max 500 entries, deleting the oldest)."""
    max_entries = int(os.environ.get("MOOD_HISTORY_MAX_ENTRIES", "500"))
    # Keep only the last max_entries; delete the excess
    conn = None
    try:
        conn = get_connection()
        total = conn.execute(
            "SELECT COUNT(*) FROM mood_history WHERE character_name=?",
            (character_name,),
        ).fetchone()[0]
        if total > max_entries:
            # Aelteste loeschen
            excess = total - max_entries
            conn.execute("""
                DELETE FROM mood_history WHERE id IN (
                    SELECT id FROM mood_history
                    WHERE character_name=?
                    ORDER BY ts ASC LIMIT ?
                )
            """, (character_name, excess))
            conn.commit()
    except Exception as e:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        logger.error("save_mood_history trim failed for %s: %s", character_name, e)


def record_mood(character_name: str, mood: str, source: str = ""):
    """Record one mood data point."""
    if not mood:
        return
    try:
        with transaction() as conn:
            conn.execute("""
                INSERT INTO mood_history (character_name, ts, mood, source)
                VALUES (?, ?, ?, ?)
            """, (character_name, _now_iso(), mood.strip().lower(), source))
        from app.core import sync_topics
        sync_topics.avatars([character_name], "self")
        logger.debug("Mood recorded for %s: %s", character_name, mood)
        # Trim excess history if necessary.
        max_entries = int(os.environ.get("MOOD_HISTORY_MAX_ENTRIES", "500"))
        conn = get_connection()
        total = conn.execute(
            "SELECT COUNT(*) FROM mood_history WHERE character_name=?",
            (character_name,),
        ).fetchone()[0]
        if total > max_entries:
            excess = total - max_entries
            conn.execute("""
                DELETE FROM mood_history WHERE id IN (
                    SELECT id FROM mood_history
                    WHERE character_name=?
                    ORDER BY ts ASC LIMIT ?
                )
            """, (character_name, excess))
            conn.commit()
    except Exception as e:
        logger.error("record_mood failed for %s: %s", character_name, e)


def delete_commitment_memories() -> int:
    """Delete obsolete promise memories at boot; retain facts and episodes."""
    with transaction() as conn:
        count = conn.execute("DELETE FROM memories WHERE tier = ?", ("commitment",)).rowcount
    if count:
        logger.info("Deleted %d obsolete commitment memories", count)
    return count
