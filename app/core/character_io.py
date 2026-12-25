"""Character Export / Import — DB rows + filesystem char dir bundled in a ZIP.

ZIP layout (manifest version 2):
    manifest.json         — version, character_name, exported_at, options
    files/<rel-path>      — original character_dir contents (soul/, skills/,
                            images/, outfits/, *.json sidecars, ...)
    db/<table>.json       — list of dict rows for that character

Source of truth is `world.db`. The `characters` row carries profile_json /
config_json (the FS *.json files are only a legacy fallback). Without the DB
slice an "imported" character would have no memories, inventory, outfits,
schedule etc. — even though their FS dir would look intact.
"""
from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime

from app.core.timeutils import utc_now_iso
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.db import get_connection, transaction
from app.core.log import get_logger
from app.models.character import get_character_dir

logger = get_logger("character_io")

MANIFEST_VERSION = 2

# Per-character tables — `character_name` column.
# Order matters for import: insert into `characters` first, then everything else.
_OWNED_TABLES: Tuple[str, ...] = (
    "character_state",
    "memories",
    "summaries",
    "knowledge",
    "diary_entries",
    "state_history",
    "mood_history",
    "evolution_history",
    "inventory_items",
    "equipped_items",
    "equipped_pieces",
    "outfits_sets",
    "secrets",
    "daily_schedules",
    "scheduler_jobs",
    "assignments",
    "image_metadata",
)

# Optional tables — only included when the matching flag is set.
_OPTIONAL_TABLES: Dict[str, str] = {
    "include_chats": "chat_messages",
    "include_stories": "stories",
}

# Tables we deliberately skip:
#   character_locks   — per-user runtime lock, not portable
#   llm_call_stats    — telemetry, agent_name reference only
#   session_kv / world_kv / users / account / schema_meta — not character-owned
#   notifications     — global notifications, no character ownership column

# Files we never include in the export (stale caches, hashes).
_FILE_EXCLUDE_NAMES = {".profile_hash"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _table_exists(conn, table: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone())


def _column_names(conn, table: str) -> List[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]


def _row_to_dict(row, columns: List[str]) -> Dict[str, Any]:
    return {col: row[i] for i, col in enumerate(columns)}


def _dump_table(conn, table: str, where_sql: str, params: Tuple) -> List[Dict[str, Any]]:
    if not _table_exists(conn, table):
        return []
    cols = _column_names(conn, table)
    rows = conn.execute(
        f"SELECT {', '.join(cols)} FROM {table} WHERE {where_sql}", params
    ).fetchall()
    return [_row_to_dict(r, cols) for r in rows]


def _retired_model_file(rel: str) -> bool:
    """Reject retired state forks and companions at both pack boundaries."""
    from app.core.model_refs import is_state_fork
    path = Path(rel)
    return path.parts[0] in {"model3d", "model_refs"} and is_state_fork(path.name)


def _safe_relpath(rel: str) -> Optional[str]:
    """Reject absolute / traversal paths; return normalized POSIX rel or None."""
    if not rel or rel.endswith("/"):
        return None
    if rel.startswith("/") or rel.startswith("\\"):
        return None
    if ".." in Path(rel).parts:
        return None
    return rel


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def export_character_to_zip(
    character_name: str,
    *,
    include_chats: bool = False,
    include_stories: bool = False,
    include_rule_details: bool = False,
) -> bytes:
    """Bundles all character data (DB rows + char dir files) into a ZIP."""
    if not character_name or "/" in character_name or ".." in character_name:
        raise ValueError(f"invalid character_name: {character_name!r}")

    conn = get_connection()
    if not _table_exists(conn, "characters"):
        raise RuntimeError("world.db has no `characters` table — schema not initialized")

    # `characters` master row (profile_json + config_json)
    char_rows = _dump_table(conn, "characters", "name=?", (character_name,))
    if not char_rows:
        # Allow export even without a DB row (legacy FS-only chars), but mark it.
        logger.warning("export: no `characters` DB row for %s — exporting FS only",
                       character_name)

    db_dump: Dict[str, List[Dict[str, Any]]] = {}
    if char_rows:
        db_dump["characters"] = char_rows

    for table in _OWNED_TABLES:
        rows = _dump_table(conn, table, "character_name=?", (character_name,))
        if table == "state_history" and not include_rule_details:
            from app.core.stat_influence import project_stat_metadata
            for row in rows:
                try:
                    state = json.loads(row.get("state_json") or "{}")
                except (TypeError, ValueError) as error:
                    raise ValueError("Cannot safely export unreadable state history") from error
                if not isinstance(state, dict):
                    raise ValueError("Cannot safely export invalid state history")
                if "metadata" in state:
                    state["metadata"] = project_stat_metadata(state["metadata"])
                row["state_json"] = json.dumps(state, ensure_ascii=False)
        if rows:
            db_dump[table] = rows

    # Optional tables
    if include_chats:
        rows = _dump_table(conn, "chat_messages", "character_name=?", (character_name,))
        if rows:
            db_dump["chat_messages"] = rows
    if include_stories:
        rows = _dump_table(conn, "stories", "character_name=?", (character_name,))
        if rows:
            db_dump["stories"] = rows

    # Relationships: outgoing edges only (from_char=X). Incoming edges belong
    # to the partner character; importing them on a fresh system would create
    # dangling references.
    rel_rows = _dump_table(conn, "relationships", "from_char=?", (character_name,))
    if rel_rows:
        db_dump["relationships"] = rel_rows

    # Filesystem slice
    char_dir = get_character_dir(character_name)
    file_entries: List[str] = []

    buf = io.BytesIO()
    from app.core.screenshot_sources import SOURCE_DIR
    from app.core.video_webm import WEBM_DIR
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if char_dir.exists():
            for fp in sorted(char_dir.rglob("*")):
                if not fp.is_file():
                    continue
                rel = fp.relative_to(char_dir).as_posix()
                if Path(rel).parts[:2] == ("images", SOURCE_DIR):
                    continue
                if Path(rel).parts[:2] == ("images", WEBM_DIR):
                    continue
                if Path(rel).name in _FILE_EXCLUDE_NAMES or _retired_model_file(rel):
                    continue
                # Apply scope flags also to FS — chats/stories were never in FS
                # in the new architecture, but legacy dirs may still have them.
                top = rel.split("/", 1)[0]
                if not include_chats and top == "chats":
                    continue
                if not include_stories and top == "stories":
                    continue
                zf.write(fp, f"files/{rel}")
                file_entries.append(rel)

        # DB dump
        for table, rows in db_dump.items():
            zf.writestr(
                f"db/{table}.json",
                json.dumps(rows, ensure_ascii=False, indent=2),
            )

        # Referenced world items (definitions + image files) — equipped/inventory/
        # outfit rows only hold item_id references; the items themselves live in
        # the world-level `items` table and would otherwise be missing on import.
        # Stored separately (db/items.json + item_files/) so the character import
        # can restore them WITHOUT overwriting existing world items.
        embedded_item_ids: List[str] = []
        try:
            from app.core.content_io import embed_world_items
            ref_ids: set = set()
            for r in db_dump.get("inventory_items", []):
                ref_ids.add((r.get("item_id") or "").strip())
            for r in db_dump.get("equipped_items", []):
                ref_ids.add((r.get("item_id") or "").strip())
            for r in db_dump.get("equipped_pieces", []):
                ref_ids.add((r.get("item_id") or "").strip())
            from app.core.garment_hair import hairstyles
            for h in hairstyles(character_name):
                if isinstance(h, dict) and h.get("id"):
                    ref_ids.add(str(h["id"]).strip())
            for r in db_dump.get("outfits_sets", []):
                try:
                    for iid in json.loads(r.get("pieces") or "[]"):
                        if isinstance(iid, str):
                            ref_ids.add(iid.strip())
                except Exception:
                    pass
            ref_ids.discard("")
            embedded_item_ids = embed_world_items(zf, ref_ids)
        except Exception as e:
            logger.warning("export: embedding items for %s failed: %s", character_name, e)

        # Manifest last so it sees the final list of entries
        manifest = {
            "version": MANIFEST_VERSION,
            "character_name": character_name,
            "exported_at": utc_now_iso(),
            "options": {
                "include_chats": include_chats,
                "include_stories": include_stories,
            },
            "db_tables": sorted(db_dump.keys()),
            "embedded_items": sorted(embedded_item_ids),
            "files": sorted(file_entries),
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    return buf.getvalue()


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------

def _resolve_target_name_v2(zf: zipfile.ZipFile) -> Tuple[str, Dict[str, Any]]:
    """Read the v2 manifest and return (character_name, manifest)."""
    if "manifest.json" not in zf.namelist():
        raise ValueError("manifest.json missing — not a v2 export")
    manifest = json.loads(zf.read("manifest.json"))
    if manifest.get("version") != MANIFEST_VERSION:
        raise ValueError(
            f"unsupported manifest version: {manifest.get('version')!r} "
            f"(expected {MANIFEST_VERSION})"
        )
    # THE name rule (app/core/character_name.py) — an import creates the
    # character, so it goes through the same gate as every other creator. The
    # ZIP names the directory and the DB rows, so a name with a path separator
    # or a "." edge is not a cosmetic problem here.
    from app.core.character_name import (CharacterNameError,
                                         validate_character_name)
    try:
        name = validate_character_name(manifest.get("character_name") or "")
    except CharacterNameError as err:
        raise ValueError(f"invalid character_name in manifest: {err.message}")
    return name, manifest


def _packed_profile(zf: zipfile.ZipFile, character_name: str) -> Dict[str, Any]:
    """The profile the pack would store for ``character_name``, {} when there is none that can be read."""
    try:
        row = next(r for r in json.loads(zf.read("db/characters.json")) if r.get("name") == character_name)
        profile = json.loads(row.get("profile_json") or "{}")
    except (ValueError, TypeError, AttributeError, StopIteration):
        return {}
    return profile if isinstance(profile, dict) else {}


def _wipe_db_for_character(conn, character_name: str) -> None:
    """Remove all DB rows owned by character_name across all known tables.

    Mirrors `delete_character` — keep both in sync if you add new tables.

    The `character_name` column sweep is blind to every store that names its
    character differently (`perceiver`, `inviter`, `character_id`, `title`) or
    inside a JSON list; `character_reset` sweeps those, and the caller runs it
    right after this.
    """
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()]
    for tbl in tables:
        cols = {c[1] for c in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
        if "character_name" in cols:
            conn.execute(f"DELETE FROM {tbl} WHERE character_name=?", (character_name,))
    if _table_exists(conn, "characters"):
        conn.execute("DELETE FROM characters WHERE name=?", (character_name,))
    if _table_exists(conn, "relationships"):
        conn.execute(
            "DELETE FROM relationships WHERE from_char=? OR to_char=?",
            (character_name, character_name),
        )
    if _table_exists(conn, "quest_facts"):
        conn.execute(
            "DELETE FROM quest_facts WHERE mind=? OR subject=?",
            (character_name, character_name),
        )


def _restore_table(conn, table: str, rows: List[Dict[str, Any]]) -> int:
    """INSERT OR REPLACE rows. Silently drops columns that don't exist in
    the local schema (forward-compat for slightly older DBs)."""
    if not rows or not _table_exists(conn, table):
        return 0
    local_cols = set(_column_names(conn, table))
    inserted = 0
    for row in rows:
        usable = {k: v for k, v in row.items() if k in local_cols}
        if not usable:
            continue
        cols = list(usable.keys())
        placeholders = ", ".join("?" for _ in cols)
        col_list = ", ".join(cols)
        try:
            conn.execute(
                f"INSERT OR REPLACE INTO {table} ({col_list}) VALUES ({placeholders})",
                tuple(usable[c] for c in cols),
            )
            inserted += 1
        except Exception as e:
            logger.warning("import: skip row in %s: %s", table, e)
    return inserted


# Fresh start / re-initialize ("newly arrived"): the pack is a full snapshot of
# the character IN ITS OLD WORLD, so a fresh start must not restore what the
# re-init just decided to drop — otherwise the wipe runs and the pack promptly
# puts the old relationships, knowledge and Retrospect soul files back.
# The skip set is DERIVED from character_reset.STORES: one store list drives
# both the wipe and the restore filter.
def _fresh_skip_tables() -> frozenset:
    from app.core.character_reset import restore_skip_tables
    return restore_skip_tables()


#: Soul files Retrospect wrote from lived experience. Authored identity
#: (personality/presence/roleplay_rules/soul/tasks) is restored as always; these
#: three are reset to an empty scaffold by the re-init instead of being
#: restored, because free prose ("About others: … can never be trusted") is the
#: one carrier no read-side dangling filter can ever see.
def _fresh_skip_files() -> frozenset:
    from app.core.character_reset import RETROSPECT_SOUL_FILES
    return frozenset(f"soul/{fid}.md" for fid in RETROSPECT_SOUL_FILES)


def import_character_from_zip(
    content: bytes,
    *,
    overwrite: bool = False,
    mode: str = "full",
    intro_text: str = "",
) -> Dict[str, Any]:
    """Import a v2 character ZIP. Returns a stats dict.

    mode:
      - "full": restore everything (re-import into the same/compatible world).
        The pack is a complete snapshot including the character's history in
        its previous world.
      - "fresh": re-initialize — "this character starts fresh in THIS world".
        Identity is restored (profile, soul/personality, outfits, inventory,
        secrets, daily routine, gallery); everything world-bound is neither
        restored nor left over: memories, summaries, diary, thoughts, mood/
        state/evolution history, correspondence, knowledge, relationships in
        BOTH directions, obligations, schedules, party/group/story membership,
        the explored map, notifications and the Retrospect soul files
        (beliefs/lessons/goals). Mechanical state (position, room, activity,
        pose) falls back to the profile's own values. One intro memory is
        seeded from ``intro_text``.

    The result's ``reset`` block spells both modes out (what was cleared, what
    was deliberately kept and why).

    Raises ValueError on bad input, FileExistsError on existing character
    without overwrite=True.
    """
    fresh = (mode or "full").strip().lower() == "fresh"
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as e:
        raise ValueError(f"invalid ZIP: {e}")

    character_name, manifest = _resolve_target_name_v2(zf)

    char_dir = get_character_dir(character_name)
    conn = get_connection()
    db_row_exists = bool(_table_exists(conn, "characters") and conn.execute(
        "SELECT 1 FROM characters WHERE name=?", (character_name,)
    ).fetchone())

    # The age gate of a world variant, before anything is wiped.
    from app.core import variant_gate
    from app.models.character import RETIRED_STATUS
    variant_gate.check_new_name(character_name)
    if "db/characters.json" in zf.namelist():
        variant_gate.check_new_character(character_name, _packed_profile(zf, character_name))

    already_exists = char_dir.exists() or db_row_exists
    if already_exists and not overwrite:
        raise FileExistsError(
            f"Character '{character_name}' already exists "
            f"(use overwrite=true to replace)"
        )

    # Wipe existing state on overwrite — both DB and FS. The column sweep is
    # blind to the stores that name their character otherwise or inside JSON;
    # the re-init sweep at the end of this function closes that for fresh, and
    # a full clone restores its own rows over the top anyway.
    from app.core.expression_regen import expression_import_scope
    with expression_import_scope(character_name, zf):
        if already_exists and overwrite:
            with transaction() as t_conn:
                _wipe_db_for_character(t_conn, character_name)
            if char_dir.exists():
                import shutil
                shutil.rmtree(char_dir)

        # Restore filesystem
        char_dir.mkdir(parents=True, exist_ok=True)
        skip_files = _fresh_skip_files() if fresh else frozenset()
        file_count = 0
        files_skipped: List[str] = []
        for member in zf.namelist():
            if not member.startswith("files/"):
                continue
            rel = member[len("files/"):]
            safe_rel = _safe_relpath(rel)
            if not safe_rel:
                continue
            if _retired_model_file(safe_rel) or safe_rel in skip_files:
                files_skipped.append(safe_rel)
                continue
            target = char_dir / safe_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            from app.models.character_template import invalidate_source_file
            try:
                target.write_bytes(zf.read(member))
            finally:
                invalidate_source_file(target)
            file_count += 1

        # Restore DB — `characters` first so FK-like consumers see it.
        db_stats: Dict[str, int] = {}
        db_tables: List[str] = list(manifest.get("db_tables") or [])

        def _restore_named(table: str) -> None:
            path = f"db/{table}.json"
            if path not in zf.namelist():
                return
            try:
                rows = json.loads(zf.read(path))
            except json.JSONDecodeError as e:
                logger.warning("import: %s.json invalid JSON: %s", table, e)
                return
            if not isinstance(rows, list):
                return
            settled = []
            with transaction() as t_conn:
                if table == "characters":
                    # Retired belongs to the world the pack comes from; here the age decides again.
                    rows = [{**r, "status": ""} if isinstance(r, dict) and r.get("status") == RETIRED_STATUS else r
                            for r in rows]
                    variant_gate.take_over_name(t_conn, character_name)
                db_stats[table] = _restore_table(t_conn, table, rows)
                if table in ("characters", "character_state"):
                    # The state row comes last and may name a place: settled again, before anybody sees it.
                    settled = variant_gate.settle_on(t_conn, character_name)
            variant_gate.finish(settled)

        if "characters" in db_tables:
            _restore_named("characters")
            # The imported row may reference a template that only exists in the
            # source world (e.g. the private human-roleplay-nsfw). Remap it to an
            # installed template so the character renders + its features resolve.
            try:
                from app.models.character_template import normalize_character_template
                normalize_character_template(character_name)
            except Exception as e:
                logger.warning("import: template normalize failed for %s: %s",
                               character_name, e)
            # A character exported before height became a cm profile field still
            # carries the legacy body_slots.build.height word, which renders nowhere
            # now — normalize it to centimetres (same rule as the one-time boot
            # migration; an unmappable custom word is left untouched).
            try:
                from app.core.height import migrate_profile_height
                from app.models.character import (get_character_profile,
                                                  save_character_profile)
                _prof = get_character_profile(character_name) or {}
                _changed, _ = migrate_profile_height(_prof)
                if _changed:
                    save_character_profile(character_name, _prof)
            except Exception as e:
                logger.warning("import: height normalize failed for %s: %s",
                               character_name, e)
        skip_tables = _fresh_skip_tables() if fresh else frozenset()
        for table in db_tables:
            if table == "characters":
                continue
            if table in skip_tables:
                db_stats[table] = 0  # deliberately dropped (re-init)
                continue
            _restore_named(table)

        # Embedded world items: restore ONLY those missing in the target world —
        # never overwrite existing items (a character import must not mutate the
        # world's item library). `items` is intentionally NOT in db_tables.
    if "db/items.json" in zf.namelist():
        from app.core.content_io import restore_embedded_items
        new_ids = restore_embedded_items(zf)
        if new_ids:
            db_stats["items"] = len(new_ids)
        logger.info("Import: %s — %d new world item(s) restored",
                    character_name, len(new_ids))

    zf.close()

    # The pack carries the `characters` row verbatim, so an export taken before
    # the soul values left profile_json puts that second copy back. Strip it
    # now that the soul/*.md files are on disk: the sweep keeps whichever side
    # actually holds the text (file wins, authored prose with an empty file is
    # moved into it) and never leaves a blob value the UI cannot show.
    try:
        from app.core.soul_blob_migration import migrate_soul_blobs_once
        _sb = migrate_soul_blobs_once(only=character_name)
        if _sb:
            logger.info("Import: %s — soul values stripped from the profile: %s",
                        character_name, _sb)
    except Exception as e:
        logger.warning("Import: soul blob strip failed for %s: %s",
                       character_name, e)

    # A pack exported before 2026-11-28 carries model_refs/tpose*_<sig>.json with the pre-head base_identity (and
    # possibly base_hairstyle in the profile). Once this world has run stamp_base_heads_once (HEAD_STAMP_FLAG), stamp
    # the imported set now; an unstamped world stamps everyone at its next start.
    try:
        from app.core import figure_migration
        from app.models.world import get_world_setting
        if get_world_setting(figure_migration.HEAD_STAMP_FLAG):
            stamped = figure_migration.stamp_imported_base_head(character_name)
            if stamped:
                logger.info("Import: %s — base head stamped (%s)",
                            character_name, stamped)
            # The same for a pack exported before the appearance words left the identity of a picture-made body.
            if get_world_setting(figure_migration.PICTURE_STAMP_FLAG):
                figure_migration.stamp_base_pictures(character_name)
    except Exception as e:
        logger.warning("Import: base head stamp failed for %s: %s",
                       character_name, e)
    try:
        from app.core import garment_store
        garment_store.stamp_hair_jobs(character_name)
    except Exception as e:
        logger.warning("Import: hair job stamp failed for %s: %s", character_name, e)

    # Re-init sweep — AFTER every restore, BEFORE the intro memory is seeded.
    # Not restoring a table only covers what the pack carries; this clears what
    # was already in the world under this name (a re-import over an existing
    # character) AND every store the `character_name` column sweep cannot see:
    # perceptions, party invites, explored cells, notifications, and the
    # JSON-participant stores (intents, group chats, parties).
    # It also resets the Retrospect soul files to an empty scaffold.
    reset_report: Dict[str, Any] = {}
    if fresh:
        from app.core.character_reset import (SCOPE_REINIT, describe_scope,
                                              reset_character)
        try:
            reset_report = reset_character(character_name, scope=SCOPE_REINIT)
        except Exception as e:
            logger.error("Fresh import: re-init sweep failed for %s: %s",
                         character_name, e)
        reset_report["mode_doc"] = describe_scope(SCOPE_REINIT)
        if files_skipped:
            reset_report["files_not_restored"] = sorted(files_skipped)

    # Fresh start: seed one intro memory (identity kept, world history dropped).
    if fresh and (intro_text or "").strip():
        try:
            from app.core.character_reset import seed_intro_memory
            db_stats["intro_memory"] = seed_intro_memory(character_name, intro_text)
        except Exception as e:
            logger.warning("Fresh import: intro memory seed failed for %s: %s", character_name, e)

    variant_gate.settle(character_name)

    logger.info(
        "Import: %s — %d files, db: %s (mode=%s)",
        character_name, file_count, db_stats, "fresh" if fresh else "full",
    )
    return {
        "status": "success",
        "character": character_name,
        "mode": "fresh" if fresh else "full",
        # What the two modes MEAN, spelled out in the result so a caller never
        # has to guess whether a pack's old world came along.
        "mode_description": (
            "Re-initialized — identity restored (profile, soul/personality, "
            "outfits, inventory, secrets, daily routine, gallery); world-bound "
            "history neither restored from the pack nor left over."
            if fresh else
            "Full clone — everything the pack carries was restored, including "
            "the character's history in its previous world."
        ),
        # Only present for a re-init: per-store counts of the sweep, plus the
        # machine-readable list of what was cleared and what was kept and why.
        "reset": reset_report,
        "files_imported": file_count,
        "db_rows_imported": db_stats,
        "overwritten": already_exists and overwrite,
        "manifest": {
            "version": manifest.get("version"),
            "exported_at": manifest.get("exported_at"),
            "options": manifest.get("options", {}),
        },
    }
