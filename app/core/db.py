"""Central SQLite access for world data.

One database per world: {storage_dir}/world.db.
WAL mode, JSON1 and foreign keys are enabled.

Runtime and content data live here, with these exceptions:
- Shared templates remain JSON under shared/.
- Image files and diagnostic JSON sidecars remain on disk.
- The task queue keeps its separate task_queue.db.
"""
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, List

from app.core import loop_guard
from app.core.log import get_logger
from app.core.paths import get_storage_dir

logger = get_logger("db")

_connections: dict = {}
_lock = threading.Lock()
_LOCAL = threading.local()


#: The template variable of the removed story arc engine (the drop one-shot in
#: init_schema repairs world overrides that still name it).
_ARC_VAR = "arc_block"
_ARC_IF_BLOCK = re.compile(
    r"\{%-?\s*if\s+" + _ARC_VAR + r"\s*-?%\}.*?\{%-?\s*endif\s*-?%\}\n?",
    re.DOTALL)
_JINJA_COMMENT = re.compile(r"\{#.*?#\}", re.DOTALL)
_ARC_COMMENT_LINE = re.compile(
    r"^[ \t]*" + _ARC_VAR + r"\b[^\n]*(?:\n|$)", re.MULTILINE)


def _strip_arc_var(content: str) -> tuple:
    """(content without the story arc block, True when the arc variable is
    still read outside `{# … #}` comments afterwards).

    Cut: every `{% if <arc var> %}…{% endif %}` block (any whitespace-control
    variant, the shortest match) and, inside comments, a variable-list line that
    starts with the arc variable's name."""
    out = _ARC_IF_BLOCK.sub("", content)
    out = _JINJA_COMMENT.sub(lambda m: _ARC_COMMENT_LINE.sub("", m.group(0)), out)
    return out, _ARC_VAR in _JINJA_COMMENT.sub("", out)


def _parses(content: str) -> bool:
    """True when Jinja can parse `content` with the options of the prompt
    template loader (`prompt_templates._build_env`): parse only, no render.
    A repair can leave text that no longer parses (a nested `{% if %}` inside
    the arc block leaves a dangling endif; a comment whose last line named the
    arc variable loses its `#}`)."""
    from jinja2 import StrictUndefined, TemplateSyntaxError
    from jinja2.sandbox import SandboxedEnvironment
    env = SandboxedEnvironment(autoescape=False, undefined=StrictUndefined,
                               trim_blocks=True, lstrip_blocks=True,
                               keep_trailing_newline=False)
    try:
        env.parse(content)
    except TemplateSyntaxError:
        return False
    return True


def get_db_path() -> Path:
    return get_storage_dir() / "world.db"


def _configure(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")


def get_connection() -> sqlite3.Connection:
    """Thread-local connection: SQLite needs one connection per thread."""
    loop_guard.check("db")
    db_path = get_db_path()
    tid = threading.get_ident()
    local_conn = getattr(_LOCAL, "conn", None)
    if (
        local_conn is not None
        and _connections.get(tid) is local_conn
        and getattr(_LOCAL, "db_path", None) == db_path
    ):
        return local_conn

    with _lock:
        # Prune connections left behind by terminated short-lived threads or
        # recycled OS thread IDs so file descriptors and locks never leak.
        active_tids = {t.ident for t in threading.enumerate() if t.ident is not None}
        for stale_tid in [k for k in _connections if k not in active_tids]:
            stale_conn = _connections.pop(stale_tid, None)
            if stale_conn is not None:
                try:
                    stale_conn.close()
                except Exception:
                    pass

        existing = _connections.get(tid)
        if existing is not None and (
            existing is not local_conn or getattr(_LOCAL, "db_path", None) != db_path
        ):
            # Either OS recycled `tid` onto a brand-new Thread object (`local_conn`
            # is None) or storage path switched: close old handle cleanly first.
            _connections.pop(tid, None)
            try:
                existing.close()
            except Exception:
                pass
            existing = None

        if existing is None:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            existing = sqlite3.connect(str(db_path), timeout=5.0, check_same_thread=False)
            _configure(existing)
            _connections[tid] = existing
            _LOCAL.conn = existing
            _LOCAL.db_path = db_path
            _LOCAL.tx_depth = 0
        return existing


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    """Reentrant context manager for atomic writes (`BEGIN IMMEDIATE` + nested `SAVEPOINT`)."""
    conn = get_connection()
    depth = getattr(_LOCAL, "tx_depth", 0)
    if depth == 0 and not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
        _LOCAL.tx_depth = 1
        try:
            yield conn
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            raise
        finally:
            _LOCAL.tx_depth = 0
    else:
        sp = f"sp_{depth + 1}"
        conn.execute(f"SAVEPOINT {sp}")
        _LOCAL.tx_depth = depth + 1
        try:
            yield conn
            conn.execute(f"RELEASE SAVEPOINT {sp}")
        except Exception:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                conn.execute(f"RELEASE SAVEPOINT {sp}")
            except sqlite3.Error:
                pass
            raise
        finally:
            _LOCAL.tx_depth = depth




def init_schema() -> None:
    """Execute all schema creation statements idempotently."""
    import sqlite3
    from app.core.world_db_schema import (
        ALTER_MIGRATIONS, POST_MIGRATION_STATEMENTS,
        SCHEMA_STATEMENTS, SCHEMA_VERSION,
    )

    conn = get_connection()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_meta ("
        "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    current = conn.execute(
        "SELECT value FROM schema_meta WHERE key='version'"
    ).fetchone()
    current_version = int(current["value"]) if current else 0

    for stmt in SCHEMA_STATEMENTS:
        conn.execute(stmt)

    from app.core.expression_sets_migration import migrate_candidates
    migrate_candidates(conn)

    for table, column, typedef in ALTER_MIGRATIONS:
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {typedef}")
        except sqlite3.OperationalError:
            pass

    # Create indexes on migrated columns only after the ALTER statements.
    for stmt in POST_MIGRATION_STATEMENTS:
        conn.execute(stmt)

    # One-time data cleanup: migrate item rarity="generic" to "common".
    # The old colourable Generic feature has been removed.
    # Idempotent: runs only while generic items remain.
    try:
        import json as _json
        rows = conn.execute("SELECT id, meta FROM items").fetchall()
        migrated = 0
        for iid, meta_raw in rows:
            try:
                meta = _json.loads(meta_raw or "{}")
            except Exception:
                continue
            if (meta.get("rarity") or "").strip().lower() == "generic":
                meta["rarity"] = "common"
                conn.execute("UPDATE items SET meta=? WHERE id=?",
                             (_json.dumps(meta, ensure_ascii=False), iid))
                migrated += 1
        if migrated:
            logger.info("items rarity-Migration: %d 'generic' -> 'common'",
                        migrated)
    except Exception as e:
        logger.warning("items rarity-Migration fehlgeschlagen: %s", e)

    # One-time data cleanup: auto_expire_minutes/TTL was removed.
    # Remove the leftover expires_at fields from inventory_items.meta.
    # A schema_meta marker ensures this cleanup runs once per world.
    flag = conn.execute(
        "SELECT value FROM schema_meta WHERE key='inventory_expires_at_purged'"
    ).fetchone()
    if not flag:
        try:
            import json as _json
            rows = conn.execute(
                "SELECT character_name, item_id, meta FROM inventory_items"
            ).fetchall()
            purged = 0
            for char_name, item_id, meta_raw in rows:
                try:
                    meta = _json.loads(meta_raw or "{}")
                except Exception:
                    continue
                if "expires_at" in meta:
                    meta.pop("expires_at", None)
                    conn.execute(
                        "UPDATE inventory_items SET meta=? "
                        "WHERE character_name=? AND item_id=?",
                        (_json.dumps(meta, ensure_ascii=False), char_name, item_id),
                    )
                    purged += 1
            if purged:
                logger.info("inventory_items expires_at-Cleanup: %d Eintraege bereinigt",
                            purged)
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES "
                "('inventory_expires_at_purged', '1')"
            )
        except Exception as e:
            logger.warning("inventory_items expires_at-Cleanup fehlgeschlagen: %s", e)

    # One-time migration: expand summaries uniqueness from 3 to 4 columns
    # Include partner in the uniqueness key. SQLite cannot alter this constraint
    # in place; rebuild the table once, guarded by schema_meta.
    flag = conn.execute(
        "SELECT value FROM schema_meta WHERE key='summaries_partner_unique_v2'"
    ).fetchone()
    if not flag:
        try:
            # Detect the old UNIQUE constraint through SQLite's automatically created
            # sqlite_autoindex_summaries_* indexes. If the largest index has only 3
            # Spalten hat → migrieren.
            old_idx = conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='index' AND tbl_name='summaries' "
                "AND name LIKE 'sqlite_autoindex_summaries_%'"
            ).fetchall()
            needs_rebuild = False
            for (idx_name,) in old_idx:
                cols = conn.execute(
                    f"PRAGMA index_info({idx_name})"
                ).fetchall()
                if len(cols) == 3:
                    needs_rebuild = True
                    break
            if needs_rebuild:
                logger.info("summaries: UNIQUE-Constraint wird auf 4 Spalten "
                            "umgebaut (partner ergaenzt)")
                conn.execute("ALTER TABLE summaries RENAME TO summaries_old_v1")
                conn.execute("""
                    CREATE TABLE summaries (
                        id             INTEGER PRIMARY KEY AUTOINCREMENT,
                        character_name TEXT NOT NULL,
                        kind           TEXT NOT NULL,
                        date_key       TEXT NOT NULL,
                        partner        TEXT NOT NULL DEFAULT '',
                        content        TEXT NOT NULL,
                        meta           TEXT DEFAULT '{}',
                        UNIQUE(character_name, kind, date_key, partner),
                        FOREIGN KEY(character_name) REFERENCES characters(name)
                            ON DELETE CASCADE
                    )
                """)
                conn.execute("""
                    INSERT INTO summaries
                    (id, character_name, kind, date_key, partner, content, meta)
                    SELECT id, character_name, kind, date_key,
                           COALESCE(partner, ''), content, COALESCE(meta, '{}')
                    FROM summaries_old_v1
                """)
                conn.execute("DROP TABLE summaries_old_v1")
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES "
                "('summaries_partner_unique_v2', '1')"
            )
        except Exception as e:
            logger.warning("summaries partner-Migration fehlgeschlagen: %s", e)

    # One-shot migration: rooms.PRIMARY KEY from (id) to (location_id, id).
    # Room ids are unique per LOCATION (plan-grundflaeche.md § 3) — the global
    # key let a save of location A steal the physical row of location B, which
    # is exactly what ONE reserved ground-room id in every location runs into.
    # SQLite cannot change a primary key in place, so the table is rebuilt.
    # Runs inside init_schema and therefore BEFORE migrate_ground_rooms_once,
    # which only writes ground rooms in the lifespan. Idempotent via
    # schema_meta flag AND via the pk shape itself.
    flag = conn.execute(
        "SELECT value FROM schema_meta WHERE key='rooms_composite_pk_v1'"
    ).fetchone()
    if not flag:
        try:
            from app.core.world_db_schema import (
                ROOMS_COLUMNS, ROOMS_TABLE_SQL, rooms_rebuild_needed,
            )
            cols = ", ".join(ROOMS_COLUMNS)
            if rooms_rebuild_needed(
                    conn.execute("PRAGMA table_info(rooms)").fetchall()):
                logger.info("rooms: PRIMARY KEY wird auf (location_id, id) "
                            "umgebaut")
                conn.execute("ALTER TABLE rooms RENAME TO rooms_old_v1")
                conn.execute(ROOMS_TABLE_SQL)
                conn.execute(f"INSERT INTO rooms ({cols}) "
                             f"SELECT {cols} FROM rooms_old_v1")
                conn.execute("DROP TABLE rooms_old_v1")

            # Heal what the old key had already destroyed. The rooms table is
            # a PROJECTION of locations.meta (that blob is what _load_world_data
            # reads whenever it carries an id), so re-project it: every room a
            # location's blob knows gets its row back. Rows of locations
            # without such a blob are left untouched — those are the only ones
            # for which the table itself is the truth.
            import json as _json
            healed = 0
            for loc_id, meta_raw in conn.execute(
                    "SELECT id, meta FROM locations").fetchall():
                try:
                    meta = _json.loads(meta_raw or "{}")
                except Exception:
                    continue
                if not isinstance(meta, dict) or "id" not in meta:
                    continue
                for room in (meta.get("rooms") or []):
                    if not isinstance(room, dict) or not room.get("id"):
                        continue
                    cur = conn.execute(
                        "SELECT 1 FROM rooms WHERE location_id=? AND id=?",
                        (loc_id, room["id"])).fetchone()
                    if cur:
                        continue
                    conn.execute(
                        f"INSERT INTO rooms ({cols}) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (room["id"], loc_id, room.get("name", "") or "",
                         room.get("outfit_type", "") or "",
                         room.get("decency", "") or "",
                         room.get("style_hint", "") or "",
                         1 if room.get("swim_allowed") else 0,
                         room.get("activity_hint", "") or "",
                         _json.dumps(room, ensure_ascii=False)))
                    healed += 1
            if healed:
                logger.info("rooms: %d Raum-Zeile(n) aus locations.meta "
                            "wiederhergestellt", healed)
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES "
                "('rooms_composite_pk_v1', '1')"
            )
        except Exception as e:
            logger.warning("rooms composite-PK-Migration fehlgeschlagen: %s", e)

    # One-time backfill: every character must have known_locations.
    # A missing field previously meant unrestricted visibility (legacy bypass).
    # The bypass is gone; read paths now always return a list.
    # Keep existing characters reachable after removing the visibility bypass:
    # Seed with the current location when it is real. From there,
    # entry discovery and rules extend the list.
    # The schema_meta marker makes the backfill idempotent.
    flag = conn.execute(
        "SELECT value FROM schema_meta WHERE key='known_locations_backfill_v1'"
    ).fetchone()
    if not flag:
        try:
            import json as _json
            char_rows = conn.execute(
                "SELECT name, config_json FROM characters"
            ).fetchall()
            real_loc_ids = {
                r[0] for r in conn.execute("SELECT id FROM locations").fetchall()
            }
            state_locs = {
                r[0]: r[1] for r in conn.execute(
                    "SELECT character_name, current_location FROM character_state"
                ).fetchall()
            }
            backfilled = 0
            for char_name, conf_raw in char_rows:
                try:
                    conf = _json.loads(conf_raw or "{}")
                except Exception:
                    continue
                if "known_locations" in conf and isinstance(conf["known_locations"], list):
                    continue
                seed: List[str] = []
                cur_loc = (state_locs.get(char_name) or "").strip()
                if cur_loc and cur_loc in real_loc_ids:
                    seed.append(cur_loc)
                conf["known_locations"] = seed
                conn.execute(
                    "UPDATE characters SET config_json=?, updated_at=datetime('now') "
                    "WHERE name=?",
                    (_json.dumps(conf, ensure_ascii=False), char_name),
                )
                backfilled += 1
            if backfilled:
                logger.info("known_locations Backfill: %d Characters geseedet "
                            "(je current_location)", backfilled)
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES "
                "('known_locations_backfill_v1', '1')"
            )
        except Exception as e:
            logger.warning("known_locations Backfill fehlgeschlagen: %s", e)

    # One-shot Migration: outfit_locked + runtime_outfit_skip → outfit_intent.
    # Plan: development_instructions/plan-outfit-system-rethink.md §3
    # Merge the two old fields into one intent container in
    # character_state.meta. Old fields temporarily remain for the step-8 cleanup;
    # readers and writers already ignore them.
    # The schema_meta marker makes this idempotent.
    flag = conn.execute(
        "SELECT value FROM schema_meta WHERE key='outfit_intent_migrated_v1'"
    ).fetchone()
    if not flag:
        try:
            import json as _json
            char_rows = conn.execute(
                "SELECT name, profile_json FROM characters"
            ).fetchall()
            state_rows = {
                r[0]: r[1] for r in conn.execute(
                    "SELECT character_name, meta FROM character_state"
                ).fetchall()
            }
            migrated = 0
            for char_name, prof_raw in char_rows:
                try:
                    prof = _json.loads(prof_raw or "{}")
                except Exception:
                    prof = {}
                old_locked = bool(prof.get("outfit_locked", False))
                state_meta_raw = state_rows.get(char_name) or "{}"
                try:
                    state_meta = _json.loads(state_meta_raw or "{}")
                except Exception:
                    state_meta = {}
                old_forbidden = list(state_meta.get("runtime_outfit_skip") or [])
                existing_intent = state_meta.get("outfit_intent")
                if isinstance(existing_intent, dict) and (
                    existing_intent.get("locked") or
                    existing_intent.get("forbidden_slots") or
                    existing_intent.get("forced_pieces")
                ):
                    # Already migrated or actively used: do not overwrite.
                    continue
                if not old_locked and not old_forbidden:
                    continue
                intent = {
                    "forced_pieces": {},
                    "forbidden_slots": sorted(set(old_forbidden)),
                    "target_outfit_type": None,
                    "locked": old_locked,
                }
                state_meta["outfit_intent"] = intent
                # Ensure the state row exists via UPSERT.
                conn.execute(
                    "INSERT INTO character_state (character_name, meta) "
                    "VALUES (?, ?) "
                    "ON CONFLICT(character_name) DO UPDATE SET meta=excluded.meta",
                    (char_name, _json.dumps(state_meta, ensure_ascii=False)),
                )
                migrated += 1
            if migrated:
                logger.info(
                    "outfit_intent-Migration: %d Characters migriert "
                    "(outfit_locked/runtime_outfit_skip → outfit_intent)",
                    migrated,
                )
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES "
                "('outfit_intent_migrated_v1', '1')"
            )
        except Exception as e:
            logger.warning("outfit_intent-Migration fehlgeschlagen: %s", e)

    # One-shot migration: pose free text → pose catalog fields
    # (plan-pose-katalog.md). The old pose_intent column held whatever the LLM
    # wrote; pose_key/pose_flavor replace it. A clean cut, no conversion: the
    # pose is volatile — every location/room change clears it anyway.
    flag = conn.execute(
        "SELECT value FROM schema_meta WHERE key='pose_catalog_fields_v1'"
    ).fetchone()
    if not flag:
        try:
            cols = {r[1] for r in conn.execute(
                "PRAGMA table_info(character_state)").fetchall()}
            if "pose_intent" in cols:
                conn.execute(
                    "ALTER TABLE character_state DROP COLUMN pose_intent")
                conn.execute(
                    "UPDATE character_state SET pose_key='', pose_flavor=''")
                logger.info("pose catalog fields: pose_intent column dropped, "
                            "stale poses cleared")
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES "
                "('pose_catalog_fields_v1', '1')"
            )
        except Exception as e:
            logger.warning("pose catalog field migration failed: %s", e)

    # One-shot migration: drop the isometric map prompt column
    # (plan-rueckbau-2d-karte.md). The map-icon era is gone — the column held
    # the prompt for the retired isometric map image and has no reader left.
    flag = conn.execute(
        "SELECT value FROM schema_meta WHERE key='map_icons_removed_v1'"
    ).fetchone()
    if not flag:
        try:
            cols = {r[1] for r in conn.execute(
                "PRAGMA table_info(locations)").fetchall()}
            if "image_prompt_map" in cols:
                conn.execute(
                    "ALTER TABLE locations DROP COLUMN image_prompt_map")
                logger.info("map icons: image_prompt_map column dropped")
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES "
                "('map_icons_removed_v1', '1')"
            )
        except Exception as e:
            logger.warning("map icon column migration failed: %s", e)

    # One-shot migration: a furniture run names its invitees as a list
    # (plan-gruppen-animationen.md G2c) instead of one partner.
    flag = conn.execute(
        "SELECT value FROM schema_meta WHERE key='prop_run_members_v1'"
    ).fetchone()
    if not flag:
        try:
            from app.core.prop_action_store import migrate_members
            migrated = migrate_members(conn)
            if migrated:
                logger.info("prop runs: %d row(s) moved from partner to members", migrated)
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES "
                "('prop_run_members_v1', '1')"
            )
        except Exception as e:
            logger.warning("prop run members migration failed: %s", e)

    # One-shot migration: the improvement step state `fulfilled`
    # (app/core/improvements/store.py `replace_steps_scan`). Before it, a scan
    # closed a pending step whose subject dropped off the candidate list as
    # `done` — the same word as a step that ran — and a done key listed again
    # was never offered again. Those scan-closed rows are recognisable: a run
    # records a duration (mark_result from its started_at), a scan close never
    # does. They become `fulfilled`, so a reason that recurred under the same
    # key is offered again at the next scan; a row that RAN stays `done` until
    # a scan sees its subject satisfied.
    flag = conn.execute(
        "SELECT value FROM schema_meta WHERE key='improvement_steps_fulfilled_v1'"
    ).fetchone()
    if not flag:
        try:
            cur = conn.execute(
                "UPDATE improvement_steps SET status='fulfilled' "
                "WHERE status='done' AND duration_s IS NULL")
            if cur.rowcount and cur.rowcount > 0:
                logger.info("improvement steps: %d scan-closed step(s) marked fulfilled",
                            cur.rowcount)
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES "
                "('improvement_steps_fulfilled_v1', '1')"
            )
        except Exception as e:
            logger.warning("improvement steps fulfilled migration failed: %s", e)

    # One-shot migration: the story arc engine is gone, quests replace it
    # (quest system stage 1, D16). Its table goes, and so do the world
    # overrides of its three templates. A world override of a thought template
    # that still reads the removed arc block would raise under StrictUndefined
    # on every thought turn, so it is REPAIRED: the arc block and the arc entry
    # of a comment's variable list are cut out and the row is updated (the
    # rest of a hand-tuned prompt stays). Only an override that still reads the
    # arc variable outside comments after that, or whose repair Jinja can no
    # longer parse, is deleted, and its full content is logged first. Existing arcs are discarded on purpose.
    flag = conn.execute(
        "SELECT value FROM schema_meta WHERE key='story_arcs_dropped_v1'"
    ).fetchone()
    if not flag:
        try:
            conn.execute("DROP TABLE IF EXISTS story_arcs")
            try:
                conn.execute(
                    "DELETE FROM llm_template_overrides WHERE path IN (?, ?, ?)",
                    ("tasks/story_arc_generation.md",
                     "tasks/story_arc_advancement.md",
                     "tasks/story_arc_resolve.md"))
                stale = conn.execute(
                    "SELECT path, content FROM llm_template_overrides "
                    "WHERE instr(content, ?) > 0", (_ARC_VAR,)
                ).fetchall()
                for path, content in stale:
                    repaired, still_reads = _strip_arc_var(content)
                    if not still_reads and _parses(repaired):
                        conn.execute(
                            "UPDATE llm_template_overrides SET content = ? "
                            "WHERE path = ?", (repaired, path))
                        logger.warning(
                            "Template override %s of world %s: the removed "
                            "story arc block was cut out, the rest is kept",
                            path, get_db_path().parent)
                        continue
                    logger.warning(
                        "Template override %s of world %s still reads the "
                        "removed story arc variable outside its block, or its "
                        "repair no longer parses, and is deleted; the shipped "
                        "template takes over. Its full content was:\n%s",
                        path, get_db_path().parent, content)
                    conn.execute(
                        "DELETE FROM llm_template_overrides WHERE path = ?",
                        (path,))
            except sqlite3.OperationalError as e:
                logger.info("story arc removal: no template overrides to "
                            "clean (%s)", e)
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES "
                "('story_arcs_dropped_v1', '1')"
            )
        except Exception as e:
            logger.warning("story arc removal migration failed: %s", e)

    # One-time migration: remove legacy keys from character_state.meta.
    # Plan section 8 (step-8 cleanup, May 2026):
    #   - runtime_outfit_skip -> outfit_intent.forbidden_slots (step 2)
    #   - equipped_pieces_meta -> unambiguous item identities (step 3)
    # Both keys coexisted with the new state in profile readers;
    # now remove them from state.meta.
    flag = conn.execute(
        "SELECT value FROM schema_meta WHERE key='state_meta_legacy_purged_v1'"
    ).fetchone()
    if not flag:
        try:
            import json as _json
            rows = conn.execute(
                "SELECT character_name, meta FROM character_state"
            ).fetchall()
            purged = 0
            for char_name, meta_raw in rows:
                try:
                    meta = _json.loads(meta_raw or "{}")
                except Exception:
                    continue
                if not isinstance(meta, dict):
                    continue
                changed = False
                for key in ("runtime_outfit_skip", "equipped_pieces_meta"):
                    if key in meta:
                        meta.pop(key, None)
                        changed = True
                if changed:
                    conn.execute(
                        "UPDATE character_state SET meta=? WHERE character_name=?",
                        (_json.dumps(meta, ensure_ascii=False), char_name),
                    )
                    purged += 1
            if purged:
                logger.info("state.meta Legacy-Purge: %d Characters bereinigt "
                            "(runtime_outfit_skip + equipped_pieces_meta)",
                            purged)
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES "
                "('state_meta_legacy_purged_v1', '1')"
            )
        except Exception as e:
            logger.warning("state.meta Legacy-Purge fehlgeschlagen: %s", e)

    conn.execute(
        "INSERT INTO schema_meta (key, value) VALUES ('version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(SCHEMA_VERSION),)
    )
    conn.commit()
    if current_version != SCHEMA_VERSION:
        logger.info(
            "World-DB Schema initialisiert: version %d (war %d)",
            SCHEMA_VERSION, current_version
        )

    # Seed Sleep/Wake defaults idempotently: add only missing rules.
    # Match by id and preserve user edits. These paths used to be hardcoded
    # in AgentLoop/hourly_tick; existing worlds receive defaults on restart.
    try:
        from app.models.rules import ensure_default_rules
        ensure_default_rules()
    except Exception as e:
        logger.warning("Default-Rules seeding fehlgeschlagen: %s", e)
